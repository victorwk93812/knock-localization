"""What the display shows, as plain data. Pure: lines and times in, state out.

`Stream` counts the lines and pairs each `HIT` with the `FEAT` that follows
it; the evaluation uses it too. `LiveModel` adds what the screen needs: the
avatar, the flash on the plate map, and the time from a `HIT` line's arrival
to the first frame that showed it.

With a zone classifier (zone_model.py, optional) the zone on the screen is the
classifier's. It needs the `FEAT` line, which follows the `HIT` line within a
few ms, so the display then reacts at the `FEAT` line; if none comes within
FEAT_WAIT_S it reacts with the board's own answer.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass

import zone_model
from avatar import Avatar
from protocol import (
    Bad, Blank, BoardStatus, Comment, Event, Feat, Hit, Restarted, Saturated, Settings, parse_line,
)  # fmt: skip

#: A `FEAT` line belongs to the last `HIT` if it comes within this time.
PAIR_WINDOW_S = 0.5
#: With a classifier: how long the display waits for the `FEAT` line of a
#: `HIT` before it shows the board's own answer.
FEAT_WAIT_S = 0.1
#: The hit cell fades over this time, down to a faint mark that stays.
FLASH_S = 1.4


@dataclass
class Knock:
    """One `HIT` line and, once it has arrived, its `FEAT` line."""

    t: float  # arrival of the HIT line
    zone: int | None  # None: the firmware was not sure
    feat: Feat | None = None
    source: str = ""
    saturated: tuple[int, ...] = ()  # sensors that clipped in this knock
    #: With a classifier: its answer, or the board's with the reason why.
    answer: zone_model.Answer | None = None
    #: With a classifier: the display still waits for this knock's FEAT line.
    pending: bool = False

    @property
    def shown_zone(self) -> int | None:
        """The zone the display shows: the classifier's if it answered."""
        return self.zone if self.answer is None else self.answer.zone


class Stream:
    """Line counters and the list of knocks."""

    def __init__(self) -> None:
        self.lines = 0
        self.bad_lines = 0
        self.last_bad = ""
        self.comments = 0
        self.orphan_feats = 0  # FEAT lines without a HIT before them
        self.knocks: list[Knock] = []
        self.settings: Settings | None = None
        self.last_feat: Feat | None = None
        #: Sensors that clipped in the knock of `last_feat`.
        self.last_saturated: tuple[int, ...] = ()
        self.last_line_t: float | None = None
        #: The firmware's last `# status` line.
        self.board: BoardStatus | None = None
        #: `# restarted by the watchdog` lines, and when the last one came.
        self.restarts = 0
        self.last_restart_t: float | None = None

    @property
    def uncertain(self) -> int:
        return sum(1 for k in self.knocks if k.zone is None)

    def feed(self, text: str, t: float, source: str = "") -> tuple[Event, Knock | None]:
        """Parse one line received at `t`. Returns the event and the knock it
        started (`HIT`) or completed (`FEAT`), if any."""
        event = parse_line(text)
        if isinstance(event, Blank):
            return event, None
        self.lines += 1
        self.last_line_t = t
        knock = None
        if isinstance(event, Hit):
            knock = Knock(t, event.zone, source=source)
            self.knocks.append(knock)
        elif isinstance(event, Feat):
            self.last_feat = event
            self.last_saturated = ()
            last = self.knocks[-1] if self.knocks else None
            if last is not None and last.feat is None and t - last.t <= PAIR_WINDOW_S:
                last.feat = event
                knock = last
            else:
                self.orphan_feats += 1
        elif isinstance(event, Settings):
            self.settings = event
        elif isinstance(event, BoardStatus):
            self.board = event
        elif isinstance(event, Saturated):
            # It follows the FEAT line of the same knock.
            if self.last_feat is not None and self.last_feat.n == event.n:
                self.last_saturated = event.sensors
                last = self.knocks[-1] if self.knocks else None
                if last is not None and last.feat is self.last_feat:
                    last.saturated = event.sensors
                    knock = last
        elif isinstance(event, Restarted):
            self.restarts += 1
            self.last_restart_t = t
        elif isinstance(event, Comment):
            self.comments += 1
        elif isinstance(event, Bad):
            self.bad_lines += 1
            self.last_bad = event.text
        return event, knock


