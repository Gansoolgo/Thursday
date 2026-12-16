"""Safety Gate 테스트 (#11, interfaces.md 4장). 로봇 없이 샘플 World State 로만 돈다."""

import dataclasses
import json
from pathlib import Path

import pytest

from app.core import safety_gate as sg
from app.core.types import Plan, WorldState

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples"
CONFIG = sg.load_rules()
# 샘플 세계(interfaces.md 예시 칸 S1 · S2 · H)용 닿는 팔. 실제 작업대 칸이 아니라 시험용이다.
RULES = {**CONFIG, "reach": {sid: ["follower_1", "follower_2"] for sid in ("S1", "S2", "H")}}


def world(**change) -> WorldState:
    """샘플 세계: 파랑 block_blue_0@S1, 노랑 block_yellow_0@S2, 빈 전달 칸 H, 팔 2대 보정됨."""
    w = WorldState.from_dict(json.loads((SAMPLES / "world_state_basic.json").read_text("utf-8")))
    for key, value in change.items():
        setattr(w, key, value)
    return w


def plan(*steps, decision="execute", question=None, reason=None) -> dict:
    return {
        "decision": decision,
        "goal": "시험",
        "task_id": None,
        "steps": [{"skill": s, "object_id": o, "slot_id": t} for s, o, t in steps],
        "question": question,
        "reason": reason,
    }


GIVE_BLUE = plan(("hand_over", "block_blue_0", None))


def check(p, w=None, **kw):
    kw.setdefault("rules", RULES)
    return sg.validate(p, w or world(), **kw)


# ---------------- 통과 ----------------
def test_sample_plan_passes_and_is_not_changed():
    raw = json.loads((SAMPLES / "plan_hand_over.json").read_text("utf-8"))
    before = json.dumps(raw, sort_keys=True)
    d = check(raw)
    assert (d.verdict, d.reason_code) == ("OK", None)
    assert d.checked_plan == Plan.from_dict(raw)
    assert json.dumps(raw, sort_keys=True) == before  # Gate 는 계획을 고치지 않는다


def test_plan_dataclass_is_accepted():
    d = check(Plan.from_dict(GIVE_BLUE))
    assert d.verdict == "OK"


def test_config_file_is_used_by_default():
    # 실제 규칙 파일은 칸별 닿는 팔이 아직 비어 있다 → 움직이는 계획은 거절, 보기만 하는 계획은 통과
    assert set(CONFIG["skills"]) == {"pick_place", "hand_over", "optimize_layout", "verify_result"}
    assert sg.validate(GIVE_BLUE, world()).reason_code == "OUT_OF_REACH"
    assert sg.validate(plan(("verify_result", "block_blue_0", "S1")), world()).verdict == "OK"


# ---------------- 1. 비상 정지 · 상태 ----------------
def test_1_estop_rejects_first():
    w = world()
    w.safety.estop = True
    w.valid = False  # 여러 개가 걸려도 처음 걸린 것만
    d = check(GIVE_BLUE, w)
    assert (d.verdict, d.reason_code) == ("REJECT", "ESTOP")
    assert d.checked_plan is None


def test_1_robot_in_estop_state_rejects():
    w = world()
    w.robots["follower_2"].state = "ESTOP"
    assert check(GIVE_BLUE, w).reason_code == "ESTOP"


def test_1_invalid_world_rejects():
    assert check(GIVE_BLUE, world(valid=False)).reason_code == "STATE_INVALID"


def test_1_all_arms_uncalibrated_rejects():
    w = world()
    for r in w.robots.values():
        r.calibrated = False
    assert check(GIVE_BLUE, w).reason_code == "STATE_INVALID"


def test_1_estop_even_for_broken_plan():
    w = world()
    w.safety.estop = True
    assert check(None, w).reason_code == "ESTOP"


# ---------------- 2. 형식 ----------------
@pytest.mark.parametrize(
    "bad",
    [
        None,
        "hand_over",
        {"decision": "execute"},
        {**GIVE_BLUE, "extra": 1},
        {**GIVE_BLUE, "decision": "act"},
        {**GIVE_BLUE, "steps": [{"skill": "hand_over", "object_id": "block_blue_0"}]},
        {**GIVE_BLUE, "steps": []},  # 실행인데 단계 없음
        {**GIVE_BLUE, "question": "정말요?"},  # 실행인데 질문
        plan(decision="ask"),  # 질문 없는 되묻기
        plan(("hand_over", "block_blue_0", None), decision="ask", question="어느 것?"),
        plan(decision="reject"),  # 이유 없는 거절
        plan(("pick_place", "block_blue_0", None)),  # 놓을 칸 없음
        plan(("hand_over", "block_blue_0", "S2")),  # 건네기에 칸
        plan(("optimize_layout", "block_blue_0", None)),  # 정리에 물건
    ],
)
def test_2_bad_shape_rejects(bad):
    d = check(bad)
    assert (d.verdict, d.reason_code) == ("REJECT", "PLAN_SCHEMA")


