"""Tests for live/train_zones.py: reading evaluation files, the fit against
scikit-learn's own prediction, the command line, and the committed session of
16 December 2026 (the only real file in the repository)."""

from __future__ import annotations

import io
import json
import random
from pathlib import Path

import numpy as np
import pytest

import train_zones
import zone_model
from test_zone_model import GAINS, ONES, WEAK_SENSOR, eval_dict, knock_amplitudes, write_eval

REAL = Path(__file__).resolve().parents[2] / "docs" / "app" / "results" / "2026-12-16_152935_eval.json"


def _row(text: str, label: str) -> list[str]:
    (line,) = [line for line in text.splitlines() if line.startswith(label)]
    return line[len(label) :].split()


# ---------------------------------------------------------------- reading


def test_load_eval_removes_the_gains_and_skips_unusable_trials(tmp_path):
    data = eval_dict(per_zone=2, seed=4)
    data["trials"][0]["amplitudes_mg"] = None  # the FEAT line never came
    data["trials"][1]["amplitudes_mg"][2] = None  # a NaN, as evaluate.py writes it
    data["trials"][2]["amplitudes_mg"][5] = 0.0
    data["trials"][3]["target"] = 9
    path = tmp_path / "a_eval.json"
    path.write_text(json.dumps(data))
    loaded = train_zones.load_eval(path)
    assert (loaded.name, loaded.knocks, loaded.skipped, loaded.trained_for) == ("a_eval.json", 14, 4, "peak")
    assert loaded.x.shape == loaded.gained.shape == loaded.raw.shape == (14, 9)
    assert loaded.raw[0] == pytest.approx(loaded.gained[0] / np.asarray(GAINS))
    assert loaded.x[0] == pytest.approx(np.log(loaded.raw[0] / loaded.raw[0].sum()))
    assert loaded.target.tolist() == [t["target"] for t in data["trials"][4:]]
    assert list(loaded.board) == [t["predicted"] for t in data["trials"][4:]]


def test_load_eval_treats_a_file_without_feature_as_peak(tmp_path):
    old = write_eval(tmp_path / "old_eval.json", per_zone=1, feature=None)
    assert train_zones.load_eval(old).trained_for == "peak"
    data = eval_dict(per_zone=1)
    del data["settings"]["feature"], data["settings"]["feature_samples"]  # written before 17 December 2026
    (tmp_path / "older_eval.json").write_text(json.dumps(data))
    assert train_zones.load_eval(tmp_path / "older_eval.json").trained_for == "peak"
    early = write_eval(tmp_path / "early_eval.json", per_zone=1, gains=ONES, feature="early_rms", samples=4)
    assert train_zones.load_eval(early).trained_for == "early_rms samples=4"


def test_load_eval_refuses_other_files(tmp_path):
    path = tmp_path / "x.json"
    for content, message in (
        ("not json", "not a JSON file"),
        ("[1]", "not an evaluation file"),
        (json.dumps({"trials": [], "settings": None}), "the file has no settings line with nine gains"),
        (json.dumps({"trials": [], "settings": {"gains": [1.0]}}), "the file has no settings line with nine gains"),
    ):
        path.write_text(content)
        with pytest.raises(ValueError, match=f"x.json: {message}"):
            train_zones.load_eval(path)


# ---------------------------------------------------------------- the fit


def test_the_saved_model_predicts_as_scikit_learn_does(tmp_path):
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    data = train_zones.load_eval(write_eval(tmp_path / "a_eval.json", per_zone=8, seed=2))
    reference = make_pipeline(StandardScaler(), LogisticRegression(max_iter=2000)).fit(data.x, data.target)
    model = train_zones.train([data], 0.4, io.StringIO())
    saved = zone_model.load(zone_model.save(model, tmp_path / "m.json"))
    rng = random.Random(11)
    for zone in range(9):
        amplitudes = knock_amplitudes(zone, rng)
        expected = reference.predict_proba(zone_model.features(amplitudes, GAINS).reshape(1, -1))[0]
        assert saved.predict(amplitudes, GAINS).probabilities == pytest.approx(expected, abs=1e-9)
    fitted = train_zones.fit(data.x, data.target)
    assert fitted.probabilities(data.x) == pytest.approx(reference.predict_proba(data.x), abs=1e-9)


