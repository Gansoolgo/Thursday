"""집기 규칙 설정 (config/grasp.yaml) 읽기. 파일 · 값이 없으면 기본값, 모르는 값이면 오류."""

from __future__ import annotations

from dataclasses import dataclass, fields
from functools import lru_cache
from pathlib import Path

import yaml

PATH = Path(__file__).resolve().parents[2] / "config" / "grasp.yaml"
IK_KINDS = ("analytic", "numeric")


@dataclass(frozen=True)
class GraspConfig:
    ik: str = "analytic"  # 관절 계산 방법 (IK_KINDS)
    slot_margin_mm: float = 15.0  # 수납칸 경계에서 이만큼 밖까지 그 칸 조각 (결정 5-a). 0 = 예전
    wrist_again: bool = True  # 손목이 반대쪽으로 풀리면 그쪽 기준으로 다시 계산 (결정 15)
    pick_loose: bool = True  # 조립 중 칸 밖 (로봇 쪽) 조각도 집기 (결정 5-b)
    retry_other: bool = True  # 빗나가면 새 사진 · 다른 잡는 법으로 다시 (결정 17)

    def __post_init__(self) -> None:
        if self.ik not in IK_KINDS:
            raise ValueError(f"grasp.yaml ik: {self.ik!r} — {' | '.join(IK_KINDS)} 중 하나")
        m = self.slot_margin_mm
        if isinstance(m, bool) or not isinstance(m, int | float) or not 0 <= m <= 15:
            raise ValueError(f"grasp.yaml slot_margin_mm: {m!r} — 0 ~ 15")
        for name in ("wrist_again", "pick_loose", "retry_other"):
            if not isinstance(getattr(self, name), bool):
                raise ValueError(f"grasp.yaml {name}: {getattr(self, name)!r} — true | false")


def from_dict(d) -> GraspConfig:
    d = {} if d is None else d
    if not isinstance(d, dict):
        raise ValueError("grasp.yaml: 이름: 값 꼴이어야 한다")
    unknown = set(d) - {f.name for f in fields(GraspConfig)}
    if unknown:
        raise ValueError(f"grasp.yaml: 모르는 이름 {sorted(unknown)}")
    return GraspConfig(**d)


@lru_cache(maxsize=1)
def load() -> GraspConfig:
    """앱이 켜져 있는 동안 처음 읽은 값 그대로 (바꾸면 다시 켠다)."""
    if not PATH.exists():
        return GraspConfig()
    return from_dict(yaml.safe_load(PATH.read_text(encoding="utf-8")))
