"""비상 정지 시험용 왕복 동작 (#13) — 사람이 가르친 자세 두 개를 천천히 오간다.

패널(estop_panel.py)의 "움직임 시험" 카드가 쓴다. 사람이 버튼을 눌러야 움직인다.
- 서보 패킷은 Pico 의 팔로워 포트(USB 인터페이스 x.0 = follower_1)로 보낸다
  → Pico 가 정지 상태면 쓰기를 막으므로, 비상 정지 버튼을 누르면 팔이 서는지 볼 수 있다.
- 쓰는 값: 목표 위치 · 목표 속도(42~47번지), 토크 켜기/끄기(40번지 = 1 / 0) 만.
  Torque=128(중앙값 재보정)과 속도 0(최고 속도)은 절대 쓰지 않는다.
- 토크를 켜기 전에 목표를 지금 위치로 맞춰 켜는 순간 튀지 않게 한다.
- Pico 가 정지하면 왕복을 끝낸다 (풀어도 저절로 다시 움직이지 않음 → 사람이 다시 시작).

장치 없이 도는 부분(패킷 · 판단)은 tests/test_motion_test.py 에서 시험한다.
"""

from __future__ import annotations

import queue
import threading
import time
from collections.abc import Callable

IDS = (1, 2, 3, 4, 5, 6)
NAMES = ("shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper")
SHORT = ("pan", "lift", "elbow", "flex", "roll", "grip")

ADDR_TORQUE = 40
ADDR_GOAL = 42  # 위치(2) · 시간(2) · 속도(2)
ADDR_PRESENT = 56

SPEED_MIN, SPEED_DEFAULT, SPEED_MAX = 50, 200, 800  # 스텝/초 (4096 스텝 = 한 바퀴)
REACH_TOL = 30  # 이만큼 가까우면 도착으로 본다 (스텝)
DWELL_S = 0.5  # 도착 뒤 쉬는 시간


# ---------------- 패킷 ----------------
def checksum(body: bytes) -> int:
    return (~sum(body)) & 0xFF


def packet(mid: int, instr: int, params: bytes = b"") -> bytes:
    body = bytes([mid, len(params) + 2, instr]) + params
    return b"\xff\xff" + body + bytes([checksum(body)])


def read_packet(mid: int, addr: int, n: int) -> bytes:
    return packet(mid, 0x02, bytes([addr, n]))


def sync_write_packet(addr: int, rows: dict[int, bytes]) -> bytes:
    """SYNC_WRITE (응답 없음). rows = {id: 같은 길이의 데이터}."""
    n = len(next(iter(rows.values())))
    assert all(len(d) == n for d in rows.values())
    params = bytes([addr, n]) + b"".join(bytes([mid]) + d for mid, d in rows.items())
    return packet(0xFE, 0x83, params)


def clamp_speed(speed: float) -> int:
    """속도 0 은 최고 속도라 금지 → SPEED_MIN~SPEED_MAX 로 자른다."""
    return int(min(SPEED_MAX, max(SPEED_MIN, round(speed))))


def goal_packet(positions: list[int], speed: float) -> bytes:
    sp = clamp_speed(speed)
    rows = {}
    for mid, pos in zip(IDS, positions, strict=True):
        pos = int(min(4095, max(0, pos)))
        rows[mid] = bytes([pos & 0xFF, pos >> 8, 0, 0, sp & 0xFF, sp >> 8])
    return sync_write_packet(ADDR_GOAL, rows)


def torque_packet(on: bool) -> bytes:
    return sync_write_packet(ADDR_TORQUE, {mid: bytes([1 if on else 0]) for mid in IDS})


def parse_status(buf: bytes, mid: int):
    """buf 안에서 mid 의 상태 패킷을 찾아 (오류, 값들). 되돌아온 READ(0x02) 는 건너뜀."""
    i = 0
    while i + 6 <= len(buf):
        if buf[i] == 0xFF and buf[i + 1] == 0xFF and buf[i + 2] == mid:
            end = i + 4 + buf[i + 3]
            if end <= len(buf):
                pkt = buf[i:end]
                if checksum(pkt[2:-1]) == pkt[-1] and pkt[4] != 0x02:
                    return pkt[4], pkt[5:-1]
        i += 1
    return None


