"""Tests for live/render.py and live/knock_live.py, headless: SDL's dummy
video driver, no window, no serial port. The frames are really drawn (into
memory); the sequence of avatar states is what is checked."""

from __future__ import annotations

import os
from pathlib import Path

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"

import pygame  # noqa: E402
import pytest  # noqa: E402

import avatar as av  # noqa: E402
import knock_live  # noqa: E402
import render  # noqa: E402
import sources  # noqa: E402
import protocol  # noqa: E402
from model import LiveModel  # noqa: E402
from test_live_protocol import FW_FEAT, FW_HIT, FW_RESTARTED, FW_SATURATED_ONE, FW_SETTINGS, FW_STATUS  # noqa: E402
from test_zone_model import GAINS, WEAK_SENSOR, knock_amplitudes, largest, trained  # noqa: E402

FRAME = 1.0 / 60.0


class FakeClock:
    def __init__(self, now: float = 100.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def app_factory():
    apps = []

    def make(**kwargs):
        clock = FakeClock()
        trace: list[str] = []
        app = knock_live.App(size=(640, 400), clock=clock, trace=trace.append, **kwargs)
        apps.append(app)
        return app, clock, trace

    yield make
    for app in apps:
        app.close()


def _key(key: int, text: str = "") -> None:
    pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=key, unicode=text, mod=0))


def _run(app, clock, seconds: float, at: dict[float, object] | None = None) -> None:
    """Step frame by frame; `at` maps a time (s from now) to a function to
    call just before the frame at that time."""
    pending = sorted((at or {}).items())
    start = clock.now
    for i in range(int(round(seconds / FRAME)) + 1):
        clock.now = start + i * FRAME
        while pending and pending[0][0] <= i * FRAME + 1e-9:
            pending.pop(0)[1]()
        app.step()


def _states(app, t0: float) -> list[tuple[float, str]]:
    return [(round(t.time - t0, 2), t.label()) for t in app.model.avatar.transitions]


# ---------------------------------------------------------------- drawing


def test_layout_fits_the_window_and_keeps_the_plate_3_to_2():
    for size in ((1280, 720), (1920, 1080), (800, 600), (700, 900), (320, 240), (3840, 1080)):
        lay = render.layout(size)
        window = pygame.Rect(0, 0, *size)
        for rect in (lay.avatar, lay.map, lay.legend, lay.status):
            assert window.contains(rect), (size, rect)
            assert rect.width > 0 and rect.height > 0
        assert lay.map.width / lay.map.height == pytest.approx(1.5, rel=0.02)
        assert not lay.map.colliderect(lay.avatar) and not lay.map.colliderect(lay.status)
        # The cells tile the plate, in the plate's layout (I5 top-left ... I1 bottom-right).
        cells = [render.cell_rect(lay.map, z) for z in range(9)]
        assert sum(c.width * c.height for c in cells) == lay.map.width * lay.map.height
        assert cells[5].topleft == lay.map.topleft and cells[1].bottomright == lay.map.bottomright
        assert cells[8].collidepoint(lay.map.center) and cells[6].left == lay.map.left and cells[2].right == lay.map.right
        assert cells[0].midbottom[0] == cells[8].midbottom[0] and cells[0].bottom == lay.map.bottom  # I0: bottom, middle
        # Every zone's cell is drawn where its sensor is on the plate (x right, y up; the screen's y runs down).
        for zone, cell in enumerate(cells):
            x_cm, y_cm = protocol.zone_centre_cm(zone)
            assert cell.centerx == pytest.approx(lay.map.centerx + x_cm / 30.0 * lay.map.width, abs=1.5), zone
            assert cell.centery == pytest.approx(lay.map.centery - y_cm / 20.0 * lay.map.height, abs=1.5), zone


