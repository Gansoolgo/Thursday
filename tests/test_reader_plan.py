# ruff: noqa: F811, F401  (test_brain_v2 · test_assembly · test_next_piece · test_put_back fixture)
"""판독기 주도 조립 (app/core/reader_plan.py · docs/intent/reader-led-assembly.md).

계획 계산 · 판독 스레드 점선 · 조립 흐름 연결. 팔은 움직이지 않는다 (Skill 은 가짜, 허브는 mock 팔).
"""

import random
import time

from test_assembly import STORAGE, two
from test_brain_v2 import Clock, hub, wait_until
from test_next_piece import flow, settle
from test_put_back import GEOM, BackSkills, calls, fresh_in_worker, wss

from app.core import reader_plan as rp
from app.core import soma
from app.ui.v2 import cube as cb
from app.vision import cube_live as cl
from app.vision import cube_reader as cr

SOL = rp._sols()[0]
ALL_SLOTS = [f"S{i}" for i in range(1, 8)]  # S1~S3 팔 1, S4~S7 팔 2


def floor_pair(sol=SOL):
    """한 해답에서 빈 큐브에 서로 받침 없이 바로 놓을 수 있는 두 조각."""
    free = [p for p in sorted(sol) if soma.supported(frozenset(sol[p]), frozenset())]
    return free[0], free[1]


def build(sol=SOL):
    """해답 하나를 받침 규칙대로 놓는 순서 (조각, 칸)."""
    return [(p, frozenset(sol[p])) for p in cb.build_order(sol)]


def fits(state: dict) -> bool:
    return bool(rp.ids(state))


# ---------------- 계획 계산 ----------------
def test_ensure_fixes_a_shown_and_a_queued_piece_that_fit_together():
    plan = rp.ReaderPlan(random.Random(3))
    plan.ensure()
    s, q = plan.shown, plan.queued
    assert s is not None and q is not None and s.piece != q.piece
    assert soma.supported(s.cells, frozenset())
    assert soma.supported(q.cells, s.cells)
    assert fits({s.piece: s.cells, q.piece: q.cells})
    plan.ensure()
    assert plan.shown == s and plan.queued == q  # 한 번 정하면 그대로 (점선 고정)
    assert plan.wanted() == [s.piece, q.piece]


def test_choice_is_only_among_available_pieces():
    plan = rp.ReaderPlan(random.Random(0))
    plan.ensure({"soma_t", "soma_l"})
    assert plan.shown.piece in {"soma_t", "soma_l"}
    assert plan.queued.piece in {"soma_t", "soma_l"} - {plan.shown.piece}


def test_queue_false_only_fixes_the_shown_piece():
    plan = rp.ReaderPlan(random.Random(0))
    plan.ensure(None, queue=False)
    assert plan.shown is not None and plan.queued is None


def test_observe_moves_on_only_after_the_piece_was_handed():
    plan = rp.ReaderPlan(random.Random(5))
    plan.ensure()
    s, q = plan.shown, plan.queued
    seen = {s.piece: sorted(map(list, s.cells))}
    assert not plan.observe(seen, given=set())  # 아직 안 건넨 조각 = 헛조각으로 보고 넘어가지 않음
    assert plan.current() == s.piece
    assert plan.observe(seen, given={s.piece})
    assert plan.placed == {s.piece: s.cells}
    assert plan.current() == q.piece and plan.queued is None  # 다음 조각이 점선으로
    plan.ensure()
    assert plan.queued is not None and plan.queued.piece not in (s.piece, q.piece)


def test_display_follows_the_reader_offset():
    plan = rp.ReaderPlan(random.Random(1))
    (p, c), (p2, c2) = build()[:2]
    plan.shown, plan.queued = rp.Step(p, c), rp.Step(p2, c2)
    dx = -min(x for x, _, _ in c)  # 판독기는 놓인 조각을 x 0 부터 읽었다고 하자
    plan.observe({p: [[x + dx, y, z] for x, y, z in c]}, given={p})
    shown = plan.display()
    assert shown[0]["piece"] == p2[5:].upper()
    assert shown[0]["cells"] == sorted([x + dx, y, z] for x, y, z in c2)
    assert shown[0]["ways"] >= 1


def test_a_failed_shown_piece_promotes_the_queued_piece_that_still_fits():
    a, b = floor_pair()
    plan = rp.ReaderPlan(random.Random(0))
    plan.shown = rp.Step(a, frozenset(SOL[a]))
    plan.queued = rp.Step(b, frozenset(SOL[b]))
    assert plan.pick_failed(a) == "promoted"
    assert plan.shown == rp.Step(b, frozenset(SOL[b]))  # 자리 그대로 올라옴
    assert plan.queued is None and plan.delayed == {a}


