"""7조각이 섞인 영상 → 보이는 조각 전부 라벨. 하나라도 못 따면 그 장면은 뺌 (라벨 없는 조각이 배경으로 학습되지 않게).

python -m spikes.soma_seg.build_mixed                    # clips.yaml 의 mixed 전부 (기존 데이터에 더함)
python -m spikes.soma_seg.build_mixed --clips 20261202_093645 --cams right
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

import cv2
import numpy as np

from spikes.soma_seg import colors as C
from spikes.soma_seg import prompts as P
from spikes.soma_seg.build_single import write_data_yaml
from spikes.soma_seg.common import (
    CAMS,
    DATASET,
    NAMES,
    VIDEOS,
    file_cam,
    is_excluded,
    label_line,
    load_clips,
    read_manifest,
    split_for,
    thin,
    write_manifest,
)


def find_blobs(f, cam, static, min_a, max_a, tiny):
    """조각마다 가장 큰 색 덩어리. 테이프 띠 · 다른 조각 가장자리 번짐은 무시.
    진짜 조각 크기인데 라벨하기엔 작거나 크면 None (장면을 뺌)."""
    h, w = f.shape[:2]
    cm = {c: C.color_mask(f, c, static[c]) for c in NAMES}
    blobs = {}
    for c in NAMES:
        others = np.zeros((h, w), bool)
        for o in NAMES:
            if o != c:
                others |= cm[o] > 0
        nn, lbl, st, _ = cv2.connectedComponentsWithStats(cm[c])
        comps = []
        for k in range(1, nn):
            a = st[k, 4]
            if a < tiny:
                continue
            comp = (lbl == k).astype(np.uint8)
            if P.is_band(comp):
                continue
            if a < min_a:
                ring = cv2.dilate(comp, np.ones((9, 9), np.uint8)) - comp
                if others[ring > 0].mean() > 0.25:
                    continue
            comps.append((a, k))
        if not comps:
            continue
        a, k = max(comps)
        if a < min_a or a > max_a:
            return None, cm
        blobs[c] = (k, lbl, st[k])
    return blobs, cm


def run_cam(
    clip_cfg: dict, ci: int, cam: str, empty, exclude, out: Path, rows: list, t0: float
) -> None:
    clip = clip_cfg["clip"]
    fs = C.read_video(VIDEOS / clip / f"cam_{file_cam(clip_cfg, cam)}.mp4")
    n = len(fs)
    if n < 11:
        return
    h, w = fs[0].shape[:2]
    hsvs = [cv2.cvtColor(f, cv2.COLOR_BGR2HSV) for f in fs[::4]]
    use_empty = cam in ("top", "side") and not clip_cfg.get(
        "swap_top_side"
    )  # 12/02 은 카메라 구도가 바뀜
    static = {}
    for c in NAMES:
        s = np.mean([C.in_ranges(x, C.COLORS[c]) for x in hsvs], axis=0) > 0.5
        if use_empty and empty.get(cam):
            s |= (
                np.mean(
                    [
                        C.in_ranges(cv2.cvtColor(e, cv2.COLOR_BGR2HSV), C.COLORS[c])
                        for e in empty[cam]
                    ],
                    axis=0,
                )
                > 0.3
            )
        static[c] = cv2.dilate(s.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    static_skin = np.mean([C.skin_mask(f) for f in fs[::4]], axis=0) > 0.4
    static_skin = cv2.dilate(static_skin.astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
    gray = [
        cv2.GaussianBlur(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), (5, 5), 0).astype(np.int16)
        for f in fs
    ]
    sharp = [cv2.Laplacian(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), cv2.CV_32F).var() for f in fs]
    sharp_thr = float(np.median(sharp))
    small = cam in ("top", "side")
    min_a, max_a = (120, 5000) if small else (1200, 90000)  # 손목: 화면 끝에 잘린 조각도 라벨
    tiny = 40 if small else 600
    rej = {}

    def bump(k):
        rej[k] = rej.get(k, 0) + 1

    cands = []
    for i in range(5, n - 5):
        if is_excluded(exclude, clip, cam, i):
            bump("excluded")
            continue
        if np.abs(gray[i] - gray[i - 1]).mean() < 0.3:  # 카메라가 멈춰 같은 화면 반복
            bump("frozen")
            continue
        blobs, cm = find_blobs(fs[i], cam, static, min_a, max_a, tiny)
        if blobs is None:
            bump("tiny_or_big")
            continue
        if len(blobs) < 2:
            bump("few")
            continue
        sts = [b[2] for b in blobs.values()]
        pad = 40 if small else 0
        x0 = max(0, min(s[0] for s in sts) - pad)
        y0 = max(0, min(s[1] for s in sts) - pad)
        x1 = min(w, max(s[0] + s[2] for s in sts) + pad)
        y1 = min(h, max(s[1] + s[3] for s in sts) + pad)
        if small:
            cur, prev, nxt = (gray[j][y0:y1, x0:x1] for j in (i, i - 5, i + 5))

            mv = max(
                np.count_nonzero(np.abs(cur - prev) > 20),
                np.count_nonzero(np.abs(cur - nxt) > 20),
            )
            if mv > 0.03 * (y1 - y0) * (x1 - x0):
                bump("moving")
                continue
        elif sharp[i] < sharp_thr:
            bump("blur")
            continue
        colmask = np.zeros((h, w), np.uint8)
        for c in NAMES:
            colmask |= cm[c]
        skin = (
            C.skin_mask(fs[i])
            & ~static_skin
            & ~(cv2.dilate(colmask, np.ones((5, 5), np.uint8)) > 0)
        )
        skin = cv2.morphologyEx(skin.astype(np.uint8), cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        if (
            (np.count_nonzero(skin[y0:y1, x0:x1]) > 150)
            if small
            else (np.count_nonzero(skin) > 1500)
        ):
            bump("hand")
            continue
        cands.append((i, blobs))
    picked = thin(cands, 5)
    kept = 0
    for i, blobs in picked:
        f = fs[i]
        if P.has_face(f):
            bump("face")
            continue
        masks, fail = {}, None
        for c, (k, lbl, _) in blobs.items():
            blob = (lbl == k).astype(np.uint8)
            rule = C.color_rule(f, blob, c)
            sm, pt0 = P.sam_mask(f, rule, cam, c)
            if pt0 is None or sm.sum() == 0:
                fail = "empty"
                break
            sm = (
                P.merge_dark_side(sm, rule, cam)
                if c in ("soma_a", "soma_p")
                else P.largest_filled(sm)
            )
            if not 0.6 <= sm.sum() / max(1, int(rule.sum())) <= 3.0:
                fail = "size"
            elif not sm[pt0[1], pt0[0]]:
                fail = "point"
            elif C.color_frac(f, sm, c, blob) < 0.4:
                fail = "color"
            elif P.ring_ok_frac(f, sm, cam, allow_pieces=True) < 0.6:
                fail = "ring"
            elif P.is_band(sm):
                fail = "band"  # 테이프를 조각으로 땀
            if fail:
                break
            masks[c] = sm
        if fail:
            bump("piece_" + fail)
            continue
        cl = list(masks)
        if any(
            np.count_nonzero(masks[a] & masks[b]) > 0.15 * min(masks[a].sum(), masks[b].sum())
            for ai, a in enumerate(cl)
            for b in cl[ai + 1 :]
        ):
            bump("overlap")
            continue
        taken = np.zeros((h, w), np.uint8)
        lines = []
        for c in cl:  # 작은 겹침은 나중 조각에서 뺌
            m = masks[c] & (1 - taken)
            taken |= masks[c]
            lines.append(label_line(NAMES.index(c), P.polygon(m), w, h))
        split = split_for(i, n, ci)
        name = f"{clip}_{cam}_f{i:04d}"
        cv2.imwrite(str(out / "images" / split / f"{name}.jpg"), f, [cv2.IMWRITE_JPEG_QUALITY, 95])
        (out / "labels" / split / f"{name}.txt").write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )
        rows.append(
            {
                "image": f"images/{split}/{name}.jpg",
                "split": split,
                "clip": clip,
                "cam": cam,
                "frame": i,
                "cls": "mixed",
                "fix": "mixed:" + "+".join(c[5:] for c in cl),
            }
        )
        kept += 1
    print(
        f"{time.time() - t0:6.0f}s {clip} {cam} 프레임 {n} 후보 {len(cands)} 고름 {len(picked)} 통과 {kept} 탈락 {rej}",
        flush=True,
    )


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="섞인 장면 → 분할 학습 데이터 (기존 데이터에 더함)")
    ap.add_argument("--out", type=Path, default=DATASET)
    ap.add_argument("--clips", default="", help="쉼표로 (비우면 clips.yaml 의 mixed 전부)")
    ap.add_argument("--cams", default=",".join(CAMS))
    args = ap.parse_args(argv)
    cfg = load_clips()
    want = set(filter(None, args.clips.split(",")))
    jobs = [c for c in cfg["mixed"] if not want or c["clip"] in want]
    out = args.out
    for sub in ("images/train", "images/val", "labels/train", "labels/val"):
        (out / sub).mkdir(parents=True, exist_ok=True)
    redo = {c["clip"] for c in jobs}
    rows = [r for r in read_manifest(out / "manifest.csv") if r["clip"] not in redo]
    for p in list((out / "images").glob("*/*.jpg")):
        if p.stem[:15] in redo:
            p.unlink()
            (out / "labels" / p.parent.name / (p.stem + ".txt")).unlink(missing_ok=True)
    empty = {
        cam: C.read_video(VIDEOS / cfg["empty_mat"] / f"cam_{cam}.mp4") for cam in ("top", "side")
    }
    t0 = time.time()
    for ci, c in enumerate(jobs):
        for cam in args.cams.split(","):
            run_cam(c, ci, cam, empty, cfg["exclude"], out, rows, t0)
    write_manifest(out / "manifest.csv", rows)
    write_data_yaml(out)
    print("섞인 장면", sum(r["cls"] == "mixed" for r in rows), "· 전체", len(rows))


if __name__ == "__main__":
    main()
