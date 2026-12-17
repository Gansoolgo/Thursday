# ruff: noqa: F811, F401  (test_brain_v2 · test_assembly 의 fixture 를 가져다 쓴다)
"""건넨 뒤 흐름 (docs/plan/hanbang-v2/next-piece-flow.md) — 작업대 모듈 · 전달 칸에 놓기 · 쓴 순서.

팔은 움직이지 않는다 (Skill 은 가짜, 허브는 mock 팔).
"""

import threading
import time

import numpy as np
import pytest
from test_assembly import (
    COUNTS,
    LEFT_HAND,
    SETTINGS,
    STORAGE,
    Skills,
    next_pieces,
    start_voice,
    two,
)
from test_brain_v2 import Clock, clock, hub, make, said, voice, wait_until
from test_brain_v2 import world as world_fixture

from app.core import assembly as asm
from app.core import brain as br
from app.core import soma
from app.core import workbench as wb
from app.core.types import SkillResult
from app.skills import band_handover as bh
from app.skills import motion

world = world_fixture
GEOM = {"q_grasp": [0.0] * 5, "corners": [[0.0, 0.0, 0.0]]}


# ---------------- 작업대 모듈 ----------------
def test_soma_bench_gives_the_same_candidates_as_soma():
    b = wb.SomaBench()
    assert b.items == tuple(sorted(COUNTS)) and not b.fixed_order
    assert b.candidates(()) == soma.next_pieces(())
    assert b.candidates(("soma_l",)) == soma.next_pieces(("soma_l",))


def test_sequence_bench_is_the_first_unused_in_order():
    b = wb.SequenceBench(["tweezers", "driver", "oiler"])
    assert b.fixed_order
    assert b.candidates([]) == {"tweezers": 1}
    assert b.candidates(["tweezers"]) == {"driver": 1}
    assert b.candidates(["driver"]) == {"tweezers": 1}  # 건너뛰어도 남은 것 중 가장 앞
    assert b.candidates(["tweezers", "driver", "oiler"]) == {}
    with pytest.raises(ValueError):
        wb.SequenceBench(["a", "a"])


class Bench:
    """가짜 자유 순서 작업대: seq → 후보 표 (없으면 남은 것 전부)."""

    fixed_order = False
    items = ("A", "B", "C", "D")

    def __init__(self, table=None):
        self.table = table or {}

    def candidates(self, seq):
        got = self.table.get(tuple(seq))
        return dict(got) if got is not None else {p: 1 for p in self.items if p not in seq}


def test_chain_skips_what_does_not_follow():
    b = Bench({("B", "C"): {"D": 1}})
    line, skipped = wb.chain(b, ["B", "C"], ["A", "D"])
    assert line == ["B", "C", "D"] and skipped == ["A"]


def test_skipped_asks_tells_or_stays_quiet():
    given = [("A", "H1", 0), ("B", "H2", 0), ("C", "hand", 0)]
    # 사람이 A(전달 칸 1) 를 두고 B · C 를 먼저 씀
    stuck = Bench({("B", "C"): {"D": 1}})  # A 는 더 이을 수 없음 → 묻기
    assert wb.skipped(stuck, ["B", "C"], given) == [wb.Skip("A", "H1", "ask")]
    fine = Bench()  # A 도 아직 후보 → 말 안 함
    assert wb.skipped(fine, ["B", "C"], given) == [wb.Skip("A", "H1", "none")]
    fixed = wb.SequenceBench(["A", "B", "C", "D"])
    assert wb.skipped(fixed, ["B", "C"], given) == [wb.Skip("A", "H1", "tell")]


def test_using_an_earlier_given_piece_first_is_not_a_skip():
    """B(전달 칸 2) 를 먼저 건넨 뒤 A(전달 칸 1) 를 건넴 → 사람이 B 를 쓰는 것은 건너뛰기가 아님."""
    given = [("B", "H2", 0), ("A", "H1", 0)]
    assert wb.skipped(Bench(), ["B"], given) == []
    assert wb.skipped(Bench(), [], given) == []


def test_slot_word():
    assert wb.slot_word("H1") == "전달 칸 1" and wb.slot_word("X") == "전달 칸 X"


