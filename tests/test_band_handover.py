"""건넴 띠 건네기 Skill (app/skills/band_handover.py, D-14 · D-20) — 가짜 팔 · 가짜 계산.

실제 팔 계산(IK)은 닿는지만 본다 (팔은 움직이지 않는다).
"""

import time

import numpy as np
import pytest

from app.core.types import ObjectInfo
from app.hw.mock_robot import MockJointArm
from app.skills import band_handover as bh
from app.skills import motion
from app.skills import pick_place as pk

OPEN, CLOSE = 40.0, 5.0
BAND_X = (0.0, 600.0)
WHOLE = ((0.0, 600.0), (200.0, 450.0))  # 가짜 확인 범위
START = [150.0, 330.0, 80.0, 0.0, 0.0, OPEN]  # 가짜 계산: (x, y, z, yaw, 0, 집게)


def fake_kin(_arm_id):
    """매트 x, y, z 를 관절값처럼 쓰는 가짜 계산 (test_pick_place_skill 과 같음)."""
    return pk.Kinematics(
        lambda x, y, z, yaw, seed, down: (x, y, z, yaw, 0.0),
        lambda q: (np.array([1.0, 0.0]), np.array([0.0, 1.0])),
        lambda q: np.array([q[0], q[1], q[2]], float),
        None,
        lambda q: np.eye(3),
    )


def settings(**kw):
    base = {
        "split_x_mm": 300,
        "arms": {"left": "follower_1", "right": "follower_2"},
        "still": {"window_s": 0.5, "tol_mm": 20},
        "release_frames": 3,
        "hand_z_mm": 130,
        "release_near_mm": 40,
        "wait_mm": {"follower_1": [150, 235, 150], "follower_2": [450, 235, 150]},
        "path_y_mm": [150, 270],
    }
    return bh.settings_from_dict({**base, **kw})


def setup(area=WHOLE):
    return pk.ArmSetup(OPEN, CLOSE, area, grasp_shift=(0.0, 0.0), mat_bias=(0.0, 0.0))


def piece(x=150.0, y=330.0, yaw=0.0, cls="soma_t"):
    return ObjectInfo("T0", cls, 0.9, (x, y, 12.5), yaw, "S1")


def skill(arms=None, setups=None):
    arms = arms or {"follower_1": MockJointArm(START), "follower_2": MockJointArm(START)}
    setups = setups or {"follower_1": setup(), "follower_2": setup(None)}
    return bh.BandHandover(
        arms,
        settings(),
        BAND_X,
        setups=setups,
        kinematics=fake_kin,
        danger=lambda _a: lambda: "",
        posture=pk.canonical_posture,
    )


# ---------------- 설정 ----------------
def test_repo_settings_load():
    s = bh.load_settings()
    assert s.split_x_mm == 300 and s.left_arm == "follower_1" and s.right_arm == "follower_2"
    assert s.still_window_s == 0.5 and s.still_tol_mm == 40 and s.release_frames == 3
    assert all(v[1] > 200 for v in s.wait_mm.values())  # 대기 자리는 로봇 구역 (띠 밖)


@pytest.mark.parametrize(
    "bad",
    [
        {"split_x_mm": "가운데"},
        {"arms": {"left": "follower_1", "right": "follower_1"}},
        {"wait_mm": {"follower_1": [150, 235]}},
        {"path_y_mm": [270, 150]},
        {"release_frames": 0},
        {"still": {"window_s": 0, "tol_mm": 20}},
        {"hand_z_mm": None},
    ],
)
def test_bad_settings_are_refused(bad):
    with pytest.raises(ValueError):
        settings(**bad)


def test_side_box_splits_the_band_at_300():
    s = settings()
    assert s.side_box("follower_1", BAND_X) == ((0.0, 300.0), (150.0, 270.0))
    assert s.side_box("follower_2", BAND_X) == ((300.0, 600.0), (150.0, 270.0))


# ---------------- 집어 들고 기다리기 ----------------
def test_pick_hold_grasps_vertically_and_waits_holding():
    sk = skill()
    r = sk.pick_hold("follower_1", piece())
    assert r.status == "SUCCESS", r.observations
    a = sk.arms["follower_1"]
    assert len(a.sent) >= 5  # A 위 · 내려가기 · 닫기 · 올리기 · 들기 · 대기 자리
    last = a.sent[-1]
    assert last[:3] == pytest.approx([150.0, 235.0, 150.0], abs=1.0)  # 대기 자리 손끝
    assert last[motion.GRIPPER] < OPEN  # 쥔 채
    # 닫은 뒤로는 닫기값 대신 쥔 위치 − squeeze 로 (과열 방지)
    assert last[motion.GRIPPER] > CLOSE
    assert a.stops == 0


def test_pick_hold_refuses_an_arm_without_a_checked_area():
    """팔 2 는 아직 확인 범위가 없다 → 팔을 움직이지 않고 거절."""
    sk = skill()
    r = sk.pick_hold("follower_2", piece(x=450.0))
    assert r.status == "FAILED" and r.failure_code == "OUT_OF_REACH"
    assert "확인한 범위" in r.observations["reason"]
    assert sk.arms["follower_2"].sent == []


def test_pick_hold_refuses_unknown_posture():
    sk = skill()
    r = sk.pick_hold("follower_1", piece(yaw=None))
    assert r.failure_code == "GRASP_FAILED" and sk.arms["follower_1"].sent == []


def test_pick_hold_refuses_a_start_outside_the_area():
    far = MockJointArm([150.0, 100.0, 80.0, 0.0, 0.0, OPEN])  # 사람 구역 위에서 출발
    sk = skill(arms={"follower_1": far, "follower_2": MockJointArm(START)})
    r = sk.pick_hold("follower_1", piece())
    assert r.failure_code == "OUT_OF_REACH" and "start_outside" in r.observations
    assert far.sent == []


