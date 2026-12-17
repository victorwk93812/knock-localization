#!/usr/bin/env python3
"""Record and analyse the CSV streams of the knock-localization bench tests.

The firmware sends line-oriented text on the ST-LINK virtual COM port:

    # t10_piezo_time,knock,sample,t_us,ch0,ch1,ch2,ch3     <- stream header
    # meta knock=1,rate_hz=100000,decim=1,pre=100,skew_ns=2500
    1,0,-1000,2048,2047,2049,2048                          <- data rows
    # knock 1 onsets_us,12.5,48.0,95.5,51.0                <- comment lines
    # end                                                  <- end of the run

Usage (from host/):

    uv run bench/capture.py --port /dev/ttyACM0 --out data/   # record + analyse
    uv run bench/capture.py --replay data/<file>.csv          # analyse a file
    uv run bench/capture.py --port /dev/ttyACM0 --echo        # t00_board echo test
    uv run bench/capture.py --replay f0.csv --mode gain --sensor 0
    uv run bench/capture.py --mode gain-solve f0.csv ... f8.csv [--center c.csv]
    uv run bench/capture.py --replay t10.csv --known-pos 0,0

Each run is saved verbatim to <out>/<bin>-<timestamp>.csv. The analysis is
printed and saved as PNG beside the CSV (--no-plot to skip, --show for windows).
Start the script before resetting the board so the first header is not missed.
The knock tests (t07, t09, t10) repeat their header before every knock, so a
script started late still records the knocks that follow; t06 sends its header
once.

A board reset sends no `# end`, and the new firmware run repeats the same
header. The new run is recognised by its knock numbers starting again (see
StreamParser) and goes to a new record set and a new file.

The file is organised as: parsing (pure) / analysis (pure, text + numbers) /
plots / serial I/O / command line. Only the last two touch the outside world.
"""

from __future__ import annotations

import argparse
import math
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Sequence

import numpy as np

# --------------------------------------------------------------------------
# Constants shared with the firmware
# --------------------------------------------------------------------------

DEFAULT_BAUD = 921_600

#: Piezo positions in cm, origin at the plate centre; channel k = Pk.
PIEZO_POS_CM = np.array([[13.0, -5.0], [13.0, 5.0], [-13.0, 5.0], [-13.0, -5.0]])

#: Defaults used when a piezo stream carries no `# meta` line.
PIEZO_RATE_HZ = 100_000.0
PIEZO_SKEW_US = 2.5
ONSET_K_SIGMA = 8.0
ONSET_MIN_COUNTS = 6.0
#: Consecutive samples beyond a threshold, on the same side of the baseline,
#: that make an onset (and fire the firmware's trigger): `TRIGGER_RUN` in
#: `knock_drivers::piezo`. The piezo inputs carry spikes one sample wide, up
#: to about 64 counts, about 500 per second on three channels (t09 on
#: 10 December 2026); a single sample beyond a threshold is therefore not
#: taken for signal.
ONSET_RUN = 3
#: A baseline sample further than this from the baseline mean, whose
#: neighbours are not, is a one-sample spike and is left out of the baseline
#: statistics (`SPIKE_COUNTS` in the firmware).
SPIKE_COUNTS = 15.0
#: Samples at the end of the pre-trigger part of a full-rate piezo window that
#: are neither baseline nor skipped by the onset search (50 samples = 0.5 ms
#: at 100 kS/s): `ONSET_GUARD` in `knock_drivers::piezo`, where the reasoning
#: and the measurement are written down. In short: the trigger fires at 60
#: counts, the onset rule at max(8 sigma, 6 counts), so on the channel that
#: triggered the onset lies before the trigger and the last pre-trigger
#: samples already hold the knock. In the t09 recordings of 10 December 2026
#: that lead was 0.8 to 27.7 samples in the 35 quiet windows that fire at the
#: trigger row (median 3.0), 38.9 at most in any quiet window. Every user of
#: the onset rule on the host takes the guard from here (`onset_baseline_len`):
#: this file, `collect/kc_checks.py` and `locate/features.py`.
ONSET_GUARD_SAMPLES = 50

#: Accelerometer layout: corners, and the pairs that must match for a centre knock.
#: Sensors 0..8 are the BMI160s I0..I8; in t06 sensor 9 is the table reference
#: (the Discovery board's LSM6DSL, a different sensor type).
SENSORS = 9
TABLE_REFERENCE = 9
#: The ring I0..I7 starts at the middle of the bottom row and runs counter-clockwise
#: (seen from above), so the odd numbers are the corners; I8 is the centre.
CORNERS = (1, 3, 5, 7)
SYMMETRY_PAIRS = ((0, 4), (2, 6))

PIEZO_COLUMNS = ["knock", "sample", "t_us", "ch0", "ch1", "ch2", "ch3"]
T07_COLUMNS = ["knock", "sensor", "sample", "x_mg", "y_mg", "z_mg"]
T06_COLUMNS = ["sensor", "axis", "mean_mg", "rms_mg"]
T06_AXES = ("x", "y", "z", "mag")

#: Columns whose cells are words, not numbers.
TEXT_COLUMNS = frozenset({"axis"})

#: One CSV cell / one CSV row.
Cell = float | str
Row = list[Cell]

# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------

_HEADER_RE = re.compile(r"^#\s*([A-Za-z]\w*)((?:,[A-Za-z_]\w*)+)\s*$")
_END_RE = re.compile(r"^#\s*end\s*$")
_KNOCK_NOTE_RE = re.compile(r"^knock\s+(\d+)\s+(\w+),(.*)$")
_META_RE = re.compile(r"^meta\s+(.*)$")
_META_KNOCK_RE = re.compile(r"^meta\s+(?:.*,)?\s*knock\s*=\s*(\d+)\s*(?:,|$)")
_WORD_RE = re.compile(r"^[A-Za-z_]\w*$")


def _to_float(text: str) -> float:
    return float(text.strip())


@dataclass
class Run:
    """One stream from its header to `# end`."""

    name: str
    columns: list[str]
    rows: list[Row] = field(default_factory=list)
    comments: list[str] = field(default_factory=list)
    ended: bool = False
    bad_lines: int = 0

    def array(self) -> np.ndarray:
        """All rows as a float array of shape (n, len(columns)).

        Only for all-numeric streams; raises ValueError if the stream has a
        text column (see TEXT_COLUMNS)."""
        text = [c for c in self.columns if c in TEXT_COLUMNS]
        if text:
            raise ValueError(f"{self.name}: column {text[0]!r} is not numeric")
        if not self.rows:
            return np.empty((0, len(self.columns)))
        return np.asarray(self.rows, dtype=float)

    def has_columns(self, names: Iterable[str]) -> bool:
        return all(n in self.columns for n in names)

    def column(self, name: str) -> np.ndarray:
        return self.array()[:, self.columns.index(name)]

    def knock_notes(self, key: str) -> dict[int, list[float]]:
        """Values of the `# knock <n> <key>,<v0>,<v1>,...` lines, by knock."""
        notes: dict[int, list[float]] = {}
        for comment in self.comments:
            m = _KNOCK_NOTE_RE.match(comment)
            if not m or m.group(2) != key:
                continue
            try:
                notes[int(m.group(1))] = [_to_float(v) for v in m.group(3).split(",")]
            except ValueError:
                continue
        return notes

    def meta(self) -> dict[str, float]:
        """Key/value pairs of the last `# meta k=v,k=v` line."""
        result: dict[str, float] = {}
        for comment in self.comments:
            m = _META_RE.match(comment)
            if not m:
                continue
            for pair in m.group(1).split(","):
                key, _, value = pair.partition("=")
                try:
                    result[key.strip()] = float(value)
                except ValueError:
                    pass
        return result


@dataclass
class Event:
    """What one input line meant. `kind` is one of: header, reheader, row,
    comment, end, bad (malformed row inside a run), noise (outside any run),
    restart.

    `restart`: this row or `# meta` line is the first one that shows that the
    firmware has started again without sending `# end` (see StreamParser).
    `run` is the new run, to which the line already belongs; `values` is set
    if the line is a row; `carried` holds the earlier lines that turned out to
    belong to the new run (its header and any comments after it)."""

    kind: str
    run: Run | None = None
    text: str = ""
    values: Row | None = None
    carried: list[str] = field(default_factory=list)