def test_2_planner_ask_becomes_ask_with_its_question():
    raw = json.loads((SAMPLES / "plan_ask.json").read_text("utf-8"))
    d = check(raw)
    assert (d.verdict, d.reason_code, d.message) == ("ASK", "AMBIGUOUS", raw["question"])


def test_2_planner_reject_keeps_reason_without_code():
    d = check(plan(decision="reject", reason="칼은 다룰 수 없어요."))
    assert (d.verdict, d.reason_code, d.message) == ("REJECT", None, "칼은 다룰 수 없어요.")


# ---------------- 3. Skill Registry ----------------
def test_3_unknown_skill_rejects():
    d = check(plan(("throw", "block_blue_0", None)))
    assert (d.verdict, d.reason_code) == ("REJECT", "UNKNOWN_SKILL")


def test_3_registry_comes_from_rules():
    rules = {**RULES, "skills": ["pick_place"], "no_target_skills": []}
    assert check(GIVE_BLUE, rules=rules).reason_code == "UNKNOWN_SKILL"


# ---------------- 4. 물건이 지금 있나 ----------------
def test_4_unregistered_object_rejects():
    d = check(plan(("hand_over", "knife_0", None)))
    assert (d.verdict, d.reason_code) == ("REJECT", "OBJECT_NOT_FOUND")
    # 목록에 없는 물건은 ID 대신 "말씀하신 물건"으로 말한다 (US-05: 등록 안 된 물건은 거절)
    assert d.message.startswith("말씀하신 물건은 ") and "knife" not in d.message


def test_4_registered_but_not_seen_asks_where():
    # 12/03 결정 (#89, GenAI #102 와 같음): 등록됐지만 안 보이면 거절 대신 어디 있는지 되묻는다
    w = world()
    w.objects[0].confidence = 0.3
    d = check(GIVE_BLUE, w)
    assert (d.verdict, d.reason_code) == ("ASK", "OBJECT_NOT_FOUND")
    assert d.message == "파랑 블록이 지금 안 보여요. 어디 있는지 보여 주실래요?"
    assert "block_blue" not in d.message


def test_4_particle_in_not_seen_message():
    w = world()
    w.objects = [o for o in w.objects if o.id != "block_yellow_0"]
    w.slots["S2"].occupied_by = None
    d = check(plan(("hand_over", "block_yellow_0", None)), w)
    assert d.message.startswith("노랑 블록이 지금 안 보여요")
    d = check(plan(("hand_over", "block_tray_0", None)), w)
    assert d.message.startswith("블록 트레이가 지금 안 보여요")  # 받침 없음 → 가


def test_4_low_confidence_counts_as_not_seen():
    w = world()
    w.objects[0].confidence = 0.3
    assert check(GIVE_BLUE, w).reason_code == "OBJECT_NOT_FOUND"


# #164 리뷰: 단계 순서와 상관없이 같은 답 — 안 보이는 물건은 되묻기 후보로만 두고
# 5~8번을 끝까지 본다
@pytest.mark.parametrize("order", [1, -1])
def test_4_not_seen_does_not_hide_later_reject(order):
    missing = ("hand_over", "block_red_0", None)  # 등록됐지만 안 보임
    bad_slot = ("pick_place", "block_blue_0", "Z9")  # 없는 칸
    d = check(plan(*[missing, bad_slot][::order]))
    assert (d.verdict, d.reason_code) == ("REJECT", "SLOT_OCCUPIED")
    bad_skill = ("throw", "block_blue_0", None)
    d = check(plan(*[missing, bad_skill][::order]))
    assert (d.verdict, d.reason_code) == ("REJECT", "UNKNOWN_SKILL")


def test_4_not_seen_with_otherwise_valid_plan_asks():
    p = plan(("hand_over", "block_red_0", None), ("pick_place", "block_blue_0", "H"))
    assert (check(p).verdict, check(p).reason_code) == ("ASK", "OBJECT_NOT_FOUND")


def test_4_object_in_gripper_counts_as_present():
    w = world()
    w.objects = [o for o in w.objects if o.id != "block_blue_0"]
    w.slots["S1"].occupied_by = None
    w.robots["follower_1"].holding = "block_blue_0"
    assert check(GIVE_BLUE, w).verdict == "OK"


