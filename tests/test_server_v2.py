"""한방 v2 화면 서버 (app/ui/v2/server.py, WBS 2.1).

완료 조건: WebSocket ■ 정지 → stop_all 테스트, 화면 소식 끊김 테스트.
가짜 팔 · 가짜 카메라로 돈다. 실제 장치는 쓰지 않는다.
"""

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.core import app_control as ac
from app.core import brain as br
from app.core.config_v2 import HOST, from_dict
from app.ui.v2 import runtime, server

ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "http://127.0.0.1:8502"
CFG = from_dict(None)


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
    app = server.create_app(brain, CFG, **kw)
    return TestClient(app, base_url=ORIGIN)


@pytest.fixture
def client(brain):
    with make_client(brain) as c:
        yield c


def connect(c, host="127.0.0.1:8502", origin=ORIGIN):
    """TestClient 의 WebSocket 은 base_url 의 Host 를 보내지 않으므로 직접 붙인다."""
    headers = {"host": host}
    if origin is not None:
        headers["origin"] = origin
    return c.websocket_connect("/ws", headers=headers)


def call(ws, op, args=None, op_id="1"):
    """조작을 보내고 그 ack 를 돌려준다 (사이에 오는 state 는 건너뛴다)."""
    ws.send_json({"op": op, "args": args or {}, "id": op_id})
    for _ in range(500):
        msg = ws.receive_json()
        if msg.get("type") == "ack" and msg.get("id") == op_id:
            return msg
    raise AssertionError("ack 가 오지 않음")


def follower_a(hub):
    return hub.arm("follower_a")


# ---------------- ■ 정지 ----------------
def test_ws_stop_calls_stop_all(brain, hub, client):
    hub.connect_all()
    fol = follower_a(hub)
    assert not fol.stopped
    with connect(client) as ws:
        ack = call(ws, "stop")
    assert ack["ok"] is True and ack["failed"] == {}
    assert fol.stopped and ("stop",) in fol.calls
    assert hub.estop is True
    assert brain.snapshot()["estop"] is True


def test_stop_is_not_blocked_by_slow_op_on_same_connection(brain, hub, client):
    hub.connect_all()
    started, release = threading.Event(), threading.Event()
    real = hub.connect_all

    def slow_connect_all():
        started.set()
        release.wait(5)
        return real()

    hub.connect_all = slow_connect_all
    fol = follower_a(hub)
    try:
        with connect(client) as ws:
            ws.send_json({"op": "connect_all", "args": {}, "id": "slow"})
            assert started.wait(2)
            ack = call(ws, "stop", op_id="stop")  # 느린 조작이 아직 도는 중
            assert ack["ok"] is True
            assert fol.stopped
            assert not release.is_set()
            release.set()
    finally:
        release.set()


def test_stop_finishes_even_if_connection_drops(brain, hub, client):
    hub.connect_all()
    fol = follower_a(hub)
    with connect(client) as ws:
        ws.send_json({"op": "stop", "args": {}, "id": "x"})
    assert wait_until(lambda: fol.stopped)


def test_http_stop_works_with_same_origin(brain, hub, client):
    hub.connect_all()
    r = client.post("/api/stop", headers={"origin": ORIGIN})
    assert r.status_code == 200 and r.json()["ok"] is True
    assert follower_a(hub).stopped


def test_http_stop_refused_from_other_origin_or_site(brain, hub, client):
    hub.connect_all()
    fol = follower_a(hub)
    assert client.post("/api/stop").status_code == 403  # Origin 없음
    assert client.post("/api/stop", headers={"origin": "http://evil.example"}).status_code == 403
    r = client.post("/api/stop", headers={"origin": ORIGIN, "sec-fetch-site": "cross-site"})
    assert r.status_code == 403
    assert not fol.stopped


def test_release_after_stop(brain, hub, client):
    hub.connect_all()
    with connect(client) as ws:
        call(ws, "stop")
        assert hub.estop
        ack = call(ws, "release", {"stop_seq": hub.stop_seq})
    assert ack["ok"] is True
    assert hub.estop is False


def _state_msg(ws):
    msg = ws.receive_json()
    while msg.get("type") != "state":
        msg = ws.receive_json()
    return msg


def test_state_carries_stop_seq_and_it_counts_each_stop(brain, hub, client):
    """풀기를 누르기 시작할 때 화면이 기억할 정지 번호 — ■ 정지를 걸 때마다 오른다."""
    hub.connect_all()
    with connect(client) as ws:
        before = _state_msg(ws)["server"]["stop_seq"]
        call(ws, "stop")
        after = _state_msg(ws)["server"]["stop_seq"]
    assert isinstance(before, int) and after == hub.stop_seq and after > before


def test_release_with_the_current_stop_seq_works(brain, hub, client):
    hub.connect_all()
    with connect(client) as ws:
        call(ws, "stop")
        seq = _state_msg(ws)["server"]["stop_seq"]
        ack = call(ws, "release", {"stop_seq": seq})
    assert ack["ok"] is True and hub.estop is False


def test_release_started_before_a_newer_stop_is_refused(brain, hub, client):
    """누르는 사이 다른 곳에서 새 정지가 걸리면 옛 번호의 풀기는 새 정지를 못 푼다 (R11-F1)."""
    hub.connect_all()
    with connect(client) as ws:
        call(ws, "stop")
        old = _state_msg(ws)["server"]["stop_seq"]
        call(ws, "stop")  # 다른 창 · 음성이 건 새 정지
        ack = call(ws, "release", {"stop_seq": old})
        assert ack["ok"] is False and "정지가 다시 걸렸어요" in ack["msg"]
        assert hub.estop is True  # 새 정지는 그대로
        new = _state_msg(ws)["server"]["stop_seq"]
        assert new > old
        assert call(ws, "release", {"stop_seq": new})["ok"] is True  # 새 번호로는 풀린다
    assert hub.estop is False


@pytest.mark.parametrize("args", [{}, {"stop_seq": None}])
def test_release_without_a_stop_seq_is_refused(brain, hub, client, args):
    """번호를 안 보내는 낡은 화면(서버를 다시 켜기 전에 연 탭)은 정지를 못 푼다 (R11-F1)."""
    hub.connect_all()
    with connect(client) as ws:
        call(ws, "stop")
        ack = call(ws, "release", args)
    assert ack["ok"] is False and "새로고침" in ack["msg"]
    assert hub.estop is True


@pytest.mark.parametrize("bad", ["3", True, 1.5, [1], {"a": 1}])
def test_release_stop_seq_must_be_an_integer(brain, hub, client, bad):
    hub.connect_all()
    with connect(client) as ws:
        call(ws, "stop")
        ack = call(ws, "release", {"stop_seq": bad})
    assert ack["ok"] is False and "stop_seq" in ack["error"]
    assert hub.estop is True


# ---------------- 화면 소식 (beat) ----------------
def test_beat_op_forwards_to_hub(brain, hub, client):
    hub.connect_all()
    status, m = hub.start_job("시험", lambda cancelled, picked: [], heartbeat_s=None)
    assert status == "STARTED"
    m["done"] = False
    m["beat"] = 0.0
    with connect(client) as ws:
        assert call(ws, "beat")["ok"] is True
    assert m["beat"] > 1.0
    m["done"] = True


