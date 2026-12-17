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


def test_placed_pieces_keep_the_dotted_cells_whatever_the_reader_reads():
    """12/17 사용자: 사람은 점선대로 놓는다 — 판독기가 다른 칸 · 헛조각으로 읽어도 계획은 그대로."""
    plan = rp.ReaderPlan(random.Random(1))
    plan.ensure()
    s = plan.shown
    other = next(c for c in rp.placements({})[s.piece] if c != s.cells)
    read = {s.piece: sorted(map(list, other)), "soma_p": [[2, 2, 0]]}
    plan.observe({}, given=set())
    plan.observe(read, given={s.piece})
    for _ in range(6):
        plan.observe(read, given={s.piece})
    assert plan.placed == {s.piece: s.cells}
    n = plan.shown
    assert n is not None and rp.ids({s.piece: s.cells, n.piece: n.cells})
    assert all(0 <= v <= 2 for c in n.cells for v in c)  # 늘 3×3×3 안


def test_handing_the_dotted_piece_moves_the_dots_on_before_the_reader_sees_it():
    """(가) 12/17: 건네면 바로 다음 점선 — 판독기가 늦게 알아봐도 화면이 팔과 같이 간다."""
    plan = rp.ReaderPlan(random.Random(5))
    plan.ensure()
    s, q = plan.shown, plan.queued
    plan.observe({}, given=set())
    assert plan.observe({}, given={s.piece})  # 큐브엔 아직 안 보임
    assert plan.placed == {s.piece: s.cells} and plan.current() == q.piece


def test_the_handed_piece_stays_dotted_until_it_is_seen_or_the_next_is_handed():
    """12/17 실물: 건넨 조각을 사람이 놓는 동안 화면은 그 조각 점선 그대로. 판독기가 보거나 팔이
    다음 조각을 건네기 시작하면 다음 점선으로 (그사이 팔은 다음 조각을 집으러 간다)."""
    plan = rp.ReaderPlan(random.Random(5))
    plan.ensure()
    s, q = plan.shown, plan.queued
    plan.observe({}, given=set())
    plan.observe({}, given={s.piece})
    assert plan.current() == q.piece  # 팔이 집을 조각은 다음 조각
    assert plan.on_screen() == s.piece  # 화면은 놓는 중인 조각
    assert plan.display()[0]["piece"] == s.piece[5:].upper()
    assert plan.display()[0]["cells"] == sorted(map(list, s.cells))
    plan.observe({s.piece: sorted(map(list, s.cells))}, given={s.piece})  # 판독기가 봄
    assert plan.on_screen() == q.piece and plan.display()[0]["piece"] == q.piece[5:].upper()
    # 다시: 이번엔 판독기가 못 보고, 팔이 다음 조각을 건네기 시작
    plan.ensure()
    q2 = plan.queued
    plan.observe({}, given={s.piece, q.piece})
    assert plan.on_screen() == q.piece
    plan.presenting(q.piece)  # 같은 조각이면 그대로
    assert plan.on_screen() == q.piece
    plan.presenting(q2.piece)
    assert plan.on_screen() == q2.piece


def test_a_piece_already_handed_before_does_not_move_the_dots():
    """다시 시작한 계획: 예전에 건넨 기록이 남은 조각은 새로 건넨 것이 아니다."""
    plan = rp.ReaderPlan(random.Random(5))
    plan.ensure()
    s = plan.shown
    assert not plan.observe({}, given={s.piece})  # 처음 본 건넴 목록 = 예전 기록
    assert not plan.observe({}, given={s.piece})
    assert plan.current() == s.piece and not plan.placed
    plan.observe({}, given=set())  # 수납칸에 돌아와 쓴 조각에서 빠짐
    assert plan.observe({}, given={s.piece})  # 다시 건넴
    assert s.piece in plan.placed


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