# ---------------- 전달 칸에 놓기 (가짜 Skill) ----------------
class DropSkills(Skills):
    """Skills + place_held · go_wait (부른 기록 · 정한 결과)."""

    def __init__(self, ok_arms=("follower_1", "follower_2")):
        super().__init__(ok_arms)
        self.pick = lambda arm, obj: ("SUCCESS", None, {"held": dict(GEOM)})
        self.drop = lambda arm, slot, held, hand_ok: ("SUCCESS", None, {"stage": "run"})
        self.back = lambda arm, hand_ok: ("SUCCESS", None, {"stage": "run"})
        self.hand_oks: list = []
        self.back_args: list = []  # go_wait 에 넘긴 (칸, 쥔 조각 모양)

    def make(self, arms):
        f = super().make(arms)
        box = self

        def place_held(arm, slot, held, hand_ok=None, *, on_release=None):
            box.calls.append(("drop", arm, slot, held))
            box.hand_oks.append(hand_ok)
            box.go.wait(3)
            t = time.time()
            st, code, obs = box.drop(arm, slot, held, hand_ok)
            return SkillResult(st, code, obs, t, t)

        def go_wait(arm, hand_ok=None, slot_id=None, held=None):
            box.calls.append(("back", arm))
            box.back_args.append((slot_id, held))
            box.go.wait(3)
            t = time.time()
            st, code, obs = box.back(arm, hand_ok)
            return SkillResult(st, code, obs, t, t)

        f.place_held, f.go_wait = place_held, go_wait
        return f


@pytest.mark.parametrize(
    ("where", "words"),
    [("hand", "P 조각을 놓았어요."), ("H1", "P 조각을 전달 칸 1에 놓았어요.")],
)
def test_release_is_announced_before_return_and_only_once(two, clock, where, words):
    arm = "follower_1"
    sk = DropSkills()
    a = flow(two, sk, None, clock)
    a.start()
    a.holding[arm] = ("soma_p", "soma_p_0")
    opened, back = threading.Event(), threading.Event()
    notes = []
    a.note = lambda kind, row: notes.append((kind, row))
    release_at = clock()

    def place(*args, on_release, **kwargs):
        on_release(release_at)
        opened.set()
        assert back.wait(4)
        return SkillResult("SUCCESS", None, {"released": True}, release_at, clock())

    def make_skill(arms):
        fake = sk.make(arms)
        fake.hand_over = fake.place_held = place
        return fake

    a.make_skill = make_skill
    try:
        if where == "hand":
            a._start_give(arm, "soma_p", (120.0, 187.0))
        else:
            assert a._start_drop(arm, "soma_p", where)
        assert opened.wait(2)
        clock.t += 0.25
        assert a.tick(True, set()) == [words]
        assert a.speech_checks[words]() and two.busy() and not a.given
        assert a.tick(True, set()) == []
        assert notes == [
            (
                "delivery_release",
                {
                    "ts": release_at,
                    "arm": arm,
                    "piece": "soma_p",
                    "where": where,
                    "text": words,
                },
            )
        ]
        clock.t += 8
    finally:
        back.set()
    assert wait_until(lambda: not two.busy())
    assert words not in a.tick(True, set())
    assert [receipt[:2] for receipt in a.given] == [("soma_p", where)]


def wsh(*pieces, h1=None, h2=None):
    """조각 (종류, 칸) 들 + 전달 칸 H1 · H2 (든 것) 가 보이는 World State."""
    objs = [
        {
            "id": f"{c}_0",
            "cls": c,
            "confidence": 0.9,
            "pose_mm": [150.0, 330.0, 12.5],
            "yaw_deg": 0.0,
            "slot_id": s,
        }  # fmt: skip
        for c, s in pieces
    ]
    slots = {
        sid: {
            "id": sid,
            "zone": "handover",
            "center_mm": [x, 130.0, 0.0],
            "size_mm": [50.0, 50.0],
            "occupied_by": occ,
        }  # fmt: skip
        for sid, x, occ in (("H1", 60.0, h1), ("H2", 520.0, h2))
    }
    safety = {"estop": False, "human_in_zone": False}
    return {"scene_id": "t", "timestamp": 1.0, "objects": objs, "slots": slots, "robots": {},
            "hands": [], "safety": safety, "valid": True}  # fmt: skip


def flow(hub, sk, state, clock, used=None, bench=None, views=None):
    seen = {"views": [] if views is None else views, "ws": state}
    a = asm.Assembly(
        hub,
        sk.make,
        SETTINGS,
        world_state=lambda: seen["ws"],
        storage_arm=STORAGE,
        gate=lambda oid, ws: None,
        hands=lambda: seen["views"],
        clock=clock,
        heartbeat_s=None,
        next_pieces=next_pieces,
        bench=bench,
        used=used,
        handover_slot={"follower_1": "H1", "follower_2": "H2"},
    )
    a.seen = seen
    return a


def settle(a, hub):
    assert wait_until(lambda: not hub.busy())
    return a.tick(True, set())


