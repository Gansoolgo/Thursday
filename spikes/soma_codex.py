"""소마 조각 자세 — Codex 버전: 바닥 자세 결과에서 출발해 6축으로 다듬기 (spike, #7).

12/03 Codex 가 outputs/pr144_*.py 로 만든 것을 한 모듈로 모았다. 숫자 · 로직은 그대로다
(가중치 · 탐색 범위 · 단계 크기). Claude 버전은 spikes/soma_multiview.py (바닥에 놓인 자세만).

실행 (PowerShell, 레포 폴더에서):
    python spikes/soma_codex.py scene soma_b soma_b 20261201_121203 669          # 두 카메라
    python spikes/soma_codex.py scene soma_b soma_a 20261201_121203 669 --grasp  # 거울상 모양 + 집기
    python spikes/soma_codex.py scene soma_l soma_l 20261201_121326 840 --cams top --grasp
    python spikes/soma_codex.py scene soma_b soma_b 20261201_121203 669 --register  # 사진별 2D 보정
    python spikes/soma_codex.py all                                                  # 같은 순간 전부 → jsonl

하는 일
1. 출발점: Claude fit_views (두 카메라 + 밝기, 가중치 기본값) 의 자세마다 결과.
2. 6축 다듬기: x · y (mm), 바닥에서 뜬 높이 gap 0~12mm, 앞뒤 · 좌우 기울기 ±40°, 수평 회전.
   점수 = 카메라 평균 (IoU + 0.35 × 면 밝기 R² + 0.08 × 윗면 밝기). 좌표 하강 4단계.
   기울기는 카메라를 반대로 기울여 그리는 TiltedCamera 로 표현한다 (조각 칸은 그대로).
3. 겉 꼭짓점: 칸 꼭짓점 중 세 축 모두에서 면이 바뀌는 점만 (평평한 면의 이음점은 뺌).
   광선이 다른 칸을 지나면 가려진 점.
4. 집기 (--grasp): plan_grasps(최대 벌림 25+5mm) 중 가장 높은 층 후보의 두 접점을 그린다.
   plan_grasps 의 center_mm 은 바닥 자세 기준이라, 로봇에 줄 접점은 tilted_contacts 로 기울인다.
5. 사진별 2D 보정 (--register): 그린 모델을 사진마다 2D 로 늘이고 돌려 라벨에 맞춤.
   ⚠️ 표시용. 3D 자세와 따로 놀아 로봇 좌표에 쓰지 않는다.
6. 모델 마스크 (--mask model, all): 팀 YOLO11n-seg 로 마스크를 얻어 맞추고, 라벨과 비교한 IoU 가
   위 · 측면 모두 0.85 이상이면 통과. 라벨 입력과 모델 입력의 접점 이동(mm)을 잰다.
   같은 조각이 사진에 0개 또는 2개 이상 잡히면 보류.

12/03 Claude 교차 검증 (같은 순간 51개, IoU 중간값, 한 카메라로 맞추고 안 본 카메라에서 잼):
Z 위→측면 바닥 0.879 / 6축 0.766, V 측면→위 0.806 / 0.780, P 측면→위 0.819 / 0.842.
두 카메라로 맞춘 사진에서는 6축이 같거나 높다 (자유도가 많음).
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import os
import sys
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.vision import soma_pose as sp  # noqa: E402
from spikes.soma_keypoints import (  # noqa: E402
    CUBE_MM,
    label_edges,
    load_cams,
    poly_mask,
    read_labels,
    render_faces,
)
from spikes.soma_multiview import View, fit_views, shade_terms  # noqa: E402

# 학습 데이터 폴더. 다른 곳에 풀었으면 환경변수 SOMA_DATA 로 바꾼다 (PowerShell: $env:SOMA_DATA = "D:\soma")
DATA = Path(
    os.environ.get("SOMA_DATA", ROOT / "outputs/soma_seg_team_20261202/soma_seg_v1_data_20261202")
)
OUT = ROOT / "logs" / "soma_codex"
FRAME = sp.CameraToMat((0.0, 0.0))

W_R2 = 0.35
W_TOP = 0.08
GAP_MAX_MM = 12.0
TILT_MAX_DEG = 40.0
TILT_SEEDS = (-20.0, 0.0, 20.0)
STEPS = (  # x, y, gap, roll, pitch, yaw
    (4, 4, 4, 12, 12, 10),
    (2, 2, 2, 6, 6, 5),
    (1, 1, 1, 3, 3, 2.5),
    (0.5, 0.5, 0.5, 1, 1, 1),
)


# ---------------- ① 기울인 카메라 ----------------
class TiltedCamera:
    """조각을 기울이는 대신 점들을 거꾸로 돌려 원래 카메라로 투영한다 (CameraModel 과 같은 모양)."""

    def __init__(self, camera, anchor, tilt, lift):
        self.camera, self.anchor, self.tilt, self.lift = camera, anchor, tilt, lift

    def center(self):
        return (self.camera.center() - self.anchor - self.lift) @ self.tilt + self.anchor

    def project(self, points):
        return self.camera.project((points - self.anchor) @ self.tilt.T + self.anchor + self.lift)


def tilted_camera(camera, cells, params) -> TiltedCamera:
    x, y, gap, roll, pitch, yaw = params
    r, p = np.deg2rad([roll, pitch])
    cr, sr, cp, s_p = np.cos(r), np.sin(r), np.cos(p), np.sin(p)
    tilt = np.array([[cp, s_p * sr, s_p * cr], [0, cr, -sr], [-s_p, cp * sr, cp * cr]])
    anchor = np.r_[FRAME.to_camera([[x, y]])[0], 0.0]
    boxes = sp._cube_corners(cells, yaw, (x, y), CUBE_MM).reshape(-1, 3)
    corners = np.c_[FRAME.to_camera(boxes[:, :2]), boxes[:, 2]]
    lift = np.array([0.0, 0.0, gap - ((corners - anchor) @ tilt.T)[:, 2].min()])
    return TiltedCamera(camera, anchor, tilt, lift)


# ---------------- ② 6축 다듬기 ----------------
@dataclass(frozen=True)
class TiltFit:
    seed: sp.PieceFit  # 출발한 바닥 자세 (cells · posture)
    params: np.ndarray  # x, y, gap, roll, pitch, yaw
    score: float
    ious: tuple[float, ...]  # 카메라별

    @property
    def cells(self):
        return self.seed.cells

    @property
    def xy(self):
        return (float(self.params[0]), float(self.params[1]))

    @property
    def yaw_deg(self):
        return float(self.params[5])


def evaluate(views, cells, params, details=False):
    x, y, gap, roll, pitch, yaw = params
    if not (0 <= gap <= GAP_MAX_MM and abs(roll) <= TILT_MAX_DEG and abs(pitch) <= TILT_MAX_DEG):
        return (-1.0, ()) if details else -1.0
    scores, ious = [], []
    for v in views:
        cam = tilted_camera(v.v.cam, cells, params)
        lab = render_faces(cam, FRAME, cells, yaw, (x, y), CUBE_MM, v.v.mask.shape)
        labels = lab[v.v.y0 : v.v.y1, v.v.x0 : v.v.x1]
        sil = labels > 0
        iou = float((sil & v.mcrop).sum() / max(1, (sil | v.mcrop).sum()))
        r2, top = shade_terms(labels, v.gray, v.mcrop)
        scores.append(iou + W_R2 * r2 + W_TOP * top)
        ious.append(iou)
    s = float(np.mean(scores))
    return (s, tuple(ious)) if details else s


def refine(views, scored) -> TiltFit:
    """scored: fit_views 결과 [(점수, PieceFit)]. 자세마다 기울기 9가지 중 2개에서 좌표 하강."""
    cands = []
    for _, seed in scored:
        guesses = [
            np.array([*seed.pose_mm[:2], 0.0, roll, pitch, seed.yaw_deg])
            for roll, pitch in itertools.product(TILT_SEEDS, repeat=2)
        ]
        for params in sorted(guesses, key=lambda a: evaluate(views, seed.cells, a), reverse=True)[
            :2
        ]:
            best = evaluate(views, seed.cells, params)
            for step in STEPS:
                for _ in range(5):
                    before = best
                    for delta in np.diag(step):
                        for d in (1.0, -1.0):
                            trial = params + d * delta
                            s = evaluate(views, seed.cells, trial)
                            if s > best:
                                params, best = trial, s
                    if before == best:
                        break
            cands.append((best, seed, params))
    best, seed, params = max(cands, key=lambda t: t[0])
    _, ious = evaluate(views, seed.cells, params, details=True)
    return TiltFit(seed, params, best, ious)


# ---------------- ③ 겉 꼭짓점 · 가림 ----------------
def surface_vertices(cells) -> np.ndarray:
    """세 축에서 모두 면이 바뀌는 칸 꼭짓점 (칸 단위, (N, 3)). 평평한 면의 블록 이음점은 빠진다."""
    cs = set(cells)
    box = list(itertools.product((0, 1), repeat=3))
    pts = sorted({tuple(np.add(c, o)) for c in cs for o in box})

    def is_corner(v):
        occ = np.array(
            [tuple(np.add(v, o)) in cs for o in itertools.product((-1, 0), repeat=3)]
        ).reshape(2, 2, 2)
        return all(np.diff(occ, axis=a).any() for a in range(3))

    return np.asarray([p for p in pts if is_corner(p)], float)


def vertices_world(fit: TiltFit, verts) -> np.ndarray:
    """칸 단위 꼭짓점 → 카메라 보정 좌표 mm (기울기는 TiltedCamera 가 투영 때 넣는다)."""
    a = math.radians(fit.yaw_deg)
    rot = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    xy = (verts[:, :2] * CUBE_MM - sp._cell_center(fit.cells, CUBE_MM)) @ rot.T + fit.xy
    return np.c_[FRAME.to_camera(xy), verts[:, 2] * CUBE_MM]


def visible(cam, fit: TiltFit, vertex) -> bool:
    """카메라 → 꼭짓점 광선이 다른 칸을 지나면 가려짐."""
    a = math.radians(fit.yaw_deg)
    rot = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    c = cam.center()
    start = (
        np.r_[
            (np.asarray(FRAME.point(c[:2])) - np.asarray(fit.xy)) @ rot
            + sp._cell_center(fit.cells, CUBE_MM),
            c[2],
        ]
        / CUBE_MM
    )
    direction = np.asarray(vertex, float) - start
    for cell in fit.cells:
        lo, hi = 0.0, 1.0 - 1e-6
        for ax in range(3):
            if abs(direction[ax]) < 1e-9:
                if not cell[ax] < start[ax] < cell[ax] + 1:
                    hi = -1.0
                    break
                continue
            near, far = sorted(
                (
                    (cell[ax] - start[ax]) / direction[ax],
                    (cell[ax] + 1 - start[ax]) / direction[ax],
                )
            )
            lo, hi = max(lo, near), min(hi, far)
        if hi - lo > 1e-6:
            return False
    return True


# ---------------- ④ 집기 ----------------
def top_layer_grasp(fit: TiltFit):
    """한 칸 폭(25+5mm) 후보 중 가장 높은 층. (Grasp, 두 접점 카메라 보정 좌표 (2, 3))."""
    from app.skills.grasp import plan_grasps

    choices = plan_grasps(fit.cells, fit.xy, fit.yaw_deg, CUBE_MM, CUBE_MM + 5)
    highest = max(z for _, _, z in fit.cells)
    g = next((g for g in choices if g.cells[0][2] == highest), None)
    if g is None:
        return None, None
    a = math.radians(g.yaw_deg)
    off = np.array([math.cos(a), math.sin(a), 0]) * g.width_mm / 2
    contacts = np.array([g.center_mm - off, g.center_mm + off])
    return g, np.c_[FRAME.to_camera(contacts[:, :2]), contacts[:, 2]]


def tilted_contacts(fit: TiltFit, g) -> np.ndarray:
    """두 접점을 기울기 · gap 까지 넣은 매트 좌표 mm (2, 3). (Codex pr144_contact_summary 의 endpoints)

    접점 폭은 한 칸(25mm)의 절반씩. plan_grasps 의 center_mm 은 바닥 자세 기준이라 여기서 기울인다.
    """
    x, y, gap, roll, pitch, yaw = fit.params
    a = math.radians(g.yaw_deg)
    vec = np.array([math.cos(a), math.sin(a), 0]) * CUBE_MM / 2
    feet = np.array([g.center_mm - vec, g.center_mm + vec])
    cr, cp = np.cos(np.deg2rad([roll, pitch]))
    sr, st = np.sin(np.deg2rad([roll, pitch]))
    tilt = np.array([[cp, st * sr, st * cr], [0, cr, -sr], [-st, cp * sr, cp * cr]])

    def transform(points):
        return ((points - [x, y, 0]) * [1, -1, 1]) @ tilt.T

    boxes = sp._cube_corners(fit.cells, yaw, (x, y), CUBE_MM).reshape(-1, 3)
    lift = gap - transform(boxes)[:, 2].min()
    return transform(feet) * [1, -1, 1] + [x, y, lift]


def contact_change(a, b) -> float:
    """두 접점 쌍의 차이 (mm): 순서를 바꿔 본 것 중 작은 쪽의, 두 점 중 큰 이동."""
    return float(min(np.linalg.norm(a - p, axis=1).max() for p in (b, b[::-1])))


# ---------------- ④-2 모델 마스크 ----------------
def _model_path() -> Path | None:
    """config/devices.yaml 의 models.soma_seg (D-17). 12/03 부터 저장소의 YOLO26n-seg (#155)."""
    import yaml

    cfg = yaml.safe_load((ROOT / "config/devices.yaml").read_text(encoding="utf-8"))
    p = ROOT / cfg["models"]["soma_seg"] / "best.xml"
    return p if p.exists() else None


MODEL = _model_path()
ERODE_PX = 0  # 모델 마스크를 이만큼 깎음 (--erode). 12/03 yolo11n Z 마스크가 라벨보다 5~10% 넘침


def predicted_mask(image_bgr, piece, model=MODEL, device="CPU"):
    """팀 YOLO 분할 모델에서 그 조각 마스크. 같은 조각이 0개 또는 2개 이상이면 None (Codex 규칙)."""
    from app.vision.backend import soma_segmentation

    if model is None:
        raise FileNotFoundError(
            "config/devices.yaml models.soma_seg 경로에 OpenVINO 모델(best.xml)이 없습니다"
        )
    preds = soma_segmentation(model, device, cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB))
    hits = [m for cls, _, m in preds if cls[:-2] == piece]  # "soma_b_0" → "soma_b"
    if len(hits) != 1:
        return None
    if ERODE_PX > 0:
        ker = np.ones((2 * ERODE_PX + 1,) * 2, np.uint8)
        return cv2.erode(hits[0].astype(np.uint8), ker).astype(bool)
    return hits[0]


