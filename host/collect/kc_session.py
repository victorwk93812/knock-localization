"""The guided collection session: which point is asked for, which knocks
count, what is undone or skipped. No window, no port, no clock of its own:
the caller hands in the received lines (with their arrival time) and the
person's commands, and reads the state back.

**Order.** The default is 3 passes over all points. In each pass every point
is visited once, in a shuffled order (seed saved), and gets a third of its
knocks (5 of 15) in a row. Reasons:

- Anything that drifts during a session (temperature, the plate settling on
  its feet, a tired or more careful hand) would, with all 15 knocks of a
  point in a row, be recorded as a property of that position. Three visits
  spread each point over the whole session; the shuffle keeps neighbouring
  points from always following each other.
- One knock per visit would spread best but costs 525 hand movements, and
  every movement is a chance to knock the wrong mark. Five in a row lets the
  hand settle on the mark; 105 movements instead of 525.
- A session that is cut short after a pass still has every point.

`--order sequential` asks for all knocks of a point at once, in the order of
the point list; `--passes N` changes the number of passes (N = knocks per
point gives one knock per visit).

**When does a knock count?** It is taken for the current target when, at its
first line: the session is not paused, the firmware has said `# ready` (or
sent its settings line, which it does only while idle) since its last knock,
and the target has been shown for at least `settle_s` seconds. A knock that
comes earlier (the hand brushing the plate on its way to the next mark, a key
press shaking the table) is logged in `raw.log` and noted in the journal as
ignored, and is not in the dataset.
"""

from __future__ import annotations

import csv
import random
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

import kc_paths  # noqa: F401
import sources

import kc_checks
import kc_protocol as kp
import kc_store as ks

GRID_X_CM = (-12.0, -8.0, -4.0, 0.0, 4.0, 8.0, 12.0)
GRID_Y_CM = (-8.0, -4.0, 0.0, 4.0, 8.0)
DEFAULT_PER_POINT = 15
DEFAULT_PASSES = 3
DEFAULT_SETTLE_S = 1.0

PASSES = "passes"
SEQUENTIAL = "sequential"
ORDERS = (PASSES, SEQUENTIAL)

# --------------------------------------------------------------------------
# Points
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Point:
    id: str
    x_cm: float
    y_cm: float

    def text(self) -> str:
        return f"({self.x_cm:+g}, {self.y_cm:+g}) cm"


def default_points() -> list[Point]:
    """The 7 x 5 test grid of proposal 7.1. Numbered row by row from the
    row nearest the breadboard (y = -8), each row from left to right as seen
    from above: point 0 is (-12, -8), point 6 (12, -8), point 34 (12, 8)."""
    return [Point(str(iy * len(GRID_X_CM) + ix), x, y) for iy, y in enumerate(GRID_Y_CM) for ix, x in enumerate(GRID_X_CM)]


def parse_points(text: str) -> list[Point]:
    """Points from CSV text `id,x_cm,y_cm` (a header line and `#` comments
    are allowed). Raises ValueError with the line number."""
    half_x, half_y = kc_checks.PLATE_CM[0] / 2, kc_checks.PLATE_CM[1] / 2
    points: list[Point] = []
    seen: set[str] = set()
    for number, row in enumerate(csv.reader(text.splitlines()), start=1):
        cells = [c.strip() for c in row]
        if not cells or not any(cells) or cells[0].startswith("#"):
            continue
        if [c.lower() for c in cells[:3]] == ["id", "x_cm", "y_cm"]:
            continue
        if len(cells) != 3:
            raise ValueError(f"line {number}: expected id,x_cm,y_cm")
        try:
            x, y = float(cells[1]), float(cells[2])
        except ValueError:
            raise ValueError(f"line {number}: x_cm and y_cm must be numbers") from None
        if not (abs(x) <= half_x and abs(y) <= half_y):
            raise ValueError(f"line {number}: ({x:g}, {y:g}) is not on the plate (+-{half_x:g} x +-{half_y:g} cm)")
        if not cells[0] or cells[0] in seen:
            raise ValueError(f"line {number}: the id is empty or used twice")
        seen.add(cells[0])
        points.append(Point(cells[0], x, y))
    if not points:
        raise ValueError("no points")
    if len(points) > 32767:
        raise ValueError("too many points")
    return points


