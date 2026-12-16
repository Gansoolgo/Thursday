"""노트북 자원 기록 — CPU · GPU · NPU · 메모리 · 전력 · 온도를 1초마다 CSV 로 남긴다 (D-05 · D-17 근거용).

앱(python -m app.ui.v2)과 따로 켠다. 로봇을 움직이지 않는다. Windows 전용.

    .venv\\Scripts\\python.exe spikes\\resource_monitor.py            # 기록 (Ctrl+C 로 끝)
    .venv\\Scripts\\python.exe spikes\\resource_monitor.py --note "7조각 1판"
    .venv\\Scripts\\python.exe spikes\\resource_monitor.py --summary logs\\resource\\<파일>.csv

결과: logs/resource/<날짜_시각>.csv (logs/ 는 git 에 안 올라간다).

값을 읽는 곳 (12/14 이 노트북에서 확인):
- CPU · 메모리 · 앱 프로세스: psutil. 앱 = 명령줄에 app.ui.v2 가 들어간 python.
- GPU · NPU 사용률: Windows 성능 카운터 GPU Engine (작업 관리자와 같은 값). 어댑터별 · 엔진별로 더한다.
  NPU(Intel AI Boost) 는 compute 엔진만 있고 3d 가 없는 어댑터로 고른다 (12/14: hand3 를 NPU 로 돌리면
  그 어댑터 compute 가 73~76%). iGPU 는 videodecode 가 있는 어댑터.
- 전력: Energy Meter (RAPL). pkg = CPU 패키지 전체, cores = CPU 코어(pp0), gfx = 내장 그래픽(pp1).
  NPU 전력은 따로 나오지 않고 pkg 안에 들어간다.
- 온도: Thermal Zone Information (ACPI 온도 구역, °C). 어느 구역이 어느 부품인지는 확인하지 못함.
- 성능 제한: Processor Information(_Total) 의 % Performance Limit. 100 = 제한 없음으로 보이고, 열 · 전력
  때문에 클럭을 막으면 내려간다 (12/14 평상시 100. 내려가는 것은 아직 보지 못함).
- 간격: GPU Engine 인스턴스가 많아 한 줄에 약 2초 걸린다 (12/14). --interval 은 그보다 짧게 못 한다.
- 앱 프로세스: 명령줄에 app.ui.v2 또는 perf_trace.py 가 있는 python. venv 의 python.exe 는 실행기 + 실제 프로세스 2개로 보인다. 둘을 더한다.
- 전원: 충전기 연결 여부 · 배터리 충전 · 방전 mW (root/wmi BatteryStatus).
"""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "logs" / "resource"

# PowerShell 이 1초마다 JSON 한 줄을 낸다. Get-Counter 를 매번 새로 불러 새로 생긴 프로세스의
# GPU 엔진도 잡는다 (와일드카드를 처음 한 번만 펼치는 typeperf 와 다름).
PS_LOOP = r"""
$ErrorActionPreference = 'SilentlyContinue'
$paths = @(
  '\GPU Engine(*)\Utilization Percentage',
  '\Energy Meter(*)\Power',
  '\Thermal Zone Information(*)\High Precision Temperature',
  '\Processor Information(_Total)\% Performance Limit',
  '\Processor Information(_Total)\% Processor Performance',
  '\Processor Information(_Total)\Processor Frequency'
)
while ($true) {
  $s = (Get-Counter -Counter $paths -SampleInterval 1 -MaxSamples 1).CounterSamples
  $b = Get-CimInstance -Namespace root/wmi -ClassName BatteryStatus | Select-Object -First 1
  $o = @{
    c = @($s | ForEach-Object { [pscustomobject]@{ p = $_.Path; i = $_.InstanceName; v = [double]$_.CookedValue } })
    ac = [bool]$b.PowerOnline; chg = [int]$b.ChargeRate; dis = [int]$b.DischargeRate
  }
  [Console]::Out.WriteLine(($o | ConvertTo-Json -Compress -Depth 4))
  [Console]::Out.Flush()
}
"""

