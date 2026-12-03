"""SAM 2.1 로 윤곽 따기: 색 덩어리 → 상자 + 포함 점(여러 곳) + 빨간 테이프 제외 점. 얼굴 거르기 · 다각형 변환."""

from __future__ import annotations

import cv2
import numpy as np

from spikes.soma_seg.colors import COLORS, in_ranges, tape_mask
from spikes.soma_seg.common import MODELS

SAM_WEIGHTS = MODELS / "sam2.1_b.pt"  # 없으면 Ultralytics 가 받음 (154MB, 저장소에 안 올림)
YUNET = MODELS / "face_detection_yunet_2023mar.onnx"  # opencv_zoo 의 YuNet (230KB)

_sam = None
_face = None


def sam():
    global _sam
    if _sam is None:
        from ultralytics import SAM

        _sam = SAM(str(SAM_WEIGHTS))
    return _sam


def has_face(bgr: np.ndarray) -> bool:
    """얼굴이 있으면 True (#7 ④ 학습 데이터에 얼굴 넣지 않기)."""
    global _face
    if _face is None:
        if not YUNET.exists():
            raise FileNotFoundError(
                f"{YUNET} 가 없습니다. opencv_zoo 의 face_detection_yunet_2023mar.onnx 를 받아 두세요"
            )
        _face = cv2.FaceDetectorYN.create(str(YUNET), "", (640, 480), 0.6)
    _face.setInputSize((bgr.shape[1], bgr.shape[0]))
    _, det = _face.detect(bgr)
    return det is not None and len(det) > 0


def sam_mask(bgr: np.ndarray, rule: np.ndarray, cam: str, cls: str):
    """넓힌 색 윤곽(rule)에서 테이프 색을 뺀 덩어리로 상자를 만들고, 덩어리 여러 곳에 포함 점 · 근처 테이프에 제외 점.
    돌려줌: (SAM 마스크 uint8, 첫 포함 점 (x, y)) — 실패하면 (0 마스크, None)."""
    h, w = bgr.shape[:2]
    small = cam in ("top", "side")
    tape = tape_mask(bgr) if cls != "soma_v" else np.zeros((h, w), np.uint8)
    m = rule & (1 - tape)
    k = 3 if small else 9
    m = cv2.morphologyEx(m.astype(np.uint8), cv2.MORPH_OPEN, np.ones((k, k), np.uint8))
    n, l2, st, _ = cv2.connectedComponentsWithStats(m)
    if n < 2:
        return np.zeros((h, w), np.uint8), None
    blob = (l2 == 1 + int(np.argmax(st[1:, 4]))).astype(np.uint8)
    x, y, bw, bh = cv2.boundingRect(blob)
    p = 4 if small else 12
    box = [max(0, x - p), max(0, y - p), min(w - 1, x + bw + p), min(h - 1, y + bh + p)]
    inner = blob if small else cv2.erode(blob, np.ones((5, 5), np.uint8))
    ys, xs = np.nonzero(inner if inner.any() else blob)
    data = np.float32(np.c_[xs, ys])
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 0.5)
    _, _, centers = cv2.kmeans(
        data, min(2 if small else 3, len(data)), None, crit, 3, cv2.KMEANS_PP_CENTERS
    )
    pts, labels = [], []
    for c in centers:  # 무리 중심에 가장 가까운 조각 픽셀 (밝은 면 · 어두운 면이 따로 잡히지 않게)
        q = int(np.argmin((xs - c[0]) ** 2 + (ys - c[1]) ** 2))
        pts.append([int(xs[q]), int(ys[q])])
        labels.append(1)
    tp = tape.astype(bool) & ~(cv2.dilate(blob, np.ones((15, 15), np.uint8)) > 0)
    roi = np.zeros_like(tp)
    roi[max(0, y - bh) : y + 2 * bh, max(0, x - bw) : x + 2 * bw] = True
    td = cv2.distanceTransform((tp & roi).astype(np.uint8), cv2.DIST_L2, 5)
    cx = x + bw // 2
    for side in (np.s_[:, :cx], np.s_[:, cx:]):  # 조각 왼쪽 · 오른쪽 테이프 한가운데
        t = np.zeros_like(td)
        t[side] = td[side]
        if t.max() > (2 if small else 4):
            yy, xx = np.unravel_index(np.argmax(t), t.shape)
            pts.append([int(xx), int(yy)])
            labels.append(0)
    r = sam()(bgr, bboxes=[box], points=[pts], labels=[labels], verbose=False)[0]
    if r.masks is None:
        return np.zeros((h, w), np.uint8), pts[0]
    return r.masks.data[0].cpu().numpy().astype(np.uint8), pts[0]


def largest_filled(mask: np.ndarray) -> np.ndarray:
    """가장 큰 덩어리 하나만, 구멍 메움."""
    n, lbl, st, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    if n < 2:
        return np.zeros_like(mask, np.uint8)
    one = (lbl == 1 + int(np.argmax(st[1:, 4]))).astype(np.uint8)
    cnts, _ = cv2.findContours(one, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    out = np.zeros_like(one)
    cv2.drawContours(out, cnts, -1, 1, -1)
    return out


def merge_dark_side(sam_m: np.ndarray, rule: np.ndarray, cam: str) -> np.ndarray:
    """갈색 · 보라: SAM 이 그림자로 보고 뺀 어두운 면 → 바로 붙어 있는 색 규칙 영역을 합침."""
    kd = 9 if cam in ("top", "side") else 31
    m = (sam_m | (rule & cv2.dilate(sam_m, np.ones((kd, kd), np.uint8)))).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    return largest_filled(m)


def ring_ok_frac(bgr: np.ndarray, mask: np.ndarray, cam: str, allow_pieces: bool) -> float:
    """윤곽 바로 바깥 둘레 중 매트(밝은 회색 · 그늘) · 테이프인 비율. 로봇 부품은 검은 금속 · 전선이라 낮다.
    allow_pieces: 섞인 장면이면 다른 조각 색도 OK."""
    r = 5 if cam in ("top", "side") else 9
    ring = cv2.dilate(mask, np.ones((2 * r + 1, 2 * r + 1), np.uint8)) - cv2.dilate(
        mask, np.ones((3, 3), np.uint8)
    )
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    ok = ((hsv[..., 1] < 60) & (hsv[..., 2] > 75)) | tape_mask(bgr).astype(bool)
    if allow_pieces:
        for c in COLORS:
            ok |= in_ranges(hsv, COLORS[c])
    return float(ok[ring > 0].mean())


def is_band(mask: np.ndarray) -> bool:
    """테이프처럼 가늘고 긴 띠 모양 (긴 변 > 짧은 변 x4, 화면 폭의 1/4 넘음)."""
    cs, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cs:
        return False
    (_, _), (rw, rh), _ = cv2.minAreaRect(max(cs, key=cv2.contourArea))
    return max(rw, rh) > 4 * max(1.0, min(rw, rh)) and max(rw, rh) > 0.25 * mask.shape[1]


def polygon(mask: np.ndarray) -> list[tuple[int, int]]:
    """가장 큰 윤곽 → 단순화한 다각형."""
    cnts, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    c = max(cnts, key=cv2.contourArea)
    c = cv2.approxPolyDP(c, max(0.5, 0.004 * cv2.arcLength(c, True)), True)
    return [(int(x), int(y)) for x, y in c.reshape(-1, 2)]
