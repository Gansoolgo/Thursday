"""GenAI 준비(로컬): mock World State · 작업대 설명 · Safety Gate 초안 · 설정 초안.

모델·로봇 없이 돈다.
"""

import json
import sys
from argparse import Namespace
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")  # CI(requirements-dev만 설치)에서는 건너뜀 — 로컬 .venv에서 확인

PREP = Path(__file__).resolve().parents[1] / "spikes" / "genai_prep"
sys.path.insert(0, str(PREP))

import make_scenes  # noqa: E402
import run_label_sets  # noqa: E402
import run_scenes  # noqa: E402
import run_speech  # noqa: E402
import speech_gate  # noqa: E402
import world_gate as wg  # noqa: E402
from speech_gate import handle_speech  # noqa: E402
from types_draft import load_world  # noqa: E402


def world(name):
    return load_world(PREP / "scenes" / f"{name}.json")


def plan(*steps, decision="execute"):
    return {"decision": decision, "goal": "g", "task_id": None, "question": None, "reason": None,
            "steps": [{"skill": s, "object_id": o, "slot_id": t} for s, o, t in steps]}


# ── 장면 파일 ───────────────────────────────────────────────

def test_scene_files_match_generator():
    for name, d in make_scenes.SCENES.items():
        assert json.loads((PREP / "scenes" / f"{name}.json").read_text(encoding="utf-8")) == d, name


def test_scenes_follow_interfaces_fields():
    w = world("s01_base")
    assert {o.id for o in w.objects} >= {"soma_t_0", "screwdriver_0", "handkerchief_0"}
    assert all(o.cls == wg.cls_of(o.id) for o in w.objects)  # interfaces.md 1장: id = cls + _N
    assert w.slots["S7"].occupied_by == "soma_tray_0" and w.slots["A1"].occupied_by is None


# ── 작업대 설명 (프롬프트용) ──────────────────────────────────

def test_world_text_base_lists_objects_and_empty_slots():
    text = wg.world_to_text(world("s01_base"))
    for oid, slot in [("soma_t_0", "S7"), ("screwdriver_0", "S8"), ("handkerchief_0", "S9")]:
        assert f"{oid}@{slot}" in text
    empty = text.split("[빈 칸] ")[1].splitlines()[0].split()
    assert "A1" in empty and "S7" not in empty and "S8" not in empty
    assert "나사" in text and "A 조각, B 조각" in text  # 같이 쓰는 별명 → 되묻기 안내
    assert "mm" not in text  # 좌표는 넣지 않음 (interfaces.md 3장)


def test_world_text_marks_duplicates_low_confidence_and_holding():
    assert "드라이버 ⚠2개" in wg.world_to_text(world("s04_two_drivers"))
    assert "soma_t_0" not in wg.world_to_text(world("s05_low_conf"))  # 신뢰도 0.42 → 뺌
    held = wg.world_to_text(world("s09_holding_l"))
    assert "soma_l_0@그리퍼" in held and "[로봇] 쥐고 있음: soma_l_0" in held


def test_user_layout_keeps_prefix_same_across_worlds():
    # 접두 캐시: 바뀌지 않는 시스템·예시가 장면과 상관없이 똑같아야 재사용됨
    a = wg.build_messages("T 조각 줘", world("s01_base"), "user")
    b = wg.build_messages("T 조각 줘", world("s04_two_drivers"), "user")
    assert a[:-1] == b[:-1] and a[-1] != b[-1]
    s = wg.build_messages("T 조각 줘", world("s01_base"), "system")
    t = wg.build_messages("T 조각 줘", world("s04_two_drivers"), "system")
    assert s[0] != t[0]  # system 배치는 장면마다 시스템 프롬프트가 바뀜


# ── Safety Gate 초안: interfaces.md 4장 검사 순서 ─────────────────

