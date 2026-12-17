"""팔 대기 자세 (config/hanbang_v2.yaml standby, app/skills/standby.py · 두뇌 · 설정 탭).

가짜 팔과 실제 FK(app/skills/ik) 로 본다. 실제 로봇은 움직이지 않는다.
- 값 없음: 기능 꺼짐 (묻지 않음 · 버튼 거절 · 쉬는 자리는 예전 값)
- 값 있음: 연결 뒤 범위 밖이면 묻기 → "응" → 저속 이동 / 범위 안이면 묻지 않음
- 범위 밖 값: 설정 로드 때 거절 (이유 표시)
- 이동 중 ■ 정지 · 손 정지 · 모터 위험 → 그 자리에 멈춤
"""

import math
import threading
import time

import numpy as np
import pytest

from app.core import app_control as ac
from app.core import brain as br
from app.core import config_v2 as cv
from app.core.types import SkillResult
from app.hw import hub as hb
from app.hw import robot as rb
from app.hw.mock_arm import MockSO101Arm
from app.hw.mock_camera import MockCamera
from app.hw.mock_robot import MockJointArm
from app.skills import motion, registry
from app.skills import pick_place as pk
from app.skills import standby as sb

GOAL_1 = (175.0, 317.5, 120.0)  # 팔 1 확인 범위 가운데 위 120mm
INSIDE_1 = [-42.6, 17.3, -13.6, 95.0, 56.1, 0.0]  # runtime.MOCK_START_JOINTS (범위 안)
ZERO = [0.0, 0.0, 0.0, 0.0, 0.0, 40.0]  # 손끝 (16, 153, 256) — 범위 밖
# 손끝 (-8, 309, 150): 확인 범위 밖이지만 로봇 구역 · 팔 1 쪽 (대기 이동 복귀 범위 안).
# 12/14 확인 범위를 x 30 까지 넓혀 예전 자세 (밑동 -10.3°, 손끝 (60, 300)) 는 범위 안이 됨
# → 밑동만 10°
START_OUT = [10.0, -15.5, -9.3, 95.0, 56.1, 40.0]
AREA_1 = motion.CHECKED_AREA["follower_1"]
ENV_1 = sb.envelope("follower_1")


def tip1(q):
    return pk.real_kinematics("follower_1").tip(q)


# ---------------- 설정 ----------------
def test_repo_config_standby_values_load():
    """저장소 설정의 대기 자세 (12/08 실측) 가 켤 때 검사를 통과한다."""
    c = cv.load()
    for arm_id in ("follower_1", "follower_2"):
        v = c.standby_mm(arm_id)
        assert v is None or len(v) == 3


def test_standby_next_to_slots_within_skill_start_margin_loads():
    """칸 바로 옆(확인 범위 밖 20mm 안)에 쉬어도 된다 — Skill 출발 검사와 같은 여유 (12/08)."""
    (x0, x1), (y0, y1) = motion.CHECKED_AREA["follower_2"]
    m = motion.AREA_MARGIN_MM
    c = cv.from_dict({"standby": {"follower_2": [x1 + m - 0.5, (y0 + y1) / 2, 100]}})
    assert c.standby_mm("follower_2")[0] == x1 + m - 0.5
    with pytest.raises(ValueError, match="follower_2 확인 범위 밖"):
        cv.from_dict({"standby": {"follower_2": [x1 + m + 0.5, (y0 + y1) / 2, 100]}})


def test_repo_config_has_measured_standby_inside_area_with_margin():
    """12/08 신재석 실측 값 (칸을 가리지 않게 칸 바로 옆) — 확인 범위 ± AREA_MARGIN_MM 안."""
    c = cv.load()
    assert c.standby_mm("follower_1") == (107.2, 313.8, 83.8)
    assert c.standby_mm("follower_2") == (497.3, 305.7, 82.6)
    for arm_id, (x, y, _z) in c.standby:
        area = motion.CHECKED_AREA[arm_id]
        assert motion.inside(area, x, y, motion.AREA_MARGIN_MM)


def test_standby_just_outside_margin_is_refused():
    (x0, x1), (y0, y1) = motion.CHECKED_AREA["follower_2"]
    x = x1 + motion.AREA_MARGIN_MM + 1
    with pytest.raises(ValueError, match="확인 범위 밖"):
        cv.from_dict({"standby": {"follower_2": [x, (y0 + y1) / 2, 120]}})


def test_standby_value_loads():
    c = cv.from_dict({"standby": {"follower_1": [175, 317.5, 120], "follower_2": None}})
    assert c.standby_mm("follower_1") == GOAL_1
    assert c.standby_mm("follower_2") is None


@pytest.mark.parametrize(
    "value, why",
    [
        ({"follower_1": [0, 0, 120]}, "follower_1 확인 범위 밖"),
        ({"follower_2": [175, 317.5, 120]}, "follower_2 확인 범위 밖"),  # 팔 1 범위 = 팔 2 밖
        ({"follower_1": [175, 317.5, 20]}, "높이 z"),  # 조각 위에서 쉬지 않음
        ({"follower_1": [175, 317.5]}, r"\[x, y, z\]"),
        ({"follower_1": "175,317,120"}, r"\[x, y, z\]"),
        ({"follower_1": [175, "a", 120]}, "숫자"),
        ({"follower_3": [175, 317.5, 120]}, "모르는 설정 키"),
    ],
)
def test_out_of_range_standby_is_refused_at_load(value, why):
    with pytest.raises(ValueError, match=why):
        cv.from_dict({"standby": value})


# ---------------- 계산 · 이동 (가짜 팔) ----------------
def test_start_outside_uses_the_skill_start_rule():
    area = motion.CHECKED_AREA["follower_1"]
    out = sb.start_outside(tip1, ZERO, area)
    assert out is not None and round(out[0]) == 16 and round(out[1]) == 153
    assert sb.start_outside(tip1, INSIDE_1, area) is None
    assert sb.start_outside(tip1, ZERO, None) is None  # 범위 없는 팔은 출발 검사도 없음


def test_go_standby_moves_slowly_to_the_goal_and_keeps_gripper():
    arm = MockJointArm(START_OUT, piece_grip=None)
    r = sb.go_standby(arm, "follower_1", GOAL_1, danger=lambda _a: lambda: "", obstacle_top_mm=0)
    assert r.status == "SUCCESS" and r.failure_code is None
    assert len(arm.sent) == 1  # 한 걸음
    assert arm.sent[0][motion.GRIPPER] == 40.0  # 집게는 그대로
    np.testing.assert_allclose(tip1(arm.joints), GOAL_1, atol=1.5)
    # 다음 Skill 의 출발 검사를 통과하는 자리
    assert sb.start_outside(tip1, arm.joints, motion.CHECKED_AREA["follower_1"]) is None


def test_go_standby_uses_slow_speed_and_guard(monkeypatch):
    seen = {}
    real = motion.execute

    def spy(arm, plan, speed, *a, **kw):
        seen["speed"], seen["guard"], seen["step"] = speed, kw.get("guard"), plan.steps[0]
        return real(arm, plan, speed, *a, **kw)

    monkeypatch.setattr(motion, "execute", spy)
    arm = MockJointArm(START_OUT, piece_grip=None)
    sb.go_standby(arm, "follower_1", GOAL_1, danger=lambda _a: lambda: "")
    assert seen["speed"] == motion.SPEED_PCT == 10.0
    assert seen["guard"] is not None  # 걸음 직전 step_guard 로 실제 출발점에서 다시 본다
    # 물체 높이를 안 주면 세운 조각이 있다고 보고 그 위로 (52.5mm)
    assert seen["step"].guard_floor_mm == sb.path_floor(sb.STANDING_TOP_MM) == 52.5
    assert seen["step"].guard_floor_rel


def test_unreachable_goal_fails_without_moving():
    arm = MockJointArm(START_OUT, piece_grip=None)
    r = sb.go_standby(arm, "follower_1", (175.0, 317.5, 900.0), danger=lambda _a: lambda: "")
    assert (r.status, r.failure_code) == ("FAILED", "OUT_OF_REACH")
    assert "준비 자세로 못 감" in r.observations["reason"] and arm.sent == []


def test_path_below_floor_is_refused():
    # 손끝이 기준(FLOOR_MM 27.5) 아래로 가는 길은 거절 (지금 59mm → 20mm)
    with pytest.raises(ValueError, match="내려갑니다"):
        sb.plan_standby(tip1, INSIDE_1, (175.0, 317.5, 20.0), AREA_1, env=ENV_1, obstacle_top_mm=0)


def test_already_low_start_may_only_go_up():
    # 이미 기준보다 낮게 처진 팔: 지금 높이보다 더 내려가지만 않으면 된다 (guard_floor_rel 과 같음)
    low = [*motion.reach_pose(tip1, INSIDE_1, (175.0, 317.5, 15.0)), 40.0]
    assert tip1(low)[2] < sb.FLOOR_MM
    plan = sb.plan_standby(tip1, low, GOAL_1, AREA_1, env=ENV_1, obstacle_top_mm=0)
    assert plan.steps[0].guard_floor_rel
    with pytest.raises(ValueError, match="내려갑니다"):
        sb.plan_standby(tip1, low, (175.0, 317.5, 10.0), AREA_1, env=ENV_1, obstacle_top_mm=0)


def test_cancelled_or_stopped_arm_does_not_move():
    arm = MockJointArm(START_OUT, piece_grip=None)
    r = sb.go_standby(arm, "follower_1", GOAL_1, cancelled=lambda: True)
    assert (r.status, r.failure_code) == ("HOLD", "ESTOP") and arm.sent == []
    arm.stop()  # ■ 정지가 이미 걸린 팔
    r = sb.go_standby(arm, "follower_1", GOAL_1, danger=lambda _a: lambda: "")
    assert (r.status, r.failure_code) == ("HOLD", "ESTOP") and arm.sent == []


def test_motor_danger_stops_the_move():
    arm = MockJointArm(START_OUT, piece_grip=None)
    r = sb.go_standby(arm, "follower_1", GOAL_1, danger=lambda _a: lambda: "2 shoulder 부하 90%")
    assert (r.status, r.failure_code) == ("HOLD", "ESTOP") and "부하" in r.observations["reason"]
    assert arm.sent == [] and arm.stopped


def test_stop_during_move_halts_in_place():
    arm = MockSO101Arm("P1", "follower", "follower_1", step_s=0.01, joints=START_OUT)
    arm.connect()
    out = {}
    th = threading.Thread(
        target=lambda: out.update(
            r=sb.go_standby(arm, "follower_1", GOAL_1, danger=lambda _a: lambda: "")
        )
    )
    th.start()
    time.sleep(0.15)
    arm.stop()  # ■ 정지 · 손 정지는 hub 가 arm.stop() 을 부른다
    th.join(5)
    r = out["r"]
    assert (r.status, r.failure_code) == ("HOLD", "ESTOP")
    q = arm.read_joints()
    assert q != START_OUT  # 움직이다가
    assert np.linalg.norm(tip1(q) - np.array(GOAL_1)) > 5  # 목표 전에 멈춤