@dataclass(frozen=True)
class LatencyStats:
    count: int
    last_ms: float
    median_ms: float
    max_ms: float

    def text(self) -> str:
        return f"host {self.last_ms:.0f} ms (median {self.median_ms:.0f}, max {self.max_ms:.0f}, n={self.count})"


class LiveModel:
    """State of the live display."""

    def __init__(self, now: float = 0.0, classifier: zone_model.ZoneModel | None = None) -> None:
        self.stream = Stream()
        self.avatar = Avatar(now)
        self.classifier = classifier
        self.classified = 0  # knocks answered by the classifier
        self.fallbacks = 0  # knocks shown with the board's answer although a classifier is loaded
        self._pending: Knock | None = None
        #: Time from the arrival of a HIT line to the end of the first frame
        #: that showed it, in ms, one per hit.
        self.latencies_ms: list[float] = []
        self._not_shown: list[float] = []

    @property
    def last_knock(self) -> Knock | None:
        """The last knock that is on the screen."""
        for knock in reversed(self.stream.knocks):
            if not knock.pending:
                return knock
        return None

    def rule(self) -> tuple[str, bool]:
        """Which rule names the zone on the screen, as text for the status
        line, and whether that is worth an alert (a classifier was asked for
        but is not in use). Empty text without a classifier."""
        if self.classifier is None:
            return "", False
        reason = self.classifier.why_off(self.stream.settings)
        if reason is not None:
            return f"board's largest sensor; classifier OFF: {reason}", True
        text = self.classifier.describe()
        knock = self.last_knock
        if knock is not None and knock.answer is not None and not knock.answer.by_classifier:
            return f"{text}; last knock by the board's rule: {knock.answer.note}", True
        return text, False

    def feed(self, text: str, t: float, source: str = "") -> Event:
        """One received line; `t` is when it arrived."""
        event, knock = self.stream.feed(text, t, source)
        if isinstance(event, Hit):
            self.tick(t, waited=True)  # an earlier knock whose FEAT never came
            if self.classifier is not None and self.classifier.why_off(self.stream.settings) is None:
                knock.pending = True
                self._pending = knock
            else:
                self._show(knock, t)
        elif isinstance(event, Feat) and knock is not None and knock is self._pending:
            self._show(knock, t)
        return event

    def tick(self, now: float, waited: bool = False) -> None:
        """Call once per frame: a knock that has waited FEAT_WAIT_S for its
        FEAT line is shown with the board's own answer."""
        knock = self._pending
        if knock is not None and (waited or now - knock.t > FEAT_WAIT_S):
            self._show(knock, now)

    def _show(self, knock: Knock, t: float) -> None:
        """Put a knock on the screen (at time `t`)."""
        if self.classifier is not None:
            amplitudes = knock.feat.amplitudes if knock.feat is not None else None
            knock.answer = self.classifier.classify(amplitudes, knock.zone, self.stream.settings)
            if knock.answer.by_classifier:
                self.classified += 1
            else:
                self.fallbacks += 1
        knock.pending = False
        self._pending = None
        self.avatar.hit(knock.shown_zone, t)
        self._not_shown.append(knock.t)

    def frame_shown(self, t: float) -> list[float]:
        """Call when a frame drawn from this state is on screen (after the
        flip). Returns the latencies in ms of the hits it showed first."""
        new = [(t - arrival) * 1000.0 for arrival in self._not_shown]
        self._not_shown.clear()
        self.latencies_ms += new
        return new

    def latency(self) -> LatencyStats | None:
        values = self.latencies_ms
        if not values:
            return None
        return LatencyStats(len(values), values[-1], statistics.median(values), max(values))

    def flash(self, now: float) -> float:
        """Brightness of the mark of the last hit: 1 when it arrives, falling
        to 0 over FLASH_S (the map keeps a faint mark after that)."""
        knock = self.last_knock
        if knock is None:
            return 0.0
        left = 1.0 - (now - knock.t) / FLASH_S
        return left * left if left > 0.0 else 0.0

    def candidates(self) -> list[int]:
        """For an uncertain last knock with its FEAT: the two sensors that
        were too close to call, largest first (with a classifier: its two
        most probable zones). Empty otherwise."""
        knock = self.last_knock
        if knock is None or knock.shown_zone is not None or knock.feat is None:
            return []
        if knock.answer is not None and knock.answer.prediction is not None:
            return knock.answer.prediction.ranking()[:2]
        return knock.feat.ranking()[:2]
