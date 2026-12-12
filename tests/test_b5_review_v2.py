"""한방 v2 B5(서버 · runtime · 다운로드 · 녹화) Codex 리뷰 R9 회귀 테스트.

가짜 팔 · 가짜 카메라만 쓴다. 실제 장치는 쓰지 않는다.
"""

import asyncio
import json
import os
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from starlette.testclient import TestClient

from app.core import brain as br
from app.core import recorder as rc
from app.core.config_v2 import from_dict
from app.ui.v2 import downloads as dl
from app.ui.v2 import runtime, server

cv2 = pytest.importorskip("cv2")
ORIGIN = "http://127.0.0.1:8502"
CFG = from_dict(None)
GB = 10**9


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


def connect(c):
    return c.websocket_connect("/ws", headers={"host": "127.0.0.1:8502", "origin": ORIGIN})


def call(ws, op, args=None, op_id="1"):
    ws.send_json({"op": op, "args": args or {}, "id": op_id})
    for _ in range(500):
        msg = ws.receive_json()
        if msg.get("type") == "ack" and msg.get("id") == op_id:
            return msg
    raise AssertionError("ack 가 오지 않음")


# ---------------- server.py ----------------
def test_release_has_its_own_worker_so_a_slow_release_cannot_starve_stop(brain, hub):
    """F1: 정지 · 풀기가 같은 스레드 2개를 쓰면 느린 풀기 2개가 ■ 정지를 줄 세운다."""
    hub.connect_all()
    gate, entered = threading.Event(), threading.Event()
    real = hub.release_all
    hub.release_all = lambda *a, **k: (entered.set(), gate.wait(5), real(*a, **k))[2]
    fol = hub.arm("follower_a")
    try:
        with make_client(brain) as c, connect(c) as ws:
            for i in range(3):
                args = {"stop_seq": hub.stop_seq}
                ws.send_json({"op": "release", "args": args, "id": f"r{i}"})
            time.sleep(0.2)
            assert entered.is_set()  # 풀기가 거절되지 않고 정말 일꾼을 붙잡고 있다
            t0 = time.time()
            ack = call(ws, "stop", op_id="s")
            assert ack["ok"] is True and fol.stopped
            assert time.time() - t0 < 2.0  # 풀기가 막혀 있어도 정지는 바로 된다
    finally:
        gate.set()


def test_log_endpoint_does_not_block_the_event_loop(brain, hub):
    """F2: /api/log 가 느려도 같은 서버의 ■ 정지(WebSocket)는 바로 된다."""
    hub.connect_all()
    started, gate = threading.Event(), threading.Event()
    with make_client(brain) as c:
        srv = c.app.state.server

        def slow():
            started.set()
            gate.wait(5)
            return {}

        srv.log_data = slow
        t = threading.Thread(target=lambda: c.get("/api/log"), daemon=True)
        t.start()
        try:
            assert started.wait(2)
            t0 = time.time()
            with connect(c) as ws:
                ack = call(ws, "stop")
            assert ack["ok"] is True
            assert time.time() - t0 < 2.0  # 기록 요청이 막혀 있어도 정지는 바로 된다
        finally:
            gate.set()
            t.join(3)


def test_release_accepted_before_a_new_stop_does_not_undo_that_stop(brain, hub):
    """F3: 풀기를 받은 뒤 새 ■ 정지가 먼저 실행되면, 늦게 실행된 풀기가 그 정지를 풀면 안 된다."""
    hub.connect_all()
    with make_client(brain) as c:
        srv = c.app.state.server
        pool = getattr(srv, "release_pool", srv.stop_pool)
        gate = threading.Event()
        pool.submit(gate.wait, 5)  # 풀기가 줄 서 있게 일꾼을 붙잡아 둔다
        if pool is srv.stop_pool:
            pool.submit(gate.wait, 5)

        async def scenario():
            loop = asyncio.get_running_loop()
            rel = asyncio.create_task(srv.run_op("release", {"stop_seq": hub.stop_seq}))
            await asyncio.sleep(0.1)  # 풀기가 받아들여졌다
            assert not rel.done()  # 번호 때문에 바로 거절된 것이 아니다
            stop = await srv.run_op("stop", {})  # 그 뒤 새 정지가 끝난다
            loop.call_later(0.05, gate.set)
            return stop, await rel

        stop, rel = asyncio.run(scenario())
        assert stop["ok"] is True
        assert rel["ok"] is False
        assert hub.estop is True


