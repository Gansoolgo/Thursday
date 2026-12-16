"""정지 경로 비교 실험 (#194) — 물리 버튼 / 노트북 소프트웨어 / Pico 소프트웨어 × 읽기 × 정지 방식.

항목 (원인 → 정지 명령을 누가 보내나)
  1  물리 비상 정지 버튼 → Pico                       (사람이 시행마다 버튼을 누름)
  2  위험 신호(GP16) → 노트북 → 서보, Pico 는 관찰자    (BENCH OBSERVE 1, 노트북이 세움)
  3  위험 신호(GP16) → Pico                            (BENCH OBSERVE 0, Pico 가 세움)
  항목 2 · 3 의 위험 신호는 Pico 의 시험 펄스(GP18, 핀 24)로 낸다
  → GP18 과 GP16(핀 21) 을 점퍼선으로 잇는다.
조건 (항목마다 8개 → 모두 24개)
  읽기  SEQ = 모터 6개를 하나씩 READ   /  SYNC = SYNC_READ 한 번
  정지  A = 신호 뒤 위치를 읽어 목표 = 현재  /  C = 미리 저장해 둔 위치로 바로 (읽기 없음)
  순서  SEQ = 팔 1 을 다 세운 뒤 팔 2  /  PAR = 두 팔 함께 (기본)
        항목 1 · 3 은 Pico 펌웨어(BENCH ORDER), 항목 2 는 노트북(팔마다 스레드)이 이 순서로 세운다.
잰 값 (모두 Pico 시계 — 시작 = 핀 인터럽트, 끝 = 정지 명령이 서보 선으로 다 나간 때)
  Pico 의 TRACE 줄 dt_us. 항목 2 는 노트북 쪽 나눔(받기 · 읽기 · 쓰기)도 남긴다 (시계 맞추기 사용).
  제동: 가장 많이 움직이는 모터의 위치 기록 → motion_test.analyze_brake (밀린 거리 · 되돌아옴).

명령
  ports                      Pico 포트 보기
  sync    [--n 100]          노트북 ↔ Pico 시계 차이 (왕복이 가장 짧은 것)
  read-timing [--n 100]      읽기만: READ×6 과 SYNC_READ 왕복 시간
                             (토크 꺼진 팔로 해도 됨, 쓰기 없음)
  teach --arm 1|2 --slot 1|2 지금 팔 위치를 자세로 저장 (읽기만). 팔마다 자세 두 개
  torque --arm 1|2 on|off    토크 켜기 · 끄기 (서보 설정 쓰기 — 사람이 실행)
  run --item 1|2|3 --read seq|sync --hold a|c [--order par|seq] [--arms 1,2]
      --speed-pct 20 [--ui-hz 30] --trials 10
                             실제 팔 시험 — 팔이 움직인다. 사람이 실행한다 (AGENTS.md 4번).
                             --arms 2 처럼 한 팔만 쓰면 (다른 기판을 뺀 시험)
                             안 쓴 자리의 Pico 기록도 남긴다.

움직임 = 실제 프로그램과 같게 (12/09 사용자 결정 B)
  우리 프로그램에는 원격조작이 없고 정해진 동작만 한다 (Plan → Skill → app/hw/robot.py move_joints).
  move_joints: 50ms(TICK_S)마다 LeRobot send_action 한 번 = 위치 SYNC_READ → "지금 위치 ±10°"로
  자른 목표를 SYNC_WRITE(Goal_Position 2바이트). 걸음은 S 곡선, 한 걸음 최대 = 속도% × 0.09°.
  화면(app/ui/devices.py ArmWorker)은 따로 30Hz 위치 SYNC_READ + 1초마다 토크 SYNC_READ.
  이 도구는 같은 박자 · 같은 패킷을 낸다 (각도 대신 서보 스텝으로 계산, 4096스텝 = 360°).
  실제와 다른 점: 두 팔 · 화면 읽기를 스레드 하나가 차례로 처리한다 (실제는 팔마다 잠금 + 스레드).

쓰는 값: 목표 위치(42번지 2바이트)만 — 이동도 정지도. 서보 속도값(46번지)은 쓰지 않는다
(LeRobot 도 안 씀 → 전원 켠 뒤 값 그대로). 시작할 때 속도값 · 가속값을 읽어 기록에 남긴다
(motion_test 로 쓴 속도값은 12V 를 껐다 켜기 전까지 남을 수 있음).
torque 명령만 토크 0/1 을 쓴다.
보정 · ID · 속도 0 · 토크 128 은 쓰지 않는다.
장치 없이 도는 부분은 tests/test_stop_bench.py 에서 시험한다.
"""

from __future__ import annotations

import argparse
import csv
import queue
import random
import statistics
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import motion_test as mt  # noqa: E402
import pico_link  # noqa: E402

IDS = mt.IDS
READ_TIMEOUT_S = 0.02  # 읽기 하나(또는 SYNC_READ 한 번) 답 기다림
PULSE_MS = 50
AFTER_STOP_S = 1.0  # 정지 뒤 제동 기록 시간
# 실제 프로그램 값 (app/hw/robot.py · app/ui/devices.py) — 바뀌면 같이 고친다
TICK_S = 0.05  # move_joints 걸음 사이 (robot.TICK_S)
MAX_SPEED_PCT = 30  # robot.MAX_SPEED_PCT
SPEED_PCT_DEFAULT = 20  # move_joints 기본 속도 %
STEP_DEG_PER_PCT = 0.09  # 한 걸음 최대 각도 = 속도% × 0.09 (robot.steps_toward)
MAX_REL_TICKS = 10.0 / mt.STEP_DEG  # LeRobot max_relative_target 10° (robot.MAX_STEP_DEG)
UI_HZ_DEFAULT = 30.0  # 화면 관절 읽기 (devices.ArmWorker hz)
UI_TORQUE_S = 1.0  # 화면 토크 읽기 간격
REACH_WAIT_S = 2.0  # 시작 자세 걸음을 다 보낸 뒤 도착을 기다리는 시간
ADDR_ACC = 41  # 가속값 (읽기만)
ADDR_GOAL_SPEED = 46  # 서보 속도값 (읽기만)
TRIG_FRAC = (0.35, 0.65)  # 움직임 시간 중 이 사이 아무 때에 신호
OUT_DIR = Path.home() / "Thursday_logs" / "stop_bench"
U32 = 1 << 32