def holding_left(two, sk, clock, **kw):
    """팔 1 이 P 를 집어 쥐고 기다리는 상태 (팔 2 는 확인 전이라 안 씀)."""
    a = flow(two, sk, wsh(("soma_p", "S1"), ("soma_t", "S2")), clock, **kw)
    a.start()
    a.tick(True, set())
    said = settle(a, two)
    assert a.holding == {"follower_1": ("soma_p", "soma_p_0")}
    assert "들고 있어요" in said[0]
    assert a.held_geom["follower_1"] == GEOM
    return a


def test_no_hand_for_three_seconds_puts_the_piece_in_the_empty_handover_slot(two):
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    a = holding_left(two, sk, clock)
    clock.t += asm.DROP_WAIT_S - 0.1
    a.tick(True, set())
    assert [c[0] for c in sk.calls] == ["pick"]  # 아직 손을 기다린다
    clock.t += 0.2
    a.tick(True, set())
    assert sk.calls[-1] == ("drop", "follower_1", "H1", GEOM)
    assert a.band_arms() == set()  # 전달 칸에 놓는 팔은 전달 칸 손 표시를 본다 (두뇌 손 정지)
    said = settle(a, two)
    assert "P 조각을 전달 칸 1에 놓았어요." in said
    assert a.placed == ["soma_p"] and a.given == [("soma_p", "H1", 0)] and a.holding == {}
    assert a.slot_wait == {"H1": "placed"}


def test_a_just_used_slot_stays_full_until_the_camera_sees_it_filled_and_emptied(two):
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    a = holding_left(two, sk, clock)
    clock.t += asm.DROP_WAIT_S
    a.tick(True, set())
    settle(a, two)  # P → H1, 그다음 T 집기 시작
    settle(a, two)
    assert a.holding == {"follower_1": ("soma_t", "soma_t_0")}
    clock.t += asm.DROP_WAIT_S
    said = a.tick(True, set())  # 카메라는 아직 H1 이 빈 것으로 봄 (늦음) → 놓지 않는다
    assert [c[0] for c in sk.calls].count("drop") == 1
    assert any("이미 가져가셨으면 조립 시작" in w for w in said)
    assert all("카메라" not in w for w in said)
    a.seen["ws"] = wsh(h1="soma_p_0")  # 카메라가 P 를 봄
    a.tick(True, set())
    assert a.slot_wait == {"H1": "seen"} and [c[0] for c in sk.calls].count("drop") == 1
    a.seen["ws"] = wsh()  # 사람이 P 를 가져감
    a.tick(True, set())
    assert sk.calls[-1][:3] == ("drop", "follower_1", "H1")


def test_holds_while_the_slot_is_full_and_gives_to_a_still_band_hand(two):
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    a = holding_left(two, sk, clock)
    a.seen["ws"] = wsh(("soma_t", "S2"), h1="soma_v_0")
    clock.t += 10
    said = a.tick(True, set())
    assert "drop" not in [c[0] for c in sk.calls]
    assert said == ["기다릴게요. 전달 칸 1에 앞 조각이 아직 있어서 P 조각을 들고 있을게요. "
                    "가져가시면 놓을게요. 건넴 띠에 손을 멈추면 바로 드려요."]  # fmt: skip
    assert a.tick(True, set()) == []  # 되풀이하지 않는다
    a.seen["views"] = [dict(LEFT_HAND)]
    a.tick(True, set())
    assert sk.calls[-1][:2] == ("give", "follower_1")


def test_unknown_slot_state_does_not_drop(two):
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    a = holding_left(two, sk, clock)
    a.seen["ws"] = dict(wsh(), slots={})
    clock.t += 10
    a.tick(True, set())
    assert "drop" not in [c[0] for c in sk.calls]


def test_a_hand_near_the_slot_or_a_robot_hand_blocks_the_drop(two):
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    a = holding_left(two, sk, clock)
    near = {"x_mm": 60.0, "y_mm": 130.0, "zone": "human", "arm": "follower_1",
            "handover_arm": "follower_1", "still": False}  # fmt: skip
    a.seen["views"] = [near]
    clock.t += 10
    said = a.tick(True, set())
    assert "drop" not in [c[0] for c in sk.calls] and "가까이 손이 있어서" in said[0]
    assert a.slot_ok("follower_1") == "전달 칸 가까이 손이 보임"
    a.seen["views"] = [dict(near, zone="robot", handover_arm=None, y_mm=300.0)]
    assert a.slot_ok("follower_1") == "로봇 구역에 손이 보임"
    a.seen["views"] = None
    assert a.slot_ok("follower_1") == "손 위치를 모름"
    a.seen["views"] = []
    a.tick(True, {"follower_1"})  # 두뇌가 본 로봇 구역 손 (그 팔)
    assert "drop" not in [c[0] for c in sk.calls]
    a.tick(False, set())  # 손 감지가 오래됨
    assert "drop" not in [c[0] for c in sk.calls]
    a.tick(True, set())
    assert sk.calls[-1][0] == "drop"
    assert sk.hand_oks[-1]() == ""  # 놓는 중에도 같은 손 검사를 본다
    a.seen["views"] = [near]
    assert sk.hand_oks[-1]() == "전달 칸 가까이 손이 보임"


