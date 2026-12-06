"""Pico 비상 정지 브리지의 상태(연결 · 정지 · 이유)를 읽기만 한다.

- 원본 `firmware/pico_estop/tools/pico_link.py` 를 복사하지 않고 파일 경로에서 불러 쓴다.
  줄 해석 규칙(`parse_line` 등)은 원본 한 곳에서만 고친다.
- 정지(`stop`) · heartbeat(`set_heartbeat`) · 풀기 등 Pico 에 명령을 보내는 일은 하지 않는다.
  링크의 `start()` · `close()` 와, 원본 poller 가 스스로 보내는 상태 묻기만 허용한다.
  heartbeat 를 켤지는 비상 정지 담당(#13)이 정한다.
"""

from __future__ import annotations

import importlib.util
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path

LINK_PATH = (
    Path(__file__).resolve().parents[2] / "firmware" / "pico_estop" / "tools" / "pico_link.py"
)
_MODULE_NAME = "hanbang_v2_pico_link"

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
    error: str = ""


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
        try:
            link.close()
        except Exception as error:
            self._error = f"Pico 닫기 실패: {error}"

    def status(self) -> PicoStatus:
        link = self._link
        if link is None:
            return PicoStatus(error=self._error)
        try:
            state = link.state
            pins = state.pins
            return PicoStatus(
                connected=bool(state.connected),
                port=state.port,
                state=state.state,
                reasons=list(state.reasons),
                estop_open=pins.get("estop_open") if pins else None,
                error=state.error,
            )
        except Exception as error:
            return PicoStatus(error=f"Pico 상태 읽기 실패: {error}")


class MockPico:
    """장치 없이 PicoMonitor 와 같은 status() 를 돌려준다 (화면 --mock 용)."""

    def __init__(self, state: str = "RUN", connected: bool = True):
        self._connected = connected
        self._state = state
        self._reasons: list[str] = []

    def set_state(self, state: str, reasons: list[str] | None = None) -> None:
        self._state = state
        self._reasons = list(reasons or [])

    def start(self) -> None:
        pass

    def close(self) -> None:
        pass

    def status(self) -> PicoStatus:
        return PicoStatus(
            connected=self._connected,
            state=self._state,
            reasons=list(self._reasons),
        )
