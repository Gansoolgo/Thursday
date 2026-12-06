"""녹화 · 사진에 인식 결과 그림을 넣어 내보낸다 (작업 2.10, PRD F14).

화면(브라우저)이 보여 주는 겹쳐 그리기와 같은 도형(`app.vision.overlay` 의 도형 목록)을
OpenCV 로 원본 프레임에 다시 그린다. 원본 파일은 읽기만 하고 바꾸지 않는다.

- 그림을 넣는 것은 위 카메라(`top`)뿐이다.
  칸 · 구역 보정이 위 카메라 것이고, 손 위치도 위 카메라 픽셀이다.
- 프레임마다 녹화 때 남긴 frames.jsonl 의 그 줄(손 위치 · World State)로 도형을 다시 만든다.
  줄이 없으면 그 프레임은 그림 없이 그대로 쓴다. 그림이 든 영상의 프레임 수는 원본과 같다.
- OpenCV 는 한글을 그리지 못해서 글 도형(`note`)은 그리지 않는다. 칸 이름(S1 ...)은 영문이라 그린다.
- 로봇 · 카메라 장치에는 접근하지 않는다. cv2 는 쓸 때 처음 불러온다.
"""

from __future__ import annotations

import json
import zipfile
from collections.abc import Iterable
from pathlib import Path

import numpy as np

# 색 (BGR). 화면(style.css)의 --accent · --busy · --stop · --muted 와 같은 색.
ACCENT = (248, 189, 56)
BUSY = (60, 146, 251)
STOP = (68, 68, 239)
MUTED = (184, 163, 148)
TEXT = (245, 237, 230)
ORIGINAL_FILES = ("top.mp4", "left.mp4", "right.mp4", "frames.jsonl", "meta.json")


def _cv2():
    import cv2

    return cv2


# ---------------- 도형 그리기 ----------------
def _pts(points, w: int, h: int) -> np.ndarray:
    return np.array([[round(p[0] * w), round(p[1] * h)] for p in points], np.int32)


def _dashed(img, pts: np.ndarray, color, thickness: int, dash: int = 8, gap: int = 6) -> None:
    """점선 다각형 (OpenCV 에는 점선이 없어 짧은 선으로 이어 그린다)."""
    cv2 = _cv2()
    n = len(pts)
    for i in range(n):
        a, b = pts[i].astype(float), pts[(i + 1) % n].astype(float)
        length = float(np.hypot(*(b - a)))
        if length < 1:
            continue
        d = (b - a) / length
        pos = 0.0
        while pos < length:
            end = min(pos + dash, length)
            cv2.line(
                img,
                tuple(np.round(a + d * pos).astype(int)),
                tuple(np.round(a + d * end).astype(int)),
                color,
                thickness,
                cv2.LINE_AA,
            )
            pos += dash + gap


def _fill(img, pts: np.ndarray, color, alpha: float) -> None:
    cv2 = _cv2()
    layer = img.copy()
    cv2.fillPoly(layer, [pts], color)
    cv2.addWeighted(layer, alpha, img, 1 - alpha, 0, dst=img)


def draw_shapes(bgr: np.ndarray, shapes: Iterable[dict]) -> np.ndarray:
    """도형 목록을 BGR 그림(uint8)에 그대로 그린다 (제자리에서 고치고 같은 것을 돌려준다).

    알 수 없는 종류 · 모양이 깨진 도형은 건너뛴다 (그림 하나 때문에 내보내기가 멈추지 않게).
    """
    cv2 = _cv2()
    h, w = bgr.shape[:2]
    line = max(1, round(w / 640))
    for s in shapes or []:
        try:
            kind = s.get("kind")
            if kind == "zone":
                _dashed(bgr, _pts(s["points"], w, h), ACCENT, 2 * line)
            elif kind == "slot":
                pts = _pts(s["points"], w, h)
                st = s.get("state")
                color = ACCENT if st == "target" else BUSY if st == "unsure" else MUTED
                if st in ("full", "target"):
                    _fill(bgr, pts, ACCENT if st == "target" else BUSY, 0.35)
                if st in ("unknown", "unsure"):
                    _dashed(bgr, pts, color, line, dash=4, gap=4)
                else:
                    cv2.polylines(
                        bgr, [pts], True, color, (3 if st == "target" else 1) * line, cv2.LINE_AA
                    )
                x, y = pts[0]
                cv2.putText(
                    bgr,
                    str(s.get("label") or s.get("id") or ""),
                    (int(x) + 3, int(y) + 14 * line),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.45 * line,
                    TEXT,
                    line,
                    cv2.LINE_AA,
                )
            elif kind == "hand":
                cx, cy = round(s["center"][0] * w), round(s["center"][1] * h)
                r = max(2, round(s["radius"] * w))
                st = s.get("state")
                color = STOP if st == "stop" else ACCENT if st == "safe" else BUSY
                if st == "stop":
                    layer = bgr.copy()
                    cv2.circle(layer, (cx, cy), r, STOP, -1, cv2.LINE_AA)
                    cv2.addWeighted(layer, 0.25, bgr, 0.75, 0, dst=bgr)
                if st == "unknown":
                    _dashed(bgr, _circle_pts(cx, cy, r), color, 3 * line, dash=4, gap=4)
                else:
                    cv2.circle(bgr, (cx, cy), r, color, 3 * line, cv2.LINE_AA)
            # kind == "note": 한글이라 그리지 않는다
        except (KeyError, TypeError, ValueError, IndexError, AttributeError):
            continue
    return bgr


