# ruff: noqa: F811, F401  (test_brain_v2 의 fixture 를 가져다 쓴다)
"""맡긴 정리를 두뇌에 연결 (시나리오 F1, 작업 2.5) — 가짜 부품으로. 실제 팔은 움직이지 않는다.

시험 이름의 A12 ~ A18 은 계획 docs/plan/proposals/2026-12-09_scenario-1-2.md 1-1 표 번호.
"""

import dataclasses
import threading
import time

import pytest
from test_brain_v2 import (
    HAND,
    _zones,
    clock,
    finish,
    hub,
    make,
    said,
    voice,
    wait_until,
    world,
)

from app.core import brain as br
from app.core import errand as er
from app.core.types import SkillResult

ERRAND = "다녀올게, 정리해 둬"


def _layout(world, pieces):
    """정리 계산 가짜: 아직 성공적으로 옮기지 않은 조각만 제안한다 (작업대가 바뀐 것처럼)."""
    moved: set[str] = set()
    world.moved = moved

    def propose(ws):
        steps = [
            {"skill": "pick_place", "object_id": o, "slot_id": s}
            for o, s in pieces
            if o not in moved
        ]
        return {"steps": steps, "moves": len(steps), "preview": False, "message": "",
                "skip_reasons": dict(getattr(world, "skips", {}))}  # fmt: skip

    world.layout.propose = propose
    fail = set()
    world.fail = fail

    def run_steps(steps, ws, arms, cancelled):
        world.run_calls.append(list(steps))
        t = time.time()
        oid = steps[0]["args"]["object_id"]
        if oid in fail:
            return [SkillResult("FAILED", "PLACE_MISMATCH", {"reason": "칸 밖에 놓임"}, t, t)]
        moved.add(oid)
        return [SkillResult("SUCCESS", None, {}, t, t)]

    world.run_steps = run_steps


def _beat(b, hub, world, clock, hands=(), n=1):
    """n 번: 새 작업대 판단 · 손 감지 · 두뇌 tick (도는 작업이 있으면 끝날 때까지)."""
    for _ in range(n):
        clock.t += 0.5
        world.ws = dict(world.ws, timestamp=clock.t)
        b.eyes(list(hands), t=clock.t)
        b.tick()
        assert wait_until(lambda: hub.motion is None or hub.motion["done"])
        b.tick()


@pytest.fixture
def eb(hub, world, clock, said):
    _layout(world, [("soma_t_0", "S1"), ("soma_l_0", "S2")])
    # 화면 신호(heartbeat)는 없는 시험 — 시나리오 장치(FlowRig)와 같이 끈다
    b = make(hub, world, clock, said, confirm_commands=False)
    b.cfg = dataclasses.replace(b.cfg, heartbeat_s=None)
    return b


def test_a12_errand_tidies_without_asking_and_reports_when_back(eb, hub, world, clock, said):
    assert voice(eb, ERRAND, clock) == "errand"
    assert eb.question is None and world.plan_calls == []  # 계획기로 가지 않음 · 묻지 않음
    assert "넣어 둘게요" in said[-1]
    _beat(eb, hub, world, clock, n=12)
    assert [c[0]["args"]["object_id"] for c in world.run_calls] == ["soma_t_0", "soma_l_0"]
    assert all(len(c) == 1 for c in world.run_calls)  # 한 번에 한 단계
    assert not any("다 했어요" in s for s in said)  # 사람이 없는 동안은 말하지 않음
    n = len(said)
    _zones(eb, {"x_mm": 100.0, "y_mm": 100.0, "zone": "human", "arm": None,
                "handover_arm": None})  # fmt: skip
    _beat(eb, hub, world, clock, hands=[HAND])  # 사람이 돌아옴
    assert len(said) == n + 1
    assert "T 조각 · L 조각을 칸 1 · 칸 2에 넣었어요" in said[-1]
    assert eb.errand is None
    _beat(eb, hub, world, clock, hands=[HAND], n=3)
    assert len(said) == n + 1  # 한 번만