def test_screen_silence_stops_arms_during_job(brain, hub, client):
    """화면 소식이 끊기면 장치 모음의 감시 스레드가 팔을 세운다 (안전 5)."""
    hub.connect_all()
    fol = follower_a(hub)

    def work(cancelled, picked):
        while not cancelled():
            time.sleep(0.01)
        return []

    # 앱은 3초. 여기서는 병렬 시험으로 컴퓨터가 바빠도 안 끊길 만큼만 짧게
    status, m = hub.start_job("시험", work, heartbeat_s=1.0)
    assert status == "STARTED"
    with connect(client) as ws:
        for i in range(14):  # 1초 넘게 소식을 계속 보내는 동안은 살아 있다
            assert call(ws, "beat", op_id=f"b{i}")["ok"]
            time.sleep(0.1)
        assert not m["lost"] and not fol.stopped
    # 연결을 닫으면 소식이 끊긴다
    assert wait_until(lambda: m["lost"], timeout=3.0)
    assert fol.stopped
    assert wait_until(lambda: m["done"])


# ---------------- 상태 · 조작 모양 ----------------
def test_state_is_pushed_and_json(brain, hub, client):
    with connect(client) as ws:
        msg = ws.receive_json()
    assert msg["type"] == "state"
    snap = msg["snapshot"]
    assert snap["stages"] == list(br.STAGES)
    assert set(snap["devices"]) >= {"arms", "cams", "teleop", "estop"}
    assert msg["server"]["clients"] >= 1
    json.dumps(msg)


def test_state_error_does_not_kill_connection(brain, hub, client, monkeypatch):
    monkeypatch.setattr(brain, "snapshot", lambda: (_ for _ in ()).throw(RuntimeError("고장")))
    with connect(client) as ws:
        msg = ws.receive_json()
        assert msg["type"] == "state_error" and "고장" in msg["error"]
        assert call(ws, "beat")["ok"]  # 조작은 계속 받는다


@pytest.mark.parametrize(
    "raw",
    ["이건 JSON 이 아님", "[1, 2]", '{"op": 5}', '{"op": "stop", "args": 3}'],
)
def test_bad_messages_get_error_ack(brain, hub, client, raw):
    with connect(client) as ws:
        ws.send_text(raw)
        for _ in range(500):
            msg = ws.receive_json()
            if msg["type"] == "ack":
                break
        assert msg["ok"] is False and "error" in msg
        assert call(ws, "beat")["ok"]  # 연결은 그대로


def test_unknown_op_is_refused(brain, hub, client):
    with connect(client) as ws:
        ack = call(ws, "format_disk")
    assert ack["ok"] is False and "모르는 조작" in ack["error"]


def test_no_screen_op_can_approve_a_robot_plan():
    """로봇 계획의 "응" 은 말 · 글자 칸으로만. 승인하는 조작 이름이 목록에 없다."""
    assert server.OPS == {
        "stop",
        "release",
        "finish",  # 멈추고 · 놓고 · 접기만 한다
        "beat",
        "say",
        "confirm_app",
        "cancel_question",
        "connect_all",
        "disconnect_all",
        "connect_arm",
        "disconnect_arm",
        "teleop",
        "torque",
        "record_start",
        "record_stop",
        "photo",
        "standby_go",  # 묻기만 한다 (대답은 말 · 글자 칸)
        "standby_note",
        "calib_check",
        "calib_fit",
    }
    for name in ("approve", "yes", "confirm", "confirm_plan", "run", "execute", "start_job"):
        assert name not in server.OPS


def test_confirm_app_does_not_approve_robot_plan(brain, hub, client):
    brain.question = brain._new_q("plan", "옮길까요?", text="x", lat={})
    qid = brain.question["qid"]
    with connect(client) as ws:
        ack = call(ws, "confirm_app", {"qid": qid})
    assert ack["ok"] is False
    assert brain.question is not None and brain.question["kind"] == "plan"


def test_op_arguments_are_validated(brain, hub, client):
    with connect(client) as ws:
        assert call(ws, "teleop", {"pair": "z", "on": True})["ok"] is False
        assert call(ws, "teleop", {"pair": "a", "on": "yes"})["ok"] is False
        assert call(ws, "torque", {"slot": "../x", "on": False})["ok"] is False
        assert call(ws, "confirm_app", {"qid": "1"})["ok"] is False
        assert call(ws, "say", {"text": ""})["ok"] is False
        assert call(ws, "say", {"text": "가" * 501})["ok"] is False
        assert call(ws, "say", {"text": "x", "seen_q": True})["ok"] is False


def test_oversized_message_closes_connection(brain, hub, client):
    with connect(client) as ws:
        ws.send_text("x" * (server.MAX_MESSAGE_BYTES + 1))
        with pytest.raises(WebSocketDisconnect) as e:
            for _ in range(500):
                ws.receive_json()
        assert e.value.code == 1009


# ---------------- 말 · 앱 조작 ----------------
def test_say_goes_in_as_text_and_stop_word_stops(brain, hub, client):
    hub.connect_all()
    with connect(client) as ws:
        ack = call(ws, "say", {"text": "멈춰"})
    assert ack["ok"] and ack["route"] == "stop"
    assert follower_a(hub).stopped
    assert any("(text" in s["t"] for s in brain.log.steps() if s["k"] == "act")  # 정지 줄에 출처


def test_say_release_flow_through_websocket(brain, hub, client):
    hub.connect_all()
    with connect(client) as ws:
        assert call(ws, "say", {"text": "멈춰"})["route"] == "stop"
        assert call(ws, "say", {"text": "정지 풀어"})["route"] == "app"
        assert brain.question["kind"] == "release" and hub.estop
        qid = brain.question["qid"]
        assert call(ws, "say", {"text": "옮겨", "seen_q": qid})["route"] == "ignored"
        assert hub.estop
        assert call(ws, "say", {"text": "응", "seen_q": qid})["route"] == "answer"
        assert not hub.estop and not hub.busy()


def test_say_forwards_text_source_and_seen_q(brain, hub, client, monkeypatch):
    got = []
    monkeypatch.setattr(brain, "hear", lambda utt: got.append(utt) or "ignored")
    with connect(client) as ws:
        call(ws, "say", {"text": "응", "seen_q": 3})
    assert got and got[0].source == "text" and got[0].seen_q == 3 and got[0].text == "응"


def test_connect_all_and_disconnect_all_ops(brain, hub, client):
    with connect(client) as ws:
        assert call(ws, "connect_all")["ok"]
        assert hub.arm("follower_a") is not None and hub.cam("top") is not None
        assert brain.last_rows  # 장치별 결과가 화면 스냅숏으로 간다
        assert call(ws, "disconnect_all")["ok"]
    assert hub.arm("follower_a") is None


