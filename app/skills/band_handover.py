"""건넴 띠 건네기 — 다음 조각 집어 들고 기다리기 · 멈춘 손 위에 놓기 (D-14 · D-20, #38).

- `pick_hold`: 수납칸의 조각을 pick_place 와 같이 집게를 수직으로 세워 집고, 쥔 채 들어 올려
  건넴 띠 근처 그 팔 쪽 대기 자리(config/handover_band.yaml wait_mm)로 간다.
  끝나면 조각을 쥔 채 그 자리에 멈춰 있다 (D-20 1-3 "집어 들고 기다리기").
- `hand_over`: 쥔 채 손 위 (손 x · y, 정한 높이 hand_z_mm) 로 가서 집게를 열고 대기 자리로 물러난다.
  건넬 때는 집게가 기울어도 된다 (D-20) → 손끝 위치만 맞추는 계산(motion.reach_pose).
  수직 IK 로는 건넴 띠 위에 닿지 않는다 (12/07 계산).
- 손 높이는 위 카메라로 모른다 → 매트 위 정한 높이로 간다.
- 저속(ArmSetup.speed_pct, 기본 motion.SPEED_PCT)이 기본이고, 걸음마다 지나는 길이 정한 네모 안 ·
  정한 높이 이상인지 다시 본다 (motion.step_guard).
- 정지를 풀지 않는다. 팔은 넘겨받은 것만 쓴다. 손이 띠에 있는지 · 멈췄는지는 부르는 쪽(두뇌)이
  본다 — 이 파일은 계산과 실행만 한다.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import NamedTuple

import numpy as np

from app.core import grasp_config
from app.core.types import ObjectInfo, SkillResult, Slot
from app.skills import grasp, motion
from app.skills import pick_place as pk
from app.skills import wrist_grasp as wg

SETTINGS_PATH = Path(__file__).resolve().parents[2] / "config" / "handover_band.yaml"
Box = tuple[tuple[float, float], tuple[float, float]]


@dataclass(frozen=True)
class Arrival:
    """손바닥 위 그리퍼 도착(hand3_v3)으로 놓을 때의 기준 (config/handover_band.yaml arrival)."""

    grip_near_mm: float = 100.0  # 그리퍼 도착이 놓을 곳에서 이만큼 안이면 이 건네기의 도착
    xy_mm: float = 40.0  # 손끝이 놓을 곳에 이만큼 (수평) · z_mm (높이) 안이어야 연다
    z_mm: float = 30.0
    wait_s: float = 1.5  # 도착을 이만큼 기다려도 안 보이면 놓지 않고 선다
    hold_s: float = 1.0  # 가는 중 손바닥 · 도착이 안 보여도 이만큼은 계속 간다 (가려지는 순간)


@dataclass(frozen=True)
class HandHeightRule:
    """손 높이를 재서 놓기 (config/handover_band.yaml hand_height, 결정 20 · 22)."""

    use: bool = False  # 잰 손 높이로 놓는 높이를 정한다
    side_still: bool = False  # 위에서 손이 가려지면 측면 카메라로 확인한다
    clear_mm: float = 20.0  # 손 윗면과 쥔 조각 가장 낮은 곳 사이
    min_z_mm: float = 100.0  # 놓는 손끝 높이가 이보다 낮아지지 않는다
    max_z_mm: float = 190.0  # 이보다 높아야 하면 놓지 않는다


@dataclass(frozen=True)
class Settings:
    """config/handover_band.yaml 내용."""

    split_x_mm: float
    left_arm: str
    right_arm: str
    still_window_s: float
    still_tol_mm: float
    release_frames: int
    hand_z_mm: float
    release_near_mm: float  # 놓기 전 받을 손이 놓을 곳에서 이만큼 안에 있어야 한다
    wait_mm: Mapping[str, tuple[float, float, float]]
    path_y_mm: tuple[float, float]
    # 위 카메라 손바닥 → 실제로 놓을 곳 (팔마다 dx, dy mm). 손이 매트에서 떠 있어 위 카메라
    # (바닥 기준 보정)가 본 손바닥은 놓을 곳과 어긋난다 (12/11 실측). 없으면 보정 안 함.
    palm_offset_mm: Mapping[str, tuple[float, float]] = field(default_factory=dict)
    arrival: Arrival = Arrival()
    hand_height: HandHeightRule = HandHeightRule()

    def arm_at(self, x_mm: float) -> str:
        """띠의 x 로 고르는 팔 (split_x_mm 이하 = 왼쪽 팔, assembly 와 같은 규칙)."""
        return self.left_arm if x_mm <= self.split_x_mm else self.right_arm

    def palm_target(
        self, x_mm: float, y_mm: float, side_x_mm: float | None = None
    ) -> tuple[float, float]:
        """위 카메라 손바닥 (매트 mm) → 조각을 놓을 곳 (건넬 팔의 palm_offset_mm 을 더함).

        side_x_mm: 팔을 고르는 x — 조립 흐름은 손 중심 x 로 팔을 고르므로 손 중심 x 를 준다
        (손바닥 x 와 손 중심 x 가 split 양쪽에 걸리면 다른 팔 보정이 붙지 않게, Codex R-F4).
        없으면 손바닥 x.
        """
        dx, dy = self.palm_offset_mm.get(
            self.arm_at(x_mm if side_x_mm is None else side_x_mm), (0.0, 0.0)
        )
        return (float(x_mm) + dx, float(y_mm) + dy)

    def side_box(self, arm_id: str, band_x: tuple[float, float]) -> Box:
        """그 팔이 건네러 갈 수 있는 네모: x 는 그 팔 쪽 띠, y 는 path_y_mm."""
        if arm_id == self.left_arm:
            xs = (float(band_x[0]), self.split_x_mm)
        elif arm_id == self.right_arm:
            xs = (self.split_x_mm, float(band_x[1]))
        else:
            raise ValueError(f"건넴 띠에 쓰지 않는 팔: {arm_id}")
        return (xs, self.path_y_mm)


def _num(v, name: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError(f"{name} 는 숫자여야 합니다: {v!r}")
    return float(v)


def settings_from_dict(d) -> Settings:
    """dict → Settings. 빠지거나 틀린 값은 ValueError (기본값으로 조용히 켜지지 않게)."""
    if not isinstance(d, dict):
        raise ValueError("handover_band 설정 맨 위는 묶음이어야 합니다")
    try:
        arms = d["arms"]
        still = d["still"]
        wait = {
            str(a): tuple(_num(v, f"wait_mm.{a}") for v in xyz) for a, xyz in d["wait_mm"].items()
        }
        s = Settings(
            split_x_mm=_num(d["split_x_mm"], "split_x_mm"),
            left_arm=str(arms["left"]),
            right_arm=str(arms["right"]),
            still_window_s=_num(still["window_s"], "still.window_s"),
            still_tol_mm=_num(still["tol_mm"], "still.tol_mm"),
            release_frames=int(_num(d["release_frames"], "release_frames")),
            hand_z_mm=_num(d["hand_z_mm"], "hand_z_mm"),
            release_near_mm=_num(d["release_near_mm"], "release_near_mm"),
            wait_mm=wait,  # type: ignore[arg-type]
            path_y_mm=(
                _num(d["path_y_mm"][0], "path_y_mm"),
                _num(d["path_y_mm"][1], "path_y_mm"),
            ),
            palm_offset_mm=_palm_offsets(d.get("palm_offset_mm")),
            arrival=_arrival(d.get("arrival")),
            hand_height=_hand_height(d.get("hand_height")),
        )
    except (KeyError, TypeError, IndexError) as e:
        raise ValueError(f"handover_band 설정에 없는 · 틀린 값: {e}") from e
    if any(len(v) != 3 for v in s.wait_mm.values()):
        raise ValueError("wait_mm 은 팔마다 [x, y, 높이] 세 값이어야 합니다")
    if s.left_arm == s.right_arm or {s.left_arm, s.right_arm} - set(s.wait_mm):
        raise ValueError("arms.left · arms.right 는 서로 다른 팔이고 wait_mm 에 있어야 합니다")
    if not (s.path_y_mm[0] < s.path_y_mm[1] and s.release_frames >= 1 and s.hand_z_mm > 0):
        raise ValueError("path_y_mm (작은 값 < 큰 값) · release_frames (1 이상) · hand_z_mm 확인")
    if s.still_window_s <= 0 or s.still_tol_mm <= 0 or s.release_near_mm <= 0:
        raise ValueError("still.window_s · still.tol_mm · release_near_mm 은 0 보다 커야 합니다")
    if set(s.palm_offset_mm) - {s.left_arm, s.right_arm}:
        raise ValueError("palm_offset_mm 의 팔은 arms.left · arms.right 중 하나여야 합니다")
    return s


JOINTS_LOST = "관절을 못 읽어 손 위에 왔는지 모름"
PALM_OFFSET_MAX_MM = 150.0  # 손바닥 보정이 이보다 크면 설정 실수로 본다


def _arrival(v) -> Arrival:
    """arrival 읽기. 없으면 기본값, 일부만 · 모르는 키 · 0 이하는 ValueError."""
    if v is None:
        return Arrival()
    keys = {"grip_near_mm", "xy_mm", "z_mm", "wait_s", "hold_s"}
    if not isinstance(v, dict) or set(v) != keys:
        raise ValueError(f"arrival 은 {sorted(keys)} 가 모두 있어야 합니다")
    out = {k: _num(x, f"arrival.{k}") for k, x in v.items()}
    if min(out.values()) <= 0:
        raise ValueError("arrival 값은 모두 0 보다 커야 합니다")
    return Arrival(**out)


def _hand_height(v) -> HandHeightRule:
    """hand_height 읽기. 없으면 끔, 일부만 · 모르는 키 · 틀린 값은 ValueError."""
    if v is None:
        return HandHeightRule()
    keys = {"use", "side_still", "clear_mm", "min_z_mm", "max_z_mm"}
    if not isinstance(v, dict) or set(v) != keys:
        raise ValueError(f"hand_height 는 {sorted(keys)} 가 모두 있어야 합니다")
    if not isinstance(v["use"], bool) or not isinstance(v["side_still"], bool):
        raise ValueError("hand_height.use · side_still 은 true | false 여야 합니다")
    r = HandHeightRule(
        v["use"],
        v["side_still"],
        *(_num(v[k], f"hand_height.{k}") for k in ("clear_mm", "min_z_mm", "max_z_mm")),
    )
    if r.clear_mm < 0 or not 0 < r.min_z_mm < r.max_z_mm:
        raise ValueError("hand_height: clear_mm 0 이상 · 0 < min_z_mm < max_z_mm")
    return r


def _palm_offsets(v) -> dict[str, tuple[float, float]]:
    """palm_offset_mm {팔: [dx, dy]} 읽기. 없으면 {} (보정 안 함)."""
    if v is None:
        return {}
    if not isinstance(v, dict):
        raise ValueError("palm_offset_mm 은 {팔: [dx, dy]} 묶음이어야 합니다")
    out = {}
    for arm, d in v.items():
        if not isinstance(d, (list, tuple)) or len(d) != 2:
            raise ValueError(f"palm_offset_mm.{arm} 은 [dx, dy] 두 값이어야 합니다")
        dx, dy = (_num(x, f"palm_offset_mm.{arm}") for x in d)
        if max(abs(dx), abs(dy)) > PALM_OFFSET_MAX_MM:
            raise ValueError(
                f"palm_offset_mm.{arm} 이 너무 큽니다 ({PALM_OFFSET_MAX_MM:.0f}mm 넘음)"
            )
        out[str(arm)] = (dx, dy)
    return out


def reach_area(
    arm_id: str,
    s: Settings,
    band_x: tuple[float, float],
    kin=None,
    step_mm: float = 20.0,
) -> list[tuple[float, float]]:
    """그 팔이 손 위 놓기로 갈 수 있는 놓을 곳(매트 mm, 높이 hand_z_mm)의 볼록 껍질 꼭짓점.

    그 팔 쪽 네모(side_box)를 step_mm 격자로 보며 대기 자리 자세에서 손끝이 닿는 점만 모은다.
    화면 안내용 계산이다 — 실제로 갈지는 놓을 때 plan_hand_over 가 다시 본다. 팔을 쓰지 않는다.
    닿는 점이 셋보다 적으면 [].
    """
    kin = kin or pk.real_kinematics(arm_id)
    (x0, x1), (y0, y1) = s.side_box(arm_id, band_x)
    q0 = motion.reach_pose(kin.tip, (0.0, 0.0, 0.0, 0.0, 0.0), s.wait_mm[arm_id], kin.limits)
    pts = []
    for x in np.arange(x0, x1 + 1e-6, step_mm):
        for y in np.arange(y0, y1 + 1e-6, step_mm):
            try:
                motion.reach_pose(kin.tip, q0, (float(x), float(y), s.hand_z_mm), kin.limits)
            except ValueError:
                continue
            pts.append((float(x), float(y)))
    return motion.hull(pts)


def load_settings(path: str | Path = SETTINGS_PATH) -> Settings:
    import yaml

    return settings_from_dict(yaml.safe_load(Path(path).read_text(encoding="utf-8")))


# ---------------- 계산 (팔 없이) ----------------
def plan_pick_hold(
    solve: motion.Solver,
    tip: Callable[[Sequence[float]], np.ndarray],
    start: Sequence[float] | None,
    a: motion.Spot,
    wait_mm: Sequence[float],
    wait_box: Box,
    open_pct: float,
    close_pct: float,
    grasp_z: float = motion.GRASP_Z_MM,
    above: float = motion.ABOVE_MM,
    area=None,
    limits=motion.JOINT_LIMITS,
    held_at: Callable[[Sequence[float]], Callable] | None = None,
    obstacle_top_mm: float = 25.0,
    lift_mm: float = motion.LIFT_MM,
    a_seed: Sequence[float] | None = None,
    obstacles: Sequence[motion.Obstacle] | None = None,
    shape_at: Callable[[Sequence[float]], Callable] | None = None,
    less_ok: bool = True,
) -> motion.Plan:
    """A 에서 수직으로 집어 (plan_pick_taught 앞부분과 같다) 쥔 채 대기 자리 wait_mm 로 가는 자세.

    - 출발 → A 위: 확인 범위 area 와 대기 네모 wait_box 를 함께 덮는 네모 안 (앞 조각을 건넨 뒤
      대기 자리에서 출발할 수 있다), 손끝 MIN_PATH_Z_MM 이상.
    - 쥐고 옮기는 길 (A 위 → 들어 올리기 → 대기 자리): 같은 네모 안, 쥔 조각 가장 낮은 점 ≥
      max(obstacle_top_mm, 25) + CARRY_MARGIN_MM.
    - 대기 자리는 집게 기울기를 따지지 않고 손끝만 맞춘다 (reach_pose).
    - obstacles · shape_at (결정 13): 매트 위 다른 물체 (칸마다) · 집는 자세 → 쥔 조각 칸 함수
      (motion.held_shapes). 둘 다 주면 들어 올린 자세 → 대기 자리 길을 실제 옆 물체 높이 +
      CARRY_SAG_MM 로 보고 (움직일 때도 걸음마다 다시 본다), lift_mm 를 다 못 들면 LOWER_LIFTS_MM
      만큼만 든다. obstacles 가 None 이면 옆을 모르는 것 — 예전처럼 lift_mm 만.
    - less_ok: False 면 덜 들지 않는다 — 카메라가 확실히 모르는 물체가 더 있다 (Codex R14-F3).
    못 풀면 ValueError (출발 자세가 네모 밖이면 StartOutsideArea).
    """
    bad = motion.gripper_problem(open_pct, close_pct)
    if bad:
        raise ValueError(bad)
    if not motion.inside(wait_box, wait_mm[0], wait_mm[1]):
        raise ValueError(
            f"기다리는 자리 ({wait_mm[0]:.0f}, {wait_mm[1]:.0f}) 가 그 팔 네모 밖입니다"
        )
    carry_z, above = motion.carry_heights(grasp_z, above, obstacle_top_mm)
    seed = list(a_seed[:5]) if a_seed is not None else None if start is None else list(start[:5])
    q_up = solve(a.x, a.y, above, a.yaw, seed, False)
    q_dn = None if q_up is None else solve(a.x, a.y, grasp_z, a.yaw, list(q_up[:5]), True)
    if q_up is None or q_dn is None:
        raise ValueError(
            f"A ({a.x:.0f}, {a.y:.0f}, 방향 {a.yaw:.0f}°) 를 집게 수직으로 풀 수 없습니다"
        )
    up = tuple(float(v) for v in q_up[:5])
    dn = tuple(float(v) for v in q_dn[:5])
    if held_at is not None:
        held = held_at(dn)
    else:

        def held(q: Sequence[float]) -> np.ndarray:
            t = np.asarray(tip(q), float)
            return np.array([t[0], t[1], t[2] - grasp_z])

    known = obstacles is not None and shape_at is not None
    near = tuple(obstacles or ())
    shape = shape_at(dn) if known and near else None
    wide = motion.cover_area(area, wait_box)
    out = {"guard_area": wide, "guard_floor_mm": motion.MIN_PATH_Z_MM}
    lift = {"guard_area": area, "guard_floor_mm": float(tip(up)[2]) - 5.0}
    carry = {"guard_area": wide, "guard_floor_mm": carry_z, "guard_tip": held}
    pts = motion.path_tips(tip, up, dn)
    bad = motion.area_problem(pts, area)
    if bad:
        raise ValueError(f"a_above→a_down: {bad}")
    drift = max(math.hypot(p[0] - a.x, p[1] - a.y) for p in pts)
    if drift > motion.CORRIDOR_MM:
        raise ValueError(f"a_above→a_down: 내려가는 길이 수직선에서 {drift:.0f}mm 벗어납니다")
    if shape is not None:
        carry["guard_clear"] = (near, 0.0, held, False, shape)
    rise = None  # 낮은 곳(못 쥔 자리 등)에서 출발하면 먼저 그 자리에서 수직으로 든 자세
    notes = []
    if start is not None:
        s0 = tuple(float(v) for v in start[:5])
        t0 = np.asarray(tip(s0), float)
        if float(t0[2]) < motion.MIN_PATH_Z_MM:
            # 그대로 옆으로 가면 바닥 높이로 조각을 쓸고 간다 → 그 자리에서 A 위 높이까지 든다
            rise = motion.lift_pose(tip, s0, above - float(t0[2]), limits)
            pts = motion.path_tips(tip, s0, rise)
            motion._start_area_problem("출발→그 자리에서 들기", pts, wide)
            bad = motion.step_guard(tip, wide)(s0, rise, (float(t0[0]), float(t0[1])))
            if bad:
                raise ValueError(f"출발→그 자리에서 들기: {bad}")
            notes.append(f"출발 손끝 {float(t0[2]):.0f}mm → 그 자리에서 먼저 듦")

    def look(name, q0, q1, g) -> str:
        pts = motion.path_tips(g.get("guard_tip") or tip, q0, q1)
        if name.startswith("출발"):
            motion._start_area_problem(name, pts, g["guard_area"])
        bad = motion.area_problem(pts, g["guard_area"]) or motion.floor_problem(
            pts, g["guard_floor_mm"]
        )
        if not bad and g.get("guard_clear"):
            bad = motion.shapes_problem(motion.path_qs(q0, q1), shape, near, motion.CARRY_SAG_MM)
        if bad:
            raise ValueError(f"{name}: {bad}")
        return f"{name}: 가장 낮은 곳 {min(p[2] for p in pts):.0f}mm"

    if start is not None:
        notes.append(look("출발→A 위", s0 if rise is None else rise, up, out))

    def j(q: Sequence[float], grip: float) -> tuple[float, ...]:
        return (*(float(v) for v in q[:5]), float(grip))

    first = []
    if rise is not None:
        t0 = np.asarray(tip(rise), float)
        grip0 = float(start[motion.GRIPPER]) if len(start) > motion.GRIPPER else open_pct
        first = [motion.Step("그 자리에서 들기", j(rise, grip0), spot_xy=(t0[0], t0[1]))]

    def make(hi_q: tuple[float, ...], _less: bool) -> motion.Plan:
        wq = motion.reach_pose(tip, hi_q, wait_mm, limits)
        seen = [
            look("A 위→들어 올리기", up, hi_q, lift),
            look("들어 올린 자세→대기 자리", hi_q, wq, carry),
        ]
        steps = [
            *first,
            motion.Step("A 위 (집게 열기)", j(up, open_pct), **out),
            motion.Step("A 로 내려감", j(dn, open_pct), spot_xy=(a.x, a.y)),
            motion.Step("집게 닫기", j(dn, close_pct), "close", spot_xy=(a.x, a.y)),
            motion.Step("A 위로 들기", j(up, close_pct), spot_xy=(a.x, a.y)),
            *(
                [motion.Step("쥔 채 더 들어 올리기", j(hi_q, close_pct), spot_xy=(a.x, a.y))]
                if hi_q != up
                else []
            ),
            motion.Step("대기 자리 (쥔 채)", j(wq, close_pct), **carry),
        ]
        return motion.Plan(steps, [*notes, *seen])

    lower = motion.LOWER_LIFTS_MM if known and less_ok else ()
    return motion.try_lifts(tip, up, lift_mm, lower, limits, held, carry_z, make)


def band_away(band_y: Sequence[float] | None) -> Callable[[Sequence[float]], str] | None:
    """빈 집게 닫기 전 확인 (motion.shut_step away): 손끝이 건넴 띠 · 사람 쪽 (y ≤ 띠 끝) 이면 이유.

    band_y: 건넴 띠 y (작은 값, 큰 값), config/zones.yaml. None 이면 확인하지 않음 (None 반환).
    대기 자리가 띠 끝에 붙어 있으면 도착 기준 (15mm) 안이어도 손끝이 아직 띠 안일 수 있다
    (12/08 시험 띠 160~230 · 대기 y 235, Codex 4차 NEW-1).
    """
    if band_y is None:
        return None
    y_max = float(band_y[1])

    def away(p: Sequence[float]) -> str:
        y = float(p[1])
        if not y > y_max:  # nan 도 여기서 걸린다
            return f"손끝이 아직 건넴 띠 · 사람 쪽 (y {y:.0f} ≤ 띠 끝 {y_max:.0f})"
        return ""

    return away


def _shut_back(name, q_back, close_pct, guard, tip, away, notes) -> list[motion.Step]:
    """대기 자리 빈 집게 닫기 걸음. 대기 자리 손끝부터 띠 안이면 닫지 않는다 (걸음 없이 메모만)."""
    if close_pct is None:
        return []
    if away is not None:
        why = away(np.asarray(tip(q_back), float)[:3])
        if why:
            notes.append(f"대기 자리가 띠에 걸쳐 빈 집게 안 닫음 ({why})")
            return []
    return [motion.shut_step(name, q_back, close_pct, guard, tip=tip, away=away)]


def plan_hand_over(
    tip: Callable[[Sequence[float]], np.ndarray],
    start: Sequence[float],
    hand_xy: Sequence[float],
    hand_z: float,
    wait_mm: Sequence[float],
    box: Box,
    open_pct: float,
    limits=motion.JOINT_LIMITS,
    close_pct: float | None = None,
    away: Callable[[Sequence[float]], str] | None = None,
    base_z: float | None = None,
) -> motion.Plan:
    """쥔 채 손 위 (hand_xy, 높이 hand_z) 로 가서 집게를 열고 대기 자리로 물러나는 자세 목록.

    start: 지금 관절 6개 (집게 값은 쥔 채 그대로 쓴다 — 닫기값까지 다시 밀지 않게, 과열 12/03).
    box: 지나도 되는 네모 (그 팔 쪽 띠 x · path_y_mm). 손 위 · 대기 자리 모두 이 안이어야 한다.
    높이: 손 쪽으로 가는 길은 hand_z − 5mm 아래로, 물러나는 길은 손 위 손끝 − 5mm 아래로
    가지 않는다.
    close_pct: 빈 집게 닫은 값. 주면 대기 자리까지 물러난 뒤 빈 집게를 닫는 걸음 (kind "shut")
    을 붙인다 (12/09). 손 위 · 물러나는 동안은 연 채 — 받는 손가락이 집게 사이에 있을 수 있다.
    away: band_away — 닫기 전 손끝이 띠 밖 (로봇 쪽) 인지 본다.
    base_z: 올리기 전 놓는 높이 (hand_z_mm). 2층 칸을 잡아 hand_z 가 대기 자리보다 높을 때, 물러나며
    대기 자리까지 내려가도 되는 바닥. 이보다 아래로는 내려가지 않는다 (Codex R14-F10).
    """
    hx, hy = float(hand_xy[0]), float(hand_xy[1])
    if not motion.inside(box, hx, hy):
        raise ValueError(f"손 ({hx:.0f}, {hy:.0f}) 이 그 팔이 건넬 수 있는 네모 밖입니다")
    if not motion.inside(box, wait_mm[0], wait_mm[1]):
        raise ValueError(f"기다리는 자리 ({wait_mm[0]:.0f}, {wait_mm[1]:.0f}) 가 네모 밖입니다")
    if len(start) < 6:
        raise ValueError("지금 관절값 6개 (집게 포함) 가 필요합니다")
    q0 = tuple(float(v) for v in start[:5])
    grip = float(start[motion.GRIPPER])
    if open_pct <= grip:
        raise ValueError(
            f"집게가 이미 열려 있습니다 ({grip:.1f}, 열기 {open_pct:.1f}) — 쥔 조각 없음"
        )
    if close_pct is not None:
        motion.shut_step("", q0, close_pct)  # 닫기값 검사만 — 계획 전에 거절
        if grip < float(close_pct) + motion.HOLD_MARGIN_PCT:  # motion.held 와 같은 경계
            # 빈 집게는 대기 자리에서 닫아 둔다 (12/09) — 다 닫힌 집게도 쥔 조각 없음 (Codex F6)
            raise ValueError(
                f"집게가 다 닫혀 있습니다 ({grip:.1f}, 닫기 {float(close_pct):.1f}) — 쥔 조각 없음"
            )
    q_hand = motion.reach_pose(tip, q0, (hx, hy, hand_z), limits)
    q_back = motion.reach_pose(tip, q_hand, wait_mm, limits)
    go = {"guard_area": box, "guard_floor_mm": float(hand_z) - 5.0, "guard_floor_rel": True}
    # 2층 칸을 잡은 조각은 대기 자리보다 높은 데서 놓을 수 있다 (give_z) → 대기 자리까지는 내려간다
    base = float(hand_z if base_z is None else base_z)
    back_z = min(float(hand_z), max(float(wait_mm[2]), base)) - 5.0
    back = {"guard_area": box, "guard_floor_mm": back_z, "guard_floor_rel": True}
    notes = []
    for name, a, b, g in (
        ("손 위로", q0, q_hand, go),
        ("대기 자리로 물러나기", q_hand, q_back, back),
    ):
        pts = motion.path_tips(tip, a, b)
        floor = g["guard_floor_mm"]
        if name == "손 위로" and float(pts[0][2]) < floor:
            floor = float(pts[0][2])  # 이미 처져 있으면 거기서 더 내려가지만 않게 (실행 때와 같음)
        bad = motion.area_problem(pts, box) or motion.floor_problem(pts, floor)
        if bad:
            raise ValueError(f"{name}: {bad}")
        notes.append(f"{name}: 가장 낮은 곳 {min(p[2] for p in pts):.0f}mm")

    def j(q: Sequence[float], g: float) -> tuple[float, ...]:
        return (*(float(v) for v in q[:5]), float(g))

    steps = [
        motion.Step("손 위로 (쥔 채)", j(q_hand, grip), **go),
        motion.Step("집게 열기", j(q_hand, open_pct), "open", **go),
        motion.Step("대기 자리로 물러나기", j(q_back, open_pct), **back),
    ]
    # 물러난 뒤 (로봇 구역 대기 자리) 에서만 닫는다. 손끝이 대기 자리에 실제로 오고 띠 밖일 때만
    # (띠 위 · 손 곁에서 닫지 않게, Codex 재검토 NEW-1 · 4차)
    steps += _shut_back("대기 자리 — 빈 집게 닫기", q_back, close_pct, back, tip, away, notes)
    return motion.Plan(steps, notes)


def plan_place_held(
    tip: Callable[[Sequence[float]], np.ndarray],
    start: Sequence[float],
    place: motion.TaughtPlace,
    slot_area: Box,
    open_pct: float,
    held: Callable[[Sequence[float]], np.ndarray],
    wait_mm: Sequence[float],
    box: Box,
    center: Callable[[Sequence[float]], np.ndarray] | None = None,
    limits=motion.JOINT_LIMITS,
    rolls: Sequence[float] = (0.0,),
    obstacle_top_mm: float = 25.0,
    close_pct: float | None = None,
    away: Callable[[Sequence[float]], str] | None = None,
) -> motion.Plan:
    """쥔 채 (대기 자리) 가르친 자세로 전달 칸(slot_area)에 놓고 대기 자리로 돌아오는 자세 목록.

    plan_pick_taught 의 놓는 쪽과 같은 검사를 한다 (next-piece-flow.md 2-1):
    - 놓는 손끝 · 쥔 조각 가운데(center) 는 칸 안, 칸 위 손끝은 칸 ± AREA_MARGIN_MM 안.
    - 놓는 자세에서 쥔 조각 가장 낮은 점 ≥ 0, 칸 위 자세에서 ≥ carry_z.
    - 대기 자리 → 칸 위 (쥔 채): box 와 칸을 함께 덮는 네모 안, 쥔 조각 가장 낮은 점 ≥ carry_z.
    - 칸 위 ↔ 놓는 자세 · 집게 열기: 칸 ± 여유 안, 가장 낮은 점 ≥ 0 (처짐은 rel).
    - 놓은 뒤 칸 위로 빠지고 (놓는 손끝 − 5mm 까지) 대기 자리로 돌아온다 (carry_z 위로).
    held(q): 관절 → 쥔 조각 가장 낮은 점 (motion.held_low). start: 지금 관절 6개 (집게 값은 쥔
    값 그대로 쓴다 — 닫기값까지 다시 밀지 않게). 못 풀면 ValueError.
    close_pct: 빈 집게 닫은 값. 주면 대기 자리에 돌아온 뒤 빈 집게를 닫는 걸음 (kind "shut")
    을 붙인다 — 다 안 닫히면 execute 가 GRIP_BLOCKED 로 세운다 (12/09). None 이면 연 채로 끝.
    """
    bad = motion.taught_problem(place, limits)
    if bad:
        raise ValueError(bad)
    if len(start) < 6:
        raise ValueError("지금 관절값 6개 (집게 포함) 가 필요합니다")
    q0 = tuple(float(v) for v in start[:5])
    grip = float(start[motion.GRIPPER])
    if open_pct <= grip:
        raise ValueError(
            f"집게가 이미 열려 있습니다 ({grip:.1f}, 열기 {open_pct:.1f}) — 쥔 조각 없음"
        )
    carry_z = max(float(obstacle_top_mm), 25.0) + motion.CARRY_MARGIN_MM
    wide = motion.cover_area(box, slot_area)
    if close_pct is not None:
        motion.shut_step("", q0, close_pct)  # 닫기값 검사만 (숫자 · 0~100) — 계획 전에 거절
        if grip < float(close_pct) + motion.HOLD_MARGIN_PCT:  # motion.held 와 같은 경계
            # 빈 집게는 대기 자리에서 닫아 둔다 (12/09) — 다 닫힌 집게도 쥔 조각 없음 (Codex F6)
            raise ValueError(
                f"집게가 다 닫혀 있습니다 ({grip:.1f}, 닫기 {float(close_pct):.1f}) — 쥔 조각 없음"
            )

    def build(
        t_up: tuple[float, ...],
        t_rel: tuple[float, ...],
        droll: float,
        raised: tuple[float, float] = (0.0, 0.0),
    ) -> motion.Plan:
        tip_up, tip_rel = tip(t_up), tip(t_rel)
        low_up, low_rel = float(held(t_up)[2]), float(held(t_rel)[2])
        if not motion.inside(slot_area, tip_rel[0], tip_rel[1]):
            raise ValueError(
                f"가르친 놓는 자세의 손끝 ({tip_rel[0]:.0f}, {tip_rel[1]:.0f}) 이 전달 칸 밖입니다"
            )
        if center is not None:
            c = np.asarray(center(t_rel), float)
            if not motion.inside(slot_area, c[0], c[1]):
                raise ValueError(f"놓을 때 조각 가운데 ({c[0]:.0f}, {c[1]:.0f}) 가 전달 칸 밖")
        if not motion.inside(slot_area, tip_up[0], tip_up[1], motion.AREA_MARGIN_MM):
            raise ValueError(
                f"가르친 칸 위 자세의 손끝 ({tip_up[0]:.0f}, {tip_up[1]:.0f}) 이 전달 칸에서 "
                f"{motion.AREA_MARGIN_MM:.0f}mm 넘게 벗어납니다"
            )
        if low_rel < 0.0:
            raise ValueError(f"놓는 자세에서 쥔 조각 최저 {low_rel:.1f}mm — 매트를 누름")
        if low_up < carry_z:
            raise ValueError(
                f"칸 위 자세에서 쥔 조각 최저 {low_up:.1f}mm — {carry_z:.1f}mm 보다 낮음"
            )
        q_back = motion.reach_pose(tip, t_up, wait_mm, limits)
        carry = {"guard_area": wide, "guard_floor_mm": carry_z, "guard_tip": held}
        near = {
            "guard_area": slot_area,
            "guard_floor_mm": 0.0,
            "guard_tip": held,
            "guard_floor_rel": True,
        }
        leave = {
            "guard_area": slot_area,
            "guard_floor_mm": float(tip_rel[2]) - 5.0,
            "guard_floor_rel": True,
        }
        back = {"guard_area": wide, "guard_floor_mm": max(motion.MIN_PATH_Z_MM, carry_z)}
        notes = [
            f"칸 위 조각 최저 {low_up:.0f}mm · 놓는 자세 조각 최저 {low_rel:.0f}mm"
            + (f" · 손목 {droll:+.0f}° 돌려 놓음" if droll else "")
            + motion._raised_note(raised)
        ]
        for name, a, b, g in (
            ("대기 자리→전달 칸 위 (쥔 채)", q0, t_up, carry),
            ("전달 칸 위→놓는 자세", t_up, t_rel, near),
            ("놓는 자세→전달 칸 위 (빈 집게)", t_rel, t_up, leave),
            ("전달 칸 위→대기 자리", t_up, q_back, back),
        ):
            pts = motion.path_tips(g.get("guard_tip") or tip, a, b)
            floor = g["guard_floor_mm"]
            if g.get("guard_floor_rel") and float(pts[0][2]) < floor:
                floor = float(pts[0][2])  # 실행 때와 같음 (처진 출발점에서 더 내려가지만 않게)
            bad = motion.area_problem(pts, g["guard_area"]) or motion.floor_problem(pts, floor)
            if bad:
                raise ValueError(f"{name}: {bad}")
            notes.append(f"{name}: 가장 낮은 곳 {min(p[2] for p in pts):.0f}mm")

        def j(q: Sequence[float], g: float) -> tuple[float, ...]:
            return (*(float(v) for v in q[:5]), float(g))

        steps = [
            motion.Step("전달 칸 위 (가르친 자세, 쥔 채)", j(t_up, grip), **carry),
            motion.Step("놓는 자세 (가르친 자세)", j(t_rel, grip), **near),
            motion.Step("집게 열기", j(t_rel, open_pct), "open", **near),
            motion.Step("전달 칸 위로 빠지기", j(t_up, open_pct), **leave),
            motion.Step("대기 자리로 돌아가기", j(q_back, open_pct), **back),
        ]
        # 대기 자리에 온 뒤 빈 집게 닫기 (12/09) — 손끝이 띠 밖일 때만
        steps += _shut_back("대기 자리 — 빈 집게 닫기", q_back, close_pct, back, tip, away, notes)
        return motion.Plan(steps, notes)

    return motion.try_taught(place, rolls, limits, build, held, tip, carry_z)


# 12/08 실물: 팔 1 이 토크로 버틸 때 처져 돌아오기가 16 · 17 · 23mm 로 걸려 조립이 멈춤 (#214)
# → 시험용으로 접힌 자세 기준(30mm)과 같게. 팀 확인 전 · 처짐 보정 뒤 다시 본다.
ARRIVE_TOL_MM = 30.0  # 끝난 뒤 다시 읽은 손끝이 대기 자리에서 이만큼 안이면 도착
GO_WAIT_CARRY_MM = 25.0 + motion.CARRY_MARGIN_MM  # plan_go_wait 기본 옮기는 높이 (obstacle 25mm)


def placed_above_candidates(
    tip: Callable[[Sequence[float]], np.ndarray],
    held: Callable[[Sequence[float]], np.ndarray],
    taught: motion.TaughtPlace,
    start: Sequence[float],
    limits=motion.JOINT_LIMITS,
) -> list[tuple[float, ...]]:
    """놓다가 멈춘 팔이 거슬러 올라갈 칸 위 자세 후보 (Codex 12/08 F4).

    놓기 계획(plan_place_held → motion.try_taught)이 칸 위 자세를 올려 맞췄을 수 있다. 실제 앱은
    놓기와 복귀를 서로 다른 Skill 객체로 하므로 쓴 자세를 기억해 넘기지 않고, 같은 입력
    (가르친 자세 · 지금 손목에 가장 가까운 손목 후보 · 쥔 조각 모양 · 옮기는 높이)으로 같은 계산을
    다시 해 같은 자세를 얻는다. 올릴 게 없거나 못 맞추면 빈 목록 (가르친 칸 위를 그대로 쓴다).
    """
    rolls = pk.RELEASE_ROLLS
    droll = min(rolls, key=lambda r: abs(float(start[4]) - (float(taught.above[4]) + r)))
    t_up = (*(float(v) for v in taught.above[:4]), float(taught.above[4]) + droll)
    t_rel = (*(float(v) for v in taught.release[:4]), float(taught.release[4]) + droll)
    try:
        up, _rel, du, dr = motion.raise_taught(tip, held, t_up, t_rel, GO_WAIT_CARRY_MM, limits)
    except ValueError:
        return []
    return [up] if (du > 0.05 or dr > 0.05) else []


# 한 층으로 누우면 뒤집어 거울 모양이 되는 조각 (되돌리기 옆 물체 검사에서 두 모양을 모두 본다)
MIRROR_FLAT = ("soma_l", "soma_z")
# 되돌리기: 내려간 뒤 손끝이 놓을 자세 손끝보다 이만큼 넘게 높거나 옆이면 열지 않는다 (Codex F4-3)
PLACE_ARRIVE_MM = 15.0
PLACE_ROLL_DEG = (
    10.0  # 그때 손목 돌림 (관절 5) 이 목표에서 이만큼 넘게 다르면 열지 않는다 (조각 방향)
)

SHIFT_TOL_MM = 5.0  # 다른 칸에 놓을 때 쥔 조각 모서리가 계산한 자리에서 이보다 어긋나면 거절
LOAD_WORDS = re.compile(r"(부하|온도) \d")  # motion._load_danger · _temp_danger 가 주는 말
# pick_hold 에서 이 걸음부터는 집게가 조각을 쥔 것을 확인한 뒤다 (plan_pick_hold 의 걸음 이름)
HELD_STEPS = ("A 위로 들기", "쥔 채 더 들어 올리기", "대기 자리 (쥔 채)")
CLOSING_STEP = "집게 닫기"
# 집으러 내려갈 때 고정 손가락을 조각 면에서 이만큼 더 띄운다 (집게 축 y, 고정 손가락 쪽 = −).
# 12/16 사용자: 고정 손가락이 면에 붙어 내려가다 윗면에 걸림. 연 손가락 사이 45mm · 조각 25mm 라
# 움직이는 손가락 쪽 여유는 그만큼 준다. 집는 데만 쓴다 (놓기 · 되돌리기는 그대로)
FIXED_GAP_EXTRA_MM = 5.0
AWAY_MM = 100.0  # 손끝이 전달 칸 가운데에서 이보다 멀면 "전달 칸 쪽에 선 팔" 이 아니다


def plan_go_wait(
    tip: Callable[[Sequence[float]], np.ndarray],
    start: Sequence[float],
    wait_mm: Sequence[float],
    box: Box,
    limits=motion.JOINT_LIMITS,
    low: Callable[[Sequence[float]], np.ndarray] | None = None,
    via: Sequence[float] | None = None,
    via_area: Box | None = None,
    obstacle_top_mm: float = 25.0,
) -> motion.Plan:
    """지금 자리에서 대기 자리로 돌아오는 자세 (집게 값 그대로 — 쥔 조각이 있으면 쥔 채).

    전달 칸에 놓다가 손 · 정지 때문에 선 팔을 되돌릴 때 쓴다 (Codex 738518c P1-3).
    low(q): 쥔 조각 가장 낮은 점 (held_low). None 이면 손끝 (빈 집게).
    - 지금 가장 낮은 점이 옮기는 높이(carry_z) 아래면 (칸 위 ↔ 놓는 자세 사이에서 섬): 먼저
      via (가르친 칸 위 자세) 로 올라간다. 이 길은 via_area (칸 ± 여유) 안, 지금보다 낮아지지
      않아야 한다. via 가 없으면 옆으로 쓸고 지나가지 않게 거절한다.
    - 그다음 대기 자리로: box 안, 가장 낮은 점 ≥ carry_z.
    """
    if len(start) < 6:
        raise ValueError("지금 관절값 6개 (집게 포함) 가 필요합니다")
    q0 = tuple(float(v) for v in start[:5])
    grip = float(start[motion.GRIPPER])
    if not motion.inside(box, wait_mm[0], wait_mm[1]):
        raise ValueError(f"기다리는 자리 ({wait_mm[0]:.0f}, {wait_mm[1]:.0f}) 가 네모 밖입니다")
    held = low or (lambda q: np.asarray(tip(q), float))
    carry_z = max(float(obstacle_top_mm), 25.0) + motion.CARRY_MARGIN_MM
    steps: list[motion.Step] = []
    notes: list[str] = []
    cur = q0
    low0 = float(held(q0)[2])
    if low0 < carry_z:
        if via is None or via_area is None:
            raise ValueError(
                f"가장 낮은 곳 {low0:.0f}mm 가 낮은데 거쳐 올라갈 칸 위 자세가 없습니다"
            )
        q_up = tuple(float(v) for v in via[:5])
        pts = motion.path_tips(held, q0, q_up)
        bad = motion.area_problem(pts, via_area) or motion.floor_problem(pts, low0 - 1.0)
        if not bad and float(held(q_up)[2]) < carry_z:
            bad = f"칸 위 자세에서도 가장 낮은 곳이 {float(held(q_up)[2]):.0f}mm"
        if bad:
            raise ValueError(f"전달 칸 위로 올라가기: {bad}")
        g = {"guard_area": via_area, "guard_floor_mm": carry_z, "guard_tip": held,
             "guard_floor_rel": True}  # fmt: skip
        steps.append(motion.Step("전달 칸 위로 (쥔 채)", (*q_up, grip), **g))
        notes.append(f"전달 칸 위로: 가장 낮은 곳 {min(p[2] for p in pts):.0f}mm")
        cur = q_up
    q_w = motion.reach_pose(tip, cur, wait_mm, limits)
    pts = motion.path_tips(held, cur, q_w)
    bad = motion.area_problem(pts, box) or motion.floor_problem(pts, carry_z)
    if bad:
        raise ValueError(f"기다리는 자리로 돌아가기: {bad}")
    # 옆으로 가는 걸음은 절대 높이 하한 (carry_z). 칸 위로 덜 올라가 낮게 남았으면 움직일 때
    # 막는다 — 처진 높이를 기준으로 낮춰 주면 안전 높이 전에 칸 밖으로 옆 이동한다 (P1-3 재검토)
    g = {"guard_area": box, "guard_floor_mm": carry_z, "guard_tip": held}
    steps.append(motion.Step("대기 자리로 돌아가기", (*q_w, grip), **g))
    notes.append(f"대기 자리로: 가장 낮은 곳 {min(p[2] for p in pts):.0f}mm")
    return motion.Plan(steps, notes)


def plan_lift_wait(
    tip: Callable[[Sequence[float]], np.ndarray],
    start: Sequence[float],
    wait_mm: Sequence[float],
    box: Box,
    limits=motion.JOINT_LIMITS,
    low: Callable[[Sequence[float]], np.ndarray] | None = None,
    obstacles: Sequence[motion.Obstacle] = (),
    shape_at: Callable[[Sequence[float]], list] | None = None,
    open_pct: float | None = None,
) -> motion.Plan:
    """수납칸 쪽에 선 팔: 그 자리에서 수직으로 든 뒤 대기 자리로 (집게 값 그대로).

    open_pct: 주면 움직이기 전에 그 자리에서 집게부터 연다 (쥐다가 서서 쥐었는지 모를 때).

    low · shape_at: 쥔 조각 가장 낮은 점 · 칸 (None 이면 빈 집게 → 손끝).
    - 들기: 가장 낮은 점이 본 물체 꼭대기 + 여유에 오를 때까지. 그만큼 못 들면 되는 데까지 들고,
      대기 자리로 가는 길을 실제 옆 물체로 다시 본다. 수직선에서 CORRIDOR_MM 안.
    - 대기 자리로: box 안, 가장 낮은 점이 매트 조각 한 칸 + 여유 위. 쥔 조각 칸은 옆 물체 위.
    못 풀면 ValueError.
    """
    if len(start) < 6:
        raise ValueError("지금 관절값 6개 (집게 포함) 가 필요합니다")
    q0, grip = _joints5(start, "지금"), float(start[motion.GRIPPER])
    held = low or (lambda q: np.asarray(tip(q), float))
    floor = pk.CUBE_MM + motion.CARRY_MARGIN_MM
    top = max([pk.CUBE_MM, *(ob.top_mm for ob in obstacles)]) + motion.CARRY_MARGIN_MM
    low0, t0 = float(held(q0)[2]), np.asarray(tip(q0), float)
    near = tuple(obstacles)

    def over(q_a, q_b) -> str:
        """빈 집게로 낮게 가면 손끝 둘레가 옆 물체 위인지 본다."""
        for p in motion.path_tips(tip, q_a, q_b):
            for ob in near:
                need = ob.top_mm + motion.CARRY_MARGIN_MM
                if float(p[2]) < need and motion.polys_overlap(
                    _square(p, motion.OPEN_GAP_MM / 2 + motion.FINGER_THICK_MM), ob.poly, 0.0
                ):
                    return f"손끝이 {ob.name or '옆 물체'} 위를 {float(p[2]):.0f}mm 로 지납니다"
        return ""

    errors: list[str] = []
    for goal in dict.fromkeys((top + motion.CARRY_SAG_MM, top, floor)):
        try:
            up = q0 if low0 >= goal else motion.lift_pose(tip, q0, goal - low0 + 1.0, limits)
            pts = motion.path_tips(tip, q0, up)
            bad = motion.area_problem(pts, box)
            drift = max(math.hypot(p[0] - t0[0], p[1] - t0[1]) for p in pts)
            if bad or drift > motion.CORRIDOR_MM:
                raise ValueError(f"그 자리에서 들기: {bad or f'수직선에서 {drift:.0f}mm 벗어남'}")
            wq = motion.reach_pose(tip, up, wait_mm, limits)
            pts = motion.path_tips(held, up, wq)
            bad = motion.area_problem(pts, box) or motion.floor_problem(pts, floor)
            if not bad and near:
                if shape_at is None:
                    bad = over(up, wq)
                else:
                    bad = motion.shapes_problem(motion.path_qs(up, wq), shape_at, near)
            if bad:
                raise ValueError(f"기다리는 자리로: {bad}")
        except motion.StartOutsideArea:
            raise
        except ValueError as e:
            errors.append(str(e))
            continue
        g = {"guard_area": box, "guard_floor_mm": floor, "guard_tip": held}
        if near and shape_at is not None:
            g["guard_clear"] = (near, 0.0, held, False, shape_at)
        steps = []
        spot = (float(t0[0]), float(t0[1]))
        if open_pct is not None:
            grip = float(open_pct)
            steps.append(motion.Step("집게 열기", (*q0, grip), "open", spot_xy=spot))
        if up is not q0:
            steps.append(motion.Step("그 자리에서 들기", (*up, grip), spot_xy=spot))
        steps.append(motion.Step("대기 자리로 돌아가기", (*wq, grip), **g))
        return motion.Plan(steps, [f"가장 낮은 곳 {low0:.0f} → {float(held(up)[2]):.0f}mm"])
    raise ValueError(" / ".join(dict.fromkeys(errors)))


SET_STEP_MM = 20.0  # 내려놓을 때 한 걸음 높이 — 관절 길이 수직선에서 벗어나지 않게 나눈다
SET_FLOOR_MM = 1.0  # 내려놓는 동안 조각 · 연 손가락이 매트 위로 남겨야 하는 높이
SET_TILT_DEG = 35.0  # 내려놓을 자세에서 쥔 조각이 이보다 더 기울면 하지 않는다
UNKNOWN_HALF_MM = 75.0  # 모르는 것을 쥐었을 때 손끝에서 옆으로 뻗을 수 있는 길이 (소마 세 칸)


def plan_set_down(
    tip: Callable[[Sequence[float]], np.ndarray],
    start: Sequence[float],
    low: Callable[[Sequence[float]], np.ndarray],
    tilt: Callable[[Sequence[float]], float],
    box: Box,
    open_pct: float,
    close_pct: float,
    limits=motion.JOINT_LIMITS,
    obstacles: Sequence[motion.Obstacle] = (),
    shape_at: Callable[[Sequence[float]], list] | None = None,
    away: Callable[[Sequence[float]], str] | None = None,
    finger: Callable[[Sequence[float]], np.ndarray] | None = None,
) -> motion.Plan:
    """쥔 것을 지금 자리 바로 아래 매트에 내려놓고 올라오는 자세 목록 ([종료], 결정 3).

    low: 쥔 것까지 본 가장 낮은 점 (held_low). 그 점이 매트 위 PLACE_LIFT_MM 이 될 때까지 손끝을
    수직으로 내린다. tilt(q): 바로 놓일 자세에서 조각이 기운 각도. shape_at: 쥔 칸 + 벌린 손가락.
    finger: 벌린 손가락의 가장 낮은 끝 (finger_low_tip).
    내려가다 조각 · 손가락이 매트에 SET_FLOOR_MM 보다 가까워지거나, 아래에 다른 물체가 있거나,
    범위 밖이거나, 기울면 ValueError (팔은 움직이지 않는다). 처음부터 그보다 낮으면 (집은 높이
    그대로 · 모양을 몰라 깊게 본 것) 더 내려가지 않고 그 자리에서 연다.
    올라온 뒤 빈 집게를 닫는다 — away 가 이유를 주는 곳 (건넴 띠 안) 이면 연 채로 둔다.
    """
    if len(start) < 6:
        raise ValueError("지금 관절값 6개 (집게 포함) 가 필요합니다")
    q0, grip = _joints5(start, "지금"), float(start[motion.GRIPPER])
    if grip >= open_pct or grip < close_pct + motion.HOLD_MARGIN_PCT:
        raise ValueError(f"집게 {grip:.1f} — 쥔 조각 없음")
    t0 = np.asarray(tip(q0), float)
    floor = min(SET_FLOOR_MM, float(low(q0)[2]))
    qs = [q0]
    try:
        for _ in range(40):
            rest = float(low(qs[-1])[2]) - motion.PLACE_LIFT_MM
            if rest <= 1.0:
                break
            # 처음 자리 바로 아래로 — 걸음마다 생긴 작은 어긋남이 쌓이지 않게
            z, step = float(np.asarray(tip(qs[-1]), float)[2]), min(rest, SET_STEP_MM)
            while True:
                goal = (float(t0[0]), float(t0[1]), z - step)
                q = _joints5(motion.reach_pose(tip, qs[-1], goal, limits), "내려갈")
                # 손목이 같이 돌아 모서리가 더 내려가면 덜 내려간다 (끝까지 안 되면 아래서 거절)
                if step <= 1.0 or min(float(low(p)[2]) for p in motion.path_qs(qs[-1], q)) >= floor:
                    break
                step /= 2
            qs.append(q)
        else:
            raise ValueError("높이가 안 줄어듦")
    except ValueError as e:
        raise ValueError(f"그 자리에서 매트까지 내려갈 수 없음 ({e})") from e
    path = [q for a, b in zip(qs, qs[1:], strict=False) for q in motion.path_qs(a, b)] or [q0]
    bottom = min(float(low(q)[2]) for q in path)
    if not bottom >= floor:  # 손목이 같이 돌면 손끝보다 조각 모서리가 더 내려갈 수 있다
        raise ValueError(f"내려놓기: 조각이 매트 위 {bottom:.1f}mm 까지 내려감")
    if finger is not None:  # 연 손가락은 조각 옆으로 벌어진다 — 여는 자리에서 본다
        bottom = float(finger(qs[-1])[2])
        if not bottom >= SET_FLOOR_MM:
            raise ValueError(f"내려놓기: 연 손가락이 매트 위 {bottom:.1f}mm 까지 내려감")
    pts = [np.asarray(tip(q), float) for q in path]
    bad = motion.area_problem(pts, box)
    drift = max(math.hypot(p[0] - t0[0], p[1] - t0[1]) for p in pts)
    if bad or drift > motion.CORRIDOR_MM:
        raise ValueError(f"그 자리에 내려놓기: {bad or f'수직선에서 {drift:.0f}mm 벗어남'}")
    lean = float(tilt(qs[-1]))
    if not lean <= SET_TILT_DEG:
        raise ValueError(f"내려놓으면 조각이 {lean:.0f}° 기움")
    near = tuple(obstacles)
    if near and shape_at is not None:
        bad = motion.shapes_problem(path, shape_at, near)
        if bad:
            raise ValueError(f"아래에 물체가 있음 ({bad})")
    spot = {"spot_xy": (float(t0[0]), float(t0[1]))}
    steps = [motion.Step("그 자리에서 내려감", (*q, grip), **spot) for q in qs[1:]]
    steps.append(motion.Step("집게 열기", (*qs[-1], float(open_pct)), "open", **spot))
    up = qs[-2::-1]
    if not up:  # 이미 매트에 닿을 높이였다 — 놓은 것을 치지 않게 조금 든다
        up = [motion.lift_pose(tip, q0, 2 * SET_STEP_MM, limits)]
    steps += [motion.Step("내려놓고 올라옴", (*q, float(open_pct)), **spot) for q in up]
    notes = [f"손끝 {t0[2]:.0f} → {float(tip(qs[-1])[2]):.0f}mm"]
    if away is None or not away(tip(up[-1])):
        steps += _shut_back("올라와 빈 집게 닫기", up[-1], close_pct, spot, tip, away, notes)
    return motion.Plan(steps, notes)


def _unknown_held(tip_mm: Sequence[float], lower_mm: float = 0.0) -> list[list[float]]:
    """모양을 모르는 쥔 것: 손끝 둘레 큰 네모, 손끝 아래 두 칸 가운데까지 (2층 칸을 잡은 경우).

    lower_mm: 그 팔이 칸 가운데보다 이만큼 깊게 문다 (ArmSetup.grasp_lower_mm) → 조각이 손끝
    아래로 그만큼 덜 나온다 (12/14 팔 1 7.5mm).
    """
    x, y, z = (float(v) for v in tip_mm)
    r, dn = UNKNOWN_HALF_MM, pk.CUBE_MM + motion.GRASP_Z_MM - float(lower_mm)
    return [
        [x + a * r, y + b * r, h]
        for a, b in ((-1, -1), (-1, 1), (1, -1), (1, 1))
        for h in (z - dn, z + motion.GRASP_Z_MM)
    ]


def _square(p: Sequence[float], r: float) -> tuple:
    x, y = float(p[0]), float(p[1])
    return ((x - r, y - r), (x + r, y - r), (x + r, y + r), (x - r, y + r))


def _joints5(q, name: str) -> tuple[float, ...]:
    """관절 5개 (숫자) — 아니면 ValueError."""
    try:
        out = tuple(float(v) for v in q[:5])
    except (TypeError, ValueError) as e:
        raise ValueError(f"{name} 관절값이 숫자가 아닙니다") from e
    if len(out) != 5 or not all(math.isfinite(v) for v in out):
        raise ValueError(f"{name} 관절값 5개가 필요합니다")
    return out


def _held_shape(found) -> dict:
    """집기 계획 (_Planned) 의 쥔 조각 모양 · 집은 길 관절 (pick_hold observations["held"]).

    전달 칸에 놓을 때 (place_held) 쥔 조각의 가장 낮은 점 · 가운데를 본다. 집은 길의 관절 (A 위 ·
    더 들어 올린 자세) 은 막혔을 때 집은 자리에 되돌릴 때 (place_back) 거꾸로 쓴다 — IK 를 새로
    풀지 않는다 (F4).
    """
    steps = {st.name: st for st in found.plan.steps}
    up = steps.get("A 위로 들기")
    lift = steps.get("쥔 채 더 들어 올리기") or up
    held = {
        "q_grasp": [float(v) for v in found.down.joints[:5]],
        "corners": [[float(v) for v in c] for c in found.corners],
        "yaw_deg": float(found.grasp.yaw_deg),
        "tilt_deg": found.tilt,
        "center_mm": [float(v) for v in found.grasp.center_mm[:2]],  # 잡은 칸 가운데
    }
    if up is not None and lift is not None:
        held["q_above"] = [float(v) for v in up.joints[:5]]
        held["q_lift"] = [float(v) for v in lift.joints[:5]]
    return held


def plan_place_back(
    tip: Callable[[Sequence[float]], np.ndarray],
    start: Sequence[float],
    held: Callable[[Sequence[float]], np.ndarray],
    q_lift: Sequence[float],
    q_above: Sequence[float],
    q_grasp: Sequence[float],
    wait_mm: Sequence[float],
    wait_box: Box,
    area: Box,
    open_pct: float,
    limits=motion.JOINT_LIMITS,
    obstacle_top_mm: float = 25.0,
    close_pct: float | None = None,
    away: Callable[[Sequence[float]], str] | None = None,
    obstacles: Sequence[motion.Obstacle] = (),
    shape_at: Callable[[Sequence[float]], list] | None = None,
) -> motion.Plan:
    """쥔 조각을 집은 자리에 되돌려 놓고 대기 자리로 돌아오는 자세 목록 (F4, 집은 길의 거꾸로).

    q_lift · q_above · q_grasp: pick_hold 가 집을 때 계산한 관절 (observations["held"]) — 더 들어
    올린 자세 · A 위 · 잡은 자세. IK 를 새로 풀지 않고 이 관절을 거꾸로 쓴다.
    - 지금 자리 (대기 자리) → 더 들어 올린 자세: 확인 범위 area 와 대기 네모 wait_box 를 함께 덮는
      네모 안, 쥔 조각 가장 낮은 점 ≥ carry_z (집을 때 옮기는 길과 같은 검사).
    - 더 들어 올린 자세 → A 위 → 잡은 자세 → 집게 열기 → A 위: 잡은 자리 위 수직 길 (CORRIDOR_MM
      안), area 안 (집을 때 내려가는 길과 같은 검사).
    - A 위 → 대기 자리 (빈 집게): 같은 넓은 네모 안, 손끝 MIN_PATH_Z_MM 이상.
    start: 지금 관절 6개 (집게 값은 쥔 값 그대로 — 닫기값까지 다시 밀지 않게). 못 풀면 ValueError.
    close_pct: 빈 집게 닫은 값. 주면 대기 자리에 돌아온 뒤 빈 집게를 닫는 걸음을 붙인다.
    obstacles · shape_at: 매트 위 다른 물체 (칸마다) · 쥔 조각의 실제 칸 (motion.held_shapes).
    주면 쥔 채 가는 길 (대기 자리 → 들어 올린 자세 → A 위 → 잡은 자세) 에서 쥔 조각 칸이 옆 물체와
    CLEAR_XY_MM 안으로 붙으며 그 꼭대기 + 여유보다 낮으면 거절한다 — 그사이 칸 곁에 놓인 조각
    위로 내려놓지 않게. 실제로 움직일 때도 걸음마다 다시 본다 (Step.guard_clear).
    """
    if len(start) < 6:
        raise ValueError("지금 관절값 6개 (집게 포함) 가 필요합니다")
    q0 = _joints5(start, "지금")
    grip = float(start[motion.GRIPPER])
    if open_pct <= grip:
        raise ValueError(
            f"집게가 이미 열려 있습니다 ({grip:.1f}, 열기 {open_pct:.1f}) — 쥔 조각 없음"
        )
    if close_pct is not None:
        motion.shut_step("", q0, close_pct)  # 닫기값 검사만 — 계획 전에 거절
        if grip < float(close_pct) + motion.HOLD_MARGIN_PCT:  # motion.held 와 같은 경계
            raise ValueError(
                f"집게가 다 닫혀 있습니다 ({grip:.1f}, 닫기 {float(close_pct):.1f}) — 쥔 조각 없음"
            )
    hi, up, dn = _joints5(q_lift, "들어 올린"), _joints5(q_above, "A 위"), _joints5(q_grasp, "잡은")
    # 범위 밖 값은 서보가 잘라 계획과 다른 길로 가므로 거절한다 (taught_problem 과 같은 검사)
    for pair in (("lift", hi, up), ("grasp", up, dn)):
        bad = motion.taught_problem(motion.TaughtPlace(pair[1], pair[2]), limits)
        if bad:
            raise ValueError(f"집은 자세 관절 ({pair[0]}) — {bad}")
    if not motion.inside(wait_box, wait_mm[0], wait_mm[1]):
        raise ValueError(
            f"기다리는 자리 ({wait_mm[0]:.0f}, {wait_mm[1]:.0f}) 가 그 팔 네모 밖입니다"
        )
    t_dn = np.asarray(tip(dn), float)
    sx, sy = float(t_dn[0]), float(t_dn[1])
    bad = motion.area_problem([t_dn], area)  # 집을 때 내려가는 길과 같은 기준 (여유 포함)
    if bad:
        raise ValueError(f"되돌릴 자리 ({sx:.0f}, {sy:.0f}): {bad}")
    carry_z = max(float(obstacle_top_mm), 25.0) + motion.CARRY_MARGIN_MM
    wide = motion.cover_area(area, wait_box)
    q_back = motion.reach_pose(tip, up, wait_mm, limits)
    carry = {"guard_area": wide, "guard_floor_mm": carry_z, "guard_tip": held}
    out = {"guard_area": wide, "guard_floor_mm": motion.MIN_PATH_Z_MM}
    notes: list[str] = []
    for name, a, b, g in (
        ("대기 자리→들어 올린 자세 (쥔 채)", q0, hi, carry),
        ("A 위→대기 자리 (빈 집게)", up, q_back, out),
    ):
        pts = motion.path_tips(g.get("guard_tip") or tip, a, b)
        bad = motion.area_problem(pts, g["guard_area"]) or motion.floor_problem(
            pts, g["guard_floor_mm"]
        )
        if bad:
            raise ValueError(f"{name}: {bad}")
        notes.append(f"{name}: 가장 낮은 곳 {min(p[2] for p in pts):.0f}mm")
    for name, a, b in (("들어 올린 자세→A 위", hi, up), ("A 위→잡은 자세", up, dn)):
        pts = motion.path_tips(tip, a, b)
        bad = motion.area_problem(pts, area)
        if bad:
            raise ValueError(f"{name}: {bad}")
        drift = max(math.hypot(p[0] - sx, p[1] - sy) for p in pts)
        if drift > motion.CORRIDOR_MM:
            raise ValueError(f"{name}: 수직선에서 {drift:.0f}mm 벗어납니다")
    if float(held(hi)[2]) < carry_z:
        raise ValueError(f"들어 올린 자세에서 쥔 조각 최저 {float(held(hi)[2]):.1f}mm — 낮음")
    obs = tuple(obstacles)
    clear: dict = {}
    if obs and shape_at is not None:
        for name, a, b in (
            ("대기 자리→들어 올린 자세", q0, hi),
            ("들어 올린 자세→A 위", hi, up),
            ("A 위→잡은 자세", up, dn),
        ):
            bad = motion.shapes_problem(motion.path_qs(a, b), shape_at, obs)
            if bad:
                raise ValueError(f"{name}: {bad}")
        notes.append(f"옆 물체 {len(obs)}칸 검사")
        clear = {"guard_clear": (obs, 0.0, held, False, shape_at)}
    carry = {**carry, **clear}

    def j(q: Sequence[float], g: float) -> tuple[float, ...]:
        return (*(float(v) for v in q[:5]), float(g))

    spot = {"spot_xy": (sx, sy)}
    first = "수납칸 위 (쥔 채)" if hi == up else "들어 올린 자세 (쥔 채)"
    steps = [motion.Step(first, j(hi, grip), **carry)]
    if hi != up:
        steps.append(motion.Step("수납칸 위 (쥔 채)", j(up, grip), **spot, **clear))
    steps += [
        motion.Step("집은 자리로 내려감", j(dn, grip), **spot, **clear),
        motion.Step("집게 열기", j(dn, open_pct), "open", **spot),
        motion.Step("수납칸 위로 빠지기", j(up, open_pct), **spot),
        motion.Step("대기 자리로 돌아가기", j(q_back, open_pct), **out),
    ]
    steps += _shut_back("대기 자리 — 빈 집게 닫기", q_back, close_pct, out, tip, away, notes)
    return motion.Plan(steps, notes)


# ---------------- 실행 ----------------
def grasp_key(g: grasp.Grasp) -> str:
    """잡는 법 이름 (조각 자기 좌표의 칸 + 닫는 축) — 조각이 조금 밀려도 같은 이름이다."""
    return f"{[tuple(c) for c in g.cells]} {g.axis}"


def _note_grasp(g: grasp.Grasp, obs: dict) -> None:
    """어떤 잡는 법으로 어디를 잡으려 했나 (빗나간 자리 기록에도 쓴다)."""
    obs.update(
        grasp_cells=[list(c) for c in g.cells],
        grasp_key=grasp_key(g),
        grasp_at_mm=[*g.center_mm],
        grasp_yaw_deg=g.yaw_deg,
    )


class _Planned(NamedTuple):
    """pick_hold 가 고른 계획."""

    plan: motion.Plan
    grasp: grasp.Grasp
    down: motion.Step  # "A 로 내려감"
    corners: list  # 조각 칸 꼭짓점 (매트)
    tilt: float = 0.0  # 집게를 기울인 각도 (결정 14)


def _split(plan: motion.Plan, last: str) -> tuple[list[motion.Step], list[motion.Step]]:
    """이름이 last 인 걸음까지 · 그 뒤."""
    i = next(i for i, st in enumerate(plan.steps) if st.name == last) + 1
    return plan.steps[:i], plan.steps[i:]


class _Sent:
    """팔 감싸기: 실제로 보낸 move_joints 목표를 적는다 (열기 명령을 보냈는지 알려고, P2-2).

    팔은 관절을 읽은 뒤 걸음마다 should_stop 을 묻고 보낸다. 둘째로 물으면 첫 걸음은 보낸 것이라
    그때 적는다 — 그 전에 실패하면 (관절 읽기 · 첫 걸음 보내기 실패) 안 보낸 것이다 (Codex R9-F2).
    """

    def __init__(self, arm, log: list):
        object.__setattr__(self, "_arm", arm)
        object.__setattr__(self, "_log", log)

    # 빈 집게 이어 움직이기 (motion.execute → move_path) 는 쓰지 않는다 — 넘기면 이 감싸기의
    # 검사 · 기록을 건너뛴다. None 이면 execute 가 예전처럼 한 걸음씩 move_joints 로 간다 (12/15)
    move_path = None

    def __getattr__(self, name):
        return getattr(self._arm, name)

    def __setattr__(self, name, value):  # 쓰기도 실제 팔에 (motion.note_grip 의 grip_state)
        setattr(self._arm, name, value)

    def move_joints(self, target, speed_pct: float = 20, should_stop=None):
        asked = {"n": 0}

        def step() -> bool:
            asked["n"] += 1
            if asked["n"] == 2:
                self._log.append(list(target))
            return should_stop is not None and should_stop()

        res = self._arm.move_joints(target, speed_pct, step)
        if res == "SUCCESS" and asked["n"] < 2:  # 한 걸음이거나 should_stop 을 안 부르는 팔
            self._log.append(list(target))
        return res


class _HandChecked:
    """팔 감싸기: 움직이라는 명령을 보내기 바로 직전에 받을 손을 한 번 더 본다 (Codex F2).

    motion.execute 는 걸음마다 먼저 손을 보고 관절을 읽은 뒤 명령을 보낸다. 그 사이에 손이
    빠져도 명령이 나가지 않게, 빠졌으면 명령 대신 "ESTOP" 을 돌려준다 (execute 가 팔을 세움).
    last(): 주면 팔이 관절을 읽고 첫 걸음을 보내기 바로 직전에 (should_stop 자리에서) 한 번 더
        본다. 기다리지 않는 검사여야 한다 — 걸음 시각이 밀리면 몰아서 보낸다 (Codex R9-F1).
    """

    def __init__(self, arm, hand: Callable[[], str], last: Callable[[], str] | None = None):
        object.__setattr__(self, "_arm", arm)
        object.__setattr__(self, "_hand", hand)
        object.__setattr__(self, "_last", last)

    # 빈 집게 이어 움직이기 (motion.execute → move_path) 는 쓰지 않는다 — 넘기면 이 감싸기의
    # 검사 · 기록을 건너뛴다. None 이면 execute 가 예전처럼 한 걸음씩 move_joints 로 간다 (12/15)
    move_path = None

    def __getattr__(self, name):
        return getattr(self._arm, name)

    def __setattr__(self, name, value):  # 쓰기도 실제 팔에 (motion.note_grip 의 grip_state)
        setattr(self._arm, name, value)

    def move_joints(self, target, speed_pct: float = 20, should_stop=None):
        if self._hand():
            return "ESTOP"
        if self._last is None:
            return self._arm.move_joints(target, speed_pct, should_stop)
        asked = []

        def stop_now() -> bool:
            if not asked:
                asked.append(True)
                if self._last():
                    return True
            return should_stop is not None and should_stop()

        return self._arm.move_joints(target, speed_pct, stop_now)


class BandHandover:
    """건넴 띠 건네기 실행. arms = {보정 id: 팔} (넘겨받은 것만 쓴다).

    band_x: 건넴 띠 x 범위 (config/zones.yaml handover_band). settings: config/handover_band.yaml.
    slots: 수납칸 {칸 ID: Slot} (config/slots_soma.yaml). 칸별 확인 값(`ArmSetup.slot_grips`)이
        있는 팔(팔 2)은 집는 곳이 확인한 칸 · 방향일 때만 집는다 (pick_place 와 같은 `_measured`).
        없으면 그 팔은 어디서도 집지 않는다.
    handover_slots · handover_poses: 전달 칸과 가르친 놓는 자세 (config/slots_soma.yaml handover ·
        config/handover_poses.yaml). 쥔 조각을 전달 칸에 놓을 때 (place_held) 쓴다.
    """

    def __init__(
        self,
        arms: Mapping[str, object],
        settings: Settings,
        band_x: tuple[float, float],
        setups: Mapping[str, pk.ArmSetup] | None = None,
        kinematics: Callable[[str], pk.Kinematics] | None = None,
        danger: Callable[[object], Callable[[], str]] = motion.danger_check,
        clock: Callable[[], float] = time.time,
        posture: pk.Posture = pk.flat_posture,
        slots: Mapping[str, Slot] | None = None,
        handover_slots: Mapping[str, Slot] | None = None,
        handover_poses: Mapping[str, Mapping[str, motion.TaughtPlace]] | None = None,
        aligner: Callable | None = None,
        band_y: tuple[float, float] | None = None,
        sees_all: Callable[[], bool] | None = None,
    ):
        self.arms = dict(arms)
        # 작업대에 확실히 모르는 물체가 없나 (WorldLoop.sees_all). None = 모름 → 덜 들지 않는다
        self.sees_all = sees_all
        # 건넴 띠 y (config/zones.yaml). 주면 대기 자리 빈 집게 닫기 전 손끝이 띠 밖인지 본다
        self.band_y = None if band_y is None else (float(band_y[0]), float(band_y[1]))
        # 손목 맞추기 (app/skills/wrist_pick.py). None (기본) 이면 pick_hold 는 지금 방식 그대로
        self.aligner = aligner
        self.cancelled: Callable[[], bool] | None = None  # 작업 취소를 보는 함수 (맞추기만 씀)
        # 전달 칸 {칸 ID: Slot} · 칸 → 팔 → 가르친 놓는 자세 (place_held, 없으면 전달 칸에 안 놓음)
        self.handover_slots = dict(handover_slots or {})
        self.handover_poses = {k: dict(v) for k, v in (handover_poses or {}).items()}
        self.settings = settings
        self.band_x = (float(band_x[0]), float(band_x[1]))
        self.setups = dict(pk.DEFAULT_SETUPS if setups is None else setups)
        self.kinematics = kinematics or pk.real_kinematics
        self.danger = danger
        self.clock = clock
        self.posture = posture
        self.slots = dict(slots or {})

    def usable(self, arm_id: str) -> str | None:
        """그 팔로 집어 건넬 수 없는 이유 (쓸 수 있으면 None)."""
        if arm_id not in (self.settings.left_arm, self.settings.right_arm):
            return f"{arm_id} 는 건넴 띠에 쓰지 않는 팔"
        s = self.setups.get(arm_id)
        if s is None or s.area is None:
            return f"{arm_id} 는 아직 집기를 확인한 범위가 없음"
        if self.arms.get(arm_id) is None:
            return f"{arm_id} 가 연결되지 않음"
        return None

    def _result(self, status, code, obs, t0) -> SkillResult:
        return SkillResult(status, code, obs, t0, self.clock())

    def _run(
        self,
        arm_id: str,
        plan: motion.Plan,
        obs: dict,
        t0: float,
        box,
        hand_ok: Callable[[], str] | None = None,
        sent: list | None = None,
        gate: Callable[[], str] | None = None,
        last: Callable[[], str] | None = None,
        back_from: str | None = None,
    ) -> SkillResult:
        """back_from: 집게 닫기 걸음 이름. 주면 빈 집게로 놓쳤을 때 남은 걸음으로 올라온다
        (_back_from_miss).

        gate(): 명령을 보내기 바로 직전에 통과해야 하는 검사 ("" 이면 통과하고 곧바로 보낸다 —
        관절 읽기 · 길 검사는 그 전에 끝나 있다, Codex R9-F1). arrival.wait_s 동안 기다리며 정지 ·
        모터를 계속 본다 (팔은 서 있다). 끝내 안 되면 observations["no_arrival"] · "hand_gone" 에
        이유를 남기고 그 자리에 선다. 관절을 못 읽은 것 (JOINTS_LOST) 은 손이 아니라 장치 이상이라
        둘 다 남기지 않는다 (R9-F5).
        last(): gate 뒤, 팔이 첫 걸음을 보내기 바로 직전에 기다리지 않고 한 번 더 본다."""
        arm = self.arms[arm_id]
        if sent is not None:
            arm = _Sent(arm, sent)  # 손 검사를 지나 실제로 보낸 명령만 적힌다
        s = self.setups[arm_id]
        tip = self.kinematics(arm_id).tip
        read_motor = self.danger(arm)
        # 무엇이 세웠나: "load" (부하 · 온도) | "motor" (모터를 못 읽음 등) | "hand" | "guard".
        # 끝까지 비어 있는데 섰으면 부르는 쪽이 세운 것 ("cancel") — 조립이 이어 갈지 정할 때 쓴다
        cause = {"v": ""}

        def motor() -> str:
            bad = read_motor()
            if bad:
                load = LOAD_WORDS.search(bad) and "실패" not in bad
                cause["v"] = cause["v"] or ("load" if load else "motor")
            return bad

        def hand() -> str:
            gone = hand_ok() if hand_ok is not None else ""
            if gone:
                obs["hand_gone"] = gone
                cause["v"] = cause["v"] or "hand"
            return gone

        base_guard = motion.step_guard(tip, box)

        def guard(*a, **kw) -> str:
            bad = base_guard(*a, **kw)
            if bad:
                cause["v"] = cause["v"] or "guard"
            return bad

        blocked = {"why": ""}

        def wait_gate() -> str:
            end = time.monotonic() + self.settings.arrival.wait_s
            while True:
                why = gate()
                if not why:
                    return ""
                if time.monotonic() >= end:
                    if why != JOINTS_LOST:
                        obs["no_arrival"] = obs["hand_gone"] = why
                    return why
                # hand_ok (가는 중 규칙) 는 여기서 안 본다 — 가려서 안 보이는 시간은 gate 가 잰다
                bad = "정지" if getattr(arm, "stopped", False) else motor()
                if bad:
                    return bad
                time.sleep(0.05)

        def danger() -> str:
            # 받을 손이 띠에서 빠졌으면 그 자리에 선다 (빈 띠 위에서 열지 않게)
            return motor() or hand()

        def before_send() -> str:
            blocked["why"] = hand() if gate is None else wait_gate()
            return blocked["why"]

        def first_step() -> str:
            why = last()
            if why:
                blocked["why"] = obs["no_arrival"] = obs["hand_gone"] = why
            return why

        if hand_ok is not None or gate is not None:
            # 명령을 보내기 바로 직전에도 손을 본다
            arm = _HandChecked(arm, before_send, None if last is None else first_step)

        try:
            r = motion.execute(
                arm,
                plan,
                s.speed_pct,
                s.close_pct,
                s.open_pct,
                danger,
                guard=guard,
                squeeze_pct=s.squeeze_pct,
                stop_on_missed=back_from is None,
            )
            if back_from is not None and r.status == "MISSED":
                tail = _split(plan, back_from)[1]
                r = self._back_from_miss(arm, tail, s, danger, guard, r, obs)
        except Exception as e:  # 통신 오류 등 — 팔을 세우고 실패로
            pk._MoveSkill._stop(arm)
            return self._result("HOLD", "STATE_INVALID", {**obs, "error": str(e)}, t0)
        if r.status == "ESTOP" or "hand_gone" in obs:
            obs["stop_cause"] = cause["v"] or "cancel"
            try:  # 선 직후 관절: 풀린 뒤 팔이 밀렸는지 견준다
                q = arm.read_joints()
            except Exception:
                q = None
            if q:
                obs["stop_joints"] = [float(v) for v in q]
        said = r.message or blocked["why"]
        obs.update(run_status=r.status, run_at=r.at, run_message=said, duration_s=r.seconds)
        if r.stop_failed:  # 세우며 보낸 정지가 실패 — 정지로 올려 사람에게 알린다 (Codex 재검토)
            obs["stop_failed"] = r.stop_failed
        code = {
            "ESTOP": "ESTOP",
            "MISSED": "GRASP_FAILED",
            "NOT_RELEASED": "PLACE_MISMATCH",
            "GRIP_BLOCKED": "STATE_INVALID",  # 대기 자리에서 빈 집게가 다 안 닫힘 (12/09)
            "FAILED": "STATE_INVALID",
        }.get(r.status)
        if r.stop_failed:
            code = "ESTOP"
        if code:
            return self._result(pk._MoveSkill._status(code), code, obs, t0)
        return self._result("SUCCESS", None, obs, t0)

    def _open_state(self, arm_id: str, start: Sequence[float]) -> bool | None:
        """집게가 쥔 값보다 눈에 띄게 열렸나. 못 읽으면 None (모름)."""
        try:
            now = self.arms[arm_id].read_joints()
        except Exception:
            now = None
        if now is None:
            return None
        return float(now[motion.GRIPPER]) >= float(start[motion.GRIPPER]) + motion.HOLD_MARGIN_PCT

    def _opened(self, arm_id: str, start: Sequence[float]) -> bool:
        """집게가 쥔 값보다 눈에 띄게 열렸나 (못 읽으면 열렸다고 본다 — 이미 열기 명령을 보냄)."""
        try:
            now = self.arms[arm_id].read_joints()
        except Exception:
            now = None
        if now is None:
            return True
        return float(now[motion.GRIPPER]) >= float(start[motion.GRIPPER]) + motion.HOLD_MARGIN_PCT

    def _held_tip(self, arm_id: str, tip):
        """쥔 조각 위치 계산용 손끝: 그 팔의 위치별 손끝 보정을 자세마다 더한다 (Codex 12/14 F2).

        집기 (pick_hold) 와 같은 기준으로 놓기 · 되돌리기 · 기다리는 자리까지 쓴다.
        """
        s = self.setups.get(arm_id)
        return motion.real_tip(tip, getattr(s, "tip_fix", None))

    def pick_hold(
        self,
        arm_id: str,
        obj: ObjectInfo,
        obstacle_top_mm: float = 25.0,
        seen_top_mm: float | None = None,
        others: Sequence[ObjectInfo] | None = None,
        avoid: Collection[str] = (),
    ) -> SkillResult:
        """obj 를 집어 쥔 채 그 팔 대기 자리로 간다. 성공이면 조각을 쥔 채 멈춰 있다.

        seen_top_mm: 카메라가 본 매트 위 가장 높은 물체 꼭대기 (standby.obstacle_top). 접힌 자세 등
        에서 바로 출발할 때 높이 지나는 바닥에만 쓴다 (Codex 12/13 F1). obstacle_top_mm 은 예전
        그대로 집기 계획 전체의 기준이다.
        others: 카메라가 본 매트 위 다른 물체 (없으면 빈 목록). 주면 바로 출발할 때 A 위 통로로
        내려오는 길에서 손가락이 옆 물체에 닿는지 (Codex 12/13 F1 재검토), 쥐고 대기 자리로 가는
        길이 실제 옆 물체 위로 지나는지 보고, 먼 칸에서 50mm 를 다 못 들면 덜 든다 (결정 13).
        안 주면 (None) 옆을 모르는 것 — 예전 그대로.
        avoid: 앞서 빗나간 잡는 법 (observations["grasp_key"]). 다른 잡는 법이 다 안 될 때만 쓴다
        (결정 17).
        """
        t0 = self.clock()
        obs: dict = {"arm": arm_id, "object": obj.id, "stage": "plan"}
        why = self.usable(arm_id)
        if why:
            return self._result("FAILED", "OUT_OF_REACH", {**obs, "reason": why}, t0)
        cells = self.posture(obj)
        if cells is None or obj.yaw_deg is None or not pk._height_ok(obj, cells):
            # 조각을 돌리거나 다시 놓으면 풀린다 (조립은 옮길 때까지 다시 집지 않음)
            obs["piece_pose_refused"] = True
            return self._result("FAILED", "GRASP_FAILED", {**obs, "reason": "자세 · 방향 모름"}, t0)
        s = self.setups[arm_id]
        kin = self.kinematics(arm_id)
        if kin.frame is None:
            return self._result(
                "FAILED", "STATE_INVALID", {**obs, "reason": "집게 축 계산 없음"}, t0
            )
        start = self.arms[arm_id].read_joints()
        if start is None:
            return self._result("HOLD", "STATE_INVALID", {**obs, "reason": "관절 읽기 실패"}, t0)
        try:
            found, reasons, grasps = self._plan_hold(
                arm_id, obj, cells, start, obstacle_top_mm, seen_top_mm, others, avoid
            )
        except motion.StartOutsideArea as e:
            obs.update(reason=str(e), start_outside={arm_id: {"tip_mm": list(e.tip_mm)}})
            return self._result("FAILED", "OUT_OF_REACH", obs, t0)
        if found is None:
            code = "GRASP_FAILED" if not grasps else "OUT_OF_REACH"
            # 잡는 법마다 자리 · 방향 · 확인 범위로 거절 — 조각을 옮기거나 돌리면 풀릴 수 있다
            obs["piece_pose_refused"] = True
            return self._result("FAILED", code, {**obs, "reasons": reasons}, t0)
        if self.aligner is not None:
            arm = self.arms[arm_id]
            made = self.aligner(
                arm_id,
                arm,
                obj,
                cells,
                setup=s,
                kin=kin,
                danger=self.danger(arm),
                cancelled=self.cancelled,
            )
            if isinstance(made, str):  # 맞추기를 못 씀 → 위 카메라 값으로 집는다
                obs.update(wrist_aligned=False, wrist_reason=made)
            elif made is not None:
                return self._pick_aligned(
                    made, arm_id, obj, cells, found, obstacle_top_mm, obs, t0, others, avoid
                )
        return self._run_hold(arm_id, found, obs, t0)

    def _plan_hold(
        self,
        arm_id: str,
        obj: ObjectInfo,
        cells,
        start: Sequence[float],
        obstacle_top_mm: float,
        seen_top_mm: float | None = None,
        others: Sequence[ObjectInfo] | None = None,
        avoid: Collection[str] = (),
    ) -> tuple[_Planned | None, list[str], list]:
        """잡는 법을 차례로 풀어 처음 되는 계획. → (계획 | None, 거절 이유들, 잡는 법 후보).

        avoid 의 잡는 법은 맨 뒤로 미룬다 (앞서 빗나감).
        집게를 세워서 다 안 되면 조금 기울여 다시 찾는다 (결정 14). 옆 조각을 알 때만 — 기운 손가락
        윗부분이 닿는지 봐야 하므로, 확실하지 않은 검출이 있어도 (sees_all) 안 한다.
        접힌 자리에서 바로 못 간 것이면 기울이지 않고 먼저 편다.

        출발 자세가 네모 밖이면 motion.StartOutsideArea (잡는 법을 바꿔도 같다).
        """
        s = self.setups[arm_id]
        upright = self.kinematics(arm_id)
        wait = self.settings.wait_mm[arm_id]
        wait_box = self.settings.side_box(arm_id, self.band_x)
        corners = grasp.piece_corners(cells, obj.pose_mm[:2], obj.yaw_deg, pk.CUBE_MM)
        reasons: list[str] = []
        grasps = grasp.plan_grasps(cells, obj.pose_mm[:2], obj.yaw_deg, pk.CUBE_MM, s.max_open_mm)
        # 접힌 자세면 준비 자세를 거치지 않고 그 자리에서 든 뒤 바로 A 위로 (결정 4, 12/12)
        pass_top = max(obstacle_top_mm, seen_top_mm or 0.0)
        ap = pk.fold_approach(upright, arm_id, start, pass_top, s.area)
        near = None if others is None else tuple(self._obstacles(others))  # None = 옆을 모름
        less_ok = self.sees_all is not None and bool(self.sees_all())
        # 덜 들기 (결정 13) 는 받침 앞 칸이면 다 못 봤어도 해 본다. 기울여 잡기는 그대로 less_ok
        lift_ok = pk.lift_less_ok(less_ok, obj.slot_id)
        # 바로 출발할 때 A 위 통로로 내려오는 길: 빈 집게 손가락이 옆 물체에 닿지 않게 (F1)
        clear = None
        if ap is not None and near:
            reach = motion.OPEN_GAP_MM / 2 + motion.FINGER_THICK_MM
            clear = (near, reach, None, True, None)
        # 칸 네모 밖 조각 (결정 5) 은 옆 조각과 붙어 있을 수 있다 → 내려갈 때 연 손가락도 본다
        home = self.slots.get(obj.slot_id or "")
        off_slot = obj.slot_id is None or (home is not None and pk._slot_gap(obj, home) > 0.0)
        cut: motion.StartOutsideArea | None = None  # 접힌 자리에서 A 위로 가는 길이 안 선 잡는 법
        cut_tilted = False
        order = [(t, g) for t in pk.tilts(upright) for g in grasp.lower_first(grasps)]
        for tilt, g in sorted(order, key=lambda tg: (grasp_key(tg[1]) in avoid, tg[0])):
            if tilt and (near is None or not less_ok or (cut is not None and not cut_tilted)):
                continue  # 빗나간 적 있어 뒤로 미룬 곧게 잡는 법이 남아 있을 수 있다
            kin = pk.tilt_kin(upright, tilt)
            gz = float(g.center_mm[2])
            if s.min_grasp_z is not None and gz < s.min_grasp_z:
                reasons.append(f"잡는 높이 {gz:.1f}mm 미확인")
                continue
            a = motion.Spot(g.center_mm[0], g.center_mm[1], g.yaw_deg)
            if not motion.inside(s.area, a.x, a.y):
                reasons.append(f"집는 곳 ({a.x:.0f}, {a.y:.0f}) 가 확인한 범위 밖")
                continue
            try:  # 칸별 확인 값이 있는 팔: 확인한 칸 · 방향만, 잡는 높이 · 닫힘 보정은 그 칸 값
                gz, shift = pk._measured(s, self.slots, a, gz, "집는 곳")
                shift = (shift[0], shift[1] - FIXED_GAP_EXTRA_MM)
            except ValueError as e:
                reasons.append(str(e))
                continue
            if near is not None:  # 칸 안 조각은 모르는 물건 옆에서만 본다
                fence = near if off_slot else pk.only_unknown(near)
                bad = pk.spot_problem(obj, cells, corners, g, gz, fence) if fence else ""
                if bad:
                    reasons.append(bad)
                    continue
            try:
                ga = motion.aim_grasp(
                    kin.solve, kin.axes, a, s.above_mm, None, shift, s.mat_bias, s.tip_fix
                )
                held_tip = motion.real_tip(kin.tip, s.tip_fix)  # 자세마다 위치별 어긋남 (F2)

                def make(aim, gz=gz, kin=kin, held_tip=held_tip):
                    return plan_pick_hold(
                        kin.solve,
                        kin.tip,
                        start if ap is None else None,
                        aim.tip,
                        wait,
                        wait_box,
                        s.open_pct,
                        s.close_pct,
                        gz,
                        s.above_mm,
                        s.area,
                        kin.limits,
                        lambda q, c=corners: motion.held_low(held_tip, kin.frame, q, c),
                        obstacle_top_mm,
                        a_seed=aim.seed,
                        obstacles=near,
                        shape_at=lambda q, c=corners: motion.held_shapes(
                            held_tip, kin.frame, q, c, motion.HELD_GAP_MM
                        ),
                        less_ok=lift_ok,
                    )

                plan = motion.plan_grasp(kin.axes, make, ga, a, shift, s.mat_bias, s.tip_fix)
                down = next(st for st in plan.steps if st.name == "A 로 내려감")
                if tilt:
                    r = kin.frame(down.joints[:5])
                    bad = pk.tilt_problem(obj, cells, corners, g, gz, near, r)
                    if bad:
                        raise ValueError(f"{bad} (집게 기울임)")
                    plan.notes.append(f"집게를 {tilt:.0f}° 기울여 잡음 (세워서는 안 됨)")
                if ap is not None:
                    if clear is not None:
                        first = replace(plan.steps[0], guard_clear=clear)
                        plan = motion.Plan([first, *plan.steps[1:]], plan.notes)
                    try:
                        plan = motion.join_approach(kin.tip, plan, ap)
                    except motion.StartOutsideArea as e:  # 다른 잡는 법은 A 위가 달라 될 수 있다
                        cut, cut_tilted = e, bool(tilt)
                        if not tilt:
                            reasons.append(f"{g.cells}: {e}")
                        continue
            except motion.StartOutsideArea:
                raise
            except Exception as e:  # IK 못 풂 · 범위 밖 → 다음 잡는 법
                if not tilt:  # 기울여서도 안 된 까닭은 남기지 않는다
                    reasons.append(f"{g.cells}: {e}")
                continue
            return _Planned(plan, g, down, corners, tilt), reasons, grasps
        if cut is not None:  # 접힌 자리에서 바로 못 감 — 두뇌가 대기 자세로 편 뒤 다시 한다
            raise cut
        return None, reasons, grasps

    def _hold_box(self, arm_id: str):
        wait_box = self.settings.side_box(arm_id, self.band_x)
        return motion.cover_area(self.setups[arm_id].area, wait_box)

    def _note_hold(self, found: _Planned, obs: dict) -> None:
        obs.update(stage="run", notes=found.plan.notes)
        _note_grasp(found.grasp, obs)
        obs["held"] = _held_shape(found)

    def grip_check(self, arm_id: str) -> SkillResult:
        """지금 자리에서 집게를 닫아 빈 집게인지 본다 (12/17 사용자, 놓친 뒤 접기 전). 팔은 그대로.

        SUCCESS observations["grip"]: "empty" (다 닫힘 · 이미 빈 집게로 확인함) · "held" (무언가
        끼어 덜 닫힘 — 쥔 자리에서 멈추고 더 조이지 않는다, motion.execute 의 쥔 집게 값).
        FAILED · HOLD: 모름 (집게가 반쯤 닫힘 · 못 읽음 · 정지) — 이유는 observations["reason"].
        """
        t0 = self.clock()
        obs: dict = {"arm": arm_id, "stage": "grip_check"}
        why = self.usable(arm_id)
        if why:
            return self._result("FAILED", "OUT_OF_REACH", {**obs, "reason": why}, t0)
        arm, s = self.arms[arm_id], self.setups[arm_id]
        if motion.grip_state(arm) == motion.GRIP_EMPTY:
            return self._result("SUCCESS", None, {**obs, "grip": "empty"}, t0)
        q = arm.read_joints()
        if q is None:
            return self._result("HOLD", "STATE_INVALID", {**obs, "reason": "관절 읽기 실패"}, t0)
        if float(q[motion.GRIPPER]) < s.open_pct - 2 * motion.HOLD_MARGIN_PCT:
            why = f"집게가 열려 있지 않음 ({float(q[motion.GRIPPER]):.0f}%)"
            return self._result("FAILED", "STATE_INVALID", {**obs, "reason": why}, t0)
        here = tuple(float(v) for v in q[:5])
        plan = motion.Plan(
            [
                motion.Step("집게 닫아 보기", (*here, s.close_pct), "close"),
                # 끼었으면 이 걸음부터 쥔 집게 값으로 보낸다 — 닫기값으로 계속 밀지 않게 (과열)
                motion.Step("쥔 채 그대로", (*here, s.close_pct)),
            ]
        )
        r = motion.execute(
            arm,
            plan,
            s.speed_pct,
            s.close_pct,
            s.open_pct,
            self.danger(arm),
            squeeze_pct=s.squeeze_pct,
            stop_on_missed=False,
        )
        if r.status == "MISSED":
            return self._result("SUCCESS", None, {**obs, "grip": "empty"}, t0)
        if r.status == "DONE" and motion.grip_state(arm) == motion.GRIP_HELD:
            return self._result("SUCCESS", None, {**obs, "grip": "held"}, t0)
        obs.update(reason=f"{r.at}: {r.message}", run_status=r.status)
        return self._result("HOLD", "ESTOP" if r.status == "ESTOP" else "STATE_INVALID", obs, t0)

    def _run_hold(self, arm_id: str, found: _Planned, obs: dict, t0: float) -> SkillResult:
        self._note_hold(found, obs)
        box = self._hold_box(arm_id)
        return self._run(arm_id, found.plan, obs, t0, box, back_from=CLOSING_STEP)

    def _back_from_miss(
        self,
        arm,
        tail: list[motion.Step],
        s,
        danger: Callable[[], str],
        guard,
        missed: motion.RunResult,
        obs: dict,
    ) -> motion.RunResult:
        """빈 집게가 다 닫힌 놓침 → 팔을 세우지 않고 집으러 온 길로 올라가 대기 자리로.

        12/16 사용자 결정: 낮게 선 채 남으면 조각이 가려 다시 볼 수 없고 사람이 팔을 빼야 했다.
        tail 은 집기 계획에서 닫기 뒤에 남은 걸음 (계획 때 검사한 길), 걸음마다 검사도 그대로다.
        덜 닫힘 · 못 읽음 (쥐었을 수 있음) · 정지 · 취소면 움직이지 않는다.
        """
        if (
            missed.stop_failed
            or getattr(arm, "stopped", False)
            or motion.grip_state(arm) != motion.GRIP_EMPTY
        ):
            return missed
        obs["grip_empty"] = True
        if self.cancelled is not None and self.cancelled():
            pk._MoveSkill._stop(arm)
            return missed
        back = motion.execute(
            arm,
            motion.Plan(tail),
            s.speed_pct,
            s.close_pct,
            s.open_pct,
            danger,
            guard=guard,
            squeeze_pct=s.squeeze_pct,
        )
        if back.status == "DONE":
            obs["back_from_miss"] = True
            return missed
        obs["back_failed"] = f"{back.at}: {back.message}"
        if back.status == "ESTOP" or back.stop_failed:
            # 올라가다 정지 — 정지로 올린다. run_at 은 닫기 걸음 그대로 (쥔 채 선 것이 아니다)
            return replace(
                missed, status="ESTOP", message=back.message, stop_failed=back.stop_failed
            )
        return missed

    def _pick_aligned(
        self,
        aligner,
        arm_id: str,
        obj: ObjectInfo,
        cells,
        first: _Planned,
        obstacle_top_mm: float,
        obs: dict,
        t0: float,
        others: Sequence[ObjectInfo] | None = None,
        avoid: Collection[str] = (),
    ) -> SkillResult:
        """손목으로 맞춘 자리로 다시 계획해 집고, 잡힘을 확인한 뒤 대기 자리로.

        순서: 위 카메라 계획의 "조각 위" 까지 → 손목 맞추기 → 고친 자리로 계획해 "A 위로 들기" 까지
        → 잡힘 확인 (aligner) → 남은 걸음. 맞추기를 건너뛰면 팔을 움직이기 전이라 위 계획 그대로.
        """
        arm = self.arms[arm_id]
        s = self.setups[arm_id]
        box = self._hold_box(arm_id)
        tip = self.kinematics(arm_id).tip
        done: dict = {}
        missed = set(avoid)  # 빗나간 잡는 법

        def run_steps(steps, who, **kw) -> motion.RunResult:
            r = motion.execute(
                who,
                motion.Plan(steps),
                s.speed_pct,
                s.close_pct,
                s.open_pct,
                self.danger(arm),
                guard=motion.step_guard(tip, box),
                squeeze_pct=s.squeeze_pct,
                **kw,
            )
            if r.stop_failed:  # 튜플 · GraspRun 으로 바뀌며 사라지지 않게 따로 둔다 (Codex 4차)
                done["stop_failed"] = r.stop_failed
            return r

        def approach() -> tuple[str, str] | None:
            r = run_steps(_split(first.plan, "A 위 (집게 열기)")[0], arm)
            if r.status == "DONE":
                return None
            return ("ESTOP" if r.status == "ESTOP" else "STATE_INVALID"), f"{r.at}: {r.message}"

        def grasp_once(obj_c: ObjectInfo) -> wg.GraspRun:
            now = arm.read_joints()
            if now is None:
                return wg.GraspRun("FAILED", message="관절 읽기 실패")
            try:
                # 이미 A 위에 있다 (접힌 자세가 아님) — 높이 지나기를 쓰지 않으니 본 높이는 안 넘김
                got, reasons, _ = self._plan_hold(
                    arm_id, obj_c, cells, now, obstacle_top_mm, others=others, avoid=missed
                )
            except motion.StartOutsideArea as e:
                return wg.GraspRun("OUT_OF_REACH", message=str(e))
            if got is None:
                return wg.GraspRun("OUT_OF_REACH", message="; ".join(reasons))
            head, tail = _split(got.plan, "A 위로 들기")
            sent: list = []
            r = run_steps(head, _Sent(arm, sent), stop_on_missed=False)
            up = tuple(head[-1].joints[:5])
            if r.status == "MISSED":  # 다시 잡을 때는 다른 잡는 법부터 (결정 17)
                _note_grasp(got.grasp, obs)
                if grasp_config.load().retry_other:
                    missed.add(grasp_key(got.grasp))
            if r.status != "DONE":
                return wg.GraspRun(r.status, up, f"{r.at}: {r.message}")
            # 마지막에 보낸 집게 값 = 쥔 위치 − squeeze. 남은 걸음도 이 값으로 (과열 방지)
            done.update(planned=got, tail=tail, grip=float(sent[-1][motion.GRIPPER]))
            return wg.GraspRun("LIFTED", up)

        try:
            res = aligner.run(obj, grasp=grasp_once, approach=approach)
        except Exception as e:  # 카메라 · 모델 · 통신 오류 — 팔을 세우고 실패로
            pk._MoveSkill._stop(arm)
            obs.update(stage="run", error=str(e), run_status="FAILED")
            if done.get("stop_failed"):
                obs.update(stop_failed=done["stop_failed"], run_status="ESTOP")
                return self._result("HOLD", "ESTOP", obs, t0)
            return self._result("HOLD", "STATE_INVALID", obs, t0)
        obs.update(res.observations())
        if done.get("stop_failed"):
            # 세우며 보낸 정지가 실패 — ESTOP 으로 돌려 hub 가 ■ 정지로 올리게 (멀티탭 경고)
            obs.update(stage="run", stop_failed=done["stop_failed"], run_status="ESTOP")
            return self._result("HOLD", "ESTOP", obs, t0)
        if res.status == "SKIPPED":
            return self._run_hold(arm_id, first, obs, t0)
        obs.update(stage="run", wrist_steps=res.steps)
        if res.status != "SUCCESS":
            obs["reason"] = res.reason
            # 멈추고 사람이 볼 일 (HOLD) · 손이 보임: 팔을 세운다
            if res.status == "HOLD" or res.code == "ARM_CONFLICT":
                pk._MoveSkill._stop(arm)
            if bool(getattr(arm, "stopped", False)):
                obs["run_status"] = "ESTOP" if res.code == "ESTOP" else "FAILED"
            elif res.status == "FAILED" and res.code == "GRASP_FAILED":
                # 집게에 무언가 끼었을 때 집은 칸에 되돌릴 자세 — 처음 위 카메라 값으로 계산한 집기
                # (12/17 사용자: 손목으로 고친 자세는 못 잡으면 남지 않는다). "held" 가 아니다 —
                # 쥔 것으로 보지 않게 (조립은 집게가 끼었을 때만 이 값을 쓴다)
                obs["held_guess"] = _held_shape(first)
                # 못 집고 낮게 (또는 보는 자리에) 남는다 → 빈 집게로 들어 대기 자리로 (12/16)
                back = self.carry_back(arm_id, None, others=[*(others or ()), obj])
                if back.status == "SUCCESS":
                    obs["back_from_miss"] = True
                else:
                    obs["back_failed"] = back.observations.get("reason") or back.failure_code
                    if back.failure_code == "ESTOP":
                        obs["run_status"] = "ESTOP"
                        return self._result("HOLD", "ESTOP", obs, t0)
            return self._result(res.status, res.code, obs, t0)
        got = done["planned"]
        tail = [
            replace(st, joints=(*st.joints[:5], done["grip"]))
            if st.joints[motion.GRIPPER] == s.close_pct
            else st
            for st in done["tail"]
        ]
        self._note_hold(got, obs)
        return self._run(arm_id, motion.Plan(tail, got.plan.notes), obs, t0, box)

    def hand_over(
        self,
        arm_id: str,
        hand_xy: Sequence[float],
        hand_ok: Callable[[], str] | None = None,
        arrived: Callable[[], str] | None = None,
        held: Mapping | None = None,
        hand_top_mm: float | None = None,
        *,
        on_release: Callable[[float], None] | None = None,
    ) -> SkillResult:
        """쥔 조각을 손 위 (hand_xy, 정한 높이) 에 놓고 대기 자리로 물러난다.

        hand_top_mm: 잰 손 윗면 높이 (매트 위 mm, 이보다 높지 않다고 보는 값). 주고 설정
        hand_height.use 가 켜져 있으면 그 위로 놓는 높이를 정한다 (give_z). 없으면 hand_z_mm.

        held: pick_hold 결과의 observations["held"]. 2층 칸을 잡은 조각은 손끝보다 더 아래로
        나오므로 그만큼 높은 데서 놓는다 (give_z). 안 주면 1층 칸을 잡은 것으로 본다.

        arrived(): 위 카메라가 놓을 곳에서 "손바닥 위 그리퍼 도착" 을 지금 보면 "", 아니면 이유
        (hand3_v3). 주면 손끝이 놓을 곳에 오고(arrival.xy_mm · z_mm) arrived() 가 "" 일 때만 집게를
        연다 — arrival.wait_s 안에 안 되면 열지 않고 그 자리에 선다 (observations["no_arrival"]).
        안 주면 예전처럼 hand_ok 만 본다.

        hand_ok(): 받을 손이 아직 놓을 곳 가까이 있으면 "", 아니면 이유. 손 위로 가는 동안과
        집게를 열기 직전 · 여는 동안 본다. 빠지면 팔이 그 자리에 서고
        observations["hand_gone"] 에 이유가 남는다 (ESTOP).
        집게를 연 뒤에는 observations["released"] = True — 물러나기가 멈춰도 조각은 건넨 것이다
        (물러날 때는 손을 보지 않는다. 로봇 구역 손 정지는 두뇌가 맡는다).
        on_release 는 열기 단계가 성공했을 때 그 시각을 받고, 팔은 이어서 물러난다.
        """
        t0 = self.clock()
        obs: dict = {"arm": arm_id, "hand_mm": [float(hand_xy[0]), float(hand_xy[1])]}
        why = self.usable(arm_id)
        if why:
            return self._result("FAILED", "OUT_OF_REACH", {**obs, "reason": why}, t0)
        s = self.setups[arm_id]
        kin = self.kinematics(arm_id)
        box = self.settings.side_box(arm_id, self.band_x)
        start = self.arms[arm_id].read_joints()
        if start is None:
            return self._result("HOLD", "STATE_INVALID", {**obs, "reason": "관절 읽기 실패"}, t0)
        try:
            hand_z = self.give_z(arm_id, held, hand_top_mm)
            obs["give_z_mm"] = round(hand_z, 1)
            if hand_top_mm is not None:
                obs["hand_top_mm"] = round(float(hand_top_mm), 1)
            plan = plan_hand_over(
                kin.tip,
                start,
                hand_xy,
                hand_z,
                self.settings.wait_mm[arm_id],
                box,
                s.open_pct,
                kin.limits,
                close_pct=s.close_pct,
                away=band_away(self.band_y),
                base_z=self.settings.hand_z_mm,
            )
        except Exception as e:
            return self._result("FAILED", "OUT_OF_REACH", {**obs, "reason": str(e)}, t0)
        obs["notes"] = plan.notes
        give = motion.Plan(plan.steps[:2], plan.notes)  # 손 위로 · 집게 열기
        back = motion.Plan(plan.steps[2:], [])  # 대기 자리로 물러나기 · 빈 집게 닫기
        sent: list = []  # 실제로 보낸 명령 — 열기를 안 보냈으면 놓은 것이 아니다 (Codex R9-F2)
        if arrived is None:
            r = self._run(arm_id, give, obs, t0, box, hand_ok, sent)
        else:
            r = self._run(arm_id, motion.Plan(give.steps[:1], give.notes), obs, t0, box, hand_ok)
            if r.status == "SUCCESS":

                def gate() -> str:
                    return self._off_hand(arm_id, hand_xy, hand_z) or arrived()

                only_open = motion.Plan(give.steps[1:], [])
                r = self._run(arm_id, only_open, obs, t0, box, hand_ok, sent, gate, arrived)
        if r.status != "SUCCESS":
            opening = any(abs(t[motion.GRIPPER] - s.open_pct) < 1e-6 for t in sent)
            if opening and self._opened(arm_id, start):
                obs["released"] = True  # 여는 중에 멈춤 — 조각은 손에 건넸거나 떨어졌다
            return r
        obs["released"] = True
        if on_release is not None:
            on_release(self.clock())
        return self._run(arm_id, back, obs, t0, box)

    def give_z(self, arm_id: str, held: Mapping | None, hand_top_mm: float | None = None) -> float:
        """손바닥 위에서 놓는 손끝 높이: hand_z_mm + 조각이 1층 칸을 잡았을 때보다 더 나온 만큼.

        hand_z_mm 은 1층 칸 (손끝이 조각 바닥에서 12.5mm) 기준이다. 2층 칸을 잡으면 조각 바닥이
        25mm 더 낮아 받는 손을 누를 수 있다 → 조각 바닥이 같은 높이에 오게 올린다.

        hand_top_mm (결정 20): 잰 손 윗면 + clear_mm 에 조각 바닥이 오게 한다. 손이 max_z_mm 로도
        모자라게 높으면 ValueError — 고정 높이로 내려가 손을 누르지 않는다.
        """
        z, rule = float(self.settings.hand_z_mm), self.settings.hand_height
        low = motion.GRASP_Z_MM + self._below(arm_id, held)  # 손끝에서 조각 바닥까지
        if hand_top_mm is None or not rule.use:
            return z + low - motion.GRASP_Z_MM
        top = float(hand_top_mm)
        if not math.isfinite(top):
            raise ValueError("잰 손 높이가 숫자가 아님 — 놓는 높이를 모름")
        want = top + rule.clear_mm + low
        if want > rule.max_z_mm:
            raise ValueError(f"손이 너무 높음 (손 윗면 {top:.0f}mm) — 손을 조금 낮춰 주세요")
        return max(want, rule.min_z_mm)

    def _below(self, arm_id: str, held: Mapping | None) -> float:
        """1층 칸을 잡았을 때보다 조각이 손끝 아래로 더 나온 만큼 (mm)."""
        if held is None:
            return 0.0
        lows = [float(c[2]) for c in held["corners"]]
        tip_z = float(self.kinematics(arm_id).tip(held["q_grasp"])[2])
        # 1층으로 보고 낮게 놓지 않게 (Codex R14-F9)
        if not all(math.isfinite(v) for v in (*lows, tip_z)):
            raise ValueError("쥔 조각 모양에 숫자가 아닌 값이 있습니다 — 놓는 높이를 모름")
        return max(0.0, tip_z - min(lows) - motion.GRASP_Z_MM)

    def _off_hand(self, arm_id: str, hand_xy: Sequence[float], hand_z: float) -> str:
        """손끝이 놓을 곳 (hand_xy, 높이 hand_z) 에 왔으면 "", 아니면 이유 (관절로 계산)."""
        q = self.arms[arm_id].read_joints()
        if q is None:
            return JOINTS_LOST
        x, y, z = (float(v) for v in self.kinematics(arm_id).tip(q[:5])[:3])
        xy = math.hypot(x - float(hand_xy[0]), y - float(hand_xy[1]))
        dz = abs(z - hand_z)
        a = self.settings.arrival
        if xy <= a.xy_mm and dz <= a.z_mm:  # nan 은 여기서 걸러진다
            return ""
        return f"팔이 놓을 곳에 덜 옴 (수평 {xy:.0f}mm · 높이 {dz:.0f}mm 차이)"

    # ---------- 전달 칸에 놓기 · 대기 자리로 돌아가기 (next-piece-flow.md 2-1) ----------
    def _wide(self, arm_id: str) -> Box | None:
        """그 팔이 대기 자리 ↔ 전달 칸 사이에서 지나도 되는 네모 (그 팔 쪽 띠 네모 + 전달 칸)."""
        boxes = [self.settings.side_box(arm_id, self.band_x)]
        boxes += [
            pk.place_box(sl)
            for sid, sl in sorted(self.handover_slots.items())
            if arm_id in self.handover_poses.get(sid, {})
        ]
        return motion.cover_area(*boxes)

    def place_held(
        self,
        arm_id: str,
        slot_id: str,
        held: Mapping | None,
        hand_ok: Callable[[], str] | None = None,
        *,
        on_release: Callable[[float], None] | None = None,
    ) -> SkillResult:
        """쥔 조각을 전달 칸 slot_id 에 가르친 자세로 놓고 대기 자리로 돌아온다.

        held: pick_hold 결과의 observations["held"] (잡은 자세 관절 q_grasp · 조각 모서리 corners).
        hand_ok(): 전달 칸 가까이 손이 없으면 "", 있거나 모르면 이유. 명령 직전마다 · 움직이는
        동안 본다 (놓은 뒤 돌아올 때도). 걸리면 그 자리에 서고 observations["hand_gone"] 에 이유.
        집게를 연 뒤에는 observations["released"] = True (조각은 전달 칸에 놓았다).
        on_release 는 열기 단계가 성공했을 때 그 시각을 받는다.
        """
        t0 = self.clock()
        obs: dict = {"arm": arm_id, "slot": slot_id, "stage": "plan"}
        why = self.usable(arm_id)
        if why:
            return self._result("FAILED", "OUT_OF_REACH", {**obs, "reason": why}, t0)
        slot = self.handover_slots.get(slot_id)
        taught = self.handover_poses.get(slot_id, {}).get(arm_id)
        if slot is None or taught is None:
            reason = f"{slot_id} 에 {arm_id} 로 놓는 가르친 자세 없음"
            return self._result("FAILED", "OUT_OF_REACH", {**obs, "reason": reason}, t0)
        kin = self.kinematics(arm_id)
        if kin.frame is None:
            return self._result(
                "FAILED", "STATE_INVALID", {**obs, "reason": "집게 축 계산 없음"}, t0
            )
        try:
            q_grasp = [float(v) for v in held["q_grasp"]]  # type: ignore[index]
            corners = [[float(v) for v in c] for c in held["corners"]]  # type: ignore[index]
            if len(q_grasp) != 5 or not corners or any(len(c) != 3 for c in corners):
                raise ValueError("모양 틀림")
        except Exception:
            obs["piece_refused"] = True  # 다른 조각 · 잡는 법이면 될 수 있다 (P2-6)
            return self._result(
                "FAILED", "STATE_INVALID", {**obs, "reason": "쥔 조각 모양 모름"}, t0
            )
        start = self.arms[arm_id].read_joints()
        if start is None:
            return self._result("HOLD", "STATE_INVALID", {**obs, "reason": "관절 읽기 실패"}, t0)
        low = motion.held_low(self._held_tip(arm_id, kin.tip), kin.frame, q_grasp, corners)
        mid = np.mean(np.asarray(corners, float), axis=0)
        mids = motion.held_points(self._held_tip(arm_id, kin.tip), kin.frame, q_grasp, [mid])
        wide = self._wide(arm_id)
        try:
            plan = plan_place_held(
                kin.tip,
                start,
                taught,
                pk.place_box(slot),
                self.setups[arm_id].open_pct,
                low,
                self.settings.wait_mm[arm_id],
                self.settings.side_box(arm_id, self.band_x),
                center=lambda q: mids(q)[0],
                limits=kin.limits,
                rolls=pk.RELEASE_ROLLS,
                close_pct=self.setups[arm_id].close_pct,
                away=band_away(self.band_y),
            )
        except Exception as e:
            # 쥔 조각 모양 · 잡은 자리로 계산한 거절 — 다른 조각이면 될 수 있다 (P2-6)
            obs["piece_refused"] = True
            return self._result("FAILED", "OUT_OF_REACH", {**obs, "reason": str(e)}, t0)
        obs.update(stage="run", notes=plan.notes)
        give = motion.Plan(plan.steps[:3], plan.notes)  # 칸 위 · 놓는 자세 · 집게 열기
        back = motion.Plan(plan.steps[3:], [])  # 칸 위로 빠지기 · 대기 자리로
        sent: list = []
        open_pct = self.setups[arm_id].open_pct
        r = self._run(arm_id, give, obs, t0, wide, hand_ok, sent)
        if r.status != "SUCCESS":
            # 열기 명령을 실제로 보냈을 때만 열렸는지 본다 (P2-2). 못 읽으면 쥐었는지 모름
            if any(abs(t[motion.GRIPPER] - open_pct) < 1e-6 for t in sent):
                state = self._open_state(arm_id, start)
                if state is None:
                    obs["release_unknown"] = True
                elif state:
                    obs["released"] = True  # 여는 중에 멈춤 — 전달 칸에 놓았거나 떨어졌다
            return r
        obs["released"] = True
        if on_release is not None:
            on_release(self.clock())
        return self._arrived(arm_id, self._run(arm_id, back, obs, t0, wide, hand_ok), obs, t0)

    def place_back(
        self,
        arm_id: str,
        held: Mapping | None,
        hand_ok: Callable[[], str] | None = None,
        others: Sequence[ObjectInfo] = (),
        at_mm: Sequence[float] | None = None,
    ) -> SkillResult:
        """쥔 조각을 집은 자리에 되돌려 놓고 대기 자리로 돌아온다 (F4, plan_place_back).

        at_mm: 주면 집은 자리가 아니라 조각 가운데가 이 (x, y) 에 오게 놓는다 (다른 빈 칸, A3).
        조각 방향은 집을 때 그대로.

        held: pick_hold 결과의 observations["held"] (q_grasp · q_above · q_lift · corners).
        집을 때 계산한 관절을 거꾸로 쓴다 — 없으면 움직이지 않고 거절한다.
        hand_ok(): 그 팔 가까이 로봇 구역 손이 없으면 "", 있거나 모르면 이유. 명령 직전마다 ·
        움직이는 동안 본다. 걸리면 그 자리에 서고 observations["hand_gone"] 에 이유.
        집게를 연 뒤에는 observations["released"] = True (조각은 수납칸에 놓았다).
        others: 지금 World State 의 매트 위 물체 (쥔 조각 빼고). 쥔 조각이 내려가는 길 · 놓는 자리에
        붙는 물체가 있으면 거절한다 (자세를 모르는 물체는 넉넉한 네모, pick_place 와 같음).
        칸이 비었는지는 부르는 쪽(조립 흐름)이 World State 로 본다.
        """
        t0 = self.clock()
        obs: dict = {"arm": arm_id, "stage": "plan"}
        why = self.usable(arm_id)
        if why:
            return self._result("FAILED", "OUT_OF_REACH", {**obs, "reason": why}, t0)
        s = self.setups[arm_id]
        kin = self.kinematics(arm_id)
        if kin.frame is None:
            return self._result(
                "FAILED", "STATE_INVALID", {**obs, "reason": "집게 축 계산 없음"}, t0
            )
        try:
            q_grasp = [float(v) for v in held["q_grasp"]]  # type: ignore[index]
            q_above = [float(v) for v in held["q_above"]]  # type: ignore[index]
            q_lift = [float(v) for v in held.get("q_lift") or q_above]  # type: ignore[union-attr]
            corners = [[float(v) for v in c] for c in held["corners"]]  # type: ignore[index]
            if not corners or any(len(c) != 3 for c in corners):
                raise ValueError("모양 틀림")
        except Exception:
            return self._result(
                "FAILED", "STATE_INVALID", {**obs, "reason": "집은 자세 · 쥔 조각 모양 모름"}, t0
            )
        start = self.arms[arm_id].read_joints()
        if start is None:
            return self._result("HOLD", "STATE_INVALID", {**obs, "reason": "관절 읽기 실패"}, t0)
        box = self._hold_box(arm_id)
        try:
            low = motion.held_low(self._held_tip(arm_id, kin.tip), kin.frame, q_grasp, corners)
            shape = motion.held_shapes(self._held_tip(arm_id, kin.tip), kin.frame, q_grasp, corners)
            if at_mm is not None:
                q_lift, q_above, q_grasp = self._shift_held(
                    arm_id, kin, held, (q_lift, q_above, q_grasp), corners, at_mm, others
                )
            plan = plan_place_back(
                kin.tip,
                start,
                low,
                q_lift,
                q_above,
                q_grasp,
                self.settings.wait_mm[arm_id],
                self.settings.side_box(arm_id, self.band_x),
                s.area,
                s.open_pct,
                kin.limits,
                close_pct=s.close_pct,
                away=band_away(self.band_y),
                obstacles=self._obstacles(others),
                shape_at=shape,
            )
        except Exception as e:
            return self._result("FAILED", "OUT_OF_REACH", {**obs, "reason": str(e)}, t0)
        obs.update(stage="run", notes=plan.notes)
        i = next(i for i, st in enumerate(plan.steps) if st.kind == "open")
        down = motion.Plan(plan.steps[:i], plan.notes)  # 수납칸 위 · 내려감 (쥔 채)
        give = motion.Plan(plan.steps[i : i + 1], [])  # 집게 열기
        back = motion.Plan(
            plan.steps[i + 1 :], []
        )  # 수납칸 위로 빠지기 · 대기 자리로 · 빈 집게 닫기
        r = self._run(arm_id, down, obs, t0, box, hand_ok)
        if r.status != "SUCCESS":
            return r
        # move_joints 성공은 명령을 다 보냈다는 뜻 — 실제로 놓을 자리까지 왔는지 읽어 보고 연다
        # (덜 내려와 높은 곳에서 떨어뜨리지 않게). 매트에 닿아 덜 내려간 몇 mm 는 괜찮다
        why = self._place_off(arm_id, kin, plan.steps[i - 1].joints)
        if why:
            pk._MoveSkill._stop(self.arms[arm_id])
            obs.update(run_status="FAILED", run_at=plan.steps[i - 1].name, reason=why)
            return self._result("HOLD", "STATE_INVALID", obs, t0)
        sent: list = []
        r = self._run(arm_id, give, obs, t0, box, hand_ok, sent)
        if r.status != "SUCCESS":
            # 열기 명령을 실제로 보냈을 때만 열렸는지 본다 (place_held 와 같음). 못 읽으면 모름.
            # NOT_RELEASED (덜 열림 → PLACE_MISMATCH): 조금 열렸어도 조각이 끼여 남았을 수 있어
            # 놓았다고 적지 않고 모름 (Codex F4 재검토 2) — 조립 흐름은 멈추고 사람이 본다
            if any(abs(t[motion.GRIPPER] - s.open_pct) < 1e-6 for t in sent):
                state = self._open_state(arm_id, start)
                if state is None or r.failure_code == "PLACE_MISMATCH":
                    obs["release_unknown"] = True
                elif state:
                    obs["released"] = True
            return r
        obs["released"] = True
        return self._arrived(arm_id, self._run(arm_id, back, obs, t0, box, hand_ok), obs, t0)

    def _shift_held(self, arm_id, kin, held, joints, corners, at_mm, others) -> tuple:
        """집은 길의 관절 (들어 올린 · A 위 · 잡은) 을 조각 가운데가 at_mm 에 오게 옮겨 다시 푼다.

        방향은 집을 때 그대로. 풀린 자세에서 쥔 조각이 원래 모습 그대로 옮겨졌는지 다시 본다
        (손목이 반대쪽으로 풀리면 조각이 180° 돈다). 안 되면 ValueError.
        """
        q_lift, q_above, q_grasp = joints
        s = self.setups[arm_id]
        yaw = float(held["yaw_deg"])
        mid = np.mean(np.asarray(corners, float), axis=0)
        dx, dy = float(at_mm[0]) - float(mid[0]), float(at_mm[1]) - float(mid[1])
        t_dn, t_up, t_hi = (np.asarray(kin.tip(q), float) for q in (q_grasp, q_above, q_lift))
        x, y = float(t_dn[0]) + dx, float(t_dn[1]) + dy
        fix = getattr(s, "tip_fix", None)
        if fix is not None:
            # 쥔 조각은 실제 손끝을 따라간다: 놓는 자리의 위치별 몫이 집은 자리와 다르면 그만큼
            # 손끝 목표를 덜 옮긴다 (Codex 12/14 재검토 F2, 아래 got 검사와 같은 기준)
            base = fix.held_shift(float(t_dn[0]), float(t_dn[1]))
            gx, gy = x, y
            for _ in range(3):  # 1차식 몫이라 몇 번이면 1mm 안
                d = fix.held_shift(x, y) - base
                x, y = gx - float(d[0]), gy - float(d[1])
        z = float(t_dn[2]) + motion.PLACE_LIFT_MM
        if s.slot_grips is not None:
            pk._measured(s, self.slots, motion.Spot(x, y, yaw), pk.CUBE_MM / 2, "놓는 곳")
        yaw_ik = yaw - motion.IK_YAW_OFFSET_DEG
        tilt = float(held.get("tilt_deg") or 0.0)  # 기울여 집었으면 같은 만큼 기울여 놓는다
        solve = pk.tilt_kin(kin, tilt).solve

        def at(p, seed, down):
            # 집은 관절에는 IK 의 내려갈 때 보정이 이미 들었다 — 그 손끝 자리를 다시 풀면 보정이
            # 두 번 든다. 한 번 풀어 어긋난 만큼 목표를 옮겨 다시 푼다
            q = solve(*p, yaw_ik, list(seed), down)
            if q is None:
                return None
            off = np.asarray(kin.tip(q[:5]), float) - p
            return solve(*(np.asarray(p, float) - off), yaw_ik, list(q[:5]), down)

        up = at((x, y, float(t_up[2])), q_above, False)
        dn = None if up is None else at((x, y, z), up[:5], True)
        if up is None or dn is None:
            raise ValueError(f"다른 칸 ({at_mm[0]:.0f}, {at_mm[1]:.0f}) 에 놓는 자세를 못 풂")
        up, dn = [float(v) for v in up[:5]], [float(v) for v in dn[:5]]
        want = [np.asarray(c, float) + (dx, dy, z - float(t_dn[2])) for c in corners]
        got = motion.held_points(self._held_tip(arm_id, kin.tip), kin.frame, q_grasp, corners)(dn)
        off = max(float(np.linalg.norm(a - b)) for a, b in zip(got, want, strict=True))
        if off > SHIFT_TOL_MM:
            raise ValueError(f"다른 칸에서는 쥔 조각이 {off:.0f}mm 어긋남 (손목이 돎)")
        near = self._obstacles(others)
        loose = {  # 칸 밖에 놓인 물건 · 모르는 물건은 놓으며 연 손가락도 본다 (집을 때와 같음)
            o.id
            for o in others
            if o.cls == pk.UNKNOWN_CLS
            or o.slot_id not in self.slots
            or pk._slot_gap(o, self.slots[o.slot_id]) > 0.0
        }
        lean = motion.lean_of(kin.frame(dn)) if tilt else (0.0, 0.0)
        # 기울였으면 윗부분이 옆으로 나온다 → 칸 안의 옆 조각 · 쥔 조각의 다른 칸도 본다
        own = motion.piece_obstacles(want, "쥔 조각") if tilt else []
        # 손가락 가운데 = 잡은 칸 가운데를 옮긴 자리. 계산 손끝은 보정만큼 다르다 (팔 2 약 25mm)
        cx, cy = held.get("center_mm") or (float(t_dn[0]), float(t_dn[1]))
        for f in motion.finger_polys(cx + dx, cy + dy, yaw, motion.OPEN_GAP_MM):
            for ob in (*near, *own):
                margin = 0.0 if ob in own else motion.CLEAR_XY_MM
                if (
                    (tilt or ob.name in loose)
                    and ob.top_mm > z
                    and motion.polys_overlap(
                        motion.leaning(f, lean, ob.top_mm - z), ob.poly, margin
                    )
                ):
                    raise ValueError(f"놓으며 연 손가락이 {ob.name} 에 닿습니다")
        rise = float(t_hi[2]) - float(t_up[2])
        if rise < 1.0:
            return up, up, dn
        # 집을 때와 같이 다 못 들면 낮게도 해 본다 (결정 13). 옆 물체 위인지는 계획이 다시 본다
        for mm in (rise, *(v for v in motion.LOWER_LIFTS_MM if v < rise)):
            try:
                return list(motion.lift_pose(kin.tip, up, mm, kin.limits)), up, dn
            except ValueError as e:
                bad = e
        raise bad

    def carry_back(
        self,
        arm_id: str,
        held: Mapping | None,
        hand_ok: Callable[[], str] | None = None,
        others: Sequence[ObjectInfo] = (),
        reopen: bool = False,
    ) -> SkillResult:
        """집거나 되돌리다가 수납칸 쪽에 선 팔을 그 자리에서 들어 대기 자리로 (결정 3-2).

        held: 쥔 조각 모양 (pick_hold observations["held"]). None 이면 빈 집게.
        reopen: 쥐다가 서서 쥐었는지 모른다 — 그 자리에서 집게를 연 뒤 빈 집게로 든다.
        """
        t0 = self.clock()
        obs: dict = {"arm": arm_id, "stage": "plan"}
        why = self.usable(arm_id)
        if why:
            return self._result("FAILED", "OUT_OF_REACH", {**obs, "reason": why}, t0)
        s, kin = self.setups[arm_id], self.kinematics(arm_id)
        start = self.arms[arm_id].read_joints()
        if start is None:
            return self._result("HOLD", "STATE_INVALID", {**obs, "reason": "관절 읽기 실패"}, t0)
        grip = float(start[motion.GRIPPER])
        shut = grip < s.open_pct - 2 * motion.HOLD_MARGIN_PCT  # 아직 열린 채면 열 것이 없다
        low = shape = None
        try:
            if held is not None:
                if grip >= s.open_pct or grip < s.close_pct + motion.HOLD_MARGIN_PCT:
                    raise ValueError(f"집게 {grip:.1f} — 쥔 조각 없음")
                q_grasp = [float(v) for v in held["q_grasp"]]
                corners = [[float(v) for v in c] for c in held["corners"]]
                low = motion.held_low(self._held_tip(arm_id, kin.tip), kin.frame, q_grasp, corners)
                shape = motion.held_shapes(
                    self._held_tip(arm_id, kin.tip), kin.frame, q_grasp, corners
                )
            # 팔이 가린 자기 칸은 카메라에 모르는 물건으로 보일 수 있다 — 손끝이 이미 든 칸은 뺀다
            here = _square(kin.tip(start[:5]), 1.0)
            near = [
                ob
                for o in others
                for ob in self._obstacles([o])
                if o.cls != pk.UNKNOWN_CLS or not motion.polys_overlap(here, ob.poly, 0.0)
            ]
            plan = plan_lift_wait(
                kin.tip,
                start,
                self.settings.wait_mm[arm_id],
                self._hold_box(arm_id),
                kin.limits,
                low=low,
                obstacles=near,
                shape_at=shape,
                open_pct=s.open_pct if reopen and shut else None,
            )
        except Exception as e:
            return self._result("FAILED", "OUT_OF_REACH", {**obs, "reason": str(e)}, t0)
        obs.update(stage="run", notes=plan.notes)
        r = self._run(arm_id, plan, obs, t0, self._hold_box(arm_id), hand_ok)
        return self._arrived(arm_id, r, obs, t0)

    def set_down(
        self,
        arm_id: str,
        held: Mapping | None,
        hand_ok: Callable[[], str] | None = None,
        others: Sequence[ObjectInfo] = (),
    ) -> SkillResult:
        """쥔 것을 지금 자리에서 수직으로 내려 매트에 놓고 올라온다 ([종료], plan_set_down).

        held: 쥔 조각 모양 (pick_hold observations["held"]). None 이면 모양을 모르는 것으로 보고
        손끝 둘레 UNKNOWN_HALF_MM · 손끝 아래 두 칸까지 조각이 있다고 넉넉하게 본다.
        집게를 연 뒤에는 observations["released"] = True, 열었는지 모르면 "release_unknown".
        """
        t0 = self.clock()
        obs: dict = {"arm": arm_id, "stage": "plan"}
        why = self.usable(arm_id)
        if why:
            return self._result("FAILED", "OUT_OF_REACH", {**obs, "reason": why}, t0)
        s, kin = self.setups[arm_id], self.kinematics(arm_id)
        start = self.arms[arm_id].read_joints()
        if start is None:
            return self._result("HOLD", "STATE_INVALID", {**obs, "reason": "관절 읽기 실패"}, t0)
        box = self._hold_box(arm_id)
        try:
            if kin.frame is None:
                raise ValueError("집게 축 계산 없음")
            if held is not None:
                q_ref = [float(v) for v in held["q_grasp"]]
                corners = [[float(v) for v in c] for c in held["corners"]]
            else:
                q_ref = [float(v) for v in start[:5]]
                lower = s.grasp_lower_mm if s.slot_grips is None else 0.0
                corners = _unknown_held(kin.tip(q_ref), lower)
            r_ref = np.asarray(kin.frame(q_ref), float)

            def tilt(q) -> float:
                up = float((np.asarray(kin.frame(q), float) @ r_ref.T)[2][2])
                return math.degrees(math.acos(max(-1.0, min(1.0, up))))

            # 바로 아래로 내려가므로 손끝 아래의 모르는 물건도 빼지 않는다 (위로 가는 carry_back 과
            # 다름). 팔이 가려 그렇게 보인 것일 수도 있지만, 그때는 쥔 채 사람에게 맡긴다
            near = self._obstacles(others)
            plan = plan_set_down(
                kin.tip,
                start,
                motion.held_low(self._held_tip(arm_id, kin.tip), kin.frame, q_ref, corners),
                tilt,
                box,
                s.open_pct,
                s.close_pct,
                kin.limits,
                obstacles=near,
                shape_at=motion.held_shapes(
                    self._held_tip(arm_id, kin.tip),
                    kin.frame,
                    q_ref,
                    corners,
                    finger_gap_mm=motion.OPEN_GAP_MM,
                ),
                away=band_away(self.band_y),
                finger=motion.finger_low_tip(kin.tip, kin.frame),
            )
        except Exception as e:
            return self._result("FAILED", "OUT_OF_REACH", {**obs, "reason": str(e)}, t0)
        obs.update(stage="run", notes=plan.notes)
        i = next(i for i, st in enumerate(plan.steps) if st.kind == "open")
        if i:
            r = self._run(arm_id, motion.Plan(plan.steps[:i], []), obs, t0, box, hand_ok)
            if r.status != "SUCCESS":
                return r
        why = self._place_off(arm_id, kin, plan.steps[i].joints)
        if why:  # 덜 내려왔다 — 높은 데서 떨어뜨리지 않는다
            pk._MoveSkill._stop(self.arms[arm_id])
            obs.update(run_status="FAILED", run_at="그 자리에서 내려감", reason=why)
            return self._result("HOLD", "STATE_INVALID", obs, t0)
        sent: list = []
        give = motion.Plan(plan.steps[i : i + 1], [])
        r = self._run(arm_id, give, obs, t0, box, hand_ok, sent)
        if r.status != "SUCCESS":  # place_back 과 같은 규칙: 보냈을 때만 열렸는지 본다
            if any(abs(t[motion.GRIPPER] - s.open_pct) < 1e-6 for t in sent):
                state = self._open_state(arm_id, start)
                if state is None or r.failure_code == "PLACE_MISMATCH":
                    obs["release_unknown"] = True
                elif state:
                    obs["released"] = True
            return r
        obs["released"] = True
        return self._run(arm_id, motion.Plan(plan.steps[i + 1 :], []), obs, t0, box, hand_ok)

    def _place_off(self, arm_id: str, kin, goal: Sequence[float]) -> str:
        """지금 손끝이 놓을 자세 손끝에서 위로 · 옆으로 PLACE_ARRIVE_MM 안이면 "", 아니면 이유."""
        try:
            now = self.arms[arm_id].read_joints()
            got = np.asarray(kin.tip([float(v) for v in now[:5]]), float)
            want = np.asarray(kin.tip([float(v) for v in goal[:5]]), float)
        except Exception as e:  # 못 읽음 — 도착을 모르면 열지 않는다
            return f"놓을 자리 도착 확인 못 함 ({type(e).__name__})"
        side = math.hypot(got[0] - want[0], got[1] - want[1])
        up = float(got[2] - want[2])
        roll = abs(float(now[4]) - float(goal[4]))
        if not (side <= PLACE_ARRIVE_MM and up <= PLACE_ARRIVE_MM):  # nan 도 여기서 걸린다
            return (
                f"놓을 자리에 덜 옴 (옆 {side:.0f}mm · 위 {up:.0f}mm, 기준 "
                f"{PLACE_ARRIVE_MM:.0f}mm) — 집게 안 엶"
            )
        if not roll <= PLACE_ROLL_DEG:  # 손목이 덜 돌면 조각이 원래 방향과 다르게 놓인다
            return (
                f"손목 돌림이 놓을 자세와 {roll:.0f}° 다름 "
                f"(기준 {PLACE_ROLL_DEG:.0f}°) — 집게 안 엶"
            )
        return ""

    def _obstacles(self, others: Sequence[ObjectInfo]) -> list[motion.Obstacle]:
        """매트 위 물체 → 칸마다 장애물. 기본 자세 약속(canonical_posture)을 믿지 않고 넓게 본다.

        - 뒤집어도 모양이 같은 한 층 조각 (V · T, pick_place.flat_posture) · 방향을 앎: 그 칸.
        - 거울 모양이 되는 L · Z: 기본 칸과 뒤집은 칸을 모두 (Codex F4-2 재검토 — 뒤집혀 놓였으면
          발자국이 거울상).
        - 그 밖 (누운 면이 여럿인 P · A · B, 방향 · 높이를 모름, 소마가 아님): 어느 방향으로
          놓여도 덮는 넉넉한 네모 (pick_place.unknown_box).
        """
        out: list[motion.Obstacle] = []
        for o in others:
            cells = pk.flat_posture(o)
            if cells is None and o.cls in MIRROR_FLAT:
                cells = grasp.SHAPES[o.cls]
                if not pk._height_ok(o, cells):
                    cells = None
            if cells is None or o.yaw_deg is None:
                out.append(pk.unknown_box(o))
                continue
            shapes = [cells]
            if o.cls in MIRROR_FLAT:  # 어느 축으로 뒤집은 것으로 방향을 매기든 덮게 두 축 다
                shapes.append(tuple((-c[0], c[1], c[2]) for c in cells))
                shapes.append(tuple((c[0], -c[1], c[2]) for c in cells))
            for cs in shapes:
                corners = grasp.piece_corners(cs, o.pose_mm[:2], o.yaw_deg, pk.CUBE_MM)
                out.extend(motion.piece_obstacles(corners, o.id))
        return out

    def go_wait(
        self,
        arm_id: str,
        hand_ok: Callable[[], str] | None = None,
        slot_id: str | None = None,
        held: Mapping | None = None,
    ) -> SkillResult:
        """지금 자리에서 대기 자리로 돌아온다 (쥔 조각이 있으면 쥔 채, plan_go_wait).

        slot_id: 그 팔이 놓으려던 전달 칸 — 낮게 섰으면 그 칸 위 가르친 자세를 거쳐 올라간다.
        held: 쥔 조각 모양 (pick_hold observations["held"]). 없으면 빈 집게로 본다.
        계획에서 거절했는데 손끝이 전달 칸들에서 AWAY_MM 넘게 멀면 observations["away_from_slot"]
        = True (사람이 옮겨 둔 팔 — 전달 칸 쪽에 선 팔이 아니다).
        """
        t0 = self.clock()
        obs: dict = {"arm": arm_id, "stage": "plan"}
        why = self.usable(arm_id)
        if why:
            return self._result("FAILED", "OUT_OF_REACH", {**obs, "reason": why}, t0)
        kin = self.kinematics(arm_id)
        start = self.arms[arm_id].read_joints()
        if start is None:
            return self._result("HOLD", "STATE_INVALID", {**obs, "reason": "관절 읽기 실패"}, t0)
        wide = self._wide(arm_id)
        low = None
        if held and kin.frame is not None:
            try:
                low = motion.held_low(
                    self._held_tip(arm_id, kin.tip),
                    kin.frame,
                    [float(v) for v in held["q_grasp"]],
                    [[float(v) for v in c] for c in held["corners"]],
                )
            except Exception:
                low = None
        if held and low is None:
            obs["away_from_slot"] = self._away(arm_id, kin, start)
            return self._result(
                "FAILED", "STATE_INVALID", {**obs, "reason": "쥔 조각 모양 모름"}, t0
            )
        taught = self.handover_poses.get(slot_id or "", {}).get(arm_id)
        slot = self.handover_slots.get(slot_id or "")
        vias: list = [None] if taught is None else [taught.above]
        if taught is not None and low is not None:
            vias = [*placed_above_candidates(kin.tip, low, taught, start, kin.limits), *vias]
        errors: list[str] = []
        plan = None
        for via in vias:
            try:
                plan = plan_go_wait(
                    kin.tip,
                    start,
                    self.settings.wait_mm[arm_id],
                    wide,
                    kin.limits,
                    low=low,
                    via=via,
                    via_area=None if slot is None else pk.place_box(slot),
                )
                break
            except Exception as e:
                errors.append(str(e))
        try:
            if plan is None:
                raise ValueError(" / ".join(errors))
        except Exception as e:
            obs["away_from_slot"] = self._away(arm_id, kin, start)
            return self._result("FAILED", "OUT_OF_REACH", {**obs, "reason": str(e)}, t0)
        obs.update(stage="run", notes=plan.notes)
        return self._arrived(arm_id, self._run(arm_id, plan, obs, t0, wide, hand_ok), obs, t0)

    def _arrived(self, arm_id: str, r: SkillResult, obs: dict, t0: float) -> SkillResult:
        """명령이 끝났다 ≠ 도착했다: 관절을 다시 읽어 손끝이 대기 자리 ARRIVE_TOL_MM 안일 때만
        성공 (실제 move_joints 는 명령을 보내면 SUCCESS). 아니면 HOLD · STATE_INVALID.

        Codex 8437ca4 재검토 P1-2.
        """
        if r.status != "SUCCESS":
            return r
        try:
            now = self.arms[arm_id].read_joints()
        except Exception:
            now = None
        if now is None:
            why = "끝난 뒤 관절 읽기 실패 — 도착 확인 못 함"
            return self._result("HOLD", "STATE_INVALID", {**obs, "reason": why}, t0)
        got = np.asarray(self.kinematics(arm_id).tip([float(v) for v in now[:5]]), float)
        goal = [float(v) for v in self.settings.wait_mm[arm_id][:3]]
        off = math.dist(got[:3], goal)
        obs["arrived_mm"] = [round(float(v), 1) for v in got[:3]]
        if not off <= ARRIVE_TOL_MM:
            why = f"기다리는 자리에서 {off:.0f}mm 떨어져 멈췄어요 (기준 {ARRIVE_TOL_MM:.0f}mm)"
            return self._result("HOLD", "STATE_INVALID", {**obs, "reason": why}, t0)
        return r

    def _away(self, arm_id: str, kin, start) -> bool:
        """손끝이 그 팔의 전달 칸들에서 모두 AWAY_MM 넘게 먼가 (사람이 옮겨 둔 팔)."""
        here = np.asarray(kin.tip(start[:5]), float)
        centers = [
            sl.center_mm
            for sid, sl in self.handover_slots.items()
            if arm_id in self.handover_poses.get(sid, {})
        ]
        return all(math.dist(here[:2], c[:2]) > AWAY_MM for c in centers)
