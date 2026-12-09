"""앱을 켤 때 장치를 다 연결 (config connect_at_start, 12/09 재석 결정 — 준비 상태 R).

화면 서버 start() 가 "다 연결해 줘" 와 같은 길(run_app connect_all)로 연결하고, 끝난 뒤 준비
점검을 시작한다. 연결만 하고 팔은 움직이지 않는다. mock 팔 · 카메라, 실제 로봇 없음.
"""

import threading

import pytest

from app.core import brain as br
from app.core import config_v2 as cv
from app.hw import hub as hb
from app.hw import robot as rb
from app.hw.mock_arm import MockSO101Arm
from app.hw.mock_camera import MockCamera
from app.ui.v2.server import ScreenServer
from tests.test_standby_v2 import FOLDED_1, GOAL_1, Clock, World, make_hub


def brain(hub, said, **cfg):
    clock = Clock()
    b = br.Brain(
        hub,
        World().parts(),
        config=cv.from_dict({"standby": {"follower_1": list(GOAL_1)}, **cfg}),
        speak=said.append,
        clock=clock,
        spawn=lambda fn: fn(),
    )
    b.eyes([], t=clock.t)
    return b


def start(b):
    s = ScreenServer(b, tick_s=None)
    s.start()
    if s._connect_thread is not None:
        s._connect_thread.join(10)
    return s


def test_config_key_loads_and_the_repo_turns_it_on():
    assert cv.from_dict(None).connect_at_start is False  # 기본은 꺼짐 (예전 동작)
    assert cv.from_dict({"connect_at_start": True}).connect_at_start is True
    assert cv.load().connect_at_start is True  # config/hanbang_v2.yaml
    with pytest.raises(ValueError, match="connect_at_start"):
        cv.from_dict({"connect_at_start": "네"})


def test_start_connects_everything_then_starts_the_ready_check(tmp_path):
    said: list = []
    hub = make_hub(tmp_path, joints=FOLDED_1, cameras={"top": "usb:0"})
    try:
        b = brain(hub, said, connect_at_start=True)
        assert hub.status()["arms"]["follower_a"]["ok"] is False
        s = start(b)
        st = hub.status()
        assert st["arms"]["follower_a"]["ok"] and st["cams"]["top"]["ok"]
        assert s.connect_error is None and b.ready_t0 is not None
        assert b.question is None  # 접힌 팔은 "대기 자세로 옮길까요?" 를 묻지 않는다 (R3)
        assert not hub.busy() and hub.arms["follower_a"].read_joints() == FOLDED_1  # 안 움직임
    finally:
        hub.close()


def test_without_the_setting_nothing_connects(tmp_path):
    said: list = []
    hub = make_hub(tmp_path, joints=FOLDED_1, cameras={"top": "usb:0"})
    try:
        b = brain(hub, said)
        s = start(b)
        assert s._connect_thread is None and b.ready_t0 is not None
        assert hub.status()["arms"]["follower_a"]["ok"] is False
    finally:
        hub.close()


def two_arm_hub(tmp_path, arm_cls=MockSO101Arm):
    return hb.Hub(
        arm_factory=lambda port, role, arm_id: arm_cls(
            port, role, arm_id, joints=FOLDED_1 if role == "follower" else None
        ),
        cam_factory=lambda src: MockCamera(),
        find_ports=lambda: [rb.PortInfo("P1", "가짜"), rb.PortInfo("P2", "가짜")],
        devices={
            "robots": {
                "follower_a": {"port": "P1", "id": "follower_1"},
                "follower_b": {"port": "P2", "id": "follower_2"},
            },
            "cameras": {},
        },
        names_path=tmp_path / "names.yaml",
        pairs_path=tmp_path / "pairs.yaml",
        arm_hz=100.0,
        temp_s=0.05,
    )


def test_p1_a_stop_during_connect_all_keeps_the_other_arms_off(tmp_path):
    """연결하는 사이 ■ 정지가 눌리면 그 팔은 그 자리에 세우고 남은 팔은 열지 않는다 (Codex P1-2)."""
    box: dict = {}

    class StopWhileConnecting(MockSO101Arm):
        def connect(self):
            got = super().connect()
            if self.port == "P1":
                box["failed"] = box["hub"].stop_all()  # 첫 팔을 여는 중에 ■ (그 팔은 아직 목록 밖)
            return got

    hub = two_arm_hub(tmp_path, StopWhileConnecting)
    box["hub"] = hub
    try:
        out = {r["slot"]: r for r in hub.connect_all()}
        assert hub.arms["follower_a"].ok and hub.arms["follower_a"].stopped  # 정지 적용
        assert hub.arm("follower_b") is None  # 정지 뒤 남은 팔은 열지 않음
        assert not out["follower_b"]["ok"] and "정지" in out["follower_b"]["msg"]
        assert hub.release_all().ok and not hub.arms["follower_a"].stopped  # 풀면 같이 풀림
    finally:
        hub.close()


