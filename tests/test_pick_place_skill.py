"""#10 pick_place · hand_over Skill — 팔 고르기 · 놓는 자리 · 실패 코드 · 결과 확인 (가짜 팔)."""

import numpy as np
import pytest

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
    kw.setdefault("allow_unverified", observe is None)
    return cls(arms, setups, observe, danger=lambda _a: lambda: "", kinematics=fake_kin, **kw)


PICK = PlanStep("pick_place", "L0", "2")
GIVE = PlanStep("hand_over", "L0", None)


def test_pick_place_success_moves_piece_center_to_slot():
    sk = skill()
    w = world()
    choice, _ = sk.choose(PICK, w, w.objects[0])
    r = sk.execute(PICK, w)
    assert r.status == "SUCCESS" and r.failure_code is None
    assert r.observations["arm"] == "follower_1"  # 물건 (150, 330) 에 더 가까운 팔
    assert r.observations["placed_on"] == "2" and r.observations["verified"] is False
    a = sk.arms["follower_1"]
    assert len(a.sent) == 8 and sk.arms["follower_2"].sent == []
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
    assert r.observations["verified"] is False and len(sk.arms["follower_1"].sent) == 8


def test_invalid_observation_is_not_trusted():
    bad = world(objs=[piece(x=215.0, y=365.0, slot="2")], valid=False)
    r = skill(observe=lambda: bad).execute(PICK, world())
    assert (r.status, r.failure_code) == ("HOLD", "STATE_INVALID")


def test_default_hand_over_is_out_of_reach_without_motion():
    """F4: 기본 설정(팔 1 확인 범위 y 260~375)으로는 전달 칸 (y 130) 에 갈 길이 없다."""
    a1 = MockJointArm()
    sk = pk.HandOverSkill({"follower_1": a1, "follower_2": MockJointArm()})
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
    assert r.status == "SUCCESS" and len(arms["follower_1"].sent) == 8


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
    r = skill(pk.HandOverSkill).execute(GIVE, w)
    assert r.failure_code == "OUT_OF_REACH"  # 빈 전달 칸이 없어 갈 곳이 없음
    no_h = world(slots={"2": Slot("2", "storage", (215.0, 365.0, 0.0), (50.0, 50.0), None)})
    assert skill(pk.HandOverSkill).check_precondition(GIVE, no_h) == "STATE_INVALID"


def test_default_setups_use_only_checked_arm():
    assert pk.DEFAULT_SETUPS["follower_1"].area == motion.CHECKED_AREA["follower_1"]
    assert pk.DEFAULT_SETUPS["follower_2"].area is None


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


def test_real_ik_slot_3_to_slot_2():
    choice, why = _real_choose("soma_v", 90.0, (135.0, 285.0), (215.0, 365.0))
    assert choice is not None, why
    assert choice.arm_id == "follower_1" and len(choice.plan.steps) == 8


def test_real_ik_refuses_lower_row_it_cannot_reach_vertically():
    """칸 1 → 칸 4 (215, 285): 놓는 점 위 50mm 를 수직으로 못 풀어 출발 전에 막힌다 (12/04)."""
    choice, why = _real_choose("soma_v", 0.0, (135.0, 365.0), (215.0, 285.0))
    assert choice is None and why["code"] == "OUT_OF_REACH"
