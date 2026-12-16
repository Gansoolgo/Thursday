"""비상 정지 시험용 왕복 동작 (#13) — 사람이 가르친 자세 두 개를 천천히 오간다.

패널(estop_panel.py)의 "움직임 시험" 카드가 쓴다. 사람이 버튼을 눌러야 움직인다.
- 서보 패킷은 Pico 의 팔로워 포트(USB 인터페이스 x.0 = follower_1)로 보낸다
  → Pico 가 정지 상태면 쓰기를 막으므로, 비상 정지 버튼을 누르면 팔이 서는지 볼 수 있다.
- 쓰는 값: 목표 위치 · 목표 속도(42~47번지), 토크 켜기/끄기(40번지 = 1 / 0) 만.
  Torque=128(중앙값 재보정)과 속도 0(최고 속도)은 절대 쓰지 않는다.
- 토크를 켜기 전에 목표를 지금 위치로 맞춰 켜는 순간 튀지 않게 한다.
- Pico 가 정지하면 왕복을 끝낸다 (풀어도 저절로 다시 움직이지 않음 → 사람이 다시 시작).
- 왕복 중에는 가장 많이 움직이는 모터 하나를 계속 읽어 (시각, 위치) 를 남긴다. 정지하면
  Pico 의 STOP 줄을 받은 시각을 기준으로 제동 거리 · 시간 · 직전 속도를 계산하고 CSV 로 저장.
- "계속 보내기" (막기 시험): 20ms 마다 목표를 보내고, 정지가 걸려도 멈추지 않는다
  (원격조작처럼). Pico 가 막는 동안 팔이 서 있는지 · 막은 쓰기 수를 본다. 목표는 두 자세
  사이 값만 쓰고, 풀린 것을 보면 바로 지금 위치에 세우고 끝낸다 (풀린 뒤 저절로 안 움직임).
- "직접" 모드 (비교 시험): Pico 없이 기판(점퍼 B) USB 에 바로 연결하고, 노트북 정지 버튼을
  누르면 이 프로그램이 위치를 읽어 "목표 = 현재 위치" 를 보낸다 (소프트웨어 정지).
  버튼 → 정지 명령 보냄까지 걸린 시간과 제동을 Pico 경로와 같은 방식으로 잰다.

장치 없이 도는 부분(패킷 · 판단)은 tests/test_motion_test.py 에서 시험한다.
"""

from __future__ import annotations

import csv
import json
import queue
import threading
import time
from collections.abc import Callable
from pathlib import Path

IDS = (1, 2, 3, 4, 5, 6)
NAMES = ("shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper")
SHORT = ("pan", "lift", "elbow", "flex", "roll", "grip")

ADDR_TORQUE = 40
ADDR_GOAL = 42  # 위치(2) · 시간(2) · 속도(2)
ADDR_PRESENT = 56

SPEED_MIN, SPEED_DEFAULT, SPEED_MAX = 50, 200, 800  # 스텝/초 (4096 스텝 = 한 바퀴)
REACH_TOL = 30  # 이만큼 가까우면 도착으로 본다 (스텝)
DWELL_S = 0.5  # 도착 뒤 쉬는 시간
AFTER_STOP_S = 1.0  # 정지 뒤 더 기록하는 시간
STREAM_PERIOD_S = 0.02  # 계속 보내기 간격 (50Hz)
STREAM_STOP_MAX_S = 30.0  # 정지 중 이만큼 지나면 보내기를 끝냄
SETTLE_TOL = 3  # 마지막 위치에서 이만큼 안이면 선 것으로 본다 (스텝)
STEP_DEG = 360.0 / 4096
TRACE_DIR = Path.home() / "Thursday_logs" / "estop_trace"
# 팔로워 기판(CH343) USB 시리얼 — config/devices.yaml 의 follower_a · follower_b serial 과 같음
FOLLOWER_SERIALS = {"follower_1": "5B3D041258", "follower_2": "5B3D044237"}
POSES_FILE = Path.home() / "Thursday_logs" / "estop_poses.json"  # 가르친 자세 (껐다 켜도 남게)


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


