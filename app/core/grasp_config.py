"""집기 규칙 설정 (config/grasp.yaml) 읽기. 파일 · 값이 없으면 기본값, 모르는 값이면 오류."""

from __future__ import annotations

from dataclasses import dataclass, fields
from functools import lru_cache
from pathlib import Path

import yaml

PATH = Path(__file__).resolve().parents[2] / "config" / "grasp.yaml"
IK_KINDS = ("analytic", "numeric")
# 칸 · 조각마다 다음에 집을 수 있는 방향 표 (spikes/place_yaw_table.py 가 만든다)
YAW_PATH = PATH.with_name("place_yaw.yaml")
YAW_STEP_DEG = 15


@dataclass(frozen=True)
class GraspConfig:
    ik: str = "analytic"  # 관절 계산 방법 (IK_KINDS)
    slot_margin_mm: float = 15.0  # 수납칸 경계에서 이만큼 밖까지 그 칸 조각 (결정 5-a). 0 = 예전
    wrist_again: bool = True  # 손목이 반대쪽으로 풀리면 그쪽 기준으로 다시 계산 (결정 15)
    pick_loose: bool = True  # 조립 중 칸 밖 (로봇 쪽) 조각도 집기 (결정 5-b)
    retry_other: bool = True  # 빗나가면 새 사진 · 다른 잡는 법으로 다시 (결정 17)
    resume_auto: bool = True  # 손 정지가 풀리면 묻지 않고 이어 감 (결정 3-2)
    back_any_slot: bool = True  # 집은 칸이 찼으면 가까운 빈 수납칸에 되돌림 (A3)
    stop_one_arm: bool = True  # 부하 · 온도 정지는 그 팔만 (결정 19)
    # 소프트웨어 정지 없이 이어 감 (12/16 사용자: 정지는 Pico 가 맡음).
    # 손 정지 · 손 감지 멈춤 정지를 끄고, 모두 정지 대신 그 팔만 잠깐 세웠다 풀어 대기 자리로.
    # 못 집은 조각은 뒤로 미룬다
    keep_going: bool = False
    # 건넬 때 처음 본 손바닥 자리에 고정해 놓는다 (12/17 사용자: 받는 손은 움직이지 않음). 가는 중 ·
    # 놓기 전 손바닥 · 그리퍼 도착 확인을 하지 않는다 — 팔이 위 카메라에서 손을 가려 자꾸 섰다
    palm_fixed: bool = False
    # 못 집으면 (빈 집게로 놓침) 접힌 자세로 갔다가 위 카메라로 자리를 다시 보고 집기 (12/17 사용자)
    fold_after_miss: bool = False
    taken_after_s: float = 5.0  # 놓은 조각을 못 본 채 칸이 비면 이 뒤 가져간 것 (결정 23). 0 = 끔
    hand_clear_mm: float = 60.0  # 전달 칸 가운데에서 손이 이 안이면 기다림 (결정 24)
    ask_same: bool = True  # 조립 중 같은 조각이 둘로 보이면 어느 것인지 묻기 (결정 7)
    handover_margin_mm: float = 25.0  # 전달 칸 놓기 · 카메라 판정 여유 (결정 25). 0 = 칸 안만
    tilt_max_deg: float = 10.0  # 수직으로 못 잡으면 이만큼까지 기울여 잡기 (결정 14). 0 = 끔
    trust_flat: bool = True  # 조각이 기본 자세라고 믿기 · 방향을 모르면 사진 더 보기 (결정 10)
    place_turn: bool = True  # 수납칸에 놓을 때 다음에 집기 쉬운 방향으로 돌림 (결정 29)
    # 이 칸 조각은 옆을 다 봤다고 (sees_all) 못 해도 50 → 40 → 30mm 덜 들기를 해 본다 (결정 13 넓힘,
    # 12/15). 받침 앞 칸은 50mm 를 다 들면 관절 범위 밖이라 거의 못 집었다. () = 예전 (다 봤을 때만)
    lower_lift_slots: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.ik not in IK_KINDS:
            raise ValueError(f"grasp.yaml ik: {self.ik!r} — {' | '.join(IK_KINDS)} 중 하나")
        slots = self.lower_lift_slots
        if isinstance(slots, list):
            object.__setattr__(self, "lower_lift_slots", slots := tuple(slots))
        if not isinstance(slots, tuple) or not all(isinstance(s, str) and s for s in slots):
            raise ValueError(
                f"grasp.yaml lower_lift_slots: {slots!r} — 칸 이름 목록 (예: [S5, S6])"
            )
        m = self.slot_margin_mm
        if isinstance(m, bool) or not isinstance(m, int | float) or not 0 <= m <= 15:
            raise ValueError(f"grasp.yaml slot_margin_mm: {m!r} — 0 ~ 15")
        for name, lo, hi in (
            ("taken_after_s", 0, 60),
            ("hand_clear_mm", 60, 100),
            ("handover_margin_mm", 0, 25),
            ("tilt_max_deg", 0, 10),
        ):
            v = getattr(self, name)
            if isinstance(v, bool) or not isinstance(v, int | float) or not lo <= v <= hi:
                raise ValueError(f"grasp.yaml {name}: {v!r} — {lo} ~ {hi}")
        for name in (
            "wrist_again",
            "pick_loose",
            "retry_other",
            "resume_auto",
            "back_any_slot",
            "stop_one_arm",
            "keep_going",
            "palm_fixed",
            "fold_after_miss",
            "ask_same",
            "trust_flat",
            "place_turn",
        ):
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


def yaws_from_dict(d) -> dict[tuple[str, str], tuple[bool, ...]]:
    """{칸: {조각: "OO.."}} → (칸, 조각) → 방향마다 다시 집을 수 있나. 모양이 다르면 ValueError."""
    n, out = 360 // YAW_STEP_DEG, {}
    for slot, rows in (d or {}).items():
        for piece, row in (rows or {}).items():
            if not isinstance(row, str) or len(row) != n or set(row) - {"O", "."}:
                raise ValueError(f"place_yaw.yaml {slot} {piece}: O 와 . 으로 {n}글자여야 한다")
            out[str(slot), str(piece)] = tuple(c == "O" for c in row)
    return out


@lru_cache(maxsize=1)
def place_yaws() -> dict[tuple[str, str], tuple[bool, ...]]:
    """다음에 집을 수 있는 방향 표. 파일이 없으면 빈 표 (돌리지 않고 놓는다)."""
    if not YAW_PATH.exists():
        return {}
    return yaws_from_dict(yaml.safe_load(YAW_PATH.read_text(encoding="utf-8")))
