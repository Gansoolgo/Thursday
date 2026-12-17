"""위층 칸 잡기 계획 (#183): 위층만 잡을 수 있는 눕는 자세를 위한 새 동작 두 가지.

⚠ 실물로 확인한 적이 없다. 앱에는 아직 연결하지 않았다 (시험 도구 spikes/upper_grasp_try.py 만 씀).
이 파일은 계산만 한다. 움직이기 · step_guard · 부하 · 온도 · 비상 정지는 motion.execute 가 한다.

  low   수직으로 잡는다. 내려가기 전 높이를 잡는 높이 + 20mm 로 낮추고, 옮길 높이에 모자란 만큼만
        팔을 들어 올린다 (이때 집게가 기운다).
  tilt  받침 바깥쪽으로 15° 기울여 잡는다. 5축이라 옆으로는 못 기울이므로 닫는 축이 칸 면과
        어긋날 수 있다 (10° 까지만 받는다).

보지 않는 것: 손가락 · 집게 몸통과 조각의 부딪힘, 손 · 전달 칸에 놓기.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from app.skills import grasp, ik, motion

CUBE_MM = 25.0
METHODS = ("low", "tilt")
TILT_DEG = 15.0
LOW_ABOVE_MM = 20.0  # 내려가기 전 높이 = 잡는 높이 + 이만큼
MISALIGN_MAX_DEG = 10.0  # 닫는 축이 칸 면과 어긋나도 되는 각 (계산에서 둔 값, 실물 확인 필요)
CARRY_Z_MM = CUBE_MM + motion.CARRY_MARGIN_MM
TOP_CLEAR_MM = 3.0  # 옆에서 다가올 때 손끝이 잡는 칸 윗면보다 이만큼은 위
NEAR_MM = 40.0
STAGES = ("above", "down", "grasp")  # 시험 단계: 위까지 · 벌린 채 내려가기 · 잡았다 놓기


def misalign_deg(tilt_deg: float, offset_deg: float) -> float:
    """기울기 tilt 로 잡을 때 생기는 어긋남. offset = 칸 면이 받침 좌우에서 돌아 있는 각."""
    s = math.sin(math.radians(abs(tilt_deg))) * abs(math.sin(math.radians(offset_deg)))
    return math.degrees(math.asin(min(1.0, s)))


def _axis_angle(a: np.ndarray, b: np.ndarray) -> float:
    return math.degrees(math.acos(max(-1.0, min(1.0, float(a @ b)))))


def tilted_ik(
    arm_id: str,
    x: float,
    y: float,
    z: float,
    closing_deg: float,
    tilt_deg: float,
    seed=None,
    down: bool = False,
    max_misalign: float = MISALIGN_MAX_DEG,
) -> tuple[tuple[float, ...], float] | None:
    """매트 좌표 · 닫는 방향 · 기울기 → (명령 관절 5개, 닫는 축 어긋남 도). 못 풀면 None.

    tilt_deg + = 손가락이 받침 바깥쪽을 향한다. 명령 관절에는 hold_bias_deg 를 넣어 준다.
    """
    c = ik.CALIB_MAT[arm_id]
    p = c.mount.to_base((x, y, z))
    radial = p[:2] - np.array([ik.PAN_AXIS_MM, 0.0])
    radial = radial / np.linalg.norm(radial)
    t = math.radians(tilt_deg)
    z_goal = np.array([-math.sin(t) * radial[0], -math.sin(t) * radial[1], math.cos(t)])
    # yaw_to_base 는 매트 방향 → 받침 방향 (180° 대칭)
    n_deg = math.radians(c.mount.yaw_to_base(closing_deg))
    face = np.array([math.cos(n_deg), math.sin(n_deg), 0.0])
    bias = np.asarray(c.hold_bias_deg, float)
    if down:
        bias = bias + np.asarray(c.cmd_bias_deg, float)
    lo, hi = ik.QMIN - bias, ik.QMAX - bias
    lo[4] = max(lo[4], c.roll_range_deg[0] - bias[4])
    hi[4] = min(hi[4], c.roll_range_deg[1] - bias[4])
    off = c.offsets_deg
    pan = math.degrees(math.atan2(p[1], p[0])) - off[0]
    seeds = [] if seed is None else [np.asarray(seed, float) - bias]
    for lift, elbow, flex in ((-30, 30, 90), (0, 0, 90), (-60, 60, 80), (20, -40, 90)):
        seeds += [np.array([pan, lift, elbow, flex - tilt_deg, r]) for r in (0.0, 90.0, -70.0)]

    def residual(q, y_goal):
        m = ik.fk(q, offsets_deg=off)
        return np.concatenate(
            [m[:3, 3] - p, 200.0 * (m[:3, 2] - z_goal), 100.0 * (m[:3, 1] - y_goal)]
        )

    best = None
    for s in seeds:
        q = np.clip(s, lo, hi)
        # 집게는 180° 대칭: 시작 손목 방향에 가까운 부호를 쓴다
        y_goal = face - (face @ z_goal) * z_goal
        y_goal = y_goal / np.linalg.norm(y_goal)
        if ik.fk(q, offsets_deg=off)[:3, 1] @ y_goal < 0:
            y_goal = -y_goal
        lam, r = 1.0, residual(q, y_goal)
        for _ in range(60):
            jac = np.empty((9, 5))
            for k in range(5):
                d = np.zeros(5)
                d[k] = 1e-3
                jac[:, k] = (residual(q + d, y_goal) - residual(q - d, y_goal)) / 2e-3
            step = np.linalg.solve(jac.T @ jac + lam * np.eye(5), -jac.T @ r)
            qn = np.clip(q + step, lo, hi)
            rn = residual(qn, y_goal)
            if rn @ rn < r @ r:
                done = float(np.abs(qn - q).max()) < 1e-3
                q, r, lam = qn, rn, max(lam / 3.0, 1e-6)
                if done:
                    break
            else:
                lam *= 4.0
                if lam > 1e8:
                    break
        m = ik.fk(q, offsets_deg=off)
        pos = float(np.linalg.norm(m[:3, 3] - p))
        tilt_err = _axis_angle(m[:3, 2], z_goal)
        mis = min(_axis_angle(m[:3, 1], face), _axis_angle(m[:3, 1], -face))
        if pos <= 1.5 and tilt_err <= 6.0 and mis <= max_misalign:
            score = abs(float(q[4]))
            if best is None or score < best[0]:
                best = (score, tuple(float(v) for v in q + bias), mis)
            if seed is not None:
                break
    return None if best is None else (best[1], best[2])


def lifted_pose(kin, dn, up, corners):
    """`up` 에서 쥔 조각의 가장 낮은 점이 옮길 높이가 될 때까지 더 든 자세. 못 들면 ValueError."""
    held = motion.held_low(kin.tip, kin.frame, dn, corners)
    hi = up
    for _ in range(3):
        gap = CARRY_Z_MM + 2.5 - float(held(hi)[2])
        if gap <= 0:
            break
        hi = motion.lift_pose(kin.tip, hi, gap, kin.limits)
    if float(held(hi)[2]) < CARRY_Z_MM:
        raise ValueError("옮길 높이까지 못 듦")
    return hi


def path_problem(kin, start, a_xy, dn, up, corners, wait, wait_box, area, top_mm) -> str:
    """내려가기 · 들기 · 대기 자리까지의 길 검사. 문제면 이유, 아니면 "".

    plan_pick_hold 의 계획 검사와 실행 직전 검사(motion.step_guard)를 같은 순서의 걸음에 쓰고,
    위층용 검사 둘(다가올 때 조각 윗면, 더 들 때 쥔 조각 높이)을 더한다.
    """
    bad = motion.area_problem(motion.path_tips(kin.tip, up, dn), area)
    if bad:
        return f"내려가는 길: {bad}"
    near = [
        p
        for p in motion.path_tips(kin.tip, start, up, 24)
        if math.hypot(p[0] - a_xy[0], p[1] - a_xy[1]) < NEAR_MM
    ]
    if any(p[2] < top_mm + TOP_CLEAR_MM for p in near):
        return "다가오는 길이 조각 윗면보다 낮음"
    held = motion.held_low(kin.tip, kin.frame, dn, corners)
    try:
        hi = lifted_pose(kin, dn, up, corners)
        wq = motion.reach_pose(kin.tip, hi, wait, kin.limits)
    except ValueError as e:
        return str(e)
    low_up = float(held(up)[2])
    if min(float(p[2]) for p in motion.path_tips(held, up, hi)) < low_up - 2.0:
        return "더 드는 동안 쥔 조각이 내려감"
    guard = motion.step_guard(kin.tip, motion.cover_area(area, wait_box))
    steps = (
        ("A 위로", start, up, {}),
        ("내려가기", up, dn, {"spot_xy": a_xy}),
        ("A 위로 들기", dn, up, {"spot_xy": a_xy}),
        ("더 들기", up, hi, {"spot_xy": a_xy}),
        ("대기 자리", hi, wq, {"floor_mm": CARRY_Z_MM, "tip_override": held}),
    )
    for name, q0, q1, kw in steps:
        bad = guard(q0, q1, **kw)
        if bad:
            return f"{name}: {bad}"
    return ""


@dataclass(frozen=True)
class UpperPlan:
    method: str  # "low" | "tilt"
    grasp_xy: tuple[float, float]  # 잡는 칸 가운데 (매트)
    grasp_yaw: float
    grasp_z: float
    xy: tuple[float, float]  # IK 에 넣은 손끝 목표
    up: tuple[float, ...]  # 내려가기 전 · 든 뒤 (관절 5개)
    dn: tuple[float, ...]  # 잡는 자세
    hi: tuple[float, ...]  # 옮길 높이까지 더 든 자세
    misalign_deg: float = 0.0


def upper_grasps(cells, xy, yaw_deg: float, max_open_mm: float) -> list[grasp.Grasp]:
    """아래층보다 위에 있는 잡는 칸 (좋은 순)."""
    found = grasp.plan_grasps(cells, tuple(xy), yaw_deg, CUBE_MM, max_open_mm)
    return [g for g in found if g.center_mm[2] > CUBE_MM]


def _low(kin, setup, a: motion.Spot, gz: float):
    above = gz + LOW_ABOVE_MM
    fix = getattr(setup, "tip_fix", None)
    aim = motion.aim_grasp(
        kin.solve, kin.axes, a, above, None, setup.grasp_shift, setup.mat_bias, fix
    )
    up = kin.solve(aim.tip.x, aim.tip.y, above, aim.tip.yaw, list(aim.seed), False)
    dn = None if up is None else kin.solve(aim.tip.x, aim.tip.y, gz, aim.tip.yaw, list(up), True)
    if up is None or dn is None:
        raise ValueError("집게 수직으로 못 풂")
    bad = motion.jaw_problem(kin.axes, dn, aim)
    if bad:
        raise ValueError(bad)
    return (aim.tip.x, aim.tip.y), tuple(up), tuple(dn), 0.0


def _tilt(kin, arm_id: str, setup, a: motion.Spot, gz: float):
    first = tilted_ik(arm_id, a.x, a.y, gz, a.yaw, TILT_DEG, down=True)
    if first is None:
        raise ValueError("그 기울기로 못 풂 (닿지 않거나 어긋남 큼)")
    gx, gy = kin.axes(first[0])
    off = setup.grasp_shift[0] * np.asarray(gx) + setup.grasp_shift[1] * np.asarray(gy)
    off = off + np.asarray(setup.mat_bias, float)
    x, y = a.x - float(off[0]), a.y - float(off[1])
    fix = getattr(setup, "tip_fix", None)
    if fix is not None:  # 자리마다 다른 어긋남 (motion.TipFix, aim_grasp 와 같은 계산)
        x, y = fix.keep_ref(x, y)
        bad = fix.unchecked(a.x, a.y, x, y)  # 확인 안 한 손끝 자리 (Codex 12/14 재검토 F1)
        if bad:
            raise ValueError(bad)
    dn = tilted_ik(arm_id, x, y, gz, a.yaw, TILT_DEG, seed=first[0], down=True)
    up = None
    if dn is not None:
        up = tilted_ik(arm_id, x, y, gz + LOW_ABOVE_MM, a.yaw, TILT_DEG, seed=dn[0])
    if dn is None or up is None:
        raise ValueError("그 기울기로 위 · 아래를 못 풂")
    return (x, y), up[0], dn[0], round(dn[1], 1)


def plan(
    kin,
    arm_id: str,
    setup,
    cells,
    xy: Sequence[float],
    yaw_deg: float,
    start: Sequence[float],
    wait: Sequence[float],
    wait_box,
    methods: Sequence[str] = METHODS,
) -> UpperPlan:
    """위층 잡는 칸 × 방법을 차례로 풀어 길 검사까지 통과한 첫 계획. 없으면 ValueError(이유들).

    xy · yaw_deg: 조각 가운데 (위에서 본 칸 무게중심) 와 방향 — 비전이 주는 값과 같은 기준.
    wait · wait_box: 잡은 뒤 갈 대기 자리 (건넴 설정). 거기까지 갈 수 없는 계획은 버린다.
    setup: pick_place.ArmSetup (범위 · 집게 · 위치 보정).
    """
    unknown = [m for m in methods if m not in METHODS]
    if unknown:
        raise ValueError(f"방법은 {', '.join(METHODS)} 중에서 고릅니다: {unknown}")
    found = upper_grasps(cells, xy, yaw_deg, setup.max_open_mm)
    if not found:
        raise ValueError("위층에 잡을 칸이 없습니다")
    corners = grasp.piece_corners(cells, tuple(xy), yaw_deg, CUBE_MM)
    why: list[str] = []
    for g in found:
        gz = float(g.center_mm[2])
        a = motion.Spot(g.center_mm[0], g.center_mm[1], g.yaw_deg)
        if not motion.inside(setup.area, a.x, a.y):
            why.append(f"({a.x:.0f}, {a.y:.0f}) 확인한 범위 밖")
            continue
        for method in methods:
            try:
                if method == "low":
                    tip_xy, up, dn, mis = _low(kin, setup, a, gz)
                else:
                    tip_xy, up, dn, mis = _tilt(kin, arm_id, setup, a, gz)
                bad = path_problem(
                    kin,
                    start,
                    tip_xy,
                    dn,
                    up,
                    corners,
                    wait,
                    wait_box,
                    setup.area,
                    gz + CUBE_MM / 2,
                )
                if bad:
                    raise ValueError(bad)
                hi = lifted_pose(kin, dn, up, corners)
            except ValueError as e:
                why.append(f"{method} ({a.x:.0f}, {a.y:.0f}, {gz:.0f}): {e}")
                continue
            return UpperPlan(
                method,
                (float(a.x), float(a.y)),
                float(a.yaw),
                gz,
                (float(tip_xy[0]), float(tip_xy[1])),
                tuple(float(v) for v in up[:5]),
                tuple(float(v) for v in dn[:5]),
                tuple(float(v) for v in hi[:5]),
                mis,
            )
    raise ValueError("위층 잡기 계획이 없습니다: " + " / ".join(why[:6]))


def go_steps(p: UpperPlan, stage: str, open_pct: float, close_pct: float) -> list[motion.Step]:
    """시험의 앞 절반. above: 위까지. down: 벌린 채 잡는 높이까지. grasp: 쥐고 옮길 높이까지."""
    if stage not in STAGES:
        raise ValueError(f"단계는 {', '.join(STAGES)} 중 하나입니다: {stage}")
    xy = p.xy
    steps = [motion.Step("A 위로", (*p.up, open_pct))]
    if stage == "above":
        return steps
    steps.append(motion.Step("A 로 내려감", (*p.dn, open_pct), spot_xy=xy))
    if stage == "down":
        return steps
    return steps + [
        motion.Step("집게 닫기", (*p.dn, close_pct), kind="close", spot_xy=xy),
        motion.Step("A 위로 들기", (*p.up, close_pct), spot_xy=xy),
        motion.Step("더 들기", (*p.hi, close_pct), spot_xy=xy),
    ]


def back_steps(p: UpperPlan, stage: str, open_pct: float, held_pct: float) -> list[motion.Step]:
    """시험의 뒤 절반: 제자리로 돌려놓고 위로 빠진다.

    held_pct: 쥔 채 옮기는 집게 명령값. 닫기값을 그대로 쓰면 막힌 모터가 최대 힘을 쓴다.
    """
    xy = p.xy
    if stage == "above":
        return []
    if stage == "down":
        return [motion.Step("A 위로 올라감", (*p.up, open_pct), spot_xy=xy)]
    return [
        motion.Step("내리기 전 자리", (*p.up, held_pct), spot_xy=xy),
        motion.Step("내려놓기", (*p.dn, held_pct), spot_xy=xy),
        motion.Step("집게 열기", (*p.dn, open_pct), kind="open", spot_xy=xy),
        motion.Step("A 위로 올라감", (*p.up, open_pct), spot_xy=xy),
    ]
