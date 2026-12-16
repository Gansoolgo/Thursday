"""집어 옮기기 · 건네기 Skill — `pick_place` · `hand_over` (#10, interfaces 5장).

흐름: World State 의 물건 (종류 · 위치 · 방향) → 잡을 자리 (grasp.py) → 팔 고르기 → IK 계획
(motion.py) → 실행 → 결과 확인.

- 팔 고르기 (D-18 · 7번): 계획이 풀리는 팔만 후보 → 쉬고 있는 팔 중 물건에 더 가까운 팔.
- 놓는 자리: 물건의 무게중심이 목표 칸 가운데에 오게, 집은 방향 그대로 놓는다.
- `hand_over` 는 지금 **전달 칸에 놓기만** 한다 (그 팔에 가까운 handover 칸). 손 위 건네기는 #38 뒤.
  전달 칸은 수직 집게 IK 로 닿지 않아 (y 약 240 아래), **손으로 가르친 놓는 자세**
  (`config/handover_poses.yaml`, 칸 · 팔마다) 가 있으면 그 관절값으로 놓는다 (12/04 결정).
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

import json
import math
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import NamedTuple

import numpy as np

from app.core import grasp_config
from app.core.types import ObjectInfo, PlanStep, SkillResult, Slot, WorldState
from app.skills import grasp, ik, motion

CUBE_MM = 25.0  # 소마큐브 한 칸
# 전달 칸 가운데에서 이 거리 안에 손이 보이면 (구역 상관없이) 그 칸에 놓지 않고 기다린다.
# 전달 칸은 빨간 선 사람 쪽이라 interfaces 5장 "사람 구역 손은 무시" 를 여기에는 쓰지 않는다.
# 거리는 config/grasp.yaml hand_clear_mm (결정 24, 12/13: 100 → 60).
# 가르친 놓는 자세에 더해 볼 손목 돌리기 (도, 앞에서부터). 가르친 자세는 집게가 43~48° 기울어
# 잡은 칸 옆으로 뻗은 조각은 끝이 매트 아래로 계산된다 → 돌려서 뻗은 쪽을 들어 올린다 (12/04 계산).
RELEASE_ROLLS = (0.0, 90.0, -90.0, 45.0, -45.0)


@dataclass(frozen=True)
class SlotGrip:
    """한 칸에서 한 닫는 방향으로 실제 팔이 확인한 값."""

    yaw_deg: float  # 손가락이 닫히는 방향: 90 = 앞뒤, 0 = 좌우 (180° 돌려도 같음)
    close_shift_mm: float  # 닫힘 보정 (grasp_shift 의 집게 y 값을 대신한다)
    grasp_z_mm: float  # 잡는 손끝 높이
    at_mm: tuple[float, float]  # 실제로 집어 본 자리 (잡는 점 x, y). 이 근처에서만 쓴다


# 칸별 확인 값과 잡는 방향의 차이 허용 (도). 비전 방향 오차를 받기 위한 임시 값.
SLOT_YAW_TOL_DEG = 10.0
# 칸별 확인 값을 쓰는 자리: 집어 본 자리에서 x · y 각각 이만큼 안 (12/04 확인 범위와 같은 ±10mm).
# 칸 전체(50mm)에 쓰면 재지 않은 자리에서 낮게 내려간다 (Codex 리뷰).
SLOT_GRIP_NEAR_MM = 10.0
# ArmSetup.grasp_lower_mm 상한. 12/04 · 12/09 실물로 잡아 본 가장 낮은 높이가 9mm (바닥 칸 가운데
# 12.5mm - 3.5) 라 그보다 낮게는 두지 않는다.
# 12/14: 팔 1 이 T 를 옮기다 빠져 7.5 로 올려 시험 (손끝 5mm = motion.height_problem 하한, 사용자
# 결정 "매트 긁어도 됨"). 실물 확인 전 — 매트를 누르면 부하 정지가 날 수 있다.
GRASP_LOWER_MAX_MM = 7.5

# 12/04 팔 2 실물 값 (docs/records/experiments/2026-12-03_4_ik-pick-place.md 12/04 "제안 값").
# 기록의 칸 5 · 6 · 7 은 옛 번호다 — 지금 칸 ID 로 S4 · S5 · S6 (config/slots_soma.yaml).
# S6 는 좌우만: 앞뒤로 쥐면 고정 손가락이 조각 윗면에 걸림. S6 가운데 (385, 295) 는 12/04 에 잰
# 옛 칸 7 (385, 285) 보다 y +10mm 옮겨진 자리다 (12/04 오후 칸 다시 정함, #184).
# S7 은 팔 2 로 집어 본 적이 없어 넣지 않는다 (2026-12-07 결정: 실물 확인 전까지 거절).
# 12/09 부터 DEFAULT_SETUPS 는 이 값을 쓰지 않는다 (아래).
# 칸별 제한이 다시 필요하면 slot_grips 로 준다.
# at_mm 은 12/04 시험 명령의 자리 (기록 부록: 옛 칸 5 (390, 370) · 6 (470, 370) · 7 (390, 290)).
FOLLOWER_2_GRIPS: dict[str, tuple[SlotGrip, ...]] = {
    "S4": (SlotGrip(90.0, -8.0, 9.0, (390.0, 370.0)),),
    "S5": (SlotGrip(90.0, -8.0, 9.0, (470.0, 370.0)), SlotGrip(0.0, -2.0, 11.0, (470.0, 370.0))),
    "S6": (SlotGrip(0.0, -2.0, 11.0, (390.0, 290.0)),),
}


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
    # 자리마다 다른 손끝 어긋남 보정 (motion.TipFix). None = 고정 보정(mat_bias)만 — 예전과 같음
    tip_fix: motion.TipFix | None = None
    min_grasp_z: float | None = None  # 매트 가까이를 아직 확인 안 한 팔은 이 높이 아래로 안 감
    # 잡는 높이를 조각 칸 가운데보다 이만큼 낮춘다 (mm, 0 ~ GRASP_LOWER_MAX_MM).
    # 칸별 값(slot_grips)을 쓰면 안 씀.
    grasp_lower_mm: float = 0.0
    # 칸 ID → 확인한 (방향 · 보정 · 높이). 주면 집는 점 · 놓는 점이 이 칸들 안이고 방향이 맞아야
    # 하며 바닥층 칸만 잡는다. 닫힘 보정 · 잡는 높이는 여기 값을 쓴다. None = 칸 제한 없음.
    slot_grips: Mapping[str, tuple[SlotGrip, ...]] | None = None
    # 전달 칸에 놓은 뒤 쉬는 손끝 자리 (매트 x, y, z mm). None = 예전처럼 집은 칸(A) 위로 돌아옴.
    park_mm: tuple[float, float, float] | None = None
    # 쉬는 자리의 손목 돌림 (관절 5, 도, config wrist_roll). None = 예전처럼 손목 그대로.
    park_roll: float | None = None
    # True: 칸 사이 옮기기에서 옆이 비면 위 높이(above_mm)보다 낮게 지나 길을 줄인다
    # (motion.plan_pick_place fit_above). 실제 팔로 확인 전이라 기본은 꺼 둔다.
    fit_above: bool = False

    def __post_init__(self) -> None:
        low = float(self.grasp_lower_mm)
        if not (math.isfinite(low) and 0.0 <= low <= GRASP_LOWER_MAX_MM):
            raise ValueError(f"grasp_lower_mm 는 0~{GRASP_LOWER_MAX_MM}mm (받은 값 {low})")


# 팔 1 쉬는 자리: S3 왼쪽 바깥. 12/07 통합 시험에서 A(S3) 위로 돌아온 팔이 위 카메라에서
# S3 의 조각을 가렸다. 계산(받침 축 (51.9, 493.9) · URDF)으로 이 자리에서 팔 몸통 중심선이
# S1 · S2 · S3 칸에서 15mm 넘게 떨어지는 것을 골랐다 (확인 범위 안 점 중 가장 멀다).
# 실제 팔 · 카메라로는 확인 전.
FOLLOWER_1_PARK_MM = (95.0, 330.0, 120.0)

# 실제 팔 반복 시험 값 (docs/records/experiments/2026-12-03_4_ik-pick-place.md).
# follower_1: 12/03.
# follower_2: 12/09 — 칸별 값(FOLLOWER_2_GRIPS) 대신 팔 1 처럼 확인 범위 안 아무 방향 (사용자 결정).
#   보정 · 높이는 12/09 위 카메라로 본 Z 조각을 S7 · S4 에서 H2 로 옮긴 2번 성공 값
#   (spikes/ik_pick_place.py --to-slot H2 --vision, 집게 방향 -87° · -89°):
#   매트 보정 (-21, 14), 집게 축 (0, -2). 잡는 높이는 세 번 모두 "3mm 더 깊게" (처짐 보정 없이
#   손끝이 약 5mm 높게 닿음, 2026-12-03_4_arm2-touch-error.md 12/09 절) → 3mm 낮춤.
#   같은 날 이 기본값 그대로 칸 4 · 5 · 6 · 7 에서 앞뒤 · 좌우 · 대각선 잡기 5번 모두 성공
#   (docs/records/experiments/2026-12-09_183_vision-pick-to-handover.md). 칸 가장자리 밖은 확인 전.
DEFAULT_SETUPS: dict[str, ArmSetup] = {
    "follower_1": ArmSetup(
        # 12/16: 사용자가 손으로 맞춘 값 (spikes/pick_compare.py --grip). 예전 40
        21.3,
        5.0,
        motion.CHECKED_AREA["follower_1"],
        park_mm=FOLLOWER_1_PARK_MM,
        # 12/14 실물: 고무 없는 회색 집게라 T 를 옮기다 3번 다 빠짐 (부하 24~35% → 3~5%).
        # 쥔 뒤 명령 = max(닫기값 5, 쥔 위치 − 이 값) 이라 10 이면 닫기값 5 까지 민다
        # (기본 5 의 약 1.5배).
        # 고무를 붙이면 기본값으로 되돌릴지 다시 본다. 집게 온도 지켜볼 것 (12/03 끝까지 밀어 과열)
        squeeze_pct=10.0,
        # 12/14: 쥐는 힘 10 으로도 H1 로 내려가며 손목이 꺾일 때 빠짐 → 손끝 12.5 → 5mm 로 깊게 문다
        grasp_lower_mm=7.5,
        tip_fix=motion.TIP_FIX["follower_1"],  # 12/14 위치별 손끝 보정 (실측 8자리 3mm 안)
    ),
    "follower_2": ArmSetup(
        # 12/14: 90% 로 열고 내려가다 옆 조각에 닿아 L 을 못 집음 → 60% → 30% → 45% (사용자 결정).
        # 30% 에선 A 를 두 번 빈 집게로 닫음. T 를 쥐면 12.5~14% 라 여유를 너무 줄이면 손가락이 얹힘
        # 12/16: 사용자가 손으로 맞춘 값 22.7 (spikes/pick_compare.py --grip). 예전 45
        22.7,
        5.0,
        motion.CHECKED_AREA["follower_2"],
        squeeze_pct=5.0,
        # 12/16: mat_bias 는 팔 자체의 어긋남 (TIP_FIX 의 ref 값 (-9.1, 3.1), 팔 1 과 같은 뜻),
        # 고정 손가락 쪽으로 비키는 양은 집게 축 (grasp_shift). 예전 (-21, 14) · (0, -2) 는 한 방향
        # (-88°) 에서 맞춰, 닫는 방향에 따라 옆으로 최대 15mm · 고정 손가락 쪽 -3~18mm 로 벗어났다
        # (Z 옆 칸 위를 누름). 지금 값은 어느 방향이든 고정 손가락 쪽 13mm · 옆 0
        grasp_shift=(0.0, -13.0),
        mat_bias=(-9.0, 3.0),
        grasp_lower_mm=3.0,
        tip_fix=motion.TIP_FIX["follower_2"],  # 12/14 위치별 손끝 보정 (실측 8자리 3mm 안)
    ),
}


# 손으로 맞춘 집게 연 값 (이 PC 값 · git 밖). spikes/pick_compare.py --grip 이 쓴다
OPENING_PATH = Path(__file__).resolve().parents[2] / "logs" / "hanbang" / "gripper_open.json"
MIN_OPEN_PCT = 20.0  # 25mm 조각을 쥐면 12.5~14% — 더 좁으면 손가락이 조각을 누르며 내려간다


def opening_problem(pct) -> str:
    """손으로 맞춘 집게 연 값을 못 쓰는 이유, 쓸 수 있으면 ""."""
    if isinstance(pct, bool) or not isinstance(pct, int | float) or not math.isfinite(pct):
        return f"집게 연 값이 숫자가 아닙니다: {pct!r}"
    if not MIN_OPEN_PCT <= pct <= 100:
        return f"집게 연 값 {pct:.1f}% 는 {MIN_OPEN_PCT:.0f} ~ 100% 밖입니다"
    return ""


def load_openings(path: Path | None = None) -> dict[str, float]:
    """저장한 팔별 연 값. 파일이 없으면 {}, 못 쓰는 값이면 ValueError."""
    path = OPENING_PATH if path is None else path
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: 팔 이름: 값 모양이 아닙니다")
    for arm_id, pct in data.items():
        why = opening_problem(pct) if arm_id in DEFAULT_SETUPS else "모르는 팔"
        if why:
            raise ValueError(f"{path} {arm_id}: {why}")
    return {k: float(v) for k, v in data.items()}


def save_opening(arm_id: str, pct: float, path: Path | None = None) -> Path:
    """한 팔의 연 값을 저장한다 (다른 팔 값은 그대로)."""
    path = OPENING_PATH if path is None else path
    why = opening_problem(pct) if arm_id in DEFAULT_SETUPS else f"모르는 팔: {arm_id}"
    if why:
        raise ValueError(why)
    data = {**load_openings(path), arm_id: round(float(pct), 1)}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1), encoding="utf-8")
    return path


def apply_openings(path: Path | None = None) -> dict[str, float]:
    """저장한 연 값을 DEFAULT_SETUPS 에 덮어쓴다. 앱 · 도구를 켤 때 한 번 부른다.

    DEFAULT_SETUPS 를 고치는 것은 Skill 값과 대기 자세의 빈 집게 판정 (standby.empty_open_pct) 이
    같은 값을 봐야 해서다. → 덮어쓴 값.
    """
    found = load_openings(path)
    for arm_id, pct in found.items():
        DEFAULT_SETUPS[arm_id] = replace(DEFAULT_SETUPS[arm_id], open_pct=pct)
    return found


def setups_with_standby(
    standby: Mapping[str, Sequence[float]],
    base: Mapping[str, ArmSetup] | None = None,
    rolls: Mapping[str, float] | None = None,
) -> dict[str, ArmSetup]:
    """대기 자세(config/hanbang_v2.yaml standby)가 있는 팔은 그것을 쉬는 자리(park_mm)로 쓴다.

    없는 팔은 base 그대로 — 팔 1 은 계산값 FOLLOWER_1_PARK_MM, 팔 2 는 쉬는 자리 없음 (A 위).
    대기 자세는 사람이 실물로 정한 값이라 계산값보다 앞선다. 쉬는 자리는 전달 칸에 놓은 뒤
    (plan_pick_taught) 에만 쓴다 — 칸 사이 옮기기(plan_pick_place)는 지금처럼 B 위에서 끝난다.
    rolls: 팔마다 손목 돌림 (config wrist_roll). 대기 자세를 쉬는 자리로 쓰는 팔에만 park_roll 로
    넣는다 — [대기 자세로] 와 같은 손목으로 쉬게 (12/08). 없는 팔은 예전처럼 손목 그대로.
    """
    out = dict(DEFAULT_SETUPS if base is None else base)
    for arm_id, mm in standby.items():
        if arm_id in out:
            roll = (rolls or {}).get(arm_id)
            out[arm_id] = replace(
                out[arm_id],
                park_mm=tuple(float(v) for v in mm[:3]),
                park_roll=None if roll is None else float(roll),
            )
    return out


PARK_ROLL_TOL_DEG = 8.0  # 쉬는 자리 손목 확인 기준 (standby.FOLD_JOINT_TOL_DEG 와 같음)


def _note_park_roll(arm, roll: float, obs: dict) -> None:
    """쉬는 자리에 온 뒤 관절 5 를 다시 읽어 설정 손목(park_roll)과 견준다 (12/08).

    결과(SUCCESS · 실패)는 바꾸지 않는다 — 조각은 이미 놓았고 확인은 위 카메라(_verify)가 한다.
    어긋났으면 observations 에 park_roll_off 를 남긴다 (다음 [대기 자세로] · 접기는 손목을 다시
    roll 로 맞추고 도착을 본다).
    """
    try:
        q = arm.read_joints()
    except Exception:
        q = None
    if q is None:
        obs["park_roll_off"] = "쉬는 자리 관절 읽기 실패 — 손목 확인 못 함"
        return
    got = round(float(q[4]), 1)
    obs["park_roll_deg"] = got
    if not abs(got - float(roll)) <= PARK_ROLL_TOL_DEG:
        obs["park_roll_off"] = (
            f"쉬는 자리 손목 {got:.0f}도 (설정 {float(roll):.0f}도, 기준 {PARK_ROLL_TOL_DEG:.0f}도)"
        )


@dataclass
class Choice:
    """출발 전에 정한 것: 어느 팔로, 어떻게 잡아, 어디에 놓나."""

    arm_id: str
    dest: Slot
    grasp: grasp.Grasp
    plan: motion.Plan
    setup: ArmSetup
    notes: list[str] = field(default_factory=list)
    turn_deg: float = 0.0  # 놓을 때 조각을 돌리는 각도 (위에서 봐서 반시계, 결정 29)
    tilt_deg: float = 0.0  # 집게를 기울인 각도. 0 = 수직 (결정 14)


class Kinematics(NamedTuple):
    """팔 하나의 계산: 매트 → 관절 (solve), 관절 → 집게 축 (axes), 관절 → 손끝 (tip).

    limits: 관절 1~5 범위 (최소, 최대). 가르친 자세를 이 범위로 확인한다 (None = 안 봄, 가짜 IK 만).
    frame: 관절 → 집게 축 3개 (매트 좌표 3×3). 가르친 자세에서 쥔 조각의 가장 낮은 점 계산용.
        None 이면 가르친 자세로 놓지 않는다.
    tilted: 기울기 (도) → 집게를 그만큼 기울여 푸는 solve (결정 14). None 이면 기울이지 않는다.
    """

    solve: motion.Solver
    axes: motion.Axes
    tip: Callable[[Sequence[float]], np.ndarray]
    limits: tuple | None = motion.JOINT_LIMITS
    frame: Callable[[Sequence[float]], np.ndarray] | None = None
    tilted: Callable[[float], motion.Solver] | None = None


TILTS_DEG = (5.0, 10.0)  # 수직으로 못 잡을 때 차례로 해 보는 기울기 (grasp.yaml tilt_max_deg 까지)


def tilts(kin) -> tuple[float, ...]:
    """해 볼 집게 기울기, 수직 먼저 (결정 14). 기울여 푸는 계산기가 없으면 수직만."""
    cfg = grasp_config.load()
    if getattr(kin, "tilted", None) is None or kin.frame is None or cfg.ik != "analytic":
        return (0.0,)
    return (0.0, *(t for t in TILTS_DEG if t <= cfg.tilt_max_deg))


def lift_less_ok(sees_all: bool, slot_id: str | None) -> bool:
    """집은 뒤 50mm 를 다 못 들 때 40 · 30mm 만 들어 봐도 되나 (결정 13).

    옆을 다 봤으면 (sees_all) 된다. 받침 앞 칸 (grasp.yaml lower_lift_slots) 조각은 다 못 봤어도
    된다 — 50mm 를 다 들면 관절 범위 밖이라 거의 못 집었다 (12/15). 옆 물체 목록이 없으면
    (모름) 덜 들기 계획이 따로 막는다 (band_handover known · plan_pick obstacles).
    """
    return bool(sees_all) or (
        slot_id is not None and slot_id in grasp_config.load().lower_lift_slots
    )


def tilt_kin(kin, tilt_deg: float):
    """kin 에서 집게를 tilt_deg 기울여 푸는 계산기 (0 이면 그대로)."""
    return kin._replace(solve=kin.tilted(tilt_deg)) if tilt_deg else kin


def real_kinematics(arm_id: str) -> Kinematics:
    return Kinematics(
        motion.mat_solver(arm_id),
        lambda q: motion.grip_axes(arm_id, q),
        lambda q: motion.tip_mat(arm_id, q),
        motion.joint_limits(arm_id),
        lambda q: motion.grip_frame(arm_id, q),
        lambda tilt: motion.mat_solver(arm_id, tilt_deg=tilt),
    )


HANDOVER_POSES = Path(__file__).resolve().parents[2] / "config" / "handover_poses.yaml"
Taught = Mapping[str, Mapping[str, motion.TaughtPlace]]  # 칸 id → 팔 id → 가르친 자세


def _joints5(v, where: str) -> tuple[float, ...]:
    if not isinstance(v, (list, tuple)):  # "12345" 같은 글자 · dict 를 관절값으로 읽지 않게
        raise ValueError(f"{where}: 관절값은 [1, 2, 3, 4, 5] 같은 목록이어야 합니다")
    q = tuple(float(x) for x in v)
    if len(q) == 6:  # 한방 "관절 1~6" 을 그대로 붙여도 된다 — 집게(6번째)는 버린다
        q = q[:5]
    if len(q) != 5:
        raise ValueError(f"{where}: 관절 5개 (또는 집게 포함 6개) 가 아닙니다")
    return q


def load_handover_poses(path: Path = HANDOVER_POSES) -> dict[str, dict[str, motion.TaughtPlace]]:
    """가르친 놓는 자세 파일 → {칸 id: {팔 id: TaughtPlace}}. 파일이 없으면 빈 dict.

    값이 틀리면 (관절 수 · 범위) ValueError — 틀린 자세로 팔을 보내지 않게 시작할 때 멈춘다.
    """
    if not path.exists():
        return {}
    import yaml

    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    out: dict[str, dict[str, motion.TaughtPlace]] = {}
    for slot_id, arms in raw.items():
        for arm_id, v in (arms or {}).items():
            where = f"{path.name} {slot_id}.{arm_id}"
            if not isinstance(v, Mapping) or "above" not in v or "release" not in v:
                raise ValueError(f"{where}: above · release 가 있어야 합니다")
            t = motion.TaughtPlace(
                _joints5(v["above"], f"{where}.above"), _joints5(v["release"], f"{where}.release")
            )
            lim = (
                motion.joint_limits(str(arm_id)) if arm_id in ik.CALIB_MAT else motion.JOINT_LIMITS
            )
            bad = motion.taught_problem(t, lim)
            if bad:
                raise ValueError(f"{where}: {bad}")
            out.setdefault(str(slot_id), {})[str(arm_id)] = t
    return out


def _pan_xy(arm_id: str) -> tuple[float, float]:
    m = ik.CALIB_MAT[arm_id].mount
    f = math.radians(m.forward_deg)
    return m.x_mm + ik.PAN_AXIS_MM * math.cos(f), m.y_mm + ik.PAN_AXIS_MM * math.sin(f)


def _dist(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def fold_approach(
    kin, arm_id: str, start: Sequence[float], obstacle_top_mm: float, start_area=None
):
    """지금 팔이 접힌 자세 (또는 출발 범위 밖 · 받침 둘레 안) 면 준비 자세를 거치지 않고 바로
    A 위로 가는 앞부분 (결정 4), 아니면 None.

    standby.fold_approach 를 부른다 (standby 가 이 모듈을 쓰므로 여기서 불러온다). 접힌 자리에서
    들 수 없으면 motion.StartOutsideArea — 두뇌가 예전처럼 대기 자세로 편 뒤 다시 한다.
    """
    from app.skills import standby as sb

    tip = kin[2]
    limits = kin[3] if len(kin) > 3 and kin[3] is not None else motion.JOINT_LIMITS
    frame = kin[4] if len(kin) > 4 else None
    try:
        return sb.fold_approach(
            tip, start, arm_id, obstacle_top_mm, limits, frame=frame, start_area=start_area
        )
    except ValueError as e:
        p0 = [float(v) for v in tip(start)[:3]]
        raise motion.StartOutsideArea(str(e), p0, p0) from None


def slot_box(slot: Slot):
    """칸의 네모 ((x0, x1), (y0, y1))."""
    (cx, cy), (w, h) = slot.center_mm[:2], slot.size_mm[:2]
    return ((cx - w / 2, cx + w / 2), (cy - h / 2, cy + h / 2))


def place_box(slot: Slot):
    """전달 칸에 놓을 때 조각 가운데가 들어와야 하는 네모: 칸 + handover_margin_mm (결정 25)."""
    m = slot_margin(slot.zone) if slot.zone == "handover" else 0.0
    (x0, x1), (y0, y1) = slot_box(slot)
    return ((x0 - m, x1 + m), (y0 - m, y1 + m))


def slot_margin(zone: str) -> float:
    """칸 경계에서 이만큼 밖까지 그 칸 조각으로 본다. world_state 와 같은 규칙."""
    rules = grasp_config.load()
    return {"storage": rules.slot_margin_mm, "handover": rules.handover_margin_mm}.get(zone, 0.0)


def _slot_gap(obj: ObjectInfo, slot: Slot) -> float:
    """물건 가운데가 칸 경계에서 얼마나 밖인가 (mm). 안이면 0."""
    return math.hypot(
        *(max(0.0, abs(obj.pose_mm[i] - slot.center_mm[i]) - slot.size_mm[i] / 2) for i in range(2))
    )


def in_slot(obj: ObjectInfo, slot: Slot, slots: Mapping[str, Slot]) -> bool:
    """물건 가운데가 그 칸 (위에서 봐서). world_state.slot_of 와 같은 규칙.

    수납칸은 경계에서 grasp.yaml slot_margin_mm (결정 5-a), 전달 칸은 handover_margin_mm 밖까지
    (결정 25). 여유가 겹치면 더 가까운 칸만.
    """
    gap = _slot_gap(obj, slot)
    if gap <= 0.0:
        return True
    if gap > slot_margin(slot.zone):
        return False
    return all(  # 거리가 같으면 칸 ID 순 — 한 물건이 두 칸에 든 것으로 보지 않게
        (gap, slot.id) < (g, s.id)
        for s in slots.values()
        if s.id != slot.id and (g := _slot_gap(obj, s)) <= slot_margin(s.zone)
    )


def spot_problem(
    obj: ObjectInfo,
    cells: Sequence[Cell],
    corners: Sequence[Sequence[float]],
    g: grasp.Grasp,
    grasp_z: float,
    others: Sequence[motion.Obstacle],
    lean: Sequence[float] = (0.0, 0.0),
) -> str:
    """집는 곳에서 연 손가락이 옆 물체 · 같은 조각의 다른 칸과 겹치면 이유, 아니면 "".

    lean: 집게가 기울었으면 motion.lean_of — 손가락 윗부분이 옆으로 나온 만큼도 본다 (결정 14).
    """
    polys = motion.cell_polys(corners)
    run = set(g.cells)
    own = [
        motion.Obstacle(polys[i], (c[2] + 1) * CUBE_MM, f"{obj.id} 다른 칸")
        for i, c in enumerate(cells)
        if tuple(c) not in run
    ]
    gap = max(motion.OPEN_GAP_MM, g.width_mm + 10.0)
    fingers = motion.finger_polys(float(g.center_mm[0]), float(g.center_mm[1]), g.yaw_deg, gap)
    for obs, margin in ((others, motion.CLEAR_XY_MM), (own, 0.0)):
        for ob in obs:
            if ob.top_mm > grasp_z and any(
                motion.polys_overlap(motion.leaning(f, lean, ob.top_mm - grasp_z), ob.poly, margin)
                for f in fingers
            ):
                return f"집는 곳: 연 손가락이 {ob.name or '옆 물체'} 에 닿습니다"
    return ""


TILT_FLOOR_MM = 3.0  # 기울여 잡을 때 벌린 손가락의 낮은 쪽 끝이 매트에서 이만큼은 떠 있어야 한다


def tilt_problem(
    obj: ObjectInfo,
    cells: Sequence[Cell],
    corners: Sequence[Sequence[float]],
    g: grasp.Grasp,
    grasp_z: float,
    others: Sequence[motion.Obstacle],
    frame_mat: np.ndarray,
) -> str:
    """집게를 기울여 잡는 자세 (집게 축 frame_mat) 에서 손가락 윗부분이 옆 물체 · 같은 조각의 다른
    칸에 닿거나 낮은 쪽 손가락 끝이 매트에 가까우면 이유, 아니면 "" (결정 14)."""
    gap = max(motion.OPEN_GAP_MM, g.width_mm + 10.0)
    dip = abs(frame_mat[2, 1]) * (gap / 2 + motion.FINGER_THICK_MM)
    dip += abs(frame_mat[2, 0]) * motion.FINGER_WIDTH_MM / 2
    if grasp_z - dip < TILT_FLOOR_MM:
        return f"집는 곳: 기운 손가락 끝이 매트 위 {grasp_z - dip:.0f}mm 로 내려갑니다"
    return spot_problem(obj, cells, corners, g, grasp_z, others, motion.lean_of(frame_mat))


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


def _near(at: tuple[float, float]) -> tuple[tuple[float, float], tuple[float, float]]:
    d = SLOT_GRIP_NEAR_MM
    return (at[0] - d, at[0] + d), (at[1] - d, at[1] + d)


def _measured(
    s: ArmSetup, slots: Mapping[str, Slot], p: motion.Spot, layer_z: float, where: str
) -> tuple[float, tuple[float, float]]:
    """잡는 점(놓는 점) p → (잡는 손끝 높이, 집게 축 보정).

    칸별 값이 없는 팔은 조각 칸 높이와 setup 값 그대로. 있는 팔은 p 가 든 칸의 확인 값 —
    칸 밖 · 확인 안 한 칸 · 방향 · 바닥층이 아닌 칸이면 ValueError.
    """
    if s.slot_grips is None:
        gz = layer_z - s.grasp_lower_mm
        # 하한은 낮춘 뒤의 실제 손끝 높이로 다시 본다 (부르는 쪽은 낮추기 전 높이만 봄)
        if s.min_grasp_z is not None and gz < s.min_grasp_z:
            raise ValueError(
                f"{where}: 잡는 높이 {gz:.1f}mm — 이 팔은 {s.min_grasp_z:.0f}mm 아래 미확인"
            )
        return gz, s.grasp_shift
    if abs(layer_z - CUBE_MM / 2) > 1e-6:
        raise ValueError(f"{where}: 바닥층이 아닌 칸 잡기는 이 팔로 확인 안 함")
    for slot_id, grips in s.slot_grips.items():
        slot = slots.get(slot_id)
        if slot is None or not motion.inside(slot_box(slot), p.x, p.y):
            continue
        turned = [
            gr
            for gr in grips
            if abs((p.yaw - gr.yaw_deg + 90.0) % 180.0 - 90.0) <= SLOT_YAW_TOL_DEG
        ]
        for gr in turned:
            if motion.inside(_near(gr.at_mm), p.x, p.y):
                return gr.grasp_z_mm, (s.grasp_shift[0], gr.close_shift_mm)
        if turned:
            at = " · ".join(f"({gr.at_mm[0]:.0f}, {gr.at_mm[1]:.0f})" for gr in turned)
            raise ValueError(
                f"{where} {slot_id}: ({p.x:.0f}, {p.y:.0f}) 는 집어 본 자리 {at} "
                f"±{SLOT_GRIP_NEAR_MM:.0f}mm 밖 (실물 확인 필요)"
            )
        known = " · ".join(f"{gr.yaw_deg:.0f}°" for gr in grips)
        raise ValueError(
            f"{where} {slot_id}: 닫는 방향 {p.yaw:.0f}° 는 확인 안 함 (확인한 방향 {known})"
        )
    known = ", ".join(s.slot_grips)
    for slot_id, slot in slots.items():
        if motion.inside(slot_box(slot), p.x, p.y):  # 칸 안이지만 이 팔로 재지 않은 칸
            raise ValueError(
                f"{where} {slot_id}: 이 팔로 집어 본 적 없음 (실물 확인 필요, 확인한 칸 {known})"
            )
    raise ValueError(
        f"{where} ({p.x:.0f}, {p.y:.0f}) 는 칸 밖 — 이 팔은 확인한 칸 ({known}) 에서만 잡고 놓음"
    )


UNKNOWN_CLS = "_unknown_thing"  # 칸은 찼는데 무엇인지 모르는 물건 (world 의 물건 종류가 아님)
# 그 물건이 차지하는 네모의 절반: 칸 (50mm) + 사방 5mm. 조각이 칸 밖으로 뻗은 몫은 덮지 못한다 —
# 가장 큰 조각(47.6)까지 덮으면 옆 칸 집기의 93% 가 막힌다 (12/13 계산, 30 이면 41%)
UNKNOWN_R_MM = 30.0
UNKNOWN_TOP_MM = 75.0  # 그 물건의 꼭대기: 가장 높이 세운 조각 (세 칸)
UNKNOWN_NAME = "모르는 물건"


def unknown_slots(slots: Mapping[str, object], ids: Collection[str]) -> list[str]:
    """찼다고 적혔는데 (occupied_by) 그 물건이 물건 목록에 없는 칸. slots 는 dict · Slot 둘 다.

    카메라가 무엇인지 확정하지 못한 칸이다. 적힌 이름은 "_0" 일 수도, 마지막에 본 조각일 수도
    있어 이름으로 가르지 않는다 (docs/intent/grasp-rules-relax.md 결정 1-6).
    """
    out = []
    for sid, s in slots.items():
        oid = s.get("occupied_by") if isinstance(s, Mapping) else getattr(s, "occupied_by", None)
        if oid and oid not in ids:
            out.append(sid)
    return out


def unknown_things(slots: Mapping[str, Slot], objects: Sequence[ObjectInfo]) -> list[ObjectInfo]:
    """모르는 물건이 있는 칸마다 가짜 물건 하나 — 장애물로만 쓴다 (집을 대상이 아님)."""
    return [
        ObjectInfo(
            id=f"{sid} {UNKNOWN_NAME}",
            cls=UNKNOWN_CLS,
            confidence=0.0,
            pose_mm=(
                float(slots[sid].center_mm[0]),
                float(slots[sid].center_mm[1]),
                UNKNOWN_TOP_MM / 2.0,
            ),
            yaw_deg=None,
            slot_id=sid,
        )
        for sid in unknown_slots(slots, {o.id for o in objects})
    ]


def only_unknown(others: Sequence[motion.Obstacle] | None) -> list[motion.Obstacle]:
    """장애물 중 모르는 물건만. 칸 안 조각을 집을 때도 연 손가락이 닿는지 본다."""
    return [ob for ob in others or () if ob.name.endswith(UNKNOWN_NAME)]


def unknown_box(o: ObjectInfo) -> motion.Obstacle:
    """자세를 모르는 물체: 무게중심에서 가장 먼 칸 모서리까지를 반지름으로 한 네모.

    어느 방향으로 놓여도 덮는다.

    소마 조각은 기본 자세(SHAPES)로 반지름을 잰다. 소마가 아니면 한 칸 (25mm) 크기로 본다.
    꼭대기 = pose_mm z × 2 (높이 절반), 적어도 한 칸.
    """
    cells = grasp.SHAPES.get(o.cls)
    if cells:
        cx = sum(c[0] for c in cells) / len(cells)
        cy = sum(c[1] for c in cells) / len(cells)
        r = max(
            math.hypot((c[0] + du - cx) * CUBE_MM, (c[1] + dv - cy) * CUBE_MM)
            for c in cells
            for du in (-0.5, 0.5)
            for dv in (-0.5, 0.5)
        )
    elif o.cls == UNKNOWN_CLS:
        r = UNKNOWN_R_MM
    else:
        r = CUBE_MM / 2 * math.sqrt(2)
    x, y = float(o.pose_mm[0]), float(o.pose_mm[1])
    poly = ((x - r, y - r), (x + r, y - r), (x + r, y + r), (x - r, y + r))
    return motion.Obstacle(poly, max(2.0 * float(o.pose_mm[2]), CUBE_MM), o.id)


TURN_NEAR_DEG = 5.0  # 카메라 방향 오차 몫: 지금 방향 ± 이만큼이 모두 집기 쉬우면 돌리지 않는다
TURN_TOL_DEG = 3.0  # 계획한 자세에서 조각이 실제로 도는 각도가 이만큼 안에서 맞아야 한다
TURN_TRIES = 3  # 가까운 방향부터 이만큼까지 해 보고, 안 되면 돌리지 않고 놓는다


def place_turns(slot_id: str, cls: str, yaw_deg: float) -> list[float]:
    """그 칸에 놓을 때 돌릴 각도 후보 (작은 것부터). 빈 목록 = 돌리지 않음 (결정 29).

    표 (config/place_yaw.yaml) 에서 양옆 방향도 되는 방향만 고른다 — 조금 틀어져 놓여도 집히게.
    그런 방향이 없으면 되는 방향 모두. 표에 없는 칸 · 조각이면 돌리지 않는다.
    """
    row = grasp_config.place_yaws().get((slot_id, cls))
    if row is None or not any(row):
        return []
    n, step = len(row), 360.0 / len(row)
    if all(row[round((yaw_deg + d) / step) % n] for d in (-TURN_NEAR_DEG, TURN_NEAR_DEG)):
        return []
    good = [i for i in range(n) if row[i - 1] and row[i] and row[(i + 1) % n]]
    good = good or [i for i in range(n) if row[i]]
    return sorted(((i * step - yaw_deg + 180.0) % 360.0 - 180.0 for i in good), key=abs)


def _turn(v: Sequence[float], deg: float) -> tuple[float, float]:
    """(x, y) 를 원점 둘레로 deg 만큼 반시계로 돌린 것."""
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return float(c * v[0] - s * v[1]), float(s * v[0] + c * v[1])


def _place_spot(obj: ObjectInfo, g: grasp.Grasp, dest: Slot, turn: float) -> motion.Spot:
    """조각 가운데가 칸 가운데에 오고 조각이 turn 만큼 돌게 놓을 때 손가락 가운데 자리."""
    dx, dy = _turn([g.center_mm[i] - obj.pose_mm[i] for i in range(2)], turn)
    return motion.Spot(dest.center_mm[0] + dx, dest.center_mm[1] + dy, g.yaw_deg + turn)


def place_problem(
    obj: ObjectInfo,
    cells: Sequence[Cell],
    corners: Sequence[Sequence[float]],
    g: grasp.Grasp,
    grasp_z: float,
    move: tuple[float, float],
    others: Sequence[motion.Obstacle],
    turn: float = 0.0,
    leans: Sequence[Sequence[float]] = ((0.0, 0.0), (0.0, 0.0)),
) -> str:
    """칸 사이 옮기기에서 내려가고 놓을 때 옆 물체와 겹치면 이유, 아니면 "" (#16).

    - A 에서 연 손가락 (잡는 점 둘레) 이 옆 물체 · 같은 조각의 다른 칸과 겹치는가
      (손가락 끝 높이 grasp_z 보다 높은 것만 — 그보다 낮은 칸 위로는 손가락이 내려가지 않음).
    - B 에 놓은 조각 (손가락 가운데 둘레로 turn 돌려 move 만큼 옮긴 칸들) 이 옆 물체와
      CLEAR_XY_MM 안으로 붙는가.
    - B 에서 놓으며 연 손가락이 옆 물체와 겹치는가.
    leans: 집게가 기울었으면 (A 에서, B 에서) 의 motion.lean_of.
    같은 조각끼리는 붙어 있으므로 여유 없이 (겹칠 때만) 본다.
    """
    polys = motion.cell_polys(corners)
    run = set(g.cells)
    own = [
        motion.Obstacle(polys[i], (c[2] + 1) * CUBE_MM, f"{obj.id} 다른 칸")
        for i, c in enumerate(cells)
        if tuple(c) not in run
    ]
    gap = max(motion.OPEN_GAP_MM, g.width_mm + 10.0)
    gx, gy = float(g.center_mm[0]), float(g.center_mm[1])
    dx, dy = move

    def shifted(poly):
        turned = (_turn((p[0] - gx, p[1] - gy), turn) for p in poly)
        return tuple((x + gx + dx, y + gy + dy) for x, y in turned)

    def hit(fingers, obstacles, floor_z, margin) -> str:
        for f in fingers:
            for ob in obstacles:
                body = motion.leaning(f, leans[1], ob.top_mm - floor_z)
                if ob.top_mm > floor_z and motion.polys_overlap(body, ob.poly, margin):
                    return ob.name or "옆 물체"
        return ""

    clear = motion.CLEAR_XY_MM
    bad = spot_problem(obj, cells, corners, g, grasp_z, others, leans[0])
    if bad:
        return bad
    for poly in polys:
        for ob in others:
            if motion.polys_overlap(shifted(poly), ob.poly, clear):
                who = ob.name or "옆 물체"
                return f"놓는 곳: 놓은 조각이 {who} 와 {clear:.0f}mm 안으로 붙습니다"
    at_b = motion.finger_polys(gx + dx, gy + dy, g.yaw_deg + turn, gap)
    moved_own = [motion.Obstacle(shifted(o.poly), o.top_mm, o.name) for o in own]
    place_tip = grasp_z + motion.PLACE_LIFT_MM
    who = hit(at_b, others, place_tip, clear) or hit(at_b, moved_own, place_tip, 0.0)
    if who:
        return f"놓는 곳: 놓으며 연 손가락이 {who} 에 닿습니다"
    return ""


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
        sees_all: Callable[[], bool] | None = None,
    ):
        self.arms = dict(arms)
        # 작업대에 확실히 모르는 물체가 없나 (WorldLoop.sees_all). None = 모름 → 덜 들지 않는다
        self.sees_all = sees_all
        self.setups = dict(DEFAULT_SETUPS if setups is None else setups)
        self.observe = observe
        self.danger = danger
        self.kinematics = kinematics or real_kinematics
        self._solved: dict = {}  # choose 한 번 동안 푼 IK (_solver)
        self.clock = clock
        self.posture = posture
        self.allow_unverified = allow_unverified

    # ---------- 목적지 (하위 클래스) ----------
    def _dests(
        self, step: PlanStep, world: WorldState, arm_id: str, hands: bool = True
    ) -> list[Slot] | str:
        """그 팔이 놓을 수 있는 칸 (먼저 시도할 순), 하나도 없으면 실패 코드.

        hands=False 면 손 때문에 뺀 칸도 넣는다 (기다리면 되는지 · 못 닿는지 가르기).
        """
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
        if not free and not self._has_area_arm() and self._no_area_arms():
            return "OUT_OF_REACH"  # 확인 범위가 있는 팔이 없고 있는 팔은 범위 없음 → 움직이지 않음
        if not free:
            return "ARM_CONFLICT"  # 쉬는 팔이 없음 (일하는 중 · 손이 가까움) → 기다렸다 다시
        if not any(self._reachable_dest(step, world, a) for a in free):
            if any(self._reachable_dest(step, world, a, hands=False) for a in free):
                return "ARM_CONFLICT"  # 닿는 칸 가까이 손이 있음 → 손이 비킬 때까지 기다렸다 다시
            return "OUT_OF_REACH"  # 쓰는 팔의 확인 범위 안에 놓을 칸이 없음
        return None

    def execute(self, step: PlanStep, world: WorldState) -> SkillResult:
        t0 = self.clock()
        bad = self.check_precondition(step, world)
        if bad:
            obs: dict = {"stage": "precondition"}
            if bad == "OUT_OF_REACH" and not self._has_area_arm() and self._no_area_arms():
                obs["no_area_arms"] = self._no_area_arms()
            if bad == "GRASP_FAILED":  # 두뇌가 사진을 몇 장 더 보고 다시 한다 (결정 10)
                obs["pose_unknown"] = True
            return self._result(self._status(bad), bad, obs, t0)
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
            "place_turn_deg": round(choice.turn_deg, 1),
            "grasp_tilt_deg": choice.tilt_deg,
            "taught_place": self._taught(choice.dest.id, choice.arm_id) is not None,
            "notes": list(choice.notes),  # 계획 메모 (가르친 자세를 올려 맞췄는지 등)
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
        if r.status == "MISSED":
            # 놓침이 빈 집게가 다 닫힌 것으로 확인됐나 (집게를 못 읽음 · 덜 닫힘이면 False).
            # 두뇌는 확인된 놓침만 저절로 풀고 다시 집는다 (시나리오 A8, Codex R-errand F2)
            obs["grip_empty"] = motion.grip_state(arm) == motion.GRIP_EMPTY
        if r.stop_failed:  # 세우며 보낸 정지가 실패 — 정지로 올려 사람에게 알린다 (Codex 재검토)
            obs["stop_failed"] = r.stop_failed
        code = {
            "ESTOP": "ESTOP",
            "MISSED": "GRASP_FAILED",
            "NOT_RELEASED": "PLACE_MISMATCH",
            # 놓은 뒤 쉬는 자리에서 빈 집게가 다 안 닫힘 (끼임) — 팔은 세웠다. 사람이 볼 일 (12/09)
            "GRIP_BLOCKED": "STATE_INVALID",
            "FAILED": "STATE_INVALID",
        }.get(r.status)
        if r.stop_failed:
            code = "ESTOP"
        if code:
            return self._result(self._status(code), code, obs, t0)
        if s.park_roll is not None and choice.plan.steps[-1].name.startswith("쉬는 자리로"):
            _note_park_roll(arm, s.park_roll, obs)
        return self._verify(obj.id, choice.dest, obs, t0)

    # ---------- 고르기 ----------
    def choose(
        self, step: PlanStep, world: WorldState, obj: ObjectInfo
    ) -> tuple[Choice | None, dict]:
        """쉬는 팔을 물건에 가까운 순으로, 놓을 칸 · 잡는 법을 좋은 순으로 시도한다.

        처음 풀리는 계획을 돌려준다. 없으면 (None, {"code", "reasons"}).
        """
        self._solved = {}
        reasons: list[str] = []
        starts: dict[str, dict] = {}  # 출발 자세가 확인 범위 밖이라 못 간 팔 (팔 → 손끝 위치)
        code = "OUT_OF_REACH"
        cells = self._cells(obj)
        if cells is None or obj.yaw_deg is None:
            return None, {"code": "GRASP_FAILED", "reasons": ["자세 · 방향 모름"]}
        arms = sorted(self._free_arms(world), key=lambda a: _dist(_pan_xy(a), obj.pose_mm))
        # 다른 물체 중 가장 높은 꼭대기 (pose_mm z = 높이 절반) — 쥐고 지나가는 높이 기준
        things = [*world.objects, *unknown_things(world.slots, world.objects)]
        top = max((2.0 * float(o.pose_mm[2]) for o in things if o.id != obj.id), default=0.0)
        others = self._obstacles(world, obj)  # 칸 사이 옮기기에서 옆 물체 검사 (#16)
        if not arms:
            return None, {"code": "ARM_CONFLICT", "reasons": ["쉬는 팔 없음"]}
        blocked: list[tuple[str, list[Slot]]] = []  # 손 때문에 뺀 칸 (팔마다)
        for arm_id in arms:
            dests = self._dests(step, world, arm_id)
            every = self._dests(step, world, arm_id, hands=False)
            if isinstance(every, list):
                ok = {s.id for s in dests} if isinstance(dests, list) else set()
                blocked.append((arm_id, [s for s in every if s.id not in ok]))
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
            got = self._first_plan(
                arm_id, s, obj, grasps, dests, world.slots, top, reasons, starts, others
            )
            if got is not None:
                return got, {}
        # 갈 수 있는 칸이 모두 안 되면: 손 때문에 뺀 칸으로는 되나 → 되면 손이 비킬 때까지 기다림
        for arm_id, dests in blocked:
            if not dests:
                continue
            s = self.setups[arm_id]
            grasps = grasp.plan_grasps(cells, obj.pose_mm[:2], obj.yaw_deg, CUBE_MM, s.max_open_mm)
            got = self._first_plan(
                arm_id, s, obj, grasps, dests, world.slots, top, [], None, others
            )
            if got is not None:
                reasons.append(f"{arm_id} → {got.dest.id}: 칸 가까이 손이 있음 (비키면 됨)")
                return None, {"code": "ARM_CONFLICT", "reasons": reasons}
        why: dict = {"code": code, "reasons": reasons}
        if code == "OUT_OF_REACH":
            # 사람이 할 일을 가르는 구조화된 이유 (두뇌가 말로 바꾼다)
            if starts:
                why["start_outside"] = starts
            idle_no_area = self._no_area_arms()
            if idle_no_area and not self._free_arms(world):
                why["no_area_arms"] = idle_no_area
        return None, why

    def recheck(
        self,
        choice: Choice,
        world: WorldState,
        obj: ObjectInfo,
        xy_mm: Sequence[float],
        yaw_deg: float,
    ) -> str:
        """옮길 조각 위치를 다시 잰 뒤 (손목 카메라 맞춤 등) 옆 물체 검사를 다시 한다 (#16).

        문제면 이유, 아니면 "". choose() 는 위 카메라 값(obj)으로 잡는 자리를 골라, 그 값 기준으로
        옆 물체와 CLEAR_XY_MM 떨어지게 한다. 손목 카메라가 손가락을 실제 조각 위치
        (xy_mm · yaw_deg)로 옮기면 그 여유가 사라질 수 있다 (12/09 실제 사진 시험: 닿는 계획
        2 → 12 / 3400). 그래서 맞춘 뒤 내려가기 전에 같은 잡는 칸 · 같은 놓는 점으로
        place_problem 을 다시 본다. 옆 물체는 choose 때와 같은 world 의 값.
        문제면 내려가지 말고 멈춘다 (HOLD) — 다른 잡는 자리로 바꾸는 것은 다시 choose 할 일.

        xy_mm: 다시 잰 조각 중심 (x, y) 만. 높이는 받지 않는다 — 잡는 높이는 choose 때처럼 칸의
        층(obj)으로 정하므로, 높이가 다르게 재졌다면 재검사가 아니라 choose 를 다시 해야 한다.
        """
        if len(xy_mm) != 2:
            raise ValueError("recheck 는 (x, y) 만 받는다 — 높이가 달라졌으면 choose 를 다시")
        others = self._obstacles(world, obj)
        if not others:
            return ""  # 옆 물체가 없으면 choose 도 검사하지 않는다
        if self._taught(choice.dest.id, choice.arm_id) is not None:
            return ""  # 가르친 놓는 자세: 옆 물체 검사 대상이 아님 (_plan 과 같음)
        cells = self._cells(obj)
        if cells is None:
            return "자세 · 방향 모름"
        g = choice.grasp
        xy = (float(xy_mm[0]), float(xy_mm[1]))
        now = replace(obj, pose_mm=(*xy, float(obj.pose_mm[2])), yaw_deg=float(yaw_deg))
        widest = max(choice.setup.max_open_mm, g.width_mm)
        same = [
            h
            for h in grasp.plan_grasps(cells, now.pose_mm[:2], now.yaw_deg, CUBE_MM, widest)
            if h.cells == g.cells and h.axis == g.axis
        ]
        if not same:
            return "다시 잰 자리에서 같은 잡는 자리를 찾지 못함"
        gn = same[0]
        # 놓는 점은 계획 그대로 (choose 때 obj 기준): 조각 중심이 칸 가운데에 오게
        b = _place_spot(obj, g, choice.dest, choice.turn_deg)
        a = motion.Spot(gn.center_mm[0], gn.center_mm[1], gn.yaw_deg)
        try:
            gz, _ = _measured(choice.setup, world.slots, a, float(gn.center_mm[2]), "집는 곳")
        except ValueError as e:
            return str(e)
        corners = grasp.piece_corners(cells, now.pose_mm[:2], now.yaw_deg, CUBE_MM)
        move = (b.x - a.x, b.y - a.y)
        return place_problem(now, cells, corners, gn, gz, move, others, choice.turn_deg)

    def _has_area_arm(self) -> bool:
        return any(
            arm is not None and (s := self.setups.get(a)) is not None and s.area is not None
            for a, arm in self.arms.items()
        )

    def _no_area_arms(self) -> list[str]:
        """연결돼 있지만 확인 범위(setup.area)가 없어 쓰지 않는 팔."""
        return [
            a
            for a, arm in self.arms.items()
            if arm is not None and (self.setups.get(a) is None or self.setups[a].area is None)
        ]

    def _solver(self, arm_id: str, tilt: float, solve: motion.Solver) -> motion.Solver:
        """한 번의 choose 동안 푼 IK 를 기억한다 — 방향 · 칸 후보를 바꿔도 집는 쪽은 같은 계산이고,
        못 푸는 자리가 가장 오래 걸린다."""

        def again(x, y, z, yaw, seed, down):
            key = (arm_id, tilt, x, y, z, yaw, None if seed is None else tuple(seed), down)
            if key not in self._solved:
                self._solved[key] = solve(x, y, z, yaw, seed, down)
            return self._solved[key]

        return again

    def _first_plan(
        self, arm_id, s, obj, grasps, dests, slots, top, reasons, starts=None, others=None
    ) -> Choice | None:
        """칸 · 잡는 법을 좋은 순으로 시도해 처음 풀리는 계획. 없으면 None (이유는 reasons 에).

        수납칸에 놓는 것이면 다음에 집기 쉬운 방향으로 돌려 놓는 계획을 먼저 찾고, 안 되면 돌리지
        않는다 (결정 29). 집게를 세워서 다 안 되면 조금 기울여 처음부터 다시 찾는다 (결정 14).
        """
        sure = self.sees_all is not None and bool(self.sees_all())  # 모르는 물체 쪽으로 안 기울인다
        for dest in dests:
            turns = (*self._turns(arm_id, obj, dest), 0.0)
            for tilt, turn, g in (
                (tilt, turn, g)
                for tilt in (tilts(self.kinematics(arm_id)) if sure else (0.0,))
                for turn in turns
                for g in grasp.lower_first(grasps)
            ):
                try:
                    plan = self._plan(arm_id, s, obj, g, dest, slots, top, others, turn, tilt)
                except motion.StartOutsideArea as e:  # 팔이 범위 밖에서 시작 (다음 후보도 같음)
                    if turn or tilt:
                        continue
                    reasons.append(f"{arm_id} → {dest.id} {g.cells}: {e}")
                    if starts is not None:
                        starts.setdefault(
                            arm_id,
                            {"tip_mm": [round(v, 1) for v in e.tip_mm], "out_mm": list(e.out_mm)},
                        )
                    continue
                except Exception as e:  # IK 못 풂 · 범위 밖 · 관절 읽기 실패 → 다음 후보
                    if not (turn or tilt):  # 돌림 · 기울임이 안 된 까닭은 남기지 않는다
                        reasons.append(f"{arm_id} → {dest.id} {g.cells}: {e}")
                    continue
                notes = list(plan.notes)
                if turn:
                    notes.append(f"놓을 때 {turn:+.0f}° 돌림 (다음에 집기 쉬운 방향)")
                if tilt:
                    notes.append(f"집게를 {tilt:.0f}° 기울여 잡음 (세워서는 안 됨)")
                return Choice(arm_id, dest, g, plan, s, notes, turn, tilt)
        return None

    def _turns(self, arm_id: str, obj: ObjectInfo, dest: Slot) -> list[float]:
        """수납칸에 놓을 때 해 볼 돌리는 각도 (가까운 것부터). 돌릴 까닭이 없으면 빈 목록."""
        if (
            dest.zone != "storage"
            or obj.yaw_deg is None
            or not grasp_config.load().place_turn
            or self._taught(dest.id, arm_id) is not None
            or getattr(self.kinematics(arm_id), "frame", None) is None  # 도는 각도를 못 잼
            # 표는 기본 자세로 누운 조각 것 — 뒤집힘 · 세움은 방향의 뜻이 다르다
            or set(self._cells(obj) or ()) != set(grasp.SHAPES.get(obj.cls, ()))
        ):
            return []
        return place_turns(dest.id, obj.cls, float(obj.yaw_deg))[:TURN_TRIES]

    def _plan(
        self,
        arm_id: str,
        s: ArmSetup,
        obj: ObjectInfo,
        g: grasp.Grasp,
        dest: Slot,
        slots: Mapping[str, Slot],
        top: float = 0.0,
        others: Sequence[motion.Obstacle] | None = None,
        turn: float = 0.0,
        tilt: float = 0.0,
    ):
        """잡는 점 g → 놓는 점 (무게중심이 칸 가운데, 조각을 turn 만큼 돌려). 못 풀면 ValueError.

        tilt: 집게를 이만큼 기울여 잡고 놓는다 (결정 14).

        others (옮기는 조각을 뺀 매트 위 물체) 가 있으면 칸 사이 옮기기에서 부딪힘도 본다 (#16):
        A 에서 연 손가락 · B 에 놓은 조각 · B 에서 연 손가락이 옆 물체와 겹치면 ValueError,
        옮기는 길은 motion.plan_pick_place 가 본다. 전달 칸(가르친 자세)은 지금 기준 그대로.
        """
        gz = float(g.center_mm[2])
        if s.min_grasp_z is not None and gz < s.min_grasp_z:
            raise ValueError(f"잡는 높이 {gz:.1f}mm — 이 팔은 {s.min_grasp_z:.0f}mm 아래 미확인")
        a = motion.Spot(g.center_mm[0], g.center_mm[1], g.yaw_deg)
        taught = self._taught(dest.id, arm_id)
        if taught is not None:
            return self._plan_taught(arm_id, s, obj, g, taught, dest, slots, top, others, tilt)
        b = _place_spot(obj, g, dest, turn)
        for name, p in (("집는 곳", a), ("놓는 곳", b)):
            if not motion.inside(s.area, p.x, p.y):
                hint = ""
                if self.name == "hand_over":
                    hint = f" (가르친 놓는 자세 {dest.id}.{arm_id} 없음)"
                raise ValueError(f"{name} ({p.x:.0f}, {p.y:.0f}) 가 확인한 범위 밖{hint}")
        # 칸별 값이 있는 팔: 집는 점 · 놓는 점 둘 다 확인한 칸 · 방향이어야 한다. 높이는 집는 쪽 값
        # (쥔 조각 바닥이 매트에 닿는 높이는 잡은 높이로 정해진다).
        layer_z = gz
        gz, shift_a = _measured(s, slots, a, layer_z, "집는 곳")
        _, shift_b = _measured(s, slots, b, layer_z, "놓는 곳")
        kin = tilt_kin(self.kinematics(arm_id), tilt)
        solve, axes, tip = kin[:3]
        solve = self._solver(arm_id, tilt, solve)
        frame = kin.frame if isinstance(kin, Kinematics) else None
        clear: dict = {}
        if others:
            cells = self._cells(obj)
            if cells is None or obj.yaw_deg is None:  # choose 가 먼저 확인 (python -O 에서도)
                raise ValueError("자세 · 방향 모름")
            corners = grasp.piece_corners(cells, obj.pose_mm[:2], obj.yaw_deg, CUBE_MM)
            move = (b.x - a.x, b.y - a.y)
            bad = place_problem(obj, cells, corners, g, gz, move, others, turn)
            if bad:
                raise ValueError(bad)
            held_at = shape_at = None
            if frame is not None:
                held_tip = motion.real_tip(tip, s.tip_fix)  # 자세마다 위치별 어긋남 (F2)

                def held_at(q_grasp):  # 집는 자세 → 쥔 조각의 가장 낮은 점 함수
                    return motion.held_low(held_tip, frame, q_grasp, corners)

                def shape_at(q_grasp):  # 집는 자세 → 쥔 조각 칸들 (실제 모양으로 검사)
                    return motion.held_shapes(held_tip, frame, q_grasp, corners)

            clear = {
                "obstacles": others,
                "held_at": held_at,
                "held_reach_mm": motion.reach_of(g.center_mm[:2], corners),
                "fit_above": s.fit_above,
                "held_shape_at": shape_at,
            }
        elif s.fit_above:
            clear = {"obstacles": (), "fit_above": True}
        start = self.arms[arm_id].read_joints()
        if start is None:
            raise ValueError("관절 읽기 실패")
        # 접힌 자세면 앞부분 (그 자리 들기) 뒤 A 위부터 계획한다 — 출발 길은 join_approach 가 본다
        ap = fold_approach(kin, arm_id, start, top, s.area)
        # A 는 시작값 없이 푼다: 지금 팔 자세에 따라 손목 해(고정 손가락 쪽)가 바뀌지 않게.
        # B 는 A 의 해에서 푼다: 옮기는 동안 조각이 180° 돌지 않게 (12/04 팔 2).
        place_z = gz + motion.PLACE_LIFT_MM
        above = max(s.above_mm, place_z + 20.0)  # 2층 칸을 잡으면 기본 위 높이가 모자람 (결정 12)
        ga = motion.aim_grasp(solve, axes, a, s.above_mm, None, shift_a, s.mat_bias, s.tip_fix)

        def make(aim):
            seed = motion.turned_seed(axes, aim.seed, turn) if turn else aim.seed
            gb = motion.aim_grasp(solve, axes, b, s.above_mm, seed, shift_b, s.mat_bias, s.tip_fix)
            if turn and others and frame is not None:
                # 돌리면 보정까지 조각과 함께 돌아 옆 물체 검사 자리가 틀어진다 (팔 2 약 25mm)
                clear["held_at"], clear["held_shape_at"] = motion.held_turning(
                    tip, frame, aim.tip, s.mat_bias, corners, s.tip_fix
                )
            plan = motion.plan_pick_place(
                solve,
                tip,
                start if ap is None else None,
                aim.tip,
                gb.tip,
                s.open_pct,
                s.close_pct,
                gz,
                above,
                s.area,
                place_z=place_z,
                seeds=(aim.seed, gb.seed),
                **clear,
            )
            # B 는 다시 계산하지 않는다 — 옮기는 동안 조각이 180° 돌면 안 된다
            bad = motion.jaw_problem(axes, plan.steps[5].joints, gb)
            if bad and not motion.jaw_problem(axes, plan.steps[1].joints, aim):
                raise ValueError(bad)
            if frame is not None:
                # 손목이 반대쪽으로 풀리면 조각이 180° 어긋나 놓인다. 돌리지 않는 옮기기도 본다 —
                # 팔 2 손목 한계 (-80°, 12/16) 로 같은 쪽 해가 없으면 반대쪽만 남는다 (Codex F1)
                real = motion.turned_by(frame, plan.steps[1].joints, plan.steps[5].joints)
                if abs((real - turn + 180.0) % 360.0 - 180.0) > TURN_TOL_DEG:
                    raise ValueError(f"놓을 때 {turn:.0f}° 가 아니라 {real:.0f}° 돕니다")
            if tilt:
                move = (b.x - a.x, b.y - a.y)
                self._tilt_check(kin, plan, obj, g, gz, move, others, turn, clear.get("held_at"))
            return plan

        plan = motion.plan_grasp(axes, make, ga, a, shift_a, s.mat_bias, s.tip_fix)
        return plan if ap is None else motion.join_approach(tip, plan, ap)

    def _tilt_check(self, kin, plan, obj, g, gz, move, others, turn, held_at) -> None:
        """기울여 집고 놓을 때 손가락 윗부분이 닿거나 조각이 기운 채 매트를 누르면 ValueError."""
        cells = self._cells(obj)
        corners = grasp.piece_corners(cells, obj.pose_mm[:2], obj.yaw_deg, CUBE_MM)
        dn, put = (plan.steps[i].joints[:5] for i in (1, 5))
        near = others or ()
        leans = [motion.lean_of(kin.frame(q)) for q in (dn, put)]
        bad = tilt_problem(obj, cells, corners, g, gz, near, kin.frame(dn)) or place_problem(
            obj, cells, corners, g, gz, move, near, turn, leans
        )
        held = motion.held_low(kin.tip, kin.frame, dn, corners) if held_at is None else held_at(dn)
        low = float(held(put)[2])
        if not bad and low < 0:
            bad = f"놓는 곳: 쥔 조각이 기울어 매트 아래 {-low:.0f}mm 로 내려갑니다"
        if bad:
            raise ValueError(f"{bad} (집게 기울임)")

    def _plan_taught(
        self,
        arm_id: str,
        s: ArmSetup,
        obj: ObjectInfo,
        g: grasp.Grasp,
        taught: motion.TaughtPlace,
        dest: Slot,
        slots: Mapping[str, Slot],
        top: float = 0.0,
        others: Sequence[motion.Obstacle] | None = None,
        tilt: float = 0.0,
    ):
        """A 에서 수직으로 (tilt 면 기울여) 집고, 손으로 가르친 자세로 놓는다 (전달 칸). 못 풀면
        ValueError."""
        a = motion.Spot(g.center_mm[0], g.center_mm[1], g.yaw_deg)
        gz = float(g.center_mm[2])
        if not motion.inside(s.area, a.x, a.y):
            raise ValueError(f"집는 곳 ({a.x:.0f}, {a.y:.0f}) 가 확인한 범위 밖")
        gz, shift = _measured(s, slots, a, gz, "집는 곳")
        solve, axes, tip, limits, frame = tilt_kin(self.kinematics(arm_id), tilt)[:5]
        if frame is None:
            raise ValueError("집게 축 계산 (Kinematics.frame) 이 없어 쥔 조각 높이를 못 봅니다")
        start = self.arms[arm_id].read_joints()
        if start is None:
            raise ValueError("관절 읽기 실패")
        ap = fold_approach(self.kinematics(arm_id), arm_id, start, top, s.area)  # 결정 4
        ga = motion.aim_grasp(solve, axes, a, s.above_mm, None, shift, s.mat_bias, s.tip_fix)
        cells = self._cells(obj)
        assert cells is not None and obj.yaw_deg is not None  # choose 가 먼저 확인
        corners = grasp.piece_corners(cells, obj.pose_mm[:2], obj.yaw_deg, CUBE_MM)
        bad = spot_problem(obj, cells, corners, g, gz, only_unknown(others))
        if bad:
            raise ValueError(bad)

        held_tip = motion.real_tip(tip, s.tip_fix)  # 자세마다 위치별 어긋남 (Codex 12/14 F2)

        def held_at(q_grasp):  # 집는 자세가 정해지면 → 쥔 조각의 가장 낮은 점 함수
            return motion.held_low(held_tip, frame, q_grasp, corners)

        mid = np.mean(np.asarray(corners, float), axis=0)  # 조각 가운데 (칸 꼭짓점 평균)
        less_ok = lift_less_ok(self.sees_all is not None and bool(self.sees_all()), obj.slot_id)

        def center_at(q_grasp):  # → 쥔 조각 가운데 함수
            pts = motion.held_points(held_tip, frame, q_grasp, [mid])
            return lambda q: pts(q)[0]

        def make(aim):
            return motion.plan_pick_taught(
                solve,
                tip,
                start if ap is None else None,
                aim.tip,
                taught,
                place_box(dest),
                s.open_pct,
                s.close_pct,
                gz,
                s.above_mm,
                s.area,
                limits,
                held_at,
                top,
                center_at,
                RELEASE_ROLLS,
                a_seed=aim.seed,
                park=s.park_mm,
                park_roll=s.park_roll,
                lower_lifts=motion.LOWER_LIFTS_MM if less_ok else (),  # 결정 13
                obstacles=others,
                shape_at=lambda q: motion.held_shapes(
                    held_tip, frame, q, corners, motion.HELD_GAP_MM
                ),
            )

        plan = motion.plan_grasp(axes, make, ga, a, shift, s.mat_bias, s.tip_fix)
        if tilt:
            dn = next(st.joints[:5] for st in plan.steps if st.name == "A 로 내려감")
            bad = tilt_problem(obj, cells, corners, g, gz, others or (), frame(dn))
            if bad:
                raise ValueError(f"{bad} (집게 기울임)")
        return plan if ap is None else motion.join_approach(tip, plan, ap)

    # ---------- 도우미 ----------
    def _taught(self, slot_id: str, arm_id: str) -> motion.TaughtPlace | None:
        """그 칸에 그 팔로 놓는 가르친 자세 (hand_over 만)."""
        return None

    def _obstacles(self, world: WorldState, obj: ObjectInfo) -> list[motion.Obstacle]:
        """옮기는 조각을 뺀 매트 위 물체 → 칸마다 장애물 (#16).

        자세 · 방향을 알면 그 칸 그대로. 모르면 (posture 가 None · 방향 없음 · 소마가 아님)
        어느 방향으로 놓여도 덮도록 넉넉한 네모 (unknown_box) — 덜 정확하지만 덜 위험하다.
        """
        out: list[motion.Obstacle] = []
        for o in [*world.objects, *unknown_things(world.slots, world.objects)]:
            if o.id == obj.id:
                continue
            cells = self._cells(o)
            if cells is not None and o.yaw_deg is not None:
                corners = grasp.piece_corners(cells, o.pose_mm[:2], o.yaw_deg, CUBE_MM)
                out.extend(motion.piece_obstacles(corners, o.id))
            else:
                out.append(unknown_box(o))
        return out

    def _cells(self, obj: ObjectInfo) -> Sequence[Cell] | None:
        """posture 가 준 칸. 물건 높이가 그 자세와 안 맞으면 (다른 조각 위에 얹힘 등) None.

        잡는 높이는 칸의 층으로 정하므로 (바닥 = 12.5mm), 높이가 다르면 엉뚱한 높이로 내려간다.
        """
        cells = self.posture(obj)
        return cells if cells is not None and _height_ok(obj, cells) else None

    def _already_done(self, step: PlanStep, world: WorldState, obj: ObjectInfo) -> Slot | None:
        return None

    def _reachable_dest(
        self, step: PlanStep, world: WorldState, arm_id: str, hands: bool = True
    ) -> bool:
        """그 팔이 갈 수 있는 놓을 칸이 하나라도 있나 (IK 전 빠른 검사).

        확인 범위 안에 가운데가 있거나, 그 칸에 가르친 놓는 자세가 있으면 갈 수 있다고 본다.
        """
        dests = self._dests(step, world, arm_id, hands)
        area = self.setups[arm_id].area
        return isinstance(dests, list) and any(
            motion.inside(area, s.center_mm[0], s.center_mm[1])
            or self._taught(s.id, arm_id) is not None
            for s in dests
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
            if dest.id in unknown_slots(after.slots, {x.id for x in after.objects}):
                # 놓은 칸에 무엇이 있는데 그 조각인지 모른다 — 안 놓였다고 말하지 않는다
                obs.update(verified=False, dest_unknown=True)
                if self.allow_unverified:
                    return self._result("SUCCESS", None, obs, t0)
                return self._result("HOLD", "STATE_INVALID", obs, t0)
            return self._result("FAILED", "PLACE_MISMATCH", {**obs, "verified": True}, t0)
        obs.update(verified=True, seen_at=list(o.pose_mm))
        if in_slot(o, dest, after.slots):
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

    def _dests(
        self, step: PlanStep, world: WorldState, arm_id: str, hands: bool = True
    ) -> list[Slot] | str:
        return [world.slots[step.slot_id or ""]]

    def _already_done(self, step: PlanStep, world: WorldState, obj: ObjectInfo) -> Slot | None:
        """이미 그 칸 안에 있으면 움직이지 않는다 (같은 요청을 다시 받았을 때)."""
        slot = world.slots[step.slot_id or ""]
        return slot if in_slot(obj, slot, world.slots) else None


class HandOverSkill(_MoveSkill):
    """물건을 빈 전달 칸에 놓는다, 그 팔에 가까운 칸부터 (손 위 건네기는 아직 없음, #38).

    handover_poses: 칸 id → 팔 id → 가르친 놓는 자세. None 이면 config/handover_poses.yaml.
    """

    name = "hand_over"

    def __init__(self, *args, handover_poses: Taught | None = None, **kw):
        super().__init__(*args, **kw)
        self.handover_poses = load_handover_poses() if handover_poses is None else handover_poses

    def _taught(self, slot_id: str, arm_id: str) -> motion.TaughtPlace | None:
        return (self.handover_poses.get(slot_id) or {}).get(arm_id)

    def _step_problem(self, step: PlanStep, world: WorldState) -> str | None:
        if not any(s.zone == "handover" for s in world.slots.values()):
            return "STATE_INVALID"
        if not self._free_slots(step, world):
            return "SLOT_OCCUPIED"  # 전달 칸이 모두 참 — 팔 범위 문제(OUT_OF_REACH)가 아니다 (A6)
        return None

    def _dests(
        self, step: PlanStep, world: WorldState, arm_id: str, hands: bool = True
    ) -> list[Slot] | str:
        free = self._free_slots(step, world)
        if not free:
            return "SLOT_OCCUPIED"
        clear = [s for s in free if not (hands and self._hand_near(world, s))]
        if not clear:
            return "ARM_CONFLICT"
        pan = _pan_xy(arm_id)
        return sorted(clear, key=lambda s: _dist(pan, s.center_mm))

    @staticmethod
    def _free_slots(step: PlanStep, world: WorldState) -> list[Slot]:
        return [
            s
            for s in world.slots.values()
            if s.zone == "handover" and s.occupied_by in (None, step.object_id)
        ]

    @staticmethod
    def _hand_near(world: WorldState, slot: Slot) -> bool:
        """그 전달 칸 가운데에서 hand_clear_mm 안에 손이 보이나 (구역 상관없이).

        시작 전 확인만 한다. 움직이는 도중 들어오는 손은 [R6-hand] 보류 (danger · 비상 정지).
        """
        clear = grasp_config.load().hand_clear_mm
        return any(_dist(h.pose_mm, slot.center_mm) < clear for h in (world.hands or []))
