"""카메라 크게 보기 — 4대 한 창 + 사진 촬영 · 녹화 버튼 (시안: Issue 쓰기 전에 먼저 만들어 본 것).

왜: 한방 웹 화면은 그림을 브라우저로 1초에 5번만 보내서 늦어 보인다.
    이 창은 OpenCV 창에 바로 그려서 약 30번/초 (so101-lab tools/cam4_view.py 와 같은 방식).

쓰는 법: 한방 아래 "보기 → 카메라" 의 [📺 카메라 크게 보기] 버튼
    → 한방이 잡고 있던 카메라를 놓고, 이 창을 '따로 실행' (app/ui/cam_view.py).
    창 아래 버튼 (마우스로 누름):
      [사진 촬영]  연결된 카메라마다 원래 크기 PNG 한 장씩 (깊이 카메라는 깊이 그림도)
      [● 녹화 시작]   4칸 화면을 mp4 하나로 녹화. 다시 누르면 [■ 녹화 끝] → 저장
      [닫기]          창 닫기 (녹화 중이면 저장하고 닫음). 창의 X · q · ESC 도 같음
저장: 한방 촬영과 같은 곳 logs/hanbang/photos/<작업>/<저장 폴더>/ (레포에 안 올라감)
      → 한방에 적은 구글 드라이브 폴더가 있으면 그쪽으로도 복사 (photo_store 그대로 씀).
      한방 '저장 폴더 이름' 칸이 비었으면 카메라창_<날짜> 폴더에 저장.

고칠 숫자: TILE_W · TILE_H (한 칸 크기), REC_FPS (녹화 초당 장수), BAR_H (아래 버튼 줄 높이).
"""

from __future__ import annotations

import io
import math
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from app.hw import camera as cm
from app.ui import photo_store as ps

WIN = "Thursday camera"  # 창 제목 (OpenCV 창 제목은 한글이 깨져서 영어)
TILE_W, TILE_H = 480, 360  # 한 칸 크기 → 4대면 창 960 x 720 + 버튼 줄
BAR_H = 64  # 아래 버튼 줄 높이
REC_FPS = 15.0  # 녹화 영상 초당 장수 (HP60C 는 약 12번/초라 더 올려도 같은 그림이 반복됨)
MSG_S = 3.0  # 저장 알림을 띄워 두는 시간 (초)
FONT_PATH = Path(r"C:\Windows\Fonts\malgun.ttf")  # 한글 글씨 (없으면 영어 글꼴)
FOLDER_RE = re.compile(r"^[0-9A-Za-z가-힣_\-]{1,40}$")

BG = (32, 32, 32)  # BGR
BTN = {"photo": (70, 110, 40), "rec": (40, 40, 170), "stop": (30, 30, 30), "close": (80, 80, 80)}


# ---------------- 계산만 하는 부분 (테스트에서 창 없이 확인) ----------------
def grid_shape(n: int) -> tuple[int, int]:
    """카메라 n 대 → (줄, 칸). 2대씩 한 줄."""
    n = max(1, n)
    cols = 1 if n == 1 else 2
    return math.ceil(n / cols), cols


def buttons(width: int, recording: bool) -> list[tuple[str, str, tuple[int, int, int, int]]]:
    """버튼 줄의 버튼들: (이름, 글자, (x0, y0, x1, y1)) — 좌표는 버튼 줄 안 기준."""
    pad, gap, h = 10, 10, BAR_H - 20
    w_main = min(220, (width - pad * 2 - gap * 2 - 100) // 2)
    x = pad
    out = [("photo", "사진 촬영", (x, pad, x + w_main, pad + h))]
    x += w_main + gap
    out.append(("rec", "■ 녹화 끝" if recording else "● 녹화 시작", (x, pad, x + w_main, pad + h)))
    out.append(("close", "닫기", (width - pad - 100, pad, width - pad, pad + h)))
    return out


def hit(btns, x: int, y: int) -> str | None:
    """버튼 줄 안 좌표 (x, y) 가 어느 버튼 위인지. 없으면 None."""
    for name, _label, (x0, y0, x1, y1) in btns:
        if x0 <= x <= x1 and y0 <= y <= y1:
            return name
    return None


def frames_due(t0: float, now: float, fps: float = REC_FPS) -> int:
    """녹화 시작 t0 부터 now 까지 영상에 들어 있어야 할 장수 → 영상 길이 = 실제 시간."""
    return int((now - t0) * fps) + 1


def target_folder(folder: str, today: date | None = None) -> str:
    """한방 '저장 폴더 이름' 이 맞으면 그대로, 비었거나 틀리면 카메라창_<날짜>."""
    folder = (folder or "").strip()
    if FOLDER_RE.match(folder):
        return folder
    return f"카메라창_{(today or date.today()).strftime('%Y%m%d')}"


def fit(img: np.ndarray, w: int, h: int) -> np.ndarray:
    """비율 유지하며 w x h 칸 안에 넣고 남는 곳은 검게 (BGR · RGB 상관없음)."""
    ih, iw = img.shape[:2]
    s = min(w / iw, h / ih)
    nw, nh = max(1, int(iw * s)), max(1, int(ih * s))
    small = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)
    out = np.zeros((h, w, 3), np.uint8)
    y, x = (h - nh) // 2, (w - nw) // 2
    out[y : y + nh, x : x + nw] = small
    return out


