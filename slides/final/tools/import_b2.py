#!/usr/bin/env python3
"""Bring the results of Benchmark 2 into the deck.

    python3 slides/final/tools/import_b2.py evaluate ../data/locate/<run>          # from `locate evaluate`
    python3 slides/final/tools/import_b2.py live-eval ../data/locate/live-eval/<dir> # from `locate live-eval`
    python3 slides/final/tools/import_b2.py --clear                                # back to the placeholders

(Paths as seen from host/; any path works.) Then run tools/build_numbers.py.

`evaluate` reads results.json of `python -m locate evaluate` and writes a
reduced copy to data/b2/evaluate.json: per split and method the error
(median, mean, 90th percentile), the zone accuracy, the share without an
estimate and the fitted wave speed of 2c; the feature summary; per session
only its set, person tag, tool, force and knock count. Session directory
names are left out (docs/app/benchmark2-guide.md, section 8: the outputs are
not committed as they are). For the method with the smallest median error on
the leave-points-out split it also keeps the error at every knock point: the
deck draws its error map (slide 21) from them. No figure is copied.

`live-eval` reads live_eval.json (or live_eval_replay.json) and writes
data/b2/live_eval.json: the method, the score, the counts, the times and per
knock only the position asked for, the estimate and the error. The deck draws
the arrow map and the histogram (slide 36) from them; no figure is copied.

Both refuse synthetic results: by the flag at the top, by the flag of every
session and of the model, by the person tag of the simulator, and by the
notice in the .md file beside the .json. The example figures of the guides
are not results. To try the layout, work in a copy of the repository outside
it, never by changing a flag here. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

DECK = Path(__file__).resolve().parents[1]
DATA = DECK / "data" / "b2"
TAG = "slides/final/tools/import_b2.py"
SPLIT = "leave-points-out"
#: Rows that are references, not candidates for the best method.
REFERENCES = ("floor", "b1")
METRICS = ("knocks", "estimated", "no_estimate", "no_estimate_share", "mean_cm", "median_cm", "p90_cm",
           "zone_accuracy", "zone_accuracy_all")
#: What is kept of every knock of a live evaluation (cm).
TRIAL_KEYS = ("x_cm", "y_cm", "est_x_cm", "est_y_cm", "error_cm")


class ImportError_(RuntimeError):
    pass


SIM_PERSONS = {"sim", "replay"}      # what host/collect records without a board


def _refuse_synthetic(data: dict, name: str) -> None:
    """The top-level flag is not the only witness: a file whose flag was
    edited, or a session recorded from the simulator, must not pass either."""
    if data.get("synthetic") is not False or "SYNTHETIC" in str(data.get("notice", "")).upper():
        raise ImportError_(f"{name} is marked synthetic (or not marked at all): not imported. "
                           "Synthetic sessions prove the code, not the method.")
    for session in data.get("sessions", []):
        if session.get("synthetic") is not False:
            raise ImportError_(f"{name}: a session in it is synthetic, or not marked: not imported")
        if str(session.get("person", "")).lower() in SIM_PERSONS:
            raise ImportError_(f"{name}: a session of person `{session['person']}` comes from the simulator or a replay: not imported")
    if "model" in data and data["model"].get("synthetic") is not False:
        raise ImportError_(f"{name}: the model was trained on synthetic sessions, or is not marked: not imported")


def _refuse_synthetic_text(folder: Path, name: str) -> None:
    """The .md that `locate` writes beside the .json carries the notice too."""
    path = folder / name
    if not path.exists():
        raise ImportError_(f"{name} is missing beside the .json: import the folder as `locate` wrote it")
    if "SYNTHETIC DATA" in path.read_text(encoding="utf-8").upper():
        raise ImportError_(f"{name} says SYNTHETIC DATA: not imported")


def best_method(methods: dict) -> str | None:
    """The method with the smallest median error in one split; `methods` is
    {name: metrics}. None if no method has an estimate."""
    medians = {name: m["median_cm"] for name, m in methods.items() if name not in REFERENCES and m.get("median_cm") is not None}
    return min(medians, key=medians.get) if medians else None


def error_map(methods: dict) -> dict:
    """What slide 21 draws: per knock point the median error of the method
    that is best on the unseen points (null: no estimate at that point)."""
    best = best_method({name: m["metrics"] for name, m in methods.items()})
    rows = methods[best]["per_point"] if best else []
    return {"method": best, "points": [{k: p[k] for k in ("x_cm", "y_cm", "knocks", "no_estimate", "median_cm")} for p in rows]}


def reduce_evaluate(data: dict) -> dict:
    _refuse_synthetic(data, "results.json")
    if data.get("format_version") != 1 or "splits" not in data:
        raise ImportError_("results.json is not an output of `locate evaluate` (format 1)")
    if SPLIT not in data["splits"]:
        raise ImportError_(f"results.json has no {SPLIT} split ({data.get('skipped', {}).get(SPLIT, 'not formed')}): the slides are about it")
    splits = {}
    for split, entry in data["splits"].items():
        methods = {}
        for name, m in entry["methods"].items():
            row = {key: m["metrics"].get(key) for key in METRICS}
            row["failed_folds"] = len(m.get("failures", []))
            speeds = [f["v_eff_m_s"] for f in m.get("folds", []) if f.get("v_eff_m_s") is not None]
            if speeds:
                row["v_eff_m_s"] = speeds
            methods[name] = row
        splits[split] = {"test_knocks": entry["test_knocks"], "methods": methods}
    cfg = data.get("config", {})
    return {
        "imported_by": TAG,
        "what": "locate evaluate, reduced: no session names, no predictions; errors per knock point only for the best method on unseen points",
        "synthetic": False,
        "format_version": 1,
        "knocks": data["knocks"],
        "sessions": [{k: s.get(k) for k in ("set", "person", "tool", "force", "knocks")} for s in data["sessions"]],
        "config": {k: cfg.get(k) for k in ("methods", "folds", "seed", "time_source", "imu_only", "main_set") if k in cfg}
        | {"features": cfg.get("features")},
        "notes": data.get("notes", []),
        "feature_summary": data.get("feature_summary"),
        "quantization_floor_cm": data.get("quantization_floor_cm"),
        "splits": splits,
        "error_map": error_map(data["splits"][SPLIT]["methods"]),
        "skipped": data.get("skipped", {}),
    }


def reduce_live_eval(data: dict) -> dict:
    _refuse_synthetic(data, "live_eval.json")
    if data.get("kind") != "knock-locate-live-eval":
        raise ImportError_("not a result of `locate live-eval`")
    model = data["model"]
    if data.get("session") in model.get("sessions", []):
        raise ImportError_("live_eval.json: the model was trained on the very knocks it is scored on: not a result, not imported")
    return {
        "imported_by": TAG,
        "what": "locate live-eval, reduced: per knock only the position, the estimate and the error; no session or file names",
        "synthetic": False,
        "method": model["method"],
        "imu_only": model.get("imu_only"),
        "knocks_fitted": model.get("knocks_fitted"),
        "cross_validated_median_cm": model.get("cross_validated_median_cm"),
        "score": data["score"],
        "counts": data.get("counts", {}),
        "no_estimate_reasons": data.get("no_estimate_reasons", {}),
        "timing": data.get("timing", {}),
        "trials": [{k: t[k] if t[k] is None else round(t[k], 3) for k in TRIAL_KEYS} for t in data.get("trials", [])],
    }


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, allow_nan=False) + "\n", encoding="utf-8")


def import_evaluate(folder: Path) -> list[Path]:
    _refuse_synthetic_text(folder, "results.md")
    data = json.loads((folder / "results.json").read_text(encoding="utf-8"))
    reduced = reduce_evaluate(data)
    written = [DATA / "evaluate.json"]
    write_json(written[0], reduced)
    return written


def import_live_eval(folder: Path) -> list[Path]:
    for stem in ("live_eval", "live_eval_replay"):
        if (folder / f"{stem}.json").exists():
            break
    else:
        raise ImportError_(f"no live_eval.json or live_eval_replay.json in {folder.name}")
    _refuse_synthetic_text(folder, f"{stem}.md")
    data = json.loads((folder / f"{stem}.json").read_text(encoding="utf-8"))
    written = [DATA / "live_eval.json"]
    write_json(written[0], reduce_live_eval(data))
    return written


def clear() -> None:
    shutil.rmtree(DATA, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("what", nargs="?", choices=["evaluate", "live-eval"])
    parser.add_argument("folder", nargs="?", type=Path)
    parser.add_argument("--clear", action="store_true", help="remove data/b2/: the slides show the placeholders again")
    args = parser.parse_args(argv)
    if args.clear:
        clear()
        print("removed data/b2/; run tools/build_numbers.py")
        return 0
    if not args.what or not args.folder:
        parser.error("give evaluate or live-eval and a folder, or --clear")
    try:
        written = import_evaluate(args.folder) if args.what == "evaluate" else import_live_eval(args.folder)
    except (ImportError_, OSError, KeyError, json.JSONDecodeError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    for path in written:
        print(f"wrote {path.relative_to(DECK.parents[1])}")
    print("now: python3 slides/final/tools/build_numbers.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