def test_a12_tidy_words_alone_run_right_away(eb, hub, world, clock, said):
    """정리 말만 하면 맡긴 정리가 아니라 사람이 시킨 일 — 묻지 않고 바로 (D-18, #249)."""
    world.plan = {"decision": "act", "steps": [{"skill": "optimize_layout", "args": {}}],
                  "reply": ""}  # fmt: skip
    assert voice(eb, "정리해 줘", clock) == "robot"
    assert eb.errand is None and eb.question is None and "S1 로 옮기면" in said[-1]
    finish(eb, hub)
    assert world.run_calls


def test_a13_waits_until_the_table_is_still(eb, hub, world, clock, said):
    voice(eb, ERRAND, clock)
    _beat(eb, hub, world, clock, n=br.NUDGE_STABLE - 1)
    assert world.run_calls == []
    world.ws = dict(world.ws, objects=[{"id": "soma_p_0", "slot_id": None}])  # 조각을 더 놓음
    _beat(eb, hub, world, clock, n=br.NUDGE_STABLE - 1)
    assert world.run_calls == []  # 바뀐 뒤 다시 셈
    _beat(eb, hub, world, clock)
    assert len(world.run_calls) == 1


def test_a14_robot_zone_hand_waits_instead_of_refusing(eb, hub, world, clock, said):
    _zones(eb, {"x_mm": 100.0, "y_mm": 300.0, "zone": "robot", "arm": "follower_1",
                "handover_arm": None})  # fmt: skip
    voice(eb, ERRAND, clock)
    n = len(said)
    _beat(eb, hub, world, clock, hands=[HAND], n=8)
    assert world.run_calls == [] and len(said) == n and eb.errand.ended is None
    _beat(eb, hub, world, clock, n=br.NUDGE_STABLE)  # 손이 빠짐
    assert len(world.run_calls) == 1


def test_a16_failed_piece_is_left_and_the_rest_continue(eb, hub, world, clock, said):
    world.fail.add("soma_t_0")
    voice(eb, ERRAND, clock)
    _beat(eb, hub, world, clock, n=14)
    assert [c[0]["args"]["object_id"] for c in world.run_calls] == ["soma_t_0", "soma_l_0"]
    assert not any("끝내지 못했어요" in s for s in said)
    voice(eb, "다녀왔어", clock)  # 새 말 → 맡김 끝, 결과 먼저
    words = next(s for s in said if "넣었어요" in s)
    assert "L 조각을 칸 2에 넣었어요" in words and "T 조각은 넣지 못했어요" in words


def test_a17_stop_cancels_the_errand(eb, hub, world, clock, said):
    voice(eb, ERRAND, clock)
    voice(eb, "멈춰", clock)
    _beat(eb, hub, world, clock, n=8)
    assert world.run_calls == []
    assert any("멈춤으로 그만뒀어요" in s for s in said)
    assert eb.errand is None


def test_expired_errand_does_not_move(eb, hub, world, clock, said):
    voice(eb, ERRAND, clock)
    clock.t += er.ERRAND_TTL_S + 1
    _beat(eb, hub, world, clock, n=6)
    assert world.run_calls == []
    _zones(eb, {"x_mm": 0.0, "y_mm": 0.0, "zone": "human", "arm": None, "handover_arm": None})
    _beat(eb, hub, world, clock, hands=[HAND])
    assert "10분이 지나서" in said[-1]


def test_gate_reject_does_not_move_and_is_reported(eb, hub, world, clock, said):
    world.reject_if = lambda ws: True
    voice(eb, ERRAND, clock)
    _beat(eb, hub, world, clock, n=10)
    assert world.run_calls == []
    voice(eb, "다녀왔어", clock)
    words = next(s for s in said if "넣지 못했어요" in s)
    assert "T 조각" in words and "L 조각" in words and "칸이 찼어요" in words


def test_a11_unreachable_piece_is_told_when_back(eb, hub, world, clock, said):
    world.skips = {"soma_p_0": "팔이 닿지 않는 곳에 있음"}
    voice(eb, ERRAND, clock)
    _beat(eb, hub, world, clock, n=14)
    voice(eb, "다녀왔어", clock)
    words = next(s for s in said if "넣었어요" in s)
    assert "P 조각은 그대로 뒀어요 (팔이 닿지 않는 곳에 있음)" in words