def test_pick_hold_reports_a_missed_grasp():
    empty = MockJointArm(START, piece_grip=None)  # 닫으면 끝까지 닫힘 = 못 쥠
    sk = skill(arms={"follower_1": empty, "follower_2": MockJointArm(START)})
    r = sk.pick_hold("follower_1", piece())
    assert r.failure_code == "GRASP_FAILED"
    # 빈 집게로 확인된 놓침: 세우지 않고 올라가 대기 자리로 (12/16)
    assert not empty.stopped and r.observations["back_from_miss"] is True
    assert r.observations["run_status"] == "MISSED" and r.observations["grip_empty"] is True
    assert r.observations["run_at"] == "집게 닫기"
    last = empty.sent[-1]
    assert last[:3] == pytest.approx([150.0, 235.0, 150.0], abs=1.0)  # 대기 자리 손끝
    assert last[motion.GRIPPER] < OPEN  # 올라오는 동안 열지 않음


def test_missed_grasp_goes_straight_up_before_moving_sideways():
    empty = MockJointArm(START, piece_grip=None)
    sk = skill(arms={"follower_1": empty, "follower_2": MockJointArm(START)})
    sk.pick_hold("follower_1", piece())
    closed = next(i for i, q in enumerate(empty.sent) if q[motion.GRIPPER] == CLOSE)
    down, up = empty.sent[closed], empty.sent[closed + 1]
    assert up[:2] == pytest.approx(down[:2], abs=1.0) and up[2] > down[2] + 20.0


def test_a_jammed_close_is_not_moved():
    """덜 닫혔지만 쥐었다고 볼 만큼도 아니면 (걸림) 예전처럼 그 자리에 선다."""
    jam = MockJointArm(START, piece_grip=None)
    close = jam.move_joints

    def stuck(joints, *a, **kw):
        res = close(joints, *a, **kw)
        if joints[motion.GRIPPER] == CLOSE:
            jam.joints[motion.GRIPPER] = OPEN  # 집게가 안 움직였다
        return res

    jam.move_joints = stuck
    sk = skill(arms={"follower_1": jam, "follower_2": MockJointArm(START)})
    r = sk.pick_hold("follower_1", piece())
    assert r.failure_code == "GRASP_FAILED" and jam.stopped
    assert "back_from_miss" not in r.observations
    assert jam.sent[-1][motion.GRIPPER] == CLOSE  # 닫기 뒤로는 아무것도 안 보냄


def test_a_failed_wrist_grasp_lifts_back_to_wait():
    """손목으로 맞춰도 못 집고 끝나면 보는 자리에 남지 않고 빈 집게로 대기 자리에 온다."""

    class Gave:
        status, code, steps, reason = "FAILED", "GRASP_FAILED", [], "3번 시도에 못 잡음"

        def observations(self):
            return {"wrist_aligned": True, "attempts": 3}

    class Aligner:
        def run(self, obj, grasp, approach):
            assert approach() is None  # 조각 위까지 갔다
            return Gave()

    a = MockJointArm(START)
    sk = skill(arms={"follower_1": a, "follower_2": MockJointArm(START)})
    sk.aligner = lambda *args, **kw: Aligner()
    r = sk.pick_hold("follower_1", piece())
    assert r.failure_code == "GRASP_FAILED" and not a.stopped
    assert r.observations["back_from_miss"] is True
    assert a.sent[-1][:3] == pytest.approx([150.0, 235.0, 150.0], abs=1.0)


def test_a_stop_while_coming_back_from_a_miss_is_reported():
    empty = MockJointArm(START, piece_grip=None)
    move = empty.move_joints
    seen = {"closed": False}

    def stop_after_close(joints, *a, **kw):
        if seen["closed"]:
            empty.stop()
        res = move(joints, *a, **kw)
        seen["closed"] = seen["closed"] or joints[motion.GRIPPER] == CLOSE
        return res

    empty.move_joints = stop_after_close
    sk = skill(arms={"follower_1": empty, "follower_2": MockJointArm(START)})
    r = sk.pick_hold("follower_1", piece())
    assert r.failure_code == "ESTOP" and empty.stopped
    assert "back_from_miss" not in r.observations and r.observations["back_failed"]


# ---------------- 놓친 뒤 대기 자리에서 집게 닫아 보기 (12/17 사용자) ----------------
WAIT = [150.0, 235.0, 150.0, 0.0, 0.0, OPEN]  # 대기 자리, 집게 열림


def test_grip_check_closes_an_open_empty_gripper():
    a = MockJointArm(WAIT, piece_grip=None)
    r = skill(arms={"follower_1": a, "follower_2": MockJointArm(START)}).grip_check("follower_1")
    assert r.status == "SUCCESS" and r.observations["grip"] == "empty"
    assert motion.grip_state(a) == motion.GRIP_EMPTY and not a.stopped
    assert a.sent[-1][:3] == WAIT[:3]  # 팔은 그 자리


def test_grip_check_finds_something_stuck_and_does_not_squeeze_it():
    a = MockJointArm(WAIT, piece_grip=15.0)  # 무언가 끼어 15% 에서 멈춤
    r = skill(arms={"follower_1": a, "follower_2": MockJointArm(START)}).grip_check("follower_1")
    assert r.status == "SUCCESS" and r.observations["grip"] == "held"
    assert motion.grip_state(a) == motion.GRIP_HELD and not a.stopped
    assert a.sent[-1][motion.GRIPPER] > CLOSE  # 닫기값으로 계속 밀지 않는다 (과열)


def test_grip_check_does_not_move_an_already_empty_gripper():
    a = MockJointArm(WAIT, piece_grip=None)
    motion.note_grip(a, motion.GRIP_EMPTY)
    r = skill(arms={"follower_1": a, "follower_2": MockJointArm(START)}).grip_check("follower_1")
    assert r.observations["grip"] == "empty" and a.sent == []