def main_motor(a: list[int], b: list[int]) -> int:
    """두 자세 사이에서 가장 많이 움직이는 모터의 자리 (0~5)."""
    diffs = [abs(x - y) for x, y in zip(a, b, strict=True)]
    return diffs.index(max(diffs))


def interp(trace: list[tuple[float, int]], t: float) -> float:
    """(시각, 위치) 기록에서 시각 t 의 위치 (사이는 직선으로)."""
    if t <= trace[0][0]:
        return float(trace[0][1])
    for (t0, p0), (t1, p1) in zip(trace, trace[1:], strict=False):
        if t0 <= t <= t1:
            return p0 + (p1 - p0) * (t - t0) / (t1 - t0) if t1 > t0 else float(p1)
    return float(trace[-1][1])


def analyze_brake(trace: list[tuple[float, int]], t_stop: float, tol: int = SETTLE_TOL) -> dict:
    """정지 신호 시각 t_stop 기준 제동 분석.

    - final: 마지막 3개 기록의 가운데 값 (선 위치)
    - dist: t_stop 순간 위치 → final (스텝)
    - settle_s: t_stop 부터, final ± tol 밖이던 마지막 기록 다음 기록까지 (그 뒤로 계속 안)
    - peak / peak_s: t_stop 뒤 정지 순간 위치에서 가장 멀리 간 거리 (스텝) 와 그 시각
    - speed: t_stop 직전 0.15초 동안의 평균 속도 (스텝/초)
    """
    tail = sorted(p for _, p in trace[-3:])
    final = tail[len(tail) // 2]
    at_stop = interp(trace, t_stop)
    after = [(t, p) for t, p in trace if t >= t_stop]
    settle_t = t_stop
    for k, (_t, p) in enumerate(after):
        if abs(p - final) > tol:
            settle_t = after[k + 1][0] if k + 1 < len(after) else after[k][0]
    before = [(t, p) for t, p in trace if t_stop - 0.15 <= t <= t_stop]
    speed = 0.0
    if len(before) >= 2 and before[-1][0] > before[0][0]:
        speed = abs(before[-1][1] - before[0][1]) / (before[-1][0] - before[0][0])
    dist = abs(final - at_stop)
    # 가장 멀리 밀려난 거리 (서보는 목표가 바뀐 뒤에도 잠깐 더 갔다가 되돌아온다)
    peak, peak_t = 0.0, t_stop
    for t, p in after:
        if abs(p - at_stop) > peak:
            peak, peak_t = abs(p - at_stop), t
    return {
        "at_stop": at_stop,
        "final": final,
        "dist": dist,
        "deg": dist * STEP_DEG,
        "peak": peak,
        "peak_deg": peak * STEP_DEG,
        "peak_s": peak_t - t_stop,
        "settle_s": max(0.0, settle_t - t_stop),
        "speed": speed,
        "samples": len(trace),
    }


def save_trace(trace: list[tuple[float, int]], t_stop: float, motor: int) -> Path | None:
    try:
        TRACE_DIR.mkdir(parents=True, exist_ok=True)
        path = TRACE_DIR / time.strftime("%Y%m%d_%H%M%S.csv")
        with path.open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["t_from_stop_ms", f"motor{IDS[motor]}_{NAMES[motor]}"])
            for t, p in trace:
                w.writerow([f"{(t - t_stop) * 1000:.1f}", p])
        return path
    except OSError:
        return None


