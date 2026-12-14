"""손 구역 나누기 — 매트 좌표(mm) 손 위치 → "human" | "handover_band" | "robot", 가까운 팔.

interfaces.md 1장 `HandInfo.zone` 값을 정하는 곳 (D-18 · D-20).
구역 값은 config/zones.yaml 에서 읽는다 (D-17).
D-20 (12/07 회의): 건넴 띠 x 0~600 · y 160~230. 사람 구역 y < 160, 로봇 구역 y > 230.
"가까운 팔"은 받침 회전축까지 거리가 가장 짧은 팔이다 (거리 기준 숫자는 없다).

헷갈리면 로봇 구역으로 본다 (멈추는 쪽이 안전):
- 숫자가 아닌 위치(NaN · 무한)는 로봇 구역.
- 띠 가로 밖이면서 y 가 띠 이상인 손은 로봇 구역 (가로 밖에는 건넴 띠가 없다).
- 사람 구역은 y 만으로 정한다. 사용자 쪽에 있으면 가로 밖이어도 사람 구역이다.

이 파일은 계산만 한다. 구역마다 팔이 어떻게 반응할지는 두뇌가 정한다 (interfaces.md 5장).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ZONES_PATH = ROOT / "config" / "zones.yaml"

HUMAN, BAND, ROBOT = "human", "handover_band", "robot"
SAFE_ZONES = (HUMAN, BAND)  # 팔이 움직이는 중이어도 멈추지 않는 구역 (12/07: 띠 손은 건네기 신호용)

# interfaces.md 의 config/zones.yaml 키. red_line · shared 는 아직 정하지 않아 읽지 않는다.
_KEYS = {"handover_band", "red_line", "shared"}
_BAND_KEYS = ("x_min", "x_max", "y_min", "y_max")


@dataclass(frozen=True)
class Zones:
    band_x_mm: tuple[float, float]  # 건넴 띠 x (작은 값, 큰 값), 양 끝 포함
    band_y_mm: tuple[float, float]  # 건넴 띠 y (작은 값, 큰 값), 양 끝 포함


def _num(v, name: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError(f"{name} 는 숫자여야 합니다: {v!r}")
    return float(v)


def from_dict(data) -> Zones:
    """dict(config/zones.yaml 내용) → Zones. 빠진 값 · 모르는 키 · 틀린 값은 ValueError."""
    if not isinstance(data, dict):
        raise ValueError("구역 설정 맨 위는 묶음(키: 값)이어야 합니다")
    unknown = set(data) - _KEYS
    if unknown:
        raise ValueError(f"모르는 구역 설정 키: {', '.join(sorted(map(str, unknown)))}")
    band = data.get("handover_band")
    if not isinstance(band, dict):
        raise ValueError("구역 설정에 없는 값: handover_band {x_min, x_max, y_min, y_max}")
    if set(band) != set(_BAND_KEYS):
        raise ValueError(f"handover_band 는 {', '.join(_BAND_KEYS)} 네 값이어야 합니다: {band!r}")
    x0, x1, y0, y1 = (_num(band[k], f"handover_band.{k}") for k in _BAND_KEYS)
    if not (x0 < x1 and y0 < y1):
        raise ValueError(f"handover_band 는 작은 값(min)이 큰 값(max)보다 작아야 합니다: {band!r}")
    return Zones(band_x_mm=(x0, x1), band_y_mm=(y0, y1))


def load(path: str | Path = ZONES_PATH) -> Zones:
    """config/zones.yaml 을 읽는다. 기본값은 두지 않는다 — 파일이 없거나 틀리면 예외.

    (구역 값을 모르는 채로 조용히 켜지면 로봇 구역 손을 놓칠 수 있다. 부르는 쪽이 받아서
    구역 없이 "손이 보이면 다 멈춤"으로 물러난다.)
    """
    import yaml

    return from_dict(yaml.safe_load(Path(path).read_text(encoding="utf-8")))


def _finite(x_mm, y_mm) -> tuple[float, float] | None:
    try:
        x, y = float(x_mm), float(y_mm)
    except (TypeError, ValueError):
        return None
    return (x, y) if math.isfinite(x) and math.isfinite(y) else None


def zone_of(x_mm: float, y_mm: float, zones: Zones) -> str:
    """매트 좌표 손 위치 하나 → "human" | "handover_band" | "robot"."""
    p = _finite(x_mm, y_mm)
    if p is None:
        return ROBOT
    x, y = p
    y_lo, y_hi = zones.band_y_mm
    if y < y_lo:
        return HUMAN
    x_lo, x_hi = zones.band_x_mm
    if not x_lo <= x <= x_hi:
        return ROBOT
    return BAND if y <= y_hi else ROBOT


def side_arm(x_mm: float, split_x_mm: float, left: str, right: str) -> str | None:
    """건넴 띠에서 손이 어느 팔 쪽인가 (D-20: x 300 기준, 왼쪽 팔 1 · 오른쪽 팔 2). 모르면 None.

    기준 x 위의 손은 왼쪽 팔 쪽으로 본다 (늘 같은 답).
    """
    p = _finite(x_mm, 0.0)
    if p is None:
        return None
    return left if p[0] <= split_x_mm else right


class StillTracker:
    """멈춘 손(`HandInfo.still`, interfaces 1장): window_s 동안 tol_mm 이내로만 움직인 손.

    손 감지는 손마다 번호를 주지 않는다. 그래서 지금 손 하나가 멈췄다고 보려면 window_s 를 덮는
    지난 손 감지마다 그 손에서 tol_mm 안에 손이 하나 있어야 한다. 지난 기록이 window_s 를 덮지
    못하면(막 보이기 시작함 · 손 감지가 끊겼다 다시 돎) 멈추지 않은 것으로 본다.
    """

    def __init__(self, window_s: float = 0.5, tol_mm: float = 20.0, gap_s: float = 2.0):
        self.window_s, self.tol_mm, self.gap_s = float(window_s), float(tol_mm), float(gap_s)
        self._hist: list[tuple[float, list[tuple[float, float]]]] = []

    def update(self, t: float, points: list[tuple[float, float] | None]) -> list[bool]:
        """이번 손 감지 (시각, 손마다 매트 x · y, 모르면 None) → 손마다 멈춤 여부."""
        if self._hist and (t < self._hist[-1][0] or t - self._hist[-1][0] > self.gap_s):
            self._hist = []  # 시계가 거꾸로 가거나 손 감지가 오래 끊김 → 처음부터
        pts = [p for p in (_finite(*q) if q is not None else None for q in points) if p]
        old = [(ht, hp) for ht, hp in self._hist if t - ht <= self.window_s + 1e-9]
        # window_s 를 덮으려면 window_s 보다 오래된 기록이 하나는 남아 있어야 한다
        before = [h for h in self._hist if t - h[0] > self.window_s + 1e-9]
        covered = bool(before) or (bool(old) and t - old[0][0] >= self.window_s - 1e-9)
        ref = (before[-1:] if before else []) + old
        out = []
        for q in points:
            p = None if q is None else _finite(*q)
            ok = p is not None and covered
            if ok:
                for _, hp in ref:
                    if not any(math.hypot(p[0] - h[0], p[1] - h[1]) <= self.tol_mm for h in hp):
                        ok = False
                        break
            out.append(ok)
        self._hist = (before[-1:] if before else []) + old + [(t, pts)]
        return out


def nearest_arm(x_mm: float, y_mm: float, arms: Mapping[str, tuple[float, float]]) -> str | None:
    """손에서 가장 가까운 팔 (arms = {팔 id: 받침 회전축 매트 좌표}). 모르면 None.

    거리가 같으면 팔 id 순서로 앞의 팔 (늘 같은 답).
    """
    p = _finite(x_mm, y_mm)
    if p is None or not arms:
        return None
    return min(sorted(arms), key=lambda a: math.hypot(p[0] - arms[a][0], p[1] - arms[a][1]))
