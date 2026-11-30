# ruff: noqa: E501  — 설명 주석(한글)이 길어서 이 파일만 줄 길이 검사를 풉니다
"""카메라 영상 분석 규칙 (D-17: 영상 · 추론 코드는 app/vision, 리뷰: 박휘성) — Issue #70.

- 블록 6색 찾기 (OpenCV HSV) · 결과 그리기
- 손수건 상태 (윤곽 꼭짓점 수, D-07)
Geti 모델(#7)이 생기면 detect_blocks 의 속만 그 모델로 바꾼다.
"""

from __future__ import annotations

import numpy as np

# ---------------- 블록 색 인식 (OpenCV HSV) ----------------
HSV = {  # (H 낮음, H 높음, S 최소, V 최소) — OpenCV H 는 0~179. 조명에 따라 2-2 설정에서 조절 가능하게 할 예정
    "red": [(0, 8, 90, 70), (170, 179, 90, 70)],
    "orange": [(9, 20, 110, 90)],
    "yellow": [(21, 34, 90, 90)],
    "green": [(40, 85, 70, 50)],
    "blue": [(95, 130, 90, 50)],
    "white": [(0, 179, 0, 200)],
}


def detect_blocks(rgb: np.ndarray, min_area: int = 250, H=None, slots=None) -> list[dict]:
    """카메라 화면에서 6색 블록. H(보정)가 있으면 작업대 mm, slots 가 있으면 가장 가까운 칸."""
    import cv2

    from app.vision import calib as cb

    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    out = []
    for color, ranges in HSV.items():
        mask = np.zeros(hsv.shape[:2], np.uint8)
        for h1, h2, smin, vmin in ranges:
            smax = 40 if color == "white" else 255
            mask |= cv2.inRange(hsv, (h1, smin, vmin), (h2, smax, 255))
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        n, _, stats, cent = cv2.connectedComponentsWithStats(mask)
        for i in range(1, n):
            x, y, w, h, area = stats[i]
            if area < min_area or w > rgb.shape[1] * 0.5 or h > rgb.shape[0] * 0.5:
                continue
            fill = area / float(w * h)
            d = {
                "color": color,
                "u": int(cent[i][0]),
                "v": int(cent[i][1]),
                "box": [int(x), int(y), int(w), int(h)],
                "conf": round(min(1.0, fill), 2),
                "x_mm": None,
                "y_mm": None,
                "slot": None,
            }
            if H is not None:
                mx, my = cb.to_mm(H, [[cent[i][0], cent[i][1]]])[0]
                d["x_mm"], d["y_mm"] = round(float(mx), 1), round(float(my), 1)
                if slots:
                    s = min(
                        slots, key=lambda s: (s.center_mm[0] - mx) ** 2 + (s.center_mm[1] - my) ** 2
                    )
                    if (
                        abs(s.center_mm[0] - mx) <= s.size_mm[0] / 2 + 10
                        and abs(s.center_mm[1] - my) <= s.size_mm[1] / 2 + 10
                    ):
                        d["slot"] = s.id
            out.append(d)
    return out


def draw_boxes(rgb: np.ndarray, dets: list[dict], hands: list[dict] | None = None) -> np.ndarray:
    import cv2

    img = rgb.copy()
    for d in dets:
        x, y, w, h = d["box"]
        cv2.rectangle(img, (x, y), (x + w, y + h), (124, 240, 160), 2)
        cv2.putText(
            img,
            f"{d['color']} {d['conf']:.2f}",
            (x, max(12, y - 4)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            (255, 255, 255),
            1,
        )
    for hd in hands or []:
        cv2.circle(img, (hd["u"], hd["v"]), 18, (240, 180, 60), 3)
    return img


# ---------------- 손수건 상태 (규칙) ----------------
def cloth_state(rgb: np.ndarray, min_area_frac: float = 0.03) -> dict:
    """가장 큰 밝은 덩어리(손수건)의 윤곽 꼭짓점 수로 판단: 4 = 펴짐, 5 = 모서리 1개, 6 = 2개, 그 외 · 오목함 = 구김."""
    import cv2

    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    _, mask = cv2.threshold(
        cv2.GaussianBlur(gray, (5, 5), 0), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU
    )
    cs, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cs:
        return {"state": None, "vertices": 0, "solidity": 0.0, "contour": None}
    c = max(cs, key=cv2.contourArea)
    area = cv2.contourArea(c)
    if area < min_area_frac * rgb.shape[0] * rgb.shape[1]:
        return {"state": None, "vertices": 0, "solidity": 0.0, "contour": None}
    approx = cv2.approxPolyDP(c, 0.02 * cv2.arcLength(c, True), True)
    solidity = area / max(1.0, cv2.contourArea(cv2.convexHull(c)))
    nv = len(approx)
    state = (
        "crumpled"
        if solidity < 0.9 or nv > 6
        else {4: "flat", 5: "c1", 6: "c2"}.get(nv, "crumpled")
    )
    return {
        "state": state,
        "vertices": nv,
        "solidity": round(float(solidity), 3),
        "contour": approx.reshape(-1, 2).tolist(),
    }
