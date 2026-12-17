"""Command line of Benchmark 2: the offline analysis and the live part.

    uv run python -m locate synth --out ../data/collect-synthetic
    uv run python -m locate evaluate ../data/collect/<session>... --out ../data/locate/<run>
    uv run python -m locate features ../data/collect/<session>... --out features.npz
    uv run python -m locate train ../data/collect/<session>... --method 2d-knn-imu --out ../data/locate/model.npz
    uv run python -m locate live --port /dev/ttyACM0 --model ../data/locate/model.npz
    uv run python -m locate live-eval --port /dev/ttyACM0 --model ../data/locate/model.npz --person A
    uv run python -m locate to-log <session> --out <dir>

Run from `host/`. Only `live` and `live-eval` with `--port` talk to the
board (they read its serial port; they send nothing).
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
import trained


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
    p.add_argument("--methods", help="comma-separated method names, the -imu rows included (default: the nine rows of the ladder)")
    p.add_argument("--imu-only", action="store_true", help="only the methods that use the accelerometer amplitudes alone: b1, 2a, 2b, 2b+gains, 2d-knn-imu, 2d-gp-imu, 2d-mlp-imu")
    p.add_argument("--no-plots", action="store_true")

    p = sub.add_parser("train", help="sessions -> one fitted method in a model file, with its cross-validated error")
    _add_feature_options(p)
    p.add_argument("--method", required=True, help="one of: " + ", ".join(n for n in meth.method_names() if n != "floor"))
    p.add_argument("--out", type=Path, required=True, help="model file (.npz; a readable .json is written beside it)")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--folds", type=int, default=5, help="folds of the cross-validation")
    p.add_argument("--main-set", default="main", help="'set' of the sessions that are cross-validated and fitted on (default: main)")
    p.add_argument("--fit-on", choices=trained.FIT_ON, default="main", help="main: fit on the main set (default); all: on every knock given")

    p = sub.add_parser("live", help="the position of each knock, live, from the knock_collect stream and a model")
    import live_app

    live_app.add_options(p)

    p = sub.add_parser("live-eval", help="a guided run at known points (or a replay of one): error in cm")
    import live_eval

    live_eval.add_options(p)

    p = sub.add_parser("to-log", help="a session as the lines the firmware would send: raw.log and labels.jsonl to replay")
    p.add_argument("session", type=Path, help="one session directory")
    p.add_argument("--out", type=Path, required=True, help="directory for raw.log and labels.jsonl (must not hold them yet)")
    p.add_argument("--limit", type=int, metavar="N", help="only the first N knocks")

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


def _train(args, knocks: knockset.KnockSet, out: TextIO) -> int:
    try:
        model = trained.train(
            knocks, args.method, _feature_config(args), seed=args.seed, folds=args.folds,
            main_set=args.main_set, time_source=args.times, fit_on=args.fit_on,
        )  # fmt: skip
    except trained.ModelError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    written = trained.save(model, args.out)
    info = model.info
    print(f"method {info['method']} (inputs: {', '.join(info['inputs'])}), fitted on {info['knocks']['fitted']} knocks ({info['fitted_on']})", file=out)
    print(f"chosen by the fit: {json.dumps(info['params'])}", file=out)
    if info["knocks"]["without_estimate_when_fitted"]:
        print(f"  {info['knocks']['without_estimate_when_fitted']} of those knocks get no estimate from the fitted method", file=out)
    print("cross-validated error in cm (median / mean / 90th percentile), share without estimate:", file=out)
    for split, entry in info["cross_validation"]["splits"].items():
        m = entry["metrics"]
        cells = " / ".join(evaluation._cell(m[key], ".2f") for key in ("median_cm", "mean_cm", "p90_cm"))
        failed = "  (failed in part)" if entry["failures"] else ""
        print(f"  {split:<22} {cells}   {100 * (m['no_estimate_share'] or 0):.1f} %   ({entry['test_knocks']} knocks){failed}", file=out)
    for split, why in info["cross_validation"]["skipped"].items():
        print(f"  {split:<22} not formed: {why}", file=out)
    print("wrote " + ", ".join(str(p) for p in written), file=out)
    return 0


def main(argv: Sequence[str] | None = None, out: TextIO | None = None, stdin: TextIO | None = None) -> int:
    out = out or sys.stdout
    args = build_parser().parse_args(argv)
    if args.command in ("live", "live-eval", "to-log"):
        try:
            if args.command == "live":
                import live_app

                return live_app.run(args, out, stdin if stdin is not None else sys.stdin)
            if args.command == "live-eval":
                import live_eval

                return live_eval.run(args, out, stdin if stdin is not None else sys.stdin)
            import knock_stream

            made = knock_stream.write_log(args.session, args.out, args.limit)
            kind = "SYNTHETIC " if made["synthetic"] else ""
            print(f"{made['knocks']} {kind}knocks of {made['session']} ({made['labelled']} labelled) -> {made['log']}, {made['labels']}", file=out)
            return 0
        except (ValueError, OSError) as err:  # ModelError and FormatError are ValueErrors
            print(f"error: {err}", file=sys.stderr)
            return 2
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
    if args.command == "train":
        return _train(args, knocks, out)
    cfg = evaluation.EvalConfig(
        features=_feature_config(args),
        seed=args.seed,
        folds=args.folds,
        main_set=args.main_set,
        time_source=args.times,
        methods=tuple(args.methods.split(",")) if args.methods else None,
        imu_only=args.imu_only,
    )
    if cfg.methods:
        known = meth.method_names()
        unknown = [m for m in cfg.methods if m not in known]
        if unknown:
            print(f"error: unknown method(s) {', '.join(unknown)}; known: {', '.join(known)}", file=sys.stderr)
            return 2
    result = evaluation.run(knocks, cfg)
    written = evaluation.write_outputs(result, args.out, plots=not args.no_plots)
    print(evaluation.markdown_tables(result.results), file=out)
    print(f"wrote {len(written)} files to {args.out}", file=out)
    return 0
