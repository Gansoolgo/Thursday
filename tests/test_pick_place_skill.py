"""#10 pick_place · hand_over Skill — 팔 고르기 · 놓는 자리 · 실패 코드 · 결과 확인 (가짜 팔)."""

import math
from dataclasses import replace
from unittest import mock

import numpy as np
import pytest
import yaml

from app.core.layout import SLOTS_SOMA
from app.core.types import (
    HandInfo,
    ObjectInfo,
    PlanStep,
    RobotState,
    SafetyState,
    Slot,
    WorldState,
)
from app.hw.mock_robot import MockJointArm, make_mock_joint_arms
from app.skills import ik, motion
from app.skills import pick_place as pk

WHOLE = ((0.0, 600.0), (0.0, 450.0))
OPEN, CLOSE = 40.0, 5.0
START = [300.0, 300.0, 80.0, 0.0, 0.0, OPEN]  # 가짜 IK 에서는 (x, y, z, yaw, 0, 집게)


def fake_kin(_arm_id):
    """매트 x, y, z 를 관절값처럼 쓰는 가짜 계산 (집게 축 고정)."""

    def solve(x, y, z, yaw, seed, down):
        return (x, y, z, yaw, 0.0)

    return pk.Kinematics(
        solve,
        lambda q: (np.array([1.0, 0.0]), np.array([0.0, 1.0])),
        lambda q: np.array([q[0], q[1], q[2]], float),
        None,  # 관절 자리에 매트 좌표 → 관절 범위는 보지 않음
        lambda q: np.eye(3),  # 집게는 늘 수직 (기울지 않음)
    )


class EstopAt(MockJointArm):
    """n 번째 명령에서 정지가 눌린 팔."""

    def __init__(self, n, **kw):
        super().__init__(START, **kw)
        self.n = n

    def move_joints(self, target, speed_pct=20, should_stop=None):
        if len(self.sent) + 1 == self.n:
            self.stop()
        return super().move_joints(target, speed_pct, should_stop)


def arm(**kw):
    # 놓으면 조각이 빠진다 — 칸에 놓고 빠진 뒤 빈 집게 닫기 (shut, 12/09) 가 다 닫힌다
    kw.setdefault("release_on_open", True)
    return MockJointArm(START, **kw)


def setup(**kw):
    base = dict(
        open_pct=OPEN,
        close_pct=CLOSE,
        area=WHOLE,
        speed_pct=10.0,
        grasp_shift=(0.0, 0.0),
        mat_bias=(0.0, 0.0),
    )
    return pk.ArmSetup(**{**base, **kw})


def piece(cls="soma_l", x=150.0, y=330.0, z=12.5, yaw=0.0, slot=None, oid="L0"):
    return ObjectInfo(oid, cls, 0.9, (x, y, z), yaw, slot)


def world(objs=None, slots=None, robots=None, estop=False, valid=True, hands=None):
    objs = objs or [piece()]
    slots = slots or {
        "2": Slot("2", "storage", (215.0, 365.0, 0.0), (50.0, 50.0), None),
        "H1": Slot("H1", "handover", (60.0, 130.0, 0.0), (50.0, 50.0), None),
        "H2": Slot("H2", "handover", (520.0, 130.0, 0.0), (50.0, 50.0), None),
    }
    robots = robots or {a: RobotState("IDLE", True, None) for a in ("follower_1", "follower_2")}
    return WorldState("t", 0.0, objs, slots, robots, hands or [], SafetyState(estop, False), valid)


def skill(cls=pk.PickPlaceSkill, arms=None, setups=None, observe=None, **kw):
    arms = arms or {"follower_1": arm(), "follower_2": arm()}
    setups = setups or {a: setup() for a in arms}
    kw.setdefault("posture", pk.canonical_posture)
    if cls is pk.HandOverSkill:
        kw.setdefault("handover_poses", {})  # 저장소의 가르친 자세 파일과 상관없이
    kw.setdefault("allow_unverified", observe is None)
    kw.setdefault("kinematics", fake_kin)
    return cls(arms, setups, observe, danger=lambda _a: lambda: "", **kw)


PICK = PlanStep("pick_place", "L0", "2")
GIVE = PlanStep("hand_over", "L0", None)
GIVE_P = PlanStep("hand_over", "P", None)


def test_pick_place_success_moves_piece_center_to_slot():
    sk = skill()
    w = world()
    choice, _ = sk.choose(PICK, w, w.objects[0])
    r = sk.execute(PICK, w)
    assert r.status == "SUCCESS" and r.failure_code is None
    assert r.observations["arm"] == "follower_1"  # 물건 (150, 330) 에 더 가까운 팔
    assert r.observations["placed_on"] == "2" and r.observations["verified"] is False
    a = sk.arms["follower_1"]
    assert len(a.sent) == 9 and sk.arms["follower_2"].sent == []
    # 놓고 B 위로 빠진 뒤 그 자리에서 빈 집게를 닫는다 (12/09)
    assert a.sent[-1][:5] == a.sent[-2][:5] and (a.sent[-2][5], a.sent[-1][5]) == (OPEN, CLOSE)
    assert motion.grip_state(a) == motion.GRIP_EMPTY  # 놓기를 확인한 빈 집게
    # 잡는 점과 무게중심의 차이를 그대로 옮겨 놓는다 → 무게중심이 칸 가운데
    g = choice.grasp
    down_b = a.sent[5]
    assert down_b[0] == pytest.approx(215.0 + g.center_mm[0] - 150.0)
    assert down_b[1] == pytest.approx(365.0 + g.center_mm[1] - 330.0)
    assert down_b[2] == pytest.approx(g.center_mm[2] + motion.PLACE_LIFT_MM)


@pytest.mark.parametrize(
    ("w", "step", "code", "status"),
    [
        (world(estop=True), PICK, "ESTOP", "HOLD"),
        (world(valid=False), PICK, "STATE_INVALID", "HOLD"),
        (world(), PlanStep("pick_place", "없음", "2"), "OBJECT_NOT_FOUND", "FAILED"),
        (world(), PlanStep("pick_place", "L0", "9"), "STATE_INVALID", "HOLD"),
        (world(), PlanStep("hand_over", "L0", None), "UNKNOWN_SKILL", "FAILED"),
        (world(objs=[piece(cls="block_blue")]), PICK, "GRASP_FAILED", "FAILED"),
        (world(objs=[piece(yaw=None)]), PICK, "GRASP_FAILED", "FAILED"),
        (
            world(robots={a: RobotState("MOVING", True, None) for a in ik.CALIB_MAT}),
            PICK,
            "ARM_CONFLICT",
            "FAILED",
        ),
    ],
)
def test_precondition_codes_and_no_motion(w, step, code, status):
    sk = skill()
    assert sk.check_precondition(step, w) == code
    r = sk.execute(step, w)
    assert (r.status, r.failure_code) == (status, code)
    assert all(a.sent == [] for a in sk.arms.values())


def test_occupied_slot():
    w = world()
    w.slots["2"].occupied_by = "다른 조각"
    assert skill().check_precondition(PICK, w) == "SLOT_OCCUPIED"


def test_busy_near_arm_lets_other_arm_work():
    w = world(
        robots={
            "follower_1": RobotState("MOVING", True, None),
            "follower_2": RobotState("IDLE", True, None),
        }
    )
    r = skill().execute(PICK, w)
    assert r.status == "SUCCESS" and r.observations["arm"] == "follower_2"


NEAR_F1 = (100.0, 420.0, 60.0)  # 팔 1 받침 앞 (로봇 구역)


def test_hand_in_robot_zone_stops_only_the_near_arm():
    """NEW(R3): 로봇 구역의 손에 가까운 팔은 쓰지 않고, 먼 팔이 한다 (interfaces 5장)."""
    sk = skill()
    r = sk.execute(PICK, world(hands=[HandInfo(NEAR_F1, False, "robot")]))
    assert r.status == "SUCCESS" and r.observations["arm"] == "follower_2"
    assert sk.arms["follower_1"].sent == []


def test_hand_near_the_only_usable_arm_waits_without_motion():
    sk = skill(setups={"follower_1": setup(), "follower_2": setup(area=None)})
    w = world(hands=[HandInfo(NEAR_F1, True, "robot")])
    assert sk.check_precondition(PICK, w) == "ARM_CONFLICT"
    r = sk.execute(PICK, w)
    assert r.failure_code == "ARM_CONFLICT"
    assert all(a.sent == [] for a in sk.arms.values())


def test_hand_in_human_zone_is_ignored():
    sk = skill()
    r = sk.execute(PICK, world(hands=[HandInfo((150.0, 60.0, 60.0), False, "human")]))
    assert r.status == "SUCCESS" and r.observations["arm"] == "follower_1"


def test_arm_without_checked_area_is_never_used():
    sk = skill(setups={"follower_1": setup(area=None), "follower_2": setup()})
    r = sk.execute(PICK, world())
    assert r.observations["arm"] == "follower_2"
    assert sk.arms["follower_1"].sent == []


def test_out_of_area_is_out_of_reach_before_ik():
    small = ((100.0, 200.0), (300.0, 350.0))  # 조각은 안, 칸 2 (215, 365) 는 밖
    sk = skill(setups={"follower_1": setup(area=small), "follower_2": setup(area=small)})
    assert sk.check_precondition(PICK, world()) == "OUT_OF_REACH"
    r = sk.execute(PICK, world())
    assert (r.status, r.failure_code) == ("FAILED", "OUT_OF_REACH")
    assert all(a.sent == [] for a in sk.arms.values())


def test_drop_point_outside_area_is_out_of_reach_with_reasons():
    # 칸 가운데는 범위 안이지만 놓는 점(잡는 칸)이 범위 밖으로 나간다
    tight = ((100.0, 216.0), (300.0, 366.0))
    sk = skill(setups={"follower_1": setup(area=tight), "follower_2": setup(area=tight)})
    r = sk.execute(PICK, world())
    assert r.failure_code == "OUT_OF_REACH"
    assert any("범위 밖" in t for t in r.observations["reasons"])


def test_unchecked_low_height_is_refused():
    sk = skill(
        setups={"follower_1": setup(min_grasp_z=30.0), "follower_2": setup(min_grasp_z=30.0)}
    )
    r = sk.execute(PICK, world())
    assert r.failure_code == "OUT_OF_REACH"
    assert any("미확인" in t for t in r.observations["reasons"])


# ---------- Codex 리뷰 반영 (12/04) ----------
def test_does_not_release_a_stop_pressed_before_start():
    """F1: 계획하는 동안 눌린 정지를 Skill 이 풀면 안 된다."""
    arms = {"follower_1": arm(), "follower_2": arm()}
    for a in arms.values():
        a.stop()
    r = skill(arms=arms).execute(PICK, world())
    assert (r.status, r.failure_code) == ("HOLD", "ESTOP")
    assert all(a.stopped and a.sent == [] for a in arms.values())


def test_default_posture_only_knows_flip_symmetric_flat_pieces():
    """F2: 기본(flat_posture)은 V · T 가 누운 경우만. L · Z · P 나 세워진 조각은 잡지 않는다."""
    sk = skill(posture=pk.flat_posture)
    assert sk.check_precondition(PICK, world()) == "GRASP_FAILED"  # L: 뒤집으면 거울 모양
    t = world(objs=[piece(cls="soma_t")])
    assert sk.check_precondition(PICK, t) is None
    standing = world(objs=[piece(cls="soma_v", z=25.0)])  # 두 칸 높이로 선 V
    assert sk.check_precondition(PICK, standing) == "GRASP_FAILED"
    p = world(objs=[piece(cls="soma_p", z=25.0)])
    assert sk.check_precondition(PICK, p) == "GRASP_FAILED"


def test_canonical_posture_checks_height():
    assert pk.canonical_posture(piece(cls="soma_p", z=25.0)) == pk.grasp.SHAPES["soma_p"]
    assert pk.canonical_posture(piece(cls="soma_l", z=25.0)) is None  # 누운 L 은 높이 12.5


def test_posture_hook_cells_are_used():
    seen = []

    def from_vision(obj):
        seen.append(obj.id)
        return ((0, 0, 0), (1, 0, 0), (0, 1, 0))  # 비전이 준 자세 칸 (V 모양)

    r = skill(posture=from_vision).execute(PICK, world())
    assert r.status == "SUCCESS" and seen
    assert all(c[2] == 0 for c in r.observations["grasp_cells"])


def test_posture_hook_cannot_skip_height_check():
    """C1: 비전 posture 가 누운 칸을 줘도 물건이 다른 조각 위(가운데 z 37.5)면 잡지 않는다."""

    def from_vision(_obj):
        return ((0, 0, 0), (1, 0, 0), (0, 1, 0))

    sk = skill(posture=from_vision)
    stacked = world(objs=[piece(cls="soma_v", z=37.5)])
    assert sk.check_precondition(PICK, stacked) == "GRASP_FAILED"
    r = sk.execute(PICK, stacked)
    assert (r.status, r.failure_code) == ("FAILED", "GRASP_FAILED")
    assert all(a.sent == [] for a in sk.arms.values())


# 누운 V · T 의 윤곽 (자기 칸 좌표, 반시계) — 비전 마스크 대신
OUTLINE = {
    "soma_v": [(0, 0), (2, 0), (2, 1), (1, 1), (1, 2), (0, 2)],
    "soma_t": [(0, 0), (3, 0), (3, 1), (2, 1), (2, 2), (1, 2), (1, 1), (0, 1)],
}


@pytest.mark.parametrize("cls", ["soma_v", "soma_t"])
@pytest.mark.parametrize("yaw", [0.0, 37.0, 90.0, 180.0, -120.0])
def test_vision_yaw_with_flat_posture_grasps_the_real_cells(cls, yaw):
    """F2: 비전(fit_piece)이 준 위치 · yaw 를 flat_posture 칸에 쓰면 잡는 점이 실제 칸 위에 온다.

    비전과 잡기의 칸 기준이 180° 어긋나면 잡는 점이 수십 mm 빗나간다.
    """
    pytest.importorskip("cv2")
    from app.vision import soma_pose

    cells = pk.grasp.SHAPES[cls]
    c0 = np.mean([(c[0] + 0.5, c[1] + 0.5) for c in cells], axis=0)
    a = np.radians(yaw)
    rot = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])

    def to_mat(p):
        return (np.asarray(p, float) - c0) * pk.CUBE_MM @ rot.T + np.array([200.0, 320.0])

    fit = soma_pose.fit_piece(to_mat(OUTLINE[cls]), cls, pk.CUBE_MM)[0]
    assert fit.layers == 1
    obj = piece(cls=cls, x=fit.pose_mm[0], y=fit.pose_mm[1], z=fit.pose_mm[2], yaw=fit.yaw_deg)
    got = pk.flat_posture(obj)
    assert got is not None
    grasps = pk.grasp.plan_grasps(got, obj.pose_mm[:2], obj.yaw_deg, pk.CUBE_MM, 35.0)
    assert grasps
    for g in grasps:
        want = np.mean([to_mat((c[0] + 0.5, c[1] + 0.5)) for c in g.cells], axis=0)
        assert np.hypot(*(np.asarray(g.center_mm[:2]) - want)) < 2.0, (g.cells, g.center_mm, want)


