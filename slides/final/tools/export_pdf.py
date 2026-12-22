#!/usr/bin/env python3
"""Export the deck to PDF with headless Chromium (reveal's ?print-pdf).

    python3 slides/final/tools/export_pdf.py

Writes out/final.pdf: one page per slide state, so a slide with four
fragments becomes five pages, in the order they are shown. The live-demo
video is left out of the PDF. Chromium runs without network access.

The final deck shares the authors file of the progress deck. If
slides/progress-1/data/authors.local.json exists (written by
slides/progress-1/tools/authors.py), the deck shows the authors' names, and
the PDF goes to out/final.named.pdf, which git ignores. The committed
out/final.pdf is the public build with placeholders and is not touched then.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from deckserver import DECK, print_pdf, serve

ATTEMPTS = 3
AUTHORS = DECK.parent / "progress-1" / "data" / "authors.local.json"


def pages(pdf: bytes) -> int:
    """Number of pages, from the PDF's page objects."""
    return len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", pdf))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, help="default: out/final.pdf, or out/final.named.pdf "
                        "while slides/progress-1/data/authors.local.json exists")
    args = parser.parse_args()
    named = AUTHORS.exists()
    if args.out is None:
        args.out = DECK / "out" / ("final.named.pdf" if named else "final.pdf")
    elif named and args.out.resolve() == (DECK / "out" / "final.pdf").resolve():
        print("error: slides/progress-1/data/authors.local.json exists, so this PDF would carry the authors' "
              "names, and out/final.pdf is committed. Run slides/progress-1/tools/authors.py --clear first, "
              "or leave --out away.", file=sys.stderr)
        return 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with serve() as url:
        # The deck sets this flag when reveal has laid out the print pages
        # and every image is decoded (js/deck.js).
        # An export takes about 4 s. Now and then (2 of 9 tries on 22 December
        # 2026) the page never gets ready, cause not found; a new browser does.
        for attempt in range(1, ATTEMPTS + 1):
            try:
                pdf = print_pdf(url + "?print-pdf", "window.deckPdfReady === true", timeout=30)
                break
            except (OSError, RuntimeError, TimeoutError) as error:
                print(f"attempt {attempt} of {ATTEMPTS}: no PDF: {error}", file=sys.stderr)
        else:
            return 1
    count = pages(pdf)
    if count < 20:
        print(f"error: the PDF has only {count} pages; not written", file=sys.stderr)
        return 1
    args.out.write_bytes(pdf)
    print(f"wrote {args.out} ({count} pages, {len(pdf) / 1e6:.1f} MB), "
          + ("with the authors' names: do not commit" if named else "public build with placeholders"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
