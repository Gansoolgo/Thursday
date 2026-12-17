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
# 넓혀서 섞인 배경은 piece_mask (조각 색) · largest_blob 이 버린다.
BOX_GROW = 0.5
# 조각 밖 살색이 사진의 이만큼 넘으면 손이 있다고 본다 (12/07 실물 10장: 손 4.8~13%, 없음 0~0.6%).
HAND_MAX = 0.02
# 살색에서 뺄 색상 구간 (도, 0~360): 이 구간은 피부가 아니다. 노란 조각은 36~52° 라 YCrCb 살색
# 범위에 들어가 손으로 오인됐다 (12/16 팔 2 L 를 집는 사진에서 왼쪽 노란 조각이 살색 8.9% → 정지).
# 화면 가장자리에 잘린 빨간 조각 (340~360°) 도 같다 (12/16 12:08 팔 2 Z, 3.0% → 정지). 그래서 34°
# 위는 모두 뺀다: 손은 0~34° 만 (재석 님 손 6장 5~95% 구간 4~34°). 붉은 기가 센 피부 (340° 이상)
# 는 못 잡을 수 있다 — 실물 손 한 사람만 재 봤다. 주황 조각은 색상이 피부와 겹쳐 색으로는 못 가리고
# 조각 마스크로 뺀다.
HAND_NOT_SKIN_HUE = (34.0, 360.0)
# 보는 자세: 12/07 팔 1 · L 정답 촬영의 집게 끝 ↔ 조각 관계를 모든 조각에 그대로 쓴다.
# (wrist_ruler_ui: 모서리 (100, 265) · 집게 끝 (137.5, 292.5) · 방향 90°)
# 값 = 보는 방향(solve 에 넘기는 yaw)을 x 축으로 한 좌표에서 "조각 칸 무게중심 − 손끝" (mm).
VIEW_CENTER_MM = (-8.75, 6.25)
# 보는 높이 = 조각 꼭대기 + 이만큼 (설계 4절). 12/15 20 → 25: 팔 1 이 처져 (계획 45 → 실제 35~39mm)
# 정답 촬영 도구의 길 바닥 (꼭대기 + 10mm) 에 걸렸다. 정답 세트가 하나도 없을 때 바꿈 (사용자 결정)
VIEW_ABOVE_MM = 25.0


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


def ref_path(arm: str, piece: str, folder: Path = REF_DIR, posture: int | None = None) -> Path:
    """조각 세트 파일. 기본 자세는 `<팔>_<조각>.npz` (설계 Q4), 다른 자세는 `…_p<번호>.npz`."""
    tail = "" if posture is None or int(posture) == canonical_index(piece) else f"_p{int(posture)}"
    return Path(folder) / f"{arm}_{piece}{tail}.npz"


def find_ref(arm: str, piece: str, posture: int, folder: Path = REF_DIR) -> Path | None:
    """그 팔 · 조각 · 바닥 자세의 정답 세트 파일. 없으면 None.

    자세 번호를 파일 안의 값으로 확인한다 (spike 가 만든 기본 이름 파일은 0번일 수 있다).
    """
    for path in (ref_path(arm, piece, folder, posture), ref_path(arm, piece, folder)):
        if not path.exists():
            continue
        with np.load(path) as d:
            m = json.loads(str(d["meta"]))
        if (m.get("arm"), m.get("piece")) == (arm, piece) and int(m.get("posture", 0)) == int(
            posture
        ):
            return path
    return None


def j_path(arm: str, layer: int, folder: Path = REF_DIR) -> Path:
    """(팔, 층 높이) 마다 하나인 J · k_yaw 파일 `<팔>_J_<층>.npz` (설계 Q4 나)."""
    return Path(folder) / f"{arm}_J_{layer}.npz"


