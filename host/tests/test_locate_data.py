"""Loader and synthetic generator of host/locate: dataset format version 1."""

from __future__ import annotations

import json

import numpy as np
import pytest

import knockset
import locate_helpers as helpers
import plate
import synthetic

# The format as the recorder's brief fixes it: key -> (dtype, trailing shape).
FORMAT = {
    "xy_cm": ("float32", (2,)),
    "point_id": ("int16", ()),
    "knock_n": ("int32", ()),
    "t_ms": ("int64", ()),
    "src": ("<U2", ()),
    "imu_mg": ("float32", (9, 20, 3)),
    "imu_t_us": ("float32", (9, 20)),
    "piezo": ("int16", (1100, 4)),
    "flags": ("<U64", ()),
    "accepted": ("bool", ()),
    "host_time": ("float64", ()),
}


def test_generator_writes_exactly_the_format(tmp_path):
    path = helpers.session(tmp_path, knocks_per_point=1)
    with np.load(path / "knocks.npz", allow_pickle=False) as npz:
        assert set(npz.files) == set(FORMAT) | set(knockset.SCALARS)
        n = len(npz["xy_cm"])
        assert n == 35
        for key, (dtype, shape) in FORMAT.items():
            assert npz[key].dtype == np.dtype(dtype), key
            assert npz[key].shape == (n,) + shape, key
        for key in knockset.SCALARS:
            assert npz[key].shape == (), key
        assert (int(npz["imu_pre"]), int(npz["imu_post"])) == (4, 16)
        assert (int(npz["piezo_pre"]), int(npz["piezo_post"])) == (100, 1000)
        assert int(npz["format_version"]) == 1
        assert npz["piezo"].min() >= 0 and npz["piezo"].max() <= 4095
        assert set(npz["src"].tolist()) <= {"P0", "P1", "P2", "P3"}
    info = json.loads((path / "session.json").read_text())
    assert info["format_version"] == 1 and info["synthetic"] is True
    assert {"set", "person", "tool", "force", "note", "points", "settings"} <= set(info)
    assert "SYNTHETIC" in info["note"]


def test_generator_is_reproducible(tmp_path):
    a = synthetic.make_session(synthetic.PRESET_PLATE, synthetic.SessionSpec(seed=3))[1]
    b = synthetic.make_session(synthetic.PRESET_PLATE, synthetic.SessionSpec(seed=3))[1]
    c = synthetic.make_session(synthetic.PRESET_PLATE, synthetic.SessionSpec(seed=4))[1]
    assert all(np.array_equal(a[k], b[k], equal_nan=k.startswith("imu")) for k in a)
    assert not np.array_equal(a["piezo"], c["piezo"])


def test_loader_shapes_tags_and_points(tmp_path):
    one = helpers.session(tmp_path, name="s1_main", person="A", knocks_per_point=2, seed=1)
    two = helpers.session(tmp_path, name="s2_soft", set="soft", person="B", force="soft", knocks_per_point=1, seed=2)
    knocks = knockset.load([one, two])
    assert len(knocks) == 105
    assert knocks.xy_cm.shape == (105, 2) and knocks.xy_cm.dtype == np.float64
    assert knocks.imu_mg.shape == (105, 9, 20, 3) and knocks.piezo.shape == (105, 1100, 4)
    assert (knocks.imu_pre, knocks.piezo_pre, knocks.imu_hz, knocks.piezo_hz) == (4, 100, 400.0, 100_000.0)
    assert knocks.session.tolist() == [0] * 70 + [1] * 35
    assert set(knocks.person[:70]) == {"A"} and set(knocks.person[70:]) == {"B"}
    assert set(knocks.set[:70]) == {"main"} and set(knocks.set[70:]) == {"soft"}
    assert set(knocks.force[70:]) == {"soft"} and set(knocks.tool) == {"fingertip"}
    assert [s["name"] for s in knocks.sessions] == ["s1_main", "s2_soft"]
    assert knocks.synthetic
    # The same label is the same point in both sessions; 35 points in all.
    assert len(np.unique(knocks.point)) == 35
    for p in np.unique(knocks.point):
        assert len(np.unique(knocks.xy_cm[knocks.point == p], axis=0)) == 1
    assert np.allclose(np.unique(knocks.xy_cm, axis=0), np.unique(plate.test_grid(), axis=0))
    # take() keeps everything aligned.
    part = knocks.take(np.array([0, 80]))
    assert len(part) == 2 and part.person.tolist() == ["A", "B"] and part.piezo.shape == (2, 1100, 4)


def test_loader_keeps_a_missing_sensor_as_nan(tmp_path):
    knocks = knockset.load([helpers.session(tmp_path, knocks_per_point=1, missing_sensor=3)])
    assert np.isnan(knocks.imu_mg[:, 3]).all()
    assert np.isfinite(knocks.imu_mg[:, [0, 1, 2, 4, 5, 6, 7, 8]]).all()


def test_loader_uses_only_accepted_knocks(tmp_path):
    path = helpers.session(tmp_path, knocks_per_point=2, reject_frac=0.3, seed=5)
    with np.load(path / "knocks.npz") as npz:
        accepted = npz["accepted"]
        numbers = npz["knock_n"]
    assert 0 < (~accepted).sum() < len(accepted)
    knocks = knockset.load([path])
    assert len(knocks) == accepted.sum() and knocks.accepted.all()
    assert knocks.knock_n.tolist() == numbers[accepted].tolist()
    assert knocks.sessions[0]["not_accepted"] == (~accepted).sum()
    everything = knockset.load([path], accepted_only=False)
    assert len(everything) == len(accepted)


