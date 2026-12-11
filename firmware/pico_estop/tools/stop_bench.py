"""정지 경로 비교 실험 (#194) — 물리 버튼 / 노트북 소프트웨어 / Pico 소프트웨어 × 읽기 × 정지 방식.

항목 (원인 → 정지 명령을 누가 보내나)
  1  물리 비상 정지 버튼 → Pico                       (사람이 시행마다 버튼을 누름)
  2  위험 신호(GP16) → 노트북 → 서보, Pico 는 관찰자    (BENCH OBSERVE 1, 노트북이 세움)
  3  위험 신호(GP16) → Pico                            (BENCH OBSERVE 0, Pico 가 세움)
  항목 2 · 3 의 위험 신호는 Pico 의 시험 펄스(GP17)로 낸다 → GP17 과 GP16 을 점퍼선으로 잇는다.
조건 (항목마다 4개)
  읽기  SEQ = 모터 6개를 하나씩 READ   /  SYNC = SYNC_READ 한 번
  정지  A = 신호 뒤 위치를 읽어 목표 = 현재  /  C = 미리 저장해 둔 위치로 바로 (읽기 없음)
잰 값 (모두 Pico 시계 — 시작 = 핀 인터럽트, 끝 = 정지 명령이 서보 선으로 다 나간 때)
  Pico 의 TRACE 줄 dt_us. 항목 2 는 노트북 쪽 나눔(받기 · 읽기 · 쓰기)도 남긴다 (시계 맞추기 사용).
  제동: 가장 많이 움직이는 모터의 위치 기록 → motion_test.analyze_brake (밀린 거리 · 되돌아옴).

명령
  ports                      Pico 포트 보기
  sync    [--n 100]          노트북 ↔ Pico 시계 차이 (왕복이 가장 짧은 것)
  read-timing [--n 100]      읽기만: READ×6 과 SYNC_READ 왕복 시간
                             (토크 꺼진 팔로 해도 됨, 쓰기 없음)
  run --item 1|2|3 --read seq|sync --hold a|c --speed 200 --trials 10
                             실제 팔 시험 — 팔이 움직인다. 사람이 실행한다 (AGENTS.md 4번).
                             자세 두 개는 패널(estop_panel.py)에서 가르친 것을 쓴다.

쓰는 값: 목표 위치 · 속도(42번지)와 정지용 목표 위치(42번지 2바이트)만.
토크 · 보정 · ID · 속도 0 은 쓰지 않는다.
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
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import motion_test as mt  # noqa: E402
import pico_link  # noqa: E402

IDS = mt.IDS
READ_TIMEOUT_S = 0.02  # 읽기 하나(또는 SYNC_READ 한 번) 답 기다림
PULSE_MS = 50
AFTER_STOP_S = 1.0  # 정지 뒤 제동 기록 시간
# 위치 읽기 간격 50Hz (원격조작 루프처럼 사이가 빈다 → Pico 가 버스 빈 때를 찾음)
POLL_PERIOD_S = 0.02
TRIG_FRAC = (0.35, 0.65)  # 움직임 시간 중 이 사이 아무 때에 신호
OUT_DIR = Path.home() / "Thursday_logs" / "stop_bench"
U32 = 1 << 32


# ---------------- 패킷 ----------------
def sync_read_packet(ids, addr: int, n: int) -> bytes:
    return mt.packet(0xFE, 0x82, bytes([addr, n, *ids]))


def hold_packet(pos: dict[int, int]) -> bytes:
    """정지: 목표 위치(42번지 2바이트)만 쓴다. 속도는 이미 쓴 값 그대로 (Pico 정지와 같음)."""
    return mt.sync_write_packet(
        mt.ADDR_GOAL, {i: bytes([p & 0xFF, p >> 8]) for i, p in sorted(pos.items())}
    )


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


def positions_from(pkts: list[bytes], req: bytes) -> dict[int, int]:
    """상태 패킷들 → {id: 위치}. 되돌아온 요청(req 그대로)은 건너뜀."""
    got = {}
    for p in pkts:
        if p == req or len(p) != 8:  # 위치 답 = FF FF id 04 err lo hi chk
            continue
        got[p[2]] = p[5] | (p[6] << 8)
    return got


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

    def _ask(self, req: bytes, want: set[int]) -> dict[int, int]:
        self.ser.reset_input_buffer()
        self.ser.write(req)
        buf, got, t0 = b"", {}, self.clock()
        while self.clock() - t0 < READ_TIMEOUT_S:
            buf += self.ser.read(max(1, self.ser.in_waiting))
            pkts, buf = split_packets(buf)
            got.update({k: v for k, v in positions_from(pkts, req).items() if k in want})
            if want <= got.keys():
                break
        return got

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
        while time.perf_counter() < end:
            try:
                t, line = self.lines.get(timeout=max(0.0, end - time.perf_counter()))
            except queue.Empty:
                return None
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
def parse_trace(line: str) -> dict | None:
    if not line.startswith("TRACE "):
        return None
    d = kv(line)
    d["timeout"] = " timeout" in line
    return d


def laptop_stop(
    bus: FastBus, method: str, hold: str, cache: dict[int, int]
) -> tuple[dict, dict[str, float]]:
    """항목 2: 노트북이 세우기. A = 지금 읽어서, C = 저장값으로. 반환 (쓴 위치, 시각들)."""
    t = {"t_start": time.perf_counter()}
    pos = dict(cache) if hold == "c" and len(cache) == len(IDS) else bus.read(method)
    t["t_read"] = time.perf_counter()
    if pos:
        bus.write(hold_packet(pos))
    t["t_write"] = time.perf_counter()
    return pos, t


def run_trials(args) -> None:
    poses = mt.load_poses(mt.POSES_FILE)
    if not all(poses):
        sys.exit(f"자세 두 개가 없음 ({mt.POSES_FILE}) — 패널에서 먼저 가르치기")
    a, b = poses
    ports = pico_link.scan()
    if "control" not in ports or "follower_1" not in ports:
        sys.exit(f"Pico 포트를 못 찾음: {ports}")
    ctrl, bus = Ctrl.open(ports["control"]), FastBus.open(ports["follower_1"])
    motor = mt.main_motor(a, b)
    speed = mt.clamp_speed(args.speed)
    rows = []
    try:
        offset_us, rtt_us = ctrl.time_sync(100)
        print(f"시계 맞춤: 왕복 {rtt_us:.0f}µs (오차 ±{rtt_us / 2:.0f}µs 이내)")
        # 설정은 정지 상태에서만 바뀐다 → STOP → 설정 → 사람이 풀기 버튼
        ctrl.ask("STOP bench", "STATE")
        for cmd in (
            f"BENCH OBSERVE {1 if args.item == 2 else 0}",
            f"BENCH READ {args.read.upper()}",
            f"BENCH HOLD {args.hold.upper()}",
        ):
            r = ctrl.ask(cmd, "OK BENCH")
            if not r or r.startswith("ERR"):
                sys.exit(f"설정 실패: {cmd} → {r}")
        print(ctrl.ask("BENCH", "BENCH"))
        print("Pico 의 풀기 버튼을 누르세요")
        if not ctrl.wait(lambda s: s.startswith("STATE RUN"), 120):
            sys.exit("풀리지 않음")

        for k in range(args.trials):
            row = trial(ctrl, bus, args, a, b, motor, speed, offset_us)
            row.update(trial=k + 1, item=args.item, read=args.read, hold=args.hold, speed=speed)
            rows.append(row)
            dt, peak = row.get("dt_ms", "?"), row.get("peak_deg", "?")
            print(f"[{k + 1}/{args.trials}] dt {dt}ms · 밀림 {peak}°")
            if args.item != 2:  # Pico 가 세웠음 → 사람이 풀어야 다음
                print("  풀기 버튼을 누르세요 (다음 시행)")
                if not ctrl.wait(lambda s: s.startswith("STATE RUN"), 120):
                    break
    finally:
        if rows:
            print("저장:", save_rows(rows, f"item{args.item}_{args.read}_{args.hold}_{speed}"))
            dts = [float(r["dt_ms"]) for r in rows if r.get("dt_ms") != ""]
            print("정지 시간", fmt(summarize(dts)))
        bus.close()
        ctrl.close()


def trial(ctrl: Ctrl, bus: FastBus, args, a, b, motor: int, speed: int, offset_us: float) -> dict:
    # 1) 시작 자세로 가서 선다
    bus.write(mt.goal_packet(a, speed))
    end = time.perf_counter() + mt.travel_timeout(b, a, speed)
    while time.perf_counter() < end:
        cur = bus.read(args.read)
        if len(cur) == len(IDS) and mt.max_error([cur[i] for i in IDS], a) < mt.REACH_TOL:
            break
    time.sleep(0.3)
    # 2) 다른 자세로 출발, 중간에 신호
    ctrl.drain()
    ctrl.danger.clear()
    cache: dict[int, int] = {}
    trace: list[tuple[float, int]] = []
    t_go = time.perf_counter()
    bus.write(mt.goal_packet(b, speed))
    travel = abs(b[motor] - a[motor]) / speed
    t_trig = t_go + travel * random.uniform(*TRIG_FRAC)
    pulsed = False
    stopped_at = None
    row: dict = {"dt_ms": "", "laptop_recv_ms": "", "laptop_read_ms": "", "laptop_write_ms": ""}
    deadline = t_go + travel * 2 + 3.0
    if args.item == 1:
        print("  움직이는 동안 비상 정지 버튼을 누르세요")
    while time.perf_counter() < deadline:
        if args.item in (2, 3) and not pulsed and time.perf_counter() >= t_trig:
            ctrl.send(f"PULSE {PULSE_MS}")
            pulsed = True
        t_cycle = time.perf_counter()
        cur = bus.read(args.read, abort=ctrl.danger.is_set)
        now = time.perf_counter()
        if len(cur) == len(IDS):
            cache = cur
        if IDS[motor] in cur:
            trace.append((now, cur[IDS[motor]]))
        if args.item == 2 and ctrl.danger.is_set() and stopped_at is None:
            _, ts = laptop_stop(bus, args.read, args.hold, cache)
            t0_laptop = to_laptop_s(ctrl.danger_t0, offset_us, ctrl.danger_t)
            stopped_at = t0_laptop
            row.update(
                laptop_recv_ms=round((ctrl.danger_t - t0_laptop) * 1000, 3),
                laptop_read_ms=round((ts["t_read"] - ts["t_start"]) * 1000, 3),
                laptop_write_ms=round((ts["t_write"] - ts["t_read"]) * 1000, 3),
                laptop_wait_ms=round((ts["t_start"] - ctrl.danger_t) * 1000, 3),
            )
        for t, line in ctrl.drain():
            tr = parse_trace(line)
            if tr and tr.get("arm", "follower_1") == "follower_1":
                if tr["timeout"]:
                    row["note"] = "노트북이 2초 안에 안 세움"
                else:
                    row.update(
                        dt_ms=round(int(tr["dt_us"]) / 1000, 3),
                        path=tr.get("path", ""),
                        pico_read=tr.get("read", ""),
                        idle_ms=round(int(tr["idle_us"]) / 1000, 3) if "idle_us" in tr else "",
                        read_ms=round(int(tr["read_us"]) / 1000, 3) if "read_us" in tr else "",
                        write_ms=round(int(tr["write_us"]) / 1000, 3) if "write_us" in tr else "",
                        age_ms=round(int(tr["age_us"]) / 1000, 3) if "age_us" in tr else "",
                        ok=tr.get("ok", ""),
                    )
                    if stopped_at is None:
                        stopped_at = to_laptop_s(int(tr["t0"]), offset_us, t)
            if line.startswith("STATE STOP") and args.item in (1, 3) and stopped_at is None:
                stopped_at = t  # TRACE 가 오기 전 임시 (곧 TRACE t0 로 바뀜)
        if stopped_at is not None and now - stopped_at > AFTER_STOP_S and row["dt_ms"] != "":
            break
        # 다음 읽기까지 쉼. 항목 2 는 쉬는 중에 위험 신호가 오면 바로 깬다
        rest = POLL_PERIOD_S - (time.perf_counter() - t_cycle)
        if rest > 0:
            if args.item == 2 and stopped_at is None:
                ctrl.danger.wait(rest)
            else:
                time.sleep(rest)
    if stopped_at is not None and len(trace) >= 3:
        br = mt.analyze_brake(trace, stopped_at)
        row.update(
            peak_deg=round(br["peak_deg"], 2),
            dist_deg=round(br["deg"], 2),
            settle_s=round(br["settle_s"], 3),
            speed_before=round(br["speed"]),
            samples=br["samples"],
        )
    else:
        row["note"] = row.get("note", "") + " 정지 신호를 못 봄"
    return row


# ---------------- 실행 ----------------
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
    r.add_argument("--port", help="팔로워 포트 (기본: Pico follower_1)")
    t = sub.add_parser("run")
    t.add_argument("--item", type=int, choices=(1, 2, 3), required=True)
    t.add_argument("--read", choices=("seq", "sync"), required=True)
    t.add_argument("--hold", choices=("a", "c"), required=True)
    t.add_argument("--speed", type=int, default=mt.SPEED_DEFAULT)
    t.add_argument("--trials", type=int, default=10)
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
        bus = FastBus.open(args.port or pico_link.scan()["follower_1"])
        try:
            res = read_timing(bus, args.n)
        finally:
            bus.close()
        for m, s in res.items():
            print(f"{'READ×6' if m == 'seq' else 'SYNC_READ'}: {fmt(s)} · 실패 {s['fail']}")
        print("저장:", save_rows([{"method": m, **s} for m, s in res.items()], "read_timing"))
    elif args.cmd == "run":
        run_trials(args)


if __name__ == "__main__":
    main()
