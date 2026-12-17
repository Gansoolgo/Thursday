"""잡힘 네모 사진 자동 찍기 (#183): 로봇이 조각을 집어 들고 손목 사진을 찍는다.

⚠ 실제 팔이 움직인다. 사람이 실행한다. AI 는 실행하지 않는다 (AGENTS.md 4번).
- 먼저 --plan-only 로 본다 (팔 · 카메라를 열지 않고 자리 · 자세만 계산).
- 앱 (한방) 은 먼저 끈다 (팔 포트 · 손목 카메라를 이 도구가 연다).
- 집기 값 (열기 · 닫기 · 보정 · 잡는 높이 · 속도) 은 앱과 같은 pick_place.DEFAULT_SETUPS.
- 매 바퀴 Enter 를 눌러야 출발한다 (--no-wait 면 처음 한 번만, 12/15 사용자 결정).
  Ctrl+C 는 그 자리에 멈춘다 (토크 유지, 쥔 조각도 그대로).
- 매트에는 이 조각 하나만 둔다 (옆 물체 검사를 하지 않는다).

한 바퀴: 조각 위 → 내려감 → 닫기 → 위로 들기 → [쥔 사진] → 다음 자리 위 → 내려감 → 열기
→ 위로 빠지기 → (놓친 사진이 남았으면) 그 자리에서 빈 집게 닫기 → [놓친 사진].
다음 자리는 30mm 네모 꼭짓점을 돌며 방향도 조금씩 바꾼다 (같은 자세 사진만 모이지 않게).
못 집으면 (집게가 다 닫힘) 그 자리에서 집게를 연다 → 사람이 조각을 손가락 사이에 밀어 넣고 손을
빼고 Enter → 닫고 든다.

사진은 spikes/wrist_held_box.py 와 같은 곳 (logs/wrist_held/<팔>_<조각>/) 에 같은 이름으로 둔다.
전에 찍은 사진은 old_<시각>/ 으로 옮긴다 (--keep 이면 그대로 둔다). 다 찍으면 make 를 바로 한다.

실행 (PowerShell, 레포 폴더에서, 한방은 먼저 끈다):
    .venv\\Scripts\\python.exe -X utf8 spikes\\wrist_held_auto.py --arm follower_1 --piece soma_l --plan-only
    .venv\\Scripts\\python.exe -X utf8 spikes\\wrist_held_auto.py --arm follower_1 --piece soma_l
"""

from __future__ import annotations

import argparse
import shutil
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.skills import grasp, motion  # noqa: E402
from app.skills import pick_place as pk  # noqa: E402
from app.vision import wrist_ref as wr  # noqa: E402
from spikes import wrist_held_box as hb  # noqa: E402
from spikes import wrist_ref_capture as rc  # noqa: E402

# 조각 무게중심을 옮기는 자리 (기본 자리에서 dx, dy mm, 방향 °). 이웃끼리 30mm 떨어진다
# (motion.MIN_AB_MM 25 이상). 처음 자리는 사람이 놓는다.
MOVES = (
    (0.0, 0.0, 0.0),
    (30.0, 0.0, 10.0),
    (30.0, 30.0, -10.0),
    (0.0, 30.0, 5.0),
    (-30.0, 30.0, 0.0),
    (-30.0, 0.0, -8.0),
    (0.0, 0.0, -5.0),
    (30.0, 0.0, 0.0),
    (30.0, 30.0, 8.0),
    (0.0, 30.0, -8.0),
)  # 범위 밖 · 못 잡는 자리는 건너뛰고, 풀리지 않는 자리는 다음 차례로 넘어간다
EXTRA_TRIES = 3
TOP_CLEARS = (25.0, 20.0, 15.0)  # 빈 집게를 닫는 높이 ≥ 조각 꼭대기 + 이만큼 (풀리는 첫 값)
SETTLE_S = 0.8  # 들고 멈춘 뒤 흔들림이 가라앉을 때까지
AFTER_S = 0.3


class Stop(Exception):
    """여기서 끝낸다. 더 움직이지 않는다."""


@dataclass(frozen=True)
class Pose:
    """매트 위 조각 하나의 자리와, 그 자리에서 잡는 점."""

    center: tuple[float, float]
    yaw: float
    spot: motion.Spot  # 잡을 칸 가운데 · 손가락이 닫히는 방향
    grasp_z: float  # 손끝 높이 (칸 가운데 − 잡는 높이 낮춤)
    top_mm: float  # 조각 꼭대기 높이


