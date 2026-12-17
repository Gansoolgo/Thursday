"""앱 안 시간 재기 — 앱 코드를 고치지 않고, 앱을 켤 때 주요 함수에 '시작 · 끝 시각 재기'만 씌운다.

    .venv\\Scripts\\python.exe spikes\\perf_trace.py                 # = python -m app.ui.v2 (실제 장비)
    .venv\\Scripts\\python.exe spikes\\perf_trace.py --mock          # 뒤의 인자는 앱에 그대로 넘긴다
    .venv\\Scripts\\python.exe spikes\\perf_trace.py --robot         # 팔에 동작 명령 보내는 시간도 잰다
    .venv\\Scripts\\python.exe spikes\\perf_trace.py --summary logs\\perf\\<파일>.jsonl

주의: 실제 장비로 켜면 `python -m app.ui.v2` 와 똑같이 켜자마자 팔이 움직인다 (start_fold).

결과: logs/perf/<날짜_시각>.jsonl (logs/ 는 git 에 안 올라간다). 한 줄 = 함수 한 번 또는 1초 묶음.
- 한 번마다: {"t": 끝난 벽시계 시각, "fn": 이름, "ms": 걸린 시간, "th": 스레드, "dev": 장치, "n": 결과 수, "err": 예외}
- 1초 묶음 (카메라 읽기처럼 자주 부르는 것): {"t", "fn", "agg": 1, "count", "ms_mean", "ms_max", "got"}
  got = 화면이 실제로 온 횟수 → 초당 화면 수(fps)

재는 함수 (모두 모듈 속성으로 불리는 것을 12/14 확인. 이름을 직접 import 해 쓰는 곳은 안 잡힌다):
- 모델: backend.whisper_transcribe · llm_generate_json · soma_segmentation · palm_segmentation ·
  hand_landmarks · hand_centers
- 판단: planner.plan_hybrid · safety_gate.validate · world_state.build_world_state
- 관절 계산: analytic_ik.solve_ik · ik.solve_ik · ik.solve_numeric
- 카메라 읽기 (1초 묶음): HP60CCamera.read · USBCamera.read
- --robot 일 때만: SO101Arm.send_joints (장치 제어 경로라 기본은 끔. 감싸도 시간만 재고 결과 · 예외는 그대로)

감싸개는 결과 · 예외를 바꾸지 않는다. 기록 실패는 앱에 영향을 주지 않게 삼킨다.
"""

from __future__ import annotations

import functools
import importlib
import json
import runpy
import statistics
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))  # spikes 에서 실행해도 app 을 찾게
OUT_DIR = ROOT / "logs" / "perf"

# (모듈, 속성 경로, 묶음 여부, 장치 인자 이름)
TARGETS = [
    ("app.vision.backend", "whisper_transcribe", False, "device"),
    ("app.vision.backend", "llm_generate_json", False, "device"),
    ("app.vision.backend", "soma_segmentation", False, "device"),
    ("app.vision.backend", "palm_segmentation", False, "device"),
    ("app.vision.backend", "hand_landmarks", False, None),
    ("app.vision.backend", "hand_centers", False, None),
    ("app.core.planner", "plan_hybrid", False, None),
    ("app.core.safety_gate", "validate", False, None),
    ("app.vision.world_state", "build_world_state", False, None),
    ("app.skills.analytic_ik", "solve_ik", False, None),
    ("app.skills.ik", "solve_ik", False, None),
    ("app.skills.ik", "solve_numeric", False, None),
    ("app.hw.camera", "HP60CCamera.read", True, None),
    ("app.hw.camera", "USBCamera.read", True, None),
]
ROBOT_TARGETS = [("app.hw.robot", "SO101Arm.send_joints", False, None)]


class Sink:
    """여러 스레드에서 오는 기록을 한 파일에 쓴다. 자주 부르는 함수는 1초씩 묶는다."""

    def __init__(self, path: Path):
        self.path = path
        self.f = path.open("a", encoding="utf-8")
        self.lock = threading.Lock()
        self.agg: dict[str, list] = {}  # fn → [count, sum_ms, max_ms, got]
        self.last_flush = time.monotonic()

    def write(self, row: dict) -> None:
        try:
            line = json.dumps(row, ensure_ascii=False)
            with self.lock:
                self.f.write(line + "\n")
                self._maybe_flush()
        except Exception:  # noqa: BLE001 — 기록 실패가 앱을 멈추면 안 된다
            pass

    def add(self, fn: str, ms: float, got: bool) -> None:
        with self.lock:
            a = self.agg.setdefault(fn, [0, 0.0, 0.0, 0])
            a[0] += 1
            a[1] += ms
            a[2] = max(a[2], ms)
            a[3] += int(got)
            self._maybe_flush()

    def _maybe_flush(self) -> None:
        now = time.monotonic()
        if now - self.last_flush < 1.0:
            return
        span = now - self.last_flush
        self.last_flush = now
        t = round(time.time(), 3)
        for fn, (n, s, mx, got) in self.agg.items():
            if n:
                row = {"t": t, "fn": fn, "agg": 1, "count": n, "ms_mean": round(s / n, 3)}
                row |= {"ms_max": round(mx, 3), "got": got, "span_s": round(span, 2)}
                self.f.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.agg = {}
        self.f.flush()

    def close(self) -> None:
        with self.lock:
            self.last_flush = 0.0
            self._maybe_flush()
            self.f.close()


