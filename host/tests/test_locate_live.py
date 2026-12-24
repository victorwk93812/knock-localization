"""The live part of Benchmark 2 (host/locate: train, live, live-eval, to-log),
headless: SDL's dummy drivers, no serial port, SYNTHETIC knocks only (they
prove the code, not the method)."""

from __future__ import annotations

import io
import json
import os
from dataclasses import replace
from pathlib import Path

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"

import numpy as np  # noqa: E402
import pygame  # noqa: E402
import pytest  # noqa: E402

import evaluation  # noqa: E402
import features as feat  # noqa: E402
import kc_protocol as kp  # noqa: E402
import kc_session as cs  # noqa: E402
import kc_sim  # noqa: E402
import kc_store as ks  # noqa: E402
import knock_collect  # noqa: E402
import knock_stream  # noqa: E402
import knockset  # noqa: E402
import live_app  # noqa: E402
import live_estimate  # noqa: E402
import live_eval  # noqa: E402
import live_view  # noqa: E402
import locate_cli  # noqa: E402
import locate_helpers as helpers  # noqa: E402
import methods  # noqa: E402
import sources  # noqa: E402
import synthetic  # noqa: E402
import trained  # noqa: E402
from collect_helpers import FakeClock  # noqa: E402
from evaluate import Command  # noqa: E402

PLATE = synthetic.PlateModel(gain_sigma=0.05, seed=3)


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    """Two small synthetic sessions (main, 3 knocks per point; another set,
    1 per point) and the main one loaded."""
    root = tmp_path_factory.mktemp("sessions")
    main = synthetic.write(root, PLATE, replace(synthetic.SessionSpec(), name="syn_main", knocks_per_point=3, seed=1))
    other = synthetic.write(root, PLATE, replace(synthetic.SessionSpec(), name="syn_other", set="other", person="B", knocks_per_point=1, seed=2))
    return {"root": root, "main": main, "other": other, "knocks": knockset.load([main, other])}


@pytest.fixture(scope="module")
def models(data, tmp_path_factory):
    """One model per kind of input, trained and written."""
    out = tmp_path_factory.mktemp("models")
    paths = {}
    for name in ("2a", "2c", "2d-knn-imu", "2d-knn"):
        paths[name] = trained.save(trained.train(data["knocks"], name, folds=3), out / f"model_{name}")[0]
    return paths


@pytest.fixture(scope="module")
def stream(data, tmp_path_factory):
    """The other session as a log of firmware lines, with its labels."""
    out = tmp_path_factory.mktemp("stream")
    made = knock_stream.write_log(data["other"], out, limit=8)
    return {"dir": out, "made": made, "session": data["other"], "knocks": knockset.load([data["other"]])}


def raw_knocks(log: Path) -> list[kp.RawKnock]:
    knocks, _, _ = ks.read_knocks(sources.load_log(log))
    return [knocks[k] for k in sorted(knocks)]


# ---------------------------------------------------- features and methods


def test_extract_windows_is_what_extract_computes(data):
    k = data["knocks"].take(np.arange(6))
    a = feat.extract(k)
    b = feat.extract_windows(k.imu_mg, k.piezo, k.imu_pre, k.piezo_pre, k.piezo_hz)
    for name in feat.Features.__dataclass_fields__:
        assert np.array_equal(getattr(a, name), getattr(b, name), equal_nan=True), name
    none = feat.extract_windows(k.imu_mg, None, k.imu_pre, k.piezo_pre, k.piezo_hz)
    assert np.array_equal(none.amp, a.amp)
    assert np.isnan(none.onset_us).all() and np.isnan(none.piezo_peak).all() and not none.piezo_clipped.any()


def test_accelerometer_only_methods_do_not_read_the_piezos(data):
    names = [m.name for m in methods.imu_only_methods()]
    assert names == ["b1", "2a", "2b", "2b+gains", "2d-knn-imu", "2d-gp-imu", "2d-mlp-imu"]
    assert all(m.imu_only for m in methods.imu_only_methods())
    assert not methods.make_method("2c").imu_only and not methods.make_method("2d-knn").imu_only
    assert methods.make_method("floor").inputs == ("label",)
    assert [m.name for m in methods.default_methods()] == ["floor", "b1", "2a", "2b", "2b+gains", "2c", "2d-knn", "2d-gp", "2d-mlp"]
    assert methods.method_names()[-3:] == ["2d-knn-imu", "2d-gp-imu", "2d-mlp-imu"]
    with pytest.raises(ValueError, match="unknown method"):
        methods.make_method("2z")

    table = helpers.table(data["knocks"].take(np.arange(60)))
    spoiled = replace(table.features, onset_us=np.full_like(table.features.onset_us, np.nan), piezo_peak=np.full_like(table.features.piezo_peak, np.nan))
    blind = methods.Table(spoiled, table.xy_cm, table.point, table.index)
    for name in ("2a", "2d-knn-imu"):
        method = methods.make_method(name).fit(table)
        assert np.array_equal(method.predict(table), method.predict(blind))
        assert np.isfinite(method.predict(blind)).all()
    assert np.isnan(methods.make_method("2d-knn").fit(table).predict(blind)).all()


