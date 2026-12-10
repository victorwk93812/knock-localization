"""Where the lines come from, and where they are logged.

Three sources put `Line` items (arrival time, source, text) on one queue:

- `PortReader`: a thread that reads the serial port with a short timeout,
  splits the bytes into lines and stamps each one on arrival. It reopens the
  port if it is lost. It is given a function that opens the port, so tests
  hand it a fake stream; only `open_serial` touches pyserial.
- `ReplayThread`: plays a logged session back with its original timing.
- `Simulator`: makes the `HIT` + `FEAT` pair of a knock from a key press.

`LineLog` writes what was received to a file that `load_log` reads back:

    ## host log of knock_live.py, started 2026-12-09 14:03:22
    0.000000<TAB>port<TAB># knock_live 0.1.0 thr_mg=40 ratio=1.3 gains=...
    3.412345<TAB>port<TAB>HIT:3
    3.415012<TAB>port<TAB>FEAT:1,12.0,...

The first column is seconds since the log was opened (host clock). Lines that
start with `##` are remarks about the file. A file of bare protocol lines (no
time column, for example typed by hand) is also accepted: each `HIT` then
comes one second after the previous one.
"""

from __future__ import annotations

import math
import queue
import random
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Sequence

import protocol

PORT = "port"
REPLAY = "replay"
SIM = "sim"

#: Where logs and results go unless an option says otherwise: data/live at
#: the top of the repository (this file is host/live/sources.py), whatever
#: the current directory is. `data/` is git-ignored; the bench recordings are
#: in data/bench beside it.
DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "live"

#: A line longer than this without a newline is noise (wrong baud rate, ...).
MAX_LINE_BYTES = 2048


@dataclass(frozen=True)
class Line:
    """One received line. `t` is the arrival time on the host's clock."""

    t: float
    source: str
    text: str


@dataclass(frozen=True)
class Status:
    """A source reports its state (port opened, lost, replay finished)."""

    source: str
    text: str
    ok: bool = True


# --------------------------------------------------------------------------
# Serial port
# --------------------------------------------------------------------------


class LineAssembler:
    """Bytes in, whole lines out. A read with a timeout can end in the middle
    of a line; the rest is kept until its newline arrives."""

    def __init__(self) -> None:
        self._buffer = b""

    def feed(self, data: bytes) -> list[str]:
        self._buffer += data
        *whole, self._buffer = self._buffer.split(b"\n")
        if len(self._buffer) > MAX_LINE_BYTES:
            whole.append(self._buffer)
            self._buffer = b""
        return [raw.decode("utf-8", errors="replace").rstrip("\r") for raw in whole]


def open_serial(port: str, baud: int = protocol.DEFAULT_BAUD, timeout: float = 0.02):
    """Open the serial port (the only place that uses pyserial)."""
    import serial  # imported here so replay and simulation work without it

    return serial.Serial(port, baud, timeout=timeout)


class PortReader(threading.Thread):
    """Reads lines from a stream in a thread and stamps them on arrival.

    `opener()` returns an object with `read(n)` (returns b"" on a timeout),
    `close()` and, optionally, `in_waiting`. If opening or reading fails
    (OSError; pyserial's SerialException is one), the reader reports it and
    tries again every `retry_s` seconds.
    """

    def __init__(
        self,
        opener: Callable[[], object],
        out: "queue.Queue[Line | Status]",
        clock: Callable[[], float] = time.perf_counter,
        retry_s: float = 1.0,
        label: str = PORT,
    ) -> None:
        super().__init__(name="port-reader", daemon=True)
        self._opener = opener
        self._out = out
        self._clock = clock
        self._retry_s = retry_s
        self._label = label
        self._stop_event = threading.Event()

    def stop(self) -> None:
        self._stop_event.set()
        if self.is_alive():
            self.join(timeout=2.0)

    def run(self) -> None:
        first = True
        while not self._stop_event.is_set():
            try:
                stream = self._opener()
            except OSError as err:
                if first:
                    self._out.put(Status(PORT, f"{self._label}: cannot open ({err}); retrying", ok=False))
                first = False
                self._stop_event.wait(self._retry_s)
                continue
            except Exception as err:  # wrong setting, pyserial missing: no point in retrying
                self._out.put(Status(PORT, f"{self._label}: cannot open ({err})", ok=False))
                return
            first = True
            self._out.put(Status(PORT, self._label, ok=True))
            try:
                self._read(stream)
            except OSError as err:
                self._out.put(Status(PORT, f"{self._label}: lost ({err}); retrying", ok=False))
                self._stop_event.wait(self._retry_s)
            finally:
                try:
                    stream.close()
                except OSError:
                    pass

    def _read(self, stream) -> None:
        assembler = LineAssembler()
        while not self._stop_event.is_set():
            # Block (up to the port's timeout) for one byte, then take
            # whatever else has arrived with it.
            data = stream.read(max(1, int(getattr(stream, "in_waiting", 0) or 0)))
            if not data:
                continue
            t = self._clock()
            for text in assembler.feed(data):
                self._out.put(Line(t, PORT, text))


