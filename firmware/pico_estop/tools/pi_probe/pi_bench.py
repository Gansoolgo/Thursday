"""파이 5 정지 경로 측정 실행 도구 (12/09, B 실험) — 파이에서 돌린다.

질문: "파이 5 가 Pico 자리를 맡으면, 부하가 걸려도 정지 명령이 제때 나가는가?"
  커널 (기본 / PREEMPT_RT) × 설정 (기본 / SCHED_FIFO + mlockall + 코어 고정)
  × 부하 (없음 / stress-ng)

한 번의 시행:
  1. 무작위로 0.3~0.7초 쉰다 (파이 프로그램이 깊이 잠든 상태에서 엣지를 받게).
  2. Pico 제어 포트에 PULSE → Pico GP18 이 내려감
     → Pico GP16(관찰자, t0) + 파이 GPIO17 (pi_stop_probe 가 받음).
  3. pi_stop_probe 가 정지 명령(목표 = 현재 위치)을 팔로워 포트로
     → Pico 가 서보 선으로 내보낸 시각(t1).
  4. Pico TRACE dt_us (= t1 − t0, Pico 시계) + 파이 쪽 wake_us(스케줄링 대기) · write_us.

쓰는 값: 목표 위치(42번지) = 방금 읽은 현재 위치 → 팔은 움직이지 않는다.
그래도 서보에 쓰므로 사람이 실행한다.
설정은 Pico 정지 상태에서만 바뀐다 → 시작할 때 STOP → BENCH OBSERVE 1 → 사람이 풀기 버튼.

  python3 pi_bench.py --tag c2_stock_stress --load stress --count 1000 [--prio 80 --cpu 3 --mlock]
장치 없이 도는 부분은 tests/test_pi_bench.py 에서 시험한다.
"""

from __future__ import annotations

import argparse
import csv
import os
import queue
import random
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import pico_link  # noqa: E402
from stop_bench import IDS, Ctrl, FastBus, parse_trace, release  # noqa: E402

OUT_DIR = Path.home() / "Thursday_logs" / "pi_bench"
PROBE = HERE / "pi_stop_probe"
# AI 작업 흉내 부하. 고정해서 조건끼리 같게 (CPU 4 + 메모리 2 + 입출력 1)
STRESS_CMD = ["stress-ng", "--cpu", "4", "--vm", "2", "--vm-bytes", "256M", "--io", "1"]
ARM_NAMES = {"1": "follower_1", "2": "follower_2"}
OBSERVE_TIMEOUT_S = 2.0  # 펌웨어 OBSERVE_TIMEOUT_MS — 두 팔이 다 안 오면 Pico 가 이만큼 기다림
ADDR_TORQUE = 40


# ---------------- 장치 없이 시험되는 부분 ----------------
def parse_cmdline(text: str) -> dict[str, str]:
    """/proc/cmdline → 실시간 관련 값만 (isolcpus · nohz_full · rcu_nocbs · irqaffinity)."""
    out = {}
    for tok in text.split():
        k, _, v = tok.partition("=")
        if k in ("isolcpus", "nohz_full", "rcu_nocbs", "irqaffinity"):
            out[k] = v
    return out


def is_rt_kernel(uname_version: str, realtime_flag: str | None) -> bool:
    """/sys/kernel/realtime 가 1 이거나 uname -v 에 PREEMPT_RT."""
    return (realtime_flag or "").strip() == "1" or "PREEMPT_RT" in uname_version


def parse_probe_line(line: str) -> dict | None:
    """pi_stop_probe 의 CSV 줄 → dict. 머리줄 · # 줄 · READY 는 None."""
    parts = line.strip().split(",")
    if len(parts) != 7 or not parts[0].isdigit():
        return None
    seq, lseq, edge, wake, written, wake_us, write_us = parts
    return {
        "seq": int(seq),
        "line_seqno": int(lseq),
        "edge_ns": int(edge),
        "wake_ns": int(wake),
        "written_ns": int(written),
        "wake_us": float(wake_us),
        "write_us": float(write_us),
    }


def percentile(sorted_v: list[float], q: float) -> float:
    """가장 가까운 순위 (보간 없음). sorted_v 는 정렬된 값."""
    if not sorted_v:
        return float("nan")
    k = min(len(sorted_v) - 1, max(0, round(q * (len(sorted_v) - 1))))
    return sorted_v[k]


def summarize_us(values: list[float]) -> dict:
    v = sorted(values)
    if not v:
        return {"n": 0}
    return {
        "n": len(v),
        "median": percentile(v, 0.5),
        "p99": percentile(v, 0.99),
        "p999": percentile(v, 0.999),
        "max": v[-1],
    }


