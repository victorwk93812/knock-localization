"""Tests for live/zone_model.py: the features, the prediction, the cases in
which a model must not answer, and its JSON file. Synthetic knocks only.

The helpers at the top make a plate on which the plain rule fails by design
(sensor I3 reads low, so a knock in zone 3 looks largest on I2); the other
zone tests use them too."""

from __future__ import annotations

import json
import math
import random
from pathlib import Path

import numpy as np
import pytest

import protocol
import sources
import train_zones
import zone_model
from protocol import Settings

GAINS = (1.089, 1.078, 1.125, 0.980, 1.005, 0.996, 0.878, 0.955, 1.212)
ONES = (1.0,) * 9
#: Sensor I3 of the made-up plate reads this share of the true amplitude.
WEAK_SENSOR, WEAK = 3, 0.35

PEAK = Settings("0.2.0", 300.0, 1.05, GAINS, feature="peak")
OLD = Settings("0.1.0", 300.0, 1.05, GAINS)  # firmware without `feature=`: the peak
EARLY = Settings("0.2.0", 300.0, 1.10, ONES, feature="early_rms", feature_samples=4)


def knock_amplitudes(zone: int, rng: random.Random, gains=GAINS) -> list[float]:
    """What the board would send for a knock near the centre of `zone`."""
    x, y = protocol.zone_centre_cm(zone)
    raw = sources.sim_amplitudes((x + rng.uniform(-1.5, 1.5), y + rng.uniform(-1.0, 1.0)), rng)
    raw[WEAK_SENSOR] *= WEAK
    return [round(a * g, 1) for a, g in zip(raw, gains)]


def largest(amplitudes) -> int:
    return max(range(9), key=lambda i: amplitudes[i])


def eval_dict(per_zone: int = 6, seed: int = 1, gains=GAINS, feature: str | None = "peak", samples: int | None = None) -> dict:
    """The parts of an evaluation file that the training reads."""
    rng = random.Random(seed)
    trials = []
    for zone in [z for z in range(9) for _ in range(per_zone)]:
        amplitudes = knock_amplitudes(zone, rng, gains)
        trials.append({"target": zone, "predicted": largest(amplitudes), "n": len(trials) + 1, "amplitudes_mg": amplitudes, "saturated": []})
    settings = {"version": "0.2.0", "thr_mg": 300.0, "ratio": 1.05, "gains": list(gains), "feature": feature, "feature_samples": samples}
    return {"kind": "knock_live evaluation", "format": 1, "settings": settings, "trials": trials}


def write_eval(path: Path, **kwargs) -> Path:
    path.write_text(json.dumps(eval_dict(**kwargs)), encoding="utf-8")
    return path


def trained(tmp_path: Path, name: str = "zone_model.json", **kwargs) -> Path:
    """Train on one synthetic file; returns the model file."""
    source = write_eval(tmp_path / f"{Path(name).stem}_train_eval.json", **kwargs)
    out = tmp_path / name
    assert train_zones.main([str(source), "--out", str(out)], out=open(tmp_path / "train.txt", "w")) == 0
    return out


@pytest.fixture(scope="module")
def model(tmp_path_factory) -> zone_model.ZoneModel:
    return zone_model.load(trained(tmp_path_factory.mktemp("model")))


# ---------------------------------------------------------------- features


def test_features_are_log_shares_with_the_gains_removed():
    rng = random.Random(3)
    raw = [rng.uniform(100.0, 3000.0) for _ in range(9)]
    x = zone_model.features(raw, ONES)
    assert x.shape == (9,) and np.exp(x).sum() == pytest.approx(1.0)
    assert x == pytest.approx([math.log(a / sum(raw)) for a in raw])
    # The same knock through a board with gains gives the same features,
    gained = [a * g for a, g in zip(raw, GAINS)]
    assert zone_model.features(gained, GAINS) == pytest.approx(x)
    # and so does a harder knock (every amplitude doubled).
    assert zone_model.features([2 * a for a in raw], ONES) == pytest.approx(x)


@pytest.mark.parametrize("bad", [math.nan, math.inf, 0.0, -5.0, None])
def test_no_features_when_a_sensor_has_no_usable_value(bad):
    amplitudes = [500.0] * 9
    amplitudes[6] = bad
    assert zone_model.features(amplitudes, ONES) is None
    assert zone_model.missing_sensors(amplitudes) == [6]


