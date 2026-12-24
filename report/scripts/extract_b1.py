#!/usr/bin/env python3
"""CSV files for the figures b1-guard and fw-idle-knock. Standard library only.

    python3 report/scripts/extract_b1.py [--data <data directory>]

b1_guard.csv: the five Benchmark 1 sessions decided again for a range of guard
ratios, from the scaled amplitudes (c_i * A_i) the board sent. The session of
16 December 2026 is in the repository (docs/app/results/), the other four are
in data/live/, which git ignores. At the ratio a session was run with, the
counts must be the board's own; the script stops if they are not.

fw_idle_knock.csv: knock 33 of the session 20261218-223500_idle, from the
excerpt in slides/final/data/excerpts/, as deviation from the median of the
first 50 samples.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / "report" / "figures" / "plotdata"
SESSIONS = [  # column, file, ratio on the board
    ("s1", "docs/app/results/2026-12-16_152935_eval.json", 1.05),
    ("s2", "live/2026-12-17_164022_eval.json", 1.05),
    ("s3", "live/2026-12-17_165730_eval.json", 1.10),
    ("s4", "live/2026-12-18_131629_eval.json", 1.05),
    ("s5", "live/2026-12-18_132111_eval.json", 1.05),
]
RATIOS = [round(1 + 0.05 * i, 2) for i in range(21)]


def decide(amps: list[float | None], ratio: float) -> int | None:
    vals = [-math.inf if a is None or math.isnan(a) else a for a in amps]
    order = sorted(range(9), key=lambda i: -vals[i])
    return order[0] if vals[order[0]] >= ratio * vals[order[1]] else None


def counts(trials: list[dict], ratio: float) -> tuple[int, int, int]:
    got = [(t["target"], decide(t["amplitudes_mg"], ratio)) for t in trials]
    ok = sum(z == g for z, g in got)
    unsure = sum(g is None for _, g in got)
    return ok, unsure, len(got) - ok - unsure


def write(name: str, header: list[str], rows: list[list[object]]) -> None:
    with open(OUT / name, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)
    print(f"wrote {name} ({len(rows)} rows)")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", type=Path, default=REPO / "data")
    data = ap.parse_args().data

    table: dict[str, list[tuple[int, int, int]]] = {}
    for key, name, board_ratio in SESSIONS:
        path = REPO / name if name.startswith("docs/") else data / name
        trials = json.loads(path.read_text(encoding="utf-8"))["trials"]
        board = [(t["target"], t["predicted"]) for t in trials]
        ok = sum(z == a for z, a in board)
        unsure = sum(a is None or a == "?" for _, a in board)
        seen = (ok, unsure, len(board) - ok - unsure)
        if counts(trials, board_ratio) != seen:
            raise SystemExit(f"{name}: replay {counts(trials, board_ratio)}, board {seen}")
        table[key] = [counts(trials, r) for r in RATIOS]
    write(
        "b1_guard.csv",
        ["ratio"] + [f"{k}_{c}" for k in table for c in ("correct", "uncertain", "wrong")],
        [[r] + [v for k in table for v in table[k][i]] for i, r in enumerate(RATIOS)],
    )

    rows = []
    inside = False
    log = REPO / "slides/final/data/excerpts/idle-20261218.log"
    for line in log.read_text(encoding="utf-8").splitlines():
        text = line.split("\t")[-1]
        if text.startswith("K:"):
            inside = text.startswith("K:33,")
        elif inside and text.startswith("P:"):
            rows.append([int(x) for x in text[2:].split(",")])
    base = [statistics.median(r[k + 1] for r in rows[:50]) for k in range(4)]
    write(
        "fw_idle_knock.csv",
        ["t_ms", "a0", "a1", "a2", "a3"],
        [[f"{r[0] / 100:.2f}"] + [r[k + 1] - base[k] for k in range(4)] for r in rows],
    )


if __name__ == "__main__":
    main()
