"""손 3클래스 + 손바닥 부분 v2 (v1 과 같은 데이터, overlap_mask=False — 손 전체 마스크에 손바닥 부분 구멍 안 나게): 위 카메라만. 학습 = 세트 1 · 2 · 4 · 5, 평가 = 세트 3 (줄무늬 긴소매, 처음 보는 옷 — 세트 4 위 카메라엔 손바닥 위 손이 없음).

클래스: 0 left_palm (왼손, 손바닥 위) · 1 right_palm (오른손, 손바닥 위) · 2 hand_other (손바닥 위 아님)
        3 palm_area (손바닥 위인 손의 손가락 뺀 부분 = MediaPipe 0·1·5·9·13·17 다각형 ∩ 손 윤곽)
라벨 = 손 윤곽(labels_trim 의 1번) + MediaPipe 손 판별·21점 (probe_top.json).
  - 왼/오른 = MediaPipe 판별 (사람 본인 손). 손바닥 위 = 손 판별 + 21점 방향 점수 > 0.4
  - MediaPipe 가 못 찾은 손 · 판별 점수 < 0.6 인 손이 있는 사진은 뺌 (모르는 손을 배경으로 배우지 않게)
fliplr=0 (좌우 뒤집으면 왼손 ↔ 오른손이 바뀜). 120 epoch 고정, last.pt 로 평가.

GPU 서버에서 실행한 그대로 둔 기록용 스크립트 (경로 ~/thursday/..., ultralytics 필요). 먼저 mp_probe.py 로 probe_top.json 을 만든다.
"""

import json
import shutil
from collections import Counter
from pathlib import Path

import cv2
import numpy as np
from ultralytics import YOLO

HOME = Path.home() / "thursday"
D = HOME / "data"
OUT = D / "hand3_v2"
NAME = "hand3_v2"
UP_TH, SCORE_TH = 0.4, 0.6
NAMES = {0: "left_palm", 1: "right_palm", 2: "hand_other", 3: "palm_area"}

probe = {}
for r in json.loads((HOME / "hand3" / "probe_top.json").read_text()):
    probe.setdefault(r["img"], []).append(r)


def up_score(lm, label):
    v1, v2 = lm[5] - lm[0], lm[17] - lm[0]
    sn = (v1[0] * v2[1] - v1[1] * v2[0]) / np.linalg.norm(v1) / np.linalg.norm(v2)
    return -sn if label == "Right" else sn


def mask_poly(mask):
    cs, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cs = [c for c in cs if cv2.contourArea(c) >= 20]
    return max(cs, key=cv2.contourArea).reshape(-1, 2) if cs else None


def fmt(c, p, w, h):
    return f"{c} " + " ".join(f"{x / w:.6f} {y / h:.6f}" for x, y in p)


shutil.rmtree(OUT, ignore_errors=True)
n, cls_n, drop = Counter(), Counter(), Counter()
imgs = sorted(p for s in ("hp2", "hp3") for p in (D / s / "frames").glob("*-top-*.jpg"))
for ip in imgs:
    key = str(ip.relative_to(D))
    hands = probe.get(key, [])
    if any(r["res"] is None for r in hands):
        drop["mp_miss"] += 1
        continue
    if any(r["res"]["mp_score"] < SCORE_TH for r in hands):
        drop["low_score"] += 1
        continue
    h, w = cv2.imread(str(ip)).shape[:2]
    lines = []
    for r in hands:
        poly = np.array(r["poly"])
        lm = np.array(r["res"]["lm"])
        label = r["res"]["mp_label"]
        if up_score(lm, label) > UP_TH:
            c = 0 if label == "Left" else 1
            hm = np.zeros((h, w), np.uint8)
            cv2.fillPoly(hm, [poly.round().astype(np.int32)], 1)
            pm = np.zeros((h, w), np.uint8)
            cv2.fillPoly(pm, [lm[[0, 1, 5, 9, 13, 17]].round().astype(np.int32)], 1)
            pa = mask_poly(hm & pm)
            if pa is not None:
                lines.append(fmt(3, pa, w, h))
                cls_n[3] += 1
        else:
            c = 2
        lines.append(fmt(c, poly, w, h))
        cls_n[c] += 1
    split = "test" if ip.name.startswith("s3-") else "train"
    for kind in ("images", "labels"):
        (OUT / kind / split).mkdir(parents=True, exist_ok=True)
    shutil.copy(ip, OUT / "images" / split / ip.name)
    (OUT / "labels" / split / f"{ip.stem}.txt").write_text(
        "\n".join(lines) + ("\n" if lines else "")
    )
    n[split] += 1
print(
    "DATA",
    dict(n),
    "DROP",
    dict(drop),
    "CLASSES",
    {NAMES[k]: v for k, v in sorted(cls_n.items())},
    flush=True,
)

y = OUT / "data.yaml"
y.write_text(
    f"path: {OUT}\ntrain: images/train\nval: images/test\nnames:\n"
    + "".join(f"  {k}: {v}\n" for k, v in NAMES.items()),
    encoding="utf-8",
)
m = YOLO(str(HOME / "yolo26n-seg.pt"))
m.train(
    data=str(y),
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
r = YOLO(str(last)).val(
    data=str(y),
    split="val",
    imgsz=640,
    device=0,
    batch=16,
    plots=True,
    project=str(HOME / "runs" / NAME),
    name="eval_test",
    exist_ok=True,
)
print(
    "RESULT",
    {
        r.names[i]: {
            "P": round(float(r.seg.p[k]), 3),
            "R": round(float(r.seg.r[k]), 3),
            "mask_map50": round(float(r.seg.ap50[k]), 3),
            "mask_map50_95": round(float(r.seg.ap[k]), 3),
        }
        for k, i in enumerate(r.seg.ap_class_index)
    },
    flush=True,
)
