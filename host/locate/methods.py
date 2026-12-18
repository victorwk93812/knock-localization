"""Localization methods behind one interface: `fit(train)`, `predict(knocks)`.

    Floor        a perfect zone classifier (uses the label): the quantization
                 floor of Benchmark 1
    Benchmark1   largest c_i * A_i -> centre of that cell (proposal 5.1)
    Centroid     2a: amplitude-weighted centroid, exponent p tuned
    AmplitudeModel  2b: A_i = S * rho^-1/2 * exp(-alpha * rho), alpha and rho0
                 fitted on the training knocks, per-knock least squares in log
                 space
    Tdoa         2c: piezo arrival times, t_j = t0 + |r - p_j| / v_eff, v_eff
                 calibrated on the training knocks
    Regression   2d: k-NN, Gaussian process or a small MLP on log-amplitude
                 ratios, piezo time differences and piezo amplitudes

`predict` returns (N, 2) positions in cm; a row is NaN when the method has no
estimate for that knock. Missing input is dropped where the method can do
without it and gives NaN otherwise; nothing is filled in. Everything a method
tunes, it tunes in `fit`, on the knocks it is given there.
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass

import numpy as np
from scipy.optimize import least_squares

import plate as geometry
from features import Features

# --------------------------------------------------------------------------
# Data handed to a method
# --------------------------------------------------------------------------


@dataclass
class Table:
    """Knocks as the methods see them: features, labels, and for each knock
    its point (for grouped tuning) and its row in the whole dataset."""

    features: Features
    xy_cm: np.ndarray  # (N, 2) label
    point: np.ndarray  # (N,) int
    index: np.ndarray  # (N,) int

    def __len__(self) -> int:
        return len(self.xy_cm)

    def take(self, index: np.ndarray) -> "Table":
        index = np.asarray(index)
        return Table(self.features.take(index), self.xy_cm[index], self.point[index], self.index[index])


def make_table(features: Features, xy_cm: np.ndarray, point: np.ndarray | None = None) -> Table:
    n = len(features)
    point = np.arange(n) if point is None else np.asarray(point)
    return Table(features, np.asarray(xy_cm, dtype=float), point, np.arange(n))


def errors_cm(predicted: np.ndarray, truth: np.ndarray) -> np.ndarray:
    """Euclidean error per knock; NaN where there is no estimate."""
    return np.linalg.norm(np.asarray(predicted, dtype=float) - np.asarray(truth, dtype=float), axis=1)


def _mean_error(predicted: np.ndarray, truth: np.ndarray) -> float:
    """Mean error for tuning; knocks without an estimate count as the plate
    diagonal, so that a setting cannot win by giving up on hard knocks."""
    e = errors_cm(predicted, truth)
    e = np.where(np.isfinite(e), e, float(np.linalg.norm(geometry.PLATE_CM)))
    return float(e.mean()) if len(e) else float("inf")


class Method:
    """Base class. `name` is the row label in tables and file names."""

    name = "method"
    #: What `predict` reads from a knock: "imu" (accelerometer amplitudes),
    #: "tdoa" (piezo arrival times), "piezo_amp" (piezo peaks), "label" (the
    #: true position: a reference line, not usable on a new knock).
    inputs: tuple[str, ...] = ("imu",)

    @property
    def imu_only(self) -> bool:
        """True if the method works from the accelerometers alone."""
        return tuple(self.inputs) == ("imu",)

    def fit(self, train: Table) -> "Method":
        return self

    def predict(self, knocks: Table) -> np.ndarray:
        raise NotImplementedError

    def params(self) -> dict:
        """What `fit` chose, for the results file."""
        return {}


# --------------------------------------------------------------------------
# Benchmark 1 and its floor
# --------------------------------------------------------------------------


class Floor(Method):
    """A perfect zone classifier: the centre of the cell the knock was in.
    It reads the label, so it is a reference line, not a method."""

    name = "floor"
    inputs = ("label",)

    def predict(self, knocks: Table) -> np.ndarray:
        return geometry.cell_centre(geometry.zone_of(knocks.xy_cm))


def zone_decision(amp: np.ndarray, ratio: float | None = None) -> np.ndarray:
    """Benchmark 1 per knock: the sensor with the largest c_i * A_i, or -1.

    As `knock_drivers::zone::classify`: missing sensors take no part, a value
    of zero or below is no signal, ties go to the lower number. With `ratio`
    the crosstalk guard applies: -1 ("uncertain") unless the largest is at
    least ratio x the second largest.
    """
    a = np.where(np.isfinite(amp) & (amp > 0), amp, 0.0)
    first = np.argmax(a, axis=1)
    largest = a[np.arange(len(a)), first]
    zone = np.where(largest > 0, first, -1)
    if ratio is not None:
        rest = a.copy()
        rest[np.arange(len(a)), first] = 0.0
        second = rest.max(axis=1)
        zone = np.where((second > 0) & ~(largest >= ratio * second), -1, zone)
    return zone


class Benchmark1(Method):
    """zone = argmax c_i * A_i, reported as the centre of that cell.
    `ratio` = None: no crosstalk guard, every knock gets a zone (the baseline
    of the tables). With a ratio, "uncertain" knocks have no estimate."""

    name = "b1"

    def __init__(self, ratio: float | None = None):
        self.ratio = ratio

    def predict(self, knocks: Table) -> np.ndarray:
        return geometry.cell_centre(zone_decision(knocks.features.amp, self.ratio))

    def params(self) -> dict:
        return {"ratio": self.ratio}


# --------------------------------------------------------------------------
# 2a: amplitude-weighted centroid
# --------------------------------------------------------------------------


def centroid(amp: np.ndarray, p: float) -> np.ndarray:
    """sum(w_i r_i) / sum(w_i), w_i = (c_i A_i)^p, over the sensors that have
    a value. NaN if none has. A missing sensor is left out, which pulls the
    estimate away from it: a bias, not an error message."""
    ok = np.isfinite(amp) & (amp > 0)
    scale = np.where(ok, amp, 0.0).max(axis=1, keepdims=True)
    scale[scale <= 0] = 1.0
    w = np.where(ok, (np.where(ok, amp, 1.0) / scale) ** p, 0.0)
    total = w.sum(axis=1, keepdims=True)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(total > 0, w @ geometry.SENSOR_POS_CM / total, np.nan)


class Centroid(Method):
    name = "2a"

    #: Exponents tried in `fit`.
    P_GRID = tuple(np.round(np.arange(0.5, 8.01, 0.25), 2))

    def __init__(self, p: float | None = None):
        self.fixed_p = p
        self.p_ = p if p is not None else 2.0

    def fit(self, train: Table) -> "Centroid":
        if self.fixed_p is None and len(train):
            scores = [_mean_error(centroid(train.features.amp, p), train.xy_cm) for p in self.P_GRID]
            self.p_ = float(self.P_GRID[int(np.argmin(scores))])
        return self

    def predict(self, knocks: Table) -> np.ndarray:
        return centroid(knocks.features.amp, self.p_)

    def params(self) -> dict:
        return {"p": self.p_}


# --------------------------------------------------------------------------
# Search over the plate, shared by 2b and 2c
# --------------------------------------------------------------------------

#: Spacing of the grid on which 2b and 2c look for their starting point, cm.
SEARCH_STEP_CM = 1.0


def _search_grid(step_cm: float = SEARCH_STEP_CM) -> np.ndarray:
    hx, hy = geometry.HALF_CM
    xs = np.arange(-hx, hx + 1e-9, step_cm)
    ys = np.arange(-hy, hy + 1e-9, step_cm)
    return np.array([(x, y) for y in ys for x in xs])


def _refine(residuals, start: np.ndarray) -> np.ndarray:
    """Least squares over (x, y) inside the plate, from `start`."""
    lo, hi = -geometry.HALF_CM, geometry.HALF_CM
    start = np.clip(start, lo + 1e-6, hi - 1e-6)
    try:
        return least_squares(residuals, start, bounds=(lo, hi), x_scale=1.0).x
    except ValueError:
        return np.full(2, np.nan)


def _centred(values: np.ndarray, valid: np.ndarray) -> np.ndarray:
    """Subtract, per row, the mean over the valid entries; 0 elsewhere."""
    v = np.where(valid, values, 0.0)
    count = np.maximum(valid.sum(axis=-1, keepdims=True), 1)
    return np.where(valid, v - v.sum(axis=-1, keepdims=True) / count, 0.0)


# --------------------------------------------------------------------------
# 2b: physical amplitude model
# --------------------------------------------------------------------------


class AmplitudeModel(Method):
    """A_i = S * rho_i^-1/2 * exp(-alpha * rho_i), rho_i = sqrt(d_i^2 + rho0^2).

    `fit` finds alpha and rho0 (one pair for the plate) from the training
    knocks, whose positions are known; the strength S of each knock drops out
    because only differences of log A between sensors are fitted. With
    `fit_offsets`, a constant log-gain per sensor is fitted as well (what the
    gain calibration T7 would give, learnt from the training knocks instead).

    `predict` solves each knock for (x, y) by least squares on the same
    log-differences, starting from the best point of a 1 cm grid.

    Sensors without a value, with A_i <= 0 or saturated are left out; a knock
    with fewer than `min_sensors` left has no estimate.

    Expected to be biased on the real plate: below 200 Hz the plate rings in
    a few modes and is not an outgoing wave (proposal 6.1).
    """

    name = "2b"
    #: Where the fit of alpha (1/cm) and rho0 (cm) starts.
    START = (0.05, 1.5)

    def __init__(self, fit_offsets: bool = False, min_sensors: int = 4, name: str | None = None):
        self.fit_offsets = fit_offsets
        self.min_sensors = min_sensors
        self.alpha_, self.rho0_ = self.START  # replaced by fit
        self.offsets_ = np.zeros(geometry.SENSORS)
        self.train_knocks_ = 0
        if name:
            self.name = name

    @staticmethod
    def _log_amp(features: Features) -> tuple[np.ndarray, np.ndarray]:
        amp = features.amp
        valid = np.isfinite(amp) & (amp > 0) & ~features.imu_saturated
        return np.log(np.where(valid, amp, 1.0)), valid

    def _model(self, xy: np.ndarray, alpha: float, rho0: float) -> np.ndarray:
        """log A_i - log S at positions xy (..., 2) -> (..., 9)."""
        d = np.linalg.norm(xy[..., None, :] - geometry.SENSOR_POS_CM, axis=-1)
        rho = np.hypot(d, rho0)
        return -0.5 * np.log(rho) - alpha * rho

    def fit(self, train: Table) -> "AmplitudeModel":
        log_amp, valid = self._log_amp(train.features)
        rows = valid.sum(axis=1) >= 2
        log_amp, valid, xy = log_amp[rows], valid[rows], train.xy_cm[rows]
        self.train_knocks_ = int(rows.sum())
        if self.train_knocks_ < 3:
            raise ValueError("2b needs at least 3 training knocks with two or more sensors")
        n_off = geometry.SENSORS if self.fit_offsets else 0

        def residuals(theta: np.ndarray) -> np.ndarray:
            offsets = theta[2:] if n_off else 0.0
            r = _centred(log_amp - self._model(xy, theta[0], theta[1]) - offsets, valid)[valid]
            # The offsets are only defined up to a common constant: pin their sum.
            return np.append(r, 10.0 * theta[2:].sum()) if n_off else r

        start = np.concatenate([self.START, np.zeros(n_off)])
        lo = np.concatenate([[0.0, 0.05], np.full(n_off, -3.0)])
        hi = np.concatenate([[2.0, 15.0], np.full(n_off, 3.0)])
        solution = least_squares(residuals, start, bounds=(lo, hi))
        self.alpha_, self.rho0_ = float(solution.x[0]), float(solution.x[1])
        self.offsets_ = solution.x[2:].copy() if n_off else np.zeros(geometry.SENSORS)
        self.fit_rms_ = float(np.sqrt(np.mean(solution.fun**2)))
        return self

    def predict(self, knocks: Table) -> np.ndarray:
        log_amp, valid = self._log_amp(knocks.features)
        log_amp = log_amp - self.offsets_
        grid = _search_grid()
        model = self._model(grid, self.alpha_, self.rho0_)  # (G, 9)
        out = np.full((len(knocks), 2), np.nan)
        for j in np.flatnonzero(valid.sum(axis=1) >= self.min_sensors):
            v, la = valid[j], log_amp[j]
            cost = (_centred(la - model, v) ** 2).sum(axis=1)

            def residuals(xy: np.ndarray) -> np.ndarray:
                return _centred(la - self._model(xy, self.alpha_, self.rho0_), v)[v]

            out[j] = _refine(residuals, grid[int(np.argmin(cost))])
        return out

    def params(self) -> dict:
        return {
            "alpha_per_cm": self.alpha_,
            "rho0_cm": self.rho0_,
            "offsets": [round(float(v), 4) for v in self.offsets_] if self.fit_offsets else None,
            "fit_rms_log": getattr(self, "fit_rms_", None),
            "train_knocks": self.train_knocks_,
        }


# --------------------------------------------------------------------------
# 2c: piezo arrival times
# --------------------------------------------------------------------------


def calibrate_v_eff(times_us: np.ndarray, xy_cm: np.ndarray, trim: float = 3.0) -> dict:
    """One effective wave speed from knocks at known positions.

    Per knock, the arrival times and the distances to the discs are both
    taken relative to their mean over the channels that have a time (that
    removes the unknown knock time t0); then t = d / v is one straight line
    through the origin over all knocks and channels. Fitted twice: the second
    time without the points further than `trim` robust standard deviations
    from the first line (an onset taken on an echo or on noise).

    Returns v_m_s (NaN with a `reason` if the data cannot give one), the
    residual, and how many arrivals were used.
    """
    times = np.asarray(times_us, dtype=float)
    valid = np.isfinite(times)
    valid &= valid.sum(axis=1, keepdims=True) >= 2
    d = np.linalg.norm(np.asarray(xy_cm, dtype=float)[:, None, :] - geometry.PIEZO_POS_CM, axis=2)
    t_c, d_c = _centred(times, valid)[valid], _centred(d, valid)[valid]
    result = {"v_m_s": float("nan"), "arrivals": int(valid.sum()), "reason": ""}
    if len(t_c) < 4 or float((d_c**2).sum()) < 1.0:
        result["reason"] = "too few arrivals, or all discs equally far in every knock"
        return result
    keep = np.ones(len(t_c), dtype=bool)
    slope = float("nan")
    for _ in range(2):
        slope = float((t_c[keep] * d_c[keep]).sum() / (d_c[keep] ** 2).sum())  # us per cm
        resid = t_c - slope * d_c
        spread = 1.4826 * float(np.median(np.abs(resid - np.median(resid))))
        if spread <= 0:
            break
        keep = np.abs(resid) <= trim * spread
        if keep.sum() < 4 or float((d_c[keep] ** 2).sum()) < 1.0:
            keep[:] = True
            break
    if not slope > 0:
        result["reason"] = "arrival order contradicts the distances"
        return result
    resid = t_c - slope * d_c
    result.update(
        v_m_s=1e4 / slope,
        residual_us=float(np.sqrt(np.mean(resid[keep] ** 2))),
        arrivals_used=int(keep.sum()),
    )
    return result


class Tdoa(Method):
    """t_j = t0 + |r - p_j| / v_eff over the discs that have an arrival time.

    `v_eff` is ONE number, calibrated on the training knocks. That is the
    weakest assumption here: bending waves are dispersive (speed ~ sqrt(f)),
    so the "speed" is whatever the onset rule picks out of the burst, it
    falls with distance as the front spreads, and a weak far channel crosses
    the threshold later than a strong near one. Edge echoes arrive 0.1-0.2 ms
    after the direct wave (each disc is 2 cm from a short edge), so only the
    first arrival is usable.

    `source`: "onset" (threshold rule) or "xcorr" (cross-correlation times;
    needs `FeatureConfig.xcorr`). A knock with fewer than `min_arrivals`
    times has no estimate. With exactly three, the position is determined
    without redundancy: nothing averages a bad onset out.
    """

    name = "2c"
    inputs = ("tdoa",)

    def __init__(self, source: str = "onset", min_arrivals: int = 3, v_m_s: float | None = None, name: str | None = None):
        if source not in ("onset", "xcorr"):
            raise ValueError("source must be 'onset' or 'xcorr'")
        if min_arrivals < 3:
            raise ValueError("two arrival times give a curve, not a point: min_arrivals >= 3")
        self.source = source
        self.min_arrivals = min_arrivals
        self.fixed_v = v_m_s
        self.v_m_s_ = v_m_s if v_m_s is not None else float("nan")
        self.calibration_: dict = {}
        if name:
            self.name = name

    def _times(self, features: Features) -> np.ndarray:
        return features.onset_us if self.source == "onset" else features.xcorr_us

    def fit(self, train: Table) -> "Tdoa":
        if self.fixed_v is None:
            self.calibration_ = calibrate_v_eff(self._times(train.features), train.xy_cm)
            self.v_m_s_ = self.calibration_["v_m_s"]
        return self

    def predict(self, knocks: Table) -> np.ndarray:
        out = np.full((len(knocks), 2), np.nan)
        if not np.isfinite(self.v_m_s_) or self.v_m_s_ <= 0:
            return out  # no speed, no estimate: counted by the evaluation
        times = self._times(knocks.features)
        valid = np.isfinite(times)
        v_cm_us = self.v_m_s_ * 1e-4
        grid = _search_grid()
        d_grid = np.linalg.norm(grid[:, None, :] - geometry.PIEZO_POS_CM, axis=2)  # (G, 4)
        for j in np.flatnonzero(valid.sum(axis=1) >= self.min_arrivals):
            v = valid[j]
            path = _centred(np.where(v, times[j], 0.0) * v_cm_us, v)  # cm, mean zero

            def residuals(xy: np.ndarray) -> np.ndarray:
                d = np.linalg.norm(xy - geometry.PIEZO_POS_CM, axis=1)
                return (path - _centred(d, v))[v]

            cost = ((path - _centred(d_grid, v)) ** 2).sum(axis=1)
            out[j] = _refine(residuals, grid[int(np.argmin(cost))])
        return out

    def params(self) -> dict:
        return {"v_eff_m_s": self.v_m_s_, "source": self.source, **{k: v for k, v in self.calibration_.items() if k != "v_m_s"}}


# --------------------------------------------------------------------------
# 2d: regression
# --------------------------------------------------------------------------

#: Feature blocks of the regression.
BLOCKS = ("imu", "tdoa", "piezo_amp")


class Regression(Method):
    """Regression from features to (x, y) with scikit-learn.

    Feature blocks (`blocks`):
      imu        log(A_i / sum of A) over the sensors in use
      tdoa       piezo arrival times minus their mean over the channels in use
      piezo_amp  log(peak_k / sum of peaks) over the channels in use, plus
                 one 0/1 column per channel "this peak is clipped". A clipped
                 peak is a lower bound; the flag tells the model so
                 (`clipped="censor"`). With `clipped="nan"` a clipped peak is
                 missing instead.

    Missing values: a column that is missing in every training knock (a dead
    sensor) is left out, and the sums and means run over the remaining
    columns. After that, a training knock with a missing value is not used
    for training, and a knock with one gets no estimate. Counts are in
    `params()`.

    Models (`model`): "knn" (k tuned by cross-validation inside the training
    knocks, grouped by knock point), "gp" (Gaussian process, RBF + white
    noise, hyper-parameters by marginal likelihood on the training knocks),
    "mlp" (two small hidden layers, L-BFGS). Inputs are standardised with the
    training knocks' mean and spread.
    """

    K_GRID = (1, 2, 3, 5, 7, 9, 13, 19, 27)

    def __init__(
        self,
        model: str = "knn",
        blocks: tuple[str, ...] = BLOCKS,
        time_source: str = "onset",
        clipped: str = "censor",
        seed: int = 0,
        inner_folds: int = 4,
        name: str | None = None,
    ):
        if model not in ("knn", "gp", "mlp"):
            raise ValueError("model must be knn, gp or mlp")
        unknown = set(blocks) - set(BLOCKS)
        if unknown or not blocks:
            raise ValueError(f"blocks must be from {BLOCKS}")
        if clipped not in ("censor", "nan"):
            raise ValueError("clipped must be 'censor' or 'nan'")
        self.model = model
        self.blocks = tuple(blocks)
        self.time_source = time_source
        self.clipped = clipped
        self.seed = seed
        self.inner_folds = inner_folds
        self.name = name or f"2d-{model}"
        self.inputs = self.blocks
        self.columns_: dict[str, np.ndarray] = {}
        self.info_: dict = {}
        self.estimator_ = None

    # ---- features

    def _raw(self, features: Features) -> dict[str, np.ndarray]:
        raw = {}
        if "imu" in self.blocks:
            raw["imu"] = np.where(features.amp > 0, features.amp, np.nan)
        if "tdoa" in self.blocks:
            raw["tdoa"] = features.onset_us if self.time_source == "onset" else features.xcorr_us
        if "piezo_amp" in self.blocks:
            peak = features.piezo_peak if self.clipped == "censor" else features.piezo_amplitude()
            raw["piezo_amp"] = np.where(peak > 0, peak, np.nan)
        return raw

    def _matrix(self, features: Features) -> np.ndarray:
        """Design matrix with the columns chosen in `fit`; NaN where missing."""
        parts = []
        for block, values in self._raw(features).items():
            v = values[:, self.columns_[block]]
            if v.shape[1] == 0:
                continue
            if block == "tdoa":
                parts.append(v - v.mean(axis=1, keepdims=True))
            else:
                parts.append(np.log(v) - np.log(v.sum(axis=1, keepdims=True)))
            if block == "piezo_amp" and self.clipped == "censor":
                parts.append(features.piezo_clipped[:, self.columns_[block]].astype(float))
        if not parts:
            return np.full((len(features), 0), np.nan)
        return np.hstack(parts)

    # ---- models

    def _build(self, k: int = 3):
        from sklearn.compose import TransformedTargetRegressor
        from sklearn.gaussian_process import GaussianProcessRegressor
        from sklearn.gaussian_process.kernels import RBF, ConstantKernel, WhiteKernel
        from sklearn.neighbors import KNeighborsRegressor
        from sklearn.neural_network import MLPRegressor
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler

        if self.model == "knn":
            core = KNeighborsRegressor(n_neighbors=k, weights="distance")
        elif self.model == "gp":
            kernel = ConstantKernel(1.0, (1e-2, 1e3)) * RBF(3.0, (1e-1, 1e3)) + WhiteKernel(0.1, (1e-6, 1e1))
            core = GaussianProcessRegressor(kernel, normalize_y=True, random_state=self.seed)
        else:
            core = TransformedTargetRegressor(
                MLPRegressor(hidden_layer_sizes=(32, 16), solver="lbfgs", alpha=1e-2, max_iter=2000, random_state=self.seed),
                transformer=StandardScaler(),
            )
        return make_pipeline(StandardScaler(), core)

    def _tune_k(self, x: np.ndarray, y: np.ndarray, groups: np.ndarray) -> int:
        """k of the k-NN by cross-validation over the training knocks only.
        The folds hold whole knock points when there are enough of them, so
        that k is chosen for positions the model has not seen."""
        from sklearn.model_selection import GroupKFold, KFold

        n_groups = len(np.unique(groups))
        if n_groups >= max(self.inner_folds, 2):
            folds = list(GroupKFold(self.inner_folds).split(x, y, groups))
            self.info_["inner_cv"] = f"{self.inner_folds} folds of whole points"
        elif len(x) >= 4:
            n = min(self.inner_folds, len(x))
            folds = list(KFold(n, shuffle=True, random_state=self.seed).split(x))
            self.info_["inner_cv"] = f"{n} folds of knocks"
        else:
            self.info_["inner_cv"] = "none: too few knocks"
            return 1
        smallest = min(len(tr) for tr, _ in folds)
        best_k, best = 1, float("inf")
        for k in self.K_GRID:
            if k > smallest:
                break
            score = 0.0
            for tr, te in folds:
                score += _mean_error(self._build(k).fit(x[tr], y[tr]).predict(x[te]), y[te]) * len(te)
            if score < best - 1e-12:
                best_k, best = k, score
        return best_k

    def fit(self, train: Table) -> "Regression":
        raw = self._raw(train.features)
        self.columns_ = {block: np.flatnonzero(np.isfinite(v).any(axis=0)) for block, v in raw.items()}
        x = self._matrix(train.features)
        rows = np.isfinite(x).all(axis=1) if x.shape[1] else np.zeros(len(x), dtype=bool)
        self.info_ = {
            "columns": {block: cols.tolist() for block, cols in self.columns_.items()},
            "features": int(x.shape[1]),
            "train_knocks": int(rows.sum()),
            "train_knocks_left_out": int((~rows).sum()),
        }
        if rows.sum() < 5:
            raise ValueError(f"{self.name}: only {int(rows.sum())} training knocks have every feature")
        x, y = x[rows], train.xy_cm[rows]
        k = 1
        if self.model == "knn":
            k = self._tune_k(x, y, train.point[rows])
            self.info_["k"] = k
        with warnings.catch_warnings(record=True) as caught:
            # Kept with the results instead of printed: e.g. the MLP's
            # optimiser stopping at its iteration limit.
            warnings.simplefilter("always")
            self.estimator_ = self._build(k).fit(x, y)
        self.info_["fit_warnings"] = sorted({str(w.message).splitlines()[0] for w in caught})
        if self.model == "gp":
            self.info_["kernel"] = str(self.estimator_[-1].kernel_)
        return self

    def predict(self, knocks: Table) -> np.ndarray:
        out = np.full((len(knocks), 2), np.nan)
        if self.estimator_ is None:
            return out
        x = self._matrix(knocks.features)
        rows = np.isfinite(x).all(axis=1)
        if rows.any():
            out[rows] = self.estimator_.predict(x[rows])
        return out

    def params(self) -> dict:
        return {"model": self.model, "blocks": list(self.blocks), "clipped": self.clipped, **self.info_}


#: Ending of the names of the 2d rows that use the accelerometers only.
IMU_SUFFIX = "-imu"


def imu_only_methods(seed: int = 0) -> list[Method]:
    """The methods that use nothing but the nine accelerometer amplitudes:
    the fallback if the piezo inputs turn out unusable. Benchmark 1, 2a and
    2b are that already; of 2d, the three models restricted to the block
    "imu" (`2d-knn-imu`, `2d-gp-imu`, `2d-mlp-imu`)."""
    return [
        Benchmark1(),
        Centroid(),
        AmplitudeModel(),
        AmplitudeModel(fit_offsets=True, name="2b+gains"),
        *[Regression(model, blocks=("imu",), seed=seed, name=f"2d-{model}{IMU_SUFFIX}") for model in ("knn", "gp", "mlp")],
    ]


def default_methods(seed: int = 0, time_source: str = "onset", imu_only: bool = False) -> list[Method]:
    """The rows of the results table, in ladder order. With `imu_only`: the
    reference line and the methods of `imu_only_methods`."""
    if imu_only:
        return [Floor(), *imu_only_methods(seed)]
    return [
        Floor(),
        Benchmark1(),
        Centroid(),
        AmplitudeModel(),
        AmplitudeModel(fit_offsets=True, name="2b+gains"),
        Tdoa(source=time_source),
        Regression("knn", time_source=time_source, seed=seed),
        Regression("gp", time_source=time_source, seed=seed),
        Regression("mlp", time_source=time_source, seed=seed),
    ]


def all_methods(seed: int = 0, time_source: str = "onset") -> list[Method]:
    """Every method that can be named: the default rows, then the
    accelerometer-only rows of 2d."""
    rows = default_methods(seed, time_source)
    names = {m.name for m in rows}
    return rows + [m for m in imu_only_methods(seed) if m.name not in names]


def method_names() -> list[str]:
    return [m.name for m in all_methods()]


def make_method(name: str, seed: int = 0, time_source: str = "onset") -> Method:
    """A fresh, unfitted method by its name."""
    for method in all_methods(seed, time_source):
        if method.name == name:
            return method
    raise ValueError(f"unknown method '{name}'; known: {', '.join(method_names())}")