def poses(arm_id: str, piece: str, corner=None) -> tuple[rc.Job, list[Pose]]:
    """기본 자리 (손목 정답 사진과 같은 자리) 와 옮길 자리들. 잡는 칸은 정답 사진과 같은 칸."""
    job = rc.job_for(arm_id, piece, corner)
    setup = pk.DEFAULT_SETUPS[arm_id]
    base = np.asarray(job.center, float)
    first = grasp.plan_grasps(job.cells, tuple(base), 0.0, wr.CUBE, wr.MAX_OPEN_MM)
    if not first:
        raise Stop(f"{piece}: 잡을 자리가 없습니다")
    want = (first[0].cells, first[0].axis)
    out = []
    for k, (dx, dy, dyaw) in enumerate(MOVES):
        c = (float(base[0] + dx), float(base[1] + dy))
        gs = grasp.plan_grasps(job.cells, c, dyaw, wr.CUBE, wr.MAX_OPEN_MM)
        g = next((g for g in gs if (g.cells, g.axis) == want), None)
        bad = ""
        if g is None:
            bad = "같은 칸을 못 잡음"
        elif not motion.inside(setup.area, g.center_mm[0], g.center_mm[1]):
            bad = f"잡는 점 ({g.center_mm[0]:.0f}, {g.center_mm[1]:.0f}) 가 범위 밖"
        if bad:
            if k == 0:
                raise Stop(f"처음 자리: {bad}")
            continue  # 못 쓰는 자리는 건너뛴다
        spot = motion.Spot(g.center_mm[0], g.center_mm[1], g.yaw_deg)
        gz = float(g.center_mm[2]) - setup.grasp_lower_mm
        out.append(Pose(c, dyaw, spot, gz, (max(z for *_, z in job.cells) + 1) * wr.CUBE))
    return job, out


def next_move(arm_id: str, start, ps: list[Pose], i: int) -> tuple[int, motion.Plan]:
    """ps[i] 에서 집어 놓을 다음 자리: i 다음 차례부터 풀리는 첫 자리. 없으면 Stop."""
    why = []
    for k in range(1, len(ps)):
        j = (i + k) % len(ps)
        a, b = ps[i], ps[j]
        if np.hypot(b.spot.x - a.spot.x, b.spot.y - a.spot.y) < motion.MIN_AB_MM:
            continue
        try:
            return j, plan_move(arm_id, start, a, b)
        except (Stop, ValueError) as e:
            why.append(f"{j}: {e}")
    raise Stop("옮겨 놓을 자리가 없습니다 — " + " · ".join(why[:3]))


def plan_move(arm_id: str, start, a: Pose, b: Pose) -> motion.Plan:
    """a 에서 집어 b 에 놓기. 꼭대기 위 여유를 TOP_CLEARS 차례로 (높을수록 먼저) 해 본다."""
    err: Exception = Stop("계산 안 함")
    for clear in TOP_CLEARS:
        try:
            return _plan_move(arm_id, start, a, b, clear)
        except (Stop, ValueError) as e:
            err = e
    raise err


def _plan_move(arm_id: str, start, a: Pose, b: Pose, top_clear: float) -> motion.Plan:
    """a 에서 집어 b 에 놓기. 앱 (pick_place._plan) 과 같은 값 · 같은 순서로 푼다."""
    s = pk.DEFAULT_SETUPS[arm_id]
    kin = pk.real_kinematics(arm_id)
    solve, axes, tip = kin[:3]
    place_z = a.grasp_z + motion.PLACE_LIFT_MM
    # 놓고 위로 빠진 뒤 그 자리에서 빈 집게를 닫는다. 2층 조각은 앱 위 높이 (55mm) 면 팔 1 이 처져
    # 닫는 손가락이 2층 칸에 걸렸다 (12/15 P, 12.5% 에서 막힘) → 꼭대기 + top_clear 까지 올린다.
    # 쥔 사진은 손목 카메라와 쥔 조각 사이가 같아 높이와 상관없다. 놓친 사진만 더 높아진다.
    above = max(s.above_mm, place_z + 20.0, a.top_mm + top_clear)
    if bad := motion.gripper_problem(s.open_pct, s.close_pct) or motion.height_problem(
        a.grasp_z, above, place_z
    ):
        raise Stop(bad)
    ga = motion.aim_grasp(
        solve, axes, a.spot, s.above_mm, None, s.grasp_shift, s.mat_bias, s.tip_fix
    )
    gb = motion.aim_grasp(
        solve, axes, b.spot, s.above_mm, ga.seed, s.grasp_shift, s.mat_bias, s.tip_fix
    )
    plan = motion.plan_pick_place(
        solve,
        tip,
        start,
        ga.tip,
        gb.tip,
        s.open_pct,
        s.close_pct,
        a.grasp_z,
        above,
        s.area,
        place_z=place_z,
        seeds=(ga.seed, gb.seed),
    )
    bad = motion.jaw_problem(axes, plan.steps[1].joints, ga) or motion.jaw_problem(
        axes, plan.steps[5].joints, gb
    )
    if bad:
        raise Stop(bad)
    return plan