def test_every_pose_draws_and_the_pictures_differ(tmp_path):
    paths = knock_live.render_poses(tmp_path / "poses", size=(640, 400))
    names = sorted(p.stem for p in paths)
    assert "idle" in names and "not_sure" in names and "sheet" in names
    for zone in range(9):
        assert any(n.startswith(f"zone{zone}_") for n in names)
    pictures = {p.stem: pygame.image.tobytes(pygame.image.load(str(p)), "RGB") for p in paths if p.stem != "sheet"}
    assert len(set(pictures.values())) == len(pictures)  # no two frames alike
    pygame.display.quit()


def test_the_hit_cell_lights_up_and_fades():
    pygame.display.init()
    renderer = render.Renderer()
    surface = pygame.Surface((640, 400))
    lay = render.layout(surface.get_size())
    model = LiveModel(0.0)

    def cell_colour(zone):
        return tuple(surface.get_at(render.cell_rect(lay.map, zone).center))[:3]

    renderer.draw(surface, model, 1.0)
    assert cell_colour(3) == render.LIGHT.panel
    model.feed("HIT:3", 2.0)
    renderer.draw(surface, model, 2.0)
    assert cell_colour(3) == render.LIGHT.accent and cell_colour(8) == render.LIGHT.panel
    renderer.draw(surface, model, 2.0 + 0.5)
    faded = cell_colour(3)
    assert faded != render.LIGHT.accent and faded != render.LIGHT.panel
    renderer.draw(surface, model, 2.0 + 10.0)
    assert cell_colour(3) not in (faded, render.LIGHT.panel)  # a tint stays
    # An uncertain knock lights no cell.
    model.feed("HIT:?", 20.0)
    renderer.draw(surface, model, 20.0)
    assert cell_colour(3) == render.LIGHT.panel
    pygame.display.quit()


def test_status_rows_show_the_firmware_lines():
    model = LiveModel(0.0)

    def flat(now):
        return {i.label: i for row in render.status_items(model, now, "/dev/ttyACM0") for i in row}

    items = flat(1.0)
    assert items["knocks"].value == "0" and items["last line"].value == "no line yet"
    assert items["firmware"].value == "no settings line yet" and "sensors" not in items and "watchdog" not in items
    for i, text in enumerate([FW_SETTINGS, FW_STATUS, FW_HIT, FW_FEAT, FW_SATURATED_ONE, "HIT:?", "noise"]):
        model.feed(text, 5.0 + 0.001 * i, "port")
    model.frame_shown(5.010)
    items = flat(7.5)
    assert items["source"].value == "/dev/ttyACM0" and not items["source"].alert
    assert items["knocks"].value == "2 (1 not sure)  board n=12"
    assert items["last line"].value == "2.5 s ago"
    assert items["firmware"].value == "0.1.0  thr 300 mg  ratio 1.3  gains 1.00-1.00"
    assert items["sensors"].value == "8/9 (I4 off)" and items["sensors"].alert
    assert items["bus"].value == "3 errors, 0 recoveries, 1 reinits"
    assert items["bad lines"].value == "1" and items["bad lines"].alert
    assert items["latency"].value.startswith("host ")
    model.feed(FW_RESTARTED, 8.0)
    items = flat(20.0)
    assert items["watchdog"].value == "BOARD RESTARTED 12 s ago" and items["watchdog"].alert
    lost = render.status_items(model, 20.0, "/dev/ttyACM0: lost; retrying", source_ok=False)[0][0]
    assert lost.alert


def test_drawing_marks_missing_and_saturated_sensors():
    pygame.display.init()
    renderer = render.Renderer()
    plain, marked = pygame.Surface((640, 400)), pygame.Surface((640, 400))
    a, b = LiveModel(0.0), LiveModel(0.0)
    for model, lines in ((a, [FW_HIT, FW_FEAT]), (b, [FW_STATUS, FW_HIT, FW_FEAT, FW_SATURATED_ONE])):
        for text in lines:
            model.feed(text, 1.0)
    renderer.draw(plain, a, 9.0, source="x")
    renderer.draw(marked, b, 9.0, source="x")
    lay = render.layout((640, 400))

    def differs(rect):
        return pygame.image.tobytes(plain.subsurface(rect), "RGB") != pygame.image.tobytes(marked.subsurface(rect), "RGB")

    assert differs(render.cell_rect(lay.map, 4))  # I4 is not in the readout
    assert differs(render.cell_rect(lay.map, 3))  # I3 clipped
    assert not differs(render.cell_rect(lay.map, 0))
    assert render.unsure_reason(a) == ""
    pygame.display.quit()


