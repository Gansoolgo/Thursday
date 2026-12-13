# ruff: noqa: F811, F401  (test_assembly 의 fixture 를 가져다 쓴다)
"""조립 중 수납칸 밖 (로봇 쪽) 에 놓인 조각도 집는다 (결정 5-b). 팔은 가짜."""

import pytest
from test_assembly import Skills, flow, settle, two, world, ws
from test_brain_v2 import clock, hub

from app.core import grasp_config


def at(w, cls, x, y):
    """그 조각을 칸 밖 (x, y) 로 옮긴 World State."""
    for o in w["objects"]:
        if o["cls"] == cls:
            o.update(pose_mm=[x, y, 12.5], slot_id=None)
    return w


def start(two, w, above=230.0, **kw):
    sk = Skills()
    a = flow(two, sk, lambda: w, **kw)
    a.loose_above_y = above
    a.start()
    said = a.tick(True, set())
    return a, sk, said


@pytest.mark.parametrize(("x", "arm"), [(200.0, "follower_1"), (430.0, "follower_2")])
def test_a_loose_piece_is_picked_by_the_arm_on_its_side(two, x, arm):
    w = at(ws(("soma_p", None)), "soma_p", x, 320.0)
    a, sk, _ = start(two, w)
    assert sk.calls == [("pick", arm, "soma_p", [arm])]
    settle(a, two)
    assert a.holding[arm] == ("soma_p", "soma_p_0")
    assert arm not in a.held_from  # 되돌릴 칸이 없다
    assert a._back_problem(arm, "soma_p", w, set())


@pytest.mark.parametrize("y", [60.0, 180.0, 230.0])
def test_pieces_in_the_band_or_on_the_human_side_are_left_alone(two, y):
    _, sk, _ = start(two, at(ws(("soma_p", None)), "soma_p", 200.0, y))
    assert sk.calls == []


def test_turned_off_only_slots_are_used(two):
    _, sk, _ = start(two, at(ws(("soma_p", None)), "soma_p", 200.0, 320.0), above=None)
    assert sk.calls == []


def test_a_piece_in_a_handover_slot_is_not_loose(two):
    _, sk, _ = start(two, ws(("soma_p", "H1")))
    assert sk.calls == []


def test_the_one_in_a_slot_is_asked_first_over_a_loose_one_of_the_same_kind(two):
    w = ws(("soma_p", None), ("soma_p", "S2"))
    w["objects"][0].update(id="loose", pose_mm=[430.0, 320.0, 12.5])
    a, sk, _ = start(two, w)
    assert sk.calls == [] and "S2 칸 것을 집을까요?" in a.ask["prompt"]  # 둘로 보이면 묻는다 (결정 7)
    a.answer(a.take_ask()["piece"], True)
    a.tick(True, set())
    assert sk.calls == [("pick", "follower_1", "soma_p", ["follower_1"])]


def test_the_gate_refusal_is_told_and_the_next_piece_is_tried(two):
    """확인 범위 밖이면 Gate 가 막고, 그 팔의 다른 조각으로 넘어간다."""
    w = at(ws(("soma_l", None), ("soma_p", "S1")), "soma_l", 60.0, 400.0)
    gate = lambda oid, _ws: "범위 밖" if oid == "soma_l_0" else None  # noqa: E731
    _, sk, _ = start(two, w, gate=gate)
    assert sk.calls == [("pick", "follower_1", "soma_p", ["follower_1"])]


def test_an_old_slot_is_forgotten_when_picked_loose(two):
    sk = Skills()
    w = at(ws(("soma_p", None)), "soma_p", 200.0, 320.0)
    a = flow(two, sk, lambda: w)
    a.loose_above_y = 230.0
    a.start()
    a.pick_slot["soma_p"] = "S1"  # 앞서 S1 에서 집었던 기록
    a.tick(True, set())
    settle(a, two)
    assert a.holding and a.held_from == {}


def test_config():
    assert grasp_config.GraspConfig().pick_loose is True
    assert grasp_config.from_dict({"pick_loose": False}).pick_loose is False
    with pytest.raises(ValueError, match="pick_loose"):
        grasp_config.from_dict({"pick_loose": "no"})
