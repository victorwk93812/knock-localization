"""Helpers of the test_locate_* tests: small synthetic knock sets, and
constructed windows with known answers. No hardware, no serial port."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import numpy as np

import features
import knockset
import methods
import synthetic

#: A plate that is exactly the model of methods 2b and 2c: no gain error, no
#: mode term, no reflections.
IDEAL_PLATE = synthetic.PlateModel()

IDLE = 1900


def session(tmp_path: Path, plate: synthetic.PlateModel = IDEAL_PLATE, **spec) -> Path:
    """Write one synthetic session under tmp_path; returns its directory."""
    return synthetic.write(tmp_path, plate, replace(synthetic.SessionSpec(), **spec))


def noise_free(tmp_path: Path, plate: synthetic.PlateModel = IDEAL_PLATE, **spec) -> knockset.KnockSet:
    """A noise-free session on the test grid, loaded."""
    made = replace(synthetic.SessionSpec(knocks_per_point=1), **spec).noise_free()
    return knockset.load([synthetic.write(tmp_path, plate, made)])


def table(knocks: knockset.KnockSet, cfg: features.FeatureConfig = features.FeatureConfig()) -> methods.Table:
    return methods.make_table(features.extract(knocks, cfg), knocks.xy_cm, knocks.point)


def quiet_channel(length: int = 1100, level: float = IDLE, noise: float = 1.0, seed: int = 0) -> np.ndarray:
    """One idle piezo channel: the level plus rounded Gaussian noise."""
    rng = np.random.default_rng(seed)
    return np.rint(level + rng.normal(0.0, noise, length))


def with_step(samples: np.ndarray, at: int, height: float) -> np.ndarray:
    """The channel with a lasting step of `height` counts from sample `at`."""
    out = samples.copy()
    out[at:] += height
    return out


def with_origin(session: Path, **says) -> Path:
    """The session with its flag `synthetic` taken out and `says` put into
    its session.json: what a recording from the board or from the simulator
    looks like to the loader."""
    path = session / "session.json"
    info = json.loads(path.read_text(encoding="utf-8"))
    info.pop("synthetic", None)
    path.write_text(json.dumps({**info, **says}), encoding="utf-8")
    return session
