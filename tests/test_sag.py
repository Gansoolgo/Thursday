"""처짐 보정 (app/skills/sag.py · motion.execute(sag=...)). 가짜 팔만 쓴다."""

import argparse
import json
from dataclasses import replace

import numpy as np
import pytest

from app.hw.mock_robot import MockJointArm
from app.skills import ik, motion
from app.skills.sag import SagComp, SagConfig
from spikes import ik_pick_place as pp

LIFT = 1
HOLD = ik.CALIB_MAT["follower_2"].hold_bias_deg[LIFT]  # 명령에 이미 들어 있는 상쇄값
ABOVE = (10.0, -20.0, 30.0, 70.0, 0.0, 40.0)
DOWN = (10.0, -5.0, 30.0, 70.0, 0.0, 40.0)
GOAL_ABOVE = ABOVE[LIFT] - HOLD  # 가려던 어깨 값


def comp(**kw):
    return SagComp("follower_2", SagConfig(settle_s=0.0, **kw))


def plan():
    return motion.Plan(
        [
            motion.Step("옮기기", (0.0, 0.0, 0.0, 70.0, 0.0, 40.0)),
            motion.Step("A 위", ABOVE, sag="measure"),
            motion.Step("A 로 내려감", DOWN, sag="apply"),
        ]
    )


def arm_with(extra_deg, **kw):
    """명령대로면 가려던 곳보다 extra_deg 만큼 더 처지는 가짜 팔 (어깨만)."""
    sag = [0.0] * 6
    sag[LIFT] = -HOLD + extra_deg  # -HOLD 만큼은 명령에 넣은 상쇄값이 없앤다
    return MockJointArm(sag=sag, **kw)


def run(arm, sag, **kw):
    return motion.execute(arm, plan(), 10, 5, 40, settle_s=0, sag=sag, **kw)


def lifts(arm):
    return [round(t[LIFT], 2) for t in arm.sent]


def test_off_sends_exactly_the_plan():
    arm = arm_with(2.0)
    r = run(arm, None)
    assert r.status == "DONE" and r.message == ""
    assert arm.sent == [list(s.joints) for s in plan().steps]


def test_expected_droop_is_not_compensated_twice():
    """명령에 든 상쇄값만큼만 처지면 아무것도 더하지 않는다."""
    arm, sag = arm_with(0.0), comp()
    assert run(arm, sag).status == "DONE"
    assert arm.sent == [list(s.joints) for s in plan().steps]
    assert sag.offset_deg == [0.0] * 5


def test_extra_droop_is_corrected_and_kept_for_the_descent():
    arm, sag = arm_with(1.5), comp()
    r = run(arm, sag)
    assert r.status == "DONE"
    assert lifts(arm) == [0.0, ABOVE[LIFT], ABOVE[LIFT] - 1.5, DOWN[LIFT] - 1.5]
    assert sag.log[0]["tries"] == 1 and sag.log[0]["residual_deg"] == {"1": 0.0}
    assert "처짐 보정(A 위)" in r.message
    # 어깨 말고는 계획한 값 그대로
    assert arm.sent[-1][:LIFT] + arm.sent[-1][LIFT + 1 :] == [10.0, 30.0, 70.0, 0.0, 40.0]


def test_one_correction_is_limited():
    arm, sag = arm_with(2.8), comp()
    assert run(arm, sag).status == "DONE"
    assert lifts(arm)[1:4] == [ABOVE[LIFT], ABOVE[LIFT] - 2.0, round(ABOVE[LIFT] - 2.8, 2)]
    assert sag.log[0]["tries"] == 2


def test_total_correction_is_limited():
    arm, sag = arm_with(4.0), comp()
    assert run(arm, sag).status == "DONE"
    assert sag.offset_deg[LIFT] == -3.0
    assert min(lifts(arm)[1:3]) >= ABOVE[LIFT] - 3.0
    assert lifts(arm)[-1] == DOWN[LIFT] - 3.0
    assert sag.log[0]["residual_deg"] == {"1": -1.0}


