"""모듈 사이에 주고받는 공통 타입 — 규격: docs/interfaces.md (Issue #8).

- 단위 mm, 각도 deg, 좌표계 `table`, 시간은 time.time() 초 (interfaces 0장).
- 필드 이름은 문서와 똑같이 둔다. 바꾸려면 문서와 이 파일을 같은 PR에서 고친다.
- 데이터 타입은 `to_dict()` / `from_dict()` 로 JSON 과 서로 바꾼다.
  `from_dict()` 는 빠진 칸 · 모르는 칸 · 틀린 형식을 바로 에러로 알린다 (ValueError · TypeError).
  값의 뜻(없는 물건, 찬 칸 등)은 검사하지 않는다 → Safety Gate (4장).

이 파일은 공통 파일이다. 바꾸기 전에 Discord에 알리고 리뷰 1명을 받는다.
"""

from __future__ import annotations

import dataclasses
import types
import typing
from dataclasses import dataclass
from typing import Any, Protocol, Self, runtime_checkable

# 일하는 팔(팔로워) 2대의 키 = config/devices.yaml 의 id (interfaces 0장)
ARM_IDS = ("follower_1", "follower_2")

# 실패 코드 (interfaces 8장)
FAILURE_CODES = frozenset(
    {
        "ESTOP",
        "STATE_INVALID",
        "PLAN_SCHEMA",
        "UNKNOWN_SKILL",
        "OBJECT_NOT_FOUND",
        "AMBIGUOUS",
        "SLOT_OCCUPIED",
        "OUT_OF_REACH",
        "ARM_CONFLICT",
        "GRASP_FAILED",
        "PLACE_MISMATCH",
        "TIMEOUT",
        "BUDGET_EXCEEDED",
    }
)

Point = tuple[float, float, float]


