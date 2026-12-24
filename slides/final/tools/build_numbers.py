#!/usr/bin/env python3
"""Collect every number the deck shows into data/results.json.

Sources, in this order of preference:

1. the bench logs in docs/bench/results/*.log and the evaluation result of
   Benchmark 1 in docs/app/results/ (measured values);
2. sentences in docs/bench/STATUS.md, docs/bench/tests/t09_piezo_dc.md, the
   proposal, docs/app/benchmark1.md and host/live/README.md (values no log
   holds);
3. data/manual.json: values typed by hand, with their source, because the
   recordings behind them are not in the repository (T7, the first live
   sessions, the study of the T7 windows);
4. arithmetic on 1 to 3, done here and nowhere else.

A value from 2 is read with a regular expression. If the sentence it comes
from changes, the expression stops matching and this script fails, which is
the point: the deck must not keep a number its source no longer states.

This is the final deck's own copy of the progress deck's builder: the values
of the hardware and Benchmark 1 slides are read as there, and the second half
adds the acquisition paths, the idle recording, t10, the later Benchmark 1
runs, knock_collect after pull request #49, and the Benchmark 2 results once
tools/import_b2.py has imported them. It does not write figures/numbers.tex;
the progress deck does.

Run from anywhere:  python3 slides/final/tools/build_numbers.py
Standard library only.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

from import_b2 import best_method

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

# The tests repeated on the assembled plate, 16 December 2026.
PLATE_LOGS = {
    "t02": "2026-12-16_111329_t02_glued.log",
    "t09": "2026-12-16_111424_t09_glued.log",
    "t06": "2026-12-16_111549_t06_glued.log",
    "t05": "2026-12-16_112517_t05_verbose_glued.log",
}

# Benchmark 1: the result file of host/live/evaluate.py (its two path fields
# reduced to file names), and the values typed by hand.
EVAL = REPO / "docs" / "app" / "results" / "2026-12-16_152935_eval.json"
MANUAL_P1 = REPO / "slides" / "progress-1" / "data" / "manual.json"   # T7, live sessions, T7 study
MANUAL = DECK / "data" / "manual.json"                                 # values typed for this deck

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
        "saturation_limit_g": float(find(r"knocks saturated an axis \(>= (\d+\.\d) g\)", text, "t05 saturation limit").group(1)),
        "reinitialised": int(m.group(1)) if (m := re.search(r"\((\d+) re-initialised during the run\)", text)) else None,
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
    # Since 10 December the test counts one-sample spikes in phase 1 and names
    # its trigger; older logs have neither line.
    spikes = re.findall(r"INFO: A(\d): (\d+) one-sample spikes over (\d+) counts \((\d+) per second\), largest (\d+) counts", text)
    trigger = re.search(r"threshold (\d+) counts\)", text)
    return {
        "log": name,
        "result": result_of(lines) if needs_result else None,
        "spikes_per_second": [int(rate) for _, _, _, rate, _ in spikes],
        "spike_largest_counts": [int(largest) for *_, largest in spikes],
        "trigger_counts": int(trigger.group(1)) if trigger else None,
        "armed_before_first_knock_s": armed_before_first_knock(name),
        "channels_at_adc_rail": sorted({f"A{k}" for k in re.findall(r"^knock \d+ A(\d): .*AT ADC RAIL", text, re.M)}),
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


def armed_before_first_knock(name: str) -> float | None:
    """Seconds between the start of t09's phase 2 (trigger armed) and the
    first knock, from the log's time stamps; None if the log has neither."""
    armed = first = None
    for line in (LOGS / name).read_text(encoding="utf-8").splitlines():
        stamp = re.match(r"(\d+\.\d+) \[", line)
        if stamp and armed is None and "INFO: phase 2:" in line:
            armed = float(stamp.group(1))
        if stamp and first is None and "--- knock 1 " in line:
            first = float(stamp.group(1))
    return None if armed is None or first is None else first - armed


# --------------------------------------------------------------------------
# Benchmark 1: the firmware's page (settings of the default build, the early
# RMS behind its switch, the latency budget) and the host program's page.
# What ran on the board is in parse_eval and data/manual.json.
# --------------------------------------------------------------------------


def parse_benchmark1() -> dict:
    fw = re.sub(r"^> ?", "", FIRMWARE_DOC.read_text(encoding="utf-8"), flags=re.M)  # block quotes
    fw = re.sub(r"\s+", " ", fw)
    find(r"\*\*State on \d+ December 2026\.\*\* The default build is the \*\*demo configuration\*\*", fw, "firmware: the default build")
    find(r"the \*\*early RMS\*\*, is in the firmware behind the Cargo feature `early-rms`\. It ran on the board on 17 December 2026 and showed \*\*no clear advantage\*\* over the peak, which stays the default", fw, "firmware: status of the early RMS")
    find(r"\| `EARLY_RMS` \| `false`; `true` with `--features early-rms` \|", fw, "firmware: the switch is off by default")
    ratios = find(r"at least \*\*(\d\.\d+) ×\*\* the second largest \((\d\.\d+) × with the early RMS\)", fw, "firmware: guard ratios")
    samples = find(r"\| `FEATURE_SAMPLES` \| (\d) samples \((\d+) ms\) \|", fw, "firmware: samples of the early RMS")
    gains_peak = find(r"\| `GAINS_PEAK` \| ([\d., ]+) \|", fw, "firmware: gains of the default build")
    find(r"\| `GAINS_EARLY_RMS` \| all 1\.0 \|", fw, "firmware: gains of the early RMS")
    if (find(r"\| `RATIO_PEAK` \| (\d\.\d+) \|", fw, "firmware: RATIO_PEAK").group(1), find(r"\| `RATIO_EARLY_RMS` \| (\d\.\d+) \|", fw, "firmware: RATIO_EARLY_RMS").group(1)) != ratios.groups():
        raise SourceError("docs/app/benchmark1.md: the ratios in the text and in the settings table differ")
    banner = find(r"# knock_live (\d\.\d\.\d) thr_mg=[\d.]+ ratio=[\d.]+ gains=[\d.,]+ feature=peak", fw, "firmware: settings line of the default build")
    # the study of the T7 windows without the discarded I5 recording, as the page states it
    study = find(
        r"\((\d+) knocks\) the peak names the knocked sensor in (\d+) \([\d.]+ %\) and the energy over samples 0…3 in (\d+) \([\d.]+ %\); "
        r"the guard at (\d\.\d) gives (\d+) correct, (\d+) uncertain and none wrong",
        fw,
        "firmware: the study without the discarded recording",
    )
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
            # the default build: the settings that ran on the board on 16 December
            "version": banner.group(1),
            "default_feature": "peak",
            "gains_peak": floats(gains_peak.group(1)),
            # the second feature, behind the switch EARLY_RMS
            "early_rms": {
                "default": False,
                "run_on_the_board": False,
                "samples": int(samples.group(1)),
                "window_ms": int(samples.group(2)),
                "guard_ratio": float(ratios.group(2)),
                "gains": "all 1.0",
                "study_as_the_page_states_it": {
                    "knocks": int(study.group(1)),
                    "peak_whole_window": int(study.group(2)),
                    "energy_first_4_samples": int(study.group(3)),
                    "guard": {"ratio": float(study.group(4)), "correct": int(study.group(5)), "uncertain": int(study.group(6)), "wrong": 0},
                },
            },
            "trigger_mg": float(find(r"more than \*\*(\d+) mg\*\* of dynamic acceleration", fw, "firmware: trigger").group(1)),
            "guard_ratio": float(ratios.group(1)),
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
            "latency_median_ms": [int(host_lat.group(1)), int(host_lat.group(2))],
            "latency_max_ms": int(host_lat.group(3)),
            "latency_measured_with_display": False,
        },
    }


# --------------------------------------------------------------------------
# Benchmark 1 on the plate: the evaluation of 16 December 2026
# --------------------------------------------------------------------------


def parse_eval() -> dict:
    """The result file of host/live/evaluate.py, with its score recomputed.

    The file holds every trial (asked zone, reported zone or null for `?`,
    the nine values c_i · A_i), so the counts on the slide are counted here
    and compared with the score the file states.
    """
    data = json.loads(EVAL.read_text(encoding="utf-8"))
    name = EVAL.relative_to(REPO).as_posix()
    if data.get("kind") != "knock_live evaluation" or data.get("format") != 1:
        raise SourceError(f"{name}: not a knock_live evaluation of format 1")
    for field in ("log", "labels"):
        if "/" in data[field] or "\\" in data[field]:
            raise SourceError(f"{name}: the field {field!r} holds a path; reduce it to the file name before committing")
    trials = data["trials"]
    zones = range(9)
    confusion = [[sum(1 for t in trials if t["target"] == k and t["predicted"] == j) for j in zones] for k in zones]
    uncertain = [sum(1 for t in trials if t["target"] == k and t["predicted"] is None) for k in zones]
    score = data["score"]
    counted = {
        "trials": len(trials),
        "correct": sum(confusion[k][k] for k in zones),
        "uncertain": sum(uncertain),
        "confusion_rows_knocked_columns_reported": confusion,
        "uncertain_by_knocked_zone": uncertain,
    }
    for key, value in counted.items():
        if score[key] != value:
            raise SourceError(f"{name}: score.{key} is {score[key]!r}, the trials give {value!r}")
    if data["requests_done"] != len(trials) or score["answered"] != len(trials) - sum(uncertain):
        raise SourceError(f"{name}: the number of trials does not match the header")
    return {
        "source": name,
        "started": data["started"],
        "per_zone": data["per_zone"],
        "order": data["order"],
        "settings": {"thr_mg": data["settings"]["thr_mg"], "ratio": data["settings"]["ratio"], "gains": data["settings"]["gains"]},
        "watchdog_restarts": data["watchdog_restarts"],
        "skipped": data["skipped"],
        "redone": data["redone"],
        "ignored_hits": data["ignored_hits"],
        "bad_lines": data["bad_lines"],
        "knocks": len(trials),
        "correct": counted["correct"],
        "uncertain": counted["uncertain"],
        "wrong": len(trials) - counted["correct"] - counted["uncertain"],
        "confusion": confusion,
        "uncertain_by_zone": uncertain,
        "mean_error_cm_stated": score["mean_error_cm"],
        "saturated_knocks": sum(1 for t in trials if t["saturated"]),
        # the nine values c_i · A_i of every knock, for the guard replay in calc()
        "trials": [{"target": t["target"], "predicted": t["predicted"], "values_mg": t["amplitudes_mg"]} for t in trials],
    }


