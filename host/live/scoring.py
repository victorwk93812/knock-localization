"""Scoring of a Benchmark 1 evaluation. Pure: no files, no port, no clock.

A trial is one knock whose true zone is known (the operator was told where to
knock) together with what the board answered. From the trials come the
9-class accuracy, the share of `?` answers and the 9 x 9 confusion matrix
(proposal 7.3), and the error in cm between the centres of the true and the
reported cell.

Also here: the order of the trials of a guided session, the bookkeeping of
such a session (`Guide`: which knock answers which request, redo, skip), and
the label file that ties the `HIT` lines of a log to true zones.
"""

from __future__ import annotations

import math
import random
import re
from dataclasses import dataclass, field
from typing import Iterable, Sequence

import protocol
from model import Knock

ZONES = protocol.SENSORS


@dataclass(frozen=True)
class Trial:
    target: int  # the zone that was knocked
    predicted: int | None  # the zone of the HIT line; None = `HIT:?`
    n: int | None = None  # the firmware's knock counter, if the FEAT line came
    amplitudes: tuple[float, ...] | None = None
    saturated: tuple[int, ...] = ()


@dataclass(frozen=True)
class Score:
    trials: int
    answered: int  # the board named a zone
    correct: int
    uncertain: int  # the board said `?`
    #: Rows: knocked zone; columns: reported zone. `?` answers are not in it.
    confusion: tuple[tuple[int, ...], ...]
    uncertain_by_zone: tuple[int, ...]
    #: Mean distance between the centres of the knocked and the reported cell
    #: over the answered trials, in cm (0 for a correct answer).
    mean_error_cm: float

    @property
    def accuracy(self) -> float:
        """Correct answers over all trials: a `?` is not a correct answer."""
        return self.correct / self.trials if self.trials else math.nan

    @property
    def accuracy_answered(self) -> float:
        """Correct answers over the trials in which the board named a zone."""
        return self.correct / self.answered if self.answered else math.nan

    @property
    def uncertain_share(self) -> float:
        return self.uncertain / self.trials if self.trials else math.nan

    def zone_trials(self, zone: int) -> int:
        return sum(self.confusion[zone]) + self.uncertain_by_zone[zone]

    def zone_accuracy(self, zone: int) -> float:
        total = self.zone_trials(zone)
        return self.confusion[zone][zone] / total if total else math.nan


def score(trials: Iterable[Trial]) -> Score:
    confusion = [[0] * ZONES for _ in range(ZONES)]
    uncertain = [0] * ZONES
    errors = []
    count = 0
    for trial in trials:
        if not 0 <= trial.target < ZONES:
            raise ValueError(f"target zone must be 0..8, got {trial.target!r}")
        count += 1
        if trial.predicted is None:
            uncertain[trial.target] += 1
            continue
        if not 0 <= trial.predicted < ZONES:
            raise ValueError(f"reported zone must be 0..8 or None, got {trial.predicted!r}")
        confusion[trial.target][trial.predicted] += 1
        errors.append(math.dist(protocol.zone_centre_cm(trial.target), protocol.zone_centre_cm(trial.predicted)))
    answered = len(errors)
    return Score(
        trials=count,
        answered=answered,
        correct=sum(confusion[z][z] for z in range(ZONES)),
        uncertain=sum(uncertain),
        confusion=tuple(tuple(row) for row in confusion),
        uncertain_by_zone=tuple(uncertain),
        mean_error_cm=sum(errors) / answered if answered else math.nan,
    )


def _percent(value: float) -> str:
    return "  n/a" if math.isnan(value) else f"{100 * value:5.1f} %"


def format_report(result: Score) -> str:
    """Accuracy, share of `?` and the confusion matrix as text."""
    lines = [
        f"trials            {result.trials}",
        f"accuracy          {_percent(result.accuracy)}   ({result.correct} of {result.trials} correct; a ? counts as not correct)",
        f"not sure (?)      {_percent(result.uncertain_share)}   ({result.uncertain} of {result.trials})",
        f"accuracy answered {_percent(result.accuracy_answered)}   ({result.correct} of {result.answered} in which a zone was named)",
    ]
    if result.answered:
        lines.append(f"mean error        {result.mean_error_cm:5.2f} cm  (centre of the knocked cell to centre of the reported cell)")
    lines += ["", "confusion matrix: rows = knocked zone, columns = reported zone", ""]
    header = "knocked \\ reported " + "".join(f"{z:>4}" for z in range(ZONES)) + "     ?   correct"
    lines.append(header)
    lines.append("-" * len(header))
    for zone in range(ZONES):
        name = f"{zone} {protocol.ZONE_NAMES[zone]}"
        cells = "".join(f"{c if c else '.':>4}" for c in result.confusion[zone])
        unsure = result.uncertain_by_zone[zone]
        lines.append(f"{name:<19}{cells}  {unsure if unsure else '.':>4}   {_percent(result.zone_accuracy(zone))}")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Order of a guided session
# --------------------------------------------------------------------------

SHUFFLED = "shuffled"
SEQUENTIAL = "sequential"


def trial_order(per_zone: int, order: str = SHUFFLED, seed: int | None = None) -> list[int]:
    """The zones to ask for: each zone `per_zone` times. `sequential`: zone 0
    N times, then zone 1, ...; `shuffled`: in random order (the same for the
    same seed), never the same zone more than twice in a row when it can be
    avoided."""
    if per_zone < 1:
        raise ValueError("at least one knock per zone")
    zones = [z for z in range(ZONES) for _ in range(per_zone)]
    if order == SEQUENTIAL:
        return zones
    if order != SHUFFLED:
        raise ValueError(f"order must be {SHUFFLED} or {SEQUENTIAL}")
    rng = random.Random(seed)
    for _ in range(200):
        rng.shuffle(zones)
        if all(not (a == b == c) for a, b, c in zip(zones, zones[1:], zones[2:])):
            break
    return zones


