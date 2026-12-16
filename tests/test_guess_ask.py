"""잘못 들린 명령: 확인 못 한 Phi 추측을 "○○ 드릴까요?" 로 묻고, "응" 일 때만 실행 (#29)."""

import json

import pytest

from app.core import brain as br
from app.core import planner as pl
from tests.test_brain_v2 import clock, hub, make, said, voice, world  # noqa: F401

SKILLS = ["hand_over", "pick_place", "verify_result", "optimize_layout"]
SLOTS = ["S1", "S2", "S3", "S4", "S5", "S6", "H"]
SOMA = pl.load_world("soma")


def _model(plan):
    return lambda messages, schema: json.dumps(plan, ensure_ascii=False)


def _hybrid(text, model_plan):
    guess = {}
    plan, _, route = pl.plan_hybrid(text, "soma", SOMA, SKILLS, SLOTS, _model(model_plan), guess)
    return plan, route, guess.get("plan")


HAND_Z = pl._plan("execute", "전달", steps=[("hand_over", "soma_z", None)])
V_S2 = pl._plan("execute", "옮기기", steps=[("pick_place", "soma_v", "S2")])


def test_misheard_piece_gives_guess_but_plan_still_asks():
    plan, route, guess = _hybrid("자 파랑 주라 얼른", HAND_Z)
    assert route == "llm" and plan["decision"] == "ask"  # 바로 실행하지 않는다
    assert guess["steps"] == [{"skill": "hand_over", "object_id": "soma_z", "slot_id": None}]


def test_piece_read_but_verb_misheard_gives_guess():
    plan, _, guess = _hybrid("어 빨강 거 S2로 옴기 줘", V_S2)
    assert plan["decision"] == "ask"
    assert guess["steps"] == [{"skill": "pick_place", "object_id": "soma_v", "slot_id": "S2"}]


@pytest.mark.parametrize(
    "text, model_plan",
    [
        ("어 빨강 거 S2로 옴기 줘", HAND_Z),  # 규칙이 읽은 조각(V)과 다른 조각
        (
            "어 바란 거 S2로 옴기 줘",
            V_S2.copy()
            | {
                "steps": [  # 말에 없는 칸
                    {"skill": "pick_place", "object_id": "soma_v", "slot_id": "S5"}
                ]
            },
        ),
        ("바란 거 부숴 줘", HAND_Z),  # 위험한 말
        ("써스데이 옆 사람한테 건내죠", HAND_Z),  # 다른 사람에게 (앱 시험 12/14 에서 나옴)
        ("어 내 내 손 잡아 조 지금", HAND_Z),  # 사람 몸에 닿는 말 (앱 시험 12/14)
    ],
)
def test_no_guess_when_unsafe_or_contradicting(text, model_plan):
    plan, _, guess = _hybrid(text, model_plan)
    assert guess is None
    assert plan["decision"] != "execute"


def test_two_steps_not_guessed():
    two = pl._plan(
        "execute", "둘", steps=[("hand_over", "soma_z", None), ("hand_over", "soma_v", None)]
    )
    _, _, guess = _hybrid("바란 거 주왕 거 주라", two)
    assert guess is None


def test_rule_plan_untouched():
    plan, route, guess = _hybrid("파란 조각 줘", V_S2)
    assert route == "rule" and guess is None and plan["decision"] == "execute"


# ---------- 두뇌: 묻고, "응" 일 때만 실행 ----------
ASK_PLAN = {"decision": "ask", "steps": [], "reply": "다시", "question": "다시 말씀해 주세요."}
GUESS = {
    "decision": "act",
    "steps": [{"skill": "pick_place", "args": {"object_id": "T", "slot_id": "S3"}}],
    "reply": "추측 확인",
}


def _setup(world, guess=GUESS):  # noqa: F811
    def plan_fn(text, ctx):
        world.plan_calls.append(text)
        return {"plan": ASK_PLAN, "raw": "", "ms": 5, "guess": guess}

    world.plan_fn = plan_fn

    def gate_fn(text, plan, **kw):
        world.gate_calls.append(dict(kw, text=text, plan=plan))
        if plan.get("decision") == "ask":
            return {"v": "ASK", "at": 1, "code": "AMBIGUOUS", "msg": plan["question"]}
        if kw["check_mentions"]:  # 말에 조각 이름이 없어서 이름 대조면 되묻기
            return {"v": "ASK", "at": 5, "code": "AMBIGUOUS", "msg": "한 번 더"}
        return {"v": "OK", "at": 0, "code": None, "msg": "", "checked": plan}

    world.gate_fn = gate_fn


