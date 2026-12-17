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
# (A · B 이름만 바뀜) 를 칸으로 골라 쓴다. 12/14 팀 이름으로 A · B 를 또 맞바꿔 (grasp.SHAPES)
# 같은 배치를 이름만 바꿔 쓴다. 12/15 실물 확인으로 A · B 모양을 다시 맞바꿔 (초록 A = (1, 0, 1))
# 이름을 또 바꿔 쓴다.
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


def test_seat_needs_two_clean_depth_reads(monkeypatch):
    b = Bench()
    one = {ORDER[0]: SOL[ORDER[0]]}
    b.place(one)
    live = b.live
    live.ambiguous = []
    live._ask("seat", "높이 확인", [letter(ORDER[0])])
    monkeypatch.setattr(live, "_read_once", lambda obs: setattr(live, "ambiguous", []))
    expected = live._expect(live.state)
    errors = iter((0, np.nan, 0, 17, 0, 0))
    monkeypatch.setattr(live, "_hts", lambda view, pose: expected + next(errors))
    for _ in range(5):
        assert b.frame(one).ambiguous
    assert not b.frame(one).ambiguous
    live._ask("check", "모양 확인", [letter(ORDER[0])])
    assert b.frame(one).ambiguous and b.frame(one).ambiguous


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


def test_single_piece_replaced_outside_slots():
    """넓게 놓인 T를 치우고 세운 L을 놓는다. T도 칸 밖에 남아 있다."""
    b = Bench()
    flat = next(c for c in soma.placements("soma_t") if all(z == 0 for _, _, z in c))
    slots = {str(i): q for i, q in enumerate(ORDER) if q not in {"soma_t", "soma_l"}}
    first = b.place({"soma_t": flat}, slots=slots)
    assert set(first.pieces) == {"soma_t"}
    r = b.place({"soma_l": SOL["soma_l"]}, slots=slots)
    assert set(r.pieces) == {"soma_l"}
    assert "-T" in r.order


@pytest.mark.parametrize("count", [4, 7])
def test_removed_without_slots(count):
    """칸 정보 없이 큐브에서 맨 위 조각을 빼면 다시 놓을 때까지 추적한다."""
    b = Bench()
    asm: dict = {}
    for p in ORDER[:count]:
        asm = {**asm, p: SOL[p]}
        b.place(asm)
    last = ORDER[count - 1]
    asm = {k: v for k, v in asm.items() if k != last}
    r = b.place(asm)
    assert r.order[-1] == "-" + letter(last)
    assert set(r.pieces) == set(ORDER[: count - 1])
    r = b.place({**asm, last: SOL[last]})
    assert set(r.pieces) == set(ORDER[:count])
    assert r.order[-1] == letter(last)
    assert world_state(r.pieces, r.pose) == world_state({**asm, last: SOL[last]}, sd.POSE)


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


def test_refit_preserves_pieces_after_quarter_turn():
    """조립 전체를 직각으로 돌리고 새 조각을 얹어도 이전 조각의 모양은 보존한다."""
    before = {k: SOL[k] for k in ORDER[:2]}
    rotated = {k: frozenset((2 - y, x, z) for x, y, z in SOL[k]) for k in ORDER[:3]}
    view = wide(sd.render(rotated, LOOK, random.Random(3)))

    def color(pose):
        h, observed = cl.cr.columns(view, pose)

        def check(asm):
            _, top = cl.cr._levels(asm)
            return float(np.mean((np.array(top) != observed) & (h > 12)))

        return check

    result = cl._refit_added(before, [ORDER[2]], view, color, None, 0)
    assert result is not None
    assert world_state(result.state, result.pose) == world_state(rotated, sd.POSE)


def test_reindex_rejects_bent_piece():
    """각 칸을 따로 반올림하면 T 가운데가 끊기는 경우 새 격자를 거절한다."""
    old = cl.cr.CubePose(308, 55, 9)
    new = cl.cr.CubePose(302, 71, -18)
    shape = frozenset({(2, 0, 1), (2, 0, 2), (1, 0, 1), (2, 0, 0)})
    assert cl.cr.reindex({"soma_t": shape}, old, new) is None


