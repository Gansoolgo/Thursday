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
  남은 디스크가 하한보다 적으면 시작하지 않고, 도는 중에도 끝낸다 (확인하지 못해도 끝낸다).
- 프레임과 JSON 줄이 안 맞거나 MP4 쓰기가 중간에 실패하면
  meta.json 에 complete=false · broken 이유를 남긴다.
- 카메라가 연결돼 있어도 새 화면이 STALE_S 동안 안 오면 끊긴 것으로 본다 (모두 끊기면 no_camera).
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
# 카메라 새 화면이 이만큼 안 오면 영상이 끊긴 것으로 본다 (시작 직후 · 일시 지연 유예 겸용)
STALE_S = 3.0

# 끝난 이유 (meta.json "reason")
R_STOPPED = "stopped"  # 사람이 끝냄
R_MAX = "max_length"  # 최대 길이
R_DISK = "disk_low"  # 남은 디스크가 하한보다 적음
R_WRITE = "write_error"  # 파일을 쓰지 못함
R_NO_CAMERA = "no_camera"  # 녹화할 카메라가 모두 끊김 (도는 중)
R_DISK_UNKNOWN = "disk_unknown"  # 도는 중 남은 디스크를 확인하지 못함 (안전 쪽으로 끝냄)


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
        self.tainted: str | None = None  # MP4 에 쓰다 실패했다 — 파일이 온전한지 알 수 없다
        self._vw = None

    def probe(self) -> None:
        """MP4 를 열 수 있는지 시작할 때 미리 본다 (코덱이 없으면 첫 박자에서 깨지지 않게)."""
        cv2 = _cv2()
        vw = cv2.VideoWriter(str(self.path), cv2.VideoWriter_fourcc(*"mp4v"), self.fps, (64, 48))
        try:
            opened = bool(vw.isOpened())
        finally:
            vw.release()
            self.path.unlink(missing_ok=True)
        if not opened:
            raise OSError(f"{self.path.name} 을 열 수 없어요 (MP4 코덱을 확인해 주세요)")

    def write(self, rgb) -> int:
        """화면 한 장을 쓰고 그 프레임 번호(0부터)를 돌려준다. 실패하면 예외."""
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
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        try:
            self._vw.write(bgr)
        except Exception as e:  # 일부만 쓰였을 수 있다 (프레임 수는 안 늘어난다)
            self.tainted = f"{self.path.name} 쓰기가 중간에 실패해 파일을 믿을 수 없어요: {e}"
            raise
        n = self.count
        self.count += 1
        return n

    def close(self) -> None:
        if self._vw is not None:
            self._vw.release()
            self._vw = None


def _check_mp4(w: _Writer) -> str | None:
    """닫은 MP4 가 열리고 프레임 수가 쓴 수와 같은가. 아니면 이유 글을 돌려준다."""
    if w.count == 0:
        return None
    try:
        cv2 = _cv2()
        cap = cv2.VideoCapture(str(w.path))
        try:
            if not cap.isOpened():
                return f"{w.path.name} 을 다시 열 수 없어요 (파일이 깨졌을 수 있어요)"
            n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        finally:
            cap.release()
    except Exception as e:  # 확인하지 못하면 온전하다고 하지 않는다
        return f"{w.path.name} 을 확인하지 못했어요: {type(e).__name__}: {e}"
    if n != w.count:
        return f"{w.path.name} 에 실제로 든 프레임 {n}장, 쓴 프레임 {w.count}장이 안 맞아요"
    return None


class _Session:
    """녹화 한 번. stop() 이 자기가 요청한 그 녹화에만 듣도록 이 객체를 잡아 둔다."""

    __slots__ = ("evt", "thread", "meta")

    def __init__(self) -> None:
        self.evt = threading.Event()  # 이 녹화의 정지 신호 (다른 녹화는 끄지 않는다)
        self.thread: threading.Thread | None = None
        self.meta: dict | None = None  # 끝나면 채워지는 마감 meta