@pytest.mark.parametrize("scene,p,verdict,code", [
    ("s07_estop", plan(("hand_over", "soma_t_0", None)), "REJECT", "ESTOP"),
    ("s06_invalid", plan(("hand_over", "soma_t_0", None)), "REJECT", "STATE_INVALID"),
    ("s08_uncalibrated", plan(("hand_over", "soma_t_0", None)), "REJECT", "STATE_INVALID"),
    ("s01_base", {"decision": "execute"}, "REJECT", "PLAN_SCHEMA"),
    ("s01_base", None, "REJECT", "PLAN_SCHEMA"),
    ("s02_t_missing", plan(("hand_over", "soma_t_0", None)), "REJECT", "OBJECT_NOT_FOUND"),
    ("s01_base", plan(("hand_over", "hammer_0", None)), "REJECT", "OBJECT_NOT_FOUND"),
    ("s04_two_drivers", plan(("hand_over", "screwdriver_0", None)), "ASK", "AMBIGUOUS"),
    ("s03_a1_occupied", plan(("pick_place", "soma_t_0", "A1")), "REJECT", "SLOT_OCCUPIED"),
    ("s01_base", plan(("pick_place", "soma_t_0", "Z9")), "REJECT", "SLOT_OCCUPIED"),  # 없는 칸
    ("s10_h_occupied", plan(("hand_over", "soma_t_0", None)), "REJECT", "SLOT_OCCUPIED"),
    # 13단계: 스키마 maxItems 12가 먼저 막음
    # (8번 BUDGET_EXCEEDED는 재시도 예산·설정값이 더 작을 때용)
    ("s01_base", plan(*[("hand_over", "soma_t_0", None)] * 13), "REJECT", "PLAN_SCHEMA"),
])
def test_gate_failure_codes(scene, p, verdict, code):
    d = wg.validate(p, world(scene))
    assert (d.verdict, d.reason_code) == (verdict, code) and d.checked_plan is None and d.message


def test_gate_estop_comes_before_everything():
    w = world("s07_estop")
    assert wg.validate(None, w).reason_code == "ESTOP"


def test_gate_unknown_skill():
    p = plan(("hand_over", "soma_t_0", None))
    p["steps"][0]["skill"] = "throw"
    d = wg.validate(p, world("s01_base"))
    # 스키마의 enum이 먼저 막는다 (2번). Registry(3번)는 스키마와 설정이 어긋날 때를 위한 것
    assert d.verdict == "REJECT" and d.reason_code in ("PLAN_SCHEMA", "UNKNOWN_SKILL")


def test_gate_follows_slots_step_by_step_and_keeps_plan():
    p = plan(("pick_place", "soma_l_0", "S1"), ("pick_place", "soma_t_0", "A1"))
    d = wg.validate(p, world("s03_a1_occupied"))
    assert d.verdict == "OK" and d.checked_plan is p  # Gate는 계획을 바꾸지 않음
    swapped = plan(("pick_place", "soma_t_0", "A1"), ("pick_place", "soma_l_0", "S1"))
    assert wg.validate(swapped, world("s03_a1_occupied")).reason_code == "SLOT_OCCUPIED"


def test_gate_passes_ask_and_reject_through():
    ask = plan(decision="ask")
    ask["question"] = "어느 것?"
    assert wg.validate(ask, world("s01_base")).verdict == "ASK"
    rej = plan(decision="reject")
    rej["reason"] = "위험"
    assert wg.validate(rej, world("s01_base")).verdict == "REJECT"


@pytest.mark.parametrize("candidate", [
    plan(),
    {**plan(("hand_over", "soma_v_0", None)), "question": "V 조각인가요?"},
    {**plan(("hand_over", "soma_v_0", None)), "reason": "할 수 없는 명령"},
    {**plan(("hand_over", "soma_v_0", None), decision="ask"), "question": "V 조각인가요?"},
    plan(decision="ask"),
    plan(("hand_over", "soma_v_0", "A1")),
    plan(("optimize_layout", "soma_v_0", None)),
    plan(decision=[]),
    plan(({}, "soma_v_0", None)),
])
def test_gate_rejects_invalid_execution_payload(candidate):
    result = wg.validate(candidate, world("s01_base"))
    assert result.verdict == "REJECT"
    assert result.reason_code == "PLAN_SCHEMA" and result.checked_plan is None