ROBOT_HAND = {"x_mm": 100.0, "y_mm": 300.0, "zone": "robot", "arm": "follower_1",
              "handover_arm": None}  # fmt: skip


def _until_step(eb, hub, world, clock, n=10):
    """맡긴 정리가 한 단계를 시작할 때까지 tick (손 없음 · 작업대 멈춤)."""
    for _ in range(n):
        if hub.busy():
            return
        clock.t += 0.5
        world.ws = dict(world.ws, timestamp=clock.t)
        eb.eyes([], t=clock.t)
        eb.tick()
    assert hub.busy()


def _hand_stops_first_step(eb, hub, world, clock, obs=None, tell=ERRAND):
    """첫 단계가 도는 중 로봇 구역 손 → 그 팔만 멈춤 → 그 단계가 ESTOP 으로 끝난 데까지."""
    plain = world.run_steps
    block = {"on": True}

    def run_steps(steps, ws, arms, cancelled):
        if block["on"]:
            block["on"] = False
            world.run_calls.append(list(steps))
            t = time.time()
            end = t + 3.0
            while not cancelled() and time.time() < end:
                time.sleep(0.01)
            return [SkillResult("HOLD", "ESTOP", dict(obs or {"reason": "정지"}), t, time.time())]
        return plain(steps, ws, arms, cancelled)

    eb.parts = dataclasses.replace(eb.parts, run_steps=run_steps)  # 두뇌가 쥔 부품을 바꿈
    if tell:
        voice(eb, tell, clock)
    _until_step(eb, hub, world, clock)
    clock.t += br.HAND_START_S + 0.1
    _zones(eb, ROBOT_HAND)
    eb.eyes([HAND], t=clock.t)
    assert "follower_1" in hub.arm_stops
    assert wait_until(lambda: hub.motion is None or hub.motion["done"])
    eb.tick()


def test_a15_hand_during_tidy_stops_then_the_rest_continues(eb, hub, world, clock, said):
    """정리 중 로봇 구역 손 → 그 팔만 멈춤 → 손이 빠지면 남은 정리를 이어 간다 (12/10 결정).

    이어 가기(_try_resume)가 아니라 맡김이 지금 작업대로 다시 계산한다 (R-errand F5)."""
    _hand_stops_first_step(eb, hub, world, clock)
    assert eb.errand is not None and eb.errand.ended is None and eb.resume is None
    assert "작업대를 다시 보고 정리를 이어 갈게요" in said[-1]
    _beat(eb, hub, world, clock, n=16)  # 손이 빠짐 → 풀림 → 다시 계산
    done = [c[0]["args"]["object_id"] for c in world.run_calls]
    assert done.count("soma_t_0") == 2 and done[-1] == "soma_l_0", done
    assert world.moved == {"soma_t_0", "soma_l_0"}


def test_a15_stopped_while_maybe_holding_ends_and_tells_now(eb, hub, world, clock, said):
    """집게를 닫은 뒤 멈췄으면(쥐었을 수 있음) 더 하지 않고 바로 알린다 (C1)."""
    _hand_stops_first_step(eb, hub, world, clock, obs={"run_at": "B 로 옮김"})
    assert eb.errand is None
    assert "쥔 채 멈춰서 정리를 그만뒀어요" in said[-1]
    assert not any("이어 갈게요" in s for s in said)
    _beat(eb, hub, world, clock, n=16)
    assert len(world.run_calls) == 1


def test_f5_hand_stopped_step_does_not_restart_after_expiry(eb, hub, world, clock, said):
    """손에 멈춘 정리 단계는 유효 시간이 지나면 손이 빠져도 다시 움직이지 않는다 (R-errand F5)."""
    _hand_stops_first_step(eb, hub, world, clock)
    clock.t += er.ERRAND_TTL_S + 1
    _beat(eb, hub, world, clock, n=16)
    assert len(world.run_calls) == 1 and eb.resume is None


