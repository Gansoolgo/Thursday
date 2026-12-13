# ruff: noqa: F811, F401
"""조립 중 같은 조각이 둘로 보이면 어느 것인지 묻는다 (결정 7). 팔은 움직이지 않는다."""

import time
from dataclasses import replace

from test_assembly import STORAGE, Skills, flow, two, ws
from test_brain_v2 import hub

from app.core import grasp_config

XY = {"S1": (135.0, 365.0), "S2": (185.0, 365.0), "H1": (60.0, 130.0)}


def many(*pieces):
    """(종류, 칸, 점수) — 같은 종류 여럿에 번호를 붙이고 칸마다 다른 자리에 둔다."""
    w = ws(*[(c, s) for c, s, _ in pieces])
    for n, (o, (_, s, score)) in enumerate(zip(w["objects"], pieces, strict=True)):
        o.update(id=f"{o['cls']}_{n}", confidence=score, pose_mm=[*XY[s], 12.5])
    return w


def gate(seen):
    def check(oid, w):
        cls = next(o["cls"] for o in w["objects"] if o["id"] == oid)
        seen.append([o["id"] for o in w["objects"] if o["cls"] == cls])
        return "같은 물건이 여러 개" if len(seen[-1]) > 1 else None

    return check


def test_two_alike_are_asked_and_yes_picks_that_one(two):
    sk, seen = Skills(ok_arms=("follower_1",)), []
    w = many(("soma_p", "S1", 0.8), ("soma_p", "S2", 0.82))
    a = flow(two, sk, lambda: w, gate=gate(seen))
    a.start()
    assert a.tick(True, set()) == [] and sk.calls == []  # 정하기 전에는 안 집는다
    q = a.take_ask()
    assert q["prompt"] == "P 조각이 S2 칸 · S1 칸에 같이 보여요. S2 칸 것을 집을까요?"
    a.tick(True, set())
    assert a.ask is None and sk.calls == []  # 대답을 기다리는 동안 또 묻지 않는다
    a.answer(q["piece"], True)
    a.tick(True, set())
    assert [c[:3] for c in sk.calls] == [("pick", "follower_1", "soma_p")]
    assert seen[-1] == ["soma_p_1"]


def test_no_leaves_the_other_one(two):
    sk, seen = Skills(ok_arms=("follower_1",)), []
    a = flow(two, sk, lambda: many(("soma_p", "S1", 0.8), ("soma_p", "S2", 0.82)), gate=gate(seen))
    a.start()
    a.tick(True, set())
    a.answer(a.take_ask()["piece"], False)
    a.tick(True, set())
    assert seen[-1] == ["soma_p_0"] and len(sk.calls) == 1


def test_one_where_the_arm_does_not_pick_is_not_a_candidate(two):
    sk, seen = Skills(ok_arms=("follower_1",)), []
    w = many(("soma_p", "S1", 0.8), ("soma_p", "H1", 0.9))
    a = flow(two, sk, lambda: w, gate=gate(seen))
    a.start()
    a.tick(True, set())
    assert a.ask is None and seen[-1] == ["soma_p_0"] and len(sk.calls) == 1


def test_other_pieces_go_on_while_asking(two):
    sk = Skills(ok_arms=("follower_1",))
    w = many(("soma_l", "S1", 0.8), ("soma_l", "S2", 0.82))
    w["objects"] += [dict(ws(("soma_t", "S3"))["objects"][0], pose_mm=[235.0, 365.0, 12.5])]
    a = flow(two, sk, lambda: w)
    a.start()
    a.tick(True, set())
    assert a.ask["piece"] == "soma_l"
    assert [c[2] for c in sk.calls] == ["soma_t"]


def test_dropped_question_is_asked_again_later(two):
    now = [100.0]
    w = many(("soma_p", "S1", 0.8), ("soma_p", "S2", 0.82))
    a = flow(two, Skills(ok_arms=("follower_1",)), lambda: w, clock=lambda: now[0])
    a.start()
    a.tick(True, set())
    a.take_ask()
    a.drop_ask()
    a.tick(True, set())
    assert a.ask is None
    now[0] += 60
    a.tick(True, set())
    assert a.ask["piece"] == "soma_p"


def test_turned_off_waits_like_before(two):
    sk, seen = Skills(ok_arms=("follower_1",)), []
    a = flow(two, sk, lambda: many(("soma_p", "S1", 0.8), ("soma_p", "S2", 0.82)), gate=gate(seen))
    a.rules = replace(grasp_config.load(), ask_same=False)
    a.start()
    said = a.tick(True, set())
    assert a.ask is None and sk.calls == [] and "같은 물건이 여러 개" in said[0]


def test_a_candidate_that_vanishes_while_asking_does_not_free_the_other(two):
    """묻는 중 · 고른 뒤에 그 자리 것이 안 보여도 남은 것으로 넘어가지 않는다 (Codex F10)."""
    sk = Skills(ok_arms=("follower_1",))
    both = many(("soma_p", "S1", 0.8), ("soma_p", "S2", 0.82))
    only = many(("soma_p", "S1", 0.8))
    now = {"w": both}
    a = flow(two, sk, lambda: now["w"], gate=gate([]))
    a.start()
    a.tick(True, set())
    q = a.take_ask()  # S2 것을 집을까요?
    now["w"] = only
    a.tick(True, set())
    assert sk.calls == []
    a.answer(q["piece"], True)  # 안 보이는 S2 를 골랐다
    a.tick(True, set())
    assert sk.calls == [] and a.ask["prompt"] == "P 조각이 S1 칸에 보여요. S1 칸 것을 집을까요?"
    a.answer(a.take_ask()["piece"], True)
    a.tick(True, set())
    assert len(sk.calls) == 1


def test_the_chosen_one_is_not_asked_again_when_it_slips_inside_its_slot(two):
    """집다 빗나가 같은 칸 안에서 밀린 것은 고른 그것이다 — 다시 묻지 않는다."""
    sk = Skills(ok_arms=("follower_1",))
    now = {"w": many(("soma_p", "S1", 0.8), ("soma_p", "S2", 0.82))}
    a = flow(two, sk, lambda: now["w"], gate=gate([]))
    a.start()
    a.tick(True, set())
    a.answer(a.take_ask()["piece"], True)
    w = many(("soma_p", "S1", 0.8), ("soma_p", "S2", 0.82))
    w["objects"][1]["pose_mm"][0] += 12.0
    now["w"] = w
    a.tick(True, set())
    assert a.ask is None and len(sk.calls) == 1


def test_a_picked_choice_is_forgotten(two):
    """고른 것을 집은 뒤 다른 빈 칸에 되돌리면, 하나만 보일 때 다시 묻지 않는다."""
    sk = Skills(ok_arms=("follower_1",))
    a = flow(two, sk, lambda: many(("soma_p", "S1", 0.8), ("soma_p", "S2", 0.82)), gate=gate([]))
    a.start()
    a.tick(True, set())
    a.answer(a.take_ask()["piece"], True)
    a.tick(True, set())
    for _ in range(50):
        if a.holding:
            break
        a.tick(True, set())
        time.sleep(0.01)
    assert a.holding and a.same_yes == {}
    assert a._ask_same("soma_p", many(("soma_p", "S1", 0.8))) is False
