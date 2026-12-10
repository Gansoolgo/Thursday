"""소마 큐브 판독 부품 cube_live — PR3: 애매함 판단 (#228). 로봇 · 카메라 없음.

판독기가 확실하지 않을 때 사람에게 물을 거리를 CubeReport.ambiguous 에 담는다.
[{"kind": "multi|unread|seat|check|offset|place|color", "say": 말, "options": [...], "t": 시각}]
물을 거리는 '방금 읽은 일'에 대한 것만 남고, 다음 읽기가 시작되면 지워진다.
"""

from __future__ import annotations

import numpy as np
from test_cube_live import wide
from test_cube_live_step import ORDER, SOL, Bench, letter

from app.vision import cube_live as cl
from app.vision import sim_depth as sd

FIRST = {ORDER[0]: SOL[ORDER[0]]}  # L 하나
SECOND = {**FIRST, ORDER[1]: SOL[ORDER[1]]}  # L + P


class Edit(Bench):
    """가짜 높이 지도를 사람 손이 만든 것처럼 고친다 (덩어리 · 삐져나온 띠) + 색 비교 결과 흉내."""

    def __init__(self, edit=None, shape=None, **kw):
        super().__init__(**kw)
        self.edit, self.shape = edit, shape

    def frame(self, asm, hand=False, slots=None, seen=frozenset(), dt=0.5):
        view = wide(sd.render(asm, self.look, self.rng))
        if self.edit:
            self.edit(view)
        fill = None
        if self.shape:  # 카메라 쪽 결과 흉내: (칸, 보관대, 색 비교, 사진 각도, 모양 비교)
            fill = lambda: (slots, seen, None, None, self.shape)  # noqa: E731
        obs = cl.Obs(view, self.t, hand=hand, slots=slots, seen=seen, fill=fill)
        rep = self.live.step_view(obs)
        self.t += dt
        return rep


def raise_cells(cells_ij, h):
    """큐브 칸 (i, j) 들을 높이 h mm 로 — 조각이 아닌 물건."""

    def edit(view):
        X, Y = view.grid()
        u, v = sd.POSE.to_cube(X, Y)
        for i, j in cells_ij:
            sel = (u >= i * 25) & (u < i * 25 + 25) & (v >= j * 25) & (v < j * 25 + 25)
            view.height[sel] = np.maximum(view.height[sel], h)

    return edit


def strip_outside(view):
    """P 의 (2, 1) 칸 바로 바깥(큐브 밖 8~25 mm)에 25 mm 높이 띠 — 조각이 큐브 밖으로 비켜 있음."""
    X, Y = view.grid()
    u, v = sd.POSE.to_cube(X, Y)
    view.height[(u >= 83) & (u < 100) & (v >= 25) & (v < 50)] = 25.0


def kinds(rep) -> list[str]:
    return [a["kind"] for a in rep.ambiguous]


def test_two_at_once_says_multi():
    """두 개를 한꺼번에 놓으면 multi — '하나씩 놓아 주세요'."""
    b = Bench()
    b.place(FIRST)
    r = b.place({**SECOND, ORDER[2]: SOL[ORDER[2]]})
    assert "multi" in kinds(r), (r.order, r.ambiguous)
    a = next(a for a in r.ambiguous if a["kind"] == "multi")
    assert a["say"] and isinstance(a["t"], float)


def test_unknown_bump_says_unread():
    """남은 조각이 모두 칸에 있는데 큐브가 조각 하나 넘게 높아짐 → 못 읽음 · 보기는 남은 조각."""
    others = {f"S{i + 1}": p for i, p in enumerate(q for q in sorted(SOL) if q != ORDER[0])}
    b = Edit()
    b.place(FIRST)
    b.edit = raise_cells([(2, 2), (2, 3)], 50.0)  # 판독 격자는 L(가짜 장면 j=2)에서 시작
    r = b.place(FIRST, slots=others)
    assert r.order == [letter(ORDER[0])]
    a = next(a for a in r.ambiguous if a["kind"] == "unread")
    assert sorted(a["options"]) == sorted(letter(q) for q in SOL if q != ORDER[0])


def test_lifted_piece_says_seat():
    """20 mm 떠 있게 놓으면 seat — '꾹 눌러 끼워 주세요', 보기는 읽은 조각."""
    b = Bench()
    b.place(FIRST)
    b.look = sd.Look(noise_mm=2.0, holes=0.02, lift={ORDER[1]: 20.0})
    r = b.place(SECOND)
    assert r.new == ORDER[1]
    a = next(a for a in r.ambiguous if a["kind"] == "seat")
    assert a["options"] == [letter(ORDER[1])]


def test_seated_piece_asks_nothing():
    """제대로 놓으면 아무것도 묻지 않는다 (괜히 묻지 않기)."""
    b = Bench()
    b.place(FIRST)
    r = b.place(SECOND)
    assert r.new == ORDER[1] and r.ambiguous == []


def test_sticking_out_says_offset():
    """조각 옆 큐브 바깥에 솟은 점이 많으면 offset — '큐브 쪽으로 붙여 주세요'."""
    b = Edit()
    b.place(FIRST)
    b.edit = strip_outside
    r = b.place(SECOND)
    assert r.new == ORDER[1]
    assert "offset" in kinds(r), r.ambiguous


def test_questions_cleared_by_next_reading():
    """떠 있다고 물은 뒤, 다음 조각을 읽으면 앞 질문은 지워진다."""
    b = Bench()
    b.place(FIRST)
    b.look = sd.Look(noise_mm=2.0, holes=0.02, lift={ORDER[1]: 20.0})
    assert "seat" in kinds(b.place(SECOND))
    b.look = sd.Look(noise_mm=2.0, holes=0.02)
    r = b.place({**SECOND, ORDER[2]: SOL[ORDER[2]]})
    assert r.new == ORDER[2] and "seat" not in kinds(r)


def test_color_mismatch_says_color():
    """두 카메라 다 새 조각 자리 색이 85% 넘게 다르면 color, 둘 중 하나라도 맞으면 묻지 않음."""

    def shape(miss_side, miss_top):
        return lambda piece, asm, pose: (dict(n=100, miss=miss_side), dict(n=100, miss=miss_top))

    b = Edit(shape=shape(0.9, 0.95))
    b.place(FIRST)
    r = b.place(SECOND)
    assert "color" in kinds(r), r.ambiguous
    b = Edit(shape=shape(0.9, 0.3))
    b.place(FIRST)
    assert "color" not in kinds(b.place(SECOND))


def test_ambiguous_round_trip():
    """물을 거리도 to_dict → from_dict 로 그대로 (한방 화면 · 대화로 보낼 때)."""
    b = Bench()
    b.place(FIRST)
    b.look = sd.Look(noise_mm=2.0, holes=0.02, lift={ORDER[1]: 20.0})
    r = b.place(SECOND)
    assert cl.CubeReport.from_dict(r.to_dict()).ambiguous == r.ambiguous != []