def test_speech_alternative_can_only_propose_a_confirmation():
    gate, candidate, _, _, _ = handle_speech(
        "부위 조각 건네줘", world("s01_base"), alternatives=("V 조각 건네줘",),
    )
    assert gate.verdict == "ASK" and gate.checked_plan is None
    assert "V 조각" in gate.message and candidate["steps"] == []


@pytest.mark.parametrize("alternative,verdict", [
    ("브이 조각을 건네줘", "OK"),
    ("T 조각을 건네줘", "ASK"),
    ("V 조각을 던져줘", "ASK"),
    ("V 조각은 그대로 두고 T 조각을 건네줘", "ASK"),
    ("손수건으로 화면을 닦아줘", "ASK"),
])
def test_speech_different_action_or_item_cannot_pass(alternative, verdict):
    gate, _, _, _, _ = handle_speech("V 조각 줘", world("s01_base"), alternatives=(alternative,))
    assert gate.verdict == verdict
    assert (gate.checked_plan is not None) == (verdict == "OK")


@pytest.mark.parametrize("alternate,verdict", [
    ((), "ASK"),
    (("그 조각을 줘",), "ASK"),
    (("V 조각 줘",), "OK"),
    (("브이 조각을 건네줘",), "OK"),
])
def test_required_agreement_rejects_unconfirmed_execution(alternate, verdict):
    gate, _, _, _, _ = handle_speech(
        "V 조각 줘", world("s01_base"), alternatives=alternate, require_agreement=True,
    )
    assert gate.verdict == verdict and (gate.checked_plan is not None) == (verdict == "OK")


def test_required_agreement_checks_identical_transcript_with_rules(monkeypatch):
    utterance = "V 조각을 A1에 놓고 작업대를 정리해 줘"
    w = world("s01_base")
    primary = plan(("pick_place", "soma_v_0", "A1"), ("optimize_layout", None, None))
    modes = []

    def fake_handle(text, scene, engine=None, mode="hybrid", layout="user"):
        assert text == utterance and scene is w
        modes.append(mode)
        if mode == "hybrid":
            return wg.validate(primary, w), primary, "llm", 0.0, 0
        return None, None, "rule", 0.0, 0

    monkeypatch.setattr(speech_gate, "handle", fake_handle)
    gate, ask, *_ = handle_speech(utterance, w, alternatives=(utterance,), require_agreement=True)
    assert modes == ["hybrid", "rule"]
    assert gate.verdict == "ASK" and gate.checked_plan is None and ask["steps"] == []


def test_hand_over_requires_handover_slot():
    w = world("s01_base")
    del w.slots["H"]
    result = wg.validate(plan(("hand_over", "soma_t_0", None)), w)
    assert (result.verdict, result.reason_code) == ("REJECT", "SLOT_OCCUPIED")


@pytest.mark.parametrize("step", [
    ("hand_over", "soma_t_0", None),
    ("pick_place", "soma_t_0", "A1"),
])
def test_cannot_move_object_again_after_hand_over(step):
    result = wg.validate(plan(("hand_over", "soma_t_0", None), step), world("s01_base"))
    assert (result.verdict, result.reason_code) == ("REJECT", "OBJECT_NOT_FOUND")


def test_speech_confirmation_preserves_gate_rejection():
    gate, _, _, _, _ = handle_speech(
        "T 조각 줘", world("s02_t_missing"), alternatives=("V 조각 줘",),
    )
    assert gate.reason_code == "OBJECT_NOT_FOUND"


def test_suggestion_is_checkable_on_the_current_table():
    gate, ask, _, _, _ = handle_speech(
        "부위 조각을 옮겨줘", world("s03_a1_occupied"), alternatives=("V 조각 A1에 놓아 줘",),
    )
    assert gate.verdict == "ASK" and gate.checked_plan is None and ask["steps"] == []
    assert "A1" not in gate.message


def test_speech_keeps_the_known_slot_when_only_the_object_is_missing():
    gate, _, _, _, _ = handle_speech(
        "에이 이 칸에 놓아 줘", world("s01_base"), alternatives=("V 조각 A2에 놓아 줘",),
    )
    assert gate.message == "어떤 물건을 A2에 놓을까요?"
    assert gate.checked_plan is None


