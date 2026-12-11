# ruff: noqa: F811, F401  (test_brain_v2 · test_assembly 의 fixture 를 가져다 쓴다)
"""소마큐브 전달 예외 상황 (#234 `docs/plan/proposals/2026-12-10_soma-delivery-exceptions.md`).

- A4 경우의 수 0: 조립을 멈추지 않고 "원래 자리로 돌려 주세요" 한 번 → 기다림
- E3 돌려놓음: 쓴 조각이 수납칸에 연속 3번 보이면 쓴 조각에서 빼고 다시 계산
- E6 손바닥 전달 중 손을 뺌: "계속 받으시겠습니까?" → 예: 손바닥만 기다림 / 아니오: 전달 칸
- A2 칸이 차 있으면 "가져가시면 놓을게요" (한 번)

팔은 가짜 Skill 로만 (실물 아님).
"""

from __future__ import annotations

from test_assembly import LEFT_HAND, b2, two
from test_brain_v2 import Clock, clock, hub, said, world
from test_next_piece import DropSkills, holding_left, settle, wsh

from app.core import assembly as asm
from app.core.used_watch import UsedWatch

GONE = ("HOLD", "ESTOP", {"hand_gone": "받을 손이 빠짐"})


# ---------------------------------------------------------------- A4 경우의 수 0
def _gave_p(two, clock, no_way: bool):
    """팔 1 이 P 를 손에 건넨다. no_way 면 건네는 사이 경우의 수가 0 이 된다."""
    sk = DropSkills(ok_arms=("follower_1",))
    a = holding_left(two, sk, clock)
    a.seen["views"] = [dict(LEFT_HAND)]
    a.tick(True, set())  # P 건네기 시작
    real = a.bench.candidates
    if no_way:
        a.bench.candidates = lambda seq: {}
    said = settle(a, two)  # 건넴 → 다음 조각을 고름
    a.seen["views"] = []
    return a, sk, said, real


def test_a4_no_way_waits_and_says_once_instead_of_stopping(two):
    a, sk, said, _real = _gave_p(two, Clock(), no_way=True)
    assert said[-1] == asm.NO_WAY and a.active and not a.holding
    assert a.tick(True, set()) == []  # 되풀이하지 않는다
    assert [c[0] for c in sk.calls] == ["pick", "give"]  # 팔은 안 움직인다


def test_a4_then_returned_piece_recomputes_and_goes_on(two):
    """E3 다음 A1: 돌려놓은 조각을 빼고 다시 계산하면 이어 간다 (다시 0 이면 다시 말함)."""
    a, sk, said, real = _gave_p(two, Clock(), no_way=True)
    assert said[-1] == asm.NO_WAY
    a.returned("soma_v")  # 사람이 가져갔던 조각을 돌려놓음 (두뇌가 알림)
    assert a.tick(True, set()) == [asm.NO_WAY]  # 아직 0 → 한 번 더 말한다
    a.bench.candidates = real
    a.returned("soma_v")
    a.tick(True, set())
    assert sk.calls[-1][0] == "pick" and sk.calls[-1][2] == "soma_t"


def test_returned_robot_given_piece_can_be_given_again(two):
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    a = holding_left(two, sk, clock)
    a.seen["views"] = [dict(LEFT_HAND)]
    a.tick(True, set())
    settle(a, two)
    assert a.placed == ["soma_p"] and a.given[0][0] == "soma_p"
    a.fails["soma_p"] = 1
    a.returned("soma_p")
    assert a.placed == [] and a.given == [] and "soma_p" not in a.fails


# ---------------------------------------------------------------- A2 칸이 차 있음
def test_a2_full_slot_says_take_it_then_i_place_it(two):
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    a = holding_left(two, sk, clock)
    a.seen["ws"] = wsh(("soma_t", "S2"), h1="soma_v_0")
    clock.t += 10
    said = a.tick(True, set())
    assert len(said) == 1 and "가져가시면 놓을게요" in said[0]
    assert a.tick(True, set()) == []  # 한 번만


def test_e4_slot_emptied_waits_the_hand_check_again_before_placing(two):
    """#234 E4: 차 있던 전달 칸이 비면 바로 놓지 않고 3초 손 확인부터 다시 한다 (Codex)."""
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    a = holding_left(two, sk, clock)
    a.seen["ws"] = wsh(("soma_t", "S2"), h1="soma_v_0")
    clock.t += 10
    a.tick(True, set())
    a.seen["ws"] = wsh(("soma_t", "S2"))  # 사람이 앞 조각을 가져감
    a.tick(True, set())
    assert "drop" not in [c[0] for c in sk.calls]
    clock.t += asm.DROP_WAIT_S - 0.5
    a.tick(True, set())
    assert "drop" not in [c[0] for c in sk.calls]
    clock.t += 1
    a.tick(True, set())
    assert sk.calls[-1][0] == "drop"


