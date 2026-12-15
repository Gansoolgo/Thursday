"""소마 큐브 판독 부품 cube_live — PR2a: 시간 흐름 (#228). 로봇 · 카메라 없음.

CubeLive.step_view 는 카메라 사진 대신 '관찰'(Obs: 높이 지도 · 손 · 칸 출석 · 보관대 조각)을
받는다. 가짜 높이 지도(sim_depth)로 손 → 조용 → 읽기 흐름과 놓음 · 뺌 · 다 치움을 본다.
"""

from __future__ import annotations

import json
import random
from dataclasses import replace

import numpy as np
import pytest
from test_cube_live import build_order, wide, world, world_state

from app.core import soma
from app.skills.grasp import SHAPES
from app.vision import cube_live as cl
from app.vision import sim_depth as sd

LOOK = sd.Look(noise_mm=2.0, holes=0.02)
# 장면 시험(이 파일 · test_cube_live_ambig)은 이 배치를 가정한다 (L 먼저 · P 다음 · P 옆 띠 등).
# 12/11 A · B 모양을 실물에 맞게 바꾸자 solutions()[0] 이 달라져, 예전 첫 해답과 같은 배치
# (A · B 이름만 바뀜) 를 칸으로 골라 쓴다.
_SCENE = {
    "soma_a": {(0, 0, 2), (0, 1, 1), (0, 1, 2), (1, 0, 2)},
    "soma_b": {(0, 0, 0), (0, 0, 1), (0, 1, 0), (1, 0, 1)},
    "soma_l": {(0, 2, 0), (0, 2, 1), (0, 2, 2), (1, 2, 0)},
    "soma_p": {(1, 0, 0), (1, 1, 0), (1, 1, 1), (2, 1, 0)},
    "soma_t": {(1, 1, 2), (2, 0, 2), (2, 1, 2), (2, 2, 2)},
    "soma_v": {(2, 0, 0), (2, 0, 1), (2, 1, 1)},
    "soma_z": {(1, 2, 1), (1, 2, 2), (2, 2, 0), (2, 2, 1)},
}
SOL = next(s for s in soma.solutions() if all(set(s[k]) == v for k, v in _SCENE.items()))
ORDER = build_order(SOL)  # l p b a v z t


class Bench:
    """가짜 작업대: 조립 상태를 바꾸고, 손을 넣었다 빼며 시간을 흘려 관찰을 넣는다."""

    def __init__(self, look: sd.Look = LOOK, seed: int = 0, no_color: bool = False):
        self.live = cl.CubeLive()
        self.look = look
        self.rng = random.Random(seed)
        self.no_color = no_color
        self.t = 0.0

    def frame(self, asm: dict, hand: bool = False, slots=None, seen=frozenset(), dt: float = 0.5):
        view = wide(sd.render(asm, self.look, self.rng))
        if self.no_color:  # 실물 위 카메라: 큐브 위 색은 거의 못 봄
            view = replace(view, color=np.full(view.color.shape, "", dtype=object))
        rep = self.live.step_view(cl.Obs(view, self.t, hand=hand, slots=slots, seen=seen))
        self.t += dt
        return rep

    def place(self, asm: dict, slots=None, seen=frozenset()):
        """손을 넣었다 빼고 조용히 1.5초 → 마지막 보고."""
        self.frame(asm, hand=True, slots=slots, seen=seen)
        rep = None
        for _ in range(4):
            rep = self.frame(asm, slots=slots, seen=seen)
        return rep


def letter(p: str) -> str:
    return p[5:].upper()


def test_reads_once_after_hand_leaves():
    """손이 있을 동안은 읽지 않고, 손이 빠진 뒤 1초 조용하면 읽고, 계속 다시 읽어도 그대로다."""
    b = Bench()
    asm = {ORDER[0]: SOL[ORDER[0]]}
    assert b.frame(asm, hand=True).status == "hand"
    r = b.frame(asm)  # 손 빠지고 0.5초
    assert r.order == [] and r.status == "hand"
    for _ in range(2):
        r = b.frame(asm)
    assert r.order == [letter(ORDER[0])]
    assert r.status == "reading" and r.new == ORDER[0]
    for _ in range(4):
        r = b.frame(asm)
    assert r.order == [letter(ORDER[0])]