@pytest.mark.parametrize("mode", ["standard", "blur", "shift", "turn", "tilt"])
@pytest.mark.parametrize("index", range(4))
def test_remove_and_restore_after_motion(mode, index):
    """이미 읽은 4~7개에서 마지막 조각을 빼고 다시 놓는다. 위치와 모양도 확인한다."""
    sol = soma.solutions()[index * 811]
    order = build_order(sol)
    before = {p: sol[p] for p in order[: 4 + index]}
    rest = {p: sol[p] for p in order[: 3 + index]}
    look = sd.Look(noise_mm=3, holes=0.08, blur_mm=6) if mode == "blur" else LOOK
    b = Bench(look, seed=index)
    live = b.live
    live.blur_mm = look.blur_mm
    live.state = dict(before)
    live.pose = sd.POSE
    live.order = [letter(p) for p in before]
    live.last_px = int((sd.render(before, look, random.Random(index)).height > cl.RAISED_MM).sum())
    dx, dy, yaw = {"shift": (7, -5, 4), "turn": (75, 0, 90), "tilt": (15, -6, 15)}.get(
        mode, (0, 0, 0)
    )
    pose = cl.cr.CubePose(sd.POSE.x + dx, sd.POSE.y + dy, yaw)
    b.look = replace(look, true_pose=pose)
    for asm in (rest, before):
        result = b.place(asm)
        assert world_state(result.pieces, result.pose) == world_state(asm, pose)


def test_complete_cube_rotated_without_removing():
    """완성 후 높이가 변하지 않아도 윗면의 색을 보고 회전 방향을 따라간다."""
    b = Bench()
    b.live.state = dict(SOL)
    b.live.pose = sd.POSE
    b.live.order = [letter(p) for p in ORDER]
    b.live.last_px = int((sd.render(SOL, LOOK, random.Random(0)).height > cl.RAISED_MM).sum())
    pose = cl.cr.CubePose(sd.POSE.x + 75, sd.POSE.y, 90)
    b.look = replace(LOOK, true_pose=pose)
    result = b.place(SOL)
    assert result.order == [letter(p) for p in ORDER]
    assert world_state(result.pieces, result.pose) == world_state(SOL, pose)


def test_rotation_does_not_drop_dark_piece():
    """옛 자리가 비고 깊이 면적이 줄어도 두 사진에 P가 보이면 순서를 유지한다."""
    b = Bench()
    piece = "soma_p"
    asm = {piece: SOL[piece]}
    b.place(asm)
    live = b.live
    old = live.pose
    live.pose = replace(old, x=old.x + 75)
    live._shape = lambda *_: ({"known": 100, "patch": 80}, {"known": 75, "patch": 60})
    view = wide(sd.render(asm, LOOK, b.rng))
    live._unsure(view, b.t, live.last_px // 2, None, True, False, 0)
    assert live.order == ["P", "P~"]
    assert world_state(live.state, live.pose) == world_state(asm, sd.POSE)


def test_missing_color_in_both_views_defers_weak_guess():
    """양쪽 모두 다른 조각만 보이면 높이가 맞지 않는 새 조각을 추가하지 않는다."""
    live = cl.CubeLive()
    piece = ORDER[0]
    guess = cl.cr.Guess(piece, SOL[piece], 35, 0, 1)
    reading = cl.Reading(guess, sd.POSE, {})
    live._shape = lambda *_: ({"known": 100, "patch": 0}, {"known": 75, "patch": 1})
    assert live._verify_weak(reading, [piece], None) is None
    live._shape = lambda *_: ({"known": 100, "patch": 0}, {"known": 75, "patch": 45})
    assert live._verify_weak(reading, [piece], None) is reading


def test_relocate_first_piece_before_adding_second():
    """첫 조각을 10 cm 옮기며 둘째를 놓으면 현재 사진을 기준으로 두 조각을 맞춘다."""
    asm = {k: SOL[k] for k in ORDER[:2]}
    view = wide(sd.render(asm, LOOK, random.Random(5)))
    old = replace(sd.POSE, x=sd.POSE.x + 100)
    r = cl.read_view({ORDER[0]: SOL[ORDER[0]]}, view, old, left=[ORDER[1]])
    assert r.guess.piece == ORDER[1]
    assert world_state(r.state, r.pose) == world_state(asm, sd.POSE)