def test_release_accepted_while_a_stop_is_being_sent_is_refused(brain, hub):
    """F3(재검토): 정지를 보내는 중에 받은 풀기는 정지가 끝난 뒤 실행돼도 정지를 풀면 안 된다."""
    hub.connect_all()
    with make_client(brain) as c:
        srv = c.app.state.server
        gate = threading.Event()
        srv.release_pool.submit(gate.wait, 5)  # 풀기가 줄 서 있게 일꾼을 붙잡아 둔다

        async def scenario():
            hub.stop_seq += 1  # ■ 정지를 보내는 중이다 (끝낸 횟수와 다르다)
            hub.estop = True
            rel = asyncio.create_task(srv.run_op("release", {"stop_seq": hub.stop_seq}))
            await asyncio.sleep(0.1)  # 풀기가 받아들여졌다
            hub.stop_done_seq = hub.stop_seq  # 그 정지가 끝났다
            asyncio.get_running_loop().call_later(0.05, gate.set)
            return await rel

        rel = asyncio.run(scenario())
        assert rel["ok"] is False
        assert hub.estop is True


def test_ops_are_refused_and_queued_ones_dropped_once_the_server_is_closing(brain, hub, tmp_path):
    """F4: 끄는 중에는 녹화 시작 같은 조작이 늦게 들어가 녹화기를 다시 켜면 안 된다."""
    from app.core.recorder import Recorder

    hub.connect_all()
    assert wait_until(lambda: all(hub.frame(c)[0] is not None for c in ("top", "left", "right")))
    recorder = Recorder(
        hub, root=tmp_path / "rec", photos_dir=tmp_path / "p", fps=20, free_bytes=lambda p: 50 * GB
    )
    b = br.Brain(hub, parts(), config=CFG, recorder=recorder)
    with make_client(b) as c:
        srv = c.app.state.server
        srv.SHUTDOWN_JOIN_S = 0.2
        gate = threading.Event()
        for _ in range(8):  # 조작 일꾼을 모두 붙잡는다
            srv.op_pool.submit(gate.wait, 5)

        async def queued():
            task = asyncio.create_task(srv.run_op("record_start", {}))
            await asyncio.sleep(0.1)
            return task

        async def run():
            task = await queued()
            threading.Thread(target=srv.shutdown, daemon=True).start()
            await asyncio.sleep(0.5)
            gate.set()
            return await asyncio.wait_for(task, 3)

        try:
            res = asyncio.run(run())
        except asyncio.CancelledError:
            res = {"ok": False}
        gate.set()
        time.sleep(0.2)
        assert res.get("ok") is False
        assert recorder.recording is False

        async def late():
            return await srv.run_op("record_start", {})

        assert asyncio.run(late())["ok"] is False  # 이미 끄는 중이면 받지 않는다


def test_state_sender_survives_a_snapshot_that_cannot_be_json(brain, hub):
    """F15: NaN 같은 값이 snapshot 에 섞여도 상태 소식은 계속 간다 (state_error 로)."""
    real = brain.snapshot
    calls = {"n": 0}

    def snap():
        calls["n"] += 1
        s = real()
        if calls["n"] == 1:
            s["bad"] = float("nan")
        return s

    brain.snapshot = snap
    with make_client(brain) as c, connect(c) as ws:
        kinds = []
        for _ in range(6):
            kinds.append(ws.receive_json()["type"])
    assert "state" in kinds  # 한 번 깨져도 다음 소식이 온다
    assert kinds[0] in ("state", "state_error")


def test_heartbeat_from_a_closed_connection_does_not_refresh_the_watchdog(brain, hub):
    """F16: 끊긴 화면이 보낸 뒤늦은 beat 가 감시기를 되살리면 안 된다."""
    hub.connect_all()
    gate, seen = threading.Event(), []

    def beat():
        seen.append(time.time())
        gate.wait(5)

    brain.beat = beat
    with make_client(brain) as c:
        with connect(c) as ws:
            ws.send_json({"op": "beat", "args": {}, "id": "b1"})
            assert wait_until(lambda: len(seen) == 1)
            ws.send_json({"op": "beat", "args": {}, "id": "b2"})  # 앞 beat 가 막혀 줄 선다
            ws.send_json({"op": "beat", "args": {}, "id": "b3"})
            time.sleep(0.2)
        # 연결이 끊긴 뒤 풀어 준다
        time.sleep(0.2)
        gate.set()
        time.sleep(0.4)
    assert len(seen) == 1