# ---------------- 패킷 ----------------
def sync_read_packet(ids, addr: int, n: int) -> bytes:
    return mt.packet(0xFE, 0x82, bytes([addr, n, *ids]))


def hold_packet(pos: dict[int, int]) -> bytes:
    """목표 위치(42번지 2바이트)만 쓴다. 속도는 서보에 있는 값 그대로.
    정지(Pico 정지와 같음)와 이동(LeRobot sync_write Goal_Position 과 같음)에 같이 쓴다."""
    rows = {i: int(min(4095, max(0, p))) for i, p in sorted(pos.items())}
    return mt.sync_write_packet(
        mt.ADDR_GOAL, {i: bytes([p & 0xFF, p >> 8]) for i, p in rows.items()}
    )


def goal_position_packet(pose: list[int]) -> bytes:
    """이동 한 걸음: 자세(모터 6개 순서) → 목표 위치만 쓰는 SYNC_WRITE."""
    return hold_packet(dict(zip(IDS, pose, strict=True)))


def split_packets(buf: bytes) -> tuple[list[bytes], bytes]:
    """buf 에서 체크섬이 맞는 패킷들을 꺼내고 남은 앞부분 없이 (패킷들, 아직 덜 온 꼬리)."""
    out, i = [], 0
    while i + 4 <= len(buf):
        if buf[i] != 0xFF or buf[i + 1] != 0xFF or buf[i + 2] == 0xFF:
            i += 1
            continue
        end = i + 4 + buf[i + 3]
        if end > len(buf):
            break
        pkt = buf[i:end]
        if mt.checksum(pkt[2:-1]) == pkt[-1]:
            out.append(pkt)
            i = end
        else:
            i += 1
    return out, buf[i:]


def values_from(pkts: list[bytes], req: bytes, n: int = 2) -> dict[int, int]:
    """상태 패킷들 → {id: 값(n바이트, 작은 쪽 먼저)}. 되돌아온 요청(req 그대로)은 건너뜀."""
    got = {}
    for p in pkts:
        if p == req or len(p) != 6 + n:  # 답 = FF FF id len err 값(n) chk
            continue
        got[p[2]] = int.from_bytes(p[5 : 5 + n], "little")
    return got


def positions_from(pkts: list[bytes], req: bytes) -> dict[int, int]:
    """상태 패킷들 → {id: 위치}. 되돌아온 요청(req 그대로)은 건너뜀."""
    return values_from(pkts, req, 2)


# ---------------- 실제 프로그램과 같은 움직임 (robot.move_joints) ----------------
def clamp_speed_pct(pct: float) -> float:
    return max(1.0, min(float(MAX_SPEED_PCT), float(pct)))


def steps_toward(cur: list[int], target: list[int], speed_pct: float) -> list[list[int]]:
    """robot.steps_toward 를 서보 스텝으로: 지금 → 목표를 S 곡선 걸음으로 나눈다.
    (실제는 도 단위 · 그리퍼는 % 단위. 여기서는 모두 스텝 — 그리퍼만 걸음 크기가 조금 다르다)"""
    step = clamp_speed_pct(speed_pct) * STEP_DEG_PER_PCT / mt.STEP_DEG
    n = max(1, int(1.5 * max(abs(t - c) for c, t in zip(cur, target, strict=True)) / step + 0.999))

    def s(x: float) -> float:
        return x * x * (3.0 - 2.0 * x)

    return [
        [round(c + (t - c) * s(i / n)) for c, t in zip(cur, target, strict=True)]
        for i in range(1, n + 1)
    ]


def clip_goal(goal: list[int], present: list[int]) -> list[int]:
    """LeRobot ensure_safe_goal_position: 목표를 '지금 위치 ± 10°' 안으로 자른다."""
    return [
        round(p + max(-MAX_REL_TICKS, min(MAX_REL_TICKS, g - p)))
        for g, p in zip(goal, present, strict=True)
    ]


# ---------------- 서보 버스 (빨리 읽기) ----------------
class FastBus:
    """팔로워 포트 하나 (Pico 를 거침). 예전 ServoBus 는 read(64) 가 timeout(5ms)까지 기다려
    모터마다 5ms 씩 늦었다 → 와 있는 만큼만 읽는다."""

    def __init__(self, ser, clock: Callable[[], float] = time.perf_counter):
        self.ser = ser
        self.clock = clock

    @classmethod
    def open(cls, port: str) -> FastBus:
        import serial

        return cls(serial.Serial(port, 1_000_000, timeout=0.001))

    def close(self) -> None:
        try:
            self.ser.close()
        except Exception:
            pass

    def _ask(self, req: bytes, want: set[int], n: int = 2) -> dict[int, int]:
        self.ser.reset_input_buffer()
        self.ser.write(req)
        buf, got, t0 = b"", {}, self.clock()
        while self.clock() - t0 < READ_TIMEOUT_S:
            buf += self.ser.read(max(1, self.ser.in_waiting))
            pkts, buf = split_packets(buf)
            got.update({k: v for k, v in values_from(pkts, req, n).items() if k in want})
            if want <= got.keys():
                break
        return got

    def read_regs(self, addr: int, n: int, ids=IDS) -> dict[int, int]:
        """아무 번지 n바이트를 SYNC_READ 로 읽기 (토크 · 속도값 · 가속값 확인용, 쓰기 없음)."""
        return self._ask(sync_read_packet(ids, addr, n), set(ids), n)

    def read_seq(self, ids=IDS, abort: Callable[[], bool] | None = None) -> dict[int, int]:
        out: dict[int, int] = {}
        for i in ids:
            if abort and abort():
                break
            out.update(self._ask(mt.read_packet(i, mt.ADDR_PRESENT, 2), {i}))
        return out

    def read_sync(self, ids=IDS) -> dict[int, int]:
        return self._ask(sync_read_packet(ids, mt.ADDR_PRESENT, 2), set(ids))

    def read(self, method: str, abort: Callable[[], bool] | None = None) -> dict[int, int]:
        return self.read_sync() if method == "sync" else self.read_seq(abort=abort)

    def write(self, pkt: bytes) -> None:
        self.ser.write(pkt)
        self.ser.flush()


