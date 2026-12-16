"""운영 탭 "지금 하는 일" 큰 글씨 (app/ui/v2/static/doing.js): 두뇌 상태 → 쉬운 말.

앞쪽은 실제 두뇌(brain.Brain, 장비는 가짜)가 만든 상태를 넣어 본다. 두뇌의 기록 문장이 바뀌어
쉬운 말이 어긋나면 여기서 걸린다. 뒤쪽은 실제로 만들기 어려운 상태를 손으로 적어 본다.
"""

from __future__ import annotations

import dataclasses
import json

import pytest
from test_brain_v2 import PLAN, b, clock, finish, hub, make, said, voice, world  # noqa: F401
from test_ui_js_v2 import NODE, run_js

from app.core.types import SkillResult

pytestmark = pytest.mark.skipif(NODE is None, reason="node 가 없어 화면 JS 동작 시험을 건너뜀")

SAY = "T 조각 줘"
GIVE = {
    "decision": "act",
    "steps": [{"skill": "hand_over", "args": {"object_id": "soma_t_0"}}],
    "reply": "T 조각을 건네 드릴게요",
}


# doing.js 가 읽는 칸 (상태 전체는 명령줄 길이 한도를 넘는다)
KEYS = ("fsm", "steps", "doing", "estop", "stop_failed", "arm_stops", "job", "assembly")
KEYS += ("question", "thinking", "ear", "ready", "devices")


def doing(*states: dict):
    states = [{k: s[k] for k in KEYS if k in s} for s in states]
    for s in states:
        if "devices" in s:
            s["devices"] = {"teleop": s["devices"].get("teleop")}
    r = run_js(
        "const HB = {}; const { doc, win } = S.makeDom();"
        "S.load(`${STATIC}/doing.js`, { doc, win }, { HB });"
        f"out({json.dumps(states, ensure_ascii=False)}.map(HB.plainDoing));"
    )
    return r[0] if len(states) == 1 else r


def st(k: str, t: str, **kw) -> dict:
    return {"k": k, "t": t, **kw}


# ---------------- 실제 두뇌가 만든 상태 ----------------
def test_real_brain_from_command_to_result(hub, world, clock, said):  # noqa: F811
    world.plan = GIVE
    world.wait_cancel = True  # 작업이 도는 동안의 상태를 본다
    b = make(hub, world, clock, said)  # noqa: F811
    voice(b, SAY, clock)
    ask = b.snapshot()
    voice(b, "응", clock)
    run = b.snapshot()
    b.stop()
    finish(b, hub)
    stop = b.snapshot()
    assert b.release().ok
    free = b.snapshot()
    world.wait_cancel = False
    voice(b, SAY, clock)
    voice(b, "응", clock)
    finish(b, hub)
    done = b.snapshot()
    assert run["job"] and stop["estop"] and done["fsm"] == "DONE"
    assert doing(ask, run, stop, free, done) == [
        ask["question"]["prompt"],
        "T 조각을 건네고 있어요.",
        "정지를 걸었어요. 팔 주변을 확인한 뒤 풀어 주세요.",
        "정지를 풀었어요. 시키실 일을 기다리고 있어요.",
        "T 조각을 건넸어요.",
    ]


def test_real_brain_failure_and_refusal(hub, world, clock, said):  # noqa: F811
    world.plan = GIVE
    b = make(hub, world, clock, said)  # noqa: F811
    world.run_steps = lambda steps, ws, arms, cancelled: [
        SkillResult("FAILED", "GRASP_FAILED", {}, 0.0, 1.0)
    ]
    b.parts = dataclasses.replace(b.parts, run_steps=world.run_steps)
    voice(b, SAY, clock)
    voice(b, "응", clock)
    finish(b, hub)
    failed = b.snapshot()
    world.reject_if = lambda ws: True
    voice(b, SAY, clock)
    refused = b.snapshot()
    assert failed["fsm"] == "HOLD"
    assert doing(failed, refused) == ["T 조각을 건네지 못했어요.", "그 일은 지금 할 수 없어요."]


