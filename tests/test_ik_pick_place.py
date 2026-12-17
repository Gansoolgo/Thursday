"""#4 IK 집어 옮기기 시험 도구 — 계산 · 순서 · 멈춤을 가짜 팔로 확인한다 (실제 팔 없음)."""

import math
from dataclasses import replace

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
    assert names[0].startswith("A 위") and names[-2] == "B 위로 빠지기"
    assert names[-1] == "B 위 — 빈 집게 닫기"  # 놓고 빠진 뒤 빈 집게를 닫는다 (12/09)
    kinds = [s.kind for s in plan.steps]
    assert kinds.count("close") == 1 and kinds.count("open") == 1 and kinds[-1] == "shut"
    assert kinds.index("close") < kinds.index("open")
    grip = [s.joints[pp.GRIPPER] for s in plan.steps]
    assert grip == [40, 40, 5, 5, 5, 5, 40, 40, 5]
    assert plan.steps[-1].joints[:5] == plan.steps[-2].joints[:5]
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
    assert not pp.in_area("follower_2", A)  # 팔 1 쪽 자리는 팔 2 확인 범위 밖


class FakeArm:
    """SO101Arm 과 같은 모양: move_joints · read_joints · stop."""

    def __init__(
        self, gripper_after_close=15.0, estop_at=None, stuck_gripper=None, lag=None, jam_open=False
    ):
        self.jam_open = jam_open  # 한 번 닫은 뒤로 집게가 안 열림
        self.closed_once = False
        self.piece = True  # 쥘 조각이 있음. 쥔 뒤 열면 빠진다 (빈 집게 닫기가 다 닫히게)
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
        elif self.closed_once and not self.jam_open:
            self.piece = False  # 놓음
        if self.lag and len(self.sent) == self.lag[0]:
            self.joints[self.lag[1]] += self.lag[2]  # move_joints 는 그래도 SUCCESS
        return "SUCCESS"

    def read_joints(self):
        j = list(self.joints)
        if self.stuck is not None:
            j[pp.GRIPPER] = self.stuck
        elif self.jam_open and self.closed_once:
            j[pp.GRIPPER] = self.g_close
        elif self.piece and j[pp.GRIPPER] < self.g_close:  # 조각이 있으면 이 이상 안 닫힘
            j[pp.GRIPPER] = self.g_close
        return j

    def stop(self):
        self.stops += 1

    def release_stop(self):
        pass


def _plan():
    return pp.plan_pick_place(fake_solver(), fake_tip, [150, 330, 80, 0, 0, 40], A, B, 40, 5)


def test_execute_done():
    arm = FakeArm()
    r = pp.execute(arm, _plan(), 10, 5, 40, danger=lambda: "", settle_s=0)
    assert r.status == "DONE"
    assert len(arm.sent) == 9 and arm.stops == 0


def test_execute_missed_stops_after_close():
    arm = FakeArm(gripper_after_close=5.0)  # 끝까지 닫힘 = 조각 놓침
    r = pp.execute(arm, _plan(), 10, 5, 40, settle_s=0)
    assert r.status == "MISSED" and r.at == "집게 닫기"
    assert len(arm.sent) == 3 and arm.stops == 1


def test_execute_missed_without_stop_keeps_arm_free_but_sends_no_more_steps():
    # 손목 다시 잡기 (설계 Q3, 12/07 리뷰 ②): 팔은 세우지 않고, 남은 걸음 (들기 · 옮기기) 은 0번
    arm = FakeArm(gripper_after_close=5.0)
    r = pp.execute(arm, _plan(), 10, 5, 40, settle_s=0, stop_on_missed=False)
    assert r.status == "MISSED" and r.at == "집게 닫기"
    assert len(arm.sent) == 3 and arm.stops == 0


def test_execute_missed_without_stop_still_stops_when_gripper_unreadable():
    # 닫은 뒤 집게를 못 읽으면 MISSED 가 확인된 게 아니다 → 예전대로 세움 (12/07 Codex)
    class NoReadAfterClose(FakeArm):
        def move_joints(self, target, speed, should_stop=None):
            self.sent_close = target[pp.GRIPPER] <= 5.0
            return super().move_joints(target, speed, should_stop)

        def read_joints(self):
            return None if getattr(self, "sent_close", False) else super().read_joints()

    arm = NoReadAfterClose(gripper_after_close=5.0)
    r = pp.execute(arm, _plan(), 10, 5, 40, settle_s=0, stop_on_missed=False)
    assert r.status == "MISSED" and arm.stops == 1


def test_execute_missed_without_stop_still_stops_when_gripper_barely_moved():
    # 집게가 거의 안 닫힘 (걸림 · 막힘) 은 "빈 집게가 다 닫힘" 이 아니다 → 세움 (12/09 Codex F2)
    arm = FakeArm(gripper_after_close=39.0)  # 열기 40 → 39: 3% 도 안 닫힘
    r = pp.execute(arm, _plan(), 10, 5, 40, settle_s=0, stop_on_missed=False)
    assert r.status == "MISSED" and r.at == "집게 닫기"
    assert len(arm.sent) == 3 and arm.stops == 1
    # 닫기 전부터 닫기값 가까이 (7%) 에 걸려 안 움직임 — 다 닫힌 것처럼 보여도 세움 (재검토 F2)
    arm = FakeArm(stuck_gripper=7.0)
    r = pp.execute(arm, _plan(), 10, 5, 40, settle_s=0, stop_on_missed=False)
    assert r.status == "MISSED" and arm.stops == 1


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
    assert r.status == "DONE" and len(arm.sent) == 9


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


