"""The Benchmark 1 line protocol: one text line -> one typed event. No I/O.

The firmware sends, at 921 600 baud, one item per line:

    # knock_live <version> thr_mg=<f> ratio=<f> gains=<c0>,<c1>,...,<c8> feature=<name> [samples=<N>]
    HIT:<zone>
    FEAT:<n>,<A0>,...,<A8>,<t0>,<t1>,<t2>,<t3>,<P0>,<P1>,<P2>,<P3>

- `HIT:<zone>`: 0..8, or `?` when the crosstalk guard rejects the knock.
  It arrives first; the `FEAT` line of the same knock follows within a few ms.
- `FEAT`: n = knock counter from 1; A_i = gain-scaled amplitude in mg; any
  value may be `nan` (the eight piezo fields are `nan` for now).
- `feature=` says what A_i is: `peak` (peak of |a - gravity| over the whole
  window) or `early_rms samples=<N>` (its RMS over the first N samples from
  the trigger on). Firmware before 17 December 2026 sends no `feature=`; it
  used the peak.
- `#` lines are comments; `# knock_live ...` carries the settings and may
  repeat (the firmware sends it at start-up and every 5 s while idle).
- Three more comment lines of the firmware are understood, because the
  display can use them; any other `#` line is a plain comment:

      # status sensors=111101111 i2c_errors=3 bus_recoveries=0 reinits=1
      # knock 12 saturated on I3
      # restarted by the watchdog: the previous run hung for more than 2000 ms

  In `sensors=` there is one character per sensor I0..I8, 1 = in the readout.
- Anything else is a damaged or unknown line: `parse_line` returns `Bad` for
  it and never raises.

This file also holds the plate layout shared by the display, the simulation
and the evaluation: where each zone is, what it is called, which key stands
for it.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

DEFAULT_BAUD = 921_600

SENSORS = 9
PIEZOS = 4

#: Plate size in cm (x, y); origin at the centre, x right, y up.
PLATE_CM = (30.0, 20.0)

#: Zone -> (column, row) in the 3 x 3 grid, row 0 at the top (y up). The zone
#: numbers start at the middle of the bottom row (the row nearest the
#: breadboard) and run counter-clockwise around the edge, then the centre:
#: not row by row.
ZONE_CELL = {
    5: (0, 0), 4: (1, 0), 3: (2, 0),
    6: (0, 1), 8: (1, 1), 2: (2, 1),
    7: (0, 2), 0: (1, 2), 1: (2, 2),
}  # fmt: skip
CELL_ZONE = {cell: zone for zone, cell in ZONE_CELL.items()}

ZONE_NAMES = (
    "bottom-centre", "bottom-right", "right", "top-right", "top-centre",
    "top-left", "left", "bottom-left", "centre",
)  # fmt: skip

#: Digit key -> zone, laid out like the plate on a numeric keypad:
#: 7 8 9 are the top row, 4 5 6 the middle row, 1 2 3 the bottom row.
KEYPAD_ZONE = {
    7: 5, 8: 4, 9: 3,
    4: 6, 5: 8, 6: 2,
    1: 7, 2: 0, 3: 1,
}  # fmt: skip
ZONE_KEYPAD = {zone: key for key, zone in KEYPAD_ZONE.items()}


def zone_centre_cm(zone: int) -> tuple[float, float]:
    """Centre of a zone's cell = position of sensor I<zone>, in cm."""
    col, row = ZONE_CELL[zone]
    return ((col - 1) * PLATE_CM[0] / 3, (1 - row) * PLATE_CM[1] / 3)


# --------------------------------------------------------------------------
# Events
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Hit:
    """`HIT:<zone>`. `zone` is None for `HIT:?` (the firmware is not sure)."""

    zone: int | None


@dataclass(frozen=True)
class Feat:
    """`FEAT:...`. NaN where the firmware sent `nan`; `n` is None if the
    counter itself was `nan`."""

    n: int | None
    amplitudes: tuple[float, ...]  # A0..A8 in mg, gain-scaled (see Settings.feature)
    onsets: tuple[float, ...]  # t0..t3
    piezo_peaks: tuple[float, ...]  # P0..P3

    def ranking(self) -> list[int]:
        """Sensors with a finite amplitude, largest first."""
        finite = [i for i, a in enumerate(self.amplitudes) if math.isfinite(a)]
        return sorted(finite, key=lambda i: -self.amplitudes[i])


