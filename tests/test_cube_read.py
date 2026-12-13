# ruff: noqa: F811, F401  (test_brain_v2 · test_assembly 의 fixture 를 가져다 쓴다)
"""F6 큐브 판독 자리 (B7 · B14 · #234 A4): 가짜 판독 결과로 알림 · 다시 고르기.

실제 판독(#216)과는 아직 잇지 않는다. 팔은 움직이지 않는다 (가짜 Skill).
"""

from __future__ import annotations

from test_assembly import Skills, flow, two, ws
from test_brain_v2 import hub

from app.core import assembly as asm
from app.core import soma

# 바닥에 누운 L 하나 (조각 하나만으로는 격자를 밀어 보면 어느 조각도 빠지지 않는다)
L_CELLS = frozenset({(1, 0, 0), (1, 1, 0), (1, 2, 0), (2, 2, 0)})
# 세운 L + T: 둘이 x · y 를 꽉 채워 격자를 밀 수 없고, 이 모습 다음에는 P 를 놓을 해답이 없다
# (조각 종류만 보면 L · T 다음에 P 도 후보)
L2_CELLS = frozenset({(1, 0, 0), (2, 0, 0), (2, 0, 1), (2, 0, 2)})
T2_CELLS = frozenset({(0, 2, 0), (1, 2, 0), (1, 2, 1), (2, 2, 0)})
LT = ("soma_l", "soma_t")


def _soma_flow(two, used=("soma_l",)):
    """조각 종류만 볼 때도 진짜 soma 로 고르는 조립 흐름 (사람이 used 를 썼다)."""
    a = flow(two, Skills(ok_arms=("follower_1",)), lambda: ws(("soma_v", "S1")))
    a.next_pieces = soma.next_pieces
    a.used_fn = lambda: list(used)
    return a


def test_b7_seen_cells_narrow_the_next_pieces():
    kinds = soma.next_pieces(LT)
    seen = soma.next_pieces_seen(LT, {"soma_l": L2_CELLS, "soma_t": T2_CELLS})
    assert "soma_p" in kinds and "soma_p" not in seen
    assert seen and set(seen) <= set(kinds)
    assert soma.next_pieces_seen(LT, {}) == kinds  # 판독이 없으면 종류만으로


def test_b7_a_lone_piece_may_sit_on_a_shifted_grid():
    """조각 하나뿐이면 판독기 격자가 실제 큐브 자리에서 밀려 있을 수 있다 — 옮겨 본 해답도 센다."""
    kinds = soma.next_pieces(("soma_l",))
    assert set(soma.next_pieces_seen(("soma_l",), {"soma_l": L_CELLS})) == set(kinds)


def test_seen_pieces_skip_the_handed_order_support_check():
    """건넨 순서와 쌓은 순서가 달라도 판독한 조각은 실제로 놓였으니 받침 순서를 따지지 않는다.

    T 를 먼저 건넸지만 사람이 L 을 먼저 세우고 T 를 그 옆에 얹었다 — 건넨 순서 (T, L) 로
    받침을 보면 T 의 위 칸 (1, 2, 1) 이 떠 보여 해답이 0 이 된다.
    """
    seen = {"soma_l": L2_CELLS, "soma_t": T2_CELLS}
    assert soma.next_pieces_seen(("soma_t", "soma_l"), seen) == soma.next_pieces_seen(LT, seen)


def test_f6_unknown_reading_keeps_choosing_by_kind(two):
    a = _soma_flow(two)
    before = a._cand(["soma_l"])
    assert a.cube_read(None) == [] and a.cube_read("soma_l", None) == []
    assert a.cube_read("soma_l", [("x", 0, 0)]) == []  # 형식이 틀리면 모름
    assert a.cube_read("not_a_piece", L_CELLS) == []
    assert a.bench.seen == {} and a._cand(["soma_l"]) == before


def test_b14_placed_differently_tells_and_chooses_again(two):
    """쥔 P 가 놓인 L 모습으로는 다음에 맞지 않는다 → 알리고, 다음 후보에서 P 를 뺀다."""
    a = _soma_flow(two, used=LT)
    a.holding["follower_1"] = ("soma_p", "soma_p_0")
    assert a._line()[1] == ["soma_l", "soma_t", "soma_p"]
    assert a.cube_read("soma_l", sorted(L2_CELLS)) == []  # L 하나로는 P 가 아직 된다
    said = a.cube_read("soma_t", sorted(T2_CELLS))
    assert len(said) == 1 and "다르게 놓으셨네요" in said[0] and "P 조각" in said[0]
    assert "T 조각을" in said[0]
    assert a._line()[1] == ["soma_l", "soma_t"]
    assert "soma_p" not in a._cand(LT)
    assert a.cube_read("soma_t", T2_CELLS) == []  # 같은 판독을 또 받으면 조용히


def test_b7_reading_that_keeps_the_ready_piece_is_quiet(two):
    a = _soma_flow(two)
    a.holding["follower_1"] = ("soma_t", "soma_t_0")
    assert a.cube_read("soma_l", L_CELLS) == []
    assert a.bench.seen == {"soma_l": L_CELLS}
    assert a._line()[1] == ["soma_l", "soma_t"]


def test_a4_reading_with_no_solution_asks_to_put_it_back(two):
    a = _soma_flow(two)
    a.cube_read("soma_l", L_CELLS)
    t_over_l = [(0, 0, 0), (1, 0, 0), (2, 0, 0), (1, 1, 0)]  # L 과 겹친다 — 이어지는 해답 없음
    said = a.cube_read("soma_t", t_over_l)
    assert len(said) == 1 and "완성할 수 있는 경우가 없어요" in said[0] and "T 조각" in said[0]
    assert a.waiting == asm.NO_WAY


def test_e3_returned_piece_forgets_its_reading(two):
    a = _soma_flow(two)
    a.cube_read("soma_l", L_CELLS)
    a.returned("soma_l")
    assert a.bench.seen == {}


def test_new_assembly_forgets_old_readings(two):
    a = _soma_flow(two)
    a.cube_read("soma_l", L_CELLS)
    a.used_fn = lambda: list(a.pieces)  # 다 썼다 (큐브 완성)
    a.start()
    assert a.bench.seen == {}