def board_serials(devices_yaml: Path | None = None) -> dict[str, str]:
    """config/devices.yaml 의 팔로워 기판 시리얼 {'follower_1': …, 'follower_2': …}.

    파일을 못 읽으면 FOLLOWER_SERIALS (exe 로 묶어 저장소 밖에서 돌 때).
    """
    import re

    path = devices_yaml or Path(__file__).resolve().parents[3] / "config" / "devices.yaml"
    out = dict(FOLLOWER_SERIALS)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return out
    for key, name in (("follower_a", "follower_1"), ("follower_b", "follower_2")):
        m = re.search(key + r':.*?serial:\s*"(\w+)"', text)
        if m:
            out[name] = m.group(1)
    return out


def find_board_port(ports, serials: dict[str, str]) -> tuple[str, str] | None:
    """pyserial comports() 에서 팔로워 기판 찾기 → (팔 이름, 포트). 팔로워 1 을 먼저."""
    by_serial = {(getattr(p, "serial_number", None) or "").upper(): p.device for p in ports}
    for name, serial in serials.items():
        if serial.upper() in by_serial:
            return name, by_serial[serial.upper()]
    return None


def triangle(x: float) -> float:
    """0→1→0→1… 을 오가는 값 (x 가 1 늘 때마다 한쪽 끝에서 다른 끝)."""
    x = abs(x) % 2.0
    return x if x <= 1.0 else 2.0 - x


def stream_setpoint(a: list[int], b: list[int], u: float) -> list[int]:
    """두 자세 사이 (u=0 → a, u=1 → b). 어떤 u 여도 두 자세 범위 밖으로 안 나감."""
    u = min(1.0, max(0.0, u))
    return [round(x + (y - x) * u) for x, y in zip(a, b, strict=True)]


def valid_pose(v) -> bool:
    return (
        isinstance(v, list)
        and len(v) == len(IDS)
        and all(isinstance(x, int) and 0 <= x <= 4095 for x in v)
    )


