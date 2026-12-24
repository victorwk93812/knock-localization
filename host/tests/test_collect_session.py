"""Tests for collect/kc_session.py, kc_store.py, kc_checks.py and
kc_summary.py: a guided session against the simulated firmware, with a clock
the test moves. No port, no window."""

from __future__ import annotations

import json
from collections import Counter

import numpy as np
import pytest

import kc_checks
import kc_protocol as kp
import kc_session as cs
import kc_sim
import kc_store as ks
import kc_summary
import kc_view
import sources
from collect_helpers import FOUR_POINTS, SMALL, Bench

# ---------------------------------------------------------------- points and order


def test_default_points_are_the_test_grid():
    points = cs.default_points()
    assert len(points) == 35 and len({(p.x_cm, p.y_cm) for p in points}) == 35
    assert (points[0].x_cm, points[0].y_cm) == (-12.0, -8.0)
    assert (points[6].x_cm, points[6].y_cm) == (12.0, -8.0)
    assert (points[34].x_cm, points[34].y_cm) == (12.0, 8.0)
    assert {p.x_cm for p in points} == {-12, -8, -4, 0, 4, 8, 12} and {p.y_cm for p in points} == {-8, -4, 0, 4, 8}
    assert [p.id for p in points] == [str(i) for i in range(35)]


def test_points_from_csv():
    points = cs.parse_points("id,x_cm,y_cm\n# a comment\nleft,-10,0\n\ncentre, 0 , 0\n7,12.5,-9\n")
    assert points == [cs.Point("left", -10.0, 0.0), cs.Point("centre", 0.0, 0.0), cs.Point("7", 12.5, -9.0)]
    for text, what in (
        ("a,1,2\na,3,4\n", "twice"),
        ("a,16,0\n", "not on the plate"),
        ("a,0,nan\n", "not on the plate"),
        ("a,x,0\n", "numbers"),
        ("a,1\n", "expected"),
        ("# nothing\n", "no points"),
    ):
        with pytest.raises(ValueError, match=what):
            cs.parse_points(text)


def test_default_order_is_three_shuffled_passes_of_five():
    plan = cs.make_plan(35, 15, seed=4)
    assert len(plan) == 105 and all(v.quota == 5 for v in plan)
    for k in range(3):
        one = plan[35 * k : 35 * (k + 1)]
        assert {v.pass_no for v in one} == {k} and sorted(v.point for v in one) == list(range(35))
    assert [v.point for v in plan[:35]] != list(range(35))  # shuffled
    assert [v.point for v in plan[:35]] != [v.point for v in plan[35:70]]
    assert plan == cs.make_plan(35, 15, seed=4) and plan != cs.make_plan(35, 15, seed=5)


def test_order_never_stays_on_a_point_between_passes_and_always_adds_up():
    for seed in range(200):
        for n_points, per_point, passes in ((2, 3, 3), (3, 7, 3), (5, 2, 4), (1, 4, 2)):
            plan = cs.make_plan(n_points, per_point, cs.PASSES, passes, seed)
            total = Counter()
            for v in plan:
                total[v.point] += v.quota
            assert total == {p: per_point for p in range(n_points)}
            assert all(v.quota >= 1 for v in plan)
            if n_points > 1:
                assert all(a.point != b.point for a, b in zip(plan, plan[1:]))
    assert [v.quota for v in cs.make_plan(1, 7, cs.PASSES, 3)] == [3, 2, 2]
    assert len(cs.make_plan(2, 2, cs.PASSES, 5)) == 4  # no more passes than knocks


def test_sequential_order():
    assert cs.make_plan(3, 4, cs.SEQUENTIAL) == [cs.Visit(0, 0, 4), cs.Visit(0, 1, 4), cs.Visit(0, 2, 4)]
    with pytest.raises(ValueError):
        cs.make_plan(3, 4, "spiral")
    with pytest.raises(ValueError):
        cs.make_plan(0, 4)


# ---------------------------------------------------------------- a whole session