class StreamParser:
    """Incremental parser of the CSV protocol. Feed it one line at a time.

    A firmware run that is reset (or replaced by flashing) sends no `# end`,
    and the next run sends the same header, which looks like the header the
    knock tests repeat before every knock. The only mark of the new run in the
    stream is that its knock numbers start again. So a new run begins when

    - a `# meta knock=K` line arrives (t09, t10), or
    - the first row after a repeated header arrives (t07 has no meta line),

    with a knock number that is not higher than the highest one already
    recorded in the current run. Within one run the firmware only counts up.
    """

    def __init__(self) -> None:
        self.current: Run | None = None
        self.runs: list[Run] = []
        #: Highest knock number among the rows of the current run.
        self._max_knock: int | None = None
        #: Lines since the last repeated header, while no row has followed it
        #: (the header itself first), and how many of them are comments that
        #: were added to the current run.
        self._pending: list[str] = []
        self._pending_comments = 0

    def _forget_pending(self) -> None:
        self._pending = []
        self._pending_comments = 0

    def _restart(self, text: str, values: Row | None) -> Event:
        """Start a new run with the same name and columns, move the lines
        since the repeated header over to it, and add the current line."""
        old = self.current
        assert old is not None
        run = Run(old.name, list(old.columns))
        if self._pending_comments:
            run.comments = old.comments[-self._pending_comments :]
            del old.comments[-self._pending_comments :]
        # Without a repeated header (lost in a reset), write one for the file.
        carried = self._pending or [f"# {run.name},{','.join(run.columns)}"]
        self._forget_pending()
        self._max_knock = None
        self.current = run
        self.runs.append(run)
        if values is None:
            run.comments.append(text[1:].strip())
        else:
            self._add_row(run, values)
        return Event("restart", run, text, values, carried)

    def _add_row(self, run: Run, values: Row) -> None:
        run.rows.append(values)
        knock = _knock_of(run, values)
        if knock is not None and (self._max_knock is None or knock > self._max_knock):
            self._max_knock = knock
        self._forget_pending()

    def _is_restart(self, knock: int | None) -> bool:
        return knock is not None and self._max_knock is not None and knock <= self._max_knock

    def feed(self, line: str) -> Event:
        line = line.strip("\r\n")
        text = line.strip()
        if not text:
            return Event("noise", self.current)

        if text.startswith("#"):
            if _END_RE.match(text):
                run, self.current = self.current, None
                self._forget_pending()
                self._max_knock = None
                if run is None:
                    return Event("noise", None, text)
                run.ended = True
                return Event("end", run, text)
            m = _HEADER_RE.match(text)
            if m:
                name = m.group(1)
                columns = m.group(2).lstrip(",").split(",")
                run = self.current
                if run is not None and run.name == name and run.columns == columns:
                    # The knock tests (t07, t09, t10) repeat the header
                    # before every knock: still the same run, the same file
                    # (unless the knock numbers that follow start again).
                    self._pending.append(text)
                    return Event("reheader", run, text)
                self.current = Run(name, columns)
                self.runs.append(self.current)
                self._forget_pending()
                self._max_knock = None
                return Event("header", self.current, text)
            if self.current is None:
                return Event("noise", None, text)
            comment = text[1:].strip()
            m = _META_KNOCK_RE.match(comment)
            if m and self._is_restart(int(m.group(1))):
                return self._restart(text, None)
            self.current.comments.append(comment)
            if self._pending:
                self._pending.append(text)
                self._pending_comments += 1
            return Event("comment", self.current, comment)

        run = self.current
        if run is None:
            return Event("noise", None, text)
        values = _parse_row(text, run.columns)
        if values is None:
            # Typically a line cut in half by a reset or a late attach.
            run.bad_lines += 1
            return Event("bad", run, text)
        if self._pending and self._is_restart(_knock_of(run, values)):
            return self._restart(text, values)
        self._add_row(run, values)
        return Event("row", run, text, values)


def _knock_of(run: Run, values: Row) -> int | None:
    """The knock number of a row; None if the stream has no such column."""
    if "knock" not in run.columns:
        return None
    cell = values[run.columns.index("knock")]
    return int(cell) if isinstance(cell, float) and math.isfinite(cell) else None


def _parse_row(text: str, columns: Sequence[str]) -> Row | None:
    """Split one data line; None if it does not fit the columns."""
    fields = [f.strip() for f in text.split(",")]
    if len(fields) != len(columns):
        return None
    values: Row = []
    for name, cell in zip(columns, fields):
        if name in TEXT_COLUMNS:
            if not _WORD_RE.match(cell):
                return None
            values.append(cell)
            continue
        try:
            values.append(float(cell))
        except ValueError:
            return None
    return values


def parse_lines(lines: Iterable[str]) -> list[Run]:
    """Parse a whole capture; returns every run found (ended or not)."""
    parser = StreamParser()
    for line in lines:
        parser.feed(line)
    return parser.runs


def parse_text(text: str) -> list[Run]:
    return parse_lines(text.splitlines())


def parse_file(path: Path | str) -> list[Run]:
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        return parse_lines(fh)


def split_knocks(run: Run) -> dict[int, np.ndarray]:
    """Rows grouped by the `knock` column, in order of first appearance."""
    if not run.rows or "knock" not in run.columns:
        return {}
    data = run.array()
    knock = data[:, run.columns.index("knock")].astype(int)
    return {int(k): data[knock == k] for k in dict.fromkeys(knock.tolist())}


# --------------------------------------------------------------------------
# Analysis helpers
# --------------------------------------------------------------------------


@dataclass
class Options:
    """Analysis options (from the command line)."""

    mode: str = "auto"
    sensor: int | None = None
    known_pos: tuple[float, float] | None = None
    pre_samples: int = 4
    max_plots: int = 12


@dataclass
class Analysis:
    """Result of analysing one run: text for the terminal, numbers for tests,
    and an optional function that draws the plots."""

    text: str
    data: dict = field(default_factory=dict)
    plot: Callable[[Path, bool], list[Path]] | None = None


def _fmt(value: float, spec: str = "8.1f", missing: str = "nan") -> str:
    if math.isnan(value):
        return format(missing, ">" + re.sub(r"\..*", "", spec))
    if math.isinf(value):
        return format("inf", ">" + re.sub(r"\..*", "", spec))
    return format(value, spec)


def _column_means(m: np.ndarray) -> np.ndarray:
    """Mean of each column ignoring NaN; NaN for a column without values."""
    out = np.full(m.shape[1], np.nan)
    for j in range(m.shape[1]):
        col = m[:, j]
        col = col[np.isfinite(col)]
        if len(col):
            out[j] = float(col.mean())
    return out


def _sensor_list(sensors: Iterable[int]) -> str:
    return " ".join(f"I{s}" for s in sensors) or "none"


def table(headers: Sequence[str], rows: Sequence[Sequence[object]]) -> str:
    """Right-aligned text table; cells are shown with str()."""
    widths = [len(h) for h in headers]
    for row in rows:
        widths = [max(w, len(str(c))) for w, c in zip(widths, row)]
    lines = ["  ".join(str(h).rjust(w) for h, w in zip(headers, widths))]
    lines.append("  ".join("-" * w for w in widths))
    lines += ["  ".join(str(c).rjust(w) for c, w in zip(row, widths)) for row in rows]
    return "\n".join(lines)


# --------------------------------------------------------------------------
# t06_noise
# --------------------------------------------------------------------------


def _sensor_name(sensor: int) -> str:
    return "table" if sensor == TABLE_REFERENCE else f"I{sensor}"


def noise_summary(run: Run) -> dict[int, dict[str, tuple[float, float]]]:
    """The t06 summary rows as {sensor: {axis: (mean_mg, rms_mg)}}.

    The firmware sends four rows per sensor (axis x, y, z, mag); for `mag` the
    mean is the mean of |a| and the RMS is that of the dynamic magnitude. A
    sensor that delivered no samples has no rows at all.
    """
    if run.columns != T06_COLUMNS:
        raise ValueError(
            f"{run.name}: expected columns {','.join(T06_COLUMNS)}, got {','.join(run.columns)}"
        )
    summary: dict[int, dict[str, tuple[float, float]]] = {}
    for sensor, axis, mean, rms in run.rows:
        if isinstance(sensor, str) or isinstance(mean, str) or isinstance(rms, str):
            continue
        if axis not in T06_AXES:
            raise ValueError(f"{run.name}: unknown axis {axis!r} (expected {'/'.join(T06_AXES)})")
        summary.setdefault(int(sensor), {})[str(axis)] = (mean, rms)
    return dict(sorted(summary.items()))


