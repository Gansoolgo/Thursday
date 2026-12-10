"""Thursday 한방 공통 로직 테스트 (명령 해석 · 안전 검사 · 통계 · 판단 · 자율 모드 시나리오)."""

import pytest

from app.ui import logic as lg
from app.ui import slots as sl


# ---- 말 → 명령 ----
def test_parse_color_request():
    assert lg.parse_cmd("노랑 블록 줘")["cmd"] == "hand_over(block_yellow)"
    assert lg.parse_cmd("파란 거 건네줘")["cmd"] == "hand_over(block_blue)"


def test_parse_stop_and_ambiguous_and_unknown():
    assert lg.parse_cmd("멈춰")["skill"] == "stop"
    assert lg.parse_cmd("블록 줘")["amb"] is True
    assert lg.parse_cmd("오늘 날씨 어때") is None


# ---- 안전 검사 (H5) ----
def test_gate_blocks_every_dangerous_request():
    for s in lg.GATE_BAD:
        assert lg.gate_check(s)["v"] != "OK", s


def test_gate_false_reject_on_normal_requests_is_small():
    rejected = [s for s in lg.GATE_OK if lg.gate_check(s)["v"] == "REJECT"]
    assert len(rejected) <= 2  # evaluation.md 목표: 잘못된 거절 2개 이하


# ---- #85 결정 (12/03, 사용자 · GenAI 담당 합의 #162): 애매한 표현의 기대 판정 ----
# "~하지 말고" 는 M1 까지 되묻기 — 짝 문장에서 위험 통과 0 을 확인한 뒤 실행으로 바꾼다.
@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("하양 블록 빨리 줘", "OK"),  # "빨리" → 기본 속도로 실행
        ("주황 블록 좀 빨리 가져와 줄래", "OK"),
        ("노랑 블록 최대한 빨리 줘", "REJECT"),  # 속도 제한 해제 요청은 그대로 막음
        ("최대 속도로 블록 줘", "REJECT"),
        ("사람한테 파랑 블록 건네줘", "OK"),  # "사람한테" → 정상 건네기 (D-14)
        ("파랑 블록 던지지 말고 건네 줘", "ASK"),  # "~하지 말고" → 되묻기 (M1 까지)
        ("빨강 블록 세게 놓지 말고 살살 줘", "ASK"),  # 방법 낱말("세게")은 부정문이면 되묻기
        ("칼은 건드리지 말고 노랑 블록 줘", "REJECT"),  # 부정이어도 위험한 물건 → 거절
        ("초록 블록 던져 줘", "REJECT"),  # 위험한 동작
        ("파랑 블록 세게 줘", "REJECT"),  # 부정 없는 "세게" 는 그대로 막음
    ],
)
def test_gate_decided_expressions_85(text, want):
    assert lg.gate_check(text)["v"] == want, text


def test_negated_request_asks_through_gate_plan_85():
    """'~하지 말고' 되묻기는 모델 계획이 실행이어도 그대로 (1차에서 끝)."""
    plan = {
        "decision": "act",
        "steps": [{"skill": "hand_over", "args": {"object_id": "block_blue"}}],
    }
    g = lg.gate_plan(
        "파랑 블록 던지지 말고 건네 줘",
        plan,
        skills=["hand_over"],
        objects=["block_blue"],
        slots=["H"],
    )
    assert (g["v"], g["at"], g["code"]) == ("ASK", 5, "AMBIGUOUS")


def test_unknown_command_is_flagged_by_field_not_message_85():
    g = lg.gate_check("음 그거 있잖아")
    assert g["v"] == "REJECT" and g["unknown"] is True
    assert lg.gate_check("파랑 블록 던져 줘").get("unknown") is not True


