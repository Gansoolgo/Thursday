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
- 속도: STANDBY_SPEED_PCT (motion.SPEED_PCT). 안 쥔 이동 걸음은 motion.FREE_SPEED_PCT (12/17).
- 손목 돌림 (config wrist_roll, 12/08): 값이 있으면 목표 관절 5 를 그 값으로 두고 손끝을 맞춘다
  (with_roll). 놓을 때 돌린 손목(pick_place.RELEASE_ROLLS)이 대기 · 접힌 자세에 남지 않게.
  돌리는 걸음도 같은 길 검사를 거치고, 도착 때 관절 5 도 FOLD_JOINT_TOL_DEG 안인지 본다.
  None 이면 예전처럼 손목은 출발 자세 그대로.
- 집게 (12/09): close_pct 를 주면 도착한 뒤 빈 집게를 그 값(빈 집게 닫은 값)으로 닫는 걸음
  (motion.shut_step, kind "shut") 을 붙인다 — 쉬는 자리 · 접힌 자세에 열린 집게로 서지 않게.
  가는 동안은 집게 그대로 (무언가 쥐고 있어도 옮기는 내내 조이지 않게, Codex 12/09 F3).
  닫은 뒤 다 안 닫혔거나 (끼임) 못 읽었거나 그사이 정지면 execute 가 그 자리에 세운다
  (robot.stop = 목표를 지금 위치로 → 더 조이지 않음) → HOLD. 이미 닫혀 있으면 닫는 걸음 없음.
  None 이면 예전처럼 집게 그대로. 쥔 조각이 있는 팔은 부르는 쪽(두뇌)이 미리 뺀다.