def test_no_features_for_a_wrong_shape_or_bad_gains():
    good = [500.0] * 9
    assert zone_model.features(None, ONES) is None and zone_model.features(good[:8], ONES) is None
    assert zone_model.features(good, ()) is None and zone_model.features(good, (0.0,) + ONES[1:]) is None
    assert zone_model.features(good, ONES) is not None and zone_model.missing_sensors(good) == []
    assert zone_model.missing_sensors(None) == list(range(9))


# ---------------------------------------------------------------- prediction


def test_the_classifier_finds_the_zone_where_the_largest_sensor_does_not(model):
    rng = random.Random(99)  # knocks the model has not seen
    right = plain = 0
    for zone in [z for z in range(9) for _ in range(20)]:
        amplitudes = knock_amplitudes(zone, rng)
        said = model.predict(amplitudes, GAINS)
        assert len(said.probabilities) == 9 and sum(said.probabilities) == pytest.approx(1.0)
        assert said.best == said.ranking()[0] and (said.zone is None or said.zone == said.best)
        right += said.best == zone
        plain += largest(amplitudes) == zone
    assert plain <= 165  # the 20 knocks in zone 3 look largest on another sensor
    assert right >= 176


def test_a_model_does_not_depend_on_the_gains_on_the_board(model):
    rng = random.Random(5)
    for zone in range(9):
        with_gains = knock_amplitudes(zone, rng)
        without = [a / g for a, g in zip(with_gains, GAINS)]
        a, b = model.predict(with_gains, GAINS), model.predict(without, ONES)
        assert a.zone == b.zone and a.probabilities == pytest.approx(b.probabilities)


def test_uncertain_threshold(model):
    amplitudes = knock_amplitudes(4, random.Random(8))
    sure = model.predict(amplitudes, GAINS)
    top = max(sure.probabilities)
    assert sure.zone == 4 and top >= model.uncertain_below
    import dataclasses

    strict = dataclasses.replace(model, uncertain_below=min(1.0, top + 0.01))
    unsure = strict.predict(amplitudes, GAINS)
    assert unsure.zone is None and unsure.best == 4 and unsure.probabilities == pytest.approx(sure.probabilities)
    exact = dataclasses.replace(model, uncertain_below=top)  # at the threshold: an answer
    assert exact.predict(amplitudes, GAINS).zone == 4
    never = dataclasses.replace(model, uncertain_below=0.0)
    flat = [500.0 * g for g in GAINS]  # the same on every sensor: nothing to go on
    assert never.predict(flat, GAINS).zone is not None
    assert dataclasses.replace(model, uncertain_below=1.0).predict(flat, GAINS).zone is None


# ---------------------------------------------------------------- refusals and fallback


def test_a_model_is_off_without_the_settings_line(model):
    reason = model.why_off(None)
    assert "no settings line" in reason and "gains" in reason
    answer = model.classify(knock_amplitudes(2, random.Random(1)), 7, None)
    assert (answer.zone, answer.by_classifier, answer.prediction, answer.note) == (7, False, None, reason)
    assert model.classify(None, None, None).zone is None  # the board's `?` stays a `?`
    no_gains = Settings("0.2.0", 300.0, 1.05, (), feature="peak")
    assert "no gains" in model.why_off(no_gains)
    assert not model.classify([500.0] * 9, 1, no_gains).by_classifier


def test_a_model_is_off_on_another_feature(model, tmp_path):
    assert model.trained_for == "peak"
    assert model.why_off(PEAK) is None and model.why_off(OLD) is None  # no `feature=`: old firmware, the peak
    reason = model.why_off(EARLY)
    assert reason == "the model was trained on peak, the board sends early_rms samples=4"
    answer = model.classify(knock_amplitudes(2, random.Random(1), ONES), 5, EARLY)
    assert (answer.zone, answer.by_classifier, answer.note) == (5, False, reason)

    early = zone_model.load(trained(tmp_path, "early.json", gains=ONES, feature="early_rms", samples=4))
    assert early.trained_for == "early_rms samples=4" and early.why_off(EARLY) is None
    assert "trained on early_rms samples=4, the board sends peak" in early.why_off(PEAK)
    other_window = Settings("0.2.0", 300.0, 1.10, ONES, feature="early_rms", feature_samples=8)
    assert "the board sends early_rms samples=8" in early.why_off(other_window)


