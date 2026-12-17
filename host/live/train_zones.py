#!/usr/bin/env python3
"""Train the zone classifier of zone_model.py from evaluation files.

Usage (from host/):

    uv run live/train_zones.py ../data/live/<a>_eval.json ../data/live/<b>_eval.json \\
        --out ../data/live/zone_model.json

Each file is a `*_eval.json` (or `*_score.json`) written by evaluate.py: its
`settings` give the gains and the amplitude the board sent (`peak` or
`early_rms`), its `trials` the knocked zone and the nine amplitudes of every
knock. Files of different amplitudes cannot be mixed. A trial without nine
usable amplitudes is left out and counted.

Before it writes the model, the program prints how well the method does on
these files, beside the plain rule "the sensor with the largest amplitude":

- leave-one-out: every knock is classified by a model trained on all the
  other knocks (of the same file; with several files also of all files);
- leave-one-file-out (two files or more): every file is classified by a model
  trained on the other files. This is the fairer number: another session,
  possibly another day and another person.

The model that is written is trained on all knocks of all files.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence, TextIO

import numpy as np

import zone_model
from zone_model import ZONES


@dataclass(frozen=True)
class Dataset:
    """The usable trials of one evaluation file."""

    name: str  # base name of the file
    feature: str
    feature_samples: int | None
    x: np.ndarray  # (knocks, 9): the features of zone_model.features
    gained: np.ndarray  # (knocks, 9): the amplitudes as the board sent them
    raw: np.ndarray  # (knocks, 9): with the gains removed
    target: np.ndarray  # (knocks,): the knocked zone
    board: tuple[int | None, ...]  # the board's own answer (None: `HIT:?`)
    skipped: int  # trials without nine usable amplitudes

    @property
    def knocks(self) -> int:
        return len(self.target)

    @property
    def trained_for(self) -> str:
        return zone_model.feature_text(self.feature, self.feature_samples)


def load_eval(path: Path) -> Dataset:
    """Read one evaluation file. ValueError if it cannot be used."""
    path = Path(path)
    name = path.name
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as err:
        raise ValueError(f"{name}: not a JSON file ({err})") from None
    if not isinstance(data, dict) or not isinstance(data.get("trials"), list):
        raise ValueError(f"{name}: not an evaluation file (no trials)")
    settings = data.get("settings")
    gains = settings.get("gains") if isinstance(settings, dict) else None
    if not isinstance(gains, list) or len(gains) != ZONES:
        raise ValueError(f"{name}: the file has no settings line with nine gains, so the gains cannot be removed")
    x, gained, target, board, skipped = [], [], [], [], 0
    for trial in data["trials"]:
        if not isinstance(trial, dict):
            skipped += 1
            continue
        amplitudes = trial.get("amplitudes_mg")
        zone = trial.get("target")
        row = zone_model.features(amplitudes, gains)
        if row is None or not isinstance(zone, int) or not 0 <= zone < ZONES:
            skipped += 1
            continue
        x.append(row)
        gained.append([float(a) for a in amplitudes])
        target.append(zone)
        board.append(trial.get("predicted"))
    gained_array = np.asarray(gained, dtype=float).reshape(-1, ZONES)
    return Dataset(
        name=name,
        feature=settings.get("feature") or zone_model.DEFAULT_FEATURE,
        feature_samples=settings.get("feature_samples"),
        x=np.asarray(x, dtype=float).reshape(-1, ZONES),
        gained=gained_array,
        raw=gained_array / np.asarray(gains, dtype=float),
        target=np.asarray(target, dtype=int),
        board=tuple(board),
        skipped=skipped,
    )


def pool(datasets: Sequence[Dataset], name: str = "all files") -> Dataset:
    first = datasets[0]
    return Dataset(
        name=name,
        feature=first.feature,
        feature_samples=first.feature_samples,
        x=np.concatenate([d.x for d in datasets]),
        gained=np.concatenate([d.gained for d in datasets]),
        raw=np.concatenate([d.raw for d in datasets]),
        target=np.concatenate([d.target for d in datasets]),
        board=tuple(b for d in datasets for b in d.board),
        skipped=sum(d.skipped for d in datasets),
    )


# --------------------------------------------------------------------------
# Fitting
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Fit:
    """Standardisation and multinomial logistic regression, as plain arrays.
    A zone without a training knock has probability 0."""

    mean: np.ndarray
    scale: np.ndarray
    weights: np.ndarray  # (9, 9), rows = zones
    biases: np.ndarray  # (9,); -inf for a zone that was not in the training data

    def probabilities(self, x: np.ndarray) -> np.ndarray:
        logits = ((x - self.mean) / self.scale) @ self.weights.T + self.biases
        logits = logits - logits.max(axis=1, keepdims=True)
        p = np.exp(logits)
        return p / p.sum(axis=1, keepdims=True)


def fit(x: np.ndarray, target: np.ndarray) -> Fit:
    """Standardise, then multinomial logistic regression with scikit-learn's
    default regularisation (L2, C = 1)."""
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler

    if len(set(target.tolist())) < 2:
        raise ValueError("knocks of at least two zones are needed to train")
    scaler = StandardScaler().fit(x)
    model = LogisticRegression(max_iter=2000).fit(scaler.transform(x), target)
    weights = np.zeros((ZONES, ZONES))
    biases = np.full(ZONES, -np.inf)
    if len(model.classes_) == 2:  # scikit-learn then keeps one row, for the second class
        rows, offsets = np.vstack([-model.coef_[0] / 2, model.coef_[0] / 2]), [-model.intercept_[0] / 2, model.intercept_[0] / 2]
    else:
        rows, offsets = model.coef_, model.intercept_
    for k, zone in enumerate(model.classes_):
        weights[zone], biases[zone] = rows[k], offsets[k]
    return Fit(scaler.mean_, scaler.scale_, weights, biases)


def leave_one_out(data: Dataset) -> np.ndarray:
    """Probabilities (knocks, 9): each knock from a model trained on all the
    other knocks of `data`."""
    out = np.zeros((data.knocks, ZONES))
    keep = np.ones(data.knocks, dtype=bool)
    for i in range(data.knocks):
        keep[i] = False
        out[i] = fit(data.x[keep], data.target[keep]).probabilities(data.x[i : i + 1])[0]
        keep[i] = True
    return out


# --------------------------------------------------------------------------
# Counting
# --------------------------------------------------------------------------


def tally(data: Dataset, probabilities: np.ndarray, uncertain_below: float) -> dict:
    """Correct answers of every rule on `data`, as plain numbers."""
    best = probabilities.argmax(axis=1)
    sure = probabilities.max(axis=1) >= uncertain_below
    right = best == data.target
    return {
        "knocks": data.knocks,
        "board": {
            "correct": sum(1 for b, t in zip(data.board, data.target) if b == t),
            "uncertain": sum(1 for b in data.board if b is None),
        },
        "largest_sensor_board_gains": int((data.gained.argmax(axis=1) == data.target).sum()),
        "largest_sensor_no_gains": int((data.raw.argmax(axis=1) == data.target).sum()),
        "classifier": int(right.sum()),
        "classifier_with_threshold": {
            "correct": int((right & sure).sum()),
            "uncertain": int((~sure).sum()),
            "wrong": int((~right & sure).sum()),
        },
    }


HEADER = (
    "                                                  correct, of the knocks in the row",
    "                                           board's HIT   largest sensor     classifier   classifier with ?",
    "                                   knocks  (its ?)       gains on / off     (no ?)       correct / ? / wrong",
)


def format_row(label: str, counts: dict) -> str:
    board = f"{counts['board']['correct']} ({counts['board']['uncertain']})"
    plain = f"{counts['largest_sensor_board_gains']} / {counts['largest_sensor_no_gains']}"
    held = counts["classifier_with_threshold"]
    with_threshold = f"{held['correct']} / {held['uncertain']} / {held['wrong']}"
    return f"{label:<34} {counts['knocks']:>6}  {board:<13} {plain:<18} {counts['classifier']:<12} {with_threshold}"


# --------------------------------------------------------------------------
# The whole training
# --------------------------------------------------------------------------


def train(datasets: Sequence[Dataset], uncertain_below: float, out: TextIO) -> zone_model.ZoneModel:
    """Print the cross-validation of the method on `datasets` and return the
    model trained on all of them. ValueError if they cannot be used."""
    if not datasets:
        raise ValueError("no evaluation file given")
    names = [d.name for d in datasets]
    if len(set(names)) != len(names):
        raise ValueError("two files have the same name; the model stores names without their directory")
    kinds = sorted({d.trained_for for d in datasets})
    if len(kinds) > 1:
        detail = "; ".join(f"{d.name}: {d.trained_for}" for d in datasets)
        raise ValueError(f"the files hold different amplitudes and cannot be mixed ({detail})")
    everything = pool(datasets)
    per_zone = [int((everything.target == z).sum()) for z in range(ZONES)]
    empty = [z for z in range(ZONES) if per_zone[z] == 0]
    if empty:
        raise ValueError(f"no usable knock for zone(s) {', '.join(map(str, empty))}: every zone needs knocks")
    for data in datasets:
        if data.knocks and len(set(data.target.tolist())) < ZONES:
            print(f"note: {data.name} does not hold knocks of every zone", file=out)

    print(f"amplitude: {kinds[0]};  {everything.knocks} knocks in {len(datasets)} file(s);  "
          f"{everything.skipped} trial(s) without nine usable amplitudes left out", file=out)  # fmt: skip
    print(f"knocks per zone 0..8: {' '.join(map(str, per_zone))}", file=out)
    print(f"classifier with ?: not sure when the largest probability is below {uncertain_below:g}", file=out)
    print("", file=out)
    print("\n".join(HEADER), file=out)

    cross: dict = {"uncertain_below": uncertain_below, "leave_one_out": [], "leave_one_file_out": []}
    inside = [d for d in datasets if d.knocks > 1 and len(set(d.target.tolist())) > 1]
    for data in inside + ([everything] if len(datasets) > 1 else []):
        counts = tally(data, leave_one_out(data), uncertain_below)
        cross["leave_one_out"].append({"file": data.name, **counts})
        print(format_row(f"leave-one-out, {_short(data.name)}", counts), file=out)
    if len(datasets) > 1:
        for i, test in enumerate(datasets):
            rest = pool([d for k, d in enumerate(datasets) if k != i])
            if not test.knocks or len(set(rest.target.tolist())) < 2:
                continue
            counts = tally(test, fit(rest.x, rest.target).probabilities(test.x), uncertain_below)
            cross["leave_one_file_out"].append({"test_file": test.name, **counts})
            print(format_row(f"others -> {_short(test.name)}", counts), file=out)
    else:
        print("(one file: no leave-one-file-out; that needs two files or more)", file=out)

    final = fit(everything.x, everything.target)
    return zone_model.ZoneModel(
        feature=everything.feature,
        feature_samples=everything.feature_samples,
        mean=tuple(float(v) for v in final.mean),
        scale=tuple(float(v) for v in final.scale),
        weights=tuple(tuple(float(v) for v in row) for row in final.weights),
        biases=tuple(float(v) for v in final.biases),
        uncertain_below=uncertain_below,
        training_files=tuple(names),
        knocks_per_zone=tuple(per_zone),
        cross_validation=cross,
    )


def _short(name: str) -> str:
    """A file name that fits the first column of the table."""
    for ending in ("_eval.json", "_score.json", ".json"):
        if name.endswith(ending):
            return name[: -len(ending)]
    return name


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------


def _share(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        value = -1.0
    if not 0.0 <= value <= 1.0:
        raise argparse.ArgumentTypeError("expected a probability between 0 and 1, e.g. 0.4")
    return value


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Train the zone classifier from evaluation files of evaluate.py.")
    p.add_argument("files", nargs="+", type=Path, metavar="EVAL.json", help="evaluation files (all of the same amplitude: peak or early RMS)")
    p.add_argument("--out", type=Path, required=True, metavar="MODEL.json", help="the model file to write, e.g. ../data/live/zone_model.json")
    p.add_argument(
        "--uncertain-below", type=_share, default=zone_model.DEFAULT_UNCERTAIN_BELOW, metavar="P",
        help=f"answer ? when the largest probability is below P (default {zone_model.DEFAULT_UNCERTAIN_BELOW:g}; 0 = never)",
    )  # fmt: skip
    return p


def main(argv: Sequence[str] | None = None, out: TextIO | None = None) -> int:
    args = build_parser().parse_args(argv)
    out = out if out is not None else sys.stdout
    try:
        model = train([load_eval(path) for path in args.files], args.uncertain_below, out)
        path = zone_model.save(model, args.out)
    except (ValueError, OSError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    print("", file=out)
    print(f"model: {path}  (trained on all {sum(model.knocks_per_zone)} knocks)", file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