def _load(directory) -> dict[str, np.ndarray]:
    with np.load(directory / ks.NPZ) as data:
        return {key: data[key] for key in data.files}


def test_full_simulated_session_gives_the_dataset_format(tmp_path):
    bench = Bench(tmp_path, per_point=3, passes=3)
    bench.run_to_end()
    bench.close()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["knocks.npz", "labels.jsonl", "raw.log", "session.json"]

    data = _load(tmp_path)
    n, s, w = 12, SMALL.imu_samples, SMALL.piezo_samples
    expected = {
        "xy_cm": ((n, 2), "float32"), "point_id": ((n,), "int16"), "knock_n": ((n,), "int32"), "t_ms": ((n,), "int64"),
        "src": ((n,), "<U2"), "imu_mg": ((n, 9, s, 3), "float32"), "imu_t_us": ((n, 9, s), "float32"),
        "piezo": ((n, w, 4), "int16"), "flags": ((n,), "<U64"), "accepted": ((n,), "bool"), "host_time": ((n,), "float64"),
        "imu_pre": ((), "int32"), "imu_post": ((), "int32"), "piezo_pre": ((), "int32"), "piezo_post": ((), "int32"),
        "imu_hz": ((), "float64"), "piezo_hz": ((), "float64"), "format_version": ((), "int32"),
    }  # fmt: skip
    assert set(data) == set(expected)  # exactly these keys
    for key, (shape, dtype) in expected.items():
        assert data[key].shape == shape, key
        assert data[key].dtype == np.dtype(dtype), key
    assert set(expected) == set(ks.NPZ_KEYS) | set(ks.NPZ_SCALARS)
    assert (int(data["imu_pre"]), int(data["imu_post"]), int(data["piezo_pre"]), int(data["piezo_post"])) == SMALL.sizes()
    assert (float(data["imu_hz"]), float(data["piezo_hz"]), int(data["format_version"])) == (400.0, 100_000.0, 1)

    assert data["accepted"].all() and list(data["knock_n"]) == list(range(1, 13))
    assert np.isfinite(data["imu_mg"]).all() and (data["flags"] == "ok").all()
    assert (np.diff(data["host_time"]) > 0).all() and data["host_time"][0] > 1_800_000_000
    assert (np.diff(data["t_ms"]) > 0).all()
    # Each knock carries the position it was asked for, in the order of the plan.
    asked = [v.point for v in bench.plan for _ in range(v.quota)]
    assert list(data["point_id"]) == asked
    assert np.allclose(data["xy_cm"], [(FOUR_POINTS[p].x_cm, FOUR_POINTS[p].y_cm) for p in asked])
    # ... and the simulated knock was really there: the nearest piezo triggered.
    for xy, src in zip(data["xy_cm"], data["src"]):
        nearest = int(np.argmin(np.linalg.norm(kc_checks.PIEZO_POS_CM - xy, axis=1)))
        assert src == f"P{nearest}"

    session = json.loads((tmp_path / ks.SESSION).read_text())
    assert session["format_version"] == 1 and session["complete"] is True
    assert (session["set"], session["person"], session["tool"], session["force"], session["note"]) == ("main", "A", "fingertip", "medium", "")
    assert session["settings"]["imu_pre"] == 4 and session["settings"]["piezo_post"] == 200 and session["settings"]["version"] == "test"
    assert kp.parse_line(session["settings_line"]) == SMALL
    assert [(p["index"], p["id"], p["x_cm"], p["y_cm"]) for p in session["points"]] == [(i, p.id, p.x_cm, p.y_cm) for i, p in enumerate(FOUR_POINTS)]
    assert session["order"]["mode"] == "passes" and session["order"]["seed"] == 7 and session["order"]["per_point"] == 3
    assert session["order"]["visits"] == [[v.pass_no, v.point, v.quota] for v in bench.plan]
    assert session["counts"]["accepted"] == 12 and session["counts"]["accepted_per_point"] == [3, 3, 3, 3]
    assert session["counts"]["damaged"] == 0 and session["counts"]["wanted"] == 12
    assert session["started"].startswith("20") and session["started_epoch"] == 1_800_000_000.0

    # raw.log is in the format of host/live and holds every line.
    entries = sources.load_log(tmp_path / ks.RAW_LOG)
    assert sum(1 for e in entries if e.text.startswith("K:")) == 12
    assert sum(1 for e in entries if e.text.startswith("P:")) == 12 * w
    assert (tmp_path / ks.RAW_LOG).read_text().startswith("## host log of knock_collect.py")


