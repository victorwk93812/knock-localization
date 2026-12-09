#!/usr/bin/env python3
"""Export the deck to PDF with headless Chromium (reveal's ?print-pdf).

    python3 slides/progress-1/tools/export_pdf.py

Writes out/progress-1.pdf: one page per slide state, so a slide with four
fragments becomes five pages, in the order they are shown. The live-demo
video is left out of the PDF. Chromium runs without network access.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from deckserver import DECK, print_pdf, serve


def pages(pdf: bytes) -> int:
    """Number of pages, from the PDF's page objects."""
    return len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", pdf))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DECK / "out" / "progress-1.pdf")
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with serve() as url:
        # The deck sets this flag when reveal has laid out the print pages
        # and every image is decoded (js/deck.js).
        try:
            pdf = print_pdf(url + "?print-pdf", "window.deckPdfReady === true")
        except (OSError, RuntimeError, TimeoutError) as error:
            print(f"error: no PDF: {error}", file=sys.stderr)
            return 1
    count = pages(pdf)
    if count < 20:
        print(f"error: the PDF has only {count} pages; not written", file=sys.stderr)
        return 1
    args.out.write_bytes(pdf)
    print(f"wrote {args.out} ({count} pages, {len(pdf) / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