def test_big_difference_stops_without_pushing():
    arm, sag = arm_with(5.0), comp()
    r = run(arm, sag)
    assert r.status == "FAILED" and r.at == "A 위" and "걸렸을 수" in r.message
    assert len(arm.sent) == 2 and arm.stops == 1  # 다시 명령하지 않고 내려가지 않는다
    assert sag.offset_deg[LIFT] == 0.0


class Jammed(MockJointArm):
    """어깨가 걸려 처음 도착한 값에서 더 안 올라간다."""

    def __init__(self, stuck_at):
        super().__init__()
        self.stuck_at = stuck_at

    def read_joints(self):
        j = super().read_joints()
        j[LIFT] = self.stuck_at
        return j


def test_jammed_joint_stays_within_the_total_limit():
    arm, sag = Jammed(GOAL_ABOVE + 4.0), comp()
    r = run(arm, sag)
    assert r.status == "DONE"  # 4° 는 걸림 기준 아래 → 상한까지만 더하고 남은 차이를 알린다
    assert sag.offset_deg[LIFT] == -3.0
    assert sag.log[0]["residual_deg"] == {"1": -4.0}


class DropsAfterResend(MockJointArm):
    """다시 명령한 뒤에 크게 어긋난다 (마지막으로 읽은 값도 걸림 검사)."""

    def read_joints(self):
        j = super().read_joints()
        if len(self.sent) >= 2:
            j[LIFT] = GOAL_ABOVE + (6.0 if len(self.sent) >= 3 else 2.8)
        return j


def test_last_reading_is_checked_too():
    arm = DropsAfterResend()
    arm.joints = [0.0, 0.0, 0.0, 70.0, 0.0, 40.0]
    r = run(arm, comp(max_tries=1))
    assert r.status == "FAILED" and arm.stops == 1


def test_guard_also_checks_the_resent_command():
    arm = arm_with(1.5)
    seen = []

    def guard(cur, target, spot_xy):
        seen.append(round(target[LIFT], 2))
        return "너무 낮음" if len(seen) == 3 else ""

    r = run(arm, comp(), guard=guard)
    assert r.status == "ESTOP" and r.message == "너무 낮음"
    assert seen == [0.0, ABOVE[LIFT], ABOVE[LIFT] - 1.5]
    assert len(arm.sent) == 2 and arm.stops == 1


def test_motor_danger_during_the_wait_stops():
    arm = arm_with(1.5)

    def danger():
        return "부하 90%" if len(arm.sent) >= 2 else ""

    r = run(arm, comp(), danger=danger)
    assert r.status == "ESTOP" and r.at == "A 위" and len(arm.sent) == 2


def test_estop_during_the_resend_stops():
    arm = arm_with(1.5)
    move = arm.move_joints

    def stop_on_third(target, speed, should_stop=None):
        if len(arm.sent) == 2:
            arm.stop()
        return move(target, speed, should_stop)

    arm.move_joints = stop_on_third
    r = run(arm, comp())
    assert r.status == "ESTOP" and r.at == "A 위" and len(arm.sent) == 2


def test_reading_failure_stops():
    arm = arm_with(1.5)
    read = arm.read_joints
    arm.read_joints = lambda: None if len(arm.sent) >= 2 else read()
    r = run(arm, comp())
    assert r.status == "FAILED" and r.message == "관절 읽기 실패" and len(arm.sent) == 2


def test_only_arm_2():
    with pytest.raises(ValueError, match="follower_2"):
        SagComp("follower_1")


def test_command_bias_on_a_corrected_joint_is_refused(monkeypatch):
    changed = replace(ik.CALIB_MAT["follower_2"], cmd_bias_deg=(0.0, 1.0, 0.0, 0.0, 0.0))
    monkeypatch.setitem(ik.CALIB_MAT, "follower_2", changed)
    with pytest.raises(ValueError, match="cmd_bias_deg"):
        SagComp("follower_2")


def test_reset_clears_offset_and_log():
    arm, sag = arm_with(1.5), comp()
    run(arm, sag)
    sag.reset()
    assert sag.offset_deg == [0.0] * 5 and sag.log == []


