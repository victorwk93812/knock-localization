"""Features of host/locate on constructed windows with known answers."""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pytest

import capture
import features
import knockset
import locate_helpers as helpers
import plate
import protocol
from features import FeatureConfig

PRE, RATE = 100, 100_000.0
IDLE = helpers.IDLE


# ---------------------------------------------------------------- constants


def test_geometry_is_the_projects_geometry():
    assert np.array_equal(plate.PIEZO_POS_CM, capture.PIEZO_POS_CM)
    assert plate.SENSOR_POS_CM.shape == (9, 2)
    for zone in range(9):
        assert tuple(plate.SENSOR_POS_CM[zone]) == protocol.zone_centre_cm(zone)
    assert plate.SENSOR_POS_CM[8].tolist() == [0.0, 0.0]
    assert plate.SENSOR_POS_CM[3].tolist() == pytest.approx([10.0, 20 / 3])
    assert plate.test_grid().shape == (35, 2)


def test_zone_of_matches_the_zone_numbering():
    assert plate.zone_of(plate.SENSOR_POS_CM).tolist() == list(range(9))
    assert plate.zone_of([[-12, 8], [12, -8], [0, 0], [4, 0], [8, 0]]).tolist() == [5, 1, 8, 8, 2]
    assert plate.zone_of([[np.nan, 0.0], [99.0, 99.0]]).tolist() == [-1, 3]


def test_saturation_limit_is_the_firmwares():
    source = Path(__file__).resolve().parents[2] / "firmware" / "knock-drivers" / "src" / "zone.rs"
    if not source.is_file():
        pytest.skip("firmware sources not present")
    match = re.search(r"SATURATION_LSB: i32 = (\d+) \* bmi160::LSB_PER_G_16G / (\d+);", source.read_text())
    assert match, "SATURATION_LSB is no longer defined as a fraction of 1 g"
    assert features.IMU_SATURATION_MG == 1000.0 * int(match.group(1)) / int(match.group(2))


def test_geometry_factor_reproduces_the_design_note():
    # docs/design/piezo-positions.md, built positions: centre 1.49, corner
    # test points 4.94, median over the 35 points 1.55, 21 points at 2 or below.
    factor = plate.geometry_factor(plate.test_grid())
    assert plate.geometry_factor([[0.0, 0.0]])[0] == pytest.approx(1.49, abs=0.005)
    assert factor.max() == pytest.approx(4.94, abs=0.005)
    assert np.median(factor) == pytest.approx(1.55, abs=0.005)
    assert (factor <= 2).sum() == 21
    assert np.isnan(plate.geometry_factor(plate.PIEZO_POS_CM[:1])).all()


# ---------------------------------------------------------------- accelerometers


def imu_window() -> np.ndarray:
    """One knock: gravity (10, -20, 1000) mg on every sensor, 4 + 16 samples."""
    window = np.empty((1, 9, 20, 3))
    window[:] = (10.0, -20.0, 1000.0)
    return window


def test_peak_dynamic_z_peak_and_energy():
    window = imu_window()
    window[0, 0, 7] += (300.0, 400.0, 1200.0)  # |.| = 1300
    window[0, 0, 9] += (0.0, 0.0, -500.0)
    window[0, 1, 5] += (0.0, 30.0, -40.0)  # |.| = 50
    out = features.imu_features(window, 4)
    assert out["amp"][0, 0] == pytest.approx(1300.0)
    assert out["z_peak"][0, 0] == pytest.approx(1200.0)
    assert out["energy"][0, 0] == pytest.approx(1300.0**2 + 500.0**2)
    assert out["amp"][0, 1] == pytest.approx(50.0)
    assert out["z_peak"][0, 1] == pytest.approx(40.0)
    assert out["amp"][0, 2:] == pytest.approx(0.0)
    assert not out["imu_saturated"].any()