def test_without_observation_result_is_hold_not_success():
    """F3: 카메라로 확인하지 못하면 SUCCESS 가 아니라 HOLD (사람 확인)."""
    sk = skill(allow_unverified=False)
    r = sk.execute(PICK, world())
    assert (r.status, r.failure_code) == ("HOLD", "STATE_INVALID")
    assert r.observations["verified"] is False and len(sk.arms["follower_1"].sent) == 9


def test_invalid_observation_is_not_trusted():
    bad = world(objs=[piece(x=215.0, y=365.0, slot="2")], valid=False)
    r = skill(observe=lambda: bad).execute(PICK, world())
    assert (r.status, r.failure_code) == ("HOLD", "STATE_INVALID")


def test_default_hand_over_is_out_of_reach_without_motion():
    """F4: 기본 설정(팔 1 확인 범위 y 260~375)에 가르친 자세가 없으면 전달 칸 (y 145) 에 못 간다."""
    a1 = MockJointArm()
    sk = pk.HandOverSkill({"follower_1": a1, "follower_2": MockJointArm()}, handover_poses={})
    w = world(objs=[piece(cls="soma_t")])
    assert sk.check_precondition(GIVE, w) == "OUT_OF_REACH"
    r = sk.execute(GIVE, w)
    assert (r.status, r.failure_code) == ("FAILED", "OUT_OF_REACH") and a1.sent == []


def test_shared_mock_runs_whole_skill():
    """F5: 공용 mock (make_mock_joint_arms) 으로 Skill 전체가 돈다."""
    arms = make_mock_joint_arms()
    for a in arms.values():
        a.joints = list(START)
    r = skill(arms=arms).execute(PICK, world())
    assert r.status == "SUCCESS" and len(arms["follower_1"].sent) == 9


def test_disconnected_arm_during_planning_is_a_reason_not_a_crash():
    arms = {"follower_1": MockJointArm(START, connected=False), "follower_2": arm()}
    r = skill(arms=arms).execute(PICK, world())
    assert r.observations["arm"] == "follower_2"


def test_hand_over_tries_next_handover_slot():
    """F6: 가까운 전달 칸이 범위 밖이면 다음 빈 전달 칸으로."""
    right_only = ((0.0, 600.0), (100.0, 450.0))
    w = world(
        slots={
            "H1": Slot("H1", "handover", (60.0, 60.0, 0.0), (50.0, 50.0), None),  # y 60 범위 밖
            "H2": Slot("H2", "handover", (520.0, 130.0, 0.0), (50.0, 50.0), None),
        }
    )
    sk = skill(
        pk.HandOverSkill, arms={"follower_1": arm()}, setups={"follower_1": setup(area=right_only)}
    )
    r = sk.execute(GIVE, w)
    assert r.status == "SUCCESS" and r.observations["placed_on"] == "H2"


def test_piece_already_in_target_slot_is_noop():
    """F7: 이미 목표 칸에 있으면 움직이지 않고 성공."""
    w = world(objs=[piece(x=215.0, y=365.0, slot="2")])
    w.slots["2"].occupied_by = "L0"
    sk = skill()
    r = sk.execute(PICK, w)
    assert r.status == "SUCCESS" and r.observations.get("noop") is True
    assert all(a.sent == [] for a in sk.arms.values())
    # 그 칸이 어느 팔의 확인 범위에도 없어도 (움직이지 않으니) 성공
    far = skill(setups={a: setup(area=((0.0, 50.0), (0.0, 50.0))) for a in sk.arms})
    assert far.check_precondition(PICK, w) is None
    r = far.execute(PICK, w)
    assert r.status == "SUCCESS" and r.observations.get("noop") is True
    assert all(a.sent == [] for a in far.arms.values())


def test_missed_grasp_is_grasp_failed_and_stops():
    arms = {"follower_1": arm(piece_grip=None), "follower_2": arm(piece_grip=None)}
    r = skill(arms=arms).execute(PICK, world())
    assert r.status == "FAILED" and r.failure_code == "GRASP_FAILED"
    assert r.observations["run_status"] == "MISSED" and arms["follower_1"].stops == 1


def test_estop_during_run_is_hold():
    arms = {"follower_1": EstopAt(3), "follower_2": arm()}
    r = skill(arms=arms).execute(PICK, world())
    assert r.status == "HOLD" and r.failure_code == "ESTOP"
    assert arms["follower_1"].stopped


def test_exception_stops_arm_even_if_stop_fails():
    class Broken(MockJointArm):
        def move_joints(self, *a, **k):
            raise OSError("포트 끊김")

        def stop(self):
            super().stop()
            raise OSError("정지도 실패")

    arms = {"follower_1": Broken(START), "follower_2": arm()}
    r = skill(arms=arms).execute(PICK, world())
    assert (r.status, r.failure_code) == ("HOLD", "STATE_INVALID")
    assert "포트 끊김" in r.observations["error"] and arms["follower_1"].stops == 1


def _seen_at(x, y):
    return lambda: world(objs=[piece(x=x, y=y, slot="2")])


def test_observe_confirms_placement():
    r = skill(observe=_seen_at(220.0, 360.0)).execute(PICK, world())
    assert r.status == "SUCCESS" and r.observations["verified"] is True


def test_observe_outside_slot_is_place_mismatch():
    r = skill(observe=_seen_at(260.0, 365.0)).execute(PICK, world())
    assert r.status == "FAILED" and r.failure_code == "PLACE_MISMATCH"


def test_observe_object_missing_is_place_mismatch():
    r = skill(observe=lambda: world(objs=[piece(oid="다른 것")])).execute(PICK, world())
    assert r.failure_code == "PLACE_MISMATCH" and r.observations["verified"] is True


def test_hand_over_uses_handover_slot_near_the_arm():
    r = skill(pk.HandOverSkill).execute(GIVE, world())
    assert r.status == "SUCCESS"
    assert (r.observations["arm"], r.observations["placed_on"]) == ("follower_1", "H1")
    right = world(objs=[piece(x=450.0)])
    r = skill(pk.HandOverSkill).execute(GIVE, right)
    assert (r.observations["arm"], r.observations["placed_on"]) == ("follower_2", "H2")


def test_hand_over_full_or_missing_handover():
    w = world()
    for k in ("H1", "H2"):
        w.slots[k].occupied_by = "x"
    sk = skill(pk.HandOverSkill)
    r = sk.execute(GIVE, w)
    # 시나리오 A6: 전달 칸이 다 찬 것은 팔 범위 문제가 아니다 — 움직이지 않고 SLOT_OCCUPIED
    assert (r.status, r.failure_code) == ("FAILED", "SLOT_OCCUPIED")
    assert r.observations.get("stage") == "precondition"
    assert all(a.sent == [] for a in sk.arms.values())
    no_h = world(slots={"2": Slot("2", "storage", (215.0, 365.0, 0.0), (50.0, 50.0), None)})
    assert skill(pk.HandOverSkill).check_precondition(GIVE, no_h) == "STATE_INVALID"


def test_default_setups_use_only_checked_values():
    assert pk.DEFAULT_SETUPS["follower_1"].area == motion.CHECKED_AREA["follower_1"]
    assert pk.DEFAULT_SETUPS["follower_1"].slot_grips is None
    # 12/14 실물: 회색 집게가 T 를 놓쳐 깊이 문다 (손끝 12.5 → 5mm) · 세게 쥔다
    assert pk.DEFAULT_SETUPS["follower_1"].grasp_lower_mm == 7.5
    assert pk.DEFAULT_SETUPS["follower_1"].squeeze_pct == 10.0
    s = pk.DEFAULT_SETUPS["follower_2"]  # 12/09 전달 칸 시험 값 (S7 · S4 → H2)
    assert s.area == motion.CHECKED_AREA["follower_2"]  # 12/14 넓힘
    assert all(pk.DEFAULT_SETUPS[a].tip_fix is motion.TIP_FIX[a] for a in motion.TIP_FIX)
    # 12/16: 사용자가 손으로 맞춘 연 값 (팔 1 21.3 · 팔 2 22.7)
    assert pk.DEFAULT_SETUPS["follower_1"].open_pct == 21.3
    assert (s.open_pct, s.close_pct, s.squeeze_pct) == (22.7, 5.0, 5.0)
    assert s.mat_bias == (-9.0, 3.0) and s.grasp_shift == (0.0, -13.0) and s.min_grasp_z is None
    # 12/16: mat_bias 는 위치별 보정 기준 자리의 팔 어긋남과 같다 (방향 따라 달라지는 값 X)
    for arm_id, fix in motion.TIP_FIX.items():
        err = fix.err(*fix.ref)
        assert np.hypot(*(err - np.asarray(pk.DEFAULT_SETUPS[arm_id].mat_bias))) < 0.5, arm_id
    assert s.grasp_lower_mm == 3.0
    assert s.slot_grips is None  # 12/09 부터 팔 1 처럼 확인 범위 안 아무 방향
    # 시험 도구의 재기 · 칸 사이 옮기기 (아무 자리 · 높이) 는 그대로 막는다
    assert motion.LOW_Z_UNCHECKED_MM == {"follower_2": 30.0}
    # 12/04 칸별 값은 그대로 남겨 둔다 (칸별 제한이 다시 필요하면 slot_grips 로 준다)
    front, side = (
        pk.SlotGrip(90.0, -8.0, 9.0, (390.0, 370.0)),
        pk.SlotGrip(0.0, -2.0, 11.0, (390.0, 290.0)),
    )
    s5 = (
        pk.SlotGrip(90.0, -8.0, 9.0, (470.0, 370.0)),
        pk.SlotGrip(0.0, -2.0, 11.0, (470.0, 370.0)),
    )
    assert pk.FOLLOWER_2_GRIPS == {"S4": (front,), "S5": s5, "S6": (side,)}
    assert pk.SLOT_GRIP_NEAR_MM == 10.0


def test_grasp_lower_lowers_only_setups_without_slot_grips():
    slots = _soma_slots()
    a = motion.Spot(430.0, 330.0, 0.0)
    lowered = replace(pk.DEFAULT_SETUPS["follower_1"], grasp_lower_mm=3.0)
    assert pk._measured(lowered, slots, a, 12.5, "집는 곳")[0] == pytest.approx(9.5)
    unlowered = replace(pk.DEFAULT_SETUPS["follower_1"], grasp_lower_mm=0.0)
    assert pk._measured(unlowered, slots, a, 12.5, "집는 곳")[0] == 12.5
    # 12/14 팔 1 기본값은 7.5 낮춤 → 5mm
    assert pk._measured(pk.DEFAULT_SETUPS["follower_1"], slots, a, 12.5, "집는 곳")[0] == 5.0
    # 칸별 값이 있으면 그 칸 값 (grasp_lower 를 또 빼지 않음)
    gz, _ = pk._measured(ARM2_SLOT_SETUP, slots, motion.Spot(390.0, 370.0, 90.0), 12.5, "집는 곳")
    assert gz == 9.0


def test_grasp_lower_is_checked_against_min_grasp_z_after_lowering():
    """[Codex F4] 하한은 낮춘 뒤 높이로 본다: 하한 12 · 낮춤 3 이면 바닥층 12.5 → 9.5 라 거절."""
    s = pk.ArmSetup(90.0, 5.0, None, min_grasp_z=12.0, grasp_lower_mm=3.0)
    with pytest.raises(ValueError, match="9.5mm"):
        pk._measured(s, {}, motion.Spot(430.0, 330.0, 0.0), 12.5, "집는 곳")
    assert pk._measured(s, {}, motion.Spot(430.0, 330.0, 0.0), 25.0, "집는 곳")[0] == 22.0


@pytest.mark.parametrize("bad", [-0.5, 7.6, float("nan"), float("inf")])
def test_grasp_lower_must_stay_within_measured_height(bad):
    with pytest.raises(ValueError, match="grasp_lower_mm"):
        replace(pk.DEFAULT_SETUPS["follower_2"], grasp_lower_mm=bad)
    # 12/14 3.5 → 7.5: 손끝 5mm = motion.height_problem 하한 (사용자 결정 "매트 긁어도 됨")
    assert pk.GRASP_LOWER_MAX_MM == 7.5


@pytest.mark.parametrize(
    ("obj_xy", "dst"),
    [
        ((385.0, 342.0), "S5"),  # S4 칸 안 · 확인 범위 안이지만 집어 본 (390, 370) 에서 28mm
        ((465.0, 345.0), "S4"),  # S5 안, (470, 370) 에서 y 25mm
    ],
)
def test_arm2_refuses_low_grasp_away_from_the_measured_spot(obj_xy, dst):
    """칸별 값은 집어 본 자리 ±10mm 안에서만 쓴다 (칸 전체가 아님, Codex 리뷰)."""
    choice, why = _arm2(obj_xy, dst, posture=CUBE_ONLY, yaw=90.0)
    assert choice is None
    assert any("집어 본 자리" in r and "±10mm 밖" in r for r in why["reasons"])


def test_arm2_accepts_within_10mm_of_the_measured_spot():
    choice, why = _arm2((398.0, 362.0), "S5", yaw=90.0)  # (390, 370) 에서 x +8 · y -8
    assert choice is not None, why


# ---------------- 팔 2 칸별 확인 값 (12/04) ----------------
def _soma_slots():
    """저장소의 칸 설정 그대로 (칸 ID · 가운데가 바뀌면 이 테스트가 알려 준다)."""
    cfg = yaml.safe_load(SLOTS_SOMA.read_text(encoding="utf-8"))
    size = tuple(float(v) for v in cfg["slot_mm"])
    return {
        sid: Slot(sid, zone, (*map(float, v["center_mm"]), 0.0), size, None)
        for zone in ("storage", "handover")
        for sid, v in cfg[zone].items()
    }