def test_evaluate_with_imu_only_rows(data, tmp_path):
    result = evaluation.run(data["knocks"], evaluation.EvalConfig(folds=3, imu_only=True, methods=None))
    rows = list(result.results["splits"]["random"]["methods"])
    assert rows == ["floor", "b1", "2a", "2b", "2b+gains", "2d-knn-imu", "2d-gp-imu", "2d-mlp-imu"]
    assert result.results["config"]["imu_only"] is True
    # By name, an -imu row can stand beside the full one.
    out = io.StringIO()
    code = locate_cli.main(["evaluate", str(data["root"]), "--out", str(tmp_path / "run"), "--methods", "2d-knn,2d-knn-imu", "--folds", "3", "--no-plots"], out)
    assert code == 0
    saved = json.loads((tmp_path / "run" / "results.json").read_text())
    assert list(saved["splits"]["leave-points-out"]["methods"]) == ["2d-knn", "2d-knn-imu"]


# ------------------------------------------------------------------- train


def test_model_file_round_trip(data, models, tmp_path):
    for name, path in models.items():
        model = trained.load(path)
        assert model.name == name and model.synthetic
        assert model.info["load"]["largest_difference_cm"] == 0.0
        # The method read back answers like one fitted directly.
        main = data["knocks"].take(np.flatnonzero(data["knocks"].set == "main"))
        direct = methods.make_method(name).fit(helpers.table(main))
        test = helpers.table(data["knocks"].take(np.flatnonzero(data["knocks"].set == "other")))
        assert np.allclose(model.method.predict(test), direct.predict(test), equal_nan=True)


def test_model_description(data, models):
    path = models["2d-knn-imu"]
    info = json.loads(path.with_suffix(".json").read_text())
    with np.load(path, allow_pickle=False) as npz:  # no pickled object in it
        assert json.loads(str(npz["meta"][()])) == info
        assert npz["check_xy"].shape == (105, 2)
    assert info["method"] == "2d-knn-imu" and info["inputs"] == ["imu"] and info["imu_only"] is True
    assert info["dataset_format"] == 1 and info["synthetic"] is True
    assert info["windows"] == {"imu_pre": 4, "imu_post": 16, "piezo_pre": 100, "piezo_post": 1000, "imu_hz": 400.0, "piezo_hz": 100000.0}
    assert info["features"]["onset_k_sigma"] == feat.FeatureConfig().onset_k_sigma and info["features"]["gains"] is None
    assert [(s["name"], s["knocks"], s["fitted_on"]) for s in info["sessions"]] == [("syn_main", 105, True), ("syn_other", 35, False)]
    assert info["knocks"] == {"given": 140, "fitted": 105, "without_estimate_when_fitted": 0}
    assert info["params"]["k"] >= 1
    cv = info["cross_validation"]["splits"]
    assert set(cv) == {"random", "leave-points-out", "robust:other"}  # one person: no leave-person-out
    assert "leave-person-out" in info["cross_validation"]["skipped"]
    assert 0 < cv["leave-points-out"]["metrics"]["median_cm"] < 10
    # Base names only: no directory of this machine anywhere in the file.
    text = path.with_suffix(".json").read_text()
    assert str(data["root"]) not in text and str(Path.home()) not in text


def test_train_options_and_refusals(data, tmp_path):
    with pytest.raises(trained.ModelError, match="reference line"):
        trained.train(data["knocks"], "floor")
    with pytest.raises(trained.ModelError, match="unknown method"):
        trained.train(data["knocks"], "nope")
    everything = trained.train(data["knocks"], "2a", fit_on="all", folds=3)
    assert everything.info["knocks"]["fitted"] == 140 and all(s["fitted_on"] for s in everything.info["sessions"])
    # Options of the features travel with the model.
    cfg = feat.FeatureConfig(gains=(1.0,) * 8 + (2.0,), onset_band_hz=(2000.0, 8000.0))
    path = trained.save(trained.train(data["knocks"], "2c", cfg, folds=3, time_source="xcorr"), tmp_path / "banded")[0]
    assert path.name == "banded.npz"
    back = trained.load(path)
    assert back.features.gains == cfg.gains and back.features.onset_band_hz == (2000.0, 8000.0) and back.features.xcorr is True
    assert back.method.source == "xcorr"


