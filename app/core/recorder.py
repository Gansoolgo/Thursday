"""한방 v2 작업 녹화 · 사진 (작업 2.9, PRD F14).

장치 모음이 들고 있는 카메라 마지막 화면을 정해진 박자(fps)로 읽어 카메라마다 MP4 로 쓰고,
같은 박자에 frames.jsonl 한 줄(그 순간의 World State · 손 위치)을 남긴다.

- 녹화하는 카메라는 코드에 고정한 `CAMERAS` = 위 · 손목 2대뿐이다.
  측면 카메라와 노트북 손짓 카메라는 얼굴이 찍힐 수 있어 설정으로도 넣을 수 없다.
  음성은 녹음하지 않는다.
- 카메라 일꾼을 기다리게 하지 않는다 (`hub.frame()` 은 마지막 화면만 돌려준다).
- 그림을 겹쳐 그리지 않은 원본만 저장한다.
  그림은 내려받을 때 render.py (작업 2.10)가 JSON 으로 다시 그린다.
- 폴더: <root>/<YYYYMMDD-HHMMSS>/ 안에 top.mp4 · left.mp4 · right.mp4 · frames.jsonl · meta.json.
- 최대 길이를 넘으면 저절로 끝난다.
  남은 디스크가 하한보다 적으면 시작하지 않고, 도는 중에도 끝낸다.
- 로봇을 움직이지 않는다. 장치 모음에서 cam · frame · frame_time 만 읽는다.
- cv2 는 파일을 쓸 때 처음 불러온다 (`import app.core.recorder` 는 가볍다).
"""

from __future__ import annotations

import json
import shutil
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[2]
RECORDINGS_DIR = ROOT / "logs" / "hanbang2" / "recordings"
PHOTOS_DIR = ROOT / "logs" / "hanbang2" / "photos"
EXPORTS_DIR = ROOT / "logs" / "hanbang2" / "exports"  # 내려받을 때 만든 그림 넣은 영상 · zip

# 녹화할 카메라. 설정으로 늘릴 수 없다 (측면 · 손짓 카메라는 얼굴이 찍힐 수 있음).
CAMERAS: tuple[str, ...] = ("top", "left", "right")
PHOTO_CAMERA = "top"
NO_WORLD = "World State 없음"
DISK_CHECK_S = 2.0  # 도는 중 디스크를 다시 보는 간격

# 끝난 이유 (meta.json "reason")
R_STOPPED = "stopped"  # 사람이 끝냄
R_MAX = "max_length"  # 최대 길이
R_DISK = "disk_low"  # 남은 디스크가 하한보다 적음
R_WRITE = "write_error"  # 파일을 쓰지 못함
R_NO_CAMERA = "no_camera"  # 녹화할 카메라가 모두 끊김 (도는 중)


def _cv2():
    import cv2

    return cv2


def _json_default(o):
    """JSON 으로 못 바꾸는 값(dataclass · numpy · set)을 바꾼다 — 기록 때문에 멈추지 않게."""
    if hasattr(o, "item"):
        try:
            return o.item()
        except (TypeError, ValueError):
            pass
    if hasattr(o, "tolist"):
        return o.tolist()
    if hasattr(o, "__dataclass_fields__"):
        return {f: getattr(o, f) for f in o.__dataclass_fields__}
    if isinstance(o, set | frozenset):
        return sorted(o, key=str)
    return str(o)


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=_json_default, allow_nan=False)