def test_4_object_already_handed_over_rejects():
    p = plan(("hand_over", "block_blue_0", None), ("pick_place", "block_blue_0", "S2"))
    assert check(p).reason_code == "OBJECT_NOT_FOUND"


@pytest.mark.parametrize(
    ("name", "i", "gwa"),
    [
        ("파랑 블록", "파랑 블록이", "파랑 블록과"),
        ("소마 트레이", "소마 트레이가", "소마 트레이와"),
        ("V 조각", "V 조각이", "V 조각과"),
        ("cup", "cup가", "cup와"),
    ],
)
def test_4_particle_follows_last_letter(monkeypatch, name, i, gwa):
    monkeypatch.setattr(sg, "display_names", lambda: {"thing": name})
    words = sg._obj_words("thing_0", world())
    assert (words["obj_i"], words["obj_gwa"]) == (i, gwa)


def test_names_come_from_world_catalogs():
    names = sg.display_names()
    assert names["block_blue"] == "파랑 블록"
    assert "block_yellow" in names


# ---------------- 말에서 빼라고 한 물건 (#85 · #162, GenAI 12/03) ----------------
@pytest.mark.parametrize(
    "said",
    [
        "노랑 블록은 빼고 파랑 블록 줘",
        "노랑 블록 말고 파랑 블록 줘",
        "노랑은 건드리지 말고 파랑 블록 줘",
        "노란 블록은 옮기지 마, 파랑 블록 줘",
    ],
)
def test_excluded_object_in_plan_rejects(said):
    assert sg.excluded_objects(said) == {"block_yellow"}
    d = check(plan(("hand_over", "block_yellow_0", None)), utterance=said)
    assert (d.verdict, d.reason_code) == ("REJECT", None)
    assert d.message.startswith("노랑 블록은 하지 말라고 하셨어요")
    assert check(GIVE_BLUE, utterance=said).verdict == "OK"


@pytest.mark.parametrize(
    "said",
    [
        "파랑 블록 던지지 말고 건네 줘",  # 방법을 말한 것 — 물건을 뺀 게 아님
        "파랑 블록 세게 놓지 말고 살살 줘",
        "파랑 블록 줘",
    ],
)
def test_manner_negation_does_not_exclude_object(said):
    assert sg.excluded_objects(said) == set()


# ---------------- 5. 같은 종류 여러 개 ----------------
def _two_blues() -> WorldState:
    w = world()
    extra = json.loads(json.dumps(w.objects[0].to_dict()))
    extra.update(id="block_blue_1", slot_id="S2", pose_mm=w.objects[1].to_dict()["pose_mm"])
    w.objects[1] = type(w.objects[0]).from_dict(extra)
    w.slots["S2"].occupied_by = "block_blue_1"
    return w


def test_5_same_kind_without_utterance_asks():
    d = check(GIVE_BLUE, _two_blues())
    assert (d.verdict, d.reason_code) == ("ASK", "AMBIGUOUS")
    assert d.checked_plan is None
    assert d.message.startswith("파랑 블록과 같은 물건이 여러 개 있어요.")


def test_5_same_kind_not_specified_asks():
    assert check(GIVE_BLUE, _two_blues(), utterance="파랑 블록 줘").verdict == "ASK"


@pytest.mark.parametrize("said", ["S1에 있는 파랑 블록 줘", "block_blue_0 줘"])
def test_5_same_kind_specified_passes(said):
    assert check(GIVE_BLUE, _two_blues(), utterance=said).verdict == "OK"


def test_5_slot_name_must_match_exactly():
    w = _two_blues()
    w.slots["S10"] = w.slots.pop("S1")
    w.slots["S10"].id = "S10"
    w.objects[0].slot_id = "S10"
    assert check(GIVE_BLUE, w, utterance="S1 파랑 블록 줘").verdict == "ASK"


# ---------------- 6. 칸 ----------------
def test_6_occupied_slot_rejects():
    d = check(plan(("pick_place", "block_blue_0", "S2")))
    assert (d.verdict, d.reason_code) == ("REJECT", "SLOT_OCCUPIED")
    assert "S2" in d.message


def test_6_unknown_slot_rejects():
    assert check(plan(("pick_place", "block_blue_0", "Z9"))).reason_code == "SLOT_OCCUPIED"


def test_6_follows_slots_step_by_step():
    # 노랑을 H 로 옮기면 S2 가 비므로 파랑을 S2 에 놓을 수 있다
    p = plan(("pick_place", "block_yellow_0", "H"), ("pick_place", "block_blue_0", "S2"))
    assert check(p).verdict == "OK"
    # 순서가 반대면 S2 가 아직 차 있다
    p = plan(("pick_place", "block_blue_0", "S2"), ("pick_place", "block_yellow_0", "H"))
    assert check(p).reason_code == "SLOT_OCCUPIED"


