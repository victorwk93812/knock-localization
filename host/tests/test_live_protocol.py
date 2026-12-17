"""Tests for live/protocol.py: the Benchmark 1 line protocol (no I/O)."""

from __future__ import annotations

import math

import pytest

import protocol
from protocol import Bad, Blank, BoardStatus, Comment, Feat, Hit, Restarted, Saturated, Settings, parse_line

#: The lines exactly as the firmware (knock-app 0.1.0) sends them.
#: The settings line as it was until 16 December 2026, without `feature=`:
FW_SETTINGS = (
    "# knock_live 0.1.0 thr_mg=300.0 ratio=1.30 "
    "gains=1.0000,1.0000,1.0000,1.0000,1.0000,1.0000,1.0000,1.0000,1.0000\n"
)
#: and as it is now, with either feature (the texts pinned in zone.rs).
FW_SETTINGS_PEAK = (
    "# knock_live 0.1.0 thr_mg=300.0 ratio=1.05 "
    "gains=1.0890,1.0780,1.1250,0.9800,1.0050,0.9960,0.8780,0.9550,1.2120 feature=peak\n"
)
FW_SETTINGS_EARLY = (
    "# knock_live 0.1.0 thr_mg=300.0 ratio=1.10 "
    "gains=1.0000,1.0000,1.0000,1.0000,1.0000,1.0000,1.0000,1.0000,1.0000 feature=early_rms samples=4\n"
)
FW_HIT = "HIT:3\n"
FW_UNSURE = "HIT:?\n"
FW_FEAT = "FEAT:12,101.2,80.4,513.0,1630.5,498.0,77.3,nan,0.0,240.6,nan,nan,nan,nan,nan,nan,nan,nan\n"
FW_SATURATED_ONE = "# knock 12 saturated on I3\n"
FW_SATURATED_MANY = "# knock 13 saturated on I0 I3 I8\n"
FW_STATUS = "# status sensors=111101111 i2c_errors=3 bus_recoveries=0 reinits=1\n"
FW_RESTARTED = "# restarted by the watchdog: the previous run hung for more than 2000 ms\n"


# ---------------------------------------------------------------- firmware lines


def test_firmware_settings_line():
    event = parse_line(FW_SETTINGS)
    assert event == Settings("0.1.0", 300.0, 1.30, (1.0,) * 9)
    assert event.summary() == "0.1.0  thr 300 mg  ratio 1.3  gains 1.00-1.00"
    # The line of older firmware names no feature.
    assert event.feature is None and event.feature_samples is None and event.extra == ()


def test_firmware_settings_line_with_a_feature():
    gains = (1.089, 1.078, 1.125, 0.98, 1.005, 0.996, 0.878, 0.955, 1.212)
    peak = parse_line(FW_SETTINGS_PEAK)
    assert peak == Settings("0.1.0", 300.0, 1.05, gains, (), "peak", None)
    assert peak.summary() == "0.1.0  thr 300 mg  ratio 1.05  gains 0.88-1.21  peak"
    early = parse_line(FW_SETTINGS_EARLY)
    assert early == Settings("0.1.0", 300.0, 1.10, (1.0,) * 9, (), "early_rms", 4)
    assert early.summary() == "0.1.0  thr 300 mg  ratio 1.1  gains 1.00-1.00  early rms 4"
    # A feature this program has not heard of is kept as it is.
    other = parse_line("# knock_live 0.3.0 feature=z_peak")
    assert isinstance(other, Settings) and other.feature == "z_peak" and other.feature_samples is None


def test_firmware_hit_lines():
    assert parse_line(FW_HIT) == Hit(3)
    assert parse_line(FW_UNSURE) == Hit(None)


def test_firmware_feat_line():
    event = parse_line(FW_FEAT)
    assert isinstance(event, Feat)
    assert event.n == 12
    assert event.amplitudes[:6] == (101.2, 80.4, 513.0, 1630.5, 498.0, 77.3)
    assert math.isnan(event.amplitudes[6])
    assert event.amplitudes[7:] == (0.0, 240.6)
    assert len(event.onsets) == 4 and all(math.isnan(v) for v in event.onsets)
    assert len(event.piezo_peaks) == 4 and all(math.isnan(v) for v in event.piezo_peaks)
    # Largest first; the nan sensor is not ranked at all.
    assert event.ranking() == [3, 2, 4, 8, 0, 1, 5, 7]


def test_firmware_feat_line_without_any_window():
    # HIT:? is also sent when no sensor delivered a window: nine nan.
    event = parse_line("FEAT:13," + ",".join(["nan"] * 17) + "\n")
    assert isinstance(event, Feat) and event.n == 13
    assert all(math.isnan(a) for a in event.amplitudes)
    assert event.ranking() == []


def test_firmware_saturated_lines():
    assert parse_line(FW_SATURATED_ONE) == Saturated(12, (3,))
    assert parse_line(FW_SATURATED_MANY) == Saturated(13, (0, 3, 8))


