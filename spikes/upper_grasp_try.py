"""위층 칸 잡기 새 동작 시험 (#183). 사람이 실행한다.

⚠ 실제 팔이 움직인다. AI 는 실행하지 않는다 (AGENTS.md 4번).
⚠ 실물로 처음 해 보는 동작이다. 손가락 · 집게 몸통이 조각에 부딪히는지는 계산하지 않았다.
  E-stop 을 손 닿는 곳에 두고 지켜본다. Ctrl+C 는 그 자리에 멈춘다 (토크 유지).
- 속도 기본 5% (최대 10%). 확인한 범위 안에서만 움직인다. Enter 를 눌러야 움직인다.
- 단계를 낮은 것부터 한다: above (잡는 칸 20mm 위까지) → down (벌린 채 내려가기) → grasp
  (쥐고 들었다가 제자리에 놓기).
- 팔 1 만 움직인다. 팔 2 는 위층 높이를 잰 적이 없어 --plan-only 만 된다.

실행 (PowerShell, 레포 폴더에서, 한방은 먼저 끈다):
    .venv\\Scripts\\python.exe -X utf8 spikes\\upper_grasp_try.py --piece soma_t --posture 2 --at 175 320 --yaw 0 --plan-only
    .venv\\Scripts\\python.exe -X utf8 spikes\\upper_grasp_try.py --piece soma_t --posture 2 --at 175 320 --yaw 0 --stage above
--at 은 조각 가운데 (위에서 본 칸 무게중심) 매트 x · y, --yaw 는 조각 방향이다. 화면에 칸 가운데
자리가 나오니 그대로 놓는다. 기록: logs/upper_grasp_try/<날짜>.jsonl
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import asdict, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import hand_zone as hz  # noqa: E402
from app.skills import band_handover as bh  # noqa: E402
from app.skills import grasp, motion  # noqa: E402
from app.skills import pick_place as pk  # noqa: E402
from app.skills import upper_grasp as ug  # noqa: E402
from app.vision import soma_pose as sp  # noqa: E402
from app.vision import wrist_ref as wr  # noqa: E402
from spikes import ik_pick_place as tool  # noqa: E402

LOG_DIR = ROOT / "logs" / "upper_grasp_try"
SPEED_PCT, SPEED_MAX = 5.0, 10.0
MOVING_ARMS = ("follower_1",)


def posture_cells(piece: str, posture: int) -> tuple:
    all_ = sp.resting_postures(grasp.SHAPES[piece])
    if not 0 <= posture < len(all_):
        raise ValueError(f"{piece} 의 자세 번호는 0~{len(all_) - 1} 입니다")
    return tuple(all_[posture].cells)


def describe_piece(piece: str, posture: int, cells, at, yaw: float) -> str:
    low = min(c[2] for c in cells)
    spots = " · ".join(
        f"({x:.1f}, {y:.1f}){' 위층' if c[2] > low else ''}"
        for c, (x, y) in zip(cells, wr.cell_centers(cells, yaw, at), strict=True)
    )
    return f"{piece} 자세 {posture}, 방향 {yaw:.0f}°\n  칸 가운데 (매트 mm): {spots}"


def describe_plan(p: ug.UpperPlan) -> str:
    name = "수직 (낮은 접근)" if p.method == "low" else f"바깥으로 {ug.TILT_DEG:.0f}° 기울임"
    return (
        f"  방법: {name} · 잡는 칸 ({p.grasp_xy[0]:.1f}, {p.grasp_xy[1]:.1f}) 높이 {p.grasp_z:.1f}mm\n"
        f"  손끝 목표 ({p.xy[0]:.1f}, {p.xy[1]:.1f}) · 닫는 축 어긋남 {p.misalign_deg:.1f}°"
    )


def run(arm, args, p: ug.UpperPlan, setup, kin, danger, log_path: Path) -> str:
    """한 단계: 가기 → 사람이 보고 적기 → 되돌아오기. 끝난 상태 글을 돌려준다."""
    guard = motion.step_guard(kin.tip, setup.area)
    start = arm.read_joints()
    if start is None:
        return "관절 읽기 실패"
    go = ug.go_steps(p, args.stage, setup.open_pct, setup.close_pct)
    if bad := guard(start, go[0].joints):
        return f"출발 안 함 (지금 자세에서 가는 길): {bad}"
    if not tool.confirm("조각을 놓고 손을 뺐으면 Enter — 팔이 움직입니다 (q = 끝): "):
        return "그만둠"
    arm.release_stop()

    def execute(steps):
        return motion.execute(
            arm,
            motion.Plan(steps),
            args.speed,
            setup.close_pct,
            setup.open_pct,
            danger,
            guard=guard,
            squeeze_pct=setup.squeeze_pct,
        )

    row = {"arm": args.arm, "piece": args.piece, "posture": args.posture, "at": args.at,
           "yaw": args.yaw, "stage": args.stage, "plan": asdict(p)}  # fmt: skip
    r = execute(go)
    tool.log_row(log_path, {**row, "kind": "go", "result": asdict(r), "arrived": arm.read_joints()})
    print(f"결과: {r.status} · {r.at} · {r.message}")
    if r.status != "DONE":
        print(tool.STOPPED_NOTE)
        return r.status
    with tool.HoldWatch(arm, danger) as watch:
        seen = input("본 것 (닿음 · 밀림 · 잡힘 · 괜찮음 등): ").strip()
        back_ok = tool.confirm("Enter 를 누르면 되돌아갑니다 (q = 그 자리에 두고 끝): ")
    if not back_ok or watch.hit_danger:
        arm.stop()
    tool.log_row(log_path, {**row, "kind": "note", "note": seen, "hold_stop": watch.reason or None})
    if watch.hit_danger:
        print(f"모터 이상({watch.reason})으로 멈췄습니다. 움직이지 않고 끝냅니다.")
        print(tool.STOPPED_NOTE)
        return "모터 이상"
    if not back_ok:
        print(tool.STOPPED_NOTE)
        return "그 자리에 둠"
    arm.release_stop()
    now = arm.read_joints()
    if now is None:
        print(tool.STOPPED_NOTE)
        return "관절 읽기 실패"
    held = max(setup.close_pct, now[motion.GRIPPER] - setup.squeeze_pct)
    steps = ug.back_steps(p, args.stage, setup.open_pct, held)
    if steps:
        r = execute(steps)
        tool.log_row(log_path, {**row, "kind": "back", "result": asdict(r)})
        if r.status != "DONE":
            print(f"결과: {r.status} · {r.at} · {r.message}")
            print(tool.STOPPED_NOTE)
            return r.status
    home = motion.Step("처음 자세로", (*start[:5], setup.open_pct))
    cur = arm.read_joints()
    if cur is None or guard(cur, home.joints):
        print("처음 자세로 가는 길은 검사에 걸려 위 자리에 둡니다.")
        return "DONE"
    r = execute([home])
    return r.status


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="위층 칸 잡기 새 동작 시험 (#183)")
    ap.add_argument("--arm", default="follower_1", choices=("follower_1", "follower_2"))
    ap.add_argument("--piece", required=True, choices=sorted(grasp.SHAPES))
    ap.add_argument("--posture", type=int, required=True)
    ap.add_argument("--at", type=float, nargs=2, required=True, metavar=("X", "Y"))
    ap.add_argument("--yaw", type=float, default=0.0)
    ap.add_argument("--method", choices=ug.METHODS, help="안 주면 low 부터 되는 것")
    ap.add_argument("--stage", choices=ug.STAGES, default="above")
    ap.add_argument("--speed", type=float, default=SPEED_PCT)
    ap.add_argument(
        "--mat-bias",
        type=float,
        nargs=2,
        metavar=("DX", "DY"),
        help="쥐는 점 위치 보정 (매트 mm, 기본 코드 값)",
    )
    ap.add_argument("--plan-only", action="store_true", help="계산만 (팔을 열지 않음)")
    a = ap.parse_args(argv)
    if not 1 <= a.speed <= SPEED_MAX:
        sys.exit(f"속도는 1~{SPEED_MAX:.0f}%")
    if not a.plan_only and a.arm not in MOVING_ARMS:
        sys.exit(f"{a.arm} 는 위층 높이를 잰 적이 없어 --plan-only 만 됩니다")
    setup = pk.DEFAULT_SETUPS[a.arm]
    if a.mat_bias is not None:
        setup = replace(setup, mat_bias=tuple(a.mat_bias))
    kin = pk.real_kinematics(a.arm)
    settings = bh.load_settings()
    wait = settings.wait_mm[a.arm]
    wait_box = settings.side_box(a.arm, hz.load().band_x_mm)

    def make_plan(start) -> ug.UpperPlan:
        return ug.plan(
            kin,
            a.arm,
            setup,
            posture_cells(a.piece, a.posture),
            a.at,
            a.yaw,
            start,
            wait,
            wait_box,
            ug.METHODS if a.method is None else (a.method,),
        )

    try:
        cells = posture_cells(a.piece, a.posture)
        print(describe_piece(a.piece, a.posture, cells, a.at, a.yaw))
        print("  계산 중…")
        if a.plan_only:
            # 지금 팔 자세를 모르므로 대기 자리에서 출발한다고 보고 계산한다
            start = motion.reach_pose(kin.tip, (0.0, -30.0, 20.0, 80.0, 0.0), wait, kin.limits)
            print(describe_plan(make_plan(start[:5])))
            return 0
    except ValueError as e:
        print(f"멈춤: {e}")
        return 1

    arm = tool.connect(a.arm)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"{time.strftime('%Y%m%d_%H%M%S')}_{a.arm}.jsonl"
    danger = motion.danger_check(arm)
    try:
        now = arm.read_joints()
        if now is None:
            print("멈춤: 관절 읽기 실패")
            return 1
        p = make_plan(now[:5])
        print(describe_plan(p))
        status = run(arm, a, p, setup, kin, danger, log_path)
        print(f"끝: {status}")
        return 0 if status == "DONE" else 1
    except ValueError as e:
        print(f"멈춤: {e}")
        return 1
    except (KeyboardInterrupt, EOFError):
        arm.stop()
        print("\n중단 — 멈춤 명령을 보냈습니다.")
        print(tool.STOPPED_NOTE)
        return 1
    finally:
        arm.close()
        if log_path.exists():
            print(f"기록: {log_path}")


if __name__ == "__main__":
    raise SystemExit(main())