# ---------------- Pico 제어 포트 ----------------
def kv(line: str) -> dict[str, str]:
    return dict(p.split("=", 1) for p in line.split() if "=" in p)


def best_offset(samples: list[tuple[float, int, float]]) -> tuple[float, float]:
    """(보낸 때 s, Pico µs, 받은 때 s) 들 → (offset_us, 그 왕복 µs).
    Pico_us ≈ (노트북_s·1e6 + offset) mod 2^32. offset 은 0 ~ 2^32 로 감는다 (Pico 시계는 32비트).
    왕복이 가장 짧은 표본을 쓴다 (USB 지연이 가장 덜 섞임). 오차는 왕복/2 이내."""
    t1, p, t2 = min(samples, key=lambda s: s[2] - s[0])
    return (p - (t1 + t2) / 2 * 1e6) % U32, (t2 - t1) * 1e6


def to_laptop_s(pico_us: int, offset_us: float, near_s: float) -> float:
    """Pico µs(32비트, 71분마다 돎) → 노트북 시각. near_s 가까운 쪽으로 돈 횟수를 고른다."""
    base = near_s * 1e6 + offset_us
    k = round((base - pico_us) / U32)
    return (pico_us + k * U32 - offset_us) / 1e6


class Ctrl:
    """제어 포트. 읽기 스레드가 (받은 시각, 줄) 을 큐에 넣는다. DANGER 줄은 이벤트로도 알린다."""

    def __init__(self, ser):
        self.ser = ser
        self.lines: queue.Queue = queue.Queue()
        self.danger = threading.Event()
        self.danger_t = 0.0
        self.danger_t0 = 0
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._reader, daemon=True)
        self._t.start()

    @classmethod
    def open(cls, port: str) -> Ctrl:
        import serial

        return cls(serial.Serial(port, 115200, timeout=0.05))

    def close(self) -> None:
        self._stop.set()
        try:
            self.ser.close()
        except Exception:
            pass

    def _reader(self) -> None:
        buf = b""
        while not self._stop.is_set():
            try:
                chunk = self.ser.read(max(1, self.ser.in_waiting))
            except Exception:
                return
            t = time.perf_counter()
            buf += chunk
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                line = raw.decode(errors="replace").strip()
                if line.startswith("DANGER "):
                    self.danger_t, self.danger_t0 = t, int(kv(line).get("t0", 0))
                    self.danger.set()
                self.lines.put((t, line))

    def send(self, line: str) -> None:
        self.ser.write((line + "\n").encode())
        self.ser.flush()

    def drain(self) -> list[tuple[float, str]]:
        out = []
        while True:
            try:
                out.append(self.lines.get_nowait())
            except queue.Empty:
                return out

    def wait(self, pred: Callable[[str], bool], timeout: float) -> tuple[float, str] | None:
        end = time.perf_counter() + timeout
        while (left := end - time.perf_counter()) > 0:
            try:
                # 짧게 나눠 기다림: 윈도우에서는 긴 get() 중에 Ctrl+C 가 안 먹음
                t, line = self.lines.get(timeout=min(0.2, left))
            except queue.Empty:
                continue
            if pred(line):
                return t, line
        return None

    def ask(self, cmd: str, prefix: str, timeout: float = 1.0) -> str | None:
        self.drain()
        self.send(cmd)
        got = self.wait(lambda s: s.startswith(prefix) or s.startswith("ERR"), timeout)
        return got[1] if got else None

    def time_sync(self, n: int = 100) -> tuple[float, float]:
        samples = []
        for _ in range(n):
            self.drain()
            t1 = time.perf_counter()
            self.send("TIME")
            got = self.wait(lambda s: s.startswith("TIME "), 0.5)
            if got:
                samples.append((t1, int(kv(got[1])["us"]), got[0]))
        if not samples:
            raise RuntimeError("TIME 답이 없음 — 펌웨어가 #194 버전인지 확인")
        return best_offset(samples)


# ---------------- 통계 · 기록 ----------------
def summarize(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    v = sorted(values)
    return {
        "n": len(v),
        "median": statistics.median(v),
        "p95": v[min(len(v) - 1, round(0.95 * (len(v) - 1)))],
        "max": v[-1],
        "min": v[0],
    }


def fmt(s: dict, unit: str = "ms") -> str:
    if not s.get("n"):
        return "없음"
    return (
        f"n={s['n']} 가운데 {s['median']:.2f}{unit} · p95 {s['p95']:.2f}"
        f" · 최대 {s['max']:.2f} · 최소 {s['min']:.2f}"
    )


def save_rows(rows: list[dict], name: str) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"{time.strftime('%Y%m%d_%H%M%S')}_{name}.csv"
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    return path


def save_traces(traces: list[tuple[dict, list[tuple[float, int]]]], csv_path: Path) -> Path:
    """시행마다 위치 기록 → <결과 CSV 이름>_trace.csv (trial, arm, t_ms, pos). 0ms = 정지 신호."""
    path = csv_path.with_name(csv_path.stem + "_trace.csv")
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["trial", "arm", "t_ms", "pos"])
        for row, tr in traces:
            for t_ms, pos in tr:
                w.writerow([row.get("trial", ""), row["arm"], t_ms, pos])
    return path