def test_unsure_reason_follows_the_feat_line():
    model = LiveModel(0.0)
    model.feed("HIT:?", 1.0)
    assert render.unsure_reason(model) == ""
    model.feed("FEAT:2,10,20,500,510,30,nan,5,5,5,nan,nan,nan,nan,nan,nan,nan,nan", 1.002)
    assert render.unsure_reason(model) == "I3 and I2 too close to call"
    model.feed("HIT:?", 2.0)
    model.feed("FEAT:3," + ",".join(["nan"] * 17), 2.002)
    assert render.unsure_reason(model) == "no sensor data for this knock"


# ---------------------------------------------------------------- the app, frame by frame


def test_scripted_sim_run_gives_the_expected_states(app_factory):
    app, clock, trace = app_factory(sim=True)
    t0 = clock.now
    _run(app, clock, 6.0, {
        0.5: lambda: _key(pygame.K_7),          # top-left: wave
        1.0: lambda: _key(pygame.K_KP5),        # centre, during the wave: jump at once
        1.5: lambda: _key(pygame.K_SLASH, "?"),  # not sure, during the jump
        3.0: lambda: _key(pygame.K_6),          # right: turn right, from idle
        3.5: lambda: _key(pygame.K_a),          # not a knock key
    })  # fmt: skip
    assert _states(app, t0) == [
        (0.5, "5 wave hello"),
        (1.0, "8 jump"),
        (1.5, "not sure"),
        (2.5, "idle"),
        (3.0, "2 turn right"),
        (4.7, "idle"),
    ]
    stream = app.model.stream
    assert [k.zone for k in stream.knocks] == [5, 8, None, 2]
    assert all(k.feat is not None and k.source == "sim" for k in stream.knocks)
    assert [k.feat.n for k in stream.knocks] == [1, 2, 3, 4] and stream.bad_lines == 0
    # Every hit was on screen in the frame in which its key was handled.
    assert app.model.latencies_ms == [0.0, 0.0, 0.0, 0.0]
    assert [line for line in trace if "avatar:" in line][0].endswith("avatar: 5 wave hello")
    assert app.frames == 361


def test_all_nine_keys_and_zero(app_factory):
    app, clock, _ = app_factory(sim=True)
    keys = [pygame.K_1, pygame.K_2, pygame.K_3, pygame.K_4, pygame.K_5, pygame.K_6, pygame.K_7, pygame.K_8, pygame.K_9, pygame.K_0, pygame.K_KP0]
    _run(app, clock, 3.0, {0.1 + 0.2 * i: (lambda k=k: _key(k)) for i, k in enumerate(keys)})
    # Keypad rows from the bottom: 1 2 3 = I7 I0 I1, 4 5 6 = I6 I8 I2, 7 8 9 = I5 I4 I3.
    assert [k.zone for k in app.model.stream.knocks] == [7, 0, 1, 6, 8, 2, 5, 4, 3, None, None]


def test_keys_do_nothing_without_sim(app_factory):
    app, clock, _ = app_factory(sim=False)
    _run(app, clock, 0.5, {0.1: lambda: _key(pygame.K_5)})
    assert app.model.stream.knocks == [] and app.model.avatar.state == av.IDLE
    assert app.hint() == "knock on the plate"


