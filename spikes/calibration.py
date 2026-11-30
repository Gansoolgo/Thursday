"""카메라 픽셀 → 작업대 좌표(mm) 보정과 오차 측정 — Issue #5.

작업대 좌표계 `table` (D-16, 이 Issue 에서 확정):
- 원점 = 로봇 쪽 왼쪽 모서리 마커(0번) 중심. 로봇 뒤에서 사용자 쪽을 바라볼 때 왼쪽
- x = 로봇 쪽 긴 변을 따라 오른쪽 (1번 마커 쪽), y = 사용자 쪽 (3번 마커 쪽), z = 위 (매트 표면 0)
- 매트 60 × 45cm, 네 모서리에 ArUco 마커 0~3번 (DICT_4X4_50, 한 변 50mm)

마커 4개 × 모서리 4점 = 16점으로 호모그래피(평면 → 평면 변환)를 맞춘다. 마커를 어느 방향으로
붙였든 모서리 짝은 자동으로 맞춘다. 맞춘 점에서 잰 오차는 거의 0이 되므로, 마커 하나를 빼고
맞춘 뒤 뺀 마커로 잰 오차(holdout)를 같이 남긴다. 실제 검증은 `check` 로 10곳 이상 잰다.

쓰기 (저장소 맨 위 폴더에서, 시스템 Python: opencv-python · Pillow · PyYAML):
    python spikes/calibration.py markers              # 인쇄할 마커 PDF (logs/calibration/)
    python spikes/calibration.py calibrate --cam 0    # 0 = 정면, 1 = 측면. 보정값 저장
    python spikes/calibration.py check --cam 0        # 클릭 → 자로 잰 값 입력 → 오차 표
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
MARKER_PLACES = {
    0: "로봇 쪽 왼쪽 (원점)",
    1: "로봇 쪽 오른쪽",
    2: "사용자 쪽 오른쪽",
    3: "사용자 쪽 왼쪽",
}

# 마커 중심 위치 (mm, 0번 중심 기준). 마커 종이를 흰 여백 10mm 를 두고 잘라 매트 모서리에 맞춰
# 붙이면 중심은 모서리에서 35mm 안쪽 → 600-70, 450-70. 붙인 뒤 자로 재서 config 값을 고친다.
DEFAULT_MARKERS = {
    "dictionary": "DICT_4X4_50",
    "size_mm": 50.0,
    "centers_mm": {0: [0.0, 0.0], 1: [530.0, 0.0], 2: [530.0, 380.0], 3: [0.0, 380.0]},
}
GO_MEAN_MM = 10.0  # Issue #5 GO 기준: 평균 오차 10mm 이하

HEADER = """\
# 카메라 → 작업대 좌표(table, mm) 보정값 — Issue #5. spikes/calibration.py calibrate 가 쓴다.
# 좌표계 (D-16): 원점 = 로봇 쪽 왼쪽 모서리 ArUco 0번 마커 중심, x = 로봇 쪽 긴 변을 따라 오른쪽,
#   y = 사용자 쪽, z = 위 (매트 표면 0). 매트 60 x 45cm.
# markers.centers_mm 는 붙인 마커 중심을 자로 잰 값으로 고친다 (고치면 다시 calibrate).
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
    """픽셀 → 작업대 (x, y, z) mm (interfaces.md Vision 함수). 지금은 매트 평면이라 z = 0.

    높이가 있는 물건(블록 윗면 등)은 깊이 값으로 따로 보정해야 한다 (#5 다음 단계)."""
    x, y = apply_h(camera_h(cam, cfg), [[u, v]])[0]
    return float(x), float(y), 0.0


# ---------------- 카메라 · 화면 (OpenCV) ----------------
def _cv2():
    import cv2

    return cv2


def detect_markers(rgb: np.ndarray, dictionary: str = "DICT_4X4_50") -> dict[int, np.ndarray]:
    """{마커 번호: 모서리 픽셀 (4,2)}. 모서리는 서브픽셀로 다듬는다."""
    cv2 = _cv2()
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    params = cv2.aruco.DetectorParameters()
    params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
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
def cmd_markers(args) -> None:
    """A4 한 장에 마커 0~3번 (한 변 50mm) + 100mm 눈금. 254 dpi = 1mm 당 10픽셀."""
    from PIL import Image, ImageDraw, ImageFont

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


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="카메라 → 작업대 좌표 보정 (#5)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("markers", help="인쇄할 마커 PDF 만들기")
    for name in ("calibrate", "check"):
        s = sub.add_parser(name)
        s.add_argument("--cam", type=int, default=0, help="0 = 정면, 1 = 측면")
        s.add_argument("--image", help="카메라 대신 사진 파일")
        if name == "calibrate":
            s.add_argument("--frames", type=int, default=30, help="평균할 프레임 수")
            s.add_argument("--dry-run", action="store_true", help="보정값을 저장하지 않음")
            s.add_argument("--no-window", action="store_true", help="확인 창을 띄우지 않음")
    args = p.parse_args(argv)
    {"markers": cmd_markers, "calibrate": cmd_calibrate, "check": cmd_check}[args.cmd](args)


if __name__ == "__main__":
    main()
