#!/usr/bin/env python3
"""Extract the numbers the report plots from the saved bench logs.

Reads the defmt logs in docs/bench/results/ and writes small CSV files to
report/figures/plotdata/, which the pgfplots figures read. Standard library only.

    python3 report/scripts/extract_logs.py          (from the repository root)
    uv run --no-project report/scripts/extract_logs.py

The logs of 9 December 2026 are on the branch origin/docs/t09-result until it
is merged; a log that is not in the working tree is read from that branch with
`git show`. Every output row names the log it came from.
"""

from __future__ import annotations

import csv
import re
import statistics
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RESULTS = "docs/bench/results"
OUT = REPO / "report" / "figures" / "plotdata"
FALLBACK_REF = "origin/docs/t09-result"

T04 = "2026-12-05_132410_t04.log"
T04_FIRST = "2026-12-03_t04_full.log"
T05_RUNS = [
    "2026-12-04_t05_breadboard.log",
    "2026-12-05_133609_t05_verbose.log",
    "2026-12-09_164726_t05_verbose.log",
]
T06_RUNS = ["2026-12-04_t06_breadboard.log", "2026-12-05_165445_t06.log"]
T09_RUNS = ["2026-12-09_163206_t09.log", "2026-12-09_164852_t09.log"]

# Module taped number at each sensor position during the runs of 4 to 9
# December (docs/bench/STATUS.md, "Modules after the first bench run").
MODULE_AT = {0: 0, 1: 1, 2: 4, 3: 3, 4: 9, 5: 5, 6: 6, 7: 7, 8: 8}


