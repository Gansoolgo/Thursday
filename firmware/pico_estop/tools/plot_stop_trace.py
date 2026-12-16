"""정지 경로 비교 실험(#194) 제동 그래프 — 항목 1·2·3 위치 기록(_trace.csv)을 속도별로 겹침.

    python firmware/pico_estop/tools/plot_stop_trace.py \\
        --dir ~/Thursday_logs/stop_bench --date 20261210 \\
        --out docs/records/experiments/img/2026-12-10_194_brake_trace.png

- 0 = 위험 신호(항목 2·3) 또는 버튼(항목 1)이 Pico 핀에 닿은 순간.
- 세로축 = 그 순간 위치에서 가던 방향으로 더 간 각도.
- 시행마다 연한 선, 항목마다 가운데값 선(굵게). 조건(읽기 · 정지 방식 · 순서)은 모두 섞는다.
- 빼는 시행: note 가 있는 것(무효), 정지 직전 100ms 속도가 같은 항목 · 속도 가운데값의 70% 미만인 것
  (출발 직후에 멈춤 — 버튼 선 순간 끊김 등).
"""

from __future__ import annotations

import argparse
import csv
import re
import statistics as st
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

STEP_DEG = 360.0 / 4096
INK, INK2, GRID = "#1f2933", "#6b7785", "#e3e7ee"
# 기본 팔레트 1 · 2 · 3번 (색각 검사 통과, 주황 · 청록은 대비가 약해 이름표를 붙인다)
ITEMS = {
    "3": ("위험 신호 → Pico", "#257de0", "-"),
    "1": ("비상 정지 버튼 → Pico", "#00b894", (0, (1, 1.5))),
    "2": ("위험 신호 → 노트북", "#f47230", (0, (5, 2))),
}
SPEED_LABEL = {
    "10": "속도 10% (약 200 스텝/초)",
    "20": "속도 20% (약 400 스텝/초)",
    "30": "속도 30% (약 600 스텝/초)",
}
NAME = re.compile(r"\d{8}_\d{6}_item(\d)_(seq|sync)_([ac])_(seq|par)_(\d+)pct_arms\d+_trace\.csv")
GRID_T = [x * 2.0 for x in range(-50, 201)]  # -100 ~ 400ms, 2ms 간격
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


def interp(d, t):
    for (t0, p0), (t1, p1) in zip(d, d[1:], strict=False):
        if t0 <= t <= t1:
            return p0 + (p1 - p0) * (t - t0) / (t1 - t0) if t1 > t0 else p1
    return d[-1][1] if t > d[-1][0] else d[0][1]


def load(folder: Path, date: str):
    """{(항목, 속도): [시행 dict]} — 시행 = 팔 하나의 기록."""
    out = defaultdict(list)
    for f in sorted(folder.glob(f"{date}_*_trace.csv")):
        m = NAME.fullmatch(f.name)
        if not m:
            continue
        item, rd, hold, order, speed = m.groups()
        main = f.with_name(f.name.replace("_trace", ""))
        info = {(r["trial"], r["arm"]): r for r in csv.DictReader(main.open(encoding="utf-8"))}
        traces = defaultdict(list)
        for r in csv.DictReader(f.open(encoding="utf-8")):
            traces[(r["trial"], r["arm"])].append((float(r["t_ms"]), int(r["pos"])))
        for key, d in traces.items():
            d.sort()
            row = info.get(key, {})
            at, before = interp(d, 0.0), interp(d, -100.0)
            sign = 1.0 if at - before >= 0 else -1.0
            out[(item, speed)].append(
                {
                    "file": f.name,
                    "cond": f"{rd}·{hold.upper()}·{order}",
                    "arm": key[1],
                    "note": row.get("note", ""),
                    "dt": float(row["dt_ms"]) if row.get("dt_ms") else None,
                    "vel": (at - before) * sign * 10.0,  # 스텝/초
                    "deg": [(t, (p - at) * sign * STEP_DEG) for t, p in d],
                }
            )
    return out


def keep(trials):
    """무효 · 출발 직후 정지를 뺀 시행과 뺀 것."""
    valid = [t for t in trials if not t["note"] and t["dt"] is not None]
    if not valid:
        return [], trials
    v_med = st.median(t["vel"] for t in valid)
    good = [t for t in valid if t["vel"] >= 0.7 * v_med]
    return good, [t for t in trials if t not in good]