def read_points(path: Path | str) -> list[Point]:
    try:
        return parse_points(Path(path).read_text(encoding="utf-8"))
    except ValueError as err:
        raise ValueError(f"{path}: {err}") from None


# --------------------------------------------------------------------------
# Order
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Visit:
    """Go to `point` and knock `quota` times."""

    pass_no: int  # from 0
    point: int  # index into the point list
    quota: int


def make_plan(n_points: int, per_point: int, order: str = PASSES, passes: int = DEFAULT_PASSES, seed: int = 0) -> list[Visit]:
    if n_points < 1 or per_point < 1:
        raise ValueError("need at least one point and one knock per point")
    if order == SEQUENTIAL:
        return [Visit(0, p, per_point) for p in range(n_points)]
    if order != PASSES:
        raise ValueError(f"unknown order {order!r}")
    passes = max(1, min(passes, per_point))
    base, extra = divmod(per_point, passes)
    rng = random.Random(seed)
    plan: list[Visit] = []
    for k in range(passes):
        points = list(range(n_points))
        rng.shuffle(points)
        if plan and n_points > 1 and points[0] == plan[-1].point:
            points.append(points.pop(0))  # do not stay on the mark between two passes
        plan += [Visit(k, p, base + (1 if k < extra else 0)) for p in points]
    return plan


def session_meta(
    points: Sequence[Point],
    plan: Sequence[Visit],
    *,
    set_name: str,
    person: str,
    tool: str,
    force: str,
    note: str,
    order: str,
    passes: int,
    per_point: int,
    seed: int,
    source: str,
    started: float | None = None,
) -> dict:
    """The fixed part of `session.json`."""
    started = time.time() if started is None else started
    return {
        "format_version": ks.FORMAT_VERSION,
        "started": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(started)),
        "started_epoch": started,
        "set": set_name,
        "person": person,
        "tool": tool,
        "force": force,
        "note": note,
        "source": source,
        "points": [{"index": i, "id": p.id, "x_cm": p.x_cm, "y_cm": p.y_cm} for i, p in enumerate(points)],
        "order": {
            "mode": order,
            "passes": max((v.pass_no for v in plan), default=0) + 1,
            "passes_asked": passes,
            "per_point": per_point,
            "seed": seed if order == PASSES else None,
            "visits_columns": ["pass", "point", "knocks"],
            "visits": [[v.pass_no, v.point, v.quota] for v in plan],
        },
    }


def plan_from_meta(meta: dict) -> tuple[list[Point], list[Visit]]:
    """Points and plan of a saved session (for `--resume`)."""
    try:
        points = [Point(str(p["id"]), float(p["x_cm"]), float(p["y_cm"])) for p in meta["points"]]
        plan = [Visit(int(a), int(b), int(c)) for a, b, c in meta["order"]["visits"]]
    except (KeyError, TypeError, ValueError) as err:
        raise ValueError(f"session.json: points or order cannot be read ({err})") from None
    if not points or any(not 0 <= v.point < len(points) or v.quota < 1 for v in plan):
        raise ValueError("session.json: the order names a point that is not in the list")
    return points, plan


# --------------------------------------------------------------------------
# The session
# --------------------------------------------------------------------------

# Phases: what the person should do now.
DONE = "done"
PAUSED = "paused"
NO_SETTINGS = "settings"  # waiting for the firmware's settings line
MISMATCH = "mismatch"  # the firmware's windows are not this session's
BUSY = "busy"  # the firmware has not said `# ready`
SETTLE = "settle"  # the target has just changed: move the hand
KNOCK = "knock"

PHASE_TEXT = {
    DONE: "session complete",
    PAUSED: "paused",
    NO_SETTINGS: "waiting for the firmware's settings line",
    MISMATCH: "the firmware's window sizes differ from this session's",
    BUSY: "the firmware had not said `# ready`",
    SETTLE: "too soon after the target was shown or a key was pressed",
    KNOCK: "knock now",
}


@dataclass(frozen=True)
class Notice:
    """Something to tell the person. Kinds: target, knock, warn, info."""

    kind: str
    text: str


