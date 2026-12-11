"""팔 대기 자세 (config/hanbang_v2.yaml standby, app/skills/standby.py · 두뇌 · 설정 탭).

가짜 팔과 실제 FK(app/skills/ik) 로 본다. 실제 로봇은 움직이지 않는다.
- 값 없음: 기능 꺼짐 (묻지 않음 · 버튼 거절 · 쉬는 자리는 예전 값)
- 값 있음: 연결 뒤 범위 밖이면 묻기 → "응" → 저속 이동 / 범위 안이면 묻지 않음
- 범위 밖 값: 설정 로드 때 거절 (이유 표시)
- 이동 중 ■ 정지 · 손 정지 · 모터 위험 → 그 자리에 멈춤
"""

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
# 손끝 (60, 300, 150): 확인 범위 밖이지만 로봇 구역 · 팔 1 쪽 (대기 이동 복귀 범위 안)
START_OUT = [-10.3, -15.5, -9.3, 95.0, 56.1, 40.0]
AREA_1 = motion.CHECKED_AREA["follower_1"]
ENV_1 = sb.envelope("follower_1")


def tip1(q):
    return pk.real_kinematics("follower_1").tip(q)


# ---------------- 설정 ----------------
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
    assert "대기 자세로 못 감" in r.observations["reason"] and arm.sent == []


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


def make_brain(hub, clock, said, standby=GOAL_1, world=None):
    cfg = {"standby": {"follower_1": list(standby)}} if standby else None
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
        assert q is not None and q["standby"] == "follower_1" and q["kind"] == "plan"
        assert "확인 범위 밖" in q["prompt"] and "대기 자세로" in q["prompt"]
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
        assert b.question["standby"] == "follower_1" and not hub.busy()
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
        assert b.question is not None and b.question["standby"] == "follower_1"
        assert "대기 자세로" in said[-1]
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
        assert b.question["standby"] == "follower_1" and not hub.busy()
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
    assert labels == ["대기 자세로", "지금 자세 기록"]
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
    # 출발은 복귀 범위 안이어도 길이 그 밖으로 나가면 거절 (범위를 일부러 좁혀 봄: x 35~140)
    narrow = ((55.0, 120.0), (280.0, 330.0))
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


def test_f3_brain_uses_the_tallest_piece_or_a_full_cube_when_unknown(tmp_path, clock, monkeypatch):
    """작업대를 모르면 막지 않고 다 맞춘 큐브(75mm) 위 80mm 로 지난다 (12/11)."""
    said: list = []
    hub = make_hub(tmp_path)
    world = World()
    world.ws = None
    try:
        b = make_brain(hub, clock, said, world=world)
        seen = {}
        real = sb.go_standby
        monkeypatch.setattr(sb, "go_standby", lambda *a, **kw: seen.update(kw) or real(*a, **kw))
        connect(b)
        answer(b, clock)
        finish(b, hub)
        assert seen["obstacle_top_mm"] == br.UNKNOWN_TOP_MM == 80.0
        world.ws = {"objects": [{"id": "t", "pose_mm": [300, 400, 25.0]}], "valid": True}
        b.offer_standby("follower_1")
        answer(b, clock)
        finish(b, hub)
        assert seen["obstacle_top_mm"] == 50.0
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
        assert b.question is not None and b.question["standby"] == "follower_1"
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
