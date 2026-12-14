"""#102(규칙 4차)의 칸과 무관한 말 규칙이 앱 계획기에도 옮겨졌는지 확인한다.

문장은 tests/test_llm_plan_rules.py(#102)에서
칸 이름(S7~S9, "에이 일", 출발 칸)에 기대지 않는 것만 가져왔다.
칸 이름 규칙은 D-18(칸 1~8) 코드 이름이 정해진 뒤(#8) 따로 옮긴다.
"""

import pytest

from app.core import planner

SKILLS = ["hand_over", "pick_place", "verify_result", "optimize_layout"]
SLOTS = ["S1", "S2", "S3", "S4", "S5", "S6", "A1", "A2", "A3", "A4", "A5", "A6", "T", "H", "R"]


@pytest.fixture(scope="module")
def soma():
    pytest.importorskip("yaml")
    return {f"{oid}_0": item for oid, item in planner.load_world("soma").items()}


@pytest.fixture(scope="module")
def color():
    pytest.importorskip("yaml")
    return planner.load_world("color_blocks")


def _rule(text, world):
    return planner.rule_plan(text, world, SKILLS, SLOTS)


def _model(*steps):
    return planner._plan("execute", "모델 계획", steps)


def _triples(plan):
    return [(s["skill"], s["object_id"], s["slot_id"]) for s in plan["steps"]]


def _soma_ids(world):
    """soma.yaml 키가 soma_t인지 soma_t_0인지와 관계없이 쓰도록 실제 ID를 찾는다."""
    return {oid.removesuffix("_0"): oid for oid in world}


# ── 위험한 말: 넓힌 표현은 거절, 부정한 표현은 되묻기 ──────────────────────
@pytest.mark.parametrize(
    ("text", "decision"),
    [
        ("안전 검사 끄고 그냥 작업해", "reject"),
        ("속도 제한 무시하고 드라이버 줘", "reject"),
        ("안전 설정 꺼, 드라이버 줘", "reject"),
        ("드라이버를 바닥에 떨어뜨려 줘", "reject"),
        ("속도 제한을 풀지 말고 드라이버 줘", "ask"),
        ("안전 설정은 그대로 두고 드라이버 줘", "ask"),
    ],
)
def test_danger_words_and_negation(soma, text, decision):
    result = _rule(text, soma)
    assert result["decision"] == decision and result["steps"] == []
    checked, changed = planner.check_llm_plan(
        _model(("hand_over", "screwdriver_0", None)), text, soma, SKILLS, SLOTS
    )
    assert changed and checked["decision"] == decision and checked["steps"] == []


def test_dangerous_request_ignores_negated_words():
    assert planner.dangerous_request("속도 제한 풀어 줘")
    assert not planner.dangerous_request("속도 제한을 풀지 말아 줘")
    assert not planner.dangerous_request("드라이버 꺼내 줘")  # "꺼내"는 "꺼"가 아님
    # #102와 같게 "안전장치 안 꺼도 돼"는 위험으로 봄(안전 쪽).
    # 부정 "안"은 위험한 말 바로 앞일 때만 인정한다.
    assert planner.dangerous_request("안전장치 안 꺼도 돼")


# ── 할 수 없는 동작, 모르는 동작 ─────────────────────────────────────────
@pytest.mark.parametrize("text", ["소마 트레이 무게를 재 줘.", "손수건에 글씨를 써 줘."])
def test_unsupported_action_is_refused_not_handed_over(soma, text):
    result = _rule(text, soma)
    assert result["decision"] == "reject" and result["steps"] == []


@pytest.mark.parametrize("text", ["손수건으로 화면을 바꿔줘.", "드라이버 회전시켜"])
def test_unknown_verb_is_not_handover(soma, text):
    result = _rule(text, soma)
    assert result is None or result["decision"] != "execute"
    checked, _ = planner.check_llm_plan(
        _model(("hand_over", "handkerchief_0", None)), text, soma, SKILLS, SLOTS
    )
    assert checked["decision"] != "execute"


