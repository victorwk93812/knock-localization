#!/usr/bin/env python3
"""Collect every number the deck shows into data/results.json.

Sources, in this order of preference:

1. the bench logs in docs/bench/results/*.log (measured values);
2. sentences in docs/bench/STATUS.md, docs/bench/tests/t09_piezo_dc.md, the
   proposal, docs/app/benchmark1.md and host/live/README.md (values no log
   holds);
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
T09_PAGE = REPO / "docs" / "bench" / "tests" / "t09_piezo_dc.md"
PROPOSAL = REPO / "Final_Proposal_v2_EN.md"
BOARD_RS = REPO / "firmware" / "knock-bench" / "src" / "board.rs"

# The log of each test that the results README marks as the valid run.
VALID_LOGS = {
    "t02": "2026-12-05_131612_t02.log",
    "t03": "2026-12-05_131714_t03.log",
    "t04": "2026-12-05_132410_t04.log",
    "t05": "2026-12-05_133609_t05_verbose.log",
    "t06": "2026-12-05_165445_t06.log",
    # "The reference for T9". It was stopped with Ctrl+C and has no RESULT
    # line; the run after it (T09_PASS) has one.
    "t09": "2026-12-09_163206_t09.log",
}
T09_PASS = "2026-12-09_164852_t09.log"
# Runs quoted on the "what went wrong" slide.
OLD_T04 = "2026-12-03_t04_full.log"
OLD_T05 = "2026-12-04_t05_breadboard.log"
LAST_T05 = "2026-12-09_164726_t05_verbose.log"

# The one place where the piezo positions are defined (see that file).
PLATE_FIGURE = REPO / "figures" / "plate-layout.tex"

FIRMWARE_DOC = REPO / "docs" / "app" / "benchmark1.md"
HOST_DOC = REPO / "host" / "live" / "README.md"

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
    back = re.findall(r"(I\d): back in service after (\d+\.\d+) s", text)
    return {
        "bus_recoveries": int(errors.group(2)) if errors else 0,
        "back_in_service": {sensor: float(seconds) for sensor, seconds in back},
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


def parse_t09(name: str, needs_result: bool) -> dict:
    lines = log_lines(name)
    text = "\n".join(lines)
    idle = re.findall(r"INFO: A(\d): mean (\d+\.\d) counts \((\d+) mV\), RMS (\d+\.\d+),", text)
    if [k for k, *_ in idle] != ["0", "1", "2", "3"]:
        raise SourceError(f"{name}: expected the idle lines of A0..A3")
    limit = find(r"idle mean [\d.]+ counts \(expected (\d+) \+- (\d+);", text, "t09 idle limit")
    checks = re.findall(r"^(PASS|FAIL): A\d: idle (?:mean|RMS)", text, re.M)
    return {
        "log": name,
        "result": result_of(lines) if needs_result else None,
        "sample_rate": int(find(r"PASS: sample rate (\d+) S/s per channel", text, "t09 sample rate").group(1)),
        "idle_counts": [float(mean) for _, mean, _, _ in idle],
        "idle_mv": [int(mv) for _, _, mv, _ in idle],
        "idle_rms": [float(rms) for *_, rms in idle],
        "idle_limit_counts": [int(limit.group(1)), int(limit.group(2))],
        "rms_limit_counts": int(find(r"idle RMS [\d.]+ counts \(limit (\d+);", text, "t09 RMS limit").group(1)),
        "idle_checks_passed": checks.count("PASS"),
        "idle_checks": len(checks),
        "knocks": len(re.findall(r"^--- knock \d+ ", text, re.M)),
        "knocks_at_adc_rail": len(set(re.findall(r"^knock (\d+) A\d: .*AT ADC RAIL", text, re.M))),
    }


# --------------------------------------------------------------------------
# Benchmark 1: firmware and host program, written but not yet run on hardware
# --------------------------------------------------------------------------


def parse_benchmark1() -> dict:
    fw = re.sub(r"^> ?", "", FIRMWARE_DOC.read_text(encoding="utf-8"), flags=re.M)  # block quotes
    fw = re.sub(r"\s+", " ", fw)
    find(r"\*\*Not run on hardware yet\.\*\* It builds, and the decision and the line formats are unit-tested on a PC", fw, "firmware: status")
    window = find(r"4 samples before and 16 from the trigger on \(−10 ms … \+(\d+\.\d) ms at 400 Hz\)", fw, "firmware: window")
    rest = find(r"\| The rest of the window: (\d+) more samples at 400 Hz \| (\d+\.\d) ms \|", fw, "firmware: rest of the window")
    skew = find(r"the last sample of the latest one \| 0 … (\d\.\d) ms \|", fw, "firmware: sensor skew")
    wait = find(r"\| Waiting for the next readout round to start \| 0 … (\d+) ms \|", fw, "firmware: wait for the round")
    line = find(r"\| The `HIT` line: (\d) bytes at (\d+) baud \| (\d\.\d+) ms \|", fw, "firmware: HIT line")
    total = find(r"\*\*about (\d+) ms at best, (\d+) ms typical, (\d+) ms at worst\*\*", fw, "firmware: latency total")
    host = re.sub(r"\s+", " ", HOST_DOC.read_text(encoding="utf-8"))
    find(r"## Not yet tried on real hardware Everything above was developed with simulated and replayed lines only", host, "host: status")
    host_lat = find(r"without a screen, through the reader thread with a fake port, the median was (\d)–(\d) ms and the largest value (\d+) ms", host, "host: latency")
    return {
        "firmware": {
            "source": "docs/app/benchmark1.md",
            "run_on_hardware": False,
            "trigger_mg": float(find(r"more than \*\*(\d+) mg\*\* of dynamic acceleration", fw, "firmware: trigger").group(1)),
            "guard_ratio": float(find(r"at least \*\*(\d\.\d) ×\*\* the second largest", fw, "firmware: guard ratio").group(1)),
            "refractory_ms": int(find(r"No new knock is accepted for (\d+) ms after a trigger", fw, "firmware: refractory").group(1)),
            "window_after_ms": float(window.group(1)),
            "latency_quoted_ms": {
                "rest_of_window": float(rest.group(2)),
                "rest_of_window_samples": int(rest.group(1)),
                "sensor_skew_max": float(skew.group(1)),
                "wait_for_round_max": int(wait.group(1)),
                "hit_line": float(line.group(3)),
                "hit_line_bytes": int(line.group(1)),
                "best": int(total.group(1)),
                "typical": int(total.group(2)),
                "worst": int(total.group(3)),
            },
        },
        "host": {
            "source": "host/live/README.md",
            "run_on_hardware": False,
            "latency_median_ms": [int(host_lat.group(1)), int(host_lat.group(2))],
            "latency_max_ms": int(host_lat.group(3)),
            "latency_measured_with_display": False,
        },
    }


# --------------------------------------------------------------------------
# STATUS.md: the first piezo measurements (made before t09 logs were kept)
# --------------------------------------------------------------------------


def parse_status() -> dict:
    text = re.sub(r"\s+", " ", STATUS.read_text(encoding="utf-8"))
    before = find(r"With 1 MΩ the inputs idled at ([\d, ]+) mV", text, "STATUS: idle level with 1 MΩ")
    t00 = find(r"read (\d+)–(\d+) mV on the same wiring", text, "STATUS: t00 reading")
    after = find(r"idle mean ([\d., ]+) counts \(([\d, ]+) mV\), RMS (\d\.\d)–(\d\.\d) counts", text, "STATUS: idle level with 100 kΩ")
    radc = find(r"like a resistor of (\d(?:\.\d+)?)–(\d(?:\.\d+)?) MΩ to ground", text, "STATUS: equivalent resistance")
    cap = find(
        r"C = (\d)–(\d) pF, fitted to the measurements: (\d\.\d) pF fits the first network, (\d\.\d) pF the present one",
        text,
        "STATUS: fitted capacitance",
    )
    limit = find(r"The idle limit is now \*\*(\d+) ± (\d+) counts\*\*", text, "STATUS: idle limit")
    hp = find(r"high-pass corner with a (\d+)–(\d+) nF disc about (\d+)–(\d+) Hz \(was (\d+)–(\d+) Hz\)", text, "STATUS: high-pass corner")
    divider = find(r"the divider draws (\d+) µA \(was ([\d.]+) µA\)", text, "STATUS: divider current")
    old_hum = find(r"With the old 1 MΩ: about (\d+) counts peak-to-peak, idle RMS (\d+)", text, "STATUS: charger, old values")
    hum_rms = find(r"idle RMS ([\d., ]+) counts \(A2 fails the limit of (\d+)\)", text, "STATUS: charger, idle RMS")
    hum_trig = find(r"the trigger \((\d+) counts\) fires without any knock, about (\d+) times in roughly (\d+) s", text, "STATUS: charger, false triggers")
    hum_peak = find(r"with peak deviations of (\d+)–(\d+) counts", text, "STATUS: charger, peak deviation")
    battery = find(r"On battery with the same values: RMS (\d\.\d)–(\d\.\d) counts and no false triggers", text, "STATUS: battery")
    find(r"With the new limit, on battery, all idle checks pass \(log `results/" + re.escape(VALID_LOGS["t09"]) + r"`\)", text, "STATUS: t09 with the new limit")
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
        "setup_ns_80mhz": int(find(r"leaves (\d+) ns of data set-up time", text, "STATUS: set-up time").group(1)),
        "setup_ns_16mhz": int(find(r"At 16 MHz the values fit \((\d+) ns\)", text, "STATUS: set-up time at 16 MHz").group(1)),
    }
    return {
        "t09": {
            "source": "docs/bench/STATUS.md, notes on t09 (9 December 2026): the measurements before the t09 logs were kept",
            "before_mv": [int(x) for x in floats(before.group(1))],
            "after_counts": floats(after.group(1)),
            "after_mv": [int(x) for x in floats(after.group(2))],
            "after_rms_counts": [float(after.group(3)), float(after.group(4))],
            # as written in STATUS.md, so "2" stays "2" and "1.7" stays "1.7"
            "c_pf_range": [cap.group(1), cap.group(2)],
            "r_adc_mohm_range": [radc.group(1), radc.group(2)],
            "c_first_network_pf": float(cap.group(3)),
            "c_present_network_pf": float(cap.group(4)),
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
# The t09 page: the model of the ADC loading ("Why the bias is 100 kΩ")
# --------------------------------------------------------------------------


def parse_t09_page() -> dict:
    """What the t09 page says about the idle level, and how it labels each value.

    Three kinds of value, which the slide and the figure keep apart:
    measured (bench), a first estimate (bias resistor alone, from which the
    capacitance of the estimate was taken) and the full model (series
    resistor and the shared divider included).
    """
    text = re.sub(r"\s+", " ", T09_PAGE.read_text(encoding="utf-8"))
    c_range = find(r"C is the ADC's sampling capacitance, (\d)–(\d) pF, so R_adc is (\d(?:\.\d+)?)–(\d(?:\.\d+)?) MΩ", text, "t09 page: capacitance range")
    find(r"C is fitted to our measurements, not taken from the datasheet", text, "t09 page: the capacitance is fitted")
    measured = find(r"\*\*Measured with 1 MΩ\*\* in t09: ([\d, ]+) mV, about (\d\.\d+) V on average", text, "t09 page: measured, first network")
    estimate = find(
        r"\*\*First estimate\.\*\* The bias resistor alone against R_adc = (\d\.\d+) MΩ \((\d\.\d) pF\): [^=]*= (\d\.\d+) V\. "
        r"This is the estimate from which the (\d\.\d) pF was taken",
        text,
        "t09 page: first estimate",
    )
    full_first = find(
        r"\*\*Full model\.\*\* Idle level = [^=]*\. For the first network that is [^=]*= (\d\.\d+) V with the same (\d\.\d+) MΩ: "
        r"(\d+) % below the measured (\d\.\d+) V",
        text,
        "t09 page: full model, first network",
    )
    full_now = find(r"divider\*\* the full model gives [^=]*= (\d\.\d+) V \((\d+) counts\)", text, "t09 page: full model, present network")
    fits = find(
        r"Fitting the full model to each measured mean gives R_adc = (\d\.\d+) MΩ \((\d\.\d) pF\) for the first network "
        r"and (\d\.\d+) MΩ \((\d\.\d) pF\) for the present one; (\d\.\d) pF is neither",
        text,
        "t09 page: separate fits",
    )
    find(r'Read the figures as "5 to 6 pF"', text, "t09 page: how to read the capacitance")
    if not estimate.group(2) == estimate.group(4) == fits.group(5) or estimate.group(1) != full_first.group(2):
        raise SourceError("t09 page: the first estimate and the full model no longer use one capacitance")
    return {
        "source": "docs/bench/tests/t09_piezo_dc.md, section 'Why the bias is 100 kΩ'",
        "c_pf_range": [c_range.group(1), c_range.group(2)],
        "r_adc_mohm_range": [c_range.group(3), c_range.group(4)],
        "measured_first_mv": [int(x) for x in floats(measured.group(1))],
        "measured_first_mean_v": float(measured.group(2)),
        # the capacitance and resistance used by the estimate and by the full model
        "c_pf": float(estimate.group(2)),
        "r_adc_mohm": float(estimate.group(1)),
        "first_estimate_v": float(estimate.group(3)),
        "full_model_first_v": float(full_first.group(1)),
        "full_model_first_below_pct": int(full_first.group(3)),
        "full_model_present_v": float(full_now.group(1)),
        "full_model_present_counts": int(full_now.group(2)),
        # the full model fitted to each network separately
        "fit_first": {"r_adc_mohm": float(fits.group(1)), "c_pf": float(fits.group(2))},
        "fit_present": {"r_adc_mohm": float(fits.group(3)), "c_pf": float(fits.group(4))},
    }


# --------------------------------------------------------------------------
# Design values, each tied to the sentence of the proposal that states it
# --------------------------------------------------------------------------


def parse_design() -> dict:
    text = re.sub(r"\s+", " ", PROPOSAL.read_text(encoding="utf-8"))
    plate = find(r"acrylic sheet, \*\*(\d+) × (\d+) cm, (\d) mm thick\*\*", text, "proposal: plate")
    cell = find(r"3 × 3 grid of \*\*(\d+) × (\d\.\d+) cm\*\* cells", text, "proposal: cells")
    mass = find(r"The plate itself weighs only about \*\*(\d+) g\*\*", text, "proposal: plate mass")
    find(r"I5 \(−10, 6\.67\) I4 \(0, 6\.67\) I3 \(10, 6\.67\)", text, "proposal: top row")
    find(r"I6 \(−10, 0\) I8 \(0, 0\) I2 \(10, 0\)", text, "proposal: middle row")
    find(r"I7 \(−10,−6\.67\) I0 \(0,−6\.67\) I1 \(10,−6\.67\)", text, "proposal: bottom row")
    piezo = find(r"\*\*P0–P3:\*\* Φ27 piezo discs at \*\*\(±(\d+(?:\.\d+)?), ±(\d+(?:\.\d+)?)\) cm\*\*", text, "proposal: piezo positions")
    piezo_first = find(
        r"first planned at the four inner grid intersections, \(±(\d+(?:\.\d+)?), ±(\d+(?:\.\d+)?)\) cm", text, "proposal: first piezo positions"
    )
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
    win = find(
        r"accelerometers −(\d+) … \+(\d+(?:\.\d+)?) ms around the trigger "
        r"\(at 400 Hz: (\d+) samples before the trigger and (\d+) from it on\); piezos −(\d+) … \+(\d+) ms",
        text,
        "proposal: windows",
    )
    guard = find(r"\(r ≈ (\d\.\d)–(\d\.\d), tuned on data\)", text, "proposal: ratio guard")
    floor = find(r"has a mean error of ≈ \*\*(\d\.\d) cm\*\*", text, "proposal: quantization floor")
    acc = find(r"\*\*Benchmark 1:\*\* ≥ (\d+) % zone accuracy", text, "proposal: accuracy criterion")
    lat = find(r"\*\*Latency:\*\* ≤ (\d+) ms knock", text, "proposal: latency criterion")
    target = find(r"Target: median error ≤ (\d) cm", text, "proposal: Benchmark 2 target")
    grid = find(r"\*\*Test grid:\*\* (\d) × (\d) points", text, "proposal: test grid")
    grid_xy = find(r"x ∈ \{([^}]*)\} cm, y ∈ \{([^}]*)\} cm \((\d+) points", text, "proposal: test points")
    knocks = find(r"\*\*(\d+) knocks per point\*\*.*?≈ (\d+) knocks", text, "proposal: dataset size")
    spacing = find(r"neighboring sensors are only (\d\.\d)–(\d+) cm apart", text, "proposal: sensor spacing")
    refractory = find(r"\*\*Refractory period:\*\* ~(\d+) ms", text, "proposal: refractory period")
    return {
        "plate_cm": [int(plate.group(1)), int(plate.group(2))],
        "plate_mm": int(plate.group(3)),
        "cell_cm": [int(cell.group(1)), float(cell.group(2))],
        "plate_mass_g": int(mass.group(1)),
        # as written in the proposal, so "5" stays "5" and "3.33" stays "3.33"
        "piezo_xy_cm": [piezo.group(1), piezo.group(2)],
        "piezo_xy_first_cm": [piezo_first.group(1), piezo_first.group(2)],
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
        "accel_window_ms": [-int(win.group(1)), float(win.group(2))],
        "accel_window_samples": [int(win.group(3)), int(win.group(4))],
        "piezo_window_ms": [-int(win.group(5)), int(win.group(6))],
        "guard_r": [float(guard.group(1)), float(guard.group(2))],
        "floor_cm_quoted": float(floor.group(1)),
        "accuracy_criterion_pct": int(acc.group(1)),
        "latency_criterion_ms": int(lat.group(1)),
        "b2_target_cm": int(target.group(1)),
        "test_grid": [int(grid.group(1)), int(grid.group(2))],
        "test_grid_x_cm": floats(grid_xy.group(1).replace("−", "-")),
        "test_grid_y_cm": floats(grid_xy.group(2).replace("−", "-")),
        "test_points": int(grid_xy.group(3)),
        "knocks_per_point": int(knocks.group(1)),
        "dataset_knocks": int(knocks.group(2)),
        "sensor_spacing_cm": [float(spacing.group(1)), int(spacing.group(2))],
        "refractory_ms": int(refractory.group(1)),
        "supply_v": 3.3,
        "adc_bits": 12,
    }


def parse_layout(design: dict) -> dict:
    """Where the piezo discs and the feet are: figures/plate-layout.tex.

    The positions were decided on 10 December 2026, and the figure source is
    the one place that defines them for the slides. The proposal states the
    same positions; its sentence is kept beside them and a test compares the
    two, so a move made in only one place is caught.
    """
    text = PLATE_FIGURE.read_text(encoding="utf-8")

    def macro(name: str) -> str:
        return find(r"\\newcommand\\" + name + r"\{([\d.]+)\}", text, f"plate-layout.tex: \\{name}").group(1)

    return {
        "source": "figures/plate-layout.tex",
        "piezo_xy_cm": [macro("pzx"), macro("pzy")],
        "piezo_xy_cm_proposal": design["piezo_xy_cm"],
        "foot_cm": macro("footsize"),
        "foot_inset_cm": macro("footinset"),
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
    t03, t04, t05, t06, t09 = logs["t03"], logs["t04"], logs["t05"], logs["t06"], logs["t09"]
    return {
        "T1": {"state": "run", "text": "On the board; no log saved", "source": "STATUS.md, sensor bus notes"},
        "T2": {"state": "pass", "text": f"{logs['t02']['channels_ok']} channels and I8 found", "source": logs["t02"]["log"]},
        "T3": {"state": "pass", "text": f"{t03['errors']} errors in {t03['transfers']:,} transfers".replace(",", "\u00a0"), "source": t03["log"]},
        "T4": {"state": "pass", "text": f"{t04['overflows']} overflows in {t04['duration_s'] // 60} min", "source": t04["log"]},
        "T5": {"state": "part", "text": "Rate part valid; knock part waits for the plate", "source": t05["log"] + ", results/README.md"},
        "T6": {"state": "part", "text": f"Breadboard reference {t06['median_mg']:.2f} mg; repeat on the plate", "source": t06["log"]},
        "T7": {"state": "todo", "text": "Not run: needs the assembled plate", "source": "docs/bench/README.md §4"},
        "T8": {"state": "todo", "text": "Not run: no spare module", "source": "STATUS.md, modules"},
        "T9": {
            "state": "pass",
            "text": f"Idle {min(t09['idle_counts']):.0f}–{max(t09['idle_counts']):.0f} counts, noise at most {max(t09['idle_rms']):.1f} counts RMS; on battery",
            "source": f"{t09['log']}, {logs['t09_pass']['log']}, CHECKLIST.md",
        },
        "T10": {"state": "todo", "text": "Not run: needs the piezos on the plate", "source": "tests/t10_piezo_time.md"},
        "T11": {"state": "todo", "text": "Not run: needs the piezos on the plate", "source": "tests/t10_piezo_time.md"},
        "T12": {"state": "todo", "text": "Not run: firmware and avatar are written, not yet on the board", "source": "docs/app/benchmark1.md, host/live/README.md"},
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


def dilution(x: float, y: float, discs: list[tuple[float, float]]) -> float:
    """Geometric factor of the arrival-time method at (x, y).

    Position error = this factor × wave speed × timing error, for independent
    timing errors on the discs (the report's section on Benchmark 2):
    sqrt of the xx and yy entries of (GᵀG)⁻¹, where row j of G is
    (u_jx, u_jy, 1) and u_j is the unit vector from disc j to the knock.
    """
    rows = []
    for px, py in discs:
        d = math.hypot(x - px, y - py)
        rows.append(((x - px) / d, (y - py) / d, 1.0))
    a, b, c = (sum(r[0] * r[k] for r in rows) for k in range(3))
    _, d, e = (sum(r[1] * r[k] for r in rows) for k in range(3))
    f = sum(r[2] * r[2] for r in rows)
    # symmetric 3 × 3 matrix [[a, b, c], [b, d, e], [c, e, f]]: two diagonal
    # entries of its inverse, by cofactors
    det = a * (d * f - e * e) - b * (b * f - e * c) + c * (b * e - d * c)
    return math.sqrt(((d * f - e * e) + (a * f - c * c)) / det)


def dilution_median(xy: tuple[float, float], grid_x: list[float], grid_y: list[float]) -> float:
    """Median of the factor over the test grid, for discs at (±x, ±y)."""
    px, py = xy
    discs = [(-px, py), (px, py), (px, -py), (-px, -py)]
    values = sorted(dilution(x, y, discs) for x in grid_x for y in grid_y)
    mid = len(values) // 2
    return values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2


def calc(design: dict, logs: dict, status: dict, page: dict, b1: dict, layout: dict) -> dict:
    t04, t09 = logs["t04"], status["t09"]
    # Arrival-time geometry: the first disc positions (the inner grid
    # crossings) against the present ones, over the 35 test points.
    first_xy = (design["cell_cm"][0] / 2, design["plate_cm"][1] / 6)
    now_xy = tuple(float(v) for v in layout["piezo_xy_cm"])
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
    # ADC loading: R = 1 / (f C). The t09 page works with one capacitance
    # (that of its first estimate) and says it is a compromise.
    f_adc = design["adc_ks_per_channel"] * 1e3
    r_adc = 1 / (f_adc * page["c_pf"] * 1e-12)
    r_bias_old = design["first_bias_mohm"] * 1e6
    # First estimate: the bias resistor alone against R_adc.
    first_estimate = vmid * r_adc / (r_adc + r_bias_old)
    # Full model: series resistor, bias resistor, and the divider's source
    # resistance (R/2), which the four channels share, so it counts 4 times.
    r_src = r_div[0] * r_div[1] / (r_div[0] + r_div[1])
    r_div_old = [r * 1e3 for r in design["first_divider_kohm"]]
    r_src_old = r_div_old[0] * r_div_old[1] / (r_div_old[0] + r_div_old[1])
    path_old = r_series + r_bias_old + 4 * r_src_old
    path = r_series + r_bias + 4 * r_src
    before = vmid * r_adc / (r_adc + path_old)
    after = vmid * r_adc / (r_adc + path)
    # The full model solved for R_adc at each measured mean (in volts, as the
    # sources give them). The present network fixes it poorly: its level is
    # close to VMID, so 1 mV moves the result by about 0.01 MΩ.
    mean_old = sum(t09["before_mv"]) / len(t09["before_mv"]) / 1e3
    mean_now = sum(t09["after_mv"]) / len(t09["after_mv"]) / 1e3
    r_fit_old = mean_old * path_old / (vmid - mean_old)
    r_fit_now = mean_now * path / (vmid - mean_now)
    full_scale = 2 ** design["adc_bits"] - 1
    # Benchmark 1.
    floor = mean_distance_to_centre(*design["cell_cm"])
    # Latency of the firmware, the budget of docs/app/benchmark1.md redone
    # with the loop times of the t04 log: from the first sample over the
    # threshold to the last byte of the HIT line.
    quoted = b1["firmware"]["latency_quoted_ms"]
    sample_ms = 1e3 / design["odr_hz"]
    rest_ms = quoted["rest_of_window_samples"] * sample_ms
    period = design["readout_period_ms"]
    loop_min_ms, loop_max_ms = t04["loop_min_us"] / 1e3, t04["loop_max_us"] / 1e3
    hit_line_ms = quoted["hit_line_bytes"] * 10 / design["baud"] * 1e3
    fw_best = rest_ms + loop_min_ms + hit_line_ms
    fw_worst = rest_ms + sample_ms + period + loop_max_ms + hit_line_ms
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
        "r_adc_mohm_range": sorted(1 / (f_adc * int(c) * 1e-12) / 1e6 for c in t09["c_pf_range"]),
        "idle_first_estimate_v": first_estimate,
        "idle_before_v": before,
        "idle_after_v": after,
        "idle_after_counts": after / vdd * full_scale,
        "idle_before_mean_v": mean_old,
        "idle_after_mean_v": mean_now,
        "r_adc_fit_first_mohm": r_fit_old / 1e6,
        "r_adc_fit_present_mohm": r_fit_now / 1e6,
        "c_fit_first_pf": 1e12 / (f_adc * r_fit_old),
        "c_fit_present_pf": 1e12 / (f_adc * r_fit_now),
        "mv_per_count": 1e3 * vdd / full_scale,
        "floor_cm": floor,
        "latency": {
            "rest_of_window_ms": rest_ms,
            "sensor_skew_max_ms": sample_ms,
            "wait_for_round_max_ms": period,
            "loop_min_ms": loop_min_ms,
            "loop_max_ms": loop_max_ms,
            "hit_line_ms": hit_line_ms,
            "firmware_best_ms": fw_best,
            "firmware_worst_ms": fw_worst,
            "left_after_firmware_worst_ms": design["latency_criterion_ms"] - fw_worst,
        },
        "guard": guard,
        "dilution": {
            "first_xy_cm": list(first_xy),
            "now_xy_cm": list(now_xy),
            "median_first": dilution_median(first_xy, design["test_grid_x_cm"], design["test_grid_y_cm"]),
            "median_now": dilution_median(now_xy, design["test_grid_x_cm"], design["test_grid_y_cm"]),
            "points": len(design["test_grid_x_cm"]) * len(design["test_grid_y_cm"]),
        },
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


def display(design: dict, logs: dict, status: dict, page: dict, b1: dict, layout: dict, c: dict) -> dict:
    t02, t03, t04, t05, t06 = (logs[k] for k in ("t02", "t03", "t04", "t05", "t06"))
    t09, t00 = status["t09"], status["t00"]
    t9 = logs["t09"]
    old4, old5, last5 = logs["t04_first"], logs["t05_first"], logs["t05_last"]
    fw, fw_lat, host = b1["firmware"], b1["firmware"]["latency_quoted_ms"], b1["host"]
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
        "plate.piezo_xy": f"(±{layout['piezo_xy_cm'][0]}, ±{layout['piezo_xy_cm'][1]})",
        "plate.piezo_xy_first": f"(±{c['dilution']['first_xy_cm'][0]:g}, ±{c['dilution']['first_xy_cm'][1]:.2f})",
        "plate.foot_cm": layout["foot_cm"],
        "dop.first": f"{c['dilution']['median_first']:.1f}",
        "dop.now": f"{c['dilution']['median_now']:.2f}",
        "dop.points": str(c["dilution"]["points"]),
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
        # the run of 9 December, in which the recovery paths ran for the first time
        "last.t05_result": last5["result"],
        "last.t05_errors": str(last5["i2c_errors"]),
        "last.t05_recoveries": str(last5["bus_recoveries"]),
        "last.t05_reinit": str(len(last5["back_in_service"])),
        # both in the order in which they came back
        "last.t05_sensors": " and ".join(k for k, _ in sorted(last5["back_in_service"].items(), key=lambda kv: kv[1])),
        "last.t05_back_s": " and ".join(f"{s:.2f}" for s in sorted(last5["back_in_service"].values())),
        # t09 with the new limit, on battery
        "t09.result": logs["t09_pass"]["result"],
        "t09.rate": thousands(t9["sample_rate"]),
        "t09.idle_min": f"{min(t9['idle_counts']):.0f}",
        "t09.idle_max": f"{max(t9['idle_counts']):.0f}",
        "t09.rms_max": f"{max(t9['idle_rms']):.1f}",
        "t09.rms_limit": str(t9["rms_limit_counts"]),
        "t09.knocks": str(t9["knocks"]),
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
        # ADC loading. Three kinds of value: measured (the *_mv and *_counts
        # keys), the first estimate, and the full model.
        "adc.c_range": f"{t09['c_pf_range'][0]}–{t09['c_pf_range'][1]}",
        "adc.r_range": f"{t09['r_adc_mohm_range'][0]}–{t09['r_adc_mohm_range'][1]}",
        "adc.c_first_pf": f"{t09['c_first_network_pf']:.1f}",
        "adc.c_now_pf": f"{t09['c_present_network_pf']:.1f}",
        "adc.c_pf": f"{page['c_pf']:.1f}",
        "adc.r_mohm": f"{c['r_adc_mohm']:.2f}",
        "adc.first_estimate_v": f"{c['idle_first_estimate_v']:.2f}",
        "adc.before_model_v": f"{c['idle_before_v']:.2f}",
        "adc.before_mean_v": f"{page['measured_first_mean_v']:.3f}",
        "adc.model_below_pct": str(page["full_model_first_below_pct"]),
        "adc.before_mv_min": str(min(t09["before_mv"])),
        "adc.before_mv_max": str(max(t09["before_mv"])),
        "adc.t00_mv": f"{t00['piezo_mv'][0]}–{t00['piezo_mv'][1]}",
        "adc.after_model_v": f"{c['idle_after_v']:.2f}",
        "adc.after_mv_min": str(min(t9["idle_mv"])),
        "adc.after_mv_max": str(max(t9["idle_mv"])),
        "adc.after_counts_min": f"{min(t9['idle_counts']):.0f}",
        "adc.after_counts_max": f"{max(t9['idle_counts']):.0f}",
        "adc.after_rms": f"{min(t9['idle_rms']):.1f}–{max(t9['idle_rms']):.1f}",
        "adc.limit": f"{t9['idle_limit_counts'][0]} ± {t9['idle_limit_counts'][1]}",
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
        "b1.trigger_mg": f"{fw['trigger_mg']:.0f}",
        "b1.ratio": f"{fw['guard_ratio']}",
        "b1.refractory_ms": str(fw["refractory_ms"]),
        "b1.window_after_ms": f"{fw['window_after_ms']}",
        "lat.rest_ms": f"{lat['rest_of_window_ms']:.1f}",
        "lat.skew_ms": f"{lat['sensor_skew_max_ms']:.1f}",
        "lat.wait_ms": str(lat["wait_for_round_max_ms"]),
        "lat.loop_min_ms": f"{lat['loop_min_ms']:.1f}",
        "lat.loop_max_ms": f"{lat['loop_max_ms']:.1f}",
        "lat.line_ms": f"{lat['hit_line_ms']:.2f}",
        # the totals as docs/app/benchmark1.md states them (tests check that
        # the sums above agree with them)
        "lat.fw_best": str(fw_lat["best"]),
        "lat.fw_typical": str(fw_lat["typical"]),
        "lat.fw_worst": str(fw_lat["worst"]),
        "lat.left_ms": str(design["latency_criterion_ms"] - fw_lat["worst"]),
        "lat.host_median": f"{host['latency_median_ms'][0]}–{host['latency_median_ms'][1]}",
        "lat.host_max": str(host["latency_max_ms"]),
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
        "numRadcRange": d["adc.r_range"],
        "numCadc": d["adc.c_pf"],
        "numVmid": d["fe.vmid"],
        "numFirstEstimate": d["adc.first_estimate_v"],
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
        "t09": parse_t09(VALID_LOGS["t09"], needs_result=False),
        "t09_pass": parse_t09(T09_PASS, needs_result=True),
        "t04_first": parse_t04(OLD_T04),
        "t05_first": parse_t05(OLD_T05),
        "t05_last": parse_t05(LAST_T05),
    }
    status = parse_status()
    page = parse_t09_page()
    design = parse_design()
    b1 = parse_benchmark1()
    layout = parse_layout(design)
    c = calc(design, logs, status, page, b1, layout)
    return {
        "meta": {
            "generated_by": "slides/progress-1/tools/build_numbers.py",
            "sources": [
                "docs/bench/results/*.log",
                "docs/bench/STATUS.md",
                "docs/bench/tests/t09_piezo_dc.md",
                "Final_Proposal_v2_EN.md",
                "firmware/knock-bench/src/board.rs (pin map)",
                "docs/app/benchmark1.md",
                "host/live/README.md",
            ],
        },
        "logs": logs,
        "status": status,
        "t09_page": page,
        "design": design,
        "benchmark1": b1,
        "layout": layout,
        "calc": c,
        "tables": parse_tables(),
        "tests": test_status(logs, status),
        "display": display(design, logs, status, page, b1, layout, c),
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
