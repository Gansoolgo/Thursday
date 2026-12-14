"""hand3_v3 = hand3_v2 (손 3클래스 + 손바닥 부분, 위 카메라) + 4 gripper_on_palm (손바닥 위 그리퍼 도착).

hand3_v2 데이터 · 결과는 건드리지 않는다 (data/hand3_v2 · runs/hand3_v2 그대로, 새 폴더 data/hand3_v3 · runs/hand3_v3).

새 사진 (data/hand3_v3_new, 12/11 손바닥 위 그리퍼 녹화 5개 · 위 카메라, hand3_v3_prep.py)
  - 손 4클래스 라벨 = hand3_v2 last.pt 자동 라벨 (conf PSEUDO_CONF, 원본 크기 마스크 윤곽)
  - gripper_on_palm = 손끝 mm(관절 기구학) → 위 카메라 투영 상자 (READY 인 팔만, gripper.json)
나눔: 기존 = v2 그대로 (학습 세트 1·2·4·5, 평가 세트 3). 새 사진 = rec_160032 평가, 나머지 4개 학습 (사람 단위).
학습 = v2 와 같은 설정 (yolo26n-seg.pt, 640, 120 epoch, fliplr=0, overlap_mask=False, seed 0), last.pt 로 평가.
평가: v3 를 기존 평가 · 새 평가 각각, v2 를 기존 평가 (기존 클래스가 나빠졌는지 비교),
      새 평가 사진 단위 도착 판정 (READY 사진에서 상자 찾음 · NOT 사진에서 잘못 찾음).
"""

import json
import shutil
from collections import Counter
from pathlib import Path

from ultralytics import YOLO

HOME = Path.home() / "thursday"
D = HOME / "data"
V2 = D / "hand3_v2"
NEW = D / "hand3_v3_new"
OUT = D / "hand3_v3"
NAME = "hand3_v3"
V2_PT = HOME / "runs" / "hand3_v2" / "weights" / "last.pt"
VAL_RECS = {"rec_160032"}
PSEUDO_CONF = 0.5
NAMES = {0: "left_palm", 1: "right_palm", 2: "hand_other", 3: "palm_area", 4: "gripper_on_palm"}

shutil.rmtree(OUT, ignore_errors=True)
for kind in ("images", "labels"):
    for sp in ("train", "test"):
        (OUT / kind / sp).mkdir(parents=True, exist_ok=True)

# 1) 기존 v2 데이터 그대로 복사
old_test = []
for sp in ("train", "test"):
    for ip in sorted((V2 / "images" / sp).glob("*.jpg")):
        shutil.copy(ip, OUT / "images" / sp / ip.name)
        shutil.copy(V2 / "labels" / sp / f"{ip.stem}.txt", OUT / "labels" / sp / f"{ip.stem}.txt")
        if sp == "test":
            old_test.append(str(OUT / "images" / sp / ip.name))

# 2) 새 사진: v2 자동 라벨 + 그리퍼 상자
meta = json.loads((NEW / "gripper.json").read_text(encoding="utf-8"))
v2 = YOLO(str(V2_PT))
cls_n, new_n = Counter(), Counter()
new_test = []
names = sorted(meta)
for k in range(0, len(names), 32):
    batch = names[k : k + 32]
    res = v2.predict(
        [str(NEW / "images" / n) for n in batch],
        conf=PSEUDO_CONF,
        imgsz=640,
        device=0,
        retina_masks=True,
        verbose=False,
    )
    for n, r in zip(batch, res, strict=True):
        lines = []
        if r.masks is not None:
            for c, poly in zip(r.boxes.cls.tolist(), r.masks.xyn, strict=True):
                if len(poly) >= 3:
                    lines.append(f"{int(c)} " + " ".join(f"{x:.6f} {y:.6f}" for x, y in poly))
                    cls_n[int(c)] += 1
        for b in meta[n]["boxes"]:
            lines.append("4 " + " ".join(f"{v:.6f}" for v in b))
            cls_n[4] += 1
        sp = "test" if meta[n]["rec"] in VAL_RECS else "train"
        shutil.copy(NEW / "images" / n, OUT / "images" / sp / n)
        (OUT / "labels" / sp / f"{Path(n).stem}.txt").write_text(
            "\n".join(lines) + ("\n" if lines else "")
        )
        new_n[sp] += 1
        if sp == "test":
            new_test.append(str(OUT / "images" / sp / n))
print(
    "NEW", dict(new_n), "LABELS(new)", {NAMES[c]: v for c, v in sorted(cls_n.items())}, flush=True
)

(OUT / "test_old.txt").write_text("\n".join(old_test) + "\n")
(OUT / "test_new.txt").write_text("\n".join(new_test) + "\n")


def yaml(path: Path, val: str, names: dict) -> Path:
    path.write_text(
        f"path: {OUT}\ntrain: images/train\nval: {val}\nnames:\n"
        + "".join(f"  {k}: {v}\n" for k, v in names.items()),
        encoding="utf-8",
    )
    return path


y_all = yaml(OUT / "data.yaml", "images/test", NAMES)
y_old = yaml(OUT / "data_test_old.yaml", "test_old.txt", NAMES)
y_new = yaml(OUT / "data_test_new.yaml", "test_new.txt", NAMES)

# 3) 학습 (v2 와 같은 설정)
m = YOLO(str(HOME / "yolo26n-seg.pt"))
m.train(
    data=str(y_all),
    imgsz=640,
    epochs=120,
    patience=0,
    batch=16,
    device=0,
    fliplr=0.0,
    overlap_mask=False,
    seed=0,
    deterministic=True,
    workers=4,
    project=str(HOME / "runs"),
    name=NAME,
    exist_ok=True,
    plots=True,
)
last = HOME / "runs" / NAME / "weights" / "last.pt"


def report(tag, pt, y):
    r = YOLO(str(pt)).val(
        data=str(y),
        split="val",
        imgsz=640,
        device=0,
        batch=16,
        plots=True,
        project=str(HOME / "runs" / NAME),
        name=f"eval_{tag}",
        exist_ok=True,
    )
    out = {
        r.names[i]: {
            "P": round(float(r.seg.p[k]), 3),
            "R": round(float(r.seg.r[k]), 3),
            "mask_map50": round(float(r.seg.ap50[k]), 3),
            "box_map50": round(float(r.box.ap50[k]), 3),
        }
        for k, i in enumerate(r.seg.ap_class_index)
    }
    print("RESULT", tag, out, flush=True)


report("v3_old_test", last, y_old)
report("v3_new_test", last, y_new)
report("v2_old_test", V2_PT, V2 / "data.yaml")

# 4) 새 평가 사진 단위 도착 판정 (conf 0.5)
v3 = YOLO(str(last))
hit = Counter()
for p in new_test:
    n = Path(p).name
    r = v3.predict(p, conf=0.5, imgsz=640, device=0, verbose=False)[0]
    found = int((r.boxes.cls == 4).sum()) if r.boxes is not None else 0
    want = len(meta[n]["boxes"])
    if want:
        hit["READY 사진"] += 1
        hit["READY 찾음"] += int(found > 0)
    else:
        hit["NOT 사진"] += 1
        hit["NOT 잘못 찾음"] += int(found > 0)
print("ARRIVAL", dict(hit), flush=True)
print("DONE", last, flush=True)