def test_reread_takes_change_only_when_seen_twice(monkeypatch):
    """12/15: 손 없이도 계속 다시 읽는다. 바뀐 결과는 두 번 연속 같을 때만 받는다."""
    b = Bench()
    one = {ORDER[0]: SOL[ORDER[0]]}
    r = b.place(one)
    assert r.order == [letter(ORDER[0])]
    two = {**one, ORDER[1]: SOL[ORDER[1]]}
    r = b.frame(two)  # 손이 안 보인 채 놓임 → 처음 본 결과는 아직 안 받음
    assert r.order == [letter(ORDER[0])]
    r = b.frame(two)  # 한 번 더 같은 결과 → 받음
    assert r.order == [letter(ORDER[0]), letter(ORDER[1])]
    monkeypatch.setattr(cl, "REREAD_S", None)  # 끄면 예전처럼 손이 빠질 때만 읽는다
    three = {**two, ORDER[2]: SOL[ORDER[2]]}
    for _ in range(3):
        r = b.frame(three)
    assert len(r.order) == 2


def test_seven_pieces_to_done():
    """7조각을 하나씩 → 순서 7개 · 상태 done · 남은 해답 수는 줄기만 한다."""
    b = Bench()
    asm: dict = {}
    ways = []
    for p in ORDER:
        asm = {**asm, p: SOL[p]}
        r = b.place(asm)
        ways.append(r.ways_left)
    assert r.order == [letter(p) for p in ORDER]
    assert r.status == "done"
    assert world_state(r.pieces, r.pose) == world_state(SOL, sd.POSE)
    assert all(a >= c for a, c in zip(ways, ways[1:], strict=False)) and ways[-1] >= 1


def _dead_end_second():
    """첫 조각 옆에 놓을 수는 있지만 이어지는 해답이 없는 두 번째 조각 자리."""
    first = ORDER[0]
    base = {first: SOL[first]}
    filled = SOL[first]
    for q in sorted(SHAPES):
        if q == first:
            continue
        for c in sorted(soma.placements(q), key=sorted):
            if c & filled or not soma.supported(c, filled) or min(z for *_, z in c) != 0:
                continue
            if not cl.ways_left({**base, q: c}):
                return base, q, c
    raise AssertionError("막힌 자리가 없음")


def test_dead_end_when_no_solution():
    """해답이 없는 자리에 놓으면 status dead_end, 남은 해답 0."""
    base, q, c = _dead_end_second()
    b = Bench()
    b.place(base)
    r = b.place({**base, q: c})
    assert r.new == q, r.order
    assert r.ways_left == 0 and r.status == "dead_end"


def test_slot_tells_which_piece_came_out():
    """색이 안 보이고 깊이가 흐리면 세 번째 조각을 '모름'으로 둘 때가 있다.
    칸 출석으로 '칸에서 빠진 조각은 A 뿐' 이면 A 로 읽어야 한다 (흐림 7 mm · 잡음 4 mm, 6번)."""
    look = sd.Look(noise_mm=4.0, blur_mm=7.0)
    a = ORDER[2]
    for seed in range(6):
        b = Bench(look, seed, no_color=True)
        b.live.blur_mm = 7.0
        asm: dict = {}
        for p in ORDER[:3]:
            asm = {**asm, p: SOL[p]}
            out = [q for q in ORDER if q not in asm]  # 아직 칸에 있는 조각
            slots = {f"S{i}": q for i, q in enumerate(out)}
            r = b.place(asm, slots=slots)
        assert r.order[-1] == letter(a), (seed, r.order)
        assert world(r.pieces[a], r.pose) == world(SOL[a], sd.POSE)