def test_gravity_is_the_mean_of_the_pre_trigger_samples():
    window = imu_window()
    # Pre-trigger z = 1000, 1000, 1040, 1040 -> g_z = 1020; a post-trigger
    # sample at 1320 is 300 above it, and the first samples are 20 below.
    window[0, 4, 2:4, 2] = 1040.0
    window[0, 4, 4:, 2] = 1020.0
    window[0, 4, 10, 2] = 1320.0
    out = features.imu_features(window, 4)
    assert out["amp"][0, 4] == pytest.approx(300.0)


def test_amplitude_is_the_bench_tools_amplitude():
    rng = np.random.default_rng(1)
    window = imu_window() + rng.normal(0, 200, (1, 9, 20, 3))
    rows = np.array(
        [[sensor, sample - 4, *window[0, sensor, sample]] for sensor in range(9) for sample in range(20)]
    )
    columns = {"sensor": 0, "sample": 1, "x_mg": 2, "y_mg": 3, "z_mg": 4}
    assert features.imu_features(window, 4)["amp"][0] == pytest.approx(capture._host_peaks(rows, columns, 4))


def test_missing_sensor_is_nan_not_zero():
    window = imu_window()
    window[0, 3] = np.nan  # sensor absent
    window[0, 6, 12, 1] = np.nan  # one bad sample: not a full window
    window[0, 0, 8, 2] += 700.0
    out = features.imu_features(window, 4)
    for key in ("amp", "z_peak", "energy"):
        assert np.isnan(out[key][0, [3, 6]]).all(), key
        assert np.isfinite(out[key][0, [0, 1, 2, 4, 5, 7, 8]]).all(), key
    assert out["amp"][0, 0] == pytest.approx(700.0)
    assert not out["imu_saturated"][0, [3, 6]].any()


def test_saturation_flag_at_15_5_g():
    window = imu_window()
    window[0, 2, 6, 0] = -15_500.0
    window[0, 5, 6, 2] = 15_499.0
    out = features.imu_features(window, 4)
    assert out["imu_saturated"][0].tolist() == [False, False, True, False, False, False, False, False, False]


def test_gains_scale_the_accelerometer_features(tmp_path):
    knocks = knockset.load([helpers.session(tmp_path, knocks_per_point=1)]).take(np.arange(3))
    gains = (1.0, 2.0, 0.5, 1.0, 1.0, 1.0, 1.0, 1.0, 3.0)
    plain = features.extract(knocks)
    scaled = features.extract(knocks, FeatureConfig(gains=gains))
    assert scaled.amp == pytest.approx(plain.amp * gains)
    assert scaled.z_peak == pytest.approx(plain.z_peak * gains)
    assert scaled.energy == pytest.approx(plain.energy * np.square(gains))
    assert np.array_equal(scaled.onset_us, plain.onset_us)
    with pytest.raises(ValueError):
        features.extract(knocks, FeatureConfig(gains=(1.0, 2.0)))


def test_extract_shapes(tmp_path):
    knocks = knockset.load([helpers.session(tmp_path, knocks_per_point=1)]).take(np.arange(4))
    f = features.extract(knocks, FeatureConfig(xcorr=True))
    assert len(f) == 4
    for name in ("amp", "z_peak", "energy", "imu_saturated"):
        assert getattr(f, name).shape == (4, 9), name
    for name in ("onset_us", "xcorr_us", "piezo_peak", "piezo_clipped", "band_energy"):
        assert getattr(f, name).shape == (4, 4), name
    assert np.isfinite(f.onset_us).all() and np.isfinite(f.xcorr_us).all()
    assert features.summary(f)["knocks_with_4_onsets"] == 4
    assert len(f.take(np.array([1, 3]))) == 2


# ---------------------------------------------------------------- piezo onset


def test_onset_of_a_step_with_the_scan_skew():
    for channel in range(4):
        x = helpers.with_step(helpers.quiet_channel(seed=channel), 300, 40.0)
        t = features.onset_us(x, PRE, RATE, channel)
        # The step is between samples 299 and 300: 1990..2000 us after the
        # trigger at sample 100, plus 2.5 us per channel.
        assert 1990.0 <= t - channel * 2.5 <= 2000.0, channel