def held_grip(steps, hold: float, close: float) -> list[motion.Step]:
    """쥔 채 가는 걸음의 집게 명령을 닫기값 대신 hold 로 (execute 를 나눠 부르면 잊으므로)."""
    return [
        replace(st, joints=(*st.joints[:5], hold))
        if st.kind == "move" and st.joints[5] == close
        else st
        for st in steps
    ]


class Shooter:
    """팔을 움직이며 쥔 · 놓친 사진을 모은다."""

    def __init__(self, arm, arm_id: str, piece: str, cams, slot: str, folder: Path, speed: float):
        self.arm, self.arm_id, self.piece = arm, arm_id, piece
        self.cams, self.slot, self.folder = cams, slot, folder
        self.s = pk.DEFAULT_SETUPS[arm_id]
        self.speed = speed
        self.tip = pk.real_kinematics(arm_id)[2]
        self.danger = motion.danger_check(arm)
        self.model = wr.seg_model()
        self.count = {k: 0 for k in hb.KINDS}

    def run(self, plan_steps, name: str) -> motion.RunResult:
        self.arm.release_stop()
        return motion.execute(
            self.arm,
            motion.Plan(list(plan_steps)),
            self.speed,
            self.s.close_pct,
            self.s.open_pct,
            self.danger,
            guard=motion.step_guard(self.tip, self.s.area),
            squeeze_pct=self.s.squeeze_pct,
            stop_on_missed=False,
        )

    def must(self, r: motion.RunResult, what: str) -> None:
        if r.status != "DONE":
            raise Stop(f"{what}: {r.status} · {r.at} · {r.message}")

    def shot(self, kind: str) -> bool:
        """멈춘 뒤 찍힌 사진 한 장을 저장. 조각 · 손 검사에 걸리면 저장하지 않고 False."""
        time.sleep(SETTLE_S)
        stopped = time.time()
        time.sleep(AFTER_S)
        rgb = None
        for _ in range(5):
            rgb, t = self.cams.snapshot(self.slot)
            if rgb is not None and t is not None and t >= stopped:
                break
            rgb = None
            time.sleep(AFTER_S)
        if rgb is None:
            raise Stop("멈춘 뒤 찍힌 손목 사진이 없습니다 (카메라 확인)")
        mask = wr.wrist_mask(rgb, self.piece, self.model)  # 앱 · make 와 같은 마스크
        why = ""
        if kind == "held" and (mask is None or not mask.any()):
            hits = wr.all_masks(rgb, self.model, min(wr.SEG_SCALE_RETRY))
            seen = ", ".join(f"{pid} {s:.2f}" for pid, s, _ in hits) or "없음"
            why = f"쥔 사진에서 {self.piece} 를 못 찾음 (찾은 것: {seen})"
        elif wr.hand_fraction(rgb, mask) > wr.HAND_MAX:
            why = "손목 사진에 손이 보임"
        if why:  # 버린 사진도 남긴다 (make 는 held_ · empty_ 만 읽는다)
            path = hb.save_photo(rgb, f"reject_{kind}", self.folder)
            print(f"  ✗ {why} — 저장 안 함 ({path.name})")
            return False
        path = hb.save_photo(rgb, kind, self.folder)
        self.count[kind] += 1
        print(f"  ✓ {kind} {self.count[kind]}장: {path.name}")
        return True

    def hand_in(self, steps) -> bool:
        """못 집음: 그 자리에서 열고 사람이 조각을 손가락 사이에 넣으면 닫고 든다. 들었으면 True."""
        down, close, lift = steps[1], steps[2], steps[3]
        opened = replace(
            close, name="집게 열기", kind="open", joints=(*down.joints[:5], self.s.open_pct)
        )
        self.must(self.run([opened], "집게 열기"), "집게 열기")
        if not rc._enter(
            "  못 집었습니다. 조각을 손가락 사이 매트에 밀어 넣고, 손을 빼고 Enter (q = 끝): "
        ):
            raise Stop("그만둠")
        r = self.run([close, lift], "다시 닫고 들기")
        if r.status == "MISSED":
            print("  다시 못 집었습니다.")
            return False
        self.must(r, "다시 닫고 들기")
        return True

    def cycle(self, plan: motion.Plan, want_empty: bool) -> None:
        """plan (next_move) 대로 집어 들고 쥔 사진 → 옮겨 놓고 빈 집게를 닫은 채 놓친 사진.

        plan 은 A 위 · 내려감 · 닫기 · 들기 · B 위 · 내려감 · 열기 · 빠지기 · 빈 집게 닫기 (shut).
        """
        steps = plan.steps
        if [s.kind for s in steps[:4]] != ["move", "move", "close", "move"] or steps[-1].kind != (
            "shut"
        ):
            raise Stop("계획 걸음 모양이 예상과 다릅니다 — 움직이지 않습니다")
        r = self.run(steps[:4], "집어 들기")
        if r.status == "MISSED":
            if not self.hand_in(steps):
                raise Stop("못 집음 — 조각 자리를 확인하고 다시 실행하세요")
        else:
            self.must(r, "집어 들기")
        self.shot("held")
        now = self.arm.read_joints()
        if now is None:
            raise Stop("관절을 못 읽었습니다")
        hold = max(self.s.close_pct, float(now[motion.GRIPPER]) - self.s.squeeze_pct)
        # 놓고 위로 빠진 뒤 그 자리에서 빈 집게를 닫는다 (계획 마지막 걸음) = 놓친 모습
        self.must(self.run(held_grip(steps[4:], hold, self.s.close_pct), "놓기"), "옮겨 놓기")
        if want_empty:
            self.shot("empty")


