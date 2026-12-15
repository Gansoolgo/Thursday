"""접힌 자세 Skill (app/skills/standby.py plan_fold · go_fold · at_fold, 신재석 12/08~12/09).

신재석 브랜치(feature/scenario-variables) 의 test_standby_v2.py 에서 접기 Skill 시험만 옮겨 왔다
(12/11). 가짜 팔과 실제 FK 로 본다. 실제 로봇은 움직이지 않는다.
"""

import math

import numpy as np
import pytest
from test_standby_v2 import AREA_1, ENV_1, GOAL_1, START_OUT, ZERO, tip1

from app.hw.mock_robot import MockJointArm
from app.skills import motion
from app.skills import pick_place as pk
from app.skills import standby as sb

FOLDED_1 = [-83.6, -88.8, 63.9, 82.9, 0.0, 40.0]


def test_folded_start_is_recognised_and_can_start():
    assert sb.folded(tip1, FOLDED_1, "follower_1")
    assert not sb.can_start(tip1, FOLDED_1, ENV_1)  # 예전 기준으로는 못 감
    assert sb.can_start(tip1, FOLDED_1, ENV_1, "follower_1")
    # 사람 구역 위 (ZERO) 는 접힌 자세가 아니라 여전히 못 감
    assert not sb.folded(tip1, ZERO, "follower_1")
    assert not sb.can_start(tip1, ZERO, ENV_1, "follower_1")


def test_picking_area_never_reaches_the_folded_place():
    """집는 범위를 넓혀도 (결정 11) 접힌 자리와 겹치면 안 된다 — 집던 팔을 접힌 것으로 본다."""
    for area in motion.CHECKED_AREA.values():
        assert area[1][1] + motion.AREA_MARGIN_MM <= sb.FOLD_BACK_Y_MM


def test_folded_place_does_not_move_when_the_picking_area_grows(monkeypatch):
    wide = {"follower_1": ((30.0, 270.0), (260.0, 415.0))}
    monkeypatch.setattr(motion, "CHECKED_AREA", {**motion.CHECKED_AREA, **wide})
    assert sb.folded(tip1, FOLDED_1, "follower_1")
    assert not sb.folded(tip1, standby_q1(), "follower_1")


def test_fold_envelope_widens_only_behind_and_outside():
    for arm_id in ("follower_1", "follower_2"):
        env = sb.envelope(arm_id)
        (x0, x1), (y0, y1) = env
        (fx0, fx1), (fy0, fy1) = sb.fold_envelope(arm_id, env)
        assert fy0 == y0  # 사람 쪽(y 작은 쪽)은 그대로
        assert fy1 > y1  # 로봇 뒤쪽만 넓힘
        if arm_id == "follower_1":
            assert fx1 == x1 and fx0 <= x0  # 팔 사이 경계 쪽은 그대로
        else:
            assert fx0 == x0 and fx1 >= x1


def test_go_standby_from_folded_pose_arrives():
    arm = MockJointArm(FOLDED_1, piece_grip=None)
    r = sb.go_standby(arm, "follower_1", GOAL_1, danger=lambda _a: lambda: "", obstacle_top_mm=0)
    assert r.status == "SUCCESS", r.observations
    assert "접힌 자세에서 출발" in r.observations["notes"][0]
    np.testing.assert_allclose(tip1(arm.joints), GOAL_1, atol=1.5)
    assert arm.sent[0][motion.GRIPPER] == 40.0


def test_folded_start_path_still_checks_the_floor():
    # 접힌 자세에서도 길이 기준 아래로 내려가면 거절
    with pytest.raises(ValueError, match="내려갑니다"):
        sb.plan_standby(
            tip1, FOLDED_1, (175.0, 317.5, 20.0), AREA_1, env=ENV_1, obstacle_top_mm=0,
            arm_id="follower_1",
        )  # fmt: skip


FOLD_LOW_1 = [-83.6, -98.6, 85.2, 77.4, 0.0]


def standby_q1():
    return [*motion.reach_pose(tip1, [0.0] * 6, GOAL_1)[:5], 40.0]


def test_fold_low_joint_value_is_low_and_folded():
    p = tip1(FOLD_LOW_1)
    assert abs(p[2] - 30) < 3 and sb.folded(tip1, FOLD_LOW_1, "follower_1")


@pytest.mark.parametrize(
    "text, yes",
    [
        ("팔 접어 줘", True),
        ("써스데이, 다 끝났어", True),
        ("오늘은 여기까지", True),
        ("접어", True),
        ("정리해 줘", False),  # 조각 정리 명령
        ("팔 접어서 S1 에 놔", False),
        ("끝", False),
    ],
)
def test_fold_words(text, yes):
    assert sb.is_fold_request(text, ("써스데이",)) is yes