def test_load_refuses_what_it_cannot_reproduce(models, tmp_path):
    with np.load(models["2a"], allow_pickle=False) as npz:
        arrays = {name: npz[name] for name in npz.files}
    moved = dict(arrays, check_xy=arrays["check_xy"] + 0.5)
    np.savez_compressed(tmp_path / "moved.npz", **moved)
    with pytest.raises(trained.ModelError, match="differ by up to 0.500 cm"):
        trained.load(tmp_path / "moved.npz")
    meta = json.loads(str(arrays["meta"][()]))
    np.savez_compressed(tmp_path / "newer.npz", **dict(arrays, meta=np.array(json.dumps(dict(meta, model_version=99)))))
    with pytest.raises(trained.ModelError, match="model version 99"):
        trained.load(tmp_path / "newer.npz")
    np.savez_compressed(tmp_path / "other.npz", x=np.arange(3))
    with pytest.raises(trained.ModelError, match="not a model file"):
        trained.load(tmp_path / "other.npz")
    (tmp_path / "text.npz").write_text("hello")
    with pytest.raises(trained.ModelError, match="cannot be read"):
        trained.load(tmp_path / "text.npz")


# ------------------------------------------------------------------ to-log


def test_to_log_gives_the_knocks_back(stream, tmp_path):
    made, knocks = stream["made"], stream["knocks"]
    assert made["knocks"] == 8 and made["labelled"] == 8 and made["synthetic"] is True
    head = made["log"].read_text().splitlines()[0]
    assert knock_stream.SYNTHETIC_MARK in head
    raw = raw_knocks(made["log"])
    assert len(raw) == 8 and not any(k.damaged for k in raw)
    for j, knock in enumerate(raw):
        imu, _, piezo = knock.arrays()
        assert np.array_equal(piezo, knocks.piezo[j])
        assert np.allclose(imu, knocks.imu_mg[j], atol=0.5)  # whole mg on the line
        assert 0.39 < knock.t_end - knock.t_host < 0.41
    journal = ks.read_journal(made["labels"])
    assert journal[0]["synthetic"] is True
    labels = ks.replay_journal(journal).labels
    assert [k.log_line for k in labels] == [k.log_line for k in raw]
    assert np.allclose([(k.x_cm, k.y_cm) for k in labels], knocks.xy_cm[:8])
    with pytest.raises(ValueError, match="exists already"):
        knock_stream.write_log(stream["session"], stream["dir"])


# ---------------------------------------------------------------- estimate


def test_live_estimate_is_the_offline_estimate(stream, models):
    raw = raw_knocks(stream["made"]["log"])
    offline = helpers.table(stream["knocks"].take(np.arange(8)))
    for name, path in models.items():
        model = trained.load(path)
        estimator = live_estimate.Estimator(model)
        want = model.method.predict(offline)
        for j, knock in enumerate(raw):
            got = estimator.estimate(knock, offline=True)
            assert got.ok, (name, got.reason)
            # The lines carry whole mg; the session had fractions.
            assert np.allclose(got.xy_cm, want[j], atol=0.05), name
            assert got.zone in range(9) and got.reason == "" and got.flags == "ok"
            assert got.receive_s == pytest.approx(0.4, abs=0.01) and 0 <= got.compute_s < 5


def _knock_lines(settings: kp.Settings, pos=(3.0, 2.0), **kwargs) -> list[str]:
    return kc_sim.CollectSim(settings, seed=5).knock_lines(pos, 1000, **kwargs)


def _assemble(lines: list[str], settings: kp.Settings | None) -> kp.RawKnock:
    assembler = kp.KnockAssembler()
    if settings is not None:
        assembler.feed(settings, 0, 0.0)
    done: list[kp.RawKnock] = []
    for i, text in enumerate(lines):
        done += assembler.feed(kp.parse_line(text), i + 1, 1.0 + i * 1e-4)
    done += assembler.finish()
    assert len(done) == 1
    return done[0]