# ---------------- ⑤ 사진별 2D 보정 (표시용) ----------------
def register_2d(lab, mask, gray):
    """모델 그림을 사진 안에서 2D 로 늘이고(sx, sy) 옮기고(dx, dy) 돌려(angle) 라벨에 맞춤.
    (보정된 면 번호 그림, params). ⚠️ 3D 자세와 무관한 표시용."""
    yy, xx = np.nonzero(mask)
    roi = (slice(max(yy.min() - 14, 0), yy.max() + 15), slice(max(xx.min() - 14, 0), xx.max() + 15))
    target, template = mask[roi], lab[roi]
    g = gray[roi].astype(float)
    center = np.array([xx.mean() - roi[1].start, yy.mean() - roi[0].start])

    def run(params):
        sx, sy, dx, dy, angle = params
        mat = cv2.getRotationMatrix2D(tuple(center), angle, 1.0)
        mat[:, :2] = mat[:, :2] @ np.diag([sx, sy])
        mat[:, 2] = center + [dx, dy] - mat[:, :2] @ center
        labels = cv2.warpAffine(template, mat, target.shape[::-1], flags=cv2.INTER_NEAREST)
        area = labels > 0
        overlap = (area & target).sum() / max((area | target).sum(), 1)
        shading, _ = shade_terms(labels, g, target)
        return overlap + 0.12 * shading, labels

    params = np.array([1.0, 1.0, 0.0, 0.0, 0.0])
    for steps in ((0.08, 0.08, 2, 2, 4), (0.035, 0.035, 1, 1, 2), (0.015, 0.015, 0.5, 0.5, 1)):
        for _ in range(6):
            for delta in np.diag(steps):
                params = max((params, params + delta, params - delta), key=lambda v: run(v)[0])
    out = np.zeros_like(lab)
    out[roi] = run(params)[1]
    return out, params


