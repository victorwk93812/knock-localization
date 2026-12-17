"""`locate live`: the position of each knock, live, from the stream of the
`knock_collect` firmware and a model of `locate train`.

    uv run python -m locate live --port /dev/ttyACM0 --model ../data/locate/model.npz
    uv run python -m locate live --sim --model <model>                 # no board: click on the plate
    uv run python -m locate live --replay <raw.log> --model <model>    # a recorded stream
    uv run python -m locate live --port /dev/ttyACM0 --model <model> --no-window

The board runs `knock_collect` unchanged. Every received line is logged with
its host time under `data/locate/live/` (the format of `raw.log`, so the log
can be replayed). The lines are parsed and put together into knocks by
`collect/kc_protocol.py`; `live_estimate.Estimator` turns a finished knock
into a position. This file holds the state of the display, the terminal
mode, the window's frame loop and the command.

Keys in the window: Q or Esc quit, F full screen, T light/dark, C clear the
trail. With --sim: a click knocks where it points, Space knocks at a random
place, D sends a damaged knock. With --no-window and --sim, typed and
followed by Enter: k (a random place), k X Y (at X, Y cm), d (damaged), q.
"""

from __future__ import annotations

import queue
import random
import statistics
import threading
import time
from collections import Counter, deque
from pathlib import Path
from typing import Callable, Iterable, TextIO

import kc_paths
import kc_protocol as kp
import kc_sim
import kc_store as ks
import knock_collect
import plate as geometry
import sources
import trained as tr
from evaluate import END_OF_INPUT, Command, queue_items
from live_estimate import Estimate, Estimator

#: Where the logs of `locate live` go: data/locate/live at the top of the
#: repository, whatever the current directory is. `data/` is git-ignored.
LIVE_DIR = kc_paths.HOST_DIR.parent / "data" / "locate" / "live"
DEFAULT_TRAIL = 8
PROGRAM = "locate live"

WINDOW_KEYS = ("Q quit     F full screen     T colours     C clear the trail",)
SIM_KEYS = "simulation:  click: knock there     Space: a random place     D a damaged knock"
TEXT_SIM_COMMANDS = "k = a knock at a random place, k X Y = a knock at X, Y cm, d = a damaged knock, q = quit"


class LiveState:
    """Everything the display shows. `feed` every received line; it returns
    the estimates of the knocks that the line finished."""

    def __init__(self, estimator: Estimator, log: ks.RawLog | None = None, trail: int = DEFAULT_TRAIL) -> None:
        self.estimator = estimator
        self.log = log
        self.assembler = kp.KnockAssembler()
        self.trail: deque[Estimate] = deque(maxlen=max(1, trail) + 1)  # the last one and `trail` before it
        self.estimates: list[Estimate] = []
        self.last: Estimate | None = None
        self.firmware_status = ""
        self.lines = 0
        #: True position of the knock that is on its way (simulation).
        self.expected_cm: tuple[float, float] | None = None
        self.model_text = estimator.model.describe(tag=False)
        self.synthetic_model = estimator.model.synthetic
        self.log_name = log.path.name if log is not None else ""

    @property
    def settings(self) -> kp.Settings | None:
        return self.assembler.settings

    @property
    def bad_lines(self) -> int:
        return self.assembler.bad_lines

    def feed(self, line: sources.Line) -> list[Estimate]:
        index = self.log.write(line) if self.log is not None else self.lines
        self.lines += 1
        event = kp.parse_line(line.text)
        if isinstance(event, kp.Status):
            self.firmware_status = event.text
        elif isinstance(event, kp.Ready):
            self.firmware_status = ""
        return [self._estimate(knock, line.t) for knock in self.assembler.feed(event, index, line.t)]

    def _estimate(self, knock: kp.RawKnock, t_last: float) -> Estimate:
        estimate = self.estimator.estimate(knock, t_last)
        estimate.true_cm, self.expected_cm = self.expected_cm, None
        self.estimates.append(estimate)
        self.trail.append(estimate)
        self.last = estimate
        return estimate

    def clear_trail(self) -> None:
        self.trail.clear()
        if self.last is not None:
            self.trail.append(self.last)

    def counts(self) -> dict:
        ok = sum(1 for e in self.estimates if e.ok)
        return {"knocks": len(self.estimates), "estimated": ok, "no_estimate": len(self.estimates) - ok, "bad_lines": self.bad_lines}

    def close(self, now: float) -> list[Estimate]:
        """End of the stream: a knock that is still open is closed as
        damaged; the log is closed."""
        out = [self._estimate(knock, now) for knock in self.assembler.finish()]
        if self.log is not None:
            self.log.close()
        return out

    def summary(self) -> dict:
        """Counts and timing over the session (seconds)."""
        out = self.counts()
        out["reasons"] = dict(Counter(e.reason for e in self.estimates if not e.ok))
        whole = [e for e in self.estimates if e.ok]
        out["receive_s"] = _spread([e.receive_s for e in whole])
        out["compute_s"] = _spread([e.compute_s for e in whole])
        out["total_s"] = _spread([e.total_s for e in whole if e.total_s is not None])
        return out