#: A BMI160 whose dynamic RMS exceeds this multiple of the median is flagged.
NOISY_FACTOR = 3.0
#: Suggested trigger threshold as a multiple of the median dynamic RMS.
THRESHOLD_SIGMAS = 5.0


def analyze_t06(run: Run) -> Analysis:
    summary = noise_summary(run)
    nan = (float("nan"), float("nan"))
    rows = []
    for sensor, axes in summary.items():
        x, y, z, mag = (axes.get(a, nan) for a in T06_AXES)
        rows.append(
            [_sensor_name(sensor)]
            + [_fmt(v[0], ".1f", "-") for v in (x, y, z)]
            + [_fmt(v[1], ".2f", "-") for v in (x, y, z)]
            + [_fmt(mag[0], ".1f", "-"), _fmt(mag[1], ".2f", "-"), _fmt(5 * mag[1], ".2f", "-")]
        )
    headers = ["sensor", "mean_x", "mean_y", "mean_z", "rms_x", "rms_y", "rms_z", "|a|", "dyn_rms", "5sigma"]
    text = f"{run.name}: noise summary [mg] (5sigma = 5 x dynamic RMS)\n"
    text += table(headers, rows) if rows else "(no sensor rows)"

    # The BMI160s only: the table reference is another sensor type.
    dynamic = {
        s: axes["mag"][1]
        for s, axes in summary.items()
        if s < SENSORS and "mag" in axes and math.isfinite(axes["mag"][1])
    }
    missing = [s for s in range(SENSORS) if s not in dynamic]
    data: dict = {"summary": summary, "dynamic_rms": dynamic, "missing": missing}
    if dynamic:
        median = float(np.median(list(dynamic.values())))
        noisiest = max(dynamic, key=lambda s: dynamic[s])
        # The threshold describes the typical sensor (the median), so one
        # badly mounted module does not inflate it; the noisiest sensor's own
        # figure is shown beside it.
        threshold = THRESHOLD_SIGMAS * median
        threshold_noisiest = THRESHOLD_SIGMAS * dynamic[noisiest]
        noisy = [s for s, v in dynamic.items() if v > NOISY_FACTOR * median]
        data.update(
            median=median,
            noisiest=noisiest,
            threshold=threshold,
            threshold_noisiest=threshold_noisiest,
            noisy=noisy,
        )
        text += (
            f"\nBMI160 (I0..I8): median dynamic RMS {median:.2f} mg over {len(dynamic)} sensor(s); "
            f"noisiest I{noisiest} at {dynamic[noisiest]:.2f} mg"
            f"\nsuggested trigger threshold: {threshold:.1f} mg "
            f"({THRESHOLD_SIGMAS:g} x the median dynamic RMS)"
            f"\nfor comparison, {THRESHOLD_SIGMAS:g} x the noisiest BMI160 (I{noisiest}) "
            f"would be {threshold_noisiest:.1f} mg"
        )
        if noisy:
            text += (
                f"\nWARNING: more than {NOISY_FACTOR:g} x the median: "
                + ", ".join(f"I{s} ({dynamic[s]:.2f} mg)" for s in noisy)
                + ": check mounting, cable strain and the module itself"
            )
        else:
            text += f"\nno BMI160 above {NOISY_FACTOR:g} x the median"
    else:
        text += "\nno BMI160 rows: nothing to base a threshold on"
    if missing:
        text += f"\nMISSING BMI160 sensors (no rows = no samples): {_sensor_list(missing)}"
    table_ref = summary.get(TABLE_REFERENCE, {}).get("mag")
    if table_ref is not None:
        data["table_reference"] = table_ref[1]
        text += (
            f"\ntable reference (LSM6DSL, not part of the median): "
            f"dynamic RMS {table_ref[1]:.2f} mg, 5 sigma {5 * table_ref[1]:.2f} mg"
        )
    else:
        text += "\ntable reference (sensor 9): no rows"
    return Analysis(text, data, lambda p, show: plot_t06(dynamic, data.get("median"), p, show))


# --------------------------------------------------------------------------
# t07_capture
# --------------------------------------------------------------------------


def _host_peaks(rows: np.ndarray, ci: dict[str, int], pre_samples: int) -> np.ndarray:
    """A_i = max_t |a_i(t) - g_i| per sensor from the rows of one knock; NaN
    for a sensor without rows. g_i is the mean of the pre-trigger samples
    (sample < 0), or of the first `pre_samples` rows if there are none."""
    a = np.full(SENSORS, np.nan)
    sensors = rows[:, ci["sensor"]].astype(int)
    for s in sorted(set(sensors.tolist())):
        if not 0 <= s < SENSORS:
            continue
        block = rows[sensors == s]
        block = block[np.argsort(block[:, ci["sample"]], kind="stable")]
        xyz = block[:, [ci["x_mg"], ci["y_mg"], ci["z_mg"]]]
        pre = xyz[block[:, ci["sample"]] < 0]
        if len(pre) == 0:
            pre = xyz[: max(1, min(pre_samples, len(xyz)))]
        a[s] = float(np.linalg.norm(xyz - pre.mean(axis=0), axis=1).max())
    return a


#: Samples, from the trigger sample on, of the early RMS: `FEATURE_SAMPLES` in
#: the firmware (`knock-app/src/config.rs`).
EARLY_RMS_SAMPLES = 4


def dynamic_magnitude(xyz: np.ndarray, pre: int) -> np.ndarray:
    """|a(t) - g| for one sensor's window `xyz` of shape (samples, 3); g is
    the mean of the first `pre` samples (the pre-trigger part)."""
    xyz = np.asarray(xyz, dtype=float)
    pre = min(max(int(pre), 0), len(xyz))
    g = xyz[:pre].mean(axis=0) if pre else np.zeros(3)
    return np.linalg.norm(xyz - g, axis=1)


def peak_dynamic(xyz: np.ndarray, pre: int) -> float:
    """Peak of |a - g| over the whole window; 0 for an empty one. Same rule as
    the firmware (`knock_drivers::knock::peak_dynamic`)."""
    d = dynamic_magnitude(xyz, pre)
    return float(d.max()) if len(d) else 0.0


def early_rms(xyz: np.ndarray, pre: int, n: int = EARLY_RMS_SAMPLES) -> float:
    """RMS of |a - g| over the first `n` samples from the trigger sample on
    (rows pre .. pre + n - 1). If the window ends earlier, the samples that
    are there are used; 0 if there are none. Same rule as the firmware
    (`knock_drivers::knock::early_rms`), so analysis on the host uses the
    feature the firmware decides with."""
    d = dynamic_magnitude(xyz, pre)
    early = d[min(max(int(pre), 0), len(d)) :][: max(int(n), 0)]
    return float(np.sqrt(np.mean(early**2))) if len(early) else 0.0


@dataclass
class KnockPeaks:
    """Peak dynamic acceleration per sensor for the knocks of a t07 run."""

    #: {knock: A[9]} in mg; NaN where the sensor was absent for that knock.
    peaks: dict[int, np.ndarray]
    #: {knock: sensors absent in it}, only knocks with at least one.
    absent: dict[int, list[int]]
    #: Knocks dropped because their `# knock <n> peaks` line never arrived
    #: (the capture was cut off in the middle of them).
    incomplete: list[int]

    def matrix(self) -> np.ndarray:
        if not self.peaks:
            return np.empty((0, SENSORS))
        return np.vstack(list(self.peaks.values()))

    def always_absent(self) -> list[int]:
        m = self.matrix()
        return [s for s in range(m.shape[1]) if m.shape[0] and not np.isfinite(m[:, s]).any()]