def test_fit_with_a_zone_missing_gives_it_no_probability():
    data = eval_dict(per_zone=4, seed=3)
    rows = [t for t in data["trials"] if t["target"] != 5]
    x = np.asarray([zone_model.features(t["amplitudes_mg"], GAINS) for t in rows])
    target = np.asarray([t["target"] for t in rows])
    p = train_zones.fit(x, target).probabilities(x)
    assert p[:, 5].max() == 0.0 and p.sum(axis=1) == pytest.approx(1.0)
    two = target < 2  # two zones: scikit-learn keeps a single row of weights
    p = train_zones.fit(x[two], target[two]).probabilities(x[two])
    assert (p.argmax(axis=1) == target[two]).all() and p[:, 2:].max() == 0.0
    with pytest.raises(ValueError, match="at least two zones"):
        train_zones.fit(x[target == 0], target[target == 0])


# ---------------------------------------------------------------- command line


def test_cli_one_file(tmp_path, capsys):
    source = write_eval(tmp_path / "2026-01-01_100000_eval.json", per_zone=6)
    out, model_path = io.StringIO(), tmp_path / "models" / "zone_model.json"
    assert train_zones.main([str(source), "--out", str(model_path)], out=out) == 0
    text = out.getvalue()
    assert "amplitude: peak;  54 knocks in 1 file(s);  0 trial(s) without nine usable amplitudes left out" in text
    assert "knocks per zone 0..8: 6 6 6 6 6 6 6 6 6" in text and "below 0.4" in text
    assert "no leave-one-file-out" in text and "others ->" not in text
    # knocks, board (its ?), largest sensor gains on / off, classifier, with ?: correct / ? / wrong
    row = _row(text, "leave-one-out, 2026-01-01_100000")
    assert row[0] == "54" and row[1:3] == ["48", "(0)"] and row[3:6] == ["48", "/", "48"]
    assert int(row[6]) >= 52  # the six knocks in zone 3 are beyond the plain rule, not beyond the classifier
    correct, unsure, wrong = int(row[7]), int(row[9]), int(row[11])
    assert correct + unsure + wrong == 54 and correct <= int(row[6])
    assert f"model: {model_path}  (trained on all 54 knocks)" in text
    model = zone_model.load(model_path)
    assert model.training_files == ("2026-01-01_100000_eval.json",) and model.knocks_per_zone == (6,) * 9
    stored = model.cross_validation["leave_one_out"][0]
    assert stored["file"] == "2026-01-01_100000_eval.json" and stored["classifier"] == int(row[6])
    assert stored["classifier_with_threshold"] == {"correct": correct, "uncertain": unsure, "wrong": wrong}
    assert stored["largest_sensor_board_gains"] == 48 and model.cross_validation["leave_one_file_out"] == []
    assert capsys.readouterr().err == ""


def test_cli_two_files_adds_leave_one_file_out_and_takes_the_threshold(tmp_path):
    a = write_eval(tmp_path / "a_eval.json", per_zone=5, seed=1)
    b = write_eval(tmp_path / "b_eval.json", per_zone=5, seed=2, gains=ONES)  # another day, other gains
    out, model_path = io.StringIO(), tmp_path / "m.json"
    assert train_zones.main([str(a), str(b), "--out", str(model_path), "--uncertain-below", "0.6"], out=out) == 0
    text = out.getvalue()
    assert "90 knocks in 2 file(s)" in text and "below 0.6" in text
    for label in ("leave-one-out, a ", "leave-one-out, b ", "others -> a ", "others -> b "):
        assert _row(text, label)[0] == "45", label
    assert _row(text, "leave-one-out, all files")[0] == "90"
    assert int(_row(text, "others -> b ")[6]) >= 43  # trained with gains on the board, tested without
    model = zone_model.load(model_path)
    assert model.uncertain_below == 0.6 and model.training_files == ("a_eval.json", "b_eval.json")
    cross = model.cross_validation
    assert [r["file"] for r in cross["leave_one_out"]] == ["a_eval.json", "b_eval.json", "all files"]
    assert [r["test_file"] for r in cross["leave_one_file_out"]] == ["a_eval.json", "b_eval.json"]
    assert cross["uncertain_below"] == 0.6 and model.knocks_per_zone == (10,) * 9