# ---------------- 명령: 읽기 시간 (쓰기 없음) ----------------
def read_timing(bus: FastBus, n: int, clock: Callable[[], float] = time.perf_counter) -> dict:
    res: dict[str, list[float]] = {"seq": [], "sync": []}
    fail = {"seq": 0, "sync": 0}
    for _ in range(n):
        for m in ("seq", "sync"):
            t0 = clock()
            got = bus.read(m)
            dt = (clock() - t0) * 1000
            if len(got) == len(IDS):
                res[m].append(dt)
            else:
                fail[m] += 1
    return {m: {**summarize(res[m]), "fail": fail[m]} for m in res}


# ---------------- 명령: 실제 팔 시험 (사람이 실행) ----------------
ARM_NAMES = {"1": "follower_1", "2": "follower_2"}  # Pico 포트 자리 (실제 팔 이름과 다를 수 있음)


def parse_arms(text: str) -> list[str]:
    """'1,2' → ['follower_1', 'follower_2']. 같은 팔 두 번 · 모르는 번호는 거부."""
    keys = [k.strip() for k in text.split(",") if k.strip()]
    if not keys or any(k not in ARM_NAMES for k in keys) or len(set(keys)) != len(keys):
        raise ValueError(f"--arms 는 1, 2, 1,2 중 하나 (받은 값: {text})")
    return [ARM_NAMES[k] for k in sorted(keys)]


def parse_trace(line: str) -> dict | None:
    if not line.startswith("TRACE "):
        return None
    d = kv(line)
    d["timeout"] = " timeout" in line
    return d


def laptop_stop(
    bus: FastBus, method: str, hold: str, cache: dict[int, int]
) -> tuple[dict, dict[str, float]]:
    """항목 2: 노트북이 팔 하나를 세우기. A = 지금 읽어서, C = 저장값으로.
    반환 (쓴 위치, 시각들)."""
    t = {"t_start": time.perf_counter()}
    pos = dict(cache) if hold == "c" and len(cache) == len(IDS) else bus.read(method)
    t["t_read"] = time.perf_counter()
    if pos:
        bus.write(hold_packet(pos))
    t["t_write"] = time.perf_counter()
    return pos, t


def laptop_stop_arms(
    buses: dict[str, FastBus],
    method: str,
    hold: str,
    caches: dict[str, dict[int, int]],
    pool: ThreadPoolExecutor | None,
) -> dict[str, tuple[dict, dict[str, float]]]:
    """항목 2: 노트북이 여러 팔을 세우기.
    pool 이 있으면 팔마다 스레드로 함께 (PAR), 없으면 차례로 (SEQ)."""
    if pool is None:
        return {n: laptop_stop(b, method, hold, caches.get(n, {})) for n, b in buses.items()}
    futs = {
        n: pool.submit(laptop_stop, b, method, hold, caches.get(n, {})) for n, b in buses.items()
    }
    return {n: f.result() for n, f in futs.items()}


@dataclass
class Arm:
    """시행에 쓰는 팔 하나 (Pico 포트 자리 이름 · 버스 · 자세 두 개)."""

    name: str
    bus: FastBus
    a: list[int]
    b: list[int]
    motor: int = 0
    cache: dict[int, int] = field(default_factory=dict)
    trace: list[tuple[float, int]] = field(default_factory=list)
    # 움직임 상태 (move_joints 한 번 + 화면 읽기 일꾼)
    steps: list[list[int]] = field(default_factory=list)
    step_i: int = 0
    moving: bool = False  # 목표를 보내는 중 (노트북 정지 · 읽기 실패면 False)
    next_move: float = 0.0
    next_ui: float = 0.0
    next_tq: float = 0.0
    note: str = ""
    regs: dict[str, str] = field(default_factory=dict)  # 시작할 때 읽은 속도값 · 가속값

    def __post_init__(self):
        self.motor = mt.main_motor(self.a, self.b)

    @property
    def move_done(self) -> bool:
        return not self.moving or self.step_i >= len(self.steps)

    def record(self, cur: dict[int, int], t: float) -> None:
        """읽은 위치를 C 저장값 · 제동 기록에 넣는다."""
        if len(cur) == len(IDS):
            self.cache = cur
        if IDS[self.motor] in cur:
            self.trace.append((t, cur[IDS[self.motor]]))

    def start_move(self, target: list[int], speed_pct: float, now: float) -> bool:
        """move_joints 시작: 지금 위치를 읽고(read_joints) 걸음을 만든다. 못 읽으면 안 움직임."""
        cur = self.bus.read_sync()
        self.record(cur, time.perf_counter())
        if len(cur) != len(IDS):
            self.moving, self.steps = False, []
            self.note = f"출발 전 위치 {len(cur)}/6 만 읽음 → 안 움직임"
            return False
        self.steps = steps_toward([cur[i] for i in IDS], target, speed_pct)
        self.step_i, self.moving, self.next_move = 0, True, now
        return True


def service(
    arm: Arm, now: float, ui_period: float, clock: Callable[[], float] = time.perf_counter
) -> float:
    """할 때가 된 버스 일을 한다 (실제 프로그램 박자). 다음에 할 때를 돌려준다.

    - 이동: send_action = 위치 SYNC_READ → ±10° 로 자른 목표 SYNC_WRITE, TICK_S 마다.
      위치를 다 못 읽으면 실제(LeRobot 예외 → move_joints FAILED)처럼 이동을 멈춘다.
    - 화면: ui_period 마다 위치 SYNC_READ, UI_TORQUE_S 마다 토크 SYNC_READ (0 이면 끔).
    """
    if not arm.move_done and now >= arm.next_move:
        cur = arm.bus.read_sync()
        arm.record(cur, clock())
        if len(cur) == len(IDS):
            goal = clip_goal(arm.steps[arm.step_i], [cur[i] for i in IDS])
            arm.bus.write(goal_position_packet(goal))
            arm.step_i += 1
        else:
            arm.moving = False
            arm.note = f"이동 중 위치 {len(cur)}/6 만 읽음 → 이동 멈춤 (실제 FAILED 와 같음)"
        arm.next_move += TICK_S  # 걸음 간격 고정 (robot: nxt += TICK_S)
    if ui_period > 0 and now >= arm.next_ui:
        arm.record(arm.bus.read_sync(), clock())
        if now >= arm.next_tq:
            arm.bus.read_regs(mt.ADDR_TORQUE, 1)
            arm.next_tq = now + UI_TORQUE_S
        # ArmWorker: 밀리면 따라잡으려 몰아치지 않음
        arm.next_ui = max(arm.next_ui + ui_period, now - ui_period)
    due = [arm.next_ui] if ui_period > 0 else []
    if not arm.move_done:
        due.append(arm.next_move)
    return min(due) if due else now + TICK_S