def test_the_person_is_told_what_to_do(tmp_path):
    bench = Bench(tmp_path, per_point=2, passes=1, settle_s=0.3)
    s = bench.session
    assert s.phase(bench.clock.now) == cs.NO_SETTINGS  # nothing received yet
    first = s.take_notices()
    assert first[0].kind == "target" and "knock 1 of 2" in first[0].text
    bench.step(0.05)  # the settings line arrives
    assert s.settings == SMALL and s.phase(bench.clock.now) == cs.SETTLE
    bench.step(0.3)
    assert s.phase(bench.clock.now) == cs.KNOCK
    bench.knock()
    assert s.phase(bench.clock.now) == cs.BUSY  # until `# ready`
    bench.step(0.1)
    assert s.phase(bench.clock.now) == cs.KNOCK  # same point: no need to move
    texts = [n.text for n in s.take_notices()]
    assert any("accepted, flags ok" in t for t in texts) and any("label ok" in t for t in texts)
    assert any("onset on all four" in t for t in texts) and any("knock 2 of 2" in t for t in texts)
    assert s.last.status == ks.ACCEPTED and s.last.check.onsets_found == 4 and not s.last.warn
    bench.close()


# ---------------------------------------------------------------- which knocks count


def test_a_knock_before_ready_or_right_after_a_target_change_is_ignored(tmp_path):
    bench = Bench(tmp_path, per_point=1, passes=1, settle_s=0.5)
    s = bench.session
    bench.knock()  # point one done: the target changes
    assert s.visit_index == 1 and s.phase(bench.clock.now) == cs.BUSY
    bench.step(0.1)  # `# ready` has come, but the hand is still on its way
    assert s.phase(bench.clock.now) == cs.SETTLE
    bench.knock(wait=False)
    bench.step(0.1)
    assert s.last.status == "ignored" and "too soon" in s.last.reason and s.ignored == 1 and s.visit_index == 1
    bench.knock()  # waits for green
    assert s.visit_index == 2 and len(s.labels) == 2
    # A knock whose `# ready` has not come: the firmware is not known to be armed.
    bench.wait_for(cs.KNOCK)
    lines = bench.sim.knock_lines((0.0, 0.0), 5000)
    s.fw_ready = False
    for text in lines:
        bench.feed(text)
    assert s.last.status == "ignored" and "ready" in s.last.reason
    bench.close()
    data = _load(tmp_path)
    assert len(data["accepted"]) == 2 and data["accepted"].all()  # ignored knocks are only in raw.log
    journal = ks.read_journal(tmp_path / ks.JOURNAL)
    assert [e["ev"] for e in journal].count("ignored") == 2
    assert sum(1 for e in sources.load_log(tmp_path / ks.RAW_LOG) if e.text.startswith("K:")) == 4


def test_pause_ignores_knocks(tmp_path):
    bench = Bench(tmp_path, per_point=2, passes=1)
    s = bench.session
    bench.knock()
    bench.wait_for(cs.KNOCK)
    assert s.toggle_pause(bench.clock.now) is True and s.phase(bench.clock.now) == cs.PAUSED
    bench.knock(wait=False)
    bench.step(0.2)
    assert s.last.status == "ignored" and s.last.reason == "paused" and len(s.labels) == 1
    assert s.toggle_pause(bench.clock.now) is False
    assert s.phase(bench.clock.now) == cs.SETTLE  # a key was pressed: wait a moment
    bench.knock()
    assert len(s.labels) == 2 and s.done_in_visit == 0 and s.visit_index == 1
    bench.close()
    assert len(_load(tmp_path)["accepted"]) == 2