CUBE_ONLY = lambda o: [(0, 0, 0)]  # noqa: E731 — 한 칸: 두 방향 모두 잡을 수 있다
# 칸별 확인 값으로만 잡는 팔 2 (12/04 값, 12/08 까지의 기본 설정). slot_grips 동작 시험용.
ARM2_SLOT_SETUP = replace(
    pk.DEFAULT_SETUPS["follower_2"],
    open_pct=90.0,  # 12/04 값 (12/14 기본은 45)
    grasp_shift=(0.0, 0.0),
    mat_bias=(0.0, 0.0),
    tip_fix=None,  # 칸별 값 시험은 12/14 위치별 보정 없이 (보정 0 · 손끝 = 쥐는 점 − 칸별 보정)
    grasp_lower_mm=0.0,
    slot_grips=pk.FOLLOWER_2_GRIPS,
)
BAR = lambda o: [(0, 0, 0), (1, 0, 0)]  # noqa: E731 — 두 칸 막대: yaw 0 이면 앞뒤로만 잡힌다


def _arm2(obj_xy, dst=None, yaw=0.0, posture=CUBE_ONLY, z=12.5, kinematics=fake_kin):
    """팔 2 칸별 확인 값 설정(ARM2_SLOT_SETUP)으로 계획만 → (choice, why)."""
    slots = _soma_slots()
    obj = ObjectInfo("P", "soma_v", 0.9, (*obj_xy, z), yaw, None)
    if kinematics is fake_kin:  # 출발 자세도 확인 범위 위 (가짜 IK: 관절 = 매트 좌표)
        a = MockJointArm([430.0, 330.0, 80.0, 0.0, 0.0, 90.0])
    else:
        q = ik.mat_to_joints("follower_2", 435.0, 320.0, 70.0, 0.0)
        assert q is not None
        a = MockJointArm([*q.q_deg, 90.0])
    sk = pk.PickPlaceSkill(
        {"follower_2": a},
        {"follower_2": ARM2_SLOT_SETUP},
        posture=posture,
        kinematics=kinematics,
    )
    w = world(objs=[obj], slots=slots)
    return sk.choose(PlanStep("pick_place", "P", dst or "S5"), w, obj)


def _center(slot_id):
    return _soma_slots()[slot_id].center_mm[:2]


@pytest.mark.parametrize(
    ("src", "dst", "close_yaw", "shift", "gz"),
    [
        ("S4", "S5", 90.0, -8.0, 9.0),
        ("S5", "S4", 90.0, -8.0, 9.0),
        ("S5", "S6", 0.0, -2.0, 11.0),
        ("S6", "S5", 0.0, -2.0, 11.0),
    ],
)
def test_arm2_uses_the_measured_shift_and_height(src, dst, close_yaw, shift, gz):
    """가짜 IK (관절 = 매트 좌표, 집게 y = 매트 y) 로 보정 · 높이 · 집게 값이 그대로 가는지."""
    choice, why = _arm2(_center(src), dst)
    assert choice is not None, why
    assert (choice.grasp.yaw_deg - close_yaw) % 180.0 == pytest.approx(0.0)
    down_a, down_b = choice.plan.steps[1].joints, choice.plan.steps[5].joints
    for down, slot_id, z in ((down_a, src, gz), (down_b, dst, gz + motion.PLACE_LIFT_MM)):
        x, y = _center(slot_id)
        assert down[:3] == pytest.approx((x, y - shift, z))  # 손끝 = 쥐는 점 − 보정
    assert down_a[5] == 90.0 and choice.plan.steps[2].joints[5] == 5.0


@pytest.mark.parametrize(
    ("src", "dst", "close_yaw", "fixed"),
    [
        ("S4", "S5", 90.0, "사용자 쪽(-y)"),
        ("S5", "S4", 90.0, "사용자 쪽(-y)"),
        ("S5", "S6", 0.0, "오른쪽(+x)"),
        ("S6", "S5", 0.0, "오른쪽(+x)"),
    ],
)
@pytest.mark.slow
def test_arm2_real_ik_plans_between_measured_slots(src, dst, close_yaw, fixed):
    """실제 IK · 저장소 칸 좌표로 계획이 서고, 고정 손가락 쪽이 12/04 명령 (90° · 0°) 과 같다."""
    choice, why = _arm2(_center(src), dst, kinematics=None)
    assert choice is not None, why
    assert choice.arm_id == "follower_2" and len(choice.plan.steps) == 9  # 끝: 빈 집게 닫기 (12/09)
    solve = motion.mat_solver("follower_2")
    axes = lambda q: motion.grip_axes("follower_2", q)  # noqa: E731
    for yaw in (choice.grasp.yaw_deg, close_yaw):
        aim = motion.aim_grasp(solve, axes, motion.Spot(*_center(src), yaw), 50.0, None)
        assert motion.side_word(aim.fixed_side) == fixed


@pytest.mark.parametrize(
    ("obj_xy", "dst", "kw", "reason"),
    [
        # 옛 칸 7 = S6: 앞뒤로 쥐면 고정 손가락이 걸린다
        ((385.0, 295.0), "S5", {"posture": BAR}, "집는 곳 S6: 닫는 방향"),
        ((465.0, 365.0), "S6", {"posture": BAR}, "놓는 곳 S6: 닫는 방향"),
        # S7 은 가 본 적 없음 (확인 범위 네모 안이어도)
        ((465.0, 295.0), "S5", {}, "집는 곳 S7: 이 팔로 집어 본 적 없음 (실물 확인 필요"),
        ((465.0, 365.0), "S7", {}, "놓는 곳 S7: 이 팔로 집어 본 적 없음 (실물 확인 필요"),
        ((425.0, 330.0), "S5", {}, "집는 곳 (425, 330) 는 칸 밖"),  # 칸 사이
        # 12/14 확인 범위를 x 320 까지 넓혀 S4 칸은 모두 범위 안 — "칸 안이지만 범위 밖" 경우 없음
        # (범위 밖 거절은 test_out_of_area_is_out_of_reach_before_ik 가 본다)
        ((465.0, 365.0), "S4", {"yaw": 45.0}, "닫는 방향"),
        ((465.0, 365.0), "S4", {"yaw": 12.0}, "닫는 방향"),
        # 2층 칸은 잡는 높이를 확인한 적이 없다
        (
            (465.0, 365.0),
            "S4",
            {"posture": lambda o: [(0, 0, 0), (0, 0, 1)], "z": 25.0},
            "바닥층이 아닌 칸",
        ),
    ],
)
def test_arm2_refuses_what_was_not_measured(obj_xy, dst, kw, reason):
    choice, why = _arm2(obj_xy, dst, **kw)
    assert choice is None and why["code"] == "OUT_OF_REACH"
    assert any(reason in r for r in why["reasons"]), why["reasons"]


def test_arm2_allows_small_yaw_error():
    choice, why = _arm2(_center("S5"), "S4", yaw=8.0)
    assert choice is not None, why
    assert choice.grasp.yaw_deg == pytest.approx(-82.0)


def test_arm2_hand_over_from_measured_slot_only():
    """전달 칸 (가르친 자세) 은 집는 점만 칸별 값을 본다 — S6 앞뒤 잡기는 여기서도 거절."""
    slots = _soma_slots()

    def choose(slot_id, posture):
        obj = ObjectInfo("P", "soma_v", 0.9, (*_center(slot_id), 12.5), 0.0, slot_id)
        q = ik.mat_to_joints("follower_2", 435.0, 320.0, 70.0, 0.0)
        sk = pk.HandOverSkill(
            {"follower_2": MockJointArm([*q.q_deg, 90.0])},
            {"follower_2": ARM2_SLOT_SETUP},
            posture=posture,
        )  # 실제 IK · 저장소의 가르친 자세
        return sk.choose(GIVE_P, world(objs=[obj], slots=slots), obj)

    choice, why = choose("S4", CUBE_ONLY)
    assert choice is not None, why
    assert choice.dest.id == "H2"
    choice, why = choose("S6", BAR)
    assert choice is None
    assert any("집는 곳 S6: 닫는 방향" in r for r in why["reasons"]), why["reasons"]


@pytest.mark.parametrize("slot_id", ["S4", "S7"])
def test_arm2_default_setup_plans_hand_over_with_lowered_grasp(slot_id):
    """[Codex F5] 12/09 팔 2 기본값 그대로 (실제 IK · 가르친 자세 · 가짜 팔): 실물로 옮긴 S4 · S7
    에서 H2 로 가는 계획이 서고, 내려가는 걸음 손끝이 낮춤 0 일 때보다 3mm 낮다 (실제 관절)."""
    slots = _soma_slots()
    obj = ObjectInfo("P", "soma_v", 0.9, (*_center(slot_id), 12.5), 0.0, slot_id)
    q = ik.mat_to_joints("follower_2", 435.0, 320.0, 70.0, 0.0)
    tip = pk.real_kinematics("follower_2").tip

    def down_z(setup):
        sk = pk.HandOverSkill(
            {"follower_2": MockJointArm([*q.q_deg, 90.0])},
            {"follower_2": setup},
            posture=CUBE_ONLY,
        )
        choice, why = sk.choose(GIVE_P, world(objs=[obj], slots=slots), obj)
        assert choice is not None, why
        assert (choice.arm_id, choice.dest.id) == ("follower_2", "H2")
        down = [st for st in choice.plan.steps if st.name.startswith("A 로 내려감")]
        assert len(down) == 1, [st.name for st in choice.plan.steps]
        return float(tip(down[0].joints[:5])[2])

    base = pk.DEFAULT_SETUPS["follower_2"]
    assert base.grasp_lower_mm == 3.0
    lowered = down_z(base)
    plain = down_z(replace(base, grasp_lower_mm=0.0))
    assert plain - lowered == pytest.approx(3.0, abs=0.3), (plain, lowered)


def _real_choose(cls, yaw, src, dst):
    """실제 IK · 기본 설정으로 계획만 (팔은 움직이지 않음)."""
    q = ik.mat_to_joints("follower_1", 175.0, 325.0, motion.ABOVE_MM, 0.0)
    assert q is not None
    sk = pk.PickPlaceSkill(
        {"follower_1": MockJointArm([*q.q_deg, OPEN])},
        {"follower_1": pk.DEFAULT_SETUPS["follower_1"]},
        posture=pk.canonical_posture,
    )
    w = world(
        objs=[ObjectInfo("P", cls, 0.9, (*src, 12.5), yaw, None)],
        slots={"D": Slot("D", "storage", (*dst, 0.0), (50.0, 50.0), None)},
    )
    return sk.choose(PlanStep("pick_place", "P", "D"), w, w.objects[0])


@pytest.mark.slow
def test_real_ik_slot_3_to_slot_2():
    choice, why = _real_choose("soma_v", 90.0, (135.0, 295.0), (215.0, 365.0))
    assert choice is not None, why
    assert choice.arm_id == "follower_1" and len(choice.plan.steps) == 9  # 끝: 빈 집게 닫기 (12/09)


@pytest.mark.slow
def test_grasp_wrist_does_not_depend_on_start_pose():
    """A 는 지금 자세와 상관없이 푼다 (12/04 팔 2: 출발 자세 따라 손목 180° 뒤집힌 해)."""
    w = world(
        objs=[ObjectInfo("P", "soma_v", 0.9, (135.0, 285.0, 12.5), 90.0, None)],
        slots={"D": Slot("D", "storage", (215.0, 365.0, 0.0), (50.0, 50.0), None)},
    )
    firsts = []
    for roll in (0.0, 60.0, -60.0):
        q = ik.mat_to_joints("follower_1", 175.0, 325.0, motion.ABOVE_MM, roll)
        assert q is not None
        sk = pk.PickPlaceSkill(
            {"follower_1": MockJointArm([*q.q_deg, OPEN])},
            {"follower_1": pk.DEFAULT_SETUPS["follower_1"]},
            posture=pk.canonical_posture,
        )
        choice, why = sk.choose(PlanStep("pick_place", "P", "D"), w, w.objects[0])
        assert choice is not None, why
        firsts.append(tuple(round(v, 3) for v in choice.plan.steps[0].joints[:5]))
    assert len(set(firsts)) == 1, firsts


@pytest.mark.slow
def test_real_ik_refuses_lower_row_it_cannot_reach_vertically():
    """칸 1 → 옛 칸 4 (215, 285): 놓는 점 위 50mm 를 수직으로 못 풀어 출발 전에 막힌다 (12/04)."""
    choice, why = _real_choose("soma_v", 0.0, (135.0, 365.0), (215.0, 285.0))
    assert choice is None and why["code"] == "OUT_OF_REACH"


# ---------------- 손으로 가르친 자세로 전달 칸에 놓기 (12/04) ----------------
CHECKED = ((95.0, 255.0), (260.0, 375.0))  # 팔 1 확인 범위 (전달 칸은 밖)
# 가짜 IK 에서 관절 = (x, y, z, yaw, 0) → 칸 위 (45, 160, 70), 놓는 자세 (45, 150, 30)
TAUGHT_H1 = motion.TaughtPlace((45.0, 160.0, 70.0, 0.0, 0.0), (45.0, 150.0, 30.0, 0.0, 0.0))


def taught_skill(place=TAUGHT_H1, **kw):
    # 놓으면 조각이 빠진다 — 쉬는 자리에서 빈 집게가 다 닫힌다 (12/09)
    a1 = MockJointArm([175.0, 320.0, 80.0, 0.0, 0.0, OPEN], release_on_open=True)
    return skill(
        pk.HandOverSkill,
        arms={"follower_1": a1},
        setups={"follower_1": setup(area=CHECKED)},
        handover_poses={"H1": {"follower_1": place}},
        **kw,
    )


