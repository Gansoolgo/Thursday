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


# ---------------- 정답 사진과 비교 (mm 맞추기 값 없이) ----------------
# 사람이 한 번 "잘 잡히는 자리" 바로 위(보는 자세)에서 찍은 사진 = 정답. 그 자리에서 팔을 조금씩
# 옮겨(손 또는 원격조작) 멈춘 사진 몇 장과 그때 팔이 옮긴 양(관절 → fk)으로
# "집게가 1mm 가면 사진에서 몇 픽셀 가나"(J) 를 구한다.
# 실제 집을 때는 지금 사진을 정답 사진에 겹쳐 보고 어긋난 픽셀을 J 로 mm 로 바꾼다.
# 조각 전체 모양(아래층 포함)끼리 비교하므로 층 수와 상관없다.
REF_SCALE = 0.5  # 비교할 때 사진을 이만큼 줄임 (속도)


@dataclass(frozen=True)
class WristRef:
    mask: np.ndarray  # 정답 사진의 집을 조각 마스크 (bool)
    J: (
        np.ndarray
    )  # 2×2: 집게가 정답 자리에서 (dx, dy) mm 옮겨 있으면 조각이 사진에서 -J @ (dx, dy) px
    k_yaw: float = -1.0  # 집게가 a° 돌아 있으면 조각이 사진에서 k_yaw · a° 돈다 (반시계 +)


def _centroid(mask: np.ndarray) -> np.ndarray:
    ys, xs = np.nonzero(mask)
    return np.array([xs.mean(), ys.mean()])


def fit_ref(
    ref_mask: np.ndarray,
    samples: Sequence[tuple[np.ndarray, Sequence[float]]],
    yaw_samples: Sequence[tuple[np.ndarray, float]] = (),
) -> WristRef:
    """정답 마스크 + (집게를 (dx, dy) mm 옮겨 찍은 마스크, (dx, dy)) 2개 이상 → WristRef.

    yaw_samples: (집게를 a° 돌려 찍은 마스크, a) — 있으면 사진 속 도는 방향 · 비율(k_yaw)도 잰다.
    """
    c0 = _centroid(ref_mask)
    D = np.array([d for _, d in samples], float).reshape(-1, 2)
    U = np.array([_centroid(m) - c0 for m, _ in samples], float).reshape(-1, 2)
    if len(D) < 2 or np.linalg.matrix_rank(D) < 2:
        raise ValueError("서로 다른 방향으로 옮긴 사진이 2장 이상 필요합니다")
    # U = -D @ J.T  → 최소제곱
    Jt, *_ = np.linalg.lstsq(D, -U, rcond=None)
    J = Jt.T
    # 위에서 내려다보는 보통 사진(사진 y 아래 = 거울상, det<0) 이면 집게가 반시계로 돌 때 조각은
    # 화면에서 시계로 돈다 → k = -1. 거울상이 아닌 사진(det>0)은 반대.
    k = float(np.sign(np.linalg.det(J))) or -1.0
    if yaw_samples:
        ang = [(_align(ref_mask, m)[2], a) for m, a in yaw_samples if a]
        if ang:
            th, a = np.array(ang).T
            k = float(th @ a / (a @ a))
    return WristRef(ref_mask.astype(bool), J, k)


def _small(mask):
    import cv2

    h, w = mask.shape
    return cv2.resize(
        mask.astype(np.uint8),
        (int(w * REF_SCALE), int(h * REF_SCALE)),
        interpolation=cv2.INTER_AREA,
    ).astype(bool)


def _warp(mask_small: np.ndarray, du, dv, th, center) -> np.ndarray:
    """마스크를 center 둘레로 th° (사진에서 반시계) 돌리고 (du, dv) 옮김."""
    import cv2

    M = cv2.getRotationMatrix2D((float(center[0]), float(center[1])), float(th), 1.0)
    M[:, 2] += (du, dv)
    h, w = mask_small.shape
    return cv2.warpAffine(mask_small.astype(np.uint8), M, (w, h), flags=cv2.INTER_NEAREST) > 0


def _align(ref_mask: np.ndarray, mask: np.ndarray, th_range: float = 30.0):
    """정답 마스크를 얼마나 옮기고 돌리면 지금 마스크와 가장 잘 겹치나 → (du, dv, th, IoU).

    du · dv 는 원래 사진 픽셀.
    """
    a, b = _small(ref_mask), _small(mask)
    if not a.any() or not b.any():
        return 0.0, 0.0, 0.0, 0.0
    ca, cb = _centroid(a), _centroid(b)

    def score(du, dv, th):
        return _iou(_warp(a, du, dv, th, ca), b)

    best = (-1.0, 0.0, 0.0, 0.0)
    for th in np.arange(-th_range, th_range + 1e-9, 3.0):
        w = _warp(a, 0, 0, th, ca)
        if not w.any():
            continue
        du, dv = cb - _centroid(w)
        s = score(du, dv, th)
        if s > best[0]:
            best = (s, float(du), float(dv), float(th))
    s, du, dv, th = best
    for step in (2.0, 1.0, 0.5):
        improved = True
        while improved:
            improved = False
            for d in (
                (step, 0, 0),
                (-step, 0, 0),
                (0, step, 0),
                (0, -step, 0),
                (0, 0, step),
                (0, 0, -step),
            ):
                t = score(du + d[0], dv + d[1], th + d[2])
                if t > s + 1e-9:
                    s, du, dv, th, improved = t, du + d[0], dv + d[1], th + d[2], True
    return du / REF_SCALE, dv / REF_SCALE, th, s


def compare_ref(
    ref: WristRef, mask: np.ndarray | None, max_correction_mm: float = 15.0
) -> WristOffset:
    """지금 마스크를 정답과 비교 → 집게를 (dx, dy) mm 옮기고 dyaw° 돌리면 정답 자리.

    좌표 · 부호는 fit_ref 에 넣은 (dx, dy) · 각도와 같다 (보통 집게 x · y, 반시계 +).
    한 번에 정확하지 않을 수 있으니 옮긴 뒤 다시 찍어 확인한다 (보는 자세 높이가 같아야 함).
    """
    if mask is None or not mask.any():
        return WristOffset("NOT_FOUND")
    du, dv, th, iou = _align(ref.mask, mask)
    # 정답 자리에서 d 만큼 어긋나 있으면 사진에서 -J d 만큼 밀려 보임 → d = -J⁻¹ u, 고칠 양 = -d
    corr = np.linalg.solve(ref.J, np.array([du, dv]))
    dyaw = th / ref.k_yaw if ref.k_yaw else 0.0
    status = "TOO_FAR" if math.hypot(*corr) > max_correction_mm else "OK"
    return WristOffset(
        status,
        float(corr[0]),  # 반올림 안 함: 판정 입력 (12/07 Codex). 보일 때 반올림한다
        float(corr[1]),
        float(-dyaw),
        float(iou),
        int(mask.sum()),
    )


def is_held(mask: np.ndarray | None, calib: WristCalib) -> bool:
    """들어 올린 뒤 사진: 집게 사이 네모 안에 조각 화소가 충분하면 True."""
    if mask is None or calib.held_box_px is None:
        return False
    x0, y0, x1, y1 = calib.held_box_px
    box = mask[y0:y1, x0:x1]
    return bool(box.size and box.mean() >= calib.held_min_frac)