def test_undo_rejects_the_last_knock_and_asks_again(tmp_path):
    bench = Bench(tmp_path, per_point=2, passes=1)
    s = bench.session
    assert s.undo(bench.clock.now) is None  # nothing yet
    bench.knock()
    bench.knock()  # the visit is complete, the target has moved on
    first_point = bench.plan[0].point
    assert s.visit_index == 1
    undone = s.undo(bench.clock.now)
    assert undone.knock_n == 2 and s.visit_index == 0 and s.done_in_visit == 1 and s.target == FOUR_POINTS[first_point]
    bench.step(0.1)  # `# ready` of the knock before
    assert s.phase(bench.clock.now) == cs.SETTLE  # a key was pressed: wait a moment
    bench.knock()
    assert s.visit_index == 1 and s.done_in_visit == 0
    # Twice in a row goes two knocks back.
    s.undo(bench.clock.now)
    s.undo(bench.clock.now)
    assert s.visit_index == 0 and s.done_in_visit == 0
    bench.run_to_end()
    bench.close()
    data = _load(tmp_path)
    assert list(data["accepted"]) == [False, False, False] + [True] * 8
    assert list(data["point_id"][:5]) == [first_point] * 5  # rejected knocks stay, with their label
    counts = json.loads((tmp_path / ks.SESSION).read_text())["counts"]
    assert (counts["accepted"], counts["rejected"], counts["stored"]) == (8, 3, 11)


def test_skip_this_visit_or_the_whole_point(tmp_path):
    bench = Bench(tmp_path, per_point=2, passes=2)  # one knock per visit, 8 visits
    s = bench.session
    first, second = bench.plan[0].point, bench.plan[1].point
    assert s.skip(bench.clock.now) == [0] and s.visit_index == 1  # only this pass
    later = [i for i, v in enumerate(bench.plan) if v.point == second]
    assert s.skip(bench.clock.now, whole_point=True) == later and s.visit_index == 2
    assert s.quota_per_point()[second] == 0 and s.quota_per_point()[first] == 1
    bench.run_to_end()
    bench.close()
    data = _load(tmp_path)
    got = Counter(int(p) for p in data["point_id"])
    assert got[first] == 1 and got[second] == 0 and sum(got.values()) == 5
    session = json.loads((tmp_path / ks.SESSION).read_text())
    assert session["skipped_visits"] == sorted([0] + later) and session["complete"] is True
    assert s.skip(bench.clock.now) == []  # nothing left to skip


def test_a_damaged_knock_is_not_counted_and_the_session_goes_on(tmp_path):
    bench = Bench(tmp_path, per_point=2, passes=1)
    s = bench.session
    bench.knock(damage=kc_sim.DROP)
    assert s.last.status == ks.DAMAGED and "E line says" in s.last.reason and s.done_in_visit == 0
    bench.knock(damage=kc_sim.MERGE)
    assert s.last.status == ks.DAMAGED and s.done_in_visit == 0 and s.assembler.bad_lines == 1
    bench.knock(damage=kc_sim.CUT)  # no E line: closed by `# ready`
    bench.step(0.2)
    assert s.last.status == ks.DAMAGED and "no E line" in s.last.reason
    bench.knock()
    assert s.last.status == ks.ACCEPTED and s.done_in_visit == 1
    # A damaged accelerometer row: the arrays can be filled, the knock stays as not accepted.
    bench.wait_for(cs.KNOCK)
    lines = bench.sim.knock_lines((s.target.x_cm, s.target.y_cm), 9000)
    del lines[3]
    for text in lines:
        bench.feed(text)
    assert s.last.status == ks.DAMAGED and s.labels[-1].stored and s.done_in_visit == 1
    # The `K:` line lost: nothing to store, but the person is told.
    bench.feed("# ready")
    bench.wait_for(cs.KNOCK)
    for text in bench.sim.knock_lines((0.0, 0.0), 9500)[1:]:
        bench.feed(text)
    assert s.last.status == ks.DAMAGED and "no K line" in s.last.reason and not s.labels[-1].stored
    bench.feed("# ready")
    bench.run_to_end()
    bench.close()
    data = _load(tmp_path)
    counts = json.loads((tmp_path / ks.SESSION).read_text())["counts"]
    assert counts["accepted"] == 8 and counts["damaged"] == 5 and counts["stored"] == len(data["accepted"])
    assert int(data["accepted"].sum()) == 8 and int((~data["accepted"]).sum()) == counts["stored"] - 8 >= 1
    damaged = np.flatnonzero(~data["accepted"])
    assert np.isnan(data["imu_mg"][damaged]).any()  # the lost row is NaN