def test_go_fold_lifts_over_the_mat_edge_then_goes_down_and_back():
    arm = MockJointArm(standby_q1(), piece_grip=None)
    r = sb.go_fold(arm, "follower_1", FOLD_LOW_1, danger=lambda _a: lambda: "")
    assert r.status == "SUCCESS", r.observations
    assert len(arm.sent) == 2  # 받침 위까지 높이를 지키며 → 내려가기
    assert all(s[motion.GRIPPER] == 40.0 for s in arm.sent)  # 집게 그대로
    np.testing.assert_allclose(tip1(arm.joints), tip1(FOLD_LOW_1), atol=1.5)
    # 다시 일어나기: 먼저 들어 올리고 대기 자세로
    n = len(arm.sent)
    r = sb.go_standby(arm, "follower_1", GOAL_1, danger=lambda _a: lambda: "")
    assert r.status == "SUCCESS", r.observations
    assert len(arm.sent) - n == 2 and "들어 올림" in r.observations["notes"][0]
    np.testing.assert_allclose(tip1(arm.joints), GOAL_1, atol=1.5)


def test_fold_path_over_the_mat_keeps_the_floor():
    # 매트 쪽 길은 세운 조각 위 (55mm) — 받침 둘레에서만 낮아진다
    plan = sb.plan_fold(
        tip1, standby_q1(), FOLD_LOW_1, env=ENV_1, arm_id="follower_1", obstacle_top_mm=50.0
    )
    need = sb.path_floor(50.0)
    q0 = standby_q1()
    for st in plan.steps:
        for p in motion.path_tips(tip1, q0, st.joints):
            if motion.inside(ENV_1, p[0], p[1], motion.AREA_MARGIN_MM):
                assert p[2] >= need - 1e-6
        q0 = st.joints


def test_fold_target_must_be_near_the_base():
    with pytest.raises(ValueError, match="받침 가까이"):
        sb.plan_fold(tip1, START_OUT, standby_q1()[:5], env=ENV_1, arm_id="follower_1")


def test_fold_from_human_zone_is_refused_without_moving():
    arm = MockJointArm(ZERO, piece_grip=None)
    r = sb.go_fold(arm, "follower_1", FOLD_LOW_1, danger=lambda _a: lambda: "")
    assert (r.status, r.failure_code) == ("FAILED", "OUT_OF_REACH") and arm.sent == []


def test_real_folded_tips_count_as_folded():
    # 12/08 실측 접힌 손끝: 팔 1 (237, 473, 90) · 팔 2 (336, 480, 94)
    for arm_id, xyz in (("follower_1", (236.6, 472.6, 89.8)), ("follower_2", (336.2, 480.3, 93.7))):
        k = pk.real_kinematics(arm_id)
        q = [*motion.reach_pose(k.tip, [0.0] * 6, xyz)[:5], 40.0]
        assert sb.folded(k.tip, q, arm_id)
        assert sb.can_start(k.tip, q, sb.envelope(arm_id), arm_id)


def test_f3_fold_target_below_absolute_floor_is_refused():
    k = pk.real_kinematics("follower_1")
    low = motion.reach_pose(k.tip, [0.0] * 6, (161.0, 470.0, 0.0))[:5]
    with pytest.raises(ValueError, match="최저"):
        sb.plan_fold(tip1, standby_q1(), low, env=ENV_1, arm_id="follower_1")


def test_f5_fold_is_judged_by_joints_not_just_tip():
    goal = FOLD_LOW_1
    rolled = [*goal[:4], goal[4] + 120.0]
    assert sb.at_joints(goal, goal)
    assert not sb.at_joints(rolled, goal)


def test_r3_new_folded_lift_does_not_cross_the_mat_low():
    # 접힌 자리에서 일어나는 첫 걸음: 출발점이 매트 쪽으로 밀렸으면 실행 직전에 막는다
    plan = sb.plan_standby(
        tip1, [*FOLD_LOW_1, 40.0], GOAL_1, AREA_1, env=ENV_1, obstacle_top_mm=50.0,
        arm_id="follower_1",
    )  # fmt: skip
    first = plan.steps[0]
    assert first.guard_tip is not None and not first.guard_floor_rel
    guard = motion.step_guard(tip1, AREA_1)
    p = tip1(FOLD_LOW_1)
    slid = [*motion.reach_pose(tip1, FOLD_LOW_1, (p[0], p[1] - 14.0, p[2]))[:5], 40.0]
    assert guard(slid, first.joints, None, first.guard_area, first.guard_floor_mm, first.guard_tip)