def _size(r) -> int | None:
    try:
        return len(r) if isinstance(r, (list, tuple, dict)) else None
    except Exception:  # noqa: BLE001
        return None


def wrap(sink: Sink, name: str, fn, agg: bool, dev_arg: str | None):
    @functools.wraps(fn)
    def inner(*args, **kwargs):
        t0 = time.perf_counter()
        err = None
        try:
            r = fn(*args, **kwargs)
            return r
        except BaseException as e:
            err = type(e).__name__
            r = None
            raise
        finally:
            ms = (time.perf_counter() - t0) * 1000
            try:
                if agg:
                    got = isinstance(r, tuple) and bool(r) and r[0] is not None
                    sink.add(name, ms, got)
                else:
                    row = {"t": round(time.time(), 3), "fn": name, "ms": round(ms, 3)}
                    row["th"] = threading.current_thread().name
                    if dev_arg:
                        dev = kwargs.get(dev_arg)
                        if dev is None and len(args) > 1:
                            dev = args[1]
                        if isinstance(dev, str):
                            row["dev"] = dev
                    n = _size(r)
                    if n is not None:
                        row["n"] = n
                    if err:
                        row["err"] = err
                    sink.write(row)
            except Exception:  # noqa: BLE001
                pass

    inner.__perf_wrapped__ = True
    return inner


def install(sink: Sink, robot: bool) -> list[str]:
    done = []
    for mod_name, path, agg, dev_arg in TARGETS + (ROBOT_TARGETS if robot else []):
        try:
            mod = importlib.import_module(mod_name)
            owner = mod
            parts = path.split(".")
            for p in parts[:-1]:
                owner = getattr(owner, p)
            fn = getattr(owner, parts[-1])
            if getattr(fn, "__perf_wrapped__", False):
                continue
            setattr(
                owner, parts[-1], wrap(sink, f"{mod_name.split('.')[-1]}.{path}", fn, agg, dev_arg)
            )
            done.append(path)
        except Exception as e:  # noqa: BLE001
            print(f"[perf] {mod_name}.{path} 못 감쌈: {type(e).__name__}: {e}")
    return done


def summary(path: Path) -> None:
    calls: dict[str, list[float]] = {}
    devs: dict[str, set] = {}
    aggs: dict[str, list[dict]] = {}
    errs: dict[str, int] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        fn = d.get("fn", "?")
        if d.get("agg"):
            aggs.setdefault(fn, []).append(d)
            continue
        if d.get("dev"):
            fn = f"{fn} @{d['dev']}"  # 장치마다 따로 센다 (CPU · GPU · NPU 비교)
        calls.setdefault(fn, []).append(float(d.get("ms", 0)))
        if d.get("dev"):
            devs.setdefault(fn, set()).add(d["dev"])
        if d.get("err"):
            errs[fn] = errs.get(fn, 0) + 1
    print(f"{path.name}")
    print(
        f"{'함수':40s} {'횟수':>6s} {'중앙':>9s} {'평균':>9s} {'95%':>9s} {'최대':>9s}  장치 · 예외"
    )
    for fn, v in sorted(calls.items()):
        v.sort()
        p95 = v[min(len(v) - 1, int(len(v) * 0.95))]
        extra = " ".join(sorted(devs.get(fn, ()))) + (f" 예외 {errs[fn]}" if fn in errs else "")
        print(
            f"{fn:40s} {len(v):6d} {statistics.median(v):8.1f}ms {statistics.fmean(v):8.1f}ms "
            f"{p95:8.1f}ms {v[-1]:8.1f}ms  {extra}"
        )
    for fn, rows in sorted(aggs.items()):
        span = sum(r.get("span_s", 1.0) for r in rows) or 1.0
        n = sum(r["count"] for r in rows)
        got = sum(r.get("got", 0) for r in rows)
        mean = sum(r["ms_mean"] * r["count"] for r in rows) / max(n, 1)
        mx = max(r["ms_max"] for r in rows)
        print(
            f"{fn:40s} 읽기 {n}번 ({n / span:.1f}/초), 화면 온 것 {got / span:.1f}/초, "
            f"읽기 평균 {mean:.2f}ms · 최대 {mx:.1f}ms"
        )


def main() -> int:
    argv = sys.argv[1:]
    if argv[:1] == ["--summary"]:
        if len(argv) < 2:
            print("--summary 뒤에 파일 경로를 주세요")
            return 2
        summary(Path(argv[1]))
        return 0
    robot = "--robot" in argv
    app_argv = [a for a in argv if a != "--robot"]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"{datetime.now():%Y-%m-%d_%H%M%S}.jsonl"
    sink = Sink(out)
    done = install(sink, robot)
    print(f"[perf] 기록: {out}")
    print(f"[perf] 감싼 함수 {len(done)}개: {', '.join(done)}")
    sys.argv = ["app.ui.v2", *app_argv]
    try:
        runpy.run_module("app.ui.v2", run_name="__main__", alter_sys=True)
    except SystemExit as e:
        return int(e.code or 0) if isinstance(e.code, int) else 0
    finally:
        sink.close()
        print(f"[perf] 끝: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
