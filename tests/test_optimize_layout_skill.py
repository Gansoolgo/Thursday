"""정리 Skill 과 한방 연결 (#16): 계산 → 검사 → 묻기 → 응 직전 다시 검사. 팔은 안 움직인다."""

from __future__ import annotations

import types

import pytest

from app.core import layout as lo
from app.skills import optimize_layout as ol
from app.skills.grasp import SHAPES

STEP = {"skill": "optimize_layout", "args": {"object_id": None, "slot_id": None}}
HANDOVER = {"H1": ((60.0, 130.0, 0.0), "follower_1"), "H2": ((520.0, 130.0, 0.0), "follower_2")}


def _world(layout: dict[str, str | None], calibrated=("follower_1", "follower_2"), held=None):
    """interfaces.md 1장 모양 World State (소마 수납칸 7 + 전달 칸 2)."""
    slots, _ctx = lo.soma_context()
    centers = {s.id: s.center_mm for s in slots} | {h: c for h, (c, _a) in HANDOVER.items()}
    zones = {s.id: "storage" for s in slots} | {h: "handover" for h in HANDOVER}
    objs = [
        {
            "id": c,
            "cls": c,
            "confidence": 0.9,
            "pose_mm": list(centers[s]) if s else [300.0, 200.0, 0.0],
            "yaw_deg": 0.0,
            "slot_id": s,
        }
        for c, s in layout.items()
    ]
    held = held or {}
    return {
        "scene_id": "t",
        "timestamp": 0.0,
        "objects": objs,
        "slots": {
            sid: {
                "id": sid,
                "zone": zones[sid],
                "center_mm": list(centers[sid]),
                "size_mm": [50.0, 50.0],
                "occupied_by": next((c for c, x in layout.items() if x == sid), None),
            }
            for sid in centers
        },
        "robots": {
            a: {"state": "IDLE", "calibrated": a in calibrated, "holding": held.get(a)}
            for a in ("follower_1", "follower_2")
        },
        "hands": [],
        "safety": {"estop": False, "human_in_zone": False},
        "valid": True,
    }


NOW = {
    "soma_z": "S1",
    "soma_l": "S2",
    "soma_b": "S3",
    "soma_p": "S4",
    "soma_v": "S5",
    "soma_t": "S6",
    "soma_a": "S7",
}
# 사람이 L 을 왼쪽 전달 칸(H1)에 돌려놓음 → S2 가 빔 → 팔 1 이 H1 → S2 로 옮기면 됨
L_ON_H1 = dict(NOW, soma_l="H1")


# ---------------- Skill ----------------


def test_without_world_is_preview_only():
    """칸 상태를 모르면 미리보기만, '옮길까요?' 라고 묻지 않는다 (Codex 재검증 수정 필요 1번)."""
    r = ol.execute(STEP, None)
    assert r.status == "HOLD" and r.failure_code is None
    p = r.observations["proposal"]
    assert p["preview"] and not p["known"]
    assert sorted(s["object_id"] for s in p["steps"]) == sorted(SHAPES)
    assert "미리보기" in p["message"] and "옮길까요" not in p["message"]


def test_execute_with_world_keeps_good_layout():
    """지금 배치는 자기 팔 쪽 안에서 나아질 곳이 없음 → 옮길 것 없음 (실험 기록 (2))."""
    r = ol.execute(STEP, _world(NOW))
    assert r.status == "HOLD", r.observations
    p = r.observations["proposal"]
    assert p["known"] and not p["preview"] and p["moves"] == 0
    assert "옮길 조각이 없어요" in p["message"]


def test_piece_on_handover_slot_goes_back_to_its_arm_side():
    p = ol.propose(_world(L_ON_H1))
    assert p["steps"] == [{"skill": "pick_place", "object_id": "soma_l", "slot_id": "S2"}]
    assert "옮길까요" in p["message"]


def test_pieces_outside_or_held_are_skipped_and_named():
    """칸 밖 · 팔이 쥔 조각은 Gate 7번이 집는 곳을 몰라 거절 → 빼고 알림 (수정 필요 4번)."""
    world = _world(dict(NOW, soma_l=None, soma_t=None), held={"follower_2": "soma_t"})
    p = ol.propose(world)
    assert set(p["skipped"]) == {"soma_l", "soma_t"}
    assert all(s["object_id"] not in ("soma_l", "soma_t") for s in p["steps"])
    assert "soma_l" in p["message"] and "soma_t" in p["message"]