# ---------------- 손으로 적은 상태 ----------------
def test_stop_comes_first_and_says_why():
    stop = {"fsm": "ESTOP", "estop": True}
    hand = {"fsm": "EXECUTE", "arm_stops": {"follower_1": "손"}, "job": {"label": "v2: x"}}
    r = doing(
        {**stop, "stop_failed": {"follower_1": "x"}, "steps": [st("act", "■ 정지 (화면)")]},
        {**stop, "steps": [st("act", "손 감지가 멈춰 팔 정지 (확인)"), st("say", "결과: ESTOP")]},
        {**stop, "steps": [st("act", "정지 풀기: 작업이 아직 끝나지 않아 정지를 풀 수 없습니다")]},
        hand,
    )
    assert r[0] == "정지 명령이 실패한 팔이 있어요. 멀티탭을 꺼 주세요."
    assert r[1].startswith("손 감지가 멈춰서 정지를 걸었어요.")
    assert r[2].startswith("아직 정지를 풀지 못했어요.") and "작업이 아직" in r[2]
    assert r[3] == "팔 1을 잠깐 멈췄어요. 다른 팔은 움직이고 있을 수 있어요."


def test_cancelled_plan_is_not_shown_as_the_running_job():
    """앞서 시켰다가 그만둔 T 조각 계획이 남아 있어도 지금 도는 접기를 그 일로 말하지 않는다."""
    old = [st("hear", f'들음: "{SAY}"'), st("plan", f"계획: {json.dumps(GIVE)}")]
    r = doing(
        {"fsm": "EXECUTE", "steps": old, "job": {"label": "v2: 팔 1 접힌 자세로"}},
        {"fsm": "EXECUTE", "steps": old, "job": {"label": "v2: 팔 펴 줘"}},
    )
    assert r == ["팔을 접고 있어요.", "시키신 일을 하고 있어요: 팔 펴 줘"]


def test_several_steps_do_not_guess_which_one_runs():
    plan = {"steps": GIVE["steps"] + PLAN["steps"]}
    rows = [st("hear", '들음: "둘 다"'), st("plan", f"계획: {json.dumps(plan)}"), START]
    s = {"fsm": "EXECUTE", "steps": rows, "job": {"label": "v2: 둘 다"}}
    assert doing(s) == "시키신 일 2가지를 차례로 하고 있어요."


def test_question_is_readable_while_an_arm_works():
    """조립 중 질문은 노란 물음 카드로 안 뜬다. 팔이 움직여도 질문이 큰 글씨로 보인다."""
    q = {"kind": "assembly", "prompt": "T 조각을 쓰셨어요?", "voice_only": False}
    jobs = {"active": True, "jobs": {"follower_1": "pick:soma_l"}}
    s = {"fsm": "ASK", "question": q, "assembly": jobs}
    assert doing(s) == q["prompt"]
    assert doing({**s, "estop": True}).startswith("정지를 걸었어요.")


def test_assembly_names_each_arm():
    s = {"fsm": "IDLE", "assembly": {"active": True, "holding": {}, "jobs": {}}}
    two = {**s["assembly"], "jobs": {"follower_1": "pick:soma_t", "follower_2": "give:soma_l"}}
    held = {**s["assembly"], "holding": {"follower_1": "soma_z"}}
    assert doing({**s, "assembly": two}, {**s, "assembly": held}) == [
        "팔 1이 T 조각을 집고 있어요. 팔 2가 L 조각을 손 위에 놓고 있어요.",
        "Z 조각을 들고 기다리고 있어요.",
    ]


