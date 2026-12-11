"""가짜 위 깊이 · 색 카메라 (#16, 개인 시험) — 실물에서 생길 일을 일부러 섞는다.

render: 조립 상태 → 작업대 좌표 높이 지도 + 맨 위 색 지도 (cube_reader.TopView).
SCENARIOS: 이름 → 그 상황을 만드는 함수. '예상 못 한 일'도 넣었다 (손 · 밀어 넣기 · 둘 한꺼번에 등).
"""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass, field, replace

import cv2
import numpy as np

from app.core import soma
from app.vision.cube_reader import CUBE_MM, CubePose, TopView

POSE = CubePose(262.5, 92.5, 0.0)  # sim_world.CUBE_ORIGIN_MM 과 같은 자리
MM_PER_PX = 2.0
MARGIN_MM = 30.0
DARK = {"soma_a", "soma_v"}  # 갈색 · 보라 — 깊이 카메라 빛을 잘 먹어 구멍이 나기 쉬운 색으로 가정
LOOK_ALIKE = {
    "soma_a": "soma_z",
    "soma_z": "soma_a",
    "soma_p": "soma_l",
    "soma_l": "soma_p",
}  # 갈↔빨, 노↔주


@dataclass
class Look:
    """카메라 한 번 볼 때의 조건."""

    noise_mm: float = 2.0
    holes: float = 0.02  # 아무 곳이나 못 재는 비율
    dark_holes: float = 0.0  # 어두운 조각 윗면에서 못 재는 비율
    true_pose: CubePose = POSE  # 실제 큐브 자리 (읽는 쪽은 POSE 로 안다고 생각)
    lift: dict[str, float] = field(default_factory=dict)  # 조각 → 덜 끼워져 떠 있는 높이 mm
    lift_cells: dict[tuple, float] = field(
        default_factory=dict
    )  # 칸 → 떠 있는 높이 (비스듬히 걸침)
    hand: tuple[float, float, float, float] | None = None  # 손 네모 (x0, y0, x1, y1) 작업대 mm
    color_swap: float = 0.0  # 비슷한 색을 바꿔 보는 비율 (기둥마다)
    edge_mm: float = 0.0  # 칸 경계 근처 깊이 튐 (mm, 경계 3 mm 안)
    blur_mm: float = 0.0  # 높이 흐림 (가우스 시그마 mm) — 실제 HP60C 위 카메라는 약 7 mm
    shadow_mm: float = 0.0  # 높은 턱 한쪽 옆에 깊이 없는 띠 (mm) — 실물에서 보임
    height_scale: float = 1.0  # 높이 비율 오차 (실물 두 층이 50~65 mm 로 읽힘)