def test_replay_of_a_constructed_log_gives_the_expected_states(app_factory, tmp_path):
    # Write a log the way the program does, read it back, play it at 2x.
    log = sources.LineLog(tmp_path / "session.log", t0=50.0)
    recorded = [
        (50.0, FW_SETTINGS), (50.001, FW_STATUS),
        (52.0, "HIT:6"), (52.003, "FEAT:1,100,90,80,70,60,200,900,300,250,nan,nan,nan,nan,nan,nan,nan,nan"),
        (53.0, "HIT:?"), (53.003, "FEAT:2,500,510,80,70,60,50,40,30,250,nan,nan,nan,nan,nan,nan,nan,nan"),
        (53.5, "half a li"),
        (58.0, FW_HIT), (58.003, FW_FEAT), (58.004, FW_SATURATED_ONE),
    ]  # fmt: skip
    for t, text in recorded:
        log.write(sources.Line(t, "port", text.strip()))
    log.close()
    replay = sources.Replay(sources.replay_schedule(sources.load_log(log.path), speed=2.0, lead_s=0.5))

    app, clock, _ = app_factory()
    t0 = clock.now
    replay.start(t0)

    def pump():
        for line in replay.take(clock.now):
            app.queue.put(line)

    _run(app, clock, 6.0, {i * FRAME: pump for i in range(361)})
    # Recorded at 2.0, 3.0 and 8.0 s; played at half those times after 0.5 s.
    assert _states(app, t0) == [(1.5, "6 turn left"), (2.0, "not sure"), (3.0, "idle"), (4.5, "3 clap and cheer")]
    stream = app.model.stream
    assert replay.done and stream.lines == len(recorded) and stream.bad_lines == 1
    assert stream.settings.version == "0.1.0" and stream.board.missing() == [4]
    assert stream.knocks[-1].saturated == (3,) and stream.knocks[1].feat.ranking()[:2] == [1, 0]
    # Each hit was drawn in the first frame after its line was due.
    assert len(app.model.latencies_ms) == 3 and all(0.0 <= ms <= 1000 * FRAME + 1e-6 for ms in app.model.latencies_ms)


def test_lines_are_logged_except_replayed_ones(app_factory, tmp_path):
    log = sources.LineLog(tmp_path / "out.log", t0=100.0)
    app, clock, _ = app_factory(sim=True, log=log)
    app.queue.put(sources.Line(100.2, sources.PORT, "HIT:1"))
    app.queue.put(sources.Line(100.3, sources.REPLAY, "HIT:2"))
    _run(app, clock, 0.5, {0.25: lambda: _key(pygame.K_9)})
    app.close()
    entries = sources.load_log(log.path)
    assert [(e.source, e.text.split(",")[0]) for e in entries] == [("port", "HIT:1"), ("sim", "HIT:3"), ("sim", "FEAT:1")]
    assert [k.zone for k in app.model.stream.knocks] == [1, 2, 3]


def test_source_status_theme_and_quit_keys(app_factory):
    app, clock, trace = app_factory()
    app.queue.put(sources.Status(sources.PORT, "/dev/ttyACM0: lost (gone); retrying", ok=False))
    _run(app, clock, 0.1)
    assert (app.source, app.source_ok) == ("/dev/ttyACM0: lost (gone); retrying", False)
    assert "source: /dev/ttyACM0: lost (gone); retrying" in trace
    assert app.theme is render.LIGHT
    _run(app, clock, 0.1, {0.0: lambda: _key(pygame.K_t)})
    assert app.theme is render.DARK and app.running
    _run(app, clock, 0.1, {0.0: lambda: _key(pygame.K_F11), 0.05: lambda: _key(pygame.K_ESCAPE)})
    assert app.running  # Esc left the full screen
    _run(app, clock, 0.1, {0.0: lambda: _key(pygame.K_ESCAPE)})
    assert not app.running


# ---------------------------------------------------------------- command line (real time, short)