def test_cube_loop_keeps_the_plan_while_the_cube_reads_empty_until_all_seven_are_placed():
    """12/17 실물: 판독기가 큐브를 못 봐 빈 판으로 읽어도 계획 (화면) 을 지우지 않는다.
    7개를 다 놓은 뒤에 치워 DONE_RESET_S 넘게 빈 판이면 새 판."""
    now = [100.0]
    loop = cb.CubeLoop(
        frames=lambda: (None, None, None, None), make_live=lambda: None, wall=lambda: now[0]
    )
    loop.plan = rp.ReaderPlan(random.Random(0))
    loop.plan.ensure()
    s = loop.plan.shown
    loop.given_order = lambda: ()
    empty = cl.CubeReport({}, [], None, None, 0, "reading")
    loop._plan_step(empty)
    loop.given_order = lambda: (s.piece,)
    loop._plan_step(empty)
    now[0] += 600
    loop._plan_step(empty)
    assert s.piece in loop.plan.placed  # 10분 빈 판이어도 그대로
    adv = loop._advice(empty, None)
    assert adv["placed"] == {} and adv["next"][0]["piece"] == s.piece[5:].upper()  # 놓는 중
    loop.plan.placed = {p: c for p, c in build()}
    loop.plan.shown = loop.plan.queued = loop.plan.placing = None
    loop._plan_step(empty)
    now[0] += cb.DONE_RESET_S - 1
    loop._plan_step(empty)
    assert len(loop.plan.placed) == 7
    now[0] += 2
    loop._plan_step(empty)
    assert not loop.plan.placed and loop.plan.shown is not None


def test_the_card_draws_the_plan_not_the_reader():
    loop = cb.CubeLoop(frames=lambda: (None, None, None, None), make_live=lambda: None)
    loop.plan = rp.ReaderPlan(random.Random(0))
    (p1, c1), (p2, c2) = build()[:2]
    loop.plan.placed = {p1: c1}
    loop.plan.shown = rp.Step(p2, c2)
    rep = cl.CubeReport({"soma_v": [[0, 0, 0]]}, ["V?"], None, None, 1, "reading")  # 헛조각
    adv = loop._advice(rep, None)
    assert adv["placed"] == {p1: sorted(map(list, c1))}
    assert adv["ways"] == len(rp.ids({p1: c1}))
    assert adv["next"][0]["piece"] == p2[5:].upper()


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


# ---------------- 보정 상태 거절은 말하지 않음 (12/17 사용자) ----------------
def test_a_state_invalid_gate_waits_silently_and_picks_nothing(two):
    from app.core import assembly as asm

    for plan in (None, rp.ReaderPlan(random.Random(0))):
        sk = BackSkills()
        a = flow(two, sk, all_pieces(), Clock())
        a.plan = plan
        a.gate = lambda oid, ws: asm.GATE_STATE_WAIT
        a.start()
        said = a.tick(True, set()) + a.tick(True, set())
        assert not calls(sk, "pick")  # 검사는 그대로 — 통과 전에는 집지 않는다
        assert all("보정" not in w and "집을 수 없어요" not in w for w in said)
        a.gate = lambda oid, ws: "다른 거절 이유예요."
        assert any("다른 거절 이유예요." in w for w in a.tick(True, set()))  # 다른 거절은 말함


# ---------------- 두 팔 · 막힘 (12/17 실물: 팔 2 가 Z 를 쥔 채 A 를 못 집음) ----------------
# all_pieces 칸: S1 A · S2 B · S3 L (팔 1) / S4 P · S5 T · S6 V · S7 Z (팔 2)
def test_the_next_piece_comes_from_the_other_arm_when_it_can(two):
    for seed in range(10):
        sk = BackSkills()
        a = flow(two, sk, all_pieces(), Clock())
        a.plan = rp.ReaderPlan(random.Random(seed))
        a.start()
        a.tick(True, set())
        s, q = a.plan.shown, a.plan.queued
        side = a.plan_arm
        after = {s.piece: s.cells}
        other = [p for p in rp.placements(after) if side.get(p) != side[s.piece]]
        if other:
            assert side[q.piece] != side[s.piece], seed
        settle(a, two)


