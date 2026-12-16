"""Command line of the Benchmark 2 offline analysis.

    uv run python -m locate synth --out ../data/collect-synthetic
    uv run python -m locate evaluate ../data/collect/<session>... --out ../data/locate/<run>
    uv run python -m locate features ../data/collect/<session>... --out features.npz

Run from `host/`. Nothing here talks to the board.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence, TextIO

import numpy as np

import evaluation
import features as feat
import knockset
import methods as meth
import plate as geometry
import synthetic


def _gains(text: str | None) -> tuple[float, ...] | None:
    """Nine gains: comma-separated numbers, or a JSON file holding a list
    (or an object with a "gains" list)."""
    if not text:
        return None
    path = Path(text)
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
        values = data["gains"] if isinstance(data, dict) else data
    else:
        values = text.split(",")
    gains = tuple(float(v) for v in values)
    if len(gains) != geometry.SENSORS:
        raise SystemExit(f"--gains needs {geometry.SENSORS} numbers, got {len(gains)}")
    return gains


def _feature_config(args) -> feat.FeatureConfig:
    return feat.FeatureConfig(
        gains=_gains(args.gains),
        onset_k_sigma=args.onset_k_sigma,
        onset_min_counts=args.onset_min_counts,
        onset_guard=args.onset_guard,
        onset_band_hz=tuple(args.band) if args.band else None,
        xcorr=args.times == "xcorr",
    )


def _add_feature_options(p: argparse.ArgumentParser) -> None:
    d = feat.FeatureConfig()
    p.add_argument("sessions", nargs="+", type=Path, help="session directories, or a directory of them")
    p.add_argument("--gains", help="per-sensor gains c_0..c_8: nine comma-separated numbers or a JSON file (default: all 1)")
    p.add_argument("--band", nargs=2, type=float, metavar=("LOW_HZ", "HIGH_HZ"), help="band-pass before the onset search, e.g. 2000 8000 (default: raw samples)")
    p.add_argument("--times", choices=("onset", "xcorr"), default="onset", help="arrival times for 2c and 2d (default: onset)")
    p.add_argument("--onset-k-sigma", type=float, default=d.onset_k_sigma)
    p.add_argument("--onset-min-counts", type=float, default=d.onset_min_counts)
    p.add_argument("--onset-guard", type=int, default=d.onset_guard, help="pre-trigger samples where an onset may already lie")
    p.add_argument("--include-rejected", action="store_true", help="also use knocks whose 'accepted' is False")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="locate", description="Benchmark 2 offline: features, methods 2a-2d, splits, metrics.")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("evaluate", help="sessions -> results.json, results.md, predictions.npz, PNGs")
    _add_feature_options(p)
    p.add_argument("--out", type=Path, required=True, help="output directory")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--folds", type=int, default=5, help="folds of the random and leave-points-out splits")
    p.add_argument("--main-set", default="main", help="'set' of the sessions to train on (default: main)")
    p.add_argument("--methods", help="comma-separated method names (default: all)")
    p.add_argument("--no-plots", action="store_true")

    p = sub.add_parser("features", help="sessions -> one .npz with every feature, and a summary")
    _add_feature_options(p)
    p.add_argument("--out", type=Path, required=True, help="output .npz file")

    p = sub.add_parser("synth", help="write SYNTHETIC sessions in the dataset format")
    p.add_argument("--out", type=Path, required=True, help="directory that receives one sub-directory per session")
    p.add_argument("--preset", choices=("full", "small"), default="full")
    p.add_argument("--seed", type=int, default=0)
    return parser


def _load(args, out: TextIO) -> knockset.KnockSet:
    paths = knockset.find_sessions(args.sessions)
    knocks = knockset.load(paths, accepted_only=not args.include_rejected)
    dropped = sum(s["not_accepted"] for s in knocks.sessions)
    print(f"{len(knocks)} knocks from {len(paths)} sessions" + (f" ({dropped} not accepted)" if dropped else ""), file=out)
    if knocks.synthetic:
        print(evaluation.SYNTHETIC_NOTICE, file=out)
    return knocks


def main(argv: Sequence[str] | None = None, out: TextIO | None = None) -> int:
    out = out or sys.stdout
    args = build_parser().parse_args(argv)
    if args.command == "synth":
        paths = synthetic.write_preset(args.out, args.preset, args.seed)
        print(f"wrote {len(paths)} SYNTHETIC sessions to {args.out}:", file=out)
        for path in paths:
            print(f"  {path.name}", file=out)
        return 0
    try:
        knocks = _load(args, out)
    except knockset.FormatError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    if len(knocks) == 0:
        print("error: no knocks to work on", file=sys.stderr)
        return 2
    if args.command == "features":
        features = feat.extract(knocks, _feature_config(args))
        args.out.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            args.out,
            xy_cm=knocks.xy_cm, point=knocks.point, session=knocks.session, set=knocks.set, person=knocks.person,
            **{name: getattr(features, name) for name in features.__dataclass_fields__},
        )  # fmt: skip
        print(json.dumps(feat.summary(features), indent=1), file=out)
        print(f"wrote {args.out}", file=out)
        return 0
    cfg = evaluation.EvalConfig(
        features=_feature_config(args),
        seed=args.seed,
        folds=args.folds,
        main_set=args.main_set,
        time_source=args.times,
        methods=tuple(args.methods.split(",")) if args.methods else None,
    )
    if cfg.methods:
        known = [m.name for m in meth.default_methods()]
        unknown = [m for m in cfg.methods if m not in known]
        if unknown:
            print(f"error: unknown method(s) {', '.join(unknown)}; known: {', '.join(known)}", file=sys.stderr)
            return 2
    result = evaluation.run(knocks, cfg)
    written = evaluation.write_outputs(result, args.out, plots=not args.no_plots)
    print(evaluation.markdown_tables(result.results), file=out)
    print(f"wrote {len(written)} files to {args.out}", file=out)
    return 0
