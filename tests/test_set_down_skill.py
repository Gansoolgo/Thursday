"""[종료] 그 자리에 내려놓기 — Skill (band_handover.set_down, 결정 3).

실제 설정 · 실제 팔 계산 · 가짜 팔. 실제 로봇은 움직이지 않는다.
"""

import math

import numpy as np
import pytest

from app.core.types import ObjectInfo
from app.skills import motion
from app.skills import pick_place as pk
from tests.test_put_back_skill import _held

pytestmark = pytest.mark.slow  # 실제 IK 를 푼다


def _tip(a, q):
    return np.asarray(pk.real_kinematics(a).tip(list(q[:5])), float)


@pytest.mark.parametrize(("slot", "piece", "yaw"), [("S1", "soma_t", 0.0), ("S5", "soma_l", 90.0)])
@pytest.mark.parametrize("known", [True, False])
def test_set_down_goes_straight_down_opens_and_comes_up(slot, piece, yaw, known):
    """기다리는 자리에서 쥔 채 — 조각 모양을 알든 모르든 바로 아래에 놓고 올라온다."""
    r, sk, a, held = _held(slot, piece, yaw)
    at = _tip(a, r.arms[a].read_joints())
    n = len(r.log.moves)
    res = sk.set_down(a, held if known else None, lambda: "")
    assert res.status == "SUCCESS", res.observations
    assert res.observations["released"] is True
    moves = [m.q for m in r.log.moves[n:]]
    s, kin = pk.DEFAULT_SETUPS[a], pk.real_kinematics(a)
    tips = [_tip(a, q) for q in moves]
    assert max(math.dist(t[:2], at[:2]) for t in tips) < motion.CORRIDOR_MM  # 수직으로만
    i = next(i for i, q in enumerate(moves) if math.isclose(q[motion.GRIPPER], s.open_pct))
    low = motion.held_low(kin.tip, kin.frame, held["q_grasp"], held["corners"])
    gap = float(low(moves[i][:5])[2])
    # 매트 바로 위에서 연다 (누르지 않음). 모양을 모르면 크고 깊은 조각으로 보고 더 높은 데서 연다.
    # 모를 때 40 → 42 (12/15): 팔 1 깊게 잡기 7.5mm 뒤 S1 T 가 45.8mm — 내려가며 집게가 약 20°
    # 기울어 ±75mm 상자의 먼 모서리가 먼저 매트에 닿아, 줄인 깊이 7.5 중 5.4mm 만 더 내려간다
    assert 0.0 < gap <= motion.PLACE_LIFT_MM + (2.0 if known else 42.0), gap
    assert abs(tips[-1][2] - at[2]) < 3.0  # 처음 높이로 올라왔다
    assert r.check_basic() == []


def test_set_down_is_refused_when_something_is_below():
    r, sk, a, held = _held()
    x, y, _ = _tip(a, r.arms[a].read_joints())
    below = ObjectInfo("soma_z_x", "soma_z", 0.9, (float(x), float(y), 12.5), 0.0, None)
    n = len(r.log.moves)
    res = sk.set_down(a, held, lambda: "", others=[below])
    assert res.status == "FAILED" and res.observations["stage"] == "plan"
    assert "아래에 물체" in res.observations["reason"]
    assert len(r.log.moves) == n


def test_set_down_is_refused_over_an_unknown_thing():
    """손끝 바로 아래의 모르는 물건을 '팔이 가린 자리' 로 보고 지나치지 않는다."""
    r, sk, a, held = _held()
    x, y, _ = _tip(a, r.arms[a].read_joints())
    thing = ObjectInfo("?", pk.UNKNOWN_CLS, 0.0, (float(x), float(y), 12.5), None, None)
    n = len(r.log.moves)
    res = sk.set_down(a, held, lambda: "", others=[thing])
    assert res.status == "FAILED" and "아래에 물체" in res.observations["reason"]
    assert len(r.log.moves) == n