def test_firmware_with_other_window_sizes_is_not_recorded(tmp_path):
    bench = Bench(tmp_path, per_point=1, passes=1)
    s = bench.session
    bench.knock()
    other = kp.Settings("test", imu_pre=4, imu_post=8, piezo_pre=50, piezo_post=100)
    bench.feed(other.line())
    assert s.phase(bench.clock.now) == cs.MISMATCH and s.settings == SMALL
    assert any(n.kind == "warn" and "window sizes" in n.text for n in s.take_notices())
    sim = kc_sim.CollectSim(other, seed=5)
    for text in sim.knock_lines((0.0, 0.0), 100):
        bench.feed(text)
    assert s.last.status == "ignored" and len(s.labels) == 1
    bench.feed(SMALL.line())
    bench.run_to_end()
    bench.close()
    assert _load(tmp_path)["piezo"].shape == (4, 300, 4)


# ---------------------------------------------------------------- resume, rebuild


def _resume(directory, **kwargs) -> Bench:
    meta = json.loads((directory / ks.SESSION).read_text())
    points, plan = cs.plan_from_meta(meta)
    bench = Bench(directory, points=points, plan=plan, resumed=ks.load_session_state(directory), **kwargs)
    bench.session.meta = meta
    return bench


def test_quit_and_resume_continues_where_it_stopped(tmp_path):
    bench = Bench(tmp_path, per_point=3, passes=3)
    for _ in range(5):
        bench.knock()
    bench.session.undo(bench.clock.now)
    bench.session.skip(bench.clock.now)
    where = (bench.session.visit_index, bench.session.done_in_visit)
    bench.close()
    before = _load(tmp_path)
    assert len(before["accepted"]) == 5 and json.loads((tmp_path / ks.SESSION).read_text())["complete"] is False

    again = _resume(tmp_path)
    s = again.session
    assert (s.visit_index, s.done_in_visit) == where and s.settings == SMALL and len(s.stored) == 5
    assert s.phase(again.clock.now) == cs.NO_SETTINGS  # the board has to speak first
    again.sim.count = 5
    again.run_to_end()
    again.close()
    data = _load(tmp_path)
    assert len(data["accepted"]) == 12 - 1 + 1 and int(data["accepted"].sum()) == 12 - 1  # one visit skipped, one knock undone
    for key in before:
        if before[key].ndim:
            assert np.array_equal(data[key][:5], before[key]), key
    assert list(data["knock_n"]) == list(range(1, 13))
    assert again.plan == bench.plan
    # One log, with times that go on, and one journal.
    text = (tmp_path / ks.RAW_LOG).read_text()
    assert text.count("## host log of knock_collect.py") == 1 and text.count("## continued") == 1
    times = [e.t for e in sources.load_log(tmp_path / ks.RAW_LOG)]
    assert times == sorted(times)
    events = [e["ev"] for e in ks.read_journal(tmp_path / ks.JOURNAL)]
    assert events.count("started") == 1 and events.count("resumed") == 1 and events.count("closed") == 2


