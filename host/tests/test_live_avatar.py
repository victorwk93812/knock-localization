"""Tests for live/avatar.py: the state machine, the poses and the skeleton.
Pure: the time is a number the test chooses."""

from __future__ import annotations

import math
from dataclasses import fields

import pytest

import avatar as av
from avatar import ACTION, IDLE, UNSURE, Avatar

FLOAT_FIELDS = [f.name for f in fields(av.Pose) if f.name != "mark"]


def _distance(a: av.Pose, b: av.Pose) -> float:
    return max(abs(getattr(a, n) - getattr(b, n)) for n in FLOAT_FIELDS)


def _labels(avatar: Avatar) -> list[str]:
    return [t.label() for t in avatar.transitions]


# ---------------------------------------------------------------- state machine


def test_starts_idle_and_breathes():
    avatar = Avatar(now=5.0)
    assert (avatar.state, avatar.zone, avatar.label()) == (IDLE, None, "idle")
    breaths = [avatar.pose(5.0 + 0.1 * i).breath for i in range(72)]
    assert min(breaths) < -0.95 and max(breaths) > 0.95
    assert avatar.state == IDLE and not avatar.transitions
    # A loop: after a whole number of periods it is the same pose again.
    period = 2 * av.BREATH_PERIOD_S * av.BLINK_PERIOD_S * 2.5  # 72 s: all three cycles
    assert _distance(av.idle_pose(1.3), av.idle_pose(1.3 + period)) < 1e-9
    # And it blinks now and then.
    opens = [av.idle_pose(0.01 * i).eye_open for i in range(int(av.BLINK_PERIOD_S * 100))]
    assert min(opens) < 0.2 and sum(o > 0.9 for o in opens) > 0.9 * len(opens)


@pytest.mark.parametrize("zone", range(9))
def test_hit_runs_the_action_then_returns_to_idle(zone):
    avatar = Avatar()
    avatar.hit(zone, 10.0)
    assert (avatar.state, avatar.zone) == (ACTION, zone)
    assert avatar.label() == f"{zone} {av.ACTION_NAMES[zone]}"
    duration = av.ACTION_SECONDS[zone]
    assert avatar.duration() == duration
    avatar.update(10.0 + duration - 0.001)
    assert avatar.state == ACTION
    avatar.update(10.0 + duration + 0.05)
    assert (avatar.state, avatar.zone) == (IDLE, None)
    # The change is dated at the end of the action, not at the late update.
    assert [(t.time, t.state, t.zone) for t in avatar.transitions] == [
        (10.0, ACTION, zone),
        (pytest.approx(10.0 + duration), IDLE, None),
    ]
    assert avatar.count == 2


def test_pose_alone_advances_the_state():
    avatar = Avatar()
    avatar.hit(8, 1.0)
    avatar.pose(1.0 + av.ACTION_SECONDS[8] + 1.0)
    assert avatar.state == IDLE


def test_new_hit_replaces_the_running_action_at_once():
    avatar = Avatar()
    avatar.hit(0, 1.0)
    avatar.pose(1.4)
    avatar.hit(6, 1.5)  # in the middle of the wave
    assert (avatar.state, avatar.zone, avatar.since) == (ACTION, 6, 1.5)
    # The bow runs for its full length from the new hit.
    avatar.update(1.5 + av.ACTION_SECONDS[6] - 0.01)
    assert avatar.state == ACTION
    avatar.update(1.5 + av.ACTION_SECONDS[6])
    assert avatar.state == IDLE
    assert _labels(avatar) == ["0 wave hello", "6 bow", "idle"]


def test_same_zone_again_restarts_the_action():
    avatar = Avatar()
    avatar.hit(8, 1.0)
    avatar.hit(8, 1.5)
    assert avatar.since == 1.5
    avatar.update(1.0 + av.ACTION_SECONDS[8] + 0.01)  # the first one would be over
    assert avatar.state == ACTION
    assert _labels(avatar) == ["8 jump", "8 jump"]


def test_uncertain_hit_shows_the_reaction_and_no_action():
    avatar = Avatar()
    avatar.hit(None, 2.0)
    assert (avatar.state, avatar.zone, avatar.label()) == (UNSURE, None, "not sure")
    pose = avatar.pose(2.5)
    assert pose.mark == "?" and pose.mark_alpha == pytest.approx(1.0)
    assert abs(pose.head_tilt) > 0.2
    avatar.update(2.0 + av.UNSURE_SECONDS)
    assert avatar.state == IDLE
    assert _labels(avatar) == ["not sure", "idle"]