def read_log(name: str) -> tuple[list[str], str]:
    """Lines of a log and where it was read from."""
    path = REPO / RESULTS / name
    if path.exists():
        return path.read_text(encoding="utf-8").splitlines(), "working tree"
    shown = subprocess.run(
        ["git", "-C", str(REPO), "show", f"{FALLBACK_REF}:{RESULTS}/{name}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if shown.returncode != 0:
        sys.exit(f"{name}: not in the working tree and not on {FALLBACK_REF}")
    return shown.stdout.splitlines(), FALLBACK_REF


def write_csv(name: str, header: list[str], rows: list[list[object]]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / name, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)
    print(f"wrote {(OUT / name).relative_to(REPO)} ({len(rows)} rows)")


def t04_table(lines: list[str]) -> dict[int, tuple[int, int, float]]:
    """sensor -> (frames, expected, deviation in percent)."""
    out = {}
    pat = re.compile(r"\]\s+I(\d)\s+\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*([+-]?\d+\.\d+)\s*\|")
    for line in lines:
        m = pat.search(line)
        if m:
            out[int(m[1])] = (int(m[2]), int(m[3]), float(m[4]))
    return out


def t04_loop(lines: list[str]) -> tuple[int, int, int, int]:
    pat = re.compile(r"loop time min/avg/max = (\d+)/(\d+)/(\d+) us over (\d+) rounds")
    for line in lines:
        m = pat.search(line)
        if m:
            return int(m[1]), int(m[2]), int(m[3]), int(m[4])
    sys.exit("t04: no loop-time line")


def t05_rates(lines: list[str]) -> dict[int, float]:
    out = {}
    pat = re.compile(r"I(\d): (\d+\.\d+) frames/s \((\d+) frames in (\d+) ms")
    for line in lines:
        m = pat.search(line)
        if m:
            out[int(m[1])] = 1000.0 * int(m[3]) / int(m[4])
    return out


def t06_table(lines: list[str]) -> dict[int, list[float]]:
    """sensor -> [samples, mean x, y, z, rms x, y, z, |a|, dyn rms, 5 sigma]."""
    out = {}
    pat = re.compile(
        r"\]\s+(\d)\s+\|\s*(\d+)\s*\|\s*([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s*\|"
        r"\s*([\d.]+)\s+([\d.]+)\s+([\d.]+)\s*\|\s*([\d.]+)\s*\|\s*([\d.]+)\s*\|\s*([\d.]+)"
    )
    for line in lines:
        m = pat.search(line)
        if m:
            out[int(m[1])] = [float(x) for x in m.groups()[1:]]
    return out


def t09_idle(lines: list[str]) -> dict[int, tuple[float, int, float]]:
    """channel -> (mean counts, mV as printed, RMS counts)."""
    out = {}
    pat = re.compile(r"A(\d): mean ([\d.]+) counts \((\d+) mV\), RMS ([\d.]+),")
    for line in lines:
        m = pat.search(line)
        if m:
            out[int(m[1])] = (float(m[2]), int(m[3]), float(m[4]))
    return out


def main() -> None:
    # --- output data rate -------------------------------------------------
    t04_lines, _ = read_log(T04)
    t04 = t04_table(t04_lines)
    t05 = [t05_rates(read_log(name)[0]) for name in T05_RUNS]
    rows = []
    for k in range(9):
        frames, expected, dev = t04[k]
        t04_rate = 400.0 * frames / expected
        rates = [run[k] for run in t05]
        rows.append(
            [
                k,
                MODULE_AT[k],
                f"{dev:.2f}",
                f"{t04_rate:.2f}",
                *[f"{r:.2f}" for r in rates],
                *[f"{100 * (r / 400 - 1):.2f}" for r in rates],
            ]
        )
    write_csv(
        "odr.csv",
        [
            "sensor", "module", "t04_dev_pct", "t04_rate",
            "t05a_rate", "t05b_rate", "t05c_rate",
            "t05a_dev_pct", "t05b_dev_pct", "t05c_dev_pct",
        ],
        rows,
    )
    devs = [t04[k][2] for k in range(9)]
    print(f"  t04 deviation: min {min(devs):+.2f} %, max {max(devs):+.2f} %, "
          f"median {statistics.median(devs):+.2f} %")
    for name, run in zip(T05_RUNS, t05):
        print(f"  {name}: {min(run.values()):.1f} .. {max(run.values()):.1f} frames/s")

    # --- readout loop time --------------------------------------------------
    rows = []
    for name in (T04_FIRST, T04):
        lines, _ = read_log(name)
        lo, avg, hi, rounds = t04_loop(lines)
        rows.append([name, lo, avg, hi, rounds])
    write_csv("t04_loop.csv", ["log", "min_us", "avg_us", "max_us", "rounds"], rows)

    # --- noise ----------------------------------------------------------------
    t06 = [t06_table(read_log(name)[0]) for name in T06_RUNS]
    rows = []
    for k in range(10):
        a, b = t06[0][k], t06[1][k]
        rows.append([k, *[f"{v:.2f}" for v in a[4:7]], f"{a[8]:.2f}",
                     *[f"{v:.2f}" for v in b[4:7]], f"{b[8]:.2f}", int(b[0])])
    write_csv(
        "noise.csv",
        ["sensor", "a_rms_x", "a_rms_y", "a_rms_z", "a_dyn",
         "b_rms_x", "b_rms_y", "b_rms_z", "b_dyn", "b_samples"],
        rows,
    )
    for name, run in zip(T06_RUNS, t06):
        dyn = [run[k][8] for k in range(9)]
        print(f"  {name}: median dynamic RMS {statistics.median(dyn):.2f} mg, "
              f"max {max(dyn):.2f} mg (I{dyn.index(max(dyn))})")

    # --- piezo idle level ---------------------------------------------------
    rows = []
    for name in T09_RUNS:
        lines, source = read_log(name)
        idle = t09_idle(lines)
        for ch in range(4):
            mean, mv, rms = idle[ch]
            rows.append([name, ch, f"{mean:.1f}", mv, f"{rms:.2f}", source])
    write_csv("piezo_idle.csv", ["log", "channel", "mean_counts", "mv", "rms_counts", "read_from"], rows)


if __name__ == "__main__":
    main()