def test_grip_check_refuses_a_half_closed_gripper():
    a = MockJointArm([*WAIT[:5], 20.0], piece_grip=None)  # 쥐었는지 모름
    r = skill(arms={"follower_1": a, "follower_2": MockJointArm(START)}).grip_check("follower_1")
    assert r.status == "FAILED" and "열려 있지 않음" in r.observations["reason"] and a.sent == []


def test_a_failed_wrist_grasp_keeps_the_first_plan_shape_for_putting_back():
    """손목으로 못 집으면 처음 위 카메라 값으로 계산한 집기 모양을 남긴다 (칸에 되돌릴 때 씀)."""

    class Gave:
        status, code, steps, reason = "FAILED", "GRASP_FAILED", [], "손목 사진에 조각이 없음"

        def observations(self):
            return {"wrist_aligned": True, "attempts": 2}

    class Aligner:
        def run(self, obj, grasp, approach):
            assert approach() is None
            return Gave()

    plain = skill().pick_hold("follower_1", piece()).observations["held"]
    sk = skill()
    sk.aligner = lambda *args, **kw: Aligner()
    obs = sk.pick_hold("follower_1", piece()).observations
    held = obs["held_guess"]
    assert "held" not in obs  # 쥔 것으로 보지 않는다
    assert held == plain and {"q_grasp", "q_above", "q_lift", "corners"} <= set(held)


# ---------------- 손 위에 놓기 ----------------
def holding(x=150.0, y=235.0, z=150.0, grip=15.0, release=True):
    """조각을 쥔 팔. release: 집게를 열면 조각이 손으로 빠진다 (False = 끼어 남음)."""
    return MockJointArm([x, y, z, 0.0, 0.0, grip], release_on_open=release)


def test_hand_over_goes_above_the_hand_opens_and_backs_off():
    a = holding()
    sk = skill(arms={"follower_1": a, "follower_2": MockJointArm(START)})
    releases = []
    r = sk.hand_over(
        "follower_1", (120.0, 187.0), on_release=lambda ts: releases.append(len(a.sent))
    )
    assert r.status == "SUCCESS", r.observations
    assert a.sent[0][:3] == pytest.approx([120.0, 187.0, 130.0], abs=1.0)  # 손 위 정한 높이
    assert a.sent[0][motion.GRIPPER] == 15.0  # 쥔 집게 그대로 (닫기값까지 밀지 않음)
    assert a.sent[1][motion.GRIPPER] == OPEN  # 도착하면 바로 열기
    assert a.sent[2][:3] == pytest.approx([150.0, 235.0, 150.0], abs=1.0)  # 대기 자리로
    assert a.sent[2][motion.GRIPPER] == OPEN  # 물러나는 동안은 연 채 (받는 손가락)
    # 대기 자리에 온 뒤 그 자리에서 빈 집게를 닫는다 (12/09)
    assert a.sent[3][:5] == a.sent[2][:5] and a.sent[3][motion.GRIPPER] == CLOSE
    assert releases == [2]  # 열기·복귀·닫기 중 열기 직후 한 번만 알린다.
    assert a.stops == 0


def test_hand_over_stops_when_the_gripper_does_not_close_after_backing_off():
    """물러난 뒤 닫을 때 무언가 끼어 다 안 닫히면 그 자리에 세우고 HOLD (더 조이지 않음)."""
    a = holding(release=False)
    sk = skill(arms={"follower_1": a, "follower_2": MockJointArm(START)})
    r = sk.hand_over("follower_1", (120.0, 187.0))
    assert (r.status, r.failure_code) == ("HOLD", "STATE_INVALID"), r.observations
    assert r.observations["run_status"] == "GRIP_BLOCKED" and a.stopped


def test_hand_over_does_not_close_before_the_arm_really_backed_off(monkeypatch):
    """move_joints 는 보내기만 하고 끝난다 — 대기 자리에 실제로 안 왔으면 (손 곁) 닫지 않음."""
    monkeypatch.setattr(motion, "SHUT_ARRIVE_S", 0.0)

    class Slow(MockJointArm):
        def move_joints(self, target, speed_pct=20, should_stop=None):
            st = super().move_joints(target, speed_pct, should_stop)
            if target[motion.GRIPPER] == OPEN and target[2] > 140.0:
                self.joints = [120.0, 187.0, 130.0, *self.joints[3:]]  # 손 위에 남음
            return st

    a = Slow([150.0, 235.0, 150.0, 0.0, 0.0, 15.0], release_on_open=True)
    sk = skill(arms={"follower_1": a, "follower_2": MockJointArm(START)})
    r = sk.hand_over("follower_1", (120.0, 187.0))
    assert r.status == "HOLD" and r.observations["run_status"] == "FAILED", r.observations
    assert "집게 안 닫음" in r.observations["run_message"] and a.stopped
    assert all(q[motion.GRIPPER] != CLOSE for q in a.sent)  # 닫기 명령은 안 나감


def test_hand_over_reports_a_failed_stop_as_estop():
    """세우며 보낸 정지가 실패하면 ESTOP 으로 올리고 stop_failed 를 남긴다 (Codex 재검토)."""

    class NoStop(MockJointArm):
        def stop(self):
            super().stop()
            return False

    a = NoStop([150.0, 235.0, 150.0, 0.0, 0.0, 15.0])  # 놓아도 조각이 끼어 남음
    sk = skill(arms={"follower_1": a, "follower_2": MockJointArm(START)})
    r = sk.hand_over("follower_1", (120.0, 187.0))
    assert (r.status, r.failure_code) == ("HOLD", "ESTOP"), r.observations
    assert r.observations["stop_failed"] == "정지 명령 실패"


def test_hand_over_refuses_a_closed_empty_gripper():
    """대기 자리의 빈 집게는 닫혀 있다 — 다 닫힌 집게로는 손에 가지 않는다 (Codex F6)."""
    a = MockJointArm([150.0, 235.0, 150.0, 0.0, 0.0, CLOSE + 1.0], piece_grip=None)
    sk = skill(arms={"follower_1": a, "follower_2": MockJointArm(START)})
    r = sk.hand_over("follower_1", (120.0, 187.0))
    assert r.failure_code == "OUT_OF_REACH" and "쥔 조각 없음" in r.observations["reason"]
    assert a.sent == []


