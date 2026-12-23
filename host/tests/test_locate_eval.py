"""Splits, metrics and the whole pipeline of host/locate, on small SYNTHETIC
sets (they prove the code, not the method)."""

from __future__ import annotations

import io
import json

import numpy as np
import pytest

import evaluation
import knockset
import locate_cli
import locate_helpers as helpers
import methods
import metrics
import splits
import synthetic

# ---------------------------------------------------------------- splits


def check_folds(folds, rows):
    tested = np.concatenate([te for _, te in folds])
    assert sorted(tested.tolist()) == sorted(rows.tolist())  # every knock tested exactly once
    for train, test in folds:
        assert not set(train.tolist()) & set(test.tolist())
        assert set(train.tolist()) | set(test.tolist()) == set(rows.tolist())


def test_random_folds():
    rows = np.arange(10, 63)
    folds = splits.random_folds(rows, 5, seed=1)
    assert len(folds) == 5
    check_folds(folds, rows)
    again = splits.random_folds(rows, 5, seed=1)
    assert all(np.array_equal(a[1], b[1]) for a, b in zip(folds, again))
    other = splits.random_folds(rows, 5, seed=2)
    assert not all(np.array_equal(a[1], b[1]) for a, b in zip(folds, other))
    assert splits.random_folds(np.arange(3), 5) == []


def test_leave_points_out_has_no_point_in_both_parts():
    rng = np.random.default_rng(0)
    point = rng.integers(0, 35, 400)  # indexed by dataset row
    rows = np.flatnonzero(rng.random(400) < 0.7)  # the main set
    folds = splits.point_folds(rows, point, 5, seed=3)
    assert len(folds) == 5
    check_folds(folds, rows)
    for train, test in folds:
        assert not set(point[train].tolist()) & set(point[test].tolist())
        assert len(test) > 0 and len(train) > 0
    # Every point is held out in exactly one fold.
    held = [set(point[test].tolist()) for _, test in folds]
    assert sum(len(h) for h in held) == len(set(point[rows].tolist()))
    assert splits.point_folds(rows, np.zeros(400, int), 5) == []  # one point cannot be split


def test_person_and_set_folds():
    person = np.array(["A", "A", "B", "B", "B", "C"])
    sets = np.array(["main", "main", "main", "main", "soft", "pen"])
    main = np.flatnonzero(sets == "main")
    folds = splits.person_folds(main, person)
    assert [name for name, _ in folds] == ["A", "B"]
    assert folds[0][1][0].tolist() == [2, 3] and folds[0][1][1].tolist() == [0, 1]
    assert splits.person_folds(np.array([0, 1]), person) == []
    robust = splits.set_folds(sets, "main")
    assert [name for name, _ in robust] == ["pen", "soft"]
    assert robust[0][1][0].tolist() == [0, 1, 2, 3] and robust[0][1][1].tolist() == [5]
    assert splits.set_folds(sets, "absent") == []


# ---------------------------------------------------------------- metrics


def test_summary_statistics_and_the_no_estimate_share():
    truth = np.zeros((10, 2))
    estimate = np.column_stack([np.arange(10.0), np.zeros(10)])  # errors 0..9
    estimate[9] = np.nan
    result = metrics.summarize(estimate, truth)
    assert (result["knocks"], result["estimated"], result["no_estimate"]) == (10, 9, 1)
    assert result["no_estimate_share"] == pytest.approx(0.1)
    assert result["mean_cm"] == pytest.approx(4.0) and result["median_cm"] == pytest.approx(4.0)
    assert result["p90_cm"] == pytest.approx(np.percentile(np.arange(9.0), 90))
    # Errors below 5 cm along x stay in the centre cell: 5 of 9 estimates.
    assert result["zone_accuracy"] == pytest.approx(5 / 9)
    assert result["zone_accuracy_all"] == pytest.approx(5 / 10)
    nothing = metrics.summarize(np.full((3, 2), np.nan), np.zeros((3, 2)))
    assert nothing["no_estimate_share"] == 1.0 and np.isnan(nothing["mean_cm"])


def test_error_per_point():
    truth = np.array([[4.0, 0.0], [4.0, 0.0], [-8.0, 4.0], [-8.0, 4.0]])
    estimate = np.array([[5.0, 0.0], [6.0, 0.0], [np.nan, np.nan], [np.nan, np.nan]])
    rows = {(r["x_cm"], r["y_cm"]): r for r in metrics.per_point(estimate, truth)}
    assert rows[(4.0, 0.0)]["mean_cm"] == pytest.approx(1.5)
    assert rows[(4.0, 0.0)]["bias_x_cm"] == pytest.approx(1.5) and rows[(4.0, 0.0)]["knocks"] == 2
    assert rows[(-8.0, 4.0)]["no_estimate"] == 2 and np.isnan(rows[(-8.0, 4.0)]["mean_cm"])


# ---------------------------------------------------------------- pipeline