def test_a_promoted_piece_that_needed_the_failed_one_gets_a_new_place():
    order = build()
    (a, ca), (b, cb_) = (
        order[0],
        next(x for x in order[1:] if not soma.supported(x[1], frozenset())),
    )
    plan = rp.ReaderPlan(random.Random(0))
    plan.shown, plan.queued = rp.Step(a, ca), rp.Step(b, cb_)
    assert plan.pick_failed(a) == "promoted"
    assert plan.shown.piece == b and plan.shown.cells != cb_  # 화면에 안 띄운 조각이라 새 자리
    assert soma.supported(plan.shown.cells, frozenset()) and fits({b: plan.shown.cells})


def test_a_delayed_piece_waits_while_other_pieces_can_go():
    for seed in range(20):
        plan = rp.ReaderPlan(random.Random(seed))
        plan.ensure()
        first = plan.current()
        plan.pick_failed(first)
        for _ in range(3):  # 세 조각을 더 놓는 동안 미룬 조각은 안 나온다
            plan.ensure()
            assert plan.current() != first
            s = plan.shown
            after = {**plan.placed, s.piece: s.cells}
            rest = [p for p in soma.SHAPES if p not in after]
            if any(p != first for p in rest):  # 놓은 뒤에도 미룬 조각 말고 다음 것이 남는다
                assert any(p != first for p in rp.placements(after))
            plan.observe({s.piece: sorted(map(list, s.cells))})


def test_failing_the_only_piece_left_stops_the_plan():
    order = build()
    plan = rp.ReaderPlan(random.Random(0))
    plan.placed = dict(order[:6])
    last = order[6][0]
    plan.delayed = {last}
    plan.ensure()
    assert plan.current() == last and plan.shown.forced
    assert plan.pick_failed(last) == "stuck"
    assert plan.stuck == last
    plan.resume()  # 사람이 "조립 시작" — 다시 해 본다
    assert plan.stuck is None and plan.current() == last


def test_restart_keeps_the_first_dotted_piece_before_anything_is_placed():
    plan = rp.ReaderPlan(random.Random(0))
    plan.ensure(None, queue=False)
    first = plan.shown
    plan.restart()
    assert plan.shown == first
    plan.placed = {first.piece: first.cells}
    plan.restart()
    assert plan.shown is None and plan.placed == {}


def test_fresh_redraws_a_first_piece_the_arms_cannot_reach():
    plan = rp.ReaderPlan(random.Random(0))
    plan.ensure(None, queue=False)
    other = next(p for p in soma.SHAPES if p != plan.current())
    plan.ensure({other}, fresh=True)
    assert plan.current() == other


# ---------------- 판독 스레드 점선 ----------------
def test_cube_loop_keeps_the_plan_dotted_piece_even_while_a_hand_is_seen():
    loop = cb.CubeLoop(frames=lambda: (None, None, None, None), make_live=lambda: None)
    loop.plan = rp.ReaderPlan(random.Random(0))
    loop.plan.ensure()
    rep = cl.CubeReport({}, [], cr.CubePose(0.0, 0.0, 0.0), None, 0, "hand",
                        [{"kind": "seat", "say": "?", "options": []}])  # fmt: skip
    adv = loop._advice(rep, None)  # 손 · 물을 것 · 낡은 판독이어도
    assert adv["fixed"] and adv["next"] == loop.plan.display()
    assert adv["target"] == loop.plan.current()


def test_cube_loop_moves_the_plan_on_when_the_handed_piece_is_read():
    loop = cb.CubeLoop(frames=lambda: (None, None, None, None), make_live=lambda: None)
    loop.plan = rp.ReaderPlan(random.Random(0))
    loop.plan.ensure()
    s = loop.plan.shown
    loop.given_order = lambda: ()
    rep = cl.CubeReport({s.piece: s.cells}, [s.piece[5:].upper()], None, s.piece, 1, "reading")
    loop._plan_step(rep)
    assert loop.plan.current() == s.piece  # 건네기 전 — 그대로
    loop.given_order = lambda: (s.piece,)
    loop._plan_step(rep)
    assert loop.plan.placed == {s.piece: s.cells}


