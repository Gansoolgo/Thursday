"""위층 칸 잡기 (app/skills/upper_grasp.py · spikes/upper_grasp_try.py, #183).

계산과 가짜 팔만 쓴다. 실제 로봇은 열지 않는다.
"""

import argparse
import json
from dataclasses import replace

import numpy as np
import pytest

from app.core import hand_zone as hz
from app.hw.mock_robot import MockJointArm
from app.skills import band_handover as bh
from app.skills import ik, motion
from app.skills import pick_place as pk
from app.skills import upper_grasp as ug
from spikes import upper_grasp_try as tried

SETUP = pk.DEFAULT_SETUPS["follower_1"]
AT, YAW = (207.8, 367.7), 142.9  # 계산에서 두 방법이 모두 되던 T 자세 2 자리


def real(method, at=AT, yaw=YAW, piece="soma_t", posture=2, setup=SETUP):
    kin = pk.real_kinematics("follower_1")
    settings = bh.load_settings()
    wait = settings.wait_mm["follower_1"]
    start = motion.reach_pose(kin.tip, (0.0, -30.0, 20.0, 80.0, 0.0), wait, kin.limits)
    p = ug.plan(
        kin,
        "follower_1",
        setup,
        tried.posture_cells(piece, posture),
        at,
        yaw,
        start[:5],
        wait,
        settings.side_box("follower_1", hz.load().band_x_mm),
        (method,),
    )
    return kin, p


@pytest.mark.parametrize("method", ug.METHODS)
def test_plan_reaches_the_upper_cell_inside_the_area(method):
    kin, p = real(method)
    assert p.method == method and p.grasp_z == 37.5
    assert motion.inside(SETUP.area, *p.grasp_xy)
    # 명령 관절에는 처짐 보정값이 더해져 있다. 빼고 계산해야 손끝이 가려는 곳이 나온다
    c = ik.CALIB_MAT["follower_1"]
    hold = np.asarray(c.hold_bias_deg)
    down = np.asarray(kin.tip(np.asarray(p.dn) - hold - np.asarray(c.cmd_bias_deg)))
    up = np.asarray(kin.tip(np.asarray(p.up) - hold))
    assert down[2] == pytest.approx(p.grasp_z, abs=2.0)
    assert up[2] - down[2] == pytest.approx(ug.LOW_ABOVE_MM, abs=2.0)
    assert np.hypot(*(down[:2] - p.xy)) < 2.0
    assert p.misalign_deg <= ug.MISALIGN_MAX_DEG


def test_flat_piece_has_nothing_to_grasp_above():
    with pytest.raises(ValueError, match="위층에 잡을 칸"):
        real("low", piece="soma_t", posture=0)


def test_outside_checked_area_is_refused():
    with pytest.raises(ValueError, match="확인한 범위 밖"):
        real("low", at=(40.0, 200.0))


def test_unknown_method_and_stage_are_refused():
    with pytest.raises(ValueError, match="방법"):
        real("side")
    with pytest.raises(ValueError, match="단계"):
        ug.go_steps(fake_plan(), "all", 40, 5)


def fake_plan():
    return ug.UpperPlan(
        "low",
        (150.0, 330.0),
        0.0,
        37.5,
        (150.0, 330.0),
        up=(0.0, 0.0, 57.5, 0.0, 0.0),
        dn=(0.0, 0.0, 37.5, 0.0, 0.0),
        hi=(0.0, 0.0, 80.0, 0.0, 0.0),
    )


def names(steps):
    return [s.name for s in steps]


def test_stages_go_a_little_further_each_time():
    p = fake_plan()
    assert names(ug.go_steps(p, "above", 40, 5)) == ["A 위로"]
    assert names(ug.go_steps(p, "down", 40, 5)) == ["A 위로", "A 로 내려감"]
    full = ug.go_steps(p, "grasp", 40, 5)
    assert names(full) == ["A 위로", "A 로 내려감", "집게 닫기", "A 위로 들기", "더 들기"]
    assert all(s.joints[5] == 40 for s in full[:2]) and full[2].kind == "close"
    assert ug.back_steps(p, "above", 40, 10) == []
    back = ug.back_steps(p, "grasp", 40, 10)
    assert names(back) == ["내리기 전 자리", "내려놓기", "집게 열기", "A 위로 올라감"]
    # 쥔 채 옮기는 걸음은 닫기값(5)이 아니라 쥔 값
    assert [s.joints[5] for s in back] == [10, 10, 40, 40]


# ---------------- 시험 도구 ----------------
def tip(q):
    return np.array([150.0 + q[0], 330.0 + q[1], q[2]], float)


KIN = pk.Kinematics(None, None, tip, None)
AREA_SETUP = argparse.Namespace(
    area=((100.0, 200.0), (280.0, 380.0)), open_pct=40.0, close_pct=5.0, squeeze_pct=3.0
)


def args(stage="grasp"):
    return argparse.Namespace(
        arm="follower_1", piece="soma_t", posture=2, at=[150, 330], yaw=0.0, stage=stage, speed=5.0
    )