def render(asm: dict[str, frozenset], look: Look, rng: random.Random) -> TopView:
    pose = look.true_pose
    size = 3 * CUBE_MM + 2 * MARGIN_MM
    n = int(size / MM_PER_PX)
    x0, y0 = POSE.x - MARGIN_MM, POSE.y - MARGIN_MM
    xs = x0 + (np.arange(n) + 0.5) * MM_PER_PX
    ys = y0 + (np.arange(n) + 0.5) * MM_PER_PX
    X, Y = np.meshgrid(xs, ys)
    u, v = pose.to_cube(X, Y)
    height = np.zeros((n, n))
    color = np.full((n, n), "", dtype=object)
    top: dict[tuple[int, int], tuple[float, str]] = {}
    for p, cs in asm.items():
        for x, y, z in cs:
            h = (z + 1) * CUBE_MM + look.lift.get(p, 0.0) + look.lift_cells.get((x, y, z), 0.0)
            if h > top.get((x, y), (-1.0, ""))[0]:
                top[(x, y)] = (h, p)
    nrs = np.random.default_rng(rng.randrange(1 << 30))
    for (i, j), (h, p) in top.items():
        sel = (
            (u >= i * CUBE_MM)
            & (u < (i + 1) * CUBE_MM)
            & (v >= j * CUBE_MM)
            & (v < (j + 1) * CUBE_MM)
        )
        height[sel] = h
        shown = LOOK_ALIKE.get(p, p) if rng.random() < look.color_swap else p
        color[sel] = shown
        if p in DARK and look.dark_holes:
            height[sel & (nrs.random(sel.shape) < look.dark_holes)] = np.nan
    height *= look.height_scale
    if look.blur_mm:
        height = cv2.GaussianBlur(height, (0, 0), look.blur_mm / MM_PER_PX)
    if look.shadow_mm:
        k = max(1, int(round(look.shadow_mm / MM_PER_PX)))
        nb = np.full_like(height, 0.0)
        nb[:, :-k] = height[:, k:]  # 오른쪽 이웃이 15 mm 넘게 높으면 깊이 없음
        dark = (nb - height) > 15
        for s in range(1, k):
            dark[:, :-s] |= (nb - height)[:, s:] > 15
    if look.edge_mm:
        near = (np.abs(u / CUBE_MM - np.round(u / CUBE_MM)) * CUBE_MM < 3) | (
            np.abs(v / CUBE_MM - np.round(v / CUBE_MM)) * CUBE_MM < 3
        )
        height[near] += nrs.normal(0, look.edge_mm, near.sum())
    height = height + nrs.normal(0, look.noise_mm, height.shape)
    height[nrs.random(height.shape) < look.holes] = np.nan
    if look.shadow_mm:
        height[dark] = np.nan
    if look.hand:
        a, b, c, d = look.hand
        height[(X >= a) & (X <= c) & (Y >= b) & (Y <= d)] = 120.0  # 손등 높이
        color[(X >= a) & (X <= c) & (Y >= b) & (Y <= d)] = ""
    return TopView(height, color, x0, y0, MM_PER_PX)


# ---------------- 상황 ----------------
# 각 상황: (놓기 전 조립, 놓을 조각, 놓을 자리, rng)
#   → (실제로 된 조립, 보는 조건, 정답(조각, 칸) 또는 None)
# 정답 None = '하나의 새 조각'으로 읽으면 안 되는 상황 (모른다고 해야 맞음).
Case = Callable[[dict, str, frozenset, random.Random], tuple[dict, Look, tuple | None]]


def _plain(look: Look) -> Case:
    return lambda before, p, c, rng: ({**before, p: c}, look, (p, c))


def _turned(dx: float, dy: float, yaw: float) -> Case:
    return _plain(Look(true_pose=replace(POSE, x=POSE.x + dx, y=POSE.y + dy, yaw_deg=yaw)))


def _not_seated(before, p, c, rng):
    """덜 끼움 — '눌러 주세요'라고 해야 맞다 (정답 None)."""
    return {**before, p: c}, Look(lift={p: 9.0}), None


def _hand(before, p, c, rng):
    return {**before, p: c}, Look(hand=(POSE.x + 30, POSE.y - 40, POSE.x + 90, POSE.y + 40)), None


def _two_at_once(before, p, c, rng):
    after = {**before, p: c}
    filled = frozenset().union(*after.values())
    more = [
        (q, s[q])
        for s in soma.matching(after)
        for q in soma.SHAPES
        if q not in after and soma.supported(s[q], filled)
    ]
    if not more:
        return after, Look(), (p, c)
    q, cq = rng.choice(sorted(more, key=lambda t: (t[0], sorted(t[1]))))
    return {**after, q: cq}, Look(), None


def _slid_under(before, p, c, rng):
    """다른 조각 아래로 밀어 넣음 — 위에서 새 칸이 하나도 안 보이는 자리가 있으면 그걸 쓴다."""
    filled = frozenset().union(*before.values()) if before else frozenset()
    tops = {(x, y): max(z for (a, b, z) in filled if (a, b) == (x, y)) for (x, y, _) in filled}
    hidden = [
        cc
        for cc in soma.placements(p)
        if cc.isdisjoint(filled)
        and soma.supported(cc, filled)
        and all((x, y) in tops and z < tops[(x, y)] for x, y, z in cc)
    ]
    if not hidden:
        return {**before, p: c}, Look(), (p, c)
    return {**before, p: rng.choice(sorted(hidden, key=sorted))}, Look(), None


