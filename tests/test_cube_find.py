"""원점(받침) 없이 큐브 자리 찾기 · 칸 번호 다시 매기기 · 그것으로 끝까지 읽기 (#16, 개인 시험).

로봇 · 카메라 없음: 가짜 깊이(sim_depth)로 큐브를 아무 자리 · 각도에 두고 읽는다.
"""

from __future__ import annotations

import random

import numpy as np
import pytest

from app.core import soma
from app.vision import cube_reader as cr
from app.vision import sim_depth as sd


def normalize(asm: dict) -> dict:
    """차지한 칸들의 x · y 최솟값이 0 이 되게 옮김 (원점 없는 좌표 = 감싸는 상자 모서리)."""
    cells = [c for cs in asm.values() for c in cs]
    if not cells:
        return {}
    mx, my = min(c[0] for c in cells), min(c[1] for c in cells)
    return {p: frozenset((x - mx, y - my, z) for x, y, z in cs) for p, cs in asm.items()}


def look(dx: float, dy: float, yaw: float, blur: float = 7.0) -> sd.Look:
    true = cr.CubePose(sd.POSE.x + dx, sd.POSE.y + dy, yaw)
    return sd.Look(noise_mm=2.0, holes=0.02, true_pose=true, blur_mm=blur)


# 가짜 지도는 큐브 둘레 30 mm 뿐이라 많이 돌리면 큐브가 지도 밖으로 나간다
@pytest.mark.parametrize("dx, dy, yaw", [(0, 0, 0), (8, -6, 7), (-10, 5, -12), (4, 3, 14)])
def test_find_cube_matches_footprint(dx, dy, yaw):
    rng = random.Random(3)
    sol = soma.solutions()[5]
    view = sd.render(sol, look(dx, dy, yaw), rng)
    found = cr.find_cube(view)
    assert found is not None
    assert abs(found.yaw_deg - yaw) < 3
    assert cr.reindex(sol, look(dx, dy, yaw).true_pose, found) == normalize(sol)


def test_find_cube_single_piece_any_spot():
    """첫 조각 하나만: 그 조각을 감싸는 상자 모서리가 원점이 된다 (받침 필요 없음)."""
    rng = random.Random(4)
    piece = {"soma_l": frozenset({(1, 1, 0), (2, 1, 0), (1, 2, 0), (1, 2, 1)})}
    lk = look(5, -7, 9)
    found = cr.find_cube(sd.render(piece, lk, rng))
    assert found is not None
    assert cr.reindex(piece, lk.true_pose, found) == normalize(piece)


def test_find_cube_none_when_empty():
    assert cr.find_cube(sd.render({}, look(0, 0, 0), random.Random(0))) is None


def test_reindex_shift_and_out_of_range():
    a = cr.CubePose(100.0, 100.0, 0.0)
    b = cr.CubePose(75.0, 100.0, 0.0)  # 원점이 한 칸 -x 로
    asm = {"soma_v": frozenset({(0, 0, 0), (1, 0, 0), (0, 1, 0)})}
    assert cr.reindex(asm, a, b) == {"soma_v": frozenset({(1, 0, 0), (2, 0, 0), (1, 1, 0)})}
    c = cr.CubePose(25.0, 100.0, 0.0)  # 세 칸 밀면 3×3 밖
    assert cr.reindex(asm, a, c) is None


@pytest.mark.parametrize("seed", range(6))
def test_read_auto_whole_cube_without_base(seed):
    """받침 없이 아무 자리에 큐브를 쌓아도 7조각을 끝까지 읽고, 틀리게는 읽지 않는다."""
    rng = random.Random(seed)
    sol = rng.choice(soma.solutions())
    lk = look(rng.uniform(-12, 12), rng.uniform(-12, 12), rng.uniform(-14, 14))
    truth: dict = {}
    state: dict = {}
    pose = None
    right = 0
    for _ in range(7):
        p = next(
            q
            for q in sorted(sol, key=lambda _: rng.random())
            if q not in truth
            and soma.supported(sol[q], frozenset().union(*truth.values()) if truth else frozenset())
        )
        truth[p] = sol[p]
        view = sd.render(truth, lk, rng)
        g, pose, before = cr.read_auto(state, view, pose, blur_mm=7.0)
        if g.piece is None:  # 모름이면 사람이 알려 준 정답으로 이어 간다
            state = normalize(truth)
            continue
        assert before is not None
        state = {**before, g.piece: g.cells}
        assert state == normalize(truth), f"틀림: {g.piece}"
        right += 1
    assert right >= 5


DEPTH_ONLY = "깊이만으로는 작은 조각 각도를 못 정함 (12/09) — 실물은 사진 각도(image_yaw)로"


@pytest.mark.xfail(reason=DEPTH_ONLY, strict=True)
def test_dark_piece_holes_keep_angle():
    """어두운 조각(보라 P) 윗면은 깊이가 비어 나온다 (12/08 녹화).

    구멍 때문에 각도가 틀리면 안 된다.

    실물에서 P 하나만 있을 때 구멍을 바닥(0)으로 봐서 각도가 −17° 로 나왔다 (실제 약 0°).
    """
    rng = random.Random(5)
    piece = {"soma_p": frozenset({(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)})}
    for yaw in (0.0, 6.0, -9.0):
        lk = look(3, -4, yaw)
        lk.dark_holes = 0.0
        lk.holes = 0.02
        view = sd.render(piece, lk, rng)
        # 윗면 가운데 칸들을 크게 비움 (실물처럼 덩어리로 빈다)
        X, Y = view.grid()
        u, v = lk.true_pose.to_cube(X, Y)
        hole = (u > 3) & (u < 47) & (v > 3) & (v < 22)
        view.height[hole] = float("nan")
        found = cr.find_cube(view)
        assert found is not None
        assert abs(found.yaw_deg - yaw) < 4, f"{yaw}° 인데 {found.yaw_deg:.1f}°"
        assert cr.reindex(piece, lk.true_pose, found) == normalize(piece)


@pytest.mark.xfail(reason="첫 각도가 깊이로는 틀려 앞 각도에 묶으면 굳음 (12/09)", strict=False)
def test_angle_stays_near_previous():
    """한 번 정한 큐브 각도는 다음 단계에서 크게 안 바뀐다 (조각을 위에 얹을 뿐, 큐브는 안 돈다)."""
    rng = random.Random(6)
    piece = {"soma_v": frozenset({(0, 0, 0), (1, 0, 0), (0, 1, 0)})}
    lk = look(0, 0, 4.0)
    view = sd.render(piece, lk, rng)
    prev = cr.CubePose(lk.true_pose.x, lk.true_pose.y, 4.0)
    found = cr.find_cube(view, prev)
    assert found is not None and abs(found.yaw_deg - 4.0) <= 4


def test_shadow_strip_is_not_filled():
    """조각 옆 깊이 그림자(한쪽만 조각)는 안 채우고, 윗면 구멍(둘러싸임)만 채운다 (12/09).

    그림자까지 채웠더니 P+B 덩어리가 96 mm 로 커져 '3칸보다 넓다'고 했다.
    """
    h = np.zeros((40, 40))
    h[10:30, 10:30] = 50.0  # 조각
    h[16:22, 16:22] = np.nan  # 윗면 구멍 (둘러싸임)
    h[2:10, 10:30] = np.nan  # 위쪽 그림자 띠 (한쪽만 조각)
    f = cr._fill_holes(h, 12.5)
    assert (f[16:22, 16:22] > 12.5).all()
    assert (f[2:9, 10:30] <= 12.5).all()
