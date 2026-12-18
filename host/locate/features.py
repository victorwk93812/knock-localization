"""Features of a knock, computed from its raw windows (proposal section 4.3).

Accelerometer i: the peak dynamic acceleration A_i exactly as the firmware
defines it (`knock_drivers::knock::peak_dynamic`), the z-axis peak, the window
energy, a saturation flag.

Piezo channel k: the onset time (the spike-tolerant rule of
`bench/capture.py`, optionally after a band-pass), optionally arrival times
from cross-correlation, the peak deviation with a clipped flag, the band
energy.

Everything is recomputed from the raw windows on every call; nothing is
cached. A value that cannot be computed is NaN and is never filled in: the
methods drop it or give no estimate, and the evaluation counts those.

The numbers in `FeatureConfig` that are guesses are marked as such.
"""

from __future__ import annotations

from dataclasses import dataclass, fields

import numpy as np
from scipy import signal

import capture
import plate as geometry
from knockset import KnockSet

#: An accelerometer axis at or beyond this is saturated: 15.5 g, the limit of
#: the firmware (`SATURATION_LSB` in `knock_drivers::zone`, 31/2 g at +-16 g).
IMU_SATURATION_MG = 15_500.0
#: ADC limits: a sample at either one is clipped (12 bits).
ADC_MIN, ADC_MAX = 0, 4095


@dataclass(frozen=True)
class FeatureConfig:
    #: Per-sensor gains c_i (T7); every A_i, z peak and energy is scaled by
    #: them. None = all 1.
    gains: tuple[float, ...] | None = None
    #: Onset threshold: max(k * sigma of the baseline, a minimum in counts),
    #: held for `capture.ONSET_RUN` samples. Defaults: the values of t10.
    #: GUESS until real knocks have been looked at.
    onset_k_sigma: float = capture.ONSET_K_SIGMA
    onset_min_counts: float = capture.ONSET_MIN_COUNTS
    #: Samples at the end of the pre-trigger part that are not used as
    #: baseline and where an onset may already lie. The firmware triggers at
    #: 60 counts, the onset threshold is lower, so the onset of the first
    #: channel is a little before the trigger. Default: the guard of t10 and
    #: of the collection check (`capture.ONSET_GUARD_SAMPLES`, 50 samples =
    #: 0.5 ms; measured on bench taps, not yet on plate knocks). Kept as a
    #: setting only so that its effect on a data set can be tried.
    onset_guard: int = capture.ONSET_GUARD_SAMPLES
    #: Band-pass applied before the onset search, (low, high) in Hz, or None
    #: for the raw samples. Proposal section 6 suggests 2-8 kHz. GUESS: both
    #: whether to filter and the band. The filter is causal (no zero-phase
    #: pass): a zero-phase filter spreads the burst backwards in time and
    #: moves the first arrival. A causal filter delays every channel alike,
    #: which cancels in time differences as far as the bursts look alike.
    onset_band_hz: tuple[float, float] | None = None
    #: Order of the Butterworth band-pass (per edge).
    band_order: int = 2
    #: Band of the band energy, Hz. GUESS: the proposal's 2-8 kHz.
    energy_band_hz: tuple[float, float] = (2000.0, 8000.0)
    #: Also compute arrival times by cross-correlation (off: it costs time).
    xcorr: bool = False
    #: Cross-correlation: length of the piece of signal compared, from just
    #: before the first onset, in microseconds. Short, so that it holds the
    #: first arrival and few reflections (the first edge echo follows after
    #: 0.1-0.2 ms). GUESS.
    xcorr_window_us: float = 1000.0
    #: Cross-correlation: largest time difference accepted, microseconds.
    #: The discs are at most 27.9 cm apart; at 100 m/s that is 2.8 ms. GUESS.
    xcorr_max_lag_us: float = 2800.0
    #: Take the piezo peak after a 3-point median, so that a one-sample spike
    #: on a quiet channel is not reported as the peak.
    despike_peak: bool = True

    def gain_array(self) -> np.ndarray:
        if self.gains is None:
            return np.ones(geometry.SENSORS)
        g = np.asarray(self.gains, dtype=float)
        if g.shape != (geometry.SENSORS,):
            raise ValueError(f"expected {geometry.SENSORS} gains, got {g.size}")
        return g