def parse_manual() -> dict:
    """data/manual.json: T7, the first live sessions, the study of the T7 windows."""
    manual = json.loads(MANUAL_P1.read_text(encoding="utf-8"))
    for key in ("t07", "live", "board_now", "feature_study"):
        if key not in manual or "source" not in manual[key]:
            raise SourceError(f"data/manual.json: {key} is missing or has no source")
    for key, gains in (("t07", manual["t07"]["gains_solver"]), ("board_now", manual["board_now"]["gains"])):
        if len(gains) != 9:
            raise SourceError(f"data/manual.json: {key} does not list nine gains")
    return manual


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
    spike_storm = find(r'Phase 2 reported (\d+) "knocks" in (\d+) s', text, "STATUS: false knocks from the spikes")
    spike_rule = find(r"on the same side, for \*\*(\d) consecutive samples\*\*", text, "STATUS: three-sample trigger")
    find(r"\*\*The source is not known\.\*\*", text, "STATUS: source of the spikes")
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
        "spikes": {
            "source": "docs/bench/STATUS.md, note of 10 December 2026 on t09",
            "false_knocks": int(spike_storm.group(1)),
            "false_knock_seconds": int(spike_storm.group(2)),
            "trigger_samples": int(spike_rule.group(1)),
            "source_known": False,
        },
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
    t7_limit = find(r"Spread after calibration < (\d+) %", text, "proposal: T7 criterion")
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
        "t7_spread_limit_pct": int(t7_limit.group(1)),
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


