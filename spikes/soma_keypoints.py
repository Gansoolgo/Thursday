"""소마 조각: 색으로 어떤 조각인지 → 꼭짓점으로 자세 · 각도 (spike, #7).

실행 (PowerShell, 레포 폴더에서):
    python spikes/soma_keypoints.py <데이터 폴더> --cam top side --draw 16

하는 일
1. 색: 학습(train) 라벨 안 픽셀의 Lab 색 중간값 = 조각별 대표색. 검증(val) 라벨에서 가장 가까운
   대표색으로 조각 이름을 맞혀 본다 (색만으로 조각 구분이 되는지).
2. 꼭짓점: 마스크 윤곽을 다각형으로 줄여 꺾이는 점을 찍는다 (cornerSubPix 로 다듬음).
3. 자세 · 각도: soma_pose 의 놓일 수 있는 자세마다, 각도를 돌려 가며 3D 조각을 사진에 그리고
   그린 실루엣의 꼭짓점과 찍은 꼭짓점의 거리(챔퍼, px)를 잰다.
   점수 = IoU - W_VERT × (챔퍼 / 조각 크기). 실루엣 겹침만 보는 지금 방식(fit_piece_image)과 비교.
4. 정답 없이 채점
   - 위 · 측면이 같은 순간: 두 카메라 답의 자세가 같은 비율, 각도 차이
   - 같은 영상에서 조각이 안 움직인 이웃 프레임(중심 이동 < 2px): 자세가 바뀐 비율, 각도 흔들림
5. 그림: logs/soma_keypoints/ 에 마스크(초록) · 찍은 꼭짓점(노랑) · 지금 방식(파랑) · 새 방식(빨강)
"""

from __future__ import annotations

import argparse
import csv
import math
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.vision import soma_pose as sp  # noqa: E402

CUBE_MM = 25.0
CAMS = {"top": "front", "side": "side"}
W_VERT = 1.0  # 꼭짓점 거리 무게 (챔퍼 / 조각 크기 에 곱함)
STEP_DEG = 6.0


# ---------------- 데이터 ----------------
def read_labels(path: Path, w: int, h: int, names: list[str]):
    for line in path.read_text(encoding="utf-8").splitlines():
        v = line.split()
        if len(v) >= 7:
            yield names[int(v[0])], np.array(v[1:], float).reshape(-1, 2) * [w, h]


def poly_mask(px, shape):
    m = np.zeros(shape, np.uint8)
    cv2.fillPoly(m, [np.round(px * 16).astype(np.int32)], 1, shift=4)
    return m.astype(bool)


def load_cams(size):
    c = yaml.safe_load((ROOT / "config" / "camera_calibration.yaml").read_text(encoding="utf-8"))
    return {
        k: sp.CameraModel.from_homography(np.array(c["cameras"][v]["H"], float), size)
        for k, v in CAMS.items()
    }


# ---------------- ① 색 ----------------
def piece_color(img_lab, mask) -> np.ndarray:
    """마스크 안쪽(가장자리 2px 뺌) 색의 Lab a·b 히스토그램 8×8 (밝기 L 은 안 씀 = 그늘에 덜 흔들림).

    12/03 비교 (영상 하나씩 빼기 1296개): a·b 히스토그램 + 카메라별 대표값 98.8% >
    Lab 중간값 kNN5 95.4% > Lab 중간값 대표값 89.0%.
    """
    inner = cv2.erode(mask.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)
    if inner.sum() < 20:
        inner = mask
    L = img_lab[inner].reshape(-1, 3)
    h = np.histogram2d(L[:, 1], L[:, 2], bins=8, range=[[96, 192], [80, 192]])[0].ravel()
    return h / max(len(L), 1)


def nearest_color(feat, protos: dict[str, np.ndarray]) -> str:
    return min(protos, key=lambda k: float(np.linalg.norm(feat - protos[k])))


