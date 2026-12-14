"""탐색 장치 (작업 1.3, 계획 2-1 · 2-2 절).

실제 설정(config) · 실제 팔 계산(IK) · 가짜 팔로 Skill 을 돌리고, 지킬 조건 검사(invariants)에 넘길
기록을 남긴다. 실제 로봇은 움직이지 않는다.

- `RecArm`: MockJointArm 에 두 가지를 더한다. ① 보낸 명령을 **원래 값 그대로** 기록한다 (I3 검사).
  ② 실제 팔처럼 관절 범위로 잘라 움직인다 (app/hw/robot.clamp — 서보가 범위 밖 명령을 자른다).
  MockJointArm 은 자르지 않아서 범위 밖 명령이 mock 에서는 "그대로 도착" 해 보였다.
- `Rig`: 두 팔 · 시계 · 기록을 묶고, 시작 상태(접힌 자세 · 대기 자세 · 건넨 뒤 등)를 만든다.
- `rest_spec`: 쉬는 자세마다 정한 값 (I1). 이 브랜치 설정 파일의 가르친 값으로 정한다
  (접힌 자세 = fold 관절 5개, 대기 자세 = wrist_roll, 빈 집게면 집게 = 빈 집게 닫은 값).
  돌리는 app 코드가 다른 버전이어도(작업 1.5) 기준은 같다.

app/hw/mock_robot.py 는 고치지 않는다 (#208 과 겹침, 계획 1-4).
"""

from __future__ import annotations

import importlib.util
import inspect
import itertools
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import yaml

from app.core import config_v2
from app.core.types import ObjectInfo, SkillResult
from app.hw.robot import JMAX, JMIN, clamp
from app.skills import motion
from app.skills import pick_place as pk
from app.skills import standby as sb
from tests.scenario import invariants as inv

ROOT = Path(__file__).resolve().parents[2]