def test_firmware_status_line():
    event = parse_line(FW_STATUS)
    assert isinstance(event, BoardStatus)
    assert event.sensors == (True, True, True, True, False, True, True, True, True)
    assert event.missing() == [4]
    assert (event.i2c_errors, event.bus_recoveries, event.reinits) == (3, 0, 1)
    assert parse_line("# status sensors=111111111 i2c_errors=0 bus_recoveries=0 reinits=0").missing() == []


def test_firmware_restarted_line():
    event = parse_line(FW_RESTARTED)
    assert event == Restarted("restarted by the watchdog: the previous run hung for more than 2000 ms")


@pytest.mark.parametrize(
    "line",
    [FW_SETTINGS, FW_HIT, FW_UNSURE, FW_FEAT, FW_SATURATED_ONE, FW_SATURATED_MANY, FW_STATUS, FW_RESTARTED],
)
def test_firmware_lines_with_crlf_and_without_newline(line):
    expected = parse_line(line)
    assert not isinstance(expected, (Bad, Comment, Blank))
    body = line.rstrip("\n")
    for variant in (body, body + "\r\n", body + "\r"):
        got = parse_line(variant)
        # nan != nan, so compare the text form.
        assert repr(got) == repr(expected)


# ---------------------------------------------------------------- hits


@pytest.mark.parametrize("zone", range(9))
def test_hit_zones(zone):
    assert parse_line(f"HIT:{zone}\n") == Hit(zone)
    assert parse_line(f"HIT:{zone}\r\n") == Hit(zone)


@pytest.mark.parametrize("line", ["HIT:9", "HIT:", "HIT:-1", "HIT:10", "HIT:3.0", "HIT:x", "HIT:??", "HIT 3", "hit:3", "HIT:3FEAT:1"])
def test_bad_hits(line):
    event = parse_line(line)
    assert isinstance(event, Bad) and event.text


# ---------------------------------------------------------------- features


def _feat(*fields: str) -> str:
    return "FEAT:" + ",".join(fields)


def test_feat_all_fields():
    values = [str(v) for v in range(1, 18)]
    event = parse_line(_feat("7", *values))
    assert event == Feat(7, tuple(float(v) for v in range(1, 10)), (10.0, 11.0, 12.0, 13.0), (14.0, 15.0, 16.0, 17.0))


def test_feat_special_values_and_spaces():
    fields = ["3", " 1.5", "NaN", "-0.5", "1e3", "inf", "+2", ".5", "7.", "0"] + ["nan"] * 8
    event = parse_line(_feat(*fields))
    assert isinstance(event, Feat)
    a = event.amplitudes
    assert a[0] == 1.5 and math.isnan(a[1]) and a[2] == -0.5 and a[3] == 1000.0
    assert math.isinf(a[4]) and a[5] == 2.0 and a[6] == 0.5 and a[7] == 7.0 and a[8] == 0.0
    # inf is not a usable amplitude for the ranking.
    assert 4 not in event.ranking()


def test_feat_counter():
    rest = ["1"] * 17
    assert parse_line(_feat("nan", *rest)).n is None
    for bad in ("0", "-1", "1.5", "2.0", "x", ""):
        assert isinstance(parse_line(_feat(bad, *rest)), Bad), bad


@pytest.mark.parametrize(
    "line",
    [
        "FEAT:",
        "FEAT:1,2,3",
        _feat("1", *["1"] * 16),  # one field short
        _feat("1", *["1"] * 18),  # one too many
        _feat("1", *["1"] * 16, "abc"),
        _feat("1", *["1"] * 16, "1_0"),
        _feat("1", *["1"] * 16, "0x10"),
        _feat("1", *["1"] * 16, ""),
        "FEAT:12,101.2,80.4,513.0,1630.5,498.0,77.3,nan,0.0,24",  # cut off by a reset
        "FEAT:12,101.2,80.4,513.0,1630.5,HIT:3",
    ],
)
def test_bad_feats(line):
    assert isinstance(parse_line(line), Bad)


# ---------------------------------------------------------------- comments and settings


def test_settings_variants():
    assert parse_line("# knock_live 0.2.0") == Settings("0.2.0")
    event = parse_line("#knock_live v3 ratio=1.5 refractory_ms=300 thr_mg=40")
    assert event == Settings("v3", 40.0, 1.5, (), (("refractory_ms", "300"),))
    assert event.summary() == "v3  thr 40 mg  ratio 1.5"


@pytest.mark.parametrize(
    "line",
    [
        "# knock_live",
        "# knock_live thr_mg=40",  # no version
        "# knock_live 0.1.0 thr_mg=abc",
        "# knock_live 0.1.0 gains=1,2,3",
        "# knock_live 0.1.0 thr_mg",
        "# knock_live 0.1.0 thr_mg=300.0 ratio=1.30 gains=1.0000,1.0000,1.00",  # cut off
        "# knock_live 0.1.0 feature=early_rms samples=0",
        "# knock_live 0.1.0 feature=early_rms samples=4.5",
        "# knock_live 0.1.0 feature=early_rms samples=",  # cut off
        "# knock_live 0.1.0 feature=",
    ],
)
def test_damaged_settings_are_bad(line):
    assert isinstance(parse_line(line), Bad)