def test_a_knock_with_a_missing_sensor_keeps_the_boards_answer(model):
    amplitudes = knock_amplitudes(0, random.Random(4))
    assert model.classify(amplitudes, 1, PEAK).by_classifier
    for bad in (math.nan, 0.0):
        broken = list(amplitudes)
        broken[6] = bad
        answer = model.classify(broken, 1, PEAK)
        assert (answer.zone, answer.by_classifier, answer.prediction) == (1, False, None)
        assert answer.note == "no usable amplitude on I6"
        assert model.predict(broken, GAINS) is None
    answer = model.classify(None, None, PEAK)  # the FEAT line never came
    assert (answer.zone, answer.by_classifier, answer.note) == (None, False, "no FEAT line for this knock")


def test_classifier_answer_replaces_the_boards(model):
    amplitudes = knock_amplitudes(WEAK_SENSOR, random.Random(6))
    board = largest(amplitudes)
    assert board != WEAK_SENSOR
    answer = model.classify(amplitudes, board, PEAK)
    assert answer.by_classifier and answer.zone == WEAK_SENSOR and answer.note == ""
    assert answer.prediction.zone == WEAK_SENSOR


# ---------------------------------------------------------------- the file


def test_save_and_load_round_trip(model, tmp_path):
    path = zone_model.save(model, tmp_path / "sub" / "copy.json")
    again = zone_model.load(path)
    assert again == model and again.name == "copy.json"
    assert again.cross_validation == model.cross_validation and again.training_files == model.training_files
    amplitudes = knock_amplitudes(7, random.Random(2))
    assert again.predict(amplitudes, GAINS) == model.predict(amplitudes, GAINS)
    assert "copy.json" in again.describe() and "peak" in again.describe() and "40 %" in again.describe()


def test_the_file_is_plain_json_with_what_the_brief_asks_for(tmp_path):
    path = trained(tmp_path)
    text = path.read_text(encoding="utf-8")
    data = json.loads(text, parse_constant=lambda name: pytest.fail(f"{name} in the model file"))
    assert data["kind"] == "knock_live zone model" and data["format"] == 1
    assert (data["feature"], data["feature_samples"], data["uncertain_below"]) == ("peak", None, 0.4)
    assert len(data["mean"]) == len(data["scale"]) == len(data["biases"]) == 9
    assert np.asarray(data["weights_rows_zones_columns_sensors"]).shape == (9, 9)
    assert data["knocks_per_zone"] == [6] * 9
    assert data["cross_validation"]["leave_one_out"][0]["knocks"] == 54
    # Names of the training files only, never where they were.
    assert data["training_files"] == ["zone_model_train_eval.json"]
    assert str(tmp_path) not in text


def test_training_file_names_lose_their_directory_on_load(model):
    data = model.to_dict()
    data["training_files"] = ["/somewhere/private/a_eval.json", "b_eval.json"]
    assert zone_model.from_dict(data).training_files == ("a_eval.json", "b_eval.json")


def test_load_refuses_what_is_not_a_model(model, tmp_path):
    def load(change) -> str:
        data = model.to_dict()
        change(data)
        path = tmp_path / "bad.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        with pytest.raises(ValueError) as err:
            zone_model.load(path)
        assert str(err.value).startswith("bad.json: ")
        return str(err.value)

    assert "not a zone model file" in load(lambda d: d.update(kind="knock_live evaluation"))
    assert "format 2" in load(lambda d: d.update(format=2))
    assert "damaged" in load(lambda d: d.pop("biases"))
    assert "9 x 9 weights" in load(lambda d: d["weights_rows_zones_columns_sensors"].pop())
    assert "9 means" in load(lambda d: d["mean"].pop())
    assert "positive" in load(lambda d: d["scale"].__setitem__(0, 0.0))
    assert "finite number" in load(lambda d: d["mean"].__setitem__(0, "x"))
    assert "between 0 and 1" in load(lambda d: d.update(uncertain_below=1.5))
    path = tmp_path / "text.json"
    path.write_text("not json", encoding="utf-8")
    with pytest.raises(ValueError, match="text.json"):
        zone_model.load(path)
    path.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(ValueError, match="not a zone model file"):
        zone_model.load(path)
    with pytest.raises(OSError):
        zone_model.load(tmp_path / "missing.json")
