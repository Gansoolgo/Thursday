# ruff: noqa: F811
"""한방 v2 B6(두뇌 brain.py) Codex 리뷰 R10 회귀 테스트. 가짜 부품은 test_brain_v2 것."""

import threading
import time

from test_brain_v2 import (  # noqa: F401 — 같은 가짜 부품 · 도우미를 쓴다
    PLAN,
    ROBOT,
    World,
    b,
    clock,
    finish,
    hub,
    make,
    results,
    said,
    voice,
    wait_until,
    world,
)

from app.core import app_control as ac
from app.core import brain as br
from app.core.config_v2 import from_dict
from app.core.types import SkillResult

HAND = {"u": 1, "v": 1, "depth_mm": None}


def deferred(hub, world, clock, said):
    """계획을 나중에 돌리는 두뇌 (생각 중인 상태를 만든다)."""
    later: list = []
    b = br.Brain(
        hub,
        world.parts(),
        config=from_dict(None),
        speak=said.append,
        clock=clock,
        spawn=later.append,
    )
    b.eyes([], t=clock.t)
    return b, later


def test_stop_between_question_and_yes_blocks_the_start_even_if_released(b, hub, world, clock):
    """F1: 질문 뒤에 ■ 정지가 있었고 그 사이 풀렸으면, '응' 으로 옛 계획을 시작하지 않는다."""
    voice(b, ROBOT, clock)
    hub.stop_all()  # 정지가 허브를 먼저 세웠고 (두뇌 잠금은 아직 기다리는 중)
    assert hub.release_all().ok  # 그 사이 정지가 풀렸다
    voice(b, "응", clock)
    assert hub.motion is None and world.run_calls == []


def test_automatic_stop_discards_the_waiting_question(b, hub, world, clock):
    """F2: 손 감지 같은 자동 정지도 기다리던 질문을 버린다 (풀린 뒤 '응' 으로 되살아나지 않게)."""
    hub.connect_arm("leader_a", "P2")
    voice(b, ROBOT, clock)
    assert hub.teleop_set("a", True).ok
    b.eyes([HAND], t=clock.t)  # 손이 보여 원격조작 팔 정지
    assert hub.estop
    b.eyes([], t=clock.t)
    assert hub.release_all().ok
    assert b.question is None
    voice(b, "응", clock)
    assert hub.motion is None and world.run_calls == []


def test_a_command_heard_before_the_stop_is_not_run_after_it(b, hub, world, clock):
    """F3: 정지 전에 말하기 시작한 명령은 정지 뒤에 인식돼도 실행하지 않는다."""
    t0 = clock.t
    clock.t += 1.0
    b.stop("screen")
    clock.t += 1.0
    assert hub.release_all().ok
    got = b.hear(br.Utterance(ROBOT, "voice", started_at=t0))
    assert got == "ignored"
    assert world.plan_calls == []


class SlowRecorder:
    """stop() 이 오래 걸리는 가짜 녹화기."""

    recording = True

    def __init__(self):
        self.gate = threading.Event()
        self.entered = threading.Event()

    def stop(self):
        self.entered.set()
        self.gate.wait(5)
        return {"seconds": 1, "lines": 1}

    def start(self):
        return {"ok": True, "msg": "ok", "dir": "x"}

    def photo(self):
        return {"ok": True, "msg": "ok"}

    def status(self):
        return {"recording": False}


def test_record_stop_does_not_hold_the_brain_lock_so_tick_can_stop_the_arms(
    hub, world, clock, said
):
    """F4: 녹화 끝내기가 오래 걸려도 tick(손 감지 감시)이 두뇌 잠금을 기다리지 않는다."""
    rec = SlowRecorder()
    b = br.Brain(
        hub, world.parts(), config=from_dict(None), speak=said.append, clock=clock,
        spawn=lambda fn: fn(), recorder=rec,
    )  # fmt: skip
    b.eyes([], t=clock.t)
    t = threading.Thread(target=lambda: b.run_app(ac.AppCommand("record_stop")), daemon=True)
    t.start()
    try:
        assert rec.entered.wait(2)
        t0 = time.time()
        b.tick()
        assert time.time() - t0 < 1.0
    finally:
        rec.gate.set()
        t.join(3)


def test_teleop_needs_fresh_hand_detection_to_start_and_to_continue(b, hub, clock):
    """F5: 손 감지가 안 돌면 원격조작을 켜지 않고, 켜진 뒤 멈추면 세운다."""
    hub.connect_arm("leader_a", "P2")
    clock.t += 10  # 마지막 손 감지가 오래됐다
    r = b.run_app(ac.AppCommand("teleop", target="a", on=True))
    assert not r.ok and not hub.teleop.get("a")
    b.eyes([], t=clock.t)  # 손 감지가 돈다
    assert b.run_app(ac.AppCommand("teleop", target="a", on=True)).ok
    assert hub.teleop.get("a")
    clock.t += 10  # 켜진 채 손 감지가 멈췄다
    b.tick()
    assert hub.estop and not hub.teleop.get("a")