def move_old(folder: Path) -> Path | None:
    old = [p for k in hb.KINDS for p in folder.glob(f"{k}_*.png")]
    if not old:
        return None
    dest = folder / f"old_{time.strftime('%Y%m%d_%H%M%S')}"
    dest.mkdir(parents=True)
    for p in old:
        shutil.move(str(p), str(dest / p.name))
    return dest


def describe(job: rc.Job, ps: list[Pose]) -> str:
    lines = [
        f"{job.arm_id} · {job.piece}: 기본 자세 (뒤집지 않음), 방향 0°",
        f"처음 놓을 자리 — 바닥 모서리 (x · y 가 가장 작은 쪽): ({job.corner[0]:.0f}, {job.corner[1]:.0f}) mm",
        "옮기는 자리 (조각 무게중심 · 방향 → 잡는 점 · 집게 방향 · 잡는 높이):",
    ]
    for i, p in enumerate(ps):
        lines.append(
            f"  {i}: ({p.center[0]:.1f}, {p.center[1]:.1f}) {p.yaw:+.0f}°"
            f" → ({p.spot.x:.1f}, {p.spot.y:.1f}) {p.spot.yaw:.0f}° · {p.grasp_z:.1f}mm"
        )
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--arm", choices=sorted(rc.SLOT), required=True)
    ap.add_argument("--piece", choices=sorted(grasp.SHAPES), required=True)
    ap.add_argument("--held", type=int, default=hb.MIN_PHOTOS["held"], help="쥔 사진 수")
    ap.add_argument("--empty", type=int, default=hb.MIN_PHOTOS["empty"], help="놓친 사진 수")
    ap.add_argument("--corner", type=float, nargs=2, metavar=("X", "Y"), help="처음 놓을 모서리")
    ap.add_argument("--speed", type=float, default=None, help="속도 %% (기본: 앱 값)")
    ap.add_argument("--src", help="손목 카메라 직접 지정 (예: usb:2)")
    ap.add_argument("--keep", action="store_true", help="전에 찍은 사진을 옮기지 않고 같이 씀")
    ap.add_argument("--plan-only", action="store_true", help="계산만 (팔 · 카메라 안 엶)")
    ap.add_argument(
        "--no-wait",
        action="store_true",
        help="바퀴마다 Enter 를 묻지 않고 이어 돈다 (처음 놓기 · 못 집음 · 저장은 그대로 묻는다)",
    )
    a = ap.parse_args(argv)
    try:
        setup = pk.DEFAULT_SETUPS[a.arm]
        speed = setup.speed_pct if a.speed is None else a.speed
        if not 1 <= speed <= motion.SPEED_MAX:
            raise Stop(f"속도는 1~{motion.SPEED_MAX:.0f}%")
        if a.held < hb.MIN_PHOTOS["held"] or a.empty < hb.MIN_PHOTOS["empty"]:
            raise Stop(
                f"사진은 적어도 쥔 {hb.MIN_PHOTOS['held']} · 놓친 {hb.MIN_PHOTOS['empty']}장"
            )
        job, ps = poses(a.arm, a.piece, a.corner)
        print(describe(job, ps))
        n = max(a.held, a.empty)
        if a.plan_only:
            from spikes.ik_pick_place import standby_start

            q = standby_start(a.arm)
            if q is None:
                raise Stop("앱 대기 자세를 설정에서 못 읽었습니다")
            start, i = [*q, setup.open_pct], 0
            for k in range(n):
                j, plan = next_move(a.arm, start, ps, i)
                print(f"[{k + 1}] 자리 {i} → {j} · " + " · ".join(plan.notes))
                start, i = list(plan.steps[-1].joints), j
            print(f"계산 통과: {n}바퀴 (쥔 {a.held} · 놓친 {a.empty}장)")
            return 0

        from app.hw.wrist_camera import WristCameras, rotations
        from app.ui import settings
        from spikes.ik_pick_place import STOPPED_NOTE, connect, leave_fold
        from spikes.wrist_align_check import open_wrist

        folder = hb.photo_dir(a.arm, a.piece)
        if not a.keep and (moved_to := move_old(folder)):
            print(f"전에 찍은 사진을 옮김: {moved_to}")
        slot = rc.SLOT[a.arm]
        cam = open_wrist(a.arm, a.src)
        arm = None
        try:
            cams = WristCameras({slot: cam}, rotate=rotations(settings.devices_config()))
            arm = connect(a.arm)
            sh = Shooter(arm, a.arm, a.piece, cams, slot, folder, speed)
            if not rc._enter(
                f"조각 바닥 모서리를 ({job.corner[0]:.0f}, {job.corner[1]:.0f}) 에 방향 0° 로 놓고, "
                "매트에 다른 조각 · 손이 없으면 Enter (q = 끝): "
            ):
                return 1
            if not leave_fold(arm, a.arm):
                return 1
            try:
                i = 0
                for k in range(n + EXTRA_TRIES):  # 사진이 검사에 걸려 버려지면 몇 바퀴 더
                    if sh.count["held"] >= a.held and sh.count["empty"] >= a.empty:
                        break
                    q = arm.read_joints()
                    if q is None:
                        raise Stop("관절을 못 읽었습니다")
                    j, plan = next_move(a.arm, list(q), ps, i)
                    pa, pb = ps[i], ps[j]
                    print(
                        f"\n=== {k + 1}: ({pa.center[0]:.0f}, {pa.center[1]:.0f}) {pa.yaw:+.0f}°"
                        f" → ({pb.center[0]:.0f}, {pb.center[1]:.0f}) {pb.yaw:+.0f}°"
                        f" · 쥔 {sh.count['held']}/{a.held} · 놓친 {sh.count['empty']}/{a.empty}"
                    )
                    if not a.no_wait and not rc._enter(
                        "  Enter = 이 바퀴 출발 (q = 여기서 끝내고 네모 계산): "
                    ):
                        break
                    sh.cycle(plan, sh.count["empty"] < a.empty)
                    i = j
            except KeyboardInterrupt:
                arm.stop()
                print(STOPPED_NOTE)
                raise Stop("Ctrl+C — 그 자리에 멈췄습니다 (토크 유지)") from None
        finally:
            if arm is not None:
                arm.close()
            cam.close()
        print(f"\n찍은 사진: 쥔 {sh.count['held']} · 놓친 {sh.count['empty']}장 → {folder}")
        model = wr.seg_model()
        saved = hb.make(
            a.arm,
            a.piece,
            lambda rgb: wr.wrist_mask(rgb, a.piece, model),
            wr.hand_fraction,
            lambda text: input(text).strip().lower() in ("y", "ㅛ"),
        )
        return 0 if saved else 1
    except (Stop, ValueError, hb.Refuse) as e:
        print(f"멈춤: {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