@dataclass
class Features:
    """Per-knock features; N knocks. NaN = not available."""

    #: (N, 9) c_i * A_i in mg; NaN for a missing sensor.
    amp: np.ndarray
    #: (N, 9) c_i * max |z - z baseline| in mg.
    z_peak: np.ndarray
    #: (N, 9) c_i^2 * sum over the window of |a - g|^2, mg^2.
    energy: np.ndarray
    #: (N, 9) True where an axis reached 15.5 g: that A_i is too small.
    imu_saturated: np.ndarray
    #: (N, 4) onset time in microseconds relative to the trigger, scan skew
    #: included; NaN for a channel without onset.
    onset_us: np.ndarray
    #: (N, 4) arrival times from cross-correlation, microseconds, mean zero
    #: over the channels that have one; all NaN unless `FeatureConfig.xcorr`.
    xcorr_us: np.ndarray
    #: (N, 4) largest deviation from the baseline in counts. Where
    #: `piezo_clipped` is True this is a lower bound, not an amplitude.
    piezo_peak: np.ndarray
    #: (N, 4) True where a sample reached 0 or 4095.
    piezo_clipped: np.ndarray
    #: (N, 4) energy in `energy_band_hz` after the baseline, counts^2. Also
    #: only a lower bound where `piezo_clipped`.
    band_energy: np.ndarray

    def __len__(self) -> int:
        return len(self.amp)

    def take(self, index: np.ndarray) -> "Features":
        return Features(**{f.name: getattr(self, f.name)[index] for f in fields(self)})

    def piezo_amplitude(self) -> np.ndarray:
        """The piezo peak as an amplitude: NaN where the channel clipped."""
        return np.where(self.piezo_clipped, np.nan, self.piezo_peak)


# --------------------------------------------------------------------------
# Accelerometers
# --------------------------------------------------------------------------


def imu_features(imu_mg: np.ndarray, imu_pre: int) -> dict[str, np.ndarray]:
    """A_i, z peak, energy and saturation from windows (N, 9, S, 3) in mg.

    A_i = max_t |a_i(t) - g_i|, g_i = mean of the first `imu_pre` samples: the
    firmware's `peak_dynamic`. A sensor with any NaN sample in the window is
    missing for that knock (all three values NaN): a peak over part of a
    window is not the same quantity.
    """
    imu = np.asarray(imu_mg, dtype=float)
    if imu.ndim != 4 or imu.shape[3] != 3:
        raise ValueError(f"imu windows must be (N, sensors, S, 3), got {imu.shape}")
    pre = min(max(int(imu_pre), 0), imu.shape[2])
    missing = ~np.isfinite(imu).all(axis=(2, 3))
    filled = np.where(missing[:, :, None, None], 0.0, imu)
    # With pre = 0 the firmware's mean over an empty slice is 0.
    g = filled[:, :, :pre].mean(axis=2, keepdims=True) if pre else np.zeros_like(filled[:, :, :1])
    dyn = filled - g
    mag = np.linalg.norm(dyn, axis=3)

    def blank(a: np.ndarray) -> np.ndarray:
        return np.where(missing, np.nan, a)

    return {
        "amp": blank(mag.max(axis=2)),
        "z_peak": blank(np.abs(dyn[..., 2]).max(axis=2)),
        "energy": blank((mag**2).sum(axis=2)),
        "imu_saturated": (np.abs(filled) >= IMU_SATURATION_MG).any(axis=(2, 3)) & ~missing,
    }


# --------------------------------------------------------------------------
# Piezo channels
# --------------------------------------------------------------------------


def median3(x: np.ndarray) -> np.ndarray:
    """3-point running median along axis 0 (the ends are kept): removes
    spikes one sample wide and nothing wider."""
    x = np.asarray(x, dtype=float)
    out = x.copy()
    if len(x) >= 3:
        out[1:-1] = np.median(np.stack([x[:-2], x[1:-1], x[2:]]), axis=0)
    return out


def bandpass_sos(band_hz: tuple[float, float], rate_hz: float, order: int = 2) -> np.ndarray:
    low, high = band_hz
    if not 0 < low < high < rate_hz / 2:
        raise ValueError(f"band {band_hz} Hz does not fit a rate of {rate_hz} Hz")
    return signal.butter(order, [low, high], btype="bandpass", fs=rate_hz, output="sos")


def _bandpassed(samples: np.ndarray, baseline: float, sos: np.ndarray) -> np.ndarray:
    """Causal band-pass of one channel. One-sample spikes are removed first:
    a filter would spread a spike over several samples, and the three-in-a-
    row rule would then take it for signal."""
    return signal.sosfilt(sos, median3(samples) - baseline)