def test_f3_stop_pressed_and_released_cancels_the_errand(eb, hub, world, clock, said):
    """맡은 뒤 ■ 정지가 눌렸다 풀렸으면(정지 번호가 바뀜) 다시 움직이지 않는다 (R-errand F3)."""
    voice(eb, ERRAND, clock)
    hub.stop_seq += 1  # ■ 누르고 바로 풀림 — 두뇌 stop() 을 거치지 않은 길
    _beat(eb, hub, world, clock, n=8)
    assert world.run_calls == []
    assert any("멈춤으로 그만뒀어요" in s for s in said)


def test_f7_errand_guard_waits_for_any_robot_zone_hand(eb, hub, world, clock, said):
    """시작 직전 guard: 맡긴 정리는 계산 중 들어온(이미 아는) 로봇 구역 손도 막는다 (F7)."""
    _zones(eb, ROBOT_HAND)
    eb.eyes([HAND], t=clock.t)
    known = eb._known_danger()
    assert known
    assert eb._start_guard({}, known, [])() is None  # 말로 시킨 일: 먼 팔을 고른다 (D-20)
    assert (
        eb._start_guard({"errand": True}, known, [])() == "로봇 구역에 손이 보여서 정리를 기다려요."
    )


def test_c2_waits_while_the_brain_is_waiting_to_start(eb, hub, world, clock, said):
    voice(eb, ERRAND, clock)
    eb.waiting = {"what": "작업대 보기"}  # 다른 일이 기다렸다 시작하려는 중
    _beat(eb, hub, world, clock, n=8)
    assert world.run_calls == [] and not eb.errand.failed
    eb.waiting = None
    _beat(eb, hub, world, clock, n=br.NUDGE_STABLE + 1)
    assert len(world.run_calls) == 1


def test_f6_an_unseen_table_restarts_the_still_count(eb, hub, world, clock, said):
    voice(eb, ERRAND, clock)
    _beat(eb, hub, world, clock, n=br.NUDGE_STABLE - 1)
    world.ws = dict(world.ws, valid=False)
    _beat(eb, hub, world, clock)
    world.ws = dict(world.ws, valid=True)
    _beat(eb, hub, world, clock, n=br.NUDGE_STABLE - 1)
    assert world.run_calls == []
    _beat(eb, hub, world, clock)
    assert len(world.run_calls) == 1


def test_f9_words_during_a_step_report_after_its_result(eb, hub, world, clock, said):
    """단계가 도는 중 새 말 → 맡김은 끝나지만 그 단계 결과를 거둔 뒤 말한다 (R-errand F9)."""
    go = threading.Event()
    plain = world.run_steps

    def run_steps(steps, ws, arms, cancelled):
        go.wait(3.0)
        return plain(steps, ws, arms, cancelled)

    eb.parts = dataclasses.replace(eb.parts, run_steps=run_steps)
    voice(eb, ERRAND, clock)
    _until_step(eb, hub, world, clock)
    voice(eb, "다녀왔어", clock)
    assert eb.errand is None and eb.errand_wait is not None
    assert not any("넣었어요" in s for s in said)  # 아직 결과 전
    go.set()
    assert wait_until(lambda: hub.motion is None or hub.motion["done"])
    eb.tick()
    words = next(s for s in said if "넣었어요" in s)
    assert "T 조각을 칸 1에 넣었어요" in words
    assert eb.errand_wait is None and len(world.run_calls) == 1


def test_f10_storage_shortage_is_told_when_back(eb, hub, world, clock, said):
    msg = (
        "빈 수납칸이 모자라요: 조각 3개, 쓸 수 있는 칸 1개 — 다른 물건이 든 칸(S2)을 비워 주세요."
        " (이번에 뺀 조각 — P 조각: 팔이 닿지 않음)"
    )
    world.layout.propose = lambda ws: {"steps": [], "moves": 0, "preview": False,
                                       "message": msg, "skip_reasons": {}}  # fmt: skip
    voice(eb, ERRAND, clock)
    _beat(eb, hub, world, clock, n=6)
    voice(eb, "다녀왔어", clock)
    words = next(s for s in said if "빈 수납칸이 모자라요" in s)
    assert "옮긴 조각은 없어요" in words and "이번에 뺀 조각" not in words


def _missed_steps(world, **obs):
    def run_steps(steps, ws, arms, cancelled):
        world.run_calls.append(list(steps))
        t = time.time()
        o = {"run_status": "MISSED", "arm": "follower_1", **obs}
        return [SkillResult("FAILED", "GRASP_FAILED", o, t, t)]

    return run_steps