def test_e4_slot_first_empty_at_three_seconds_waits_three_more(two):
    """#234 E4 (Codex F4): 쥔 지 3초째 칸이 차 있어 기다리다 그 직후 처음 비면, 바로 놓지 않고
    빈 것을 본 때부터 3초 손 확인을 다시 한다. 그 사이 칸을 모르는 화면은 다시 세지 않는다."""
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    a = holding_left(two, sk, clock)
    a.seen["ws"] = wsh(("soma_t", "S2"), h1="soma_v_0")
    clock.t += asm.DROP_WAIT_S
    said = a.tick(True, set())
    assert len(said) == 1 and "가져가시면 놓을게요" in said[0]
    assert a.drop_blocked == {"follower_1": True}
    clock.t += 0.1
    a.seen["ws"] = None  # 팔 · 손에 가려 칸을 모름 — 빈 것을 본 것이 아니다
    a.tick(True, set())
    assert a.drop_blocked == {"follower_1": True}
    a.seen["ws"] = wsh(("soma_t", "S2"))  # 처음 빈 것을 봄 (쥔 지 3.1초)
    a.tick(True, set())
    assert a.drop_blocked == {"follower_1": False} and "drop" not in [c[0] for c in sk.calls]
    clock.t += asm.DROP_WAIT_S - 0.1
    a.tick(True, set())
    assert "drop" not in [c[0] for c in sk.calls]  # 빈 지 2.9초 — 아직 손을 기다린다
    clock.t += 0.2
    a.tick(True, set())
    assert sk.calls[-1][:3] == ("drop", "follower_1", "H1")


def test_e4_slot_full_again_during_the_recheck_restarts_the_three_seconds(two):
    """Codex F4 (재검토 1): 3초 다시 세는 동안에도 칸을 본다. 3.0초 참 → 3.1초 빔 → 4.5초 다시 참
    → 5.9초 다시 빔이면, 6.2초가 아니라 마지막으로 빈 것을 본 5.9초부터 3초 뒤에 놓는다."""
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    a = holding_left(two, sk, clock)
    t0 = clock.t
    full, empty = wsh(("soma_t", "S2"), h1="soma_v_0"), wsh(("soma_t", "S2"))

    def at(s, w):
        clock.t, a.seen["ws"] = t0 + s, w
        a.tick(True, set())
        return [c[0] for c in sk.calls].count("drop")

    assert at(3.0, full) == 0
    assert at(3.1, empty) == 0
    assert at(4.5, full) == 0 and a.drop_blocked == {"follower_1": True}
    assert at(5.9, empty) == 0
    assert at(6.2, empty) == 0  # 예전: 3.1초부터 3초가 지났다고 여기서 놓았다
    assert at(8.8, empty) == 0
    assert at(9.0, empty) == 1 and a.drop_blocked == {}


# ---------------------------------------------------------------- E6 손바닥 전달 중 손을 뺌
def _hand_gone(two, clock):
    sk = DropSkills(ok_arms=("follower_1",))
    a = holding_left(two, sk, clock)
    sk.give = lambda arm, hand, hand_ok: GONE
    a.seen["views"] = [dict(LEFT_HAND)]
    a.tick(True, set())
    said = settle(a, two)
    assert said and "손이 놓을 곳에서 벗어나서 팔 1을 세웠어요" in said[0]
    assert a.keep == {"follower_1": "ask"}
    q = a.take_ask()
    assert q is not None and q["prompt"] == asm.KEEP_ASK and q["piece"] == "soma_p"
    assert two.release_arm("follower_1").ok  # 손이 빠져 두뇌가 풂
    a.seen["views"] = []
    return a, sk


def test_e6_hand_gone_asks_and_does_not_drop_before_the_answer(two):
    clock = Clock()
    a, sk = _hand_gone(two, clock)
    clock.t += asm.DROP_WAIT_S + 5
    a.tick(True, set())
    a.tick(True, set())
    assert "drop" not in [c[0] for c in sk.calls]