def test_fold_arrival_allows_rest_pose_sag():
    # 12/08 실물: 팔 2 가 15mm 덜 접힌 채 멈춤 → 접기는 FOLD_ARRIVE_TOL_MM(30) 까지 도착으로 본다
    class Short(MockJointArm):
        def move_joints(self, target, *a, **kw):
            r = super().move_joints(target, *a, **kw)
            p = tip1(self.joints)
            self.joints = [*motion.reach_pose(tip1, self.joints, (p[0], p[1] - 20.0, p[2]))[:5],
                           self.joints[5]]  # fmt: skip
            return r

    arm = Short(standby_q1(), piece_grip=None)
    fold = tuple(float(v) for v in tip1([*FOLD_LOW_1, 40.0])[:3])
    r = sb.go_fold(arm, "follower_1", fold, danger=lambda _a: lambda: "")
    assert r.status == "SUCCESS", r.observations
    assert sb.at_fold(tip1, arm.joints, fold)
    assert sb.ARRIVE_TOL_MM == 30.0  # 대기 자세 기준 (12/14 15 → 30, 팔 1 처짐)


class StuckWristArm(MockJointArm):
    """손끝은 가는데 손목(관절 5)은 안 돈 팔."""

    def move_joints(self, target, *a, **kw):
        keep = self.joints[4]
        r = super().move_joints(target, *a, **kw)
        self.joints = [*self.joints[:4], keep, self.joints[5]]
        return r


def tip_fold_1():
    return tuple(float(v) for v in tip1([*FOLD_LOW_1, 40.0])[:3])


def test_fold_tip_config_with_roll_turns_the_wrist_back():
    start = [*standby_q1()[:4], standby_q1()[4] + 90.0, 40.0]
    arm = MockJointArm(start, piece_grip=None)
    r = sb.go_fold(arm, "follower_1", tip_fold_1(), danger=lambda _a: lambda: "", roll=0.0)
    assert r.status == "SUCCESS", r.observations
    assert arm.joints[4] == pytest.approx(0.0, abs=0.5)
    assert sb.at_fold(tip1, arm.joints, tip_fold_1(), roll=0.0)
    # roll 없음: 예전처럼 손목 그대로
    arm = MockJointArm(start, piece_grip=None)
    r = sb.go_fold(arm, "follower_1", tip_fold_1(), danger=lambda _a: lambda: "")
    assert r.status == "SUCCESS" and arm.joints[4] == pytest.approx(start[4])


def test_fold_joint_config_ignores_roll():
    arm = MockJointArm(standby_q1(), piece_grip=None)
    r = sb.go_fold(arm, "follower_1", FOLD_LOW_1, danger=lambda _a: lambda: "", roll=-60.0)
    assert r.status == "SUCCESS", r.observations
    assert arm.joints[4] == pytest.approx(FOLD_LOW_1[4])  # 관절 5개 설정의 손목 값 그대로
    assert "roll_deg" not in r.observations


def test_fold_arrival_with_wrong_roll_is_hold():
    arm = StuckWristArm([*standby_q1()[:4], 0.0, 40.0], piece_grip=None)
    r = sb.go_fold(arm, "follower_1", tip_fold_1(), danger=lambda _a: lambda: "", roll=30.0)
    assert (r.status, r.failure_code) == ("HOLD", "STATE_INVALID"), r.observations
    assert "손목 돌림" in r.observations["reason"]


def test_at_fold_checks_roll_only_when_set():
    fold = tip_fold_1()
    q = [*FOLD_LOW_1, 40.0]
    turned = [*FOLD_LOW_1[:4], FOLD_LOW_1[4] + 90.0, 40.0]
    assert sb.at_fold(tip1, q, fold, roll=FOLD_LOW_1[4])
    assert not sb.at_fold(tip1, turned, fold, roll=FOLD_LOW_1[4])  # 손목 돈 채 접힘 → 다시 접기
    # roll 없음: 예전처럼 손끝만 본다
    tip_only = math.dist(tip1(turned)[:3], fold) <= sb.FOLD_ARRIVE_TOL_MM
    assert sb.at_fold(tip1, turned, fold) is tip_only
    assert not sb.at_fold(tip1, None, fold, roll=0.0)


CLOSE_1 = pk.DEFAULT_SETUPS["follower_1"].close_pct


def test_at_fold_with_open_gripper_is_not_folded():
    q = [*FOLD_LOW_1, 40.0]
    fold = [float(v) for v in tip1(FOLD_LOW_1)[:3]]
    assert sb.at_fold(tip1, q, fold)  # 예전: 손끝만 봄
    assert not sb.at_fold(tip1, q, fold, close_pct=CLOSE_1)  # 열린 집게 → 다시 접을 대상
    assert sb.at_fold(tip1, [*FOLD_LOW_1, CLOSE_1 + 1.0], fold, close_pct=CLOSE_1)