def test_rebuild_from_the_log_and_the_journal_gives_the_same_file(tmp_path):
    bench = Bench(tmp_path, per_point=2, passes=2)
    bench.knock()
    bench.knock(damage=kc_sim.DROP)
    bench.knock()
    bench.session.undo(bench.clock.now)
    bench.step(0.2)
    bench.session.toggle_pause(bench.clock.now)
    bench.knock(wait=False)
    bench.step(0.2)
    bench.session.toggle_pause(bench.clock.now)
    bench.session.skip(bench.clock.now)
    bench.run_to_end()
    bench.close()
    live = _load(tmp_path)
    counts = json.loads((tmp_path / ks.SESSION).read_text())["counts"]
    (tmp_path / ks.NPZ).unlink()
    state = ks.rebuild(tmp_path)
    again = _load(tmp_path)
    assert set(again) == set(live) and state.unmatched == 0 and len(state.stored) == len(live["accepted"])
    for key in live:
        assert again[key].dtype == live[key].dtype and np.array_equal(again[key], live[key], equal_nan=live[key].dtype.kind == "f"), key
    assert not again["accepted"].all() and again["accepted"].any()
    after = json.loads((tmp_path / ks.SESSION).read_text())["counts"]
    assert {k: after[k] for k in ("knocks", "stored", "accepted", "rejected", "damaged")} == {
        k: counts[k] for k in ("knocks", "stored", "accepted", "rejected", "damaged")
    }


def test_after_a_crash_only_the_knock_in_progress_is_lost(tmp_path):
    bench = Bench(tmp_path, per_point=3, passes=1)
    for _ in range(4):
        bench.knock()
    bench.session.undo(bench.clock.now)
    bench.knock()
    # The next knock is half-way through when the program dies:
    # no close(), the knocks.npz on the disk is the one of the last target change.
    bench.wait_for(cs.KNOCK)
    lines = bench.sim.knock_lines((0.0, 0.0), 7000)
    for text in lines[:40]:
        bench.feed(text)
    with open(tmp_path / ks.JOURNAL, "a") as fh:
        fh.write('{"ev":"knock","log_li')  # and the journal entry was cut off
    assert len(_load(tmp_path)["accepted"]) == 3  # stale
    state = ks.rebuild(tmp_path)
    data = _load(tmp_path)
    assert len(state.stored) == 5 and list(data["accepted"]) == [True, True, True, False, True]
    assert list(data["knock_n"]) == [1, 2, 3, 4, 5]
    # ... and the session can go on from there.
    again = _resume(tmp_path, per_point=3, passes=1)
    assert again.session.visit_index == 1 and again.session.done_in_visit == 1
    again.sim.count = 6
    again.run_to_end()
    again.close()
    final = _load(tmp_path)
    assert int(final["accepted"].sum()) == 12 and np.array_equal(final["piezo"][:5], data["piezo"])
    assert ks.read_journal(tmp_path / ks.JOURNAL)[-1]["ev"] == "closed"  # the cut-off entry did not spoil the next ones


def test_rebuild_needs_only_the_log_and_the_journal(tmp_path):
    bench = Bench(tmp_path, per_point=1, passes=1)
    bench.run_to_end()
    bench.close()
    live = _load(tmp_path)
    (tmp_path / ks.NPZ).unlink()
    (tmp_path / ks.SESSION).unlink()
    ks.rebuild(tmp_path)
    again = _load(tmp_path)
    assert all(np.array_equal(again[k], live[k]) for k in live)
    empty = tmp_path / "empty"
    empty.mkdir()
    (empty / ks.RAW_LOG).write_text("0.0\tport\t# status nothing\n")
    with pytest.raises(ValueError, match="no settings line"):
        ks.rebuild(empty)


def test_journal_reader_passes_over_what_it_does_not_understand(tmp_path):
    path = tmp_path / ks.JOURNAL
    path.write_text(
        '{"ev":"started"}\nnot json\n[1,2]\n{"ev":"knock","log_line":3}\n{"ev":"undo","log_line":99}\n{"ev":"later version","x":1}\n'
        '{"ev":"knock","log_line":5,"knock_n":1,"visit":0,"point":2,"x_cm":1,"y_cm":2,"host_time":3,"status":"accepted","stored":true}\n'
        '{"ev":"skip","visits":[4,5]}\n{"ev":"undo","log_line":5}\n{"ev":"kno'
    )
    state = ks.replay_journal(ks.read_journal(path))
    assert len(state.labels) == 1 and state.labels[0].undone and state.skipped == {4, 5}


