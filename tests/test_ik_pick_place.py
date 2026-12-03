"""#4 IK 집어 옮기기 시험 도구 — 계산 · 순서 · 멈춤을 가짜 팔로 확인한다 (실제 팔 없음)."""

import numpy as np
import pytest

from spikes import ik_pick_place as pp

A, B = pp.Spot(150, 330, 0), pp.Spot(220, 360, 90)
START = [0.0, 0.0, 0.0, 70.0, 0.0, 40.0]


def fake_solver(fail_at=None):
    """매트 x, y, z 를 관절값처럼 돌려주는 가짜 IK. fake_tip 과 짝."""
    calls = []

    def solve(x, y, z, yaw, seed, down):
        calls.append((x, y, z, yaw, down))
        if fail_at is not None and (x, y, z) == fail_at:
            return None
        return (x, y, z, yaw, 0.0)

    solve.calls = calls
    return solve


def fake_tip(q):
    return np.array([q[0], q[1], q[2]], float)


def test_plan_order_and_gripper():
    plan = pp.plan_pick_place(fake_solver(), fake_tip, [150, 330, 80, 0, 0, 40], A, B, 40, 5)
    names = [s.name for s in plan.steps]
    assert names[0].startswith("A 위") and names[-1] == "B 위로 빠지기"
    kinds = [s.kind for s in plan.steps]
    assert kinds.count("close") == 1 and kinds.count("open") == 1
    assert kinds.index("close") < kinds.index("open")
    grip = [s.joints[pp.GRIPPER] for s in plan.steps]
    assert grip == [40, 40, 5, 5, 5, 5, 40, 40]
    # 집기 · 놓기 자세는 잡는 높이, 위 자세는 ABOVE 높이
    assert plan.steps[1].joints[:3] == (150, 330, pp.GRASP_Z_MM)
    assert plan.steps[3].joints[:3] == (150, 330, pp.ABOVE_MM)
    assert plan.steps[5].joints[:3] == (220, 360, pp.GRASP_Z_MM)


def test_down_poses_use_command_bias():
    s = fake_solver()
    pp.plan_pick_place(s, fake_tip, [150, 330, 80, 0, 0, 40], A, B, 40, 5)
    downs = {c[2]: c[4] for c in s.calls}
    assert downs[pp.GRASP_Z_MM] is True and downs[pp.ABOVE_MM] is False


def test_ik_fail_stops_before_moving():
    with pytest.raises(ValueError, match="b_down"):
        pp.plan_pick_place(
            fake_solver(fail_at=(220, 360, pp.GRASP_Z_MM)), fake_tip, START, A, B, 40, 5
        )


def test_low_path_rejected():
    # 출발 자세가 바닥(높이 0)이면 A 위로 가는 길이 너무 낮다
    with pytest.raises(ValueError, match="출발"):
        pp.plan_pick_place(fake_solver(), fake_tip, [150, 330, 0, 0, 0, 40], A, B, 40, 5)


def test_bad_gripper_values():
    with pytest.raises(ValueError):
        pp.plan_pick_place(fake_solver(), fake_tip, START, A, B, 5, 40)  # 닫기 > 열기


def test_held():
    assert pp.held(40.0, 12.0, 5.0)
    assert not pp.held(40.0, 5.5, 5.0)  # 끝까지 닫힘 = 못 쥠
    assert not pp.held(15.0, 15.0, 5.0)  # 중간에 걸려 안 움직임 = 쥔 것 아님 (리뷰 F4)
    assert not pp.held(40.0, None, 5.0)
    assert not pp.held(None, 12.0, 5.0)


def test_gripper_values_need_room_for_detection():
    # 닫기 38 · 열기 40 이면 쥠 판정을 믿을 수 없다 (리뷰 F4)
    with pytest.raises(ValueError):
        pp.plan_pick_place(fake_solver(), fake_tip, START, A, B, 40, 38)


AREA = ((95.0, 255.0), (260.0, 375.0))


