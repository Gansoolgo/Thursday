"""소마큐브 해답 · 조립 순서 (app/core/soma.py, D-14 · #16)."""

from __future__ import annotations

import pytest

from app.core import soma
from app.skills.grasp import SHAPES


@pytest.mark.slow
def test_solution_counts_match_known_numbers():
    """돌리고 뒤집은 것 모두 11520, 돌리기만 같게 보면 480, 거울까지 같게 보면 240."""
    sols = soma.solutions()
    assert len(sols) == 11520
    keys = {soma._key(s) for s in sols}
    by_rotation = set()
    for s in sols:
        by_rotation.add(min(_canon(_rot(s, r)) for r in soma.ROTATIONS))
    assert len(keys) == 11520 and len(by_rotation) == 480


def _canon(sol):
    return tuple(sorted((p, tuple(sorted(cells))) for p, cells in sol.items()))


def _rot(sol, rot):
    """큐브 가운데 기준으로 해답을 돌린다 (테스트용)."""
    out = {}
    for p, cells in sol.items():
        moved = soma._rotate([tuple(c - 1 for c in cell) for cell in cells], rot)
        out[p] = frozenset(tuple(v + 1 for v in c) for c in moved)
    return out


def test_every_solution_fills_cube_once():
    for sol in soma.solutions()[:200]:
        cells = [c for cs in sol.values() for c in cs]
        assert len(cells) == 27 and set(cells) == soma.CUBE
        assert sorted(sol) == sorted(SHAPES)


def test_builds_keep_up_down_but_merge_vertical_turns():
    assert len(soma.builds()) == 11520 // 4


def test_every_build_can_be_stacked_from_bottom():
    """받침 없이 뜨는 칸 없이 바닥부터 쌓을 수 있다 (2880개 모두)."""
    for sol in soma.builds():
        filled: set = set()
        left = set(sol)
        while left:
            nxt = next(p for p in sorted(left) if soma.supported(sol[p], filled))
            filled |= sol[nxt]
            left.remove(nxt)


def test_supported_rule():
    floor = frozenset({(0, 0, 0), (1, 0, 0)})
    floating = frozenset({(0, 0, 1)})
    assert soma.supported(floor, set())
    assert not soma.supported(floating, set())
    assert soma.supported(floating, {(0, 0, 0)})
    tower = frozenset({(0, 0, 0), (0, 0, 1)})  # 자기 칸이 받침
    assert soma.supported(tower, set())


def test_first_piece_candidates_are_all_pieces():
    """처음에는 아무 조각이나 놓을 수 있다 (D-14 2번: 아무 조각이나 집는다)."""
    assert set(soma.next_pieces()) == set(SHAPES)


def test_next_pieces_follow_placed_order():
    first = soma.next_pieces(["soma_l"])
    assert "soma_l" not in first and first
    assert soma.next_pieces(["soma_l", *first][:2])  # 후보 하나를 더 놓아도 이어지는 해답이 있음


def _split(n_first: int) -> dict[str, str]:
    pieces = sorted(SHAPES)
    return {p: ("follower_1" if i < n_first else "follower_2") for i, p in enumerate(pieces)}


def test_choose_next_builds_full_cube_and_alternates():
    """D-14 고르기로 7개를 끝까지 놓을 수 있고, 4/3 나누기면 매번 팔이 바뀐다."""
    arm = _split(4)
    seq: list[str] = []
    while len(seq) < 7:
        nxt = soma.choose_next(seq, arm)
        assert nxt in soma.next_pieces(seq)
        seq.append(nxt)
    assert sorted(seq) == sorted(SHAPES)
    assert arm[seq[0]] == "follower_1"  # 조각이 많은 팔부터
    assert all(arm[a] != arm[b] for a, b in zip(seq, seq[1:], strict=False))


def test_policy_same_arm_one_arm_is_worst():
    """한 팔에 다 두면 6번 모두 같은 팔, 4/3 으로 나누면 훨씬 적다."""
    one = {p: "follower_1" for p in SHAPES}
    assert soma.policy_same_arm(one) == 6.0
    assert soma.policy_same_arm(_split(4)) < 1.0


def test_pair_weights_sum_to_six_neighbours_per_order():
    w = soma.pair_weights()
    assert abs(sum(w.values()) - 6.0) < 1e-9
    assert all(a != b for a, b in w)
    assert all(v > 0 for v in w.values())
