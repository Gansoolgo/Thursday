"""손 3클래스 + 손바닥 부분 실시간 확인 도구 (hand3_v2, 위 · 측면 카메라를 한 창에).

화면에 그리는 것
  - 왼손 손바닥(파랑) · 오른손 손바닥(주황) · 손바닥 아닌 손(회색): 손 전체 윤곽
  - 손바닥 부분(초록): 손가락을 뺀 받는 자리. 중심점(+)과 깊이(mm, 참고값)
  - 손가락(옅은 노랑) = 손 전체 - 손바닥 부분 (계산)

모델: 구글 드라이브 공유 문서함 > Thursday 공유폴더 > 학습한 모델 파일 > hand_detection >
  손3클래스_학습결과_hand3_v2/hand3_v2_openvino_model/ 의 hand3_v2.xml · hand3_v2.bin 을
  models/hand3/ 에 넣는다 (.gitignore 로 커밋 안 됨).

실행 (Thursday 폴더에서, 카메라 bridge 를 먼저 켠다):
  .venv\\Scripts\\python.exe spikes\\hand3\\hand3_view.py
  옵션: --cam 0 1 (0 = 위, 1 = 측면, 기본 둘 다 나란히 · --cam 0 이면 위만) · --device GPU|NPU|CPU · --conf 0.5 · --images <폴더> (카메라 없이 사진으로)
키: q 끝내기 · s 화면 저장 (logs/hand3_view/) · d 장치 바꾸기 (GPU → NPU → CPU)

로봇은 움직이지 않는다 (카메라 읽기만).
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
import openvino as ov
from PIL import Image, ImageDraw, ImageFont

REPO = Path(__file__).resolve().parents[2]
MODEL = REPO / "models" / "hand3" / "hand3_v2.xml"
NAMES = ["left_palm", "right_palm", "hand_other", "palm_area"]
KO = {
    "left_palm": "왼손 손바닥",
    "right_palm": "오른손 손바닥",
    "hand_other": "손바닥 아님",
    "palm_area": "손바닥 부분",
}
COL = {
    "left_palm": (255, 120, 30),
    "right_palm": (0, 140, 255),
    "hand_other": (150, 150, 150),
    "palm_area": (60, 200, 60),
}  # BGR
FINGER = (120, 230, 255)
DEVICES = ["GPU", "NPU", "CPU"]
FONT = ImageFont.truetype("C:/Windows/Fonts/malgunbd.ttf", 16)
FONT_S = ImageFont.truetype("C:/Windows/Fonts/malgun.ttf", 14)


class Model:
    def __init__(self, path: Path, device: str):
        self.core = ov.Core()
        self.model = self.core.read_model(path)
        self.set_device(device)

    def set_device(self, device: str) -> None:
        self.device = device
        self.compiled = self.core.compile_model(self.model, device)

    def __call__(self, bgr: np.ndarray, conf: float):
        """→ [(이름, 점수, 원본 크기 bool 마스크)], 추론 ms. 손 윤곽과 손바닥 부분은 겹쳐도 둘 다 남긴다."""
        H, W = bgr.shape[:2]
        r = 640 / max(H, W)
        w, h = round(W * r), round(H * r)
        x0, y0 = (640 - w) // 2, (640 - h) // 2
        pad = np.full((640, 640, 3), 114, np.uint8)
        pad[y0 : y0 + h, x0 : x0 + w] = cv2.resize(bgr, (w, h), interpolation=cv2.INTER_LINEAR)
        batch = np.ascontiguousarray(pad[:, :, ::-1].transpose(2, 0, 1)[None], np.float32) / 255
        t = time.perf_counter()
        rows, proto = self.compiled(batch).values()
        ms = (time.perf_counter() - t) * 1000
        rows = rows[0].T
        nc = len(NAMES)
        cls = rows[:, 4 : 4 + nc].argmax(1)
        sc = rows[:, 4 : 4 + nc].max(1)
        boxes = np.column_stack((rows[:, :2] - rows[:, 2:4] / 2, rows[:, :2] + rows[:, 2:4] / 2))
        area = (boxes[:, 2:] - boxes[:, :2]).clip(0).prod(1)
        rem = np.flatnonzero(sc >= conf)
        rem = rem[np.argsort(-sc[rem])]
        axis = (np.arange(160) + 0.5) * 4
        out = []
        while rem.size and len(out) < 20:
            i, rest = rem[0], rem[1:]
            lo = np.maximum(boxes[i, :2], boxes[rest, :2])
            hi = np.minimum(boxes[i, 2:], boxes[rest, 2:])
            inter = (hi - lo).clip(0).prod(1)
            iou = inter / np.maximum(area[i] + area[rest] - inter, 1e-6)
            same = (cls[rest] == cls[i]) | (
                (cls[rest] < 3) & (cls[i] < 3)
            )  # 손 클래스끼리는 같은 손 하나만
            rem = rest[~same | (iou <= 0.5)]
            bl, bt, br, bb = boxes[i]
            m = (rows[i, 4 + nc :] @ proto[0].reshape(32, -1)).reshape(160, 160) > 0
            m &= ((axis >= bt) & (axis < bb))[:, None] & ((axis >= bl) & (axis < br))[None, :]
            m = cv2.resize(m.astype(np.uint8), (640, 640), interpolation=cv2.INTER_NEAREST)
            m = cv2.resize(
                m[y0 : y0 + h, x0 : x0 + w], (W, H), interpolation=cv2.INTER_NEAREST
            ).astype(bool)
            if m.any():
                out.append((NAMES[cls[i]], float(sc[i]), m))
        return out, ms


def depth_at(depth: np.ndarray | None, shape, x: int, y: int) -> int | None:
    """컬러 좌표 (x, y) 둘레 7×7 깊이 중간값(mm). 깊이 해상도가 다르면 비율로 옮긴다 (정렬 안 된 참고값)."""
    if depth is None:
        return None
    H, W = shape[:2]
    dh, dw = depth.shape
    u, v = int(x * dw / W), int(y * dh / H)
    patch = depth[max(v - 3, 0) : v + 4, max(u - 3, 0) : u + 4]
    patch = patch[patch > 0]
    return int(np.median(patch)) if patch.size else None


def draw(bgr: np.ndarray, dets, depth) -> tuple[np.ndarray, list[str]]:
    img = bgr.copy()
    hands = [d for d in dets if d[0] != "palm_area"]
    palms = [d for d in dets if d[0] == "palm_area"]
    ov_ = img.copy()
    for n, _s, m in hands:
        ov_[m] = COL[n]
    for n, _s, m in palms:  # 손가락 = 그 손바닥이 속한 손 전체 - 손바닥 부분
        owner = max(hands, key=lambda h: (h[2] & m).sum(), default=None)
        if owner is not None and (owner[2] & m).sum() > 0:
            ov_[owner[2] & ~m] = FINGER
        ov_[m] = COL[n]
    img = cv2.addWeighted(ov_, 0.45, img, 0.55, 0)
    texts, lines = [], []
    for n, s, m in dets:
        cs, _ = cv2.findContours(m.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(img, cs, -1, (255, 255, 255), 3, cv2.LINE_AA)
        cv2.drawContours(img, cs, -1, COL[n], 2, cv2.LINE_AA)
        ys, xs = np.nonzero(m)
        if n == "palm_area":
            owner = max(hands, key=lambda h: (h[2] & m).sum(), default=None)
            side = KO[owner[0]].split()[0] if owner and owner[0] != "hand_other" else "?"
            cx, cy = int(xs.mean()), int(ys.mean())
            cv2.drawMarker(img, (cx, cy), (255, 255, 255), cv2.MARKER_CROSS, 22, 5)
            cv2.drawMarker(img, (cx, cy), (0, 0, 255), cv2.MARKER_CROSS, 22, 2)
            dz = depth_at(depth, img.shape, cx, cy)
            dtxt = f" · 깊이 {dz}mm" if dz else ""
            texts.append(((cx + 14, cy - 10), f"{side} 받을 점{dtxt}", COL[n]))
            lines.append(f"{side} 손바닥 중심 ({cx}, {cy}){dtxt}  점수 {s:.2f}")
        else:
            label = f"{KO[n]} {s:.2f}"
            if n != "hand_other" and not any((m & p[2]).any() for p in palms):
                label += " (손바닥 부분 없음 · 불확실)"
            texts.append(((int(xs.min()), max(int(ys.min()) - 22, 0)), label, COL[n]))
    pil = Image.fromarray(img[:, :, ::-1])
    dr = ImageDraw.Draw(pil)
    for (x, y), t, c in texts:
        bb = dr.textbbox((x, y), t, font=FONT)
        dr.rectangle((bb[0] - 4, bb[1] - 2, bb[2] + 4, bb[3] + 2), fill=c[::-1])
        dr.text((x, y), t, font=FONT, fill=(255, 255, 255))
    return np.asarray(pil)[:, :, ::-1].copy(), lines


def hud(img: np.ndarray, rows: list[str]) -> np.ndarray:
    """화면 아래에 안내 띠를 덧붙인다 (높이 4줄 고정, 화면 위 이름표를 가리지 않게)."""
    panel = Image.new("RGB", (img.shape[1], 20 * 4 + 8), (0, 0, 0))
    dr = ImageDraw.Draw(panel)
    for i, t in enumerate(rows[:4]):
        dr.text((6, 4 + 20 * i), t, font=FONT_S, fill=(255, 255, 255))
    return np.vstack([img, np.asarray(panel)[:, :, ::-1]])


def frames_from_images(folder: Path):
    files = sorted(folder.glob("*.jpg")) + sorted(folder.glob("*.png"))
    if not files:
        sys.exit(f"사진이 없습니다: {folder}")
    i = 0
    while True:
        yield [(cv2.imread(str(files[i % len(files)])), None, files[i % len(files)].name)]
        i += 1


def frames_from_camera(index: int):
    sys.path.insert(0, str(REPO))
    try:
        from app.hw.camera import HP60CCamera
    except ImportError:
        sys.exit("Thursday 폴더에서 실행하세요 (app.hw.camera 를 찾지 못함).")
    cam = HP60CCamera(index)
    if cam.open(wait_s=2.0) != "연결됨":
        sys.exit(f"카메라 연결 실패: {cam.error}")
    try:
        while True:
            rgb, depth = cam.read()
            if rgb is None:
                time.sleep(0.01)
                continue
            yield rgb[:, :, ::-1].copy(), depth, f"cam{index}"
    finally:
        cam.close()


def frames_from_cameras(indices: list[int]):
    """→ [(bgr, depth, "camN")] 카메라마다 가장 최근 프레임 (모두 한 번씩 들어온 뒤부터)."""
    sys.path.insert(0, str(REPO))
    try:
        from app.hw.camera import HP60CCamera
    except ImportError:
        sys.exit("Thursday 폴더에서 실행하세요 (app.hw.camera 를 찾지 못함).")
    cams = []
    for i in indices:
        cam = HP60CCamera(i)
        if cam.open(wait_s=2.0) != "연결됨":
            for c in cams:
                c.close()
            sys.exit(f"카메라 {i} 연결 실패: {cam.error}")
        cams.append(cam)
    last: list = [None] * len(cams)
    try:
        while True:
            fresh = False
            for k, (i, cam) in enumerate(zip(indices, cams, strict=True)):
                rgb, depth = cam.read()
                if rgb is not None:
                    last[k] = (rgb[:, :, ::-1].copy(), depth, f"cam{i}")
                    fresh = True
            if not fresh or any(x is None for x in last):
                time.sleep(0.01)
                continue
            yield list(last)
    finally:
        for c in cams:
            c.close()


def side_by_side(views: list[np.ndarray]) -> np.ndarray:
    """화면 여러 개를 같은 높이로 맞춰 가로로 붙인다."""
    h = min(v.shape[0] for v in views)
    views = [
        v if v.shape[0] == h else cv2.resize(v, (round(v.shape[1] * h / v.shape[0]), h))
        for v in views
    ]
    out = [views[0]]
    for v in views[1:]:
        out += [np.full((h, 6, 3), 40, np.uint8), v]
    return np.hstack(out)


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "--cam", type=int, nargs="+", default=[0, 1], help="bridge 카메라 번호들 (0 = 위, 1 = 측면)"
    )
    ap.add_argument("--device", default="GPU", choices=DEVICES)
    ap.add_argument("--conf", type=float, default=0.5)
    ap.add_argument("--model", type=Path, default=MODEL)
    ap.add_argument(
        "--images", type=Path, help="카메라 대신 사진 폴더로 보기 (아무 키나 = 다음 사진)"
    )
    ap.add_argument(
        "--save-all", type=Path, help="사진 모드에서 결과를 모두 이 폴더에 저장하고 끝냄 (창 없음)"
    )
    a = ap.parse_args()

    if not a.model.exists():
        sys.exit(
            f"모델이 없습니다: {a.model}\n드라이브 hand_detection 폴더의 hand3_v2.xml · .bin 을 models/hand3/ 에 넣으세요."
        )
    model = Model(a.model, a.device)
    src = frames_from_images(a.images) if a.images else frames_from_cameras(a.cam)
    snap_dir = Path.cwd() / "logs" / "hand3_view"
    win = "hand3 palm view (q quit / s save / d device)"  # OpenCV 창 제목은 한글이 깨짐 (Windows)
    fps, last, n_img = 0.0, time.perf_counter(), 0
    for frames in src:
        now = time.perf_counter()
        fps = 0.9 * fps + 0.1 / max(now - last, 1e-6)
        last = now
        views, dets = [], []
        for bgr, depth, tag in frames:  # 카메라마다 추론 · 그리기 → 가로로 붙임
            d, ms = model(bgr, a.conf)
            v, lines = draw(bgr, d, depth)
            rows = [f"{tag} · {model.device} 추론 {ms:.1f}ms · {fps:.1f} FPS"] + (
                lines or ["손바닥이 위인 손 없음"]
            )
            views.append(hud(v, rows))
            dets += d
        img = side_by_side(views)
        if a.save_all:
            a.save_all.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(a.save_all / tag), img)
            print(tag, f"{ms:.1f}ms", [f"{n}:{s:.2f}" for n, s, _ in dets], flush=True)
            n_img += 1
            if n_img >= len(list(a.images.glob("*.jpg"))):
                break
            continue
        cv2.imshow(win, img)
        k = cv2.waitKey(0 if a.images else 1) & 0xFF
        if k == ord("q") or cv2.getWindowProperty(win, cv2.WND_PROP_VISIBLE) < 1:
            break
        if k == ord("s"):
            snap_dir.mkdir(parents=True, exist_ok=True)
            p = snap_dir / f"{datetime.now():%Y%m%d_%H%M%S}.jpg"
            cv2.imwrite(str(p), img)
            print("저장:", p, flush=True)
        if k == ord("d"):
            nxt = DEVICES[(DEVICES.index(model.device) + 1) % len(DEVICES)]
            try:
                model.set_device(nxt)
            except Exception as e:  # noqa: BLE001 - 장치가 없으면 그대로 둔다
                print("장치 바꾸기 실패:", nxt, e, flush=True)
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
