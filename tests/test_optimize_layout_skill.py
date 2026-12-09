"""정리 Skill 과 한방 연결 (#16): 계산 → 검사 → 묻기 → 응 직전 다시 검사. 팔은 안 움직인다."""

from __future__ import annotations

import types

import pytest

from app.core import layout as lo
from app.skills import optimize_layout as ol
from app.skills.grasp import SHAPES

STEP = {"skill": "optimize_layout", "args": {"object_id": None, "slot_id": None}}
HANDOVER = {"H1": ((60.0, 130.0, 0.0), "follower_1"), "H2": ((520.0, 130.0, 0.0), "follower_2")}


def _pose(s, centers) -> list[float]:
    """조각이 있는 자리 (mm).

    칸 ID → 칸 가운데, (x, y) → 칸 밖 그 자리,
    None → 칸 밖 (300, 200) — 팔이 닿지 않는 곳.
    """
    if isinstance(s, tuple):
        return [float(s[0]), float(s[1]), 0.0]
    return list(centers[s]) if s else [300.0, 200.0, 0.0]


def _world(layout: dict, calibrated=("follower_1", "follower_2"), held=None):
    """interfaces.md 1장 모양 World State (소마 수납칸 7 + 전달 칸 2).

    layout: 조각 → 칸 ID · (x, y) (칸 밖, 그 자리) · None (칸 밖, 팔이 닿지 않는 곳).
    """
    slots, _ctx = lo.soma_context()
    centers = {s.id: s.center_mm for s in slots} | {h: c for h, (c, _a) in HANDOVER.items()}
    zones = {s.id: "storage" for s in slots} | {h: "handover" for h in HANDOVER}
    objs = [
        {
            "id": c,
            "cls": c,
            "confidence": 0.9,
            "pose_mm": _pose(s, centers),
            "yaw_deg": 0.0,
            "slot_id": s if isinstance(s, str) else None,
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
# L 이 왼쪽 전달 칸(H1)에 있음 → 로봇이 사람에게 준 조각이라
# 정리하지 않음 (decisions.md 9-2 #8)
L_ON_H1 = dict(NOW, soma_l="H1")
# 사람이 다 쓴 L 을 S2 앞, 팔 1 이 닿는 곳(checked_area_mm)에 둠
# → 팔 1 이 S2 로 (D-01 · D-02)
L_LOOSE = dict(NOW, soma_l=(200.0, 330.0))
# 먼저 묻기는 전달 칸에 조각이 있을 때만 묻는다 (app/ui · brain, 여기서 안 고침)
# → Z 는 H1 (정리 안 함), L 은 팔 1 범위 안 칸 밖 (정리함)
NUDGE = dict(L_LOOSE, soma_z="H1")
NUDGE_B = dict(NUDGE, soma_b=(150.0, 300.0))  # 위와 다른 작업대 (B 도 칸 밖)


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


@pytest.mark.parametrize("h", ["H1", "H2"])
def test_piece_on_handover_slot_is_not_tidied(h):
    """전달 칸은 로봇이 사람에게 주기만 하는 칸 → 정리 대상 아님 (9-2 #8)."""
    p = ol.propose(_world(dict(NOW, soma_l=h)))
    assert p["steps"] == [] and p["moves"] == 0
    assert p["skip_reasons"] == {"soma_l": "전달 칸(사람에게 준 조각)"}
    assert "soma_l: 전달 칸(사람에게 준 조각)" in p["message"]


def test_loose_piece_in_arm_area_is_tidied():
    """팔 1 범위 안 칸 밖 L → 팔 1 쪽 빈칸 S2 로 (D-01 · D-02)."""
    p = ol.propose(_world(L_LOOSE))
    assert p["steps"] == [{"skill": "pick_place", "object_id": "soma_l", "slot_id": "S2"}]
    assert p["skipped"] == [] and "옮길까요" in p["message"]


@pytest.fixture
def both_arms_pick_loose(monkeypatch):
    """팔 2 도 칸 밖 조각을 집는다고 가정 (실물 확인 뒤를 흉내). 배치 규칙만 볼 때 쓴다."""
    monkeypatch.setattr(ol, "_loose_pickers", lambda: {"follower_1", "follower_2"})


ARM2_ONLY_SLOTS = "닿는 팔(follower_2)은 확인한 칸에서만 집음 (칸 밖 집기는 실물 확인 전)"


def test_loose_pieces_go_to_the_side_of_the_arm_whose_area_they_are_in(both_arms_pick_loose):
    """팔마다 자기 범위의 조각을 자기 쪽 칸에 (팔 2: P → S4, 팔 1: L → S2).

    팔 2 가 칸 밖 조각을 집는다고 가정했을 때의 배치 규칙 (지금 실제 설정은 아래 테스트).
    """
    p = ol.propose(_world(dict(L_LOOSE, soma_p=(430.0, 330.0))))
    assert sorted((s["object_id"], s["slot_id"]) for s in p["steps"]) == [
        ("soma_l", "S2"),
        ("soma_p", "S4"),
    ]


def test_arm2_loose_piece_goes_to_arm2_side_since_12_09():
    """12/09 부터 팔 2 도 팔 1 처럼 확인 범위 안이면 칸 밖 조각을 집는다 (칸별 값 없음)."""
    assert ol._loose_pickers() == {"follower_1", "follower_2"}
    p = ol.propose(_world(dict(L_LOOSE, soma_p=(430.0, 330.0))))
    assert sorted((s["object_id"], s["slot_id"]) for s in p["steps"]) == [
        ("soma_l", "S2"),
        ("soma_p", "S4"),
    ]
    assert not p.get("skip_reasons")


def test_arm_bound_to_slot_grips_skips_loose_piece(monkeypatch):
    """[Codex F1] 칸별 확인 값(slot_grips)에 묶인 팔은 칸 밖 조각을 반드시 못 집는다 → 정리 대상에서
    빼고 이유를 알림 (12/08 까지의 팔 2 설정)."""
    from dataclasses import replace

    from app.skills import pick_place as pk

    bound = replace(pk.DEFAULT_SETUPS["follower_2"], slot_grips=pk.FOLLOWER_2_GRIPS)
    monkeypatch.setitem(pk.DEFAULT_SETUPS, "follower_2", bound)
    p = ol.propose(_world(dict(L_LOOSE, soma_p=(430.0, 330.0))))
    assert p["steps"] == [{"skill": "pick_place", "object_id": "soma_l", "slot_id": "S2"}]
    assert p["skip_reasons"] == {"soma_p": ARM2_ONLY_SLOTS}
    assert f"soma_p: {ARM2_ONLY_SLOTS}" in p["message"]


def test_loose_piece_never_goes_to_the_other_arms_slot(both_arms_pick_loose):
    """팔 2 범위의 Z 는 빈 팔 1 칸(S1)에 넣지 않는다 (한 팔로 옮김) → 이유를 알림."""
    p = ol.propose(_world(dict(NOW, soma_z=(430.0, 330.0))))
    assert p["steps"] == []
    assert "follower_2" in p["message"] and "모자라요" in p["message"]


def test_loose_piece_of_unusable_arm_is_skipped_and_other_arm_still_tidies(both_arms_pick_loose):
    """[Codex F3] 팔 1 미보정: 팔 1 범위의 L 은 이유와 함께 빼고, 팔 2 범위의 V 는 그대로 정리.

    예전에는 L → S2 가 제안에 들어가 Gate 가 제안 전체를 거절했다 (V 도 함께 막힘).
    """
    from app.ui import logic as lg
    from app.ui import slots as sl

    ws = _world(dict(L_LOOSE, soma_v=(430.0, 330.0)), calibrated=("follower_2",))
    p = ol.propose(ws)
    assert p["steps"] == [{"skill": "pick_place", "object_id": "soma_v", "slot_id": "S5"}]
    assert p["skip_reasons"] == {"soma_l": "닿는 팔(follower_1)을 지금 쓸 수 없음"}
    plan = {
        "decision": "act",
        "steps": [{"skill": s["skill"], "args": s} for s in p["steps"]],
        "question": None,
    }
    g = lg.core_gate("정리해 줘", plan, ws, ["pick_place"], sl.soma_reach())
    assert g["v"] == "OK", g


def test_unusable_arm_skip_applies_with_real_settings_too():
    """실제 설정(팔 2 는 칸 밖 집기 미확인)에서 팔 1 미보정 → L 을 빼고 옮길 것 없음."""
    p = ol.propose(_world(L_LOOSE, calibrated=("follower_2",)))
    assert p["steps"] == []
    assert p["skip_reasons"] == {"soma_l": "닿는 팔(follower_1)을 지금 쓸 수 없음"}


START_1204 = [-32.0, 29.2, -16.3, 86.5, -36.3, 39.7]  # 12/04 실물 팔 1 시작 관절 (확인 범위 안)


def _planner(arm_id: str, start):
    """실제 pick_place 계획기 + 실제 IK + 가짜 팔 (계획만, 팔은 움직이지 않음)."""
    from app.hw.mock_robot import MockJointArm
    from app.skills import pick_place as pk

    return pk.PickPlaceSkill(
        {arm_id: MockJointArm(start)},
        {arm_id: pk.DEFAULT_SETUPS[arm_id]},
        danger=lambda _a: lambda: "",
        posture=pk.canonical_posture,
        allow_unverified=True,
    )


def _on_mat(ws: dict, oid: str) -> None:
    """조각이 바닥에 누운 높이 (pose_mm z = 높이 절반 12.5mm, pick_place 자세 확인용)."""
    next(o for o in ws["objects"] if o["id"] == oid)["pose_mm"][2] = 12.5


def _real_heights(ws: dict) -> None:
    """모든 조각을 기본 자세(grasp.SHAPES) 높이로 (pose_mm z = 층 수 × 12.5mm).

    pick_place 는 옆 조각의 칸 모양을 자세로 안다 (#16 부딪힘 검사). 높이가 자세와 다르면
    자세를 모르는 것으로 보고 넉넉한 네모로 막는다 — 실제 작업대처럼 높이를 맞춘다.
    """
    from app.skills.grasp import SHAPES

    for o in ws["objects"]:
        cells = SHAPES[o["cls"]]
        o["pose_mm"][2] = 12.5 * (1 + max(c[2] for c in cells))


@pytest.mark.slow
def test_proposal_matches_real_pick_place_planner_for_both_arms():
    """[Codex F1] 제안과 실제 집기 계획이 맞는다 (실제 계획기 · IK · 가짜 팔, 로봇 안 움직임).

    - 팔 1 범위의 칸 밖 L → 제안에 들어가고, 실제 계획기도 그 단계를 계획한다.
    - 팔 2 범위의 칸 밖 V → 12/09 부터 제안에 들어간다. 다만 제안한 칸 S5 는 팔 2 확인 범위
      (x 380~480 · y 280~375) 가 칸을 가로질러, V 를 놓으면 조각 가운데가 범위 밖이라 실제
      계획기는 OUT_OF_REACH 로 거절한다 (알려진 차이 — 실행 전 계획 단계에서 막혀 팔은 안 움직임).
    """
    from app.core.types import PlanStep, WorldState
    from app.skills import ik

    ws = _world(dict(NOW, soma_l=(175.0, 325.0), soma_v=(430.0, 330.0)))
    _on_mat(ws, "soma_l")
    _on_mat(ws, "soma_v")
    _real_heights(ws)  # 옆 조각 칸 모양을 알게 (#16 부딪힘 검사)
    p = ol.propose(ws)
    dest = {s["object_id"]: s["slot_id"] for s in p["steps"]}
    assert dest["soma_l"] == "S2" and set(dest) == {"soma_l", "soma_v"}
    assert not p.get("skip_reasons")
    w = WorldState.from_dict(ws)
    objs = {o.id: o for o in w.objects}

    step = PlanStep("pick_place", "soma_l", "S2")
    choice, why = _planner("follower_1", START_1204).choose(step, w, objs["soma_l"])
    assert choice is not None, why
    assert (choice.arm_id, choice.dest.id) == ("follower_1", "S2")

    q = ik.mat_to_joints("follower_2", 435.0, 320.0, 70.0, 0.0)
    assert q is not None
    arm2 = _planner("follower_2", [*q.q_deg, 90.0])
    step = PlanStep("pick_place", "soma_v", dest["soma_v"])
    choice, why = arm2.choose(step, w, objs["soma_v"])
    assert dest["soma_v"] == "S5"
    assert choice is None and why["code"] == "OUT_OF_REACH", (choice, why)
    assert all("확인한 범위 밖" in r for r in why["reasons"]), why


def test_pieces_outside_or_held_are_skipped_and_named():
    """팔이 닿지 않는 칸 밖 · 팔이 쥔 조각은 빼고 알림 (Gate 7번 거절, 수정 필요 4번)."""
    world = _world(dict(NOW, soma_l=None, soma_t=None), held={"follower_2": "soma_t"})
    p = ol.propose(world)
    assert set(p["skipped"]) == {"soma_l", "soma_t"}
    assert all(s["object_id"] not in ("soma_l", "soma_t") for s in p["steps"])
    assert "soma_l" in p["message"] and "soma_t" in p["message"]


def test_slot_taken_by_other_object_is_not_a_target():
    world = _world(L_LOOSE)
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


@pytest.mark.parametrize(
    ("xy", "calibrated", "verdict"),
    [
        ((200.0, 330.0), ("follower_1", "follower_2"), "OK"),  # 팔 1 범위 안
        ((300.0, 200.0), ("follower_1", "follower_2"), "REJECT"),  # 어느 범위에도 없음
        ((430.0, 330.0), ("follower_1", "follower_2"), "REJECT"),  # 팔 2 범위
        ((200.0, 330.0), ("follower_2",), "REJECT"),  # 범위의 팔이 미보정
    ],
)
def test_core_gate_loose_piece_needs_checked_area(xy, calibrated, verdict):
    """칸 밖 조각 → S2: 놓인 자리가 checked_area_mm 안이고 그 팔이 S2 에 닿아야 OK."""
    from app.ui import logic as lg
    from app.ui import slots as sl

    plan = {
        "decision": "act",
        "steps": [{"skill": "pick_place", "args": {"object_id": "soma_l", "slot_id": "S2"}}],
        "question": None,
    }
    ws = _world(dict(NOW, soma_l=xy), calibrated=calibrated)
    g = lg.core_gate("L 조각 S2 에 넣어 줘", plan, ws, ["pick_place"], sl.soma_reach())
    assert g["v"] == verdict, g
    if verdict == "REJECT":
        assert g["code"] == "OUT_OF_REACH"


def test_core_gate_says_where_the_far_piece_is():
    from app.ui import logic as lg
    from app.ui import slots as sl

    plan = {
        "decision": "act",
        "steps": [{"skill": "pick_place", "args": {"object_id": "soma_l", "slot_id": "S2"}}],
        "question": None,
    }
    ws = _world(dict(NOW, soma_l=None))
    g = lg.core_gate("L 조각 S2 에 넣어 줘", plan, ws, ["pick_place"], sl.soma_reach())
    assert g["code"] == "OUT_OF_REACH" and "팔이 닿지 않는 곳" in g["msg"]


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
    ss["world_state"] = _world(L_LOOSE)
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
    """'응' → 같은 상태면 다시 검사를 지나고 pick_place 계획이 실행 길로 넘어간다.

    실행 길 자체(지금 _run_skill, #181 뒤 registry)는 여기서 보지 않는다 — 두 PR 어느 순서로
    병합돼도 이 테스트가 그대로 맞게.
    """
    pa, L, ss = auto
    ss["world_state"] = _world(L_LOOSE)
    _tidy(pa, L)
    p = L.pop("pending")
    assert pa._layout_ready(L, p, asked=1) is True
    texts = _say(L)
    assert sum(t.startswith("안전 검사(정리 제안): OK") for t in texts) == 2  # 제안 때 · '응' 직전
    assert [s["skill"] for s in p["plan"]["steps"]] == ["pick_place"]


def test_yes_after_table_changed_reoffers_instead_of_moving(auto):
    """기다리는 사이 사람이 L 을 직접 S2 에 넣음 → 옮기지 않고 새 제안(옮길 것 없음)."""
    pa, L, ss = auto
    ss["world_state"] = _world(L_LOOSE)
    _tidy(pa, L)
    ss["world_state"] = _world(NOW)
    pa._execute(L, asked=1)
    texts = _say(L)
    assert any("다시 만들었어요" in t for t in texts)
    assert not any("pick_place" in t for t in texts)
    assert "pending" not in L


def test_yes_during_estop_is_rejected(auto):
    pa, L, ss = auto
    ss["world_state"] = _world(L_LOOSE)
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
    status, _ms, obs = pa._layout_skill("color_blocks")
    assert status == "UNAVAILABLE" and obs == {}


def test_layout_does_not_go_through_motion_skill_path(auto, monkeypatch):
    """정리 계산은 팔을 움직이는 Skill 실행 길(_run_skill, #180 registry)을 타지 않는다."""
    pa, L, ss = auto
    called = []
    # 지금 main 의 실행 길(_run_skill)과 #181 의 실행 길(_start_skills) 둘 다 막아 둔다
    monkeypatch.setattr(pa, "_run_skill", lambda *a: called.append(a), raising=False)
    monkeypatch.setattr(pa, "_start_skills", lambda *a: called.append(a), raising=False)
    ss["world_state"] = _world(L_LOOSE)
    _tidy(pa, L)
    assert called == []  # 계산 · 제안만
    assert L["pending"]["check"] is False  # 실행 직전 다시 검사도 물건 이름 검사 없이 (#180)


# ---------------- Codex 3차 검증 ----------------


def test_one_arm_side_full_is_explained_not_crashed():
    """팔 1 쪽(S1~S3) 이 꽉 찬데 V 를 팔 1 범위에 둠 → 조각 4개 > 칸 3개 → 이유를 알림."""
    p = ol.propose(_world(dict(NOW, soma_v=(175.0, 320.0))))
    assert p["steps"] == [] and "follower_1" in p["message"] and "모자라요" in p["message"]
    assert "수납칸은 3개(S1, S2, S3)인데 그쪽 조각이 4개" in p["message"]
    # 그쪽 칸이 모두 조각 → 비워 달라가 아니라 다른 팔 쪽으로 옮기라고 (Codex 4차 B)
    assert "조각 1개를 손으로 다른 팔 쪽 칸(S4, S5, S6, S7)에" in p["message"]
    assert "비워" not in p["message"]


def test_arm_side_blocked_by_other_object_names_that_slot():
    """컵이 S1 을 막고 Z 는 팔 1 범위 칸 밖 → 조각 3개에 칸 2개 → S1 을 비워 달라고."""
    world = _world(dict(NOW, soma_z=(175.0, 320.0), soma_a=None))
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
    ss["world_state"] = _world(L_LOOSE)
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


def _shown(L, ss):
    """질문이 지난번 화면(1회차)에 떴고 지금은 2회차 — 사람이 보고 한 대답."""
    L["pending"]["shown_run"] = 1
    ss["live_run"] = 2


def _no_pipeline(*a, **k):
    raise AssertionError("대답을 새 명령으로 계획기에 넘김")


@pytest.mark.parametrize("said", ["응", "응.", "네", " 그래 ", "옮겨 줘"])
def test_spoken_yes_runs_the_waiting_offer(auto, monkeypatch, said):
    """제안을 기다리는 중 마이크 · 키보드로 '응' → 버튼과 같은 길 (재계산 · 검사 뒤 실행)."""
    pa, L, ss = auto
    ss["world_state"] = _world(L_LOOSE)
    _tidy(pa, L)
    _shown(L, ss)
    monkeypatch.setattr(pa.pt, "run_pipeline", _no_pipeline)
    pa._handle_utterance(L, said, None, "CPU")
    assert "pending" not in L
    assert '사람: "응"' in _say(L)
    assert not any("취소했어요" in t for t in _say(L))
    assert any(t.startswith("안전 검사(정리 제안): OK") for t in _say(L)[-6:])  # 재검사함


@pytest.mark.parametrize("said", ["아니", "아니요.", "하지 마", "취소"])
def test_spoken_no_cancels_without_new_command(auto, monkeypatch, said):
    pa, L, ss = auto
    ss["world_state"] = _world(L_LOOSE)
    _tidy(pa, L)
    _shown(L, ss)
    monkeypatch.setattr(pa.pt, "run_pipeline", _no_pipeline)
    pa._handle_utterance(L, said, None, "CPU")
    assert "pending" not in L
    assert L["events"][-1]["res"] == "CANCEL" and L["events"][-1]["asked"] == 1
    assert "안 할게요" in _say(L)[-1]


@pytest.mark.parametrize("said", ["응 그리고 Z 줘", "아니 L 줘", "어", "어…", "좋아?", "응?"])
def test_reply_with_more_words_is_a_new_command(said):
    from app.ui import pages_auto as pa

    """다른 말이 붙음 · 머뭇거림('어') · 질문형('좋아?')은 대답이 아니다 (Codex 5차)."""
    assert pa.reply_kind(said) is None
    assert pa.reply_kind("응") == "yes" and pa.reply_kind("아니야!") == "no"
    assert pa.reply_kind("좋아") == "yes"


@pytest.mark.parametrize("said", ["응", "아니"])
def test_reply_before_the_question_was_shown_is_not_taken(auto, monkeypatch, said):
    """질문이 화면에 뜨기 전에 한 '응'(먼저 묻기와 겹침)은 승낙 · 취소로 받지 않는다."""
    pa, L, ss = auto
    ss["world_state"] = _world(L_LOOSE)
    _tidy(pa, L)
    ss["live_run"] = 5
    L["pending"]["shown_run"] = 5  # 이번 회차에 처음 뜸 → 사람이 보기 전
    monkeypatch.setattr(pa.pt, "run_pipeline", _no_pipeline)
    pa._handle_utterance(L, said, None, "CPU")
    assert "pending" in L  # 제안은 그대로, 실행도 취소도 안 함
    assert "질문을 보고 다시 대답해 주세요" in _say(L)[-1]
    del L["pending"]["shown_run"]  # 아직 한 번도 안 그려짐 → 마찬가지
    pa._handle_utterance(L, said, None, "CPU")
    assert "pending" in L


@pytest.mark.parametrize("said", ["응", "아니"])
def test_mic_reply_started_before_the_question_is_not_taken(auto, monkeypatch, said):
    """질문이 뜨기 전에 누르기 시작한 녹음이 뜬 뒤에 끝나 들어와도 대답으로 받지 않는다 (6차 1)."""
    pa, L, ss = auto
    ss["world_state"] = _world(L_LOOSE)
    _tidy(pa, L)
    _shown(L, ss)
    L["pending"]["shown_t"] = 100.0
    monkeypatch.setattr(pa.pt, "run_pipeline", _no_pipeline)
    pa._handle_utterance(L, said, 300, "CPU", mic=True, mic_start=97.0)  # 3초 먼저 시작
    assert "pending" in L
    assert "질문을 보고 다시 대답해 주세요" in _say(L)[-1]
    pa._handle_utterance(L, said, 300, "CPU", mic=True, mic_start=None)  # 길이 모름 → 안전하게 거절
    assert "pending" in L
    del L["pending"]["shown_t"]  # 뜬 시각 모름 → 거절
    pa._handle_utterance(L, said, 300, "CPU", mic=True, mic_start=101.0)
    assert "pending" in L


def test_mic_reply_started_after_the_question_is_taken(auto, monkeypatch):
    pa, L, ss = auto
    ss["world_state"] = _world(L_LOOSE)
    _tidy(pa, L)
    _shown(L, ss)
    L["pending"]["shown_t"] = 100.0
    monkeypatch.setattr(pa.pt, "run_pipeline", _no_pipeline)
    pa._handle_utterance(L, "아니", 300, "CPU", mic=True, mic_start=102.0)
    assert "pending" not in L
    assert L["events"][-1]["res"] == "CANCEL"


def test_wav_seconds_reads_length_or_none():
    import io
    import wave

    from app.ui import pages_auto as pa

    buf = io.BytesIO()
    with wave.open(buf, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(16000)
        f.writeframes(bytes(48000))
    assert pa._wav_seconds(buf.getvalue()) == pytest.approx(1.5)
    assert pa._wav_seconds(b"not a wav") is None


# ---------------- 먼저 말 걸기 (능동 정리 제안) ----------------


def _quiet(L, now=100.0):
    L["t_active"] = now - 60.0  # 1분 동안 조용함
    return now


def _nudge_n(pa, L, ws, n=3, **kw):
    """눈이 n 번 돌 때 (작업대 그대로). 마지막 결과."""
    args = {"world_name": "soma", "busy": False, "estop": False, "now": 100.0} | kw
    out = None
    for _ in range(n):
        L["_ts"] = L.get("_ts", 0) + 1  # 새 카메라 판단
        out = pa.nudge_proposal(L, ws and dict(ws, timestamp=float(L["_ts"])), **args)
    return out


def test_robot_offers_tidy_first_when_table_is_quiet(auto, monkeypatch):
    """조용하고 작업대가 그대로인데 옮길 조각 → 먼저 '정리할까요?' (검사 뒤 묻기).

    전달 칸의 Z 는 정리하지 않고, 팔 1 범위의 칸 밖 L 만 옮긴다.
    """
    pa, L, ss = auto
    _quiet(L)
    ws = _world(NUDGE)
    assert _nudge_n(pa, L, ws, n=2) is None  # 아직 바뀌는 중일 수 있음 (3번 연속이어야)
    prop = _nudge_n(pa, L, ws, n=1)
    assert prop["steps"] == [{"skill": "pick_place", "object_id": "soma_l", "slot_id": "S2"}]
    assert prop["skip_reasons"] == {"soma_z": "전달 칸(사람에게 준 조각)"}
    assert "옮길까요" in prop["message"]
    # 화면 연결: 안전 검사 → 묻기 (자동 모드여도)
    L.pop("nudge_seen"), L.pop("nudge_judged"), L.pop("nudge_t")
    monkeypatch.setattr(pa.dv, "busy", lambda: False)
    for t in (1.0, 2.0):
        ss["world_state"] = dict(ws, timestamp=t)
        assert pa._maybe_nudge(L) is False
    assert pa._maybe_nudge(L) is False  # 같은 카메라 판단을 또 읽음 → 세지 않음
    ss["world_state"] = dict(ws, timestamp=3.0)
    assert pa._maybe_nudge(L) is True
    assert L["pending"]["layout"]["steps"] and "옮길까요" in L["pending"]["prompt"]


def test_tidy_table_is_left_alone(auto):
    """지금 배치가 가장 좋으면 묻지 않는다."""
    pa, L, _ss = auto
    _quiet(L)
    assert _nudge_n(pa, L, _world(NOW), n=5) is None


def test_piece_on_handover_alone_does_not_start_a_nudge(auto):
    """전달 칸 조각만 있으면 옮길 것이 없으니 묻지 않는다 (9-2 #8)."""
    pa, L, _ss = auto
    _quiet(L)
    assert _nudge_n(pa, L, _world(L_ON_H1), n=5) is None


def test_loose_piece_with_empty_handover_is_tidied_on_request_but_not_nudged(auto):
    """[Codex F4] 전달 칸이 비었고 팔 1 범위에 칸 밖 L 만 있음.

    - "정리해 줘" 하면 정리 제안이 나온다 (이번 목표: 팔이 닿는 곳의 조각 전부).
    - 먼저 묻기 조건(전달 칸에 조각이 남았을 때만)은 app/ui · brain.py 몫이라 이번에 바꾸지 않았다
      → 먼저 묻지는 않는다. 조건을 넓힐지는 따로 정한다 (지금 동작을 고정해 둠).
    """
    pa, L, _ss = auto
    assert ol.propose(_world(L_LOOSE))["steps"] == [
        {"skill": "pick_place", "object_id": "soma_l", "slot_id": "S2"}
    ]
    _quiet(L)
    assert _nudge_n(pa, L, _world(L_LOOSE), n=5) is None


@pytest.mark.parametrize(
    "why",
    ["busy", "estop", "human", "hand", "recent", "pending", "block_world", "no_state"],
)
def test_robot_does_not_nudge_while_people_or_arm_are_busy(auto, why):
    pa, L, _ss = auto
    _quiet(L)
    ws = _world(NUDGE)
    kw: dict = {}
    if why == "busy":
        kw["busy"] = True
    elif why == "estop":
        kw["estop"] = True
    elif why == "human":
        ws["safety"]["human_in_zone"] = True
    elif why == "hand":
        ws["hands"] = [{"id": "h0"}]
    elif why == "recent":
        L["t_active"] = 95.0  # 5초 전에 말함
    elif why == "pending":
        L["pending"] = {"text": "x"}
    elif why == "block_world":
        kw["world_name"] = "color_blocks"
    elif why == "no_state":
        ws = None
    assert _nudge_n(pa, L, ws, n=5, **kw) is None


def test_after_no_the_robot_does_not_nag_for_the_same_table(auto):
    """'아니' 하면 같은 작업대로는 다시 조르지 않고, 작업대가 바뀌면 다시 판단한다."""
    pa, L, _ss = auto
    _quiet(L)
    assert _nudge_n(pa, L, _world(NUDGE)) is not None
    assert _nudge_n(pa, L, _world(NUDGE), n=10, now=500.0) is None  # 같은 상태
    assert _nudge_n(pa, L, _world(NUDGE_B), now=500.0) is not None  # 바뀐 상태 → 다시 판단
    # A → B → A: 거절했던 A 로 돌아와도 다시 조르지 않음 (세션 동안 기억)
    assert _nudge_n(pa, L, _world(NUDGE), n=5, now=900.0) is None


def test_people_moving_pieces_resets_the_wait(auto):
    """사람 손이 보이면 세던 것을 처음부터 — 사람이 만지는 중에는 끼어들지 않는다."""
    pa, L, _ss = auto
    _quiet(L)
    ws = _world(NUDGE)
    assert _nudge_n(pa, L, ws, n=2) is None
    hand = dict(ws, hands=[{"id": "h0"}])
    assert _nudge_n(pa, L, hand, n=1) is None
    assert _nudge_n(pa, L, ws, n=2) is None  # 손 사라진 뒤 다시 3번 세야
    assert _nudge_n(pa, L, ws, n=1) is not None


def test_nudges_are_spaced_apart(auto):
    """먼저 물은 뒤 60초 안에는 작업대가 바뀌어도 또 묻지 않는다."""
    pa, L, _ss = auto
    _quiet(L)
    assert _nudge_n(pa, L, _world(NUDGE)) is not None
    other = _world(NUDGE_B)
    assert _nudge_n(pa, L, other, now=130.0) is None
    assert _nudge_n(pa, L, other, now=170.0) is not None


@pytest.mark.parametrize("why", ["robot_estop", "invalid"])
def test_robot_estop_or_bad_view_stops_and_resets_the_count(auto, why):
    pa, L, _ss = auto
    _quiet(L)
    ws = _world(NUDGE)
    assert _nudge_n(pa, L, ws, n=2) is None
    bad = _world(NUDGE)
    if why == "robot_estop":
        bad["robots"]["follower_2"]["state"] = "ESTOP"
    else:
        bad["valid"] = False
    assert _nudge_n(pa, L, bad, n=3) is None
    assert _nudge_n(pa, L, ws, n=2) is None  # 처음부터 다시 3번
    assert _nudge_n(pa, L, ws, n=1) is not None


def test_unsure_piece_is_left_out_and_its_slot_kept(auto):
    """Gate 기준(0.6)보다 덜 확실한 조각은 이번 정리에서 빼고 그 칸은 찬 칸으로 둔다."""
    ws = _world(L_LOOSE)
    next(o for o in ws["objects"] if o["id"] == "soma_l")["confidence"] = 0.55
    p = ol.propose(ws)
    assert "soma_l" in p["skipped"] and p["steps"] == []
    ws = _world(L_LOOSE)
    next(o for o in ws["objects"] if o["id"] == "soma_v")["confidence"] = 0.4  # S5 의 V
    p = ol.propose(ws)
    assert "soma_v" in p["skipped"]
    assert [s["object_id"] for s in p["steps"]] == ["soma_l"]
    assert "S5" not in p["assignment"].values()  # V 가 있던 칸은 찬 칸으로 둠


def test_both_reasons_when_slot_blocked_and_one_arm_overflows():
    """컵이 S7 을 막고 팔 1 쪽 조각 4개(S1~S3 + 칸 밖 V) → 두 이유를 함께."""
    ws = _world(dict(NOW, soma_v=(175.0, 320.0), soma_a="S5"))
    # 팔 1: Z L B + V(칸 밖) = 4 > 칸 3개, 팔 2: P(S4) A(S5) T(S6), S7 은 컵
    ws["slots"]["S7"]["occupied_by"] = "cup_0"
    p = ol.propose(ws)
    assert p["steps"] == []
    assert "다른 물건이 든 칸(S7)을 비워 주세요" in p["message"]
    assert "조각 1개를 손으로 다른 팔 쪽 칸" in p["message"]


def test_message_says_nearest_slot_and_distance():
    """안내는 거리 하나로: 'L 을 가까운 빈칸에, 팔이 옮기는 거리 약 N mm'."""
    p = ol.propose(_world(L_LOOSE))
    assert p["steps"] == [{"skill": "pick_place", "object_id": "soma_l", "slot_id": "S2"}]
    assert p["message"].startswith("가까운 빈칸으로 1번 옮길게요 (팔이 옮기는 거리 약 ")
    assert p["travel_mm"] > 0 and "옮길까요" in p["message"]


# ---------------- PR #175 리뷰: 팔이 닿는지 확인 안 한 전달 칸 ----------------


def test_checked_handover_slots_are_given_to_the_gate():
    """12/04 실물 확인 뒤: 팀 설정의 H1 · H2 는 Gate 의 '닿는 칸'에 들어간다."""
    from app.ui import slots as sl

    reach = sl.soma_reach()
    assert reach["H1"] == ["follower_1"] and reach["H2"] == ["follower_2"]


@pytest.fixture
def unchecked_handover(monkeypatch):
    """전달 칸에 checked: false 가 붙은 설정 (확인 전 상태를 흉내)."""
    from app.core import layout as lo

    load = lo.load_soma_slots

    def unchecked(*args, **kwargs):
        slots, arm_of, cfg = load(*args, **kwargs)
        for h in cfg["handover"].values():
            h["checked"] = False
        return slots, arm_of, cfg

    monkeypatch.setattr(lo, "load_soma_slots", unchecked)


def test_unchecked_handover_slots_are_not_given_to_the_gate(unchecked_handover):
    """설정의 checked: false 인 H1 · H2 는 Gate 의 '닿는 칸'에서 빠진다."""
    from app.ui import slots as sl

    reach = sl.soma_reach()
    assert "H1" not in reach and "H2" not in reach
    assert reach["S1"] == ["follower_1"] and reach["S5"] == ["follower_2"]


@pytest.mark.parametrize("obj", ["soma_l", "soma_v"])
def test_hand_over_is_rejected_until_handover_reach_is_checked(obj, unchecked_handover):
    """전달 칸에 팔이 닿는지 확인 전에는 건네기를 Gate 가 거절 (실제 팔이 못 갈 수 있음)."""
    from app.ui import logic as lg
    from app.ui import slots as sl

    plan = {
        "decision": "act",
        "steps": [{"skill": "hand_over", "args": {"object_id": obj, "slot_id": None}}],
        "question": None,
    }
    g = lg.core_gate("줘", plan, _world(NOW), ["hand_over"], sl.soma_reach())
    assert g["v"] == "REJECT" and g["code"] == "OUT_OF_REACH"


@pytest.fixture
def unchecked_s2(monkeypatch):
    """수납칸 S2 에 checked: false 가 붙은 설정 (팔이 닿는지 확인 전 상태를 흉내)."""
    load = lo.load_soma_slots

    def unchecked(*args, **kwargs):
        slots, arm_of, cfg = load(*args, **kwargs)
        cfg["storage"]["S2"]["checked"] = False
        return slots, arm_of, cfg

    monkeypatch.setattr(lo, "load_soma_slots", unchecked)


def test_robot_does_not_offer_or_talk_when_gate_rejects_the_offer(auto, monkeypatch, unchecked_s2):
    """먼저 묻기: 정리 제안(L → S2)이 Gate 에서 막히면 묻지도, 말하지도 않는다 (기록만)."""
    from app.ui import slots as sl

    pa, L, ss = auto
    ctx_fn = pa.pt.plan_context  # 부를 때마다 지금 World State 를 읽게
    monkeypatch.setattr(pa.pt, "plan_context", lambda: dict(ctx_fn(), reachable=sl.soma_reach()))
    monkeypatch.setattr(pa.dv, "busy", lambda: False)
    _quiet(L)
    ws = _world(NUDGE)
    for t in (1.0, 2.0, 3.0):
        ss["world_state"] = dict(ws, timestamp=t)
        assert pa._maybe_nudge(L) is False
    assert "pending" not in L
    assert not any(t.startswith("로봇 말:") for t in _say(L))
    assert any(t.startswith("안전 검사(정리 제안): REJECT") for t in _say(L))


@pytest.mark.parametrize(
    "conf, held, slot, why",
    [
        (0.3, None, "H1", "잘 안 보임"),
        (0.9, "soma_l", "H1", "팔이 쥐고 있음"),
        (0.9, None, None, "팔이 닿지 않는 곳에 있음"),
        (0.9, None, "H1", "전달 칸(사람에게 준 조각)"),
    ],
)
def test_all_pieces_skipped_tells_names_and_reasons(conf, held, slot, why):
    """보이는 조각을 모두 뺐으면 실패(ValueError) 대신 이름과 이유를 알린다 (Codex 6차 3)."""
    ws = _world({"soma_l": slot}, held={"follower_1": held} if held else None)
    ws["objects"][0]["confidence"] = conf
    p = ol.propose(ws)
    assert p["steps"] == [] and p["skipped"] == ["soma_l"]
    assert why in p["skip_reasons"]["soma_l"]
    assert "soma_l" in p["message"] and why in p["message"]
    r = ol.execute(STEP, ws)
    assert r.status == "HOLD"  # 실패가 아니라 알림


def test_skip_reason_shown_next_to_moves():
    ws = _world(dict(L_LOOSE, soma_v=None))  # V 는 팔이 닿지 않는 (300, 200)
    p = ol.propose(ws)
    assert p["skip_reasons"] == {"soma_v": "팔이 닿지 않는 곳에 있음"}
    assert "soma_v: 팔이 닿지 않는 곳에 있음" in p["message"] and "옮길까요" in p["message"]