# ---------------- 시험 도구 (spikes/ik_pick_place.py --sag-comp) ----------------
def solve_by_height(x, y, z, yaw, seed, down):
    return [0.0, -z / 2, 30.0, 70.0, 0.0]


SPOT = motion.Spot(385.0, 365.0, 0.0)


def marks(grasp_z, above):
    steps, _ = motion.grasp_probe_steps(solve_by_height, SPOT, [0.0] * 5, 90, 5, grasp_z, above)
    return [(s.name, s.sag) for s in pp.sag_steps(solve_by_height, SPOT, steps, grasp_z, above)]


def test_low_grasp_measures_just_above_the_piece():
    assert marks(12, 70) == [
        ("A 위", ""),
        ("A 바로 위", "measure"),
        ("A 로 내려감", "apply"),
        ("집게 닫기", "apply"),
        ("쥔 채 멈춤", "apply"),
    ]


def test_high_target_is_measured_where_it_stops():
    steps, _ = motion.probe_steps(solve_by_height, SPOT, [0.0] * 5, 5, 30, 70)
    out = pp.sag_steps(solve_by_height, SPOT, steps, 30, 70)
    assert [(s.name, s.sag) for s in out] == [("A 위", ""), ("A 로 내려감", "measure")]


def test_low_above_height_is_measured_there():
    assert marks(12, 35)[:2] == [("A 위", "measure"), ("A 로 내려감", "apply")]


@pytest.mark.parametrize(
    "extra, why",
    [
        (["--to", "465", "365", "90"], "--probe"),
        (["--probe", "--arm", "follower_1"], "follower_2"),
        (["--probe-grasp", "--grasp-z", "11", "--allow-outside"], "12 이상"),
        (
            ["--probe", "--grasp-z", "30", "--from", "150", "330", "0", "--allow-outside"],
            "재기 범위",
        ),
    ],
)
def test_tool_refuses_before_connecting(monkeypatch, extra, why):
    def no_arm(*a, **kw):
        raise AssertionError("팔에 연결하면 안 된다")

    monkeypatch.setattr(pp, "connect", no_arm)
    base = ["--arm", "follower_2", "--from", "385", "365", "90", "--open", "90", "--close", "5"]
    with pytest.raises(SystemExit) as e:
        pp.main([*base, "--above", "70", "--sag-comp", *extra])
    assert why in str(e.value)


def test_probe_runs_off_then_on_and_logs_both(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(pp, "mat_solver", lambda arm_id, down_bias=True: solve_by_height)
    monkeypatch.setattr(pp, "confirm", lambda text: True)
    monkeypatch.setattr(pp, "ask_float", lambda text: None)
    monkeypatch.setattr(pp.time, "sleep", lambda s: None)
    arm = arm_with(1.5)
    args = argparse.Namespace(
        arm="follower_2",
        probe_grasp=False,
        sag_comp=True,
        no_down_bias=True,
        above=70.0,
        grasp_z=30.0,
        open=90.0,
        close=5.0,
        speed=10.0,
        squeeze=5.0,
        grasp_shift=[0.0, 0.0],
        mat_bias=[0.0, 0.0],
    )
    log = tmp_path / "probe.jsonl"
    pp.run_probe(arm, args, SPOT, None, None, lambda q: np.array([385.0, 365.0, 100.0]), log)
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert [r["sag_comp"] for r in rows] == [False, True]
    assert [r["lift_left_deg"] for r in rows] == [1.5, 0.0]
    planned = rows[1]["cmd"][LIFT]
    assert rows[1]["sent_cmd"][LIFT] == pytest.approx(planned - 1.5)
    assert rows[0]["sent_cmd"] is None and rows[0]["sag"] is None
    # 끔: 위 · 아래 · 위. 켬: 위 · 아래 · 다시 명령 · 위(더한 값 그대로)
    assert lifts(arm) == [-35.0, -15.0, -35.0, -35.0, -15.0, -16.5, -36.5]
    assert "차이 +1.5°" in capsys.readouterr().out