FIELDS = [
    "time",
    "t_s",
    "cpu_pct",
    "cpu_max_core_pct",
    "cpu_freq_pct",
    "cpu_freq_mhz",
    "perf_limit_pct",
    "ram_used_gb",
    "ram_pct",
    "igpu_3d_pct",
    "igpu_compute_pct",
    "igpu_video_pct",
    "npu_pct",
    "app_cpu_pct",
    "app_ram_gb",
    "app_igpu_pct",
    "app_npu_pct",
    "pkg_w",
    "cores_w",
    "gfx_w",
    "temp_max_c",
    "temps_c",
    "ac",
    "charge_mw",
    "discharge_mw",
    "note",
]


def _app_pids() -> list[psutil.Process]:
    out = []
    for p in psutil.process_iter(["name", "cmdline"]):
        cmd = " ".join(p.info.get("cmdline") or [])
        is_app = "app.ui.v2" in cmd or "perf_trace.py" in cmd  # 시간 재기 실행기로 켠 앱도 (12/14)
        if "python" in (p.info.get("name") or "").lower() and is_app and "--summary" not in cmd:
            out.append(p)
    return out


def _gpu(samples: list) -> dict:
    """GPU Engine 카운터 → 어댑터(luid)별 엔진 사용률 합 · 프로세스별 합."""
    by_ad: dict[str, dict[str, float]] = {}
    by_pid: dict[tuple[int, str], float] = {}
    for path, inst, val in samples:
        if "gpu engine" not in path.lower():
            continue
        try:
            pid = int(inst.split("pid_")[1].split("_")[0])
            luid = "luid_" + inst.split("luid_")[1].split("_phys")[0]
            eng = inst.split("engtype_")[1]
        except (IndexError, ValueError):
            continue
        by_ad.setdefault(luid, {})
        by_ad[luid][eng] = by_ad[luid].get(eng, 0.0) + val
        by_pid[(pid, luid)] = by_pid.get((pid, luid), 0.0) + val
    npu = next((a for a, e in by_ad.items() if "compute" in e and "3d" not in e), None)
    igpu = next((a for a, e in by_ad.items() if "videodecode" in e), None)
    return {"ad": by_ad, "pid": by_pid, "npu": npu, "igpu": igpu}


def _pct(v: float) -> float:
    return round(min(100.0, max(0.0, v)), 1)