# ---------------- ② 꼭짓점 ----------------
def corners_from_mask(mask, gray=None, eps_frac: float = 0.035) -> np.ndarray:
    """마스크 윤곽을 다각형으로 줄인 꼭짓점 (N, 2) 픽셀."""
    m = mask.astype(np.uint8)
    cs, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not cs:
        return np.zeros((0, 2))
    c = max(cs, key=cv2.contourArea)
    eps = eps_frac * cv2.arcLength(c, True)
    pts = cv2.approxPolyDP(c, eps, True).reshape(-1, 2).astype(np.float32)
    if gray is not None and len(pts):
        crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 0.05)
        pts = cv2.cornerSubPix(gray, pts.reshape(-1, 1, 2).copy(), (2, 2), (-1, -1), crit)
    return pts.reshape(-1, 2).astype(float)


def chamfer(a, b) -> float:
    """두 점 집합의 평균 최근접 거리 (양방향 평균)."""
    if not len(a) or not len(b):
        return 1e9
    d = np.linalg.norm(a[:, None, :] - b[None, :, :], axis=2)
    return float((d.min(axis=1).mean() + d.min(axis=0).mean()) / 2)


# ---------------- ②-2 안쪽 모서리 ----------------
_DIRS = [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)]


def render_faces(cam, frame, cells, yaw_deg, center_xy, cube, shape) -> np.ndarray:
    """조각의 보이는 면을 '면 방향 번호(1~6)' 로 칠한 그림 (0 = 바깥). 먼 면부터 칠해 가림 처리.

    방향이 다른 면끼리 만나는 선 = 윤곽 + 안쪽 모서리. 같은 방향으로 이어진 면(칸 사이 이음매)은
    같은 번호라 선이 안 생긴다.
    """
    a = math.radians(yaw_deg)
    rot = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    c0 = sp._cell_center(cells, cube)
    cellset = set(cells)
    cam_c = cam.center()

    def to_cam(p):  # 조각 자기 좌표(칸 단위) (N, 3) → 카메라 보정 좌표 mm
        p = np.asarray(p, float) * cube
        xy = (p[:, :2] - c0) @ rot.T + np.asarray(center_xy, float)
        return np.c_[frame.to_camera(xy), p[:, 2]]

    faces = []
    for x, y, z in cells:
        cc = to_cam([(x + 0.5, y + 0.5, z + 0.5)])[0]
        for k, (dx, dy, dz) in enumerate(_DIRS):
            if (x + dx, y + dy, z + dz) in cellset or (dz == -1 and z == 0):
                continue  # 붙은 면 · 바닥면
            ax = [i for i in range(3) if (dx, dy, dz)[i] == 0]
            q = []
            for s, t in ((0, 0), (1, 0), (1, 1), (0, 1)):
                v = [x + 0.5 + dx * 0.5, y + 0.5 + dy * 0.5, z + 0.5 + dz * 0.5]
                v[ax[0]] = (x, y, z)[ax[0]] + s
                v[ax[1]] = (x, y, z)[ax[1]] + t
                q.append(v)
            q3 = to_cam(q)
            fc = q3.mean(axis=0)
            if np.dot(fc - cc, cam_c - fc) <= 0:
                continue  # 카메라 반대쪽 면
            faces.append((float(np.linalg.norm(cam_c - fc)), k + 1, q3))
    img = np.zeros(shape, np.uint8)
    for _, lab, q3 in sorted(faces, key=lambda f: -f[0]):
        px = np.round(cam.project(q3) * 16).astype(np.int32)
        cv2.fillConvexPoly(img, px, lab, shift=4)
    return img


def label_edges(lab) -> np.ndarray:
    """면 번호 그림에서 번호가 바뀌는 픽셀 (N, 2) = 모델 모서리."""
    e = np.zeros(lab.shape, bool)
    e[:, 1:] |= lab[:, 1:] != lab[:, :-1]
    e[1:, :] |= lab[1:, :] != lab[:-1, :]
    ys, xs = np.nonzero(e)
    return np.c_[xs, ys]


def image_edge_dist(gray, mask, lo=30, hi=90) -> np.ndarray:
    """사진 밝기 경계(Canny, 마스크 둘레 안) 까지의 거리 그림 (px)."""
    g = cv2.GaussianBlur(gray, (3, 3), 0)
    e = cv2.Canny(g, lo, hi)
    near = cv2.dilate(mask.astype(np.uint8), np.ones((7, 7), np.uint8)).astype(bool)
    e[~near] = 0
    return cv2.distanceTransform((e == 0).astype(np.uint8), cv2.DIST_L2, 3)