def test_default_log_directory_is_in_the_repository_not_the_current_directory(tmp_path, monkeypatch):
    root = Path(knock_live.__file__).resolve().parents[2]
    assert (root / "host" / "live" / "knock_live.py").is_file() and (root / "rust-toolchain.toml").is_file()
    monkeypatch.chdir(tmp_path)
    for argv in (["--sim"], ["--port", "x"]):
        log_dir = knock_live.build_parser().parse_args(argv).log_dir
        assert log_dir == root / "data" / "live" and log_dir.is_absolute()
    assert knock_live.build_parser().parse_args(["--sim", "--log-dir", "elsewhere"]).log_dir == Path("elsewhere")
    assert sources.DATA_DIR == root / "data" / "live"


def test_cli_needs_a_source(capsys):
    assert knock_live.main([]) == 2
    assert knock_live.main(["--port", "x", "--replay", "y"]) == 2
    assert knock_live.main(["--sim-keys", "7@0.1"]) == 2
    assert knock_live.main(["--replay", "/nonexistent/file.log"]) == 2
    assert "error:" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        knock_live.main(["--sim", "--sim-keys", "x@1"])


def test_cli_replay_headless(tmp_path, capsys):
    path = tmp_path / "bare.log"
    path.write_text("## by hand\n" + FW_SETTINGS + "HIT:8\n" + "FEAT:1," + ",".join(["5"] * 9 + ["nan"] * 8) + "\nrubbish\nHIT:?\n")
    assert knock_live.main(["--replay", str(path), "--speed", "5", "--exit-at-end", "--trace", "--size", "640x400"]) == 0
    out = capsys.readouterr().out
    order = [out.index(s) for s in ("avatar: 8 jump", "avatar: not sure", "avatar: idle")]
    assert order == sorted(order) and "bare.log x5 (finished)" in out
    assert "2 knock(s), 1 not sure; 5 line(s), 1 bad" in out
    assert "HIT line to frame shown" in out and "log:" not in out


def test_cli_scripted_sim_headless(tmp_path, capsys):
    args = ["--sim", "--sim-keys", "9@0.1,?@0.4", "--duration", "0.8", "--trace", "--size", "640x400", "--log-dir", str(tmp_path / "live")]
    assert knock_live.main(args) == 0
    out = capsys.readouterr().out
    assert out.index("avatar: 3 clap and cheer") < out.index("avatar: not sure")
    assert "2 knock(s), 1 not sure; 4 line(s), 0 bad" in out
    (log,) = (tmp_path / "live").glob("*.log")
    entries = sources.load_log(log)
    assert [e.text[:5] for e in entries] == ["HIT:3", "FEAT:", "HIT:?", "FEAT:"] and {e.source for e in entries} == {"sim"}
    assert 0.2 < entries[2].t - entries[0].t < 0.5  # the keys were 0.3 s apart


# ---------------------------------------------------------------- with the zone classifier

PEAK_LINE = protocol.format_settings("0.2.0", 300.0, 1.05, GAINS, "peak")
EARLY_LINE = protocol.format_settings("0.2.0", 300.0, 1.10, GAINS, "early_rms", 4)


@pytest.fixture(scope="module")
def zones(tmp_path_factory):
    import zone_model

    return zone_model.load(trained(tmp_path_factory.mktemp("zones")))


def _weak_knock(seed: int = 6) -> tuple[int, str]:
    """A knock in the zone of the weak sensor: the board's (wrong) answer and its FEAT line."""
    import random

    amplitudes = knock_amplitudes(WEAK_SENSOR, random.Random(seed))
    return largest(amplitudes), protocol.format_feat(1, amplitudes)


def _rule(model, now: float = 0.0):
    rows = render.status_items(model, now, "x")
    return next((i for row in rows for i in row if i.label == "zone rule"), None)


def test_without_a_classifier_the_screen_says_nothing_about_a_rule():
    model = LiveModel(0.0)
    model.feed(FW_HIT, 1.0)
    assert model.rule() == ("", False) and _rule(model) is None and len(render.status_items(model, 1.0, "x")) == 2
    assert model.last_knock.answer is None and model.last_knock.shown_zone == 3


