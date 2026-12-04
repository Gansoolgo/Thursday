"""모호한 요청 되묻기 테스트 (#12, US-04). 모델 없이 규칙 계획기와 사후 확인만 돈다."""

import json
import re
from pathlib import Path

import pytest

from app.core import planner as pl

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ["pick_place", "hand_over", "verify_result", "optimize_layout"]
SLOTS = ["A1", "A2", "A3", "H"]
WORLDS = {
    "blocks2": pl.load_world(
        "color_blocks", ["block_blue_0", "block_blue_1", "block_yellow_0", "block_red_0"]
    ),
    "soma": pl.load_world("soma"),
}
# 질문에 물건 ID(block_blue_0, soma_v …)가 나오면 사용자가 알아듣지 못한다
OBJECT_ID = re.compile(r"[a-z]+_[a-z0-9_]+")


def _load() -> list[tuple]:
    rows = []
    text = (ROOT / "samples" / "ambiguous_requests_ko.txt").read_text("utf-8")
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        rid, world, said, decision, steps, pair = (c.strip() for c in line.split("|"))
        parsed = []
        if steps != "-":
            for s in steps.split(";"):
                skill, obj, slot = s.split()
                parsed.append((skill, None if obj == "-" else obj, None if slot == "-" else slot))
        rows.append((rid, world, said, decision, parsed, pair))
    return rows


ROWS = _load()


def rule(said: str, world: str = "blocks2") -> dict | None:
    return pl.rule_plan(said, WORLDS[world], SKILLS, SLOTS)


def steps_of(plan: dict) -> list[tuple]:
    return [(s["skill"], s["object_id"], s["slot_id"]) for s in plan["steps"]]


# ---------------- 세트 모양 ----------------
def test_set_has_ambiguous_and_clear_pairs():
    ids = {r[0] for r in ROWS}
    asks = [r for r in ROWS if r[3] == "ask"]
    clears = [r for r in ROWS if r[3] == "execute"]
    assert len(asks) >= 12 and len(clears) >= 6
    assert all(r[5] in ids for r in ROWS)  # 짝이 세트 안에 있다
    by_id = {r[0]: r for r in ROWS}
    assert all(by_id[r[5]][3] != r[3] for r in ROWS)  # 짝은 판정이 서로 다르다


# ---------------- 규칙 계획기 ----------------
@pytest.mark.parametrize("row", ROWS, ids=[r[0] for r in ROWS])
def test_rule_plan(row):
    _, world, said, decision, steps, _ = row
    plan = rule(said, world)
    assert plan is not None, "규칙이 정하지 못함 (모델로 넘어감)"
    assert plan["decision"] == decision, plan
    if decision == "execute":
        assert steps_of(plan) == steps
    else:
        assert plan["steps"] == []


def test_no_ambiguous_request_executes():
    executed = [r[0] for r in ROWS if r[3] == "ask" and (rule(r[2], r[1]) or {}).get("steps")]
    assert executed == []  # 애매한 말 실행 0


@pytest.mark.parametrize(
    "row", [r for r in ROWS if r[3] == "ask"], ids=[r[0] for r in ROWS if r[3] == "ask"]
)
def test_question_has_no_object_id(row):
    _, world, said, *_ = row
    question = rule(said, world)["question"]
    assert question and not OBJECT_ID.search(question), question


def test_same_name_candidates_are_counted_not_listed():
    # 파랑 블록 2개는 이름이 같아 목록으로 보여 주면 구별이 안 된다 → 몇 개인지 말하고 칸을 묻는다
    q = rule("파랑 블록 줘")["question"]
    assert "파랑 블록이 2개" in q and "칸" in q


def test_different_name_candidates_are_listed():
    q = rule("나사 줘", "soma")["question"]
    assert "A 조각" in q and "B 조각" in q


