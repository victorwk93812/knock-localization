"""From sessions to results: features -> methods -> splits -> metrics.

`run` evaluates every method on every split and returns an `Evaluation`;
`write_outputs` writes the results JSON, the Markdown tables, the predictions
and the figures. Tuning happens inside each method's `fit`, which only ever
gets the training rows of the fold.

Splits:

    random             folds by knock over the main set
    leave-points-out   folds of whole knock points over the main set
    leave-person-out   one fold per person of the main set
    robust:<set>       trained on the whole main set, tested on another set
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

import features as feat
import methods as meth
import metrics
import splits
from knockset import KnockSet

#: Upper limit of threads for the numerical libraries (project rule: at most
#: 4 per job).
MAX_THREADS = 4

SYNTHETIC_NOTICE = "SYNTHETIC DATA: at least one session was generated, simulated or replayed, not recorded from the board. It proves the code, not the method."


@dataclass(frozen=True)
class EvalConfig:
    features: feat.FeatureConfig = feat.FeatureConfig()
    #: Seed of the folds and of the models.
    seed: int = 0
    #: Folds of the random and the leave-points-out split.
    folds: int = 5
    #: `set` of the sessions that the first three splits use and that the
    #: robustness splits train on.
    main_set: str = "main"
    #: Arrival times used by 2c and 2d: "onset" or "xcorr".
    time_source: str = "onset"
    #: Names of the methods to run (any of `methods.method_names()`); None =
    #: the default rows.
    methods: tuple[str, ...] | None = None
    #: Without names: only the methods that use the accelerometers alone
    #: (`methods.imu_only_methods`), beside the reference line.
    imu_only: bool = False


@dataclass
class Evaluation:
    results: dict
    #: {split: {method: (N, 2) estimates for all N knocks of the dataset;
    #: NaN where the knock was not tested in this split or has no estimate}}
    predictions: dict[str, dict[str, np.ndarray]]
    #: {split: (N,) True for the knocks tested in this split}
    tested: dict[str, np.ndarray]
    xy_cm: np.ndarray
    features: feat.Features = field(repr=False, default=None)


MethodFactory = Callable[[], list[meth.Method]]


def _plan(knocks: KnockSet, cfg: EvalConfig) -> tuple[dict, dict, list[str]]:
    """The folds of every split: ({split: [(fold name, train, test)]},
    {split: why it is skipped}, notes)."""
    notes = []
    main = np.flatnonzero(knocks.set == cfg.main_set)
    if len(main) == 0:
        main = np.arange(len(knocks))
        notes.append(
            f"no session has set '{cfg.main_set}': random, leave-points-out and leave-person-out "
            "use ALL knocks, and there are no robustness splits"
        )
    plan: dict[str, list] = {}
    skipped: dict[str, str] = {}

    def add(name: str, folds: list, reason: str) -> None:
        folds = [f for f in folds if len(f[1]) and len(f[2])]
        if folds:
            plan[name] = folds
        else:
            skipped[name] = reason

    random = splits.random_folds(main, cfg.folds, cfg.seed)
    add("random", [(f"fold {k}", tr, te) for k, (tr, te) in enumerate(random)], f"fewer than {cfg.folds} knocks")
    points = splits.point_folds(main, knocks.point, cfg.folds, cfg.seed)
    add(
        "leave-points-out",
        [(f"fold {k}", tr, te) for k, (tr, te) in enumerate(points)],
        f"fewer than {cfg.folds} knock points",
    )
    people = splits.person_folds(main, knocks.person)
    add("leave-person-out", [(f"person {name}", tr, te) for name, (tr, te) in people], "fewer than two people in the main set")
    others = splits.set_folds(knocks.set, cfg.main_set)
    if not others:
        skipped["robust"] = f"no set besides '{cfg.main_set}' (or no main set)"
    for name, (tr, te) in others:
        add(f"robust:{name}", [(f"main -> {name}", tr, te)], "empty set")
    return plan, skipped, notes


def run(knocks: KnockSet, cfg: EvalConfig = EvalConfig(), factory: MethodFactory | None = None) -> Evaluation:
    """Evaluate every method on every split. `factory` returns fresh,
    unfitted methods (default: `methods.default_methods`); it is called once
    per fold."""
    from threadpoolctl import threadpool_limits

    if factory is None:
        def factory() -> list[meth.Method]:
            if cfg.methods is not None:  # by name: the -imu rows can be asked for too
                return meth.all_methods(cfg.seed, cfg.time_source)
            return meth.default_methods(cfg.seed, cfg.time_source, cfg.imu_only)

    feature_cfg = cfg.features
    if cfg.time_source == "xcorr" and not feature_cfg.xcorr:
        feature_cfg = feat.FeatureConfig(**{**asdict(feature_cfg), "xcorr": True})
    with threadpool_limits(limits=MAX_THREADS):
        features = feat.extract(knocks, feature_cfg)
        table = meth.make_table(features, knocks.xy_cm, knocks.point)
        plan, skipped, notes = _plan(knocks, cfg)
        unmarked = [str(s.get("name")) for s in knocks.sessions if s.get("synthetic") is None]
        if unmarked:
            notes.append(f"session.json does not tell whether these were recorded from the board: {', '.join(unmarked)}")
        n = len(knocks)
        predictions: dict[str, dict[str, np.ndarray]] = {}
        tested: dict[str, np.ndarray] = {}
        split_results: dict[str, dict] = {}
        for split, folds in plan.items():
            tested[split] = np.zeros(n, dtype=bool)
            predictions[split] = {}
            per_method: dict[str, dict] = {}
            for fold_name, train_rows, test_rows in folds:
                tested[split][test_rows] = True
                train, test = table.take(train_rows), table.take(test_rows)
                for method in factory():
                    if cfg.methods is not None and method.name not in cfg.methods:
                        continue
                    entry = per_method.setdefault(method.name, {"folds": [], "failures": []})
                    store = predictions[split].setdefault(method.name, np.full((n, 2), np.nan))
                    try:
                        estimate = np.asarray(method.fit(train).predict(test), dtype=float)
                        if estimate.shape != (len(test), 2):
                            raise ValueError(f"predict returned shape {estimate.shape}")
                        store[test_rows] = estimate
                        entry["folds"].append({"fold": fold_name, "train_knocks": len(train), "test_knocks": len(test), **method.params()})
                    except Exception as err:  # noqa: BLE001 - one method must not stop the run
                        # Its knocks stay NaN (no estimate) and the failure is
                        # written to the results and the table.
                        entry["failures"].append({"fold": fold_name, "error": f"{type(err).__name__}: {err}"})
            rows = tested[split]
            for name, entry in per_method.items():
                estimate = predictions[split][name][rows]
                entry["metrics"] = metrics.summarize(estimate, knocks.xy_cm[rows])
                entry["per_point"] = metrics.per_point(estimate, knocks.xy_cm[rows])
            split_results[split] = {
                "folds": [{"fold": name, "train_knocks": len(tr), "test_knocks": len(te)} for name, tr, te in folds],
                "test_knocks": int(rows.sum()),
                "methods": per_method,
            }
    config = asdict(cfg)
    config["features"] = asdict(feature_cfg)
    results = {
        "synthetic": knocks.synthetic,
        "notice": SYNTHETIC_NOTICE if knocks.synthetic else "",
        "format_version": 1,
        "knocks": n,
        "sessions": [
            {key: s.get(key) for key in ("name", "set", "person", "tool", "force", "knocks", "not_accepted", "synthetic")}
            for s in knocks.sessions
        ],
        "config": config,
        "notes": notes,
        "feature_summary": feat.summary(features),
        "quantization_floor_cm": metrics.quantization_floor(),
        "splits": split_results,
        "skipped": skipped,
    }
    return Evaluation(results, predictions, tested, knocks.xy_cm.copy(), features)


# --------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------


def _jsonable(value):
    """NaN and infinity become null (strict JSON); numpy types become plain."""
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, np.ndarray):
        return _jsonable(value.tolist())
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        return float(value) if math.isfinite(value) else None
    return value


def _cell(value: float | None, spec: str) -> str:
    return "-" if value is None or not math.isfinite(value) else format(value, spec)


def markdown_tables(results: dict) -> str:
    """Method x split tables: error (median / mean / 90th percentile, cm),
    derived zone accuracy, share of knocks without an estimate."""
    split_names = list(results["splits"])
    method_names: list[str] = []
    for split in results["splits"].values():
        method_names += [m for m in split["methods"] if m not in method_names]
    lines = ["# Benchmark 2, offline results", ""]
    if results["synthetic"]:
        lines += [f"**{results['notice']}**", ""]
    sessions = ", ".join(f"{s['name']} ({s['knocks']})" for s in results["sessions"])
    lines += [f"{results['knocks']} knocks from {len(results['sessions'])} session{'' if len(results['sessions']) == 1 else 's'}: {sessions}.", ""]
    for note in results["notes"]:
        lines += [f"Note: {note}.", ""]
    if not split_names:
        lines += ["No split could be formed.", ""]

    def table(title: str, cell) -> None:
        lines.extend([f"## {title}", "", "| method | " + " | ".join(split_names) + " |", "|---|" + "---|" * len(split_names)])
        for name in method_names:
            cells = []
            for split in split_names:
                entry = results["splits"][split]["methods"].get(name)
                cells.append(cell(entry) if entry else "")
            lines.append(f"| {name} | " + " | ".join(cells) + " |")
        lines.append("")

    def error_cell(entry: dict) -> str:
        m = entry["metrics"]
        text = f"{_cell(m['median_cm'], '.2f')} / {_cell(m['mean_cm'], '.2f')} / {_cell(m['p90_cm'], '.2f')}"
        return text + (" (failed in part)" if entry["failures"] else "")

    if split_names:
        table("Error in cm: median / mean / 90th percentile", error_cell)
        table("Derived zone accuracy, % of the knocks with an estimate", lambda e: _cell(100 * (e["metrics"]["zone_accuracy"] or math.nan), ".1f"))
        table("Knocks without an estimate, %", lambda e: _cell(100 * e["metrics"]["no_estimate_share"], ".1f"))
    lines += [
        "Rows: `floor` = a perfect zone classifier (reads the label; a reference line), `b1` = Benchmark 1, "
        "then methods 2a-2d.",
        f"A perfect zone classifier has a mean error of {results['quantization_floor_cm']:.2f} cm for knocks spread evenly "
        "over the plate; the `floor` row is the same quantity for the knock points actually tested.",
        "Test knocks per split: " + ", ".join(f"{name} {results['splits'][name]['test_knocks']}" for name in split_names) + ".",
        "",
    ]
    if results["skipped"]:
        lines += ["Splits not formed: " + "; ".join(f"{k} ({v})" for k, v in results["skipped"].items()) + ".", ""]
    failures = [
        f"{split} / {name} / {f['fold']}: {f['error']}"
        for split, s in results["splits"].items()
        for name, entry in s["methods"].items()
        for f in entry["failures"]
    ]
    if failures:
        lines += ["## Failures", ""] + [f"- {text}" for text in failures] + [""]
    return "\n".join(lines)


def slug(name: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "-" for c in name)


def write_outputs(evaluation: Evaluation, out: Path | str, plots: bool = True) -> list[Path]:
    """Write results.json, results.md, predictions.npz and, with `plots`,
    three PNGs per split. Returns the files written."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    written = []
    path = out / "results.json"
    path.write_text(json.dumps(_jsonable(evaluation.results), indent=1, allow_nan=False) + "\n", encoding="utf-8")
    written.append(path)
    path = out / "results.md"
    path.write_text(markdown_tables(evaluation.results) + "\n", encoding="utf-8")
    written.append(path)
    arrays = {"xy_cm": evaluation.xy_cm}
    for split, by_method in evaluation.predictions.items():
        arrays[f"tested/{split}"] = evaluation.tested[split]
        for name, estimate in by_method.items():
            arrays[f"xy/{split}/{name}"] = estimate
    path = out / "predictions.npz"
    np.savez_compressed(path, **arrays)
    written.append(path)
    if plots:
        import figures

        written += figures.write_all(evaluation, out)
    return written
