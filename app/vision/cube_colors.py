"""두 카메라(위 · 옆) 픽셀 색으로 큐브 칸 확인하기 (#16, 개인 시험).

왜: 12/08 실물 녹화에서 팀 분할 모델은 펼쳐 둔 조각은 잘 알아봤지만, 조립된 큐브 안 조각은
거의 못 알아봤다 (완성 큐브에서 T 하나만). 그래서 칸 색은 모델 대신 픽셀 색 자체로 읽는다.

어떻게:
1. 시작할 때(조각이 펼쳐져 있을 때) 분할 모델 마스크로 조각마다 색(Lab 평균)을 배운다 → ColorTable.
2. 카메라 픽셀마다 '그 빛이 큐브 27칸을 어떤 순서로 지나는지'를 한 번 계산한다 → CubeRays.
   후보 조립마다 '처음 만나는 찬 칸의 조각'이 그 픽셀에 보일 조각이다 (가려짐이 저절로 들어감).
3. 보일 조각과 픽셀 색이 다른 곳의 비율 = 색 벌점. 위 · 옆 카메라 둘 다 같은 방법.

카메라는 soma_pose.CameraModel (px ~ K (R X + t), X = 작업대 mm, z 위).
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from app.vision.cube_reader import CUBE_MM, CubePose
from app.vision.soma_pose import CameraModel

_LOW = np.indices((3, 3, 3)).reshape(3, -1) * CUBE_MM  # 각 칸의 최소 좌표


def from_depth_model(m) -> CameraModel:
    """depth_topview.CameraModel (X = c + R·P) → soma_pose.CameraModel (P = R·X + t)."""
    R = np.asarray(m.R, float).T
    return CameraModel(np.asarray(m.K, float), R, -R @ np.asarray(m.c, float))


@dataclass
class ColorTable:
    """조각 이름 → Lab 평균색. 가장 가까운 색이 max_dist 안일 때만 그 조각으로 읽는다.

    밝기(L)는 l_weight 만큼만 센다: 옆면은 윗면보다 어두워, 밝기를 다 세면 그늘진 주황이
    빨강으로 읽혔다 (12/09 녹화 L 옆면). 색깔(a · b)이 주로 가른다.
    """

    names: list[str]
    lab: np.ndarray  # (조각 수, 3)
    max_dist: float = 30.0
    l_weight: float = 0.4

    @classmethod
    def learn(cls, rgb: np.ndarray, masks: dict[str, np.ndarray], max_dist: float = 30.0):
        """펼쳐 둔 조각 사진(RGB) + 조각별 마스크 → 색표. 마스크는 가장자리를 깎고 중앙값."""
        lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(float)
        names, cols = [], []
        for name, m in sorted(masks.items()):
            core = cv2.erode(m.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
            if core.sum() < 20:
                core = m.astype(bool)
            if core.sum() < 5:
                continue
            names.append(name)
            cols.append(np.median(lab[core], axis=0))
        return cls(names, np.asarray(cols), max_dist)

    def classify(self, rgb: np.ndarray, px: np.ndarray, r: int = 2) -> np.ndarray:
        """픽셀 (u, v) 들의 조각 이름 ('' = 모름 · 매트 · 그림자). 둘레 (2r+1)² 중앙값으로 본다."""
        h, w = rgb.shape[:2]
        out = np.full(len(px), "", dtype=object)
        u, v = np.rint(np.asarray(px, float).reshape(-1, 2)).astype(int).T
        ok = (u >= r) & (u < w - r) & (v >= r) & (v < h - r)
        if not ok.any() or not self.names:
            return out
        # 전체 사진을 매번 변환하지 않고 필요한 픽셀 주변만 한 번에 색표와 비교한다.
        dy, dx = np.mgrid[-r : r + 1, -r : r + 1]
        patches = rgb[v[ok, None] + dy.ravel(), u[ok, None] + dx.ravel()]
        lab = cv2.cvtColor(patches, cv2.COLOR_RGB2LAB)
        median = np.median(lab, axis=1)
        diff = (self.lab - median[:, None]) * [self.l_weight, 1.0, 1.0]
        dist = np.linalg.norm(diff, axis=2)
        best = np.argmin(dist, axis=1)
        matched = dist[np.arange(len(best)), best] <= self.max_dist
        out[np.flatnonzero(ok)[matched]] = np.asarray(self.names)[best[matched]]
        return out


@dataclass
class CubeRays:
    """카메라 픽셀마다 빛이 지나는 큐브 칸 순서 (가까운 칸부터).

    칸 번호 = x*9 + y*3 + z, -1 = 없음.
    """

    px: np.ndarray  # (N, 2) 픽셀 (u, v)
    cells: np.ndarray  # (N, M) int
    heights: np.ndarray  # 같은 순서로 처음 만나는 면의 높이(mm)

    @classmethod
    def at_points(cls, cam: CameraModel, pose: CubePose, px: np.ndarray) -> CubeRays:
        px = np.asarray(px, float).reshape(-1, 2)
        c = cam.center()
        Kinv = np.linalg.inv(cam.K)
        d = (np.c_[px, np.ones(len(px))] @ Kinv.T) @ cam.R  # 작업대 방향 (R.T @ K⁻¹ p)
        d /= np.linalg.norm(d, axis=1, keepdims=True)
        # 큐브 좌표로: u, v 는 돌리고, z 는 그대로
        cu, cv = pose.to_cube(np.array(c[0]), np.array(c[1]))
        a = np.radians(pose.yaw_deg)
        du = d[:, 0] * np.cos(a) + d[:, 1] * np.sin(a)
        dv = -d[:, 0] * np.sin(a) + d[:, 1] * np.cos(a)
        o = np.array([float(cu), float(cv), c[2]])
        D = np.c_[du, dv, d[:, 2]]
        # 칸의 두 대각 꼭짓점으로 여섯 면을 정한다. 세 축에서 모두 칸 안인 거리만
        # 남기면 비스듬한 모서리도 일정 간격으로 빛을 따라갈 때처럼 건너뛰지 않는다.
        enter = np.zeros((len(px), 27))
        leave = np.full_like(enter, np.inf)
        for axis, low in enumerate(_LOW):
            direction = D[:, axis, None]
            parallel = np.abs(direction) < 1e-12
            denom = np.where(parallel, 1, direction)
            start = low - o[axis]
            end = start + CUBE_MM
            t0, t1 = start / denom, end / denom
            enter = np.maximum(enter, np.where(parallel, 0, np.minimum(t0, t1)))
            inside = (start <= 0) & (end > 0)
            far = np.where(parallel, np.where(inside, np.inf, 0), np.maximum(t0, t1))
            leave = np.minimum(leave, far)
        enter[leave - enter <= 1e-8] = np.inf  # 꼭짓점만 스치면 면이 보이지 않는다
        # 축마다 내부 경계 두 개를 지나므로 한 줄에 최대 일곱 칸이다.
        cells = np.argsort(enter, axis=1)[:, :7]
        distance = np.take_along_axis(enter, cells, axis=1)
        empty = ~np.isfinite(distance)
        cells[empty] = -1
        distance[empty] = 0
        heights = o[2] + distance * D[:, 2, None]
        return cls(px, cells, heights)

    @classmethod
    def grid(cls, cam: CameraModel, pose: CubePose, shape, step_px: int = 4) -> CubeRays:
        """큐브(75 mm 상자)가 비치는 사진 영역을 step_px 간격으로."""
        side = 3 * CUBE_MM
        corners = []
        for u in (0, side):
            for v in (0, side):
                x, y = pose.to_table(np.array(float(u)), np.array(float(v)))
                for z in (0, side):
                    corners.append([float(x), float(y), z])
        uv = cam.project(np.asarray(corners))
        h, w = shape[:2]
        u0, v0 = np.clip(np.floor(uv.min(0)), 0, [w - 1, h - 1]).astype(int)
        u1, v1 = np.clip(np.ceil(uv.max(0)), 0, [w - 1, h - 1]).astype(int)
        us, vs = np.meshgrid(np.arange(u0, u1 + 1, step_px), np.arange(v0, v1 + 1, step_px))
        r = cls.at_points(cam, pose, np.c_[us.ravel(), vs.ravel()])
        keep = (r.cells >= 0).any(axis=1)
        return cls(r.px[keep], r.cells[keep], r.heights[keep])

    def expected(self, asm: dict[str, frozenset]) -> np.ndarray:
        """그 조립이면 픽셀마다 보일 조각 ('' = 큐브 칸은 지나지만 모두 빔 → 뒤의 것이 보임)."""
        return self.visible(asm)[0]

    def visible(self, asm: dict[str, frozenset]) -> tuple[np.ndarray, np.ndarray]:
        """가려지지 않은 첫 면의 조각 이름과 높이. 빈 곳은 작업대 높이 0이다."""
        owner = np.full(28, "", dtype=object)
        occupied = np.zeros(28, dtype=bool)
        for p, cs in asm.items():
            for x, y, z in cs:
                idx = x * 9 + y * 3 + z
                owner[idx] = p
                occupied[idx] = True
        idx, heights = self.first_hit(occupied)
        return owner[idx], heights

    def first_hit(self, occupied: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """찬 칸 표시(28칸, 마지막은 '없음') → 픽셀마다 처음 만나는 찬 칸 번호(-1 = 없음) · 높이.

        속도 (12/16): 픽셀은 수천 개지만 '지나는 칸 순서'는 수백 가지뿐이라, 같은 순서끼리 묶어
        한 번만 따진다 (np.unique). 묶음은 처음 한 번만 만들어 둔다. 결과는 픽셀마다 따질 때와 같다.
        """
        idx, heights = self.first_hit_many(np.asarray(occupied)[None])
        return idx[0], heights[0]

    def first_hit_many(self, occupied: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """first_hit 을 조립 여러 개에 한꺼번에: occupied (조립 수, 28) → (조립 수, 픽셀 수) 둘."""
        if getattr(self, "_groups", None) is None:
            uniq, inv = np.unique(self.cells, axis=0, return_inverse=True)
            self._groups = (uniq, inv.reshape(-1), np.arange(len(self.cells)))
        uniq, inv, row = self._groups
        full = occupied[:, uniq]  # (조립 수, 순서 가짓수, 7)
        first_u = np.argmax(full, axis=2)
        hit_u = np.take_along_axis(full, first_u[..., None], axis=2)[..., 0]
        first, hit = first_u[:, inv], hit_u[:, inv]
        idx = np.where(hit, self.cells[row, first], -1)
        return idx, np.where(hit, self.heights[row, first], 0.0)

    def mismatch(self, asm: dict[str, frozenset], observed: np.ndarray) -> tuple[int, int]:
        """(색이 다른 픽셀 수, 비교한 픽셀 수). 비교 = 조각이 보여야 하고 픽셀 색도 읽힌 곳."""
        exp = self.expected(asm)
        cmp = (exp != "") & (observed != "")
        return int((exp[cmp] != observed[cmp]).sum()), int(cmp.sum())


def checker_for_pose(
    shots: list[tuple[CameraModel, np.ndarray]], table: ColorTable, step_px: int = 4
):
    """사진들(카메라, RGB) → (큐브 자리 → (조립 → 색이 다른 비율 0~1)).

    큐브 자리는 읽을 때 정해지므로(cube_reader.read_auto) 자리를 받아 빛 · 픽셀 색을 그때 계산한다.
    비교한 픽셀이 너무 적으면(min 20) 그 카메라는 빼고, 하나도 없으면 벌점 0.
    """

    def for_pose(pose: CubePose):
        views = []
        for cam, rgb in shots:
            rays = CubeRays.grid(cam, pose, rgb.shape, step_px)
            views.append((rays, table.classify(rgb, rays.px)))

        def check(asm: dict[str, frozenset]) -> float:
            bad = n = 0
            for rays, obs in views:
                b, k = rays.mismatch(asm, obs)
                if k >= 20:
                    bad, n = bad + b, n + k
            return bad / n if n else 0.0

        return check

    return for_pose


def _to_floor(cam: CameraModel, uv: np.ndarray) -> np.ndarray:
    """픽셀들 → 빛이 바닥(z=0)과 만나는 작업대 점 (N, 2)."""
    d = (np.c_[uv, np.ones(len(uv))] @ np.linalg.inv(cam.K).T) @ cam.R
    c = cam.center()
    t = -c[2] / d[:, 2]
    return c[:2] + d[:, :2] * t[:, None]


def image_yaw(
    rgb: np.ndarray,
    cam: CameraModel,
    pts: np.ndarray,
    min_sat: int = 60,
    min_edges: int = 30,
    min_agree: float = 0.15,
) -> float | None:
    """위 카메라 사진의 조각 모서리 방향으로 큐브 각도 (도, [-45, 45)). 모르면 None.

    pts: 깊이로 찾은 덩어리의 작업대 점 (N, 3) — 사진에서 볼 곳을 정한다.
    - 사진 모서리는 선명하다 (깊이는 약 7 mm 흐려 작은 조각이 둥글게 보임, 12/08 녹화).
    - 수평 모서리의 방향은 높이를 몰라도 바닥(z=0)으로 옮겨 그대로다 (평행 평면 사이 투영 = 닮음).
    - 매트 무늬 선(회색)은 빼려고 조각 색(채도 min_sat 넘음) 바로 옆 모서리만 쓴다.
    - 세로 모서리(옆면)는 바닥에 옮기면 카메라 발밑에서 뻗는 방향이 되므로 그 방향 ±10° 는 뺀다.
    - 90° 마다 같으므로 4배 각도로 평균 (모서리 세기 가중). 방향이 안 모이면(min_agree) None.
    """
    pts = np.asarray(pts, float).reshape(-1, 3)
    if not len(pts):
        return None
    h, w = rgb.shape[:2]
    uv = cam.project(pts)
    ok = (uv[:, 0] >= 0) & (uv[:, 0] < w) & (uv[:, 1] >= 0) & (uv[:, 1] < h)
    if ok.sum() < 3:
        return None
    hull = cv2.convexHull(uv[ok].astype(np.int32))
    # 사진 전체 대신 덩어리 둘레만 잘라서 계산한다 (속도, 12/16 — 결과는 같음).
    # 볼 곳(roi)은 덩어리 상자 + 10 픽셀(21×21 넓히기)까지라, 3 픽셀 더 여유를 두면
    # 모서리 세기(3×3) · 조각 옆(5×5) 계산이 사진 전체로 할 때와 똑같은 값이 나온다.
    bx, by, bw, bh = cv2.boundingRect(hull)
    pad = 10 + 3
    x0, y0 = max(0, bx - pad), max(0, by - pad)
    x1, y1 = min(w, bx + bw + pad), min(h, by + bh + pad)
    if x1 <= x0 or y1 <= y0:
        return None
    rgb = np.ascontiguousarray(rgb[y0:y1, x0:x1])
    roi = np.zeros(rgb.shape[:2], np.uint8)
    cv2.fillConvexPoly(roi, hull - np.array([x0, y0], np.int32), 1)
    roi = cv2.dilate(roi, np.ones((21, 21), np.uint8)) > 0
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    gx = np.stack([cv2.Sobel(lab[:, :, k], cv2.CV_32F, 1, 0, ksize=3) for k in range(3)])
    gy = np.stack([cv2.Sobel(lab[:, :, k], cv2.CV_32F, 0, 1, ksize=3) for k in range(3)])
    mag = np.hypot(gx, gy)
    best = np.argmax(mag, axis=0)  # 픽셀마다 가장 센 색 채널
    gx = np.take_along_axis(gx, best[None], 0)[0]
    gy = np.take_along_axis(gy, best[None], 0)[0]
    mag = np.take_along_axis(mag, best[None], 0)[0]
    sat = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)[:, :, 1]
    near_piece = cv2.dilate((sat > min_sat).astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    cand = roi & near_piece
    if cand.sum() < min_edges:
        return None
    thr = max(20.0, float(np.percentile(mag[cand], 70)))
    vs, us = np.nonzero(cand & (mag > thr))
    if len(us) < min_edges:
        return None
    g = np.c_[gx[vs, us], gy[vs, us]]
    t = np.c_[-g[:, 1], g[:, 0]] / np.linalg.norm(g, axis=1, keepdims=True)  # 모서리 방향
    p1 = np.c_[us + x0, vs + y0].astype(float)  # 잘라낸 조각 → 원래 사진 픽셀 자리
    a = _to_floor(cam, p1)
    b = _to_floor(cam, p1 + 3.0 * t)
    d = b - a
    theta = np.arctan2(d[:, 1], d[:, 0])
    radial = a - cam.center()[:2]
    rad = np.arctan2(radial[:, 1], radial[:, 0])
    off = np.abs((theta - rad + np.pi / 2) % np.pi - np.pi / 2)
    keep = off > np.radians(10)
    if keep.sum() < min_edges:
        return None
    wgt = mag[vs, us][keep]
    z = np.sum(wgt * np.exp(4j * theta[keep]))
    if abs(z) / wgt.sum() < min_agree:
        return None
    return float(np.degrees(np.angle(z)) / 4.0)
