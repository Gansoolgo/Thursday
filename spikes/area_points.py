"""확인 범위를 넓히기 전에 실물로 잴 자리를 고른다 (집기 규칙 풀기 결정 11 · 16 · 26 · 27).

팔 · 카메라를 쓰지 않는다. 계산만 한다. 설정도 바꾸지 않는다.

- 팔마다 매트를 --step mm 로 나눠, 잡는 높이와 그 50mm 위에서 수직 집게로 풀리는 닫히는 방향이
  몇 개인지 (0 · 45 · 90 · 135° 중) 센다. IK 는 해석적 IK 를 쓴다 (이 프로세스에서만).
- 네 방향이 모두 풀리는 자리에서 서로 멀리 떨어진 --count 점과, 그런 자리를 모두 담는 네모를 낸다.
- 닿는 곳은 네모가 아니라 팔마다 비스듬한 띠다. 네모 안이어도 안 풀리는 자리는 집기 계획이 거절한다.
- 팔끼리 부딪힘 · 옆 조각 · 처짐은 보지 않는다. 넓혀도 되는지는 실물로 재서 사람이 정한다.

실행 (PowerShell, 레포 폴더에서):
    .venv\\Scripts\\python.exe -X utf8 spikes/area_points.py
잰 뒤 넓힐 때 같이 고칠 곳: app/skills/motion.py CHECKED_AREA · config/safety.yaml checked_area_mm.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import hand_zone as hz  # noqa: E402
from app.skills import motion, standby  # noqa: E402
from app.skills.pick_place import DEFAULT_SETUPS  # noqa: E402
from spikes import analytic_ik  # noqa: E402

MAT_MM = 600.0
SPLIT_X_MM = 300.0  # 팔 1 · 팔 2 경계 (D-20)
EDGE_MM = 30.0  # 매트 끝에서 이만큼 안쪽만 (조각이 매트 밖으로 나가지 않게)
# 이보다 로봇 쪽은 접힌 팔이 있는 자리라 뺀다 (12/08 접힌 손끝 y 473 · 480)
Y_MAX_MM = standby.FOLD_BACK_Y_MM - motion.AREA_MARGIN_MM
YAWS = (0.0, 45.0, 90.0, 135.0)


def open_yaws(arm: str, x: float, y: float) -> int:
    """조각 가운데가 (x, y) 일 때 앱과 같은 쥐는 점 보정으로 위 · 잡는 자세가 풀리는 방향 수."""
    solve, setup = motion.mat_solver(arm), DEFAULT_SETUPS[arm]
    above = motion.GRASP_Z_MM + motion.ABOVE_MM
    n = 0
    for yaw in YAWS:
        try:
            aim = motion.aim_grasp(
                solve,
                lambda q: motion.grip_axes(arm, q),
                motion.Spot(x, y, yaw),
                above,
                None,
                setup.grasp_shift,
                setup.mat_bias,
            )
            motion.probe_steps(solve, aim.tip, aim.seed, 0.0, motion.GRASP_Z_MM, above)
        except ValueError:
            continue
        n += 1
    return n


def grid(arm: str, step: float, y_min: float) -> tuple[np.ndarray, np.ndarray]:
    """그 팔 쪽에서 건넴 띠보다 로봇 쪽인 자리들의 x · y. 지금 확인 범위의 모서리도 넣는다."""
    (ax0, ax1), (ay0, ay1) = motion.CHECKED_AREA[arm]
    left = arm == "follower_1"
    x0, x1 = (EDGE_MM, SPLIT_X_MM) if left else (SPLIT_X_MM, MAT_MM - EDGE_MM)
    xs = np.unique([*np.arange(x0, x1 + 0.1, step), ax0, ax1])
    ys = np.unique(
        [Y_MAX_MM, *np.arange(np.ceil(y_min / step) * step, Y_MAX_MM + 0.1, step), ay0, ay1]
    )
    return xs, ys


def spread(pts: list[tuple[float, float]], count: int) -> list[tuple[float, float]]:
    """서로 멀리 떨어진 count 점 (가운데에 가장 가까운 점부터, 다음은 고른 점들에서 가장 먼 점)."""
    if not pts:
        return []
    p = np.asarray(pts, float)
    out = [int(np.argmin(np.linalg.norm(p - p.mean(axis=0), axis=1)))]
    while len(out) < min(count, len(p)):
        far = np.min([np.linalg.norm(p - p[i], axis=1) for i in out], axis=0)
        out.append(int(np.argmax(far)))
    return sorted((float(p[i][0]), float(p[i][1])) for i in out)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--step", type=float, default=20.0)
    ap.add_argument("--count", type=int, default=9)
    args = ap.parse_args(argv)
    if not args.step > 0:
        ap.error("--step 은 0 보다 커야 합니다")
    analytic_ik.install()
    y_min = hz.load().band_y_mm[1]
    for arm, area in motion.CHECKED_AREA.items():
        xs, ys = grid(arm, args.step, y_min)
        n = np.array([[open_yaws(arm, x, y) for x in xs] for y in ys])
        print(f"\n== {arm} · 지금 확인 범위 x {area[0]} · y {area[1]}")
        print("   숫자 = 풀리는 방향 수 · . 안 풀림 (위 = 로봇 쪽)")
        for y, row in reversed(list(zip(ys, n, strict=True))):
            print(f"   {y:5.0f} " + "".join(str(v) if v else "." for v in row))
        print(f"         x {xs[0]:.0f} ~ {xs[-1]:.0f}")
        pts = [(x, y) for j, y in enumerate(ys) for i, x in enumerate(xs) if n[j, i] == len(YAWS)]
        if not pts:
            print("   네 방향이 모두 풀리는 자리가 없음")
            continue
        (x0, y0), (x1, y1) = np.min(pts, axis=0), np.max(pts, axis=0)
        print(f"   그런 자리를 모두 담는 네모: x {x0:g}~{x1:g} · y {y0:g}~{y1:g}")
        for k, (x, y) in enumerate(spread(pts, args.count), 1):
            where = "확인 범위 안" if motion.inside(area, x, y) else "새 자리"
            print(f"   {k}. ({x:g}, {y:g})  {where}")


if __name__ == "__main__":
    main()