def _rewrite(path, **changes):
    with np.load(path / "knocks.npz") as npz:
        arrays = {k: npz[k] for k in npz.files}
    for key, value in changes.items():
        if value is None:
            del arrays[key]
        else:
            arrays[key] = value
    np.savez(path / "knocks.npz", **arrays)


def test_loader_refuses_what_is_not_the_format(tmp_path):
    path = helpers.session(tmp_path, name="a", knocks_per_point=1)
    with pytest.raises(knockset.FormatError, match="no session directory"):
        knockset.load([])
    with pytest.raises(knockset.FormatError, match="needs both"):
        knockset.load([tmp_path / "nothing"])

    _rewrite(path, format_version=np.array(2))
    with pytest.raises(knockset.FormatError, match="format_version"):
        knockset.load([path])

    path = helpers.session(tmp_path, name="b", knocks_per_point=1)
    _rewrite(path, flags=None)
    with pytest.raises(knockset.FormatError, match="lacks flags"):
        knockset.load([path])

    path = helpers.session(tmp_path, name="c", knocks_per_point=1)
    with np.load(path / "knocks.npz") as npz:
        piezo = npz["piezo"]
    _rewrite(path, piezo=piezo[:, :-1])
    with pytest.raises(knockset.FormatError, match="'piezo' has shape"):
        knockset.load([path])

    path = helpers.session(tmp_path, name="d", knocks_per_point=1)
    info = json.loads((path / "session.json").read_text())
    info["format_version"] = 7
    (path / "session.json").write_text(json.dumps(info))
    with pytest.raises(knockset.FormatError, match="format_version is 7"):
        knockset.load([path])


def test_sessions_with_different_windows_are_not_mixed(tmp_path):
    one = helpers.session(tmp_path, name="a", knocks_per_point=1)
    two = helpers.session(tmp_path, name="b", knocks_per_point=1, piezo_post=500)
    with pytest.raises(knockset.FormatError, match="piezo_post"):
        knockset.load([one, two])


def test_find_sessions(tmp_path):
    helpers.session(tmp_path, name="b_main", knocks_per_point=1)
    helpers.session(tmp_path, name="a_main", knocks_per_point=1)
    assert [p.name for p in knockset.find_sessions([tmp_path])] == ["a_main", "b_main"]
    assert [p.name for p in knockset.find_sessions([tmp_path / "b_main"])] == ["b_main"]
    (tmp_path / "empty").mkdir()
    with pytest.raises(knockset.FormatError):
        knockset.find_sessions([tmp_path / "empty"])


def test_presets_are_multi_session_and_marked_synthetic(tmp_path):
    paths = synthetic.write_preset(tmp_path, "small")
    knocks = knockset.load(paths)
    assert knocks.synthetic
    assert set(knocks.set) == {"main", "soft", "hard", "pen", "newperson"}
    assert set(knocks.person[knocks.set == "main"]) == {"A", "B"}
    assert "C" in set(knocks.person)
    full = synthetic.preset("full")
    assert sum(s.knocks_per_point for s in full.sessions if s.set == "main") * 35 == 525
    with pytest.raises(ValueError):
        synthetic.preset("huge")


# ---- recorded or not -------------------------------------------------------


@pytest.mark.parametrize(
    ("info", "mark"),
    [
        ({"source": "/dev/ttyACM0", "person": "A"}, False),  # what knock_collect writes on the board
        ({"source": "ttyACM0", "person": "unknown"}, False),  # what locate live-eval writes
        ({"source": "COM5"}, False),
        ({"source": "/dev/ttyACM0", "resumed": [{"source": "/dev/ttyACM1"}]}, False),
        ({"synthetic": False}, False),
        ({"synthetic": True}, True),
        ({"synthetic": True, "source": "/dev/ttyACM0"}, True),
        ({"source": "simulation", "person": "A"}, True),
        ({"source": "/dev/ttyACM0 + simulation", "person": "A"}, True),
        ({"source": "replay of raw.log", "person": "A"}, True),
        ({"source": "/dev/ttyACM0", "person": "sim"}, True),
        ({"person": "replay"}, True),
        ({"synthetic": False, "source": "simulation"}, True),  # an edited flag does not help
        ({"source": "/dev/ttyACM0", "resumed": [{"source": "simulation"}]}, True),
        ({"source": "/dev/ttyACM0", "resumed": [{}]}, None),
        ({"person": "A"}, None),
        ({"source": "", "synthetic": None}, None),
        ({"source": "/dev/pts/3"}, None),
        ({"source": "somewhere"}, None),
    ],
)
def test_what_a_session_says_about_its_origin(info, mark):
    assert knockset.synthetic_mark(info) is mark


def test_a_mix_never_counts_as_recorded(tmp_path):
    made = {
        "real": helpers.with_origin(helpers.session(tmp_path, name="real", knocks_per_point=1), source="/dev/ttyACM0"),
        "sim": helpers.with_origin(helpers.session(tmp_path, name="sim", knocks_per_point=1), source="simulation"),
        "unmarked": helpers.with_origin(helpers.session(tmp_path, name="unmarked", knocks_per_point=1)),
        "generated": helpers.session(tmp_path, name="generated", knocks_per_point=1),
    }

    def mark(*names):
        return knockset.load([made[n] for n in names]).synthetic

    assert mark("real") is False and mark("real", "real") is False
    assert mark("sim") is True and mark("generated") is True and mark("unmarked") is None
    assert mark("real", "sim") is True and mark("real", "generated") is True
    assert mark("real", "unmarked") is None and mark("unmarked", "sim") is True
    assert knockset.combine_marks([]) is None
