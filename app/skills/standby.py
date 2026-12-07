"""팔을 대기 자세로 옮기기 — 사람이 "응" 한 뒤에만 부른다 (config/hanbang_v2.yaml standby).

대기 자세 = 손끝 매트 좌표 (x, y, z) mm. 작업을 시작하거나 할 일이 없을 때 팔이 쉬는 자리다.
지금 손끝이 확인 범위(motion.CHECKED_AREA) 밖이면 Skill 이 출발하지 않으므로 (OUT_OF_REACH),
사람에게 묻고 "응" 이면 이 모듈로 저속 이동한다 (12/07 통합 시험: 매번 토크 끄고 손으로 옮김).

새 길 계산은 만들지 않는다. 쓰는 것은 모두 motion 의 것이다.
- 목표 관절: motion.reach_pose (지금 자세에서 출발해 관절 변화가 작은 해, 관절 범위 안).
- 지나는 길: motion.path_tips 로 본다 (move_joints 처럼 관절 공간에서 똑바로).
  · 범위: 확인 범위와 지금 손끝을 함께 덮는 네모 (motion.cover_area) ± AREA_MARGIN_MM 안.
    지금이 범위 밖이라 확인 범위만으로는 출발조차 못 한다 — 대신 엉뚱한 쪽으로 휘지 않게 한다.
  · 높이: 손끝이 FLOOR_MM (바닥에 놓인 조각 한 칸 위, motion.CARRY_CLEAR_MM) 이상.
    지금 손끝이 이미 그보다 낮으면 지금 높이보다 더 내려가지만 않게 (motion 의 guard_floor_rel).
- 실행: motion.execute — 걸음 직전 step_guard 로 실제 출발점에서 다시 보고, 모터 부하 · 온도
  (danger) 를 보며, ■ 정지 · 손 정지(hub 가 arm.stop())면 그 자리에 멈춘다.
- 속도: STANDBY_SPEED_PCT (motion.SPEED_PCT, 저속).
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Sequence

from app.core.types import SkillResult
from app.skills import motion
from app.skills import pick_place as pk

STANDBY_SPEED_PCT = motion.SPEED_PCT  # 저속 (Skill 기본과 같은 10%)
FLOOR_MM = motion.CARRY_CLEAR_MM  # 27.5mm: 빈 집게라도 바닥 조각(25mm) 위로만 지난다
STEP_NAME = "대기 자세로"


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


def plan_standby(
    tip: Callable,
    start: Sequence[float],
    goal_mm: Sequence[float],
    area,
    limits=motion.JOINT_LIMITS,
) -> motion.Plan:
    """지금 관절 6개(집게 포함) → 대기 자세 한 걸음. 못 쓰면 ValueError (이유를 담아).

    집게 값은 지금 그대로 둔다 (열거나 닫지 않음).
    """
    x, y, z = (float(v) for v in goal_mm[:3])
    if not all(math.isfinite(v) for v in (x, y, z)):
        raise ValueError("대기 자세: 숫자가 아닙니다")
    if area is not None and not motion.inside(area, x, y):
        raise ValueError(f"대기 자세 ({x:.0f}, {y:.0f}) 가 확인 범위 밖")
    q = motion.reach_pose(tip, start, (x, y, z), limits)
    p0 = [float(v) for v in tip(start)[:3]]
    wide = motion.cover_area(area, ((p0[0], p0[0]), (p0[1], p0[1])))
    floor = FLOOR_MM if p0[2] >= FLOOR_MM else p0[2]  # 이미 낮으면 거기서 더 내려가지만 않게
    pts = motion.path_tips(tip, start, q)
    bad = motion.area_problem(pts, wide) or motion.floor_problem(pts, floor)
    if bad:
        raise ValueError(f"지금 자세→대기 자세: {bad}")
    step = motion.Step(
        STEP_NAME,
        (*q, float(start[motion.GRIPPER])),
        guard_area=wide,
        guard_floor_mm=FLOOR_MM,
        guard_floor_rel=True,
    )
    notes = [
        f"지금 손끝 ({p0[0]:.0f}, {p0[1]:.0f}, {p0[2]:.0f}) → 대기 자세 ({x:.0f}, {y:.0f}, {z:.0f})"
        f" · 가장 낮은 곳 {min(p[2] for p in pts):.0f}mm"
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
) -> SkillResult:
    """팔 하나를 대기 자세로 옮긴다. 결과는 Skill 과 같은 SkillResult.

    SUCCESS · FAILED (OUT_OF_REACH: 길 · 자세가 기준 밖, 팔 안 움직임) ·
    HOLD (ESTOP: 정지 · 모터 위험 / STATE_INVALID: 관절 읽기 · 통신 실패).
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
        plan = plan_standby(k.tip, start, goal_mm, area, k.limits)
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
        try:
            arm.stop()
        except Exception:
            pass
        return result("HOLD", "STATE_INVALID", error=f"{type(e).__name__}: {e}")
    obs.update(run_status=r.status, run_at=r.at, run_message=r.message, notes=plan.notes)
    if r.status == "DONE":
        return result("SUCCESS", None)
    if r.status == "ESTOP":
        return result("HOLD", "ESTOP", reason=r.message or "정지")
    return result("HOLD", "STATE_INVALID", reason=r.message or r.status)