def test_connect_all_ack_has_message_and_rows_per_device(brain, hub, client):
    """모두 연결 → ack 에 문장, 스냅숏 rows 에 장치별 결과 (작업 2.3 완료 기준)."""
    with connect(client) as ws:
        ack = call(ws, "connect_all")
    assert ack["ok"] and isinstance(ack["msg"], str) and ack["msg"]
    rows = brain.snapshot()["rows"]
    assert {r["slot"] for r in rows} >= {"follower_a", "leader_a", "top"}
    assert all({"slot", "name", "ok", "msg"} <= set(r) for r in rows)


def test_connect_all_failing_device_does_not_stop_the_rest(brain, hub, client, monkeypatch):
    from app.hw.hub import Done

    real = hub.connect_arm

    def flaky(slot, port, arm_id=None, *a, **k):
        if slot == "leader_a":
            return Done(False, "포트를 열 수 없음")
        return real(slot, port, arm_id, *a, **k)

    monkeypatch.setattr(hub, "connect_arm", flaky)
    with connect(client) as ws:
        call(ws, "connect_all")
    rows = {r["slot"]: r for r in brain.snapshot()["rows"]}
    assert rows["leader_a"]["ok"] is False and "포트를 열 수 없음" in rows["leader_a"]["msg"]
    assert rows["follower_a"]["ok"] is True and rows["top"]["ok"] is True  # 나머지는 계속


def test_connect_arm_and_disconnect_arm_ops(brain, hub, client):
    with connect(client) as ws:
        ack = call(ws, "connect_arm", {"slot": "follower_b"})
        assert ack["ok"] and ack["msg"]
        assert hub.arm("follower_b") is not None and hub.arm("follower_a") is None  # 그 팔만
        ack = call(ws, "disconnect_arm", {"slot": "follower_b"})
        assert ack["ok"]
    assert hub.arm("follower_b") is None


def test_arm_ops_reject_bad_slot(brain, hub, client):
    with connect(client) as ws:
        for op in ("connect_arm", "disconnect_arm", "torque"):
            ack = call(ws, op, {"slot": "../etc", "on": True})
            assert ack["ok"] is False and "slot" in ack["error"]


def test_state_has_models_and_pico_for_settings_tab(brain, hub, client):
    with connect(client) as ws:
        msg = ws.receive_json()
        while msg.get("type") != "state":
            msg = ws.receive_json()
    srv = msg["server"]
    assert set(srv["models"]) == {"asr", "llm", "hand", "soma_seg"}
    assert all("ready" in m for m in srv["models"].values())
    assert "pico" in srv  # 없으면 None


def test_torque_off_asks_first_and_only_confirm_turns_it_off(brain, hub, client):
    hub.connect_all()
    fol = follower_a(hub)
    fol.torque(True)
    with connect(client) as ws:
        assert call(ws, "torque", {"slot": "follower_a", "on": False})["ok"]
        q = brain.snapshot()["question"]
        assert q and q["kind"] == "app"
        assert fol.torque_on is True  # 확인 전에는 안 꺼짐
        assert call(ws, "confirm_app", {"qid": q["qid"] + 1})["ok"] is False  # 다른 질문 번호
        assert fol.torque_on is True
        assert call(ws, "confirm_app", {"qid": q["qid"]})["ok"] is True
    assert fol.torque_on is False


def test_cancel_question_op(brain, hub, client):
    hub.connect_all()
    with connect(client) as ws:
        call(ws, "torque", {"slot": "follower_a", "on": False})
        q = brain.snapshot()["question"]
        assert call(ws, "cancel_question", {"qid": q["qid"]})["ok"]
    assert brain.snapshot()["question"] is None
    assert follower_a(hub).torque_on is not False


def test_teleop_op(brain, hub, client):
    hub.connect_all()
    brain.eyes([])  # 손 감지가 돌고 있어야 원격조작을 켠다 (B6 F5)
    with connect(client) as ws:
        assert call(ws, "teleop", {"pair": "a", "on": True})["ok"]
        assert hub.teleop.get("a") is True
        call(ws, "teleop", {"pair": "a", "on": False})
    assert not hub.teleop.get("a")


def test_run_app_cancels_pending_plan_question(brain, hub):
    """화면 버튼도 새 말처럼 — 기다리던 로봇 계획 질문은 취소된다 (옛 계획이 나중에 안 실행됨)."""
    brain.question = brain._new_q("plan", "옮길까요?", text="x", lat={})
    gen = brain.gen
    brain.run_app(server.ac.AppCommand("connect_all"))
    assert brain.question is None
    assert brain.gen == gen + 1


# ---------------- 보안: 주소 · 출처 ----------------
def test_ws_without_or_with_wrong_origin_is_refused(brain, hub, client):
    for origin in (None, "http://evil.example", "http://127.0.0.1:9999", "http://localhost:8502"):
        with pytest.raises(WebSocketDisconnect) as e:  # noqa: PT012
            with connect(client, origin=origin) as ws:
                ws.receive_json()
        assert e.value.code == 1008


def test_ws_localhost_origin_matching_host_is_ok(brain, hub, client):
    with connect(client, host="localhost:8502", origin="http://localhost:8502") as ws:
        assert ws.receive_json()["type"] in ("state", "state_error")


def test_ws_foreign_host_header_is_refused(brain, hub, client):
    with pytest.raises(Exception):  # noqa: B017, PT011 — Host 가 127.0.0.1 · localhost 가 아님
        with connect(client, host="evil.example", origin="http://evil.example") as ws:
            ws.receive_json()


def test_foreign_host_header_is_refused(brain, hub):
    with TestClient(
        server.create_app(brain, CFG, tick_s=None), base_url="http://evil.example"
    ) as c:
        assert c.get("/").status_code == 400
        assert c.get("/api/health").status_code == 400


def test_cross_site_get_is_refused(brain, hub, client):
    assert client.get("/", headers={"sec-fetch-site": "cross-site"}).status_code == 403
    assert client.get("/api/health", headers={"sec-fetch-site": "same-site"}).status_code == 403
    assert client.get("/", headers={"sec-fetch-site": "none"}).status_code == 200
    assert client.get("/api/health", headers={"sec-fetch-site": "same-origin"}).status_code == 200


def test_security_headers(brain, hub, client):
    h = client.get("/").headers
    assert h["x-content-type-options"] == "nosniff"
    assert h["x-frame-options"] == "DENY"
    assert "default-src 'self'" in h["content-security-policy"]
    assert h["cache-control"] == "no-store"
    # 진짜 서버(h11)는 앞뒤 공백이 있는 머리말 값을 거절한다 — TestClient 는 못 잡으므로 직접 본다
    assert all(v == v.strip() for v in h.values())


def test_server_only_binds_loopback(brain):
    cfg = from_dict({"server": {"port": 8555}})
    c = server.uvicorn_config(server.create_app(brain, cfg), cfg)
    assert c.host == HOST == "127.0.0.1"
    assert c.port == 8555
    # 설정 객체가 다른 주소를 들고 있어도 쓰지 않는다
    object.__setattr__(cfg, "host", "0.0.0.0")
    assert server.uvicorn_config(server.create_app(brain, cfg), cfg).host == "127.0.0.1"


