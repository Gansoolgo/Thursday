"""팔이 보는 자세에서 실제로 얼마나 어긋나 있나 — 손목 사진으로 잰다 (#183, 12/15).

⚠ 실제 팔이 움직인다. 사람이 실행한다. AI 는 실행하지 않는다 (AGENTS.md 4번).
- 먼저 --plan-only 로 본다 (팔 · 카메라를 열지 않고 자리 · 자세만 계산).
- 앱 (한방) 은 먼저 끈다. 움직이는 길 · 높이 · 손 검사 · 속도는 wrist_ref_capture 와 같다.

왜: 12/15 조립에서 팔 2 가 S6 의 V 를 손목으로 보니 23mm 어긋나 "한 번에 15mm 넘게" 로 멈췄다.
위 카메라가 본 자리는 S6 안이었다 → 팔 자체가 그 자리 보는 자세에서 어긋나는지 잰다.

방법: 조각을 자로 정확한 자리 (바닥 모서리, 방향 0°) 에 놓는다 → 정답 세트를 찍을 때와 같은
규칙으로 그 조각의 보는 자세로 간다 → 손목 사진을 정답 사진과 비교. 조각 자리를 사람이 정했으므로
위 카메라가 끼지 않고, 나온 어긋남은 팔 (보정 · 처짐) 몫이다. 정답 사진 자리 (대조) 와 칸들을 잰다.

실행 (PowerShell, 레포 폴더에서, 한방은 먼저 끈다):
    .venv\\Scripts\\python.exe -X utf8 spikes\\wrist_view_error.py --arm follower_2 --piece soma_v --plan-only
    .venv\\Scripts\\python.exe -X utf8 spikes\\wrist_view_error.py --arm follower_2 --piece soma_v
결과: logs/wrist_view_error/<시각>_<팔>_<조각>/ (사진 · report.json)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.skills import grasp, motion  # noqa: E402
from app.skills import pick_place as pk  # noqa: E402
from app.skills import wrist_pick as wp  # noqa: E402
from app.vision import wrist_align as wa  # noqa: E402
from app.vision import wrist_ref as wr  # noqa: E402
from spikes import wrist_ref_capture as rc  # noqa: E402

LOG_DIR = ROOT / "logs" / "wrist_view_error"
# 팔마다 잴 자리: (이름, 바닥 모서리 x, y). 첫 줄은 정답 사진 자리 (대조, 0 에 가까워야 함).
# 칸 자리 = config/slots_soma.yaml 칸 가운데 − 25 (50mm 칸에 V 가 꼭 맞음)
# 방향 90 = 반시계로 90° 돌려 놓음. 12/15 S6 의 V 는 86° 였다 → 돌림 몫과 자리 몫을 가르려고 둘 다 잰다.
SPOTS = {
    "follower_2": [
        ("정답 자리", None, 0.0),
        ("정답 자리 45", None, 45.0),
        ("정답 자리 90", None, 90.0),
        ("정답 자리 -90", None, -90.0),
        ("S6", (360.0, 270.0), 0.0),
        ("S6 90", (360.0, 270.0), 90.0),
        ("S5 다시", (440.0, 340.0), 0.0),
    ],
    "follower_1": [
        ("정답 자리", None, 0.0),
        ("정답 자리 45", None, 45.0),
        ("정답 자리 90", None, 90.0),
        ("정답 자리 -90", None, -90.0),
        ("S3", (110.0, 270.0), 0.0),
        ("S1", (110.0, 340.0), 0.0),
        ("S2", (190.0, 340.0), 0.0),
    ],
}


def app_job(arm: str, piece: str, ref: wr.RefSet, corner, yaw: float) -> tuple[rc.Job, float]:
    """앱 (wrist_grasp.ref_pick → view_target) 과 같은 계산으로 그 조각의 보는 자세."""
    cells = tuple(ref.cells) if getattr(ref, "cells", None) else tuple(grasp.SHAPES[piece])
    center = wr.piece_center_from_corner(piece, corner, yaw, cells=cells)
    foot = wr.cell_centers(cells, yaw, center)
    theta, t, rms = wr.match_footprint(ref.foot, foot)
    if rms > 1.0:
        raise ValueError(f"정답 칸 배치와 안 맞음 (rms {rms:.1f}mm)")
    vt = wr.view_target(ref, theta, t)
    d = np.asarray(wp.VIEW_ROT_OFFSET_MM.get(arm, (0.0, 0.0)), float)  # 앱과 같은 회전 중심 고침
    shift = (wr.rot(theta) - np.eye(2)) @ d
    vt = {**vt, "x": vt["x"] + float(shift[0]), "y": vt["y"] + float(shift[1])}
    job = rc.Job(
        arm,
        piece,
        (float(corner[0]), float(corner[1])),
        float(vt["yaw"]),
        cells,
        foot,
        center,
        np.array([vt["x"], vt["y"]], float),
        float(vt["z"]),
        wr.canonical_index(piece),
    )
    return job, float(theta)


def roll_kin(kin, ref: wr.RefSet, theta: float):
    """앱 (wrist_grasp._view_pose) 처럼 손목 돌림 해를 정답 + θ 쪽으로 고르게 한 kin."""
    if ref.view_seed is None:
        return kin
    want = [float(v) for v in ref.view_seed]
    want[4] += theta

    def solve(x, y, z, yaw, seed, down):
        return kin.solve(x, y, z, yaw, seed if seed is not None else want, down)

    return kin._replace(solve=solve)


def plan(arm: str, piece: str, kin, area) -> list[tuple[str, rc.Job, dict]]:
    out = []
    ref = wr.load_ref(wr.find_ref(arm, piece, wr.canonical_index(piece)))
    for name, corner, yaw in SPOTS[arm]:
        try:
            job, theta = app_job(arm, piece, ref, corner if corner is not None else ref.corner, yaw)
            q = rc.solve_poses(job, roll_kin(kin, ref, theta), area)
            if ref.view_seed is not None and abs(q["base"][4] - ref.view_seed[4] - theta) > 45:
                raise ValueError(f"손목이 {ref.view_seed[4] + theta:.0f}° 쪽으로 못 돎")
        except ValueError as e:
            print(f"  {name}: 건너뜀 — {e}")
            continue
        out.append((f"{name}", job, q, yaw))
    return out


def measure(cap: rc.Capture, ref: wr.RefSet, name: str, job: rc.Job, q: dict) -> dict:
    way = [q["high"], q["base"]] if q["high"] is not None else [q["base"]]
    for p in way:
        cap.move(f"{name} 보는 자리로", p)
    mask, _, qa = cap.shot(name)
    off = wa.compare_ref(ref.ref, mask, 200.0)
    tip = np.asarray(cap.kin.tip(qa[:5]), float)
    row = {
        "spot": name,
        "view_yaw": round(float(job.view_yaw), 1),
        "corner": list(job.corner),
        "view_cmd_xy": [round(float(v), 1) for v in job.view_xy],
        "view_fk_xy": [round(float(v), 1) for v in tip[:2]],
        "status": off.status,
        "dx_mm": round(float(off.dx_mm), 1),
        "dy_mm": round(float(off.dy_mm), 1),
        "dyaw_deg": round(float(off.dyaw_deg), 1),
        "iou": round(float(off.iou), 3),
        "err_mm": round(float(np.hypot(off.dx_mm, off.dy_mm)), 1),
    }
    for p in reversed(way):
        cap.move("위로", p)
    return row


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--arm", choices=sorted(SPOTS), required=True)
    ap.add_argument("--piece", choices=sorted(grasp.SHAPES), default="soma_v")
    ap.add_argument("--speed", type=float, default=motion.SPEED_PCT)
    ap.add_argument("--src", help="손목 카메라 직접 지정 (예: usb:2)")
    ap.add_argument("--plan-only", action="store_true", help="계산만 (팔 · 카메라 안 엶)")
    ap.add_argument("--only", nargs="+", help="이 자리만 (예: --only 90 → 이름에 90 이 든 자리)")
    a = ap.parse_args(argv)
    try:
        kin = pk.real_kinematics(a.arm)
        setup = pk.DEFAULT_SETUPS[a.arm]
        ref = wr.load_ref(wr.find_ref(a.arm, a.piece, wr.canonical_index(a.piece)))
        jobs = plan(a.arm, a.piece, kin, setup.area)
        if a.only:
            jobs = [j for j in jobs if any(w in j[0] for w in a.only)]
        for name, job, _, yaw in jobs:
            print(
                f"  {name}: 바닥 모서리 ({job.corner[0]:.0f}, {job.corner[1]:.0f}) 방향 {yaw:.0f}° · "
                f"보는 손끝 ({job.view_xy[0]:.1f}, {job.view_xy[1]:.1f}, {job.view_z:.0f})"
            )
        if a.plan_only:
            print(f"계산 통과: {len(jobs)}곳")
            return 0

        from app.hw.wrist_camera import WristCameras, rotations
        from app.ui import settings
        from spikes.ik_pick_place import connect, leave_fold
        from spikes.wrist_align_check import open_wrist

        folder = LOG_DIR / f"{time.strftime('%Y%m%d_%H%M%S')}_{a.arm}_{a.piece}"
        slot = rc.SLOT[a.arm]
        cam = open_wrist(a.arm, a.src)
        arm = None
        rows: list[dict] = []
        try:
            arm = connect(a.arm)
            if not leave_fold(arm, a.arm):
                return 1
            for name, job, q, yaw in jobs:
                cap = rc.Capture(
                    arm,
                    job,
                    kin,
                    setup,
                    WristCameras({slot: cam}, rotate=rotations(settings.devices_config())),
                    slot,
                    lambda rgb: wr.wrist_mask(rgb, a.piece),
                    wr.hand_fraction,
                    rc._enter,
                    speed=a.speed,
                    folder=folder / name,
                )
                if not rc._enter(
                    f"\n[{name}] {a.piece} 바닥 모서리를 ({job.corner[0]:.0f}, {job.corner[1]:.0f}) 에"
                    f" 방향 {yaw:.0f}° 로 정확히 놓고, 다른 조각 · 손을 치우고 Enter (q = 끝): "
                ):
                    break
                try:
                    row = measure(cap, ref, name, job, q)
                except KeyboardInterrupt:
                    arm.stop()
                    raise rc.Stop("Ctrl+C — 그 자리에 멈췄습니다 (토크 유지)") from None
                rows.append(row)
                print(
                    f"  → {row['status']} · 어긋남 {row['err_mm']}mm "
                    f"(dx {row['dx_mm']}, dy {row['dy_mm']}) · 방향 {row['dyaw_deg']}° · IoU {row['iou']}"
                )
        finally:
            if rows:
                folder.mkdir(parents=True, exist_ok=True)
                (folder / "report.json").write_text(
                    json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8"
                )
                print("기록:", folder / "report.json")
            if arm is not None:
                arm.close()
            cam.close()
        return 0
    except (rc.Stop, ValueError) as e:
        print(f"멈춤: {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