def _spread(values: list[float]) -> dict | None:
    if not values:
        return None
    ordered = sorted(values)
    return {"n": len(ordered), "median": statistics.median(ordered), "max": ordered[-1]}


def summary_text(summary: dict) -> str:
    lines = [f"{summary['knocks']} knocks: {summary['estimated']} with an estimate, {summary['no_estimate']} without; {summary['bad_lines']} bad line(s)"]
    for reason, count in sorted(summary["reasons"].items(), key=lambda kv: -kv[1]):
        lines.append(f"  no estimate x{count}: {reason}")
    names = (("total_s", "first line of a knock to its estimate shown"), ("receive_s", "  of that, first line to last line"), ("compute_s", "  of that, last line to the estimate ready"))
    for key, label in names:
        s = summary[key]
        if s is not None:
            lines.append(f"{label}: median {s['median'] * 1000:.1f} ms, largest {s['max'] * 1000:.1f} ms ({s['n']} knocks)")
    return "\n".join(lines)


class LiveDriver:
    """Hands the received lines to the state and runs the simulation. Shared
    by the window and the terminal. Has the attributes `knock_collect.App`
    expects of its driver (queue, clock, sim, source, last_line_t)."""

    def __init__(
        self,
        state: LiveState,
        clock: Callable[[], float] = time.perf_counter,
        sim: kc_sim.CollectSim | None = None,
        sim_auto: float | None = None,
        seed: int = 1,
        source: str = "",
    ) -> None:
        self.state = state
        self.clock = clock
        self.sim = sim
        self.sim_auto = sim_auto
        self.queue: "queue.Queue[sources.Line | sources.Status | Command]" = queue.Queue()
        self.source = source
        self.source_ok = True
        self.last_line_t: float | None = None
        self.fresh: list[Estimate] = []  # estimates not yet shown
        self._rng = random.Random(seed)
        self._next_auto: float | None = None

    def take(self, item: "sources.Line | sources.Status") -> None:
        if isinstance(item, sources.Status):
            self.source, self.source_ok = item.text, item.ok
        else:
            self.last_line_t = item.t
            self.fresh += self.state.feed(item)

    def tick(self, now: float) -> None:
        """Once per frame or per item: the simulation's lines and its
        automatic knocks."""
        if self.sim is None:
            return
        for text in self.sim.tick(now):
            self.take(sources.Line(now, sources.SIM, text))
        if self.sim_auto is not None and self.sim.armed(now):
            if self._next_auto is None:
                self._next_auto = now + self.sim_auto
            elif now >= self._next_auto:
                self.sim_knock(now)
                self._next_auto = None

    def random_place(self) -> tuple[float, float]:
        hx, hy = geometry.HALF_CM
        return (self._rng.uniform(-hx + 1.5, hx - 1.5), self._rng.uniform(-hy + 1.5, hy - 1.5))

    def sim_knock(self, now: float, pos_cm: tuple[float, float] | None = None, damage: str | None = None) -> bool:
        if self.sim is None:
            return False
        pos_cm = pos_cm or self.random_place()
        if not self.sim.knock(pos_cm, now, damage=damage):
            return False
        self.state.expected_cm = (float(pos_cm[0]), float(pos_cm[1]))
        return True

    def shown(self, now: float) -> list[Estimate]:
        """Mark the estimates that have just been put out; returns them."""
        out, self.fresh = self.fresh, []
        for estimate in out:
            estimate.t_shown = now
        return out


