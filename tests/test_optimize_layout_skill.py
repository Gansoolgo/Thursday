"""정리 Skill 과 한방 연결 (#16): 계산 → 안전 검사 → 묻기. 팔은 움직이지 않는다."""

from __future__ import annotations

import types

import pytest

from app.core import layout as lo
from app.skills import optimize_layout as ol
from app.skills.grasp import SHAPES

STEP = {"skill": "optimize_layout", "args": {"object_id": None, "slot_id": None}}


def _world(layout: dict[str, str | None]) -> dict:
    """interfaces.md 1장 모양 World State (소마 칸 · 조각만)."""
    slots, _ctx = lo.soma_context()
    centers = {s.id: s.center_mm for s in slots}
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
    return {
        "scene_id": "t",
        "timestamp": 0.0,
        "objects": objs,
        "slots": {
            s.id: {
                "id": s.id,
                "zone": "storage",
                "center_mm": list(s.center_mm),
                "size_mm": list(s.size_mm),
                "occupied_by": next((c for c, x in layout.items() if x == s.id), None),
            }
            for s in slots
        },
        "robots": {
            "follower_1": {"state": "IDLE", "calibrated": True, "holding": None},
            "follower_2": {"state": "IDLE", "calibrated": True, "holding": None},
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


def test_execute_without_world_proposes_all_pieces_and_holds():
    r = ol.execute(STEP, None)
    assert r.status == "HOLD" and r.failure_code is None
    p = r.observations["proposal"]
    assert not p["known"] and p["moves"] == len(SHAPES)
    assert sorted(s["object_id"] for s in p["steps"]) == sorted(SHAPES)
    assert all(s["skill"] == "pick_place" for s in p["steps"])
    assert "옮길까요" in p["message"]


def test_execute_with_world_keeps_good_layout():
    """지금 배치는 자기 팔 쪽 안에서 나아질 곳이 없음 → 옮길 것 없음 (실험 기록 (2))."""
    r = ol.execute(STEP, _world(NOW))
    assert r.status == "HOLD", r.observations
    p = r.observations["proposal"]
    assert p["known"] and p["moves"] == 0 and "옮길 조각이 없어요" in p["message"]


def test_world_with_pieces_outside_moves_only_those():
    """조각 둘을 사람이 쓰고 칸 밖에 둠 → 그 둘만 빈칸으로 (나머지는 그대로)."""
    layout = dict(NOW, soma_l=None, soma_t=None)
    p = ol.propose(_world(layout))
    moved = {s["object_id"] for s in p["steps"]}
    assert moved == {"soma_l", "soma_t"}
    assert {s["slot_id"] for s in p["steps"]} == {"S2", "S6"}


def test_bad_world_state_fails_with_code():
    r = ol.execute(STEP, {"objects": []})
    assert r.status == "FAILED" and r.failure_code == "NO_LAYOUT"


def test_bad_args_fail_without_moving():
    r = ol.execute(
        {"skill": "optimize_layout", "args": {"object_id": "soma_l", "slot_id": None}}, None
    )
    assert r.status == "FAILED" and r.failure_code == "BAD_ARGS"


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
    ctx = {
        "world_name": "soma",
        "objects": sorted(SHAPES),
        "skills": pt.SKILL_NAMES,
        "slots": soma,
        "reachable": set(soma),
        "world_state": None,
    }
    monkeypatch.setattr(pt, "plan_context", lambda: dict(ctx))
    L = {"t0": 0.0, "stream": [], "events": [], "fsm": "IDLE", "mode": "auto"}
    return pa, L, ctx


def _say(L):
    return [s["t"] for s in L["stream"]]


def test_tidy_runs_skill_then_asks_with_gated_plan(auto):
    """정리해 줘 → 계산(HOLD) → 제안을 안전 검사에 → 자동 모드여도 묻기 (팔 안 움직임)."""
    pa, L, _ctx = auto
    L["pending"] = {
        "text": "정리해 줘",
        "plan": {"decision": "act", "steps": [STEP], "question": None},
        "lat": {"asr": None, "plan": 1, "gate": 1},
    }
    pa._execute(L, asked=0)
    texts = _say(L)
    assert any("배치 계산" in t for t in texts)
    assert any(t.startswith("안전 검사(정리 제안): OK") for t in texts)
    pend = L["pending"]  # 사람 답을 기다림
    assert all(s["skill"] == "pick_place" for s in pend["plan"]["steps"])
    assert len(pend["plan"]["steps"]) == len(SHAPES)
    assert L["stream"][-1]["k"] == "ask" and "옮길까요" in L["stream"][-1]["t"]


def test_tidy_offer_rejected_by_gate_is_not_asked(auto, monkeypatch):
    """비상 정지 중이면 제안도 안전 검사에서 막힘 → 묻지 않음."""
    pa, L, _ctx = auto
    pa.st.session_state["estop"] = False
    proposal = ol.propose(None)
    pa.st.session_state["estop"] = True
    pa._offer_layout(L, "정리해 줘", proposal)
    assert "pending" not in L
    assert any("못 지났어요" in t for t in _say(L))


def test_tidy_on_block_world_is_unavailable(auto):
    pa, _L, _ctx = auto
    status, ms, obs = pa._run_skill(STEP, "color_blocks")
    assert status == "UNAVAILABLE" and obs == {}
