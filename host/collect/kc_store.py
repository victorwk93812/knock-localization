"""The files of a collection session (dataset format, version 1).

One directory per session, `data/collect/<YYYYMMDD-HHMMSS>_<set>/`:

- `raw.log`       every received line with its host time, in the format of
                  `host/live` (`seconds<TAB>source<TAB>line`; `##` remarks).
- `labels.jsonl`  the label journal: one JSON object per line, appended and
                  flushed to the disk as things happen (which knock of the log
                  got which label, what was undone, skipped, ignored).
- `session.json`  who, what, where: settings, points, order, counts.
- `knocks.npz`    the arrays (see `NPZ_KEYS`), rewritten whenever the target
                  changes and on quit.

`raw.log` and `labels.jsonl` are written first and are enough to build
`knocks.npz` again (`rebuild`); a crash loses at most the knock in progress.
A knock is found again in the log by the index of its `K:` line among the
log's entries (`log_line`): the firmware's knock number starts again from 1
when the board restarts, so it does not identify a knock.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np

import kc_paths  # noqa: F401
import sources

import kc_protocol as kp

FORMAT_VERSION = 1
RAW_LOG = "raw.log"
JOURNAL = "labels.jsonl"
SESSION = "session.json"
NPZ = "knocks.npz"

ACCEPTED = "accepted"
DAMAGED = "damaged"

#: Key -> (dtype, trailing shape; S = imu samples, W = piezo samples).
NPZ_KEYS = {
    "xy_cm": ("float32", (2,)),
    "point_id": ("int16", ()),
    "knock_n": ("int32", ()),
    "t_ms": ("int64", ()),
    "src": ("<U2", ()),
    "imu_mg": ("float32", (kp.SENSORS, "S", 3)),
    "imu_t_us": ("float32", (kp.SENSORS, "S")),
    "piezo": ("int16", ("W", kp.PIEZOS)),
    "flags": ("<U64", ()),
    "accepted": ("bool", ()),
    "host_time": ("float64", ()),
}
NPZ_SCALARS = {
    "imu_pre": "int32", "imu_post": "int32", "piezo_pre": "int32", "piezo_post": "int32",
    "imu_hz": "float64", "piezo_hz": "float64", "format_version": "int32",
}  # fmt: skip


def session_dir_name(set_name: str, when: float | None = None) -> str:
    return f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(when))}_{set_name}"


def new_session_dir(root: Path | str, set_name: str, when: float | None = None) -> Path:
    """Create `<root>/<date-time>_<set>`; never an existing one."""
    root = Path(root)
    base = session_dir_name(set_name, when)
    path = root / base
    n = 1
    while path.exists():
        n += 1
        path = root / f"{base}-{n}"
    path.mkdir(parents=True)
    return path


def _ends_with_newline(path: Path) -> bool:
    size = path.stat().st_size
    if size == 0:
        return True
    with open(path, "rb") as fh:
        fh.seek(size - 1)
        return fh.read(1) == b"\n"


def write_json(path: Path, data: dict) -> None:
    """Write the file in one step: the old one stays until the new is whole."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


# --------------------------------------------------------------------------
# raw.log
# --------------------------------------------------------------------------


class RawLog:
    """Appends every received line, with its host time, to `raw.log`; the
    file is read back with `sources.load_log`. Unlike `sources.LineLog` it
    can continue a file (a resumed session): the times go on after the last
    one, and the index of the next entry is the number of entries there."""

    def __init__(self, path: Path | str, t0: float, started: str | None = None, program: str = "knock_collect.py") -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        started = started or time.strftime("%Y-%m-%d %H:%M:%S")
        old = sources.load_log(self.path) if self.path.exists() else []
        self.lines = len(old)
        self._t0 = t0
        self._offset = old[-1].t + 1.0 if old else 0.0
        fresh = not self.path.exists() or self.path.stat().st_size == 0
        tail = "" if fresh or _ends_with_newline(self.path) else "\n"
        self._file = open(self.path, "a", encoding="utf-8", newline="\n", buffering=1)
        if fresh:
            self._file.write(f"{sources.REMARK} host log of {program}, started {started}\n")
            self._file.write(f"{sources.REMARK} columns: seconds since the start, source, line (tab-separated)\n")
        else:
            self._file.write(f"{tail}{sources.REMARK} continued {started}\n")

    def write(self, line: sources.Line) -> int:
        """Log the line; returns its index among the entries of the file."""
        index = self.lines
        text = line.text.replace("\n", " ").replace("\r", " ")
        self._file.write(sources.format_entry(self._offset + max(0.0, line.t - self._t0), line.source, text) + "\n")
        self.lines += 1
        return index

    def close(self) -> None:
        if not self._file.closed:
            self._file.close()


# --------------------------------------------------------------------------
# The label journal
# --------------------------------------------------------------------------


