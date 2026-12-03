"""소마 조각 자세 시험: 학습 데이터의 정답 윤곽(라벨)으로 app/vision/soma_pose.py 를 돌려 본다
(spike).

실행 (PowerShell, 레포 폴더에서):
    python spikes/soma_pose.py dataset C:\\Users\\lenovo\\soma_data\\soma_seg_v1_data_20261202
    python spikes/soma_pose.py dataset <폴더> --cam top --draw 12 --focal 480

하는 일
1. manifest.csv 에서 위(top) · 측면(side) 카메라 사진만 고른다. 12/02 영상은 카메라가 밀려
보정(11/30)과
   안 맞아서 기본으로 뺀다 (--all 로 포함).
2. config/camera_calibration.yaml 의 H 로 카메라 위치를 거꾸로 구하고 (CameraModel.from_homography),
   라벨 다각형을 마스크로 칠해 fit_piece_image 로 3D 자세 · 각도 · 위치를 맞춘다.
3. 표: 조각별 겹침(IoU), 넓이 비율, 뽑힌 층수. 위 · 측면이 같은 순간을 찍은 장면은 두 카메라 답의
   위치 차이(mm) · 각도 차이(°) · 자세가 같은지 = 정답 없이 할 수 있는 정확도 확인.
4. 그림: logs/soma_pose/ 에 마스크(초록) · 맞춘 조각(빨강).

고칠 숫자: CUBE_MM (한 칸), CAMS (카메라 이름 → 보정 이름), --focal (초점 거리 px, 안 주면 H 로
어림)
매트 원점은 상관없다 (두 카메라를 같은 CameraToMat 으로 비교) → (0, 0) 사용.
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
CAMS = {
    "top": "front",
    "side": "side",
}  # 데이터 카메라 이름 → 보정 이름 (위 카메라 = front, HP60C 0번)


def load_cams(size, focal):
    c = yaml.safe_load((ROOT / "config" / "camera_calibration.yaml").read_text(encoding="utf-8"))
    out = {}
    for k, v in CAMS.items():
        cam = sp.CameraModel.from_homography(np.array(c["cameras"][v]["H"], float), size, focal)
        out[k] = cam
        print(f"{k}: 초점 {cam.K[0, 0]:.0f}px, 카메라 위치 {cam.center().round(0)} mm")
    return out


def read_labels(path: Path, w: int, h: int, names: list[str]):
    for line in path.read_text(encoding="utf-8").splitlines():
        v = line.split()
        if len(v) >= 7:
            yield names[int(v[0])], np.array(v[1:], float).reshape(-1, 2) * [w, h]


def poly_mask(px, shape):
    m = np.zeros(shape, np.uint8)
    cv2.fillPoly(m, [np.round(px * 16).astype(np.int32)], 1, shift=4)
    return m.astype(bool)


def draw(img, px, fit, cam, frame):
    cv2.polylines(img, [np.round(px).astype(np.int32)], True, (0, 255, 0), 1)
    sil = sp.render_mask(
        cam, frame, fit.cells, fit.yaw_deg, fit.pose_mm[:2], CUBE_MM, img.shape[:2]
    )
    cs, _ = cv2.findContours(sil.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(img, cs, -1, (0, 0, 255), 1)
    u, v = px.mean(axis=0)
    txt = f"{fit.piece[-1].upper()} {fit.yaw_deg:.0f}d L{fit.layers} {fit.iou:.2f}"
    cv2.putText(img, txt, (int(u) - 35, int(v) - 28), 0, 0.42, (0, 0, 255), 1)


def yaw_diff(a, b, period):
    d = (a - b) % period
    return min(d, period - d)


def cmd_dataset(a):
    root = Path(a.folder)
    names = list(yaml.safe_load((root / "data.yaml").read_text(encoding="utf-8"))["names"].values())
    cams = load_cams((640, 480), a.focal)
    frame = sp.CameraToMat((0.0, 0.0))
    rows = list(csv.DictReader((root / "manifest.csv").open(encoding="utf-8")))
    rows = [
        r for r in rows if r["cam"] in a.cam and (a.all or not r["clip"].startswith("20261202"))
    ]
    images = {}
    for r in rows:
        images.setdefault(r["image"], r)
    if a.limit:
        images = dict(list(images.items())[: a.limit])
    out_dir = ROOT / "logs" / "soma_pose"
    out_dir.mkdir(parents=True, exist_ok=True)
    stats = defaultdict(list)
    by_moment = defaultdict(dict)  # (clip, frame) → {(cam, piece): fit}
    drawn, t0 = 0, time.time()
    for n, (img_rel, r) in enumerate(images.items(), 1):
        img = cv2.imread(str(root / img_rel))
        h, w = img.shape[:2]
        lab = root / (img_rel.replace("images", "labels", 1).rsplit(".", 1)[0] + ".txt")
        labels = list(read_labels(lab, w, h, names))
        for piece, px in labels:
            fits = sp.fit_piece_image(poly_mask(px, (h, w)), piece, cams[r["cam"]], frame, CUBE_MM)
            if not fits:
                continue
            fit = fits[0]
            stats[(r["cam"], piece)].append((fit.iou, fit.area_ratio, fit.layers))
            by_moment[(r["clip"], r["frame"])][(r["cam"], piece)] = fit
            draw(img, px, fit, cams[r["cam"]], frame)
        if drawn < a.draw and (len(labels) > 1 or n % 25 == 0):
            cv2.imwrite(str(out_dir / f"{drawn:02d}_{Path(img_rel).stem}.png"), img)
            drawn += 1
        if n % 50 == 0:
            print(f"  … {n}/{len(images)}장 ({time.time() - t0:.0f}초)", flush=True)
    print(f"\n사진 {len(images)}장, 카메라 {a.cam}, 12/02 포함={a.all}, {time.time() - t0:.0f}초\n")
    print(
        "| 카메라 | 조각 | 개수 | 겹침 IoU 중간값 | IoU<0.8 비율 | 넓이 비율 중간값 | 뽑힌 층수 |"
    )
    print("|---|---|---|---|---|---|---|")
    for (cam, piece), v in sorted(stats.items()):
        ious = [x[0] for x in v]
        lay = defaultdict(int)
        for x in v:
            lay[x[2]] += 1
        print(
            f"| {cam} | {piece} | {len(v)} | {statistics.median(ious):.3f} | "
            f"{sum(i < 0.8 for i in ious) / len(ious):.0%} | "
            f"{statistics.median(x[1] for x in v):.2f} | {dict(sorted(lay.items()))} |"
        )
    pairs = []
    for fits in by_moment.values():
        for (cam, piece), f in fits.items():
            g = fits.get(("side", piece))
            if cam == "top" and g:
                period = next(
                    p.period_deg
                    for p in sp.resting_postures(sp.SHAPES[piece])
                    if p.index == f.posture
                )
                pairs.append(
                    (
                        piece,
                        math.dist(f.pose_mm[:2], g.pose_mm[:2]),
                        yaw_diff(f.yaw_deg, g.yaw_deg, period) if f.posture == g.posture else None,
                        f.posture == g.posture,
                    )
                )
    if pairs:
        d = [p[1] for p in pairs]
        y = [p[2] for p in pairs if p[2] is not None]
        print(f"\n위 · 측면이 같은 순간을 본 조각 {len(pairs)}개")
        print(f"- 위치 차이: 중간값 {statistics.median(d):.1f} mm, 최대 {max(d):.1f} mm")
        print(f"- 같은 자세로 본 비율: {sum(p[3] for p in pairs) / len(pairs):.0%}")
        if y:
            print(
                f"- (같은 자세일 때) 각도 차이: 중간값 {statistics.median(y):.1f}°, "
                f"최대 {max(y):.1f}°"
            )
        for p in sorted(pairs, key=lambda p: -p[1])[:5]:
            print(f"  가장 다른 것: {p[0]} 위치 {p[1]:.1f}mm 각도 {p[2]} 같은 자세 {p[3]}")
    print(f"\n그림 {drawn}장: {out_dir}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("dataset", help="학습 데이터 라벨로 시험")
    d.add_argument("folder")
    d.add_argument("--cam", nargs="+", default=["top", "side"], choices=list(CAMS))
    d.add_argument("--all", action="store_true", help="12/02 영상도 포함 (카메라가 밀린 때)")
    d.add_argument("--draw", type=int, default=12)
    d.add_argument("--limit", type=int, default=0, help="앞에서 이만큼만 (빠른 시험)")
    d.add_argument("--focal", type=float, default=None, help="초점 거리 px (안 주면 H 로 어림)")
    a = ap.parse_args(argv)
    {"dataset": cmd_dataset}[a.cmd](a)


if __name__ == "__main__":
    main()