def test_slot_taken_by_other_object_is_not_a_target():
    world = _world(L_ON_H1)
    world["objects"].append(
        {
            "id": "cup_0",
            "cls": "cup",
            "confidence": 0.9,
            "pose_mm": [215.0, 365.0, 0.0],
            "yaw_deg": 0.0,
            "slot_id": "S2",
        }
    )
    world["slots"]["S2"]["occupied_by"] = "cup_0"
    p = ol.propose(world)
    assert p["steps"] == []  # S2 가 막혀 7조각을 6칸에 못 넣음 → 옮기지 않고 알림
    assert "S2" in p["message"] and "모자라요" in p["message"]


def test_bad_world_state_fails_with_code():
    r = ol.execute(STEP, {"objects": []})
    assert r.status == "FAILED" and r.failure_code == "NO_LAYOUT"


def test_bad_args_fail_without_moving():
    step = {"skill": "optimize_layout", "args": {"object_id": "soma_l", "slot_id": None}}
    r = ol.execute(step, None)
    assert r.status == "FAILED" and r.failure_code == "BAD_ARGS"


# ---------------- Gate: 칸마다 닿는 팔 (수정 필요 3번) ----------------


def test_core_gate_uses_arm_per_slot():
    """팔 2 만 보정됐으면 팔 1 전용 칸(H1 → S2) 이동을 거절한다."""
    from app.ui import logic as lg
    from app.ui import slots as sl

    reach = {sid: [a] for sid, a in sl.soma_arm_of().items()}
    plan = {
        "decision": "act",
        "steps": [{"skill": "pick_place", "args": {"object_id": "soma_l", "slot_id": "S2"}}],
        "question": None,
    }
    kw = {"skills": ["pick_place"], "reachable": reach}
    ok = lg.core_gate("정리해 줘", plan, _world(L_ON_H1), **kw)
    assert ok["v"] == "OK", ok
    only2 = lg.core_gate("정리해 줘", plan, _world(L_ON_H1, calibrated=("follower_2",)), **kw)
    assert only2["v"] == "REJECT" and only2["code"] == "OUT_OF_REACH"


# ---------------- 한방 자동 화면 연결 ----------------


@pytest.fixture
def auto(monkeypatch):
    from app.ui import pages_auto as pa
    from app.ui import pages_think as pt
    from app.ui import slots as sl
    from app.ui import widgets as w

    ss: dict = {}
    monkeypatch.setattr(pa, "st", types.SimpleNamespace(session_state=ss))
    monkeypatch.setattr(w, "add_trial", lambda *a, **k: None)
    monkeypatch.setattr(w, "now", lambda: "t")
    monkeypatch.setattr(w, "cfg", lambda key: {"max_steps": 12, "near_h": "on"})
    soma = [s.id for s in sl.soma_slots()]

    def ctx():
        return {
            "world_name": "soma",
            "objects": sorted(SHAPES),
            "skills": pt.SKILL_NAMES,
            "slots": soma,
            "reachable": {sid: [a] for sid, a in sl.soma_arm_of().items()},
            "world_state": ss.get("world_state"),
        }

    monkeypatch.setattr(pt, "plan_context", ctx)
    L = {"t0": 0.0, "stream": [], "events": [], "fsm": "IDLE", "mode": "auto"}
    return pa, L, ss


def _say(L):
    return [s["t"] for s in L["stream"]]


def _tidy(pa, L):
    L["pending"] = {
        "text": "정리해 줘",
        "plan": {"decision": "act", "steps": [STEP], "question": None},
        "lat": {"asr": None, "plan": 1, "gate": 1},
    }
    pa._execute(L, asked=0)


def test_tidy_asks_with_gated_plan_even_in_auto_mode(auto):
    """정리해 줘 → 계산(HOLD) → 제안을 지금 상태로 안전 검사 → 자동 모드여도 묻기."""
    pa, L, ss = auto
    ss["world_state"] = _world(L_ON_H1)
    _tidy(pa, L)
    assert any("배치 계산" in t for t in _say(L))
    assert any(t.startswith("안전 검사(정리 제안): OK") for t in _say(L))
    pend = L["pending"]
    assert [a["args"] for a in pend["plan"]["steps"]] == [{"object_id": "soma_l", "slot_id": "S2"}]
    assert L["stream"][-1]["k"] == "ask" and "옮길까요" in L["stream"][-1]["t"]


def test_tidy_without_world_only_previews(auto):
    pa, L, _ss = auto
    _tidy(pa, L)
    assert "pending" not in L
    assert "미리보기" in L["stream"][-1]["t"]


