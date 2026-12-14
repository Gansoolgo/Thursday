"""손바닥 위 그리퍼 녹화 → 학습 데이터 정리 (#38). 로봇 · 카메라를 쓰지 않는다 (파일만 읽고 씀).

입력: gripper_capture.py 녹화 폴더들 (data/raw/gripper_palm/날짜/rec_*/frames.jsonl + 사진)
출력: data/raw/gripper_palm_ds/ (.gitignore 로 커밋 안 됨)
  train/ready · train/not · val/ready · val/not   잘라낸 사진 (팔 하나 = 한 장)
  manifest.csv   사진마다 녹화 · 번호 · 팔 · 라벨 · 손끝 mm · 나눔
  preview.jpg    무작위 몇 장 (눈으로 확인용)

하는 일
  1. 팔마다 따로 라벨: 그 팔이 ready_arms 에 있으면 ready, 아니면 not (READY1 이면 팔2 는 not).
  2. 그리퍼 둘레 자르기: 손끝 mm(관절 → 기구학, 녹화에 저장됨)를 카메라 화면 점으로 바꿔 그 둘레를 자른다.
     카메라 위치 · 초점거리는 팀 바닥 보정 H(config/camera_calibration.yaml)에서 계산한다
     (주점 = 화면 가운데 · 정사각 픽셀 가정). 자르는 크기는 mm 로 정해 멀리 있는 팔도 같은 크기로 보인다.
     손바닥이 그리퍼 아래에 있으므로 자르는 가운데는 손끝보다 --drop-mm 아래.
  3. 위 · 측면을 나란히 붙여 한 장으로 (--views pair, 기본). top · side 하나만도 된다.
  4. 라벨 경계 정리: 라벨이 바뀌는 앞뒤 --edge 장은 뺀다 (누르는 손이 늦거나 빠름).
     SKIP 은 뺀다.
  5. NOT 줄이기: --not-every 3 이면 NOT 은 3장에 1장만 (거의 같은 사진이 많음).
  6. 나누기: 녹화(= 사람) 단위. --val 로 검증 녹화를 고른다 (기본: 이름 순 마지막 녹화).

실행 (Thursday 폴더에서)
  .venv\\Scripts\\python.exe spikes\\hand3\\gripper_dataset.py
  옵션: --val rec_160032 rec_155842 · --views pair|top|side · --size 224 · --crop-mm 220 · --drop-mm 50
        --edge 2 · --not-every 3 · --clean (출력 폴더를 비우고 새로)
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import shutil
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

ARMS = ["follower_1", "follower_2"]
CAM_OF_TAG = {"cam0": "front", "cam1": "side"}  # 녹화 파일 이름 → camera_calibration.yaml 카메라
GRAY = (114, 114, 114)


def camera_from_h(h_px2mm, size) -> tuple[np.ndarray, float, np.ndarray]:
    """바닥 H (픽셀 → mm) → 3x4 투영 P (mm → 픽셀), 초점거리 px, 카메라 위치 mm.

    H 의 역 G = K [r1 r2 t] (바닥 z=0). 주점 = 화면 가운데, 정사각 픽셀이면 r1 ⟂ r2 · |r1| = |r2| 두 식에서
    초점거리 f 를 구한다 (Zhang 보정의 한 장 판). r3 = r1 × r2, 카메라가 매트 위(z > 0)가 되게 부호를 맞춘다.
    """
    g = np.linalg.inv(np.asarray(h_px2mm, float))
    cx, cy = size[0] / 2, size[1] / 2
    a = np.array([[1, 0, -cx], [0, 1, -cy], [0, 0, 1.0]]) @ g
    h1, h2 = a[:, 0], a[:, 1]
    m = np.array(
        [[h1[0] * h2[0] + h1[1] * h2[1]], [h1[0] ** 2 + h1[1] ** 2 - h2[0] ** 2 - h2[1] ** 2]]
    )
    b = -np.array([h1[2] * h2[2], h1[2] ** 2 - h2[2] ** 2])
    inv_f2 = float(np.linalg.lstsq(m, b, rcond=None)[0][0])
    if inv_f2 <= 0:
        raise ValueError("보정 H 에서 초점거리를 못 구함")
    f = 1 / np.sqrt(inv_f2)
    k = np.array([[f, 0, cx], [0, f, cy], [0, 0, 1.0]])
    bb = np.linalg.inv(k) @ g
    lam = 1 / np.linalg.norm(bb[:, 0])
    r1, r2, t = bb[:, 0] * lam, bb[:, 1] * lam, bb[:, 2] * lam
    if t[2] < 0:
        r1, r2, t = -r1, -r2, -t
    r = np.column_stack([r1, r2, np.cross(r1, r2)])
    u, _, vt = np.linalg.svd(r)
    r = u @ vt
    if (-r.T @ t)[2] < 0:  # 카메라가 매트 아래로 나오면 z 축을 뒤집는다
        r = r @ np.diag([1, 1, -1])
    return k @ np.column_stack([r, t]), float(f), -r.T @ t


def project(p: np.ndarray, xyz) -> tuple[float, float, float]:
    """mm → (u, v, 카메라까지 깊이 mm)."""
    x = p @ np.r_[np.asarray(xyz, float), 1.0]
    return float(x[0] / x[2]), float(x[1] / x[2]), float(x[2])


def crop_around(img, p, f, tip, crop_mm: float, drop_mm: float, size: int):
    """손끝 아래 drop_mm 를 가운데로 crop_mm 정사각을 잘라 size 로. 화면 밖이면 회색으로 채움.

    → (사진, 화면 안 비율). 가운데가 화면 밖이면 (None, 0).
    """
    cx, cy, depth = project(p, (tip[0], tip[1], tip[2] - drop_mm))
    if depth <= 0:
        return None, 0.0
    half = max(8, round(f * crop_mm / 2 / depth))
    h, w = img.shape[:2]
    if not (0 <= cx < w and 0 <= cy < h):
        return None, 0.0
    x0, y0, x1, y1 = round(cx) - half, round(cy) - half, round(cx) + half, round(cy) + half
    pad = max(0, -x0, -y0, x1 - w, y1 - h)
    big = (
        cv2.copyMakeBorder(img, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=GRAY) if pad else img
    )
    piece = big[y0 + pad : y1 + pad, x0 + pad : x1 + pad]
    inside = (min(x1, w) - max(x0, 0)) * (min(y1, h) - max(y0, 0)) / float((2 * half) ** 2)
    return cv2.resize(piece, (size, size), interpolation=cv2.INTER_AREA), inside


def edge_skip(labels: list[str], edge: int) -> set[int]:
    """라벨이 바뀌는 곳 앞뒤 edge 장의 위치 (0부터)."""
    out: set[int] = set()
    for k in range(1, len(labels)):
        if labels[k] != labels[k - 1]:
            out.update(range(max(0, k - edge), min(len(labels), k + edge)))
    return out


def find_recordings(src: Path) -> list[Path]:
    return sorted((p.parent for p in src.rglob("frames.jsonl")), key=lambda d: d.name)


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--src", type=Path, default=ROOT / "data" / "raw" / "gripper_palm")
    ap.add_argument("--out", type=Path, default=ROOT / "data" / "raw" / "gripper_palm_ds")
    ap.add_argument("--val", nargs="*", help="검증에 쓸 녹화 이름 (기본: 이름 순 마지막 하나)")
    ap.add_argument("--views", choices=["pair", "top", "side"], default="pair")
    ap.add_argument("--size", type=int, default=224, help="잘라낸 한 쪽 크기 px")
    ap.add_argument("--crop-mm", type=float, default=220.0, help="자르는 정사각 한 변 (mm)")
    ap.add_argument(
        "--drop-mm", type=float, default=50.0, help="자르는 가운데를 손끝보다 이만큼 아래로"
    )
    ap.add_argument("--edge", type=int, default=2, help="라벨 경계 앞뒤로 뺄 장 수")
    ap.add_argument("--not-every", type=int, default=3, help="NOT 은 이 장수마다 1장")
    ap.add_argument(
        "--min-inside", type=float, default=0.5, help="자른 곳이 화면 안에 이 비율 미만이면 뺌"
    )
    ap.add_argument("--clean", action="store_true", help="출력 폴더를 비우고 새로 만든다")
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()

    from app.vision import table_calib

    cams_cfg = table_calib.team_only().get("cameras") or {}
    proj = {}
    for tag, name in CAM_OF_TAG.items():
        c = cams_cfg.get(name)
        if not c or c.get("H") is None:
            sys.exit(f"{name} 카메라 팀 보정이 없음 (config/camera_calibration.yaml)")
        p, f, pos = camera_from_h(c["H"], c["image_size"])
        proj[tag] = (p, f)
        print(
            f"{name}: 초점 {f:.0f}px · 카메라 위치 {np.round(pos).astype(int).tolist()} mm",
            flush=True,
        )

    recs = find_recordings(a.src)
    if not recs:
        sys.exit(f"녹화가 없음: {a.src}")
    val = set(a.val) if a.val else {recs[-1].name}
    unknown = val - {r.name for r in recs}
    if unknown:
        sys.exit(f"없는 녹화: {sorted(unknown)} (있는 것: {[r.name for r in recs]})")
    if a.clean and a.out.exists():
        shutil.rmtree(a.out)
    for sp in ("train", "val"):
        for lb in ("ready", "not"):
            (a.out / sp / lb).mkdir(parents=True, exist_ok=True)

    tags = {"pair": ["cam0", "cam1"], "top": ["cam0"], "side": ["cam1"]}[a.views]
    manifest, counts, dropped = [], {}, {"경계": 0, "SKIP": 0, "NOT 줄임": 0, "화면 밖": 0}
    for rec in recs:
        rows = [json.loads(line) for line in (rec / "frames.jsonl").open(encoding="utf-8")]
        if rows and "ready_arms" not in rows[0]:
            print(f"{rec.name}: 팔별 라벨(ready_arms) 없음 - 건너뜀", flush=True)
            continue
        split = "val" if rec.name in val else "train"
        skip = edge_skip([r["label"] for r in rows], a.edge)
        n_not = 0
        for k, r in enumerate(rows):
            if r["label"] == "SKIP":
                dropped["SKIP"] += 1
                continue
            if k in skip:
                dropped["경계"] += 1
                continue
            imgs = {}
            for fname in r["files"]:
                tag = next((t for t in CAM_OF_TAG if fname.endswith(f"_{t}.jpg")), None)
                if tag in tags:
                    imgs[tag] = cv2.imread(str(rec / fname))
            for arm in ARMS:
                tip = (r["arms"].get(arm) or {}).get("tip_mm")
                if tip is None:
                    continue
                label = "ready" if arm in r.get("ready_arms", []) else "not"
                if label == "not":
                    n_not += 1
                    if (n_not - 1) % a.not_every:
                        dropped["NOT 줄임"] += 1
                        continue
                pieces, inside = [], []
                for tag in tags:
                    img = imgs.get(tag)
                    pc, ins = (
                        (None, 0.0)
                        if img is None
                        else crop_around(img, *proj[tag], tip, a.crop_mm, a.drop_mm, a.size)
                    )
                    pieces.append(pc)
                    inside.append(ins)
                if min(inside) < a.min_inside:
                    dropped["화면 밖"] += 1
                    continue
                out = np.hstack(pieces)
                name = f"{rec.name}_{r['i']:05d}_{arm[-1]}.jpg"
                path = a.out / split / label / name
                cv2.imwrite(str(path), out, [cv2.IMWRITE_JPEG_QUALITY, 95])
                counts[(split, label)] = counts.get((split, label), 0) + 1
                manifest.append(
                    {
                        "path": str(path.relative_to(a.out)).replace("\\", "/"),
                        "rec": rec.name,
                        "i": r["i"],
                        "arm": arm,
                        "label": label,
                        "rec_label": r["label"],
                        "tip_x": tip[0],
                        "tip_y": tip[1],
                        "tip_z": tip[2],
                        "split": split,
                    }
                )
        print(f"{rec.name}: {split} · {len(rows)}장 읽음", flush=True)

    with (a.out / "manifest.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(manifest[0]) if manifest else ["path"])
        w.writeheader()
        w.writerows(manifest)

    rnd = random.Random(a.seed)  # 눈으로 확인용 미리보기: ready 12 · not 12
    tiles = []
    for lb in ("ready", "not"):
        pool = [m for m in manifest if m["label"] == lb]
        for m in rnd.sample(pool, min(12, len(pool))):
            t = cv2.imread(str(a.out / m["path"]))
            t = cv2.resize(t, (t.shape[1] // 2, t.shape[0] // 2))
            cv2.putText(
                t,
                f"{lb} {m['rec'][-6:]} {m['i']} {m['arm'][-1]}",
                (3, 14),
                0,
                0.4,
                (0, 255, 255),
                1,
            )
            tiles.append(t)
    if tiles:
        while len(tiles) % 4:
            tiles.append(np.zeros_like(tiles[0]))
        sheet = np.vstack([np.hstack(tiles[i : i + 4]) for i in range(0, len(tiles), 4)])
        cv2.imwrite(str(a.out / "preview.jpg"), sheet)

    print("\n저장:", a.out)
    print("검증 녹화:", sorted(val))
    for sp in ("train", "val"):
        print(f"  {sp}: ready {counts.get((sp, 'ready'), 0)} · not {counts.get((sp, 'not'), 0)}")
    print("  뺀 것:", dropped)


if __name__ == "__main__":
    main()