def test_a_global_stop_while_holding_keeps_the_piece_and_moves_nothing(two):
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    a = holding_left(two, sk, clock)
    two.stop_all()
    clock.t += 10
    said = a.tick(True, set())
    assert not a.active and "정지가 있어서 조립을 멈췄어요" in said[-1]
    assert a.holding == {"follower_1": ("soma_p", "soma_p_0")}
    two.release_all()
    a.tick(True, set())
    assert [c[0] for c in sk.calls] == ["pick"]  # 풀어도 "조립 시작" 전에는 안 움직인다


def test_a_single_arm_stop_while_holding_blocks_the_drop(two):
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    a = holding_left(two, sk, clock)
    assert two.stop_arm("follower_1", "손")
    clock.t += 10
    a.tick(True, set())
    assert "drop" not in [c[0] for c in sk.calls]


def test_a_hand_stopped_drop_parks_the_arm_and_goes_back_after_the_hand_leaves(two):
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    sk.drop = lambda arm, slot, held, hand_ok: (
        "HOLD", "ESTOP", {"stage": "run", "hand_gone": "전달 칸 가까이 손이 보임"})  # fmt: skip
    a = holding_left(two, sk, clock)
    clock.t += asm.DROP_WAIT_S
    a.tick(True, set())
    said = settle(a, two)
    assert "follower_1" in two.arm_stops and not two.estop
    assert any("손을 빼면 P 조각을 들고 기다리는 자리로 돌아갈게요" in w for w in said)
    assert a.astray == {"follower_1"} and a.holding == {"follower_1": ("soma_p", "soma_p_0")}
    a.tick(True, set())
    assert sk.calls[-1][0] == "drop"  # 팔이 서 있는 동안은 아무것도 시작하지 않는다
    two.release_arm("follower_1")
    a.seen["views"] = [{"x_mm": 60.0, "y_mm": 130.0, "zone": "human", "arm": "follower_1",
                        "handover_arm": "follower_1", "still": False}]  # fmt: skip
    a.tick(True, set())
    assert sk.calls[-1][0] == "drop"  # 손이 아직 전달 칸 가까이 → 돌아가지 않는다
    a.seen["views"] = []
    sk.drop = lambda arm, slot, held, hand_ok: ("SUCCESS", None, {"stage": "run"})
    a.tick(True, set())
    assert sk.calls[-1] == ("back", "follower_1")
    settle(a, two)  # 돌아온 뒤 다시 놓는다
    assert a.astray == set()
    assert wait_until(lambda: [c[0] for c in sk.calls].count("drop") == 2)
    settle(a, two)
    assert a.given == [("soma_p", "H1", 0)]


def test_a_drop_refused_while_planning_is_not_retried_and_says_so(two):
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    sk.drop = lambda arm, slot, held, hand_ok: (
        "FAILED", "OUT_OF_REACH", {"stage": "plan", "reason": "가르친 자세 없음"})  # fmt: skip
    a = holding_left(two, sk, clock)
    clock.t += asm.DROP_WAIT_S
    a.tick(True, set())
    said = settle(a, two)
    assert any("전달 칸 1에 놓지 못해요" in w and "손에 드릴게요" in w for w in said)
    assert a.astray == set() and "follower_1" in a.no_drop and not two.estop
    clock.t += 10
    a.tick(True, set())
    assert [c[0] for c in sk.calls].count("drop") == 1


def test_a_released_drop_counts_even_if_coming_back_stops(two):
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    sk.drop = lambda arm, slot, held, hand_ok: (
        "HOLD", "ESTOP", {"stage": "run", "released": True, "hand_gone": "손"})  # fmt: skip
    a = holding_left(two, sk, clock)
    clock.t += asm.DROP_WAIT_S
    a.tick(True, set())
    said = settle(a, two)
    assert a.placed == ["soma_p"] and a.given == [("soma_p", "H1", 0)]
    assert "P 조각을 전달 칸 1에 놓았어요." in said[0] and a.astray == {"follower_1"}
    assert "follower_1" in two.arm_stops and not two.estop