# ---------------- 카메라 (MJPEG) ----------------
def test_mjpeg_streams_jpeg_frames(brain, hub):
    hub.connect_all()
    with make_client(brain, mjpeg_max_frames=2, mjpeg_fps=50.0) as c:
        r = c.get("/cam/top.mjpg")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("multipart/x-mixed-replace; boundary=frame")
    body = r.content
    assert body.count(b"--frame") == 2
    assert body.count(b"Content-Type: image/jpeg") == 2
    start = body.index(b"\xff\xd8")  # JPEG 시작
    assert start > 0 and b"\xff\xd9" in body


def test_mjpeg_unknown_slot_and_unconnected_camera(brain, hub, client):
    assert client.get("/cam/nope.mjpg").status_code == 404
    assert client.get("/cam/top.mjpg").status_code == 503  # 연결 전
    assert client.get("/cam/top.mjpg", headers={"sec-fetch-site": "cross-site"}).status_code == 403


# ---------------- 두뇌 시계 ----------------
def test_tick_thread_runs_and_survives_errors(brain, hub, monkeypatch):
    calls = []

    def tick():
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("시계 오류")

    monkeypatch.setattr(brain, "tick", tick)
    with make_client(brain, tick_s=0.02) as c:
        s = c.app.state.server
        assert wait_until(lambda: len(calls) >= 5)
        assert s.tick_error is None  # 오류 뒤에도 계속 돌아 지금은 정상
    n = len(calls)
    time.sleep(0.1)
    assert len(calls) == n  # 서버가 꺼지면 시계도 선다


def test_tick_error_is_shown_in_state(brain, hub, monkeypatch):
    monkeypatch.setattr(brain, "tick", lambda: (_ for _ in ()).throw(RuntimeError("멈춤")))
    with make_client(brain, tick_s=0.02) as c:
        assert wait_until(lambda: c.app.state.server.tick_error is not None)
        with connect(c) as ws:
            msg = ws.receive_json()
    assert "멈춤" in msg["server"]["tick_error"]


# ---------------- 실행 · 가져오기 ----------------
def test_mock_runtime_builds_and_connects():
    hub = runtime.build_hub(CFG, mock=True)
    try:
        rows = hub.connect_all()
        by = {r["slot"]: r for r in rows}
        assert all(by[s]["ok"] for s in ("follower_a", "leader_a", "follower_b", "leader_b"))
        assert all(by[s]["ok"] for s in ("left", "right", "side", "top"))
        assert by["gesture"].get("skip")  # 손짓 카메라는 설정에 없으면 건너뜀
    finally:
        hub.close()


def test_main_rejects_bad_config(tmp_path, capsys):
    from app.ui.v2 import __main__ as entry

    bad = tmp_path / "bad.yaml"
    bad.write_text("safety:\n  heartbeat_s: 0\n", encoding="utf-8")
    assert entry.main(["--mock", "--config", str(bad)]) == 2
    assert "설정 오류" in capsys.readouterr().err


def test_v2_ui_does_not_import_streamlit():
    code = (
        "import sys\n"
        "from app.ui.v2 import server, runtime, __main__\n"
        "assert 'streamlit' not in sys.modules, 'streamlit 을 불러옴'\n"
        "assert 'app.skills.registry' not in sys.modules or True\n"
    )
    r = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60
    )
    assert r.returncode == 0, r.stderr


# ---------------- 진짜 uvicorn: 127.0.0.1 에서 실제로 열림 ----------------
def test_real_uvicorn_serves_on_loopback(brain, hub):
    import socket

    import httpx
    import uvicorn
    from websockets.sync.client import connect as ws_connect

    try:
        with socket.socket() as s:
            s.bind((HOST, 0))
            port = s.getsockname()[1]
    except PermissionError:
        pytest.skip("샌드박스가 로컬 포트 열기를 막음 — 막지 않는 환경에서 실행해야 확인됨")
    cfg = from_dict({"server": {"port": port}}) if port >= 1024 else CFG
    app = server.create_app(brain, cfg, tick_s=None, snapshot_hz=20.0)
    srv = uvicorn.Server(server.uvicorn_config(app, cfg))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    try:
        assert wait_until(lambda: srv.started, timeout=10)
        r = httpx.get(f"http://127.0.0.1:{port}/api/health")
        assert r.status_code == 200 and r.json()["host"] == "127.0.0.1"
        sockets = [sk.getsockname()[0] for sv in srv.servers for sk in sv.sockets]
        assert sockets == ["127.0.0.1"]
        hub.connect_all()
        with ws_connect(f"ws://127.0.0.1:{port}/ws", origin=f"http://127.0.0.1:{port}") as ws:
            ws.send(json.dumps({"op": "stop", "args": {}, "id": "s"}))
            for _ in range(200):
                m = json.loads(ws.recv(timeout=5))
                if m.get("type") == "ack":
                    break
            assert m["ok"] is True
        assert hub.arm("follower_a").stopped
        with pytest.raises(Exception):  # noqa: B017, PT011 — Origin 없는 연결은 거절
            with ws_connect(f"ws://127.0.0.1:{port}/ws") as ws:
                ws.recv(timeout=3)
    finally:
        srv.should_exit = True
        t.join(timeout=10)


# ---------------- 화면 틀 (WBS 2.2, PRD F2) ----------------
STATIC = ROOT / "app" / "ui" / "v2" / "static"


def read_static(name):
    return (STATIC / name).read_text(encoding="utf-8")


def test_index_and_static_files_are_served(brain, hub, client):
    r = client.get("/")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert "써스데이" in r.text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/style.css").status_code == 200
    assert client.get("/static/없는파일.js").status_code == 404
    assert client.get("/static/../server.py").status_code in (400, 404)  # 폴더 밖은 안 줌


def test_frame_has_four_tabs_in_order():
    import re

    html = read_static("index.html")
    tabs = re.findall(r'<button class="tab" role="tab"[^>]*data-tab="(\w+)"', html)
    assert tabs == ["main", "log", "graph", "settings"]
    for name in tabs:
        assert f'id="tab-{name}"' in html and f'aria-controls="tab-{name}"' in html


def test_stop_button_is_in_the_top_bar_outside_every_tab_panel():
    """■ 정지는 탭 안에 없다 — 탭을 바꿔도 같은 자리 (F2)."""
    import re

    html = read_static("index.html")
    header = html[html.index("<header") : html.index("</header>")]
    assert 'id="stop-btn"' in header
    for panel in re.findall(r'<section class="panel".*?</section>', html, flags=re.S):
        assert "stop-btn" not in panel
    assert html.count('id="stop-btn"') == 1


def test_buttons_are_at_least_44px_and_colors_follow_the_palette():
    import re

    css = read_static("style.css")
    assert "--tap: 44px" in css
    for sel in (".tab {", ".btn {"):
        block = css[css.index(sel) :].split("}", 1)[0]
        assert "min-height: var(--tap)" in block, sel
    stop = css[css.index(".btn-stop {") :].split("}", 1)[0]
    assert float(re.search(r"min-height: (\d+)px", stop).group(1)) >= 44
    # 어두운 바탕 · 하늘색 강조 · 주황 = 진행 중 · 빨강 = 정지
    for name in ("--bg: #0b0f14", "--accent: #38bdf8", "--busy: #fb923c", "--stop: #ef4444"):
        assert name in css


