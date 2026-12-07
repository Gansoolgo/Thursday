"""손 좌표 → 구역 (D-20, 12/07 · interfaces.md "손이 보일 때").

사람 구역 · 건넴 띠 · 로봇 구역은 `config/zones.yaml` 의 건넴 띠 사각형으로 가른다.
- 띠 아래(y < y_min) = "human", 띠 위(y > y_max) = "robot", 띠 안 = "handover_band".
- 띠 높이(y)인데 x 가 띠 밖이면 "robot" 으로 본다 (모르면 가까운 팔을 멈추는 쪽이 안전).
- 손 좌표 하나만 보는 순수 함수다. 카메라 · 로봇에 닿지 않는다 (mock 없이 시험).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

ZONES = Path(__file__).resolve().parents[2] / "config" / "zones.yaml"

HUMAN = "human"
BAND = "handover_band"
ROBOT = "robot"


@dataclass(frozen=True)
class HandoverBand:
    """건넴 띠 사각형 (mm, 매트 눈금)."""

    x_min: float
    x_max: float
    y_min: float
    y_max: float

    def __post_init__(self) -> None:
        if not (self.x_min < self.x_max and self.y_min < self.y_max):
            raise ValueError(f"건넴 띠 범위가 거꾸로다: {self}")


def load_band(path: Path = ZONES) -> HandoverBand:
    """`config/zones.yaml` 의 handover_band 를 읽는다. 값이 빠졌으면 KeyError."""
    import yaml

    cfg = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    b = cfg["handover_band"]
    return HandoverBand(*(float(b[k]) for k in ("x_min", "x_max", "y_min", "y_max")))


def classify_hand_zone(pose_mm: tuple[float, float, float], band: HandoverBand) -> str:
    """손 중심(table 좌표 mm)이 있는 구역: "human" | "handover_band" | "robot"."""
    x, y = pose_mm[0], pose_mm[1]
    if y < band.y_min:
        return HUMAN
    if y <= band.y_max and band.x_min <= x <= band.x_max:
        return BAND
    return ROBOT