def test_path_outside_area_rejected():
    # 출발 자세가 확인 범위 밖 (x 400) 이면 출발 길이 범위 밖을 지난다 (리뷰 F3)
    with pytest.raises(ValueError, match="범위 밖"):
        pp.plan_pick_place(
            fake_solver(), fake_tip, [400, 330, 80, 0, 0, 40], A, B, 40, 5, area=AREA
        )
    # 범위 안 출발이면 통과
    pp.plan_pick_place(fake_solver(), fake_tip, [150, 330, 80, 0, 0, 40], A, B, 40, 5, area=AREA)


def test_plan_without_start_skips_entry_path():
    plan = pp.plan_pick_place(fake_solver(), fake_tip, None, A, B, 40, 5, area=AREA)
    assert not any("출발" in n for n in plan.notes)


def test_moved():
    assert not pp.moved([0, 0, 0, 0, 0, 40], [1, -1, 0, 0, 0, 5])  # 집게는 안 봄
    assert pp.moved([0, 0, 0, 0, 0, 40], [0, 0, 3, 0, 0, 40])


def test_confirm_only_enter_starts(monkeypatch):
    answers = iter(
        ["n", "no", " ", "	", ""]
    )  # 공백만 친 것도 다시 묻는다  # 엉뚱한 입력은 다시 묻는다 (리뷰 F1)
    monkeypatch.setattr("builtins.input", lambda _t: next(answers))
    assert pp.confirm("?") is True
    answers2 = iter(["y", "q"])
    monkeypatch.setattr("builtins.input", lambda _t: next(answers2))
    assert pp.confirm("?") is False


def test_in_area():
    assert pp.in_area("follower_1", A)
    assert not pp.in_area("follower_1", pp.Spot(300, 330, 0))
    assert not pp.in_area("follower_2", A)  # 팔 2 는 아직 확인한 범위 없음


class FakeArm:
    """SO101Arm 과 같은 모양: move_joints · read_joints · stop."""

    def __init__(
        self, gripper_after_close=15.0, estop_at=None, stuck_gripper=None, lag=None, jam_open=False
    ):
        self.jam_open = jam_open  # 한 번 닫은 뒤로 집게가 안 열림
        self.closed_once = False
        self.joints = list(START)
        self.stuck = stuck_gripper  # 집게가 이 값에 걸려 안 움직임
        self.lag = lag  # (몇 번째 명령 뒤, 관절 번호, 어긋남) — 목표에 다 못 감 흉내
        self.sent = []
        self.stops = 0
        self.error = ""
        self.g_close = gripper_after_close
        self.estop_at = estop_at

    def move_joints(self, target, speed, should_stop=None):
        assert speed <= pp.SPEED_MAX
        for _ in range(30):  # 걸음 30번 흉내 → should_stop 을 3번 부름
            if should_stop and should_stop():
                return "ESTOP"
        self.sent.append(list(target))
        if self.estop_at is not None and len(self.sent) == self.estop_at:
            return "ESTOP"
        self.joints = list(target)
        if target[pp.GRIPPER] < self.g_close:
            self.closed_once = True
        if self.lag and len(self.sent) == self.lag[0]:
            self.joints[self.lag[1]] += self.lag[2]  # move_joints 는 그래도 SUCCESS
        return "SUCCESS"

    def read_joints(self):
        j = list(self.joints)
        if self.stuck is not None:
            j[pp.GRIPPER] = self.stuck
        elif self.jam_open and self.closed_once:
            j[pp.GRIPPER] = self.g_close
        elif j[pp.GRIPPER] < self.g_close:  # 조각이 있으면 이 이상 안 닫힘
            j[pp.GRIPPER] = self.g_close
        return j

    def stop(self):
        self.stops += 1


def _plan():
    return pp.plan_pick_place(fake_solver(), fake_tip, [150, 330, 80, 0, 0, 40], A, B, 40, 5)


def test_execute_done():
    arm = FakeArm()
    r = pp.execute(arm, _plan(), 10, 5, 40, danger=lambda: "", settle_s=0)
    assert r.status == "DONE"
    assert len(arm.sent) == 8 and arm.stops == 0


def test_execute_missed_stops_after_close():
    arm = FakeArm(gripper_after_close=5.0)  # 끝까지 닫힘 = 조각 놓침
    r = pp.execute(arm, _plan(), 10, 5, 40, settle_s=0)
    assert r.status == "MISSED" and r.at == "집게 닫기"
    assert len(arm.sent) == 3 and arm.stops == 1


