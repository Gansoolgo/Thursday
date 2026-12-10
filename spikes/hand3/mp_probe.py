"""손 3클래스 1단계: 위 카메라 손 윤곽마다 MediaPipe 손 21점 검출률 재기.

입력: data/hp2, hp3 의 *-top-*.jpg + labels_trim (0=person, 1=hand 다각형)
출력: hand3/probe.json (손 윤곽마다 검출 여부 · 손 판별 · 21점), hand3/probe_vis/ 샘플 그림

GPU 서버에서 실행한 그대로 둔 기록용 스크립트 (경로 ~/thursday/..., mediapipe 필요). 모델: hand_landmarker.task (config/devices.yaml models.hand 주소).
"""

import json
import sys
from pathlib import Path

import cv2
import mediapipe as mp
import numpy as np
from mediapipe.tasks import python as mpt
from mediapipe.tasks.python import vision

HOME = Path.home() / "thursday"
D = HOME / "data"
OUT = HOME / "hand3"
VIS = OUT / "probe_vis"
VIS.mkdir(parents=True, exist_ok=True)
CAM = sys.argv[1] if len(sys.argv) > 1 else "top"

opts = vision.HandLandmarkerOptions(
    base_options=mpt.BaseOptions(model_asset_path=str(OUT / "hand_landmarker.task")),
    running_mode=vision.RunningMode.IMAGE,
    num_hands=1,
    min_hand_detection_confidence=0.3,
    min_hand_presence_confidence=0.3,
)
det = vision.HandLandmarker.create_from_options(opts)


def polys(txt, w, h):
    out = []
    if not txt.exists():
        return out
    for line in txt.read_text().split("\n"):
        v = line.split()
        if len(v) < 7:
            continue
        p = np.array(v[1:], float).reshape(-1, 2) * [w, h]
        out.append((int(v[0]), p))
    return out


def run_crop(img, poly):
    x0, y0 = poly.min(0)
    x1, y1 = poly.max(0)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    s = max(x1 - x0, y1 - y0, 60) * 1.8
    h, w = img.shape[:2]
    a, b = int(max(cx - s / 2, 0)), int(max(cy - s / 2, 0))
    c, d = int(min(cx + s / 2, w)), int(min(cy + s / 2, h))
    crop = img[b:d, a:c]
    k = 256 / max(crop.shape[:2])
    crop = cv2.resize(crop, None, fx=k, fy=k)
    rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
    r = det.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb)))
    if not r.hand_landmarks:
        return None
    lm = np.array(
        [[p.x * crop.shape[1] / k + a, p.y * crop.shape[0] / k + b] for p in r.hand_landmarks[0]]
    )
    hd = r.handedness[0][0]
    return {
        "mp_label": hd.category_name,
        "mp_score": round(hd.score, 3),
        "lm": lm.round(1).tolist(),
    }


rows = []
imgs = sorted(p for s in ("hp2", "hp3") for p in (D / s / "frames").glob(f"*-{CAM}-*.jpg"))
for i, ip in enumerate(imgs):
    img = cv2.imread(str(ip))
    h, w = img.shape[:2]
    ps = polys(ip.parent.parent / "labels_trim" / f"{ip.stem}.txt", w, h)
    person = [p for c, p in ps if c == 0]
    pcx = float(np.mean(np.concatenate(person)[:, 0])) if person else None
    for j, (c, p) in enumerate(ps):
        if c != 1:
            continue
        r = run_crop(img, p)
        rows.append(
            {
                "img": str(ip.relative_to(D)),
                "k": j,
                "poly": p.round(1).tolist(),
                "cx": round(float(p[:, 0].mean()), 1),
                "person_cx": pcx,
                "res": r,
            }
        )
    if i % 100 == 0:
        print(i, len(imgs), flush=True)

(OUT / f"probe_{CAM}.json").write_text(json.dumps(rows))
n = len(rows)
ok = sum(r["res"] is not None for r in rows)
print("HANDS", n, "DETECTED", ok, round(ok / max(n, 1), 3), flush=True)
