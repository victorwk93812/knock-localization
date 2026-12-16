"""`summary`: what is in a session directory. Reads `knocks.npz`, and
`labels.jsonl` and `session.json` when they are there (the arrays alone do
not tell an undone knock from a damaged one: both are `accepted = False`)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

import kc_protocol as kp
import kc_store as ks


@dataclass
class PointRow:
    point: int
    x_cm: float
    y_cm: float
    accepted: int = 0
    rejected: int = 0  # undone by the person
    damaged: int = 0  # stored or not
    not_accepted: int = 0  # without a journal: rejected and damaged together


@dataclass
class Summary:
    directory: Path
    info: str
    stored: int
    accepted: int
    has_journal: bool
    rows: list[PointRow] = field(default_factory=list)
    clipped: list[int] = field(default_factory=lambda: [0] * kp.PIEZOS)  # accepted knocks with the channel at 0 or 4095
    missing: list[int] = field(default_factory=lambda: [0] * kp.SENSORS)  # accepted knocks without the sensor
    not_stored: int = 0  # damaged knocks that are only in raw.log
    ignored: int = 0


def summarize(directory: Path | str) -> Summary:
    """Raises OSError or ValueError if there is no readable `knocks.npz`."""
    directory = Path(directory)
    with np.load(directory / ks.NPZ) as data:
        missing_keys = [key for key in ks.NPZ_KEYS if key not in data.files]
        if missing_keys:
            raise ValueError(f"{directory / ks.NPZ}: no {', '.join(missing_keys)}")
        xy = data["xy_cm"].astype(float)
        point_id = data["point_id"].astype(int)
        accepted = data["accepted"].astype(bool)
        piezo = data["piezo"]
        imu = data["imu_mg"]
    info = ""
    try:
        session = json.loads((directory / ks.SESSION).read_text(encoding="utf-8"))
        info = f"set {session.get('set')}, person {session.get('person')}, {session.get('tool')}, {session.get('force')}"
        if not session.get("complete", False):
            info += ", not complete"
    except (OSError, ValueError, AttributeError):
        session = None
    journal_path = directory / ks.JOURNAL
    out = Summary(directory, info, len(accepted), int(accepted.sum()), journal_path.exists())

    rows: dict[tuple[int, float, float], PointRow] = {}

    def row(point: int, x: float, y: float) -> PointRow:
        key = (point, round(x, 3), round(y, 3))
        if key not in rows:
            rows[key] = PointRow(point, key[1], key[2])
        return rows[key]

    if isinstance(session, dict) and isinstance(session.get("points"), list):
        for i, p in enumerate(session["points"]):
            try:
                row(i, float(p["x_cm"]), float(p["y_cm"]))
            except (KeyError, TypeError, ValueError):
                pass
    if out.has_journal:
        state = ks.replay_journal(ks.read_journal(journal_path))
        out.ignored = state.ignored
        for label in state.labels:
            r = row(label.point, label.x_cm, label.y_cm)
            if label.status == ks.DAMAGED:
                r.damaged += 1
                out.not_stored += 0 if label.stored else 1
            elif label.undone:
                r.rejected += 1
            else:
                r.accepted += 1
    else:
        for i in range(len(accepted)):
            r = row(int(point_id[i]), float(xy[i, 0]), float(xy[i, 1]))
            if accepted[i]:
                r.accepted += 1
            else:
                r.not_accepted += 1
    out.rows = [rows[key] for key in sorted(rows)]
    if out.accepted:
        good = piezo[accepted]
        clipped = ((good <= 0) | (good >= kp.ADC_MAX)).any(axis=1)  # (n, 4)
        out.clipped = [int(v) for v in clipped.sum(axis=0)]
        gone = ~np.isfinite(imu[accepted]).all(axis=(2, 3))  # (n, 9)
        out.missing = [int(v) for v in gone.sum(axis=0)]
    return out


def _share(count: int, total: int) -> str:
    return f"{count} ({100.0 * count / total:.1f} %)" if total else f"{count}"


def format_summary(s: Summary) -> str:
    lines = [f"{s.directory}" + (f": {s.info}" if s.info else "")]
    lines.append(f"  {s.stored} knocks in {ks.NPZ}, {s.accepted} accepted")
    if s.has_journal:
        lines.append(f"  {'point':>5} {'x_cm':>6} {'y_cm':>6} {'accepted':>9} {'rejected':>9} {'damaged':>8}")
        for r in s.rows:
            lines.append(f"  {r.point:>5} {r.x_cm:>6g} {r.y_cm:>6g} {r.accepted:>9} {r.rejected:>9} {r.damaged:>8}")
        lines.append(
            f"  {'all':>5} {'':>6} {'':>6} {sum(r.accepted for r in s.rows):>9} "
            f"{sum(r.rejected for r in s.rows):>9} {sum(r.damaged for r in s.rows):>8}"
        )
        if s.not_stored:
            lines.append(f"  {s.not_stored} of the damaged knocks could not be stored (they are only in {ks.RAW_LOG})")
        if s.ignored:
            lines.append(f"  {s.ignored} knock(s) ignored (paused, or before the target was ready)")
    else:
        lines.append(f"  no {ks.JOURNAL}: rejected and damaged knocks cannot be told apart")
        lines.append(f"  {'point':>5} {'x_cm':>6} {'y_cm':>6} {'accepted':>9} {'not accepted':>13}")
        for r in s.rows:
            lines.append(f"  {r.point:>5} {r.x_cm:>6g} {r.y_cm:>6g} {r.accepted:>9} {r.not_accepted:>13}")
    lines.append("  piezo clipped, of the accepted knocks: " + "  ".join(f"P{k} {_share(v, s.accepted)}" for k, v in enumerate(s.clipped)))
    gone = [f"I{k} {_share(v, s.accepted)}" for k, v in enumerate(s.missing) if v]
    lines.append("  sensors without data, of the accepted knocks: " + ("  ".join(gone) if gone else "none"))
    return "\n".join(lines)


def format_total(summaries: list[Summary]) -> str:
    accepted = sum(s.accepted for s in summaries)
    clipped = [sum(s.clipped[k] for s in summaries) for k in range(kp.PIEZOS)]
    missing = [sum(s.missing[k] for s in summaries) for k in range(kp.SENSORS)]
    gone = [f"I{k} {_share(v, accepted)}" for k, v in enumerate(missing) if v]
    return "\n".join([
        f"all {len(summaries)} sessions: {sum(s.stored for s in summaries)} knocks stored, {accepted} accepted",
        "  piezo clipped, of the accepted knocks: " + "  ".join(f"P{k} {_share(v, accepted)}" for k, v in enumerate(clipped)),
        "  sensors without data, of the accepted knocks: " + ("  ".join(gone) if gone else "none"),
    ])  # fmt: skip
