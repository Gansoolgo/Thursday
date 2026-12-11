"""위 카메라 화면에 겹쳐 그릴 도형 목록을 만든다 (작업 2.7, PRD F12 P0).

손 위치 · 작업 구역 경계 · 칸 상태를 "화면 좌표 도형" 으로 바꿀 뿐이다.
그리기는 브라우저(canvas)가 하고, 내보내기(작업 2.10 render.py)는 같은 도형을
OpenCV 로 원본 프레임에 그린다. 이 파일은 카메라 · 모델 · 화면 라이브러리를 부르지 않는다
(numpy · yaml 만). 로봇은 움직이지 않는다.

도형 (JSON 으로 바꿀 수 있는 dict). 모든 좌표는 화면 크기에 대한 0~1 비율이라 크기가 달라도 쓴다.
  {"kind": "zone", "shape": "polygon", "points": [[x, y], ...], "state": "boundary",
   "label": "작업 구역"}
  {"kind": "slot", "shape": "polygon", "id": "S1", "points": [...], "state": STATE, "label": "S1"}
      STATE = "unknown" 칸 상태 모름 · "empty" 빈 칸 · "full" 찬 칸 · "target" 목표 칸
              · "unsure" 확실하지 않음
  {"kind": "hand", "shape": "circle", "center": [x, y], "radius": 0.04, "state": STATE}
      radius 는 화면 너비에 대한 비율.
      STATE = "stop" 작업 구역 안(팔 멈춤) · "safe" 구역 밖 · "unknown" 구역을 모름
  {"kind": "note", "shape": "text", "pos": [x, y], "text": "...", "state": "info" | "warn"}
  {"kind": "cube", "shape": "polygon", "points": [...], "state": "next", "piece": "P",
   "cell": [i, j, k], "label": "P"}
      소마 큐브 다음 조각 칸 윗면. 이 파일이 아니라 app/ui/v2/cube.py next_shapes 가 만든다 (#235).

칸 상태(World State, PR #195)가 없으면 칸은 모두 "unknown" 이고 "칸 상태 모름" 글이 하나 붙는다.
카메라 보정(H)이 없으면 구역 · 칸은 그리지 않고 안내 글만 보낸다 (좌표를 모르면 그리지 않는다).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
SLOTS_SOMA = ROOT / "config" / "slots_soma.yaml"
CAMERA_CALIBRATION = ROOT / "config" / "camera_calibration.yaml"

# 작업 구역 = 매트 격자 전체 (table 좌표 mm, x0 · y0 · x1 · y1).
# 빨간 선 · 건넴 띠 좌표는 아직 미정이라 (interfaces.md 0장 · config/zones.yaml)
# 그 전까지는 보정에 쓴 매트 전체를 구역으로 본다. 확인 필요.
DEFAULT_ZONE_MM = (0.0, 0.0, 580.0, 420.0)
UNSURE_CONFIDENCE = 0.6  # 칸에 있는 물건의 인식 신뢰도가 이보다 낮으면 "확실하지 않음"
HAND_RADIUS = 0.04  # 손 원 반지름 (화면 너비 비율)


@dataclass(frozen=True)
class SlotSpec:
    id: str
    center_mm: tuple[float, float]
    size_mm: tuple[float, float]
    kind: str  # "storage" | "handover"


# ---------------- 설정 읽기 ----------------
def load_slot_specs(path: Path = SLOTS_SOMA) -> list[SlotSpec]:
    """config/slots_soma.yaml → 수납칸 S1~S7 · 전달 칸 H1 · H2 (칸 중심 · 크기, 단위 mm)."""
    import yaml

    cfg = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    size = cfg.get("slot_mm") or [50, 50]
    out = []
    for kind in ("storage", "handover"):
        for sid, s in (cfg.get(kind) or {}).items():
            x, y = s["center_mm"]
            out.append(
                SlotSpec(str(sid), (float(x), float(y)), (float(size[0]), float(size[1])), kind)
            )
    return out


def load_pixel_to_table(
    path: Path = CAMERA_CALIBRATION, camera: str = "front"
) -> tuple[np.ndarray, tuple[int, int]] | None:
    """config/camera_calibration.yaml → (픽셀 → table(mm) 3x3 변환 H, 보정한 화면 크기).

    화면 크기는 (너비, 높이). 없거나 읽을 수 없으면 None.
    camera 이름(front · side)이 위 카메라와 같은지는 확인 필요.
    """
    import yaml

    try:
        cfg = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        cam = cfg["cameras"][camera]
        h = np.asarray(cam["H"], float).reshape(3, 3)
        w, hgt = cam["image_size"]
        return h, (int(w), int(hgt))
    except (OSError, KeyError, TypeError, ValueError):
        return None


# ---------------- 좌표 ----------------
def _apply(h: np.ndarray, pts: Sequence[Sequence[float]]) -> np.ndarray | None:
    """3x3 변환 h 로 점들을 옮긴다. 무한대로 가는 점이 있으면 None."""
    p = np.asarray(pts, float).reshape(-1, 2)
    q = np.c_[p, np.ones(len(p))] @ h.T
    if np.any(np.abs(q[:, 2]) < 1e-9):
        return None
    return q[:, :2] / q[:, 2:3]


def _rect(cx: float, cy: float, w: float, h: float) -> list[tuple[float, float]]:
    return [
        (cx - w / 2, cy - h / 2),
        (cx + w / 2, cy - h / 2),
        (cx + w / 2, cy + h / 2),
        (cx - w / 2, cy + h / 2),
    ]


def _get(obj, key, default=None):
    """dict 이든 dataclass 든 같은 이름으로 읽는다 (World State 는 둘 다 올 수 있다)."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