def fmt_us(s: dict) -> str:
    if not s.get("n"):
        return "없음"
    return (
        f"n={s['n']} 가운데 {s['median']:.0f}µs · p99 {s['p99']:.0f} · p99.9 {s['p999']:.0f}"
        f" · 최대 {s['max']:.0f}"
    )


def trial_rows(k: int, probe: dict | None, traces: dict[str, int], arms: list[str]) -> list[dict]:
    """시행 하나 → 팔마다 한 줄. 빠진 값은 빈칸 (지어내지 않음)."""
    rows = []
    for a in arms:
        dt = traces.get(a)
        rows.append(
            {
                "trial": k,
                "arm": a,
                "pico_dt_us": "" if dt is None else dt,
                "pi_wake_us": "" if probe is None else probe["wake_us"],
                "pi_write_us": "" if probe is None else probe["write_us"],
                "probe_seq": "" if probe is None else probe["seq"],
            }
        )
    return rows


# ---------------- 장치 ----------------
def system_info() -> dict:
    u = os.uname()
    flag = None
    try:
        flag = Path("/sys/kernel/realtime").read_text()
    except OSError:
        pass
    try:
        cmd = parse_cmdline(Path("/proc/cmdline").read_text())
    except OSError:
        cmd = {}
    return {
        "kernel": u.release,
        "rt": int(is_rt_kernel(u.version, flag)),
        **{k: cmd.get(k, "") for k in ("isolcpus", "nohz_full", "rcu_nocbs", "irqaffinity")},
    }


class Probe:
    """pi_stop_probe 를 띄우고 CSV 줄을 큐로 받는다."""

    def __init__(self, ttys: list[str], args):
        cmd = [str(PROBE), *sum((["--tty", t] for t in ttys), []), "--line", str(args.line)]
        if args.chip:
            cmd += ["--chip", args.chip]
        if args.prio:
            cmd += ["--prio", str(args.prio)]
        if args.cpu >= 0:
            cmd += ["--cpu", str(args.cpu)]
        if args.mlock:
            cmd += ["--mlock"]
        self.cmd = cmd
        self.p = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True, bufsize=1)
        self.events: queue.Queue = queue.Queue()
        self.ready = threading.Event()
        self.header = ""
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self) -> None:
        for line in self.p.stdout:
            if line.startswith("# "):
                self.header = line[2:].strip()
            elif line.startswith("READY"):
                self.ready.set()
            elif (ev := parse_probe_line(line)) is not None:
                self.events.put(ev)

    def next_event(self, timeout: float) -> dict | None:
        try:
            return self.events.get(timeout=timeout)
        except queue.Empty:
            return None

    def close(self) -> None:
        if self.p.poll() is None:
            self.p.terminate()
            try:
                self.p.wait(2)
            except subprocess.TimeoutExpired:
                self.p.kill()


def read_torque(port: str) -> str:
    """토크 상태 (읽기만). 기록용."""
    bus = FastBus.open(port)
    try:
        vals = bus.read_regs(ADDR_TORQUE, 1)
        return " ".join(f"{i}:{vals.get(i, '?')}" for i in IDS)
    finally:
        bus.close()


