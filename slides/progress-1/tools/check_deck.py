#!/usr/bin/env python3
"""Check the deck in headless Chromium and render every state to PNG.

    python3 slides/progress-1/tools/check_deck.py            # audit at both sizes
    python3 slides/progress-1/tools/check_deck.py --shots    # also write PNGs

The audit (the deck's ?audit mode, see js/deck.js) reports per slide: the
number of fragments, elements that leave the slide, the smallest text size,
and formulas that did not render. It fails on overflow, on text below 20 px
(on the 1600 × 900 canvas), on a KaTeX error and on a number missing from
results.json. Chromium runs without network access, so a file that would
come from a CDN counts as a failure too.

The PNGs go to out/shots/<width>x<height>/s<slide>-f<fragment>.png (ignored
by git). Look at them: the audit does not see overlaps or ugly layouts.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from deckserver import DECK, run_chromium, serve

SIZES = [(1920, 1080), (1280, 720)]
MIN_FONT_PX = 20.0
JOBS = 4


def audit(url: str, width: int, height: int) -> dict:
    run = run_chromium(f"--window-size={width},{height}", "--virtual-time-budget=20000", "--dump-dom", url + "?audit")
    match = re.search(r'<pre id="audit">(.*?)</pre>', run.stdout, re.S)
    if not match:
        raise SystemExit(f"error: no audit report at {width}x{height}; Chromium said:\n{run.stderr[-800:]}")
    return json.loads(html.unescape(match.group(1)))


def shot(url: str, width: int, height: int, h: int, f: int, out: Path) -> str | None:
    run = run_chromium(
        f"--window-size={width},{height}", "--virtual-time-budget=8000",
        f"--screenshot={out}", f"{url}?at={h},{f}",
    )
    return None if out.exists() else f"no screenshot for slide {h} fragment {f}: {run.stderr[-300:]}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--shots", action="store_true", help="write a PNG of every slide and fragment state")
    parser.add_argument("--out", type=Path, default=DECK / "out" / "shots")
    args = parser.parse_args()

    failures: list[str] = []
    with serve() as url:
        for width, height in SIZES:
            report = audit(url, width, height)
            states = sum(s["fragments"] + 1 for s in report["slides"])
            print(f"{width}x{height}: {len(report['slides'])} slides, {states} states")
            for problem in report["problems"]:
                failures.append(f"{width}x{height}: {problem}")
            if not report["katexLoaded"]:
                failures.append(f"{width}x{height}: KaTeX did not load")
            for s in report["slides"]:
                tag = f"{width}x{height} slide {s['h'] + 1} ({s['id']})"
                if s["overflow"]:
                    failures.append(f"{tag}: outside the slide: {', '.join(s['overflow'])}")
                if s["minFontPx"] is not None and s["minFontPx"] < MIN_FONT_PX - 0.05:
                    failures.append(f"{tag}: text at {s['minFontPx']} px, below {MIN_FONT_PX:.0f} px")
                if s["katexErrors"] or s["unrenderedTex"]:
                    failures.append(f"{tag}: a formula did not render")
                print(f"  {s['h'] + 1:2d} {s['id']:11s} fragments {s['fragments']}  formulas {s['formulas']:2d}  "
                      f"min text {s['minFontPx']} px  {'OVERFLOW' if s['overflow'] else 'ok'}")
            if args.shots:
                folder = args.out / f"{width}x{height}"
                folder.mkdir(parents=True, exist_ok=True)
                for old in folder.glob("*.png"):
                    old.unlink()
                jobs = [
                    (url, width, height, s["h"], f, folder / f"s{s['h'] + 1:02d}-f{f + 1}.png")
                    for s in report["slides"] for f in range(-1, s["fragments"])
                ]
                with ThreadPoolExecutor(max_workers=JOBS) as pool:
                    failures += [e for e in pool.map(lambda j: shot(*j), jobs) if e]
                print(f"  {len(jobs)} PNGs in {folder}")

    for failure in failures:
        print(f"FAIL: {failure}", file=sys.stderr)
    print("deck check: " + ("FAILED" if failures else "ok"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