def test_execute_danger_stops():
    arm = FakeArm()
    r = pp.execute(arm, _plan(), 10, 5, 40, danger=lambda: "3 elbow_flex 부하 90%", settle_s=0)
    assert r.status == "ESTOP" and "부하" in r.message and r.at == "A 위 (집게 열기)"
    assert arm.sent == []  # 출발 전 검사에서 막혀 명령을 하나도 안 보냄 (리뷰 F2)
    assert arm.stops == 1  # 그래도 정지는 부른다 (리뷰 3차 NEW)


def test_execute_danger_during_move_stops():
    calls = {"n": 0}

    def danger():
        calls["n"] += 1
        return "" if calls["n"] == 1 else "2 shoulder_lift 온도 70°C"

    arm = FakeArm()
    r = pp.execute(arm, _plan(), 10, 5, 40, danger=danger, settle_s=0)
    assert r.status == "ESTOP" and "온도" in r.message
    assert arm.sent == [] and arm.stops == 1


def test_execute_estop_from_arm():
    arm = FakeArm(estop_at=2)
    r = pp.execute(arm, _plan(), 10, 5, 40, settle_s=0)
    assert r.status == "ESTOP" and r.at == "A 로 내려감" and arm.stops == 1


def test_tip_mat_matches_ik():
    """실제 IK: 팔 1 확인 범위 안 한 점을 풀고 fk 로 되돌리면 그 점 근처 (명령 보정 없는 자세)."""
    q = pp.mat_solver("follower_1")(180, 340, 50, 0, None, False)
    assert q is not None
    p = pp.tip_mat("follower_1", q)
    assert np.hypot(p[0] - 180, p[1] - 340) < 3 and abs(p[2] - 50) < 3


def test_cli_rejects_outside_area():
    with pytest.raises(SystemExit):
        pp.main("--from 400 330 0 --to 150 330 0 --open 40 --close 5 --plan-only".split())


def test_cli_rejects_fast_speed():
    with pytest.raises(SystemExit):
        pp.main(
            "--from 150 330 0 --to 220 360 0 --open 40 --close 5 --speed 50 --plan-only".split()
        )


def test_execute_missed_when_gripper_does_not_move():
    arm = FakeArm(stuck_gripper=15.0)  # 닫기 전후 둘 다 15 (리뷰 F4)
    r = pp.execute(arm, _plan(), 10, 5, 40, settle_s=0)
    assert r.status == "MISSED" and arm.stops == 1


def _guard():
    return pp.step_guard(fake_tip, AREA)


def test_guard_checks_actual_start_pose():
    # 계획은 범위 안에서 했지만 출발 직전 실제 자세가 범위 밖 (x 400) (리뷰 F2)
    arm = FakeArm()
    arm.joints = [400, 330, 80, 0, 0, 40]
    r = pp.execute(arm, _plan(), 10, 5, 40, settle_s=0, guard=_guard())
    assert r.status == "ESTOP" and "범위 밖" in r.message and arm.sent == []


def test_guard_checks_each_step_from_actual_pose():
    # 4번째 명령(A 위로 들기) 뒤 x 가 +300 어긋남 → 다음 걸음 전에 멈춤 (리뷰 F3)
    arm = FakeArm(lag=(4, 0, 300.0))
    arm.joints = [150, 330, 80, 0, 0, 40]
    r = pp.execute(arm, _plan(), 10, 5, 40, settle_s=0, guard=_guard())
    assert r.status == "ESTOP" and r.at == "B 위" and len(arm.sent) == 4 and arm.stops == 1


def test_guard_rejects_low_sweep():
    # 들기 뒤 높이가 45mm 처짐 (50 → 5mm) → 옆으로 옮기는 길이 15mm 아래를 지남
    arm = FakeArm(lag=(4, 2, -45.0))
    arm.joints = [150, 330, 80, 0, 0, 40]
    r = pp.execute(arm, _plan(), 10, 5, 40, settle_s=0, guard=_guard())
    assert r.status == "ESTOP" and r.at == "B 위" and "내려갑니다" in r.message


