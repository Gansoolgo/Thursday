"""비상 정지 시험용 왕복 동작 (firmware/pico_estop/tools/motion_test.py) — 장치 없이."""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "firmware" / "pico_estop" / "tools"))
import motion_test as mt  # noqa: E402
import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _no_real_files(monkeypatch, tmp_path):
    """실제 자세 파일 · 기록 폴더를 건드리지 않게."""
    monkeypatch.setattr(mt, "POSES_FILE", tmp_path / "poses.json")
    monkeypatch.setattr(mt, "TRACE_DIR", tmp_path / "trace")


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

    def position(self, idx):
        return self.pos[idx]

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


def test_round_trip_ends_on_estop_and_stops_writing(monkeypatch, tmp_path):
    monkeypatch.setattr(mt, "DWELL_S", 0.05)
    monkeypatch.setattr(mt, "AFTER_STOP_S", 0.1)
    monkeypatch.setattr(mt, "TRACE_DIR", tmp_path)
    stopped = {"v": False}
    w = make_worker(stopped)
    w.poses = [[1000] * 6, [1200] * 6]
    w.start()
    wait_events(w, "왕복 시작")
    time.sleep(0.3)  # 몇 번 오가게
    stopped["v"] = True  # 비상 정지
    seen = wait_events(w, "위치 기록 저장")
    assert any(t.startswith("제동 (shoulder_pan") for _, t in seen)  # 노트북이 본 때 기준
    assert len(list(tmp_path.glob("*.csv"))) == 1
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
    wait_events(w, "토크 명령을 보내지 않음")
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


def test_main_motor_and_interp():
    assert mt.main_motor([1618, 1776, 2094], [2753, 1782, 2088]) == 0
    tr = [(0.0, 100), (1.0, 200)]
    assert mt.interp(tr, 0.5) == 150
    assert mt.interp(tr, -1) == 100 and mt.interp(tr, 9) == 200


def test_analyze_brake():
    # 1000 스텝/초로 가다가 t=1.0 에 정지 신호, 20 스텝 더 가서 섬 (2017 은 3 안)
    tr = [(i / 100, 1000 + i * 10) for i in range(101)]  # 0~1.0초: 1000 → 2000
    tr += [(1.01, 2010), (1.02, 2017), (1.03, 2020), (1.04, 2021), (1.2, 2020), (1.5, 2020)]
    r = mt.analyze_brake(tr, 1.0)
    assert r["final"] == 2020
    assert r["at_stop"] == 2000 and r["dist"] == 20
    assert abs(r["deg"] - 20 * 360 / 4096) < 1e-9
    assert abs(r["settle_s"] - 0.02) < 1e-9  # 1.01(2010) 이 마지막으로 3 넘게 벗어남 → 다음 1.02
    assert abs(r["speed"] - 1000) < 1
    assert r["peak"] == 21 and abs(r["peak_s"] - 0.04) < 1e-9  # 2021 @ 1.04


def test_analyze_brake_already_still():
    tr = [(0.0, 500), (0.5, 500), (1.0, 501), (1.5, 500)]
    r = mt.analyze_brake(tr, 0.6)
    assert r["dist"] < 1 and r["settle_s"] == 0 and r["speed"] == 0


def test_poses_file_roundtrip_and_bad_values(tmp_path):
    f = tmp_path / "poses.json"
    assert mt.load_poses(f) == [None, None]  # 파일 없음
    a, b = [1513, 1793, 2051, 2901, 1822, 2003], [2678, 1794, 2051, 2900, 1822, 2003]
    assert mt.save_poses(f, [a, b])
    assert mt.load_poses(f) == [a, b]
    f.write_text('{"follower_1": [[1, 2, 3], [0, 0, 0, 0, 0, 9999]]}', encoding="utf-8")
    assert mt.load_poses(f) == [None, None]  # 길이 · 범위가 틀리면 버림
    f.write_text("not json", encoding="utf-8")
    assert mt.load_poses(f) == [None, None]


def test_save_pose_writes_file(monkeypatch, tmp_path):
    f = tmp_path / "poses.json"
    monkeypatch.setattr(mt, "POSES_FILE", f)
    w = mt.MotionWorker(lambda: "COMX", lambda: False)
    assert w.poses == [None, None]
    w._bus = FakeBus([1234] * 6)
    w.save_pose(1)
    wait_events(w, "자세 2 저장")
    assert mt.load_poses(f) == [None, [1234] * 6]


def test_triangle_and_setpoint_stay_between_poses():
    assert [mt.triangle(x) for x in (0, 0.5, 1, 1.5, 2, 2.25)] == [0, 0.5, 1, 0.5, 0, 0.25]
    a, b = [1000, 2000], [2000, 1000]
    assert mt.stream_setpoint(a, b, 0.5) == [1500, 1500]
    assert mt.stream_setpoint(a, b, 7) == b and mt.stream_setpoint(a, b, -3) == a


