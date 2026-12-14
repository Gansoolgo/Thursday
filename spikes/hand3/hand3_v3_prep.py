"""hand3_v3 학습용 새 사진 준비 (#38): 손바닥 위 그리퍼 녹화 → 위 카메라 사진 + gripper_on_palm 상자.

hand3_v2(손 3클래스 + 손바닥 부분, 위 카메라)에 5번째 클래스 gripper_on_palm 을 더해 다시 학습하려고
녹화(gripper_capture.py)에서 위 카메라 사진을 고르고, READY 인 팔의 그리퍼 둘레 상자를 만든다.
손바닥 4클래스 라벨은 여기서 만들지 않는다 → GPU 서버에서 hand3_v2 로 자동 라벨 (train_hand3_v3.py).

고르는 법 (gripper_dataset.py 와 같음)
  - 라벨 경계 앞뒤 --edge 장 · SKIP 은 뺀다
  - NOT 은 --not-every 장마다 1장 (거의 같은 사진이 많음)
상자: 손끝 mm 를 위 카메라 화면으로 (팀 바닥 보정 H 에서 계산한 투영). 가운데 = 손끝보다 --drop-mm 아래,
  한 변 --box-mm 정사각 → 화면 점 4개를 다각형으로 (YOLO seg 형식, 0~1).

출력 (--out, 기본 data/raw/hand3_v3_new/)
  images/<녹화>-<번호>.jpg   위 카메라 원본
  gripper.json               {사진 이름: {"rec", "label", "boxes": [[x0,y0,x1,y1,...] 0~1 다각형]}}
  preview.jpg                상자를 그린 몇 장

실행 (Thursday 폴더에서): .venv\\Scripts\\python.exe spikes\\hand3\\hand3_v3_prep.py --clean
"""

from __future__ import annotations

import argparse
import json
import random
import shutil
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import gripper_dataset as gd  # noqa: E402  (투영 · 경계 계산 같이 씀)


def box_poly(p, tip, box_mm: float, drop_mm: float, w: int, h: int) -> list[float] | None:
    """손끝 아래 drop_mm 를 가운데로 한 변 box_mm 정사각을 위 카메라 화면 다각형(0~1)으로."""
    cx, cy, depth = gd.project(p, (tip[0], tip[1], tip[2] - drop_mm))
    if depth <= 0 or not (0 <= cx < w and 0 <= cy < h):
        return None
    half_mm = box_mm / 2
    pts = []
    for dx, dy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):  # 매트 위 같은 높이 정사각 → 화면
        u, v, _ = gd.project(p, (tip[0] + dx * half_mm, tip[1] + dy * half_mm, tip[2] - drop_mm))
        pts.append((min(max(u, 0), w - 1) / w, min(max(v, 0), h - 1) / h))
    return [round(c, 6) for xy in pts for c in xy]


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--src", type=Path, default=ROOT / "data" / "raw" / "gripper_palm")
    ap.add_argument("--out", type=Path, default=ROOT / "data" / "raw" / "hand3_v3_new")
    ap.add_argument("--box-mm", type=float, default=150.0, help="상자 한 변 mm")
    ap.add_argument(
        "--drop-mm", type=float, default=40.0, help="상자 가운데를 손끝보다 이만큼 아래로"
    )
    ap.add_argument("--edge", type=int, default=2)
    ap.add_argument("--not-every", type=int, default=3)
    ap.add_argument("--clean", action="store_true")
    a = ap.parse_args()

    from app.vision import table_calib

    c = (table_calib.team_only().get("cameras") or {}).get("front")
    if not c or c.get("H") is None:
        sys.exit("위(front) 카메라 팀 보정이 없음")
    p, _f, _pos = gd.camera_from_h(c["H"], c["image_size"])

    if a.clean and a.out.exists():
        shutil.rmtree(a.out)
    (a.out / "images").mkdir(parents=True, exist_ok=True)
    meta: dict = {}
    n = {"READY 사진": 0, "NOT 사진": 0, "상자": 0, "경계 뺌": 0, "SKIP 뺌": 0, "NOT 줄임": 0}
    for rec in gd.find_recordings(a.src):
        rows = [json.loads(line) for line in (rec / "frames.jsonl").open(encoding="utf-8")]
        if rows and "ready_arms" not in rows[0]:
            print(f"{rec.name}: 팔별 라벨 없음 - 건너뜀")
            continue
        skip = gd.edge_skip([r["label"] for r in rows], a.edge)
        k_not = 0
        for k, r in enumerate(rows):
            if r["label"] == "SKIP":
                n["SKIP 뺌"] += 1
                continue
            if k in skip:
                n["경계 뺌"] += 1
                continue
            if not r["ready_arms"]:
                k_not += 1
                if (k_not - 1) % a.not_every:
                    n["NOT 줄임"] += 1
                    continue
            top = next((f for f in r["files"] if f.endswith("_cam0.jpg")), None)
            if top is None:
                continue
            img = cv2.imread(str(rec / top))
            h, w = img.shape[:2]
            boxes = []
            for arm in r["ready_arms"]:
                tip = (r["arms"].get(arm) or {}).get("tip_mm")
                poly = box_poly(p, tip, a.box_mm, a.drop_mm, w, h) if tip else None
                if poly:
                    boxes.append(poly)
            if r["ready_arms"] and not boxes:
                continue  # READY 인데 상자를 못 만들면 (화면 밖) 그 사진은 쓰지 않는다
            name = f"g-{rec.name[4:]}-{r['i']:05d}.jpg"
            shutil.copy(rec / top, a.out / "images" / name)
            meta[name] = {"rec": rec.name, "label": r["label"], "boxes": boxes}
            n["READY 사진" if boxes else "NOT 사진"] += 1
            n["상자"] += len(boxes)
    (a.out / "gripper.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8"
    )

    rnd = random.Random(0)
    ready = [k for k, v in meta.items() if v["boxes"]]
    tiles = []
    for name in rnd.sample(ready, min(8, len(ready))):
        im = cv2.imread(str(a.out / "images" / name))
        h, w = im.shape[:2]
        for b in meta[name]["boxes"]:
            pts = (np.array(b).reshape(-1, 2) * [w, h]).round().astype(np.int32)
            cv2.polylines(im, [pts], True, (0, 0, 255), 3)
        cv2.putText(im, f"{name} {meta[name]['label']}", (5, 22), 0, 0.6, (0, 255, 255), 2)
        tiles.append(cv2.resize(im, (320, 240)))
    if tiles:
        while len(tiles) % 4:
            tiles.append(np.zeros_like(tiles[0]))
        cv2.imwrite(
            str(a.out / "preview.jpg"),
            np.vstack([np.hstack(tiles[i : i + 4]) for i in range(0, len(tiles), 4)]),
        )
    print("저장:", a.out, n)


if __name__ == "__main__":
    main()