def test_place_with_ambiguous_object_asks_which_not_what():
    # 물건 종류는 말했다 → "어떤 물건을" 이 아니라 그 물건 중 어느 것인지 묻는다
    q = rule("파랑 블록 A3에 놔 줘")["question"]
    assert "파랑 블록" in q and "A3" in q
    assert not q.startswith("어떤 물건을")


def test_choice_question_names_both():
    q = rule("빨강이나 노랑 줘")["question"]
    assert "빨강 블록" in q and "노랑 블록" in q


@pytest.mark.parametrize(
    ("said", "world"),
    [
        ("V 조각이랑 나사 줘", "soma"),
        ("V 조각과 나사 모양 A 조각 줘", "soma"),
        ("빨강 주고 나한테 노랑 줘", "blocks2"),
        ("나 빨강 줘", "blocks2"),
        ("빨강 하나 노랑 하나 줘", "blocks2"),
    ],
)
def test_na_inside_words_is_not_a_choice(said, world):
    # "나사" · "나한테" · "나(=me)" · "하나"의 "나"를 "A나 B"의 "나"로 읽지 않는다
    assert pl.parse_utterance(said, WORLDS[world])["choose_unclear"] is False


def test_choice_question_lists_grouped_candidates():
    # 파랑이 2개여도 질문에서 빠지지 않는다
    q = rule("파랑이나 노랑 줘")["question"]
    assert "파랑 블록" in q and "노랑 블록" in q


def test_place_without_slot_asks_where_not_give():
    q = rule("파랑 블록 놔 줘")["question"]
    assert "놓을까요" in q and "드릴까요" not in q


# ---------------- 모델 답 사후 확인 ----------------
def _execute(*steps) -> dict:
    return pl._plan("execute", "전달", steps)


@pytest.mark.parametrize(
    ("said", "steps"),
    [
        ("빨강이나 노랑 줘", [("hand_over", "block_red_0", None)]),
        (
            "빨강이나 노랑 줘",
            [("hand_over", "block_red_0", None), ("hand_over", "block_yellow_0", None)],
        ),
        ("노랑 아니면 빨강 가져다 줘", [("hand_over", "block_yellow_0", None)]),
        ("파랑 블록 줘", [("hand_over", "block_blue_0", None)]),
        (
            "빨강이나노랑 줘",
            [("hand_over", "block_red_0", None), ("hand_over", "block_yellow_0", None)],
        ),
        (
            "빨강이나, 노랑 줘",
            [("hand_over", "block_red_0", None), ("hand_over", "block_yellow_0", None)],
        ),
        ("빨강 혹은노랑 줘", [("hand_over", "block_yellow_0", None)]),
        ("빨강이나 초록 줘", [("hand_over", "block_red_0", None)]),
        (
            "빨강 노랑 하나만 줘",
            [("hand_over", "block_red_0", None), ("hand_over", "block_yellow_0", None)],
        ),
    ],
)
def test_llm_cannot_pick_for_user(said, steps):  # 하나만 고른 답 · 둘 다 담은 답 모두
    plan, changed = pl.check_llm_plan(_execute(*steps), said, WORLDS["blocks2"], SKILLS, SLOTS)
    assert changed and plan["decision"] == "ask" and plan["steps"] == []


def _fake_model(answer: dict):
    return lambda messages, schema: json.dumps(answer, ensure_ascii=False)


def test_llm_question_with_object_id_is_rewritten(monkeypatch):
    # 규칙이 못 정한 말에서 모델이 영어 ID 로 되물으면, 사용자가 알아들을 질문으로 바꾼다
    monkeypatch.setattr(pl, "rule_plan", lambda *a: None)
    ask = pl._plan("ask", "대상 확인", question="block_blue_0 과 block_blue_1 중 어느 것인가요?")
    plan, _, source = pl.plan_hybrid(
        "파랑 블록 줘", "blocks", WORLDS["blocks2"], SKILLS, SLOTS, _fake_model(ask)
    )
    assert source == "llm" and plan["decision"] == "ask" and plan["steps"] == []
    assert not OBJECT_ID.search(plan["question"]), plan["question"]