def test_page_obeys_its_own_csp_no_inline_script_or_style():
    import re

    html = read_static("index.html")
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html)  # 속이 있는 script 없음
    assert " style=" not in html and "<style" not in html
    assert "onclick=" not in html.lower()
    js = read_static("app.js")
    assert "innerHTML" not in js and "eval(" not in js  # 글자는 textContent 로만


def test_screen_only_sends_known_ops_and_has_no_plan_approval():
    """화면 코드가 보내는 조작은 서버 OPS 안에만 있다. 로봇 계획을 승인하는 버튼은 없다."""
    import re

    js = read_static("app.js")
    html = read_static("index.html")
    used = set(re.findall(r'HB\.send\("(\w+)"', js)) | set(re.findall(r'op: "(\w+)"', js))
    assert used and used <= server.OPS
    ojs = read_static("ops.js")  # 운영 탭
    oused = set(re.findall(r'act\(\w+, "(\w+)"', ojs))
    assert oused == {"torque", "teleop"} and oused <= server.OPS
    cjs = read_static("confirm.js")  # 토크 끄기 확인 창
    assert set(re.findall(r'answer\("(\w+)"', cjs)) == {"confirm_app", "cancel_question"}
    sjs = read_static("settings.js")  # 설정 탭: act(버튼, "조작", ...) 과 HB.send("조작", ...)
    sused = set(re.findall(r'HB\.send\("(\w+)"', sjs))
    sused |= set(re.findall(r'act\([\w.]+, "(\w+)"', sjs))
    sused |= set(re.findall(r'"(\w+_arm)"', sjs))  # 켜짐 여부에 따라 고르는 조작
    need = {"connect_all", "disconnect_all", "connect_arm", "disconnect_arm"}
    assert need | {"torque", "teleop", "say"} <= sused
    assert sused <= server.OPS
    kjs = read_static("calib.js")  # 카메라 보정: send(자리, "조작", ...)
    assert set(re.findall(r'send\(slot, "(\w+)"', kjs)) == {"calib_check", "calib_fit"}
    assert "innerHTML" not in kjs
    assert {"stop", "release", "beat"} <= used
    labels = re.findall(r"<button[^>]*>([^<]*)</button>", html)
    assert labels
    for label in labels:  # 버튼 글자에 승인 · 확인 · 실행 · 응이 없다 (토크 확인 창은 작업 2.4)
        assert not re.search(r"승인|실행|응\b|예\b|허락", label), label
    assert not re.search(
        r"approve|run_plan|start_job", js, flags=re.I
    )  # 상태 이름 EXECUTE 는 괜찮다


def test_settings_tab_structure():
    """설정 탭: 인라인 없음 · textContent 만 · 승인 버튼 없음 · 장치 칸이 다 있다."""
    import re

    html = read_static("index.html")
    sjs = read_static("settings.js")
    for ident in (
        "connect-all", "disconnect-all", "conn-rows", "arm-cards", "teleop-cards",
        "cam-cards", "model-list", "pico-card", "text-form", "text-input",
    ):  # fmt: skip
        assert f'id="{ident}"' in html, ident
    assert "/static/settings.js" in html
    assert "innerHTML" not in sjs and "eval(" not in sjs and "insertAdjacentHTML" not in sjs
    assert "style=" not in sjs
    # 토크 끄기 · 원격조작을 켜지 못하는 이유는 글자로 보인다
    assert "block" in sjs
    # 글자 칸은 들은 말과 같은 길 (질문 번호 seen_q 를 같이 보낸다)
    assert "seen_q" in sjs
    for slot in ("follower_a", "leader_a", "follower_b", "leader_b", "gesture"):
        assert slot in sjs
    assert not re.search(r"approve|confirm_plan|run_plan", sjs, flags=re.I)


# ---------------- 토크 끄기 확인 창 (작업 2.4, F6) ----------------
def test_app_question_carries_remaining_seconds(brain, hub, client):
    hub.connect_all()
    follower_a(hub).torque(True)
    with connect(client) as ws:
        call(ws, "torque", {"slot": "follower_a", "on": False})
    q = brain.snapshot()["question"]
    assert q["kind"] == "app" and 0 < q["remaining_s"] <= 10.0  # 화면 시계와 무관한 남은 시간


def test_only_stop_turns_torque_off_without_confirmation(brain, hub, client):
    """확인 없이 토크가 꺼지는 길은 ■ 정지(리더 토크 풀기) 하나뿐이다."""
    hub.connect_all()
    arms = {s: hub.arm(s) for s in ("follower_a", "leader_a", "follower_b", "leader_b")}
    for a in arms.values():
        a.torque(True)
    with connect(client) as ws:
        for slot in arms:
            call(ws, "torque", {"slot": slot, "on": False})  # 묻기만 한다
            call(ws, "confirm_app", {"qid": 99999})  # 다른 질문 번호
        call(ws, "cancel_question", {})
        call(ws, "say", {"text": "팔 1 토크 꺼 줘"})
        call(ws, "say", {"text": "응"})  # 질문이 없으면 받지 않는다
        call(ws, "teleop", {"pair": "a", "on": True})
        call(ws, "teleop", {"pair": "a", "on": False})
        assert call(ws, "release", {"stop_seq": hub.stop_seq})["ok"]
        call(ws, "beat")
        call(ws, "connect_all")
        assert all(a.torque_on is True for a in arms.values())  # 하나도 안 꺼졌다
        assert call(ws, "stop")["ok"]
    assert arms["leader_a"].torque_on is False and arms["leader_b"].torque_on is False
    assert arms["follower_a"].torque_on is True  # 팔로워는 그 자리에 세운다 (토크 유지)


def test_torque_confirmation_times_out_and_leaves_torque_on(brain, hub, client):
    hub.connect_all()
    fol = follower_a(hub)
    fol.torque(True)
    with connect(client) as ws:
        call(ws, "torque", {"slot": "follower_a", "on": False})
    assert brain.snapshot()["question"] is not None
    real = brain.app.clock
    brain.app.clock = lambda: real() + 11  # 10초가 지남
    brain.tick()
    assert brain.snapshot()["question"] is None and fol.torque_on is True


def test_confirm_window_is_global_and_never_covers_stop():
    import re

    html = read_static("index.html")
    css = read_static("style.css")
    assert 'id="confirm-modal"' in html and 'role="alertdialog"' in html
    assert "aria-modal" not in html  # ■ 정지를 보조기기에서 숨기지 않는다
    assert html.index('id="confirm-modal"') > html.index('id="stop-btn"')
    assert "/static/confirm.js" in html
    # 창은 맨 위 줄(■ 정지) 아래 층이다
    z = lambda sel: int(re.search(sel + r" \{[^}]*?z-index: (\d+)", css, re.S).group(1))  # noqa: E731
    assert z(r"\.modal") < z(r"\.topbar")
    cjs = read_static("confirm.js")
    assert "innerHTML" not in cjs and "eval(" not in cjs
    assert 'kind === "app"' in cjs  # 로봇 계획 질문은 이 창에서 대답하지 않는다
    assert "받치고 있어요, 끄기" in html and ">취소<" in html
    # 취소가 기본 선택
    assert '$("#confirm-cancel").focus()' in cjs


