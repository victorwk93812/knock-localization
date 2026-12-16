"""Synthetic knock sessions in dataset format version 1.

SYNTHETIC DATA PROVES THE CODE, NOT THE METHOD. The generator is the model
the methods assume, with noise: accelerometer amplitudes follow the decay law
of method 2b, piezo bursts start at distance / v as method 2c assumes. A
method that does well here has been shown to be implemented correctly and
nothing more. What the real plate does differently (a few standing modes in
the accelerometer band, dispersion, feet, cables) is not in here, apart from
the two crude options `mode_mix` and `reflection`.

What is modelled:

- accelerometers: A_i = S * rho^-1/2 * exp(-alpha * rho) * gain_i, with
  rho = sqrt(d^2 + rho0^2), as one damped oscillation per sensor on top of
  gravity; per-sensor gain error, amplitude noise, sample noise, +-16 g
  clipping; optionally one sensor missing (NaN);
- piezo channels: a decaying sine burst per disc, starting at distance / v
  after the knock, the amplitude falling with distance; a reflected copy from
  each of the four edges; sample noise, one-sample spikes, clipping at
  0/4095, and the 2.5 us scan skew between channels.

Every session written carries `"synthetic": true` in session.json; the
evaluation labels its tables and figures from that.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

import numpy as np

import capture
import features as feat
import knockset
import plate as geometry

#: Full scale of the accelerometers, mg (+-16 g).
IMU_RANGE_MG = 16_000.0


@dataclass(frozen=True)
class PlateModel:
    """The made-up plate. One instance stands for one physical plate: use the
    same one for every session of a dataset."""

    #: Amplitude decay of the accelerometer model, 1/cm, and its near-field
    #: length, cm (the alpha and rho0 that method 2b fits).
    alpha_per_cm: float = 0.05
    rho0_cm: float = 1.5
    #: Standard deviation of log(gain_i): per-sensor gain error, fixed for the
    #: plate. 0 = all gains 1.
    gain_sigma: float = 0.0
    #: Strength of a standing-mode term that the decay law does not have:
    #: log A_i gets mode_mix * phi(knock) * phi(sensor), phi a (2, 1) mode
    #: shape of a free plate, roughly. 0 = pure decay law.
    mode_mix: float = 0.0
    #: Speed of the piezo burst's front, m/s (one number: no dispersion).
    v_m_s: float = 300.0
    #: Decay of the piezo amplitude with distance, 1/cm.
    piezo_beta_per_cm: float = 0.03
    #: Burst frequency, Hz, and decay time, s.
    piezo_f_hz: float = 4000.0
    piezo_decay_s: float = 1.2e-3
    #: Amplitude of an edge reflection relative to a direct wave of the same
    #: path length. 0 = no reflections.
    reflection: float = 0.0
    #: Idle level of the piezo inputs, counts (about 1900 measured in t09).
    piezo_idle_counts: float = 1900.0
    #: Seed of the per-sensor gains.
    seed: int = 0

    def gains(self) -> np.ndarray:
        if self.gain_sigma <= 0:
            return np.ones(geometry.SENSORS)
        rng = np.random.default_rng([self.seed, 101])
        return np.exp(rng.normal(0.0, self.gain_sigma, geometry.SENSORS))

    def amplitudes(self, xy_cm: np.ndarray, strength: float) -> np.ndarray:
        """Noise-free A_i (mg) of a knock of the given strength at xy."""
        d = np.linalg.norm(geometry.SENSOR_POS_CM - xy_cm, axis=1)
        rho = np.hypot(d, self.rho0_cm)
        a = strength * rho**-0.5 * np.exp(-self.alpha_per_cm * rho) * self.gains()
        if self.mode_mix:
            a = a * np.exp(self.mode_mix * _mode(xy_cm) * _mode(geometry.SENSOR_POS_CM))
        return a


def _mode(xy_cm: np.ndarray) -> np.ndarray:
    xy = np.asarray(xy_cm, dtype=float)
    return np.cos(2 * np.pi * xy[..., 0] / geometry.PLATE_CM[0]) * np.cos(
        np.pi * xy[..., 1] / geometry.PLATE_CM[1]
    )


@dataclass(frozen=True)
class SessionSpec:
    """One recording session: who knocked where, how hard, how noisy."""

    name: str = "synthetic_main"
    set: str = "main"
    person: str = "A"
    tool: str = "fingertip"
    force: str = "medium"
    #: Knock points (M, 2) in cm; None = the 7 x 5 test grid.
    points: tuple[tuple[float, float], ...] | None = None
    knocks_per_point: int = 3
    #: Median knock strength S of the accelerometer model, mg * cm^1/2, and
    #: the spread of log S from knock to knock.
    strength: float = 3000.0
    strength_sigma: float = 0.3
    #: Piezo burst amplitude per unit of S, counts per (mg * cm^1/2).
    piezo_per_strength: float = 0.5
    #: Spread of log A_i per sensor and knock (what the model cannot explain).
    amp_noise: float = 0.08
    #: Sample noise: mg per accelerometer axis, counts per piezo sample.
    imu_noise_mg: float = 3.0
    piezo_noise_counts: float = 2.0
    #: One-sample spikes per second and channel (t09: 400-500 on three
    #: channels, a few tens on A2), and their size range in counts.
    spike_rate_hz: tuple[float, float, float, float] = (450.0, 450.0, 40.0, 450.0)
    spike_counts: tuple[float, float] = (15.0, 64.0)
    #: How far the knock lands from its label, cm (standard deviation per axis).
    position_jitter_cm: float = 0.3
    #: Timing error of each piezo arrival, microseconds (standard deviation).
    arrival_jitter_us: float = 5.0
    #: Sensor whose samples are NaN in every knock, or None.
    missing_sensor: int | None = None
    #: Share of knocks marked not accepted.
    reject_frac: float = 0.0
    seed: int = 0
    imu_pre: int = 4
    imu_post: int = 16
    imu_hz: float = 400.0
    piezo_pre: int = 100
    piezo_post: int = 1000
    piezo_hz: float = 100_000.0

    def noise_free(self) -> "SessionSpec":
        """The same session without any noise, jitter or spikes."""
        return replace(
            self,
            strength_sigma=0.0,
            amp_noise=0.0,
            imu_noise_mg=0.0,
            piezo_noise_counts=0.0,
            spike_rate_hz=(0.0, 0.0, 0.0, 0.0),
            position_jitter_cm=0.0,
            arrival_jitter_us=0.0,
            reject_frac=0.0,
        )


def _imu_window(spec: SessionSpec, amplitudes: np.ndarray, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    s = spec.imu_pre + spec.imu_post
    m = np.arange(spec.imu_post, dtype=float)
    # s(0) = 1 is the largest deviation, so the peak dynamic acceleration of
    # the noise-free window is exactly A_i.
    shape = np.zeros(s)
    shape[spec.imu_pre :] = np.exp(-m / 4.0) * np.cos(0.6 * np.pi * m)
    direction = np.array([0.10, -0.05, 1.0])
    direction /= np.linalg.norm(direction)
    noisy = spec.imu_noise_mg > 0
    imu = np.empty((geometry.SENSORS, s, 3))
    t_us = np.empty((geometry.SENSORS, s))
    for i in range(geometry.SENSORS):
        gravity = np.array([0.0, 0.0, 1000.0])
        if noisy:
            gravity = gravity + np.array([rng.normal(0, 15), rng.normal(0, 15), rng.normal(0, 5)])
        imu[i] = gravity + amplitudes[i] * shape[:, None] * direction
        # The sensors are not synchronised: up to half a sample either way.
        offset = rng.uniform(-0.5, 0.5) if noisy else 0.0
        t_us[i] = (np.arange(s) - spec.imu_pre + offset) * 1e6 / spec.imu_hz
    if noisy:
        imu += rng.normal(0.0, spec.imu_noise_mg, imu.shape)
    return np.clip(imu, -IMU_RANGE_MG, IMU_RANGE_MG), t_us


def _piezo_window(
    model: PlateModel, spec: SessionSpec, xy: np.ndarray, strength: float, rng: np.random.Generator
) -> np.ndarray:
    w = spec.piezo_pre + spec.piezo_post
    step_us = 1e6 / spec.piezo_hz
    half = geometry.HALF_CM
    # The knock and its mirror images in the four edges.
    sources = [(xy, 1.0)]
    if model.reflection:
        for axis in (0, 1):
            for sign in (-1.0, 1.0):
                image = xy.copy()
                image[axis] = 2 * sign * half[axis] - xy[axis]
                sources.append((image, model.reflection))
    direct = np.linalg.norm(geometry.PIEZO_POS_CM - xy, axis=1)
    # The trigger fires a little after the first arrival (the signal has to
    # reach the trigger level first): put the first arrival 30 us before it.
    t_knock_us = -30.0 - direct.min() / (model.v_m_s * 1e-4)
    jitter = rng.normal(0.0, spec.arrival_jitter_us, geometry.PIEZOS) if spec.arrival_jitter_us else np.zeros(4)
    out = np.empty((w, geometry.PIEZOS))
    for k in range(geometry.PIEZOS):
        t_us = (np.arange(w) - spec.piezo_pre) * step_us + k * capture.PIEZO_SKEW_US
        signal = np.zeros(w)
        for position, factor in sources:
            d = float(np.linalg.norm(geometry.PIEZO_POS_CM[k] - position))
            rho = np.hypot(d, model.rho0_cm)
            amp = factor * spec.piezo_per_strength * strength * rho**-0.5 * np.exp(-model.piezo_beta_per_cm * rho)
            since = (t_us - (t_knock_us + d / (model.v_m_s * 1e-4) + jitter[k])) * 1e-6
            on = since >= 0
            signal[on] += amp * np.sin(2 * np.pi * model.piezo_f_hz * since[on]) * np.exp(-since[on] / model.piezo_decay_s)
        if spec.piezo_noise_counts:
            signal += rng.normal(0.0, spec.piezo_noise_counts, w)
        rate = spec.spike_rate_hz[k]
        if rate > 0:
            hit = rng.random(w) < rate / spec.piezo_hz
            size = rng.uniform(*spec.spike_counts, w) * rng.choice([-1.0, 1.0], w)
            signal[hit] += size[hit]
        out[:, k] = model.piezo_idle_counts + (k - 1.5) * 4.0 + signal
    return np.clip(np.rint(out), feat.ADC_MIN, feat.ADC_MAX).astype(np.int16)


def make_session(model: PlateModel, spec: SessionSpec) -> tuple[dict, dict]:
    """Generate one session: (the content of session.json, the arrays of
    knocks.npz). The label of a knock is its point; the knock itself lands
    `position_jitter_cm` away from it."""
    rng = np.random.default_rng([spec.seed, 7])
    points = geometry.test_grid() if spec.points is None else np.asarray(spec.points, dtype=float).reshape(-1, 2)
    point_id = np.repeat(np.arange(len(points)), spec.knocks_per_point)
    point_id = point_id[rng.permutation(len(point_id))]
    n = len(point_id)
    s, w = spec.imu_pre + spec.imu_post, spec.piezo_pre + spec.piezo_post
    imu = np.empty((n, geometry.SENSORS, s, 3), dtype=np.float32)
    imu_t = np.empty((n, geometry.SENSORS, s), dtype=np.float32)
    piezo = np.empty((n, w, geometry.PIEZOS), dtype=np.int16)
    src = np.empty(n, dtype="<U2")
    for j in range(n):
        label = points[point_id[j]]
        xy = label + (rng.normal(0.0, spec.position_jitter_cm, 2) if spec.position_jitter_cm else 0.0)
        xy = np.clip(xy, -geometry.HALF_CM, geometry.HALF_CM)
        strength = spec.strength * (np.exp(rng.normal(0.0, spec.strength_sigma)) if spec.strength_sigma else 1.0)
        amplitudes = model.amplitudes(xy, strength)
        if spec.amp_noise:
            amplitudes = amplitudes * np.exp(rng.normal(0.0, spec.amp_noise, geometry.SENSORS))
        imu[j], imu_t[j] = _imu_window(spec, amplitudes, rng)
        piezo[j] = _piezo_window(model, spec, xy, strength, rng)
        src[j] = f"P{int(np.argmin(np.linalg.norm(geometry.PIEZO_POS_CM - xy, axis=1)))}"
    if spec.missing_sensor is not None:
        imu[:, spec.missing_sensor] = np.nan
        imu_t[:, spec.missing_sensor] = np.nan
    accepted = rng.random(n) >= spec.reject_frac if spec.reject_frac else np.ones(n, dtype=bool)
    flags = np.where(accepted, "ok", "rejected").astype("<U64")
    t_ms = 5000 + np.cumsum(rng.integers(600, 1500, n)).astype(np.int64)
    arrays = {
        "xy_cm": points[point_id].astype(np.float32),
        "point_id": point_id.astype(np.int16),
        "knock_n": np.arange(1, n + 1, dtype=np.int32),
        "t_ms": t_ms,
        "src": src,
        "imu_mg": imu,
        "imu_t_us": imu_t,
        "piezo": piezo,
        "flags": flags,
        "accepted": accepted.astype(bool),
        # A fixed, made-up clock: generated files do not depend on when they
        # were generated.
        "host_time": 1_800_000_000.0 + t_ms / 1000.0,
        "imu_pre": np.array(spec.imu_pre),
        "imu_post": np.array(spec.imu_post),
        "piezo_pre": np.array(spec.piezo_pre),
        "piezo_post": np.array(spec.piezo_post),
        "imu_hz": np.array(spec.imu_hz),
        "piezo_hz": np.array(spec.piezo_hz),
        "format_version": np.array(knockset.FORMAT_VERSION),
    }
    info = {
        "format_version": knockset.FORMAT_VERSION,
        "synthetic": True,
        "set": spec.set,
        "person": spec.person,
        "tool": spec.tool,
        "force": spec.force,
        "note": "SYNTHETIC session from host/locate/synthetic.py: generated, not recorded",
        "settings": {
            "imu_pre": spec.imu_pre,
            "imu_post": spec.imu_post,
            "imu_hz": spec.imu_hz,
            "piezo_pre": spec.piezo_pre,
            "piezo_post": spec.piezo_post,
            "piezo_hz": spec.piezo_hz,
        },
        "points": [{"id": i, "x_cm": float(x), "y_cm": float(y)} for i, (x, y) in enumerate(points)],
        "generator": {"plate": asdict(model), "session": {k: v for k, v in asdict(spec).items() if k != "points"}},
    }
    return info, arrays


def write_session(directory: Path | str, info: dict, arrays: dict) -> Path:
    """Write session.json and knocks.npz into `directory` (created)."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / knockset.SESSION_FILE).write_text(json.dumps(info, indent=1) + "\n", encoding="utf-8")
    np.savez_compressed(directory / knockset.KNOCKS_FILE, **arrays)
    return directory