def test_load_config_reader_led_is_off_unless_true(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("reader_led: yes-please\n", encoding="utf-8")
    assert cb.load_config(p)["reader_led"] is False
    p.write_text("reader_led: true\n", encoding="utf-8")
    assert cb.load_config(p)["reader_led"] is True


# ---------------- 조립 흐름 연결 ----------------
def all_pieces(ts=1.0, without=()):
    pieces = [
        (p, s) for p, s in zip(sorted(soma.SHAPES), ALL_SLOTS, strict=True) if p not in without
    ]
    return wss(*pieces, ts=ts)


def slot_of(piece):
    return dict(zip(sorted(soma.SHAPES), ALL_SLOTS, strict=True))[piece]


def test_arms_pick_only_the_pieces_the_plan_wants(two):
    sk = BackSkills()
    a = flow(two, sk, all_pieces(), Clock())
    a.plan = rp.ReaderPlan(random.Random(2))
    a.start()
    a.tick(True, set())
    settle(a, two)
    picked = [c[2] for c in calls(sk, "pick")]
    assert picked and set(picked) <= set(a.plan.wanted())
    assert a.plan.current() in picked


def test_a_piece_failed_twice_is_put_off_and_the_queued_piece_goes_first(two):
    x, y = floor_pair()
    # 둘이 다른 팔 쪽에 있는 짝을 고른다 (S1~S3 팔 1, S4~S7 팔 2)
    if STORAGE[slot_of(x)] == STORAGE[slot_of(y)]:
        free = [p for p in sorted(SOL) if soma.supported(frozenset(SOL[p]), frozenset())]
        y = next(p for p in free if STORAGE[slot_of(p)] != STORAGE[slot_of(x)])
    sk = BackSkills()
    sk.pick = lambda arm, obj: (
        ("FAILED", "GRASP_FAILED", {}) if obj.cls == x else ("SUCCESS", None, {"held": dict(GEOM)})
    )
    a = flow(two, sk, all_pieces(), Clock())
    a.plan = rp.ReaderPlan(random.Random(0))
    a.start()
    a.plan.shown = rp.Step(x, frozenset(SOL[x]))
    a.plan.queued = rp.Step(y, frozenset(SOL[y]))
    said = []
    for _ in range(6):
        said += a.tick(True, set())
        said += settle(a, two)
        if a.plan.current() != x:
            break
    tried = [c[2] for c in calls(sk, "pick")]
    assert tried.count(x) == 2  # 한 번 더 집어 보고 미룸
    assert a.plan.current() == y and a.plan.delayed == {x}
    assert x not in a.excluded  # 빼지 않는다 — 나중에 다시
    name_x, name_y = f"{x[5:].upper()} 조각", f"{y[5:].upper()} 조각"
    assert f"{name_x}을 집지 못해서 {name_y}부터 놓을게요. {name_x}은 나중에 다시 집을게요." in said
    assert all("직접 가져가" not in w for w in said)


def test_a_held_piece_left_out_of_the_plan_is_put_back(two):
    sk = BackSkills(ok_arms=("follower_1",))
    order = build()
    first = next(p for p, _ in order if STORAGE[slot_of(p)] == "follower_1")
    a = flow(two, sk, all_pieces(), Clock())
    a.plan = rp.ReaderPlan(random.Random(0))
    a.start()
    a.plan.shown = rp.Step(first, frozenset(SOL[first]))
    a.plan.queued = None
    a.plan._hold_queue = True  # 다음 조각은 아직 안 정함 (이 시험은 되돌리기만 봄)
    a.tick(True, set())
    settle(a, two)
    assert a.holding == {"follower_1": (first, f"{first}_0")}
    # 계획이 바뀌어 쥔 조각이 빠졌다 (예: 다른 팔이 못 집어 순서가 바뀜)
    other = next(p for p, c in order if p != first and soma.supported(c, frozenset()))
    a.plan.shown = rp.Step(other, frozenset(SOL[other]))
    a.seen["ws"] = all_pieces(ts=2.0, without=(first,))
    fresh_in_worker(a)
    said = a.tick(True, set())
    assert wait_until(lambda: calls(sk, "putback"))
    assert calls(sk, "putback")[0][1] == "follower_1"
    assert any("되돌려 놓고" in w for w in said)
    settle(a, two)
    assert a.holding == {} and a.placed == []


def test_without_a_plan_nothing_changes(two):
    """reader_led 가 꺼지면 (plan 없음) 예전 고르기 그대로 — 가짜 점수 1등 L 을 먼저 집는다."""
    sk = BackSkills(ok_arms=("follower_1",))
    a = flow(two, sk, all_pieces(), Clock())
    assert a.plan is None
    a.start()
    a.tick(True, set())
    settle(a, two)
    assert calls(sk, "pick")[0][2] in {"soma_a", "soma_b", "soma_l"}  # 팔 1 쪽 (S1~S3)
