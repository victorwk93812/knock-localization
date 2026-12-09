#!/usr/bin/env python3
"""Export the deck to PDF with headless Chromium (reveal's ?print-pdf).

    python3 slides/progress-1/tools/export_pdf.py

Writes out/progress-1.pdf: one page per slide state, so a slide with four
fragments becomes five pages, in the order they are shown. The live-demo
video is left out of the PDF. Chromium runs without network access.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from deckserver import DECK, run_chromium, serve


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DECK / "out" / "progress-1.pdf")
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    if args.out.exists():
        args.out.unlink()
    with serve() as url:
        run = run_chromium(
            "--window-size=1600,900", "--virtual-time-budget=30000",
            "--no-pdf-header-footer", f"--print-to-pdf={args.out}",
            url + "?print-pdf",
        )
    if not args.out.exists():
        print(f"error: Chromium wrote no PDF:\n{run.stderr[-800:]}", file=sys.stderr)
        return 1
    print(f"wrote {args.out} ({args.out.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
