"""한방 v2 화면 서버 — Codex 리뷰(PR #197) 지적 재현 시험 (F7 · F8 · F9 · F10).

고치기 전 코드에서 실패하는 것을 먼저 확인하고 고쳤다. 모두 가짜 장비(mock)로 돈다.
"""

from __future__ import annotations

import json
import signal
import socket
import threading
import time

import pytest
from starlette.testclient import TestClient

from app.core import brain as br
from app.core.config_v2 import HOST, from_dict
from app.ui.v2 import downloads as dl
from app.ui.v2 import runtime, server

ORIGIN = "http://127.0.0.1:8502"
CFG = from_dict(None)
NAME = "20261206-150000"


def wait_until(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def parts():
    return br.Parts(
        plan=lambda text, ctx: {"plan": None, "raw": "", "ms": 0},
        gate=lambda *a, **k: {"ok": True, "reasons": []},
        run_steps=lambda *a, **k: [],
        context=lambda: {
            "world_name": "soma",
            "objects": ["T"],
            "skills": br.SKILL_NAMES,
            "slots": ["S1", "S3"],
            "reachable": {},
        },
        world_state=lambda: None,
    )


@pytest.fixture
def hub():
    h = runtime.build_mock_hub(CFG)
    h.arm_hz, h.temp_s = 100.0, 0.05
    yield h
    h.close()


@pytest.fixture
def brain(hub):
    return br.Brain(hub, parts(), config=CFG)


def make_client(brain, **kw):
    kw.setdefault("snapshot_hz", 50.0)
    kw.setdefault("tick_s", None)
    return TestClient(server.create_app(brain, CFG, **kw), base_url=ORIGIN)


def free_port() -> int:
    try:
        with socket.socket() as s:
            s.bind((HOST, 0))
            return s.getsockname()[1]
    except PermissionError:
        pytest.skip("샌드박스가 로컬 포트 열기를 막음 — 막지 않는 환경에서 실행해야 확인됨")


# ---------------- F9: Sec-Fetch-Site 가 없어도 다른 사이트 Origin 은 거절 ----------------
def test_cross_origin_without_fetch_metadata_is_refused(brain, hub, tmp_path):
    hub.connect_all()
    with make_client(brain, recordings_dir=tmp_path, photos_dir=tmp_path) as c:
        evil = {"origin": "http://evil.example"}
        for path in ("/", "/api/health", "/api/log", "/api/recordings", "/cam/top.mjpg",
                     f"/api/recordings/{NAME}/original.zip"):  # fmt: skip
            assert c.get(path, headers=evil).status_code == 403, path
        # Origin 이 이 서버와 같거나 없으면 (주소창 · <img>) 그대로 열린다
        assert c.get("/", headers={"origin": ORIGIN}).status_code == 200
        assert c.get("/api/health").status_code == 200
        assert c.get("/", headers={"origin": "null"}).status_code == 403


# ---------------- F8: 저장 폴더 안의 링크를 따라가지 않는다 ----------------
def _finished_recording(d):
    d.mkdir(parents=True)
    (d / "meta.json").write_text(json.dumps({"ended": "x"}), encoding="utf-8")
    (d / "frames.jsonl").write_text("", encoding="utf-8")


def test_symlinked_recording_dir_or_file_is_refused(tmp_path, symlink):
    outside = tmp_path / "outside"
    _finished_recording(outside / "rec")
    (outside / "secret.mp4").write_bytes(b"SECRET")
    rec_root = tmp_path / "rec"
    rec_root.mkdir()
    symlink(rec_root / NAME, outside / "rec", target_is_directory=True)
    d = dl.Downloads(rec_root, tmp_path / "ph", tmp_path / "exp", lambda: None)
    with pytest.raises(dl.DownloadError):
        d.original_zip(NAME)  # 폴더가 링크
    assert NAME not in [r["name"] for r in d.list_recordings()]

    other = "20261206-160000"
    _finished_recording(rec_root / other)
    symlink(rec_root / other / "top.mp4", outside / "secret.mp4")
    with pytest.raises(dl.DownloadError):
        d.original_zip(other)  # 폴더 안 파일이 링크
    with pytest.raises(dl.DownloadError):
        d.overlay_video(other)


def test_symlinked_photo_is_refused(tmp_path, symlink):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "a.png").write_bytes(b"SECRET")
    (outside / "a.json").write_text("{}", encoding="utf-8")
    ph = tmp_path / "ph"
    ph.mkdir()
    symlink(ph / f"{NAME}.png", outside / "a.png")
    (ph / f"{NAME}.json").write_text("{}", encoding="utf-8")
    d = dl.Downloads(tmp_path / "rec", ph, tmp_path / "exp", lambda: None)
    for fn in (d.photo_original, d.photo_json, d.overlay_photo):
        with pytest.raises(dl.DownloadError):
            fn(NAME)
    assert d.list_photos() == []
    # 폴더 자체가 링크인 경우도 (사진 폴더 루트는 설정이 정하므로 그대로 둔다 — 이름 단위만 본다)
    other = "20261206-160000"
    (ph / f"{other}.png").write_bytes(b"ok")
    symlink(ph / f"{other}.json", outside / "a.json")
    with pytest.raises(dl.DownloadError):
        d.photo_json(other)