def test_yes_rechecks_then_runs_moves(auto):
    """'응' → 같은 상태면 다시 검사를 지나고 pick_place 로 (Skill 이 아직 없어 UNAVAILABLE)."""
    pa, L, ss = auto
    ss["world_state"] = _world(L_ON_H1)
    _tidy(pa, L)
    pa._execute(L, asked=1)
    texts = _say(L)
    assert sum(t.startswith("안전 검사(정리 제안): OK") for t in texts) == 2  # 제안 때 · '응' 직전
    assert any("pick_place" in t and "Skill 구현 전" in t for t in texts)


def test_yes_after_table_changed_reoffers_instead_of_moving(auto):
    """기다리는 사이 사람이 L 을 직접 S2 에 넣음 → 옮기지 않고 새 제안(옮길 것 없음)."""
    pa, L, ss = auto
    ss["world_state"] = _world(L_ON_H1)
    _tidy(pa, L)
    ss["world_state"] = _world(NOW)
    pa._execute(L, asked=1)
    texts = _say(L)
    assert any("다시 만들었어요" in t for t in texts)
    assert not any("pick_place" in t for t in texts)
    assert "pending" not in L


def test_yes_during_estop_is_rejected(auto):
    pa, L, ss = auto
    ss["world_state"] = _world(L_ON_H1)
    _tidy(pa, L)
    ss["estop"] = True
    pa._execute(L, asked=1)
    texts = _say(L)
    assert any("옮길 수 없어요" in t for t in texts)
    assert not any("pick_place" in t for t in texts)


def test_tidy_with_other_steps_asks_to_say_it_alone(auto, monkeypatch):
    """정리 + 다른 동작 → 뒤 단계가 사라지지 않게 실행하지 않고 되묻기 (수정 필요 5번)."""
    pa, L, _ss = auto
    plan = {
        "decision": "act",
        "steps": [
            STEP,
            {"skill": "hand_over", "args": {"object_id": "soma_l", "slot_id": None}},
        ],
        "question": None,
    }
    r = {
        "plan": plan,
        "raw": "",
        "v": "OK",
        "at": 0,
        "code": None,
        "msg": "통과",
        "lat": {"asr": None, "plan": 1, "gate": 1},
    }
    monkeypatch.setattr(pa.pt, "run_pipeline", lambda *a, **k: r)
    pa._handle_utterance(L, "정리하고 L 조각 줘", None, "CPU")
    assert "pending" not in L
    assert "따로 말해 주세요" in L["stream"][-1]["t"]


def test_tidy_on_block_world_is_unavailable(auto):
    pa, _L, _ss = auto
    status, _ms, obs = pa._run_skill(STEP, "color_blocks")
    assert status == "UNAVAILABLE" and obs == {}


# ---------------- Codex 3차 검증 ----------------


def test_one_arm_side_full_is_explained_not_crashed():
    """팔 1 쪽(S1~S4) 이 꽉 찬데 V 를 H1 에 둠 → 팔 1 조각 5개 > 칸 4개 → 이유를 알림."""
    p = ol.propose(_world(dict(NOW, soma_v="H1")))
    assert p["steps"] == [] and "follower_1" in p["message"] and "모자라요" in p["message"]
    # 그쪽 칸이 모두 조각 → 비워 달라가 아니라 다른 팔 쪽으로 옮기라고 (Codex 4차 B)
    assert "조각 1개를 손으로 다른 팔 쪽 칸(S5, S6, S7)에" in p["message"]
    assert "비워" not in p["message"]


def test_arm_side_blocked_by_other_object_names_that_slot():
    """다른 물건(컵)이 S1 을 막고 Z 는 H1 → 팔 1 조각 4개에 쓸 칸 3개 → S1 을 비워 달라고."""
    world = _world(dict(NOW, soma_z="H1", soma_a=None))
    world["slots"]["S1"]["occupied_by"] = "cup_0"
    p = ol.propose(world)
    assert p["steps"] == []
    assert "다른 물건이 든 칸(S1)을 비워 주세요" in p["message"]


@pytest.mark.parametrize(("obj", "slot"), [("soma_v", "H2"), ("soma_l", "H1")])
def test_gate_hands_over_on_the_arms_own_side(obj, slot):
    """건네기 전달 칸은 그 물건을 집는 팔이 닿는 쪽 (S5 의 V → H2, S2 의 L → H1)."""
    from app.core import safety_gate
    from app.core.types import WorldState
    from app.ui import logic as lg
    from app.ui import slots as sl

    reach = {sid: [a] for sid, a in sl.soma_arm_of().items()}
    ws = _world(NOW)
    plan = {
        "decision": "act",
        "steps": [{"skill": "hand_over", "args": {"object_id": obj, "slot_id": None}}],
        "question": None,
    }
    assert lg.core_gate("줘", plan, ws, ["hand_over"], reach)["v"] == "OK"
    world = WorldState.from_dict(ws)
    arm = sl.soma_arm_of()[NOW[obj]]

    def ok(h):
        return arm in reach.get(h, [])

    assert safety_gate._handover_slot(world, None, ok) == slot