# ---------------- 판단 ----------------
def max_error(cur: list[int], goal: list[int]) -> int:
    return max(abs(c - g) for c, g in zip(cur, goal, strict=True))


def travel_timeout(cur: list[int], goal: list[int], speed: float) -> float:
    """가장 먼 모터 기준 걸릴 시간의 2배 + 2초 (가속 · 읽기 지연 여유)."""
    return max_error(cur, goal) / clamp_speed(speed) * 2.0 + 2.0


def pose_text(pose: list[int] | None) -> str:
    if not pose:
        return "저장 안 됨"
    return " · ".join(f"{n} {p}" for n, p in zip(SHORT, pose, strict=True))


# ---------------- 서보 버스 ----------------
class ServoBus:
    """팔로워 포트 하나 (Pico 를 거침). 한 스레드에서만 쓴다."""

    def __init__(self, port: str):
        import serial

        self.port = port
        self.ser = serial.Serial(port, 1_000_000, timeout=0.005)

    def close(self) -> None:
        try:
            self.ser.close()
        except Exception:
            pass

    def _read(self, mid: int, addr: int, n: int) -> bytes | None:
        self.ser.reset_input_buffer()
        self.ser.write(read_packet(mid, addr, n))
        buf, t0 = b"", time.perf_counter()
        while time.perf_counter() - t0 < 0.05:
            buf += self.ser.read(64)
            got = parse_status(buf, mid)
            if got:
                return got[1]
        return None

    def positions(self) -> list[int] | None:
        out = []
        for mid in IDS:
            d = self._read(mid, ADDR_PRESENT, 2)
            if d is None or len(d) < 2:
                return None
            out.append(d[0] | (d[1] << 8))
        return out

    def torque_states(self) -> list[int] | None:
        out = []
        for mid in IDS:
            d = self._read(mid, ADDR_TORQUE, 1)
            if not d:
                return None
            out.append(d[0])
        return out

    def write(self, pkt: bytes) -> None:
        self.ser.write(pkt)
        self.ser.flush()