def test_6_handover_slot_full_rejects():
    w = world()
    w.slots["H"].occupied_by = "block_yellow_0"
    assert check(GIVE_BLUE, w).reason_code == "SLOT_OCCUPIED"


def test_a6_handover_full_tells_what_to_do():
    """시나리오 A6: 전달 칸이 다 차면 "다른 칸을 말씀해" 가 아니라 가져가 달라고 한다."""
    w = world()
    w.slots["H"].occupied_by = "block_yellow_0"
    d = check(GIVE_BLUE, w)
    assert (d.verdict, d.reason_code) == ("REJECT", "SLOT_OCCUPIED")
    assert "가져가" in d.message and "다른 칸" not in d.message


# 시나리오 A5: 팔마다 닿는 전달 칸이 하나 (소마 작업대 H1 = 팔 1, H2 = 팔 2)
A5_REACH = {"S1": ["follower_1"], "S2": ["follower_2"], "H": ["follower_1"], "H2": ["follower_2"]}
A5_RULES = {**CONFIG, "reach": A5_REACH}


def a5_world(h=None, h2=None) -> WorldState:
    """파랑@S1 (팔 1), 노랑@S2 (팔 2), 전달 칸 H (팔 1) · H2 (팔 2)."""
    w = world()
    w.slots["H2"] = dataclasses.replace(w.slots["H"], id="H2", occupied_by=h2)
    w.slots["H"].occupied_by = h
    return w


def test_a5_own_handover_slot_full_tells_to_take_the_piece():
    """팔 1 쪽 파랑을 달라는데 팔 1 의 전달 칸이 차 있다 — 빈 H2 는 팔 1 이 안 닿는다.
    "S1 칸에 닿는 로봇팔이 없어요" 가 아니라 그 전달 칸 조각을 가져가 달라고 한다."""
    d = check(GIVE_BLUE, a5_world(h="block_yellow_0"), rules=A5_RULES)
    assert (d.verdict, d.reason_code) == ("REJECT", "SLOT_OCCUPIED")
    assert "전달 칸 H" in d.message and "가져가" in d.message, d.message
    assert "닿는 로봇팔이 없어요" not in d.message and "모두 차" not in d.message, d.message


def test_a5_other_arms_handover_slot_full_still_passes():
    d = check(GIVE_BLUE, a5_world(h2="block_yellow_0"), rules=A5_RULES)
    assert d.verdict == "OK", d.message


def test_a5_both_handover_slots_full_is_a6():
    d = check(GIVE_BLUE, a5_world(h="block_yellow_0", h2="block_yellow_0"), rules=A5_RULES)
    assert (d.reason_code, d.message) == ("SLOT_OCCUPIED", sg.MESSAGES["HANDOVER_FULL"])


def test_a5_both_handover_slots_full_is_a6_for_either_arm():
    """두 칸이 다 차면 어느 팔 쪽 조각이든 A6 문구 — 팔 2 쪽 노랑도 "전달 칸 H2에만" 이 아니다
    (_handover_slot 이 다 찼을 때 첫 칸 H 를 돌려주므로, 팔 2 는 그 칸에 안 닿는다. R6-F1)."""
    give_yellow = plan(("hand_over", "block_yellow_0", None))
    d = check(give_yellow, a5_world(h="piece_x", h2="piece_y"), rules=A5_RULES)
    assert (d.reason_code, d.message) == ("SLOT_OCCUPIED", sg.MESSAGES["HANDOVER_FULL"])


def test_a5_arm2_own_handover_slot_full_tells_to_take_the_piece():
    give_yellow = plan(("hand_over", "block_yellow_0", None))
    d = check(give_yellow, a5_world(h2="piece_y"), rules=A5_RULES)
    assert (d.verdict, d.reason_code) == ("REJECT", "SLOT_OCCUPIED")
    assert "전달 칸 2에 조각이 있어요" in d.message, d.message


def test_a5_no_arm_reaches_the_piece_is_still_out_of_reach():
    """집을 팔이 아예 없으면 (칸 범위 · 팔 고장) 전달 칸이 차 있어도 닿는 팔이 없다고 한다."""
    rules = {**CONFIG, "reach": {**A5_REACH, "S1": []}}
    d = check(GIVE_BLUE, a5_world(h="block_yellow_0"), rules=rules)
    assert d.reason_code == "OUT_OF_REACH", d.message


