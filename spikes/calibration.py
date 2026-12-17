"""카메라 픽셀 → 작업대 좌표(mm) 보정과 오차 측정 — Issue #5.

작업대 좌표계 `table` (D-16, 이 Issue 에서 확정):
- 원점 = 사용자가 볼 때 매트 왼쪽 아래 인쇄 눈금 (0, 0) = 2번 마커 바깥 모서리 (12/03 회의 · PR #168.
  12/02 에는 0번 쪽 모서리였음 → spikes/table_frame_1203.py 로 180° 돌려 옮김). 마커는 검은 모서리를
  격자 모서리에 맞춰 안쪽에 붙인다 (markers --grid)
- x = 사용자가 볼 때 오른쪽 (3번 마커 쪽), y = 로봇 쪽 (1번 마커 쪽), z = 위 (매트 표면 0). 0번 쪽이 (+, +)
- 매트 60 × 45cm, 네 모서리에 ArUco 마커 0~3번 (DICT_4X4_50, 한 변 80mm, 12/16 전에는 50mm)

마커 4개 × 모서리 4점 = 16점으로 호모그래피(평면 → 평면 변환)를 맞춘다. 마커를 어느 방향으로
붙였든 모서리 짝은 자동으로 맞춘다. 맞춘 점에서 잰 오차는 거의 0이 되므로, 마커 하나를 빼고
맞춘 뒤 뺀 마커로 잰 오차(holdout)를 같이 남긴다. 실제 검증은 `check` 로 10곳 이상 잰다.

쓰기 (저장소 맨 위 폴더에서, 시스템 Python: opencv-python · Pillow · PyYAML):
    python spikes/calibration.py markers              # 인쇄할 마커 PDF (logs/calibration/)
    python spikes/calibration.py calibrate --cam 0    # 0 = 정면, 1 = 측면. 보정값 저장
    python spikes/calibration.py check --cam 0        # 클릭 → 자로 잰 값 입력 → 오차 표
    python spikes/calibration.py verify               # 검증 종이로 자동 오차 측정
    python spikes/calibration.py health               # 보정이 아직 맞는지 (틀어지면 경고)
    (카메라 대신 사진으로: --image 사진.png)

계산 부분(fit_* · pixel_to_table · 저장)은 numpy 만 써서 테스트에서 OpenCV 없이 돈다.
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config" / "camera_calibration.yaml"
LOG_DIR = ROOT / "logs" / "calibration"

CAM_KEYS = {0: "front", 1: "side"}
CAM_LABELS = {0: "정면", 1: "측면"}
MARKER_PLACES = {  # 사용자 자리에서 본 위치 (12/03)
    0: "로봇 쪽 오른쪽",
    1: "로봇 쪽 왼쪽",
    2: "사용자 쪽 왼쪽 (원점)",
    3: "사용자 쪽 오른쪽",
}

# 마커 중심 위치 (mm, 격자 모서리 원점). 격자 580 x 420 의 네 모서리에서 안쪽 40mm (grid_marker_centers).
# 12/16 마커 한 변 50 → 80mm (측면 카메라에서 작게 보여서).
# 격자를 자로 재서 다르면 config 값을 고친다.
DEFAULT_MARKERS = {
    "dictionary": "DICT_4X4_50",
    "size_mm": 80.0,
    "centers_mm": {0: [540.0, 380.0], 1: [40.0, 380.0], 2: [40.0, 40.0], 3: [540.0, 40.0]},
}
GO_MEAN_MM = 10.0  # Issue #5 GO 기준: 평균 오차 10mm 이하
# 보정 틀어짐 경고: 코너 마커 중심이 저장된 보정으로 정답에서 이만큼 넘게 벗어나면 경고.
# 다시 보정한 직후 코너 마커 차이는 약 1~3mm (11/30 측정) → 5mm 면 떨림에는 안 울리고
# 카메라를 건드린 것(11/30 실제 15~40mm)은 잡는다.
DRIFT_WARN_MM = 5.0

HEADER = """\
# 카메라 → 작업대 좌표(table, mm) 보정값 — Issue #5. spikes/calibration.py calibrate 가 쓴다.
# 좌표계 (D-16 12/03): 원점 = 사용자가 볼 때 매트 왼쪽 아래 눈금 (0, 0) = 2번 마커 바깥 모서리,
#   x = 사용자가 볼 때 오른쪽, y = 로봇 쪽, z = 위 (매트 표면 0). 0번 쪽이 (580, 420). 격자 580 x 420mm.
# 마커는 검은 사각형 바깥 모서리를 격자 네 모서리에 맞춰 붙인다 (markers --grid 인쇄) → 중심 = 모서리에서 안쪽 40mm.
# 12/16 마커 한 변 50 → 80mm (측면 카메라에서 작게 보여서). 아래 H 는 픽셀 → mm 라 마커 크기와 상관없이 그대로 맞다.
# 격자를 자로 재서 다르면 markers.centers_mm 를 고친다 (고치면 다시 calibrate).
# cameras.<front|side>.H : 픽셀 (u, v, 1) → 작업대 (x, y, 1) 호모그래피. 카메라를 옮기면 다시 보정.
"""


# ---------------- 계산 (numpy 만) ----------------
def _normalizer(p: np.ndarray) -> np.ndarray:
    m = p.mean(axis=0)
    d = np.linalg.norm(p - m, axis=1).mean()
    s = np.sqrt(2) / d if d > 0 else 1.0
    return np.array([[s, 0, -s * m[0]], [0, s, -s * m[1]], [0, 0, 1]])


def fit_homography(src, dst) -> np.ndarray:
    """src (N,2) → dst (N,2) 호모그래피 (정규화한 DLT, 최소제곱). N ≥ 4."""
    src, dst = np.asarray(src, float).reshape(-1, 2), np.asarray(dst, float).reshape(-1, 2)
    if len(src) < 4:
        raise ValueError("점이 4개 이상 필요합니다")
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
    """점 (N,2) 에 호모그래피를 적용."""
    p = np.asarray(pts, float).reshape(-1, 2)
    q = np.c_[p, np.ones(len(p))] @ np.asarray(h, float).T
    return q[:, :2] / q[:, 2:3]


def _fit_affine(src, dst) -> np.ndarray:
    """점 3개일 때 쓰는 아핀 변환 (3x3 모양)."""
    src, dst = np.asarray(src, float), np.asarray(dst, float)
    a, *_ = np.linalg.lstsq(np.c_[src, np.ones(len(src))], dst, rcond=None)
    return np.vstack([a.T, [0, 0, 1]])


def ideal_corners(center, size_mm: float) -> np.ndarray:
    """마커 네 모서리의 작업대 좌표 (돌아가는 순서)."""
    cx, cy = center
    h = size_mm / 2
    return np.array([[cx - h, cy - h], [cx + h, cy - h], [cx + h, cy + h], [cx - h, cy + h]])


def _match_corners(px_corners: np.ndarray, rough_mm: np.ndarray, ideal: np.ndarray) -> np.ndarray:
    """검출한 모서리 4점에 맞는 작업대 모서리 순서를 고른다 (회전 4 × 뒤집기 2 중 가장 가까운 것)."""
    best, best_cost = ideal, np.inf
    for order in (ideal, ideal[::-1]):
        for k in range(4):
            cand = np.roll(order, k, axis=0)
            cost = np.linalg.norm(rough_mm - cand, axis=1).sum()
            if cost < best_cost:
                best, best_cost = cand, cost
    return best


def marker_points(
    detected: dict[int, np.ndarray], markers: dict
) -> tuple[np.ndarray, np.ndarray, list]:
    """검출 {번호: 모서리 픽셀 (4,2)} → (픽셀 (N,2), 작업대 mm (N,2), 점마다 마커 번호)."""
    centers = {int(k): v for k, v in markers["centers_mm"].items()}
    used = sorted(i for i in detected if i in centers)
    if len(used) < 3:
        raise ValueError(f"마커가 3개 이상 보여야 합니다 (보인 마커: {sorted(detected)})")
    px_c = np.array([np.asarray(detected[i]).mean(axis=0) for i in used])
    mm_c = np.array([centers[i] for i in used])
    rough = fit_homography(px_c, mm_c) if len(used) >= 4 else _fit_affine(px_c, mm_c)
    px, mm, ids = [], [], []
    for i in used:
        c = np.asarray(detected[i], float).reshape(4, 2)
        mm.append(
            _match_corners(c, apply_h(rough, c), ideal_corners(centers[i], markers["size_mm"]))
        )
        px.append(c)
        ids += [i] * 4
    return np.vstack(px), np.vstack(mm), ids


def fit_from_markers(detected: dict[int, np.ndarray], markers: dict) -> dict:
    """마커 모서리로 보정. 결과: H, 맞춘 점 오차, 마커 하나씩 빼고 잰 오차(holdout)."""
    px, mm, ids = marker_points(detected, markers)
    h = fit_homography(px, mm)
    err = np.linalg.norm(apply_h(h, px) - mm, axis=1)
    used = sorted(set(ids))
    holdout = []
    if len(used) >= 4:  # 남은 마커 3개(12점)로 맞추고 뺀 마커 4점으로 잰다
        ids_a = np.array(ids)
        for i in used:
            keep = ids_a != i
            h_i = fit_homography(px[keep], mm[keep])
            holdout += list(np.linalg.norm(apply_h(h_i, px[~keep]) - mm[~keep], axis=1))
    res = {
        "H": np.round(h, 10).tolist(),
        "markers_used": used,
        "points": len(px),
        "fit_err_mean_mm": round(float(err.mean()), 2),
        "fit_err_max_mm": round(float(err.max()), 2),
    }
    if holdout:
        res["holdout_err_mean_mm"] = round(float(np.mean(holdout)), 2)
        res["holdout_err_max_mm"] = round(float(np.max(holdout)), 2)
    return res


def error_summary(measured_mm, true_mm) -> dict:
    """검증점 오차 (mm): 개수 · 평균 · 최대 · GO 여부."""
    e = np.linalg.norm(np.asarray(measured_mm, float) - np.asarray(true_mm, float), axis=1)
    return {
        "n": len(e),
        "mean_mm": round(float(e.mean()), 2),
        "max_mm": round(float(e.max()), 2),
        "go": bool(e.mean() <= GO_MEAN_MM),
    }


# ---------------- 검증 종이 (붙이기만 하면 자동으로 재기) ----------------
# 종이 한 장 = 마커 6개 (한 변 50mm). 번호 10~15 가 1번 종이, 20~25 가 2번 종이.
# 종이 안 마커 중심 위치(mm)는 인쇄로 정확히 정해지므로, 카메라가 잰 위치와 비교하면 오차가 나온다.
# 종이를 어디에 붙였는지는 모르므로 회전 · 이동만 맞춘 뒤(rigid) 남는 차이를 오차로 본다.
VERIFY_SHEETS = (10, 20)
VERIFY_LAYOUT = {0: (0.0, 0.0), 1: (110.0, 0.0), 2: (0.0, 100.0), 3: (110.0, 100.0), 4: (0.0, 200.0), 5: (110.0, 200.0)}  # fmt: skip


def verify_layout() -> dict[int, tuple[float, float]]:
    """{마커 번호: 종이 안 중심 (mm)} — 모든 검증 종이."""
    return {s + k: xy for s in VERIFY_SHEETS for k, xy in VERIFY_LAYOUT.items()}


def marker_center(corners) -> np.ndarray:
    """마커 중심 픽셀 = 두 대각선의 교점 (원근이 있어도 정확, 모서리 평균보다 낫다)."""
    p = np.asarray(corners, float).reshape(4, 2)
    d1, d2 = p[2] - p[0], p[3] - p[1]
    a = np.array([d1, -d2]).T
    t = np.linalg.solve(a, p[1] - p[0])[0]
    return p[0] + t * d1


def fit_rigid(src, dst) -> tuple[np.ndarray, np.ndarray]:
    """src → dst 회전 · 이동만 (크기는 그대로). 종이를 뒤집어 본 경우도 허용. (R 2x2, t)."""
    src, dst = np.asarray(src, float), np.asarray(dst, float)
    ms, md = src.mean(axis=0), dst.mean(axis=0)
    u, _, vt = np.linalg.svd((src - ms).T @ (dst - md))
    r = (u @ vt).T
    return r, md - r @ ms


def sheet_errors(table_mm: dict[int, np.ndarray]) -> list[dict]:
    """검증 종이마다: 카메라가 잰 작업대 좌표 ↔ 인쇄된 종이 좌표 (회전 · 이동 맞춘 뒤) 오차.

    마커가 3개 이상 보인 종이만 계산한다."""
    layout = verify_layout()
    out = []
    for s in VERIFY_SHEETS:
        ids = sorted(i for i in table_mm if s <= i < s + len(VERIFY_LAYOUT))
        if len(ids) < 3:
            continue
        src = np.array([layout[i] for i in ids])
        dst = np.array([table_mm[i] for i in ids])
        r, t = fit_rigid(src, dst)
        pred = src @ r.T + t
        for i, p, q in zip(ids, pred, dst, strict=True):
            out.append({"sheet": s, "id": i, "true_x": p[0], "true_y": p[1], "x": q[0], "y": q[1]})
    return out


def drift_check(detected: dict, h, markers: dict, warn_mm: float = DRIFT_WARN_MM) -> dict:
    """저장된 보정이 아직 맞는지: 보이는 코너 마커 중심을 보정으로 바꿔 정답 위치와 비교.

    status: "ok" (모두 warn_mm 이하) · "warn" (하나라도 넘음 = 카메라나 매트가 움직였음)
            · "unknown" (코너 마커가 2개 미만으로 보임, 팔·손에 가려졌을 수 있음 → 판단 안 함)"""
    centers = {int(k): v for k, v in markers["centers_mm"].items()}
    seen = sorted(i for i in centers if i in detected)
    errs = {}
    for i in seen:
        p = apply_h(h, [marker_center(detected[i])])[0]
        errs[i] = round(float(np.linalg.norm(p - np.asarray(centers[i], float))), 1)
    out = {"seen": seen, "missing": sorted(set(centers) - set(seen)), "err_mm": errs}
    if len(seen) < 2:
        return {**out, "status": "unknown", "mean_mm": None, "max_mm": None}
    vals = list(errs.values())
    out.update(mean_mm=round(float(np.mean(vals)), 1), max_mm=round(float(np.max(vals)), 1))
    out["status"] = "ok" if out["max_mm"] <= warn_mm else "warn"
    return out


# ---------------- 보정값 파일 ----------------
def load_config(path: Path = CONFIG_PATH) -> dict:
    import yaml

    if not path.exists():
        return {"markers": DEFAULT_MARKERS, "cameras": {}}
    cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    cfg.setdefault("markers", DEFAULT_MARKERS)
    cfg["cameras"] = cfg.get("cameras") or {}
    return cfg


def save_camera(
    index: int, result: dict, path: Path = CONFIG_PATH, extra: dict | None = None
) -> Path:
    """한 카메라 보정값을 저장 (다른 카메라 값은 그대로 둔다)."""
    import yaml

    cfg = load_config(path)
    cfg["cameras"][CAM_KEYS.get(index, f"cam{index}")] = {
        "index": index,
        "label": CAM_LABELS.get(index, ""),
        "date": time.strftime("%Y-%m-%d %H:%M"),
        **(extra or {}),
        **result,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    body = yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False, default_flow_style=None)
    path.write_text(HEADER + body, encoding="utf-8")
    return path


def camera_h(index: int, cfg: dict | None = None) -> np.ndarray:
    cfg = cfg if cfg is not None else load_config()
    cam = cfg["cameras"].get(CAM_KEYS.get(index, f"cam{index}"))
    if not cam:
        raise LookupError(
            f"{CAM_LABELS.get(index, index)} 카메라 보정값이 없습니다 (calibrate 먼저)"
        )
    return np.asarray(cam["H"], float)


def pixel_to_table(
    u: float, v: float, cam: int = 0, cfg: dict | None = None
) -> tuple[float, float, float]:
    """픽셀 → 작업대 (x, y, z) mm (interfaces.md Vision 함수). 매트 표면의 점 (z = 0)."""
    x, y = apply_h(camera_h(cam, cfg), [[u, v]])[0]
    return float(x), float(y), 0.0


# ---------------- 카메라 · 화면 (OpenCV) ----------------
def _cv2():
    import cv2

    return cv2


# 마커 검출 설정 (12/16, 80mm 마커 40장씩 잼). 기본값이면 반사로 흐린 정면 0번 29/40, 멀어서 작고
# 납작한 측면 2번 19/40 → 둘 다 바꾸면 정면 · 측면 4개 모두 40/40, 다른 번호를 잘못 잡은 것 0.
# 창 크게: 흑백을 나누는 창 최대 23 → 53 (대비 낮은 마커).
# 셀 8: 칸 하나를 읽는 픽셀 4 → 8 (작은 마커).
# 모서리 위치는 SUBPIX 그대로라 보정 정확도는 같다. app/vision/table_calib.py 와 같은 값.
ARUCO_WIN_MAX = 53
ARUCO_WIN_STEP = 4
ARUCO_PX_PER_CELL = 8


def detect_markers(rgb: np.ndarray, dictionary: str = "DICT_4X4_50") -> dict[int, np.ndarray]:
    """{마커 번호: 모서리 픽셀 (4,2)}. 모서리는 서브픽셀로 다듬는다."""
    cv2 = _cv2()
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    params = cv2.aruco.DetectorParameters()
    params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
    params.adaptiveThreshWinSizeMax = ARUCO_WIN_MAX
    params.adaptiveThreshWinSizeStep = ARUCO_WIN_STEP
    params.perspectiveRemovePixelPerCell = ARUCO_PX_PER_CELL
    det = cv2.aruco.ArucoDetector(
        cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, dictionary)), params
    )
    corners, ids, _ = det.detectMarkers(gray)
    if ids is None:
        return {}
    return {int(i): c.reshape(4, 2) for i, c in zip(ids.flatten(), corners, strict=True)}


class Source:
    """HP60C(bridge 공유 메모리) 또는 사진 한 장. read() → RGB."""

    def __init__(self, cam: int, image: str | None):
        self.cam, self.image, self.dev = cam, image, None
        if image:
            bgr = _cv2().imread(image)
            if bgr is None:
                sys.exit(f"사진을 열 수 없습니다: {image}")
            self.still = bgr[:, :, ::-1].copy()
            return
        sys.path.insert(0, str(ROOT))
        from app.hw.camera import HP60CCamera

        self.dev = HP60CCamera(cam)
        if self.dev.open() != "연결됨":
            sys.exit(self.dev.error)

    def read(self) -> np.ndarray | None:
        if self.image:
            return self.still.copy()
        rgb, _ = self.dev.read()
        return rgb

    def close(self) -> None:
        if self.dev is not None:
            self.dev.close()


def draw_overlay(bgr: np.ndarray, h: np.ndarray, step_mm: float = 50.0) -> np.ndarray:
    """보정이 맞는지 눈으로 보도록 작업대 격자(50mm)와 축(x 빨강, y 초록)을 그린다."""
    cv2 = _cv2()
    out = bgr.copy()
    inv = np.linalg.inv(h)
    xs, ys = np.arange(-50, 651, step_mm), np.arange(-50, 501, step_mm)
    for x in xs:
        p = apply_h(inv, [[x, ys[0]], [x, ys[-1]]]).astype(int)
        cv2.line(out, tuple(p[0]), tuple(p[1]), (200, 200, 200), 1, cv2.LINE_AA)
    for y in ys:
        p = apply_h(inv, [[xs[0], y], [xs[-1], y]]).astype(int)
        cv2.line(out, tuple(p[0]), tuple(p[1]), (200, 200, 200), 1, cv2.LINE_AA)
    o, ax, ay = apply_h(inv, [[0, 0], [100, 0], [0, 100]]).astype(int)
    cv2.arrowedLine(out, tuple(o), tuple(ax), (0, 0, 255), 2, cv2.LINE_AA, tipLength=0.2)
    cv2.arrowedLine(out, tuple(o), tuple(ay), (0, 200, 0), 2, cv2.LINE_AA, tipLength=0.2)
    cv2.putText(out, "x", tuple(ax + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)
    cv2.putText(out, "y", tuple(ay + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 200, 0), 2)
    return out


def average_detections(src: Source, dictionary: str, frames: int) -> tuple[dict, np.ndarray]:
    """여러 프레임에서 검출한 모서리를 평균 (떨림을 줄임). 마지막 화면도 돌려준다."""
    acc: dict[int, list] = {}
    rgb = None
    for _ in range(frames * 3):
        cur = src.read()
        if cur is None:
            time.sleep(0.03)
            continue
        rgb = cur
        for i, c in detect_markers(cur, dictionary).items():
            acc.setdefault(i, []).append(c)
        if acc and min(len(v) for v in acc.values()) >= frames:
            break
        if src.image:
            break
        time.sleep(0.03)
    if rgb is None:
        sys.exit("카메라 화면이 오지 않습니다")
    return {i: np.mean(v, axis=0) for i, v in acc.items()}, rgb


# ---------------- 명령 ----------------
def _verify_pages():
    """검증 종이 A4 두 장 (번호 10~15, 20~25). 자르지 않고 통째로 붙인다."""
    from PIL import Image, ImageDraw, ImageFont

    cv2 = _cv2()
    dic = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, DEFAULT_MARKERS["dictionary"]))
    px_mm, side = 10, 500
    font_path = Path("C:/Windows/Fonts/malgun.ttf")
    font = (
        ImageFont.truetype(str(font_path), 30) if font_path.exists() else ImageFont.load_default()
    )
    ox, oy = 50, 45  # 종이 좌표 (0,0) = 첫 마커 중심이 A4 에서 (50mm, 45mm)
    pages = []
    for s in VERIFY_SHEETS:
        page = Image.new("L", (210 * px_mm, 297 * px_mm), 255)
        draw = ImageDraw.Draw(page)
        for k, (x, y) in VERIFY_LAYOUT.items():
            img = cv2.aruco.generateImageMarker(dic, s + k, side)
            page.paste(
                Image.fromarray(img),
                (int((ox + x) * px_mm) - side // 2, int((oy + y) * px_mm) - side // 2),
            )
            draw.text(
                (int((ox + x) * px_mm) - side // 2, int((oy + y + 27) * px_mm)),
                str(s + k),
                font=font,
                fill=0,
            )
        draw.text(
            (20 * px_mm, 278 * px_mm),
            f"검증 종이 {s // 10}번 (마커 {s}~{s + 5}) · 실제 크기 인쇄 · 자르지 말고 매트 위 아무 데나 평평하게",
            font=font,
            fill=0,
        )
        pages.append(page)
    return pages


# ---------------- 격자 모서리 원점용 마커 (12/02, 원점은 12/03 에 2번 쪽으로) ----------------
# 원점 = 2번 마커 바깥 모서리 (사용자가 볼 때 왼쪽 아래). 격자선은 매트 실제 가장자리에서
# 긴 변(로봇 쪽 · 사용자 쪽) 15mm, 짧은 변(왼쪽 · 오른쪽) 10mm 안쪽에 있다.
# 종이의 실선 두 변을 매트 실제 가장자리에 맞추면 마커 검은 사각형의 바깥 모서리가 격자 모서리에 온다.
EDGE_LONG_MM = 15.0  # 긴 변 가장자리 → 격자선
EDGE_SHORT_MM = 10.0  # 짧은 변 가장자리 → 격자선
GRID_W_MM = 600.0 - 2 * EDGE_SHORT_MM  # 격자 가로 (x, 긴 변 방향) 580 (자로 재면 고친다)
GRID_H_MM = 450.0 - 2 * EDGE_LONG_MM  # 격자 세로 (y, 짧은 변 방향) 420


def grid_marker_centers(
    w: float = GRID_W_MM, h: float = GRID_H_MM, size: float = DEFAULT_MARKERS["size_mm"]
) -> dict[int, list[float]]:
    """마커 검은 사각형 모서리를 격자 네 모서리에 맞춰 안쪽에 붙였을 때 마커 중심 (mm, 12/03 기준)."""
    s = size / 2
    return {0: [w - s, h - s], 1: [s, h - s], 2: [s, s], 3: [w - s, s]}


def _grid_page():
    """A4 두 장에 격자 모서리용 마커 조각 4개 (한 장에 2개). 조각마다 실선 두 변 = 매트 가장자리에
    맞추는 변. 12/16 마커 80mm 부터 조각 (105 x 117mm) 4개가 한 장에 안 들어가 두 장이다."""
    from PIL import Image, ImageDraw, ImageFont

    cv2 = _cv2()
    mk = DEFAULT_MARKERS
    dic = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, mk["dictionary"]))
    px = 10  # 1mm = 10픽셀 (254 dpi)
    size = mk["size_mm"]
    inner, label_h = 15.0, 22.0  # 안쪽 흰 여백 · 글씨 칸
    pw = EDGE_SHORT_MM + size + inner  # 조각 가로 105 (80mm 마커)
    ph = EDGE_LONG_MM + size + label_h  # 조각 세로 117
    font_path = Path("C:/Windows/Fonts/malgun.ttf")
    has_font = font_path.exists()

    def f(n):
        return ImageFont.truetype(str(font_path), n) if has_font else ImageFont.load_default()

    centers = grid_marker_centers(size=size)
    # 종이 한 장에 위아래로 2개: 1장 = 사용자 쪽 (3 · 2번), 2장 = 로봇 쪽 (0 · 1번).
    # 조각 모양은 12/02 와 같다 (실물 그대로). left = 종이에서 왼쪽 = 사용자가 볼 때 오른쪽
    pages = []
    for pair in ((3, 2), (0, 1)):
        page = Image.new("L", (210 * px, 297 * px), 255)
        draw = ImageDraw.Draw(page)
        spots = {pair[0]: (20, 12), pair[1]: (20, 12 + ph + 6)}
        _grid_pieces(page, draw, dic, px, size, pw, ph, label_h, spots, centers, f)
        _grid_notes(draw, px, size, f, top=12 + 2 * ph + 16)
        pages.append(page)
    return pages


def _grid_pieces(page, draw, dic, px, size, pw, ph, label_h, spots, centers, f) -> None:
    """격자 모서리용 조각을 spots {번호: 조각 왼쪽 위 (mm)} 자리에 그린다."""
    from PIL import Image

    cv2 = _cv2()
    side = int(size * px)
    for n, (ox, oy) in spots.items():
        left, robot = n in (0, 3), n in (0, 1)
        # 마커 왼쪽 위 (조각 안 mm): 가장자리 쪽 여백 = 짧은 변 15 · 긴 변 10
        mx = EDGE_SHORT_MM if left else pw - EDGE_SHORT_MM - size
        my = ph - EDGE_LONG_MM - size if robot else EDGE_LONG_MM
        page.paste(
            Image.fromarray(cv2.aruco.generateImageMarker(dic, n, side)),
            (int((ox + mx) * px), int((oy + my) * px)),
        )
        x0, y0, x1, y1 = (int(v * px) for v in (ox, oy, ox + pw, oy + ph))
        edges = {
            "left": ((x0, y0), (x0, y1), left),
            "right": ((x1, y0), (x1, y1), not left),
            "top": ((x0, y0), (x1, y0), not robot),
            "bottom": ((x0, y1), (x1, y1), robot),
        }
        for a, b, flush in edges.values():
            if flush:  # 실선 = 매트 실제 가장자리에 맞추는 변 (정확히 이 선을 따라 자름)
                draw.line([a, b], fill=0, width=3)
            else:  # 점선 = 대충 잘라도 되는 변
                n_seg = int(max(abs(b[0] - a[0]), abs(b[1] - a[1])) // 40)
                for k in range(n_seg + 1):
                    t0, t1 = k * 40, k * 40 + 20
                    if a[0] == b[0]:
                        draw.line(
                            [(a[0], a[1] + t0), (a[0], min(a[1] + t1, b[1]))], fill=0, width=2
                        )
                    else:
                        draw.line(
                            [(a[0] + t0, a[1]), (min(a[0] + t1, b[0]), a[1])], fill=0, width=2
                        )
        # 글씨는 가장자리 반대쪽 안쪽 칸 (마커와 5mm 이상 띄움)
        ty = oy + (3 if robot else ph - label_h + 4)
        cx, cy = centers[n]
        side_txt = "아래" if robot else "위"
        lr_txt = "왼쪽" if left else "오른쪽"
        draw.text(((ox + 3) * px, ty * px), f"{n}번 · {MARKER_PLACES[n]}", font=f(30), fill=0)
        draw.text(
            ((ox + 3) * px, (ty + 5.5) * px),
            f"{side_txt} 실선 = 긴 변 ({EDGE_LONG_MM / 10:g}cm) · "
            f"{lr_txt} 실선 = 짧은 변 ({EDGE_SHORT_MM / 10:g}cm)",
            font=f(22),
            fill=0,
        )
        draw.text(
            ((ox + 3) * px, (ty + 10) * px),
            f"마커 중심 = ({cx:g}, {cy:g}) mm",
            font=f(22),
            fill=0,
        )


def _grid_notes(draw, px, size, f, top: float) -> None:
    """조각 아래 100mm 눈금 + 붙이는 법 (top = 눈금 높이 mm)."""
    y = int(top * px)
    draw.line([(55 * px, y), (155 * px, y)], fill=0, width=4)
    for x in (55, 155):
        draw.line([(x * px, y - 30), (x * px, y + 30)], fill=0, width=4)
    notes = [
        "인쇄 후 이 선이 100mm 인지 자로 확인 (아니면 '실제 크기 100%'로 다시 인쇄)",
        "실선은 선을 따라 정확히, 점선은 대충 자른다. 실선 두 변을 매트 실제 가장자리에 딱 붙인다",
        "→ 마커 바깥 모서리 = 격자선 교차점. 2번 모서리 = 원점 (0,0), 0번 쪽 = (580, 420)",
        f"격자 {GRID_W_MM:g} × {GRID_H_MM:g} mm 기준 · ArUco DICT_4X4_50 · 한 변 {size:g}mm",
    ]
    for k, t in enumerate(notes):
        draw.text((20 * px, y + 40 + k * 44), t, font=f(26), fill=0)


def cmd_markers(args) -> None:
    """A4 한 장에 마커 0~3번 (한 변 50mm) + 100mm 눈금. 254 dpi = 1mm 당 10픽셀.

    --verify: 검증 종이 두 장 (verify 명령용). --grid: 격자 모서리 원점용 조각 4개 (두 장)."""
    from PIL import Image, ImageDraw, ImageFont

    if args.grid:
        pages = _grid_page()
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        out = LOG_DIR / "aruco_grid_markers_A4x2.pdf"
        pages[0].save(out, resolution=254.0, save_all=True, append_images=pages[1:])
        print(f"저장: {out} ({len(pages)}장)")
        print("인쇄할 때 배율은 '실제 크기(100%)'.")
        print("붙인 뒤 config/camera_calibration.yaml markers.centers_mm 를 바꾼다:")
        for n, c in grid_marker_centers().items():
            print(f"    {n}: {c}")
        return
    if args.verify:
        pages = _verify_pages()
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        out = LOG_DIR / "aruco_verify_A4x2.pdf"
        pages[0].save(out, resolution=254.0, save_all=True, append_images=pages[1:])
        print(f"저장: {out} (2장)")
        print("인쇄할 때 배율은 '실제 크기(100%)'. 자르지 말고 종이째 매트 위에 붙이면 됩니다.")
        return
    cv2 = _cv2()
    mk = DEFAULT_MARKERS
    dic = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, mk["dictionary"]))
    px_mm = 10
    page = Image.new("L", (210 * px_mm, 297 * px_mm), 255)
    draw = ImageDraw.Draw(page)
    font_path = Path("C:/Windows/Fonts/malgun.ttf")
    has_font = font_path.exists()
    font = ImageFont.truetype(str(font_path), 34) if has_font else ImageFont.load_default()
    small = ImageFont.truetype(str(font_path), 26) if has_font else ImageFont.load_default()
    side = int(mk["size_mm"] * px_mm)
    cut = 70 * px_mm  # 흰 여백 10mm 포함해 자르는 선
    for n, (cx, cy) in enumerate([(55, 70), (155, 70), (155, 170), (55, 170)]):
        img = cv2.aruco.generateImageMarker(dic, n, side)
        x0, y0 = cx * px_mm - side // 2, cy * px_mm - side // 2
        page.paste(Image.fromarray(img), (x0, y0))
        c0 = (cx * px_mm - cut // 2, cy * px_mm - cut // 2)
        for k in range(0, cut, 40):  # 점선 자르는 선
            draw.line([(c0[0] + k, c0[1]), (c0[0] + k + 20, c0[1])], fill=0, width=2)
            draw.line([(c0[0] + k, c0[1] + cut), (c0[0] + k + 20, c0[1] + cut)], fill=0, width=2)
            draw.line([(c0[0], c0[1] + k), (c0[0], c0[1] + k + 20)], fill=0, width=2)
            draw.line([(c0[0] + cut, c0[1] + k), (c0[0] + cut, c0[1] + k + 20)], fill=0, width=2)
        # 라벨은 자르는 선 안쪽 여백 맨 위 (자른 뒤에도 남게). 마커와 5mm 이상 띄움
        draw.text((c0[0] + 12, c0[1] + 8), f"{n}번 · {MARKER_PLACES[n]}", font=small, fill=0)
    y = 245 * px_mm
    draw.line([(55 * px_mm, y), (155 * px_mm, y)], fill=0, width=4)
    for x in (55, 155):
        draw.line([(x * px_mm, y - 30), (x * px_mm, y + 30)], fill=0, width=4)
    draw.text(
        (55 * px_mm, y + 40),
        "인쇄 후 이 선이 100mm 인지 자로 확인 (아니면 '실제 크기'로 다시 인쇄)",
        font=font,
        fill=0,
    )
    draw.text(
        (55 * px_mm, y + 90),
        "점선대로 잘라 매트 네 모서리에 맞춰 붙이기 · ArUco DICT_4X4_50 · 한 변 50mm",
        font=font,
        fill=0,
    )
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    out = LOG_DIR / "aruco_markers_A4.pdf"
    page.save(out, resolution=25.4 * px_mm)
    page.save(out.with_suffix(".png"), dpi=(25.4 * px_mm, 25.4 * px_mm))
    print(f"저장: {out}\n      {out.with_suffix('.png')}")
    print("인쇄할 때 배율은 '실제 크기(100%)'. 맞춤/축소 인쇄를 하면 마커 크기가 달라집니다.")


def cmd_calibrate(args) -> None:
    cv2 = _cv2()
    cfg = load_config()
    mk = cfg["markers"]
    src = Source(args.cam, args.image)
    try:
        det, rgb = average_detections(src, mk["dictionary"], args.frames)
    finally:
        src.close()
    name = CAM_LABELS.get(args.cam, args.cam)
    print(f"{name} 카메라: 보인 마커 {sorted(det) or '없음'}")
    try:
        res = fit_from_markers(det, mk)
    except ValueError as e:
        sys.exit(f"보정 실패: {e}")
    h, w = rgb.shape[:2]
    print(
        f"맞춘 점 {res['points']}개 오차 평균 {res['fit_err_mean_mm']}mm · 최대 {res['fit_err_max_mm']}mm"
    )
    if "holdout_err_mean_mm" in res:
        print(
            f"마커 하나씩 빼고 잰 오차 평균 {res['holdout_err_mean_mm']}mm · 최대 {res['holdout_err_max_mm']}mm"
        )
    bgr = draw_overlay(rgb[:, :, ::-1], np.asarray(res["H"]))
    for i, c in det.items():
        cv2.polylines(bgr, [c.astype(int)], True, (0, 255, 255), 2)
        cv2.putText(
            bgr,
            str(i),
            tuple(c.mean(axis=0).astype(int)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            (0, 255, 255),
            2,
        )
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    shot = (
        LOG_DIR / f"calib_{CAM_KEYS.get(args.cam, args.cam)}_{time.strftime('%Y%m%d_%H%M%S')}.png"
    )
    cv2.imwrite(str(shot), bgr)
    print(f"확인 그림: {shot}")
    if args.dry_run:
        print("--dry-run: 보정값은 저장하지 않음")
    else:
        path = save_camera(args.cam, res, extra={"image_size": [w, h]})
        print(f"보정값 저장: {path}")
    if not args.no_window:
        cv2.imshow(f"calibrate {name} (아무 키나 누르면 닫힘)", bgr)
        cv2.waitKey(0)
        cv2.destroyAllWindows()


def _ask_true_xy() -> tuple[float, float] | None:
    s = input("  자로 잰 실제 x,y (mm, 0번 마커 중심 기준. 빈칸 = 취소): ").strip()
    if not s:
        return None
    try:
        x, y = (float(t) for t in s.replace(" ", ",").split(",") if t)
    except ValueError:
        print("  형식: 120,250")
        return _ask_true_xy()
    return x, y


def cmd_check(args) -> None:
    """클릭한 점의 변환 좌표 ↔ 자로 잰 좌표 비교. q 로 끝내면 표 · CSV 저장."""
    cv2 = _cv2()
    cfg = load_config()
    h = camera_h(args.cam, cfg)
    name = CAM_LABELS.get(args.cam, args.cam)
    win = f"check {name} - click: point, q: finish"
    src = Source(args.cam, args.image)
    state = {"mouse": None, "click": None}

    def on_mouse(event, x, y, flags, param):
        state["mouse"] = (x, y)
        if event == cv2.EVENT_LBUTTONDOWN:
            state["click"] = (x, y)

    cv2.namedWindow(win)
    cv2.setMouseCallback(win, on_mouse)
    rows: list[dict] = []
    print(
        f"{name} 카메라 검증: 매트 위 점(스티커 등)을 클릭 → 터미널에 자로 잰 x,y 입력. 10곳 이상, 끝나면 q"
    )
    try:
        while True:
            rgb = src.read()
            if rgb is None:
                cv2.waitKey(30)
                continue
            bgr = draw_overlay(rgb[:, :, ::-1], h)
            for r in rows:
                cv2.circle(bgr, (int(r["u"]), int(r["v"])), 4, (255, 0, 255), -1)
            if state["mouse"]:
                u, v = state["mouse"]
                x, y = apply_h(h, [[u, v]])[0]
                cv2.putText(
                    bgr,
                    f"({x:.0f}, {y:.0f}) mm",
                    (u + 8, v - 8),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.5,
                    (0, 255, 255),
                    1,
                    cv2.LINE_AA,
                )
            cv2.putText(
                bgr,
                f"points {len(rows)}",
                (10, 20),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                (0, 255, 255),
                2,
            )
            cv2.imshow(win, bgr)
            key = cv2.waitKey(30) & 0xFF
            if key in (ord("q"), 27) or cv2.getWindowProperty(win, cv2.WND_PROP_VISIBLE) < 1:
                break
            if state["click"]:
                u, v = state["click"]
                state["click"] = None
                x, y = apply_h(h, [[u, v]])[0]
                print(f"[{len(rows) + 1}] 클릭 ({u}, {v}) → 변환 ({x:.1f}, {y:.1f}) mm")
                true = _ask_true_xy()
                if true:
                    err = float(np.hypot(x - true[0], y - true[1]))
                    rows.append(
                        {
                            "u": u,
                            "v": v,
                            "x": round(x, 1),
                            "y": round(y, 1),
                            "true_x": true[0],
                            "true_y": true[1],
                            "err_mm": round(err, 1),
                        }
                    )
                    print(f"  오차 {err:.1f} mm")
    finally:
        src.close()
        cv2.destroyAllWindows()
    if not rows:
        print("검증점이 없습니다")
        return
    s = error_summary([[r["x"], r["y"]] for r in rows], [[r["true_x"], r["true_y"]] for r in rows])
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    out = (
        LOG_DIR
        / f"validate_{CAM_KEYS.get(args.cam, args.cam)}_{time.strftime('%Y%m%d_%H%M%S')}.csv"
    )
    with out.open("w", newline="", encoding="utf-8") as f:
        wr = csv.DictWriter(f, fieldnames=list(rows[0]))
        wr.writeheader()
        wr.writerows(rows)
    print(
        f"\n{name} 검증점 {s['n']}개: 평균 {s['mean_mm']}mm · 최대 {s['max_mm']}mm → "
        f"{'GO' if s['go'] else 'NO-GO'} (기준 평균 {GO_MEAN_MM:.0f}mm 이하)"
    )
    print(f"저장: {out}")


def cmd_verify(args) -> None:
    """검증 종이 마커로 자동 오차 측정 (클릭 · 자 없이).

    1) 카메라마다: 인쇄된 마커 간격 ↔ 카메라가 잰 위치 (종이 회전 · 이동만 맞춤) 오차
    2) 두 카메라가 같은 마커를 작업대 어디로 보는지 차이 (정면 ↔ 측면)"""
    cv2 = _cv2()
    cfg = load_config()
    layout = verify_layout()
    cams = [int(c) for c in args.cams.split(",")]
    seen: dict[int, dict[int, np.ndarray]] = {}
    rows: list[dict] = []
    stamp = time.strftime("%Y%m%d_%H%M%S")
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    for cam in cams:
        name = CAM_LABELS.get(cam, cam)
        h = camera_h(cam, cfg)
        src = Source(cam, args.image if len(cams) == 1 else None)
        try:
            det, rgb = average_detections(src, cfg["markers"]["dictionary"], args.frames)
        finally:
            src.close()
        ids = sorted(i for i in det if i in layout)
        table = {i: apply_h(h, [marker_center(det[i])])[0] for i in ids}
        seen[cam] = table
        errs = sheet_errors(table)
        bgr = draw_overlay(rgb[:, :, ::-1], h)
        for i in ids:
            cv2.polylines(bgr, [det[i].astype(int)], True, (255, 0, 255), 2)
        cv2.imwrite(str(LOG_DIR / f"verify_{CAM_KEYS.get(cam, cam)}_{stamp}.png"), bgr)
        if not errs:
            print(f"{name}: 검증 마커가 종이마다 3개 이상 보이지 않음 (보인 번호 {ids})")
            continue
        s = error_summary(
            [[e["x"], e["y"]] for e in errs], [[e["true_x"], e["true_y"]] for e in errs]
        )
        print(f"{name}: 검증 마커 {s['n']}개 · 오차 평균 {s['mean_mm']}mm · 최대 {s['max_mm']}mm")
        for e in errs:
            err = float(np.hypot(e["x"] - e["true_x"], e["y"] - e["true_y"]))
            rows.append(
                {
                    "cam": name,
                    **{k: round(float(v), 1) for k, v in e.items()},
                    "err_mm": round(err, 1),
                }
            )
    if len(cams) == 2:
        a, b = (seen.get(c, {}) for c in cams)
        both = sorted(set(a) & set(b))
        if both:
            d = [float(np.linalg.norm(a[i] - b[i])) for i in both]
            print(
                f"정면 ↔ 측면 같은 마커 위치 차이 ({len(both)}개): 평균 {np.mean(d):.1f}mm · 최대 {np.max(d):.1f}mm"
            )
            for i, di in zip(both, d, strict=True):
                rows.append({"cam": "정면↔측면", "id": i, "err_mm": round(di, 1)})
    if rows:
        out = LOG_DIR / f"verify_{stamp}.csv"
        keys = list(dict.fromkeys(k for r in rows for k in r))
        with out.open("w", newline="", encoding="utf-8") as f:
            wr = csv.DictWriter(f, fieldnames=keys)
            wr.writeheader()
            wr.writerows(rows)
        print(f"저장: {out}")


def _health_once(cams: list[int], cfg: dict, frames: int, warn_mm: float) -> bool:
    """카메라마다 drift_check 한 번. 경고가 없으면 True."""
    all_ok = True
    for cam in cams:
        name = CAM_LABELS.get(cam, cam)
        try:
            h = camera_h(cam, cfg)
        except LookupError as e:
            print(f"⚠ {e}")
            all_ok = False
            continue
        src = Source(cam, None)
        try:
            det, _ = average_detections(src, cfg["markers"]["dictionary"], frames)
        finally:
            src.close()
        r = drift_check(det, h, cfg["markers"], warn_mm)
        per = " ".join(f"{i}번 {e}" for i, e in r["err_mm"].items())
        hidden = f" · 안 보임 {r['missing']}" if r["missing"] else ""
        if r["status"] == "ok":
            print(f"✅ {name}: 보정 맞음 (코너 마커 최대 {r['max_mm']}mm · {per}{hidden})")
        elif r["status"] == "warn":
            all_ok = False
            print(
                f"⚠ {name}: 보정이 틀어졌어요. 코너 마커가 최대 {r['max_mm']}mm 벗어남 ({per}{hidden}). "
                f"카메라·매트가 움직였는지 보고 다시 보정하세요:"
                f" python spikes/calibration.py calibrate --cam {cam}"
            )
        else:
            all_ok = False
            print(f"❔ {name}: 코너 마커가 2개 미만으로 보여 판단 못함 (보인 번호 {r['seen']})")
    return all_ok


def cmd_health(args) -> None:
    """저장된 보정이 아직 맞는지 확인 (코너 마커 0~3번). 문제 있으면 종료 코드 1.

    --watch 초: 그 간격으로 계속 확인 (Ctrl+C 로 끝냄)."""
    cfg = load_config()
    cams = [int(c) for c in args.cams.split(",")]
    if not args.watch:
        sys.exit(0 if _health_once(cams, cfg, args.frames, args.warn_mm) else 1)
    try:
        while True:
            print(time.strftime("[%H:%M:%S]"))
            _health_once(cams, cfg, args.frames, args.warn_mm)
            time.sleep(args.watch)
    except KeyboardInterrupt:
        pass


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="카메라 → 작업대 좌표 보정 (#5)")
    sub = p.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("markers", help="인쇄할 마커 PDF 만들기")
    m.add_argument("--verify", action="store_true", help="검증 종이 (번호 10~15, 20~25)")
    m.add_argument("--grid", action="store_true", help="격자 모서리 원점용 마커 조각 4개")
    v = sub.add_parser("verify", help="검증 종이로 자동 오차 측정")
    v.add_argument("--cams", default="0,1", help="카메라 번호 (쉼표)")
    v.add_argument("--image", help="카메라 하나일 때 사진 파일")
    v.add_argument("--frames", type=int, default=30)
    hp = sub.add_parser("health", help="저장된 보정이 아직 맞는지 확인 (틀어지면 경고)")
    hp.add_argument("--cams", default="0,1", help="카메라 번호 (쉼표)")
    hp.add_argument("--frames", type=int, default=10, help="평균할 프레임 수")
    hp.add_argument("--warn-mm", type=float, default=DRIFT_WARN_MM, help="경고 기준 mm")
    hp.add_argument("--watch", type=float, default=0, help="이 간격(초)으로 계속 확인")
    for name in ("calibrate", "check"):
        s = sub.add_parser(name)
        s.add_argument("--cam", type=int, default=0, help="0 = 정면, 1 = 측면")
        s.add_argument("--image", help="카메라 대신 사진 파일")
        if name == "calibrate":
            s.add_argument("--frames", type=int, default=30, help="평균할 프레임 수")
            s.add_argument("--dry-run", action="store_true", help="보정값을 저장하지 않음")
            s.add_argument("--no-window", action="store_true", help="확인 창을 띄우지 않음")
    args = p.parse_args(argv)
    cmds = {"markers": cmd_markers, "calibrate": cmd_calibrate, "check": cmd_check}
    cmds["verify"] = cmd_verify
    cmds["health"] = cmd_health
    cmds[args.cmd](args)


if __name__ == "__main__":
    main()