@pytest.mark.parametrize(
    "over, want",
    [
        ({}, "시키실 일을 기다리고 있어요."),
        ({"ear": "듣는 중"}, "듣고 있어요. 말씀하세요."),
        ({"ready": {"state": "missing"}}, "준비가 덜 됐어요. 아래 준비 상태를 확인해 주세요."),
        ({"devices": {"teleop": {"a": {"on": True}}}}, "원격조작이 켜져 있어요."),
        ({"fsm": "OBSERVE", "thinking": True}, "무엇을 할지 생각하고 있어요."),
        ({"fsm": "VALIDATE"}, "해도 안전한지 확인하고 있어요."),
        ({"fsm": "HOLD", "steps": [st("plan", "계획 실패: x")]}, "하려던 일을 하지 못했어요."),
        ({"fsm": "DONE"}, "다 했어요."),
    ],
)
def test_other_states(over, want):
    assert doing({"fsm": "IDLE", "steps": [], **over}) == want


def test_plain_text_never_shows_record_words():
    """기록용 글(결과 코드 · JSON)이 큰 글씨로 새지 않는다."""
    for fsm in ("IDLE", "OBSERVE", "PLAN", "VALIDATE", "ASK", "EXECUTE", "HOLD", "DONE"):
        for t in ("결과: FAILED", '계획: {"steps": []}', "가드레일 검사: OK", "준비 점검: missing"):
            got = doing({"fsm": fsm, "steps": [st("say", t)], "doing": t})
            assert not any(w in got for w in ("FAILED", "{", "OK", "missing")), (fsm, t, got)


# ---------------- Codex 리뷰 R13 에서 나온 것 (고치기 전에 실패한 시험) ----------------
def plan_row(piece: str) -> dict:
    steps = [{"skill": "hand_over", "args": {"object_id": f"soma_{piece}_0"}}]
    return st("plan", f"계획: {json.dumps({'steps': steps})}")


START = st("act", "실행 시작: 단계 1개 (■ 정지로 언제든 멈춤)")
SAID = st("hear", '들음: "아무 조각 줘"')


def test_f1_running_job_keeps_its_own_plan():
    """T 를 건네는 중에 같은 말을 또 해서 나온 L 계획은 시작되지 않았다."""
    job = {"fsm": "IDLE", "job": {"label": "v2: 아무 조각 줘"}}
    first = [SAID, plan_row("t"), st("gate", "가드레일 검사: OK", bad=False), START]
    refused = [SAID, plan_row("l"), st("gate", "가드레일 검사: REJECT", bad=True)]
    r = doing(
        {**job, "steps": first + refused},
        {**job, "steps": refused + [START]},  # 거절된 계획 뒤 시작: 어느 조각인지 모른다
        {**job, "steps": refused},  # 시작 줄이 잘려 안 보인다
    )
    assert r[0] == "T 조각을 건네고 있어요."
    assert r[1] == r[2] == "시키신 일을 하고 있어요: 아무 조각 줘"


def test_f2_cause_of_a_cleared_stop_is_not_reused():
    hand = st("act", "손 감지가 멈춰 팔 정지 (카메라 확인 후 '정지 풀기')", f="ESTOP")
    free = st("act", "정지 풀기: 정지 풀림 — 하던 일은 다시 물어봅니다", f="IDLE")
    fault = st("say", '로봇 말: "모터가 멈췄어요"', f="HOLD")
    stop = {"fsm": "HOLD", "estop": True}
    old, now, early = doing(
        {**stop, "steps": [hand, free, fault]},
        {**stop, "steps": [free, hand]},
        {**stop, "steps": [hand, free]},  # 새 정지가 걸렸는데 기록 줄은 아직 안 붙었다
    )
    assert early == old
    assert old == "정지를 걸었어요. 팔 주변을 확인한 뒤 풀어 주세요."
    assert now.startswith("손 감지가 멈춰서 ")