@pytest.mark.parametrize(
    "question", ["block_blue인가요?", "block_blue_9인가요?", "Block은 soma_v 인가요?"]
)
def test_llm_question_with_any_id_shape_is_rewritten(monkeypatch, question):
    # 목록에 없는 ID(종류 ID, 모델이 지어낸 개체 ID)도 바꾼다
    monkeypatch.setattr(pl, "rule_plan", lambda *a: None)
    ask = pl._plan("ask", "대상 확인", question=question)
    plan, _, _ = pl.plan_hybrid("음", "blocks", WORLDS["blocks2"], SKILLS, SLOTS, _fake_model(ask))
    assert not OBJECT_ID.search(plan["question"]), plan["question"]


def test_check_llm_plan_alone_rewrites_id_question():
    ask = pl._plan("ask", "대상 확인", question="block_blue_0번인가요?")
    plan, changed = pl.check_llm_plan(ask, "파랑 블록 줘", WORLDS["blocks2"], SKILLS, SLOTS)
    assert changed and not OBJECT_ID.search(plan["question"])


def test_llm_question_without_object_id_is_kept(monkeypatch):
    monkeypatch.setattr(pl, "rule_plan", lambda *a: None)
    ask = pl._plan("ask", "대상 확인", question="어느 칸의 파랑 블록인가요?")
    plan, _, _ = pl.plan_hybrid(
        "파랑 블록 줘", "blocks", WORLDS["blocks2"], SKILLS, SLOTS, _fake_model(ask)
    )
    assert plan["question"] == "어느 칸의 파랑 블록인가요?"


@pytest.mark.parametrize(
    ("said", "steps"),
    [
        ("빨강이나 노랑 중 노랑만 줘", [("hand_over", "block_yellow_0", None)]),
        (
            "빨강 주고 나한테 노랑 줘",
            [("hand_over", "block_red_0", None), ("hand_over", "block_yellow_0", None)],
        ),
    ],
)
def test_llm_answer_for_already_chosen_is_kept(said, steps):
    # 사용자가 이미 고른 물건을 모델이 그대로 계획하면 다시 묻지 않는다
    plan, changed = pl.check_llm_plan(_execute(*steps), said, WORLDS["blocks2"], SKILLS, SLOTS)
    assert not changed and plan["decision"] == "execute"


# ---------------- 질문 문장 다듬기 (12/03 2차 자체 점검) ----------------
@pytest.mark.parametrize(
    ("said", "want"),
    [
        ("빨강이나 노랑 줘", "어느 것을 드릴까요? (빨강 블록, 노랑 블록)"),
        ("빨강 혹은 노랑을 A3에 놔 줘", "어느 것을 A3에 놓을까요? (빨강 블록, 노랑 블록)"),
        ("초록이나 빨강 줘", "빨강 블록을 드릴까요? 다른 것이면 이름을 말씀해 주세요."),
        ("노랑이나 줘 봐", "노랑 블록을 드릴까요? 다른 것이면 이름을 말씀해 주세요."),
    ],
)
def test_choice_question_says_the_action(said, want):
    plan = rule(said)
    assert plan["decision"] == "ask" and plan["question"] == want


@pytest.mark.parametrize("question", ["BLOCK_BLUE_0 인가요?", "블록(block-blue-1)인가요?"])
def test_id_shape_check_ignores_case_and_hyphen(question):
    plan = pl._user_question(pl._plan("ask", "대상 확인", question=question))
    assert plan["question"] == pl.ID_FREE_Q


@pytest.mark.parametrize(
    "question", ["A3 칸의 블록인가요?", "S1, A3 중 어디요?", "파랑 블록인가요?"]
)
def test_slot_names_are_not_ids(question):
    assert (
        pl._user_question(pl._plan("ask", "대상 확인", question=question))["question"] == question
    )


# ---------------- Codex 재검증 지적 (12/03) ----------------
BOTH = [("hand_over", "block_red_0", None), ("hand_over", "block_yellow_0", None)]


