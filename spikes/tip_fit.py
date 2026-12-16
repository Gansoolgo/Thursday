"""점 찍기 기록 → 위치별 손끝 보정 (motion.TipFix) 값 계산. 팔을 움직이지 않는다.

spikes/ik_pick_place.py --probe 기록 (logs/ik_pick_place/*.jsonl, kind "probe") 에서 보낸 손끝 자리와
사람이 읽은 매트 눈금을 모아, 어긋남 = m · 보낸 자리 + c 를 최소제곱으로 맞춘다.
한 점씩 빼고 맞춘 뒤 그 점을 예측한 어긋남 (처음 가는 자리에서 기대할 정확도) 도 보여 준다.

    .venv\\Scripts\\python.exe -X utf8 spikes\\tip_fit.py --day 20261214 --exclude follower_2:600,350

처짐 보정 (--sag-comp) · 팔꿈치 명령 보정 (--no-down-bias 없이) 을 켠 회차는 조건이 달라 뺀다.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
LOG_DIR = ROOT / "logs" / "ik_pick_place"


def load(
    day: str,
    exclude: set[tuple[str, float, float]],
    grasp_z: float | None = 30.0,
    with_fixed: bool = False,
) -> dict[str, list[tuple[float, ...]]]:
    """팔 → [(보낸 x, 보낸 y, 읽은 x, 읽은 y, 목표 x, 목표 y)].

    grasp_z: 이 높이로 찍은 것만 (None = 모두). 보정은 높이마다 다를 수 있다.
    with_fixed: --tip-fix 로 찍은 것 (보정 확인용) 도 넣을지. 기본은 뺀다 — 맞추는 데 쓴 점과
    확인한 점을 섞지 않게 (Codex 12/14 F6).
    """
    rows: dict[str, list[tuple[float, ...]]] = {}
    for f in sorted(LOG_DIR.glob(f"{day}_*.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                o = json.loads(line)
            except ValueError:
                continue
            m = o.get("mat_read") or [None, None]
            if o.get("kind") != "probe" or m[0] is None or m[1] is None:
                continue
            if o.get("sag_comp") or o.get("down_bias"):
                continue
            if o.get("tip_fix") and not with_fixed:
                continue
            gz = o.get("grasp_z")
            if grasp_z is not None and (gz is None or abs(float(gz) - grasp_z) > 0.5):
                continue
            t = o["target"]
            if (o["arm"], float(t["x"]), float(t["y"])) in exclude:
                continue
            sent = o.get("sent_xy") or [t["x"], t["y"]]  # --tip-fix 회차는 보낸 자리가 다르다
            rows.setdefault(o["arm"], []).append(
                (float(sent[0]), float(sent[1]), float(m[0]), float(m[1]), t["x"], t["y"])
            )
    return rows


def fit(rows: list[tuple[float, ...]]) -> tuple[np.ndarray, np.ndarray]:
    """어긋남 = m @ p + c 의 (m 2x2, c 2). 점이 한 줄 위에만 있으면 ValueError (F7)."""
    a = np.array([[r[0], r[1], 1.0] for r in rows])
    if np.linalg.matrix_rank(a) < 3:  # 한 줄 위 점으로는 그 줄과 다른 방향 기울기를 모른다
        raise ValueError(
            "점이 한 줄 위에만 있어 1차식을 정할 수 없습니다 — 다른 줄의 점을 더 찍으세요"
        )
    d = np.array([[r[2] - r[0], r[3] - r[1]] for r in rows])
    coef, *_ = np.linalg.lstsq(a, d, rcond=None)
    return coef[:2].T, coef[2]


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--day", required=True, help="기록 날짜 (예: 20261214)")
    ap.add_argument(
        "--exclude", action="append", default=[], help="뺄 점 '팔:x,y' (예: follower_2:600,350)"
    )
    ap.add_argument("--grasp-z", type=float, default=30.0, help="이 높이로 찍은 것만 (기본 30)")
    ap.add_argument(
        "--with-fixed", action="store_true", help="--tip-fix 로 찍은 확인용 점도 넣어 다시 맞춤"
    )
    args = ap.parse_args(argv)
    exclude = set()
    for e in args.exclude:
        arm, xy = e.split(":")
        x, y = (float(v) for v in xy.split(","))
        exclude.add((arm, x, y))
    data = load(args.day, exclude, args.grasp_z, args.with_fixed)
    if not data:
        sys.exit(f"{LOG_DIR} 에 {args.day} 점 찍기 기록이 없습니다")
    for arm, rows in sorted(data.items()):
        print(f"== {arm}: {len(rows)}점")
        if len(rows) < 4:
            print("  점이 4개보다 적어 맞추지 않습니다")
            continue
        try:
            m, c = fit(rows)
            loo_fits = [fit(rows[:i] + rows[i + 1 :]) for i in range(len(rows))]
        except ValueError as e:  # 한 점을 빼면 한 줄만 남는 경우도 (F7)
            print(f"  {e}")
            continue
        d = np.array([[r[2] - r[0], r[3] - r[1]] for r in rows])
        p = np.array([[r[0], r[1]] for r in rows])
        left = d - (p @ m.T + c)
        loo = []
        for i, (mi, ci) in enumerate(loo_fits):
            loo.append(float(np.hypot(*(d[i] - (mi @ p[i] + ci)))))
        raw = np.hypot(*d.T)
        print(f"  보정 없음: 평균 {raw.mean():.1f} · 최대 {raw.max():.1f}mm")
        fitted = np.hypot(*left.T)
        print(f"  맞춘 뒤: 평균 {fitted.mean():.1f} · 최대 {fitted.max():.1f}mm")
        print(f"  한 점씩 빼고 예측: 평균 {np.mean(loo):.1f} · 최대 {max(loo):.1f}mm")
        for r, e in zip(rows, loo, strict=True):
            print(
                f"    ({r[4]:.0f}, {r[5]:.0f}) 어긋남 {r[2] - r[0]:+.1f}, {r[3] - r[1]:+.1f} · 예측 {e:.1f}"
            )
        print(
            f"  TipFix(m=(({m[0, 0]:.4f}, {m[0, 1]:.4f}), ({m[1, 0]:.4f}, {m[1, 1]:.4f})),"
            f" c=({c[0]:.2f}, {c[1]:.2f}), ...)"
        )


if __name__ == "__main__":
    main()