def test_execute_squeezes_lightly_after_grasp():
    # 쥔 위치 15 → 옮기는 동안 집게 명령 10 (닫기값 5 까지 밀지 않음, 12/03 집게 65°C)
    arm = FakeArm()
    r = pp.execute(arm, _plan(), 10, 5, 40, settle_s=0)
    assert r.status == "DONE" and "15.0 → 옮기는 동안 10.0" in r.message
    grips = [j[pp.GRIPPER] for j in arm.sent]
    assert grips == [40, 40, 5, 10.0, 10.0, 10.0, 40, 40, 5]  # 끝: 빈 집게 닫기


def test_squeeze_never_below_close():
    arm = FakeArm(gripper_after_close=9.0)  # 쥔 위치 9 − 5 = 4 < 닫기 5 → 5
    r = pp.execute(arm, _plan(), 10, 5, 40, settle_s=0)
    assert r.status == "DONE"
    assert [j[pp.GRIPPER] for j in arm.sent][3:6] == [5, 5, 5]


def test_probe_steps_go_down_and_back_up():
    steps, up = pp.probe_steps(fake_solver(), A, START, 5, pp.GRASP_Z_MM, pp.ABOVE_MM)
    assert [s.joints[:3] for s in steps] == [(150, 330, pp.ABOVE_MM), (150, 330, pp.GRASP_Z_MM)]
    assert steps[1].spot_xy == (150, 330) and up.joints == steps[0].joints
    assert all(s.joints[pp.GRIPPER] == 5 for s in [*steps, up])  # 닫은 채로 내려가 손끝 한 점


def test_probe_run_with_guard():
    steps, up = pp.probe_steps(fake_solver(), A, START, 5, pp.GRASP_Z_MM, pp.ABOVE_MM)
    arm = FakeArm()
    arm.joints = [150, 330, 80, 0, 0, 5]
    r = pp.execute(arm, pp.Plan(steps), 10, 5, 40, settle_s=0, guard=_guard())
    assert r.status == "DONE" and len(arm.sent) == 2
    r = pp.execute(arm, pp.Plan([up]), 10, 5, 40, settle_s=0, guard=_guard())
    assert r.status == "DONE"


@pytest.mark.slow
def test_mat_solver_down_bias_switch():
    on = pp.mat_solver("follower_1", down_bias=True)(150, 330, 12.5, 0, None, True)
    off = pp.mat_solver("follower_1", down_bias=False)(150, 330, 12.5, 0, None, True)
    assert on is not None and off is not None
    assert abs((off[2] - on[2]) - 2.3) < 0.2  # 팔꿈치만 2.3° 차이


def test_cli_probe_needs_no_to_but_run_needs_to():
    with pytest.raises(SystemExit):
        pp.main("--from 150 330 0 --open 90 --close 5 --plan-only".split())


def test_grasp_probe_grips_then_holds_lightly_and_releases():
    down, up = pp.grasp_probe_steps(fake_solver(), A, START, 40, 5, pp.GRASP_Z_MM, pp.ABOVE_MM)
    assert [s.kind for s in down] == ["move", "move", "close", "move"]
    assert [s.kind for s in up] == ["open", "move"]
    arm = FakeArm()
    arm.joints = [150, 330, 80, 0, 0, 40]
    r = pp.execute(arm, pp.Plan(down), 10, 5, 40, settle_s=0, guard=_guard())
    assert r.status == "DONE"
    assert [j[pp.GRIPPER] for j in arm.sent] == [40, 40, 5, 10.0]  # 쥔 15 − 5 로 늦춤
    r = pp.execute(arm, pp.Plan(up), 10, 5, 40, settle_s=0, guard=_guard())
    assert r.status == "DONE" and [j[pp.GRIPPER] for j in arm.sent][-2:] == [40, 40]


def test_grasp_probe_missed_without_piece():
    down, _ = pp.grasp_probe_steps(fake_solver(), A, START, 40, 5, pp.GRASP_Z_MM, pp.ABOVE_MM)
    arm = FakeArm(gripper_after_close=5.0)
    arm.joints = [150, 330, 80, 0, 0, 40]
    r = pp.execute(arm, pp.Plan(down), 10, 5, 40, settle_s=0, guard=_guard())
    assert r.status == "MISSED"


def _axes(flip=False):
    """IK 방향(관절값 4번 자리에 넣은 yaw) 그대로 집게 x 축, 그 왼쪽 90° 가 y 축인 가짜."""

    def axes(q):
        r = math.radians(q[3])
        gx = np.array([math.cos(r), math.sin(r)])
        gy = np.array([-math.sin(r), math.cos(r)])
        return (-gx, -gy) if flip else (gx, gy)

    return axes


def test_aim_grasp_turns_yaw_and_shifts_toward_fixed_jaw():
    # 앞뒤로 닫힘(90°) → IK 방향 0°, 집게 y = 매트 +y (고정 손가락 쪽) → 손끝 목표는 +y 로 8.75
    g = pp.aim_grasp(fake_solver(), _axes(), pp.Spot(150, 330, 90), 50, None, (0.0, -8.75))
    assert g.tip == pp.Spot(150, 338.75, 0)
    assert g.fixed_side == (0.0, 1.0)
    # 손목이 반대 해면 고정 손가락도 반대 → 목표도 반대쪽
    g = pp.aim_grasp(fake_solver(), _axes(True), pp.Spot(150, 330, 90), 50, None, (0.0, -8.75))
    assert g.tip == pp.Spot(150, 321.25, 0) and g.fixed_side == (-0.0, -1.0)


