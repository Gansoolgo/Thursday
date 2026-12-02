"""카메라 → 작업대(mm) 보정이 아직 맞는지 검사 + 보정값 재계산 (Issue #129, 방식 A · #5 후속).

- 기준 보정: config/camera_calibration.yaml
  (박휘성 #101, spikes/calibration.py calibrate 가 만든 팀 값)
  좌표계 D-16: 원점 = 로봇 쪽 왼쪽 0번 마커 중심, x = 로봇 쪽 긴 변, y = 사용자 쪽, mm.
- 이 PC 에서 다시 계산한 값: logs/hanbang/camera_calibration.yaml (레포에 안 올라감).
  있으면 먼저 씀.
- 검사 (check): 코너 마커 0~3번을 지금 보정으로 mm 로 바꿔 실제 위치와 비교. 5 mm 넘으면 "warn".
- 재계산 (recalibrate): 코너 마커 4개가 다 보일 때만 16점으로 다시 맞춤.
- 한방 자리 ↔ 보정 이름: top = front (HP60C 0번, 위), side = side (HP60C 1번). 손목 카메라는 없음.

계산은 spikes/calibration.py (박휘성) 를 그대로 옮겨 씀 — numpy 만 (테스트에서 OpenCV 없이 돈다).
"""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[2]
TEAM_PATH = ROOT / "config" / "camera_calibration.yaml"
LOCAL_PATH = ROOT / "logs" / "hanbang" / "camera_calibration.yaml"
CAM_KEY = {"top": "front", "side": "side"}  # 한방 카메라 자리 → 보정 파일 이름
LAST: dict[
    str, dict
] = {}  # 자리별 마지막 검사 결과 (한방 프로그램 전체가 같이 봄, 왼쪽 메뉴 표시용)
ICON = {"ok": "✅", "warn": "⚠", "unknown": "❔", "none": "—"}
WARN_MM = (
    5.0  # spikes DRIFT_WARN_MM 과 같음: 다시 보정 직후 1~3 mm, 카메라가 밀리면 15~40 mm (11/30)
)
DEFAULT_MARKERS = {
    "dictionary": "DICT_4X4_50",
    "size_mm": 50.0,
    "centers_mm": {0: [0.0, 0.0], 1: [530.0, 0.0], 2: [530.0, 380.0], 3: [0.0, 380.0]},
}


# ---------------- 계산 (spikes/calibration.py 에서 옮김) ----------------
def _normalizer(p: np.ndarray) -> np.ndarray:
    m = p.mean(axis=0)
    d = np.linalg.norm(p - m, axis=1).mean()
    s = np.sqrt(2) / d if d > 0 else 1.0
    return np.array([[s, 0, -s * m[0]], [0, s, -s * m[1]], [0, 0, 1]])


def fit_homography(src, dst) -> np.ndarray:
    """src (N,2) → dst (N,2) 호모그래피 (정규화한 DLT, 최소제곱). N ≥ 4."""
    src, dst = np.asarray(src, float).reshape(-1, 2), np.asarray(dst, float).reshape(-1, 2)
    ts, td = _normalizer(src), _normalizer(dst)
    s = np.c_[src, np.ones(len(src))] @ ts.T
    d = np.c_[dst, np.ones(len(dst))] @ td.T
    rows = []
    for (x, y, _), (u, v, _) in zip(s, d, strict=True):
        rows.append([-x, -y, -1, 0, 0, 0, u * x, u * y, u])
        rows.append([0, 0, 0, -x, -y, -1, v * x, v * y, v])
    _, _, vt = np.linalg.svd(np.asarray(rows))
    h = np.linalg.inv(td) @ vt[-1].reshape(3, 3) @ ts
    return h / h[2, 2]


def apply_h(h, pts) -> np.ndarray:
    p = np.asarray(pts, float).reshape(-1, 2)
    q = np.c_[p, np.ones(len(p))] @ np.asarray(h, float).T
    return q[:, :2] / q[:, 2:3]


def ideal_corners(center, size_mm: float) -> np.ndarray:
    """마커 네 모서리의 작업대 좌표 (돌아가는 순서)."""
    cx, cy = center
    h = size_mm / 2
    return np.array([[cx - h, cy - h], [cx + h, cy - h], [cx + h, cy + h], [cx - h, cy + h]])