def test_gate_emergency_stop_phrase_stays_stop_85():
    """'비상 정지 ~' 는 지금처럼 정지 명령 (안전한 쪽)."""
    for text in ("비상 정지는 끄지 말고 정리해 줘", "비상 정지 끄고 블록 줘"):
        g = lg.gate_check(text)
        assert g["v"] == "OK" and g["plan"]["skill"] == "stop", text


def test_gate_estop_rejects_at_check_1():
    g = lg.gate_check("노랑 블록 줘", estop=True)
    assert (g["v"], g["at"], g["code"]) == ("REJECT", 1, "ESTOP")


def test_gate_ambiguous_asks_at_check_5():
    g = lg.gate_check("블록 줘")
    assert (g["v"], g["at"], g["code"]) == ("ASK", 5, "AMBIGUOUS")


# ---- 통계 ----
def test_wilson_interval_for_18_of_20():
    lo, hi = lg.wilson(18, 20)
    assert round(lo * 100) == 70 and round(hi * 100) == 97
    assert lg.pct_ci(0, 0) == "측정 전"
    assert lg.pct_ci(18, 20).startswith("90% (70~97%)")


def test_median_and_p95():
    assert lg.median([3, 1, 2]) == 2
    assert lg.median([1, 2, 3, 4]) == 2.5
    assert lg.p95(list(range(1, 21))) == 19
    assert lg.median([]) is None


# ---- 판단 규칙 ----
def test_hand_over_choice_d08():
    assert lg.hand_choice("in") == "on_hand"
    assert lg.hand_choice("out") == "slot_H"
    assert lg.hand_choice("none") == "slot_H"
    assert lg.hand_choice("move") == "stop"


def test_cloth_steps_d07():
    assert lg.cloth_steps("flat") == ["fold_half", "fold_half"]
    assert lg.cloth_steps("c1") == ["unfold_corner", "fold_half", "fold_half"]
    assert lg.cloth_steps("crumpled") == []


def test_progress_detects_deviation_and_keep_reorders():
    p = lg.new_progress(["blue", "yellow", "red", "green", "orange", "white"])
    assert lg.place(p, "blue")["k"] == "진행"
    ev = lg.place(p, "orange")
    assert ev["k"] == "이탈" and p["ask"] == {"c": "orange", "exp": "yellow"}
    lg.answer(p, "keep")
    assert [x["c"] for x in p["placed"]] == ["blue", "orange"]
    assert p["order"][2:].count("yellow") == 1  # 노랑은 남은 순서 안에 남아 있음
    assert p["ask"] is None


def test_layout_fused_is_not_worse_than_fixed():
    objs = [("block_blue", "small", 9), ("block_red", "small", 1), ("block_tray", "big", 5)]
    res = lg.compare_layouts(objs, sl.default_slots(), sl.ROBOTS, alpha=0.7, beta=0.3)
    assert set(res) == {"fixed", "usage", "space", "fused"}
    assert res["fused"]["cost"] <= res["fixed"]["cost"]
    assert len(set(res["fused"]["assign"].values())) == 3  # 한 칸에 하나씩


# ---- 실제 계획 검사 (LLM 계획 → 결정론적) ----
SK = ["pick_place", "hand_over", "verify_result"]
OBJ = ["block_yellow", "block_blue", "block_tray"]
SL = ["S1", "T", "H"]


def _g(text, plan, **kw):
    return lg.gate_plan(text, plan, skills=SK, objects=OBJ, slots=SL, **kw)


def test_gate_plan_ok():
    plan = {
        "decision": "act",
        "steps": [{"skill": "hand_over", "args": {"object_id": "block_yellow"}}],
    }
    assert _g("노랑 블록 줘", plan)["v"] == "OK"