def test_plan_uses_given_seeds_for_above_poses():
    seen = []

    def solve(x, y, z, yaw, seed, down):
        seen.append((round(z), None if seed is None else tuple(seed)))
        return (x, y, z, yaw, 0.0)

    start = [150, 330, 80, 1, 1, 40]  # fake_tip 높이 80mm
    sa, sb = (7, 7, 7, 7, 7), (9, 9, 9, 9, 9)
    pp.plan_pick_place(solve, fake_tip, start, A, B, 40, 5, seeds=(sa, sb))
    above = [s for z, s in seen if z == round(pp.ABOVE_MM)]
    assert above == [sa, sb]  # 지금 자세(start)가 아니라 주어진 시작값으로
    seen.clear()
    pp.plan_pick_place(solve, fake_tip, start, A, B, 40, 5)
    assert seen[0][1] == tuple(start[:5])  # 주지 않으면 전처럼 지금 자세에서


@pytest.mark.slow
def test_arm2_grasp_keeps_jaw_side_from_any_start():
    # 12/04: 0° 자세(㉑ 끝)에서 출발하니 칸 6 90° 집기가 손목 180° 뒤집힌 해 → 고정 손가락 로봇 쪽
    solve = pp.mat_solver("follower_2", down_bias=False)
    axes = lambda q: pp.grip_axes("follower_2", q)  # noqa: E731
    spot = pp.Spot(470, 370, 90)
    g = pp.aim_grasp(solve, axes, spot, 50, None, (0.0, -8.0))
    assert g.fixed_side[1] < -0.9 and abs(g.tip.y - 362.0) < 0.5  # 고정 손가락 사용자 쪽
    # ㉑ 은 칸 7 0° (손목 돌리기 34°) 위 높이에서 끝남
    up7 = solve(390, 290, 50, -90, [34.5, 25.9, -2.6, 76.9, 34.2], False)
    assert up7 is not None and up7[4] > 0
    start = [*up7, 90.0]
    flipped = pp.aim_grasp(solve, axes, spot, 50, start, (0.0, -8.0))
    assert flipped.fixed_side[1] > 0.9  # 고치기 전처럼 지금 자세를 시작값으로 쓰면 뒤집힘
    gb = pp.aim_grasp(solve, axes, pp.Spot(390, 370, 90), 50, None, (0.0, -8.0))
    tip = lambda q: pp.tip_mat("follower_2", q)  # noqa: E731
    plan = pp.plan_pick_place(
        solve, tip, start, g.tip, gb.tip, 90, 5, 9.0, 50.0, place_z=14.0, seeds=(g.seed, gb.seed)
    )
    assert pp.jaw_problem(axes, plan.steps[1].joints, g) == ""
    assert pp.jaw_problem(axes, plan.steps[5].joints, gb) == ""


def test_arm2_place_keeps_jaw_side_of_pick(monkeypatch):
    # B 를 A 와 따로 풀면 같은 닫힘 각도라도 손목 180° 반대 해 → 옮기는 동안 조각이 뒤집힘.
    # 이 경우 같은 쪽 해는 손목 -98° 라 12/16 팔 2 손목 한계 (-80°) 밖 — 한계를 풀고 계산만 본다
    from app.skills import ik

    full = (float(ik.QMIN[4]), float(ik.QMAX[4]))
    monkeypatch.setitem(
        ik.CALIB_MAT, "follower_2", replace(ik.CALIB_MAT["follower_2"], roll_range_deg=full)
    )
    solve = pp.mat_solver("follower_2", down_bias=False)
    axes = lambda q: pp.grip_axes("follower_2", q)  # noqa: E731
    ga = pp.aim_grasp(solve, axes, pp.Spot(390, 370, 55), 50, None, (0.0, -8.0))
    alone = pp.aim_grasp(solve, axes, pp.Spot(470, 370, 55), 50, None, (0.0, -8.0))
    assert alone.fixed_side[1] * ga.fixed_side[1] < 0  # 따로 풀면 반대쪽
    gb = pp.aim_grasp(solve, axes, pp.Spot(470, 370, 55), 50, ga.seed, (0.0, -8.0))
    assert gb.fixed_side[0] * ga.fixed_side[0] > 0 and gb.fixed_side[1] * ga.fixed_side[1] > 0


def test_arm2_jaw_side_needing_a_blocked_wrist_is_refused():
    """12/16 손목 한계: 같은 쪽 해가 -80° 밖이면 반대쪽 해만 나온다 → jaw_problem 이 거절."""
    solve = pp.mat_solver("follower_2", down_bias=False)
    axes = lambda q: pp.grip_axes("follower_2", q)  # noqa: E731
    ga = pp.aim_grasp(solve, axes, pp.Spot(390, 370, 55), 50, None, (0.0, -8.0))
    gb = pp.aim_grasp(solve, axes, pp.Spot(470, 370, 55), 50, ga.seed, (0.0, -8.0))
    assert min(ga.seed[4], gb.seed[4]) >= -80.0
    assert pp.jaw_problem(axes, gb.seed, ga)


def test_probe_roll_check():
    assert pp.roll_problem(45.0, [[0, 0, 0, 0, 50.0], [0, 0, 0, 0, 44.0]]) == ""
    assert "손목이 -135°" in pp.roll_problem(45.0, [[0, 0, 0, 0, -135.0]])
    assert pp.roll_problem(45.0, [[0, 0, 0, 0, float("nan")]])  # 모르는 값은 거절


def test_arm2_move_that_would_flip_the_piece_is_refused():
    """Codex F1: 손목 한계로 B 가 반대쪽 해만 되면 옮기기 계산에서 거절한다 (조각 180° 돎)."""
    with pytest.raises(SystemExit, match="돕니다|고정 손가락"):
        pp.main(
            "--arm follower_2 --from 390 370 55 --to 470 370 55 --open 90 --close 5"
            " --grasp-z 30 --place-z 30 --plan-only".split()
        )


