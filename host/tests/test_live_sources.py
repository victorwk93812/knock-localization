"""Tests for live/sources.py and live/model.py: the serial path (with a fake
stream; no port is ever opened), the log file, replay timing, the simulation
and the pairing of HIT and FEAT lines."""

from __future__ import annotations

import math
import queue
import time

import pytest

import protocol
import sources
from model import FLASH_S, PAIR_WINDOW_S, LiveModel, Stream
from sources import Line, LogEntry, Status
from test_live_protocol import FW_FEAT, FW_HIT, FW_RESTARTED, FW_SATURATED_ONE, FW_SETTINGS, FW_STATUS, FW_UNSURE

FEAT_1 = "FEAT:1,900.0,300.0,100.0,80.0,60.0,90.0,200.0,400.0,250.0,nan,nan,nan,nan,nan,nan,nan,nan"


# ---------------------------------------------------------------- bytes to lines


def test_assembler_joins_split_lines():
    a = sources.LineAssembler()
    assert a.feed(b"HIT:3\nFEA") == ["HIT:3"]
    assert a.feed(b"T:1,2") == []
    assert a.feed(b",3\r\n# x\r\nHIT") == ["FEAT:1,2,3", "# x"]
    assert a.feed(b":?\n") == ["HIT:?"]
    assert a.feed(b"") == []


def test_assembler_survives_noise():
    a = sources.LineAssembler()
    assert a.feed(b"\xff\xfeHIT:3\n") == ["��HIT:3"]
    # A flood without a newline (wrong baud rate) is cut, not kept for ever.
    flood = a.feed(b"\x00" * (sources.MAX_LINE_BYTES + 10))
    assert len(flood) == 1 and len(flood[0]) == sources.MAX_LINE_BYTES + 10
    assert a.feed(b"HIT:1\n") == ["HIT:1"]


class FakeStream:
    """Stands in for the serial port: `read` hands out the prepared chunks,
    then times out (returns b"") like a quiet port. An exception in the list
    is raised, like a cable that is pulled."""

    def __init__(self, chunks):
        self.chunks = list(chunks)
        self.closed = False

    def read(self, n):
        if self.chunks:
            item = self.chunks.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        time.sleep(0.001)
        return b""

    def close(self):
        self.closed = True


def _collect(q, count, timeout=3.0):
    items = []
    deadline = time.monotonic() + timeout
    while len(items) < count:
        items.append(q.get(timeout=max(0.01, deadline - time.monotonic())))
    return items


def test_port_reader_stamps_lines_and_handles_partial_reads():
    stream = FakeStream([b"# boot\r\nHIT:", b"3\r\nFEAT:1,2", b",3\r\n"])
    q: queue.Queue = queue.Queue()
    ticks = iter(float(i) for i in range(100))
    reader = sources.PortReader(lambda: stream, q, clock=lambda: next(ticks), label="fake")
    reader.start()
    try:
        items = _collect(q, 4)
    finally:
        reader.stop()
    assert items[0] == Status(sources.PORT, "fake", ok=True)
    # One time stamp per read; a line gets the stamp of the read that completed it.
    assert items[1:] == [Line(0.0, "port", "# boot"), Line(1.0, "port", "HIT:3"), Line(2.0, "port", "FEAT:1,2,3")]
    assert stream.closed and not reader.is_alive()


def test_port_reader_reopens_a_lost_port():
    first = FakeStream([b"HIT:1\n", OSError("device disconnected")])
    second = FakeStream([b"HIT:2\n"])
    attempts = []

    def opener():
        attempts.append(1)
        if len(attempts) == 2:
            raise OSError("no such port")
        return first if len(attempts) == 1 else second

    q: queue.Queue = queue.Queue()
    reader = sources.PortReader(opener, q, retry_s=0.01, label="fake")
    reader.start()
    try:
        items = _collect(q, 6)
    finally:
        reader.stop()
    assert [type(i).__name__ for i in items] == ["Status", "Line", "Status", "Status", "Status", "Line"]
    assert items[1].text == "HIT:1" and items[5].text == "HIT:2"
    assert not items[2].ok and "lost (device disconnected)" in items[2].text
    assert not items[3].ok and "cannot open (no such port)" in items[3].text
    assert items[4].ok
    assert first.closed