# --------------------------------------------------------------------------
# The terminal
# --------------------------------------------------------------------------


def run_text(
    driver: LiveDriver,
    items: Iterable["sources.Line | sources.Status | Command | None"],
    out: TextIO,
    until: Callable[[], bool] | None = None,
    stop_at_end_of_input: bool = False,
) -> None:
    """One line per knock. Returns on `q`, when `until()` says so or when
    `items` ends."""
    state = driver.state
    if state.log_name:
        print(f"log: {state.log.path}", file=out)
    if driver.sim is not None:
        print(f"simulation, type and press Enter: {TEXT_SIM_COMMANDS}", file=out)
    told_settings = None
    for item in items:
        now = driver.clock()
        if isinstance(item, sources.Line):
            driver.take(item)
        elif isinstance(item, sources.Status):
            driver.take(item)
            print(f"({item.text})", file=out, flush=True)
        elif item is END_OF_INPUT:
            if stop_at_end_of_input:
                return
        elif item is not None:
            words = item.text.split()
            word = words[0].lower() if words else ""
            if word == "q":
                return
            if driver.sim is not None and word in ("k", "d"):
                pos = None
                if len(words) == 3:
                    try:
                        pos = (float(words[1]), float(words[2]))
                    except ValueError:
                        pos = None
                if not driver.sim_knock(now, pos, damage=kc_sim.MERGE if word == "d" else None):
                    print("(the simulated firmware is not armed yet)", file=out, flush=True)
            elif word:
                print(f"{item.text.strip()!r}: not a command", file=out, flush=True)
        driver.tick(now)
        if state.settings is not None and state.settings != told_settings:
            told_settings = state.settings
            print(f"firmware: {told_settings.summary()}", file=out, flush=True)
        if driver.fresh:
            # The time of the line on the terminal is taken before it is
            # written: writing it is not counted.
            for estimate in driver.shown(driver.clock()):
                print(estimate.line(), file=out, flush=True)
        if until is not None and until():
            return


def _stdin_reader(q: "queue.Queue", stdin: TextIO) -> None:
    for line in stdin:
        q.put(Command(line))
    q.put(END_OF_INPUT)


# --------------------------------------------------------------------------
# The window
# --------------------------------------------------------------------------