# ---------------------------------------------------------------- the checks


def _windows(pos, strength=1.0, settings=kp.DEFAULT_SETTINGS):
    sim = kc_sim.CollectSim(settings, seed=11)
    imu, piezo, src = sim.windows(pos, strength)
    return imu, piezo, src, settings


def test_label_check_passes_near_the_target_and_warns_far_from_it():
    imu, piezo, _, s = _windows((10.0, 6.0))
    near = kc_checks.check_knock(imu, piezo, s.imu_pre, s.piezo_pre, (12.0, 8.0))
    assert near.strongest == 3 and near.label_ok and near.cells < 0.3 and "label ok" in near.label_text()
    assert 700 < near.peaks_mg[3] < 1100  # gravity is taken out: this is the knock, not 1 g
    far = kc_checks.check_knock(imu, piezo, s.imu_pre, s.piezo_pre, (-12.0, -8.0))
    assert far.strongest == 3 and not far.label_ok and far.cells > 2 and "LABEL?" in far.label_text()
    # About one cell: the neighbouring cell's sensor is still fine, the one after is not.
    assert kc_checks.check_knock(imu, piezo, s.imu_pre, s.piezo_pre, (4.0, 4.0)).label_ok
    assert not kc_checks.check_knock(imu, piezo, s.imu_pre, s.piezo_pre, (-4.0, 4.0)).label_ok
    assert not kc_checks.check_knock(imu, piezo, s.imu_pre, s.piezo_pre, (12.0, -4.0)).label_ok


def test_label_check_in_a_session_warns_but_does_not_reject(tmp_path):
    bench = Bench(tmp_path, per_point=2, passes=1)
    s = bench.session
    target = s.target
    bench.knock(pos=(-target.x_cm, -target.y_cm))  # the wrong corner
    assert s.last.status == ks.ACCEPTED and not s.last.check.label_ok and s.last.warn and s.done_in_visit == 1
    assert any(n.kind == "warn" and "LABEL?" in n.text for n in s.take_notices())
    s.undo(bench.clock.now)  # the person decides
    assert s.done_in_visit == 0
    bench.close()


def test_peaks_ignore_missing_sensors():
    imu, piezo, _, s = _windows((0.0, 0.0))
    imu[8] = np.nan  # the nearest sensor sent nothing
    check = kc_checks.check_knock(imu, piezo, s.imu_pre, s.piezo_pre, (0.0, 0.0))
    assert check.missing == (8,) and np.isnan(check.peaks_mg[8]) and check.strongest in (0, 2, 4, 6)
    assert "no data from I8" == check.sensors_text()
    nothing = kc_checks.check_knock(np.full_like(imu, np.nan), piezo, s.imu_pre, s.piezo_pre, (0.0, 0.0))
    assert nothing.strongest is None and not nothing.label_ok and "no accelerometer data" in nothing.label_text()