def test_p1_nothing_opens_after_the_hub_starts_closing(tmp_path):
    hub = two_arm_hub(tmp_path)
    hub.close()
    assert not hub.connect_arm("follower_a", "P1").ok
    assert not hub.connect_cam("top", "usb:0").ok
    assert all(not r["ok"] for r in hub.connect_all() if r["slot"].startswith("follower"))
    assert hub.arm("follower_a") is None and hub.cam("top") is None


def test_p1_shutdown_waits_for_the_start_connect_and_skips_the_ready_check(tmp_path):
    """켤 때 연결이 도는 중에 끄면 끝나기를 기다리고, 준비 점검은 하지 않는다 (Codex P1-6)."""
    said: list = []
    hub = make_hub(tmp_path, joints=FOLDED_1)
    gate, entered = threading.Event(), threading.Event()
    try:
        b = brain(hub, said, connect_at_start=True)
        real = b.run_app

        def slow(cmd):
            entered.set()
            gate.wait(5)
            return real(cmd)

        b.run_app = slow
        s = ScreenServer(b, tick_s=None)
        s.start()
        assert entered.wait(5)
        t = s._connect_thread
        s.SHUTDOWN_JOIN_S = 0.2
        threading.Timer(0.05, gate.set).start()
        s.shutdown()
        t.join(5)
        assert not t.is_alive() and b.closing
        assert b.ready_t0 is None  # 끄는 중이라 준비 점검을 시작하지 않음
        hub.close()
        assert hub.arm("follower_a") is None  # 닫은 뒤 새로 열린 팔 없음
    finally:
        gate.set()
        hub.close()


def test_r2_f2_a_stop_between_the_check_and_the_connect_keeps_it_closed(tmp_path, monkeypatch):
    """모두 연결이 확인한 뒤 · 팔을 열기 전에 ■ 가 눌려도 그 팔은 열지 않는다 (재검토 F2)."""
    hub = two_arm_hub(tmp_path)
    real = hub.robot_default

    def stop_then(slot):
        if slot == "follower_b":
            hub.stop_all()  # 포트를 고르는 사이 ■
        return real(slot)

    monkeypatch.setattr(hub, "robot_default", stop_then)
    try:
        out = {r["slot"]: r for r in hub.connect_all()}
        assert hub.arm("follower_a") is not None and hub.arm("follower_b") is None
        assert not out["follower_b"]["ok"] and "정지" in out["follower_b"]["msg"]
    finally:
        hub.close()


def test_r2_new_an_arm_that_cannot_be_stopped_is_dropped_and_reported(tmp_path):
    """정지 중 연결된 팔에 정지를 걸지 못하면 연결을 끊고 정지 실패로 남긴다 (재검토 NEW)."""

    class NoStop(MockSO101Arm):
        def stop(self):
            self.error = "버스 오류"
            return False

    hub = two_arm_hub(tmp_path, NoStop)
    try:
        hub.stop_all()
        r = hub.connect_arm("follower_a", "P1", "follower_1")
        assert not r.ok and "정지" in r.msg
        assert hub.arm("follower_a") is None and "follower_a" in hub.stop_failed
    finally:
        hub.close()


def test_r2_f6_begin_close_stops_the_rest_of_the_start_connect(tmp_path):
    """켤 때 첫 팔을 여는 중에 끄기를 시작하면 남은 팔은 열지 않는다 (재검토 F6)."""
    gate, entered = threading.Event(), threading.Event()

    class Slow(MockSO101Arm):
        def connect(self):
            if self.port == "P1":
                entered.set()
                gate.wait(5)
            return super().connect()

    said: list = []
    hub = two_arm_hub(tmp_path, Slow)
    try:
        b = brain(hub, said, connect_at_start=True)
        s = ScreenServer(b, tick_s=None)
        s.start()
        assert entered.wait(5)
        s.begin_close()
        assert hub.closed and b.closing
        gate.set()
        s._connect_thread.join(5)
        assert hub.arm("follower_b") is None and b.ready_t0 is None
    finally:
        gate.set()
        hub.close()


def test_a_failed_connect_still_starts_the_ready_check(tmp_path):
    said: list = []
    hub = make_hub(tmp_path, joints=FOLDED_1, cameras={"top": "usb:99"}, cam_fail=True)
    try:
        b = brain(hub, said, connect_at_start=True)
        start(b)
        assert b.ready_t0 is not None
        assert hub.status()["arms"]["follower_a"]["ok"]  # 카메라가 안 돼도 팔은 연결
        assert not hub.busy()
    finally:
        hub.close()
