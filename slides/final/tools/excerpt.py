#!/usr/bin/env python3
"""Cut the small excerpts the deck needs out of recordings that stay out of
the repository (data/ is ignored by git).

    python3 slides/final/tools/excerpt.py idle <session>/raw.log [--knock 33]
    python3 slides/final/tools/excerpt.py t10 <t10 csv>

Writes, into slides/final/data/excerpts/:

idle-20261218.log
    Lines of the recorder's raw.log of the idle session of 18 December 2026,
    copied unchanged: the first settings line and the status lines after it,
    every K and E line, and every P row of one knock (default 33).
idle-20261218-knocks.csv
    One row per knock of that session, computed here from its P rows:
    trigger source, flags, the resting level of each channel (median of the
    first 50 rows, -100 ... -51) and the largest deviation from it anywhere
    in the 1100 rows.
t10-20261218.csv
    One row per knock of the t10 file of 18 December 2026: the onset times
    the firmware wrote (`# knock <n> onsets_us,...`, copied), and per channel
    whether any sample of the window is on an ADC rail (0 or 4095).

No path of this machine is written into the outputs; the file names in the
headers are base names. Standard library only.
"""

from __future__ import annotations

import argparse
import statistics
import sys
from pathlib import Path

DECK = Path(__file__).resolve().parents[1]
OUT = DECK / "data" / "excerpts"

IDLE_LOG = "idle-20261218.log"
IDLE_KNOCKS = "idle-20261218-knocks.csv"
T10 = "t10-20261218.csv"
BASELINE_ROWS = 50


def idle(raw: Path, knock: int) -> None:
    lines = raw.read_text(encoding="utf-8").splitlines()
    keep: list[str] = []
    settings_seen = False
    status_after_settings = 0
    current: int | None = None
    rows: dict[int, list[list[int]]] = {}
    heads: dict[int, tuple[str, str]] = {}
    for line in lines:
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        text = parts[2]
        if text.startswith("# knock_collect") and not settings_seen:
            settings_seen = True
            keep.append(line)
        elif text.startswith("# status") and settings_seen and status_after_settings < 3 and current is None:
            status_after_settings += 1
            keep.append(line)
        elif text.startswith("K:"):
            n, src, _ = text[2:].split(",")
            current = int(n)
            rows[current] = []
            heads[current] = (src, "")
            keep.append(line)
        elif text.startswith("P:") and current is not None:
            values = [int(v) for v in text[2:].split(",")]
            rows[current].append(values)
            if current == knock:
                keep.append(line)
        elif text.startswith("E:") and current is not None:
            flags = text.split(",")[3]
            heads[current] = (heads[current][0], flags)
            keep.append(line)
            current = None
    if knock not in rows or len(rows[knock]) != 1100:
        raise SystemExit(f"error: knock {knock} has no complete piezo window in {raw.name}")
    OUT.mkdir(parents=True, exist_ok=True)
    header = [
        f"## excerpt of {raw.parent.name}/{raw.name} (data/collect/, not in the repository), written by slides/final/tools/excerpt.py",
        f"## kept unchanged: the first settings line and the three status lines after it, every K and E line, the P rows of knock {knock}",
        "## columns: seconds since the start of the recording, source, line (tab-separated)",
    ]
    (OUT / IDLE_LOG).write_text("\n".join(header + keep) + "\n", encoding="utf-8")

    table = [
        f"# computed by slides/final/tools/excerpt.py from the P rows of {raw.parent.name}/{raw.name}",
        f"# base = median of the first {BASELINE_ROWS} rows (samples -100 ... -{101 - BASELINE_ROWS}); dev = largest |sample - base| in all 1100 rows",
        "knock,source,flags,rows,base0,base1,base2,base3,dev0,dev1,dev2,dev3",
    ]
    for n, frames in rows.items():
        chans = list(zip(*[f[1:] for f in frames]))
        base = [statistics.median(c[:BASELINE_ROWS]) for c in chans]
        dev = [max(abs(v - b) for v in c) for c, b in zip(chans, base)]
        src, flags = heads[n]
        table.append(",".join([str(n), src, flags, str(len(frames))] + [f"{b:g}" for b in base] + [f"{d:g}" for d in dev]))
    (OUT / IDLE_KNOCKS).write_text("\n".join(table) + "\n", encoding="utf-8")
    print(f"wrote {OUT / IDLE_LOG} ({len(keep)} lines) and {OUT / IDLE_KNOCKS} ({len(rows)} knocks)")


def t10(csv: Path) -> None:
    onsets: dict[int, list[str]] = {}
    rails: dict[int, list[bool]] = {}
    for line in csv.read_text(encoding="utf-8").splitlines():
        if line.startswith("# knock ") and "onsets_us," in line:
            n = int(line.split()[2])
            onsets[n] = line.split("onsets_us,")[1].split(",")
        elif line and not line.startswith("#"):
            fields = line.split(",")
            n = int(fields[0])
            values = [int(v) for v in fields[3:7]]
            flags = rails.setdefault(n, [False] * 4)
            for k, v in enumerate(values):
                flags[k] = flags[k] or v <= 0 or v >= 4095
    if not onsets or set(onsets) != set(rails):
        raise SystemExit(f"error: {csv.name}: onset lines and sample rows do not match")
    lines = [
        f"# excerpt of {csv.name} (data/bench/, not in the repository), written by slides/final/tools/excerpt.py",
        "# onset0..3: the firmware's `# knock <n> onsets_us` line, copied (us from the trigger, scan skew corrected)",
        "# rail0..3: 1 if any sample of that channel in the window is 0 or 4095",
        "knock,onset0,onset1,onset2,onset3,rail0,rail1,rail2,rail3",
    ]
    for n in sorted(onsets):
        lines.append(",".join([str(n)] + onsets[n] + [str(int(r)) for r in rails[n]]))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / T10).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {OUT / T10} ({len(onsets)} knocks)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="what", required=True)
    p = sub.add_parser("idle", help="the idle recording of 18 December 2026")
    p.add_argument("raw", type=Path)
    p.add_argument("--knock", type=int, default=33)
    p = sub.add_parser("t10", help="the t10 file of 18 December 2026, knocks at (-8, 4) cm")
    p.add_argument("csv", type=Path)
    args = parser.parse_args()
    if args.what == "idle":
        idle(args.raw, args.knock)
    else:
        t10(args.csv)
    return 0


if __name__ == "__main__":
    sys.exit(main())
