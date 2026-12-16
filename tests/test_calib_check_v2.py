"""한방 v2 카메라 보정 검사 · 다시 맞추기 · 기록 (app/ui/v2/calib.py).

가짜 카메라 + 가짜 마커 검출(table_calib.detect 를 바꿈). 계산은 table_calib 그대로.
파일은 모두 임시 폴더 — 이 PC 의 logs/ 와 팀 config/ 는 쓰지 않는다.
"""

import shutil
import time
from types import SimpleNamespace

import numpy as np
import pytest
import yaml

from app.core.config_v2 import from_dict
from app.core.world_loop import WorldLoop
from app.ui.v2 import calib as cal
from app.ui.v2 import runtime, server
from app.vision import table_calib as tc
from app.vision import world_state as vw

CFG = from_dict(None)
TEAM = yaml.safe_load(tc.TEAM_PATH.read_text(encoding="utf-8"))
MARKERS = TEAM["markers"]
TOP_H = np.asarray(TEAM["cameras"]["front"]["H"], float)


def fake_markers(h=TOP_H, shift_px=(0.0, 0.0), ids=(0, 1, 2, 3)):
    """H 로 보는 카메라가 shift_px 만큼 밀렸을 때 보이는 마커 모서리 픽셀."""
    inv = np.linalg.inv(h)
    out = {}
    for i in ids:
        mm = tc.ideal_corners(MARKERS["centers_mm"][i], MARKERS["size_mm"])
        out[i] = tc.apply_h(inv, mm) + np.asarray(shift_px, float)
    return out


