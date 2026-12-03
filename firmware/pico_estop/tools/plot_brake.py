"""Pico 하드웨어 정지 vs 노트북 소프트웨어 정지 — 제동 비교 그래프 (#13).

패널 "움직임 시험" 이 남긴 위치 기록 CSV(t_from_stop_ms, 위치)를 속도별로 짝지어 그린다.

    python firmware/pico_estop/tools/plot_brake.py --out docs/records/experiments/img \\
        --pair 200 ~/Thursday_logs/estop_trace/20261203_151550.csv 20261203_153009.csv ...

--pair 속도 PICO.csv 노트북.csv 를 속도마다 한 번씩. 상대 경로 CSV 는 --dir 에서 찾는다.
그림 두 장: <out>/2026-12-03_13_brake_trace.png (시간에 따른 밀림), _brake_peak.png (최대 밀림).
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

STEP_DEG = 360.0 / 4096
PICO, LAPTOP = "#257de0", "#f47230"  # 기본 팔레트 1 · 2번 (검사 통과, 주황은 대비 약해 이름표 붙임)
INK, INK2, GRID = "#1f2933", "#6b7785", "#e3e7ee"
plt.rcParams.update(
    {
        "font.family": "Malgun Gothic",
        "axes.unicode_minus": False,
        "axes.edgecolor": GRID,
        "axes.labelcolor": INK2,
        "xtick.color": INK2,
        "ytick.color": INK2,
        "axes.spines.top": False,
        "axes.spines.right": False,
    }
)


def load(path: Path) -> list[tuple[float, int]]:
    rows = list(csv.reader(path.open(encoding="utf-8")))[1:]
    return [(float(a), int(b)) for a, b in rows]


def interp(d, t):
    for (t0, p0), (t1, p1) in zip(d, d[1:], strict=False):
        if t0 <= t <= t1:
            return p0 + (p1 - p0) * (t - t0) / (t1 - t0) if t1 > t0 else p1
    return d[-1][1] if t > d[-1][0] else d[0][1]


def forward_deg(d) -> list[tuple[float, float]]:
    """정지 순간 위치에서 '가던 방향으로' 더 간 각도 (°)."""
    at = interp(d, 0.0)
    sign = 1.0 if at - interp(d, -100.0) >= 0 else -1.0
    return [(t, (p - at) * sign * STEP_DEG) for t, p in d]


def peak(series):
    after = [(t, v) for t, v in series if t >= 0]
    return max(after, key=lambda x: x[1])


def plot_trace(pairs, out: Path, cmd_ms: dict[str, float]) -> Path:
    fig, axes = plt.subplots(1, len(pairs), figsize=(13, 4.6), sharey=True, dpi=150)
    for ax, (label, pico, lap) in zip(axes, pairs, strict=True):
        ps, ls = forward_deg(pico), forward_deg(lap)
        ax.axhline(0, color=GRID, lw=1)
        ax.grid(axis="y", color=GRID, lw=0.8)
        ax.plot(*zip(*[x for x in ps if -150 <= x[0] <= 600], strict=True), color=PICO, lw=2)
        ax.plot(*zip(*[x for x in ls if -150 <= x[0] <= 600], strict=True), color=LAPTOP, lw=2,
                ls=(0, (5, 2)))  # fmt: skip
        for s, color, name in ((ps, PICO, "Pico"), (ls, LAPTOP, "노트북")):
            t, v = peak(s)
            ax.plot([t], [v], "o", ms=8, color=color, mec="white", mew=2, zorder=5)
            ax.annotate(f"{name} {v:.1f}°", (t, v), xytext=(8, 4), textcoords="offset points",
                        color=INK, fontsize=10, fontweight="bold")  # fmt: skip
        # 정지 명령을 보낸 때
        for ms, color in ((cmd_ms["pico"], PICO), (cmd_ms[label], LAPTOP)):
            ax.axvline(ms, color=color, lw=1, alpha=0.5)
        ax.set_title(f"속도 약 {label} 스텝/초", color=INK, fontsize=11, loc="left")
        ax.set_xlabel("정지 신호 뒤 (ms)")
        ax.set_xlim(-150, 600)
    axes[0].set_ylabel("가던 방향으로 더 간 각도 (°)")
    axes[0].text(cmd_ms["pico"] + 6, axes[0].get_ylim()[1] * 0.92, "Pico 정지 명령 1.5ms",
                 color=INK2, fontsize=8)  # fmt: skip
    first = pairs[0][0]
    axes[0].text(cmd_ms[first] + 6, axes[0].get_ylim()[1] * 0.80,
                 f"노트북 정지 명령 {cmd_ms[first]:.0f}ms", color=INK2, fontsize=8)  # fmt: skip
    handles = [plt.Line2D([], [], color=PICO, lw=2), plt.Line2D([], [], color=LAPTOP, lw=2,
               ls=(0, (5, 2)))]  # fmt: skip
    names = ["Pico 하드웨어 정지 (비상 정지 버튼)", "노트북 소프트웨어 정지 (직접 연결)"]
    fig.legend(handles, names,
               loc="upper right", frameon=False, ncol=2, fontsize=10)  # fmt: skip
    fig.suptitle("비상 정지 제동 — 같은 팔 · 같은 자세 (shoulder_pan, 0 = 정지 순간 위치)",
                 x=0.01, ha="left", color=INK, fontsize=13, fontweight="bold")  # fmt: skip
    fig.tight_layout(rect=(0, 0, 1, 0.93))
    path = out / "2026-12-03_13_brake_trace.png"
    fig.savefig(path, facecolor="white")
    plt.close(fig)
    return path


def plot_peak(pairs, out: Path, cmd_ms: dict[str, float]) -> Path:
    fig, ax = plt.subplots(figsize=(7.5, 4.6), dpi=150)
    xs = range(len(pairs))
    w = 0.36
    for i, (_label, pico, lap) in enumerate(pairs):
        vp, vl = peak(forward_deg(pico))[1], peak(forward_deg(lap))[1]
        ax.bar(i - w / 2 - 0.01, vp, w, color=PICO)
        ax.bar(i + w / 2 + 0.01, vl, w, color=LAPTOP, hatch="//", edgecolor="white", lw=0)
        ax.text(i - w / 2, vp + 0.2, f"{vp:.1f}°", ha="center", color=INK, fontsize=10)
        ax.text(i + w / 2, vl + 0.2, f"{vl:.1f}°", ha="center", color=INK, fontsize=10)
        ax.text(i, max(vp, vl) + 1.3, f"×{vl / vp:.1f}", ha="center", color=INK2, fontsize=10,
                fontweight="bold")  # fmt: skip
    ax.set_xticks(list(xs), [f"약 {p[0]}" for p in pairs])
    ax.set_xlabel("속도 (스텝/초, 4096 스텝 = 한 바퀴)")
    ax.set_ylabel("정지 신호 뒤 최대 밀림 (°)")
    ax.grid(axis="y", color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    top = max(peak(forward_deg(p[2]))[1] for p in pairs)
    ax.set_ylim(0, top * 1.25)
    lap_ms = sum(cmd_ms[p[0]] for p in pairs) / len(pairs)
    ax.legend(
        [plt.Rectangle((0, 0), 1, 1, color=PICO),
         plt.Rectangle((0, 0), 1, 1, facecolor=LAPTOP, hatch="//", edgecolor="white")],
        [f"Pico 하드웨어 정지 — 명령 {cmd_ms['pico']:.1f}ms",
         f"노트북 소프트웨어 정지 — 명령 약 {lap_ms:.0f}ms"],
        frameon=False, loc="upper left", fontsize=9,
    )  # fmt: skip
    ratios = [peak(forward_deg(p[2]))[1] / peak(forward_deg(p[1]))[1] for p in pairs]
    ax.set_title(f"최대 밀림 — 노트북 정지가 Pico 의 {min(ratios):.1f}~{max(ratios):.1f}배",
                 loc="left", color=INK, fontsize=13, fontweight="bold")  # fmt: skip
    fig.tight_layout()
    path = out / "2026-12-03_13_brake_peak.png"
    fig.savefig(path, facecolor="white")
    plt.close(fig)
    return path


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Pico vs 노트북 정지 제동 비교 그래프")
    ap.add_argument("--dir", type=Path, default=Path.home() / "Thursday_logs" / "estop_trace")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--pair", nargs=4, action="append", required=True,
                    metavar=("속도", "PICO_CSV", "노트북_CSV", "노트북_명령_ms"))  # fmt: skip
    ap.add_argument("--pico-ms", type=float, default=1.5)
    args = ap.parse_args(argv)

    def resolve(name: str) -> Path:
        p = Path(name).expanduser()
        return p if p.is_absolute() else args.dir / p

    pairs, cmd_ms = [], {"pico": args.pico_ms}
    for spd, pc, lc, ms in args.pair:
        pairs.append((spd, load(resolve(pc)), load(resolve(lc))))
        cmd_ms[spd] = float(ms)
    args.out.mkdir(parents=True, exist_ok=True)
    for path in (plot_trace(pairs, args.out, cmd_ms), plot_peak(pairs, args.out, cmd_ms)):
        print(path)


if __name__ == "__main__":
    main()