def test_f2_missed_counts_only_a_confirmed_empty_gripper():
    def m(**obs):
        o = {"run_status": "MISSED", **obs}
        return {"out": [SkillResult("FAILED", "GRASP_FAILED", o, 0.0, 0.0)]}

    assert br._missed(m(grip_empty=True))
    assert not br._missed(m()) and not br._missed(m(grip_empty=False))  # 못 읽음 · 덜 닫힘


def test_f2_errand_stops_when_the_gripper_may_hold_a_piece(eb, hub, world, clock, said):
    """정리 중 놓쳤는데 빈 집게인지 모르면 더 하지 않고 바로 알린다 (R-errand F2)."""
    eb.parts = dataclasses.replace(eb.parts, run_steps=_missed_steps(world))
    voice(eb, ERRAND, clock)
    _beat(eb, hub, world, clock, n=14)
    assert len(world.run_calls) == 1 and eb.errand is None
    assert "쥔 채 멈춰서 정리를 그만뒀어요" in said[-1]


def test_f4_failed_arm_latch_after_a_miss_stops_all_arms(eb, hub, world, clock, said):
    """놓친 팔 하나를 세우지 못하면 모든 팔을 세우고 맡김도 끝낸다 (R-errand F4)."""
    run = _missed_steps(world, grip_empty=True, arm="follower_9")  # hub 가 모르는 팔
    eb.parts = dataclasses.replace(eb.parts, run_steps=run)
    voice(eb, ERRAND, clock)
    _beat(eb, hub, world, clock, n=14)
    assert hub.estop and len(world.run_calls) == 1
    assert any("모든 팔을 멈췄어요" in s for s in said)
    assert any("멈춤으로 그만뒀어요" in s for s in said)


def test_f8_regrasp_declines_when_the_missed_piece_moved(eb, hub, world, clock, said):
    """다시 집기는 놓친 그 조각이 같은 자리(15mm 안)에 있을 때만 (R-errand F8)."""
    steps = [{"skill": "hand_over", "args": {"object_id": "soma_t_0", "slot_id": "H1"}}]
    p = {"text": "T 조각 줘", "plan": {"decision": "act", "steps": steps, "reply": ""},
         "check": True, "lat": {"asr": None, "plan": None, "gate": None}}  # fmt: skip
    seen = {"objects": [{"id": "soma_t_0", "slot_id": "S1", "pose_mm": [100.0, 100.0, 10.0]}]}
    job = {"p": p, "steps": steps, "ws": seen, "asked": 0, "gen": eb.gen, "seq": eb._stop_seq()}
    out = {"run_status": "MISSED", "grip_empty": True, "arm": "follower_1"}
    m = {"out": [SkillResult("FAILED", "GRASP_FAILED", out, 0.0, 0.0)]}
    assert not eb._regrasp_due(dict(job, ws={"objects": []}), m)  # 자리를 모르면 안 함
    assert eb._regrasp_due(job, m)
    clock.t += 1.0
    moved = {"id": "soma_t_0", "slot_id": "S1", "pose_mm": [140.0, 100.0, 10.0]}
    world.ws = dict(world.ws, objects=[moved], timestamp=clock.t)
    eb.eyes([], t=clock.t)
    eb.tick()
    assert world.run_calls == [] and eb.regrasp is None
    assert "놓친 조각 자리가 바뀌어 다시 집지 않았어요" in said[-1]


# ---------- Codex 재검토 1회차에서 남은 안건 (R-errand 2) ----------
def test_f5_guard_refuses_an_expired_errand(eb, hub, world, clock, said):
    """마지막 Gate 검사 중에 유효 시간이 지나도 시작 직전(guard)에 막는다."""
    eb.eyes([], t=clock.t)
    e = er.Errand(clock.t, clock.t + 1.0, eb.gen, seq=eb._stop_seq())
    assert eb._start_guard({"errand": e}, set(), [])() is None
    clock.t += 2.0
    eb.eyes([], t=clock.t)
    assert eb._start_guard({"errand": e}, set(), [])() is not None