@dataclass(frozen=True)
class Settings:
    """`# knock_live <version> key=value ...`. Missing keys stay None/empty;
    keys this program does not know are kept in `extra` as text.

    `feature` is the amplitude in the `FEAT` lines: "peak", or "early_rms"
    with `feature_samples` = N. None: the line has no `feature=` (firmware
    before 17 December 2026, which used the peak)."""

    version: str
    thr_mg: float | None = None
    ratio: float | None = None
    gains: tuple[float, ...] = ()
    extra: tuple[tuple[str, str], ...] = ()
    feature: str | None = None
    feature_samples: int | None = None

    def summary(self) -> str:
        """Short text for the status line."""
        parts = [self.version]
        if self.thr_mg is not None:
            parts.append(f"thr {self.thr_mg:g} mg")
        if self.ratio is not None:
            parts.append(f"ratio {self.ratio:g}")
        if self.gains:
            parts.append(f"gains {min(self.gains):.2f}-{max(self.gains):.2f}")
        if self.feature is not None:
            name = self.feature.replace("_", " ")
            parts.append(name if self.feature_samples is None else f"{name} {self.feature_samples}")
        return "  ".join(parts)


@dataclass(frozen=True)
class BoardStatus:
    """`# status sensors=<9 x 0|1> i2c_errors=<n> bus_recoveries=<n>
    reinits=<n>`: which sensors are in the readout, and the bus counters."""

    sensors: tuple[bool, ...]  # I0..I8, True = in the readout
    i2c_errors: int | None = None
    bus_recoveries: int | None = None
    reinits: int | None = None

    def missing(self) -> list[int]:
        return [i for i, present in enumerate(self.sensors) if not present]


@dataclass(frozen=True)
class Saturated:
    """`# knock <n> saturated on I3 [I0 ...]`: these sensors clipped in knock
    n, so their amplitude is a lower bound."""

    n: int
    sensors: tuple[int, ...]


@dataclass(frozen=True)
class Restarted:
    """`# restarted by the watchdog: ...`: the firmware hung and was reset."""

    text: str


@dataclass(frozen=True)
class Comment:
    """Any other `#` line."""

    text: str


@dataclass(frozen=True)
class Blank:
    """An empty line (for example the second half of `\\r\\n` read alone)."""


@dataclass(frozen=True)
class Bad:
    """A line that is not part of the protocol, or is damaged."""

    text: str
    reason: str = field(default="", compare=False)


Event = Hit | Feat | Settings | BoardStatus | Saturated | Restarted | Comment | Blank | Bad

# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------

_NUMBER_RE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_SPECIAL = {"nan": math.nan, "+nan": math.nan, "-nan": math.nan,
            "inf": math.inf, "+inf": math.inf, "-inf": -math.inf}  # fmt: skip
_SETTINGS_RE = re.compile(r"#\s*knock_live(?:\s+(.*))?")
_STATUS_RE = re.compile(r"#\s*status\s+(.*)")
_SATURATED_RE = re.compile(r"#\s*knock\s+(\d+)\s+saturated\s+on((?:\s+I[0-8])+)")
_RESTARTED_RE = re.compile(r"#\s*(restarted by the watchdog\b.*)")
_FEAT_FIELDS = 1 + SENSORS + PIEZOS + PIEZOS


def _number(text: str) -> float:
    """A decimal number, `nan` or `inf` (any case); ValueError otherwise.
    Stricter than float(): no underscores, no hexadecimal, no inner spaces."""
    text = text.strip()
    special = _SPECIAL.get(text.lower())
    if special is not None:
        return special
    if not _NUMBER_RE.fullmatch(text):
        raise ValueError(f"not a number: {text!r}")
    return float(text)


def _parse_hit(body: str) -> Event:
    zone = body.strip()
    if zone == "?":
        return Hit(None)
    if len(zone) == 1 and zone in "012345678":
        return Hit(int(zone))
    return Bad(f"HIT:{body}", "zone must be 0..8 or ?")


def _parse_feat(body: str) -> Event:
    fields = body.split(",")
    if len(fields) != _FEAT_FIELDS:
        return Bad(f"FEAT:{body}", f"{len(fields)} fields, expected {_FEAT_FIELDS}")
    try:
        values = [_number(f) for f in fields]
    except ValueError as err:
        return Bad(f"FEAT:{body}", str(err))
    n: int | None
    if math.isnan(values[0]):
        n = None
    elif values[0] >= 1 and values[0] == int(values[0]) and "." not in fields[0]:
        n = int(values[0])
    else:
        return Bad(f"FEAT:{body}", "knock counter must be a whole number from 1")
    return Feat(
        n,
        tuple(values[1 : 1 + SENSORS]),
        tuple(values[1 + SENSORS : 1 + SENSORS + PIEZOS]),
        tuple(values[1 + SENSORS + PIEZOS :]),
    )