def write(directory: Path | str, model: PlateModel, spec: SessionSpec) -> Path:
    """Generate one session and write it to `directory / spec.name`."""
    info, arrays = make_session(model, spec)
    return write_session(Path(directory) / spec.name, info, arrays)


#: The plate of the presets: gain errors, a little of the mode term, edge
#: reflections. All made up.
PRESET_PLATE = PlateModel(gain_sigma=0.10, mode_mix=0.25, reflection=0.5, seed=1)


@dataclass(frozen=True)
class Preset:
    plate: PlateModel
    sessions: tuple[SessionSpec, ...] = field(default_factory=tuple)


def preset(name: str = "full", seed: int = 0) -> Preset:
    """A made-up dataset shaped like the one proposal section 7.1 asks for.

    full   two people on the main set (8 + 7 knocks on each of the 35 points
           = 525 knocks), and four robustness sets of 3 knocks per point:
           soft, hard (the near discs clip), pen, a third person
    small  the same sets with 2 knocks per point and 1 on the robustness sets
    """
    if name not in ("full", "small"):
        raise ValueError(f"unknown preset '{name}' (full, small)")
    main = (8, 7) if name == "full" else (2, 2)
    extra = 3 if name == "full" else 1
    base = SessionSpec()
    sessions = (
        replace(base, name="synthetic-1_main", person="A", knocks_per_point=main[0], seed=seed * 100 + 1),
        replace(
            base, name="synthetic-2_main", person="B", knocks_per_point=main[1], strength=3800.0,
            position_jitter_cm=0.4, seed=seed * 100 + 2,
        ),
        replace(
            base, name="synthetic-3_soft", set="soft", person="A", force="soft", knocks_per_point=extra,
            strength=900.0, seed=seed * 100 + 3,
        ),
        replace(
            base, name="synthetic-4_hard", set="hard", person="A", force="hard", knocks_per_point=extra,
            strength=14000.0, seed=seed * 100 + 4,
        ),
        replace(
            base, name="synthetic-5_pen", set="pen", person="B", tool="pen", force="light", knocks_per_point=extra,
            strength=1500.0, piezo_per_strength=1.0, seed=seed * 100 + 5,
        ),
        replace(
            base, name="synthetic-6_newperson", set="newperson", person="C", knocks_per_point=extra,
            strength=2500.0, strength_sigma=0.45, position_jitter_cm=0.5, seed=seed * 100 + 6,
        ),
    )  # fmt: skip
    return Preset(PRESET_PLATE, sessions)


def write_preset(directory: Path | str, name: str = "full", seed: int = 0) -> list[Path]:
    """Write every session of a preset under `directory`; returns their paths."""
    chosen = preset(name, seed)
    return [write(directory, chosen.plate, spec) for spec in chosen.sessions]
