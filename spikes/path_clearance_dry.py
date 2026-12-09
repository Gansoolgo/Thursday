"""#212 실물 시험 전 '계획만' 보기 — 위 카메라 → 팀 World State → pick_place.choose (실제 IK · 실제 팔 설정).

팔은 움직이지 않는다. 팔 자리에는 부르면 에러가 나는 가짜(_NoMove)를 둔다. 사람이 장면을 놓고 이 도구로
예상(어느 팔 · 잡는 자리 · 지나는 높이 · 거절 이유)을 먼저 본 뒤, 한방 v2 에서 같은 말을 시켜 실제로
움직인다. 결과 그림을 logs/path_clearance_dry/ 에 남긴다 (World State · 손가락 자리 · 팔 길).

쓰기 (Thursday-path 폴더에서, 사람이 실행):
  python spikes/path_clearance_dry.py --camera --move soma_v_0=S3 --start follower_1=j1,j2,j3,j4,j5,g
  python spikes/path_clearance_dry.py --image logs/all_camera_pick/top_now.png --move soma_l_0=S5 \
      --start follower_2=...
  --start: 한방 v2 화면의 그 팔 지금 관절 6개 (읽기 값만, 없으면 그 팔은 '관절 읽기 실패'로 계획 안 됨)
  --old: #212 전(옆 물체 검사 없음) 계획도 함께 보여 준다
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "spikes"))

OUT = ROOT / "logs" / "path_clearance_dry"


def plan_one(vision, world, obj, dest, start, old=False):
    import all_camera_pick as acp

    from app.core.types import ARM_IDS, PlanStep
    from app.skills.pick_place import PickPlaceSkill

    sk = PickPlaceSkill(
        arms={a: acp._NoMove(a, start.get(a)) for a in ARM_IDS}, posture=vision.posture
    )
    if old:
        sk._obstacles = lambda w, o: []  # #212 전과 같은 계획 (옆 물체 목록 없음)
    step = PlanStep("pick_place", obj.id, dest)
    t = time.perf_counter()
    # 실제 실행(execute)과 같은 순서: 먼저 사전 검사 → 이미 끝난 요청이면 움직이지 않음 → choose
    if dest not in world.slots:
        return sk, None, {"code": "SLOT_NOT_FOUND", "reasons": [f"없는 칸 {dest}"]}, 0.0
    pre = sk.check_precondition(step, world)
    if pre:
        return sk, None, {"code": pre, "reasons": ["사전 검사 (check_precondition) 에서 멈춤"]}, 0.0
    if sk._already_done(step, world, obj) is not None:
        return (
            sk,
            None,
            {"code": "ALREADY_DONE", "reasons": ["이미 그 칸에 있음 — 실제로도 움직이지 않음"]},
            0.0,
        )
    got, why = sk.choose(step, world, obj)
    return sk, got, why, time.perf_counter() - t


def tips(arm_id, plan):
    from app.skills import motion

    return [tuple(motion.tip_mat(arm_id, s.joints[:5])) for s in plan.steps]


def draw(path, vision, world, results):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Polygon, Rectangle

    from app.skills import grasp, motion
    from app.skills.pick_place import CUBE_MM

    plt.rcParams["font.family"] = "Malgun Gothic"
    plt.rcParams["axes.unicode_minus"] = False
    fig, axs = plt.subplots(1, 2, figsize=(16, 6.5))
    top, side = axs
    for s in world.slots.values():
        cx, cy = s.center_mm[:2]
        top.add_patch(Rectangle((cx - 25, cy - 25), 50, 50, fill=False, ec="#999", ls=":"))
        top.text(cx, cy - 33, s.id, ha="center", fontsize=8, color="#777")
    for o in world.objects:
        cells = vision.posture(o)
        if cells is None or o.yaw_deg is None:
            top.plot(*o.pose_mm[:2], "s", color="#999", ms=14)
            continue
        for poly in motion.cell_polys(
            grasp.piece_corners(cells, o.pose_mm[:2], o.yaw_deg, CUBE_MM)
        ):
            top.add_patch(Polygon(poly, fc="#90a4ae", ec="k", alpha=0.7))
        top.text(o.pose_mm[0], o.pose_mm[1], o.cls[-1].upper(), ha="center", va="center")
    for i, (label, got) in enumerate(results):
        if got is None:
            continue
        col = ["#2a9d8f", "#e76f51", "#457b9d", "#f4a261"][i % 4]
        g = got.grasp
        gap = max(motion.OPEN_GAP_MM, g.width_mm + 10.0)
        for f in motion.finger_polys(g.center_mm[0], g.center_mm[1], g.yaw_deg, gap):
            top.add_patch(Polygon(f, fc=col, ec="k", alpha=0.85))
        p = tips(got.arm_id, got.plan)
        top.plot([q[0] for q in p], [q[1] for q in p], "-o", color=col, ms=3, label=label)
        side.plot(range(len(p)), [q[2] for q in p], "-o", color=col, label=label)
    top.set(
        aspect="equal", xlabel="x (mm)", ylabel="y (mm)", title="위에서 본 계획 (손가락 · 팔 길)"
    )
    top.legend(fontsize=8)
    side.set(xlabel="걸음 순서", ylabel="손끝 높이 (mm)", title="걸음마다 손끝 높이 (실제 IK)")
    side.legend(fontsize=8)
    side.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(path, dpi=100)


def main(argv=None) -> int:
    import all_camera_pick as acp
    import cv2

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument(
        "--camera",
        action="store_true",
        help="위 카메라 (app/hw HP60C bridge, 번호는 table_calib.HP60C_INDEX['top'])",
    )
    src.add_argument("--image", type=Path, help="저장한 위 카메라 사진")
    ap.add_argument("--move", action="append", required=True, help="조각=칸 (예: soma_v_0=S3)")
    ap.add_argument("--start", action="append", default=[], help="팔=관절6개 (읽기 값)")
    ap.add_argument("--arms", default="follower_1,follower_2", help="연결 · 보정 된 팔")
    ap.add_argument("--old", action="store_true", help="#212 전 계획도 함께")
    ap.add_argument(
        "--start-park",
        action="store_true",
        help="--start 가 없는 팔은 쉬는 자리 위(IK 로 계산한 관절)에서 출발한다고 보고 계획 (연습용)",
    )
    a = ap.parse_args(argv)

    if a.image:
        bgr = cv2.imread(str(a.image))
        if bgr is None:
            print(f"사진을 읽지 못했어요: {a.image} (경로 · 파일 형식 확인)")
            return 2
    else:
        from app.vision import table_calib as tc

        idx = tc.HP60C_INDEX["top"]  # 카메라 자리 → 번호는 설정 한 곳에서 (D-17)
        bgr = acp.grab_bridge(idx)  # app/hw HP60CCamera 로 읽는다 (MSMF 직접 열기 안 씀)
        if bgr is None:
            print(f"위 카메라(bridge {idx})가 사진을 안 줍니다 (bridge 창 · 포트 표 확인)")
            return 2
    OUT.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    cv2.imwrite(str(OUT / f"top_{stamp}.jpg"), bgr)
    vision = acp.see(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), [s for s in a.arms.split(",") if s])
    world = vision.world_state()
    print(f"[보임] valid={world.valid} 조각 {len(world.objects)}")
    for o in world.objects:
        yaw = "?" if o.yaw_deg is None else f"{o.yaw_deg:.0f}°"
        cells = vision.posture(o)
        print(
            f"   {o.id:10s} x {o.pose_mm[0]:5.0f} y {o.pose_mm[1]:5.0f} 높이절반 {o.pose_mm[2]:4.1f} "
            f"{yaw:>5s} 칸 {o.slot_id} 자세 {'있음' if cells else '모름 (넓은 네모로 막음)'}"
        )
    start = {}
    for item in a.start:
        arm, vals = item.split("=", 1)
        start[arm] = [float(v) for v in vals.split(",")]
    if a.start_park:
        from app.skills import motion
        from app.skills.pick_place import DEFAULT_SETUPS

        for arm, s in DEFAULT_SETUPS.items():
            if arm in start or s.area is None:
                continue
            (x0, x1), (y0, y1) = s.area
            x, y, _ = s.park_mm or ((x0 + x1) / 2, (y0 + y1) / 2, 0.0)
            x, y = min(max(x, x0), x1), min(max(y, y0), y1)  # 확인 범위 안으로
            q = None
            for z in (80.0, 60.0, 50.0):  # 집게가 아래를 보는 자세로 풀리는 가장 높은 곳
                q = motion.mat_solver(arm)(x, y, z, 0.0, None, False)
                if q is not None:
                    break
            if q is not None:
                start[arm] = [*q, s.open_pct]
                print(
                    f"[출발 · 연습용] {arm}: ({x:.0f}, {y:.0f}, {z:.0f}) 위 = {[round(v, 1) for v in q]}"
                )

    results = []
    for mv in a.move:
        oid, dest = mv.split("=", 1)
        obj = next((o for o in world.objects if o.id == oid), None)
        if obj is None:
            print(f"\n[{mv}] World State 에 {oid} 가 없어요")
            continue
        for tag, old in (("#212", False), ("#212 전", True)) if a.old else (("#212", False),):
            _sk, got, why, dt = plan_one(vision, world, obj, dest, start, old)
            print(f"\n[{mv} · {tag}] ({dt:.1f}초)")
            if got is None:
                print(f"   거절 {why.get('code')}")
                for r in why.get("reasons", [])[:8]:
                    print(f"   - {r}")
                continue
            p = tips(got.arm_id, got.plan)
            print(
                f"   {got.arm_id} · 잡는 칸 {got.grasp.cells} · 집게 방향 {got.grasp.yaw_deg:.0f}° "
                f"→ {got.dest.id} · 가장 높은 손끝 {max(q[2] for q in p):.0f}mm · 걸음 {len(p)}"
            )
            for n in dict.fromkeys(got.notes + got.plan.notes):
                print(f"   - {n}")
            results.append((f"{mv} {tag}", got))
    if results:
        png = OUT / f"plan_{stamp}.png"
        draw(png, vision, world, results)
        print(f"\n[그림] {png}")
    print("\n팔은 움직이지 않았어요. 실제로 옮기려면 한방 v2 에서 같은 일을 말로 시키세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