# ---------------- 쉬는 자리 (Skill park) ----------------
def test_setups_with_standby_replaces_park_only_for_set_arms():
    assert pk.DEFAULT_SETUPS["follower_1"].park_mm == pk.FOLLOWER_1_PARK_MM  # 값 없음 = 예전
    s = pk.setups_with_standby({"follower_1": GOAL_1})
    assert s["follower_1"].park_mm == GOAL_1
    assert s["follower_2"] == pk.DEFAULT_SETUPS["follower_2"]  # 팔 2 는 그대로 (쉬는 자리 없음)
    s = pk.setups_with_standby({"follower_2": (430.0, 330.0, 120.0)})
    assert s["follower_1"].park_mm == pk.FOLLOWER_1_PARK_MM
    assert s["follower_2"].park_mm == (430.0, 330.0, 120.0)


def test_registry_passes_setups_to_skill():
    setups = pk.setups_with_standby({"follower_1": GOAL_1})
    sk = registry.make_skill("hand_over", {}, None, setups=setups)
    assert sk.setups["follower_1"].park_mm == GOAL_1
    plain = registry.make_skill("hand_over", {})
    assert plain.setups["follower_1"].park_mm == pk.FOLLOWER_1_PARK_MM


def test_runtime_uses_standby_as_park(monkeypatch, tmp_path):
    from app.ui.v2 import runtime as rt

    made = {}

    def fake_run_steps(steps, ws, arms, cancelled, observe=None, make=None):
        made["skill"] = make("hand_over", {}, None)
        return []

    monkeypatch.setattr(registry, "run_steps", fake_run_steps)
    for cfg, want in (
        (cv.from_dict({"standby": {"follower_1": list(GOAL_1)}}), GOAL_1),
        (cv.from_dict(None), pk.FOLLOWER_1_PARK_MM),
    ):
        hub = rt.build_mock_hub(cfg)
        try:
            b = rt.build_brain(cfg, hub, log_dir=None, record_dir=tmp_path)
            b.parts.run_steps([], {}, {}, lambda: False)
            assert made["skill"].setups["follower_1"].park_mm == want
        finally:
            hub.close()


# ---------------- 두뇌 (연결 뒤 묻기 · "응" · 정지) ----------------
class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class World:
    def __init__(self):
        self.out: list = []
        self.ws: dict | None = {"objects": [], "slots": {}, "valid": True}

    def run_steps(self, steps, ws, arms, cancelled):
        t = time.time()
        return self.out or [SkillResult("SUCCESS", None, {}, t, t) for _ in steps]

    def parts(self):
        return br.Parts(
            plan=lambda text, ctx: {"plan": {"decision": "act", "steps": []}, "raw": "", "ms": 0},
            gate=lambda *a, **kw: {"v": "OK", "at": 0, "code": None, "msg": ""},
            run_steps=self.run_steps,
            context=lambda: {
                "world_name": "soma",
                "objects": [],
                "skills": br.SKILL_NAMES,
                "slots": [],
                "reachable": {},
            },
            world_state=lambda: self.ws,
            layout=None,
            system_command=lambda text: None,
        )


def make_hub(tmp_path, joints=START_OUT, step_s=0.0, temps_c=None, cameras=None, cam_fail=False):
    def cam(src):
        if cam_fail:
            raise OSError("카메라 없음")
        return MockCamera()

    return hb.Hub(
        arm_factory=lambda port, role, arm_id: MockSO101Arm(
            port,
            role,
            arm_id,
            joints=joints if role == "follower" else None,
            step_s=step_s,
            temps_c=temps_c if role == "follower" else None,
        ),
        cam_factory=cam,
        find_ports=lambda: [rb.PortInfo("P1", "가짜")],
        devices={
            "robots": {"follower_a": {"port": "P1", "id": "follower_1"}},
            "cameras": dict(cameras or {}),
        },
        names_path=tmp_path / "names.yaml",
        pairs_path=tmp_path / "pairs.yaml",
        arm_hz=100.0,
        temp_s=0.05,
    )


@pytest.fixture
def clock():
    return Clock()


def make_brain(hub, clock, said, standby=GOAL_1, world=None, confirm=True):
    cfg = {"confirm_commands": confirm}
    if standby:
        cfg["standby"] = {"follower_1": list(standby)}
    b = br.Brain(
        hub,
        (world or World()).parts(),
        config=cv.from_dict(cfg),
        speak=said.append,
        clock=clock,
        spawn=lambda fn: fn(),
    )
    b.eyes([], t=clock.t)  # 손 감지가 방금 돌았음
    return b


def connect(b):
    return b.run_app(ac.AppCommand("connect_arm", target="follower_a"))


def answer(b, clock, text="응"):
    clock.t += 0.5
    return b.hear(br.Utterance(text, "voice", started_at=clock.t))


def finish(b, hub):
    end = time.time() + 5
    while time.time() < end and not (hub.motion is None or hub.motion["done"]):
        time.sleep(0.01)
    b.tick()


def arm_tip(hub):
    return tip1(hub.arms["follower_a"].read_joints())


def test_no_standby_value_never_asks(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path)
    try:
        b = make_brain(hub, clock, said, standby=None)
        assert connect(b).ok
        assert b.question is None  # 범위 밖이어도 묻지 않는다 (예전 동작)
        r = b.offer_standby("follower_1")
        assert r["ok"] is False and "설정에 없어요" in r["msg"]
        assert b.question is None and not hub.busy()
        assert b.snapshot()["standby"] == {"follower_1": None, "follower_2": None}
    finally:
        hub.close()


def test_connect_outside_asks_and_yes_moves_to_standby(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path)
    try:
        b = make_brain(hub, clock, said)
        assert connect(b).ok
        q = b.question
        assert q is not None and q["standby"] == ("follower_1",) and q["kind"] == "plan"
        assert "매트 밖" in q["prompt"] and "준비 자세로" in q["prompt"]
        assert b.snapshot()["question"]["voice_only"] is True  # 화면 버튼으로 대답하지 않음
        assert not hub.busy()  # 묻기만 — 아직 안 움직임
        assert answer(b, clock) == "answer"
        finish(b, hub)
        assert said[-1] == "다 했어요."
        np.testing.assert_allclose(arm_tip(hub), GOAL_1, atol=1.5)
        assert b.log.events()[-1]["res"] == "OK"
    finally:
        hub.close()


def test_connect_inside_does_not_ask(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path, joints=INSIDE_1)
    try:
        b = make_brain(hub, clock, said)
        assert connect(b).ok and b.question is None
    finally:
        hub.close()


def test_no_answer_means_no_move(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path)
    try:
        b = make_brain(hub, clock, said)
        connect(b)
        answer(b, clock, "아니")
        assert b.question is None and not hub.busy()
        assert hub.arms["follower_a"].read_joints() == START_OUT
    finally:
        hub.close()


def test_settings_button_only_asks(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path, joints=INSIDE_1)
    try:
        b = make_brain(hub, clock, said)
        connect(b)
        r = b.offer_standby("follower_1")
        assert r["ok"] and "'응'" in r["msg"]
        assert b.question["standby"] == ("follower_1",) and not hub.busy()
        answer(b, clock)
        finish(b, hub)
        np.testing.assert_allclose(arm_tip(hub), GOAL_1, atol=1.5)
    finally:
        hub.close()


def test_without_hand_detection_does_not_start(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path)
    try:
        b = make_brain(hub, clock, said)
        connect(b)
        clock.t += 5.0  # 손 감지가 4초 넘게 안 돎
        answer(b, clock)
        assert not hub.busy() and "손 감지" in said[-1]
        assert hub.arms["follower_a"].read_joints() == START_OUT
    finally:
        hub.close()


def test_screen_stop_during_standby_move(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path, step_s=0.01)
    try:
        b = make_brain(hub, clock, said)
        connect(b)
        answer(b, clock)
        assert hub.busy()
        time.sleep(0.1)
        b.stop("screen")  # ■ 정지
        finish(b, hub)
        arm = hub.arms["follower_a"]
        assert arm.stopped and hub.estop
        assert b.log.events()[-1]["res"] == "ESTOP"
        assert np.linalg.norm(arm_tip(hub) - np.array(GOAL_1)) > 5
    finally:
        hub.close()


def test_hand_seen_during_standby_move_stops(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path, step_s=0.01)
    try:
        b = make_brain(hub, clock, said)
        connect(b)
        answer(b, clock)
        assert hub.busy()
        time.sleep(0.1)
        b.eyes([{"u": 100, "v": 120, "depth_mm": None}], t=clock.t)  # 구역 모름 → 모두 정지
        finish(b, hub)
        assert hub.arms["follower_a"].stopped
        assert b.log.events()[-1]["res"] == "ESTOP"
        assert np.linalg.norm(arm_tip(hub) - np.array(GOAL_1)) > 5
    finally:
        hub.close()


def test_stop_after_question_drops_it(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path)
    try:
        b = make_brain(hub, clock, said)
        connect(b)
        b.stop("screen")
        b.tick()
        assert b.question is None
        b.release()
        answer(b, clock)  # 질문이 없으니 새 말 — 옛 대기 자세 질문이 되살아나지 않는다
        assert b.question is None or not b.question.get("standby")
        assert not hub.busy() and hub.arms["follower_a"].read_joints() == START_OUT
    finally:
        hub.close()


def test_skill_start_outside_offers_standby(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path)
    world = World()
    t = time.time()
    world.out = [
        SkillResult(
            "FAILED",
            "OUT_OF_REACH",
            {"start_outside": {"follower_1": {"tip_mm": [16.3, 153.0, 256.5]}}},
            t,
            t,
        )
    ]
    try:
        b = make_brain(hub, clock, said, world=world)
        hub.connect_arm("follower_a", "P1", "follower_1")  # 앱 조작 없이 연결 (묻지 않음)
        assert b.question is None
        q = b._new_q("plan", "x", text="T 줘", plan={"steps": []}, lat={})
        job_steps = [{"skill": "hand_over", "object_id": "T", "slot_id": "H1"}]
        started, m = hub.start_job("t", lambda c, a: world.run_steps(job_steps, None, a, c))
        b.job = {"m": m, "p": q, "asked": 1, "steps": job_steps, "t0": clock.t}
        finish(b, hub)
        assert b.question is not None and b.question["standby"] == ("follower_1",)
        assert "준비 자세로" in said[-1]
    finally:
        hub.close()


