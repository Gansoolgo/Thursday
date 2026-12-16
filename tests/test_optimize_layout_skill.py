"""정리 Skill · 가드레일 (#16): 정리 제안 계산 → 검사. 팔은 안 움직인다."""

from __future__ import annotations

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
    assert p["message"] == "옮길 조각이 없어요."  # 뺀 까닭은 기록(skip_reasons)에만 — 말은 짧게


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
    assert "soma_p" not in p["message"]  # 코드 이름을 말하지 않는다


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
    - 팔 2 범위의 칸 밖 V → 12/09 부터 제안에 들어간다. 다만 실제 계획기는 집을 때 연 손가락이
      옆 조각 (P · B) 에 닿아 OUT_OF_REACH 로 거절한다 (12/14 범위를 넓히기 전에는 '확인한 범위
      밖' 이 이유였음). 제안 기능은 부딪힘을 보지 않는 알려진 차이 — 계획 단계에서 막혀 팔은 안
      움직임.
    """
    from app.core.types import PlanStep, WorldState
    from app.skills import ik

    # A · B 자리를 맞바꾼다: 12/11 A · B 모양을 실물에 맞게 바꾸기 전과 같은 장면이 되게.
    # 바꾸지 않으면 S3 의 B (솟은 칸이 S2 쪽) 위로 쥔 L 이 지나가 실제 계획기가 길을 거절한다.
    # 12/14 위치별 손끝 보정으로 쥔 L 이 옮기는 길에서 옆 조각에 약 5mm 더 가깝게 계산돼
    # (175, 325) 는 실제 계획기가 거절 → 길이 트인 (185, 320) 으로 옮김 (제안 기능은 부딪힘을 안 봄)
    ws = _world(dict(NOW, soma_a="S3", soma_b="S7", soma_l=(185.0, 320.0), soma_v=(430.0, 330.0)))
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
    # 12/14 확인 범위를 넓혀 S5 는 범위 안 — 이제는 집을 때 연 손가락이 옆 조각에 닿아 거절된다
    # (제안 기능은 부딪힘을 보지 않는 알려진 차이, 계획 단계에서 막혀 팔은 안 움직임)
    assert all("연 손가락이" in r for r in why["reasons"]), why


def test_pieces_outside_or_held_are_skipped_and_named():
    """팔이 닿지 않는 칸 밖 · 팔이 쥔 조각은 빼고 알림 (Gate 7번 거절, 수정 필요 4번)."""
    world = _world(dict(NOW, soma_l=None, soma_t=None), held={"follower_2": "soma_t"})
    p = ol.propose(world)
    assert set(p["skipped"]) == {"soma_l", "soma_t"}
    assert all(s["object_id"] not in ("soma_l", "soma_t") for s in p["steps"])
    assert "soma_" not in p["message"]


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
    assert g["code"] == "OUT_OF_REACH" and "팔이 안 닿는 곳" in g["msg"]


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


# ---------------- 정리 제안 계산 ----------------


def test_loose_piece_with_empty_handover_is_tidied_on_request():
    """[Codex F4] 전달 칸이 비었고 팔 1 범위에 칸 밖 L 만 있음.

    "정리해 줘" 하면 정리 제안이 나온다 (이번 목표: 팔이 닿는 곳의 조각 전부).
    """
    assert ol.propose(_world(L_LOOSE))["steps"] == [
        {"skill": "pick_place", "object_id": "soma_l", "slot_id": "S2"}
    ]


def test_unsure_piece_is_left_out_and_its_slot_kept():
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
    """안내는 짧게: '1개를 가까운 빈칸으로 옮길까요?' (거리는 travel_mm 기록에만, 12/14)."""
    p = ol.propose(_world(L_LOOSE))
    assert p["steps"] == [{"skill": "pick_place", "object_id": "soma_l", "slot_id": "S2"}]
    assert p["message"] == "1개를 가까운 빈칸으로 옮길까요?"
    assert p["travel_mm"] > 0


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
    assert "soma_" not in p["message"]  # 이름 · 까닭은 skip_reasons 에 (말은 짧게)
    r = ol.execute(STEP, ws)
    assert r.status == "HOLD"  # 실패가 아니라 알림


def test_skip_reason_shown_next_to_moves():
    ws = _world(dict(L_LOOSE, soma_v=None))  # V 는 팔이 닿지 않는 (300, 200)
    p = ol.propose(ws)
    assert p["skip_reasons"] == {"soma_v": "팔이 닿지 않는 곳에 있음"}
    assert "soma_v" not in p["message"] and "옮길까요" in p["message"]