# ---------------- 실행 ----------------
def load_scene(piece, clip, frame_id, cams=("top", "side"), source="label"):
    """{카메라: (사진, 마스크, View)}. source="model" 이면 마스크를 팀 YOLO 로 얻는다
    (조각이 하나로 안 잡히면 None 반환). 라벨 마스크는 scene["_label"][카메라] 에 둔다."""
    names = list(yaml.safe_load((DATA / "data.yaml").read_text(encoding="utf-8"))["names"].values())
    models = load_cams((640, 480))
    out, labels = {}, {}
    for name in cams:
        photo = next((DATA / "images").glob(f"*/{clip}_{name}_f{int(frame_id):04d}.jpg"))
        image = cv2.imread(str(photo))
        lp = DATA / "labels" / photo.parent.name / photo.with_suffix(".txt").name
        poly = next(p for k, p in read_labels(lp, 640, 480, names) if k == piece)
        mask = labels[name] = poly_mask(poly, image.shape[:2])
        if source == "model":
            mask = predicted_mask(image, piece)
            if mask is None:
                return None
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        out[name] = (image, mask, View(mask, models[name], gray))
    out["_label"] = labels
    return out


def scene_views(scene):
    return {k: v for k, v in scene.items() if not k.startswith("_")}


def label_ious(scene, fit: TiltFit) -> dict:
    """맞춘 모델을 라벨 마스크와 비교한 IoU (모델 마스크로 맞췄을 때 정답 쪽 확인)."""
    out = {}
    for name, (_, mask, view) in scene_views(scene).items():
        cam = tilted_camera(view.v.cam, fit.cells, fit.params)
        lab = render_faces(cam, FRAME, fit.cells, fit.yaw_deg, fit.xy, CUBE_MM, mask.shape) > 0
        ref = scene["_label"][name]
        out[name] = float((lab & ref).sum() / max((lab | ref).sum(), 1))  # 반올림은 저장할 때만
    return out