def test_port_reader_gives_up_on_a_wrong_setting():
    def opener():
        raise ValueError("baud rate out of range")

    q: queue.Queue = queue.Queue()
    reader = sources.PortReader(opener, q, label="fake")
    reader.start()
    item = q.get(timeout=3.0)
    reader.join(timeout=3.0)
    assert not item.ok and "baud rate out of range" in item.text and not reader.is_alive()


# ---------------------------------------------------------------- log file


def test_log_round_trip(tmp_path):
    path = sources.log_path(tmp_path / "live", stamp="2026-12-09_140322")
    assert path.name == "2026-12-09_140322.log"
    log = sources.LineLog(path, t0=100.0, started="2026-12-09 14:03:22")
    lines = [
        Line(100.0, "port", FW_SETTINGS.strip()),
        Line(103.4123456, "port", "HIT:3"),
        Line(103.415, "port", FW_FEAT.strip()),
        Line(105.0, "sim", "HIT:?"),
        Line(105.5, "port", "tab\tinside and � noise"),
    ]
    for line in lines:
        log.write(line)
    log.close()
    log.write(Line(106.0, "port", "after close"))  # ignored, no error
    assert log.lines == 5

    text = path.read_text(encoding="utf-8").splitlines()
    assert text[0] == "## host log of knock_live.py, started 2026-12-09 14:03:22"
    assert text[1].startswith("## columns")
    assert text[3] == "3.412346\tport\tHIT:3"

    entries = sources.load_log(path)
    assert entries == [LogEntry(pytest.approx(l.t - 100.0, abs=1e-6), l.source, l.text) for l in lines]
    # A second log in the same second gets its own name.
    path.touch()
    assert sources.log_path(tmp_path / "live", stamp="2026-12-09_140322").name == "2026-12-09_140322-2.log"


def test_bare_protocol_file_is_a_log_too():
    entries = sources.parse_log(
        ["## typed by hand\n", "# knock_live 0.1.0 thr_mg=40\n", "HIT:3\n", FEAT_1 + "\n", "\n", "HIT:?\r\n", "junk\n"]
    )
    assert [e.text for e in entries] == ["# knock_live 0.1.0 thr_mg=40", "HIT:3", FEAT_1, "HIT:?", "junk"]
    assert [e.t for e in entries] == pytest.approx([0.0, 1.0, 1.002, 2.002, 2.004])
    assert {e.source for e in entries} == {"file"}


def test_log_time_never_goes_back():
    entries = sources.parse_log(["2.0\tport\tHIT:1", "1.5\tport\tHIT:2", "x\tport\tHIT:3"])
    assert [e.t for e in entries[:2]] == [2.0, 2.0]
    assert entries[2].text == "x\tport\tHIT:3"  # not a time: taken as a bare line


# ---------------------------------------------------------------- replay


ENTRIES = [
    LogEntry(7.0, "port", "# knock_live 0.1.0"),
    LogEntry(8.0, "port", "HIT:3"),
    LogEntry(8.003, "port", FEAT_1),
    LogEntry(20.0, "port", "HIT:?"),
    LogEntry(21.0, "port", "HIT:5"),
]


def test_replay_schedule_keeps_the_original_timing():
    schedule = sources.replay_schedule(ENTRIES)
    assert [t for t, _ in schedule] == pytest.approx([0.0, 1.0, 1.003, 13.0, 14.0])
    assert [text for _, text in schedule] == [e.text for e in ENTRIES]


def test_replay_schedule_speed_lead_and_gap_limit():
    fast = sources.replay_schedule(ENTRIES, speed=4.0, lead_s=0.5)
    assert [t for t, _ in fast] == pytest.approx([0.5, 0.75, 0.50 + 1.003 / 4, 3.75, 4.0])
    slow = sources.replay_schedule(ENTRIES, speed=0.5)
    assert [t for t, _ in slow] == pytest.approx([0.0, 2.0, 2.006, 26.0, 28.0])
    capped = sources.replay_schedule(ENTRIES, speed=2.0, max_gap_s=3.0)
    assert [t for t, _ in capped] == pytest.approx([0.0, 0.5, 0.5015, 2.0015, 2.5015])
    for bad in (0.0, -1.0, math.nan):
        with pytest.raises(ValueError):
            sources.replay_schedule(ENTRIES, speed=bad)
    assert sources.replay_schedule([]) == []