def regs_text(vals: dict[int, int]) -> str:
    """모터 6개 값 → '0' (모두 같음) · '0/0/500/0/0/0' · 못 읽은 모터는 '?'."""
    seq = [str(vals[i]) if i in vals else "?" for i in IDS]
    return seq[0] if len(set(seq)) == 1 else "/".join(seq)


def trace_fields(tr: dict) -> dict:
    """Pico TRACE 줄 → CSV 칸."""
    if tr["timeout"]:
        return {"note": "노트북이 2초 안에 안 세움"}
    ms = lambda k: round(int(tr[k]) / 1000, 3) if k in tr else ""  # noqa: E731
    return {
        "dt_ms": ms("dt_us"),
        "path": tr.get("path", ""),
        "pico_read": tr.get("read", ""),
        "pico_order": tr.get("order", ""),
        "idle_ms": ms("idle_us"),
        "read_ms": ms("read_us"),
        "write_ms": ms("write_us"),
        "age_ms": ms("age_us"),
        "ok": tr.get("ok", ""),
        # 항목 2: 위험 신호 뒤 첫 목표 쓰기 · 쓰기 수 (2 이상 = 알아채기 전 이동 걸음이 나감)
        "first_ms": ms("first_us"),
        "writes": tr.get("writes", ""),
    }


def run_trials(args) -> None:
    names = parse_arms(args.arms)
    ports = pico_link.scan()
    missing = [n for n in ["control", *names] if n not in ports]
    if missing:
        sys.exit(f"Pico 포트를 못 찾음 {missing}: {ports}")
    arms = []
    for n in names:
        a, b = mt.load_poses(mt.POSES_FILE, n)
        if not (a and b):
            sys.exit(
                f"{n} 자세 두 개가 없음 ({mt.POSES_FILE})"
                f" — 'teach --arm {n[-1]} --slot 1/2' 로 먼저 가르치기"
            )
        arms.append(Arm(n, FastBus.open(ports[n]), a, b))
    ctrl = Ctrl.open(ports["control"])
    speed = clamp_speed_pct(args.speed_pct)
    speed = int(speed) if speed == int(speed) else speed
    pool = ThreadPoolExecutor(max_workers=len(arms)) if args.order == "par" else None
    rows: list[dict] = []
    try:
        # 서보 속도값 · 가속값 (읽기만).
        # 이 도구도 실제 프로그램도 안 쓰므로 전원 켠 뒤 값 그대로여야 함
        for arm in arms:
            arm.regs = {
                "goal_speed": regs_text(arm.bus.read_regs(ADDR_GOAL_SPEED, 2)),
                "acc": regs_text(arm.bus.read_regs(ADDR_ACC, 1)),
            }
            print(
                f"{arm.name} 서보 속도값(46번지) {arm.regs['goal_speed']}"
                f" · 가속값(41번지) {arm.regs['acc']}"
            )
        offset_us, rtt_us = ctrl.time_sync(100)
        print(f"시계 맞춤: 왕복 {rtt_us:.0f}µs (오차 ±{rtt_us / 2:.0f}µs 이내)")
        # 설정은 정지 상태에서만 바뀐다 → STOP → 설정 → 사람이 풀기 버튼
        ctrl.ask("STOP bench", "STATE")
        for cmd in (
            f"BENCH OBSERVE {1 if args.item == 2 else 0}",
            f"BENCH READ {args.read.upper()}",
            f"BENCH HOLD {args.hold.upper()}",
            f"BENCH ORDER {args.order.upper()}",
        ):
            r = ctrl.ask(cmd, "OK BENCH")
            if not r or r.startswith("ERR"):
                sys.exit(f"설정 실패: {cmd} → {r}")
        print(ctrl.ask("BENCH", "BENCH"))
        if not release(ctrl, args.auto_release, "Pico 의 풀기 버튼을 누르세요"):
            sys.exit("풀리지 않음")

        for k in range(args.trials):
            got = trial(ctrl, arms, args, speed, offset_us, pool)
            for row in got:
                row.update(
                    trial=k + 1,
                    item=args.item,
                    read=args.read,
                    hold=args.hold,
                    order=args.order,
                    speed_pct=speed,
                    ui_hz=args.ui_hz,
                    arms=args.arms,
                )
            rows.extend(got)
            label = getattr(args, "label", "")
            print(
                f"[{label + ' · ' if label else ''}시행 {k + 1}/{args.trials}] "
                + " · ".join(
                    f"{r['arm']} dt {r.get('dt_ms', '?')}ms 밀림 {r.get('peak_deg', '-')}°"
                    for r in got
                )
            )
            if args.item != 2:  # Pico 가 세웠음 → 사람이 풀어야 다음
                if not release(ctrl, args.auto_release, "  풀기 버튼을 누르세요 (다음 시행)"):
                    break
    finally:
        if rows:
            arms_tag = args.arms.replace(",", "")
            tag = f"item{args.item}_{args.read}_{args.hold}_{args.order}_{speed}pct_arms{arms_tag}"
            traces = [(r, r.pop("_trace")) for r in rows if "_trace" in r]
            path = save_rows(rows, tag)
            print("저장:", path)
            if traces:
                print("위치 기록:", save_traces(traces, path))
            for n in sorted({r["arm"] for r in rows}):
                dts = [
                    float(r["dt_ms"]) for r in rows if r["arm"] == n and r.get("dt_ms", "") != ""
                ]
                print(f"정지 시간 {n}:", fmt(summarize(dts)))
        if pool:
            pool.shutdown()
        for arm in arms:
            arm.bus.close()
        ctrl.close()