class Recorder:
    """녹화 · 사진. `start()` → (`tick()` 이 박자마다) → `stop()`.

    hub        cam(slot) · frame(slot) · frame_time(slot) 이 있는 것 (장치 모음)
    world      () → World State (dict · dataclass) 또는 None. 부르다 실패해도 녹화는 계속된다.
    hands      () → 손 위치 목록 (위 카메라 픽셀). 모양을 바꾸지 않고 그대로 적는다.
    world_reason  () → World State 가 없을 때 적을 까닭 (작업대 보기). 없으면 NO_WORLD.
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
        world_reason: Callable[[], str | None] = lambda: None,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
        stale_s: float = STALE_S,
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
        self.world_reason = world_reason
        self.clock, self.now = clock, now
        self.wall, self.stale_s = wall, float(stale_s)  # wall 은 hub.frame_time 과 같은 시계
        self._free = free_bytes or (lambda p: shutil.disk_usage(p).free)
        self._use_thread = thread
        self._lock = threading.RLock()
        self._photo_lock = threading.Lock()  # 사진 이름 예약 (녹화 박자를 막지 않게 따로 둔다)
        self._session: _Session | None = None  # 지금 도는 녹화 (없으면 None)
        self._wall0 = 0.0  # 녹화를 시작한 때의 wall 시각
        self._writers: dict[str, _Writer] = {}
        self._jsonl = None
        self._dir: Path | None = None
        self._meta: dict = {}
        self._t0 = 0.0
        self._lines = 0
        self._lined: dict[str, int] = {}  # 카메라마다 JSON 줄이 따라 남은 프레임 수
        self._broken: str | None = None  # 깨짐 이유 (있으면 meta complete=false)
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
                return {"ok": False, "msg": "연결된 정면 · 로봇팔 카메라가 없어요", "dir": None}
            try:
                free = self._free(self._existing_parent(self.root))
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
            made: Path | None = None  # 이번 시작에서 새로 만든 폴더 (실패하면 이것만 치운다)
            try:
                made = self._new_dir()
                self._dir = made
                self._writers = {c: _Writer(self._dir / f"{c}.mp4", self.fps) for c in cams}
                for w in self._writers.values():
                    w.probe()
                self._jsonl = (self._dir / "frames.jsonl").open("a", encoding="utf-8")
            except OSError as e:
                self._abort_start(made)
                return {"ok": False, "msg": f"녹화를 시작할 수 없어요: {e}", "dir": None}
            self._t0 = self.clock()
            self._wall0 = self.wall()
            self._lines = 0
            self._lined = dict.fromkeys(cams, 0)
            self._broken = None
            self._next_disk_check = self._t0 + DISK_CHECK_S
            self._meta = {
                "dir": self._dir.name,
                "cameras": {c: {"size": None, "frames": 0} for c in cams},
                "fps": self.fps,
                "started": self.now().isoformat(timespec="seconds"),
                "ended": None,
                "reason": None,
                "max_minutes": self.max_s / 60.0,
                "complete": False,  # 정상으로 마감하기 전까지는 완전하다고 하지 않는다
                "broken": None,
            }
            self.error = None
            if not self._write_meta():  # 시작 meta 를 못 쓰면 녹화 폴더가 알아볼 수 없다
                why = self.error
                self._abort_start(made)
                return {"ok": False, "msg": f"meta.json 을 쓸 수 없어요: {why}", "dir": None}
            self._session = sess = _Session()
            self.recording = True
            if self._use_thread:
                sess.thread = threading.Thread(
                    target=self._loop, args=(sess,), name="recorder", daemon=True
                )
                sess.thread.start()
            return {"ok": True, "msg": "녹화를 시작했어요", "dir": str(self._dir)}

    def stop(self, reason: str = R_STOPPED) -> dict:
        """녹화를 끝낸다 (녹화 중이 아니면 마지막 녹화 정보). meta 를 돌려준다.

        부른 그 순간 돌던 녹화(세션)에만 듣는다. 그 세션은 잠금을 기다리기 *전에* 잡는다.
        기다리는 사이 그 녹화가 이미 끝나고 새 녹화가 먼저 시작됐다면
        새 녹화는 건드리지 않고 요청한 녹화의 meta 를 돌려준다.
        """
        sess = self._session  # 잠금 없이 한 번 읽는다 (대입 하나라 안전하다)
        if sess is None:
            with self._lock:
                return dict(self.last or {})
        sess.evt.set()
        with self._lock:  # start() 가 스레드를 만드는 중이면 끝나기를 기다린다
            t = sess.thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout=5.0)
        with self._lock:
            if self._session is not sess:  # 요청한 녹화는 이미 끝났다
                return dict(sess.meta or {})
            return self._finish(reason)

    def close(self) -> None:
        self.stop()

    def _finish(self, reason: str) -> dict:
        """녹화를 마감한다 (잠금 안에서). recording 은 마감이 다 끝난 뒤에 내린다."""
        try:
            return self._finish_locked(reason)
        finally:
            self.recording = False
            self._session = None

    def _finish_locked(self, reason: str) -> dict:
        for c, w in self._writers.items():
            try:
                w.close()
            except Exception as e:  # 닫다 실패해도 나머지를 마감한다
                self.error = f"{c}: {e}"
                self._broken = self._broken or f"{c}.mp4 를 닫지 못했어요: {e}"
            self._meta["cameras"][c] = {"size": list(w.size) if w.size else None, "frames": w.count}
        if self._jsonl is not None:
            try:
                self._jsonl.close()
            except (OSError, ValueError) as e:
                self.error = str(e)
                self._broken = self._broken or f"frames.jsonl 을 닫지 못했어요: {e}"
            self._jsonl = None
        if self._broken is None:  # 쓰다 실패한 MP4 는 온전하다고 하지 않는다
            for w in self._writers.values():
                if w.tainted:
                    self._broken = w.tainted
                    break
        if self._broken is None:  # 쓴 횟수가 아니라 실제 MP4 를 열어 프레임 수를 본다
            for w in self._writers.values():
                why = _check_mp4(w)
                if why:
                    self._broken = why
                    break
        if self._broken is None:  # 프레임마다 JSON 줄이 짝으로 있는지 확인한다
            for c, w in self._writers.items():
                n_line = self._lined.get(c, 0)
                if w.count != n_line:
                    self._broken = f"{c}.mp4 프레임 {w.count}장, JSON 줄 {n_line}개가 안 맞아요"
                    break
        self._meta["ended"] = self.now().isoformat(timespec="seconds")
        self._meta["reason"] = reason
        self._meta["lines"] = self._lines
        self._meta["seconds"] = round(self.clock() - self._t0, 1)
        if not self._write_meta():  # 마감 meta 를 못 쓰면 정상으로 마감했다고 하지 않는다
            self._broken = self._broken or f"meta.json 을 저장하지 못했어요: {self.error}"
        self._meta["complete"] = self._broken is None
        self._meta["broken"] = self._broken
        self._write_meta()
        self.last = dict(self._meta)
        if self._session is not None:  # 기다리던 stop() 이 자기 녹화의 meta 를 받게
            self._session.meta = dict(self._meta)
        self._writers = {}
        return dict(self.last)

    def _abort_start(self, made: Path | None) -> None:
        """시작하다 실패했다 — 열었던 것을 닫고, 이번에 새로 만든 (아직 빈) 폴더만 치운다.

        made 가 None 이면(폴더를 만들기 전에 실패) 아무것도 지우지 않는다.
        지난 녹화 폴더(self._dir 에 남아 있을 수 있다)는 건드리지 않는다.
        """
        self._cleanup()
        if made is not None:
            shutil.rmtree(made, ignore_errors=True)
        self._dir = None

    def _cleanup(self) -> None:
        for w in self._writers.values():
            try:
                w.close()
            except Exception:
                pass
        self._writers = {}
        if self._jsonl is not None:
            try:
                self._jsonl.close()
            except (OSError, ValueError):
                pass
            self._jsonl = None

    def _existing_parent(self, path: Path) -> Path:
        """path 자신 또는 가장 가까운 있는 상위 폴더."""
        p = Path(path)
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

    def _write_meta(self) -> bool:
        """meta.json 을 임시 이름으로 다 쓴 뒤 바꿔 넣는다. 못 쓰면 error 에 이유를 남기고 False."""
        tmp = self._dir / ".meta.json.tmp"
        try:
            tmp.write_text(json.dumps(self._meta, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self._dir / "meta.json")
            return True
        except OSError as e:
            self.error = str(e)
            tmp.unlink(missing_ok=True)
            return False

    # ---------- 박자 ----------
    def _loop(self, sess: _Session) -> None:
        evt = sess.evt
        period = 1.0 / self.fps
        nxt = self.clock()
        while not evt.is_set():
            if not self._tick(sess):  # 끝났거나 이 스레드의 녹화가 아니다
                return
            nxt += period
            wait = nxt - self.clock()
            if wait < 0:  # 밀리면 몰아서 쓰지 않는다 (시간이 늘어지지 않게 박자를 다시 잡는다)
                nxt = self.clock()
                wait = 0.0
            evt.wait(wait)

    def tick(self) -> bool:
        """한 박자: 카메라마다 마지막 화면 한 장 + frames.jsonl 한 줄. 녹화 중이면 True."""
        return self._tick(None)

    def _tick(self, sess: _Session | None) -> bool:
        with self._lock:
            if not self.recording or (sess is not None and sess is not self._session):
                return False
            try:
                return self._tick_locked()
            except Exception as e:  # cv2.error 등 — 스레드가 죽어 "녹화 중"만 남지 않게 마감한다
                self.error = f"{type(e).__name__}: {e}"
                self._finish(R_WRITE)
                return False

    def _tick_locked(self) -> bool:
        t = self.clock() - self._t0
        if t >= self.max_s:
            self._finish(R_MAX)
            return False
        if self.clock() >= self._next_disk_check:
            self._next_disk_check = self.clock() + DISK_CHECK_S
            try:
                low = self._free(self._dir) < self.min_free
            except OSError as e:  # 확인하지 못하면 안전 쪽으로 끝낸다
                self.error = f"남은 디스크를 알 수 없어요: {e}"
                self._finish(R_DISK_UNKNOWN)
                return False
            if low:
                self._finish(R_DISK)
                return False
        if not any(self._cam_alive(c) for c in self._writers):  # 모두 끊기면 마감한다
            self._finish(R_NO_CAMERA)
            return False
        frames: dict[str, int | None] = {}
        seen: dict[str, float | None] = {}
        for c, w in self._writers.items():
            # 멈춘 카메라의 마지막 화면을 새 프레임처럼 쓰지 않는다 (다른 카메라가 살아 있어도)
            rgb, t_seen = self._pair(c) if self._cam_alive(c) else (None, None)
            if rgb is None:  # 이 박자에는 화면이 없다 — 빈칸으로 두고 지어내지 않는다
                frames[c], seen[c] = None, None
                continue
            try:
                frames[c] = w.write(rgb)
            except Exception as e:
                self.error = f"{c}: {e}"
                self._finish(R_WRITE)
                return False
            seen[c] = round(t_seen, 3)
        line = {"i": self._lines, "t": round(t, 3), "frames": frames, "frame_t": seen}
        line.update(self._detections())
        try:
            self._jsonl.write(dumps(line) + "\n")
            self._jsonl.flush()
        except (OSError, ValueError) as e:
            self.error = f"frames.jsonl: {e}"
            # 이 박자의 MP4 프레임은 이미 써졌고 대응 줄은 없거나 반쪽이다
            # — 정상으로 표시하지 않는다
            self._broken = f"frames.jsonl 줄 {self._lines} 을 쓰지 못했어요: {e}"
            self._finish(R_WRITE)
            return False
        self._lines += 1
        for c, n in frames.items():
            if n is not None:
                self._lined[c] += 1
        return True

    def _pair(self, c: str) -> tuple:
        """(화면, 그 화면을 받은 시각). 시각을 먼저 읽는다 — 읽는 사이 새 화면이 와도
        화면은 그 시각보다 같거나 새롭다 (옛 화면에 새 시각이 붙지 않는다)."""
        t = self.hub.frame_time(c)
        rgb, _depth = self.hub.frame(c)
        return rgb, float(t or 0.0)

    def _cam_alive(self, c: str) -> bool:
        """연결돼 있고 새 화면이 오고 있는가.

        뽑혀도 연결 상태는 남고 hub 는 마지막 화면을 계속 돌려주므로 화면 시각도 본다.
        녹화를 시작한 뒤 첫 화면 · 일시 지연은 stale_s 동안 기다려 준다.
        """
        if self.hub.cam(c) is None:
            return False
        try:
            last = float(self.hub.frame_time(c) or 0.0)
        except (TypeError, ValueError):
            last = 0.0
        return self.wall() - max(last, self._wall0) <= self.stale_s

    def _detections(self) -> dict:
        """그 순간의 World State · 손 위치. World State 가 없으면 null 과 이유를 적는다."""
        out: dict = {}
        try:
            ws = self.world()
        except Exception as e:  # 인식 쪽 오류로 녹화가 멈추지 않게
            ws, out["world_reason"] = None, f"World State 읽기 실패: {type(e).__name__}"
        out["world"] = ws
        if ws is None and "world_reason" not in out:
            try:
                out["world_reason"] = self.world_reason() or NO_WORLD
            except Exception:  # 까닭을 못 읽어도 녹화는 계속
                out["world_reason"] = NO_WORLD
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
        rgb, t_seen = self._pair(PHOTO_CAMERA)
        if rgb is None:
            return {"ok": False, "msg": "정면 카메라 화면이 없어요", "png": None, "json": None}
        if self.wall() - t_seen > self.stale_s:  # 멈춘 카메라의 마지막 화면은 지금 사진이 아니다
            return {
                "ok": False,
                "msg": "정면 카메라 화면이 멈춰 있어서 사진을 찍지 않아요",
                "png": None,
                "json": None,
            }
        try:  # 사진 폴더가 아직 없으면 가장 가까운 있는 상위 폴더의 남은 디스크를 본다
            free = self._free(self._existing_parent(self.photos_dir))
        except OSError as e:  # 확인하지 못하면 안전 쪽으로 거절한다
            return {
                "ok": False,
                "msg": f"남은 디스크를 알 수 없어 사진을 찍지 않아요: {e}",
                "png": None,
                "json": None,
            }
        if free < self.min_free:
            return {
                "ok": False,
                "msg": f"남은 디스크가 {free / 1e9:.1f}GB 라 사진을 찍지 않아요",
                "png": None,
                "json": None,
            }
        token: Path | None = None
        tmps: list[Path] = []
        finals: list[Path] = []
        saved = False
        try:
            cv2 = _cv2()
            ok, buf = cv2.imencode(".png", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
            if not ok:
                return {
                    "ok": False,
                    "msg": "사진을 PNG 로 만들지 못했어요",
                    "png": None,
                    "json": None,
                }
            stem, token = self._reserve_photo()
            png, js = self.photos_dir / f"{stem}.png", self.photos_dir / f"{stem}.json"
            # 내용은 숨은 임시 파일에 다 쓴 뒤 공개한다
            # (다운로드 목록은 *.png 와 짝 *.json 이 둘 다 있어야 사진으로 친다)
            tmp_png = self.photos_dir / f".{stem}.png.tmp"
            tmp_js = self.photos_dir / f".{stem}.json.tmp"
            tmps += [tmp_png, tmp_js]
            tmp_png.write_bytes(buf.tobytes())
            h, w = rgb.shape[:2]
            record = {
                "camera": PHOTO_CAMERA,
                "size": [w, h],
                "taken": self.now().isoformat(timespec="seconds"),
                "frame_t": round(t_seen, 3),
                **self._detections(),
            }
            tmp_js.write_text(dumps(record), encoding="utf-8")
            finals += [js, png]
            tmp_js.replace(js)  # JSON 먼저, PNG 는 마지막에 공개한다
            tmp_png.replace(png)
            saved = True
        except OSError as e:
            return {"ok": False, "msg": f"사진을 저장하지 못했어요: {e}", "png": None, "json": None}
        finally:
            if not saved:  # 못 끝낸 사진은 흔적을 남기지 않는다 (예약한 이름이라 우리 파일뿐)
                for p in (*tmps, *finals):
                    p.unlink(missing_ok=True)
            else:
                for p in tmps:
                    p.unlink(missing_ok=True)
            if token is not None:
                token.unlink(missing_ok=True)
        return {"ok": True, "msg": "사진을 찍었어요", "png": str(png), "json": str(js)}

    def _reserve_photo(self) -> tuple[str, Path]:
        """같은 이름이 없는 사진 이름을 잠금 안에서 배타적으로 만든 예약 파일로 잡는다.

        예약 파일(`.<이름>.reserve`)은 숨은 파일이라 목록에 나오지 않는다.
        (이름, 예약 파일) 을 돌려준다.
        """
        self.photos_dir.mkdir(parents=True, exist_ok=True)
        with self._photo_lock:
            base = self.now().strftime("%Y%m%d-%H%M%S")
            for i in range(1, 100):
                stem = base if i == 1 else f"{base}-{i}"
                token = self.photos_dir / f".{stem}.reserve"
                try:
                    with token.open("xb"):  # 배타적 생성 — 다른 요청 · 프로세스와 겹치지 않는다
                        pass
                except FileExistsError:
                    continue
                png, js = self.photos_dir / f"{stem}.png", self.photos_dir / f"{stem}.json"
                if png.exists() or js.exists():  # 이미 공개된 사진의 이름은 건너뛴다
                    token.unlink(missing_ok=True)
                    continue
                return stem, token
        raise OSError("같은 이름의 사진이 너무 많아요")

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
