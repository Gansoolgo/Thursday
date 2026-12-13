"""소마 조각 마스크 → 자세 (위치 · 각도 · 놓인 자세 · 높이) → 로봇팔 관절값 (spike, #7 #4 #9).

흐름 (사진 한 장, 조각 하나)
  1. 분할 마스크 (픽셀, bool) — 팀 모델 (#121 · #144) 또는 학습 라벨
  2. fit_piece_image: 카메라 보정 H (#5) 로 카메라 위치를 거꾸로 구해 (CameraModel),
     조각이 놓일 수 있는 자세마다 3D 정육면체를 사진에 그려 보며 마스크와 가장 겹치는
     자세 · 각도 · 위치를 찾는다 (옆면 · 높이까지 맞춤)
     ※ fit_piece 는 위에서 본 그림자(mm)로만 맞추는 빠른 판 (위에서 수직으로 볼 때만)
  3. depth_height_mm + choose_by_height: 깊이 카메라 높이로 비슷한 자세 중 고르기
  4. 관절값 계산은 여기서 하지 않는다 (spikes/soma_grasp_joints.py, 좌표 확정 전 시험용)

좌표 약속 (app/skills/grasp.py · app/skills/ik.py 와 같음)
- 매트 눈금 좌표: x 왼→오, y 사람 쪽→로봇 쪽, z 위. 위에서 봐서 반시계 (오른손).
- 카메라 보정 좌표 (config/camera_calibration.yaml, #141) 가 곧 매트 눈금 좌표다 (D-16 12/03 ·
  #168: 원점 = 사용자가 볼 때 매트 왼쪽 아래 (0, 0) = 2번 마커 모서리, y = 로봇 쪽). 그래서 따로
  바꾸지 않는다. 예전 0번 마커 · y 사용자 쪽 보정값을 쓰면 조각이 거울에 비친 모양이 된다
  (A · B 는 서로 거울상!).
- yaw_deg: 조각 자기 x 축이 매트 x 축에서 반시계로 돈 각도.
  pose_mm (x, y) = 칸들의 무게중심, z = 조각 높이의 절반.

한계 (spike)
- 초점 거리를 H 에서 어림한다 (렌즈 값 모름). 렌즈 휨도 무시.
- 카메라 보정이 #141 좌표로 다시 잰 값인지 확인하고 쓸 것 (예전 값이면 y 가 뒤집힘).
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import numpy as np

from app.skills.grasp import SHAPES

Cell = tuple[int, int, int]
RES_MM = 0.5  # 그림자를 겹쳐 볼 때 한 픽셀 = 0.5mm
CANVAS = 320  # 160mm 네모 안에서 겹쳐 봄 (가장 긴 조각 75mm 도 돌려서 들어감)


# ---------------- ① 놓일 수 있는 자세 ----------------
@dataclass(frozen=True)
class Posture:
    index: int
    cells: tuple[Cell, ...]  # 바닥층 z = 0 으로 맞춘 칸
    layers: int  # 몇 층 높이인가
    period_deg: float  # 이만큼 돌리면 그림자가 같아짐 (360 = 대칭 없음)


def _rotations() -> list[np.ndarray]:
    """정육면체를 굴리는 24가지 회전 (행렬식 +1 인 축 바꾸기 · 부호 바꾸기)."""
    out = []
    for perm in itertools.permutations(range(3)):
        for signs in itertools.product((1, -1), repeat=3):
            m = np.zeros((3, 3), int)
            for r, (c, s) in enumerate(zip(perm, signs, strict=True)):
                m[r, c] = s
            if round(np.linalg.det(m)) == 1:
                out.append(m)
    return out


def _normalize(cells: Iterable[Sequence[int]]) -> tuple[Cell, ...]:
    a = np.asarray(list(cells), int)
    a = a - a.min(axis=0)
    return tuple(sorted(tuple(int(v) for v in c) for c in a))


def _turn_z(cells, k: int) -> tuple[Cell, ...]:
    """z 축으로 90° × k 돌림."""
    out = []
    for x, y, z in cells:
        for _ in range(k % 4):
            x, y = -y, x
        out.append((x, y, z))
    return _normalize(out)


def _stable(cells) -> bool:
    """무게중심(위에서 본)이 바닥 칸들이 덮는 볼록 영역 안에 있으면 그대로 서 있는다."""
    import cv2

    pts = []
    for x, y, z in cells:
        if z == 0:
            pts += [(x, y), (x + 1, y), (x + 1, y + 1), (x, y + 1)]
    hull = cv2.convexHull(np.asarray(pts, np.float32))
    com = np.mean([(c[0] + 0.5, c[1] + 0.5) for c in cells], axis=0)
    return cv2.pointPolygonTest(hull, (float(com[0]), float(com[1])), False) >= 0


def resting_postures(cells: Iterable[Cell]) -> list[Posture]:
    """조각을 바닥에 놓을 수 있는 서로 다른 자세 (z 축 회전만 다른 것은 하나로). 낮은 자세부터."""
    seen: dict[tuple, tuple[Cell, ...]] = {}
    for m in _rotations():
        c = _normalize(np.asarray(list(cells)) @ m.T)
        key = min(_turn_z(c, k) for k in range(4))
        if key not in seen and _stable(c):
            seen[key] = c
    found = sorted(seen.values(), key=lambda c: (max(v[2] for v in c) + 1, c))
    out = []
    for i, c in enumerate(found):
        # 3D 칸 전체가 같아지는 회전 (그림자만 같은 것은 안 됨: 세운 L 은 그림자는 180°
        # 대칭이지만 기둥 위치가 바뀜)
        period = next((90.0 * k for k in (1, 2) if _turn_z(c, k) == c), 360.0)
        out.append(Posture(i, c, max(v[2] for v in c) + 1, period))
    return out


# ---------------- ② 그림자 겹쳐 보기 ----------------
def _cell_center(cells, cube: float) -> np.ndarray:
    return np.mean([(c[0] + 0.5, c[1] + 0.5) for c in cells], axis=0) * cube


def _squares(cells, yaw_deg: float, center_xy, cube: float) -> list[np.ndarray]:
    """위에서 본 칸 정사각형들 (칸 무게중심이 center_xy 에 오게, yaw 만큼 반시계)."""
    a = math.radians(yaw_deg)
    rot = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    c0 = _cell_center(cells, cube)
    out = []
    for x, y in sorted({(c[0], c[1]) for c in cells}):
        sq = np.array([[x, y], [x + 1, y], [x + 1, y + 1], [x, y + 1]], float) * cube
        out.append((sq - c0) @ rot.T + np.asarray(center_xy, float))
    return out


def _raster(polys: Iterable[np.ndarray], origin) -> np.ndarray:
    import cv2

    img = np.zeros((CANVAS, CANVAS), np.uint8)
    for p in polys:
        q = (np.asarray(p, float) - origin) / RES_MM + CANVAS / 2
        cv2.fillPoly(img, [np.round(q * 16).astype(np.int32)], 1, shift=4)
    return img.astype(bool)


def posture_polygon(cells, yaw_deg: float, center_xy, cube: float) -> list[np.ndarray]:
    """자세 · 각도 · 위치로 그린 그림자 (정사각형 목록). 화면에 그리거나 비교할 때 쓴다."""
    return _squares(cells, yaw_deg, center_xy, cube)


def polygon_iou(a, b) -> float:
    """다각형(하나 또는 목록) 둘이 겹치는 정도 0~1."""
    pa = [np.asarray(a)] if np.asarray(a, dtype=object).ndim == 2 else list(a)
    pb = [np.asarray(b)] if np.asarray(b, dtype=object).ndim == 2 else list(b)
    origin = np.vstack(pa).mean(axis=0)
    ra, rb = _raster(pa, origin), _raster(pb, origin)
    union = (ra | rb).sum()
    return float((ra & rb).sum() / union) if union else 0.0


@dataclass(frozen=True)
class PieceFit:
    piece: str
    posture: int  # resting_postures() 번호
    cells: tuple[Cell, ...]  # 이 자세의 칸 (plan_grasps 에 그대로 넣음)
    yaw_deg: float
    pose_mm: tuple[float, float, float]  # (x, y) 칸 무게중심, z = 높이 절반
    layers: int
    iou: float  # 마스크와 겹친 정도 (1 = 똑같음)
    area_ratio: float  # 마스크 넓이 / 그림자 넓이 (1 에서 멀면 보정 · 마스크 의심)
    view_ious: tuple[float, ...] = ()  # 카메라별 겹침 (fit_piece_views)

    @property
    def height_mm(self) -> float:
        return self.pose_mm[2] * 2


def _area(poly) -> float:
    p = np.asarray(poly, float)
    return 0.5 * abs(np.dot(p[:, 0], np.roll(p[:, 1], 1)) - np.dot(p[:, 1], np.roll(p[:, 0], 1)))


def fit_piece(
    polygon_mm, piece: str, cube_mm: float, shapes: dict | None = None, step_deg: float = 2.0
) -> list[PieceFit]:
    """마스크 윤곽(매트 좌표 mm, (N, 2))에 가장 잘 맞는 자세 · 각도. 자세마다 하나씩, 잘 맞는 순."""
    shapes = shapes or SHAPES
    poly = np.asarray(polygon_mm, float).reshape(-1, 2)
    mx = poly.mean(axis=0)
    seen = _raster([poly], mx)
    m_center = np.argwhere(seen).mean(axis=0)[::-1]  # (열, 행) = (x, y) 픽셀 무게중심
    m_center = (m_center - CANVAS / 2) * RES_MM + mx
    seen = _raster([poly], m_center)
    area = _area(poly)
    out = []
    for p in resting_postures(shapes[piece]):
        # 그림자 무게중심을 마스크 무게중심에 맞추고 각도만 바꿔 본다
        c_cell = _cell_center(p.cells, cube_mm)
        fp = sorted({(c[0], c[1]) for c in p.cells})
        c_fp = np.mean([(x + 0.5, y + 0.5) for x, y in fp], axis=0) * cube_mm
        shift = c_cell - c_fp  # 칸 무게중심 - 그림자 무게중심 (자기 좌표)

        def score(yaw, p=p, shift=shift):
            a = math.radians(yaw)
            rot = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
            center = m_center + rot @ shift
            t = _raster(_squares(p.cells, yaw, center, cube_mm), m_center)
            u = (t | seen).sum()
            return (float((t & seen).sum() / u) if u else 0.0), center

        coarse = max(np.arange(0.0, p.period_deg, step_deg), key=lambda y: score(y)[0])
        fine = np.arange(coarse - step_deg, coarse + step_deg + 1e-9, step_deg / 8)
        yaw = float(max(fine, key=lambda y: score(y)[0]))
        iou, center = score(yaw)
        yaw = (yaw + p.period_deg / 2) % p.period_deg - p.period_deg / 2
        foot = len(fp) * cube_mm**2
        out.append(
            PieceFit(
                piece,
                p.index,
                p.cells,
                round(yaw, 2),
                (round(float(center[0]), 2), round(float(center[1]), 2), p.layers * cube_mm / 2),
                p.layers,
                round(iou, 4),
                round(area / foot, 3),
            )
        )
    return sorted(out, key=lambda f: -f.iou)


# ---------------- ②-2 사진 안에서 3D 실루엣 맞추기 ----------------
@dataclass(frozen=True)
class CameraModel:
    """핀홀 카메라: 카메라 보정 좌표(mm, x · y=사용자 쪽 · z=위) → 픽셀.  px ~ K (R X + t)"""

    K: np.ndarray
    R: np.ndarray
    t: np.ndarray

    @classmethod
    def from_homography(cls, H_px_to_mm, size, focal_px: float | None = None) -> CameraModel:
        """매트 보정 H(픽셀 → mm) 하나로 카메라 위치 · 방향을 거꾸로 구한다.

        렌즈 값(초점 거리)은 모르므로 '매트의 x · y 축은 서로 직각' 조건으로 어림한다 (focal_px
        로 덮어쓰기).
        화면 가운데 = 광축, 픽셀은 정사각형, 렌즈 휨 없음이라고 가정한다.
        """
        G = np.linalg.inv(np.asarray(H_px_to_mm, float))
        G = G / G[2, 2]
        cx, cy = size[0] / 2, size[1] / 2
        if focal_px is None:
            a = [np.array([g[0] - cx * g[2], g[1] - cy * g[2]]) for g in G.T[:2]]
            # 두 식 중 분모가 0 에서 먼 쪽을 쓴다 (카메라가 한쪽 축으로만 기울면 한 식은 0/0)
            d1, d2 = G[2, 0] * G[2, 1], G[2, 0] ** 2 - G[2, 1] ** 2
            if abs(d1) >= abs(d2):
                f2 = -(a[0] @ a[1]) / d1
            else:
                f2 = -((a[0] @ a[0]) - (a[1] @ a[1])) / d2
            if not f2 > 0:
                raise ValueError("H 로 초점 거리를 못 구함 → focal_px 를 직접 넣으세요")
            focal_px = float(math.sqrt(f2))
        K = np.array([[focal_px, 0, cx], [0, focal_px, cy], [0, 0, 1.0]])
        M = np.linalg.inv(K) @ G
        lam = (np.linalg.norm(M[:, 0]) + np.linalg.norm(M[:, 1])) / 2
        M = M / lam
        if M[2, 2] < 0:  # 매트가 카메라 앞에 있게
            M = -M
        r3 = np.cross(M[:, 0], M[:, 1])
        U, _, Vt = np.linalg.svd(np.c_[M[:, 0], M[:, 1], r3])
        R = U @ Vt
        t = M[:, 2]
        cam = cls(K, R, t)
        if cam.center()[2] < 0:  # z 가 위쪽이 되게 (카메라는 매트 위에 있다)
            R = R @ np.diag([1.0, 1.0, -1.0])
            cam = cls(K, R, t)
        return cam

    def center(self) -> np.ndarray:
        return -self.R.T @ self.t

    def project(self, X) -> np.ndarray:
        p = (np.asarray(X, float) @ self.R.T + self.t) @ self.K.T
        return p[:, :2] / p[:, 2:3]

    def ray_to_plane(self, uv, z: float) -> np.ndarray:
        """픽셀 (u, v) 를 지나는 빛이 높이 z 평면과 만나는 점 (카메라 보정 좌표 mm)."""
        d = self.R.T @ np.linalg.inv(self.K) @ np.array([uv[0], uv[1], 1.0])
        c = self.center()
        return c + d * (z - c[2]) / d[2]


def _cube_corners(cells, yaw_deg, center_xy, cube):
    """칸마다 정육면체 꼭짓점 8개 (매트 좌표 mm). (칸 수, 8, 3)"""
    a = math.radians(yaw_deg)
    rot = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    c0 = _cell_center(cells, cube)
    box = np.array(list(itertools.product((0, 1), repeat=3)), float)
    out = []
    for x, y, z in cells:
        k = (box + (x, y, z)) * cube
        xy = (k[:, :2] - c0) @ rot.T + np.asarray(center_xy, float)
        out.append(np.c_[xy, k[:, 2]])
    return np.asarray(out)


def render_mask(cam: CameraModel, cells, yaw_deg, center_xy, cube, shape):
    """그 자세 · 위치의 조각이 사진에 보일 모양 (bool 마스크, shape = (높이, 너비))."""
    import cv2

    img = np.zeros(shape, np.uint8)
    for k in _cube_corners(cells, yaw_deg, center_xy, cube):
        hull = cv2.convexHull(np.round(cam.project(k) * 16).astype(np.int32))
        cv2.fillConvexPoly(img, hull, 1, shift=4)
    return img.astype(bool)


def _local_mask(cam: CameraModel, cells, yaw_deg, center_xy, cube, shape):
    """render_mask 와 같은 픽셀을 조각이 찍히는 작은 사각형에만 그린다 (빠르게).

    (그림 uint8 0 · 1, x0, y0) — 사진 안에 찍히는 것이 없으면 None.
    정수 픽셀만큼 옮겨 그리므로 render_mask 로 그린 사진의 [y0:, x0:] 부분과 픽셀이 같다.
    """
    import cv2

    h, w = shape
    hulls = [
        cv2.convexHull(np.round(cam.project(k) * 16).astype(np.int32))
        for k in _cube_corners(cells, yaw_deg, center_xy, cube)
    ]
    pts = np.concatenate(hulls).reshape(-1, 2)
    x0 = max(0, int(pts[:, 0].min()) // 16 - 2)
    y0 = max(0, int(pts[:, 1].min()) // 16 - 2)
    x1 = min(w, int(pts[:, 0].max()) // 16 + 3)
    y1 = min(h, int(pts[:, 1].max()) // 16 + 3)
    if x1 <= x0 or y1 <= y0:
        return None
    img = np.zeros((y1 - y0, x1 - x0), np.uint8)
    off = np.array([x0 * 16, y0 * 16], np.int32)
    for hull in hulls:
        cv2.fillConvexPoly(img, hull - off, 1, shift=4)
    return img, x0, y0


def fit_piece_image(
    mask,
    piece: str,
    cam: CameraModel,
    cube_mm: float,
    shapes: dict | None = None,
    step_deg: float = 6.0,
) -> list[PieceFit]:
    """분할 마스크(픽셀, bool)와 가장 잘 겹치는 3D 자세 · 각도 · 위치 (매트 좌표). 자세마다
    하나, 잘 맞는 순.

    옆면 · 윗면 높이까지 사진에 그려서 비교하므로 비스듬한 측면 카메라에서도 쓸 수 있다.
    카메라가 여러 대면 fit_piece_views 를 쓴다 (자세를 더 잘 가린다).
    """
    return fit_piece_views([(mask, cam)], piece, cube_mm, shapes, step_deg)


def _area(loc) -> int:
    """_local_mask 결과의 칠한 픽셀 수 (없으면 0)."""
    return 0 if loc is None else int(loc[0].sum())


class _View:
    """카메라 한 대의 마스크 + 비교할 범위 (마스크 둘레 60px)."""

    def __init__(self, mask, cam: CameraModel):
        self.mask = np.asarray(mask, bool)
        self.cam = cam
        ys, xs = np.nonzero(self.mask)
        self.ok = len(xs) >= 30
        if not self.ok:
            return
        self.c = np.array([xs.mean(), ys.mean()])
        pad = 60
        self.y0, self.y1 = max(0, ys.min() - pad), min(self.mask.shape[0], ys.max() + pad + 1)
        self.x0, self.x1 = max(0, xs.min() - pad), min(self.mask.shape[1], xs.max() + pad + 1)
        self.crop = self.mask[self.y0 : self.y1, self.x0 : self.x1]
        self.crop_sum = int(self.crop.sum())
        self.area = int(len(xs))

    def render(self, cells, yaw, xy, cube):
        return render_mask(self.cam, cells, yaw, xy, cube, self.mask.shape)

    def local(self, cells, yaw, xy, cube):
        """render 의 빠른 판: 조각이 찍히는 작은 사각형만 (그림, x0, y0) 또는 None."""
        return _local_mask(self.cam, cells, yaw, xy, cube, self.mask.shape)

    def iou(self, sil) -> float:
        s = sil[self.y0 : self.y1, self.x0 : self.x1]
        u = (s | self.crop).sum()
        return float((s & self.crop).sum() / u) if u else 0.0

    def iou_local(self, loc) -> float:
        """iou(render(...)) 와 같은 값을 작은 그림(local)으로 계산한다."""
        if loc is None:
            return 0.0
        img, lx, ly = loc
        ax, ay = max(lx, self.x0), max(ly, self.y0)
        bx, by = min(lx + img.shape[1], self.x1), min(ly + img.shape[0], self.y1)
        if ax < bx and ay < by:
            s = img[ay - ly : by - ly, ax - lx : bx - lx].astype(bool)
            c = self.crop[ay - self.y0 : by - self.y0, ax - self.x0 : bx - self.x0]
            inter, s_in = int((s & c).sum()), int(s.sum())
        else:
            inter = s_in = 0
        u = self.crop_sum + s_in - inter
        return float(inter / u) if u else 0.0

    def align(self, p, yaw, cube) -> np.ndarray:
        """이 카메라에서 마스크 무게중심과 실루엣 무게중심이 맞는 위치 (매트 x, y)."""
        target = self.c.copy()
        h = p.layers * cube / 2
        for _ in range(3):
            xy = self.cam.ray_to_plane(target, h)[:2]
            loc = self.local(p.cells, yaw, xy, cube)
            if loc is None:
                break
            img, lx, ly = loc
            sy, sx = np.nonzero(img)
            if not len(sx):
                break
            # 옮긴 뒤 평균 (평균 낸 뒤 옮기면 반올림이 달라져 위치가 0.01mm 바뀔 수 있다)
            target = target + (self.c - ((sx + lx).mean(), (sy + ly).mean()))
        return np.asarray(xy, float)


def fit_piece_views(
    views,
    piece: str,
    cube_mm: float,
    shapes: dict | None = None,
    step_deg: float = 6.0,
) -> list[PieceFit]:
    """같은 순간 여러 카메라의 마스크 [(mask, CameraModel), ...] 를 '동시에' 만족하는 자세.

    카메라마다 위치를 맞춘 뒤 평균 위치 하나에 조각을 놓고, 모든 카메라에서 겹침의 평균이
    가장 큰 자세 · 각도를 고른다. 한 카메라에서는 비슷해 보이는 자세(옆에서 본 세운 Z ↔
    눕힌 Z)도 다른 카메라가 가려 준다. 자세마다 하나, 잘 맞는 순.
    """
    shapes = shapes or SHAPES
    vs = [_View(m, c) for m, c in views]
    vs = [v for v in vs if v.ok]
    if not vs:
        return []

    memo: dict = {}

    def place(p, yaw):
        """(평균 겹침, 위치, 카메라별 겹침) — 같은 자세 · 각도는 한 번만 계산한다."""
        key = (p.index, float(yaw))
        if key not in memo:
            xy = np.mean([v.align(p, yaw, cube_mm) for v in vs], axis=0)
            ious = [v.iou_local(v.local(p.cells, yaw, xy, cube_mm)) for v in vs]
            memo[key] = (float(np.mean(ious)), xy, ious)
        return memo[key]

    out = []
    for p in resting_postures(shapes[piece]):
        grid = np.arange(0.0, p.period_deg, step_deg)
        scores = [place(p, y)[0] for y in grid]
        best = (-1.0, 0.0)
        for yaw in grid[np.argsort(scores)[::-1][:3]]:  # 거친 1~3등을 각각 다듬어 본다
            for step in (step_deg / 3, step_deg / 12):
                fine = np.arange(yaw - 3 * step, yaw + 3 * step + 1e-9, step)
                yaw = float(max(fine, key=lambda y, p=p: place(p, y)[0]))
            best = max(best, (place(p, yaw)[0], yaw))
        yaw = best[1]
        iou, xy, ious = place(p, yaw)
        yaw = (yaw + p.period_deg / 2) % p.period_deg - p.period_deg / 2
        ratio = np.mean([v.area / max(_area(v.local(p.cells, yaw, xy, cube_mm)), 1) for v in vs])
        out.append(
            PieceFit(
                piece,
                p.index,
                p.cells,
                round(yaw, 2),
                (round(float(xy[0]), 2), round(float(xy[1]), 2), p.layers * cube_mm / 2),
                p.layers,
                round(iou, 4),
                round(float(ratio), 3),
                tuple(round(i, 4) for i in ious),
            )
        )
    return sorted(out, key=lambda f: -f.iou)


# ---------------- ③ 높이 (깊이 카메라) ----------------
RING_PX = (6, 40)  # 조각 테두리에서 이만큼 (픽셀) 떨어진 띠를 매트로 본다 (가장자리 깊이는 흐림)
RING_MIN = 300  # 매트로 볼 픽셀이 이보다 적으면 높이를 모름
RING_TOL_MM = 6.0  # 매트 평면에서 이 안이면 매트 (빈 매트 잡음 ±2mm)
# 기본 자세를 믿는 윤곽 점수 차. 그린 윤곽 2016가지에서 누운 조각의 99% 가 0.14 안
FLAT_IOU_MARGIN = 0.15


def depth_height_mm(depth_mm, empty_mm, mask, pct: float = 90.0, min_px: int = 20) -> float | None:
    """빈 매트 깊이 - 지금 깊이 = 매트 위 높이 (마스크 안 윗면 쪽 값). 깊이가 없으면 None.

    위에서 거의 수직으로 보는 카메라 기준. 비스듬한 카메라는 높이가 짧게 나온다 (cos 만큼).
    depth_mm · empty_mm: uint16 mm (0 = 깊이 없음). 컬러로 칠한 깊이 그림은 못 쓴다.
    """
    d = np.asarray(depth_mm, float)
    e = np.asarray(empty_mm, float)
    ok = np.asarray(mask, bool) & (d > 0) & (e > 0)
    if ok.sum() < min_px:
        return None
    return float(np.percentile(e[ok] - d[ok], pct))


def choose_by_height(
    fits: Sequence[PieceFit], height_mm: float | None, iou_margin: float = 0.05
) -> PieceFit:
    """그림자 점수가 거의 같은 자세들 중에서 깊이 높이에 가장 가까운 것. 깊이가 없으면 1등."""
    best = max(fits, key=lambda f: f.iou)
    if height_mm is None:
        return best
    close = [f for f in fits if f.iou >= best.iou - iou_margin]
    return min(close, key=lambda f: (abs(f.height_mm - height_mm), -f.iou))


def mat_height_mm(
    depth_mm, mask, skip, cam_z: float, pct: float = 90.0, min_px: int = 20
) -> float | None:
    """조각 둘레에 보이는 매트와 비교한 높이 (빈 매트 깊이 없이). 못 재면 None.

    depth_mm: 사진과 같은 크기 · 같은 픽셀의 깊이 (카메라 Z mm, 0 = 없음). skip: 조각들이 있는 픽셀
    (둘레 매트에서 뺀다). cam_z: 카메라의 매트 위 높이. 매트는 평면이라 1/Z 가 픽셀의 1차식이고,
    한 시선 위의 높이는 cam_z * (1 - Z / 매트 Z) 다. 보정 H 만으로 구한 매트 거리는 40mm 가까이
    틀릴 수 있어 (초점 거리 어림, 12/08 실측) 쓰지 않는다.
    """
    import cv2

    mask = np.asarray(mask, bool)
    if depth_mm is None or np.shape(depth_mm) != mask.shape or not mask.any():
        return None
    d = np.asarray(depth_mm, float)
    ys, xs = np.nonzero(mask)
    y0, x0 = max(ys.min() - RING_PX[1], 0), max(xs.min() - RING_PX[1], 0)
    box = np.s_[y0 : ys.max() + RING_PX[1] + 1, x0 : xs.max() + RING_PX[1] + 1]
    d, mask = d[box], mask[box]

    def grow(m, r):
        return cv2.dilate(m.astype(np.uint8), np.ones((2 * r + 1, 2 * r + 1), np.uint8)) > 0

    top = mask & (d > 0)
    ring = grow(mask, RING_PX[1]) & ~grow(mask | np.asarray(skip, bool)[box], RING_PX[0]) & (d > 0)
    if top.sum() < min_px or ring.sum() < RING_MIN:
        return None

    def rows(m):
        v, u = np.nonzero(m)
        return np.c_[u, v, np.ones(len(u))]

    A, b = rows(ring), 1.0 / d[ring]
    rng, best = np.random.default_rng(0), None
    for _ in range(60):  # 둘레에 팔 · 손 · 못 본 조각이 섞여도 매트 평면을 찾는다
        i = rng.choice(len(b), 3, replace=False)
        if abs(np.linalg.det(A[i])) < 1.0:
            continue
        ok = np.abs(1.0 - (A @ np.linalg.solve(A[i], b[i])) / b) * cam_z < RING_TOL_MM
        if best is None or ok.sum() > best.sum():
            best = ok
    if best is None or best.sum() < max(RING_MIN, len(b) / 2):
        return None  # 둘레 반 넘게가 한 평면이 아니다 — 무엇이 매트인지 모름
    w = np.linalg.lstsq(A[best], b[best], rcond=None)[0]
    return float(np.percentile(cam_z * (1.0 - d[top] * (rows(top) @ w)), pct))


def too_high(fits: Sequence[PieceFit], height_mm: float | None, cube_mm: float) -> bool:
    """잰 높이가 그 조각의 어느 자세보다도 반 칸 넘게 높은가 (다른 조각 위에 얹힘 · 손에 들림)."""
    return height_mm is not None and height_mm > max(f.height_mm for f in fits) + cube_mm / 2


def choose_flat(
    fits: Sequence[PieceFit], index: int, height_mm: float | None, cube_mm: float
) -> PieceFit:
    """기본 자세 (바닥 자세 번호 index) 라고 믿고 고른다 (결정 10).

    높이 · 방향 · 위치가 모두 고른 자세 기준이라, 높이만 무시하지 않고 자세부터 기본으로 잡는다.
    예외: 깊이로 잰 높이가 기본 자세보다 반 칸 넘게 높거나, 윤곽이 다른 자세와 분명히 더 잘 맞을 때
    (FLAT_IOU_MARGIN 넘게). 깊이가 높지 않다고 하면 높이가 같은 자세하고만 견준다.
    """
    flat = next((f for f in fits if f.posture == index), None)
    if flat is None:
        return choose_by_height(fits, height_mm)
    pool = list(fits)
    if height_mm is not None:
        tall = [f for f in fits if f.height_mm > flat.height_mm]
        if height_mm > flat.height_mm + cube_mm / 2 and tall:
            return max(tall, key=lambda f: f.iou)
        pool = [f for f in fits if f.height_mm <= flat.height_mm]
    best = max(pool, key=lambda f: f.iou)
    return flat if best.iou - flat.iou <= FLAT_IOU_MARGIN else best


# ---------------- ④ 좌표계 ----------------
def pixels_to_mat(px, H) -> np.ndarray:
    """픽셀 (N, 2) → 매트 눈금 mm (N, 2). H 는 그 사진을 찍을 때의 카메라 보정값 (#141 좌표).

    카메라 보정 좌표가 곧 매트 눈금 좌표라 H 만 쓴다 (예전 CameraToMat 의 y 뒤집기는 뺌).
    """
    from app.vision.calib import to_mm

    return np.asarray(to_mm(H, px), float).reshape(-1, 2)
