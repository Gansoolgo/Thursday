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
      STATE = "stop" 로봇 구역 손(가까운 팔 멈춤) · "safe" 사람 구역 · 건넴 띠 · "unknown" 모름
      (hand_zones 가 없으면 예전처럼 zone_mm 안 = "stop")
      손이 dict 이고 "palm" 키가 있으면 (손바닥 모델이 돎, app/vision/palm.merge) "palm" 과
      "label" 이 붙는다: "up" 손바닥 위 · "down" 손등 등 · "unknown" 손바닥 모름 (가림 등).
  {"kind": "hand", "shape": "outline", "points": [...], "center": [x, y], "radius": 0.04,
   "state": STATE, "hand": KIND, "label": "왼손 손바닥"}
      MediaPipe 손과 손바닥 모델 손이 같은 손이면 원 대신 손바닥 모델 윤곽 하나로 그린다 (손 하나에
      표시 하나). STATE 는 원과 같다 (테두리 색 = 멈춤 여부). KIND = left_palm · right_palm ·
      hand_other (안쪽 옅은 색 = 손 종류). 측면 카메라 도형은 STATE 가 "none" (구역 판단 없음).
  {"kind": "palm", "shape": "polygon" | "circle", "points": [...], "center": [x, y],
   "radius": 0.012, "state": "up"}
      손바닥 모델이 찾은 손바닥 부분 (초록)과 그 중심 (+, 손 위 건네기에서 조각을 놓을 자리, #38).
      윤곽이 없으면 "circle" (중심 점만).
  {"kind": "hand_extra", "shape": "outline", "points": [...], "hand": KIND, "state": "ignored"}
      손바닥 모델만 찾고 MediaPipe 는 못 찾은 손 — 팔이 이 손으로는 멈추지 않는다 (흐린 점선).
  {"kind": "handover", "shape": "polygon", "points": [...], "state": "band" | "area",
   "label": "..."}
      손 위 건네기 영역 (config/handover_band.yaml · zones.yaml). "band" = 손을 멈추는 건넴 띠,
      "area" = 팔마다 손바닥 중심이 여기 있어야 팔이 가는 네모 (side_box). 화면에서 켜고 끈다.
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
HANDOVER_BAND = ROOT / "config" / "handover_band.yaml"
ZONES = ROOT / "config" / "zones.yaml"

# 작업 구역 = 매트 격자 전체 (table 좌표 mm, x0 · y0 · x1 · y1).
# 빨간 선 · 건넴 띠 좌표는 아직 미정이라 (interfaces.md 0장 · config/zones.yaml)
# 그 전까지는 보정에 쓴 매트 전체를 구역으로 본다. 확인 필요.
DEFAULT_ZONE_MM = (0.0, 0.0, 580.0, 420.0)
UNSURE_CONFIDENCE = 0.6  # 칸에 있는 물건의 인식 신뢰도가 이보다 낮으면 "확실하지 않음"
HAND_RADIUS = 0.04  # 손 원 반지름 (화면 너비 비율)
PALM_RADIUS = 0.012  # 손바닥 중심 점 반지름 (화면 너비 비율)
PALM_LABEL = {"up": "손바닥 위", "down": "손등", "unknown": "손바닥 모름"}
KIND_LABEL = {
    "left_palm": "왼손 손바닥",
    "right_palm": "오른손 손바닥",
    "hand_other": "손바닥 아님",
}
ARM_NAME = {"follower_1": "팔 1", "follower_2": "팔 2"}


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


def load_handover_areas(
    band_path: Path = HANDOVER_BAND, zones_path: Path = ZONES, with_reach: bool = True
) -> list[tuple[str, str, list[tuple[float, float]]]]:
    """손 위 건네기 영역 (상태, 이름, 꼭짓점 mm). 설정이 없거나 깨졌으면 [].

    band: 건넴 띠 (zones.yaml handover_band) — 손이 여기서 멈춰야 건넨다.
    area: 팔마다 화면의 손바닥(+)이 여기 있어야 팔이 가는 곳. with_reach 이고 건넴 설정을 다
    읽으면 팔이 닿는 모양 (band_handover.reach_area) 을 손바닥 보정만큼 되돌려 그린다.
    아니면 side_box 네모 (handover_band.yaml split_x_mm · arms · path_y_mm).
    """
    import yaml

    try:
        z = yaml.safe_load(Path(zones_path).read_text(encoding="utf-8"))["handover_band"]
        b = yaml.safe_load(Path(band_path).read_text(encoding="utf-8"))
        x0, x1 = float(z["x_min"]), float(z["x_max"])
        y0, y1 = float(z["y_min"]), float(z["y_max"])
        split = float(b["split_x_mm"])
        py0, py1 = (float(v) for v in b["path_y_mm"])
        left, right = b["arms"]["left"], b["arms"]["right"]
    except (OSError, KeyError, TypeError, ValueError):
        return []
    out = [("band", "건넴 띠 (손 멈추는 곳)", _rect_from_bounds((x0, y0, x1, y1)))]
    reach = _reach_areas(band_path, (x0, x1)) if with_reach else {}
    for arm, xs in ((left, (x0, split)), (right, (split, x1))):
        name = ARM_NAME.get(str(arm), str(arm))
        pts = reach.get(str(arm)) or _rect_from_bounds((xs[0], py0, xs[1], py1))
        out.append(("area", f"{name} 손바닥 놓는 곳", pts))
    return out


def _reach_areas(band_path: Path, band_x: tuple[float, float]) -> dict[str, list]:
    """팔마다 화면에 그릴 '손바닥 놓는 곳' (매트 mm): 팔이 실제로 닿는 놓을 곳 (계산) 을
    손바닥 보정(palm_offset_mm)만큼 되돌린 모양 — 위 카메라가 본 손바닥이 이 안이면 팔이 간다.
    건넴 설정 전체를 읽지 못하거나 계산이 깨지면 {} (네모로 그린다). 팔을 쓰지 않는다."""
    import yaml

    try:
        from app.skills import band_handover as bh

        s = bh.settings_from_dict(yaml.safe_load(Path(band_path).read_text(encoding="utf-8")))
    except Exception:
        return {}
    out = {}
    for arm in (s.left_arm, s.right_arm):
        try:
            hull = bh.reach_area(arm, s, band_x)
        except Exception:
            continue
        dx, dy = s.palm_offset_mm.get(arm, (0.0, 0.0))
        shown = [(x - dx, y - dy) for x, y in hull]
        # 팔은 화면 손바닥 x 로 고른다 (split_x_mm 이하 = 왼쪽 팔) — 그 쪽 반만 남긴다
        lo, hi = (band_x[0], s.split_x_mm) if arm == s.left_arm else (s.split_x_mm, band_x[1])
        shown = _clip_x(_clip_x(shown, lo, keep_above=True), hi, keep_above=False)
        if len(shown) >= 3:
            out[arm] = shown
    return out


def _clip_x(poly: list, x0: float, keep_above: bool) -> list:
    """볼록 다각형을 세로선 x = x0 로 자른다 (keep_above: x ≥ x0 쪽을 남김)."""

    def inside(p) -> bool:
        return p[0] >= x0 if keep_above else p[0] <= x0

    out = []
    for i, cur in enumerate(poly):
        prev = poly[i - 1]
        if inside(cur) != inside(prev):
            t = (x0 - prev[0]) / (cur[0] - prev[0])
            out.append((x0, prev[1] + t * (cur[1] - prev[1])))
        if inside(cur):
            out.append(cur)
    return out


def _hand_xy(hand) -> tuple[float, float]:
    """손 하나 → 픽셀 (u, v). (u, v) 묶음이든 palm.merge 의 dict 든 읽는다."""
    if isinstance(hand, dict):
        return float(hand["u"]), float(hand["v"])
    return float(hand[0]), float(hand[1])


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


def _norm_pts(pts, size: tuple[int, int]) -> list[list[float]] | None:
    """픽셀 꼭짓점 → 0~1 비율. 세 점이 안 되거나 숫자가 아니면 None (윤곽을 그리지 않음)."""
    try:
        w, h = size
        out = [[round(float(u) / w, 4), round(float(v) / h, 4)] for u, v in pts or ()]
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return out if len(out) >= 3 and all(np.isfinite(out).flat) else None


def _palm_shape(p: dict, size: tuple[int, int]) -> dict | None:
    """손바닥 모델 손 하나의 손바닥 부분 (초록 + 중심). 손바닥이 위가 아니면 None."""
    if p.get("palm") is None:
        return None
    try:
        pu, pv = float(p["palm"][0]), float(p["palm"][1])
    except (TypeError, ValueError, IndexError):
        return None
    w, h = size
    pts = _norm_pts(p.get("palm_outline"), size)
    shape = {
        "kind": "palm",
        "shape": "circle" if pts is None else "polygon",
        "center": [round(pu / w, 4), round(pv / h, 4)],
        "radius": PALM_RADIUS,
        "state": "up",
    }
    if pts is not None:
        shape["points"] = pts
    return shape


def side_shapes(palms: Iterable[dict] | None, size: tuple[int, int]) -> list[dict]:
    """측면 카메라에 그릴 손바닥 모델 손 (윤곽 · 손바닥 부분 · 중심). 구역 판단 · 글자는 없다.

    손바닥 모델은 위 카메라로 학습했다 (#230) — 측면 결과는 참고로만 보여 준다.
    """
    out: list[dict] = []
    for p in palms or []:
        if not isinstance(p, dict):
            continue
        pts = _norm_pts(p.get("outline"), size)
        if pts is None:
            continue
        out.append(
            {
                "kind": "hand",
                "shape": "outline",
                "points": pts,
                "state": "none",
                "hand": p.get("kind"),
            }
        )
        palm = _palm_shape(p, size)
        if palm is not None:
            out.append(palm)
    return out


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
        handover: Sequence[tuple[str, str, Sequence[Sequence[float]]]] = (),
        hand_zones=None,
    ):
        """hand_zones: app.core.hand_zone.Zones (config/zones.yaml). 주면 손 색을 두뇌의 손 판단과
        같은 구역으로 정한다 (로봇 구역 = "stop", 사람 구역 · 건넴 띠 = "safe", D-20).
        None 이면 예전처럼 zone_mm(매트 전체) 안이면 "stop"."""
        self.hand_zones = hand_zones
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
        self._handover = [
            (state, label, self._polygon_px(pts)) for state, label, pts in handover or ()
        ]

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
        if self.hand_zones is not None:  # 두뇌와 같은 구역: 로봇 구역 손만 가까운 팔을 세운다
            from app.core import hand_zone as hz

            return "safe" if hz.zone_of(x, y, self.hand_zones) in hz.SAFE_ZONES else "stop"
        x0, y0, x1, y1 = self.zone_mm
        return "stop" if x0 <= x <= x1 and y0 <= y <= y1 else "safe"

    @staticmethod
    def _pick(hands: list, palms: list[dict]) -> list[int | None]:
        """MediaPipe 손마다 같은 손으로 본 손바닥 모델 손 번호 (palm.pair 와 같은 짝, 화면용).

        손바닥 모델이 돌고 결과를 아는 손(dict · "palm" 키 · palm_unknown 아님)만 짝을 찾는다.
        """
        picks: list[int | None] = [None] * len(hands)
        if not palms:
            return picks
        idx, pts = [], []
        for k, hand in enumerate(hands):
            if not (isinstance(hand, dict) and "palm" in hand) or hand.get("palm_unknown"):
                continue
            try:
                pts.append(_hand_xy(hand))
            except (TypeError, ValueError, IndexError, KeyError):
                continue
            idx.append(k)
        from app.vision.palm import pair

        for k, i in zip(idx, pair(pts, palms), strict=True):
            picks[k] = i
        return picks

    def _hand_shapes(self, hands: Iterable, palms: Iterable[dict] | None = None) -> list[dict]:
        w, h = self.size
        hands = list(hands or [])
        palms = [p for p in palms or [] if isinstance(p, dict) and "mask" in p]
        try:
            picks = self._pick(hands, palms)
        except Exception:  # 화면용 짝 찾기가 깨져도 손 원은 그린다
            picks = [None] * len(hands)
        out = []
        for hand, i in zip(hands, picks, strict=True):
            try:
                u, v = _hand_xy(hand)
            except (TypeError, ValueError, IndexError, KeyError):
                continue  # 모양이 다른 손 한 개 때문에 화면 전체를 그리지 못하게 건너뛴다
            p = None if i is None else palms[i]
            pts = None if p is None else _norm_pts(p.get("outline"), self.size)
            if pts is not None:  # 두 모델이 같은 손 — 원 대신 윤곽 하나 (손 하나에 표시 하나)
                kind = str(p.get("kind"))
                out.append(
                    {
                        "kind": "hand",
                        "shape": "outline",
                        "points": pts,
                        "center": [round(u / w, 4), round(v / h, 4)],
                        "radius": HAND_RADIUS,
                        "state": self._hand_state(u, v),
                        "hand": kind,
                        "label": KIND_LABEL.get(kind, ""),
                    }
                )
                palm = _palm_shape(p, self.size)
                if palm is not None:
                    out.append(palm)
                continue
            shape = {
                "kind": "hand",
                "shape": "circle",
                "center": [round(u / w, 4), round(v / h, 4)],
                "radius": HAND_RADIUS,
                "state": self._hand_state(u, v),
            }
            out.append(shape)
            if not (isinstance(hand, dict) and "palm" in hand):
                continue  # 손바닥 모델이 안 돎 — 예전처럼 손 원만
            palm = hand.get("palm")
            st = "up" if palm is not None else "down" if hand.get("palm_down") else "unknown"
            shape["palm"], shape["label"] = st, PALM_LABEL[st]
            if palm is None:
                continue
            try:
                pu, pv = float(palm[0]), float(palm[1])
            except (TypeError, ValueError, IndexError):
                continue
            out.append(
                {
                    "kind": "palm",
                    "shape": "circle",
                    "center": [round(pu / w, 4), round(pv / h, 4)],
                    "radius": PALM_RADIUS,
                    "state": "up",
                }
            )
        used = {i for i in picks if i is not None}
        for i, p in enumerate(palms):  # 손바닥 모델만 찾은 손 — 팔은 이 손으로 멈추지 않는다
            pts = None if i in used else _norm_pts(p.get("outline"), self.size)
            if pts is not None:
                out.append(
                    {
                        "kind": "hand_extra",
                        "shape": "outline",
                        "points": pts,
                        "hand": p.get("kind"),
                        "state": "ignored",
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
        palms: Iterable[dict] | None = None,
    ) -> list[dict]:
        """지금 그릴 도형 전부.

        hands = 위 카메라 픽셀 [(u, v)], world = World State(dict · dataclass) 또는 None.
        palms = 손바닥 모델 손 목록 (palm.hands_from, 위 카메라 픽셀). None 이면 예전처럼 손 원만.
        화면 표시만 바꾼다 — 손 정지 · 건네기 판단은 hands 로 따로 한다.
        """
        out: list[dict] = []
        if not self.calibrated:
            out.append(_note("카메라 보정이 없어 구역 · 칸을 그리지 않아요", "warn"))
        else:
            for state, label, poly in self._handover:
                if poly is not None:
                    out.append(
                        {
                            "kind": "handover",
                            "shape": "polygon",
                            "points": poly,
                            "state": state,
                            "label": label,
                        }
                    )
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
        out.extend(self._hand_shapes(hands, palms))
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
    try:  # 손 색을 두뇌의 손 구역 판단과 같게 (config/zones.yaml). 못 읽으면 예전 기준
        from app.core import hand_zone as hz

        zones = hz.load()
    except Exception:
        zones = None
    return OverlayBuilder(slots, h, size, handover=load_handover_areas(), hand_zones=zones)