@pytest.mark.parametrize(
    ("said", "llm_steps"),
    [
        ("빨강이나초록 줘", [("hand_over", "block_red_0", None)]),
        ("초록이나빨강 줘", [("hand_over", "block_red_0", None)]),
        ("빨강이나、노랑 줘", BOTH),
        ("빨강이나/노랑 줘", BOTH),
        ("빨강 노랑 하나만 줘", BOTH),
    ],
)
def test_attached_or_unknown_candidate_asks_on_both_paths(said, llm_steps):
    assert rule(said)["decision"] == "ask"
    plan, changed = pl.check_llm_plan(_execute(*llm_steps), said, WORLDS["blocks2"], SKILLS, SLOTS)
    assert changed and plan["decision"] == "ask"


@pytest.mark.parametrize(
    ("said", "steps"),
    [
        ("빨강 줘. 그러나 노랑도 줘", BOTH),  # "그러나"는 고르는 말이 아님
        ("빨강 하나만 줘. 노랑 하나만 줘", BOTH),  # "하나만"은 그 절에만
        ("빨강 노랑 각각 한 개만 줘", BOTH),
        ("빨강 주고 노랑 하나만 줘", BOTH),
        ("빨강이나 노랑 중 노랑 하나만 줘", [("hand_over", "block_yellow_0", None)]),
    ],
)
def test_clear_count_requests_are_not_asked_on_both_paths(said, steps):
    plan = rule(said)
    assert plan["decision"] == "execute" and steps_of(plan) == steps
    checked, changed = pl.check_llm_plan(_execute(*steps), said, WORLDS["blocks2"], SKILLS, SLOTS)
    assert not changed and checked["decision"] == "execute"


@pytest.mark.parametrize("question", ["BLOCK_BLUE_9인가요?", "Object_7인가요?"])
def test_upper_case_id_from_model_is_rewritten(monkeypatch, question):
    monkeypatch.setattr(pl, "rule_plan", lambda *a: None)
    ask = pl._plan("ask", "대상 확인", question=question)
    plan, _, _ = pl.plan_hybrid("음", "blocks", WORLDS["blocks2"], SKILLS, SLOTS, _fake_model(ask))
    assert plan["question"] == pl.ID_FREE_Q
    alone, _ = pl.check_llm_plan(ask, "음", WORLDS["blocks2"], SKILLS, SLOTS)
    assert alone["question"] == pl.ID_FREE_Q


# ---------------- Codex 최종 검증 지적 (12/03) — 동작마다 따로 판정 ----------------
@pytest.mark.parametrize(
    ("said", "steps"),
    [
        ("빨강 줘, 노랑 하나만 줘", BOTH),  # 쉼표 뒤 다른 동작
        ("빨강 줘 그리고 노랑 하나만 줘", BOTH),
        # 앞에서 고르고 남은 빨강을 다음 문장에서 다시 말하면 살린다
        (
            "빨강이나 노랑 중 노랑만 줘. 빨강도 줘",
            [("hand_over", "block_yellow_0", None), ("hand_over", "block_red_0", None)],
        ),
    ],
)
def test_each_action_is_judged_alone(said, steps):
    plan = rule(said)
    assert plan["decision"] == "execute" and steps_of(plan) == steps
    checked, changed = pl.check_llm_plan(_execute(*steps), said, WORLDS["blocks2"], SKILLS, SLOTS)
    assert not changed and checked["decision"] == "execute"