# ---------------- 쓴 순서 다시 보기 ----------------
def test_choosing_follows_what_the_person_used_not_what_was_given(two):
    """사람이 쓴 순서(used)로 줄을 세워 다음 조각을 고른다."""
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    used = {"v": ["soma_z"]}  # 사람이 로봇이 안 준 Z 를 먼저 씀
    seen: list = []

    def np_(seq):
        seen.append(tuple(seq))
        return next_pieces(seq)

    a = flow(two, sk, wsh(("soma_p", "S1")), clock, used=lambda: used["v"])
    a.next_pieces = np_
    a.start()
    a.tick(True, set())
    assert ("soma_z",) in seen and sk.calls[-1][:3] == ("pick", "follower_1", "soma_p")


def test_a_skipped_slot_piece_asks_once_and_yes_sets_it_aside(two):
    clock = Clock()
    sk = DropSkills(ok_arms=())
    used = {"v": []}
    a = flow(two, sk, wsh(h1="soma_l_0"), clock, used=lambda: used["v"])
    a.active = True
    a.placed = ["soma_l", "soma_p", "soma_t"]
    a.given = [("soma_l", "H1", 0), ("soma_p", "H2", 0), ("soma_t", "H2", 0)]
    a.next_pieces = lambda seq: {"soma_v": 1} if tuple(seq[:2]) == ("soma_p", "soma_t") else {
        p: 1 for p in COUNTS if p not in seq}  # fmt: skip
    used["v"] = ["soma_p", "soma_t"]  # L(전달 칸 1) 를 두고 P · T 를 먼저 씀 → L 은 더 못 이음
    a.tick(True, set())
    q = a.take_ask()
    assert q == {"piece": "soma_l", "slot": "H1",
                 "prompt": "전달 칸 1에 있는 L 조각은 안 쓰시나요? 정리할까요?"}  # fmt: skip
    a.tick(True, set())
    assert a.take_ask() is None  # 한 번만
    words = a.answer("soma_l", True)
    assert "빼고 이어 갈게요" in words and a.tidy == ["soma_l"]
    # 건넨 기록은 그대로 (두뇌가 건넨 순서로 쓴 조각을 적는다), 고르기에서만 뺀다
    assert a.placed == ["soma_l", "soma_p", "soma_t"] and a.aside == {"soma_l"}
    assert "soma_l" not in a._line()[1] and a.status()["tidy"] == ["soma_l"]
    assert not a._all_given()


def test_a_skipped_piece_that_still_fits_says_nothing(two):
    clock = Clock()
    sk = DropSkills(ok_arms=())
    used = {"v": ["soma_p"]}
    a = flow(two, sk, wsh(h1="soma_l_0"), clock, used=lambda: used["v"])
    a.active = True
    a.placed = ["soma_l", "soma_p"]
    a.given = [("soma_l", "H1", 0), ("soma_p", "hand", 0)]
    said = a.tick(True, set())
    assert all("전달 칸 1" not in w for w in said) and a.take_ask() is None


def test_a_fixed_order_bench_tells_to_use_the_slot_piece_first(two):
    clock = Clock()
    sk = DropSkills(ok_arms=())
    used = {"v": ["driver"]}
    bench = wb.SequenceBench(["tweezers", "driver", "oiler"])
    a = flow(two, sk, wsh(h1="tweezers_0"), clock, used=lambda: used["v"], bench=bench)
    a.active = True
    a.placed = ["tweezers", "driver"]
    a.given = [("tweezers", "H1", 0), ("driver", "H2", 0)]
    said = a.tick(True, set())
    assert "전달 칸 1에 있는 TWEEZERS 조각을 먼저 하셔야 해요." in said
    assert all("먼저 하셔야" not in w for w in a.tick(True, set()))  # 한 번만
    assert a.take_ask() is None


def test_a_held_piece_that_no_longer_fits_stays_held_and_the_other_arm_fetches(two):
    """쥔 조각이 지금 순서로 못 이어지면 건네지 않고, 다른 팔이 이어지는 조각을 집는다."""
    clock = Clock()
    sk = DropSkills()
    used = {"v": ["soma_t"]}
    a = flow(two, sk, wsh(("soma_v", "S5")), clock, used=lambda: used["v"])
    a.next_pieces = lambda seq: {"soma_v": 1} if tuple(seq) == ("soma_t",) else {}
    a.active = True
    a.holding = {"follower_1": ("soma_p", "soma_p_0")}
    a.held_t = {"follower_1": clock.t - 10}
    a.order = ["soma_p"]
    a.seen["views"] = [dict(LEFT_HAND)]
    said = a.tick(True, set())
    assert ("give", "follower_1") not in [c[:2] for c in sk.calls]
    assert "drop" not in [c[0] for c in sk.calls]
    assert sk.calls[-1][:3] == ("pick", "follower_2", "soma_v")
    assert any("들고 있는 P 조각은 지금 순서로는 놓을 수 없어요" in w for w in said)


