"""섞인 장면 마지막 검사: 조각 하나라도 이상하면 그 장면을 뺌. 기본은 보기만, --apply 면 지움.

① 가는 부분을 깎으면 크게 줄어듦 (테이프 띠가 섞임) — 손목 35px · 위측면 5px
② 그 조각 색 비율 < 40% (배경 · 옷이 섞임)
③ 위 · 측면 빨강 V 가 영상 내내 빨간 곳(테이프)과 15% 넘게 겹침

  python -m spikes.soma_seg.validate            # 걸리는 장면만 보여 줌
  python -m spikes.soma_seg.validate --apply    # 지움
"""

from __future__ import annotations

import argparse
from pathlib import Path

import cv2
import numpy as np

from spikes.soma_seg import colors as C
from spikes.soma_seg.common import (
    DATASET,
    NAMES,
    VIDEOS,
    file_cam,
    load_clips,
    read_manifest,
    write_manifest,
)
from spikes.soma_seg.dark_fix import load_masks


def tape_region(clip_cfg: dict, cam: str, cache: dict) -> np.ndarray:
    key = (clip_cfg["clip"], cam)
    if key not in cache:
        c = cv2.VideoCapture(str(VIDEOS / clip_cfg["clip"] / f"cam_{file_cam(clip_cfg, cam)}.mp4"))
        n = int(c.get(cv2.CAP_PROP_FRAME_COUNT))
        acc = []
        for q in np.linspace(0, n - 1, 40).astype(int):
            c.set(cv2.CAP_PROP_POS_FRAMES, int(q))
            ok, f = c.read()
            if ok:
                acc.append(C.in_ranges(cv2.cvtColor(f, cv2.COLOR_BGR2HSV), C.COLORS["soma_v"]))
        cache[key] = np.mean(acc, axis=0) > 0.6
    return cache[key]


def problem(r: dict, out: Path, clips: dict, cache: dict) -> str:
    f, _, items = load_masks(out / r["image"])
    hsv = cv2.cvtColor(f, cv2.COLOR_BGR2HSV)
    v = hsv[..., 2].astype(np.int16)
    ref = int(np.median(v))
    wrist = r["cam"] in ("left", "right")
    for c, m in items:
        a = int(m.sum())
        k = 35 if wrist else 5
        opened = cv2.morphologyEx(
            m, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
        )
        if a > (3000 if wrist else 0) and opened.sum() < (0.6 if wrist else 0.75) * a:
            return f"{NAMES[c]} 가는 띠"
        col = C.in_ranges(hsv, C.COLORS[NAMES[c]])
        if NAMES[c] in ("soma_a", "soma_p"):  # 그늘진 면(어둡고 약간 색 있음)도 그 조각 색
            col |= (v < ref - 60) & (hsv[..., 1] > 25)
        if NAMES[c] == "soma_p":
            col |= (hsv[..., 0] >= 115) & (hsv[..., 0] <= 170) & (hsv[..., 1] > 22)
        frac = float(col[m > 0].mean())
        if frac < 0.4:
            return f"{NAMES[c]} 색 {frac:.2f}"
        if not wrist and NAMES[c] == "soma_v" and r["clip"] in clips:
            ov = float(tape_region(clips[r["clip"]], r["cam"], cache)[m > 0].mean())
            if ov > 0.15:
                return f"soma_v 테이프 겹침 {ov:.2f}"
    return ""


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="섞인 장면 검사")
    ap.add_argument("--out", type=Path, default=DATASET)
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    clips = {c["clip"]: c for c in load_clips()["mixed"]}
    rows = read_manifest(args.out / "manifest.csv")
    keep, hits, cache = [], [], {}
    for r in rows:
        why = problem(r, args.out, clips, cache) if r["cls"] == "mixed" else ""
        if why:
            hits.append((r["clip"], r["cam"], r["frame"], why))
            if args.apply:
                img = args.out / r["image"]
                (
                    img.parent.parent.parent / "labels" / img.parent.name / (img.stem + ".txt")
                ).unlink()
                img.unlink()
                continue
        keep.append(r)
    for h in hits:
        print(*h)
    if args.apply:
        write_manifest(args.out / "manifest.csv", keep)
    print(
        f"걸린 장면 {len(hits)}"
        + (f" → 지움, 남은 전체 {len(keep)}" if args.apply else " (보기만, 지우려면 --apply)")
    )


if __name__ == "__main__":
    main()
