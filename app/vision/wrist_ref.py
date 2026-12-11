"""손목으로 고쳐 잡기의 비전 계산: 정답 사진 세트 · 칸 배치 맞추기 · 보는/집을 자리 · 손목 마스크.

효신 님 spike (`spikes/wrist_grasp_flow.py` · `wrist_align_check.py` · `wrist_ruler_ui.py` ·
`soma_table_check.py`, PR #185) 에서 계산만 옮겨 왔다
(설계 docs/plan/proposals/2026-12-07_wrist-grasp-auto.md 6절 · Q6 나).
spike 는 시험 도구로 남기고, 앞으로 고치는 것은 이 파일만 한다.
같은 입력이면 spike 와 같은 숫자가 나와야 한다 (tests/test_wrist_ref_app.py).

여기서 하지 않는 것
- 팔 · 카메라를 열지 않는다. 사진(RGB)과 마스크 · 숫자만 받는다 (AGENTS.md 3 · 4번).
- 위 · 옆 카메라 3D 맞춤 (`find_from_cameras`) 은 옮기지 않는다.
  조각 자리는 World State 에서 받는다.
  그래서 위 카메라 보정(H)도 여기서 쓰지 않는다 (spike `H_TABLE` 의 12/02 옛 값을 옮기지 않음).
- 사진 1장 → 고칠 양 (`align_step`) · IK · 범위 검사는 `app/skills/wrist_grasp.py` 쪽이다.

좌표: 매트(작업대) mm, 각도는 반시계 + (°).
θ · t 는 "정답 조각 칸 배치를 θ 돌리고 t 옮기면 지금 조각"이다.
"""

from __future__ import annotations

import itertools
import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app.vision import wrist_align as wa

ROOT = Path(__file__).resolve().parents[2]
REF_DIR = ROOT / "config" / "calibration" / "wrist_ref"  # 정답 세트 .npz (설계 3절)
DEVICES = ROOT / "config" / "devices.yaml"

CUBE = 25.0
MATCH_RMS_MM = 6.0  # 지금 칸 배치가 정답 조각과 이보다 다르면 다른 조각 · 뒤집힘으로 본다
TIE_MM = 1e-6  # match_footprint: rms 차이가 이 안이면 똑같이 맞는 것으로 본다 (대칭 조각)
TIE_DEG = 1e-6  # 그때 |θ| 차이가 이 안이면 같은 크기로 본다
MAX_OPEN_MM = CUBE + 5  # 집게 최대 벌림 (soma_codex.top_layer_grasp 와 같음)
# 모델 상자를 이만큼 넓혀 마스크를 자른다. 12/07 효신 님 실물: 손목 사진은 조각이 가까워 상자가
# 조각 끝보다 41~104px 짧게 나왔고, 0.5 에서 17장 중 16장이 끝까지 덮임.
# 넓혀서 섞인 배경은 largest_blob 이 버린다.
BOX_GROW = 0.5
# 조각 밖 살색이 사진의 이만큼 넘으면 손이 있다고 본다 (12/07 실물 10장: 손 4.8~13%, 없음 0~0.6%).
HAND_MAX = 0.02


# ---------------- 정답 세트 ----------------
@dataclass(frozen=True)
class RefSet:
    """정답 사진과, 그때 조각 · 집게 자리 (매트 mm)."""

    ref: wa.WristRef
    g_ref: np.ndarray  # 정답 사진 때 실제 집게 끝 (x, y, z) — 실제 관절 fk
    foot: np.ndarray  # 정답 조각 칸 가운데 (N, 2)
    grasp: np.ndarray  # 정답 조각에서 집을 칸 가운데 (x, y)
    grasp_yaw: float  # 그 칸을 집을 때 닫히는 방향 (°)
    view_yaw: float  # 정답 사진 때 닫히는 방향 (°, 명령값)
    view_z: float  # 정답 사진 때 명령한 높이 (mm)
    arm: str
    piece: str
    # 정답 촬영 때 값 (설계 6절: 코드 상수로 두지 않고 세트 파일에 둔다). spike 파일에는 없어 None.
    view_seed: tuple[float, ...] | None = None  # 보는 자세 IK 씨앗 관절 (spike ARM_SEED)
    corner: tuple[float, float] | None = None  # 정답 조각 모서리 A 자리 (spike CORNER0)
    # 정답 조각의 바닥 자세 번호 (soma_pose.resting_postures). spike 세트는 0번뿐이라 없으면 0.
    # 자세가 달라도 위에서 본 칸 배치가 같은 경우가 있어 (P 0·1, L 3·4, T 1·2, V 1·2) 따로 확인한다.
    posture: int = 0


