"""YOLO 분할 데이터 → COCO instance segmentation (OTX · Geti 용). 이미지는 복사하지 않고 링크(안 되면 복사).

python -m spikes.soma_seg.to_coco --src <soma_seg_v1> --dst <soma_coco>
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
from pathlib import Path

from spikes.soma_seg.common import DATASET, NAMES, coco_annotation, parse_label_line


def convert(src: Path, dst: Path, w: int = 640, h: int = 480) -> dict:
    (dst / "annotations").mkdir(parents=True, exist_ok=True)
    (dst / "images").mkdir(exist_ok=True)
    counts = {}
    for split in ("train", "val"):
        link = dst / "images" / split
        if not link.exists():
            try:
                os.symlink((src / "images" / split).resolve(), link, target_is_directory=True)
            except OSError:  # Windows 에서 권한 없으면 복사
                shutil.copytree(src / "images" / split, link)
        imgs, anns = [], []
        for i, p in enumerate(sorted((src / "images" / split).glob("*.jpg")), 1):
            imgs.append({"id": i, "file_name": p.name, "width": w, "height": h})
            lab = src / "labels" / split / (p.stem + ".txt")
            for line in lab.read_text(encoding="utf-8").splitlines():
                parsed = parse_label_line(line, w, h)
                if parsed:
                    anns.append(coco_annotation(len(anns) + 1, i, parsed[0], parsed[1]))
        cats = [{"id": k + 1, "name": n} for k, n in enumerate(NAMES)]
        (dst / "annotations" / f"instances_{split}.json").write_text(
            json.dumps({"images": imgs, "annotations": anns, "categories": cats}), encoding="utf-8"
        )
        counts[split] = (len(imgs), len(anns))
    return counts


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="YOLO 분할 → COCO")
    ap.add_argument("--src", type=Path, default=DATASET)
    ap.add_argument("--dst", type=Path, default=DATASET.with_name("soma_coco"))
    a = ap.parse_args(argv)
    for split, (ni, na) in convert(a.src, a.dst).items():
        print(split, ni, "장", na, "조각")


if __name__ == "__main__":
    main()