# ---------------- 작업 스레드 ----------------
class MotionWorker:
    """버튼 명령을 차례로 처리한다. 결과는 events 큐에 (종류, 글) 로 넣는다.

    find_port() → 팔로워 포트 이름, is_stopped() → Pico 가 정지 상태인가.
    """

    def __init__(self, find_port: Callable[[], str | None], is_stopped: Callable[[], bool]):
        self.find_port, self.is_stopped = find_port, is_stopped
        self.cmds: queue.Queue = queue.Queue()
        self.events: queue.Queue = queue.Queue()
        self.poses: list[list[int] | None] = [None, None]
        self.speed = SPEED_DEFAULT
        self.running = False
        self.status = "대기"
        self._bus: ServoBus | None = None
        self._halt = threading.Event()
        threading.Thread(target=self._loop, daemon=True).start()

    # 화면에서 부르는 것
    def save_pose(self, slot: int) -> None:
        self.cmds.put(("save", slot))

    def torque(self, on: bool) -> None:
        self.cmds.put(("torque", on))

    def start(self) -> None:
        self.cmds.put(("start",))

    def halt(self) -> None:
        self._halt.set()

    # 안쪽
    def _say(self, kind: str, text: str) -> None:
        self.events.put((kind, text))

    def _get_bus(self) -> ServoBus | None:
        if self._bus is not None:
            return self._bus
        port = self.find_port()
        if not port:
            self._say("warn", "팔로워 1 포트를 못 찾음 (Pico USB 확인)")
            return None
        try:
            self._bus = ServoBus(port)
        except Exception as e:
            self._say("warn", f"{port} 를 못 엶: {e}")
            return None
        return self._bus

    def _drop_bus(self, why: str) -> None:
        if self._bus is not None:
            self._bus.close()
        self._bus = None
        self._say("warn", why)

    def _loop(self) -> None:
        while True:
            cmd = self.cmds.get()
            try:
                if cmd[0] == "save":
                    self._do_save(cmd[1])
                elif cmd[0] == "torque":
                    self._do_torque(cmd[1])
                elif cmd[0] == "start":
                    self._do_round_trip()
            except Exception as e:  # 포트가 빠지는 등
                self._drop_bus(f"서보 통신 오류: {e}")
                self.running, self.status = False, "대기"

    def _do_save(self, slot: int) -> None:
        bus = self._get_bus()
        if bus is None:
            return
        pos = bus.positions()
        if pos is None:
            self._say("warn", "위치를 못 읽음 (12V · 점퍼 A · 배선 확인)")
            return
        self.poses[slot] = pos
        self._say("info", f"자세 {slot + 1} 저장: {pose_text(pos)}")

    def _do_torque(self, on: bool) -> None:
        if self.is_stopped():
            self._say("warn", "Pico 가 정지 상태라 토크 명령이 막힘 — 먼저 풀기")
            return
        bus = self._get_bus()
        if bus is None:
            return
        if on:
            pos = bus.positions()
            if pos is None:
                self._say("warn", "위치를 못 읽어 토크를 켜지 않음")
                return
            bus.write(goal_packet(pos, SPEED_MIN))  # 목표 = 지금 위치 → 켜도 안 튐
            time.sleep(0.02)
        bus.write(torque_packet(on))
        self._say("info", "토크 켬" if on else "토크 끔 — 팔을 손으로 움직일 수 있음")

    def _wait_reach(self, bus: ServoBus, goal: list[int]) -> str:
        """'ok' · 'stop' · 'halt' · 'timeout'."""
        cur = bus.positions()
        limit = time.time() + (travel_timeout(cur, goal, self.speed) if cur else 5.0)
        while time.time() < limit:
            if self.is_stopped():
                return "stop"
            if self._halt.is_set():
                return "halt"
            cur = bus.positions()
            if cur and max_error(cur, goal) <= REACH_TOL:
                return "ok"
        return "timeout"

    def _after_stop(self, bus: ServoBus, laps: int) -> None:
        """비상 정지 뒤 팔이 정말 섰는지: 0.5초 사이 움직인 거리."""
        a = bus.positions()
        time.sleep(0.5)
        b = bus.positions()
        moved = max_error(a, b) if a and b else None
        tail = f" · 정지 후 0.5초 동안 최대 {moved} 스텝 움직임" if moved is not None else ""
        self._say("stop", f"비상 정지 → 왕복 끝냄 ({laps}번 감){tail}")
        self._say("info", "다시 하려면: 비상 정지 버튼 올리기 → 풀기 → 왕복 시작")

    def _do_round_trip(self) -> None:
        if self.running:
            return
        if not all(self.poses):
            self._say("warn", "자세 1 · 자세 2 를 먼저 저장하세요")
            return
        if self.is_stopped():
            self._say("warn", "Pico 가 정지 상태 — 풀고 나서 시작")
            return
        bus = self._get_bus()
        if bus is None:
            return
        tq = bus.torque_states()
        if tq is None or not all(tq):
            self._say("warn", "토크가 꺼진 모터가 있음 — 토크 켜기를 먼저 누르세요")
            return
        self._halt.clear()
        self.running, laps, slot = True, 0, 0
        self._say("run", f"왕복 시작 · 속도 {clamp_speed(self.speed)}")
        try:
            while True:
                goal = self.poses[slot]
                self.status = f"자세 {slot + 1} 로 가는 중 · {laps}번 감"
                bus.write(goal_packet(goal, self.speed))
                r = self._wait_reach(bus, goal)
                if r == "stop":
                    self._after_stop(bus, laps)
                    return
                if r == "halt":
                    cur = bus.positions()
                    if cur and not self.is_stopped():
                        bus.write(goal_packet(cur, SPEED_MIN))  # 그 자리에 세움
                    self._say("info", f"왕복 멈춤 (멈춤 버튼, {laps}번 감)")
                    return
                if r == "timeout":
                    self._say("warn", f"자세 {slot + 1} 에 다 못 감 (시간 초과) — 다음으로")
                laps += 1
                slot = 1 - slot
                t_end = time.time() + DWELL_S
                while time.time() < t_end:
                    if self.is_stopped():
                        self._after_stop(bus, laps)
                        return
                    if self._halt.is_set():
                        self._say("info", f"왕복 멈춤 (멈춤 버튼, {laps}번 감)")
                        return
                    time.sleep(0.02)
        finally:
            self.running, self.status = False, "대기"