def test_regular_files_still_download(tmp_path):
    rec_root = tmp_path / "rec"
    _finished_recording(rec_root / NAME)
    ph = tmp_path / "ph"
    ph.mkdir()
    (ph / f"{NAME}.png").write_bytes(b"png")
    (ph / f"{NAME}.json").write_text("{}", encoding="utf-8")
    d = dl.Downloads(rec_root, ph, tmp_path / "exp", lambda: None)
    assert d.original_zip(NAME).is_file()
    assert d.photo_original(NAME).read_bytes() == b"png"
    assert [r["name"] for r in d.list_photos()] == [NAME]


# ---------------- F10: 내려받기가 밀려도 beat 는 제때 간다 ----------------
def test_beat_is_not_queued_behind_slow_downloads(brain, hub, tmp_path, monkeypatch):
    release = threading.Event()
    started = []

    def slow_zip(name):
        started.append(name)
        release.wait(10)
        raise dl.DownloadError("시험", 500)

    beats = []
    monkeypatch.setattr(brain, "beat", lambda: beats.append(time.monotonic()))
    with make_client(brain, recordings_dir=tmp_path, photos_dir=tmp_path) as c:
        monkeypatch.setattr(c.app.state.server.downloads, "original_zip", slow_zip)
        threads = [
            threading.Thread(target=c.get, args=(f"/api/recordings/{NAME}/original.zip",))
            for _ in range(12)
        ]
        for t in threads:
            t.start()
        try:
            assert wait_until(lambda: len(started) >= 2)
            time.sleep(0.2)  # 내려받기들이 작업 스레드를 차지할 시간
            with c.websocket_connect(
                "/ws", headers={"host": "127.0.0.1:8502", "origin": ORIGIN}
            ) as ws:
                t0 = time.monotonic()
                ws.send_json({"op": "beat", "args": {}, "id": "b"})
                assert wait_until(lambda: beats, timeout=1.0), "beat 가 내려받기 뒤에 밀림"
                assert beats[0] - t0 < 1.0
                ws.send_json({"op": "stop", "args": {}, "id": "s"})
                for _ in range(500):
                    m = ws.receive_json()
                    if m.get("type") == "ack" and m.get("id") == "s":
                        break
                assert m["ok"] is True
        finally:
            release.set()
            for t in threads:
                t.join(timeout=5)


# ---------------- F7: 미리보기가 열려 있어도 Ctrl+C 로 끝난다 ----------------
def test_ctrl_c_ends_open_mjpeg_preview_stream(brain, hub):
    """Ctrl+C(handle_exit) 를 받으면 끝없는 미리보기 응답이 스스로 끝난다.

    uvicorn 은 열린 응답이 끝나기를 기다린 뒤에야 lifespan 종료(장치 · 녹화 마감)를 부른다.
    """
    hub.connect_all()
    app = server.create_app(brain, CFG, tick_s=None, mjpeg_fps=20.0)  # 프레임 수 제한 없음
    srv = server.make_uvicorn_server(app, CFG)
    done = []
    with TestClient(app, base_url=ORIGIN) as c:
        t = threading.Thread(target=lambda: done.append(c.get("/cam/top.mjpg")), daemon=True)
        t.start()
        try:
            time.sleep(0.5)  # 미리보기가 몇 장 나갈 시간
            assert t.is_alive()
            srv.handle_exit(signal.SIGINT, None)  # Ctrl+C 한 번
            t.join(timeout=3)
            assert not t.is_alive(), "Ctrl+C 뒤에도 미리보기 응답이 끝나지 않음"
            assert done[0].status_code == 200 and done[0].content.count(b"--frame") >= 1
        finally:
            hub.disconnect_all()  # 고치기 전에도 시험 스레드가 끝나게
            t.join(timeout=5)


def test_graceful_shutdown_has_a_time_limit(brain):
    c = server.uvicorn_config(server.create_app(brain, CFG), CFG)
    assert c.timeout_graceful_shutdown is not None and c.timeout_graceful_shutdown <= 5


def test_ctrl_c_ends_real_uvicorn_with_open_mjpeg_preview(brain, hub):
    """진짜 uvicorn — 로컬 포트를 열 수 있는 곳에서만 돈다 (샌드박스에서는 건너뜀)."""
    import httpx

    port = free_port()
    cfg = from_dict({"server": {"port": port}})
    hub.connect_all()
    app = server.create_app(brain, cfg, tick_s=None, mjpeg_fps=20.0)
    srv = server.make_uvicorn_server(app, cfg)
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    got = threading.Event()

    def read_preview():
        try:
            with httpx.stream("GET", f"http://127.0.0.1:{port}/cam/top.mjpg", timeout=10) as r:
                for _ in r.iter_bytes():
                    got.set()
        except Exception:
            pass

    reader = threading.Thread(target=read_preview, daemon=True)
    try:
        assert wait_until(lambda: srv.started, timeout=10)
        reader.start()
        assert got.wait(5), "미리보기가 열리지 않음"
        shut = []
        orig = app.state.server.shutdown
        app.state.server.shutdown = lambda: (shut.append(1), orig())[1]
        srv.handle_exit(signal.SIGINT, None)
        t.join(timeout=8)
        assert not t.is_alive(), "미리보기가 열린 채로 서버가 끝나지 않음"
        assert shut, "lifespan 종료(장치 · 녹화 마감)가 돌지 않음"
    finally:
        srv.should_exit = srv.force_exit = True
        t.join(timeout=5)
        reader.join(timeout=5)