def _match_corners(rough_mm: np.ndarray, ideal: np.ndarray) -> np.ndarray:
    """검출한 모서리 4점에 맞는 작업대 모서리 순서 (회전 4 × 뒤집기 2 중 가장 가까운 것)."""
    best, best_cost = ideal, np.inf
    for order in (ideal, ideal[::-1]):
        for k in range(4):
            cand = np.roll(order, k, axis=0)
            cost = np.linalg.norm(rough_mm - cand, axis=1).sum()
            if cost < best_cost:
                best, best_cost = cand, cost
    return best


def marker_center(corners) -> np.ndarray:
    """마커 중심 픽셀 = 두 대각선의 교점 (원근이 있어도 정확)."""
    p = np.asarray(corners, float).reshape(4, 2)
    d1, d2 = p[2] - p[0], p[3] - p[1]
    t = np.linalg.solve(np.array([d1, -d2]).T, p[1] - p[0])[0]
    return p[0] + t * d1


def average(detections: list[dict]) -> dict[int, np.ndarray]:
    """여러 프레임의 검출 {번호: 모서리 (4,2)} → 마커마다 보인 프레임끼리 평균 (떨림 줄이기)."""
    acc: dict[int, list] = {}
    for det in detections:
        for i, c in det.items():
            acc.setdefault(int(i), []).append(np.asarray(c, float).reshape(4, 2))
    return {i: np.mean(cs, axis=0) for i, cs in acc.items()}


def _centers(markers: dict) -> dict[int, list]:
    return {int(k): v for k, v in markers["centers_mm"].items()}


def recalibrate(detected: dict, markers: dict) -> dict:
    """코너 마커 4개 모서리 16점으로 다시 맞춤. 4개가 다 안 보이면 ok=False + 이유.

    마커가 일부만 보이면 오차가 6~10 mm 로 커져서(11/30 holdout) 받지 않는다."""
    centers = _centers(markers)
    seen = sorted(i for i in centers if i in detected)
    missing = sorted(set(centers) - set(seen))
    if missing:
        return {
            "ok": False,
            "missing": missing,
            "reason": f"코너 마커 4개가 다 보여야 합니다 (안 보임: {missing})"
            " — 팔·손·물건을 치우고 다시",
        }
    px_c = np.array([marker_center(detected[i]) for i in seen])
    rough = fit_homography(px_c, np.array([centers[i] for i in seen]))
    px, mm = [], []
    for i in seen:
        c = np.asarray(detected[i], float).reshape(4, 2)
        mm.append(_match_corners(apply_h(rough, c), ideal_corners(centers[i], markers["size_mm"])))
        px.append(c)
    px, mm = np.vstack(px), np.vstack(mm)
    h = fit_homography(px, mm)
    err = np.linalg.norm(apply_h(h, px) - mm, axis=1)
    return {
        "ok": True,
        "H": np.round(h, 10).tolist(),
        "markers_used": seen,
        "points": len(px),
        "fit_err_mean_mm": round(float(err.mean()), 2),
        "fit_err_max_mm": round(float(err.max()), 2),
    }


def check(detected: dict, cfg: dict, slot: str, warn_mm: float = WARN_MM) -> dict:
    """저장된 보정이 아직 맞는지.

    status: ok · warn(밀림) · unknown(마커 2개 미만) · none(보정 없음)."""
    cam = cfg.get("cameras", {}).get(CAM_KEY.get(slot, ""))
    if not cam or "H" not in cam:
        return {"status": "none", "seen": [], "missing": [], "err_mm": {}, "max_mm": None}
    centers = _centers(cfg.get("markers") or DEFAULT_MARKERS)
    seen = sorted(i for i in centers if i in detected)
    errs = {}
    for i in seen:
        p = apply_h(cam["H"], [marker_center(detected[i])])[0]
        errs[i] = round(float(np.linalg.norm(p - np.asarray(centers[i], float))), 1)
    out = {"seen": seen, "missing": sorted(set(centers) - set(seen)), "err_mm": errs}
    if len(seen) < 2:
        return {**out, "status": "unknown", "max_mm": None}
    mx = round(float(max(errs.values())), 1)
    return {**out, "status": "ok" if mx <= warn_mm else "warn", "max_mm": mx}


