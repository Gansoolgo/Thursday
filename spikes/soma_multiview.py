"""소마 조각 자세: 윗면 밝기 + 두 카메라 동시 + 애매하면 보류 (spike, #7).

실행 (PowerShell, 레포 폴더에서):
    python spikes/soma_multiview.py <데이터 폴더> --draw 12

점수 (카메라 한 대)
    IoU + W_R2 × 면 밝기 설명력 + W_TOP × 윗면이 옆면보다 밝은 정도
  - 면 밝기 설명력 R²: 모델이 칠한 면(윗면 · 옆면 4개)마다 사진 밝기 평균을 내면, 사진 밝기
    흩어짐의 몇 %가 설명되나 (0~1). 자세가 맞으면 면 경계에서 밝기가 바뀌어 커진다.
  - 윗면 밝기: tanh((윗면 평균 - 옆면 평균) / 15). 조명이 위에 있어 윗면이 밝다는 가정.
두 카메라: 같은 순간 위 · 측면 마스크에 조각 하나를 놓고 두 카메라 점수의 평균이 큰 자세.
보류: 1등 자세와 (다른) 2등 자세의 점수 차 < 문턱이면 '모름'.

채점 (정답 자세 라벨이 없어서)
  A. 카메라 한 대: 위 · 측면 같은 순간 자세 일치, 안 움직인 이웃 프레임 흔들림 (지금 방식과 비교)
  B. 보류: 문턱별 보류 비율과, 보류 안 한 쌍의 위 · 측면 자세 일치
  C. 두 카메라: 안 움직인 이웃 프레임 흔들림, 카메라 한 대 답과 같은 비율
"""

from __future__ import annotations

import argparse
import csv
import json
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
from spikes.soma_keypoints import (  # noqa: E402
    CUBE_MM,
    STEP_DEG,
    load_cams,
    period_of,
    poly_mask,
    read_labels,
    render_faces,
    yaw_diff,
)

W_R2 = 0.5
W_TOP = 0.2
TOP_LABEL = 5  # render_faces 의 +z 면 번호
MIN_FACE_PX = 8
HOLD_GRID = (0.01, 0.02, 0.05, 0.1)


# ---------------- 밝기 점수 ----------------
def shade_terms(lab_crop, gray_crop, mask_crop) -> tuple[float, float]:
    """(R², 윗면-옆면 밝기 차 tanh). 비교할 면이 없으면 0."""
    inside = mask_crop & (lab_crop > 0)
    if inside.sum() < 2 * MIN_FACE_PX:
        return 0.0, 0.0
    g = gray_crop[inside]
    lab = lab_crop[inside]
    sst = float(((g - g.mean()) ** 2).sum())
    if sst <= 1e-6:
        return 0.0, 0.0
    sse = 0.0
    means = {}
    for k in np.unique(lab):
        v = g[lab == k]
        sse += float(((v - v.mean()) ** 2).sum())
        if len(v) >= MIN_FACE_PX:
            means[int(k)] = float(v.mean())
    r2 = 1.0 - sse / sst
    top = means.get(TOP_LABEL)
    sides = [m for k, m in means.items() if k != TOP_LABEL]
    t = math.tanh((top - float(np.mean(sides))) / 15.0) if top is not None and sides else 0.0
    return r2, t


class View:
    """카메라 한 대: 마스크 · 밝기 · 비교 범위."""

    def __init__(self, mask, cam, gray):
        self.v = sp._View(mask, cam)
        self.ok = self.v.ok
        if not self.ok:
            return
        v = self.v
        self.gray = cv2.GaussianBlur(gray, (3, 3), 0).astype(float)[v.y0 : v.y1, v.x0 : v.x1]
        self.mcrop = v.crop

    def score(self, frame, p, yaw, xy, w_r2, w_top):
        v = self.v
        lab = render_faces(v.cam, frame, p.cells, yaw, xy, CUBE_MM, v.mask.shape)[
            v.y0 : v.y1, v.x0 : v.x1
        ]
        sil = lab > 0
        u = (sil | self.mcrop).sum()
        iou = float((sil & self.mcrop).sum() / u) if u else 0.0
        r2, top = shade_terms(lab, self.gray, self.mcrop)
        return iou + w_r2 * r2 + w_top * top, iou