def test_an_arm_does_not_take_the_next_piece_while_the_current_one_on_its_side_waits(two):
    sk = BackSkills()
    a = flow(two, sk, all_pieces(), Clock())
    a.plan = rp.ReaderPlan(random.Random(0))
    a.start()
    a.plan.shown = rp.Step("soma_p", frozenset(SOL["soma_p"]))  # S4 · 팔 2
    a.plan.queued = rp.Step("soma_z", frozenset(SOL["soma_z"]))  # S7 · 팔 2
    a.gate = lambda oid, ws: "P 는 잠깐 못 집어요." if oid.startswith("soma_p") else None
    a.tick(True, set())
    a.tick(True, set())
    assert [c[2] for c in calls(sk, "pick")] == []  # Z 를 먼저 쥐지 않는다


def test_a_held_next_piece_blocking_the_current_one_is_put_back(two):
    sk = BackSkills(ok_arms=("follower_2",))
    a = flow(two, sk, all_pieces(), Clock())
    a.plan = rp.ReaderPlan(random.Random(0))
    a.start()
    a.plan.shown = rp.Step("soma_z", frozenset(SOL["soma_z"]))
    a.plan._hold_queue = True
    a.tick(True, set())
    settle(a, two)
    assert a.holding == {"follower_2": ("soma_z", "soma_z_0")}
    # 계획: 지금 조각 P (팔 2 쪽) · 다음 조각 Z (팔 2 가 쥠) — 이대로면 서로 기다린다
    a.plan.shown = rp.Step("soma_p", frozenset(SOL["soma_p"]))
    a.plan.queued = rp.Step("soma_z", frozenset(SOL["soma_z"]))
    a.seen["ws"] = all_pieces(ts=2.0, without=("soma_z",))
    fresh_in_worker(a)
    a.tick(True, set())
    assert wait_until(lambda: calls(sk, "putback"))
    assert calls(sk, "putback")[0][1] == "follower_2"


def test_the_assembly_ends_when_the_plan_has_placed_all_seven(two):
    """12/17 실물: 예전 판 조각이 수납칸에 돌아와 쓴 조각에서 빠져도, 계획대로 7개를 다 놓았으면
    조립을 끝낸다 (그래야 끝난 뒤 접기가 돈다)."""
    sk = BackSkills()
    a = flow(two, sk, all_pieces(), Clock())
    a.plan = rp.ReaderPlan(random.Random(0))
    a.start()
    a.plan.placed = {p: c for p, c in build()}
    a.plan.shown = a.plan.queued = None
    said = a.tick(True, set())
    assert not a.active and a.done_count == 1
    assert any("다 썼어요" in w or "다 건넸어요" in w for w in said)
    assert calls(sk, "pick") == []


def test_a_stuck_last_piece_is_tried_again_instead_of_stopping_when_keep_going(two):
    """12/17 사용자: 남은 조각을 또 못 집어도 멈추지 않는다 — 대기 자리에서 위 카메라로 다시 보고
    (손목 맞추기까지) 집힐 때까지 다시 집는다. 점선은 그대로."""
    sk = BackSkills()
    a = flow(two, sk, all_pieces(), Clock())
    a.plan = rp.ReaderPlan(random.Random(0))
    a.start()
    order = build()
    a.plan.placed = dict(order[:6])
    last = order[6][0]
    a.plan.delayed = {last}
    a.plan.ensure()
    a.keep_going = True
    said = a._plan_miss(last, "한 번에 15mm 넘게 어긋남")
    assert a.active and a.plan.stuck is None and a.plan.current() == last
    assert len(said) == 1 and "다시 보고 집을게요" in said[0]
    assert a._plan_miss(last, "또") == []  # 같은 말은 되풀이하지 않는다
    assert a.active and a.plan.shown.forced  # 또 못 집어도 계속 (점선 그대로)
    a.keep_going = False  # 예전: 멈추고 알림
    said = a._plan_miss(last, "또")
    assert not a.active and "조립을 멈출게요" in said[0]