def test_the_display_waits_for_the_feat_line_and_shows_the_classifiers_zone(zones):
    board, feat = _weak_knock()
    assert board != WEAK_SENSOR
    model = LiveModel(0.0, zones)
    model.feed(PEAK_LINE, 0.5)
    assert _rule(model).value == "classifier zone_model.json (peak, ? below 40 %)" and not _rule(model).alert

    model.feed(f"HIT:{board}", 1.000)
    assert model.avatar.state == av.IDLE and model.last_knock is None  # nothing on the screen yet
    assert model.frame_shown(1.001) == []
    model.tick(1.002)  # within the wait: still nothing
    assert model.avatar.state == av.IDLE
    model.feed(feat, 1.003)
    knock = model.last_knock
    assert (model.avatar.state, model.avatar.zone) == (av.ACTION, WEAK_SENSOR)
    assert knock.zone == board and knock.shown_zone == WEAK_SENSOR and knock.answer.by_classifier
    assert (model.classified, model.fallbacks) == (1, 0)
    # The latency still counts from the arrival of the HIT line.
    assert model.frame_shown(1.010) == [pytest.approx(10.0)]

    pygame.display.init()
    surface = pygame.Surface((640, 400))
    render.Renderer().draw(surface, model, 1.0, source="x")
    lay = render.layout(surface.get_size())
    assert tuple(surface.get_at(render.cell_rect(lay.map, WEAK_SENSOR).center))[:3] == render.LIGHT.accent
    assert tuple(surface.get_at(render.cell_rect(lay.map, board).center))[:3] == render.LIGHT.panel
    pygame.display.quit()


def test_without_a_feat_line_the_boards_answer_is_shown_after_a_short_wait(zones):
    model = LiveModel(0.0, zones)
    model.feed(PEAK_LINE, 0.5)
    model.feed("HIT:6", 1.0)
    model.tick(1.05)
    assert model.avatar.state == av.IDLE
    model.tick(1.11)
    assert (model.avatar.state, model.avatar.zone) == (av.ACTION, 6)
    assert model.last_knock.answer.note == "no FEAT line for this knock" and (model.classified, model.fallbacks) == (0, 1)
    assert "last knock by the board's rule: no FEAT line" in _rule(model).value and _rule(model).alert
    # A second HIT before the FEAT of the first: the first is shown with the board's answer.
    model.feed("HIT:2", 5.0)
    model.feed("HIT:4", 5.01)
    assert [k.pending for k in model.stream.knocks] == [False, False, True]
    assert model.last_knock.zone == 2 and model.avatar.zone == 2
    board, feat = _weak_knock()
    model.feed(feat, 5.013)
    assert model.avatar.zone == WEAK_SENSOR and model.fallbacks == 2 and model.classified == 1
    assert not _rule(model).alert


def test_a_classifier_that_cannot_be_used_leaves_the_boards_answer_and_says_why(zones):
    board, feat = _weak_knock()
    model = LiveModel(0.0, zones)
    # No settings line yet: the HIT is shown at once, as without a classifier.
    model.feed(f"HIT:{board}", 1.0)
    assert (model.avatar.state, model.avatar.zone) == (av.ACTION, board)
    assert not model.last_knock.pending and not model.last_knock.answer.by_classifier
    rule = _rule(model)
    assert rule.alert and rule.value.startswith("board's largest sensor; classifier OFF: no settings line from the board yet")
    model.feed(feat, 1.003)
    assert model.avatar.zone == board and model.fallbacks == 1
    # The board sends another amplitude than the model was trained on.
    model.feed(EARLY_LINE, 2.0)
    model.feed(f"HIT:{board}", 3.0)
    model.feed(feat, 3.003)
    assert model.avatar.zone == board and (model.classified, model.fallbacks) == (0, 2)
    assert _rule(model).value == "board's largest sensor; classifier OFF: the model was trained on peak, the board sends early_rms samples=4"
    # The right settings line arrives: the classifier is in use from the next knock on.
    model.feed(PEAK_LINE, 4.0)
    assert _rule(model).value.startswith("classifier zone_model.json") and "last knock by the board's rule" in _rule(model).value
    model.feed(f"HIT:{board}", 5.0)
    model.feed(feat, 5.003)
    assert model.avatar.zone == WEAK_SENSOR and model.classified == 1
    assert _rule(model).value == "classifier zone_model.json (peak, ? below 40 %)" and not _rule(model).alert