def compose(tiles: list[np.ndarray | None]) -> np.ndarray:
    """칸 그림(BGR, TILE 크기 또는 None) → 한 장. None 칸은 회색."""
    rows, cols = grid_shape(len(tiles))
    canvas = np.full((rows * TILE_H, cols * TILE_W, 3), 45, np.uint8)
    for i, t in enumerate(tiles):
        if t is None:
            continue
        r, c = divmod(i, cols)
        canvas[r * TILE_H : (r + 1) * TILE_H, c * TILE_W : (c + 1) * TILE_W] = t
    return canvas


# ---------------- 저장 대상 (한방 화면이 계속 알려 줌) ----------------
@dataclass
class Target:
    root: Path  # logs/hanbang/photos
    task: str = "block_a"
    folder: str = ""
    drive: str = ""

    @property
    def base(self) -> Path:
        return self.root / self.task / target_folder(self.folder)


def _png(rgb: np.ndarray) -> bytes:
    b = io.BytesIO()
    Image.fromarray(rgb).save(b, format="PNG")
    return b.getvalue()


def _video_path(base: Path) -> Path:
    base.mkdir(parents=True, exist_ok=True)
    n = len(list(base.glob("video_*.mp4"))) + 1
    return base / f"video_{n:03d}.mp4"


