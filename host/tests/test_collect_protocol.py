"""Tests for collect/kc_protocol.py: the line parser and the assembly of
knocks, on good, damaged and interleaved lines. No port, no files."""

from __future__ import annotations

import random

import numpy as np
import pytest

import kc_protocol as kp
import kc_sim
from collect_helpers import SMALL

FW_SETTINGS = "# knock_collect 0.1.0 thr_counts=40 thr_mg=40.0 imu_pre=4 imu_post=16 imu_hz=400 piezo_pre=100 piezo_post=1000 piezo_hz=100000"


def _knock(n: int = 1, pos=(4.0, 0.0), settings: kp.Settings = SMALL, missing=()) -> list[str]:
    sim = kc_sim.CollectSim(settings, seed=n)
    sim.count = n - 1
    return sim.knock_lines(pos, 1234, missing=missing)


def _assemble(lines, settings: kp.Settings | None = SMALL) -> tuple[list[kp.RawKnock], kp.KnockAssembler]:
    assembler = kp.KnockAssembler()
    knocks = []
    if settings is not None:
        assembler.feed(kp.parse_line(settings.line()), -1, 0.0)
    for i, text in enumerate(lines):
        knocks += assembler.feed(kp.parse_line(text), i, float(i))
    return knocks, assembler


# ---------------------------------------------------------------- lines


def test_settings_line():
    s = kp.parse_line(FW_SETTINGS)
    assert isinstance(s, kp.Settings)
    assert (s.version, s.thr_counts, s.thr_mg) == ("0.1.0", 40, 40.0)
    assert s.sizes() == (4, 16, 100, 1000)
    assert (s.imu_hz, s.piezo_hz, s.imu_samples, s.piezo_samples) == (400.0, 100_000.0, 20, 1100)
    assert kp.parse_line(s.line()) == s  # what the simulation sends is read back the same


def test_settings_line_keeps_unknown_keys_and_needs_the_sizes():
    s = kp.parse_line(FW_SETTINGS + " holdoff_ms=300")
    assert isinstance(s, kp.Settings) and dict(s.extra) == {"holdoff_ms": "300"}
    assert s.as_dict()["holdoff_ms"] == "300"
    for text in (
        "# knock_collect 0.1.0 imu_pre=4 imu_post=16 piezo_pre=100",  # piezo_post missing
        "# knock_collect 0.1.0 imu_pre=x imu_post=16 piezo_pre=100 piezo_post=1000",
        "# knock_collect 0.1.0 imu_pre=4 imu_post=16 piezo_pre=100 piezo_post=99999999",
        "# knock_collect 0.1.0 imu_pre=4 imu_pre=4 imu_post=16 piezo_pre=100 piezo_post=1000",
        "# knock_collect 0.1.0 imu_pre=4 imu_post=16 piezo_pre=100 piezo_post=1000 imu_hz=0",
        "# knock_collect 0.1.0 imu_pre=4 imu_post=16 piezo_pre=100 piezo_post=1000 junk",
        "# knock_collect",
    ):
        assert isinstance(kp.parse_line(text), kp.Bad), text


def test_comment_lines():
    assert kp.parse_line("# ready") == kp.Ready()
    assert kp.parse_line("#ready") == kp.Ready()
    assert kp.parse_line("# status sensors=111111111 i2c_errors=0") == kp.Status("sensors=111111111 i2c_errors=0")
    # The third status line before and after `unusable=` was added to it.
    old = "fifo broken=61 resyncs=122 skips=14223 overreads=0 frames=143,143,143,143,143,142,143,143,143 tail=11,11,10,11,11,0,11,11,10"
    for text in (old, old + " unusable=000001000"):
        assert kp.parse_line("# status " + text) == kp.Status(text)
    assert kp.parse_line("# something new in a later firmware") == kp.Comment("something new in a later firmware")
    assert kp.parse_line("# ready or not") == kp.Comment("ready or not")
    assert kp.parse_line("#") == kp.Comment("")