@pytest.fixture(scope="module")
def dataset(tmp_path_factory):
    root = tmp_path_factory.mktemp("sessions")
    return root, synthetic.write_preset(root, "small", seed=1)


class Spy(methods.Method):
    """Records what it is fitted on and asked about."""

    name = "spy"
    log: list[tuple[set, set]] = []

    def fit(self, train):
        self.seen = set(train.index.tolist())
        self.points = set(train.point.tolist())
        return self

    def predict(self, knocks):
        Spy.log.append((self.seen, set(knocks.index.tolist()), self.points, set(knocks.point.tolist())))
        return np.zeros((len(knocks), 2))


def test_no_method_is_fitted_on_a_knock_it_is_tested_on(dataset):
    knocks = knockset.load(dataset[1])
    Spy.log = []
    result = evaluation.run(knocks, evaluation.EvalConfig(folds=5), factory=lambda: [Spy()])
    names = set(result.results["splits"])
    assert {"random", "leave-points-out", "leave-person-out", "robust:soft", "robust:hard", "robust:pen", "robust:newperson"} == names
    assert len(Spy.log) == 5 + 5 + 2 + 4
    for seen, asked, _, _ in Spy.log:
        assert seen and asked and not seen & asked
    # Leave-points-out (the second five folds): no knock point in both parts.
    for _, _, train_points, test_points in Spy.log[5:10]:
        assert not train_points & test_points
    main = set(np.flatnonzero(knocks.set == "main").tolist())
    for seen, asked, _, _ in Spy.log[:12]:
        assert seen | asked <= main  # the first three splits stay inside the main set
    for seen, asked, _, _ in Spy.log[12:]:
        assert seen == main and not asked & main  # robustness: all of main, tested elsewhere
    assert result.tested["random"].sum() == len(main)


def test_tuned_values_do_not_depend_on_the_test_knocks(dataset):
    """Change the features and labels of the test knocks: nothing fitted moves."""
    knocks = knockset.load(dataset[1])
    table = helpers.table(knocks)
    rows = np.flatnonzero(knocks.set == "main")
    train_rows, test_rows = splits.point_folds(rows, knocks.point, 5, seed=0)[0]
    chosen = [methods.Centroid(), methods.AmplitudeModel(), methods.Tdoa(), methods.Regression("knn")]
    before = [m.fit(table.take(train_rows)).params() for m in chosen]
    table.xy_cm[test_rows] = 0.0
    table.features.amp[test_rows] *= 7.0
    table.features.onset_us[test_rows] += np.arange(4) * 300.0
    after = [m.fit(table.take(train_rows)).params() for m in chosen]
    assert before == after


def test_whole_pipeline_with_every_method(dataset):
    knocks = knockset.load(dataset[1][:2] + [dataset[1][3]])  # main (two people) and hard
    result = evaluation.run(knocks, evaluation.EvalConfig(folds=3, seed=2))
    results = result.results
    assert results["synthetic"] and "SYNTHETIC" in results["notice"]
    assert results["quantization_floor_cm"] == pytest.approx(3.23, abs=0.01)
    names = [m.name for m in methods.default_methods()]
    for split, entry in results["splits"].items():
        assert list(entry["methods"]) == names, split
        for name, m in entry["methods"].items():
            assert m["failures"] == [], (split, name)
            assert m["metrics"]["knocks"] == entry["test_knocks"]
            assert sum(p["knocks"] for p in m["per_point"]) == entry["test_knocks"]
    lpo = results["splits"]["leave-points-out"]["methods"]
    assert len(lpo["2a"]["per_point"]) == 35
    # On data made from the methods' own models, each rung beats the baseline.
    for name in ("2a", "2b", "2c", "2d-gp"):
        assert lpo[name]["metrics"]["median_cm"] < lpo["b1"]["metrics"]["median_cm"], name
    assert lpo["floor"]["metrics"]["zone_accuracy"] == 1.0
    # Hard knocks clip the near discs: flagged in the summary, still estimated.
    assert sum(results["feature_summary"]["piezo_clipped"]) > 0
    assert results["splits"]["robust:hard"]["methods"]["2d-knn"]["metrics"]["no_estimate"] == 0
    text = evaluation.markdown_tables(results)
    assert "SYNTHETIC" in text and "| 2d-mlp |" in text and "leave-points-out" in text


def test_a_failing_method_is_reported_not_fatal(dataset):
    class Broken(methods.Method):
        name = "broken"

        def fit(self, train):
            raise RuntimeError("no good")

    knocks = knockset.load(dataset[1][:2])
    result = evaluation.run(knocks, evaluation.EvalConfig(folds=3), factory=lambda: [Broken(), methods.Benchmark1()])
    entry = result.results["splits"]["random"]["methods"]["broken"]
    assert len(entry["failures"]) == 3 and "no good" in entry["failures"][0]["error"]
    assert entry["metrics"]["no_estimate_share"] == 1.0
    assert result.results["splits"]["random"]["methods"]["b1"]["metrics"]["no_estimate"] == 0
    assert "## Failures" in evaluation.markdown_tables(result.results)
    assert "robust" in result.results["skipped"]  # only the main set was loaded


