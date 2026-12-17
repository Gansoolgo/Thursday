"""바탕화면 앱 껍데기(desktop/)의 정지 · 종료 길 시험 (Electron · 장비 없이)."""

import asyncio
import json
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "desktop"))

import run_v2  # noqa: E402


@pytest.fixture
def stop_server():
    """/api/stop 을 받는 가짜 서버. (포트, 받은 요청 목록, 답) 을 준다."""
    seen: list[tuple[str, str]] = []
    reply = {"ok": True, "failed": {}}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append((self.path, self.headers.get("Origin")))
            body = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1], seen, reply
    server.shutdown()
    server.server_close()


def test_stop_request_is_same_as_screen_stop(stop_server):
    port, seen, reply = stop_server
    assert run_v2.send_stop(port) == ""
    assert seen == [("/api/stop", f"http://127.0.0.1:{port}")]
    reply["failed"] = {"follower_1": "통신 오류"}
    assert "follower_1" in run_v2.send_stop(port)


def test_stop_request_without_server_is_not_confirmed():
    assert run_v2.send_stop(1) != ""


def test_launcher_death_stops_arms_before_exiting(stop_server, monkeypatch):
    port, seen, _ = stop_server
    monkeypatch.setattr(run_v2, "ready_port", port)
    order = []
    run_v2.stop_then_exit(raise_signal=lambda sig: order.append(len(seen)))
    assert order == [1]  # 정지 요청이 먼저 갔다


def test_port_is_announced_only_after_the_server_bound_it(monkeypatch, capsys):
    monkeypatch.setattr(run_v2, "ready_port", None)

    class Config:
        port = 8599

    class Server:
        config = Config()

        def __init__(self, ok):
            self.ok, self.started = ok, False

        async def startup(self, sockets=None):
            self.started = self.ok

    run_v2.announce_when_ready(Server)
    asyncio.run(Server(False).startup())
    assert "THURSDAY_PORT" not in capsys.readouterr().out and run_v2.ready_port is None
    asyncio.run(Server(True).startup())
    assert "THURSDAY_PORT=8599" in capsys.readouterr().out and run_v2.ready_port == 8599


def test_config_port_reads_both_argument_forms(tmp_path):
    source = (ROOT / "config" / "hanbang_v2.yaml").read_text(encoding="utf-8")
    other = tmp_path / "other.yaml"
    other.write_text(source.replace("port: 8502", "port: 8599"), encoding="utf-8")
    assert run_v2.config_port(["--config", str(other)]) == 8599
    assert run_v2.config_port([f"--config={other}"]) == 8599


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node 가 없음")


def run_js(harness: str) -> dict:
    done = subprocess.run(
        [
            shutil.which("node"),
            str(ROOT / "tests" / "js" / harness),
            str(ROOT / "desktop" / "main.js"),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=True,
    )
    return json.loads(done.stdout)


@needs_node
def test_start_and_close_order_with_fake_electron():
    got = run_js("desktop_flow_harness.mjs")
    assert got["spawnedAfterLostScreen"] == 0  # 화면이 죽었으면 서버를 켜지 않는다
    assert got["askedBeforeLineEnd"] == []  # 잘린 번호를 포트로 보지 않는다
    assert got["askedAfterLineEnd"] == [18502]
    assert got["closeWasHandled"] is True and got["quitAfterSpawnFailure"] == 1
    # Pico 초록 버튼 (종료 코드 75) → 서버만 다시 켬, 1분에 3번 넘으면 멈춤
    assert got["spawnedAfterRelaunch"] == 2 and "다시 켜는 중" in got["relaunchSplash"]
    assert got["spawnedAfterTooMany"] == 4 and "너무 자주" in got["tooManySplash"]
    assert got["spawnedAfterCrash"] == 1  # 다른 코드는 다시 켜지 않는다


@needs_node
def test_window_close_knows_when_stop_was_not_confirmed():
    got = run_js("desktop_harness.mjs")
    assert got["ok"] == ""
    assert "follower_1" in got["failed"]
    for case in ("refused", "cut", "silent", "garbage"):
        assert got[case], case  # 끝나고, 확인 못 했다고 안다


def test_lost_screen_stops_the_server_and_close_waits_long_enough():
    js = (ROOT / "desktop" / "main.js").read_text(encoding="utf-8")
    assert "'render-process-gone'" in js and "'did-fail-load'" in js
    assert "await abandon(" in js  # 준비 시간 초과
    assert "const STOP_WAIT_MS = 60000" in js
    assert "[8501, " in js  # v1 의 streamlit 기본 포트도 본다
    assert "path.resolve(desktopDir(), '..')" in js  # repo 를 안 적으면 늘 desktop 의 위


def test_readme_never_overwrites_a_team_members_config():
    readme = (ROOT / "desktop" / "README.md").read_text(encoding="utf-8")
    line = next(x for x in readme.splitlines() if "Copy-Item config.example.json" in x)
    assert line.startswith("if (Test-Path config.json)")
