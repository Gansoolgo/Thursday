"""비상 정지 시험용 왕복 동작 (firmware/pico_estop/tools/motion_test.py) — 장치 없이."""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "firmware" / "pico_estop" / "tools"))
import motion_test as mt  # noqa: E402


def test_packet_checksum_matches_feetech():
    # 모터 1 현재 위치 읽기: FF FF 01 04 02 38 02 BE
    assert mt.read_packet(1, 56, 2) == bytes.fromhex("ffff0104023802be")


def test_speed_never_zero_and_capped():
    assert mt.clamp_speed(0) == mt.SPEED_MIN  # 0 은 최고 속도라 금지
    assert mt.clamp_speed(-5) == mt.SPEED_MIN
    assert mt.clamp_speed(5000) == mt.SPEED_MAX
    assert mt.clamp_speed(200) == 200


def test_goal_packet_layout():
    pkt = mt.goal_packet([0, 4095, 2048, 5000, -3, 100], speed=0)
    assert pkt[:3] == b"\xff\xff\xfe" and pkt[4] == 0x83
    assert pkt[5] == mt.ADDR_GOAL and pkt[6] == 6
    rows = pkt[7:-1]
    assert len(rows) == 6 * 7
    got = []
    for i in range(6):
        r = rows[i * 7 : i * 7 + 7]
        assert r[0] == i + 1
        got.append(r[1] | r[2] << 8)
        assert r[3:5] == b"\x00\x00"  # 시간 0
        assert (r[5] | r[6] << 8) == mt.SPEED_MIN  # 속도 0 → 최소로
    assert got == [0, 4095, 2048, 4095, 0, 100]  # 범위 밖은 자름
    assert mt.checksum(pkt[2:-1]) == pkt[-1]


def test_torque_packet_only_zero_or_one():
    for on, v in ((True, 1), (False, 0)):
        pkt = mt.torque_packet(on)
        assert pkt[5] == mt.ADDR_TORQUE and pkt[6] == 1
        vals = pkt[7:-1][1::2]
        assert set(vals) == {v}  # 128(중앙값 재보정)은 나올 수 없음


def test_reach_and_timeout_helpers():
    assert mt.max_error([10, 20], [12, 50]) == 30
    # 가장 먼 모터 400 스텝, 속도 200 → 2초 × 2 + 2
    assert mt.travel_timeout([0, 0, 0, 0, 0, 0], [400, 0, 0, 0, 0, 0], 200) == 6.0
    assert mt.pose_text(None) == "저장 안 됨"
    assert mt.pose_text([1, 2, 3, 4, 5, 6]).startswith("pan 1 · lift 2")


class FakeBus:
    """목표를 쓰면 다음 읽기에 바로 도착한 것처럼 동작."""

    def __init__(self, pos):
        self.pos = list(pos)
        self.torque = [1] * 6
        self.writes = []

    def positions(self):
        return list(self.pos)

    def torque_states(self):
        return list(self.torque)

    def write(self, pkt):
        self.writes.append(pkt)
        if pkt[5] == mt.ADDR_GOAL:
            rows = pkt[7:-1]
            self.pos = [rows[i * 7 + 1] | rows[i * 7 + 2] << 8 for i in range(6)]

    def close(self):
        pass


def make_worker(stopped):
    w = mt.MotionWorker(lambda: "COMX", lambda: stopped["v"])
    w._bus = FakeBus([1000] * 6)
    return w


def wait_events(w, want, timeout=3.0):
    seen, t0 = [], time.time()
    while time.time() - t0 < timeout:
        try:
            seen.append(w.events.get(timeout=0.05))
        except Exception:
            continue
        if any(want in text for _, text in seen):
            return seen
    raise AssertionError(f"'{want}' 기다리다 끝남: {seen}")


def test_round_trip_ends_on_estop_and_stops_writing(monkeypatch):
    monkeypatch.setattr(mt, "DWELL_S", 0.05)
    stopped = {"v": False}
    w = make_worker(stopped)
    w.poses = [[1000] * 6, [1200] * 6]
    w.start()
    wait_events(w, "왕복 시작")
    time.sleep(0.3)  # 몇 번 오가게
    stopped["v"] = True  # 비상 정지
    seen = wait_events(w, "비상 정지 → 왕복 끝냄")
    assert any("0 스텝" in t for _, t in seen)
    n = len(w._bus.writes)
    time.sleep(0.2)
    assert len(w._bus.writes) == n  # 정지 뒤로는 아무것도 안 씀
    stopped["v"] = False  # 풀어도 저절로 다시 움직이지 않음
    time.sleep(0.2)
    assert len(w._bus.writes) == n and not w.running


def test_refuses_without_poses_torque_or_when_stopped():
    stopped = {"v": False}
    w = make_worker(stopped)
    w.start()
    wait_events(w, "자세 1 · 자세 2 를 먼저")
    w.poses = [[1000] * 6, [1100] * 6]
    w._bus.torque = [1, 1, 0, 1, 1, 1]
    w.start()
    wait_events(w, "토크가 꺼진 모터")
    stopped["v"] = True
    w.start()
    wait_events(w, "정지 상태")
    w.torque(True)
    wait_events(w, "토크 명령이 막힘")
    assert w._bus.writes == []


def test_torque_on_sets_goal_to_present_first():
    stopped = {"v": False}
    w = make_worker(stopped)
    w._bus.pos = [1111] * 6
    w.torque(True)
    wait_events(w, "토크 켬")
    first, second = w._bus.writes
    assert first[5] == mt.ADDR_GOAL and first[8] | first[9] << 8 == 1111
    assert second[5] == mt.ADDR_TORQUE
