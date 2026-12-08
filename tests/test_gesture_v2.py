"""app/vision/gesture.py 시험. 만든 손 마디 좌표만 쓰고 모델 파일 · 카메라는 쓰지 않는다."""

import ast
from pathlib import Path

import numpy as np
import pytest

from app.vision import gesture
from app.vision.gesture import GestureState, GestureTracker

FULL = (0.0, 0.0, 1.0, 1.0)


def make_hand(cx=0.5, cy=0.5, ratio=1.0, size=0.2):
    """손바닥 중심이 (cx, cy), 집기 비율이 ratio 인 마디 21개."""
    hand = [(cx, cy)] * 21
    hand[9] = (cx, cy - size)
    hand[4] = (cx, cy + 0.3)
    hand[8] = (cx + ratio * size, cy + 0.3)
    return hand


def tracker(**kwargs):
    kwargs.setdefault("box", FULL)
    kwargs.setdefault("smooth", 1.0)
    kwargs.setdefault("mirror", False)
    return GestureTracker(**kwargs)


def test_pinch_hysteresis():
    t = tracker()
    assert not t.update([make_hand(ratio=0.3)]).pinch  # 켜짐 기준 밖
    assert t.update([make_hand(ratio=0.2)]).pinch  # 켜짐
    assert t.update([make_hand(ratio=0.3)]).pinch  # 사이 값은 앞 상태 유지
    assert not t.update([make_hand(ratio=0.5)]).pinch  # 꺼짐
    assert not t.update([make_hand(ratio=0.3)]).pinch  # 사이 값은 앞 상태 유지


def test_click_true_only_once():
    t = tracker()
    t.update([make_hand(ratio=1.0)])
    first = t.update([make_hand(ratio=0.1)])
    second = t.update([make_hand(ratio=0.1)])
    assert first.pinch and first.click
    assert second.pinch and not second.click
    t.update([make_hand(ratio=1.0)])
    again = t.update([make_hand(ratio=0.1)])
    assert again.click


def test_zero_hand_size_is_not_pinch():
    t = tracker()
    assert not t.update([make_hand(size=0.0)]).pinch


def test_mirror_flips_horizontal():
    plain = tracker(mirror=False).update([make_hand(cx=0.2, cy=0.4)])
    mirrored = tracker(mirror=True).update([make_hand(cx=0.2, cy=0.4)])
    assert plain.x == pytest.approx(0.2)
    assert mirrored.x == pytest.approx(0.8)
    assert mirrored.y == pytest.approx(0.4)


def test_box_stretches_and_clips():
    box = (0.2, 0.2, 0.6, 0.6)
    t = tracker(box=box)
    mid = t.update([make_hand(cx=0.4, cy=0.4)])
    assert (mid.x, mid.y) == (pytest.approx(0.5), pytest.approx(0.5))
    t.reset()
    low = t.update([make_hand(cx=0.05, cy=0.05)])
    assert (low.x, low.y) == (0.0, 0.0)
    t.reset()
    high = t.update([make_hand(cx=0.9, cy=0.9)])
    assert (high.x, high.y) == (1.0, 1.0)


def test_mirror_with_asymmetric_box_maps_box_first():
    box = (0.2, 0.2, 0.6, 0.6)
    center = tracker(box=box, mirror=True).update([make_hand(cx=0.4, cy=0.4)])
    assert center.x == pytest.approx(0.5)
    assert center.y == pytest.approx(0.5)
    # box 왼쪽 가장자리에 둔 손은 뒤집으면 화면 오른쪽 끝이 된다
    left_edge = tracker(box=box, mirror=True).update([make_hand(cx=0.2, cy=0.4)])
    assert left_edge.x == pytest.approx(1.0)
    right_edge = tracker(box=box, mirror=True).update([make_hand(cx=0.6, cy=0.4)])
    assert right_edge.x == pytest.approx(0.0)