#: A sensor that sent nothing in this many knocks in a row is a fault that
#: the firmware did not repair (it sets a sensor up again after the first).
SILENT_KNOCKS = 3


@dataclass(frozen=True)
class KnockReport:
    """The result of the last knock, for the display."""

    n: int | None
    status: str  # ks.ACCEPTED, ks.DAMAGED or "ignored"
    flags: str
    reason: str
    point: int | None
    check: kc_checks.KnockCheck | None
    silent: tuple[tuple[int, int], ...] = ()  # (sensor, knocks in a row without its data), from SILENT_KNOCKS on

    @property
    def warn(self) -> bool:
        return self.status == ks.DAMAGED or (self.check is not None and not self.check.label_ok)

    def lines(self) -> list[str]:
        name = "knock" if self.n is None else f"knock {self.n}"
        if self.status == "ignored":
            return [f"{name} ignored: {self.reason}"]
        if self.status == ks.DAMAGED:
            head = f"{name} DAMAGED ({self.reason}): not counted, knock again"
        else:
            head = f"{name} accepted, flags {self.flags or '-'}"
        out = [head]
        if self.check is not None:
            out += [self.check.label_text(), self.check.piezo_text()]
            if self.check.missing:
                out.append(self.check.sensors_text())
        out += [f"no data from I{k} in {n} knocks in a row: pause (P), reset the board" for k, n in self.silent]
        return out


@dataclass(frozen=True)
class _Decision:
    take: bool
    why: str
    visit: int | None
    host_time: float