def test_aim_grasp_zero_shift_keeps_point():
    g = pp.aim_grasp(fake_solver(), _axes(), pp.Spot(220, 360, 0), 50, None, (0.0, 0.0))
    assert (g.tip.x, g.tip.y, g.tip.yaw) == (220, 360, -90)


def test_side_word():
    assert pp.side_word((0, -1)) == "사용자 쪽(-y)"
    assert pp.side_word((0.2, 0.9)) == "로봇 쪽(+y)"
    assert pp.side_word((-1, 0.1)) == "왼쪽(-x)"
    assert "고정 손가락 로봇 쪽(+y) · 움직이는 손가락 사용자 쪽(-y)" in pp.describe_aim(
        "A",
        pp.Spot(150, 330, 90),
        pp.aim_grasp(fake_solver(), _axes(), pp.Spot(150, 330, 90), 50, None),
    )


def test_jaw_problem_when_wrist_flips():
    g = pp.aim_grasp(fake_solver(), _axes(), pp.Spot(150, 330, 90), 50, None)
    q_same = (150, 338.75, 12.5, 0.0, 0.0)
    q_flip = (150, 338.75, 12.5, 180.0, 0.0)
    assert pp.jaw_problem(_axes(), q_same, g) == ""
    assert "반대쪽" in pp.jaw_problem(_axes(), q_flip, g)


def test_grip_axes_real_arm_matches_12_03_finding():
    # 12/03 A 에서 쥔 자세: 집게 x 축 ≈ 매트 +x, y 축 ≈ 매트 +y (실제로는 y 로 닫힘)
    gx, gy = pp.grip_axes("follower_1", [-39.3, 5.7, 24.4, 69.8, 60.2])
    assert gx[0] > 0.99 and gy[1] > 0.99


class _M:
    def __init__(self, temp, load=0.0, name="gripper", mid=6):
        self.id, self.name, self.temp_c, self.load_pct = mid, name, temp, load


class _MotorArm:
    """read_motors 가 차례로 주어진 집게 온도를 돌려주는 가짜 (None = 읽기 실패)."""

    def __init__(self, temps, load=0.0):
        self.temps, self.load, self.calls = list(temps), load, 0

    def read_motors(self):
        self.calls += 1
        t = self.temps.pop(0) if self.temps else 39.0
        if t is None:
            return None
        return [_M(40.0, self.load, "shoulder_lift", 2), _M(t)]


def test_danger_ignores_single_bogus_temperature():
    ignored = []
    check = pp.danger_check(_MotorArm([150.0, 39.0, 39.0]), on_ignore=ignored.append, gap_s=0)
    assert check() == ""
    assert ignored == ["6 gripper 온도 값 이상 150"]
    check = pp.danger_check(_MotorArm([76.0, 39.0, 40.0]), gap_s=0)
    assert check() == ""


def test_danger_stops_when_hot_twice():
    arm = _MotorArm([70.0, 39.0, 71.0])
    assert pp.danger_check(arm, gap_s=0)() == "6 gripper 온도 71°C (3번 중 2번)"
    assert arm.calls == 3


def test_danger_stops_when_reread_fails_or_load_high():
    assert "다시 읽기 실패" in pp.danger_check(_MotorArm([150.0, None]), gap_s=0)()
    arm = _MotorArm([39.0], load=90.0)
    assert pp.danger_check(arm, gap_s=0)() == "2 shoulder_lift 부하 90%"  # 부하는 바로
    assert arm.calls == 1


class _NoneTempArm:
    """robot.py 가 범위 밖 온도를 None 으로 주는 경우 (#159). temps 의 'x' = 온도 None."""

    def __init__(self, temps):
        self.temps, self.calls = list(temps), 0

    def read_motors(self):
        self.calls += 1
        t = self.temps.pop(0) if self.temps else 39.0
        return [_M(40.0, 0.0, "shoulder_lift", 2), _M(None if t == "x" else t)]


def test_danger_handles_none_temperature():
    # 12/04 팔 2: 온도 None 에서 TypeError → 이동 실패로 멈춤. 한 번이면 무시, 두 번이면 멈춤
    ignored = []
    check = pp.danger_check(_NoneTempArm(["x", 39.0, 39.0]), on_ignore=ignored.append, gap_s=0)
    assert check() == ""
    assert ignored == ["6 gripper 온도 값 이상 (읽기 범위 밖)"]
    arm = _NoneTempArm(["x", "x", 39.0])
    assert pp.danger_check(arm, gap_s=0)() == "6 gripper 온도 값 이상 (읽기 범위 밖) (3번 중 2번)"


def test_danger_normal_reads_once():
    arm = _MotorArm([39.0])
    assert pp.danger_check(arm, gap_s=0)() == "" and arm.calls == 1


def test_aim_grasp_adds_mat_bias():
    g = pp.aim_grasp(
        fake_solver(), _axes(), pp.Spot(150, 330, 90), 50, None, (8.5, -6.0), (4.25, -2.75)
    )
    assert (g.tip.x, g.tip.y) == (137.25, 338.75)  # 12/03 A 에서 잰 (12.75, -8.75) 그대로