def test_f12_guard_refuses_an_errand_while_closing(eb, hub, world, clock, said):
    eb.eyes([], t=clock.t)
    e = er.Errand(clock.t, clock.t + er.ERRAND_TTL_S, eb.gen, seq=eb._stop_seq())
    eb.closing = True  # 정리 계산 중 앱을 끄기 시작함
    assert eb._start_guard({"errand": e}, set(), [])() is not None


def test_f6_table_moving_after_the_check_does_not_start(eb, hub, world, clock, said):
    """멈춘 것을 본 뒤 시작 직전에 새로 읽은 작업대가 움직였으면 시작하지 않고 다시 본다."""
    at = {"id": "soma_t_0", "slot_id": None, "pose_mm": [100.0, 100.0, 10.0], "yaw_deg": 0.0}
    world.ws = dict(world.ws, objects=[at])
    plain = world.layout.propose
    first = {"on": True}

    def propose(ws):
        if first["on"]:  # 계산하는 사이 조각이 10mm 밀림 (같은 칸 · 새 화면)
            first["on"] = False
            world.ws = dict(world.ws, objects=[dict(at, pose_mm=[110.0, 100.0, 10.0])])
        return plain(ws)

    world.layout.propose = propose
    voice(eb, ERRAND, clock)
    _beat(eb, hub, world, clock, n=br.NUDGE_STABLE)
    assert world.run_calls == []
    assert not eb.errand.failed  # 실패로 세지 않음
    _beat(eb, hub, world, clock, n=br.NUDGE_STABLE + 1)  # 다시 멈춘 것을 본 뒤 시작
    assert world.run_calls and world.run_calls[0][0]["args"]["object_id"] == "soma_t_0"


def test_f7_guard_block_then_hand_gone_does_not_fail_the_piece(eb, hub, world, clock, said):
    """시작 직전 손 때문에 막혔다가 손이 빠지면 그 조각도 다시 해 본다 (실패로 세지 않음)."""
    real = eb._start_guard
    once = {"on": True}

    def guard(p, known, blocked):
        if once["on"]:
            once["on"] = False
            return lambda: blocked.append("로봇 구역에 손이 보여서 정리를 기다려요.") or blocked[-1]
        return real(p, known, blocked)

    eb._start_guard = guard
    voice(eb, ERRAND, clock)
    _beat(eb, hub, world, clock, n=14)
    assert [c[0]["args"]["object_id"] for c in world.run_calls] == ["soma_t_0", "soma_l_0"]


def test_f9_unavailable_after_new_words_is_in_the_report(eb, hub, world, clock, said):
    go = threading.Event()

    def run_steps(steps, ws, arms, cancelled):
        go.wait(3.0)
        t = time.time()
        return [SkillResult("UNAVAILABLE", "NOT_IMPLEMENTED", {}, t, t)]

    eb.parts = dataclasses.replace(eb.parts, run_steps=run_steps)
    voice(eb, ERRAND, clock)
    _until_step(eb, hub, world, clock)
    voice(eb, "다녀왔어", clock)
    go.set()
    assert wait_until(lambda: hub.motion is None or hub.motion["done"])
    eb.tick()
    words = next(s for s in said if "옮긴 조각" in s or "넣지 못했어요" in s)
    assert "T 조각은 넣지 못했어요" in words, words


def test_f11_hand_stop_with_an_unknown_grip_ends_the_errand(eb, hub, world, clock, said):
    """손 정지와 실행 오류가 겹쳐 어디서 멈췄는지 모르면(run_at 없음) 이어 가지 않는다."""
    _hand_stops_first_step(eb, hub, world, clock, obs={"error": "통신 오류"})
    assert eb.errand is None
    assert "쥔 채 멈춰서 정리를 그만뒀어요" in said[-1]


# ---------- Codex 3회차 (마지막) 에서 남은 안건 · 새 high (R-errand 3) ----------
def test_f11_hand_stop_with_an_empty_error_message_ends_the_errand(eb, hub, world, clock, said):
    """메시지 없는 실행 오류(error="")도 어디서 멈췄는지 모르는 것으로 본다."""
    _hand_stops_first_step(eb, hub, world, clock, obs={"error": ""})
    assert eb.errand is None
    assert "쥔 채 멈춰서 정리를 그만뒀어요" in said[-1]