# --------------------------------------------------------------------------
# Log file
# --------------------------------------------------------------------------

_TIMED_RE = re.compile(r"(\d+(?:\.\d*)?)\t([A-Za-z_]\w*)\t(.*)")
REMARK = "##"
#: Spacing given to the lines of a file without a time column.
UNTIMED_HIT_GAP_S = 1.0
UNTIMED_LINE_GAP_S = 0.002


@dataclass(frozen=True)
class LogEntry:
    t: float  # seconds since the start of the log
    source: str
    text: str


def format_entry(t: float, source: str, text: str) -> str:
    return f"{t:.6f}\t{source}\t{text}"


def parse_log(lines: Iterable[str]) -> list[LogEntry]:
    """Read a host log, or a file of bare protocol lines (see the module
    text). Never raises on content: a line that is not `time<TAB>source<TAB>
    text` is taken as a bare line."""
    entries: list[LogEntry] = []
    t = 0.0
    for raw in lines:
        raw = raw.rstrip("\r\n")
        if not raw.strip() or raw.startswith(REMARK):
            continue
        m = _TIMED_RE.fullmatch(raw)
        if m:
            t = max(t, float(m.group(1)))  # a log never goes back in time
            entries.append(LogEntry(t, m.group(2), m.group(3)))
            continue
        if entries:
            t += UNTIMED_HIT_GAP_S if raw.lstrip().startswith("HIT") else UNTIMED_LINE_GAP_S
        entries.append(LogEntry(t, "file", raw))
    return entries


def load_log(path: Path | str) -> list[LogEntry]:
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        return parse_log(fh)


def log_path(directory: Path | str, stamp: str | None = None, suffix: str = "") -> Path:
    """`<directory>/<date_time><suffix>.log`, not overwriting a file."""
    directory = Path(directory)
    stamp = stamp or time.strftime("%Y-%m-%d_%H%M%S")
    path = directory / f"{stamp}{suffix}.log"
    n = 1
    while path.exists():
        n += 1
        path = directory / f"{stamp}{suffix}-{n}.log"
    return path


class LineLog:
    """Writes every received line with its host time. Line-buffered, so a
    crash or Ctrl-C loses nothing."""

    def __init__(self, path: Path | str, t0: float, started: str | None = None) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._t0 = t0
        self._file = open(self.path, "w", encoding="utf-8", newline="\n", buffering=1)
        started = started or time.strftime("%Y-%m-%d %H:%M:%S")
        self._file.write(f"{REMARK} host log of knock_live.py, started {started}\n")
        self._file.write(f"{REMARK} columns: seconds since the start, source, line (tab-separated)\n")
        self.lines = 0

    def write(self, line: Line) -> None:
        if self._file.closed:
            return
        text = line.text.replace("\n", " ").replace("\r", " ")
        self._file.write(format_entry(max(0.0, line.t - self._t0), line.source, text) + "\n")
        self.lines += 1

    def close(self) -> None:
        self._file.close()


# --------------------------------------------------------------------------
# Replay
# --------------------------------------------------------------------------


def replay_schedule(
    entries: Sequence[LogEntry],
    speed: float = 1.0,
    lead_s: float = 0.0,
    max_gap_s: float | None = None,
) -> list[tuple[float, str]]:
    """When to deliver each line, in seconds after the start of the replay.

    The first line comes at `lead_s`; after that the recorded spacing is
    divided by `speed`. `max_gap_s` shortens longer pauses in the recording
    (measured in recorded time, before the speed is applied)."""
    if not speed > 0:
        raise ValueError("speed must be positive")
    out: list[tuple[float, str]] = []
    due = lead_s
    previous: float | None = None
    for entry in entries:
        if previous is not None:
            gap = max(0.0, entry.t - previous)
            if max_gap_s is not None:
                gap = min(gap, max_gap_s)
            due += gap / speed
        previous = entry.t
        out.append((due, entry.text))
    return out


