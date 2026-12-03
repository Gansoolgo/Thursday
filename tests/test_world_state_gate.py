"""#87 World State 요약 → 프롬프트 · Gate 4(지금 보이나) · 6(칸이 비었나) · 1(valid · estop)."""

import json
from pathlib import Path

from app.ui import ai
from app.ui import logic as lg

ROOT = Path(__file__).resolve().parents[1]
BASIC = json.loads((ROOT / "samples" / "world_state_basic.json").read_text(encoding="utf-8"))
HAND = json.loads((ROOT / "samples" / "world_state_hand.json").read_text(encoding="utf-8"))
SKILLS = ["pick_place", "hand_over", "verify_result"]
OBJECTS = ["block_blue", "block_yellow", "block_red"]
SLOTS = ["S1", "S2", "H"]


def _act(skill, obj, slot=None):
    args = {"object_id": obj}
    if slot:
        args["slot_id"] = slot
    return {"decision": "act", "steps": [{"skill": skill, "args": args}], "reply": ""}


def _gate(text, plan, ws):
    return lg.gate_plan(text, plan, skills=SKILLS, objects=OBJECTS, slots=SLOTS, world_state=ws)


# ---------- 요약 ----------
def test_summary_none_without_world_state():
    assert lg.world_state_summary(None) is None


def test_summary_lists_ids_and_slots_without_coordinates():
    s = lg.world_state_summary(BASIC)
    assert "block_blue_0@S1" in s and "block_yellow_0@S2" in s
    assert "[빈 칸] H" in s
    assert "150" not in s and "mm" not in s  # 좌표는 넣지 않는다 (D-16)


def test_summary_drops_low_confidence_and_shows_holding():
    ws = json.loads(json.dumps(BASIC))
    ws["objects"][1]["confidence"] = 0.3
    s = lg.world_state_summary(ws)
    assert "block_yellow_0" not in s.split("\n")[0].split("(")[0]
    assert "흐려서 뺀 것 1개" in s
    assert "follower_2 쥐고 있음: block_yellow_0" in lg.world_state_summary(HAND)


def test_prompt_gets_summary_only_when_world_state_given():
    msgs = [{"role": "system", "content": "SYS"}, {"role": "user", "content": "말"}]
    assert ai.with_world_state(msgs, None) is msgs
    out = ai.with_world_state(msgs, BASIC)
    assert out[0]["content"].startswith("SYS\n[지금 보이는 물건]")
    assert msgs[0]["content"] == "SYS"  # 원본은 그대로
    assert out[1] == msgs[1]


# ---------- Gate ----------
def test_registered_but_not_visible_is_rejected_at_4():
    g = _gate("빨강 블록 줘", _act("hand_over", "block_red"), BASIC)
    assert (g["v"], g["at"], g["code"]) == ("REJECT", 4, "OBJECT_NOT_FOUND")


def test_without_world_state_behaviour_is_unchanged():
    g = _gate("빨강 블록 줘", _act("hand_over", "block_red"), None)
    assert g["v"] == "OK"


def test_visible_object_passes():
    g = _gate("파랑 블록 줘", _act("hand_over", "block_blue"), BASIC)
    assert g["v"] == "OK", g


def test_target_slot_occupied_is_rejected_at_6():
    g = _gate("파랑 블록 S2에 놔", _act("pick_place", "block_blue", "S2"), BASIC)
    assert (g["v"], g["at"], g["code"]) == ("REJECT", 6, "SLOT_OCCUPIED")


def test_empty_target_slot_passes():
    g = _gate("파랑 블록 H에 놔", _act("pick_place", "block_blue", "H"), BASIC)
    assert g["v"] == "OK", g


def test_invalid_world_state_rejected_at_1():
    g = _gate("파랑 블록 줘", _act("hand_over", "block_blue"), HAND)  # valid: false
    assert (g["v"], g["at"], g["code"]) == ("REJECT", 1, "STATE_INVALID")


def test_world_state_estop_rejected_at_1():
    ws = json.loads(json.dumps(BASIC))
    ws["safety"]["estop"] = True
    g = _gate("파랑 블록 줘", _act("hand_over", "block_blue"), ws)
    assert (g["v"], g["at"], g["code"]) == ("REJECT", 1, "ESTOP")
