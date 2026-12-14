"""app/hw/camera.py 테스트 — CI 에는 카메라가 없으므로 '없을 때 상태로 알림' 과 변환만 시험."""

import struct

import numpy as np

from app.hw import camera as cm


def test_missing_usb_camera_is_status_not_crash():
    c = cm.USBCamera(99)
    assert c.open() == "연결 실패"
    assert c.read() == (None, None)
    c.close()


def test_hp60c_without_bridge_is_status_not_crash():
    # bridge 가 쓰지 않는 번호(9번)라 bridge 를 켜 둔 PC 에서도 "없을 때"를 시험할 수 있다
    h = cm.HP60CCamera(index=9)
    assert h.open(wait_s=0.1) == "연결 실패"
    assert "9번" in h.error
    assert h.read() == (None, None)


def test_hp60c_shm_name_matches_bridge():
    # bridge_win.cpp shmNameFor(): 0번은 1대일 때와 같은 이름, 1번부터 _번호
    assert cm.shm_name(0) == "Local\\hp60c_frames"
    assert cm.shm_name(1) == "Local\\hp60c_frames_1"
    assert cm.HP60CCamera().index == 0
    assert cm.HP60CCamera(1).index == 1


def test_depth_to_rgb_shape_and_zero_is_black():
    d = np.array([[0, 300], [800, 5000]], dtype=np.uint16)
    img = cm.depth_to_rgb(d)
    assert img.shape == (2, 2, 3) and img.dtype == np.uint8
    assert img[0, 0].tolist() == [0, 0, 0]
    assert img[0, 1, 0] > img[1, 0, 0]  # 가까울수록 밝음


def test_usb_camera_asks_mjpg_after_size(monkeypatch):
    """손목 카메라 2대 + HP60C 한 허브면 YUY2 는 대역폭 부족 (#94). 크기 뒤에 MJPG 요청."""
    cv2 = __import__("pytest").importorskip("cv2")
    calls = []

    class FakeCap:
        def __init__(self, *a):
            pass

        def isOpened(self):
            return True

        def set(self, prop, value):
            calls.append(prop)
            return True

        def read(self):
            return True, np.zeros((480, 640, 3), np.uint8)

        def release(self):
            pass

    monkeypatch.setattr(cv2, "VideoCapture", FakeCap)
    c = cm.USBCamera(0)
    assert c.open() == "연결됨"
    assert cv2.CAP_PROP_FOURCC in calls
    assert calls.index(cv2.CAP_PROP_FOURCC) > calls.index(cv2.CAP_PROP_FRAME_HEIGHT)


def test_usb_cameras_never_open_at_the_same_time(monkeypatch):
    """DirectShow 는 동시에 열면 프로세스가 죽는다 (0xC0000374) → 여는 일은 한 번에 하나만."""
    import threading
    import time

    import cv2

    state = {"now": 0, "max": 0}
    guard = threading.Lock()

    class FakeCap:
        def __init__(self, index, backend):
            with guard:
                state["now"] += 1
                state["max"] = max(state["max"], state["now"])
            time.sleep(0.01)  # 여는 데 걸리는 시간 — 겹칠 틈을 줌
            with guard:
                state["now"] -= 1

        def isOpened(self):
            return False

        def release(self):
            pass

    monkeypatch.setattr(cv2, "VideoCapture", FakeCap)
    threads = [threading.Thread(target=cm.list_usb_cameras, args=(3,)) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert state["max"] == 1


# ---------------- 낡은 깊이 ----------------
def _bridge(h, seq, color, depth):
    """bridge 가 공유 메모리에 프레임 하나를 쓴 것처럼."""
    struct.pack_into("<I", h.buf, 0, cm.SHM_MAGIC)
    struct.pack_into("<III", h.buf, 4, 4, 4, 48)
    struct.pack_into("<III", h.buf, 16, 4, 4, 32)
    struct.pack_into("<I", h.buf, 28, seq)
    struct.pack_into("<II", h.buf, 48, 1, 1)
    h.buf[cm.HEADER_SIZE : cm.HEADER_SIZE + 48] = bytes([color]) * 48
    at = cm.HEADER_SIZE + cm.MAX_RGB_SIZE
    h.buf[at : at + 32] = np.full(16, depth, np.uint16).tobytes()


def test_hp60c_drops_a_depth_that_stopped_while_the_colour_goes_on(monkeypatch):
    """깊이만 멈추면 치운 조각의 높이를 지금 것으로 읽는다 → 깊이 없음 (R20-F6)."""
    now = {"t": 100.0}
    monkeypatch.setattr(cm.time, "monotonic", lambda: now["t"])
    h = cm.HP60CCamera()
    h.buf = bytearray(cm.SHM_TOTAL)
    _bridge(h, 2, 10, 700)
    assert h.read()[1] is not None
    now["t"] += 0.1
    _bridge(h, 4, 11, 700)  # 컬러와 깊이가 따로 올 수 있다 — 잠깐은 그대로 쓴다
    assert h.read()[1] is not None
    now["t"] += cm.DEPTH_STUCK_S
    _bridge(h, 6, 12, 700)
    color, depth = h.read()
    assert color is not None and depth is None
    assert h.read()[1] is None  # 같은 프레임을 다시 읽어도
    now["t"] += 0.1
    _bridge(h, 8, 13, 701)  # 새 깊이가 오면 바로 쓴다
    assert h.read()[1][0, 0] == 701
    h.buf = None