def test_default_correction_reproduces_12_03_measurements():
    # 실제 팔 1 자세로: 쥐어 보기 4값 (A 12.75 · -8.75, B 10.25 · 5.75) 에서 닫힘 방향만 7mm
    # 고정 손가락 쪽으로 덜 뺀다 (20회의 틈) → A (12.75, -1.75), B (3.25, 5.75)
    # 그 뒤 4회에서 옆 방향 차이 10mm 를 반씩 → A x 7.75, B y 10.75
    # 12/08 매트 보정 y 를 5mm 옮김 (MAT_BIAS_MM) → A y -6.75, B y 5.75
    solve = pp.mat_solver("follower_1")
    axes = lambda q: pp.grip_axes("follower_1", q)  # noqa: E731
    ga = pp.aim_grasp(solve, axes, pp.Spot(150, 330, 90), 50, None, bias=pp.MAT_BIAS_MM)
    gb = pp.aim_grasp(solve, axes, pp.Spot(220, 360, 0), 50, ga.seed, bias=pp.MAT_BIAS_MM)
    assert abs(150 - ga.tip.x - 7.75) < 0.5 and abs(330 - ga.tip.y + 6.75) < 0.5
    assert abs(220 - gb.tip.x - 3.25) < 0.5 and abs(360 - gb.tip.y - 5.75) < 0.5


def test_place_error():
    assert pp.place_error(3, -4) == 5.0
    assert pp.place_error(None, 7) is None  # 한 축만 알면 거리를 모른다
    assert pp.place_error(7, None) is None
    assert pp.place_error(None, None) is None


def test_place_height_separate_from_grasp():
    plan = pp.plan_pick_place(fake_solver(), fake_tip, None, A, B, 40, 5, 12.5, 50, place_z=17.5)
    assert plan.steps[1].joints[2] == 12.5  # A 로 내려감
    assert plan.steps[5].joints[2] == 17.5  # B 로 내려감 (놓기)
    with pytest.raises(ValueError, match="놓는 높이"):
        pp.plan_pick_place(fake_solver(), fake_tip, None, A, B, 40, 5, 12.5, 50, place_z=10)


def test_height_problem():
    assert pp.height_problem(12.5, 50, 17.5) == ""
    assert pp.height_problem(-10, 50) != ""  # 매트 아래
    assert pp.height_problem(12.5, 20) != ""  # 위 높이가 너무 낮음
    assert pp.height_problem(12.5, 50, 10) != ""  # 놓는 높이 < 잡는 높이
    assert pp.height_problem(float("nan"), 50) != ""


def test_probe_steps_reject_low_height():
    with pytest.raises(ValueError):
        pp.probe_steps(fake_solver(), A, START, 5, -10, pp.ABOVE_MM)
    with pytest.raises(ValueError):
        pp.grasp_probe_steps(fake_solver(), A, START, 40, 5, 2, pp.ABOVE_MM)


def _no_connect(_arm_id):
    raise AssertionError("팔에 연결하면 안 됨")


def test_cli_rejects_probe_with_plan_only(monkeypatch):
    monkeypatch.setattr(pp, "connect", _no_connect)
    for flag in ("--probe", "--probe-grasp"):
        with pytest.raises(SystemExit):
            pp.main(f"--from 150 330 90 --open 90 --close 5 {flag} --plan-only".split())


def test_cli_rejects_bad_squeeze_and_height(monkeypatch):
    monkeypatch.setattr(pp, "connect", _no_connect)
    base = "--from 150 330 90 --to 220 360 0 --open 90 --close 5"
    for extra in ("--squeeze -3", "--squeeze nan", "--squeeze 50", "--grasp-z -10 --probe"):
        with pytest.raises(SystemExit):
            pp.main(f"{base} {extra}".split())


def test_cli_checks_distance_between_piece_centers():
    # 가운데는 20mm 인데 보정한 손끝 목표는 더 멀어서 계획 검사만으로는 통과하던 경우
    with pytest.raises(SystemExit):
        pp.main("--from 150 330 90 --to 170 330 0 --open 90 --close 5 --plan-only".split())


def test_execute_negative_squeeze_never_opens():
    arm = FakeArm()
    r = pp.execute(arm, _plan(), 10, 5, 40, settle_s=0, squeeze_pct=-10)
    assert r.status == "DONE"
    assert [j[pp.GRIPPER] for j in arm.sent][3:6] == [15.0, 15.0, 15.0]


class _StopCounter:
    def __init__(self):
        self.stops = 0

    def stop(self):
        self.stops += 1


def test_hold_watch_stops_on_timeout():
    arm = _StopCounter()
    with pp.HoldWatch(arm, lambda: "", limit_s=0.05, every_s=0.01) as w:
        pp.time.sleep(0.3)
    assert arm.stops == 1 and "지남" in w.reason


def test_hold_watch_stops_on_danger():
    arm = _StopCounter()
    with pp.HoldWatch(arm, lambda: "6 gripper 온도 70°C", limit_s=60, every_s=0.01) as w:
        pp.time.sleep(0.2)
    assert arm.stops == 1 and "70" in w.reason


def test_hold_watch_quiet_when_done_early():
    arm = _StopCounter()
    with pp.HoldWatch(arm, lambda: "", limit_s=60, every_s=0.01) as w:
        pass
    assert arm.stops == 0 and w.reason == ""


def _probe_setup(monkeypatch):
    """run_probe 를 가짜 IK 로 (조각 없이 재기). 진짜 IK 는 느려서 쓰지 않는다."""
    import argparse

    monkeypatch.setattr(pp, "mat_solver", lambda _arm, down_bias=True: fake_solver())
    args = argparse.Namespace(
        arm="follower_1",
        probe_grasp=False,
        no_down_bias=False,
        above=pp.ABOVE_MM,
        grasp_z=pp.GRASP_Z_MM,
        close=5.0,
        open=90.0,
        speed=10.0,
        squeeze=pp.SQUEEZE_PCT,
        grasp_shift=list(pp.GRASP_SHIFT_MM),
        mat_bias=list(pp.MAT_BIAS_MM),
    )
    arm = FakeArm()
    arm.joints = [150.0, 330.0, pp.ABOVE_MM, 0.0, 0.0, 5.0]  # A 위, 집게 닫음
    return args, arm


