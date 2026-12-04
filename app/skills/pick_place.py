"""집어 옮기기 · 건네기 Skill — `pick_place` · `hand_over` (#10, interfaces 5장).

흐름: World State 의 물건 (종류 · 위치 · 방향) → 잡을 자리 (grasp.py) → 팔 고르기 → IK 계획
(motion.py) → 실행 → 결과 확인.

- 팔 고르기 (D-18 · 7번): 계획이 풀리는 팔만 후보 → 쉬고 있는 팔 중 물건에 더 가까운 팔.
- 놓는 자리: 물건의 무게중심이 목표 칸 가운데에 오게, 집은 방향 그대로 놓는다.
- `hand_over` 는 지금 **전달 칸에 놓기만** 한다 (그 팔에 가까운 handover 칸). 손 위 건네기는 #38 뒤.
- 결과 확인: 쥐었는지 · 놓았는지는 집게 위치로 본다 (motion.execute). 성공은 놓은 뒤 `observe` 로
  다시 받은 World State 에서 물건이 목표 칸 안에 있을 때만. 확인을 못 하면 HOLD (사람 확인).
- 조각 자세: 기본은 뒤집어도 같은 V · T 가 누운 경우만 잡는다 (`flat_posture`). 다른 자세는
  비전이 준 칸을 `posture` 로 넘기거나, 사람이 기본 자세로 놓은 데모면 `canonical_posture`.
- 정지를 풀지 않는다. 정지 뒤 다시 시작은 사람이 한다 (interfaces 8장).
- 팔은 넘겨받은 것만 쓴다 (app.hw.robot.SO101Arm 과 같은 모양: read_joints · move_joints ·
  read_motors · stop · release_stop). 연결 · 끊기는 부르는 쪽이 한다.
- 확인한 범위(`ArmSetup.area`)가 없는 팔은 쓰지 않는다. 범위 밖으로 가는 계획은 출발 전에 막힌다.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

import numpy as np

from app.core.types import ObjectInfo, PlanStep, SkillResult, Slot, WorldState
from app.skills import grasp, ik, motion

CUBE_MM = 25.0  # 소마큐브 한 칸


@dataclass(frozen=True)
class ArmSetup:
    """팔 하나를 Skill 에서 쓰는 값. 실제 팔로 확인한 값만 넣는다."""

    open_pct: float  # 집게 연 값 (%)
    close_pct: float  # 조각 없이 닫은 값 (%)
    area: tuple[tuple[float, float], tuple[float, float]] | None  # 확인한 매트 범위. None = 안 씀
    max_open_mm: float = 35.0  # 잡는 폭 상한. 12/01 · 12/03 시험은 한 칸(25mm) 잡기만 했다
    speed_pct: float = motion.SPEED_PCT
    squeeze_pct: float = motion.SQUEEZE_PCT
    above_mm: float = motion.ABOVE_MM
    grasp_shift: tuple[float, float] = motion.GRASP_SHIFT_MM
    mat_bias: tuple[float, float] = motion.MAT_BIAS_MM
    min_grasp_z: float | None = None  # 매트 가까이를 아직 확인 안 한 팔은 이 높이 아래로 안 감


# 12/03 반복 시험 값 (docs/records/experiments/2026-12-03_4_ik-pick-place.md).
# follower_2 는 집어 옮기기를 아직 확인하지 않았다 → area=None 으로 쓰지 않는다.
DEFAULT_SETUPS: dict[str, ArmSetup] = {
    "follower_1": ArmSetup(40.0, 5.0, motion.CHECKED_AREA["follower_1"]),
    "follower_2": ArmSetup(
        90.0, 5.0, None, min_grasp_z=motion.LOW_Z_UNCHECKED_MM.get("follower_2")
    ),
}


@dataclass
class Choice:
    """출발 전에 정한 것: 어느 팔로, 어떻게 잡아, 어디에 놓나."""

    arm_id: str
    dest: Slot
    grasp: grasp.Grasp
    plan: motion.Plan
    setup: ArmSetup
    notes: list[str] = field(default_factory=list)


class Kinematics(NamedTuple):
    """팔 하나의 계산: 매트 → 관절 (solve), 관절 → 집게 축 (axes), 관절 → 손끝 (tip)."""

    solve: motion.Solver
    axes: motion.Axes
    tip: Callable[[Sequence[float]], np.ndarray]


def real_kinematics(arm_id: str) -> Kinematics:
    return Kinematics(
        motion.mat_solver(arm_id),
        lambda q: motion.grip_axes(arm_id, q),
        lambda q: motion.tip_mat(arm_id, q),
    )


def _pan_xy(arm_id: str) -> tuple[float, float]:
    m = ik.CALIB_MAT[arm_id].mount
    f = math.radians(m.forward_deg)
    return m.x_mm + ik.PAN_AXIS_MM * math.cos(f), m.y_mm + ik.PAN_AXIS_MM * math.sin(f)


def _dist(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def in_slot(obj: ObjectInfo, slot: Slot) -> bool:
    """물건 가운데가 칸 안 (위에서 봐서)."""
    return all(abs(obj.pose_mm[i] - slot.center_mm[i]) <= slot.size_mm[i] / 2 for i in range(2))


Cell = tuple[int, int, int]
Posture = Callable[[ObjectInfo], "Sequence[Cell] | None"]
HEIGHT_TOL_MM = 5.0  # 물건 높이(pose_mm z = 높이 절반)가 자세에서 이만큼 벗어나면 다른 자세로 봄


def _layers(cells: Sequence[Cell]) -> int:
    return 1 + max(c[2] for c in cells) - min(c[2] for c in cells)


def _height_ok(obj: ObjectInfo, cells: Sequence[Cell]) -> bool:
    """pose_mm z (높이 절반, soma_pose 와 같음) 가 그 자세의 높이와 맞는가."""
    return abs(obj.pose_mm[2] - _layers(cells) * CUBE_MM / 2) <= HEIGHT_TOL_MM


def flat_posture(obj: ObjectInfo) -> Sequence[Cell] | None:
    """기본: 뒤집어도 모양이 같은 한 층 조각 (V · T) 이 바닥에 누운 경우만 칸을 안다.

    L · Z 는 뒤집으면 거울 모양이 되고, P · A · B 는 누운 면이 여럿이라 종류 · 방향 · 높이만으로는
    칸을 모른다 → None (잡지 않음). 비전이 자세의 칸을 주면 그 함수를 posture 로 넘긴다.
    """
    if obj.cls not in ("soma_v", "soma_t"):
        return None
    cells = grasp.SHAPES[obj.cls]
    return cells if _height_ok(obj, cells) else None


def canonical_posture(obj: ObjectInfo) -> Sequence[Cell] | None:
    """사람이 조각을 grasp.SHAPES 기본 자세(뒤집지 않음)로 놓았다고 약속할 때만 쓴다 (데모 준비)."""
    cells = grasp.SHAPES.get(obj.cls)
    return cells if cells is not None and _height_ok(obj, cells) else None


class _MoveSkill:
    """pick_place · hand_over 공통. 목적지 고르는 법만 다르다.

    observe: 놓은 뒤 World State 를 다시 받는 함수. 없거나 믿을 수 없는 상태(valid=False)면 결과를
        HOLD (STATE_INVALID, 사람이 확인) 로 돌려준다. 카메라 없이 쓰려면 allow_unverified=True.
    posture: 물건 → 지금 자세의 칸 (모르면 None → 잡지 않음). 기본 flat_posture.
    """

    name = ""

    def __init__(
        self,
        arms: Mapping[str, object],
        setups: Mapping[str, ArmSetup] | None = None,
        observe: Callable[[], WorldState | None] | None = None,
        danger: Callable[[object], Callable[[], str]] = motion.danger_check,
        kinematics: Callable[[str], Kinematics] | None = None,
        clock: Callable[[], float] = time.time,
        posture: Posture = flat_posture,
        allow_unverified: bool = False,
    ):
        self.arms = dict(arms)
        self.setups = dict(DEFAULT_SETUPS if setups is None else setups)
        self.observe = observe
        self.danger = danger
        self.kinematics = kinematics or real_kinematics
        self.clock = clock
        self.posture = posture
        self.allow_unverified = allow_unverified

    # ---------- 목적지 (하위 클래스) ----------
    def _dests(self, step: PlanStep, world: WorldState, arm_id: str) -> list[Slot] | str:
        """그 팔이 놓을 수 있는 칸 (먼저 시도할 순), 하나도 없으면 실패 코드."""
        raise NotImplementedError

    def _step_problem(self, step: PlanStep, world: WorldState) -> str | None:
        return None

    # ---------- Skill 규격 ----------
    def check_precondition(self, step: PlanStep, world: WorldState) -> str | None:
        if step.skill != self.name:
            return "UNKNOWN_SKILL"
        if world.safety.estop:
            return "ESTOP"
        if not world.valid:
            return "STATE_INVALID"
        obj = self._object(step, world)
        if obj is None:
            return "OBJECT_NOT_FOUND"
        bad = self._step_problem(step, world)
        if bad:
            return bad
        if self._already_done(step, world, obj) is not None:
            return None  # 이미 끝난 요청 — 움직이지 않으니 팔 · 범위를 따지지 않는다
        if obj.yaw_deg is None or self._cells(obj) is None:
            return "GRASP_FAILED"  # 자세 · 방향을 모르면 잡을 자리를 못 고른다
        free = self._free_arms(world)
        if not free:
            return "ARM_CONFLICT"  # 쉬는 팔이 없음 (일하는 중 · 손이 가까움) → 기다렸다 다시
        if not any(self._reachable_dest(step, world, a) for a in free):
            return "OUT_OF_REACH"  # 쓰는 팔의 확인 범위 안에 놓을 칸이 없음
        return None

    def execute(self, step: PlanStep, world: WorldState) -> SkillResult:
        t0 = self.clock()
        bad = self.check_precondition(step, world)
        if bad:
            return self._result(self._status(bad), bad, {"stage": "precondition"}, t0)
        obj = self._object(step, world)
        assert obj is not None
        done = self._already_done(step, world, obj)
        if done is not None:
            return self._result("SUCCESS", None, {"placed_on": done.id, "noop": True}, t0)
        choice, why = self.choose(step, world, obj)
        if choice is None:
            return self._result(
                self._status(why["code"]), why["code"], {"stage": "plan", **why}, t0
            )
        obs = {
            "arm": choice.arm_id,
            "placed_on": choice.dest.id,
            "grasp_yaw_deg": choice.grasp.yaw_deg,
            "grasp_cells": [list(c) for c in choice.grasp.cells],
        }
        arm = self.arms[choice.arm_id]
        s = choice.setup
        tip = self.kinematics(choice.arm_id).tip
        # 정지 풀기(release_stop)는 하지 않는다 — 계획하는 동안 눌린 정지도 그대로 지켜야 하고,
        # 정지 뒤 다시 시작은 사람이 한다 (interfaces 8장 ESTOP: 수동 재시작).
        try:
            r = motion.execute(
                arm,
                choice.plan,
                s.speed_pct,
                s.close_pct,
                s.open_pct,
                self.danger(arm),
                guard=motion.step_guard(tip, s.area),
                squeeze_pct=s.squeeze_pct,
            )
        except Exception as e:  # 통신 오류 등 — 팔을 세우고 실패로
            self._stop(arm)
            return self._result("HOLD", "STATE_INVALID", {**obs, "error": str(e)}, t0)
        obs.update(run_status=r.status, run_at=r.at, run_message=r.message, duration_s=r.seconds)
        code = {
            "ESTOP": "ESTOP",
            "MISSED": "GRASP_FAILED",
            "NOT_RELEASED": "PLACE_MISMATCH",
            "FAILED": "STATE_INVALID",
        }.get(r.status)
        if code:
            return self._result(self._status(code), code, obs, t0)
        return self._verify(obj.id, choice.dest, obs, t0)

    # ---------- 고르기 ----------
    def choose(
        self, step: PlanStep, world: WorldState, obj: ObjectInfo
    ) -> tuple[Choice | None, dict]:
        """쉬는 팔을 물건에 가까운 순으로, 놓을 칸 · 잡는 법을 좋은 순으로 시도한다.

        처음 풀리는 계획을 돌려준다. 없으면 (None, {"code", "reasons"}).
        """
        reasons: list[str] = []
        code = "OUT_OF_REACH"
        cells = self._cells(obj)
        if cells is None or obj.yaw_deg is None:
            return None, {"code": "GRASP_FAILED", "reasons": ["자세 · 방향 모름"]}
        arms = sorted(self._free_arms(world), key=lambda a: _dist(_pan_xy(a), obj.pose_mm))
        if not arms:
            return None, {"code": "ARM_CONFLICT", "reasons": ["쉬는 팔 없음"]}
        for arm_id in arms:
            dests = self._dests(step, world, arm_id)
            if isinstance(dests, str):
                code = dests
                reasons.append(f"{arm_id}: 놓을 칸 없음 ({dests})")
                continue
            s = self.setups[arm_id]
            grasps = grasp.plan_grasps(cells, obj.pose_mm[:2], obj.yaw_deg, CUBE_MM, s.max_open_mm)
            if not grasps:
                reasons.append(f"{arm_id}: 잡을 자리 없음 (폭 {s.max_open_mm:.0f}mm 이하)")
                code = "GRASP_FAILED"
                continue
            for dest in dests:
                for g in grasps:
                    try:
                        plan = self._plan(arm_id, s, obj, g, dest)
                    except Exception as e:  # IK 못 풂 · 범위 밖 · 관절 읽기 실패 → 다음 후보
                        reasons.append(f"{arm_id} → {dest.id} {g.cells}: {e}")
                        continue
                    return Choice(arm_id, dest, g, plan, s, plan.notes), {}
        return None, {"code": code, "reasons": reasons}

    def _plan(self, arm_id: str, s: ArmSetup, obj: ObjectInfo, g: grasp.Grasp, dest: Slot):
        """잡는 점 g → 놓는 점 (무게중심이 칸 가운데). 못 풀면 ValueError."""
        gz = float(g.center_mm[2])
        if s.min_grasp_z is not None and gz < s.min_grasp_z:
            raise ValueError(f"잡는 높이 {gz:.1f}mm — 이 팔은 {s.min_grasp_z:.0f}mm 아래 미확인")
        a = motion.Spot(g.center_mm[0], g.center_mm[1], g.yaw_deg)
        b = motion.Spot(
            dest.center_mm[0] + g.center_mm[0] - obj.pose_mm[0],
            dest.center_mm[1] + g.center_mm[1] - obj.pose_mm[1],
            g.yaw_deg,
        )
        for name, p in (("집는 곳", a), ("놓는 곳", b)):
            if not motion.inside(s.area, p.x, p.y):
                raise ValueError(f"{name} ({p.x:.0f}, {p.y:.0f}) 가 확인한 범위 밖")
        solve, axes, tip = self.kinematics(arm_id)
        start = self.arms[arm_id].read_joints()
        if start is None:
            raise ValueError("관절 읽기 실패")
        ga = motion.aim_grasp(solve, axes, a, s.above_mm, start, s.grasp_shift, s.mat_bias)
        gb = motion.aim_grasp(solve, axes, b, s.above_mm, ga.seed, s.grasp_shift, s.mat_bias)
        plan = motion.plan_pick_place(
            solve,
            tip,
            start,
            ga.tip,
            gb.tip,
            s.open_pct,
            s.close_pct,
            gz,
            s.above_mm,
            s.area,
            place_z=gz + motion.PLACE_LIFT_MM,
        )
        bad = motion.jaw_problem(axes, plan.steps[1].joints, ga) or motion.jaw_problem(
            axes, plan.steps[5].joints, gb
        )
        if bad:
            raise ValueError(bad)
        return plan

    # ---------- 도우미 ----------
    def _cells(self, obj: ObjectInfo) -> Sequence[Cell] | None:
        """posture 가 준 칸. 물건 높이가 그 자세와 안 맞으면 (다른 조각 위에 얹힘 등) None.

        잡는 높이는 칸의 층으로 정하므로 (바닥 = 12.5mm), 높이가 다르면 엉뚱한 높이로 내려간다.
        """
        cells = self.posture(obj)
        return cells if cells is not None and _height_ok(obj, cells) else None

    def _already_done(self, step: PlanStep, world: WorldState, obj: ObjectInfo) -> Slot | None:
        return None

    def _reachable_dest(self, step: PlanStep, world: WorldState, arm_id: str) -> bool:
        """그 팔의 확인 범위 안에 가운데가 있는 놓을 칸이 하나라도 있나 (IK 전 빠른 검사)."""
        dests = self._dests(step, world, arm_id)
        area = self.setups[arm_id].area
        return isinstance(dests, list) and any(
            motion.inside(area, s.center_mm[0], s.center_mm[1]) for s in dests
        )

    def _hand_blocked(self, world: WorldState) -> set[str]:
        """로봇 구역에 보이는 손마다 그 손에 가장 가까운 팔 (받침 축 거리).

        interfaces 5장 "손이 보일 때": 로봇 구역의 손 → 가까운 팔만 멈추고 먼 팔은 계속.
        움직이는 도중에 손이 들어오는 것은 여기서 못 막는다 (실행 중 감시는 danger · 비상 정지).
        """
        arms = list(ik.CALIB_MAT)
        return {
            min(arms, key=lambda a: _dist(_pan_xy(a), h.pose_mm))
            for h in (world.hands or [])
            if h.zone == "robot"
        }

    def _free_arms(self, world: WorldState) -> list[str]:
        out = []
        blocked = self._hand_blocked(world)
        for arm_id, arm in self.arms.items():
            s = self.setups.get(arm_id)
            st = world.robots.get(arm_id)
            if arm is None or s is None or s.area is None or st is None or arm_id in blocked:
                continue
            if st.state == "IDLE" and st.calibrated and st.holding is None:
                out.append(arm_id)
        return out

    @staticmethod
    def _object(step: PlanStep, world: WorldState) -> ObjectInfo | None:
        return next((o for o in world.objects if o.id == step.object_id), None)

    @staticmethod
    def _status(code: str) -> str:
        """interfaces 8장 기본 대응: ESTOP · STATE_INVALID 는 멈추고 사람 확인 (HOLD)."""
        return "HOLD" if code in ("ESTOP", "STATE_INVALID") else "FAILED"

    @staticmethod
    def _stop(arm) -> None:
        try:
            arm.stop()
        except Exception:  # stop 이 실패해도 결과는 돌려준다 (멈춤 확인은 사람이)
            pass

    def _verify(self, obj_id: str, dest: Slot, obs: dict, t0: float) -> SkillResult:
        after = None if self.observe is None else self.observe()
        if after is None or not after.valid:
            obs["verified"] = False
            if self.allow_unverified:
                return self._result("SUCCESS", None, obs, t0)
            return self._result("HOLD", "STATE_INVALID", obs, t0)  # 놓았지만 확인 못 함
        o = next((x for x in after.objects if x.id == obj_id), None)
        if o is None:
            return self._result("FAILED", "PLACE_MISMATCH", {**obs, "verified": True}, t0)
        obs.update(verified=True, seen_at=list(o.pose_mm))
        if in_slot(o, dest):
            return self._result("SUCCESS", None, obs, t0)
        return self._result("FAILED", "PLACE_MISMATCH", obs, t0)

    def _result(self, status: str, code: str | None, obs: dict, t0: float) -> SkillResult:
        return SkillResult(status, code, obs, t0, self.clock())


class PickPlaceSkill(_MoveSkill):
    """물건을 집어 slot_id 칸에 놓는다."""

    name = "pick_place"

    def _step_problem(self, step: PlanStep, world: WorldState) -> str | None:
        slot = world.slots.get(step.slot_id or "")
        if slot is None:
            return "STATE_INVALID"
        if slot.occupied_by not in (None, step.object_id):
            return "SLOT_OCCUPIED"
        return None

    def _dests(self, step: PlanStep, world: WorldState, arm_id: str) -> list[Slot] | str:
        return [world.slots[step.slot_id or ""]]

    def _already_done(self, step: PlanStep, world: WorldState, obj: ObjectInfo) -> Slot | None:
        """이미 그 칸 안에 있으면 움직이지 않는다 (같은 요청을 다시 받았을 때)."""
        slot = world.slots[step.slot_id or ""]
        return slot if in_slot(obj, slot) else None


class HandOverSkill(_MoveSkill):
    """물건을 빈 전달 칸에 놓는다, 그 팔에 가까운 칸부터 (손 위 건네기는 아직 없음, #38)."""

    name = "hand_over"

    def _step_problem(self, step: PlanStep, world: WorldState) -> str | None:
        if not any(s.zone == "handover" for s in world.slots.values()):
            return "STATE_INVALID"
        return None

    def _dests(self, step: PlanStep, world: WorldState, arm_id: str) -> list[Slot] | str:
        free = [
            s
            for s in world.slots.values()
            if s.zone == "handover" and s.occupied_by in (None, step.object_id)
        ]
        if not free:
            return "SLOT_OCCUPIED"
        pan = _pan_xy(arm_id)
        return sorted(free, key=lambda s: _dist(pan, s.center_mm))