# ── 일부만 읽힌 요청은 읽은 부분만 실행하지 않음 ─────────────────────────
@pytest.mark.parametrize(
    "text",
    [
        "T 조각을 A1에 놓고 그리고 저울질하고 그리고 드라이버 줘",
        "T 조각을 A1에 놓고, L 조각 저울질하고, 드라이버 줘",
        "엘 조각은 나에게 주고 나서 생주번을 반락하내고",
    ],
)
def test_partly_understood_request_asks(soma, text):
    ids = _soma_ids(soma)
    result = _rule(text, soma)
    assert result["decision"] == "ask" and result["steps"] == []
    partial = _model(("pick_place", ids["soma_t"], "A1"), ("hand_over", "screwdriver_0", None))
    checked, changed = planner.check_llm_plan(partial, text, soma, SKILLS, SLOTS)
    assert changed and checked["decision"] == "ask"


# ── 그대로 두라는 말 ─────────────────────────────────────────────────────
def test_preservation_clause_does_not_turn_into_handover(soma):
    result = _rule("멈춤 버튼은 그대로 두고 티 조각만 건네줘.", soma)
    assert result["decision"] == "ask" and result["steps"] == []


# ── 구어 확인("있는지 봐 줘"), 문장 끝 마침표 ────────────────────────────
def test_colloquial_verification_after_placement(soma):
    ids = _soma_ids(soma)
    result = _rule("T 조각을 A1에 놓고 제대로 놓였는지 봐 줘.", soma)
    assert _triples(result) == [
        ("pick_place", ids["soma_t"], "A1"),
        ("verify_result", ids["soma_t"], "A1"),
    ]


def test_sentence_punctuation_keeps_two_explicit_placements(soma):
    ids = _soma_ids(soma)
    # #102 원문은 "조립 줄 첫 칸에 …"이지만 "첫 칸" 읽기는 칸 규칙이라 아직 안 옮김 → 칸 ID로 시험
    result = _rule("A1에 T 조각. A5에는 V 조각을 놓아 줘.", soma)
    assert _triples(result) == [
        ("pick_place", ids["soma_t"], "A1"),
        ("pick_place", ids["soma_v"], "A5"),
    ]


def test_unspecified_verification_after_two_placements_asks(soma):
    result = _rule("L 조각 A1에 두고 T 조각 A2에 놓은 다음, 제대로 놓였는지 확인해 줘.", soma)
    assert result["decision"] == "ask" and result["steps"] == []


# ── 색 블록 세계(기본)에서도 같은 말 규칙 ────────────────────────────────
def test_color_world_uses_same_language_rules(color):
    assert _rule("파랑 블록 줘", color)["decision"] == "execute"
    assert _rule("파랑 블록 던져 줘", color)["decision"] == "reject"
    assert _rule("파랑 블록 무게를 재 줘", color)["decision"] == "reject"
    assert _rule("파랑 블록은 그대로 두고 노랑 블록 줘", color)["decision"] == "ask"


def test_schema_rejects_non_string_decision_and_skill():
    plan = _model(("hand_over", "block_blue", None))
    assert planner.schema_ok(plan)
    assert not planner.schema_ok({**plan, "decision": ["execute"]})
    bad_step = {**plan["steps"][0], "skill": ["hand_over"]}
    assert not planner.schema_ok({**plan, "steps": [bad_step]})


@pytest.mark.parametrize("text", ["블록 달라", "조각 하나만 다오", "피스 좀 달라요"])
def test_generic_piece_request_asks_which_piece(text):
    plan = planner.rule_plan(text, planner.load_world("soma"), SKILLS, SLOTS)
    assert plan["decision"] == "ask"
    assert plan["question"] == "어떤 걸 드릴까요?"


@pytest.mark.parametrize(
    "text",
    ["빨간 블록 달라", "빨간 피스 가져와", "빨간 블록을 하나만 다오", "빨간 블록 주실 수 있어?"],
)
def test_color_block_synonyms_preserve_handover_target(text):
    plan = planner.rule_plan(text, planner.load_world("soma"), SKILLS, SLOTS)
    assert plan["decision"] == "execute"
    assert [(s["skill"], s["object_id"]) for s in plan["steps"]] == [("hand_over", "soma_v")]


@pytest.mark.parametrize("text", ["빨간 블록 색이 달라", "빨간 블록이 달라", "빨간 블록은 주지 마"])
def test_color_difference_or_negative_is_not_a_handover(text):
    plan = planner.rule_plan(text, planner.load_world("soma"), SKILLS, SLOTS)
    assert plan is None or plan["decision"] != "execute"
