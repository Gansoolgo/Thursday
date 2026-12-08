"""손목 자동 촬영의 관절 읽기 (wrist_align_check.JointReader): 모터에 안 쓰는지 (팔 없음)."""

import pytest

pytest.importorskip("cv2")

from spikes import wrist_align_check as wc  # noqa: E402


class FakeBus:
    def __init__(self):
        self.calls = []

    def sync_read(self, name, *a, **k):
        self.calls.append(("sync_read", name))
        return {
            n: 1.234
            for n in (
                "shoulder_pan",
                "shoulder_lift",
                "elbow_flex",
                "wrist_flex",
                "wrist_roll",
                "gripper",
            )
        }

    def disconnect(self, disable_torque=True):
        self.calls.append(("disconnect", disable_torque))

    def __getattr__(self, name):  # write · enable_torque · disable_torque 등 다른 것은 부르면 실패
        raise AssertionError(f"모터에 쓰는 함수 호출: {name}")


def reader():
    r = object.__new__(wc.JointReader)
    r.bus, r.port = FakeBus(), "COM0"
    return r


def test_read_only_reads_position():
    r = reader()
    assert r.read() == [1.23] * 6
    assert r.bus.calls == [("sync_read", "Present_Position")]


def test_close_keeps_torque():
    r = reader()
    r.close()
    assert r.bus.calls == [("disconnect", False)]


def test_capture_args():
    import argparse

    seen = {}

    def fake(a):
        seen.update(vars(a))
        return 0

    old = wc.cmd_capture
    wc.cmd_capture = fake
    try:
        assert wc.main(["capture", "--arm", "follower_2", "--no-joints"]) == 0
    finally:
        wc.cmd_capture = old
    assert seen["arm"] == "follower_2" and seen["no_joints"] and seen["still_s"] == 1.0
    assert isinstance(argparse.Namespace(**seen), argparse.Namespace)


def test_reader_keeps_torque_on_cleanup(monkeypatch):
    """SOFollower 가 지워질 때 토크를 끄지 않게 설정하고, 객체를 들고 있는지."""
    import lerobot.robots.so_follower as sf

    from app.hw import robot as rb

    made = {}

    class FakeFollower:
        def __init__(self, cfg):
            made["cfg"] = cfg
            self.bus = FakeConnectBus()

    class FakeConnectBus(FakeBus):
        def connect(self, handshake=True):
            self.calls.append(("connect", handshake))

    monkeypatch.setattr(sf, "SOFollower", FakeFollower)
    monkeypatch.setattr(rb, "find_ports", lambda: [rb.PortInfo("COM9", "x", "5B3D041258")])
    r = wc.JointReader("follower_1")
    assert made["cfg"].disable_torque_on_disconnect is False
    assert r.dev.bus is r.bus and r.port == "COM9"
    assert r.bus.calls == [("connect", True)]