def sweep_conditions(
    speeds: list[float], reads: list[str], holds: list[str], orders: list[str]
) -> list[dict]:
    """조건 목록. 속도가 가장 바깥 (실행 순서 = 예전 PowerShell foreach 와 같음)."""
    return [
        {"speed_pct": s, "read": r, "hold": h, "order": o}
        for s in speeds
        for r in reads
        for h in holds
        for o in orders
    ]


def run_sweep(args) -> None:
    """조건 여러 개를 한 번에. 조건마다 run_trials 와 똑같이 (CSV 도 조건마다 하나)."""
    conds = sweep_conditions(
        [float(x) for x in args.speeds.split(",")],
        args.reads.split(","),
        args.holds.split(","),
        args.orders.split(","),
    )
    total = len(conds)
    for i, c in enumerate(conds, 1):
        if i < args.start:
            continue
        speed = int(c["speed_pct"]) if c["speed_pct"] == int(c["speed_pct"]) else c["speed_pct"]
        label = (
            f"조건 {i}/{total}: 속도 {speed}% · 읽기 {c['read']} · 정지 {c['hold'].upper()}"
            f" · 순서 {c['order']}"
        )
        print(f"\n===== {label} =====")
        run_trials(argparse.Namespace(**{**vars(args), **c, "label": label}))
    print(f"\n전체 {total}개 조건 끝 (시작 {args.start}번부터)")


def release(ctrl: Ctrl, auto: bool, prompt: str, timeout: float = 120) -> bool:
    """정지 풀기. auto 면 먼저 RELEASE (실험용 펌웨어만, 위험 신호 · 노트북 STOP 으로 선 경우만).
    거부되면 (평소 펌웨어 · 비상 정지 버튼으로 선 경우) 사람이 풀기 버튼을 누를 때까지 기다린다."""
    if auto:
        got = ctrl.ask("RELEASE", "OK RELEASE")
        if got and got.startswith("OK RELEASE"):
            return ctrl.wait(lambda s: s.startswith("STATE RUN"), 1.0) is not None
        if got and "이미 RUN" in got:  # 정지가 안 걸린 시행 (버튼을 안 누름) → 풀 것 없음
            return True
        print(f"  원격 풀기 안 됨: {got}")
    print(prompt)
    end = time.perf_counter() + timeout
    while (left := end - time.perf_counter()) > 0:
        got = ctrl.wait(lambda s: s.startswith(("STATE RUN", "RELEASE_BLOCKED")), left)
        if got is None:
            return False
        if got[1].startswith("STATE RUN"):
            return True
        # Pico 가 풀기를 거부함 (버튼이 아직 눌림 · 올린 지 0.2초 안 됨 · 위험 신호)
        print(f"  풀기 거부: {got[1]} — 비상 정지 버튼을 돌려 올린 뒤 다시 풀기")
    return False


def wait_until(t: float, wake: threading.Event | None = None) -> None:
    """t 까지 쉰다. wake 가 있으면 그 사이 신호가 오면 바로 깬다 (항목 2 위험 신호)."""
    rest = t - time.perf_counter()
    if rest <= 0:
        return
    if wake is not None:
        wake.wait(rest)
    else:
        time.sleep(rest)


def go_to_start(arms: list[Arm], speed_pct: float, ui_period: float) -> None:
    """모든 팔을 자세 A 로 (move_joints 와 같은 걸음). 걸음을 다 보낸 뒤 도착을 잠깐 기다린다."""
    now = time.perf_counter()
    for arm in arms:
        arm.start_move(arm.a, speed_pct, now)
        arm.next_ui = arm.next_tq = now
    end = now + max(len(arm.steps) for arm in arms) * TICK_S + REACH_WAIT_S
    while time.perf_counter() < end:
        now = time.perf_counter()
        nxt = min(service(arm, now, ui_period) for arm in arms)
        if all(arm.move_done for arm in arms) and all(
            len(arm.cache) == len(IDS)
            and mt.max_error([arm.cache[i] for i in IDS], arm.a) < mt.REACH_TOL
            for arm in arms
        ):
            break
        wait_until(min(nxt, now + TICK_S))
    for arm in arms:
        arm.moving = False