class LiveApp(knock_collect.App):
    """The window and its frame loop: the full-screen switch, the waiting
    for lines, the screenshot and the closing are those of the collection
    window; the frame and the keys are its own. `step()` is one frame; tests
    call it with their own clock and posted events."""

    def __init__(self, driver: LiveDriver, size=knock_collect.DEFAULT_SIZE, fullscreen: bool = False, dark: bool = False, fps: float = 30.0) -> None:
        super().__init__(driver, size, fullscreen, dark, fps, sound=False)
        import live_view

        self.live_view = live_view
        self.pg.display.set_caption("Knock localization: position")

    def handle_event(self, event) -> None:
        pg, now = self.pg, self.clock()
        if event.type == pg.QUIT:
            self.running = False
        elif event.type == pg.MOUSEBUTTONDOWN and self.driver.sim is not None and getattr(event, "button", 1) == 1:
            pos = self.view.to_cm(self.layout.plate, event.pos)
            if pos is not None:
                self.driver.sim_knock(now, pos)
        elif event.type == pg.KEYDOWN:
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
            elif event.key == pg.K_c:
                self.driver.state.clear_trail()
            elif self.driver.sim is not None and event.key in (pg.K_SPACE, pg.K_RETURN, pg.K_KP_ENTER):
                self.driver.sim_knock(now)
            elif self.driver.sim is not None and event.key == pg.K_d:
                self.driver.sim_knock(now, damage=kc_sim.MERGE)

    def keys_text(self) -> tuple[str, ...]:
        return WINDOW_KEYS + ((SIM_KEYS,) if self.driver.sim is not None else ())

    def step(self) -> bool:
        pg = self.pg
        for event in pg.event.get():
            self.handle_event(event)
        self.drain()
        now = self.clock()
        self.driver.tick(now)
        self.screen = pg.display.get_surface() or self.screen
        age = None if self.driver.last_line_t is None else max(0.0, now - self.driver.last_line_t)
        self.layout = self.live_view.draw(
            self.screen, self.driver.state, now, self.theme, self.fonts,
            self.driver.source, self.driver.source_ok, age, self.keys_text(),
        )  # fmt: skip
        pg.display.flip()
        # The estimate is on the screen now: that ends its time. The frame
        # after this one shows the number.
        self.driver.shown(self.clock())
        self.frames += 1
        return self.running


# --------------------------------------------------------------------------
# The command
# --------------------------------------------------------------------------


def add_source_options(p, sim_help: str) -> None:
    g = p.add_argument_group("source")
    g.add_argument("--port", help="serial port of the ST-LINK virtual COM port, e.g. /dev/ttyACM0 or COM5")
    g.add_argument("--baud", type=int, default=921_600)
    g.add_argument("--replay", type=Path, metavar="FILE", help="take the lines from a raw.log (of the recorder, of `locate live`, or of `locate to-log`)")
    g.add_argument("--sim", action="store_true", help=sim_help)
    g.add_argument("--sim-seed", type=int, default=1)
    g.add_argument("--sim-damage", type=float, default=0.0, metavar="P", help="with --sim: share of the knocks that the link damages (default 0)")


def add_options(p) -> None:
    p.add_argument("--model", type=Path, required=True, help="model file of `locate train`")
    add_source_options(p, "a made-up knock_collect stream (the simulator of host/collect); knocks from the mouse, the keyboard or --sim-auto")
    g = p.add_argument_group("source, more")
    g.add_argument("--speed", type=float, default=1.0, help="replay speed factor (default 1; the times shown shrink with it)")
    g.add_argument("--max-gap", type=float, metavar="S", help="shorten pauses in the replayed log to S seconds")
    g.add_argument("--sim-auto", type=float, metavar="S", help="with --sim: a knock at a random place S seconds after the simulated firmware is armed")
    g = p.add_argument_group("display")
    g.add_argument("--no-window", action="store_true", help="text only: one line per knock on the terminal")
    g.add_argument("--trail", type=int, default=DEFAULT_TRAIL, metavar="N", help=f"earlier estimates kept on the plate (default {DEFAULT_TRAIL})")
    g.add_argument("--size", type=knock_collect._parse_size, default=knock_collect.DEFAULT_SIZE, metavar="WxH")
    g.add_argument("--fullscreen", action="store_true")
    g.add_argument("--dark", action="store_true")
    g.add_argument("--out", type=Path, default=LIVE_DIR, help="where the log goes (default: data/locate/live at the top of the repository)")
    g.add_argument("--exit-at-end", action="store_true", help="close when the replay has finished")
    g.add_argument("--duration", type=float, metavar="S", help="stop after S seconds (for scripted runs)")
    g.add_argument("--screenshot", type=Path, metavar="PNG", help="save the last frame of the window on exit")


