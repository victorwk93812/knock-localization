"""The trained zone classifier: nine amplitudes in, a zone (or "not sure") out.

An optional variant beside the board's own rule ("the sensor with the largest
amplitude wins"). It works from the `FEAT` lines the board already sends:

1. remove the gains: `A_i = FEAT amplitude_i / gain_i`, so that a model does
   not depend on the gains that were on the board;
2. features: `x_i = ln(A_i / sum_j A_j)`;
3. standardise (`(x - mean) / scale`), then a linear map and a softmax give
   one probability per zone (multinomial logistic regression);
4. the zone with the largest probability is the answer; below the model's
   threshold the answer is "not sure".

This file only applies a model and reads and writes its JSON file; it needs
numpy and nothing else. The training (scikit-learn) is in train_zones.py.

A model is tied to the amplitude it was trained on (`peak`, or `early_rms`
with its number of samples). It does not answer when the board sends another
one, when the board's settings line has not been seen (the gains are then
unknown), or for a knock in which a sensor has no usable value. In these
cases the caller keeps the board's own answer; `why_off` and `classify` say
why.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

import numpy as np

import protocol

ZONES = protocol.SENSORS
KIND = "knock_live zone model"
FORMAT = 1
#: Firmware before 17 December 2026 sends no `feature=`; it used the peak.
DEFAULT_FEATURE = "peak"
#: "Not sure" when the largest probability is below this (see train_zones.py).
DEFAULT_UNCERTAIN_BELOW = 0.40


def feature_text(feature: str | None, samples: int | None = None) -> str:
    """`peak`, `early_rms samples=4`: the amplitude a board sends or a model
    was trained on, as text. None is the peak (old firmware)."""
    name = feature or DEFAULT_FEATURE
    return name if samples is None else f"{name} samples={samples}"


def features(amplitudes: Sequence[float | None] | None, gains: Sequence[float]) -> np.ndarray | None:
    """`x_i = ln(A_i / sum_j A_j)` with `A_i = amplitudes[i] / gains[i]`.
    None when a sensor has no usable value (missing, not finite, zero or
    negative) or the gains are not nine positive numbers."""
    if amplitudes is None or len(amplitudes) != ZONES or len(gains) != ZONES:
        return None
    if any(a is None for a in amplitudes):
        return None
    a = np.asarray(amplitudes, dtype=float)
    g = np.asarray(gains, dtype=float)
    if not (np.all(np.isfinite(a)) and np.all(np.isfinite(g)) and np.all(a > 0.0) and np.all(g > 0.0)):
        return None
    raw = a / g
    return np.log(raw / raw.sum())


def missing_sensors(amplitudes: Sequence[float | None] | None) -> list[int]:
    """The sensors without a usable amplitude in this knock."""
    if amplitudes is None or len(amplitudes) != ZONES:
        return list(range(ZONES))
    return [i for i, a in enumerate(amplitudes) if a is None or not math.isfinite(a) or a <= 0.0]


@dataclass(frozen=True)
class Prediction:
    """The classifier's answer for one knock."""

    zone: int | None  # None: not sure (the largest probability is below the threshold)
    probabilities: tuple[float, ...]  # one per zone, they add up to 1

    @property
    def best(self) -> int:
        """The most probable zone, also when the answer is "not sure"."""
        return max(range(ZONES), key=lambda z: self.probabilities[z])

    def ranking(self) -> list[int]:
        return sorted(range(ZONES), key=lambda z: -self.probabilities[z])


@dataclass(frozen=True)
class Answer:
    """What to show or score for one knock: the classifier's answer, or the
    board's own when the classifier could not be used (`note` says why)."""

    zone: int | None
    by_classifier: bool
    prediction: Prediction | None = None
    note: str = ""