def test_f6_slow_drift_up_to_the_start_does_not_start(eb, hub, world, clock, said):
    """멈춤 확인 뒤 시작 직전 작업대도 첫 멈춤 모양과 비교한다 (100 → 102 → 104 → 108mm)."""
    at = {"id": "soma_t_0", "slot_id": None, "pose_mm": [100.0, 100.0, 10.0], "yaw_deg": 0.0}
    plain = world.layout.propose

    def propose(ws):
        world.ws = dict(world.ws, objects=[dict(at, pose_mm=[108.0, 100.0, 10.0])])
        return plain(ws)

    world.layout.propose = propose
    voice(eb, ERRAND, clock)
    for x in (100.0, 102.0, 104.0):
        world.ws = dict(world.ws, objects=[dict(at, pose_mm=[x, 100.0, 10.0])])
        _beat(eb, hub, world, clock)
    assert world.run_calls == []


def test_f9_hand_stop_after_new_words_is_in_the_report(eb, hub, world, clock, said):
    """새 말로 끝난 맡김의 단계가 (집게 닫기 전) 손에 멈춰도 그 조각을 보고에 넣는다."""

    def run_steps(steps, ws, arms, cancelled):
        world.run_calls.append(list(steps))
        t = time.time()
        while not cancelled() and time.time() < t + 3.0:
            time.sleep(0.01)
        return [SkillResult("HOLD", "ESTOP", {"reason": "정지"}, t, time.time())]

    eb.parts = dataclasses.replace(eb.parts, run_steps=run_steps)
    voice(eb, ERRAND, clock)
    _until_step(eb, hub, world, clock)
    voice(eb, "다녀왔어", clock)
    clock.t += br.HAND_START_S + 0.1
    _zones(eb, ROBOT_HAND)
    eb.eyes([HAND], t=clock.t)
    assert wait_until(lambda: hub.motion is None or hub.motion["done"])
    eb.tick()
    assert not any("이어 갈게요" in s for s in said)
    words = next(s for s in said if "넣지 못했어요" in s or "옮긴 조각" in s)
    assert "T 조각은 넣지 못했어요" in words, words


def test_n1_no_regrasp_after_the_app_starts_closing(eb, hub, world, clock, said):
    steps = [{"skill": "hand_over", "args": {"object_id": "soma_t_0", "slot_id": "H1"}}]
    p = {"text": "T 조각 줘", "plan": {"decision": "act", "steps": steps, "reply": ""},
         "check": True, "lat": {"asr": None, "plan": None, "gate": None}}  # fmt: skip
    at = {"id": "soma_t_0", "slot_id": "S1", "pose_mm": [100.0, 100.0, 10.0]}
    job = {"p": p, "steps": steps, "ws": {"objects": [at]}, "asked": 0, "gen": eb.gen,
           "seq": eb._stop_seq()}  # fmt: skip
    out = {"run_status": "MISSED", "grip_empty": True, "arm": "follower_1"}
    m = {"out": [SkillResult("FAILED", "GRASP_FAILED", out, 0.0, 0.0)]}
    assert eb._regrasp_due(job, m)
    eb.begin_close()  # 새 작업대 화면을 기다리는 사이 앱을 끄기 시작함
    clock.t += 1.0
    world.ws = dict(world.ws, objects=[at], timestamp=clock.t)
    eb.eyes([], t=clock.t)
    eb.tick()
    assert world.run_calls == [] and eb.regrasp is None


def test_n2_no_errand_step_with_a_torque_off_arm(eb, hub, world, clock, said):
    """사람이 토크를 끄고 팔을 받치고 있으면 맡긴 정리는 움직이지 않는다 (목표를 받으면 켜짐)."""
    voice(eb, ERRAND, clock)
    assert hub.set_torque("follower_a", False, confirmed=True).ok
    _beat(eb, hub, world, clock, n=10)
    assert world.run_calls == []
    voice(eb, "다녀왔어", clock)
    assert any("토크가 꺼져 있어서 정리를 그만뒀어요" in s for s in said)