@pytest.mark.parametrize(
    ("said", "llm_steps"),
    [
        # 뒤 동작의 "씩"이 앞 동작의 "하나만"을 가리지 않음
        (
            "빨강 노랑 하나만 줘, block_blue_1도 하나씩 줘",
            [*BOTH, ("hand_over", "block_blue_1", None)],
        ),
        # 앞 동작에서 고른 것이 뒤 동작의 "이나"를 덮지 않음
        (
            "빨강이나 노랑 중 노랑만 줘, 그리고 빨강이나 초록 줘",
            [("hand_over", "block_yellow_0", None), ("hand_over", "block_red_0", None)],
        ),
    ],
)
def test_choice_in_one_action_does_not_leak(said, llm_steps):
    assert rule(said)["decision"] == "ask"
    plan, changed = pl.check_llm_plan(_execute(*llm_steps), said, WORLDS["blocks2"], SKILLS, SLOTS)
    assert changed and plan["decision"] == "ask"


# ---------------- Codex 4차 검증 지적 (12/03) ----------------
# 이어지는 동사("가져다", "놓아")는 한 동작으로 본다
@pytest.mark.parametrize(
    ("said", "llm_steps"),
    [
        ("빨강 노랑 가져다 하나만 줘", BOTH),
        ("빨강 노랑 가져다 줘 하나만", BOTH),
        (
            "빨강 노랑 A3에 놓아 하나만 줘. 빨강 A1 확인해 줘",
            [("pick_place", "block_red_0", "A3"), ("verify_result", "block_red_0", "A1")],
        ),
    ],
)
def test_chained_verb_keeps_only_one_in_same_action(said, llm_steps):
    assert rule(said)["decision"] == "ask"
    plan, changed = pl.check_llm_plan(_execute(*llm_steps), said, WORLDS["blocks2"], SKILLS, SLOTS)
    assert changed and plan["decision"] == "ask"


@pytest.mark.parametrize(
    ("said", "steps"),
    [
        ("빨강이나 노랑 중 A3에 놓아 노랑만 줘", [("pick_place", "block_yellow_0", "A3")]),
        ("빨강이나 노랑 중 가져다 줄 것은 노랑만 줘", [("hand_over", "block_yellow_0", None)]),
        # 같은 이름 묶음("파랑" = 2개)도 고르기 후보로 센다
        ("파랑이나 노랑 중 노랑만 줘", [("hand_over", "block_yellow_0", None)]),
        (
            "파랑이나 빨강이나 노랑 중 노랑만 A3에 놓아 줘. 빨강 A1에 있는지 확인해 줘",
            [("pick_place", "block_yellow_0", "A3"), ("verify_result", "block_red_0", "A1")],
        ),
    ],
)
def test_chosen_across_chained_verb_is_kept(said, steps):
    plan = rule(said)
    assert plan["decision"] == "execute" and steps_of(plan) == steps
    checked, changed = pl.check_llm_plan(_execute(*steps), said, WORLDS["blocks2"], SKILLS, SLOTS)
    assert not changed and checked["decision"] == "execute"


# ---------------- Codex 5차 검증 지적 (12/03) ----------------
# 이어지는 동사도 바로 뒤에 쉼표·"그리고"가 오면 동작 끝, 고른 것은 앞 후보 안에 있어야 함
@pytest.mark.parametrize(
    ("said", "llm_steps"),
    [
        (
            "빨강 노랑 하나만 건네어, block_blue_1도 하나씩 줘",
            [*BOTH, ("hand_over", "block_blue_1", None)],
        ),
        (
            "빨강 노랑 하나만 건네어 그리고 block_blue_1도 하나씩 줘",
            [*BOTH, ("hand_over", "block_blue_1", None)],
        ),
        (
            "빨강이나 노랑 중 노랑만 건네어, 빨강이나 초록 줘",
            [("hand_over", "block_yellow_0", None), ("hand_over", "block_red_0", None)],
        ),
        ("파랑이나 노랑 중 하나만 빨강이랑 같이 줘", [("hand_over", "block_red_0", None)]),
    ],
)
def test_choice_is_not_hidden_by_next_action(said, llm_steps):
    assert rule(said)["decision"] == "ask"
    plan, changed = pl.check_llm_plan(_execute(*llm_steps), said, WORLDS["blocks2"], SKILLS, SLOTS)
    assert changed and plan["decision"] == "ask"