def fit_views(views, piece, frame, w_r2=W_R2, w_top=W_TOP, step_deg=STEP_DEG):
    """views: [View]. [(점수, PieceFit)] 자세마다 하나, 좋은 순 (점수 = 카메라 평균)."""
    vs = [v for v in views if v.ok]
    if not vs:
        return []

    def evaluate(p, yaw):
        xy = np.mean([v.v.align(frame, p, yaw, CUBE_MM) for v in vs], axis=0)
        s = [v.score(frame, p, yaw, xy, w_r2, w_top) for v in vs]
        return float(np.mean([a for a, _ in s])), float(np.mean([b for _, b in s])), xy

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
        s, iou, xy = evaluate(p, best[1])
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
        out.append((s, fit))
    return sorted(out, key=lambda t: -t[0])


def margin(scored) -> float:
    """1등과 2등 자세의 점수 차 (자세가 하나뿐이면 큰 값)."""
    return scored[0][0] - scored[1][0] if len(scored) > 1 else 9.0


# ---------------- 채점 ----------------
def pair_stats(fits, margins=None, hold=None):
    """위 · 측면 같은 순간. fits: (clip, frame, cam, piece) → PieceFit."""
    n = same = held = 0
    yd = []
    for (clip, fr, cam, piece), f in fits.items():
        g = fits.get((clip, fr, "side", piece))
        if cam != "top" or g is None:
            continue
        n += 1
        if hold is not None and (
            margins[(clip, fr, "top", piece)] < hold or margins[(clip, fr, "side", piece)] < hold
        ):
            held += 1
            continue
        if f.posture == g.posture:
            same += 1
            yd.append(yaw_diff(f.yaw_deg, g.yaw_deg, period_of(piece, f.posture)))
    kept = n - held
    return {
        "쌍": n,
        "보류": f"{held / max(n, 1):.0%}",
        "같은 자세": f"{same / max(kept, 1):.0%} ({same}/{kept})",
        "각도차 중간값": f"{statistics.median(yd):.1f}°" if yd else "-",
    }


def still_stats(fits, centers):
    seq = defaultdict(list)
    for k, f in fits.items():
        seq[(k[0], k[2], k[3])].append((int(k[1]), f, centers[k]))
    n = changed = 0
    yd = []
    for v in seq.values():
        v.sort(key=lambda t: t[0])
        for (_, f1, c1), (_, f2, c2) in zip(v, v[1:], strict=False):
            if math.dist(c1, c2) < 2.0:
                n += 1
                if f1.posture != f2.posture:
                    changed += 1
                else:
                    yd.append(yaw_diff(f1.yaw_deg, f2.yaw_deg, period_of(f1.piece, f1.posture)))
    return {
        "정지 쌍": n,
        "자세 바뀜": f"{changed / max(n, 1):.0%}",
        "각도 흔들림 중간값": f"{statistics.median(yd):.1f}°" if yd else "-",
        "흔들림 >10°": f"{sum(y > 10 for y in yd) / max(len(yd), 1):.0%}",
    }


def table(rows):
    keys = list(dict.fromkeys(k for r in rows for k in r))
    print("| " + " | ".join(keys) + " |")
    print("|" + "---|" * len(keys))
    for r in rows:
        print("| " + " | ".join(str(r.get(k, "-")) for k in keys) + " |")