def test_standby_note_shows_line_to_copy(tmp_path, clock):
    said: list = []
    at_goal = [round(v, 1) for v in motion.reach_pose(tip1, INSIDE_1, GOAL_1)] + [40.0]
    hub = make_hub(tmp_path, joints=at_goal)
    try:
        b = make_brain(hub, clock, said, standby=None)
        assert b.standby_note("follower_1")["ok"] is False  # 연결 전
        connect(b)
        r = b.standby_note("follower_1")
        assert r["ok"] and r["line"].startswith("follower_1: [17")
        assert "standby" in r["msg"] and "쓸 수 있어요" in r["msg"]
        assert not hub.busy() and b.question is None  # 보여 주기만
    finally:
        hub.close()
    hub = make_hub(tmp_path)  # 범위 밖 자세 → 그 값은 설정 로드 때 거절된다고 미리 알림
    try:
        b = make_brain(hub, clock, said, standby=None)
        connect(b)
        r = b.standby_note("follower_1")
        assert r["ok"] and "못 써요" in r["msg"]
    finally:
        hub.close()


def test_server_ops_validate_arm(tmp_path, clock):
    from app.ui.v2 import server

    said: list = []
    hub = make_hub(tmp_path)
    try:
        b = make_brain(hub, clock, said)
        with pytest.raises(server.OpError, match="arm"):
            server.run_op(b, "standby_go", {"arm": "leader_1"})
        assert server.run_op(b, "standby_go", {"arm": "follower_1"})["ok"] is True
        assert b.question["standby"] == ("follower_1",) and not hub.busy()
        assert server.run_op(b, "standby_note", {"arm": "follower_2"})["ok"] is False
    finally:
        hub.close()


def test_settings_screen_has_standby_card_without_approve_button():
    import re
    from pathlib import Path

    from app.ui.v2 import server

    static = Path(server.STATIC_DIR)
    js = (static / "standby.js").read_text(encoding="utf-8")
    html = (static / "index.html").read_text(encoding="utf-8")
    assert "/static/standby.js" in html and 'id="standby-cards"' in html
    ops = set(re.findall(r'act\(\w+, "(\w+)"', js))
    assert ops == {"standby_go", "standby_note"} and ops <= server.OPS
    labels = re.findall(r'button\("([^"]+)"', js)
    assert labels == ["준비 자세로", "지금 자세 기록"]
    for label in labels:
        assert not re.search(r"승인|실행|응\b|예\b|허락", label)


# ---------------- Codex R-standby 회귀 (F1 ~ F5) ----------------
def test_f1_start_over_human_zone_is_refused_without_moving():
    # 손끝 (16, 153): 사람 구역 위 — 손이 보여도 팔을 세우지 않는 곳이라 지나가지 않는다
    arm = MockJointArm(ZERO, piece_grip=None)
    r = sb.go_standby(arm, "follower_1", GOAL_1, danger=lambda _a: lambda: "")
    assert (r.status, r.failure_code) == ("FAILED", "OUT_OF_REACH")
    assert "대기 이동 범위 밖" in r.observations["reason"] and arm.sent == []


def test_f1_envelope_stays_in_robot_zone_and_own_side():
    from app.core import hand_zone as hz

    z = hz.load()
    for arm_id in ("follower_1", "follower_2"):
        (x0, x1), (y0, y1) = sb.envelope(arm_id, z)
        m = motion.AREA_MARGIN_MM
        assert y0 - m > z.band_y_mm[1]  # 여유를 더해도 건넴 띠 위 (로봇 구역)
        if arm_id == "follower_1":
            assert x1 + m <= sb.ARM_SPLIT_X_MM
        else:
            assert x0 - m >= sb.ARM_SPLIT_X_MM
        (ax0, ax1), (ay0, ay1) = motion.CHECKED_AREA[arm_id]
        assert x0 <= ax0 and ax1 <= x1 and y0 <= ay0 and ay1 <= y1  # 확인 범위는 안에


def test_f1_path_leaving_envelope_is_refused():
    # 출발은 복귀 범위 안이어도 길이 그 밖으로 나가면 거절
    # (범위를 일부러 좁혀 봄: 출발 (-8, 309) 둘레)
    narrow = ((-15.0, 40.0), (280.0, 330.0))
    with pytest.raises(ValueError, match="확인한 범위 밖"):
        sb.plan_standby(
            tip1, START_OUT, GOAL_1, motion.CHECKED_AREA["follower_1"], env=narrow,
            obstacle_top_mm=0,
        )  # fmt: skip


class NoStopArm(MockJointArm):
    """정지 명령이 버스 오류로 안 가는 팔."""

    def stop(self):
        super().stop()
        self.error = "버스 오류"
        return False


def test_f2_failed_stop_is_reported():
    arm = NoStopArm(START_OUT, piece_grip=None)
    r = sb.go_standby(arm, "follower_1", GOAL_1, danger=lambda _a: lambda: "2 shoulder 부하 90%")
    assert (r.status, r.failure_code) == ("HOLD", "ESTOP")
    assert r.observations["stop_failed"] == "버스 오류"


def test_f2_brain_escalates_failed_stop_to_all_stop(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path, temps_c=[70.0] * 6)  # 모터 70°C → 위험 → 정지
    try:
        b = make_brain(hub, clock, said)
        connect(b)
        arm = hub.arms["follower_a"]

        def bad_stop():
            arm.stopped = True
            arm.error = "버스 오류"
            return False

        arm.stop = bad_stop
        answer(b, clock)
        finish(b, hub)
        assert hub.estop and hub.stop_failed  # 모두 정지로 올림 · 실패 기록
        assert "멀티탭" in said[-1]
    finally:
        hub.close()


def test_failed_stop_on_the_first_of_two_arms_still_warns(tmp_path, clock, monkeypatch):
    """두 팔 접기: 앞 팔 (follower_1) 의 정지가 실패하고 뒤 팔은 끝나도 멀티탭 경고 (Codex 4차)."""
    said: list = []
    hub = two_arm_hub(tmp_path, "standby")
    real = sb.go_fold

    def fake(arm, arm_id, *a, **kw):
        if arm_id != "follower_1":
            return real(arm, arm_id, *a, **kw)
        time.sleep(0.3)  # 뒤 팔이 먼저 끝나게
        arm.stop = lambda: False
        arm.error = "버스 오류"
        t = time.time()
        obs = {"arm": arm_id, "reason": "위험", "stop_failed": "버스 오류"}
        return SkillResult("HOLD", "ESTOP", obs, t, t)

    monkeypatch.setattr(sb, "go_fold", fake)
    try:
        b = two_arm_brain(hub, clock, said)
        b.run_app(ac.AppCommand("connect_all"))
        clock.t += 0.5
        assert b.hear(br.Utterance("다 끝났어", "voice", started_at=clock.t)) == "fold"
        assert answer(b, clock) == "answer"
        finish(b, hub)
        assert hub.estop and hub.stop_failed
        assert "멀티탭" in said[-1], said
    finally:
        hub.close()


def test_f3_standing_piece_raises_path_floor():
    low_goal = (175.0, 317.5, 45.0)  # 바닥 조각(27.5) 위지만 세운 조각(52.5) 아래
    arm = MockJointArm(START_OUT, piece_grip=None)
    r = sb.go_standby(arm, "follower_1", low_goal, danger=lambda _a: lambda: "", obstacle_top_mm=50)
    assert r.failure_code == "OUT_OF_REACH" and "내려갑니다" in r.observations["reason"]
    assert arm.sent == []
    r = sb.go_standby(arm, "follower_1", low_goal, danger=lambda _a: lambda: "", obstacle_top_mm=0)
    assert r.status == "SUCCESS"


def test_f3_obstacle_top_from_world_state():
    ws = {"objects": [{"id": "a", "pose_mm": [1, 2, 12.5]}, {"id": "b", "pose_mm": [1, 2, 25]}]}
    assert sb.obstacle_top(ws) == 50.0
    assert sb.obstacle_top({"objects": [{"id": "c"}]}) == sb.STANDING_TOP_MM  # 높이 모름
    assert sb.obstacle_top({"objects": []}) == 0.0
    assert sb.obstacle_top(None) is None


def test_f3_brain_needs_world_state_and_uses_its_tallest_piece(tmp_path, clock, monkeypatch):
    said: list = []
    hub = make_hub(tmp_path)
    world = World()
    world.ws = None
    monkeypatch.setattr(br, "POSE_WORLD_WAIT_S", 0.3)
    try:
        b = make_brain(hub, clock, said, world=world)
        connect(b)
        answer(b, clock)
        assert not any("다시 보는 중" in x for x in said)
        finish(b, hub)  # 기다려도 안 보이면 움직이지 않는다
        assert not hub.busy() and said[-1] == "잠시 뒤 다시 요청해 주세요."
        seen = {}
        real = sb.go_standby
        monkeypatch.setattr(sb, "go_standby", lambda *a, **kw: seen.update(kw) or real(*a, **kw))
        world.ws = {"objects": [{"id": "t", "pose_mm": [300, 400, 25.0]}], "valid": True}
        b.offer_standby("follower_1")
        answer(b, clock)
        finish(b, hub)
        assert seen["obstacle_top_mm"] == 50.0
    finally:
        hub.close()


def test_pose_waits_for_a_fresh_world_state_then_moves(tmp_path, clock, monkeypatch):
    """12/08: "응" 때 작업대 결과가 낡았으면 바로 포기하지 않고 새 결과를 기다렸다가 움직인다."""
    said: list = []
    hub = make_hub(tmp_path)
    world = World()
    world.ws = None
    seen = {}
    real = sb.go_standby
    monkeypatch.setattr(sb, "go_standby", lambda *a, **kw: seen.update(kw) or real(*a, **kw))
    try:
        b = make_brain(hub, clock, said, world=world)
        connect(b)
        answer(b, clock)
        assert hub.busy() and not any("다시 보는 중" in x for x in said)
        time.sleep(0.5)
        assert "obstacle_top_mm" not in seen  # 아직 모르니 안 움직임
        world.ws = {"objects": [{"id": "t", "pose_mm": [300, 400, 25.0]}], "valid": True}
        finish(b, hub)
        assert seen["obstacle_top_mm"] == 50.0
        assert said[-1] == "다 했어요."
    finally:
        hub.close()