def test_without_a_used_list_given_counts_as_used(two):
    clock = Clock()
    a = flow(two, DropSkills(), wsh(), clock)
    a.placed = ["soma_p"]
    assert a._used() == ["soma_p"]
    a.used_fn = lambda: None
    assert a._used() == ["soma_p"]
    a.used_fn = lambda: 1 / 0
    assert a._used() == ["soma_p"]  # 깨져도 건넨 순서로


# ---------------- 두뇌 연결 ----------------
def test_brain_asks_the_assembly_question_and_takes_the_answer(two, world, clock, said):
    b = make(two, world, clock, said)
    sk = DropSkills(ok_arms=())
    a = b.attach_assembly(sk.make, SETTINGS, STORAGE, {"follower_1": "H1"})
    world.ws = wsh(h1="soma_l_0")
    b.used_pieces = lambda: ["soma_p", "soma_t"]
    a.next_pieces = lambda seq: {"soma_v": 1}
    a.active = True
    a.placed = ["soma_l", "soma_p", "soma_t"]
    a.given = [("soma_l", "H1", 0), ("soma_p", "H2", 0), ("soma_t", "H2", 0)]
    b.tick()
    assert b.question["kind"] == "assembly" and "정리할까요" in said[-1]
    assert voice(b, "응", clock) == "answer"
    assert b.question is None and a.tidy == ["soma_l"] and "빼고 이어 갈게요" in said[-1]


def test_brain_new_words_drop_the_assembly_question(two, world, clock, said):
    b = make(two, world, clock, said)
    a = b.attach_assembly(DropSkills(ok_arms=()).make, SETTINGS, STORAGE, {"follower_1": "H1"})
    a.asking = {"piece": "soma_l", "slot": "H1", "prompt": "?"}
    b.question = b._new_q("assembly", "?", piece="soma_l")
    assert b.cancel_question()
    assert a.asking is None and b.question is None
    assert "그대로 둘게요" in b.said[-1]["text"] and said == []  # 화면 취소의 답은 자막만


def test_brain_slot_drop_taken_by_the_person_is_used_and_frees_the_slot(two, world, clock, said):
    """합친 뒤 한 번에 (next-piece-flow.md 5장): 전달 칸에 놓기 → 사람이 가져감 → 두뇌가 쓴
    조각으로 적음 → 조립 흐름이 그 칸에 다음 조각을 놓음."""
    b = make(two, world, clock, said)
    sk = DropSkills(ok_arms=("follower_1",))
    a = b.attach_assembly(sk.make, SETTINGS, STORAGE, {"follower_1": "H1"})
    a.next_pieces = next_pieces
    stamp = {"t": 1.0}

    def look(ws=None):
        if ws is not None:
            stamp["t"] += 1.0
            world.ws = dict(ws, timestamp=stamp["t"])
        b.eyes([], t=clock.t)  # 손 없음 (손 감지는 방금 돎)
        b.tick()

    def done():
        assert wait_until(lambda: not two.busy())
        look()

    look(wsh(("soma_p", "S1"), ("soma_t", "S2")))
    assert start_voice(b, clock) == "answer"
    look()
    done()  # P 집음
    assert a.holding == {"follower_1": ("soma_p", "soma_p_0")}
    clock.t += asm.DROP_WAIT_S
    look()
    done()  # P → H1, 이어서 T 집기
    done()
    assert a.given == [("soma_p", "H1", 0)] and b.used == []  # 놓자마자 쓴 것이 아니다
    assert a.holding == {"follower_1": ("soma_t", "soma_t_0")}
    clock.t += asm.DROP_WAIT_S
    look(wsh(("soma_t", "S2"), h1="soma_p_0"))  # 카메라가 H1 의 P 를 봄 → T 는 쥔 채
    assert [c[0] for c in sk.calls].count("drop") == 1 and b.used == []
    for _ in range(br.USED_MISSES):  # 사람이 P 를 가져감
        look(wsh(("soma_t", "S2")))
    assert b.used_pieces() == ["soma_p"] and b.used[0]["via"] == "H1"
    look(wsh(("soma_t", "S2")))
    assert sk.calls[-1][:3] == ("drop", "follower_1", "H1")  # 빈 H1 에 T 를 놓음


# ---------------- place_held · go_wait 계산 (가짜 IK) ----------------
def tip(q):
    """가짜 손끝: 관절 자리에 매트 좌표 (x, y, z) 를 그대로 쓴다."""
    return np.array([float(q[0]), float(q[1]), float(q[2])])


def low(q):
    t = tip(q)
    return np.array([t[0], t[1], t[2] - 20.0])  # 쥔 조각 바닥 = 손끝 − 20mm


