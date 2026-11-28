"""interfaces.md 1장(World State)·4장(GateDecision)의 dataclass 초안 복사본.

공통 파일 `app/core/types.py`가 아직 없어서, GenAI 준비 실험용으로 여기에만 둔다.
이름·필드는 interfaces.md와 똑같이 맞췄다. `app/core/types.py`가 생기면 이 파일은 지우고 그쪽을 쓴다.
Plan은 interfaces.md 3장이 JSON 스키마만 정하고 있어서 dict 그대로 쓴다 (dataclass는 공통 타입 담당과 확정).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class ObjectInfo:
    id: str               # 인스턴스 ID, 예: "soma_t_0"
    cls: str              # 물건 종류 = objects.yaml의 키, 예: "soma_t"
    confidence: float     # 0.0~1.0 인식 신뢰도
    pose_mm: tuple[float, float, float]  # table 좌표 (x, y, z) 물건 중심
    yaw_deg: float | None  # 놓인 방향, 모르면 None
    slot_id: str | None   # 들어 있는 칸, 칸 밖이면 None


@dataclass
class Slot:
    id: str
    zone: str             # "storage" | "work" | "assembly" | "handover" (+ 실험용 "return")
    center_mm: tuple[float, float, float] | None  # 보정(#5) 전이라 None 허용 (초안)
    occupied_by: str | None


@dataclass
class RobotState:
    state: str            # "IDLE" | "MOVING" | "HOLD" | "ESTOP" | "DISCONNECTED"
    calibrated: bool
    holding: str | None


@dataclass
class SafetyState:
    estop: bool
    human_in_zone: bool


@dataclass
class WorldState:
    scene_id: str
    timestamp: float
    objects: list[ObjectInfo]
    slots: dict[str, Slot]
    robot: RobotState
    safety: SafetyState
    valid: bool


@dataclass
class GateDecision:
    verdict: str              # "OK" | "ASK" | "REJECT"
    reason_code: str | None   # interfaces.md 8장 실패 코드
    message: str              # 사용자에게 보여 줄 한국어 문장
    checked_plan: dict | None = field(default=None)  # OK일 때 실행할 계획 (Gate가 바꾸지 않음)


def world_from_dict(d: dict) -> WorldState:
    """interfaces.md 1장 JSON 예시 모양 → WorldState."""
    def tup(v):
        return None if v is None else tuple(float(x) for x in v)
    return WorldState(
        scene_id=d["scene_id"], timestamp=float(d["timestamp"]),
        objects=[ObjectInfo(id=o["id"], cls=o["cls"], confidence=float(o["confidence"]),
                            pose_mm=tup(o["pose_mm"]), yaw_deg=o.get("yaw_deg"), slot_id=o.get("slot_id"))
                 for o in d["objects"]],
        slots={k: Slot(id=s["id"], zone=s["zone"], center_mm=tup(s.get("center_mm")),
                       occupied_by=s.get("occupied_by")) for k, s in d["slots"].items()},
        robot=RobotState(**d["robot"]), safety=SafetyState(**d["safety"]), valid=bool(d["valid"]),
    )


def load_world(path: str | Path) -> WorldState:
    return world_from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