def test_status(design: dict, logs: dict, status: dict, plate: dict, ev: dict, manual: dict) -> dict:
    t03, t04, t09 = logs["t03"], logs["t04"], logs["t09"]
    p05, p06, p09 = plate["t05"], plate["t06"], plate["t09"]
    t07 = manual["t07"]
    return {
        "T1": {"state": "run", "text": "On the board; no log saved", "source": "STATUS.md, sensor bus notes"},
        "T2": {
            "state": "pass",
            "text": f"{plate['t02']['channels_ok']} channels and I8 found, also after gluing",
            "source": f"{logs['t02']['log']}, {plate['t02']['log']}",
        },
        "T3": {"state": "pass", "text": f"{t03['errors']} errors in {t03['transfers']:,} transfers".replace(",", "\u00a0"), "source": t03["log"]},
        "T4": {"state": "pass", "text": f"{t04['overflows']} overflows in {t04['duration_s'] // 60} min", "source": t04["log"]},
        "T5": {
            "state": "pass",
            "text": f"On the plate: {p05['saturated_knocks']} of {p05['knocks']} hard knocks saturated; worst {p05['worst_peak_g']:.1f} g",
            "source": p05["log"],
        },
        "T6": {"state": "pass", "text": f"On the plate: median {p06['median_mg']:.2f} mg, noisiest {p06['noisiest_mg']:.2f} mg", "source": p06["log"]},
        "T7": {
            "state": "fail",
            "text": f"Run on the plate; corner spread {t07['centre_after_calibration']['corner_spread_pct']} %, limit {design['t7_spread_limit_pct']} %",
            "source": "slides/progress-1/data/manual.json (recordings not in the repository)",
        },
        "T8": {"state": "todo", "text": "Not run: no spare module", "source": "STATUS.md, modules"},
        "T9": {
            "state": "pass",
            "text": "Idle checks pass, also on the plate; knocks above a disc reach the ADC limits",
            "source": f"{t09['log']}, {logs['t09_pass']['log']}, {p09['log']}",
        },
        "T10": {"state": "run", "text": "On the plate, 18 December: arrival order right in 10 of 10 (slide 16)", "source": "docs/bench/STATUS.md, notes on t10"},
        "T11": {"state": "todo", "text": "Not run yet; the plate is ready for it", "source": "docs/ROADMAP.md, step 3"},
        "T12": {
            "state": "part",
            "text": f"Benchmark 1 has run ({ev['correct']} of {ev['knocks']} right); latency and false triggers not measured",
            "source": f"{ev['source']}; docs/ROADMAP.md, step 8",
        },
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


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval (95 % by default) for k successes in n trials."""
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return centre - half, centre + half


def decide(values: list[float], ratio: float) -> int | None:
    """The firmware's rule on one knock: the largest value wins if it is at
    least `ratio` times the second largest; otherwise None (`HIT:?`)."""
    order = sorted(range(len(values)), key=lambda i: values[i], reverse=True)
    return order[0] if values[order[0]] >= ratio * values[order[1]] else None


def replay(trials: list[dict], ratio: float, rescale: list[float] | None = None) -> dict:
    """The recorded knocks decided again with another ratio, or other gains
    (`rescale[i]` = new gain / gain of the recording)."""
    out = {"correct": 0, "uncertain": 0, "wrong": 0}
    for trial in trials:
        values = trial["values_mg"] if rescale is None else [v * k for v, k in zip(trial["values_mg"], rescale)]
        zone = decide(values, ratio)
        out["uncertain" if zone is None else "correct" if zone == trial["target"] else "wrong"] += 1
    return out


def median(values: list[float]) -> float:
    values = sorted(values)
    mid = len(values) // 2
    return values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2


# Cell of each zone as (column, row) steps from the centre cell: I0 is the
# middle of the bottom row, I1 to I7 follow counter-clockwise, I8 is the centre.
ZONE_CELL = [(0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, 0)]


def calc_plate(design: dict, bench_t09: dict, plate: dict, ev: dict, manual: dict) -> dict:
    """Arithmetic on the measurements of 16 December and the study of 17 December."""
    t06 = plate["t06"]
    thr = ev["settings"]["thr_mg"]
    n, right = ev["knocks"], ev["correct"]
    answered = n - ev["uncertain"]
    low, high = wilson(right, n)
    # Error as evaluate.py defines it: distance between the centres of the
    # reported and the knocked cell, mean over the answered knocks.
    width, height = design["cell_cm"][0], design["plate_cm"][1] / 3
    centre = [(cx * width, cy * height) for cx, cy in ZONE_CELL]
    distances = [math.dist(centre[t["target"]], centre[t["predicted"]]) for t in ev["trials"] if t["predicted"] is not None]
    second = [sorted(t["values_mg"])[-2] / max(t["values_mg"]) for t in ev["trials"]]
    zone_right = [ev["confusion"][k][k] for k in range(9)]
    now, was, solver = manual["board_now"]["gains"], ev["settings"]["gains"], manual["t07"]["gains_solver"]
    study = manual["feature_study"]
    centre_check = manual["t07"]["centre_after_calibration"]
    sample_ms = 1e3 / design["odr_hz"]
    return {
        "plate": {
            "trigger_mg": thr,
            "trigger_over_median_noise": thr / t06["median_mg"],
            "trigger_over_noisiest": thr / t06["noisiest_mg"],
            # A2 idles lower on the plate than on the breadboard
            "a2_idle_drop_counts": bench_t09["idle_counts"][2] - plate["t09"]["idle_counts"][2],
        },
        "eval": {
            "accuracy": right / n,
            "accuracy_answered": right / answered,
            "answered": answered,
            "interval95": [low, high],
            "mean_error_cm": sum(distances) / len(distances),
            "zone_right": zone_right,
            "weakest_zone": zone_right.index(min(zone_right)),
            "second_over_largest": {"min": min(second), "median": median(second), "max": max(second)},
            # the same 90 knocks decided again by the rule, with other ratios
            "replay_by_ratio": {f"{r:.2f}": replay(ev["trials"], r) for r in (ev["settings"]["ratio"], 1.2, 1.3)},
            # ... and with the gains that are on the board now. Those gains
            # were changed after looking at these knocks: not a test.
            "replay_board_now": replay(ev["trials"], manual["board_now"]["ratio"], [a / b for a, b in zip(now, was)]),
            "gains_changed_since": [f"I{i}" for i in range(9) if now[i] != was[i]],
            "gains_set_by_hand": [f"I{i}" for i in range(9) if now[i] != solver[i]],
        },
        "t07": {
            "knocks": manual["t07"]["files_used"] * manual["t07"]["knocks_per_file"],
            "i0_i4_off_pct": 100 * abs(centre_check["i0_over_i4"] - 1),
            "i2_i6_off_pct": 100 * abs(centre_check["i2_over_i6"] - 1),
        },
        "study": {
            "share": {key: count / study["knocks"] for key, count in study["correct"].items()},
            "early_window_ms": study["early_window_samples"] * sample_ms,
            "peak_within_ms": 2 * sample_ms,
            "peak_within_share": study["own_sensor_peak_within_3_samples"] / study["knocks"],
            "one_sample_late_share": study["correct_one_sample_late"] / study["knocks"],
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


def gain(value: float) -> str:
    return f"{value:.3f}"


def display(design: dict, logs: dict, status: dict, page: dict, b1: dict, layout: dict, c: dict,
            plate: dict, ev: dict, manual: dict) -> dict:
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
        "b1.ratio": f"{fw['guard_ratio']:.2f}",
        "b1.fw_version": fw["version"],
        "b1.early_ratio": f"{fw['early_rms']['guard_ratio']:.2f}",
        "b1.early_samples": str(fw["early_rms"]["samples"]),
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

    # ---- the assembled plate, 16 December 2026 ----
    p02, p05, p06, p09 = plate["t02"], plate["t05"], plate["t06"], plate["t09"]
    e, t7c, st = c["eval"], c["t07"], c["study"]
    t07, live, now, study = manual["t07"], manual["live"], manual["board_now"], manual["feature_study"]
    spikes = status["spikes"]
    busy = [rate for rate in p09["spikes_per_second"] if rate >= 10]   # A2 has almost none
    sessions = {f"{x['ratio']:.2f}": x for x in live["sessions"] if x["gains"] == "solver"}
    by_ratio = e["replay_by_ratio"]
    d.update({
        "p02.channels": f"{p02['channels_ok']} of {p02['channels']}",
        "p05.knocks": str(p05["knocks"]),
        "p05.saturated": str(p05["saturated_knocks"]),
        "p05.worst_g": f"{p05['worst_peak_g']:.1f}",
        "p05.worst_sensor": p05["worst_sensor"],
        "p05.limit_g": f"{p05['saturation_limit_g']:.1f}",
        "p05.reinit": str(p05["reinitialised"]),
        "p05.rate_min": f"{p05['rate_min']:.1f}",
        "p05.rate_max": f"{p05['rate_max']:.1f}",
        "p06.median_mg": f"{p06['median_mg']:.2f}",
        "p06.noisiest": p06["noisiest"],
        "p06.noisiest_mg": f"{p06['noisiest_mg']:.2f}",
        "p06.threshold_mg": f"{p06['threshold_mg']:.1f}",
        "p06.trigger_x": f"{c['plate']['trigger_over_noisiest']:.0f}",
        "p06.trigger_x_median": f"{c['plate']['trigger_over_median_noise']:.0f}",
        "p09.idle_min": f"{min(p09['idle_counts']):.0f}",
        "p09.idle_max": f"{max(p09['idle_counts']):.0f}",
        "p09.rms_min": f"{min(p09['idle_rms']):.1f}",
        "p09.rms_max": f"{max(p09['idle_rms']):.1f}",
        "p09.knocks": str(p09["knocks"]),
        "p09.rail_knocks": str(p09["knocks_at_adc_rail"]),
        "p09.rail_channels": ", ".join(p09["channels_at_adc_rail"]),
        "p09.spike_rate": f"{min(busy)}–{max(busy)}",
        "p09.spike_max": str(max(p09["spike_largest_counts"])),
        "p09.trigger_counts": str(p09["trigger_counts"]),
        "p09.quiet_s": f"{p09['armed_before_first_knock_s']:.0f}",
        "p09.a2_drop": f"{c['plate']['a2_idle_drop_counts']:.0f}",
        "spike.false_knocks": str(spikes["false_knocks"]),
        "spike.seconds": str(spikes["false_knock_seconds"]),
        "spike.samples": str(spikes["trigger_samples"]),
        # T7
        "t7.runs": str(t07["files"]),
        "t7.runs_used": str(t07["files_used"]),
        "t7.per_run": str(t07["knocks_per_file"]),
        "t7.knocks": str(t7c["knocks"]),
        "t7.limit_pct": str(design["t7_spread_limit_pct"]),
        "t7.i0_i4": f"{t07['centre_after_calibration']['i0_over_i4']:.3f}",
        "t7.i2_i6": f"{t07['centre_after_calibration']['i2_over_i6']:.3f}",
        "t7.i0_i4_off": f"{t7c['i0_i4_off_pct']:.1f}",
        "t7.i2_i6_off": f"{t7c['i2_i6_off_pct']:.1f}",
        "t7.corner_spread": f"{t07['centre_after_calibration']['corner_spread_pct']:.1f}",
        "t7.cv_max": f"{t07['largest_cv_pct']:.1f}",
        "t7.i3_mg": f"{t07['i3_response_mg']:.0f}",
        "t7.i3_solver": gain(t07["gains_solver"][3]),
        "t7.i3_now": gain(now["gains"][3]),
        "t7.i4_solver": gain(t07["gains_solver"][4]),
        "t7.i4_now": gain(now["gains"][4]),
        "t7.by_hand": " and ".join(e["gains_set_by_hand"]),
        # Benchmark 1 on the plate: the evaluation and the settings
        "b1.eval_knocks": str(ev["knocks"]),
        "b1.per_zone": str(ev["per_zone"]),
        "b1.right": str(ev["correct"]),
        "b1.unsure": str(ev["uncertain"]),
        "b1.wrong": str(ev["wrong"]),
        "b1.answered": str(e["answered"]),
        "b1.pct": f"{100 * e['accuracy']:.1f}",
        "b1.pct_answered": f"{100 * e['accuracy_answered']:.1f}",
        "b1.ci_lo": f"{100 * e['interval95'][0]:.0f}",
        "b1.ci_hi": f"{100 * e['interval95'][1]:.0f}",
        "b1.cell_error_cm": f"{e['mean_error_cm']:.2f}",
        "b1.weak_zone": str(e["weakest_zone"]),
        "b1.weak_right": str(e["zone_right"][e["weakest_zone"]]),
        "b1.eval_thr": f"{ev['settings']['thr_mg']:.0f}",
        "b1.eval_ratio": f"{ev['settings']['ratio']:.2f}",
        "b1.now_thr": f"{now['thr_mg']:.0f}",
        "b1.now_ratio": f"{now['ratio']:.2f}",
        "b1.changed_since": " and ".join(e["gains_changed_since"]),
        "b1.restarts": str(ev["watchdog_restarts"]),
        "b1.second_median_pct": f"{100 * e['second_over_largest']['median']:.0f}",
        "b1.second_min_pct": f"{100 * e['second_over_largest']['min']:.0f}",
        "b1.replay_r13": str(by_ratio["1.30"]["uncertain"]),
        "b1.replay_r12": str(by_ratio["1.20"]["uncertain"]),
        "b1.live_r13": f"{sessions['1.30']['uncertain']} of {sessions['1.30']['hits']}",
        "b1.live_r12": f"{sessions['1.20']['uncertain']} of {sessions['1.20']['hits']}",
        "b1.replay_now": "{correct} right, {uncertain} not sure, {wrong} wrong".format(**e["replay_board_now"]),
        # the study of the T7 windows
        "fs.knocks": str(study["knocks"]),
        "fs.runs": str(study["files"]),
        "fs.peak": str(study["correct"]["peak_whole_window"]),
        "fs.peak_pct": f"{100 * st['share']['peak_whole_window']:.1f}",
        "fs.energy": str(study["correct"]["energy_whole_window"]),
        "fs.energy_pct": f"{100 * st['share']['energy_whole_window']:.1f}",
        "fs.early": str(study["correct"]["energy_first_4_samples"]),
        "fs.early_pct": f"{100 * st['share']['energy_first_4_samples']:.1f}",
        "fs.early_ms": f"{st['early_window_ms']:.0f}",
        "fs.early_samples": str(study["early_window_samples"]),
        "fs.peak_within": str(study["own_sensor_peak_within_3_samples"]),
        "fs.peak_within_ms": f"{st['peak_within_ms']:.0f}",
        "fs.late": str(study["correct_one_sample_late"]),
        "fs.late_pct": f"{100 * st['one_sample_late_share']:.1f}",
        "fs.guard_ratio": f"{study['energy_guard']['ratio']}",
        "fs.guard": "{correct} right, {uncertain} not sure, {wrong} wrong".format(**study["energy_guard"]),
    })
    for i in range(9):
        d[f"gain.solver.{i}"] = gain(t07["gains_solver"][i])
        d[f"gain.eval.{i}"] = gain(ev["settings"]["gains"][i])
        d[f"gain.now.{i}"] = gain(now["gains"][i])
    return d


def gains_table(ev: dict, manual: dict) -> dict:
    """The three gain sets side by side; `changed` marks a value that differs
    from the row above it."""
    solver, evaluated, now = manual["t07"]["gains_solver"], ev["settings"]["gains"], manual["board_now"]["gains"]
    rows = [("T7 solver", solver, solver), ("Evaluated, 15:29", evaluated, solver), ("On the board now", now, evaluated)]
    return {
        "sensors": [f"I{i}" for i in range(9)],
        "rows": [
            {"label": label, "values": [gain(v) for v in values], "changed": [v != b for v, b in zip(values, before)]}
            for label, values, before in rows
        ],
    }


# ==========================================================================
# The final deck: the acquisition paths, the finding of 18 December, the
# evaluations of 17 and 18 December, t10 on the plate, Benchmark 2
# ==========================================================================

PIEZO_RS = REPO / "firmware" / "knock-bench" / "src" / "piezo.rs"
PIEZO_DRIVERS = REPO / "firmware" / "knock-drivers" / "src" / "piezo.rs"
IMU_RS = REPO / "firmware" / "knock-bench" / "src" / "imu.rs"
COLLECT_DOC = REPO / "docs" / "app" / "collect.md"
METHODS_PY = REPO / "host" / "locate" / "methods.py"
B2_DOC = REPO / "docs" / "app" / "benchmark2.md"
B2_GUIDE = REPO / "docs" / "app" / "benchmark2-guide.md"
EXCERPTS = DECK / "data" / "excerpts"
IDLE_LOG = EXCERPTS / "idle-20261218.log"
IDLE_KNOCKS = EXCERPTS / "idle-20261218-knocks.csv"
IDLE_KNOCK = 33                       # the knock whose P rows are in the excerpt
T10_FILE = EXCERPTS / "t10-20261218.csv"
B2_DIR = DECK / "data" / "b2"         # written by tools/import_b2.py; absent until then

# Piezo disc k sits at (sx * pzx, sy * pzy): STATUS.md, note of 10 December
# ("P0 is at (+13, −5) and P2 at (−13, +5), P1 and P3 stay"); P1 and P3 take
# the two corners left. parse_t10 checks P0 and P2 against the sentence.
PIEZO_SIGNS = [(1, -1), (1, 1), (-1, 1), (-1, -1)]
BURST_COUNTS = 20      # a sample this far from rest is "disturbed" (the quiet parts stay within about 5)
BURST_BLOCK = 25       # frames; a block with at least BURST_MIN such samples is inside the burst
BURST_MIN = 5
LARGE_COUNTS = 90      # "single samples 90 to 190 counts off"
SLOW_COUNTS = 300      # a knock whose deviation exceeds this somewhere carries more than the burst


def _text(path: Path) -> str:
    return re.sub(r"\s+", " ", re.sub(r"^> ?", "", path.read_text(encoding="utf-8"), flags=re.M))


def parse_acquisition() -> dict:
    """The two acquisition paths, from the firmware sources and docs/app/collect.md."""
    rs = PIEZO_RS.read_text(encoding="utf-8")
    sysclk = int(find(r"pub const SYSCLK_HZ: u32 = ([\d_]+);", BOARD_RS.read_text(encoding="utf-8"), "board.rs: SYSCLK_HZ").group(1).replace("_", ""))
    channels = int(find(r"pub const CHANNELS: usize = (\d+);", PIEZO_DRIVERS.read_text(encoding="utf-8"), "knock-drivers piezo.rs: CHANNELS").group(1))
    prescaler = int(find(r"pub const ADC_PRESCALER: u32 = (\d+);", rs, "piezo.rs: ADC_PRESCALER").group(1))
    st = find(r"pub const SAMPLE_TIME: SampleTime = SampleTime::CYCLES(\d+)_(\d);", rs, "piezo.rs: SAMPLE_TIME")
    half = find(r"const CONVERSION_HALF_CYCLES: u32 = (\d+) \+ (\d+);", rs, "piezo.rs: conversion length")
    ring = int(find(r"pub const RING_SAMPLES: usize = (\d+);", rs, "piezo.rs: RING_SAMPLES").group(1))
    rate = int(find(r"pub const SAMPLE_RATE_HZ: u32 = ([\d_]+);", rs, "piezo.rs: SAMPLE_RATE_HZ").group(1).replace("_", ""))
    vdda = int(find(r"pub const VDDA_MV: u32 = (\d+);", rs, "piezo.rs: VDDA_MV").group(1))
    find(r"`DMA1_CHANNEL1`", rs, "piezo.rs: the DMA interrupt")
    imu = IMU_RS.read_text(encoding="utf-8")
    fifo = find(r"(\d+) whole frames, all a (\d+)-byte FIFO holds", imu, "imu.rs: FIFO size")
    doc = _text(COLLECT_DOC)
    trig = find(r"a channel more than \*\*(\d+) counts\*\* from its baseline for \*\*(\d) samples in a row\*\*", doc, "collect.md: trigger")
    kept = find(r"The last (\d+) ms are kept in memory all the time", doc, "collect.md: history")
    full = find(r"which are full after (\d+) ms and then overwrite their oldest samples", doc, "collect.md: FIFO full")
    window = find(r"the piezo window \(−(\d) ms … \+(\d+) ms, (\d+) frames\) is completed\. (\d+) ms after the trigger the nine FIFOs are read", doc, "collect.md: window and readout")
    sent = find(r"`K`, (\d+) `I` rows, (\d+) `P` rows, `E`\. About (\d\.\d) s\.", doc, "collect.md: lines of a knock")
    ready = find(r"`# ready`: about (\d\.\d+) s after the knock", doc, "collect.md: ready after a knock")
    ready_first = find(r"The first version was ready after about (\d\.\d) s\.", doc, "collect.md: the first version's re-arm")
    header = find(r"A frame costs (\d) bytes, and the chip starts to overwrite once less than its largest frame \(21 bytes\) is free, so a FIFO holds (\d+) samples \((\d+) ms\) instead of (\d+)\.", doc, "collect.md: header mode")
    full_read = find(r"the FIFO as it is: (\d+) bytes when full, (\d+) ms on the bus", doc, "collect.md: a full FIFO read")
    every = find(r"Earlier a FIFO was read every (\d+) ms", doc, "collect.md: the first version's visits")
    old_bus = find(r"The first version spent another (\d\.\d) ms of each half in the sensor bus", doc, "collect.md: the first version's bus time")
    slow = find(r"the bus taken as (\d\.\d+) times its nominal speed, t04 measured (\d\.\d+)", doc, "collect.md: real bus speed")
    proc = find(r"`proc_us` was (\d+) on 18 December because the trigger search leaves its fast path", doc, "collect.md: proc_us with the bursts")
    copy = find(r"`copy_us` = (\d+) on 18 December 2026", doc, "collect.md: copy_us")
    budget = find(r"\*\*about (\d\.\d) ms of (\d+\.\d+) ms\*\*", doc, "collect.md: budget per half")
    readout = find(r"\| `readout_us` \| Time to read the FIFOs of all sensors after a knock \| about (\d+)[\s\u00a0](\d{3});", doc, "collect.md: readout_us expected")
    find(r"ran in short check sessions on 21(?: > | )December: no trigger from the bus", doc, "collect.md: status of the version")
    find(r"traffic on I2C1 disturbs the piezo samples\. The cause on the hardware side is not known", doc, "collect.md: the finding")
    find(r"single samples of 90 to 190", doc, "collect.md: size of the burst samples")
    return {
        "source": "firmware/knock-bench/src/piezo.rs, board.rs, imu.rs; firmware/knock-drivers/src/piezo.rs; docs/app/collect.md",
        "sysclk_hz": sysclk,
        "adc_prescaler": prescaler,
        "sample_time_cycles": float(f"{st.group(1)}.{st.group(2)}"),
        "conversion_cycles": (int(half.group(1)) + int(half.group(2))) / 2,
        "channels": channels,
        "ring_samples": ring,
        "rate_per_channel_hz": rate,
        "vdda_mv": vdda,
        "dma_interrupt": "DMA1_CHANNEL1",
        "fifo_frames_headerless": int(fifo.group(1)),
        "fifo_bytes": int(fifo.group(2)),
        "trigger_counts": int(trig.group(1)),
        "trigger_samples": int(trig.group(2)),
        "history_ms": int(kept.group(1)),
        "fifo_full_ms": int(full.group(1)),
        "window_pre_ms": int(window.group(1)),
        "window_post_ms": int(window.group(2)),
        "window_frames": int(window.group(3)),
        "imu_wait_ms": int(window.group(4)),
        "knock_rows": {"I": int(sent.group(1)), "P": int(sent.group(2)), "send_s": float(sent.group(3))},
        "ready_after_s": float(ready.group(1)),
        "first_version_ready_after_s": float(ready_first.group(1)),
        "header_frame_bytes": int(header.group(1)),
        "header_frames": int(header.group(2)),
        "header_ms": int(header.group(3)),
        "full_read": {"bytes": int(full_read.group(1)), "ms": int(full_read.group(2))},
        "first_version_visit_every_ms": int(every.group(1)),
        "first_version_bus_ms_per_half": float(old_bus.group(1)),
        "bus_slowdown_assumed": float(slow.group(1)),
        "bus_slowdown_t04": float(slow.group(2)),
        "proc_us_with_bursts": int(proc.group(1)),
        "copy_us": int(copy.group(1)),
        "budget_ms_per_half": float(budget.group(1)),
        "readout_us_expected": int(readout.group(1) + readout.group(2)),
    }


def _status_fields(line: str) -> dict[str, str]:
    return dict(item.split("=", 1) for item in line.split()[2:] if "=" in item)


def parse_idle() -> dict:
    """The idle recording of 18 December 2026: data/excerpts/ (tools/excerpt.py)."""
    status: dict[str, str] = {}
    settings = ""
    knocks: list[dict] = []
    rows: list[list[int]] = []
    current = None
    for line in IDLE_LOG.read_text(encoding="utf-8").splitlines():
        if line.startswith("##"):
            continue
        seconds, _, text = line.split("\t")
        if text.startswith("# knock_collect"):
            settings = text
        elif text.startswith("# status"):
            status.update(_status_fields(text))
        elif text.startswith("K:"):
            n, src, t_ms = text[2:].split(",")
            current = {"knock": int(n), "source": src, "t_ms": int(t_ms), "host_s": float(seconds)}
            knocks.append(current)
        elif text.startswith("E:"):
            current["flags"] = text.split(",")[3]
        elif text.startswith("P:"):
            if current is None or current["knock"] != IDLE_KNOCK:
                raise SourceError(f"{IDLE_LOG.name}: P rows outside knock {IDLE_KNOCK}")
            rows.append([int(v) for v in text[2:].split(",")])
    find(r"thr_counts=(\d+)", settings, "idle excerpt: settings line")
    if len(rows) != 1100:
        raise SourceError(f"{IDLE_LOG.name}: knock {IDLE_KNOCK} has {len(rows)} P rows, not 1100")
    summary = []
    for line in IDLE_KNOCKS.read_text(encoding="utf-8").splitlines():
        if line.startswith("#") or line.startswith("knock,"):
            continue
        f = line.split(",")
        summary.append({"knock": int(f[0]), "source": f[1], "flags": f[2],
                        "base": [float(v) for v in f[4:8]], "dev": [float(v) for v in f[8:12]]})
    if [k["knock"] for k in summary] != [k["knock"] for k in knocks]:
        raise SourceError(f"{IDLE_KNOCKS.name} and {IDLE_LOG.name} list different knocks")
    return {
        "source": f"slides/final/data/excerpts/{IDLE_LOG.name}, {IDLE_KNOCKS.name}",
        "settings": settings,
        "status": {k: status[k] for k in ("proc_us", "late_us", "visit_us", "unread_us", "fifo_max", "copy_us", "visits_skipped", "partial_reads")},
        "knocks": knocks,
        "summary": summary,
        "samples": [r[0] for r in rows],
        "counts": [r[1:] for r in rows],
    }


def parse_t10(layout: dict) -> dict:
    """t10 on the plate, 18 December 2026: data/excerpts/t10-20261218.csv."""
    status = _text(STATUS)
    pos = find(r"P0 is at \(\+(\d+), −(\d+)\) and P2 at \(−(\d+), \+(\d+)\), P1 and P3 stay", status, "STATUS.md: disc numbering")
    x, y = (float(v) for v in layout["piezo_xy_cm"])
    if [float(v) for v in pos.groups()] != [x, y, x, y]:
        raise SourceError("STATUS.md and plate-layout.tex give different disc positions")
    guide = _text(B2_GUIDE)
    at = find(r"File 3: ten knocks at \((−?\d+), (−?\d+)\) cm", guide, "benchmark2-guide.md: t10 file 3")
    knock_xy = [float(v.replace("−", "-")) for v in at.groups()]
    rows = []
    for line in T10_FILE.read_text(encoding="utf-8").splitlines():
        if line.startswith("#") or line.startswith("knock,"):
            continue
        f = line.split(",")
        rows.append({"knock": int(f[0]), "onset_us": [float(v) for v in f[1:5]], "rail": [v == "1" for v in f[5:9]]})
    return {
        "source": f"slides/final/data/excerpts/{T10_FILE.name}",
        "knock_xy_cm": knock_xy,
        "discs_cm": [[sx * x, sy * y] for sx, sy in PIEZO_SIGNS],
        "knocks": rows,
    }


def parse_b1_later() -> dict:
    """The paired evaluation of 17 December (docs/app/benchmark1.md) and the
    classifier runs of 18 December (data/manual.json)."""
    fw = _text(FIRMWARE_DOC)
    find(r"\*\*On the board, 17 December 2026\.\*\* One person, (\d+) knocks with each build in the same session", fw, "benchmark1.md: the session of 17 December")
    peak = find(r"\| peak, `RATIO` (\d\.\d+), demo gains \(default\) \| (\d+) \| (\d+) \| (\d+) \| ([\d.]+) % \|", fw, "benchmark1.md: peak row of 17 December")
    early = find(r"\| early RMS, (\d) samples, gains 1\.0, `RATIO` (\d\.\d+) \(`--features early-rms`\) \| (\d+) \| (\d+) \| (\d+) \| ([\d.]+) % \(([\d.]+) % of the (\d+) answered\) \|", fw, "benchmark1.md: early RMS row of 17 December")
    off = find(r"With the guard off in a replay: (\d+) correct for the peak against (\d+) for the early RMS", fw, "benchmark1.md: replay without the guard")
    plain = fw.replace("**", "")
    live = {}
    for run, where in (("A", "on the sensor marks"), ("B", "spread over the whole cell, up to its borders")):
        m = find(rf"\| {run}, \d+:\d+ \| {where} \| (\d+) / (\d+) / (\d+) \(([\d.]+) %\) \| (\d+) / (\d+) / (\d+) \(([\d.]+) %\) \|", plain, f"benchmark1.md: live run {run} of 18 December")
        live[run] = {
            "board_rule": {"correct": int(m.group(1)), "uncertain": int(m.group(2)), "wrong": int(m.group(3))},
            "classifier": {"correct": int(m.group(5)), "uncertain": int(m.group(6)), "wrong": int(m.group(7))},
            "pct_stated": [float(m.group(4)), float(m.group(8))],
        }
    trained = find(r"the model trained on the two peak sessions above \(16 and 17 December, (\d+) knocks per zone\)\. Person A, fingertip, strength not controlled; (\d+) knocks each", plain, "benchmark1.md: how the live runs were made")
    find(r"knocked by two different persons \(B on 16 December, A on 17 December\)", fw, "benchmark1.md: persons")
    return {
        "source": "docs/app/benchmark1.md",
        "dec17": {
            "knocks": 90,
            "person": "A",
            "peak": {"ratio": float(peak.group(1)), "correct": int(peak.group(2)), "uncertain": int(peak.group(3)), "wrong": int(peak.group(4)), "pct_stated": float(peak.group(5))},
            "early_rms": {"samples": int(early.group(1)), "ratio": float(early.group(2)), "correct": int(early.group(3)), "uncertain": int(early.group(4)),
                          "wrong": int(early.group(5)), "pct_stated": float(early.group(6)), "pct_answered_stated": float(early.group(7)), "answered_stated": int(early.group(8))},
            "guard_off": {"peak": int(off.group(1)), "early_rms": int(off.group(2))},
        },
        "dec18": {"runs": live, "knocks_per_run": int(trained.group(2)), "training_per_zone": int(trained.group(1))},
        "dec16_person": "B",
    }


def parse_collect_status() -> dict:
    """What docs/bench/STATUS.md says about the loose wire on A2 and about
    knock_collect before and after pull request #49."""
    st = _text(REPO / "docs" / "bench" / "STATUS.md").replace("**", "")
    wire = find(r"P2 was first in none of (\d+) knocks and last in \d+; it rested at (\d+)–(\d+) counts against", st, "STATUS.md: loose wire")
    after = find(r"After it was reconnected P2 rested at (\d+)–(\d+) like the others", st, "STATUS.md: wire reconnected")
    t09 = find(r"In that log A2 already rests at ([\d.]+) counts", st, "STATUS.md: t09 passed on the loose wire")
    before = find(r"`proc_us` about (\d+) \(\d+ to \d+; the design assumed \d+\)", st, "STATUS.md: proc_us before")
    quiet = find(r"No knock was recorded that nobody made; in the second session the first (\d+) s, without a knock, gave no `K` line", st, "STATUS.md: no false knock")
    proc = find(r"`proc_us` (\d+) to (\d+) while waiting", st, "STATUS.md: proc_us after")
    readout = find(r"`readout_us` (\d+ \d{3}) to (\d+ \d{3}); `imu_short=0`", st, "STATUS.md: readout_us")
    find(r"`resyncs=0`, `broken=0`, `overreads=0`", st, "STATUS.md: FIFO counters")
    frames = find(r"`frames=(\d+)` on all nine sensors at every knock, not the (\d+)", st, "STATUS.md: frames per FIFO")
    ms = find(r"A full FIFO holds \d+ samples \((\d+) ms\)", st, "STATUS.md: ms per FIFO")
    rise = find(r"from the (\d+) knocks of the sessions of 21 December .*? is at sample (\d) or (\d) in (\d+) of (\d+) windows", st, "STATUS.md: window placement")
    return {
        "source": "docs/bench/STATUS.md, notes on t09, t10 and knock_collect",
        "rise": {"knocks": int(rise.group(1)), "samples": [int(rise.group(2)), int(rise.group(3))], "windows": int(rise.group(4)), "of": int(rise.group(5))},
        "loose_wire": {"knocks": int(wire.group(1)), "rest": [int(wire.group(2)), int(wire.group(3))],
                       "after": [int(after.group(1)), int(after.group(2))], "t09_rest": float(t09.group(1))},
        "proc_us_before": int(before.group(1)),
        "proc_us": [int(proc.group(1)), int(proc.group(2))],
        "readout_us": [int(v.replace(" ", "")) for v in readout.groups()],
        "frames": int(frames.group(1)), "frames_expected": int(frames.group(2)), "frames_ms": int(ms.group(1)),
        "quiet_s": int(quiet.group(1)),
    }


def parse_b2_docs() -> dict:
    b2 = _text(B2_DOC)
    find(r"\*\*Status on \d+ December 2026: evaluated on recorded knocks, offline and live\.\*\*", b2, "benchmark2.md: status")
    grid = find(r"On the (\d) × (\d) test grid the same classifier has a mean of (\d\.\d+) cm and a median of (\d\.\d+) cm", b2, "benchmark2.md: floor on the grid")
    even = find(r"(\d\.\d+) cm mean for knocks spread evenly over the plate", b2, "benchmark2.md: floor, even spread")
    return {
        "source": "docs/app/benchmark2.md",
        "grid": [int(grid.group(1)), int(grid.group(2))],
        "floor_grid_mean_cm": float(grid.group(3)),
        "floor_grid_median_cm": float(grid.group(4)),
        "floor_even_mean_cm": float(even.group(1)),
    }


def parse_b2_results() -> dict:
    """The results of Benchmark 2 as tools/import_b2.py stored them, or
    nothing yet. Refuses synthetic results."""
    out = {"evaluate": None, "live_eval": None}
    for key, name in (("evaluate", "evaluate.json"), ("live_eval", "live_eval.json")):
        path = B2_DIR / name
        if not path.exists():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("synthetic") is not False:
            raise SourceError(f"data/b2/{path.name}: synthetic or unmarked results are not shown as results")
        if data.get("imported_by") != "slides/final/tools/import_b2.py":
            raise SourceError(f"data/b2/{path.name}: not written by tools/import_b2.py")
        out[key] = data
    return out


def manual_final() -> dict:
    data = json.loads(MANUAL.read_text(encoding="utf-8"))
    for key in ("idle_session", "first_collect", "after_fix", "b2_growth", "i5_fault", "knock_timing", "ml_fits"):
        if key not in data or "source" not in data[key]:
            raise SourceError(f"slides/final/data/manual.json: {key} is missing or has no source")
    return data


def _fit_line(xs: list[float], ys: list[float]) -> tuple[float, float]:
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    slope = sum((a - mx) * (b - my) for a, b in zip(xs, ys)) / sum((a - mx) ** 2 for a in xs)
    return slope, my - slope * mx


def calc_final(design: dict, logs: dict, acq: dict, idle: dict, t10: dict, b1: dict, mf: dict, ev: dict) -> dict:
    a = acq
    adc_clock = a["sysclk_hz"] / a["adc_prescaler"]
    conversions = adc_clock / a["conversion_cycles"]
    ring_frames = a["ring_samples"] // a["channels"]
    half_frames = ring_frames // 2
    frame_us = 1e6 / a["rate_per_channel_hz"]
    bus_hz = logs["t03"]["bus_hz"]
    byte_us = 9 / bus_hz * 1e6
    odr = design["odr_hz"]
    sensors = 9
    first = mf["first_collect"]
    visit_frames = odr * sensors * half_frames * frame_us / 1e6
    visit_bytes = round(visit_frames) * 6 + first["addressing_bytes_per_read"]
    cap_bytes = first["read_cap_frames"] * 6 + first["addressing_bytes_per_read"]
    st = idle["status"]
    piezo = {
        "adc_clock_mhz": adc_clock / 1e6,
        "conversion_us": a["conversion_cycles"] / adc_clock * 1e6,
        "sample_time_us": a["sample_time_cycles"] / adc_clock * 1e6,
        "conversions_per_s": conversions,
        "rate_per_channel": conversions / a["channels"],
        "ring_frames": ring_frames,
        "half_frames": half_frames,
        "half_ms": half_frames * frame_us / 1e3,
        "ring_ms": ring_frames * frame_us / 1e3,
        "frame_us": frame_us,
        "trigger_mv": a["trigger_counts"] * a["vdda_mv"] / 4096,
        "trigger_us": a["trigger_samples"] * frame_us,
        "budget_pct": 100 * a["budget_ms_per_half"] / (half_frames * frame_us / 1e3),
    }
    bus = {
        "byte_us": byte_us,
        "visit_frames": visit_frames,
        "visit_frames_rounded": round(visit_frames),
        "visit_every_ms": sensors * half_frames * frame_us / 1e3,
        "visit_bytes": visit_bytes,
        "visit_nominal_ms": visit_bytes * byte_us / 1e3,
        "visit_real_ms": visit_bytes * byte_us / 1e3 * a["bus_slowdown_t04"],
        "cap_bytes": cap_bytes,
        "cap_nominal_ms": cap_bytes * byte_us / 1e3,
        "cap_real_ms": cap_bytes * byte_us / 1e3 * a["bus_slowdown_t04"],
        "visit_measured_ms": int(st["visit_us"].split("/")[0]) / 1e3,
        "fifo_ms_headerless": a["fifo_frames_headerless"] / odr * 1e3,
        "full_fifo_nominal_ms": a["fifo_bytes"] * byte_us / 1e3,
        "live_frames_per_round": odr * design["readout_period_ms"] / 1e3,
    }

    # ---- the idle recording ----
    counts, samples = idle["counts"], idle["samples"]
    pre = [i for i, s in enumerate(samples) if s < -50]
    base = [median([counts[i][c] for i in pre]) for c in range(4)]
    dev = [[row[c] - base[c] for c in range(4)] for row in counts]
    big = [any(abs(v) >= BURST_COUNTS for v in row) for row in dev]
    blocks = [i for i in range(0, len(dev), BURST_BLOCK) if sum(sum(abs(v) >= BURST_COUNTS for v in row) for row in dev[i:i + BURST_BLOCK]) >= BURST_MIN]
    first_i = min(j for j in range(blocks[0], blocks[0] + BURST_BLOCK) if big[j])
    last_i = max(j for j in range(blocks[-1], min(blocks[-1] + BURST_BLOCK, len(dev))) if big[j])
    burst = range(first_i, last_i + 1)
    quiet = [i for i in range(len(dev)) if i < first_i or i > last_i]
    quiet_rms = [math.sqrt(sum(dev[i][c] ** 2 for i in quiet) / len(quiet)) for c in range(4)]
    quiet_pre_max = [max(abs(dev[i][c]) for i in range(first_i)) for c in range(4)]
    burst_max = [max(abs(dev[i][c]) for i in burst) for c in range(4)]
    # Samples far off rest, per channel: on which of three consecutive frames they fall.
    large = {c: [samples[i] for i in burst if abs(dev[i][c]) >= LARGE_COUNTS] for c in range(4)}
    phase = {c: max((sum(1 for x in v if x % 3 == r) for r in range(3)), default=0) for c, v in large.items()}
    src = next(k for k in idle["knocks"] if k["knock"] == IDLE_KNOCK)["source"]
    src_c = int(src[1])
    at0 = samples.index(0)
    trigger_frames = [dev[at0 + j][src_c] for j in range(a["trigger_samples"])]
    summary = idle["summary"]
    burst_only = [k for k in summary if max(k["dev"]) < SLOW_COUNTS]
    knocks = idle["knocks"]
    t0 = knocks[0]["host_s"]
    idle_c = {
        "knocks": len(knocks),
        "seconds": knocks[-1]["host_s"] - t0,
        "by_source": {s: sum(1 for k in knocks if k["source"] == s) for s in sorted({k["source"] for k in knocks})},
        "burst_only": len(burst_only),
        "burst_only_sources": sorted({k["source"] for k in burst_only}),
        "burst_only_max_dev": max(max(k["dev"]) for k in burst_only),
        "slow": [k["knock"] for k in summary if max(k["dev"]) >= SLOW_COUNTS],
        "slow_sources": sorted({k["source"] for k in summary if max(k["dev"]) >= SLOW_COUNTS}),
        "slow_max_dev": max((max(k["dev"]) for k in summary if max(k["dev"]) >= SLOW_COUNTS), default=0),
        "base": base,
        "burst_first_sample": samples[first_i],
        "burst_last_sample": samples[last_i],
        "burst_ms": (last_i - first_i + 1) * frame_us / 1e3,
        "quiet_rms": quiet_rms,
        "quiet_pre_max": quiet_pre_max,
        "burst_max": burst_max,
        "large_samples": [len(large[c]) for c in range(4)],
        "large_on_one_phase": [phase[c] for c in range(4)],
        "source": src,
        "trigger_frames": trigger_frames,
        "proc_us": int(st["proc_us"].split("/")[0]),
        "late_us": int(st["late_us"].split("/")[0]),
        "fifo_max": int(st["fifo_max"]),
        "copy_us": int(st["copy_us"]),
        "series": dev,
    }

    # ---- t10 on the plate ----
    kx, ky = t10["knock_xy_cm"]
    dist = [math.hypot(kx - px, ky - py) for px, py in t10["discs_cm"]]
    per_knock = []
    for k in t10["knocks"]:
        slope, icpt = _fit_line(dist, k["onset_us"])        # us per cm
        resid = [t - (slope * d + icpt) for d, t in zip(dist, k["onset_us"])]
        order = sorted(range(4), key=lambda c: k["onset_us"][c])
        per_knock.append({
            "knock": k["knock"], "v_m_s": 1e4 / slope, "residual_us": math.sqrt(sum(r * r for r in resid) / 4),
            "order": order, "slope_us_per_cm": slope, "intercept_us": icpt,
        })
    nearest = sorted(range(4), key=lambda c: dist[c])
    speeds = [k["v_m_s"] for k in per_knock]
    t10_c = {
        "distances_cm": dist,
        "nearest_two": nearest[:2],
        "first_two_as_expected": sum(1 for k in per_knock if k["order"][:2] == nearest[:2]),
        "knocks": per_knock,
        "v_min": min(speeds), "v_max": max(speeds), "v_median": median(speeds),
        "residual_min": min(k["residual_us"] for k in per_knock),
        "residual_max": max(k["residual_us"] for k in per_knock),
        "rail_knocks_near": sum(1 for k in t10["knocks"] if any(k["rail"][c] for c in nearest[:2])),
        "rail_knocks_far": sum(1 for k in t10["knocks"] if any(k["rail"][c] for c in nearest[2:])),
    }

    # ---- Benchmark 1, all runs side by side ----
    d17 = b1["dec17"]
    cl = b1["dec18"]
    runs_b1 = [
        {"key": "dec16", "label": "16 Dec, peak, board", "who": "B", "where": "centres", **{k: ev[k] for k in ("correct", "uncertain", "wrong")}},
        {"key": "dec17_peak", "label": "17 Dec, peak, board", "who": "A", "where": "centres", **{k: d17["peak"][k] for k in ("correct", "uncertain", "wrong")}},
        {"key": "dec17_early", "label": "17 Dec, early RMS, board", "who": "A", "where": "centres", **{k: d17["early_rms"][k] for k in ("correct", "uncertain", "wrong")}},
        {"key": "dec18_a_rule", "label": "18 Dec run A, board", "who": "A", "where": "centres", **cl["runs"]["A"]["board_rule"]},
        {"key": "dec18_a_clf", "label": "18 Dec run A, classifier", "who": "A", "where": "centres", **cl["runs"]["A"]["classifier"]},
        {"key": "dec18_b_rule", "label": "18 Dec run B, board", "who": "A", "where": "whole cell", **cl["runs"]["B"]["board_rule"]},
        {"key": "dec18_b_clf", "label": "18 Dec run B, classifier", "who": "A", "where": "whole cell", **cl["runs"]["B"]["classifier"]},
    ]
    for r in runs_b1:
        r["knocks"] = r["correct"] + r["uncertain"] + r["wrong"]
        r["pct"] = 100 * r["correct"] / r["knocks"]
        r["interval95"] = [100 * v for v in wilson(r["correct"], r["knocks"])]
    return {"piezo": piezo, "bus": bus, "idle": idle_c, "t10": t10_c, "b1_runs": runs_b1}


#: Methods that do not learn a map: nearest sensor, centroid, decay, arrival times.
B2_PHYSICAL = ("b1", "2a", "2b", "2b+gains", "2c")
#: Column heads of the result table on slide 21; `robust:<set>` is headed by
#: the name of its set.
B2_SPLITS = {"random": "known points", "leave-points-out": "unseen points", "leave-person-out": "unseen person", "robust": "another set"}


def b2_view(b2: dict, docs: dict) -> dict | None:
    """What the Benchmark 2 slides show, from the imported results."""
    e = b2["evaluate"]
    if e is None:
        return None
    splits = list(e["splits"])
    methods = []
    for split in e["splits"].values():
        methods += [m for m in split["methods"] if m not in methods]
    best = best_method(e["splits"]["leave-points-out"]["methods"])
    if e["error_map"]["method"] != best:
        raise SourceError("data/b2/evaluate.json: the error map is not that of the best method; import again")
    return {"splits": splits, "split_labels": [B2_SPLITS.get(s, s.removeprefix("robust:")) for s in splits],
            "methods": methods, "best_leave_points_out": best, "knocks": e["knocks"],
            "sessions": e["sessions"], "persons": sorted({s["person"] or "unknown" for s in e["sessions"]}),
            "sets": sorted({s["set"] for s in e["sessions"]})}


def corner_errors(points: list[dict], half: tuple[float, float]) -> list[float]:
    """Median errors at the knock points within 3 cm of both edges of a corner."""
    return [p["median_cm"] for p in points
            if half[0] - abs(p["x_cm"]) <= 3 and half[1] - abs(p["y_cm"]) <= 3 and p["median_cm"] is not None]


def live_positions(live: dict, trained: list[dict]) -> dict:
    """The positions of the live evaluation against the points the model was
    trained on: how many, how far to the nearest one, how many were trained on."""
    asked = sorted({(t["x_cm"], t["y_cm"]) for t in live["trials"]})
    known = {(p["x_cm"], p["y_cm"]) for p in trained}
    near = [min(math.dist(a, k) for k in known) for a in asked]
    return {"positions": len(asked), "trained_on": len(set(asked) & known), "nearest_min_cm": min(near), "nearest_max_cm": max(near)}


def b2_data_text(view: dict) -> str:
    """"525 knocks, 1 session, 1 person (A)"."""
    sessions, persons = len(view["sessions"]), view["persons"]
    return (f"{thousands(view['knocks'])} knocks, {sessions} session{'' if sessions == 1 else 's'}, "
            f"{len(persons)} {'person' if len(persons) == 1 else 'people'} ({', '.join(persons)})")


def b2_none_text(splits: dict) -> str:
    """The largest share of knocks without an estimate, and where."""
    share, method, split = max((m["no_estimate_share"], name, s) for s, e in splits.items() for name, m in e["methods"].items())
    if share == 0:
        return "Every knock got an estimate."
    return f"Without an estimate: at most {100 * share:.1f} % of the knocks ({method}, {B2_SPLITS.get(split, split.removeprefix('robust:'))})."


def b2_skipped_text(skipped: dict) -> str:
    """The splits that were not formed, each with the reason `locate` gave."""
    if not skipped:
        return "Every split was formed."
    parts = [f"{B2_SPLITS.get(s, s.removeprefix('robust:'))} ({why.removesuffix(' (or no main set)')})" for s, why in skipped.items()]
    return "Not formed: " + "; ".join(parts) + "."


def ml_display(fits: dict) -> dict:
    """Hyperparameters of the 2d regressions: the settings from
    host/locate/methods.py, what the fits chose from manual.json (ml_fits)."""
    code = METHODS_PY.read_text(encoding="utf-8")
    grid = find(r"K_GRID = \(([\d, ]+)\)", code, "methods.py: K_GRID").group(1)
    inner = find(r"inner_folds: int = (\d+)", code, "methods.py: inner folds").group(1)
    find(r'KNeighborsRegressor\(n_neighbors=k, weights="distance"\)', code, "methods.py: k-NN")
    find(r"ConstantKernel\(1\.0, .*?\) \* RBF\(3\.0, .*?\) \+ WhiteKernel\(0\.1, ", code, "methods.py: GP kernel")
    find(r"GaussianProcessRegressor\(kernel, normalize_y=True", code, "methods.py: GP")
    mlp = find(r'hidden_layer_sizes=\((\d+), (\d+)\), solver="lbfgs", alpha=([\de.-]+), max_iter=(\d+)', code, "methods.py: MLP")
    n_in = sum(fits["features"].values())
    a, b = int(mlp.group(1)), int(mlp.group(2))
    ks = fits["knn_k"]
    usual = max(set(ks), key=ks.count)
    gp, scales = fits["gp_live"], fits["gp_length_scales"]
    return {
        "ml.features": str(n_in),
        "ml.k_grid": grid,
        "ml.inner": inner,
        "ml.k": str(usual),
        "ml.k_n": f"{ks.count(usual)} of {len(ks)}",
        "ml.gp_amp": f"{gp['amplitude']:.2f}",
        "ml.gp_len": f"{gp['length_scale']:.2f}",
        "ml.gp_noise": f"{gp['noise']:.4f}",
        "ml.gp_len_range": f"{min(scales):.1f}–{max(scales):.1f}",
        "ml.layers": f"{a} and {b}",
        "ml.alpha": f"{float(mlp.group(3)):g}",
        "ml.iter": thousands(int(mlp.group(4))),
        "ml.params": thousands((n_in + 1) * a + (a + 1) * b + (b + 1) * 2),
        "ml.limit": "{} of {}".format(*fits["mlp_at_iteration_limit"]),
    }


def now_display(acq: dict, kt: dict, fixed: dict, bus: dict) -> dict:
    """The sensor bus and the piezo path of the present firmware: knock_live's
    readout round, and knock_collect's one readout per knock (each FIFO as the
    knock left it, then what arrived meanwhile). `kt`: manual.json, knock_timing."""
    pre_samples, wait_ms, sensors = 5, acq["imu_wait_ms"], 9     # 4 samples before the trigger, one for the stamp
    live = bus["live_frames_per_round"] * 6 + 10
    frame = acq["header_frame_bytes"]
    sensor_bytes = (acq["header_frames"] + kt["tail_frames"]) * frame + 2 + 2 * (5 + 3)
    readout = fixed["readout_us"][1] / 1e3
    last_at = readout * (sensors - 1) / sensors
    need = (pre_samples * 2.5 + wait_ms + last_at) * 2500 / kt["period_min_us"]
    half = acq["ring_samples"] / acq["channels"] / 2 / acq["rate_per_channel_hz"] * 1e3
    copy = acq["copy_us"] / 1e3
    busy = copy + kt["scan_busy_us"] / 1e3
    sent = wait_ms + readout + kt["send_ms"]
    return {
        "now.live_bytes": f"{live:.0f}",
        "now.live_nominal_ms": f"{(sensors * live - 2) * bus['byte_us'] / 1e3:.1f}",     # I8 needs no mux write
        "now.sensor_kb": f"{sensor_bytes / 1e3:.1f}",
        "now.tail": str(kt["tail_frames"]),
        "now.sensor_ms": f"{readout / sensors:.0f}",
        "now.byte_us": f"{readout * 1e3 / sensors / sensor_bytes:.1f}",
        "now.need_ms": f"{need:.0f}",
        "now.spare_ms": f"{acq['header_ms'] - need:.0f}",
        "now.busy_ms": f"{busy:.1f}",
        "now.busy_pct": f"{100 * busy / half:.0f}",
        "now.unread_ms": f"{kt['unread_max_us'] / 1e3:.1f}",
        "now.send_ms": str(kt["send_ms"]),
        "now.kb": f"{kt['knock_bytes'] / 1e3:.0f}",
        "now.read_done_ms": f"{wait_ms + readout:.0f}",
        "now.sent_s": f"{sent / 1e3:.2f}",
        "now.ready_s": f"{(sent + kt['after_send_ms']) / 1e3:.2f}",
    }


def display_final(acq: dict, cf: dict, t10: dict, b1: dict, mf: dict, b2: dict, b2docs: dict, view: dict | None, fixed: dict) -> dict:
    p, bus, ic, tc = cf["piezo"], cf["bus"], cf["idle"], cf["t10"]
    d17 = b1["dec17"]
    cl = b1["dec18"]
    runs = {r["key"]: r for r in cf["b1_runs"]}
    fmt_runs = {}
    for key, r in runs.items():
        fmt_runs[f"run.{key}.pct"] = f"{r['pct']:.1f}"
        fmt_runs[f"run.{key}.c"] = str(r["correct"])
        fmt_runs[f"run.{key}.u"] = str(r["uncertain"])
        fmt_runs[f"run.{key}.w"] = str(r["wrong"])
        fmt_runs[f"run.{key}.ci"] = f"{r['interval95'][0]:.0f}–{r['interval95'][1]:.0f}"
    ch = lambda c: f"P{c}"  # noqa: E731
    d = {
        # piezo path
        "pz.adc_mhz": f"{p['adc_clock_mhz']:.0f}",
        "pz.prescaler": str(acq["adc_prescaler"]),
        "pz.sysclk_mhz": f"{acq['sysclk_hz'] / 1e6:.0f}",
        "pz.conv_us": f"{p['conversion_us']:.1f}",
        "pz.sample_us": f"{p['sample_time_us']:.2f}",
        "pz.sample_cycles": f"{acq['sample_time_cycles']:g}",
        "pz.conv_per_s": thousands(int(p["conversions_per_s"])),
        "pz.rate_ks": f"{p['rate_per_channel'] / 1e3:.0f}",
        "pz.ring_frames": str(p["ring_frames"]),
        "pz.half_frames": str(p["half_frames"]),
        "pz.half_ms": f"{p['half_ms']:.2f}",
        "pz.ring_ms": f"{p['ring_ms']:.2f}",
        "pz.frame_us": f"{p['frame_us']:.0f}",
        "pz.trig_counts": str(acq["trigger_counts"]),
        "pz.trig_samples": str(acq["trigger_samples"]),
        "pz.trig_mv": f"{p['trigger_mv']:.0f}",
        "pz.trig_us": f"{p['trigger_us']:.0f}",
        "pz.history_ms": str(acq["history_ms"]),
        "pz.copy_ms": f"{acq['copy_us'] / 1e3:.1f}",
        "pz.budget_ms": f"{acq['budget_ms_per_half']:.1f}",
        "pz.budget_pct": f"{p['budget_pct']:.0f}",
        "pz.irq": acq["dma_interrupt"],
        # accelerometer path
        "ac.fifo_bytes": str(acq["fifo_bytes"]),
        "ac.fifo_frames": str(acq["fifo_frames_headerless"]),
        "ac.fifo_ms": f"{bus['fifo_ms_headerless']:.0f}",
        "ac.header_frames": str(acq["header_frames"]),
        "ac.header_ms": str(acq["header_ms"]),
        "ac.byte_us": f"{bus['byte_us']:.1f}",
        "ac.byte_real_us": f"{bus['byte_us'] * acq['bus_slowdown_t04']:.1f}",
        "ac.visit_every_ms": f"{bus['visit_every_ms']:.0f}",
        "ac.visit_frames": str(bus["visit_frames_rounded"]),
        "ac.visit_bytes": str(bus["visit_bytes"]),
        "ac.visit_nominal_ms": f"{bus['visit_nominal_ms']:.1f}",
        "ac.visit_real_ms": f"{bus['visit_real_ms']:.1f}",
        "ac.slowdown": f"{acq['bus_slowdown_t04']:.2f}",
        "ac.cap_frames": str(mf["first_collect"]["read_cap_frames"]),
        "ac.cap_bytes": str(bus["cap_bytes"]),
        "ac.cap_real_ms": f"{bus['cap_real_ms']:.1f}",
        "ac.visit_measured_ms": f"{bus['visit_measured_ms']:.2f}",
        "ac.addressing": str(mf["first_collect"]["addressing_bytes_per_read"]),
        "ac.full_read_ms": str(acq["full_read"]["ms"]),
        "ac.live_frames": f"{bus['live_frames_per_round']:.0f}",
        # knock_collect
        "kc.window_pre_ms": str(acq["window_pre_ms"]),
        "kc.window_post_ms": str(acq["window_post_ms"]),
        "kc.window_frames": str(acq["window_frames"]),
        "kc.imu_wait_ms": str(acq["imu_wait_ms"]),
        "kc.rows_i": str(acq["knock_rows"]["I"]),
        "kc.rows_p": str(acq["knock_rows"]["P"]),
        "kc.send_s": f"{acq['knock_rows']['send_s']:.1f}",
        "kc.ready_s": f"{acq['ready_after_s']:.2f}",
        "kc.ready_first_s": f"{acq['first_version_ready_after_s']:.1f}",
        "kc.readout_ms": f"{acq['readout_us_expected'] / 1e3:.0f}",
        "kc.fifo_full_ms": str(acq["fifo_full_ms"]),
        "kc.proc_doc_us": thousands(acq["proc_us_with_bursts"]),
        "kc.old_bus_ms": f"{acq['first_version_bus_ms_per_half']:.1f}",
        # the idle recording
        "idle.knocks": str(ic["knocks"]),
        "idle.seconds": f"{ic['seconds']:.0f}",
        "idle.p2": str(ic["by_source"].get("P2", 0)),
        "idle.p3": str(ic["by_source"].get("P3", 0)),
        "idle.accepted": str(mf["idle_session"]["accepted"]),
        "idle.ignored": str(mf["idle_session"]["ignored"]),
        "idle.burst_only": str(ic["burst_only"]),
        "idle.burst_only_max": f"{ic['burst_only_max_dev']:.0f}",
        "idle.slow": ", ".join(str(k) for k in ic["slow"]),
        "idle.slow_n": str(len(ic["slow"])),
        "idle.slow_sources": ", ".join(ic["slow_sources"]),
        "idle.slow_max": f"{ic['slow_max_dev']:.0f}",
        "idle.knock": str(IDLE_KNOCK),
        "idle.quiet_rms": f"{min(ic['quiet_rms']):.1f}–{max(ic['quiet_rms']):.1f}",
        "idle.quiet_pre_max": f"{max(ic['quiet_pre_max']):.0f}",
        "idle.burst_ms": f"{ic['burst_ms']:.1f}",
        "idle.burst_from": minus(str(ic["burst_first_sample"])),
        "idle.burst_to": str(ic["burst_last_sample"]),
        "idle.burst_max_lo": f"{min(ic['burst_max']):.0f}",
        "idle.burst_max_hi": f"{max(ic['burst_max']):.0f}",
        "idle.burst_max_p2": f"{ic['burst_max'][2]:.0f}",
        "idle.burst_max_p1": f"{ic['burst_max'][1]:.0f}",
        "idle.burst_max_p3": f"{ic['burst_max'][3]:.0f}",
        "idle.large_p1": str(ic["large_samples"][1]),
        "idle.large_p3": str(ic["large_samples"][3]),
        "idle.large_p2": str(ic["large_samples"][2]),
        "idle.phase_p1": str(ic["large_on_one_phase"][1]),
        "idle.phase_p3": str(ic["large_on_one_phase"][3]),
        "idle.source": ic["source"],
        "idle.trig_frames": ", ".join(minus(f"{v:+.0f}") for v in ic["trigger_frames"]),
        "idle.proc_us": thousands(ic["proc_us"]),
        "idle.late_us": thousands(ic["late_us"]),
        "idle.fifo_max": str(ic["fifo_max"]),
        "idle.copy_us": thousands(ic["copy_us"]),
        "idle.base": ", ".join(f"{b:.0f}" for b in ic["base"]),
        "jumper.rest": "{}–{}".format(*fixed["loose_wire"]["rest"]),
        "jumper.usual": "{}–{}".format(*fixed["loose_wire"]["after"]),
        "jumper.t09": f"{fixed['loose_wire']['t09_rest']:.1f}",
        "jumper.knocks": str(fixed["loose_wire"]["knocks"]),
        # knock_collect after PR #49: STATUS.md, and the check sessions of
        # 21 December as the manager read them (data/manual.json)
        "fix.proc_us": "{}–{}".format(*(thousands(v) for v in fixed["proc_us"])),
        "fix.proc_before_us": thousands(fixed["proc_us_before"]),
        "fix.readout_ms": f"{fixed['readout_us'][1] / 1e3:.0f}",
        "fix.frames": str(fixed["frames"]),
        "fix.frames_expected": str(fixed["frames_expected"]),
        "fix.frames_ms": str(fixed["frames_ms"]),
        "fix.quiet_s": str(fixed["quiet_s"]),
        "fix.unread_us": thousands(mf["after_fix"]["unread_us_max"]),
        "fix.period": "{}–{}".format(*mf["after_fix"]["period_us"]),
        "fix.rise": "{} or {}".format(*fixed["rise"]["samples"]),
        "fix.rise_n": str(fixed["rise"]["windows"]),
        "fix.rise_of": str(fixed["rise"]["of"]),
        "fix.rise_knocks": str(fixed["rise"]["knocks"]),
        "fix.shift": "{}–{}".format(*mf["after_fix"]["common_shift"]["counts"]),
        "fix.shift_max": str(mf["after_fix"]["common_shift"]["largest"]),
        # t10
        "t10.knocks": str(len(tc["knocks"])),
        "t10.pos": minus("({:g}, {:g})".format(*t10["knock_xy_cm"])),
        "t10.first": ch(tc["nearest_two"][0]),
        "t10.second": ch(tc["nearest_two"][1]),
        "t10.order_ok": str(tc["first_two_as_expected"]),
        "t10.v_min": f"{tc['v_min']:.0f}",
        "t10.v_max": f"{tc['v_max']:.0f}",
        "t10.v_med": f"{tc['v_median']:.0f}",
        "t10.res_min": f"{tc['residual_min']:.0f}",
        "t10.res_max": f"{tc['residual_max']:.0f}",
        "t10.rail_near": str(tc["rail_knocks_near"]),
        "t10.rail_far": str(tc["rail_knocks_far"]),
        "t10.d_near": f"{min(tc['distances_cm']):.1f}",
        "t10.d_far": f"{max(tc['distances_cm']):.1f}",
        # Benchmark 1 after 16 December
        "d17.knocks": str(d17["knocks"]),
        "d17.peak_ratio": f"{d17['peak']['ratio']:.2f}",
        "d17.early_ratio": f"{d17['early_rms']['ratio']:.2f}",
        "d17.early_samples": str(d17["early_rms"]["samples"]),
        "d17.off_peak": str(d17["guard_off"]["peak"]),
        "d17.off_early": str(d17["guard_off"]["early_rms"]),
        "d17.early_answered_pct": f"{d17['early_rms']['pct_answered_stated']:.1f}",
        "cl.knocks": str(cl["knocks_per_run"]),
        # Benchmark 2 (documents)
        "b2.floor_mean": f"{b2docs['floor_grid_mean_cm']:.2f}",
        "b2.floor_median": f"{b2docs['floor_grid_median_cm']:.2f}",
        "b2.floor_even": f"{b2docs['floor_even_mean_cm']:.2f}",
    }
    d.update(fmt_runs)
    if view is not None:
        e = b2["evaluate"]
        best = view["best_leave_points_out"]
        lpo = e["splits"]["leave-points-out"]["methods"]
        d.update({
            "b2r.knocks": str(view["knocks"]),
            "b2r.data": b2_data_text(view),
            "b2r.none": b2_none_text(e["splits"]),
            "b2r.skipped": b2_skipped_text(e["skipped"]),
            "b2r.best": best or "none",
            "b2r.best_median": f"{lpo[best]['median_cm']:.2f}" if best else "–",
            "b2r.best_p90": f"{lpo[best]['p90_cm']:.2f}" if best else "–",
            "b2r.best_none_pct": f"{100 * lpo[best]['no_estimate_share']:.1f}" if best else "–",
            **{f"b2r.{m}_unseen": f"{lpo['2d-' + m]['median_cm']:.2f}" if "2d-" + m in lpo else "–" for m in ("knn", "mlp")},
            "b2r.b1_median": f"{lpo['b1']['median_cm']:.2f}" if "b1" in lpo else "–",
            "b2r.floor_median": f"{lpo['floor']['median_cm']:.2f}" if "floor" in lpo else "–",
            "b2r.points": str(len(e["error_map"]["points"])),
            "b2r.main_knocks": thousands(e["splits"]["leave-points-out"]["test_knocks"]),
        })
        for key, split in (("known", "random"), ("person", "leave-person-out"), ("later", "robust:later")):
            row = e["splits"].get(split, {}).get("methods", {}).get(best, {})
            d[f"b2r.{key}_median"] = f"{row['median_cm']:.2f}" if row.get("median_cm") is not None else "–"
        spread = lambda values: f"{min(values):.1f}–{max(values):.1f}" if values else "–"  # noqa: E731
        d["b2r.corners"] = spread(corner_errors(e["error_map"]["points"], (15, 10)))
        d["b2r.physical"] = spread([m["median_cm"] for n, m in lpo.items() if n in B2_PHYSICAL and m["median_cm"] is not None])
        d["b2r.learned"] = spread([m["median_cm"] for n, m in lpo.items() if n.startswith("2d-") and m["median_cm"] is not None])
    le = b2["live_eval"]
    if le is not None:
        s = le["score"]
        d.update({
            "b2l.method": le["method"],
            "b2l.knocks": str(s["knocks"]),
            "b2l.median": f"{s['median_cm']:.2f}" if s["median_cm"] is not None else "–",
            "b2l.p90": f"{s['p90_cm']:.2f}" if s["p90_cm"] is not None else "–",
            "b2l.within2": f"{100 * s['within_target_share']:.0f}",
            "b2l.within_floor": f"{100 * s['within_b1_floor_share']:.0f}",
            "b2l.zone": f"{100 * s['zone_accuracy_all']:.0f}",
            "b2l.mean": f"{s['mean_cm']:.2f}" if s["mean_cm"] is not None else "–",
            "b2l.max": f"{s['max_cm']:.2f}" if s["max_cm"] is not None else "–",
            "b2l.estimated": str(s["estimated"]),
            "b2l.fitted": thousands(le["knocks_fitted"]),
            "b2l.first_to_screen_ms": f"{le['timing']['first_line_to_screen']['median_ms']:.0f}",
            "b2l.first_to_screen_max_ms": f"{le['timing']['first_line_to_screen']['max_ms']:.0f}",
        })
        if view is not None:
            if le["knocks_fitted"] != b2["evaluate"]["splits"]["leave-points-out"]["test_knocks"]:
                raise SourceError("data/b2/: the live model was not fitted on the knocks of the offline evaluation")
            at = live_positions(le, b2["evaluate"]["error_map"]["points"])
            if at["trained_on"]:
                raise SourceError("data/b2/live_eval.json: a live position is a training point; the slides call them new")
            d["b2l.positions"] = str(at["positions"])
            d["b2l.near"] = f"{at['nearest_max_cm']:.0f}"
    # typed by hand: earlier data sets, the fault of I5
    for key, step in zip(("first", "second", "third"), mf["b2_growth"]["steps"], strict=True):
        d.update({f"grow.{key}_knocks": thousands(step["knocks"]), f"grow.{key}_points": str(step["points"]),
                  f"grow.{key}_median": f"{step['median_cm']:.2f}", f"grow.{key}_near": f"{step['nearest_point_cm']:.1f}"})
    # the sensor bus and the piezo path of the present firmware (backup slide)
    d.update(now_display(acq, mf["knock_timing"], fixed, bus))
    d.update(ml_display(mf["ml_fits"]))
    i5 = mf["i5_fault"]
    d.update({
        "i5.good": i5["last_good"]["time"],
        "i5.good_knocks": thousands(i5["last_good"]["knocks"]),
        "i5.bad": i5["bad_by"],
        "i5.first_bad": str(i5["first_bad_knock_about"]),
        "i5.sessions": str(i5["sessions_without"]),
        "i5.sessions_time": i5["sessions_time"],
        "i5.later_knocks": str(i5["later_knocks"]),
        "i5.bus_errors": str(i5["bus_errors"]),
        "i5.idle_h": str(i5["idle_before_h"]),
        "i5.without": f"{i5['accuracy_without']['median_cm']:.2f}",
        "i5.without_knocks": str(i5["accuracy_without"]["knocks"]),
        "i5.repair": i5["repair_status"],
    })
    return d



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
    plate = {
        "t02": parse_t02(PLATE_LOGS["t02"]),
        "t09": parse_t09(PLATE_LOGS["t09"], needs_result=False),   # ends after the fourth knock, no RESULT line
        "t06": parse_t06(PLATE_LOGS["t06"]),
        "t05": parse_t05(PLATE_LOGS["t05"]),
    }
    ev = parse_eval()
    manual = parse_manual()
    c = calc(design, logs, status, page, b1, layout)
    c.update(calc_plate(design, logs["t09"], plate, ev, manual))
    tables = parse_tables()
    tables["gains"] = gains_table(ev, manual)

    # the final deck
    acq = parse_acquisition()
    idle = parse_idle()
    t10 = parse_t10(layout)
    later = parse_b1_later()
    mf = manual_final()
    fixed = parse_collect_status()
    b2docs = parse_b2_docs()
    b2 = parse_b2_results()
    view = b2_view(b2, b2docs)
    cf = calc_final(design, logs, acq, idle, t10, later, mf, ev)
    shown = display(design, logs, status, page, b1, layout, c, plate, ev, manual)
    shown.update(display_final(acq, cf, t10, later, mf, b2, b2docs, view, fixed))
    return {
        "meta": {
            "generated_by": "slides/final/tools/build_numbers.py",
            "sources": [
                "docs/bench/results/*.log",
                "docs/bench/STATUS.md",
                "docs/bench/tests/t09_piezo_dc.md",
                "Final_Proposal_v2_EN.md",
                "firmware/knock-bench/src/board.rs (pin map), piezo.rs, imu.rs; firmware/knock-drivers/src/piezo.rs",
                "docs/app/benchmark1.md, collect.md, benchmark2.md, benchmark2-guide.md",
                "host/live/README.md",
                "docs/app/results/2026-12-16_152935_eval.json",
                "slides/progress-1/data/manual.json and slides/final/data/manual.json (typed by hand; each entry names its source)",
                "slides/final/data/excerpts/ (cut from recordings by tools/excerpt.py)",
                "slides/final/data/b2/ (written by tools/import_b2.py)",
            ],
        },
        "logs": logs,
        "plate": plate,
        "eval": {key: value for key, value in ev.items() if key != "trials"},
        "manual": manual,
        "manual_final": mf,
        "status": status,
        "t09_page": page,
        "design": design,
        "benchmark1": b1,
        "benchmark1_later": later,
        "layout": layout,
        "acquisition": acq,
        "t10": t10,
        "idle": {key: value for key, value in idle.items() if key not in ("counts", "samples")},
        "collect_status": fixed,
        "b2_docs": b2docs,
        "b2": b2,
        "b2_view": view,
        "calc": c,
        "final": cf,
        "tables": tables,
        "tests": test_status(design, logs, status, plate, ev, manual),
        "display": shown,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DECK / "data" / "results.json")
    parser.add_argument("--check", action="store_true", help="fail if the file on disk differs from a fresh build")
    args = parser.parse_args()
    try:
        results = build()
    except SourceError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    text = json.dumps(results, indent=1, ensure_ascii=False) + "\n"
    if args.check:
        stale = not args.out.exists() or args.out.read_text(encoding="utf-8") != text
        if stale:
            print(f"stale: {args.out.relative_to(REPO)}", file=sys.stderr)
        return 1 if stale else 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8")
    print(f"wrote {args.out.relative_to(REPO)} ({len(results['display'])} display values)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