# ---------------- runtime.py ----------------
def _gesture_hub(tmp_path, opened):
    """실장비 모양의 허브(카메라 열기는 가짜). 열린 소스를 opened 에 쌓는다."""
    from app.hw import hub as hb
    from app.hw.mock_camera import MockCamera

    def factory(src):
        opened.append(src)
        return MockCamera(index=int(src.partition(":")[2] or 0))

    return hb.Hub(
        cam_factory=factory,
        find_ports=lambda: [],
        usb_cameras=lambda: [],
        usb_locations=lambda: [],
        devices={"robots": {}, "cameras": {}},
        gesture_source="usb:0",
        names_path=tmp_path / "n.yaml",
        pairs_path=tmp_path / "p.yaml",
    )


def test_real_hub_keeps_the_gesture_slot_so_the_preview_stays(tmp_path):
    """NEW2: 허브의 손짓 자리를 비우면 설정 탭 손짓 미리보기가 사라진다."""
    cfg = from_dict({"gesture": {"camera": "usb:0"}})
    hub = runtime.build_hub(cfg, mock=False)
    try:
        assert hub.gesture_source == "usb:0"
    finally:
        hub.close()


@pytest.mark.parametrize("loop_first", [True, False])
def test_gesture_loop_and_connect_all_open_the_gesture_camera_once(tmp_path, loop_first):
    """F5: 손짓 스레드와 모두 연결이 같은 usb 를 두 번 열지 않는다 (둘 다 허브 한 곳을 쓴다)."""
    cfg = from_dict({"gesture": {"camera": "usb:0"}})
    opened: list[str] = []
    hub = _gesture_hub(tmp_path, opened)
    try:
        loop = runtime.build_gesture(cfg, mock=False, hub=hub)(None)
        if loop_first:
            assert loop.camera.open() == "연결됨"
            hub.connect_all()
        else:
            hub.connect_all()
            assert loop.camera.open() == "연결됨"
        assert opened.count("usb:0") == 1
        assert hub.cam("gesture") is not None  # 미리보기가 쓰는 자리가 연결돼 있다
        assert wait_until(lambda: loop.camera.read()[0] is not None)
    finally:
        hub.close()


def test_gesture_camera_does_not_return_a_frozen_frame(tmp_path):
    """손짓 스레드가 멈춘 카메라의 낡은 화면을 새 화면으로 읽지 않는다."""
    cfg = from_dict({"gesture": {"camera": "usb:0"}})
    hub = _gesture_hub(tmp_path, [])
    try:
        loop = runtime.build_gesture(cfg, mock=False, hub=hub)(None)
        loop.camera.open()
        assert wait_until(lambda: loop.camera.read()[0] is not None)
        hub.cam_workers["gesture"].t -= 60  # 마지막 화면이 1분 전이다
        assert loop.camera.read() == (None, None)
    finally:
        hub.close()


def test_eyes_frame_never_pairs_an_old_picture_with_a_new_time():
    """F6: 읽는 사이 새 화면이 와도 돌려준 시각은 화면을 읽기 전의 시각이다 (더 새롭지 않다)."""

    class RacyHub:
        def __init__(self):
            self.t = 1.0
            self.read_at = None

        def frame(self, slot):
            self.read_at = self.t  # 화면을 읽는 순간의 시각
            rgb = "old"
            self.t += 1.0  # 읽자마자 새 화면이 도착했다
            return rgb, None

        def frame_time(self, slot):
            return self.t

    hub = RacyHub()
    captured = {}

    class FakeEyes:
        def __init__(self, brain, *, frame, detect, period_s, max_age_s):
            captured["frame"] = frame

    import app.core.eyes_loop as el

    orig = el.EyesLoop
    el.EyesLoop = FakeEyes
    try:
        runtime.build_eyes(CFG, hub, mock=True)(None)
    finally:
        el.EyesLoop = orig
    rgb, t = captured["frame"]()
    assert rgb == "old" and t <= hub.read_at