def _read_poses_file(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def load_poses(path: Path, arm: str = "follower_1") -> list[list[int] | None]:
    """arm 자리(Pico 포트 이름)의 자세 두 개.
    파일이 없거나 이상하면 [None, None] (이상한 값으로 움직이지 않게)."""
    try:
        poses = _read_poses_file(path).get(arm, [None, None])
        return [v if valid_pose(v) else None for v in (list(poses) + [None, None])[:2]]
    except (TypeError, AttributeError):
        return [None, None]


def save_poses(path: Path, poses: list[list[int] | None], arm: str = "follower_1") -> bool:
    """arm 자리의 자세만 바꾼다 (다른 팔 자세는 그대로 둠)."""
    try:
        data = _read_poses_file(path)
        data[arm] = poses
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=1), encoding="utf-8")
        return True
    except OSError:
        return False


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

    def position(self, idx: int) -> int | None:
        d = self._read(IDS[idx], ADDR_PRESENT, 2)
        return d[0] | (d[1] << 8) if d and len(d) >= 2 else None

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

    find_port() → 팔로워 포트 이름, is_stopped() → Pico 가 정지 상태인가,
    stop_time() → Pico 의 STOP 줄을 받은 시각 (time.perf_counter, 모르면 None),
    blocked_count() → Pico 가 이 팔에서 막은 쓰기 수 (STATUS 의 ARM 줄),
    request_status() → STATUS 새로 받기.
    """

    def __init__(
        self,
        find_port: Callable[[], str | None],
        is_stopped: Callable[[], bool],
        stop_time: Callable[[], float | None] = lambda: None,
        blocked_count: Callable[[], int | None] = lambda: None,
        request_status: Callable[[], object] = lambda: None,
    ):
        self.find_port, self.is_stopped, self.stop_time = find_port, is_stopped, stop_time
        self.blocked_count, self.request_status = blocked_count, request_status
        self.stream = False  # True 면 "계속 보내기" (막기 시험)
        self.software_stop = False  # True 면 직접 모드: 정지를 보면 이 프로그램이 세운다
        self.trace: list[tuple[float, int]] = []
        self.motor = 0
        self.cmds: queue.Queue = queue.Queue()
        self.events: queue.Queue = queue.Queue()
        self.poses: list[list[int] | None] = load_poses(POSES_FILE)
        self.speed = SPEED_DEFAULT
        self.running = False
        self.status = "대기"
        self._bus: ServoBus | None = None
        self._halt = threading.Event()
        self._seen_stop_t = 0.0
        threading.Thread(target=self._loop, daemon=True).start()

    # 화면에서 부르는 것
    def save_pose(self, slot: int) -> None:
        self.cmds.put(("save", slot))

    def torque(self, on: bool) -> None:
        self.cmds.put(("torque", on))

    def start(self) -> None:
        self.cmds.put(("start",))

    def reconnect(self) -> None:
        """경로를 바꾸면 포트를 닫고 다음 명령 때 새로 찾는다."""
        self.cmds.put(("drop",))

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
            where = "기판 USB-C · 점퍼 B" if self.software_stop else "Pico USB"
            self._say("warn", f"팔로워 1 포트를 못 찾음 ({where} 확인)")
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
                elif cmd[0] == "drop":
                    if self._bus is not None:
                        self._bus.close()
                    self._bus = None
                elif cmd[0] == "start":
                    if self.stream and not self.software_stop:
                        self._do_stream()
                    else:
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
            self._say("warn", "위치를 못 읽음 (12V · 점퍼 · 배선 확인)")
            return
        self.poses[slot] = pos
        if not save_poses(POSES_FILE, self.poses):
            self._say("warn", f"자세를 파일에 못 남김 ({POSES_FILE})")
        self._say("info", f"자세 {slot + 1} 저장: {pose_text(pos)}")

    def _do_torque(self, on: bool) -> None:
        if self.is_stopped():
            self._say("warn", "정지 상태라 토크 명령을 보내지 않음 — 먼저 풀기")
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
            p = bus.position(self.motor)  # 한 모터만 → 약 16ms 마다 기록
            if p is None:
                continue
            self._record(p)
            if abs(p - goal[self.motor]) <= REACH_TOL:
                cur = bus.positions()
                if cur and max_error(cur, goal) <= REACH_TOL:
                    return "ok"
        return "timeout"

    def _record(self, p: int) -> None:
        self.trace.append((time.perf_counter(), p))
        if len(self.trace) > 3000:
            del self.trace[:1000]

    def _after_stop(self, bus: ServoBus, laps: int) -> None:
        """비상 정지 뒤 AFTER_STOP_S 동안 더 기록하고 제동 거리 · 시간을 계산한다."""
        hold = None
        if self.software_stop:  # 직접 모드: Pico 가 없으니 이 프로그램이 세운다
            t_seen = time.perf_counter()
            cur = bus.positions()
            t_read = time.perf_counter()
            if cur:
                bus.write(goal_packet(cur, self.speed))
            hold = (t_seen, t_read, time.perf_counter(), cur is not None)
        t_end = time.perf_counter() + AFTER_STOP_S
        while time.perf_counter() < t_end:
            p = bus.position(self.motor)  # 읽기는 정지 중에도 Pico 가 넘긴다
            if p is not None:
                self._record(p)
        self._say("stop", f"비상 정지 → 왕복 끝냄 ({laps}번 감)")
        if len(self.trace) < 3:
            self._say("warn", "위치 기록이 모자라 제동 거리를 못 셈")
            return
        src = "노트북 정지 버튼" if self.software_stop else "Pico 정지 신호"
        t_stop = self.stop_time()
        if t_stop is None or t_stop < self.trace[0][0]:
            t_stop, src = self._seen_stop_t, "노트북이 정지를 본 때"
        if hold is not None:
            t_seen, t_read, t_sent, ok = hold
            if ok:
                self._say(
                    "stop",
                    f"소프트웨어 정지: 버튼 → 정지 명령 보냄 {(t_sent - t_stop) * 1000:.1f}ms "
                    f"(알아채기 {(t_seen - t_stop) * 1000:.1f} · 위치 6개 읽기 "
                    f"{(t_read - t_seen) * 1000:.1f} · 보내기 {(t_sent - t_read) * 1000:.1f})",
                )
            else:
                self._say("warn", "위치를 못 읽어 정지 명령을 못 보냄 — 12V 를 뽑아 세우세요")
        r = analyze_brake(self.trace, t_stop)
        self._say(
            "stop",
            f"제동 ({NAMES[self.motor]}, {src} 기준, 직전 속도 {r['speed']:.0f} 스텝/초): "
            f"최대 {r['peak']:.0f} 스텝 ≈ {r['peak_deg']:.1f}° 밀림 ({r['peak_s'] * 1000:.0f}ms) "
            f"→ {r['dist']:.0f} 스텝 ≈ {r['deg']:.1f}° 자리에서 섬 ({r['settle_s'] * 1000:.0f}ms)",
        )
        path = save_trace(self.trace, t_stop, self.motor)
        if path:
            self._say("info", f"위치 기록 저장: {path}")
        if self.software_stop:
            self._say("info", "다시 하려면: 소프트 정지 풀기 → 왕복 시작")
        else:
            self._say("info", "다시 하려면: 비상 정지 버튼 올리기 → 풀기 → 왕복 시작")

    def _ready(self) -> ServoBus | None:
        """움직이기 전 검사. 통과하면 버스, 아니면 None (이유는 기록에)."""
        if self.running:
            return None
        if not all(self.poses):
            self._say("warn", "자세 1 · 자세 2 를 먼저 저장하세요")
            return None
        if self.is_stopped():
            self._say("warn", "정지 상태 — 풀고 나서 시작")
            return None
        bus = self._get_bus()
        if bus is None:
            return None
        tq = bus.torque_states()
        if tq is None or not all(tq):
            self._say("warn", "토크가 꺼진 모터가 있음 — 토크 켜기를 먼저 누르세요")
            return None
        return bus

    def _do_round_trip(self) -> None:
        bus = self._ready()
        if bus is None:
            return
        self._halt.clear()
        self.motor = main_motor(self.poses[0], self.poses[1])
        self.trace = []
        self.running, laps, slot = True, 0, 0
        self._say("run", f"왕복 시작 · 속도 {clamp_speed(self.speed)}")
        try:
            while True:
                goal = self.poses[slot]
                self.status = f"자세 {slot + 1} 로 가는 중 · {laps}번 감"
                bus.write(goal_packet(goal, self.speed))
                r = self._wait_reach(bus, goal)
                if r == "stop":
                    self._seen_stop_t = time.perf_counter()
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
                        self._seen_stop_t = time.perf_counter()
                        self._after_stop(bus, laps)
                        return
                    if self._halt.is_set():
                        self._say("info", f"왕복 멈춤 (멈춤 버튼, {laps}번 감)")
                        return
                    time.sleep(0.02)
        finally:
            self.running, self.status = False, "대기"

    # ----- 계속 보내기 (막기 시험) -----
    def _hold_here(self, bus: ServoBus) -> None:
        cur = bus.positions()
        if cur and not self.is_stopped():
            bus.write(goal_packet(cur, SPEED_MIN))

    def _do_stream(self) -> None:
        bus = self._ready()
        if bus is None:
            return
        a, b = self.poses
        self._halt.clear()
        self.motor = main_motor(a, b)
        self.trace = []
        self.running = True
        span = max(1, abs(b[self.motor] - a[self.motor]))
        sent = sent_in_stop = 0
        stop_seen = None  # 정지를 처음 본 시각
        blocked0 = None
        try:
            # 먼저 자세 1 로 (보통 왕복과 같게)
            self.status = "자세 1 로 가는 중"
            bus.write(goal_packet(a, self.speed))
            if self._wait_reach(bus, a) != "ok":
                self._say("warn", "자세 1 에 못 감 — 계속 보내기 안 함")
                return
            self._say(
                "run",
                f"계속 보내기 시작 · {1 / STREAM_PERIOD_S:.0f}Hz · 속도 {clamp_speed(self.speed)}",
            )
            t0 = time.perf_counter()
            next_t = t0
            while True:
                now = time.perf_counter()
                stopped = self.is_stopped()
                if stopped and stop_seen is None:
                    stop_seen = now
                    self._seen_stop_t = now
                    blocked0 = self.blocked_count()
                    self._say("stop", "정지 걸림 — 그래도 계속 보냄 (Pico 가 막는지 보기)")
                if stop_seen is not None and not stopped:
                    self._hold_here(bus)  # 풀리면 바로 지금 위치에 세우고 끝냄
                    self._stream_report(bus, sent_in_stop, blocked0, "풀림")
                    return
                if self._halt.is_set():
                    self._hold_here(bus)
                    if stop_seen is not None:
                        self._stream_report(bus, sent_in_stop, blocked0, "멈춤 버튼")
                    else:
                        self._say("info", f"계속 보내기 멈춤 (보낸 쓰기 {sent}개)")
                    return
                if stop_seen is not None and now - stop_seen > STREAM_STOP_MAX_S:
                    self._stream_report(
                        bus, sent_in_stop, blocked0, f"{STREAM_STOP_MAX_S:.0f}초 지남"
                    )
                    return
                u = triangle((now - t0) * clamp_speed(self.speed) / span)
                bus.write(goal_packet(stream_setpoint(a, b, u), self.speed))
                sent += 1
                if stop_seen is not None:
                    sent_in_stop += 1
                p = bus.position(self.motor)
                if p is not None:
                    self._record(p)
                self.status = f"계속 보내는 중 · 보낸 쓰기 {sent}" + (
                    f" · 정지 중 {sent_in_stop}" if stop_seen is not None else ""
                )
                next_t += STREAM_PERIOD_S
                time.sleep(max(0.0, next_t - time.perf_counter()))
        finally:
            self.running, self.status = False, "대기"

    def _stream_report(self, bus: ServoBus, sent_in_stop: int, blocked0, why: str) -> None:
        """정지 중 보낸 쓰기 · Pico 가 막은 쓰기 · 그동안 팔이 움직인 거리."""
        self.request_status()
        time.sleep(0.4)  # 새 ARM 줄을 받을 시간
        blocked1 = self.blocked_count()
        blocked = blocked1 - blocked0 if blocked0 is not None and blocked1 is not None else None
        t_stop = self.stop_time()
        if t_stop is None or not self.trace or t_stop < self.trace[0][0]:
            t_stop = self._seen_stop_t
        # 정지하고 0.3초 뒤(제동이 끝난 뒤)부터 끝까지 움직인 폭
        held = [p for t, p in self.trace if t >= t_stop + 0.3]
        drift = (max(held) - min(held)) if len(held) >= 2 else None
        b_txt = f"{blocked}개" if blocked is not None else "모름 (STATUS 못 받음)"
        d_txt = f"{drift} 스텝 ≈ {drift * STEP_DEG:.1f}°" if drift is not None else "모름"
        self._say(
            "stop",
            f"막기 시험 끝 ({why}): 정지 중 보낸 쓰기 {sent_in_stop}개 · Pico 가 막은 쓰기 {b_txt}",
        )
        self._say(
            "stop",
            f"정지 0.3초 뒤부터 팔이 움직인 폭: {d_txt} ({NAMES[self.motor]}, 기록 {len(held)}개)",
        )
        if len(self.trace) >= 3:
            r = analyze_brake(self.trace, t_stop)
            self._say(
                "stop",
                f"제동: 최대 {r['peak']:.0f} 스텝 ≈ {r['peak_deg']:.1f}° 밀림 "
                f"({r['peak_s'] * 1000:.0f}ms)",
            )
            path = save_trace(self.trace, t_stop, self.motor)
            if path:
                self._say("info", f"위치 기록 저장: {path}")
