"""갈색 A · 보라 P 손목 카메라 윤곽 보정: SAM 이 그림자로 보고 뺀 어두운 면을 채움.

python -m spikes.soma_seg.dark_fix single   # 조각 하나만 찍은 장면: 어두운 영역 → SAM 상자 · 점 → SAM ∪ 어두운 영역
python -m spikes.soma_seg.dark_fix mixed    # 섞인 장면: 윤곽에 붙은 어두운 면만 합침 (다른 조각 라벨 자리는 뺌)
"""

from __future__ import annotations

import argparse
from pathlib import Path

import cv2
import numpy as np

from spikes.soma_seg import colors as C
from spikes.soma_seg import prompts as P
from spikes.soma_seg.common import (
    DATASET,
    NAMES,
    label_line,
    parse_label_line,
    read_manifest,
    write_manifest,
)

DARK = {"soma_a": NAMES.index("soma_a"), "soma_p": NAMES.index("soma_p")}


def load_masks(img_path: Path):
    f = cv2.imread(str(img_path))
    h, w = f.shape[:2]
    lab = img_path.parent.parent.parent / "labels" / img_path.parent.name / (img_path.stem + ".txt")
    items = []
    for line in lab.read_text(encoding="utf-8").splitlines():
        p = parse_label_line(line, w, h)
        if p:
            m = np.zeros((h, w), np.uint8)
            cv2.fillPoly(m, [np.array(p[1], np.int32)], 1)
            items.append([p[0], m])
    return f, lab, items


def write_masks(lab: Path, items, w: int, h: int) -> None:
    lines = [label_line(c, P.polygon(m), w, h) for c, m in items if m.any()]
    lab.write_text("\n".join(lines) + "\n", encoding="utf-8")


def fix_single(f: np.ndarray, old: np.ndarray, purple: bool) -> np.ndarray | None:
    """어두운 영역 중 기존 라벨과 겹치는 덩어리 → SAM 상자 · 포함 점 4개 → SAM ∪ 어두운 영역. 화면 끝에 닿으면 None."""
    d = C.dark_region(f, purple).astype(np.uint8)
    d = cv2.morphologyEx(d, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    d = cv2.morphologyEx(d, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    _, lbl, _, _ = cv2.connectedComponentsWithStats(d)
    ids = [k for k in np.unique(lbl[old > 0]) if k]
    if not ids:
        return None
    k = max(ids, key=lambda j: np.count_nonzero((lbl == j) & (old > 0)))
    dm = P.largest_filled(lbl == k)
    h, w = dm.shape
    x, y, bw, bh = cv2.boundingRect(dm)
    if x <= 1 or y <= 1 or x + bw >= w - 1 or y + bh >= h - 1:
        return None
    box = [max(0, x - 12), max(0, y - 12), min(w - 1, x + bw + 12), min(h - 1, y + bh + 12)]
    inner = cv2.erode(dm, np.ones((7, 7), np.uint8))
    ys, xs = np.nonzero(inner if inner.any() else dm)
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 0.5)
    _, _, cen = cv2.kmeans(
        np.float32(np.c_[xs, ys]), min(4, len(xs)), None, crit, 3, cv2.KMEANS_PP_CENTERS
    )
    pts = [
        [int(xs[q]), int(ys[q])]
        for q in (int(np.argmin((xs - c[0]) ** 2 + (ys - c[1]) ** 2)) for c in cen)
    ]
    r = P.sam()(f, bboxes=[box], points=[pts], labels=[[1] * len(pts)], verbose=False)[0]
    sm = (
        r.masks.data[0].cpu().numpy().astype(np.uint8) if r.masks is not None else np.zeros_like(dm)
    )
    m = cv2.morphologyEx((sm | dm).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    return P.largest_filled(m)


def fix_mixed(f: np.ndarray, items) -> bool:
    """섞인 장면의 갈색 · 보라 윤곽에 붙은 어두운 면을 합침. 바뀌었으면 True."""
    hsv = cv2.cvtColor(f, cv2.COLOR_BGR2HSV)
    v = hsv[..., 2].astype(np.int16)
    ref = int(np.median(v))
    touched = False
    for it in items:
        c, m = it
        if c not in DARK.values():
            continue
        others = np.zeros(m.shape, bool)
        for o in items:
            if o is not it:
                others |= cv2.dilate(o[1], np.ones((5, 5), np.uint8)) > 0
        cand = C.dark_region(f, purple=(c == DARK["soma_p"]))
        if c == DARK["soma_a"]:  # 거의 검은 옆면은 채도가 낮음
            cand |= v < ref - 90
        near = cv2.dilate(m, np.ones((31, 31), np.uint8)) > 0
        new = (m.astype(bool) | (cand & near & ~others)).astype(np.uint8)
        new = cv2.morphologyEx(new, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8)) & (~others).astype(
            np.uint8
        )
        _, lbl, _, _ = cv2.connectedComponentsWithStats(new)
        new = np.isin(lbl, [k for k in np.unique(lbl[m > 0]) if k]).astype(np.uint8)
        cs, _ = cv2.findContours(new, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        out = np.zeros_like(new)
        cv2.drawContours(out, cs, -1, 1, -1)
        out &= (~others).astype(np.uint8)
        grow = out.sum() / max(1, m.sum())
        if 1.05 < grow < 2.2:  # 너무 커지면 배경 · 그림자까지 붙은 것 → 그대로 둠
            it[1] = out
            touched = True
    return touched


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="갈색 · 보라 손목 카메라 윤곽 보정")
    ap.add_argument("mode", choices=["single", "mixed"])
    ap.add_argument("--out", type=Path, default=DATASET)
    args = ap.parse_args(argv)
    rows = read_manifest(args.out / "manifest.csv")
    keep, changed, dropped = [], 0, 0
    for r in rows:
        wrist = r["cam"] in ("left", "right")
        if args.mode == "single" and wrist and r["cls"] in DARK:
            f, lab, items = load_masks(args.out / r["image"])
            new = fix_single(f, items[0][1], purple=(r["cls"] == "soma_p"))
            if new is None:  # 고칠 수 없으면 그 장면을 뺌
                (args.out / r["image"]).unlink()
                lab.unlink()
                dropped += 1
                continue
            write_masks(lab, [[DARK[r["cls"]], new]], f.shape[1], f.shape[0])
            r["fix"] = "dark_sam"
            changed += 1
        elif args.mode == "mixed" and wrist and r["cls"] == "mixed":
            f, lab, items = load_masks(args.out / r["image"])
            if fix_mixed(f, items):
                write_masks(lab, items, f.shape[1], f.shape[0])
                changed += 1
        keep.append(r)
    write_manifest(args.out / "manifest.csv", keep)
    print(f"{args.mode}: 고침 {changed} · 뺌 {dropped} · 전체 {len(keep)}")


if __name__ == "__main__":
    main()