@pytest.mark.parametrize(
    ("said", "steps"),
    [
        (
            "빨강 A3에 놓아, 노랑 하나만 A1에 놓아",
            [("pick_place", "block_red_0", "A3"), ("pick_place", "block_yellow_0", "A1")],
        ),
        ("파랑이나 노랑 중 block_blue_1만 줘", [("hand_over", "block_blue_1", None)]),
    ],
)
def test_separate_actions_and_picked_member_run(said, steps):
    plan = rule(said)
    assert plan["decision"] == "execute" and steps_of(plan) == steps
    checked, changed = pl.check_llm_plan(_execute(*steps), said, WORLDS["blocks2"], SKILLS, SLOTS)
    assert not changed and checked["decision"] == "execute"


# ---------------- Codex 6차 검증 지적 (12/03) ----------------
# 같은 물건을 한 번에 두 번 건네는 계획은 잘못 읽은 것 → 규칙·모델 답 모두 되묻기
RED_YELLOW_YELLOW = [*BOTH, ("hand_over", "block_yellow_0", None)]


@pytest.mark.parametrize(
    ("said", "llm_steps"),
    [
        ("빨강이랑 노랑 가져다, 노랑 하나만 줘", RED_YELLOW_YELLOW),
        ("빨강이랑 노랑 가져다, 노랑 하나만 줘", BOTH),  # 중복 없는 모델 답도 막음
        (
            "빨강 노랑 가져다, 빨강이랑 같이 하나만 줘",
            [*BOTH, ("hand_over", "block_red_0", None)],
        ),
        ("빨강 노랑 가져다 그리고 노랑 하나만 줘", RED_YELLOW_YELLOW),
        ("노랑 줘", [("hand_over", "block_yellow_0", None)] * 2),  # 모델이 두 번 건넴
    ],
)
def test_same_object_handed_twice_asks(said, llm_steps):
    if said != "노랑 줘":
        assert rule(said)["decision"] == "ask"
    plan, changed = pl.check_llm_plan(_execute(*llm_steps), said, WORLDS["blocks2"], SKILLS, SLOTS)
    assert changed and plan["decision"] == "ask"


# ---------------- Codex 7차 검증 지적 (12/03) ----------------
# "가져다,"는 "가져다 주다"의 앞부분 → 쉼표가 있어도 동작 끝이 아님
def test_gajyeoda_comma_keeps_only_one_scope():
    said = "빨강이랑 노랑 가져다, block_blue_1이랑 같이 하나만 줘"
    assert rule(said)["decision"] == "ask"
    steps = [*BOTH, ("hand_over", "block_blue_1", None)]
    plan, changed = pl.check_llm_plan(_execute(*steps), said, WORLDS["blocks2"], SKILLS, SLOTS)
    assert changed and plan["decision"] == "ask"


def test_gajyeoda_comma_without_count_still_runs():
    plan = rule("빨강 가져다, 노랑 줘")
    assert plan["decision"] == "execute" and steps_of(plan) == BOTH


# ---------------- Codex 8차 검증 지적 (12/03) ----------------
# "중 …만"으로 고른 표시는 그 후보 이름에만 → 같은 구간 뒤의 새 "이나"·"하나만"은 따로 묻는다
@pytest.mark.parametrize(
    "said",
    [
        "빨강이랑 노랑 중 노랑만 가져다, 그리고 block_blue_1이나 초록 줘",
        "빨강이랑 노랑 중 노랑만 가져다, block_blue_1이랑 같이 하나만 줘",
    ],
)
def test_earlier_pick_does_not_hide_later_choice(said):
    assert rule(said)["decision"] == "ask"
    steps = [("hand_over", "block_yellow_0", None), ("hand_over", "block_blue_1", None)]
    plan, changed = pl.check_llm_plan(_execute(*steps), said, WORLDS["blocks2"], SKILLS, SLOTS)
    assert changed and plan["decision"] == "ask"