@pytest.mark.parametrize("hand", [(350.0, 187.0), (120.0, 100.0)])
def test_hand_over_refuses_a_hand_outside_its_side(hand):
    """x 300 너머(다른 팔 쪽) · 띠에서 먼 손으로는 가지 않는다."""
    a = holding()
    sk = skill(arms={"follower_1": a, "follower_2": MockJointArm(START)})
    r = sk.hand_over("follower_1", hand)
    assert r.failure_code == "OUT_OF_REACH" and a.sent == []


def test_hand_over_refuses_an_empty_gripper():
    a = holding(grip=OPEN)
    sk = skill(arms={"follower_1": a, "follower_2": MockJointArm(START)})
    r = sk.hand_over("follower_1", (120.0, 187.0))
    assert r.failure_code == "OUT_OF_REACH" and "쥔 조각 없음" in r.observations["reason"]
    assert a.sent == []


def test_hand_over_stops_when_the_arm_is_stopped():
    a = holding()
    a.stop()
    sk = skill(arms={"follower_1": a, "follower_2": MockJointArm(START)})
    r = sk.hand_over("follower_1", (120.0, 187.0))
    assert r.failure_code == "ESTOP" and r.status == "HOLD"


# ---------------- 실제 팔 계산 (닿는지만) ----------------
@pytest.mark.parametrize(
    ("arm", "x"),
    [("follower_1", 30.0), ("follower_1", 280.0), ("follower_2", 320.0), ("follower_2", 570.0)],
)
def test_real_arms_reach_above_the_band_when_tilted(arm, x):
    """수직 IK 로는 띠 위에 안 닿는다 (12/07 계산). 손끝만 맞추면 띠 양 끝까지 닿는다."""
    s = bh.load_settings()
    kin = pk.real_kinematics(arm)
    seed = {
        "follower_1": [-4.56, 23.61, -30.82, 51.6, 4.9],
        "follower_2": [1.26, 25.74, -15.65, 36.9, 5.7],
    }
    q = motion.reach_pose(kin.tip, seed[arm], (x, 187.0, s.hand_z_mm), kin.limits)
    assert np.asarray(kin.tip(q))[:2] == pytest.approx([x, 187.0], abs=1.0)
    w = motion.reach_pose(kin.tip, q, s.wait_mm[arm], kin.limits)
    assert np.asarray(kin.tip(w)) == pytest.approx(list(s.wait_mm[arm]), abs=1.0)


def test_reach_pose_refuses_a_point_out_of_reach():
    kin = pk.real_kinematics("follower_1")
    with pytest.raises(ValueError, match="보낼 수 없습니다"):
        motion.reach_pose(kin.tip, [0.0, 0.0, 0.0, 0.0, 0.0], (900.0, -300.0, 100.0), kin.limits)


def test_hand_over_stops_where_it_is_when_the_hand_leaves():
    """받을 손이 띠에서 빠지면 열지 않고 그 자리에 선다 (빈 띠 위에서 놓지 않게)."""
    a = holding()
    sk = skill(arms={"follower_1": a, "follower_2": MockJointArm(START)})
    r = sk.hand_over("follower_1", (120.0, 187.0), hand_ok=lambda: "받을 손이 빠짐")
    assert r.failure_code == "ESTOP" and r.observations["hand_gone"] == "받을 손이 빠짐"
    assert a.stopped and all(s[motion.GRIPPER] < OPEN for s in a.sent)  # 집게를 열지 않음


def test_hand_over_does_not_open_when_the_hand_leaves_on_the_way():
    """Codex F2 재검토: 손 위로 가는 동안은 손이 있다가, 열기 직전에 벗어나면 열지 않는다."""
    a = holding()
    sk = skill(arms={"follower_1": a, "follower_2": MockJointArm(START)})
    # 손 위에 도착할 때까지는 손이 있고, 도착한 뒤(열기 직전)에는 벗어남
    r = sk.hand_over("follower_1", (120.0, 187.0), hand_ok=lambda: "벗어남" if a.sent else "")
    assert r.failure_code == "ESTOP" and r.observations["hand_gone"]
    assert a.sent[0][:3] == pytest.approx([120.0, 187.0, 130.0], abs=1.0)  # 손 위까지는 감
    assert all(s[motion.GRIPPER] < OPEN for s in a.sent) and "released" not in r.observations


def test_pick_hold_from_a_missed_grasp_lifts_straight_up_first():
    """Codex F5 재검토: 못 쥔 자리(손끝 12.5mm)에서 다시 집을 때 먼저 그 자리에서 수직으로 든다."""
    low = MockJointArm([150.0, 330.0, 12.5, 0.0, 0.0, CLOSE])  # 못 쥔 채 그 자리에 섬
    sk = skill(arms={"follower_1": low, "follower_2": MockJointArm(START)})
    r = sk.pick_hold("follower_1", piece())
    assert r.status == "SUCCESS", r.observations
    first = low.sent[0]
    assert first[:2] == pytest.approx([150.0, 330.0], abs=1.0) and first[2] > 49.0  # 수직으로 듦
    assert first[motion.GRIPPER] < OPEN  # 들 때는 집게를 그대로 (조각 옆에서 열지 않음)
    assert any("먼저 듦" in n for n in r.observations["notes"])


def test_low_start_still_checks_the_jaw_at_the_down_pose(monkeypatch):
    """Codex F5 3차: 먼저 드는 걸음을 앞에 넣어도 집게 방향은 내려간 자세로 검사한다."""
    seen = []
    monkeypatch.setattr(motion, "jaw_problem", lambda axes, q, ga: seen.append(tuple(q)) or None)
    low = MockJointArm([150.0, 330.0, 12.5, 0.0, 0.0, CLOSE])
    sk = skill(arms={"follower_1": low, "follower_2": MockJointArm(START)})
    assert sk.pick_hold("follower_1", piece()).status == "SUCCESS"
    assert seen and seen[0][2] == pytest.approx(motion.GRASP_Z_MM)  # 가짜 계산: q[2] = 손끝 높이