def test_set_down_with_an_open_gripper_has_nothing_to_put_down():
    r, sk, a, held = _held()
    arm = r.arms[a]
    arm.joints = [*arm.read_joints()[:5], pk.DEFAULT_SETUPS[a].open_pct + 5.0]
    n = len(r.log.moves)
    res = sk.set_down(a, held, lambda: "")
    assert res.status == "FAILED" and "쥔 조각 없음" in res.observations["reason"]
    assert len(r.log.moves) == n


def test_set_down_stops_when_a_hand_comes_below():
    r, sk, a, held = _held()
    n = len(r.log.moves)
    res = sk.set_down(a, held, lambda: "팔 아래쪽에 손이 보임")
    assert res.failure_code == "ESTOP" and res.observations["hand_gone"]
    assert len(r.log.moves) == n and not res.observations.get("released")


def test_set_down_outside_the_arm_side_is_refused():
    """다른 팔 쪽 · 사람 쪽 위에 선 팔은 그 자리에 내려놓지 않는다."""
    r, sk, a, held = _held()
    arm, kin = r.arms[a], pk.real_kinematics(a)
    q = motion.reach_pose(kin.tip, arm.read_joints(), (150.0, 100.0, 110.0), kin.limits)
    arm.joints = [*q, arm.read_joints()[motion.GRIPPER]]
    n = len(r.log.moves)
    res = sk.set_down(a, held, lambda: "")
    assert res.status == "FAILED" and len(r.log.moves) == n


def test_set_down_is_refused_when_the_piece_would_press_the_mat(monkeypatch):
    """손목이 같이 돌아 조각 모서리가 손끝보다 더 내려가면, 도착으로 안 본다."""
    r, sk, a, held = _held()
    n, real = len(r.log.moves), motion.held_low

    def dips(*args):
        low = real(*args)
        return lambda q: low(q) - ([0.0, 0.0, 30.0] if low(q)[2] < 25.0 else [0.0, 0.0, 0.0])

    monkeypatch.setattr(motion, "held_low", dips)
    res = sk.set_down(a, held, lambda: "")
    assert res.status == "FAILED" and "매트 위 -" in res.observations["reason"], res.observations
    assert len(r.log.moves) == n


LOW = [0.0, 1.0, 3.0, 20.0, 40.0, 50.0, 60.0, 70.0, 80.0]


@pytest.mark.parametrize(
    ("slot", "piece", "yaw"),
    [("S1", "soma_t", 0.0), ("S2", "soma_l", 0.0), ("S5", "soma_l", 90.0), ("S1", "soma_v", 0.0)],
)
@pytest.mark.parametrize("known", [True, False])
def test_set_down_works_from_the_height_it_was_picked_at(slot, piece, yaw, known):
    """들어 올리기 전에 선 팔도 그 자리에서 놓는다. 이미 매트에 닿은 조각은 더 내리지 않는다."""
    for up in LOW:
        r, sk, a, held = _held(slot, piece, yaw)
        arm, kin = r.arms[a], pk.real_kinematics(a)
        q = [float(v) for v in held["q_grasp"][:5]]
        if up:
            q = motion.lift_pose(kin.tip, q, up, kin.limits)
        arm.joints = [*q, arm.read_joints()[motion.GRIPPER]]
        n, z0 = len(r.log.moves), _tip(a, q)[2]
        res = sk.set_down(a, held if known else None, lambda: "")
        assert res.status == "SUCCESS", (up, res.observations)
        moves = [m.q for m in r.log.moves[n:]]
        low = motion.held_low(kin.tip, kin.frame, held["q_grasp"], held["corners"])
        floor = min(1.0, float(low(q)[2]))
        assert min(float(low(m[:5])[2]) for m in moves) >= floor - 0.1, up  # 매트를 누르지 않음
        assert _tip(a, moves[-1])[2] >= z0 - 1.0  # 놓은 것을 치지 않게 올라왔다