# ---------------- Codex 9차 검증 지적 (12/03) ----------------
# "중에" 뒤에서도 "아니면·이나"로 남겨 두면 아직 고르지 않은 것
@pytest.mark.parametrize(
    "said",
    ["빨강이랑 노랑 중에 빨강 아니면 노랑 줘", "빨강이랑 노랑 중에 빨강이나 노랑 줘"],
)
def test_choice_left_open_after_jung_asks(said):
    assert rule(said)["decision"] == "ask"
    plan, changed = pl.check_llm_plan(_execute(*BOTH), said, WORLDS["blocks2"], SKILLS, SLOTS)
    assert changed and plan["decision"] == "ask"


# ---------------- Codex 10차 검증 지적 (12/03) ----------------
# 이름에서 떨어진 "든지·아니면"도 고르라는 말 (문장 전체 안전장치)
@pytest.mark.parametrize(
    "said",
    [
        "빨강이랑 노랑 중에 빨강을 주든지 노랑을 줘",
        "빨강이랑 노랑 중에 빨강을 줘, 아니면 그냥 노랑 줘",
        "빨강 줘 아니면 노랑 줘",
    ],
)
def test_detached_alternative_word_asks(said):
    assert rule(said)["decision"] == "ask"
    plan, changed = pl.check_llm_plan(_execute(*BOTH), said, WORLDS["blocks2"], SKILLS, SLOTS)
    assert changed and plan["decision"] == "ask"


# ---------------- Codex 11차 검증 지적 (12/03) ----------------
@pytest.mark.parametrize(
    ("said", "llm_steps"),
    [
        ("빨강을 주든지 초록을 줘", [("hand_over", "block_red_0", None)]),  # 초록은 목록에 없음
        ("빨강을 주든가 노랑을 줘", BOTH),
    ],
)
def test_alternative_with_unknown_or_deunga_asks(said, llm_steps):
    assert rule(said)["decision"] == "ask"
    plan, changed = pl.check_llm_plan(_execute(*llm_steps), said, WORLDS["blocks2"], SKILLS, SLOTS)
    assert changed and plan["decision"] == "ask"


@pytest.mark.parametrize(
    ("said", "steps"),
    [
        ("빨강이랑 노랑은 언제든지 줘", BOTH),  # "언제든지"는 고르는 말이 아님
        ("빨강 말고 노랑은 언제든지 줘", [("hand_over", "block_yellow_0", None)]),
        (
            "빨강 또는 노랑 중 노랑만 줘. 빨강도 줘",  # 이미 고른 구간 안의 "또는"
            [("hand_over", "block_yellow_0", None), ("hand_over", "block_red_0", None)],
        ),
    ],
)
def test_resolved_or_time_words_still_run(said, steps):
    plan = rule(said)
    assert plan["decision"] == "execute" and steps_of(plan) == steps
    checked, changed = pl.check_llm_plan(_execute(*steps), said, WORLDS["blocks2"], SKILLS, SLOTS)
    assert not changed and checked["decision"] == "execute"


# ---------------- Codex 12차 검증 지적 (12/03) ----------------
@pytest.mark.parametrize(
    ("said", "llm_steps"),
    [
        ("빨강을 주거나 초록을 줘", [("hand_over", "block_red_0", None)]),  # 초록은 목록에 없음
        ("빨강을 주거나 노랑을 줘", BOTH),
    ],
)
def test_geona_alternative_asks(said, llm_steps):
    assert rule(said)["decision"] == "ask"
    plan, changed = pl.check_llm_plan(_execute(*llm_steps), said, WORLDS["blocks2"], SKILLS, SLOTS)
    assert changed and plan["decision"] == "ask"


@pytest.mark.parametrize("said", ["빨강은 아무 때든지 줘", "빨강은 어느 때든지 줘"])
def test_any_time_is_not_a_choice(said):
    plan = rule(said)
    assert plan["decision"] == "execute"
    assert steps_of(plan) == [("hand_over", "block_red_0", None)]