def test_hand_over_checks_the_hand_right_before_sending_the_open_command():
    """Codex F2 3차: 마지막 손 확인 뒤 관절을 읽는 사이에 손이 빠져도 열기 명령은 나가지 않는다."""
    a = holding()
    state = {"gone": False}
    read = a.read_joints

    def read_then_leave():
        if len(a.sent) == 1:  # 손 위에 도착한 뒤 열기 걸음의 관절 읽기
            state["gone"] = True
        return read()

    a.read_joints = read_then_leave
    sk = skill(arms={"follower_1": a, "follower_2": MockJointArm(START)})
    r = sk.hand_over(
        "follower_1", (120.0, 187.0), hand_ok=lambda: "벗어남" if state["gone"] else ""
    )
    assert r.failure_code == "ESTOP" and r.observations["hand_gone"] == "벗어남"
    assert len(a.sent) == 1 and a.sent[0][motion.GRIPPER] < OPEN  # 열기 명령은 안 나감
    assert "released" not in r.observations


def test_hand_leaving_while_the_gripper_opens_still_counts_as_released():
    """Codex 3차 NEW: 집게가 열린 뒤(열림 확인 중) 손이 빠지면 건넨 것으로 남긴다."""
    a = holding()
    sk = skill(arms={"follower_1": a, "follower_2": MockJointArm(START)})
    r = sk.hand_over(
        "follower_1",
        (120.0, 187.0),
        hand_ok=lambda: "벗어남" if a.sent and a.sent[-1][motion.GRIPPER] == OPEN else "",
    )
    assert r.failure_code == "ESTOP" and r.observations["hand_gone"]
    assert r.observations["released"] is True


# ---------------- 손바닥 위 그리퍼 도착 (hand3_v3, #38) ----------------
FAST = {"grip_near_mm": 100, "xy_mm": 40, "z_mm": 30, "wait_s": 0.3, "hold_s": 1.0}


def arrival_skill(a):
    sk = skill(arms={"follower_1": a, "follower_2": MockJointArm(START)})
    sk.settings = settings(arrival=FAST)
    return sk


def opened(a):
    return any(s[motion.GRIPPER] == OPEN for s in a.sent)


def test_arrival_opens_only_after_the_gripper_is_seen_over_the_palm():
    """도착이 늦게 보여도 wait_s 안이면 연다. 손 위로 가는 동안은 도착을 묻지 않는다."""
    a, asked = holding(), []

    def arrived():
        asked.append(len(a.sent))
        return "" if len(asked) >= 3 else "안 보임"

    r = arrival_skill(a).hand_over("follower_1", (120.0, 187.0), lambda: "", arrived)
    assert r.status == "SUCCESS", r.observations
    # 손 위에 온 뒤에만 묻고, 통과하면 첫 걸음 바로 직전에 한 번 더. 여는 중에는 묻지 않는다
    assert asked == [1, 1, 1, 1]
    assert opened(a) and r.observations["released"] is True


def test_arrival_never_seen_keeps_the_piece_and_stops():
    a = holding()
    releases = []
    r = arrival_skill(a).hand_over(
        "follower_1", (120.0, 187.0), lambda: "", lambda: "안 보임", on_release=releases.append
    )
    assert r.failure_code == "ESTOP" and r.observations["no_arrival"] == "안 보임"
    assert a.stopped and not opened(a) and "released" not in r.observations
    assert releases == []


def test_arrival_seen_but_the_arm_is_not_there_does_not_open():
    """도착이 보여도 손끝이 놓을 곳에서 40mm 넘게 떨어져 있으면 열지 않는다."""
    a = holding()
    read = a.read_joints

    def short():  # 팔이 다 못 간 것처럼 (y 로 60mm 덜 감)
        q = list(read())
        if a.sent:
            q[1] += 60.0
        return q

    a.read_joints = short
    r = arrival_skill(a).hand_over("follower_1", (120.0, 187.0), lambda: "", lambda: "")
    assert r.status != "SUCCESS" and not opened(a)
    assert "덜 옴" in r.observations["no_arrival"]


def test_waiting_for_the_arrival_is_not_cut_short_by_the_moving_rule():
    """가는 중 규칙(hand_ok, 1초)이 도착 기다리기(1.5초)를 먼저 끝내지 않는다 — 까닭도 도착으로."""
    a, asked = holding(), []
    r = arrival_skill(a).hand_over(
        "follower_1",
        (120.0, 187.0),
        lambda: "손바닥이 오래 안 보임" if asked else "",
        lambda: asked.append(1) or "안 보임",
    )
    assert r.observations["no_arrival"] == r.observations["hand_gone"] == "안 보임"
    assert len(asked) > 2 and not opened(a)


def test_stop_while_waiting_for_the_arrival_ends_at_once():
    a = holding()

    def arrived():
        a.stop()
        return "안 보임"

    sk = arrival_skill(a)
    sk.settings = settings(arrival={**FAST, "wait_s": 5.0})
    t0 = time.monotonic()
    r = sk.hand_over("follower_1", (120.0, 187.0), lambda: "", arrived)
    assert time.monotonic() - t0 < 2.0 and r.failure_code == "ESTOP" and not opened(a)


