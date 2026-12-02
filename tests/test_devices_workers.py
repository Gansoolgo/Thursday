"""장치 일꾼 스레드 테스트 (Issue #96) — 화면은 장치를 기다리지 않고, 원격조작은 화면과 따로 돈다.

실제 장치 대신 느린 가짜 카메라 · 팔을 쓴다 (tests 안에서만, AGENTS.md 3번).
"""

import time

import numpy as np

from app.hw import robot as rb
from app.ui import devices as dv


class SlowCam:
    """read() 한 번에 0.1초 걸리는 카메라 (USB 가 다음 프레임을 기다리는 것처럼)."""

    status = "연결됨"

    def __init__(self):
        self.n = 0
        self.closed = False

    def read(self):
        time.sleep(0.1)
        self.n += 1
        return np.full((4, 4, 3), self.n, np.uint8), None

    def close(self):
        self.closed = True


class FakeArm:
    ok = True

    def __init__(self, role="leader", start=0.0):
        self.role, self.stopped = role, False
        self.pos = [start] * 6
        self.reads = 0
        self.sent = []

    def read_joints(self):
        self.reads += 1
        return list(self.pos)

    def send_joints(self, j):
        self.sent.append(list(j))
        return True


def _wait(cond, timeout=2.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_camera_worker_keeps_latest_without_blocking():
    w = dv.CamWorker(SlowCam())
    w.start()
    try:
        assert _wait(lambda: w.latest()[0] is not None)
        t0 = time.perf_counter()
        for _ in range(20):
            rgb, depth = w.latest()
        assert time.perf_counter() - t0 < 0.05  # 20번 가져와도 기다리지 않음
        first = int(rgb[0, 0, 0])
        assert _wait(lambda: int(w.latest()[0][0, 0, 0]) > first)  # 계속 새 화면
    finally:
        w.stop()


def test_arm_worker_reads_in_background_and_caches():
    a = FakeArm()
    w = dv.ArmWorker(a, hz=50)
    w.start()
    try:
        assert _wait(lambda: w.joints() is not None)
        reads = a.reads
        for _ in range(100):
            w.joints()  # 화면이 100번 물어도
        assert a.reads - reads < 10  # 장치는 일꾼만 읽음
        a.pos = [5.0] * 6
        assert _wait(lambda: w.joints() == [5.0] * 6)
    finally:
        w.stop()


def test_teleop_runs_fast_and_stops_on_flag_or_estop():
    lead, fol = FakeArm("leader", 3.0), FakeArm("follower")
    flags = {"on": True}
    t = dv.TeleopWorker(lambda: lead.read_joints(), fol, lambda: flags["on"], hz=30)
    t.start()
    try:
        time.sleep(1.0)
        n = len(fol.sent)
        assert n >= 20  # 화면(4번/초)과 따로 약 30번/초
        assert fol.sent[-1] == rb.clamp([3.0] * 6)
        flags["on"] = False
        time.sleep(0.2)
        n_off = len(fol.sent)
        time.sleep(0.3)
        assert len(fol.sent) == n_off  # 끄면 더 안 보냄
        flags["on"] = True
        fol.stopped = True  # ■ 정지
        time.sleep(0.3)
        assert len(fol.sent) == n_off
    finally:
        t.stop()


class MovingLeader(FakeArm):
    """사람이 계속 움직이는 리더: 읽을 때마다 시간에 따라 값이 바뀜."""

    def __init__(self):
        super().__init__("leader")
        self.t0 = time.perf_counter()

    def read_joints(self):
        self.reads += 1
        x = round((time.perf_counter() - self.t0) * 20.0, 3)  # 초당 20도
        return [x] * 6


def test_teleop_reads_leader_every_tick_without_repeats():
    """#110: 매 박자 리더를 직접 읽어 보냄 → 반복 · 건너뛰기 없음, 초당 약 60번."""
    reg = dv.registry()
    lead, fol = MovingLeader(), FakeArm("follower")
    reg.arms["leader_a"], reg.arms["follower_a"] = lead, fol
    try:
        dv.teleop_set("a", True)
        time.sleep(1.0)
        dv.teleop_set("a", False)
        sent = [s[0] for s in fol.sent]
        assert len(sent) >= 45  # 초당 약 60번 (테스트 PC 여유 두고)
        assert lead.reads >= len(sent)  # 보낼 때마다 리더를 새로 읽음 (캐시 아님)
        steps = [b - a for a, b in zip(sent, sent[1:], strict=False)]
        assert all(s > 0 for s in steps)  # 같은 값 두 번 보내지 않음
        assert max(steps) < 3 * (sum(steps) / len(steps))  # 두세 칸 건너뛰기 없음
    finally:
        dv.teleop_set("a", False)
        w = reg.teleop_workers.pop("a", None)
        if w is not None:
            w.stop()
        reg.arms.pop("leader_a", None)
        reg.arms.pop("follower_a", None)
        reg.teleop.pop("a", None)


class TorqueArm(FakeArm):
    def __init__(self, role):
        super().__init__(role)
        self.torque_calls, self.stop_calls = [], 0
        self.torque_on = role == "follower"

    def torque(self, on):
        self.torque_calls.append(on)
        self.torque_on = on
        return True

    def stop(self):
        self.stop_calls += 1
        self.stopped = True


def _put_arms():
    reg = dv.registry()
    arms = {k: TorqueArm("leader" if k.startswith("leader") else "follower") for k in dv.ARM_SLOTS}
    for k, a in arms.items():
        reg.arms[k] = a
    return reg, arms


def _clear(reg):
    for k in dv.ARM_SLOTS:
        reg.arms.pop(k, None)
    reg.teleop.clear()


def test_estop_frees_leaders_and_holds_followers():
    """#116: ■ 정지 → 리더 토크 풀기 (사람이 자유롭게), 팔로워는 그 자리 유지(토크 그대로)."""
    reg, arms = _put_arms()
    try:
        dv.stop_all()
        assert arms["leader_a"].torque_calls == [False] and arms["leader_b"].torque_calls == [False]
        assert arms["follower_a"].stop_calls == 1 and arms["follower_a"].torque_calls == []
    finally:
        _clear(reg)


def test_set_torque_and_follower_off_turns_teleop_off():
    reg, arms = _put_arms()
    try:
        reg.teleop["a"] = True
        assert dv.set_torque("leader_a", True) is True and arms["leader_a"].torque_on is True
        assert dv.set_torque("follower_a", False) is True
        assert arms["follower_a"].torque_on is False
        assert not reg.teleop.get("a")  # 팔로워 토크를 풀면 그 쌍 원격조작은 꺼짐
        assert dv.set_torque("없는자리", True) is False
    finally:
        _clear(reg)


def test_teleop_toggle_kept_when_person_turns_it_on():
    """#119: 사람이 원격조작 토글을 켠 순간에는 지우지 않는다 (#117 버그: 켜자마자 꺼짐)."""
    from app.ui import views

    reg = dv.registry()
    ss = {"tele_a": True}  # 사람이 방금 켬 — 아직 reg.teleop["a"] 는 False
    views.sync_teleop_toggles(ss, reg, estop=False)
    assert ss.get("tele_a") is True


def test_teleop_toggle_cleared_after_estop_or_follower_torque_off():
    """■ 정지 · 팔로워 토크 풀기 뒤에는 토글을 꺼서 '정지 풀기' 해도 저절로 안 켜짐 (#117 의도)."""
    from app.ui import views

    reg, arms = _put_arms()
    try:
        ss = {"tele_a": True, "tele_b": True}
        views.sync_teleop_toggles(ss, reg, estop=False)
        dv.stop_all()  # 시스템이 원격조작을 끔
        views.sync_teleop_toggles(ss, reg, estop=False)
        assert "tele_a" not in ss and "tele_b" not in ss
        ss["tele_a"] = True  # 다시 켬
        views.sync_teleop_toggles(ss, reg, estop=False)
        assert ss.get("tele_a") is True
        dv.set_torque("follower_a", False)  # 팔로워 토크 풀기도 원격조작을 끔
        views.sync_teleop_toggles(ss, reg, estop=False)
        assert "tele_a" not in ss
        ss["tele_b"] = True
        views.sync_teleop_toggles(ss, reg, estop=True)  # 정지 중이면 늘 끔
        assert "tele_b" not in ss
    finally:
        _clear(reg)


def test_arm_worker_refreshes_real_torque_state():
    """12/02: 화면 토크 상태가 기억한 값이라 틀렸음 → 일꾼이 모터에서 실제 값을 읽어 둔다."""

    class TqArm(FakeArm):
        def __init__(self):
            super().__init__("follower")
            self.tq_reads = 0
            self.torque_on = False  # 화면이 기억한 값 (틀림)

        def read_torque(self):
            self.tq_reads += 1
            self.torque_on = True  # 실제 모터는 켜져 있음
            return True

    arm = TqArm()
    w = dv.ArmWorker(arm, hz=50)
    w.start()
    try:
        assert _wait(lambda: arm.tq_reads >= 1)
        assert arm.torque_on is True
        time.sleep(0.3)
        assert arm.tq_reads == 1  # 관절은 50번/초, 토크는 1초에 한 번만
    finally:
        w.stop()
        w.join(timeout=1)