class OverlayBuilder:
    """칸 · 구역 도형은 한 번만 계산해 두고, 손 · 칸 상태만 매번 새로 만든다."""

    def __init__(
        self,
        slots: Sequence[SlotSpec],
        pixel_to_table: np.ndarray | None,
        size: tuple[int, int],
        zone_mm: tuple[float, float, float, float] = DEFAULT_ZONE_MM,
    ):
        self.size = (int(size[0]), int(size[1]))
        self.zone_mm = tuple(float(v) for v in zone_mm)
        self.h = None if pixel_to_table is None else np.asarray(pixel_to_table, float).reshape(3, 3)
        self._table_to_pixel = None
        if self.h is not None:
            try:
                self._table_to_pixel = np.linalg.inv(self.h)
            except np.linalg.LinAlgError:
                self._table_to_pixel = None
        self.slots = list(slots)
        self._zone = self._polygon_px(_rect_from_bounds(self.zone_mm))
        self._slot_polys = {
            s.id: self._polygon_px(_rect(*s.center_mm, *s.size_mm)) for s in self.slots
        }

    @property
    def calibrated(self) -> bool:
        return self._table_to_pixel is not None

    def _norm(self, pts_px: np.ndarray) -> list[list[float]]:
        w, h = self.size
        return [[round(float(u) / w, 4), round(float(v) / h, 4)] for u, v in pts_px]

    def _polygon_px(self, pts_mm: Sequence[Sequence[float]]) -> list[list[float]] | None:
        if self._table_to_pixel is None:
            return None
        px = _apply(self._table_to_pixel, pts_mm)
        return None if px is None else self._norm(px)

    # ---------- 손 ----------
    def _hand_state(self, u: float, v: float) -> str:
        if (
            self.h is None or self._table_to_pixel is None
        ):  # 보정이 없거나 뒤집을 수 없으면 구역도 모른다
            return "unknown"
        mm = _apply(self.h, [(u, v)])
        if mm is None:
            return "unknown"
        x, y = float(mm[0][0]), float(mm[0][1])
        x0, y0, x1, y1 = self.zone_mm
        return "stop" if x0 <= x <= x1 and y0 <= y <= y1 else "safe"

    def _hand_shapes(self, hands: Iterable[Sequence[float]]) -> list[dict]:
        w, h = self.size
        out = []
        for hand in hands or []:
            try:
                u, v = float(hand[0]), float(hand[1])
            except (TypeError, ValueError, IndexError):
                continue  # 모양이 다른 손 한 개 때문에 화면 전체를 그리지 못하게 건너뛴다
            out.append(
                {
                    "kind": "hand",
                    "shape": "circle",
                    "center": [round(u / w, 4), round(v / h, 4)],
                    "radius": HAND_RADIUS,
                    "state": self._hand_state(u, v),
                }
            )
        return out

    # ---------- 칸 ----------
    @staticmethod
    def _slot_states(
        slots: Sequence[SlotSpec], world, targets: set[str]
    ) -> tuple[dict[str, str], str | None]:
        """칸마다 상태. World State 가 없거나 믿을 수 없으면 모두 unknown + 이유 한 줄."""
        if world is None:
            return {s.id: "unknown" for s in slots}, "칸 상태 모름 (World State 없음)"
        if _get(world, "valid", True) is False:
            return {s.id: "unknown" for s in slots}, "칸 상태 모름 (카메라 · 보정이 정상이 아님)"
        ws_slots = _get(world, "slots", None) or {}
        low = {
            _get(o, "slot_id")
            for o in (_get(world, "objects", None) or [])
            if _get(o, "slot_id") is not None
            and float(_get(o, "confidence", 1.0)) < UNSURE_CONFIDENCE
        }
        out = {}
        for s in slots:
            if s.id not in ws_slots:
                out[s.id] = "unknown"  # World State 가 이 칸을 모른다
            elif s.id in targets:
                out[s.id] = "target"
            elif s.id in low:
                out[s.id] = "unsure"
            elif _get(ws_slots[s.id], "occupied_by") is not None:
                out[s.id] = "full"
            else:
                out[s.id] = "empty"
        return out, None

    # ---------- 전체 ----------
    def shapes(
        self,
        hands: Iterable[Sequence[float]] = (),
        world=None,
        targets: Iterable[str] = (),
    ) -> list[dict]:
        """지금 그릴 도형 전부.

        hands = 위 카메라 픽셀 [(u, v)], world = World State(dict · dataclass) 또는 None.
        """
        out: list[dict] = []
        if not self.calibrated:
            out.append(_note("카메라 보정이 없어 구역 · 칸을 그리지 않아요", "warn"))
        else:
            if self._zone is not None:
                out.append(
                    {
                        "kind": "zone",
                        "shape": "polygon",
                        "points": self._zone,
                        "state": "boundary",
                        "label": "작업 구역",
                    }
                )
            states, why = self._slot_states(self.slots, world, set(targets))
            for s in self.slots:
                poly = self._slot_polys.get(s.id)
                if poly is None:
                    continue
                out.append(
                    {
                        "kind": "slot",
                        "shape": "polygon",
                        "id": s.id,
                        "points": poly,
                        "state": states[s.id],
                        "label": s.id,
                    }
                )
            if why:
                out.append(_note(why, "warn"))
        out.extend(self._hand_shapes(hands))
        return out


def _rect_from_bounds(b: Sequence[float]) -> list[tuple[float, float]]:
    x0, y0, x1, y1 = b
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def _note(text: str, state: str = "info") -> dict:
    return {"kind": "note", "shape": "text", "pos": [0.02, 0.05], "text": text, "state": state}


def default_builder(cal: tuple | None = None) -> OverlayBuilder:
    """설정 파일로 만든 기본 빌더. 보정 파일이 없으면 보정 없는 빌더(안내 글만 그림).

    cal: (H, 화면 크기). 안 주면 팀 config 값 (다시 맞춘 값은 부른 쪽이 준다).
    """
    cal = cal or load_pixel_to_table()
    slots = load_slot_specs()
    if cal is None:
        return OverlayBuilder(slots, None, (640, 480))
    h, size = cal
    return OverlayBuilder(slots, h, size)
