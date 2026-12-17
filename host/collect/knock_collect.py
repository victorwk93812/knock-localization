#!/usr/bin/env python3
"""Collection mode on the laptop: a guided session that records every knock
with the position it was made at (the dataset of Benchmark 2).

Usage (from host/):

    uv run collect/knock_collect.py --port /dev/ttyACM0 --person A     # the board
    uv run collect/knock_collect.py --sim                              # no board: Space knocks
    uv run collect/knock_collect.py --sim --sim-auto 0.2 --per-point 3 # a rehearsal that runs by itself
    uv run collect/knock_collect.py --replay <session>/raw.log         # the lines of a recorded session
    uv run collect/knock_collect.py --port /dev/ttyACM0 --resume ../data/collect/<session>
    uv run collect/knock_collect.py rebuild ../data/collect/<session>  # knocks.npz from raw.log + labels.jsonl
    uv run collect/knock_collect.py summary ../data/collect/<session> [...]

The program shows where to knock and when (green = the next knock counts),
takes each knock the firmware sends for the point that is shown, checks it
and writes it to `data/collect/<date-time>_<set>/` at the top of the
repository: raw.log, labels.jsonl, session.json, knocks.npz (README.md).

Keys in the window: U or Backspace undo the last knock, S skip the point in
this pass (Shift+S in all passes), P pause and resume, Q or Esc quit (the
session can be continued with --resume), F full screen, T light/dark. With
--sim: Space or Enter knock at the target, a mouse click knocks where it
points, D sends a damaged knock.

With --no-window the same commands are typed, followed by Enter: u, s, S,
p, q; with --sim: k (a knock at the target), k X Y (a knock at X, Y cm),
d (a damaged knock).

The session's logic is in kc_session.py, the files in kc_store.py, the line
format in kc_protocol.py; this file is the window, the terminal and the
command line.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import random
import re
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Iterable, Sequence, TextIO

import kc_paths
import sources
from evaluate import END_OF_INPUT, Command, queue_items

import kc_protocol as kp
import kc_session as cs
import kc_sim
import kc_store as ks
import kc_summary

DEFAULT_SIZE = (1280, 720)
FORCES = ("soft", "medium", "hard")
_TAG_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,23}")

WINDOW_KEYS = ("U undo the last knock     P pause / resume     Q quit (continue later with --resume)",
               "S skip the point in this pass     Shift+S skip it in all passes     F full screen     T colours")  # fmt: skip
SIM_KEYS = "simulation:  Space knock at the target     click: knock there     D a damaged knock"
TEXT_COMMANDS = "u = undo the last knock, s = skip the point in this pass, S = skip it in all passes, p = pause/resume, q = quit"
TEXT_SIM_COMMANDS = "k = a knock at the target, k X Y = a knock at X, Y cm, d = a damaged knock"


# --------------------------------------------------------------------------
# From the sources to the session
# --------------------------------------------------------------------------


class Driver:
    """Hands the received lines to the session and runs the simulation.
    Shared by the window and the terminal."""

    def __init__(
        self,
        session: cs.Collector,
        clock: Callable[[], float] = time.perf_counter,
        sim: kc_sim.CollectSim | None = None,
        sim_auto: float | None = None,
        jitter_cm: float = 0.3,
        seed: int = 1,
        source: str = "",
    ) -> None:
        self.session = session
        self.clock = clock
        self.sim = sim
        self.sim_auto = sim_auto
        self.jitter_cm = jitter_cm
        self.queue: "queue.Queue[sources.Line | sources.Status | Command]" = queue.Queue()
        self.source = source
        self.source_ok = True
        self.last_line_t: float | None = None
        self.phase = session.phase(clock())
        self.phase_since = clock()
        self._rng = random.Random(seed)

    def take(self, item: "sources.Line | sources.Status") -> None:
        if isinstance(item, sources.Status):
            self.source, self.source_ok = item.text, item.ok
        else:
            self.last_line_t = item.t
            self.session.feed(item)

    def tick(self, now: float) -> bool:
        """Once per frame or per item: the simulation's lines, the automatic
        knock. True when the next knock has just begun to count (the moment
        for the sound)."""
        if self.sim is not None:
            for text in self.sim.tick(now):
                self.last_line_t = now
                self.session.feed(sources.Line(now, sources.SIM, text))
        phase = self.session.phase(now)
        became = phase == cs.KNOCK and self.phase != cs.KNOCK
        if phase != self.phase:
            self.phase, self.phase_since = phase, now
        if self.sim_auto is not None and phase == cs.KNOCK and now - self.phase_since >= self.sim_auto:
            self.sim_knock(now)
        return became

    def sim_knock(self, now: float, pos_cm: tuple[float, float] | None = None, damage: str | None = None) -> bool:
        """A simulated knock at `pos_cm`, or near the target (a hand does
        not hit the mark exactly)."""
        if self.sim is None:
            return False
        if pos_cm is None:
            target = self.session.target
            if target is None:
                return False
            pos_cm = (target.x_cm + self._rng.gauss(0.0, self.jitter_cm), target.y_cm + self._rng.gauss(0.0, self.jitter_cm))
        return self.sim.knock(pos_cm, now, damage=damage)

    def command(self, name: str, now: float) -> None:
        if name == "undo":
            self.session.undo(now)
        elif name == "skip":
            self.session.skip(now)
        elif name == "skip_point":
            self.session.skip(now, whole_point=True)
        elif name == "pause":
            self.session.toggle_pause(now)


# --------------------------------------------------------------------------
# The terminal
# --------------------------------------------------------------------------


def run_text(
    driver: Driver,
    items: Iterable["sources.Line | sources.Status | Command | None"],
    out: TextIO,
    stop_at_end_of_input: bool = False,
    until: Callable[[], bool] | None = None,
) -> None:
    """Run the session over `items`: received lines, typed commands, None
    when nothing happened for a moment. Returns when all points are done, on
    `q`, when `until()` says so or when `items` ends."""
    session = driver.session

    def tell() -> None:
        for notice in session.take_notices():
            if notice.kind == "target":
                c = session.counts()
                print(f"[{c['accepted']:>4}/{c['wanted']}] {notice.text}", file=out, flush=True)
            else:
                mark = "!! " if notice.kind == "warn" else "   "
                print(f"        {mark}{notice.text}", file=out, flush=True)

    print(f"session: {session.directory}", file=out)
    print(f"commands (then Enter): {TEXT_COMMANDS}", file=out)
    if driver.sim is not None:
        print(f"simulation: {TEXT_SIM_COMMANDS}", file=out)
    tell()
    for item in items:
        now = driver.clock()
        if isinstance(item, sources.Line):
            driver.take(item)
        elif isinstance(item, sources.Status):
            driver.take(item)
            print(f"           ({item.text})", file=out, flush=True)
        elif item is END_OF_INPUT:
            if stop_at_end_of_input:
                return
        elif item is not None:
            words = item.text.split()
            word = words[0] if words else ""
            if word.lower() == "q":
                return
            if word.lower() in ("u", "r"):  # r = redo, as in live/evaluate.py
                driver.command("undo", now)
            elif word in ("S", "ss"):
                driver.command("skip_point", now)
            elif word == "s":
                driver.command("skip", now)
            elif word.lower() == "p":
                driver.command("pause", now)
            elif driver.sim is not None and word.lower() in ("k", "d"):
                pos = None
                if len(words) == 3:
                    try:
                        pos = (float(words[1]), float(words[2]))
                    except ValueError:
                        pos = None
                if not driver.sim_knock(now, pos, damage=kc_sim.MERGE if word.lower() == "d" else None):
                    print("           (the simulated firmware is not armed yet)", file=out, flush=True)
            elif word:
                print(f"           {item.text.strip()!r}: not a command ({TEXT_COMMANDS})", file=out, flush=True)
        if driver.tick(now):
            print("        >>> knock now", file=out, flush=True)
        tell()
        if session.done or (until is not None and until()):
            return


def _stdin_reader(q: "queue.Queue", stdin: TextIO) -> None:
    for line in stdin:
        q.put(Command(line))
    q.put(END_OF_INPUT)


# --------------------------------------------------------------------------
# The window
# --------------------------------------------------------------------------


class Beeper:
    """A short tone when the next knock begins to count. Silent if there is
    no sound device."""

    def __init__(self, enabled: bool = True) -> None:
        self._sound = None
        if not enabled:
            return
        try:
            import numpy as np
            import pygame

            pygame.mixer.init(frequency=44100, size=-16, channels=1, buffer=512)
            rate = pygame.mixer.get_init()[0]
            t = np.arange(int(0.09 * rate)) / rate
            wave = np.sin(2 * np.pi * 880.0 * t) * np.minimum(1.0, np.minimum(t, t[-1] - t) / 0.01)
            samples = (wave * 0.35 * 32767).astype("<i2")
            channels = pygame.mixer.get_init()[2]
            self._sound = pygame.mixer.Sound(buffer=np.repeat(samples, channels).tobytes())
        except Exception:  # no device, no mixer: the colours still tell
            self._sound = None

    def play(self) -> None:
        if self._sound is not None:
            try:
                self._sound.play()
            except Exception:
                pass


class App:
    """The window and its frame loop. `step()` is one frame; tests call it
    with their own clock and posted key events."""

    def __init__(
        self,
        driver: Driver,
        size: tuple[int, int] = DEFAULT_SIZE,
        fullscreen: bool = False,
        dark: bool = False,
        fps: float = 30.0,
        sound: bool = True,
    ) -> None:
        import pygame

        import kc_view
        import render

        self.pg, self.view, self.render = pygame, kc_view, render
        pygame.display.init()
        pygame.font.init()
        self.driver = driver
        self.clock = driver.clock
        self.fps = fps
        self.theme = render.DARK if dark else render.LIGHT
        self.running = True
        self.frames = 0
        self.beeps = 0
        self._carry: list = []
        self._windowed_size = size
        self._fullscreen = False
        self.screen = pygame.display.set_mode(size, pygame.RESIZABLE)
        pygame.display.set_caption("Knock localization: collection")
        if fullscreen:
            self.toggle_fullscreen()
        self.fonts = render.Fonts()
        self.beeper = Beeper(sound)
        self.layout = kc_view.layout(self.screen.get_size())

    def toggle_fullscreen(self) -> None:
        pg = self.pg
        if self._fullscreen:
            self.screen = pg.display.set_mode(self._windowed_size, pg.RESIZABLE)
        else:
            self._windowed_size = self.screen.get_size()
            self.screen = pg.display.set_mode((0, 0), pg.FULLSCREEN)
        self._fullscreen = not self._fullscreen

    def handle_event(self, event) -> None:
        pg, now = self.pg, self.clock()
        if event.type == pg.QUIT:
            self.running = False
        elif event.type == pg.MOUSEBUTTONDOWN and self.driver.sim is not None and getattr(event, "button", 1) == 1:
            pos = self.view.to_cm(self.layout.plate, event.pos)
            if pos is not None:
                self.driver.sim_knock(now, pos)
        elif event.type == pg.KEYDOWN:
            shift = bool(getattr(event, "mod", 0) & pg.KMOD_SHIFT)
            if event.key == pg.K_q:
                self.running = False
            elif event.key == pg.K_ESCAPE:
                if self._fullscreen:
                    self.toggle_fullscreen()
                else:
                    self.running = False
            elif event.key in (pg.K_f, pg.K_F11):
                self.toggle_fullscreen()
            elif event.key == pg.K_t:
                self.theme = self.render.DARK if self.theme is self.render.LIGHT else self.render.LIGHT
            elif event.key in (pg.K_u, pg.K_BACKSPACE):
                self.driver.command("undo", now)
            elif event.key == pg.K_s:
                self.driver.command("skip_point" if shift else "skip", now)
            elif event.key == pg.K_p:
                self.driver.command("pause", now)
            elif self.driver.sim is not None and event.key in (pg.K_SPACE, pg.K_RETURN, pg.K_KP_ENTER):
                self.driver.sim_knock(now)
            elif self.driver.sim is not None and event.key == pg.K_d:
                self.driver.sim_knock(now, damage=kc_sim.MERGE)

    def drain(self) -> None:
        items, self._carry = self._carry, []
        for item in items:
            self.driver.take(item)
        while True:
            try:
                self.driver.take(self.driver.queue.get_nowait())
            except queue.Empty:
                return

    def keys_text(self) -> tuple[str, ...]:
        return WINDOW_KEYS + ((SIM_KEYS,) if self.driver.sim is not None else ())

    def step(self) -> bool:
        """Handle input, draw one frame, show it. Returns False to stop."""
        pg = self.pg
        for event in pg.event.get():
            self.handle_event(event)
        self.drain()
        now = self.clock()
        if self.driver.tick(now):
            self.beeps += 1
            self.beeper.play()
        self.driver.session.take_notices()  # the window shows the state itself
        self.screen = pg.display.get_surface() or self.screen
        age = None if self.driver.last_line_t is None else max(0.0, now - self.driver.last_line_t)
        self.layout = self.view.draw(
            self.screen, self.driver.session, now, self.theme, self.fonts,
            self.driver.source, self.driver.source_ok, age, self.keys_text(),
        )  # fmt: skip
        self.overlay(now)
        pg.display.flip()
        self.frames += 1
        return self.running

    def overlay(self, now: float) -> None:
        """Drawn over the finished frame, before it is shown. Nothing here;
        `locate/live_eval.py` adds the position estimate."""

    def wait(self, frame_start: float) -> None:
        """Sleep until the next frame is due, or until a line arrives."""
        left = frame_start + 1.0 / self.fps - self.clock()
        if left <= 0:
            return
        try:
            self._carry.append(self.driver.queue.get(timeout=left))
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

    def screenshot(self, path: Path | str) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.pg.image.save(self.screen, str(path))
        return path

    def close(self) -> None:
        try:
            self.pg.mixer.quit()
        except Exception:
            pass
        self.pg.display.quit()


# --------------------------------------------------------------------------
# Opening a session
# --------------------------------------------------------------------------


def _tag(kind: str) -> Callable[[str], str]:
    def check(text: str) -> str:
        if not _TAG_RE.fullmatch(text):
            raise argparse.ArgumentTypeError(f"{kind}: letters, digits, - and _ only, at most 24 characters")
        return text

    return check


def new_session(args, now: float, epoch: Callable[[float], float], source: str) -> cs.Collector:
    points = cs.read_points(args.points) if args.points else cs.default_points()
    seed = args.seed if args.seed is not None else int(time.time()) % 100_000
    plan = cs.make_plan(len(points), args.per_point, args.order, args.passes, seed)
    person = args.person or ("sim" if args.sim and not args.port else "replay" if args.replay else None)
    if person is None:
        raise ValueError("give --person TAG: a tag such as A or B (not a name)")
    meta = cs.session_meta(
        points, plan, set_name=args.set, person=person, tool=args.tool, force=args.force, note=args.note,
        order=args.order, passes=args.passes, per_point=args.per_point, seed=seed, source=source, started=epoch(now),
    )  # fmt: skip
    directory = ks.new_session_dir(args.out, args.set, epoch(now))
    return cs.Collector(directory, meta, points, plan, now=now, epoch=epoch, settle_s=args.settle, max_cells=args.label_cells)


def resume_session(args, now: float, epoch: Callable[[float], float], source: str) -> cs.Collector:
    directory = Path(args.resume)
    try:
        meta = json.loads((directory / ks.SESSION).read_text(encoding="utf-8"))
    except ValueError as err:
        raise ValueError(f"{directory / ks.SESSION}: {err}") from None
    if not isinstance(meta, dict) or meta.get("format_version") != ks.FORMAT_VERSION:
        raise ValueError(f"{directory / ks.SESSION}: not a session of format version {ks.FORMAT_VERSION}")
    points, plan = cs.plan_from_meta(meta)
    state = ks.load_session_state(directory)
    meta["resumed"] = list(meta.get("resumed", [])) + [
        {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(epoch(now))), "source": source}
    ]
    return cs.Collector(
        directory, meta, points, plan, now=now, epoch=epoch, settle_s=args.settle, max_cells=args.label_cells, resumed=state
    )


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------


def _parse_size(text: str) -> tuple[int, int]:
    try:
        w, h = (int(v) for v in text.lower().split("x"))
    except ValueError:
        raise argparse.ArgumentTypeError("expected WIDTHxHEIGHT, e.g. 1280x720") from None
    return w, h


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Collection mode: a guided session that records labelled knocks (dataset format 1).")
    sub = p.add_subparsers(dest="command")

    r = sub.add_parser("run", help="record a session (the default when no command is given)")
    g = r.add_argument_group("source")
    g.add_argument("--port", help="serial port of the ST-LINK virtual COM port, e.g. /dev/ttyACM0 or COM5")
    g.add_argument("--baud", type=int, default=921_600)
    g.add_argument("--replay", type=Path, metavar="FILE", help="take the lines from a raw.log, with their original timing")
    g.add_argument("--speed", type=float, default=1.0, help="replay speed factor (default 1)")
    g.add_argument("--max-gap", type=float, metavar="S", help="shorten pauses in the replayed log to S seconds")
    g.add_argument("--sim", action="store_true", help="a made-up knock_collect stream; knocks from the keyboard, the mouse or --sim-auto")
    g.add_argument("--sim-auto", type=float, metavar="S", help="with --sim: knock at the target by itself, S seconds after it turns green")
    g.add_argument("--sim-damage", type=float, default=0.0, metavar="P", help="with --sim: share of the knocks that the link damages (default 0)")
    g.add_argument("--sim-seed", type=int, default=1)
    g = r.add_argument_group("session")
    g.add_argument("--resume", type=Path, metavar="DIR", help="continue the session in DIR where it stopped")
    g.add_argument("--out", type=Path, default=kc_paths.DATA_DIR, help="where session directories are made (default: data/collect at the top of the repository)")
    g.add_argument("--set", type=_tag("--set"), default="main", help="name of the set: main, or a robustness set such as soft, pen, object, typing (default main)")
    g.add_argument("--person", type=_tag("--person"), help="a tag for the person who knocks, such as A or B. NEVER a real name: the tag is stored in the dataset")
    g.add_argument("--tool", type=_tag("--tool"), default="fingertip", help="what knocks: fingertip, knuckle, pen, ... (default fingertip)")
    g.add_argument("--force", choices=FORCES, default="medium", help="how hard (default medium)")
    g.add_argument("--note", default="", help="free text for session.json (no names)")
    g.add_argument("--points", type=Path, metavar="FILE", help="CSV id,x_cm,y_cm of the points (default: the 7 x 5 test grid)")
    g.add_argument("--per-point", type=int, default=cs.DEFAULT_PER_POINT, metavar="N", help="knocks per point (default 15)")
    g.add_argument("--order", choices=cs.ORDERS, default=cs.PASSES, help="passes: every point in each pass, shuffled (default); sequential: all knocks of a point at once, in list order")
    g.add_argument("--passes", type=int, default=cs.DEFAULT_PASSES, metavar="N", help="number of passes (default 3: 5 knocks per visit)")
    g.add_argument("--seed", type=int, help="seed of the shuffle (default: from the clock; it is saved)")
    g.add_argument("--settle", type=float, default=cs.DEFAULT_SETTLE_S, metavar="S", help="ignore knocks for S seconds after the target changes or a key is pressed (default 1)")
    g.add_argument("--label-cells", type=float, default=1.0, metavar="C", help="warn when the strongest sensor is more than C cell spacings from the target (default 1)")
    g = r.add_argument_group("display")
    g.add_argument("--no-window", action="store_true", help="text only: prompts on the terminal, commands typed with Enter")
    g.add_argument("--size", type=_parse_size, default=DEFAULT_SIZE, metavar="WxH")
    g.add_argument("--fullscreen", action="store_true")
    g.add_argument("--dark", action="store_true")
    g.add_argument("--no-sound", action="store_true", help="no tone when the next knock begins to count")
    g.add_argument("--exit-at-end", action="store_true", help="close when all points are done or the replay has finished")
    g.add_argument("--duration", type=float, metavar="S", help="stop after S seconds (for scripted runs)")
    g.add_argument("--screenshot", type=Path, metavar="PNG", help="save the last frame of the window on exit")

    b = sub.add_parser("rebuild", help="build knocks.npz again from raw.log and labels.jsonl")
    b.add_argument("dirs", nargs="+", type=Path, metavar="DIR")
    s = sub.add_parser("summary", help="knocks per point, clipping, missing sensors")
    s.add_argument("dirs", nargs="+", type=Path, metavar="DIR")
    return p


def _rebuild(args, out: TextIO) -> int:
    for directory in args.dirs:
        state = ks.rebuild(directory)
        c = ks.counts(state.journal.labels)
        print(
            f"{directory / ks.NPZ}: {len(state.stored)} knocks ({c['accepted']} accepted, {c['rejected']} rejected, "
            f"{c['damaged']} damaged) from {state.log_lines} lines, {state.knocks_in_log} knocks in the log, {state.bad_lines} bad lines",
            file=out,
        )
        if state.unmatched:
            print(f"  warning: {state.unmatched} labelled knock(s) are not whole in {ks.RAW_LOG} and were left out", file=out)
    return 0


def _summary(args, out: TextIO) -> int:
    summaries = []
    for directory in args.dirs:
        summary = kc_summary.summarize(directory)
        summaries.append(summary)
        print(kc_summary.format_summary(summary), file=out)
    if len(summaries) > 1:
        print(kc_summary.format_total(summaries), file=out)
    return 0


def _run(args, out: TextIO, stdin: TextIO) -> int:
    if not (args.port or args.replay or args.sim):
        raise ValueError("give --port PORT, --replay FILE or --sim")
    if args.port and args.replay:
        raise ValueError("--port and --replay cannot be combined")
    if (args.sim_auto is not None or args.sim_damage) and not args.sim:
        raise ValueError("--sim-auto and --sim-damage need --sim")
    schedule = []
    if args.replay:
        entries = sources.load_log(args.replay)
        if not entries:
            raise ValueError(f"{args.replay}: no lines to replay")
        schedule = sources.replay_schedule(entries, args.speed, lead_s=0.2, max_gap_s=args.max_gap)

    clock = time.perf_counter
    now = clock()
    offset = time.time() - now
    names = [n for n in (args.port, f"replay of {args.replay.name}" if args.replay else None, "simulation" if args.sim else None) if n]
    source = " + ".join(names)
    session = (resume_session if args.resume else new_session)(args, now, lambda t: t + offset, source)
    sim = None
    if args.sim:
        settings = session.settings or kp.DEFAULT_SETTINGS
        strength = kc_sim.FORCE_STRENGTH.get(str(session.meta.get("force")), 1.0)
        sim = kc_sim.CollectSim(settings, args.sim_seed, damage=args.sim_damage, strength=strength)
    driver = Driver(session, clock, sim, args.sim_auto, seed=args.sim_seed, source=source)

    threads: list = []
    replay_thread = None
    if args.port:
        threads.append(sources.PortReader(lambda: sources.open_serial(args.port, args.baud), driver.queue, label=args.port))
    if args.replay:
        replay_thread = sources.ReplayThread(sources.Replay(schedule), driver.queue, label=source)
        threads.append(replay_thread)
    for thread in threads:
        thread.start()

    def until() -> bool:
        if args.duration is not None and clock() - now >= args.duration:
            return True
        if args.exit_at_end:
            if session.done:
                return True
            if replay_thread is not None and replay_thread.finished.is_set() and driver.queue.empty():
                return True
        return False

    app = None
    try:
        if args.no_window:
            threading.Thread(target=_stdin_reader, args=(driver.queue, stdin), name="stdin", daemon=True).start()
            run_text(driver, queue_items(driver.queue, timeout=0.05), out, stop_at_end_of_input=False, until=until)
        else:
            print(f"session: {session.directory}", file=out, flush=True)
            app = App(driver, args.size, args.fullscreen, args.dark, sound=not args.no_sound)
            app.run(until)
    except KeyboardInterrupt:
        print("\nstopped", file=out)
    finally:
        for thread in threads:
            thread.stop()
        session.close(clock())
        if app is not None:
            if args.screenshot:
                print(f"screenshot: {app.screenshot(args.screenshot)}", file=out)
            app.close()

    c = session.counts()
    print(
        f"{c['accepted']} of {c['wanted']} knocks accepted; {c['rejected']} undone, {c['damaged']} damaged, "
        f"{c['ignored']} ignored, {c['bad_lines']} bad line(s)",
        file=out,
    )
    print(f"saved: {session.directory}", file=out)
    if not session.done:
        print(f"not complete; continue with: --resume {session.directory}", file=out)
    return 0


COMMANDS = ("run", "rebuild", "summary")


def main(argv: Sequence[str] | None = None, out: TextIO | None = None, stdin: TextIO | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or (argv[0] not in COMMANDS and argv[0] not in ("-h", "--help")):
        argv = ["run", *argv]
    args = build_parser().parse_args(argv)
    out = out if out is not None else sys.stdout
    try:
        if args.command == "rebuild":
            return _rebuild(args, out)
        if args.command == "summary":
            return _summary(args, out)
        return _run(args, out, stdin if stdin is not None else sys.stdin)
    except (ValueError, OSError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
    sys.exit(main())
