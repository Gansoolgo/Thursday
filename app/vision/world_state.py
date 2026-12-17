"""위 카메라 사진 → World State (interfaces.md 1장 dict) — Issue #14.

흐름 (사진 한 장)
  1. 소마 조각 분할: 팀 YOLO26n-seg (backend.soma_segmentation, #7) → (조각 ID, 점수, 마스크)
  2. 점수가 기준(0.6, interfaces 1장) 이상이면 그 조각으로 본다. 애매한 검출(0.5~0.6)은 남은
     조각(확실한 것이 없는 종류)이고 실루엣이 그 조각과 맞으면 확정하고 (confirm_vague), 안 되면
     빼고 그 칸만 '모름' 으로 둔다 (close_unknown: 빈칸으로 보고 그 칸에 놓지 않게 찬 칸으로).
     소마 조각은 종류마다 하나다. 같은 종류가 둘로 보이면 점수 · 실루엣으로 좁히고 (narrow_same),
     그래도 비슷하면 VisionResult.ask 에 담는다 (사람에게 물어야 함 — 묻는 말은 두뇌가 한다).
     그 밖에 뺀 검출(0.5 미만 · 모르는 종류 · 위치를 못 구함)이 칸 안에 있으면 valid=False.
  3. 조각마다 자세 · 각도 · 위치: soma_pose.fit_piece_image (3D 실루엣 맞춤, 높이까지 계산)
     깊이 + 빈 매트 깊이가 있으면 choose_by_height 로 비슷한 자세 중 고른다.
     같은 종류가 여럿이면 자리 순(x, 다음 y)으로 _0, _1 (점수 순은 프레임마다 바뀔 수 있음).
  4. 칸 배정: 조각 가운데가 칸 네모 안이면 그 칸 (pick_place.in_slot 과 같은 규칙).
     SlotFilter 를 넘기면 칸 상태는 3프레임 연속 같을 때만 바꾼다 (interfaces 1장 규칙).
     바뀌는 중(이번 사진 ≠ 확정 상태)에는 위치와 칸이 어긋날 수 있어 valid=False.
  5. 로봇 · 손 · 비상 정지는 비전이 모르는 값이라 부르는 쪽이 넘긴다. 안 넘기면 안전한 쪽
     (팔 DISCONNECTED · 보정 안 됨 → Gate 가 움직이지 않음).

좌표 (D-16, 12/03)
- 위 카메라 H 가 픽셀 → 작업대 좌표(매트 왼쪽 아래 0,0, x 오른쪽, y 로봇 쪽, mm)를 바로 낸다고
  본다. soma_pose 도 같은 약속이라 (PR #192) 좌표를 따로 바꾸지 않는다.
- 보정 파일의 마커 자리가 12/03 좌표(2번 = (25, 25), 0번 = (555, 395))가 아니면 옛 좌표의 H 로
  보고 valid=False 로 둔다 (팀 보정은 PR #141 에서 12/03 좌표로 바뀜).
- '이 PC' 보정 값은 어느 좌표로 맞췄는지 기록이 없어 받지 않는다 (팀 값만 씀).

pick_place 에 넘길 것
- yaw_deg 는 '맞춘 자세의 칸(cells)' 기준이다 (grasp.SHAPES 기본 칸과 90° 다를 수 있다).
  그래서 Skill 의 posture 에는 VisionResult.posture 를 넘긴다 (조각 ID → 그 칸).

한계
- 초점 거리를 H 에서 어림한다 (soma_pose.CameraModel). 렌즈 휨 무시.
- 실물 정확도는 아직 안 쟀다 (PR #171: z=0 으로 옮긴 모서리 값은 0~12.4 mm 틀림).
- 조각 하나 맞추기에 노트북 CPU 로 약 1초 → 화면에서는 필요할 때만 부른다.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from app.core import grasp_config
from app.core.types import ARM_IDS, WorldState
from app.vision import soma_pose as sp
from app.vision.wrist_ref import canonical_index

ROOT = Path(__file__).resolve().parents[2]
CUBE_MM = 25.0  # 소마큐브 한 칸 (pick_place.CUBE_MM 과 같음)
MIN_CONFIDENCE = 0.6  # interfaces.md 1장 '임시 0.6' = config/safety.yaml confidence_min
STABLE_FRAMES = 3  # 칸 상태를 바꾸려면 몇 프레임 연속 같아야 하나 (interfaces.md 1장)
VAGUE_MIN = 0.5  # 이 점수 ~ MIN_CONFIDENCE 는 '애매한 검출': 남은 조각 · 모양으로 확정해 본다
SAME_PLACE = 0.5  # 두 마스크가 작은 쪽 넓이의 이만큼 겹치면 같은 자리를 본 것
# 같은 종류가 둘일 때 (점수 + 실루엣 겹침) / 2 가 이만큼 차이 나면 높은 쪽이 진짜 (처음 값)
SAME_MARGIN = 0.1
# 한 번 정한 판단(하나로 좁힘 · 묻기)은 차이가 기준에서 이만큼 더 벗어나야 바꾼다. 안 그러면 기준
# 근처에서 화면마다 판단이 바뀌어 칸 상태가 계속 '바뀌는 중' 이 된다 (처음 값)
SAME_HOLD = 0.05
# occupied_by 에 적는 '정체 모를 물건'. 찬 칸으로 읽혀 아무것도 놓지 않는다. 물건 ID 는 끝의 _숫자를
# 떼어 조각 종류로 읽는데 (used_watch), 이 값은 떼면 빈 글이라 어떤 조각으로도 세지 않는다.
UNKNOWN_OBJECT = "_0"
FIT_IOU_MIN = 0.5  # 실루엣이 이보다 안 맞으면 각도를 모른다고 둔다 (yaw_deg=None → 집지 않음)
# 12/03 작업대 좌표 (D-16): 마커 0~3 바깥 모서리가 닿는 격자 모서리. 격자 580 x 420
D16_GRID = {0: (580.0, 420.0), 1: (0.0, 420.0), 2: (0.0, 0.0), 3: (580.0, 0.0)}
MARKER_MM = 80.0  # 마커 한 변 (12/16 50 → 80, 측면 카메라에서 1 · 2번이 작게 보여서)
OLD_MARKER_MM = 50.0  # 12/16 전에 저장한 이 PC 보정은 크기를 안 적었다 — 그때 한 변


def d16_centers(size_mm: float = MARKER_MM) -> dict[int, tuple[float, float]]:
    """바깥 모서리를 격자 모서리에 맞춰 붙인 마커 중심 = 모서리에서 안쪽으로 한 변의 절반."""
    h = float(size_mm) / 2
    return {
        i: (x + (h if x == 0 else -h), y + (h if y == 0 else -h)) for i, (x, y) in D16_GRID.items()
    }


# 지금 마커 중심: 0 (540, 380) · 1 (40, 380) · 2 (40, 40) · 3 (540, 40)
D16_MARKERS = d16_centers()
TOP_CAM_KEY = "front"  # 보정 파일에서 위 카메라 이름 (table_calib.CAM_KEY["top"])

Detection = tuple[str, float, np.ndarray]  # (조각 ID 'soma_z_0', 점수, 마스크 bool (높이, 너비))
Segmenter = Callable[[np.ndarray], list[Detection]]


# ---------------- 좌표 ----------------
def calibration_problem(cfg: Mapping | None, cam_key: str = TOP_CAM_KEY) -> str | None:
    """보정값을 World State 에 써도 되는지. 문제가 있으면 이유 한 줄, 없으면 None.

    cfg: table_calib.load() 가 돌려주는 {"markers": ..., "cameras": {...}}.
    """
    if not cfg:
        return "카메라 보정 파일 없음"
    cam = (cfg.get("cameras") or {}).get(cam_key)
    if not cam or "H" not in cam:
        return f"보정 파일에 정면 카메라({cam_key}) H 없음"
    if cam.get("source") == "이 PC" and not (
        _d16_markers(cam.get("markers_mm"), cam.get("marker_size_mm", OLD_MARKER_MM))
        and cam.get("image_size")
    ):
        # 팀 파일이 12/03 좌표여도 그 전에 저장한 옛 좌표 H 일 수 있다. 어느 마커 좌표 ·
        # 화면 크기로 맞췄는지 적혀 있고 12/03 좌표인 값만 받는다.
        return (
            "정면 카메라 보정이 '이 PC' 값이라 어느 좌표로 맞췄는지 확인할 수 없음 "
            "→ 설정 탭 [다시 맞추기] 또는 table_calib.reset_local('top') 으로 지우고 팀 값 사용"
        )
    markers = cfg.get("markers") or {}
    centers = markers.get("centers_mm") or {}
    for i, want in d16_centers(markers.get("size_mm", OLD_MARKER_MM)).items():
        got = centers.get(i, centers.get(str(i)))
        if got is None or np.hypot(got[0] - want[0], got[1] - want[1]) > 1.0:
            return (
                f"보정 파일의 마커 {i} 자리 {got} 가 12/03 작업대 좌표 {want} 와 다름 "
                "(옛 좌표의 H 로 보임 → PR #141 보정 필요)"
            )
    return None


def _d16_markers(centers: Mapping | None, size_mm: float = MARKER_MM) -> bool:
    """보정에 쓴 마커 좌표 4개가 12/03 작업대 좌표와 같은가 (1mm 안). size_mm = 그때 마커 한 변."""
    for i, want in d16_centers(size_mm).items():
        got = (centers or {}).get(i, (centers or {}).get(str(i)))
        if got is None or not np.hypot(got[0] - want[0], got[1] - want[1]) <= 1.0:
            return False
    return True


def load_top_h(cfg: Mapping | None = None) -> tuple[np.ndarray | None, tuple[int, int] | None, str]:
    """위 카메라 H (픽셀 → 작업대 mm), 보정한 사진 크기 (너비, 높이), 문제 · 출처 한 줄.

    H 가 None 이면 세 번째 값이 이유다. cfg 를 안 주면 table_calib.load() (팀 값 + 이 PC 값).
    """
    if cfg is None:
        from app.vision import table_calib

        cfg = table_calib.load()
    bad = calibration_problem(cfg)
    if bad:
        return None, None, bad
    cam = cfg["cameras"][TOP_CAM_KEY]
    size = cam.get("image_size")
    src = f"정면 카메라 보정: {cam.get('source', '?')} 값 · {cam.get('date', '날짜 없음')}"
    return np.asarray(cam["H"], float), (tuple(size) if size else None), src


# ---------------- 분할 모델 ----------------
def default_segmenter(confidence: float = 0.5) -> Segmenter:
    """config/devices.yaml 의 models.soma_seg (OpenVINO 폴더) 로 분할하는 함수.

    추론 장치는 inference.soma_seg (없으면 CPU). 모델은 처음 부를 때 올린다.
    """
    import yaml

    cfg = yaml.safe_load((ROOT / "config" / "devices.yaml").read_text(encoding="utf-8")) or {}
    folder = Path(cfg["models"]["soma_seg"])
    folder = folder if folder.is_absolute() else ROOT / folder
    xml = next(iter(sorted(folder.glob("*.xml"))), None) if folder.is_dir() else folder
    if xml is None or not xml.exists():
        raise FileNotFoundError(f"소마 분할 모델 없음: {folder}")
    device = (cfg.get("inference") or {}).get("soma_seg", "CPU")

    def run(rgb: np.ndarray) -> list[Detection]:
        from app.vision import backend

        return backend.soma_segmentation(xml, device, rgb, confidence)

    return run


# ---------------- 칸 ----------------
def _slot_dict(s) -> dict:
    """칸 하나 → interfaces 1장 Slot dict (occupied_by 는 비움). dict · dataclass 둘 다 받음."""
    get = s.get if isinstance(s, Mapping) else lambda k, d=None: getattr(s, k, d)
    c = tuple(float(v) for v in get("center_mm"))
    c = c if len(c) == 3 else (*c[:2], 0.0)
    return {
        "id": str(get("id")),
        "zone": str(get("zone", "storage")),
        "center_mm": list(c),
        "size_mm": [float(v) for v in get("size_mm")],
        "occupied_by": None,
    }


def in_slot(xy: Sequence[float], slot: Mapping) -> bool:
    """가운데 (x, y) 가 칸 네모 안 (위에서 봐서)."""
    return _slot_gap(xy, slot) <= 0.0


def _slot_gap(xy: Sequence[float], slot: Mapping) -> float:
    """가운데 (x, y) 가 칸 경계에서 얼마나 밖인가 (mm). 안이면 0."""
    return math.hypot(
        *(max(0.0, abs(xy[i] - slot["center_mm"][i]) - slot["size_mm"][i] / 2) for i in range(2))
    )


def slot_of(xy: Sequence[float], slots: Mapping[str, Mapping]) -> str | None:
    """이 자리 조각이 든 칸. 없으면 None. pick_place.in_slot 과 같은 규칙.

    수납칸은 경계에서 grasp.yaml slot_margin_mm (결정 5-a), 전달 칸은 handover_margin_mm 밖까지
    (결정 25) 가장 가까운 칸으로 본다.
    """
    near = [(_slot_gap(xy, s), sid) for sid, s in slots.items() if _near_slot(xy, s)]
    return min(near)[1] if near else None  # 거리가 같으면 칸 ID 순 (pick_place.in_slot 도 같음)


def _near_slot(xy: Sequence[float], slot: Mapping) -> bool:
    """칸 안이거나, 그 칸 여유 안까지 (pick_place.slot_margin 과 같은 값)."""
    rules = grasp_config.load()
    margin = {"storage": rules.slot_margin_mm, "handover": rules.handover_margin_mm}.get(
        slot["zone"], 0.0
    )
    return _slot_gap(xy, slot) <= margin


def assign_slots(
    objects: Sequence[Mapping], slots: Mapping[str, Mapping]
) -> tuple[dict[str, str | None], list[str]]:
    """칸 배정 (이번 사진 그대로) → ({칸: 물건 ID | None}, 이유들). 한 칸에 하나만.

    칸 안에 있는 조각이 경계 밖 조각보다 먼저고, 같으면 objects 에서 앞선 것 (점수 높은 순).
    """
    raw: dict[str, str | None] = dict.fromkeys(slots)
    notes: list[str] = []
    here = [(sid, o) for o in objects if (sid := slot_of(o["pose_mm"], slots)) is not None]
    for sid, o in sorted(here, key=lambda h: not in_slot(h[1]["pose_mm"], slots[h[0]])):
        if raw[sid] is None:
            raw[sid] = o["id"]
        else:
            notes.append(f"{sid} 칸에 {raw[sid]} · {o['id']} 둘 → {raw[sid]} 로 봄")
    return raw, notes


class SlotFilter:
    """칸 상태(누가 들어 있나)는 frames 번 연속 같은 결과일 때만 바꾼다 (손이 잠깐 가린 것 무시).

    처음 보는 칸은 바로 받아들인다 (지킬 이전 상태가 없으므로). 프레임마다 update 를 한 번 부른다.
    """

    def __init__(self, frames: int = STABLE_FRAMES):
        self.frames = frames
        self.stable: dict[str, str | None] = {}
        self._cand: dict[str, tuple[str | None, int]] = {}
        self._clear: dict[str, int] = {}  # 모르던 칸(UNKNOWN_OBJECT)이 연속으로 비어 보인 횟수
        # 바뀌는 것을 세다가 끊긴 칸. 측면을 못 쓰는 화면에서 비어 보여도 빈칸이라고 하지 않는다
        self.waiting: set[str] = set()
        self.pairs: dict[str, str] = {}  # 둘로 보이는 종류 → 지난 판단 "one" · "ask" (narrow_same)
        self.sights: dict[str, Sighting] = {}  # 종류 → 잘 보인 때의 자세 (look)

    def forget(self, sids: Iterable[str]) -> None:
        """못 본 칸의 연속 횟수를 버린다 (확정한 상태는 남긴다)."""
        for sid in sids:
            if self._cand.pop(sid, None) is not None:
                self.waiting.add(sid)
            self._clear.pop(sid, None)

    def update(self, raw: Mapping[str, str | None]) -> dict[str, str | None]:
        out = {}
        for sid, now in raw.items():
            self.waiting.discard(sid)
            if sid not in self.stable:
                self.stable[sid] = now
            if now == self.stable[sid]:
                self._cand.pop(sid, None)
            else:
                cand, n = self._cand.get(sid, (now, 0))
                n = n + 1 if cand == now else 1
                if n >= self.frames:
                    self.stable[sid] = now
                    self._cand.pop(sid, None)
                else:
                    self._cand[sid] = (now, n)
            out[sid] = self.stable[sid]
        return out


# ---------------- 팔 쪽 ----------------
@dataclass(frozen=True)
class ArmSides:
    """작업대를 x 로 나눈 두 팔 쪽 (D-20). 넘기면 World State 에 팔 쪽별 믿음을 함께 낸다."""

    split_x_mm: float
    left: str
    right: str

    @property
    def arms(self) -> tuple[str, str]:
        return self.left, self.right

    def of(self, x_mm: float) -> str:
        return self.left if x_mm <= self.split_x_mm else self.right  # hand_zone.side_arm 과 같음


def load_sides() -> ArmSides:
    """config/handover_band.yaml 의 split_x_mm · arms."""
    import yaml

    path = ROOT / "config" / "handover_band.yaml"
    c = yaml.safe_load(path.read_text(encoding="utf-8"))
    return ArmSides(float(c["split_x_mm"]), str(c["arms"]["left"]), str(c["arms"]["right"]))


# ---------------- 결과 ----------------
@dataclass
class VisionResult:
    world: dict  # interfaces.md 1장 World State dict
    fits: dict[str, sp.PieceFit] = field(default_factory=dict)  # 물건 ID → 맞춘 자세
    notes: list[str] = field(default_factory=list)  # 사람이 볼 이유 (valid=False · 뺀 조각 등)
    # 무엇인지 확실하지 않아 objects 에서 뺀 검출 수 (칸 밖 포함) — 0 이 아니면 거기 물체가 더 있다
    unsure: int = 0
    # 정체 모를 물건이 있을 수 있는 칸 (확정한 조각이 있는 칸도 들어 있다)
    unknown: set[str] = field(default_factory=set)
    # 물건 ID → 그 물건으로 확정한 마스크 (측면 확인이 버린 마스크를 쓰지 않게)
    masks: dict[str, np.ndarray] = field(default_factory=dict)
    # 같은 종류가 둘 이상 비슷하게 보여 사람에게 물어야 하는 것:
    # 종류 → [{"id": 물건 ID 또는 None(확정 안 함), "pose_mm", "slot_id", "confidence"}]
    ask: dict[str, list[dict]] = field(default_factory=dict)

    def posture(self, obj) -> tuple | None:
        """pick_place 의 posture 자리: 물건(ObjectInfo · dict) → 맞춘 자세의 칸. 모르면 None."""
        oid = obj["id"] if isinstance(obj, Mapping) else obj.id
        fit = self.fits.get(oid)
        return fit.cells if fit else None

    def world_state(self) -> WorldState:
        return WorldState.from_dict(self.world)


def _robots(robots: Mapping | None) -> dict:
    if robots is not None:
        return {k: dict(v) if isinstance(v, Mapping) else v.to_dict() for k, v in robots.items()}
    # 비전은 팔 상태를 모른다 → 모른다고 둔다 (Gate · Skill 이 이 팔을 쓰지 않음)
    return {a: {"state": "DISCONNECTED", "calibrated": False, "holding": None} for a in ARM_IDS}


def _cls(raw_id: str) -> str:
    """모델이 준 이름 → 종류 ('soma_z_0' → 'soma_z')."""
    return raw_id.rsplit("_", 1)[0] if raw_id[-1:].isdigit() else raw_id


def _number(pieces: list[dict]) -> None:
    """같은 종류는 자리 순(x, 다음 y)으로 _0, _1 을 붙인다 (interfaces 1장).

    점수 순으로 붙이면 점수가 프레임마다 엎치락뒤치락할 때 두 조각의 ID 가 서로 바뀌어
    칸 필터 · Gate 가 다른 조각을 본다. 자리 순은 조각이 그대로 있으면 바뀌지 않는다.
    """
    by_cls: dict[str, list[dict]] = {}
    for p in pieces:
        by_cls.setdefault(p["cls"], []).append(p)
    for group in by_cls.values():
        for n, p in enumerate(
            sorted(group, key=lambda p: (p["fit"].pose_mm[0], p["fit"].pose_mm[1]))
        ):
            p["id"] = f"{p['cls']}_{n}"


def _same_place(a: np.ndarray, b: np.ndarray) -> bool:
    a, b = np.asarray(a, bool), np.asarray(b, bool)
    return bool((a & b).sum() >= SAME_PLACE * max(min(a.sum(), b.sum()), 1))


def confirm_vague(
    vague: Sequence[Detection],
    certain: Sequence[Detection],
    fit: Callable[[np.ndarray, str], sp.PieceFit | None],
    notes: list[str],
) -> tuple[list[dict], list[Detection]]:
    """애매한 검출을 남은 조각 · 모양으로 확정한다 → (확정한 조각, 확정 못 한 검출).

    남은 조각 = 확실한 검출(certain)에 없는 종류. 남은 조각끼리 같은 자리에서 이름이 갈리거나,
    확실한 검출과 같은 자리이거나, 실루엣이 그 조각과 안 맞으면 확정하지 않는다.
    """
    seen = {_cls(d[0]) for d in certain}
    left = [d for d in vague if _cls(d[0]) not in seen]
    pieces, lost = [], []
    for d in vague:
        raw_id, score, mask = d
        cls = _cls(raw_id)
        got, why = None, None
        if cls in seen:
            why = "확실한 같은 조각이 이미 있음"
        elif any(_same_place(mask, c[2]) for c in certain):
            why = "확실한 다른 검출과 같은 자리"
        elif any(_cls(o[0]) != cls and _same_place(mask, o[2]) for o in left):
            why = "같은 자리를 다른 조각으로도 봄"
        else:
            got = fit(mask, cls)
            if got is None:
                why = "마스크가 너무 작음"
            elif got.iou < FIT_IOU_MIN:
                why = f"실루엣 겹침 {got.iou:.2f} < {FIT_IOU_MIN}"
        if why:
            notes.append(f"{raw_id} 점수 {score:.2f} 애매함 · {why} → 뺌")
            lost.append(d)
        else:
            notes.append(f"{raw_id} 점수 {score:.2f} 애매함 · 남은 조각이고 모양이 맞음 → 확정")
            pieces.append({"cls": cls, "score": float(score), "fit": got, "det": d})
    return pieces, lost


def narrow_same(
    pieces: Sequence[dict], notes: list[str], pairs: dict[str, str] | None = None
) -> tuple[list[dict], list[Detection], dict[str, list[dict]]]:
    """같은 종류가 둘 이상이면 점수 · 실루엣으로 좁힌다 → (남긴 것, 뺀 검출, 비슷해서 물을 것).

    비슷한 것은 남긴다 (Gate 가 같은 종류가 여럿이면 되묻는다).
    pairs: 종류마다 지난 판단 (SlotFilter.pairs). 점수가 조금 흔들려 판단이 오가지 않게 하고, 이번
    판단으로 고쳐 쓴다.
    """

    def quality(p: dict) -> float:
        return (p["score"] + p["fit"].iou) / 2

    drop: list[int] = []
    ask: dict[str, list[dict]] = {}
    for cls in dict.fromkeys(p["cls"] for p in pieces):
        group = sorted((p for p in pieces if p["cls"] == cls), key=lambda p: -quality(p))
        last = None if pairs is None else pairs.pop(cls, None)
        margin = SAME_MARGIN + {"one": -SAME_HOLD, "ask": SAME_HOLD}.get(last, 0.0)
        best, close = group[0], [group[0]]
        for p in group[1:]:
            if quality(best) - quality(p) >= margin or _same_place(best["det"][2], p["det"][2]):
                drop.append(id(p))
                notes.append(
                    f"{cls} 가 둘로 보임: 점수 · 모양 {quality(best):.2f} 쪽으로 봄, "
                    f"{quality(p):.2f} 쪽은 뺌"
                )
            else:
                close.append(p)
        if pairs is not None and len(group) > 1:
            pairs[cls] = "ask" if len(close) > 1 else "one"
        if len(close) > 1:
            ask[cls] = close
            notes.append(f"{cls} 가 {len(close)}곳에 비슷하게 보임 → 어느 것인지 물어야 함")
    for cls in set(pairs or ()) - {p["cls"] for p in pieces}:
        del pairs[cls]  # 안 보이면 잊는다
    kept = [p for p in pieces if id(p) not in drop]
    return kept, [p["det"] for p in pieces if id(p) in drop], ask


def close_unknown(
    slots: Mapping[str, Mapping],
    unknown: Iterable[str],
    objects: Iterable[Mapping],
    slot_filter: SlotFilter | None,
    counted: Iterable[str],
) -> dict[str, str]:
    """정체 모를 물건 때문에 닫을 칸 → occupied_by 에 적을 값. 이 칸은 칸 배정에서 뺀다.

    - 확정한 조각이 있는 칸은 닫지 않는다 (그 조각의 칸이다).
    - 바로 앞까지 있던 조각이 다른 곳에 안 보이면 그 이름을 둔다 — 지우면 사람이 가져간 것으로
      센다 (used_watch).
    - 모르던 칸은 연속 frames 번 비어 보여야 빈칸이 된다 (interfaces 1장 3프레임 규칙). 기다리는
      동안 그 칸만 닫고 화면은 쓴다. counted = 이번 화면으로 셀 칸
      (못 믿는 화면이면 없음).
    """
    unknown, objects, counted = set(unknown), list(objects), set(counted)
    here = {o["id"] for o in objects}
    filled = {slot_of(o["pose_mm"], slots) for o in objects}
    f = slot_filter if slot_filter is not None else SlotFilter()
    closed: dict[str, str] = {}
    for sid in slots:
        last = f.stable.get(sid)
        if sid in filled:
            if sid in counted:
                f._clear.pop(sid, None)
        elif sid in unknown:
            closed[sid] = last if last and last not in here else UNKNOWN_OBJECT
            if sid in counted:
                f.stable[sid] = closed[sid]
                f._cand.pop(sid, None)
                f._clear.pop(sid, None)
        elif last == UNKNOWN_OBJECT:
            if sid in counted:
                f._clear[sid] = f._clear.get(sid, 0) + 1
                if f._clear[sid] >= f.frames:
                    f.stable[sid] = None
                    del f._clear[sid]
                    continue
            closed[sid] = UNKNOWN_OBJECT
    return closed


def clearing(closed: Iterable[str], unknown: Iterable[str], counted: Iterable[str]) -> set[str]:
    """close_unknown 이 닫은 칸 중 이번에 비어 보여 빈칸이 되기를 기다리는 칸."""
    return (set(closed) & set(counted)) - set(unknown)


def _unsure_in_slots(
    unsure: Iterable[Detection],
    H,
    cam: sp.CameraModel,
    slot_map: Mapping[str, Mapping],
    max_height_mm: float,
) -> list[tuple[str, str]]:
    """뺀 검출 중 칸 안에 있을 수 있는 것 → [(검출 이름, 칸 ID)].

    높이를 모르므로 마스크 가운데 픽셀의 시선을 높이 0 ~ max_height_mm 사이 여러 점에서
    매트 위 (x, y) 로 옮겨, 하나라도 칸 안이면 그 칸에 있을 수 있다고 본다 (시차 때문에
    z=0 점 하나만 보면 칸 가장자리 조각을 놓친다). 수납칸은 조각 배정과 같은 여유까지 본다 — 확실할
    때 그 칸 조각이 될 자리면, 확실하지 않을 때 빈칸으로 보이면 안 된다 (Codex 12/13).
    """
    h = np.asarray(H, float)
    center = -cam.R.T @ np.asarray(cam.t, float).reshape(3)  # 카메라 위치 (mm)
    out = []
    for raw_id, _, mask in unsure:
        vs, us = np.nonzero(np.asarray(mask, bool))
        if not len(us):
            continue
        p = h @ np.array([us.mean(), vs.mean(), 1.0])
        if not abs(p[2]) > 1e-12:
            continue
        ground = np.array([p[0] / p[2], p[1] / p[2], 0.0])
        zs = np.linspace(0.0, max_height_mm, 7) if center[2] > max_height_mm else [0.0]
        pts = [center + (ground - center) * (center[2] - z) / center[2] for z in zs]
        hit = {sid for sid, s in slot_map.items() for q in pts if _near_slot(q[:2], s)}
        out += [(raw_id, sid) for sid in sorted(hit)]
    return out


# ---------------- 가림 ----------------
# 팔 · 손이 조각 일부를 가리면, 남은 모양에 맞춘 각도 · 위치는 엉뚱할 수 있다 (12/16 실물: 팔 2 가
# T 의 한 칸을 가려 -4° 를 -141° 로 읽고 비스듬히 집으려 함). 값은 그날 위 카메라 화면 14장에서
# 정함: 잘 보인 조각은 보인 비율 0.89 · 안 비율 0.82 이상, 틀리게 읽은 것은 보인 0.84 이하이거나
# 안 0.70 이하.
CLEAR_COVER = 0.87  # 맞춘 자세의 모양 중 마스크에 보인 비율
CLEAR_CONTAIN = 0.76  # 마스크 중 맞춘 모양 안에 든 비율
SPOT_CONTAIN = 0.90  # 가린 화면: 마스크가 기억한 모양 안에 이만큼 들면 안 움직인 것
SPOT_SEEN = 0.30  # 그때 기억한 모양 중 적어도 이만큼은 보여야 한다 (부스러기 · 헛것)
SPOT_GROW_PX = 2  # 마스크 테두리 흔들림


@dataclass(frozen=True)
class Sighting:
    """잘 보인 때의 자세와 그때 사진에 보여야 할 모양."""

    fit: sp.PieceFit
    shape: np.ndarray  # bool 마스크 (사진 크기)


def _share(mask: np.ndarray, other: np.ndarray) -> float:
    """other 중 mask 와 겹친 비율."""
    n = int(other.sum())
    return float((mask & other).sum()) / n if n else 0.0


def _grow(mask: np.ndarray, px: int) -> np.ndarray:
    out = mask.copy()
    for _ in range(px):
        wider = out.copy()
        wider[1:] |= out[:-1]
        wider[:-1] |= out[1:]
        wider[:, 1:] |= out[:, :-1]
        wider[:, :-1] |= out[:, 1:]
        out = wider
    return out


def flat_layers(cls: str) -> int:
    """기본 자세의 층수."""
    return sp.resting_postures(sp.SHAPES[cls])[canonical_index(cls)].layers


def look(
    mask, fit: sp.PieceFit, cam: sp.CameraModel, cube: float, seen: Sighting | None
) -> tuple[sp.PieceFit | None, Sighting | None, str]:
    """이 화면의 맞춤을 믿을지. → (쓸 자세 | None 각도 모름, 새로 기억할 것, 메모).

    - 잘 보임: 이 화면의 자세를 쓰고 기억한다.
    - 가렸지만 보이는 부분이 기억한 모양 안: 안 움직인 것 → 기억한 자세를 쓴다.
    - 둘 다 아니면 모른다 (가린 채 옮겼거나, 처음부터 가려 있었다).
    """
    mask = np.asarray(mask, bool)
    now = sp.render_mask(cam, fit.cells, fit.yaw_deg, fit.pose_mm[:2], cube, mask.shape)
    cover, contain = _share(mask, now), _share(now, mask)
    if cover >= CLEAR_COVER and contain >= CLEAR_CONTAIN:
        return fit, Sighting(fit, now), ""
    if seen is not None and seen.shape.shape == mask.shape:
        inside = _share(_grow(seen.shape, SPOT_GROW_PX), mask)
        if inside >= SPOT_CONTAIN and _share(mask, seen.shape) >= SPOT_SEEN:
            return seen.fit, None, f"가려짐 (보인 {cover:.2f}) → 앞서 잘 보인 값"
    return None, None, f"가려짐 (보인 {cover:.2f} · 안 {contain:.2f}), 기억한 값 없음 → 각도 모름"


def _camera(H, size: tuple[int, int]) -> tuple[sp.CameraModel | None, str | None]:
    """H → 카메라 모델. 못 쓰는 H(모양 · 값 이상, 특이 행렬, 초점 못 구함)면 (None, 이유)."""
    try:
        h = np.asarray(H, float)
        if h.shape != (3, 3) or not np.all(np.isfinite(h)):
            raise ValueError(f"H 모양 {h.shape} 또는 값이 이상함")
        with np.errstate(divide="ignore", invalid="ignore"):  # 0/0 은 아래 ValueError 로 잡힘
            return sp.CameraModel.from_homography(h, size), None
    except (ValueError, TypeError, np.linalg.LinAlgError) as e:
        return None, f"정면 카메라 보정(H)을 못 씀: {e}"


def build_world_state(
    rgb: np.ndarray | None,
    *,
    H,
    slots: Iterable,
    image_size: tuple[int, int] | None = None,
    segment: Segmenter | None = None,
    robots: Mapping | None = None,
    hands: Sequence[Mapping] = (),
    estop: bool = False,
    moving: bool = False,
    depth_mm: np.ndarray | None = None,
    empty_depth_mm: np.ndarray | None = None,
    slot_filter: SlotFilter | None = None,
    scene_id: str | None = None,
    timestamp: float | None = None,
    min_confidence: float = MIN_CONFIDENCE,
    cube_mm: float = CUBE_MM,
    step_deg: float = 6.0,
    shapes: Mapping | None = None,
    pairs: dict[str, str] | None = None,
    sights: dict[str, Sighting] | None = None,
    sides: ArmSides | None = None,
    moving_arms: Iterable[str] = (),
    side_off: bool = False,
    trust_flat: bool | None = None,
) -> VisionResult:
    """위 카메라 사진 한 장 → World State.

    H: 위 카메라 픽셀 → 작업대(D-16 12/03) mm. None · 못 쓰는 값이면 valid=False (이유는 notes).
    image_size: 보정한 사진 크기 (너비, 높이). 지금 사진과 다르면 H 를 못 믿어 valid=False.
    segment: rgb → [(조각 ID, 점수, 마스크)]. 안 주면 default_segmenter() (팀 모델).
    robots · hands · estop: 비전이 모르는 값 (interfaces 1장 RobotState · HandInfo dict).
    moving: 로봇이 움직이는 중에 찍은 사진이면 True → valid=False (interfaces 1장).
        robots 에 state="MOVING" 인 팔이 있어도 같다.
    depth_mm · empty_depth_mm: 같은 크기 uint16 mm. 둘 다 있으면 높이로 자세를 고른다.
        trust_flat 이면 depth_mm 만 있어도 조각 둘레 매트와 비교해 높이를 잰다.
    trust_flat: 조각이 기본 자세라고 믿고 맞춘다 (soma_pose.choose_flat, 결정 10).
        안 주면 grasp.yaml trust_flat.
    slot_filter: 연속 프레임에는 같은 것을 넘긴다 → 칸 상태를 3프레임 연속일 때만 바꾼다.
        이번 사진과 확정된 칸 상태가 다르면(바뀌는 중) valid=False 로 둔다 — 그동안은
        물건 위치와 칸이 어긋날 수 있어 계획 · 결과 확인에 쓰면 안 된다.
        안 넘기면 사진 한 장만 본 결과다 (새 필터의 첫 프레임과 같음).
    pairs: 같은 조각이 둘로 보일 때의 지난 판단. 안 주면 slot_filter 의 것 (slot_filter 를 따로 쓰는
        측면 도움만 넘긴다).
    sights: 조각 종류마다 잘 보인 때의 자세 (look). 안 주면 slot_filter 의 것. 여기에 갱신한다.
    sides: 넘기면 trusted_arms · unsettled_slots 도 낸다 (결정 1-3 · 1-4 · 2-1). valid 의 뜻은 같다.
    moving_arms: 찍을 때 움직이던 팔 (sides 와 함께). 그 팔 쪽만 못 믿는다: 3프레임 규칙을 세지
        않고, 반대쪽에 같은 종류가 있으면 이쪽 것은 objects 에서 뺀다 (unsure 로 센다).
    side_off: 측면 도움을 켜 두었는데 팔이 움직여 이 사진에는 못 썼다 (moving_arms 와 함께). 조각이
        있던 칸이 위에서 안 보여도 빈 것으로 세지 않는다 — 측면에서만 보이던 조각일 수 있다.
    """
    if pairs is None and slot_filter is not None:
        pairs = slot_filter.pairs
    if sights is None and slot_filter is not None:
        sights = slot_filter.sights
    if trust_flat is None:
        trust_flat = grasp_config.load().trust_flat
    trust_flat = trust_flat and shapes is None  # 기본 자세는 팀 조각 모양에만 있다
    t = time.time() if timestamp is None else timestamp
    notes: list[str] = []
    slot_map = {s["id"]: s for s in (_slot_dict(x) for x in slots)}
    robot_map = _robots(robots)
    objects: list[dict] = []
    fits: dict[str, sp.PieceFit] = {}

    cam = None
    if rgb is None:
        notes.append("카메라 사진 없음")
    elif H is None:
        notes.append("정면 카메라 보정(H) 없음")
    elif image_size and tuple(image_size) != (rgb.shape[1], rgb.shape[0]):
        notes.append(f"사진 크기 {rgb.shape[1]}x{rgb.shape[0]} ≠ 보정 크기 {tuple(image_size)}")
    else:
        cam, bad = _camera(H, (rgb.shape[1], rgb.shape[0]))
        if bad:
            notes.append(bad)
    valid = cam is not None
    arm_moving = sorted(a for a, r in robot_map.items() if r.get("state") == "MOVING")
    if moving or arm_moving:  # 보이는 것은 적되 계획 · 결과 확인에는 못 쓴다
        valid = False
        notes.append(f"로봇이 움직이는 중에 찍은 사진 {arm_moving or ''}".rstrip())
    trusted: list[str] = []
    off = set(moving_arms) | set(arm_moving)
    if sides is not None and cam is not None and not moving:
        # 어느 쪽 팔인지 모르는 팔이 움직이면 양쪽 다 못 믿는다
        trusted = [a for a in sides.arms if a not in off] if off <= set(sides.arms) else []
        if off and valid:
            valid = False
            notes.append(f"로봇이 움직이는 중에 찍은 사진 {sorted(off)}")
    partial = bool(trusted) and len(trusted) < 2

    def seen(sid: str) -> bool:
        """이 칸을 이번 사진으로 믿을 수 있나."""
        return valid or (bool(trusted) and sides.of(slot_map[sid]["center_mm"][0]) in trusted)

    fitted: dict[tuple[int, str], sp.PieceFit | None] = {}  # (마스크, 종류) → 맞춘 자세
    lifted: dict = {}  # 잰 높이가 어느 자세보다도 높은 검출 → 그 높이 (mm)

    def on_trusted(det: Detection) -> bool:
        """검출이 믿는 쪽에 있나 (맞춘 조각 가운데로). 못 맞추면 마스크 가운데의 바닥 자리로."""
        mask, cls = det[2], _cls(det[0])
        got = fit_mask(mask, cls) if cls in (shapes or sp.SHAPES) else None
        if got is not None:
            return sides.of(got.pose_mm[0]) in trusted
        vs, us = np.nonzero(np.asarray(mask, bool))
        if not len(us):
            return True
        p = np.asarray(H, float) @ np.array([us.mean(), vs.mean(), 1.0])
        return not abs(p[2]) > 1e-12 or sides.of(p[0] / p[2]) in trusted

    blind: list[Detection] = []  # 뺀 검출 중 칸 안이면 이 사진을 못 쓰는 것
    lost: list[Detection] = []  # 뺀 검출 중 그 칸만 '모름' 으로 두는 것 (애매함 · 둘 중 진 것)
    unknown: set[str] = set()
    masks: dict[str, np.ndarray] = {}
    ask: dict[str, list[dict]] = {}
    if cam is not None:
        try:
            dets = (segment or default_segmenter())(rgb)
        except Exception as e:  # 모델 · 장치 문제도 화면이 멈추지 않게 이유만 남긴다
            dets = []
            valid, trusted = False, []
            notes.append(f"조각 분할 실패: {type(e).__name__}: {e}")

        def fit_mask(mask, cls: str) -> sp.PieceFit | None:
            key = (id(mask), cls)  # 마스크는 dets 가 들고 있어 id 가 겹치지 않는다
            if key not in fitted:
                got = sp.fit_piece_image(mask, cls, cam, cube_mm, shapes, step_deg)
                height = None
                if got and depth_mm is not None and empty_depth_mm is not None:
                    height = sp.depth_height_mm(depth_mm, empty_depth_mm, mask)
                elif got and depth_mm is not None and trust_flat:
                    skip = np.any([np.asarray(d[2], bool) for d in dets], axis=0)
                    height = sp.mat_height_mm(depth_mm, mask, skip, float(cam.center()[2]))
                if not got:
                    fitted[key] = None
                elif trust_flat:
                    fitted[key] = sp.choose_flat(got, canonical_index(cls), height, cube_mm)
                    if sp.too_high(got, height, cube_mm):
                        lifted[key] = height
                else:
                    fitted[key] = sp.choose_by_height(got, height)
            return fitted[key]

        pieces: list[dict] = []
        certain: list[Detection] = []  # 점수가 기준 이상 (위치를 못 구했거나 모르는 종류도)
        vague: list[Detection] = []
        for det in sorted(dets, key=lambda d: -d[1]):
            raw_id, score, mask = det
            cls, score = _cls(raw_id), float(score)
            if score < min(VAGUE_MIN, min_confidence):
                notes.append(f"{raw_id} 점수 {score:.2f} < {min_confidence} → 뺌")
                blind.append(det)
                continue
            if cls not in (shapes or sp.SHAPES):
                notes.append(f"{raw_id}: 모양을 모르는 종류 → 뺌")
                blind.append(det)
                certain.append(det)
                continue
            if score < min_confidence:
                vague.append(det)
                continue
            certain.append(det)
            got = fit_mask(mask, cls)
            if got is None:
                notes.append(f"{raw_id}: 마스크가 너무 작아 위치를 못 구함 → 뺌")
                blind.append(det)
                continue
            pieces.append({"cls": cls, "score": score, "fit": got, "det": det})
        if partial:  # 움직이는 팔 쪽의 헛것이 반대쪽 조각의 확정 · 이름 · 판단을 바꾸지 않게
            here = [on_trusted(d) for d in vague]
            more, lost = confirm_vague(
                [d for d, x in zip(vague, here, strict=True) if x],
                [d for d in certain if on_trusted(d)],
                fit_mask,
                notes,
            )
            got, left = confirm_vague(
                [d for d, x in zip(vague, here, strict=True) if not x], certain, fit_mask, notes
            )
            pieces += more + got
            lost += left
            mine = [on_trusted(p["det"]) for p in pieces]
            ok = {p["cls"] for p, x in zip(pieces, mine, strict=True) if x}
            ghost = [not x and p["cls"] in ok for p, x in zip(pieces, mine, strict=True)]
            lost += [p["det"] for p, x in zip(pieces, ghost, strict=True) if x]
            pieces = [p for p, x in zip(pieces, ghost, strict=True) if not x]
        else:
            more, lost = confirm_vague(vague, certain, fit_mask, notes)
            pieces += more
        pieces, dropped, ask = narrow_same(pieces, notes, pairs)
        lost += dropped
        # 애매한 것끼리 비슷하면 어느 쪽도 확정하지 않는다 (확실한 것과는 섞이지 않는다)
        open_ = [p["score"] < min_confidence and p["cls"] in ask for p in pieces]
        lost += [p["det"] for p, x in zip(pieces, open_, strict=True) if x]
        pieces = [p for p, x in zip(pieces, open_, strict=True) if not x]
        _number(pieces)
        for p in pieces:  # 점수 높은 순 그대로 (칸 하나에 둘이면 높은 쪽)
            fit, oid = p["fit"], p["id"]
            masks[oid] = p["det"][2]
            yaw = fit.yaw_deg
            high = lifted.get((id(p["det"][2]), p["cls"]))
            occluded = False
            # 깊이로 재서 서 있는 자세를 고른 것은 그대로 둔다 (집기는 높이로 거절). 깊이 없이
            # 윤곽만으로 고른 서 있는 자세는 가려서 잘못 맞춘 것일 수 있어 본다
            stood = depth_mm is not None and fit.layers != flat_layers(p["cls"])
            stood = stood and trust_flat
            if high is None and not stood:  # 가린 화면이면 기억한 자세로 · 없으면 모름
                before = None if sights is None else sights.get(p["cls"])
                used, keep, why = look(p["det"][2], fit, cam, cube_mm, before)
                if why:
                    notes.append(f"{oid}: {why}")
                if used is None:
                    occluded = True
                else:
                    fit, yaw = used, used.yaw_deg
                    # 믿는 화면에서 본 것만 기억 (움직이는 팔 쪽의 공중 조각을 남기지 않게)
                    trust = valid or (bool(trusted) and sides.of(fit.pose_mm[0]) in trusted)
                    if keep is not None and sights is not None and trust:
                        sights[p["cls"]] = keep
            if high is not None:  # 매트 위에 놓인 자세가 아니다 — 높이도 자리도 못 믿는다
                yaw = None
                notes.append(f"{oid}: 잰 높이 {high:.0f}mm 가 어느 자세보다도 높음 → 각도 모름")
            elif occluded:
                yaw = None
            elif fit.iou < FIT_IOU_MIN:
                yaw = None
                notes.append(f"{oid}: 실루엣 겹침 {fit.iou:.2f} < {FIT_IOU_MIN} → 각도 모름")
            else:
                fits[oid] = fit
            objects.append(
                {
                    "id": oid,
                    "cls": p["cls"],
                    # 확정한 애매한 검출은 기준값으로 적는다 (원래 점수는 notes). 낮은 값 그대로면
                    # Gate · 정리가 "안 보임" 으로 읽는다.
                    "confidence": round(max(p["score"], min_confidence), 3),
                    "pose_mm": [float(v) for v in fit.pose_mm],
                    "yaw_deg": yaw,
                    "slot_id": None,
                }
            )
        # 뺀 검출이 칸 안에 있으면 그 칸이 빈칸으로 보여 Gate 가 목적지로 고를 수 있다.
        # 애매해서 뺀 것은 그 칸만 모름으로, 그 밖의 것은 이 사진을 계획에 쓰지 않는다.
        for raw_id, sid in _unsure_in_slots(blind, H, cam, slot_map, 3 * cube_mm):
            if seen(sid):  # 어차피 못 믿는 쪽이 아니면 사진 전체를 못 믿는다
                trusted = []
            valid = False
            notes.append(f"{sid} 칸에 확실하지 않은 검출 {raw_id} → 칸이 빈지 몰라 valid=False")
        unknown = {sid for _, sid in _unsure_in_slots(lost, H, cam, slot_map, 3 * cube_mm)}
        ask = {
            cls: [
                {
                    "id": p.get("id"),  # 확정하지 않은 것은 번호가 없다
                    "pose_mm": [float(v) for v in p["fit"].pose_mm],
                    "slot_id": slot_of(p["fit"].pose_mm, slot_map),
                    "confidence": round(p["score"], 3),
                }
                for p in group
            ]
            for cls, group in ask.items()
        }

    # 모르는 칸은 칸 배정 · 3프레임 규칙에서 뺀다 (빈칸으로 세지 않게). 확정한 조각이 있으면 그대로.
    all_slots = slot_map
    counted = {sid for sid in slot_map if seen(sid)}  # 이번 사진으로 3프레임 규칙을 셀 칸
    held: set[str] = set()  # 측면을 못 써서 비었는지 모르는 칸
    if sides is not None and slot_filter is not None:
        if off:  # 움직인 팔 쪽은 연속을 끊는다 (반대쪽을 믿든 못 믿든)
            far = {sid for sid, q in slot_map.items() if sides.of(q["center_mm"][0]) in off}
            slot_filter.forget(far if off <= set(sides.arms) else slot_map)
        if side_off and off:
            full = {slot_of(o["pose_mm"], slot_map) for o in objects}
            wait = slot_filter.waiting | set(slot_filter._cand)
            held = {
                s for s in counted - full if s in wait or slot_filter.stable.get(s, s) is not None
            }
            slot_filter.forget(held)
            counted -= held
    closed = close_unknown(slot_map, unknown, objects, slot_filter, counted)
    unsettled = [s for s in all_slots if s in held or s in clearing(closed, unknown, counted)]
    slot_map = {sid: q for sid, q in all_slots.items() if sid not in closed}

    # 칸 배정 (이번 사진 그대로) → 3프레임 규칙
    raw, two = assign_slots(objects, slot_map)
    notes += two
    pending: list[str] = []
    if slot_filter is None:
        occupied = raw
    else:  # 못 믿는 사진 · 못 믿는 쪽 칸은 세지 않는다
        occupied = {sid: slot_filter.stable.get(sid) for sid in raw if sid not in counted}
        # 세는 칸을 뒤에: 같은 조각이 옛 칸에도 남아 있으면 지금 본 칸을 slot_id 로 쓴다
        occupied |= slot_filter.update({sid: raw[sid] for sid in raw if sid in counted})
        pending = [sid for sid in raw if sid in counted and occupied[sid] != raw[sid]]
        if pending:
            valid = False
            notes.append(f"칸 상태 바뀌는 중 {pending} (3프레임 규칙) → 확정될 때까지 valid=False")
    for sid, oid in occupied.items():
        slot_map[sid]["occupied_by"] = oid
    where = {oid: sid for sid, oid in occupied.items() if oid}
    for o in objects:
        o["slot_id"] = where.get(o["id"])

    slot_map = all_slots
    for sid, name in closed.items():
        slot_map[sid]["occupied_by"] = name
    if closed:
        notes.append(f"정체 모를 물건이 있는 칸 {sorted(closed)} → 그 칸만 찬 것으로 둠")

    world = {
        "scene_id": scene_id or f"frame_{int(t * 1000) % 1_000_000_000:09d}",
        "timestamp": float(t),
        "objects": objects,
        "slots": slot_map,
        "robots": robot_map,
        "hands": [dict(h) for h in hands],
        # 참고용 값 (interfaces 1장). 로봇 구역에 보인 손이 있으면 True
        "safety": {
            "estop": bool(estop),
            "human_in_zone": any(h.get("zone") == "robot" for h in hands),
        },
        "valid": bool(valid),
    }
    if sides is not None:
        world["trusted_arms"] = list(trusted)
        world["unsettled_slots"] = [s for s in all_slots if s in pending or s in unsettled]
    WorldState.from_dict(world)  # interfaces 1장 형식인지 여기서 확인 (틀리면 바로 에러)
    return VisionResult(world, fits, notes, len(blind) + len(lost), unknown, masks, ask)