class Journal:
    """`labels.jsonl`: appended, flushed and synced entry by entry."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        tail = "" if not self.path.exists() or _ends_with_newline(self.path) else "\n"
        self._file = open(self.path, "a", encoding="utf-8", newline="\n")
        if tail:  # a crash in the middle of an entry: start on a new line
            self._file.write(tail)

    def append(self, entry: dict) -> None:
        self._file.write(json.dumps(entry, allow_nan=False, separators=(",", ":")) + "\n")
        self._file.flush()
        try:
            os.fsync(self._file.fileno())
        except OSError:
            pass

    def close(self) -> None:
        if not self._file.closed:
            self._file.close()


def read_journal(path: Path | str) -> list[dict]:
    """The entries of a journal. A line that is not a JSON object (the last
    one after a crash) is left out."""
    path = Path(path)
    if not path.exists():
        return []
    entries = []
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            try:
                entry = json.loads(raw)
            except ValueError:
                continue
            if isinstance(entry, dict) and isinstance(entry.get("ev"), str):
                entries.append(entry)
    return entries


@dataclass
class Label:
    """What the journal says about one knock that was taken for the session."""

    log_line: int
    knock_n: int | None
    visit: int  # index into the plan
    point: int  # index into the point list
    x_cm: float
    y_cm: float
    host_time: float  # epoch seconds at the knock's first line
    status: str  # ACCEPTED or DAMAGED
    stored: bool  # the arrays could be filled
    reason: str = ""
    undone: bool = False

    @property
    def accepted(self) -> bool:
        return self.status == ACCEPTED and not self.undone

    def entry(self) -> dict:
        return {
            "ev": "knock", "log_line": self.log_line, "knock_n": self.knock_n, "visit": self.visit,
            "point": self.point, "x_cm": self.x_cm, "y_cm": self.y_cm, "host_time": self.host_time,
            "status": self.status, "stored": self.stored, "reason": self.reason,
        }  # fmt: skip


@dataclass
class JournalState:
    labels: list[Label] = field(default_factory=list)
    skipped: set[int] = field(default_factory=set)  # visits
    ignored: int = 0


def replay_journal(entries: Iterable[dict]) -> JournalState:
    """The state the journal describes. Entries it does not understand are
    passed over, so a journal is never a reason to lose a session."""
    state = JournalState()
    by_line: dict[int, Label] = {}
    for e in entries:
        try:
            ev = e["ev"]
            if ev == "knock":
                label = Label(
                    int(e["log_line"]), None if e.get("knock_n") is None else int(e["knock_n"]), int(e["visit"]),
                    int(e["point"]), float(e["x_cm"]), float(e["y_cm"]), float(e["host_time"]),
                    ACCEPTED if e["status"] == ACCEPTED else DAMAGED, bool(e.get("stored")), str(e.get("reason", "")),
                )  # fmt: skip
                state.labels.append(label)
                by_line[label.log_line] = label
            elif ev == "undo":
                by_line[int(e["log_line"])].undone = True
            elif ev == "skip":
                state.skipped.update(int(v) for v in e["visits"])
            elif ev == "ignored":
                state.ignored += 1
        except (KeyError, TypeError, ValueError):
            continue
    return state


# --------------------------------------------------------------------------
# knocks.npz
# --------------------------------------------------------------------------


@dataclass
class StoredKnock:
    label: Label
    n: int
    t_ms: int
    src: str
    flags: str
    imu_mg: np.ndarray  # (9, S, 3) float32
    imu_t_us: np.ndarray  # (9, S) float32
    piezo: np.ndarray  # (W, 4) int16


def storable(knock: kp.RawKnock, sizes: tuple[int, int, int, int] | None) -> bool:
    """Can the knock go into the session's arrays? Its windows must be
    complete enough (`RawKnock.fillable`) and of the session's sizes."""
    return knock.fillable and knock.settings is not None and knock.settings.sizes() == sizes


def stored_knock(knock: kp.RawKnock, label: Label) -> StoredKnock:
    arrays = knock.arrays()
    assert arrays is not None and knock.n is not None and knock.src is not None and knock.t_ms is not None
    return StoredKnock(label, knock.n, knock.t_ms, knock.src, knock.flags, *arrays)