def test_e6_yes_waits_for_a_palm_only(two):
    clock = Clock()
    a, sk = _hand_gone(two, clock)
    said = a.answer("soma_p", True)
    assert "손을 펴고" in said and a.keep == {"follower_1": "palm"}
    clock.t += asm.DROP_WAIT_S + 5
    a.tick(True, set())
    assert "drop" not in [c[0] for c in sk.calls]
    sk.give = lambda arm, hand, hand_ok: ("SUCCESS", None, {})
    n = len(sk.calls)
    a.seen["views"] = [dict(LEFT_HAND)]
    a.tick(True, set())
    settle(a, two)
    assert "give" in [c[0] for c in sk.calls[n:]] and "soma_p" in a.placed and a.keep == {}


def test_e6_no_drops_in_the_empty_handover_slot(two):
    clock = Clock()
    a, sk = _hand_gone(two, clock)
    said = a.answer("soma_p", False)
    assert "전달 칸 1이 비어 있으면" in said and a.keep == {}
    a.tick(True, set())  # 기다린 시간을 다시 세지 않는다
    assert sk.calls[-1][:3] == ("drop", "follower_1", "H1")


def test_e6_no_with_a_full_slot_goes_back_to_the_wait_pose_and_holds(two):
    """#234 E6 "아니오" + 전달 칸이 참: 손바닥 쪽에 선 자리가 아니라 전달 대기 자세에서 기다린다."""
    clock = Clock()
    a, sk = _hand_gone(two, clock)
    a.seen["ws"] = wsh(("soma_t", "S2"), h1="soma_v_0")
    said = a.answer("soma_p", False)
    assert "대기 자리로 돌아가" in said and "가져가시면 놓을게요" in said
    assert a.astray == {"follower_1"} and a.keep == {}
    a.tick(True, set())
    assert sk.calls[-1][:2] == ("back", "follower_1")
    settle(a, two)
    said = a.tick(True, set())
    assert a.astray == set() and a.holding["follower_1"][0] == "soma_p"
    assert "drop" not in [c[0] for c in sk.calls]
    assert not any("가져가시면 놓을게요" in w for w in said)  # 대답에서 한 번 말했다 (Codex)
    a.seen["ws"] = wsh(("soma_t", "S2"))  # 칸이 빔 — 3초 손 확인부터 다시 (E4, Codex)
    a.tick(True, set())
    assert "drop" not in [c[0] for c in sk.calls]
    clock.t += asm.DROP_WAIT_S + 0.5
    a.tick(True, set())
    assert sk.calls[-1][0] == "drop"


def test_e6_no_with_an_unknown_slot_also_goes_back(two):
    """전달 칸 상태를 모르면(화면 없음) 놓지 않고 대기 자세로 돌아간다."""
    clock = Clock()
    a, sk = _hand_gone(two, clock)
    a.seen["ws"] = None
    said = a.answer("soma_p", False)
    assert "대기 자리로 돌아가" in said and "상태를 몰라서" in said
    assert a.astray == {"follower_1"}


def test_e6_dropped_question_goes_back_to_the_normal_drop(two):
    """새 말 · 정지로 질문을 버리면 그 팔은 보통대로 (손이 없으면 전달 칸에 놓기)."""
    clock = Clock()
    a, sk = _hand_gone(two, clock)
    a.drop_ask()
    assert a.keep == {}
    clock.t += asm.DROP_WAIT_S + 1
    a.tick(True, set())
    assert sk.calls[-1][0] == "drop"


def test_e6_question_is_not_asked_when_the_piece_was_given_meanwhile(two):
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    a = holding_left(two, sk, clock)
    sk.give = lambda arm, hand, hand_ok: GONE
    a.seen["views"] = [dict(LEFT_HAND)]
    a.tick(True, set())
    settle(a, two)
    a._let_go("follower_1", "soma_p")  # 그새 건넴 (기록만)
    assert a.take_ask() is None and a.keep == {}


def test_e6_answer_after_the_piece_was_given_says_so(two):
    clock = Clock()
    a, _sk = _hand_gone(two, clock)
    a._let_go("follower_1", "soma_p")
    assert "이미 놓았어요" in a.answer("soma_p", True)


# ---------------------------------------------------------------- E3 쓴 조각 돌아옴 (UsedWatch)
def _storage_ws(t, pieces, hands=(), valid=True):
    """수납칸 S1 · S2 와 조각 (종류, 칸) 이 보이는 World State."""
    slots = {
        sid: {"id": sid, "zone": "storage", "center_mm": [x, 330.0, 0.0], "occupied_by": None}
        for sid, x in (("S1", 100.0), ("S2", 200.0))
    }
    objs = []
    for c, sid in pieces:
        objs.append({"id": f"{c}_0", "cls": c, "slot_id": sid})
        slots[sid]["occupied_by"] = f"{c}_0"
    return {"timestamp": t, "valid": valid, "slots": slots, "objects": objs, "hands": list(hands)}