# ---------------- downloads.py ----------------
def make_rec(root: Path, name="20260101-000000", meta="{}"):
    d = root / name
    d.mkdir(parents=True)
    (d / "meta.json").write_text(meta, encoding="utf-8")
    return d


def downloads(tmp_path):
    return dl.Downloads(tmp_path / "rec", tmp_path / "ph", tmp_path / "ex", lambda: None)


def test_list_survives_a_malformed_meta_and_ignores_a_linked_one(tmp_path, symlink):
    """F11 · F14: 깨진 meta.json 하나가 목록 전체를 막지 않고, 링크인 meta 는 읽지 않는다."""
    (tmp_path / "rec").mkdir()
    make_rec(tmp_path / "rec", "20260101-000001", json.dumps([1, 2]))
    make_rec(tmp_path / "rec", "20260101-000002", json.dumps({"cameras": [1], "started": "x"}))
    make_rec(tmp_path / "rec", "20260101-000003", json.dumps({"cameras": {"top": {"frames": 3}}}))
    d = make_rec(tmp_path / "rec", "20260101-000004", "{}")
    secret = tmp_path / "outside.json"
    secret.write_text(json.dumps({"started": "SECRET", "cameras": {}}), encoding="utf-8")
    (d / "meta.json").unlink()
    symlink(d / "meta.json", secret)
    rows = downloads(tmp_path).list_recordings()
    by = {r["name"]: r for r in rows}
    assert set(by) == {
        "20260101-000001",
        "20260101-000002",
        "20260101-000003",
        "20260101-000004",
    }
    assert by["20260101-000003"]["frames"] == {"top": 3}
    assert by["20260101-000002"]["frames"] == {}
    assert by["20260101-000004"]["started"] is None  # 링크는 읽지 않는다


def test_plain_file_rejects_hard_links(tmp_path):
    """F12: 하드 링크(원본 밖 파일과 같은 파일)는 보통 파일로 치지 않는다."""
    root = tmp_path / "ph"
    root.mkdir()
    outside = tmp_path / "secret.png"
    outside.write_bytes(b"x")
    (root / "a.png").write_bytes(b"x")
    os.link(outside, root / "b.png")
    assert dl._plain_file(root / "a.png", root)
    assert not dl._plain_file(root / "b.png", root)


def test_atomic_does_not_follow_a_planted_temp_name(tmp_path, symlink):
    """F13: 미리 심어 둔 임시 이름(링크)을 따라 원본 밖 파일을 덮어쓰지 않는다."""
    d = downloads(tmp_path)
    ex = tmp_path / "ex"
    ex.mkdir()
    victim = tmp_path / "victim.txt"
    victim.write_text("keep", encoding="utf-8")
    symlink(ex / f".tmp-{os.getpid()}-out.png", victim)

    def make(tmp):
        Path(tmp).write_bytes(b"new")

    d._atomic(ex / "out.png", make)
    assert victim.read_text(encoding="utf-8") == "keep"
    assert (ex / "out.png").read_bytes() == b"new"


# ---------------- recorder.py ----------------
class Hub:
    def __init__(self, cams=("top", "left", "right"), size=(64, 48)):
        self.connected, self.size, self.n = set(cams), size, 0
        self.clock = time.time
        self.frozen: dict[str, float] = {}

    def cam(self, slot):
        return object() if slot in self.connected else None

    def frame(self, slot):
        if slot not in self.connected:
            return None, None
        self.n += 1
        w, h = self.size
        return np.full((h, w, 3), (self.n * 7) % 256, np.uint8), None

    def frame_time(self, slot):
        return self.frozen.get(slot, self.clock())


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def recorder(tmp_path, hub=None, **kw):
    clock = Clock()
    hub = hub or Hub()
    hub.clock = clock
    r = rc.Recorder(
        hub,
        root=tmp_path / "rec",
        photos_dir=tmp_path / "ph",
        clock=clock,
        wall=clock,
        thread=False,
        fps=10,
        free_bytes=lambda p: 50 * GB,
        **kw,
    )
    return r, hub, clock


def test_start_fails_when_meta_cannot_be_written(tmp_path, monkeypatch):
    """F7: 시작할 때 meta.json 을 못 쓰면 녹화를 시작했다고 하지 않는다."""
    r, _, _ = recorder(tmp_path)

    def boom(self, *a, **k):
        raise OSError("디스크가 가득 찼어요")

    monkeypatch.setattr(Path, "write_text", boom)
    res = r.start()
    assert res["ok"] is False and r.recording is False