def save_j(
    path: Path,
    J: np.ndarray,
    k_yaw: float,
    view_yaw: float | None = None,
    yaw_checked: bool = False,
) -> None:
    """J · k_yaw 저장.

    view_yaw: J 를 잰 방향. J 는 매트 좌표 값이라 이 방향의 정답 세트에만 같이 쓴다.
    yaw_checked: 돌림까지 고쳐도 되는지 (사람이 확인 숫자를 보고 정한다).
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    extra = {} if view_yaw is None else {"view_yaw": float(view_yaw)}
    np.savez_compressed(
        path,
        J=np.asarray(J, float),
        k_yaw=float(k_yaw),
        yaw_checked=bool(yaw_checked),
        **extra,
    )


def load_j(path: Path) -> dict:
    """save_j 파일 → {J, k_yaw, view_yaw(없으면 None), yaw_checked}."""
    with np.load(Path(path)) as d:
        return {
            "J": d["J"],
            "k_yaw": float(d["k_yaw"]),
            "view_yaw": float(d["view_yaw"]) if "view_yaw" in d.files else None,
            "yaw_checked": bool(d["yaw_checked"]) if "yaw_checked" in d.files else False,
        }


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
            j_yaw = float(j["view_yaw"]) if "view_yaw" in j.files else None
        # J 를 다른 방향으로 다시 재서 덮어썼으면 이 세트의 사진 방향과 안 맞는다 → 쓰지 않음
        # (12/09 Codex F6: 맞지 않는 J 로는 고칠 방향이 틀린다)
        if j_yaw is not None and abs(wrap180(j_yaw - float(m["view_yaw"]))) > 0.5:
            raise ValueError(
                f"{path.name}: J 파일 {m['j_name']} 을 잰 방향 {j_yaw:g}° 이 "
                f"정답 사진 방향 {m['view_yaw']:g}° 과 다릅니다 — 정답 세트를 다시 찍으세요"
            )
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


def _ref_cells(piece: str, cells=None):
    """cells 를 안 주면 바닥 자세 0번 (spike 와 같음)."""
    from app.skills.grasp import SHAPES
    from app.vision import soma_pose as sp

    return sp.resting_postures(SHAPES[piece])[0].cells if cells is None else cells


def canonical_index(piece: str) -> int:
    """grasp.SHAPES 기본 자세 (pick_place.canonical_posture) 의 바닥 자세 번호."""
    from app.skills.grasp import SHAPES
    from app.vision import soma_pose as sp

    def norm(cells):
        low = [min(c[i] for c in cells) for i in range(3)]
        return sorted(tuple(int(round(c[i] - low[i])) for i in range(3)) for c in cells)

    want = norm(SHAPES[piece])
    for i, posture in enumerate(sp.resting_postures(SHAPES[piece])):
        if norm(posture.cells) == want:
            return i
    raise ValueError(f"{piece}: 기본 자세가 바닥 자세 목록에 없습니다")


def view_tip(center_xy, view_yaw: float) -> np.ndarray:
    """조각 칸 무게중심 · 보는 방향 → 보는 자세 손끝 (x, y). 조각이 사진의 같은 자리에 온다."""
    return np.asarray(center_xy, float) - rot(view_yaw) @ np.asarray(VIEW_CENTER_MM, float)


def view_height(cells) -> float:
    """보는 높이 (손끝, mm) = 조각 꼭대기 + VIEW_ABOVE_MM."""
    zs = [c[2] for c in cells]
    return (max(zs) - min(zs) + 1) * CUBE + VIEW_ABOVE_MM


def piece_center_from_corner(piece: str, corner_xy, yaw_deg: float = 0.0, cells=None) -> np.ndarray:
    """모서리 A 를 이 자리에 둘 때 칸 무게중심 (yaw 0 은 SHAPES 그대로)."""
    from app.vision import soma_pose as sp

    cells = _ref_cells(piece, cells)
    boxes = sp._cube_corners(cells, yaw_deg, (0.0, 0.0), CUBE).reshape(-1, 3)
    bottom = boxes[boxes[:, 2] == 0]
    a = bottom[np.argmin(bottom[:, 0] + bottom[:, 1])]
    return np.asarray(corner_xy, float) - a[:2]


def ref_footprint(piece: str, corner_xy, yaw_deg: float = 0.0, cells=None):
    """모서리 A 를 corner 에 둔 조각 → (칸들, 칸 가운데 (N, 2), 무게중심)."""
    cells = _ref_cells(piece, cells)
    center = piece_center_from_corner(piece, corner_xy, yaw_deg, cells)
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
def ref_grasp(piece: str, corner_xy, cells=None) -> tuple[np.ndarray, float]:
    """정답 조각에서 집을 칸: plan_grasps 의 첫 후보 (무게중심에 가까운 순) → (x, y), 닫힘 방향."""
    from app.skills.grasp import plan_grasps

    cells, _, center = ref_footprint(piece, corner_xy, cells=cells)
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


# 색이 거의 없는 화소 (흰 칸 종이 · 반사광 · 회색 매트) 를 마스크에서 뺄 때의 채도 하한
# (HSV S, 0~255). 12/15 팔 1: 마스크가 옆 흰 칸 종이 · 반사로 번져 IoU 0.46~0.64 (빼면
# 0.89~0.95). 보라 P · 갈색 B 는 조각도 깎여 늘 쓰지 않고, 정답과 덜 겹칠 때만 다시 본다.
CLEAN_SAT_MIN = 40


def clean_mask(rgb: np.ndarray, mask: np.ndarray | None, sat_min: int = CLEAN_SAT_MIN):
    """마스크에서 채도가 낮은 화소를 빼고 가장 큰 덩어리 + 작은 틈 메우기. 다 빠지면 None."""
    import cv2

    rgb = np.asarray(rgb)
    if mask is None or rgb.ndim != 3:
        return None
    hsv = cv2.cvtColor(np.ascontiguousarray(rgb, np.uint8), cv2.COLOR_RGB2HSV)
    m = np.asarray(mask, bool) & (hsv[..., 1] >= sat_min)
    if not m.any():
        return None
    m = largest_blob(m)
    return cv2.morphologyEx(m.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8)) > 0


def largest_blob(m: np.ndarray) -> np.ndarray:
    """가장 큰 덩어리만 남긴다. 12/07: 집게 끝(노란 손가락)이 조각 영역에 작게 섞여 들어옴.
    집게는 사진 속에서 늘 같은 자리라, 남겨 두면 어긋남을 0 쪽으로 끌어당긴다."""
    import cv2

    n, lab, st, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=8)
    if n <= 2:
        return m.astype(bool)
    return lab == 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))


def raw_masks(
    rgb: np.ndarray, model: tuple[Path, str] | None = None, scale: float | None = None
) -> list[tuple[str, float, np.ndarray]]:
    """손목 사진의 조각 후보 [(조각 ID, 점수, 원래 크기 마스크)] — 덩어리를 고르기 전.

    model: (모델 .xml, 추론 장치). 없으면 seg_model() 로 config 에서 읽는다.
    scale: 모델에 넣기 전 줄이는 비율. None = SEG_SCALE.
    """
    from app.vision import backend

    xml, device = model if model is not None else seg_model()
    small, back = _shrink(rgb, SEG_SCALE if scale is None else scale)
    hits = backend.soma_segmentation(xml, device, small, box_grow=BOX_GROW)
    return [(pid, s, back(m)) for pid, s, m in hits]


def all_masks(
    rgb: np.ndarray, model: tuple[Path, str] | None = None, scale: float | None = None
) -> list[tuple[str, float, np.ndarray]]:
    """손목 사진의 조각 마스크 [(조각 ID, 점수, 마스크)].

    상자를 넓혀 자르고 후보마다 가장 큰 덩어리만 남긴다 (손 검사 · spike 용).
    맞추기 · 잡힘 판정은 wrist_mask (조각 색으로 고름) 를 쓴다.
    """
    return [(pid, s, largest_blob(m)) for pid, s, m in raw_masks(rgb, model, scale)]


# 손목 사진을 이만큼 줄여 (가운데, 둘레는 사진 중간 색) 모델에 넣는다. 보는 자리 (조각 위
# 약 5cm) 에서는 조각이 화면을 거의 채워, 학습 때 드물던 크기라 V · T 점수가 0.22 · 0.46 으로
# 떨어졌다. 75% 로 줄이면 0.97 · 0.92, L 은 0.96 → 0.98 (12/15 팔 1 손목 사진). 1.0 = 예전
SEG_SCALE = 0.75
# SEG_SCALE 로 그 조각을 못 찾을 때만 차례로 더 줄여 다시 본다. 조각을 쥐고 든 사진은 보는 자리보다
# 더 가까워 75% 로도 못 찾았다 (12/15 팔 1 T: 75% 없음 → 60% 0.81 · 50% 0.87).
SEG_SCALE_RETRY = (0.6, 0.5)


def _shrink(rgb: np.ndarray, scale: float):
    """(줄여 가운데에 둔 사진, 그 사진의 마스크 → 원래 크기 마스크 함수)."""
    import cv2

    if scale >= 1.0:
        return rgb, lambda m: np.asarray(m, bool)
    h, w = rgb.shape[:2]
    sw, sh = max(1, round(w * scale)), max(1, round(h * scale))
    x0, y0 = (w - sw) // 2, (h - sh) // 2
    canvas = np.empty_like(rgb)
    canvas[...] = np.median(rgb.reshape(-1, rgb.shape[-1]), axis=0).astype(rgb.dtype)
    canvas[y0 : y0 + sh, x0 : x0 + sw] = cv2.resize(rgb, (sw, sh), interpolation=cv2.INTER_AREA)

    def back(m) -> np.ndarray:
        part = np.asarray(m, np.uint8)[y0 : y0 + sh, x0 : x0 + sw]
        return cv2.resize(part, (w, h), interpolation=cv2.INTER_NEAREST).astype(bool)

    return canvas, back


def pick_mask(hits: Sequence, piece: str | None) -> np.ndarray | None:
    """그 조각 마스크 중 가장 큰 것 (piece=None 이면 모든 조각 중). 없으면 None."""
    ms = [m for pid, _, m in hits if piece is None or pid[:-2] == piece]
    return largest_blob(max(ms, key=lambda m: m.sum())) if ms else None


# ---- 조각 색으로 마스크 고르기 (12/15) ----
# 왜: 집게 손가락이 조각을 가리면 모델이 조각을 두 후보 · 여러 덩어리로 나눈다.
# "가장 큰 덩어리 하나" 만 남기면 가려진 옆 칸이 사진마다 들어왔다 빠졌다 해서, 정답 마스크부터
# 칸이 빠진 채 저장되고 (팔 1 Z: 9529 · 6359 화소 버림) 같은 자리 사진이 IoU 0.73 · 0.93 으로
# 갈렸다. 상자를 넓혀 섞인
# 배경 · 손가락 · 흰 종이 · 반사는 버려야 한다. 소마 조각은 한 가지 색이므로, 조각 색과 같은 색상
# (Lab a · b 평면의 각도) 이고 채도가 충분한 화소만 그 조각 후보 둘레에서 모은다. 색상으로 보는
# 까닭: 그늘진 옆면은 채도 · 밝기가 줄어도 색상은 그대로다 (a · b 거리로 보면 옆면이 빠졌다).
# 저장된 정답 · J 사진 130장으로 잼 (지금 방식 → 이 방식): 고칠 양 오차 평균 1.45 → 0.70mm,
# IoU 최소 0.54 → 0.84 (docs/records/experiments/2026-12-15_real-test.md).
COLOR_GROW_PX = 15  # 후보 마스크 둘레 이만큼까지 같은 색이면 넣는다 (모델이 덜 덮은 가장자리)
COLOR_GAP_PX = 25  # 가장 확실한 덩어리에서 이만큼 안에 닿는 같은 색 덩어리만 (손가락 너머 옆 칸)
COLOR_MIN_FRAC = 0.03  # 이보다 작은 같은 색 덩어리는 버림 (가장 확실한 덩어리 넓이 대비)
COLOR_HUE_DEG = 25.0  # 조각 색상에서 이 각도 안
COLOR_CHROMA_K = 0.35  # 채도가 조각 채도 × 이만큼보다 커야 (회색 매트 · 흰 종이는 채도 0 근처)
COLOR_MIN_CHROMA = 6.0  # 조각 채도가 이보다 낮으면 (흑백 · 회색 사진) 색으로 고르지 않음


def piece_mask(
    rgb: np.ndarray, hits: Sequence[tuple[str, float, np.ndarray]], piece: str | None
) -> np.ndarray | None:
    """조각 후보들 (raw_masks) → 그 조각 마스크. 그 조각 후보가 없으면 None.

    piece=None 이면 모든 조각 후보 중에서 고른다.
    """
    import cv2

    same = [np.asarray(m, bool) for pid, _, m in hits if piece is None or pid[:-2] == piece]
    if not same:
        return None
    main = max((largest_blob(m) for m in same), key=lambda b: int(b.sum()))
    rgb = np.asarray(rgb)
    if rgb.ndim != 3 or rgb.shape[:2] != main.shape or not main.any():
        return main
    lab = cv2.cvtColor(np.ascontiguousarray(rgb, np.uint8), cv2.COLOR_RGB2LAB).astype(np.float32)
    a, b = lab[..., 1] - 128.0, lab[..., 2] - 128.0
    c = np.hypot(a, b)
    # 조각 색 = 후보 안에서 채도가 높은 절반의 가운데 값 (후보에 섞인 매트 · 종이에 끌리지 않게)
    strong = main & (c >= max(COLOR_MIN_CHROMA, float(np.median(c[main]))))
    if not strong.any():
        return main  # 색이 있는 화소가 없음 (흑백 · 회색) → 예전처럼 가장 큰 덩어리
    ca, cb = float(np.median(a[strong])), float(np.median(b[strong]))
    chroma = math.hypot(ca, cb)
    if chroma < COLOR_MIN_CHROMA:
        return main  # 색으로 가를 수 없음 → 예전처럼 가장 큰 덩어리
    h0 = math.degrees(math.atan2(cb, ca))  # 조각 색상 (도)
    dh = np.abs((np.degrees(np.arctan2(b, a)) - h0 + 180.0) % 360.0 - 180.0)
    near_color = (dh < COLOR_HUE_DEG) & (c > COLOR_CHROMA_K * chroma)
    # 가장 확실한 덩어리 = 후보 안 같은 색 중 가장 큰 덩어리 (멀리 떨어진 같은 색 물건은 아님)
    core = largest_blob(main & near_color)
    if not core.any():
        return main
    union = np.logical_or.reduce(same)
    g = 2 * COLOR_GROW_PX + 1
    zone = cv2.dilate(union.astype(np.uint8), np.ones((g, g), np.uint8)) > 0
    cand = zone & near_color
    k = 2 * COLOR_GAP_PX + 1
    near = cv2.dilate(core.astype(np.uint8), np.ones((k, k), np.uint8)) > 0
    n, lab_i, st, _ = cv2.connectedComponentsWithStats(cand.astype(np.uint8), connectivity=8)
    keep = np.zeros(main.shape, bool)
    floor = COLOR_MIN_FRAC * float(core.sum())
    for i in range(1, n):
        comp = lab_i == i
        if st[i, cv2.CC_STAT_AREA] >= floor and (comp & near).any():
            keep |= comp
    if not keep.any():
        return main
    return cv2.morphologyEx(keep.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8)) > 0


def wrist_mask(
    rgb: np.ndarray, piece: str | None, model: tuple[Path, str] | None = None
) -> np.ndarray | None:
    """손목 사진 1장 → 그 조각 마스크 (compare_ref · is_held 에 넣는 값, piece_mask).

    SEG_SCALE 로 못 찾으면 SEG_SCALE_RETRY 로 더 줄여 본다 (찾으면 그 결과).
    """
    for scale in (SEG_SCALE, *SEG_SCALE_RETRY):
        m = piece_mask(rgb, raw_masks(rgb, model, scale), piece)
        if m is not None and m.any():
            return m
    return None


# ---------------- 손목 사진 속 손 ----------------
def hand_fraction(rgb: np.ndarray, mask: np.ndarray | None) -> float:
    """조각(조금 넓힌 자리) 밖에서 살색 비율 (YCrCb + 색상 구간).

    손이 조각을 잡고 있을 때 쓰지 않게 조각 자리는 뺀다."""
    import cv2

    ycc = cv2.cvtColor(rgb, cv2.COLOR_RGB2YCrCb).astype(int)
    y, cr, cb = ycc[..., 0], ycc[..., 1], ycc[..., 2]
    skin = (cr >= 135) & (cr <= 170) & (cb >= 85) & (cb <= 128) & (y > 60)
    hue = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)[..., 0].astype(float) * 2  # 0~360°
    lo, hi = HAND_NOT_SKIN_HUE
    # 노란 · 초록 · 파랑 · 자주 · 340° 이상 빨강은 피부가 아니다
    skin &= ~((hue > lo) & (hue < hi))
    if mask is not None:
        skin &= ~(cv2.dilate(mask.astype(np.uint8), np.ones((25, 25), np.uint8)) > 0)
    skin = cv2.morphologyEx(skin.astype(np.uint8), cv2.MORPH_OPEN, np.ones((7, 7), np.uint8))
    return float(skin.mean())


def hand_visible(rgb: np.ndarray, mask: np.ndarray | None, limit: float = HAND_MAX) -> bool:
    """손목 사진에 사람 손이 보이나 (살색 비율 > limit)."""
    return hand_fraction(rgb, mask) > limit
