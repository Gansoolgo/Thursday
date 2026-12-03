"""Pico 하드웨어 정지 vs 노트북 소프트웨어 정지 — 제동 비교 그래프 (#13).

패널 "움직임 시험" 이 남긴 위치 기록 CSV(t_from_stop_ms, 위치)를 속도별로 짝지어 그린다.

    python firmware/pico_estop/tools/plot_brake.py --out docs/records/experiments/img \\
        --pair 200 ~/Thursday_logs/estop_trace/20261203_151550.csv 20261203_153009.csv ...

--pair 속도 PICO.csv 노트북.csv 알아채기ms READ6ms SYNC_WRITEms 를 속도마다 한 번씩
(노트북 단계 시간은 패널 기록의 "소프트웨어 정지: …" 줄). 상대 경로 CSV 는 --dir 에서 찾는다.
그림 세 장: <out>/2026-12-03_13_brake_trace.png (시간에 따른 밀림 + 정지 단계),
_brake_peak.png (최대 밀림), _stop_timeline.png (정지 명령 단계 타임라인).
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
DETECT_BG, READ_BG = "#eef1f5", "#fde3d4"  # 노트북 단계 배경: 알아채기(회색) · READ ×6(옅은 주황)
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


def plot_trace(pairs, out: Path, phases: dict, pico_ms: float) -> Path:
    fig, axes = plt.subplots(1, len(pairs), figsize=(13, 4.6), sharey=True, dpi=150)
    for ax, (label, pico, lap) in zip(axes, pairs, strict=True):
        ps, ls = forward_deg(pico), forward_deg(lap)
        det, rd, wr = phases[label]
        ax.axvspan(0, det, color=DETECT_BG, lw=0, zorder=0)
        ax.axvspan(det, det + rd, color=READ_BG, lw=0, zorder=0)
        ax.axhline(0, color=GRID, lw=1)
        ax.grid(axis="y", color=GRID, lw=0.8)
        ax.plot(*zip(*[x for x in ps if -150 <= x[0] <= 600], strict=True), color=PICO, lw=2)
        ax.plot(
            *zip(*[x for x in ls if -150 <= x[0] <= 600], strict=True),
            color=LAPTOP,
            lw=2,
            ls=(0, (5, 2)),
        )
        for s, color, name in ((ps, PICO, "Pico"), (ls, LAPTOP, "노트북")):
            t, v = peak(s)
            ax.plot([t], [v], "o", ms=8, color=color, mec="white", mew=2, zorder=5)
            ax.annotate(
                f"{name} {v:.1f}°",
                (t, v),
                xytext=(8, 4),
                textcoords="offset points",
                color=INK,
                fontsize=10,
                fontweight="bold",
            )
        # 정지 명령(SYNC_WRITE)을 보낸 때. Pico 는 0 근처(±1~2ms) — 표시용
        ax.axvline(pico_ms, color=PICO, lw=1.2, alpha=0.7)
        ax.axvline(det + rd + wr, color=LAPTOP, lw=1.2, alpha=0.9)
        ax.text(
            det + rd + wr + 5,
            -9.6,
            f"노트북 SYNC_WRITE\n{det + rd + wr:.0f}ms",
            color=INK2,
            fontsize=8,
            va="bottom",
        )
        ax.text(det + rd / 2, -6.6, f"READ ×6\n{rd:.0f}ms", color=INK2, fontsize=8, ha="center")
        ax.set_title(f"속도 약 {label} 스텝/초", color=INK, fontsize=11, loc="left")
        ax.set_xlabel("정지 신호 뒤 (ms)")
        ax.set_xlim(-150, 600)
    axes[0].set_ylabel("가던 방향으로 더 간 각도 (°)")
    axes[0].text(
        pico_ms - 4,
        axes[0].get_ylim()[1] * 0.93,
        "Pico SYNC_WRITE (0 근처)",
        color=INK2,
        fontsize=8,
        ha="right",
    )
    handles = [
        plt.Line2D([], [], color=PICO, lw=2),
        plt.Line2D([], [], color=LAPTOP, lw=2, ls=(0, (5, 2))),
        plt.Rectangle((0, 0), 1, 1, color=DETECT_BG),
        plt.Rectangle((0, 0), 1, 1, color=READ_BG),
    ]
    names = [
        "Pico 하드웨어 정지 (비상 정지 버튼)",
        "노트북 소프트웨어 정지 (직접 연결)",
        "노트북 알아채기",
        "노트북 READ ×6 (USB 왕복)",
    ]
    fig.legend(
        handles,
        names,
        loc="upper left",
        bbox_to_anchor=(0.005, 0.935),
        frameon=False,
        ncol=4,
        fontsize=9,
    )
    fig.suptitle(
        "비상 정지 제동 — 같은 팔 · 같은 자세 (shoulder_pan, 0 = 정지 순간 위치)",
        x=0.01,
        y=0.99,
        ha="left",
        color=INK,
        fontsize=13,
        fontweight="bold",
    )
    fig.tight_layout(rect=(0, 0, 1, 0.88))
    path = out / "2026-12-03_13_brake_trace.png"
    fig.savefig(path, facecolor="white")
    plt.close(fig)
    return path


def plot_peak(pairs, out: Path, phases: dict, pico_ms: float) -> Path:
    fig, ax = plt.subplots(figsize=(7.5, 4.6), dpi=150)
    xs = range(len(pairs))
    w = 0.36
    for i, (_label, pico, lap) in enumerate(pairs):
        vp, vl = peak(forward_deg(pico))[1], peak(forward_deg(lap))[1]
        ax.bar(i - w / 2 - 0.01, vp, w, color=PICO)
        ax.bar(i + w / 2 + 0.01, vl, w, color=LAPTOP, hatch="//", edgecolor="white", lw=0)
        ax.text(i - w / 2, vp + 0.2, f"{vp:.1f}°", ha="center", color=INK, fontsize=10)
        ax.text(i + w / 2, vl + 0.2, f"{vl:.1f}°", ha="center", color=INK, fontsize=10)
        ax.text(
            i,
            max(vp, vl) + 1.3,
            f"×{vl / vp:.1f}",
            ha="center",
            color=INK2,
            fontsize=10,
            fontweight="bold",
        )
    ax.set_xticks(list(xs), [f"약 {p[0]}" for p in pairs])
    ax.set_xlabel("속도 (스텝/초, 4096 스텝 = 한 바퀴)")
    ax.set_ylabel("정지 신호 뒤 최대 밀림 (°)")
    ax.grid(axis="y", color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    top = max(peak(forward_deg(p[2]))[1] for p in pairs)
    ax.set_ylim(0, top * 1.25)
    lap_ms = sum(sum(phases[p[0]]) for p in pairs) / len(pairs)
    ax.legend(
        [
            plt.Rectangle((0, 0), 1, 1, color=PICO),
            plt.Rectangle((0, 0), 1, 1, facecolor=LAPTOP, hatch="//", edgecolor="white"),
        ],
        [
            f"Pico 하드웨어 정지 — 명령 {pico_ms:.1f}ms",
            f"노트북 소프트웨어 정지 — 명령 약 {lap_ms:.0f}ms",
        ],
        frameon=False,
        loc="upper left",
        fontsize=9,
    )
    ratios = [peak(forward_deg(p[2]))[1] / peak(forward_deg(p[1]))[1] for p in pairs]
    ax.set_title(
        f"최대 밀림 — 노트북 정지가 Pico 의 {min(ratios):.1f}~{max(ratios):.1f}배",
        loc="left",
        color=INK,
        fontsize=13,
        fontweight="bold",
    )
    fig.tight_layout()
    path = out / "2026-12-03_13_brake_peak.png"
    fig.savefig(path, facecolor="white")
    plt.close(fig)
    return path


def plot_timeline(pairs, out: Path, phases: dict, pico_ms: float) -> Path:
    """정지 명령이 나가기까지의 단계 (가로 막대). 0 = 정지 신호."""
    rows = [("Pico\n(비상 정지 버튼)", None)] + [
        (f"노트북\n속도 약 {p[0]}", phases[p[0]]) for p in pairs
    ]
    fig, ax = plt.subplots(figsize=(11, 3.8), dpi=150)
    h = 0.55
    for i, (_name, ph) in enumerate(rows):
        y = len(rows) - 1 - i
        if ph is None:  # Pico: 전체만 잼 (인터럽트 → 읽기 6개 → SYNC_WRITE 끝)
            ax.barh(y, pico_ms, h, color=PICO)
            ax.text(
                pico_ms + 1.5,
                y,
                f"{pico_ms:.1f}ms — 인터럽트 즉시 · READ ×6 + SYNC_WRITE 를 "
                "서보 선에 직접 (단계별은 안 잼)",
                va="center",
                color=INK,
                fontsize=9,
            )
            continue
        det, rd, wr = ph
        ax.barh(y, det, h, color="#b8c2cf")
        ax.barh(y, rd, h, left=det + 0.3, color=LAPTOP)
        ax.barh(y, max(wr, 0.8), h, left=det + rd + 0.6, color="#1b64be")
        ax.text(det / 2, y, f"알아채기\n{det:.1f}", ha="center", va="center", color=INK, fontsize=8)
        ax.text(
            det + rd / 2,
            y,
            f"READ ×6 (하나씩, USB 왕복 6번)  {rd:.1f}ms",
            ha="center",
            va="center",
            color="white",
            fontsize=9,
            fontweight="bold",
        )
        ax.text(
            det + rd + wr + 2,
            y,
            f"SYNC_WRITE {wr:.1f} → 합 {det + rd + wr:.1f}ms",
            va="center",
            color=INK,
            fontsize=9,
        )
    ax.set_yticks(range(len(rows)), [r[0] for r in reversed(rows)], color=INK, fontsize=9)
    ax.set_xlim(0, 150)
    ax.set_xlabel(
        "정지 신호 뒤 (ms) — 노트북: 버튼 클릭 → write() 끝 · Pico: 버튼 선 끊김 → 서보 선 전송 끝"
    )
    ax.grid(axis="x", color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(axis="y", length=0)
    ax.spines["left"].set_visible(False)
    ax.set_title(
        "정지 명령이 나가기까지 — 둘 다 '위치 6개 읽기 → 목표 = 현재 위치'",
        loc="left",
        color=INK,
        fontsize=13,
        fontweight="bold",
    )
    fig.tight_layout()
    path = out / "2026-12-03_13_stop_timeline.png"
    fig.savefig(path, facecolor="white")
    plt.close(fig)
    return path


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Pico vs 노트북 정지 제동 비교 그래프")
    ap.add_argument("--dir", type=Path, default=Path.home() / "Thursday_logs" / "estop_trace")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument(
        "--pair",
        nargs=6,
        action="append",
        required=True,
        metavar=("속도", "PICO", "노트북", "알아채기", "READ6", "WRITE"),
    )
    ap.add_argument("--pico-ms", type=float, default=1.5)
    args = ap.parse_args(argv)

    def resolve(name: str) -> Path:
        p = Path(name).expanduser()
        return p if p.is_absolute() else args.dir / p

    pairs, phases = [], {}
    for spd, pc, lc, det, rd, wr in args.pair:
        pairs.append((spd, load(resolve(pc)), load(resolve(lc))))
        phases[spd] = (float(det), float(rd), float(wr))
    args.out.mkdir(parents=True, exist_ok=True)
    for fn in (plot_trace, plot_peak, plot_timeline):
        path = fn(pairs, args.out, phases, args.pico_ms)
        print(path)


if __name__ == "__main__":
    main()
