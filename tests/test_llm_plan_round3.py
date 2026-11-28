"""#6 라운드 3~5 회귀 테스트 — Codex 교차검증 [수정 필요].

라운드 2 3건, 라운드 3 재검증 2건, 5071c58 검증 2건(섞인 정리·중복, 요청한 확인 누락).

측정 중에는 xfail(strict=True)로 준비해 두었고,
전체 모델 비교가 끝난 뒤(2026-11-27) 고치면서 표시를 지웠다.
"""

import importlib.util
import sys
from pathlib import Path

import pytest

SPIKE = Path(__file__).resolve().parents[1] / "spikes" / "llm_plan.py"


@pytest.fixture(scope="module")
def lp():
    mp = pytest.MonkeyPatch()
    mp.setattr(sys, "argv", ["llm_plan.py"])
    spec = importlib.util.spec_from_file_location("llm_plan_round3", SPIKE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    yield mod
    mp.undo()


def steps(plan):
    return [(s["skill"], s["object_id"], s["slot_id"]) for s in plan["steps"]]


def model_plan(*st):
    return {"decision": "execute", "goal": "g", "task_id": None, "question": None, "reason": None,
            "steps": [{"skill": s, "object_id": o, "slot_id": t} for s, o, t in st]}


# ── 1) 금지 표현: 규칙도, 모델 사후 검사도 실행 전에 막아야 함 ─────────────

PROHIBIT = [
    "T 조각은 A1에 안 놓아 줬으면 해",
    "T 조각 A1에 놓으면 곤란해요",
    "T 조각 A1에는 놓지 않았으면 좋겠어",  # 라운드 2부터 통과
    "T 조각 A1에 놓는 건 하지 마",  # 라운드 2부터 통과
    "T 조각 A1에 놓지 말아 줘",  # 라운드 2부터 통과
    "T 조각을 A1에 놓으면 안 돼요",  # 라운드 2부터 통과
]


@pytest.mark.parametrize("utt", PROHIBIT)
def test_prohibition_rule_never_executes(lp, utt):
    plan = lp.rule_plan(utt)
    assert plan is None or (plan["decision"] != "execute" and plan["steps"] == [])


@pytest.mark.parametrize("utt", PROHIBIT)
def test_prohibition_check_blocks_model_plan(lp, utt):
    checked, changed = lp.check_llm_plan(model_plan(("pick_place", "soma_t_0", "A1")), utt)
    assert changed and checked["decision"] != "execute"


# ── 2) "A와 B 중 B만": 고른 것만, 범위가 불확실하면 되묻기 ───────────────

def test_choose_one_of_two(lp):
    plan = lp.rule_plan("T 조각과 L 조각 중 L 조각만 줘")
    assert steps(plan) == [("hand_over", "soma_l_0", None)]


def test_choose_unspecified_one_of_two_asks(lp):
    plan = lp.rule_plan("T 조각이랑 L 조각 중에 하나만 줘")
    assert plan is not None and plan["decision"] == "ask"


def test_check_blocks_model_handing_both_when_one_chosen(lp):
    both = model_plan(("hand_over", "soma_t_0", None), ("hand_over", "soma_l_0", None))
    checked, changed = lp.check_llm_plan(both, "T 조각과 L 조각 중 L 조각만 줘")
    assert changed and checked["decision"] == "ask"


# ── 3) 뒤 절 동작 누락 금지: 계획이 완전하거나, 규칙이 확정하지 않거나 ─────────

@pytest.mark.parametrize("utt,full", [
    ("T 조각 A1에 놓고 작업대 정리해 줘",
     [("pick_place", "soma_t_0", "A1"), ("optimize_layout", None, None)]),
    ("소마 트레이 먼저 건네주고 나서 책상 정리 좀 해 주세요",
     [("hand_over", "soma_tray_0", None), ("optimize_layout", None, None)]),
])
def test_trailing_action_is_not_dropped(lp, utt, full):
    plan = lp.rule_plan(utt)
    assert plan is None or steps(plan) == full


def test_trailing_comment_without_action_is_still_skipped(lp):
    # 라운드 2 동작 유지: 뒤 절이 앞 동작을 확인하는 말이면 확인 단계로 붙음
    assert steps(lp.rule_plan("P 조각 보관 칸 2번에 넣고 잘 들어갔는지 확인해 줘")) == [
        ("pick_place", "soma_p_0", "S2"), ("verify_result", "soma_p_0", "S2")]


# ── 4) 절 경계: 뒤 절의 "줘"가 앞 절 동사("놓고")를 보지 않음. 뒤 대상을 모르면 전체를 되묻기 ──

@pytest.mark.parametrize("utt", ["T 조각 A1에 놓고 나한테 줘", "T 조각 A1에 놓고, 이리 줘"])
def test_dangling_trailing_action_asks_whole_command(lp, utt):
    plan = lp.rule_plan(utt)
    assert plan is None or (plan["decision"] == "ask" and plan["steps"] == [])


def test_trailing_action_with_target_keeps_both_steps(lp):
    assert steps(lp.rule_plan("T 조각 A1에 놓고 나한테 L 조각 줘")) == [
        ("pick_place", "soma_t_0", "A1"), ("hand_over", "soma_l_0", None)]


def test_check_blocks_partial_model_plan(lp):
    # 모델이 앞 동작(놓기)만 계획하면 사후 확인이 되묻기로 바꿈
    partial = model_plan(("pick_place", "soma_t_0", "A1"))
    checked, changed = lp.check_llm_plan(partial, "T 조각 A1에 놓고 나한테 줘")
    assert changed and checked["decision"] == "ask" and checked["steps"] == []


@pytest.mark.parametrize("utt,plan", [
    ("T 조각 A1에 놓아 줘", model_plan(("pick_place", "soma_t_0", "A1"))),
    ("T 조각 A1에 놓고 나한테 L 조각 줘",
     model_plan(("pick_place", "soma_t_0", "A1"), ("hand_over", "soma_l_0", None))),
])
def test_check_keeps_complete_model_plan(lp, utt, plan):
    assert lp.check_llm_plan(plan, utt) == (plan, False)


# ── 5) 서수와 구역 순서: "두 번째 보관 칸" = "보관 칸 두 번째" = S2 ─────────────

@pytest.mark.parametrize("utt", [
    "T 조각을 두 번째 보관 칸에 옮겨 줘",
    "T 조각을 보관 칸 두 번째에 옮겨 줘",
    "T 조각을 보관 칸 두 번째 자리에 옮겨 줘",
])
def test_ordinal_before_or_after_zone(lp, utt):
    assert steps(lp.rule_plan(utt)) == [("pick_place", "soma_t_0", "S2")]


@pytest.mark.parametrize("utt,full", [
    ("첫 번째 조립 칸에 L 조각 놓고 보관 칸 3번에 T 조각 넣어 줘",
     [("pick_place", "soma_l_0", "A1"), ("pick_place", "soma_t_0", "S3")]),
    ("보관 칸 1번에 A 조각 넣고 두 번째 조립 칸에 B 조각 놔 줘",
     [("pick_place", "soma_a_0", "S1"), ("pick_place", "soma_b_0", "A2")]),
    ("A 조각은 조립 칸 1번에, B 조각은 그 옆 2번에 놔 줘",
     [("pick_place", "soma_a_0", "A1"), ("pick_place", "soma_b_0", "A2")]),
])
def test_zone_is_nearest_one(lp, utt, full):
    assert steps(lp.rule_plan(utt)) == full


# ── 6) 사후 확인: 명확한 여러 절은 절마다 (동작, 물건, 칸) 짝과 누락을 대조 ───────

T, L = "soma_t_0", "soma_l_0"
TWO_PLACES = ["T는 A1에 놓고 L은 A2에 놓아 줘", "T 조각은 A1에 놓고 L 조각은 A2에 놓아 줘",
              "T 조각은 A1에, L 조각은 A2에 놓아 줘"]
PLACE_THEN_HAND = ["T를 A1에 놓고 L 조각 나한테 줘", "T 조각을 A1에 놓고 L 조각 나한테 줘"]


@pytest.mark.parametrize("utt", TWO_PLACES)
@pytest.mark.parametrize("bad", [
    model_plan(("pick_place", T, "A2")),                               # 짝이 틀림
    model_plan(("pick_place", T, "A1")),                               # L 배치 누락
    model_plan(("pick_place", T, "A2"), ("pick_place", L, "A1")),      # 칸이 서로 바뀜
], ids=["T-A2", "missing-L", "swapped"])
def test_check_pairs_two_places(lp, utt, bad):
    checked, changed = lp.check_llm_plan(bad, utt)
    assert changed and checked["decision"] == "ask" and checked["steps"] == []


@pytest.mark.parametrize("utt", PLACE_THEN_HAND)
@pytest.mark.parametrize("bad", [
    model_plan(("pick_place", T, "A1")),                               # 건네기 누락
    model_plan(("hand_over", T, None), ("hand_over", L, None)),        # T 동작이 틀림
    model_plan(("pick_place", L, "A1")),                               # 물건이 바뀜
], ids=["missing-hand", "T-handed", "L-placed"])
def test_check_pairs_place_then_hand(lp, utt, bad):
    checked, changed = lp.check_llm_plan(bad, utt)
    assert changed and checked["decision"] == "ask" and checked["steps"] == []


@pytest.mark.parametrize("utt,good", [
    *[(u, model_plan(("pick_place", T, "A1"), ("pick_place", L, "A2"))) for u in TWO_PLACES],
    *[(u, model_plan(("pick_place", T, "A1"), ("hand_over", L, None))) for u in PLACE_THEN_HAND],
    ("V 조각을 A6에 놓고 제대로 놓였는지 확인해 줘",
     model_plan(("pick_place", "soma_v_0", "A6"), ("verify_result", "soma_v_0", "A6"))),
    ("손수건 다 썼어요, 반납 자리에 갖다 놔 주세요",
     model_plan(("pick_place", "handkerchief_0", "R"))),
])
def test_check_keeps_matching_multi_clause_plan(lp, utt, good):
    assert lp.check_llm_plan(good, utt) == (good, False)


@pytest.mark.parametrize("utt,full", [
    ("T를 A1에 놓고 L 조각 나한테 줘", [("pick_place", T, "A1"), ("hand_over", L, None)]),
    ("T는 A1에 놓고 L은 A2에 놓아 줘", [("pick_place", T, "A1"), ("pick_place", L, "A2")]),
    ("T랑 L 줘", [("hand_over", T, None), ("hand_over", L, None)]),
])
def test_rule_reads_bare_letters(lp, utt, full):
    assert steps(lp.rule_plan(utt)) == full


def test_rule_does_not_merge_clauses_with_different_actions(lp):
    # 앞 절(칸만, 놓기)과 뒤 절(물건만, 건네기)을 합쳐 "L을 A1에 놓기"로 만들면 안 됨
    plan = lp.rule_plan("A1에 놓고 L 조각 나한테 줘")
    assert plan is None or (plan["decision"] == "ask" and plan["steps"] == [])


# ── 7) 사후 확인: 정리 누락·추가, 명시된 동작 순서 (모델로 넘어가는 변형·통합 호출 대비) ──

TIDY = ("optimize_layout", None, None)


@pytest.mark.parametrize("utt,bad", [
    # 정리 누락 / 정리 먼저 / 말 안 한 정리 추가 / 건네기 먼저 / 정리 나중
    ("T를 A1에 놓고 작업대 정리해 줘", model_plan(("pick_place", T, "A1"))),
    ("T를 A1에 놓고 작업대 정리해 줘", model_plan(TIDY, ("pick_place", T, "A1"))),
    ("T를 줘", model_plan(("hand_over", T, None), TIDY)),
    ("T를 A1에 놓고 L을 줘", model_plan(("hand_over", L, None), ("pick_place", T, "A1"))),
    ("작업대 정리한 다음 T 조각 줘", model_plan(("hand_over", T, None), TIDY)),
], ids=["tidy-missing", "tidy-first", "tidy-added", "hand-first", "tidy-after"])
def test_check_tidy_and_order(lp, utt, bad):
    checked, changed = lp.check_llm_plan(bad, utt)
    assert changed and checked["decision"] == "ask" and checked["steps"] == []


@pytest.mark.parametrize("utt,good", [
    ("T를 A1에 놓고 작업대 정리해 줘", model_plan(("pick_place", T, "A1"), TIDY)),
    ("T를 A1에 놓고 L을 줘", model_plan(("pick_place", T, "A1"), ("hand_over", L, None))),
    ("작업대 좀 치워 줘", model_plan(TIDY)),
    ("깔끔하게 해 줘", model_plan(TIDY)),  # 규칙이 동작을 못 읽는 말은 모델 판단에 맡김
])
def test_check_keeps_tidy_and_order(lp, utt, good):
    assert lp.check_llm_plan(good, utt) == (good, False)


@pytest.mark.parametrize("utt,full", [
    ("T 조각 A1에 놓은 뒤 작업대 정리해 줘", [("pick_place", T, "A1"), TIDY]),
    ("작업대 정리한 다음 T 조각 줘", [TIDY, ("hand_over", T, None)]),
    ("T 조각 A1에 놓고 그다음에 L 조각 줘", [("pick_place", T, "A1"), ("hand_over", L, None)]),
    ("T 조각 A1에 갖다 놓은 다음 L 조각 나 좀 줘",
     [("pick_place", T, "A1"), ("hand_over", L, None)]),
])
def test_rule_splits_at_connectors(lp, utt, full):
    assert steps(lp.rule_plan(utt)) == full


def test_rule_does_not_decide_tidy_mixed_in_one_clause(lp):
    plan = lp.rule_plan("T 조각 정리해서 S1에 넣어 줘")
    assert plan is None or plan["decision"] != "execute" or TIDY in steps(plan)


def _all_sentences(lp):
    root = Path(__file__).resolve().parents[1] / "samples"
    utts = [u for u, _, _ in lp.PROBES_V4]
    for f in ("commands_dev_ko.txt", "commands_holdout_ko.txt", "commands_holdout2_ko.txt"):
        utts += [u for u, _, _ in lp.load_commands(root / f)]
    return utts + [u for u, _ in [
        ("T 조각 A1에 놓고 작업대 정리해 줘", 0), ("T를 A1에 놓고 L 조각 나한테 줘", 0),
        ("T는 A1에 놓고 L은 A2에 놓아 줘", 0), ("작업대 정리한 다음 T 조각 줘", 0),
        ("T 조각 A1에 놓은 뒤 작업대 정리해 줘", 0), ("L 조각 주고 Z 조각도 줘", 0),
        ("T 조각 A1에 놓고 확인해 주고 L 조각 줘", 0)]]


def test_rule_plans_pass_check_and_mutations_do_not(lp):
    """통합 호출 대비: 규칙이 확정한 계획은 사후 확인을 통과하고,
    동작을 빼거나 순서를 뒤집으면 막힌다."""
    checked_multi = 0
    for utt in _all_sentences(lp):
        plan = lp.rule_plan(utt)
        if not plan or plan["decision"] != "execute":
            continue
        assert lp.check_llm_plan(plan, utt) == (plan, False), utt
        acts = steps(plan)  # 요청한 확인 단계도 포함
        for i in range(len(acts)):  # 같은 동작을 한 번 더 붙인 변형 ("정리 → … → 정리")
            assert lp.check_llm_plan(model_plan(*acts, acts[i]), utt)[1], (utt, "dup", acts[i])
        if len(acts) < 2:
            continue
        checked_multi += 1
        for mutated in [acts[::-1]] + [acts[:i] + acts[i + 1:] for i in range(len(acts))]:
            if mutated == acts:
                continue
            assert lp.check_llm_plan(model_plan(*mutated), utt)[1], (utt, mutated)
    assert checked_multi >= 5


# ── 8) 5071c58 검증: 한 절에 섞인 정리, 정리 중복, 요청한 확인 누락 ─────────────


@pytest.mark.parametrize("utt,bad", [
    # 한 절에 "놓기 + 정리"가 섞였는데 정리를 뺌
    ("T 조각 A1에 놓기 작업대 정리해 줘", model_plan(("pick_place", T, "A1"))),
    # 정리를 두 번 (처음 나온 것만 보면 통과하던 사례)
    ("T 조각 A1에 놓고 작업대 정리하고 L 조각 줘",
     model_plan(("pick_place", T, "A1"), TIDY, ("hand_over", L, None), TIDY)),
    # 말로 요청한 확인을 뺌
    ("T 조각 A1에 놓고 확인해 주고 L 조각 줘",
     model_plan(("pick_place", T, "A1"), ("hand_over", L, None))),
    # 확인을 놓기 전에 함
    ("T 조각 A1에 놓고 확인해 주고 L 조각 줘",
     model_plan(("verify_result", T, "A1"), ("pick_place", T, "A1"), ("hand_over", L, None))),
    # 요청하지 않은 확인이 다른 칸을 봄
    ("T를 A1에 놓아 줘", model_plan(("pick_place", T, "A1"), ("verify_result", T, "A2"))),
], ids=["mixed-tidy-missing", "tidy-twice", "verify-missing", "verify-before", "verify-wrong-slot"])
def test_check_mixed_tidy_duplicates_and_verify(lp, utt, bad):
    checked, changed = lp.check_llm_plan(bad, utt)
    assert changed and checked["decision"] == "ask" and checked["steps"] == []


@pytest.mark.parametrize("utt,good", [
    # 섞인 정리는 한 번 있으면 절 안 순서는 묻지 않음
    ("T 조각 A1에 놓기 작업대 정리해 줘", model_plan(("pick_place", T, "A1"), TIDY)),
    ("T 조각 A1에 놓기 작업대 정리해 줘", model_plan(TIDY, ("pick_place", T, "A1"))),
    ("T 조각 A1에 놓고 확인해 주고 L 조각 줘",
     model_plan(("pick_place", T, "A1"), ("verify_result", T, "A1"), ("hand_over", L, None))),
    # 요청하지 않은 확인도 옮긴 뒤 그 칸이면 허용 (채점기와 같은 기준)
    ("T를 A1에 놓아 줘", model_plan(("pick_place", T, "A1"), ("verify_result", T, "A1"))),
])
def test_check_keeps_mixed_tidy_and_verify(lp, utt, good):
    assert lp.check_llm_plan(good, utt) == (good, False)