SLOT = ((35.0, 85.0), (105.0, 155.0))
BOX = SETTINGS.side_box("follower_1", (0.0, 600.0))
PLACE = motion.TaughtPlace(above=(60.0, 130.0, 80.0, 0.0, 0.0), release=(60.0, 130.0, 25.0, 0, 0))


def _dropped_unseen(two, world, clock, said):
    """P 를 H1 에 놓았는데 카메라가 H1 에서 한 번도 못 본 채로."""
    b = make(two, world, clock, said)
    sk = DropSkills(ok_arms=("follower_1",))
    a = b.attach_assembly(sk.make, SETTINGS, STORAGE, {"follower_1": "H1"})
    a.next_pieces = next_pieces
    stamp = {"t": 1.0}

    def look(ws=None):
        if ws is not None:
            stamp["t"] += 1.0
            world.ws = dict(ws, timestamp=stamp["t"])
        b.eyes([], t=clock.t)
        b.tick()

    look(wsh(("soma_p", "S1")))
    assert start_voice(b, clock) == "answer"
    look()
    for wait in (asm.DROP_WAIT_S, 0.0):  # 집기 → 놓기
        assert wait_until(lambda: not two.busy())
        look()
        clock.t += wait
        look()
    assert wait_until(lambda: not two.busy())
    look()
    assert a.given == [("soma_p", "H1", 0)]
    return b, a, look


def test_a_piece_taken_before_the_camera_saw_it_counts_after_five_seconds(two, world, clock, said):
    """놓고 5초 안에 한 번도 못 보고 칸이 비면 가져간 것으로 본다 (결정 23)."""
    b, a, look = _dropped_unseen(two, world, clock, said)
    for _ in range(br.USED_MISSES + 1):
        look(wsh())
    assert b.used == []  # 아직 5초가 안 됐다
    clock.t += 5.0
    for _ in range(br.USED_MISSES - 1):
        look(wsh())
    assert b.used == []
    look(wsh())
    assert b.used_pieces() == ["soma_p"]
    look(wsh())
    assert "H1" not in a.slot_wait  # 그 칸을 다시 쓸 수 있다


def test_an_unknown_thing_in_the_slot_is_not_a_taken_piece(two, world, clock, said):
    b, _a, look = _dropped_unseen(two, world, clock, said)
    clock.t += 10.0
    for _ in range(br.USED_MISSES + 2):
        look(wsh(h1="_0"))
    assert b.used == []


def test_plan_place_held_goes_over_the_slot_releases_and_returns():
    start = (150.0, 235.0, 150.0, 0.0, 0.0, 20.0)
    plan = bh.plan_place_held(tip, start, PLACE, SLOT, 50.0, low, (150, 235, 150), BOX, limits=None)
    names = [s.name for s in plan.steps]
    assert names == ["전달 칸 위 (가르친 자세, 쥔 채)", "놓는 자세 (가르친 자세)", "집게 열기",
                     "전달 칸 위로 빠지기", "대기 자리로 돌아가기"]  # fmt: skip
    assert plan.steps[0].joints[5] == 20.0 and plan.steps[2].kind == "open"
    assert plan.steps[0].guard_tip is low and plan.steps[1].guard_floor_rel
    assert np.allclose(tip(plan.steps[-1].joints), (150, 235, 150), atol=1.0)
    assert plan.steps[-1].joints[5] == 50.0  # close_pct 없으면 예전처럼 연 채로 돌아온다


def test_plan_place_held_closes_the_empty_gripper_after_returning():
    """놓은 뒤 대기 자리까지 연 채로 돌아온 다음 그 자리에서 빈 집게를 닫는다 (12/09)."""
    start = (150.0, 235.0, 150.0, 0.0, 0.0, 20.0)
    plan = bh.plan_place_held(
        tip, start, PLACE, SLOT, 50.0, low, (150, 235, 150), BOX, limits=None, close_pct=5.0
    )
    assert [s.joints[5] for s in plan.steps[2:]] == [50.0, 50.0, 50.0, 5.0]
    shut = plan.steps[-1]
    assert shut.kind == "shut" and shut.joints[:5] == plan.steps[-2].joints[:5]
    assert shut.guard_area == plan.steps[-2].guard_area and shut.guard_floor_rel
    with pytest.raises(ValueError, match="닫기값"):
        bh.plan_place_held(
            tip, start, PLACE, SLOT, 50.0, low, (150, 235, 150), BOX, limits=None,
            close_pct=float("nan"),
        )  # fmt: skip
    # 다 닫힌 빈 집게도 쥔 조각 없음 (Codex F6)
    with pytest.raises(ValueError, match="쥔 조각 없음"):
        bh.plan_place_held(
            tip, (150.0, 235.0, 150.0, 0.0, 0.0, 6.0), PLACE, SLOT, 50.0, low, (150, 235, 150),
            BOX, limits=None, close_pct=5.0,
        )  # fmt: skip


