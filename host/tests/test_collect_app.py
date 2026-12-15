"""Tests for collect/knock_collect.py and kc_view.py, headless: SDL's dummy
video and audio drivers, no serial port. The terminal mode is driven by a
prepared list of typed commands; the window by posted key and mouse events;
the command line by --sim and by --replay of a constructed log."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"

import numpy as np  # noqa: E402
import pygame  # noqa: E402
import pytest  # noqa: E402

import kc_session as cs  # noqa: E402
import kc_sim  # noqa: E402
import kc_store as ks  # noqa: E402
import kc_view  # noqa: E402
import knock_collect  # noqa: E402
import sources  # noqa: E402
from collect_helpers import SMALL, Bench  # noqa: E402
from evaluate import Command  # noqa: E402

POINTS_CSV = "id,x_cm,y_cm\nleft,-12,0\nright,12,0\n"


def _driver(bench: Bench, **kwargs) -> knock_collect.Driver:
    return knock_collect.Driver(bench.session, bench.clock, bench.sim, **kwargs)


def _load(directory: Path) -> dict[str, np.ndarray]:
    with np.load(directory / ks.NPZ) as data:
        return {key: data[key] for key in data.files}


# ---------------------------------------------------------------- terminal


def _typed(bench: Bench, script: list[str | None], dt: float = 0.05):
    """Typed commands, one per moment; None = nothing typed. The clock moves
    before each one, as it would while the person reads and types."""
    for text in script:
        bench.clock.now += dt
        yield None if text is None else Command(text + "\n")


def test_terminal_session_with_undo_skip_pause_and_quit(tmp_path):
    bench = Bench(tmp_path, per_point=2, passes=1, settle_s=0.1)
    driver = _driver(bench)
    out = io.StringIO()
    wait = [None] * 8
    script = (
        wait + ["k"] + wait + ["k"] + wait  # two knocks: the first point is done
        + ["u"] + wait + ["k"] + wait  # the second one again
        + ["p", "k"] + wait + ["p"] + wait  # a knock while paused does not count
        + ["s"] + wait  # skip the second point
        + ["d"] + wait + ["k -12 -8"] + wait  # a damaged knock, then one at a position (the wrong one or not)
        + ["x", "S"] + wait + ["k"] + wait + ["q", "k"]
    )  # fmt: skip
    knock_collect.run_text(driver, _typed(bench, script), out)
    bench.close()
    text = out.getvalue()
    assert "commands (then Enter)" in text and "simulation: k = a knock at the target" in text
    assert text.count(">>> knock now") >= 5
    assert "knock 1 accepted, flags ok" in text and "undone: knock 2" in text
    assert "ignored: paused" in text and "paused: knocks are ignored" in text and "resumed" in text
    assert "skipped point" in text and "in this pass" in text and "in all passes" in text
    assert "DAMAGED" in text and "not counted, knock again" in text
    assert "'x': not a command" in text
    data = _load(tmp_path)
    assert list(data["accepted"]) == [True, False, True, True, True]
    assert [e["ev"] for e in ks.read_journal(tmp_path / ks.JOURNAL)].count("skip") == 2
    session = json.loads((tmp_path / ks.SESSION).read_text())
    assert session["complete"] is False and session["counts"]["ignored"] == 1 and session["counts"]["damaged"] == 1


def test_terminal_session_ends_when_all_points_are_done(tmp_path):
    bench = Bench(tmp_path, per_point=1, passes=1, settle_s=0.1)
    driver = _driver(bench, sim_auto=0.1)
    out = io.StringIO()
    knock_collect.run_text(driver, _typed(bench, [None] * 2000), out)
    assert bench.session.done and "all points done" in out.getvalue()
    assert bench.clock.now < 100.0 + 2000 * 0.05  # it returned by itself
    bench.close()
    assert len(_load(tmp_path)["accepted"]) == 4


# ---------------------------------------------------------------- command line


def test_sim_runs_a_whole_short_session_from_the_command_line(tmp_path, capsys):
    points = tmp_path / "points.csv"
    points.write_text(POINTS_CSV)
    rc = knock_collect.main(
        ["--sim", "--sim-auto", "0.02", "--no-window", "--out", str(tmp_path / "data"), "--points", str(points),
         "--per-point", "2", "--passes", "2", "--seed", "3", "--settle", "0.05", "--set", "pen", "--person", "B",
         "--tool", "pen", "--force", "soft", "--note", "a rehearsal"],
        stdin=io.StringIO(""),
    )  # fmt: skip
    assert rc == 0
    printed = capsys.readouterr().out
    assert "4 of 4 knocks accepted" in printed and "saved: " in printed and "continue with" not in printed
    (directory,) = (tmp_path / "data").iterdir()
    assert directory.name.endswith("_pen") and len(directory.name) == len("20261215-101500_pen")
    data = _load(directory)
    assert data["piezo"].shape == (4, 1100, 4) and data["imu_mg"].shape == (4, 9, 20, 3) and data["accepted"].all()
    assert sorted(map(tuple, data["xy_cm"].tolist())) == [(-12.0, 0.0)] * 2 + [(12.0, 0.0)] * 2
    session = json.loads((directory / ks.SESSION).read_text())
    assert (session["set"], session["person"], session["tool"], session["force"], session["note"]) == ("pen", "B", "pen", "soft", "a rehearsal")
    assert session["order"]["seed"] == 3 and session["source"] == "simulation" and session["complete"] is True
    assert [p["id"] for p in session["points"]] == ["left", "right"]

    # summary and rebuild on what was written
    assert knock_collect.main(["summary", str(directory)]) == 0
    text = capsys.readouterr().out
    assert "set pen, person B, pen, soft" in text and "4 knocks in knocks.npz, 4 accepted" in text
    (directory / ks.NPZ).unlink()
    assert knock_collect.main(["rebuild", str(directory)]) == 0
    assert "4 knocks (4 accepted, 0 rejected, 0 damaged)" in capsys.readouterr().out
    again = _load(directory)
    assert all(np.array_equal(again[k], data[k]) for k in data)


def test_command_line_refuses_what_cannot_work(tmp_path, capsys):
    out = ["--out", str(tmp_path)]
    assert knock_collect.main(["--no-window", *out]) == 2  # no source
    assert knock_collect.main(["--port", "/dev/null", "--replay", "x.log", *out]) == 2
    assert knock_collect.main(["--replay", str(tmp_path / "missing.log"), *out]) == 2
    assert knock_collect.main(["--sim", "--no-window", "--points", str(tmp_path / "missing.csv"), *out]) == 2
    assert knock_collect.main(["--sim", "--no-window", "--resume", str(tmp_path / "nothing"), *out]) == 2
    assert knock_collect.main(["summary", str(tmp_path / "nothing")]) == 2
    assert knock_collect.main(["rebuild", str(tmp_path / "nothing")]) == 2
    errors = capsys.readouterr().err
    assert errors.count("error: ") == 7 and "--port PORT, --replay FILE or --sim" in errors
    assert list(tmp_path.iterdir()) == []  # and nothing was created
    with pytest.raises(SystemExit):
        knock_collect.main(["--sim", "--person", "a real name", *out])  # a tag, not a name with spaces
    help_text = knock_collect.build_parser().parse_args(["run", "--sim"])  # the defaults
    assert (help_text.set, help_text.per_point, help_text.passes, help_text.order, help_text.force) == ("main", 15, 3, "passes", "medium")


def test_help_says_the_person_tag_is_not_a_name(capsys):
    with pytest.raises(SystemExit):
        knock_collect.main(["run", "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "NEVER a real name" in text


def _constructed_log(path: Path, knocks: list[tuple[float, float]], spoil: int | None = None) -> None:
    """A raw.log as a session against the board would leave it: settings,
    then for each position a knock and `# ready`, 0.5 s apart."""
    sim = kc_sim.CollectSim(SMALL, seed=9)
    t = 0.0
    rows = ["## host log of knock_collect.py, started 2026-12-15 10:00:00", sources.format_entry(t, "port", SMALL.line())]
    for i, pos in enumerate(knocks):
        t += 0.5
        lines = sim.knock_lines(pos, int(t * 1000))
        if i == spoil:
            del lines[20]
        rows += [sources.format_entry(t + 0.0001 * j, "port", text) for j, text in enumerate(lines)]
        rows.append(sources.format_entry(t + 0.2, "port", "# ready"))
    path.write_text("\n".join(rows) + "\n")


def test_replay_of_a_constructed_log(tmp_path, capsys):
    points = tmp_path / "points.csv"
    points.write_text(POINTS_CSV)
    log = tmp_path / "raw.log"
    # In the order of the plan (seed 3: see the assertion below), with one damaged knock.
    plan = cs.make_plan(2, 2, cs.PASSES, 2, 3)
    xs = {0: -12.0, 1: 12.0}
    positions = [(xs[plan[0].point], 0.0)] * 2 + [(xs[v.point], 0.0) for v in plan[1:]]
    _constructed_log(log, positions, spoil=0)
    rc = knock_collect.main(
        ["--replay", str(log), "--no-window", "--exit-at-end", "--speed", "4", "--settle", "0", "--out", str(tmp_path / "data"),
         "--points", str(points), "--per-point", "2", "--passes", "2", "--seed", "3"],
        stdin=io.StringIO(""),
    )  # fmt: skip
    assert rc == 0
    printed = capsys.readouterr().out
    assert "4 of 4 knocks accepted; 0 undone, 1 damaged" in printed and "replay of raw.log" in printed
    (directory,) = (tmp_path / "data").iterdir()
    data = _load(directory)
    assert list(data["accepted"]) == [False, True, True, True, True] and list(data["knock_n"]) == [1, 2, 3, 4, 5]
    assert np.allclose(data["xy_cm"][:, 0], [p[0] for p in positions])  # the label is the point that was asked for
    assert all(check for check in (data["src"][i] in ("P2", "P3") if data["xy_cm"][i, 0] < 0 else data["src"][i] in ("P0", "P1") for i in range(5)))
    session = json.loads((directory / ks.SESSION).read_text())
    assert session["person"] == "replay" and session["complete"] is True
    # The replayed lines are in the new session's own log: it can be rebuilt by itself.
    (directory / ks.NPZ).unlink()
    assert len(ks.rebuild(directory).stored) == 5


def test_resume_from_the_command_line(tmp_path, capsys):
    points = tmp_path / "points.csv"
    points.write_text(POINTS_CSV)
    common = ["--sim", "--sim-auto", "0.02", "--no-window", "--settle", "0.05"]
    rc = knock_collect.main([*common, "--out", str(tmp_path / "data"), "--points", str(points), "--per-point", "3", "--passes", "1", "--duration", "0.9"],
                            stdin=io.StringIO(""))  # fmt: skip
    assert rc == 0
    (directory,) = (tmp_path / "data").iterdir()
    first = capsys.readouterr().out
    assert f"continue with: --resume {directory}" in first
    before = len(_load(directory)["accepted"])
    assert 1 <= before < 6
    assert knock_collect.main([*common, "--resume", str(directory)], stdin=io.StringIO("")) == 0
    assert "6 of 6 knocks accepted" in capsys.readouterr().out
    data = _load(directory)
    assert int(data["accepted"].sum()) == 6 and len(list((tmp_path / "data").iterdir())) == 1
    session = json.loads((directory / ks.SESSION).read_text())
    assert session["complete"] is True and len(session["resumed"]) == 1 and session["order"]["per_point"] == 3


# ---------------------------------------------------------------- window


FRAME = 1.0 / 30.0


@pytest.fixture
def app_factory(tmp_path):
    made = []

    def make(size=(960, 600), **kwargs):
        bench = Bench(tmp_path, **kwargs)
        app = knock_collect.App(_driver(bench), size=size)
        made.append((app, bench))
        return app, bench

    yield make
    for app, bench in made:
        app.close()


def _key(key: int, mod: int = 0) -> None:
    pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=key, unicode="", mod=mod))


def _frames(app, bench, seconds: float) -> None:
    for _ in range(int(round(seconds / FRAME)) + 1):
        bench.clock.now += FRAME
        assert app.step()


def _colors(surface: pygame.Surface) -> set[tuple[int, int, int]]:
    w, h = surface.get_size()
    return {tuple(surface.get_at((x, y)))[:3] for x in range(0, w, 3) for y in range(0, h, 3)}


def test_window_shows_wait_then_knock_and_takes_the_keys(app_factory, tmp_path):
    app, bench = app_factory(per_point=2, passes=1, settle_s=0.3)
    s = bench.session
    assert s.phase(bench.clock.now) == cs.NO_SETTINGS
    assert app.step()  # the simulated board sends its settings line
    _frames(app, bench, 0.1)
    assert s.phase(bench.clock.now) == cs.SETTLE
    waiting = _colors(app.screen)
    assert app.theme.warn in waiting and kc_view.GO not in waiting  # amber: wait
    _frames(app, bench, 0.4)
    assert s.phase(bench.clock.now) == cs.KNOCK and app.beeps == 1
    ready = _colors(app.screen)
    assert kc_view.GO in ready and app.theme.warn not in ready  # green: knock

    _key(pygame.K_SPACE)
    _frames(app, bench, 0.3)
    assert len(s.labels) == 1 and s.last.status == ks.ACCEPTED and app.beeps == 2
    _key(pygame.K_RETURN)
    _frames(app, bench, 0.1)
    assert s.visit_index == 1  # the first point is done
    _key(pygame.K_u)
    _frames(app, bench, 0.1)
    assert s.visit_index == 0 and s.done_in_visit == 1 and s.labels[-1].undone
    _key(pygame.K_p)
    _frames(app, bench, 0.5)
    assert s.paused and app.theme.muted in _colors(app.screen) and kc_view.GO not in _colors(app.screen)
    _key(pygame.K_SPACE)
    _frames(app, bench, 0.3)
    assert s.last.status == "ignored" and len(s.labels) == 2
    _key(pygame.K_p)
    _frames(app, bench, 0.5)
    assert not s.paused and s.phase(bench.clock.now) == cs.KNOCK
    _key(pygame.K_d)  # a damaged knock
    _frames(app, bench, 0.5)
    assert s.last.status == ks.DAMAGED and app.theme.bad in _colors(app.screen)
    _key(pygame.K_s)
    _frames(app, bench, 0.1)
    assert s.visit_index == 1 and s.skipped == {0}
    _key(pygame.K_s, pygame.KMOD_SHIFT)
    _frames(app, bench, 0.1)
    assert s.visit_index == 2 and s.skipped == {0, 1}

    # A click knocks where it points: here far from the target, so the label check warns.
    _frames(app, bench, 0.5)
    target = s.target
    there = kc_view.to_px(app.layout.plate, (-target.x_cm, -target.y_cm))
    assert kc_view.to_cm(app.layout.plate, there) == pytest.approx((-target.x_cm, -target.y_cm), abs=0.1)
    pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=there, button=1))
    _frames(app, bench, 0.3)
    assert s.last.status == ks.ACCEPTED and not s.last.check.label_ok
    assert any("LABEL?" in text for role, text in kc_view.panel_lines(s, bench.clock.now) if role == "warn")

    shot = app.screenshot(tmp_path / "shots" / "window.png")
    image = pygame.image.load(str(shot))
    assert image.get_size() == (960, 600) and len(_colors(image)) > 8

    _key(pygame.K_t)
    _frames(app, bench, 0.05)
    assert app.theme.name == "dark"
    _key(pygame.K_q)
    bench.clock.now += FRAME
    assert app.step() is False
    bench.close()
    assert len(_load(tmp_path)["accepted"]) == 3


def test_window_draws_every_phase_at_any_size(app_factory):
    app, bench = app_factory(size=(480, 320), per_point=1, passes=1, settle_s=0.1, points=cs.default_points())
    s = bench.session
    sizes = [(480, 320), (1280, 720), (700, 900), (1920, 1080)]
    surface = {size: pygame.Surface(size) for size in sizes}
    seen = set()
    for i in range(40):
        if i == 20:
            s.toggle_pause(bench.clock.now)
        if i == 22:
            s.toggle_pause(bench.clock.now)
        if i % 3 == 0 and s.phase(bench.clock.now) == cs.KNOCK:
            bench.knock(damage=kc_sim.MERGE if i == 9 else None, strength=3.0 if i == 12 else None)
        else:
            bench.step(0.1)
        seen.add(s.phase(bench.clock.now))
        for size in sizes:
            for theme in (kc_view.render.LIGHT, kc_view.render.DARK):
                lay = kc_view.draw(surface[size], s, bench.clock.now, theme, app.fonts, "test", True, 0.5, app.keys_text())
                assert surface[size].get_rect().contains(lay.plate) and lay.plate.width == pytest.approx(1.5 * lay.plate.height, abs=2)
    assert {cs.SETTLE, cs.KNOCK, cs.BUSY, cs.PAUSED} <= seen
    bench.run_to_end()
    assert s.phase(bench.clock.now) == cs.DONE
    kc_view.draw(surface[(1280, 720)], s, bench.clock.now, kc_view.render.LIGHT, app.fonts)
    assert ("big", "all points done") in kc_view.panel_lines(s, bench.clock.now)
    bench.close()


def test_plate_is_drawn_as_seen_from_above_with_the_breadboard_edge_at_the_bottom():
    plate = pygame.Rect(100, 50, 600, 400)
    assert kc_view.to_px(plate, (0.0, 0.0)) == (400, 250)
    assert kc_view.to_px(plate, (-15.0, -10.0)) == (100, 450)  # y = -10, the breadboard edge: bottom
    assert kc_view.to_px(plate, (15.0, 10.0)) == (700, 50)
    assert kc_view.to_cm(plate, (400, 250)) == pytest.approx((0.0, 0.0))
    assert kc_view.to_cm(plate, (50, 50)) is None