def _parse_settings(text: str, rest: str) -> Event:
    tokens = rest.split()
    if not tokens or "=" in tokens[0]:
        return Bad(text, "settings line without a version")
    version = tokens[0]
    thr_mg = ratio = None
    gains: tuple[float, ...] = ()
    feature: str | None = None
    feature_samples: int | None = None
    extra = []
    try:
        for token in tokens[1:]:
            key, sep, value = token.partition("=")
            if not sep or not key or not value:
                return Bad(text, f"expected key=value, got {token!r}")
            if key == "thr_mg":
                thr_mg = _number(value)
            elif key == "ratio":
                ratio = _number(value)
            elif key == "gains":
                gains = tuple(_number(v) for v in value.split(","))
                if len(gains) != SENSORS:
                    return Bad(text, f"{len(gains)} gains, expected {SENSORS}")
            elif key == "feature":
                feature = value
            elif key == "samples":
                if not value.isascii() or not value.isdigit() or int(value) < 1:
                    return Bad(text, f"samples must be a whole number from 1, got {value!r}")
                feature_samples = int(value)
            else:
                extra.append((key, value))
    except ValueError as err:
        return Bad(text, str(err))
    return Settings(version, thr_mg, ratio, gains, tuple(extra), feature, feature_samples)


def _parse_status(rest: str) -> BoardStatus | None:
    """None if the text is not a complete status (it is then a comment)."""
    fields: dict[str, str] = {}
    for token in rest.split():
        key, sep, value = token.partition("=")
        if not sep:
            return None
        fields[key] = value
    sensors = fields.get("sensors", "")
    if len(sensors) != SENSORS or set(sensors) - {"0", "1"}:
        return None
    counters = []
    for key in ("i2c_errors", "bus_recoveries", "reinits"):
        value = fields.get(key)
        counters.append(int(value) if value is not None and value.isdigit() else None)
    return BoardStatus(tuple(c == "1" for c in sensors), *counters)


def _parse_comment(text: str) -> Event:
    m = _STATUS_RE.fullmatch(text)
    if m:
        status = _parse_status(m.group(1))
        if status is not None:
            return status
    m = _SATURATED_RE.fullmatch(text)
    if m:
        return Saturated(int(m.group(1)), tuple(sorted({int(name[1]) for name in m.group(2).split()})))
    m = _RESTARTED_RE.fullmatch(text)
    if m:
        return Restarted(m.group(1))
    return Comment(text[1:].strip())


def parse_line(line: str) -> Event:
    """Turn one received line into an event. Never raises."""
    text = line.strip("\r\n").strip()
    if not text:
        return Blank()
    if text.startswith("#"):
        m = _SETTINGS_RE.fullmatch(text)
        if m:
            return _parse_settings(text, m.group(1) or "")
        return _parse_comment(text)
    if text.startswith("HIT:"):
        return _parse_hit(text[4:])
    if text.startswith("FEAT:"):
        return _parse_feat(text[5:])
    return Bad(text, "unknown line")


# --------------------------------------------------------------------------
# Writing (used by the simulation and by tests; the firmware has its own)
# --------------------------------------------------------------------------


def _fmt(value: float, decimals: int) -> str:
    return "nan" if math.isnan(value) else f"{value:.{decimals}f}"


def format_hit(zone: int | None) -> str:
    return "HIT:?" if zone is None else f"HIT:{zone}"


def format_feat(
    n: int,
    amplitudes,
    onsets=(math.nan,) * PIEZOS,
    piezo_peaks=(math.nan,) * PIEZOS,
) -> str:
    if len(amplitudes) != SENSORS or len(onsets) != PIEZOS or len(piezo_peaks) != PIEZOS:
        raise ValueError("FEAT needs 9 amplitudes, 4 onsets and 4 piezo peaks")
    fields = [str(n)]
    fields += [_fmt(float(a), 1) for a in amplitudes]
    fields += [_fmt(float(t), 1) for t in onsets]
    fields += [_fmt(float(p), 1) for p in piezo_peaks]
    return "FEAT:" + ",".join(fields)


def format_settings(
    version: str, thr_mg: float, ratio: float, gains, feature: str | None = None, samples: int | None = None
) -> str:
    line = (
        f"# knock_live {version} thr_mg={thr_mg:g} ratio={ratio:g} "
        f"gains={','.join(f'{g:.3f}' for g in gains)}"
    )
    if feature is not None:
        line += f" feature={feature}"
        if samples is not None:
            line += f" samples={samples}"
    return line