def test_hand_landmarks_keeps_slightly_out_of_range_and_caps_extremes(monkeypatch):
    from types import SimpleNamespace

    from app.vision import backend

    class FakeLandmarker:
        def detect(self, image):
            out = SimpleNamespace(x=-0.2, y=1.3, z=0.0)
            far = SimpleNamespace(x=-7.0, y=9.0, z=0.0)
            inside = SimpleNamespace(x=0.4, y=0.6, z=0.0)
            hand = [out] * 19 + [far, inside]
            return SimpleNamespace(hand_landmarks=[hand])

    fake_mp = SimpleNamespace(
        Image=lambda image_format, data: SimpleNamespace(data=data),
        ImageFormat=SimpleNamespace(SRGB=1),
    )
    monkeypatch.setattr(backend, "_CACHE", {"hand:model.task": (fake_mp, FakeLandmarker())})
    hands = backend.hand_landmarks(Path("model.task"), np.zeros((2, 2, 3), dtype=np.uint8))
    assert len(hands) == 1 and len(hands[0]) == 21
    # 화면 밖 손끝끼리 거리가 사라지지 않게 0~1 로 자르지 않고, 넓은 범위(-1~2)에서만 제한한다
    assert hands[0][0] == (-0.2, 1.3)
    assert hands[0][19] == (-1.0, 2.0)
    assert hands[0][20] == (0.4, 0.6)


def test_smoothing_follows_gradually():
    t = tracker(smooth=0.5)
    first = t.update([make_hand(cx=0.2, cy=0.2)])
    assert (first.x, first.y) == (pytest.approx(0.2), pytest.approx(0.2))  # 처음은 잰 위치 그대로
    second = t.update([make_hand(cx=0.6, cy=0.4)])
    assert second.x == pytest.approx(0.4)
    assert second.y == pytest.approx(0.3)
    third = t.update([make_hand(cx=0.6, cy=0.4)])
    assert third.x == pytest.approx(0.5)
    assert third.y == pytest.approx(0.35)


def test_hand_briefly_lost_keeps_state():
    t = tracker(lost_frames=3)
    t.update([make_hand(cx=0.3, cy=0.7, ratio=0.1)])
    for _ in range(2):
        state = t.update([])
        assert state.present and state.pinch and not state.click
        assert (state.x, state.y) == (pytest.approx(0.3), pytest.approx(0.7))
    back = t.update([make_hand(cx=0.3, cy=0.7, ratio=0.1)])
    assert back.present and back.pinch and not back.click


def test_hand_lost_too_long_is_not_present():
    t = tracker(lost_frames=3)
    t.update([make_hand(cx=0.3, cy=0.7, ratio=0.1)])
    t.update([])
    t.update([])
    gone = t.update([])
    assert not gone.present and not gone.pinch and not gone.click
    assert (gone.x, gone.y) == (pytest.approx(0.3), pytest.approx(0.7))
    still = t.update([])
    assert not still.present
    back = t.update([make_hand(cx=0.6, cy=0.2)])
    assert back.present
    assert (back.x, back.y) == (pytest.approx(0.6), pytest.approx(0.2))


def test_picks_hand_nearest_to_previous_cursor():
    t = tracker()
    t.update([make_hand(cx=0.2, cy=0.2)])
    state = t.update([make_hand(cx=0.8, cy=0.8), make_hand(cx=0.25, cy=0.2)])
    assert state.x == pytest.approx(0.25)
    assert state.y == pytest.approx(0.2)


def test_first_frame_uses_first_hand():
    state = tracker().update([make_hand(cx=0.8, cy=0.8), make_hand(cx=0.2, cy=0.2)])
    assert state.x == pytest.approx(0.8)


def test_no_hand_at_start():
    state = tracker().update([])
    assert state == GestureState(False, 0.5, 0.5, False, False)


def test_detect_calls_backend(monkeypatch):
    seen = {}

    def fake(model_path, rgb):
        seen["args"] = (model_path, rgb)
        return [make_hand()]

    monkeypatch.setattr(gesture.backend, "hand_landmarks", fake)
    rgb = np.zeros((2, 2, 3), dtype=np.uint8)
    assert gesture.detect(Path("model.task"), rgb) == [make_hand()]
    assert seen["args"] == (Path("model.task"), rgb)


def test_gesture_does_not_import_mediapipe_or_streamlit():
    tree = ast.parse(Path(gesture.__file__).read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module.split(".")[0])
    assert not names & {"mediapipe", "streamlit"}