def test_probe_retreat_needs_blank_enter(monkeypatch, tmp_path):
    args, arm = _probe_setup(monkeypatch)
    answers = iter(["", "150", "330", "40", "q"])  # 출발 → 눈금 x · y · 높이 → 올라가기에서 q
    monkeypatch.setattr("builtins.input", lambda _t="": next(answers))
    pp.run_probe(arm, args, pp.Spot(150, 330, 90), None, None, fake_tip, tmp_path / "log.jsonl")
    assert len(arm.sent) == 2  # 내려가는 두 걸음만, 올라가지 않음
    assert arm.stops >= 1


def test_gripper_problem_and_probe_rejects_swapped_values(monkeypatch):
    assert pp.gripper_problem(90, 5) == ""
    assert pp.gripper_problem(5, 90) != ""  # 뒤집힘 → 닫은 채 내려감
    assert pp.gripper_problem(float("nan"), 5) != ""
    with pytest.raises(ValueError):
        pp.grasp_probe_steps(fake_solver(), A, START, 5, 90, pp.GRASP_Z_MM, pp.ABOVE_MM)
    monkeypatch.setattr(pp, "connect", _no_connect)
    with pytest.raises(SystemExit):
        pp.main("--from 150 330 90 --open 5 --close 90 --probe-grasp".split())


def test_probe_watch_covers_retreat_prompt(monkeypatch, tmp_path):
    """올라가기 확인을 기다리는 동안 위험이 생겨도 멈춤을 보낸다."""
    args, arm = _probe_setup(monkeypatch)
    state = {"hot": False}
    answers = iter(["", "150", "330", "40"])

    def fake_input(text=""):
        if "올라갑니다" in text:  # 올라가기 확인 중에 뜨거워짐 → 감시가 멈춤을 보낼 때까지 기다림
            state["hot"] = True
            for _ in range(300):
                if arm.stops:
                    break
                pp.time.sleep(0.01)
            return "q"
        return next(answers)

    monkeypatch.setattr("builtins.input", fake_input)

    def danger():
        return "6 gripper 온도 70°C" if state["hot"] else ""

    pp.run_probe(arm, args, pp.Spot(150, 330, 90), None, danger, fake_tip, tmp_path / "log.jsonl")
    rows = (tmp_path / "log.jsonl").read_text(encoding="utf-8")
    assert "70°C" in rows  # 감시가 멈춤을 보낸 이유가 hold_stop 에 남음
    assert len(arm.sent) == 2


def _hot_during_retreat(monkeypatch, arm, retreat_answer):
    """올라가기 확인 중 뜨거워지고, 감시가 멈춘 뒤 retreat_answer 를 입력."""
    state = {"hot": False}
    answers = iter(["", "150", "330", "40"])

    def fake_input(text=""):
        if "올라갑니다" in text:
            state["hot"] = True
            for _ in range(300):
                if arm.stops:
                    break
                pp.time.sleep(0.01)
            state["hot"] = False  # 다시 읽으면 정상 — 그래도 올라가면 안 됨
            return retreat_answer
        return next(answers)

    monkeypatch.setattr("builtins.input", fake_input)
    return lambda: "4 wrist_flex 부하 90%" if state["hot"] else ""


def test_probe_danger_stop_is_not_released_by_enter(monkeypatch, tmp_path):
    args, arm = _probe_setup(monkeypatch)
    danger = _hot_during_retreat(monkeypatch, arm, "")
    pp.run_probe(arm, args, pp.Spot(150, 330, 90), None, danger, fake_tip, tmp_path / "log.jsonl")
    assert len(arm.sent) == 2  # Enter 를 눌렀어도 올라가지 않음
    assert arm.stops >= 1


def test_probe_cancel_stops_even_if_log_fails(monkeypatch, tmp_path):
    args, arm = _probe_setup(monkeypatch)
    answers = iter(["", "150", "330", "40", "q"])
    monkeypatch.setattr("builtins.input", lambda _t="": next(answers))

    def broken_log(_path, _row):
        raise OSError("디스크 가득")

    monkeypatch.setattr(pp, "log_row", broken_log)
    with pytest.raises(OSError):
        pp.run_probe(arm, args, pp.Spot(150, 330, 90), None, None, fake_tip, tmp_path / "x.jsonl")
    assert arm.stops >= 1  # 기록 전에 멈춤을 보냄


def test_probe_logs_height_reading(monkeypatch, tmp_path):
    args, arm = _probe_setup(monkeypatch)
    answers = iter(["", "150", "330", "38.5", "q"])
    monkeypatch.setattr("builtins.input", lambda _t="": next(answers))
    log = tmp_path / "log.jsonl"
    pp.run_probe(arm, args, pp.Spot(150, 330, 90), None, None, fake_tip, log)
    import json

    row = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
    assert row["mat_read"] == [150.0, 330.0] and row["z_read"] == 38.5


def test_arm2_tool_keeps_low_height_opt_in(monkeypatch):
    # 팔 2 재기 범위는 집어 옮기기 확인 범위보다 넓다. 확인 범위 안이라도 이 도구에서 매트 가까이
    # (30mm 아래) 는 --allow-outside 가 있어야 한다 (확인한 칸 · 방향 제한이 도구에는 없음)
    assert pp.in_area("follower_2", pp.Spot(360, 250, 0), pp.PROBE_AREA)
    assert not pp.in_area("follower_2", pp.Spot(150, 330, 0), pp.PROBE_AREA)
    assert pp.in_area("follower_2", pp.Spot(430, 300, 0))
    assert not pp.in_area("follower_2", pp.Spot(360, 250, 0))
    with pytest.raises(SystemExit, match="--grasp-z 30"):
        pp.main(
            "--arm follower_2 --from 430 300 90 --to 480 340 0 --open 90 --close 5 "
            "--plan-only".split()
        )


