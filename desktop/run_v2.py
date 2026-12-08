"""런처가 화면 서버를 켜는 얇은 껍데기: python run_v2.py <저장소 폴더> [서버 인자...]

- 켜기 전에 포트가 비었는지 본다 (이미 켜진 다른 화면에 창이 붙지 않게).
- 서버가 포트를 잡은 뒤에 `THURSDAY_PORT=<번호>` 한 줄로 런처에게 알린다.
  (다른 프로그램의 서버에 창이 붙지 않게)
- 런처가 stdin 을 닫거나(창 닫기) 런처가 죽으면 ■ 정지를 보낸 뒤 Ctrl+C 와 같은 길로 끝낸다.
- 설정에 voice 가 있으면 앱 목소리를 바꿔 끼운다 (thursday_voice.py).
저장소 코드는 고치지 않는다.
"""

from __future__ import annotations

import contextlib
import ctypes
import http.client
import json
import os
import signal
import socket
import sys
import threading
import time
from pathlib import Path

PORT_BUSY = 3  # 런처와 맞춘 종료 코드
FILE_TYPE_PIPE = 3
STOP_TIMEOUT_S = 5.0
ready_port: int | None = None  # 우리 서버가 실제로 잡은 포트


def watch_launcher() -> None:
    """런처 쪽 파이프가 닫히면 ■ 정지를 보내고 SIGINT.

    stdin 을 read() 로 막고 기다리면 Windows 에서 다른 스레드의 DLL 불러오기가 멈출 수 있어
    PeekNamedPipe 로 살핀다.
    """
    import msvcrt  # Windows 전용

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = ctypes.c_void_p(msvcrt.get_osfhandle(0))
    if k32.GetFileType(handle) != FILE_TYPE_PIPE:
        return  # 터미널에서 직접 켠 경우: Ctrl+C 로 끈다
    avail = ctypes.c_ulong()
    while k32.PeekNamedPipe(handle, None, 0, None, ctypes.byref(avail), None):
        if avail.value:
            break
        time.sleep(0.2)
    say("런처가 닫혀 서버를 끕니다")
    stop_then_exit()


def stop_then_exit(raise_signal=signal.raise_signal) -> None:
    """런처가 죽은 경우에도 팔이 서게, 서버를 끄기 전에 ■ 정지를 보낸다 (두 번 가도 괜찮다)."""
    if ready_port is not None:
        problem = send_stop(ready_port)
        if problem:
            say(f"정지를 확인하지 못했습니다 ({problem}). 팔이 움직이면 멀티탭을 꺼 주세요")
    raise_signal(signal.SIGINT)


def send_stop(port: int) -> str:
    """화면의 ■ 정지와 같은 요청. 확인되면 빈 글자, 아니면 까닭."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=STOP_TIMEOUT_S)
    try:
        conn.request("POST", "/api/stop", headers={"Origin": f"http://127.0.0.1:{port}"})
        reply = conn.getresponse()
        data = json.loads(reply.read().decode("utf-8"))
        if reply.status != 200 or data.get("ok") is not True:
            return f"응답 {reply.status}"
        failed = data.get("failed") or {}
        return f"실패한 팔: {', '.join(failed)}" if failed else ""
    except (OSError, ValueError, AttributeError, http.client.HTTPException) as error:
        return f"{type(error).__name__}: {error}"
    finally:
        conn.close()


def announce_when_ready(server_class) -> None:
    """서버가 포트를 잡는 데 성공한 뒤에만 런처에게 포트를 알린다."""
    original = server_class.startup

    async def startup(self, sockets=None):
        global ready_port
        await original(self, sockets=sockets)
        if self.started:
            ready_port = self.config.port
            say(f"THURSDAY_PORT={ready_port}")

    server_class.startup = startup


def say(text: str) -> None:
    """런처가 이미 죽어 출력 파이프가 끊겨도 끄는 흐름은 계속한다."""
    with contextlib.suppress(OSError):
        print(text, flush=True)


def config_port(args: list[str]) -> int | None:
    from app.core import config_v2

    path = config_v2.CONFIG_PATH
    for i, arg in enumerate(args):
        if arg == "--config" and i + 1 < len(args):
            path = args[i + 1]
        elif arg.startswith("--config="):
            path = arg.split("=", 1)[1]
    try:
        return config_v2.load(path).port
    except Exception:  # 설정 오류 안내는 서버 main 이 한다
        return None


def setup_voice(repo: str, args: list[str]):
    """설정의 voice 를 연결하고, 없는 소리를 만드는 프로세스를 돌려준다. 실패하면 기존 음성."""
    path = os.environ.get("THURSDAY_LAUNCHER_CONFIG")
    if not path or not Path(path).is_file():  # 설정 파일이 없으면 기존 음성
        return None
    try:
        config = Path(path)
        raw = json.loads(config.read_text(encoding="utf-8-sig")).get("voice")
        if not raw:
            return None
        import thursday_voice

        opts = thursday_voice.options(raw, config.parent)
        thursday_voice.install(opts)
        ready = len(list(Path(opts["cache"]).glob("*.wav")))
        say(f"음성: Supertonic {opts['name']} (미리 만든 소리 {ready}개)")
        return None if "--mock" in args else thursday_voice.start_maker(opts, repo)
    except Exception as error:
        say(f"새 음성을 연결하지 못해 기존 음성을 씁니다: {type(error).__name__}: {error}")
        return None


def main() -> int:
    repo, args = sys.argv[1], sys.argv[2:]
    sys.path.insert(0, repo)
    port = config_port(args)
    if port is not None:
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                print(f"포트 {port} 를 이미 다른 프로그램이 쓰고 있어요", flush=True)
                return PORT_BUSY

    import uvicorn

    from app.ui.v2.__main__ import main as v2_main

    announce_when_ready(uvicorn.Server)

    maker = setup_voice(repo, args)
    threading.Thread(target=watch_launcher, name="launcher-watch", daemon=True).start()
    try:
        return v2_main(args)
    except KeyboardInterrupt:  # 서버 · 장치를 닫은 뒤 uvicorn 이 신호를 다시 올린다
        say("서버를 껐습니다")
        return 0
    finally:
        if maker is not None and maker.poll() is None:
            maker.terminate()  # 남은 소리는 다음에 켤 때 만든다


if __name__ == "__main__":
    raise SystemExit(main())
