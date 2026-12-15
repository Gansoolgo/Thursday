"""Pico 비상 정지 브리지의 상태(연결 · 정지 · 이유)를 읽기만 한다.

- 원본 `firmware/pico_estop/tools/pico_link.py` 를 복사하지 않고 파일 경로에서 불러 쓴다.
  줄 해석 규칙(`parse_line` 등)은 원본 한 곳에서만 고친다.
- 정지(`stop`) · heartbeat(`set_heartbeat`) · 풀기 등 Pico 에 명령을 보내는 일은 하지 않는다.
  링크의 `start()` · `close()` 와, 원본 poller 가 스스로 보내는 상태 묻기만 허용한다.
  heartbeat 를 켤지는 비상 정지 담당(#13)이 정한다.
"""

from __future__ import annotations

import contextlib
import importlib.util
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

LINK_PATH = (
    Path(__file__).resolve().parents[2] / "firmware" / "pico_estop" / "tools" / "pico_link.py"
)
_MODULE_NAME = "hanbang_v2_pico_link"

READER_DEAD = "Pico 읽기가 멈춰서 다시 시작했어요 (상태를 알 수 없음)"
RESTART_WAIT_S = 2.0  # 읽기 스레드가 죽었을 때 다시 시작하기까지 최소 간격
JOIN_WAIT_S = 3.0  # 닫을 때 링크 스레드가 끝나기를 기다리는 최대 시간

_module_lock = threading.Lock()
_module_cache = None


@dataclass
class PicoStatus:
    """화면이 보는 Pico 상태."""

    connected: bool = False
    port: str | None = None
    state: str = "?"  # "RUN" | "STOP" | "?"
    reasons: list[str] = field(default_factory=list)
    estop_open: bool | None = None  # 비상 정지 버튼이 눌려 회로가 열림
    # STOP 중 원인이 모두 사라져 풀기(재시작) 버튼만 누르면 되나 (#273 새 펌웨어, 옛것은 None)
    ready: bool | None = None
    error: str = ""
    # 풀기(재시작) 버튼을 눌렀지만 Pico 가 거절한 횟수와 마지막 까닭 (RELEASE_BLOCKED, 12/14)
    blocked: int = 0
    blocked_reasons: list[str] = field(default_factory=list)
    # 정지 3가지 상태 (#273 LinkState.phase 와 같은 값): "pressed" 비상 정지 눌림 ·
    # "waiting_restart" 버튼은 풀렸고 초록(재시작) 버튼 기다림 · "run" · "?" 연결 끊김 · 모름
    phase: str = "?"


def phase_of(connected: bool, state: str, ready: bool | None, estop_open: bool | None) -> str:
    """정지 3가지 상태. 옛 펌웨어(ready 없음)는 비상 정지 버튼 핀으로 대신 본다 (#273 과 같음)."""
    if not connected:
        return "?"
    if state == "RUN":
        return "run"
    if state != "STOP":
        return "?"
    if ready is None and estop_open is not None:
        ready = not estop_open
    if ready is None:
        return "?"
    return "waiting_restart" if ready else "pressed"


def load_link_module():
    """원본 pico_link 모듈을 저장소 안 경로에서 불러온다. 한 번만 불러 두고 다시 쓴다.

    파일이 없거나 불러오기에 실패하면 OSError 를 던진다 (부르는 쪽이 잡는다).
    `sys.path` 는 바꾸지 않는다.
    """
    global _module_cache
    with _module_lock:
        if _module_cache is not None:
            return _module_cache
        path = Path(LINK_PATH)
        if not path.is_file():
            raise OSError(f"Pico 원본 파일이 없음: {path}")
        spec = importlib.util.spec_from_file_location(_MODULE_NAME, path)
        if spec is None or spec.loader is None:
            raise OSError(f"Pico 원본 파일을 불러올 수 없음: {path}")
        module = importlib.util.module_from_spec(spec)
        # dataclass 가 문자열 타입 표기를 풀 때 sys.modules 에서 모듈을 찾는다
        previous = sys.modules.get(_MODULE_NAME)
        sys.modules[_MODULE_NAME] = module
        try:
            spec.loader.exec_module(module)
        except Exception as error:
            # 실패하면 이미 불러 두었던 항목은 되돌리고, 없었으면 지운다
            if previous is not None:
                sys.modules[_MODULE_NAME] = previous
            else:
                sys.modules.pop(_MODULE_NAME, None)
            raise OSError(f"Pico 원본 파일 불러오기 실패: {error}") from error
        _module_cache = module
        return module


