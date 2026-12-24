"""A method fitted on recorded sessions, kept in a file (`locate train`) and
read back for the live display (`locate live`, `locate live-eval`).

**What the file holds.** One `.npz` without any pickled object:

    meta        a JSON text: method name and what `fit` chose, the feature
                options, the window sizes and rates of the sessions, the
                sessions (base names, set, person tag, counts), the
                cross-validated error, the seed
    feat/<f>    the features of the knocks the method was fitted on (every
                field of `features.Features`)
    xy_cm, point   their labels and knock points
    check_xy    what the fitted method answered for those same knocks

**The fitted state itself is not stored.** `load` fits the method again on
the stored features, with the stored seed, and then compares its answers for
those knocks with `check_xy`. If they differ by more than
`CHECK_TOLERANCE_CM`, loading fails and says so. Reasons for this design:

- it is the same for every method: the two numbers of 2b, the neighbours of
  the k-NN and the weights of the MLP need no format of their own;
- no pickle or joblib file: such a file runs code when it is opened and
  breaks when scikit-learn changes; plain arrays do neither;
- the check catches the one weakness: a library version or machine on which
  the fit comes out differently.

The price is the fitting time at every start (printed by `load`): well under
a second for most methods, a few seconds for the Gaussian process and the
MLP on some hundreds of knocks.

A copy of `meta` is written beside the model as `<name>.json`, to be read by
people. The `.npz` alone is enough to load the model.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

import evaluation
import features as feat
import knockset
import methods as meth

MODEL_KIND = "knock-locate-model"
MODEL_VERSION = 1
#: Largest difference, in cm, between the answers stored at training time and
#: those of the method fitted again by `load`.
CHECK_TOLERANCE_CM = 0.05

FIT_ON = ("main", "all")
_WINDOW_KEYS = ("imu_pre", "imu_post", "piezo_pre", "piezo_post", "imu_hz", "piezo_hz")
_SESSION_KEYS = ("name", "set", "person", "tool", "force", "knocks", "not_accepted", "synthetic")


class ModelError(ValueError):
    """A model cannot be trained, written or read."""


@dataclass
class Trained:
    """A fitted method and its description (`info` = the `meta` of the file)."""

    method: meth.Method
    info: dict
    features: feat.FeatureConfig
    #: Training table and answers, kept for `save`.
    table: meth.Table = field(repr=False, default=None)
    check_xy: np.ndarray = field(repr=False, default=None)

    @property
    def name(self) -> str:
        return self.info["method"]

    @property
    def synthetic(self) -> bool | None:
        """As `KnockSet.synthetic`, from the marks of the sessions. The mark
        of the whole file alone is not enough: before 23 December 2026 it
        was False for unmarked sessions and for a mix as well."""
        marks = [s.get("synthetic") for s in self.info["sessions"]]
        return knockset.combine_marks([self.info.get("synthetic"), *marks])

    @property
    def windows(self) -> dict:
        return self.info["windows"]

    def cv_median_cm(self) -> tuple[str, float] | None:
        """(split, median error) of the hardest split that was formed among
        leave-points-out and random; None if neither was."""
        splits = self.info.get("cross_validation", {}).get("splits", {})
        for split in ("leave-points-out", "random"):
            median = splits.get(split, {}).get("metrics", {}).get("median_cm")
            if median is not None:
                return split, float(median)
        return None

    def describe(self, tag: bool = True) -> str:
        """One line for the display and the result files; `tag` adds a
        mark when the training data were synthetic, or are not marked."""
        k = self.info["knocks"]
        used = sum(1 for s in self.info["sessions"] if s.get("fitted_on"))
        text = f"{self.name}, fitted on {k['fitted']} knocks of {used} session(s)"
        cv = self.cv_median_cm()
        if cv is not None:
            text += f", {cv[0]} median {cv[1]:.2f} cm"
        if self.synthetic and tag:
            text += "  [SYNTHETIC training data]"
        elif self.synthetic is None and tag:
            text += "  [does not tell whether its training data were recorded: train it again]"
        return text


def _config_from(data: dict) -> feat.FeatureConfig:
    """`FeatureConfig` from its JSON form (lists become tuples again)."""
    values = {}
    for f in feat.FeatureConfig.__dataclass_fields__:
        if f not in data:
            raise ModelError(f"the model's feature options lack '{f}'")
        value = data[f]
        values[f] = tuple(value) if isinstance(value, list) else value
    return feat.FeatureConfig(**values)


def _cv_summary(results: dict, name: str) -> dict:
    splits = {}
    for split, entry in results["splits"].items():
        m = entry["methods"].get(name)
        if m is None:
            continue
        splits[split] = {
            "test_knocks": entry["test_knocks"],
            "folds": len(entry["folds"]),
            "metrics": m["metrics"],
            "failures": m["failures"],
        }
    return {"splits": splits, "skipped": results["skipped"], "notes": results["notes"]}


def train(
    knocks: knockset.KnockSet,
    method: str,
    features: feat.FeatureConfig = feat.FeatureConfig(),
    *,
    seed: int = 0,
    folds: int = 5,
    main_set: str = "main",
    time_source: str = "onset",
    fit_on: str = "main",
) -> Trained:
    """Cross-validate `method` on `knocks` with the splits of the offline
    evaluation, then fit it once for use.

    `fit_on`: "main" fits on the knocks whose set is `main_set` (what the
    cross-validation trains on; all knocks if no session has that set),
    "all" on every knock given.
    """
    from threadpoolctl import threadpool_limits

    if fit_on not in FIT_ON:
        raise ModelError(f"fit_on must be one of {FIT_ON}")
    try:
        fresh = meth.make_method(method, seed, time_source)
    except ValueError as err:
        raise ModelError(str(err)) from None
    if "label" in fresh.inputs:
        raise ModelError(f"'{method}' reads the true position of the knock: it is a reference line and cannot be used on a new knock")
    if len(knocks) == 0:
        raise ModelError("no knocks to train on")
    cfg = evaluation.EvalConfig(features=features, seed=seed, folds=folds, main_set=main_set, time_source=time_source, methods=(method,))
    result = evaluation.run(knocks, cfg)
    feature_cfg = _config_from(result.results["config"]["features"])  # with xcorr switched on if the times need it
    rows = np.flatnonzero(knocks.set == main_set) if fit_on == "main" else np.arange(len(knocks))
    fitted_on = f"set '{main_set}'"
    if len(rows) == 0 or fit_on == "all":
        rows = np.arange(len(knocks))
        fitted_on = "all knocks given"
    table = meth.make_table(result.features, knocks.xy_cm, knocks.point).take(rows)
    with threadpool_limits(limits=evaluation.MAX_THREADS):
        try:
            fresh.fit(table)
        except Exception as err:  # noqa: BLE001 - reported with the method's name
            raise ModelError(f"'{method}' could not be fitted: {type(err).__name__}: {err}") from err
        check = np.asarray(fresh.predict(table), dtype=float)
    used = set(knocks.session[rows].tolist())
    sessions = []
    for index, s in enumerate(knocks.sessions):
        entry = {key: s.get(key) for key in _SESSION_KEYS}
        entry["name"] = Path(str(entry["name"])).name  # a base name, never a directory
        entry["fitted_on"] = index in used
        sessions.append(entry)
    import scipy
    import sklearn

    info = {
        "kind": MODEL_KIND,
        "model_version": MODEL_VERSION,
        "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "method": method,
        "inputs": list(fresh.inputs),
        "imu_only": fresh.imu_only,
        "params": fresh.params(),
        "features": asdict(feature_cfg),
        "time_source": time_source,
        "seed": seed,
        "folds": folds,
        "main_set": main_set,
        "fit_on": fit_on,
        "fitted_on": fitted_on,
        "dataset_format": knockset.FORMAT_VERSION,
        "windows": {key: getattr(knocks, key) for key in _WINDOW_KEYS},
        "synthetic": knocks.synthetic,
        "notice": evaluation.SYNTHETIC_NOTICE if knocks.synthetic else "",
        "sessions": sessions,
        "knocks": {"given": len(knocks), "fitted": len(table), "without_estimate_when_fitted": int(np.isnan(check).any(axis=1).sum())},
        "feature_summary": feat.summary(table.features),
        "cross_validation": _cv_summary(result.results, method),
        "check": {"knocks": len(table), "tolerance_cm": CHECK_TOLERANCE_CM},
        "libraries": {"numpy": np.__version__, "scipy": scipy.__version__, "scikit-learn": sklearn.__version__},
    }
    info = evaluation._jsonable(info)
    return Trained(fresh, info, feature_cfg, table, check)


def model_path(path: Path | str) -> Path:
    """The file name with `.npz` at its end."""
    path = Path(path)
    return path if path.suffix == ".npz" else path.with_name(path.name + ".npz")


def save(trained: Trained, path: Path | str) -> list[Path]:
    """Write `<path>.npz` and the readable copy of its description,
    `<path>.json`. Returns both paths."""
    path = model_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = json.dumps(trained.info, indent=1, allow_nan=False)
    arrays = {f"feat/{name}": getattr(trained.table.features, name) for name in feat.Features.__dataclass_fields__}
    np.savez_compressed(
        path, meta=np.array(meta), xy_cm=trained.table.xy_cm, point=trained.table.point, check_xy=trained.check_xy, **arrays
    )
    described = path.with_suffix(".json")
    described.write_text(meta + "\n", encoding="utf-8")
    return [path, described]


def load(path: Path | str) -> Trained:
    """Read a model file: fit the method again on the stored features and
    check that it answers as it did when it was trained (see the module
    text). `info["load"]` then holds the fitting time and the largest
    difference found."""
    from threadpoolctl import threadpool_limits

    path = Path(path)
    where = path.name
    try:
        with np.load(path, allow_pickle=False) as npz:
            if "meta" not in npz.files:
                raise ModelError(f"{where}: not a model file (no description in it)")
            info = json.loads(str(npz["meta"][()]))
            arrays = {name: np.asarray(npz[name]) for name in npz.files if name != "meta"}
    except (OSError, ValueError) as err:
        if isinstance(err, ModelError):
            raise
        raise ModelError(f"{where}: cannot be read as a model file ({type(err).__name__}: {err})") from None
    if not isinstance(info, dict) or info.get("kind") != MODEL_KIND:
        raise ModelError(f"{where}: not a model file of `locate train`")
    if info.get("model_version") != MODEL_VERSION:
        raise ModelError(f"{where}: model version {info.get('model_version')!r}, this program reads version {MODEL_VERSION}")
    try:
        features = feat.Features(**{name: arrays[f"feat/{name}"] for name in feat.Features.__dataclass_fields__})
        table = meth.make_table(features, arrays["xy_cm"], arrays["point"])
        stored = np.asarray(arrays["check_xy"], dtype=float)
        method = meth.make_method(info["method"], int(info["seed"]), info["time_source"])
        feature_cfg = _config_from(info["features"])
    except (KeyError, TypeError, ValueError) as err:
        if isinstance(err, ModelError):
            raise
        raise ModelError(f"{where}: incomplete model file ({type(err).__name__}: {err})") from None
    started = time.perf_counter()
    with threadpool_limits(limits=evaluation.MAX_THREADS):
        try:
            method.fit(table)
            again = np.asarray(method.predict(table), dtype=float)
        except Exception as err:  # noqa: BLE001
            raise ModelError(f"{where}: '{info['method']}' could not be fitted again: {type(err).__name__}: {err}") from err
    seconds = time.perf_counter() - started
    if again.shape != stored.shape or not np.array_equal(np.isnan(again), np.isnan(stored)):
        raise ModelError(f"{where}: fitted again, the method has estimates for other knocks than when it was trained; train it again")
    drift = float(np.nanmax(np.abs(again - stored))) if np.isfinite(stored).any() else 0.0
    tolerance = float(info.get("check", {}).get("tolerance_cm", CHECK_TOLERANCE_CM))
    if drift > tolerance:
        raise ModelError(
            f"{where}: fitted again, the method's answers differ by up to {drift:.3f} cm from those stored "
            f"(allowed: {tolerance:g} cm). The libraries or the machine differ from the ones it was trained "
            "with; train it again here"
        )
    info = dict(info)
    info["file"] = path.name
    info["load"] = {"fit_seconds": seconds, "largest_difference_cm": drift}
    return Trained(method, info, feature_cfg, table, stored)