@pytest.mark.parametrize(
    ("place", "start", "why"),
    [
        (motion.TaughtPlace((60, 130, 80, 0, 0), (200, 130, 25, 0, 0)), None, "전달 칸 밖"),
        (motion.TaughtPlace((60, 130, 80, 0, 0), (60, 130, -40, 0, 0)), None, "상한"),
        (motion.TaughtPlace((60, 130, -30, 0, 0), (60, 130, 25, 0, 0)), None, "칸 위 자세"),
        (PLACE, (150.0, 235.0, 150.0, 0.0, 0.0, 60.0), "쥔 조각 없음"),
    ],
)
def test_plan_place_held_refuses_bad_places(place, start, why):
    start = start or (150.0, 235.0, 150.0, 0.0, 0.0, 20.0)
    with pytest.raises(ValueError, match=why):
        bh.plan_place_held(tip, start, place, SLOT, 50.0, low, (150, 235, 150), BOX, limits=None)


def test_plan_go_wait_moves_only_the_tip_back_and_keeps_the_grip():
    wide = motion.cover_area(BOX, SLOT)
    plan = bh.plan_go_wait(tip, (60.0, 160.0, 80.0, 0.0, 0.0, 20.0), (150, 235, 150), wide, None)
    (st,) = plan.steps
    assert st.joints[5] == 20.0 and not st.guard_floor_rel  # 옆 이동은 절대 높이 하한 (P1-3)
    assert st.guard_floor_mm == pytest.approx(27.5)
    assert np.allclose(tip(st.joints), (150, 235, 150), atol=1.0)
    with pytest.raises(ValueError, match="네모 밖"):
        bh.plan_go_wait(tip, (60.0, 160.0, 80.0, 0, 0, 20.0), (700, 235, 150), wide, None)


def test_go_wait_via_raised_above_when_taught_above_is_too_low():
    """칸 위 자세를 올려 맞춘 경우, 멈춘 뒤 되돌아갈 때도 올린 자세를 거친다 (Codex 12/08 P2).

    가르친 칸 위(손끝 40mm → 쥔 조각 20mm)는 옮기는 높이(27.5mm)보다 낮아 그대로는 거절된다.
    """
    taught_above = (60.0, 130.0, 40.0, 0.0, 0.0)
    start = (60.0, 130.0, 30.0, 0.0, 0.0, 20.0)  # 칸 위 ↔ 놓는 자세 사이에서 섬 (쥔 채)
    wide = motion.cover_area(BOX, SLOT)
    with pytest.raises(ValueError, match="칸 위 자세에서도"):
        bh.plan_go_wait(tip, start, (150, 235, 150), wide, None, low=low, via=taught_above,
                        via_area=SLOT)  # fmt: skip
    via = motion.lift_held(tip, low, taught_above, bh.GO_WAIT_CARRY_MM, "칸 위 자세", None, None)
    assert float(low(via)[2]) >= bh.GO_WAIT_CARRY_MM
    assert via[:2] == taught_above[:2]  # 손끝 x, y 그대로
    plan = bh.plan_go_wait(tip, start, (150, 235, 150), wide, None, low=low, via=via,
                           via_area=SLOT)  # fmt: skip
    assert [s.name for s in plan.steps] == ["전달 칸 위로 (쥔 채)", "대기 자리로 돌아가기"]


def test_lift_held_refuses_past_the_cap():
    with pytest.raises(ValueError, match="상한"):
        motion.lift_held(tip, low, (60.0, 130.0, -30.0, 0.0, 0.0), 27.5, "칸 위 자세", None, None)


def test_park_pose_accepts_standby_beside_the_slots():
    """쉬는 자리도 대기 자세 설정과 같은 기준 (확인 범위 ± 여유) — 팔 2 (497, 306)."""
    area = motion.CHECKED_AREA["follower_2"]
    guard = {"guard_area": ((300.0, 600.0), (100.0, 420.0)), "guard_floor_mm": 0.0}
    seed, q_from = (430.0, 320.0, 100.0, 0.0, 0.0), (430.0, 320.0, 100.0, 0.0, 0.0)
    q = motion.park_pose(tip, seed, q_from, (497.3, 305.7, 82.6), area, guard, None)
    assert np.allclose(tip(q), (497.3, 305.7, 82.6), atol=1.0)
    with pytest.raises(ValueError, match="확인 범위 밖"):
        # 12/14 확인 범위를 x 530 까지 넓힘 → 여유 20mm 밖 (585)
        motion.park_pose(tip, seed, q_from, (585.0, 305.7, 82.6), area, guard, None)
