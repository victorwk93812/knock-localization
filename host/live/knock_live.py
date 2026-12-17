#!/usr/bin/env python3
"""Benchmark 1 on the laptop: an avatar that reacts to knocks and a plate map
that shows where the board thinks the knock was.

Usage (from host/):

    uv run live/knock_live.py --port /dev/ttyACM0         # the board
    uv run live/knock_live.py --sim                       # no board: keys 1-9
    uv run live/knock_live.py --replay ../data/live/<f>.log   # a logged session
    uv run live/knock_live.py --port /dev/ttyACM0 --sim   # board and keys
    uv run live/knock_live.py --port /dev/ttyACM0 --classifier ../data/live/zone_model.json

With --classifier the zone on the screen is the trained classifier's
(zone_model.py, train_zones.py) instead of the board's `HIT` answer; a status
line says which rule is active, and why when the classifier cannot be used.

Keys: F or F11 full screen, T light/dark, Esc leave full screen or quit,
Q quit. With --sim: 1-9 knock a zone (laid out like the plate on the numeric
keypad: 7 8 9 top row, 4 5 6 middle, 1 2 3 bottom), 0 or ? an uncertain
knock.

Every line received from the port or made by --sim is written with its host
time to <repository>/data/live/<date_time>.log (from host/: ../data/live),
wherever the program is started from; --replay reads such a file.

The serial port is read in a thread (sources.py); this file only moves lines
from the queue into the model (model.py) and draws it (render.py) at 60
frames a second. A line that arrives between two frames starts the next
frame at once, so the reaction does not wait for the frame timer.
"""

from __future__ import annotations

import argparse
import os
import queue
import sys
import time
from pathlib import Path
from typing import Callable, Sequence

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import pygame  # noqa: E402

import avatar as av  # noqa: E402
import protocol  # noqa: E402
import render  # noqa: E402
import sources  # noqa: E402
import zone_model  # noqa: E402
from model import LiveModel  # noqa: E402

DEFAULT_SIZE = (1280, 720)
DEFAULT_LOG_DIR = sources.DATA_DIR

_DIGIT_KEYS = {getattr(pygame, f"K_{d}"): d for d in range(10)}
_DIGIT_KEYS.update({getattr(pygame, f"K_KP{d}"): d for d in range(10)})


def key_to_knock(event: pygame.event.Event) -> tuple[bool, int | None]:
    """(is a knock key, zone). Digits 1-9 follow the numeric keypad; 0 and ?
    give an uncertain knock (zone None)."""
    if getattr(event, "unicode", "") == "?" or event.key in (pygame.K_QUESTION, pygame.K_SLASH):
        return True, None
    digit = _DIGIT_KEYS.get(event.key)
    if digit is None:
        return False, None
    return True, protocol.KEYPAD_ZONE.get(digit)