def check_source(args) -> None:
    if not (args.port or args.replay or args.sim):
        raise ValueError("give --port PORT, --replay FILE or --sim")
    if args.port and args.replay:
        raise ValueError("--port and --replay cannot be combined")
    if args.sim_damage and not args.sim:
        raise ValueError("--sim-damage needs --sim")


def source_name(args) -> str:
    """What the lines come from, without any directory."""
    names = [Path(args.port).name if args.port else None, f"replay of {args.replay.name}" if args.replay else None, "simulation" if args.sim else None]
    return " + ".join(n for n in names if n)


def load_model(path: Path, out: TextIO) -> tr.Trained:
    model = tr.load(path)
    load = model.info["load"]
    print(f"model {path.name}: {model.describe()}", file=out)
    print(f"  fitted again in {load['fit_seconds']:.2f} s; answers as stored (largest difference {load['largest_difference_cm']:.4f} cm)", file=out, flush=True)
    return model


def sim_settings(model: tr.Trained) -> kp.Settings:
    """The simulated firmware uses the windows the model was trained with."""
    w = model.windows
    return kp.Settings(
        "sim", imu_pre=int(w["imu_pre"]), imu_post=int(w["imu_post"]), piezo_pre=int(w["piezo_pre"]), piezo_post=int(w["piezo_post"]),
        imu_hz=float(w["imu_hz"]), piezo_hz=float(w["piezo_hz"]), thr_counts=40, thr_mg=40.0,
    )  # fmt: skip


def run(args, out: TextIO, stdin: TextIO) -> int:
    check_source(args)
    if args.sim_auto is not None and not args.sim:
        raise ValueError("--sim-auto needs --sim")
    schedule = []
    if args.replay:
        entries = sources.load_log(args.replay)
        if not entries:
            raise ValueError(f"{args.replay}: no lines to replay")
        schedule = sources.replay_schedule(entries, args.speed, lead_s=0.2, max_gap_s=args.max_gap)
    model = load_model(args.model, out)
    clock = time.perf_counter
    start = clock()
    source = source_name(args)
    log = ks.RawLog(sources.log_path(args.out), start, program=f"{PROGRAM}, model {args.model.name}, source {source}")
    state = LiveState(Estimator(model, clock), log, args.trail)
    sim = kc_sim.CollectSim(sim_settings(model), args.sim_seed, damage=args.sim_damage) if args.sim else None
    driver = LiveDriver(state, clock, sim, args.sim_auto, seed=args.sim_seed, source=source)

    threads: list = []
    replay_thread = None
    if args.port:
        threads.append(sources.PortReader(lambda: sources.open_serial(args.port, args.baud), driver.queue, label=Path(args.port).name))
    if args.replay:
        replay_thread = sources.ReplayThread(sources.Replay(schedule), driver.queue, label=source)
        threads.append(replay_thread)
    for thread in threads:
        thread.start()

    def until() -> bool:
        if args.duration is not None and clock() - start >= args.duration:
            return True
        return bool(args.exit_at_end and replay_thread is not None and replay_thread.finished.is_set() and driver.queue.empty())

    app = None
    try:
        if args.no_window:
            threading.Thread(target=_stdin_reader, args=(driver.queue, stdin), name="stdin", daemon=True).start()
            run_text(driver, queue_items(driver.queue, timeout=0.02), out, until)
        else:
            print(f"log: {log.path}", file=out, flush=True)
            app = LiveApp(driver, args.size, args.fullscreen, args.dark)
            app.run(until)
    except KeyboardInterrupt:
        print("\nstopped", file=out)
    finally:
        for thread in threads:
            thread.stop()
        for estimate in state.close(clock()):
            print(estimate.line(), file=out)
        if app is not None:
            if args.screenshot:
                print(f"screenshot: {app.screenshot(args.screenshot)}", file=out)
            app.close()
    print(summary_text(state.summary()), file=out)
    print(f"log: {log.path}", file=out)
    return 0