def test_a_knock_with_a_missing_sensor_shows_the_boards_answer(zones):
    model = LiveModel(0.0, zones)
    model.feed(PEAK_LINE, 0.5)
    model.feed("HIT:3", 1.0)
    model.feed(FW_FEAT, 1.003)  # I6 is nan, I7 is 0
    assert model.avatar.zone == 3 and model.last_knock.answer.note == "no usable amplitude on I6 I7"
    assert _rule(model).alert and "last knock by the board's rule: no usable amplitude on I6 I7" in _rule(model).value


def test_a_not_sure_answer_of_the_classifier(zones):
    import dataclasses

    strict = dataclasses.replace(zones, uncertain_below=1.0)
    board, feat = _weak_knock()
    model = LiveModel(0.0, strict)
    model.feed(PEAK_LINE, 0.5)
    model.feed(f"HIT:{board}", 1.0)
    model.feed(feat, 1.003)
    assert model.avatar.state == av.UNSURE and model.last_knock.shown_zone is None
    best = model.last_knock.answer.prediction.ranking()[:2]
    assert model.candidates() == best and best[0] == WEAK_SENSOR
    assert render.unsure_reason(model).startswith(f"classifier: zone {best[0]} ")
    pygame.display.init()
    render.Renderer().draw(pygame.Surface((640, 400)), model, 1.01, source="x")
    pygame.display.quit()


def test_the_app_draws_with_a_classifier(app_factory, zones):
    app, clock, trace = app_factory(classifier=zones)
    board, feat = _weak_knock()
    t0 = clock.now

    def send(text):
        return lambda: app.queue.put(sources.Line(clock.now, "port", text))

    _run(app, clock, 0.6, {0.0: send(PEAK_LINE), 0.1: send(f"HIT:{board}"), 0.1 + FRAME: send(feat), 0.3: send("HIT:7")})
    # The first knock by the classifier one frame after its HIT; the second by the board after the wait.
    states = _states(app, t0)
    assert states[0] == (0.12, f"{WEAK_SENSOR} {av.ACTION_NAMES[WEAK_SENSOR]}")
    assert states[1][1] == f"7 {av.ACTION_NAMES[7]}" and 0.40 <= states[1][0] <= 0.43
    assert (app.model.classified, app.model.fallbacks) == (1, 1)


def test_cli_replay_headless_with_a_classifier(tmp_path, capsys):
    board, feat = _weak_knock()
    model_path = trained(tmp_path)
    log = tmp_path / "bare.log"
    log.write_text(f"{PEAK_LINE}\nHIT:{board}\n{feat}\nHIT:?\n")
    args = ["--replay", str(log), "--speed", "5", "--exit-at-end", "--trace", "--size", "640x400", "--classifier", str(model_path)]
    assert knock_live.main(args) == 0
    out = capsys.readouterr().out
    assert "zone rule: classifier zone_model.json (peak, ? below 40 %)" in out
    assert f"avatar: {WEAK_SENSOR} {av.ACTION_NAMES[WEAK_SENSOR]}" in out and f"avatar: {board} " not in out
    assert "zone rule: 1 knock(s) by the classifier, 1 by the board's own answer" in out
    assert "classifier off at the end" not in out

    (tmp_path / "bad.json").write_text("{}")
    assert knock_live.main(["--replay", str(log), "--classifier", str(tmp_path / "bad.json")]) == 2
    assert "bad.json: not a zone model file" in capsys.readouterr().err