EDGE_CLIP = 6.0


def fit_edges(mask, piece, cam, frame, dist, w_edge=1.0, step_deg=STEP_DEG):
    """점수 = IoU - w_edge × (모델 모서리 → 사진 경계 평균 거리, EDGE_CLIP px 에서 자름) / EDGE_CLIP.
    [(점수, PieceFit, 평균거리px)] 자세마다 하나, 좋은 순."""
    v = sp._View(mask, cam)
    if not v.ok:
        return []
    y0, y1, x0, x1 = v.y0, v.y1, v.x0, v.x1
    dcrop = dist[y0:y1, x0:x1]

    def evaluate(p, yaw):
        xy = v.align(frame, p, yaw, CUBE_MM)
        lab = render_faces(cam, frame, p.cells, yaw, xy, CUBE_MM, mask.shape)
        iou = v.iou(lab > 0)
        e = label_edges(lab[y0:y1, x0:x1])
        ed = float(np.minimum(dcrop[e[:, 1], e[:, 0]], EDGE_CLIP).mean()) if len(e) else EDGE_CLIP
        return iou - w_edge * ed / EDGE_CLIP, iou, ed, xy

    out = []
    for p in sp.resting_postures(sp.SHAPES[piece]):
        grid = np.arange(0.0, p.period_deg, step_deg)
        sc = [evaluate(p, y)[0] for y in grid]
        best = (-9.0, 0.0)
        for yaw in grid[np.argsort(sc)[::-1][:3]]:
            for step in (step_deg / 3, step_deg / 12):
                fine = np.arange(yaw - 3 * step, yaw + 3 * step + 1e-9, step)
                yaw = float(max(fine, key=lambda y, p=p: evaluate(p, y)[0]))
            best = max(best, (evaluate(p, yaw)[0], yaw))
        s, iou, ed, xy = evaluate(p, best[1])
        yaw = (best[1] + p.period_deg / 2) % p.period_deg - p.period_deg / 2
        fit = sp.PieceFit(
            piece,
            p.index,
            p.cells,
            round(yaw, 2),
            (round(float(xy[0]), 2), round(float(xy[1]), 2), p.layers * CUBE_MM / 2),
            p.layers,
            round(iou, 4),
            0.0,
        )
        out.append((s, fit, ed))
    return sorted(out, key=lambda t: -t[0])


# ---------------- ③ 자세 · 각도 ----------------
def fit_keypoints(mask, piece, cam, frame, corners, w_vert=W_VERT, step_deg=STEP_DEG):
    """[(점수, PieceFit, 챔퍼px, 모델꼭짓점)] 자세마다 하나, 좋은 순."""
    v = sp._View(mask, cam)
    if not v.ok:
        return []
    ys, xs = np.nonzero(mask)
    size = max(np.ptp(xs), np.ptp(ys), 1)

    def evaluate(p, yaw):
        xy = v.align(frame, p, yaw, CUBE_MM)
        sil = v.render(frame, p.cells, yaw, xy, CUBE_MM)
        iou = v.iou(sil)
        mc = corners_from_mask(sil)
        ch = chamfer(corners, mc)
        return iou - w_vert * ch / size, iou, ch, xy, mc

    out = []
    for p in sp.resting_postures(sp.SHAPES[piece]):
        grid = np.arange(0.0, p.period_deg, step_deg)
        sc = [evaluate(p, y)[0] for y in grid]
        best = (-9.0, 0.0)
        for yaw in grid[np.argsort(sc)[::-1][:3]]:
            for step in (step_deg / 3, step_deg / 12):
                fine = np.arange(yaw - 3 * step, yaw + 3 * step + 1e-9, step)
                yaw = float(max(fine, key=lambda y, p=p: evaluate(p, y)[0]))
            best = max(best, (evaluate(p, yaw)[0], yaw))
        s, iou, ch, xy, mc = evaluate(p, best[1])
        yaw = (best[1] + p.period_deg / 2) % p.period_deg - p.period_deg / 2
        fit = sp.PieceFit(
            piece,
            p.index,
            p.cells,
            round(yaw, 2),
            (round(float(xy[0]), 2), round(float(xy[1]), 2), p.layers * CUBE_MM / 2),
            p.layers,
            round(iou, 4),
            0.0,
        )
        out.append((s, fit, ch, mc))
    return sorted(out, key=lambda t: -t[0])