class Replay:
    """The lines of a schedule that are due. No clock of its own: `start(now)`
    once, then `take(now)` as time passes."""

    def __init__(self, schedule: Sequence[tuple[float, str]]) -> None:
        self._schedule = list(schedule)
        self._next = 0
        self._t0: float | None = None

    def start(self, now: float) -> None:
        self._t0 = now

    @property
    def done(self) -> bool:
        return self._next >= len(self._schedule)

    def next_due(self) -> float | None:
        """Time (same clock as `start`) of the next line; None at the end."""
        if self.done or self._t0 is None:
            return None
        return self._t0 + self._schedule[self._next][0]

    def take(self, now: float) -> list[Line]:
        """The lines due at `now`, each stamped with its own due time."""
        if self._t0 is None:
            raise RuntimeError("start() first")
        lines = []
        while not self.done and self._t0 + self._schedule[self._next][0] <= now:
            offset, text = self._schedule[self._next]
            lines.append(Line(self._t0 + offset, REPLAY, text))
            self._next += 1
        return lines


class ReplayThread(threading.Thread):
    """Feeds a `Replay` into the queue in real time. The lines are stamped
    with the time they are handed over, like lines from the port."""

    def __init__(
        self,
        replay: Replay,
        out: "queue.Queue[Line | Status]",
        clock: Callable[[], float] = time.perf_counter,
        label: str = REPLAY,
    ) -> None:
        super().__init__(name="replay", daemon=True)
        self._replay = replay
        self._out = out
        self._clock = clock
        self._label = label
        self._stop_event = threading.Event()
        self.finished = threading.Event()

    def stop(self) -> None:
        self._stop_event.set()
        if self.is_alive():
            self.join(timeout=2.0)

    def run(self) -> None:
        self._replay.start(self._clock())
        self._out.put(Status(REPLAY, self._label))
        while not self._stop_event.is_set():
            due = self._replay.next_due()
            if due is None:
                break
            wait = due - self._clock()
            if wait > 0:
                self._stop_event.wait(min(wait, 0.05))
                continue
            now = self._clock()
            for line in self._replay.take(now):
                self._out.put(Line(now, REPLAY, line.text))
        if self._replay.done:
            self._out.put(Status(REPLAY, f"{self._label} (finished)"))
        self.finished.set()


# --------------------------------------------------------------------------
# Simulation
# --------------------------------------------------------------------------

#: Peak of the sensor right under a simulated knock, in mg.
SIM_PEAK_MG = 900.0


def sim_amplitudes(pos_cm: tuple[float, float], rng: random.Random | None = None) -> list[float]:
    """Made-up amplitudes for a knock at `pos_cm`: the peak falls off with the
    distance to each sensor (same shape as the synthetic bench data), with a
    few percent of scatter."""
    out = []
    for zone in range(protocol.SENSORS):
        x, y = protocol.zone_centre_cm(zone)
        d = math.hypot(x - pos_cm[0], y - pos_cm[1])
        scatter = 1.0 + 0.04 * (rng.uniform(-1.0, 1.0) if rng else 0.0)
        out.append(SIM_PEAK_MG * scatter / (1.0 + (d / 6.0) ** 2))
    return out


class Simulator:
    """Produces the lines of a knock, as the firmware would send them."""

    def __init__(
        self,
        out: "queue.Queue[Line | Status]",
        clock: Callable[[], float] = time.perf_counter,
        seed: int = 1,
    ) -> None:
        self._out = out
        self._clock = clock
        self._rng = random.Random(seed)
        self.count = 0

    def lines(self, zone: int | None) -> list[str]:
        """`HIT` and `FEAT` text for a knock in `zone`; None gives `HIT:?`
        with a knock half-way between two neighbouring sensors."""
        self.count += 1
        if zone is None:
            a = self._rng.randrange(protocol.SENSORS - 1)
            ax, ay = protocol.zone_centre_cm(a)
            bx, by = protocol.zone_centre_cm(a - 1 if a % 2 else 8)  # a neighbour: corners are odd
            pos = ((ax + bx) / 2.0, (ay + by) / 2.0)
        else:
            pos = protocol.zone_centre_cm(zone)
        feat = protocol.format_feat(self.count, sim_amplitudes(pos, self._rng))
        return [protocol.format_hit(zone), feat]

    def knock(self, zone: int | None) -> None:
        now = self._clock()
        for text in self.lines(zone):
            self._out.put(Line(now, SIM, text))
