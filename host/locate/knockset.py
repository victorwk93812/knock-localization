"""Loader for recorded knock sessions, dataset format version 1.

One directory per session:

    session.json   format_version, settings, set, person, tool, force, note,
                   the point list
    knocks.npz     the arrays listed in `ARRAYS`, plus the 0-d arrays in
                   `SCALARS`

`load` reads one or more session directories and returns one `KnockSet`: the
arrays concatenated, with each knock's session, person, tool, force and set
attached. Only knocks with `accepted` True are kept unless asked otherwise.

Nothing here opens a serial port; the recorder (`host/collect`) writes the
files, this module only reads them.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np

FORMAT_VERSION = 1
SESSION_FILE = "session.json"
KNOCKS_FILE = "knocks.npz"

#: Per-knock arrays of knocks.npz: name -> (shape after N, dtype kind).
#: S and W are free; 9 sensors, 3 axes and 4 piezo channels are fixed.
ARRAYS = {
    "xy_cm": ((2,), "f"),
    "point_id": ((), "i"),
    "knock_n": ((), "i"),
    "t_ms": ((), "i"),
    "src": ((), "U"),
    "imu_mg": ((9, "S", 3), "f"),
    "imu_t_us": ((9, "S"), "f"),
    "piezo": (("W", 4), "i"),
    "flags": ((), "U"),
    "accepted": ((), "b"),
    "host_time": ((), "f"),
}
#: 0-d arrays of knocks.npz.
SCALARS = ("imu_pre", "imu_post", "piezo_pre", "piezo_post", "imu_hz", "piezo_hz", "format_version")

#: Session fields attached to every knock (text; "" when session.json lacks one).
SESSION_TAGS = ("set", "person", "tool", "force")

#: Two labels closer than this are the same knock point (leave-points-out
#: groups by label position, because `point_id` is an index into its own
#: session's point list and need not mean the same point in another session).
POINT_ROUND_CM = 0.1


#: A serial port as the recorder writes it to `source`: /dev/ttyACM0, COM5.
#: `locate live-eval` leaves the directory out (ttyACM0).
_SERIAL_PORT = re.compile(r"(/dev/)?(tty(ACM|USB|AMA|S)\d+|cu\.\S+)|/dev/serial/\S+|COM\d+", re.IGNORECASE)
#: What `source` holds without a board: "simulation", "replay of raw.log",
#: also behind a port ("/dev/ttyACM0 + simulation").
_NO_BOARD = re.compile(r"\bsimulation\b|\breplay of\b", re.IGNORECASE)
#: Person tags the recorder gives by itself without a board.
_NO_BOARD_PERSONS = ("sim", "replay")


class FormatError(ValueError):
    """A session does not follow dataset format version 1."""


def synthetic_mark(info: dict) -> bool | None:
    """Whether a session is something else than a recording from the board,
    from what its session.json says: True for a generated, simulated or
    replayed session, False for one recorded from a serial port, None if the
    file does not tell.

    One sign of a session without a board is enough for True: the flag
    `synthetic` (written by `locate synth`), the `source`, the source of any
    later part (`resumed`), or the person tag. Only without such a sign
    does the flag False, or a serial port as every source, give False."""
    resumed = info.get("resumed") or []
    if not isinstance(resumed, list):
        return None
    parts = [info.get("source")] + [r.get("source") if isinstance(r, dict) else None for r in resumed]
    sources = [str(s or "").strip() for s in parts]
    if (
        info.get("synthetic") is True
        or any(_NO_BOARD.search(s) for s in sources)
        or str(info.get("person", "")).strip().lower() in _NO_BOARD_PERSONS
    ):
        return True
    if info.get("synthetic") is False or all(_SERIAL_PORT.fullmatch(s) for s in sources):
        return False
    return None


def combine_marks(marks: Iterable[bool | None]) -> bool | None:
    """The mark of several sessions together: True if any is synthetic,
    False only if every one is known to be recorded, None otherwise."""
    marks = list(marks)
    if any(m is True for m in marks):
        return True
    return False if marks and all(m is False for m in marks) else None


@dataclass
class KnockSet:
    """N knocks from one or more sessions. Arrays are indexed by knock."""

    xy_cm: np.ndarray  # (N, 2) float64, label
    point_id: np.ndarray  # (N,) int, index into its session's point list; -1 = free
    knock_n: np.ndarray  # (N,) int
    t_ms: np.ndarray  # (N,) int64
    src: np.ndarray  # (N,) str
    imu_mg: np.ndarray  # (N, 9, S, 3) float32, NaN for a missing sensor
    imu_t_us: np.ndarray  # (N, 9, S) float32
    piezo: np.ndarray  # (N, W, 4) int16
    flags: np.ndarray  # (N,) str
    accepted: np.ndarray  # (N,) bool
    host_time: np.ndarray  # (N,) float64
    session: np.ndarray  # (N,) int, index into `sessions`
    set: np.ndarray  # (N,) str
    person: np.ndarray  # (N,) str
    tool: np.ndarray  # (N,) str
    force: np.ndarray  # (N,) str
    #: (N,) int: knocks with the same label position share a number, across
    #: sessions (see `POINT_ROUND_CM`).
    point: np.ndarray
    imu_pre: int
    imu_post: int
    piezo_pre: int
    piezo_post: int
    imu_hz: float
    piezo_hz: float
    #: One dict per session: name, path-free settings from session.json, and
    #: the counts `knocks` and `not_accepted`.
    sessions: list[dict] = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.xy_cm)

    @property
    def synthetic(self) -> bool | None:
        """True if any session was generated, simulated or replayed, False if
        all were recorded from the board, None if a session does not tell
        (`synthetic_mark`). A mix never counts as recorded."""
        return combine_marks(s.get("synthetic") for s in self.sessions)

    def take(self, index: np.ndarray) -> "KnockSet":
        """The knocks selected by an index or boolean array."""
        index = np.asarray(index)
        values = {}
        for f in fields(self):
            value = getattr(self, f.name)
            is_per_knock = isinstance(value, np.ndarray) and value.ndim >= 1
            values[f.name] = value[index] if is_per_knock else value
        return KnockSet(**values)


def _point_numbers(xy_cm: np.ndarray) -> np.ndarray:
    keys = np.round(np.asarray(xy_cm, dtype=float) / POINT_ROUND_CM).astype(np.int64)
    _, inverse = np.unique(keys, axis=0, return_inverse=True)
    return inverse.reshape(-1).astype(int)


def _scalar(npz, name: str, where: str):
    if name not in npz.files:
        raise FormatError(f"{where}: {KNOCKS_FILE} has no '{name}'")
    value = np.asarray(npz[name])
    if value.size != 1:
        raise FormatError(f"{where}: '{name}' must be a single number, has shape {value.shape}")
    return value.reshape(()).item()


def _check_array(name: str, a: np.ndarray, n: int, dims: dict[str, int], where: str) -> None:
    shape, kind = ARRAYS[name]
    want = (n,) + tuple(dims[d] if isinstance(d, str) else d for d in shape)
    if a.shape != want:
        raise FormatError(f"{where}: '{name}' has shape {a.shape}, expected {want}")
    kinds = {"f": "f", "i": "iu", "U": "U", "b": "b"}[kind]
    if a.dtype.kind not in kinds:
        raise FormatError(f"{where}: '{name}' has dtype {a.dtype}, expected kind '{kind}'")


def load_session(path: Path | str) -> tuple[dict, dict]:
    """Read one session directory: (session info, arrays and scalars).
    Everything is checked against the format; nothing is filtered."""
    path = Path(path)
    where = path.name
    session_path, knocks_path = path / SESSION_FILE, path / KNOCKS_FILE
    if not session_path.is_file() or not knocks_path.is_file():
        raise FormatError(f"{where}: needs both {SESSION_FILE} and {KNOCKS_FILE}")
    try:
        info = json.loads(session_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as err:
        raise FormatError(f"{where}: {SESSION_FILE} is not valid JSON ({err})") from err
    if not isinstance(info, dict):
        raise FormatError(f"{where}: {SESSION_FILE} must hold an object")
    if info.get("format_version") != FORMAT_VERSION:
        raise FormatError(
            f"{where}: {SESSION_FILE} format_version is {info.get('format_version')!r}, "
            f"this loader reads version {FORMAT_VERSION}"
        )
    # allow_pickle stays False: the format has no object arrays.
    with np.load(knocks_path, allow_pickle=False) as npz:
        scalars = {name: _scalar(npz, name, where) for name in SCALARS}
        if int(scalars["format_version"]) != FORMAT_VERSION:
            raise FormatError(f"{where}: {KNOCKS_FILE} format_version is {scalars['format_version']}")
        missing = [name for name in ARRAYS if name not in npz.files]
        if missing:
            raise FormatError(f"{where}: {KNOCKS_FILE} lacks {', '.join(missing)}")
        arrays = {name: np.asarray(npz[name]) for name in ARRAYS}
    n = len(arrays["xy_cm"])
    dims = {
        "S": int(scalars["imu_pre"]) + int(scalars["imu_post"]),
        "W": int(scalars["piezo_pre"]) + int(scalars["piezo_post"]),
    }
    for name, a in arrays.items():
        _check_array(name, a, n, dims, where)
    info = dict(info)
    info["name"] = path.name
    info["synthetic"] = synthetic_mark(info)
    return info, {**arrays, **scalars}


def load(paths: Iterable[Path | str], accepted_only: bool = True) -> KnockSet:
    """Load and concatenate sessions. All sessions must have the same window
    lengths and rates (their windows share one array). `accepted_only` drops
    the knocks whose `accepted` is False; the count is kept per session."""
    paths = [Path(p) for p in paths]
    if not paths:
        raise FormatError("no session directory given")
    infos, parts = [], []
    for path in paths:
        info, data = load_session(path)
        infos.append(info)
        parts.append(data)
    first = parts[0]
    for info, data in zip(infos, parts):
        for name in SCALARS:
            if data[name] != first[name]:
                raise FormatError(
                    f"{info['name']}: {name} = {data[name]}, but {infos[0]['name']} has "
                    f"{first[name]}; sessions with different windows cannot be combined"
                )
    columns: dict[str, list[np.ndarray]] = {name: [] for name in ARRAYS}
    tags: dict[str, list[np.ndarray]] = {name: [] for name in SESSION_TAGS}
    session_index = []
    for k, (info, data) in enumerate(zip(infos, parts)):
        accepted = data["accepted"].astype(bool)
        keep = accepted if accepted_only else np.ones(len(accepted), dtype=bool)
        info["knocks"] = int(keep.sum())
        info["not_accepted"] = int((~accepted).sum())
        for name in ARRAYS:
            columns[name].append(data[name][keep])
        for name in SESSION_TAGS:
            tags[name].append(np.full(int(keep.sum()), str(info.get(name, "") or "")))
        session_index.append(np.full(int(keep.sum()), k, dtype=int))
    cat = {name: np.concatenate(chunks) for name, chunks in columns.items()}
    xy = cat["xy_cm"].astype(np.float64)
    return KnockSet(
        xy_cm=xy,
        point_id=cat["point_id"].astype(int),
        knock_n=cat["knock_n"].astype(int),
        t_ms=cat["t_ms"].astype(np.int64),
        src=cat["src"].astype(str),
        imu_mg=cat["imu_mg"],
        imu_t_us=cat["imu_t_us"],
        piezo=cat["piezo"],
        flags=cat["flags"].astype(str),
        accepted=cat["accepted"].astype(bool),
        host_time=cat["host_time"].astype(np.float64),
        session=np.concatenate(session_index),
        point=_point_numbers(xy),
        imu_pre=int(first["imu_pre"]),
        imu_post=int(first["imu_post"]),
        piezo_pre=int(first["piezo_pre"]),
        piezo_post=int(first["piezo_post"]),
        imu_hz=float(first["imu_hz"]),
        piezo_hz=float(first["piezo_hz"]),
        sessions=infos,
        **{name: np.concatenate(chunks).astype(str) for name, chunks in tags.items()},
    )


def find_sessions(paths: Sequence[Path | str]) -> list[Path]:
    """Session directories among `paths`: a path that is a session itself, or
    a directory whose sub-directories are sessions (sorted by name)."""
    found: list[Path] = []
    for p in map(Path, paths):
        if (p / KNOCKS_FILE).is_file():
            found.append(p)
        elif p.is_dir():
            inner = sorted(d for d in p.iterdir() if (d / KNOCKS_FILE).is_file())
            if not inner:
                raise FormatError(f"{p.name}: no session ({KNOCKS_FILE}) in it")
            found.extend(inner)
        else:
            raise FormatError(f"{p.name}: not a session directory")
    return found