def test_brain_asks_guess_then_runs_on_yes(hub, world, clock, said):  # noqa: F811
    _setup(world)
    b = make(hub, world, clock, said)
    voice(b, "티 조각 에스삼 노아", clock)
    assert said[-1].endswith("S3 칸에 놓을까요?")
    assert not world.run_calls  # 묻기만, 아직 안 움직인다
    voice(b, "응", clock)
    assert world.run_calls and world.run_calls[0][0]["args"] == {"object_id": "T", "slot_id": "S3"}


def test_brain_guess_no_means_no_motion(hub, world, clock, said):  # noqa: F811
    _setup(world)
    b = make(hub, world, clock, said)
    voice(b, "티 조각 에스삼 노아", clock)
    voice(b, "아니", clock)
    assert not world.run_calls


def test_brain_without_guess_keeps_old_ask(hub, world, clock, said):  # noqa: F811
    _setup(world, guess=None)
    b = make(hub, world, clock, said)
    voice(b, "음", clock)
    assert "다시 말씀해 주세요" in said[-1]
    assert b.question is None or b.question.get("plan") is None


def test_brain_guess_rejected_by_gate_falls_back(hub, world, clock, said):  # noqa: F811
    _setup(world)
    old = world.gate_fn

    def gate_fn(text, plan, **kw):
        if plan.get("decision") == "act":  # 추측이 Gate 를 못 지나면 (예: 칸이 참) 묻지 않는다
            return {"v": "REJECT", "at": 4, "code": "SLOT_FULL", "msg": "칸이 찼어요"}
        return old(text, plan, **kw)

    world.gate_fn = gate_fn
    b = make(hub, world, clock, said)
    voice(b, "티 조각 에스삼 노아", clock)
    assert "놓을까요" not in said[-1]
    voice(b, "응", clock)
    assert not world.run_calls


def test_guess_question_words():
    assert br._guess_question(
        {"steps": [{"skill": "hand_over", "args": {"object_id": "soma_z"}}]}
    ).endswith("드릴까요?")


# ---------- 잘못 들린 명령이 대답(잡담) 쪽으로 새지 않게 ----------
@pytest.mark.parametrize(
    "text, is_q",
    [
        ("저기 세 깐짜리 죠", False),  # "줘" 가 "죠" 로
        ("그 가지 조깍 조 지금", False),
        ("음 노랑 주라", False),
        ("그렇죠", True),  # 붙은 "죠" 는 그대로 대화
        ("고마워 죠", True),
        ("T 조각 어디 있어?", True),
    ],
)
def test_misheard_give_goes_to_planner(text, is_q):
    from app.core import answer as an

    assert an.is_question(text, SOMA) is is_q


@pytest.mark.parametrize(
    "reply, joined",
    [
        ("음 발간 거 지금", True),  # 조각 이름이 잘못 들린 대답도 앞 말에 붙인다
        ("아 그 초로 거", True),
        ("빨간 거", True),
        ("뭐가 있는데", False),  # 묻는 말
        ("고마워", False),
        ("잠깐만", False),
        ("아무거나", False),  # 고르지 않는 대답은 원래대로 설명 (앱 시험 12/14)
        ("둘 다.", False),
        ("뭐 있어?", False),
    ],
)
def test_misheard_piece_reply_joins_question(reply, joined):
    q = {"text": "줘", "prompt": "어떤 걸 드릴까요?"}
    assert (br._join_target(q, reply) is not None) is joined


def test_misheard_reply_not_joined_for_slot_question():
    q = {"text": "T 조각 놔 줘", "prompt": "어느 칸에 놓을까요?"}
    assert br._join_target(q, "음 발간 거") is None


# ---------- 되묻기 조사 (12/14): 들은 만큼 되돌려 주기 ----------
@pytest.mark.parametrize(
    "text, step",
    [
        ("빨간 거 좋아", ("hand_over", "soma_v", None)),  # "줘" 가 "좋아" 로
        ("빨간 조각 초", ("hand_over", "soma_v", None)),  # "줘" 가 "초" 로
        ("빨간 거 S4", ("pick_place", "soma_v", "S4")),
    ],
)
def test_piece_only_gives_guess(text, step):
    plan, route, guess = _hybrid(text, HAND_Z)
    assert route == "rule" and plan["decision"] == "ask"  # 바로 실행하지 않는다
    assert guess["steps"] == [dict(zip(("skill", "object_id", "slot_id"), step, strict=True))]


@pytest.mark.parametrize("text", ["빨간 거 주지 마", "빨간 거 노란 거", "파란 거 부숴"])
def test_piece_only_guess_not_for_unsafe_or_two(text):
    assert pl.object_only_guess(text, SOMA, SKILLS, SLOTS) is None


@pytest.mark.parametrize(
    "text, obj",
    [("저기 빨간 거 줘", "soma_v"), ("저기요, 파란 조각 줘", "soma_z"),
     ("감사합니다. 오른 나사 줘.", "soma_a")],  # 오른나사 = 초록 A (12/15)
)  # fmt: skip
def test_leading_filler_dropped(text, obj):
    plan = pl.rule_plan(text, SOMA, SKILLS, SLOTS)
    assert plan["decision"] == "execute" and plan["steps"][0]["object_id"] == obj