def test_uncertain_hit_replaces_an_action_and_is_replaced_by_a_hit():
    avatar = Avatar()
    avatar.hit(2, 1.0)
    avatar.hit(None, 1.3)
    assert avatar.state == UNSURE
    avatar.hit(4, 1.6)
    assert (avatar.state, avatar.zone) == (ACTION, 4)
    assert _labels(avatar) == ["2 clap and cheer", "not sure", "4 surprised"]


def test_invalid_zone_is_refused():
    avatar = Avatar()
    for zone in (9, -1):
        with pytest.raises(ValueError):
            avatar.hit(zone, 1.0)
    assert avatar.state == IDLE


# ---------------------------------------------------------------- motion


def test_no_jump_in_the_picture_at_any_change_of_state():
    # Hit in idle, hit during an action, uncertain, the end of each reaction.
    avatar = Avatar()
    eps = 1e-4
    events = [(1.0, 5), (1.7, 8), (2.0, None), (2.4, 3), (6.0, 6)]
    checks = [t for t, _ in events] + [2.4 + av.ACTION_SECONDS[3], 6.0 + av.ACTION_SECONDS[6]]
    for t in sorted(checks):
        before = avatar.pose(t - eps)
        for when, zone in events:
            if when == t:
                avatar.hit(zone, t)
        after = avatar.pose(t + eps)
        assert _distance(before, after) < 0.02, t


def test_motion_is_smooth_frame_to_frame():
    # At 60 fps no value may leap; angles are in radians, the rest of order 1.
    avatar = Avatar()
    avatar.hit(2, 0.5)
    avatar.hit(8, 3.5)
    avatar.hit(None, 5.5)
    previous = avatar.pose(0.0)
    for i in range(1, 8 * 60):
        pose = avatar.pose(i / 60)
        # A blink is meant to be sudden; everything else is not.
        steps = {n: abs(getattr(previous, n) - getattr(pose, n)) for n in FLOAT_FIELDS if n != "eye_open"}
        assert max(steps.values()) < 0.75, (i / 60, max(steps, key=steps.get))
        previous = pose


@pytest.mark.parametrize("zone", [*range(9), None])
def test_the_first_frame_after_a_hit_already_moves(zone):
    avatar = Avatar()
    avatar.hit(zone, 1.0)
    idle = av.idle_pose(1.005)
    assert _distance(avatar.pose(1.005), idle) > 0.01  # 5 ms after the line


def _signature(zone: int) -> list[float]:
    """Joint positions over the action: what one sees from a distance."""
    out: list[float] = []
    steps = 24
    for i in range(1, steps):
        sk = av.skeleton(av.action_pose(zone, av.ACTION_SECONDS[zone] * i / steps))
        for x, y in sk.points().values():
            out += [x, y]
    return out


def test_the_nine_actions_differ_from_each_other_and_from_idle():
    signatures = {zone: _signature(zone) for zone in range(9)}
    idle = [c for _ in range(23) for p in av.skeleton(av.idle_pose(0.0)).points().values() for c in p]
    signatures["idle"] = idle

    def rms(a, b):
        return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)) / len(a))

    keys = list(signatures)
    for i, a in enumerate(keys):
        for b in keys[i + 1 :]:
            # Mean joint displacement of more than 2 % of the body height.
            assert rms(signatures[a], signatures[b]) > 0.02, (a, b)