class PicoMonitor:
    """Pico 제어 포트 링크의 상태를 읽기만 한다. 명령은 보내지 않는다."""

    def __init__(self, port: str | None = None, poll_s: float = 0.5, link_factory=None):
        self.port = port
        self.poll_s = poll_s
        self._link_factory = link_factory
        self._link = None
        self._error = ""
        self._restarted_at = -RESTART_WAIT_S
        self._mask = None  # 끊겼다 다시 붙은 뒤 새 응답이 오기 전까지 가릴 이전 값 (reasons, pins)
        self._blocked = 0  # 풀기 거절 (RELEASE_BLOCKED) 횟수 — 말로 안내하려고 센다
        self._blocked_reasons: list[str] = []
        self._lock = threading.Lock()

    def start(self) -> None:
        """링크를 만들어 시작한다. 실패해도 예외 없이 status().error 에 이유를 둔다."""
        with self._lock:
            if self._link is not None:
                return
            try:
                factory = self._link_factory
                if factory is None:
                    factory = load_link_module().PicoLink
                link = factory(port=self.port, poll_s=self.poll_s)
                link.start()
            except Exception as error:
                self._error = f"Pico 연결 시작 실패: {error}"
                return
            self._link = link
            self._error = ""

    def close(self) -> None:
        with self._lock:
            link, self._link = self._link, None
        if link is None:
            return
        error = _close_link(link)
        if error:
            self._error = error

    def status(self) -> PicoStatus:
        link = self._link
        if link is None:
            return PicoStatus(error=self._error)
        try:
            if not _reader_alive(link):
                # 읽기 스레드가 죽으면 마지막 값을 현재처럼 보이지 않게 "모름"으로 알린다
                self._restart(link)
                return PicoStatus(error=self._error or READER_DEAD)
            state = link.state
            connected = bool(state.connected)
            self._note_disconnects(link, state, connected)
            known, pins_known = True, True
            if connected and self._mask is not None:
                # 다시 붙은 직후: 새 응답이 오기 전의 RUN · STOP 은 지금 값이 아니다
                known = state.reasons is not self._mask[0]
                pins_known = state.pins is not self._mask[1]
                if known and pins_known:
                    self._mask = None
            pins = state.pins if connected and pins_known else None
            return PicoStatus(
                connected=connected,
                port=state.port,
                # 끊긴 Pico 의 마지막 RUN · STOP 은 지금 상태가 아니다
                state=state.state if connected and known else "?",
                reasons=list(state.reasons) if connected and known else [],
                estop_open=pins.get("estop_open") if pins else None,
                ready=getattr(state, "ready", None) if connected and known else None,
                error=state.error,
                phase=phase_of(
                    connected,
                    state.state if connected and known else "?",
                    getattr(state, "ready", None) if connected and known else None,
                    pins.get("estop_open") if pins else None,
                ),
                blocked=self._blocked,
                blocked_reasons=list(self._blocked_reasons),
            )
        except Exception as error:
            return PicoStatus(error=f"Pico 상태 읽기 실패: {error}")

    def _note_disconnects(self, link, state, connected: bool) -> None:
        """끊긴 적이 있으면 그때의 값을 기억해 둔다 (짧게 끊긴 것도 이벤트로 알아본다)."""
        saw = not connected
        events = getattr(link, "events", None)
        if events is not None:
            try:
                while True:
                    ev = events.get_nowait()
                    if isinstance(ev, dict) and ev.get("kind") == "disconnected":
                        saw = True
                    elif isinstance(ev, dict) and ev.get("kind") == "release_blocked":
                        self._blocked += 1
                        self._blocked_reasons = list(ev.get("reasons") or [])
            except Exception:  # queue.Empty — 다 읽었다 (큐가 쌓이기만 하지 않게 비운다)
                pass
        if saw:
            self._mask = (state.reasons, state.pins)

    def _restart(self, dead) -> None:
        with self._lock:
            if self._link is not dead:
                return
            now = time.monotonic()
            if now - self._restarted_at < RESTART_WAIT_S:
                return
            self._restarted_at = now
            self._link = None
        _close_link(dead)
        self.start()  # 실패하면 start 가 이유를 _error 에 남긴다


