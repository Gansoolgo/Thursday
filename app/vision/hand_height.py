"""받는 손의 높이 재기 · 위에서 가려진 손을 측면으로 확인 (집기 규칙 풀기 결정 20 · 22).

아직 어디에도 연결하지 않았다 (기본 꺼짐). 실제 카메라로는 확인 전이다.

    side = side_assist.load_side_camera(side_rgb=side_rgb)
    got = hand_height(top_cam, hand["mask"], palm_px, side, side_masks, gap_s, depth_mm)
    if got.z_mm is None: ...  # 모름 (got.why) → 높게 고정

측면 화면을 모아 두고 부르는 묶음은 side_hand.SideHandWatcher.

- 측면: 위 카메라 손 윤곽을 높이 h 의 평평한 판으로 보고 측면 화면에 옮겨, 측면 손 윤곽과 가장
  잘 겹치는 h 를 고른다. 한 점의 시선만 쓰면 손 폭만큼 높이가 흐려져서 윤곽 전체를 쓴다.
- 손바닥 모델(hand3)은 위 카메라 사진으로만 학습했다. 측면 손 윤곽을 무엇으로 얻을지는 부르는
  쪽이 정한다 (여기는 마스크만 받는다).
- 겹침으로 고른 높이는 손 윗면보다 낮을 수 있다: 계산으로 만든 손 9450 가지 (두께 20~45mm · 15도
  기울기 · 30도 돌림 · 팔뚝)에서 최대 35mm 낮았다. 그래서 hi_mm 에는 CLEAR_MM 를 더한다.
- 윤곽만으로는 측면 카메라 시선을 따라 움직인 손을 모른다. side_still 은 측면 깊이가 있어야 True 다.
  측면 깊이가 측면 사진과 픽셀이 맞는지는 실물로 확인 전이다.
좌표는 매트 눈금 mm (D-16), 높이 0 = 매트 표면.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from app.vision import side_assist as sa
from app.vision import soma_pose as sp

# 아래 숫자는 모두 시작값이다 (실물로 확인하지 않음)
Z_RANGE_MM = (0.0, 200.0)  # 찾는 손 높이
Z_STEP_MM = 5.0
MIN_IOU = 0.5  # 두 화면 윤곽이 이만큼은 겹쳐야 같은 손으로 본다
IOU_MARGIN = 0.05  # 1등과 이만큼 안이면 구별이 안 되는 높이로 본다
CLEAR_MM = 35.0  # 잰 높이에 더해 hi_mm 로 낸다 (위 계산의 가장 큰 모자람)
MAX_SPREAD_MM = 40.0  # 구별이 안 되는 높이 범위가 이보다 넓으면 모름
MAX_GAP_S = 0.2  # 두 화면을 찍은 시각 차이가 이보다 크면 손이 움직였을 수 있어 안 쓴다
DEPTH_RADIUS_PX = 12  # 깊이는 손바닥 중심에서 이만큼 안의 가운데값
DEPTH_MIN_PX = 40
NEAR_MM = 40.0  # 놓기 직전 손이 벗어나도 되는 거리 (handover_band.yaml release_near_mm 과 같은 값)
SHIFT_STEP_PX = 4


@dataclass(frozen=True)
class HandHeight:
    z_mm: float | None  # 매트 위 손 높이. None = 모름. 측면은 손 두께 가운데쯤이라 윗면보다 낮다
    hi_mm: float | None  # 손 윗면이 이보다 높지 않다고 보는 값 — 놓는 높이는 이 값 위로 잡는다
    source: str  # "side" | "depth" | "none"
    why: str
    hand: int | None = None  # 측면으로 쟀을 때 짝이 된 측면 손 번호 (side_masks 의 순서)


@dataclass(frozen=True)
class HandStill:
    ok: bool | None  # True 그대로 · False 벗어남 · None 모름 (놓지 않는다)
    moved_mm: float | None
    why: str


def _unknown(why: str) -> HandHeight:
    return HandHeight(None, None, "none", why)


def _iou(a: np.ndarray, b: np.ndarray) -> float:
    union = np.count_nonzero(a | b)
    return np.count_nonzero(a & b) / union if union else 0.0


def _side_problem(side: sa.SideCamera, gap_s: float) -> str | None:
    """측면 화면을 쓸 수 없는 이유. 보정이 지금 화면과 맞는지 확인된 것만 쓴다."""
    if side.model is None:
        return side.note
    if not side.verified:
        return "측면 보정이 지금 화면과 맞는지 확인 못 함"
    if not abs(gap_s) <= MAX_GAP_S:  # NaN 도 여기서 걸린다
        return f"두 화면 시각 차이 {gap_s:.2f}초"
    return None


def _plane_to_px(cam: sp.CameraModel, z: float) -> np.ndarray:
    """높이 z 평면의 (x, y, 1) → 픽셀 (3 x 3)."""
    return cam.K @ np.column_stack([cam.R[:, 0], cam.R[:, 1], cam.R[:, 2] * z + cam.t])


def _warp(top_cam: sp.CameraModel, side_cam: sp.CameraModel, mask, z: float, shape) -> np.ndarray:
    """위 카메라 윤곽이 높이 z 의 평평한 판일 때 측면 카메라에 보이는 윤곽."""
    import cv2

    m = _plane_to_px(side_cam, z) @ np.linalg.inv(_plane_to_px(top_cam, z))
    src = np.asarray(mask, bool).astype(np.uint8)
    out = cv2.warpPerspective(src, m, (shape[1], shape[0]), flags=cv2.INTER_NEAREST)
    return out.astype(bool)


def side_height(
    top_cam: sp.CameraModel,
    top_mask: np.ndarray,
    side: sa.SideCamera,
    side_masks: Sequence[np.ndarray],
    gap_s: float,
) -> HandHeight:
    """위 카메라의 손 하나 + 측면 카메라의 손 윤곽들 → 손 높이.

    모름: 측면을 못 씀 · 겹치는 손 없음 · 다른 측면 손도 비슷하게 겹침 · 높이가 안 갈림 ·
    가장 잘 맞는 높이가 찾는 범위의 끝 (진짜 높이는 그 밖일 수 있다).
    """
    bad = _side_problem(side, gap_s)
    if bad:
        return _unknown(bad)
    masks = [np.asarray(m, bool) for m in side_masks]
    if not masks or not np.any(top_mask):
        return _unknown("손 윤곽이 없음")
    if len({m.shape for m in masks}) > 1:
        return _unknown("측면 손 윤곽 크기가 서로 다름")
    zs = np.arange(Z_RANGE_MM[0], Z_RANGE_MM[1] + Z_STEP_MM / 2, Z_STEP_MM)
    warped = [_warp(top_cam, side.model, top_mask, z, masks[0].shape) for z in zs]
    score = np.array([[_iou(w, m) for w in warped] for m in masks])  # (측면 손, 높이)
    best = score.max(axis=1)
    i = int(best.argmax())
    if best[i] < MIN_IOU:
        return _unknown(f"측면에 맞는 손이 없음 (겹침 {best[i]:.2f})")
    if np.count_nonzero(best >= best[i] - IOU_MARGIN) > 1:
        return _unknown("측면의 어느 손인지 안 갈림")
    near = zs[score[i] >= best[i] - IOU_MARGIN]
    lo, hi = float(near.min()), float(near.max())
    if hi >= Z_RANGE_MM[1]:
        return _unknown(f"손이 {Z_RANGE_MM[1]:.0f}mm 이상일 수 있음")
    if hi - lo > MAX_SPREAD_MM:
        return _unknown(f"높이가 안 갈림 ({lo:.0f}~{hi:.0f}mm)")
    z = float(zs[int(score[i].argmax())])
    why = f"측면 겹침 {best[i]:.2f} · {lo:.0f}~{hi:.0f}mm"
    return HandHeight(z, hi + CLEAR_MM, "side", why, i)


def depth_height(
    top_cam: sp.CameraModel,
    top_mask: np.ndarray,
    palm_px: tuple[float, float],
    depth_mm: np.ndarray | None,
    empty_mm: np.ndarray | None = None,
) -> HandHeight:
    """위 카메라 깊이 → 손바닥 높이. depth_mm 는 사진과 같은 크기의 깊이 (mm, 0 = 없음).

    empty_mm (빈 매트 깊이)를 주면 그 차이로 잰다. 없으면 카메라 자세로 구한 매트 거리와
    비교한다 — 자세는 보정 H 하나로 어림한 값이라 빈 매트 깊이가 있는 쪽이 낫다.
    """
    mask = np.asarray(top_mask, bool)
    if depth_mm is None:
        return _unknown("위 카메라 깊이가 없음")
    if depth_mm.shape != mask.shape or (empty_mm is not None and empty_mm.shape != mask.shape):
        return _unknown("깊이와 사진의 크기가 다름")
    v, u = np.mgrid[0 : mask.shape[0], 0 : mask.shape[1]]
    ok = mask & (np.hypot(u - palm_px[0], v - palm_px[1]) <= DEPTH_RADIUS_PX) & (depth_mm > 0)
    if empty_mm is not None:
        ok &= empty_mm > 0
    if np.count_nonzero(ok) < DEPTH_MIN_PX:
        return _unknown("손바닥에 깊이 값이 모자람")
    px = np.column_stack([u[ok], v[ok], np.ones(np.count_nonzero(ok))])
    up = (px @ np.linalg.inv(top_cam.K).T @ top_cam.R)[:, 2]  # 깊이 1mm 마다 높이 변화 (음수)
    far = -top_cam.center()[2] / up if empty_mm is None else empty_mm[ok].astype(float)
    z = float(np.median((depth_mm[ok].astype(float) - far) * up))
    if not Z_RANGE_MM[0] <= z < Z_RANGE_MM[1]:
        return _unknown(f"깊이로 잰 높이가 이상함 ({z:.0f}mm)")
    return HandHeight(z, z + CLEAR_MM, "depth", f"위 카메라 깊이 {z:.0f}mm")


def hand_height(
    top_cam: sp.CameraModel,
    top_mask: np.ndarray,
    palm_px: tuple[float, float],
    side: sa.SideCamera,
    side_masks: Sequence[np.ndarray],
    gap_s: float,
    depth_mm: np.ndarray | None = None,
    empty_mm: np.ndarray | None = None,
) -> HandHeight:
    """결정 20: 측면 → 안 되면 위 카메라 깊이 → 그래도 안 되면 모름."""
    by_side = side_height(top_cam, top_mask, side, side_masks, gap_s)
    if by_side.z_mm is not None:
        return by_side
    by_depth = depth_height(top_cam, top_mask, palm_px, depth_mm, empty_mm)
    if by_depth.z_mm is not None:
        return by_depth
    return _unknown(f"측면: {by_side.why} / 깊이: {by_depth.why}")


def _shifted(mask: np.ndarray, du: int, dv: int) -> np.ndarray:
    out = np.zeros_like(mask)
    h, w = mask.shape
    out[max(dv, 0) : h + min(dv, 0), max(du, 0) : w + min(du, 0)] = mask[
        max(-dv, 0) : h - max(dv, 0), max(-du, 0) : w - max(du, 0)
    ]
    return out


def _depth_change(before_mm, now_mm, ref, now, du: int, dv: int) -> float | None:
    """손이 측면 카메라에서 멀어진 거리 (mm, 가까워지면 음수). 깊이가 모자라면 None."""
    if before_mm is None or now_mm is None:
        return None
    a, b = np.asarray(before_mm, float), np.asarray(now_mm, float)
    if a.shape != ref.shape or b.shape != ref.shape:
        return None
    a = _shifted(a, du, dv)
    ok = _shifted(ref, du, dv) & now & (a > 0) & (b > 0)
    return float(np.median((b - a)[ok])) if np.count_nonzero(ok) >= DEPTH_MIN_PX else None


def side_still(
    side: sa.SideCamera,
    before: np.ndarray,
    now: Sequence[np.ndarray],
    palm_xyz: tuple[float, float, float],
    gap_s: float,
    before_depth_mm: np.ndarray | None = None,
    now_depth_mm: np.ndarray | None = None,
    near_mm: float = NEAR_MM,
) -> HandStill:
    """결정 22: 위에서 손이 가려졌을 때, 측면에서 손이 그대로 있나.

    before: 위에서 손이 보이던 마지막 순간의 측면 손 윤곽. now: 지금 측면 손 윤곽들.
    palm_xyz: 그때의 손바닥 자리 (x, y, 높이). gap_s: 놓으려는 지금과 측면 화면의 시각 차이.
    *_depth_mm: 두 순간의 측면 깊이 (측면 사진과 같은 크기, 0 = 없음).
    before 를 조금씩 옮겨 지금 윤곽과 가장 잘 겹치는 이동량을 구하고, 깊이 변화와 합쳐 움직인 mm 로
    바꾼다. 깊이가 없으면 같은 높이로 보고 벗어난 것만 알 수 있다 (True 는 내지 않는다).
    """
    bad = _side_problem(side, gap_s)
    if bad:
        return HandStill(None, None, bad)
    ref = np.asarray(before, bool)
    masks = [np.asarray(m, bool) for m in now]
    if not ref.any() or not masks:
        return HandStill(None, None, "측면에 손이 안 보임")
    if any(m.shape != ref.shape for m in masks):
        return HandStill(None, None, "측면 손 윤곽 크기가 서로 다름")
    cam, p = side.model, np.asarray(palm_xyz, float)
    uv = cam.project([p])[0]
    # near_mm 의 두 배까지 움직인 것을 찾는다 (그보다 멀면 겹침이 낮아 모름 → 역시 놓지 않는다)
    around = [p + 2 * near_mm * np.array([a, b, 0.0]) for a in (-1, 1) for b in (-1, 1)]
    reach = int(np.ceil(np.abs(cam.project(around) - uv).max() / SHIFT_STEP_PX)) * SHIFT_STEP_PX
    steps = range(-reach, reach + 1, SHIFT_STEP_PX)
    shifts = [(du, dv) for du in steps for dv in steps]
    score = np.zeros((len(masks), len(shifts)))
    for j, (du, dv) in enumerate(shifts):
        moved_ref = _shifted(ref, du, dv)
        score[:, j] = [_iou(moved_ref, m) for m in masks]
    best = score.max(axis=1)
    if np.count_nonzero(best >= MIN_IOU) > 1:  # 다른 손을 받을 손으로 보지 않게
        return HandStill(None, None, "측면의 어느 손이 받을 손인지 안 갈림")
    i = int(best.argmax())
    if best[i] < MIN_IOU:
        return HandStill(None, None, f"측면 손 모양이 달라짐 (겹침 {best[i]:.2f})")
    top = int(score[i].argmax())
    away = _depth_change(before_depth_mm, now_depth_mm, ref, masks[i], *shifts[top])

    def dist(j: int) -> float:
        q = uv + shifts[j]
        if away is None:
            return float(np.linalg.norm(cam.ray_to_plane(q, p[2]) - p))
        z = (cam.R @ p + cam.t)[2] + away
        at = cam.R.T @ (np.linalg.inv(cam.K) @ np.array([q[0], q[1], 1.0]) * z - cam.t)
        return float(np.linalg.norm(at - p))

    moved = dist(top)
    worst = max(dist(int(j)) for j in np.flatnonzero(score[i] >= best[i] - IOU_MARGIN))
    if moved > near_mm:
        return HandStill(False, moved, f"측면에서 손이 {moved:.0f}mm 움직임")
    if away is None:
        return HandStill(None, moved, "측면 깊이가 없어 카메라 쪽으로 움직였는지 모름")
    if worst > near_mm:
        return HandStill(None, moved, f"움직인 거리가 안 갈림 (최대 {worst:.0f}mm)")
    return HandStill(True, moved, f"측면에서 손이 그대로 ({moved:.0f}mm)")