def test_arrival_is_checked_again_right_before_the_open_command():
    """도착을 본 뒤 관절 읽기 · 길 검사를 하는 사이 손이 빠지면 열지 않는다 (Codex R9-F1)."""
    a, st = holding(), {"seen": False, "gone": False, "at_open": None}
    read, move = a.read_joints, a.move_joints

    def reading():
        st["gone"] = st["gone"] or st["seen"]  # 도착을 본 뒤 관절을 읽는 사이 손이 빠짐
        return read()

    def moving(target, *args, **kw):
        if target[motion.GRIPPER] == OPEN and st["at_open"] is None:
            st["at_open"] = st["gone"]
        return move(target, *args, **kw)

    def arrived():
        st["seen"] = True
        return "안 보임" if st["gone"] else ""

    a.read_joints, a.move_joints = reading, moving
    arrival_skill(a).hand_over("follower_1", (120.0, 187.0), lambda: "", arrived)
    assert st["at_open"] is not True


@pytest.mark.parametrize("ok_reads", [0, 1, 2])
def test_losing_the_joints_before_opening_is_a_fault_not_a_handover(ok_reads):
    """열기 명령 전에 관절을 못 읽게 되면 건넨 것도, 손이 빠진 것도 아니다 (Codex R9-F2 · F5)."""
    a, n = holding(), {"i": 0}
    read = a.read_joints

    def reading():
        if a.sent:
            n["i"] += 1
        return None if n["i"] > ok_reads else read()

    a.read_joints = reading
    r = arrival_skill(a).hand_over("follower_1", (120.0, 187.0), lambda: "", lambda: "안 보임")
    assert r.status == "HOLD" and not opened(a)
    for key in ("released", "hand_gone", "no_arrival"):
        assert key not in r.observations
    assert "관절" in r.observations["run_message"]


class RealishArm(MockJointArm):
    """실제 팔(app/hw/robot.py)처럼 move_joints 안에서 관절을 먼저 읽고 첫 걸음을 보낸다."""

    inside = None  # 열기 명령 안에서 관절을 읽은 뒤 부른다. "FAILED" 를 돌려주면 읽기 실패

    def move_joints(self, target, speed_pct=20, should_stop=None):
        if target[motion.GRIPPER] == OPEN and self.inside is not None and not opened(self):
            if self.inside() == "FAILED":
                return "FAILED"
        return super().move_joints(target, speed_pct, should_stop)


def realish(inside):
    a = RealishArm([150.0, 235.0, 150.0, 0.0, 0.0, 15.0], release_on_open=True)
    a.inside = inside
    return a


def test_arrival_lost_inside_the_open_command_sends_nothing():
    """팔이 첫 걸음을 보내기 전에 관절을 다시 읽는 사이 손이 빠져도 열지 않는다 (R9-F1 재검토)."""
    st = {"gone": False}
    a = realish(lambda: st.update(gone=True))
    r = arrival_skill(a).hand_over(
        "follower_1", (120.0, 187.0), lambda: "", lambda: "안 보임" if st["gone"] else ""
    )
    assert not opened(a) and a.stopped and "released" not in r.observations
    assert r.observations["no_arrival"] == "안 보임"


@pytest.mark.parametrize("v3", [True, False])
def test_first_open_step_that_failed_to_send_is_not_a_release(v3):
    """첫 걸음 검사는 지났어도 보내다 실패했으면 놓은 것이 아니다 (R9-F2 3회차)."""
    a = holding()
    move = a.move_joints

    def moving(target, speed_pct=20, should_stop=None):
        if target[motion.GRIPPER] != OPEN:
            return move(target, speed_pct, should_stop)
        assert not should_stop()
        a.read_joints = lambda: None
        return "FAILED"

    a.move_joints = moving
    args = (lambda: "", lambda: "") if v3 else (lambda: "",)
    r = arrival_skill(a).hand_over("follower_1", (120.0, 187.0), *args)
    assert r.status != "SUCCESS" and "released" not in r.observations


@pytest.mark.parametrize("v3", [True, False])
def test_open_command_that_failed_before_sending_is_not_a_release(v3):
    """열기를 불렀어도 첫 걸음 전에 관절 읽기가 실패했으면 놓은 것이 아니다 (R9-F2 재검토)."""

    def lose():
        a.read_joints = lambda: None
        return "FAILED"

    a = realish(lose)
    args = (lambda: "", lambda: "") if v3 else (lambda: "",)
    r = arrival_skill(a).hand_over("follower_1", (120.0, 187.0), *args)
    assert r.status != "SUCCESS" and not opened(a) and "released" not in r.observations


@pytest.mark.parametrize(
    "bad", [{"grip_near_mm": 100}, {**FAST, "wait_s": 0}, {**FAST, "more": 1}, [1]]
)
def test_bad_arrival_settings_are_refused(bad):
    with pytest.raises(ValueError):
        settings(arrival=bad)


# ---------------- 팔 2 칸별 확인 값 (PR #203) 을 조립 흐름 집기에도 ----------------
def _arm2_skill(slots=True):
    from app.core.layout import load_soma_slots

    s2 = pk.ArmSetup(
        90.0,
        5.0,
        WHOLE,
        grasp_shift=(0.0, 0.0),
        mat_bias=(0.0, 0.0),
        slot_grips=pk.FOLLOWER_2_GRIPS,
    )
    arms = {
        "follower_1": MockJointArm(START),
        "follower_2": MockJointArm([450.0, 330.0, 80.0, 0.0, 0.0, 90.0]),
    }
    storage = {sl.id: sl for sl in load_soma_slots()[0]} if slots else None
    return bh.BandHandover(
        arms,
        settings(),
        BAND_X,
        setups={"follower_1": setup(), "follower_2": s2},
        kinematics=fake_kin,
        danger=lambda _a: lambda: "",
        posture=pk.canonical_posture,
        slots=storage,
    )


def test_pick_hold_refuses_arm2_at_s7_it_never_picked_from():
    sk = _arm2_skill()
    r = sk.pick_hold("follower_2", piece(x=465.0, y=295.0, yaw=0.0))
    assert r.status == "FAILED"
    assert any("S7" in m and "집어 본 적 없음" in m for m in r.observations["reasons"])
    assert sk.arms["follower_2"].sent == []
    assert r.observations["piece_pose_refused"] is True  # 조립은 옮길 때까지 다시 집지 않음