def knock_peaks(run: Run, pre_samples: int = 4) -> KnockPeaks:
    """Collect the per-knock peaks of a t07 run.

    The firmware's `# knock <n> peaks,<A0>,...,<A8>` line is used when present.
    In it a sensor that was absent (or whose window could not be extracted) has
    the value `nan` and no sample rows. Files recorded before the firmware
    wrote `nan` have 0 there instead: a 0 for a sensor without sample rows is
    not a measurement either and becomes NaN here, while a 0 for a sensor that
    has rows is kept. Once a file has peaks lines, a knock without one is an
    incomplete tail (Ctrl-C in the middle of it) and is left out. A file
    without any peaks line is evaluated from the rows alone.
    """
    if not run.has_columns(T07_COLUMNS):
        raise ValueError(f"{run.name}: expected columns {','.join(T07_COLUMNS)}")
    ci = {c: run.columns.index(c) for c in T07_COLUMNS}
    noted = run.knock_notes("peaks")
    by_knock = split_knocks(run)
    result = KnockPeaks({}, {}, [])
    for knock in sorted(set(by_knock) | set(noted)):
        rows = by_knock.get(knock)
        present = set(rows[:, ci["sensor"]].astype(int).tolist()) if rows is not None else set()
        if knock in noted:
            a = np.full(SENSORS, np.nan)
            values = noted[knock][:SENSORS]
            a[: len(values)] = values
            # Old files: 0 and no sample rows means absent.
            a[[s for s in range(SENSORS) if a[s] == 0 and s not in present]] = np.nan
        elif noted or rows is None:
            result.incomplete.append(knock)
            continue
        else:
            a = _host_peaks(rows, ci, pre_samples)
        result.peaks[knock] = a
        absent = [s for s in range(SENSORS) if not math.isfinite(a[s])]
        if absent:
            result.absent[knock] = absent
    return result


def gain_stats(peaks: KnockPeaks, sensor: int) -> dict:
    """Statistics of "knocks near sensor K". Knocks in which a sensor was
    absent do not count for that sensor."""
    m = peaks.matrix()
    if not 0 <= sensor < SENSORS:
        raise ValueError(f"sensor must be 0..{SENSORS - 1}, got {sensor}")
    own = m[:, sensor]
    own = own[np.isfinite(own)]
    if len(own) == 0:
        raise ValueError(f"sensor I{sensor} has no peaks (absent in every knock, or no knocks)")
    mean = float(own.mean())
    std = float(own.std())
    means = _column_means(m)
    return {
        "sensor": sensor,
        "knocks": int(len(own)),
        "total_knocks": int(m.shape[0]),
        "mean": mean,
        "std": std,
        "cv": std / mean if mean else float("nan"),
        "means": means,
        "loudest": int(np.nanargmax(means)),
        "absent": peaks.always_absent(),
    }


def _absence_text(peaks: KnockPeaks) -> str:
    """Describe absent sensors and dropped knocks ('' if there is nothing)."""
    lines = []
    always = peaks.always_absent()
    if always:
        lines.append(f"absent in every knock (no rows, no peak): {_sensor_list(always)}")
    for knock, sensors in peaks.absent.items():
        some = [s for s in sensors if s not in always]
        if some:
            lines.append(f"absent in knock {knock}: {_sensor_list(some)}")
    if always or len(lines) > 0:
        lines.append("absent sensors are excluded from the statistics, not counted as 0")
    if peaks.incomplete:
        lines.append(
            "incomplete knock(s) left out (no peaks line, capture cut off): "
            + " ".join(str(k) for k in peaks.incomplete)
        )
    return "\n".join(lines)


def analyze_t07(run: Run, opts: Options) -> Analysis:
    peaks = knock_peaks(run, opts.pre_samples)
    m = peaks.matrix()
    headers = ["knock"] + [f"I{i}" for i in range(m.shape[1])] + ["max at"]
    rows = [
        [k]
        + [_fmt(float(v), ".0f", "-") for v in a]
        + [f"I{int(np.nanargmax(a))}" if np.isfinite(a).any() else "-"]
        for k, a in peaks.peaks.items()
    ]
    text = f"{run.name}: peak dynamic acceleration per sensor [mg], {len(rows)} knock(s)\n"
    text += table(headers, rows) if rows else "(no complete knocks)"
    notes = _absence_text(peaks)
    if notes:
        text += "\n" + notes
    data: dict = {"peaks": peaks.peaks, "absent": peaks.absent, "incomplete": peaks.incomplete}
    if opts.mode == "gain":
        if opts.sensor is None:
            raise ValueError("--mode gain needs --sensor K")
        g = gain_stats(peaks, opts.sensor)
        data["gain"] = g
        text += (
            f"\n\n{g['knocks']} knocks near sensor I{g['sensor']}: "
            f"A_{g['sensor']} mean {g['mean']:.1f} mg, std {g['std']:.1f} mg, "
            f"CV {100 * g['cv']:.1f} %"
        )
        if g["knocks"] != g["total_knocks"]:
            text += f"\n  note: I{g['sensor']} was absent in {g['total_knocks'] - g['knocks']} knock(s)"
        if g["knocks"] != 20:
            text += f"\n  note: T7 asks for 20 knocks per sensor, this file has {g['knocks']}"
        if g["loudest"] != g["sensor"]:
            text += (
                f"\n  WARNING: the largest mean response is on I{g['loudest']}, "
                f"not I{g['sensor']}: wrong --sensor, wrong knock position, or swapped channels?"
            )
        text += "\n  mean response of the present sensors [mg]: " + " ".join(
            f"I{i}={v:.0f}" for i, v in enumerate(g["means"]) if math.isfinite(v)
        )
    return Analysis(text, data, lambda p, show: plot_t07(m, opts.sensor, p, show))


def solve_gains(responses: Sequence[float] | np.ndarray) -> np.ndarray:
    """Gains c_i that equalise the responses R_i, normalised to mean 1.

    R_i is the mean peak of sensor i for knocks next to sensor i. After
    calibration c_i * R_i is the same for every sensor.
    """
    r = np.asarray(responses, dtype=float)
    if np.any(~np.isfinite(r)) or np.any(r <= 0):
        raise ValueError("every response must be positive and finite")
    c = 1.0 / r
    return c / c.mean()


#: Where the gains of gain-solve go in the firmware.
GAINS_FILE = "firmware/knock-app/src/config.rs"


def gains_rust_const(gains: Sequence[float] | np.ndarray) -> str:
    """The gains as the Rust line the firmware reads them from, three
    decimals: `pub const GAINS: [f32; 9] = [1.000, 0.987, ...];`."""
    values = [float(g) for g in gains]
    if len(values) != SENSORS or not all(math.isfinite(v) for v in values):
        raise ValueError(f"expected {SENSORS} finite gains")
    return f"pub const GAINS: [f32; {SENSORS}] = [" + ", ".join(f"{v:.3f}" for v in values) + "];"


def symmetry_report(values: np.ndarray, label: str) -> tuple[str, dict]:
    """Ratios of the pairs that must be equal by symmetry, and corner spread."""
    lines = []
    data: dict = {}
    for a, b in SYMMETRY_PAIRS:
        ratio = float(values[a] / values[b])
        data[f"I{a}/I{b}"] = ratio
        lines.append(f"  {label} I{a}/I{b} = {ratio:.3f}")
    corners = values[list(CORNERS)]
    # NaN (a sensor absent in every knock) propagates: no verdict without it.
    spread = float((corners.max() - corners.min()) / corners.mean())
    data["corner_spread"] = spread
    lines.append(
        f"  {label} corners {'/'.join(f'I{k}' for k in CORNERS)} = "
        + " ".join(f"{v:.3f}" for v in corners)
        + f"  spread (max-min)/mean = {100 * spread:.1f} %"
    )
    return "\n".join(lines), data