# ---------------- 창 (스레드) ----------------
class CamWindow(threading.Thread):
    """OpenCV 창 하나. 화면 그리기 · 버튼 · 녹화를 모두 이 스레드에서 (OpenCV 창 규칙)."""

    def __init__(self, reg, slots: dict[str, str], target: Target):
        super().__init__(daemon=True, name="cam-window")
        self.reg = reg  # devices.Registry (카메라 일꾼들)
        self.slots = dict(slots)  # 자리 → 표시 이름
        self.target = target
        self._lock = threading.Lock()
        self._run = True
        self._click: tuple[int, int] | None = None
        self.writer = None
        self.rec_path: Path | None = None
        self.rec_t0 = 0.0
        self.rec_n = 0
        self.msg, self.msg_t = "", 0.0
        self.fps = 0.0
        self.cam_fps: dict[str, dict] = {}  # 카메라마다 새 그림 수 (칸 이름 옆에 표시)
        try:
            self.font = ImageFont.truetype(str(FONT_PATH), 18)
            self.font_big = ImageFont.truetype(str(FONT_PATH), 20)
        except OSError:
            self.font = self.font_big = ImageFont.load_default()

    # 한방 화면(다른 스레드)에서 부르는 것
    def set_target(self, target: Target, slots: dict[str, str]) -> None:
        with self._lock:
            self.target, self.slots = target, dict(slots)

    def close(self) -> None:
        self._run = False

    @property
    def recording(self) -> bool:
        return self.writer is not None

    # 카메라 그림
    def _frames(self) -> list[tuple[str, str, np.ndarray | None, np.ndarray | None]]:
        with self._lock:
            slots = list(self.slots.items())
        out = []
        for slot, name in slots:
            c = self.reg.cams.get(slot)
            w = self.reg.cam_workers.get(slot)
            if c is None or getattr(c, "status", "") != "연결됨" or w is None:
                out.append((slot, name, None, None))
                continue
            rgb, depth = w.latest()
            self._count_fps(slot, rgb if rgb is not None else depth)
            out.append((slot, name, rgb, depth))
        return out

    def _count_fps(self, slot: str, img) -> None:
        """카메라마다 '새 그림' 이 초당 몇 번 오는지 (같은 그림 반복은 안 셈 → 멈추면 0)."""
        st = self.cam_fps.setdefault(slot, {"n": 0, "t0": time.time(), "fps": 0.0, "last": None})
        if img is not None:
            sample = img[::40, ::40]
            if st["last"] is None or not np.array_equal(sample, st["last"]):
                st["n"] += 1
                st["last"] = sample.copy()
        dt = time.time() - st["t0"]
        if dt >= 1.0:
            st["fps"], st["n"], st["t0"] = st["n"] / dt, 0, time.time()

    def _tiles(self, frames) -> list[np.ndarray | None]:
        tiles = []
        for _slot, _name, rgb, depth in frames:
            if rgb is not None:
                tiles.append(fit(rgb[:, :, ::-1], TILE_W, TILE_H))
            elif depth is not None:
                tiles.append(fit(cm.depth_to_rgb(depth)[:, :, ::-1], TILE_W, TILE_H))
            else:
                tiles.append(None)
        return tiles

    # 글씨 (OpenCV 는 한글을 못 써서 PIL 로)
    def _labels(self, grid: np.ndarray, frames, stamp: bool) -> np.ndarray:
        _rows, cols = grid_shape(len(frames))
        img = Image.fromarray(grid[:, :, ::-1])
        d = ImageDraw.Draw(img)
        for i, (slot, name, rgb, depth) in enumerate(frames):
            r, c = divmod(i, cols)
            x, y = c * TILE_W + 8, r * TILE_H + 6
            label = name
            if rgb is not None or depth is not None:
                label += f"   {self.cam_fps.get(slot, {}).get('fps', 0.0):4.1f} fps"
            tw = d.textlength(label, font=self.font)
            d.rectangle([x - 4, y - 2, x + tw + 6, y + 24], fill=(0, 0, 0))
            d.text((x, y), label, font=self.font, fill=(255, 255, 0))
            if rgb is None and depth is None:
                d.text(
                    (c * TILE_W + TILE_W // 2 - 70, r * TILE_H + TILE_H // 2 - 10),
                    "연결 안 됨",
                    font=self.font,
                    fill=(200, 200, 200),
                )
        if stamp:  # 녹화 영상 안에 시각을 찍어 둠 (나중에 관절 기록과 맞춰 보기)
            t = time.strftime("%Y-%m-%d %H:%M:%S")
            d.text((grid.shape[1] - 200, grid.shape[0] - 26), t, font=self.font, fill=(255, 255, 0))
        return np.asarray(img)[:, :, ::-1].copy()

    def _bar(self, width: int) -> np.ndarray:
        bar = Image.new("RGB", (width, BAR_H), BG[::-1])
        d = ImageDraw.Draw(bar)
        for name, label, (x0, y0, x1, y1) in buttons(width, self.recording):
            key = "stop" if (name == "rec" and self.recording) else name
            d.rounded_rectangle([x0, y0, x1, y1], 8, fill=BTN[key][::-1], outline=(200, 200, 200))
            tw = d.textlength(label, font=self.font_big)
            d.text(
                (x0 + (x1 - x0 - tw) / 2, y0 + 9), label, font=self.font_big, fill=(255, 255, 255)
            )
        x = buttons(width, self.recording)[1][2][2] + 20
        if self.recording:
            s = int(time.time() - self.rec_t0)
            d.ellipse([x, 22, x + 16, 38], fill=(230, 30, 30))
            d.text(
                (x + 24, 18),
                f"REC {s // 60:02d}:{s % 60:02d}",
                font=self.font_big,
                fill=(255, 90, 90),
            )
        elif self.msg and time.time() - self.msg_t < MSG_S:
            d.text((x, 20), self.msg, font=self.font, fill=(150, 230, 150))
        else:
            d.text((x, 20), f"화면 {self.fps:.0f}번/초", font=self.font, fill=(160, 160, 160))
        return np.asarray(bar)[:, :, ::-1].copy()

    def _say(self, msg: str) -> None:
        self.msg, self.msg_t = msg, time.time()

    # 버튼이 하는 일
    def _photo(self, frames) -> None:
        with self._lock:
            tg = self.target
        shots = []
        for slot, _name, rgb, depth in frames:
            if rgb is not None:
                shots.append((slot, _png(rgb)))
            if depth is not None:
                shots.append((f"{slot}D", _png(cm.depth_to_rgb(depth))))
        if not shots:
            self._say("연결된 카메라가 없어요")
            return
        res = ps.save_shots(tg.base, shots, tg.drive, tg.task, target_folder(tg.folder))
        msg = f"사진 {len(res['local'])}장 저장 → {tg.base.name}"
        if res["copied"]:
            msg += f" · 드라이브 {res['copied']}장"
        if res["error"]:
            msg += " · 드라이브 복사 안 됨"
        self._say(msg)

    def _rec_start(self, size: tuple[int, int]) -> None:
        with self._lock:
            tg = self.target
        path = _video_path(tg.base)
        wr = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), REC_FPS, size)
        if not wr.isOpened():
            self._say("녹화 파일을 만들지 못했어요")
            return
        self.writer, self.rec_path, self.rec_t0, self.rec_n = wr, path, time.time(), 0

    def _rec_stop(self) -> None:
        if self.writer is None:
            return
        self.writer.release()
        self.writer = None
        with self._lock:
            tg = self.target
        secs = time.time() - self.rec_t0
        n, err = ps.copy_files([self.rec_path], tg.drive, tg.task, target_folder(tg.folder))
        msg = f"녹화 {secs:.0f}초 저장 → {self.rec_path.parent.name}/{self.rec_path.name}"
        if n:
            msg += " · 드라이브 복사"
        elif err and tg.drive:
            msg += " · 드라이브 복사 안 됨"
        self._say(msg)

    def _on_mouse(self, event, x, y, _flags, _param) -> None:
        if event == cv2.EVENT_LBUTTONDOWN:
            self._click = (x, y)

    def run(self) -> None:
        cv2.namedWindow(WIN, cv2.WINDOW_AUTOSIZE)
        cv2.setMouseCallback(WIN, self._on_mouse)
        last = time.perf_counter()
        try:
            while self._run:
                frames = self._frames()
                grid = compose(self._tiles(frames))
                h, w = grid.shape[:2]
                if self.recording:
                    shot = self._labels(grid, frames, stamp=True)
                    due = frames_due(self.rec_t0, time.time())
                    for _ in range(min(5, due - self.rec_n)):  # 밀려도 한 번에 5장까지만 채움
                        self.writer.write(shot)
                        self.rec_n += 1
                view = self._labels(grid, frames, stamp=False)
                canvas = np.vstack([view, self._bar(w)])
                cv2.imshow(WIN, canvas)
                k = cv2.waitKey(15) & 0xFF
                now = time.perf_counter()
                self.fps = 0.9 * self.fps + 0.1 / max(1e-3, now - last)
                last = now
                if k in (27, ord("q")):
                    break
                if cv2.getWindowProperty(WIN, cv2.WND_PROP_VISIBLE) < 1:  # 창의 X
                    break
                if self._click is not None:
                    cx, cy = self._click
                    self._click = None
                    name = hit(buttons(w, self.recording), cx, cy - h) if cy >= h else None
                    if name == "photo":
                        self._photo(frames)
                    elif name == "rec":
                        if self.recording:
                            self._rec_stop()
                        else:
                            self._rec_start((w, h))
                    elif name == "close":
                        break
        finally:
            self._rec_stop()  # 녹화 중에 닫아도 파일은 저장
            self._run = False
            try:
                cv2.destroyWindow(WIN)
                cv2.waitKey(1)
            except cv2.error:
                pass


# ---------------- 한방에서 부르는 것: 창을 '따로 실행' (app/ui/cam_view.py) ----------------
ROOT = Path(__file__).resolve().parents[2]
_proc: subprocess.Popen | None = None


def is_open() -> bool:
    return _proc is not None and _proc.poll() is None


def launch_args(target: Target) -> list[str]:
    """따로 실행할 명령 (테스트용으로 분리)."""
    return [
        sys.executable,
        "-m",
        "app.ui.cam_view",
        "--task",
        target.task,
        "--folder",
        target.folder,
        "--drive",
        target.drive,
    ]


def launch(target: Target) -> bool:
    """카메라 창 띄우기. 이미 떠 있으면 False. 카메라는 부르는 쪽(한방)이 먼저 놓아야 함."""
    global _proc
    if is_open():
        return False
    env = dict(os.environ, PYTHONUTF8="1")
    _proc = subprocess.Popen(launch_args(target), cwd=ROOT, env=env)
    return True


def close() -> None:
    """한방에서 창 끄기 (녹화 중이면 영상이 덜 저장될 수 있어 창의 [닫기] 를 권함)."""
    if is_open():
        _proc.terminate()
