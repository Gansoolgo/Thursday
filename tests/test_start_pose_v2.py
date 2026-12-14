"""팔이 확인 범위 밖에서 시작해 못 움직일 때, 사람이 할 일을 말로 알려 준다 (가짜 팔)."""

from dataclasses import replace

import pytest

from app.core import brain as br
from app.core.types import ObjectInfo, PlanStep, RobotState, SafetyState, Slot, WorldState
from app.hw.mock_robot import MockJointArm
from app.skills import ik, motion
from app.skills import pick_place as pk

OPEN = 40.0
# 12/04 실물 팔 1 시작 관절 (확인 범위 안)
START_1204 = [-32.0, 29.2, -16.3, 86.5, -36.3, 39.7]
STEP = PlanStep("pick_place", "P", "D")


def _world():
    objs = [ObjectInfo("P", "soma_l", 0.9, (175.0, 325.0, 12.5), 0.0, None)]
    slots = {"D": Slot("D", "storage", (215.0, 365.0, 0.0), (50.0, 50.0), None)}
    robots = {a: RobotState("IDLE", True, None) for a in ("follower_1", "follower_2")}
    return WorldState("t", 0.0, objs, slots, robots, [], SafetyState(False, False), True)


def _skill(arms, setups=None):
    return pk.PickPlaceSkill(
        arms,
        setups or {"follower_1": pk.DEFAULT_SETUPS["follower_1"]},
        danger=lambda _a: lambda: "",
        posture=pk.canonical_posture,
        allow_unverified=True,
    )


def _base_pose_arm():
    # 매트 (175, 325) 위 준비 자세에서 시작하는 팔 — 확인 범위 안
    q = ik.mat_to_joints("follower_1", 175.0, 325.0, motion.ABOVE_MM, 0.0)
    assert q is not None
    return MockJointArm([*q.q_deg, OPEN])


@pytest.mark.slow
def test_default_arm_pose_is_start_outside_and_never_moves():
    arm = MockJointArm([0.0, 0.0, 0.0, 0.0, 0.0, OPEN])  # 가짜 팔 기본 자세
    sk = _skill({"follower_1": arm})
    r = sk.execute(STEP, _world())
    assert (r.status, r.failure_code) == ("FAILED", "OUT_OF_REACH")
    assert arm.sent == []
    out = r.observations["start_outside"]
    assert list(out) == ["follower_1"] and len(out["follower_1"]["tip_mm"]) == 3
    # 사람에게는 할 일을 말로
    said = br._skill_why(r)
    assert "팔 1" in said and "확인 범위 밖" in said and "원격조작" in said
    assert "OUT_OF_REACH" not in said


@pytest.mark.slow
def test_1204_start_joints_still_go_ahead():
    arm = MockJointArm(START_1204)
    sk = _skill({"follower_1": arm})
    r = sk.execute(STEP, _world())
    assert "start_outside" not in (r.observations or {})
    assert r.failure_code != "OUT_OF_REACH" and arm.sent  # move_joints 까지 감


def test_far_slot_out_of_reach_is_not_start_outside():
    arm = _base_pose_arm()
    sk = _skill({"follower_1": arm})
    w = _world()
    w.slots["D"] = Slot("D", "storage", (900.0, 900.0, 0.0), (50.0, 50.0), None)
    r = sk.execute(STEP, w)
    assert r.failure_code == "OUT_OF_REACH" and "start_outside" not in r.observations
    assert br._skill_why(r).startswith("OUT_OF_REACH")  # 예전 문구 그대로
    assert arm.sent == []


def test_arm2_only_says_no_checked_area():
    # 팔 2 도 #203 부터 확인 범위가 있다 → 범위 없는 팔 안내는 범위를 일부러 지워서 본다
    arm2 = MockJointArm(START_1204)
    no_area = replace(pk.DEFAULT_SETUPS["follower_2"], area=None)
    sk = _skill({"follower_2": arm2}, {"follower_2": no_area})
    r = sk.execute(STEP, _world())
    assert r.failure_code == "OUT_OF_REACH" and arm2.sent == []
    assert r.observations["no_area_arms"] == ["follower_2"]
    assert br._skill_why(r) == "팔 2는 아직 확인 범위가 없어 움직이지 않아요."


# ---------- Codex R6 반영 ----------
def test_taught_hand_over_keeps_start_outside_reason():
    """R6-F7: 가르친 전달 자세 경로에서도 출발 범위 밖 이유가 사라지지 않는다."""
    from test_pick_place_skill import CHECKED, GIVE, piece, taught_skill, world
    from test_pick_place_skill import OPEN as OP

    sk = taught_skill()
    sk.arms["follower_1"] = MockJointArm([0.0, 0.0, 80.0, 0.0, 0.0, OP])  # 확인 범위 밖 출발
    assert motion.inside(CHECKED, 175.0, 320.0)
    r = sk.execute(GIVE, world(objs=[piece(cls="soma_t", x=175.0, y=320.0)]))
    assert r.failure_code == "OUT_OF_REACH" and sk.arms["follower_1"].sent == []
    assert list(r.observations["start_outside"]) == ["follower_1"]
    assert "팔 1" in br._skill_why(r)


def test_only_a_start_point_outside_counts_as_start_outside():
    """R6-F8: 시작점은 안이고 지나는 길 중간만 밖이면 '팔을 옮기라'는 안내가 아니다."""
    area = ((0.0, 100.0), (0.0, 100.0))
    mid_out = [(50.0, 50.0, 80.0), (50.0, 300.0, 80.0), (60.0, 60.0, 80.0)]
    try:
        motion._start_area_problem("출발→A 위", mid_out, area)
    except motion.StartOutsideArea:
        raise AssertionError("시작점이 안인데 시작 자세 안내가 됨") from None
    except ValueError:
        pass  # 길 거절은 그대로 (일반 ValueError)
    else:  # 이 함수는 시작점이 밖일 때만 던지고, 길 거절은 뒤의 일반 검사가 맡는다
        assert motion.area_problem(mid_out, area)
    start_out = [(500.0, 500.0, 80.0), (50.0, 50.0, 80.0)]
    try:
        motion._start_area_problem("출발→A 위", start_out, area)
    except motion.StartOutsideArea as e:
        assert e.tip_mm == (500.0, 500.0, 80.0)
    else:
        raise AssertionError("시작점이 밖인데 안 던짐")
