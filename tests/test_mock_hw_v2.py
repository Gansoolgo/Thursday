"""한방 v2 mock 팔 · 카메라 테스트 (작업 1.2). 실제 장치는 건드리지 않는다."""

from __future__ import annotations

import inspect
import threading
import time

import numpy as np
import pytest

from app.hw import robot
from app.hw.camera import USBCamera
from app.hw.mock_arm import MockSO101Arm
from app.hw.mock_camera import MockCamera
from app.hw.robot import JOINTS, SO101Arm


def _public(cls: type) -> set[str]:
    return {
        n
        for n, _ in inspect.getmembers(cls)
        if not n.startswith("_") and n not in ("recheck_temp", "bus")
    }


def _connected(role: str = "follower", **kw) -> MockSO101Arm:
    arm = MockSO101Arm("MOCK", role, **kw)
    assert arm.connect() == "연결됨"
    return arm


# ---------- 모양이 실제와 같다 ----------
def test_arm_has_all_public_names_of_so101arm():
    missing = _public(SO101Arm) - _public(MockSO101Arm)
    assert not missing, f"MockSO101Arm 에 없는 공개 이름: {sorted(missing)}"


def test_arm_has_same_attributes():
    arm = MockSO101Arm("MOCK", "leader")
    for name in ("port", "role", "arm_id", "status", "error", "stopped", "torque_on", "lock"):
        assert hasattr(arm, name), name
    assert arm.arm_id == "leader"
    assert MockSO101Arm("MOCK", arm_id="f1").arm_id == "f1"
    assert isinstance(arm.lock, type(threading.RLock()))
    with pytest.raises(ValueError):
        MockSO101Arm("MOCK", "other")


def test_camera_has_usbcamera_public_names():
    cam = MockCamera()
    for name in ("open", "read", "close"):
        assert callable(getattr(cam, name)) and callable(getattr(USBCamera, name))
    for name in ("status", "error", "index"):
        assert hasattr(cam, name), name


# ---------- 연결 · 읽기 ----------
def test_connect_sets_torque_by_role():
    assert _connected("follower").torque_on is True
    leader = _connected("leader")
    assert leader.torque_on is False
    assert leader.ok


def test_connect_fail():
    arm = MockSO101Arm("MOCK", fail_connect="캘리브레이션 필요")
    assert arm.connect() == "캘리브레이션 필요"
    assert not arm.ok and arm.error
    assert arm.read_joints() is None and arm.read_motors() is None


def test_reads_when_not_connected_are_none():
    arm = MockSO101Arm("MOCK")
    assert arm.read_joints() is None
    assert arm.read_motors() is None
    assert arm.read_torque() is None
    assert arm.torque(True) is False
    assert arm.move_joints([0] * 6) == "UNAVAILABLE"


def test_read_motors_temps():
    arm = _connected(temps_c=[30.0, 31.0, 32.0, 33.0, None, 90.0])
    ms = arm.read_motors()
    assert [m.name for m in ms] == JOINTS
    assert [m.temp_c for m in ms] == [30.0, 31.0, 32.0, 33.0, None, 90.0]
    assert all(m.load_pct == 0 and m.voltage_v == 12.0 for m in ms)
    assert [m.temp_c for m in _connected().read_motors()] == [30.0] * 6


def test_torque_and_read_torque():
    arm = _connected()
    assert arm.torque(False) is True
    assert arm.read_torque() is False
    assert arm.torque_motors == [0] * 6
    assert arm.torque(True) is True
    assert arm.read_torque() is True
    assert ("torque", False) in arm.calls


def test_fail_next_is_one_shot():
    arm = _connected()
    arm.fail_next("torque")
    assert arm.torque(False) is False
    assert arm.torque_on is True  # 실패했으니 안 바뀜
    assert arm.torque(False) is True
    arm.fail_next("read_joints")
    assert arm.read_joints() is None
    assert arm.read_joints() is not None


# ---------- 움직이기 ----------
def test_move_joints_success_and_clamp():
    arm = _connected()
    assert arm.move_joints([10, 20, 30, 40, 50, 60], speed_pct=30) == "SUCCESS"
    assert arm.read_joints() == [10.0, 20.0, 30.0, 40.0, 50.0, 60.0]
    arm.move_joints([500, 0, 0, 0, 0, 0], speed_pct=30)
    assert arm.read_joints()[0] == robot.JMAX[0]


def test_move_joints_leader_unavailable():
    assert _connected("leader").move_joints([0] * 6) == "UNAVAILABLE"


def test_move_joints_already_stopped_is_estop():
    arm = _connected()
    arm.stop()
    assert arm.move_joints([10] * 6) == "ESTOP"
    arm.release_stop()
    assert arm.move_joints([10] * 6) == "SUCCESS"


