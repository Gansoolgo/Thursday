"""한방 v2 두뇌 (app/core/brain.py, WBS 1.7 · 1.8 · PRD F1 안전 동작 8개)."""

import dataclasses
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from app.core import brain as br
from app.core.config_v2 import from_dict
from app.core.types import SkillResult
from app.hw import hub as hb
from app.hw.mock_arm import MockSO101Arm
from app.hw.mock_camera import MockCamera

ROOT = Path(__file__).resolve().parents[1]
ROBOT = "T 조각을 S3 칸에 놔 줘"
PLAN = {
    "decision": "act",
    "steps": [{"skill": "pick_place", "args": {"object_id": "T", "slot_id": "S3"}}],
    "reply": "T 조각을 S3 칸에 놓을게요",
}
WS = {"objects": [{"id": "T", "slot_id": "H1"}], "slots": {}, "valid": True, "timestamp": 1}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Layout:
    """정리 계산 가짜: steps 를 바꾸면 '작업대가 바뀐' 것."""

    def __init__(self):
        self.steps = [{"skill": "pick_place", "object_id": "T", "slot_id": "S1"}]

    def proposal(self):
        return {"steps": list(self.steps), "moves": len(self.steps), "preview": False,
                "message": "T 를 S1 로 옮기면 가까워요."}  # fmt: skip

    def execute(self, step, ws):
        return SkillResult("HOLD", None, {"proposal": self.proposal()}, 0.0, 0.0)

    def propose(self, ws):
        return self.proposal()


class World:
    """바깥 부품 가짜 묶음. 부른 기록을 남긴다."""

    def __init__(self):
        self.ws = dict(WS)
        self.plan = dict(PLAN)
        self.plan_calls: list[str] = []
        self.gate_calls: list[dict] = []
        self.run_calls: list[list] = []
        self.reject_if = lambda ws: False
        self.wait_cancel = False
        self.plan_error: Exception | None = None
        self.layout = Layout()

    def plan_fn(self, text, ctx):
        self.plan_calls.append(text)
        if self.plan_error:
            raise self.plan_error
        return {"plan": self.plan, "raw": "", "ms": 7}

    def gate_fn(self, text, plan, **kw):
        self.gate_calls.append(dict(kw, text=text, plan=plan))
        if self.reject_if(kw["world_state"]) or kw["estop"]:
            return {"v": "REJECT", "at": 4, "code": "SLOT_FULL", "msg": "칸이 찼어요"}
        return {"v": "OK", "at": 0, "code": None, "msg": "", "checked": plan}

    def run_steps(self, steps, ws, arms, cancelled):
        self.run_calls.append(list(steps))
        t = time.time()
        if self.wait_cancel:
            end = t + 3.0
            while not cancelled() and time.time() < end:
                time.sleep(0.01)
            return [SkillResult("HOLD", "ESTOP", {"reason": "정지"}, t, time.time())]
        return [SkillResult("SUCCESS", None, {}, t, time.time()) for _ in steps]

    def parts(self):
        return br.Parts(
            plan=self.plan_fn,
            gate=self.gate_fn,
            run_steps=self.run_steps,
            context=lambda: {
                "world_name": "soma",
                "objects": ["T"],
                "skills": br.SKILL_NAMES,
                "slots": ["S1", "S3", "H1"],
                "reachable": {},
            },
            world_state=lambda: self.ws,
            layout=self.layout,
            system_command=lambda text: "step_done" if text == "다 했어" else None,
        )


@pytest.fixture
def hub(tmp_path):
    h = hb.Hub(
        arm_factory=lambda port, role, arm_id: MockSO101Arm(port, role, arm_id),
        cam_factory=lambda src: MockCamera(),
        find_ports=lambda: [],
        devices={"robots": {}, "cameras": {}},
        names_path=tmp_path / "names.yaml",
        pairs_path=tmp_path / "pairs.yaml",
        arm_hz=100.0,
        temp_s=0.05,
    )
    h.connect_arm("follower_a", "P1")
    yield h
    h.close()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def world():
    return World()


@pytest.fixture
def said():
    return []


def make(hub, world, clock, said, **cfg):
    b = br.Brain(
        hub,
        world.parts(),
        config=from_dict(cfg or None),
        speak=said.append,
        clock=clock,
        spawn=lambda fn: fn(),  # 계획을 바로 (테스트)
    )
    b.eyes([], t=clock.t)  # 손 감지가 방금 돌았음
    return b


@pytest.fixture
def b(hub, world, clock, said):
    return make(hub, world, clock, said)


def voice(b, text, clock, dt=0.5):
    """질문이 나온 뒤 dt 초에 말하기 시작한 말."""
    clock.t += dt
    return b.hear(br.Utterance(text, "voice", started_at=clock.t))


def finish(b, hub):
    assert wait_until(lambda: hub.motion is None or hub.motion["done"])
    b.tick()