def test_knock_lines():
    assert kp.parse_line("K:12,P3,456789") == kp.KnockStart(12, "P3", 456789)
    assert kp.parse_line("K:1,I8,0\r") == kp.KnockStart(1, "I8", 0)
    assert kp.parse_line("I:8,-4,-10000,-12,31,1003") == kp.ImuRow(8, -4, -10000, -12, 31, 1003)
    assert kp.parse_line("P:-100,2048,0,4095,17") == kp.PiezoRow(-100, (2048, 0, 4095, 17))
    assert kp.parse_line("E:12,180,1100,ok") == kp.KnockEnd(12, 180, 1100, "ok")
    assert kp.parse_line("E:12,160,1100,clip+imu_missing") == kp.KnockEnd(12, 160, 1100, "clip+imu_missing")


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "K:1,P4,10",  # no such piezo
        "K:1,I9,10",
        "K:1,X0,10",
        "K:-1,P0,10",
        "K:1,P0",
        "K:99999999999,P0,10",
        "K:3000000000,P0,10",  # does not fit the dataset's int32
        "I:9,0,0,1,2,3",  # no such sensor
        "I:0,0,0,1,2",
        "I:0,0,0,1,2,3,4",
        "I:0,0,0,1.5,2,3",
        "P:0,2048,2048,2048",
        "P:0,2048,2048,2048,4096",  # above the ADC's range
        "P:0,2048,2048,2048,-1",
        "P:0,2048,2048,2048,2048,2048",
        "E:1,180,1100",
        "E:1,180,1100,",
        "E:1,180,1100,ok+",
        "E:1,180,1100,o k",
        "HIT:3",
        "P:12,2048,20P:13,2047,2046,2049,205048,2047,2049",  # one line inside another
        "I:3,2,5000,-1I:3,3,7500,4,5,10082,30,1001",
        "K:5,P1,1000P:-100,2048,2048,2048,2048",
        "P:１,2048,2048,2048,2048",  # digits that are not ASCII
        "\x00\xff garbage",
    ],
)
def test_damaged_lines_are_bad(text):
    event = kp.parse_line(text)
    assert isinstance(event, kp.Bad) and event.reason


def test_parser_and_assembler_never_raise():
    """Property: any text gives an event, any sequence of events gives
    knocks whose arrays can be asked for. Random text, and good lines with
    random damage."""
    rng = random.Random(20261215)
    good = [FW_SETTINGS, SMALL.line(), "# ready", "# status x"] + _knock(3) + _knock(4, missing=(2,))
    alphabet = "KIPE:#,+-0123456789 \t\r\x00okready_=.xé�"
    assembler = kp.KnockAssembler()
    kinds = set()
    finished = 0
    for i in range(20_000):
        roll = rng.random()
        if roll < 0.25:
            text = "".join(rng.choice(alphabet) for _ in range(rng.randrange(0, 40)))
        elif roll < 0.5:
            text = rng.choice(good)
        else:
            a, b = rng.choice(good), rng.choice(good)
            cut = rng.randrange(0, len(a) + 1)
            how = rng.randrange(4)
            if how == 0:
                text = a[:cut] + b + a[cut:]  # one line in the middle of another
            elif how == 1:
                text = a[:cut]  # cut short
            elif how == 2:
                text = a[:cut] + rng.choice(alphabet) + a[cut + 1 :]  # one character changed
            else:
                text = a[cut:] + a[:cut]
        event = kp.parse_line(text)
        kinds.add(type(event).__name__)
        for knock in assembler.feed(event, i, i * 0.001):
            finished += 1
            arrays = knock.arrays()
            assert (arrays is None) == (not knock.fillable)
            knock.missing_sensors()
    for knock in assembler.finish():
        knock.arrays()
    assert {"Bad", "Settings", "Ready", "KnockStart", "ImuRow", "PiezoRow", "KnockEnd"} <= kinds
    assert finished > 20 and assembler.bad_lines > 1000


def test_parser_survives_what_is_not_text():
    for thing in (None, 5, b"K:1,P0,1", ["K:1,P0,1"]):
        assert isinstance(kp.parse_line(thing), kp.Bad)  # type: ignore[arg-type]


# ---------------------------------------------------------------- knocks


def test_a_whole_knock():
    lines = _knock(7)
    knocks, assembler = _assemble(lines)
    assert len(knocks) == 1 and assembler.open is None and assembler.bad_lines == 0
    k = knocks[0]
    assert (k.n, k.src, k.t_ms, k.flags, k.log_line) == (7, "P0", 1234, "ok", 0)
    assert not k.damaged and k.fillable and k.missing_sensors() == []
    imu_mg, imu_t, piezo = k.arrays()
    assert imu_mg.shape == (9, 12, 3) and imu_mg.dtype == np.float32 and np.isfinite(imu_mg).all()
    assert imu_t.shape == (9, 12) and imu_t.dtype == np.float32
    assert piezo.shape == (300, 4) and piezo.dtype == np.int16
    # Sample -imu_pre is first; the times are relative to the trigger.
    assert imu_t[0, 0] == -10000.0 and imu_t[0, 4] == 0.0 and imu_t[0, 5] == 2500.0
    first = kp.parse_line(lines[1])
    assert tuple(imu_mg[0, 0]) == (first.x, first.y, first.z)
    row = kp.parse_line(lines[1 + 9 * 12])
    assert row.sample == -100 and tuple(piezo[0]) == row.counts


