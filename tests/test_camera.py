"""app/hw/camera.py 테스트 — CI 에는 카메라가 없으므로 '없을 때 상태로 알림' 과 변환만 시험."""

import numpy as np

from app.hw import camera as cm


def test_missing_usb_camera_is_status_not_crash():
    c = cm.USBCamera(99)
    assert c.open() == "연결 실패"
    assert c.read() == (None, None)
    c.close()


def test_hp60c_without_bridge_is_status_not_crash():
    h = cm.HP60CCamera()
    assert h.open(wait_s=0.1) == "연결 실패"
    assert h.error
    assert h.read() == (None, None)


def test_depth_to_rgb_shape_and_zero_is_black():
    d = np.array([[0, 300], [800, 5000]], dtype=np.uint16)
    img = cm.depth_to_rgb(d)
    assert img.shape == (2, 2, 3) and img.dtype == np.uint8
    assert img[0, 0].tolist() == [0, 0, 0]
    assert img[0, 1, 0] > img[1, 0, 0]  # 가까울수록 밝음