def ref_path(arm: str, piece: str, folder: Path = REF_DIR) -> Path:
    """조각 세트 파일 `<팔>_<조각>.npz` (설계 Q4)."""
    return Path(folder) / f"{arm}_{piece}.npz"


def j_path(arm: str, layer: int, folder: Path = REF_DIR) -> Path:
    """(팔, 층 높이) 마다 하나인 J · k_yaw 파일 `<팔>_J_<층>.npz` (설계 Q4 나)."""
    return Path(folder) / f"{arm}_J_{layer}.npz"


def save_j(path: Path, J: np.ndarray, k_yaw: float) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(path, J=np.asarray(J, float), k_yaw=float(k_yaw))


def save_ref(rs: RefSet, path: Path, j_name: str | None = None) -> None:
    """정답 세트 저장. j_name 이 없으면 spike 와 같은 한 파일 (J · k_yaw 포함).

    j_name 을 주면 J · k_yaw 는 넣지 않고 같은 폴더의 `<j_name>.npz` (save_j) 를 쓴다고 적는다.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = {
        "grasp_yaw": rs.grasp_yaw,
        "view_yaw": rs.view_yaw,
        "view_z": rs.view_z,
        "arm": rs.arm,
        "piece": rs.piece,
        "posture": rs.posture,
    }
    if rs.view_seed is not None:
        meta["view_seed"] = [float(v) for v in rs.view_seed]
    if rs.corner is not None:
        meta["corner"] = [float(v) for v in rs.corner]
    arrays = {"mask": rs.ref.mask, "g_ref": rs.g_ref, "foot": rs.foot, "grasp": rs.grasp}
    if j_name is None:
        arrays |= {"J": rs.ref.J, "k_yaw": rs.ref.k_yaw}
    else:
        meta["j_name"] = j_name
    np.savez_compressed(path, **arrays, meta=json.dumps(meta))


def load_ref(path: Path) -> RefSet:
    """정답 세트 읽기. spike `save_ref` 파일과 J 를 따로 둔 파일 둘 다 읽는다."""
    path = Path(path)
    with np.load(path) as d:
        m = json.loads(str(d["meta"]))
        arr = {k: d[k] for k in d.files if k != "meta"}
    if "J" in arr:
        J, k_yaw = arr["J"], float(arr["k_yaw"])
    elif m.get("j_name"):
        with np.load(path.parent / f"{m['j_name']}.npz") as j:
            J, k_yaw = j["J"], float(j["k_yaw"])
    else:
        raise ValueError(f"{path}: J 가 없고 쓸 J 파일 이름(j_name)도 없습니다")
    seed = m.get("view_seed")
    corner = m.get("corner")
    return RefSet(
        wa.WristRef(arr["mask"].astype(bool), J, k_yaw),
        arr["g_ref"],
        arr["foot"],
        arr["grasp"],
        m["grasp_yaw"],
        m["view_yaw"],
        m["view_z"],
        m["arm"],
        m["piece"],
        tuple(seed) if seed is not None else None,
        tuple(corner) if corner is not None else None,
        int(m.get("posture", 0)),
    )


# ---------------- 조각 칸 배치 ----------------
def rot(deg: float) -> np.ndarray:
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return np.array([[c, -s], [s, c]])


def wrap90(deg: float) -> float:
    """닫히는 방향은 180° 돌려도 같다 → (-90, 90]. 앞뒤로 닫힘은 +90."""
    return -((-deg + 90.0) % 180.0 - 90.0)


def wrap180(deg: float) -> float:
    return (deg + 180.0) % 360.0 - 180.0


def cell_centers(cells, yaw_deg: float, center_xy) -> np.ndarray:
    """칸 가운데 (N, 2). soma_pose 와 같은 방식으로 놓는다 (center = 칸 무게중심).

    World State 의 조각 (자세 칸 · yaw · 무게중심) 을 그대로 넣으면
    match_footprint 의 '지금 배치' 다.
    """
    from app.vision import soma_pose as sp

    return sp._cube_corners(cells, yaw_deg, tuple(center_xy), CUBE).mean(axis=1)[:, :2]


def piece_center_from_corner(piece: str, corner_xy, yaw_deg: float = 0.0) -> np.ndarray:
    """모서리 A 를 이 자리에 둘 때 칸 무게중심 (바닥 자세 0번, yaw 0 은 SHAPES 그대로)."""
    from app.skills.grasp import SHAPES
    from app.vision import soma_pose as sp

    cells = sp.resting_postures(SHAPES[piece])[0].cells
    boxes = sp._cube_corners(cells, yaw_deg, (0.0, 0.0), CUBE).reshape(-1, 3)
    bottom = boxes[boxes[:, 2] == 0]
    a = bottom[np.argmin(bottom[:, 0] + bottom[:, 1])]
    return np.asarray(corner_xy, float) - a[:2]


def ref_footprint(piece: str, corner_xy, yaw_deg: float = 0.0):
    """모서리 A 를 corner 에 둔 바닥 자세 0번 → (칸들, 칸 가운데 (N, 2), 무게중심)."""
    from app.skills.grasp import SHAPES
    from app.vision import soma_pose as sp

    cells = sp.resting_postures(SHAPES[piece])[0].cells
    center = piece_center_from_corner(piece, corner_xy, yaw_deg)
    return cells, cell_centers(cells, yaw_deg, center), center


def match_footprint(foot_ref: np.ndarray, foot_now: np.ndarray) -> tuple[float, np.ndarray, float]:
    """정답 칸 배치를 돌리고(θ) 옮겨(t) 지금 배치에 맞춤 → (θ°, t, 남는 차이 rms mm).

    칸 짝은 모든 순서를 해 본다 (칸 4개 → 24가지). 거울상(뒤집힌 조각)은 돌리기만으로 안 맞아
    rms 가 크다. 칸 수가 다르면 rms = inf.

    대칭인 조각 (눕힌 Z 는 180° 돌려도 같음) 은 똑같이 맞는 θ 가 여럿이다. spike 는 칸 순서에 따라
    아무거나 골랐지만 (12/07 Codex), 여기서는 |θ| 가 가장 작은 것 = 손목이 정답 사진 때 방향에
    가장 가까운 것을 고른다 (|θ| 가 같으면 + 쪽). 대칭이 아니면 spike 와 같은 값이다.
    """
    a, b = np.asarray(foot_ref, float), np.asarray(foot_now, float)
    if a.shape != b.shape:
        return 0.0, np.zeros(2), math.inf
    best = (0.0, np.zeros(2), math.inf)
    for perm in itertools.permutations(range(len(b))):
        bb = b[list(perm)]
        ca, cb = a.mean(0), bb.mean(0)
        h = (a - ca).T @ (bb - cb)
        th = math.atan2(h[0, 1] - h[1, 0], h[0, 0] + h[1, 1])
        r = rot(math.degrees(th))
        t = cb - r @ ca
        rms = float(np.sqrt(((a @ r.T + t - bb) ** 2).sum(1).mean()))
        deg = math.degrees(th)
        if rms < best[2] - TIE_MM or (rms <= best[2] + TIE_MM and _smaller_turn(deg, best[0])):
            best = (deg, t, rms)
    return best


def _smaller_turn(deg: float, than: float) -> bool:
    """똑같이 맞을 때 deg 를 고르나: |θ| 가 작은 것, TIE_DEG 안에서 같으면 (±90 · ±180) + 쪽.

    ±90° 는 부동소수점 오차로 |θ| 가 조금씩 달라져 칸 순서에 따라 갈렸다 (12/07 Codex 재검토).
    """
    a, b = abs(wrap180(deg)), abs(wrap180(than))
    if a < b - TIE_DEG:
        return True
    return a <= b + TIE_DEG and wrap180(deg) > wrap180(than) + TIE_DEG


def match_ref(
    rs: RefSet, piece: str, posture: int, foot_now: np.ndarray
) -> tuple[float, np.ndarray, float]:
    """지금 조각 (World State 의 조각 · 자세 · 칸 가운데) 을 정답 세트에 맞춤 → (θ°, t, rms mm).

    조각이나 바닥 자세가 세트와 다르면 rms = inf (칸 배치만으로는 자세를 구분 못 할 때가 있음).
    rms 가 MATCH_RMS_MM 보다 크면 쓰는 쪽이 '정답 사진 없음' 으로 처리한다.
    """
    if piece != rs.piece or int(posture) != rs.posture:
        return 0.0, np.zeros(2), math.inf
    return match_footprint(rs.foot, foot_now)


# ---------------- 보는 자리 · 집을 자리 ----------------
def ref_grasp(piece: str, corner_xy) -> tuple[np.ndarray, float]:
    """정답 조각에서 집을 칸: plan_grasps 의 첫 후보 (무게중심에 가까운 순) → (x, y), 닫힘 방향."""
    from app.skills.grasp import plan_grasps

    cells, _, center = ref_footprint(piece, corner_xy)
    gs = plan_grasps(cells, tuple(center), 0.0, CUBE, MAX_OPEN_MM)
    if not gs:
        raise ValueError(f"{piece}: 집을 자리가 없습니다")
    return np.array(gs[0].center_mm[:2]), wrap90(float(gs[0].yaw_deg))


# 반올림은 spike 와 같게 둔다 (같은 입력 → 같은 숫자). 팔 명령값이라 0.01 · 0.1mm 아래는 의미 없다.
def view_target(rs: RefSet, theta: float, t: np.ndarray) -> dict:
    """찾은 조각 자세 (θ, t) → 정답 사진과 같아 보일 집게 자리 (명령 높이 · 방향)."""
    xy = rot(theta) @ rs.g_ref[:2] + t
    return {
        "x": round(float(xy[0]), 2),
        "y": round(float(xy[1]), 2),
        "z": rs.view_z,
        "yaw": round(wrap180(rs.view_yaw + theta), 2),
    }


def grasp_from(rs: RefSet, theta: float, t: np.ndarray) -> dict:
    """조각 자세 (θ, t) → 집을 칸 가운데 (x, y) 와 닫힘 방향."""
    xy = rot(theta) @ rs.grasp + t
    return {
        "x": round(float(xy[0]), 1),
        "y": round(float(xy[1]), 1),
        "yaw": round(wrap90(rs.grasp_yaw + theta), 1),
    }


# ---------------- 손목 마스크 ----------------
def seg_model(devices_path: Path = DEVICES) -> tuple[Path, str]:
    """분할 모델 (.xml) 과 추론 장치. config/devices.yaml 의 models.soma_seg · inference.soma_seg.

    추론 장치 키가 없으면 CPU (World State · spike 와 같음, D-17).
    """
    import yaml

    cfg = yaml.safe_load(Path(devices_path).read_text(encoding="utf-8")) or {}
    folder = Path(cfg["models"]["soma_seg"])
    folder = folder if folder.is_absolute() else ROOT / folder
    xml = next(iter(sorted(folder.glob("*.xml"))), None) if folder.is_dir() else folder
    if xml is None or not xml.exists():
        raise FileNotFoundError(f"소마 분할 모델 없음: {folder}")
    device = (cfg.get("inference") or {}).get("soma_seg", "CPU")
    return xml, device


def largest_blob(m: np.ndarray) -> np.ndarray:
    """가장 큰 덩어리만 남긴다. 12/07: 집게 끝(노란 손가락)이 조각 영역에 작게 섞여 들어옴.
    집게는 사진 속에서 늘 같은 자리라, 남겨 두면 어긋남을 0 쪽으로 끌어당긴다."""
    import cv2

    n, lab, st, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=8)
    if n <= 2:
        return m.astype(bool)
    return lab == 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))


def all_masks(
    rgb: np.ndarray, model: tuple[Path, str] | None = None
) -> list[tuple[str, float, np.ndarray]]:
    """손목 사진의 조각 마스크 [(조각 ID, 점수, 마스크)].

    상자를 넓혀 자르고 가장 큰 덩어리만 남긴다.

    model: (모델 .xml, 추론 장치). 없으면 seg_model() 로 config 에서 읽는다.
    """
    from app.vision import backend

    xml, device = model if model is not None else seg_model()
    hits = backend.soma_segmentation(xml, device, rgb, box_grow=BOX_GROW)
    return [(pid, s, largest_blob(m)) for pid, s, m in hits]


def pick_mask(hits: Sequence, piece: str | None) -> np.ndarray | None:
    """그 조각 마스크 중 가장 큰 것 (piece=None 이면 모든 조각 중). 없으면 None."""
    ms = [m for pid, _, m in hits if piece is None or pid[:-2] == piece]
    return largest_blob(max(ms, key=lambda m: m.sum())) if ms else None


def seen_pieces(hits: Sequence) -> list[str]:
    """손목 사진 마스크들 → 보인 조각 이름 (같은 조각은 하나, 큰 것부터) (#243).

    찾는 조각이 안 보일 때 "다른 조각이 있음" · "빈 칸" 을 가르는 데 쓴다.
    """
    best: dict[str, int] = {}
    for pid, _, m in hits:
        name = pid[:-2]
        best[name] = max(best.get(name, 0), int(np.count_nonzero(m)))
    return sorted(best, key=lambda n: -best[n])


def wrist_mask(
    rgb: np.ndarray, piece: str | None, model: tuple[Path, str] | None = None
) -> np.ndarray | None:
    """손목 사진 1장 → 그 조각 마스크 (compare_ref · is_held 에 넣는 값)."""
    return pick_mask(all_masks(rgb, model), piece)


# ---------------- 손목 사진 속 손 ----------------
def hand_fraction(rgb: np.ndarray, mask: np.ndarray | None) -> float:
    """조각(조금 넓힌 자리) 밖에서 살색 비율 (YCrCb). 손이 조각을 잡고 있을 때 쓰지 않게."""
    import cv2

    ycc = cv2.cvtColor(rgb, cv2.COLOR_RGB2YCrCb).astype(int)
    y, cr, cb = ycc[..., 0], ycc[..., 1], ycc[..., 2]
    skin = (cr >= 135) & (cr <= 170) & (cb >= 85) & (cb <= 128) & (y > 60)
    if mask is not None:
        skin &= ~(cv2.dilate(mask.astype(np.uint8), np.ones((25, 25), np.uint8)) > 0)
    skin = cv2.morphologyEx(skin.astype(np.uint8), cv2.MORPH_OPEN, np.ones((7, 7), np.uint8))
    return float(skin.mean())


def hand_visible(rgb: np.ndarray, mask: np.ndarray | None, limit: float = HAND_MAX) -> bool:
    """손목 사진에 사람 손이 보이나 (살색 비율 > limit)."""
    return hand_fraction(rgb, mask) > limit