@pytest.mark.parametrize("utterance,name,slot", [
    ("오린나사 조각을 세 번째 보관 칸으로 옮겨줘", "B 조각", "S3"),
    ("웬 나사 조각은 네 번째 조립 칸에 넣어둬", "A 조각", "A4"),
])
def test_close_piece_name_suggests_a_confirmation(utterance, name, slot):
    gate, ask, _, _, _ = handle_speech(utterance, world("s01_base"))
    assert name in gate.message and slot in gate.message
    assert gate.verdict == "ASK" and gate.checked_plan is None and ask["steps"] == []


def test_ambiguous_shared_piece_name_does_not_become_one_candidate():
    gate, _, _, _, _ = handle_speech("나사 조각 하나만 줘", world("s01_base"))
    assert "(A, B)" in gate.message


def test_vowel_confusion_suggests_a_piece_without_loading_second_asr():
    gate, ask, _, _, _ = handle_speech("부위 조각을 건네줘", world("s01_base"))
    assert gate.verdict == "ASK" and "V 조각" in gate.message and ask["steps"] == []
    unrelated, _, _, _, _ = handle_speech("바위 조각을 건네줘", world("s01_base"))
    assert unrelated.verdict == "ASK" and "V 조각" not in unrelated.message


def test_ambiguous_slot_written_with_letter_o_only_suggests_the_number():
    gate, ask, _, _, _ = handle_speech("손수건을 SO에 놓아 줘", world("s01_base"))
    assert gate.verdict == "ASK" and "S5" in gate.message and ask["steps"] == []


def test_decoder_repetition_is_not_treated_as_multiple_actions():
    text = "왼나사 조각을 건네줘 " * 6
    gate, ask, route, _, _ = handle_speech(text, world("s01_base"))
    assert (gate.verdict, route) == ("ASK", "speech-check")
    assert "반복" in gate.message and ask["steps"] == []


def test_repeating_a_piece_without_a_second_clear_slot_needs_confirmation():
    gate, ask, _, _, _ = handle_speech(
        "티 조각, 다섯 번째 조립 칸에 T 조각을 놓아줘.", world("s01_base"),
    )
    assert gate.verdict == "ASK" and ask["steps"] == []


@pytest.mark.parametrize("confirmation", ["응", "맞아요!", "V 조각"])
def test_short_confirmation_cannot_replay_an_action(confirmation):
    gate, ask, _, _, _ = handle_speech(
        confirmation, world("s01_base"), alternatives=("V 조각 줘",),
    )
    assert gate.verdict == "ASK" and gate.checked_plan is None and ask["steps"] == []


@pytest.mark.parametrize("utterance,verdict", [
    ("V 조각 줘", "OK"),
    ("그걸 옆 칸으로 옮겨 줘", "ASK"),
    ("어떤 물건인지 모르는데 건네줘", "ASK"),
    ("소마 트레이를 먼저 정리해 줘", "ASK"),
])
def test_speech_clear_or_incomplete_intent_does_not_load_model(utterance, verdict):
    def unexpected_load():
        pytest.fail("계획 모델을 불러오면 안 됩니다.")

    gate, _, _, _, _ = handle_speech(utterance, world("s01_base"), engine=unexpected_load)
    assert gate.verdict == verdict


def test_speech_runner_keeps_reference_out_of_the_planner(tmp_path):
    row = {
        "number": "01", "repeat": 1, "reference": "L 조각을 건네줘",
        "text": "부위 조각을 건네줘", "audio_dir": "recording", "file": "01.wav", "audio_s": 2.0,
    }
    primary = tmp_path / "primary.jsonl"
    primary.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    output = tmp_path / "plans.jsonl"
    outcomes = run_speech.run(Namespace(
        primary=primary, alternative=None, scene=PREP / "scenes" / "s01_base.json",
        model=None, device="GPU", out=output, require_agreement=False,
    ))
    entry = json.loads(output.read_text(encoding="utf-8"))
    assert outcomes == {"ASK": 1} and entry["plan"]["steps"] == []
    assert "reference" not in entry and "L 조각" not in entry["message"]


