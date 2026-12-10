#!/usr/bin/env python3
"""Build every figure in this directory to PDF and SVG.

    python3 figures/build.py              # all figures
    python3 figures/build.py plate-layout # only the named ones
    python3 figures/build.py --clean      # remove build/ and out/ first

A figure is a file <name>.tex that loads knockfig.sty. A line

    %! steps = 4

near its top makes it a stepped figure: it is compiled once per step with
\\figstep set to 1, 2, ... and once without, which is the complete figure.

Output, in out/:
    <name>.pdf, <name>.svg                    the complete figure (report)
    <name>-step<k>.pdf, <name>-step<k>.svg    one per step (slides)

Needs lualatex and pdftocairo. Standard library only.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUILD = HERE / "build"
OUT = HERE / "out"
JOBS = 4  # at most four compilers at once

# A fixed date keeps the PDFs byte-identical between builds of the same source.
ENV = {**os.environ, "SOURCE_DATE_EPOCH": "1765238400", "FORCE_SOURCE_DATE": "1"}


def steps_of(tex: Path) -> int:
    """Number of steps a figure declares, 0 for a figure without steps."""
    head = tex.read_text(encoding="utf-8")[:2000]
    match = re.search(r"^%!\s*steps\s*=\s*(\d+)", head, re.M)
    return int(match.group(1)) if match else 0


def compile_one(tex: Path, step: int | None) -> tuple[str, str | None]:
    """Compile one figure (one step of it); returns (job name, error or None)."""
    job = tex.stem if step is None else f"{tex.stem}-step{step}"
    prefix = "" if step is None else f"\\def\\figstep{{{step}}}"
    cmd = [
        "lualatex", "-interaction=nonstopmode", "-halt-on-error",
        f"-output-directory={BUILD}", f"-jobname={job}",
        f"{prefix}\\input{{{tex.name}}}",
    ]
    run = subprocess.run(cmd, cwd=HERE, env=ENV, capture_output=True, text=True)
    if run.returncode != 0:
        tail = "\n".join(run.stdout.splitlines()[-25:])
        return job, f"lualatex failed for {job}:\n{tail}"
    pdf = BUILD / f"{job}.pdf"
    shutil.copyfile(pdf, OUT / pdf.name)
    svg = OUT / f"{job}.svg"
    run = subprocess.run(["pdftocairo", "-svg", str(pdf), str(svg)], capture_output=True, text=True)
    if run.returncode != 0:
        return job, f"pdftocairo failed for {job}: {run.stderr.strip()}"
    return job, None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("names", nargs="*", help="figure names without .tex (default: all)")
    parser.add_argument("--clean", action="store_true", help="remove build/ and out/ first")
    args = parser.parse_args()

    for tool in ("lualatex", "pdftocairo"):
        if shutil.which(tool) is None:
            print(f"error: {tool} not found", file=sys.stderr)
            return 1
    if args.clean:
        shutil.rmtree(BUILD, ignore_errors=True)
        shutil.rmtree(OUT, ignore_errors=True)
    BUILD.mkdir(exist_ok=True)
    OUT.mkdir(exist_ok=True)

    sources = sorted(p for p in HERE.glob("*.tex") if p.name != "numbers.tex")
    if args.names:
        wanted = set(args.names)
        missing = wanted - {p.stem for p in sources}
        if missing:
            print(f"error: no such figure: {', '.join(sorted(missing))}", file=sys.stderr)
            return 1
        sources = [p for p in sources if p.stem in wanted]

    jobs: list[tuple[Path, int | None]] = []
    for tex in sources:
        jobs.append((tex, None))
        jobs.extend((tex, k) for k in range(1, steps_of(tex) + 1))

    failed = 0
    with ThreadPoolExecutor(max_workers=JOBS) as pool:
        for job, error in pool.map(lambda j: compile_one(*j), jobs):
            if error:
                failed += 1
                print(error, file=sys.stderr)
            else:
                print(f"ok  {job}")
    print(f"{len(jobs) - failed} of {len(jobs)} built into {OUT.relative_to(HERE.parent)}/")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
