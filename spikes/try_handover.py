"""가르친 전달 칸 자세로 팔이 제자리에 가는지 보는 시험 (#10, 사람이 실행, 조각 없이).

    python spikes/try_handover.py --arm follower_1 --plan-only   # 팔 없이 자세 · 계산값만
    python spikes/try_handover.py --arm follower_1               # 실제로 움직임 (저속)

대기 자세 → 칸 위 → 놓는 자세 (멈춰서 손끝 위치를 잼) → 칸 위 → 대기 자세. 걸음마다 Enter 를 기다린다.
- 대기 자세: 확인 범위 안 (기본 매트 175, 320) 위 60mm 에 집게를 세운 IK 자세 (Skill 의 "A 위" 와 같은 쪽).
- 칸 위 · 놓는 자세: config/handover_poses.yaml 의 가르친 관절값 그대로.
- 집게는 지금 값 그대로 (열고 닫지 않음). 부하 · 온도 위험 검사는 걸음마다 (motion.danger_check).
- 계산 손끝 높이는 기울인 자세에서 실제와 다를 수 있다 (12/04 H1: 계산이 약 3cm 낮게 나옴 의심).
  놓는 자세에서 실제 손끝 위치 · 높이를 자로 재 주세요.
- Ctrl+C 를 누르면 그 자리에 멈춘다 (토크 유지).
- 길 검사 (Skill 과 같은 기준, 걸음마다 지금 읽은 자세에서 다시 봄 — motion.step_guard):
  대기 · 칸 위로 가는 걸음은 손끝 MIN_PATH_Z_MM 이상 · 확인 범위와 칸을 덮는 네모 안,
  칸 위 ↔ 놓는 자세는 칸 ± AREA_MARGIN_MM 안 · 손끝 RELEASE_MIN_Z_MM 이상. 아니면 움직이지 않는다.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.skills import motion  # noqa: E402
from app.skills.pick_place import load_handover_poses  # noqa: E402

DEFAULT_SLOT = {"follower_1": "H1", "follower_2": "H2"}
# 집게를 세운 IK 가 풀리는 높이 (12/04 계산: 팔 1 (175, 320) 은 60mm 까지, 팔 2 (435, 320) 는 80mm 까지)
DEFAULT_STANDBY = {"follower_1": (175.0, 320.0, 60.0), "follower_2": (435.0, 320.0, 70.0)}
# 전달 칸 (12/04 확정, config/handover_poses.yaml 머리말과 같음) ((x0, x1), (y0, y1))
SLOT_BOX = {"H1": ((35.0, 85.0), (105.0, 155.0)), "H2": ((495.0, 545.0), (105.0, 155.0))}
STANDBY_MIN_Z_MM = motion.TAUGHT_ABOVE_MIN_Z_MM  # 대기 자세 손끝은 이보다 높게 (40mm)
# 확인 범위 (motion.CHECKED_AREA) 가 아직 없는 팔의 이 도구용 범위 — 팔 1 범위를 좌우로 뒤집은 것.
# 팔 2 로 집어 옮기기 범위를 확인하면 CHECKED_AREA 로 옮긴다.
TRY_AREA = {"follower_2": ((345.0, 505.0), (260.0, 375.0))}


def legs(arm_id: str, slot: str, standby: tuple[float, float, float]):
    """걸음마다 길 검사 기준 [(범위, 바닥 높이)] — poses() 와 같은 순서. 못 만들면 SystemExit."""
    box = SLOT_BOX.get(slot)
    if box is None:
        sys.exit(f"{slot} 칸 좌표를 모릅니다 (SLOT_BOX: {', '.join(SLOT_BOX)})")
    area = motion.CHECKED_AREA.get(arm_id) or TRY_AREA.get(arm_id)
    if area is None:
        sys.exit(f"{arm_id} 의 작업 범위를 모릅니다 (motion.CHECKED_AREA · TRY_AREA)")
    x, y, z = standby
    if z < STANDBY_MIN_Z_MM:
        sys.exit(f"대기 자세 높이 {z:.0f}mm — {STANDBY_MIN_Z_MM:.0f}mm 이상으로")
    if area is not None and not motion.inside(area, x, y):
        sys.exit(f"대기 자세 ({x:.0f}, {y:.0f}) 가 {arm_id} 확인 범위 {area} 밖입니다")
    wide = motion.cover_area(area, box)
    far = (wide, motion.MIN_PATH_Z_MM)
    near = (box, motion.RELEASE_MIN_Z_MM)
    return [far, far, near, near, far]


def path_problem(arm_id: str, q0, q1, leg) -> str:
    """q0 → q1 길이 leg (범위, 바닥) 를 지키나. 문제면 이유, 아니면 ""."""
    pts = motion.path_tips(lambda v: motion.tip_mat(arm_id, v), q0, q1)
    return motion.area_problem(pts, leg[0]) or motion.floor_problem(pts, leg[1])


def poses(arm_id: str, slot: str, standby: tuple[float, float, float], seed=None):
    """[(이름, 관절 5개)] — 대기 → 칸 위 → 놓기 → 칸 위 → 대기. 못 만들면 SystemExit."""
    taught = (load_handover_poses().get(slot) or {}).get(arm_id)
    if taught is None:
        sys.exit(
            f"config/handover_poses.yaml 에 {slot}.{arm_id} 가 없습니다 (teach_handover.py 먼저)"
        )
    x, y, z = standby
    q = motion.mat_solver(arm_id)(x, y, z, 0.0, seed, False)
    if q is None:
        sys.exit(f"대기 자세 ({x:.0f}, {y:.0f}, 높이 {z:.0f}) 를 집게 수직으로 풀 수 없습니다")
    st = tuple(float(v) for v in q[:5])
    up, rel = tuple(taught.above), tuple(taught.release)
    return [
        ("대기 자세", st),
        ("칸 위 (가르친 자세)", up),
        ("놓는 자세 (가르친 자세)", rel),
        ("칸 위로 빠지기", up),
        ("대기 자세로 돌아오기", st),
    ]


def describe(arm_id: str, steps) -> list[str]:
    out = []
    prev = None
    for name, q in steps:
        x, y, z = (float(v) for v in motion.tip_mat(arm_id, q)[:3])
        line = (
            f"{name}: 관절 {[round(v, 1) for v in q]} · 계산 손끝 ({x:.0f}, {y:.0f}, 높이 {z:.0f})"
        )
        if prev is not None:
            low = min(
                float(p[2]) for p in motion.path_tips(lambda v: motion.tip_mat(arm_id, v), prev, q)
            )
            line += f" · 가는 길 계산 최저 {low:.0f}mm"
        out.append(line)
        prev = q
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="가르친 전달 칸 자세로 가 보기 (#10, 조각 없이)")
    ap.add_argument("--arm", required=True, choices=["follower_1", "follower_2"])
    ap.add_argument("--slot", help="전달 칸 id (기본: 팔 1 = H1, 팔 2 = H2)")
    ap.add_argument("--standby", type=float, nargs=3, metavar=("X", "Y", "Z"))
    ap.add_argument("--speed", type=float, default=motion.SPEED_PCT)
    ap.add_argument("--plan-only", action="store_true", help="팔에 연결하지 않고 자세만 출력")
    args = ap.parse_args(argv)
    if not 1 <= args.speed <= motion.SPEED_MAX:
        sys.exit(f"--speed 는 1 ~ {motion.SPEED_MAX:.0f}")
    slot = args.slot or DEFAULT_SLOT[args.arm]
    standby = tuple(args.standby) if args.standby else DEFAULT_STANDBY[args.arm]

    guards = legs(args.arm, slot, standby)
    if args.plan_only:
        steps = poses(args.arm, slot, standby)
        for line in describe(args.arm, steps):
            print(line)
        for (name, q0), (_n, q1), leg in zip(steps, steps[1:], guards[1:], strict=False):
            bad = path_problem(args.arm, q0, q1, leg)
            if bad:
                print(f"길 검사: {name} → {_n}: {bad}")
        return

    from spikes.ik_pick_place import connect

    arm = connect(args.arm)
    try:
        cur = arm.read_joints()
        if cur is None:
            sys.exit(f"관절 읽기 실패: {arm.error}")
        steps = poses(args.arm, slot, standby, list(cur[:5]))
        for line in describe(args.arm, [("지금", tuple(float(v) for v in cur[:5])), *steps]):
            print(line)
        grip = float(cur[5])
        danger = motion.danger_check(arm)
        print(f"\n속도 {args.speed:.0f}% · 집게 {grip:.0f}% 그대로 · Ctrl+C = 그 자리 멈춤")
        tip = lambda v: motion.tip_mat(args.arm, v)  # noqa: E731
        guard = motion.step_guard(tip, None)
        for (name, q), (area, floor) in zip(steps, guards, strict=True):
            if input(f"\nEnter → {name} 로 이동 (q = 그만): ").strip().lower() == "q":
                print("그만둡니다 (토크 유지)")
                break
            step = motion.Step(name, (*q, grip), guard_area=area, guard_floor_mm=floor)
            r = motion.execute(
                arm, motion.Plan([step]), args.speed, grip, grip, danger, guard=guard
            )
            now = arm.read_joints()
            if now is not None:
                x, y, z = (float(v) for v in motion.tip_mat(args.arm, now[:5])[:3])
                print(
                    f"  {r.status} ({r.seconds:.1f}초) · 도착 계산 손끝 ({x:.0f}, {y:.0f}, 높이 {z:.0f})"
                )
            else:
                print(f"  {r.status} ({r.seconds:.1f}초) · 도착 관절 읽기 실패")
            if r.status != "DONE":
                print(f"  멈춤: {r.at} {r.message}")
                break
            if name.startswith("놓는 자세"):
                print(
                    f"  → 손가락 사이 가운데의 실제 매트 x · y 와 손끝 높이를 재 주세요 "
                    f"({slot} 칸 안인지)"
                )
    except (KeyboardInterrupt, EOFError):
        arm.stop()
        print("\n중단 — 그 자리에 멈춤 명령을 보냈습니다 (토크 유지).")
    finally:
        arm.close()


if __name__ == "__main__":
    main()