def test_hand_over_places_with_taught_pose_outside_checked_area():
    sk = taught_skill()
    w = world(objs=[piece(cls="soma_t", x=175.0, y=320.0)])
    assert sk.check_precondition(GIVE, w) is None
    r = sk.execute(GIVE, w)
    assert r.status == "SUCCESS", r.observations
    assert r.observations["placed_on"] == "H1" and r.observations["taught_place"] is True
    sent = sk.arms["follower_1"].sent
    # 맨 끝은 돌아온 자리에서 빈 집게 닫기 (12/09) — 그 앞 4걸음이 가르친 자세
    assert [tuple(q[:5]) for q in sent[-6:-2]] == [
        TAUGHT_H1.above,
        TAUGHT_H1.release,
        TAUGHT_H1.release,
        TAUGHT_H1.above,
    ]
    assert sent[-4][5] == OPEN and sent[-5][5] < OPEN  # 놓는 자세에서 처음 집게를 연다
    assert all(q[2] >= 12.5 for q in sent)  # 가짜 IK: 손끝 높이
    # 끝나면 확인 범위 안 (A 위) 으로 돌아와 있고, 그 자리에서 빈 집게를 닫았다
    assert motion.inside(CHECKED, sent[-1][0], sent[-1][1]) and sent[-1][2] == 50.0
    assert sent[-1][:5] == sent[-2][:5] and (sent[-2][5], sent[-1][5]) == (OPEN, CLOSE)


def test_two_handovers_in_a_row_start_inside_checked_area():
    """가르친 자세로 놓은 뒤에도 다음 명령이 확인 범위 안에서 출발한다 (Codex R7)."""
    sk = taught_skill()
    r1 = sk.execute(GIVE, world(objs=[piece(cls="soma_t", x=175.0, y=320.0)]))
    r2 = sk.execute(GIVE, world(objs=[piece(cls="soma_t", x=200.0, y=330.0)]))
    assert (r1.status, r2.status) == ("SUCCESS", "SUCCESS"), r2.observations


def test_taught_plan_guards_carry_height_and_slot():
    sk = taught_skill()
    w = world(objs=[piece(cls="soma_t", x=175.0, y=320.0)])
    choice, _ = sk.choose(GIVE, w, w.objects[0])
    st = choice.plan.steps
    # A 위에서 쥔 채 더 들어 올림 (수직 길 검사: spot_xy) — 손끝 50 → 100mm
    assert st[4].name == "쥔 채 더 들어 올리기" and st[4].spot_xy is not None
    assert st[4].joints[2] == pytest.approx(st[3].joints[2] + motion.LIFT_MM, abs=1.0)
    st = st[:4] + st[5:]  # 아래는 들어 올린 뒤 걸음들
    h1 = pk.place_box(w.slots["H1"])
    wide = motion.cover_area(CHECKED, h1)
    # 쥐고 옮기기 · 쥔 채 내리기는 쥔 조각까지 넣은 가장 낮은 점으로 본다
    assert (st[4].guard_area, st[4].guard_floor_mm) == (wide, motion.CARRY_CLEAR_MM)
    assert all((x.guard_area, x.guard_floor_mm) == (h1, 0.0) for x in st[5:7])
    assert all(x.guard_tip is not None for x in st[4:7])
    # 놓은 뒤 (빈 집게): 손끝으로, 칸 위로 빠지기 → 확인 범위로 돌아오기
    assert (st[7].guard_area, st[7].guard_floor_mm, st[7].guard_tip) == (h1, 25.0, None)
    assert (st[8].guard_area, st[8].guard_floor_mm) == (wide, motion.MIN_PATH_Z_MM)
    low = st[5].guard_tip(st[5].joints)  # 가짜 IK 손끝 (45, 150, 30), 집게 수직 → 바닥 17.5
    assert tuple(round(float(v), 3) for v in low) == (45.0, 150.0, 17.5)


def _step(plan, name):
    return next(s for s in plan.steps if s.name == name)


def _tilt_kin(_arm_id):
    """가짜 IK + 관절 5 를 집게가 y 축으로 기우는 각도(도)로 쓰는 축 계산."""

    def frame(q):
        t = np.radians(q[4])
        c, s = np.cos(t), np.sin(t)
        return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]])

    return fake_kin(_arm_id)._replace(frame=frame)


def test_tilted_taught_release_checks_held_piece_corner_not_just_tip():
    """손끝은 30mm 여도 집게가 60° 기울면 쥔 조각 끝 모서리가 매트 아래 → 거절 (Codex R7).

    가운데 칸을 쥔 3칸 막대 (x 로 ±37.5mm): 수직이면 바닥 17.5mm, 60° 기울면 약 −8.7mm.
    """
    from app.skills import grasp

    kin = _tilt_kin("follower_1")
    corners = grasp.piece_corners([(0, 0, 0), (1, 0, 0), (2, 0, 0)], (175.0, 320.0), 0.0, 25.0)

    def held_at(q):
        return motion.held_low(kin.tip, kin.frame, q, corners)

    def plan(release):
        return motion.plan_pick_taught(
            kin.solve,
            kin.tip,
            None,
            motion.Spot(175.0, 320.0, 0.0),
            motion.TaughtPlace((45, 160, 90, 0, 0), release),
            ((20.0, 70.0), (120.0, 170.0)),
            OPEN,
            CLOSE,
            area=CHECKED,
            limits=None,
            held_at=held_at,
        )

    # 기울면 손끝이 아니라 쥔 조각 모서리로 높이를 본다 → 모서리가 매트 위가 되게 올려 놓는다
    # (12/08: 거절하지 않고 계산으로 올림)
    for tilt in (60, -60):
        p = plan((45, 150, 30, 0, tilt))
        rel = _step(p, "놓는 자세 (가르친 자세)")
        assert float(rel.guard_tip(rel.joints)[2]) == pytest.approx(
            motion.RELEASE_CLEAR_MM, abs=0.5
        )
        assert float(kin.tip(rel.joints)[2]) > 30.0 + 5.0  # 손끝은 가르친 30mm 보다 높음
        assert any("계산으로 올림" in n for n in p.notes)
    p = plan((45, 150, 30, 0, 0))
    rel = _step(p, "놓는 자세 (가르친 자세)")
    assert round(float(rel.guard_tip(rel.joints)[2]), 3) == 17.5
    assert not any("계산으로 올림" in n for n in p.notes)  # 맞는 자세는 그대로


def test_held_low_pivots_on_computed_tip_at_grasp():
    """집게와 함께 도는 점은 집는 자세의 계산 손끝 (보정으로 잡는 점과 다를 수 있음) (Codex R7)."""
    kin = _tilt_kin("follower_1")
    # 집는 자세 손끝 (0, 0, 10), 모서리는 손끝에서 x +10 · z −10
    f = motion.held_low(kin.tip, kin.frame, (0, 0, 10, 0, 0), [(10.0, 0.0, 0.0)])
    assert round(float(f((0, 0, 50, 0, 0))[2]), 6) == 40.0  # 그대로 올림
    assert round(float(f((0, 0, 50, 0, 90))[2]), 6) == 40.0  # 90°: 모서리가 손끝 아래 10mm
    assert round(float(f((0, 0, 50, 0, -90))[2]), 6) == 50.0  # 반대로 기울면 손끝이 가장 낮음


def test_carry_height_clears_tallest_other_object():
    """세운 조각(50mm)이 있으면 쥐고 지나가는 높이도 그 위로 (Codex R7)."""
    low_above = motion.TaughtPlace((45.0, 160.0, 60.0, 0.0, 0.0), TAUGHT_H1.release)
    give = piece(cls="soma_t", x=175.0, y=320.0)
    tall = piece(cls="soma_v", x=400.0, y=330.0, z=25.0, oid="V0")  # 높이 50mm
    sk = taught_skill(place=low_above)
    # 가르친 칸 위(60mm)는 세운 조각 기준(52.5mm)보다 낮다 → 칸 위 자세를 계산으로 올린다 (12/08)
    r = sk.execute(GIVE, world(objs=[give, tall]))
    assert r.status == "SUCCESS"
    assert any("계산으로 올림" in n for n in r.observations["notes"])
    # 올린 상한(MAX_TAUGHT_RAISE_MM)을 넘으면 예전처럼 움직이지 않고 거절
    with mock.patch.object(motion, "MAX_TAUGHT_RAISE_MM", 1.0):
        sk2 = taught_skill(place=low_above)
        r2 = sk2.execute(GIVE, world(objs=[give, tall]))
    assert r2.failure_code == "OUT_OF_REACH" and sk2.arms["follower_1"].sent == []
    assert any("52.5mm 보다 낮으면" in x for x in r2.observations["reasons"])
    plain = taught_skill(place=low_above).execute(GIVE, world(objs=[give]))
    assert plain.status == "SUCCESS"
    assert not any("계산으로 올림" in n for n in plain.observations["notes"])
    ok = taught_skill().execute(GIVE, world(objs=[give, tall]))  # 칸 위 70mm → 조각 최저 57.5
    assert ok.status == "SUCCESS"


def test_piece_corners_match_cells():
    from app.skills import grasp

    pts = grasp.piece_corners([(0, 0, 0), (1, 0, 0)], (100.0, 200.0), 0.0, 25.0)
    xs, ys, zs = zip(*pts, strict=True)
    assert (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs)) == (
        75.0,
        125.0,
        187.5,
        212.5,
        0.0,
        25.0,
    )


