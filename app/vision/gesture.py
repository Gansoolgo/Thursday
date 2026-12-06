"""손짓 — 손 마디 21개를 화면 손 커서와 집기(누르기)로 바꾼다 (작업 4.1).

로봇은 움직이지 않는다. 화면 연결은 이 파일에 없다.
추론(MediaPipe)은 app/vision/backend.py 에서만 한다.
이 파일은 mediapipe · streamlit 을 import 하지 않는다.
카메라 화면은 저장하지 않는다. 좌표만 받아서 쓴다.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app.vision import backend

# 손 마디 번호 (MediaPipe Hand Landmarker)
_WRIST, _THUMB_TIP, _INDEX_BASE, _INDEX_TIP, _MIDDLE_BASE, _PINKY_BASE = 0, 4, 5, 8, 9, 17
_LANDMARK_COUNT = 21


@dataclass(frozen=True)
class GestureState:
    present: bool  # 손이 보임
    x: float  # 화면 가로 0~1
    y: float  # 화면 세로 0~1
    pinch: bool  # 집고 있음
    click: bool  # 이번 프레임에 집기를 시작함 (누르기 한 번)


def _clip01(value: float) -> float:
    return min(1.0, max(0.0, value))


class GestureTracker:
    """프레임마다 손 마디를 받아 커서 위치와 집기 상태를 돌려준다."""

    def __init__(
        self,
        mirror: bool = True,
        box: tuple[float, float, float, float] = (0.15, 0.15, 0.85, 0.85),
        smooth: float = 0.35,
        pinch_on: float = 0.25,
        pinch_off: float = 0.40,
        lost_frames: int = 5,
    ):
        self.mirror = mirror
        self.box = box
        self.smooth = smooth
        self.pinch_on = pinch_on
        self.pinch_off = pinch_off
        self.lost_frames = lost_frames
        self.reset()

    def reset(self) -> None:
        """처음 상태로 되돌린다."""
        self._x = 0.5
        self._y = 0.5
        self._has_position = False  # 앞 프레임 커서가 있는가 (없으면 처음 보이는 손)
        self._pinch = False
        self._missing = 0
        self._present = False

    def update(self, hands: list[list[tuple[float, float]]]) -> GestureState:
        valid = [hand for hand in hands if len(hand) >= _LANDMARK_COUNT]
        if not valid:
            return self._on_missing()
        self._missing = 0
        self._present = True

        points = [self._cursor_point(hand) for hand in valid]
        index = self._pick_nearest(points)
        px, py = points[index]
        if self._has_position:
            self._x += self.smooth * (px - self._x)
            self._y += self.smooth * (py - self._y)
        else:
            self._x, self._y = px, py
        self._has_position = True

        was_pinch = self._pinch
        self._pinch = self._next_pinch(valid[index], was_pinch)
        return GestureState(True, self._x, self._y, self._pinch, self._pinch and not was_pinch)

    def _on_missing(self) -> GestureState:
        self._missing += 1
        if self._missing >= self.lost_frames:
            self._present = False
            self._pinch = False
            self._has_position = False
        return GestureState(self._present, self._x, self._y, self._pinch, False)

    def _cursor_point(self, hand: list[tuple[float, float]]) -> tuple[float, float]:
        """손바닥 중심(손목 · 검지 뿌리 · 새끼 뿌리 평균)을 화면 0~1 좌표로 바꾼다."""
        ids = (_WRIST, _INDEX_BASE, _PINKY_BASE)
        x = sum(hand[i][0] for i in ids) / len(ids)
        y = sum(hand[i][1] for i in ids) / len(ids)
        left, top, right, bottom = self.box
        # box 는 카메라 화면 기준이다. 먼저 box 로 0~1 에 늘린 뒤에 가로를 뒤집는다.
        sx = _clip01((x - left) / (right - left)) if right != left else 0.0
        sy = _clip01((y - top) / (bottom - top)) if bottom != top else 0.0
        if self.mirror:
            sx = 1.0 - sx
        return sx, sy

    def _pick_nearest(self, points: list[tuple[float, float]]) -> int:
        """앞 프레임 커서와 가장 가까운 손. 처음이면 첫 손."""
        if not self._has_position:
            return 0
        distances = [math.hypot(px - self._x, py - self._y) for px, py in points]
        return int(np.argmin(distances))

    def _next_pinch(self, hand: list[tuple[float, float]], was_pinch: bool) -> bool:
        """엄지 끝과 검지 끝 거리 ÷ 손 크기. 켜짐 · 꺼짐 기준이 달라 깜빡이지 않는다."""
        size = math.dist(hand[_WRIST], hand[_MIDDLE_BASE])
        if size <= 0:
            return False
        ratio = math.dist(hand[_THUMB_TIP], hand[_INDEX_TIP]) / size
        if ratio < self.pinch_on:
            return True
        if ratio > self.pinch_off:
            return False
        return was_pinch


def detect(model_path: Path, rgb: np.ndarray) -> list[list[tuple[float, float]]]:
    """카메라 한 장에서 손 마디를 얻는다. backend 를 부르기만 한다."""
    return backend.hand_landmarks(model_path, rgb)