def _tilted(before, p, c, rng):
    """한쪽 끝이 다른 조각에 걸려 비스듬히 — 그 조각의 가장 오른쪽 칸들만 15 mm 뜸."""
    xmax = max(x for x, _, _ in c)
    return {**before, p: c}, Look(lift_cells={k: 15.0 for k in c if k[0] == xmax}), None


def _beside_cube(before, p, c, rng):
    """큐브 옆 매트에 잠깐 내려놓음 — 큐브 안은 그대로."""
    return dict(before), Look(), None


def _took_back(before, p, c, rng):
    return dict(before), Look(), None  # 놓았다가 다시 뺌 → 바뀐 것 없음


SCENARIOS: dict[str, Case] = {
    "기본 (잡음 2 mm)": _plain(Look()),
    "잡음 5 mm · 구멍 10%": _plain(Look(noise_mm=5.0, holes=0.10)),
    "어두운 조각 윗면 구멍 60%": _plain(Look(dark_holes=0.6)),
    "칸 경계 깊이 튐 15 mm": _plain(Look(edge_mm=15.0)),
    "큐브 5 mm 밀림": _turned(5, 0, 0),
    "큐브 10 mm 밀림": _turned(10, 6, 0),
    "큐브 5° 돌아감": _turned(0, 0, 5),
    "큐브 12° 돌아감": _turned(0, 0, 12),
    "덜 끼움 (9 mm 뜸, 눌러 달라고 해야 함)": _not_seated,
    "비슷한 색 헷갈림 30%": _plain(Look(color_swap=0.3)),
    "실물 위 카메라처럼 흐림 7 mm": _plain(Look(blur_mm=7.0)),
    "실물처럼 흐림 7 mm + 턱 옆 구멍 + 높이 +10%": _plain(
        Look(blur_mm=7.0, shadow_mm=6.0, height_scale=1.1)
    ),
    "[예상 밖] 손이 아직 위에": _hand,
    "[예상 밖] 두 조각 한꺼번에": _two_at_once,
    "[예상 밖] 다른 조각 아래로 밀어 넣음": _slid_under,
    "[예상 밖] 놓았다가 다시 뺌": _took_back,
    "[예상 밖] 비스듬히 걸침 (한쪽 15 mm 뜸)": _tilted,
    "[예상 밖] 큐브 옆에 잠깐 내려놓음": _beside_cube,
    "[예상 밖] 큐브를 툭 쳐서 20 mm · 15° 움직임": _turned(14, -14, 15),
}


def trial(case: Case, rng: random.Random, read: Callable) -> list[str]:
    """무작위 조립 한 번 내내 이 상황을 섞어 보고 단계마다 결과: 맞음 · 모름 · 틀림."""
    asm: dict[str, frozenset] = {}
    out = []
    for _ in range(7):
        sols = soma.matching(asm)
        filled = frozenset().union(*asm.values()) if asm else frozenset()
        opts = sorted(
            {(p, s[p]) for s in sols for p in s if p not in asm and soma.supported(s[p], filled)},
            key=lambda t: (t[0], sorted(t[1])),
        )
        if not opts:
            break
        p, c = rng.choice(opts)
        after, look, truth = case(asm, p, c, rng)
        g = read(asm, render(after, look, rng), POSE)
        if g.piece is None:
            out.append("모름")
        elif truth is not None and (g.piece, g.cells) == truth:
            out.append("맞음")
        else:
            out.append("틀림")
        asm = {**asm, p: c}  # 다음 단계는 사람이 바로잡았다고 보고 정답 상태에서 이어감
    return out
