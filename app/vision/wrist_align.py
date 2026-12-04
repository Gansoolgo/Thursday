"""손목 카메라 사진 → 집게가 집을 칸에서 몇 mm · 몇 도 어긋났나 · 잡혔나 (#183, 1단계).

팔은 움직이지 않는다. 여기서는 계산만 하고, 팔을 옮기는 순서는 2단계에서 만든다.

방법 (사진 한 장)
1. 조각 마스크 (팀 분할 모델, `app/vision/backend.soma_segmentation`) 를 받는다.
2. 맞추기 값(`WristCalib.H`)으로 마스크를 "집게 기준 평면" mm 로 옮긴다.
   손목 카메라는 비스듬히 앞을 봐서 비율 하나로는 안 되고, 같은 보는 자세에서 4곳 이상을
   재서 맞춘 투영 변환을 쓴다 (`fit_calib`).
3. 고정 카메라 단계에서 정한 "집을 칸이 집게 바로 밑(원점)에 오면 보일 윗층 모양" 을
   실제 모양에 겹쳐 보며, 얼마나 옮기고 돌려야 가장 잘 맞는지 찾는다. 그 값이 고칠 양이다.

좌표 (집게 기준 평면, mm)
- 원점 = 집게 가운데 바로 밑. x · y 는 맞추기 때 정한 방향 (집게 회전 0° 일 때 작업대 x · y).
- 작업대 방향으로 바꾸려면 `to_table(offset, gripper_yaw_deg)`.

한계 (spike)
- H 는 집을 칸 윗면 높이의 평면 기준이다. 비스듬히 보면 옆면도 마스크에 들어가 바깥쪽으로
  조금 늘어난다 → 실물 시험(Issue #183 ⑤)으로 치우침을 잰다.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

CUBE_MM = 25.0
RES_MM = 0.5  # 겹쳐 볼 때 한 칸 = 0.5mm
HALF_MM = 100.0  # 원점 둘레 ±100mm 안에서 겹쳐 봄


@dataclass(frozen=True)
class WristCalib:
    H: np.ndarray  # 3×3, 사진 픽셀 → 집게 기준 평면 mm
    max_correction_mm: float = 15.0  # 이보다 많이 어긋나면 처음 관측이 틀렸다고 보고 보류
    held_box_px: tuple[int, int, int, int] | None = None  # 잡혔는지 볼 집게 사이 (x0, y0, x1, y1)
    held_min_frac: float = 0.3  # 그 네모 안 조각 화소 비율이 이 이상이면 잡힘


@dataclass(frozen=True)
class WristOffset:
    status: str  # "OK" · "NOT_FOUND" · "TOO_FAR"
    dx_mm: float = 0.0  # 집게를 이만큼 옮기면 집을 칸 위 (집게 기준 평면)
    dy_mm: float = 0.0
    dyaw_deg: float = 0.0  # 집게를 이만큼 반시계로 돌리면 칸 모서리와 나란
    iou: float = 0.0  # 기대 모양과 실제 모양이 겹친 정도
    area_px: int = 0


def fit_calib(points_px: Sequence, points_mm: Sequence) -> WristCalib:
    """같은 보는 자세에서 잰 점 4개 이상 (사진 픽셀 ↔ 집게 기준 평면 mm) → 맞추기 값."""
    import cv2

    px = np.asarray(points_px, np.float64).reshape(-1, 2)
    mm = np.asarray(points_mm, np.float64).reshape(-1, 2)
    if len(px) < 4 or len(px) != len(mm):
        raise ValueError("픽셀 · mm 점이 같은 개수로 4개 이상 필요합니다")
    H, _ = cv2.findHomography(px, mm, 0)
    if H is None:
        raise ValueError("점들로 투영 변환을 못 구함 (한 줄 위에 있는지 확인)")
    return WristCalib(H=H)


def px_to_mm(H: np.ndarray, px) -> np.ndarray:
    p = np.c_[np.asarray(px, float).reshape(-1, 2), np.ones(len(np.asarray(px).reshape(-1, 2)))]
    q = p @ np.asarray(H, float).T
    return q[:, :2] / q[:, 2:]


def to_table(offset: WristOffset, gripper_yaw_deg: float) -> tuple[float, float]:
    """집게 기준 (dx, dy) → 작업대 방향 (집게가 반시계로 gripper_yaw_deg 돌아 있을 때)."""
    a = math.radians(gripper_yaw_deg)
    c, s = math.cos(a), math.sin(a)
    return (c * offset.dx_mm - s * offset.dy_mm, s * offset.dx_mm + c * offset.dy_mm)


def expected_squares(cells: Sequence, target: Sequence, yaw_deg: float) -> list[np.ndarray]:
    """집을 칸(target) 윗면 가운데가 원점에 오게 놓은 윗층 칸 정사각형들 (집게 기준 mm).

    cells: 조각 자세의 칸 (x, y, z). 가장 높은 층만 쓴다 (손목에서 가까운 면).
    yaw_deg: 집게 기준으로 본 조각 방향 (고정 카메라 결과 − 집게 회전).
    """
    top = max(c[2] for c in cells)
    a = math.radians(yaw_deg)
    rot = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    t = (np.asarray(target[:2], float) + 0.5) * CUBE_MM
    sq = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], float)
    return [((sq + c[:2]) * CUBE_MM - t) @ rot.T for c in cells if c[2] == top]


def _raster(polys: Sequence[np.ndarray]) -> np.ndarray:
    import cv2

    n = int(2 * HALF_MM / RES_MM)
    img = np.zeros((n, n), np.uint8)
    for p in polys:
        q = np.round((np.asarray(p, float) + HALF_MM) / RES_MM * 16).astype(np.int32)
        cv2.fillPoly(img, [q], 1, shift=4)
    return img.astype(bool)


def mask_polygons_mm(mask: np.ndarray, H: np.ndarray) -> list[np.ndarray]:
    """마스크 바깥 윤곽들을 집게 기준 평면 mm 다각형으로."""
    import cv2

    cs, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    return [px_to_mm(H, c[:, 0]) for c in cs if len(c) >= 3]


def _move(polys, dx, dy, dyaw):
    a = math.radians(dyaw)
    rot = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    return [p @ rot.T + (dx, dy) for p in polys]


def _iou(a: np.ndarray, b: np.ndarray) -> float:
    u = (a | b).sum()
    return float((a & b).sum() / u) if u else 0.0


def measure_offset(
    mask: np.ndarray | None,
    calib: WristCalib,
    cells: Sequence,
    target: Sequence,
    yaw_deg: float,
    yaw_range_deg: float = 20.0,
) -> WristOffset:
    """손목 사진 마스크 → 집을 칸이 집게 밑에서 얼마나 어긋났나.

    기대 모양(expected_squares)을 (dx, dy) 옮기고 원점 둘레로 dyaw 돌려 실제 모양과 가장 잘
    겹치는 값을 찾는다. 돌릴 때 원점(집게 밑)을 중심으로 돌리므로, 집게를 dyaw 돌리고 (dx, dy)
    옮기면 집을 칸이 집게 바로 밑에 온다.
    """
    if mask is None or not mask.any():
        return WristOffset("NOT_FOUND")
    area = int(mask.sum())
    seen = _raster(mask_polygons_mm(mask, calib.H))
    if not seen.any():
        return WristOffset("NOT_FOUND", area_px=area)
    exp = expected_squares(cells, target, yaw_deg)
    ys, xs = np.nonzero(seen)
    seen_c = np.array([xs.mean(), ys.mean()]) * RES_MM - HALF_MM

    def place(dyaw):
        """돌린 뒤 무게중심을 맞춘 (dx, dy)."""
        moved = _move(exp, 0, 0, dyaw)
        t = _raster(moved)
        if not t.any():
            return 0.0, 0.0
        ty, tx = np.nonzero(t)
        d = seen_c - (np.array([tx.mean(), ty.mean()]) * RES_MM - HALF_MM)
        return float(d[0]), float(d[1])

    def score(dx, dy, dyaw):
        return _iou(_raster(_move(exp, dx, dy, dyaw)), seen)

    best = (-1.0, 0.0, 0.0, 0.0)
    for dyaw in np.arange(-yaw_range_deg, yaw_range_deg + 1e-9, 2.0):
        dx, dy = place(dyaw)
        s = score(dx, dy, dyaw)
        if s > best[0]:
            best = (s, dx, dy, float(dyaw))
    s, dx, dy, dyaw = best
    for step in (1.0, 0.5, 0.25):  # 좌표 하강 (x, y, 각도)
        improved = True
        while improved:
            improved = False
            moves = [(step, 0, 0), (-step, 0, 0), (0, step, 0), (0, -step, 0)]
            for ddx, ddy, dda in moves + [(0, 0, step), (0, 0, -step)]:
                t = score(dx + ddx, dy + ddy, dyaw + dda)
                if t > s + 1e-9:
                    s, dx, dy, dyaw, improved = t, dx + ddx, dy + ddy, dyaw + dda, True
    status = "TOO_FAR" if math.hypot(dx, dy) > calib.max_correction_mm else "OK"
    return WristOffset(status, round(dx, 2), round(dy, 2), round(dyaw, 2), round(s, 4), area)


def is_held(mask: np.ndarray | None, calib: WristCalib) -> bool:
    """들어 올린 뒤 사진: 집게 사이 네모 안에 조각 화소가 충분하면 True."""
    if mask is None or calib.held_box_px is None:
        return False
    x0, y0, x1, y1 = calib.held_box_px
    box = mask[y0:y1, x0:x1]
    return bool(box.size and box.mean() >= calib.held_min_frac)