class Collector:
    """One session directory and its state. `feed` every received line;
    `undo`, `skip`, `toggle_pause` on the person's commands; `close` at the
    end. Everything that happens is appended to `raw.log` and the journal at
    once; `knocks.npz` and `session.json` are rewritten when the target
    changes and on `close`."""

    def __init__(
        self,
        directory: Path | str,
        meta: dict,
        points: Sequence[Point],
        plan: Sequence[Visit],
        *,
        now: float,
        epoch: Callable[[float], float] = lambda t: t,
        settle_s: float = DEFAULT_SETTLE_S,
        max_cells: float = kc_checks.DEFAULT_MAX_CELLS,
        resumed: ks.Rebuilt | None = None,
    ) -> None:
        self.directory = Path(directory)
        self.meta = dict(meta)
        self.points = list(points)
        self.plan = list(plan)
        self.epoch = epoch
        self.settle_s = settle_s
        self.max_cells = max_cells
        self.assembler = kp.KnockAssembler()
        self.labels: list[ks.Label] = []
        self.stored: list[ks.StoredKnock] = []
        self.skipped: set[int] = set()
        self.ignored = 0
        self.settings: kp.Settings | None = None  # the session's: its first settings line
        if resumed is not None:
            self.labels = list(resumed.journal.labels)
            self.stored = list(resumed.stored)
            self.skipped = set(resumed.journal.skipped)
            self.ignored = resumed.journal.ignored
            self.settings = resumed.settings
        self.log = ks.RawLog(self.directory / ks.RAW_LOG, now)
        self.journal = ks.Journal(self.directory / ks.JOURNAL)
        self.journal.append({"ev": "resumed" if resumed is not None else "started", "host_time": epoch(now), "log_line": self.log.lines})
        self.paused = False
        self.fw_ready = False
        self.last: KnockReport | None = None
        self._no_data = [0] * kp.SENSORS  # knocks in a row without this sensor's window
        self.notices: list[Notice] = []
        self._decisions: dict[int, _Decision] = {}
        self._warned_mismatch = False
        self.visit_index, self.done_in_visit = self._position()
        self.target_since = now
        self.save()
        self._announce()

    # -- state ------------------------------------------------------------

    def _position(self) -> tuple[int | None, int]:
        """(index of the visit that is being asked for, knocks it has)."""
        done = Counter(k.visit for k in self.labels if k.accepted)
        for i, visit in enumerate(self.plan):
            if i not in self.skipped and done[i] < visit.quota:
                return i, done[i]
        return None, 0

    @property
    def done(self) -> bool:
        return self.visit_index is None

    @property
    def visit(self) -> Visit | None:
        return None if self.visit_index is None else self.plan[self.visit_index]

    @property
    def target(self) -> Point | None:
        visit = self.visit
        return None if visit is None else self.points[visit.point]

    @property
    def sizes(self) -> tuple[int, int, int, int] | None:
        return None if self.settings is None else self.settings.sizes()

    def phase(self, now: float) -> str:
        if self.done:
            return DONE
        if self.paused:
            return PAUSED
        current = self.assembler.settings
        if current is None:
            return NO_SETTINGS
        if current.sizes() != self.sizes:
            return MISMATCH
        if not self.fw_ready:
            return BUSY
        if now - self.target_since < self.settle_s:
            return SETTLE
        return KNOCK

    def accepted_per_point(self) -> list[int]:
        per = [0] * len(self.points)
        for k in self.labels:
            if k.accepted:
                per[k.point] += 1
        return per

    def quota_per_point(self) -> list[int]:
        per = [0] * len(self.points)
        for i, visit in enumerate(self.plan):
            if i not in self.skipped:
                per[visit.point] += visit.quota
        return per

    def counts(self) -> dict:
        out = ks.counts(self.labels, len(self.points))
        out["wanted"] = sum(self.quota_per_point())
        out["ignored"] = self.ignored
        out["skipped_visits"] = len(self.skipped)
        out["bad_lines"] = self.assembler.bad_lines
        return out

    def target_text(self) -> str:
        visit, point = self.visit, self.target
        if visit is None or point is None:
            return "all points done"
        passes = self.plan[-1].pass_no + 1
        return (
            f"point {point.id} at {point.text()}: knock {self.done_in_visit + 1} of {visit.quota}"
            f"  [pass {visit.pass_no + 1}/{passes}, visit {self.visit_index + 1}/{len(self.plan)}]"
        )

    def _note(self, kind: str, text: str) -> None:
        self.notices.append(Notice(kind, text))

    def take_notices(self) -> list[Notice]:
        out, self.notices = self.notices, []
        return out

    def _announce(self) -> None:
        self._note("target", self.target_text())

    def _moved(self, now: float, hold: bool = False) -> None:
        """Work out the target again after the labels or skips changed."""
        index, count = self._position()
        changed = index != self.visit_index
        self.visit_index, self.done_in_visit = index, count
        if changed or hold:
            self.target_since = now
        if changed:
            self.save()
        self._announce()

    # -- lines ------------------------------------------------------------

    def feed(self, line: sources.Line) -> None:
        """One received line."""
        index = self.log.write(line)
        event = kp.parse_line(line.text)
        before = self.assembler.open
        for knock in self.assembler.feed(event, index, line.t):
            self._finish(knock, line.t)
        if isinstance(event, kp.Settings):
            self._settings(event)
            self.fw_ready = True
        elif isinstance(event, kp.Ready):
            self.fw_ready = True
        elif isinstance(event, kp.Status):
            self._note("info", f"firmware: {event.text}")
        elif isinstance(event, kp.Bad) and before is None and self.assembler.open is None:
            self._note("info", f"line not understood ({event.reason})")
        opened = self.assembler.open
        if opened is not None and opened is not before:
            phase = self.phase(line.t)
            self._decisions[opened.log_line] = _Decision(phase == KNOCK, PHASE_TEXT[phase], self.visit_index, self.epoch(line.t))
            self.fw_ready = False

    def _settings(self, settings: kp.Settings) -> None:
        if self.settings is None:
            self.settings = settings
            self._note("info", f"firmware: {settings.summary()}")
            self.save()
        elif settings.sizes() != self.sizes:
            if not self._warned_mismatch:
                self._note("warn", "the firmware's window sizes differ from this session's: knocks are not recorded; start a new session")
            self._warned_mismatch = True
        else:
            self._warned_mismatch = False

    def _finish(self, knock: kp.RawKnock, now: float) -> None:
        decision = self._decisions.pop(knock.log_line, None)
        if decision is None:
            return
        if not decision.take or decision.visit is None:
            self.ignored += 1
            self.journal.append({"ev": "ignored", "log_line": knock.log_line, "knock_n": knock.n, "why": decision.why})
            self.last = KnockReport(knock.n, "ignored", knock.flags, decision.why, None, None)
            self._note("info", self.last.lines()[0])
            return
        visit = self.plan[decision.visit]
        point = self.points[visit.point]
        keep = ks.storable(knock, self.sizes)
        problems = list(knock.problems)
        if not keep and not problems:
            problems.append("window sizes differ from the session's")
        status = ks.DAMAGED if problems else ks.ACCEPTED
        label = ks.Label(
            knock.log_line, knock.n, decision.visit, visit.point, point.x_cm, point.y_cm,
            decision.host_time, status, keep, "; ".join(problems),
        )  # fmt: skip
        check = None
        if keep:
            stored = ks.stored_knock(knock, label)
            assert self.settings is not None
            check = kc_checks.check_knock(
                stored.imu_mg, stored.piezo, self.settings.imu_pre, self.settings.piezo_pre,
                (point.x_cm, point.y_cm), self.max_cells,
            )  # fmt: skip
            self.stored.append(stored)
            self._no_data = [n + 1 if k in check.missing else 0 for k, n in enumerate(self._no_data)]
        silent = tuple((k, n) for k, n in enumerate(self._no_data) if n >= SILENT_KNOCKS)
        self.journal.append(label.entry())
        self.labels.append(label)
        self.last = KnockReport(knock.n, status, knock.flags, label.reason, visit.point, check, silent)
        for i, text in enumerate(self.last.lines()):
            self._note("warn" if self.last.warn and (i == 0 or "LABEL?" in text) or "knocks in a row" in text else "knock", text)
        self._moved(now)

    # -- commands ---------------------------------------------------------

    def undo(self, now: float) -> ks.Label | None:
        """Reject the most recent accepted knock; it is asked for again."""
        for label in reversed(self.labels):
            if label.accepted:
                label.undone = True
                self.journal.append({"ev": "undo", "log_line": label.log_line, "knock_n": label.knock_n})
                point = self.points[label.point]
                self._note("info", f"undone: knock {label.knock_n} at point {point.id} {point.text()} is rejected")
                self._moved(now, hold=True)
                return label
        self._note("info", "nothing to undo")
        return None

    def skip(self, now: float, whole_point: bool = False) -> list[int]:
        """Skip the visit that is asked for; with `whole_point`, also the
        later visits to the same point."""
        if self.visit_index is None or self.visit is None:
            return []
        point = self.visit.point
        visits = [self.visit_index]
        if whole_point:
            visits += [i for i in range(self.visit_index + 1, len(self.plan)) if self.plan[i].point == point and i not in self.skipped]
        self.skipped.update(visits)
        self.journal.append({"ev": "skip", "visits": visits, "point": point})
        where = "in all passes" if whole_point else "in this pass"
        self._note("info", f"skipped point {self.points[point].id} {where}")
        self._moved(now, hold=True)
        return visits

    def toggle_pause(self, now: float) -> bool:
        self.paused = not self.paused
        self.journal.append({"ev": "pause" if self.paused else "resume", "host_time": self.epoch(now)})
        self._note("info", "paused: knocks are ignored" if self.paused else "resumed")
        if not self.paused:
            self.target_since = now
            self._announce()
        return self.paused

    # -- files ------------------------------------------------------------

    def save(self) -> None:
        """Write `knocks.npz` (once the window sizes are known) and
        `session.json`."""
        if self.settings is not None:
            ks.write_npz(self.directory / ks.NPZ, self.stored, self.settings)
        session = dict(self.meta)
        session["settings"] = None if self.settings is None else self.settings.as_dict()
        session["settings_line"] = None if self.settings is None else self.settings.line()
        session["counts"] = self.counts()
        session["skipped_visits"] = sorted(self.skipped)
        session["complete"] = self.done
        session["files"] = {"log": ks.RAW_LOG, "labels": ks.JOURNAL, "knocks": ks.NPZ if self.settings is not None else None}
        ks.write_json(self.directory / ks.SESSION, session)

    def close(self, now: float) -> None:
        """End of the session (or of the stream): a knock that is still open
        is closed as damaged, everything is saved."""
        for knock in self.assembler.finish():
            self._finish(knock, now)
        self.journal.append({"ev": "closed", "host_time": self.epoch(now), "complete": self.done})
        self.save()
        self.log.close()
        self.journal.close()
