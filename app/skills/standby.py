"""팔을 대기 자세로 옮기기 — 사람이 "응" 한 뒤에만 부른다 (config/hanbang_v2.yaml standby).

대기 자세 = 손끝 매트 좌표 (x, y, z) mm. 작업을 시작하거나 할 일이 없을 때 팔이 쉬는 자리다.
지금 손끝이 확인 범위(motion.CHECKED_AREA) 밖이면 Skill 이 출발하지 않으므로 (OUT_OF_REACH),
사람에게 묻고 "응" 이면 이 모듈로 저속 이동한다 (12/07 통합 시험: 매번 토크 끄고 손으로 옮김).

새 길 계산은 만들지 않는다. 쓰는 것은 모두 motion 의 것이다.
- 목표 관절: motion.reach_pose (지금 자세에서 출발해 관절 변화가 작은 해, 관절 범위 안).
- 지나는 길: motion.path_tips 로 본다 (move_joints 처럼 관절 공간에서 똑바로).
  · 범위: 팔마다 고정한 복귀 범위 envelope() ± AREA_MARGIN_MM 안. 확인 범위를 둘레
    ENVELOPE_MARGIN_MM 만큼 넓히되 로봇 구역(건넴 띠 위) 안, 팔 사이 경계(x 300) 제 쪽만이다.
    사람 구역 · 건넴 띠의 손은 움직이는 팔을 세우지 않으므로 (D-20) 그 위를 지나는 길은 막는다.
    지금 손끝이 이 범위 밖이면 옮기지 않는다 — 사람이 손 · 원격조작으로 옮긴다 (Codex R-standby F1).
  · 높이: 손끝이 path_floor = max(FLOOR_MM, 매트 위 가장 높은 물체 + CARRY_MARGIN_MM) 이상
    (plan_pick_taught 의 쉬는 길과 같은 기준, F3). 지금 손끝이 이미 그보다 낮으면
    지금 높이보다 더 내려가지만 않게 (motion 의 guard_floor_rel).
- 실행: motion.execute — 걸음 직전 step_guard 로 실제 출발점에서 다시 보고, 모터 부하 · 온도
  (danger) 를 보며, ■ 정지 · 손 정지(hub 가 arm.stop())면 그 자리에 멈춘다.
  끝까지 못 가면 정지 명령을 한 번 더 보내 실패를 observations["stop_failed"] 에 남긴다
  (motion.execute 는 정지 결과를 버린다 — 부르는 쪽이 모두 정지로 올린다, F2).
  끝나면 관절을 다시 읽어 손끝이 대기 자세 ARRIVE_TOL_MM 안인지 본다 (F4).
- 속도: STANDBY_SPEED_PCT (motion.SPEED_PCT, 저속).
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Sequence

from app.core import hand_zone as hz
from app.core.types import SkillResult
from app.skills import motion
from app.skills import pick_place as pk

STANDBY_SPEED_PCT = motion.SPEED_PCT  # 저속 (Skill 기본과 같은 10%)
FLOOR_MM = motion.CARRY_CLEAR_MM  # 27.5mm: 빈 집게라도 바닥 조각(25mm) 위로만 지난다
STANDING_TOP_MM = 50.0  # 높이를 모르는 물체는 세운 조각(두 칸)으로 본다
ENVELOPE_MARGIN_MM = 40.0  # 복귀 범위 = 확인 범위 둘레 이만큼 (area_problem 이 20mm 더 준다)
ARM_SPLIT_X_MM = 300.0  # 팔 1 · 팔 2 경계 (D-20 건넴 띠 손 나누기와 같은 x)
BAND_GAP_MM = 10.0  # 복귀 범위(여유 포함)를 건넴 띠에서 이만큼 더 떨어뜨린다
ARRIVE_TOL_MM = 15.0  # 끝난 뒤 다시 읽은 손끝이 대기 자세에서 이만큼 안이면 도착
STEP_NAME = "대기 자세로"


def envelope(arm_id: str, zones: hz.Zones | None = None):
    """팔의 고정 복귀 범위 ((x0, x1), (y0, y1)). 확인 범위가 없는 팔은 None.

    area_problem 의 여유(AREA_MARGIN_MM)를 더해도 로봇 구역(건넴 띠 y 최댓값 위) 안이고,
    팔 사이 경계 x 300 의 제 쪽이다. zones 를 안 주면 config/zones.yaml.
    """
    area = motion.CHECKED_AREA.get(arm_id)
    if area is None:
        return None
    z = zones or hz.load()
    m, gap = ENVELOPE_MARGIN_MM, motion.AREA_MARGIN_MM
    (x0, x1), (y0, y1) = area
    x0, x1 = x0 - m, x1 + m
    if (area[0][0] + area[0][1]) / 2 < ARM_SPLIT_X_MM:  # 왼쪽 팔
        x1 = min(x1, ARM_SPLIT_X_MM - gap)
    else:
        x0 = max(x0, ARM_SPLIT_X_MM + gap)
    y0 = max(y0 - m, z.band_y_mm[1] + gap + BAND_GAP_MM)
    return ((x0, x1), (y0, y1 + m))


def obstacle_top(world: dict | None) -> float | None:
    """World State (interfaces 1장 dict) 의 물체 중 가장 높은 꼭대기 (mm). 모르면 None.

    pose_mm z 는 물체 가운데 높이 → 꼭대기 = 2z (pick_place.choose 와 같은 계산).
    높이를 못 읽는 물체는 세운 조각(STANDING_TOP_MM)으로 본다.
    """
    if not isinstance(world, dict):
        return None
    top = 0.0
    for o in world.get("objects") or []:
        try:
            z = 2.0 * float((o.get("pose_mm") or [])[2])
        except (AttributeError, IndexError, TypeError, ValueError):
            z = STANDING_TOP_MM
        top = max(top, z if math.isfinite(z) else STANDING_TOP_MM)
    return top


def path_floor(obstacle_top_mm: float) -> float:
    """길의 바닥 기준: 빈 집게도 매트 위 가장 높은 물체 위로만 (plan_pick_taught park 와 같음)."""
    return max(FLOOR_MM, float(obstacle_top_mm) + motion.CARRY_MARGIN_MM)


def start_outside(tip: Callable, q: Sequence[float], area) -> tuple[float, float, float] | None:
    """지금 손끝이 Skill 출발 검사에 걸리는 자리면 그 손끝 (x, y, z), 아니면 None.

    Skill 출발 검사(motion._start_area_problem)와 같은 기준: 확인 범위 ± AREA_MARGIN_MM.
    범위가 없는 팔(area None)은 출발 검사가 없으므로 None.
    """
    if area is None:
        return None
    p = [float(v) for v in tip(q)[:3]]
    if motion.inside(area, p[0], p[1], motion.AREA_MARGIN_MM):
        return None
    return (p[0], p[1], p[2])


def can_start(tip: Callable, q: Sequence[float], env) -> bool:
    """지금 손끝이 복귀 범위 안이라 대기 자세로 옮길 수 있는가 (범위 없음 = 아니오)."""
    if env is None:
        return False
    p = tip(q)
    return motion.inside(env, float(p[0]), float(p[1]), motion.AREA_MARGIN_MM)


def plan_standby(
    tip: Callable,
    start: Sequence[float],
    goal_mm: Sequence[float],
    area,
    limits=motion.JOINT_LIMITS,
    *,
    env,
    obstacle_top_mm: float = STANDING_TOP_MM,
) -> motion.Plan:
    """지금 관절 6개(집게 포함) → 대기 자세 한 걸음. 못 쓰면 ValueError (이유를 담아).

    env: 복귀 범위 (envelope). 지금 손끝 · 지나는 길 모두 그 안이어야 한다. None 이면 거절.
    obstacle_top_mm: 매트 위 가장 높은 물체 꼭대기 — 길의 바닥 기준 (path_floor).
    집게 값은 지금 그대로 둔다 (열거나 닫지 않음).
    """
    x, y, z = (float(v) for v in goal_mm[:3])
    if not all(math.isfinite(v) for v in (x, y, z)):
        raise ValueError("대기 자세: 숫자가 아닙니다")
    if area is not None and not motion.inside(area, x, y, motion.AREA_MARGIN_MM):
        raise ValueError(f"대기 자세 ({x:.0f}, {y:.0f}) 가 확인 범위 밖")
    if env is None:
        raise ValueError("이 팔은 대기 자세로 옮길 복귀 범위가 없습니다")
    p0 = [float(v) for v in tip(start)[:3]]
    if not can_start(tip, start, env):
        raise ValueError(
            f"지금 손끝 ({p0[0]:.0f}, {p0[1]:.0f}) 이 대기 이동 범위 밖입니다 (사람 구역 · "
            "건넴 띠 · 다른 팔 쪽) — 원격조작이나 손으로 팔을 매트 로봇 쪽 위로 옮겨 주세요"
        )
    q = motion.reach_pose(tip, start, (x, y, z), limits)
    need = path_floor(obstacle_top_mm)
    floor = need if p0[2] >= need else p0[2]  # 이미 낮으면 거기서 더 내려가지만 않게
    pts = motion.path_tips(tip, start, q)
    bad = motion.area_problem(pts, env) or motion.floor_problem(pts, floor)
    if bad:
        raise ValueError(f"지금 자세→대기 자세: {bad}")
    step = motion.Step(
        STEP_NAME,
        (*q, float(start[motion.GRIPPER])),
        guard_area=env,
        guard_floor_mm=need,
        guard_floor_rel=True,
    )
    notes = [
        f"지금 손끝 ({p0[0]:.0f}, {p0[1]:.0f}, {p0[2]:.0f}) → 대기 자세 ({x:.0f}, {y:.0f}, {z:.0f})"
        f" · 가장 낮은 곳 {min(p[2] for p in pts):.0f}mm (기준 {need:.1f}mm)"
    ]
    return motion.Plan([step], notes)


def go_standby(
    arm,
    arm_id: str,
    goal_mm: Sequence[float],
    *,
    cancelled: Callable[[], bool] = lambda: False,
    kinematics: Callable[[str], pk.Kinematics] | None = None,
    danger: Callable[[object], Callable[[], str]] = motion.danger_check,
    clock: Callable[[], float] = time.time,
    speed_pct: float = STANDBY_SPEED_PCT,
    obstacle_top_mm: float = STANDING_TOP_MM,
    zones: hz.Zones | None = None,
) -> SkillResult:
    """팔 하나를 대기 자세로 옮긴다. 결과는 Skill 과 같은 SkillResult.

    SUCCESS (다시 읽은 손끝이 대기 자세 ARRIVE_TOL_MM 안) ·
    FAILED (OUT_OF_REACH: 출발 · 길 · 자세가 기준 밖, 팔 안 움직임) ·
    HOLD (ESTOP: 정지 · 모터 위험 / STATE_INVALID: 관절 읽기 · 통신 실패 · 도착 확인 실패).
    끝까지 못 갔는데 정지 명령이 실패했으면 observations["stop_failed"] (부르는 쪽이 모두 정지).
    obstacle_top_mm: 매트 위 가장 높은 물체 꼭대기. 모르면 세운 조각 높이 (기본).
    """
    t0 = clock()
    obs: dict = {"arm": arm_id, "goal_mm": [float(v) for v in goal_mm[:3]]}

    def result(status: str, code: str | None, **kw) -> SkillResult:
        return SkillResult(status, code, {**obs, **kw}, t0, clock())

    if cancelled():
        return result("HOLD", "ESTOP", reason="시작 전에 정지됨")
    start = arm.read_joints()
    if start is None:
        return result("HOLD", "STATE_INVALID", reason="관절 읽기 실패")
    k = (kinematics or pk.real_kinematics)(arm_id)
    area = motion.CHECKED_AREA.get(arm_id)
    try:
        env = envelope(arm_id, zones)
        plan = plan_standby(
            k.tip, start, goal_mm, area, k.limits, env=env, obstacle_top_mm=obstacle_top_mm
        )
    except ValueError as e:
        return result("FAILED", "OUT_OF_REACH", reason=f"대기 자세로 못 감: {e}")
    if cancelled():
        return result("HOLD", "ESTOP", reason="시작 전에 정지됨")
    try:
        # 집게는 그대로라 열기 · 닫기 값은 쓰지 않는다 (close · open 걸음 없음)
        r = motion.execute(
            arm,
            plan,
            speed_pct,
            0.0,
            100.0,
            danger(arm),
            guard=motion.step_guard(k.tip, area),
        )
    except Exception as e:  # 통신 오류 등 — 팔을 세우고 사람 확인
        _stop(arm, obs)
        return result("HOLD", "STATE_INVALID", error=f"{type(e).__name__}: {e}")
    obs.update(run_status=r.status, run_at=r.at, run_message=r.message, notes=plan.notes)
    if r.status != "DONE":
        _stop(arm, obs)  # 정지 결과를 남긴다 (F2)
        if r.status == "ESTOP":
            return result("HOLD", "ESTOP", reason=r.message or "정지")
        return result("HOLD", "STATE_INVALID", reason=r.message or r.status)
    now = arm.read_joints()  # 명령이 끝났다 ≠ 도착했다 (F4)
    if now is None:
        return result("HOLD", "STATE_INVALID", reason="끝난 뒤 관절 읽기 실패 — 도착 확인 못 함")
    got = [float(v) for v in k.tip(now)[:3]]
    off = math.dist(got, obs["goal_mm"])
    obs["arrived_mm"] = [round(v, 1) for v in got]
    if not off <= ARRIVE_TOL_MM:
        return result(
            "HOLD",
            "STATE_INVALID",
            reason=f"대기 자세에서 {off:.0f}mm 떨어져 멈췄어요 (기준 {ARRIVE_TOL_MM:.0f}mm)",
        )
    return result("SUCCESS", None)


def _stop(arm, obs: dict) -> None:
    """정지 명령. 실패(False · 예외)면 obs["stop_failed"] 에 이유를 남긴다."""
    try:
        ok = arm.stop() is not False
        why = "" if ok else (getattr(arm, "error", "") or "정지 명령을 보내지 못함")
    except Exception as e:
        why = f"{type(e).__name__}: {e}"
    if why:
        obs["stop_failed"] = why