def test_no_estimate_and_its_reasons(models):
    by_name = {name: trained.load(path) for name, path in models.items()}
    settings = live_app.sim_settings(by_name["2a"])
    whole = _knock_lines(settings)
    imu_only, regression, tdoa = (live_estimate.Estimator(by_name[n]) for n in ("2d-knn-imu", "2d-knn", "2c"))

    assert imu_only.estimate(_assemble(whole, settings)).ok

    damaged = imu_only.estimate(_assemble(whole[:700] + whole[701:], settings))
    assert not damaged.ok and damaged.reason.startswith("damaged on the link") and damaged.xy_cm is None and damaged.zone is None

    assert imu_only.estimate(_assemble(whole, None)).reason == "no settings line from the firmware yet"

    other = replace(settings, imu_post=12)
    differ = imu_only.estimate(_assemble(_knock_lines(other), other))
    assert "windows differ" in differ.reason and "imu_post 12 (model: 16)" in differ.reason
    # A model of the accelerometers does not care about the piezo window.
    shorter = replace(settings, piezo_post=500)
    assert imu_only.estimate(_assemble(_knock_lines(shorter), shorter)).ok
    assert "piezo_post 500" in tdoa.estimate(_assemble(_knock_lines(shorter), shorter)).reason

    # A sensor without rows: the regression was trained with it; the centroid leaves it out.
    lacking = _assemble(_knock_lines(settings, missing=(4,)), settings)
    answer = imu_only.estimate(lacking)
    assert not answer.ok and "no data from I4" in answer.reason and "no data from I4" in answer.notes
    centroid = live_estimate.Estimator(by_name["2a"]).estimate(lacking)
    assert centroid.ok and "no data from I4" in centroid.notes

    # No piezo rows (the firmware's no_piezo): accelerometers answer, the others say why not.
    rows = [text for text in whole if text.startswith(("K:", "I:"))]
    no_piezo = _assemble(rows + [f"E:1,{len(rows) - 1},0,no_piezo"], settings)
    answer = imu_only.estimate(no_piezo)
    assert answer.ok and "flags no_piezo" in answer.notes and "no piezo rows: accelerometers only" in answer.notes
    for estimator in (regression, tdoa):
        refused = estimator.estimate(no_piezo)
        assert not refused.ok and "no piezo rows" in refused.reason

    # Quiet piezo channels: no arrival time.
    flat = [text if not text.startswith("P:") else f"P:{text[2:].split(',')[0]},1900,1900,1900,1900" for text in whole]
    quiet = _assemble(flat, settings)
    assert "arrival time on 0 of 4 discs" in tdoa.estimate(quiet).reason
    assert "no arrival time on P0, P1, P2, P3" in regression.estimate(quiet).reason
    assert imu_only.estimate(quiet).ok

    # A clipped input is passed on as a note.
    hard = _assemble(_knock_lines(settings, pos=(12.5, -5.0), strength=6.0), settings)
    noted = regression.estimate(hard)
    assert noted.clipped and any("clipped" in note for note in noted.notes) and "flags" not in " ".join(noted.notes)


# ------------------------------------------------------- the live programs


def _replay_items(log: Path, clock: FakeClock):
    """The lines of a log as they would come from the port: the clock is
    moved to each line's time first."""
    for entry in sources.load_log(log):
        clock.now = 100.0 + entry.t
        yield sources.Line(clock.now, sources.REPLAY, entry.text)
    clock.now += 1.0
    yield None


def test_live_text_mode_logs_and_reports(stream, models, tmp_path):
    clock = FakeClock()
    model = trained.load(models["2d-knn-imu"])
    log = ks.RawLog(tmp_path / "live.log", clock.now, program="test")
    state = live_app.LiveState(live_estimate.Estimator(model, clock), log, trail=3)
    driver = live_app.LiveDriver(state, clock)
    out = io.StringIO()
    live_app.run_text(driver, _replay_items(stream["made"]["log"], clock), out)
    state.close(clock.now)
    printed = [line for line in out.getvalue().splitlines() if line.startswith("knock ")]
    assert len(printed) == 8 and all(" cm  zone " in line and "ms from its first line (lines 400 ms" in line for line in printed)
    assert "firmware: synthetic" in out.getvalue()
    assert state.counts() == {"knocks": 8, "estimated": 8, "no_estimate": 0, "bad_lines": 0}
    assert len(state.trail) == 4 and state.last is state.estimates[-1]
    summary = state.summary()
    assert summary["total_s"]["n"] == 8 and summary["receive_s"]["median"] == pytest.approx(0.4, abs=0.01)
    assert "8 knocks: 8 with an estimate, 0 without" in live_app.summary_text(summary)
    # Every line is in the log, and the log gives the same knocks again.
    assert len(sources.load_log(tmp_path / "live.log")) == len(sources.load_log(stream["made"]["log"]))
    again = [live_estimate.Estimator(model).estimate(k, offline=True).xy_cm for k in raw_knocks(tmp_path / "live.log")]
    assert again == [e.xy_cm for e in state.estimates]