def test_a_one_sample_spike_before_the_onset_is_not_the_onset():
    x = helpers.with_step(helpers.quiet_channel(), 300, 40.0)
    x[200] += 50.0
    mean, sigma = capture.baseline_stats(x[:70])
    assert abs(x[200] - mean) > max(capture.ONSET_K_SIGMA * sigma, capture.ONSET_MIN_COUNTS)  # a naive rule fires here
    t = features.onset_us(x, PRE, RATE, 0)
    assert 1990.0 <= t <= 2000.0
    # Two samples in a row are still not three.
    x[201] += 50.0
    assert 1990.0 <= features.onset_us(x, PRE, RATE, 0) <= 2000.0


def test_a_spike_in_the_baseline_does_not_raise_the_threshold():
    x = helpers.with_step(helpers.quiet_channel(), 300, 14.0)
    x[30] += 64.0
    assert np.std(x[:70]) * capture.ONSET_K_SIGMA > 14.0  # with the spike in sigma, the step would be missed
    assert 1990.0 <= features.onset_us(x, PRE, RATE, 0) <= 2000.0


def test_no_onset_is_nan():
    x = helpers.quiet_channel()
    x[[150, 400, 800]] += 60.0  # spikes only
    assert np.isnan(features.onset_us(x, PRE, RATE, 0))


def test_an_onset_shortly_before_the_trigger_is_found():
    # The firmware triggers at 60 counts; the onset threshold is lower, so the
    # first channel's onset lies a few samples before sample `pre`.
    x = helpers.with_step(helpers.quiet_channel(), 88, 40.0)
    t = features.onset_us(x, PRE, RATE, 0)
    assert -130.0 <= t <= -120.0
    # Without the guard the step is part of the baseline: the onset is
    # missed (or, with a smaller step, put at the trigger).
    unguarded = features.onset_us(x, PRE, RATE, 0, FeatureConfig(onset_guard=0))
    assert not -130.0 <= unguarded <= -120.0
    # The guard is the one of capture.py (t10 and the collection check use it
    # too): an onset 0.4 ms before the trigger is still found at its place.
    assert FeatureConfig().onset_guard == capture.ONSET_GUARD_SAMPLES
    assert features.baseline_length(PRE, FeatureConfig()) == capture.onset_baseline_len(PRE)
    x = helpers.with_step(helpers.quiet_channel(), 60, 40.0)
    assert -410.0 <= features.onset_us(x, PRE, RATE, 0) <= -400.0


def burst(start: int, amplitude: float = 200.0, freq: float = 4000.0, length: int = 1100, seed: int = 0) -> np.ndarray:
    x = helpers.quiet_channel(length, seed=seed)
    t = (np.arange(length) - start) / RATE
    on = t >= 0
    x[on] += amplitude * np.sin(2 * np.pi * freq * t[on]) * np.exp(-t[on] / 1.5e-3)
    return np.rint(x)


def test_onset_after_the_band_pass():
    cfg = FeatureConfig(onset_band_hz=(2000.0, 8000.0))
    near, far = burst(300, seed=1), burst(350, seed=2)
    near[250] += 60.0  # a spike must not become an onset through the filter
    t_near = features.onset_us(near, PRE, RATE, 0, cfg)
    t_far = features.onset_us(far, PRE, RATE, 0, cfg)
    # A causal filter delays the onset a little (never before the burst) ...
    assert 2000.0 <= t_near <= 2150.0
    # ... and both channels by the same amount: the difference is the 500 us.
    assert t_far - t_near == pytest.approx(500.0, abs=15.0)
    with pytest.raises(ValueError):
        features.bandpass_sos((2000.0, 60_000.0), RATE)


def test_median3_removes_single_samples_only():
    x = np.zeros(20)
    x[5] = 60.0
    x[10:12] = 60.0
    y = features.median3(x)
    assert y[5] == 0.0 and y[10] == 60.0 and y[11] == 60.0