def wait_until(cond, timeout=4.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def results(b):
    return [e["res"] for e in b.log.events()]


def shown(b):
    """화면 자막 (소리로 낸 말 · 안 낸 말 모두)."""
    return [x["text"] for x in b.said]


# ---------------- D-18: 사람이 시킨 일은 바로 (confirm_commands: false, 12/08) ----------------
def test_d18_person_command_runs_without_asking(hub, world, clock, said):
    b = make(hub, world, clock, said, confirm_commands=False)
    voice(b, ROBOT, clock)
    assert b.question is None  # 묻지 않음
    finish(b, hub)
    assert world.run_calls == [PLAN["steps"]]
    assert results(b)[-1] == "OK" and said[-1] == "다 했어요."
    assert len(world.gate_calls) == 2  # 계획 때 + 실행 직전 지금 작업대로 다시


def test_d18_gate_ask_still_asks(hub, world, clock, said):
    b = make(hub, world, clock, said, confirm_commands=False)
    world.gate_fn = lambda text, plan, **kw: {
        "v": "ASK",
        "at": 3,
        "code": "X",
        "msg": "어느 조각요?",
    }
    b.parts = dataclasses.replace(b.parts, gate=world.gate_fn)
    voice(b, ROBOT, clock)
    assert world.run_calls == [] and "다시 말해 주세요" in said[-1]


def test_d18_gate_reject_at_run_time_does_not_move(hub, world, clock, said):
    b = make(hub, world, clock, said, confirm_commands=False)
    calls = []

    def gate(text, plan, **kw):
        calls.append(1)
        if len(calls) > 1:  # 실행 직전 다시 검사에서 막힘
            return {"v": "REJECT", "at": 4, "code": "SLOT_FULL", "msg": "칸이 찼어요"}
        return {"v": "OK", "at": 0, "code": None, "msg": "", "checked": plan}

    b.parts = dataclasses.replace(b.parts, gate=gate)
    voice(b, ROBOT, clock)
    assert world.run_calls == [] and not hub.busy()


# ---------------- 안전 8: 움직이기 전에는 늘 묻는다 ----------------
def test_always_asks_before_moving(b, hub, world, clock, said):
    assert voice(b, ROBOT, clock) == "robot"
    assert b.question["kind"] == "plan" and "괜찮으세요" in said[-1]
    assert hub.motion is None and world.run_calls == []  # 묻기만 함
    assert voice(b, "응", clock) == "answer"
    finish(b, hub)
    assert world.run_calls == [PLAN["steps"]]
    assert results(b)[-1] == "OK" and said[-1] == "다 했어요."
    assert b.question is None


def test_no_answer_means_no_motion(b, hub, world, clock):
    voice(b, ROBOT, clock)
    assert voice(b, "아니", clock) == "answer"
    assert hub.motion is None and results(b)[-1] == "CANCEL"
    assert voice(b, "응", clock) == "robot"  # 기다리는 질문이 없으면 '응' 은 새 말
    assert hub.motion is None


# ---------------- 안전 1: 실행 직전 다시 검사 ----------------
def test_regate_with_current_world_before_execute(b, hub, world, clock, said):
    voice(b, ROBOT, clock)
    world.ws = dict(WS, timestamp=2, changed=True)  # 묻는 사이 작업대가 바뀜
    world.reject_if = lambda ws: ws.get("changed")
    voice(b, "응", clock)
    assert world.gate_calls[-1]["world_state"]["changed"] is True
    assert hub.motion is None and world.run_calls == []
    assert results(b)[-1] == "FAILED" and "다시 검사" in said[-1]


def test_runs_the_plan_gate_checked(b, hub, world, clock):
    checked = {"steps": [{"skill": "pick_place", "args": {"object_id": "T#1", "slot_id": "S3"}}]}
    world.gate_fn = lambda text, plan, **kw: {"v": "OK", "checked": checked}
    b.parts.gate = world.gate_fn
    voice(b, ROBOT, clock)
    voice(b, "응", clock)
    finish(b, hub)
    assert world.run_calls == [checked["steps"]]  # Gate 가 검사한 계획으로 실행


def test_no_world_state_holds(b, hub, world, clock, said):
    voice(b, ROBOT, clock)
    world.ws = None
    voice(b, "응", clock)
    assert hub.motion is None
    assert said[-1] == "잠시 뒤 다시 요청해 주세요."


# ---------------- 안전 2: 손 감지가 4초 넘게 안 돌면 안 움직임 ----------------
def test_no_motion_without_fresh_hand_detection(b, hub, world, clock, said):
    voice(b, ROBOT, clock)
    clock.t += 4.5  # 마지막 손 감지 뒤 4초 넘음
    voice(b, "응", clock)
    assert hub.motion is None and world.run_calls == []
    assert "손 감지" in said[-1]
    voice(b, ROBOT, clock)
    b.eyes([], t=clock.t)  # 손 감지가 다시 돎
    voice(b, "응", clock)
    finish(b, hub)
    assert world.run_calls


# ---------------- 안전 3: 움직이는 중 손이 보이면 정지 ----------------
def test_hand_in_zone_while_moving_stops_arms(b, hub, world, clock, said):
    world.wait_cancel = True
    voice(b, ROBOT, clock)
    voice(b, "응", clock)
    assert hub.busy()
    b.eyes([{"u": 100, "v": 120, "depth_mm": None}], t=clock.t)
    arm = hub.arms["follower_a"]
    assert arm.stopped and hub.estop
    assert "손이 보여서" in said[-1]
    finish(b, hub)
    assert results(b)[-1] == "ESTOP"


def test_hand_without_motion_does_not_stop(b, hub, clock):
    b.eyes([{"u": 1, "v": 1, "depth_mm": None}], t=clock.t)
    assert not hub.estop and not hub.arms["follower_a"].stopped


# ---------------- 안전 4: 실행 중 손 감지가 멈추면 정지 ----------------
def test_hand_detection_stops_during_job(b, hub, world, clock, said):
    world.wait_cancel = True
    voice(b, ROBOT, clock)
    voice(b, "응", clock)
    clock.t += 4.5  # 실행 중 손 감지가 안 돎
    b.tick()
    assert hub.estop and hub.arms["follower_a"].stopped
    assert "손 감지가 멈춰서" in said[-1]
    finish(b, hub)
    assert results(b)[-1] == "ESTOP"


# ---------------- 안전 5: 화면 소식이 끊기면 정지 ----------------
def test_lost_screen_heartbeat_stops_arms(hub, world, clock, said):
    b = make(hub, world, clock, said, safety={"heartbeat_s": 0.5})
    world.wait_cancel = True
    voice(b, ROBOT, clock)
    voice(b, "응", clock)
    assert wait_until(lambda: hub.motion["done"])  # beat() 를 부르지 않음
    assert hub.estop and hub.arms["follower_a"].stopped
    b.tick()
    assert any("화면 연결이 끊겨" in s["t"] for s in b.log.steps())


def test_screen_beat_keeps_job_running(hub, world, clock, said):
    b = make(hub, world, clock, said, safety={"heartbeat_s": 0.5})
    world.wait_cancel = True
    voice(b, ROBOT, clock)
    voice(b, "응", clock)
    end = time.time() + 1.0
    while time.time() < end:
        b.beat()
        time.sleep(0.05)
    assert not hub.estop and hub.busy()
    b.stop()
    finish(b, hub)


# ---------------- 안전 6: 질문 전에 한 대답은 받지 않음 ----------------
def test_voice_answer_started_before_question_is_ignored(b, hub, world, clock, said):
    voice(b, ROBOT, clock)
    asked = b.question["asked_t"]
    early = br.Utterance("응", "voice", started_at=asked - 0.2)
    assert b.hear(early) == "ignored"
    assert b.question is not None and hub.motion is None and "질문이 나오기 전" in shown(b)[-1]
    assert b.hear(br.Utterance("응", "voice", started_at=None)) == "ignored"  # 모르면 안 받음
    assert voice(b, "응", clock) == "answer"


def test_text_answer_needs_the_shown_question(b, hub, world, clock):
    voice(b, ROBOT, clock)
    qid = b.snapshot()["question"]["qid"]
    assert b.hear(br.Utterance("응", "text", seen_q=None)) == "ignored"
    assert b.hear(br.Utterance("응", "text", seen_q=qid - 1)) == "ignored"
    assert b.hear(br.Utterance("응", "text", seen_q=qid)) == "answer"
    finish(b, hub)
    assert world.run_calls


# ---------------- 안전 7: 새 말이 오면 기다리던 제안 취소 ----------------
def test_new_utterance_cancels_pending_proposal(b, hub, world, clock, said):
    voice(b, ROBOT, clock)
    first = b.question["qid"]
    step = {"skill": "pick_place", "args": {"object_id": "L", "slot_id": "S1"}}
    world.plan = dict(PLAN, steps=[step], reply="L 조각을 S1 칸에 놓을게요")
    voice(b, "L 조각을 S1 칸에 놔 줘", clock)
    assert "취소했어요" in " ".join(shown(b)[-3:])
    assert b.question["qid"] != first and "L 조각" in b.question["prompt"]
    assert "CANCEL" in results(b)


def test_app_command_also_cancels_pending_proposal(b, hub, world, clock):
    voice(b, ROBOT, clock)
    voice(b, "기록 보여 줘", clock)
    assert b.question is None
    assert voice(b, "응", clock) == "robot"  # 옛 계획이 '응' 으로 실행되지 않음
    assert world.run_calls == [] and hub.motion is None


def test_late_plan_is_dropped_when_new_word_arrived(hub, world, clock, said):
    later = []
    b = br.Brain(hub, world.parts(), speak=said.append, clock=clock, spawn=later.append)
    assert b.hear(br.Utterance(ROBOT)) == "robot"
    assert b.hear(br.Utterance("L 조각을 S1 칸에 놔 줘")) == "robot"
    later[0]()  # 앞 말의 계획이 늦게 끝남 → 버림
    assert b.question is None
    later[1]()
    assert b.question is not None and b.question["text"] == "L 조각을 S1 칸에 놔 줘"


def test_stop_drops_plan_being_made(hub, world, clock, said):
    later = []
    b = br.Brain(hub, world.parts(), speak=said.append, clock=clock, spawn=later.append)
    b.hear(br.Utterance(ROBOT))
    assert b.snapshot()["thinking"]
    b.stop()
    later[0]()
    assert b.question is None and not b.snapshot()["thinking"]


# ---------------- 안전 8: 정리 제안은 '응' 직전 다시 계산 · 검사 ----------------
def test_layout_offer_is_recomputed_before_yes(b, hub, world, clock, said):
    world.plan = {"decision": "act", "steps": [{"skill": "optimize_layout", "args": {}}]}
    voice(b, "정리해 줘", clock)
    q = b.question
    assert q["layout"] and "옮길까요" in q["prompt"] and hub.motion is None
    assert world.gate_calls[-1]["check_mentions"] is False  # 칸 · 물건은 최적화가 정함
    world.layout.steps = [{"skill": "pick_place", "object_id": "T", "slot_id": "S3"}]  # 바뀜
    voice(b, "응", clock)
    assert hub.motion is None and world.run_calls == []
    assert "다시 만들었어요" in " ".join(shown(b)[-2:])
    assert b.question["layout"]["steps"] == world.layout.steps  # 새 제안으로 다시 물음
    voice(b, "응", clock)
    finish(b, hub)
    assert world.run_calls == [
        [{"skill": "pick_place", "args": {"object_id": "T", "slot_id": "S3"}}]
    ]


def test_layout_offer_rejected_on_recheck(b, hub, world, clock, said):
    world.plan = {"decision": "act", "steps": [{"skill": "optimize_layout", "args": {}}]}
    voice(b, "정리해 줘", clock)
    world.reject_if = lambda ws: True
    voice(b, "응", clock)
    assert hub.motion is None and "옮길 수 없어요" in said[-1]


def test_layout_mixed_with_other_steps_is_refused(b, hub, world, clock, said):
    world.plan = dict(PLAN, steps=[*PLAN["steps"], {"skill": "optimize_layout", "args": {}}])
    voice(b, ROBOT, clock)
    assert b.question is None and "따로 말해" in said[-1]


def _table(ts, on_h1="T", hands=(), valid=True):
    return {
        "objects": [{"id": on_h1, "slot_id": "H1"}] if on_h1 else [],
        "slots": {"H1": {"zone": "handover", "occupied_by": on_h1, "center_mm": [100, 100, 0]}},
        "hands": list(hands),
        "valid": valid,
        "timestamp": ts,
    }


def _look(b, world, stamps, **kw):
    for ts in stamps:
        world.ws = _table(ts, **kw)
        b.tick()


def test_nudge_offers_tidy_after_quiet_and_stable_table(b, hub, world, clock, said):
    """먼저 묻는 틀: 이유가 있으면 조용하고 작업대가 그대로일 때 묻기만 한다."""
    b._tidy_reason = lambda ws: "정리할 것이 있어요."
    _look(b, world, [1])
    assert b.question is None  # 아직 조용한 시간이 짧음
    clock.t += br.NUDGE_IDLE_S + 1
    _look(b, world, (2, 3, 4))
    assert b.question is not None and "정리할 것이 있어요." in b.question["prompt"]
    assert hub.motion is None  # 먼저 묻기만 한다


# ---------------- 전달 칸 · 쓴 조각 (decisions 9-2 #8) ----------------
def _hand_over(b, hub, world, clock, placed_on="H1", status="SUCCESS", **obs):
    """'T 조각 줘' → '응' → hand_over 결과가 placed_on."""
    world.plan = dict(PLAN, steps=[{"skill": "hand_over", "args": {"object_id": "T"}}])
    world.ws = _table(1, on_h1=None)
    world.run_steps = lambda steps, ws, arms, cancelled: [
        SkillResult(status, None, {"placed_on": placed_on, **obs}, 0.0, 0.0)
    ]
    b.parts.run_steps = world.run_steps
    voice(b, "T 조각 줘", clock)
    voice(b, "응", clock)
    finish(b, hub)


def test_no_tidy_offer_for_a_piece_just_handed_over(b, hub, world, clock, said):
    """12/07 실물: 전달 칸에 막 놓은 조각은 조용해도 정리를 제안하지 않는다."""
    _hand_over(b, hub, world, clock)
    clock.t += br.NUDGE_IDLE_S + 1
    _look(b, world, range(2, 8))
    assert b.question is None and b.used == []


def test_piece_gone_from_handover_slot_is_recorded_as_used(b, hub, world, clock, said):
    _hand_over(b, hub, world, clock)
    _look(b, world, (2, 3))
    _look(b, world, (4, 5), on_h1=None)
    _look(b, world, [6])  # 다시 보임 → 처음부터 다시 센다
    _look(b, world, (7, 8), on_h1=None)
    _look(b, world, [8, 8], on_h1=None)  # 같은 판단을 다시 읽은 것
    _look(b, world, [9], on_h1=None, valid=False)  # 못 믿는 판단
    assert b.used == []
    _look(b, world, [10], on_h1=None)
    assert b.used_pieces() == ["T"]
    assert b.used[0]["via"] == "H1" and b.used[0]["at"] == clock.t
    assert b.snapshot()["used"] == b.used
    json.dumps(b.snapshot()["used"])


def test_hand_over_the_slot_does_not_count_as_used(b, hub, world, clock, said):
    _hand_over(b, hub, world, clock)
    near = [{"pose_mm": [120, 100, 0], "zone": "human", "still": False}]
    _look(b, world, range(2, 8), on_h1=None, hands=near)
    assert b.used == []
    far = [{"pose_mm": [400, 100, 0], "zone": "human", "still": False}]
    _look(b, world, range(8, 8 + br.USED_MISSES), on_h1=None, hands=far)
    assert b.used_pieces() == ["T"]


def test_hand_70mm_or_more_from_the_handover_slot_does_not_block_counting(
    b, hub, world, clock, said
):
    """12/12: 손 윤곽을 모를 때 전달 칸 손 거리는 70mm — 받는 손이 칸 옆에 있어도 센다."""
    _hand_over(b, hub, world, clock)
    beside = [{"pose_mm": [185, 100, 0], "zone": "human", "still": False}]  # 칸 가운데에서 85mm
    _look(b, world, range(2, 2 + br.USED_MISSES), on_h1=None, hands=beside)
    assert b.used_pieces() == ["T"]


@pytest.mark.parametrize(
    ("covered", "hand_x", "counts"),
    [
        (True, 400, False),  # 윤곽이 칸을 덮음 → 손이 멀어도(점) 세지 않는다
        (False, 120, True),  # 윤곽이 안 덮음 → 손 중심이 가까워도 센다
        (None, 120, False),  # 모름 → 손 거리 (20mm) 로 판단
        (None, 400, True),
        ("raise", 120, False),  # 깨지면 모름과 같다
    ],
)
def test_hand_outline_decides_whether_the_handover_slot_is_hidden(
    b, hub, world, clock, said, covered, hand_x, counts
):
    _hand_over(b, hub, world, clock)
    seen = []

    def cover(slot, ts):
        seen.append((slot["center_mm"][:2], ts))
        if covered == "raise":
            raise RuntimeError("손바닥 모델 깨짐")
        return covered

    b.slot_covered = cover
    hands = [{"pose_mm": [hand_x, 100, 0], "zone": "human", "still": False}]
    _look(b, world, range(2, 2 + br.USED_MISSES), on_h1=None, hands=hands)
    assert (b.used_pieces() == ["T"]) is counts
    assert seen[0] == ([100, 100], 2)  # 그 칸과 그 World State 시각으로 묻는다


def test_stopped_hand_detection_does_not_count_as_use(b, hub, world, clock, said):
    """손 감지가 멈추면 빈 손 목록은 근거가 아니다 — 손이 칸을 가리고 있을 수 있다."""
    _hand_over(b, hub, world, clock)  # 실행을 마친 tick 이 빈 칸을 1번 센다
    _look(b, world, [2], on_h1=None)
    assert b.used == []
    clock.t += b.cfg.hand_fresh_s + 1
    _look(b, world, range(4, 10), on_h1=None)
    assert b.used == []
    b.eyes([], t=clock.t)  # 손 감지가 다시 돎 → 처음부터 다시 센다
    _look(b, world, (10, 11), on_h1=None)
    assert b.used == []
    _look(b, world, [12], on_h1=None)
    assert b.used_pieces() == ["T"]


def test_failure_before_the_skill_ran_keeps_watching(b, hub, world, clock, said):
    """Skill 을 만들지 못한 실패(팔 안 움직임)는 앞에서 보던 것을 지우지 않는다."""
    _hand_over(b, hub, world, clock)
    world.run_steps = lambda steps, ws, arms, cancelled: [
        SkillResult("FAILED", None, {"error": "ValueError: 설정"}, 0.0, 0.0)
    ]
    b.parts.run_steps = world.run_steps
    world.ws = _table(2)
    voice(b, "T 조각 줘", clock)
    voice(b, "응", clock)
    finish(b, hub)
    _look(b, world, range(3, 3 + br.USED_MISSES), on_h1=None)
    assert b.used_pieces() == ["T"]


def test_hand_to_hand_is_recorded_as_used(b, hub, world, clock, said):
    _hand_over(b, hub, world, clock, placed_on="hand")
    assert b.used_pieces() == ["T"] and b.used[0]["via"] == "hand"


def test_failed_place_counts_only_after_the_piece_was_seen_there(b, hub, world, clock, said):
    """놓은 뒤 확인이 안 된 실행: 그 칸에서 한 번도 못 본 조각은 쓴 것으로 적지 않는다."""
    _hand_over(b, hub, world, clock, status="HOLD", run_status="ESTOP")
    _look(b, world, range(2, 8), on_h1=None)
    assert b.used == []
    _look(b, world, [8])
    _look(b, world, range(9, 9 + br.USED_MISSES), on_h1=None)
    assert b.used_pieces() == ["T"]


def test_robot_moving_the_piece_again_is_not_use(b, hub, world, clock, said):
    _hand_over(b, hub, world, clock)
    _hand_over(b, hub, world, clock, placed_on="S1")  # 로봇이 도로 옮김
    _look(b, world, range(2, 8), on_h1=None)
    assert b.used == []


class Gives:
    """조립 흐름 가짜: 건넨 기록(given)만 바꿔 끼운다 (next-piece-flow.md 5장)."""

    given: list = []  # (조각, "hand" 또는 전달 칸 id, 그때 쓴 조각 수)
    holding: dict = {}
    slot_wait: dict = {}
    asking = None
    active = False

    def tick(self, fresh, danger):
        return []

    def holding_arms(self):
        return set()

    def arms_in_jobs(self):
        return set()

    def job_starts(self):
        return {}

    def status(self):
        return {}


def test_assembly_hand_gives_are_recorded_as_used(b, hub, world, clock, said):
    b.assembly = Gives()
    b.assembly.given = [("soma_t", "hand", 0)]
    b.tick()
    b.tick()
    assert b.used_pieces() == ["soma_t"]
    b.assembly.given = []  # 조립 새로 시작
    b.tick()
    b.assembly.given = [("soma_l", "hand", 0)]
    b.tick()
    assert b.used_pieces() == ["soma_t", "soma_l"]
    # 사람이 도로 둔 조각을 조립이 다시 집어 쥐면 더는 쓴 조각이 아니다
    b.assembly.holding = {"follower_1": ("soma_t", "soma_t_0")}
    b.tick()
    assert b.used_pieces() == ["soma_l"]


def test_returned_piece_does_not_replay_assembly_gives(b, hub, world, clock, said):
    """건넨 조각 하나가 수납칸에 돌아와 `given` 이 줄어도 나머지를 다시 적지 않는다."""

    class Returns(Gives):
        def returned(self, piece):
            self.given = [g for g in self.given if g[0] != piece]

    b.assembly = Returns()
    b.assembly.given = [("soma_t", "hand", 0), ("soma_z", "H1", 1), ("soma_l", "hand", 2)]
    b.tick()
    assert b.used_pieces() == ["soma_t", "soma_l"]
    b._on_handover.clear()  # 전달 칸 조각은 사람이 이미 가져갔다
    used = list(b.used)
    b._unuse("soma_t")
    b.tick()
    assert b.used == [u for u in used if u["piece"] != "soma_t"]
    assert b._on_handover == {}
    # 하나 빠지고 하나 새로 건네 개수가 같아도 새것을 적는다
    b._unuse("soma_l")
    b.assembly.given = [*b.assembly.given, ("soma_" + "t", "hand", 1)]
    b.tick()
    assert b.used_pieces() == ["soma_t"]


def _soma_table(ts, on_h1=None, valid=True):
    oid = f"{on_h1}_0" if on_h1 else None
    return {
        "objects": [{"id": oid, "slot_id": "H1"}] if oid else [],
        "slots": {"H1": {"zone": "handover", "occupied_by": oid, "center_mm": [100, 100, 0]}},
        "hands": [],
        "valid": valid,
        "timestamp": ts,
    }


def test_assembly_slot_drop_is_used_only_after_it_is_seen_and_gone(b, hub, world, clock, said):
    """전달 칸에 놓은 조각은 놓자마자 쓴 것이 아니다 — 칸에서 본 뒤 사라져야 쓴 것."""
    b.assembly = Gives()
    b.assembly.given = [("soma_t", "H1", 0)]
    b.assembly.slot_wait = {"H1": "placed"}
    for ts in range(1, 1 + br.USED_MISSES):  # 카메라가 늦어 아직 빈 칸으로 봄
        world.ws = _soma_table(ts)
        b.tick()
    assert b.used == []
    world.ws = _soma_table(10, on_h1="soma_t")
    b.tick()
    for ts in range(11, 11 + br.USED_MISSES):  # 사람이 가져감
        world.ws = _soma_table(ts)
        b.tick()
    assert b.used_pieces() == ["soma_t"] and b.used[0]["via"] == "H1"


def test_assembly_slot_the_camera_never_saw_counts_once_the_flow_clears_it(
    b, hub, world, clock, said
):
    """카메라가 못 본 사이 가져간 조각: 조립 흐름이 칸을 비었다고 확인한 뒤부터 센다."""
    b.assembly = Gives()
    b.assembly.given = [("soma_t", "H1", 0)]
    b.assembly.slot_wait = {"H1": "placed"}
    for ts in range(1, 6):
        world.ws = _soma_table(ts)
        b.tick()
    assert b.used == []
    b.assembly.slot_wait = {}  # "조립 시작" 뒤 믿을 수 있는 빈 칸을 봄
    for ts in range(6, 6 + br.USED_MISSES):
        world.ws = _soma_table(ts)
        b.tick()
    assert b.used_pieces() == ["soma_t"]


# ---------------- 말 나누기 네 갈래 (1.8) ----------------
@pytest.mark.parametrize("state", ["idle", "asking", "running", "thinking"])
def test_stop_word_works_in_every_state(hub, world, clock, said, state):
    later = []
    spawn = later.append if state == "thinking" else (lambda fn: fn())
    b = br.Brain(hub, world.parts(), speak=said.append, clock=clock, spawn=spawn)
    b.eyes([], t=clock.t)
    world.wait_cancel = True
    if state != "idle":
        voice(b, ROBOT, clock)
    if state == "running":
        voice(b, "응", clock)
        assert hub.busy()
    n_plan = len(world.plan_calls)
    assert voice(b, "멈춰!", clock) == "stop"
    assert hub.estop and hub.arms["follower_a"].stopped
    assert len(world.plan_calls) == n_plan  # 계획기 안 거침
    assert b.question is None
    if state == "running":
        finish(b, hub)


@pytest.mark.parametrize("text", ["정지 풀어", "비상 정지 해제해 주세요", "정지 해지해줘"])
def test_voice_release_request_waits_for_confirmation(b, hub, world, clock, said, text):
    assert voice(b, "멈춰", clock) == "stop"
    stop_seq = hub.stop_seq
    assert voice(b, text, clock) == "app"
    assert hub.estop and hub.stop_seq == stop_seq
    assert not world.plan_calls
    assert "정지를 풀까요" in said[-1]
    assert voice(b, "응", clock) == "answer"
    assert not hub.estop and not world.plan_calls


def test_app_commands_skip_planner_and_gate(b, world, clock):
    for text in ("다 연결해 줘", "그래프 보여 줘", "원격조작 1 켜 줘", "녹화 끝"):
        assert voice(b, text, clock) == "app"
    assert world.plan_calls == [] and world.gate_calls == []
    assert b.snapshot()["tab"]["name"] == "graph"


def test_mixed_sentence_goes_to_robot_path(b, world, clock):
    assert voice(b, "다 연결하고 정리해 줘", clock) == "robot"
    assert world.plan_calls == ["다 연결하고 정리해 줘"]


def test_torque_off_confirm_by_voice_and_screen(b, hub, clock, said):
    assert voice(b, "팔 1 토크 꺼 줘", clock) == "app"
    assert b.question["kind"] == "app" and "받치고" in said[-1]
    assert voice(b, "응", clock) == "answer"
    assert hub.arms["follower_a"].torque_on is False
    hub.set_torque("follower_a", True)
    voice(b, "팔 1 토크 꺼 줘", clock)
    assert b.confirm_app(b.question["qid"]) is True  # 화면 확인 창 · 손짓 집기
    assert hub.arms["follower_a"].torque_on is False


def test_torque_confirm_times_out_in_tick(b, hub, clock, said):
    voice(b, "팔 1 토크 꺼 줘", clock)
    clock.t += 10.5
    b.tick()
    assert b.question is None and "취소" in shown(b)[-1]
    assert hub.arms["follower_a"].torque_on is True


def test_robot_plan_cannot_be_approved_from_screen(b, hub, world, clock):
    """로봇 계획의 '응' 은 말로만 — 화면 확인 함수는 로봇 계획을 승인하지 않는다 (PRD F8)."""
    voice(b, ROBOT, clock)
    assert b.confirm_app(b.question["qid"]) is False
    assert b.question is not None and hub.motion is None and world.run_calls == []
    assert b.snapshot()["question"]["voice_only"] is True
    public = {n for n in dir(b) if not n.startswith("_") and callable(getattr(b, n))}
    assert not {n for n in public if set(n.split("_")) & {"approve", "yes", "accept", "ok"}}
    assert b.cancel_question() is True and b.question is None  # 취소는 화면에서도 됨


def test_step_done_and_reject_and_plan_error(b, hub, world, clock, said):
    voice(b, "다 했어", clock)
    assert results(b)[-1] == "OK" and world.plan_calls == []
    world.reject_if = lambda ws: True
    voice(b, ROBOT, clock)
    assert results(b)[-1] == "REJECT" and said[-1] == "칸이 찼어요"
    world.plan_error = FileNotFoundError("AI 계획 모델이 없습니다")
    voice(b, ROBOT, clock)
    assert results(b)[-1] == "FAILED" and "계획을 만들지 못했어요" in shown(b)[-1]


def test_estop_blocks_execution_until_release(b, hub, world, clock, said):
    b.stop()
    voice(b, ROBOT, clock)  # Gate 가 정지 상태를 거절
    assert results(b)[-1] == "REJECT" and hub.motion is None
    assert b.release().ok and not hub.estop
    voice(b, ROBOT, clock)
    voice(b, "응", clock)
    finish(b, hub)
    assert results(b)[-1] == "OK"


def test_snapshot_is_json_and_shows_stage(b, clock):
    s = b.snapshot()
    json.dumps(s, ensure_ascii=False)
    assert s["stages"] == ["듣기", "계획", "가드레일", "확인", "실행", "결과"]
    voice(b, ROBOT, clock)
    s = b.snapshot()
    assert s["stage"] == 3 and s["question"]["prompt"].endswith("괜찮으세요?")
    assert s["world_state"] is True and "손 감지 안 돎 — 로봇 명령은 보류" not in s["missing"]
    clock.t += 10
    assert "손 감지 안 돎 — 로봇 명령은 보류" in b.snapshot()["missing"]


def test_speaker_error_does_not_break_brain(hub, world, clock):
    def broken(text):
        raise OSError("음성 없음")

    b = br.Brain(hub, world.parts(), speak=broken, clock=clock, spawn=lambda fn: fn())
    b.hear(br.Utterance(ROBOT))
    assert b.question is not None and "음성 없음" in b.snapshot()["speak_error"]


def test_brain_does_not_import_streamlit():
    code = (
        "import sys, app.core.brain\n"
        "print([m for m in sys.modules if m.startswith(('streamlit', 'app.ui', 'app.skills'))])"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == "[]"


def test_default_parts_use_soma_without_loading_models():
    code = (
        "import sys\n"
        "from app.core import brain, config_v2\n"
        "p = brain.default_parts(config_v2.load())\n"
        "c = p.context()\n"
        "print(c['world_name'], 'H1' in c['slots'], p.world_state(),"
        " [m for m in sys.modules if m.startswith('streamlit')])"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == "soma True None []"


# ---------------- Codex 리뷰 R1 (M1) 회귀 ----------------
def test_stop_reports_failed_follower(b, hub, clock, said):
    """[R1-F1] 정지 명령이 실패한 팔이 있으면 "멈췄어요" 대신 멀티탭 경고."""
    hub.arms["follower_a"].fail_next("stop")
    failed = b.stop()
    assert list(failed) == ["follower_a"] and "멀티탭" in said[-1]
    assert b.snapshot()["stop_failed"] == failed


def test_geuman_stops_but_record_geuman_does_not(hub, world, clock, said):
    """[R1-F2] 공통 규칙의 정지 말("그만")은 묻지 않고 바로 정지, "녹화 그만" 은 녹화만."""
    from app.ui import logic

    parts = world.parts()
    parts.system_command = logic.system_command
    b = br.Brain(hub, parts, speak=said.append, clock=clock, spawn=lambda fn: fn())
    assert voice(b, "녹화 그만", clock) == "app" and not hub.estop
    assert voice(b, "그만", clock) == "stop"
    assert hub.estop and b.question is None and world.plan_calls == []


def test_no_start_while_last_hand_reading_shows_a_hand(b, hub, world, clock, said):
    """[R1-F3] 마지막 손 감지에 손이 있으면 '응' 뒤에도 시작하지 않는다."""
    voice(b, ROBOT, clock)
    b.eyes([{"u": 1, "v": 1, "depth_mm": None}], t=clock.t)
    voice(b, "응", clock)
    assert hub.motion is None and "손이 보여요" in said[-1]


def test_hand_stops_teleoperated_follower(b, hub, clock, said):
    """[R1-F4] 원격조작으로 움직이는 팔도 손이 보이면 세운다."""
    hub.connect_arm("leader_a", "P2")
    assert hub.teleop_set("a", True).ok
    b.eyes([{"u": 1, "v": 1, "depth_mm": None}], t=clock.t)
    assert hub.estop and not hub.teleop.get("a") and hub.arms["follower_a"].stopped
    assert "손이 보여서" in said[-1]


def test_screen_confirm_must_match_shown_question(b, hub, clock):
    """[R1-F8] 사람이 본 확인 창(qid)과 지금 질문이 다르면 토크를 끄지 않는다."""
    hub.connect_arm("follower_b", "P2")
    voice(b, "팔 1 토크 꺼 줘", clock)
    shown = b.question["qid"]
    voice(b, "팔 2 토크 꺼 줘", clock)  # 누르는 사이 질문이 바뀜
    assert b.confirm_app(shown) is False
    assert hub.arms["follower_b"].torque_on is True
    assert b.cancel_question(shown) is False and b.question is not None


def test_layout_offer_passes_gate_with_piece_instance_ids(hub, clock, said):
    """[R1-F9] 정리 제안의 조각 번호(soma_l_0)가 실제 Gate 에서 거절되지 않는다."""
    import runpy

    from app.core.config_v2 import load
    from app.skills import optimize_layout

    fx = runpy.run_path(str(ROOT / "tests" / "test_optimize_layout_skill.py"))
    ws = fx["_world"](fx["L_LOOSE"])  # L 이 팔 1 범위 칸 밖 (전달 칸 조각은 정리 안 함)
    for o in ws["objects"]:  # 카메라가 본 조각 하나하나 = 종류 + 번호
        o["id"] = o["cls"] + "_0"
        for s in ws["slots"].values():
            if s.get("occupied_by") == o["cls"]:
                s["occupied_by"] = o["id"]
    real = br.default_parts(load(), world_state=lambda: ws)
    tidy = {"decision": "act", "steps": [{"skill": "optimize_layout", "args": {}}]}
    parts = br.Parts(
        plan=lambda text, ctx: {"plan": tidy, "raw": "", "ms": 1},
        gate=real.gate,
        run_steps=lambda *a: [],
        context=real.context,
        world_state=real.world_state,
        layout=optimize_layout,
    )
    b = br.Brain(hub, parts, speak=said.append, clock=clock, spawn=lambda fn: fn())
    voice(b, "정리해 줘", clock)
    assert b.question is not None and b.question["layout"], said[-1]
    assert "soma_l_0" in b.question["moves"]


def test_default_run_steps_reads_fresh_world_state(monkeypatch):
    """[R1-F10] 실제 부품의 Skill 실행은 둘째 단계부터 새 World State 를 읽는다 (observe)."""
    from app.core.config_v2 import load
    from app.skills import registry

    got = {}
    monkeypatch.setattr(registry, "run_steps", lambda *a, **kw: got.update(kw) or [])
    reader = lambda: {"objects": []}  # noqa: E731
    br.default_parts(load(), world_state=reader).run_steps([], None, {}, lambda: False)
    assert got["observe"] is reader


# ---------------- Codex 리뷰 R2 (M1) 회귀 ----------------
def test_lost_heartbeat_reports_failed_follower(hub, world, clock, said):
    """[R2-F1] 화면 소식이 끊겨 세웠는데 정지가 실패한 팔이 있으면 멀티탭 경고."""
    b = make(hub, world, clock, said, safety={"heartbeat_s": 0.5})
    world.wait_cancel = True
    fol = hub.arms["follower_a"]
    real = fol.stop

    def slow_failing_stop():
        time.sleep(0.4)  # 작업 함수가 먼저 돌아온 뒤에 실패가 정해짐
        real()
        fol.error = "정지 실패"
        return False

    fol.stop = slow_failing_stop
    voice(b, ROBOT, clock)
    voice(b, "응", clock)
    finish(b, hub)
    assert "멀티탭" in said[-1]


def test_hand_seen_while_world_state_is_refetched_blocks_start(b, hub, world, clock, said):
    """[R2-F3] '응' 뒤 World State 를 다시 읽는 사이 손이 보이면 시작하지 않는다."""
    voice(b, ROBOT, clock)

    def ws_with_hand():
        b.eyes([{"u": 1, "v": 1, "depth_mm": None}], t=clock.t)
        return world.ws

    b.parts.world_state = ws_with_hand
    voice(b, "응", clock)
    assert hub.motion is None and world.run_calls == []
    assert "손이 보여요" in said[-1]


def test_stop_event_keeps_the_heard_words(b, clock):
    """[R2-F12] 말로 부른 정지는 중요 사건 기록에도 그 말을 남긴다."""
    b.stop("voice", heard="그만")
    ev = b.log.events()[-1]
    assert ev["res"] == "STOPPED" and "그만" in ev["label"]


# ---------------- Codex 리뷰 R3 (M1) 회귀 ----------------
def _failing_stop(fol, delay=0.0):
    real = fol.stop

    def stop():
        time.sleep(delay)
        real()
        fol.error = "정지 실패"
        return False

    fol.stop = stop


def test_lost_stop_failure_survives_release_before_tick(hub, world, clock, said):
    """[R3-F1] 끝난 뒤 tick 전에 정지를 풀어도, 소식 끊김 정지의 실패를 경고한다."""
    b = make(hub, world, clock, said, safety={"heartbeat_s": 0.5})
    world.wait_cancel = True
    _failing_stop(hub.arms["follower_a"])
    voice(b, ROBOT, clock)
    voice(b, "응", clock)
    assert wait_until(lambda: hub.motion["done"])
    assert hub.release_all().ok  # tick 전에 사람이 풀어 stop_failed 가 비워짐
    b.tick()
    assert "멀티탭" in said[-1]


def test_lost_stop_without_result_is_not_reported_as_stopped(hub, world, clock, said, monkeypatch):
    """[R3-F1] 정지가 대기 한도 안에 안 끝나면 '멈췄어요' 대신 확인 못 함 + 멀티탭."""
    monkeypatch.setattr(hb, "LOST_STOP_WAIT_S", 0.3)
    b = make(hub, world, clock, said, safety={"heartbeat_s": 0.5})
    world.wait_cancel = True
    _failing_stop(hub.arms["follower_a"], delay=1.0)
    voice(b, ROBOT, clock)
    voice(b, "응", clock)
    assert wait_until(lambda: hub.motion["done"])
    b.tick()
    assert "확인하지 못했어요" in said[-1] and "멀티탭" in said[-1]


def test_hand_seen_while_arms_are_picked_stops_the_job(b, hub, world, clock, said, monkeypatch):
    """[R3-F3] guard 통과 뒤 팔을 고르는 사이 손이 보이면 팔을 세운다."""
    import threading

    world.wait_cancel = True
    real_pick = hub.skill_arms

    def pick_with_hand():
        t = threading.Thread(target=lambda: b.eyes([{"u": 1, "v": 1, "depth_mm": None}], t=clock.t))
        t.start()
        t.join(0.5)  # eyes 는 팔을 먼저 세운 뒤 브레인 잠금을 기다린다
        return real_pick()

    monkeypatch.setattr(hub, "skill_arms", pick_with_hand)
    voice(b, ROBOT, clock)
    voice(b, "응", clock)
    assert hub.estop and hub.arms["follower_a"].stopped
    finish(b, hub)
    assert results(b)[-1] == "ESTOP"


# ---------------- D-20 (12/07): 구역별 손 정지 ----------------
HAND = {"u": 1, "v": 1, "depth_mm": None}


def _view(zone, arm="follower_1", handover_arm=None):
    return {"x_mm": 100.0, "y_mm": 300.0, "zone": zone, "arm": arm, "handover_arm": handover_arm}


def _zones(b, *views, moving=("follower_1",)):
    """구역 판단기 · 움직이는 팔을 가짜로 끼운다 (runtime 이 하는 일)."""
    b.judge_hands = lambda hands: [dict(v) for v in views][: len(hands)]
    b.moving_arms = lambda: set(moving)


def _running_job(b, hub, world, clock, settle=True):
    world.wait_cancel = True
    voice(b, ROBOT, clock)
    voice(b, "응", clock)
    assert hub.busy()
    if settle:  # 시작 직후(명령한 팔이 관절값에 안 잡혔을 수 있는 때)를 지난 뒤
        clock.t += br.HAND_START_S + 0.1


@pytest.mark.parametrize("zone", ["human", "handover_band"])
def test_d20_human_and_band_hands_do_not_stop_a_moving_arm(b, hub, world, clock, said, zone):
    _zones(b, _view(zone))
    _running_job(b, hub, world, clock)
    b.eyes([HAND], t=clock.t)
    assert not hub.estop and not hub.arms["follower_a"].stopped and hub.busy()
    assert b.hand_seen[1][0]["zone"] == zone
    b.stop()
    finish(b, hub)


def test_d20_robot_zone_hand_stops_only_its_near_arm_and_releases_it(b, hub, world, clock, said):
    """로봇 구역 손 → 가까운 팔만 세우고 (모두 정지 아님), 손이 3번 연속 안 보이면 푼다."""
    _zones(b, _view("robot", "follower_1"), moving=("follower_1",))
    _running_job(b, hub, world, clock)
    b.eyes([HAND], t=clock.t)
    assert not hub.estop and "follower_1" in hub.arm_stops and hub.arms["follower_a"].stopped
    assert "팔 1을 멈췄어요" in said[-1]
    assert any("팔 1" in s["t"] for s in b.log.steps() if s["k"] == "see")
    finish(b, hub)
    assert results(b)[-1] == "ESTOP" and "비키면" in said[-1]
    for i in range(3):
        assert "follower_1" in hub.arm_stops, i
        b.eyes([], t=clock.t)  # 손이 안 보임
    assert "follower_1" not in hub.arm_stops and not hub.arms["follower_a"].stopped
    assert "이어 할게요" in said[-1]  # 풀리면 하던 명령을 이어 간다 (12/08)
    assert not hub.estop
    b.stop()
    finish(b, hub)


def test_keep_going_robot_zone_hand_stops_nothing(b, hub, world, clock, said):
    """12/16 사용자 (정지는 Pico): hand_stops 를 끄면 로봇 구역 손에도 팔을 세우지 않는다."""
    b.hand_stops = False
    _zones(b, _view("robot", "follower_1"), moving=("follower_1",))
    _running_job(b, hub, world, clock)
    b.eyes([HAND], t=clock.t)
    assert not hub.estop and not hub.arm_stops and not hub.arms["follower_a"].stopped
    assert b._assembly_guard("follower_1") is None
    b.stop()
    finish(b, hub)


def test_keep_going_stale_hand_detection_stops_nothing(b, hub, world, clock, said):
    b.hand_stops = False
    world.wait_cancel = True
    voice(b, ROBOT, clock)
    voice(b, "응", clock)
    clock.t += 4.5  # 실행 중 손 감지가 안 돎
    b.tick()
    assert not hub.estop and not hub.arms["follower_a"].stopped
    b.stop()
    finish(b, hub)


# ---------------- 손 정지가 풀리면 이어 가기 (12/08 사용자 결정: 묻지 않고) ----------------
def _fresh(world, clock):
    """손이 비킨 뒤 찍은 작업대 화면 (이어 가기는 이 화면을 기다린다, F11)."""
    if world.ws is not None:
        world.ws = dict(world.ws, timestamp=clock.t + 1)


def _hand_stop_then_clear(b, hub, world, clock, n_clear=3):
    _zones(b, _view("robot", "follower_1"), moving=("follower_1",))
    _running_job(b, hub, world, clock)
    b.eyes([HAND], t=clock.t)
    finish(b, hub)
    world.wait_cancel = False  # 이어 가는 실행은 끝까지 간다
    b.beat()  # 화면이 살아 있다
    _fresh(world, clock)
    for _ in range(n_clear):
        b.eyes([], t=clock.t)


def test_resume_after_hand_stop_runs_the_rest_without_asking(b, hub, world, clock, said):
    _hand_stop_then_clear(b, hub, world, clock)
    assert b.question is None  # 묻지 않음
    finish(b, hub)
    assert world.run_calls == [PLAN["steps"], PLAN["steps"]]
    assert results(b)[-1] == "OK" and said[-1] == "다 했어요."
    assert len(world.gate_calls) >= 3  # 이어 갈 때도 지금 작업대로 다시 검사


def test_resume_skips_steps_that_already_finished(b, hub, world, clock, said):
    two = [
        {"skill": "pick_place", "object_id": "T", "slot_id": "S1"},
        {"skill": "pick_place", "object_id": "L", "slot_id": "S3"},
    ]
    world.plan = dict(PLAN, steps=two)
    world.ws = dict(WS, objects=[{"id": "T", "slot_id": "H1"}, {"id": "L", "slot_id": "S2"}])

    def first_ok_then_stop(steps, ws, arms, cancelled):
        world.run_calls.append(list(steps))
        t = time.time()
        if len(world.run_calls) == 1:  # 첫 단계는 끝내고 둘째 단계에서 손 정지
            while not cancelled() and time.time() < t + 3:
                time.sleep(0.01)
            return [SkillResult("SUCCESS", None, {}, t, t),
                    SkillResult("HOLD", "ESTOP", {"reason": "정지"}, t, time.time())]  # fmt: skip
        return [SkillResult("SUCCESS", None, {}, t, time.time()) for _ in steps]

    b.parts = dataclasses.replace(b.parts, run_steps=first_ok_then_stop)
    _hand_stop_then_clear(b, hub, world, clock)
    finish(b, hub)
    assert world.run_calls[-1] == two[1:]  # 끝난 첫 단계는 다시 하지 않는다


def test_new_words_cancel_the_resume(b, hub, world, clock, said):
    _zones(b, _view("robot", "follower_1"), moving=("follower_1",))
    _running_job(b, hub, world, clock)
    b.eyes([HAND], t=clock.t)
    finish(b, hub)
    assert b.resume is not None
    voice(b, "안녕", clock)  # 새 말
    assert b.resume is None
    world.wait_cancel = False
    for _ in range(3):
        b.eyes([], t=clock.t)
    b.tick()
    assert len(world.run_calls) == 1  # 이어 가지 않음


def test_screen_stop_cancels_the_resume(b, hub, world, clock, said):
    _zones(b, _view("robot", "follower_1"), moving=("follower_1",))
    _running_job(b, hub, world, clock)
    b.eyes([HAND], t=clock.t)
    finish(b, hub)
    b.stop()
    assert b.resume is None


def test_resume_expires_after_the_window(b, hub, world, clock, said):
    _zones(b, _view("robot", "follower_1"), moving=("follower_1",))
    _running_job(b, hub, world, clock)
    b.eyes([HAND], t=clock.t)
    finish(b, hub)
    clock.t += br.RESUME_WINDOW_S + 1
    world.wait_cancel = False
    for _ in range(3):
        b.eyes([], t=clock.t)
    b.tick()
    assert len(world.run_calls) == 1 and b.resume is None


def test_resume_stops_after_max_tries(b, hub, world, clock, said):
    _zones(b, _view("robot", "follower_1"), moving=("follower_1",))
    _running_job(b, hub, world, clock)
    for _ in range(br.RESUME_MAX + 1):
        clock.t += br.HAND_START_S + 0.1
        assert wait_until(lambda: hub.busy())
        b.eyes([HAND], t=clock.t)
        finish(b, hub)
        b.beat()
        _fresh(world, clock)
        for _ in range(3):
            b.eyes([], t=clock.t)
        b.tick()
    assert len(world.run_calls) == br.RESUME_MAX + 1
    assert not hub.busy() and b.resume is None
    assert "다시 말해 주세요" in " ".join(said[-3:])


def _hand_stop_worker_done(b, hub, world, clock, view=None):
    """손 정지 → 작업 스레드는 끝났지만 tick(결과 기록) 전."""
    _zones(b, view or _view("robot", "follower_1"), moving=("follower_1",))
    _running_job(b, hub, world, clock)
    b.eyes([HAND], t=clock.t)
    assert wait_until(lambda: hub.motion is None or hub.motion["done"])
    world.wait_cancel = False


def _clear(b, clock, n=3, world=None):
    b.beat()
    if world is not None:
        _fresh(world, clock)
    for _ in range(n):
        b.eyes([], t=clock.t)
    b.tick()


def test_r_resume_f1_new_words_before_the_result_is_recorded_cancel(b, hub, world, clock, said):
    """F1: 결과 기록(tick) 전에 새 말을 해도 옛 명령을 이어 가지 않는다."""
    _hand_stop_worker_done(b, hub, world, clock)
    voice(b, "안녕", clock)
    b.tick()
    assert b.resume is None
    _clear(b, clock)
    assert len(world.run_calls) == 1


def test_r_resume_f1_screen_stop_before_the_result_is_recorded_cancels(b, hub, world, clock, said):
    """F1: 작업이 끝난 뒤 tick 전에 ■ 정지 → 풀기를 해도 이어 가지 않는다."""
    _hand_stop_worker_done(b, hub, world, clock)
    b.stop()
    assert hub.release_all().ok
    b.tick()
    assert b.resume is None
    _clear(b, clock)
    assert len(world.run_calls) == 1


def test_r_resume_f2_no_screen_beat_waits(b, hub, world, clock, said):
    """F2: 화면 신호가 끊겼으면 이어 가지 않고 기다린다. 신호가 다시 오면 이어 간다."""
    _hand_stop_worker_done(b, hub, world, clock)
    b.tick()
    hub.last_beat = time.time() - 60  # 화면이 끊김
    for _ in range(3):
        b.eyes([], t=clock.t)
    b.tick()
    assert len(world.run_calls) == 1 and b.resume is not None
    b.beat()
    _fresh(world, clock)
    b.tick()
    finish(b, hub)
    assert len(world.run_calls) == 2


def test_r_resume_f3_handover_slot_hand_stop_does_not_resume(b, hub, world, clock, said):
    """F3: 전달 칸 손으로 세운 정지는 이어 가지 않는다 (로봇 구역 손만)."""
    view = _view("human", "follower_1", handover_arm="follower_1")
    _hand_stop_worker_done(b, hub, world, clock, view)
    b.tick()
    assert b.resume is None
    assert "다시 말해 주세요" in " ".join(said[-2:])


def test_r_resume_f5_screen_release_does_not_resume(b, hub, world, clock, said):
    """F5: 손이 비켜 저절로 풀린 게 아니라 화면에서 풀었으면 이어 가지 않는다."""
    _hand_stop_worker_done(b, hub, world, clock)
    b.tick()
    assert b.resume is not None
    b.beat()
    b.eyes([], t=clock.t)  # 한 번만 안 보임
    assert hub.release_all().ok  # 화면 풀기
    b.tick()
    assert b.resume is None and len(world.run_calls) == 1


def test_r_resume_f6_waits_for_a_fresh_world_state(b, hub, world, clock, said):
    """F6: 멈춘 뒤 작업대를 아직 못 봤으면 기다렸다가, 보이면 이어 간다."""
    _hand_stop_worker_done(b, hub, world, clock)
    b.tick()
    ws, world.ws = world.ws, None
    _clear(b, clock)
    assert len(world.run_calls) == 1 and b.resume is not None
    world.ws = ws
    _fresh(world, clock)
    b.tick()
    finish(b, hub)
    assert len(world.run_calls) == 2


def test_r_resume_f4_a_moved_piece_is_not_picked(b, hub, world, clock, said):
    """F4: 멈춘 사이 집을 조각 자리가 바뀌었으면 (같은 종류 다른 조각) 이어 가지 않는다."""
    _hand_stop_worker_done(b, hub, world, clock)
    b.tick()
    world.ws = dict(WS, objects=[{"id": "T", "slot_id": "S2"}])
    _clear(b, clock, world=world)
    assert len(world.run_calls) == 1
    assert "조각 자리가 바뀌어" in said[-1]


def test_r_resume_f8_resumes_even_if_the_stop_note_came_late(b, hub, world, clock, said):
    """F8: 작업이 먼저 끝나 job 에 "arm" 표시가 안 남아도 세운 까닭으로 이어 간다."""
    _hand_stop_worker_done(b, hub, world, clock)
    b.job["stopped"] = None
    b.tick()
    assert b.resume is not None


def test_r_resume_f9_window_counts_from_the_stop(b, hub, world, clock, said):
    """F9: 60초는 결과를 기록한 때가 아니라 팔을 세운 때부터."""
    _hand_stop_worker_done(b, hub, world, clock)
    clock.t += br.RESUME_WINDOW_S - 1
    b.tick()
    clock.t += 2
    _clear(b, clock)
    assert len(world.run_calls) == 1 and b.resume is None


def test_r_resume_f10_gate_rejects_the_changed_table(b, hub, world, clock, said):
    """F10: 이어 갈 때 바뀐 작업대를 Gate 가 막으면 움직이지 않는다."""
    _hand_stop_worker_done(b, hub, world, clock)
    b.tick()
    n = len(world.gate_calls)
    world.reject_if = lambda ws: True
    _clear(b, clock, world=world)
    assert len(world.gate_calls) == n + 1 and len(world.run_calls) == 1
    assert "다시 검사했더니" in said[-1]


def test_r_resume_f7_pose_resumes_only_arms_not_yet_there(b, clock):
    """F7: 대기 자세 · 접기를 이어 갈 때 이미 도착한 팔은 빼고 못 간 팔만."""
    p = {"standby": ("follower_1", "follower_2"), "text": "대기", "lat": {}}
    b.arm_cause = {"follower_2": (True, clock.t)}
    m = {"arms": frozenset({"follower_1", "follower_2"})}
    job = {"p": p, "m": m, "asked": 1, "steps": [], "t0": clock.t - 1,
           "gen": b.gen, "seq": b._stop_seq()}  # fmt: skip
    assert b._keep_resume(job, ["SUCCESS", "ESTOP"])
    assert b.resume["p"]["standby"] == ("follower_2",)


def test_r_resume_f3_two_arms_stopped_does_not_resume(b, clock):
    """F3: 한 작업에서 두 팔이 손 때문에 멈췄으면 이어 가지 않는다."""
    p = {"plan": PLAN, "text": ROBOT, "lat": {}}
    b.arm_cause = {"follower_1": (True, clock.t), "follower_2": (True, clock.t)}
    job = {"p": p, "m": {"arms": None}, "asked": 1, "steps": PLAN["steps"], "t0": clock.t - 1,
           "gen": b.gen, "seq": b._stop_seq(), "ws": WS}  # fmt: skip
    assert not b._keep_resume(job, ["ESTOP"])


def test_r_resume_f11_waits_for_a_frame_taken_after_the_hand_left(b, hub, world, clock, said):
    """F11: 손이 로봇 구역에 있던 때 찍은 작업대 화면으로는 이어 가지 않는다.

    그 손이 조각을 옮기거나 바꿨을 수 있다. 손이 비킨 뒤 찍은 화면이 오면 이어 간다.
    """
    _hand_stop_worker_done(b, hub, world, clock)
    b.tick()
    world.ws = dict(world.ws, timestamp=clock.t - 1)  # 손이 있던 때 화면 (풀리기 전)
    _clear(b, clock)
    assert len(world.run_calls) == 1 and b.resume is not None  # 움직이지 않고 기다림
    assert "이어 할게요" in said[-1]  # 곧 움직인다는 것을 미리 말함
    world.ws = dict(world.ws, timestamp=None)  # 시각을 모르는 화면도 쓰지 않는다
    b.tick()
    assert len(world.run_calls) == 1 and b.resume is not None
    _fresh(world, clock)  # 손이 비킨 뒤 찍은 화면
    b.tick()
    finish(b, hub)
    assert len(world.run_calls) == 2


@pytest.mark.parametrize("again", [_view("robot", "follower_1"), _view("robot", "follower_2")])
def test_r_resume_f13_a_hand_coming_back_needs_a_new_clearance(b, hub, world, clock, said, again):
    """F13: 이어 가기를 기다리는 사이 로봇 구역에 손이 다시 들어오면 앞의 '비킴' 은 무효.

    다시 release_frames 번 연속 안 보이고, 그 뒤 찍은 작업대 화면이 와야 이어 간다.
    """
    _hand_stop_worker_done(b, hub, world, clock)
    b.tick()
    world.ws = dict(world.ws, timestamp=clock.t - 1)  # 아직 새 화면 없음 → 기다림
    _clear(b, clock)
    assert b.resume is not None and "follower_1" not in hub.arm_stops
    b.judge_hands = lambda hands: [dict(again)][: len(hands)]
    clock.t += 1
    b.eyes([HAND], t=clock.t)  # 손이 다시 들어옴 (팔은 이미 풀려 있고 작업은 없음)
    clock.t += 1
    world.ws = dict(world.ws, timestamp=clock.t)  # 손이 다시 들어온 동안 찍은 화면
    b.eyes([], t=clock.t)  # 한 번만 안 보임
    b.tick()
    assert len(world.run_calls) == 1 and b.resume is not None  # 움직이지 않음
    clock.t += 1
    for _ in range(2):
        b.eyes([], t=clock.t)  # 모두 3번 연속 안 보임 → 다시 비킴
    b.tick()
    assert len(world.run_calls) == 1  # 비킨 뒤 찍은 화면이 아직 없다
    clock.t += 1
    _fresh(world, clock)
    b.tick()
    finish(b, hub)
    assert len(world.run_calls) == 2


def _eyes_in_thread(b, clock, view):
    """다른 스레드의 손 감지: hand_seen 을 먼저 적고 두뇌 잠금을 기다린다 (실제 eyes 순서)."""
    b.judge_hands = lambda hands: [dict(view)][: len(hands)]
    th = threading.Thread(target=lambda: b.eyes([HAND], t=clock.t))
    th.start()
    th.join(0.5)
    return th


def test_r_resume_f13_a_hand_seen_while_reading_the_table_blocks(b, hub, world, clock, said):
    """F13 경합: tick 이 작업대를 읽는 사이 손이 다시 들어오면 (eyes 는 잠금 대기 중) 시작 안 함."""
    _hand_stop_worker_done(b, hub, world, clock)
    b.tick()
    ws = dict(world.ws, timestamp=clock.t + 1)
    th = []

    def read():
        if not th:
            th.append(_eyes_in_thread(b, clock, _view("robot", "follower_2")))
        return ws

    b.parts = dataclasses.replace(b.parts, world_state=read)
    _clear(b, clock)
    th[0].join(2)
    assert len(world.run_calls) == 1 and b.resume is not None and b.resume["dirty"]


def test_r_resume_f13_eyes_thread_is_not_held_by_the_brain_lock(b, hub, world, clock, said):
    """F13 경합: tick 이 작업대를 읽는 사이 같은 손 감지 스레드가 '손 없음' 다음 '손' 을 낸다.

    이어 가기를 기다리는 동안 eyes 가 두뇌 잠금에 막히면 둘째 프레임(손)을 못 읽어 놓친다.
    """
    _hand_stop_worker_done(b, hub, world, clock)
    b.tick()
    ws = dict(world.ws, timestamp=clock.t + 1)
    th = []

    def frames():
        b.eyes([], t=clock.t)  # 손 없음
        b.judge_hands = lambda hands: [_view("robot", "follower_2")][: len(hands)]
        b.eyes([HAND], t=clock.t)  # 손이 다시 들어옴

    def read():
        if not th:  # tick 이 두뇌 잠금을 쥔 채 작업대를 읽는 중
            t = threading.Thread(target=frames)
            t.start()
            t.join(1.0)
            th.append(t)
        return ws

    b.parts = dataclasses.replace(b.parts, world_state=read)
    _clear(b, clock)
    th[0].join(2)
    assert len(world.run_calls) == 1 and b.resume is not None


def test_r_resume_f13_a_hand_seen_at_job_start_blocks(b, hub, world, clock, said, monkeypatch):
    """F13 경합: 이어 가기 검사를 지난 뒤 시작 전에 보인 손 — hub 시작 guard 가 막는다.

    손이 작업대를 읽기 전(known)에 보였으므로 '읽은 뒤 들어온 손' 검사로는 못 막는다.
    """
    _hand_stop_worker_done(b, hub, world, clock)
    b.tick()
    real = b._hand_block
    th = []

    def block_with_hand(*a, **kw):
        if not th:  # _start_skills 첫 손 확인 직전 (known 을 적기 전)
            th.append(_eyes_in_thread(b, clock, _view("robot", "follower_2")))
        return real(*a, **kw)

    monkeypatch.setattr(b, "_hand_block", block_with_hand)
    _clear(b, clock, world=world)
    for t in th:
        t.join(2)
    assert len(world.run_calls) == 1
    assert any("손이 다시 보여요" in s for s in said)


def test_r_resume_f14_a_stop_while_reading_the_table_cancels(b, hub, world, clock, said):
    """F14: 이어 가려고 작업대를 읽는 사이 ■ 정지 · 풀기가 끝나도 옛 명령을 시작하지 않는다."""
    _hand_stop_worker_done(b, hub, world, clock)
    b.tick()
    ws = dict(world.ws, timestamp=clock.t + 1)
    calls = []

    def read():
        if not calls:  # 처음 읽는 사이 정지 · 풀기가 hub 에서 끝남 (두뇌 잠금 밖)
            hub.stop_seq += 1
            hub.stop_done_seq = hub.stop_seq
        calls.append(1)
        return ws

    b.parts = dataclasses.replace(b.parts, world_state=read)
    _clear(b, clock)
    assert len(world.run_calls) == 1  # 움직이지 않음
    assert "정지가 눌렸어요" in said[-1]


def test_r_resume_f15_screen_release_racing_the_auto_release(
    b, hub, world, clock, said, monkeypatch
):
    """F15: 자동 풀기 직전에 화면에서 먼저 풀었으면 이어 가지 않는다.

    release_arm 은 ok 지만 이미 풀려 있던 것 (msg 가 ARM_RELEASED 가 아님).
    """
    _hand_stop_worker_done(b, hub, world, clock)
    b.tick()
    real = hub.release_arm

    def screen_first(arm_id):
        hub.arm_stops.clear()  # 화면 풀기가 먼저 끝남
        return real(arm_id)

    monkeypatch.setattr(hub, "release_arm", screen_first)
    _clear(b, clock, world=world)
    assert len(world.run_calls) == 1 and b.resume is None


def test_r_resume_f16_pose_with_a_halted_companion_arm_does_not_resume(b, clock):
    """F16: 같이 가던 팔도 못 갔는데 따라 멈춘 것인지 모르면 대기 · 접기를 이어 가지 않는다."""
    p = {"fold": ("follower_1", "follower_2"), "text": "접기", "lat": {}}
    b.arm_cause = {"follower_2": (True, clock.t)}
    m = {"arms": frozenset({"follower_1", "follower_2"})}
    job = {"p": p, "m": m, "asked": 1, "steps": [], "t0": clock.t - 1,
           "gen": b.gen, "seq": b._stop_seq()}  # fmt: skip
    assert not b._keep_resume(job, ["ESTOP", "ESTOP"])
    # 따라 멈춘 것이면 (halted) 그 팔도 손이 비킬 때 같이 풀리므로 둘 다 이어 간다 (12/13)
    t = time.time()
    own = SkillResult("HOLD", "ESTOP", {"arm": "follower_2"}, t, t)
    other = SkillResult("HOLD", "ESTOP", {"arm": "follower_1", "halted": True}, t, t)
    job["m"]["out"] = [other, own]
    assert b._keep_resume(job, ["ESTOP", "ESTOP"])
    assert b.resume["p"]["fold"] == ("follower_1", "follower_2")


def _stopped_at(run_at, status="HOLD", code="ESTOP"):
    t = time.time()
    obs = {} if run_at is None else {"run_at": run_at, "run_status": "ESTOP"}
    return SkillResult(status, code, obs, t, t)


def _plan_job(b, clock, out):
    p = {"plan": PLAN, "text": ROBOT, "lat": {}}
    b.arm_cause = {"follower_1": (True, clock.t)}
    m = {"arms": None, "out": out}
    return {"p": p, "m": m, "asked": 1, "steps": PLAN["steps"], "t0": clock.t - 1,
            "gen": b.gen, "seq": b._stop_seq(), "ws": WS}  # fmt: skip


@pytest.mark.parametrize("run_at", [None, "A 위 (집게 열기)", "A 로 내려감"])
def test_r_resume_f12_resumes_a_step_stopped_before_the_grip(b, clock, run_at):
    """F12: 집게를 닫기 전에 멈춘 단계는 처음부터 다시 해도 된다 (조각을 쥐지 않았다)."""
    assert b._keep_resume(_plan_job(b, clock, [_stopped_at(run_at)]), ["ESTOP"])


@pytest.mark.parametrize(
    "run_at", ["집게 닫기", "A 위로 들기", "B 위", "대기 자리 (쥔 채)", "그 자리에서 들기"]
)
def test_r_resume_f12_does_not_resume_once_the_piece_may_be_held(b, clock, said, run_at):
    """F12: 집게를 닫은 뒤 멈췄으면 이어 가지 않는다.

    다시 하면 첫 동작 "A 위 (집게 열기)" 가 쥔 조각을 떨어뜨린다.
    """
    assert not b._keep_resume(_plan_job(b, clock, [_stopped_at(run_at)]), ["ESTOP"])
    assert b.resume is None


def test_r_resume_f12_other_failures_are_not_retried(b, clock):
    """F12: 정지가 아닌 실패(못 잡음 등)는 손이 비켜도 조용히 다시 하지 않는다."""
    out = [_stopped_at(None, status="FAILED", code="GRASP_FAILED")]
    assert not b._keep_resume(_plan_job(b, clock, out), ["FAILED"])


def test_r_resume_timeout_is_told(b, hub, world, clock, said):
    """이어 간다고 말한 뒤 시간이 지나 그만두면 그것도 말한다."""
    _hand_stop_worker_done(b, hub, world, clock)
    b.tick()
    assert b.resume is not None
    clock.t += br.RESUME_WINDOW_S + 1
    b.tick()
    assert b.resume is None and "그만둘게요" in said[-1]


def test_d20_robot_zone_hand_near_the_idle_arm_lets_the_far_arm_work(b, hub, world, clock, said):
    _zones(b, _view("robot", "follower_2"), moving=("follower_1",))
    _running_job(b, hub, world, clock)
    b.eyes([HAND], t=clock.t)
    assert not hub.estop and hub.busy()
    b.stop()
    finish(b, hub)


@pytest.mark.parametrize(
    "setup",
    [
        lambda b: setattr(b, "judge_hands", None),  # 판단기 없음
        lambda b: setattr(b, "judge_hands", lambda hands: None),  # 판단 못 함 (보정 없음 등)
        lambda b: setattr(b, "judge_hands", lambda hands: 1 / 0),  # 판단 오류
        lambda b: setattr(b, "judge_hands", lambda hands: []),  # 손 수와 판단 수가 다름
        lambda b: setattr(b, "moving_arms", None),  # 움직이는 팔을 모름
        lambda b: setattr(b, "moving_arms", lambda: 1 / 0),
        lambda b: setattr(b, "judge_hands", lambda hands: [_view("robot", None)]),  # 팔 모름
        lambda b: setattr(b, "judge_hands", lambda hands: [_view("?", "follower_1")]),  # 구역 값
    ],
)
def test_d20_unknown_falls_back_to_stopping_all(b, hub, world, clock, said, setup):
    """손 인식이 불안정할 때의 대비책: 구역 · 가까운 팔 · 움직이는 팔 중 하나라도 모르면 다 멈춤.

    바탕: 쉬는 팔 2 가까이 로봇 구역 손 (이것만으로는 안 섬) — 모르는 것이 생기면 선다.
    """
    _zones(b, _view("robot", "follower_2"), moving=("follower_1",))
    setup(b)
    _running_job(b, hub, world, clock)
    b.eyes([HAND], t=clock.t)
    assert hub.estop and hub.arms["follower_a"].stopped
    finish(b, hub)


def test_d20_one_robot_hand_among_safe_ones_still_stops(b, hub, world, clock, said):
    _zones(b, _view("human"), _view("robot", "follower_1"), moving=("follower_1",))
    _running_job(b, hub, world, clock)
    b.eyes([HAND, HAND], t=clock.t)
    assert "follower_1" in hub.arm_stops and hub.arms["follower_a"].stopped
    finish(b, hub)


@pytest.mark.parametrize("zone", ["human", "handover_band", "robot"])
def test_d20_job_starts_with_a_known_zone_hand(b, hub, world, clock, said, zone):
    """로봇 구역 손도 시작은 막지 않는다 — Skill 이 그 손에서 가까운 팔을 빼고 고른다."""
    _zones(b, _view(zone))
    voice(b, ROBOT, clock)
    b.eyes([HAND], t=clock.t)
    voice(b, "응", clock)
    finish(b, hub)
    assert world.run_calls == [PLAN["steps"]]


def test_d20_unknown_zone_hand_still_blocks_the_start(b, hub, world, clock, said):
    _zones(b, _view("human"))
    b.judge_hands = lambda hands: None
    voice(b, ROBOT, clock)
    b.eyes([HAND], t=clock.t)
    voice(b, "응", clock)
    assert hub.motion is None and "손이 보여요" in said[-1]


def test_d20_teleop_is_not_turned_on_with_a_robot_zone_hand(b, hub, clock):
    from app.core import app_control as ac

    hub.connect_arm("leader_a", "P2")
    _zones(b, _view("robot"))
    b.eyes([HAND], t=clock.t)
    r = b.run_app(ac.AppCommand("teleop", target="a", on=True))
    assert not r.ok and "로봇 구역" in r.say and not hub.teleop.get("a")
    _zones(b, _view("human"))
    b.eyes([HAND], t=clock.t)
    assert b.run_app(ac.AppCommand("teleop", target="a", on=True)).ok


def test_d20_teleop_keeps_going_with_a_human_zone_hand(b, hub, clock, said):
    hub.connect_arm("leader_a", "P2")
    assert hub.teleop_set("a", True).ok
    _zones(b, _view("human"))
    b.eyes([HAND], t=clock.t)
    assert hub.teleop.get("a") and not hub.estop
    _zones(b, _view("robot", "follower_1"))
    b.eyes([HAND], t=clock.t)
    assert "follower_1" in hub.arm_stops and not hub.teleop.get("a") and not hub.estop


# ---------------- Codex 리뷰 (12/07) 뒤 고친 것 ----------------
@pytest.mark.parametrize(("moving", "stops"), [(("follower_1",), True), (("follower_2",), False)])
def test_hand_at_a_handover_slot_stops_the_arm_placing_there(
    b, hub, world, clock, said, moving, stops
):
    """F1: 전달 칸(사람 구역 안) 손 → 그 칸 팔이 움직이면 세운다 (D-01)."""
    _zones(b, _view("human", "follower_1", handover_arm="follower_1"), moving=moving)
    _running_job(b, hub, world, clock)
    b.eyes([HAND], t=clock.t)
    assert ("follower_1" in hub.arm_stops) is stops and not hub.estop
    if not stops:
        b.stop()
    finish(b, hub)


def test_right_after_start_a_robot_hand_stops_even_near_the_idle_arm(b, hub, world, clock, said):
    """F3 (선택 A): 시작 직후에는 명령한 팔이 관절값에 아직 안 잡혔을 수 있다 → 다 멈춤."""
    _zones(b, _view("robot", "follower_2"), moving=())
    _running_job(b, hub, world, clock, settle=False)
    b.eyes([HAND], t=clock.t)
    assert hub.estop
    assert any("막 시작" in s["t"] for s in b.log.steps() if s["k"] == "see")
    finish(b, hub)


def test_a_hand_that_came_after_the_world_state_read_blocks_the_start(b, hub, world, clock, said):
    """F2: World State 를 읽은 뒤 로봇 구역 손이 들어오면 Skill 이 모르므로 시작하지 않는다."""
    _zones(b, _view("human"))
    voice(b, ROBOT, clock)
    b.eyes([HAND], t=clock.t)
    read = b.parts.world_state

    def read_then_hand():
        ws = read()
        _zones(b, _view("robot", "follower_2"))
        b.eyes([HAND], t=clock.t)  # 읽은 뒤 들어온 손
        return ws

    b.parts.world_state = read_then_hand
    voice(b, "응", clock)
    assert hub.motion is None and world.run_calls == []
    assert "손이 들어왔어요" in said[-1]


def test_a_robot_hand_already_in_the_world_state_still_lets_the_job_start(b, hub, world, clock):
    """F2 의 반대: 읽기 전에 있던 로봇 구역 손은 Skill 이 보고 팔을 고르므로 시작한다."""
    _zones(b, _view("robot", "follower_2"))
    voice(b, ROBOT, clock)
    b.eyes([HAND], t=clock.t)
    voice(b, "응", clock)
    finish(b, hub)
    assert world.run_calls == [PLAN["steps"]]


def test_a_hand_that_moved_from_a_handover_slot_into_the_robot_zone_blocks_the_start(
    b, hub, world, clock, said
):
    """재검토 F2: 같은 팔이 막혀도 까닭이 바뀌면(전달 칸 → 로봇 구역) Skill 이 모르므로 막는다."""
    _zones(b, _view("human", "follower_1", handover_arm="follower_1"))
    voice(b, ROBOT, clock)
    b.eyes([HAND], t=clock.t)
    read = b.parts.world_state

    def read_then_move():
        ws = read()
        _zones(b, _view("robot", "follower_1"))
        b.eyes([HAND], t=clock.t)
        return ws

    b.parts.world_state = read_then_move
    voice(b, "응", clock)
    assert hub.motion is None and world.run_calls == []


def test_teleop_is_not_turned_on_with_a_hand_at_a_handover_slot(b, hub, clock):
    """재검토 NEW: 전달 칸 손도 원격조작 켜기를 막는다."""
    from app.core import app_control as ac

    hub.connect_arm("leader_a", "P2")
    _zones(b, _view("human", "follower_1", handover_arm="follower_1"))
    b.eyes([HAND], t=clock.t)
    r = b.run_app(ac.AppCommand("teleop", target="a", on=True))
    assert not r.ok and "전달 칸" in r.say and not hub.teleop.get("a")


# ---------------- 작업 3.5: 질문에는 말로만 대답 ----------------
def _answering(world, said_text="V 조각은 S1 칸에 있어요."):
    calls = []

    def answer(text, ctx):
        calls.append((text, ctx))
        if text.endswith("?"):
            return {"text": said_text, "ms": 12, "route": "llm"}
        return None

    parts = world.parts()
    parts.answer = answer
    return parts, calls


def test_question_is_answered_without_planner_gate_or_motion(hub, world, clock, said):
    parts, calls = _answering(world)
    b = br.Brain(hub, parts, config=from_dict(None), speak=said.append, clock=clock,
                 spawn=lambda fn: fn())  # fmt: skip
    b.eyes([], t=clock.t)
    voice(b, "V 조각 어디 있어?", clock)
    assert said[-1] == "V 조각은 S1 칸에 있어요."
    assert world.plan_calls == [] and world.gate_calls == [] and world.run_calls == []
    assert hub.motion is None and b.question is None
    assert results(b)[-1] == "ANSWER"
    assert calls[0][1]["world_state"] == world.ws  # 대답 부품도 지금 작업대 상태를 받는다


def test_command_still_goes_to_planner_when_answer_part_says_none(hub, world, clock, said):
    parts, calls = _answering(world)
    b = br.Brain(hub, parts, config=from_dict(None), speak=said.append, clock=clock,
                 spawn=lambda fn: fn())  # fmt: skip
    b.eyes([], t=clock.t)
    voice(b, ROBOT, clock)
    assert world.plan_calls == [ROBOT] and "괜찮으세요" in said[-1]


def test_answer_tells_what_robot_is_doing(hub, world, clock, said):
    parts, calls = _answering(world)
    b = br.Brain(hub, parts, config=from_dict(None), speak=said.append, clock=clock,
                 spawn=lambda fn: fn())  # fmt: skip
    b.eyes([], t=clock.t)
    voice(b, "뭐 하고 있어?", clock)
    assert "doing" in calls[0][1]  # 지금 하는 일 (없으면 빈 글자)


def test_default_parts_have_no_answer_so_old_brains_are_unchanged(b, world, clock, said):
    voice(b, "V 조각 어디 있어?", clock)
    assert world.plan_calls == ["V 조각 어디 있어?"]


# ---------------- 소리로 내는 말 · 화면에만 두는 말 (12/08 사용자 결정) ----------------
def test_questions_and_safety_stops_are_spoken_and_logged(b, hub, world, clock, said):
    voice(b, ROBOT, clock)
    assert said == [b.question["prompt"]] == shown(b)  # 질문은 반드시 소리
    voice(b, "응", clock)
    finish(b, hub)
    assert said[-1] == "다 했어요."
    b.stop()
    assert said[-1] == "멈췄어요." == shown(b)[-1]


def test_internal_notices_are_captions_only(b, hub, world, clock, said):
    voice(b, ROBOT, clock)
    prompt = b.question["prompt"]
    b.hear(br.Utterance("응", "voice", started_at=b.question["asked_t"] - 0.2))
    assert "질문이 나오기 전" in shown(b)[-1] and said == [prompt]
    voice(b, "기록 보여 줘", clock)  # 제안 취소 + 앱 조작 결과
    assert any("앞의 제안" in t for t in shown(b)) and said == [prompt]
    voice(b, "다 했어", clock)  # 사람이 건 말의 대답은 소리로 (12/11 병합: main 의 시연용 대답)
    reply = said[-1]
    assert "수고하셨어요" in reply and said == [prompt, reply]
    b.stop()
    b.release()
    assert "정지 풀림" in shown(b)[-1] and said == [prompt, reply, "멈췄어요."]
    # 진행 기록에는 소리를 안 낸 말도 남는다
    logged = " ".join(s["t"] for s in b.log.steps())
    assert all(w in logged for w in ("질문이 나오기 전", "앞의 제안", "수고하셨어요", "정지 풀"))


def test_reject_is_spoken(b, hub, world, clock, said):
    world.reject_if = lambda ws: True
    voice(b, ROBOT, clock)
    assert said == ["칸이 찼어요"]


def test_torque_question_is_spoken_but_its_result_is_not(b, hub, clock, said):
    voice(b, "팔 1 토크 꺼 줘", clock)
    prompt = b.question["prompt"]
    assert said == [prompt]
    voice(b, "응", clock)
    assert hub.arms["follower_a"].torque_on is False
    assert len(shown(b)) == 2 and said == [prompt]


def test_hand_release_notice_is_caption_only(b, hub, world, clock, said):
    _zones(b, _view("robot", "follower_1"), moving=("follower_1",))
    _running_job(b, hub, world, clock)
    b.eyes([HAND], t=clock.t)
    assert "팔 1을 멈췄어요" in said[-1]  # 안전 정지는 소리
    finish(b, hub)
    b.resume = None  # 이어 가지 않는 경우
    before = list(said)
    for _ in range(3):
        b.eyes([], t=clock.t)
    assert "follower_1" not in hub.arm_stops
    assert "정지를 풀었어요" in shown(b)[-1] and said == before


@pytest.mark.parametrize("words", ["토크 꺼 줘", "원격조작 켜 줘"])
def test_app_request_for_missing_target_is_spoken(b, clock, said, words):
    voice(b, words, clock)
    assert "말해 주세요" in shown(b)[-1] and said == [shown(b)[-1]]  # 사람이 다시 말해야 함


@pytest.mark.parametrize("error", [RuntimeError("검사 중 오류"), FileNotFoundError("파일 없음")])
def test_pipeline_error_is_spoken_short_and_guidance_is_caption_only(b, world, clock, said, error):
    world.plan_error = error
    voice(b, ROBOT, clock)
    assert said == ["명령을 처리하지 못했어요. 다시 말해 주세요."]
    assert "계획 모델을 확인" in shown(b)[-1]  # 개발자용 안내는 자막에만


def test_handover_clarification_replans_and_requires_confirmation(b, world, clock):
    b._after_plan(
        "줘",
        {
            "plan": {"decision": "ask"},
            "v": "ASK",
            "at": 2,
            "code": "AMBIGUOUS",
            "msg": "어떤 걸 드릴까요?",
            "lat": {"asr": None, "plan": 0, "gate": 0},
        },
    )
    assert b.question["kind"] == "target"
    qid = b.question["qid"]
    assert b.hear(br.Utterance("노란색", "text", seen_q=qid - 1)) == "ignored"
    assert voice(b, "응", clock) == "answer"
    assert b.question["kind"] == "target"
    assert voice(b, "아니, 노란색으로", clock) == "robot"
    assert world.gate_calls[-1]["text"] == "노란색 줘"
    assert b.question["kind"] == "plan"
    assert not world.run_calls


def _ask_back(b, text, msg):
    b._after_plan(
        text,
        {
            "plan": {"decision": "ask"},
            "v": "ASK",
            "at": 2,
            "code": "AMBIGUOUS",
            "msg": msg,
            "lat": {"asr": None, "plan": 0, "gate": 0},
        },
    )


def test_choice_question_takes_a_short_answer(b, world, clock):
    """시연 대화 12/10: "어느 것을 드릴까요? (A, B)" → "왼쪽 나사" 를 앞 말에 이어 다시 계획한다."""
    _ask_back(b, "나사 조각 줘", "어느 것을 드릴까요? (A 조각, B 조각)")
    assert b.question["kind"] == "target"
    assert voice(b, "왼쪽 나사", clock) == "robot"
    assert world.gate_calls[-1]["text"] == "왼쪽 나사 줘"
    assert not world.run_calls


def test_slot_question_takes_a_slot_answer(b, world, clock):
    _ask_back(b, "보라 조각 놔 줘", "어느 칸에 놓을까요?")
    assert voice(b, "S4", clock) == "robot"
    assert world.gate_calls[-1]["text"] == "보라 조각 놔 줘 S4"


def test_unrelated_talk_after_a_choice_question_is_not_joined(b, world, clock):
    _ask_back(b, "나사 조각 줘", "어느 것을 드릴까요? (A 조각, B 조각)")
    voice(b, "고마워", clock)
    assert not any(c["text"].endswith("고마워 줘") for c in world.gate_calls)


def test_confirm_question_names_the_piece_not_the_skill():
    said = br._describe([{"skill": "hand_over", "args": {"object_id": "soma_v"}}])
    assert said == "빨간 V 조각을 건네 드릴게요"
    assert "pick_place" not in br._describe([{"skill": "pick_place", "args": {}}])


def test_color_gate_tells_the_real_reason():
    """색만 말했는데 조각이 안 보이면 '한 번 더 말해 주세요' 가 아니라 실제 이유를 말한다."""
    calls = []

    def gate(text, plan, **kw):
        calls.append((text, kw.get("check_mentions")))
        if kw.get("check_mentions"):
            return {"v": "ASK", "code": "AMBIGUOUS", "msg": "한 번 더"}
        return {"v": "ASK", "code": "OBJECT_NOT_VISIBLE", "msg": "T 조각이 지금 안 보여요"}

    world = {"soma_t": {"color": "노랑"}}
    g = br._gate_color_words(gate, "노랑 줘", {}, world, {"check_mentions": True})
    assert g["msg"] == "T 조각이 지금 안 보여요"
    assert all(t == "노랑 줘" for t, _ in calls)  # 바꾼 말로는 검사하지 않음


@pytest.mark.parametrize(
    ("base", "prompt", "frag", "want"),
    [
        ("손바닥에 줘", "어떤 걸 드릴까요?", "왼쪽 나사", "왼쪽 나사 손바닥에 줘"),  # 조건 남김
        ("놓아 주세요", "어떤 조각을 어느 칸에 놓을까요?", "보라 조각", None),  # 두 가지 질문
        ("T 조각 줘", "어느 칸에 있는 것을 드릴까요?", "S4", None),  # 출발 칸 질문
        ("조각 줘", "어떤 걸 드릴까요?", "써스데이 노란 거", None),  # 새로 부른 말
        ("S7에 놔 줘", "어떤 물건을 S7에 놓을까요?", "보라 조각", "보라 조각 S7에 놔 줘"),
    ],
)
def test_join_target_keeps_conditions_and_skips_unclear_questions(base, prompt, frag, want):
    """Codex 12/10: 앞 말의 조건을 버리거나 질문의 종류를 바꾸지 않는다."""
    assert br._join_target({"text": base, "prompt": prompt}, frag) == want


def test_old_choice_question_is_not_joined(b, world, clock):
    _ask_back(b, "나사 조각 줘", "어느 것을 드릴까요? (A 조각, B 조각)")
    clock.t += 40  # 되묻기 30초가 지난 뒤
    voice(b, "왼쪽 나사", clock)
    assert not any(c["text"] == "왼쪽 나사 줘" for c in world.gate_calls)


def test_confirm_uses_steps_not_planner_words():
    plan = {"reply": "soma_v는 남겨 두고 다른 조각을 드릴게요", "steps": [
        {"skill": "hand_over", "args": {"object_id": "soma_v"}}]}  # fmt: skip
    assert br._spoken(plan) == "빨간 V 조각을 건네 드릴게요"


# ---------------- 12/11 main 병합 Codex 리뷰 ----------------
def test_slot_question_color_answer_is_not_turned_into_handover(b, world, clock):
    """ "어느 칸에 놓을까요?" 에 색만 대답하면 '노란색 줘' (건네기) 로 바꾸지 않는다 (F1)."""
    _ask_back(b, "보라 조각 놔 줘", "어느 칸에 놓을까요?")
    voice(b, "노란색", clock)
    assert not any(c["text"] == "노란색 줘" for c in world.gate_calls)


@pytest.mark.parametrize("words", ["지금 정지 상태야?", "조립 몇 단계야?"])
def test_status_question_drops_pending_motion(b, clock, words):
    """상태를 묻는 말도 새 말이다 — 기다리던 질문 · 이어 가기 · 다시 집기는 버린다 (F2)."""
    voice(b, ROBOT, clock)
    assert b.question["kind"] == "plan"
    b.resume = {"arm": "follower_1"}
    b.regrasp = {"arm": "follower_1"}
    assert voice(b, words, clock) == "app"
    assert b.question is None and b.resume is None and b.regrasp is None


def test_voice_release_result_is_spoken(b, hub, clock, said):
    """말로 정지를 풀면 결과도 소리로 알린다 — 화면을 안 보고 있을 수 있다 (F4)."""
    voice(b, "멈춰", clock)
    voice(b, "정지 풀어", clock)
    before = len(said)
    voice(b, "응", clock)
    assert not hub.estop and len(said) > before


@pytest.mark.parametrize("words", ["지금 정지 상태야?", "조립 몇 단계야?"])
def test_status_question_before_the_result_is_recorded_cancels(b, hub, world, clock, words):
    """손 정지로 끝난 작업의 결과 기록(tick) 전에 상태를 물어도 이어 가지 않는다 (재검토 F2)."""
    _hand_stop_worker_done(b, hub, world, clock)
    voice(b, words, clock)
    b.tick()
    assert b.resume is None
    _clear(b, clock, world=world)
    assert len(world.run_calls) == 1


def test_source_slot_question_color_answer_is_not_turned_into_handover(b, world, clock):
    """ "어느 칸에 있는 것을 드릴까요?" 에 색만 대답해도 건네기로 바꾸지 않는다 (재검토 F1)."""
    _ask_back(b, "T 조각 줘", "어느 칸에 있는 것을 드릴까요?")
    voice(b, "노란색", clock)
    assert not any(c["text"] == "노란색 줘" for c in world.gate_calls)


def test_hand_time_is_written_after_the_new_hand_list(hub, world, clock, said):
    """Codex R-F2 (12/11): 구역 판단 동안에는 손 시각이 옛 값 — 옛 손 목록(· 손바닥)이 새 시각으로
    신선해 보이지 않는다. 새 목록과 새 시각은 판단이 끝난 뒤 함께 바뀐다."""
    b = make(hub, world, clock, said)
    old_t, old_seen = b.hand_at, b.hand_seen
    during = {}

    def judge(hands):
        during["at"], during["seen"] = b.hand_at, b.hand_seen
        return [_view("human")][: len(hands)]

    b.judge_hands = judge
    b.moving_arms = lambda: set()
    clock.t += 1.0
    b.eyes([(1, 2)], t=clock.t)
    assert during == {"at": old_t, "seen": old_seen}
    assert b.hand_at == clock.t and b.hand_seen[0] == [(1, 2)]
