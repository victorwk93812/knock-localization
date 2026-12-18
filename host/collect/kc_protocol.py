"""The collection-mode line protocol: text lines -> typed events -> knocks.
No I/O, and nothing here raises on any input.

The firmware (`knock_collect`) sends, at 921 600 baud, one item per line:

    # knock_collect <version> thr_counts=<u> thr_mg=<f> imu_pre=<u> imu_post=<u> imu_hz=400 piezo_pre=<u> piezo_post=<u> piezo_hz=100000
    # status <free text>
    # ready
    K:<n>,<src>,<t_ms>
    I:<sensor>,<sample>,<t_us>,<x_mg>,<y_mg>,<z_mg>
    P:<sample>,<a0>,<a1>,<a2>,<a3>
    E:<n>,<imu_rows>,<piezo_rows>,<flags>

- The settings line comes at start-up and every 5 s while the firmware is
  idle; `# ready` when it is armed again after a knock.
- `K:` opens knock n (from 1); src is the channel that triggered, `P0`..`P3`
  or `I0`..`I8`; t_ms is the MCU's time.
- `I:` rows: sensor 0..8, sample -imu_pre .. imu_post-1, t_us relative to the
  trigger, x/y/z in mg (integers, gravity included). A sensor without a
  complete window has no rows.
- `P:` rows: sample -piezo_pre .. piezo_post-1, four ADC counts 0..4095.
- `E:` closes the knock: the row counts as sent, and the flags (`ok`, or
  words joined by `+`).

The link sometimes drops a line or puts the text of one line into the middle
of another. `parse_line` returns `Bad` for anything that is not exactly one
of the lines above, and `KnockAssembler` marks a knock as damaged when a
line inside it did not parse, when its rows do not match the counts of its
`E:` line, or when its `K:` or `E:` line never came.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import numpy as np

SENSORS = 9
PIEZOS = 4
ADC_MAX = 4095
FIRMWARE_NAME = "knock_collect"

#: Longest text of the `E:` flags that the dataset keeps (`<U64`).
FLAGS_MAX = 64

# --------------------------------------------------------------------------
# Events
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Settings:
    """`# knock_collect <version> key=value ...`. The window sizes are needed
    to build the arrays; a line without all four of them is `Bad`."""

    version: str
    imu_pre: int
    imu_post: int
    piezo_pre: int
    piezo_post: int
    imu_hz: float = 400.0
    piezo_hz: float = 100_000.0
    thr_counts: int | None = None
    thr_mg: float | None = None
    extra: tuple[tuple[str, str], ...] = ()

    @property
    def imu_samples(self) -> int:
        return self.imu_pre + self.imu_post

    @property
    def piezo_samples(self) -> int:
        return self.piezo_pre + self.piezo_post

    def sizes(self) -> tuple[int, int, int, int]:
        return (self.imu_pre, self.imu_post, self.piezo_pre, self.piezo_post)

    def summary(self) -> str:
        parts = [self.version]
        if self.thr_counts is not None:
            parts.append(f"thr {self.thr_counts} counts")
        if self.thr_mg is not None:
            parts.append(f"{self.thr_mg:g} mg")
        parts.append(f"imu {self.imu_pre}+{self.imu_post} @ {self.imu_hz:g} Hz")
        parts.append(f"piezo {self.piezo_pre}+{self.piezo_post} @ {self.piezo_hz / 1000:g} kHz")
        return "  ".join(parts)

    def as_dict(self) -> dict:
        return {
            "version": self.version,
            "thr_counts": self.thr_counts,
            "thr_mg": self.thr_mg,
            "imu_pre": self.imu_pre,
            "imu_post": self.imu_post,
            "imu_hz": self.imu_hz,
            "piezo_pre": self.piezo_pre,
            "piezo_post": self.piezo_post,
            "piezo_hz": self.piezo_hz,
            **dict(self.extra),
        }

    def line(self) -> str:
        """The line as the firmware sends it."""
        parts = [f"# {FIRMWARE_NAME} {self.version}"]
        if self.thr_counts is not None:
            parts.append(f"thr_counts={self.thr_counts}")
        if self.thr_mg is not None:
            parts.append(f"thr_mg={self.thr_mg:g}")
        parts += [
            f"imu_pre={self.imu_pre}", f"imu_post={self.imu_post}", f"imu_hz={self.imu_hz:g}",
            f"piezo_pre={self.piezo_pre}", f"piezo_post={self.piezo_post}", f"piezo_hz={self.piezo_hz:.0f}",
        ]  # fmt: skip
        parts += [f"{k}={v}" for k, v in self.extra]
        return " ".join(parts)


DEFAULT_SETTINGS = Settings("sim", imu_pre=4, imu_post=16, piezo_pre=100, piezo_post=1000, thr_counts=40, thr_mg=40.0)


@dataclass(frozen=True)
class Status:
    """`# status <free text>`."""

    text: str


@dataclass(frozen=True)
class Ready:
    """`# ready`: the firmware is armed again."""


@dataclass(frozen=True)
class Comment:
    """Any other `#` line: logged, otherwise ignored."""

    text: str


@dataclass(frozen=True)
class KnockStart:
    n: int
    src: str
    t_ms: int


@dataclass(frozen=True)
class ImuRow:
    sensor: int
    sample: int
    t_us: int
    x: int
    y: int
    z: int


@dataclass(frozen=True)
class PiezoRow:
    sample: int
    counts: tuple[int, int, int, int]


@dataclass(frozen=True)
class KnockEnd:
    n: int
    imu_rows: int
    piezo_rows: int
    flags: str


@dataclass(frozen=True)
class Bad:
    """A damaged or unknown line."""

    text: str
    reason: str


Event = Settings | Status | Ready | Comment | KnockStart | ImuRow | PiezoRow | KnockEnd | Bad

# --------------------------------------------------------------------------
# Lines
# --------------------------------------------------------------------------

_U = r"[0-9]{1,10}"
_S = r"-?[0-9]{1,10}"
_K_RE = re.compile(rf"K:({_U}),([PI][0-9]),({_U})")
_I_RE = re.compile(rf"I:([0-9]),({_S}),({_S}),({_S}),({_S}),({_S})")
_P_RE = re.compile(rf"P:({_S}),({_U}),({_U}),({_U}),({_U})")
_E_RE = re.compile(rf"E:({_U}),({_U}),({_U}),([A-Za-z0-9_]+(?:\+[A-Za-z0-9_]+)*)")
_PAIR_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(\S*)")
_SIZE_KEYS = ("imu_pre", "imu_post", "piezo_pre", "piezo_post")
#: Largest window this program accepts from a settings line (samples); a
#: damaged line must not make it reserve gigabytes.
MAX_WINDOW = 100_000
#: The dataset keeps the knock number as int32.
KNOCK_N_MAX = 2**31 - 1


def valid_src(src: str) -> bool:
    if len(src) != 2 or not src[1].isascii() or not src[1].isdigit():
        return False
    return (src[0] == "P" and int(src[1]) < PIEZOS) or (src[0] == "I" and int(src[1]) < SENSORS)


def _settings(body: str, text: str) -> Settings | Bad:
    words = body.split()
    if len(words) < 2:
        return Bad(text, "settings line without a version")
    values: dict[str, str] = {}
    for word in words[2:]:
        m = _PAIR_RE.fullmatch(word)
        if m is None:
            return Bad(text, f"settings: {word!r} is not key=value")
        if m.group(1) in values:
            return Bad(text, f"settings: {m.group(1)} twice")
        values[m.group(1)] = m.group(2)
    try:
        sizes = {key: int(values.pop(key)) for key in _SIZE_KEYS}
        imu_hz = float(values.pop("imu_hz", "400"))
        piezo_hz = float(values.pop("piezo_hz", "100000"))
        thr_counts = int(values.pop("thr_counts")) if "thr_counts" in values else None
        thr_mg = float(values.pop("thr_mg")) if "thr_mg" in values else None
    except KeyError as err:
        return Bad(text, f"settings: {err.args[0]} missing")
    except (ValueError, OverflowError):
        return Bad(text, "settings: a value is not a number")
    if any(v < 0 or v > MAX_WINDOW for v in sizes.values()):
        return Bad(text, "settings: window size out of range")
    if sizes["imu_pre"] + sizes["imu_post"] == 0 or sizes["piezo_pre"] + sizes["piezo_post"] == 0:
        return Bad(text, "settings: empty window")
    if not (math.isfinite(imu_hz) and imu_hz > 0 and math.isfinite(piezo_hz) and piezo_hz > 0):
        return Bad(text, "settings: sample rate out of range")
    if thr_mg is not None and not math.isfinite(thr_mg):
        return Bad(text, "settings: thr_mg is not finite")
    return Settings(words[1], imu_hz=imu_hz, piezo_hz=piezo_hz, thr_counts=thr_counts, thr_mg=thr_mg,
                    extra=tuple(sorted(values.items())), **sizes)  # fmt: skip


def _parse(text: str) -> Event:
    line = text.strip()
    if not line:
        return Bad(text, "empty line")
    if line[0] == "#":
        body = line[1:].strip()
        words = body.split(None, 1)
        if not words:
            return Comment("")
        if words[0] == FIRMWARE_NAME:
            return _settings(body, text)
        if words[0] == "ready" and len(words) == 1:
            return Ready()
        if words[0] == "status":
            return Status(words[1] if len(words) > 1 else "")
        return Comment(body)
    m = _P_RE.fullmatch(line)
    if m:
        counts = tuple(int(v) for v in m.groups()[1:])
        if max(counts) > ADC_MAX:
            return Bad(text, "ADC count above 4095")
        return PiezoRow(int(m.group(1)), counts)  # type: ignore[arg-type]
    m = _I_RE.fullmatch(line)
    if m:
        sensor, sample, t_us, x, y, z = (int(v) for v in m.groups())
        if sensor >= SENSORS:
            return Bad(text, "sensor above 8")
        return ImuRow(sensor, sample, t_us, x, y, z)
    m = _K_RE.fullmatch(line)
    if m:
        if not valid_src(m.group(2)):
            return Bad(text, f"unknown source {m.group(2)}")
        if int(m.group(1)) > KNOCK_N_MAX:
            return Bad(text, "knock number out of range")
        return KnockStart(int(m.group(1)), m.group(2), int(m.group(3)))
    m = _E_RE.fullmatch(line)
    if m:
        if int(m.group(1)) > KNOCK_N_MAX:
            return Bad(text, "knock number out of range")
        return KnockEnd(int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4))
    return Bad(text, "not a knock_collect line")


def parse_line(text: str) -> Event:
    """One line (without its newline) -> one event. Never raises."""
    try:
        return _parse(text)
    except Exception as err:  # a guard: the session must survive any input
        return Bad(str(text), f"parser error: {type(err).__name__}")


# --------------------------------------------------------------------------
# Knocks
# --------------------------------------------------------------------------


@dataclass
class RawKnock:
    """The lines of one knock, as far as they arrived."""

    log_line: int  # index of its first line among the logged lines
    t_host: float  # arrival time of that line
    settings: Settings | None
    n: int | None = None  # None: the `K:` line never came
    src: str | None = None
    t_ms: int | None = None
    imu: dict[tuple[int, int], tuple[int, int, int, int]] = field(default_factory=dict)
    piezo: dict[int, tuple[int, int, int, int]] = field(default_factory=dict)
    imu_rows: int = 0  # rows received, repeated ones included
    piezo_rows: int = 0
    end: KnockEnd | None = None
    problems: list[str] = field(default_factory=list)
    t_end: float | None = None  # arrival time of the line that finished it

    def problem(self, text: str) -> None:
        if text not in self.problems:
            self.problems.append(text)

    @property
    def damaged(self) -> bool:
        return bool(self.problems)

    @property
    def flags(self) -> str:
        return self.end.flags[:FLAGS_MAX] if self.end is not None else ""

    @property
    def fillable(self) -> bool:
        """Can the dataset's arrays be filled? Needs the `K:` line, the
        settings and every piezo sample (int16 has no value for "missing";
        accelerometer samples that did not arrive become NaN)."""
        s = self.settings
        return self.n is not None and s is not None and len(self.piezo) == s.piezo_samples

    def missing_sensors(self) -> list[int]:
        """Sensors without a complete window."""
        if self.settings is None:
            return list(range(SENSORS))
        want = self.settings.imu_samples
        have = [0] * SENSORS
        for sensor, _ in self.imu:
            have[sensor] += 1
        return [i for i in range(SENSORS) if have[i] != want]

    def imu_arrays(self) -> tuple[np.ndarray, np.ndarray] | None:
        """(imu_mg (9, S, 3) float32, imu_t_us (9, S) float32) with NaN for
        the samples that did not arrive, or None without a settings line.
        Unlike `arrays` this does not need the piezo window (a knock that an
        accelerometer triggered has none)."""
        s = self.settings
        if s is None:
            return None
        imu_mg = np.full((SENSORS, s.imu_samples, 3), np.nan, dtype=np.float32)
        imu_t = np.full((SENSORS, s.imu_samples), np.nan, dtype=np.float32)
        for (sensor, sample), (t_us, x, y, z) in self.imu.items():
            imu_mg[sensor, sample + s.imu_pre] = (x, y, z)
            imu_t[sensor, sample + s.imu_pre] = t_us
        return imu_mg, imu_t

    def arrays(self) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
        """(imu_mg (9, S, 3) float32, imu_t_us (9, S) float32, piezo (W, 4)
        int16), or None if the knock is not `fillable`."""
        if not self.fillable:
            return None
        s = self.settings
        assert s is not None
        imu = self.imu_arrays()
        assert imu is not None
        imu_mg, imu_t = imu
        piezo = np.empty((s.piezo_samples, PIEZOS), dtype=np.int16)
        for sample, counts in self.piezo.items():
            piezo[sample + s.piezo_pre] = counts
        return imu_mg, imu_t, piezo


class KnockAssembler:
    """Events in, finished knocks out.

    A knock is finished by its `E:` line. It is also finished, as damaged, by
    anything that shows the `E:` line was lost: the next `K:`, `# ready`, or
    a settings line (the firmware sends those only while idle). Rows that
    arrive without a `K:` line make a knock without a header; it is damaged
    and cannot be stored, but the session is told about it.
    """

    def __init__(self) -> None:
        self.settings: Settings | None = None
        self.open: RawKnock | None = None
        self.lines = 0
        self.bad_lines = 0
        self.settings_changes = 0

    def _start(self, log_line: int, t: float) -> RawKnock:
        self.open = RawKnock(log_line, t, self.settings)
        return self.open

    def _close(self, problem: str | None = None, t: float | None = None) -> list[RawKnock]:
        knock, self.open = self.open, None
        if knock is None:
            return []
        knock.t_end = t
        if problem:
            knock.problem(problem)
        self._check(knock)
        return [knock]

    @staticmethod
    def _check(knock: RawKnock) -> None:
        s = knock.settings
        if s is None:
            knock.problem("no settings line before the knock")
        elif len(knock.piezo) != s.piezo_samples:
            knock.problem(f"piezo window incomplete ({len(knock.piezo)} of {s.piezo_samples} samples)")
        end = knock.end
        if end is None:
            return
        if knock.n is not None and end.n != knock.n:
            knock.problem(f"E line of knock {end.n} closes knock {knock.n}")
        if end.imu_rows != knock.imu_rows:
            knock.problem(f"{knock.imu_rows} accelerometer rows, E line says {end.imu_rows}")
        if end.piezo_rows != knock.piezo_rows:
            knock.problem(f"{knock.piezo_rows} piezo rows, E line says {end.piezo_rows}")

    def feed(self, event: Event, log_line: int, t: float) -> list[RawKnock]:
        """Take one event; returns the knock it finishes, if any, in a list."""
        self.lines += 1
        if isinstance(event, Bad):
            self.bad_lines += 1
            if self.open is not None:
                self.open.problem("a line that does not parse")
            return []
        if isinstance(event, (Status, Comment)):
            return []
        if isinstance(event, Settings):
            done = self._close("no E line", t)
            if self.settings is not None and event.sizes() != self.settings.sizes():
                self.settings_changes += 1
            self.settings = event
            return done
        if isinstance(event, Ready):
            return self._close("no E line", t)
        if isinstance(event, KnockStart):
            done = self._close("no E line", t)
            knock = self._start(log_line, t)
            knock.n, knock.src, knock.t_ms = event.n, event.src, event.t_ms
            return done
        knock = self.open
        if knock is None:
            knock = self._start(log_line, t)
            knock.problem("no K line")
        s = knock.settings
        if isinstance(event, ImuRow):
            knock.imu_rows += 1
            key = (event.sensor, event.sample)
            if s is not None and not -s.imu_pre <= event.sample < s.imu_post:
                knock.problem("accelerometer sample number out of range")
            elif key in knock.imu:
                knock.problem("an accelerometer row twice")
            else:
                knock.imu[key] = (event.t_us, event.x, event.y, event.z)
            return []
        if isinstance(event, PiezoRow):
            knock.piezo_rows += 1
            if s is not None and not -s.piezo_pre <= event.sample < s.piezo_post:
                knock.problem("piezo sample number out of range")
            elif event.sample in knock.piezo:
                knock.problem("a piezo row twice")
            else:
                knock.piezo[event.sample] = event.counts
            return []
        if isinstance(event, KnockEnd):
            knock.end = event
            return self._close(t=t)
        return []

    def finish(self) -> list[RawKnock]:
        """The stream has ended: close a knock that is still open."""
        return self._close("no E line")


# --------------------------------------------------------------------------
# Writing the lines (simulation and tests)
# --------------------------------------------------------------------------


def format_knock(
    n: int,
    src: str,
    t_ms: int,
    settings: Settings,
    imu_mg: np.ndarray,
    piezo: np.ndarray,
    flags: str = "ok",
    missing: tuple[int, ...] = (),
) -> list[str]:
    """The lines of one knock as the firmware sends them. `imu_mg` is
    (9, S, 3), `piezo` (W, 4); sensors in `missing` get no rows."""
    lines = [f"K:{n},{src},{t_ms}"]
    period_us = 1e6 / settings.imu_hz
    imu_rows = 0
    for sensor in range(SENSORS):
        if sensor in missing:
            continue
        for i in range(settings.imu_samples):
            sample = i - settings.imu_pre
            # The sensors are read one after the other: a small offset each.
            t_us = int(round(sample * period_us + 60 * sensor))
            x, y, z = (int(round(float(v))) for v in imu_mg[sensor, i])
            lines.append(f"I:{sensor},{sample},{t_us},{x},{y},{z}")
            imu_rows += 1
    for i in range(settings.piezo_samples):
        a = piezo[i]
        lines.append(f"P:{i - settings.piezo_pre},{int(a[0])},{int(a[1])},{int(a[2])},{int(a[3])}")
    lines.append(f"E:{n},{imu_rows},{settings.piezo_samples},{flags}")
    return lines