def test_live_text_mode_with_the_simulator(models):
    clock = FakeClock()
    model = trained.load(models["2a"])
    state = live_app.LiveState(live_estimate.Estimator(model, clock))
    driver = live_app.LiveDriver(state, clock, kc_sim.CollectSim(live_app.sim_settings(model), seed=2, holdoff_s=0.1))
    out = io.StringIO()

    def typed():
        for text in [None, "k 8 3", None, None, None, "k", "x", None, None, None, "d", None, None, None, "q", "k"]:
            clock.now += 0.2
            yield None if text is None else Command(text + "\n")

    live_app.run_text(driver, typed(), out)
    text = out.getvalue()
    assert len(state.estimates) == 3
    first, second, third = state.estimates
    assert first.true_cm == (8.0, 3.0) and first.ok and first.error_cm() is not None and "error " in first.line()
    assert second.true_cm is not None and second.ok
    assert not third.ok and third.reason.startswith("damaged on the link") and "no estimate: damaged" in text
    assert "'x': not a command" in text


def test_live_window(models, tmp_path):
    clock = FakeClock()
    model = trained.load(models["2d-knn"])
    state = live_app.LiveState(live_estimate.Estimator(model, clock), trail=2)
    driver = live_app.LiveDriver(state, clock, kc_sim.CollectSim(live_app.sim_settings(model), seed=2, holdoff_s=0.1), source="simulation")
    app = live_app.LiveApp(driver, (960, 540))
    try:
        assert ("bad", "NO BOARD YET") in live_view.panel_lines(state)
        app.step()  # the simulated firmware's settings line
        assert ("phase", "READY") in live_view.panel_lines(state)
        # A click on the plate is a knock there.
        where = (6.0, -4.0)
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=live_view.kc_view.to_px(app.layout.plate, where), button=1))
        app.step()
        clock.now += 0.03
        app.step()
        last = state.last
        assert last is not None and last.ok and last.t_shown is not None and last.total_s >= 0
        assert np.allclose(last.true_cm, where, atol=0.1)
        lines = live_view.panel_lines(state)
        assert ("big", f"x {last.xy_cm[0]:+.1f} cm") in lines and any(text.startswith("first line to screen:") and "ms" in text for _, text in lines)
        assert any("SYNTHETIC" in text for role, text in lines if role == "warn")
        # The estimate is drawn in the accent colour where it is.
        x, y = live_view.kc_view.to_px(app.layout.plate, last.xy_cm)
        assert tuple(app.screen.get_at((x + 4, y + 4)))[:3] == app.theme.accent
        # Three more knocks: the trail keeps the last and two before it.
        for key in (pygame.K_SPACE, pygame.K_SPACE, pygame.K_d):
            clock.now += 0.3
            app.step()
            pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=key, mod=0))
            app.step()
            clock.now += 0.03
            app.step()
        assert len(state.estimates) == 4 and len(state.trail) == 3
        assert not state.last.ok and ("bad", "NO ESTIMATE") in live_view.panel_lines(state)
        pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_c, mod=0))
        pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_t, mod=0))
        app.step()
        assert len(state.trail) == 1 and app.theme is app.render.DARK
        shot = app.screenshot(tmp_path / "shot.png")
        assert shot.stat().st_size > 2000
        pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_q, mod=0))
        assert app.step() is False
    finally:
        app.close()


# --------------------------------------------------------------- live-eval


def _eval_bench(tmp_path: Path, model: trained.Trained, per_point: int = 2):
    clock = FakeClock()
    points = [cs.Point("a", -8.0, -4.0), cs.Point("b", 8.0, 4.0), cs.Point("c", 0.0, 0.0)]
    plan = cs.make_plan(len(points), per_point, cs.PASSES, per_point, seed=4)
    meta = cs.session_meta(points, plan, set_name=live_eval.SET_NAME, person="A", tool="fingertip", force="medium", note="",
                           order=cs.PASSES, passes=per_point, per_point=per_point, seed=4, source="test", started=1_800_000_000.0)  # fmt: skip
    session = live_eval.EvalCollector(tmp_path / "run", meta, points, plan, now=clock.now, epoch=lambda t: 1_800_000_000.0 + t,
                                      settle_s=0.1, estimator=live_estimate.Estimator(model, clock))  # fmt: skip
    sim = kc_sim.CollectSim(live_app.sim_settings(model), seed=3, holdoff_s=0.1)
    return clock, session, knock_collect.Driver(session, clock, sim, jitter_cm=0.0, source="simulation")


