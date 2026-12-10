#!/usr/bin/env python3
"""Put the authors' names and the course name into local builds, not into git.

    python3 tools/authors.py            # authors.env -> the two local files
    python3 tools/authors.py --status   # is a named build active? (prints no names)
    python3 tools/authors.py --clear    # remove the local files: public build again

Reads `authors.env` at the top of the repository (git-ignored; copy
`authors.env.example`) and writes two git-ignored files:

    slides/progress-1/data/authors.local.json   read by the deck (js/deck.js)
    report/authors.local.tex                    read by the report (main.tex)

While these files exist, the deck shows the names, `export_pdf.py` writes
`out/progress-1.named.pdf` and `latexmk` writes `main-named.pdf`. The
committed PDFs and every tracked file stay as they are.

The report is set with pdflatex, which has no glyphs for names outside the
Latin script. For such a name give a romanized form as well (`AUTHOR_1_ROMAN`,
`COURSE_ROMAN`); the deck shows the original, the report the romanized form.
Without it this script stops and writes no file for the report.

Standard library only. This script never prints a name.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ENV = "authors.env"
DECK_FILE = "slides/progress-1/data/authors.local.json"
REPORT_FILE = "report/authors.local.tex"

_KEY = re.compile(r"[A-Z][A-Z0-9_]*\Z")
_AUTHOR = re.compile(r"AUTHOR_(\d+)\Z")

_TEX = {
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}


class AuthorsError(Exception):
    """A problem with authors.env. The message never contains a value."""


def parse_env(text: str) -> dict[str, str]:
    """`KEY=VALUE` lines. Blank lines and lines starting with `#` are skipped;
    one pair of quotes around a value is removed. A `#` inside a value is part
    of the value."""
    values: dict[str, str] = {}
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or not _KEY.match(key):
            raise AuthorsError(f"{ENV}, line {number}: expected KEY=VALUE")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1].strip()
        values[key] = value
    return values


def tex_escape(text: str) -> str:
    """`text` as LaTeX source that prints these characters."""
    return "".join(_TEX.get(ch, ch) for ch in text)


def pdflatex_can_set(text: str) -> bool:
    """True for printable ASCII and accented Latin letters (Latin-1 and
    Latin Extended-A), which the report's fonts hold."""
    return all(" " <= ch <= "~" or "¡" <= ch <= "ſ" for ch in text)


def authors(values: dict[str, str]) -> list[tuple[str, str]]:
    """(key, name) for AUTHOR_1, AUTHOR_2, ... that are not empty, in order."""
    found = []
    for key, value in values.items():
        match = _AUTHOR.match(key)
        if match and value:
            found.append((int(match.group(1)), key, value))
    return [(key, value) for _, key, value in sorted(found)]


def deck_json(values: dict[str, str]) -> str:
    data = {"authors": [name for _, name in authors(values)], "course": values.get("COURSE", "")}
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def report_tex(values: dict[str, str]) -> str:
    """The file main.tex reads. Raises AuthorsError naming the keys (not the
    values) that pdflatex cannot set and that have no romanized form."""
    def roman(key: str) -> str:
        return values.get(key + "_ROMAN") or values.get(key, "")

    keys = [key for key, _ in authors(values)]
    bad = [key for key in keys + ["COURSE"] if not pdflatex_can_set(roman(key))]
    if bad:
        raise AuthorsError(
            "names for the report must be romanized: the report is set with pdflatex, "
            "which cannot print "
            + ", ".join(bad)
            + ". Add "
            + ", ".join(f"{key}_ROMAN=..." for key in bad)
            + f" to {ENV} (Latin letters; the deck keeps the original)."
        )
    lines = [
        "% Written by tools/authors.py from authors.env. Not committed.",
        r"\renewcommand{\reportauthors}{" + ", ".join(tex_escape(roman(key)) for key in keys) + "}",
    ]
    if roman("COURSE"):
        lines.append(r"\renewcommand{\reportcourse}{" + tex_escape(roman("COURSE")) + "}")
    return "\n".join(lines) + "\n"


def write(root: Path) -> None:
    """authors.env -> both local files. If the report's file cannot be
    written, the deck's still is, and no stale file is left for the report."""
    env = root / ENV
    if not env.is_file():
        raise AuthorsError(f"{ENV} not found at the top of the repository: copy {ENV}.example and fill it in")
    values = parse_env(env.read_text(encoding="utf-8"))
    if not authors(values):
        raise AuthorsError(f"{ENV} names no author: set AUTHOR_1")
    deck, report = root / DECK_FILE, root / REPORT_FILE
    deck.write_text(deck_json(values), encoding="utf-8")
    print(f"wrote {DECK_FILE}")
    try:
        tex = report_tex(values)
    except AuthorsError:
        report.unlink(missing_ok=True)
        raise
    report.write_text(tex, encoding="utf-8")
    print(f"wrote {REPORT_FILE}")


def clear(root: Path) -> None:
    for name in (DECK_FILE, REPORT_FILE):
        path = root / name
        if path.exists():
            path.unlink()
            print(f"removed {name}")
        else:
            print(f"not there: {name}")


def status(root: Path) -> bool:
    """Print which builds are named; True if any is."""
    print(f"{ENV}: {'present' if (root / ENV).is_file() else 'absent'}")
    deck, report = (root / DECK_FILE).exists(), (root / REPORT_FILE).exists()
    print(f"slides: {'named (out/progress-1.named.pdf)' if deck else 'public, placeholders (out/progress-1.pdf)'}")
    print(f"report: {'named (main-named.pdf)' if report else 'public, placeholders (main.pdf)'}")
    return deck or report


def main(argv: list[str] | None = None, root: Path = REPO) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--clear", action="store_true", help="remove the local files; builds are public again")
    group.add_argument("--status", action="store_true", help="say whether named output is active, without the names")
    args = parser.parse_args(argv)
    try:
        if args.clear:
            clear(root)
        elif args.status:
            status(root)
        else:
            write(root)
    except AuthorsError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