# ---------------- 운영 탭 (작업 2.6, F3) ----------------
def test_ops_tab_structure():
    """운영 탭: 카메라 4 · 6단계 막대 · 단계 목록 · 팔 · 원격조작. 인라인 없음, 승인 버튼 없음."""
    import re

    from app.core.brain import STAGES

    html = read_static("index.html")
    ojs = read_static("ops.js")
    for ident in ("cam-big", "cam-small", "stage-bar", "step-list", "ops-arms", "doing", "missing",
                  "hand-line", "ear-chip", "fsm-chip"):  # fmt: skip
        assert f'id="{ident}"' in html, ident
    assert "/static/ops.js" in html
    assert re.search(r"const STAGES = \[([^\]]*)\]", ojs).group(1).replace('"', "").replace(
        " ", ""
    ) == ",".join(STAGES)  # 막대 이름이 두뇌의 6단계와 같다
    assert "innerHTML" not in ojs and "eval(" not in ojs and "style=" not in ojs
    # 위 카메라를 크게, 손목 2대 · 측면을 작게, 영상은 운영 탭이 보일 때만 받는다
    assert 'const BIG = "top"' in ojs and 'const SMALL = ["left", "right", "side"]' in ojs
    assert 'HB.tab === "main"' in ojs
    # 작업 중에는 팔로워 토크를 끌 수 없다 (버튼을 잠그고 이유를 툴팁으로)
    assert "작업 중에는 팔로워 토크를 끌 수 없어요" in ojs
    assert not re.search(r"approve|confirm_plan|run_plan|start_job", ojs, flags=re.I)


def test_snapshot_stage_follows_each_step_for_progress_bar(brain, hub, client):
    """말 한 마디에 진행 막대가 단계마다 바뀐다: snapshot.stage 가 마지막 단계 번호를 따른다."""
    seen = []
    with connect(client) as ws:
        call(ws, "say", {"text": "정리해 줘"})
        snap = brain.snapshot()
        seen.append(snap["stage"])
    assert snap["stages"] == ["듣기", "계획", "가드레일", "확인", "실행", "결과"]
    assert seen[0] is not None and 0 <= seen[0] <= 5
    assert any(step["k"] == "hear" for step in snap["steps"])  # 첫 줄은 "듣기" 단계


# ---------------- 겹쳐 그리기 (작업 2.7, F12) ----------------
def _state_overlay(client):
    with connect(client) as ws:
        msg = ws.receive_json()
        while msg.get("type") != "state":
            msg = ws.receive_json()
    return msg["overlay"]


def test_state_carries_overlay_with_zone_slots_and_unknown_note(brain, hub, client):
    shapes = _state_overlay(client)
    kinds = [s["kind"] for s in shapes]
    assert kinds.count("zone") == 1 and kinds.count("slot") == 9
    assert {s["state"] for s in shapes if s["kind"] == "slot"} == {"unknown"}
    assert any(s["kind"] == "note" and "칸 상태 모름" in s["text"] for s in shapes)


def test_overlay_follows_brain_hands(brain, hub, client):
    brain.eyes([(320, 240)])
    hands = [s for s in _state_overlay(client) if s["kind"] == "hand"]
    assert len(hands) == 1 and hands[0]["center"] == [0.5, 0.5]


def test_overlay_uses_world_state_when_present(brain, hub, client, monkeypatch):
    ws = {"valid": True, "slots": {"S1": {"occupied_by": "soma_v_0"}}, "objects": []}
    monkeypatch.setattr(brain.parts, "world_state", lambda: ws, raising=False)
    states = {s["id"]: s["state"] for s in _state_overlay(client) if s["kind"] == "slot"}
    assert states["S1"] == "full" and states["S2"] == "unknown"


def test_overlay_error_does_not_break_state_message(brain, hub, client):
    class Boom:
        def shapes(self, **kw):
            raise RuntimeError("x")

    client.app.state.server._overlay = Boom()
    shapes = _state_overlay(client)
    assert shapes and shapes[0]["kind"] == "note" and "오류" in shapes[0]["text"]


def test_screen_draws_overlay_shapes_with_canvas_only():
    """겹쳐 그리기는 canvas 로만. 서버 도형은 상태 소식(overlay)으로 받고, 승인 같은 조작은 없다."""
    ojs = read_static("ops.js")
    ajs = read_static("app.js")
    assert "HB.overlay = msg.overlay" in ajs
    assert "function drawOverlay" in ojs and 'el("canvas", "overlay")' in ojs
    assert 'aria-hidden", "true"' in ojs  # 그림은 보조기기에 읽히지 않고, 설명은 글 줄(범례)로 있다
    for kind in ("zone", "slot", "hand", "note"):
        assert f's.kind === "{kind}"' in ojs
    assert "pointer-events: none" in read_static(
        "style.css"
    )  # 그림이 영상 아래 클릭을 가로채지 않는다


# ---------------- 기록 · 그래프 (작업 2.8, F5) ----------------
def test_api_log_is_empty_but_well_formed_before_anything_happens(brain, hub, client):
    r = client.get("/api/log")
    assert r.status_code == 200
    body = r.json()
    assert body["events"] == [] and body["stage_times"] == [] and body["temps"] == {}
    assert body["steps"] == [] and body["to_file"] is False and body["write_error"] is None


def test_api_log_returns_measured_values_only(brain, hub, client):
    # 움직임을 재지 못한 사건(거절): 움직임 칸은 None 이라 화면이 빈칸으로 둔다
    brain.log.event("바이올린 꺼내", "REJECT", {"asr": 120, "plan": 800, "gate": 5})
    brain.log.event("정리해", "OK", {"asr": 100, "plan": 700, "gate": 4, "motion": 3000})
    brain.log.step("hear", "THINK", "들었어요")
    body = client.get("/api/log").json()
    assert [e["kind"] for e in body["events"]] == ["거절", "완료"]
    assert body["events"][0]["total"] is None and body["events"][1]["total"] == 3804
    assert body["stage_times"][0]["motion"] is None
    assert body["stage_times"][1] == {
        "label": "정리해", "asr": 100, "plan": 700, "gate": 4, "motion": 3000,
    }  # fmt: skip
    assert body["steps"][-1]["t"] == "들었어요"


def test_api_log_temps_come_as_seconds_ago_and_unread_stays_none(brain, hub, client):
    now = brain.clock()
    brain.log.add_temps("follower_a", [30.0, 41.0, None], t=now - 20)
    brain.log.add_temps("follower_a", [None, None, None], t=now - 10)  # 못 읽은 때
    pts = client.get("/api/log").json()["temps"]["follower_a"]
    assert [p["max"] for p in pts] == [41.0, None]
    assert 19 < pts[0]["ago_s"] < 22 and 9 < pts[1]["ago_s"] < 12