def _typed(clock: FakeClock, script):
    for text in script:
        clock.now += 0.1
        yield None if text is None else Command(text + "\n")


def test_guided_run_redo_skip_and_replay(models, tmp_path):
    model = trained.load(models["2d-knn-imu"])
    clock, session, driver = _eval_bench(tmp_path, model)
    out = io.StringIO()
    wait = [None] * 5
    script = wait + ["k"] + wait + ["r"] + wait + ["k"] + wait + ["k 0 0"] + wait + ["s"] + wait + ["d"] + wait + ["k"] + wait + ["k"] + wait + ["k"] + wait + ["q"]
    knock_collect.run_text(driver, _typed(clock, script), out)
    session.close(clock.now)
    text = out.getvalue()
    assert text.count("estimate: x ") == 6 and "undone: knock 1" in text and "skipped point" in text and "DAMAGED" in text
    assert session.done
    trials = live_eval.trials_of(session.labels, session.estimates)
    # 6 visits: one taken back and knocked again, one skipped, one damaged and knocked again.
    assert len(trials) == 5 and all(t["error_cm"] is not None for t in trials)
    assert len(session.estimates) == 7  # the taken-back and the damaged knock have one too; they are not scored
    counts = session.counts()
    assert (counts["accepted"], counts["rejected"], counts["damaged"], counts["skipped_visits"]) == (5, 1, 1, 1)
    info = {"source": "simulation", "log": ks.RAW_LOG, "labels": ks.JOURNAL, "session": "run"}
    result = live_eval.result_dict(model, trials, info=info, counts={}, synthetic_knocks=True, what="simulated",
                                   timing_info=live_eval.timing(session.labels, session.estimates, "live"))  # fmt: skip
    assert result["score"]["knocks"] == 5 and result["score"]["estimated"] == 5 and result["synthetic"] is True
    assert len(result["per_point"]) == 3 and result["timing"]["compute"]["n"] == 5
    # The directory is a session of the dataset format as well.
    loaded = knockset.load([tmp_path / "run"])
    assert len(loaded) == 5 and set(loaded.set.tolist()) == {live_eval.SET_NAME}

    # The replay of its log, with its labels, gives the same trials and score.
    replayed = io.StringIO()
    code = locate_cli.main(["live-eval", "--replay", str(tmp_path / "run" / ks.RAW_LOG), "--model", str(models["2d-knn-imu"])], replayed)
    assert code == 0, replayed.getvalue()
    again = json.loads((tmp_path / "run" / "live_eval_replay.json").read_text())
    for key in ("score", "trials", "per_point", "no_estimate_reasons"):
        assert again[key] == result[key], key
    assert again["synthetic"] is True and "simulator" in again["notice"]
    assert (tmp_path / "run" / "live_eval_replay_map.png").stat().st_size > 5000
    assert (tmp_path / "run" / "live_eval_replay_hist.png").stat().st_size > 5000
    assert "| median error |" in (tmp_path / "run" / "live_eval_replay.md").read_text()


def test_score_counts_a_knock_without_estimate_as_a_miss():
    def label(line, x, y):
        return ks.Label(line, line, 0, 0, x, y, 0.0, ks.ACCEPTED, True)

    def estimate(line, xy, reason=""):
        return live_estimate.Estimate(line, "P0", "ok", line, xy, reason, t_first=0.0, t_last=0.4, t_ready=0.41)

    labels = [label(1, 0.0, 0.0), label(2, 4.0, 0.0), label(3, 8.0, 4.0), label(4, -8.0, 4.0), label(5, 0.0, 8.0)]
    labels[4].undone = True
    estimates = {1: estimate(1, (1.0, 0.0)), 2: estimate(2, (4.0, 3.0)), 3: estimate(3, None, "no arrival time"), 5: estimate(5, (0.0, 8.0))}
    trials = live_eval.trials_of(labels, estimates)
    assert [t["log_line"] for t in trials] == [1, 2, 3, 4]
    assert trials[3]["reason"] == "the knock is not whole in the log"
    s = live_eval.score(trials)
    assert (s["knocks"], s["estimated"], s["no_estimate"]) == (4, 2, 2)
    assert s["mean_cm"] == pytest.approx(2.0) and s["median_cm"] == pytest.approx(2.0) and s["max_cm"] == pytest.approx(3.0)
    assert s["within_target_share"] == pytest.approx(0.25)  # 1 of 4, not 1 of 2
    assert s["within_b1_floor_share"] == pytest.approx(0.5)
    assert s["b1_floor_cm"] == pytest.approx(3.2, abs=0.05)
    timing = live_eval.timing(labels, estimates, "live")
    assert timing["receive"]["n"] == 3 and timing["receive"]["median_ms"] == pytest.approx(400.0) and timing["first_line_to_screen"] is None
    empty = live_eval.score([])
    assert empty["knocks"] == 0 and np.isnan(empty["mean_cm"])


