#!/usr/bin/env python3
"""Collect every number the deck shows into data/results.json.

Sources, in this order of preference:

1. the bench logs in docs/bench/results/*.log (measured values);
2. sentences in docs/bench/STATUS.md and the proposal (values no log holds);
3. arithmetic on 1 and 2, done here and nowhere else.

A value from 2 is read with a regular expression. If the sentence it comes
from changes, the expression stops matching and this script fails, which is
the point: the deck must not keep a number its source no longer states.

Also writes figures/numbers.tex, so the TikZ figures print the same values.

Run from anywhere:  python3 slides/progress-1/tools/build_numbers.py
Standard library only.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

DECK = Path(__file__).resolve().parents[1]
REPO = DECK.parents[1]
LOGS = REPO / "docs" / "bench" / "results"
STATUS = REPO / "docs" / "bench" / "STATUS.md"
PROPOSAL = REPO / "Final_Proposal_v2_EN.md"
BOARD_RS = REPO / "firmware" / "knock-bench" / "src" / "board.rs"

# The log of each test that the results README marks as the valid run.
VALID_LOGS = {
    "t02": "2026-12-05_131612_t02.log",
    "t03": "2026-12-05_131714_t03.log",
    "t04": "2026-12-05_132410_t04.log",
    "t05": "2026-12-05_133609_t05_verbose.log",
    "t06": "2026-12-05_165445_t06.log",
}
# Earlier runs quoted on the "what went wrong" slide.
OLD_T04 = "2026-12-03_t04_full.log"
OLD_T05 = "2026-12-04_t05_breadboard.log"

_PREFIX = re.compile(r"^\d+\.\d+ \[\w+ *\] ")
_SUFFIX = re.compile(r" \([a-z0-9_]+ [^()]*:\d+\)$")


class SourceError(RuntimeError):
    """A source no longer contains what the deck quotes from it."""


def log_lines(name: str) -> list[str]:
    """Lines of a defmt log without the time stamp and the source location."""
    text = (LOGS / name).read_text(encoding="utf-8")
    return [_SUFFIX.sub("", _PREFIX.sub("", line)) for line in text.splitlines()]


def find(pattern: str, text: str, what: str) -> re.Match[str]:
    """First match of `pattern`, or an error naming the missing statement."""
    match = re.search(pattern, text, re.S)
    if match is None:
        raise SourceError(f"{what}: no match for {pattern!r}")
    return match


def floats(csv: str) -> list[float]:
    return [float(x) for x in re.split(r",\s*", csv.strip())]


def result_of(lines: list[str]) -> str:
    for line in reversed(lines):
        match = re.match(r"RESULT: (PASS|FAIL)", line)
        if match:
            return match.group(1)
    raise SourceError("log has no RESULT line")


# --------------------------------------------------------------------------
# Bench logs
# --------------------------------------------------------------------------


def parse_t02(name: str) -> dict:
    lines = log_lines(name)
    text = "\n".join(lines)
    rows = re.findall(r"^ *(\d) \| +0x([0-9a-f]{2}) +\| +(yes|no) \| +(yes|no) \| +(yes|no) \| +0x([0-9a-f]{2}) \| (\w+)$", text, re.M)
    return {
        "log": name,
        "result": result_of(lines),
        "bus_hz": int(find(r"I2C1 at (\d+) Hz", text, "t02 bus speed").group(1)),
        "mux_address": find(r"mux answers at (0x[0-9a-f]{2})", text, "t02 mux").group(1),
        "channels_ok": sum(1 for row in rows if row[6] == "ok"),
        "channels": len(rows),
        "chip_ids": sorted({f"0x{row[5]}" for row in rows}),
        "i8_at_0x69": "I8: BMI160 at 0x69 on the trunk" in text,
        "0x68_absent_when_off": "all channels off: 0x68 absent" in text,
    }


def parse_t03(name: str) -> dict:
    lines = log_lines(name)
    text = "\n".join(lines)
    total = find(r"(\d+) transfers in (\d+) s \((\d+) per second\)", text, "t03 total")
    rows = re.findall(r"^ +I(\d) +\| +(\d+) \| +(\d+) \| +(\d+) \| +(\d+) \| +(\d+)$", text, re.M)
    if len(rows) != 9:
        raise SourceError(f"t03: expected 9 sensor rows, found {len(rows)}")
    return {
        "log": name,
        "result": result_of(lines),
        "bus_hz": int(find(r"I2C1 at (\d+) Hz", text, "t03 bus speed").group(1)),
        "transfers": int(total.group(1)),
        "seconds": int(total.group(2)),
        "per_second": int(total.group(3)),
        "errors": sum(int(n) for row in rows for n in row[2:]),
        "bus_recoveries": int(find(r"PASS: (\d+) bus recoveries needed", text, "t03 recoveries").group(1)),
    }


def parse_t04(name: str) -> dict:
    lines = log_lines(name)
    text = "\n".join(lines)
    loop = find(r"loop time min/avg/max = (\d+)/(\d+)/(\d+) us over (\d+) rounds", text, "t04 loop time")
    head = find(r"drain every (\d+) ms for (\d+) s", text, "t04 header")
    rows = re.findall(r"^ +I(\d) +\| +(\d+) \| +(\d+) \| +([+-]?\d+\.\d+) \| +(\d+) \| +(\d+) \| +(\d+)", text, re.M)
    if len(rows) != 9:
        raise SourceError(f"t04: expected 9 sensor rows, found {len(rows)}")
    dev = {f"I{k}": float(d) for k, _, _, d, _, _, _ in rows}
    return {
        "log": name,
        "result": result_of(lines),
        "period_ms": int(head.group(1)),
        "duration_s": int(head.group(2)),
        "rounds": int(loop.group(4)),
        "loop_min_us": int(loop.group(1)),
        "loop_avg_us": int(loop.group(2)),
        "loop_max_us": int(loop.group(3)),
        "frames": {f"I{k}": int(f) for k, f, *_ in rows},
        "dev_pct": dev,
        "dev_min_pct": min(dev.values()),
        "dev_max_pct": max(dev.values()),
        "max_fifo_level": max(int(row[4]) for row in rows),
        "overflows": sum(int(row[5]) for row in rows),
        "i2c_errors": sum(int(row[6]) for row in rows),
        "sensors_with_no_frames": sorted(f"I{k}" for k, f, *_ in rows if int(f) == 0),
    }


def parse_t05(name: str) -> dict:
    lines = log_lines(name)
    text = "\n".join(lines)
    rates = {f"I{k}": float(r) for k, r in re.findall(r"I(\d): (\d+\.\d) frames/s", text)}
    if len(rates) != 9:
        raise SourceError(f"t05: expected 9 rates, found {len(rates)}")
    worst = find(r"worst peak: (\d+\.\d+) g on (I\d) \(knock (\d+)\)", text, "t05 worst peak")
    sat = find(r"(\d+) of (\d+) knocks saturated an axis", text, "t05 saturation")
    errors = re.search(r"(\d+) I2C errors, (\d+) bus recoveries during the run", text)
    silent_knocks = [int(n) for n, row in re.findall(r"knock (\d+): peak \|a\| in g: (.*)", text) if " 0.00" in row or "--" in row]
    return {
        "log": name,
        "result": result_of(lines),
        "rates": rates,
        "rate_min": min(rates.values()),
        "rate_max": max(rates.values()),
        "limit_pct": int(find(r"expected 400 \+-(\d+) %", text, "t05 limit").group(1)),
        "knocks": int(sat.group(2)),
        "saturated_knocks": int(sat.group(1)),
        "worst_peak_g": float(worst.group(1)),
        "worst_sensor": worst.group(2),
        "i2c_errors": int(errors.group(1)) if errors else 0,
        "first_knock_without_data": min(silent_knocks) if silent_knocks else None,
    }


def parse_t06(name: str) -> dict:
    lines = log_lines(name)
    text = "\n".join(lines)
    med = find(r"dynamic RMS: median (\d+\.\d+) mg over (\d) sensors; noisiest (I\d) at (\d+\.\d+) mg", text, "t06 median")
    thr = find(r"suggested trigger threshold: (\d+\.\d+) mg", text, "t06 threshold")
    table = find(r"table reference dynamic RMS: (\d+\.\d+) mg", text, "t06 table reference")
    return {
        "log": name,
        "result": result_of(lines),
        "seconds": int(find(r"recording (\d+) s", text, "t06 duration").group(1)),
        "median_mg": float(med.group(1)),
        "sensors": int(med.group(2)),
        "noisiest": med.group(3),
        "noisiest_mg": float(med.group(4)),
        "threshold_mg": float(thr.group(1)),
        "table_reference_mg": float(table.group(1)),
    }


# --------------------------------------------------------------------------
# STATUS.md: the piezo front end (no t09 log is committed)
# --------------------------------------------------------------------------


def parse_status() -> dict:
    text = re.sub(r"\s+", " ", STATUS.read_text(encoding="utf-8"))
    before = find(r"With 1 MΩ the inputs idled at ([\d, ]+) mV", text, "STATUS: idle level with 1 MΩ")
    t00 = find(r"read (\d+)–(\d+) mV on the same wiring", text, "STATUS: t00 reading")
    after = find(r"idle mean ([\d., ]+) counts \(([\d, ]+) mV\), RMS (\d\.\d)–(\d\.\d) counts", text, "STATUS: idle level with 100 kΩ")
    cap = find(r"about (\d\.\d) pF, fitted to the measurement", text, "STATUS: fitted capacitance")
    radc = find(r"like a resistor of about (\d\.\d+) MΩ to ground", text, "STATUS: equivalent resistance")
    limit = find(r"The idle limit is now \*\*(\d+) ± (\d+) counts\*\*", text, "STATUS: idle limit")
    hp = find(r"high-pass corner with a (\d+)–(\d+) nF disc about (\d+)–(\d+) Hz \(was (\d+)–(\d+) Hz\)", text, "STATUS: high-pass corner")
    divider = find(r"the divider draws (\d+) µA \(was ([\d.]+) µA\)", text, "STATUS: divider current")
    old_hum = find(r"With the old 1 MΩ: about (\d+) counts peak-to-peak, idle RMS (\d+)", text, "STATUS: charger, old values")
    hum_rms = find(r"idle RMS ([\d., ]+) counts \(A2 fails the limit of (\d+)\)", text, "STATUS: charger, idle RMS")
    hum_trig = find(r"the trigger \((\d+) counts\) fires without any knock, about (\d+) times in roughly (\d+) s", text, "STATUS: charger, false triggers")
    hum_peak = find(r"with peak deviations of (\d+)–(\d+) counts", text, "STATUS: charger, peak deviation")
    battery = find(r"On battery with the same values: RMS (\d\.\d)–(\d\.\d) counts and no false triggers", text, "STATUS: battery")
    find(r"t09 has not yet been run with the new limit", text, "STATUS: t09 not re-run")
    find(r"Run t09 on battery for now", text, "STATUS: battery advice")
    find(r"Open: a trigger that ignores 60 Hz interference", text, "STATUS: open item")
    modules = {
        "module_out": int(find(r"\*\*Module (\d) is out of the array\.\*\*", text, "STATUS: module out").group(1)),
        "spare_in": int(find(r"\*\*The spare, module (\d), is in its place\.\*\*", text, "STATUS: spare").group(1)),
        "old_limit_pct": int(find(r"The rate limit in t04 and t05 is ±(\d) %\*\* \(it was ±(\d) %\)", text, "STATUS: rate limit").group(2)),
        "new_limit_pct": int(find(r"The rate limit in t04 and t05 is ±(\d) %\*\*", text, "STATUS: rate limit").group(1)),
        "no_spare_left": bool(find(r"There is no spare left", text, "STATUS: no spare")),
    }
    bus = {
        "timeout_ms_400k": int(find(r"Time limit per transfer: (\d+) ms at 400 kHz", text, "STATUS: transfer time limit").group(1)),
        "old_cost_per_sensor_ms": int(find(r"every sensor cost (\d+) ms", text, "STATUS: old timeout cost").group(1)),
        "old_round_s": float(find(r"\((\d\.\d+) s for nine", text, "STATUS: old round time").group(1)),
        "watchdog_s": int(find(r"more than t13's (\d) s watchdog", text, "STATUS: watchdog").group(1)),
        "recovery_untested": bool(find(r"Now the round stops at the first timeout, the bus is recovered.*?Not yet tried on the board", text, "STATUS: recovery not tried")),
        "setup_ns_80mhz": int(find(r"leaves (\d+) ns of data set-up time", text, "STATUS: set-up time").group(1)),
        "setup_ns_16mhz": int(find(r"At 16 MHz the values fit \((\d+) ns\)", text, "STATUS: set-up time at 16 MHz").group(1)),
    }
    return {
        "t09": {
            "source": "docs/bench/STATUS.md, notes on t09 (9 December 2026); no t09 log is committed",
            "before_mv": [int(x) for x in floats(before.group(1))],
            "after_counts": floats(after.group(1)),
            "after_mv": [int(x) for x in floats(after.group(2))],
            "after_rms_counts": [float(after.group(3)), float(after.group(4))],
            "fitted_c_pf": float(cap.group(1)),
            "r_adc_mohm_quoted": float(radc.group(1)),
            "idle_limit_counts": [int(limit.group(1)), int(limit.group(2))],
            "highpass_hz_quoted": [int(hp.group(3)), int(hp.group(4))],
            "highpass_hz_before_quoted": [int(hp.group(5)), int(hp.group(6))],
            "disc_nf_assumed": [int(hp.group(1)), int(hp.group(2))],
            "divider_ua_quoted": int(divider.group(1)),
            "charger": {
                "old_pp_counts": int(old_hum.group(1)),
                "old_rms_counts": int(old_hum.group(2)),
                "rms_counts": floats(hum_rms.group(1)),
                "rms_limit_counts": int(hum_rms.group(2)),
                "trigger_counts": int(hum_trig.group(1)),
                "false_triggers": int(hum_trig.group(2)),
                "false_trigger_seconds": int(hum_trig.group(3)),
                "peak_counts": [int(hum_peak.group(1)), int(hum_peak.group(2))],
                "battery_rms_counts": [float(battery.group(1)), float(battery.group(2))],
            },
        },
        "t00": {
            "source": "docs/bench/STATUS.md, notes on t09; no t00 log is committed",
            "piezo_mv": [int(t00.group(1)), int(t00.group(2))],
        },
        "modules": modules,
        "bus": bus,
    }


# --------------------------------------------------------------------------
# Design values, each tied to the sentence of the proposal that states it
# --------------------------------------------------------------------------


def parse_design() -> dict:
    text = re.sub(r"\s+", " ", PROPOSAL.read_text(encoding="utf-8"))
    plate = find(r"acrylic sheet, \*\*(\d+) × (\d+) cm, (\d) mm thick\*\*", text, "proposal: plate")
    cell = find(r"3 × 3 grid of \*\*(\d+) × (\d\.\d+) cm\*\* cells", text, "proposal: cells")
    mass = find(r"The plate itself weighs only about \*\*(\d+) g\*\*", text, "proposal: plate mass")
    find(r"I0 \(−10, 6\.67\) I1 \(0, 6\.67\) I2 \(10, 6\.67\)", text, "proposal: top row")
    find(r"I7 \(−10, 0\) I8 \(0, 0\) I3 \(10, 0\)", text, "proposal: middle row")
    find(r"I6 \(−10,−6\.67\) I5 \(0,−6\.67\) I4 \(10,−6\.67\)", text, "proposal: bottom row")
    find(r"P0\.\.P3 at \(±5, ±3\.33\)", text, "proposal: piezo positions")
    odr = find(r"\*\*ODR (\d+) Hz\*\*", text, "proposal: output data rate")
    frame = find(r"headerless \((\d) bytes/frame\)", text, "proposal: frame size")
    load = find(r"it is ≈ (\d+)–(\d+) % bus load", text, "proposal: bus load estimate")
    period = find(r"\*\*Round-robin readout every (\d+) ms:\*\*", text, "proposal: readout period")
    fifo = find(r"The 1 KB FIFO \(~(\d+) frames ≈ (\d+) ms\)", text, "proposal: FIFO depth")
    adc = find(r"\*\*~(\d+) kS/s per channel\*\*", text, "proposal: ADC rate")
    baud = find(r"\(USART1\), (\d+) (\d+) baud", text, "proposal: baud rate")
    vmid = find(r"\*\*Mid-rail bias VMID ≈ (\d\.\d+) V \(shared\):\*\* (\d+) kΩ from 3\.3 V to VMID, (\d+) kΩ from VMID to GND, (\d+) µF \(\+ to VMID\) ∥ (\d+) nF", text, "proposal: VMID")
    bias = find(r"(\d+) kΩ between Pj and VMID", text, "proposal: bias resistor")
    series = find(r"(\d+) kΩ from Pj to node ADCj", text, "proposal: series resistor")
    filt = find(r"(\d+) nF from ADCj to GND \(anti-alias, corner ≈ (\d+) kHz\)", text, "proposal: filter")
    clamp = find(r"clamped to about −(\d\.\d+) V … (\d\.\d+) V", text, "proposal: clamp range")
    old = find(r"The bias was first (\d) MΩ with a (\d+) kΩ \+ (\d+) kΩ divider", text, "proposal: first bias")
    win = find(r"accelerometers −(\d+) … \+(\d+) ms around the trigger; piezos −(\d+) … \+(\d+) ms", text, "proposal: windows")
    guard = find(r"\(r ≈ (\d\.\d)–(\d\.\d), tuned on data\)", text, "proposal: ratio guard")
    floor = find(r"has a mean error of ≈ \*\*(\d\.\d) cm\*\*", text, "proposal: quantization floor")
    acc = find(r"\*\*Benchmark 1:\*\* ≥ (\d+) % zone accuracy", text, "proposal: accuracy criterion")
    lat = find(r"\*\*Latency:\*\* ≤ (\d+) ms knock", text, "proposal: latency criterion")
    target = find(r"Target: median error ≤ (\d) cm", text, "proposal: Benchmark 2 target")
    grid = find(r"\*\*Test grid:\*\* (\d) × (\d) points", text, "proposal: test grid")
    knocks = find(r"\*\*(\d+) knocks per point\*\*.*?≈ (\d+) knocks", text, "proposal: dataset size")
    spacing = find(r"neighboring sensors are only (\d\.\d)–(\d+) cm apart", text, "proposal: sensor spacing")
    refractory = find(r"\*\*Refractory period:\*\* ~(\d+) ms", text, "proposal: refractory period")
    return {
        "plate_cm": [int(plate.group(1)), int(plate.group(2))],
        "plate_mm": int(plate.group(3)),
        "cell_cm": [int(cell.group(1)), float(cell.group(2))],
        "plate_mass_g": int(mass.group(1)),
        "sensors": 9,
        "odr_hz": int(odr.group(1)),
        "frame_bytes": int(frame.group(1)),
        "bus_load_pct_estimate": [int(load.group(1)), int(load.group(2))],
        "readout_period_ms": int(period.group(1)),
        "fifo_frames": int(fifo.group(1)),
        "fifo_ms": int(fifo.group(2)),
        "adc_ks_per_channel": int(adc.group(1)),
        "baud": int(baud.group(1) + baud.group(2)),
        "vmid_v": float(vmid.group(1)),
        "divider_kohm": [int(vmid.group(2)), int(vmid.group(3))],
        "decoupling": {"uf": int(vmid.group(4)), "nf": int(vmid.group(5))},
        "bias_kohm": int(bias.group(1)),
        "series_kohm": int(series.group(1)),
        "filter_nf": int(filt.group(1)),
        "filter_corner_khz_quoted": int(filt.group(2)),
        "clamp_v": [-float(clamp.group(1)), float(clamp.group(2))],
        "first_bias_mohm": int(old.group(1)),
        "first_divider_kohm": [int(old.group(2)), int(old.group(3))],
        "accel_window_ms": [-int(win.group(1)), int(win.group(2))],
        "piezo_window_ms": [-int(win.group(3)), int(win.group(4))],
        "guard_r": [float(guard.group(1)), float(guard.group(2))],
        "floor_cm_quoted": float(floor.group(1)),
        "accuracy_criterion_pct": int(acc.group(1)),
        "latency_criterion_ms": int(lat.group(1)),
        "b2_target_cm": int(target.group(1)),
        "test_grid": [int(grid.group(1)), int(grid.group(2))],
        "knocks_per_point": int(knocks.group(1)),
        "dataset_knocks": int(knocks.group(2)),
        "sensor_spacing_cm": [float(spacing.group(1)), int(spacing.group(2))],
        "refractory_ms": int(refractory.group(1)),
        "supply_v": 3.3,
        "adc_bits": 12,
    }


# --------------------------------------------------------------------------
# Tables copied from the sources (so the slides cannot drift from them)
# --------------------------------------------------------------------------


def md_table(lines: list[str], start: int) -> list[list[str]]:
    """Rows of the Markdown table that starts at line `start` (header row)."""
    rows = []
    for line in lines[start:]:
        if not line.startswith("|"):
            break
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if all(re.fullmatch(r":?-+:?", cell) for cell in cells):
            continue
        rows.append(cells)
    return rows


def plain(cell: str) -> str:
    """Markdown emphasis and code marks removed."""
    return re.sub(r"\*\*|`", "", cell)


def parse_tables() -> dict:
    lines = PROPOSAL.read_text(encoding="utf-8").splitlines()

    def table_after(heading: str) -> list[list[str]]:
        at = next(i for i, line in enumerate(lines) if line.startswith(heading))
        first = next(i for i in range(at, len(lines)) if lines[i].startswith("|"))
        return md_table(lines, first)

    overview = table_after("## 1. Overview")
    bom = table_after("### 3.1 Bill of materials")
    tests = table_after("## 8. Test and verification plan")

    board = BOARD_RS.read_text(encoding="utf-8").splitlines()
    at = next(i for i, line in enumerate(board) if line.startswith("//! # Pin map"))
    first = next(i for i in range(at, len(board)) if board[i].startswith("//! |"))
    pins = md_table([line.removeprefix("//! ") for line in board], first)

    return {
        "overview": [[plain(c) for c in row] for row in overview],
        "bom": [
            {"item": re.sub(r" \([^)]*\)", "", plain(row[0])), "qty": plain(row[1]), "bought": row[2].startswith("✔")}
            for row in bom[1:]
        ],
        "tests": [
            {
                "id": row[0],
                "name": plain(re.match(r"\*\*(.+?):?\*\*", row[1]).group(1)).rstrip(":"),
                "criterion": plain(row[2]),
            }
            for row in tests[1:]
        ],
        "pins": [{"function": plain(row[0]), "pins": row[1], "net": row[2]} for row in pins[1:]],
    }


# --------------------------------------------------------------------------
# Where each test of the plan stands. Every line cites the page that says so.
# --------------------------------------------------------------------------


def test_status(logs: dict, status: dict) -> dict:
    t03, t04, t05, t06 = logs["t03"], logs["t04"], logs["t05"], logs["t06"]
    return {
        "T1": {"state": "run", "text": "On the board; no log saved", "source": "STATUS.md, sensor bus notes"},
        "T2": {"state": "pass", "text": f"{logs['t02']['channels_ok']} channels and I8 found", "source": logs["t02"]["log"]},
        "T3": {"state": "pass", "text": f"{t03['errors']} errors in {t03['transfers']:,} transfers".replace(",", "\u00a0"), "source": t03["log"]},
        "T4": {"state": "pass", "text": f"{t04['overflows']} overflows in {t04['duration_s'] // 60} min", "source": t04["log"]},
        "T5": {"state": "part", "text": "Rate part valid; knock part waits for the plate", "source": t05["log"] + ", results/README.md"},
        "T6": {"state": "part", "text": f"Breadboard reference {t06['median_mg']:.2f} mg; repeat on the plate", "source": t06["log"]},
        "T7": {"state": "todo", "text": "Not run: needs the assembled plate", "source": "docs/bench/README.md §4"},
        "T8": {"state": "todo", "text": "Not run: no spare module", "source": "STATUS.md, modules"},
        "T9": {"state": "part", "text": "Idle level and noise measured; re-run with the new limit pending", "source": "STATUS.md, notes on t09"},
        "T10": {"state": "todo", "text": "Not run: needs the piezos on the plate", "source": "tests/t10_piezo_time.md"},
        "T11": {"state": "todo", "text": "Not run: needs the piezos on the plate", "source": "tests/t10_piezo_time.md"},
        "T12": {"state": "todo", "text": "No test yet: needs the acquisition firmware and the avatar", "source": "docs/bench/README.md §4"},
        "T13": {"state": "todo", "text": "Not run on hardware", "source": "STATUS.md, notes on t13"},
        "T14": {"state": "todo", "text": "No value recorded", "source": "CHECKLIST.md (blank)"},
    }


# --------------------------------------------------------------------------
# Arithmetic
# --------------------------------------------------------------------------


def mean_distance_to_centre(a: float, b: float, n: int = 400) -> float:
    """Mean distance from a uniform point in an a × b rectangle to its centre.

    Midpoint rule on an n × n grid over one quadrant (the other three are
    mirror images). The proposal computes the same value numerically.
    """
    total = 0.0
    for i in range(n):
        x = (i + 0.5) * (a / 2) / n
        for j in range(n):
            y = (j + 0.5) * (b / 2) / n
            total += math.hypot(x, y)
    return total / (n * n)


def calc(design: dict, logs: dict, status: dict) -> dict:
    t04, t09 = logs["t04"], status["t09"]
    # Sensor bus: payload against what a 400 kHz bus can carry (9 clock
    # periods per byte: 8 data bits and the acknowledge bit).
    payload = design["sensors"] * design["odr_hz"] * design["frame_bytes"]
    capacity = 400_000 / 9
    # Piezo front end.
    r_bias = design["bias_kohm"] * 1e3
    r_series = design["series_kohm"] * 1e3
    r_div = [r * 1e3 for r in design["divider_kohm"]]
    vdd = design["supply_v"]
    vmid = vdd * r_div[1] / (r_div[0] + r_div[1])
    c_lo, c_hi = (c * 1e-9 for c in t09["disc_nf_assumed"])
    lowpass = 1 / (2 * math.pi * r_series * design["filter_nf"] * 1e-9)
    clamp_lo, clamp_hi = design["clamp_v"]
    spike_v = 30.0
    # ADC loading: R = 1 / (f C) with the capacitance fitted in STATUS.md.
    f_adc = design["adc_ks_per_channel"] * 1e3
    r_adc = 1 / (f_adc * t09["fitted_c_pf"] * 1e-12)
    r_bias_old = design["first_bias_mohm"] * 1e6
    before = vmid * r_adc / (r_adc + r_bias_old)
    after_simple = vmid * r_adc / (r_adc + r_bias)
    # Four channels share the divider, whose source resistance is R/2.
    r_src = r_div[0] * r_div[1] / (r_div[0] + r_div[1])
    after = vmid * r_adc / (r_adc + r_bias + r_series + 4 * r_src)
    full_scale = 2 ** design["adc_bits"] - 1
    # Benchmark 1.
    floor = mean_distance_to_centre(*design["cell_cm"])
    window_after = design["accel_window_ms"][1]
    period = design["readout_period_ms"]
    loop_max_ms = t04["loop_max_us"] / 1e3
    hit_line_ms = len("HIT:8\n") * 10 / design["baud"] * 1e3
    known = window_after + period + loop_max_ms + hit_line_ms
    # Ratio guard, cylindrical spreading only (A ∝ ρ^-1/2): on the line
    # between two sensors a knock at distance d from the nearer one passes
    # the guard when sqrt((s - d) / d) ≥ r, i.e. d ≤ s / (1 + r²).
    guard = {}
    for r in design["guard_r"]:
        for s in design["sensor_spacing_cm"]:
            reach = s / (1 + r * r)
            guard[f"r{r}_s{s}"] = {"r": r, "spacing_cm": s, "accept_within_cm": reach, "uncertain_band_cm": s - 2 * reach}
    return {
        "bus_payload_bytes_per_s": payload,
        "bus_capacity_bytes_per_s": capacity,
        "bus_payload_pct": 100 * payload / capacity,
        "bus_payload_pct_800hz": 100 * 2 * payload / capacity,
        "loop_avg_pct_of_period": 100 * t04["loop_avg_us"] / (t04["period_ms"] * 1e3),
        "fifo_frames": 1024 // design["frame_bytes"],
        "fifo_ms": 1e3 * (1024 // design["frame_bytes"]) / design["odr_hz"],
        "rate_min_hz": design["odr_hz"] * (1 + t04["dev_min_pct"] / 100),
        "rate_max_hz": design["odr_hz"] * (1 + t04["dev_max_pct"] / 100),
        "vmid_v": vmid,
        "divider_ua": 1e6 * vdd / (r_div[0] + r_div[1]),
        "highpass_hz": [1 / (2 * math.pi * r_bias * c_hi), 1 / (2 * math.pi * r_bias * c_lo)],
        "lowpass_khz": lowpass / 1e3,
        "clamp_v": [clamp_lo, clamp_hi],
        "diode_drop_v": clamp_hi - vdd,
        "spike_v": spike_v,
        "spike_ma": 1e3 * (spike_v - clamp_hi) / r_series,
        "r_adc_mohm": r_adc / 1e6,
        "idle_before_v": before,
        "idle_after_simple_v": after_simple,
        "idle_after_v": after,
        "idle_after_counts": after / vdd * full_scale,
        "mv_per_count": 1e3 * vdd / full_scale,
        "floor_cm": floor,
        "latency": {
            "window_after_ms": window_after,
            "period_ms": period,
            "loop_max_ms": loop_max_ms,
            "hit_line_ms": hit_line_ms,
            "known_ms": known,
            "left_for_host_ms": design["latency_criterion_ms"] - known,
        },
        "guard": guard,
    }


# --------------------------------------------------------------------------
# Strings for the slides
# --------------------------------------------------------------------------


def minus(text: str) -> str:
    """Typographic minus sign for display strings."""
    return text.replace("-", "−")


def thousands(n: int) -> str:
    """12 345 with non-breaking spaces."""
    return f"{n:,}".replace(",", "\u00a0")


def display(design: dict, logs: dict, status: dict, c: dict) -> dict:
    t02, t03, t04, t05, t06 = (logs[k] for k in ("t02", "t03", "t04", "t05", "t06"))
    t09, t00 = status["t09"], status["t00"]
    old4, old5 = logs["t04_first"], logs["t05_first"]
    hum = t09["charger"]
    lat = c["latency"]
    g = c["guard"]
    r_lo, r_hi = design["guard_r"]
    s_lo, s_hi = design["sensor_spacing_cm"]
    d = {
        # design
        "plate.size": f"{design['plate_cm'][0]} × {design['plate_cm'][1]} cm",
        "plate.thickness": f"{design['plate_mm']} mm",
        "plate.cell": f"{design['cell_cm'][0]} × {design['cell_cm'][1]:.2f} cm",
        "plate.mass_g": str(design["plate_mass_g"]),
        "design.odr": str(design["odr_hz"]),
        "design.period_ms": str(design["readout_period_ms"]),
        "design.adc_ks": str(design["adc_ks_per_channel"]),
        "design.baud": thousands(design["baud"]),
        "design.accuracy_pct": str(design["accuracy_criterion_pct"]),
        "design.latency_ms": str(design["latency_criterion_ms"]),
        "design.b2_target_cm": str(design["b2_target_cm"]),
        "design.guard_r": f"{r_lo}–{r_hi}",
        "design.grid": f"{design['test_grid'][0]} × {design['test_grid'][1]}",
        "design.grid_points": str(design["test_grid"][0] * design["test_grid"][1]),
        "design.knocks_per_point": str(design["knocks_per_point"]),
        "design.dataset_knocks": str(design["dataset_knocks"]),
        "design.spacing": f"{s_lo}–{s_hi} cm",
        "design.bus_estimate": f"{design['bus_load_pct_estimate'][0]}–{design['bus_load_pct_estimate'][1]}",
        # bus budget
        "bus.payload_kb": f"{c['bus_payload_bytes_per_s'] / 1e3:.1f}",
        "bus.capacity_kb": f"{c['bus_capacity_bytes_per_s'] / 1e3:.1f}",
        "bus.payload_pct": f"{c['bus_payload_pct']:.0f}",
        "bus.payload_pct_800": f"{c['bus_payload_pct_800hz']:.0f}",
        "bus.loop_pct": f"{c['loop_avg_pct_of_period']:.0f}",
        "bus.fifo_frames": str(c["fifo_frames"]),
        "bus.fifo_ms": f"{c['fifo_ms']:.0f}",
        # bench logs
        "t02.result": t02["result"],
        "t02.channels": f"{t02['channels_ok']} of {t02['channels']}",
        "t03.result": t03["result"],
        "t03.transfers": "10⁶" if t03["transfers"] == 1_000_000 else thousands(t03["transfers"]),
        "t03.errors": str(t03["errors"]),
        "t03.seconds": str(t03["seconds"]),
        "t03.khz": f"{t03['bus_hz'] // 1000}",
        "t04.result": t04["result"],
        "t04.minutes": f"{t04['duration_s'] // 60}",
        "t04.loop_avg_ms": f"{t04['loop_avg_us'] / 1e3:.1f}",
        "t04.loop_max_ms": f"{t04['loop_max_us'] / 1e3:.1f}",
        "t04.overflows": str(t04["overflows"]),
        "t04.i2c_errors": str(t04["i2c_errors"]),
        "t04.max_level": str(t04["max_fifo_level"]),
        "t04.dev_min": minus(f"{t04['dev_min_pct']:+.1f}"),
        "t04.dev_max": minus(f"{t04['dev_max_pct']:+.1f}"),
        "t05.result": t05["result"],
        "t05.rate_min": f"{t05['rate_min']:.1f}",
        "t05.rate_max": f"{t05['rate_max']:.1f}",
        "t05.limit_pct": str(t05["limit_pct"]),
        "t05.knocks": str(t05["knocks"]),
        "t05.worst_g": f"{t05['worst_peak_g']:.1f}",
        "t05.worst_sensor": t05["worst_sensor"],
        "t06.result": t06["result"],
        "t06.median_mg": f"{t06['median_mg']:.2f}",
        "t06.noisiest": t06["noisiest"],
        "t06.noisiest_mg": f"{t06['noisiest_mg']:.2f}",
        "t06.threshold_mg": f"{t06['threshold_mg']:.1f}",
        "t06.seconds": str(t06["seconds"]),
        # first runs
        "first.t04_silent": ", ".join(old4["sensors_with_no_frames"]),
        "first.t04_result": old4["result"],
        "first.t04_dev_min": minus(f"{min(v for v in old4['dev_pct'].values() if v > -100):+.1f}"),
        "first.t04_dev_max": minus(f"{max(old4['dev_pct'].values()):+.1f}"),
        "first.t05_errors": str(old5["i2c_errors"]),
        "first.t05_knock": str(old5["first_knock_without_data"]),
        "first.t05_result": old5["result"],
        "limit.old_pct": str(status["modules"]["old_limit_pct"]),
        "limit.new_pct": str(status["modules"]["new_limit_pct"]),
        "busfix.timeout_ms": str(status["bus"]["timeout_ms_400k"]),
        "busfix.old_ms": str(status["bus"]["old_cost_per_sensor_ms"]),
        "busfix.old_round_s": f"{status['bus']['old_round_s']:.2f}",
        "busfix.watchdog_s": str(status["bus"]["watchdog_s"]),
        "busfix.setup_before_ns": str(status["bus"]["setup_ns_80mhz"]),
        "busfix.setup_after_ns": str(status["bus"]["setup_ns_16mhz"]),
        # piezo front end
        "fe.vmid": f"{c['vmid_v']:.2f}",
        "fe.divider_ua": f"{c['divider_ua']:.0f}",
        "fe.hp_lo": f"{c['highpass_hz'][0]:.0f}",
        "fe.hp_hi": f"{c['highpass_hz'][1]:.0f}",
        "fe.disc_nf": f"{t09['disc_nf_assumed'][0]}–{t09['disc_nf_assumed'][1]}",
        "fe.lp_khz": f"{c['lowpass_khz']:.0f}",
        "fe.lp_khz_1": f"{c['lowpass_khz']:.1f}",
        "fe.clamp_lo": minus(f"{c['clamp_v'][0]:.2f}"),
        "fe.clamp_hi": f"{c['clamp_v'][1]:.2f}",
        "fe.spike_v": f"{c['spike_v']:.0f}",
        "fe.spike_ma": f"{c['spike_ma']:.1f}",
        # ADC loading
        "adc.c_pf": f"{t09['fitted_c_pf']:.1f}",
        "adc.r_mohm": f"{c['r_adc_mohm']:.2f}",
        "adc.before_model_v": f"{c['idle_before_v']:.2f}",
        "adc.before_mv_min": str(min(t09["before_mv"])),
        "adc.before_mv_max": str(max(t09["before_mv"])),
        "adc.t00_mv": f"{t00['piezo_mv'][0]}–{t00['piezo_mv'][1]}",
        "adc.after_model_v": f"{c['idle_after_v']:.2f}",
        "adc.after_mv_min": str(min(t09["after_mv"])),
        "adc.after_mv_max": str(max(t09["after_mv"])),
        "adc.after_counts_min": f"{min(t09['after_counts']):.0f}",
        "adc.after_counts_max": f"{max(t09['after_counts']):.0f}",
        "adc.after_rms": f"{t09['after_rms_counts'][0]}–{t09['after_rms_counts'][1]}",
        "adc.limit": f"{t09['idle_limit_counts'][0]} ± {t09['idle_limit_counts'][1]}",
        # charger interference
        "hum.rms_min": f"{min(hum['rms_counts']):.1f}",
        "hum.rms_max": f"{max(hum['rms_counts']):.1f}",
        "hum.rms_limit": str(hum["rms_limit_counts"]),
        "hum.triggers": str(hum["false_triggers"]),
        "hum.seconds": str(hum["false_trigger_seconds"]),
        "hum.trigger_counts": str(hum["trigger_counts"]),
        "hum.battery_rms": f"{hum['battery_rms_counts'][0]}–{hum['battery_rms_counts'][1]}",
        # Benchmark 1
        "b1.floor_cm": f"{c['floor_cm']:.1f}",
        "lat.window_ms": str(lat["window_after_ms"]),
        "lat.period_ms": str(lat["period_ms"]),
        "lat.loop_ms": f"{lat['loop_max_ms']:.1f}",
        "lat.line_ms": f"{lat['hit_line_ms']:.2f}",
        "lat.known_ms": f"{lat['known_ms']:.0f}",
        "lat.left_ms": f"{lat['left_for_host_ms']:.0f}",
        "guard.r_lo": f"{r_lo}",
        "guard.r_hi": f"{r_hi}",
        "guard.s_lo": f"{s_lo}",
        "guard.s_hi": f"{s_hi}",
    }
    for key, row in g.items():
        tag = f"guard.{'lo' if row['r'] == r_lo else 'hi'}_{'short' if row['spacing_cm'] == s_lo else 'long'}"
        d[f"{tag}.reach"] = f"{row['accept_within_cm']:.1f}"
        d[f"{tag}.band"] = f"{row['uncertain_band_cm']:.1f}"
    return d


def numbers_tex(d: dict) -> str:
    """Macros for the TikZ figures: the same strings the slides show."""
    use = {
        "numRadc": d["adc.r_mohm"],
        "numCadc": d["adc.c_pf"],
        "numVmid": d["fe.vmid"],
        "numBeforeModel": d["adc.before_model_v"],
        "numBeforeMin": d["adc.before_mv_min"],
        "numBeforeMax": d["adc.before_mv_max"],
        "numAfterModel": d["adc.after_model_v"],
        "numAfterMin": d["adc.after_mv_min"],
        "numAfterMax": d["adc.after_mv_max"],
    }
    lines = [
        "% Generated by slides/progress-1/tools/build_numbers.py. Do not edit.",
        "% Source of every value: slides/progress-1/data/results.json.",
    ]
    lines += [f"\\newcommand\\{name}{{{value}}}" for name, value in use.items()]
    return "\n".join(lines) + "\n"


def build() -> dict:
    logs = {
        "t02": parse_t02(VALID_LOGS["t02"]),
        "t03": parse_t03(VALID_LOGS["t03"]),
        "t04": parse_t04(VALID_LOGS["t04"]),
        "t05": parse_t05(VALID_LOGS["t05"]),
        "t06": parse_t06(VALID_LOGS["t06"]),
        "t04_first": parse_t04(OLD_T04),
        "t05_first": parse_t05(OLD_T05),
    }
    status = parse_status()
    design = parse_design()
    c = calc(design, logs, status)
    return {
        "meta": {
            "generated_by": "slides/progress-1/tools/build_numbers.py",
            "sources": [
                "docs/bench/results/*.log",
                "docs/bench/STATUS.md",
                "Final_Proposal_v2_EN.md",
                "firmware/knock-bench/src/board.rs (pin map)",
            ],
        },
        "logs": logs,
        "status": status,
        "design": design,
        "calc": c,
        "tables": parse_tables(),
        "tests": test_status(logs, status),
        "display": display(design, logs, status, c),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DECK / "data" / "results.json")
    parser.add_argument("--tex", type=Path, default=REPO / "figures" / "numbers.tex")
    parser.add_argument("--check", action="store_true", help="fail if the files on disk differ from a fresh build")
    args = parser.parse_args()
    try:
        results = build()
    except SourceError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    text = json.dumps(results, indent=2, ensure_ascii=False) + "\n"
    tex = numbers_tex(results["display"])
    if args.check:
        stale = [p for p, new in ((args.out, text), (args.tex, tex)) if not p.exists() or p.read_text(encoding="utf-8") != new]
        for path in stale:
            print(f"stale: {path.relative_to(REPO)}", file=sys.stderr)
        return 1 if stale else 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8")
    args.tex.parent.mkdir(parents=True, exist_ok=True)
    args.tex.write_text(tex, encoding="utf-8")
    print(f"wrote {args.out.relative_to(REPO)} ({len(results['display'])} display values)")
    print(f"wrote {args.tex.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