@dataclass(frozen=True)
class ZoneModel:
    feature: str  # "peak" or "early_rms"
    feature_samples: int | None
    mean: tuple[float, ...]
    scale: tuple[float, ...]
    weights: tuple[tuple[float, ...], ...]  # one row per zone, one column per sensor
    biases: tuple[float, ...]
    uncertain_below: float = DEFAULT_UNCERTAIN_BELOW
    training_files: tuple[str, ...] = ()  # base names only
    knocks_per_zone: tuple[int, ...] = ()
    cross_validation: dict = field(default_factory=dict, compare=False)
    #: Base name of the file the model was loaded from or saved to.
    name: str = field(default="", compare=False)

    def __post_init__(self) -> None:
        if not self.feature:
            raise ValueError("the model does not say which amplitude it was trained on")
        if len(self.mean) != ZONES or len(self.scale) != ZONES or len(self.biases) != ZONES:
            raise ValueError(f"the model needs {ZONES} means, scales and biases")
        if len(self.weights) != ZONES or any(len(row) != ZONES for row in self.weights):
            raise ValueError(f"the model needs {ZONES} x {ZONES} weights")
        numbers = [*self.mean, *self.scale, *self.biases, *(w for row in self.weights for w in row), self.uncertain_below]
        if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in numbers):
            raise ValueError("the model holds a value that is not a finite number")
        if any(s <= 0.0 for s in self.scale):
            raise ValueError("the scales of the model must be positive")
        if not 0.0 <= self.uncertain_below <= 1.0:
            raise ValueError("the uncertain threshold must be between 0 and 1")

    # -- what it was trained for ---------------------------------------------

    @property
    def trained_for(self) -> str:
        return feature_text(self.feature, self.feature_samples)

    def describe(self) -> str:
        """Short text for a status line."""
        name = self.name or "zone model"
        return f"classifier {name} ({self.trained_for.replace('_', ' ')}, ? below {100 * self.uncertain_below:.0f} %)"

    def why_off(self, settings: protocol.Settings | None) -> str | None:
        """None if the model can be used with a board that sent `settings`;
        otherwise the reason it cannot."""
        if settings is None:
            return "no settings line from the board yet, so its gains are unknown"
        if len(settings.gains) != ZONES:
            return "the board's settings line has no gains"
        if any(not math.isfinite(g) or g <= 0.0 for g in settings.gains):
            return "the board's gains are not positive numbers"
        sent = feature_text(settings.feature, settings.feature_samples)
        if sent != self.trained_for:
            return f"the model was trained on {self.trained_for}, the board sends {sent}"
        return None

    # -- prediction ------------------------------------------------------------

    def probabilities(self, x: np.ndarray) -> np.ndarray:
        z = (np.asarray(x, dtype=float) - np.asarray(self.mean)) / np.asarray(self.scale)
        logits = np.asarray(self.weights) @ z + np.asarray(self.biases)
        logits -= logits.max()
        p = np.exp(logits)
        return p / p.sum()

    def predict(self, amplitudes: Sequence[float | None] | None, gains: Sequence[float]) -> Prediction | None:
        """The zone for one knock; `amplitudes` as in the `FEAT` line (with
        the board's gains on them). None when a sensor has no usable value."""
        x = features(amplitudes, gains)
        if x is None:
            return None
        p = self.probabilities(x)
        best = int(np.argmax(p))
        return Prediction(best if p[best] >= self.uncertain_below else None, tuple(float(v) for v in p))

    def classify(
        self, amplitudes: Sequence[float | None] | None, board_zone: int | None, settings: protocol.Settings | None
    ) -> Answer:
        """The answer for one knock: the classifier's, or the board's own
        (`board_zone`) with the reason in `note`."""
        reason = self.why_off(settings)
        if reason is not None:
            return Answer(board_zone, False, None, reason)
        if amplitudes is None:
            return Answer(board_zone, False, None, "no FEAT line for this knock")
        prediction = self.predict(amplitudes, settings.gains)
        if prediction is None:
            off = " ".join(f"I{i}" for i in missing_sensors(amplitudes))
            return Answer(board_zone, False, None, f"no usable amplitude on {off}")
        return Answer(prediction.zone, True, prediction)

    # -- file ------------------------------------------------------------------

    def to_dict(self) -> dict:
        return {
            "kind": KIND,
            "format": FORMAT,
            "feature": self.feature,
            "feature_samples": self.feature_samples,
            "input": "x_i = ln(A_i / sum_j A_j), A_i = FEAT amplitude_i / gain_i; z = (x - mean) / scale; p = softmax(weights z + biases)",
            "uncertain_below": self.uncertain_below,
            "mean": list(self.mean),
            "scale": list(self.scale),
            "weights_rows_zones_columns_sensors": [list(row) for row in self.weights],
            "biases": list(self.biases),
            "training_files": list(self.training_files),
            "knocks_per_zone": list(self.knocks_per_zone),
            "cross_validation": self.cross_validation,
        }


def from_dict(data: dict, name: str = "") -> ZoneModel:
    if not isinstance(data, dict) or data.get("kind") != KIND:
        raise ValueError("not a zone model file")
    if data.get("format") != FORMAT:
        raise ValueError(f"zone model format {data.get('format')!r}; this program reads format {FORMAT}")
    try:
        samples = data.get("feature_samples")
        return ZoneModel(
            feature=str(data["feature"]),
            feature_samples=None if samples is None else int(samples),
            mean=tuple(data["mean"]),
            scale=tuple(data["scale"]),
            weights=tuple(tuple(row) for row in data["weights_rows_zones_columns_sensors"]),
            biases=tuple(data["biases"]),
            uncertain_below=data["uncertain_below"],
            training_files=tuple(Path(str(f)).name for f in data.get("training_files", ())),
            knocks_per_zone=tuple(int(n) for n in data.get("knocks_per_zone", ())),
            cross_validation=dict(data.get("cross_validation") or {}),
            name=name,
        )
    except (KeyError, TypeError) as err:
        raise ValueError(f"damaged zone model file: {err!r}") from None


def save(model: ZoneModel, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(model.to_dict(), indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return path


def load(path: Path) -> ZoneModel:
    """Read a model file. ValueError (with the file's name) if it is not one."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return from_dict(data, path.name)
    except ValueError as err:  # includes json.JSONDecodeError
        raise ValueError(f"{path.name}: {err}") from None
