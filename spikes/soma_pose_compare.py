"""소마 조각 자세 두 버전 비교: Claude(바닥 자세, soma_multiview) vs Codex(6축, soma_codex) (spike, #7).

실행 (PowerShell, 레포 폴더에서):
    python spikes/soma_pose_compare.py                 # 같은 순간 위 · 측면 전부 (약 10분)
    python spikes/soma_pose_compare.py soma_t soma_z   # 조각 골라서

채점 (정답 자세 라벨이 없어서 IoU 로)
- 두 카메라 (안): 두 사진으로 맞추고 두 사진 IoU 평균. 맞출 때 쓴 사진이라 자유도가 많으면 유리.
- 위→측면 / 측면→위 (밖): 한 카메라로만 맞추고 안 본 카메라 IoU. 자세가 진짜인지에 가깝다.
A · B 는 거울상 모양으로도 맞춘다. 두 버전 모두 가중치는 Codex 값 (0.35 / 0.08).
결과: logs/soma_pose_compare.json
"""

from __future__ import annotations

import csv
import json
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from spikes import soma_codex as cx  # noqa: E402
from spikes.soma_keypoints import CUBE_MM, load_cams, poly_mask, read_labels, render_faces  # noqa: E402
from spikes.soma_multiview import View, fit_views  # noqa: E402

MIRROR = {"soma_a": "soma_b", "soma_b": "soma_a"}


def iou_of(view, cam, cells, yaw, xy) -> float:
    lab = render_faces(cam, cx.FRAME, cells, yaw, xy, CUBE_MM, view.v.mask.shape)
    sil = lab[view.v.y0 : view.v.y1, view.v.x0 : view.v.x1] > 0
    return float((sil & view.mcrop).sum() / max(1, (sil | view.mcrop).sum()))


def iou_claude(view, fit) -> float:
    return iou_of(view, view.v.cam, fit.cells, fit.yaw_deg, fit.pose_mm[:2])


def iou_codex(view, fit: cx.TiltFit) -> float:
    cam = cx.tilted_camera(view.v.cam, fit.cells, fit.params)
    return iou_of(view, cam, fit.cells, fit.yaw_deg, fit.xy)


def load_views():
    names = list(yaml_names())
    cams = load_cams((640, 480))
    imgs = {}
    for r in csv.DictReader((cx.DATA / "manifest.csv").open(encoding="utf-8")):
        if r["cam"] in ("top", "side") and not r["clip"].startswith("20261202"):
            imgs.setdefault(r["image"], r)
    views = {}
    for rel, r in imgs.items():
        img = cv2.imread(str(cx.DATA / rel))
        h, w = img.shape[:2]
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        lp = cx.DATA / (rel.replace("images", "labels", 1).rsplit(".", 1)[0] + ".txt")
        for piece, px in read_labels(lp, w, h, names):
            views[(r["clip"], r["frame"], r["cam"], piece)] = View(
                poly_mask(px, (h, w)), cams[r["cam"]], gray
            )
    return views


def yaml_names():
    import yaml

    return yaml.safe_load((cx.DATA / "data.yaml").read_text(encoding="utf-8"))["names"].values()


def main(argv=None):
    only = argv if argv is not None else sys.argv[1:]
    views = load_views()
    moments = [k for k in views if k[2] == "top" and (k[0], k[1], "side", k[3]) in views]
    if only:
        moments = [k for k in moments if k[3] in only]
    print(f"같은 순간 {len(moments)}개", flush=True)
    res = defaultdict(list)
    t0 = time.time()
    for i, k in enumerate(moments, 1):
        top, side = views[k], views[(k[0], k[1], "side", k[3])]
        for shape in [k[3]] + ([MIRROR[k[3]]] if k[3] in MIRROR else []):
            tag = "자기 모양" if shape == k[3] else "거울상"
            sc = fit_views([top, side], shape, cx.FRAME, cx.W_R2, cx.W_TOP)
            f = sc[0][1]
            res[(k[3], tag, "Claude", "두 카메라")].append(
                (iou_claude(top, f) + iou_claude(side, f)) / 2
            )
            t = cx.refine([top, side], sc)
            res[(k[3], tag, "Codex", "두 카메라")].append(
                (iou_codex(top, t) + iou_codex(side, t)) / 2
            )
            for fv, tv, name in ((top, side, "위→측면"), (side, top, "측면→위")):
                sc1 = fit_views([fv], shape, cx.FRAME, cx.W_R2, cx.W_TOP)
                res[(k[3], tag, "Claude", name)].append(iou_claude(tv, sc1[0][1]))
                res[(k[3], tag, "Codex", name)].append(iou_codex(tv, cx.refine([fv], sc1)))
        print(f"  {i}/{len(moments)} ({time.time() - t0:.0f}초)", flush=True)

    (ROOT / "logs").mkdir(exist_ok=True)
    (ROOT / "logs" / "soma_pose_compare.json").write_text(
        json.dumps({"|".join(k): v for k, v in res.items()}, ensure_ascii=False), encoding="utf-8"
    )
    print("\n| 조각 | 모양 | 버전 | 두 카메라 (안) | 위→측면 (밖) | 측면→위 (밖) | n |")
    print("|---|---|---|---|---|---|---|")
    for piece in sorted({k[0] for k in res}):
        for tag in ("자기 모양", "거울상"):
            for m in ("Claude", "Codex"):
                vals = [res.get((piece, tag, m, n)) for n in ("두 카메라", "위→측면", "측면→위")]
                if vals[0]:
                    cells = " | ".join(f"{statistics.median(v):.3f}" for v in vals)
                    print(f"| {piece} | {tag} | {m} | {cells} | {len(vals[0])} |")


if __name__ == "__main__":
    main()
