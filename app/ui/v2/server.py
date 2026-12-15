"""한방 v2 화면 서버 (작업 2.1, 설계 3 · 4 · 6절).

Starlette 앱 하나를 uvicorn 으로 띄운다. 두뇌(brain)를 부르기만 한다 — 팔을 움직이는 함수는 모른다.

- 주소는 127.0.0.1 에만 연다 (config_v2.HOST, 바꿀 수 없음). 같은 노트북 밖에서는 조작할 수 없다.
- 둘러싼 방어: Host 가 127.0.0.1 · localhost 가 아니면 거절(DNS 되돌림 공격),
  WebSocket 은 Origin 이 Host 와 같을 때만 받음,
  HTTP 는 다른 사이트에서 온 요청(Sec-Fetch-Site)을 거절.
- WebSocket `/ws`: 서버 → 화면은 상태(snapshot)를 초당 snapshot_hz 번,
  화면 → 서버는 `{"op": ..., "args": {...}, "id": 아무 값}` 하나의 모양.
  서버는 `{"type": "ack", "id", "ok", ...}` 로 답한다.
- 로봇 계획을 승인하는 조작은 만들지 않는다 ("응" 은 말 · 글자 칸으로만, 두뇌 약속).
  OPS 목록이 전부다.
- 카메라 보정 검사 · 다시 맞추기(`calib.py`)는 값 파일만 바꾼다. 팔은 움직이지 않는다.
- ■ 정지(`stop`)는 전용 스레드에서 바로 부른다.
  다른 조작이 오래 걸려도, 연결이 끊겨도 정지는 끝까지 간다.
- 화면은 0.5초마다 `beat` 를 보낸다. 끊기면 장치 모음의 감시 스레드가 3초 뒤 팔을 세운다.
- 두뇌 시계(`brain.tick`)는 서버가 켜져 있는 동안 이 모듈의 스레드가 0.2초쯤마다 부른다.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket, WebSocketDisconnect

from app.core import app_control as ac
from app.core import recorder as rec
from app.core.brain import Brain, Utterance
from app.core.config_v2 import HOST, V2Config
from app.hw import hub as hb
from app.ui.v2 import calib as cal
from app.ui.v2.downloads import DownloadError, Downloads

ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
MAX_MESSAGE_BYTES = 8 * 1024  # 화면이 보내는 조작은 작다. 큰 것은 받지 않는다
MAX_MIC_BYTES = 32_000  # 화면 마이크 한 번에 1초(16 kHz · 16비트)까지 (작업 3.4)
MAX_TEXT_CHARS = 500  # 글자 칸 한 번에
MJPEG_BOUNDARY = "frame"
SIDE_VIEW_S = 2.0  # 측면 영상을 이 안에 보냈으면 누가 보고 있다고 본다 (측면 손바닥 그림)
SHUTDOWN_GRACE_S = 3.0  # Ctrl+C 뒤 열린 연결을 기다리는 최대 시간 (초)
STATIC_DIR = Path(__file__).resolve().parent / "static"

# 화면이 보낼 수 있는 조작 전부. 로봇 계획을 승인하는 조작은 일부러 없다.
OPS = frozenset(
    {
        "stop",  # ■ 정지
        "release",  # 정지 풀기 (사람이 화면에서만)
        "finish",  # 종료: 하던 일을 멈추고 쥔 것을 놓은 뒤 팔을 접음
        "beat",  # 화면이 살아 있다
        "say",  # 설정 탭 글자 칸 (source="text")
        "confirm_app",  # 토크 끄기 확인 창의 확인
        "cancel_question",  # 기다리는 질문 취소
        "connect_all",
        "disconnect_all",
        "connect_arm",  # {"slot": 팔 자리} 설정 탭 팔 카드의 연결 스위치
        "disconnect_arm",
        "teleop",  # {"pair": "a" | "b", "on": bool}
        "torque",  # {"slot": 팔 자리, "on": bool} — 끄기는 확인 질문이 된다
        "record_start",  # 녹화 시작 (말 "녹화 시작해 줘" 와 같은 길)
        "record_stop",  # 녹화 끝 ("녹화 멈춰" 는 정지 말이라 쓰지 않는다)
        "photo",  # 위 카메라 사진
        "standby_go",  # {"arm": 팔 id} 대기 자세로 — 묻기만 한다 ("응" 은 말 · 글자 칸으로)
        "standby_note",  # {"arm": 팔 id} 지금 손끝을 대기 자세 값 모양으로 보여 주기 (파일 안 씀)
        "calib_check",  # {"camera": "top" | "side"} 코너 마커로 보정 다시 검사
        "calib_fit",  # {"camera", "force": bool} 보정 다시 맞추기 (이 PC 값 저장)
    }
)
STANDBY_ARMS = ("follower_1", "follower_2")  # config/hanbang_v2.yaml standby 의 팔


class OpError(ValueError):
    """화면이 보낸 조작이 모양이 틀렸다 (알 수 없는 조작 · 틀린 값). ack 로 이유를 돌려준다."""


def _need_bool(args: dict, key: str) -> bool:
    v = args.get(key)
    if not isinstance(v, bool):
        raise OpError(f"{key} 는 true 또는 false 여야 합니다")
    return v


def _need_int(args: dict, key: str, *, optional: bool = False) -> int | None:
    v = args.get(key)
    if v is None and optional:
        return None
    if isinstance(v, bool) or not isinstance(v, int):
        raise OpError(f"{key} 는 정수여야 합니다")
    return v


def _arm_list(args: dict, key: str) -> list[str] | None:
    v = args.get(key)
    if v is None:
        return None
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise OpError(f"{key} 는 팔 이름 목록이어야 합니다")
    return v


def _json_default(o: Any) -> Any:
    """snapshot 에 JSON 으로 못 바꾸는 값이 섞여도 서버가 죽지 않게 글자로 바꾼다."""
    if hasattr(o, "item"):  # numpy 숫자
        try:
            return o.item()
        except Exception:
            pass
    return str(o)


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=_json_default, allow_nan=False)


def _warn_note(text: str, y: float) -> dict:
    """위 카메라 화면 왼쪽 위 안내 글 (겹쳐 그리기 실패 때)."""
    return {"kind": "note", "shape": "text", "pos": [0.02, y], "text": text, "state": "warn"}


def run_op(brain: Brain, op: str, args: dict, *, stop_seen: int | None = None, calib=None) -> dict:
    """조작 하나를 두뇌 · 장치 모음에 넘긴다 (동기 — 서버가 스레드에서 부른다).

    돌려주는 dict 는 ack 에 합쳐진다. 모양이 틀리면 OpError.
    stop_seen: 풀기 · 종료를 받아들인 순간의 ■ 정지 횟수 (그 뒤 정지가 있었으면 하지 않는다).
    """
    if op not in OPS:
        raise OpError(f"모르는 조작: {op!r}")
    if op == "stop":
        failed = brain.stop("screen")
        return {"ok": True, "failed": failed}
    if op == "release":
        holds = _arm_list(args, "holds")
        # 목록을 안 보내는 예전 화면은 선 팔을 하나도 못 본 것으로 친다 (확인 없이 풀리지 않게)
        r = brain.release(stop_seen, holds_seen=holds or [])
        if not r.ok and holds is None and brain.hub.arm_holds:
            return {"ok": False, "msg": "예전 화면이에요. 새로고침한 뒤 다시 풀어 주세요"}
        return {"ok": bool(r.ok), "msg": r.msg}
    if op == "finish":
        return brain.finish(stop_seen)
    if op == "beat":
        brain.beat()
        return {"ok": True}
    if op == "say":
        text = args.get("text")
        if not isinstance(text, str) or not text.strip():
            raise OpError("text 는 비어 있지 않은 글자여야 합니다")
        if len(text) > MAX_TEXT_CHARS:
            raise OpError(f"text 는 {MAX_TEXT_CHARS}자까지입니다")
        seen_q = _need_int(args, "seen_q", optional=True)
        route = brain.hear(Utterance(text=text, source="text", seen_q=seen_q))
        return {"ok": True, "route": route}
    if op == "confirm_app":
        qid = _need_int(args, "qid")
        return {"ok": bool(brain.confirm_app(qid))}
    if op == "cancel_question":
        qid = _need_int(args, "qid", optional=True)
        return {"ok": bool(brain.cancel_question(qid))}
    if op in ("connect_all", "disconnect_all", "record_start", "record_stop", "photo"):
        return _app_result(brain.run_app(ac.AppCommand(op)))
    if op in ("standby_go", "standby_note"):
        arm = args.get("arm")
        if arm not in STANDBY_ARMS:
            raise OpError(f"arm 은 {list(STANDBY_ARMS)} 중 하나여야 합니다")
        return brain.offer_standby(arm) if op == "standby_go" else brain.standby_note(arm)
    if op in ("calib_check", "calib_fit"):
        camera = args.get("camera")
        if camera not in cal.SLOTS:
            raise OpError(f"camera 는 {list(cal.SLOTS)} 중 하나여야 합니다")
        if calib is None:
            raise OpError("이 서버는 카메라 보정 검사를 켜지 않았어요")
        if op == "calib_check":
            return calib.check(camera)
        force = args.get("force", False)
        if not isinstance(force, bool):
            raise OpError("force 는 true 또는 false 여야 합니다")
        return calib.fit(camera, force=force)
    if op == "teleop":
        pair = args.get("pair")
        if pair not in hb.PAIRS:
            raise OpError(f"pair 는 {sorted(hb.PAIRS)} 중 하나여야 합니다")
        return _app_result(
            brain.run_app(ac.AppCommand("teleop", target=pair, on=_need_bool(args, "on")))
        )
    slot = args.get("slot")
    if slot not in hb.ARM_SLOTS:
        raise OpError(f"slot 은 {sorted(hb.ARM_SLOTS)} 중 하나여야 합니다")
    if op in ("connect_arm", "disconnect_arm"):
        return _app_result(brain.run_app(ac.AppCommand(op, target=slot)))
    # torque
    return _app_result(
        brain.run_app(ac.AppCommand("torque", target=slot, on=_need_bool(args, "on")))
    )


def _app_result(r: ac.AppResult) -> dict:
    """앱 조작 결과 → ack. msg 는 화면이 그대로 보여 줄 문장 (실패 이유 포함)."""
    return {"ok": bool(r.ok), "msg": r.say, "asking": bool(r.asking)}


def _same_origin_ws(websocket: WebSocket) -> bool:
    """브라우저가 보낸 Origin 이 이 서버 주소(Host)와 같은가. Origin 이 없으면 거절."""
    origin = websocket.headers.get("origin")
    host = websocket.headers.get("host")
    return bool(origin and host and origin == f"http://{host}")


def _cross_site(request: Request) -> bool:
    """다른 사이트가 보낸 요청인가. 브라우저는 Sec-Fetch-Site 를 붙여 준다.

    Sec-Fetch-Site 를 안 보내는 브라우저 · 웹뷰도 있으므로, Origin 이 붙어 있으면
    이 서버 주소(Host)와 같아야 한다 ("null" 포함 다르면 거절).
    Origin 이 없으면(주소창 · <img>) 받는다.
    """
    site = request.headers.get("sec-fetch-site")
    if site not in (None, "same-origin", "none"):
        return True
    origin = request.headers.get("origin")
    if origin is None:
        return False
    host = request.headers.get("host")
    return not (host and origin == f"http://{host}")


def _bad_post_origin(request: Request) -> bool:
    """POST 는 Origin 이 있어야 하고 이 서버 주소와 같아야 한다."""
    origin = request.headers.get("origin")
    host = request.headers.get("host")
    return not (origin and host and origin == f"http://{host}")


LOG_STEPS = 300  # 전체 로그로 보내는 진행 줄 수 (마지막 것부터)
LOG_TEMP_POINTS = 240  # 그래프 2 에 보내는 온도 점 수 (자리마다, 넘으면 건너뛰어 줄임)
MODEL_KEYS = ("asr", "llm", "hand", "soma_seg")  # config/devices.yaml 의 models 와 같은 이름
MODEL_TTL_S = 10.0


def read_model_status() -> dict[str, dict]:
    """AI 모델이 이 PC 에 준비됐는지 (내려받지는 않는다: 파일만 본다)."""
    out: dict[str, dict] = {}
    try:
        from app.ui import ai
    except Exception as e:
        return {k: {"ready": False, "error": f"{type(e).__name__}: {e}"} for k in MODEL_KEYS}
    for key in MODEL_KEYS:
        try:
            out[key] = {"ready": ai.model_path(key) is not None}
        except Exception as e:  # 한 모델이 실패해도 나머지는 본다
            out[key] = {"ready": False, "error": f"{type(e).__name__}: {e}"}
    return out


def encode_jpeg(rgb, quality: int = 70) -> bytes | None:
    """RGB 그림 → JPEG 바이트. 실패하면 None."""
    import cv2

    ok, buf = cv2.imencode(
        ".jpg", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), [int(cv2.IMWRITE_JPEG_QUALITY), quality]
    )
    return buf.tobytes() if ok else None


# Pico 초록 버튼을 누르면 이 코드로 끝난다 → 런처가 서버를 다시 켠다 (desktop/main.js 와 맞출 값).
# 다른 종료 코드와 겹치지 않게: 1 오류 · 2 설정 오류 · 3 PORT_BUSY (run_v2.py)
RESTART_EXIT = 75


class ScreenServer:
    """화면 서버 한 대의 상태 (두뇌 · 스레드 · 연결 수). create_app 이 만든다."""

    def __init__(
        self,
        brain: Brain,
        *,
        snapshot_hz: float = 10.0,
        tick_s: float | None = 0.2,
        mjpeg_fps: float = 10.0,
        mjpeg_max_frames: int | None = None,
        pico=None,
        model_status: Callable[[], dict] = read_model_status,
        overlay_builder=None,
        recordings_dir: Path | None = None,
        photos_dir: Path | None = None,
        exports_dir: Path | None = None,
        calib: cal.CalibMonitor | None = None,
    ):
        self.brain = brain
        self.hub = brain.hub
        self._overlay = (
            overlay_builder  # None 이면 처음 쓸 때 설정 파일로 만든다 (app.vision.overlay)
        )
        # 내려받을 곳은 녹화기가 쓰는 폴더와 같아야 한다 (녹화기가 없으면 기본 위치)
        r = getattr(brain, "recorder", None)
        recordings_dir = recordings_dir or (r.root if r else rec.RECORDINGS_DIR)
        photos_dir = photos_dir or (r.photos_dir if r else rec.PHOTOS_DIR)
        exports_dir = exports_dir or (r.root.parent / "exports" if r else rec.EXPORTS_DIR)
        self.downloads = Downloads(recordings_dir, photos_dir, exports_dir, self.overlay_builder)
        self.calib = calib  # 카메라 보정 검사 (None = 안 함)
        # 측면 영상을 마지막으로 보낸 때 (monotonic). 측면 손바닥 추론은 누가 측면 영상을 받는
        # 동안만 돈다 — 다른 탭이면 쉬게 (Codex R-F7)
        self._side_streamed = float("-inf")
        if calib is not None:
            calib.on_change = self.apply_calibration
            # 켤 때 · 다시 연결될 때 분명히 틀어졌으면 두뇌가 팔을 막는다 (결정 2-3, calib_block_mm)
            calib.block_mm = getattr(getattr(brain, "cfg", None), "calib_block_mm", None)
            brain.calib = calib
        self.pico = pico  # start() · close() · status() 가 있는 것 (Pico 비상 정지 상태, 읽기만)
        self._model_status = model_status
        self._models: dict = {}
        self._models_at = float("-inf")
        self._models_lock = threading.Lock()
        self.snapshot_hz = snapshot_hz
        self.tick_s = tick_s
        self.mjpeg_fps = mjpeg_fps
        self.mjpeg_max_frames = mjpeg_max_frames  # 시험용 (None = 끝없이)
        # 정지 · 풀기는 전용 스레드. 다른 조작이 스레드를 다 써도 정지는 바로 간다.
        self.stop_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="screen-stop")
        # 풀기는 정지와 일꾼을 나눈다 (느린 풀기가 ■ 정지를 줄 세우지 않게)
        self.release_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="screen-release")
        self.op_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="screen-op")
        # 화면이 살아 있다는 신호(beat)도 전용 스레드. 다른 조작에 밀리면 감시기가 팔을 세운다.
        self.beat_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="screen-beat")
        # 녹화 · 사진 내려받기(영상 변환 · zip)는 오래 걸리므로 따로 돌린다 (조작 · 상태와 따로)
        self.dl_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="screen-dl")
        # Ctrl+C 를 받으면 켜진다. 끝없는 미리보기(MJPEG) 응답이 이걸 보고 끝난다.
        self.closing = threading.Event()
        self.clients = 0
        self.tick_error: str | None = None
        self.tick_count = 0
        self._tick_stop = threading.Event()
        self._tick_thread: threading.Thread | None = None
        self._connect_thread: threading.Thread | None = None  # 켤 때 다 연결 (connect_at_start)
        self.connect_error: str | None = None
        self.exit_code = 0  # 서버가 끝날 때 돌려줄 종료 코드 (RESTART_EXIT = 런처가 다시 켬)
        self.uv = None  # uvicorn 서버 (make_uvicorn_server 가 넣음)

    # ---------- Pico 초록 버튼 → 앱 다시 켜기 (12/14 휘성 님과 맞춘 흐름) ----------
    RESTART_DELAY_S = 3.0  # "앱을 다시 켤게요" 를 다 말할 시간

    def ask_restart(self) -> None:
        """앱을 다시 켜는 종료 코드로 서버를 끝낸다. 다시 켜는 것은 런처(desktop/main.js)가 한다.

        끝내기 전에 ■ 정지를 한 번 더 보낸다. 새로 켠 앱은 장치를 연결만 하고 팔을 움직이지
        않는다 (tests/test_connect_at_start.py).
        """
        if self.exit_code == RESTART_EXIT or self.closing.is_set():
            return
        self.exit_code = RESTART_EXIT
        if not self.brain.hub.estop:
            self.brain.stop("pico", quiet=True)
        t = threading.Timer(self.RESTART_DELAY_S, self._exit_now)
        t.daemon = True
        t.start()

    def _exit_now(self) -> None:
        self.begin_close()
        if self.uv is not None:
            self.uv.should_exit = True

    # ---------- 두뇌 시계 ----------
    def _tick_loop(self) -> None:
        assert self.tick_s is not None
        while not self._tick_stop.wait(self.tick_s):
            try:
                if self.pico is not None and hasattr(self.brain, "pico_seen"):
                    # 비상 정지 → 앱도 정지 · 말로 안내, 초록 버튼 → 앱 다시 켜기 (Pico 는 읽기만)
                    if self.brain.pico_seen(self.pico.status()) == "restart":
                        self.ask_restart()
                self.brain.tick()
                self.tick_error = None
            except Exception as e:  # 시계가 죽으면 손 감지 정지 · 확인 시간이 멈춘다 — 계속 돈다
                self.tick_error = f"{type(e).__name__}: {e}"
            self.tick_count += 1

    def start(self) -> None:
        voice = getattr(self.brain, "voice", None)
        if voice is not None:
            voice.start()  # 귀 · 입 스레드. 마이크 · 모델이 없으면 status 에 이유만 남는다
        eyes = getattr(self.brain, "eyes_loop", None)
        if eyes is not None:
            eyes.start()  # 위 카메라 손 감지. 못 하면 두뇌가 안전 쪽(작업 막기 · 정지)으로 간다
        world = getattr(self.brain, "world_loop", None)
        if world is not None:
            world.start()  # 위 카메라 → World State. 못 하면 World State 없음 → 로봇 명령 보류
        cube = getattr(self.brain, "cube_loop", None)
        if cube is not None:
            cube.start()  # 소마 큐브 판독 (#235). 보정이 없으면 status 에 이유만 남는다
        gesture = getattr(self.brain, "gesture", None)
        if gesture is not None:
            gesture.start()  # 손짓 스레드. 카메라 · 모델이 없으면 status 에 이유만 남는다
        if self.pico is not None:
            self.pico.start()  # 실패해도 예외 없이 status().error 에 이유가 남는다
        if self.calib is not None:
            self.calib.start()  # 카메라가 연결되고 첫 화면이 오면 한 번 검사
        start_ready = getattr(self.brain, "start_ready_check", None)
        if getattr(getattr(self.brain, "cfg", None), "connect_at_start", False):
            # 켜면 장치를 다 연결한 뒤 준비 점검 (연결 중에 "연결해 주세요" 를 말하지 않게)
            self._connect_thread = threading.Thread(
                target=self._connect_at_start, args=(start_ready,), name="connect-at-start",
                daemon=True,
            )  # fmt: skip
            self._connect_thread.start()
        elif callable(start_ready):
            start_ready()  # 준비 점검: 두뇌 시계가 켠 뒤 한 번 준비 상태를 말한다 (R2)
        if self.tick_s is not None and self._tick_thread is None:
            self._tick_stop.clear()
            self._tick_thread = threading.Thread(
                target=self._tick_loop, name="brain-tick", daemon=True
            )
            self._tick_thread.start()

    def _connect_at_start(self, then: Callable[[], None] | None) -> None:
        """앱을 켤 때 장치를 다 연결한다 (config connect_at_start). "다 연결해 줘" 와 같은 길 —
        결과를 말하고 기록한다. 연결 뒤 접기는 두뇌 시계가 한다 (config start_fold). 끝나면 준비
        점검을 시작한다.
        끄기 시작한 뒤에는 연결 · 준비 점검을 하지 않는다 (hub.closed 가 남은 장치 열기를 막는다).
        """
        if self.closing.is_set():
            return
        try:
            self.brain.run_app(ac.AppCommand("connect_all"))
            self.connect_error = None
        except Exception as e:  # 연결이 깨져도 서버 · 준비 점검은 돈다 (빠진 것을 말함)
            self.connect_error = f"{type(e).__name__}: {e}"
        finally:
            if callable(then) and not self.closing.is_set():
                then()

    def begin_close(self) -> None:
        """서버를 끄기 시작한다 — 열린 미리보기 응답이 끝나 uvicorn 이 기다리지 않게.

        두뇌에도 알린다 — 끄는 중에는 로봇이 먼저 하는 움직임(쉬는 자세로 접기)을 시작하지 않는다.
        """
        self.closing.set()
        # 허브 먼저 — 켤 때 다 연결이 아직 돌면 남은 팔 · 카메라를 열지 않는다 (Codex R4 재검토 F6)
        for part in (getattr(self.brain, "hub", None), self.brain):
            close = getattr(part, "begin_close", None)
            if callable(close):
                close()

    SHUTDOWN_JOIN_S = 3.0  # 끄기 전에 이미 돌던 조작을 기다리는 시간

    def shutdown(self) -> None:
        self.begin_close()  # 이 뒤로는 새 조작을 받지 않는다 (정지 · 풀기 · beat 만)
        t, self._connect_thread = self._connect_thread, None
        if t is not None:  # 켤 때 다 연결 — 열던 장치까지만 기다린다 (그 뒤 hub.close 가 닫는다)
            t.join(timeout=self.SHUTDOWN_JOIN_S)
        # 줄 서 있던 조작은 버리고, 이미 도는 조작은 잠시 기다린다 — 그다음에 녹화기를 닫아야
        # 늦게 들어온 녹화 시작이 닫힌 뒤에 녹화를 다시 켜지 못한다
        self.op_pool.shutdown(wait=False, cancel_futures=True)
        self.dl_pool.shutdown(wait=False, cancel_futures=True)
        waiter = threading.Thread(target=self._drain_ops, daemon=True, name="screen-drain")
        waiter.start()
        waiter.join(timeout=self.SHUTDOWN_JOIN_S)
        if self.calib is not None:
            self.calib.stop()
        voice = getattr(self.brain, "voice", None)
        if voice is not None:
            voice.stop()
        eyes = getattr(self.brain, "eyes_loop", None)
        if eyes is not None:
            eyes.stop()
        world = getattr(self.brain, "world_loop", None)
        if world is not None:
            world.stop()
        cube = getattr(self.brain, "cube_loop", None)
        if cube is not None:
            cube.stop()
        gesture = getattr(self.brain, "gesture", None)
        if gesture is not None:
            gesture.stop()
        r = getattr(self.brain, "recorder", None)
        if r is not None:
            r.stop()  # 녹화 중이면 그때까지를 meta.json 과 함께 닫는다
        self._tick_stop.set()
        t, self._tick_thread = self._tick_thread, None
        if t is not None:
            t.join(timeout=2.0)
        if self.pico is not None:
            self.pico.close()
        for pool in (self.stop_pool, self.release_pool, self.beat_pool):
            pool.shutdown(wait=False)

    def _drain_ops(self) -> None:
        self.op_pool.shutdown(wait=True)
        self.dl_pool.shutdown(wait=True)

    # ---------- 상태 ----------
    def state_message(self) -> str:
        try:
            snap = self.brain.snapshot()
            world = getattr(self.brain, "world_loop", None)  # 작업대 보기: 왜 모르는지 (작업 4.4)
            snap["world"] = None if world is None else world.status()
            cube = getattr(self.brain, "cube_loop", None)  # 소마 큐브 판독 (#235)
            snap["cube"] = None if cube is None else cube.status()
            msg = {"type": "state", "snapshot": snap}
        except Exception as e:
            msg = {"type": "state_error", "error": f"{type(e).__name__}: {e}"}
        msg["server"] = {
            "clients": self.clients,
            "tick_error": self.tick_error,
            "models": self.models(),
            "pico": self.pico_status(),
            # ■ 정지를 건 횟수. 화면이 '정지 풀기' 를 누르기 시작할 때 기억했다가 같이 보낸다
            "stop_seq": int(getattr(self.hub, "stop_seq", 0) or 0),
        }
        msg["calib"] = None if self.calib is None else self.calib.status()
        msg["overlay"] = self.overlay_shapes()
        msg["overlay_side"] = self.overlay_side_shapes()
        try:
            return dumps(msg)
        except (TypeError, ValueError) as e:  # NaN 등 — 상태 소식이 끊기지 않게 이유만 보낸다
            fallback = {
                "type": "state_error",
                "error": f"snapshot 을 JSON 으로 바꾸지 못했어요: {type(e).__name__}: {e}",
                "server": msg["server"],
                "overlay": [],
            }
            return dumps(fallback)

    def apply_calibration(self, slot: str) -> None:
        """다시 맞춘 값을 앱이 바로 쓰게 한다 (재시작 없이)."""
        if slot == "side":  # 측면 H 는 측면 도움(camera_assist.side)이 켜졌을 때만 쓴다
            loop = getattr(self.brain, "world_loop", None)
            reload_side = getattr(loop, "reload_side", None)
            if reload_side is not None:
                reload_side()
        if slot != "top":
            return
        # 손 구역 판단 (안전) → 작업대 보기 → 화면 도형
        reload_judge = getattr(self.brain, "reload_hand_judge", None)
        if reload_judge is not None:
            reload_judge()
        reload_world = getattr(getattr(self.brain, "world_loop", None), "reload_calib", None)
        if reload_world is not None:
            reload_world()
        H, size = self.calib.top_h()
        if H is not None and size is not None:
            from app.vision import overlay

            self._overlay = overlay.default_builder((H, size))

    def overlay_builder(self):
        """도형 만드는 것. 처음 쓸 때 설정 파일로 만든다 (보정이 없으면 안내 글만 그리는 빌더)."""
        if self._overlay is None:
            from app.vision import overlay

            cal_h = None
            if self.calib is not None:  # 이 PC 에서 다시 맞춘 값이 있으면 그 값으로
                H, size = self.calib.top_h()
                cal_h = None if H is None or size is None else (H, size)
            self._overlay = overlay.default_builder(cal_h)
        return self._overlay

    def overlay_shapes(self) -> list[dict]:
        """위 카메라 화면에 겹쳐 그릴 도형 (손 · 구역 · 칸 + 다음 큐브 조각 자리).
        실패해도 상태 소식은 계속 간다."""
        try:
            builder = self.overlay_builder()
            try:
                world = self.brain.parts.world_state()  # World State 병합 전에는 None
            except Exception:
                world = None
            try:  # 손바닥 모델 윤곽 (화면용). 없거나 깨지면 예전처럼 손 원만
                palms = self.brain.palm_view()
                palms = palms if isinstance(palms, list) else None
            except Exception:
                palms = None
            shapes = builder.shapes(hands=list(self.brain.hands), world=world, palms=palms)
        except Exception as e:
            shapes = [_warn_note(f"겹쳐 그리기 오류: {type(e).__name__}", 0.05)]
        return shapes + self.cube_shapes()

    def cube_shapes(self) -> list[dict]:
        """소마 큐브 다음 조각 자리 (#235 PR-C). 실패하면 안내 글 하나만 (다른 도형은 그대로)."""
        overlay = getattr(getattr(self.brain, "cube_loop", None), "overlay", None)
        if not callable(overlay):
            return []
        try:
            return list(overlay())
        except Exception as e:
            return [_warn_note(f"큐브 자리 그리기 오류: {type(e).__name__}", 0.12)]

    def overlay_side_shapes(self) -> list[dict]:
        """측면 카메라에 겹쳐 그릴 손바닥 모델 손 (화면용, 판단 없음). 없거나 깨지면 [].

        측면 영상을 SIDE_VIEW_S 안에 보낸 적이 없으면 (아무도 측면을 안 봄) 부르지 않는다 —
        palm_side_view 를 부르지 않으면 측면 추론 스레드가 쉰다."""
        if time.monotonic() - self._side_streamed > SIDE_VIEW_S:
            return []
        try:
            got = self.brain.palm_side_view()
            if not (isinstance(got, tuple) and len(got) == 2 and isinstance(got[0], list)):
                return []
            from app.vision import overlay

            return overlay.side_shapes(got[0], got[1])
        except Exception:
            return []

    def models(self) -> dict:
        """AI 모델 준비 상태. 파일 확인이라 10초마다만 다시 본다."""
        with self._models_lock:
            if time.monotonic() - self._models_at >= MODEL_TTL_S:
                try:
                    self._models = self._model_status()
                except Exception as e:
                    self._models = {"error": f"{type(e).__name__}: {e}"}
                self._models_at = time.monotonic()
            return self._models

    def pico_status(self) -> dict | None:
        if self.pico is None:
            return None
        try:
            st = self.pico.status()
            return {
                "connected": st.connected,
                "port": st.port,
                "state": st.state,
                "reasons": list(st.reasons),
                "estop_open": st.estop_open,
                "phase": getattr(st, "phase", "?"),
                "error": st.error,
            }
        except Exception as e:
            return {"connected": False, "state": "?", "error": f"{type(e).__name__}: {e}"}

    # ---------- 조작 ----------
    SAFE_WHILE_CLOSING = ("stop", "release", "beat")

    async def run_op(self, op: str, args: dict, alive: Callable[[], bool] | None = None) -> dict:
        """alive: 이 조작을 보낸 연결이 아직 있는가 (끊긴 연결의 뒤늦은 beat 는 하지 않는다)."""
        if self.closing.is_set() and op not in self.SAFE_WHILE_CLOSING:
            return {"ok": False, "error": "서버를 끄는 중이에요"}
        stop_seen = None
        if op == "stop":
            pool = self.stop_pool
        elif op == "release":
            pool = self.release_pool
            done = self.hub.stop_done_seq  # 끝낸 횟수를 먼저 읽는다 (hub.release_all 과 같은 순서)
            stop_seen = self.hub.stop_seq  # 받아들인 순간 — 그 뒤 정지가 있었으면 풀지 않는다
            # 화면이 풀기를 누르기 시작할 때 본 정지 번호(stop_seq)를 같이 보낸다. 그 사이 다른 곳
            # (다른 창 · 음성)에서 새 정지가 걸렸으면, 옛 입력으로 새 정지를 풀지 않는다.
            # Pico 정지는 이 번호를 올리지 않아 여기서 못 막는다 (서보에 직접 멈춤을 쓰는 별도 길).
            # 번호는 꼭 있어야 한다 — 번호를 모르는 낡은 화면은 새 정지를 본 적이 있는지 알 수 없다.
            want = args.get("stop_seq") if isinstance(args, dict) else None
            if want is None:
                return {
                    "ok": False,
                    "msg": "화면이 오래되어 정지를 풀 수 없어요. 새로고침(F5)한 뒤 다시 풀어요",
                }
            if isinstance(want, bool) or not isinstance(want, int):
                return {"ok": False, "error": "stop_seq 는 정수여야 합니다"}
            if want != stop_seen:
                return {
                    "ok": False,
                    "msg": "누르는 사이 정지가 다시 걸렸어요. 팔 주변을 확인하고 다시 풀어요",
                }
            if stop_seen != done:  # 정지를 보내는 중에 받은 풀기는 정지가 끝난 뒤에도 풀지 않는다
                return {
                    "ok": False,
                    "msg": "정지 명령을 보내는 중입니다. 끝난 뒤 다시 풀어 주세요",
                }
        elif op == "beat":
            pool = self.beat_pool
        elif op == "finish":  # 줄 서 있는 사이 ■ 정지가 있었으면, 풀린 뒤에도 시작하지 않는다
            pool, stop_seen = self.op_pool, self.hub.stop_seq
        else:
            pool = self.op_pool

        def work() -> dict:
            if op == "beat" and alive is not None and not alive():
                return {"ok": False, "error": "연결이 끊겼어요"}
            if self.closing.is_set() and op not in self.SAFE_WHILE_CLOSING:
                return {"ok": False, "error": "서버를 끄는 중이에요"}
            return run_op(self.brain, op, args, stop_seen=stop_seen, calib=self.calib)

        loop = asyncio.get_running_loop()
        try:
            res = await loop.run_in_executor(pool, work)
        except OpError as e:
            return {"ok": False, "error": str(e)}
        except RuntimeError as e:  # 끄는 중에 풀이 닫혔다
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}
        except Exception as e:  # 장치 · 두뇌 오류 — 서버는 계속 돈다
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}
        return res

    # ---------- HTTP ----------
    async def index(self, request: Request) -> Response:
        if _cross_site(request):
            return Response("다른 사이트에서는 열 수 없어요", status_code=403)
        return FileResponse(STATIC_DIR / "index.html", media_type="text/html; charset=utf-8")

    async def health(self, request: Request) -> Response:
        if _cross_site(request):
            return Response("다른 사이트에서는 열 수 없어요", status_code=403)
        return JSONResponse({"ok": True, "host": HOST})

    async def post_stop(self, request: Request) -> Response:
        """■ 정지의 HTTP 길 — WebSocket 이 안 될 때도 정지는 된다."""
        if _cross_site(request) or _bad_post_origin(request):
            return JSONResponse({"ok": False, "error": "같은 화면에서만 보낼 수 있어요"}, 403)
        return JSONResponse(await self.run_op("stop", {}))

    def log_data(self) -> dict:
        """기록 · 그래프 탭 자료. 쌓인 값만 담는다 — 없는 값은 None 이라 화면이 빈칸으로 둔다."""
        log = self.brain.log
        now = self.brain.clock()
        temps = {}
        for slot, pts in log.temps().items():
            if len(pts) > LOG_TEMP_POINTS:
                step = -(-len(pts) // LOG_TEMP_POINTS)
                pts = pts[::-1][::step][::-1]  # 가장 새 점은 늘 남긴다
            temps[slot] = [
                {"ago_s": round(now - p["t"], 1), "max": p["max"], "temps": p["temps"]} for p in pts
            ]
        return {
            "events": log.events(),
            "steps": log.steps(last=LOG_STEPS),
            "stage_times": log.stage_times(),
            "temps": temps,
            "write_error": log.write_error,
            "to_file": log.log_dir is not None,
        }

    async def api_log(self, request: Request) -> Response:
        if _cross_site(request):
            return Response("다른 사이트에서는 열 수 없어요", status_code=403)
        loop = asyncio.get_running_loop()
        try:  # 기록 읽기가 느려도 이벤트 루프(정지 · beat 받기)를 막지 않게 스레드에서
            text = await loop.run_in_executor(self.op_pool, lambda: dumps(self.log_data()))
            return Response(text, media_type="application/json")
        except Exception as e:  # 기록 때문에 서버가 죽지 않게
            return JSONResponse({"error": f"{type(e).__name__}: {e}"}, status_code=500)

    async def api_calibration(self, request: Request) -> Response:
        """보정 기록 (최근 20줄, 새 것 위)."""
        if _cross_site(request):
            return Response("다른 사이트에서는 열 수 없어요", status_code=403)
        if self.calib is None:
            return JSONResponse({"rows": []})
        loop = asyncio.get_running_loop()
        try:
            rows = await loop.run_in_executor(self.op_pool, self.calib.history)
            return Response(dumps({"rows": rows}), media_type="application/json")
        except Exception as e:
            return JSONResponse({"error": f"{type(e).__name__}: {e}"}, status_code=500)

    # ---------- 녹화 · 사진 내려받기 (작업 2.10) ----------
    async def _download(self, request: Request, make: Callable[[], Path], media: str):
        """파일을 만들어(그림 넣기는 오래 걸려 스레드에서) 내려받게 한다."""
        if _cross_site(request):
            return Response("다른 사이트에서는 열 수 없어요", status_code=403)
        loop = asyncio.get_running_loop()
        try:
            path = await loop.run_in_executor(self.dl_pool, make)
        except DownloadError as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=e.status)
        except Exception as e:  # 그림 넣기 오류로 서버가 죽지 않게
            return JSONResponse({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
        return FileResponse(
            path, media_type=media, filename=path.name, headers={"Cache-Control": "no-store"}
        )

    async def api_recordings(self, request: Request) -> Response:
        if _cross_site(request):
            return Response("다른 사이트에서는 열 수 없어요", status_code=403)
        loop = asyncio.get_running_loop()
        recs = await loop.run_in_executor(self.dl_pool, self.downloads.list_recordings)
        photos = await loop.run_in_executor(self.dl_pool, self.downloads.list_photos)
        return JSONResponse({"recordings": recs, "photos": photos})

    async def dl_recording_zip(self, request: Request) -> Response:
        name = request.path_params["name"]
        return await self._download(
            request, lambda: self.downloads.original_zip(name), "application/zip"
        )

    async def dl_recording_overlay(self, request: Request) -> Response:
        name = request.path_params["name"]
        return await self._download(
            request, lambda: self.downloads.overlay_video(name), "video/mp4"
        )

    async def dl_photo(self, request: Request) -> Response:
        name, kind = request.path_params["name"], request.path_params["kind"]
        makers = {
            "original.png": (self.downloads.photo_original, "image/png"),
            "original.json": (self.downloads.photo_json, "application/json"),
            "overlay.png": (self.downloads.overlay_photo, "image/png"),
        }
        if kind not in makers:
            return Response("없는 파일이에요", status_code=404)
        fn, media = makers[kind]
        return await self._download(request, lambda: fn(name), media)

    async def camera(self, request: Request) -> Response:
        if _cross_site(request):
            return Response("다른 사이트에서는 열 수 없어요", status_code=403)
        slot = request.path_params["slot"]
        if slot not in hb.CAM_SLOTS:
            return Response("없는 카메라 자리예요", status_code=404)
        if self.hub.cam(slot) is None:
            return Response("카메라가 연결돼 있지 않아요", status_code=503)
        return StreamingResponse(
            self._mjpeg(slot),
            media_type=f"multipart/x-mixed-replace; boundary={MJPEG_BOUNDARY}",
            headers={"Cache-Control": "no-store"},
        )

    async def _mjpeg(self, slot: str):
        loop = asyncio.get_running_loop()
        period = 1.0 / self.mjpeg_fps
        last_t = None
        sent = 0
        while self.hub.cam(slot) is not None and not self.closing.is_set():
            rgb, _ = self.hub.frame(slot)
            t = self.hub.frame_time(slot)
            if rgb is not None and t != last_t:
                last_t = t
                jpg = await loop.run_in_executor(self.op_pool, encode_jpeg, rgb)
                if jpg:
                    yield (
                        (
                            f"--{MJPEG_BOUNDARY}\r\nContent-Type: image/jpeg\r\n"
                            f"Content-Length: {len(jpg)}\r\n\r\n"
                        ).encode()
                        + jpg
                        + b"\r\n"
                    )
                    if slot == "side":  # 영상을 실제로 보낸 뒤에만 '보는 중' (Codex R-F7)
                        self._side_streamed = time.monotonic()
                    sent += 1
                    if self.mjpeg_max_frames is not None and sent >= self.mjpeg_max_frames:
                        return
            await asyncio.sleep(period)

    # ---------- WebSocket ----------
    async def ws(self, websocket: WebSocket) -> None:
        if not _same_origin_ws(websocket):
            await websocket.close(code=1008)  # 정책 위반: 같은 화면에서 온 연결만
            return
        await websocket.accept()
        send_lock = asyncio.Lock()
        pending: set[asyncio.Task] = set()
        open_ = [True]  # 이 연결이 열려 있는가 (끊긴 뒤의 뒤늦은 beat 를 거르려고)
        self.clients += 1

        async def send(text: str) -> None:
            async with send_lock:
                await websocket.send_text(text)

        async def push_state() -> None:
            loop = asyncio.get_running_loop()
            period = 1.0 / self.snapshot_hz
            while True:
                try:
                    text = await loop.run_in_executor(self.op_pool, self.state_message)
                except RuntimeError:  # 끄는 중 — 풀이 닫혔다
                    return
                await send(text)
                await asyncio.sleep(period)

        async def handle(raw: str) -> None:
            op_id = op = None
            try:
                msg = json.loads(raw)
                if not isinstance(msg, dict):
                    raise OpError("조작은 {op, args, id} 모양이어야 합니다")
                op_id = msg.get("id")
                op = msg.get("op")
                args = msg.get("args") or {}
                if not isinstance(op, str) or not isinstance(args, dict):
                    op = None
                    raise OpError("op 는 글자, args 는 묶음이어야 합니다")
                res = await self.run_op(op, args, alive=lambda: open_[0])
            except (json.JSONDecodeError, OpError) as e:
                res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            try:
                await send(dumps({"type": "ack", "id": op_id, "op": op, **res}))
            except Exception:  # 화면이 이미 떠났다 — 조작은 이미 실행됐다
                pass

        pusher = asyncio.create_task(push_state())
        try:
            while True:
                raw = await websocket.receive_text()
                if len(raw.encode("utf-8")) > MAX_MESSAGE_BYTES:
                    await websocket.close(code=1009)  # 메시지가 너무 큼
                    break
                # 오래 걸리는 조작이 뒤에 오는 ■ 정지를 막지 않게, 조작마다 따로 돌린다
                task = asyncio.create_task(handle(raw))
                pending.add(task)
                task.add_done_callback(pending.discard)
        except WebSocketDisconnect:
            pass
        finally:
            open_[0] = False
            self.clients -= 1
            pusher.cancel()
            # 이미 시작한 조작(특히 정지)은 연결이 끊겨도 끝까지 간다 — 취소하지 않는다

    # ---------- 화면 마이크 (작업 3.4, voice.mic_source: browser) ----------
    async def ws_mic(self, websocket: WebSocket) -> None:
        """화면이 보낸 16 kHz · 16비트 · 모노 소리를 귀(BrowserMic)에 넣는다.

        같은 화면(Origin = Host)에서 온 연결만, 귀가 화면 마이크를 쓸 때만 받는다.
        소리는 저장하지 않는다.
        """
        mic = getattr(getattr(self.brain, "voice", None), "browser_mic", None)
        if mic is None or not _same_origin_ws(websocket):
            await websocket.close(code=1008)
            return
        await websocket.accept()
        mic.senders += 1
        try:
            while True:
                msg = await websocket.receive()
                if msg["type"] == "websocket.disconnect":
                    break
                data = msg.get("bytes")
                if data is None:
                    continue  # 글자는 받지 않는다
                if len(data) > MAX_MIC_BYTES:
                    await websocket.close(code=1009)
                    break
                if len(data) % 2:
                    await websocket.close(code=1003)  # 16비트가 아니다
                    break
                mic.push(data)
        except WebSocketDisconnect:
            pass
        finally:
            mic.senders -= 1


class _SecurityHeaders:
    """모든 응답에 붙이는 머리말: 저장 금지 · 형식 추측 금지 · 액자 금지 · 같은 곳 연결만."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                existing = {k.lower() for k, _ in headers}
                extra = {
                    b"x-content-type-options": b"nosniff",
                    b"x-frame-options": b"DENY",
                    b"content-security-policy": (
                        b"default-src 'self'; img-src 'self' data: blob:; "
                        b"style-src 'self'; script-src 'self'; connect-src 'self' ws:"
                    ),
                }
                if b"cache-control" not in existing:
                    extra[b"cache-control"] = b"no-store"
                headers += [(k, v) for k, v in extra.items() if k not in existing]
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_wrapper)


def create_app(
    brain: Brain,
    cfg: V2Config | None = None,
    *,
    snapshot_hz: float = 10.0,
    tick_s: float | None = 0.2,
    mjpeg_fps: float = 10.0,
    mjpeg_max_frames: int | None = None,
    pico=None,
    model_status: Callable[[], dict] = read_model_status,
    overlay_builder=None,
    recordings_dir: Path | None = None,
    photos_dir: Path | None = None,
    exports_dir: Path | None = None,
    calib: cal.CalibMonitor | None = None,
) -> Starlette:
    """화면 서버 앱. `app.state.server` 로 ScreenServer 를 꺼낼 수 있다 (시험용).

    tick_s: 두뇌 시계 주기. None 이면 시계 스레드를 만들지 않는다 (시험이 직접 부름).
    """
    server = ScreenServer(
        brain,
        snapshot_hz=snapshot_hz,
        tick_s=tick_s,
        mjpeg_fps=mjpeg_fps,
        mjpeg_max_frames=mjpeg_max_frames,
        pico=pico,
        model_status=model_status,
        overlay_builder=overlay_builder,
        recordings_dir=recordings_dir,
        photos_dir=photos_dir,
        exports_dir=exports_dir,
        calib=calib,
    )

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def lifespan(_app):
        server.start()
        try:
            yield
        finally:
            server.shutdown()

    app = Starlette(
        routes=[
            Route("/", server.index),
            Route("/api/health", server.health),
            Route("/api/stop", server.post_stop, methods=["POST"]),
            Route("/api/log", server.api_log),
            Route("/api/recordings", server.api_recordings),
            Route("/api/calibration", server.api_calibration),
            Route("/api/recordings/{name}/original.zip", server.dl_recording_zip),
            Route("/api/recordings/{name}/overlay.mp4", server.dl_recording_overlay),
            Route("/api/photos/{name}/{kind}", server.dl_photo),
            Route("/cam/{slot}.mjpg", server.camera),
            WebSocketRoute("/ws", server.ws),
            WebSocketRoute("/ws/mic", server.ws_mic),
            Mount("/static", StaticFiles(directory=STATIC_DIR), name="static"),
        ],
        middleware=[
            Middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS),
            Middleware(_SecurityHeaders),
        ],
        lifespan=lifespan,
    )
    app.state.server = server
    app.state.cfg = cfg
    return app


def uvicorn_config(app: Starlette, cfg: V2Config):
    """uvicorn 설정. 주소는 늘 127.0.0.1 이다 (cfg.host 가 달라도 쓰지 않는다)."""
    import uvicorn

    return uvicorn.Config(
        app,
        host=HOST,
        port=cfg.port,
        log_level="warning",
        ws_max_size=65536,
        # 열린 연결을 끝없이 기다리지 않는다 — 그 뒤에 장치 · 녹화 마감이 돌아야 한다
        timeout_graceful_shutdown=SHUTDOWN_GRACE_S,
    )


def make_uvicorn_server(app: Starlette, cfg: V2Config):
    """uvicorn 서버. Ctrl+C 를 받으면 먼저 미리보기 응답을 끝내게 한다."""
    import uvicorn

    screen: ScreenServer = app.state.server

    class _Server(uvicorn.Server):
        def handle_exit(self, sig, frame) -> None:
            screen.begin_close()
            super().handle_exit(sig, frame)

    uv = _Server(uvicorn_config(app, cfg))
    screen.uv = uv  # Pico 초록 버튼으로 끝낼 때 쓴다 (ask_restart)
    return uv


def serve(brain: Brain, cfg: V2Config, **kw: Any) -> int:
    """화면 서버를 띄운다 (끝날 때까지 돌아오지 않는다). 종료 코드를 돌려준다."""
    app = create_app(brain, cfg, **kw)
    make_uvicorn_server(app, cfg).run()
    return app.state.server.exit_code


__all__ = [
    "ALLOWED_HOSTS",
    "OPS",
    "OpError",
    "ScreenServer",
    "create_app",
    "encode_jpeg",
    "make_uvicorn_server",
    "read_model_status",
    "run_op",
    "serve",
    "uvicorn_config",
]