@pytest.mark.parametrize("h", ["H1", "H2"])
def test_model_added_verify_on_h1_h2_after_hand_over_asks(h):
    """건네기 뒤 모델이 덧붙인 H2 확인 → 어느 전달 칸인지 Gate 가 고르므로 되묻기."""
    from app.core import planner

    world = planner.load_world("soma")
    slots = {"S1", "S2", "S3", "S4", "S5", "S6", "S7", "H1", "H2"}
    skills = ["hand_over", "pick_place", "verify_result", "optimize_layout"]
    plan = {
        "decision": "execute",
        "goal": "물건 전달",
        "task_id": None,
        "steps": [
            {"skill": "hand_over", "object_id": "soma_l", "slot_id": None},
            {"skill": "verify_result", "object_id": "soma_l", "slot_id": h},
        ],
        "question": None,
        "reason": None,
    }
    out, changed = planner.check_llm_plan(plan, "L 조각 줘", world, skills, slots)
    assert changed and out["decision"] == "ask"


def test_new_utterance_cancels_waiting_offer(auto, monkeypatch):
    """정리 제안을 기다리는 중 다른 말 → 앞 제안 취소 (옛 계획이 '응' 으로 실행되지 않게)."""
    pa, L, ss = auto
    ss["world_state"] = _world(L_ON_H1)
    _tidy(pa, L)
    assert "pending" in L and L["pending"]["prompt"].startswith("로봇:")
    rej = {
        "plan": None,
        "raw": "",
        "v": "REJECT",
        "at": 1,
        "code": "X",
        "msg": "안 돼요",
        "lat": {"asr": None, "plan": 1, "gate": 1},
    }
    monkeypatch.setattr(pa.pt, "run_pipeline", lambda *a, **k: rej)
    pa._handle_utterance(L, "던져 줘", None, "CPU")
    assert "pending" not in L
    assert any("취소했어요" in t for t in _say(L))
    assert L["events"][-2]["res"] == "CANCEL" and L["events"][-2]["asked"] == 0


# ---------------- Codex 4차 검증: 말 · 글자로 한 대답 ----------------


def _no_pipeline(*a, **k):
    raise AssertionError("대답을 새 명령으로 계획기에 넘김")


@pytest.mark.parametrize("said", ["응", "응.", "네", " 그래 ", "옮겨 줘"])
def test_spoken_yes_runs_the_waiting_offer(auto, monkeypatch, said):
    """제안을 기다리는 중 마이크 · 키보드로 '응' → 버튼과 같은 길 (재계산 · 검사 뒤 실행)."""
    pa, L, ss = auto
    ss["world_state"] = _world(L_ON_H1)
    _tidy(pa, L)
    monkeypatch.setattr(pa.pt, "run_pipeline", _no_pipeline)
    pa._handle_utterance(L, said, None, "CPU")
    assert "pending" not in L
    assert '사람: "응"' in _say(L)
    assert not any("취소했어요" in t for t in _say(L))
    assert any(t.startswith("안전 검사(정리 제안): OK") for t in _say(L)[-6:])  # 재검사함


@pytest.mark.parametrize("said", ["아니", "아니요.", "하지 마", "취소"])
def test_spoken_no_cancels_without_new_command(auto, monkeypatch, said):
    pa, L, ss = auto
    ss["world_state"] = _world(L_ON_H1)
    _tidy(pa, L)
    monkeypatch.setattr(pa.pt, "run_pipeline", _no_pipeline)
    pa._handle_utterance(L, said, None, "CPU")
    assert "pending" not in L
    assert L["events"][-1]["res"] == "CANCEL" and L["events"][-1]["asked"] == 1
    assert "안 할게요" in _say(L)[-1]


@pytest.mark.parametrize("said", ["응 그리고 Z 줘", "아니 L 줘"])
def test_reply_with_more_words_is_a_new_command(said):
    from app.ui import pages_auto as pa

    assert pa.reply_kind(said) is None
    assert pa.reply_kind("응") == "yes" and pa.reply_kind("아니야!") == "no"