def draw_fit(img, fit, cam, frame, color, text, dy):
    lab = render_faces(cam, frame, fit.cells, fit.yaw_deg, fit.pose_mm[:2], CUBE_MM, img.shape[:2])
    e = np.zeros(lab.shape, bool)
    e[:, 1:] |= lab[:, 1:] != lab[:, :-1]
    e[1:, :] |= lab[1:, :] != lab[:-1, :]
    img[e] = color
    ys, xs = np.nonzero(lab)
    if len(xs):
        cv2.putText(img, text, (int(xs.mean()) - 40, int(ys.min()) - dy), 0, 0.38, color, 1)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("folder")
    ap.add_argument("--all", action="store_true", help="12/02 영상도 포함 (카메라가 밀린 때)")
    ap.add_argument("--draw", type=int, default=12)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--w-r2", type=float, default=W_R2)
    ap.add_argument("--w-top", type=float, default=W_TOP)
    a = ap.parse_args(argv)

    root = Path(a.folder)
    names = list(yaml.safe_load((root / "data.yaml").read_text(encoding="utf-8"))["names"].values())
    rows = list(csv.DictReader((root / "manifest.csv").open(encoding="utf-8")))
    images = {}
    for r in rows:
        if r["cam"] in ("top", "side") and (a.all or not r["clip"].startswith("20261202")):
            images.setdefault(r["image"], r)
    if a.limit:
        images = dict(list(images.items())[: a.limit])
    cams = load_cams((640, 480))
    frame = sp.CameraToMat((0.0, 0.0))
    out_dir = ROOT / "logs" / "soma_multiview"
    out_dir.mkdir(parents=True, exist_ok=True)

    # 사진마다 View 를 만들어 둔다 (두 카메라 맞추기에 다시 씀)
    views, centers, imgs = {}, {}, {}
    for img_rel, r in images.items():
        img = cv2.imread(str(root / img_rel))
        h, w = img.shape[:2]
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        lp = root / (img_rel.replace("images", "labels", 1).rsplit(".", 1)[0] + ".txt")
        for piece, px in read_labels(lp, w, h, names):
            k = (r["clip"], r["frame"], r["cam"], piece)
            views[k] = View(poly_mask(px, (h, w)), cams[r["cam"]], gray)
            centers[k] = tuple(px.mean(axis=0))
            imgs[k] = img_rel

    old, old_m, sh, sh_m = {}, {}, {}, {}
    t0 = time.time()
    for n, (k, v) in enumerate(views.items(), 1):
        if not v.ok:
            continue
        f_old = sp.fit_piece_image(v.v.mask, k[3], v.v.cam, frame, CUBE_MM)
        f_sh = fit_views([v], k[3], frame, a.w_r2, a.w_top)
        if not f_old or not f_sh:
            continue
        old[k], old_m[k] = f_old[0], (f_old[0].iou - f_old[1].iou if len(f_old) > 1 else 9.0)
        sh[k], sh_m[k] = f_sh[0][1], margin(f_sh)
        if n % 50 == 0:
            print(f"  … 한 대 {n}/{len(views)} ({time.time() - t0:.0f}초)", flush=True)

    # 두 카메라
    joint, joint_m = {}, {}
    moments = [k for k in views if k[2] == "top" and (k[0], k[1], "side", k[3]) in views]
    for k in moments:
        ks = (k[0], k[1], "side", k[3])
        f = fit_views([views[k], views[ks]], k[3], frame, a.w_r2, a.w_top)
        if f:
            joint[k], joint_m[k] = f[0][1], margin(f)
    print(f"  두 카메라 {len(moments)}개 ({time.time() - t0:.0f}초)", flush=True)

    print(f"\n# 사진 {len(images)}장, 조각 {len(old)}개, {time.time() - t0:.0f}초")
    print(f"가중치 W_R2={a.w_r2}, W_TOP={a.w_top}")
    print("\n## A. 카메라 한 대 (보류 없음)")
    table(
        [
            {"방식": "지금 (실루엣 IoU)", **pair_stats(old), **still_stats(old, centers)},
            {"방식": "IoU + 밝기", **pair_stats(sh), **still_stats(sh, centers)},
        ]
    )

    print("\n## B. 보류 (1·2등 점수 차 < 문턱이면 모름)")
    rows_b = []
    for th in HOLD_GRID:
        rows_b.append({"방식": "지금", "문턱": th, **pair_stats(old, old_m, th)})
        rows_b.append({"방식": "IoU + 밝기", "문턱": th, **pair_stats(sh, sh_m, th)})
    table(rows_b)

    print(f"\n## C. 두 카메라 동시 (같은 순간 {len(joint)}개)")
    same_top = sum(joint[k].posture == sh[k].posture for k in joint if k in sh)
    side_k = {k: (k[0], k[1], "side", k[3]) for k in joint}
    same_side = sum(joint[k].posture == sh[side_k[k]].posture for k in joint if side_k[k] in sh)
    print(f"- 위 한 대(밝기) 답과 같은 자세: {same_top}/{len(joint)}")
    print(f"- 측면 한 대(밝기) 답과 같은 자세: {same_side}/{len(joint)}")
    for th in HOLD_GRID:
        print(f"- 문턱 {th}: 보류 {sum(m < th for m in joint_m.values())}/{len(joint)}")
    table([{"방식": "두 카메라 + 밝기", **still_stats(joint, centers)}])

    print("\n## D. 조각 모양별 (위 · 측면 같은 자세, 보류 없음 / 문턱 0.05)")
    rows_d = []
    for piece in sorted({k[3] for k in old}):
        sub = lambda d, piece=piece: {k: f for k, f in d.items() if k[3] == piece}  # noqa: E731
        so, ss = sub(old), sub(sh)
        jm = {k: m for k, m in joint_m.items() if k[3] == piece}
        rows_d.append(
            {
                "조각": piece,
                "쌍": pair_stats(so)["쌍"],
                "지금": pair_stats(so)["같은 자세"],
                "IoU+밝기": pair_stats(ss)["같은 자세"],
                "지금 보류0.05": pair_stats(so, old_m, 0.05)["같은 자세"]
                + " 보류 "
                + pair_stats(so, old_m, 0.05)["보류"],
                "밝기 보류0.05": pair_stats(ss, sh_m, 0.05)["같은 자세"]
                + " 보류 "
                + pair_stats(ss, sh_m, 0.05)["보류"],
                "두 카메라 보류0.05": f"{sum(m < 0.05 for m in jm.values())}/{len(jm)}",
                "정지 자세 바뀜 지금/밝기": still_stats(so, centers)["자세 바뀜"]
                + " / "
                + still_stats(ss, centers)["자세 바뀜"],
            }
        )
    table(rows_d)

    # 그림: 두 카메라 답이 한 대 답과 다른 순간 우선
    drawn = 0
    order = sorted(joint, key=lambda k: (joint[k].posture == sh.get(k, joint[k]).posture, k))
    for k in order[: a.draw]:
        tiles = []
        for kk in (k, (k[0], k[1], "side", k[3])):
            img = cv2.imread(str(root / imgs[kk]))
            cam = views[kk].v.cam
            draw_fit(
                img,
                old[kk],
                cam,
                frame,
                (255, 0, 0),
                f"old P{old[kk].posture} m{old_m[kk]:.2f}",
                30,
            )
            draw_fit(
                img, sh[kk], cam, frame, (0, 0, 255), f"shade P{sh[kk].posture} m{sh_m[kk]:.2f}", 18
            )
            draw_fit(
                img,
                joint[k],
                cam,
                frame,
                (255, 0, 255),
                f"joint P{joint[k].posture} m{joint_m[k]:.2f}",
                6,
            )
            cx, cy = (int(c) for c in centers[kk])
            crop = img[max(cy - 70, 0) : cy + 50, max(cx - 90, 0) : cx + 90]
            tiles.append(cv2.resize(crop, (450, 300), interpolation=cv2.INTER_NEAREST))
        cv2.imwrite(str(out_dir / f"{drawn:02d}_{k[0]}_{k[1]}_{k[3]}.png"), np.hstack(tiles))
        drawn += 1

    dump = [
        {
            "clip": k[0],
            "frame": k[1],
            "cam": k[2],
            "piece": k[3],
            "old": [old[k].posture, old[k].yaw_deg, round(old_m[k], 4)],
            "shade": [sh[k].posture, sh[k].yaw_deg, round(sh_m[k], 4)],
            "joint": [joint[k].posture, joint[k].yaw_deg, round(joint_m[k], 4)]
            if k in joint
            else None,
        }
        for k in old
    ]
    (out_dir / "fits.json").write_text(json.dumps(dump, ensure_ascii=False), encoding="utf-8")
    print(f"\n그림 {drawn}장 (왼쪽 위 · 오른쪽 측면): {out_dir}")


if __name__ == "__main__":
    main()