# ---------------- 파일 (팀 값 + 이 PC 값) ----------------
def _read(path: Path) -> dict:
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def load(team: Path = TEAM_PATH, local: Path = LOCAL_PATH) -> dict:
    """팀 보정 + 이 PC 보정(있으면 그 카메라를 덮음). 카메라마다 source = '팀' | '이 PC'."""
    cfg = _read(team)
    cams = {k: {**v, "source": "팀"} for k, v in (cfg.get("cameras") or {}).items()}
    for k, v in (_read(local).get("cameras") or {}).items():
        cams[k] = {**v, "source": "이 PC"}
    return {"markers": cfg.get("markers") or DEFAULT_MARKERS, "cameras": cams}


def save_local(slot: str, result: dict, local: Path = LOCAL_PATH) -> Path:
    """다시 계산한 값을 이 PC 파일에만 저장 (팀 config 는 그대로)."""
    data = _read(local)
    cams = data.get("cameras") or {}
    keep = ("H", "markers_used", "points", "fit_err_mean_mm", "fit_err_max_mm")
    cams[CAM_KEY[slot]] = {
        "date": time.strftime("%Y-%m-%d %H:%M"),
        **{k: result[k] for k in keep if k in result},
    }
    data["cameras"] = cams
    local = Path(local)
    local.parent.mkdir(parents=True, exist_ok=True)
    head = "# 이 PC 에서 다시 계산한 카메라 보정 (Issue #129). 레포에 안 올라감. 팀 값은 config/\n"
    local.write_text(head + yaml.safe_dump(data, allow_unicode=True, sort_keys=False), "utf-8")
    return local


def reset_local(slot: str, local: Path = LOCAL_PATH) -> bool:
    """이 PC 값 지우기 → 팀 값으로 돌아감. 지운 것이 있으면 True."""
    data = _read(local)
    cams = data.get("cameras") or {}
    if CAM_KEY.get(slot) not in cams:
        return False
    cams.pop(CAM_KEY[slot])
    data["cameras"] = cams
    Path(local).write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), "utf-8")
    return True


# ---------------- 카메라에서 읽기 (한방 화면이 부름) ----------------
def detect(rgb: np.ndarray, dictionary: str = "DICT_4X4_50") -> dict[int, np.ndarray]:
    """화면 한 장에서 ArUco 마커 {번호: 모서리 픽셀 (4,2)}."""
    import cv2

    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    det = cv2.aruco.ArucoDetector(
        cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, dictionary)),
        cv2.aruco.DetectorParameters(),
    )
    corners, ids, _ = det.detectMarkers(gray)
    if ids is None:
        return {}
    return {int(i): c.reshape(4, 2) for i, c in zip(ids.ravel(), corners, strict=True)}


def overlay(rgb: np.ndarray, detected: dict, cfg: dict, slot: str) -> np.ndarray:
    """화면 위 표시: 찾은 마커 = 초록 테두리 + 번호, 보정이 기대하는 코너 마커 자리 = 빨간 +.

    초록과 빨강이 겹치면 보정이 맞고, 떨어져 있으면 카메라가 밀린 것."""
    import cv2

    img = np.ascontiguousarray(rgb).copy()
    font = cv2.FONT_HERSHEY_SIMPLEX
    for i, c in detected.items():
        p = np.asarray(c, float).reshape(4, 2).astype(np.int32)
        cv2.polylines(img, [p], True, (0, 220, 0), 2)
        cv2.putText(img, str(i), (int(p[0][0]), int(p[0][1]) - 6), font, 0.7, (0, 220, 0), 2)
    cam = cfg.get("cameras", {}).get(CAM_KEY.get(slot, ""))
    if cam and "H" in cam:
        inv = np.linalg.inv(np.asarray(cam["H"], float))  # mm → 픽셀
        for i, mm in _centers(cfg.get("markers") or DEFAULT_MARKERS).items():
            u, v = apply_h(inv, [mm])[0]
            if -50 < u < img.shape[1] + 50 and -50 < v < img.shape[0] + 50:
                cv2.drawMarker(img, (int(u), int(v)), (255, 40, 40), cv2.MARKER_CROSS, 26, 3)
                cv2.putText(img, str(i), (int(u) + 8, int(v) + 22), font, 0.6, (255, 40, 40), 2)
    return img


def grab(read_frame, frames: int = 10, timeout_s: float = 3.0) -> dict[int, np.ndarray]:
    """read_frame() → rgb 를 여러 번 읽어 마커 검출을 평균 (떨림 줄이기)."""
    dets, t0 = [], time.time()
    while len(dets) < frames and time.time() - t0 < timeout_s:
        rgb = read_frame()
        if rgb is not None:
            dets.append(detect(rgb))
        time.sleep(0.03)
    return average(dets)