class _Writer:
    """카메라 하나의 MP4. 크기는 첫 화면으로 정하고, 다른 크기가 오면 맞춰 줄이거나 늘린다."""

    def __init__(self, path: Path, fps: float):
        self.path, self.fps = path, fps
        self.size: tuple[int, int] | None = None  # (너비, 높이)
        self.count = 0
        self._vw = None

    def write(self, rgb) -> int:
        """화면 한 장을 쓰고 그 프레임 번호(0부터)를 돌려준다. 실패하면 OSError."""
        cv2 = _cv2()
        h, w = rgb.shape[:2]
        if self._vw is None:
            self.size = (w, h)
            self._vw = cv2.VideoWriter(
                str(self.path), cv2.VideoWriter_fourcc(*"mp4v"), self.fps, self.size
            )
            if not self._vw.isOpened():
                self._vw = None
                raise OSError(f"{self.path.name} 을 열 수 없어요")
        if (w, h) != self.size:
            rgb = cv2.resize(rgb, self.size)
        self._vw.write(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
        n = self.count
        self.count += 1
        return n

    def close(self) -> None:
        if self._vw is not None:
            self._vw.release()
            self._vw = None


class Recorder:
    """녹화 · 사진. `start()` → (`tick()` 이 박자마다) → `stop()`.

    hub        cam(slot) · frame(slot) · frame_time(slot) 이 있는 것 (장치 모음)
    world      () → World State (dict · dataclass) 또는 None. 부르다 실패해도 녹화는 계속된다.
    hands      () → 손 위치 목록 (위 카메라 픽셀). 모양을 바꾸지 않고 그대로 적는다.
    thread     False 면 박자 스레드를 만들지 않는다 (시험용: tick() 을 직접 부른다).
    """

    def __init__(
        self,
        hub,
        *,
        root: Path = RECORDINGS_DIR,
        photos_dir: Path = PHOTOS_DIR,
        fps: float = 15,
        max_minutes: float = 10,
        min_free_gb: float = 2.0,
        world: Callable[[], object] = lambda: None,
        hands: Callable[[], list] = lambda: [],
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = datetime.now,
        free_bytes: Callable[[Path], int] | None = None,
        thread: bool = True,
    ):
        self.hub = hub
        self.root, self.photos_dir = Path(root), Path(photos_dir)
        self.fps = float(fps)
        self.max_s = float(max_minutes) * 60.0
        self.min_free = float(min_free_gb) * 1e9
        self.world, self.hands = world, hands
        self.clock, self.now = clock, now
        self._free = free_bytes or (lambda p: shutil.disk_usage(p).free)
        self._use_thread = thread
        self._lock = threading.RLock()
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None
        self._writers: dict[str, _Writer] = {}
        self._jsonl = None
        self._dir: Path | None = None
        self._meta: dict = {}
        self._t0 = 0.0
        self._lines = 0
        self._next_disk_check = 0.0
        self.recording = False
        self.last: dict | None = None  # 마지막으로 끝난 녹화의 meta
        self.error: str | None = None

    # ---------- 켜고 끄기 ----------
    def start(self) -> dict:
        """녹화를 시작한다. {"ok", "msg", "dir"}.

        이미 녹화 중이거나 카메라 · 디스크가 모자라면 ok False.
        """
        with self._lock:
            if self.recording:
                return {"ok": False, "msg": "이미 녹화 중이에요", "dir": str(self._dir)}
            cams = [c for c in CAMERAS if self.hub.cam(c) is not None]
            if not cams:
                return {"ok": False, "msg": "연결된 위 · 손목 카메라가 없어요", "dir": None}
            try:
                free = self._free(self.root if self.root.exists() else self._existing_parent())
            except OSError as e:
                return {"ok": False, "msg": f"남은 디스크를 알 수 없어요: {e}", "dir": None}
            if free < self.min_free:
                gb = free / 1e9
                return {
                    "ok": False,
                    "msg": f"남은 디스크가 {gb:.1f}GB 라 녹화를 시작하지 않아요 "
                    f"(하한 {self.min_free / 1e9:.1f}GB)",
                    "dir": None,
                }
            try:
                self._dir = self._new_dir()
                self._writers = {c: _Writer(self._dir / f"{c}.mp4", self.fps) for c in cams}
                self._jsonl = (self._dir / "frames.jsonl").open("a", encoding="utf-8")
            except OSError as e:
                self._cleanup()
                return {"ok": False, "msg": f"녹화 폴더를 만들 수 없어요: {e}", "dir": None}
            self._t0 = self.clock()
            self._lines = 0
            self._next_disk_check = self._t0 + DISK_CHECK_S
            self._meta = {
                "dir": self._dir.name,
                "cameras": {c: {"size": None, "frames": 0} for c in cams},
                "fps": self.fps,
                "started": self.now().isoformat(timespec="seconds"),
                "ended": None,
                "reason": None,
                "max_minutes": self.max_s / 60.0,
            }
            self._write_meta()
            self.error = None
            self.recording = True
            self._stop_evt.clear()
            if self._use_thread:
                self._thread = threading.Thread(target=self._loop, name="recorder", daemon=True)
                self._thread.start()
            return {"ok": True, "msg": "녹화를 시작했어요", "dir": str(self._dir)}

    def stop(self, reason: str = R_STOPPED) -> dict:
        """녹화를 끝낸다 (녹화 중이 아니면 마지막 녹화 정보). meta 를 돌려준다."""
        self._stop_evt.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout=5.0)
        with self._lock:
            self._thread = None
            if not self.recording:
                return dict(self.last or {})
            return self._finish(reason)

    def close(self) -> None:
        self.stop()

    def _finish(self, reason: str) -> dict:
        self.recording = False
        for c, w in self._writers.items():
            w.close()
            self._meta["cameras"][c] = {"size": list(w.size) if w.size else None, "frames": w.count}
        if self._jsonl is not None:
            try:
                self._jsonl.close()
            except OSError as e:
                self.error = str(e)
            self._jsonl = None
        self._meta["ended"] = self.now().isoformat(timespec="seconds")
        self._meta["reason"] = reason
        self._meta["lines"] = self._lines
        self._meta["seconds"] = round(self.clock() - self._t0, 1)
        self._write_meta()
        self.last = dict(self._meta)
        self._writers = {}
        return dict(self.last)

    def _cleanup(self) -> None:
        for w in self._writers.values():
            w.close()
        self._writers = {}
        if self._jsonl is not None:
            self._jsonl.close()
            self._jsonl = None

    def _existing_parent(self) -> Path:
        p = self.root
        while not p.exists() and p != p.parent:
            p = p.parent
        return p

    def _new_dir(self) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        base = self.now().strftime("%Y%m%d-%H%M%S")
        for i in range(1, 100):
            d = self.root / (base if i == 1 else f"{base}-{i}")
            try:
                d.mkdir()
                return d
            except FileExistsError:
                continue
        raise OSError("같은 이름의 녹화 폴더가 너무 많아요")

    def _write_meta(self) -> None:
        try:
            (self._dir / "meta.json").write_text(
                json.dumps(self._meta, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except OSError as e:
            self.error = str(e)

    # ---------- 박자 ----------
    def _loop(self) -> None:
        period = 1.0 / self.fps
        nxt = self.clock()
        while not self._stop_evt.is_set():
            self.tick()
            if not self.recording:
                return
            nxt += period
            wait = nxt - self.clock()
            if wait < 0:  # 밀리면 몰아서 쓰지 않는다 (시간이 늘어지지 않게 박자를 다시 잡는다)
                nxt = self.clock()
                wait = 0.0
            self._stop_evt.wait(wait)

    def tick(self) -> bool:
        """한 박자: 카메라마다 마지막 화면 한 장 + frames.jsonl 한 줄. 녹화 중이면 True."""
        with self._lock:
            if not self.recording:
                return False
            t = self.clock() - self._t0
            if t >= self.max_s:
                self._finish(R_MAX)
                return False
            if self.clock() >= self._next_disk_check:
                self._next_disk_check = self.clock() + DISK_CHECK_S
                try:
                    if self._free(self._dir) < self.min_free:
                        self._finish(R_DISK)
                        return False
                except OSError:
                    pass
            frames: dict[str, int | None] = {}
            seen: dict[str, float | None] = {}
            for c, w in self._writers.items():
                rgb, _ = self.hub.frame(c)
                if rgb is None:  # 이 박자에는 화면이 없다 — 빈칸으로 두고 지어내지 않는다
                    frames[c], seen[c] = None, None
                    continue
                try:
                    frames[c] = w.write(rgb)
                except (OSError, ValueError) as e:
                    self.error = f"{c}: {e}"
                    self._finish(R_WRITE)
                    return False
                seen[c] = round(self.hub.frame_time(c), 3)
            line = {"i": self._lines, "t": round(t, 3), "frames": frames, "frame_t": seen}
            line.update(self._detections())
            try:
                self._jsonl.write(dumps(line) + "\n")
                self._jsonl.flush()
            except (OSError, ValueError) as e:
                self.error = f"frames.jsonl: {e}"
                self._finish(R_WRITE)
                return False
            self._lines += 1
            return True

    def _detections(self) -> dict:
        """그 순간의 World State · 손 위치. World State 가 없으면 null 과 이유를 적는다."""
        out: dict = {}
        try:
            ws = self.world()
        except Exception as e:  # 인식 쪽 오류로 녹화가 멈추지 않게
            ws, out["world_reason"] = None, f"World State 읽기 실패: {type(e).__name__}"
        out["world"] = ws
        if ws is None:
            out.setdefault("world_reason", NO_WORLD)
        try:
            out["hands"] = [list(h) for h in (self.hands() or [])]
        except Exception as e:
            out["hands"], out["hands_error"] = [], f"{type(e).__name__}"
        return out

    # ---------- 사진 ----------
    def photo(self) -> dict:
        """지금 위 카메라 원본 한 장(PNG)과 인식 결과 JSON 을 남긴다.

        {"ok", "msg", "png", "json"}.
        """
        rgb, _ = self.hub.frame(PHOTO_CAMERA)
        if rgb is None:
            return {"ok": False, "msg": "위 카메라 화면이 없어요", "png": None, "json": None}
        try:
            free = self._free(self.photos_dir if self.photos_dir.exists() else ROOT)
            if free < self.min_free:
                return {
                    "ok": False,
                    "msg": f"남은 디스크가 {free / 1e9:.1f}GB 라 사진을 찍지 않아요",
                    "png": None,
                    "json": None,
                }
        except OSError:
            pass
        try:
            self.photos_dir.mkdir(parents=True, exist_ok=True)
            base = self.now().strftime("%Y%m%d-%H%M%S")
            stem = base
            for i in range(2, 100):
                if not (self.photos_dir / f"{stem}.png").exists():
                    break
                stem = f"{base}-{i}"
            cv2 = _cv2()
            ok, buf = cv2.imencode(".png", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
            if not ok:
                return {
                    "ok": False,
                    "msg": "사진을 PNG 로 만들지 못했어요",
                    "png": None,
                    "json": None,
                }
            png, js = self.photos_dir / f"{stem}.png", self.photos_dir / f"{stem}.json"
            png.write_bytes(buf.tobytes())
            h, w = rgb.shape[:2]
            record = {
                "camera": PHOTO_CAMERA,
                "size": [w, h],
                "taken": self.now().isoformat(timespec="seconds"),
                "frame_t": round(self.hub.frame_time(PHOTO_CAMERA), 3),
                **self._detections(),
            }
            js.write_text(dumps(record), encoding="utf-8")
        except OSError as e:
            return {"ok": False, "msg": f"사진을 저장하지 못했어요: {e}", "png": None, "json": None}
        return {"ok": True, "msg": "사진을 찍었어요", "png": str(png), "json": str(js)}

    # ---------- 상태 ----------
    def status(self) -> dict:
        """화면에 보일 상태 (JSON 으로 바꿀 수 있음)."""
        with self._lock:
            if self.recording:
                cams = {c: w.count for c, w in self._writers.items()}
                return {
                    "recording": True,
                    "elapsed_s": round(self.clock() - self._t0, 1),
                    "max_s": self.max_s,
                    "frames": cams,
                    "dir": self._dir.name if self._dir else None,
                    "error": self.error,
                    "last": self.last,
                }
            return {
                "recording": False,
                "elapsed_s": None,
                "max_s": self.max_s,
                "frames": {},
                "dir": None,
                "error": self.error,
                "last": self.last,
            }


class Result(NamedTuple):
    ok: bool
    msg: str


class RecorderControl:
    """앱 조작(`app_control`)이 쓰는 모양: start · stop · photo 가 .ok · .msg 를 돌려준다.

    말("녹화 시작해 줘" · "녹화 끝" · "사진 찍어 줘")과 화면 버튼이 같은 길로 온다.
    """

    def __init__(self, recorder: Recorder):
        self.recorder = recorder

    def start(self) -> Result:
        r = self.recorder.start()
        return Result(bool(r["ok"]), r["msg"])

    def stop(self) -> Result:
        if not self.recorder.recording:
            return Result(False, "녹화 중이 아니에요")
        meta = self.recorder.stop()
        return Result(True, f"{meta.get('seconds', '?')}초 동안 {meta.get('lines', 0)}장 남겼어요")

    def photo(self) -> Result:
        r = self.recorder.photo()
        return Result(bool(r["ok"]), r["msg"])
