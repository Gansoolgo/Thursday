"""위 카메라 한 장 → 소마 조각 종류 · 가운데 · 방향 · 자세 (매트 mm) — #10 비전 잇기 시험 (spike).

#14 (인식 결과 → World State, 비전 담당) 정식 코드가 나오기 전까지 쓰는 시험용이다.
app/vision 은 고치지 않고 부르기만 한다. 로봇은 움직이지 않는다 (ik_pick_place --to-slot --vision 이 씀).

흐름 (사진 한 장)
  1. 화소 → 매트 mm 는 #167 의 고정 H (H_TOP). 코너 마커 중심으로 카메라 · 매트가 그대로인지 확인
  2. 팀 분할 모델 (config/devices.yaml models.soma_seg) → 조각마다 마스크
  3. 마스크 윤곽 → 매트 mm → 높이 보정 (height_fix) → soma_pose.fit_piece → 자세 · 방향 · 가운데

좌표: 매트 눈금 (원점 사용자 쪽 왼쪽 아래, x 오른쪽, y 로봇 쪽, mm) — app/skills 와 같음.
정확도 (12/03 #167 기록): 조각 모서리 위치 중간값 4.1 · 최대 9.1mm (높이 보정 뒤).
팔 1 집기 오차 (0~5mm) 보다 크다 → 계획을 사람이 보고 확인한 뒤에만 움직인다.

    python -X utf8 spikes/vision_pieces.py --top-camera hp60c:0   # 위 카메라 (HP60C 0번)
    python -X utf8 spikes/vision_pieces.py --image a.jpg   # 저장한 사진
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.types import ObjectInfo  # noqa: E402
from app.skills.grasp import SHAPES  # noqa: E402
from app.vision.soma_pose import (  # noqa: E402
    PieceFit,
    fit_piece,
    polygon_iou,
    posture_polygon,
    resting_postures,
)

CUBE_MM = 25.0
# 코너 마커 중심의 매트 눈금 값 (12/03 #167 기록: 12/02 보정을 새 좌표로 옮겨 마커 12점 5mm 안)
MARKER_MAT_MM = {0: (540.0, 380.0), 1: (40.0, 380.0), 2: (40.0, 40.0), 3: (540.0, 40.0)}  # 12/16 80mm
MARKER_ERR_MAX_MM = 5.0  # 마커 맞춤 오차가 이보다 크면 쓰지 않음 (table_calib.WARN_MM 과 같음)
MARKER_MIN_SEEN = 3  # #167 은 마커 1 · 2 · 3 으로 확인 (0번은 팔에 가릴 수 있음)
# 위 카메라 화소 → 매트 mm. #167 기록의 값 그대로 (12/02 PR #141 위 카메라 보정을 새 좌표로 옮김).
# #167 정확도 (중간값 4.1mm) 는 이 고정값으로 잰 것이다. 사진마다 마커로 다시 맞추면 y 가
# 회차마다 약 20mm 흔들렸으므로 (#167) 마커는 카메라 · 매트가 그대로인지 확인하는 데만 쓴다.
H141 = np.array(
    [
        [1.6021437577, 0.3811332782, -342.9297549953],
        [0.1787464892, -1.5586788839, 548.1419574162],
        [-5.2185e-06, 0.0008079001, 1.0],
    ]
)
H_TOP = np.array([[-1.0, 0.0, 580.0], [0.0, -1.0, 420.0], [0.0, 0.0, 1.0]]) @ H141
# 다른 자세 · 방향이 이만큼 가깝게 맞으면 위 카메라로는 못 가린다 → 집지 않음 (Codex R10)
AMBIG_IOU = 0.05
# 높이 보정 (12/03 #167, 7곳 맞춤): 높이 25mm 윗면이 매트 평면에서 카메라 바로 아래 점(NADIR)
# 반대쪽으로 k 배 밀려 보인다 → 실제 = (보인 점 + k · NADIR) / (1 + k)
HEIGHT_K_25 = 0.0219
NADIR_MAT_MM = (266.0, 609.0)
LOG_DIR = ROOT / "logs" / "vision_pieces"


@dataclass(frozen=True)
class SeenPiece:
    """카메라가 본 조각 하나."""

    idx: int
    cls: str  # grasp.SHAPES 키 (soma_t 등)
    score: float  # 분할 모델 점수
    fit: PieceFit  # 가장 잘 맞는 자세 (cells · yaw_deg · pose_mm · iou)
    polygon_px: np.ndarray  # 마스크 윤곽 (화소)
    rivals: tuple[int, ...] = ()  # 거의 똑같이 맞는 다른 자세 번호 (위에서 본 그림자가 같음)

    def to_object(self, oid: str) -> ObjectInfo:
        """Skill 이 받는 모양. pose_mm = (칸 무게중심 x, y, 높이 절반) — pick_place 와 같음."""
        return ObjectInfo(oid, self.cls, self.score, self.fit.pose_mm, self.fit.yaw_deg, None)


def height_k(h_mm: float, k25: float = HEIGHT_K_25) -> float:
    """높이 h 윗면의 밀림 비율. 25mm 에서 k25 → 카메라 높이 Hc = 25 (1 + k25) / k25."""
    hc = CUBE_MM * (1 + k25) / k25
    if not 0 <= h_mm < hc:
        raise ValueError(f"높이 {h_mm}mm 는 카메라 높이 {hc:.0f}mm 아래여야 합니다")
    return h_mm / (hc - h_mm)


def height_fix(pts_mm, h_mm: float, nadir=NADIR_MAT_MM, k25: float = HEIGHT_K_25) -> np.ndarray:
    """매트 평면으로 옮긴 점 (높이 h 윗면) → 실제 매트 위치 (N, 2)."""
    k = height_k(h_mm, k25)
    p = np.asarray(pts_mm, float).reshape(-1, 2)
    return (p + k * np.asarray(nadir, float)) / (1 + k)


def to_mm(H, px) -> np.ndarray:
    """화소 (N, 2) → 매트 mm (N, 2)."""
    from app.vision.calib import to_mm as _to_mm

    return _to_mm(H, np.asarray(px, float).reshape(-1, 2))


def to_px(H, mm) -> np.ndarray:
    return to_mm(np.linalg.inv(np.asarray(H, float)), mm)


def mat_homography(rgb: np.ndarray, H=H_TOP, layout=MARKER_MAT_MM) -> dict:
    """고정 H (H_TOP) 가 이 사진에도 맞는지 마커 중심으로 확인한다 → {H, 오차 평균 · 최대, 본 마커}.

    마커가 MARKER_MIN_SEEN 개보다 적게 보이거나, 어느 마커 중심이든 MARKER_ERR_MAX_MM 넘게
    어긋나면 (카메라 · 매트가 움직였거나 마커 번호가 다름) ValueError. H 는 마커로 다시 맞추지
    않으므로 마커 번호가 바뀌어도 좌표계가 돌아가지 않고 오차로 드러난다 (Codex R10).
    """
    from app.vision.calib import detect_markers

    markers = {i: c for i, c in detect_markers(rgb).items() if i in layout}
    if len(markers) < MARKER_MIN_SEEN:
        raise ValueError(
            f"코너 마커가 {MARKER_MIN_SEEN}개 이상 보여야 합니다 (보인 것: {sorted(markers)})"
        )
    errs = [
        float(np.linalg.norm(to_mm(H, np.asarray(c).mean(axis=0))[0] - np.asarray(layout[i])))
        for i, c in markers.items()
    ]
    info = {
        "H": H,
        "err_mean_mm": round(float(np.mean(errs)), 1),
        "err_max_mm": round(max(errs), 1),
        "used": sorted(markers),
    }
    if info["err_max_mm"] > MARKER_ERR_MAX_MM:
        raise ValueError(
            f"마커 중심 오차 최대 {info['err_max_mm']}mm (기준 {MARKER_ERR_MAX_MM:.0f}mm) — "
            "위 카메라나 매트가 움직였거나 마커 번호 · 자리가 다릅니다 (다시 보정 필요)"
        )
    return info


def mask_polygon(mask: np.ndarray) -> np.ndarray | None:
    """마스크에서 가장 큰 바깥 윤곽 (화소, (N, 2)). 없으면 None."""
    import cv2

    cs, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not cs:
        return None
    c = max(cs, key=cv2.contourArea)
    return c.reshape(-1, 2).astype(float) if len(c) >= 3 else None


def fit_mask(
    polygon_px, cls: str, H, fix_height: bool = True
) -> tuple[PieceFit | None, tuple[int, ...]]:
    """윤곽 → 매트 mm → (높이 보정) → (가장 잘 맞는 자세, 거의 똑같이 맞는 다른 자세 번호들).

    높이는 첫 맞춤의 자세 높이로 고친다. 그림자가 같은 자세 (예: 세운 T 둘) 는 위 카메라로
    못 가리므로 고치기 전 · 뒤 어느 쪽에서든 AMBIG_IOU 안이면 rivals 로 돌려준다.
    """
    poly = to_mm(H, polygon_px)
    raw = fit_piece(poly, cls, CUBE_MM, SHAPES)
    if not raw:
        return None, ()
    fits = raw
    if fix_height:
        fits = fit_piece(height_fix(poly, raw[0].height_mm), cls, CUBE_MM, SHAPES)
        if not fits:
            return None, ()
    best = fits[0]
    rivals = {
        f.posture
        for found in (raw, fits)
        for f in found
        if f.posture != best.posture and f.iou >= found[0].iou - AMBIG_IOU
    }
    if turn_ambiguous(best):  # 같은 자세라도 돌린 방향을 못 가림 → 자기 번호를 넣어 알린다
        rivals.add(best.posture)
    return best, tuple(sorted(rivals))


def _shadow(cells, yaw_deg: float) -> list[np.ndarray]:
    """그림자 (그림자 무게중심 = 원점). fit_piece 처럼 그림자끼리 맞춰 비교하려고 쓴다."""
    sq = posture_polygon(cells, yaw_deg, (0.0, 0.0), CUBE_MM)
    c = np.mean([s.mean(axis=0) for s in sq], axis=0)
    return [s - c for s in sq]


def turn_ambiguous(fit: PieceFit) -> bool:
    """같은 자세를 90 · 180 · 270° 돌려도 그림자가 같은데 조각(3D)은 달라지면 True.

    예: 세운 L 은 180° 돌려도 위에서 본 직사각형이 같지만 기둥이 반대쪽 끝에 간다 → 위 카메라
    로는 어느 쪽인지 모르고, 잡는 칸 · 가운데가 달라진다 (Codex R10).
    """
    period = resting_postures(SHAPES[fit.piece])[fit.posture].period_deg
    base = _shadow(fit.cells, fit.yaw_deg)
    for k in (90.0, 180.0, 270.0):
        if k % period == 0:  # 돌려도 3D 가 같음
            continue
        if polygon_iou(base, _shadow(fit.cells, fit.yaw_deg + k)) >= 1 - AMBIG_IOU:
            return True
    return False


def _devices() -> dict:
    import yaml

    return yaml.safe_load((ROOT / "config" / "devices.yaml").read_text(encoding="utf-8"))


def model_path() -> Path:
    p = ROOT / _devices()["models"]["soma_seg"] / "best.xml"
    if not p.exists():
        raise FileNotFoundError(f"분할 모델이 없습니다: {p} (config/devices.yaml models.soma_seg)")
    return p


def segment(rgb: np.ndarray, confidence: float, device: str | None = None):
    """[(조각 종류, 점수, 마스크)] — 팀 분할 모델 (app/vision/backend.soma_segmentation).

    추론 장치는 config/devices.yaml inference.soma_seg (없으면 CPU).
    """
    from app.vision.backend import soma_segmentation

    if device is None:
        device = (_devices().get("inference") or {}).get("soma_seg", "CPU")
    out = []
    for pid, score, mask in soma_segmentation(model_path(), device, rgb, confidence):
        out.append((pid.rsplit("_", 1)[0], score, mask))  # "soma_t_0" → "soma_t"
    return out


def app_top_h(rgb: np.ndarray):
    """앱과 같은 위 카메라 H (팀 config/camera_calibration.yaml front + 이 PC 값, world_state.load_top_h).

    12/09: 고정 H_TOP (12/02 보정) 은 마커가 25~53mm 어긋났고, 12/07 팀 값은 1.4mm 안이었다.
    보정한 사진 크기와 이 사진 크기가 다르면 ValueError (H 가 화소 크기에 묶여 있음).
    """
    from app.vision import world_state as vw

    H, size, why = vw.load_top_h()
    if H is None:
        raise ValueError(f"위 카메라 보정값을 못 읽음: {why}")
    got = (int(rgb.shape[1]), int(rgb.shape[0]))
    if size is not None and tuple(size) != got:
        raise ValueError(f"위 카메라 보정 사진 크기 {tuple(size)} 와 지금 사진 {got} 이 다릅니다")
    print(f"  {why}")
    return H


def find_pieces(
    rgb: np.ndarray, confidence: float = 0.5, fix_height: bool = True, H=None
) -> tuple[list[SeenPiece], dict]:
    """사진 한 장 → (본 조각들, 마커 맞춤 정보). H 를 주면 마커를 찾지 않는다 (시험용)."""
    info = {"H": H, "err_mean_mm": None, "err_max_mm": None} if H is not None else None
    if info is None:
        info = mat_homography(rgb, app_top_h(rgb))
    pieces = []
    for cls, score, mask in segment(rgb, confidence):
        if cls not in SHAPES:
            continue
        poly = mask_polygon(mask)
        if poly is None:
            continue
        fit, rivals = fit_mask(poly, cls, info["H"], fix_height)
        if fit is not None:
            pieces.append(SeenPiece(len(pieces), cls, float(score), fit, poly, rivals))
    return pieces, info


def describe(p: SeenPiece) -> str:
    f = p.fit
    x, y, z = f.pose_mm
    ambig = f" · 위에서는 자세 · 방향을 못 가림 (자세 {list(p.rivals)})" if p.rivals else ""
    return (
        f"[{p.idx}] {p.cls} 점수 {p.score:.2f} · 가운데 ({x:.0f}, {y:.0f}) · 방향 {f.yaw_deg:.0f}°"
        f" · 자세 {f.posture} (높이 {f.height_mm:.0f}mm) · 겹침 {f.iou:.2f} · 넓이비 {f.area_ratio:.2f}"
        + ambig
    )


def footprint(p: SeenPiece) -> list[np.ndarray]:
    """맞춘 자세의 그림자 (매트 mm 정사각형들)."""
    return posture_polygon(p.fit.cells, p.fit.yaw_deg, p.fit.pose_mm[:2], CUBE_MM)


def _inside(v, sq) -> bool:  # 볼록 사각형 안 (반시계 · 시계 모두)
    s = [
        (sq[(k + 1) % 4][0] - sq[k][0]) * (v[1] - sq[k][1])
        - (sq[(k + 1) % 4][1] - sq[k][1]) * (v[0] - sq[k][0])
        for k in range(4)
    ]
    return all(x >= 0 for x in s) or all(x <= 0 for x in s)


def _seg_dist(v, a, b) -> float:
    v, a, b = (np.asarray(t, float) for t in (v, a, b))
    t = np.clip(np.dot(v - a, b - a) / max(np.dot(b - a, b - a), 1e-9), 0.0, 1.0)
    return float(np.linalg.norm(v - (a + t * (b - a))))


def _square_gap(p, q) -> float:
    if any(_inside(v, q) for v in p) or any(_inside(v, p) for v in q):
        return 0.0
    one = min(_seg_dist(v, q[k], q[(k + 1) % 4]) for v in p for k in range(4))
    two = min(_seg_dist(v, p[k], p[(k + 1) % 4]) for v in q for k in range(4))
    return min(one, two)


def footprint_gap(a: SeenPiece, b: SeenPiece) -> float:
    """두 조각 그림자 사이 가장 가까운 거리 (mm, 겹치면 0)."""
    return min(_square_gap(p, q) for p in footprint(a) for q in footprint(b))


def annotate(rgb: np.ndarray, pieces: list[SeenPiece], H) -> np.ndarray:
    """초록 = 마스크 윤곽, 빨강 = 맞춘 자세의 바닥 칸 (매트 평면), 번호 = describe 의 [번호]."""
    import cv2

    img = rgb[:, :, ::-1].copy()  # BGR
    for p in pieces:
        cv2.polylines(img, [p.polygon_px.astype(np.int32)], True, (0, 200, 0), 1)
        for sq in posture_polygon(p.fit.cells, p.fit.yaw_deg, p.fit.pose_mm[:2], CUBE_MM):
            cv2.polylines(img, [to_px(H, sq).astype(np.int32)], True, (0, 0, 255), 1)
        c = to_px(H, [p.fit.pose_mm[:2]])[0].astype(int)
        cv2.circle(img, tuple(int(v) for v in c), 3, (0, 0, 255), -1)
        cv2.putText(
            img, str(p.idx), tuple(int(v) + 4 for v in c), 0, 0.5, (255, 255, 255), 1, cv2.LINE_AA
        )
    return img


def top_camera_index(source: str | None = None) -> int:
    """위 카메라 → HP60C bridge 번호. source 가 없으면 config/devices.yaml cameras.top.

    "hp60c" = 0번, "hp60c:<번호>". H_TOP 은 HP60C 위 카메라 기준이라 다른 종류는 받지 않는다.
    """
    if source is None:
        source = str((_devices().get("cameras") or {}).get("top", "none"))
    s = source.strip().lower()
    if s in ("", "none"):
        raise ValueError(
            "위 카메라가 설정에 없습니다 (config/devices.yaml cameras.top: none) — "
            "--top-camera hp60c:0 처럼 주세요"
        )
    kind, _, idx = s.partition(":")
    if kind != "hp60c" or not (idx == "" or idx.isdigit()):
        raise ValueError(
            f"위 카메라 {source!r}: 이 시험은 HP60C (hp60c 또는 hp60c:<번호>) 만 씁니다"
        )
    return int(idx or 0)


def grab_top(index: int = 0, frames: int = 5, gap_s: float = 0.1) -> np.ndarray:
    """위 카메라 (HP60C bridge index 번) 에서 RGB 한 장. 몇 장 읽고 마지막 것을 쓴다.

    bridge 는 카메라가 멈춰도 마지막 화면을 공유 메모리에 남긴다 → 한 장이라도 못 읽었거나 바로
    앞 장과 화소까지 같으면 (살아 있는 카메라는 잡음 때문에 바뀐다) 멈춘 화면으로 보고
    RuntimeError (Codex R10).
    """
    from app.hw.camera import HP60CCamera

    cam = HP60CCamera(index)
    if cam.open() != "연결됨":
        raise RuntimeError(cam.error)
    try:
        got = []
        for _ in range(frames):
            rgb, _depth = cam.read()
            if rgb is not None:
                got.append(rgb)
            time.sleep(gap_s)
        if not got:
            raise RuntimeError("위 카메라에서 사진을 못 읽었습니다")
        # 바로 앞 장과 같은 장이 하나라도 있으면 멈춘 것 (A B B B B 처럼 도중에 멈춘 경우 포함)
        if len(got) < frames or any(
            np.array_equal(a, b) for a, b in zip(got[:-1], got[1:], strict=True)
        ):
            raise RuntimeError(
                "위 카메라 화면이 바뀌지 않습니다 (멈춘 화면일 수 있음) — bridge · 카메라를 확인하세요"
            )
        return got[-1]
    finally:
        cam.close()


def load_image(path: Path) -> np.ndarray:
    from PIL import Image

    return np.asarray(Image.open(path).convert("RGB"))


def look(
    image: Path | None,
    confidence: float,
    fix_height: bool,
    save: bool = True,
    camera: str | None = None,
):
    """사진을 얻어 조각을 찾고, 표시 사진을 저장한다. → (조각들, 마커 정보, 저장 경로).

    camera: 위 카메라 (top_camera_index). None 이면 config/devices.yaml cameras.top.
    """
    rgb = load_image(image) if image else grab_top(top_camera_index(camera))
    pieces, info = find_pieces(rgb, confidence, fix_height)
    out = None
    if save:
        import cv2

        LOG_DIR.mkdir(parents=True, exist_ok=True)
        out = LOG_DIR / f"{datetime.now():%Y%m%d_%H%M%S}.jpg"
        # cv2.imwrite 는 Windows 한글 경로에 못 쓴다 (False) → 메모리에서 만들어 Path 로 쓴다
        ok, buf = cv2.imencode(".jpg", annotate(rgb, pieces, info["H"]))
        if ok:
            out.write_bytes(buf.tobytes())
        else:
            print("  표시 사진을 만들지 못했습니다")
            out = None
    return pieces, info, out


def print_pieces(pieces: list[SeenPiece], info: dict, out: Path | None) -> None:
    if info.get("err_max_mm") is not None:
        print(
            f"  마커 {info.get('used')} 중심 오차 평균 {info['err_mean_mm']} · 최대 {info['err_max_mm']}mm"
        )
    if not pieces:
        print("  조각을 못 찾았습니다")
    for p in pieces:
        print("  " + describe(p))
    if out is not None:
        print(f"  표시 사진: {out} (초록 = 마스크, 빨강 = 맞춘 자세)")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="위 카메라로 소마 조각 위치 · 방향 보기 (#10 시험)")
    ap.add_argument("--image", type=Path, help="저장한 사진 (없으면 위 카메라)")
    ap.add_argument("--confidence", type=float, default=0.5)
    ap.add_argument("--no-height-fix", action="store_true", help="높이 보정 빼기")
    ap.add_argument("--top-camera", help="위 카메라 hp60c:<번호> (기본 config cameras.top)")
    args = ap.parse_args(argv)
    try:
        pieces, info, out = look(
            args.image, args.confidence, not args.no_height_fix, camera=args.top_camera
        )
    except (ValueError, RuntimeError, FileNotFoundError) as e:
        sys.exit(f"못 봄: {e}")
    print_pieces(pieces, info, out)


if __name__ == "__main__":
    main()