def test_replay_delivers_each_line_when_it_is_due():
    replay = sources.Replay(sources.replay_schedule(ENTRIES, speed=2.0))
    with pytest.raises(RuntimeError):
        replay.take(0.0)
    replay.start(100.0)
    assert replay.next_due() == 100.0
    assert [l.text for l in replay.take(100.0)] == ["# knock_live 0.1.0"]
    assert replay.take(100.49) == [] and replay.next_due() == pytest.approx(100.5)
    # A late poll delivers everything that is due, each with its own time.
    due = replay.take(100.6)
    assert [(l.t, l.source, l.text) for l in due] == [
        (pytest.approx(100.5), "replay", "HIT:3"),
        (pytest.approx(100.5015), "replay", FEAT_1),
    ]
    assert not replay.done and replay.take(106.4) == []
    assert [l.text for l in replay.take(107.0)] == ["HIT:?", "HIT:5"]
    assert replay.done and replay.next_due() is None and replay.take(999.0) == []


def test_replay_thread_plays_in_real_time():
    entries = [LogEntry(0.0, "port", "HIT:1"), LogEntry(0.6, "port", "HIT:2"), LogEntry(1.2, "port", "HIT:3")]
    q: queue.Queue = queue.Queue()
    thread = sources.ReplayThread(sources.Replay(sources.replay_schedule(entries, speed=4.0)), q, label="replay x4")
    thread.start()
    items = _collect(q, 5)
    thread.join(timeout=2.0)
    assert items[0] == Status("replay", "replay x4") and items[4] == Status("replay", "replay x4 (finished)")
    lines = items[1:4]
    assert [l.text for l in lines] == ["HIT:1", "HIT:2", "HIT:3"]
    gaps = [b.t - a.t for a, b in zip(lines, lines[1:])]
    assert gaps == pytest.approx([0.15, 0.15], abs=0.06)
    assert thread.finished.is_set()


# ---------------------------------------------------------------- simulation


def test_simulator_lines_parse_and_point_at_the_zone():
    sim = sources.Simulator(queue.Queue(), seed=5)
    for zone in range(9):
        hit, feat = (protocol.parse_line(text) for text in sim.lines(zone))
        assert hit == protocol.Hit(zone)
        assert feat.n == zone + 1 and feat.ranking()[0] == zone
        assert all(math.isnan(v) for v in feat.onsets + feat.piezo_peaks)
    hit, feat = (protocol.parse_line(text) for text in sim.lines(None))
    assert hit == protocol.Hit(None) and feat.n == 10
    first, second = (feat.amplitudes[i] for i in feat.ranking()[:2])
    assert first / second < 1.15  # two neighbours, too close to call
    # For every sensor on the edge the simulator's "neighbour" is the next cell, not a diagonal one.
    for a in range(8):
        ax, ay = protocol.zone_centre_cm(a)
        bx, by = protocol.zone_centre_cm(a - 1 if a % 2 else 8)
        assert sorted((abs(ax - bx), abs(ay - by))) == pytest.approx([0.0, 10.0 if ay == by else 20.0 / 3])


def test_simulator_knock_goes_through_the_queue():
    q: queue.Queue = queue.Queue()
    sim = sources.Simulator(q, clock=lambda: 42.0)
    sim.knock(4)
    hit, feat = q.get_nowait(), q.get_nowait()
    assert hit == Line(42.0, "sim", "HIT:4") and feat.text.startswith("FEAT:1,") and feat.source == "sim"


# ---------------------------------------------------------------- pairing and counters


def test_stream_pairs_hit_and_feat():
    s = Stream()
    event, knock = s.feed("HIT:3", 1.000, "port")
    assert knock is s.knocks[0] and knock.zone == 3 and knock.feat is None and knock.source == "port"
    event, same = s.feed(FEAT_1, 1.003)
    assert same is knock and knock.feat is event and event.n == 1
    assert (s.lines, s.bad_lines, s.orphan_feats, s.last_line_t) == (2, 0, 0, 1.003)