def test_the_sizes_come_from_the_settings_line():
    settings = kp.parse_line(FW_SETTINGS)
    knocks, _ = _assemble(_knock(1, settings=settings), settings)
    imu_mg, imu_t, piezo = knocks[0].arrays()
    assert imu_mg.shape == (9, 20, 3) and piezo.shape == (1100, 4) and not knocks[0].damaged


def test_a_sensor_without_rows_is_nan_not_damage():
    knocks, _ = _assemble(_knock(2, missing=(3, 5)))
    k = knocks[0]
    assert not k.damaged and k.missing_sensors() == [3, 5]
    imu_mg, imu_t, _ = k.arrays()
    assert np.isnan(imu_mg[3]).all() and np.isnan(imu_t[5]).all() and np.isfinite(imu_mg[4]).all()
    assert k.end.imu_rows == 7 * 12


def _index(lines, prefix: str, nth: int = 0) -> int:
    return [i for i, text in enumerate(lines) if text.startswith(prefix)][nth]


def test_a_lost_piezo_row_damages_the_knock_and_it_cannot_be_filled():
    lines = _knock(1)
    del lines[_index(lines, "P:", 50)]
    (k,), _ = _assemble(lines)
    assert k.damaged and not k.fillable and k.arrays() is None
    assert any("299 piezo rows, E line says 300" in p for p in k.problems)


def test_a_lost_accelerometer_row_damages_the_knock_but_it_can_be_filled():
    lines = _knock(1)
    del lines[_index(lines, "I:4,", 6)]
    (k,), _ = _assemble(lines)
    assert k.damaged and k.fillable and k.missing_sensors() == [4]
    imu_mg, _, _ = k.arrays()
    assert np.isnan(imu_mg[4, 6]).all() and np.isfinite(imu_mg[4, 5]).all()


def test_one_line_inside_another_damages_the_knock():
    lines = _knock(1)
    i = _index(lines, "P:", 20)
    lines[i : i + 2] = [lines[i][:7] + lines[i + 1] + lines[i][7:]]
    (k,), assembler = _assemble(lines)
    assert assembler.bad_lines == 1 and k.damaged and "a line that does not parse" in k.problems


def test_a_lost_e_line_is_noticed_at_the_next_k_ready_or_settings_line():
    for closer in ("# ready", SMALL.line(), "K:2,P1,2000"):
        lines = _knock(1)[:-1] + [closer]
        knocks, assembler = _assemble(lines)
        assert len(knocks) == 1 and knocks[0].damaged and "no E line" in knocks[0].problems, closer
        assert knocks[0].fillable and knocks[0].flags == ""
        assert (assembler.open is not None) == closer.startswith("K:")
    knocks, assembler = _assemble(_knock(1)[:-1])
    assert knocks == [] and [k.n for k in assembler.finish()] == [1]


def test_a_lost_k_line_gives_a_knock_without_a_header():
    (k,), _ = _assemble(_knock(1)[1:])
    assert k.damaged and "no K line" in k.problems and k.n is None and not k.fillable and k.arrays() is None
    # An E line alone, too.
    (k,), _ = _assemble(["E:9,108,300,ok"])
    assert k.n is None and k.damaged


def test_wrong_numbers_are_damage():
    lines = _knock(1)
    lines[-1] = "E:2,108,300,ok"
    assert any("closes knock 1" in p for p in _assemble(lines)[0][0].problems)
    lines = _knock(1)
    lines.insert(5, lines[4])  # a row twice
    (k,) = _assemble(lines)[0]
    assert "an accelerometer row twice" in k.problems and any("109 accelerometer rows" in p for p in k.problems)
    lines = _knock(1)
    lines[_index(lines, "P:", 0)] = "P:500,1,2,3,4"  # outside the window
    assert "piezo sample number out of range" in _assemble(lines)[0][0].problems


def test_a_knock_before_any_settings_line_cannot_be_filled():
    (k,), _ = _assemble(_knock(1), settings=None)
    assert k.damaged and not k.fillable and "no settings line before the knock" in k.problems


def test_lines_between_knocks_do_not_damage_them():
    lines = ["garbage", "# status ok"] + _knock(1) + ["P:broken", "# ready"] + _knock(2)
    knocks, assembler = _assemble(lines)
    assert [k.n for k in knocks] == [1, 2] and not any(k.damaged for k in knocks) and assembler.bad_lines == 2
    assert knocks[1].log_line == lines.index("K:2,P0,1234")


def test_damage_lines_kinds():
    rng = random.Random(1)
    lines = _knock(1)
    for kind in kc_sim.DAMAGE_KINDS:
        for _ in range(20):
            spoiled = kc_sim.damage_lines(lines, rng, kind)
            knocks, assembler = _assemble(spoiled + ["# ready"])
            assert len(knocks) == 1 and knocks[0].damaged, kind