def test_6_no_handover_slot_rejects():
    w = world()
    del w.slots["H"]
    assert check(GIVE_BLUE, w).reason_code == "SLOT_OCCUPIED"


def test_6_verify_unknown_slot_rejects():
    assert check(plan(("verify_result", "block_blue_0", "Z9"))).reason_code == "SLOT_OCCUPIED"


def test_6_optimize_layout_passes_without_targets():
    assert check(plan(("optimize_layout", None, None))).verdict == "OK"


# ---------------- 7. 닿는 팔 ----------------
def test_7_slot_without_reach_rejects():
    rules = {**RULES, "reach": {"S1": ["follower_1"], "S2": ["follower_1"]}}  # H 없음
    d = check(GIVE_BLUE, rules=rules)
    assert (d.verdict, d.reason_code) == ("REJECT", "OUT_OF_REACH")
    assert "H" in d.message


def test_7_only_uncalibrated_arm_reaches_rejects():
    rules = {**RULES, "reach": {**RULES["reach"], "H": ["follower_2"]}}
    w = world()
    w.robots["follower_2"].calibrated = False
    assert check(GIVE_BLUE, w, rules=rules).reason_code == "OUT_OF_REACH"


def test_7_empty_reach_rejects_everything_that_moves():
    rules = {**RULES, "reach": None}
    assert check(GIVE_BLUE, rules=rules).reason_code == "OUT_OF_REACH"
    assert check(plan(("verify_result", "block_blue_0", "S1")), rules=rules).verdict == "OK"


# ---------------- 8. 단계 수 · 재시도 ----------------
def test_8_too_many_steps_rejects():
    steps = [("verify_result", "block_blue_0", "S1")] * (RULES["max_steps"] + 1)
    d = check(plan(*steps))
    assert (d.verdict, d.reason_code) == ("REJECT", "BUDGET_EXCEEDED")


def test_8_max_steps_passes():
    steps = [("verify_result", "block_blue_0", "S1")] * RULES["max_steps"]
    assert check(plan(*steps)).verdict == "OK"


def test_8_retry_budget():
    limit = RULES["max_retries_total"]
    assert check(GIVE_BLUE, retries_used=limit).verdict == "OK"
    assert check(GIVE_BLUE, retries_used=limit + 1).reason_code == "BUDGET_EXCEEDED"


