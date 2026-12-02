"""조각 하나만 찍은 영상 → 손 없는 장면 → 색 덩어리 → SAM 윤곽 → YOLO 분할 데이터.

python -m spikes.soma_seg.build_single                    # clips.yaml 의 single 전부, 새로 만듦
python -m spikes.soma_seg.build_single --classes soma_v --append   # 한 조각만 다시 (그 조각 줄은 지우고 다시 씀)
python -m spikes.soma_seg.build_single --out <폴더> --classes soma_z --clips 20261201_120605   # 시험용
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

import cv2
import numpy as np

from spikes.soma_seg import colors as C
from spikes.soma_seg import prompts as P
from spikes.soma_seg.common import (
    CAMS,
    DATASET,
    NAMES,
    VIDEOS,
    label_line,
    load_clips,
    read_manifest,
    split_for,
    thin,
    write_manifest,
)


def candidates(fs: list[np.ndarray], cam: str, cls: str, empty: list[np.ndarray]):
    """손 없고(위·측면은 정지 · 손목은 선명) 크기가 맞는 색 덩어리가 있는 프레임: [(i, k, lbl, stats)]."""
    n = len(fs)
    if n < 5:
        return []
    h, w = fs[0].shape[:2]
    hsvs = [cv2.cvtColor(f, cv2.COLOR_BGR2HSV) for f in fs[::4]]
    static = np.zeros((h, w), bool)
    if n >= 200:  # 긴 영상: 대부분 시간 그 색인 곳 = 고정된 것 (테이프 · 로봇 부품 · 집게)
        static |= np.mean([C.in_ranges(x, C.COLORS[cls]) for x in hsvs], axis=0) > 0.5
    if cam in ("top", "side") and empty:  # 빈 매트 영상에서 그 색인 곳
        static |= (
            np.mean(
                [C.in_ranges(cv2.cvtColor(e, cv2.COLOR_BGR2HSV), C.COLORS[cls]) for e in empty],
                axis=0,
            )
            > 0.3
        )
    static = cv2.dilate(static.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    gray = [
        cv2.GaussianBlur(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), (5, 5), 0).astype(np.int16)
        for f in fs
    ]
    min_a, max_a = (120, 5000) if cam in ("top", "side") else (2500, 90000)
    static_skin = np.zeros((h, w), bool)
    if n >= 40:  # 집게의 나무 패드처럼 늘 피부색인 곳
        static_skin = np.mean([C.skin_mask(f) for f in fs[::4]], axis=0) > 0.4
        static_skin = cv2.dilate(static_skin.astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
    sharp = [cv2.Laplacian(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), cv2.CV_32F).var() for f in fs]
    sharp_thr = float(np.median(sharp)) * (1.0 if n >= 40 else 0.8)
    d = 5 if n >= 40 else 2
    out = []
    for i in range(d, n - d):
        m = C.color_mask(fs[i], cls, static)
        nn, lbl, st, _ = cv2.connectedComponentsWithStats(m)
        ok = [
            k
            for k in range(1, nn)
            if min_a <= st[k, 4] <= max_a
            and st[k, 0] > 1
            and st[k, 1] > 1
            and st[k, 0] + st[k, 2] < w - 1
            and st[k, 1] + st[k, 3] < h - 1
        ]
        if not ok:
            continue
        k = max(ok, key=lambda j: st[j, 4])  # 테두리에 안 닿는 가장 큰 덩어리
        x, y, bw, bh, a = st[k]
        pad = max(bw, bh) // 2 + 6
        x0, y0, x1, y1 = (
            max(0, x - pad),
            max(0, y - pad),
            min(w, x + bw + pad),
            min(h, y + bh + pad),
        )
        if cam in ("top", "side"):
            cur, prev, nxt = (gray[j][y0:y1, x0:x1] for j in (i, i - d, i + d))

            moving = max(
                np.count_nonzero(np.abs(cur - prev) > 20),
                np.count_nonzero(np.abs(cur - nxt) > 20),
            )
            if moving > a * 0.10:
                continue
            skin = C.skin_mask(fs[i][y0:y1, x0:x1]) & ~(lbl[y0:y1, x0:x1] == k)
            lim = a * 0.05
        else:
            if sharp[i] < sharp_thr:
                continue
            skin = C.skin_mask(fs[i]) & ~static_skin
            skin[max(0, y - 10) : y + bh + 10, max(0, x - 10) : x + bw + 10] = (
                False  # 주황 · 노랑 조각 자체는 빼고
            )
            lim = 1500
        skin = cv2.morphologyEx(skin.astype(np.uint8), cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        if np.count_nonzero(skin) > lim:
            continue
        out.append((i, k, lbl, st[k]))
    return out


def label_frame(
    f: np.ndarray, lbl: np.ndarray, k: int, cam: str, cls: str
) -> tuple[np.ndarray | None, str, dict]:
    """한 프레임의 조각 윤곽. 실패하면 (None, 이유, {})."""
    blob = (lbl == k).astype(np.uint8)
    rule = C.color_rule(f, blob, cls)
    sm, pt0 = P.sam_mask(f, rule, cam, cls)
    if pt0 is None or sm.sum() == 0:
        return None, "empty", {}
    if cls == "soma_a":
        sm = P.merge_dark_side(sm, rule, cam)
    sm = P.largest_filled(sm)
    h, w = sm.shape
    x, y, bw, bh = cv2.boundingRect(sm)
    if x <= 1 or y <= 1 or x + bw >= w - 1 or y + bh >= h - 1:
        return None, "edge", {}
    a, ra = int(sm.sum()), max(1, int(rule.sum()))
    if not 0.6 <= a / ra <= 3.0:
        return None, "size", {}
    if not sm[pt0[1], pt0[0]]:
        return None, "point", {}
    cf = C.color_frac(f, sm, cls, blob)
    if cf < 0.35:
        return None, "color", {}
    rf = P.ring_ok_frac(f, sm, cam, allow_pieces=False)
    if rf < 0.6:
        return None, "ring", {}
    return (
        sm,
        "",
        {"area_px": a, "rule_px": ra, "color_frac": round(cf, 2), "ring_mat": round(rf, 2)},
    )


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="조각 하나만 찍은 영상 → 분할 학습 데이터")
    ap.add_argument("--out", type=Path, default=DATASET)
    ap.add_argument("--classes", default="", help="쉼표로 (비우면 전부)")
    ap.add_argument("--clips", default="", help="쉼표로 (비우면 clips.yaml 전부)")
    ap.add_argument(
        "--append", action="store_true", help="기존 manifest 에 더함 (같은 영상 줄은 지우고)"
    )
    args = ap.parse_args(argv)
    cfg = load_clips()
    want_cls = set(filter(None, args.classes.split(","))) or set(cfg["single"])
    want_clip = set(filter(None, args.clips.split(",")))
    out = args.out
    for sub in ("images/train", "images/val", "labels/train", "labels/val"):
        (out / sub).mkdir(parents=True, exist_ok=True)
    jobs = [
        (cls, ci, item)
        for cls, items in cfg["single"].items()
        if cls in want_cls
        for ci, item in enumerate(items)
        if not want_clip or item["clip"] in want_clip
    ]
    redo = {item["clip"] for _, _, item in jobs}
    rows = (
        [r for r in read_manifest(out / "manifest.csv") if r["clip"] not in redo]
        if args.append
        else []
    )
    for p in (out / "images").glob("*/*.jpg"):
        if not args.append or p.stem[:15] in redo:
            p.unlink()
            lp = out / "labels" / p.parent.name / (p.stem + ".txt")
            lp.unlink(missing_ok=True)
    empty = {
        cam: C.read_video(VIDEOS / cfg["empty_mat"] / f"cam_{cam}.mp4") for cam in ("top", "side")
    }
    t0 = time.time()
    for cls, ci, item in jobs:
        clip = item["clip"]
        for cam in CAMS:
            if cam in ("left", "right") and not item["wrist"]:
                continue
            path = VIDEOS / clip / f"cam_{cam}.mp4"
            if not path.exists():
                continue
            fs = C.read_video(path)
            n = len(fs)
            cands = candidates(fs, cam, cls, empty.get(cam, []))
            picked = thin(cands, 3 if n < 40 else 5)
            rej, kept = {}, 0
            for i, k, lbl, _ in picked:
                f = fs[i]
                if P.has_face(f):
                    rej["face"] = rej.get("face", 0) + 1
                    continue
                sm, why, info = label_frame(f, lbl, k, cam, cls)
                if sm is None:
                    rej[why] = rej.get(why, 0) + 1
                    continue
                split = split_for(i, n, ci)
                name = f"{clip}_{cam}_f{i:04d}"
                cv2.imwrite(
                    str(out / "images" / split / f"{name}.jpg"), f, [cv2.IMWRITE_JPEG_QUALITY, 95]
                )
                h, w = f.shape[:2]
                line = label_line(NAMES.index(cls), P.polygon(sm), w, h)
                (out / "labels" / split / f"{name}.txt").write_text(line + "\n", encoding="utf-8")
                rows.append(
                    {
                        "image": f"images/{split}/{name}.jpg",
                        "split": split,
                        "clip": clip,
                        "cam": cam,
                        "frame": i,
                        "cls": cls,
                        **info,
                    }
                )
                kept += 1
            print(
                f"{time.time() - t0:6.0f}s {cls} {clip} {cam} 프레임 {n} 후보 {len(cands)} 고름 {len(picked)} "
                f"통과 {kept} 탈락 {rej}",
                flush=True,
            )
    write_manifest(out / "manifest.csv", rows)
    write_data_yaml(out)
    print("전체", len(rows), "장 → ", out)


def write_data_yaml(out: Path) -> None:
    names = "\n".join(f"  {i}: {n}" for i, n in enumerate(NAMES))
    (out / "data.yaml").write_text(
        f"path: {out.as_posix()}\ntrain: images/train\nval: images/val\nnames:\n{names}\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