def test_pose_wait_stops_on_screen_stop(tmp_path, clock, monkeypatch):
    said: list = []
    hub = make_hub(tmp_path)
    world = World()
    world.ws = None
    called = []
    monkeypatch.setattr(sb, "go_standby", lambda *a, **kw: called.append(1))
    try:
        b = make_brain(hub, clock, said, world=world)
        connect(b)
        answer(b, clock)
        assert hub.busy()
        b.stop()
        world.ws = {"objects": [], "valid": True}
        finish(b, hub)
        assert called == [] and not hub.busy(), said
    finally:
        hub.close()


def test_d18_standby_button_moves_without_asking(tmp_path, clock):
    """confirm_commands: false — 사람이 누른 [준비 자세로] 는 묻지 않고 바로 (D-18)."""
    said: list = []
    hub = make_hub(tmp_path)
    try:
        b = br.Brain(
            hub,
            World().parts(),
            config=cv.from_dict(
                {"standby": {"follower_1": list(GOAL_1)}, "confirm_commands": False}
            ),
            speak=said.append,
            clock=clock,
            spawn=lambda fn: fn(),
        )
        b.eyes([], t=clock.t)
        connect(b)
        b.question = None  # 연결 때 로봇이 먼저 한 제안(묻기)은 그대로 — 여기선 버튼만 본다
        r = b.offer_standby("follower_1")
        assert r["ok"] and b.question is None and hub.busy()
        finish(b, hub)
        assert said[-1] == "다 했어요."
    finally:
        hub.close()


def test_d18_standby_button_reports_a_blocked_start(tmp_path, clock):
    """D-18 바로 실행이 막히면 (손 감지가 안 돎 등) 버튼 결과도 ok 가 아니다 (Codex C12)."""
    said: list = []
    hub = make_hub(tmp_path)
    try:
        b = br.Brain(
            hub,
            World().parts(),
            config=cv.from_dict(
                {"standby": {"follower_1": list(GOAL_1)}, "confirm_commands": False}
            ),
            speak=said.append,
            clock=clock,
            spawn=lambda fn: fn(),
        )
        b.eyes([], t=clock.t)
        connect(b)
        b.question = None
        clock.t += 60  # 손 감지가 오래 안 돎 → 시작하지 않는다
        r = b.offer_standby("follower_1")
        assert not r["ok"] and not hub.busy()
        assert "못 움직여요" in said[-1]
    finally:
        hub.close()


class LazyArm(MockJointArm):
    """명령은 SUCCESS 인데 실제로는 안 움직인 팔 (토크 꺼짐 등)."""

    def move_joints(self, target, speed_pct=20, should_stop=None):
        self.sent.append(list(target))
        return "SUCCESS"


def test_f4_success_needs_arrival():
    arm = LazyArm(START_OUT, piece_grip=None)
    r = sb.go_standby(arm, "follower_1", GOAL_1, danger=lambda _a: lambda: "", obstacle_top_mm=0)
    assert (r.status, r.failure_code) == ("HOLD", "STATE_INVALID")
    assert "떨어져" in r.observations["reason"]


def test_f5_connect_all_with_a_failed_camera_still_offers(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path, cameras={"top": "usb:99"}, cam_fail=True)
    try:
        b = make_brain(hub, clock, said)
        r = b.run_app(ac.AppCommand("connect_all"))
        assert r.ok is False  # 카메라 하나 실패
        assert b.question is not None and b.question["standby"] == ("follower_1",)
    finally:
        hub.close()


def test_f2_failed_move_with_failed_stop_warns_multitap(tmp_path, clock):
    # 통신 오류로 move_joints 가 FAILED + 정지 재시도도 실패 → 이동 결과와 상관없이 멀티탭 경고
    said: list = []
    hub = make_hub(tmp_path)
    try:
        b = make_brain(hub, clock, said)
        connect(b)
        arm = hub.arms["follower_a"]
        arm.fail_next("move_joints")

        def bad_stop():
            arm.stopped = True
            arm.error = "버스 오류"
            return False

        arm.stop = bad_stop
        answer(b, clock)
        finish(b, hub)
        assert hub.estop and hub.stop_failed
        assert "멀티탭" in said[-1]
    finally:
        hub.close()


# ---------------- 통합 브랜치와 함께 (② 보정 적용 중 동작 막기 · ① 쓴 조각 기록) ----------------
def test_calibration_hold_blocks_standby_and_standby_blocks_calibration(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path, step_s=0.01)
    try:
        b = make_brain(hub, clock, said)
        connect(b)
        with hub.hold_motion("카메라 보정을 바꾸는 중입니다") as free:
            assert free
            answer(b, clock)  # 보정 적용 중 "응" → 시작하지 않고 끝남 (교착 없음)
            assert not hub.busy() and hub.arms["follower_a"].read_joints() == START_OUT
        assert hub.motion_hold is None
        b.offer_standby("follower_1")
        answer(b, clock)
        assert hub.busy()
        with hub.hold_motion("카메라 보정을 바꾸는 중입니다") as free:
            assert not free  # 대기 이동 중에는 보정을 적용하지 않음
        finish(b, hub)
        assert hub.motion_hold is None and said[-1] == "다 했어요."
    finally:
        hub.close()


def test_standby_move_does_not_touch_used_pieces(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path)
    try:
        b = make_brain(hub, clock, said)
        b.used = [{"piece": "T", "object_id": "T", "via": "H1", "at": 1.0}]
        connect(b)
        answer(b, clock)
        finish(b, hub)
        assert said[-1] == "다 했어요."
        assert b.used_pieces() == ["T"] and b.snapshot()["used"][0]["piece"] == "T"
        assert b.snapshot()["standby"]["follower_1"] == GOAL_1
    finally:
        hub.close()


# ---------------- 접힌 자세에서 출발 (12/08) ----------------
# 마커가 다 보이게 팔을 받침 가까이 접어 둔 자세. 손끝 (161, 470, 80) — 받침 축에서 약 112mm,
# 복귀 범위(y <= 415) 밖이지만 로봇 뒤쪽.
FOLDED_1 = [-83.6, -88.8, 63.9, 82.9, 0.0, 40.0]


def test_folded_start_is_recognised_and_can_start():
    assert sb.folded(tip1, FOLDED_1, "follower_1")
    assert not sb.can_start(tip1, FOLDED_1, ENV_1)  # 예전 기준으로는 못 감
    assert sb.can_start(tip1, FOLDED_1, ENV_1, "follower_1")
    # 사람 구역 위 (ZERO) 는 접힌 자세가 아니라 여전히 못 감
    assert not sb.folded(tip1, ZERO, "follower_1")
    assert not sb.can_start(tip1, ZERO, ENV_1, "follower_1")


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


def test_connect_with_folded_arm_does_not_ask(tmp_path, clock):
    """12/09 (R3): 접힌 자세도 준비된 자세다. 연결해도 "준비 자세로 옮길까요?" 를 묻지 않고,
    시키면 그 일의 첫 걸음으로 편다 (tests/test_ready_unfold.py). 설정 탭 [준비 자세로] 는 그대로.
    """
    said: list = []
    hub = make_hub(tmp_path, joints=FOLDED_1)
    try:
        b = make_brain(hub, clock, said)
        assert connect(b).ok
        assert b.question is None and not hub.busy()
        assert not any("옮길까요" in s for s in said)
        r = b.offer_standby("follower_1")  # 사람이 버튼으로 부르면 지금처럼 묻고 편다
        assert r["ok"] and b.question["standby"] == ("follower_1",)
        assert answer(b, clock) == "answer"
        finish(b, hub)
        np.testing.assert_allclose(arm_tip(hub), GOAL_1, atol=1.5)
    finally:
        hub.close()


# ---------------- 접힌 자세로 접기 (config fold, 12/08) ----------------
# 낮게 접힌 자세 (손끝 약 (161, 470, 30)) — 비스듬히 가면 매트 가장자리를 낮게 지나므로
# 받침 위로 들어 올린 뒤 내려가야 한다.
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


def test_fold_config_loads_and_refuses_bad_values():
    c = cv.from_dict({"fold": {"follower_1": FOLD_LOW_1}})
    assert c.fold_joints("follower_1") == tuple(FOLD_LOW_1)
    assert c.fold_joints("follower_2") is None
    with pytest.raises(ValueError, match="관절 5개"):
        cv.from_dict({"fold": {"follower_1": [0, 0, 0, 0]}})
    with pytest.raises(ValueError, match="fold.follower_1"):
        cv.from_dict({"fold": {"follower_1": [0, 0, 0, 0, 999]}})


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


def test_zoned_tip_raises_only_behind_the_mat():
    gt = sb.zoned_tip(tip1, sb.base_zone("follower_1", ENV_1), need=55.0, low=25.0)
    on_mat, behind = standby_q1(), FOLD_LOW_1
    assert gt(on_mat)[2] == pytest.approx(tip1(on_mat)[2])
    assert gt(behind)[2] == pytest.approx(tip1(behind)[2] + 30.0)


def test_fold_target_must_be_near_the_base():
    with pytest.raises(ValueError, match="받침 가까이"):
        sb.plan_fold(tip1, START_OUT, standby_q1()[:5], env=ENV_1, arm_id="follower_1")


def test_fold_from_human_zone_is_refused_without_moving():
    arm = MockJointArm(ZERO, piece_grip=None)
    r = sb.go_fold(arm, "follower_1", FOLD_LOW_1, danger=lambda _a: lambda: "")
    assert (r.status, r.failure_code) == ("FAILED", "OUT_OF_REACH") and arm.sent == []


def fold_brain(hub, clock, said, fold=True):
    cfg = {"standby": {"follower_1": list(GOAL_1)}}
    if fold:
        cfg["fold"] = {"follower_1": FOLD_LOW_1}
    b = br.Brain(
        hub,
        World().parts(),
        config=cv.from_dict(cfg),
        speak=said.append,
        clock=clock,
        spawn=lambda fn: fn(),
    )
    b.eyes([], t=clock.t)
    return b