def trial(
    ctrl: Ctrl,
    arms: list[Arm],
    args,
    speed: float,
    offset_us: float,
    pool: ThreadPoolExecutor | None,
) -> list[dict]:
    """시행 하나. 팔마다 한 줄 + (팔을 안 쓴 자리의 Pico TRACE 가 오면 그 줄도, driven=0)."""
    ui_period = 1.0 / args.ui_hz if args.ui_hz > 0 else 0.0
    # 1) 모든 팔이 시작 자세로 간다
    for arm in arms:
        arm.note = ""
    if args.item == 1:
        print("  시작 자세로 가는 중 — 아직 누르지 마세요")
    go_to_start(arms, speed, ui_period)
    end = time.perf_counter() + 0.3
    while time.perf_counter() < end:  # 잠깐 쉼 (화면 읽기는 계속)
        now = time.perf_counter()
        wait_until(min(min(service(arm, now, ui_period) for arm in arms), end))
    # 2) 다른 자세로 함께 출발 (move_joints), 모든 팔이 움직이는 중에 신호
    early = [line for _, line in ctrl.drain() if line.startswith(("STATE STOP", "TRACE "))]
    if early:
        # 출발 전에 이미 섰음 (시작 자세로 가는 중 버튼) → 이 시행은 잴 수 없음
        print(f"  출발 전에 정지됨 — 이 시행 무효: {early[0]}")
        for arm in arms:
            arm.note = "출발 전 정지 (무효)"
    ctrl.danger.clear()
    for arm in arms:
        arm.cache, arm.trace = {}, []
    t_go = time.perf_counter()
    for arm in arms:
        arm.start_move(arm.b, speed, t_go)
    travel = min(len(arm.steps) for arm in arms) * TICK_S
    t_trig = t_go + travel * random.uniform(*TRIG_FRAC)
    pulsed = False
    stopped_at = None
    traces: dict[str, dict] = {}  # 팔 자리 → TRACE
    laptop: dict[str, dict] = {}  # 항목 2: 팔 자리 → 노트북 쪽 시간 나눔
    deadline = t_go + max(len(arm.steps) for arm in arms) * TICK_S + AFTER_STOP_S + 3.0
    if args.item == 1:
        print("  움직이는 동안 비상 정지 버튼을 누르세요")
    while time.perf_counter() < deadline:
        if args.item in (2, 3) and not pulsed and time.perf_counter() >= t_trig:
            ctrl.send(f"PULSE {PULSE_MS}")
            pulsed = True
        # 항목 2: 위험 신호를 봤으면 다음 버스 일보다 정지를 먼저 (robot.stop)
        if args.item == 2 and ctrl.danger.is_set() and stopped_at is None:
            for arm in arms:  # robot.stop: 이동을 멈추고 그 자리 유지
                arm.moving = False
            res = laptop_stop_arms(
                {arm.name: arm.bus for arm in arms},
                args.read,
                args.hold,
                {arm.name: arm.cache for arm in arms},
                pool,
            )
            t0_laptop = to_laptop_s(ctrl.danger_t0, offset_us, ctrl.danger_t)
            stopped_at = t0_laptop
            for n, (_, ts) in res.items():
                laptop[n] = {
                    "laptop_recv_ms": round((ctrl.danger_t - t0_laptop) * 1000, 3),
                    "laptop_wait_ms": round((ts["t_start"] - ctrl.danger_t) * 1000, 3),
                    "laptop_read_ms": round((ts["t_read"] - ts["t_start"]) * 1000, 3),
                    "laptop_write_ms": round((ts["t_write"] - ts["t_read"]) * 1000, 3),
                }
        # 이동 걸음 · 화면 읽기. 항목 1 · 3 은 노트북이 Pico 가 세운 걸 모르고 하던 대로 보낸다
        # (쓰기는 Pico 가 막음)
        now = time.perf_counter()
        nxt = min(service(arm, now, ui_period) for arm in arms)
        now = time.perf_counter()
        for t, line in ctrl.drain():
            tr = parse_trace(line)
            if tr:
                traces[tr.get("arm", "?")] = tr
                # 항목 2 는 노트북이 위험 신호를 보고 세운 시각만 (TRACE 는 2초 창이 끝나야 옴)
                if stopped_at is None and not tr["timeout"] and "t0" in tr and args.item != 2:
                    stopped_at = to_laptop_s(int(tr["t0"]), offset_us, t)
            if line.startswith("STATE STOP") and args.item in (1, 3) and stopped_at is None:
                stopped_at = t  # TRACE 가 오기 전 임시 (곧 TRACE t0 로 바뀜)
        timed_out = any(tr["timeout"] for tr in traces.values())
        all_traced = timed_out or all(arm.name in traces for arm in arms)
        if stopped_at is not None and now - stopped_at > AFTER_STOP_S and all_traced:
            break
        # 다음 할 일까지 쉼 (제어 줄을 보려고 길어도 TICK_S). 항목 2 는 위험 신호가 오면 바로 깬다
        wake = ctrl.danger if args.item == 2 and stopped_at is None else None
        wait_until(min(nxt, now + TICK_S), wake)
    for arm in arms:
        arm.moving = False

    rows = []
    for arm in arms:
        row: dict = {"arm": arm.name, "driven": 1, "dt_ms": "", **arm.regs}
        row["steps_sent"] = arm.step_i
        if arm.note:
            row["note"] = arm.note
        tr = traces.get(arm.name) or next((x for x in traces.values() if x["timeout"]), None)
        if tr:
            tf = trace_fields(tr)
            if "note" in tf and row.get("note"):
                tf["note"] = f"{row['note']} · {tf['note']}"
            row.update(tf)
        row.update(laptop.get(arm.name, {}))
        if args.item == 2 and arm.name not in laptop:
            row["note"] = (row.get("note", "") + " 노트북이 위험 신호를 못 봄 (무효)").strip()
        if stopped_at is not None and len(arm.trace) >= 3:
            br = mt.analyze_brake(arm.trace, stopped_at)
            row.update(
                peak_deg=round(br["peak_deg"], 2),
                dist_deg=round(br["deg"], 2),
                settle_s=round(br["settle_s"], 3),
                speed_before=round(br["speed"]),
                samples=br["samples"],
            )
            # 제동 그래프용 위치 기록 (정지 신호 = 0ms, 그 모터 스텝). 따로 저장
            row["_trace"] = [(round((t - stopped_at) * 1000, 2), p) for t, p in arm.trace]
        else:
            row["note"] = (row.get("note", "") + " 정지 신호를 못 봄").strip()
        rows.append(row)
    # 팔을 안 쓴 자리(기판을 뺀 시험 등)의 Pico 기록도 남긴다
    for n, tr in traces.items():
        if n not in {arm.name for arm in arms} and not tr["timeout"]:
            rows.append({"arm": n, "driven": 0, **trace_fields(tr)})
    return rows


# ---------------- 명령: 자세 가르치기 · 토크 ----------------
def teach(bus: FastBus, arm: str, slot: int, path: Path) -> list[int]:
    """지금 팔 위치를 읽어 자세 slot(1|2) 로 저장 (읽기만). 6개를 다 못 읽으면 저장 안 함."""
    cur = bus.read_seq()
    if len(cur) != len(IDS):
        raise RuntimeError(f"위치를 {len(cur)}/6 개만 읽음 — 기판 전원 · 배선 확인")
    pose = [cur[i] for i in IDS]
    poses = mt.load_poses(path, arm)
    poses[slot - 1] = pose
    if not mt.save_poses(path, poses, arm):
        raise RuntimeError(f"자세 파일에 못 씀 ({path})")
    return pose


