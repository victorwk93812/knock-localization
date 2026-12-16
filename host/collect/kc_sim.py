"""A stand-in for the `knock_collect` firmware: the same lines, made up.

A knock at a position gives windows that look plausible, not ones that are
physically right:

- accelerometers: gravity plus a decaying oscillation after the trigger
  whose peak falls with the distance from the knock (`sources.sim_amplitudes`,
  the shape used for the live display's simulation);
- piezos: a decaying 2 kHz burst on each channel that starts `distance /
  300 m/s` after the knock, smaller further away, clipped at 0 and 4095; the
  trigger is three samples after the first arrival, as in the firmware.

Like the firmware it sends the settings line at the start and every 5 s
while idle, is deaf for a hold-off time after a knock and then says
`# ready`. It has no clock: `tick(now)` returns the lines that are due.
`damage_lines` spoils the lines of a knock the way the serial link does.
"""

from __future__ import annotations

import math
import random

import numpy as np

import kc_paths  # noqa: F401
import sources

import kc_checks
import kc_protocol as kp

WAVE_SPEED_M_S = 300.0
SETTINGS_PERIOD_S = 5.0
PIEZO_MID = 2048
#: Peak of the piezo burst right at a disc, in counts, for a medium knock.
PIEZO_PEAK_COUNTS = 1500.0
#: Strength of the knock by the session's `force`.
FORCE_STRENGTH = {"soft": 0.35, "medium": 1.0, "hard": 2.2}

DROP = "drop"  # a line is lost
MERGE = "merge"  # the text of one line lands in the middle of another
CUT = "cut"  # the rest of the knock is lost, the `E:` line included
DAMAGE_KINDS = (DROP, MERGE, CUT)


def damage_lines(lines: list[str], rng: random.Random, kind: str | None = None) -> list[str]:
    """The lines of one knock after an accident on the link."""
    kind = kind or rng.choice(DAMAGE_KINDS)
    out = list(lines)
    if len(out) < 4:
        return out
    i = rng.randrange(1, len(out) - 2)
    if kind == DROP:
        del out[i]
    elif kind == MERGE:
        a, b = out[i], out[i + 1]
        cut = rng.randrange(1, len(a))
        out[i : i + 2] = [a[:cut] + b + a[cut:]]
    elif kind == CUT:
        del out[i:]
    else:
        raise ValueError(f"unknown kind of damage {kind!r}")
    return out


class CollectSim:
    def __init__(
        self,
        settings: kp.Settings = kp.DEFAULT_SETTINGS,
        seed: int = 1,
        holdoff_s: float = 0.3,
        damage: float = 0.0,
        strength: float = 1.0,
    ) -> None:
        self.settings = settings
        self.holdoff_s = holdoff_s
        self.damage = damage
        self.strength = strength
        self.count = 0
        self._rng = random.Random(seed)
        self._np = np.random.default_rng(seed)
        self._due: list[tuple[float, str]] = []
        self._t0: float | None = None
        self._busy_until = -math.inf
        self._next_settings = -math.inf
        # Each sensor is glued a little differently; each input has its own offset.
        self._gravity = np.column_stack([
            self._np.uniform(-25, 25, kp.SENSORS), self._np.uniform(-25, 25, kp.SENSORS), 1000 + self._np.uniform(-15, 15, kp.SENSORS),
        ])  # fmt: skip
        self._offset = PIEZO_MID + self._np.uniform(-20, 20, kp.PIEZOS)

    # -- windows ----------------------------------------------------------

    def windows(self, pos_cm: tuple[float, float], strength: float | None = None) -> tuple[np.ndarray, np.ndarray, str]:
        """(imu_mg (9, S, 3), piezo (W, 4), src) for a knock at `pos_cm`."""
        s = self.settings
        strength = self.strength if strength is None else strength
        imu = self._gravity[:, None, :] + self._np.normal(0.0, 1.5, (kp.SENSORS, s.imu_samples, 3))
        peaks = np.array(sources.sim_amplitudes(pos_cm, self._rng)) * strength
        j = np.arange(s.imu_post)
        ring = np.exp(-j / 4.0) * np.where(j % 2 == 0, 1.0, -1.0)
        for k in range(kp.SENSORS):
            imu[k, s.imu_pre :, 2] -= peaks[k] * ring
            imu[k, s.imu_pre :, 0] += 0.25 * peaks[k] * ring
            imu[k, s.imu_pre :, 1] -= 0.2 * peaks[k] * ring

        d_cm = np.linalg.norm(kc_checks.PIEZO_POS_CM - np.asarray(pos_cm, dtype=float), axis=1)
        delay = d_cm / 100.0 / WAVE_SPEED_M_S * s.piezo_hz  # samples after the knock
        first = int(np.argmin(delay))
        t = np.arange(s.piezo_samples, dtype=float)
        piezo = np.empty((s.piezo_samples, kp.PIEZOS))
        for ch in range(kp.PIEZOS):
            # Sample 0 is the trigger: three samples after the first arrival.
            # Channel k is sampled 2.5 us after channel k-1.
            onset = s.piezo_pre - 3 + (delay[ch] - delay[first]) - ch * 2.5e-6 * s.piezo_hz
            u = np.clip(t - onset, 0.0, None) / s.piezo_hz  # seconds since the arrival
            amp = PIEZO_PEAK_COUNTS * strength / (1.0 + (d_cm[ch] / 8.0) ** 2)
            burst = amp * (1.0 - np.exp(-u / 1e-4)) * np.exp(-u / 3e-3) * np.cos(2 * math.pi * 2000.0 * u)
            piezo[:, ch] = self._offset[ch] + np.where(t >= onset, burst, 0.0) + self._np.normal(0.0, 1.2, s.piezo_samples)
        piezo = np.clip(np.rint(piezo), 0, kp.ADC_MAX).astype(np.int16)
        return imu, piezo, f"P{first}"

    def knock_lines(self, pos_cm: tuple[float, float], t_ms: int, strength: float | None = None, missing: tuple[int, ...] = ()) -> list[str]:
        """The lines of the next knock, undamaged."""
        self.count += 1
        imu, piezo, src = self.windows(pos_cm, strength)
        return kp.format_knock(self.count, src, t_ms, self.settings, imu, piezo, "ok", missing)

    # -- timing -----------------------------------------------------------

    def armed(self, now: float) -> bool:
        return now >= self._busy_until

    def knock(self, pos_cm: tuple[float, float], now: float, strength: float | None = None, damage: str | None = None) -> bool:
        """A knock at `pos_cm`. False if the firmware is in its hold-off (the
        real one does not trigger then either). `damage` forces an accident
        on the link; otherwise one happens with probability `self.damage`."""
        if self._t0 is None:
            self._t0 = now
        if not self.armed(now):
            return False
        lines = self.knock_lines(pos_cm, int(round((now - self._t0) * 1000.0)), strength)
        if damage is not None or self._rng.random() < self.damage:
            lines = damage_lines(lines, self._rng, damage)
        self._due += [(now, text) for text in lines]
        self._busy_until = now + self.holdoff_s
        self._due.append((self._busy_until, "# ready"))
        self._next_settings = self._busy_until + SETTINGS_PERIOD_S
        return True

    def tick(self, now: float) -> list[str]:
        """The lines that are due at `now`."""
        if self._t0 is None:
            self._t0 = now
        if self.armed(now) and now >= self._next_settings:
            self._due.append((now, self.settings.line()))
            self._next_settings = now + SETTINGS_PERIOD_S
        out = [text for t, text in self._due if t <= now]
        self._due = [(t, text) for t, text in self._due if t > now]
        return out