def test_finish_marks_the_recording_incomplete_when_final_meta_is_not_saved(tmp_path, monkeypatch):
    """F7: 마감 meta.json 을 못 쓰면 complete=true 로 돌려주지 않는다."""
    r, _, clock = recorder(tmp_path)
    assert r.start()["ok"]
    for _ in range(3):
        clock.t += 0.1
        assert r.tick()
    real = Path.write_text

    def flaky(self, *a, **k):
        if self.name == "meta.json" or self.name.startswith(".meta"):
            raise OSError("쓰기 실패")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "write_text", flaky)
    meta = r.stop()
    assert meta["complete"] is False
    assert "meta" in (meta["broken"] or "")


def test_start_fails_when_the_video_codec_cannot_be_opened(tmp_path, monkeypatch):
    """F8: MP4 를 열 수 없으면 시작할 때 알려 준다 (첫 박자에서 뒤늦게 깨지지 않게)."""
    r, _, _ = recorder(tmp_path)

    class Dead:
        def __init__(self, *a, **k):
            pass

        def isOpened(self):
            return False

        def release(self):
            pass

    class Proxy:
        def __getattr__(self, name):
            return getattr(cv2, name)

        VideoWriter = Dead

    monkeypatch.setattr(rc, "_cv2", lambda: Proxy())
    res = r.start()
    assert res["ok"] is False and r.recording is False
    assert not list((tmp_path / "rec").glob("*/top.mp4"))


def test_completion_is_checked_against_the_real_mp4_frames(tmp_path):
    """F9: MP4 를 실제로 열어 프레임 수를 세어 본다 — 파일이 망가졌으면 complete=false."""
    r, _, clock = recorder(tmp_path)
    assert r.start()["ok"]
    for _ in range(5):
        clock.t += 0.1
        assert r.tick()
    top = r._dir / "top.mp4"
    real_close = rc._Writer.close

    def close_then_truncate(self):
        real_close(self)
        if self.path == top:
            top.write_bytes(top.read_bytes()[:40])  # 쓴 뒤 파일이 잘렸다

    rc._Writer.close = close_then_truncate
    try:
        meta = r.stop()
    finally:
        rc._Writer.close = real_close
    assert meta["complete"] is False
    assert "top.mp4" in (meta["broken"] or "")


def test_failed_start_does_not_delete_the_previous_recording(tmp_path, monkeypatch):
    """NEW1: 새 폴더를 못 만들어 시작이 실패해도 지난 녹화 폴더는 지우지 않는다."""
    r, _, clock = recorder(tmp_path)
    assert r.start()["ok"]
    clock.t += 0.1
    assert r.tick()
    meta = r.stop()
    prev = tmp_path / "rec" / meta["dir"]
    assert (prev / "meta.json").is_file()

    def boom():
        raise OSError("폴더를 만들 수 없어요")

    monkeypatch.setattr(r, "_new_dir", boom)
    res = r.start()
    assert res["ok"] is False
    assert (prev / "meta.json").is_file() and (prev / "top.mp4").is_file()


def test_a_stalled_camera_is_not_recorded_as_new_frames(tmp_path):
    """F10: 멈춘 카메라의 마지막 화면을 새 프레임처럼 계속 쓰지 않는다."""
    r, hub, clock = recorder(tmp_path)
    assert r.start()["ok"]
    for _ in range(2):
        clock.t += 0.1
        assert r.tick()
    hub.frozen["top"] = clock.t  # 위 카메라가 멈췄다 (나머지는 살아 있다)
    clock.t += rc.STALE_S + 1
    assert r.tick()
    row = json.loads((r._dir / "frames.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert row["frames"]["top"] is None and row["frames"]["left"] is not None
    r.stop()


def test_photo_refuses_a_stalled_top_camera(tmp_path):
    """F10: 멈춘 위 카메라의 마지막 화면을 지금 사진으로 저장하지 않는다."""
    r, hub, clock = recorder(tmp_path)
    hub.frozen["top"] = clock.t - rc.STALE_S - 5
    res = r.photo()
    assert res["ok"] is False
