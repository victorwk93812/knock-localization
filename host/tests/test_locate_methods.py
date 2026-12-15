"""Methods of host/locate: the Benchmark 1 baseline and its floor, and
methods 2a-2d on noise-free SYNTHETIC data (which proves the code, not the
method), with missing sensors and channels without onset."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

import features
import knockset
import locate_helpers as helpers
import methods
import metrics
import plate
import synthetic

# Stated tolerances on noise-free synthetic data, mean error in cm.
TOLERANCE_2A = 2.6  # a centroid of nine sensors is biased by construction
TOLERANCE_2B = 0.02
TOLERANCE_2C = 0.25  # the threshold is crossed a few microseconds after the arrival
TOLERANCE_2D = 0.6  # at the training positions, other knock strengths


def mean_error(method: methods.Method, test: methods.Table) -> float:
    error = methods.errors_cm(method.predict(test), test.xy_cm)
    assert np.isfinite(error).all()
    return float(error.mean())


@pytest.fixture(scope="module")
def ideal(tmp_path_factory) -> methods.Table:
    """The 35 grid points, one noise-free knock each, on the ideal plate."""
    return helpers.table(helpers.noise_free(tmp_path_factory.mktemp("ideal")))


# ---------------------------------------------------------------- Benchmark 1


def test_quantization_floor_is_3_2_cm():
    # Closed form for a 10 x 6.67 cm cell (report/scripts/model_curves.py).
    p, q = 5.0, 10.0 / 3.0
    r = np.hypot(p, q)
    closed = r / 3 + p * p / (6 * q) * np.log((q + r) / p) + q * q / (6 * p) * np.log((p + r) / q)
    assert metrics.quantization_floor() == pytest.approx(closed, abs=1e-3)
    assert round(metrics.quantization_floor(), 1) == 3.2


def test_a_perfect_classifier_has_the_floor_as_its_mean_error():
    rng = np.random.default_rng(0)
    xy = rng.uniform(-plate.HALF_CM, plate.HALF_CM, (40_000, 2))
    empty = features.Features(*(np.empty((len(xy), 0)) for _ in range(9)))
    estimate = methods.Floor().predict(methods.make_table(empty, xy))
    result = metrics.summarize(estimate, xy)
    assert result["mean_cm"] == pytest.approx(3.23, abs=0.03)
    assert result["zone_accuracy"] == 1.0 and result["no_estimate"] == 0


def test_benchmark1_on_noise_free_knocks(ideal):
    estimate = methods.Benchmark1().predict(ideal)
    nearest = np.linalg.norm(ideal.xy_cm[:, None] - plate.SENSOR_POS_CM, axis=2)
    # The largest amplitude is at the nearest sensor wherever one is nearest.
    clear = np.sort(nearest, axis=1)[:, 1] - nearest.min(axis=1) > 1e-6
    assert clear.sum() >= 25
    assert np.allclose(estimate[clear], plate.SENSOR_POS_CM[nearest.argmin(axis=1)[clear]])
    floor = methods.errors_cm(methods.Floor().predict(ideal), ideal.xy_cm)
    assert methods.errors_cm(estimate, ideal.xy_cm)[clear] == pytest.approx(floor[clear])


def test_zone_decision_follows_the_firmware_rules():
    nan = np.nan
    amp = np.array(
        [
            [1, 2, 9, 3, 1, 1, 1, 1, 1],  # clear winner
            [5, 5, 1, 1, 1, 1, 1, 1, 1],  # tie: the lower number
            [nan, nan, nan, nan, nan, nan, nan, 4, nan],  # one sensor present
            [0, 0, 0, 0, 0, 0, 0, 0, 0],  # no signal
            [nan] * 9,  # nothing at all
            [10, 8, nan, 1, 1, 1, 1, 1, 1],  # ratio 1.25
        ],
        dtype=float,
    )
    assert methods.zone_decision(amp).tolist() == [2, 0, 7, -1, -1, 0]
    assert methods.zone_decision(amp, ratio=1.3).tolist() == [2, -1, 7, -1, -1, -1]
    assert methods.zone_decision(amp, ratio=1.25).tolist() == [2, -1, 7, -1, -1, 0]
    f = features.Features(amp, amp, amp, np.zeros_like(amp, bool), *(np.zeros((6, 4)) for _ in range(5)))
    estimate = methods.Benchmark1(ratio=1.3).predict(methods.make_table(f, np.zeros((6, 2))))
    assert np.isnan(estimate[[1, 3, 4, 5]]).all()
    assert estimate[0].tolist() == plate.SENSOR_POS_CM[2].tolist()


# ---------------------------------------------------------------- 2a


def test_2a_centroid_beats_the_cell_centre_and_tunes_p(ideal):
    method = methods.Centroid().fit(ideal)
    assert method.p_ in methods.Centroid.P_GRID and 0.5 < method.p_ < 8.0
    error = mean_error(method, ideal)
    assert error < TOLERANCE_2A
    assert error < methods.errors_cm(methods.Benchmark1().predict(ideal), ideal.xy_cm).mean()
    # The tuned p is the best of the grid on the training knocks.
    for p in (1.0, 2.0, 6.0):
        assert error <= mean_error(methods.Centroid(p=p), ideal) + 1e-12


def test_2a_at_a_sensor_and_with_missing_sensors():
    amp = np.full((2, 9), 1e-9)
    amp[0, 4] = 1.0
    amp[1] = np.nan
    assert methods.centroid(amp, 2.0)[0] == pytest.approx(plate.SENSOR_POS_CM[4], abs=1e-6)
    assert np.isnan(methods.centroid(amp, 2.0)[1]).all()
    amp = np.array([[3.0, np.nan, np.nan, np.nan, 3.0, np.nan, np.nan, np.nan, np.nan]])
    assert methods.centroid(amp, 1.0)[0] == pytest.approx([0.0, 0.0], abs=1e-9)  # midway between I0 and I4


# ---------------------------------------------------------------- 2b


def test_2b_recovers_the_model_and_the_positions(ideal):
    method = methods.AmplitudeModel().fit(ideal)
    assert method.alpha_ == pytest.approx(helpers.IDEAL_PLATE.alpha_per_cm, rel=0.01)
    assert method.rho0_ == pytest.approx(helpers.IDEAL_PLATE.rho0_cm, rel=0.01)
    assert mean_error(method, ideal) < TOLERANCE_2B


def test_2b_is_independent_of_the_knock_strength(tmp_path, ideal):
    method = methods.AmplitudeModel().fit(ideal)
    harder = helpers.table(helpers.noise_free(tmp_path, strength=7000.0))
    assert mean_error(method, harder) < TOLERANCE_2B


def test_2b_learns_sensor_gains_when_asked(tmp_path):
    uneven = synthetic.PlateModel(gain_sigma=0.2, seed=4)
    train = helpers.table(helpers.noise_free(tmp_path / "a", uneven, knocks_per_point=1))
    plain = methods.AmplitudeModel().fit(train)
    with_gains = methods.AmplitudeModel(fit_offsets=True).fit(train)
    assert mean_error(with_gains, train) < TOLERANCE_2B
    assert mean_error(plain, train) > 10 * TOLERANCE_2B
    learnt = np.log(uneven.gains()) - np.log(uneven.gains()).mean()
    assert with_gains.offsets_ == pytest.approx(learnt, abs=0.01)
    # The same gains given as c_i (inverted) do the same without fitting them.
    knocks = helpers.noise_free(tmp_path / "b", uneven)
    calibrated = helpers.table(knocks, features.FeatureConfig(gains=tuple(1 / uneven.gains())))
    assert mean_error(methods.AmplitudeModel().fit(calibrated), calibrated) < TOLERANCE_2B


def test_2b_drops_missing_and_saturated_sensors(tmp_path, ideal):
    method = methods.AmplitudeModel().fit(ideal)
    amp = ideal.features.amp.copy()
    amp[:, 2] = np.nan
    without = replace(ideal, features=replace(ideal.features, amp=amp))
    assert mean_error(method, without) < TOLERANCE_2B
    # A saturated sensor reads too low: its value is left out, not believed.
    amp = ideal.features.amp.copy()
    amp[:, 5] *= 0.3
    saturated = np.zeros_like(ideal.features.imu_saturated)
    saturated[:, 5] = True
    flagged = replace(ideal, features=replace(ideal.features, amp=amp, imu_saturated=saturated))
    assert mean_error(method, flagged) < TOLERANCE_2B
    # Too few sensors: no estimate, no exception.
    amp = np.full_like(ideal.features.amp, np.nan)
    amp[:, :3] = ideal.features.amp[:, :3]
    few = replace(ideal, features=replace(ideal.features, amp=amp))
    assert np.isnan(method.predict(few)).all()
    # And a session whose sensor is missing throughout can be fitted.
    knocks = helpers.noise_free(tmp_path, missing_sensor=7)
    table = helpers.table(knocks)
    assert mean_error(methods.AmplitudeModel().fit(table), table) < TOLERANCE_2B
    with pytest.raises(ValueError):
        methods.AmplitudeModel().fit(few.take(np.arange(2)))


# ---------------------------------------------------------------- 2c


def test_2c_calibrates_the_speed_and_recovers_positions(ideal):
    method = methods.Tdoa().fit(ideal)
    assert method.v_m_s_ == pytest.approx(helpers.IDEAL_PLATE.v_m_s, rel=0.02)
    assert mean_error(method, ideal) < TOLERANCE_2C


def test_2c_with_cross_correlation_times(tmp_path):
    knocks = helpers.noise_free(tmp_path)
    table = helpers.table(knocks, features.FeatureConfig(xcorr=True))
    method = methods.Tdoa(source="xcorr").fit(table)
    assert method.v_m_s_ == pytest.approx(helpers.IDEAL_PLATE.v_m_s, rel=0.03)
    assert mean_error(method, table) < 0.5


def test_2c_with_a_channel_without_onset(ideal):
    method = methods.Tdoa().fit(ideal)
    onsets = ideal.features.onset_us.copy()
    onsets[:, 1] = np.nan
    three = replace(ideal, features=replace(ideal.features, onset_us=onsets))
    estimate = method.predict(three)
    assert np.isfinite(estimate).all()  # three arrivals still give a point
    # Three arrivals leave no redundancy and, at some positions, two points
    # that fit; most knocks are still right.
    assert np.median(methods.errors_cm(estimate, three.xy_cm)) < TOLERANCE_2C
    onsets[:, 2] = np.nan
    two = replace(ideal, features=replace(ideal.features, onset_us=onsets))
    assert np.isnan(method.predict(two)).all()  # two arrivals: no estimate
    with pytest.raises(ValueError):
        methods.Tdoa(min_arrivals=2)


def test_speed_calibration_says_why_it_cannot(ideal):
    onsets = ideal.features.onset_us
    result = methods.calibrate_v_eff(onsets[:, ::-1], ideal.xy_cm)  # channels swapped: order contradicts distance
    assert np.isnan(result["v_m_s"]) and "contradicts" in result["reason"]
    centre = np.zeros((5, 2))
    result = methods.calibrate_v_eff(np.zeros((5, 4)), centre)  # every disc equally far
    assert np.isnan(result["v_m_s"]) and result["reason"]
    result = methods.calibrate_v_eff(np.full((5, 4), np.nan), ideal.xy_cm[:5])
    assert np.isnan(result["v_m_s"]) and result["arrivals"] == 0
    # Without a speed the method gives no estimate and does not raise.
    method = methods.Tdoa().fit(replace(ideal, features=replace(ideal.features, onset_us=np.full_like(onsets, np.nan))))
    assert np.isnan(method.predict(ideal)).all()


def test_speed_calibration_survives_a_few_wrong_onsets(ideal):
    onsets = ideal.features.onset_us.copy()
    onsets[::7, 0] += 400.0  # an echo taken for the arrival on five knocks
    result = methods.calibrate_v_eff(onsets, ideal.xy_cm)
    assert result["v_m_s"] == pytest.approx(helpers.IDEAL_PLATE.v_m_s, rel=0.03)
    assert result["arrivals_used"] < result["arrivals"]


# ---------------------------------------------------------------- 2d


@pytest.fixture(scope="module")
def two_strengths(tmp_path_factory) -> tuple[methods.Table, methods.Table]:
    """Noise-free knocks on the grid: training at two strengths, test at a third."""
    root = tmp_path_factory.mktemp("2d")
    train = knockset.load(
        [
            synthetic.write(root, helpers.IDEAL_PLATE, synthetic.SessionSpec(name="a", strength=2000.0, knocks_per_point=1).noise_free()),
            synthetic.write(root, helpers.IDEAL_PLATE, synthetic.SessionSpec(name="b", strength=4000.0, knocks_per_point=1).noise_free()),
        ]
    )
    test = helpers.noise_free(root, name="c", strength=3000.0)
    return helpers.table(train), helpers.table(test)


# Noise-free data drives the GP's noise term to its lower bound: expected here.
@pytest.mark.filterwarnings("ignore::sklearn.exceptions.ConvergenceWarning")
@pytest.mark.parametrize("model", ["knn", "gp", "mlp"])
def test_2d_recovers_the_training_positions(two_strengths, model):
    train, test = two_strengths
    method = methods.Regression(model).fit(train)
    assert method.params()["train_knocks"] == 70 and method.params()["features"] == 9 + 4 + 4 + 4
    assert mean_error(method, test) < TOLERANCE_2D


def test_2d_knn_tunes_k_inside_the_training_knocks(two_strengths):
    train, _ = two_strengths
    method = methods.Regression("knn").fit(train)
    info = method.params()
    assert info["k"] in methods.Regression.K_GRID
    assert info["inner_cv"] == "4 folds of whole points"


def test_2d_leaves_out_a_dead_sensor_and_marks_incomplete_knocks(two_strengths):
    train, test = two_strengths
    amp = train.features.amp.copy()
    amp[:, 6] = np.nan  # dead in every training knock
    amp[0, 1] = np.nan  # one incomplete training knock
    dead = replace(train, features=replace(train.features, amp=amp))
    method = methods.Regression("knn").fit(dead)
    info = method.params()
    assert info["columns"]["imu"] == [0, 1, 2, 3, 4, 5, 7, 8]
    assert (info["train_knocks"], info["train_knocks_left_out"]) == (69, 1)
    # Test knocks: the dead sensor's value is not needed ...
    estimate = method.predict(test)
    assert np.isfinite(estimate).all()
    assert methods.errors_cm(estimate, test.xy_cm).mean() < TOLERANCE_2D
    # ... but a missing value in a column in use means no estimate.
    amp = test.features.amp.copy()
    amp[3, 0] = np.nan
    onsets = test.features.onset_us.copy()
    onsets[5, 2] = np.nan
    holes = replace(test, features=replace(test.features, amp=amp, onset_us=onsets))
    estimate = method.predict(holes)
    assert np.isnan(estimate[[3, 5]]).all()
    assert np.isfinite(np.delete(estimate, [3, 5], axis=0)).all()


def test_2d_clipped_peaks_are_flagged_or_missing(two_strengths):
    train, test = two_strengths
    clipped = test.features.piezo_clipped.copy()
    clipped[4, 0] = True
    marked = replace(test, features=replace(test.features, piezo_clipped=clipped))
    censor = methods.Regression("knn").fit(train)
    assert np.isfinite(censor.predict(marked)).all()  # the flag is a feature
    strict = methods.Regression("knn", clipped="nan").fit(train)
    assert strict.params()["features"] == 9 + 4 + 4
    estimate = strict.predict(marked)
    assert np.isnan(estimate[4]).all() and np.isfinite(np.delete(estimate, 4, axis=0)).all()
    # Without the piezo amplitudes the clipped channel does not matter.
    no_amp = methods.Regression("knn", blocks=("imu", "tdoa"), clipped="nan").fit(train)
    assert np.isfinite(no_amp.predict(marked)).all()


def test_2d_refuses_to_train_on_almost_nothing(two_strengths):
    train, _ = two_strengths
    with pytest.raises(ValueError, match="training knocks"):
        methods.Regression("knn").fit(train.take(np.arange(3)))
    with pytest.raises(ValueError):
        methods.Regression("forest")
    with pytest.raises(ValueError):
        methods.Regression("knn", blocks=("imu", "smell"))
    assert np.isnan(methods.Regression("knn").predict(train)).all()  # not fitted: no estimate


def test_default_methods_cover_the_ladder():
    names = [m.name for m in methods.default_methods()]
    assert names == ["floor", "b1", "2a", "2b", "2b+gains", "2c", "2d-knn", "2d-gp", "2d-mlp"]