def test_confirmation_shows_the_checked_steps_not_a_contradicting_reply(b, hub, world, clock, said):
    """F6: 계획기의 reply 가 단계와 다르면 묻는 말은 실제 단계(S3)에서 만든다."""
    world.plan = dict(PLAN, reply="T 조각을 S1 칸에 놓을게요")
    voice(b, ROBOT, clock)
    asked = b.question["prompt"]
    assert "S3" in asked and "S1" not in asked
    assert "괜찮으세요" in asked


def test_a_plan_whose_checked_steps_changed_must_be_asked_again(b, hub, world, clock, said):
    """F6: 확인 뒤 다시 검사한 동작이 달라졌으면(다른 칸) 그대로 실행하지 않는다."""
    voice(b, ROBOT, clock)
    other = {"steps": [{"skill": "pick_place", "args": {"object_id": "T", "slot_id": "S1"}}]}
    b.parts.gate = lambda text, plan, **kw: {"v": "OK", "checked": other}
    voice(b, "응", clock)
    assert hub.motion is None and world.run_calls == []
    assert "달라" in said[-1]


def test_a_stopped_job_is_not_recorded_as_success(b, hub, world, clock, said):
    """F7: 정지가 걸린 작업의 마지막 단계가 SUCCESS 를 돌려줘도 결과는 정지다."""
    gate = threading.Event()

    def slow(steps, ws, arms, cancelled):
        gate.wait(3)
        t = time.time()
        return [SkillResult("SUCCESS", None, {}, t, t) for _ in steps]

    b.parts.run_steps = slow
    voice(b, ROBOT, clock)
    voice(b, "응", clock)
    assert wait_until(lambda: b.job is not None)
    b.stop("screen")
    gate.set()
    finish(b, hub)
    assert results(b)[-1] != "OK"
    assert "다 했어요" not in said[-1]


def test_hand_freshness_is_false_when_the_clock_jumps_backwards(b, clock):
    """F8: 시계가 거꾸로 가면 (음수 경과) 손 감지가 신선하다고 믿지 않는다."""
    assert b._hand_fresh()
    clock.t -= 100
    assert not b._hand_fresh()


def test_answer_to_an_already_closed_question_is_ignored(b, hub, world, clock):
    """F9: 이미 닫힌 질문 번호(seen_q)를 단 글자 '응' 은 새 명령이 되지 않는다."""
    voice(b, ROBOT, clock)
    qid = b.question["qid"]
    assert b.cancel_question(qid)
    n = len(world.plan_calls)
    got = b.hear(br.Utterance("응", "text", seen_q=qid))
    assert got == "ignored" and len(world.plan_calls) == n


def test_no_tidy_offer_while_a_plan_is_being_made(hub, world, clock, said):
    """F12: 계획을 만드는 중에는 먼저 정리를 묻지 않는다."""
    b, later = deferred(hub, world, clock, said)
    assert b.hear(br.Utterance(ROBOT, "text")) == "robot" and later  # 계획이 아직 안 끝남
    world.ws = {
        "objects": [{"id": "T", "slot_id": "H1"}],
        "slots": {"H1": {"zone": "handover", "occupied_by": "T"}},
        "valid": True,
        "timestamp": 1,
    }
    b._tidy_reason = lambda ws: "정리할 것이 있어요."  # 이유가 있어도 묻지 않아야 한다
    clock.t += br.NUDGE_IDLE_S + 1
    for ts in (2, 3, 4):
        world.ws = dict(world.ws, timestamp=ts)
        b.tick()
    assert b.question is None


def test_a_plan_is_not_confirmed_when_the_table_state_is_unknown(b, hub, world, clock, said):
    """F13: 칸 상태를 모르면 '괜찮으세요?' 로 묻지 않고 바로 보류를 알린다."""
    world.ws = None
    voice(b, ROBOT, clock)
    assert b.question is None
    assert said[-1] == "잠시 뒤 다시 요청해 주세요."


def test_a_discarded_plan_does_not_overwrite_the_current_state(hub, world, clock, said):
    """F14: 정지로 버려진 계획이 뒤늦게 끝나도 진행 상태(fsm · 단계)를 되돌리지 않는다."""
    b, later = deferred(hub, world, clock, said)
    b.hear(br.Utterance(ROBOT, "text"))
    b.stop("screen")
    assert b.snapshot()["fsm"] == "ESTOP"
    for fn in later:
        fn()
    snap = b.snapshot()
    assert snap["fsm"] == "ESTOP" and snap["stage"] != "계획"