# ---------------------------------------------------------------- piezo amplitude


def test_clipped_peak_is_flagged_and_is_not_an_amplitude():
    window = np.stack([burst(300, 150.0, seed=k) for k in range(4)], axis=1)[None]
    window[0, :, 1] = np.clip(IDLE + (burst(300, 5000.0, seed=9) - IDLE), 0, 4095)
    out = features.piezo_features(window.astype(np.int16), PRE, RATE)
    assert out["piezo_clipped"][0].tolist() == [False, True, False, False]
    assert out["piezo_peak"][0, 1] >= 4095 - IDLE - 5  # the lower bound that was measured
    assert 120.0 <= out["piezo_peak"][0, 0] <= 160.0
    f = features.Features(
        amp=np.ones((1, 9)), z_peak=np.ones((1, 9)), energy=np.ones((1, 9)), imu_saturated=np.zeros((1, 9), bool), **out
    )
    amplitude = f.piezo_amplitude()
    assert np.isnan(amplitude[0, 1]) and np.isfinite(amplitude[0, [0, 2, 3]]).all()
    assert features.summary(f)["piezo_clipped"] == [0, 1, 0, 0]


def test_clipping_at_zero_counts_too():
    window = np.stack([helpers.quiet_channel(seed=k) for k in range(4)], axis=1)[None]
    window[0, 500:520, 3] = 0
    out = features.piezo_features(window.astype(np.int16), PRE, RATE)
    assert out["piezo_clipped"][0].tolist() == [False, False, False, True]


def test_peak_ignores_a_one_sample_spike_unless_asked():
    window = np.stack([helpers.quiet_channel(seed=k) for k in range(4)], axis=1)[None]
    window[0, 600, 2] += 60
    window = window.astype(np.int16)
    assert features.piezo_features(window, PRE, RATE)["piezo_peak"][0, 2] < 10.0
    raw = features.piezo_features(window, PRE, RATE, FeatureConfig(despike_peak=False))
    assert raw["piezo_peak"][0, 2] >= 55.0


def test_band_energy_counts_the_band_only():
    in_band, below = burst(300, 100.0, 4000.0, seed=1), burst(300, 100.0, 300.0, seed=2)
    window = np.stack([in_band, below, helpers.quiet_channel(seed=3), helpers.quiet_channel(seed=4)], axis=1)[None]
    energy = features.piezo_features(window.astype(np.int16), PRE, RATE)["band_energy"][0]
    assert energy[0] > 20 * energy[1] > 0
    assert energy[0] > 1000 * energy[2]


# ---------------------------------------------------------------- cross-correlation


def test_cross_correlation_recovers_known_delays():
    delays = [0, 37, 81, 12]  # samples
    window = np.stack([burst(300 + d, seed=k) for k, d in enumerate(delays)], axis=1)
    onsets = np.array([features.onset_us(window[:, k], PRE, RATE, k) for k in range(4)])
    times = features.xcorr_times_us(window, onsets, PRE, RATE)
    expected = np.array(delays) * 10.0 + np.arange(4) * capture.PIEZO_SKEW_US
    assert times.mean() == pytest.approx(0.0, abs=1e-9)
    assert times - times[0] == pytest.approx(expected - expected[0], abs=3.0)


def test_cross_correlation_leaves_out_a_channel_without_onset():
    window = np.stack([burst(300, seed=0), burst(340, seed=1), helpers.quiet_channel(seed=2), burst(320, seed=3)], axis=1)
    onsets = np.array([features.onset_us(window[:, k], PRE, RATE, k) for k in range(4)])
    assert np.isnan(onsets[2])
    times = features.xcorr_times_us(window, onsets, PRE, RATE)
    assert np.isnan(times[2])
    assert times[1] - times[0] == pytest.approx(400.0 + 2.5, abs=3.0)
    assert times[3] - times[0] == pytest.approx(200.0 + 7.5, abs=3.0)
    assert np.isnan(features.xcorr_times_us(window, np.full(4, np.nan), PRE, RATE)).all()