def peak(series):
    return max((v for t, v in series if t >= 0), default=0.0)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dir", type=Path, default=Path.home() / "Thursday_logs" / "stop_bench")
    ap.add_argument("--date", default="20261210")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    data = load(args.dir, args.date)
    speeds = sorted({s for _, s in data}, key=int)
    fig, axes = plt.subplots(1, len(speeds), figsize=(13, 4.8), sharey=True, dpi=150)
    summary = []
    for ax, speed in zip(axes, speeds, strict=True):
        ax.axhline(0, color=GRID, lw=1)
        ax.axvline(0, color=INK2, lw=0.8, alpha=0.6)
        ax.grid(axis="y", color=GRID, lw=0.8)
        labels = []
        for item, (_name, color, ls) in ITEMS.items():
            good, dropped = keep(data.get((item, speed), []))
            if not good:
                continue
            for t in good:
                xs = [x for x in t["deg"] if -100 <= x[0] <= 400]
                ax.plot(*zip(*xs, strict=True), color=color, lw=0.7, alpha=0.18, zorder=1)
            med = [st.median(interp(t["deg"], x) for t in good) for x in GRID_T]
            ax.plot(GRID_T, med, color=color, lw=2.2, ls=ls, zorder=3)
            pk = [peak(t["deg"]) for t in good]
            dts = [t["dt"] for t in good]
            summary.append(
                (
                    speed,
                    item,
                    len(good),
                    len(dropped),
                    st.median(pk),
                    max(pk),
                    st.median(dts),
                    max(dts),
                )
            )
            i_pk = max(range(len(GRID_T)), key=lambda i: med[i] if GRID_T[i] >= 0 else -1)
            ax.plot(
                [GRID_T[i_pk]], [med[i_pk]], "o", ms=8, color=color, mec="white", mew=2, zorder=5
            )
            short = {"3": "센서→Pico", "1": "버튼→Pico", "2": "센서→노트북"}[item]
            labels.append((st.median(pk), color, f"{short} {st.median(pk):.1f}°"))
        # 이름표: 오른쪽 위에 밀림 큰 것부터
        for k, (_, color, text) in enumerate(sorted(labels, reverse=True)):
            y = 0.95 - k * 0.075
            ax.plot([0.66], [y], marker="s", ms=7, color=color, ls="none", transform=ax.transAxes)
            ax.text(
                0.69,
                y,
                text,
                color=INK,
                fontsize=9.5,
                fontweight="bold",
                va="center",
                transform=ax.transAxes,
            )
        ax.set_title(SPEED_LABEL.get(speed, f"속도 {speed}%"), color=INK, fontsize=11, loc="left")
        ax.set_xlabel("정지 신호 뒤 (ms)")
        ax.set_xlim(-100, 400)
    axes[0].set_ylabel("가던 방향으로 더 간 각도 (°)")
    handles = [plt.Line2D([], [], color=c, lw=2.2, ls=ls) for _, c, ls in ITEMS.values()]
    names = []
    for item, (name, _, _) in ITEMS.items():
        dts = [s[6] for s in summary if s[1] == item]
        names.append(f"{name} (정지 명령까지 가운데값 {min(dts):.1f}~{max(dts):.1f}ms)")
    fig.legend(
        handles,
        names,
        loc="upper left",
        bbox_to_anchor=(0.005, 0.95),
        frameon=False,
        ncol=3,
        fontsize=9,
    )
    fig.suptitle(
        "정지 경로별 제동 — 두 팔 · 24조건 섞음 "
        "(굵은 선 = 가운데값, 연한 선 = 시행 하나, 0 = 정지 신호 순간 위치)",
        x=0.01,
        y=0.99,
        ha="left",
        color=INK,
        fontsize=12.5,
        fontweight="bold",
    )
    fig.tight_layout(rect=(0, 0, 1, 0.9))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(args.out, facecolor="white")
    print("저장:", args.out)
    print("속도 항목 시행 뺌 밀림가운데 밀림최대 정지명령가운데ms 최대ms")
    for s in summary:
        print(f"{s[0]}% {s[1]} {s[2]} {s[3]} {s[4]:.2f} {s[5]:.2f} {s[6]:.2f} {s[7]:.2f}")
    for (item, speed), trials in sorted(data.items()):
        for t in keep(trials)[1]:
            print(
                f"뺌: 항목 {item} {speed}% {t['file'][:15]} {t['arm']} "
                f"속도 {t['vel']:.0f} {t['note']}"
            )


if __name__ == "__main__":
    main()