def test_arm2_probe_needs_height(monkeypatch):
    # 팔 2 는 매트 가까이 확인 전 → 30mm 아래로 재려면 --allow-outside
    def reached(_arm_id):
        raise AssertionError("높이 검사에서 멈춰야 함")

    monkeypatch.setattr(pp, "connect", reached)
    for extra in ("--probe", "--probe --grasp-z 25 --above 50"):
        with pytest.raises(SystemExit, match="--grasp-z 30"):
            pp.main(f"--arm follower_2 --from 450 310 90 --open 90 --close 5 {extra}".split())
    # 쥐어 보기는 조각 한 칸 가운데 (12.5mm) 까지만 (12/16) — 그 아래는 그대로 막는다
    with pytest.raises(SystemExit, match=r"--grasp-z 12\.5 이상"):
        pp.main(
            "--arm follower_2 --from 450 310 90 --open 90 --close 5 --probe-grasp"
            " --grasp-z 12.4".split()
        )
    # 확인 범위 밖 (재기 범위 안) 에서는 낮게 쥐어 보지 않는다 (Codex F2)
    with pytest.raises(SystemExit, match="확인한 범위 안에서만"):
        pp.main(
            "--arm follower_2 --from 450 250 90 --open 90 --close 5 --probe-grasp"
            " --grasp-z 12.5".split()
        )
    # 처짐 보정은 명령을 더 낮출 수 있다 (Codex F3)
    with pytest.raises(SystemExit, match="--sag-comp"):
        pp.main(
            "--arm follower_2 --from 450 310 90 --open 90 --close 5 --probe-grasp"
            " --grasp-z 12.5 --sag-comp".split()
        )
    for bad in ("nan", "200"):  # 손목 각도는 유한한 관절 범위 안 (Codex F4)
        with pytest.raises(SystemExit, match="--roll"):
            pp.main(
                "--arm follower_2 --from 450 310 90 --open 90 --close 5 --probe"
                f" --grasp-z 30 --roll {bad}".split()
            )


def test_arm2_grasp_probe_may_go_to_one_cube_height(monkeypatch):
    class _Reached(Exception):
        pass

    def reached(_arm_id):
        raise _Reached

    monkeypatch.setattr(pp, "connect", reached)
    with pytest.raises(_Reached):  # 높이 검사를 지나 연결까지 감
        pp.main(
            "--arm follower_2 --from 450 310 90 --open 22.7 --close 5 --probe-grasp"
            " --grasp-z 12.5 --roll 45".split()
        )
    with pytest.raises(SystemExit, match="--roll"):  # 옮기기에는 손목 각도를 정하지 않는다
        pp.main(
            "--arm follower_2 --from 450 310 90 --to 480 340 0 --open 22.7 --close 5"
            " --grasp-z 30 --roll 45 --plan-only".split()
        )


def test_sweep_plan_and_v_cells():
    """--sweep: 한 자리에서 손목 각도 여러 개 (서로 15° 넘게 다름), V 조각은 닫는 방향을 비운다."""
    from types import SimpleNamespace

    args = SimpleNamespace(
        arm="follower_2", no_down_bias=True, above=50.0, grasp_shift=[0.0, -13.0],
        mat_bias=[-9.0, 3.0], fix=pp.TIP_FIX["follower_2"], open=22.7, close=5.0, grasp_z=12.5,
    )  # fmt: skip
    todo = pp.sweep_plan(args, pp.Spot(367, 370, 0))
    rolls = [r for _, r in todo]
    assert len(todo) >= 4
    assert all(abs(a - b) > pp.ROLL_TOL_DEG for i, a in enumerate(rolls) for b in rolls[i + 1 :])
    assert all(pp.QMIN[4] <= r <= pp.QMAX[4] for r in rolls)
    for yaw in pp.SWEEP_YAWS:
        g, nb, third = pp.v_cells(pp.Spot(367, 370, yaw))
        c = (math.cos(math.radians(yaw)), math.sin(math.radians(yaw)))
        d = (nb[0] - g[0], nb[1] - g[1])
        assert g == (367, 370)
        assert math.hypot(*d) == pytest.approx(25.0)
        assert d[0] * c[0] + d[1] * c[1] == pytest.approx(0.0, abs=1e-9)  # 닫는 방향엔 칸 없음
        assert math.hypot(third[0] - nb[0], third[1] - nb[1]) == pytest.approx(25.0)


def test_sweep_needs_grasp_probe_without_roll(monkeypatch):
    def reached(_arm_id):
        raise AssertionError("인자 검사에서 멈춰야 함")

    monkeypatch.setattr(pp, "connect", reached)
    base = "--arm follower_2 --from 367 370 0 --open 22.7 --close 5"
    for extra in ("--probe --grasp-z 30 --sweep", "--probe-grasp --grasp-z 12.5 --sweep --roll 45"):
        with pytest.raises(SystemExit, match="--sweep"):
            pp.main(f"{base} {extra}".split())


def test_cli_probe_ignores_place_height(monkeypatch):
    """재기는 놓지 않으니 위 높이 = 잡는 높이 + 20 이면 된다 (놓는 높이 + 20 을 요구하지 않음)."""

    class _Reached(Exception):
        pass

    def reached(_arm_id):
        raise _Reached

    monkeypatch.setattr(pp, "connect", reached)
    with pytest.raises(_Reached):  # 높이 검사를 지나 연결까지 감
        pp.main(
            "--arm follower_2 --from 500 360 90 --open 90 --close 5 --probe --no-down-bias "
            "--grasp-z 40 --above 60".split()
        )


