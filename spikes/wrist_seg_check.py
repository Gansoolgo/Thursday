"""손목 카메라 사진에서 소마 조각 찾기 · 중심 · 각도 읽기가 되는지 (spike, 팔 안 움직임).

팀 분할 학습 자료(soma_seg_v1)의 사진과 라벨 윤곽으로, 분할 모델(config/devices.yaml
models.soma_seg) 마스크가 라벨과 얼마나 맞는지 잰다. 손목 집기 맞추기 1단계의 "사진 → 조각 위치"
부분만 본다 (mm 정확도는 팔 위치를 모르는 사진이라 여기서 못 잼).

재는 것 (라벨 조각 하나마다)
- 찾음: 같은 종류 모델 마스크가 라벨과 IoU 0.5 이상
- 종류 틀림: 다른 종류 마스크가 라벨과 IoU 0.5 이상으로 더 잘 겹침
- 중심 오차: 마스크 무게중심 차이 (픽셀, 조각 크기 대비 %)
- 각도 오차: 가장 긴 곧은 모서리 방향 차이 (도). 비슷한 길이 모서리가 둘이면 가까운 쪽
  angle_err90: 90° 주기 차이 (한 칸 집기는 집게를 90° 돌려도 같음)

실행 (PowerShell, 레포 폴더에서):
    .venv\\Scripts\\python.exe spikes/wrist_seg_check.py              # val 사진, 4대 카메라
    .venv\\Scripts\\python.exe spikes/wrist_seg_check.py --split all  # train 도 (모델이 본 사진)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.vision.backend import soma_segmentation  # noqa: E402

DATA = Path(
    os.environ.get("SOMA_DATA", ROOT / "outputs/soma_seg_team_20261202/soma_seg_v1_data_20261202")
)
NAMES = ["soma_v", "soma_l", "soma_t", "soma_z", "soma_a", "soma_b", "soma_p"]
CAMS = ("left", "right", "top", "side")
OUT = ROOT / "logs" / "wrist_seg_check"


def model_path() -> Path:
    cfg = yaml.safe_load((ROOT / "config/devices.yaml").read_text(encoding="utf-8"))
    return ROOT / cfg["models"]["soma_seg"] / "best.xml"


def label_masks(txt: Path, shape) -> list[tuple[str, np.ndarray]]:
    h, w = shape
    out = []
    for line in txt.read_text(encoding="utf-8").splitlines():
        v = line.split()
        if len(v) < 7:
            continue
        px = np.array(v[1:], float).reshape(-1, 2) * [w, h]
        m = np.zeros(shape, np.uint8)
        cv2.fillPoly(m, [np.round(px * 16).astype(np.int32)], 1, shift=4)
        out.append((NAMES[int(v[0])], m.astype(bool)))
    return out


def iou(a: np.ndarray, b: np.ndarray) -> float:
    u = np.logical_or(a, b).sum()
    return float(np.logical_and(a, b).sum() / u) if u else 0.0


def edge_hist(mask: np.ndarray) -> np.ndarray:
    """테두리 방향 히스토그램 (0~179°, 1° 칸, 길이 가중 · 부드럽게).

    모델 마스크는 160 칸을 4 배로 키워 계단 모양이라, 픽셀 기울기를 쓰면 0° · 90° 로 쏠린다.
    그래서 윤곽을 곧은 선분 몇 개로 줄인 뒤 (approxPolyDP) 선분 방향을 길이만큼 센다.
    """
    cs, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    h = np.zeros(180)
    for c in cs:
        poly = cv2.approxPolyDP(c, 0.015 * cv2.arcLength(c, True), True)[:, 0].astype(float)
        d = np.roll(poly, -1, axis=0) - poly
        ang = np.degrees(np.arctan2(d[:, 1], d[:, 0])) % 180.0
        np.add.at(h, np.minimum(ang.astype(int), 179), np.hypot(d[:, 0], d[:, 1]))
    k = np.exp(-0.5 * (np.arange(-6, 7) / 2.0) ** 2)
    return np.convolve(np.concatenate([h[-6:], h, h[:6]]), k, "valid")


def peaks(h: np.ndarray, n: int = 2, gap: int = 20) -> list[tuple[float, float]]:
    """센 방향 n 개 (도, 세기). 서로 gap° 이상 떨어진 것만."""
    out = []
    for i in np.argsort(-h):
        if all(min(abs(i - j), 180 - abs(i - j)) >= gap for j, _ in out):
            out.append((int(i), float(h[i])))
        if len(out) == n:
            break
    return out


def center_angle(mask: np.ndarray) -> tuple[np.ndarray, list[tuple[float, float]]]:
    """무게중심 (x, y) 와 가장 센 모서리 방향 두 개 (0~180°).

    사진이 비스듬하면 정육면체 모서리가 사진에서 90° 로 안 보여 "90° 주기" 각도는 못 쓴다.
    그래서 가장 긴 곧은 모서리 방향을 읽는다.
    """
    ys, xs = np.nonzero(mask)
    return np.array([xs.mean(), ys.mean()]), peaks(edge_hist(mask))


def angle_diff(a: float, b: float) -> float:
    d = abs(a - b) % 180.0
    return min(d, 180.0 - d)


def angle_err(lab_peaks, model_peaks) -> float:
    """모델의 가장 센 모서리가 라벨의 센 모서리 둘 중 (두 번째가 첫째의 70% 이상이면) 가까운 쪽과
    몇 도 차이인가. 두 모서리 길이가 비슷하면 어느 쪽이 "가장 길다" 는 갈릴 수 있어서."""
    m = model_peaks[0][0]
    cands = [lab_peaks[0][0]]
    if len(lab_peaks) > 1 and lab_peaks[1][1] >= 0.7 * lab_peaks[0][1]:
        cands.append(lab_peaks[1][0])
    return min(angle_diff(m, c) for c in cands)


def angle_err90(lab_peaks, model_peaks) -> float:
    """90° 주기 차이: 한 칸(정육면체)을 집을 때는 집게를 90° 돌려도 같은 집기라서."""
    d = abs(model_peaks[0][0] - lab_peaks[0][0]) % 90.0
    return min(d, 90.0 - d)


def check_image(img_path: Path, txt: Path, model: Path) -> list[dict]:
    bgr = cv2.imread(str(img_path))
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    dets = soma_segmentation(model, "CPU", rgb)
    rows = []
    for piece, lab in label_masks(txt, rgb.shape[:2]):
        same = [(iou(m, lab), m, s) for pid, s, m in dets if pid == f"{piece}_0"]
        any_ = [(iou(m, lab), pid[:-2]) for pid, s, m in dets]
        best_same = max(same, key=lambda r: r[0]) if same else (0.0, None, 0.0)
        best_any = max(any_, default=(0.0, None))
        row = {
            "image": img_path.name,
            "piece": piece,
            "label_px": int(lab.sum()),
            "iou": round(best_same[0], 4),
            "found": best_same[0] >= 0.5,
            "wrong_class": best_any[0] >= 0.5
            and best_any[1] != piece
            and best_any[0] > best_same[0],
            "touches_edge": bool(
                lab[0].any() or lab[-1].any() or lab[:, 0].any() or lab[:, -1].any()
            ),
        }
        if row["found"]:
            (c_l, p_l), (c_m, p_m) = center_angle(lab), center_angle(best_same[1])
            size = float(np.sqrt(lab.sum()))
            err = float(np.linalg.norm(c_l - c_m))
            row |= {
                "center_err_px": round(err, 2),
                "center_err_pct": round(100 * err / size, 2),
                "angle_err_deg": round(angle_err(p_l, p_m), 2),
                "angle_err90_deg": round(angle_err90(p_l, p_m), 2),
            }
        rows.append(row)
    extra = sum(
        1
        for pid, s, m in dets
        if not any(pid == f"{p}_0" for p, _ in label_masks(txt, rgb.shape[:2]))
    )
    if rows:
        rows[0]["extra_dets_in_image"] = extra
    return rows


def summarize(rows: list[dict]) -> dict:
    n = len(rows)
    found = [r for r in rows if r["found"]]
    out = {
        "pieces": n,
        "images": len({r["image"] for r in rows}),
        "found": len(found),
        "found_pct": round(100 * len(found) / n, 1) if n else None,
        "wrong_class": sum(r["wrong_class"] for r in rows),
        "extra_dets": sum(r.get("extra_dets_in_image", 0) for r in rows),
    }
    if found:
        for k in ("iou", "center_err_px", "center_err_pct", "angle_err_deg", "angle_err90_deg"):
            v = np.array([r[k] for r in found])
            out[k] = {
                "median": round(float(np.median(v)), 2),
                "p90": round(float(np.percentile(v, 90)), 2),
                "max": round(float(v.max()), 2),
            }
    inner = [r for r in rows if not r["touches_edge"]]
    if inner:
        out["found_pct_not_at_edge"] = round(100 * sum(r["found"] for r in inner) / len(inner), 1)
        out["pieces_not_at_edge"] = len(inner)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--split", choices=("val", "train", "all"), default="val")
    ap.add_argument("--cams", nargs="+", default=list(CAMS))
    args = ap.parse_args(argv)
    model = model_path()
    if not model.exists():
        ap.exit(2, f"모델이 없습니다: {model}\n")
    splits = ("train", "val") if args.split == "all" else (args.split,)
    OUT.mkdir(parents=True, exist_ok=True)
    by_key: dict[str, list[dict]] = defaultdict(list)
    log = OUT / f"rows_{args.split}.jsonl"
    with log.open("w", encoding="utf-8") as f:
        for split in splits:
            for img in sorted((DATA / "images" / split).glob("*.jpg")):
                cam = next((c for c in args.cams if f"_{c}_f" in img.name), None)
                txt = DATA / "labels" / split / (img.stem + ".txt")
                if cam is None or not txt.exists():
                    continue
                for r in check_image(img, txt, model):
                    r |= {"split": split, "cam": cam}
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
                    by_key[f"{split}/{cam}"].append(r)
                    by_key[f"{split}/{cam}/{r['piece']}"].append(r)
    summary = {k: summarize(v) for k, v in sorted(by_key.items())}
    (OUT / f"summary_{args.split}.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    for k, s in summary.items():
        if k.count("/") == 1:
            print(k, json.dumps(s, ensure_ascii=False))
    print("자세히:", log)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