def test_pick_hold_refuses_arm2_without_slot_table():
    """칸 정보를 못 받으면 팔 2 는 확인한 칸인지 모르므로 집지 않는다."""
    sk = _arm2_skill(slots=False)
    r = sk.pick_hold("follower_2", piece(x=385.0, y=365.0, yaw=0.0))
    assert r.status == "FAILED" and sk.arms["follower_2"].sent == []


@pytest.mark.parametrize("yaw", [0.0, 90.0, 180.0, 270.0])
def test_pick_hold_arm2_at_s4_uses_only_the_checked_direction_and_height(yaw):
    """S4 는 앞뒤(90°) · 잡는 높이 9mm 만, 집어 본 자리 (390, 370) ±10mm 에서 확인했다.

    T 조각을 (409, 370) 에 두면 잡는 칸 하나가 그 자리에 온다 → 집으면 그 방향 · 높이, 아니면 거절.
    """
    sk = _arm2_skill()
    r = sk.pick_hold("follower_2", piece(x=409.0, y=370.0, yaw=yaw))
    sent = sk.arms["follower_2"].sent
    if r.status != "SUCCESS":
        assert sent == []
        assert all("S4" in m or "범위" in m or ":" in m for m in r.observations["reasons"])
        return
    low = min(sent, key=lambda q: q[2])
    # 9mm 는 S4 의 앞뒤(90°) 확인 값에서만 나온다 (12.5mm 칸 높이가 아님 = 칸별 값을 썼음)
    assert low[2] == pytest.approx(9.0, abs=0.5)


def test_pick_hold_arm2_at_s4_can_pick_some_direction():
    oks = [
        _arm2_skill().pick_hold("follower_2", piece(x=409.0, y=370.0, yaw=y)).status
        for y in (0.0, 45.0, 90.0)
    ]
    assert "SUCCESS" in oks
    assert oks[1] == "FAILED"  # 45° 는 어느 칸을 잡아도 확인한 방향(90°)이 아님 → 거절


def test_pick_hold_arm2_refuses_s4_center_away_from_the_measured_spot():
    """칸 가운데 (385, 365) 에 둔 T 는 잡는 칸이 모두 집어 본 자리 ±10mm 밖 → 움직이지 않음."""
    sk = _arm2_skill()
    r = sk.pick_hold("follower_2", piece(x=385.0, y=365.0, yaw=90.0))
    assert r.status == "FAILED" and sk.arms["follower_2"].sent == []
    assert any("집어 본 자리" in m for m in r.observations["reasons"])


def test_wrapped_arm_writes_grip_state_to_the_real_arm():
    """손목 보정 집기 래퍼 (_Sent · _HandChecked) 를 거쳐도 집게 기록은 실제 팔에 (Codex 4차)."""
    arm = MockJointArm(START)
    arm.grip_state = motion.GRIP_EMPTY  # 지난 작업에서 놓기를 확인
    w = bh._HandChecked(bh._Sent(arm, []), lambda: "")
    motion.note_grip(w, None)  # 집게를 닫기 시작 → 모름
    assert motion.grip_state(arm) is None  # 오래된 empty 가 남지 않음
    motion.note_grip(w, motion.GRIP_HELD)
    assert motion.grip_state(arm) == motion.GRIP_HELD


def test_shut_waits_until_the_tip_is_out_of_the_band(monkeypatch):
    """대기 자리가 띠 끝 (y 230) 에 붙어 있으면 도착 기준 안이어도 띠 안에선 안 닫음 (Codex 4차)."""
    monkeypatch.setattr(motion, "SHUT_ARRIVE_S", 0.0)
    q = (150.0, 235.0, 150.0, 0.0, 0.0)  # 가짜 계산: 관절 = 손끝, 대기 자리 y 235
    away = bh.band_away((160.0, 230.0))
    step = motion.shut_step("대기 자리 — 빈 집게 닫기", q, CLOSE, tip=fake_kin("").tip, away=away)
    inside = MockJointArm([150.0, 229.0, 150.0, 0.0, 0.0, OPEN], piece_grip=None)  # 6mm · 띠 안
    r = motion.execute(inside, motion.Plan([step]), 10.0, CLOSE, OPEN, settle_s=0.0)
    assert r.status == "FAILED" and "건넴 띠" in r.message and inside.stopped
    assert inside.sent == []  # 닫기 명령은 안 나감
    out = MockJointArm([150.0, 232.0, 150.0, 0.0, 0.0, OPEN], piece_grip=None)  # 띠 밖
    assert (
        motion.execute(out, motion.Plan([step]), 10.0, CLOSE, OPEN, settle_s=0.0).status == "DONE"
    )


def test_hand_over_with_the_wait_spot_in_the_band_leaves_the_gripper_open():
    """대기 자리부터 띠 안이면 닫는 걸음을 만들지 않고 메모만 남긴다 (손 곁에서 닫지 않게)."""
    a = holding()
    sk = skill(arms={"follower_1": a, "follower_2": MockJointArm(START)})
    sk.band_y = (160.0, 240.0)  # 대기 자리 y 235 가 띠 안
    r = sk.hand_over("follower_1", (120.0, 187.0))
    assert r.status == "SUCCESS", r.observations
    assert a.sent[-1][motion.GRIPPER] == OPEN  # 연 채 대기 자리
    assert any("빈 집게 안 닫음" in n for n in r.observations["notes"])
    sk.band_y = (160.0, 230.0)  # 대기 자리 y 235 는 띠 밖 → 닫는다
    b = holding()
    sk.arms["follower_1"] = b
    assert sk.hand_over("follower_1", (120.0, 187.0)).status == "SUCCESS"
    assert b.sent[-1][motion.GRIPPER] == CLOSE