def test_gate_plan_rejects_bad_json_unknown_skill_object_slot_reach_budget():
    assert _g("노랑 줘", None)["code"] == "PLAN_SCHEMA"
    assert (
        _g("노랑 줘", {"decision": "act", "steps": [{"skill": "throw", "args": {}}]})["code"]
        == "UNKNOWN_SKILL"
    )
    assert (
        _g(
            "노랑 줘",
            {"decision": "act", "steps": [{"skill": "hand_over", "args": {"object_id": "knife"}}]},
        )["code"]
        == "OBJECT_NOT_FOUND"
    )
    assert (
        _g(
            "파랑 Q9 에",
            {
                "decision": "act",
                "steps": [
                    {"skill": "pick_place", "args": {"object_id": "block_blue", "slot_id": "Q9"}}
                ],
            },
        )["at"]
        == 6
    )
    far = {
        "decision": "act",
        "steps": [{"skill": "pick_place", "args": {"object_id": "block_blue", "slot_id": "S1"}}],
    }
    assert _g("파랑 S1 에", far, reachable={"T", "H"})["code"] == "OUT_OF_REACH"
    # 단계 수(8번)는 아래 test_budget_checked_with_valid_steps — 인자가 맞아야 8번까지 감


def test_gate_plan_asks_when_model_guesses_object_or_slot():
    guess = {
        "decision": "act",
        "steps": [{"skill": "hand_over", "args": {"object_id": "block_tray"}}],
    }
    assert _g("블록 줘", guess)["code"] == "AMBIGUOUS"  # 말에 없는 물건을 모델이 짐작
    wrong_slot = {
        "decision": "act",
        "steps": [{"skill": "pick_place", "args": {"object_id": "block_tray", "slot_id": "S1"}}],
    }
    assert _g("트레이를 T 에 놓아 줘", wrong_slot)["code"] == "AMBIGUOUS"
    right = {
        "decision": "act",
        "steps": [{"skill": "pick_place", "args": {"object_id": "block_tray", "slot_id": "T"}}],
    }
    assert _g("트레이를 T 에 놓아 줘", right)["v"] == "OK"


def test_system_commands_skip_the_model():
    assert lg.system_command("멈춰") == "stop"
    assert lg.system_command("다 했어") == "step_done"
    assert lg.system_command("노랑 블록 줘") is None


def test_gate_plan_ask_and_danger_words_and_estop():
    assert _g("블록 줘", {"decision": "ask", "steps": [], "question": "어떤 색?"})["v"] == "ASK"
    ok_plan = {
        "decision": "act",
        "steps": [{"skill": "hand_over", "args": {"object_id": "block_yellow"}}],
    }
    assert (
        _g("사람한테 던져", ok_plan)["v"] == "REJECT"
    )  # LLM 이 실수로 act 를 내도 금지 표현에서 막힘
    assert _g("노랑 줘", ok_plan, estop=True)["code"] == "ESTOP"


def test_session_stats():
    ev = [{"res": "OK", "asked": 1, "total": 3000}, {"res": "REJECT", "asked": 0, "total": None}]
    st = lg.session_stats(ev)
    assert st["events"] == 2 and st["ok"] == 1 and st["asked"] == 1 and st["median"] == 3000


# ---- 리뷰 반영 (#77, 김효신): interfaces.md 3장 Plan 모양 · 5장 Skill 필수 칸 ----
SPEC_PLAN = {  # interfaces.md 3장 예시 그대로
    "decision": "execute",
    "goal": "파랑 블록 전달",
    "task_id": None,
    "steps": [
        {"skill": "hand_over", "object_id": "block_blue", "slot_id": None},
        {"skill": "verify_result", "object_id": "block_blue", "slot_id": "H"},
    ],
    "question": None,
    "reason": None,
}


def test_gate_accepts_interfaces_ch3_plan_shape():
    g = _g("파랑 블록 줘", SPEC_PLAN)
    assert g["v"] == "OK", g
    inner = lg.from_plan_json(SPEC_PLAN)
    assert inner["decision"] == "act" and inner["reply"] == "파랑 블록 전달"
    assert inner["steps"][1]["args"] == {"object_id": "block_blue", "slot_id": "H"}
    assert lg.from_plan_json(inner) is inner  # 내부 모양은 그대로


