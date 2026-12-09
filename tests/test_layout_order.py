"""#16 정리 순서: 빈손 이동까지 넣은 가장 짧은 순서 (layout.plan_moves · _shortest_order)."""

import itertools
import random

import pytest

from app.core import layout as lo

ARM = "follower_1"


def one_arm(current, target, pos, start=(0.0, 0.0), defer=None):
    slots = {s for s in [*current.values(), *target.values()] if s is not None}
    arm_of = {s: ARM for s in slots}
    return lo.plan_moves(current, target, None, arm_of, None, pos, {ARM: start}, defer), arm_of


def test_beats_nearest_first():
    """가까운 것 먼저(A 10mm)는 230mm, B 먼저는 160mm → B 먼저."""
    pos = {"a": (10.0, 0.0), "b": (-20.0, 0.0), "TA": (100.0, 0.0), "TB": (-30.0, 0.0)}
    current = {"A": "a", "B": "b"}
    target = {"A": "TA", "B": "TB"}
    steps, arm_of = one_arm(current, target, pos)
    assert [s[0] for s in steps] == ["B", "A"]
    assert lo.order_travel_mm(steps, pos, arm_of, {ARM: (0.0, 0.0)}) == pytest.approx(160.0)


def test_matches_brute_force_on_random_tables():
    rng = random.Random(16)
    for _ in range(30):
        n = rng.randint(2, 5)
        names = [f"O{i}" for i in range(n)]
        pos = {}
        current, target = {}, {}
        for i, o in enumerate(names):
            pos[f"s{i}"] = (rng.uniform(0, 300), rng.uniform(0, 300))
            pos[f"t{i}"] = (rng.uniform(0, 300), rng.uniform(0, 300))
            current[o], target[o] = f"s{i}", f"t{i}"
        steps, arm_of = one_arm(current, target, pos)
        got = lo.order_travel_mm(steps, pos, arm_of, {ARM: (0.0, 0.0)})
        best = min(
            lo.order_travel_mm(
                [(o, current[o], target[o]) for o in perm], pos, arm_of, {ARM: (0.0, 0.0)}
            )
            for perm in itertools.permutations(names)
        )
        assert got == pytest.approx(best)


def test_blocked_slot_still_waits():
    """B 가 A 의 칸으로 간다 → A 를 먼저 옮겨야 한다 (짧아도 순서를 어기지 않음)."""
    pos = {"a": (10.0, 0.0), "b": (200.0, 0.0), "c": (300.0, 0.0)}
    current = {"A": "a", "B": "b"}
    target = {"A": "c", "B": "a"}
    steps, _ = one_arm(current, target, pos, start=(200.0, 0.0))
    assert [s[0] for s in steps] == ["A", "B"]


def test_cycle_falls_back_to_buffer():
    """서로의 칸을 기다리는 고리는 예전처럼 임시 칸으로 푼다."""
    pos = {"a": (0.0, 0.0), "b": (50.0, 0.0), "H": (0.0, -100.0)}
    arm_of = {"a": ARM, "b": ARM, "H": ARM}
    steps = lo.plan_moves(
        {"A": "a", "B": "b"}, {"A": "b", "B": "a"}, "H", arm_of, None, pos, {ARM: (0.0, -100.0)}
    )
    assert len(steps) == 3 and steps[0][2] == "H"


def test_two_arms_each_keep_own_hand():
    pos = {
        "s1": (100.0, 300.0),
        "s2": (180.0, 300.0),
        "s5": (400.0, 300.0),
        "x1": (120.0, 200.0),
        "x5": (420.0, 200.0),
    }
    arm_of = {"s1": "f1", "s2": "f1", "s5": "f2"}
    start = {"f1": (60.0, 130.0), "f2": (520.0, 130.0)}
    pos |= {"X1": pos["x1"], "X5": pos["x5"]}
    steps = lo.plan_moves(
        {"X1": None, "X5": None},
        {"X1": "s1", "X5": "s5"},
        None,
        arm_of,
        None,
        pos,
        start,
    )
    assert {s[0] for s in steps} == {"X1", "X5"}
    assert lo.order_travel_mm(steps, pos, arm_of, start) < float("inf")


def test_defer_keeps_old_rule():
    pos = {"a": (10.0, 0.0), "b": (-20.0, 0.0), "TA": (100.0, 0.0), "TB": (-30.0, 0.0)}
    steps, _ = one_arm({"A": "a", "B": "b"}, {"A": "TA", "B": "TB"}, pos, defer={"B"})
    assert [s[0] for s in steps] == ["A", "B"]  # 미룰 것은 맨 뒤 (예전 그대로)