class DriftArm(MockJointArm):
    """첫 읽기는 띠 밖 (y 232), 그 뒤로는 다시 띠 안 (y 229) 으로 처진 팔."""

    def __init__(self):
        super().__init__([150.0, 232.0, 150.0, 0.0, 0.0, OPEN], piece_grip=None)
        self.reads = 0

    def read_joints(self):
        self.reads += 1
        if self.reads > 1:
            self.joints[1] = 229.0
        return super().read_joints()


def test_shut_rechecks_the_band_right_before_closing(monkeypatch):
    """도착 확인 (y 232) 뒤 닫기 직전에 다시 띠 안 (y 229) 이면 안 닫는다 (Codex 5차)."""
    monkeypatch.setattr(motion, "SHUT_ARRIVE_S", 0.0)
    q = (150.0, 235.0, 150.0, 0.0, 0.0)
    away = bh.band_away((160.0, 230.0))
    step = motion.shut_step("대기 자리 — 빈 집게 닫기", q, CLOSE, tip=fake_kin("").tip, away=away)
    arm = DriftArm()
    r = motion.execute(arm, motion.Plan([step]), 10.0, CLOSE, OPEN, settle_s=0.0)
    assert r.status == "FAILED" and "자리에서 벗어남" in r.message and "건넴 띠" in r.message
    assert arm.sent == [] and arm.stopped  # 닫기 명령은 안 나감


def test_shut_stopping_exactly_at_the_held_boundary_is_blocked():
    """닫기 5 + 여유 3 = 8 에서 멈추면 held() 는 쥠으로 본다 — 빈 집게로 적지 않고 세운다."""
    q = (150.0, 235.0, 150.0, 0.0, 0.0)
    arm = MockJointArm([*q, OPEN], piece_grip=CLOSE + motion.HOLD_MARGIN_PCT)
    assert motion.held(OPEN, CLOSE + motion.HOLD_MARGIN_PCT, CLOSE)
    step = motion.shut_step("대기 자리 — 빈 집게 닫기", q, CLOSE)
    r = motion.execute(arm, motion.Plan([step]), 10.0, CLOSE, OPEN, settle_s=0.0)
    assert r.status == "GRIP_BLOCKED" and arm.stopped
    assert motion.grip_state(arm) is None  # 빈 집게로 적지 않음


# ---------------- 손바닥 → 놓을 곳 보정 · 닿는 곳 (12/11 실측) ----------------
def _cfg(**kw):
    d = {
        "split_x_mm": 300,
        "arms": {"left": "follower_1", "right": "follower_2"},
        "still": {"window_s": 0.5, "tol_mm": 20},
        "release_frames": 3,
        "hand_z_mm": 70,
        "release_near_mm": 40,
        "wait_mm": {"follower_1": [150, 235, 150], "follower_2": [450, 235, 150]},
        "path_y_mm": [130, 270],
    }
    d.update(kw)
    return d


def test_palm_offset_is_optional_and_per_arm_by_split():
    assert bh.settings_from_dict(_cfg()).palm_target(100, 100) == (100.0, 100.0)
    s = bh.settings_from_dict(_cfg(palm_offset_mm={"follower_1": [-21, 63], "follower_2": [9, 76]}))
    assert s.palm_target(300, 100) == (279.0, 163.0)  # 300 이하 = 왼쪽 팔
    assert s.palm_target(301, 100) == (310.0, 176.0)
    # 팔은 손 중심 x 로 고른다: 손바닥 305 · 손 중심 295 → 왼쪽 팔 보정 (Codex R-F4)
    assert s.palm_target(305, 100, 295) == (284.0, 163.0)


@pytest.mark.parametrize(
    "bad",
    [
        {"follower_9": [0, 0]},
        {"follower_1": [0]},
        {"follower_1": [0, 200]},
        {"follower_1": ["a", 0]},
        [1, 2],
    ],
)
def test_bad_palm_offset_is_refused(bad):
    with pytest.raises(ValueError):
        bh.settings_from_dict(_cfg(palm_offset_mm=bad))


def test_repo_settings_have_the_measured_offset_and_height():
    s = bh.load_settings()
    assert s.hand_z_mm == 130 and s.path_y_mm == (130.0, 270.0)
    assert set(s.palm_offset_mm) == {"follower_1", "follower_2"}


def test_hull_and_reach_area_stay_inside_the_side_box():
    assert motion.hull([(0, 0), (1, 1)]) == []
    assert sorted(motion.hull([(0, 0), (2, 0), (2, 2), (0, 2), (1, 1)])) == [
        (0, 0),
        (0, 2),
        (2, 0),
        (2, 2),
    ]
    s = bh.settings_from_dict(_cfg())
    area = bh.reach_area("follower_1", s, (0.0, 600.0))
    assert len(area) >= 3
    assert all(0 <= x <= 300 and 130 <= y <= 270 for x, y in area)


def test_pick_hold_uses_the_tip_fix():
    """위치별 손끝 보정 (12/14) 을 준 팔은 집는 손끝 목표가 keep_ref 만큼 옮겨진다."""
    fix = motion.TipFix(m=((0.05, 0.0), (0.0, 0.05)), c=(0.0, 0.0), ref=(100.0, 300.0))
    base = skill()
    assert base.pick_hold("follower_1", piece()).status == "SUCCESS"
    s = pk.ArmSetup(OPEN, CLOSE, WHOLE, grasp_shift=(0.0, 0.0), mat_bias=(0.0, 0.0), tip_fix=fix)
    fixed = skill(setups={"follower_1": s, "follower_2": setup(None)})
    assert fixed.pick_hold("follower_1", piece()).status == "SUCCESS"
    old, new = base.arms["follower_1"].sent, fixed.arms["follower_1"].sent
    i = next(n for n, q in enumerate(old) if q[2] < 30)  # 처음 내려간 자세 (가짜 계산: 관절 = 손끝)
    assert new[i][:2] == pytest.approx(fix.keep_ref(old[i][0], old[i][1]))
    assert new[i][2] == pytest.approx(old[i][2])