def fit_scene(scene, shape) -> tuple[list, TiltFit]:
    views = [v for _, _, v in scene_views(scene).values()]
    scored = fit_views(views, shape, FRAME)
    return scored, refine(views, scored)


def draw_scene(scene, fit: TiltFit, title, grasp=False, register=False):
    verts = surface_vertices(fit.cells)
    world = vertices_world(fit, verts)
    g, contacts = top_layer_grasp(fit) if grasp else (None, None)
    panels, info = [], {}
    for name, (image, mask, _view) in scene_views(scene).items():
        cam = tilted_camera(_view.v.cam, fit.cells, fit.params)
        lab = render_faces(cam, FRAME, fit.cells, fit.yaw_deg, fit.xy, CUBE_MM, mask.shape)
        if register:
            lab, reg = register_2d(lab, mask, cv2.cvtColor(image, cv2.COLOR_BGR2GRAY))
            info[f"{name}_register"] = [round(float(v), 3) for v in reg]
        iou = np.count_nonzero((lab > 0) & mask) / max(np.count_nonzero((lab > 0) | mask), 1)
        proj = cam.project(world)
        seen = [uv for v, uv in zip(verts, proj, strict=True) if visible(cam, fit, v)]
        info[name] = {
            "iou": round(float(iou), 3),
            "visible": len(seen),
            "hidden": len(verts) - len(seen),
        }
        ys, xs = np.nonzero(mask | (lab > 0))
        x0, x1, y0, y1 = xs.min() - 8, xs.max() + 9, ys.min() - 8, ys.max() + 9
        x0, y0 = max(x0, 0), max(y0, 0)
        k = 5
        original = cv2.resize(image[y0:y1, x0:x1], None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
        marked = original.copy()
        for x, y in label_edges(lab):
            if x0 <= x < x1 and y0 <= y < y1:
                cv2.circle(marked, ((x - x0) * k + 2, (y - y0) * k + 2), 2, (255, 210, 70), -1)
        if not register:  # 2D 보정 뒤에는 3D 꼭짓점 위치가 안 맞으므로 생략
            for uv in seen:
                p = tuple(np.round((uv - [x0, y0] + 0.5) * k - 0.5).astype(int))
                cv2.circle(marked, p, 5, (0, 0, 0), -1, cv2.LINE_AA)
                cv2.circle(marked, p, 3, (0, 245, 255), -1, cv2.LINE_AA)
        if contacts is not None:
            ends = np.round((cam.project(contacts) - [x0, y0] + 0.5) * k - 0.5).astype(int)
            cv2.line(marked, tuple(ends[0]), tuple(ends[1]), (255, 0, 255), 2, cv2.LINE_AA)
            for pt in ends:
                cv2.circle(marked, tuple(pt), 6, (255, 0, 255), 2, cv2.LINE_AA)
        h, w = original.shape[:2]
        panel = np.full((max(420, h + 45), max(800, 2 * w + 12), 3), 28, np.uint8)
        cv2.putText(
            panel,
            f"{title} / {name.upper()}  IoU {iou:.0%}",
            (8, 25),
            0,
            0.65,
            (245, 245, 245),
            1,
            cv2.LINE_AA,
        )
        panel[40 : 40 + h, 4 : 4 + w] = original
        panel[40 : 40 + h, 8 + w : 8 + 2 * w] = marked
        panels.append(panel)
    width = max(p.shape[1] for p in panels)
    sheet = np.vstack(
        [
            cv2.copyMakeBorder(
                p, 0, 0, 0, width - p.shape[1], cv2.BORDER_CONSTANT, value=(28, 28, 28)
            )
            for p in panels
        ]
    )
    if g is not None:
        info["grasp"] = {
            "center_mm": [round(float(v), 1) for v in g.center_mm],
            "yaw_deg": g.yaw_deg,
            "width_mm": g.width_mm,
        }
    return sheet, info


def cmd_scene(a):
    scene = load_scene(a.label, a.clip, a.frame, tuple(a.cams), a.mask)
    if scene is None:
        sys.exit(f"모델이 {a.label} 을 사진마다 하나로 찾지 못함 → 보류")
    scored, fit = fit_scene(scene, a.shape)
    if a.mask == "model":
        print("라벨과 비교한 IoU:", {k: round(v, 3) for k, v in label_ious(scene, fit).items()})
    params = dict(
        zip(
            ("x", "y", "gap", "roll", "pitch", "yaw"), np.round(fit.params, 2).tolist(), strict=True
        )
    )
    print("바닥 자세 (Claude fit_views):", [(round(s, 3), f.posture, f.yaw_deg) for s, f in scored])
    print("6축:", params, "자세", fit.seed.posture, "IoU", [round(i, 3) for i in fit.ious])
    sheet, info = draw_scene(
        scene, fit, f"{a.label[-1].upper()}({a.shape[-1].upper()}) f{a.frame}", a.grasp, a.register
    )
    OUT.mkdir(parents=True, exist_ok=True)
    tag = "-reg" if a.register else ("-grasp" if a.grasp else "")
    tag += "-model" if a.mask == "model" else ""
    path = OUT / f"{a.label}-{a.shape}-{a.clip}-{a.frame}{tag}.png"
    cv2.imwrite(str(path), sheet)
    print(json.dumps(info, ensure_ascii=False))
    print("그림:", path)


PASS_IOU = 0.85  # Codex 비교용 문턱 (라벨과 겹침, 위 · 측면 둘 다)


def fit_source(cls, clip, idx, source):
    """한 순간 · 한 입력(label/model). A·B 는 두 모양 다 맞추고 위 · 측면 IoU 중 작은 쪽이 큰 것."""
    scene = load_scene(cls, clip, idx, source=source)
    if scene is None:
        return {"status": "missing_unique_detection"}, None
    raw = []  # (맞춘 IoU, 라벨 IoU, 저장용 dict). 고르기 · 판정은 반올림 전 값으로 (Codex 원본과 같게)
    for shape in ["soma_a", "soma_b"] if cls in ("soma_a", "soma_b") else [cls]:
        _, fit = fit_scene(scene, shape)
        g, _ = top_layer_grasp(fit)
        lab = list(label_ious(scene, fit).values())
        raw.append(
            (
                list(fit.ious),
                lab,
                {
                    "shape": shape,
                    "posture": fit.seed.posture,
                    "ious": [round(i, 3) for i in fit.ious],
                    "label_ious": [round(i, 3) for i in lab],
                    "params": np.round(fit.params, 2).tolist(),
                    "contacts_mm": None
                    if g is None
                    else np.round(tilted_contacts(fit, g), 2).tolist(),
                },
            )
        )
    ious, lab, best = max(raw, key=lambda r: min(r[0]))
    if clip.startswith("20261202"):
        status = "calibration_unverified"
    else:
        status = "outline_candidate" if min(lab) >= PASS_IOU else "outline_mismatch"
    return {"status": status, "results": [r[2] for r in raw], "best": best}, best


def cmd_all(a):
    """같은 순간 위 · 측면이 다 있는 조각마다 라벨 입력 · 모델 입력으로 6축 → jsonl + 요약."""
    import csv
    from collections import Counter, defaultdict

    names = list(yaml.safe_load((DATA / "data.yaml").read_text(encoding="utf-8"))["names"].values())
    groups = defaultdict(dict)
    seen = set()
    for r in csv.DictReader((DATA / "manifest.csv").open(encoding="utf-8")):
        if r["cam"] not in ("top", "side") or r["image"] in seen:
            continue
        seen.add(r["image"])
        lp = DATA / (r["image"].replace("images", "labels", 1).rsplit(".", 1)[0] + ".txt")
        for line in lp.read_text(encoding="utf-8").splitlines():
            k = (r["clip"], int(r["frame"]), names[int(line.split()[0])])
            groups[k][r["cam"]] = groups[k].get(r["cam"], 0) + 1
    if a.only:
        groups = {k: v for k, v in groups.items() if k[2] in a.only}
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / a.out
    rows = []
    with out.open("w", encoding="utf-8") as f:
        for (clip, idx, cls), cams in sorted(groups.items()):
            if not {"top", "side"} <= cams.keys():
                continue
            row = {"clip": clip, "frame": idx, "piece": cls}
            if max(cams["top"], cams["side"]) > 1:
                row["label"] = row["model"] = {"status": "ambiguous_instance"}
            else:
                row["label"], lb = fit_source(cls, clip, idx, "label")
                row["model"], mb = (
                    fit_source(cls, clip, idx, "model") if a.mask == "both" else ({}, None)
                )
                if lb and mb and lb["contacts_mm"] and mb["contacts_mm"]:
                    row["contact_change_mm"] = round(
                        contact_change(np.array(mb["contacts_mm"]), np.array(lb["contacts_mm"])), 2
                    )
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
            rows.append(row)
            print(
                f"  {len(rows)} {clip} {idx} {cls} {row['label'].get('status')} / "
                f"{row['model'].get('status')}",
                flush=True,
            )

    print(f"\n같은 순간 {len(rows)}건 → {out}")
    for src in ("label", "model"):
        c = Counter(r[src].get("status") for r in rows)
        print(f"- {src} 입력: {dict(c)}")
    print("\n| 조각 | 쌍 (보정 확인) | 라벨 입력 통과 | 모델 입력 통과 |")
    print("|---|---|---|---|")
    for p in sorted({r["piece"] for r in rows}):
        g = [r for r in rows if r["piece"] == p and not r["clip"].startswith("20261202")]
        ok_l = sum(r["label"].get("status") == "outline_candidate" for r in g)
        ok_m = sum(r["model"].get("status") == "outline_candidate" for r in g)
        print(f"| {p} | {len(g)} | {ok_l} | {ok_m} |")
    d = [
        r["contact_change_mm"]
        for r in rows
        if "contact_change_mm" in r and r["model"].get("status") == "outline_candidate"
    ]
    if d:
        print(
            f"\n모델 입력 통과 {len(d)}건의 접점 이동 (라벨 입력 대비): 중간값 {np.median(d):.2f}mm, "
            f"최대 {max(d):.2f}mm, 5mm 초과 {sum(v > 5 for v in d)}건"
        )


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scene", help="한 순간 맞추고 그림")
    s.add_argument("label", help="라벨 조각 이름 (사진에서 고를 조각)")
    s.add_argument("shape", help="맞출 모양 (거울상 시험이면 다른 이름)")
    s.add_argument("clip")
    s.add_argument("frame")
    s.add_argument("--cams", nargs="+", default=["top", "side"], choices=["top", "side"])
    s.add_argument("--grasp", action="store_true")
    s.add_argument("--register", action="store_true", help="사진별 2D 보정 (표시용)")
    s.add_argument("--mask", default="label", choices=["label", "model"], help="입력 마스크")
    al = sub.add_parser("all", help="같은 순간 전부 → logs/soma_codex/all.jsonl")
    al.add_argument("--mask", default="both", choices=["label", "both"], help="both = 모델 입력도")
    al.add_argument("--only", nargs="+", help="조각 이름으로 거르기")
    al.add_argument("--erode", type=int, default=0, help="모델 마스크 깎기 px")
    al.add_argument("--out", default="all.jsonl")
    a = ap.parse_args(argv)
    global ERODE_PX
    ERODE_PX = getattr(a, "erode", 0)
    {"scene": cmd_scene, "all": cmd_all}[a.cmd](a)


if __name__ == "__main__":
    main()