def add_release_args(p: argparse.ArgumentParser) -> None:
    """원격 풀기(RELEASE)가 기본. 실험용 펌웨어만 받아 주고, 버튼으로 선 정지 · 평소 펌웨어는
    거부되어 사람이 풀기 버튼 (원격 시험 중에도 안전). --auto-release 는 예전 명령 호환용."""
    p.add_argument("--auto-release", dest="auto_release", action="store_true")
    p.add_argument(
        "--no-auto-release",
        dest="auto_release",
        action="store_false",
        help="원격 풀기를 쓰지 않고 사람이 풀기 버튼",
    )
    p.set_defaults(auto_release=True)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ports")
    s = sub.add_parser("sync")
    s.add_argument("--n", type=int, default=100)
    r = sub.add_parser("read-timing")
    r.add_argument("--n", type=int, default=100)
    r.add_argument("--arm", choices=tuple(ARM_NAMES), default="1", help="Pico 팔 자리 1|2")
    r.add_argument("--port", help="팔로워 포트 직접 지정 (기본: Pico 의 --arm 자리)")
    te = sub.add_parser("teach")
    te.add_argument("--arm", choices=tuple(ARM_NAMES), required=True)
    te.add_argument("--slot", type=int, choices=(1, 2), required=True)
    to = sub.add_parser("torque")
    to.add_argument("--arm", choices=tuple(ARM_NAMES), required=True)
    to.add_argument("state", choices=("on", "off"))
    to.add_argument("--yes", action="store_true", help="토크 끄기 확인 묻지 않음")
    t = sub.add_parser("run")
    t.add_argument("--item", type=int, choices=(1, 2, 3), required=True)
    t.add_argument("--read", choices=("seq", "sync"), required=True)
    t.add_argument("--hold", choices=("a", "c"), required=True)
    t.add_argument("--order", choices=("seq", "par"), default="par", help="두 팔 정지 순서")
    t.add_argument(
        "--arms", default="1,2", help="쓸 팔 자리: 1 · 2 · 1,2 (기판을 뺀 시험은 남은 쪽만)"
    )
    t.add_argument(
        "--speed-pct",
        type=float,
        default=SPEED_PCT_DEFAULT,
        help=f"move_joints 속도 %% (1~{MAX_SPEED_PCT}, 실제 프로그램 상한과 같음)",
    )
    t.add_argument(
        "--ui-hz",
        type=float,
        default=UI_HZ_DEFAULT,
        help="화면 관절 읽기 횟수/초 (실제 화면 30, 0 = 끔)",
    )
    t.add_argument("--trials", type=int, default=10)
    add_release_args(t)
    w = sub.add_parser("sweep", help="조건 여러 개를 한 프로그램에서 차례로 (조건마다 CSV 하나)")
    w.add_argument("--item", type=int, choices=(1, 2, 3), required=True)
    w.add_argument("--speeds", default="10,20,30", help="속도 %% 목록")
    w.add_argument("--reads", default="seq,sync")
    w.add_argument("--holds", default="a,c")
    w.add_argument("--orders", default="seq,par")
    w.add_argument("--arms", default="1,2")
    w.add_argument("--ui-hz", type=float, default=UI_HZ_DEFAULT)
    w.add_argument("--trials", type=int, default=1, help="조건마다 시행 수")
    w.add_argument("--start", type=int, default=1, help="이 번호 조건부터 (중간에 멈췄을 때)")
    add_release_args(w)
    args = ap.parse_args(argv)

    if args.cmd == "ports":
        print(pico_link.scan())
    elif args.cmd == "sync":
        ctrl = Ctrl.open(pico_link.scan()["control"])
        try:
            off, rtt = ctrl.time_sync(args.n)
            print(f"offset {off:.0f}µs · 가장 짧은 왕복 {rtt:.0f}µs (오차 ±{rtt / 2:.0f}µs 이내)")
        finally:
            ctrl.close()
    elif args.cmd == "read-timing":
        bus = FastBus.open(args.port or pico_link.scan()[ARM_NAMES[args.arm]])
        try:
            res = read_timing(bus, args.n)
        finally:
            bus.close()
        for m, s in res.items():
            print(f"{'READ×6' if m == 'seq' else 'SYNC_READ'}: {fmt(s)} · 실패 {s['fail']}")
        print(
            "저장:",
            save_rows([{"method": m, **s} for m, s in res.items()], f"read_timing_arm{args.arm}"),
        )
    elif args.cmd == "teach":
        name = ARM_NAMES[args.arm]
        bus = FastBus.open(pico_link.scan()[name])
        try:
            pose = teach(bus, name, args.slot, mt.POSES_FILE)
        finally:
            bus.close()
        print(f"{name} 자세 {args.slot} 저장: {mt.pose_text(pose)} ({mt.POSES_FILE})")
    elif args.cmd == "torque":
        # 서보 설정 쓰기 — 사람이 실행한다. 0/1 만 쓴다 (128 = 보정값 망가짐, 쓰지 않음)
        name = ARM_NAMES[args.arm]
        if args.state == "off" and not args.yes:
            ans = input(
                f"{name} 토크를 끕니다. 팔이 처질 수 있으니 손으로 받치세요. 계속할까요? [y/N] "
            )
            if ans.strip().lower() != "y":
                sys.exit("취소")
        bus = FastBus.open(pico_link.scan()[name])
        try:
            bus.write(mt.torque_packet(args.state == "on"))
        finally:
            bus.close()
        print(
            f"{name} 토크 {'켬' if args.state == 'on' else '끔'}"
            " (Pico 가 정지 상태면 막혀서 안 바뀜)"
        )
    elif args.cmd == "run":
        run_trials(args)
    elif args.cmd == "sweep":
        for v, ok in (
            (args.reads, {"seq", "sync"}),
            (args.holds, {"a", "c"}),
            (args.orders, {"seq", "par"}),
        ):
            if not set(v.split(",")) <= ok:
                sys.exit(f"잘못된 값 {v} (가능: {','.join(sorted(ok))})")
        run_sweep(args)


if __name__ == "__main__":
    main()