def _circle_pts(cx: int, cy: int, r: int, n: int = 24) -> np.ndarray:
    a = np.linspace(0, 2 * np.pi, n, endpoint=False)
    return np.stack([cx + r * np.cos(a), cy + r * np.sin(a)], axis=1).astype(np.int32)


# ---------------- 녹화 줄 → 도형 ----------------
def shapes_for_line(builder, line: dict | None, targets: Iterable[str] = ()) -> list[dict]:
    """frames.jsonl 한 줄(손 위치 · World State)에서 그때의 도형을 다시 만든다."""
    if line is None:
        return []
    return builder.shapes(hands=line.get("hands") or [], world=line.get("world"), targets=targets)


def read_lines(jsonl_path: Path, camera: str = "top") -> dict[int, dict]:
    """frames.jsonl → {그 카메라의 프레임 번호: 줄}. 깨진 줄은 건너뛴다."""
    out: dict[int, dict] = {}
    for raw in Path(jsonl_path).read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(raw)
            n = row["frames"].get(camera)
        except (ValueError, KeyError, AttributeError):
            continue
        if isinstance(n, int):
            out[n] = row
    return out


# ---------------- 영상 · 사진 ----------------
def render_video(
    video_path: Path,
    jsonl_path: Path,
    builder,
    out_path: Path,
    *,
    camera: str = "top",
    fps: float | None = None,
) -> int:
    """원본 MP4 에 그림을 넣어 out_path 에 새로 쓴다. 쓴 프레임 수를 돌려준다 (원본과 같다).

    원본 MP4 · JSON 은 읽기만 한다. out_path 가 원본과 같으면 ValueError.
    """
    cv2 = _cv2()
    video_path, out_path = Path(video_path), Path(out_path)
    if out_path.resolve() == video_path.resolve():
        raise ValueError("원본 파일에는 쓰지 않아요")
    lines = read_lines(jsonl_path, camera)
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise OSError(f"{video_path.name} 을 열 수 없어요")
    try:
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        rate = fps or cap.get(cv2.CAP_PROP_FPS) or 15.0
        out_path.parent.mkdir(parents=True, exist_ok=True)
        vw = cv2.VideoWriter(str(out_path), cv2.VideoWriter_fourcc(*"mp4v"), rate, (w, h))
        if not vw.isOpened():
            raise OSError(f"{out_path.name} 을 만들 수 없어요")
        n = 0
        try:
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                draw_shapes(frame, shapes_for_line(builder, lines.get(n)))
                vw.write(frame)
                n += 1
        finally:
            vw.release()
    finally:
        cap.release()
    return n


def render_photo(png_path: Path, json_path: Path, builder, out_path: Path) -> None:
    """사진 원본 PNG 에 그림을 넣어 out_path 에 새로 쓴다 (원본은 그대로)."""
    cv2 = _cv2()
    png_path, out_path = Path(png_path), Path(out_path)
    if out_path.resolve() == png_path.resolve():
        raise ValueError("원본 파일에는 쓰지 않아요")
    img = cv2.imdecode(np.frombuffer(png_path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise OSError(f"{png_path.name} 을 읽을 수 없어요")
    rec = json.loads(Path(json_path).read_text(encoding="utf-8"))
    draw_shapes(img, shapes_for_line(builder, rec))
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise OSError("PNG 로 만들지 못했어요")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(buf.tobytes())


def pack_original(rec_dir: Path, out_zip: Path) -> list[str]:
    """녹화 폴더의 원본(카메라별 MP4 · frames.jsonl · meta.json)을 zip 으로 묶는다. 묶은 이름 목록.

    학습용이라 그림이 없는 원본 그대로다. MP4 는 이미 압축돼 있어 다시 압축하지 않는다.
    """
    rec_dir, out_zip = Path(rec_dir), Path(out_zip)
    names = [n for n in ORIGINAL_FILES if (rec_dir / n).is_file()]
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_STORED) as z:
        for n in names:
            z.write(rec_dir / n, arcname=f"{rec_dir.name}/{n}")
    return names