def test_guard_allows_normal_run():
    arm = FakeArm()
    arm.joints = [150, 330, 80, 0, 0, 40]
    r = pp.execute(arm, _plan(), 10, 5, 40, settle_s=0, guard=_guard())
    assert r.status == "DONE" and len(arm.sent) == 8


def test_a_b_too_close_rejected():
    with pytest.raises(ValueError, match="가깝"):
        pp.plan_pick_place(fake_solver(), fake_tip, START, A, pp.Spot(158, 330, 0), 40, 5)


def test_guard_vertical_exception_only_for_vertical_steps():
    g = _guard()
    # 들기: 잡는 높이 12.5 → 50, 수평 그대로 → 허용
    assert g([150, 330, 12.5, 0, 0], [150, 330, 50, 0, 0], (150, 330)) == ""
    # 낮은 자세 (5mm) 에서 옆으로 30mm 옮기기 → 막음 (리뷰 3차 F3)
    assert "내려갑니다" in g([150, 330, 5, 0, 0], [180, 330, 50, 0, 0])
    # 위 자세에 30mm 못 간 채 내려가기 → 옆에서 쓸고 들어가므로 막음 (R2-G1)
    assert "벗어납니다" in g([180, 330, 50, 0, 0], [150, 330, 12.5, 0, 0], (150, 330))
    # 잡는 높이가 15mm 넘어도 (--grasp-z 20) 수직 걸음이면 통로를 본다 (R2-G1 2회차)
    assert "벗어납니다" in g([180, 330, 50, 0, 0], [150, 330, 20, 0, 0], (150, 330))
    # 실제 출발점이 목표보다 낮아도 통로 중심은 집기 자리 (R2-G1 3회차)
    assert "벗어납니다" in g([168, 330, 16, 0, 0], [150, 330, 25, 0, 0], (150, 330))
    # 위 자세끼리 옮기기는 15mm 이상이면 허용
    assert g([150, 330, 50, 0, 0], [220, 360, 50, 0, 0]) == ""


def test_execute_stops_when_approach_misses():
    # A 위 자세에 x 30mm 못 감 → 내려가기 전에 멈춤 (R2-G1)
    arm = FakeArm(lag=(1, 0, 30.0))
    arm.joints = [150, 330, 80, 0, 0, 40]
    r = pp.execute(arm, _plan(), 10, 5, 40, settle_s=0, guard=_guard())
    assert r.status == "ESTOP" and r.at == "A 로 내려감" and len(arm.sent) == 1


def test_execute_checks_motors_while_gripper_settles():
    # 닫기 명령 뒤 기다리는 동안 온도가 오름 → 들기 전에 멈춤 (R2-G2)
    arm = FakeArm()
    arm.joints = [150, 330, 80, 0, 0, 40]

    def danger():
        return "6 gripper 온도 66°C" if len(arm.sent) >= 3 else ""

    r = pp.execute(arm, _plan(), 10, 5, 40, danger=danger, settle_s=0, guard=_guard())
    assert r.status == "ESTOP" and r.at == "집게 닫기" and len(arm.sent) == 3


def test_execute_not_released_when_gripper_jams_open():
    # B 에서 집게가 안 열림 → 빠지기 전에 멈춤 (R2-G4)
    arm = FakeArm(jam_open=True)
    arm.joints = [150, 330, 80, 0, 0, 40]
    r = pp.execute(arm, _plan(), 10, 5, 40, settle_s=0, guard=_guard())
    assert r.status == "NOT_RELEASED" and r.at == "집게 열기" and len(arm.sent) == 7


def test_execute_not_released_when_gripper_stays_where_it_held():
    # 조각을 35% 에서 쥐고, 놓을 때도 35% 에 걸려 안 열림 → 빠지기 전에 멈춤 (R2-G4 2회차)
    arm = FakeArm(gripper_after_close=35.0, jam_open=True)
    arm.joints = [150, 330, 80, 0, 0, 40]
    r = pp.execute(arm, _plan(), 10, 5, 40, settle_s=0, guard=_guard())
    assert r.status == "NOT_RELEASED" and r.at == "집게 열기"
