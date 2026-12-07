"""소마 작업대 칸 ID (S1~S7 수납 · H1/H2 전달) 를 플래너가 읽는다 (#16)."""

from __future__ import annotations

import pytest

from app.core import planner
from app.ui import slots as sl

SOMA = [s.id for s in sl.soma_slots()]


def test_soma_slots_from_config():
    assert SOMA == ["S1", "S2", "S3", "S4", "S5", "S6", "S7", "H1", "H2"]
    zones = {s.id: s.zone for s in sl.soma_slots()}
    assert zones["H1"] == zones["H2"] == "handover" and zones["S5"] == "storage"
    assert set(sl.soma_arm_of()) == set(SOMA)


@pytest.mark.parametrize(
    "utt, slot",
    [
        ("3번 칸", "S3"),
        ("수납 5번 칸", "S5"),
        ("보관 칸 두 번째", "S2"),
        ("S7에", "S7"),
        ("h2에", "H2"),
        ("왼쪽 전달 칸", "H1"),
        ("오른쪽 전달칸", "H2"),
    ],
)
def test_soma_slot_words(utt, slot):
    p = planner.parse_utterance(utt, {}, SOMA)
    assert p["slots"] == [slot] and not p["slot_unclear"]


def test_bare_number_still_unclear_on_old_layout():
    """예전 배치(S · A 구역 둘)에서는 "3번 칸"이 어느 구역인지 모른다 → 되묻기 그대로."""
    old = [s.id for s in sl.default_slots()]
    assert planner.parse_utterance("3번 칸", {}, old)["slot_unclear"]
    assert planner.parse_utterance("3번 칸", {})["slot_unclear"]


@pytest.mark.parametrize(
    "sid, ok",
    [("H", True), ("H1", True), ("H2", True), ("S1", False), ("Hx", False), (None, False)],
)
def test_is_handover_id(sid, ok):
    assert planner.is_handover_id(sid) is ok


SKILLS = ["hand_over", "pick_place", "verify_result", "optimize_layout"]


def _steps(plan):
    return [(s["skill"], s["object_id"], s["slot_id"]) for s in plan["steps"]]


def test_rule_plan_places_piece_in_numbered_soma_slot():
    world = planner.load_world("soma")
    plan = planner.rule_plan("L 조각 3번 칸에 놓아 줘", world, SKILLS, set(SOMA))
    assert plan["decision"] == "execute"
    assert _steps(plan) == [("pick_place", "soma_l", "S3")]


def _hand_plan(obj="soma_l"):
    return {
        "decision": "execute",
        "goal": "물건 전달",
        "task_id": None,
        "steps": [{"skill": "hand_over", "object_id": obj, "slot_id": None}],
        "question": None,
        "reason": None,
    }


@pytest.mark.parametrize(
    "utt", ["L 조각 오른쪽 전달 칸으로 줘", "L 조각 H2로 줘", "L 조각 H9로 줘"]
)
def test_hand_over_to_named_handover_slot_asks(utt):
    """건네기는 전달 칸 방향을 지킬 수 없다 (Gate 가 빈 전달 칸을 고름) → 되묻기. 없는 칸 H9 도."""
    world = planner.load_world("soma")
    assert planner.rule_plan(utt, world, SKILLS, set(SOMA)) is None  # 규칙으로 실행하지 않음
    out, changed = planner.check_llm_plan(_hand_plan(), utt, world, SKILLS, set(SOMA))
    assert changed and out["decision"] == "ask"


def test_hand_over_generic_handover_word_still_runs():
    world = planner.load_world("soma")
    out, changed = planner.check_llm_plan(
        _hand_plan(), "L 조각 전달 칸으로 줘", world, SKILLS, set(SOMA)
    )
    assert not changed and out["decision"] == "execute"


def test_place_on_named_handover_slot_keeps_direction():
    """방향을 지키려면 '놓기': 오른쪽 전달 칸에 놓아 줘 → pick_place H2."""
    world = planner.load_world("soma")
    plan = planner.rule_plan("L 조각 오른쪽 전달 칸에 놓아 줘", world, SKILLS, set(SOMA))
    assert _steps(plan) == [("pick_place", "soma_l", "H2")]


@pytest.mark.parametrize("slots", [SOMA, None])
def test_unknown_slot_is_not_executed(slots):
    """없는 칸(S12 · H9)에 놓으라면 실행 계획을 만들지 않는다 (소마 · 블록 모두)."""
    world = planner.load_world("soma")
    old = [s.id for s in sl.default_slots()]
    avail = set(slots or old)
    for utt in ["L 조각 S12에 놓아 줘", "L 조각 H9에 놓아 줘"]:
        plan = planner.rule_plan(utt, world, SKILLS, avail)
        assert plan is None or plan["decision"] != "execute"


def test_plan_context_uses_soma_slots_when_world_is_soma(monkeypatch):
    """한방 화면이 소마 작업대면 설정 파일 칸(S1~S7 · H1 · H2)을 계획 · 검사에 넘긴다."""
    import types

    from app.ui import pages_common as pc
    from app.ui import pages_think as pt
    from app.ui import settings

    monkeypatch.setattr(settings, "devices_config", lambda: {"planner_world": "soma"})
    monkeypatch.setattr(pc, "objects_list", lambda name: [{"id": "soma_l"}])
    monkeypatch.setattr(pt, "st", types.SimpleNamespace(session_state={}))
    ctx = pt.plan_context()
    assert ctx["slots"] == SOMA
    assert ctx["reachable"]["S1"] == ["follower_1"] and ctx["reachable"]["S7"] == ["follower_2"]
    # 전달 칸도 12/04 실물 확인 뒤 Gate 에 넘김 (확인 전 칸을 빼는 것은 test_optimize_layout_skill)
    assert set(ctx["reachable"]) == set(SOMA)


def test_plan_context_keeps_old_layout_for_blocks(monkeypatch):
    import types

    from app.ui import pages_common as pc
    from app.ui import pages_think as pt
    from app.ui import settings

    monkeypatch.setattr(settings, "devices_config", lambda: {"planner_world": "color_blocks"})
    monkeypatch.setattr(pc, "objects_list", lambda name: [])
    monkeypatch.setattr(pt, "st", types.SimpleNamespace(session_state={}))
    ctx = pt.plan_context()
    assert "H" in ctx["slots"] and "H1" not in ctx["slots"]


@pytest.mark.parametrize(
    ("utt", "decision"),
    [
        ("파랑 블록 전달 칸으로 줘", "execute"),  # 그냥 전달 칸 → 건네기 그대로
        ("파랑 블록 H9로 줘", "ask"),  # 없는 칸
        ("파랑 블록 왼쪽 전달 칸으로 줘", "ask"),  # 블록 작업대엔 H1 이 없음
        ("파랑 블록 H1로 줘", "ask"),
    ],
)
def test_block_world_hand_over_words(utt, decision):
    """블록 작업대(색 블록 · 옛 칸)에서도 전달 칸 말 판정 (Codex 재검증 확인 필요)."""
    world = planner.load_world("color_blocks")
    old = {s.id for s in sl.default_slots()}
    plan = _hand_plan("block_blue")
    assert planner.rule_plan(utt, world, SKILLS, old) is None
    out, _changed = planner.check_llm_plan(plan, utt, world, SKILLS, old)
    assert out["decision"] == decision