class PicoLikeBus(FakeBus):
    """정지 중에는 쓰기를 막는 (Pico 흉내) 가짜 버스."""

    def __init__(self, pos, stopped):
        super().__init__(pos)
        self.stopped = stopped
        self.blocked = 0

    def write(self, pkt):
        if self.stopped["v"]:
            self.blocked += 1
            return
        super().write(pkt)


def test_stream_keeps_sending_during_stop_and_holds_on_release(monkeypatch):
    stopped = {"v": False}
    bus = PicoLikeBus([1000] * 6, stopped)
    w = mt.MotionWorker(lambda: "COMX", lambda: stopped["v"], blocked_count=lambda: bus.blocked)
    w._bus = bus
    w.poses = [[1000] * 6, [1400] * 6]
    w.stream = True
    w.start()
    wait_events(w, "계속 보내기 시작")
    time.sleep(0.15)
    stopped["v"] = True  # 비상 정지
    wait_events(w, "그래도 계속 보냄")
    frozen = list(bus.pos)
    time.sleep(0.3)
    assert bus.blocked >= 5  # 노트북은 계속 보냈고 Pico(가짜)가 막음
    assert bus.pos == frozen  # 팔은 그대로
    stopped["v"] = False  # 풀기
    seen = wait_events(w, "막기 시험 끝 (풀림)")
    text = " ".join(t for _, t in seen)
    assert "Pico 가 막은 쓰기" in text
    n = len(bus.writes)
    last = bus.writes[-1]
    assert last[5] == mt.ADDR_GOAL  # 풀린 뒤 보낸 것은 '지금 위치에 서기' 하나뿐
    assert [last[8 + i * 7] | last[9 + i * 7] << 8 for i in range(6)] == frozen
    time.sleep(0.2)
    assert len(bus.writes) == n and not w.running  # 그 뒤로 저절로 안 움직임


def test_board_port_by_serial(tmp_path):
    from types import SimpleNamespace as NS

    serials = {"follower_1": "AAA1", "follower_2": "BBB2"}
    p1, p2 = NS(device="COM7", serial_number="aaa1"), NS(device="COM3", serial_number="BBB2")
    other = NS(device="COM11", serial_number="117B")
    assert mt.find_board_port([other, p2], serials) == ("follower_2", "COM3")
    assert mt.find_board_port([p2, p1], serials) == ("follower_1", "COM7")  # 팔로워 1 먼저
    assert mt.find_board_port([other], serials) is None
    y = tmp_path / "devices.yaml"
    y.write_text(
        'arms:\n  follower_a: {port: null, id: follower_1, serial: "ABC123"}\n'
        '  leader_a:   {port: null, id: leader_1,   serial: "LLL"}\n'
        '  follower_b: {port: null, id: follower_2, serial: "DEF456"}\n',
        "utf-8",
    )
    assert mt.board_serials(y) == {"follower_1": "ABC123", "follower_2": "DEF456"}
    assert mt.board_serials(tmp_path / "none.yaml") == mt.FOLLOWER_SERIALS


def test_software_stop_holds_at_current_position(monkeypatch):
    """직접 모드: 정지를 보면 이 프로그램이 위치를 읽어 '목표 = 현재' 를 보낸다."""
    monkeypatch.setattr(mt, "AFTER_STOP_S", 0.1)
    monkeypatch.setattr(mt, "DWELL_S", 0.01)

    class SlowBus(FakeBus):
        """목표를 쓰면 한 번 읽을 때마다 5 스텝씩 다가감 (움직이는 중)."""

        def __init__(self, pos):
            super().__init__(pos)
            self.goal = list(pos)

        def write(self, pkt):
            self.writes.append(pkt)
            if pkt[5] == mt.ADDR_GOAL:
                rows = pkt[7:-1]
                self.goal = [rows[i * 7 + 1] | rows[i * 7 + 2] << 8 for i in range(6)]

        def position(self, idx):
            time.sleep(0.002)  # 읽기 한 번 2ms → 2000 스텝 가는 데 약 0.8초
            self.pos = [
                p + max(-5, min(5, g - p)) for p, g in zip(self.pos, self.goal, strict=True)
            ]
            return self.pos[idx]

    state = {"stop": False, "t": None}
    w = mt.MotionWorker(lambda: "COMX", lambda: state["stop"], lambda: state["t"])
    w.software_stop = True
    bus = SlowBus([1000] * 6)
    w._bus = bus
    w.poses = [[1000] * 6, [3000] * 6]
    w.start()
    wait_events(w, "왕복 시작")
    time.sleep(0.15)  # 자세 1 → 자세 2 로 가는 중
    state["t"] = time.perf_counter()
    state["stop"] = True
    seen = wait_events(w, "위치 기록 저장")
    assert any(t.startswith("소프트웨어 정지: 버튼 → 정지 명령 보냄") for _, t in seen)
    hold = [pk for pk in bus.writes if pk[5] == mt.ADDR_GOAL][-1]
    held = [hold[8 + i * 7] | hold[9 + i * 7] << 8 for i in range(6)]
    assert 1000 < held[0] < 3000  # 가는 도중 위치에 세움 (자세 2 가 아님)
    assert bus.goal == held