def run(arm, monkeypatch, tmp_path, stage="grasp", answers=(True, True)):
    replies = iter(answers)
    monkeypatch.setattr(tried.tool, "confirm", lambda text: next(replies))
    monkeypatch.setattr("builtins.input", lambda text="": "괜찮음")
    monkeypatch.setattr(motion.time, "sleep", lambda s: None)
    log = tmp_path / "try.jsonl"
    status = tried.run(arm, args(stage), fake_plan(), AREA_SETUP, KIN, None, log)
    rows = []
    if log.exists():
        rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    return status, rows


START = [0.0, 0.0, 90.0, 0.0, 0.0, 40.0]


def test_full_run_lifts_puts_back_and_returns(monkeypatch, tmp_path):
    arm = MockJointArm(START)
    status, rows = run(arm, monkeypatch, tmp_path)
    assert status == "DONE"
    assert [r["kind"] for r in rows] == ["go", "note", "back"]
    heights = [t[2] for t in arm.sent]
    assert heights == [57.5, 37.5, 37.5, 57.5, 80.0, 57.5, 37.5, 37.5, 57.5, 90.0]
    # 닫은 뒤 옮기는 걸음은 쥔 값(15) − squeeze(3), 놓은 뒤는 연 값
    assert [t[5] for t in arm.sent[3:7]] == [12.0, 12.0, 12.0, 12.0]
    assert arm.sent[-1] == START


def test_empty_gripper_stops_without_lifting(monkeypatch, tmp_path):
    arm = MockJointArm(START, piece_grip=None)
    status, rows = run(arm, monkeypatch, tmp_path)
    assert status == "MISSED" and len(arm.sent) == 3 and arm.stops == 1


def test_above_stage_never_goes_down(monkeypatch, tmp_path):
    arm = MockJointArm(START)
    status, _ = run(arm, monkeypatch, tmp_path, stage="above")
    assert status == "DONE" and [t[2] for t in arm.sent] == [57.5, 90.0]


def test_no_enter_no_move(monkeypatch, tmp_path):
    arm = MockJointArm(START)
    status, rows = run(arm, monkeypatch, tmp_path, answers=(False,))
    assert status == "그만둠" and arm.sent == [] and rows == []


def test_refusing_to_go_back_stops_in_place(monkeypatch, tmp_path):
    arm = MockJointArm(START)
    status, _ = run(arm, monkeypatch, tmp_path, stage="down", answers=(True, False))
    assert status == "그 자리에 둠" and len(arm.sent) == 2 and arm.stops == 1


def test_start_outside_the_area_does_not_move(monkeypatch, tmp_path):
    arm = MockJointArm([150.0, 0.0, 90.0, 0.0, 0.0, 40.0])
    status, _ = run(arm, monkeypatch, tmp_path)
    assert status.startswith("출발 안 함") and arm.sent == []


@pytest.mark.parametrize(
    "extra, why", [(["--arm", "follower_2"], "--plan-only"), (["--speed", "11"], "속도")]
)
def test_tool_refuses_before_connecting(monkeypatch, extra, why):
    def no_arm(*a, **kw):
        raise AssertionError("팔에 연결하면 안 된다")

    monkeypatch.setattr(tried.tool, "connect", no_arm)
    with pytest.raises(SystemExit) as e:
        tried.main(["--piece", "soma_t", "--posture", "2", "--at", "175", "320", *extra])
    assert why in str(e.value)


def test_plan_only_opens_no_arm(monkeypatch, capsys):
    def no_arm(*a, **kw):
        raise AssertionError("팔에 연결하면 안 된다")

    monkeypatch.setattr(tried.tool, "connect", no_arm)
    code = tried.main(
        ["--piece", "soma_t", "--posture", "2", "--at", "207.8", "367.7", "--yaw", "142.9",
         "--method", "low", "--plan-only"]
    )  # fmt: skip
    out = capsys.readouterr().out
    assert code == 0 and "수직 (낮은 접근)" in out and "위층" in out


@pytest.mark.parametrize("method", ug.METHODS)
def test_tip_fix_moves_the_upper_grasp_target(method):
    """위치별 손끝 보정 (12/14): 위층 잡기도 손끝 목표가 keep_ref 만큼 옮겨진다."""
    _, old = real(method, setup=replace(SETUP, tip_fix=None))  # 앱 기본값은 12/14 부터 보정 켬
    fix = motion.TipFix(m=((0.03, 0.0), (0.0, 0.03)), c=(0.0, 0.0), ref=(150.0, 320.0))
    _, new = real(method, setup=replace(SETUP, tip_fix=fix))
    assert new.xy == pytest.approx(fix.keep_ref(*old.xy), abs=0.5)


def test_tilt_refuses_an_unchecked_tip_spot():
    """Codex 12/14 재검토 F1: 기울여 위층 집기도 확인 안 한 손끝 자리는 거절.

    (60, 265) 를 집는 손끝 (57, 276) 은 손끝으로 찍은 네모 (y 290 부터) 밖이다.
    """
    with pytest.raises(ValueError, match="확인한 손끝 자리 밖"):
        real("tilt", at=(60.0, 265.0), yaw=0.0, posture=1)