def test_piezo_clipping_and_onsets():
    imu, piezo, src, s = _windows((12.0, -4.0))
    check = kc_checks.check_knock(imu, piezo, s.imu_pre, s.piezo_pre, (12.0, -4.0))
    assert src == "P0" and check.clipped == () and check.onsets_found == 4
    # The trigger channel's onset is at the trigger; the others later by distance / 300 m/s.
    onsets = np.array(check.onsets)
    d = np.linalg.norm(kc_checks.PIEZO_POS_CM - np.array([12.0, -4.0]), axis=1)
    expected = (d - d[0]) / 100 / 300 * s.piezo_hz
    assert abs(onsets[0]) < 6 and np.allclose(onsets - onsets[0], expected, atol=6)
    assert "onset on all four" in check.piezo_text() and "no channel clipped" in check.piezo_text()

    imu, piezo, _, _ = _windows((12.0, -4.0), strength=3.0)
    hard = kc_checks.check_knock(imu, piezo, s.imu_pre, s.piezo_pre, (12.0, -4.0))
    assert 0 in hard.clipped and piezo.min() == 0 and piezo.max() == 4095 and "clipped (P0" in hard.piezo_text()

    # The check uses the guard of capture.py: an onset 40 samples before the
    # trigger (inside the guard) is found where it is, on the channel that triggered.
    assert kc_checks.capture.onset_baseline_len(s.piezo_pre) == s.piezo_pre - kc_checks.capture.ONSET_GUARD_SAMPLES
    early = piezo.copy()
    early[s.piezo_pre - 40 : s.piezo_pre, 0] = early[: s.piezo_pre - 50, 0].mean() + 30
    assert -41.0 < kc_checks.piezo_onsets(early, s.piezo_pre)[0] <= -40.0

    quiet = piezo.copy()
    quiet[:, 2] = 2040  # a dead channel
    quiet[500, 2] = 2100  # with a one-sample spike, which is not an onset
    dead = kc_checks.check_knock(imu, quiet, s.imu_pre, s.piezo_pre, (12.0, -4.0))
    assert dead.onsets_found == 3 and np.isnan(dead.onsets[2]) and "NO ONSET on P2" in dead.piezo_text()


def test_a_sensor_that_stays_without_data_is_called_out(tmp_path):
    bench = Bench(tmp_path / "one", per_point=8, passes=1)
    s = bench.session

    def knock(missing=()):
        bench.wait_for(cs.KNOCK)
        for text in bench.sim.knock_lines((s.target.x_cm, s.target.y_cm), 100, missing=missing):
            bench.feed(text)
        bench.feed("# ready")
        return [text for text in s.last.lines() if "in a row" in text]

    s.take_notices()
    assert knock((5,)) == [] and "no data from I5" in s.last.lines()
    assert knock((5, 7)) == []
    assert knock((5,)) == ["no data from I5 in 3 knocks in a row: pause (P), reset the board"]
    assert [n.text for n in s.take_notices() if n.kind == "warn" and "in a row" in n.text] == s.last.lines()[-1:]
    # Red in the window, like every line that begins so.
    assert ("warn", s.last.lines()[-1]) in kc_view.panel_lines(s, bench.clock.now)
    assert "I5 in 4 knocks" in knock((5,))[0]
    assert knock() == []
    assert knock((5,)) == []
    bench.close()


# ---------------------------------------------------------------- summary


def test_summary_counts_per_point_clipping_and_missing_sensors(tmp_path):
    bench = Bench(tmp_path / "one", per_point=2, passes=1)
    s = bench.session
    bench.knock()
    s.undo(bench.clock.now)
    bench.knock(damage=kc_sim.DROP)
    bench.knock(strength=3.0)  # clips
    bench.wait_for(cs.KNOCK)
    for text in bench.sim.knock_lines((s.target.x_cm, s.target.y_cm), 100, missing=(6,)):
        bench.feed(text)
    bench.feed("# ready")
    bench.run_to_end()
    bench.close()
    summary = kc_summary.summarize(tmp_path / "one")
    first = bench.plan[0].point
    row = next(r for r in summary.rows if r.point == first)
    assert (row.accepted, row.rejected, row.damaged) == (2, 1, 1) and len(summary.rows) == 4
    assert summary.accepted == 8 and summary.has_journal and summary.missing[6] == 1 and sum(summary.missing) == 1
    assert max(summary.clipped) == 1
    text = kc_summary.format_summary(summary)
    assert "accepted" in text and "rejected" in text and "I6 1 (12.5 %)" in text and "set main, person A" in text

    # Without the journal the arrays still give accepted / not accepted.
    (tmp_path / "one" / ks.JOURNAL).unlink()
    bare = kc_summary.summarize(tmp_path / "one")
    row = next(r for r in bare.rows if r.point == first)
    assert (row.accepted, row.not_accepted) == (2, 1) and "cannot be told apart" in kc_summary.format_summary(bare)
    assert "all 2 sessions: " in kc_summary.format_total([summary, bare])