def test_cli_skips_trials_without_amplitudes(tmp_path):
    data = eval_dict(per_zone=4)
    data["trials"][0]["amplitudes_mg"] = None
    data["trials"][5]["amplitudes_mg"][WEAK_SENSOR] = None
    path = tmp_path / "a_eval.json"
    path.write_text(json.dumps(data))
    out = io.StringIO()
    assert train_zones.main([str(path), "--out", str(tmp_path / "m.json")], out=out) == 0
    assert "34 knocks in 1 file(s);  2 trial(s) without nine usable amplitudes left out" in out.getvalue()
    assert zone_model.load(tmp_path / "m.json").knocks_per_zone == (3, 3, 4, 4, 4, 4, 4, 4, 4)


def test_cli_refuses(tmp_path, capsys):
    peak = write_eval(tmp_path / "peak_eval.json", per_zone=2)
    early = write_eval(tmp_path / "early_eval.json", per_zone=2, gains=ONES, feature="early_rms", samples=4)
    out, model_path = io.StringIO(), tmp_path / "m.json"

    assert train_zones.main([str(peak), str(early), "--out", str(model_path)], out=out) == 2
    err = capsys.readouterr().err
    assert "different amplitudes and cannot be mixed" in err
    assert "peak_eval.json: peak" in err and "early_eval.json: early_rms samples=4" in err

    data = eval_dict(per_zone=2)
    data["trials"] = [t for t in data["trials"] if t["target"] != 7]
    (tmp_path / "gap_eval.json").write_text(json.dumps(data))
    assert train_zones.main([str(tmp_path / "gap_eval.json"), "--out", str(model_path)], out=out) == 2
    assert "no usable knock for zone(s) 7" in capsys.readouterr().err

    (tmp_path / "sub").mkdir()
    twin = write_eval(tmp_path / "sub" / "peak_eval.json", per_zone=2, seed=9)
    assert train_zones.main([str(peak), str(twin), "--out", str(model_path)], out=out) == 2
    assert "same name" in capsys.readouterr().err

    assert train_zones.main([str(tmp_path / "missing.json"), "--out", str(model_path)], out=out) == 2
    assert "error:" in capsys.readouterr().err
    assert not model_path.exists()
    for bad in ("1.5", "-0.1", "x"):
        with pytest.raises(SystemExit):
            train_zones.main([str(peak), "--out", str(model_path), "--uncertain-below", bad], out=out)
    with pytest.raises(SystemExit):  # --out is required
        train_zones.main([str(peak)], out=out)


# ---------------------------------------------------------------- the committed session


def test_the_session_of_16_december(tmp_path):
    """Leave-one-out on the 90 knocks of docs/app/results: the numbers of
    docs/app/benchmark1.md, "Variant: trained zone classifier"."""
    out = io.StringIO()
    assert train_zones.main([str(REAL), "--out", str(tmp_path / "m.json")], out=out) == 0
    text = out.getvalue()
    assert "amplitude: peak;  90 knocks in 1 file(s);  0 trial(s)" in text  # no `feature=` in this file: the peak
    row = _row(text, "leave-one-out, 2026-12-16_152935")
    assert row[:6] == ["90", "84", "(4)", "86", "/", "87"]  # the board with its guard; the largest sensor, gains on / off
    assert row[6] == "90" and row[7:] == ["90", "/", "0", "/", "0"]  # the classifier, without and with `?`
    model = zone_model.load(tmp_path / "m.json")
    assert model.training_files == ("2026-12-16_152935_eval.json",) and model.knocks_per_zone == (10,) * 9
    trials = json.loads(REAL.read_text())["trials"]
    gains = json.loads(REAL.read_text())["settings"]["gains"]
    assert sum(model.predict(t["amplitudes_mg"], gains).zone == t["target"] for t in trials) == 90
