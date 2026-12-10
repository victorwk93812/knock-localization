"""The avatar: a state machine, its poses and its skeleton. Pure: no pygame,
no clock. Every function takes the time as an argument (seconds, any origin,
never going backwards), so the behaviour can be tested frame by frame.

    Idle (breathing loop)  --HIT:k-->  Action k  --after its duration-->  Idle
                           --HIT:?-->  Unsure    --after 1 s----------->  Idle

A new hit during an action (or during the "not sure" reaction) replaces it at
once: the display always follows the latest knock. That holds for `HIT:?` as
well, and for a second hit in the same zone, which starts the action again.
The picture never jumps: every change of state blends from the pose that was
on screen (0.12 s into an action, 0.3 s back to idle).

The nine actions (proposal 5.2), by zone:

    5 wave hello      4 nod (and a "yes" fist)      3 clap and cheer
    6 turn left       8 jump       2 turn right
    7 bow             0 laugh      1 hands on head, surprised

The table is laid out like the plate seen from above (zone 0 is the middle of
the bottom row). An action belongs to a place on the plate, not to a number.
"Left" and "right" are the viewer's: zone 2 is on the right of the plate and
the avatar turns to the right of the screen.

Layers: `Pose` (joint angles and face values) <- `action_pose` / `idle_pose`
(pose as a function of time) <- `Avatar` (which pose function is running).
`skeleton` turns a pose into points for the drawing code in render.py.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, fields, replace

IDLE = "idle"
ACTION = "action"
UNSURE = "unsure"

#: Action shown for each zone.
ACTION_NAMES = (
    "laugh", "surprised", "turn right", "clap and cheer", "nod",
    "wave hello", "turn left", "bow", "jump",
)  # fmt: skip
ACTION_SECONDS = (2.1, 1.7, 1.7, 2.4, 1.7, 2.0, 1.7, 2.1, 1.25)
UNSURE_NAME = "not sure"
UNSURE_SECONDS = 1.0

#: Blend from the pose on screen into a reaction / back into the idle loop.
BLEND_IN_S = 0.12
BLEND_IDLE_S = 0.30

BREATH_PERIOD_S = 3.6
BLINK_PERIOD_S = 4.0
BLINK_S = 0.13

# --------------------------------------------------------------------------
# Pose
# --------------------------------------------------------------------------

# Arm angles are measured from "hanging straight down", positive outwards
# (away from the body, the same for both arms): 0 down, pi/2 horizontal,
# pi straight up; negative = across the front of the body.
_HANG = (0.12, 0.05)
_YES = (0.90, 2.90)  # fist up beside the shoulder: "yes!"
_HEAD = (2.60, 3.94)  # hand on the side of the head, elbow out
_CLAP_OPEN = (0.38, -1.30)
_CLAP_SHUT = (0.27, -1.94)
_CHEER = (2.70, 2.95)
_POINT = (1.52, 1.62)
_BELLY = (0.48, -1.18)
_STRAIGHT = (0.05, 0.02)
_SHRUG = (0.22, 1.35)  # elbows in, forearms out, palms up
_BACK = (0.45, 0.25)


@dataclass(frozen=True)
class Pose:
    """Everything the drawing needs. "l" is the arm on the left of the
    screen, "r" the one on the right."""

    hop: float = 0.0  # whole figure above the ground (figure heights)
    squash: float = 0.0  # 0 standing .. 1 deep crouch
    lean: float = 0.0  # body roll about the hips, rad, + = to screen right
    bow: float = 0.0  # 0 upright .. 1 deep bow towards the viewer
    turn: float = 0.0  # -1 facing screen left .. +1 facing screen right
    breath: float = 0.0  # chest -1..1
    head_tilt: float = 0.0  # head roll, rad, + = to screen right
    head_nod: float = 0.0  # -1 chin up .. +1 chin down
    l_upper: float = _HANG[0]
    l_fore: float = _HANG[1]
    r_upper: float = _HANG[0]
    r_fore: float = _HANG[1]
    eye_open: float = 1.0  # 0 closed, 1 normal, 1.6 wide
    eye_happy: float = 0.0  # 1 = eyes drawn as arcs
    brow: float = 0.0  # 0 resting .. 1 raised
    smile: float = 0.35  # -1 .. 1 curve of the mouth
    mouth_open: float = 0.0  # 0 .. 1
    mouth_round: float = 0.0  # 1 = "O"
    mark: str = ""  # "?" or "!" beside the head
    mark_alpha: float = 0.0
    ha: float = 0.0  # "HA HA" beside the head
    spark: float = 0.0  # flash between the hands at a clap


_FLOAT_FIELDS = tuple(f.name for f in fields(Pose) if f.name != "mark")


def blend(a: Pose, b: Pose, w: float) -> Pose:
    """`a` at w = 0, `b` at w = 1. The mark is the one that is visible."""
    if w <= 0.0:
        return a
    if w >= 1.0:
        return b
    values = {n: getattr(a, n) + (getattr(b, n) - getattr(a, n)) * w for n in _FLOAT_FIELDS}
    if b.mark:
        mark, alpha = b.mark, b.mark_alpha * w if a.mark != b.mark else values["mark_alpha"]
    else:
        mark, alpha = a.mark, a.mark_alpha * (1.0 - w)
    values["mark_alpha"] = alpha
    return Pose(mark=mark, **values)


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if x < lo else hi if x > hi else x


def _smooth(x: float) -> float:
    """0 -> 1 with zero slope at both ends."""
    x = _clamp(x)
    return x * x * (3.0 - 2.0 * x)


def _ease_out(x: float) -> float:
    """0 -> 1, fastest at the start: the first frame already moves."""
    x = _clamp(x)
    return 1.0 - (1.0 - x) * (1.0 - x)


def _window(t: float, rise: float, total: float, fall: float) -> float:
    """0 -> 1 over `rise`, 1 until `total - fall`, back to 0 at `total`."""
    return min(_smooth(t / rise), _smooth((total - t) / fall))


def _arms(pose: Pose, left: tuple[float, float], right: tuple[float, float]) -> Pose:
    return replace(pose, l_upper=left[0], l_fore=left[1], r_upper=right[0], r_fore=right[1])


def _mix(a: tuple[float, float], b: tuple[float, float], w: float) -> tuple[float, float]:
    return (a[0] + (b[0] - a[0]) * w, a[1] + (b[1] - a[1]) * w)


def idle_pose(now: float) -> Pose:
    """The breathing loop. Periodic in `now`, so it never jumps."""
    breath = math.sin(2.0 * math.pi * now / BREATH_PERIOD_S)
    blink = (now % BLINK_PERIOD_S) > BLINK_PERIOD_S - BLINK_S
    hang = (_HANG[0] + 0.02 * breath, _HANG[1])
    return Pose(
        breath=breath,
        lean=0.012 * math.sin(2.0 * math.pi * now / (2.0 * BREATH_PERIOD_S)),
        l_upper=hang[0], l_fore=hang[1], r_upper=hang[0], r_fore=hang[1],
        eye_open=0.05 if blink else 1.0,
    )  # fmt: skip


def _wave(t: float) -> Pose:
    swing = math.sin(2.0 * math.pi * 2.5 * t)
    return Pose(
        lean=0.05, head_tilt=-0.10, brow=0.4, smile=0.9, mouth_open=0.35,
        l_upper=2.05, l_fore=2.85 + 0.55 * swing,
    )  # fmt: skip


def _nod(t: float) -> Pose:
    # Three nods of half a second, after a short start.
    u = (t - 0.1) / 0.5
    nod = 0.5 - 0.5 * math.cos(2.0 * math.pi * u) if 0.0 <= u < 3.0 else 0.0
    return _arms(Pose(head_nod=nod, eye_happy=1.0, smile=0.7, lean=0.02), _HANG, _YES)


def _clap_and_cheer(t: float) -> Pose:
    # Four claps in 1.2 s, then both arms up with small hops.
    cycle = (t / 0.3) % 1.0
    shut = 0.5 - 0.5 * math.cos(2.0 * math.pi * cycle)
    arm = _mix(_CLAP_OPEN, _CLAP_SHUT, shut)
    clap = _arms(Pose(smile=0.8, brow=0.3, spark=_clamp(1.0 - abs(cycle - 0.5) * 7.0)), arm, arm)
    u = t - 1.2
    shake = 0.06 * math.sin(2.0 * math.pi * 3.0 * u)
    up = (_CHEER[0] + shake, _CHEER[1] + shake)
    cheer = _arms(
        Pose(hop=0.045 * abs(math.sin(2.0 * math.pi * 2.5 * u)), eye_happy=1.0, smile=1.0, mouth_open=0.8, brow=0.5),
        up, up,
    )  # fmt: skip
    return blend(clap, cheer, _smooth(u / 0.25))


def _turn(t: float, side: float) -> Pose:
    w = _window(t, 0.22, ACTION_SECONDS[2], 0.3)
    point = _mix(_HANG, _POINT, w)
    pose = Pose(turn=side * w, lean=side * 0.03 * w, smile=0.5, brow=0.3 * w)
    return _arms(pose, _HANG, point) if side > 0 else _arms(pose, point, _HANG)


def _surprised(t: float) -> Pose:
    start = _clamp(t / 0.25)
    pose = Pose(
        hop=0.05 * math.sin(math.pi * start), lean=0.02 * math.sin(2.0 * math.pi * 7.0 * t) * (1.0 - _clamp(t / 0.6)),
        eye_open=1.6, brow=1.0, smile=0.0, mouth_open=0.75, mouth_round=1.0, mark="!", mark_alpha=1.0,
    )  # fmt: skip
    return _arms(pose, _HEAD, _HEAD)


def _laugh(t: float) -> Pose:
    shake = 0.5 + 0.5 * math.sin(2.0 * math.pi * 5.5 * t)
    pose = Pose(
        squash=0.14 * shake, breath=1.0 - 2.0 * shake, lean=0.07 * math.sin(2.0 * math.pi * 1.2 * t),
        head_nod=-0.55, eye_happy=1.0, smile=1.0, mouth_open=1.0, brow=0.4, ha=1.0,
    )  # fmt: skip
    return _arms(pose, _BELLY, _BELLY)


def _bow(t: float) -> Pose:
    w = _window(t, 0.55, ACTION_SECONDS[7] - 0.15, 0.5)
    arm = _mix(_HANG, _STRAIGHT, w)
    return _arms(Pose(bow=w, eye_open=1.0 - 0.95 * w, smile=0.45, head_nod=0.3 * w), arm, arm)


_JUMP_CROUCH_S = 0.18
_JUMP_AIR_S = 0.62
_JUMP_LAND_S = 0.22
JUMP_HEIGHT = 0.24


def _jump(t: float) -> Pose:
    air = (t - _JUMP_CROUCH_S) / _JUMP_AIR_S
    if air < 0.0:  # crouch
        w = _smooth(t / _JUMP_CROUCH_S)
        arm = _mix(_HANG, _BACK, w)
        return _arms(Pose(squash=0.8 * w, smile=0.6), arm, arm)
    if air < 1.0:  # in the air
        lift = _ease_out(air / 0.25)
        arm = _mix(_BACK, _CHEER, lift)
        pose = Pose(hop=JUMP_HEIGHT * 4.0 * air * (1.0 - air), squash=0.8 * (1.0 - lift),
                    smile=1.0, mouth_open=0.7, brow=0.6)  # fmt: skip
        return _arms(pose, arm, arm)
    w = _smooth((t - _JUMP_CROUCH_S - _JUMP_AIR_S) / _JUMP_LAND_S)  # land
    arm = _mix(_CHEER, _HANG, w)
    return _arms(Pose(squash=0.55 * math.sin(math.pi * w), smile=0.8, mouth_open=0.3 * (1.0 - w)), arm, arm)


def unsure_pose(t: float) -> Pose:
    """`HIT:?`: head tilted, a shrug and a question mark; no action."""
    pose = Pose(lean=-0.03, head_tilt=0.30, brow=0.8, smile=-0.35, mark="?", mark_alpha=1.0)
    return _arms(pose, _SHRUG, _SHRUG)


def action_pose(zone: int, t: float) -> Pose:
    """Pose of the action of `zone`, `t` seconds after it started."""
    if zone == 0:
        return _laugh(t)
    if zone == 1:
        return _surprised(t)
    if zone == 2:
        return _turn(t, +1.0)
    if zone == 3:
        return _clap_and_cheer(t)
    if zone == 4:
        return _nod(t)
    if zone == 5:
        return _wave(t)
    if zone == 6:
        return _turn(t, -1.0)
    if zone == 7:
        return _bow(t)
    if zone == 8:
        return _jump(t)
    raise ValueError(f"zone must be 0..8, got {zone!r}")


# --------------------------------------------------------------------------
# State machine
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Transition:
    time: float
    state: str
    zone: int | None

    def label(self) -> str:
        return state_label(self.state, self.zone)


def state_label(state: str, zone: int | None) -> str:
    if state == ACTION and zone is not None:
        return f"{zone} {ACTION_NAMES[zone]}"
    return UNSURE_NAME if state == UNSURE else IDLE


class Avatar:
    """Which pose function is running, and since when."""

    def __init__(self, now: float = 0.0) -> None:
        self.state = IDLE
        self.zone: int | None = None
        self.since = now
        self._from = idle_pose(now)
        self._blend_s = 0.0
        #: The latest changes of state, oldest first (for the trace and tests).
        self.transitions: deque[Transition] = deque(maxlen=512)
        #: Number of changes of state so far.
        self.count = 0

    # -- inputs -----------------------------------------------------------

    def hit(self, zone: int | None, now: float) -> None:
        """A `HIT` line arrived at `now`. `zone` None is `HIT:?`.

        Whatever is running is replaced at once."""
        if zone is not None and not 0 <= zone < len(ACTION_NAMES):
            raise ValueError(f"zone must be 0..8 or None, got {zone!r}")
        self._enter(UNSURE if zone is None else ACTION, zone, now, BLEND_IN_S)

    def update(self, now: float) -> None:
        """Go back to idle when the reaction is over."""
        if self.state != IDLE:
            end = self.since + self.duration()
            if now >= end:
                self._enter(IDLE, None, end, BLEND_IDLE_S)

    # -- outputs ----------------------------------------------------------

    def duration(self) -> float:
        """Length of the running reaction in seconds (0 for idle)."""
        if self.state == ACTION:
            return ACTION_SECONDS[self.zone]
        return UNSURE_SECONDS if self.state == UNSURE else 0.0

    def label(self) -> str:
        return state_label(self.state, self.zone)

    def pose(self, now: float) -> Pose:
        """The pose to draw at `now`."""
        self.update(now)
        target = self._target(now)
        if self._blend_s <= 0.0:
            return target
        return blend(self._from, target, _ease_out((now - self.since) / self._blend_s))

    # -- internals --------------------------------------------------------

    def _target(self, now: float) -> Pose:
        if self.state == ACTION:
            return action_pose(self.zone, now - self.since)
        if self.state == UNSURE:
            return unsure_pose(now - self.since)
        return idle_pose(now)

    def _enter(self, state: str, zone: int | None, now: float, blend_s: float) -> None:
        # The pose on screen at this instant, before anything changes.
        if self._blend_s > 0.0:
            start = blend(self._from, self._target(now), _ease_out((now - self.since) / self._blend_s))
        else:
            start = self._target(now)
        self._from = start
        self._blend_s = blend_s
        self.state, self.zone, self.since = state, zone, now
        self.transitions.append(Transition(now, state, zone))
        self.count += 1


# --------------------------------------------------------------------------
# Skeleton: pose -> points, in figure heights, origin on the ground between
# the feet, x to the right of the screen, y up.
# --------------------------------------------------------------------------

THIGH = SHIN = 0.21
HIP_Y = 0.418
HIP_HALF = 0.07
FOOT_HALF = 0.075
TORSO = 0.27
SHOULDER_HALF = 0.125
NECK = 0.035
HEAD_R = 0.115
UPPER_ARM = FOREARM = 0.15

Point = tuple[float, float]


@dataclass(frozen=True)
class Skeleton:
    hop: float
    l_foot: Point
    r_foot: Point
    l_knee: Point
    r_knee: Point
    l_hip: Point
    r_hip: Point
    l_shoulder: Point
    r_shoulder: Point
    l_elbow: Point
    r_elbow: Point
    l_hand: Point
    r_hand: Point
    chest: Point
    head: Point
    head_r: float
    head_angle: float  # roll of the head, rad, + = to screen right
    width: float  # body width factor (narrower when turned)

    def points(self) -> dict[str, Point]:
        return {f.name: getattr(self, f.name) for f in fields(self) if f.type == "Point"}


def _rot(x: float, y: float, angle: float) -> Point:
    """Rotate by `angle`, positive = clockwise on screen (towards +x)."""
    c, s = math.cos(angle), math.sin(angle)
    return (x * c + y * s, -x * s + y * c)


def _knee(hip: Point, foot: Point, side: float) -> Point:
    """Two-bone joint between hip and foot, bending outwards."""
    dx, dy = foot[0] - hip[0], foot[1] - hip[1]
    d = min(math.hypot(dx, dy), THIGH + SHIN - 1e-6)
    d = max(d, 1e-6)
    half = d / 2.0
    out = math.sqrt(max(THIGH * THIGH - half * half, 0.0))
    ux, uy = dx / d, dy / d
    # The perpendicular that points to this leg's outer side.
    nx, ny = (-uy, ux) if (-uy) * side > 0 else (uy, -ux)
    return (hip[0] + ux * half + nx * out, hip[1] + uy * half + ny * out)


def skeleton(pose: Pose) -> Skeleton:
    width = 1.0 - 0.40 * abs(pose.turn)
    hip_y = pose.hop + HIP_Y - 0.13 * _clamp(pose.squash)
    hips = {-1: (-HIP_HALF * width, hip_y), 1: (HIP_HALF * width, hip_y)}
    feet = {s: (s * FOOT_HALF * (1.0 - 0.25 * abs(pose.turn)) + 0.02 * pose.turn, pose.hop) for s in (-1, 1)}
    knees = {s: _knee(hips[s], feet[s], s) for s in (-1, 1)}

    torso = TORSO * (1.0 - 0.45 * pose.bow) * (1.0 + 0.02 * pose.breath)
    ux, uy = _rot(0.0, 1.0, pose.lean)  # up along the body
    chest = (ux * torso, hip_y + uy * torso)
    half = SHOULDER_HALF * width * (1.0 + 0.03 * pose.breath)
    shoulders, elbows, hands = {}, {}, {}
    for s, upper, fore in ((-1, pose.l_upper, pose.l_fore), (1, pose.r_upper, pose.r_fore)):
        sx, sy = _rot(s * half, 0.0, pose.lean)
        shoulders[s] = (chest[0] + sx, chest[1] + sy)
        ex, ey = _rot(s * UPPER_ARM * math.sin(upper), -UPPER_ARM * math.cos(upper), pose.lean)
        elbows[s] = (shoulders[s][0] + ex, shoulders[s][1] + ey)
        hx, hy = _rot(s * FOREARM * math.sin(fore), -FOREARM * math.cos(fore), pose.lean)
        hands[s] = (elbows[s][0] + hx, elbows[s][1] + hy)

    head_angle = pose.lean + pose.head_tilt
    head_r = HEAD_R * (1.0 + 0.06 * pose.bow)
    stem = (NECK + HEAD_R) * (1.0 - 0.5 * pose.bow) - 0.028 * pose.head_nod
    hx, hy = _rot(0.0, stem, head_angle)
    head = (chest[0] + hx + 0.02 * pose.turn, chest[1] + hy)
    return Skeleton(
        hop=pose.hop,
        l_foot=feet[-1], r_foot=feet[1], l_knee=knees[-1], r_knee=knees[1],
        l_hip=hips[-1], r_hip=hips[1], l_shoulder=shoulders[-1], r_shoulder=shoulders[1],
        l_elbow=elbows[-1], r_elbow=elbows[1], l_hand=hands[-1], r_hand=hands[1],
        chest=chest, head=head, head_r=head_r, head_angle=head_angle, width=width,
    )  # fmt: skip