# ---------------- dict(JSON) 변환 ----------------
def _plain(value: Any) -> Any:
    """dataclass · tuple 을 JSON 에 넣을 수 있는 dict · list 로."""
    if dataclasses.is_dataclass(value):
        return {f.name: _plain(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def _convert(value: Any, hint: Any, where: str) -> Any:
    """JSON 값을 타입 표시(hint)에 맞게 바꾼다."""
    if hint is Any:
        return value
    origin, args = typing.get_origin(hint), typing.get_args(hint)
    if origin in (types.UnionType, typing.Union):  # X | None
        if value is None:
            if type(None) in args:
                return None
        else:
            return _convert(value, next(a for a in args if a is not type(None)), where)
    elif dataclasses.is_dataclass(hint):
        return hint.from_dict(value)
    elif origin is list:
        if isinstance(value, list):
            return [_convert(v, args[0], f"{where}[{i}]") for i, v in enumerate(value)]
    elif origin is tuple:
        if isinstance(value, (list, tuple)) and len(value) == len(args):
            return tuple(
                _convert(v, a, f"{where}[{i}]")
                for i, (v, a) in enumerate(zip(value, args, strict=True))
            )
    elif origin is dict:
        if isinstance(value, dict):
            return {
                _convert(k, args[0], where): _convert(v, args[1], f"{where}.{k}")
                for k, v in value.items()
            }
    elif hint is float:
        # JSON 의 220 은 int 로 읽힌다 → float 로 받는다. bool 은 숫자로 보지 않는다.
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    elif hint is int:
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    elif isinstance(value, origin or hint):
        return value
    raise TypeError(f"{where}: {hint} 자리에 {value!r}")


class Data:
    """dict ↔ dataclass 변환을 붙여 주는 부모."""

    def to_dict(self) -> dict:
        return _plain(self)

    @classmethod
    def from_dict(cls, data: dict) -> Self:
        if not isinstance(data, dict):
            raise TypeError(f"{cls.__name__}: dict 가 아님: {data!r}")
        names = [f.name for f in dataclasses.fields(cls)]
        none = dataclasses.MISSING  # 기본값이 있는 칸은 없어도 된다
        need = [f.name for f in dataclasses.fields(cls) if f.default is f.default_factory is none]
        missing = [n for n in need if n not in data]
        unknown = [k for k in data if k not in names]
        if missing or unknown:
            raise ValueError(f"{cls.__name__}: 빠진 칸 {missing} · 모르는 칸 {unknown}")
        hints = typing.get_type_hints(cls)
        return cls(
            **{n: _convert(data[n], hints[n], f"{cls.__name__}.{n}") for n in names if n in data}
        )


# ---------------- 1장 World State ----------------
@dataclass
class ObjectInfo(Data):
    id: str  # 인스턴스 ID, 예: "block_blue_0"
    cls: str  # 물건 종류 = objects.yaml 의 키
    confidence: float  # 0.0~1.0
    pose_mm: Point  # table 좌표 물건 중심
    yaw_deg: float | None  # 놓인 방향, 모르면 None
    slot_id: str | None  # 들어 있는 칸, 칸 밖이면 None


@dataclass
class Slot(Data):
    id: str
    zone: str  # "storage" | "work" | "assembly" | "handover"
    center_mm: Point
    size_mm: tuple[float, float]  # (x 길이, y 길이)
    occupied_by: str | None  # ObjectInfo.id


@dataclass
class RobotState(Data):
    state: str  # "IDLE" | "MOVING" | "HOLD" | "ESTOP" | "DISCONNECTED"
    calibrated: bool
    holding: str | None  # 그리퍼에 쥔 ObjectInfo.id


@dataclass
class HandInfo(Data):
    pose_mm: Point  # table 좌표 손 중심
    still: bool  # 멈춘 손인가
    zone: str  # "human" | "handover_band" | "robot"


@dataclass
class SafetyState(Data):
    estop: bool
    human_in_zone: bool  # 참고용. 이 값만으로 안전을 판단하지 않음


@dataclass
class WorldState(Data):
    scene_id: str
    timestamp: float
    objects: list[ObjectInfo]
    slots: dict[str, Slot]
    robots: dict[str, RobotState]  # 키 = ARM_IDS
    hands: list[HandInfo]  # 보이는 손. 없으면 빈 목록
    safety: SafetyState
    valid: bool  # 카메라 · 보정이 정상이라 믿을 수 있는 상태인지
    # valid=False 여도 그 팔 쪽은 믿을 수 있는 팔. None = 이 값을 안 냄 (valid 만 본다), [] = 없음
    trusted_arms: list[str] | None = None
    unsettled_slots: list[str] = dataclasses.field(default_factory=list)  # 상태가 바뀌는 중인 칸


# ---------------- 3장 Plan ----------------
@dataclass
class PlanStep(Data):
    skill: str
    object_id: str | None
    slot_id: str | None


@dataclass
class Plan(Data):
    decision: str  # "execute" | "ask" | "reject"
    goal: str
    task_id: str | None
    steps: list[PlanStep]
    question: str | None
    reason: str | None


# ---------------- 4장 Gate ----------------
@dataclass
class GateDecision(Data):
    verdict: str  # "OK" | "ASK" | "REJECT"
    reason_code: str | None  # FAILURE_CODES
    message: str  # 사용자에게 보여 줄 한국어 문장
    checked_plan: Plan | None  # OK 일 때 실행할 계획


# ---------------- 5장 Skill · 진행 상태 · 로봇 ----------------
@dataclass
class SkillResult(Data):
    status: str  # "SUCCESS" | "FAILED" | "UNAVAILABLE" | "HOLD"
    failure_code: str | None
    observations: dict  # 예: {"placed_on": "H", "arm": "follower_1"}
    started_at: float
    finished_at: float


@dataclass
class TaskProgress(Data):
    task_id: str | None
    current_step: int | None
    done_steps: list[int]
    in_use: list[str]  # 사람이 쓰는 중인 ObjectInfo.id
    mode: str  # "confirm" | "auto"


class Skill(Protocol):
    name: str

    def check_precondition(self, step: PlanStep, world: WorldState) -> str | None:
        """실행 가능하면 None, 아니면 실패 코드."""
        ...

    def execute(self, step: PlanStep, world: WorldState) -> SkillResult: ...


@runtime_checkable
class RobotArm(Protocol):
    """팔 하나. 구현은 app/hw/ 에 두고 같은 모양의 mock 을 함께 둔다."""

    def move_to(self, pose_mm: Point, yaw_deg: float = 0.0, speed: float = 0.3) -> bool:
        """speed: 0~1 비율."""
        ...

    def grip(self, close: bool) -> bool: ...

    def home(self) -> bool: ...

    def stop(self) -> None:
        """즉시 정지, 항상 동작해야 한다."""
        ...

    def state(self) -> RobotState: ...


# ---------------- 6장 배치 최적화 ----------------
@dataclass
class LayoutRequest(Data):
    objects: list[ObjectInfo]  # 정리할 물건
    free_slots: list[Slot]  # 쓸 수 있는 보관 칸
    usage_stats: dict[str, float]  # cls → 점수
    next_task_id: str | None
    alpha: float  # 사용 기록 가중치
    beta: float  # 공간 효율 가중치


@dataclass
class LayoutResult(Data):
    assignment: dict[str, str]  # ObjectInfo.id → Slot.id
    cost_before: float
    cost_after: float
    method: str  # "fixed_home" | "usage_only" | "space_only" | "fusion"


# ---------------- 7장 음성 입력 ----------------
@dataclass
class Utterance(Data):
    text: str
    source: str  # "voice" | "text"
    stt_confidence: float | None  # 텍스트면 None
    started_at: float
    finished_at: float
