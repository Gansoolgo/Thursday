"""손목 사진으로 받을 손바닥 확인 (#245) — 손 위에 건네기 전 집게를 열어도 되는지.

- 판정 모델(#244)은 detect(사진) → PalmCheck 로 바깥에서 넘겨받는다 (이 파일은 모델을 모른다).
- 팔이 손 위에 멈춘 **뒤에** 찍힌 사진만 쓴다 (움직이는 중 사진은 흔들리고 위치가 다르다).
- 사진이 없거나 · 모델 오류여도 "열지 않음" 쪽으로 판정한다.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class PalmCheck:
    """손목 사진 한 장의 손바닥 판정.

    seen: 손이 보임. palm_up: 손바닥이 위(카메라 쪽)를 향함.
    offset_px: 손바닥 중심이 사진 속 집게 중심에서 떨어진 거리 (px, 모르면 None).
    """

    seen: bool
    palm_up: bool
    offset_px: float | None


def judge(check: PalmCheck | None, tol_px: float) -> str:
    """열어도 되면 "", 아니면 이유."""
    if check is None or not check.seen:
        return "손바닥 안 보임"
    if not check.palm_up:
        return "손등 · 옆으로 세운 손"
    if check.offset_px is None:
        return "손바닥 중심 안 보임"
    if not float(check.offset_px) <= tol_px:
        return f"집게 중심에서 {float(check.offset_px):.0f}px 벗어남 (기준 {tol_px:.0f}px)"
    return ""


class PalmWatch:
    """카메라 하나 + 판정 모델로 check(after) → "" 또는 이유.

    cams.snapshot(name) → (rgb 사진, 찍은 시각). after 보다 먼저 찍힌 사진은 쓰지 않는다.
    """

    def __init__(
        self,
        cams,
        cam_name: str,
        detect: Callable[[np.ndarray], PalmCheck | None],
        tol_px: float,
    ):
        self.cams = cams
        self.cam_name = cam_name
        self.detect = detect
        self.tol_px = float(tol_px)

    def check(self, after: float) -> str:
        try:
            img, t = self.cams.snapshot(self.cam_name)
        except Exception as e:
            return f"손목 사진 못 받음: {e}"
        if img is None or t is None:
            return "손목 사진 없음"
        if float(t) < float(after):
            return "손목 사진이 팔이 멈추기 전 것"
        try:
            check = self.detect(img)
        except Exception as e:
            return f"손바닥 판정 오류: {e}"
        return judge(check, self.tol_px)