def baseline_length(piezo_pre: int, cfg: FeatureConfig) -> int:
    """Samples at the start of a piezo window used as its baseline: the
    pre-trigger part without the guard, at least half of it
    (`capture.onset_baseline_len`)."""
    return capture.onset_baseline_len(piezo_pre, cfg.onset_guard)


def onset_us(
    samples: np.ndarray,
    piezo_pre: int,
    rate_hz: float,
    channel: int,
    cfg: FeatureConfig = FeatureConfig(),
) -> float:
    """Onset of one channel in microseconds relative to the trigger, scan skew
    included; NaN if the channel never stays beyond the threshold.

    The rule is `capture.onset_position`: the first of three samples in a row
    beyond max(k sigma, minimum) on one side of the baseline, interpolated;
    one-sample spikes are neither an onset nor part of sigma. The baseline is
    the pre-trigger part without its last `onset_guard` samples.
    """
    x = np.asarray(samples, dtype=float)
    baseline_len = baseline_length(piezo_pre, cfg)
    if cfg.onset_band_hz is not None:
        mean, _ = capture.baseline_stats(x[:baseline_len])
        x = _bandpassed(x, mean, bandpass_sos(cfg.onset_band_hz, rate_hz, cfg.band_order))
    position = capture.onset_position(x, baseline_len, cfg.onset_k_sigma, cfg.onset_min_counts)
    if not np.isfinite(position):
        return float("nan")
    return (position - piezo_pre) * 1e6 / rate_hz + channel * capture.PIEZO_SKEW_US


def xcorr_times_us(
    piezo: np.ndarray,
    onsets_us: np.ndarray,
    piezo_pre: int,
    rate_hz: float,
    cfg: FeatureConfig = FeatureConfig(),
) -> np.ndarray:
    """Arrival times of one knock (W, 4) from cross-correlation: for every
    pair of channels the lag at which a piece of their signals, starting just
    before the first onset, matches best; then the four times that fit the
    six lags best, mean zero. Channels without an onset take no part (their
    piece would be noise). NaN for those, and for all if fewer than two
    channels have an onset.

    Caveats, by physics: the bursts at two discs differ (dispersion, different
    distances, different echoes), so the best match is not exactly the
    difference of the first arrivals; a clipped channel is distorted.
    """
    out = np.full(geometry.PIEZOS, np.nan)
    use = np.flatnonzero(np.isfinite(onsets_us))
    if len(use) < 2:
        return out
    step_us = 1e6 / rate_hz
    sos = bandpass_sos(cfg.onset_band_hz, rate_hz, cfg.band_order) if cfg.onset_band_hz else None
    max_lag = int(round(cfg.xcorr_max_lag_us / step_us))
    start = int(np.floor(np.nanmin(onsets_us) / step_us)) + piezo_pre - 10
    start = max(start, 0)
    length = int(round(cfg.xcorr_window_us / step_us)) + max_lag
    pieces = {}
    for k in use:
        x = np.asarray(piezo[:, k], dtype=float)
        mean, _ = capture.baseline_stats(x[: baseline_length(piezo_pre, cfg)])
        y = _bandpassed(x, mean, sos) if sos is not None else median3(x) - mean
        pieces[k] = y[start : start + length]
    rows, lags = [], []
    for a_pos, a in enumerate(use):
        for b in use[a_pos + 1 :]:
            xa, xb = pieces[a], pieces[b]
            corr = signal.correlate(xb, xa, mode="full")
            centre = len(xa) - 1
            lo, hi = max(centre - max_lag, 0), min(centre + max_lag, len(corr) - 1)
            best = lo + int(np.argmax(corr[lo : hi + 1]))
            shift = 0.0
            if 0 < best < len(corr) - 1:
                left, mid, right = corr[best - 1], corr[best], corr[best + 1]
                denominator = left - 2 * mid + right
                if denominator < 0:
                    shift = 0.5 * (left - right) / denominator
            lag_us = (best - centre + shift) * step_us + (b - a) * capture.PIEZO_SKEW_US
            row = np.zeros(len(use))
            row[list(use).index(b)], row[a_pos] = 1.0, -1.0
            rows.append(row)
            lags.append(lag_us)
    # t_b - t_a = lag for every pair; the common offset is free: mean zero.
    design = np.vstack(rows + [np.ones(len(use))])
    times, *_ = np.linalg.lstsq(design, np.array(lags + [0.0]), rcond=None)
    out[use] = times
    return out