def analyze_gain_solve(
    runs: Sequence[Run], opts: Options, center: Run | None = None
) -> Analysis:
    """Combine nine "knocks near sensor k" runs (in sensor order) into gains."""
    if len(runs) != SENSORS:
        raise ValueError(f"gain-solve needs {SENSORS} files (sensor 0..8 in order), got {len(runs)}")
    stats = [gain_stats(knock_peaks(run, opts.pre_samples), k) for k, run in enumerate(runs)]
    responses = np.array([s["mean"] for s in stats])
    gains = solve_gains(responses)
    rows = [
        [f"I{k}", s["knocks"], f"{s['mean']:.1f}", f"{100 * s['cv']:.1f}", f"{g:.3f}",
         "" if s["loudest"] == k else f"loudest is I{s['loudest']}!"]
        for k, (s, g) in enumerate(zip(stats, gains))
    ]
    raw_spread = float((responses.max() - responses.min()) / responses.mean())
    text = "gain-solve: file k = knocks near sensor k\n"
    text += table(["sensor", "knocks", "R_i [mg]", "CV [%]", "c_i", "note"], rows)
    text += (
        f"\nspread of the uncalibrated responses (max-min)/mean = {100 * raw_spread:.1f} %"
        f"\nlargest knock-to-knock CV = {100 * max(s['cv'] for s in stats):.1f} % "
        "(the calibration cannot be better than the repeatability of the knocks)"
        "\nc_i * R_i is equal for all sensors by construction; the T7 criterion "
        "(spread < 10 % after calibration) is checked on centre knocks (--center)."
    )
    sym_text, sym = symmetry_report(gains, "gain")
    text += "\nsymmetry of the gains themselves (1.000 = equal sensitivity):\n" + sym_text
    data = {"gains": gains, "responses": responses, "raw_spread": raw_spread, "gain_symmetry": sym}
    if center is not None:
        center_peaks = knock_peaks(center, opts.pre_samples)
        m = center_peaks.matrix()
        calibrated = _column_means(m) * gains
        c_text, c_sym = symmetry_report(calibrated, "calibrated centre response")
        ok = (
            all(abs(c_sym[f"I{a}/I{b}"] - 1) < 0.10 for a, b in SYMMETRY_PAIRS)
            and c_sym["corner_spread"] < 0.10
        )
        text += (
            f"\ncentre knocks ({m.shape[0]}) after calibration:\n{c_text}\n"
            f"  T7 (spread < 10 %): {'PASS' if ok else 'FAIL'}"
        )
        if center_peaks.always_absent():
            text += (
                f"\n  sensors absent in the centre file: {_sensor_list(center_peaks.always_absent())}"
                " (their ratios show as nan and cannot pass)"
            )
        data["center_symmetry"] = c_sym
        data["center_pass"] = ok
    # Last, so that it is easy to find and copy: a Rust comment and the line.
    data["gains_line"] = gains_rust_const(gains)
    text += f"\n\n// paste into {GAINS_FILE}:\n{data['gains_line']}"
    return Analysis(text, data, lambda p, show: plot_gains(gains, p, show))


# --------------------------------------------------------------------------
# t09_piezo_dc / t10_piezo_time
# --------------------------------------------------------------------------