def test_fold_words_ask_then_yes_folds(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    try:
        b = fold_brain(hub, clock, said)
        assert connect(b).ok and b.question is None  # 대기 자세라 묻지 않음
        clock.t += 0.5
        assert b.hear(br.Utterance("팔 접어 줘", "voice", started_at=clock.t)) == "fold"
        q = b.question
        assert q is not None and q["fold"] == ("follower_1",) and "접을까요" in q["prompt"]
        assert not hub.busy()  # "응" 전에는 안 움직임
        assert answer(b, clock) == "answer"
        finish(b, hub)
        np.testing.assert_allclose(arm_tip(hub), tip1(FOLD_LOW_1), atol=1.5)
        assert said[-1] == "다 했어요."
        # 이미 접힌 팔은 다시 묻지 않는다
        clock.t += 0.5
        b.hear(br.Utterance("다 끝났어", "voice", started_at=clock.t))
        assert b.question is None and "이미 접힌 자세" in said[-1]
    finally:
        hub.close()


def test_without_fold_value_it_says_so_and_stays(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    try:
        b = fold_brain(hub, clock, said, fold=False)
        assert connect(b).ok
        clock.t += 0.5
        assert b.hear(br.Utterance("팔 접어 줘", "voice", started_at=clock.t)) == "fold"
        assert b.question is None and not hub.busy() and "정해지지 않았어요" in said[-1]
    finally:
        hub.close()


def test_standby_note_on_folded_arm_shows_fold_line(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path, joints=[*FOLD_LOW_1, 40.0])
    try:
        b = fold_brain(hub, clock, said, fold=False)
        assert connect(b).ok
        r = b.standby_note("follower_1")
        assert r["ok"] and "fold" in r["msg"] and r["fold_line"].startswith("follower_1: [")
        joints = [float(v) for v in r["fold_line"].split("[", 1)[1].rstrip("]").split(",")]
        assert cv.from_dict({"fold": {"follower_1": joints}})
        assert r["line"].count(",") == 2  # 대기 자세 값 (x, y, z) 도 그대로 준다 (F6)
    finally:
        hub.close()


# ---------------- Codex 12/08 리뷰 (접기) ----------------
def test_real_folded_tips_count_as_folded():
    # 12/08 실측 접힌 손끝: 팔 1 (237, 473, 90) · 팔 2 (336, 480, 94)
    for arm_id, xyz in (("follower_1", (236.6, 472.6, 89.8)), ("follower_2", (336.2, 480.3, 93.7))):
        k = pk.real_kinematics(arm_id)
        q = [*motion.reach_pose(k.tip, [0.0] * 6, xyz)[:5], 40.0]
        assert sb.folded(k.tip, q, arm_id)
        assert sb.can_start(k.tip, q, sb.envelope(arm_id), arm_id)


def test_f1_invalid_world_state_is_unknown_height():
    assert sb.obstacle_top({"valid": False, "objects": []}) is None
    assert sb.obstacle_top({"valid": True, "objects": []}) == 0.0


def test_f2_low_path_only_behind_the_mat_near_the_base():
    env2 = sb.envelope("follower_2")
    zone = sb.base_zone("follower_2", env2)
    assert not zone(555.0, 395.0)  # 매트 위 마커 자리 — 매트 기준 그대로
    assert zone(480.0, 470.0)  # 받침 가까이 · 매트 뒤
    assert not zone(300.0, 470.0) or math.hypot(300 - 530, 470 - 483.4) <= sb.FOLD_RADIUS_MM


def test_f3_fold_target_below_absolute_floor_is_refused():
    k = pk.real_kinematics("follower_1")
    low = motion.reach_pose(k.tip, [0.0] * 6, (161.0, 470.0, 0.0))[:5]
    with pytest.raises(ValueError, match="최저"):
        sb.plan_fold(tip1, standby_q1(), low, env=ENV_1, arm_id="follower_1")


def test_f4_low_start_on_the_mat_lifts_in_place_first():
    start = [*motion.reach_pose(tip1, INSIDE_1, (150.0, 300.0, 35.0))[:5], 40.0]
    plan = sb.plan_fold(
        tip1, start, FOLD_LOW_1, env=ENV_1, arm_id="follower_1", obstacle_top_mm=50.0
    )
    need = sb.path_floor(50.0)
    first = plan.steps[0]
    p = tip1(first.joints)
    assert abs(p[0] - 150) < 2 and abs(p[1] - 300) < 2 and p[2] >= need  # 그 자리에서 위로
    assert not any(s.guard_floor_rel for s in plan.steps)  # 들기도 고정 바닥 (2차)
    assert first.guard_floor_mm < need and all(s.guard_floor_mm == need for s in plan.steps[1:])
    q0 = first.joints
    for st in plan.steps[1:]:  # 그다음 매트 위 길은 기준 그대로
        for pt in motion.path_tips(tip1, q0, st.joints):
            if motion.inside(ENV_1, pt[0], pt[1], motion.AREA_MARGIN_MM):
                assert pt[2] >= need - 1e-6
        q0 = st.joints


def test_f5_fold_is_judged_by_joints_not_just_tip():
    goal = FOLD_LOW_1
    rolled = [*goal[:4], goal[4] + 120.0]
    assert sb.at_joints(goal, goal)
    assert not sb.at_joints(rolled, goal)


# ---------------- 접힌 자세를 손끝 좌표로 (12/08 실측값) ----------------
def test_repo_fold_values_load_and_fold_from_standby():
    c = cv.load()
    for arm_id in ("follower_1", "follower_2"):
        fold = c.fold_joints(arm_id)
        if fold is None:
            continue
        goal = c.standby_mm(arm_id)
        k = pk.real_kinematics(arm_id)
        sq = [*motion.reach_pose(k.tip, [0.0] * 6, goal)[:5], 40.0]
        arm = MockJointArm(sq, piece_grip=None)
        r = sb.go_fold(
            arm, arm_id, fold, kinematics=lambda _a, k=k: k, danger=lambda _a: lambda: ""
        )
        assert r.status == "SUCCESS", r.observations
        if len(fold) == 3:
            np.testing.assert_allclose(k.tip(arm.joints)[:3], fold, atol=1.5)
            assert sb.at_fold(k.tip, arm.joints, fold)
        # 다시 일어나기
        r = sb.go_standby(
            arm, arm_id, goal, kinematics=lambda _a, k=k: k, danger=lambda _a: lambda: ""
        )
        assert r.status == "SUCCESS", r.observations


def test_fold_config_accepts_tip_xyz():
    c = cv.from_dict({"fold": {"follower_1": [236.6, 472.6, 89.8]}})
    assert c.fold_joints("follower_1") == (236.6, 472.6, 89.8)
    with pytest.raises(ValueError, match="손끝"):
        cv.from_dict({"fold": {"follower_1": [1, 2, 3, 4]}})


def test_fold_words_with_tip_config_refuse_to_fold(tmp_path, clock):
    """손끝 값 접힌 자세로는 앱이 안 접는다 — 가르친 모양과 달라 카메라 거치대에 부딪힘 (12/09)."""
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    try:
        b = br.Brain(
            hub,
            World().parts(),
            config=cv.from_dict(
                {
                    "standby": {"follower_1": list(GOAL_1)},
                    "fold": {"follower_1": [236.6, 472.6, 89.8]},
                }
            ),
            speak=said.append,
            clock=clock,
            spawn=lambda fn: fn(),
        )
        b.eyes([], t=clock.t)
        assert connect(b).ok
        clock.t += 0.5
        before = arm_tip(hub)
        assert b.hear(br.Utterance("다 끝났어", "voice", started_at=clock.t)) == "fold"
        assert b.question is None  # 묻지도 않는다
        assert any("손끝 값이라" in t and "관절값 5개" in t for t in said), said
        np.testing.assert_allclose(arm_tip(hub), before, atol=0.1)  # 안 움직임
        # 관절 5개로 정한 접힌 자세면 묻고 접는다 (손목까지 그 값)
        r = br.Brain(
            hub,
            World().parts(),
            config=cv.from_dict(
                {"standby": {"follower_1": list(GOAL_1)}, "fold": {"follower_1": FOLD_LOW_1}}
            ),
            speak=said.append,
            clock=clock,
            spawn=lambda fn: fn(),
        )
        assert r.offer_fold()["ok"] and r.question is not None
    finally:
        hub.close()


# ---------------- Codex 12/08 2차 리뷰 ----------------
class SlipArm(MockJointArm):
    """첫 명령 뒤 실제 자세가 계획과 다르게 (옆으로 밀림 · 안 움직임) 되는 팔."""

    def __init__(self, joints, after_first):
        super().__init__(joints, piece_grip=None)
        self.after_first = after_first

    def move_joints(self, target, *a, **kw):
        r = super().move_joints(target, *a, **kw)
        if len(self.sent) == 1 and self.after_first is not None:
            self.joints = list(self.after_first)
        return r


def test_r2_f4_lift_that_drifts_sideways_is_stopped_before_moving():
    start = [*motion.reach_pose(tip1, INSIDE_1, (150.0, 300.0, 35.0))[:5], 40.0]
    plan = sb.plan_fold(tip1, start, FOLD_LOW_1, env=ENV_1, arm_id="follower_1", obstacle_top_mm=50)
    first = plan.steps[0]
    guard = motion.step_guard(tip1, AREA_1)
    # 실제 출발점이 계획보다 25mm 옆이면 들어 올리는 걸음을 막는다
    moved = [*motion.reach_pose(tip1, start, (175.0, 300.0, 35.0))[:5], 40.0]
    bad = guard(moved, first.joints, None, first.guard_area, first.guard_floor_mm, first.guard_tip,
                floor_rel=first.guard_floor_rel)  # fmt: skip
    assert bad
    assert not guard(start, first.joints, None, first.guard_area, first.guard_floor_mm,
                     first.guard_tip, floor_rel=first.guard_floor_rel)  # fmt: skip


def test_r2_new2_lift_that_did_not_happen_keeps_the_mat_floor():
    # 접힌 자리에서 들어 올리기가 안 됐는데 다음 걸음이 매트 위를 낮게 지나면 막는다
    plan = sb.plan_standby(
        tip1, [*FOLD_LOW_1, 40.0], GOAL_1, AREA_1, env=ENV_1, obstacle_top_mm=50.0,
        arm_id="follower_1",
    )  # fmt: skip
    assert len(plan.steps) == 2
    assert not any(st.guard_floor_rel for st in plan.steps)  # 들기도 고정 바닥 (3차)
    arm = SlipArm([*FOLD_LOW_1, 40.0], after_first=[*FOLD_LOW_1, 40.0])  # 들기가 안 됨
    r = sb.go_standby(arm, "follower_1", GOAL_1, danger=lambda _a: lambda: "", obstacle_top_mm=50)
    assert r.status != "SUCCESS" and len(arm.sent) == 1  # 둘째 걸음은 안 보냄


# ---------------- 두 팔 같이 (12/08) ----------------
FOLD_TIPS = {"follower_1": (236.6, 472.6, 89.8), "follower_2": (336.2, 480.3, 93.7)}
GOALS = {"follower_1": (107.2, 313.8, 83.8), "follower_2": (497.3, 305.7, 82.6)}


def two_arm_hub(tmp_path, where, step_s=0.0, arm_cls=MockSO101Arm):
    """팔 1 · 팔 2 가짜 연결. where: 'fold' | 'standby' — 시작 자세."""

    def joints_for(arm_id):
        k = pk.real_kinematics(arm_id)
        xyz = FOLD_TIPS[arm_id] if where == "fold" else GOALS[arm_id]
        return [*motion.reach_pose(k.tip, [0.0] * 6, xyz)[:5], 40.0]

    ports = {"P1": "follower_1", "P2": "follower_2"}
    return hb.Hub(
        arm_factory=lambda port, role, arm_id: arm_cls(
            port,
            role,
            arm_id,
            joints=joints_for(ports[port]) if role == "follower" else None,
            step_s=step_s,
        ),
        cam_factory=lambda src: MockCamera(),
        find_ports=lambda: [rb.PortInfo("P1", "가짜"), rb.PortInfo("P2", "가짜")],
        devices={
            "robots": {
                "follower_a": {"port": "P1", "id": "follower_1"},
                "follower_b": {"port": "P2", "id": "follower_2"},
            },
            "cameras": {},
        },
        names_path=tmp_path / "names.yaml",
        pairs_path=tmp_path / "pairs.yaml",
        arm_hz=100.0,
        temp_s=0.05,
    )


def fold_joints_for(arm_id):
    """FOLD_TIPS 손끝으로 가는 관절 5개 — 앱은 관절 5개로 정한 접힌 자세로만 접는다 (12/09)."""
    k = pk.real_kinematics(arm_id)
    return [round(float(v), 3) for v in motion.reach_pose(k.tip, [0.0] * 6, FOLD_TIPS[arm_id])[:5]]


def two_arm_brain(hub, clock, said):
    cfg = {
        "standby": {a: list(v) for a, v in GOALS.items()},
        "fold": {a: fold_joints_for(a) for a in FOLD_TIPS},
    }
    b = br.Brain(
        hub,
        World().parts(),
        config=cv.from_dict(cfg),
        speak=said.append,
        clock=clock,
        spawn=lambda fn: fn(),
    )
    b.eyes([], t=clock.t)
    return b


def tips(hub):
    return {
        a: pk.real_kinematics(a).tip(hub.arms[s].read_joints())[:3]
        for s, a in (("follower_a", "follower_1"), ("follower_b", "follower_2"))
    }


def test_two_folded_arms_stand_up_together_with_one_question(tmp_path, clock):
    said: list = []
    hub = two_arm_hub(tmp_path, "fold", step_s=0.002)
    try:
        b = two_arm_brain(hub, clock, said)
        b.run_app(ac.AppCommand("connect_arm", target="follower_a"))
        b.question = None  # 팔 하나씩 연결하며 나온 질문은 버리고, 둘 다 연결된 뒤 다시 묻게
        b.run_app(ac.AppCommand("connect_arm", target="follower_b"))
        b.question = None
        b._offer_standby_outside()
        q = b.question
        assert q["standby"] == ("follower_1", "follower_2") and "같이" in q["prompt"]
        assert answer(b, clock) == "answer"
        finish(b, hub)
        for a, p in tips(hub).items():
            np.testing.assert_allclose(p, GOALS[a], atol=1.5)
        assert said[-1] == "다 했어요."
    finally:
        hub.close()


def test_two_arms_fold_together_in_parallel(tmp_path, clock, monkeypatch):
    said: list = []
    hub = two_arm_hub(tmp_path, "standby")
    live, peak = [0], [0]
    real = sb.go_fold

    def spy(*a, **kw):
        live[0] += 1
        peak[0] = max(peak[0], live[0])
        time.sleep(0.1)  # 두 팔이 겹쳐 도는지 보려고
        try:
            return real(*a, **kw)
        finally:
            live[0] -= 1

    monkeypatch.setattr(sb, "go_fold", spy)
    try:
        b = two_arm_brain(hub, clock, said)
        b.run_app(ac.AppCommand("connect_all"))
        clock.t += 0.5
        assert b.hear(br.Utterance("다 끝났어", "voice", started_at=clock.t)) == "fold"
        assert b.question["fold"] == ("follower_1", "follower_2") and "같이" in b.question["prompt"]
        assert answer(b, clock) == "answer"
        finish(b, hub)
        assert peak[0] == 2  # 두 팔이 동시에 움직였다
        for a, p in tips(hub).items():
            np.testing.assert_allclose(p, FOLD_TIPS[a], atol=1.5)
    finally:
        hub.close()


def test_if_one_arm_cannot_go_neither_arm_moves(tmp_path, clock, monkeypatch):
    said: list = []
    hub = two_arm_hub(tmp_path, "standby")
    real = sb.plan_for

    def blocked(kind, arm, a, *x, **kw):
        if a == "follower_2":
            raise ValueError("막힘")
        return real(kind, arm, a, *x, **kw)

    monkeypatch.setattr(sb, "plan_for", blocked)
    try:
        b = two_arm_brain(hub, clock, said)
        b.run_app(ac.AppCommand("connect_all"))
        before = tips(hub)
        clock.t += 0.5
        b.hear(br.Utterance("다 끝났어", "voice", started_at=clock.t))
        answer(b, clock)
        finish(b, hub)
        after = tips(hub)
        for a in before:
            np.testing.assert_allclose(after[a], before[a], atol=0.5)  # 팔 1 도 안 움직임
    finally:
        hub.close()


def test_one_arm_stopping_stops_the_other():
    # 같이 움직일 때 다른 팔이 멈추면 danger 가 이유를 돌려주고, 이 팔도 그 자리에서 멈춘다
    arm = MockJointArm([*FOLD_LOW_1, 40.0], piece_grip=None)
    r = sb.go_standby(
        arm, "follower_1", GOAL_1, danger=lambda _a: lambda: "다른 팔이 멈춰서 같이 멈췄어요"
    )
    assert r.status == "HOLD" and r.failure_code == "ESTOP"


# ---------------- Codex 12/08 3차 리뷰 ----------------
def test_r3_f4_lift_corridor_holds_from_the_actual_start():
    # 실제 출발점이 계획 자리에서 9mm (반지름 8mm 밖) 밀려 있으면 들어 올리기를 막는다
    start = [*motion.reach_pose(tip1, INSIDE_1, (150.0, 300.0, 35.0))[:5], 40.0]
    plan = sb.plan_fold(tip1, start, FOLD_LOW_1, env=ENV_1, arm_id="follower_1", obstacle_top_mm=50)
    first = plan.steps[0]
    guard = motion.step_guard(tip1, AREA_1)
    moved = [*motion.reach_pose(tip1, start, (159.0, 300.0, 35.0))[:5], 40.0]
    args = (first.guard_area, first.guard_floor_mm, first.guard_tip)
    assert guard(moved, first.joints, None, *args)
    near = [*motion.reach_pose(tip1, start, (153.0, 300.0, 35.0))[:5], 40.0]
    assert not guard(near, first.joints, None, *args)  # 3mm 는 읽기 흔들림 — 통과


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


# ---------------- 손목 돌림 (config wrist_roll, 12/08) ----------------
# 12/08 실물: T 조각을 놓을 때 90° 돌린 손목이 대기 자세에서도 남았다.
ROLLED_OUT = [*START_OUT[:4], START_OUT[4] + 90.0, 40.0]  # 손목만 90° 돈 범위 밖 자세


def test_roll_none_keeps_the_wrist_as_before():
    arm = MockJointArm(ROLLED_OUT, piece_grip=None)
    r = sb.go_standby(arm, "follower_1", GOAL_1, danger=lambda _a: lambda: "", obstacle_top_mm=0)
    assert r.status == "SUCCESS", r.observations
    assert arm.joints[4] == pytest.approx(ROLLED_OUT[4])  # 예전처럼 손목 그대로


def test_standby_with_roll_turns_the_wrist_back():
    arm = MockJointArm(ROLLED_OUT, piece_grip=None)
    r = sb.go_standby(
        arm, "follower_1", GOAL_1, danger=lambda _a: lambda: "", obstacle_top_mm=0, roll=0.0
    )
    assert r.status == "SUCCESS", r.observations
    assert len(arm.sent) == 1 and arm.sent[0][4] == pytest.approx(0.0)
    assert arm.joints[4] == pytest.approx(0.0, abs=0.5)
    np.testing.assert_allclose(tip1(arm.joints), GOAL_1, atol=1.5)  # 손끝은 다시 맞춘다
    assert "손목 146° → 0°" in r.observations["notes"][0]


def test_standby_roll_step_keeps_the_same_path_checks(monkeypatch):
    seen = []
    real = motion.path_tips

    def spy(tip, a, b, *args, **kw):
        seen.append((list(a), list(b)))
        return real(tip, a, b, *args, **kw)

    monkeypatch.setattr(motion, "path_tips", spy)
    plan = sb.plan_standby(tip1, ROLLED_OUT, GOAL_1, AREA_1, env=ENV_1, roll=0.0)
    assert plan.steps[0].joints[4] == pytest.approx(0.0)
    # 손목을 돌리는 걸음이 길 검사(path_tips → area · floor) 를 거쳤다
    assert any(a[4] == ROLLED_OUT[4] and b[4] == pytest.approx(0.0) for a, b in seen)
    assert plan.steps[0].guard_area == ENV_1 and plan.steps[0].guard_floor_mm == sb.path_floor(
        sb.STANDING_TOP_MM
    )


def test_standby_roll_outside_joint_range_fails_without_moving():
    arm = MockJointArm(ROLLED_OUT, piece_grip=None)
    k = pk.real_kinematics("follower_1")  # 팔 1 손목은 -70° 까지 (케이블)
    r = sb.go_standby(arm, "follower_1", GOAL_1, danger=lambda _a: lambda: "", roll=-90.0)
    assert (r.status, r.failure_code) == ("FAILED", "OUT_OF_REACH") and arm.sent == []
    assert "관절 5 범위" in r.observations["reason"] and k.limits[0][4] == -70.0


class StuckWristArm(MockJointArm):
    """손끝은 가는데 손목(관절 5)은 안 돈 팔."""

    def move_joints(self, target, *a, **kw):
        keep = self.joints[4]
        r = super().move_joints(target, *a, **kw)
        self.joints = [*self.joints[:4], keep, self.joints[5]]
        return r


def test_standby_arrival_with_wrong_roll_is_hold():
    arm = StuckWristArm([*START_OUT[:4], 0.0, 40.0], piece_grip=None)
    # 손목 0° → 설정 20°: 손끝은 거의 같지만 손목이 안 돌았다
    r = sb.go_standby(
        arm, "follower_1", GOAL_1, danger=lambda _a: lambda: "", obstacle_top_mm=0, roll=20.0
    )
    assert (r.status, r.failure_code) == ("HOLD", "STATE_INVALID"), r.observations
    assert "손목 돌림" in r.observations["reason"] and r.observations["arrived_roll_deg"] == 0.0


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


def test_dry_run_passes_roll():
    arm = MockJointArm(ROLLED_OUT, piece_grip=None)
    why = sb.dry_run("standby", arm, "follower_1", GOAL_1, obstacle_top_mm=0, roll=-90.0)
    assert why and "관절 5 범위" in why
    assert sb.dry_run("standby", arm, "follower_1", GOAL_1, obstacle_top_mm=0, roll=0.0) is None


def roll_brain(hub, clock, said, roll, fold=None):
    cfg = {"standby": {"follower_1": list(GOAL_1)}, "wrist_roll": {"follower_1": roll}}
    if fold is not None:
        cfg["fold"] = {"follower_1": list(fold)}
    b = br.Brain(
        hub,
        World().parts(),
        config=cv.from_dict(cfg),
        speak=said.append,
        clock=clock,
        spawn=lambda fn: fn(),
    )
    b.eyes([], t=clock.t)
    return b


def test_brain_standby_uses_config_roll(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path, joints=ROLLED_OUT)
    try:
        b = roll_brain(hub, clock, said, 0.0)
        assert connect(b).ok
        assert b.question is not None and b.question.get("standby")
        assert answer(b, clock) == "answer"
        finish(b, hub)
        q = hub.arms["follower_a"].read_joints()
        assert q[4] == pytest.approx(0.0, abs=1.0)
        np.testing.assert_allclose(arm_tip(hub), GOAL_1, atol=2.0)
    finally:
        hub.close()


def test_brain_fold_arms_refolds_a_turned_wrist(tmp_path, clock):
    said: list = []
    turned = [*FOLD_LOW_1[:4], FOLD_LOW_1[4] + 90.0, 40.0]
    hub = make_hub(tmp_path, joints=turned)
    try:
        b = roll_brain(hub, clock, said, FOLD_LOW_1[4], fold=tip_fold_1())
        assert connect(b).ok
        assert b._fold_arms() == ["follower_1"]  # 손끝은 접힌 자리지만 손목이 돌아 있음
    finally:
        hub.close()
    hub = make_hub(tmp_path, joints=[*FOLD_LOW_1, 40.0])
    try:
        b = roll_brain(hub, clock, said, FOLD_LOW_1[4], fold=tip_fold_1())
        assert connect(b).ok
        # 집게가 빈지 모르면 (앱을 막 켬) 집게는 보지 않는다 — 손목 · 손끝이 맞으면 접힘
        assert b._fold_arms() == []
        hub.arms["follower_a"].grip_state = motion.GRIP_EMPTY  # 놓기를 확인한 빈 집게
        assert b._fold_arms() == ["follower_1"]  # 손목은 맞지만 빈 집게가 열려 있음 (12/09)
    finally:
        hub.close()
    hub = make_hub(tmp_path, joints=[*FOLD_LOW_1, 5.0])
    try:
        b = roll_brain(hub, clock, said, FOLD_LOW_1[4], fold=tip_fold_1())
        assert connect(b).ok
        assert b._fold_arms() == []  # 손목 · 집게까지 맞음 → 이미 접힘
    finally:
        hub.close()


def test_standby_note_shows_wrist_roll_line(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path, joints=ROLLED_OUT)
    try:
        b = make_brain(hub, clock, said, standby=None)
        assert connect(b).ok
        r = b.standby_note("follower_1")
        assert r["ok"] and r["roll_line"] == f"follower_1: {round(ROLLED_OUT[4], 1)}"
        assert "wrist_roll" in r["msg"]
        roll = float(r["roll_line"].split(":", 1)[1])
        assert cv.from_dict({"wrist_roll": {"follower_1": roll}}).roll_deg("follower_1") == roll
    finally:
        hub.close()


# ---------------- 놓은 뒤 쉬는 자리에도 손목 돌림 (12/08) ----------------
def _park_guard():
    return {"guard_area": ENV_1, "guard_floor_mm": 0.0}


def test_park_pose_with_roll_turns_the_wrist_and_keeps_the_tip():
    seed = [*START_OUT[:4], 90.0]
    q = motion.park_pose(tip1, seed, seed, GOAL_1, AREA_1, _park_guard(), roll=0.0)
    assert q[4] == pytest.approx(0.0)
    np.testing.assert_allclose(tip1(q), GOAL_1, atol=1.5)
    # roll 없음: 예전처럼 seed 의 손목 그대로
    q = motion.park_pose(tip1, seed, seed, GOAL_1, AREA_1, _park_guard())
    assert q[4] == pytest.approx(90.0)


def test_park_pose_roll_outside_joint_range_is_refused():
    seed = [*START_OUT[:4], 90.0]
    lim = motion.joint_limits("follower_1")  # 팔 1 손목은 -70° 까지
    with pytest.raises(ValueError, match="관절 5 범위"):
        motion.park_pose(tip1, seed, seed, GOAL_1, AREA_1, _park_guard(), lim, roll=-90.0)


def test_park_pose_roll_step_is_path_checked():
    # 손목을 돌리는 걸음의 중간 (관절 5 가 30~60°) 에서만 손끝이 바닥 아래로 가는 가짜 손끝:
    # 양 끝 (90° · 0°) 과 돌리지 않는 길은 통과하고, 돌리는 길은 중간에서 거절돼야 한다
    def bump(q):
        p = np.array(tip1(q), dtype=float)
        if 30.0 < float(q[4]) < 60.0:
            p[2] -= 300.0
        return p

    seed = [*START_OUT[:4], 90.0]
    guard = {"guard_area": ENV_1, "guard_floor_mm": 0.0}
    q = motion.park_pose(bump, seed, seed, GOAL_1, AREA_1, guard)  # 돌리지 않음: 통과
    assert q[4] == pytest.approx(90.0)
    at_zero = [*seed[:4], 0.0]
    assert bump(seed)[2] > 0 and bump(at_zero)[2] > 0  # 양 끝은 바닥 위
    with pytest.raises(ValueError, match="내려갑니다"):
        motion.park_pose(bump, seed, seed, GOAL_1, AREA_1, guard, roll=0.0)


def test_park_pose_roll_without_limits_fake_ik():
    seed = [*START_OUT[:4], 90.0]
    q = motion.park_pose(tip1, seed, seed, GOAL_1, AREA_1, _park_guard(), None, roll=0.0)
    assert q[4] == pytest.approx(0.0)
    with pytest.raises(ValueError, match="숫자"):
        motion.park_pose(tip1, seed, seed, GOAL_1, AREA_1, _park_guard(), None, roll=math.nan)


def test_note_park_roll_records_wrist_off():
    obs: dict = {}
    pk._note_park_roll(MockJointArm([*START_OUT[:4], 3.0, 40.0], piece_grip=None), 0.0, obs)
    assert obs == {"park_roll_deg": 3.0}  # 기준 안
    obs = {}
    pk._note_park_roll(MockJointArm([*START_OUT[:4], 90.0, 40.0], piece_grip=None), 0.0, obs)
    assert obs["park_roll_deg"] == 90.0 and "쉬는 자리 손목 90도" in obs["park_roll_off"]


@pytest.mark.slow
def test_taught_plan_parks_with_wrist_roll_real_kinematics():
    """실제 팔 1 계산 · H1 가르친 자세: 놓은 뒤 쉬는 자리에서 손목이 park_roll 이다."""
    kin = pk.real_kinematics("follower_1")
    taught = pk.load_handover_poses()["H1"]["follower_1"]
    h1 = ((35.0, 85.0), (105.0, 155.0))  # config/slots_soma.yaml H1 (60, 130) ± 25

    def plan(roll):
        return motion.plan_pick_taught(
            kin.solve,
            kin.tip,
            None,
            motion.Spot(135.0, 295.0, 30.0),
            taught,
            h1,
            40.0,
            5.0,
            area=AREA_1,
            limits=kin.limits,
            park=GOAL_1,
            park_roll=roll,
        )

    before = plan(None).steps[-1]
    last = plan(20.0).steps[-1]
    assert last.name.startswith("쉬는 자리로") and before.name.startswith("쉬는 자리로")
    assert abs(before.joints[4] - 20.0) > 5  # 예전에는 A 위 자세의 손목 그대로
    assert last.joints[4] == pytest.approx(20.0)
    np.testing.assert_allclose(kin.tip(last.joints[:5]), GOAL_1, atol=2.0)


def test_setups_with_standby_passes_roll_only_with_standby():
    s = pk.setups_with_standby({"follower_1": GOAL_1}, rolls={"follower_1": 0.0, "follower_2": 5.0})
    assert s["follower_1"].park_roll == 0.0
    assert s["follower_2"].park_roll is None  # 팔 2 는 대기 자세가 없어 쉬는 자리도 그대로
    assert pk.setups_with_standby({"follower_1": GOAL_1})["follower_1"].park_roll is None


def test_runtime_passes_wrist_roll_to_park(monkeypatch, tmp_path):
    from app.ui.v2 import runtime as rt

    made = {}

    def fake_run_steps(steps, ws, arms, cancelled, observe=None, make=None):
        made["skill"] = make("hand_over", {}, None)
        return []

    monkeypatch.setattr(registry, "run_steps", fake_run_steps)
    for roll in (0.0, None):
        cfg = cv.from_dict(
            {"standby": {"follower_1": list(GOAL_1)}, "wrist_roll": {"follower_1": roll}}
        )
        hub = rt.build_mock_hub(cfg)
        try:
            b = rt.build_brain(cfg, hub, log_dir=None, record_dir=tmp_path)
            b.parts.run_steps([], {}, {}, lambda: False)
            assert made["skill"].setups["follower_1"].park_roll == roll
        finally:
            hub.close()


# ---------------- 빈 집게 닫기 (close_pct, 12/09) ----------------
# 12/09 실물: 대기 · 접힌 자세에 집게가 열린 채 (89%, 14%) 섰다. 빈손일 때는 닫고 쉰다.
CLOSE_1 = pk.DEFAULT_SETUPS["follower_1"].close_pct


def test_empty_close_pct_is_the_skill_close_value():
    assert sb.empty_close_pct("follower_1") == CLOSE_1 == 5.0
    assert sb.empty_close_pct("follower_9") is None


def test_shut_steps_only_when_the_gripper_is_open():
    last = motion.Step("대기 자세로", (1.0, 2.0, 3.0, 4.0, 5.0, 40.0), guard_floor_mm=50.0)
    assert sb.shut_steps([0, 0, 0, 0, 0, 40.0], last, None) == []  # 주지 않으면 그대로
    (st,) = sb.shut_steps([0, 0, 0, 0, 0, 40.0], last, 5.0)
    assert (st.kind, st.joints) == ("shut", (1.0, 2.0, 3.0, 4.0, 5.0, 5.0))
    assert st.guard_floor_mm == 50.0 and st.guard_floor_rel  # 도착한 자리보다 안 내려감
    assert sb.shut_steps([0, 0, 0, 0, 0, 6.0], last, 5.0) == []  # 이미 닫혀 있음 — 안 엶
    for bad in (float("nan"), -1.0, 101.0):
        with pytest.raises(ValueError, match="닫기값"):
            sb.shut_steps([0, 0, 0, 0, 0, 40.0], last, bad)


def test_half_closed_gripper_is_left_as_is():
    """열기값보다 눈에 띄게 닫힌 집게는 무언가 쥐었을 수 있어 닫지 않는다 (Codex 12/09 F3)."""
    arm = MockJointArm([*START_OUT[:5], 14.0], piece_grip=None)  # 25mm 조각을 쥐면 12.5~14%
    r = sb.go_standby(
        arm, "follower_1", GOAL_1, danger=lambda _a: lambda: "", obstacle_top_mm=0,
        close_pct=CLOSE_1,
    )  # fmt: skip
    assert r.status == "SUCCESS", r.observations
    assert [s[motion.GRIPPER] for s in arm.sent] == [14.0]  # 닫기 걸음 없음
    assert "반쯤 닫힘" in r.observations["notes"][0]


def test_go_standby_closes_the_empty_gripper_after_arriving():
    """가는 동안은 집게 그대로 (쥔 게 있어도 옮기며 조이지 않게, F3) — 도착한 뒤 닫는다."""
    arm = MockJointArm(START_OUT, piece_grip=None)
    r = sb.go_standby(
        arm, "follower_1", GOAL_1, danger=lambda _a: lambda: "", obstacle_top_mm=0,
        close_pct=CLOSE_1,
    )  # fmt: skip
    assert r.status == "SUCCESS", r.observations
    assert [s[motion.GRIPPER] for s in arm.sent] == [START_OUT[motion.GRIPPER], CLOSE_1]
    assert arm.sent[-1][:5] == arm.sent[-2][:5]  # 닫을 때 팔은 그 자리
    assert "(빈 집게 닫기)" in r.observations["notes"][0]
    np.testing.assert_allclose(tip1(arm.joints), GOAL_1, atol=1.5)


def test_go_fold_closes_the_gripper_after_folding():
    arm = MockJointArm(standby_q1(), piece_grip=None)
    r = sb.go_fold(arm, "follower_1", FOLD_LOW_1, danger=lambda _a: lambda: "", close_pct=CLOSE_1)
    assert r.status == "SUCCESS", r.observations
    grips = [s[motion.GRIPPER] for s in arm.sent]
    assert grips[-1] == CLOSE_1 and all(g == standby_q1()[motion.GRIPPER] for g in grips[:-1])


def test_something_in_the_gripper_stops_there_and_holds():
    """조각 등이 끼어 집게가 다 안 닫히면 그 자리 유지 (더 조이지 않음) 하고 HOLD."""
    arm = MockJointArm(START_OUT, piece_grip=20.0)
    r = sb.go_standby(
        arm, "follower_1", GOAL_1, danger=lambda _a: lambda: "", obstacle_top_mm=0,
        close_pct=CLOSE_1,
    )  # fmt: skip
    assert (r.status, r.failure_code) == ("HOLD", "STATE_INVALID")
    assert r.observations["run_status"] == "GRIP_BLOCKED"
    assert "집게가 다 닫히지 않았어요" in r.observations["reason"]
    assert arm.stops >= 1  # robot.stop = 목표를 지금 위치로 (집게도 그 자리)


def test_read_failure_after_closing_stops_the_arm():
    """닫은 뒤 관절을 못 읽어도 닫기 목표를 남기지 않게 세운다 (Codex F4)."""

    class Lost(MockJointArm):
        def read_joints(self):
            if self.sent and self.sent[-1][motion.GRIPPER] == CLOSE_1:
                return None
            return super().read_joints()

    arm = Lost(START_OUT, piece_grip=None)
    r = sb.go_standby(
        arm, "follower_1", GOAL_1, danger=lambda _a: lambda: "", obstacle_top_mm=0,
        close_pct=CLOSE_1,
    )  # fmt: skip
    assert (r.status, r.observations["run_status"]) == ("HOLD", "GRIP_BLOCKED")
    assert arm.stops >= 1


def test_cancel_while_closing_stops():
    """집게를 기다리는 동안 취소되면 세우고 ESTOP (Codex F5)."""
    arm = MockJointArm(START_OUT, piece_grip=None)
    cancel = {"on": False}

    def danger(_a):
        def check():
            if arm.sent and arm.sent[-1][motion.GRIPPER] == CLOSE_1:
                cancel["on"] = True  # 닫기 명령을 보낸 뒤 취소
            return ""

        return check

    r = sb.go_standby(
        arm, "follower_1", GOAL_1, danger=danger, obstacle_top_mm=0, close_pct=CLOSE_1,
        cancelled=lambda: cancel["on"],
    )  # fmt: skip
    assert (r.status, r.failure_code) == ("HOLD", "ESTOP") and arm.stops >= 1


def test_danger_while_waiting_for_the_gripper_stops():
    arm = MockJointArm(START_OUT, piece_grip=None)

    def danger(_arm):
        def check():
            closing = arm.sent and arm.sent[-1][motion.GRIPPER] == 5.0
            return "6 gripper 온도 70°C" if closing else ""

        return check

    r = sb.go_standby(arm, "follower_1", GOAL_1, danger=danger, obstacle_top_mm=0, close_pct=5.0)
    assert (r.status, r.failure_code) == ("HOLD", "ESTOP") and arm.stops >= 1


def test_at_fold_with_open_gripper_is_not_folded():
    q = [*FOLD_LOW_1, 40.0]
    fold = [float(v) for v in tip1(FOLD_LOW_1)[:3]]
    assert sb.at_fold(tip1, q, fold)  # 예전: 손끝만 봄
    assert not sb.at_fold(tip1, q, fold, close_pct=CLOSE_1)  # 열린 집게 → 다시 접을 대상
    assert sb.at_fold(tip1, [*FOLD_LOW_1, CLOSE_1 + 1.0], fold, close_pct=CLOSE_1)


def test_app_standby_closes_the_gripper(tmp_path, clock):
    """앱 [준비 자세로] (묻기 → "응") 도 빈 집게를 닫는다.

    12/09 (R3): 접힌 팔은 연결해도 묻지 않으므로 설정 탭 버튼(offer_standby)으로 묻는다.
    """
    said: list = []
    hub = make_hub(tmp_path, joints=FOLDED_1)
    try:
        b = make_brain(hub, clock, said)
        assert connect(b).ok and b.offer_standby("follower_1")["ok"]
        hub.arms["follower_a"].grip_state = motion.GRIP_EMPTY  # 놓기를 확인한 빈 집게
        assert answer(b, clock) == "answer"
        finish(b, hub)
        q = hub.arms["follower_a"].read_joints()
        np.testing.assert_allclose(tip1(q), GOAL_1, atol=1.5)
        assert q[motion.GRIPPER] == pytest.approx(CLOSE_1, abs=0.5)
    finally:
        hub.close()


def test_app_standby_leaves_a_gripper_it_does_not_know_is_empty(tmp_path, clock):
    """앱을 막 켜 집게가 빈지 모르면 (쥔 조각일 수 있음) 닫지 않는다 (Codex 재검토 F3).

    12/09 (R3): 접힌 팔은 연결해도 묻지 않으므로 설정 탭 버튼(offer_standby)으로 묻는다.
    """
    said: list = []
    hub = make_hub(tmp_path, joints=FOLDED_1)
    try:
        b = make_brain(hub, clock, said)
        assert connect(b).ok and b.offer_standby("follower_1")["ok"]
        assert answer(b, clock) == "answer"
        finish(b, hub)
        q = hub.arms["follower_a"].read_joints()
        np.testing.assert_allclose(tip1(q), GOAL_1, atol=1.5)
        assert q[motion.GRIPPER] == pytest.approx(FOLDED_1[motion.GRIPPER], abs=0.5)
    finally:
        hub.close()


# ---------------- B5: 취소만으로 섰는지 · 선 자리 (Codex B5-F1 · F2) ----------------
def test_b5_cancel_during_move_marks_the_cause_and_the_stop_joints():
    """손 정지 = hub 가 작업 취소 + arm.stop(). 취소로 섰다고 적고 선 직후 관절을 남긴다."""
    arm = MockSO101Arm("P1", "follower", "follower_1", step_s=0.01, joints=START_OUT)
    arm.connect()
    cancel = {"on": False}
    out = {}
    th = threading.Thread(
        target=lambda: out.update(
            r=sb.go_standby(
                arm,
                "follower_1",
                GOAL_1,
                danger=lambda _a: lambda: "",
                cancelled=lambda: cancel["on"],
            )
        )
    )
    th.start()
    time.sleep(0.15)
    cancel["on"] = True
    arm.stop()
    th.join(5)
    r = out["r"]
    assert (r.status, r.failure_code) == ("HOLD", "ESTOP")
    assert r.observations["stop_cause"] == "cancel"
    assert r.observations["stop_joints"] == pytest.approx(arm.read_joints(), abs=0.2)


def test_b5_a_bare_arm_stop_or_motor_danger_is_not_a_cancel():
    """취소 없이 팔이 섰거나(■ 아닌 다른 정지) 모터 위험이면 취소로 적지 않는다."""
    arm = MockJointArm(START_OUT, piece_grip=None)
    r = sb.go_standby(arm, "follower_1", GOAL_1, danger=lambda _a: lambda: "2 shoulder 부하 90%")
    assert "stop_cause" not in r.observations and "stop_joints" not in r.observations
    arm2 = MockJointArm(START_OUT, piece_grip=None)
    cancel = {"n": 0}

    def danger(_a):
        def check():
            cancel["n"] += 1
            return "2 shoulder 부하 90%" if cancel["n"] > 1 else ""

        return check

    r = sb.go_standby(arm2, "follower_1", GOAL_1, danger=danger, cancelled=lambda: cancel["n"] > 1)
    assert "stop_cause" not in r.observations  # 위험과 취소가 같이 오면 위험이 먼저


def test_b5_failed_stop_is_never_a_cancel():
    arm = NoStopArm(START_OUT, piece_grip=None)
    n = {"i": 0}

    def cancelled():
        n["i"] += 1
        return n["i"] > 2  # go_standby · _run 의 시작 검사 뒤, 첫 걸음 전에 취소

    r = sb.go_standby(arm, "follower_1", GOAL_1, danger=lambda _a: lambda: "", cancelled=cancelled)
    assert r.failure_code == "ESTOP" and r.observations["run_status"] == "ESTOP"
    assert "stop_failed" in r.observations and "stop_cause" not in r.observations
