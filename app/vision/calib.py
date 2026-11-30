# ruff: noqa: E501  — 안내 문장(한글)이 길어서 이 파일만 줄 길이 검사를 풉니다 (spikes/ 와 같은 이유)
"""카메라 → 작업대(mm) 보정 계산 (D-16: 원점 = 커팅 매트 모서리 ArUco 마커) — Issue #69 · #5 (영상 계산이라 app/vision, D-17).

작업대 위 ArUco 마커(인쇄한 네모 무늬) 4개 이상의 중심을 찾아, 카메라 픽셀 → 작업대 mm 변환(호모그래피)을 만든다.
마커 위치(mm)는 표로 정한다 (기본: 60 × 45 cm 매트 네 모서리 근처). 작업대가 평평하다는 가정이라
높이가 있는 물건은 깊이(HP60C) 값으로 따로 보정해야 한다 (#5 에서 확정).
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np

# 마커 번호 → 작업대 좌표 (mm, 마커 중심). 원점 마커(0번)는 매트 모서리(왼쪽 뒤)에 붙인다고 가정 (#5 에서 확정)
DEFAULT_LAYOUT = {0: (25.0, 25.0), 1: (25.0, 575.0), 2: (425.0, 575.0), 3: (425.0, 25.0)}
ARUCO_DICT = "DICT_4X4_50"


def detect_markers(rgb: np.ndarray) -> dict[int, np.ndarray]:
    """{마커 번호: 네 모서리 픽셀 (4, 2)}."""
    import cv2

    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    det = cv2.aruco.ArucoDetector(cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, ARUCO_DICT)))
    corners, ids, _ = det.detectMarkers(gray)
    if ids is None:
        return {}
    return {int(i): c.reshape(4, 2) for i, c in zip(ids.flatten(), corners, strict=True)}


def fit_homography(
    markers: dict[int, np.ndarray], layout: dict[int, tuple[float, float]]
) -> dict | None:
    """마커 중심 ↔ mm 로 호모그래피. 4개 이상 필요. 결과 {H, err_mean_mm, err_max_mm, used}."""
    import cv2

    used = [i for i in markers if i in layout]
    if len(used) < 4:
        return None
    px = np.array([markers[i].mean(axis=0) for i in used], dtype=np.float64)
    mm = np.array([layout[i] for i in used], dtype=np.float64)
    H, _ = cv2.findHomography(px, mm, 0)
    if H is None:
        return None
    pred = to_mm(H, px)
    err = np.linalg.norm(pred - mm, axis=1)
    return {
        "H": H.tolist(),
        "err_mean_mm": round(float(err.mean()), 2),
        "err_max_mm": round(float(err.max()), 2),
        "used": used,
    }


def to_mm(H, px) -> np.ndarray:
    """픽셀 (N,2) → 작업대 mm (N,2)."""
    H = np.asarray(H, dtype=np.float64)
    p = np.asarray(px, dtype=np.float64).reshape(-1, 2)
    q = np.c_[p, np.ones(len(p))] @ H.T
    return q[:, :2] / q[:, 2:3]


def save(cam: str, result: dict, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"calib_{cam}.json"
    path.write_text(
        json.dumps({"t": time.time(), **result}, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    return path


def load(cam: str, folder: Path) -> dict | None:
    path = folder / f"calib_{cam}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