# ---------------- 채점 ----------------
def period_of(piece, posture) -> float:
    return next(p.period_deg for p in sp.resting_postures(sp.SHAPES[piece]) if p.index == posture)


def yaw_diff(a, b, period):
    d = (a - b) % period
    return min(d, period - d)


def summarize(name, fits_by_key, centers):
    """fits_by_key: (clip, frame, cam, piece) → PieceFit."""
    # 위 · 측면 같은 순간
    pairs = []
    for (clip, fr, cam, piece), f in fits_by_key.items():
        g = fits_by_key.get((clip, fr, "side", piece))
        if cam == "top" and g:
            same = f.posture == g.posture
            yd = yaw_diff(f.yaw_deg, g.yaw_deg, period_of(piece, f.posture)) if same else None
            pairs.append((same, yd, math.dist(f.pose_mm[:2], g.pose_mm[:2])))
    # 안 움직인 이웃 프레임
    seq = defaultdict(list)
    for (clip, fr, cam, piece), f in fits_by_key.items():
        seq[(clip, cam, piece)].append((int(fr), f, centers[(clip, fr, cam, piece)]))
    still = []
    for v in seq.values():
        v.sort(key=lambda t: t[0])
        for (_, f1, c1), (_, f2, c2) in zip(v, v[1:], strict=False):
            if math.dist(c1, c2) < 2.0:
                same = f1.posture == f2.posture
                yd = (
                    yaw_diff(f1.yaw_deg, f2.yaw_deg, period_of(f1.piece, f1.posture))
                    if same
                    else None
                )
                still.append((same, yd))
    r = {"방식": name}
    if pairs:
        ys = [p[1] for p in pairs if p[1] is not None]
        r["위·측면 쌍"] = len(pairs)
        r["위·측면 같은 자세"] = f"{sum(p[0] for p in pairs) / len(pairs):.0%}"
        r["위·측면 각도차 중간값"] = f"{statistics.median(ys):.1f}°" if ys else "-"
        r["위·측면 위치차 중간값"] = f"{statistics.median(p[2] for p in pairs):.1f}mm"
    if still:
        ys = [s[1] for s in still if s[1] is not None]
        r["정지 이웃 쌍"] = len(still)
        r["정지 자세 바뀜"] = f"{sum(not s[0] for s in still) / len(still):.0%}"
        r["정지 각도 흔들림 중간값"] = f"{statistics.median(ys):.1f}°" if ys else "-"
        r["정지 각도 흔들림 >10°"] = f"{sum(y > 10 for y in ys) / max(len(ys), 1):.0%}"
    return r