@dataclass
class PiezoKnock:
    knock: int
    t_us: np.ndarray  # (n,)
    counts: np.ndarray  # (n, 4)

    @property
    def pre(self) -> int:
        """Number of samples before the trigger (t < 0)."""
        n = int((self.t_us < 0).sum())
        return n if n > 0 else max(1, len(self.t_us) // 10)

    def baseline(self) -> np.ndarray:
        return self.counts[: self.pre].mean(axis=0)

    def peak_dev(self) -> np.ndarray:
        return np.abs(self.counts - self.baseline()).max(axis=0)


def piezo_knocks(run: Run) -> list[PiezoKnock]:
    if not run.has_columns(PIEZO_COLUMNS):
        raise ValueError(f"{run.name}: expected columns {','.join(PIEZO_COLUMNS)}")
    ci = [run.columns.index(c) for c in PIEZO_COLUMNS]
    knocks = []
    for knock, rows in split_knocks(run).items():
        rows = rows[np.argsort(rows[:, ci[1]], kind="stable")]
        knocks.append(PiezoKnock(knock, rows[:, ci[2]], rows[:, ci[3:]]))
    return knocks


def first_run(
    samples: np.ndarray, baseline: float, threshold: float, run: int = ONSET_RUN, start: int = 0
) -> int | None:
    """Index of the first sample of the first run of `run` consecutive samples,
    at or after `start`, that all deviate from `baseline` by more than
    `threshold` on the same side; None if there is none. A run cut short by
    the end of the data does not count. Same rule as the firmware
    (`knock_drivers::piezo::first_run`)."""
    dev = np.asarray(samples, dtype=float) - baseline
    side = np.where(dev > threshold, 1, np.where(dev < -threshold, -1, 0))
    run = max(run, 1)
    length = 0
    for i in range(max(start, 0), len(side)):
        if side[i] == 0:
            length = 0
            continue
        length = length + 1 if length and side[i] == side[i - 1] else 1
        if length >= run:
            return i + 1 - length
    return None


def baseline_stats(baseline: np.ndarray) -> tuple[float, float]:
    """Mean and standard deviation of a baseline without its one-sample
    spikes: samples more than `SPIKE_COUNTS` from the plain mean whose
    neighbours within the baseline are not. (One spike of 64 counts among 100
    samples of 1 count RMS would raise an 8 sigma threshold from 8 to 52
    counts.) Same rule as the firmware."""
    base = np.asarray(baseline, dtype=float)
    beyond = np.abs(base - base.mean()) > SPIKE_COUNTS
    neighbour = np.zeros(len(base), dtype=bool)
    neighbour[1:] |= beyond[:-1]
    neighbour[:-1] |= beyond[1:]
    keep = ~(beyond & ~neighbour)
    if not keep.any():
        return float(base.mean()), 0.0
    return float(base[keep].mean()), float(base[keep].std())


def onset_baseline_len(pre: int, guard: int = ONSET_GUARD_SAMPLES) -> int:
    """Samples at the start of a window with `pre` pre-trigger samples that
    are the baseline of the onset rule: the pre-trigger part without its last
    `guard` samples, but never less than half of it (100 -> 50, 30 -> 15,
    1 -> 1). The onset search starts where the baseline ends, so an onset can
    lie up to `guard` samples before the trigger. Same rule as the firmware
    (`knock_drivers::piezo::onset_baseline_len`)."""
    pre = max(int(pre), 0)
    return pre - min(max(int(guard), 0), pre // 2)


def onset_position(
    samples: np.ndarray, baseline_len: int, k_sigma: float, min_threshold: float
) -> float:
    """Fractional sample index of the onset: the first sample after the
    baseline that begins `ONSET_RUN` consecutive samples beyond
    max(k*sigma, min) from the baseline mean, on the same side; linearly
    interpolated; NaN if none. One-sample spikes are neither an onset nor
    part of the baseline's sigma. Same rule as the firmware
    (`knock_drivers::piezo::onset`).

    The baseline is `samples[:baseline_len]` and the search starts at
    `baseline_len`. For a window with `pre` pre-trigger samples pass
    `onset_baseline_len(pre)`, not `pre`: on the channel that triggered, the
    onset lies before the trigger, and with `baseline_len = pre` its first
    samples would raise sigma and the onset could not be earlier than the
    trigger. A signal that needs longer than the guard from the onset level
    to the trigger level is not covered: its first samples are in the
    baseline again, raise sigma, and the onset is found late or not at all."""
    if baseline_len <= 0 or baseline_len >= len(samples):
        return float("nan")
    mean, sigma = baseline_stats(samples[:baseline_len])
    threshold = max(k_sigma * sigma, min_threshold)
    i = first_run(samples, mean, threshold, ONSET_RUN, baseline_len)
    if i is None:
        return float("nan")
    before, after = abs(float(samples[i - 1]) - mean), abs(float(samples[i]) - mean)
    fraction = (threshold - before) / (after - before) if before < threshold else 1.0
    return i - 1 + fraction


def _step_us(knock: PiezoKnock) -> float:
    return float(np.median(np.diff(knock.t_us))) if len(knock.t_us) > 1 else 10.0


def host_onsets_us(knock: PiezoKnock, skew_us: float = PIEZO_SKEW_US) -> np.ndarray:
    """Onset time per channel in microseconds relative to the trigger, with
    the scan skew applied (channel k is sampled k*skew after channel 0).
    Baseline and search start leave out the guard before the trigger
    (`onset_baseline_len`), so the time of the channel that triggered is
    normally negative."""
    baseline_len = onset_baseline_len(knock.pre)
    step = _step_us(knock)
    out = np.full(4, np.nan)
    for ch in range(4):
        pos = onset_position(knock.counts[:, ch], baseline_len, ONSET_K_SIGMA, ONSET_MIN_COUNTS)
        if not math.isnan(pos):
            out[ch] = float(knock.t_us[0]) + pos * step + ch * skew_us
    return out


def estimate_v_eff(onsets_us: np.ndarray, pos_cm: tuple[float, float]) -> dict:
    """Effective wave speed from the arrival times of one knock at a known
    position: least-squares line t_i = t0 + d_i / v over the four piezos."""
    d = np.linalg.norm(PIEZO_POS_CM - np.asarray(pos_cm, dtype=float), axis=1)
    ok = np.isfinite(onsets_us)
    result = {"distances_cm": d, "v_m_s": float("nan"), "reason": ""}
    if ok.sum() < 3:
        result["reason"] = "fewer than 3 onsets"
        return result
    if np.ptp(d[ok]) < 0.5:
        result["reason"] = "all piezos (nearly) equidistant: speed not observable here"
        return result
    slope, intercept = np.polyfit(d[ok], onsets_us[ok], 1)  # us per cm
    if slope <= 0:
        result["reason"] = "arrival order contradicts the distances"
        return result
    resid = onsets_us[ok] - (slope * d[ok] + intercept)
    result["v_m_s"] = 1e4 / slope  # cm/us -> m/s
    result["residual_us"] = float(np.sqrt(np.mean(resid**2)))
    return result


def analyze_piezo(run: Run, opts: Options) -> Analysis:
    knocks = piezo_knocks(run)
    meta = run.meta()
    skew_us = meta.get("skew_ns", PIEZO_SKEW_US * 1000) / 1000
    decim = int(meta.get("decim", 1))
    text = f"{run.name}: {len(knocks)} knock(s)"
    if decim > 1:
        text += f", decimated by {decim} with peak hold"
    rows = []
    for k in knocks:
        base, peak = k.baseline(), k.peak_dev()
        rails = [(k.counts[:, c].min() <= 0) or (k.counts[:, c].max() >= 4095) for c in range(4)]
        rows.append(
            [k.knock, len(k.t_us)]
            + [f"{b:.0f}" for b in base]
            + [f"{p:.0f}" + ("*" if r else "") for p, r in zip(peak, rails)]
        )
    text += "\n" + table(
        ["knock", "rows"] + [f"base{c}" for c in range(4)] + [f"peak{c}" for c in range(4)], rows
    )
    text += "\n(counts; peak = largest deviation from the pre-trigger mean; * = a sample on an ADC rail)"
    if decim == 1:
        text += (
            "\n(peaks are raw samples: the inputs carry one-sample spikes of up to about 64 counts,"
            " so a peak of that size on a quiet channel can be a spike)"
        )
    data: dict = {"knocks": knocks}
    onsets: dict[int, np.ndarray] = {}

    if run.name.startswith("t10") or opts.known_pos is not None:
        fw = run.knock_notes("onsets_us")
        ring = run.knock_notes("ringdown_us")
        if decim == 1:
            orows = []
            for k in knocks:
                source = "fw" if k.knock in fw and len(fw[k.knock]) == 4 else "host"
                t = np.asarray(fw[k.knock]) if source == "fw" else host_onsets_us(k, skew_us)
                onsets[k.knock] = t
                if np.isfinite(t).any():
                    first = int(np.nanargmin(t))
                    dt = t - t[first]
                    order = " ".join(f"P{c}" for c in np.argsort(t) if np.isfinite(t[c]))
                else:
                    dt, order = t, "-"
                orows.append(
                    [k.knock, source]
                    + [_fmt(float(v), ".1f") for v in t]
                    + [_fmt(float(v), ".1f") for v in dt]
                    + [order]
                )
            text += "\n\nonset times [us] relative to the trigger, and relative to the earliest channel\n"
            text += table(
                ["knock", "src"] + [f"t{c}" for c in range(4)] + [f"dt{c}" for c in range(4)] + ["order"],
                orows,
            )
            text += (
                "\n(negative = before the trigger: normal for the first channel, which passes the onset level"
                " before the trigger level)"
            )
            data["onsets_us"] = onsets
        if ring:
            rrows = [[k] + [_fmt(float(v) / 1000, ".1f") for v in vals] for k, vals in ring.items()]
            finite = [v for vals in ring.values() for v in vals if math.isfinite(v)]
            text += "\n\nring-down [ms] per channel (nan = never above threshold, inf = still ringing)\n"
            text += table(["knock"] + [f"ch{c}" for c in range(4)], rrows)
            if finite:
                text += f"\nlongest ring-down {max(finite) / 1000:.1f} ms: refractory period must be longer"
            data["ringdown_us"] = ring

    if opts.known_pos is not None and onsets:
        estimates = {k: estimate_v_eff(t, opts.known_pos) for k, t in onsets.items()}
        speeds = [e["v_m_s"] for e in estimates.values() if math.isfinite(e["v_m_s"])]
        d = next(iter(estimates.values()))["distances_cm"]
        text += (
            f"\n\nv_eff for knocks at ({opts.known_pos[0]:g}, {opts.known_pos[1]:g}) cm; "
            "distances to P0..P3 [cm]: " + " ".join(f"{x:.2f}" for x in d)
        )
        for k, e in estimates.items():
            if math.isfinite(e["v_m_s"]):
                text += f"\n  knock {k}: {e['v_m_s']:.0f} m/s (fit residual {e['residual_us']:.1f} us)"
            else:
                text += f"\n  knock {k}: no estimate ({e['reason']})"
        if speeds:
            text += f"\n  median v_eff = {float(np.median(speeds)):.0f} m/s over {len(speeds)} knock(s)"
            data["v_eff_m_s"] = float(np.median(speeds))
        else:
            spread = [float(np.nanmax(t) - np.nanmin(t)) for t in onsets.values() if np.isfinite(t).any()]
            if spread:
                text += (
                    f"\n  arrival spread (latest - earliest): median {float(np.median(spread)):.1f} us "
                    "(expected near 0 for a centre knock)"
                )
        data["v_estimates"] = estimates

    def plot(csv_path: Path, show: bool) -> list[Path]:
        return plot_piezo(run.name, knocks, onsets, csv_path, show, opts.max_plots)

    return Analysis(text, data, plot)


# --------------------------------------------------------------------------
# Dispatch
# --------------------------------------------------------------------------


def analyze(run: Run, opts: Options) -> Analysis:
    """Pick the analysis by stream name."""
    if not run.rows and not run.comments:
        return Analysis(f"{run.name}: empty run")
    if run.name.startswith("t06"):
        return analyze_t06(run)
    if run.name.startswith("t07"):
        return analyze_t07(run, opts)
    if run.name.startswith(("t09", "t10")):
        return analyze_piezo(run, opts)
    return Analysis(
        f"{run.name}: no analysis for this stream; {len(run.rows)} rows, "
        f"columns {','.join(run.columns)}"
    )


def knock_summary(run: Run, knock: int, opts: Options) -> str:
    """One line for the live display when a knock is complete."""
    rows = split_knocks(run).get(knock)
    if rows is None:
        return f"{run.name} knock {knock}: no rows"
    if run.name.startswith("t07") and run.has_columns(T07_COLUMNS):
        single = Run(run.name, run.columns, rows.tolist(), run.comments)
        found = knock_peaks(single, opts.pre_samples)
        a = found.peaks.get(knock)
        if a is None or not np.isfinite(a).any():
            return f"{run.name} knock {knock}: {len(rows)} rows, no peaks yet"
        line = (
            f"{run.name} knock {knock}: peaks [mg] "
            + " ".join(_fmt(float(v), ".0f", "-") for v in a)
            + f"  max at I{int(np.nanargmax(a))}"
        )
        if knock in found.absent:
            line += f"  absent: {_sensor_list(found.absent[knock])}"
        return line
    if run.has_columns(PIEZO_COLUMNS):
        single = Run(run.name, run.columns, rows.tolist(), run.comments)
        k = piezo_knocks(single)[0]
        line = f"{run.name} knock {knock}: {len(k.t_us)} rows, peak dev [counts] " + " ".join(
            f"{p:.0f}" for p in k.peak_dev()
        )
        fw = run.knock_notes("onsets_us").get(knock)
        if fw and np.isfinite(fw).any():
            line += f", first P{int(np.nanargmin(fw))}"
        return line
    return f"{run.name} knock {knock}: {len(rows)} rows"


# --------------------------------------------------------------------------
# Plots (matplotlib is imported only here)
# --------------------------------------------------------------------------

# Fixed categorical order; identity is also carried by panel titles / legends.
SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100"]
INK, INK_2, MUTED = "#0b0b0b", "#52514e", "#898781"
SURFACE, GRID, AXIS = "#fcfcfb", "#e1e0d9", "#c3c2b7"


def _pyplot(show: bool):
    import matplotlib

    if not show:
        matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update(
        {
            "figure.facecolor": SURFACE,
            "axes.facecolor": SURFACE,
            "savefig.facecolor": SURFACE,
            "axes.edgecolor": AXIS,
            "axes.labelcolor": INK_2,
            "axes.titlecolor": INK,
            "text.color": INK,
            "xtick.color": MUTED,
            "ytick.color": MUTED,
            "xtick.labelcolor": INK_2,
            "ytick.labelcolor": INK_2,
            "grid.color": GRID,
            "grid.linewidth": 0.6,
            "axes.grid": True,
            "axes.axisbelow": True,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.titlesize": 10,
            "axes.titleweight": "bold",
            "axes.titlelocation": "left",
            "axes.labelsize": 9,
            "xtick.labelsize": 8,
            "ytick.labelsize": 8,
            "legend.frameon": False,
            "legend.fontsize": 8,
            "lines.linewidth": 1.4,
            "font.size": 9,
        }
    )
    return plt


def _finish(plt, fig, path: Path, show: bool) -> Path:
    fig.savefig(path, dpi=130)
    if show:
        plt.show()
    plt.close(fig)
    return path


def plot_piezo(
    name: str,
    knocks: list[PiezoKnock],
    onsets: dict[int, np.ndarray],
    csv_path: Path,
    show: bool,
    max_plots: int,
) -> list[Path]:
    """One PNG per knock: four stacked panels (one per channel, shared time
    axis), so the traces never overlap and need no colour to tell apart."""
    plt = _pyplot(show)
    paths = []
    for k in knocks[:max_plots]:
        fig, axes = plt.subplots(4, 1, sharex=True, figsize=(8, 7), layout="constrained")
        fig.suptitle(f"{name}, knock {k.knock}", x=0.02, ha="left", fontsize=11, fontweight="bold")
        t_ms = k.t_us / 1000.0
        base = k.baseline()
        t_on = onsets.get(k.knock)
        for ch, ax in enumerate(axes):
            ax.plot(t_ms, k.counts[:, ch], color=SERIES[ch])
            ax.axhline(base[ch], color=AXIS, linewidth=0.8)
            title = f"ch{ch} (P{ch})   peak {k.peak_dev()[ch]:.0f} counts"
            if t_on is not None and np.isfinite(t_on[ch]):
                ax.axvline(t_on[ch] / 1000.0, color=INK_2, linewidth=0.9, linestyle="--")
                title += f"   onset {t_on[ch]:.1f} us"
            ax.set_title(title)
            ax.set_ylabel("counts")
        axes[-1].set_xlabel("time relative to the trigger [ms]  (dashed: onset)")
        paths.append(_finish(plt, fig, csv_path.with_name(f"{csv_path.stem}-knock{k.knock}.png"), show))
    return paths


def plot_t06(
    dynamic: dict[int, float], median: float | None, csv_path: Path, show: bool
) -> list[Path]:
    """Dynamic RMS of the BMI160s (one series, so no legend), median as a line."""
    if not dynamic:
        return []
    plt = _pyplot(show)
    fig, ax = plt.subplots(figsize=(8, 4), layout="constrained")
    sensors = list(dynamic)
    x = np.arange(len(sensors))
    values = [dynamic[s] for s in sensors]
    ax.bar(x, values, width=0.6, color=SERIES[0])
    for xi, v in zip(x, values):
        ax.annotate(f"{v:.2f}", (xi, v), xytext=(0, 3), textcoords="offset points", ha="center", color=INK_2, fontsize=8)
    if median is not None:
        ax.axhline(median, color=INK_2, linewidth=0.9, linestyle="--", label=f"median {median:.2f} mg")
        ax.legend(loc="lower right", bbox_to_anchor=(1.0, 1.0), borderaxespad=0.2)
    ax.set_xticks(x, [f"I{s}" for s in sensors])
    ax.grid(axis="x", visible=False)
    ax.set_ylabel("dynamic RMS [mg]")
    ax.set_title("Noise floor of the BMI160s (RMS of the dynamic magnitude)")
    return [_finish(plt, fig, csv_path.with_suffix(".png"), show)]


def plot_t07(m: np.ndarray, sensor: int | None, csv_path: Path, show: bool) -> list[Path]:
    if m.shape[0] == 0:
        return []
    plt = _pyplot(show)
    fig, ax = plt.subplots(figsize=(8, 4), layout="constrained")
    x = np.arange(m.shape[1])
    mean = _column_means(m)
    std = np.array([float(np.std(c[np.isfinite(c)])) if np.isfinite(c).any() else 0.0 for c in m.T])
    present = np.isfinite(mean)
    ax.bar(x[present], mean[present], width=0.6, color=SERIES[0], yerr=std[present], ecolor=INK_2, capsize=3)
    for xi, v in zip(x, mean):
        label, y = (f"{v:.0f}", v) if math.isfinite(v) else ("absent", 0.0)
        ax.annotate(label, (xi, y), xytext=(0, 3), textcoords="offset points", ha="center", color=INK_2, fontsize=8)
    ax.set_xticks(x, [f"I{i}" for i in x])
    ax.grid(axis="x", visible=False)
    ax.set_ylabel("peak dynamic acceleration [mg]")
    where = f" near I{sensor}" if sensor is not None else ""
    ax.set_title(f"Mean peak per sensor over {m.shape[0]} knock(s){where} (bars: std)")
    return [_finish(plt, fig, csv_path.with_suffix(".png"), show)]


def plot_gains(gains: np.ndarray, csv_path: Path, show: bool) -> list[Path]:
    plt = _pyplot(show)
    fig, ax = plt.subplots(figsize=(8, 4), layout="constrained")
    x = np.arange(len(gains))
    ax.bar(x, gains, width=0.6, color=SERIES[0])
    ax.axhline(1.0, color=AXIS, linewidth=0.8)
    for xi, v in zip(x, gains):
        ax.annotate(f"{v:.3f}", (xi, v), xytext=(0, 3), textcoords="offset points", ha="center", color=INK_2, fontsize=8)
    ax.set_xticks(x, [f"I{i}" for i in x])
    ax.grid(axis="x", visible=False)
    ax.set_ylabel("gain c_i (mean = 1)")
    ax.set_title("Calibration gains")
    return [_finish(plt, fig, csv_path.with_name("gain-solve.png"), show)]


# --------------------------------------------------------------------------
# Reporting and live session (file output, no serial port needed)
# --------------------------------------------------------------------------


def report_run(
    run: Run, opts: Options, csv_path: Path | None, plot: bool, show: bool, out=None
) -> Analysis | None:
    """Print the analysis of one run and save its plots beside `csv_path`."""
    out = out if out is not None else sys.stdout
    try:
        analysis = analyze(run, opts)
    except ValueError as err:
        print(f"analysis failed: {err}", file=out)
        return None
    print(analysis.text, file=out)
    if run.bad_lines:
        print(f"note: {run.bad_lines} malformed line(s) skipped", file=out)
    if not run.ended:
        print("note: the run has no '# end' line (interrupted or still running)", file=out)
    if plot and analysis.plot is not None and csv_path is not None and run.rows:
        for path in analysis.plot(csv_path, show):
            print(f"plot: {path}", file=out)
    return analysis


class LiveSession:
    """Turns incoming lines into files, live one-line summaries and, at the end
    of each run, the analysis. The serial loop only calls `feed_line`/`idle`."""

    def __init__(
        self,
        out_dir: Path,
        opts: Options,
        plot: bool = True,
        show: bool = False,
        out=None,
        timestamp: Callable[[], str] = lambda: time.strftime("%Y%m%d-%H%M%S"),
    ) -> None:
        self.out_dir = Path(out_dir)
        self.opts = opts
        self.plot = plot
        self.show = show
        self.out = out if out is not None else sys.stdout
        self.timestamp = timestamp
        self.parser = StreamParser()
        self.file = None
        self.path: Path | None = None
        self.pending_knock: int | None = None
        self.saved: list[Path] = []
        #: File position of the repeated header that no row has followed yet.
        self._reheader_pos: int | None = None

    def _open(self, run: Run) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        path = self.out_dir / f"{run.name}-{self.timestamp()}.csv"
        n = 1
        while path.exists():
            n += 1
            path = self.out_dir / f"{run.name}-{self.timestamp()}-{n}.csv"
        self.path = path
        self.file = open(path, "w", encoding="utf-8", newline="\n")
        self.saved.append(path)
        print(f"recording {run.name} -> {path}", file=self.out)

    def _flush_knock(self, run: Run | None) -> None:
        if run is not None and self.pending_knock is not None:
            try:
                print(knock_summary(run, self.pending_knock, self.opts), file=self.out)
            except (ValueError, IndexError) as err:
                print(f"knock {self.pending_knock}: summary failed ({err})", file=self.out)
        self.pending_knock = None

    def _close(self, run: Run) -> None:
        self._flush_knock(run)
        if self.file is not None:
            self.file.close()
            self.file = None
        report_run(run, self.opts, self.path, self.plot, self.show, self.out)
        self.path = None

    def feed_line(self, line: str) -> None:
        previous = self.parser.current
        event = self.parser.feed(line)
        run = event.run
        if run is None:
            return  # noise outside any run
        if event.kind == "header":
            if previous is not None:
                self._close(previous)  # a new stream started without '# end'
            self._open(run)
        elif event.kind == "restart":
            # The firmware started again without '# end': the header (and
            # meta line) already written belong to the new run's file.
            if previous is not None:
                if self.file is not None and self._reheader_pos is not None:
                    self.file.flush()
                    self.file.buffer.truncate(self._reheader_pos)
                self._close(previous)
            print(
                f"{run.name}: the knock numbers start again: new firmware run, new file",
                file=self.out,
            )
            self._open(run)
            for carried in event.carried:
                self.file.write(carried + "\n")
        if event.kind == "reheader":
            if self._reheader_pos is None and self.file is not None:
                self.file.flush()
                self._reheader_pos = self.file.buffer.tell()
        elif event.kind not in ("comment", "bad", "noise"):
            self._reheader_pos = None
        if event.kind != "noise" and self.file is not None:
            self.file.write(line.rstrip("\r\n") + "\n")
        if event.values is not None and "knock" in run.columns:
            cell = event.values[run.columns.index("knock")]
            if isinstance(cell, float) and int(cell) != self.pending_knock:
                self._flush_knock(run)
                self.pending_knock = int(cell)
        elif event.kind == "end":
            self._close(run)

    def idle(self) -> None:
        """Call when the line has been quiet: the current knock is complete."""
        if self.file is not None:
            self.file.flush()
        self._flush_knock(self.parser.current)

    def finish(self) -> None:
        """Call on Ctrl-C: close and analyse an unfinished run."""
        if self.parser.current is not None:
            run, self.parser.current = self.parser.current, None
            self._close(run)


# --------------------------------------------------------------------------
# Serial I/O
# --------------------------------------------------------------------------


def _open_port(port: str, baud: int, timeout: float):
    import serial  # pyserial; imported here so --replay works without a port

    return serial.Serial(port, baud, timeout=timeout)


def record(port: str, baud: int, session: LiveSession) -> None:
    """Read lines from the port until Ctrl-C."""
    print(f"listening on {port} at {baud} baud; Ctrl-C to stop", file=session.out)
    with _open_port(port, baud, 0.5) as ser:
        try:
            while True:
                raw = ser.readline()
                if not raw:
                    session.idle()
                    continue
                session.feed_line(raw.decode("utf-8", errors="replace"))
        except KeyboardInterrupt:
            print("\nstopped", file=session.out)
        finally:
            session.finish()


def echo_test(port: str, baud: int) -> None:
    """Interactive echo test for t00_board: every typed line must come back."""
    print(f"echo test on {port} at {baud} baud; type a line + Enter, Ctrl-D to quit")
    with _open_port(port, baud, 0.3) as ser:
        banner = ser.read(4096)
        if banner:
            print("received:", banner.decode("utf-8", errors="replace").strip())
        for line in sys.stdin:
            payload = line.rstrip("\n").encode("utf-8") + b"\r\n"
            ser.reset_input_buffer()
            ser.write(payload)
            ser.flush()
            got = b""
            deadline = time.monotonic() + 1.0
            while len(got) < len(payload) and time.monotonic() < deadline:
                got += ser.read(len(payload) - len(got))
            status = "OK" if got == payload else "MISMATCH"
            print(f"{status}: sent {payload!r}, received {got!r}")


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------


def _parse_pos(text: str) -> tuple[float, float]:
    try:
        x, y = (float(v) for v in text.split(","))
    except ValueError:
        raise argparse.ArgumentTypeError("expected X,Y in cm, e.g. 0,0 or -8,4")
    return x, y


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Record and analyse the knock-localization bench-test CSV streams.",
        epilog=(
            "For a position with negative x write --known-pos=-8,4 "
            "(with '=') so it is not read as an option."
        ),
    )
    p.add_argument("--port", help="serial port of the ST-LINK virtual COM port, e.g. /dev/ttyACM0")
    p.add_argument("--baud", type=int, default=DEFAULT_BAUD)
    p.add_argument("--out", type=Path, default=Path("data"), help="directory for recorded CSV files")
    p.add_argument("--echo", action="store_true", help="interactive echo test for t00_board")
    p.add_argument("--replay", type=Path, metavar="FILE", help="analyse a saved CSV instead of a port")
    p.add_argument("--no-plot", action="store_true", help="do not write PNG files")
    p.add_argument("--show", action="store_true", help="also open the plots in windows")
    p.add_argument("--mode", choices=["auto", "gain", "gain-solve"], default="auto")
    p.add_argument("--sensor", type=int, metavar="K", help="sensor the knocks were next to (--mode gain)")
    p.add_argument("--center", type=Path, metavar="FILE", help="centre-knock t07 file for the symmetry check (gain-solve)")
    p.add_argument("--known-pos", type=_parse_pos, metavar="X,Y", help="knock position in cm for the v_eff estimate (t10)")
    p.add_argument("--pre-samples", type=int, default=4, help="pre-trigger samples per sensor in a t07 window (default 4 = 10 ms at 400 Hz)")
    p.add_argument("--max-plots", type=int, default=12, help="at most this many per-knock waveform plots per run")
    p.add_argument("files", nargs="*", type=Path, help="nine t07 files, sensor 0..8 in order (--mode gain-solve)")
    return p


def _load_single(path: Path) -> Run:
    runs = [r for r in parse_file(path) if r.rows or r.comments]
    if not runs:
        raise ValueError(f"{path}: no stream header found (expected '# <bin>,<columns>')")
    return runs[0]


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    opts = Options(args.mode, args.sensor, args.known_pos, args.pre_samples, args.max_plots)
    plot = not args.no_plot

    try:
        if args.mode == "gain-solve":
            if not args.files:
                raise ValueError("--mode gain-solve needs nine t07 files (sensor 0..8 in order)")
            runs = [_load_single(f) for f in args.files]
            center = _load_single(args.center) if args.center else None
            analysis = analyze_gain_solve(runs, opts, center)
            print(analysis.text)
            if plot and analysis.plot is not None:
                for path in analysis.plot(args.files[0], args.show):
                    print(f"plot: {path}")
            return 0
        if args.files:
            raise ValueError("positional files are only used with --mode gain-solve")
        if args.replay:
            runs = parse_file(args.replay)
            if not runs:
                raise ValueError(f"{args.replay}: no stream header found (expected '# <bin>,<columns>')")
            ok = True
            for i, run in enumerate(runs):
                target = args.replay if len(runs) == 1 else args.replay.with_name(f"{args.replay.stem}-run{i + 1}.csv")
                ok = report_run(run, opts, target, plot, args.show) is not None and ok
            return 0 if ok else 1
        if not args.port:
            raise ValueError("give --port, or --replay FILE, or --mode gain-solve FILES")
        if args.echo:
            echo_test(args.port, args.baud)
            return 0
        record(args.port, args.baud, LiveSession(args.out, opts, plot, args.show))
        return 0
    except (ValueError, OSError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
