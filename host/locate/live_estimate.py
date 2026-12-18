"""From one knock of the `knock_collect` stream to a position: the part of
the live display that has no window, no port and no clock.

The windows of the knock go through `features.extract_windows`, the function
the offline pipeline uses, with the feature options stored in the model; the
fitted method answers as it does in `locate evaluate`. So a knock gets the
same estimate live as it would get from a recorded session.

A knock has **no estimate**, with a reason in words, when

- the link damaged it (a line lost or garbled: `kc_protocol.KnockAssembler`),
- no settings line has come yet, or the firmware's windows are not the ones
  the model was trained with (a peak over another window is another number),
- the firmware sent no piezo rows (`no_piezo`) and the method needs them,
- the method itself has none: too few arrival times, a sensor without data
  that the regression was trained with, a clipped channel it needs.

A knock without piezo rows is still answered by a method that uses the
accelerometers alone. The firmware's flags and the clipped inputs are passed
on as notes either way.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

import features as feat
import kc_protocol as kp
import methods as meth
import plate as geometry
import protocol
import trained as tr

_NO_PIEZO_PROBLEM = "piezo window incomplete (0 of"


@dataclass
class Estimate:
    """What the display shows for one knock."""

    n: int | None
    src: str | None
    flags: str
    log_line: int
    #: (x, y) in cm, or None with `reason`.
    xy_cm: tuple[float, float] | None
    reason: str = ""
    #: Things worth knowing beside the answer: flags other than ok, clipped
    #: discs, saturated or missing accelerometers.
    notes: tuple[str, ...] = ()
    #: c_i * A_i per accelerometer in mg (NaN = no data); None if no feature
    #: could be computed.
    amp_mg: tuple[float, ...] | None = None
    clipped: tuple[int, ...] = ()
    #: Host times, one clock: the knock's first line, the line that finished
    #: it, the estimate ready, the frame (or text line) that shows it out.
    t_first: float = float("nan")
    t_last: float = float("nan")
    t_ready: float = float("nan")
    t_shown: float | None = None
    #: Where the knock really was, when that is known (simulation, guided run).
    true_cm: tuple[float, float] | None = field(default=None, compare=False)

    @property
    def ok(self) -> bool:
        return self.xy_cm is not None

    @property
    def zone(self) -> int | None:
        if self.xy_cm is None:
            return None
        return int(geometry.zone_of(np.array([self.xy_cm]))[0])

    @property
    def strongest(self) -> int | None:
        if self.amp_mg is None or not np.isfinite(self.amp_mg).any():
            return None
        return int(np.nanargmax(self.amp_mg))

    def error_cm(self) -> float | None:
        if self.xy_cm is None or self.true_cm is None:
            return None
        return float(np.hypot(self.xy_cm[0] - self.true_cm[0], self.xy_cm[1] - self.true_cm[1]))

    # ---- timing, in seconds

    @property
    def receive_s(self) -> float:
        """First line to the line that finished the knock: the transfer.
        (Zero from the simulator, which hands over a knock in one piece.)"""
        return self.t_last - self.t_first

    @property
    def compute_s(self) -> float:
        """Arrival of the last line to the estimate: the lines still waiting
        to be parsed, the features and the method."""
        return self.t_ready - self.t_last

    @property
    def total_s(self) -> float | None:
        """First line to the estimate on the screen; None until it is shown."""
        return None if self.t_shown is None else self.t_shown - self.t_first

    # ---- text

    def position_text(self) -> str:
        if self.xy_cm is None:
            return f"no estimate: {self.reason}"
        zone = self.zone
        return f"x {self.xy_cm[0]:+.1f} cm  y {self.xy_cm[1]:+.1f} cm  zone {zone} ({protocol.ZONE_NAMES[zone]})"

    def timing_text(self) -> str:
        total = self.total_s
        head = "shown" if total is None else f"{total * 1000:.0f} ms from its first line"
        return f"{head} (lines {self.receive_s * 1000:.0f} ms, estimate {self.compute_s * 1000:.1f} ms)"

    def line(self) -> str:
        """One line for the terminal."""
        name = "knock ?" if self.n is None else f"knock {self.n}"
        parts = [f"{name}  {self.position_text()}"]
        error = self.error_cm()
        if error is not None:
            parts.append(f"error {error:.1f} cm")
        parts.append(self.timing_text())
        if self.notes:
            parts.append("; ".join(self.notes))
        return "   ".join(parts)


def _names(prefix: str, numbers) -> str:
    return ", ".join(f"{prefix}{int(k)}" for k in numbers)


def why_no_estimate(method: meth.Method, features: feat.Features) -> str:
    """Why `method` has no estimate for the one knock in `features`."""
    amp = features.amp[0]
    have_amp = np.isfinite(amp) & (amp > 0)
    if isinstance(method, meth.Tdoa):
        if not np.isfinite(method.v_m_s_) or method.v_m_s_ <= 0:
            return "the training knocks gave no wave speed (2c cannot answer any knock)"
        times = features.onset_us[0] if method.source == "onset" else features.xcorr_us[0]
        have = np.isfinite(times)
        if have.sum() < method.min_arrivals:
            lacking = _names("P", np.flatnonzero(~have))
            return f"arrival time on {int(have.sum())} of {len(times)} discs ({lacking} without); {method.min_arrivals} are needed"
    elif isinstance(method, meth.AmplitudeModel):
        usable = have_amp & ~features.imu_saturated[0]
        if usable.sum() < method.min_sensors:
            return f"{int(usable.sum())} usable accelerometers (no data, no signal or saturated: {_names('I', np.flatnonzero(~usable))}); {method.min_sensors} are needed"
    elif isinstance(method, meth.Regression):
        lacking = []
        columns = method.columns_
        if "imu" in columns:
            off = [k for k in columns["imu"] if not have_amp[k]]
            if off:
                lacking.append(f"no data from {_names('I', off)}")
        if "tdoa" in columns:
            times = features.onset_us[0] if method.time_source == "onset" else features.xcorr_us[0]
            off = [k for k in columns["tdoa"] if not np.isfinite(times[k])]
            if off:
                lacking.append(f"no arrival time on {_names('P', off)}")
        if "piezo_amp" in columns:
            peak = features.piezo_peak[0]
            off = [k for k in columns["piezo_amp"] if not (np.isfinite(peak[k]) and peak[k] > 0)]
            if off:
                lacking.append(f"no peak on {_names('P', off)}")
            if method.clipped == "nan":
                cut = [k for k in columns["piezo_amp"] if features.piezo_clipped[0, k] and k not in off]
                if cut:
                    lacking.append(f"{_names('P', cut)} clipped")
        if lacking:
            return "; ".join(lacking) + " (the model was trained with them)"
    elif not have_amp.any():
        return "no accelerometer has a signal"
    return "the method gave none for these features"


class Estimator:
    """A trained model applied to knocks as they come."""

    def __init__(self, model: tr.Trained, clock: Callable[[], float] = time.perf_counter) -> None:
        self.model = model
        self.clock = clock
        self.needs_piezo = not model.method.imu_only

    def _windows_differ(self, settings: kp.Settings) -> str:
        want = self.model.windows
        have = {"imu_pre": settings.imu_pre, "imu_post": settings.imu_post, "piezo_pre": settings.piezo_pre,
                "piezo_post": settings.piezo_post, "imu_hz": settings.imu_hz, "piezo_hz": settings.piezo_hz}  # fmt: skip
        keys = [k for k in have if not (k.startswith("piezo") and not self.needs_piezo)]
        off = [f"{k} {have[k]:g} (model: {want[k]:g})" for k in keys if float(have[k]) != float(want[k])]
        return ", ".join(off)

    def estimate(self, knock: kp.RawKnock, t_last: float | None = None, offline: bool = False) -> Estimate:
        """The estimate for a finished knock. `t_last` is the arrival time of
        its last line (default: the one the assembler noted).

        Live, the times of the knock's lines and `t_ready` are on this
        estimator's clock, so the wait between the arrival of the last line
        and its turn in the program counts. `offline` (a log read from a
        file, whose times are not on that clock): `t_ready` is `t_last` plus
        the time this call took."""
        started = self.clock()
        t_last = t_last if t_last is not None else knock.t_end if knock.t_end is not None else knock.t_host
        out = Estimate(knock.n, knock.src, knock.flags, knock.log_line, None, t_first=knock.t_host, t_last=t_last)
        notes = []
        flags = [w for w in knock.flags.split("+") if w and w != "ok"]
        if flags:
            notes.append("flags " + "+".join(flags))
        without_piezo = knock.end is not None and knock.end.piezo_rows == 0 and knock.piezo_rows == 0
        problems = list(knock.problems)
        if without_piezo and not self.needs_piezo:
            problems = [p for p in problems if not p.startswith(_NO_PIEZO_PROBLEM)]

        def done(reason: str = "") -> Estimate:
            out.reason = reason
            out.notes = tuple(notes)
            out.t_ready = t_last + (self.clock() - started) if offline else self.clock()
            return out

        settings = knock.settings
        if settings is None:
            return done("no settings line from the firmware yet")
        if without_piezo and self.needs_piezo:
            return done(f"the firmware sent no piezo rows; {self.model.name} needs them")
        if problems:
            return done("damaged on the link: " + "; ".join(problems))
        differ = self._windows_differ(settings)
        if differ:
            return done(f"the firmware's windows differ from the model's: {differ}")
        imu = knock.imu_arrays()
        assert imu is not None
        piezo = None
        if not without_piezo:
            arrays = knock.arrays()
            if arrays is None:
                return done("the piezo window is incomplete")
            piezo = arrays[2][None]
        try:
            features = feat.extract_windows(imu[0][None], piezo, settings.imu_pre, settings.piezo_pre, settings.piezo_hz, self.model.features)
            table = meth.make_table(features, np.full((1, 2), np.nan))
            xy = np.asarray(self.model.method.predict(table), dtype=float)[0]
        except Exception as err:  # noqa: BLE001 - the display must survive any knock
            return done(f"error while computing: {type(err).__name__}: {err}")
        out.amp_mg = tuple(float(v) for v in features.amp[0])
        out.clipped = tuple(int(k) for k in np.flatnonzero(features.piezo_clipped[0]))
        if out.clipped:
            notes.append(f"{_names('P', out.clipped)} clipped")
        saturated = np.flatnonzero(features.imu_saturated[0])
        if len(saturated):
            notes.append(f"{_names('I', saturated)} saturated")
        missing = np.flatnonzero(~np.isfinite(features.amp[0]))
        if len(missing):
            notes.append(f"no data from {_names('I', missing)}")
        if without_piezo:
            notes.append("no piezo rows: accelerometers only")
        if not np.isfinite(xy).all():
            return done(why_no_estimate(self.model.method, features))
        out.xy_cm = (float(xy[0]), float(xy[1]))
        return done()
