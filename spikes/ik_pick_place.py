"""IK 로 소마 조각을 A 에서 집어 B 에 놓기 — 반복 시험 도구 (#4). 사람이 실행한다.

⚠ 실제 팔이 움직인다. AI 는 이 프로그램을 실행하지 않는다 (AGENTS.md 4번).
- 출발 전에 모든 자세를 IK 로 미리 풀고, 하나라도 못 풀거나 경로가 너무 낮으면 움직이지 않는다.
- 매 회 Enter 를 눌러야 출발한다. Ctrl+C 는 그 자리에 멈춘다 (토크 유지, 쥔 조각도 그대로).
- 속도 기본 10% (최대 20%). 움직이는 동안 모터 온도 · 부하를 0.5초마다 보고 위험하면 멈춘다
  (집게 모터 부하는 조각을 쥐면 높아서 보지 않는다, 12/01 기록).
- 좌표는 매트 눈금 (mm, app/skills/ik.py CALIB_MAT 와 같음). 팔 1 보정은
  x 95~255 · y 260~375 에서만 확인했다 → 그 밖은 --allow-outside 를 줘야 한다.

순서 (한 번): A 위 → A 로 내려감 → 집게 닫기 → 쥐었는지 확인 → A 위로 들기 → B 위
→ B 로 내려감 → 집게 열기 → B 위로 빠지기. --reps 로 반복하면 A ↔ B 를 번갈아 옮긴다.

쓰기 (저장소 맨 위에서, 한방은 먼저 끈다):
    .venv\\Scripts\\python.exe -X utf8 spikes\\ik_pick_place.py --arm follower_1 --from 150 330 0 --to 220 360 0 --open 40 --close 5 --reps 20
    --from / --to: 조각(잡을 칸) 가운데 매트 x y (mm) 와 손가락이 실제로 닫히는 방향
        (°, 매트 x 축 기준: 0 = 좌우로 닫힘, 90 = 앞뒤로 닫힘). 시작할 때 움직이는 손가락이
        어느 쪽으로 열리는지 보여 준다 → 그쪽에 조각의 옆 칸이 없게 놓는다.
    --grasp-shift DX DY · --mat-bias DX DY: 쥐는 점 보정 (집게 축 · 매트, 기본 12/03 잰 값, 0 0 = 없음)
    --open / --close: 집게 명령값 (%). 한방 3D · 관절값에서 집게를 연 값 · 조각 없이 닫은 값을 읽어 넣는다.
        닫기 < 열기 라고 본다 (LeRobot SO-101 기본: 0 쪽이 닫힘). 반대면 출발 전에 막힌다.
    --plan-only: 팔을 연결하지 않고 계산 결과만 보여 준다.
    --probe-grasp: 조각 쥐어 보기. --from 에 조각을 놓으면 벌린 채 내려가 쥐고 멈춘다 → 조각 가운데 입력.
    --probe: 잡는 점 재기. 조각 없이 --from 으로 내려가 멈추면 손끝 눈금을 입력 (보정 있음 · 없음, --no-down-bias 면 없음만).
    --no-down-bias: 내려갈 때 팔꿈치 명령 보정(-2.3°)을 빼고 계산.
    --sag-comp: 팔 2 처짐 보정 (--probe · --probe-grasp 에서만, 기본 꺼짐, app/skills/sag.py).
        손끝 30mm 이상(낮게 잡으면 35mm 의 "A 바로 위")에서 도착한 어깨 각도를 읽어 다시 명령하고,
        더한 값을 그 뒤 걸음에도 넣는다. --probe 는 보정 끔 → 켬으로 한 번씩 한다.
        잡는 높이 12mm 이상, 재기 범위 안에서만. 서보 설정은 쓰지 않는다.
    --to-slot H1 --piece soma_l: 전달 칸 모드 (#10). 이때 --from 은 조각 전체의 가운데 x y 와
        조각 방향 (비전이 주는 값과 같음, grasp.SHAPES 기본 자세로 놓음). 잡을 칸 · 손목 돌리기는
        HandOverSkill 이 고르고, 가르친 자세(config/handover_poses.yaml)로 칸에 놓는다.
        실행도 Skill 그대로 (HandOverSkill.execute). --to 는 쓰지 않는다.
기록: logs/ik_pick_place/<날짜>_<팔>.jsonl — 회마다 kind=result (움직인 결과, 바로 기록) 와
    kind=note (성공 여부 · 놓은 위치 오차 · 메모, 사람이 입력) 두 줄
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import threading
import time
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.skills import ik  # noqa: E402
from app.skills.ik import QMAX, QMIN  # noqa: E402
from app.skills.pick_place import DEFAULT_SETUPS, GRASP_LOWER_MAX_MM, TURN_TOL_DEG  # noqa: E402
from app.skills.sag import ARMS as SAG_ARMS  # noqa: E402
from app.skills.sag import LIFT, MIN_GRASP_Z_MM, SagComp  # noqa: E402

LOG_DIR = ROOT / "logs" / "ik_pick_place"
DEVICES_YAML = ROOT / "config" / "devices.yaml"
from app.skills.motion import (  # noqa: E402, F401 — 시험 도구 · 테스트가 이 이름들을 쓴다
    ABOVE_MM,
    AREA_MARGIN_MM,
    CHECKED_AREA,
    CORRIDOR_MM,
    GRASP_SHIFT_MM,
    GRASP_Z_MM,
    GRIPPER,
    HOLD_LIMIT_S,
    HOLD_MARGIN_PCT,
    IK_YAW_OFFSET_DEG,
    LOAD_STOP,
    LOW_Z_UNCHECKED_MM,
    MAT_BIAS_MM,
    MAX_DESCENT_DRIFT_MM,
    MIN_AB_MM,
    MIN_PATH_Z_MM,
    MOVED_DEG,
    PLACE_LIFT_MM,
    PROBE_AREA,
    RECHECK_GAP_S,
    RECHECK_N,
    SPEED_MAX,
    SPEED_PCT,
    SQUEEZE_MAX_PCT,
    SQUEEZE_PCT,
    TEMP_STOP,
    TEMP_VALID,
    TIP_FIX,
    Axes,
    GraspAim,
    Plan,
    RunResult,
    Solver,
    Spot,
    Step,
    TipFix,
    _load_danger,
    _temp_danger,
    aim_grasp,
    area_problem,
    danger_check,
    describe_aim,
    execute,
    floor_problem,
    grasp_probe_steps,
    grip_axes,
    grip_frame,
    gripper_problem,
    height_problem,
    held,
    in_area,
    inside,
    jaw_problem,
    mat_solver,
    moved,
    path_tips,
    plan_pick_place,
    probe_steps,
    side_word,
    step_guard,
    tip_mat,
    turned_by,
)


# ---------------- 장치 (사람이 실행) ----------------
def app_pid(arm_id: str) -> tuple[int, int, int] | None:
    """앱이 그 팔에 쓰는 서보 게인 (config/devices.yaml robots.*.pid). 없으면 None (LeRobot 기본).

    점 찍기 · 옮기기 시험은 앱과 같은 게인으로 해야 잰 값을 앱에 쓸 수 있다 (12/16: 12/14 점 찍기는
    기본 게인, 12/15 부터 앱은 P32 · I2).
    """
    import yaml

    robots = (yaml.safe_load(DEVICES_YAML.read_text(encoding="utf-8")) or {}).get("robots") or {}
    cfg = next((v for v in robots.values() if (v or {}).get("id") == arm_id), None)
    pid = (cfg or {}).get("pid")
    return None if pid is None else tuple(pid)


def connect(arm_id: str, role: str = "follower", pid: tuple[int, int, int] | str | None = "app"):
    """config/devices.yaml 의 id 로 팔을 찾아 연결한다. role="leader" 는 리더암 (가르치기 도구).

    pid: 팔로워 서보 위치 제어 (P, I, D). "app" = 앱과 같은 게인 (app_pid, 기본).
    None = LeRobot 기본 (joint_step_test 게인 비교용).
    """
    if pid == "app":
        pid = app_pid(arm_id) if role == "follower" else None
    import yaml

    from app.hw import robot as rb

    robots = (yaml.safe_load(DEVICES_YAML.read_text(encoding="utf-8")) or {}).get("robots") or {}
    cfg = next((v for v in robots.values() if (v or {}).get("id") == arm_id), None)
    if cfg is None:
        sys.exit(f"config/devices.yaml robots 에 id {arm_id} 가 없습니다")
    ports = rb.find_ports()
    serial = cfg.get("serial")
    # 시리얼이 있으면 시리얼로 먼저 고른다 — COM 번호가 바뀌어 다른 팔에 팔 1 보정값을 보내지 않게
    port = rb.match_port(ports, serial) if serial else rb.pick_port(ports, cfg.get("port"))
    if not port and serial and cfg.get("port"):
        # 12/14: Pico 비상 정지 브리지를 거치면 기판 시리얼 대신 Pico 시리얼로 보인다 → 앱과 같이
        # devices.yaml 에 적은 포트를 쓴다 (그 포트 ↔ 팔은 사람이 위치 읽기로 확인해 적은 값)
        port = rb.pick_port(ports, cfg.get("port"))
        if port:
            print(f"시리얼 {serial} 이 안 보여 devices.yaml 포트 {port} 를 씁니다 (Pico 경유)")
    if not port:
        sys.exit(
            f"{arm_id} 포트를 못 찾았습니다 (시리얼 {cfg.get('serial')}). 한방을 끄고 USB · 전원 확인"
        )
    arm = rb.SO101Arm(port, role, arm_id, pid=pid)
    gains = "" if pid is None else f" · 게인 P{pid[0]} I{pid[1]} D{pid[2]}"
    print(f"연결: {port} ({arm_id}{gains}) → {arm.connect()} {arm.error}")
    if not arm.ok:
        sys.exit("연결 실패")
    return arm


class HoldWatch:
    """쥔 채 사람 입력을 기다리는 동안 모터를 본다 (with 블록 안에서만).

    every_s 마다 danger() 를 부르고, 위험하거나 limit_s 가 지나면 arm.stop() 을 한 번 보낸다.
    stop() 은 목표 = 지금 위치라 막힌 집게가 조각을 더 누르지 않는다. 이유는 reason 에 남는다.
    with 를 빠져나오면 일꾼을 멈추고 기다린다 → 그 뒤로는 본 흐름만 팔에 접근한다.
    """

    def __init__(self, arm, danger, limit_s: float = HOLD_LIMIT_S, every_s: float = 0.5):
        self.arm, self.danger, self.limit_s, self.every_s = arm, danger, limit_s, every_s
        self.reason = ""
        self.hit_danger = (
            False  # 시간 초과가 아니라 모터 이상으로 멈췄으면 True (그 뒤로 움직이지 않음)
        )
        self._done = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)

    def __enter__(self) -> HoldWatch:
        self._t.start()
        return self

    def __exit__(self, *exc) -> bool:
        self._done.set()
        self._t.join()
        return False

    def _run(self) -> None:
        end = time.monotonic() + self.limit_s
        while not self._done.wait(self.every_s):
            try:
                msg = self.danger() if self.danger is not None else ""
            except Exception as e:  # 읽기 오류도 안전 쪽으로
                msg = f"모터 검사 실패: {e}"
            self.hit_danger = bool(msg)
            if not msg and time.monotonic() >= end:
                msg = f"쥔 채 {self.limit_s:.0f}초 지남"
            if msg:
                self.arm.stop()
                self.reason = msg
                try:  # 멈춤은 이미 보냈다. 출력이 실패해도 (콘솔 인코딩 등) 일꾼이 죽지 않게
                    print(
                        f"\n  ⚠ {msg} — 멈춤 명령(집게를 지금 자리에 둠)을 보냈습니다."
                        " 입력은 이어서 하세요."
                    )
                except (UnicodeEncodeError, OSError):
                    pass
                return


STOPPED_NOTE = (
    "⚠ 멈춤 명령은 보냈지만 팔이 실제로 멈췄는지 이 프로그램은 확인하지 못합니다 (통신이 끊겼으면\n"
    "  명령이 안 갔을 수 있음). 손을 넣기 전에 팔이 움직이지 않는지 보고, 이상하면 팔 전원부터 끄세요.\n"
    "  쥔 조각은 그대로입니다 — 한방에서 집게를 열거나, 전원을 끈 뒤 손으로 빼세요."
)


SAG_LOW_MM = 30.0  # 잡는 높이가 이 이상이면 그 자리에서 처짐을 잰다
SAG_NEAR_MM = 35.0  # 더 낮게 잡으면 조각(1층 25mm) 바로 위 이 높이에서 먼저 잰다


def sag_steps(solve, spot: Spot, steps: list[Step], grasp_z: float, above: float) -> list[Step]:
    """재기 걸음("A 위" → "A 로 내려감" → …)에 처짐 보정 표시를 붙인다.

    재는 걸음은 하나("measure")이고 그 뒤 걸음은 구한 값을 더해 보낸다("apply").
    spot = IK 에 넣은 손끝 목표.
    """
    top, down, *rest = steps
    after = [replace(s, sag="apply") for s in rest]
    if grasp_z >= SAG_LOW_MM:
        return [top, replace(down, sag="measure"), *after]
    down = replace(down, sag="apply")
    if above <= SAG_NEAR_MM:
        return [replace(top, sag="measure"), down, *after]
    q = solve(spot.x, spot.y, SAG_NEAR_MM, spot.yaw, list(top.joints[:5]), True)
    if q is None:
        raise ValueError(f"({spot.x:.0f}, {spot.y:.0f}) 높이 {SAG_NEAR_MM:.0f}mm 를 풀 수 없습니다")
    joints = (*(float(v) for v in q), down.joints[GRIPPER])
    near = Step("A 바로 위", joints, spot_xy=down.spot_xy, sag="measure")
    return [top, near, down, *after]


# 팔 2 쥐어 보기 (--probe-grasp) 만 내려가도 되는 손끝 높이. 범위 · 속도 · 정지 검사는 그대로
PROBE_GRASP_MIN_Z_MM = GRASP_Z_MM
# --sweep 계산 시작값 (팔 2 대기 자세 관절 1~4, 손목은 회차마다 바꿈). 실행 때는 지금 관절로 다시 푼다
WAIT_SEED = (12.4, -81.9, 80.0, 45.9, 0.8)
# --sweep 닫는 방향: 매트 축과 나란한 둘 + 대각선 둘. (367, 370) 에서 팔 2 손목 약 -78 ~ 148° 를 고루 덮는다
SWEEP_YAWS = (0.0, 90.0, 45.0, -45.0)
SWEEP_SEED_ROLLS = (-75.0, -45.0, -15.0, 15.0, 45.0, 75.0, 105.0, 135.0, 163.0)
ROLL_TOL_DEG = 15.0  # --roll: 풀린 손목 각도가 이보다 다르면 출발하지 않는다


def roll_problem(roll: float, joints) -> str:
    """--roll 로 정한 손목 각도와 풀린 자세의 손목 (관절 5) 이 ROLL_TOL_DEG 넘게 다르면 이유."""
    for q in joints:
        if not abs(float(q[4]) - float(roll)) <= ROLL_TOL_DEG:  # nan 이면 거절 (Codex F4)
            return (
                f"손목이 {float(q[4]):.0f}° 로 풀림 (정한 각도 {roll:.0f}°) — 방향(--from 세 번째 값)을"
                " 바꿔 주세요"
            )
    return ""


def sweep_plan(args, a: Spot) -> list[tuple[float, float]]:
    """--sweep: (닫는 방향, 손목 각도) 목록. 방향마다 손목 해가 다른 것을 모두 (팔 없이 계산)."""
    solve = mat_solver(args.arm, down_bias=not args.no_down_bias)
    axes = lambda q: grip_axes(args.arm, q)  # noqa: E731
    out: list[tuple[float, float]] = []
    seen: list[float] = []  # 같은 손목 각도 (= 같은 자세) 는 한 번만
    for yaw in SWEEP_YAWS:
        for r in SWEEP_SEED_ROLLS:
            seed = [*WAIT_SEED[:4], r]
            try:
                s = Spot(a.x, a.y, yaw)
                aim = aim_grasp(solve, axes, s, args.above, seed, args.grasp_shift, args.mat_bias,
                                args.fix)  # fmt: skip
                steps, _ = grasp_probe_steps(
                    solve, aim.tip, aim.seed, args.open, args.close, args.grasp_z, args.above
                )
            except ValueError:
                continue
            got = float(steps[1].joints[4])
            if jaw_problem(axes, steps[1].joints, aim) or roll_problem(got, [steps[0].joints]):
                continue
            if all(abs(got - x) > ROLL_TOL_DEG for x in seen):
                seen.append(got)
                out.append((yaw, round(got, 1)))
    return out


def v_cells(a: Spot) -> list[tuple[float, float]]:
    """V 조각 칸 가운데 셋: 집을 칸 · 붙은 칸 (손가락 폭 쪽) · 꺾인 칸. 닫는 방향에는 다른 칸이 없다."""
    c = (math.cos(math.radians(a.yaw)), math.sin(math.radians(a.yaw)))
    n = (-c[1], c[0])
    side = 1.0 if n[1] > 0.5 or n[0] < -0.5 else -1.0  # 붙은 칸은 로봇 쪽(+y) 또는 -x 쪽으로
    nb = (a.x + side * 25.0 * n[0], a.y + side * 25.0 * n[1])
    third = (nb[0] + 25.0 * c[0], nb[1] + 25.0 * c[1])
    return [(a.x, a.y), nb, third]


def run_probe(arm, args, a: Spot, area, danger, tip, log_path: Path) -> bool | None:
    """잡는 점 재기: 팔꿈치 보정 있음 · 없음으로 한 번씩 A 로 내려가 멈추고 사람이 눈금을 읽는다.

    --probe-grasp 면 조각을 놓고 벌린 채 내려가 쥔 뒤 멈춘다 (보정은 --no-down-bias 를 따라 한 번).
    --sag-comp 의 --probe 는 처짐 보정 끔 → 켬으로 한 번씩 한다.
    """
    grasp = args.probe_grasp
    sag_on = getattr(args, "sag_comp", False)
    fix = getattr(args, "fix", None)
    if grasp:
        runs = [(not args.no_down_bias, sag_on)]
    elif sag_on:
        bias = not args.no_down_bias
        runs = [(bias, False), (bias, True)]
    else:
        runs = [(b, False) for b in ((False,) if args.no_down_bias else (True, False))]
    # 보정을 끈 회차에도 팔 2 는 도착 − 가려던 각도를 보여 준다 (끔 · 켬 비교)
    shoulder = SagComp(args.arm) if args.arm in SAG_ARMS else None
    for bias, comp_on in runs:
        word = "있음" if bias else "없음"
        cur = arm.read_joints()
        if cur is None:
            sys.exit(f"관절 읽기 실패: {arm.error}")
        comp = SagComp(args.arm) if comp_on else None
        sag_word = f" · 처짐 보정 {'켬' if comp_on else '끔'}" if sag_on else ""
        print(f"\n--- 팔꿈치 보정 {word}{sag_word}: 계산 중…")
        solve = mat_solver(args.arm, down_bias=bias)
        axes = lambda q: grip_axes(args.arm, q)  # noqa: E731
        aim = None
        try:
            if grasp:
                roll = getattr(args, "roll", None)
                seed0 = None if roll is None else [*cur[:4], float(roll)]  # 그 손목 쪽 해
                aim = aim_grasp(
                    solve, axes, a, args.above, seed0, args.grasp_shift, args.mat_bias, fix
                )
                print(describe_aim("A", a, aim))
                steps, ups = grasp_probe_steps(
                    solve, aim.tip, aim.seed, args.open, args.close, args.grasp_z, args.above
                )
                bad = jaw_problem(axes, steps[1].joints, aim)
                if bad:
                    raise ValueError(bad)
                spot = aim.tip
            else:
                # --tip-fix: 실제 손끝이 목표에 닿도록 어긋남을 미리 빼서 보낸다 (motion.TipFix)
                tx, ty = (a.x, a.y) if fix is None else fix.command(a.x, a.y)
                if fix is not None:
                    print(f"  위치별 보정: 손끝을 ({tx:.1f}, {ty:.1f}) 로 보냅니다")
                t = Spot(tx, ty, a.yaw - IK_YAW_OFFSET_DEG)
                roll = getattr(args, "roll", None)
                seed = list(cur[:5])
                if roll is not None:  # 그 손목 각도 쪽 해를 고르게 (12/16 손목 각도별 재기)
                    seed[4] = float(roll)
                steps, up = probe_steps(solve, t, seed, args.close, args.grasp_z, args.above)
                ups = [up]
                spot = t
            planned_down = steps[1].joints
            if comp is not None:
                steps = sag_steps(solve, spot, steps, args.grasp_z, args.above)
                ups = [replace(s, sag="apply") for s in ups]
            roll = getattr(args, "roll", None)
            if roll is not None:  # 보낼 걸음 전부 (처짐 측정 자세 포함, Codex F5)
                bad = roll_problem(roll, [st.joints for st in [*steps, *ups]])
                if bad:
                    raise ValueError(bad)
        except ValueError as e:
            if getattr(args, "sweep", False):  # 여러 각도를 차례로 — 이 각도만 건너뛴다
                print(f"출발 안 함 (이 각도 건너뜀): {e}")
                return None
            sys.exit(f"출발 안 함: {e}")
        p = tip(planned_down)
        print(f"  명령대로 가면 손끝 ({p[0]:.1f}, {p[1]:.1f}, 높이 {p[2]:.1f})")
        if sag_on:
            g = tip(shoulder.intended(planned_down))
            print(f"  가려던 손끝 ({g[0]:.1f}, {g[1]:.1f}, 높이 {g[2]:.1f})")
        if grasp:
            ask = (
                f"조각 가운데를 ({a.x:.0f}, {a.y:.0f}) 에 정확히 맞춰 놓고 Enter"
                " — 벌린 채 내려가 쥐고 멈춥니다 (q = 끝): "
            )
        else:
            ask = f"집게를 닫은 채 ({a.x:.0f}, {a.y:.0f}) 로 내려갑니다. 조각은 치우고 Enter (q = 끝): "
        if not confirm(ask):
            return False
        arm.release_stop()
        r = execute(
            arm,
            Plan(steps),
            args.speed,
            args.close,
            args.open,
            danger,
            guard=step_guard(tip, area),
            squeeze_pct=args.squeeze,
            sag=comp,
        )
        print(f"결과: {r.status} · {r.at} · {r.message}")
        if r.status != "DONE":
            if sag_on:  # 멈춘 회차도 남긴다 (걸림 · 검사에 막힘)
                log_row(
                    log_path,
                    {
                        "kind": "sag_stopped",
                        "arm": args.arm,
                        "target": asdict(a),
                        "grasp_z": args.grasp_z,
                        "sag_comp": comp_on,
                        "cmd": list(planned_down),
                        "arrived": arm.read_joints(),
                        "sag": None if comp is None else comp.log,
                        "offset_deg": None if comp is None else comp.offset_deg,
                        "result": asdict(r),
                    },
                )
            print(STOPPED_NOTE)
            return False
        time.sleep(1.0)  # 흔들림이 멎고 나서 읽기
        now = arm.read_joints()
        q = None if now is None else tip(now)
        if q is not None:
            print(f"  도착한 관절로 계산한 손끝 ({q[0]:.1f}, {q[1]:.1f}, 높이 {q[2]:.1f})")
        left = None
        if shoulder is not None and now is not None:
            goal = shoulder.intended(planned_down)[LIFT]
            left = round(float(now[LIFT]) - goal, 2)
            print(f"  어깨: 가려던 {goal:.1f}° · 도착 {now[LIFT]:.1f}° (차이 {left:+.1f}°)")
        # 입력 · 올라가기 확인을 기다리는 동안에도 모터를 보고, 오래 걸리면 집게를 지금 자리에 멈춘다
        with HoldWatch(arm, danger) as watch:
            if grasp:
                print(
                    f"  쥔 채 멈췄습니다. {HOLD_LIMIT_S:.0f}초가 지나면 집게를 지금 자리에 멈춥니다"
                    " (조각은 그대로)."
                )
                mx = ask_float("집은 칸 가운데 매트 x (칸 밑면 모서리 + 12.5, 모르면 Enter): ")
                my = ask_float("집은 칸 가운데 매트 y (모르면 Enter): ")
                fx = ask_float("손가락 폭의 가운데 매트 x (조각 면에 닿은 곳, 모르면 Enter): ")
                fy = ask_float("손가락 폭의 가운데 매트 y (모르면 Enter): ")
            else:
                mx = ask_float("손끝(닫힌 두 손가락 끝) 바로 아래 매트 x (mm, 모르면 Enter): ")
                my = ask_float("매트 y (mm, 모르면 Enter): ")
                mz = ask_float("매트에서 손끝까지 높이 (mm, 모르면 Enter): ")
                fx = fy = None
            go = confirm(
                "Enter 를 누르면 "
                + ("집게를 열고 " if grasp else "")
                + "A 위로 올라갑니다 (q = 그 자리에 두고 끝): "
            )
        if not go or watch.hit_danger:
            arm.stop()  # 기록이 실패해도 멈춤은 먼저 보낸다
        # 감시 일꾼이 끝난 뒤에 기록한다 (일꾼도 무시한 온도 값을 기록하므로 동시에 쓰지 않게)
        log_row(
            log_path,
            {
                "kind": "grasp_probe" if grasp else "probe",
                "arm": args.arm,
                "target": asdict(a),
                "grasp_z": args.grasp_z,
                "down_bias": bias,
                "tip_target": None if aim is None else asdict(aim.tip),
                "tip_fix": fix is not None,
                "sent_xy": [round(spot.x, 2), round(spot.y, 2)],  # 손끝을 보낸 자리 (tip_fit.py)
                "roll_asked": getattr(args, "roll", None),
                "grasp_shift": list(args.grasp_shift),
                "mat_bias": list(args.mat_bias),
                "cmd": list(planned_down),
                "sag_comp": comp_on,
                "sent_cmd": None if comp is None else comp.command(planned_down),
                "sag": None if comp is None else comp.log,
                "lift_left_deg": left,
                "arrived": now,
                "fk_arrived": None if q is None else [round(float(v), 1) for v in q],
                "mat_read": [mx, my],
                "z_read": None if grasp else mz,
                "finger_read": [fx, fy] if grasp else None,
                "hold_stop": watch.reason or None,
            },
        )
        if watch.hit_danger:
            # 경고 전에 띄운 확인에 Enter 를 눌렀을 수 있으니 모터 이상으로 멈췄으면 올라가지 않는다
            print(f"모터 이상({watch.reason})으로 멈췄습니다. 올라가지 않고 끝냅니다.")
            print(STOPPED_NOTE)
            return False
        if not go:
            print("올라가지 않고 끝냅니다.")
            print(STOPPED_NOTE)
            return False
        arm.release_stop()  # 시간 초과로 멈췄어도 사람이 Enter 로 확인했으니 다시 움직인다
        r = execute(
            arm,
            Plan(ups),
            args.speed,
            args.close,
            args.open,
            danger,
            guard=step_guard(tip, area),
            sag=comp,
        )
        if r.status != "DONE":
            print(f"결과: {r.status} · {r.message}")
            print(STOPPED_NOTE)
            return False
    return True


VISION_MIN_IOU = 0.6  # 마스크와 맞춘 자세가 이만큼은 겹쳐야 집기 후보 (시험값)
# 다른 조각 그림자와 이만큼은 떨어져야 집기 후보 — Skill 은 이웃 조각을 나르는 높이에만 쓰고
# 벌린 집게가 이웃에 닿는지는 보지 않는다 (Codex R10, 시험값)
NEIGHBOR_GAP_MM = 30.0


def pick_seen(args):
    """--vision: 위 카메라 (또는 --image) 로 조각을 찾고 사람이 하나 고른다.

    → (고른 조각, 나머지 조각들, 기록할 정보). q 면 None. 로봇은 아직 연결하지 않는다.
    """
    from spikes import vision_pieces as vp

    try:
        pieces, info, out = vp.look(
            args.image, args.confidence, not args.no_height_fix, camera=args.top_camera
        )
    except (FileNotFoundError, RuntimeError, ValueError) as e:
        sys.exit(f"못 봄: {e}")
    vp.print_pieces(pieces, info, out)

    def why_not(p) -> str | None:
        if p.fit.iou < VISION_MIN_IOU:
            return f"겹침 {p.fit.iou:.2f} < {VISION_MIN_IOU}"
        if p.rivals:  # 위에서 본 그림자가 같은 자세 → 잡는 칸을 모름 (Codex R10)
            return f"위에서는 자세 · 방향을 못 가림 (자세 {list(p.rivals)}, 조각을 눕혀 놓으세요)"
        near = [
            q.idx for q in pieces if q.idx != p.idx and vp.footprint_gap(p, q) < NEIGHBOR_GAP_MM
        ]
        if near:
            return f"조각 {near} 와 {NEIGHBOR_GAP_MM:.0f}mm 안 (벌린 집게가 닿을 수 있음)"
        return None

    ok = []
    for p in pieces:
        if args.piece and p.cls != args.piece:
            continue
        why = why_not(p)
        if why:
            print(f"  [{p.idx}] 못 집음: {why}")
        else:
            ok.append(p)
    if not ok:
        sys.exit("집을 후보가 없습니다" + (f" ({args.piece})" if args.piece else ""))
    print("  위치 오차는 4~9mm 쯤입니다 (12/03 기록) — 계획을 보고 확인한 뒤에만 움직입니다")
    by_idx = {p.idx: p for p in ok}
    while True:
        ans = input(f"집을 조각 번호 {sorted(by_idx)} (q = 끝): ").strip().lower()
        if ans in ("q", "ㅂ"):
            return None
        if ans.isdigit() and int(ans) in by_idx:
            break
    seen = by_idx[int(ans)]
    others = [p for p in pieces if p.idx != seen.idx]
    f = seen.fit
    log = {
        "image": str(args.image) if args.image else "camera",
        "shown": str(out) if out else None,
        "marker_err_mm": [
            info.get("err_mean_mm"),
            info.get("err_max_mm"),
            info.get("used"),
        ],
        "idx": seen.idx,
        "score": round(seen.score, 3),
        "posture": f.posture,
        "cells": [list(c) for c in f.cells],
        "iou": round(f.iou, 3),
        "area_ratio": round(f.area_ratio, 3),
        "others": [[p.cls, *(round(v, 1) for v in p.fit.pose_mm[:2])] for p in others],
    }
    return seen, others, log


def run_to_slot(args) -> None:
    """--to-slot: 조각을 --from 에서 수직으로 집어 가르친 자세로 전달 칸에 놓는다.

    계획 · 실행은 HandOverSkill 그대로 (choose 로 보여 주고, 확인하면 execute).
    """
    from app.core.types import ObjectInfo, PlanStep, RobotState, SafetyState, Slot, WorldState
    from app.hw.mock_robot import MockJointArm
    from app.skills import grasp
    from app.skills import pick_place as pk
    from spikes.try_handover import DEFAULT_STANDBY, SLOT_BOX, TRY_AREA

    base = DEFAULT_SETUPS.get(args.arm)
    seen, others, vlog = None, [], None
    if args.vision:  # 카메라가 본 조각 (종류 · 가운데 · 방향 · 자세 칸)
        got = pick_seen(args)
        if got is None:
            return
        seen, others, vlog = got
        args.piece = seen.cls
    cells = grasp.SHAPES.get(args.piece)
    if cells is None:
        sys.exit(f"--piece 는 {', '.join(sorted(grasp.SHAPES))} 중 하나")
    box = SLOT_BOX.get(args.to_slot)
    if box is None:
        sys.exit(f"--to-slot 은 {', '.join(SLOT_BOX)} 중 하나")
    area = CHECKED_AREA.get(args.arm) or TRY_AREA.get(args.arm)
    if seen is not None:
        x, y, _ = seen.fit.pose_mm
        yaw = seen.fit.yaw_deg
    else:
        x, y, yaw = args.a
    if area is None or not inside(area, x, y):
        where = "본 조각" if seen is not None else "--from"
        sys.exit(f"{where} ({x:.0f}, {y:.0f}) 가 {args.arm} 범위 {area} 밖입니다")
    setup = pk.ArmSetup(
        args.open,
        args.close,
        area,
        speed_pct=args.speed,
        squeeze_pct=args.squeeze,
        above_mm=args.above,
        grasp_shift=tuple(args.grasp_shift),
        mat_bias=tuple(args.mat_bias),
        tip_fix=getattr(args, "fix", None),
        # 잡는 높이 제한은 Skill 기본값 그대로 (앱과 같음). 팔 2 도 12/09 부터 확인 범위 안이면 낮게.
        min_grasp_z=None if args.allow_outside else (base.min_grasp_z if base else 30.0),
        grasp_lower_mm=args.grasp_lower,
    )
    (x0, x1), (y0, y1) = box
    slot = Slot(
        args.to_slot, "handover", ((x0 + x1) / 2, (y0 + y1) / 2, 0.0), (x1 - x0, y1 - y0), None
    )
    if seen is not None:
        obj = seen.to_object("piece")
        rest = [p.to_object(f"v{p.idx}") for p in others]  # 나르는 높이용 (장애물)
        seen_cells = {"piece": seen.fit.cells, **{f"v{p.idx}": p.fit.cells for p in others}}

        def posture(o):  # 비전이 맞춘 자세의 칸
            return seen_cells.get(o.id)
    else:
        obj = ObjectInfo("piece", args.piece, 1.0, (x, y, 12.5 * pk._layers(cells)), yaw, None)
        rest = []
        posture = pk.canonical_posture
    step = PlanStep("hand_over", "piece", None)

    def world() -> WorldState:
        return WorldState(
            "to_slot",
            time.time(),
            [obj, *rest],
            {slot.id: slot},
            {args.arm: RobotState("IDLE", True, None)},
            [],
            SafetyState(False, False),
            True,
        )

    def make(arm, danger) -> pk.HandOverSkill:
        return pk.HandOverSkill(
            {args.arm: arm},
            {args.arm: setup},
            None,
            danger=lambda _a: danger,
            posture=posture,
            allow_unverified=True,
            handover_poses=pk.load_handover_poses(),
        )

    def key(c) -> tuple:  # 사람이 확인한 계획과 같은지 비교할 값
        steps = tuple((st.name, tuple(round(v, 1) for v in st.joints)) for st in c.plan.steps)
        return (tuple(c.grasp.cells), round(c.grasp.yaw_deg, 1), c.dest.id, steps)

    def show(sk) -> tuple | None:
        print("  계산 중…")
        c, why = sk.choose(step, world(), obj)
        if c is None:
            print(f"  못 놓음 ({why['code']}):")
            for r in why["reasons"][:12]:
                print(f"    - {r}")
            return None
        print(f"  잡는 칸 {list(c.grasp.cells)} · 집게 방향 {c.grasp.yaw_deg:.0f}° → {c.dest.id}")
        for st in c.plan.steps:
            t = tip_mat(args.arm, st.joints[:5])
            print(
                f"    {st.name:24s} {[round(v, 1) for v in st.joints]}"
                f" · 손끝 ({t[0]:.0f}, {t[1]:.0f}, {t[2]:.0f})"
            )
        print("  " + " · ".join(c.plan.notes))
        return key(c)

    def run_confirmed(sk, shown):
        """execute 는 다시 choose 한다 → 사람이 확인한 계획과 다르면 움직이지 않고 끝 (R9)."""
        real = sk.choose

        def same_as_shown(*a, **k):
            c, why = real(*a, **k)
            if c is not None and key(c) != shown:
                return None, {
                    "code": "STATE_INVALID",
                    "reasons": ["확인한 계획과 달라졌습니다 — 움직이지 않음, 다시 실행하세요"],
                }
            return c, why

        sk.choose = same_as_shown
        try:
            return sk.execute(step, world())
        finally:
            del sk.choose

    if args.plan_only:  # 대기 자세에 있는 것으로 보고 계산만
        # 접힌 자세에서 실행하면 앱 대기 자세로 먼저 옮기므로 (leave_fold) 그 자세에서 계산한다
        try:
            q = standby_start(args.arm)
        except ValueError as e:
            sys.exit(f"접힌 자세 → 앱 대기 자세를 계산할 수 없습니다: {e}")
        if q is not None:
            print(f"  출발: 앱 대기 자세 {list(app_standby(args.arm)[0])} (접힌 자세에서 옮긴 뒤)")
        else:
            q = mat_solver(args.arm)(*DEFAULT_STANDBY[args.arm], 0.0, None, False)
        if q is None:
            sys.exit("대기 자세를 풀 수 없습니다")
        fake = MockJointArm([*(float(v) for v in q[:5]), args.open])
        if show(make(fake, lambda: "")) is None:
            sys.exit(1)
        return

    arm = connect(args.arm)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"{datetime.now():%Y%m%d_%H%M%S}_{args.arm}_to_slot.jsonl"
    danger = danger_check(
        arm,
        on_ignore=lambda msg: log_row(
            log_path, {"kind": "ignored", "arm": args.arm, "reading": msg}
        ),
    )
    sk = make(arm, danger)
    base = {"arm": args.arm, "piece": args.piece, "from": [x, y, yaw], "slot": args.to_slot}
    if vlog is not None:
        base["vision"] = vlog
    put = (
        "카메라로 본 뒤 조각을 건드리지 않았으면 Enter (q = 끝): "
        if seen is not None
        else f"조각 가운데를 ({x:.0f}, {y:.0f}) 에 방향 {yaw:.0f}° 로 놓고 Enter (q = 끝): "
    )
    try:
        for rep in range(1, args.reps + 1):
            print(
                f"\n=== {rep}/{args.reps}: {args.piece} ({x:.0f}, {y:.0f}, {yaw:.0f}°) → {args.to_slot}"
            )
            if not confirm(put):
                return
            # 이 도구는 카메라 없이 칸이 비었다고 보고 계획한다 → 매번 사람이 확인 (Codex R9)
            if not confirm(
                f"전달 칸 {args.to_slot} 이 비었고 칸 · 팔 둘레에 손이 없으면 Enter (q = 끝): "
            ):
                return
            if not leave_fold(arm, args.arm):  # 접힌 자세면 앱 대기 자세로 먼저 (12/09)
                return
            while True:
                shown = show(sk)
                if shown is None:
                    return
                if not confirm("이대로 출발하려면 Enter (q = 끝): "):
                    return
                c_now, _ = sk.choose(step, world(), obj)  # 기다리는 동안 팔이 움직였을 수 있음
                if c_now is not None and key(c_now) == shown:
                    break
                print("  확인한 뒤 계획이 바뀌었습니다 (팔이 움직였나요?) — 다시 보여 줍니다")
            arm.release_stop()
            r = run_confirmed(sk, shown)  # 지금 자세에서 다시 계산하고 같은 검사로 실행
            obs = r.observations
            print(
                f"결과: {r.status} {r.failure_code or ''} · {obs.get('run_at', obs.get('stage', ''))}"
                f" · {obs.get('run_message', '')}"
            )
            log_row(
                log_path,
                {
                    **base,
                    "rep": rep,
                    "kind": "result",
                    "result": r.status,
                    "code": r.failure_code,
                    "obs": obs,
                },
            )
            if r.status != "SUCCESS":
                print(STOPPED_NOTE)
            ok = input("칸 안에 잘 놓였나? (y/n): ").strip().lower() in ("y", "ㅛ")
            note = input("메모 (조각이 굴렀는지 · 매트에 닿았는지 등, Enter 건너뛰기): ").strip()
            log_row(log_path, {**base, "rep": rep, "kind": "note", "success": ok, "note": note})
            if r.status != "SUCCESS":
                break
    except (KeyboardInterrupt, EOFError):
        arm.stop()
        print("\n중단 — 멈춤 명령을 보냈습니다.")
        print(STOPPED_NOTE)
    finally:
        arm.close()
        if log_path.exists():
            print(f"기록: {log_path}")


def place_error(dx: float | None, dy: float | None) -> float | None:
    """x · y 어긋남 → 거리 (mm). 하나라도 모르면 None (모르는 축을 0 으로 치면 오차가 작게 남는다)."""
    if dx is None or dy is None:
        return None
    return round(math.hypot(dx, dy), 1)


def log_row(path: Path, row: dict) -> None:
    row = {"time": f"{datetime.now():%Y-%m-%d %H:%M:%S}", **row}
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def app_standby(arm_id: str):
    """앱 대기 자세 (config/hanbang_v2.yaml standby · wrist_roll) → (손끝 mm, 손목 돌림). 없으면 (None, None)."""
    from app.core import config_v2

    cfg = config_v2.load()
    return cfg.standby_mm(arm_id), cfg.roll_deg(arm_id)


def leave_fold(arm, arm_id: str) -> bool:
    """접힌 자세면 앱 대기 자세로 먼저 옮긴다 (12/09). 계속해도 되면 True.

    접힌 자세는 확인 범위 밖이라 Skill 이 거기서 출발하지 않는다. 그런데 위 카메라는 팔을 접어야
    마커를 다 본다 → 카메라로 본 뒤, 앱의 [대기 자세로] 와 같은 코드 (standby.go_standby) 로 옮긴다.
    길 · 높이 · 범위 검사는 그 코드 그대로이고, 매트 위 물체 높이는 세운 조각으로 본다.
    """
    from app.skills import pick_place as pk
    from app.skills import standby as sb

    q = arm.read_joints()
    if q is None:
        print(f"  관절 읽기 실패: {arm.error}")
        return False
    if not sb.folded(pk.real_kinematics(arm_id).tip, q, arm_id):
        return True
    goal, roll = app_standby(arm_id)
    if goal is None:
        print(f"  팔이 접힌 자세인데 config standby.{arm_id} 가 없어 출발하지 않습니다")
        return False
    top = sb.STANDING_TOP_MM
    why = sb.dry_run("standby", arm, arm_id, goal, obstacle_top_mm=top, roll=roll)
    if why:
        print(f"  출발 안 함: {why}")
        return False
    where = ", ".join(f"{v:.0f}" for v in goal)
    if not confirm(
        f"팔이 접힌 자세입니다 — 앱 대기 자세 ({where}) 로 저속으로 먼저 옮깁니다. "
        "팔 둘레를 비우고 Enter (q = 끝): "
    ):
        return False
    arm.release_stop()
    r = sb.go_standby(arm, arm_id, goal, obstacle_top_mm=top, roll=roll)
    got = r.observations.get("arrived_mm")
    print(f"  대기 자세로: {r.status} {r.failure_code or ''} · 도착 손끝 {got}")
    if r.status != "SUCCESS":
        print(f"  {r.observations.get('reason', r.observations.get('run_message', ''))}")
        print(STOPPED_NOTE)
        return False
    return True


def standby_start(arm_id: str):
    """--plan-only 의 출발 관절 6개: 접힌 자세 → 앱 대기 자세 계획의 끝 (실행 때 leave_fold 와 같은 곳).

    앱 대기 자세나 접힌 자세가 설정에 없으면 None (예전처럼 도구 기본 대기 자세로 본다).
    """
    from app.core import config_v2
    from app.skills import pick_place as pk
    from app.skills import standby as sb

    cfg = config_v2.load()
    goal, roll = app_standby(arm_id)
    fold = cfg.fold_joints(arm_id)
    if goal is None or fold is None:
        return None
    k = pk.real_kinematics(arm_id)
    seed = [0.0, 0.0, 0.0, 90.0, 0.0, 0.0]
    start = [*sb.fold_target(k.tip, seed, fold, k.limits, roll), 0.0]
    plan = sb.plan_standby(
        k.tip,
        start,
        goal,
        CHECKED_AREA.get(arm_id),
        k.limits,
        env=sb.envelope(arm_id),
        obstacle_top_mm=sb.STANDING_TOP_MM,
        arm_id=arm_id,
        roll=roll,
    )
    return [float(v) for v in plan.steps[-1].joints[:5]]


def confirm(text: str) -> bool:
    """빈 Enter 만 출발, q 는 끝. 그 밖의 입력은 다시 묻는다."""
    while True:
        s = input(text)
        if s == "":  # 공백만 친 것도 출발로 보지 않는다
            return True
        if s.strip().lower() == "q":
            return False
        print("  Enter (출발) 또는 q (끝) 만 받습니다.")


def ask_float(text: str) -> float | None:
    s = input(text).strip()
    try:
        return float(s)
    except ValueError:
        return None


def corner_of(s: Spot, corner: tuple[float, float]) -> tuple[float, float]:
    """잡는 칸 가운데 s 에서 corner 만큼 옮긴 점 (화면 표시 · 실측 입력 기준점)."""
    return s.x + corner[0], s.y + corner[1]


def fmt_mm(v: float) -> str:
    """353.75 → '353.75', 340.0 → '340' (사람이 매트 눈금과 바로 맞춰 보게)."""
    return f"{v:.2f}".rstrip("0").rstrip(".")


def ask_corner_error(target: tuple[float, float]) -> tuple[float | None, float | None]:
    """목표 모서리를 보여 주고 (놓인 모서리 − 목표) 를 바로 받는다. 모르면 None.

    12/09: 실측 좌표를 받게 했더니 사람이 차이를 넣어서, 차이를 받는 쪽으로 바꿨다.
    """
    tx, ty = target
    dx = ask_float(
        f"모서리 차이 x = 놓인 모서리 − 목표 {fmt_mm(tx)} (+ 오른쪽 · − 왼쪽, 모르면 Enter): "
    )
    dy = ask_float(
        f"모서리 차이 y = 놓인 모서리 − 목표 {fmt_mm(ty)} (+ 로봇 쪽 · − 사용자 쪽, 모르면 Enter): "
    )
    return dx, dy


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="IK 로 A → B 집어 옮기기 반복 시험 (#4)")
    ap.add_argument("--arm", default="follower_1")
    ap.add_argument("--from", dest="a", type=float, nargs=3, metavar=("X", "Y", "YAW"))
    ap.add_argument("--to", dest="b", type=float, nargs=3, metavar=("X", "Y", "YAW"))
    ap.add_argument("--to-slot", help="전달 칸 모드: H1 · H2 (가르친 자세로 놓음, --piece 필요)")
    ap.add_argument("--piece", help="전달 칸 모드의 조각 종류 (soma_l 등, 기본 자세로 놓음)")
    ap.add_argument(
        "--vision",
        action="store_true",
        help="전달 칸 모드: --from 대신 위 카메라로 조각 위치 · 방향 · 자세를 봄 (1회)",
    )
    ap.add_argument("--image", type=Path, help="--vision 에 카메라 대신 쓸 사진")
    ap.add_argument(
        "--top-camera", help="--vision 위 카메라 hp60c:<번호> (기본 config cameras.top)"
    )
    ap.add_argument("--confidence", type=float, default=0.5, help="--vision 분할 점수 기준")
    ap.add_argument("--no-height-fix", action="store_true", help="--vision 높이 보정 빼기")
    ap.add_argument("--open", type=float, required=True, help="집게 연 값 (%%)")
    ap.add_argument("--close", type=float, required=True, help="조각 없이 닫은 값 (%%)")
    ap.add_argument(
        "--squeeze",
        type=float,
        default=SQUEEZE_PCT,
        help="쥔 뒤 쥔 위치에서 더 닫으라고 명령할 양 (%%). 크면 세게 쥐고 모터가 뜨거워짐",
    )
    ap.add_argument(
        "--grasp-z", type=float, default=None, help=f"잡는 손끝 높이 (기본 {GRASP_Z_MM})"
    )
    ap.add_argument(
        "--place-z",
        type=float,
        default=None,
        help=f"놓는 손끝 높이 (mm, 기본 잡는 높이 + {PLACE_LIFT_MM:.0f})",
    )
    ap.add_argument("--above", type=float, default=ABOVE_MM)
    ap.add_argument("--speed", type=float, default=SPEED_PCT)
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument(
        "--corner",
        type=float,
        nargs=2,
        default=None,
        metavar=("DX", "DY"),
        help="반복 모드 화면만: 놓을 자리 · 오차를 잡는 칸 가운데 대신 기준 모서리 '가운데 + (DX, DY)' 로 "
        "보이고 그 점의 실측 좌표를 받음 (예: -12.5 -12.5 = 왼쪽 아래 모서리). 팔 동작은 같음",
    )
    ap.add_argument("--allow-outside", action="store_true", help="확인 안 한 범위도 허용")
    ap.add_argument("--plan-only", action="store_true", help="팔 없이 계산만")
    ap.add_argument(
        "--no-down-bias",
        action="store_true",
        help="내려갈 때 팔꿈치 명령 보정(-2.3°)을 넣지 않음",
    )
    ap.add_argument(
        "--grasp-shift",
        type=float,
        nargs=2,
        default=None,
        metavar=("DX", "DY"),
        help="쥐는 점 − 손끝 목표 중 집게 축 부분 (집게 x · y 축 mm). 0 0 이면 보정 없음."
        " 안 주면 그 팔의 Skill 기본값 (pick_place.DEFAULT_SETUPS)",
    )
    ap.add_argument(
        "--mat-bias",
        type=float,
        nargs=2,
        default=None,
        metavar=("DX", "DY"),
        help="쥐는 점 − 손끝 목표 중 매트 부분 (매트 x · y mm). 0 0 이면 보정 없음."
        " 안 주면 그 팔의 Skill 기본값 (pick_place.DEFAULT_SETUPS)",
    )
    ap.add_argument(
        "--grasp-lower",
        type=float,
        default=None,
        metavar="MM",
        help="전달 칸 모드: 잡는 높이를 조각 칸 가운데보다 이만큼 낮춤"
        f" (0~{GRASP_LOWER_MAX_MM}mm). 안 주면 그 팔의 Skill 기본값",
    )
    ap.add_argument(
        "--probe-grasp",
        action="store_true",
        help="조각 쥐어 보기: 조각을 --from 에 놓고 벌린 채 내려가 쥐고 멈춤 → 밀린 조각 가운데 입력",
    )
    ap.add_argument(
        "--probe",
        action="store_true",
        help="잡는 점 재기: 조각 없이 A 로 내려가 멈춤 → 손끝 눈금 입력 (보정 있음 · 없음 둘 다)",
    )
    ap.add_argument(
        "--sag-comp",
        action="store_true",
        help="팔 2 처짐 보정: 읽은 어깨 각도로 다시 명령 (--probe · --probe-grasp 에서만)",
    )
    ap.add_argument(
        "--sweep",
        action="store_true",
        help="--probe-grasp 만: 같은 자리를 닫는 방향 0 · 90 · 180 · -90° 와 손목 해마다 차례로 쥐어 봄"
        " (V 조각 놓을 자리를 회차마다 보여 줌, --from 의 방향은 안 씀)",
    )
    ap.add_argument(
        "--roll",
        type=float,
        default=None,
        metavar="DEG",
        help="--probe · --probe-grasp: 손목 돌림 (관절 5) 이 이 각도 쪽인 해로 내려간다. 풀린 각도가"
        f" {ROLL_TOL_DEG:.0f}° 넘게 다르면 출발하지 않음 (손목 각도별 손끝 어긋남 재기)",
    )
    ap.add_argument(
        "--tip-fix",
        action="store_true",
        help="위치별 손끝 보정 (motion.TIP_FIX, 12/14 점 찍기) 을 켬. 재기: 손끝이 목표에 실제로"
        " 닿게 보냄. 옮기기 · 전달 칸: Skill 과 같은 계산 (확인 범위 가운데의 어긋남은 mat_bias 몫)",
    )
    args = ap.parse_args(argv)
    args.fix = None
    if args.tip_fix:
        if args.arm not in TIP_FIX:
            sys.exit(f"{args.arm} 위치별 보정 값이 motion.TIP_FIX 에 없습니다")
        if args.sag_comp:  # 보정은 처짐 보정 없이 잰 값으로 맞췄다
            sys.exit("--tip-fix 는 --sag-comp 와 같이 쓰지 않습니다")
        args.fix = TIP_FIX[args.arm]
    # 보정을 안 주면: 전달 칸 모드는 그 팔의 Skill 기본값 (앱과 같은 값, 팔마다 다름),
    # 재기 · 칸 사이 옮기기는 예전 도구 기본값 그대로 (그 모드의 명령 · 기록이 같은 뜻이게, Codex 12/09)
    base = DEFAULT_SETUPS.get(args.arm) if args.to_slot else None
    if args.grasp_shift is None:
        args.grasp_shift = list(base.grasp_shift if base else GRASP_SHIFT_MM)
    if args.mat_bias is None:
        args.mat_bias = list(base.mat_bias if base else MAT_BIAS_MM)
    # 전달 칸 모드는 앱 (Skill 기본값) 과 같게: --tip-fix 를 안 줘도 앱의 위치별 보정을 쓴다
    # (Codex 12/14 F4). 재기 · 칸 사이 옮기기만 --tip-fix 로 켠다
    if args.fix is None and base is not None:
        args.fix = base.tip_fix
    if args.grasp_lower is not None and not args.to_slot:
        sys.exit("--grasp-lower 는 --to-slot 에서만 씁니다 (칸 사이 옮기기는 --grasp-z)")
    if args.grasp_lower is None:
        args.grasp_lower = base.grasp_lower_mm if base else 0.0
    if not (math.isfinite(args.grasp_lower) and 0 <= args.grasp_lower <= GRASP_LOWER_MAX_MM):
        sys.exit(f"--grasp-lower 는 0~{GRASP_LOWER_MAX_MM}mm 이어야 합니다")
    # 준 옵션인지는 None 으로 본다 (축약형 --grasp 도 같음, --to-slot 거부용)
    heights_given = args.grasp_z is not None or args.place_z is not None
    if args.grasp_z is None:
        args.grasp_z = GRASP_Z_MM
    if args.place_z is None:
        args.place_z = args.grasp_z + PLACE_LIFT_MM
    if not 1 <= args.speed <= SPEED_MAX:
        sys.exit(f"속도는 1~{SPEED_MAX:.0f}%")
    if args.arm not in ik.CALIB_MAT:
        sys.exit(f"{args.arm} 보정값이 ik.py CALIB_MAT 에 없습니다")
    if not (math.isfinite(args.squeeze) and 0 <= args.squeeze <= SQUEEZE_MAX_PCT):
        sys.exit(f"--squeeze 는 0~{SQUEEZE_MAX_PCT:.0f} 이어야 합니다 (음수면 쥔 뒤 집게가 열림)")
    args.probe = args.probe or args.probe_grasp
    if args.sweep and (not args.probe_grasp or args.roll is not None):
        sys.exit("--sweep 은 --probe-grasp 에서만, --roll 없이 씁니다")
    if args.roll is not None and not args.probe:
        sys.exit("--roll 은 --probe · --probe-grasp 에서만 씁니다")
    if args.roll is not None and not (QMIN[4] <= args.roll <= QMAX[4]):  # nan 도 (Codex F4)
        sys.exit(f"--roll 은 {QMIN[4]:.0f} ~ {QMAX[4]:.0f}° 안 숫자")
    # 재기는 놓지 않으니 놓는 높이는 보지 않는다
    bad = gripper_problem(args.open, args.close) or height_problem(
        args.grasp_z, args.above, None if args.probe else args.place_z
    )
    if bad:
        sys.exit(bad)
    if args.sag_comp:
        if not args.probe:
            sys.exit("--sag-comp 는 --probe · --probe-grasp 에서만 씁니다")
        if args.arm not in SAG_ARMS:
            sys.exit(f"--sag-comp 는 {', '.join(SAG_ARMS)} 에만 씁니다")
        if args.grasp_z < MIN_GRASP_Z_MM:
            sys.exit(f"--sag-comp 는 --grasp-z {MIN_GRASP_Z_MM:.0f} 이상에서 씁니다")
    if args.plan_only and args.probe:
        sys.exit(
            "--plan-only 는 --probe · --probe-grasp 와 같이 쓸 수 없습니다 (재기는 팔이 움직임)"
        )
    if (args.vision or args.image is not None) and not args.to_slot:
        sys.exit("--vision · --image 는 --to-slot 에서만 씁니다")
    if args.image is not None and not args.vision:
        sys.exit("--image 는 --vision 과 같이 씁니다")
    if args.image is not None and not args.plan_only:  # 옛 사진으로 움직이지 않게 (Codex R10)
        sys.exit(
            "--image (저장한 사진) 는 --plan-only 로만 씁니다 — 움직일 때는 지금 카메라로 봅니다"
        )
    if args.to_slot:
        if args.b is not None or args.probe:
            sys.exit("--to-slot 은 --to · --probe 와 같이 쓸 수 없습니다")
        if args.vision:
            if args.a is not None:
                sys.exit("--vision 은 --from 대신 카메라로 봅니다 (둘 다 줄 수 없음)")
            if args.reps != 1:
                sys.exit("--vision 은 한 번만 합니다 (놓은 뒤 다시 봐야 함)")
        elif args.a is None or not args.piece:
            sys.exit("--to-slot 에는 --from 과 --piece 가 필요합니다 (또는 --vision)")
        # 잡는 높이는 조각 모양, 놓는 자세는 가르친 자세, IK 는 Skill 기본값으로 정한다
        if args.no_down_bias or heights_given:
            sys.exit("--to-slot 은 --no-down-bias · --grasp-z · --place-z 를 쓰지 않습니다")
        # 전달 칸 모드는 Skill 기본값(앱과 같음)으로 계획한다. 칸별 값(slot_grips)에 묶인 팔은
        # 이 도구가 그 제한 없이 계획하므로, 확인 범위가 없는 팔과 함께 동의 없이는 연결하지 않는다.
        # 팔 2 는 12/09 부터 팔 1 처럼 확인 범위 안 아무 방향 (pick_place.DEFAULT_SETUPS).
        base = DEFAULT_SETUPS.get(args.arm)
        unchecked = args.arm not in CHECKED_AREA or base is None or base.slot_grips is not None
        if unchecked and not (args.allow_outside or args.plan_only):
            sys.exit(
                f"{args.arm} 는 이 도구로 아무 자리에서나 잡을 만큼 확인하지 않았습니다 — "
                "움직이려면 --allow-outside 를 붙이세요"
            )
        run_to_slot(args)
        return
    if args.b is None and not args.probe:
        sys.exit("--to 가 필요합니다 (--probe 일 때만 생략 가능)")
    if args.a is None:
        sys.exit("--from 이 필요합니다")
    a = Spot(*args.a)
    b = Spot(*args.b) if args.b is not None else a
    # 조각 가운데끼리 거리 (계획은 보정한 손끝 목표로 하므로 거기서 따로 본다)
    if args.b is not None and not args.probe and math.hypot(b.x - a.x, b.y - a.y) < MIN_AB_MM:
        sys.exit(f"A 와 B 조각 가운데가 {MIN_AB_MM:.0f}mm 보다 가깝습니다")
    areas = PROBE_AREA if args.probe else CHECKED_AREA  # 재기만 하면 더 넓은 범위
    for name, s in (("--from", a), ("--to", b)):
        if not in_area(args.arm, s, areas) and not args.allow_outside:
            sys.exit(
                f"{name} ({s.x:.0f}, {s.y:.0f}) 는 확인한 범위 밖입니다: {areas.get(args.arm)}"
            )
    min_z = LOW_Z_UNCHECKED_MM.get(args.arm)
    low_grasp = False  # 팔 2 쥐어 보기를 30mm 아래로 (12/16) — 확인 범위 안 · 처짐 보정 없이만
    if min_z is not None and args.probe_grasp and args.grasp_z < min_z:
        # 쥐어 보기는 조각 한 칸 가운데 (12.5mm) 까지 — 팔 2 는 Skill 이 이 높이로 집는다
        low_grasp = not args.allow_outside
        min_z = PROBE_GRASP_MIN_Z_MM
    if min_z is not None and args.grasp_z < min_z and not args.allow_outside:
        sys.exit(
            f"{args.arm} 는 매트 가까이를 아직 확인하지 않았습니다: --grasp-z {min_z:g} 이상"
            " (더 낮게는 --allow-outside)"
        )
    if low_grasp:
        if not in_area(args.arm, a, CHECKED_AREA):  # 재기 범위가 아니라 Skill 확인 범위 (Codex F2)
            sys.exit(
                f"--grasp-z {args.grasp_z:g} 쥐어 보기는 확인한 범위 안에서만:"
                f" {CHECKED_AREA.get(args.arm)}"
            )
        if args.sag_comp:  # 처짐 보정이 명령을 더 낮출 수 있다 (Codex F3)
            sys.exit("30mm 아래 쥐어 보기는 --sag-comp 와 같이 쓰지 않습니다")

    solve = mat_solver(args.arm, down_bias=not args.no_down_bias)
    tip = lambda q: tip_mat(args.arm, q)  # noqa: E731
    area = None if args.allow_outside else areas.get(args.arm)
    if low_grasp:  # 낮게 내려가는 길도 확인 범위 안 (Codex F2)
        area = CHECKED_AREA.get(args.arm)
    if args.sag_comp:  # 새 동작: --allow-outside 는 낮은 높이만 풀고 범위 검사는 남긴다
        if not in_area(args.arm, a, areas):
            sys.exit(f"--sag-comp 는 재기 범위 안에서만 씁니다: {areas.get(args.arm)}")
        area = areas.get(args.arm)
    axes = lambda q: grip_axes(args.arm, q)  # noqa: E731
    frame = lambda q: grip_frame(args.arm, q)  # noqa: E731

    def make_aims() -> dict[str, GraspAim]:
        # A 는 시작값 없이 푼다: 지금 팔 자세에 따라 손목 해(고정 손가락 쪽)가 바뀌지 않게 (12/04).
        # B 는 A 의 해에서 푼다: 옮기는 동안 조각이 180° 돌지 않게.
        print("  쥐는 점 계산 중…")
        try:
            ga = aim_grasp(
                solve, axes, a, args.above, None, args.grasp_shift, args.mat_bias, args.fix
            )
            gb = aim_grasp(
                solve, axes, b, args.above, ga.seed, args.grasp_shift, args.mat_bias, args.fix
            )
        except ValueError as e:
            sys.exit(f"출발 안 함: {e}")
        print(describe_aim("A", a, ga))
        print(describe_aim("B", b, gb))
        return {"a": ga, "b": gb}

    def plan_for(cur, src_key: str, dst_key: str, aims: dict[str, GraspAim]) -> Plan:
        """조각 자리 대신 손끝 목표로 계획하고, 고정 손가락 쪽이 바뀌지 않았는지 본다."""
        ga, gb = aims[src_key], aims[dst_key]
        plan = plan_pick_place(
            solve,
            tip,
            cur,
            ga.tip,
            gb.tip,
            args.open,
            args.close,
            args.grasp_z,
            args.above,
            area,
            place_z=args.place_z,
            seeds=(ga.seed, gb.seed),
        )
        bad = jaw_problem(axes, plan.steps[1].joints, ga) or jaw_problem(
            axes, plan.steps[5].joints, gb
        )
        if not bad:  # 옮기는 동안 조각이 돌면 안 된다 (손목 한계로 반대쪽 해만 남을 때, Codex F1)
            turned = turned_by(frame, plan.steps[1].joints, plan.steps[5].joints)
            if abs(turned) > TURN_TOL_DEG:
                bad = f"옮기는 동안 조각이 {turned:.0f}° 돕니다 (손목이 반대쪽 해로 풀림)"
        if bad:
            raise ValueError(bad)
        return plan

    if args.plan_only:
        start = None  # 지금 팔 자세를 모르니 출발 길은 검사하지 않음 (실제 실행 때 검사)
        aims = make_aims()
        for k, (p, q) in enumerate(((a, b), (b, a))):
            t = time.time()
            try:
                plan = plan_for(start, *(("a", "b") if k == 0 else ("b", "a")), aims)
            except ValueError as e:
                sys.exit(f"계산 실패: {e}")
            print(f"\n[{k + 1}] {p} → {q}  ({time.time() - t:.1f}초)")
            for st in plan.steps:
                print(f"  {st.name:14s} {[round(v, 1) for v in st.joints]}")
            print("  " + " · ".join(plan.notes))
            start = list(plan.steps[-1].joints)
        return

    arm = connect(args.arm)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"{datetime.now():%Y%m%d_%H%M%S}_{args.arm}.jsonl"
    danger = danger_check(
        arm,
        on_ignore=lambda msg: log_row(
            log_path, {"kind": "ignored", "arm": args.arm, "reading": msg}
        ),
    )
    if args.probe and args.sweep:
        try:
            todo = sweep_plan(args, a)
            print(f"\n손목 각도 {len(todo)}가지를 차례로 쥐어 봅니다: {[r for _, r in todo]}")
            for k, (yaw, roll) in enumerate(todo, 1):
                cells = v_cells(Spot(a.x, a.y, yaw))
                print(f"\n===== {k}/{len(todo)}: 손목 {roll:.0f}° · 닫는 방향 {yaw:.0f}°")
                print("  V 조각을 매트 눈금에 반듯하게, 칸 가운데가 아래 세 자리에 오게 놓으세요:")
                print(f"    집을 칸 ({cells[0][0]:.1f}, {cells[0][1]:.1f})"
                      f" · 붙은 칸 ({cells[1][0]:.1f}, {cells[1][1]:.1f})"
                      f" · 꺾인 칸 ({cells[2][0]:.1f}, {cells[2][1]:.1f})")  # fmt: skip
                args.roll = roll
                done = run_probe(arm, args, Spot(a.x, a.y, yaw), area, danger, tip, log_path)
                if done is False:
                    break
        except (KeyboardInterrupt, EOFError):
            arm.stop()
            print("\n중단 — 멈춤 명령을 보냈습니다.")
            print(STOPPED_NOTE)
        finally:
            arm.close()
            print(f"기록: {log_path}")
        return
    if args.probe:
        try:
            run_probe(arm, args, a, area, danger, tip, log_path)
        except (KeyboardInterrupt, EOFError):
            arm.stop()
            print("\n중단 — 멈춤 명령을 보냈습니다.")
            print(STOPPED_NOTE)
        finally:
            arm.close()
            print(f"기록: {log_path}")
        return
    try:
        cur0 = arm.read_joints()
        if cur0 is None:
            sys.exit(f"관절 읽기 실패: {arm.error}")
        aims = make_aims()
        for rep in range(1, args.reps + 1):
            src, dst = (a, b) if rep % 2 else (b, a)
            keys = ("a", "b") if rep % 2 else ("b", "a")
            if args.corner is None:
                print(
                    f"\n=== {rep}/{args.reps}: ({src.x:.0f}, {src.y:.0f}) → ({dst.x:.0f}, {dst.y:.0f})"
                )
                put_text = f"조각을 ({src.x:.0f}, {src.y:.0f}) 에 놓고 Enter (q = 끝): "
            else:
                (sx, sy), (tx, ty) = corner_of(src, args.corner), corner_of(dst, args.corner)
                print(
                    f"\n=== {rep}/{args.reps}: 기준 모서리 ({fmt_mm(sx)}, {fmt_mm(sy)})"
                    f" → ({fmt_mm(tx)}, {fmt_mm(ty)})"
                )
                put_text = (
                    f"기준 모서리를 ({fmt_mm(sx)}, {fmt_mm(sy)}) 에 맞춰 놓고 Enter (q = 끝): "
                )
            plan = None
            while plan is None:  # 기다리는 동안 팔이 움직였으면 다시 계산하고 다시 묻는다
                cur = arm.read_joints()
                if cur is None:
                    sys.exit(f"관절 읽기 실패: {arm.error}")
                print("  계산 중…")
                try:
                    plan = plan_for(cur, *keys, aims)
                except ValueError as e:
                    sys.exit(f"출발 안 함: {e}")
                print("  " + " · ".join(plan.notes))
                if not confirm(put_text):
                    return
                now = arm.read_joints()
                if now is None or moved(cur, now):
                    print("  계산한 뒤 팔 자세가 바뀌었습니다 — 다시 계산합니다.")
                    plan = None
            arm.release_stop()
            t_start = time.time()
            interrupted = False
            try:
                r = execute(
                    arm,
                    plan,
                    args.speed,
                    args.close,
                    args.open,
                    danger,
                    guard=step_guard(tip, area),
                    squeeze_pct=args.squeeze,
                )
            except KeyboardInterrupt:
                arm.stop()
                interrupted = True
                r = RunResult("ESTOP", "(Ctrl+C)", time.time() - t_start, "Ctrl+C")
            # 결과는 사람 입력을 받기 전에 먼저 남긴다 (중간에 끊겨도 시도 수가 빠지지 않게)
            base = {
                "rep": rep,
                "arm": args.arm,
                "from": asdict(src),
                "to": asdict(dst),
                "tip_from": asdict(aims[keys[0]].tip),
                "tip_to": asdict(aims[keys[1]].tip),
                "grasp_shift": list(args.grasp_shift),
                "mat_bias": list(args.mat_bias),
                "tip_fix": args.fix is not None,
                "place_z": args.place_z,
                "corner": None if args.corner is None else list(args.corner),
            }
            log_row(
                log_path,
                {
                    **base,
                    "kind": "result",
                    "speed": args.speed,
                    "squeeze": args.squeeze,
                    "result": asdict(r),
                },
            )
            print(f"결과: {r.status} · {r.at} · {r.seconds:.1f}초 {r.message}")
            if interrupted or r.status != "DONE":
                print(STOPPED_NOTE)
                if interrupted:
                    break
            ok = input("성공? (y/n): ").strip().lower() == "y"
            if args.corner is None:
                dx = ask_float("놓은 칸 가운데 − 목표, x 몇 mm (+ 오른쪽 · − 왼쪽, 모르면 Enter): ")
                dy = ask_float(
                    "놓은 칸 가운데 − 목표, y 몇 mm (+ 로봇 쪽 · − 사용자 쪽, 모르면 Enter): "
                )
            else:
                dx, dy = ask_corner_error(corner_of(dst, args.corner))
            err = place_error(dx, dy)
            if err is not None:
                print(f"  놓은 위치 오차 {err:.1f}mm" + (" (10mm 넘음)" if err > 10 else ""))
            note = input("메모 (Enter 건너뛰기): ").strip()
            log_row(
                log_path,
                {
                    **base,
                    "kind": "note",
                    "success": ok,
                    "place_dx_mm": dx,
                    "place_dy_mm": dy,
                    "place_err_mm": err,
                    "note": note,
                },
            )
            if r.status != "DONE":
                break
    except (KeyboardInterrupt, EOFError):
        arm.stop()
        print("\n중단 — 멈춤 명령을 보냈습니다.")
        print(STOPPED_NOTE)
    finally:
        arm.close()
        if log_path.exists():
            print(f"기록: {log_path}")


if __name__ == "__main__":
    main()