def test_eval_window_shows_the_estimate(models, tmp_path):
    model = trained.load(models["2a"])
    clock, session, driver = _eval_bench(tmp_path, model, per_point=1)
    app = live_eval.EvalApp(driver, (960, 540), sound=False)
    try:
        for _ in range(4):
            clock.now += 0.1
            app.step()
        assert "no estimate yet" in app.keys_text()[0]
        pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_SPACE, mod=0))
        app.step()
        clock.now += 0.05
        app.step()
        last = session.last_estimate
        assert last is not None and last.ok and last.t_shown is not None
        assert app.keys_text()[0].startswith("last estimate (") and "error" in app.keys_text()[0]
        x, y = live_view.kc_view.to_px(app.layout.plate, last.xy_cm)
        assert tuple(app.screen.get_at((x + 3, y + 3)))[:3] == app.theme.second
        pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_r, mod=0))
        app.step()
        assert session.counts()["rejected"] == 1
    finally:
        app.close()
        session.close(clock.now)


# ------------------------------------------------------------ command line


def test_command_line_from_sessions_to_a_scored_replay(data, tmp_path):
    out = io.StringIO()
    model = tmp_path / "models" / "knn"
    assert locate_cli.main(["train", str(data["root"]), "--method", "2d-knn-imu", "--folds", "3", "--out", str(model)], out) == 0
    text = out.getvalue()
    assert "SYNTHETIC DATA" in text and "method 2d-knn-imu (inputs: imu), fitted on 105 knocks (set 'main')" in text
    assert "leave-points-out" in text and "not formed" in text and model.with_suffix(".npz").is_file()

    assert locate_cli.main(["to-log", str(data["other"]), "--out", str(tmp_path / "stream"), "--limit", "4"], out) == 0
    log = tmp_path / "stream" / ks.RAW_LOG

    out = io.StringIO()
    args = ["live", "--replay", str(log), "--model", str(model) + ".npz", "--no-window", "--exit-at-end", "--speed", "20", "--max-gap", "0.2", "--out", str(tmp_path / "live")]
    assert locate_cli.main(args, out, io.StringIO("")) == 0
    text = out.getvalue()
    assert text.count("  zone ") == 4 and "4 knocks: 4 with an estimate, 0 without" in text and "fitted again in" in text
    logs = list((tmp_path / "live").glob("*.log"))
    assert len(logs) == 1 and len(sources.load_log(logs[0])) == len(sources.load_log(log))
    assert "locate live, model knn.npz, source replay of raw.log" in logs[0].read_text().splitlines()[0]

    out = io.StringIO()
    assert locate_cli.main(["live-eval", "--replay", str(log), "--model", str(model) + ".npz", "--out", str(tmp_path / "score")], out) == 0
    result_text = (tmp_path / "score" / "live_eval_replay.json").read_text()
    result = json.loads(result_text)
    assert result["score"]["knocks"] == 4 and result["score"]["estimated"] == 4 and result["synthetic"] is True
    assert result["model"] == {
        "file": "knn.npz", "method": "2d-knn-imu", "imu_only": True, "knocks_fitted": 105, "sessions": ["syn_main"],
        "cross_validated_median_cm": result["model"]["cross_validated_median_cm"], "synthetic": True,
    }  # fmt: skip
    assert (result["log"], result["labels"], result["source"]) == ("raw.log", "labels.jsonl", "replay of raw.log")
    # Base names only.
    assert str(tmp_path) not in result_text and str(Path.home()) not in result_text
    assert "SYNTHETIC DATA" in out.getvalue() and "| within 2 cm |" in out.getvalue()


