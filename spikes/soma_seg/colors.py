"""색으로 조각 찾기: HSV 색 범위 · 피부색 · 색 덩어리 넓히기(그늘진 면 포함)."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

# HSV (OpenCV: H 0~179) 조각 색 범위: [(hlo, hhi, smin, smax, vmin, vmax), ...]
COLORS = {
    "soma_v": [(0, 6, 130, 255, 60, 255), (170, 179, 130, 255, 60, 255)],  # 빨강
    "soma_l": [(6, 18, 150, 255, 100, 255)],  # 주황
    "soma_t": [(18, 35, 110, 255, 110, 255)],  # 노랑
    "soma_z": [(100, 130, 110, 255, 30, 255)],  # 진파랑
    "soma_a": [(0, 22, 70, 255, 15, 95), (165, 179, 70, 255, 15, 95)],  # 갈색 (어두움)
    "soma_b": [(40, 90, 60, 255, 50, 255)],  # 초록
    "soma_p": [(120, 165, 50, 255, 25, 230)],  # 보라 (12/01 오후 흰색에서 바꿈)
}
NARROW_HUE = (
    "soma_v",
    "soma_l",
    "soma_t",
    "soma_a",
)  # 빨간 테이프와 섞이지 않게 넓힐 때 색상 허용폭을 좁게


def read_video(path: Path) -> list[np.ndarray]:
    c = cv2.VideoCapture(str(path))
    out = []
    while True:
        ok, f = c.read()
        if not ok:
            return out
        out.append(f)


def in_ranges(hsv: np.ndarray, ranges) -> np.ndarray:
    m = np.zeros(hsv.shape[:2], bool)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    for hl, hh, sl, sh, vl, vh in ranges:
        m |= (h >= hl) & (h <= hh) & (s >= sl) & (s <= sh) & (v >= vl) & (v <= vh)
    return m


def skin_mask(bgr: np.ndarray) -> np.ndarray:
    """YCrCb 피부색. HSV 보다 주황 · 노랑 · 갈색 조각과 덜 겹친다."""
    y, cr, cb = cv2.split(cv2.cvtColor(bgr, cv2.COLOR_BGR2YCrCb))
    return (y > 70) & (cr >= 135) & (cr <= 170) & (cb >= 88) & (cb <= 128)


def tape_mask(bgr: np.ndarray) -> np.ndarray:
    """빨간 테이프 색 (H ≤ 5 또는 ≥ 172, 진함). 주황 L 은 H 9~11 이라 빠진다."""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    return (((hsv[..., 0] <= 5) | (hsv[..., 0] >= 172)) & (hsv[..., 1] > 110)).astype(np.uint8)


def color_mask(bgr: np.ndarray, cls: str, static: np.ndarray) -> np.ndarray:
    """그 조각 색인 곳 (늘 그 색인 곳 static 은 뺌), 작은 점은 지움."""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    m = in_ranges(hsv, COLORS[cls]) & ~static
    return cv2.morphologyEx(m.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))


def grow(bgr: np.ndarray, blob: np.ndarray, cls: str) -> np.ndarray:
    """색 덩어리에서 시작해 근처의 같은 색상(그늘진 면 포함) 픽셀을 붙이고 구멍을 메움."""
    h, w = bgr.shape[:2]
    x, y, bw, bh = cv2.boundingRect(blob.astype(np.uint8))
    r = int(max(bw, bh) * 0.8) + 8
    x0, y0, x1, y1 = max(0, x - r), max(0, y - r), min(w, x + bw + r), min(h, y + bh + r)
    hsv = cv2.cvtColor(bgr[y0:y1, x0:x1], cv2.COLOR_BGR2HSV).astype(np.int16)
    b = blob[y0:y1, x0:x1].astype(bool)
    hh, ss, vv = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    hm = int(np.median(hh[b]))
    dh = np.minimum(np.abs(hh - hm), 180 - np.abs(hh - hm))
    tol = 6 if cls in NARROW_HUE else 12
    rel = (dh <= tol) & (ss >= (50 if cls == "soma_a" else 40)) & (vv >= 20)
    if cls == "soma_a":
        rel &= vv <= 120
    m = cv2.morphologyEx((rel | b).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    _, lbl, _, _ = cv2.connectedComponentsWithStats(m)
    keep = [k for k in np.unique(lbl[b & (lbl > 0)])]
    m = np.isin(lbl, keep).astype(np.uint8)
    cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    sub = np.zeros_like(m)
    cv2.drawContours(sub, cnts, -1, 1, -1)
    out = np.zeros((h, w), np.uint8)
    out[y0:y1, x0:x1] = sub
    return out


def color_rule(bgr: np.ndarray, blob: np.ndarray, cls: str) -> np.ndarray:
    """grow 를 넓어지지 않을 때까지 (최대 4번) 반복 — 작은 한 면에서 시작해도 조각 전체로."""
    m = blob.astype(np.uint8)
    for _ in range(4):
        m2 = grow(bgr, m, cls)
        done = m2.sum() <= m.sum() * 1.02
        m = m2
        if done:
            break
    return m


def color_frac(bgr: np.ndarray, mask: np.ndarray, cls: str, blob: np.ndarray) -> float:
    """윤곽 안에서 그 조각 색(덩어리 색상 ±12)인 비율. 배경 · 다른 조각이 섞이면 낮다."""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV).astype(np.int16)
    hh, ss, vv = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    hm = int(np.median(hh[blob > 0]))
    dh = np.minimum(np.abs(hh - hm), 180 - np.abs(hh - hm))
    ok = (dh <= 12) & (ss >= 40)
    if cls == "soma_a":
        ok &= vv <= 140
    return float(ok[mask > 0].mean())


def dark_region(bgr: np.ndarray, purple: bool = False) -> np.ndarray:
    """매트(화면 대부분)보다 확 어둡고 색이 있는 곳 — 갈색 · 보라 조각의 그늘진 면. 회색 집게는 채도가 낮아 빠짐.
    purple: 조명 받은 윗면(연보라)도 포함."""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    v = hsv[..., 2].astype(np.int16)
    ref = int(np.median(v))
    d = (v < ref - 60) & (hsv[..., 1] > 35)
    if purple:
        h = hsv[..., 0]
        d |= (h >= 115) & (h <= 170) & (hsv[..., 1] > 22) & (v < ref - 15)
    return d