def test_without_a_main_set_all_knocks_are_used_and_it_says_so(dataset):
    knocks = knockset.load(dataset[1][2:4])  # soft and hard only
    result = evaluation.run(knocks, evaluation.EvalConfig(folds=3, methods=("b1",)))
    assert any("no session has set 'main'" in note for note in result.results["notes"])
    assert result.tested["random"].all()
    assert list(result.results["splits"]["random"]["methods"]) == ["b1"]
    assert "leave-person-out" in result.results["skipped"]


def test_command_line_from_sessions_to_all_outputs(tmp_path):
    out = io.StringIO()
    assert locate_cli.main(["synth", "--preset", "small", "--out", str(tmp_path / "in")], out=out) == 0
    assert "SYNTHETIC" in out.getvalue()
    run = tmp_path / "run"
    out = io.StringIO()
    sessions = [str(tmp_path / "in" / name) for name in ("synthetic-1_main", "synthetic-2_main", "synthetic-3_soft")]
    code = locate_cli.main(
        ["evaluate", *sessions, "--out", str(run), "--folds", "3", "--methods", "floor,b1,2a,2c,2d-knn"],
        out=out,
    )
    assert code == 0
    assert "SYNTHETIC DATA" in out.getvalue() and "| 2c |" in out.getvalue()

    def reject_constant(name):
        raise AssertionError(f"{name} in results.json: not strict JSON")

    results = json.loads((run / "results.json").read_text(), parse_constant=reject_constant)
    assert results["synthetic"] is True and results["knocks"] == 175
    assert results["config"]["methods"] == ["floor", "b1", "2a", "2c", "2d-knn"]
    assert "SYNTHETIC" in (run / "results.md").read_text()
    splits_run = list(results["splits"])
    assert splits_run == ["random", "leave-points-out", "leave-person-out", "robust:soft"]
    for kind in ("heatmap", "cdf", "scatter"):
        files = sorted(run.glob(f"{kind}_*.png"))
        assert len(files) == len(splits_run), kind
        assert all(f.stat().st_size > 5000 and f.read_bytes()[:4] == b"\x89PNG" for f in files)
    with np.load(run / "predictions.npz") as npz:
        assert npz["xy_cm"].shape == (175, 2)
        assert npz["xy/leave-points-out/2c"].shape == (175, 2)
        tested = npz["tested/leave-points-out"]
        assert np.isfinite(npz["xy/leave-points-out/2c"][tested]).all()
        assert np.isnan(npz["xy/leave-points-out/2c"][~tested]).all()


def test_command_line_features_and_errors(tmp_path, capsys):
    session = helpers.session(tmp_path, name="one_main", knocks_per_point=1)
    out = io.StringIO()
    target = tmp_path / "f" / "features.npz"
    code = locate_cli.main(
        ["features", str(session), "--out", str(target), "--band", "2000", "8000", "--gains", "1,1,1,1,2,1,1,1,1"], out=out
    )
    assert code == 0 and '"knocks": 35' in out.getvalue()
    with np.load(target) as npz:
        assert npz["amp"].shape == (35, 9) and npz["onset_us"].shape == (35, 4) and npz["xy_cm"].shape == (35, 2)
    assert locate_cli.main(["evaluate", str(tmp_path / "missing"), "--out", str(tmp_path / "x")], out=out) == 2
    assert locate_cli.main(["evaluate", str(session), "--out", str(tmp_path / "x"), "--methods", "2z"], out=out) == 2
    assert "unknown method" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        locate_cli.main(["features", str(session), "--out", str(target), "--gains", "1,2"], out=out)


def test_results_carry_the_origin_of_every_session(tmp_path):
    real = helpers.with_origin(helpers.session(tmp_path, name="a_main", knocks_per_point=1), source="/dev/ttyACM0", person="A")
    sim = helpers.with_origin(helpers.session(tmp_path, name="b_main", knocks_per_point=1), source="simulation", person="A")
    unmarked = helpers.with_origin(helpers.session(tmp_path, name="c_main", knocks_per_point=1))
    cfg = evaluation.EvalConfig(folds=3, methods=("b1",))

    def results(*paths):
        return evaluation.run(knockset.load(paths), cfg).results

    alone = results(real)
    assert alone["synthetic"] is False and alone["notice"] == "" and alone["sessions"][0]["synthetic"] is False
    assert "SYNTHETIC" not in evaluation.markdown_tables(alone) and "from 1 session:" in evaluation.markdown_tables(alone)
    mixed = results(real, sim)
    assert mixed["synthetic"] is True and [s["synthetic"] for s in mixed["sessions"]] == [False, True]
    assert "SYNTHETIC DATA" in evaluation.markdown_tables(mixed)
    open_ = results(real, unmarked)
    assert open_["synthetic"] is None and [s["synthetic"] for s in open_["sessions"]] == [False, None]
    assert any("does not tell" in note and "c_main" in note for note in open_["notes"])
