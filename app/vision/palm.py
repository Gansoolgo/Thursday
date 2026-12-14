"""손바닥 찾기 — 손 위 건네기에서 조각을 놓을 자리 (박휘성 hand3_v2 · v3, #38 · #230).

위 카메라 한 장에서 손마다 손바닥이 위인지와 손가락을 뺀 손바닥 부분 중심(픽셀)을 찾는다.
추론은 app/vision/backend.py 의 palm_segmentation 한 곳에서만 한다 (D-17).

손 정지는 지금처럼 MediaPipe 손 위치로 한다. 이 파일은 MediaPipe 가 찾은 손에 손바닥
정보를 붙이기만 한다 (merge). 손바닥 모델만 찾은 손은 더하지 않는다 — 손 정지 · 명령 직전
검사의 손 목록은 MediaPipe 그대로 (사용자 결정, Codex).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
HAND_KINDS = ("left_palm", "right_palm", "hand_other")
PALM_UP = ("left_palm", "right_palm")
PALM_AREA = "palm_area"
GRIP_ON_PALM = "gripper_on_palm"  # backend.GRIP_ON_PALM 과 같다 (hand3_v3)
# MediaPipe 손 중심이 손바닥 모델 손 윤곽 밖이면, 윤곽 중심에서 이만큼(픽셀) 안일 때만 같은 손
MATCH_PX = 50.0

PalmFinder = Callable[[np.ndarray], list[dict]]


OUTLINE_EPS_PX = 1.5  # 화면에 그릴 윤곽선을 줄이는 정도 (픽셀) — 점 수를 줄여 상태 소식을 가볍게


def outline(mask: np.ndarray, eps: float = OUTLINE_EPS_PX) -> list[tuple[float, float]]:
    """마스크의 가장 큰 바깥 윤곽선 (픽셀 꼭짓점). 화면 표시용이라 판단에는 쓰지 않는다."""
    import cv2

    cs, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cs:
        return []
    c = cv2.approxPolyDP(max(cs, key=cv2.contourArea), eps, True)
    return [(float(x), float(y)) for x, y in c.reshape(-1, 2)]


class PalmHands(list):
    """손바닥 모델이 찾은 손 목록 (dict 들). grips: 손바닥 위 그리퍼 도착 중심 픽셀 (u, v) 들.

    도착은 손이 아니라서 목록에 섞지 않는다 (짝짓기 · 칸 가림 판단이 손으로 보지 않게).
    """

    grips: tuple[tuple[float, float], ...] = ()


def grips_from(dets: Sequence[tuple[str, float, np.ndarray]]) -> tuple[tuple[float, float], ...]:
    """palm_segmentation 결과 → 손바닥 위 그리퍼 도착(hand3_v3) 중심 픽셀들."""
    out = []
    for kind, _score, mask in dets:
        ys, xs = np.nonzero(mask)
        if kind == GRIP_ON_PALM and xs.size:
            out.append((float(xs.mean()), float(ys.mean())))
    return tuple(out)


def hands_from(dets: Sequence[tuple[str, float, np.ndarray]]) -> list[dict]:
    """palm_segmentation 결과 → 손마다 {kind, score, u, v, palm, mask, outline, palm_outline}.

    u, v: 손 윤곽 중심 픽셀. palm: 손바닥 부분 중심 픽셀 (손바닥이 위인 손에 붙은 것만,
    없으면 None). 손바닥 부분은 가장 많이 겹치는 손에 붙이고, 둘 이상 붙으면 큰 것을 쓴다.
    outline · palm_outline: 손 · 손바닥 부분 윤곽선 픽셀 꼭짓점 (화면 그리기용, 판단에 안 씀).
    """
    hands: list[dict] = []
    for kind, score, mask in dets:
        if kind not in HAND_KINDS:
            continue
        ys, xs = np.nonzero(mask)
        if not xs.size:
            continue
        hands.append(
            {
                "kind": kind,
                "score": float(score),
                "u": float(xs.mean()),
                "v": float(ys.mean()),
                "palm": None,
                "mask": mask,
                "outline": outline(mask),
                "palm_outline": None,
            }
        )
    best_area: dict[int, int] = {}
    for kind, _score, pm in dets:
        if kind != PALM_AREA or not hands:
            continue
        overlap = [int((h["mask"] & pm).sum()) for h in hands]
        i = int(np.argmax(overlap))
        if overlap[i] <= 0 or hands[i]["kind"] not in PALM_UP:
            continue  # 주인 없는 손바닥 부분 · 손바닥 아닌 손에 붙은 것은 쓰지 않는다
        ys, xs = np.nonzero(pm)
        if xs.size > best_area.get(i, 0):
            best_area[i] = int(xs.size)
            hands[i]["palm"] = (float(xs.mean()), float(ys.mean()))
            hands[i]["palm_outline"] = outline(pm)
    return hands


def _inside(mask: np.ndarray, u: float, v: float) -> bool:
    r, c = int(round(v)), int(round(u))
    return 0 <= r < mask.shape[0] and 0 <= c < mask.shape[1] and bool(mask[r, c])


def pair(
    pts: Sequence[tuple[float, float]], palm_hands: Sequence[dict], match_px: float = MATCH_PX
) -> list[int | None]:
    """MediaPipe 손 (u, v) 마다 같은 손으로 본 손바닥 모델 손 번호 (없으면 None).

    먼저 MediaPipe 중심이 손 윤곽 안인 짝을 모든 손에 대해 정하고, 남은 손끼리는 윤곽
    중심에서 match_px 안의 짝을 모두 모아 가까운 짝부터 정한다. 손바닥 모델 손 하나는 한 번만 쓴다.
    merge (판단) 와 화면 그리기 (overlay) 가 같은 짝을 쓴다.
    """
    used: set[int] = set()
    pick: list[int | None] = [None] * len(pts)
    for k, (u, v) in enumerate(pts):  # 1) 윤곽 안
        for i, p in enumerate(palm_hands):
            if i not in used and _inside(p["mask"], u, v):
                pick[k] = i
                used.add(i)
                break
    pairs = sorted(  # 2) 남은 손끼리 가까운 짝부터
        (d, k, i)
        for k, (u, v) in enumerate(pts)
        if pick[k] is None
        for i, p in enumerate(palm_hands)
        if i not in used and (d := math.hypot(p["u"] - u, p["v"] - v)) <= match_px
    )
    for _d, k, i in pairs:
        if pick[k] is None and i not in used:
            pick[k] = i
            used.add(i)
    return pick


def merge(
    mp_hands: Sequence,
    palm_hands: Sequence[dict] | None,
    match_px: float = MATCH_PX,
    *,
    known: bool = True,
) -> list:
    """MediaPipe 손 (u, v) 목록에 손바닥 정보를 붙인다. 손 수 · 순서 · 위치는 그대로다.

    palm_hands 가 None 이면 (손바닥 모델이 안 돎) MediaPipe 손을 그대로 돌려준다.
    아니면 손마다 dict {"u", "v", "palm", "palm_down", "palm_unknown"}:
    - palm: 같은 손으로 본 손바닥 모델 손의 손바닥 부분 중심 (없으면 None)
    - palm_down: 손바닥 모델이 그 손을 보았고 손바닥이 위가 아니라고 봄 (손등 등).
      못 본 손 (가림)은 False — 놓기 직전 손을 뒤집은 것과 가린 것을 나눈다 (Codex)
    - palm_unknown: known=False (손바닥 결과가 아직 없거나 낡음) — 모든 손이 palm None.
      가린 것과 달리 놓기 직전이면 놓지 않는다 (Codex F2)
    같은 손 = 먼저 MediaPipe 중심이 손 윤곽 안인 짝을 모든 손에 대해 정하고, 남은 손끼리는
    윤곽 중심에서 match_px 안의 짝을 모두 모아 가까운 짝부터 정한다 (입력 순서와 상관없이,
    가까운 두 손이 서로의 손바닥을 가져가지 않게). 손바닥 모델 손 하나는 한 번만 쓴다.
    """
    if palm_hands is None:
        return list(mp_hands)
    pts = []
    for h in mp_hands:
        u, v = (h["u"], h["v"]) if isinstance(h, dict) else (h[0], h[1])
        pts.append((float(u), float(v)))
    if not known:
        return [
            {"u": u, "v": v, "palm": None, "palm_down": False, "palm_unknown": True} for u, v in pts
        ]
    pick = pair(pts, palm_hands, match_px)
    out: list = []
    for (u, v), i in zip(pts, pick, strict=True):
        p = None if i is None else palm_hands[i]
        out.append(
            {
                "u": u,
                "v": v,
                "palm": None if p is None else p["palm"],
                "palm_down": p is not None and p.get("kind") not in PALM_UP,
                "palm_unknown": False,
            }
        )
    return out


# 칸 가림 판단에서 칸 사각형을 화면에서 이만큼(픽셀) 넓혀 본다. 칸 안 조각은 바닥보다 높아서
# 위 카메라에서 바닥 사각형보다 조금 바깥까지 보인다 (높이만큼의 시차)
COVER_MARGIN_PX = 10


def covers(
    palm_hands: Sequence[dict], poly_px: Sequence[Sequence[float]], margin_px: int = COVER_MARGIN_PX
) -> bool:
    """손바닥 모델 손 윤곽 (손바닥 위 · 손등 · 쥔 손 모두) 중 하나라도 칸 사각형(위 카메라 픽셀,
    margin_px 만큼 넓힘)과 겹치면 True. 손 위치(점)가 아니라 화면에서 실제로 덮었는지를 본다."""
    import cv2

    for h in palm_hands:
        mask = h.get("mask")
        if h.get("kind") not in HAND_KINDS or mask is None or not mask.any():
            continue
        area = np.zeros(mask.shape[:2], np.uint8)
        cv2.fillPoly(area, [np.round(np.asarray(poly_px, float)).astype(np.int32)], 1)
        if margin_px > 0:
            k = 2 * int(margin_px) + 1
            area = cv2.dilate(area, np.ones((k, k), np.uint8))
        if (area.astype(bool) & mask.astype(bool)).any():
            return True
    return False


def default_palm_finder(confidence: float = 0.5, cache_tag: str = "") -> PalmFinder | None:
    """config/devices.yaml 의 models.hand3 (OpenVINO 폴더 또는 .xml) 로 손바닥을 찾는 함수.

    추론 장치는 inference.hand3 (없으면 CPU). 설정이 없거나 모델 파일이 없으면 None
    (→ 손바닥 정보 없이 예전처럼). 모델은 처음 부를 때 올린다. 폴더에 여러 개면 이름이 가장 뒤인
    것 (hand3_v3 > hand3_v2). 돌려준 함수의 sees_arrival(): 그리퍼 도착을 아는 모델(v3)인가.
    cache_tag: 다른 스레드에서 쓸 함수면 다른 이름 (모델을 따로 올림, backend.palm_segmentation).
    """
    import yaml

    cfg = yaml.safe_load((ROOT / "config" / "devices.yaml").read_text(encoding="utf-8")) or {}
    ref = (cfg.get("models") or {}).get("hand3")
    if not ref:
        return None
    path = Path(str(ref))
    path = path if path.is_absolute() else ROOT / path
    if path.is_dir():  # .bin 까지 있는 것만 — 새 모델을 복사하다 만 채면 앞 모델을 쓴다 (R9-F6)
        xml = max((x for x in path.glob("*.xml") if x.with_suffix(".bin").exists()), default=None)
    else:
        xml = path
    if xml is None or not xml.exists() or not xml.with_suffix(".bin").exists():
        return None
    device = str((cfg.get("inference") or {}).get("hand3", "CPU"))

    def run(rgb: np.ndarray) -> list[dict]:
        from app.vision import backend

        dets = backend.palm_segmentation(xml, device, rgb, confidence, cache_tag)
        out = PalmHands(hands_from(dets))
        out.grips = grips_from(dets)
        return out

    def sees_arrival() -> bool:
        from app.vision import backend

        return backend.GRIP_ON_PALM in backend.palm_model_classes(xml)

    run.sees_arrival = sees_arrival
    return run