class App:
    """The window and its frame loop. `step()` is one frame; tests call it
    with their own clock and posted key events."""

    def __init__(
        self,
        size: tuple[int, int] = DEFAULT_SIZE,
        fullscreen: bool = False,
        sim: bool = False,
        dark: bool = False,
        fps: float = 60.0,
        source: str = "",
        log: sources.LineLog | None = None,
        trace: Callable[[str], None] | None = None,
        clock: Callable[[], float] = time.perf_counter,
        classifier: zone_model.ZoneModel | None = None,
    ) -> None:
        pygame.display.init()
        pygame.font.init()
        self.clock = clock
        self.t0 = clock()
        self.fps = fps
        self.queue: "queue.Queue[sources.Line | sources.Status]" = queue.Queue()
        self.model = LiveModel(clock(), classifier)
        self.sim = sources.Simulator(self.queue, clock) if sim else None
        self.log = log
        self.trace = trace
        self.theme = render.DARK if dark else render.LIGHT
        self.source = source
        self.source_ok = True
        self.running = True
        self.frames = 0
        self.draw_ms = 0.0  # running mean of the time to draw and show a frame
        self._carry: list[sources.Line | sources.Status] = []
        self._traced = 0
        self._windowed_size = size
        self._fullscreen = False
        self.screen = pygame.display.set_mode(size, pygame.RESIZABLE)
        pygame.display.set_caption("Knock localization: Benchmark 1")
        if fullscreen:
            self.toggle_fullscreen()
        self.renderer = render.Renderer()

    # -- input ------------------------------------------------------------

    def toggle_fullscreen(self) -> None:
        if self._fullscreen:
            self.screen = pygame.display.set_mode(self._windowed_size, pygame.RESIZABLE)
        else:
            self._windowed_size = self.screen.get_size()
            self.screen = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
        self._fullscreen = not self._fullscreen

    def handle_event(self, event: pygame.event.Event) -> None:
        if event.type == pygame.QUIT:
            self.running = False
        elif event.type == pygame.KEYDOWN:
            if event.key == pygame.K_q:
                self.running = False
            elif event.key == pygame.K_ESCAPE:
                if self._fullscreen:
                    self.toggle_fullscreen()
                else:
                    self.running = False
            elif event.key in (pygame.K_f, pygame.K_F11):
                self.toggle_fullscreen()
            elif event.key == pygame.K_t:
                self.theme = render.DARK if self.theme is render.LIGHT else render.LIGHT
            elif self.sim is not None:
                is_knock, zone = key_to_knock(event)
                if is_knock:
                    self.sim.knock(zone)

    def take(self, item: "sources.Line | sources.Status") -> None:
        """One item from a source."""
        if isinstance(item, sources.Status):
            if item.source != sources.SIM:
                self.source, self.source_ok = item.text, item.ok
            if self.trace:
                self.trace(f"source: {item.text}")
            return
        if self.log is not None and item.source != sources.REPLAY:
            self.log.write(item)
        event = self.model.feed(item.text, item.t, item.source)
        if self.trace and isinstance(event, protocol.Bad):
            self.trace(f"bad line ({event.reason}): {event.text!r}")

    def drain(self) -> None:
        items, self._carry = self._carry, []
        for item in items:
            self.take(item)
        while True:
            try:
                self.take(self.queue.get_nowait())
            except queue.Empty:
                return

    # -- output -----------------------------------------------------------

    def hint(self) -> str:
        return "keys 1-9: knock a zone, 0: not sure" if self.sim is not None else "knock on the plate"

    def step(self) -> bool:
        """Handle input, draw one frame, show it. Returns False to stop."""
        for event in pygame.event.get():
            self.handle_event(event)
        self.drain()
        now = self.clock()
        self.model.tick(now)
        self.screen = pygame.display.get_surface() or self.screen
        self.renderer.draw(self.screen, self.model, now, self.theme, self.source, self.source_ok, self.hint())
        pygame.display.flip()
        shown = self.clock()
        new = self.model.frame_shown(shown)
        self.frames += 1
        self.draw_ms += 0.05 * ((shown - now) * 1000.0 - self.draw_ms)
        if self.trace:
            self._trace_changes(new)
        return self.running

    def _trace_changes(self, latencies: list[float]) -> None:
        avatar = self.model.avatar
        fresh = avatar.count - self._traced
        if fresh > 0:
            for change in list(avatar.transitions)[-fresh:]:
                self.trace(f"t={change.time - self.t0:8.3f} s  avatar: {change.label()}")
            self._traced = avatar.count
        for ms in latencies:
            self.trace(f"              HIT line to frame shown: {ms:.1f} ms")

    def wait(self, frame_start: float) -> None:
        """Sleep until the next frame is due, or until a line arrives."""
        left = frame_start + 1.0 / self.fps - self.clock()
        if left <= 0:
            return
        try:
            self._carry.append(self.queue.get(timeout=left))
        except queue.Empty:
            pass

    def run(self, until: Callable[[], bool] | None = None) -> None:
        while self.running:
            start = self.clock()
            if not self.step():
                break
            if until is not None and until():
                break
            self.wait(start)

    def close(self) -> None:
        if self.log is not None:
            self.log.close()
        pygame.display.quit()


# --------------------------------------------------------------------------
# Pose pictures (to look at the avatar without a display)
# --------------------------------------------------------------------------

#: A characteristic moment of each action, seconds after its start.
POSE_TIMES = {0: (0.6, 0.7), 1: (0.6,), 2: (0.8,), 3: (0.45, 1.8), 4: (0.35, 0.6), 5: (0.5, 0.7), 6: (0.8,), 7: (1.0,), 8: (0.12, 0.5)}