def dataset_arrays(stored: Sequence[StoredKnock], settings: kp.Settings) -> dict[str, np.ndarray]:
    """The arrays of `knocks.npz`, with exactly the keys, shapes and dtypes
    of the format."""
    n, s, w = len(stored), settings.imu_samples, settings.piezo_samples
    out: dict[str, np.ndarray] = {
        "xy_cm": np.array([(k.label.x_cm, k.label.y_cm) for k in stored], dtype=np.float32).reshape(n, 2),
        "point_id": np.array([k.label.point for k in stored], dtype=np.int16),
        "knock_n": np.array([k.n for k in stored], dtype=np.int32),
        "t_ms": np.array([k.t_ms for k in stored], dtype=np.int64),
        "src": np.array([k.src for k in stored], dtype="<U2"),
        "imu_mg": np.empty((n, kp.SENSORS, s, 3), dtype=np.float32),
        "imu_t_us": np.empty((n, kp.SENSORS, s), dtype=np.float32),
        "piezo": np.empty((n, w, kp.PIEZOS), dtype=np.int16),
        "flags": np.array([k.flags for k in stored], dtype="<U64"),
        "accepted": np.array([k.label.accepted for k in stored], dtype=np.bool_),
        "host_time": np.array([k.label.host_time for k in stored], dtype=np.float64),
    }
    for i, k in enumerate(stored):
        out["imu_mg"][i] = k.imu_mg
        out["imu_t_us"][i] = k.imu_t_us
        out["piezo"][i] = k.piezo
    out.update(
        imu_pre=np.array(settings.imu_pre, dtype=np.int32),
        imu_post=np.array(settings.imu_post, dtype=np.int32),
        piezo_pre=np.array(settings.piezo_pre, dtype=np.int32),
        piezo_post=np.array(settings.piezo_post, dtype=np.int32),
        imu_hz=np.array(settings.imu_hz, dtype=np.float64),
        piezo_hz=np.array(settings.piezo_hz, dtype=np.float64),
        format_version=np.array(FORMAT_VERSION, dtype=np.int32),
    )
    return out


def write_npz(path: Path, stored: Sequence[StoredKnock], settings: kp.Settings) -> None:
    """Write `knocks.npz` in one step (a temporary file, then a rename)."""
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as fh:
        np.savez_compressed(fh, **dataset_arrays(stored, settings))
    os.replace(tmp, path)


# --------------------------------------------------------------------------
# Rebuild
# --------------------------------------------------------------------------


@dataclass
class Rebuilt:
    settings: kp.Settings | None  # the session's: the first settings line of the log
    journal: JournalState
    stored: list[StoredKnock]
    log_lines: int
    bad_lines: int
    knocks_in_log: int
    unmatched: int  # labels marked "stored" whose knock the log cannot fill


def read_knocks(entries: Sequence[sources.LogEntry]) -> tuple[dict[int, kp.RawKnock], kp.Settings | None, kp.KnockAssembler]:
    """All knocks of a log, by the index of their first line, and the first
    settings line."""
    assembler = kp.KnockAssembler()
    first: kp.Settings | None = None
    knocks: dict[int, kp.RawKnock] = {}
    for index, entry in enumerate(entries):
        for knock in assembler.feed(kp.parse_line(entry.text), index, entry.t):
            knocks[knock.log_line] = knock
        if first is None:
            first = assembler.settings
    for knock in assembler.finish():
        knocks[knock.log_line] = knock
    return knocks, first, assembler


def load_session_state(directory: Path | str) -> Rebuilt:
    """Read `raw.log` and `labels.jsonl` and put the dataset together again.
    Nothing is written."""
    directory = Path(directory)
    entries = sources.load_log(directory / RAW_LOG)
    knocks, settings, assembler = read_knocks(entries)
    journal = replay_journal(read_journal(directory / JOURNAL))
    sizes = settings.sizes() if settings is not None else None
    stored, unmatched = [], 0
    for label in journal.labels:
        if not label.stored:
            continue
        knock = knocks.get(label.log_line)
        if knock is None or not storable(knock, sizes):
            unmatched += 1
            continue
        if knock.damaged and label.status == ACCEPTED:  # cannot happen with an intact journal
            label.status, label.reason = DAMAGED, "; ".join(knock.problems)
        stored.append(stored_knock(knock, label))
    return Rebuilt(settings, journal, stored, len(entries), assembler.bad_lines, len(knocks), unmatched)


def counts(labels: Sequence[Label], n_points: int | None = None) -> dict:
    """Numbers for `session.json` and the summary."""
    out = {
        "knocks": len(labels),
        "stored": sum(1 for k in labels if k.stored),
        "accepted": sum(1 for k in labels if k.accepted),
        "rejected": sum(1 for k in labels if k.status == ACCEPTED and k.undone),
        "damaged": sum(1 for k in labels if k.status == DAMAGED),
    }
    if n_points is not None:
        per = [0] * n_points
        for k in labels:
            if k.accepted and 0 <= k.point < n_points:
                per[k.point] += 1
        out["accepted_per_point"] = per
    return out


def rebuild(directory: Path | str) -> Rebuilt:
    """Build `knocks.npz` again from `raw.log` and `labels.jsonl`, and bring
    the counts in `session.json` up to date if that file is there."""
    directory = Path(directory)
    state = load_session_state(directory)
    if state.settings is None:
        raise ValueError(f"{directory / RAW_LOG}: no settings line, so the window sizes are unknown")
    write_npz(directory / NPZ, state.stored, state.settings)
    session_path = directory / SESSION
    if session_path.exists():
        try:
            session = json.loads(session_path.read_text(encoding="utf-8"))
        except ValueError:
            session = None
        if isinstance(session, dict):
            points = session.get("points")
            session["counts"] = counts(state.journal.labels, len(points) if isinstance(points, list) else None)
            session.setdefault("settings", state.settings.as_dict())
            write_json(session_path, session)
    return state