def test_corner_display_and_error(monkeypatch):
    """--corner: 모서리로 보이고, 사람이 넣은 차이를 그대로 오차로 쓴다 (팔 동작과 무관)."""
    a = pp.Spot(366.25, 352.5, 90)
    assert pp.corner_of(a, (-12.5, -12.5)) == (353.75, 340.0)
    assert pp.fmt_mm(353.75) == "353.75" and pp.fmt_mm(340.0) == "340"
    answers = iter(["+6.3", "0"])
    monkeypatch.setattr("builtins.input", lambda _t: next(answers))
    assert pp.ask_corner_error((433.75, 340.0)) == (6.3, 0.0)
    answers = iter(["", "-2"])  # 모르는 축은 None
    assert pp.ask_corner_error((433.75, 340.0)) == (None, -2.0)


def test_leave_fold_moves_only_from_fold(monkeypatch):
    """12/09: 접힌 자세면 확인을 받고 앱 대기 자세로 옮긴다. 아니면 움직이지 않고 계속."""
    from app.core.types import SkillResult
    from app.skills import standby as sb

    class Arm:
        error = ""

        def __init__(self):
            self.released = 0

        def read_joints(self):
            return [0.0] * 6

        def release_stop(self):
            self.released += 1

    went = []
    monkeypatch.setattr(pp, "app_standby", lambda _a: ((107.2, 313.8, 83.8), None))
    monkeypatch.setattr(sb, "dry_run", lambda *a, **k: None)
    monkeypatch.setattr(
        sb,
        "go_standby",
        lambda arm, a, goal, **k: went.append(goal) or SkillResult("SUCCESS", None, {}, 0, 0),
    )
    answers = iter([""])
    monkeypatch.setattr("builtins.input", lambda _t: next(answers))

    monkeypatch.setattr(sb, "folded", lambda *a, **k: False)
    assert pp.leave_fold(Arm(), "follower_1") and went == []  # 접히지 않음 → 그대로

    monkeypatch.setattr(sb, "folded", lambda *a, **k: True)
    arm = Arm()
    assert pp.leave_fold(arm, "follower_1") and went == [(107.2, 313.8, 83.8)]
    assert arm.released == 1

    monkeypatch.setattr(sb, "dry_run", lambda *a, **k: "길이 낮음")  # 못 가면 묻지도 않고 멈춤
    assert not pp.leave_fold(Arm(), "follower_1") and len(went) == 1

    monkeypatch.setattr(sb, "dry_run", lambda *a, **k: None)
    answers = iter(["q"])  # 사람이 q → 움직이지 않음
    assert not pp.leave_fold(Arm(), "follower_1") and len(went) == 1


def test_standby_start_is_app_standby():
    """--plan-only 출발 = 접힌 자세에서 옮긴 앱 대기 자세 (설정 값 · 실제 기구학)."""
    q = pp.standby_start("follower_1")
    assert q is not None
    goal, _ = pp.app_standby("follower_1")
    got = pp.tip_mat("follower_1", q)[:3]
    assert np.linalg.norm(np.asarray(got) - np.asarray(goal)) < 15.0


def test_probe_with_tip_fix_sends_the_corrected_tip_and_logs_it(monkeypatch, tmp_path):
    """--tip-fix 재기: 손끝이 목표에 실제로 닿도록 fix.command 자리로 보내고, 보낸 자리를 남긴다."""
    import json

    args, arm = _probe_setup(monkeypatch)
    args.no_down_bias = True  # 한 번만
    args.fix = pp.TipFix(m=((0.05, 0.0), (0.0, -0.03)), c=(-4.0, 2.0), ref=(175.0, 317.5))
    answers = iter(["", "150", "330", "30", "q"])
    monkeypatch.setattr("builtins.input", lambda _t="": next(answers))
    log = tmp_path / "log.jsonl"
    pp.run_probe(arm, args, pp.Spot(150, 330, 90), None, None, fake_tip, log)
    want = args.fix.command(150.0, 330.0)
    assert arm.sent[1][:2] == pytest.approx(want)  # 내려간 자세 (가짜 IK: 관절 = 매트 손끝)
    row = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
    assert row["tip_fix"] is True and row["sent_xy"] == pytest.approx(want, abs=0.01)
    assert row["target"]["x"] == 150 and row["target"]["y"] == 330


def test_probe_without_tip_fix_logs_the_target_as_sent(monkeypatch, tmp_path):
    import json

    args, arm = _probe_setup(monkeypatch)
    args.no_down_bias = True
    answers = iter(["", "150", "330", "30", "q"])
    monkeypatch.setattr("builtins.input", lambda _t="": next(answers))
    log = tmp_path / "log.jsonl"
    pp.run_probe(arm, args, pp.Spot(150, 330, 90), None, None, fake_tip, log)
    row = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
    assert row["tip_fix"] is False and row["sent_xy"] == [150.0, 330.0]


def test_cli_tip_fix_moves_the_planned_tips(capsys):
    pp.main("--from 150 330 0 --to 220 360 0 --open 40 --close 5 --plan-only".split())
    plain = capsys.readouterr().out
    pp.main("--from 150 330 0 --to 220 360 0 --open 40 --close 5 --plan-only --tip-fix".split())
    fixed = capsys.readouterr().out
    assert "손끝 목표" in plain and plain != fixed


def test_cli_tip_fix_refuses_sag_comp(monkeypatch):
    monkeypatch.setattr(pp, "connect", _no_connect)
    with pytest.raises(SystemExit, match="sag-comp"):
        pp.main(
            "--arm follower_2 --from 430 330 0 --open 90 --close 5 --probe --sag-comp"
            " --grasp-z 30 --tip-fix".split()
        )
