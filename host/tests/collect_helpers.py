"""Helpers for the tests of host/collect: a clock that the test moves, a
session in a temporary directory, and a simulated board to knock on."""

from __future__ import annotations

from pathlib import Path

import kc_protocol as kp
import kc_session as cs
import kc_sim
import sources

#: Small windows keep the tests quick; the sizes still come from the settings line.
SMALL = kp.Settings("test", imu_pre=4, imu_post=8, piezo_pre=100, piezo_post=200, thr_counts=40, thr_mg=40.0)

FOUR_POINTS = [cs.Point("a", -12.0, -8.0), cs.Point("b", 12.0, -8.0), cs.Point("c", 12.0, 8.0), cs.Point("d", -12.0, 8.0)]


class FakeClock:
    def __init__(self, now: float = 100.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def meta_for(points, plan, **over) -> dict:
    values = dict(set_name="main", person="A", tool="fingertip", force="medium", note="", order=cs.PASSES,
                  passes=3, per_point=3, seed=7, source="test", started=1_800_000_000.0)  # fmt: skip
    values.update(over)
    return cs.session_meta(points, plan, **values)


class Bench:
    """A session, a simulated board and a clock."""

    def __init__(self, directory: Path, points=None, per_point: int = 3, passes: int = 3, order: str = cs.PASSES,
                 seed: int = 7, settle_s: float = 0.2, settings: kp.Settings = SMALL, resumed=None, plan=None) -> None:  # fmt: skip
        self.clock = FakeClock()
        self.points = list(points or FOUR_POINTS)
        self.plan = plan or cs.make_plan(len(self.points), per_point, order, passes, seed)
        meta = meta_for(self.points, self.plan, per_point=per_point, passes=passes, order=order, seed=seed)
        self.session = cs.Collector(
            directory, meta, self.points, self.plan, now=self.clock.now,
            epoch=lambda t: 1_800_000_000.0 + t, settle_s=settle_s, resumed=resumed,
        )  # fmt: skip
        self.sim = kc_sim.CollectSim(settings, seed=3, holdoff_s=0.1)

    def feed(self, text: str) -> None:
        self.session.feed(sources.Line(self.clock.now, sources.SIM, text))

    def step(self, dt: float = 0.05) -> None:
        self.clock.now += dt
        for text in self.sim.tick(self.clock.now):
            self.feed(text)

    def wait_for(self, phase: str, limit: int = 400) -> None:
        for _ in range(limit):
            if self.session.phase(self.clock.now) == phase:
                return
            self.step()
        raise AssertionError(f"phase {phase!r} not reached; it is {self.session.phase(self.clock.now)!r}")

    def knock(self, pos=None, damage: str | None = None, wait: bool = True, **kwargs) -> None:
        """One knock (at the target unless `pos` is given), delivered whole."""
        if wait:
            self.wait_for(cs.KNOCK)
        if pos is None:
            target = self.session.target
            pos = (target.x_cm, target.y_cm)
        assert self.sim.knock(pos, self.clock.now, damage=damage, **kwargs), "the simulated firmware is in its hold-off"
        self.step(0.01)

    def run_to_end(self, limit: int = 2000) -> None:
        for _ in range(limit):
            if self.session.done:
                return
            self.knock()
        raise AssertionError("the session did not end")

    def close(self) -> None:
        self.session.close(self.clock.now)