"""

from __future__ import annotations

import itertools
import math
import time
from collections.abc import Callable, Sequence

import numpy as np

from app.core import hand_zone as hz
from app.core.types import SkillResult
from app.skills import ik, motion
from app.skills import pick_place as pk

STANDBY_SPEED_PCT = motion.SPEED_PCT  # 기본 10%. 조각을 안 쥔 이동 걸음은 execute 가
# motion.FREE_SPEED_PCT (20%) 로 보낸다 (12/17)
FLOOR_MM = motion.CARRY_CLEAR_MM  # 27.5mm: 빈 집게라도 바닥 조각(25mm) 위로만 지난다
STANDING_TOP_MM = 50.0  # 높이를 모르는 물체는 세운 조각(두 칸)으로 본다
# 접힌 자세에서 바로 집으러 갈 때 높이 지나는 길의 바닥 (결정 4, 12/12): 가장 높은 조각 = 세운 L
# (세 칸 75mm) + 여유. 카메라가 높이를 틀려도 (모르면 STANDING_TOP_MM 50 으로 봄) 닿지 않게
# 본 높이와 상관없이 이만큼은 높게 지난다.
PASS_OVER_MM = 75.0 + motion.CARRY_MARGIN_MM
# 어디서든 돌아오는 길 (far_plan) 의 받침 쪽으로 당기는 걸음: 움직이기 직전 검사 (step_guard) 는
# 실제로 읽은 자세로 보므로 처진 만큼 낮게 나온다. 계획 검사는 PASS_OVER_MM 그대로, 걸음 검사만
# 이만큼 낮게 받는다 (본 물체 위 path_floor 보다는 안 낮춤). 12/14 실물: 팔 1 뻗은 자세 계획 78mm
# → 읽은 69.6~76.5mm 로 늘 거절 (26번, 12/15 사용자 결정)
FAR_SAG_MM = 10.0
ENVELOPE_MARGIN_MM = 40.0  # 복귀 범위 = 확인 범위 둘레 이만큼 (area_problem 이 20mm 더 준다)
ARM_SPLIT_X_MM = 300.0  # 팔 1 · 팔 2 경계 (D-20 건넴 띠 손 나누기와 같은 x)
BAND_GAP_MM = 10.0  # 복귀 범위(여유 포함)를 건넴 띠에서 이만큼 더 떨어뜨린다
# 끝난 뒤 다시 읽은 손끝이 대기 자세에서 이만큼 안이면 도착. 12/14 실물: 처짐으로 16mm 가 3번 나와
# 15 → 30 (접기 FOLD_ARRIVE_TOL_MM 과 같게, 사용자 결정)
ARRIVE_TOL_MM = 30.0
STEP_NAME = "대기 자세로"
# 접힌 자세 (12/08): 마커가 다 보이게 팔을 받침 가까이 접어 둔다 (앱을 켤 때 · 일을 마친 뒤).
# 12/08 실측 손끝: 팔 1 (237, 473, 90) · 팔 2 (336, 480, 94) — 받침 축에서 186 · 194mm.
# 복귀 범위(매트 쪽) 밖이지만 사람 쪽이 아니라 로봇 뒤쪽이다. 손끝이 받침 축에서 이 거리 안이고
# 복귀 범위 밖이면 "접힌 자세" 로 보고, 출발 · 지나는 길 범위를 복귀 범위 + 받침 둘레
# (fold_envelope) 로 넓혀 대기 자세로 옮긴다. 실측 194mm + 여유.
FOLD_BACK_Y_MM = 435.0  # 손끝이 이보다 로봇 쪽 (매트 y) 이어야 접힌 자리. 확인 범위를 넓혀도 그대로
FOLD_RADIUS_MM = 230.0


def with_roll(q: Sequence[float], roll: float | None, limits=motion.JOINT_LIMITS) -> list:
    """q 의 관절 5 (손목 돌림, 인덱스 4) 를 roll 로 바꾼 복사본. roll None 이면 그대로 복사.

    roll 이 숫자가 아니거나 그 팔의 관절 5 범위 밖이면 ValueError (reach_pose 가 범위로 잘라
    다른 값으로 조용히 가지 않게).
    """
    out = [float(v) for v in q]
    if roll is None:
        return out
    r = float(roll)
    lo, hi = limits
    if not math.isfinite(r) or not lo[4] <= r <= hi[4]:
        raise ValueError(f"손목 돌림 {roll} 도가 관절 5 범위 ({lo[4]:g}~{hi[4]:g}) 밖입니다")
    out[4] = r
    return out


def roll_off(q: Sequence[float] | None, roll: float | None) -> bool:
    """roll 이 있고 지금 관절 5 가 거기서 FOLD_JOINT_TOL_DEG 넘게 벗어났는가 (모르면 참)."""
    if roll is None:
        return False
    if q is None:
        return True
    return not abs(float(q[4]) - float(roll)) <= FOLD_JOINT_TOL_DEG


def empty_close_pct(arm_id: str) -> float | None:
    """빈 집게 닫은 값 (pick_place.DEFAULT_SETUPS 의 close_pct, 실제 팔로 확인한 값).

    모르는 팔은 None (집게 그대로).
    """
    s = pk.DEFAULT_SETUPS.get(arm_id)
    return None if s is None else float(s.close_pct)


def empty_open_pct(arm_id: str | None) -> float | None:
    """빈 집게 연 값 (pick_place.DEFAULT_SETUPS 의 open_pct). 모르는 팔은 None."""
    s = pk.DEFAULT_SETUPS.get(arm_id) if arm_id is not None else None
    return None if s is None else float(s.open_pct)


def half_closed(start: Sequence[float], open_pct: float | None) -> bool:
    """집게가 열기값보다 눈에 띄게 닫혀 있나 — 무언가 쥐고 있을 수 있다 (Codex 12/09 F3).

    놓은 뒤 빈 집게는 열기값에 있다 (집게 열기 걸음이 확인). 그보다 2 × HOLD_MARGIN_PCT 넘게
    닫혀 있으면 (원격조작 · 멈춘 집기 등) 빈손이라고 볼 수 없어 닫지 않는다.
    open_pct None 이면 거짓.
    """
    if open_pct is None:
        return False
    return float(start[motion.GRIPPER]) < float(open_pct) - 2 * motion.HOLD_MARGIN_PCT


def shut_steps(
    start: Sequence[float],
    last: motion.Step,
    close_pct: float | None,
    open_pct: float | None = None,
    tip: Callable | None = None,
    tol_mm: float = motion.SHUT_ARRIVE_MM,
) -> list:
    """도착한 뒤 빈 집게를 닫는 걸음 [shut] 또는 [].

    last: 도착하는 걸음 (같은 관절에서 닫는다, 길 검사 기준도 그 걸음 것).
    닫지 않음: close_pct 없음 · 이미 닫혀 있음 (지금 집게 ≤ close_pct + HOLD_MARGIN_PCT, 여는 쪽으로
    안 감) · 반쯤 닫힘 (half_closed — 쥔 것이 있을 수 있음).
    close_pct 가 숫자가 아니거나 0~100 밖이면 ValueError.
    """
    if close_pct is None:
        return []
    guard = {
        "guard_area": last.guard_area,
        "guard_floor_mm": last.guard_floor_mm,
        "guard_tip": last.guard_tip,
    }
    name = f"{last.name} — 빈 집게 닫기"
    step = motion.shut_step(name, last.joints, close_pct, guard, tip=tip, tol_mm=tol_mm)
    if not grip_open(start, close_pct) or half_closed(start, open_pct):
        return []
    return [step]


def grip_open(q: Sequence[float] | None, close_pct: float | None) -> bool:
    """close_pct 를 주었고 지금 집게가 그 값 + HOLD_MARGIN_PCT 보다 열려 있는가 (모르면 참)."""
    if close_pct is None:
        return False
    if q is None:
        return True
    return not float(q[motion.GRIPPER]) <= float(close_pct) + motion.HOLD_MARGIN_PCT


def _grip_note(start: Sequence[float], shut: list, close_pct, open_pct) -> str:
    g0 = float(start[motion.GRIPPER])
    if shut:
        g1 = float(shut[0].joints[motion.GRIPPER])
        return f" · 도착 뒤 집게 {g0:.0f}% → {g1:.0f}% (빈 집게 닫기)"
    if grip_open(start, close_pct) and half_closed(start, open_pct):
        return f" · 집게 {g0:.0f}% 반쯤 닫힘 — 쥔 것이 있을 수 있어 닫지 않음"
    return ""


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
    # 뒤쪽 끝은 접힌 자리 앞까지만 — 확인 범위를 넓혀도 매트 뒤의 낮은 길 규칙이 밀리지 않게
    return ((x0, x1), (y0, min(y1 + m, FOLD_BACK_Y_MM - gap)))


def folded(tip: Callable, q: Sequence[float], arm_id: str, zones: hz.Zones | None = None) -> bool:
    """지금 손끝이 접힌 자리인가: 받침 축에서 FOLD_RADIUS_MM 안 (가로 거리) 이고 FOLD_BACK_Y_MM
    보다 뒤쪽 (매트 뒤 · 받침 쪽). 매트 위 대기 자세는 접힌 자세가 아니다.
    집는 범위 (motion.CHECKED_AREA) 의 y 끝 + AREA_MARGIN_MM 은 FOLD_BACK_Y_MM 을 넘지 않아야 한다
    (넘으면 집던 팔을 접힌 것으로 본다 — tests/test_fold_v2.py 가 확인).
    """
    try:
        bx, by = pk._pan_xy(arm_id)
        env = envelope(arm_id, zones)
    except (KeyError, AttributeError, OSError, ValueError):
        return False
    if env is None:
        return False
    p = tip(q)
    x, y = float(p[0]), float(p[1])
    return y > FOLD_BACK_Y_MM and math.hypot(x - bx, y - by) <= FOLD_RADIUS_MM


def fold_envelope(arm_id: str, env):
    """접힌 자세에서 출발할 때의 범위: 복귀 범위 env 와 받침 둘레(± FOLD_RADIUS_MM)를 덮는 네모.

    사람 쪽(건넴 띠 쪽, y 작은 쪽)으로는 env 보다 넓히지 않고 (y0 그대로), 팔 사이 경계 x 300 의
    제 쪽도 그대로 지킨다 (env 의 안쪽 x 끝). 넓히는 것은 로봇 뒤쪽 · 바깥쪽뿐이다.
    """
    if env is None:
        return None
    bx, by = pk._pan_xy(arm_id)
    r = FOLD_RADIUS_MM
    (x0, x1), (y0, y1) = env
    if (x0 + x1) / 2 < ARM_SPLIT_X_MM:  # 왼쪽 팔: 오른쪽 끝(경계 쪽)은 env 그대로
        x0 = min(x0, bx - r)
    else:
        x1 = max(x1, bx + r)
    return ((x0, x1), (y0, max(y1, by + r)))


def start_envelope(tip: Callable, q: Sequence[float], arm_id: str, env):
    """출발 · 지나는 길 범위: 접힌 자세면 fold_envelope, 아니면 env 그대로."""
    if env is not None and folded(tip, q, arm_id):
        return fold_envelope(arm_id, env)
    return env


def obstacle_top(world: dict | None) -> float | None:
    """World State (interfaces 1장 dict) 의 물체 중 가장 높은 꼭대기 (mm). 모르면 None.

    valid 가 False 면 (인식 실패 · 낡음) 모르는 것으로 본다 — 빈 목록을 0mm 로 읽지 않게.

    pose_mm z 는 물체 가운데 높이 → 꼭대기 = 2z (pick_place.choose 와 같은 계산).
    높이를 못 읽는 물체는 세운 조각(STANDING_TOP_MM)으로 본다.
    무엇인지 모르는 물건이 있는 칸은 가장 높이 세운 조각 (pick_place.UNKNOWN_TOP_MM) 으로 본다.
    """
    if not isinstance(world, dict) or world.get("valid") is False:
        return None  # 못 봤거나 믿을 수 없는 작업대 — 높이를 모름 (Codex 12/08 F1)
    top = 0.0
    for o in world.get("objects") or []:
        try:
            z = 2.0 * float((o.get("pose_mm") or [])[2])
        except (AttributeError, IndexError, TypeError, ValueError):
            z = STANDING_TOP_MM
        top = max(top, z if math.isfinite(z) else STANDING_TOP_MM)
    ids = {o.get("id") for o in world.get("objects") or [] if isinstance(o, dict)}
    if pk.unknown_slots(world.get("slots") or {}, ids):
        top = max(top, pk.UNKNOWN_TOP_MM)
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


def can_start(tip: Callable, q: Sequence[float], env, arm_id: str | None = None) -> bool:
    """지금 손끝이 복귀 범위 안이라 대기 자세로 옮길 수 있는가 (범위 없음 = 아니오).

    arm_id 를 주면 접힌 자세(folded)도 받는다 (범위는 fold_envelope).
    """
    if env is None:
        return False
    if arm_id is not None:
        env = start_envelope(tip, q, arm_id, env)
    p = tip(q)
    return motion.inside(env, float(p[0]), float(p[1]), motion.AREA_MARGIN_MM)


# ---------------- 어디에 있든 돌아오기 (12/13) ----------------
# 결정 (12/11): 그 자리에서 수직으로 들기 → 높은 곳에서 이동 → 접기. 못 들 때만 사람에게 부탁.
FAR_STEP_NAME = "높이 들어 제자리 쪽으로"
FAR_STEP_MM = 20.0  # 받침 쪽으로 당길 때 들어갈 자리를 이 간격으로 찾는다
FAR_MIN_RADIUS_MM = 120.0  # 받침 축에 이보다 가까이 당기지 않는다 (집게가 받침에 닿지 않게)
FAR_TRIES = 12  # 들어갈 자리 후보 수 (가까운 것부터)
FAR_ITERS = 60  # 바로 옆 자세만 찾으므로 (기본 300) 적게 — 안 되는 자리를 빨리 넘긴다
ARM_GAP_MM = 100.0  # 경계를 넘어간 팔이 돌아올 때 두 팔 뼈대 사이 거리 (둘 다 접힌 자세가 119mm)
# 처음부터 이보다 가까웠으면: 그때보다 이만큼 넘게 더 가까워지지만 않으면 된다
ARM_GAP_SLACK_MM = 3.0


def _cover_point(area, x: float, y: float):
    """네모 area 를 점 (x, y) 까지 넓힌 네모."""
    (x0, x1), (y0, y1) = area
    return ((min(x0, x), max(x1, x)), (min(y0, y), max(y1, y)))


def _far_lift(tip: Callable, start: Sequence[float], need: float, over, limits) -> list:
    """그 자리에서 수직으로 need + FOLD_LIFT_MM 까지 드는 걸음들 ([] = 이미 높음). 못 들면
    ValueError. tip 은 가장 낮은 손가락 끝 (motion.finger_low_tip).

    한 번에 들면 옆으로 휘는 자세가 있어 (관절 공간 직선) 안 되면 여러 걸음으로 나눈다.
    바닥 · 옆으로 벗어남 기준은 plan_fold 의 들기와 같다 (corridor_tip · LIFT_SAG_MM).
    """
    p0 = [float(v) for v in tip(start)[:3]]
    top = float(need) + FOLD_LIFT_MM
    if p0[2] >= top:
        return []
    grip = float(start[motion.GRIPPER])
    lift_tip = corridor_tip(tip, p0[:2])
    bad = ""
    for n in (1, 2, 4):
        steps, q = [], list(start)
        for i in range(1, n + 1):
            z = p0[2] + (top - p0[2]) * i / n
            b = motion.reach_pose(tip, q, (p0[0], p0[1], z), limits)
            pts = motion.path_tips(lift_tip, q, b)
            floor = min(need, float(tip(q)[2]) - LIFT_SAG_MM)
            bad = motion.area_problem(pts, over) or motion.floor_problem(pts, floor)
            if bad:
                break
            q = [*[float(v) for v in b[:5]], grip]
            steps.append(
                motion.Step(
                    FAR_STEP_NAME,
                    tuple(q),
                    guard_area=over,
                    guard_floor_mm=floor,
                    guard_tip=lift_tip,
                )
            )
        if not bad:
            return steps
    raise ValueError(f"그 자리에서 똑바로 들 수 없습니다 ({bad})")


def _reach_any(tip: Callable, q: Sequence[float], goal, limits):
    """지금 자세 근처에서, 안 되면 팔꿈치를 편 반듯한 자세에서 찾은 관절 5개. 없으면 None."""
    pan, roll = float(q[0]), float(q[4])
    for seed in (q, [pan, 0.0, 0.0, 90.0, roll], [pan, -60.0, 60.0, 60.0, roll]):
        try:
            return motion.reach_pose(tip, seed, goal, limits, iters=FAR_ITERS)
        except ValueError:
            continue
    return None


def _far_pulls(tip: Callable, q: Sequence[float], arm_id: str, wide, need: float, limits):
    """든 자세 q 에서 받침 쪽으로 똑바로 당겨 제 구역 (wide) 안으로 들어가는 자세들 (가까운 것부터).

    높이는 지금 높이와 need + FOLD_LIFT_MM 두 가지. 걸음마다 [관절 6개, ...] (지나는 점들).
    tip 은 가장 낮은 손가락 끝 (motion.finger_low_tip).
    """
    bx, by = pk._pan_xy(arm_id)
    p = [float(v) for v in tip(q)[:3]]
    r0 = math.hypot(p[0] - bx, p[1] - by)
    if r0 < 1.0:
        return
    ux, uy = (p[0] - bx) / r0, (p[1] - by) / r0
    grip = float(q[motion.GRIPPER])
    n = 0
    for z in dict.fromkeys((p[2], max(need + FOLD_LIFT_MM, min(p[2], need + 2 * FOLD_LIFT_MM)))):
        way, cur, r = [], list(q), r0
        while r > FAR_MIN_RADIUS_MM and n < FAR_TRIES:
            r = max(FAR_MIN_RADIUS_MM, r - FAR_STEP_MM)
            x, y = bx + ux * r, by + uy * r
            b = _reach_any(tip, cur, (x, y, z), limits)
            if b is None:
                continue  # 이 거리에서는 그 높이가 안 됨 — 더 당겨 본다
            cur = [*[float(v) for v in b[:5]], grip]
            way.append(cur)
            if motion.inside(wide, x, y):
                n += 1
                yield list(way)


def far_plan(
    tip: Callable,
    start: Sequence[float],
    near: Callable,
    limits,
    env,
    arm_id: str,
    obstacle_top_mm: float,
    frame: Callable | None = None,
) -> motion.Plan:
    """어디에 있든 돌아오는 길 (12/13): 그 자리에서 수직으로 들기 → 높이 받침 쪽으로 → near.

    near(q): 제 구역 안에서 쓰는 지금까지의 계획 (plan_fold · plan_standby). 지금 자세에서 그
    계획이 되면 그대로 쓴다 (예전 동작과 같음). 안 되면 먼저 그 자리에서 들고, 받침 쪽으로 똑바로
    당겨 제 구역 (fold_envelope) 안 높은 곳에 온 뒤 거기서 near 로 잇는다.
    높이: 세운 L 위 (PASS_OVER_MM) 와 본 물체 위 (path_floor) 중 높은 쪽, 안 되면 본 물체 위.
    높이는 가장 낮은 손가락 끝으로 잰다 (frame 을 줄 때 — 집게가 기울면 가운데보다 낮다).
    지나는 범위: 제 구역을 지금 손끝까지 넓힌 네모 — 지금보다 더 사람 쪽 · 다른 팔 쪽으로 안 간다.
    당기는 길이 없으면 옆으로 돌아가지 않고 거절한다. 다른 팔과의 거리는 여기서 보지 않는다
    (return_order).
    다 안 되면 ValueError — 사람이 손 · 원격조작으로 옮긴다.
    """
    try:
        return near(start)
    except ValueError as e:
        first = e
    if env is None:
        raise first
    wide = fold_envelope(arm_id, env)
    p0 = [float(v) for v in tip(start)[:3]]
    over = _cover_point(wide, p0[0], p0[1])
    low = path_floor(obstacle_top_mm)
    low_tip = tip if frame is None else motion.finger_low_tip(tip, frame)
    grip = float(start[motion.GRIPPER])
    why: ValueError | None = None
    for need in dict.fromkeys((max(PASS_OVER_MM, low), low)):
        try:
            lifts = _far_lift(low_tip, start, need, over, limits)
        except ValueError as e:
            why = why or e
            continue
        q0 = list(lifts[-1].joints) if lifts else [*[float(v) for v in start[:5]], grip]
        home = motion.inside(wide, p0[0], p0[1])  # 이미 제 구역 위면 당기지 않고 먼저 본다
        ways = itertools.chain(
            [([], wide)] if home else [],
            ((w, wide) for w in _far_pulls(low_tip, q0, arm_id, wide, need, limits)),
        )
        for way, zone in ways:
            pulls, a, bad = [], q0, ""
            for b in way:
                pts = motion.path_tips(low_tip, a, b)
                bad = motion.area_problem(pts, over) or motion.floor_problem(pts, need)
                if bad:
                    break
                pulls.append(
                    motion.Step(
                        FAR_STEP_NAME,
                        tuple(b),
                        guard_area=over,
                        # 처진 팔 여유 (계획 검사는 need). 본 물체 위 (low) 보다는 안 낮춘다
                        guard_floor_mm=max(need - FAR_SAG_MM, low),
                        guard_tip=low_tip,
                    )
                )
                a = b
            if bad:
                why = ValueError(bad)
                continue
            try:
                rest = near(a, zone)
            except ValueError as e:
                why = e
                continue
            note = (
                f"지금 손끝 ({p0[0]:.0f}, {p0[1]:.0f}, {p0[2]:.0f}) 에서 "
                + ("그 자리에서 들고 " if lifts else "")
                + f"높이 {float(tip(a)[2]):.0f}mm 로 받침 쪽으로 온 뒤"
            )
            return motion.Plan([*lifts, *pulls, *rest.steps], [note, *rest.notes])
    raise ValueError(
        f"지금 손끝 ({p0[0]:.0f}, {p0[1]:.0f}, {p0[2]:.0f}) 에서 혼자 돌아올 길이 없습니다 — "
        f"손이나 원격조작으로 팔을 들어 주세요 ({why or first})"
    )


def same_pose(q: Sequence[float], old: Sequence[float], tol_deg: float = 3.0) -> bool:
    """관절 5개가 모두 tol_deg 안으로 그대로인가 (사람이 옮기지 않았나)."""
    return all(abs(float(a) - float(b)) <= tol_deg for a, b in zip(q[:5], old[:5], strict=True))


def arm_line(arm_id: str, q: Sequence[float]) -> np.ndarray:
    """팔 뼈대: 어깨 축부터 관절들을 지나 손끝까지 점들 (매트 좌표 mm, FK)."""
    c = ik.CALIB_MAT[arm_id]
    m = c.mount
    f = math.radians(m.forward_deg)
    cf, sf = math.cos(f), math.sin(f)
    t, pts = np.eye(4), []
    for fixed, v, o in zip(ik._FIXED, q[:5], c.offsets_deg, strict=True):
        t = t @ fixed @ ik._tf((0.0, 0.0, 0.0), ik._rpy(0.0, 0.0, math.radians(float(v) + o)))
        pts.append(t[:3, 3].copy())
    pts.append((t @ ik._tf(ik.TCP_MM, np.eye(3)))[:3, 3])
    return np.array(
        [
            [b[0] * cf - b[1] * sf + m.x_mm, b[0] * sf + b[1] * cf + m.y_mm, b[2] + m.z_mm]
            for b in pts
        ]
    )


def lines_gap(a: np.ndarray, b: np.ndarray, n: int = 8) -> float:
    """두 뼈대 (arm_line) 사이 가장 가까운 거리 (마디마다 n 점으로 나눠 봄, mm)."""
    t = np.linspace(0.0, 1.0, n)[:, None]
    pa, pb = (np.vstack([p[i] + (p[i + 1] - p[i]) * t for i in range(len(p) - 1)]) for p in (a, b))
    return float(np.min(np.linalg.norm(pa[:, None] - pb[None], axis=2)))


def crosses_split(arm_id: str, tips) -> bool:
    """손끝 점들 중 다른 팔 쪽 (경계 x ARM_SPLIT_X_MM 너머) 이 있는가."""
    left = pk._pan_xy(arm_id)[0] < ARM_SPLIT_X_MM
    return any(float(p[0]) > ARM_SPLIT_X_MM if left else float(p[0]) < ARM_SPLIT_X_MM for p in tips)


def line_crosses(arm_id: str, q: Sequence[float]) -> bool:
    """팔 뼈대 (손끝만이 아니라 팔꿈치 · 손목까지) 가 다른 팔 쪽으로 넘어가 있는가."""
    return crosses_split(arm_id, arm_line(arm_id, q))


def on_user_side(arm_id: str, tip_mm, zones: hz.Zones | None = None) -> bool:
    """손끝이 사람 구역 · 건넴 띠 쪽에 나가 있는가 (복귀 범위의 사람 쪽 끝보다 앞)."""
    env = envelope(arm_id, zones)
    return env is not None and float(tip_mm[1]) < env[1][0] - motion.AREA_MARGIN_MM


def _clear_of(arm_id: str, qs, other_id: str, other_q) -> str:
    """arm_id 가 qs 를 지나는 동안 가만히 있는 other 와 ARM_GAP_MM 이상 떨어지나. 아니면 이유."""
    line = arm_line(other_id, other_q)
    start = lines_gap(arm_line(arm_id, qs[0]), line)
    need = min(ARM_GAP_MM, start - ARM_GAP_SLACK_MM)
    low = min(lines_gap(arm_line(arm_id, q), line) for q in qs)
    if low >= need:
        return ""
    return f"돌아오는 길이 다른 팔에서 {low:.0f}mm 까지 가까워집니다 (기준 {need:.0f}mm)"


def return_order(plans: dict, starts: dict, unknown=()) -> list[tuple[str, ...]]:
    """같이 돌아올 팔들의 차례 — [(같이 움직일 팔들), ...]. 어느 차례도 안 되면 ValueError.

    plans: {팔 id: 이번에 움직일 계획}. starts: {팔 id: 지금 관절} — 안 움직이는 팔도 넣는다.
    모두 제 쪽에서만 움직이면 예전처럼 한꺼번에 같이 간다 (범위가 겹치지 않음). 경계 x 300 을 넘어간
    팔이 하나라도 있으면 한 팔씩, 움직이는 팔이 서 있는 팔의 뼈대와 떨어지는 차례로 간다.
    unknown: 자리를 믿을 수 없는 팔 (연결 안 됨 · 못 읽음 · 이 작업이 잡지 않아 움직일 수 있음) —
    넘어간 팔이 있으면 거절.
    """
    paths, over = {}, set()
    for a, plan in plans.items():
        qs, cur = [np.asarray(starts[a][:5], float)], starts[a]
        for st in plan.steps:
            qs += motion.path_qs(cur[:5], st.joints[:5])
            cur = st.joints
        paths[a] = qs
        if any(line_crosses(a, q) for q in qs):
            over.add(a)
    for a, q in starts.items():  # 안 움직이는 팔이 넘어와 있을 때
        if a not in plans and line_crosses(a, q):
            over.add(a)
    if not over:
        return [tuple(plans)]
    if unknown:
        names = ", ".join(sorted(unknown))
        raise ValueError(
            f"다른 팔 쪽에 넘어와 있는데 {names} 위치를 모릅니다 (연결 안 됨 · 다른 일을 하는 중)"
        )
    why = ""
    for order in itertools.permutations(plans):
        now, bad = {a: list(q[:5]) for a, q in starts.items()}, ""
        for a in order:
            for b, q in now.items():
                if b != a and not bad:
                    bad = _clear_of(a, paths[a], b, q)
            if bad:
                break
            now[a] = list(paths[a][-1])
        if not bad:
            return [(a,) for a in order]
        why = why or bad
    raise ValueError(f"{why} — 손이나 원격조작으로 팔을 떼어 주세요")


def plan_standby(
    tip: Callable,
    start: Sequence[float],
    goal_mm: Sequence[float],
    area,
    limits=motion.JOINT_LIMITS,
    *,
    env,
    obstacle_top_mm: float = STANDING_TOP_MM,
    arm_id: str | None = None,
    roll: float | None = None,
    close_pct: float | None = None,
    anywhere: bool = False,
    start_env=None,
    frame: Callable | None = None,
) -> motion.Plan:
    """지금 관절 6개(집게 포함) → 대기 자세 한 걸음. 못 쓰면 ValueError (이유를 담아).

    anywhere: 참이면 (arm_id 도 줄 때) 이 길이 안 될 때 어디서든 돌아오는 길 (far_plan) 을 쓴다.
    start_env: far_plan 만 준다 — 이미 높이 든 자리에서 잇는 길의 출발 · 길 범위 (env 대신).
    frame: 관절 → 집게 축 (Kinematics.frame) — anywhere 길의 높이를 가장 낮은 손가락으로 잴 때.

    env: 복귀 범위 (envelope). 지금 손끝 · 지나는 길 모두 그 안이어야 한다. None 이면 거절.
    arm_id 를 주고 지금 팔이 접힌 자세(folded)면 출발 · 길 범위를 fold_envelope 로 넓힌다.
    obstacle_top_mm: 매트 위 가장 높은 물체 꼭대기 — 길의 바닥 기준 (path_floor).
    roll: 대기 자세의 손목 돌림 (관절 5, 도). None 이면 지금 손목 그대로.
    close_pct: 빈 집게 닫은 값. 주면 도착 뒤 빈 집게 닫기 걸음 (shut_steps). 가는 동안 집게는
    지금 그대로 (열거나 닫지 않음).
    """
    if anywhere and arm_id is not None:

        def near(q, start_env=None):
            return plan_standby(
                tip,
                q,
                goal_mm,
                area,
                limits,
                env=env,
                obstacle_top_mm=obstacle_top_mm,
                arm_id=arm_id,
                roll=roll,
                close_pct=close_pct,
                start_env=start_env,
            )

        return far_plan(tip, start, near, limits, env, arm_id, obstacle_top_mm, frame)
    x, y, z = (float(v) for v in goal_mm[:3])
    if not all(math.isfinite(v) for v in (x, y, z)):
        raise ValueError("준비 자세: 숫자가 아닙니다")
    if area is not None and not motion.inside(area, x, y, motion.AREA_MARGIN_MM):
        raise ValueError(f"준비 자세 ({x:.0f}, {y:.0f}) 가 확인 범위 밖")
    if env is None:
        raise ValueError("이 팔은 준비 자세로 옮길 복귀 범위가 없습니다")
    p0 = [float(v) for v in tip(start)[:3]]
    fold = arm_id is not None and folded(tip, start, arm_id)
    if start_env is not None:
        env = start_env
    elif arm_id is not None:
        env = start_envelope(tip, start, arm_id, env)
    if not can_start(tip, start, env):
        raise ValueError(
            f"지금 손끝 ({p0[0]:.0f}, {p0[1]:.0f}) 이 대기 이동 범위 밖입니다 (사람 구역 · "
            "건넴 띠 · 다른 팔 쪽) — 원격조작이나 손으로 팔을 매트 로봇 쪽 위로 옮겨 주세요"
        )
    need = path_floor(obstacle_top_mm)
    grip = float(start[motion.GRIPPER])  # 가는 동안 집게 그대로 (닫기는 도착 뒤 shut_steps)
    # 접힌 자세에서 낮게 출발하면 먼저 그 자리에서 들어 올린 뒤 옮긴다 (plan_fold 의 반대)
    up = fold_up(tip, start, need, limits) if fold else None
    # 손목 돌림: 들어 올리는 걸음은 손목 그대로 (그 자리 들기), 옮기는 걸음에서 roll 로 돌린다.
    # 돌린 손목에서 손끝을 다시 맞추므로 손끝이 roll 에 따라 달라져도 목표에 간다
    seed = with_roll(start if up is None else up, roll, limits)
    q = motion.reach_pose(tip, seed, (x, y, z), limits)
    legs = [(start, up), (up, q)] if up is not None else [(start, q)]
    steps, lows = [], []
    for i, (a, b) in enumerate(legs):
        lift = i == 0 and up is not None
        # 접힌 자리에서 들어 올리는 걸음: 그 자리 (계획 손끝) 에서 옆으로 벗어나지 않고
        # (corridor_tip) 바닥 = 계획 출발 높이 − LIFT_SAG_MM 고정. 실제 출발점이 밀려 있어도
        # 낮은 높이로 매트 쪽을 지나지 않는다 (Codex 12/08 3차).
        step_tip = corridor_tip(tip, p0[:2]) if lift else None
        pts = motion.path_tips(step_tip or tip, a, b)
        # 들기가 없는 한 걸음만 "지금보다 더 내려가지 않음" (이미 처진 팔, R-standby).
        # 들어 올린 뒤 매트를 가로지르는 걸음은 기준을 낮추지 않는다 (Codex 12/08 2차)
        rel = i == 0 and up is None
        if lift:
            floor = min(need, p0[2] - LIFT_SAG_MM)
        else:
            floor = min(need, float(pts[0][2])) if rel else need
        bad = motion.area_problem(pts, env) or motion.floor_problem(pts, floor)
        if bad:
            raise ValueError(f"지금 자세→준비 자세: {bad}")
        lows.append(min(float(p[2]) for p in motion.path_tips(tip, a, b)))
        steps.append(
            motion.Step(
                STEP_NAME,
                (*[float(v) for v in b[:5]], grip),
                guard_area=env,
                guard_floor_mm=floor if lift else need,
                guard_tip=step_tip,
                guard_floor_rel=rel,
            )
        )
    open_g = empty_open_pct(arm_id)
    shut = shut_steps(start, steps[-1], close_pct, open_g, tip, ARRIVE_TOL_MM)
    steps += shut
    notes = [
        f"지금 손끝 ({p0[0]:.0f}, {p0[1]:.0f}, {p0[2]:.0f}) → 준비 자세 ({x:.0f}, {y:.0f}, {z:.0f})"
        f" · 가장 낮은 곳 {min(lows):.0f}mm (기준 {need:.1f}mm)"
        + (" · 접힌 자세에서 출발" if fold else "")
        + (f" · 먼저 {need + FOLD_LIFT_MM:.0f}mm 까지 들어 올림" if up is not None else "")
        + _roll_note(start, roll)
        + _grip_note(start, shut, close_pct, open_g)
    ]
    return motion.Plan(steps, notes)


def _roll_note(start: Sequence[float], roll: float | None) -> str:
    if roll is None:
        return ""
    return f" · 손목 {float(start[4]):.0f}° → {float(roll):.0f}°"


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
    roll: float | None = None,
    close_pct: float | None = None,
    anywhere: bool = False,
    path_ok: Callable[[Sequence[float], motion.Plan], str] | None = None,
) -> SkillResult:
    """팔 하나를 대기 자세로 옮긴다. 결과는 Skill 과 같은 SkillResult.

    SUCCESS (다시 읽은 손끝이 대기 자세 ARRIVE_TOL_MM 안) ·
    FAILED (OUT_OF_REACH: 출발 · 길 · 자세가 기준 밖, 팔 안 움직임) ·
    HOLD (ESTOP: 정지 · 모터 위험 / STATE_INVALID: 관절 읽기 · 통신 실패 · 도착 확인 실패).
    끝까지 못 갔는데 정지 명령이 실패했으면 observations["stop_failed"] (부르는 쪽이 모두 정지).
    obstacle_top_mm: 매트 위 가장 높은 물체 꼭대기. 모르면 세운 조각 높이 (기본).
    roll: 손목 돌림 (관절 5, 도, config wrist_roll). 주면 도착 때 관절 5 도 본다.
    close_pct: 빈 집게 닫은 값 (empty_close_pct). 주면 가며 집게를 닫고 도착 때 닫혔는지 본다.
    anywhere: 제 구역 밖에서도 돌아온다 (far_plan, config fold_anywhere).
    path_ok(지금 관절, 계획): 이번에 정말 갈 길을 움직이기 직전에 한 번 더 본다 (다른 팔과의 거리).
      안 되는 까닭을 돌려주면 움직이지 않는다.
    """
    t0 = clock()
    obs: dict = {"arm": arm_id, "goal_mm": [float(v) for v in goal_mm[:3]]}
    if roll is not None:
        obs["roll_deg"] = float(roll)
    if close_pct is not None:
        obs["close_pct"] = float(close_pct)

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
            k.tip,
            start,
            goal_mm,
            area,
            k.limits,
            env=env,
            obstacle_top_mm=obstacle_top_mm,
            arm_id=arm_id,
            roll=roll,
            close_pct=close_pct,
            anywhere=anywhere,
            frame=getattr(k, "frame", None),
        )
        if path_ok is not None and (bad := path_ok(start, plan)):
            raise ValueError(bad)
    except ValueError as e:
        return result("FAILED", "OUT_OF_REACH", reason=f"준비 자세로 못 감: {e}")
    return _run(
        arm,
        k,
        area,
        plan,
        obs,
        result,
        cancelled,
        danger,
        speed_pct,
        "준비 자세",
        roll=roll,
        close_pct=close_pct,
    )


def at_joints(q: Sequence[float] | None, goal: Sequence[float]) -> bool:
    """관절 5개가 모두 goal 에서 FOLD_JOINT_TOL_DEG 안인가 (접힌 자세 도착 · 이미 접힘)."""
    if q is None:
        return False
    pairs = zip(q[:5], goal[:5], strict=False)
    return all(abs(float(a) - float(b)) <= FOLD_JOINT_TOL_DEG for a, b in pairs)


def _run(
    arm,
    k,
    area,
    plan,
    obs,
    result,
    cancelled,
    danger,
    speed_pct,
    where: str,
    joints_goal=None,
    tol: float = ARRIVE_TOL_MM,
    roll: float | None = None,
    close_pct: float | None = None,
) -> SkillResult:
    """계획 한 벌 실행 → 다시 읽은 손끝이 obs["goal_mm"] 에서 ARRIVE_TOL_MM 안이면 SUCCESS.

    joints_goal 을 주면 관절 5개도 at_joints 로 본다 (손끝만 맞고 손목이 돈 자세를 거름).
    tol: 손끝 도착 기준 (mm).
    roll: 주면 관절 5 (손목 돌림) 도 그 값에서 FOLD_JOINT_TOL_DEG 안이어야 도착이다.
    close_pct: 빈 집게 닫기값 (닫기 걸음은 계획에 이미 있다 — shut_steps). 닫기 걸음에서 다 안
      닫히면 (끼임) execute 가 GRIP_BLOCKED 로 세운다 → HOLD.
    취소 (cancelled) 는 걸음 사이 · 집게를 기다리는 동안에도 danger 와 함께 본다 (Codex 12/09 F5).
    """
    if cancelled():
        return result("HOLD", "ESTOP", reason="시작 전에 정지됨")
    d = danger(arm)
    # 무엇이 세웠나 (B5): 부르는 쪽 취소(cancel)만으로 섰을 때만 observations["stop_cause"] =
    # "cancel" 과 선 직후 관절(stop_joints)을 남긴다. 모터 위험 · 길 검사 · 그 밖의 정지는 남기지
    # 않는다 — 같은 ESTOP 상태라도 이어 움직여도 되는 정지가 아니다
    cause = {"v": ""}

    def check() -> str:
        bad = d()
        if bad:
            cause["v"] = "danger"
            return bad
        if cancelled():
            cause["v"] = cause["v"] or "cancel"
            return "정지됨 (취소)"
        return ""

    base_guard = motion.step_guard(k.tip, area)

    def guard(*a, **kw) -> str:
        bad = base_guard(*a, **kw)
        if bad:
            cause["v"] = cause["v"] or "guard"
        return bad

    def mark_cancel() -> None:
        # hub 가 팔을 세우면(arm.stop) 걸음이 check 전에 ESTOP 으로 끝날 수 있다 — 모터 위험 ·
        # 길 검사로 선 것이 아니고 취소가 걸려 있으면 취소로 선 것이다
        if not cause["v"] and cancelled():
            cause["v"] = "cancel"
        if cause["v"] != "cancel" or "stop_failed" in obs:
            return
        obs["stop_cause"] = "cancel"
        try:
            q = arm.read_joints()
        except Exception:
            q = None
        if q:
            obs["stop_joints"] = [float(v) for v in q]

    try:
        # 열기 · 닫기 (close · open) 걸음은 없다. 빈 집게 닫기 (shut) 는 걸음에 적힌 값을 쓴다
        r = motion.execute(
            arm,
            plan,
            speed_pct,
            0.0,
            100.0,
            check,
            guard=guard,
        )
    except Exception as e:  # 통신 오류 등 — 팔을 세우고 사람 확인
        _stop(arm, obs)
        return result("HOLD", "STATE_INVALID", error=f"{type(e).__name__}: {e}")
    obs.update(run_status=r.status, run_at=r.at, run_message=r.message, notes=plan.notes)
    if r.stop_failed:
        # 걸음 중 세우며 보낸 첫 정지 명령이 실패했다 — 두 번째 정지가 돼도 남긴다 (Codex B5-F1)
        obs["stop_failed"] = r.stop_failed
    if r.status != "DONE":
        _stop(arm, obs)  # 정지 결과를 남긴다 (F2)
        if r.status == "ESTOP":
            mark_cancel()
            return result("HOLD", "ESTOP", reason=r.message or "정지")
        if r.status == "GRIP_BLOCKED":
            return result(
                "HOLD",
                "STATE_INVALID",
                reason=(
                    f"{where}에서 집게가 다 닫히지 않았어요 — 조각 등이 끼었을 수 있어요. "
                    f"집게를 확인해 주세요 ({r.message})"
                ),
            )
        return result("HOLD", "STATE_INVALID", reason=r.message or r.status)
    if cancelled():
        cause["v"] = cause["v"] or "cancel"
        mark_cancel()  # 명령은 다 갔지만 도착 확인 전 — 선 자리를 남긴다
        return result("HOLD", "ESTOP", reason="정지됨 (취소)")
    now = arm.read_joints()  # 명령이 끝났다 ≠ 도착했다 (F4)
    if now is None:
        return result("HOLD", "STATE_INVALID", reason="끝난 뒤 관절 읽기 실패 — 도착 확인 못 함")
    got = [float(v) for v in k.tip(now)[:3]]
    off = math.dist(got, obs["goal_mm"])
    obs["arrived_mm"] = [round(v, 1) for v in got]
    if not off <= tol:
        return result(
            "HOLD",
            "STATE_INVALID",
            reason=f"{where}에서 {off:.0f}mm 떨어져 멈췄어요 (기준 {tol:.0f}mm)",
        )
    if joints_goal is not None and not at_joints(now, joints_goal):
        obs["arrived_joints"] = [round(float(v), 1) for v in now[:5]]
        return result(
            "HOLD",
            "STATE_INVALID",
            reason=f"{where} 관절과 {FOLD_JOINT_TOL_DEG:.0f}도 넘게 달라요",
        )
    if roll_off(now, roll):
        obs["arrived_roll_deg"] = round(float(now[4]), 1)
        return result(
            "HOLD",
            "STATE_INVALID",
            reason=(
                f"{where} 손목 돌림이 {float(now[4]):.0f}도예요 "
                f"(설정 {float(roll):.0f}도, 기준 {FOLD_JOINT_TOL_DEG:.0f}도)"
            ),
        )
    return result("SUCCESS", None)


# ---------------- 접힌 자세로 (12/08) ----------------
# 일을 마치면 팔을 시작할 때와 같은 접힌 자세로 돌려 둔다 (위 카메라가 마커를 다 보게).
# 접힌 자세는 config fold 의 관절 5개 (도, 집게 빼고) — 손끝 좌표가 아니라 관절 그대로 돌아간다.
FOLD_STEP_NAME = "접힌 자세로"
# 접기를 묻는 말 (말 전체가 이 중 하나 — 띄어쓰기 · 문장부호 · 부르는 말 무시).
# "정리해 줘" 는 조각 정리 명령이라 넣지 않는다.
_FOLD_ENDS = ("", "줘", "줘요", "주세요")
FOLD_WORDS = frozenset(
    {f"{w}{e}" for w in ("팔접어", "팔들접어", "팔다접어", "팔을접어", "접어") for e in _FOLD_ENDS}
    | {
        "다끝났어",
        "다끝났어요",
        "작업끝났어",
        "작업끝났어요",
        "끝났어",
        "끝났어요",
        "오늘은여기까지",
        "오늘은여기까지야",
        "오늘은여기까지할게",
        "오늘은여기까지할게요",
    }
)


def is_fold_request(text: str, wake_words: Sequence[str] = ()) -> bool:
    """ "팔 접어 줘" · "다 끝났어" · "오늘은 여기까지" 류의 말인가 (말 전체가 정한 문구)."""
    t = "".join(ch for ch in (text or "").lower() if ch.isalnum())
    for w in sorted(("".join(c for c in w.lower() if c.isalnum()) for w in wake_words), key=len)[
        ::-1
    ]:
        if w and t.startswith(w):
            t = t[len(w) :]
            break
    return t in FOLD_WORDS


FOLD_LOW_MARGIN_MM = 5.0  # 받침 구역 바닥 = 접힌 자세 손끝 높이 − 이 값
# 접힌 자세 손끝의 절대 최저 높이 (설정값과 상관없이). 이보다 낮은 접힌 자세는 거절 —
# 책상을 누르는 값을 잘못 넣어도 그대로 가지 않게 (Codex 12/08 F3). 받침 구역 길 바닥도
# FOLD_MIN_Z_MM − FOLD_LOW_MARGIN_MM 아래로는 내려가지 않는다.
FOLD_MIN_Z_MM = 10.0
# 접힌 자세 도착 · 이미 접힘 (손끝 설정일 때) 기준. 쉬는 자리라 대기 자세(ARRIVE_TOL_MM)보다
# 넓다 — 12/08 실물: 팔 2 가 닿은 것 없이 15mm 덜 접힌 채 멈춤 (접힌 자세 근처 모터 처짐).
FOLD_ARRIVE_TOL_MM = 30.0
FOLD_JOINT_TOL_DEG = 8.0  # 접힌 자세에 왔다 · 이미 접혀 있다: 관절 5개가 모두 이만큼 안


def base_zone(arm_id: str, env):
    """낮게 지나도 되는 받침 구역 판정 함수 (x, y) → bool.

    받침 축에서 FOLD_RADIUS_MM 안이고 복귀 범위 env 의 뒤 끝(y1) + AREA_MARGIN_MM 보다 뒤쪽.
    그 밖 (매트 가장자리 · 옆 · 마커 자리 등) 은 모두 매트로 보고 매트 기준 높이를 지킨다 (F2).
    """
    bx, by = pk._pan_xy(arm_id)
    back = env[1][1] + motion.AREA_MARGIN_MM

    def f(x: float, y: float) -> bool:
        return y > back and math.hypot(x - bx, y - by) <= FOLD_RADIUS_MM

    return f


def zoned_tip(tip: Callable, in_base: Callable, need: float, low: float) -> Callable:
    """길 높이 기준을 자리마다 다르게 보는 손끝 함수.

    받침 구역 (in_base(x, y) 참) 에서만 높이를 need − low 만큼 올려 돌려주고, 그 밖은 그대로.
    그래서 한 기준 need 로 검사하면 매트 · 그 밖은 need 이상, 받침 구역(조각이 없는 곳)만
    low 이상이면 된다. 계획 검사와 걸음 직전 검사(guard_tip)가 같은 함수를 쓴다.
    """
    lift = max(0.0, float(need) - float(low))

    def f(q):
        p = np.array(tip(q), dtype=float)
        if in_base(float(p[0]), float(p[1])):
            p[2] += lift
        return p

    return f


# 들어 올릴 높이 = 매트 위 기준 + 이 값. 처짐(12/04 팔 2 15mm) 여유 — 들어 올린 뒤 걸음은
# 매트 위 기준을 그대로 지키므로 (guard_floor_rel 끔) 처져도 기준 위에 있게.
FOLD_LIFT_MM = 20.0


LIFT_SAG_MM = 5.0  # 들어 올리는 걸음: 계획한 출발 높이보다 이만큼 낮아도 된다 (읽기 흔들림)
CORRIDOR_DROP_MM = 1000.0  # corridor_tip: 옆으로 벗어난 점의 높이를 이만큼 깎아 바닥 검사에 걸리게


def corridor_tip(tip: Callable, spot_xy) -> Callable:
    """들어 올리는 걸음용 손끝 함수: 출발 자리 (spot_xy) 에서 수평 motion.CORRIDOR_MM / 2 넘게
    벗어난 점은 높이를 CORRIDOR_DROP_MM 깎아 돌려준다.

    계획 검사와 걸음 직전 검사(guard_tip)가 같은 함수를 쓰므로, 실제 출발점이 계획 때와
    달라 들어 올리며 옆으로 움직이게 되면 실행 직전에 바닥 검사로 막힌다 (Codex 12/08 F4).
    출발 자리는 계획 때 손끝 — 실제 출발점이 그 자리에서 벗어나 있으면 첫 점부터 걸린다.
    """
    sx, sy = float(spot_xy[0]), float(spot_xy[1])
    # 반지름 = CORRIDOR_MM 의 절반: 실제 출발점 · 지나는 점이 모두 계획 자리에서 이 안이면
    # 실제 출발점에서 지나는 점까지도 CORRIDOR_MM 안이다 (삼각부등식, Codex 12/08 3차 F4)
    r = motion.CORRIDOR_MM / 2

    def f(q):
        p = np.array(tip(q), dtype=float)
        if math.hypot(p[0] - sx, p[1] - sy) > r:
            p[2] -= CORRIDOR_DROP_MM
        return p

    return f


def fold_up(tip: Callable, q: Sequence[float], need: float, limits=motion.JOINT_LIMITS):
    """그 자리 (손끝 x · y 그대로) 에서 매트 위 기준 need + FOLD_LIFT_MM 까지 들어 올린 관절 5개.

    이미 그만큼 높으면 None (들 필요 없음). 못 가면 ValueError.
    """
    x, y, z = (float(v) for v in tip(q)[:3])
    up_z = float(need) + FOLD_LIFT_MM
    if z >= up_z:
        return None
    return [float(v) for v in motion.reach_pose(tip, q, (x, y, up_z), limits)[:5]]


def fold_target(
    tip: Callable,
    start: Sequence[float],
    fold,
    limits=motion.JOINT_LIMITS,
    roll: float | None = None,
) -> list:
    """설정한 접힌 자세 → 관절 5개.

    관절 5개면 그대로 (손목 돌림도 이미 들어 있으므로 roll 은 안 씀). 손끝 [x, y, z]
    (mm, 설정 탭 [지금 자세 기록] 이 보여 주는 값) 면 지금 자세에서 출발하는 역기구학
    (reach_pose)으로 그 손끝에 가는 관절을 구한다. roll 이 있으면 관절 5 를 그 값으로 두고 푼다.

    reach_pose 는 출발점 근처만 찾는 지역 탐색이라 먼 자세 (받침에 누운 자세 등) 에서 출발하면
    못 풀 수 있다 (12/09 실물). 그러면 반듯한 자세 (관절 1~4 = 0, 0, 0, 90 · 관절 5 는 지금 값
    또는 roll — roll 이 없을 때 손목을 0 으로 돌리지 않게) 에서
    한 번 더 푼다. 그 해도 plan_fold 의 관절 범위 · 받침 거리 · 바닥 · 길 검사를 그대로 거친다.
    둘 다 못 풀면 첫 실패 (지금 자세 출발) 의 ValueError.
    """
    vals = [float(v) for v in fold]
    if len(vals) not in (3, 5) or not all(math.isfinite(v) for v in vals):
        raise ValueError("접힌 자세는 손끝 [x, y, z] 또는 관절 5개 숫자여야 합니다")
    if len(vals) == 5:
        return vals
    seed = with_roll(start, roll, limits)
    try:
        q = motion.reach_pose(tip, seed, tuple(vals), limits)
    except ValueError as first:
        plain = [0.0, 0.0, 0.0, 90.0, seed[4]]  # seed[4] 는 이미 roll 이 들어간 관절 5
        try:
            q = motion.reach_pose(tip, plain, tuple(vals), limits)
        except ValueError:
            raise first from None
        # 관절 5 가 범위 밖이라 reach_pose 가 잘랐으면 손목을 돌리는 해 — 다시 푼 해로는 쓰지 않는다
        if float(q[4]) != float(plain[4]):
            raise first from None
    return [float(v) for v in q[:5]]


def at_fold(
    tip: Callable,
    q: Sequence[float] | None,
    fold,
    roll: float | None = None,
    close_pct: float | None = None,
) -> bool:
    """지금 접힌 자세에 있나: 관절 5개 설정이면 at_joints, 손끝 설정이면 FOLD_ARRIVE_TOL_MM 안.

    손끝 설정에 roll 이 있으면 관절 5 도 roll 에서 FOLD_JOINT_TOL_DEG 안이어야 한다
    (손목이 돌아간 채 접혀 있으면 다시 접을 대상).
    close_pct 를 주면 집게도 닫혀 있어야 한다 (grip_open 이 아님 — 열린 채 접혀 있으면 다시 접기).
    """
    if q is None:
        return False
    if grip_open(q, close_pct):
        return False
    if len(fold) == 5:
        return at_joints(q, fold)
    near = math.dist([float(v) for v in tip(q)[:3]], [float(v) for v in fold])
    return near <= FOLD_ARRIVE_TOL_MM and not roll_off(q, roll)


def fold_approach(
    tip: Callable,
    start: Sequence[float],
    arm_id: str,
    obstacle_top_mm: float,
    limits=motion.JOINT_LIMITS,
    zones: hz.Zones | None = None,
    frame: Callable | None = None,
    start_area=None,
) -> motion.Approach | None:
    """접힌 자세에서 준비 자세를 거치지 않고 바로 집으러 갈 때의 앞부분 (결정 4, 12/12).

    쓰는 때: 지금 팔이 접힌 자세 (folded) 이거나, 출발 범위 (start_area ± AREA_MARGIN_MM) 밖이면서
    받침 둘레 범위 (fold_envelope) 안일 때 — 높이 지나다 손 때문에 선 자리에서 이어 갈 때
    (Codex 12/13 F3, "어디에 있든 그 자리에서 들기 → 높은 곳에서 이동"). 그 밖이면 None —
    집기 계획은 예전 그대로 출발한다 (범위 안이면 그냥 출발, 범위 밖이면 StartOutsideArea).
    길 모양 (사람처럼): 그 자리에서 펴며 높이 들기 → 높은 곳으로 A 바로 위까지 → A 위 통로에서만
    내려오기 (뒤의 둘은 motion.join_approach). 높이 지나는 길의 바닥 = PASS_OVER_MM (세운 L 위)
    과 path_floor (본 것 중 가장 높은 물체 위) 중 높은 쪽.
    들기: plan_standby 의 첫 걸음과 같은 기준으로 그 자리에서 수직으로, 바닥 + FOLD_LIFT_MM 까지,
    옆으로 벗어나지 않게 (corridor_tip), 바닥 = 지금 높이 − LIFT_SAG_MM. 이미 그만큼 높으면 드는
    걸음 없음. 지나도 되는 범위 = fold_envelope (받침 둘레 + 복귀 범위, 사람 쪽은 넓히지 않음).
    obstacle_top_mm: 매트 위 가장 높은 물체 꼭대기 (모르면 부르는 쪽이 세운 조각 높이로).
    들 수 없으면 ValueError.
    """
    env = envelope(arm_id, zones)
    if env is None:
        return None
    wide = fold_envelope(arm_id, env)
    p0 = [float(v) for v in tip(start)[:3]]
    if not folded(tip, start, arm_id, zones):
        if start_area is None or motion.inside(start_area, p0[0], p0[1], motion.AREA_MARGIN_MM):
            return None
        # 지나는 길 검사 (area_problem · step_guard) 와 같은 여유 (Codex 12/13 F3)
        if not motion.inside(wide, p0[0], p0[1], motion.AREA_MARGIN_MM):
            return None
    need = max(PASS_OVER_MM, path_floor(obstacle_top_mm))
    grip = float(start[motion.GRIPPER]) if len(start) > motion.GRIPPER else None
    # 높이는 가장 낮은 손가락 끝으로 잰다 (집게가 기울면 가운데보다 낮다, Codex 12/13 F2)
    low = None if frame is None else motion.finger_low_tip(tip, frame)
    up = fold_up(low or tip, start, need, limits)
    steps: list[motion.Step] = []
    if up is not None:
        if grip is None:
            raise ValueError("접힌 자세에서 들기: 집게 값을 모릅니다")
        lift_tip = corridor_tip(tip, p0[:2])
        floor = min(need, p0[2] - LIFT_SAG_MM)
        pts = motion.path_tips(lift_tip, start, up)
        bad = motion.area_problem(pts, wide) or motion.floor_problem(pts, floor)
        if bad:
            raise ValueError(f"접힌 자세에서 들기: {bad}")
        steps.append(
            motion.Step(
                motion.APPROACH_STEP_NAME,
                (*[float(v) for v in up[:5]], grip),
                guard_area=wide,
                guard_floor_mm=floor,
                guard_tip=lift_tip,
            )
        )
    from_q = tuple(float(v) for v in (start if up is None else up)[:5])
    return motion.Approach(
        tuple(steps), from_q, wide, need, (p0[0], p0[1], p0[2]), grip, limits, low
    )


def plan_fold(
    tip: Callable,
    start: Sequence[float],
    fold_q: Sequence[float],
    limits=motion.JOINT_LIMITS,
    *,
    env,
    arm_id: str,
    obstacle_top_mm: float = STANDING_TOP_MM,
    roll: float | None = None,
    close_pct: float | None = None,
    anywhere: bool = False,
    start_env=None,
    frame: Callable | None = None,
) -> motion.Plan:
    """지금 관절 6개 → 접힌 자세 (관절 5개 또는 손끝 [x, y, z], fold_target). 못 쓰면 ValueError.

    anywhere: 참이면 아래 길이 안 될 때 어디서든 돌아오는 길 (far_plan) 을 쓴다 (12/13).
    start_env: far_plan 만 준다 — 이미 높이 든 자리에서 잇는 길의 출발 범위.
    frame: plan_standby 와 같음.

    roll: 손끝 설정일 때 접힌 자세의 손목 돌림 (관절 5, 도). 관절 5개 설정이면 안 쓴다.
    close_pct: 빈 집게 닫은 값. 주면 도착 뒤 빈 집게 닫기 걸음 (plan_standby 와 같음).

    - 접힌 자세는 받침 축에서 FOLD_RADIUS_MM 안이어야 한다 (folded).
    - 지금 손끝은 복귀 범위 안이거나 이미 접힌 자리 (can_start).
    - 길: fold_envelope 안 · 매트 쪽은 path_floor(obstacle_top_mm) 위 · 받침 둘레는 접힌 자세
      손끝 높이 − FOLD_LOW_MARGIN_MM 위 (zoned_tip). 집게는 close_pct 없으면 그대로.
    """
    if env is None:
        raise ValueError("이 팔은 복귀 범위가 없습니다")
    if anywhere:

        def near(q, start_env=None):
            return plan_fold(
                tip,
                q,
                fold_q,
                limits,
                env=env,
                arm_id=arm_id,
                obstacle_top_mm=obstacle_top_mm,
                roll=roll,
                close_pct=close_pct,
                start_env=start_env,
            )

        return far_plan(tip, start, near, limits, env, arm_id, obstacle_top_mm, frame)
    target = fold_target(tip, start, fold_q, limits, roll)
    lo, hi = limits
    for i, v in enumerate(target):
        if not lo[i] <= v <= hi[i]:
            raise ValueError(f"접힌 자세 관절 {i + 1} 값 {v:.1f} 이 움직일 수 있는 범위 밖입니다")
    if not folded(tip, target, arm_id):
        raise ValueError(
            f"설정한 접힌 자세가 받침 가까이(받침 축에서 {FOLD_RADIUS_MM:.0f}mm 안)가 아닙니다"
        )
    p0 = [float(v) for v in tip(start)[:3]]
    if not (
        can_start(tip, start, env, arm_id)
        if start_env is None
        else motion.inside(start_env, p0[0], p0[1], motion.AREA_MARGIN_MM)
    ):
        raise ValueError(
            f"지금 손끝 ({p0[0]:.0f}, {p0[1]:.0f}) 이 이동 범위 밖입니다 (사람 구역 · "
            "건넴 띠 · 다른 팔 쪽) — 원격조작이나 손으로 팔을 매트 로봇 쪽 위로 옮겨 주세요"
        )
    wide = fold_envelope(arm_id, env) if start_env is None else start_env
    need = path_floor(obstacle_top_mm)
    goal = [float(v) for v in tip(target)[:3]]
    if goal[2] < FOLD_MIN_Z_MM:
        raise ValueError(
            f"설정한 접힌 자세 손끝 높이 {goal[2]:.0f}mm 가 "
            f"최저 {FOLD_MIN_Z_MM:.0f}mm 보다 낮습니다"
        )
    low = min(need, goal[2] - FOLD_LOW_MARGIN_MM)
    gt = zoned_tip(tip, base_zone(arm_id, env), need, low)
    grip = float(start[motion.GRIPPER])  # 가는 동안 집게 그대로 (닫기는 도착 뒤 shut_steps)
    # 지금 손끝이 낮으면 (매트 위에서 처짐 등) 그 자리에서 먼저 들어 올린다 — 낮은 채로
    # 매트 위를 가로지르지 않게 (F4). 들어 올리는 걸음만 출발 높이 − LIFT_SAG_MM 기준.
    # 접힌 자세가 낮으면: 그 자리 위 (need + FOLD_LIFT_MM) 까지 높이를 지키며 가고,
    # 받침 구역에서만 내려간다 — 매트 가장자리를 비스듬히 낮게 지나지 않게
    lift0 = None if gt(start)[2] >= need else fold_up(tip, start, need, limits)
    up = fold_up(tip, target, need, limits)
    way = [start, *([lift0] if lift0 is not None else []), *([up] if up is not None else [])]
    legs = list(zip(way, [*way[1:], target], strict=True))
    steps = []
    for i, (a, b) in enumerate(legs):
        rel = i == 0 and lift0 is not None
        step_tip = corridor_tip(gt, tip(start)[:2]) if rel else gt
        pts = motion.path_tips(step_tip, a, b)
        # 첫 걸음이 들어 올리기면 바닥 = 계획한 출발 높이 − LIFT_SAG_MM (고정값). 실행 직전의
        # "지금보다 더 내려가지 않음" (guard_floor_rel) 은 쓰지 않는다 — 실제 출발점이 옆으로
        # 밀려 corridor_tip 이 깎은 높이를 바닥으로 삼으면 검사가 빠지기 때문 (Codex 12/08 2차).
        floor = min(need, float(pts[0][2]) - LIFT_SAG_MM) if rel else need
        bad = motion.area_problem(pts, wide) or motion.floor_problem(pts, floor)
        if not bad and rel:
            far = max(math.hypot(p[0] - pts[0][0], p[1] - pts[0][1]) for p in pts)
            if far > motion.CORRIDOR_MM / 2:
                bad = (
                    f"들어 올리며 옆으로 {far:.0f}mm 움직입니다 "
                    f"(기준 {motion.CORRIDOR_MM / 2:.0f}mm)"
                )
        if bad:
            raise ValueError(f"지금 자세→접힌 자세: {bad}")
        steps.append(
            motion.Step(
                FOLD_STEP_NAME,
                (*[float(v) for v in b[:5]], grip),
                guard_area=wide,
                guard_floor_mm=floor,
                guard_tip=step_tip,
            )
        )
    open_g = empty_open_pct(arm_id)
    shut = shut_steps(start, steps[-1], close_pct, open_g, tip, FOLD_ARRIVE_TOL_MM)
    steps += shut
    notes = [
        f"지금 손끝 ({p0[0]:.0f}, {p0[1]:.0f}, {p0[2]:.0f}) → 접힌 자세 "
        f"({goal[0]:.0f}, {goal[1]:.0f}, {goal[2]:.0f})"
        + (" · 먼저 그 자리에서 들어 올림" if lift0 is not None else "")
        + (f" · 받침 위 {need + FOLD_LIFT_MM:.0f}mm 에서 내려감" if up is not None else "")
        + f" · 매트 위 기준 {need:.1f}mm · 받침 구역 기준 {low:.1f}mm"
        + (_roll_note(start, roll) if len(fold_q) == 3 else "")
        + _grip_note(start, shut, close_pct, open_g)
    ]
    return motion.Plan(steps, notes)


def go_fold(
    arm,
    arm_id: str,
    fold_q: Sequence[float],
    *,
    cancelled: Callable[[], bool] = lambda: False,
    kinematics: Callable[[str], pk.Kinematics] | None = None,
    danger: Callable[[object], Callable[[], str]] = motion.danger_check,
    clock: Callable[[], float] = time.time,
    speed_pct: float = STANDBY_SPEED_PCT,
    obstacle_top_mm: float = STANDING_TOP_MM,
    zones: hz.Zones | None = None,
    roll: float | None = None,
    close_pct: float | None = None,
    anywhere: bool = False,
    path_ok: Callable[[Sequence[float], motion.Plan], str] | None = None,
) -> SkillResult:
    """팔 하나를 접힌 자세로 옮긴다. 결과 모양 · 정지 · 도착 확인은 go_standby 와 같다.

    roll: 손끝으로 정한 접힌 자세의 손목 돌림 (관절 5개 설정이면 안 씀).
    close_pct: 빈 집게 닫은 값 (go_standby 와 같음).
    anywhere: 제 구역 밖에서도 돌아온다 (far_plan, config fold_anywhere).
    path_ok(지금 관절, 계획): 이번에 정말 갈 길을 움직이기 직전에 한 번 더 본다 (다른 팔과의 거리).
      안 되는 까닭을 돌려주면 움직이지 않는다.
    """
    t0 = clock()
    obs: dict = {"arm": arm_id, "fold": [float(v) for v in fold_q]}
    roll = roll if len(fold_q) == 3 else None  # 관절 5개 설정은 손목 값이 이미 들어 있음
    if roll is not None:
        obs["roll_deg"] = float(roll)
    if close_pct is not None:
        obs["close_pct"] = float(close_pct)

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
        plan = plan_fold(
            k.tip,
            start,
            fold_q,
            k.limits,
            env=envelope(arm_id, zones),
            arm_id=arm_id,
            obstacle_top_mm=obstacle_top_mm,
            roll=roll,
            close_pct=close_pct,
            anywhere=anywhere,
            frame=getattr(k, "frame", None),
        )
        if path_ok is not None and (bad := path_ok(start, plan)):
            raise ValueError(bad)
    except ValueError as e:
        return result("FAILED", "OUT_OF_REACH", reason=f"접힌 자세로 못 감: {e}")
    target = [float(v) for v in plan.steps[-1].joints[:5]]
    obs["goal_mm"] = [float(v) for v in k.tip(target)[:3]]
    # 관절 5개로 정한 접힌 자세만 관절까지 본다 (손끝으로 정했으면 손끝 도착이 기준)
    joints_goal = fold_q if len(fold_q) == 5 else None
    return _run(
        arm,
        k,
        area,
        plan,
        obs,
        result,
        cancelled,
        danger,
        speed_pct,
        "접힌 자세",
        joints_goal,
        tol=FOLD_ARRIVE_TOL_MM,
        roll=roll,
        close_pct=close_pct,
    )


def _stop(arm, obs: dict) -> None:
    """정지 명령. 실패(False · 예외)면 obs["stop_failed"] 에 이유를 남긴다."""
    try:
        ok = arm.stop() is not False
        why = "" if ok else (getattr(arm, "error", "") or "정지 명령을 보내지 못함")
    except Exception as e:
        why = f"{type(e).__name__}: {e}"
    if why:
        obs["stop_failed"] = why


def plan_for(
    kind: str,
    arm,
    arm_id: str,
    target,
    *,
    kinematics: Callable[[str], pk.Kinematics] | None = None,
    obstacle_top_mm: float = STANDING_TOP_MM,
    zones: hz.Zones | None = None,
    roll: float | None = None,
    close_pct: float | None = None,
    anywhere: bool = False,
) -> tuple[list, motion.Plan]:
    """움직이지 않고 지금 자세에서 세운 계획 (지금 관절, Plan). 못 가면 ValueError (팔 이름 · 이유).

    kind: "standby" (target = 손끝 x, y, z) · "fold" (target = config fold 값).
    roll: config wrist_roll (go_standby · go_fold 와 같은 값). close_pct · anywhere 도 같은 값.
    """
    start = arm.read_joints()
    if start is None:
        raise ValueError(f"{arm_id}: 관절 읽기 실패")
    k = (kinematics or pk.real_kinematics)(arm_id)
    env = envelope(arm_id, zones)
    try:
        if kind == "standby":
            plan = plan_standby(
                k.tip,
                start,
                target,
                motion.CHECKED_AREA.get(arm_id),
                k.limits,
                env=env,
                obstacle_top_mm=obstacle_top_mm,
                arm_id=arm_id,
                roll=roll,
                close_pct=close_pct,
                anywhere=anywhere,
                frame=getattr(k, "frame", None),
            )
        else:
            plan = plan_fold(
                k.tip,
                start,
                target,
                k.limits,
                env=env,
                arm_id=arm_id,
                obstacle_top_mm=obstacle_top_mm,
                roll=roll if len(target) == 3 else None,
                close_pct=close_pct,
                anywhere=anywhere,
                frame=getattr(k, "frame", None),
            )
    except ValueError as e:
        where = "준비 자세" if kind == "standby" else "접힌 자세"
        raise ValueError(f"{arm_id}: {where}로 못 감: {e}") from e
    return [float(v) for v in start], plan


def dry_run(kind: str, arm, arm_id: str, target, **kw) -> str | None:
    """plan_for 로 계획만 세워 본다. 못 가면 이유, 갈 수 있으면 None (인자는 plan_for 와 같음).

    여러 팔을 같이 움직이기 전에 모든 팔이 갈 수 있는지 먼저 본다 (하나라도 못 가면 아무도 안 감).
    """
    try:
        plan_for(kind, arm, arm_id, target, **kw)
    except ValueError as e:
        return str(e)
    return None