def test_arm1_wrist_roll_limit_applies_to_taught_poses(tmp_path):
    """팔 1 손목 돌리기는 -70° 까지 (케이블). 공통 범위(-157°) 안이어도 거절 (Codex R7)."""
    assert motion.joint_limits("follower_1")[0][4] == -70.0
    assert pk.real_kinematics("follower_1").limits == motion.joint_limits("follower_1")
    f = tmp_path / "poses.yaml"
    f.write_text(
        "H1:\n  follower_1:\n    above: [0, 0, 0, 0, -100]\n    release: [0, 0, 0, 0, 0]\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="관절 5"):
        pk.load_handover_poses(f)


@pytest.mark.parametrize(
    "place, why",
    [
        (motion.TaughtPlace((45, 160, 70, 0, 0), (120, 150, 30, 0, 0)), "고른 칸 밖"),
        (motion.TaughtPlace((45, 240, 70, 0, 0), (45, 150, 30, 0, 0)), "넘게 벗어납니다"),
    ],
)
def test_taught_pose_must_match_the_chosen_slot(place, why):
    """가르친 자세가 그 칸 자리가 아니면 (칸 id 잘못 · 칸 옮김) 집기 전에 거절한다."""
    sk = taught_skill(place=place)
    r = sk.execute(GIVE, world(objs=[piece(cls="soma_t", x=175.0, y=320.0)]))
    assert r.failure_code == "OUT_OF_REACH" and sk.arms["follower_1"].sent == []
    assert any(why in x for x in r.observations["reasons"])


def test_taught_pose_out_of_joint_range_is_refused_when_given_in_code():
    """설정 파일을 거치지 않고 넘긴 자세도 관절 범위를 본다 (Kinematics.limits)."""
    sk = taught_skill(kinematics=lambda a: fake_kin(a)._replace(limits=motion.JOINT_LIMITS))
    r = sk.execute(GIVE, world(objs=[piece(cls="soma_t", x=175.0, y=320.0)]))
    assert r.failure_code == "OUT_OF_REACH" and sk.arms["follower_1"].sent == []
    assert any("범위" in x and "관절 2" in x for x in r.observations["reasons"])


def test_hand_near_handover_slot_waits_in_any_zone():
    """전달 칸은 사람 쪽 — 그 가까이 손이 있으면 사람 구역이어도 놓지 않고 기다린다."""
    sk = taught_skill()
    hand = HandInfo((45.0, 150.0, 30.0), False, "human")
    w = world(objs=[piece(cls="soma_t", x=175.0, y=320.0)], hands=[hand])
    assert sk.check_precondition(GIVE, w) == "ARM_CONFLICT"
    r = sk.execute(GIVE, w)
    assert r.failure_code == "ARM_CONFLICT" and sk.arms["follower_1"].sent == []
    far = HandInfo((400.0, 60.0, 30.0), False, "human")
    w2 = world(objs=[piece(cls="soma_t", x=175.0, y=320.0)], hands=[far])
    assert sk.execute(GIVE, w2).status == "SUCCESS"


def test_taught_release_too_low_is_raised_to_clear_the_mat():
    """가르친 놓는 자세에서 쥔 조각이 매트를 누르면, 손끝 x, y 그대로 올려 놓는다 (12/08)."""
    low = motion.TaughtPlace(TAUGHT_H1.above, (45.0, 150.0, 5.0, 0.0, 0.0))
    sk = taught_skill(place=low)
    r = sk.execute(GIVE, world(objs=[piece(cls="soma_t", x=175.0, y=320.0)]))
    assert r.status == "SUCCESS"
    assert any("계산으로 올림" in n for n in r.observations["notes"])


def test_taught_release_far_too_low_is_refused_without_motion():
    """올려야 하는 높이가 상한(MAX_TAUGHT_RAISE_MM)을 넘으면 예전처럼 움직이지 않고 거절한다."""
    low = motion.TaughtPlace(TAUGHT_H1.above, (45.0, 150.0, -60.0, 0.0, 0.0))
    sk = taught_skill(place=low)
    r = sk.execute(GIVE, world(objs=[piece(cls="soma_t", x=175.0, y=320.0)]))
    assert (r.status, r.failure_code) == ("FAILED", "OUT_OF_REACH")
    assert any("상한" in x for x in r.observations["reasons"])
    assert sk.arms["follower_1"].sent == []


def test_taught_above_too_low_is_raised_or_refused_past_the_cap():
    low_above = motion.TaughtPlace((45.0, 160.0, 30.0, 0.0, 0.0), TAUGHT_H1.release)
    ok = taught_skill(place=low_above).execute(
        GIVE, world(objs=[piece(cls="soma_t", x=175.0, y=320.0)])
    )
    assert ok.status == "SUCCESS" and any("계산으로 올림" in n for n in ok.observations["notes"])
    with mock.patch.object(motion, "MAX_TAUGHT_RAISE_MM", 1.0):
        sk = taught_skill(place=low_above)
        r = sk.execute(GIVE, world(objs=[piece(cls="soma_t", x=175.0, y=320.0)]))
    assert r.failure_code == "OUT_OF_REACH" and sk.arms["follower_1"].sent == []
    assert any("다른 칸의 조각" in x for x in r.observations["reasons"])


def test_taught_pose_only_for_its_arm():
    """가르친 자세는 그 팔 것만 쓴다 — 팔 2 자세로 팔 1 을 보내지 않는다."""
    sk = taught_skill()
    sk.handover_poses = {"H1": {"follower_2": TAUGHT_H1}}
    w = world(objs=[piece(cls="soma_t", x=175.0, y=320.0)])
    assert sk.check_precondition(GIVE, w) == "OUT_OF_REACH"


def test_step_guard_uses_taught_area_and_floor():
    guard = motion.step_guard(lambda q: np.asarray(q[:3], float), CHECKED)
    cur, target = [45.0, 160.0, 70.0, 0.0, 0.0, 5.0], [45.0, 150.0, 30.0, 0.0, 0.0, 5.0]
    assert "범위 밖" in guard(cur, target)  # 확인 범위만으로는 막힘
    wide = motion.cover_area(CHECKED, ((20.0, 70.0), (120.0, 170.0)))
    assert guard(cur, target, None, wide, 25.0) == ""
    assert "내려갑니다" in guard(cur, target, None, wide, 40.0)


def test_load_handover_poses(tmp_path):
    f = tmp_path / "poses.yaml"
    assert pk.load_handover_poses(f) == {}
    f.write_text(
        "H1:\n  follower_1:\n    above: [1, 2, 3, 4, 5, 40]\n    release: [1, 2, 3, 4, 5]\n",
        encoding="utf-8",
    )
    got = pk.load_handover_poses(f)
    assert got["H1"]["follower_1"] == motion.TaughtPlace((1, 2, 3, 4, 5), (1, 2, 3, 4, 5))
    f.write_text("H1:\n  follower_1:\n    above: [1, 2, 3, 4, 5]\n", encoding="utf-8")
    with pytest.raises(ValueError, match="release"):
        pk.load_handover_poses(f)
    f.write_text(
        "H1:\n  follower_1:\n    above: [1, 200, 3, 4, 5]\n    release: [1, 2, 3, 4, 5]\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="관절 2"):
        pk.load_handover_poses(f)
    f.write_text(
        "H1:\n  follower_1:\n    above: '12345'\n    release: [1, 2, 3, 4, 5]\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="목록"):
        pk.load_handover_poses(f)


def test_repo_handover_poses_file_is_valid():
    pk.load_handover_poses()  # 저장소 파일이 틀리면 Skill 을 만들 때 멈춘다


def test_teach_handover_save_keeps_header_and_is_loadable(tmp_path):
    from spikes import teach_handover as th

    f = tmp_path / "handover_poses.yaml"
    f.write_text("# 설명 줄" + chr(10) + "{}" + chr(10), encoding="utf-8")
    pose = {"above": [1.0, 2.0, 3.0, 4.0, 5.0], "release": [1.0, 2.0, 3.0, 4.0, 6.0]}
    th.save(f, "H1", "follower_1", pose, "2026-12-04")
    th.save(f, "H2", "follower_2", pose, "2026-12-04")
    assert f.read_text(encoding="utf-8").startswith("# 설명 줄" + chr(10))
    got = pk.load_handover_poses(f)
    assert got["H1"]["follower_1"].release == (1.0, 2.0, 3.0, 4.0, 6.0)
    assert set(got) == {"H1", "H2"}


# ---------------- 가르치기 도구 (spikes/teach_handover.py, 팔 없이 가짜로) ----------------
class _TeachArm:
    def __init__(self, reads, move="SUCCESS"):
        self.reads = list(reads)
        self.move = move
        self.error = ""
        self.calls: list = []

    def read_joints(self):
        self.calls.append("read")
        return self.reads.pop(0) if self.reads else None

    def move_joints(self, target, speed_pct=20, should_stop=None):
        self.calls.append(("move", tuple(target)))
        return self.move

    def torque(self, on):
        self.calls.append(("torque", on))
        return True

    def close(self):
        self.calls.append("close")


Q1 = [10.0, 20.0, 30.0, 40.0, 50.0, 5.0]


def _run_teach(monkeypatch, tmp_path, arm, answers):
    import builtins

    from spikes import ik_pick_place
    from spikes import teach_handover as th

    monkeypatch.setattr(ik_pick_place, "connect", lambda _a: arm)
    it = iter(answers)

    def fake_input(_msg=""):
        try:
            return next(it)
        except StopIteration:
            raise EOFError from None

    monkeypatch.setattr(builtins, "input", fake_input)
    monkeypatch.setattr(th, "check", lambda *a: ("", True))
    out = tmp_path / "poses.yaml"
    return th, out, ["--arm", "follower_1", "--slot", "H1", "--out", str(out)]


def test_teach_saves_after_torque_restored(monkeypatch, tmp_path):
    arm = _TeachArm([Q1, Q1, Q1])
    th, out, argv = _run_teach(monkeypatch, tmp_path, arm, ["y", "", "", "", "", ""])
    th.main(argv)
    assert ("move", tuple(Q1)) in arm.calls and arm.calls[-2:] == [("torque", True), "close"]
    assert pk.load_handover_poses(out)["H1"]["follower_1"].release == tuple(Q1[:5])


@pytest.mark.parametrize("reads, move", [([Q1, Q1], "SUCCESS"), ([Q1, Q1, Q1], "FAILED")])
def test_teach_does_not_enable_torque_or_save_if_goal_not_written(
    monkeypatch, tmp_path, reads, move
):
    """복구 때 관절 읽기 · 목표 보내기가 실패하면 토크를 켜지 않고 저장도 안 한다 (Codex R7)."""
    arm = _TeachArm(reads, move)
    th, out, argv = _run_teach(monkeypatch, tmp_path, arm, ["y", "", "", "", "", ""])
    with pytest.raises(SystemExit):
        th.main(argv)
    assert ("torque", True) not in arm.calls and arm.calls[-1] == "close"
    if move == "FAILED":  # 목표를 받은 모터만 켜졌을 수 있음 → 모두 다시 풂
        assert arm.calls[-2] == ("torque", False)
    assert not out.exists()


def test_teach_cancel_sends_nothing(monkeypatch, tmp_path):
    arm = _TeachArm([Q1])
    th, out, argv = _run_teach(monkeypatch, tmp_path, arm, ["n"])
    th.main(argv)
    assert arm.calls == [] and not out.exists()  # 연결 전에 물음 → 연결도 안 함 (Codex R7)


def test_teach_input_cut_after_release_closes_without_torque(monkeypatch, tmp_path):
    """토크를 푼 뒤 입력이 끊겨도 연결은 닫고, 확인 없이 토크를 켜지 않는다 (Codex R7)."""
    arm = _TeachArm([Q1])
    th, out, argv = _run_teach(monkeypatch, tmp_path, arm, ["y"])
    with pytest.raises(EOFError):
        th.main(argv)
    assert ("torque", False) in arm.calls and ("torque", True) not in arm.calls
    assert arm.calls[-1] == "close" and not out.exists()


def test_teach_save_keeps_old_file_when_new_pose_is_bad(tmp_path):
    """새 자세가 틀리면 (관절 범위 밖) 기존 파일을 그대로 둔다 (Codex R7)."""
    from spikes import teach_handover as th

    f = tmp_path / "handover_poses.yaml"
    good = {"above": [0.0, 0.0, 0.0, 0.0, 0.0], "release": [0.0, 0.0, 0.0, 0.0, 1.0]}
    th.save(f, "H1", "follower_1", good, "x")
    before = f.read_text(encoding="utf-8")
    bad = {"above": [0.0, 0.0, 0.0, 0.0, -100.0], "release": [0.0, 0.0, 0.0, 0.0, 0.0]}
    with pytest.raises(ValueError, match="관절 5"):
        th.save(f, "H1", "follower_1", bad, "y")
    assert f.read_text(encoding="utf-8") == before
    assert [x.name for x in tmp_path.iterdir()] == ["handover_poses.yaml"]  # 임시 · 잠금 파일 없음


def test_teach_save_refuses_while_another_save_holds_the_lock(tmp_path):
    from spikes import teach_handover as th

    f = tmp_path / "handover_poses.yaml"
    (tmp_path / "handover_poses.yaml.lock").write_text("", encoding="utf-8")
    good = {"above": [0.0, 0.0, 0.0, 0.0, 0.0], "release": [0.0, 0.0, 0.0, 0.0, 1.0]}
    with pytest.raises(RuntimeError, match="저장 중"):
        th.save(f, "H1", "follower_1", good, "x")
    assert not f.exists()


def test_teach_warned_value_needs_explicit_y(monkeypatch, tmp_path):
    """Skill 이 거절할 높이면 Enter 로는 저장되지 않고 다시 묻는다."""
    arm = _TeachArm([Q1, Q1, Q1, Q1])
    th, out, argv = _run_teach(monkeypatch, tmp_path, arm, ["y", "", "", "", "", "", ""])
    monkeypatch.setattr(th, "check", lambda *a: ("낮음", False))
    with pytest.raises(EOFError):  # Enter 만 치면 계속 다시 → 입력이 끝남
        th.main(argv)
    assert not out.exists()


# ---------------- 가르치기 도구 리더 모드 (가짜 리더 · 팔로워) ----------------
class _TeleFollower:
    """send_joints 로 받은 목표를 _teleop_goal 에 두고, 읽으면 관절 2 가 2° 처진 값을 준다."""

    def __init__(self, pos):
        self.pos, self._teleop_goal, self.error, self.calls = list(pos), None, "", []

    def read_joints(self):
        g = self._teleop_goal or self.pos
        return [v - (2.0 if i == 1 else 0.0) for i, v in enumerate(g)]

    def teleop_reset(self):
        self._teleop_goal = None

    def send_joints(self, t):
        base = self._teleop_goal or self.pos
        self._teleop_goal = [b + max(-6.0, min(6.0, w - b)) for b, w in zip(base, t, strict=True)]
        return True

    def move_joints(self, target, speed_pct=20, should_stop=None):
        self.calls.append(("move", tuple(target), speed_pct))
        self.pos, self._teleop_goal = list(target), None
        return "SUCCESS"

    def stop(self):
        self.calls.append("stop")

    def close(self):
        self.calls.append("close")


class _Leader:
    def __init__(self, pos):
        self.pos, self.error, self.calls = list(pos), "", []

    def read_joints(self):
        return list(self.pos)

    def close(self):
        self.calls.append("close")


# 팔 1 실제 자세 (12/04): 대기 · H1 칸 위 · H1 놓기 — 자동 이동의 손끝 높이 · 범위 검사를 지난다
P0 = [-43.0, 16.2, -12.3, 94.8, 55.7, 5.0]
PA = [-1.9, 12.2, -13.8, 46.0, 4.9, 5.0]
PB = [-2.5, 29.16, 0.84, 21.69, 5.0, 5.0]


def _leader_run(monkeypatch, tmp_path, lead, fol, script):
    """script: 프롬프트에 들어 있는 글 → (돌려줄 답, 그 전에 리더를 옮길 자세 또는 None)."""
    import builtins
    import time as _t

    from spikes import ik_pick_place
    from spikes import teach_handover as th

    monkeypatch.setattr(
        ik_pick_place, "connect", lambda a, role="follower": lead if role == "leader" else fol
    )
    monkeypatch.setattr(th, "check", lambda *a: ("", True))
    seen = []

    def fake_input(msg=""):
        for key, (ans, move) in script.items():
            if key in msg:
                seen.append((key, None if fol._teleop_goal is None else list(fol._teleop_goal)))
                if move is not None:
                    lead.pos = list(move)
                    _t.sleep(0.4)  # 원격조작 일꾼이 따라가게
                return ans
        return ""

    monkeypatch.setattr(builtins, "input", fake_input)
    out = tmp_path / "poses.yaml"
    th.main(["--arm", "follower_1", "--slot", "H1", "--out", str(out), "--leader"])
    return out, seen


def test_leader_mode_saves_sent_goal_not_sagged_reading(monkeypatch, tmp_path):
    """리더 모드는 보낸 목표를 저장한다 — 읽은 자세(처진 값)가 아니라."""
    lead, fol = _Leader(P0), _TeleFollower(P0)
    script = {
        "리더를 손에 쥐었으면": ("y", None),
        "[칸 위]": ("", PA),
        "[놓는 자세]": ("", PB),
    }
    out, _ = _leader_run(monkeypatch, tmp_path, lead, fol, script)
    got = pk.load_handover_poses(out)["H1"]["follower_1"]
    assert got.above == tuple(PA[:5]) and got.release == tuple(PB[:5])  # 관절 2 처짐 없음
    assert fol.calls[-1] == "close" and lead.calls == ["close"]


def test_leader_mode_catches_up_slowly_before_teleop(monkeypatch, tmp_path):
    """리더와 멀면 원격조작 전에 팔로워를 저속으로 리더 자세에 옮긴다 (손으로 맞추지 않음)."""
    far = [-20.0, 10.0, -5.0, 70.0, 30.0, 5.0]
    lead, fol = _Leader(far), _TeleFollower(P0)
    script = {
        "리더를 손에 쥐었으면": ("y", None),
        "[칸 위]": ("", PA),
        "[놓는 자세]": ("", PB),
    }
    out, _ = _leader_run(monkeypatch, tmp_path, lead, fol, script)
    moves = [c for c in fol.calls if isinstance(c, tuple) and c[0] == "move"]
    assert moves[0] == ("move", tuple(far), 10.0)  # 첫 동작은 저속 옮기기
    assert pk.load_handover_poses(out)["H1"]["follower_1"].above == tuple(PA[:5])


def test_leader_mode_interrupt_stops_follower_and_saves_nothing(monkeypatch, tmp_path):
    lead, fol = _Leader(P0), _TeleFollower(P0)

    def boom(*_a, **_k):
        raise KeyboardInterrupt

    script = {"리더를 손에 쥐었으면": ("y", None)}
    from spikes import teach_handover as th

    monkeypatch.setattr(th, "catch_up", boom)
    out, _ = _leader_run(monkeypatch, tmp_path, lead, fol, script)
    assert "stop" in fol.calls and fol.calls[-1] == "close" and not out.exists()


# ---------- Codex R8 ----------
def test_leader_mode_keeps_follower_1_wrist_roll_inside_its_limit(monkeypatch, tmp_path):
    """리더가 손목을 -100° 로 돌려도 팔 1 팔로워에는 -70° 까지만 보낸다 (케이블, Codex R8)."""
    twist = [-1.9, 12.2, -13.8, 46.0, -100.0, 5.0]
    lead, fol = _Leader(twist), _TeleFollower(P0)
    script = {
        "리더를 손에 쥐었으면": ("y", None),
        "[칸 위]": ("", twist),
        "[놓는 자세]": ("", twist),
    }
    out, _ = _leader_run(monkeypatch, tmp_path, lead, fol, script)
    moves = [c[1] for c in fol.calls if isinstance(c, tuple) and c[0] == "move"]
    assert moves and all(m[4] >= -70.0 for m in moves)  # 처음 따라잡기도 잘림
    got = pk.load_handover_poses(out)["H1"]["follower_1"]
    assert got.above[4] == -70.0 and got.release[4] == -70.0


def test_limit_goal_is_per_arm():
    from spikes import teach_handover as th

    q = [0.0, 0.0, 0.0, 0.0, -100.0, 5.0]
    assert th.limit_goal("follower_1", q)[4] == -70.0
    assert th.limit_goal("follower_2", q)[4] == -80.0  # 12/16 -84.5° 에서 걸림
    assert th.limit_goal("follower_1", q)[5] == 5.0  # 집게는 그대로


class _HalfTorqueArm(_TeachArm):
    """torque(True) 가 실패하는 팔 (일부 모터만 켜짐). off_ok: 다시 풀기 성공 여부."""

    def __init__(self, reads, off_ok=True):
        super().__init__(reads)
        self.off_ok = off_ok

    def torque(self, on):
        self.calls.append(("torque", on))
        if on:
            return False
        return self.off_ok or self.calls.count(("torque", False)) == 1  # 처음 풀기는 됨


@pytest.mark.parametrize("off_ok", [True, False])
def test_teach_partial_torque_enable_is_rolled_back(monkeypatch, tmp_path, capsys, off_ok):
    """토크 켜기가 실패하면 다시 풀어 보고, 그것도 안 되면 상태를 모른다고 알린다 (Codex R8)."""
    arm = _HalfTorqueArm([Q1, Q1, Q1], off_ok)
    th, out, argv = _run_teach(monkeypatch, tmp_path, arm, ["y", "", "", "", "", ""])
    with pytest.raises(SystemExit):
        th.main(argv)
    assert arm.calls[-3:] == [("torque", True), ("torque", False), "close"]
    text = capsys.readouterr().out
    assert ("다시 풀었습니다" in text) if off_ok else ("토크 상태를 모릅니다" in text)
    if not off_ok:  # 상태를 모르면 "풀린 채" 라고 안내하지 않는다
        assert "토크가 풀린 채" not in text
    assert not out.exists()


@pytest.mark.parametrize("cls", ["soma_t", "soma_z", "soma_l", "soma_v"])
@pytest.mark.parametrize("x", [36.0, 84.0])  # H1 칸 x 35~85 의 양 끝
def test_taught_release_keeps_held_piece_center_inside_slot(cls, x):
    """손끝이 칸 가장자리여도, 쥔 조각 가운데가 칸 밖이 되는 잡는 법은 고르지 않는다 (Codex R8)."""
    sk = taught_skill(
        place=motion.TaughtPlace((x, 140.0, 70.0, 0.0, 0.0), (x, 130.0, 30.0, 0.0, 0.0))
    )
    o = piece(cls=cls, x=175.0, y=320.0)
    c, why = sk.choose(GIVE, world(objs=[o]), o)
    if c is None:
        assert any("조각 가운데" in r for r in why["reasons"]), why
        return
    dn = _step(c.plan, "A 로 내려감").joints
    rel = _step(c.plan, "놓는 자세 (가르친 자세)").joints
    center = (o.pose_mm[0] + rel[0] - dn[0], o.pose_mm[1] + rel[1] - dn[1])
    assert motion.inside(pk.place_box(c.dest), *center), (cls, x, center)


def test_off_center_grasp_is_refused_when_piece_center_leaves_slot():
    # 쥔 조각 가운데가 손끝에서 x +25mm (집는 손끝 (175, 320) → 가운데 (200, 320))
    kin = fake_kin("follower_1")

    def plan(rx):
        return motion.plan_pick_taught(
            kin.solve,
            kin.tip,
            None,
            motion.Spot(175.0, 320.0, 0.0),
            motion.TaughtPlace((rx, 160, 90, 0, 0), (rx, 150, 30, 0, 0)),
            ((20.0, 70.0), (120.0, 170.0)),
            OPEN,
            CLOSE,
            area=CHECKED,
            limits=None,
            center_at=lambda q: (
                lambda v: motion.held_points(kin.tip, kin.frame, q, [(200.0, 320.0, 12.5)])(v)[0]
            ),
        )

    plan(30.0)  # 가운데 55 → 칸 안
    with pytest.raises(ValueError, match="조각 가운데"):
        plan(60.0)  # 가운데 85 → 칸 밖


def _taught_plan(kin, park, start=None, a=(175.0, 320.0), top=25.0):
    return motion.plan_pick_taught(
        kin.solve,
        kin.tip,
        start,
        motion.Spot(a[0], a[1], 0.0),
        TAUGHT_H1,
        ((20.0, 70.0), (120.0, 170.0)),
        OPEN,
        CLOSE,
        area=CHECKED,
        limits=None,
        obstacle_top_mm=top,
        park=park,
    )


def test_taught_plan_parks_off_the_pick_slot_and_next_start_passes():
    """놓은 뒤 A 위가 아니라 쉬는 자리로 비킨다 (12/07: A 위에서 쉬면 위 카메라에서 A 를 가림)."""
    kin = fake_kin("follower_1")
    plan = _taught_plan(kin, (100.0, 330.0, 120.0))
    last = plan.steps[-1]
    assert last.name.startswith("쉬는 자리로")
    assert tuple(kin.tip(last.joints)) == pytest.approx((100.0, 330.0, 120.0), abs=1.0)
    # 쉬는 자리에 연 채로 간 뒤 그 자리에서 빈 집게를 닫는다 (12/09)
    assert (last.kind, last.joints[-1]) == ("shut", CLOSE)
    assert plan.steps[-2].joints[-1] == OPEN and plan.steps[-2].joints[:5] == last.joints[:5]
    assert last.guard_floor_mm == 25.0 + motion.CARRY_MARGIN_MM  # 옆 조각 꼭대기 위
    assert not any("쉬는 자리 못 감" in n for n in plan.notes)
    # 다음 명령은 그 자리에서 출발해도 출발 검사를 통과한다
    _taught_plan(kin, (100.0, 330.0, 120.0), start=list(last.joints[:5]), a=(135.0, 295.0))


@pytest.mark.parametrize(
    "park, why",
    [
        ((300.0, 330.0, 120.0), "확인 범위 밖"),  # 팔 1 범위 x 95~255
        ((100.0, 330.0, 5.0), "내려갑니다"),  # 돌아오는 길 바닥 15mm 아래
        ((float("nan"), 330.0, 120.0), "숫자"),
    ],
)
def test_taught_plan_falls_back_to_above_a_when_park_is_unusable(park, why):
    kin = fake_kin("follower_1")
    plan = _taught_plan(kin, park)
    last = plan.steps[-1]
    assert last.name.startswith("확인 범위로 돌아오기 (A 위)")
    assert tuple(kin.tip(last.joints))[:2] == pytest.approx((175.0, 320.0), abs=1.0)
    assert any("쉬는 자리 못 감" in n and why in n for n in plan.notes), plan.notes


def test_taught_plan_park_stays_above_tallest_piece_on_the_mat():
    """세운 조각(50mm)이 있으면 쉬는 자리 · 그 길도 그 위여야 한다 (Codex R-park F2)."""
    kin = fake_kin("follower_1")
    ok = _taught_plan(kin, (100.0, 330.0, 120.0), top=50.0).steps[-1]
    assert ok.name.startswith("쉬는 자리로") and ok.guard_floor_mm == 50.0 + motion.CARRY_MARGIN_MM
    plan = _taught_plan(kin, (100.0, 330.0, 40.0), top=50.0)
    assert plan.steps[-1].name.startswith("확인 범위로 돌아오기 (A 위)")
    assert any("쉬는 자리 못 감" in n and "내려갑니다" in n for n in plan.notes), plan.notes


def test_taught_plan_without_park_returns_above_a_as_before():
    kin = fake_kin("follower_1")
    last = _taught_plan(kin, None).steps[-1]
    assert last.name.startswith("확인 범위로 돌아오기 (A 위)")
    assert (last.kind, last.joints[-1]) == ("shut", CLOSE)  # A 위로 돌아와도 빈 집게는 닫는다


def test_execute_closes_empty_gripper_after_release_not_to_the_held_value():
    """놓은 뒤 쉬는 걸음은 닫기값으로 — 쥘 때 정한 hold 값이 아니라 (12/09).

    execute 는 쥔 뒤 닫기값 걸음을 hold (쥔 값 − squeeze) 로 바꾼다. 집게 열기 뒤에는 그 값이
    끝나야 빈 집게가 다 닫힌다.
    """
    q = (0.0, 0.0, 0.0, 70.0, 0.0)
    plan = motion.Plan(
        [
            motion.Step("집게 닫기", (*q, CLOSE), "close"),
            motion.Step("옮기기", (*q, CLOSE)),
            motion.Step("집게 열기", (*q, OPEN), "open"),
            motion.Step("쉬는 자리로", (*q, CLOSE)),
        ]
    )

    class Releasing(MockJointArm):
        def move_joints(self, target, speed_pct=20, should_stop=None):
            if target[motion.GRIPPER] >= OPEN:
                self.piece_grip = None  # 열면 조각이 빠진다
            return super().move_joints(target, speed_pct, should_stop)

    arm = Releasing([*q, OPEN], piece_grip=15.0)
    r = motion.execute(arm, plan, 10.0, CLOSE, OPEN, settle_s=0.0)
    assert r.status == "DONE", r
    grips = [s[motion.GRIPPER] for s in arm.sent]
    assert grips[1] > CLOSE  # 쥔 채 옮길 때는 hold 값 (닫기값까지 밀지 않음)
    assert grips[-1] == CLOSE  # 놓은 뒤에는 닫기값까지


def test_execute_shut_step_stops_when_something_is_caught():
    """빈 집게 닫기 (shut) 가 다 안 닫히면 그 자리에 세우고 GRIP_BLOCKED (12/09, Codex F1)."""
    q = (0.0, 0.0, 0.0, 70.0, 0.0)
    plan = motion.Plan([motion.shut_step("쉬는 자리 — 빈 집게 닫기", q, CLOSE)])
    caught = MockJointArm([*q, OPEN], piece_grip=15.0)
    r = motion.execute(caught, plan, 10.0, CLOSE, OPEN, settle_s=0.0)
    assert r.status == "GRIP_BLOCKED" and caught.stopped
    lost = MockJointArm([*q, OPEN], piece_grip=None, connected=True)
    lost.read_joints = lambda: None if lost.sent else [*q, OPEN]
    r = motion.execute(lost, plan, 10.0, CLOSE, OPEN, settle_s=0.0)
    assert r.status == "GRIP_BLOCKED" and lost.stopped  # 못 읽어도 세운다 (Codex F4)
    ok = MockJointArm([*q, OPEN], piece_grip=None)
    assert motion.execute(ok, plan, 10.0, CLOSE, OPEN, settle_s=0.0).status == "DONE"
    with pytest.raises(ValueError, match="닫기값"):
        motion.shut_step("x", q, float("nan"))


def test_execute_notes_what_the_gripper_holds():
    """집게 걸음을 확인할 때마다 팔에 적는다: 쥠 → held, 다 닫힘 → empty, 열기만 → 모름."""
    q = (0.0, 0.0, 0.0, 70.0, 0.0)
    close = motion.Plan([motion.Step("집게 닫기", (*q, CLOSE), "close")])
    release = motion.Plan([motion.Step("집게 열기", (*q, OPEN), "open")])
    a = MockJointArm([*q, OPEN], piece_grip=15.0, release_on_open=True)
    assert motion.grip_state(a) is None  # 모름
    assert motion.execute(a, close, 10.0, CLOSE, OPEN, settle_s=0.0).status == "DONE"
    assert motion.grip_state(a) == motion.GRIP_HELD
    assert motion.execute(a, release, 10.0, CLOSE, OPEN, settle_s=0.0).status == "DONE"
    assert motion.grip_state(a) is None  # 연 것만으로는 빈 집게라 하지 않음 (끼여 남을 수 있음)
    shut = motion.Plan([motion.shut_step("빈 집게 닫기", q, CLOSE)])
    assert motion.execute(a, shut, 10.0, CLOSE, OPEN, settle_s=0.0).status == "DONE"
    assert motion.grip_state(a) == motion.GRIP_EMPTY  # 다 닫힘을 확인한 뒤에야 빈 집게
    missed = MockJointArm([*q, OPEN], piece_grip=None)
    assert motion.execute(missed, close, 10.0, CLOSE, OPEN, settle_s=0.0).status == "MISSED"
    assert motion.grip_state(missed) == motion.GRIP_EMPTY  # 다 닫힘 = 빈 집게


def test_shut_step_waits_for_the_tip_not_only_the_joints(monkeypatch):
    """관절 몇 도 차이로도 손끝이 띠 위에 남을 수 있다 — 손끝이 안 오면 안 닫음 (재검토 NEW-1)."""
    monkeypatch.setattr(motion, "SHUT_ARRIVE_S", 0.0)
    q = (0.0, 0.0, 0.0, 70.0, 0.0)

    def tip(j):  # 관절 1 이 1° 차이면 손끝 20mm 차이
        return np.array([20.0 * float(j[0]), 0.0, 100.0])

    plan = motion.Plan([motion.shut_step("대기 자리 — 빈 집게 닫기", q, CLOSE, tip=tip)])
    # 12/14 기준 15 → 30mm (motion.SHUT_ARRIVE_MM, 팔 1 처짐): 2° = 40mm 는 밖, 1° = 20mm 는 안
    off = MockJointArm([2.0, *q[1:], OPEN], piece_grip=None)  # 관절은 2° 만 차이
    r = motion.execute(off, plan, 10.0, CLOSE, OPEN, settle_s=0.0)
    assert r.status == "FAILED" and "손끝 40mm" in r.message and off.stopped
    assert off.sent == []  # 닫기 명령은 안 나감
    on = MockJointArm([1.0, *q[1:], OPEN], piece_grip=None)  # 20mm — 기준 안
    assert motion.execute(on, plan, 10.0, CLOSE, OPEN, settle_s=0.0).status == "DONE"


@pytest.mark.slow
def test_follower_1_park_is_reachable_with_real_kinematics_and_taught_h1():
    """실제 팔 1 계산 · 저장소 H1 가르친 자세로: S3 에서 집어 H1 에 놓은 뒤 쉬는 자리로 간다."""
    kin = pk.real_kinematics("follower_1")
    taught = pk.load_handover_poses()["H1"]["follower_1"]
    h1 = ((35.0, 85.0), (105.0, 155.0))  # config/slots_soma.yaml H1 (60, 130) ± 25
    plan = motion.plan_pick_taught(
        kin.solve,
        kin.tip,
        None,
        motion.Spot(135.0, 295.0, 0.0),
        taught,
        h1,
        OPEN,
        CLOSE,
        area=motion.CHECKED_AREA["follower_1"],
        limits=kin.limits,
        park=pk.FOLLOWER_1_PARK_MM,
    )
    last = plan.steps[-1]
    assert last.name.startswith("쉬는 자리로"), plan.notes
    assert tuple(kin.tip(last.joints)) == pytest.approx(pk.FOLLOWER_1_PARK_MM, abs=2.0)
    assert pk.DEFAULT_SETUPS["follower_1"].park_mm == pk.FOLLOWER_1_PARK_MM
    assert pk.DEFAULT_SETUPS["follower_2"].park_mm is None  # 팔 2 는 아직 정하지 않음


def test_hand_blocked_slot_that_would_work_is_arm_conflict_not_out_of_reach():
    """H1 은 손이 막고 H2 는 가르친 자세가 안 맞으면: 손이 비키면 되니 기다린다 (Codex R8)."""
    # 놓는 손끝이 H2 칸 밖 (올려 맞춰도 풀리지 않는 문제)
    bad_h2 = motion.TaughtPlace((535.0, 160.0, 70.0, 0.0, 0.0), (600.0, 150.0, 25.0, 0.0, 0.0))
    a1 = MockJointArm([175.0, 320.0, 80.0, 0.0, 0.0, OPEN])
    sk = skill(
        pk.HandOverSkill,
        arms={"follower_1": a1},
        setups={"follower_1": setup(area=CHECKED)},
        handover_poses={"H1": {"follower_1": TAUGHT_H1}, "H2": {"follower_1": bad_h2}},
    )
    hand = HandInfo((45.0, 150.0, 30.0), False, "human")
    w = world(objs=[piece(cls="soma_t", x=175.0, y=320.0)], hands=[hand])
    r = sk.execute(GIVE, w)
    assert r.failure_code == "ARM_CONFLICT" and a1.sent == []
    w2 = world(objs=[piece(cls="soma_t", x=175.0, y=320.0)])
    assert sk.execute(GIVE, w2).observations["placed_on"] == "H1"


@pytest.mark.slow
def test_try_handover_refuses_low_standby_and_low_path():
    from spikes import try_handover as tr

    with pytest.raises(SystemExit):
        tr.legs("follower_1", "H1", (175.0, 320.0, -5.0))
    with pytest.raises(SystemExit):
        tr.legs("follower_1", "H1", (400.0, 320.0, 60.0))  # 팔 1 확인 범위 밖
    with pytest.raises(SystemExit):
        tr.legs("follower_1", "H9", (175.0, 320.0, 60.0))
    leg = tr.legs("follower_1", "H1", (175.0, 320.0, 60.0))[0]
    up = motion.mat_solver("follower_1")(175.0, 320.0, 60.0, 0.0, None, False)
    low = motion.mat_solver("follower_1")(175.0, 320.0, 5.0, 0.0, list(up[:5]), True)
    assert tr.path_problem("follower_1", up[:5], up[:5], leg) == ""
    if low is not None:
        assert "내려갑니다" in tr.path_problem("follower_1", up[:5], low[:5], leg)


@pytest.mark.slow
def test_try_handover_guards_every_step_from_actual_pose(monkeypatch):
    """실제로 움직일 때 걸음마다 지금 읽은 자세에서 길을 다시 본다 (Codex R8)."""
    import builtins

    from spikes import ik_pick_place
    from spikes import try_handover as tr

    up = motion.mat_solver("follower_1")(175.0, 320.0, 60.0, 0.0, None, False)
    a = MockJointArm([*map(float, up[:5]), 3.0])
    a.close = lambda: None  # 실제 SO101Arm 처럼 닫기
    monkeypatch.setattr(ik_pick_place, "connect", lambda _a: a)
    monkeypatch.setattr(builtins, "input", lambda _m="": "")
    monkeypatch.setattr(motion, "danger_check", lambda _arm: lambda: "")
    seen = []

    def fake_execute(arm, plan, speed, c, o, danger=None, guard=None, **kw):
        st = plan.steps[0]
        seen.append((st.name, st.guard_floor_mm, guard is not None))
        return motion.RunResult("DONE", st.name, 0.0)

    monkeypatch.setattr(motion, "execute", fake_execute)
    tr.main(["--arm", "follower_1", "--slot", "H1"])
    assert len(seen) == 5 and all(g for *_x, g in seen)
    assert [f for _n, f, _g in seen] == [
        motion.MIN_PATH_Z_MM,
        motion.MIN_PATH_Z_MM,
        motion.RELEASE_MIN_Z_MM,
        motion.RELEASE_MIN_Z_MM,
        motion.MIN_PATH_Z_MM,
    ]


def test_leader_mode_moves_follower_into_range_before_teleop_even_if_close():
    """팔로워가 이미 범위 밖(-79°)이면 리더와 가까워도 먼저 저속으로 범위 안에 옮긴다 (Codex R8)."""
    from spikes import teach_handover as th

    lead = _Leader([*PA[:4], -75.0, 5.0])
    fol = _TeleFollower([*PA[:4], -79.0, 5.0])
    th.catch_up(lead, fol, arm_id="follower_1")
    assert fol.calls and fol.calls[0][0] == "move" and fol.calls[0][1][4] == -70.0
    th.catch_up(lead, fol, arm_id="follower_1")  # 범위 안이고 가까우면 다시 옮기지 않는다
    assert len(fol.calls) == 1


def test_try_handover_arm2_paths_are_area_limited():
    """팔 2 도 확인 범위 · 칸을 덮는 네모 밖으로 가는 길은 거절한다 (Codex R8)."""
    from spikes import try_handover as tr

    far, *_rest = tr.legs("follower_2", "H2", (435.0, 320.0, 70.0))
    assert far[0] is not None
    stand = motion.mat_solver("follower_2")(435.0, 320.0, 70.0, 0.0, None, False)
    away = motion.mat_solver("follower_2")(180.0, 380.0, 70.0, 0.0, list(stand[:5]), False)
    assert tr.path_problem("follower_2", stand[:5], stand[:5], far) == ""
    if away is not None:
        assert "범위 밖" in tr.path_problem("follower_2", away[:5], stand[:5], far)


class _StuckFollower(_TeleFollower):
    """move_joints 는 SUCCESS 인데 손목이 -79° 에 남는 팔로워 (막힘 · 처짐)."""

    def move_joints(self, target, speed_pct=20, should_stop=None):
        super().move_joints(target, speed_pct, should_stop)
        self.pos[4] = -79.0
        return "SUCCESS"


def test_leader_mode_refuses_teleop_if_follower_did_not_reach_range():
    """옮긴 뒤 읽어서 아직 범위 밖이면 원격조작을 켜지 않는다 (Codex R8 3차)."""
    from spikes import teach_handover as th

    fol = _StuckFollower([*PA[:4], -79.0, 5.0])
    with pytest.raises(RuntimeError, match="범위 안으로 오지 못했습니다"):
        th.catch_up(_Leader([*PA[:4], -75.0, 5.0]), fol, arm_id="follower_1")


def test_leader_mode_does_not_auto_move_below_mat():
    """리더 자세의 계산 손끝이 매트 아래면 자동으로 옮기지 않는다 (Codex R8 3차 NEW)."""
    from spikes import teach_handover as th

    low = [10.0, 30.0, 30.0, 40.0, 50.0, 5.0]  # 계산 손끝 높이 약 −80mm
    fol = _TeleFollower(P0)
    with pytest.raises(th.MoveRefused, match="자동으로 옮기지 않습니다"):
        th.catch_up(_Leader(low), fol, arm_id="follower_1")
    assert fol.calls == []


def test_teach_interrupt_during_torque_restore_is_not_reported_as_released(
    monkeypatch, tmp_path, capsys
):
    """토크를 켜는 도중 끊기면 다시 풀어 보고, 안 되면 상태를 모른다고만 한다 (Codex R8 3차)."""

    class _CutArm(_HalfTorqueArm):
        def torque(self, on):
            if on:
                self.calls.append(("torque", on))
                raise KeyboardInterrupt
            return super().torque(on)

    arm = _CutArm([Q1, Q1, Q1], off_ok=False)
    th, out, argv = _run_teach(monkeypatch, tmp_path, arm, ["y", "", "", "", "", ""])
    with pytest.raises(SystemExit):
        th.main(argv)
    text = capsys.readouterr().out
    assert "토크 상태를 모릅니다" in text and "토크가 풀린 채" not in text
    assert arm.calls[-2:] == [("torque", False), "close"] and not out.exists()


# ---------- 놓을 때 손목 돌리기 (12/04) ----------
def _roll_kin(_arm_id):
    """관절 = (x, y, z, 기울기, 손목 돌리기): 집게를 매트 y 축으로 기울인 뒤 자기 축으로 돌린다."""

    def frame(q):
        a, r = np.radians(q[3]), np.radians(q[4])
        ry = np.array([[np.cos(a), 0, np.sin(a)], [0, 1, 0], [-np.sin(a), 0, np.cos(a)]])
        rz = np.array([[np.cos(r), -np.sin(r), 0], [np.sin(r), np.cos(r), 0], [0, 0, 1]])
        return ry @ rz

    def solve(x, y, z, yaw, seed, down):
        return (x, y, z, 0.0, 0.0)

    return pk.Kinematics(
        solve,
        lambda q: (np.array([1.0, 0.0]), np.array([0.0, 1.0])),
        lambda q: np.array([q[0], q[1], q[2]], float),
        None,
        frame,
    )


def test_tilted_release_turns_wrist_so_long_piece_stays_above_mat():
    """45° 기운 놓는 자세: x 로 뻗은 3칸 막대 끝이 매트 아래 → 손목 90° 돌리면 들린다."""
    from app.skills import grasp

    kin = _roll_kin("follower_1")
    corners = grasp.piece_corners([(0, 0, 0), (1, 0, 0), (2, 0, 0)], (200.0, 320.0), 0.0, 25.0)

    def plan(rolls):
        return motion.plan_pick_taught(
            kin.solve,
            kin.tip,
            None,
            motion.Spot(175.0, 320.0, 0.0),  # 끝 칸을 쥠 → 50mm 가 x 로 뻗음
            motion.TaughtPlace((45, 160, 120, 45, 0), (45, 150, 35, 45, 0)),
            ((20.0, 70.0), (120.0, 170.0)),
            OPEN,
            CLOSE,
            area=CHECKED,
            limits=None,
            held_at=lambda q: motion.held_low(kin.tip, kin.frame, q, corners),
            rolls=rolls,
        )

    # 손목 후보가 0° 뿐이면 올려 맞춘다 (12/08)
    p0 = plan((0.0,))
    assert any("계산으로 올림" in n for n in p0.notes)
    # 가르친 높이 그대로 되는 손목이 있으면 그것을 먼저 쓴다 (올리지 않음)
    p = plan((0.0, 90.0))
    assert not any("계산으로 올림" in n for n in p.notes)
    rel, top = _step(p, "놓는 자세 (가르친 자세)"), _step(p, "전달 칸 위 (가르친 자세)")
    assert rel.joints[4] == 90.0 and top.joints[4] == 90.0  # 칸 위부터 돌림
    assert float(rel.guard_tip(rel.joints)[2]) >= 0.0
    assert any("손목 +90°" in n for n in p.notes)


def test_wrist_roll_skips_angles_outside_joint_limit():
    kin = _roll_kin("follower_1")
    lim = ((-1e3, -1e3, -1e3, -1e3, -70.0), (1e3, 1e3, 1e3, 1e3, 163.0))
    corners = [(175.0 + dx, 320.0, z) for dx in (-12.5, 62.5) for z in (0.0, 25.0)]
    # 올려 맞추기 상한을 0 으로 두어 손목 후보만 본다 (범위 밖 -90° 는 건너뜀)
    with (
        mock.patch.object(motion, "MAX_TAUGHT_RAISE_MM", 0.0),
        pytest.raises(ValueError, match="관절 5 범위"),
    ):
        motion.plan_pick_taught(
            kin.solve,
            kin.tip,
            None,
            motion.Spot(175.0, 320.0, 0.0),
            motion.TaughtPlace((45, 160, 120, 45, 0), (45, 150, 35, 45, 0)),
            ((20.0, 70.0), (120.0, 170.0)),
            OPEN,
            CLOSE,
            area=CHECKED,
            limits=lim,
            held_at=lambda q: motion.held_low(kin.tip, kin.frame, q, corners),
            rolls=(0.0, -90.0),
        )


def test_skill_tries_release_rolls():
    assert pk.RELEASE_ROLLS[0] == 0.0 and {90.0, -90.0} <= set(pk.RELEASE_ROLLS)


@pytest.mark.slow
def test_ik_pick_place_to_slot_plan_only(capsys):
    """전달 칸 모드: 팔 없이 HandOverSkill 계획을 보여 준다 (실제 IK · 가르친 자세 파일)."""
    from spikes import ik_pick_place as ipp

    ipp.main(
        [
            "--arm",
            "follower_1",
            "--from",
            "175",
            "320",
            "0",
            "--to-slot",
            "H1",
            "--piece",
            "soma_l",
            "--open",
            "40",
            "--close",
            "5",
            "--plan-only",
        ]
    )
    out = capsys.readouterr().out
    assert "→ H1" in out and "놓는 자세 (가르친 자세)" in out


def test_ik_pick_place_to_slot_needs_piece_and_no_to():
    from spikes import ik_pick_place as ipp

    base = ["--arm", "follower_1", "--from", "175", "320", "0", "--open", "40", "--close", "5"]
    with pytest.raises(SystemExit, match="--piece"):
        ipp.main([*base, "--to-slot", "H1", "--plan-only"])
    with pytest.raises(SystemExit, match="같이 쓸 수 없습니다"):
        ipp.main([*base, "--to-slot", "H1", "--piece", "soma_l", "--to", "220", "360", "0"])


def _to_slot_args(*extra):
    return [
        "--arm", "follower_1", "--from", "175", "320", "0", "--open", "40", "--close", "5",
        "--to-slot", "H1", "--piece", "soma_t", *extra,
    ]  # fmt: skip


def test_ik_pick_place_to_slot_rejects_options_it_would_ignore(monkeypatch):
    """--to-slot 은 잡는 높이 · 놓는 자세 · IK 를 Skill 로 정하니 바꾸는 옵션은 거부 (Codex R9)."""
    from spikes import ik_pick_place as ipp

    monkeypatch.setattr(ipp, "connect", lambda *_a: pytest.fail("연결 전에 거부해야 함"))
    gz, pz = str(ipp.GRASP_Z_MM), str(ipp.GRASP_Z_MM + ipp.PLACE_LIFT_MM)
    for extra in (
        ["--no-down-bias"],
        ["--grasp-z", "12"],
        ["--place-z", "20"],
        ["--grasp-z", gz],
        ["--place=" + pz],  # 축약형 (R9-3)
        ["--place-z", pz],
    ):  # 기본값을 적어도 거부 (R9-2)
        with pytest.raises(SystemExit, match="쓰지 않습니다"):
            ipp.main(_to_slot_args(*extra))


def test_ik_pick_place_to_slot_unchecked_arm_needs_opt_in(monkeypatch):
    """칸별 값(slot_grips)에 묶인 팔은 이 도구가 그 제한 없이 계획하므로 --allow-outside 없이
    연결하지 않는다 (R9). 12/09 부터 팔 2 기본값은 칸별 값이 없어 연결까지 간다."""
    from spikes import ik_pick_place as ipp

    class Reached(Exception):
        pass

    def reached(*_a):
        raise Reached

    args = ["--arm", "follower_2", "--from", "430", "330", "0", "--open", "90", "--close", "5"]
    args += ["--to-slot", "H2", "--piece", "soma_t"]
    bound = replace(pk.DEFAULT_SETUPS["follower_2"], slot_grips=pk.FOLLOWER_2_GRIPS)
    with monkeypatch.context() as m:
        m.setitem(pk.DEFAULT_SETUPS, "follower_2", bound)
        m.setattr(ipp, "connect", lambda *_a: pytest.fail("연결 전에 거부해야 함"))
        with pytest.raises(SystemExit, match="--allow-outside"):
            ipp.main(args)
    monkeypatch.setattr(ipp, "connect", reached)
    monkeypatch.setattr(ipp, "confirm", lambda _t: True)
    with pytest.raises(Reached):
        ipp.main(args)


def test_ik_pick_place_to_slot_uses_arm_defaults(monkeypatch):
    """보정 · 잡는 높이를 안 주면 그 팔의 Skill 기본값 (앱과 같은 값). 주면 그 값."""
    from spikes import ik_pick_place as ipp

    seen = {}

    def fake_run(args):
        seen.update(shift=args.grasp_shift, bias=args.mat_bias, lower=args.grasp_lower)
        seen["fix"] = args.fix

    monkeypatch.setattr(ipp, "run_to_slot", fake_run)
    base = [
        *("--to-slot", "H2", "--piece", "soma_t", "--from", "430", "330", "0"),
        *("--open", "90", "--close", "5", "--plan-only"),
    ]
    ipp.main(["--arm", "follower_2", *base])
    # 위치별 손끝 보정도 앱 값을 따른다 (Codex 12/14 F4)
    assert seen.pop("fix") is pk.DEFAULT_SETUPS["follower_2"].tip_fix is not None
    assert seen == {"shift": [0.0, -13.0], "bias": [-9.0, 3.0], "lower": 3.0}
    ipp.main(["--arm", "follower_1", *base])
    assert seen.pop("fix") is pk.DEFAULT_SETUPS["follower_1"].tip_fix
    assert seen == {
        "shift": list(motion.GRASP_SHIFT_MM),
        "bias": list(motion.MAT_BIAS_MM),
        "lower": pk.DEFAULT_SETUPS["follower_1"].grasp_lower_mm,  # 12/14 7.5
    }
    ipp.main(["--arm", "follower_2", *base, "--mat-bias", "-20", "12", "--grasp-lower", "1"])
    assert seen["bias"] == [-20.0, 12.0] and seen["lower"] == 1.0
    for bad in ("8", "-1", "nan"):  # 12/14 상한 7.5 (GRASP_LOWER_MAX_MM)
        with pytest.raises(SystemExit, match="--grasp-lower"):
            ipp.main(["--arm", "follower_2", *base, "--grasp-lower", bad])
    # 칸 사이 옮기기 (--to-slot 없음) 는 팔 2 라도 예전 도구 기본값 (Codex 12/09 재검토 NEW)
    got = {}

    class Stop(Exception):
        pass

    def fake_aim(_solve, _axes, _spot, _above, _seed, shift, bias, fix=None):
        got.update(shift=list(shift), bias=list(bias), fix=fix)
        raise Stop

    monkeypatch.setattr(ipp, "aim_grasp", fake_aim)
    with pytest.raises(Stop):
        ipp.main(
            "--arm follower_2 --from 430 320 0 --to 470 320 0 --open 90 --close 5 "
            "--grasp-z 30 --above 70 --plan-only".split()
        )
    # 칸 사이 옮기기는 --tip-fix 를 줄 때만 위치별 보정 (Codex 12/14 F5)
    assert got == {
        "shift": list(motion.GRASP_SHIFT_MM),
        "bias": list(motion.MAT_BIAS_MM),
        "fix": None,
    }
    with pytest.raises(SystemExit, match="--grasp-lower"):  # 칸 사이 옮기기에는 안 씀
        ipp.main(
            "--arm follower_1 --from 150 330 0 --to 200 330 0 --open 40 --close 5 "
            "--grasp-lower 1".split()
        )


def _live_to_slot(monkeypatch, answers, choose_wrap=None):
    """실제 IK · 가짜 팔로 --to-slot 실행 흐름만 본다 (팔은 MockJointArm)."""
    from spikes import ik_pick_place as ipp
    from spikes.try_handover import DEFAULT_STANDBY

    q = ipp.mat_solver("follower_1")(*DEFAULT_STANDBY["follower_1"], 0.0, None, False)
    arm = MockJointArm([*map(float, q[:5]), 40.0])
    arm.close = lambda: None
    monkeypatch.setattr(ipp, "connect", lambda *_a: arm)
    prompts = []

    def confirm(text):
        prompts.append(text)
        return answers.pop(0)

    monkeypatch.setattr(ipp, "confirm", confirm)
    monkeypatch.setattr("builtins.input", lambda _t="": "")
    if choose_wrap is not None:
        monkeypatch.setattr(pk.HandOverSkill, "choose", choose_wrap(pk.HandOverSkill.choose))
    ipp.main(_to_slot_args())
    return arm, prompts


def test_ik_pick_place_to_slot_asks_slot_is_clear_before_moving(monkeypatch, tmp_path):
    from spikes import ik_pick_place as ipp

    monkeypatch.setattr(ipp, "LOG_DIR", tmp_path)
    arm, prompts = _live_to_slot(monkeypatch, [True, False])
    assert "전달 칸 H1 이 비었고" in prompts[1]
    assert arm.sent == []  # 칸 확인에서 q → 움직이지 않음


@pytest.mark.slow
def test_ik_pick_place_to_slot_reconfirms_when_plan_changes(monkeypatch, tmp_path, capsys):
    """확인한 뒤 다시 계산한 계획이 다르면 다시 보여 주고 다시 묻는다 (Codex R9)."""
    from spikes import ik_pick_place as ipp

    monkeypatch.setattr(ipp, "LOG_DIR", tmp_path)
    calls = []

    def wrap(real):
        def choose(self, *a, **k):
            calls.append(1)
            if len(calls) == 2:  # 출발 확인 바로 뒤: 계획이 달라졌다고 보게
                return None, {"code": "X", "reasons": []}
            return real(self, *a, **k)

        return choose

    arm, prompts = _live_to_slot(monkeypatch, [True, True, True, False], wrap)
    out = capsys.readouterr().out
    assert "계획이 바뀌었습니다" in out
    assert sum("출발" in t for t in prompts) == 2 and arm.sent == []  # 두 번째 확인에서 q


@pytest.mark.slow
def test_ik_pick_place_to_slot_does_not_run_a_plan_other_than_confirmed(
    monkeypatch, tmp_path, capsys
):
    """확인 뒤 execute 안에서 다시 고른 계획이 다르면 움직이지 않는다 (Codex R9-2)."""
    import dataclasses

    from spikes import ik_pick_place as ipp

    monkeypatch.setattr(ipp, "LOG_DIR", tmp_path)
    calls = []

    def wrap(real):
        def choose(self, *a, **k):
            calls.append(1)
            c, why = real(self, *a, **k)
            if len(calls) == 3 and c is not None:  # execute 안: 다른 계획이 골라졌다고 보게
                steps = list(reversed(c.plan.steps))
                return dataclasses.replace(c, plan=dataclasses.replace(c.plan, steps=steps)), why
            return c, why

        return choose

    arm, _ = _live_to_slot(monkeypatch, [True, True, True], wrap)
    assert len(calls) == 3 and arm.sent == []
    assert "STATE_INVALID" in capsys.readouterr().out


def test_rel_floor_keeps_mat_floor_when_start_is_above():
    """출발점이 기준 위면 상대 바닥을 안 쓴다 — 두 끝이 매트 위여도 중간이 내려가면 막음 (R9)."""
    tip = lambda q: np.array([q[0], q[1], q[2] - 4.5 * math.sin(math.pi * q[3])])  # noqa: E731
    guard = motion.step_guard(tip, None)
    start, target = [0.0, 0.0, 3.0, 0.0, 0.0, CLOSE], [0.0, 0.0, 4.0, 1.0, 0.0, CLOSE]
    assert guard(start, target, None, None, 0.0, None, floor_rel=True) != ""  # 중간 −1mm
    # 바닥 바로 위 (0.5mm) 에서 출발해도 기준 그대로 (Codex R9-2: 중간 −0.25mm)
    tip2 = lambda q: np.array([q[0], q[1], q[2] - 0.75 * math.sin(math.pi * q[3])])  # noqa: E731
    g2 = motion.step_guard(tip2, None)
    s2, t2 = [0.0, 0.0, 0.5, 0.0, 0.0, CLOSE], [0.0, 0.0, 0.5, 1.0, 0.0, CLOSE]
    assert g2(s2, t2, None, None, 0.0, None, floor_rel=True) != ""
    # 이미 처져 기준 아래에서 출발하면 그보다 더 내려가지만 않으면 된다
    low, up = [0.0, 0.0, -2.0, 0.0, 0.0, CLOSE], [0.0, 0.0, 8.0, 0.0, 0.0, CLOSE]
    assert guard(low, up, None, None, 0.0, None, floor_rel=True) == ""
    deeper = [0.0, 0.0, -6.0, 0.0, 0.0, CLOSE]
    assert guard(low, deeper, None, None, 0.0, None, floor_rel=True) != ""


def test_sagged_arm_can_still_open_gripper_at_slot():
    """놓는 자세에서 팔이 처져 계산상 조각이 매트 아래여도, 더 내려가지 않는 걸음은 막지 않는다.

    12/04 팔 2: 놓는 자세 계산 31mm → 읽은 16mm. 칸 쪽 걸음만 상대 기준, 옮기는 길은 그대로.
    """
    sk = taught_skill()
    w = world(objs=[piece(cls="soma_t", x=175.0, y=320.0)])
    c, _ = sk.choose(GIVE, w, w.objects[0])
    guard = motion.step_guard(fake_kin("follower_1").tip, CHECKED)
    opened = _step(c.plan, "집게 열기")
    sag = [45.0, 150.0, 10.0, 0.0, 0.0, CLOSE]  # 손끝 10mm (계획 30) → 쥔 조각 바닥 −2.5
    assert opened.guard_floor_rel
    assert (
        guard(
            sag,
            opened.joints,
            opened.spot_xy,
            opened.guard_area,
            opened.guard_floor_mm,
            opened.guard_tip,
            floor_rel=True,
        )
        == ""
    )
    # 상대 기준이 없으면 막힌다 (전과 같음) · 옮기는 걸음은 상대 기준을 쓰지 않는다
    assert guard(sag, opened.joints, None, opened.guard_area, 0.0, opened.guard_tip) != ""
    assert not _step(c.plan, "전달 칸 위 (가르친 자세)").guard_floor_rel


# ---------------- 놓은 칸에 모르는 물건 (결정 1-6) ----------------
def _unknown_after():
    slots = {"2": Slot("2", "storage", (215.0, 365.0, 0.0), (50.0, 50.0), "_0")}
    return world(objs=[piece(oid="다른 것")], slots=slots)


def test_an_unknown_thing_in_the_place_slot_is_not_called_a_mismatch():
    r = skill(observe=_unknown_after).execute(PICK, world())
    assert (r.status, r.failure_code) == ("HOLD", "STATE_INVALID")
    assert r.observations["verified"] is False and r.observations["dest_unknown"] is True


def test_an_unknown_thing_in_the_place_slot_is_fine_when_unverified_is_allowed():
    r = skill(observe=_unknown_after, allow_unverified=True).execute(PICK, world())
    assert r.status == "SUCCESS" and r.observations["verified"] is False


@pytest.mark.parametrize(("d", "near"), [(59.0, True), (61.0, False)])
def test_hand_near_the_handover_slot_is_sixty_mm(d, near):
    from app.core.types import HandInfo

    w = world(hands=[HandInfo((60.0 + d, 130.0, 0.0), True, "human")])
    assert pk.HandOverSkill._hand_near(w, w.slots["H1"]) is near


def test_tip_fix_moves_only_the_tip_targets():
    """위치별 손끝 보정 (12/14): 집는 · 놓는 손끝 목표만 keep_ref 만큼 옮기고 나머지는 같다."""
    fix = motion.TipFix(m=((0.05, 0.0), (0.0, 0.05)), c=(0.0, 0.0), ref=(150.0, 330.0))
    base = skill()
    assert base.execute(PICK, world()).status == "SUCCESS"
    fixed = skill(setups={a: setup(tip_fix=fix) for a in ("follower_1", "follower_2")})
    assert fixed.execute(PICK, world()).status == "SUCCESS"
    old, new = base.arms["follower_1"].sent, fixed.arms["follower_1"].sent
    assert len(old) == len(new)
    for i in (1, 5):  # A 로 내려감 · B 로 내려감 (가짜 계산: 관절 = 매트 손끝)
        assert new[i][:2] == pytest.approx(fix.keep_ref(old[i][0], old[i][1]))
        assert new[i][2:] == pytest.approx(old[i][2:])
    assert np.hypot(new[5][0] - old[5][0], new[5][1] - old[5][1]) > 1.0  # ref 에서 먼 B 는 옮겨짐