def wait_until(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


@pytest.fixture
def view(monkeypatch):
    """지금 카메라에 보이는 마커 (view["markers"] 를 바꾼다)."""
    state = {"markers": fake_markers()}
    monkeypatch.setattr(tc, "detect", lambda rgb, *a, **k: state["markers"])
    return state


@pytest.fixture
def hub():
    h = runtime.build_mock_hub(CFG)
    yield h
    h.close()


def connect_top(hub):
    assert hub.connect_cam("top", "usb:4").ok
    assert wait_until(lambda: hub.frame_time("top") > 0)


@pytest.fixture
def paths(tmp_path):
    team = tmp_path / "team.yaml"
    shutil.copy(tc.TEAM_PATH, team)
    return {
        "team": team,
        "local": tmp_path / "logs" / "camera_calibration.yaml",
        "history": tmp_path / "logs" / cal.HISTORY_NAME,
    }


@pytest.fixture
def changed():
    return []


@pytest.fixture
def monitor(hub, paths, changed):
    return cal.CalibMonitor(hub, on_change=changed.append, settle_s=0.0, grab_s=1.0, **paths)


def result(monitor, slot="top"):
    return monitor.status()["cameras"][slot]["result"]


# ---------------- 시작 검사 ----------------
@pytest.mark.parametrize(
    "markers, status",
    [
        (fake_markers(), "ok"),
        (fake_markers(shift_px=(20, 0)), "warn"),
        (fake_markers(ids=(0,)), "unknown"),
    ],
)
def test_startup_check_runs_once_per_connection(view, hub, monitor, markers, status):
    view["markers"] = markers
    monitor.poll()
    assert result(monitor) is None  # 카메라가 없으면 검사하지 않는다
    connect_top(hub)
    monitor.poll()
    monitor.poll()
    r = result(monitor)
    assert r["status"] == status
    if status == "warn":
        assert sorted(r["err_mm"]) == [0, 1, 2, 3] and r["max_mm"] > tc.WARN_MM
    rows = monitor.history()
    assert len(rows) == 1 and rows[0]["kind"] == "check" and rows[0]["result"] == status
    assert rows[0]["source"] == "팀" and rows[0]["date"] == TEAM["cameras"]["front"]["date"]

    connect_top(hub)  # 다시 연결하면 앞 결과는 지우고 다시 검사
    assert result(monitor) is None
    monitor.poll()
    assert len(monitor.history()) == 2


def test_check_button_and_disconnected_camera(view, hub, monitor):
    assert monitor.check("side")["ok"] is False
    connect_top(hub)
    ack = monitor.check("top")
    assert ack["ok"] and ack["status"] == "ok"
    assert monitor.history()[0]["err_mm"]["0"] < 1.0


# ---------------- 다시 맞추기 ----------------
def test_fit_saves_local_value_and_app_accepts_it(view, hub, monitor, paths, changed):
    connect_top(hub)
    view["markers"] = fake_markers(shift_px=(20, 0))
    team_before = paths["team"].read_bytes()
    ack = monitor.fit("top")
    assert ack["ok"], ack
    assert changed == ["top"]
    assert paths["team"].read_bytes() == team_before  # 팀 값은 그대로
    saved = yaml.safe_load(paths["local"].read_text(encoding="utf-8"))["cameras"]["front"]
    assert saved["image_size"] == [640, 480] and len(saved["markers_mm"]) == 4
    H, size = monitor.top_h()  # 작업대 보기가 쓰는 판단(load_top_h)이 이 PC 값을 받는다
    assert size == (640, 480) and not np.allclose(H, TOP_H)
    assert result(monitor)["status"] == "ok" and result(monitor)["source"] == "이 PC"
    row = monitor.history()[0]
    assert (row["kind"], row["result"], row["source"]) == ("recalibrate", "saved", "팀")
    assert max(row["err_mm"].values()) > tc.WARN_MM  # 다시 맞추기 전 어긋남
    assert len(row["moved_mm"]) == 4 and min(row["moved_mm"]) > tc.WARN_MM


def test_local_value_without_marker_record_is_still_refused():
    """어느 좌표 · 화면 크기로 맞췄는지 없는 옛 '이 PC' 값은 계속 받지 않는다."""
    cam = {"H": TOP_H.tolist(), "source": "이 PC"}
    cfg = {"markers": MARKERS, "cameras": {"front": cam}}
    assert "이 PC" in vw.calibration_problem(cfg)
    cam["image_size"] = [640, 480]
    cam["markers_mm"] = {0: [0, 0], 1: [530, 0], 2: [530, 380], 3: [0, 380]}  # 11/30 옛 좌표
    assert "이 PC" in vw.calibration_problem(cfg)
    # 12/16 전 이 PC 값: 마커 크기를 안 적었고 50mm 마커 중심으로 맞췄다 → H 는 그대로 맞다
    cam["markers_mm"] = {0: [555, 395], 1: [25, 395], 2: [25, 25], 3: [555, 25]}
    assert vw.calibration_problem(cfg) is None
    # 80mm 마커 중심인데 크기를 안 적었으면 어느 마커로 맞췄는지 몰라 받지 않는다
    cam["markers_mm"] = MARKERS["centers_mm"]
    assert "이 PC" in vw.calibration_problem(cfg)
    cam["marker_size_mm"] = 80.0
    assert vw.calibration_problem(cfg) is None


def test_marker_centers_follow_marker_size():
    """마커 바깥 모서리를 격자 모서리에 붙이므로 중심은 모서리에서 한 변의 절반 안쪽 (12/16 80)."""
    assert vw.d16_centers(80.0) == {0: (540, 380), 1: (40, 380), 2: (40, 40), 3: (540, 40)}
    assert vw.d16_centers(50.0) == {0: (555, 395), 1: (25, 395), 2: (25, 25), 3: (555, 25)}
    assert (
        MARKERS["size_mm"] == 80.0
        and {int(k): tuple(v) for k, v in MARKERS["centers_mm"].items()} == vw.D16_MARKERS
    )


def test_fit_with_missing_marker_saves_nothing(view, hub, monitor, paths, changed):
    connect_top(hub)
    view["markers"] = fake_markers(ids=(0, 1, 2))
    ack = monitor.fit("top")
    assert ack["ok"] is False and "안 보임: [3]" in ack["msg"]
    assert not paths["local"].exists() and changed == []
    row = monitor.history()[0]
    assert (row["kind"], row["result"]) == ("recalibrate", "refused") and "3" in row["reason"]


def test_fit_refuses_swapped_cameras_until_forced(view, hub, monitor, paths):
    connect_top(hub)  # 위 자리에 측면 카메라 화면이 잡힌 경우 (12/07 번호 바뀜)
    view["markers"] = fake_markers(h=np.asarray(TEAM["cameras"]["side"]["H"], float))
    ack = monitor.fit("top")
    assert ack["ok"] is False and ack["swap"] and not paths["local"].exists()
    assert monitor.fit("top", force=True)["ok"] and paths["local"].exists()


def test_fit_refuses_while_job_is_running(view, hub, monitor, paths, monkeypatch):
    connect_top(hub)
    monkeypatch.setattr(hub, "busy", lambda: True)
    assert monitor.fit("top")["ok"] is False and not paths["local"].exists()


def test_history_returns_newest_twenty_and_skips_broken_lines(view, hub, monitor, paths):
    connect_top(hub)
    monitor.check("top")
    with paths["history"].open("a", encoding="utf-8") as f:
        f.write("깨진 줄\n")
        for i in range(30):
            f.write(f'{{"time": "{i:02d}"}}\n')
    rows = monitor.history()
    assert len(rows) == 20 and rows[0]["time"] == "29" and rows[-1]["time"] == "10"


# ---------------- 앱이 쓰는 H 교체 ----------------
def test_world_loop_uses_new_h_after_fit_without_restart(view, hub, paths, monkeypatch):
    original = vw.load_top_h
    monkeypatch.setattr(
        vw,
        "load_top_h",
        lambda cfg=None: original(cfg or tc.load(paths["team"], paths["local"])),
    )
    used = []

    def build_world_state(rgb, *, H, timestamp, **kw):
        used.append(np.array(H))
        world = {"valid": True, "timestamp": timestamp, "objects": [], "slots": {}}
        return SimpleNamespace(world=world, notes=[])

    monkeypatch.setattr(vw, "build_world_state", build_world_state)
    monkeypatch.setattr(vw, "default_segmenter", lambda: None)
    brain = SimpleNamespace(hands=[], hand_seen=([], []))
    loop = runtime.build_world(CFG, hub, mock=False)(brain)
    brain.world_loop = loop
    connect_top(hub)
    assert loop.step()
    assert np.allclose(used[-1], TOP_H) and loop.latest() is not None

    judged = []
    brain.reload_hand_judge = lambda: judged.append(True)
    monitor = cal.CalibMonitor(hub, grab_s=1.0, **paths)
    screen = server.ScreenServer.__new__(server.ScreenServer)  # 적용 부분만 (서버는 안 켠다)
    screen.brain, screen.calib, screen._overlay = brain, monitor, None
    monitor.on_change = screen.apply_calibration
    view["markers"] = fake_markers(shift_px=(20, 0))
    assert monitor.fit("top")["ok"]

    assert judged == [True]  # 손 구역 판단도 새로 읽는다
    assert screen._overlay is not None and not np.allclose(screen._overlay.h, TOP_H)
    assert loop.latest() is None  # 옛 H 로 만든 결과는 내지 않는다
    time.sleep(0.05)
    assert loop.step()
    assert not np.allclose(used[-1], TOP_H) and loop.latest() is not None


def test_world_loop_drops_result_computed_while_calibration_changed():
    t = [100.0]

    def build(rgb, *, timestamp, slot_filter):
        loop.invalidate("바뀜")  # 계산하는 사이 다시 맞춤
        return SimpleNamespace(world={"valid": True}, notes=[])

    loop = WorldLoop(frame=lambda: ("rgb", t[0]), build=build, wall=lambda: t[0])
    assert loop.step()
    assert loop.latest() is None and loop.count == 0


def test_world_loop_that_stopped_for_missing_calibration_restarts(hub, paths, monkeypatch):
    now = {"h": (None, None, "보정 없음")}
    monkeypatch.setattr(vw, "load_top_h", lambda: now["h"])
    monkeypatch.setattr(vw, "default_segmenter", lambda: None)
    monkeypatch.setattr(
        vw,
        "build_world_state",
        lambda rgb, **kw: SimpleNamespace(world={"valid": True}, notes=[]),
    )
    loop = runtime.build_world(CFG, hub, mock=False)(SimpleNamespace(hands=[]))
    loop.period_s = 0.05
    connect_top(hub)
    loop.start()
    try:
        assert wait_until(lambda: not loop.running)
        now["h"] = (TOP_H, (640, 480), "새 값")
        loop.reload_calib()
        assert wait_until(lambda: loop.count > 0)
    finally:
        loop.stop()


# ---------------- 서버 ----------------
def test_server_ops_and_history_route(view, hub, paths):
    from test_server_v2 import call, connect, make_client, parts

    from app.core import brain as br

    brain = br.Brain(hub, parts(), config=CFG)
    monitor = cal.CalibMonitor(hub, settle_s=0.0, grab_s=1.0, poll_s=0.05, **paths)
    connect_top(hub)
    with make_client(brain, calib=monitor) as client:
        assert wait_until(lambda: monitor.history())  # 켜지면 저절로 검사
        with connect(client) as ws:
            assert call(ws, "calib_check", {"camera": "top"})["status"] == "ok"
            assert call(ws, "calib_fit", {"camera": "top", "force": False})["ok"]
            assert call(ws, "calib_check", {"camera": "left"})["ok"] is False
            assert call(ws, "calib_fit", {"camera": "top", "force": "yes"})["ok"] is False
            msg = ws.receive_json()
            while msg.get("type") != "state":
                msg = ws.receive_json()
        assert msg["calib"]["cameras"]["top"]["result"]["source"] == "이 PC"
        rows = client.get("/api/calibration", headers={"host": "127.0.0.1:8502"}).json()["rows"]
    assert [r["kind"] for r in rows] == ["recalibrate", "check", "check"]


def test_server_without_monitor_refuses_calib_ops(hub):
    from app.core import brain as br

    with pytest.raises(server.OpError):
        server.run_op(br.Brain.__new__(br.Brain), "calib_check", {"camera": "top"})


def test_world_state_seen_before_calibration_change_is_not_executed():
    """옛 보정으로 Gate 를 통과한 World State 는 새 결과가 나온 뒤에도 실행에 쓰지 않는다."""
    t = [100.0]

    def build(rgb, *, timestamp, slot_filter):
        return SimpleNamespace(world={"valid": True, "timestamp": timestamp}, notes=[])

    loop = WorldLoop(frame=lambda: ("rgb", t[0]), build=build, wall=lambda: t[0])
    assert loop.step()
    before = loop.latest()
    assert loop.check(before) is None
    t[0] = 101.0
    loop.invalidate("바뀜")
    t[0] = 102.0
    assert loop.step()
    assert "보정" in loop.check(before)
    assert loop.check(loop.latest()) is None


# ---------------- Codex 리뷰(6e399f5) 회귀 ----------------
def test_f1_fit_refuses_frozen_camera_feed(view, hub, monitor, paths):
    """화면이 멈춘 카메라(마지막 프레임만 남음)로는 맞추지 않는다."""
    connect_top(hub)
    worker = hub.cam_workers["top"]
    worker.stop()
    worker.join(timeout=2.0)
    assert hub.frame("top")[0] is not None
    ack = monitor.fit("top")
    assert ack["ok"] is False and "화면" in ack["msg"] and not paths["local"].exists()
    assert monitor.check("top")["status"] == "unknown"


def test_f2_fit_refuses_inconsistent_markers(view, hub, monitor, paths, changed):
    """마커끼리 안 맞는 검출(찍는 사이 카메라가 밀림)은 맞춘 오차가 커서 저장하지 않는다."""
    connect_top(hub)
    markers = fake_markers()
    markers[2] = markers[2] + np.array([40.0, 25.0])
    view["markers"] = markers
    ack = monitor.fit("top")
    assert ack["ok"] is False and "오차" in ack["msg"]
    assert not paths["local"].exists() and changed == []


def test_f3_fit_refuses_during_teleop(view, hub, monitor, paths):
    hub.connect_all()
    assert wait_until(lambda: hub.frame_time("top") > 0)
    assert hub.teleop_set("a", True).ok
    try:
        assert monitor.fit("top")["ok"] is False and not paths["local"].exists()
    finally:
        hub.teleop_set("a", False)


def test_f3_no_motion_can_start_while_applying_but_stop_works(view, hub, paths):
    hub.connect_all()
    assert wait_until(lambda: hub.frame_time("top") > 0)
    seen = {}

    def apply(slot):
        seen["job"] = hub.start_job("시험", lambda cancelled, picked: [], heartbeat_s=None)[0]
        seen["teleop"] = hub.teleop_set("a", True)
        hub.stop_all()  # ■ 정지는 적용 중에도 된다
        seen["estop"] = hub.estop

    monitor = cal.CalibMonitor(hub, on_change=apply, grab_s=1.0, **paths)
    assert monitor.fit("top")["ok"]
    assert seen["job"] == "BUSY" and seen["estop"] is True
    assert seen["teleop"].ok is False and "보정" in seen["teleop"].msg
    assert hub.release_all().ok  # 끝나면 다시 움직일 수 있다
    assert hub.start_job("시험", lambda cancelled, picked: [], heartbeat_s=None)[0] == "STARTED"


def test_f4_hand_judgement_from_old_calibration_is_not_reused(hub, monkeypatch):
    """새 보정을 적용하면 옛 H 로 한 구역 판단은 '모름'이 되고, 판단 중이던 것도 남지 않는다."""
    import threading

    from test_server_v2 import parts

    from app.core import brain as br

    monkeypatch.setattr(vw, "load_top_h", lambda: (np.eye(3), (640, 480), "시험"))
    brain = br.Brain(hub, parts(), config=CFG)
    eyes = runtime.build_eyes(CFG, hub, mock=False)(brain)
    brain.eyes_loop = eyes
    view_ = {"x_mm": 100.0, "y_mm": 300.0, "zone": "human", "arm": "follower_1"}
    brain.judge_hands = lambda hands: [dict(view_)]
    brain.eyes([(100, 300)])
    still = brain.still
    assert brain.hand_seen[1] is not None
    brain.reload_hand_judge()
    assert brain.hand_seen == ([(100, 300)], None) and brain.still is not still

    entered, release = threading.Event(), threading.Event()

    def slow_old_judge(hands):
        entered.set()
        release.wait(3.0)
        return [dict(view_)]

    brain.judge_hands = slow_old_judge
    eyes.detect = lambda rgb: [(100, 300)]
    connect_top(hub)
    looking = threading.Thread(target=eyes.step)
    looking.start()
    assert entered.wait(3.0)
    reloading = threading.Thread(target=brain.reload_hand_judge)
    reloading.start()
    reloading.join(timeout=0.3)
    release.set()
    looking.join(3.0)
    reloading.join(3.0)
    assert brain.hand_seen[1] is None


def test_f5_frame_from_before_calibration_change_is_not_published():
    t, now = [100.0], [100.0]

    def build(rgb, *, timestamp, slot_filter):
        return SimpleNamespace(world={"valid": True, "timestamp": timestamp}, notes=[])

    loop = WorldLoop(frame=lambda: ("rgb", t[0]), build=build, wall=lambda: now[0])
    assert loop.step()
    now[0] = 101.0
    loop.invalidate("바뀜")
    assert loop.step()
    assert loop.latest() is None
    t[0] = now[0] = 101.5
    assert loop.step()
    assert loop.latest() is not None


def test_f6_fit_without_team_file_uses_d16_markers(view, hub, paths, changed):
    """팀 파일이 없으면 기본 마커 좌표로 맞춘다. 기본값도 12/03 좌표 · 80mm 라 앱이 받는 값이다
    (12/16 전 기본값은 11/30 옛 좌표라 저장을 거절했다)."""
    paths["team"].unlink()
    monitor = cal.CalibMonitor(hub, on_change=changed.append, grab_s=1.0, **paths)
    connect_top(hub)
    assert monitor.fit("top")["ok"]
    saved = tc.load(paths["team"], paths["local"])
    assert vw.calibration_problem(saved) is None


def test_f7_swap_override_is_only_for_the_connection_that_warned(view, hub, monitor, paths):
    view["markers"] = fake_markers(h=np.asarray(TEAM["cameras"]["side"]["H"], float))
    connect_top(hub)
    assert monitor.fit("top", force=True)["swap"]  # 경고를 본 적 없는 연결
    connect_top(hub)  # 다른 카메라로 바뀜
    assert monitor.fit("top", force=True)["swap"] and not paths["local"].exists()
    assert monitor.fit("top", force=True)["ok"]


# ---------------- Codex 재검토(8659f97) 회귀 ----------------
def test_f3_camera_cannot_change_while_applying(view, hub, paths):
    hub.connect_all()
    assert wait_until(lambda: hub.frame_time("top") > 0)
    cam = hub.cam("top")
    seen = {}

    def apply(slot):
        seen["connect"] = hub.connect_cam("top", "usb:9").ok
        seen["disconnect"] = hub.disconnect_cam("top").ok
        seen["all"] = [r["ok"] for r in hub.disconnect_all()]
        seen["same"] = hub.cam("top") is cam
        hub.stop_all()
        seen["estop"] = hub.estop

    monitor = cal.CalibMonitor(hub, on_change=apply, grab_s=1.0, **paths)
    assert monitor.fit("top")["ok"]
    assert seen == {
        "connect": False,
        "disconnect": False,
        "all": [False],
        "same": True,
        "estop": True,
    }
    assert hub.disconnect_cam("top").ok  # 끝나면 다시 바꿀 수 있다


def test_f3_camera_replaced_just_before_applying_is_refused(view, hub, monitor, paths, monkeypatch):
    connect_top(hub)

    def replace_camera(*_a):
        connect_top(hub)  # 마지막 연결 확인 뒤, 저장하기 전에 카메라가 바뀜

    monkeypatch.setattr(tc, "swap_check", replace_camera)
    ack = monitor.fit("top")
    assert ack["ok"] is False and "연결" in ack["msg"] and not paths["local"].exists()


def test_f4_old_no_hand_result_is_not_fresh_after_calibration_change(hub, monkeypatch):
    """옛 '손 없음'을 신선한 것으로 믿고 움직이지 않는다. 새 손 감지가 오면 다시 신선해진다."""
    from test_server_v2 import parts

    from app.core import brain as br

    monkeypatch.setattr(vw, "load_top_h", lambda: (np.eye(3), (640, 480), "시험"))
    brain = br.Brain(hub, parts(), config=CFG)
    brain.eyes_loop = runtime.build_eyes(CFG, hub, mock=False)(brain)
    brain.eyes([])
    assert brain._hand_fresh() and brain._hand_block() is None
    brain.reload_hand_judge()
    assert not brain._hand_fresh() and brain._hand_block() is not None
    brain.eyes([])
    assert brain._hand_fresh() and brain._hand_block() is None


# ---------------- 분명히 틀어졌으면 팔 막기 (12/11 결정 2-3) ----------------
def mm_shift(mm):
    """매트 위에서 모든 마커가 x 로 mm 만큼 밀려 보이는 화면."""
    inv = np.linalg.inv(TOP_H)
    return {
        i: tc.apply_h(inv, tc.ideal_corners(MARKERS["centers_mm"][i], MARKERS["size_mm"]) + [mm, 0])
        for i in (0, 1, 2, 3)
    }


@pytest.fixture
def blocking(monitor):
    monitor.block_mm = 10.0
    return monitor


def test_block_clear_shift_at_start_blocks_until_refit(view, hub, blocking):
    view["markers"] = mm_shift(20)
    assert blocking.block_reason() is None and not blocking.checking()  # 카메라 없음
    connect_top(hub)
    assert blocking.checking()  # 첫 검사 전
    blocking.poll()
    blocking.poll()
    assert not blocking.checking()
    why = blocking.block_reason()
    assert "20mm" in why and "보정을 다시 맞춰 주세요" in why
    assert blocking.check("top")["status"] == "warn" and blocking.block_reason() == why  # 그대로
    assert blocking.fit("top", force=True)["ok"]
    assert blocking.block_reason() is None


@pytest.mark.parametrize(
    "markers",
    [
        mm_shift(0),
        mm_shift(7),  # 알림 기준 (5mm) 은 넘지만 막는 기준 (10mm) 아래
        {0: mm_shift(30)[0]},  # 가려서 모름 (마커 하나)
        {**mm_shift(0), 2: mm_shift(30)[2]},  # 하나만 틀어짐 — 그 마커 쪽 문제일 수 있다
        {},
    ],
)
def test_block_only_when_it_is_clearly_off(view, hub, blocking, markers):
    view["markers"] = markers
    connect_top(hub)
    blocking.poll()
    blocking.poll()
    assert blocking.block_reason() is None and not blocking.checking()


def test_block_recheck_frees_it_and_never_starts_it(view, hub, blocking):
    view["markers"] = mm_shift(20)
    connect_top(hub)
    blocking.poll()
    blocking.poll()
    assert blocking.block_reason()
    view["markers"] = {0: mm_shift(0)[0]}  # 가려서 모름 — 풀지 않는다
    blocking.check("top")
    assert blocking.block_reason()
    view["markers"] = {i: mm_shift(7)[i] for i in (0, 1)}  # 일부만 보임 — 풀지 않는다
    blocking.check("top")
    assert blocking.block_reason()
    view["markers"] = mm_shift(7)
    blocking.check("top")
    assert blocking.block_reason() is None
    view["markers"] = mm_shift(20)  # [다시 검사] 로는 새로 막지 않는다 (켤 때 · 다시 연결 때만)
    assert blocking.check("top")["status"] == "warn" and blocking.block_reason() is None


def test_block_reconnect_checks_again(view, hub, blocking):
    connect_top(hub)
    blocking.poll()
    blocking.poll()
    assert blocking.block_reason() is None
    view["markers"] = mm_shift(20)
    connect_top(hub)
    assert blocking.checking()
    blocking.poll()
    blocking.poll()
    assert blocking.block_reason()
    assert hub.disconnect_cam("top").ok
    assert blocking.block_reason() is None  # 카메라가 없으면 막을 까닭도 없다 (손 감지가 막는다)


def test_block_stays_when_the_new_value_could_not_be_applied(view, hub, blocking):
    """파일에는 새 값을 저장했지만 앱이 옛 값으로 돌면 풀지 않는다 (Codex R16 F12)."""
    view["markers"] = mm_shift(20)
    connect_top(hub)
    blocking.poll()
    blocking.poll()
    assert blocking.block_reason()
    works = blocking.on_change

    def broken(*a):
        raise RuntimeError("적용 실패")

    blocking.on_change = broken
    blocking.fit("top", force=True)
    assert blocking.block_reason()
    assert blocking.check("top")["status"] == "ok" and blocking.block_reason()  # [다시 검사] 로도
    connect_top(hub)  # 다시 연결해 저절로 검사해도
    blocking.poll()
    blocking.poll()
    assert blocking.block_reason()
    blocking.on_change = works
    assert blocking.fit("top", force=True)["ok"] and blocking.block_reason() is None


def test_block_off_by_default_and_side_camera_never_blocks(view, hub, monitor):
    view["markers"] = mm_shift(20)
    connect_top(hub)
    monitor.poll()
    monitor.poll()
    assert monitor.block_reason() is None


def test_block_server_wires_the_setting_to_the_brain(hub, monitor):
    from test_server_v2 import parts

    from app.core import brain as br

    brain = br.Brain(hub, parts(), config=from_dict({"calib_block_mm": 12}))
    server.ScreenServer(brain, calib=monitor)
    assert monitor.block_mm == 12 and brain.calib is monitor and hub.start_block is not None