def _mock_robot():
    """이 저장소의 app/hw/mock_robot.py 를 파일 경로로 읽는다.

    가짜 팔은 시험 도구라서, 다른 버전의 app 을 돌릴 때(작업 1.5)도 이 브랜치의 것을 쓴다.
    """
    spec = importlib.util.spec_from_file_location(
        "_scenario_mock_robot", ROOT / "app" / "hw" / "mock_robot.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


MockJointArm = _mock_robot().MockJointArm
ARMS = ("follower_1", "follower_2")
PIECE_Z_MM = 12.5  # 바닥에 누운 조각 한 칸 높이의 가운데
# 집게 범위 (%). 실제 팔의 집게 범위와 같다 (robot.JMIN/JMAX 마지막 값)
GRIP_RANGE = (JMIN[inv.GRIPPER], JMAX[inv.GRIPPER])


# ---------------------------------------------------------------- 기록
@dataclass
class Log:
    """한 번 돌린 기록. 검사 함수에 그대로 넘긴다."""

    moves: list[inv.Move] = field(default_factory=list)
    says: list[inv.Say] = field(default_factory=list)
    commands: list[inv.Command] = field(default_factory=list)
    stops: list[inv.Stop] = field(default_factory=list)
    releases: list[inv.Release] = field(default_factory=list)
    resumes: list[inv.Resume] = field(default_factory=list)
    results: list[tuple[str, str, SkillResult]] = field(default_factory=list)  # (팔, 동작, 결과)


class Clock:
    """부를 때마다 조금씩 가는 가짜 시계 (기록 순서가 시각 순서와 같게)."""

    def __init__(self, start: float = 1000.0, step: float = 0.01):
        self._n = itertools.count()
        self.start, self.step = start, step
        self.offset = 0.0

    def __call__(self) -> float:
        return self.start + self.offset + next(self._n) * self.step

    def advance(self, s: float) -> None:
        self.offset += s


class RecArm(MockJointArm):
    """기록하고 관절 범위로 자르는 가짜 팔 (위 모듈 설명)."""

    def __init__(self, arm_id: str, joints, clock: Clock, log: Log, **kw):
        super().__init__(joints, **kw)
        self.arm_id = arm_id
        self.clock = clock
        self.log = log
        self.step_name = ""  # 지금 걸음 이름 (부르는 쪽이 정하면 기록에 남는다)
        # 이 팔의 명령이 이 수에 닿으면 바로 세운다 (■ · 손 정지로 hub 가 arm.stop() 을 부른 것처럼)
        self.stop_after: int | None = None
        self.sent_ok = 0

    def move_joints(self, target, speed_pct: float = 20, should_stop=None) -> str:
        raw = [float(v) for v in target]
        r = super().move_joints(clamp(raw), speed_pct, should_stop)
        if r == "SUCCESS":
            self.sent_ok += 1
            self.log.moves.append(inv.Move(self.arm_id, tuple(raw), self.clock(), self.step_name))
            if self.stop_after is not None and self.sent_ok >= self.stop_after:
                self.stop_after = None
                self.stop()
        return r

    def stop(self) -> None:
        super().stop()
        self.log.stops.append(inv.Stop(self.clock(), self.arm_id, "arm.stop"))

    def release_stop(self) -> None:
        super().release_stop()
        self.log.releases.append(inv.Release(self.clock(), self.arm_id))


# ---------------------------------------------------------------- 설정 · 정한 값
def config() -> config_v2.V2Config:
    return config_v2.load()


def limits() -> dict[str, tuple[Sequence[float], Sequence[float]]]:
    """팔마다 관절 범위 (I3). 실제 팔이 자르는 범위 = robot.JMIN/JMAX 관절 5개."""
    return {a: (tuple(JMIN[:5]), tuple(JMAX[:5])) for a in ARMS}


# 사람이 가르친 값 (I1 의 "정한 값"). 돌리는 app 코드와 상관없이 이 브랜치의 설정 파일에서 읽는다.
# 그래서 고치기 전 코드(작업 1.5)를 돌려도 같은 기준으로 본다.
INTENT_PATH = ROOT / "config" / "hanbang_v2.yaml"
FOLD_TOL_DEG = 8.0  # standby.FOLD_JOINT_TOL_DEG 와 같은 값
ROLL_TOL_DEG = 8.0


def intent() -> dict:
    """{"fold": {팔: 관절 5개}, "roll": {팔: 도}} — 관절값이 아닌 항목은 뺀다."""
    data = yaml.safe_load(INTENT_PATH.read_text(encoding="utf-8")) or {}
    fold = {
        a: tuple(float(v) for v in q)
        for a, q in (data.get("fold") or {}).items()
        if q is not None and len(q) == 5
    }
    roll = {a: float(v) for a, v in (data.get("wrist_roll") or {}).items() if v is not None}
    return {"fold": fold, "roll": roll}


def empty_close(arm_id: str) -> float | None:
    """빈 집게 닫은 값 (pick_place.DEFAULT_SETUPS close_pct — standby.empty_close_pct 와 같음)."""
    s = pk.DEFAULT_SETUPS.get(arm_id)
    return None if s is None else float(s.close_pct)


def rest_spec(arm_id: str, pose: str, empty: bool = True) -> inv.RestSpec | None:
    """쉬는 자세의 정한 값 (I1). pose: "fold" · "standby". 정할 값이 없으면 None.

    - fold: 가르친 관절 5개 (FOLD_TOL_DEG 안).
    - standby: 손목 돌림 = 가르친 wrist_roll (손끝은 Skill 이 ARRIVE_TOL_MM 로 본다).
    - 빈 집게면 집게 = 빈 집게 닫은 값 (12/09: 쉬는 자리에 열린 집게로 서지 않는다).
    """
    want = intent()
    grip = empty_close(arm_id) if empty else None
    if pose == "fold":
        q = want["fold"].get(arm_id)
        if q is None:
            return None
        return inv.RestSpec("fold", (*q, grip), tol_deg=FOLD_TOL_DEG)
    if pose == "standby":
        roll = want["roll"].get(arm_id)
        if roll is None and grip is None:
            return None
        return inv.RestSpec("standby", (None, None, None, None, roll, grip), tol_deg=ROLL_TOL_DEG)
    raise ValueError(pose)


def _call(fn, *args, **kw):
    """fn 이 받는 키워드만 넘겨 부른다 (고치기 전 코드에는 없는 인자가 있어서, 작업 1.5)."""
    params = inspect.signature(fn).parameters
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return fn(*args, **kw)  # **kw 로 받는 함수 (예: HandOverSkill) — 모두 넘긴다
    return fn(*args, **{k: v for k, v in kw.items() if k in params})


def tips(arm_id: str, qs: Sequence[Sequence[float]]) -> list[tuple[float, float, float]]:
    """관절값들 → 손끝 (mm). 경로 검사(I2)용 — 명령 사이를 관절 공간에서 고르게 나눠 본다."""
    kin = pk.real_kinematics(arm_id)
    out = []
    prev = None
    for q in qs:
        q5 = [float(v) for v in q[:5]]
        if prev is not None:
            for s in np.linspace(0.0, 1.0, 6)[1:-1]:
                mid = [a + (b - a) * s for a, b in zip(prev, q5, strict=True)]
                out.append(tuple(float(v) for v in np.asarray(kin.tip(mid))[:3]))
        out.append(tuple(float(v) for v in np.asarray(kin.tip(q5))[:3]))
        prev = q5
    return out


# ---------------------------------------------------------------- 장치
class Rig:
    """두 팔 · 시계 · 기록. 시작 상태를 만들고 Skill 을 돌린다."""

    def __init__(self, cfg: config_v2.V2Config | None = None):
        self.cfg = cfg or config()
        self.clock = Clock()
        self.log = Log()
        self.arms: dict[str, RecArm] = {}
        for a in ARMS:
            self.set_start(a, "fold")

    # ---- 시작 상태
    def set_start(self, arm_id: str, start: str, *, holding: bool = False, joints=None) -> RecArm:
        """arm_id 를 start 자세의 새 가짜 팔로 바꾼다.

        start: "fold" (config 접힌 자세, 빈 집게 닫힘) · "standby" (대기 자세 손끝 + 손목 돌림) ·
            "joints" (joints 그대로). holding: 조각을 쥔 채 (piece_grip 15%).
        """
        close = empty_close(arm_id) or 0.0
        if start == "fold":
            q = intent()["fold"].get(arm_id)
            if q is None:
                raise ValueError(f"{arm_id}: 가르친 접힌 자세(관절 5개)가 설정에 없음")
            j = [*q, 15.0 if holding else close]
        elif start == "standby":
            j = [*self.standby_q(arm_id), 15.0 if holding else close]
        elif start == "joints":
            j = [float(v) for v in joints]
        else:
            raise ValueError(start)
        arm = RecArm(arm_id, j, self.clock, self.log, piece_grip=15.0, release_on_open=True)
        if not holding:
            # 빈 집게로 닫혀 있고, 열었다 닫으면 다음 조각을 쥔다 (MockJointArm 의 "shut" 상태).
            # mock_robot.py 를 고치지 않으려고 그 안의 상태 값을 직접 맞춘다 (계획 1-4)
            arm.piece_grip, arm._grip_state = None, "shut"
        self.arms[arm_id] = arm
        return arm

    def standby_q(self, arm_id: str) -> list[float]:
        """대기 자세 손끝에 맞춘 관절 5개 (접힌 자세에서 출발해 푼 해, 손목 = wrist_roll)."""
        goal = self.cfg.standby_mm(arm_id)
        if goal is None:
            raise ValueError(f"{arm_id}: config standby 없음")
        kin = pk.real_kinematics(arm_id)
        seed = list(intent()["fold"].get(arm_id) or [0.0, 0.0, 0.0, 70.0, 0.0])
        q = motion.reach_pose(kin.tip, seed, tuple(goal), kin.limits)
        return sb.with_roll(q, intent()["roll"].get(arm_id), kin.limits)

    def _roll(self, arm_id: str) -> float | None:
        fn = getattr(self.cfg, "roll_deg", None)
        return fn(arm_id) if callable(fn) else None

    # ---- 돌리기
    def _note(self, arm_id: str, what: str, r: SkillResult) -> SkillResult:
        self.log.results.append((arm_id, what, r))
        return r

    def go_fold(self, arm_id: str, **kw) -> SkillResult:
        """앱 설정의 접힌 자세로 (돌리는 코드의 설정 — 손끝 값이든 관절값이든 그대로)."""
        arm = self.arms[arm_id]
        arm.step_name = getattr(sb, "FOLD_STEP_NAME", "접힌 자세로")
        goal = dict(self.cfg.fold).get(arm_id)
        r = _call(
            sb.go_fold,
            arm,
            arm_id,
            goal,
            danger=lambda _a: lambda: "",
            clock=self.clock,
            roll=self._roll(arm_id),
            close_pct=empty_close(arm_id),
            **kw,
        )
        return self._note(arm_id, "fold", r)

    def go_standby(self, arm_id: str, **kw) -> SkillResult:
        arm = self.arms[arm_id]
        arm.step_name = sb.STEP_NAME
        r = _call(
            sb.go_standby,
            arm,
            arm_id,
            self.cfg.standby_mm(arm_id),
            danger=lambda _a: lambda: "",
            clock=self.clock,
            roll=self._roll(arm_id),
            close_pct=empty_close(arm_id),
            **kw,
        )
        return self._note(arm_id, "standby", r)

    def handover(self):
        """조립 흐름이 쓰는 건넴 띠 Skill.

        runtime.attach_assembly 와 같은 설정이다 (손목 맞추기 없음).
        """
        from app.core import hand_zone as hz
        from app.core.layout import load_soma_slots
        from app.core.types import Slot
        from app.skills import band_handover as bh

        settings = bh.load_settings()
        zones = hz.load()
        storage, _arm_of, cfg = load_soma_slots()
        size = tuple(float(v) for v in cfg["slot_mm"])
        hand_slots = {
            str(hid): Slot(str(hid), "handover", (*map(float, h["center_mm"]), 0.0), size, None)
            for hid, h in (cfg.get("handover") or {}).items()
        }
        return _call(
            bh.BandHandover,
            self.arms,
            settings,
            zones.band_x_mm,
            danger=lambda _a: lambda: "",
            clock=self.clock,
            posture=pk.canonical_posture,
            slots={sl.id: sl for sl in storage},
            handover_slots=hand_slots,
            handover_poses=pk.load_handover_poses(),
            band_y=getattr(zones, "band_y_mm", None),
            sees_all=lambda: True,  # 가짜 작업대는 적힌 물체가 전부다
        )

    def give_to_slot(self, obj: ObjectInfo, arms: Sequence[str] | None = None) -> SkillResult:
        """말로 시킨 건네기 ("T 조각 줘"): 집어서 전달 칸에 놓고 대기 자세(쉬는 자리)에서 쉰다.

        runtime.make 와 같게 대기 자세 · 손목 돌림이 있는 팔은 그것을 쉬는 자리로 쓴다.
        놓은 뒤 카메라 확인은 건너뛴다 (allow_unverified — 확인은 이 탐색의 대상이 아니다).
        """
        from app.core.types import PlanStep

        roll = getattr(self.cfg, "wrist_roll", ())
        setups = _call(
            pk.setups_with_standby,
            dict(self.cfg.standby),
            rolls={a: v for a, v in dict(roll).items() if v is not None},
        )
        use = {a: self.arms[a] for a in (arms or ARMS)}
        for a in use.values():
            a.step_name = "hand_over"
        sk = _call(
            pk.HandOverSkill,
            use,
            setups,
            danger=lambda _a: lambda: "",
            clock=self.clock,
            posture=pk.canonical_posture,
            allow_unverified=True,
            sees_all=lambda: True,  # 가짜 작업대는 적힌 물체가 전부다
        )
        r = sk.execute(PlanStep("hand_over", obj.id, None), voice_world([obj]))
        return self._note(str((r.observations or {}).get("arm") or ""), "hand_over", r)

    def pick_hold(self, arm_id: str, obj: ObjectInfo, skill=None) -> SkillResult:
        self.arms[arm_id].step_name = "pick_hold"
        sk = skill or self.handover()
        return self._note(arm_id, "pick_hold", sk.pick_hold(arm_id, obj))

    # ---- 검사
    def check_basic(self, extra_boxes: Sequence[inv.Box] = ()) -> list[inv.Violation]:
        """I2 (바닥 · 상자) · I3 (관절 범위) 를 지금까지의 명령 전부로 본다."""
        out = inv.check_limits(self.log.moves, limits(), GRIP_RANGE)
        for a in ARMS:
            qs = [m.q for m in self.log.moves if m.arm == a]
            if qs:
                out += inv.check_clearance(a, tips(a, qs), floor_mm=0.0, boxes=extra_boxes)
        return out

    def check_rest(self, arm_id: str, pose: str, empty: bool = True) -> list[inv.Violation]:
        """I1: arm_id 가 지금 pose 의 정한 값 안인가. 정한 값이 없으면 []."""
        spec = rest_spec(arm_id, pose, empty)
        return [] if spec is None else inv.check_rest(arm_id, self.arms[arm_id].read_joints(), spec)


def storage_piece(slot_id: str, cls: str = "soma_t", yaw: float = 0.0) -> ObjectInfo:
    """수납칸 가운데에 기본 자세(grasp.SHAPES)로 누운 조각 (config/slots_soma.yaml 자리).

    높이(pose z)는 그 자세 높이의 절반 — 두 층 조각(P · A · B)은 25mm (12/09 탐색 장치 수정:
    처음에는 모두 12.5 로 두어 P · A · B 가 늘 "자세 · 방향 모름" 으로 거절됐다).
    """
    from app.core.layout import load_soma_slots
    from app.skills import grasp

    storage, _arm_of, _cfg = load_soma_slots()
    s = next(sl for sl in storage if sl.id == slot_id)
    x, y = s.center_mm[0], s.center_mm[1]
    cells = grasp.SHAPES.get(cls)
    z = PIECE_Z_MM if cells is None else pk._layers(cells) * pk.CUBE_MM / 2
    return ObjectInfo(f"{cls}_{slot_id}", cls, 0.9, (x, y, z), yaw, slot_id)


def voice_world(objs: Sequence[ObjectInfo]):
    """말로 시킨 일에 줄 World State.

    수납칸 · 전달 칸은 config/slots_soma.yaml 자리다. 손 · 정지는 없다.
    """
    from app.core.layout import load_soma_slots
    from app.core.types import RobotState, SafetyState, Slot, WorldState

    storage, _arm_of, cfg = load_soma_slots()
    size = tuple(float(v) for v in cfg["slot_mm"])
    slots = {s.id: s for s in storage}
    for hid, h in (cfg.get("handover") or {}).items():
        slots[str(hid)] = Slot(str(hid), "handover", (*map(float, h["center_mm"]), 0.0), size, None)
    for o in objs:
        if o.slot_id in slots:
            s = slots[o.slot_id]
            slots[o.slot_id] = Slot(s.id, s.zone, s.center_mm, s.size_mm, o.id)
    robots = {a: RobotState("IDLE", True, None) for a in ARMS}
    return WorldState("rig", 0.0, list(objs), slots, robots, [], SafetyState(False, False), True)


def storage_arm(slot_id: str) -> str:
    from app.core.layout import load_soma_slots

    return load_soma_slots()[1][slot_id]
