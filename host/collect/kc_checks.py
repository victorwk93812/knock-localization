"""What is said about a knock right after it arrives: does the label look
right, and are the piezo channels usable? Pure functions of the arrays.

- **Label check.** The accelerometer with the largest peak dynamic
  acceleration (peak of |a - baseline|, baseline = mean of the pre-trigger
  samples, proposal 4.3) should be near the place the person was asked to
  knock. "Near" is measured in cells (10 x 6.67 cm, the spacing of the
  sensors): the check warns when the strongest sensor is more than
  `max_cells` cell spacings from the target along x or along y. It only
  warns; the person decides (undo).
- **Piezo.** A channel with a sample at 0 or 4095 is clipped. The onset of
  each channel is looked for with the rule of `bench/capture.py`
  (`onset_position`: three samples in a row beyond max(8 sigma, 6 counts),
  one-sample spikes ignored), with its baseline and its guard before the
  trigger (`capture.onset_baseline_len`, `capture.ONSET_GUARD_SAMPLES`).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

import kc_paths  # noqa: F401  (puts host/live and host/bench on the path)
import capture
import protocol as live_protocol

from kc_protocol import ADC_MAX, PIEZOS, SENSORS

#: Sensor positions in cm, origin at the plate centre; row k = I<k>.
SENSOR_POS_CM = np.array([live_protocol.zone_centre_cm(k) for k in range(SENSORS)])
PIEZO_POS_CM = capture.PIEZO_POS_CM
PLATE_CM = live_protocol.PLATE_CM
#: Spacing of the sensors = size of a cell, in cm.
CELL_CM = (PLATE_CM[0] / 3, PLATE_CM[1] / 3)

DEFAULT_MAX_CELLS = 1.0


def imu_peaks(imu_mg: np.ndarray, imu_pre: int) -> np.ndarray:
    """Peak dynamic acceleration per sensor in mg, (9,); NaN for a sensor
    without data. `imu_mg` is (9, S, 3)."""
    data = np.asarray(imu_mg, dtype=float)
    out = np.full(data.shape[0], np.nan)
    pre = max(1, min(imu_pre, data.shape[1]))
    for k in range(data.shape[0]):
        rows = data[k]
        base = rows[:pre]
        base = base[np.isfinite(base).all(axis=1)]
        if not len(base):
            continue
        dev = np.linalg.norm(rows - base.mean(axis=0), axis=1)
        dev = dev[np.isfinite(dev)]
        if len(dev):
            out[k] = float(dev.max())
    return out


def cells_between(a_cm, b_cm) -> float:
    """Distance in cell spacings: the larger of the x and the y distance."""
    return max(abs(a_cm[0] - b_cm[0]) / CELL_CM[0], abs(a_cm[1] - b_cm[1]) / CELL_CM[1])


def piezo_clipped(piezo: np.ndarray) -> list[int]:
    """Channels with a sample at 0 or at 4095."""
    data = np.asarray(piezo)
    return [ch for ch in range(data.shape[1]) if bool(((data[:, ch] <= 0) | (data[:, ch] >= ADC_MAX)).any())]


def piezo_onsets(piezo: np.ndarray, piezo_pre: int) -> np.ndarray:
    """Onset per channel as a sample number relative to the trigger (not
    corrected for the scan skew); NaN where none is found. The last samples
    before the trigger can already hold the knock on the channel that
    triggered: the guard of `capture.py` keeps them out of the baseline, and
    that channel's onset is normally negative."""
    data = np.asarray(piezo, dtype=float)
    out = np.full(data.shape[1], np.nan)
    baseline_len = capture.onset_baseline_len(piezo_pre)
    for ch in range(data.shape[1]):
        pos = capture.onset_position(data[:, ch], baseline_len, capture.ONSET_K_SIGMA, capture.ONSET_MIN_COUNTS)
        if not math.isnan(pos):
            out[ch] = pos - piezo_pre
    return out


@dataclass(frozen=True)
class KnockCheck:
    peaks_mg: tuple[float, ...]  # per sensor; NaN = no data
    strongest: int | None  # sensor with the largest peak
    cells: float  # strongest sensor to target, in cell spacings; NaN if unknown
    label_ok: bool  # False = warn
    missing: tuple[int, ...]  # sensors without a complete window
    clipped: tuple[int, ...]  # piezo channels at 0 or 4095
    onsets: tuple[float, ...]  # per channel, samples relative to the trigger (negative = before); NaN = none

    @property
    def onsets_found(self) -> int:
        return sum(1 for v in self.onsets if not math.isnan(v))

    def label_text(self) -> str:
        if self.strongest is None:
            return "label check: no accelerometer data"
        peak = self.peaks_mg[self.strongest]
        if self.label_ok:
            return f"label ok: strongest I{self.strongest} ({peak:.0f} mg), {self.cells:.1f} cell from the target"
        return f"LABEL? strongest I{self.strongest} ({peak:.0f} mg) is {self.cells:.1f} cells from the target"

    def piezo_text(self) -> str:
        clip = "no channel clipped" if not self.clipped else f"{len(self.clipped)} clipped ({' '.join(f'P{c}' for c in self.clipped)})"
        if self.onsets_found == len(self.onsets):
            onset = "onset on all four"
        else:
            lost = " ".join(f"P{c}" for c, v in enumerate(self.onsets) if math.isnan(v))
            onset = f"NO ONSET on {lost}"
        return f"piezo: {clip}, {onset}"

    def sensors_text(self) -> str:
        return "" if not self.missing else "no data from " + " ".join(f"I{k}" for k in self.missing)


def check_knock(
    imu_mg: np.ndarray,
    piezo: np.ndarray,
    imu_pre: int,
    piezo_pre: int,
    target_cm: tuple[float, float] | None,
    max_cells: float = DEFAULT_MAX_CELLS,
) -> KnockCheck:
    peaks = imu_peaks(imu_mg, imu_pre)
    finite = np.isfinite(peaks)
    strongest = int(np.nanargmax(peaks)) if finite.any() else None
    cells = math.nan
    if strongest is not None and target_cm is not None:
        cells = cells_between(SENSOR_POS_CM[strongest], target_cm)
    ok = strongest is not None and (math.isnan(cells) or cells <= max_cells + 1e-9)
    incomplete = ~np.isfinite(np.asarray(imu_mg, dtype=float)).all(axis=(1, 2))
    onsets = piezo_onsets(piezo, piezo_pre)
    return KnockCheck(
        peaks_mg=tuple(float(v) for v in peaks),
        strongest=strongest,
        cells=cells,
        label_ok=ok,
        missing=tuple(int(k) for k in np.flatnonzero(incomplete)),
        clipped=tuple(piezo_clipped(piezo)),
        onsets=tuple(float(v) for v in onsets),
    )


assert PIEZOS == len(PIEZO_POS_CM)
