"""#87 World State 요약 → 프롬프트, World State 판정은 공통 Safety Gate(#157)로 (#163 리뷰 반영)."""

import copy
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
    # 매번 바뀌는 요약은 사용자 말 바로 앞 — 고정된 시스템 문장은 그대로 (접두 캐시, #163 리뷰)
    assert out[0] == msgs[0]
    assert out[1]["content"].startswith("[지금 보이는 물건]")
    assert out[1]["content"].endswith("\n\n말")
    assert msgs[1]["content"] == "말"  # 원본은 그대로


# ---------- Gate ----------
def test_registered_but_not_visible_asks_at_4():
    # #89 12/03 결정: 등록됐지만 안 보이면 거절 대신 어디 있는지 되묻기 (공통 Gate)
    g = _gate("빨강 블록 줘", _act("hand_over", "block_red"), BASIC)
    assert (g["v"], g["at"], g["code"]) == ("ASK", 4, "OBJECT_NOT_FOUND")
    assert g["msg"] == "빨강 블록이 지금 안 보여요. 어디 있는지 보여 주실래요?"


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


def _plan(*steps):
    return {
        "decision": "act",
        "steps": [
            {"skill": k, "args": {"object_id": o, **({"slot_id": s} if s else {})}}
            for k, o, s in steps
        ],
        "reply": "",
    }


# ---------- #163 리뷰: World State 판정은 공통 Gate(#157) ----------
def test_hand_over_rejected_when_handover_slot_is_full():
    ws = copy.deepcopy(BASIC)
    ws["objects"].append(
        {
            "id": "block_red_0",
            "cls": "block_red",
            "confidence": 0.9,
            "pose_mm": [220.0, -120.0, 20.0],
            "yaw_deg": None,
            "slot_id": "H",
        }
    )
    ws["slots"]["H"]["occupied_by"] = "block_red_0"
    g = _gate("파랑 블록 줘", _act("hand_over", "block_blue"), ws)
    assert (g["v"], g["at"], g["code"]) == ("REJECT", 6, "SLOT_OCCUPIED")


def test_slots_follow_step_order():
    # 파랑을 H 로 옮겨 S1 이 비면, 노랑을 S1 에 놓을 수 있다
    ok = _gate(
        "파랑 블록 H에, 노랑 블록 S1에",
        _plan(("pick_place", "block_blue", "H"), ("pick_place", "block_yellow", "S1")),
        BASIC,
    )
    assert ok["v"] == "OK", ok
    # 같은 빈 칸에 두 개를 놓는 계획은 막는다
    bad = _gate(
        "파랑 블록 H에, 노랑 블록 H에",
        _plan(("pick_place", "block_blue", "H"), ("pick_place", "block_yellow", "H")),
        BASIC,
    )
    assert (bad["v"], bad["at"], bad["code"]) == ("REJECT", 6, "SLOT_OCCUPIED")


def test_one_uncalibrated_arm_is_warned_but_not_blocking():
    ws = copy.deepcopy(BASIC)
    ws["robots"]["follower_2"]["calibrated"] = False
    assert lg.uncalibrated_arms(ws) == ["follower_2"]
    assert lg.core_rules(SKILLS, {"S1", "H"}, ws)["reach"]["H"] == ["follower_1"]
    assert _gate("파랑 블록 줘", _act("hand_over", "block_blue"), ws)["v"] == "OK"


def test_all_arms_uncalibrated_is_rejected_at_1():
    ws = copy.deepcopy(BASIC)
    for r in ws["robots"].values():
        r["calibrated"] = False
    g = _gate("파랑 블록 줘", _act("hand_over", "block_blue"), ws)
    assert (g["v"], g["at"], g["code"]) == ("REJECT", 1, "STATE_INVALID")


def test_confidence_threshold_comes_from_safety_yaml():
    from app.core import safety_gate

    assert lg.ws_min_confidence() == safety_gate.load_rules()["confidence_min"]


def test_hanbang_reach_limits_core_gate():
    g = lg.gate_plan(
        "파랑 블록 줘",
        _act("hand_over", "block_blue"),
        skills=SKILLS,
        objects=OBJECTS,
        slots=SLOTS,
        reachable={"S1", "S2"},  # 전달 칸 H 에 닿는 팔이 없음
        world_state=BASIC,
    )
    assert (g["v"], g["at"], g["code"]) == ("REJECT", 7, "OUT_OF_REACH")