def piezo_features(piezo: np.ndarray, piezo_pre: int, rate_hz: float, cfg: FeatureConfig = FeatureConfig()) -> dict:
    """Onset, peak, clipped flag and band energy from windows (N, W, 4)."""
    piezo = np.asarray(piezo)
    if piezo.ndim != 3 or piezo.shape[2] != geometry.PIEZOS:
        raise ValueError(f"piezo windows must be (N, W, {geometry.PIEZOS}), got {piezo.shape}")
    n = len(piezo)
    onsets = np.full((n, geometry.PIEZOS), np.nan)
    xcorr = np.full((n, geometry.PIEZOS), np.nan)
    peak = np.full((n, geometry.PIEZOS), np.nan)
    energy = np.full((n, geometry.PIEZOS), np.nan)
    clipped = (piezo <= ADC_MIN).any(axis=1) | (piezo >= ADC_MAX).any(axis=1)
    baseline_len = baseline_length(piezo_pre, cfg)
    energy_sos = bandpass_sos(cfg.energy_band_hz, rate_hz, cfg.band_order)
    for j in range(n):
        for k in range(geometry.PIEZOS):
            x = piezo[j, :, k].astype(float)
            mean, _ = capture.baseline_stats(x[:baseline_len])
            onsets[j, k] = onset_us(x, piezo_pre, rate_hz, k, cfg)
            deviation = (median3(x) if cfg.despike_peak else x) - mean
            peak[j, k] = np.abs(deviation).max()
            band = _bandpassed(x, mean, energy_sos)
            energy[j, k] = float((band[baseline_len:] ** 2).sum())
        if cfg.xcorr:
            xcorr[j] = xcorr_times_us(piezo[j], onsets[j], piezo_pre, rate_hz, cfg)
    return {
        "onset_us": onsets,
        "xcorr_us": xcorr,
        "piezo_peak": peak,
        "piezo_clipped": clipped,
        "band_energy": energy,
    }


def extract_windows(
    imu_mg: np.ndarray,
    piezo: np.ndarray | None,
    imu_pre: int,
    piezo_pre: int,
    piezo_hz: float,
    cfg: FeatureConfig = FeatureConfig(),
) -> Features:
    """All features of N knocks from their raw windows: `imu_mg` (N, 9, S, 3)
    in mg, `piezo` (N, W, 4) in counts. The one place where features are
    computed: the offline pipeline (`extract`) and the live estimate
    (`live_estimate.py`) both call it.

    `piezo` = None: knocks without a piezo window (the firmware's `no_piezo`).
    Every piezo feature is then NaN and no channel counts as clipped."""
    gains = cfg.gain_array()
    imu = imu_features(imu_mg, imu_pre)
    if piezo is None:
        blank = np.full((len(imu["amp"]), geometry.PIEZOS), np.nan)
        piezo_part = {
            "onset_us": blank,
            "xcorr_us": blank.copy(),
            "piezo_peak": blank.copy(),
            "piezo_clipped": np.zeros(blank.shape, dtype=bool),
            "band_energy": blank.copy(),
        }
    else:
        piezo_part = piezo_features(piezo, piezo_pre, piezo_hz, cfg)
    return Features(
        amp=imu["amp"] * gains,
        z_peak=imu["z_peak"] * gains,
        energy=imu["energy"] * gains**2,
        imu_saturated=imu["imu_saturated"],
        **piezo_part,
    )


def extract(knocks: KnockSet, cfg: FeatureConfig = FeatureConfig()) -> Features:
    """All features of all knocks, from the raw windows."""
    return extract_windows(knocks.imu_mg, knocks.piezo, knocks.imu_pre, knocks.piezo_pre, knocks.piezo_hz, cfg)


def summary(features: Features) -> dict:
    """Counts worth looking at before trusting any result."""
    n = len(features)
    return {
        "knocks": n,
        "sensor_missing": np.isnan(features.amp).sum(axis=0).tolist(),
        "sensor_saturated": features.imu_saturated.sum(axis=0).tolist(),
        "piezo_no_onset": np.isnan(features.onset_us).sum(axis=0).tolist(),
        "piezo_clipped": features.piezo_clipped.sum(axis=0).tolist(),
        "knocks_with_4_onsets": int(np.isfinite(features.onset_us).all(axis=1).sum()),
        "knocks_with_3_onsets": int((np.isfinite(features.onset_us).sum(axis=1) == 3).sum()),
    }
