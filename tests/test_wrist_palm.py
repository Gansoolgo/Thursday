"""손목 사진 손바닥 판정 (app/vision/wrist_palm.py, #245) — 가짜 판정 · 가짜 카메라.

모델(#244)은 쓰지 않는다. detect(사진) → PalmCheck 를 가짜로 넘긴다.
"""

import numpy as np
import pytest

from app.vision import wrist_palm as wp

IMG = np.zeros((4, 4, 3), np.uint8)


@pytest.mark.parametrize(
    ("check", "word"),
    [
        (None, "안 보임"),
        (wp.PalmCheck(seen=False, palm_up=False, offset_px=None), "안 보임"),
        (wp.PalmCheck(seen=True, palm_up=False, offset_px=5.0), "손등"),
        (wp.PalmCheck(seen=True, palm_up=True, offset_px=None), "안 보임"),
        (wp.PalmCheck(seen=True, palm_up=True, offset_px=80.0), "중심"),
    ],
)
def test_judge_refuses(check, word):
    assert word in wp.judge(check, tol_px=60.0)


def test_judge_ok_when_palm_up_under_gripper():
    assert wp.judge(wp.PalmCheck(seen=True, palm_up=True, offset_px=59.0), tol_px=60.0) == ""


class Cams:
    def __init__(self, shot):
        self.shot = shot
        self.names = []

    def snapshot(self, name):
        self.names.append(name)
        return self.shot


def _ok(_img):
    return wp.PalmCheck(seen=True, palm_up=True, offset_px=0.0)


def test_watch_uses_only_photos_taken_after_the_arm_stopped():
    w = wp.PalmWatch(Cams((IMG, 9.0)), "left", _ok, tol_px=60.0)
    assert "사진" in w.check(after=10.0)  # 멈추기 전 사진
    w = wp.PalmWatch(Cams((IMG, 10.5)), "left", _ok, tol_px=60.0)
    assert w.check(after=10.0) == ""


@pytest.mark.parametrize("shot", [(None, None), (IMG, None), (None, 11.0)])
def test_watch_without_photo_refuses(shot):
    w = wp.PalmWatch(Cams(shot), "left", _ok, tol_px=60.0)
    assert "사진" in w.check(after=10.0)


def test_watch_reports_detector_error_as_refusal():
    def boom(_img):
        raise RuntimeError("모델 없음")

    w = wp.PalmWatch(Cams((IMG, 11.0)), "left", boom, tol_px=60.0)
    assert "모델 없음" in w.check(after=10.0)