def record(note: str, interval_s: float) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"{datetime.now():%Y-%m-%d_%H%M%S}.csv"
    ps = subprocess.Popen(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", PS_LOOP],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
    )
    psutil.cpu_percent(percpu=True)
    apps: dict[int, psutil.Process] = {}
    t0 = time.monotonic()
    n = 0
    print(f"기록 시작: {out}  (Ctrl+C 로 끝)")
    try:
        with out.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            w.writeheader()
            for line in ps.stdout:
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue
                raw = d.get("c") or []
                raw = [raw] if isinstance(raw, dict) else raw
                c = [(x.get("p") or "", x.get("i") or "", float(x.get("v") or 0.0)) for x in raw]
                g = _gpu(c)
                ig, np_ = g["ad"].get(g["igpu"], {}), g["ad"].get(g["npu"], {})
                cores = psutil.cpu_percent(percpu=True)
                vm = psutil.virtual_memory()
                for p in _app_pids():
                    if p.pid not in apps:
                        apps[p.pid] = p
                        p.cpu_percent()
                app_cpu = app_ram = 0.0
                for pid, p in list(apps.items()):
                    try:
                        app_cpu += p.cpu_percent() / psutil.cpu_count()
                        app_ram += p.memory_info().rss / 1e9
                    except psutil.Error:
                        apps.pop(pid)
                app_ig = sum(
                    v for (pid, a), v in g["pid"].items() if pid in apps and a == g["igpu"]
                )
                app_np = sum(v for (pid, a), v in g["pid"].items() if pid in apps and a == g["npu"])

                def ctr(key: str, c=c) -> list[tuple[str, float]]:
                    return [(i, v) for p_, i, v in c if key in p_.lower()]

                energy = dict(ctr("energy meter"))
                temps = [round(v / 10 - 273.15, 1) for _, v in ctr("thermal zone")]
                freq_pct = next((v for _, v in ctr("% processor performance")), 0.0)
                freq = next((v for _, v in ctr("processor frequency")), 0.0)
                row = {
                    "time": datetime.now().strftime("%H:%M:%S"),
                    "t_s": round(time.monotonic() - t0, 1),
                    "cpu_pct": round(sum(cores) / len(cores), 1),
                    "cpu_max_core_pct": round(max(cores), 1),
                    "cpu_freq_pct": round(freq_pct, 1),
                    "cpu_freq_mhz": round(freq * freq_pct / 100) if freq else "",
                    "perf_limit_pct": round(
                        next((v for _, v in ctr("% performance limit")), 0.0), 1
                    ),
                    "ram_used_gb": round(vm.used / 1e9, 2),
                    "ram_pct": vm.percent,
                    "igpu_3d_pct": _pct(ig.get("3d", 0.0)),
                    "igpu_compute_pct": _pct(ig.get("compute", 0.0)),
                    "igpu_video_pct": _pct(
                        ig.get("videodecode", 0.0) + ig.get("videoprocessing", 0.0)
                    ),
                    "npu_pct": _pct(np_.get("compute", 0.0)),
                    "app_cpu_pct": round(app_cpu, 1),
                    "app_ram_gb": round(app_ram, 2),
                    "app_igpu_pct": _pct(app_ig),
                    "app_npu_pct": _pct(app_np),
                    "pkg_w": round(energy.get("rapl_package0_pkg", 0.0) / 1000, 2),
                    "cores_w": round(energy.get("rapl_package0_pp0", 0.0) / 1000, 2),
                    "gfx_w": round(energy.get("rapl_package0_pp1", 0.0) / 1000, 2),
                    "temp_max_c": max(temps) if temps else "",
                    "temps_c": " ".join(str(t) for t in temps),
                    "ac": int(bool(d.get("ac"))),
                    "charge_mw": d.get("chg", ""),
                    "discharge_mw": d.get("dis", ""),
                    "note": note,
                }
                w.writerow(row)
                f.flush()
                n += 1
                if n % 10 == 1:
                    print(
                        f"{row['time']} CPU {row['cpu_pct']}% · iGPU {row['igpu_3d_pct']}/"
                        f"{row['igpu_compute_pct']}% · NPU {row['npu_pct']}% · 패키지 {row['pkg_w']}W · "
                        f"최고 {row['temp_max_c']}°C · 앱 {len(apps)}개"
                    )
                time.sleep(max(0.0, interval_s - 1.0))
    except KeyboardInterrupt:
        pass
    finally:
        ps.kill()
    print(f"끝: {n}줄 → {out}")
    return out


def summary(path: Path) -> None:
    """CSV 하나의 평균 · 최대 (발표 표에 옮길 값)."""
    with path.open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        print("빈 파일")
        return
    print(f"{path.name}: {len(rows)}줄, {rows[0]['time']} ~ {rows[-1]['time']}")
    for k in FIELDS:
        vals = []
        for r in rows:
            try:
                vals.append(float(r[k]))
            except (TypeError, ValueError):
                pass
        if vals and k not in ("t_s", "ac"):
            print(f"  {k:18s} 평균 {sum(vals) / len(vals):8.2f}   최대 {max(vals):8.2f}")


def main() -> int:
    if sys.platform != "win32":
        print("Windows 전용입니다")
        return 1
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--note", default="", help="CSV 의 note 칸에 넣을 말 (예: 7조각 1판)")
    ap.add_argument("--interval", type=float, default=1.0, help="기록 간격 초 (1 이상)")
    ap.add_argument("--summary", type=Path, help="기록한 CSV 의 평균 · 최대만 본다")
    a = ap.parse_args()
    if a.summary:
        summary(a.summary)
    else:
        record(a.note, max(1.0, a.interval))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