def test_f3_other_arm_still_moving_is_told_after_a_partial_stop():
    jobs = {"follower_1": "give:soma_t", "follower_2": "pick:soma_l"}
    one = {"fsm": "HOLD", "arm_stops": {"follower_1": "손"}}
    both = {"fsm": "HOLD", "arm_stops": {"follower_1": "손", "follower_2": "손"}}
    asm = {"assembly": {"active": True, "jobs": jobs}}
    r = doing({**one, **asm}, {**both, **asm}, {**one, "job": {"label": "v2: x"}}, one)
    assert r == [
        "팔 1을 잠깐 멈췄어요. 팔 2가 L 조각을 집고 있어요.",
        "팔 1, 팔 2를 잠깐 멈췄어요.",
        "팔 1을 잠깐 멈췄어요. 다른 팔은 움직이고 있을 수 있어요.",
        "팔 1을 잠깐 멈췄어요.",
    ]
    tele = {"devices": {"teleop": {"a": {"on": False}, "b": {"on": True}}}}
    assert doing({**one, **tele}) == "팔 1을 잠깐 멈췄어요. 다른 팔은 원격조작이 켜져 있어요."


def test_f4_rephrase_request_without_a_question_is_shown(hub, world, clock, said):  # noqa: F811
    b = make(hub, world, clock, said)  # noqa: F811
    ask = {"v": "ASK", "at": 3, "code": "X", "msg": "어느 조각요?"}
    b.parts = dataclasses.replace(b.parts, gate=lambda text, plan, **kw: ask)
    voice(b, SAY, clock)
    s = b.snapshot()
    assert s["question"] is None and s["fsm"] == "ASK"
    assert doing(s) == said[-1] and "다시 말해 주세요" in said[-1]
    # 앞일을 하는 중에 새 말이 되물음을 받아도 안내가 보인다
    assert doing({**s, "job": {"label": "v2: 앞일"}}) == said[-1]
    # 거둬들인 질문("?")은 일하는 중에 다시 띄우지 않는다
    gone = {"fsm": "ASK", "steps": [st("ask", '로봇: "T 조각을 쓰셨어요?"')]}
    assert doing({**gone, "job": {"label": "v2: 앞일"}}) == "시키신 일을 하고 있어요: 앞일"


def test_f5_result_counts_steps_across_other_rows():
    def ran(piece: str) -> dict:
        return st("act", f'실행: hand_over({{"object_id": "soma_{piece}_0"}}) → SUCCESS')

    seen = st("see", "봄: soma_l 건넴 → 쓴 조각으로 기록")
    end = st("say", "결과: OK")
    done = {"fsm": "DONE"}
    r = doing(
        {**done, "steps": [START, ran("t"), seen, ran("l"), end]},
        {**done, "steps": [START, seen, ran("l"), end]},
        {**done, "steps": [seen, ran("l"), end]},  # 시작 줄이 잘렸다: 몇 가지였는지 모른다
    )
    assert r == ["다 했어요.", "L 조각을 건넸어요.", "다 했어요."]


# ---------------- 팔마다 한 줄 (12/16) ----------------
def arm_rows(state: dict):
    r = run_js(
        "const HB = {}; const { doc, win } = S.makeDom();"
        "S.load(`${STATIC}/doing.js`, { doc, win }, { HB });"
        f"out(HB.armRows({json.dumps(state, ensure_ascii=False)}));"
    )
    return [(x["name"], x["state"], x["text"]) for x in r]


def test_arm_rows_show_each_arm_during_assembly():
    s = {
        "assembly": {
            "active": True,
            "jobs": {"follower_1": "pick:soma_t"},
            "holding": {"follower_2": "soma_z"},
            "astray": [],
        },
        "arm_stops": {},
    }
    assert arm_rows(s) == [
        ("팔 1", "work", "T 조각을 집고 있어요"),
        ("팔 2", "hold", "Z 조각을 들고 기다려요"),
    ]


def test_arm_rows_say_which_arm_is_paused():
    s = {
        "assembly": {"active": True, "jobs": {"follower_2": "give:soma_a"}, "holding": {}},
        "arm_stops": {"follower_2": "손바닥 안 보임"},
    }
    assert arm_rows(s) == [
        ("팔 1", "idle", "쉬는 중"),
        ("팔 2", "stop", "잠깐 멈춤 — 곧 저절로 풀려요"),
    ]


def test_arm_rows_hidden_without_assembly():
    assert arm_rows({"assembly": {"active": False, "jobs": {}, "holding": {}}}) == []
    assert arm_rows({}) == []