def test_e3_used_piece_seen_three_times_in_storage_came_back():
    w = UsedWatch()
    for t in (1.0, 2.0):
        w.update(_storage_ws(t, [("soma_t", "S1")]), hand_fresh=True, used={"soma_t"})
        assert w.came_back() == []
    w.update(_storage_ws(3.0, [("soma_t", "S1")]), hand_fresh=True, used={"soma_t"})
    assert w.came_back() == ["soma_t"]
    assert w.came_back() == []  # 읽으면 비운다


def test_e3_hand_near_the_slot_or_a_repeated_frame_does_not_count():
    w = UsedWatch()
    hand = {"pose_mm": [100.0, 330.0, 50.0]}
    w.update(_storage_ws(1.0, [("soma_t", "S1")]), hand_fresh=True, used={"soma_t"})
    w.update(_storage_ws(2.0, [("soma_t", "S1")], hands=[hand]), hand_fresh=True, used={"soma_t"})
    w.update(_storage_ws(2.0, [("soma_t", "S1")]), hand_fresh=True, used={"soma_t"})  # 같은 판단
    w.update(_storage_ws(3.0, [("soma_t", "S1")]), hand_fresh=True, used={"soma_t"})
    w.update(_storage_ws(4.0, [("soma_t", "S1")]), hand_fresh=True, used={"soma_t"})
    assert w.came_back() == []  # 손이 빠진 뒤 2번째
    w.update(_storage_ws(5.0, [("soma_t", "S1")]), hand_fresh=True, used={"soma_t"})
    assert w.came_back() == ["soma_t"]


def test_e3_invalid_or_stale_hand_detection_or_robot_piece_does_not_count():
    w = UsedWatch()
    w.update(_storage_ws(1.0, [("soma_t", "S1")]), hand_fresh=True, used={"soma_t"})
    w.update(_storage_ws(2.0, [("soma_t", "S1")]), hand_fresh=True, used={"soma_t"})
    w.update(
        _storage_ws(3.0, [("soma_t", "S1")]), hand_fresh=False, used={"soma_t"}
    )  # 손 감지 멈춤
    w.update(_storage_ws(4.0, [("soma_t", "S1")], valid=False), hand_fresh=True, used={"soma_t"})
    w.update(_storage_ws(5.0, [("soma_t", "S1")]), hand_fresh=True, used={"soma_t"})
    assert w.came_back() == []
    for t in (6.0, 7.0, 8.0):
        w.update(
            _storage_ws(t, [("soma_t", "S1")]),
            hand_fresh=True,
            used={"soma_t"},
            robot_moved={"soma_t"},
        )
    assert w.came_back() == []  # 로봇이 집는 조각은 돌아온 것이 아니다


def test_e3_piece_not_counted_as_used_is_never_reported():
    w = UsedWatch()
    for t in (1.0, 2.0, 3.0, 4.0):
        w.update(_storage_ws(t, [("soma_t", "S1")]), hand_fresh=True, used=set())
    assert w.came_back() == []


# ---------------------------------------------------------------- E3 두뇌
def _look(b, world, clock, ws):
    clock.t += 0.5
    b.hand_at = clock.t  # 손 감지가 방금 돎 (손 없음)
    world.ws = ws
    b._watch_storage()


def test_e3_brain_unmarks_a_piece_put_back_in_storage(b2, world, clock):
    b2._mark_used("soma_p", None, "storage", slot="S1")
    b2.assembly.fails["soma_p"] = 1
    for t in (10.0, 11.0):
        _look(b2, world, clock, _storage_ws(t, [("soma_p", "S1")]))
        assert [u["piece"] for u in b2.used] == ["soma_p"]  # 아직 (3번 연속 봐야)
    _look(b2, world, clock, _storage_ws(12.0, [("soma_p", "S1")]))
    assert b2.used == [] and "soma_p" not in b2.assembly.fails
    assert any("수납칸에 돌아옴" in st["t"] for st in b2.log.steps())


def test_e3_a_single_false_sighting_keeps_the_used_order(b2, world, clock):
    """쓴 조각이 한 번 잘못 보였다가 다시 사라져도 쓴 순서를 바꾸지 않는다."""
    b2._mark_used("soma_p", None, "storage", slot="S1")
    b2._mark_used("soma_t", None, "hand")
    _look(b2, world, clock, _storage_ws(10.0, [("soma_p", "S1")]))  # 한 번 보임
    for t in (11.0, 12.0, 13.0, 14.0):
        _look(b2, world, clock, _storage_ws(t, []))
    assert [u["piece"] for u in b2.used] == ["soma_p", "soma_t"]
