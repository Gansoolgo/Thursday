"""공통: 경로 · 클래스 · 영상 목록(clips.yaml) · 라벨 파일 · manifest. OpenCV 없이 돈다 (테스트용)."""

from __future__ import annotations

import csv
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
VIDEOS = ROOT / "logs" / "detect" / "videos"
DATASET = ROOT / "logs" / "detect" / "dataset" / "soma_seg_v1"
MODELS = ROOT / "logs" / "detect" / "models"
CLIPS_YAML = Path(__file__).with_name("clips.yaml")

# 번호 고정 (YOLO 클래스 번호 = 순서)
NAMES = ["soma_v", "soma_l", "soma_t", "soma_z", "soma_a", "soma_b", "soma_p"]
CAMS = ["top", "side", "left", "right"]


def load_clips(path: Path = CLIPS_YAML) -> dict:
    """clips.yaml → {'empty_mat', 'single': {cls: [{clip, wrist}]}, 'mixed': [{clip, swap_top_side}], 'exclude': [...]}."""
    d = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    single = {}
    for cls, items in (d.get("single") or {}).items():
        if cls not in NAMES:
            raise ValueError(f"모르는 클래스: {cls}")
        single[cls] = [{"clip": str(i["clip"]), "wrist": bool(i.get("wrist", True))} for i in items]
    mixed = [
        {"clip": str(i["clip"]), "swap_top_side": bool(i.get("swap_top_side", False))}
        for i in d.get("mixed") or []
    ]
    exclude = [
        {
            "clip": str(e["clip"]),
            "cam": e["cam"],
            "frames": (int(e["frames"][0]), int(e["frames"][1])),
            "why": e.get("why", ""),
        }
        for e in d.get("exclude") or []
    ]
    return {
        "empty_mat": str(d.get("empty_mat", "")),
        "single": single,
        "mixed": mixed,
        "exclude": exclude,
    }


def file_cam(clip_cfg: dict, cam: str) -> str:
    """자리 이름 → 실제 영상 파일의 자리. 위·측면이 바뀐 채 녹화된 영상이면 맞바꿈."""
    if clip_cfg.get("swap_top_side") and cam in ("top", "side"):
        return "side" if cam == "top" else "top"
    return cam


def is_excluded(exclude: list[dict], clip: str, cam: str, frame: int) -> bool:
    return any(
        e["clip"] == clip and e["cam"] == cam and e["frames"][0] <= frame <= e["frames"][1]
        for e in exclude
    )


def split_for(frame: int, n_frames: int, clip_index: int) -> str:
    """검증 나누기: 긴 영상(40프레임 이상)은 뒤쪽 20%, 짧은 영상은 5개 중 1개(순번 4, 9, …)를 통째로."""
    if n_frames < 40:
        return "val" if clip_index % 5 == 4 else "train"
    return "val" if frame >= 0.8 * n_frames else "train"


def thin(cands: list, gap: int) -> list:
    """프레임 번호(cands[i][0])가 gap 이상 떨어진 것만 남김 (비슷한 장면이 쌓이지 않게)."""
    keep, last = [], -(10**9)
    for c in cands:
        if c[0] - last >= gap:
            keep.append(c)
            last = c[0]
    return keep


# ---------------- 라벨 파일 (YOLO 분할: "클래스 x1 y1 x2 y2 …", 0~1) ----------------
def label_line(cls_id: int, poly_xy: list[tuple[float, float]], w: int, h: int) -> str:
    return f"{cls_id} " + " ".join(f"{x / w:.5f} {y / h:.5f}" for x, y in poly_xy)


def parse_label_line(line: str, w: int, h: int) -> tuple[int, list[tuple[float, float]]] | None:
    v = line.split()
    if len(v) < 7:
        return None
    xy = [float(t) for t in v[1:]]
    return int(v[0]), [(xy[k] * w, xy[k + 1] * h) for k in range(0, len(xy) - 1, 2)]


def polygon_area(pts: list[tuple[float, float]]) -> float:
    return 0.5 * abs(
        sum(pts[k][0] * pts[k - 1][1] - pts[k - 1][0] * pts[k][1] for k in range(len(pts)))
    )


def coco_annotation(
    ann_id: int, image_id: int, cls_id: int, pts: list[tuple[float, float]]
) -> dict:
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return {
        "id": ann_id,
        "image_id": image_id,
        "category_id": cls_id + 1,  # COCO 는 1부터
        "segmentation": [[c for p in pts for c in p]],
        "bbox": [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)],
        "area": polygon_area(pts),
        "iscrowd": 0,
    }


# ---------------- manifest.csv ----------------
def read_manifest(path: Path) -> list[dict]:
    if not Path(path).exists():
        return []
    with open(path, encoding="utf-8") as fp:
        return list(csv.DictReader(fp))


def write_manifest(path: Path, rows: list[dict]) -> None:
    fields = list(dict.fromkeys(k for r in rows for k in r)) or ["image"]
    with open(path, "w", newline="", encoding="utf-8") as fp:
        wr = csv.DictWriter(fp, fieldnames=fields, restval="")
        wr.writeheader()
        wr.writerows(rows)


def label_path(image_path: Path) -> Path:
    p = Path(image_path)
    return p.parent.parent.parent / "labels" / p.parent.name / (p.stem + ".txt")