def test_stream_does_not_pair_what_does_not_belong_together():
    s = Stream()
    s.feed(FEAT_1, 0.5)  # no HIT before it
    s.feed("HIT:1", 1.0)
    s.feed("HIT:2", 2.0)  # the FEAT of knock 1 was lost
    s.feed(FEAT_1, 2.002)
    s.feed(FEAT_1, 2.004)  # a second FEAT for the same HIT
    s.feed("HIT:?", 3.0)
    s.feed(FEAT_1, 3.0 + PAIR_WINDOW_S + 0.1)  # too late to be its FEAT
    assert [(k.zone, k.feat is not None) for k in s.knocks] == [(1, False), (2, True), (None, False)]
    assert s.orphan_feats == 3 and s.uncertain == 1


def test_stream_counts_bad_lines_and_never_raises():
    s = Stream()
    for i, text in enumerate(["garbage", "HIT:9", "FEAT:1,2", "", "\r\n", "# note", "# knock_live", "HIT:4"]):
        s.feed(text, float(i))
    assert (s.lines, s.bad_lines, s.comments, len(s.knocks)) == (6, 4, 1, 1)
    assert s.last_bad == "# knock_live"
    assert s.last_line_t == 7.0  # blank lines do not count as a sign of life


def test_stream_follows_the_firmware_lines():
    s = Stream()
    for i, text in enumerate([FW_SETTINGS, FW_STATUS, FW_HIT, FW_FEAT, FW_SATURATED_ONE]):
        s.feed(text, 10.0 + 0.001 * i)
    assert s.settings.version == "0.1.0" and s.settings.thr_mg == 300.0
    assert s.board.missing() == [4] and s.board.i2c_errors == 3
    knock = s.knocks[-1]
    assert knock.zone == 3 and knock.feat.n == 12 and knock.saturated == (3,) and s.last_saturated == (3,)
    assert (s.bad_lines, s.comments, s.restarts) == (0, 0, 0)

    # The next knock is not saturated; a note for another knock is ignored.
    s.feed(FW_UNSURE, 11.0)
    s.feed("FEAT:13," + ",".join(["nan"] * 17), 11.002)
    assert s.last_saturated == () and s.knocks[-1].saturated == ()
    s.feed("# knock 12 saturated on I0", 11.003)
    assert s.last_saturated == ()

    # After a watchdog reset the settings come again and n starts at 1.
    s.feed(FW_RESTARTED, 20.0)
    s.feed(FW_SETTINGS, 20.001)
    s.feed("# status sensors=111111111 i2c_errors=0 bus_recoveries=0 reinits=0", 20.002)
    s.feed("HIT:0", 21.0)
    s.feed(FEAT_1, 21.002)
    assert (s.restarts, s.last_restart_t) == (1, 20.0)
    assert s.board.missing() == [] and s.knocks[-1].feat.n == 1 and len(s.knocks) == 3


def test_model_drives_the_avatar_flash_and_latency():
    m = LiveModel(0.0)
    assert m.last_knock is None and m.flash(1.0) == 0.0 and m.latency() is None and m.candidates() == []
    m.feed(FW_SETTINGS, 0.5)
    m.feed("HIT:3", 1.000)
    assert m.avatar.label() == "3 clap and cheer" and m.avatar.since == 1.000
    assert m.flash(1.000) == 1.0 and 0.0 < m.flash(1.0 + FLASH_S / 2) < 0.5 and m.flash(1.0 + FLASH_S) == 0.0
    m.feed(FEAT_1, 1.003)
    assert m.frame_shown(1.012) == pytest.approx([12.0])
    assert m.frame_shown(1.030) == []  # shown once
    m.feed("HIT:?", 2.000)
    m.feed("HIT:5", 2.004)  # two hits before one frame
    assert m.frame_shown(2.010) == pytest.approx([10.0, 6.0])
    stats = m.latency()
    assert (stats.count, stats.last_ms, stats.median_ms, stats.max_ms) == (3, pytest.approx(6.0), pytest.approx(10.0), pytest.approx(12.0))
    assert "median 10" in stats.text()
    assert m.avatar.label() == "5 wave hello"


def test_model_names_the_candidates_of_an_uncertain_knock():
    m = LiveModel(0.0)
    m.feed("HIT:?", 1.0)
    assert m.avatar.label() == "not sure" and m.candidates() == []  # FEAT not here yet
    m.feed("FEAT:2,10,20,500,510,30,nan,5,5,5,nan,nan,nan,nan,nan,nan,nan,nan", 1.002)
    assert m.candidates() == [3, 2]
    m.feed("HIT:2", 2.0)
    assert m.candidates() == []
