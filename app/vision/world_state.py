"""위 카메라 사진 → World State (interfaces.md 1장 dict) — Issue #14.

흐름 (사진 한 장)
  1. 소마 조각 분할: 팀 YOLO26n-seg (backend.soma_segmentation, #7) → (조각 ID, 점수, 마스크)
  2. 점수가 기준(0.6, interfaces 1장) 미만이면 뺀다. 뺀 검출이 칸 안에 있으면 그 칸이 빈지
     몰라 valid=False (빈칸으로 보고 Gate 가 그 칸에 놓지 않게).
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

ROOT = Path(__file__).resolve().parents[2]
CUBE_MM = 25.0  # 소마큐브 한 칸 (pick_place.CUBE_MM 과 같음)
MIN_CONFIDENCE = 0.6  # interfaces.md 1장 '임시 0.6' = config/safety.yaml confidence_min
STABLE_FRAMES = 3  # 칸 상태를 바꾸려면 몇 프레임 연속 같아야 하나 (interfaces.md 1장)
FIT_IOU_MIN = 0.5  # 실루엣이 이보다 안 맞으면 각도를 모른다고 둔다 (yaw_deg=None → 집지 않음)
# 12/03 작업대 좌표의 마커 중심 (PR #141 config/camera_calibration.yaml, D-16)
D16_MARKERS = {0: (555.0, 395.0), 1: (25.0, 395.0), 2: (25.0, 25.0), 3: (555.0, 25.0)}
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
        _d16_markers(cam.get("markers_mm")) and cam.get("image_size")
    ):
        # 팀 파일이 12/03 좌표여도 그 전에 저장한 옛 좌표 H 일 수 있다. 어느 마커 좌표 ·
        # 화면 크기로 맞췄는지 적혀 있고 12/03 좌표인 값만 받는다.
        return (
            "정면 카메라 보정이 '이 PC' 값이라 어느 좌표로 맞췄는지 확인할 수 없음 "
            "→ 설정 탭 [다시 맞추기] 또는 table_calib.reset_local('top') 으로 지우고 팀 값 사용"
        )
    centers = (cfg.get("markers") or {}).get("centers_mm") or {}
    for i, want in D16_MARKERS.items():
        got = centers.get(i, centers.get(str(i)))
        if got is None or np.hypot(got[0] - want[0], got[1] - want[1]) > 1.0:
            return (
                f"보정 파일의 마커 {i} 자리 {got} 가 12/03 작업대 좌표 {want} 와 다름 "
                "(옛 좌표의 H 로 보임 → PR #141 보정 필요)"
            )
    return None


def _d16_markers(centers: Mapping | None) -> bool:
    """보정에 쓴 마커 좌표 4개가 12/03 작업대 좌표와 같은가 (1mm 안)."""
    for i, want in D16_MARKERS.items():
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

    def update(self, raw: Mapping[str, str | None]) -> dict[str, str | None]:
        out = {}
        for sid, now in raw.items():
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


# ---------------- 결과 ----------------
@dataclass
class VisionResult:
    world: dict  # interfaces.md 1장 World State dict
    fits: dict[str, sp.PieceFit] = field(default_factory=dict)  # 물건 ID → 맞춘 자세
    notes: list[str] = field(default_factory=list)  # 사람이 볼 이유 (valid=False · 뺀 조각 등)
    # 무엇인지 확실하지 않아 objects 에서 뺀 검출 수 (칸 밖 포함) — 0 이 아니면 거기 물체가 더 있다
    unsure: int = 0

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


def _unsure_in_slots(
    unsure: Iterable[tuple[str, np.ndarray]],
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
    for raw_id, mask in unsure:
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
) -> VisionResult:
    """위 카메라 사진 한 장 → World State.

    H: 위 카메라 픽셀 → 작업대(D-16 12/03) mm. None · 못 쓰는 값이면 valid=False (이유는 notes).
    image_size: 보정한 사진 크기 (너비, 높이). 지금 사진과 다르면 H 를 못 믿어 valid=False.
    segment: rgb → [(조각 ID, 점수, 마스크)]. 안 주면 default_segmenter() (팀 모델).
    robots · hands · estop: 비전이 모르는 값 (interfaces 1장 RobotState · HandInfo dict).
    moving: 로봇이 움직이는 중에 찍은 사진이면 True → valid=False (interfaces 1장).
        robots 에 state="MOVING" 인 팔이 있어도 같다.
    depth_mm · empty_depth_mm: 같은 크기 uint16 mm. 둘 다 있으면 높이로 자세를 고른다.
    slot_filter: 연속 프레임에는 같은 것을 넘긴다 → 칸 상태를 3프레임 연속일 때만 바꾼다.
        이번 사진과 확정된 칸 상태가 다르면(바뀌는 중) valid=False 로 둔다 — 그동안은
        물건 위치와 칸이 어긋날 수 있어 계획 · 결과 확인에 쓰면 안 된다.
        안 넘기면 사진 한 장만 본 결과다 (새 필터의 첫 프레임과 같음).
    """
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

    unsure: list[tuple[str, np.ndarray]] = []  # 뺀 검출 (objects 에는 안 넣음)
    if cam is not None:
        try:
            dets = (segment or default_segmenter())(rgb)
        except Exception as e:  # 모델 · 장치 문제도 화면이 멈추지 않게 이유만 남긴다
            dets = []
            valid = False
            notes.append(f"조각 분할 실패: {type(e).__name__}: {e}")
        pieces: list[dict] = []
        for raw_id, score, mask in sorted(dets, key=lambda d: -d[1]):
            cls, score = _cls(raw_id), float(score)
            if score < min_confidence:
                notes.append(f"{raw_id} 점수 {score:.2f} < {min_confidence} → 뺌")
                unsure.append((raw_id, mask))
                continue
            if cls not in (shapes or sp.SHAPES):
                notes.append(f"{raw_id}: 모양을 모르는 종류 → 뺌")
                unsure.append((raw_id, mask))
                continue
            got = sp.fit_piece_image(mask, cls, cam, cube_mm, shapes, step_deg)
            if not got:
                notes.append(f"{raw_id}: 마스크가 너무 작아 위치를 못 구함 → 뺌")
                unsure.append((raw_id, mask))
                continue
            height = None
            if depth_mm is not None and empty_depth_mm is not None:
                height = sp.depth_height_mm(depth_mm, empty_depth_mm, mask)
            pieces.append({"cls": cls, "score": score, "fit": sp.choose_by_height(got, height)})
        _number(pieces)
        for p in pieces:  # 점수 높은 순 그대로 (칸 하나에 둘이면 높은 쪽)
            fit, oid = p["fit"], p["id"]
            yaw = fit.yaw_deg
            if fit.iou < FIT_IOU_MIN:
                yaw = None
                notes.append(f"{oid}: 실루엣 겹침 {fit.iou:.2f} < {FIT_IOU_MIN} → 각도 모름")
            else:
                fits[oid] = fit
            objects.append(
                {
                    "id": oid,
                    "cls": p["cls"],
                    "confidence": round(p["score"], 3),
                    "pose_mm": [float(v) for v in fit.pose_mm],
                    "yaw_deg": yaw,
                    "slot_id": None,
                }
            )
        # 뺀 검출이 칸 안에 있으면 그 칸이 빈칸으로 보여 Gate 가 목적지로 고를 수 있다
        # → objects 에는 넣지 않되 (interfaces 1장) 이 사진은 계획에 쓰지 않는다.
        for raw_id, sid in _unsure_in_slots(unsure, H, cam, slot_map, 3 * cube_mm):
            valid = False
            notes.append(f"{sid} 칸에 확실하지 않은 검출 {raw_id} → 칸이 빈지 몰라 valid=False")

    # 칸 배정 (이번 사진 그대로) → 3프레임 규칙
    raw, two = assign_slots(objects, slot_map)
    notes += two
    if slot_filter is None:
        occupied = raw
    elif not valid:  # 못 믿는 사진은 세지 않는다
        occupied = {sid: slot_filter.stable.get(sid) for sid in raw}
    else:
        occupied = slot_filter.update(raw)
        pending = [sid for sid in raw if occupied[sid] != raw[sid]]
        if pending:
            valid = False
            notes.append(f"칸 상태 바뀌는 중 {pending} (3프레임 규칙) → 확정될 때까지 valid=False")
    for sid, oid in occupied.items():
        slot_map[sid]["occupied_by"] = oid
    where = {oid: sid for sid, oid in occupied.items() if oid}
    for o in objects:
        o["slot_id"] = where.get(o["id"])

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
    WorldState.from_dict(world)  # interfaces 1장 형식인지 여기서 확인 (틀리면 바로 에러)
    return VisionResult(world, fits, notes, len(unsure))