def test_command_line_guided_rehearsal_and_errors(models, tmp_path, capsys):
    points = tmp_path / "points.csv"
    points.write_text("id,x_cm,y_cm\nleft,-8,0\nright,8,0\n")
    out = io.StringIO()
    args = ["live-eval", "--sim", "--sim-auto", "0.01", "--settle", "0.01", "--points", str(points), "--per-point", "2", "--seed", "1",
            "--model", str(models["2a"]), "--no-window", "--no-plots", "--out", str(tmp_path / "runs"), "--duration", "60"]  # fmt: skip
    assert locate_cli.main(args, out, io.StringIO("")) == 0
    text = out.getvalue()
    assert "4 knocks at 2 points" in text and text.count("estimate: x ") == 4 and "| knocks scored | 4 |" in text
    (run,) = (tmp_path / "runs").iterdir()
    result = json.loads((run / "live_eval.json").read_text())
    assert result["complete"] is True and result["per_point"] and result["session"] == run.name and result["source"] == "simulation"
    assert result["counts"]["accepted"] == 4 and result["counts"]["wanted"] == 4
    assert str(tmp_path) not in (run / "live_eval.json").read_text()

    assert locate_cli.main(["live", "--model", str(models["2a"])], io.StringIO()) == 2
    assert "give --port PORT, --replay FILE or --sim" in capsys.readouterr().err
    assert locate_cli.main(["live", "--sim", "--no-window", "--model", str(tmp_path / "missing.npz")], io.StringIO()) == 2
    assert "cannot be read" in capsys.readouterr().err
    assert locate_cli.main(["live-eval", "--replay", str(points), "--model", str(models["2a"])], io.StringIO()) == 2
    assert "no labels for points.csv" in capsys.readouterr().err
    assert locate_cli.main(["train", str(tmp_path / "runs"), "--method", "floor", "--out", str(tmp_path / "f")], io.StringIO()) == 2
    assert "reference line" in capsys.readouterr().err


def test_a_result_is_real_only_if_model_and_knocks_are(tmp_path):
    def session(name, **says):
        return helpers.with_origin(helpers.session(tmp_path, name=name, knocks_per_point=1), **says)

    real = session("real_main", source="/dev/ttyACM0", person="A")
    sim = session("sim_main", source="simulation", person="A")
    unmarked = session("unmarked_main")
    made = {}
    for name, paths in {"real": [real], "mixed": [real, sim], "unmarked": [real, unmarked]}.items():
        model = trained.train(knockset.load(paths), "b1", folds=3)
        made[name] = trained.load(trained.save(model, tmp_path / name)[0])
    assert [made[n].synthetic for n in ("real", "mixed", "unmarked")] == [False, True, None]
    assert "SYNTHETIC" in made["mixed"].describe() and "does not tell" in made["unmarked"].describe()
    assert made["real"].describe() == made["real"].describe(tag=False)
    # a model file from before the sessions were marked
    made["real"].info["sessions"][0]["synthetic"] = None
    assert made["real"].info["synthetic"] is False and made["real"].synthetic is None

    def score(model, log_of):
        out = tmp_path / f"{model}-{log_of.name}"
        if not out.exists():
            knock_stream.write_log(log_of, out, limit=2)
        code = locate_cli.main(["live-eval", "--replay", str(out / ks.RAW_LOG), "--model", str(tmp_path / f"{model}.npz"), "--no-plots"], io.StringIO())
        assert code == 0
        return json.loads((out / "live_eval_replay.json").read_text())

    result = score("real", real)
    assert result["synthetic"] is False and result["model"]["synthetic"] is False and result["notice"] == ""
    for model, log_of, mark in (("real", sim, True), ("mixed", real, True), ("unmarked", real, None), ("real", unmarked, None)):
        assert score(model, log_of)["synthetic"] is mark, (model, log_of.name)


def test_the_origin_of_a_log(tmp_path):
    port, sim, replayed = (sources.LogEntry(0.0, source, "# x") for source in (sources.PORT, sources.SIM, sources.REPLAY))
    beside = tmp_path / "session.json"
    assert live_eval.log_mark([port], [], beside) is False
    assert live_eval.log_mark([port, sim], [], beside) is True
    assert live_eval.log_mark([replayed], [], beside) is None
    beside.write_text(json.dumps({"source": "replay of raw.log", "person": "A"}))
    assert live_eval.log_mark([port], [], beside) is True
    beside.write_text(json.dumps({"source": "ttyACM0", "person": "A"}))
    assert live_eval.log_mark([port], [], beside) is False