def test_back_to_slot_removes_from_cube():
    """큐브의 조각을 칸에 되돌려 놓으면 큐브에서 빼고 순서에 '-X'."""
    b = Bench()
    asm: dict = {}
    for p in ORDER[:3]:
        asm = {**asm, p: SOL[p]}
        b.place(asm, slots={f"S{i}": q for i, q in enumerate(ORDER) if q not in asm})
    last = ORDER[2]
    asm = {k: v for k, v in asm.items() if k != last}
    r = b.place(asm, slots={f"S{i}": q for i, q in enumerate(ORDER) if q not in asm})
    assert r.order[-1] == "-" + letter(last)
    assert last not in r.pieces and set(r.pieces) == set(ORDER[:2])


TOP_LAYER = (
    "맨 위층 조각을 빼도 솟은 넓이가 그대로라 '뺌' 으로 못 봄 (원래 판독기도 같음). "
    "'기둥이 낮아짐' 규칙을 넣어 봤지만 12/10 녹화에서 옮긴 조각을 3번 '뺌' 으로 읽어 뺐다 — "
    "실물은 칸으로 돌아온 것(칸 출석)으로 안다"
)


@pytest.mark.xfail(reason=TOP_LAYER, strict=True)
def test_removed_without_slots():
    """칸 정보 없이 큐브에서 맨 위 조각을 빼면 알아챈다 — 지금은 못 함 (TOP_LAYER)."""
    b = Bench()
    asm: dict = {}
    for p in ORDER[:4]:
        asm = {**asm, p: SOL[p]}
        b.place(asm)
    last = ORDER[3]
    asm = {k: v for k, v in asm.items() if k != last}
    r = b.place(asm)
    assert r.order[-1] == "-" + letter(last)
    assert set(r.pieces) == set(ORDER[:3])


def test_cleared_starts_over():
    """큐브를 다 치우면 처음부터 (조각 · 순서 · 자리 비움)."""
    b = Bench()
    asm: dict = {}
    for p in ORDER[:3]:
        asm = {**asm, p: SOL[p]}
        b.place(asm)
    r = b.place({})
    assert r.pieces == {} and r.order == [] and r.pose is None


def test_report_round_trip():
    """한방 v2 · 대화가 받을 모양: CubeReport → dict(JSON) → CubeReport 그대로."""
    b = Bench()
    asm = {p: SOL[p] for p in ORDER[:2]}
    b.place({ORDER[0]: SOL[ORDER[0]]})
    r = b.place(asm)
    d = json.loads(json.dumps(r.to_dict(), ensure_ascii=False))
    assert cl.CubeReport.from_dict(d) == r
    assert d["pieces"][ORDER[0]] and d["status"] in {"hand", "reading", "done", "dead_end"}


@pytest.mark.parametrize(
    "look",
    [
        sd.Look(holes=1.0),  # 깊이 한 장이 통째로 빔 (브리지 끊김)
        sd.Look(holes=0.5, dark_holes=1.0),  # 어두운 조각 윗면 + 여기저기 깊이 구멍
    ],
    ids=["depth-empty", "dark-holes"],
)
def test_missing_depth_is_not_cleared(look):
    """깊이를 못 잰 것은 '다 치움' 이 아니다 — 쌓은 조각 · 순서를 지우지 않는다 (#231 리뷰)."""
    b = Bench()
    asm: dict = {}
    for p in ORDER[:4]:
        asm = {**asm, p: SOL[p]}
        b.place(asm)
    before = b.live.report()
    b.look = look
    r = b.place(asm)
    assert r.pieces == before.pieces and r.order == before.order


def test_cube_gone_needs_measured_columns():
    """다 치움은 잰 기둥이 CLEAR_MIN_COLS 개 이상이고 그 기둥이 모두 낮을 때만."""
    b = Bench()
    asm = {ORDER[0]: SOL[ORDER[0]]}
    b.place(asm)
    empty = wide(sd.render({}, sd.Look(holes=0.0), b.rng))
    assert b.live.cube_gone(empty)
    hollow = wide(sd.render({}, sd.Look(holes=1.0), b.rng))
    assert not b.live.cube_gone(hollow)