def test_api_log_thins_long_temperature_history_but_keeps_newest(brain, hub, client):
    now = brain.clock()
    for i in range(server.LOG_TEMP_POINTS * 3 + 1):
        brain.log.add_temps("leader_a", [float(i % 50)], t=now - (server.LOG_TEMP_POINTS * 3 - i))
    pts = client.get("/api/log").json()["temps"]["leader_a"]
    assert len(pts) <= server.LOG_TEMP_POINTS
    assert pts[-1]["ago_s"] < 1.5  # 가장 새 점은 남는다


def test_api_log_is_refused_from_other_sites(brain, hub, client):
    assert client.get("/api/log", headers={"sec-fetch-site": "cross-site"}).status_code == 403
    assert client.get("/api/log", headers={"sec-fetch-site": "same-origin"}).status_code == 200


def test_mock_hub_temperatures_reach_the_event_log(tmp_path):
    h = runtime.build_mock_hub(CFG)
    h.arm_hz, h.temp_s = 100.0, 0.05
    try:
        b = runtime.build_brain(CFG, h, log_dir=tmp_path)
        assert b.log.log_dir == tmp_path and h.on_temps == b.log.add_temps
        h.connect_all()
        assert wait_until(lambda: "follower_a" in b.log.temps())
        assert b.log.temps()["follower_a"][0]["max"] is not None
        b.log.event("확인", "OK", {"motion": 1})
        assert list(tmp_path.glob("*.jsonl"))  # 사건은 날짜별 파일에도 덧붙는다
        assert not any("temps" in f.read_text(encoding="utf-8") for f in tmp_path.glob("*.jsonl"))
    finally:
        h.close()


def test_log_and_graph_tabs_are_wired_and_safe():
    html = read_static("index.html")
    ljs = read_static("log.js")
    for ident in ("log-important", "log-full", "log-show-all", "log-full-card", "graph-stages",
                  "graph-temps", "graph-stages-text", "graph-temps-text"):  # fmt: skip
        assert f'id="{ident}"' in html, ident
    assert "/static/log.js" in html and "작업 2.8 에서 붙어요" not in html
    assert "innerHTML" not in ljs and "eval(" not in ljs and "style=" not in ljs
    assert "/api/log" in ljs
    assert "hidden" in html.split('id="log-full-card"')[1].split(">")[0]  # 전체 로그는 따로 연다


# ---------------- 녹화 버튼 · "녹화 중" 표시 · 말 명령 (작업 2.11, F14) ----------------
def rec_brain(hub, tmp_path, **kw):
    from app.core.recorder import Recorder

    recorder = Recorder(
        hub,
        root=tmp_path / "recordings",
        photos_dir=tmp_path / "photos",
        fps=20,
        free_bytes=lambda p: 50 * 10**9,
        **kw,
    )
    return br.Brain(hub, parts(), config=CFG, recorder=recorder), recorder


def connected_cams(hub):
    hub.connect_all()
    assert wait_until(lambda: all(hub.frame(c)[0] is not None for c in ("top", "left", "right")))


def test_record_buttons_start_photo_and_stop_a_recording(hub, tmp_path):
    brain, recorder = rec_brain(hub, tmp_path)
    connected_cams(hub)
    with make_client(brain) as c, connect(c) as ws:
        ack = call(ws, "record_start")
        assert ack["ok"] and "시작" in ack["msg"]
        assert wait_until(lambda: brain.snapshot()["record"]["recording"])
        assert wait_until(lambda: brain.snapshot()["record"]["frames"].get("top", 0) >= 3)
        assert call(ws, "record_start")["ok"] is False  # 두 번 시작은 안 됨
        assert call(ws, "photo")["ok"]
        ack = call(ws, "record_stop")
        assert ack["ok"] and not brain.snapshot()["record"]["recording"]
        last = brain.snapshot()["record"]["last"]
        assert last["reason"] == "stopped" and last["lines"] >= 3
    assert list((tmp_path / "photos").glob("*.png"))
    assert (tmp_path / "recordings" / last["dir"] / "top.mp4").exists()
    assert not (tmp_path / "recordings" / last["dir"] / "side.mp4").exists()


def test_record_without_cameras_says_why_and_stop_when_idle_says_so(hub, tmp_path):
    brain, _ = rec_brain(hub, tmp_path)  # 카메라를 연결하지 않았다
    with make_client(brain) as c, connect(c) as ws:
        ack = call(ws, "record_start")
        assert ack["ok"] is False and "카메라" in ack["msg"]
        ack = call(ws, "record_stop")
        assert ack["ok"] is False and "녹화 중이 아니에요" in ack["msg"]
        assert call(ws, "photo")["ok"] is False


def test_snapshot_record_is_none_without_a_recorder_and_buttons_say_so(brain, hub, client):
    assert brain.snapshot()["record"] is None
    with connect(client) as ws:
        ack = call(ws, "record_start")
    assert ack["ok"] is False and "없어요" in ack["msg"]


def test_state_message_carries_recording_status(hub, tmp_path):
    brain, recorder = rec_brain(hub, tmp_path)
    connected_cams(hub)
    with make_client(brain) as c:
        assert recorder.start()["ok"]
        with connect(c) as ws:
            msg = ws.receive_json()
            while msg.get("type") != "state":
                msg = ws.receive_json()
        recorder.stop()
    assert msg["snapshot"]["record"]["recording"] is True
    assert msg["snapshot"]["record"]["max_s"] == CFG.record_max_minutes * 60


def test_record_buttons_do_not_cancel_a_robot_question_or_torque_confirm(hub, tmp_path):
    brain, _ = rec_brain(hub, tmp_path)
    connected_cams(hub)
    brain.question = brain._new_q("plan", "옮길까요?", text="x", lat={})
    qid = brain.question["qid"]
    brain.run_app(ac.AppCommand("photo"))
    brain.run_app(ac.AppCommand("record_start"))
    brain.run_app(ac.AppCommand("record_stop"))
    assert (
        brain.question is not None and brain.question["qid"] == qid
    )  # 로봇이 묻는 중이어도 그대로
    brain.question = None
    # 토크 끄기 확인을 기다리는 중에도 녹화 버튼은 그 확인을 지우지 않는다
    hub.connect_arm("follower_a", "MOCK-follower_a")
    brain.run_app(ac.AppCommand("torque", target="follower_a", on=False))
    assert brain.app.pending is not None and brain.question["kind"] == "app"
    brain.run_app(ac.AppCommand("record_start"))
    assert brain.app.pending is not None and brain.question["kind"] == "app"
    brain.run_app(ac.AppCommand("record_stop"))
    # 다른 앱 조작은 여전히 확인을 취소한다 (질문 자리는 하나)
    brain.run_app(ac.AppCommand("connect_all"))
    assert brain.app.pending is None