def test_leading_jeogi_kept_when_pointing():
    plan = pl.rule_plan("저기 있는 거 줘", SOMA, SKILLS, SLOTS)
    assert plan is None or plan["decision"] != "execute"


@pytest.mark.parametrize("text", ["문 열어 줘", "불 꺼 줘"])
def test_cant_do_rejected_not_asked(text):
    plan = pl.rule_plan(text, SOMA, SKILLS, SLOTS)
    assert plan["decision"] == "reject" and plan["reason"] == pl.CANT_DO


@pytest.mark.parametrize("text", ["준비해 줘", "정리 좀 해 봐"])
def test_maybe_job_still_asked(text):
    plan = pl.rule_plan(text, SOMA, SKILLS, SLOTS)
    assert plan is None or plan["decision"] != "reject"


def test_blocked_guess_says_guess_and_why(hub, world, clock, said):  # noqa: F811
    _setup(world)
    old = world.gate_fn

    def gate_fn(text, plan, **kw):
        if plan.get("decision") == "act":
            return {"v": "REJECT", "at": 4, "code": "HANDOVER_FULL", "msg": "전달 칸이 차 있어요."}
        return old(text, plan, **kw)

    world.gate_fn = gate_fn
    b = make(hub, world, clock, said)
    voice(b, "티 조각 에스삼 노아", clock)
    assert "요? 전달 칸이 차 있어요." in said[-1]
    voice(b, "응", clock)
    assert not world.run_calls  # 짐작을 말했을 뿐, 묻지 않았다


@pytest.mark.parametrize(
    "again",
    [
        "뭐라고?",
        "다시 말해 줘",
        "잘 못 들었어요",
        "한 번만 더 얘기해 줄래?",
        "다시 한번 말해 주세요",
        "한번만 다시 들려줘",
    ],
)
def test_again_repeats_question(hub, world, clock, said, again):  # noqa: F811
    _setup(world)
    b = make(hub, world, clock, said)
    voice(b, "티 조각 에스삼 노아", clock)
    prompt = said[-1]
    voice(b, again, clock)
    assert said[-1] == prompt and not world.run_calls
    voice(b, "응", clock)
    assert world.run_calls  # 질문은 그대로 남아 "응" 이면 실행


@pytest.mark.parametrize(
    "again", ["뭐라고?", "아까 뭐랬어?", "다시 한 번 말해 줘", "한 번만 더 말씀해 주세요"]
)
def test_repeat_last_reply_is_speech_only(hub, world, clock, said, again):  # noqa: F811
    b = make(hub, world, clock, said)
    calls = []

    def answer(text, ctx):
        calls.append(text)
        return {"text": "저는 써스데이예요.", "route": "rule"}

    b.parts.answer = answer
    voice(b, "이름이 뭐야?", clock)
    assert voice(b, again, clock) == "answer"
    assert said[-2:] == ["저는 써스데이예요."] * 2
    assert len(calls) == 1 and not world.run_calls and not world.plan_calls


@pytest.mark.parametrize("change", ["time", "other", "stop"])
def test_repeat_does_not_read_stale_reply(hub, world, clock, said, change):  # noqa: F811
    b = make(hub, world, clock, said)
    b.parts.answer = lambda text, ctx: {
        "text": "옛 대답" if "이름" in text else "새 대답",
        "route": "rule",
    }
    voice(b, "이름이 뭐야?", clock)
    if change == "time":
        clock.t += 21
    elif change == "other":
        b._talk("작업이 끝났어요.")
    else:
        b.stop()
    voice(b, "다시 말해 줘", clock)
    assert said[-1] != "옛 대답" and not world.run_calls


@pytest.mark.parametrize(
    "where",
    ["그건 어디야?", "그게 지금 어디에 있어?", "그 조각은 몇 번 칸이야?", "그 블록 어디 있죠?"],
)
def test_previous_piece_location_uses_fresh_table(hub, world, clock, said, where):  # noqa: F811
    b = make(hub, world, clock, said)

    def answer(text, ctx):
        assert text == "T 조각 어디 있어?"
        return {"text": ctx["world_state"]["objects"][0]["slot_id"], "piece_reference": "T 조각"}

    b.parts.answer = answer
    voice(b, "T 조각 어디 있어?", clock)
    before = said[-1]
    world.ws = dict(world.ws, objects=[{"id": "T", "slot_id": "S7"}])
    voice(b, "다시 한 번 말해 줘", clock)
    assert said[-1] == before
    voice(b, where, clock)
    assert said[-1] == "S7" and not world.run_calls