def run(args) -> None:
    if not PROBE.exists():
        sys.exit(f"{PROBE} 없음 — README 의 빌드부터")
    ports = pico_link.scan()
    arms = [ARM_NAMES[a] for a in args.arms.split(",")]
    missing = [a for a in [*arms, "control"] if a not in ports]
    if missing:
        sys.exit(f"Pico 포트를 못 찾음: {missing} (찾은 것 {ports})")

    info = system_info()
    torque = {a: read_torque(ports[a]) for a in arms}  # probe 가 포트를 잡기 전에
    print("시스템:", info, "· 토크:", torque)

    ctrl = Ctrl.open(ports["control"])
    stress = None
    probe = None
    rows: list[dict] = []
    try:
        ctrl.ask("STOP pi_bench", "STATE")
        for cmd in ("BENCH DEFAULT", "BENCH OBSERVE 1"):
            r = ctrl.ask(cmd, "OK BENCH")
            if not r or r.startswith("ERR"):
                sys.exit(f"설정 실패: {cmd} → {r}")
        print(ctrl.ask("BENCH", "BENCH"))
        if not release(ctrl, args.auto_release, "Pico 의 풀기 버튼을 누르세요"):
            sys.exit("풀리지 않음")

        probe = Probe([ports[a] for a in arms], args)
        if not probe.ready.wait(5):
            sys.exit(f"pi_stop_probe 가 준비되지 않음: {' '.join(probe.cmd)}")
        print("probe:", probe.header)
        if args.load == "stress":
            stress = subprocess.Popen(
                STRESS_CMD, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
            time.sleep(args.warmup)  # 부하가 자리 잡게

        meta = {
            "tag": args.tag,
            "load": args.load,
            "stress_cmd": " ".join(STRESS_CMD) if stress else "",
            "prio": args.prio,
            "cpu": args.cpu,
            "mlock": int(args.mlock),
            **info,
        }
        for k in range(1, args.count + 1):
            time.sleep(random.uniform(args.gap_min, args.gap_max))
            ctrl.drain()
            t_pulse = time.perf_counter()
            ctrl.send(f"PULSE {args.pulse_ms}")
            traces: dict[str, int] = {}
            end = t_pulse + OBSERVE_TIMEOUT_S + 1.0
            while len(traces) < len(arms) and time.perf_counter() < end:
                got = ctrl.wait(
                    lambda s: s.startswith("TRACE src=DANGER"), end - time.perf_counter()
                )
                if not got:
                    break
                tr = parse_trace(got[1])
                if tr["timeout"]:
                    break
                traces[tr["arm"]] = int(tr["dt_us"])
            ev = probe.next_event(1.0)
            while ev is not None and ev["seq"] < k:  # 앞 시행에서 늦게 온 줄은 버림 (짝 맞추기)
                ev = probe.next_event(1.0)
            for r in trial_rows(k, ev, traces, arms):
                rows.append({**r, **meta})
            if len(arms) < 2:  # Pico 는 두 팔을 다 볼 때까지 기다림 → 시간 초과까지 쉼
                time.sleep(max(0.0, t_pulse + OBSERVE_TIMEOUT_S + 0.1 - time.perf_counter()))
            if k % 50 == 0 or k == args.count:
                dts = [float(r["pico_dt_us"]) for r in rows if r["pico_dt_us"] != ""]
                print(f"[{k}/{args.count}] Pico 시계 정지 시간:", fmt_us(summarize_us(dts)))
    finally:
        if stress:
            stress.terminate()
        if probe:
            probe.close()
        ctrl.close()
        if rows:
            OUT_DIR.mkdir(parents=True, exist_ok=True)
            path = OUT_DIR / f"{time.strftime('%Y%m%d_%H%M%S')}_{args.tag}.csv"
            keys = list(dict.fromkeys(k for r in rows for k in r))
            with path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=keys)
                w.writeheader()
                w.writerows(rows)
            print("저장:", path)
            for a in arms:
                dts = [
                    float(r["pico_dt_us"]) for r in rows if r["arm"] == a and r["pico_dt_us"] != ""
                ]
                print(f"{a} 펄스 → 정지 명령 송신 (Pico 시계):", fmt_us(summarize_us(dts)))
            wakes = sorted({(r["trial"], r["pi_wake_us"]) for r in rows if r["pi_wake_us"] != ""})
            print(
                "파이 스케줄링 대기 (커널 엣지 → 프로그램 깨어남):",
                fmt_us(summarize_us([w for _, w in wakes])),
            )
            lost = sum(1 for r in rows if r["pico_dt_us"] == "")
            if lost:
                print(f"주의: Pico 기록이 빠진 줄 {lost}개 (시간 초과)")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "--tag", required=True, help="조건 이름 (파일 이름에 들어감), 예: c4_rt_tuned_stress"
    )
    ap.add_argument("--load", choices=("none", "stress"), default="none")
    ap.add_argument("--count", type=int, default=1000)
    ap.add_argument(
        "--arms", default="1,2", help="1,2 (기본) 또는 1 — 한 팔이면 시행마다 2초 더 걸림"
    )
    ap.add_argument("--prio", type=int, default=0, help="SCHED_FIFO 우선순위, 0 = 끔")
    ap.add_argument(
        "--cpu", type=int, default=-1, help="코어 고정, -1 = 끔 (isolcpus 와 같은 번호)"
    )
    ap.add_argument("--mlock", action="store_true")
    ap.add_argument("--line", type=int, default=17, help="파이 GPIO 번호 (BCM), 기본 17 = 핀 11")
    ap.add_argument("--chip", default="", help="비우면 RP1 칩 자동")
    ap.add_argument("--pulse-ms", type=int, default=20)
    ap.add_argument("--gap-min", type=float, default=0.3)
    ap.add_argument("--gap-max", type=float, default=0.7)
    # 시작 풀기는 원격(RELEASE)이 기본: 실험용 펌웨어는 노트북 STOP 으로 선 것만 풀어 줌.
    # 평소 펌웨어이거나 버튼으로 선 경우는 거부되어 사람이 풀기 버튼 (원격 실험 중에도 안전)
    ap.add_argument(
        "--no-auto-release",
        dest="auto_release",
        action="store_false",
        help="원격 풀기를 쓰지 않고 사람이 풀기 버튼",
    )
    ap.add_argument("--warmup", type=float, default=5.0, help="부하 시작 후 기다림 (초)")
    run(ap.parse_args(argv))


if __name__ == "__main__":
    main()