def render_poses(out_dir: Path, size: tuple[int, int] = (1280, 720), dark: bool = False) -> list[Path]:
    """Save a PNG of the whole window for the idle pose, each action and the
    "not sure" reaction, and one sheet with all the figures side by side."""
    pygame.display.init()
    pygame.font.init()
    out_dir.mkdir(parents=True, exist_ok=True)
    theme = render.DARK if dark else render.LIGHT
    renderer = render.Renderer()
    sim = sources.Simulator(queue.Queue())
    paths = []

    def frame(name: str, zone: int | None | str, t: float) -> None:
        model = LiveModel(0.0)
        if zone != "idle":
            for text in sim.lines(zone):  # type: ignore[arg-type]
                model.feed(text, 10.0, sources.SIM)
        surface = pygame.Surface(size)
        renderer.draw(surface, model, 10.0 + t, theme, "pose picture", True, "knock on the plate")
        path = out_dir / f"{name}.png"
        pygame.image.save(surface, str(path))
        paths.append(path)

    frame("idle", "idle", 1.0)
    for zone, times in POSE_TIMES.items():
        for i, t in enumerate(times):
            suffix = "" if len(times) == 1 else f"_{'ab'[i]}"
            frame(f"zone{zone}_{av.ACTION_NAMES[zone].replace(' ', '_')}{suffix}", zone, t)
    frame("not_sure", None, 0.5)

    # The sheet: only the figures, each at its most typical moment.
    cells = [("idle", None, 1.0)] + [(f"{z} {av.ACTION_NAMES[z]}", z, POSE_TIMES[z][-1]) for z in range(9)]
    cells.append((av.UNSURE_NAME, "?", 0.5))
    cols, cw, ch = 4, 400, 520
    rows = -(-len(cells) // cols)
    sheet = pygame.Surface((cols * cw, rows * ch))
    sheet.fill(theme.bg)
    view = render.AvatarView(renderer.fonts)
    for i, (name, zone, t) in enumerate(cells):
        if zone is None:
            pose = av.idle_pose(t)
        elif zone == "?":
            pose = av.unsure_pose(t)
        else:
            pose = av.action_pose(zone, t)
        rect = pygame.Rect((i % cols) * cw, (i // cols) * ch, cw, ch)
        view.draw(sheet, rect, pose, name, "", theme)
    path = out_dir / "sheet.png"
    pygame.image.save(sheet, str(path))
    paths.append(path)
    return paths


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------


def _parse_size(text: str) -> tuple[int, int]:
    try:
        w, h = (int(v) for v in text.lower().split("x"))
    except ValueError:
        raise argparse.ArgumentTypeError("expected WIDTHxHEIGHT, e.g. 1280x720") from None
    return w, h


def _parse_keys(text: str) -> list[tuple[float, str]]:
    """`7@0.5,5@2,?@3.5` -> [(0.5, "7"), (2.0, "5"), (3.5, "?")]."""
    out = []
    for part in text.split(","):
        key, sep, when = part.strip().partition("@")
        try:
            if not sep or len(key) != 1 or key not in "0123456789?":
                raise ValueError
            out.append((float(when), key))
        except ValueError:
            raise argparse.ArgumentTypeError("expected KEY@SECONDS,... with keys 0-9 or ?, e.g. 7@0.5,5@2,?@3.5") from None
    return sorted(out)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Benchmark 1 live display: avatar, plate map, amplitude bars.")
    p.add_argument("--port", help="serial port of the ST-LINK virtual COM port, e.g. /dev/ttyACM0 or COM5")
    p.add_argument("--baud", type=int, default=protocol.DEFAULT_BAUD)
    p.add_argument("--replay", type=Path, metavar="FILE", help="play back a logged session")
    p.add_argument("--speed", type=float, default=1.0, help="replay speed factor (default 1 = original timing)")
    p.add_argument("--max-gap", type=float, metavar="S", help="shorten pauses in the replayed log to S seconds")
    p.add_argument("--exit-at-end", action="store_true", help="close the window when the replay has finished")
    p.add_argument("--sim", action="store_true", help="keys 1-9 knock a zone, 0 or ? an uncertain knock")
    p.add_argument("--log-dir", type=Path, default=DEFAULT_LOG_DIR, help="directory of the session logs (default: data/live at the top of the repository)")
    p.add_argument("--no-log", action="store_true", help="do not write a log file")
    p.add_argument("--classifier", type=Path, metavar="MODEL.json", help="show the zone of the trained classifier (train_zones.py) instead of the board's")
    p.add_argument("--size", type=_parse_size, default=DEFAULT_SIZE, metavar="WxH", help="window size (default 1280x720)")
    p.add_argument("--fullscreen", action="store_true", help="start in full screen (F or F11 toggles)")
    p.add_argument("--dark", action="store_true", help="start with the dark colours (T toggles)")
    p.add_argument("--fps", type=float, default=60.0)
    p.add_argument("--trace", action="store_true", help="print every change of the avatar's state and each host latency")
    p.add_argument("--duration", type=float, metavar="S", help="close the window after S seconds (for scripted runs)")
    p.add_argument("--sim-keys", type=_parse_keys, metavar="K@S,...", help="with --sim: press keys by script, e.g. 7@0.5,5@2,?@3.5")
    p.add_argument("--poses", type=Path, metavar="DIR", help="save PNG pictures of every pose to DIR and exit")
    return p


def _key_event(key: str) -> pygame.event.Event:
    code = pygame.K_QUESTION if key == "?" else getattr(pygame, f"K_{key}")
    return pygame.event.Event(pygame.KEYDOWN, key=code, unicode=key, mod=0)


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.poses:
        for path in render_poses(args.poses, args.size, args.dark):
            print(path)
        pygame.display.quit()
        return 0
    if not (args.port or args.replay or args.sim):
        print("error: give --port PORT, --replay FILE or --sim", file=sys.stderr)
        return 2
    if args.port and args.replay:
        print("error: --port and --replay cannot be combined", file=sys.stderr)
        return 2
    if args.sim_keys and not args.sim:
        print("error: --sim-keys needs --sim", file=sys.stderr)
        return 2

    entries = []
    if args.replay:
        try:
            entries = sources.load_log(args.replay)
            schedule = sources.replay_schedule(entries, args.speed, lead_s=0.5, max_gap_s=args.max_gap)
        except (OSError, ValueError) as err:
            print(f"error: {err}", file=sys.stderr)
            return 2
        if not entries:
            print(f"error: {args.replay}: no lines to replay", file=sys.stderr)
            return 2

    classifier = None
    if args.classifier:
        try:
            classifier = zone_model.load(args.classifier)
        except (OSError, ValueError) as err:
            print(f"error: {err}", file=sys.stderr)
            return 2
        print(f"zone rule: {classifier.describe()}")

    trace = (lambda text: print(text, flush=True)) if args.trace else None
    log = None
    if (args.port or args.sim) and not args.no_log:
        log = sources.LineLog(sources.log_path(args.log_dir), time.perf_counter())
        print(f"log: {log.path}")
    names = [n for n in (args.port, f"replay {args.replay.name}" if args.replay else None, "keys" if args.sim else None) if n]
    app = App(args.size, args.fullscreen, args.sim, args.dark, args.fps, " + ".join(names), log, trace, classifier=classifier)

    threads = []
    if args.port:
        label = args.port + (" + keys" if args.sim else "")
        threads.append(sources.PortReader(lambda: sources.open_serial(args.port, args.baud), app.queue, label=label))
    replay_thread = None
    if args.replay:
        label = f"replay {args.replay.name}" + (f" x{args.speed:g}" if args.speed != 1 else "") + (" + keys" if args.sim else "")
        replay_thread = sources.ReplayThread(sources.Replay(schedule), app.queue, label=label)
        threads.append(replay_thread)
    for thread in threads:
        thread.start()

    start = time.perf_counter()
    script = list(args.sim_keys or [])
    ended_at: list[float] = []

    def until() -> bool:
        now = time.perf_counter()
        while script and now - start >= script[0][0]:
            pygame.event.post(_key_event(script.pop(0)[1]))
        if args.duration is not None and now - start >= args.duration:
            return True
        if args.exit_at_end and replay_thread is not None and replay_thread.finished.is_set():
            # Let the last reaction finish before closing.
            if not ended_at:
                ended_at.append(now)
            return app.model.avatar.state == av.IDLE and app.queue.empty() and now - ended_at[0] > 0.4
        return False

    try:
        app.run(until)
    except KeyboardInterrupt:
        pass
    finally:
        for thread in threads:
            thread.stop()
        app.close()

    stream = app.model.stream
    print(
        f"{len(stream.knocks)} knock(s), {stream.uncertain} not sure; {stream.lines} line(s), "
        f"{stream.bad_lines} bad; {app.frames} frame(s), about {app.draw_ms:.1f} ms each to draw"
    )
    if classifier is not None:
        model = app.model
        print(f"zone rule: {model.classified} knock(s) by the classifier, {model.fallbacks} by the board's own answer")
        reason = classifier.why_off(stream.settings)
        if reason is not None:
            print(f"classifier off at the end: {reason}")
    latency = app.model.latency()
    if latency is not None:
        print(f"HIT line to frame shown: last {latency.last_ms:.1f} ms, median {latency.median_ms:.1f} ms, "
              f"max {latency.max_ms:.1f} ms over {latency.count} hit(s)")  # fmt: skip
    if log is not None:
        print(f"log: {log.path} ({log.lines} line(s))")
    return 0


if __name__ == "__main__":
    sys.exit(main())