def draw_fit(img, fit, cam, frame, color):
    sil = sp.render_mask(
        cam, frame, fit.cells, fit.yaw_deg, fit.pose_mm[:2], CUBE_MM, img.shape[:2]
    )
    cs, _ = cv2.findContours(sil.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(img, cs, -1, color, 1)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("folder")
    ap.add_argument("--cam", nargs="+", default=["top", "side"], choices=list(CAMS))
    ap.add_argument("--all", action="store_true", help="12/02 영상도 포함 (카메라가 밀린 때)")
    ap.add_argument("--draw", type=int, default=16)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--w-vert", type=float, default=W_VERT)
    ap.add_argument("--w-edge", type=float, default=1.0)
    a = ap.parse_args(argv)

    root = Path(a.folder)
    names = list(yaml.safe_load((root / "data.yaml").read_text(encoding="utf-8"))["names"].values())
    rows = list(csv.DictReader((root / "manifest.csv").open(encoding="utf-8")))
    images = {}
    for r in rows:
        images.setdefault(r["image"], r)

    # ① 색: 영상(clip) 하나씩 통째로 빼고, 나머지로 만든 카메라별 대표값에 가장 가까운 조각
    samples = []  # (clip, cam, piece, feat)
    for img_rel, r in images.items():
        img = cv2.imread(str(root / img_rel))
        h, w = img.shape[:2]
        lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB).astype(float)
        lp = root / (img_rel.replace("images", "labels", 1).rsplit(".", 1)[0] + ".txt")
        for piece, px in read_labels(lp, w, h, names):
            samples.append((r["clip"], r["cam"], piece, piece_color(lab, poly_mask(px, (h, w)))))
    conf = defaultdict(int)
    for clip, cam, piece, f in samples:
        g = defaultdict(list)
        for c2, cam2, p2, f2 in samples:
            if c2 != clip and cam2 == cam:
                g[p2].append(f2)
        protos = {p: np.median(v, axis=0) for p, v in g.items()}
        conf[(piece, nearest_color(f, protos))] += 1
    ok = sum(n for (t, p), n in conf.items() if t == p)
    print(f"\n## ① 색만으로 조각 맞히기 (영상 하나씩 빼기, {len(samples)}개)")
    print(f"정답 {ok}/{len(samples)} = {ok / len(samples):.1%}")
    wrong = {k: n for k, n in conf.items() if k[0] != k[1]}
    if wrong:
        print("틀린 것 (정답→예측: 개수):", wrong)

    # ②③ 자세
    cams = load_cams((640, 480))
    frame = sp.CameraToMat((0.0, 0.0))
    sel = {
        k: r
        for k, r in images.items()
        if r["cam"] in a.cam and (a.all or not r["clip"].startswith("20261202"))
    }
    if a.limit:
        sel = dict(list(sel.items())[: a.limit])
    out_dir = ROOT / "logs" / "soma_keypoints"
    out_dir.mkdir(parents=True, exist_ok=True)
    old, new, edge, centers = {}, {}, {}, {}
    n_corners = defaultdict(list)
    drawn, t0 = 0, time.time()
    for n, (img_rel, r) in enumerate(sel.items(), 1):
        img = cv2.imread(str(root / img_rel))
        h, w = img.shape[:2]
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        lp = root / (img_rel.replace("images", "labels", 1).rsplit(".", 1)[0] + ".txt")
        labels = list(read_labels(lp, w, h, names))
        cam = cams[r["cam"]]
        for piece, px in labels:
            mask = poly_mask(px, (h, w))
            key = (r["clip"], r["frame"], r["cam"], piece)
            centers[key] = tuple(px.mean(axis=0))
            f_old = sp.fit_piece_image(mask, piece, cam, frame, CUBE_MM)
            corners = corners_from_mask(mask, gray)
            n_corners[piece].append(len(corners))
            f_new = fit_keypoints(mask, piece, cam, frame, corners, a.w_vert)
            f_edge = fit_edges(mask, piece, cam, frame, image_edge_dist(gray, mask), a.w_edge)
            if not f_old or not f_new or not f_edge:
                continue
            old[key], new[key], edge[key] = f_old[0], f_new[0][1], f_edge[0][1]
            fe = f_edge[0][1]
            lab = render_faces(cam, frame, fe.cells, fe.yaw_deg, fe.pose_mm[:2], CUBE_MM, (h, w))
            for x, y in label_edges(lab):
                img[y, x] = (255, 0, 255)
            # 가려진 꼭짓점까지 전부 = 맞춘 모델의 정육면체 꼭짓점 (흰 점)
            for k in sp._cube_corners(fe.cells, fe.yaw_deg, fe.pose_mm[:2], CUBE_MM):
                for uv in cam.project(np.c_[frame.to_camera(k[:, :2]), k[:, 2]]):
                    cv2.circle(img, (int(round(uv[0])), int(round(uv[1]))), 1, (255, 255, 255), -1)
            u, v = px.mean(axis=0)
            cv2.putText(
                img,
                f"edge P{fe.posture} {fe.yaw_deg:.0f}",
                (int(u) - 40, int(v) - 46),
                0,
                0.38,
                (255, 0, 255),
                1,
            )
            cv2.polylines(img, [np.round(px).astype(np.int32)], True, (0, 255, 0), 1)
            draw_fit(img, f_old[0], cam, frame, (255, 0, 0))
            draw_fit(img, f_new[0][1], cam, frame, (0, 0, 255))
            for x, y in corners:
                cv2.circle(img, (int(round(x)), int(round(y))), 2, (0, 255, 255), -1)
            u, v = px.mean(axis=0)
            fo, fn = f_old[0], f_new[0][1]
            cv2.putText(
                img,
                f"old P{fo.posture} {fo.yaw_deg:.0f}",
                (int(u) - 40, int(v) - 34),
                0,
                0.38,
                (255, 0, 0),
                1,
            )
            cv2.putText(
                img,
                f"new P{fn.posture} {fn.yaw_deg:.0f}",
                (int(u) - 40, int(v) - 22),
                0,
                0.38,
                (0, 0, 255),
                1,
            )
        if drawn < a.draw and labels and n % max(len(sel) // max(a.draw, 1), 1) == 0:
            crop_img = img
            cv2.imwrite(str(out_dir / f"{drawn:02d}_{Path(img_rel).stem}.png"), crop_img)
            drawn += 1
        if n % 50 == 0:
            print(f"  … {n}/{len(sel)}장 ({time.time() - t0:.0f}초)", flush=True)

    print(
        "\n## ② 찍힌 꼭짓점 수 (중간값)\n",
        {k: statistics.median(v) for k, v in sorted(n_corners.items())},
    )
    agree = sum(old[k].posture == new[k].posture for k in old)
    print(
        f"\n## ③ 지금 방식 vs 꼭짓점 방식 (사진 {len(sel)}장, 조각 {len(old)}개, {time.time() - t0:.0f}초)"
    )
    print(f"두 방식이 같은 자세를 고른 비율: {agree / max(len(old), 1):.0%}")
    agree_e = sum(old[k].posture == edge[k].posture for k in old)
    print(f"지금 방식과 안쪽 모서리 방식이 같은 자세를 고른 비율: {agree_e / max(len(old), 1):.0%}")
    rows_out = [
        summarize("지금(실루엣 IoU)", old, centers),
        summarize("바깥 꼭짓점+IoU", new, centers),
        summarize("안쪽 모서리+IoU", edge, centers),
    ]
    keys = list(dict.fromkeys(k for r in rows_out for k in r))
    print("| " + " | ".join(keys) + " |")
    print("|" + "---|" * len(keys))
    for r in rows_out:
        print("| " + " | ".join(str(r.get(k, "-")) for k in keys) + " |")

    # 조각 모양별
    print("\n## ④ 조각 모양별")
    for piece in sorted({k[3] for k in old}):
        sub = [
            (nm, {k: f for k, f in d.items() if k[3] == piece})
            for nm, d in (
                ("지금(실루엣 IoU)", old),
                ("바깥 꼭짓점+IoU", new),
                ("안쪽 모서리+IoU", edge),
            )
        ]
        rows_p = [summarize(nm, d, centers) for nm, d in sub]
        n = len(sub[0][1])
        agree_p = sum(old[k].posture == edge[k].posture for k in sub[0][1])
        print(f"\n### {piece} (조각 {n}개, 지금↔안쪽 모서리 같은 자세 {agree_p / max(n, 1):.0%})")
        keys = list(dict.fromkeys(k for r in rows_p for k in r))
        print("| " + " | ".join(keys) + " |")
        print("|" + "---|" * len(keys))
        for r in rows_p:
            print("| " + " | ".join(str(r.get(k, "-")) for k in keys) + " |")

    # 다시 분석할 수 있게 결과 저장
    import json

    dump = [
        {
            "clip": k[0],
            "frame": k[1],
            "cam": k[2],
            "piece": k[3],
            "center_px": list(centers[k]),
            **{
                f"{nm}_{a}": getattr(d[k], a)
                for nm, d in (("old", old), ("corner", new), ("edge", edge))
                for a in ("posture", "yaw_deg", "iou")
            },
            **{
                f"{nm}_xy": list(d[k].pose_mm[:2])
                for nm, d in (("old", old), ("corner", new), ("edge", edge))
            },
        }
        for k in old
    ]
    (out_dir / "fits.json").write_text(
        json.dumps(dump, ensure_ascii=False, indent=0), encoding="utf-8"
    )
    print(f"\n그림 {drawn}장: {out_dir}")


if __name__ == "__main__":
    main()