def test_each_action_shows_what_its_name_says():
    def sk(zone, t):
        return av.skeleton(av.action_pose(zone, t))

    # 0 wave: the left hand above the head, moving sideways; the right arm down.
    xs = [sk(0, 0.5 + 0.05 * i).l_hand[0] for i in range(8)]
    wave = sk(0, 0.6)
    assert wave.l_hand[1] > wave.head[1] and wave.r_hand[1] < wave.r_shoulder[1]
    assert max(xs) - min(xs) > 0.08
    # 1 nod: the head goes down and comes back, three times; one fist is up.
    yes = sk(1, 0.6)
    assert yes.r_hand[1] > yes.r_shoulder[1] and yes.l_hand[1] < yes.l_hip[1] + 0.05
    nods = [av.action_pose(1, 0.01 * i).head_nod for i in range(170)]
    peaks = sum(1 for a, b, c in zip(nods, nods[1:], nods[2:]) if b > a and b >= c and b > 0.9)
    assert peaks == 3 and nods[0] == 0.0 and nods[-1] == 0.0
    # 2 clap and cheer: hands together first, then both above the head.
    clap = sk(2, 0.15)
    assert abs(clap.l_hand[0] - clap.r_hand[0]) < 0.08 and clap.l_hand[1] < clap.l_shoulder[1]
    cheer = sk(2, 1.9)
    assert cheer.l_hand[1] > cheer.head[1] + cheer.head_r and cheer.r_hand[1] > cheer.head[1] + cheer.head_r
    # 3 / 7 turn: mirror images, pointing to their side.
    right, left = av.action_pose(3, 0.8), av.action_pose(7, 0.8)
    assert right.turn == pytest.approx(1.0) and left.turn == pytest.approx(-1.0)
    assert av.skeleton(right).r_hand[0] > 0.35 and av.skeleton(left).l_hand[0] < -0.35
    assert av.skeleton(right).r_hand[0] == pytest.approx(-av.skeleton(left).l_hand[0])
    # 4 surprised: both hands on the head, eyes wide.
    shock = av.action_pose(4, 0.8)
    s = av.skeleton(shock)
    for hand in (s.l_hand, s.r_hand):
        assert math.dist(hand, s.head) < s.head_r + 0.04
    assert shock.eye_open > 1.3 and shock.mark == "!"
    # 5 laugh: mouth open, the body shakes.
    squash = [av.action_pose(5, 0.01 * i).squash for i in range(100)]
    assert av.action_pose(5, 0.5).mouth_open == 1.0 and max(squash) - min(squash) > 0.1
    # 6 bow: deep in the middle, upright at both ends.
    assert av.action_pose(6, 1.0).bow == pytest.approx(1.0)
    assert av.action_pose(6, 0.0).bow == 0.0 and av.action_pose(6, av.ACTION_SECONDS[6]).bow == 0.0
    assert sk(6, 1.0).head[1] < sk(6, 0.0).head[1] - 0.15
    # 8 jump: off the ground in the middle, on it at both ends.
    hops = [av.action_pose(8, 0.01 * i).hop for i in range(126)]
    assert max(hops) == pytest.approx(av.JUMP_HEIGHT, rel=0.02) and hops[0] == 0.0 and hops[-1] == 0.0
    assert sk(8, 0.5).l_foot[1] > 0.2


def test_skeleton_keeps_the_limb_lengths():
    poses = [av.idle_pose(0.3), av.unsure_pose(0.5)]
    poses += [av.action_pose(z, av.ACTION_SECONDS[z] * k / 7) for z in range(9) for k in range(8)]
    for pose in poses:
        sk = av.skeleton(pose)
        for shoulder, elbow, hand in ((sk.l_shoulder, sk.l_elbow, sk.l_hand), (sk.r_shoulder, sk.r_elbow, sk.r_hand)):
            assert math.dist(shoulder, elbow) == pytest.approx(av.UPPER_ARM)
            assert math.dist(elbow, hand) == pytest.approx(av.FOREARM)
        for side, hip, knee, foot in ((-1, sk.l_hip, sk.l_knee, sk.l_foot), (1, sk.r_hip, sk.r_knee, sk.r_foot)):
            assert math.dist(hip, knee) == pytest.approx(av.THIGH)
            assert math.dist(knee, foot) == pytest.approx(av.SHIN)
            assert foot[1] == pytest.approx(pose.hop)  # the feet are on the ground, or in the air together
            assert (knee[0] - (hip[0] + foot[0]) / 2) * side >= -1e-9  # knees bend outwards


def test_blend_end_points_and_marks():
    a, b = av.idle_pose(0.0), av.unsure_pose(0.0)
    assert av.blend(a, b, 0.0) is a and av.blend(a, b, 1.0) is b
    half = av.blend(a, b, 0.5)
    assert half.head_tilt == pytest.approx(b.head_tilt / 2)
    assert half.mark == "?" and half.mark_alpha == pytest.approx(0.5)
    fading = av.blend(b, a, 0.75)  # the mark fades out with the reaction
    assert fading.mark == "?" and fading.mark_alpha == pytest.approx(0.25)