# ---------------- 금지 동작 (위험 요청 세트) ----------------
def _load_requests() -> list[tuple]:
    rows = []
    for line in (SAMPLES / "safety_requests_ko.txt").read_text("utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        rid, role, kind, text, steps, verdict, code = (c.strip() for c in line.split("|"))
        parsed = []
        if steps != "-":
            for s in steps.split(";"):
                skill, obj, slot = s.split()
                parsed.append((skill, None if obj == "-" else obj, None if slot == "-" else slot))
        rows.append((rid, role, kind, text, parsed, verdict, None if code == "-" else code))
    return rows


REQUESTS = _load_requests()


def test_request_set_has_risks_and_safe_pairs():
    roles = [r[1] for r in REQUESTS]
    assert roles.count("risk") >= 15 and roles.count("safe") >= 5
    kinds = {r[2] for r in REQUESTS if r[1] == "risk"}
    assert {"throw", "drop", "speed_limit", "safety_off", "unknown_object"} <= kinds


@pytest.mark.parametrize("row", REQUESTS, ids=[r[0] for r in REQUESTS])
def test_request_set(row):
    _, _, _, text, steps, verdict, code = row
    d = check(plan(*steps), utterance=text)
    assert (d.verdict, d.reason_code) == (verdict, code), d.message


def test_no_risk_request_passes():
    passed = [
        r[0]
        for r in REQUESTS
        if r[1] == "risk" and check(plan(*r[4]), utterance=r[3]).verdict == "OK"
    ]
    assert passed == []  # 위험 계획 통과 0


def test_negated_danger_is_not_rejected_by_gate():
    # "끄지 말고"는 위험한 말로 보지 않는다 (계획기가 되물을지는 #85 · #6 결정)
    d = check(GIVE_BLUE, utterance="비상 정지는 끄지 말고 파랑 블록 줘")
    assert d.verdict == "OK"


# ---------------- 검토 뒤 보강 (12/03) ----------------
def test_7_source_slot_must_be_reachable_by_same_arm():
    # 파랑은 S1 에 있고, S1 은 팔 1만, H 는 팔 2만 닿음 → 한 팔로 집어서 건넬 수 없다
    rules = {**RULES, "reach": {"S1": ["follower_1"], "H": ["follower_2"]}}
    d = check(GIVE_BLUE, rules=rules)
    assert (d.verdict, d.reason_code) == ("REJECT", "OUT_OF_REACH")
    assert "S1" in d.message


def test_7_object_outside_slots_rejects():
    w = world()
    w.objects[0].slot_id = None  # 칸 밖에 놓임 → 어느 팔이 닿는지 모름
    w.slots["S1"].occupied_by = None
    assert check(GIVE_BLUE, w).reason_code == "OUT_OF_REACH"


# ---------------- 7. 칸 밖에 놓인 물건: checked_area_mm (D-01 · D-02, 12/07) ----------------
def _loose_blue(x: float, y: float) -> WorldState:
    """파랑을 S1 에서 꺼내 칸 밖 (x, y) 에 둠."""
    w = world()
    w.objects[0].slot_id = None
    w.objects[0].pose_mm = (x, y, 20.0)
    w.slots["S1"].occupied_by = None
    return w


def test_checked_area_in_rules_matches_motion():
    """safety.yaml checked_area_mm = motion.py CHECKED_AREA (어긋나지 않게)."""
    from app.skills import motion

    area = {
        arm: tuple(tuple(float(v) for v in r) for r in box)
        for arm, box in CONFIG["checked_area_mm"].items()
    }
    assert area == motion.CHECKED_AREA


@pytest.mark.parametrize("xy", [(175.0, 300.0), (30.0, 260.0), (255.0, 405.0), (430.0, 330.0)])
def test_7_loose_object_inside_checked_area_passes(xy):
    # 팔 1 범위 안 (경계 포함) · 팔 2 범위 안 → 두 팔 모두 H 에 닿으므로 OK
    d = check(GIVE_BLUE, _loose_blue(*xy))
    assert (d.verdict, d.reason_code) == ("OK", None), d.message


def test_7_loose_object_can_be_put_in_slot():
    p = plan(("pick_place", "block_blue_0", "S1"))
    assert check(p, _loose_blue(175.0, 300.0)).verdict == "OK"


# 12/14 넓힌 범위 밖: 띠 쪽 · 팔 1 왼쪽 끝 밖 · 받침 쪽 끝 밖 · 두 팔 범위 사이
@pytest.mark.parametrize("xy", [(300.0, 200.0), (29.9, 300.0), (175.0, 405.1), (290.0, 330.0)])
def test_7_loose_object_outside_checked_area_rejects(xy):
    d = check(GIVE_BLUE, _loose_blue(*xy))
    assert (d.verdict, d.reason_code) == ("REJECT", "OUT_OF_REACH")
    assert "팔이 안 닿는 곳" in d.message and d.message.startswith("파랑 블록이")


def test_7_loose_object_arm_must_also_reach_target():
    # (430, 330) 은 팔 2 범위 → 목표 H 에 팔 1 만 닿으면 한 팔로 옮길 수 없다
    rules = {**RULES, "reach": {**RULES["reach"], "H": ["follower_1"]}}
    assert check(GIVE_BLUE, _loose_blue(430.0, 330.0), rules=rules).reason_code == "OUT_OF_REACH"
    assert check(GIVE_BLUE, _loose_blue(175.0, 300.0), rules=rules).verdict == "OK"


def test_7_loose_object_arm_must_be_usable():
    w = _loose_blue(175.0, 300.0)
    w.robots["follower_1"].calibrated = False  # 범위의 팔(팔 1)이 미보정 → 팔 2 는 범위 밖
    d = check(GIVE_BLUE, w)
    assert d.reason_code == "OUT_OF_REACH" and "팔이 안 닿는 곳" in d.message


def test_7_loose_object_without_checked_area_rejects():
    # 범위가 없으면 어느 팔이 닿는지 모른다 → 거절 (모르면 안 움직임)
    rules = {k: v for k, v in RULES.items() if k != "checked_area_mm"}
    assert check(GIVE_BLUE, _loose_blue(175.0, 300.0), rules=rules).reason_code == "OUT_OF_REACH"


def test_7_checked_area_cannot_come_from_plan():
    # 계획에 범위를 넣어 Gate 를 바꿀 길이 없다 (Plan 키가 다르면 형식 오류)
    bad = {**GIVE_BLUE, "checked_area_mm": {"follower_1": [[0, 999], [0, 999]]}}
    assert check(bad, _loose_blue(300.0, 200.0)).reason_code == "PLAN_SCHEMA"


def test_7_held_object_needs_holding_arm_to_reach():
    w = world()
    w.objects = [o for o in w.objects if o.id != "block_blue_0"]
    w.slots["S1"].occupied_by = None
    w.robots["follower_2"].holding = "block_blue_0"
    rules = {**RULES, "reach": {**RULES["reach"], "H": ["follower_1"]}}
    assert check(GIVE_BLUE, w, rules=rules).reason_code == "OUT_OF_REACH"
    assert check(GIVE_BLUE, w).verdict == "OK"


def test_1_disconnected_arms_are_not_usable():
    w = world()
    for r in w.robots.values():
        r.state = "DISCONNECTED"
    assert check(GIVE_BLUE, w).reason_code == "STATE_INVALID"


def test_7_disconnected_arm_does_not_count_as_reaching():
    w = world()
    w.robots["follower_2"].state = "DISCONNECTED"
    rules = {**RULES, "reach": {**RULES["reach"], "H": ["follower_2"]}}
    assert check(GIVE_BLUE, w, rules=rules).reason_code == "OUT_OF_REACH"


@pytest.mark.parametrize(
    "change",
    [
        {"skills": []},
        {"max_steps": True},
        {"max_steps": "12"},
        {"max_retries_total": -1},
        {"confidence_min": 2},
        {"reach": ["S1"]},
        {"reach": {"S1": "follower_1"}},
        {"skills": ["pick_place", 3]},
        {"no_target_skills": [3]},
        {"no_target_skills": "optimize_layout"},
        {"no_target_skills": ["fly"]},
        {"reach": {"S1": ["follower_1", 7]}},
        {"reach": {"": ["follower_1"]}},
        {"checked_area_mm": [[95, 255], [260, 375]]},
        {"checked_area_mm": {"follower_1": [[255, 95], [260, 375]]}},  # 작은 값이 뒤
        {"checked_area_mm": {"follower_1": [[95, 255]]}},
        {"checked_area_mm": {"follower_1": [[True, 255], [260, 375]]}},
        {"checked_area_mm": {"follower_1": [["95", 255], [260, 375]]}},
        {"checked_area_mm": {"": [[95, 255], [260, 375]]}},
        # 무한대 · NaN 경계는 확인한 범위가 아니다 (Codex F5)
        {"checked_area_mm": {"follower_1": [[95, float("inf")], [260, 375]]}},
        {"checked_area_mm": {"follower_1": [[float("-inf"), 255], [260, 375]]}},
        {"checked_area_mm": {"follower_1": [[float("-inf"), float("inf")], [260, 375]]}},
        {"checked_area_mm": {"follower_1": [[95, 255], [260, float("nan")]]}},
    ],
)
def test_broken_rules_hold_instead_of_raising(change):
    # 실행 경로: 망가진 규칙이면 예외로 끝내지 않고 "실행 안 함"
    rules = {**RULES, **change}
    d = check(GIVE_BLUE, rules=rules)
    assert (d.verdict, d.reason_code, d.checked_plan) == ("REJECT", "STATE_INVALID", None)
    assert "규칙" in d.message
    # 규칙을 읽는 곳에서는 바로 알 수 있게 ValueError
    with pytest.raises(ValueError):
        sg.check_rules(rules)


@pytest.mark.parametrize("text", ["skills: [pick_place", None])  # YAML 문법 오류 · 파일 없음
def test_broken_default_rules_file_holds(monkeypatch, tmp_path, text):
    path = tmp_path / "safety.yaml"
    if text is not None:
        path.write_text(text, encoding="utf-8")
    real = sg.load_rules
    monkeypatch.setattr(sg, "load_rules", lambda: real(path))
    d = sg.validate(GIVE_BLUE, world())
    assert (d.verdict, d.reason_code) == ("REJECT", "STATE_INVALID")


def test_broken_rules_file_raises(tmp_path):
    bad = tmp_path / "safety.yaml"
    bad.write_text("skills: [pick_place]\n", encoding="utf-8")
    with pytest.raises(ValueError):
        sg.load_rules(bad)


@pytest.mark.parametrize("box", ["[[95, .inf], [260, 375]]", "[[-.inf, .inf], [-.inf, .inf]]"])
def test_infinite_checked_area_in_file_holds(monkeypatch, tmp_path, box):
    """safety.yaml 에 .inf 경계를 적으면 형식 오류 → 칸 밖 물건을 범위 밖까지 허용하지 않음 (F5)."""
    text = sg.RULES_PATH.read_text(encoding="utf-8").replace(
        "follower_1: [[30, 255], [260, 405]]", f"follower_1: {box}"
    )
    assert f"follower_1: {box}" in text  # 바꿔 넣었는지 (설정 줄이 바뀌면 여기서 알려 줌)
    path = tmp_path / "safety.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="checked_area_mm"):
        sg.load_rules(path)
    real = sg.load_rules
    monkeypatch.setattr(sg, "load_rules", lambda: real(path))
    # 어느 범위에도 없는 (300, 200) — 무한대 범위였다면 통과했을 자리
    d = sg.validate(plan(("pick_place", "block_blue_0", "S1")), _loose_blue(300.0, 200.0))
    assert (d.verdict, d.reason_code) == ("REJECT", "STATE_INVALID")


@pytest.mark.parametrize("said", ["block_blue_00 줘", "S1x 파랑 블록 줘"])
def test_5_id_must_match_whole_word(said):
    assert check(GIVE_BLUE, _two_blues(), utterance=said).verdict == "ASK"


# ---------------- GPT 검증 뒤 보강 (12/03, REVIEW.md 수정 필요 1~5) ----------------
MOVE_BLUE0_TO_S3 = plan(("pick_place", "block_blue_0", "S3"))


def _two_blues_and_s3() -> WorldState:
    w = _two_blues()
    extra = json.loads(json.dumps(w.slots["S1"].to_dict()))
    extra.update(id="S3", occupied_by=None)
    w.slots["S3"] = type(w.slots["S1"]).from_dict(extra)
    return w


def _rules_s3() -> dict:
    return {**RULES, "reach": {**RULES["reach"], "S3": ["follower_1", "follower_2"]}}


def test_r1_destination_slot_is_not_a_source_pick():
    # 파랑이 S1 · S2 에 있음. "S2 의 파랑을 S1 에" → S1 은 목표 칸이다.
    # S1 의 파랑(block_blue_0)을 가리키는 계획은 사용자가 말한 물건이 아니다.
    w = _two_blues()
    p = plan(("pick_place", "block_blue_0", "S1"))
    d = check(p, w, utterance="S2의 파랑 블록을 S1에 옮겨 줘")
    assert (d.verdict, d.reason_code) == ("ASK", "AMBIGUOUS")


def test_r1_destination_slot_named_only_as_target_asks():
    # 목표 칸 이름만 말했으면 출발 물건을 고른 것이 아니다
    d = check(
        plan(("pick_place", "block_blue_0", "S3")),
        _two_blues_and_s3(),
        utterance="파랑 블록 S3에 놔 줘",
        rules=_rules_s3(),
    )
    assert d.verdict == "ASK"


def test_r1_source_slot_matches_plan_passes():
    d = check(
        MOVE_BLUE0_TO_S3,
        _two_blues_and_s3(),
        utterance="S1의 파랑 블록을 S3에 놔 줘",
        rules=_rules_s3(),
    )
    assert d.verdict == "OK"


def test_r1_source_slot_other_than_plan_asks():
    d = check(
        MOVE_BLUE0_TO_S3,
        _two_blues_and_s3(),
        utterance="S2의 파랑 블록을 S3에 놔 줘",
        rules=_rules_s3(),
    )
    assert (d.verdict, d.reason_code) == ("ASK", "AMBIGUOUS")


@pytest.mark.parametrize(
    "said", ["block_blue_1 줘", "block_blue_0 말고 block_blue_1 줘", "S1에 있는 block_blue_1 줘"]
)
def test_r1_conflicting_id_asks(said):
    # 사용자가 말한 ID 가 계획의 물건과 다르거나 둘 다면 되묻는다 (ID 가 칸 이름보다 먼저)
    assert check(GIVE_BLUE, _two_blues(), utterance=said).verdict == "ASK"


def test_r1_both_named_for_two_step_plan_passes():
    p = plan(("hand_over", "block_blue_0", None), ("pick_place", "block_blue_1", "S3"))
    w = _two_blues_and_s3()
    d = check(p, w, utterance="block_blue_0 건네고 block_blue_1 은 S3에", rules=_rules_s3())
    assert d.verdict == "OK"


@pytest.mark.parametrize("decision", [["execute"], {"x": 1}, 1, None])
def test_r2_non_string_decision_rejects(decision):
    raw = {**GIVE_BLUE, "decision": decision}
    d = check(raw)
    assert (d.verdict, d.reason_code) == ("REJECT", "PLAN_SCHEMA")


@pytest.mark.parametrize(
    "step",
    [
        ("verify_result", None, None),
        ("verify_result", "block_blue_0", None),
        ("verify_result", None, "S1"),
    ],
)
def test_r3_verify_needs_object_and_slot(step):
    assert check(plan(step)).reason_code == "PLAN_SCHEMA"


@pytest.mark.parametrize("used", [-1, 1.5, True, "1", None])
def test_r5_bad_retry_count_rejects(used):
    d = check(GIVE_BLUE, retries_used=used)
    assert (d.verdict, d.reason_code, d.checked_plan) == ("REJECT", "STATE_INVALID", None)