def test_move_joints_should_stop():
    arm = _connected()
    assert arm.move_joints([90, 0, 0, 0, 0, 0], should_stop=lambda: True) == "ESTOP"
    assert arm.stopped


def test_stop_during_move_joints_gives_estop():
    arm = _connected(step_s=0.01)
    out: list[str] = []
    t = threading.Thread(target=lambda: out.append(arm.move_joints([100, 90, 90, 90, 0, 0], 20)))
    t.start()
    time.sleep(0.1)
    assert t.is_alive(), "이동이 너무 빨리 끝남 — 테스트가 의미 없음"
    arm.stop()
    t.join(timeout=5)
    assert out == ["ESTOP"]
    assert ("stop",) in arm.calls
    assert arm.read_joints() != [100.0, 90.0, 90.0, 90.0, 0.0, 0.0]


def test_send_joints():
    arm = _connected()
    assert arm.send_joints([5, 6, 7, 8, 9, 10]) is True
    assert arm.read_joints() == [5.0, 6.0, 6.0, 6.0, 6.0, 6.0]  # 한 박자에 6° 까지만 (실제 팔)
    arm.stop()
    assert arm.send_joints([0] * 6) is False
    arm.release_stop()
    arm.teleop_reset()
    assert ("send_joints",) in arm.calls and ("teleop_reset",) in arm.calls


def test_leader_send_joints_is_false():
    assert _connected("leader").send_joints([0] * 6) is False


def test_stop_without_connection_is_ok():
    arm = MockSO101Arm("MOCK")
    arm.stop()
    assert arm.stopped
    arm.release_stop()
    assert not arm.stopped


def test_close_keeps_torque():
    arm = _connected()
    arm.close()
    assert arm.status == "연결 안 됨"
    assert arm.torque_on is True
    assert not arm.ok


# ---------- 카메라 ----------
def test_camera_open_read_close():
    cam = MockCamera(1, width=64, height=48)
    assert cam.read() == (None, None)
    assert cam.open() == "연결됨"
    rgb, depth = cam.read()
    assert depth is None
    assert rgb.dtype == np.uint8 and rgb.shape == (48, 64, 3)
    cam.close()
    assert cam.status == "연결 안 됨"
    assert cam.read() == (None, None)


def test_camera_frames_move():
    cam = MockCamera(width=64, height=48)
    cam.open()
    a, _ = cam.read()
    b, _ = cam.read()
    assert not np.array_equal(a, b)


def test_camera_fail_open():
    cam = MockCamera(fail_open=True)
    assert cam.open() == "연결 실패"
    assert cam.error
    assert cam.read() == (None, None)


def test_camera_set_frame():
    cam = MockCamera(width=8, height=4)
    cam.open()
    img = np.full((4, 8, 3), 77, np.uint8)
    cam.set_frame(img)
    rgb, _ = cam.read()
    assert np.array_equal(rgb, img)


# ---------------- 코덱스 리뷰 R4 (B1) ----------------
def test_send_joints_moves_at_most_one_beat_from_the_previous_goal():
    """[R4-F6] 원격조작 한 박자는 이전 목표에서 6° 까지만, teleop_reset 은 다시 시작."""
    arm = _connected()
    arm.send_joints([30] * 6)
    assert arm.read_joints()[0] == 6.0
    arm.send_joints([30] * 6)
    assert arm.read_joints()[0] == 12.0
    arm.teleop_reset()
    arm.send_joints([0] * 6)  # 지금 위치(12°)에서 출발해 6° 만 다가간다
    assert arm.read_joints()[0] == 6.0


def test_move_joints_fails_when_the_start_pose_cannot_be_read():
    """[R4-F7] 실제 팔처럼 시작 자세를 읽지 못하면 움직이지 않고 FAILED."""
    arm = _connected()
    arm.fail_next("read_joints")
    assert arm.move_joints([5] * 6) == "FAILED"
    assert arm.read_joints() == [0.0] * 6


def test_joints_do_not_change_after_stop_returns_even_if_should_stop_was_slow():
    """[R4-F5] 정지 검사와 값 갱신 사이에 stop() 이 끝났다면 그 걸음은 적용되지 않는다."""
    arm = _connected()
    entered, gate, out = threading.Event(), threading.Event(), []

    def slow_check():
        entered.set()
        gate.wait(2)
        return False

    t = threading.Thread(
        target=lambda: out.append(arm.move_joints([1, 0, 0, 0, 0, 0], 100, should_stop=slow_check))
    )
    t.start()
    assert entered.wait(2)
    arm.stop()
    gate.set()
    t.join(2)
    assert out == ["ESTOP"] and arm.read_joints()[0] == 0.0