def _reader_alive(link) -> bool:
    """원본 링크의 읽기 스레드(첫 번째)가 살아 있나. 스레드 표 없는 가짜는 살아 있다고 본다."""
    threads = getattr(link, "_threads", None)
    if not threads:
        return True
    return bool(threads[0].is_alive())


def _close_link(link) -> str:
    """링크를 닫고 스레드가 끝나기를 기다린 뒤 한 번 더 닫는다 (실패하면 이유 문장).

    원본은 닫는 순간 포트를 여는 중이면 늦게 열린 포트를 정리하지 못한다.
    스레드가 끝난 뒤 다시 닫아 그 포트도 놓아 준다.
    """
    error = ""
    try:
        link.close()
    except Exception as e:
        error = f"Pico 닫기 실패: {e}"
    deadline = time.monotonic() + JOIN_WAIT_S
    for thread in list(getattr(link, "_threads", None) or []):
        thread.join(timeout=max(0.0, deadline - time.monotonic()))
    try:
        link.close()
    except Exception as e:
        error = error or f"Pico 닫기 실패: {e}"
    late = [t for t in getattr(link, "_threads", None) or [] if t.is_alive()]
    if late:
        # 기다리는 한도를 넘겨 포트를 여는 중인 스레드도 끝나면 그 포트를 닫는다
        threading.Thread(target=_close_when_done, args=(link, late), daemon=True).start()
    return error


def _close_when_done(link, threads) -> None:
    for thread in threads:
        thread.join()
    with contextlib.suppress(Exception):
        link.close()


class MockPico:
    """장치 없이 PicoMonitor 와 같은 status() 를 돌려준다 (화면 --mock 용)."""

    def __init__(self, state: str = "RUN", connected: bool = True):
        self._connected = connected
        self._state = state
        self._reasons: list[str] = []
        self._open: bool | None = None
        self._ready: bool | None = None
        self._blocked = 0
        self._blocked_reasons: list[str] = []

    def set_state(self, state: str, reasons: list[str] | None = None) -> None:
        self._state = state
        self._reasons = list(reasons or [])

    def set_button(self, estop_open: bool | None) -> None:
        """비상 정지 버튼 핀 (True = 눌림 · 열림, False = 돌려 올림)."""
        self._open = estop_open

    def set_ready(self, ready: bool | None) -> None:
        """새 펌웨어의 ready (True = 재시작 버튼만 누르면 됨)."""
        self._ready = ready

    def block(self, reasons: list[str]) -> None:
        """풀기 버튼을 눌렀는데 Pico 가 거절함 (RELEASE_BLOCKED)."""
        self._blocked += 1
        self._blocked_reasons = list(reasons)

    def start(self) -> None:
        pass

    def close(self) -> None:
        pass

    def status(self) -> PicoStatus:
        return PicoStatus(
            connected=self._connected,
            state=self._state,
            reasons=list(self._reasons),
            estop_open=self._open,
            ready=self._ready,
            phase=phase_of(self._connected, self._state, self._ready, self._open),
            blocked=self._blocked,
            blocked_reasons=list(self._blocked_reasons),
        )