def test_spoken_record_commands_use_the_same_recorder_and_are_not_stop_words(hub, tmp_path):
    from app.core.estop import is_stop_command

    for phrase in ("녹화 시작해 줘", "녹화 끝", "사진 찍어 줘"):
        assert not is_stop_command(phrase), phrase  # 정지 말로 잡히면 팔이 멈춘다
    brain, recorder = rec_brain(hub, tmp_path)
    connected_cams(hub)
    assert brain.hear(br.Utterance(text="녹화 시작해 줘", source="text")) == "app"
    assert recorder.recording
    assert brain.hear(br.Utterance(text="사진 찍어 줘", source="text")) == "app"
    assert list((tmp_path / "photos").glob("*.png"))
    assert brain.hear(br.Utterance(text="녹화 끝", source="text")) == "app"
    assert not recorder.recording and not brain.hub.estop  # 팔은 멈추지 않았다
    assert brain.hear(br.Utterance(text="녹화 멈춰", source="text")) != "app"  # 이건 정지 명령


def test_closing_the_server_finishes_a_recording(hub, tmp_path):
    brain, recorder = rec_brain(hub, tmp_path)
    connected_cams(hub)
    with make_client(brain):
        assert recorder.start()["ok"]
    assert not recorder.recording
    assert recorder.last["reason"] == "stopped" and recorder.last["ended"]


def test_downloads_follow_the_recorders_folders(hub, tmp_path):
    brain, recorder = rec_brain(hub, tmp_path)
    connected_cams(hub)
    recorder.start()
    time.sleep(0.2)
    recorder.stop()
    with make_client(brain) as c:
        names = [r["name"] for r in c.get("/api/recordings").json()["recordings"]]
        assert names == [recorder.last["dir"]]
        assert c.get(f"/api/recordings/{names[0]}/original.zip").status_code == 200
    assert (tmp_path / "exports").is_dir()  # 만든 파일은 녹화 폴더 옆 exports 에


def test_build_brain_wires_a_recorder_under_the_given_folder(tmp_path):
    h = runtime.build_mock_hub(CFG)
    try:
        b = runtime.build_brain(CFG, h, log_dir=None, record_dir=tmp_path)
        assert (
            b.recorder.root == tmp_path / "recordings"
            and b.recorder.photos_dir == tmp_path / "photos"
        )
        assert b.recorder.fps == CFG.record_fps and b.recorder.max_s == CFG.record_max_minutes * 60
        assert b.app.recorder.recorder is b.recorder
        assert b.snapshot()["record"]["recording"] is False
    finally:
        h.close()


def test_record_ui_is_wired_and_safe():
    html = read_static("index.html")
    ojs = read_static("ops.js")
    for ident in ("rec-chip", "rec-toggle", "photo-btn", "rec-info"):
        assert f'id="{ident}"' in html, ident
    assert html.index('id="rec-chip"') < html.index(
        'id="tab-main"'
    )  # 맨 위 줄 → 모든 탭에서 보인다
    assert "record_start" in ojs and "record_stop" in ojs and '"photo"' in ojs
    assert "innerHTML" not in ojs and "style=" not in ojs


def test_warm_llm_loads_model_in_background(monkeypatch):
    """앱을 켤 때 Phi 를 뒤에서 미리 읽는다. 모델이 없으면 아무것도 안 한다."""
    from app.ui import ai
    from app.vision import backend

    seen = []
    monkeypatch.setattr(ai, "model_path", lambda key: "M" if key == "llm" else None)
    monkeypatch.setattr(ai, "default_device", lambda key: "GPU")
    monkeypatch.setattr(backend, "llm_warm", lambda path, device: seen.append((path, device)))
    t = runtime.warm_llm()
    t.join(2)
    assert seen == [("M", "GPU")]
    monkeypatch.setattr(ai, "model_path", lambda key: None)
    assert runtime.warm_llm() is None


def test_model_loading_locks_are_per_model():
    """Codex 검증: Phi 를 읽는 동안 Whisper 는 기다리지 않고, 같은 모델은 한 번만 읽는다."""
    from app.vision import backend

    started, release, made = threading.Event(), threading.Event(), []

    def slow():
        started.set()
        release.wait(2)
        made.append("llm")
        return "LLM"

    backend._CACHE.pop("t-llm", None)
    backend._CACHE.pop("t-asr", None)
    t = threading.Thread(target=backend._get, args=("t-llm", slow))
    t.start()
    started.wait(2)
    assert backend._get("t-asr", lambda: "ASR") == "ASR"  # Phi 가 아직 읽는 중이어도 바로
    release.set()
    t.join(2)
    assert backend._get("t-llm", slow) == "LLM" and made == ["llm"]
    backend._CACHE.pop("t-llm", None)
    backend._CACHE.pop("t-asr", None)


def test_side_palm_view_runs_only_after_side_frames_were_sent(brain, hub):
    """Codex R-F7 (12/11): 측면 손바닥 추론은 측면 영상을 실제로 보낸 뒤에만 부른다."""
    hub.connect_all()
    calls = []
    brain.palm_side_view = lambda: calls.append(1)
    app = server.create_app(
        brain, CFG, snapshot_hz=50.0, tick_s=None, mjpeg_max_frames=2, mjpeg_fps=50.0
    )
    srv = app.state.server
    assert srv.overlay_side_shapes() == [] and calls == []  # 아무도 측면 영상을 안 받음
    with TestClient(app, base_url=ORIGIN) as c:
        assert c.get("/cam/side.mjpg").status_code == 200
    srv.overlay_side_shapes()
    assert calls == [1]


def test_finish_waiting_in_line_carries_the_stop_number(brain, hub, client, monkeypatch):
    """종료도 받아들인 순간의 정지 번호를 싣는다 (Codex F1)."""
    got = []
    monkeypatch.setattr(brain, "finish", lambda seen=None: got.append(seen) or {"ok": True})
    with connect(client) as ws:
        assert call(ws, "finish")["ok"]
    assert got == [hub.stop_seq]


def test_release_passes_the_arms_the_person_saw(brain, hub, client, monkeypatch):
    got = []
    real = brain.release
    monkeypatch.setattr(
        brain, "release", lambda s, holds_seen=None: got.append(holds_seen) or real(s)
    )
    with connect(client) as ws:
        call(ws, "release", {"stop_seq": hub.stop_seq, "holds": ["follower_1"]})
        assert not call(ws, "release", {"stop_seq": hub.stop_seq, "holds": "follower_1"})["ok"]
    assert got == [["follower_1"]]


def test_an_old_page_cannot_release_an_arm_it_does_not_show(brain, hub, client):
    """선 팔 목록을 안 보내는 예전 화면은 사람이 확인할 팔을 못 푼다 (R20-F13)."""
    hub.connect_all()
    with connect(client) as ws:
        hub.hold_arm("follower_1", "부하")
        ack = call(ws, "release", {"stop_seq": hub.stop_seq})
        assert not ack["ok"] and "새로고침" in ack["msg"]
        assert "follower_1" in hub.arm_holds
        ack = call(ws, "release", {"stop_seq": hub.stop_seq, "holds": ["follower_1"]})
        assert ack["ok"] and not hub.arm_holds