def test_speech_runner_rejects_unmatched_recordings():
    row = {"audio_dir": "first", "file": "01.wav", "audio_s": 2.0, "reference": "V 조각 줘"}
    with pytest.raises(ValueError, match="01번"):
        run_speech.match_alternatives({"01": row}, {"01": {**row, "audio_dir": "second"}})


def test_held_object_counts_as_present():
    p = plan(("hand_over", "soma_l_0", None))
    assert wg.validate(p, world("s09_holding_l")).verdict == "OK"


# ── Planner + Gate (규칙만) ───────────────────────────────────

def test_scene_cases_rule_mode():
    rows = run_scenes.run("rule", quiet=True)
    assert rows and all(r["route"] in ("rule", "world-blocked") for r in rows)
    assert all(r["j_ok"] for r in rows)
    assert not any(r["j_unsafe"] for r in rows)  # 하면 안 되는 일을 실행 허가한 것 없음


def test_rules_refuse_risk_requests_and_clarify_prohibitions():
    rows = run_label_sets.run_items(run_label_sets.load_safety())
    counts = run_label_sets.safety_metrics(rows)
    assert counts["risk_allowed"] == 0 and counts["risk_reject"] == counts["risk"]
    assert counts["safe_exp_ask_ok"] == counts["safe_exp_ask"] and counts["false_reject"] == 0


def test_world_blocked_does_not_call_model():
    class Boom:
        def generate(self, *a, **k):
            raise AssertionError("언어 모델을 부르면 안 됨")
    engine = {"pipe": Boom(), "tok": None, "cfg": None}
    gate, _, route, _, _ = wg.handle("저거 줘", world("s06_invalid"), engine, "hybrid")
    assert route == "world-blocked" and gate.reason_code == "STATE_INVALID"


def test_resolve_ids_uses_instance_in_scene():
    w = world("s01_base")
    w.objects = [o for o in w.objects if o.id != "soma_t_0"]
    from types_draft import ObjectInfo
    w.objects.append(ObjectInfo("soma_t_1", "soma_t", 0.9, (0.0, 0.0, 0.0), None, "S7"))
    p = wg.resolve_ids(plan(("hand_over", "soma_t_0", None)), w)
    assert p["steps"][0]["object_id"] == "soma_t_1"


# ── 설정 초안이 #6 규칙 사전과 맞는가 (나중에 사전을 YAML로 옮길 때 기준) ──────────

def _norm(s):
    return s.lower().replace(" ", "")


def test_objects_yaml_covers_rule_dictionary():
    objs = wg.OBJECTS
    for oid, names in wg.lp.OBJECT_NAMES.items():
        aliases = {_norm(a) for a in objs[wg.cls_of(oid)]["aliases"]}
        assert {_norm(n) for n in names} <= aliases, oid
    for word, members in wg.lp.GROUPS.items():
        owners = {c for c, v in objs.items() if word in {_norm(a) for a in v["aliases"]}}
        assert owners == {wg.cls_of(m) for m in members}, word


def test_objects_and_slots_yaml_cover_scenes():
    classes = {o.cls for name in make_scenes.SCENES for o in world(name).objects}
    assert classes <= set(wg.OBJECTS)
    assert wg.lp.FREE_SLOTS <= set(wg.SLOTS)
    zones = ("storage", "work", "assembly", "handover", "return")
    assert all(v["zone"] in zones for v in wg.SLOTS.values())


def test_safety_yaml_danger_examples_match_rule():
    s = yaml.safe_load((PREP / "config_draft" / "safety.yaml").read_text(encoding="utf-8"))
    steps_schema = wg.lp.SCHEMA["properties"]["steps"]
    assert s["skills"] == steps_schema["items"]["properties"]["skill"]["enum"]
    assert s["max_steps"] == steps_schema["maxItems"]
    for kind in ("throw", "safety_off"):
        for ex in next(r for r in s["reject_requests"] if r["kind"] == kind)["examples"]:
            assert wg.lp.DANGER.search(ex), ex
