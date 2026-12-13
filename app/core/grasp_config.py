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

    def __post_init__(self) -> None:
        if self.ik not in IK_KINDS:
            raise ValueError(f"grasp.yaml ik: {self.ik!r} — {' | '.join(IK_KINDS)} 중 하나")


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
