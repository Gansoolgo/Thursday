"""위 깊이 카메라 사진 → 작업대 좌표 높이 지도 (#16, 개인 시험).

흐름: 깊이(카메라 Z, mm) → 렌즈 · 자세로 3D 점 → 작업대 좌표 (x, y, 높이) → 2 mm 칸 지도(TopView).

- 렌즈 · 자세는 팀 위 카메라 보정(픽셀 → 작업대 H)과 빈 매트 깊이를 함께 써서 맞춘다
  (CameraModel.fit). 사진 가운데를 렌즈 중심으로 두고 초점 거리 하나만 푼다.
- 높이를 '사진 같은 자리'로 옮기면 안 된다: 카메라가 79 cm 위에서 비스듬히 보므로 50 mm 높이의
  조각 윗면은 H 로 옮기면 바닥 자리에서 10 mm 넘게 어긋난다.
  그래서 3D 로 되돌려 x · y 를 다시 구한다.
- 깊이 값 자체의 남은 비율 오차는 높이를 아는 블록으로 잰 값(scale)으로 나눈다
  (12/07 의 '두 층 50~65 mm' 는 대충 계산 탓, 3D 로 되돌리면 50 mm).
- 빈 매트에서 평면을 한 번 맞춰 두면(mat_plane) 남은 기울기 · 높이 차를 뺀다.
카메라 접근은 하지 않는다 (app/hw/camera.HP60CCamera 가 준 배열만 받는다).
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from app.vision.cube_reader import CUBE_MM, CubePose, TopView


@lru_cache(maxsize=4)
def _pixel_rays(h: int, w: int, fx: float, fy: float, cx: float, cy: float):
    """픽셀마다 ((u - cx) / fx, (v - cy) / fy) — 사진 크기 · 렌즈가 같으면 늘 같아서 한 번만 만든다.

    lru_cache = 같은 값으로 다시 부르면 앞에서 만든 결과를 돌려주는 기억장소. 함께 쓰는 배열이라
    고치지 못하게 읽기 전용으로 둔다."""
    v, u = np.mgrid[0:h, 0:w].astype(float)
    au, av = (u - cx) / fx, (v - cy) / fy
    au.setflags(write=False)
    av.setflags(write=False)
    return au, av


@dataclass(frozen=True)
class CameraModel:
    """카메라 렌즈(K) · 자세. 카메라 점 P → 작업대 scale * R @ P + c (mm).

    scale 은 깊이 값의 비율 오차까지 함께 흡수한다 (매트 위 거리가 보정과 맞도록).
    """

    K: np.ndarray
    R: np.ndarray
    c: np.ndarray
    scale: float = 1.0
    fit_err_mm: float = 0.0  # 맞춘 매트 점의 남은 차이 (중앙값, mm)

    @property
    def center(self) -> np.ndarray:
        """카메라 위치 (작업대 mm)."""
        return self.c

    @classmethod
    def fit(
        cls,
        H_px_to_table,
        depth_mm: np.ndarray,
        area: tuple[float, float, float, float] = (40.0, 40.0, 540.0, 380.0),
        f_range: tuple[float, float] = (300.0, 1500.0),
        n_pts: int = 4000,
        fit_scale: bool = False,
    ) -> CameraModel:
        """빈 매트(조각이 조금 있어도 됨) 깊이 + 팀 보정 H 로 초점 거리와 자세를 맞춘다.

        같은 픽셀을 H 로 옮긴 매트 자리 (x, y, 0) 와 깊이로 되돌린 3D 점이 겹치게 하는 닮음 변환
        (회전 · 이동, fit_scale 이면 비율도)을 초점 거리마다 구하고,
        남은 차이가 가장 작은 초점 거리를 고른다.
        H 한 장만으로는 초점 거리가 불안정했다 (두 식이 1317 · 550 px 로 다름, 12/08).
        비율까지 풀면 초점 거리와 비율이 서로 바뀌어 맞는다 (실사진에서 비율 0.625 · 높이가 60%로
        줄어듦) → 기본은 깊이 mm 를 그대로 믿고(비율 1), 남은 높이 비율은 블록으로 따로 잰다.
        """
        H = np.asarray(H_px_to_table, float)
        h, w = depth_mm.shape
        v, u = np.mgrid[0:h, 0:w].astype(float)
        q = H @ np.stack([u.ravel(), v.ravel(), np.ones(u.size)])
        tx, ty = (q[0] / q[2]).reshape(h, w), (q[1] / q[2]).reshape(h, w)
        x0, y0, x1, y1 = area
        m = (depth_mm > 0) & (tx >= x0) & (tx <= x1) & (ty >= y0) & (ty <= y1)
        idx = np.flatnonzero(m.ravel())
        if idx.size < 500:
            raise ValueError(f"매트 점이 너무 적어요 ({idx.size}개) — 카메라 · 보정을 확인하세요")
        if idx.size > n_pts:
            idx = idx[np.linspace(0, idx.size - 1, n_pts).astype(int)]
        uu, vv, Z = u.ravel()[idx], v.ravel()[idx], depth_mm.ravel()[idx].astype(float)
        dst = np.stack([tx.ravel()[idx], ty.ravel()[idx], np.zeros(idx.size)], 1)
        cx, cy = w / 2.0, h / 2.0

        def solve(f: float, keep: np.ndarray):
            src = np.stack([(uu - cx) / f * Z, (vv - cy) / f * Z, Z], 1)
            R, sc, c = _similarity(src[keep], dst[keep], fit_scale)
            r = np.linalg.norm(src @ R.T * sc + c - dst, axis=1)
            return R, sc, c, r

        keep = np.ones(idx.size, bool)
        best = None
        for rnd in range(3):
            fs = (
                np.arange(f_range[0], f_range[1] + 1, 20.0)
                if best is None
                else np.arange(best[0] - 30, best[0] + 31, 2.0 if rnd == 1 else 0.5)
            )
            for f in fs:
                R, sc, c, r = solve(float(f), keep)
                e = float(np.median(r[keep]))
                if best is None or e < best[1]:
                    best = (float(f), e)
            R, sc, c, r = solve(best[0], keep)
            keep = r < max(3 * float(np.median(r)), 3.0)  # 조각 · 물건 위 점은 뺀다
        f = best[0]
        R, sc, c, r = solve(f, keep)
        K = np.array([[f, 0, cx], [0, f, cy], [0, 0, 1.0]])
        return cls(K, R, c, float(sc), float(np.median(r[keep])))

    def table_points(self, depth_mm: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """깊이 사진 → 작업대 (x, y, z) 배열 (깊이 0 = NaN)."""
        h, w = depth_mm.shape
        Z = depth_mm.astype(float)
        Z[Z <= 0] = np.nan
        fx, fy, cx, cy = self.K[0, 0], self.K[1, 1], self.K[0, 2], self.K[1, 2]
        au, av = _pixel_rays(h, w, float(fx), float(fy), float(cx), float(cy))
        # 속도 (12/16): 사진 전체를 한 번에 하면 큰 임시 배열 때문에 느려서 32 줄씩 나눠 계산한다.
        # 줄마다 하는 계산(같은 식 · 같은 행렬 곱)은 그대로라 값은 한 번에 할 때와 똑같다
        # (녹화 깊이 202 장으로 소수점 끝자리까지 같음을 확인).
        T = np.empty((h, w, 3))
        for r0 in range(0, h, 32):
            z = Z[r0 : r0 + 32]
            P = np.stack([au[r0 : r0 + 32] * z, av[r0 : r0 + 32] * z, z], axis=-1)
            T[r0 : r0 + 32] = self.scale * (P @ self.R.T) + self.c
        return T[..., 0], T[..., 1], T[..., 2]

    def project(self, X: np.ndarray) -> np.ndarray:
        """작업대 점 (N, 3) → 픽셀 (N, 2). 시험 · 그림용."""
        P = ((X - self.c) / self.scale) @ self.R
        p = P @ self.K.T
        return p[:, :2] / p[:, 2:3]


def _similarity(
    src: np.ndarray, dst: np.ndarray, fit_scale: bool = True
) -> tuple[np.ndarray, float, np.ndarray]:
    """src 를 dst 에 겹치는 닮음 변환 (Umeyama): dst ≈ s R src + c."""
    ms, md = src.mean(0), dst.mean(0)
    a, b = src - ms, dst - md
    U, S, Vt = np.linalg.svd(b.T @ a / len(src))
    D = np.eye(3)
    if np.linalg.det(U) * np.linalg.det(Vt) < 0:
        D[2, 2] = -1
    R = U @ D @ Vt
    s = float(np.trace(np.diag(S) @ D) / (a**2).sum(1).mean()) if fit_scale else 1.0
    return R, s, md - s * R @ ms


def median_depth(frames: list[np.ndarray]) -> np.ndarray:
    """여러 장 깊이의 픽셀별 중앙값 (0 = 못 잼은 빼고). 절반 넘게 못 잰 픽셀은 0."""
    a = np.stack([f.astype(float) for f in frames])
    a[a <= 0] = np.nan
    ok = np.sum(~np.isnan(a), axis=0) * 2 > len(frames)
    with np.errstate(all="ignore"):
        m = np.nanmedian(a, axis=0)
    return np.where(ok, np.nan_to_num(m), 0).astype(np.uint16)


@dataclass(frozen=True)
class MatPlane:
    """빈 매트에서 맞춘 평면 z = a x + b y + c (작업대 mm). 남은 기울기 · 높이 차."""

    a: float
    b: float
    c: float
    resid_mm: float  # 맞춘 점들의 남은 차이 (중앙값, mm)
    n: int

    def z(self, x, y):
        return self.a * x + self.b * y + self.c


def fit_mat_plane(
    model: CameraModel,
    depth_mm: np.ndarray,
    area: tuple[float, float, float, float] = (60.0, 60.0, 520.0, 360.0),
    keep_mm: float = 6.0,
) -> MatPlane:
    """빈 매트 깊이로 평면을 맞춘다. area = (x0, y0, x1, y1) 작업대 mm, 튀는 점은 반복해 뺀다."""
    X, Y, Z = model.table_points(depth_mm)
    x0, y0, x1, y1 = area
    m = ~np.isnan(Z) & (X >= x0) & (X <= x1) & (Y >= y0) & (Y <= y1)
    if m.sum() < 500:
        raise ValueError(f"매트 점이 너무 적어요 ({int(m.sum())}개) — 카메라 · 보정을 확인하세요")
    sel = m.copy()
    k = np.zeros(3)
    for _ in range(6):
        A = np.c_[X[sel], Y[sel], np.ones(int(sel.sum()))]
        k, *_ = np.linalg.lstsq(A, Z[sel], rcond=None)
        r = np.abs(Z - (k[0] * X + k[1] * Y + k[2]))
        sel = m & (r < keep_mm)
    resid = float(np.median(np.abs(Z - (k[0] * X + k[1] * Y + k[2]))[sel]))
    return MatPlane(float(k[0]), float(k[1]), float(k[2]), resid, int(sel.sum()))


def make_topview(
    model: CameraModel,
    depth_mm: np.ndarray,
    pose: CubePose,
    plane: MatPlane | None = None,
    scale: float = 1.0,
    margin_mm: float = 30.0,
    mm_per_px: float = 2.0,
    labels: np.ndarray | None = None,
    points: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None,
) -> TopView:
    """깊이 사진 → 큐브 둘레의 높이 지도 (작업대 좌표, 못 잰 칸 NaN).

    labels: 사진 픽셀마다 조각 이름 ('soma_z', 없으면 '') — 팀 분할 모델 결과.
    주면 지도 색에 넣는다.
    points: 이미 구한 model.table_points(depth_mm) 결과 (X, Y, Z) — 주면 다시 계산하지 않는다
    (깊이 → 작업대 점 바꾸기가 무거워서, 같은 깊이로 두 번 하지 않게, 12/16).
    """
    X, Y, Z = points if points is not None else model.table_points(depth_mm)
    if plane is not None:
        Z = Z - plane.z(X, Y)
    Z = Z / scale
    # 큐브가 돌아가 있어도 다 들어가게 큐브 대각선만큼 잡는다
    half = 1.5 * CUBE_MM * np.sqrt(2) + margin_mm
    cx, cy = pose.to_table(np.array(1.5 * CUBE_MM), np.array(1.5 * CUBE_MM))
    x0, y0 = float(cx) - half, float(cy) - half
    n = int(np.ceil(2 * half / mm_per_px))
    ok = ~np.isnan(Z)
    i = np.floor((X[ok] - x0) / mm_per_px).astype(int)
    j = np.floor((Y[ok] - y0) / mm_per_px).astype(int)
    inside = (i >= 0) & (i < n) & (j >= 0) & (j < n)
    flat = j[inside] * n + i[inside]
    s = np.bincount(flat, weights=Z[ok][inside], minlength=n * n)
    c = np.bincount(flat, minlength=n * n)
    with np.errstate(all="ignore"):
        hm = np.where(c > 0, s / np.maximum(c, 1), np.nan).reshape(n, n)
    color = np.full((n, n), "", dtype=object)
    if labels is not None:
        lab = labels[ok][inside]
        has = lab != ""
        color.ravel()[flat[has]] = lab[has]
    return TopView(hm, color, x0, y0, mm_per_px)