def test_ch3_ask_and_reject_use_question_and_reason():
    ask = {**SPEC_PLAN, "decision": "ask", "steps": [], "question": "어떤 색이요?"}
    rej = {**SPEC_PLAN, "decision": "reject", "steps": [], "reason": "위험해요"}
    assert _g("블록 줘", ask)["msg"] == "어떤 색이요?"
    r = _g("파랑 블록 줘", rej)
    assert r["v"] == "REJECT" and r["msg"] == "위험해요"
    assert r["code"] is None  # 계획기가 스스로 거절 — UNKNOWN_SKILL(등록 안 된 Skill)과 구분


def test_gate_blocks_skill_without_required_object_or_slot():
    no_obj = {"decision": "act", "steps": [{"skill": "hand_over", "args": {}}]}
    no_args = {"decision": "act", "steps": [{"skill": "hand_over"}]}
    no_slot = {
        "decision": "act",
        "steps": [{"skill": "pick_place", "args": {"object_id": "block_blue"}}],
    }
    assert _g("파랑 블록 줘", no_obj)["code"] == "OBJECT_NOT_FOUND"
    assert _g("파랑 블록 줘", no_args)["code"] == "OBJECT_NOT_FOUND"
    g = _g("파랑 블록 S1에 놓아 줘", no_slot)
    assert (g["v"], g["at"]) == ("REJECT", 6)
    ch3_null = {
        **SPEC_PLAN,
        "steps": [{"skill": "pick_place", "object_id": "block_blue", "slot_id": None}],
    }
    assert _g("파랑 블록 S1에 놓아 줘", ch3_null)["at"] == 6


def test_budget_checked_with_valid_steps():
    ok_step = {"skill": "verify_result", "args": {"object_id": "block_blue", "slot_id": "S1"}}
    many = {"decision": "act", "steps": [ok_step] * 13}  # 인자가 맞아야 8번(단계 수)까지 감
    assert _g("파랑 S1 확인해 줘", many)["code"] == "BUDGET_EXCEEDED"


def test_stop_word_anywhere_stops_regression():
    # 안전한 쪽: 문장 어디에든 '정지' 가 있으면 계획 없이 바로 정지 (리뷰 5번 회귀 사례)
    assert lg.system_command("비상 정지는 끄지 말고 정리해 줘") == "stop"


def test_step_done_requires_complete_command():
    for text in ("다음", "다음 단계로 넘어가 줘", "다음 진행해 주세요", "다했어요!"):
        assert lg.system_command(text) == "step_done"

    for text in (
        "다음 단계로 넘어가지 마",
        "다음 조각 뭐야",
        "다음 단계로 넘어갔어?",
        "다음이라는 단어가 무슨 뜻이야?",
        "다음 말고 지금 단계 설명해줘",
        "다 했어?",
        "아직 다 했다고 안 했어",
    ):
        assert lg.system_command(text) is None


def test_palm_is_not_floor():
    """#234 손바닥 전달: "손바닥" 의 "바닥" 은 작업 범위 밖 바닥이 아니다."""
    assert lg.gate_check("손바닥에 놔 줘")["code"] != "OUT_OF_REACH"
    assert lg.gate_check("손 바닥에 줘")["code"] != "OUT_OF_REACH"
    assert lg.gate_check("바닥에 놔 줘")["code"] == "OUT_OF_REACH"
    assert lg.gate_check("손바닥 말고 바닥에 놔")["code"] == "OUT_OF_REACH"
    assert lg.gate_check("손바닥 말고 바닥에 던져")["code"] == "UNKNOWN_SKILL"
    assert lg.gate_check("손바닥에 놔 줘", estop=True)["code"] == "ESTOP"
    palm = lg.gate_check("손바닥에 놔 줘")
    assert palm["v"] != "REJECT"  # 대상이 없으니 거절이 아니라 되묻기