def test_other_comment_lines():
    assert parse_line("# hello there") == Comment("hello there")
    assert parse_line("#") == Comment("")
    assert parse_line("# knock_lively thing") == Comment("knock_lively thing")
    # Comment lines of the firmware that are cut off or unknown stay comments.
    assert parse_line("# status sensors=1111") == Comment("status sensors=1111")
    assert parse_line("# status all good") == Comment("status all good")
    assert parse_line("# knock 12 saturated on") == Comment("knock 12 saturated on")
    assert parse_line("# knock 12 saturated on I9") == Comment("knock 12 saturated on I9")
    assert parse_line("# knock 12 peaks,1,2,3") == Comment("knock 12 peaks,1,2,3")
    # Counters that are missing are None; the sensors are what matters.
    assert parse_line("# status sensors=000000000") == BoardStatus((False,) * 9)


def test_blank_and_unknown_lines():
    for line in ("", "\n", "\r\n", "   "):
        assert parse_line(line) == Blank()
    for line in ("boot banner", "12,0,-3", "\x00\x00garbage�", "HI", "FEA"):
        event = parse_line(line)
        assert isinstance(event, Bad) and event.reason == "unknown line"


def test_parse_line_never_raises_on_noise():
    import random

    rng = random.Random(3)
    alphabet = "HITFEA:#?,.-+0123456789 nan\tknock_live=\x00�"
    for _ in range(3000):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randrange(0, 60)))
        parse_line(text)  # must not raise


# ---------------------------------------------------------------- writing and layout


def test_format_round_trip():
    assert protocol.format_hit(5) == "HIT:5" and protocol.format_hit(None) == "HIT:?"
    line = protocol.format_feat(4, [1.04, 2, 3, 4, 5, 6, 7, 8, float("nan")])
    assert line == "FEAT:4,1.0,2.0,3.0,4.0,5.0,6.0,7.0,8.0,nan,nan,nan,nan,nan,nan,nan,nan,nan"
    event = parse_line(line)
    assert isinstance(event, Feat) and event.n == 4 and event.amplitudes[:2] == (1.0, 2.0)
    with pytest.raises(ValueError):
        protocol.format_feat(1, [1.0] * 8)
    settings = parse_line(protocol.format_settings("sim", 40, 1.3, [1.0] * 9))
    assert settings == Settings("sim", 40.0, 1.3, (1.0,) * 9)
    line = protocol.format_settings("sim", 40, 1.1, [1.0] * 9, "early_rms", 4)
    assert line.endswith(" feature=early_rms samples=4")
    assert parse_line(line) == Settings("sim", 40.0, 1.1, (1.0,) * 9, (), "early_rms", 4)
    assert parse_line(protocol.format_settings("sim", 40, 1.05, [1.0] * 9, "peak")).feature == "peak"


def test_zone_layout_matches_the_proposal():
    # Proposal section 2: sensor positions in cm, origin at the centre, y up.
    expected = {
        5: (-10, 6.67), 4: (0, 6.67), 3: (10, 6.67),
        6: (-10, 0), 8: (0, 0), 2: (10, 0),
        7: (-10, -6.67), 0: (0, -6.67), 1: (10, -6.67),
    }  # fmt: skip
    for zone, pos in expected.items():
        assert protocol.zone_centre_cm(zone) == pytest.approx(pos, abs=0.01)
    assert sorted(protocol.ZONE_CELL.values()) == [(c, r) for c in range(3) for r in range(3)]
    assert protocol.ZONE_NAMES == (
        "bottom-centre", "bottom-right", "right", "top-right", "top-centre",
        "top-left", "left", "bottom-left", "centre",
    )  # fmt: skip
    # The name of each zone says where its cell is.
    for zone, name in enumerate(protocol.ZONE_NAMES):
        x, y = protocol.zone_centre_cm(zone)
        assert ("left" in name) == (x < 0) and ("right" in name) == (x > 0), name
        assert ("top" in name) == (y > 0) and ("bottom" in name) == (y < 0), name


def test_keypad_layout_matches_the_plate():
    # 7 8 9 / 4 5 6 / 1 2 3 on the keypad = the three rows of the plate.
    rows = [[7, 8, 9], [4, 5, 6], [1, 2, 3]]
    for row, keys in enumerate(rows):
        for col, key in enumerate(keys):
            assert protocol.ZONE_CELL[protocol.KEYPAD_ZONE[key]] == (col, row)
    assert sorted(protocol.KEYPAD_ZONE.values()) == list(range(9))
