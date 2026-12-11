"""가짜 소마 작업대 · 놓인 모양으로 다음 조각 (#16). 로봇 · 카메라 없음."""

from __future__ import annotations

import pytest

from app.core import soma
from app.skills.grasp import SHAPES
from app.vision.sim_world import SimTable


# ---------------- 놓인 모양으로 다음 조각 ----------------
def test_empty_cube_recommends_a_piece():
    pick, cand = soma.recommend({})
    assert pick in SHAPES and cand[pick] == max(cand.values())


def test_counts_only_solutions_matching_the_real_cells():
    sol = soma.solutions()[0]
    first = next(
        p for p in sorted(sol) if soma.supported(sol[p], frozenset())
    )  # 바로 놓을 수 있는 조각
    placed = {first: sol[first]}
    assert all(s[first] == sol[first] for s in soma.matching(placed))
    cand = soma.next_from_cells(placed)
    assert first not in cand and cand


def test_wrong_placement_is_stuck():
    T = SimTable(seed=1)
    assert T.human_place("soma_l", "wrong") is None
    assert soma.matching(T.assembly()) == []
    assert soma.recommend(T.assembly()) == (None, {})


def test_prefers_other_arm_than_last():
    T = SimTable(seed=2)
    arm = {p: T.piece_arm(p) for p in SHAPES}
    pick, cand = soma.recommend({}, arm, last="soma_z")  # soma_z 는 팔 1 쪽
    if any(arm[p] != arm["soma_z"] for p in cand):
        assert arm[pick] != arm["soma_z"]


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_following_recommendations_finishes_the_cube(seed):
    """추천대로 건네고 사람이 맞게 놓으면 7조각 모두 놓인다 (막히지 않음)."""
    T = SimTable(seed=seed)
    last = None
    for _ in range(7):
        pick, _cand = soma.recommend(T.assembly(), {p: T.piece_arm(p) for p in SHAPES}, last)
        assert pick is not None
        assert T.hand_over(pick) is None  # 그 팔 쪽 전달 칸으로
        assert T.human_place(pick, "follow") is None
        last = pick
    assert len(T.assembly()) == 7
    assert len(soma.matching(T.assembly())) == 1


# ---------------- 가짜 작업대 ----------------
def test_world_state_shape():
    ws = SimTable().world_state()
    assert ws["valid"] and len(ws["objects"]) == 7
    assert {s["zone"] for s in ws["slots"].values()} == {"storage", "handover"}
    assert ws["slots"]["S1"]["occupied_by"] == "soma_z"


def test_robot_move_rules():
    T = SimTable()
    assert "이미" in T.robot_pick_place("soma_z", "S2")
    assert "다른 팔" in T.robot_pick_place("soma_z", "H2")
    assert T.robot_pick_place("soma_z", "H1") is None and T.where["soma_z"] == "H1"
    T.human_place("soma_z")
    assert "칸에 없어" in T.robot_pick_place("soma_z", "S1")
    ws = T.world_state()
    z = next(o for o in ws["objects"] if o["id"] == "soma_z")
    assert z["slot_id"] is None  # 큐브에 놓인 조각은 칸 밖 물건


def test_taking_a_piece_out_of_the_cube_takes_the_ones_above():
    T = SimTable(seed=3)
    order = []
    for _ in range(3):
        p, _ = soma.recommend(T.assembly())
        T.human_place(p)
        order.append(p)
    T.human_put(order[1], "H1")
    assert list(T.assembly()) == [order[0]]
    assert T.where[order[1]] == "H1" and T.where[order[2]] is None


def test_from_world_uses_slots_of_the_photo():
    ws = SimTable().world_state()
    for o in ws["objects"]:
        o["id"] = o["cls"] + "_0"  # 사진 World State 는 soma_z_0 같은 ID
    ws["objects"][0]["slot_id"] = None  # 하나는 칸 밖
    T = SimTable.from_world(ws)
    first = ws["objects"][0]["cls"]
    assert T.where[first] is None
    assert sum(1 for w in T.where.values() if w) == 6