# --------------------------------------------------------------------------
# Bookkeeping of a guided session
# --------------------------------------------------------------------------

SKIP = "-"


@dataclass
class _Slot:
    target: int
    knock: Knock | None = None
    skipped: bool = False


@dataclass
class Guide:
    """Which knock answers which request.

    `target` is the zone to ask for (None when the session is complete).
    Every `HIT` goes to `hit()`: it is taken as the answer to the current
    request, unless it comes within `min_gap_s` of the previous answer (a
    bounce, or the operator's second tap), or the session is complete. `redo()`
    takes the last answer back and asks for it again; `skip()` leaves the
    current request out. `labels()` has one entry per `HIT` seen, so that the
    log of the session can be scored again later.
    """

    order: Sequence[int]
    min_gap_s: float = 0.4
    ignored: int = 0  # hits that answered nothing
    redone: int = 0
    _slots: list[_Slot] = field(default_factory=list, init=False, repr=False)
    _position: int = field(default=0, init=False)
    _hits: list[tuple[Knock, _Slot | None]] = field(default_factory=list, init=False, repr=False)

    def __post_init__(self) -> None:
        self._slots = [_Slot(zone) for zone in self.order]

    @property
    def done(self) -> bool:
        return self._position >= len(self._slots)

    @property
    def target(self) -> int | None:
        return None if self.done else self._slots[self._position].target

    @property
    def position(self) -> int:
        """Number of requests dealt with (answered or skipped)."""
        return self._position

    @property
    def total(self) -> int:
        return len(self._slots)

    @property
    def skipped(self) -> int:
        return sum(1 for slot in self._slots if slot.skipped)

    def hit(self, knock: Knock) -> bool:
        """A `HIT` arrived. True if it was taken as the answer."""
        last = next((k for k, slot in reversed(self._hits) if slot is not None and slot.knock is k), None)
        too_soon = last is not None and knock.t - last.t < self.min_gap_s
        if self.done or too_soon:
            self._hits.append((knock, None))
            self.ignored += 1
            return False
        slot = self._slots[self._position]
        slot.knock = knock
        self._hits.append((knock, slot))
        self._position += 1
        return True

    def answered(self, knock: Knock) -> int | None:
        """The zone that was asked for when `knock` was taken as an answer;
        None if it answers nothing (ignored, or taken back with redo)."""
        for seen, slot in reversed(self._hits):
            if seen is knock:
                return slot.target if slot is not None and slot.knock is knock else None
        return None

    def redo(self) -> int | None:
        """Take back the last answer (or the last skip). Returns the zone that
        is asked for again, None if there was nothing to take back."""
        if self._position == 0:
            return None
        self._position -= 1
        slot = self._slots[self._position]
        if slot.knock is not None:
            self.redone += 1
        slot.knock, slot.skipped = None, False
        return slot.target

    def skip(self) -> int | None:
        """Leave the current request out. Returns its zone."""
        if self.done:
            return None
        slot = self._slots[self._position]
        slot.skipped = True
        self._position += 1
        return slot.target

    def trials(self) -> list[Trial]:
        """The answered requests, in the order they were asked."""
        return [trial_of(slot.target, slot.knock) for slot in self._slots[: self._position] if slot.knock is not None]

    def labels(self) -> list[int | None]:
        """For every `HIT` seen, in order: the zone it answered, or None if it
        does not count (ignored, or taken back with redo)."""
        return [slot.target if slot is not None and slot.knock is knock else None for knock, slot in self._hits]


def trial_of(target: int, knock: Knock) -> Trial:
    feat = knock.feat
    return Trial(
        target,
        knock.zone,
        feat.n if feat is not None else None,
        feat.amplitudes if feat is not None else None,
        knock.saturated,
    )


# --------------------------------------------------------------------------
# Label file
# --------------------------------------------------------------------------

_COMMENT_RE = re.compile(r"#.*")


def parse_labels(text: str) -> list[int | None]:
    """One entry per `HIT` line of a log, in order: `0`..`8` = the zone that
    was knocked, `-` = do not score this hit. Entries are separated by spaces,
    commas or line ends; `#` starts a remark."""
    labels: list[int | None] = []
    for number, line in enumerate(text.splitlines(), 1):
        for token in re.split(r"[\s,]+", _COMMENT_RE.sub("", line).strip()):
            if not token:
                continue
            if token == SKIP:
                labels.append(None)
            elif len(token) == 1 and token in "012345678":
                labels.append(int(token))
            else:
                raise ValueError(f"line {number}: {token!r} is not a zone 0..8 or {SKIP!r}")
    return labels


def format_labels(labels: Sequence[int | None], remark: str = "") -> str:
    lines = [f"# {remark}"] if remark else []
    lines.append("# one entry per HIT line of the log, in order: 0-8 = knocked zone, - = not scored")
    lines += [SKIP if label is None else str(label) for label in labels]
    return "\n".join(lines) + "\n"


def label_hits(knocks: Sequence[Knock], labels: Sequence[int | None]) -> list[Trial]:
    """Pair the knocks of a log with a label file."""
    if len(knocks) != len(labels):
        raise ValueError(
            f"the log has {len(knocks)} HIT line(s) but the label file has {len(labels)} "
            f"entr{'y' if len(labels) == 1 else 'ies'}: they must match one to one"
        )
    return [trial_of(label, knock) for knock, label in zip(knocks, labels) if label is not None]
