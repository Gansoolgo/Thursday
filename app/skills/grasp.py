"""잡을 자리 고르기 — 소마 조각을 집게로 어디를 어느 방향으로 잡을지 계산한다 (#4).

규칙 (2026-12-01 실험: docs/records/experiments/2026-12-01_4_soma-grasp-teach.md)
- 집게는 위에서 수직으로 내려와 손가락 두 개로 **마주 보는 두 면**을 잡는다.
- 그래서 잡는 칸(또는 한 줄로 이어진 칸들)은 손가락이 닿는 양쪽 바깥이 비어 있어야 한다.
  ㄱ자 모서리 칸처럼 한쪽 면에 다른 칸이 붙어 있으면 손가락이 못 들어간다.
- 잡는 칸 바로 위에 다른 칸이 있으면 집게 몸통이 부딪힌다. 손가락이 내려가는 길(잡는 층과
  그 위층의 바깥 칸)도 비어 있어야 한다. 잡는 층보다 아래층은 손가락이 내려가지 않으므로 상관없다.
- 잡는 폭(칸 수 × 한 칸)은 집게 최대 벌림에서 여유를 뺀 값보다 작아야 한다.
- 후보가 여럿이면 잡는 곳이 무게중심(위에서 본)에 가까운 순서. 들 때 덜 기운다.

좌표
- 조각 칸: 조각 자기 좌표의 정수 칸 (x, y, z). z = 0 이 바닥층, z 는 위로.
- 작업대 좌표 `table` (interfaces.md 0장): mm. 조각의 위치(pose_mm)는 위에서 본 무게중심.
  yaw_deg 는 조각 자기 x 축이 작업대 x 축에서 반시계로 돈 각도.
- 집게 방향(yaw_deg)은 손가락이 닫히는 방향. 180° 돌려도 같으므로 [-90, 90) 으로 맞춘다.

카메라가 조각 종류 · 위치 · 각도를 알아내고(#7 · #101), 이 결과를 IK(#4)가 관절값으로 바꾼다.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

Cell = tuple[int, int, int]

# 바닥에 놓인 기본 자세 (위에서 본 그림: docs/prep 입력표와 같은 모양).
# A · B 는 거울상. 실물 (12/15 확인): soma_a = 초록, 솟은 칸 (1, 0, 1) = 오른나사 ·
# soma_b = 갈색, 솟은 칸 (0, 1, 1) = 왼나사. 12/11 기록(2026-12-11_grasp-blockers.md 4-8)의
# 색 · 모양 짝은 12/15 실물 확인에서 반대로 나왔다.
# 나사 방향: 바닥 L 의 모퉁이에서 솟은 칸 쪽으로 가는 길 (아래 · 옆 · 옆) 의 세 방향 벡터 곱이
# + 면 오른나사 (오른손 나선), - 면 왼나사.
SHAPES: dict[str, tuple[Cell, ...]] = {
    "soma_v": ((0, 0, 0), (1, 0, 0), (0, 1, 0)),
    "soma_l": ((0, 0, 0), (1, 0, 0), (2, 0, 0), (0, 1, 0)),
    "soma_t": ((0, 0, 0), (1, 0, 0), (2, 0, 0), (1, 1, 0)),
    "soma_z": ((0, 0, 0), (1, 0, 0), (1, 1, 0), (2, 1, 0)),
    "soma_p": ((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)),
    "soma_a": ((0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 0, 1)),
    "soma_b": ((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 1, 1)),
}
AXES = {"x": (1, 0), "y": (0, 1)}


@dataclass(frozen=True)
class Grasp:
    """잡는 법 하나."""

    cells: tuple[Cell, ...]  # 잡는 칸 (조각 자기 좌표)
    axis: str  # 조각 자기 좌표에서 손가락이 닫히는 축 "x" | "y"
    width_mm: float  # 손가락 사이 (잡는 칸들의 그 축 길이)
    center_mm: tuple[float, float, float]  # 작업대 좌표: 잡는 칸들의 가운데 (z = 그 층 가운데 높이)
    yaw_deg: float  # 작업대에서 손가락이 닫히는 방향 [-90, 90)
    com_dist_mm: float  # 위에서 본 무게중심과 잡는 곳 사이 거리 (작을수록 덜 기욺)


def _check_cells(cells: Iterable[Cell]) -> tuple[Cell, ...]:
    cs = tuple(tuple(int(v) for v in c) for c in cells)
    if not cs:
        raise ValueError("칸이 없습니다")
    if len(set(cs)) != len(cs):
        raise ValueError("같은 칸이 두 번 있습니다")
    if min(c[2] for c in cs) != 0:
        raise ValueError("바닥층(z = 0)에 칸이 있어야 합니다")
    return cs


def grasp_cells(cells: Iterable[Cell], max_cells: int = 2):
    """잡을 수 있는 (칸들, 축) 을 모두 찾는다. 폭 · 점수는 보지 않는다."""
    cs = _check_cells(cells)
    occ = set(cs)
    out = []
    for z in sorted({c[2] for c in cs}):
        layer = [c for c in cs if c[2] == z]
        for name, (dx, dy) in AXES.items():
            for start in layer:
                # 한 줄로 이어진 칸 k 개: start 부터 축 방향으로
                for k in range(1, max_cells + 1):
                    run = tuple((start[0] + dx * i, start[1] + dy * i, z) for i in range(k))
                    if any(c not in occ for c in run):
                        break
                    before = (start[0] - dx, start[1] - dy)
                    after = (run[-1][0] + dx, run[-1][1] + dy)
                    zmax = max(c[2] for c in cs)
                    # 손가락 길: 양쪽 바깥 칸이 잡는 층과 그 위층에서 비어 있어야 함
                    finger_ok = all(
                        (x, y, zz) not in occ
                        for (x, y) in (before, after)
                        for zz in range(z, zmax + 1)
                    )
                    # 집게 몸통: 잡는 칸들 위가 비어 있어야 함
                    palm_ok = all(
                        (c[0], c[1], zz) not in occ for c in run for zz in range(z + 1, zmax + 1)
                    )
                    if finger_ok and palm_ok:
                        out.append((run, name))
    return out


def piece_corners(
    cells: Iterable[Cell], pose_mm: tuple[float, float], yaw_deg: float, cube_mm: float
) -> list[tuple[float, float, float]]:
    """조각의 칸 모서리 (작업대 좌표 mm). plan_grasps 와 같은 기준 (위에서 본 무게중심 · 각도)."""
    cs = _check_cells(cells)
    cx = sum(c[0] for c in cs) / len(cs)
    cy = sum(c[1] for c in cs) / len(cs)
    rad = math.radians(yaw_deg)
    cos, sin = math.cos(rad), math.sin(rad)
    out = []
    for c in cs:
        for du in (-0.5, 0.5):
            for dv in (-0.5, 0.5):
                u = (c[0] + du - cx) * cube_mm
                v = (c[1] + dv - cy) * cube_mm
                x = pose_mm[0] + u * cos - v * sin
                y = pose_mm[1] + u * sin + v * cos
                for dz in (0.0, 1.0):
                    out.append((x, y, (c[2] + dz) * cube_mm))
    return out


def lower_first(grasps: Iterable[Grasp]) -> list[Grasp]:
    """아래층 칸 잡기를 앞으로 (같은 층 안 순서는 그대로).

    2층 칸 잡기는 실물 확인 전이라 (12/11 결정 12) 1층 잡기가 모두 안 될 때만 쓴다.
    """
    return sorted(grasps, key=lambda g: g.center_mm[2])


def plan_grasps(
    cells: Iterable[Cell],
    pose_mm: tuple[float, float],
    yaw_deg: float,
    cube_mm: float,
    max_open_mm: float,
    clearance_mm: float = 5.0,
) -> list[Grasp]:
    """조각이 작업대에 놓인 위치 · 각도에서 잡는 법을 좋은 순서로 돌려준다. 없으면 빈 목록.

    pose_mm: 위에서 본 무게중심의 작업대 좌표 (x, y). max_open_mm: 집게 최대 벌림.
    """
    cs = _check_cells(cells)
    if cube_mm <= 0 or max_open_mm <= 0:
        raise ValueError("cube_mm, max_open_mm 은 0 보다 커야 합니다")
    cx = sum(c[0] for c in cs) / len(cs)
    cy = sum(c[1] for c in cs) / len(cs)
    rad = math.radians(yaw_deg)
    cos, sin = math.cos(rad), math.sin(rad)
    max_cells = max(1, int((max_open_mm - clearance_mm) // cube_mm))
    found = []
    for run, axis in grasp_cells(cs, max_cells=max_cells):
        width = len(run) * cube_mm
        if width > max_open_mm - clearance_mm:
            continue
        # 조각 자기 좌표 (칸 가운데, 무게중심 기준) → mm → 회전 → 작업대
        u = (sum(c[0] for c in run) / len(run) - cx) * cube_mm
        v = (sum(c[1] for c in run) / len(run) - cy) * cube_mm
        x = pose_mm[0] + u * cos - v * sin
        y = pose_mm[1] + u * sin + v * cos
        z = (run[0][2] + 0.5) * cube_mm
        yaw = yaw_deg + (0.0 if axis == "x" else 90.0)
        yaw = (yaw + 90.0) % 180.0 - 90.0
        found.append(
            Grasp(run, axis, width, (round(x, 3), round(y, 3), z), round(yaw, 6), math.hypot(u, v))
        )
    # 무게중심에 가까운 순 → 좁은 폭 → 칸 순서 (같은 입력이면 늘 같은 결과)
    return sorted(found, key=lambda g: (round(g.com_dist_mm, 6), g.width_mm, g.cells, g.axis))
