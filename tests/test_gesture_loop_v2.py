"""한방 v2 손짓 스레드 (app/core/gesture_loop.py, WBS 4.2).

완료 조건: 가짜 손 좌표로 손 커서가 움직이고 집기가 한 번씩 센다 (화면이 그 자리 버튼을 누른다).
카메라 · 모델은 모두 가짜다. 로봇 · 허브에는 닿지 않는다.
"""

import gc
import subprocess
import sys
import threading
import time
import weakref
from pathlib import Path

import pytest

from app.core import brain as br
from app.core import gesture_loop as gl
from app.core.config_v2 import from_dict
from app.ui.v2 import __main__ as v2main
from app.ui.v2 import runtime, server
from app.vision.gesture import GestureTracker

CFG = from_dict(None)
STATIC = Path(server.__file__).parent / "static"


def wait_until(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.005)
    return cond()


class Cam:
    """가짜 카메라: open 결과 · 프레임 열을 정해 둔다. 프레임은 번호가 붙은 객체."""

    def __init__(self, ok=True, error="", frames=None):
        self.ok, self.error, self.frames = ok, error, frames
        self.status = "연결됨" if ok else "연결 실패"
        self.opens = self.closes = 0

    def open(self):
        self.opens += 1
        if self.ok:
            self.status = "연결됨"
        return self.status

    def read(self):
        if self.frames is not None and not self.frames:
            return None, None
        return (self.frames.pop(0) if self.frames else object()), None

    def close(self):
        self.closes += 1


class Hands:
    """detect 자리: 미리 정한 손 목록을 차례로 돌려주고, 다 쓰면 마지막 것을 되풀이한다."""

    def __init__(self, *seq):
        self.seq, self.calls = list(seq), 0

    def __call__(self, frame):
        self.calls += 1
        return self.seq.pop(0) if len(self.seq) > 1 else (self.seq[0] if self.seq else [])


def loop_of(cam, detect, **kw):
    kw.setdefault("period_s", 0.002)
    kw.setdefault("retry_s", 0.02)
    return gl.GestureLoop(camera=cam, detect=detect, label="usb:0", **kw)


@pytest.fixture
def started():
    made = []

    def go(loop):
        made.append(loop)
        loop.start()
        return loop

    yield go
    for lp in made:
        lp.stop()


# ---------------- 가짜 손 만들기 ----------------
@pytest.mark.parametrize("sx,sy", [(0.5, 0.5), (0.2, 0.8), (0.9, 0.1)])
def test_fake_hand_lands_on_the_requested_cursor_point(sx, sy):
    t = GestureTracker()
    st = t.update([gl.hand_for_cursor(sx, sy)])
    assert (st.x, st.y) == pytest.approx((sx, sy), abs=1e-6) and st.present and not st.pinch


def test_fake_hand_pinch_makes_exactly_one_click():
    t = GestureTracker()
    seq = [gl.hand_for_cursor(0.5, 0.5, p) for p in (False, True, True, False, True)]
    assert [t.update([h]).click for h in seq] == [False, True, False, False, True]


# ---------------- 스레드 ----------------
def test_cursor_follows_the_hand_and_each_pinch_counts_once(started):
    seq = [[gl.hand_for_cursor(0.3, 0.4)]] * 3
    seq += [[gl.hand_for_cursor(0.3, 0.4, True)]] * 20  # 집은 채로 유지 = 누르기 한 번
    seq += [[gl.hand_for_cursor(0.3, 0.4)]] * 20
    seq += [[gl.hand_for_cursor(0.3, 0.4, True)]] * 5  # 다시 집음 = 두 번째
    lp = started(loop_of(Cam(), Hands(*seq)))
    assert wait_until(lambda: lp.status()["click_seq"] == 2)
    time.sleep(0.05)
    st = lp.status()
    assert st["click_seq"] == 2 and st["present"] and st["pinch"]
    assert (st["x"], st["y"]) == pytest.approx((0.3, 0.4), abs=0.01)
    assert st["on"] and st["reason"] is None and st["camera"] == "usb:0"


def test_click_point_is_where_the_pinch_started_not_where_the_hand_went(started):
    """Codex F4: 화면은 집기 순간의 자리로 버튼을 고른다 — 그 자리를 같이 보낸다."""
    seq = [[gl.hand_for_cursor(0.3, 0.4)]] * 5
    seq += [[gl.hand_for_cursor(0.3, 0.4, True)]]  # 여기서 집기 시작
    seq += [[gl.hand_for_cursor(0.8, 0.7, True)]] * 10 + [[gl.hand_for_cursor(0.8, 0.7)]] * 10
    lp = started(loop_of(Cam(), Hands(*seq)))
    assert wait_until(lambda: lp.status()["click_seq"] == 1)
    assert wait_until(lambda: lp.status()["x"] > 0.7)  # 손은 옮겨 갔다
    st = lp.status()
    assert st["click_seq"] == 1
    assert (st["click_x"], st["click_y"]) == pytest.approx((0.3, 0.4), abs=0.02)


def test_hand_leaving_clears_present_and_keeps_the_click_count(started):
    seq = [[gl.hand_for_cursor(0.5, 0.5, True)]] * 2 + [[]]
    lp = started(loop_of(Cam(), Hands(*seq)))
    assert wait_until(lambda: lp.status()["click_seq"] == 1)
    assert wait_until(lambda: not lp.status()["present"])  # lost_frames 뒤에 사라짐
    assert lp.status()["click_seq"] == 1 and lp.status()["pinch"] is False


def test_no_camera_means_off_with_a_reason_and_no_thread():
    lp = gl.GestureLoop()
    lp.start()
    st = lp.status()
    assert not lp.running and lp._thread is None
    assert st["on"] is False and "꺼져 있어요" in st["reason"] and st["present"] is False
    lp.stop()  # 켜지 않았어도 멈출 수 있다


def test_camera_that_cannot_open_reports_why_and_is_retried(started):
    cam = Cam(ok=False, error="카메라 0 번을 열 수 없습니다")
    lp = started(loop_of(cam, Hands([])))
    assert wait_until(lambda: cam.opens >= 2)  # 계속 다시 시도한다
    assert "카메라 0 번을 열 수 없습니다" in lp.status()["reason"]
    cam.ok = True  # 연결하면 저절로 붙는다
    assert wait_until(lambda: lp.status()["reason"] is None and lp.frames > 0)


def test_camera_open_exception_does_not_crash_the_loop(started):
    class Boom(Cam):
        def open(self):
            raise OSError("장치 오류")

    lp = started(loop_of(Boom(), Hands([])))
    assert wait_until(lambda: "장치 오류" in (lp.status()["reason"] or ""))
    assert lp.running


def test_missing_model_stops_detection_but_leaves_a_reason(started):
    def no_model(frame):
        raise FileNotFoundError("hand_landmarker.task")

    lp = started(loop_of(Cam(), no_model))
    assert wait_until(lambda: not lp.running)
    st = lp.status()
    assert "손 인식 모델이 없어요" in st["reason"] and st["present"] is False and st["on"] is False


def test_one_bad_frame_does_not_stop_the_loop(started):
    calls = []

    def flaky(frame):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("추론 오류")
        return [gl.hand_for_cursor(0.6, 0.6)]

    lp = started(loop_of(Cam(), flaky))
    assert wait_until(lambda: lp.status()["present"])
    assert lp.status()["reason"] is None and lp.running


def test_frames_that_do_not_arrive_are_reported_not_invented(started):
    lp = started(loop_of(Cam(frames=[]), Hands([gl.hand_for_cursor(0.5, 0.5)])))
    assert wait_until(lambda: "화면이 오지 않아요" in (lp.status()["reason"] or ""))
    assert lp.status()["present"] is False  # 화면이 없으면 손도 없다


def test_camera_pictures_are_not_kept(started):
    class Frame:
        pass

    seen = []

    def detect(frame):
        seen.append(weakref.ref(frame))
        return []

    frames = [Frame() for _ in range(5)]
    lp = started(loop_of(Cam(frames=frames), detect))
    del frames
    assert wait_until(lambda: len(seen) >= 5)
    lp.stop()
    gc.collect()
    assert all(ref() is None for ref in seen)  # 어디에도 남지 않았다


def test_stop_closes_the_camera_and_the_thread(started):
    cam = Cam()
    lp = started(loop_of(cam, Hands([])))
    assert wait_until(lambda: lp.frames > 0)
    lp.stop()
    assert cam.closes >= 1 and not lp.running and lp._thread is None


# ---------------- 안전 · 모양 ----------------
def test_gesture_loop_cannot_reach_robots_or_heavy_libraries():
    import inspect

    assert "brain" not in inspect.signature(gl.GestureLoop).parameters  # 두뇌 · 허브를 받지 않는다
    heavy = ("cv2", "mediapipe", "app.hw.hub", "app.hw.robot", "openvino_genai")
    code = f"import sys, app.core.gesture_loop; print(any(m in sys.modules for m in {heavy}))"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


def test_status_is_json_friendly_and_has_the_screen_fields():
    import json

    st = gl.GestureLoop().status()
    assert set(st) == {
        "camera",
        "on",
        "reason",
        "present",
        "x",
        "y",
        "pinch",
        "click_seq",
        "click_x",
        "click_y",
    }
    assert st["click_x"] is None and st["click_y"] is None  # 아직 집은 적 없음
    json.dumps(st)


def test_scripted_hands_pinch_on_a_schedule():
    now = [100.0]
    sh = gl.ScriptedHands(0.5, 0.05, period_s=2.0, pinch_s=0.5, clock=lambda: now[0])
    t = GestureTracker()
    clicks = 0
    for k in range(60):  # 6초 = 3 번의 주기
        now[0] = 100.0 + k * 0.1
        clicks += t.update(sh(None)).click
    assert clicks == 3
    assert (t.update(sh(None)).x, t.update(sh(None)).y) == pytest.approx((0.5, 0.05), abs=0.01)


# ---------------- 두뇌 · 서버 · 실행 ----------------
def test_snapshot_carries_gesture_and_is_none_without_a_loop():
    hub = runtime.build_mock_hub(CFG)
    try:
        brain = br.Brain(hub, runtime.br.default_parts(CFG), config=CFG)
        assert brain.snapshot()["gesture"] is None
        brain.gesture = gl.GestureLoop()
        assert brain.snapshot()["gesture"]["camera"] == "none"
    finally:
        hub.close()


def test_server_starts_and_stops_the_gesture_loop():
    from starlette.testclient import TestClient

    hub = runtime.build_mock_hub(CFG)
    brain = runtime.build_brain(
        CFG, hub, log_dir=None, gesture=runtime.build_gesture(CFG, mock=True, mock_hand=(0.5, 0.5))
    )
    lp = brain.gesture
    try:
        assert not lp.running
        with TestClient(
            server.create_app(brain, CFG, tick_s=None), base_url="http://127.0.0.1:8502"
        ):
            assert wait_until(lambda: lp.running and lp.frames > 0)
            assert wait_until(lambda: lp.status()["present"])
        assert not lp.running  # 서버가 닫히면 멈춘다
    finally:
        hub.close()


def test_runtime_factories_pick_the_right_source():
    hub = runtime.build_mock_hub(CFG)
    try:
        brain = br.Brain(hub, runtime.br.default_parts(CFG), config=CFG)
        off = runtime.build_gesture(CFG, mock=True)(brain)
        assert off.camera is None and "--mock" in off.status()["reason"]
        fake = runtime.build_gesture(CFG, mock=True, mock_hand=(0.25, 0.75))(brain)
        assert isinstance(fake.camera, gl.FakeCamera) and fake.detect.x == 0.25
        none = runtime.build_gesture(CFG, mock=False)(brain)  # gesture.camera 기본값 none
        assert none.camera is None and "gesture.camera" in none.status()["reason"]
        usb = from_dict({"gesture": {"camera": "usb:2"}})
        real = runtime.build_gesture(usb, mock=False, hub=hub)(brain)
        # 카메라는 허브의 gesture 자리를 쓴다 (직접 열지 않아 모두 연결과 두 번 열리지 않는다)
        assert isinstance(real.camera, runtime.HubCamera) and real.camera.source == "usb:2"
        assert real.label == "usb:2" and real.detect is not None
        assert hub.cam("gesture") is None  # 만들기만 하고 열지 않았다
    finally:
        hub.close()


def test_main_rejects_a_bad_mock_hand_before_starting(capsys):
    assert v2main.main(["--mock", "--mock-hand", "2,3"]) == 2
    assert v2main.main(["--mock", "--mock-hand", "abc"]) == 2
    assert v2main.main(["--mock-hand", "0.5,0.5"]) == 2  # --mock 없이는 안 됨
    assert "0~1" in capsys.readouterr().err


# ---------------- 화면 파일 ----------------
def read_static(name):
    return (STATIC / name).read_text(encoding="utf-8")


def test_hand_js_is_loaded_and_follows_the_screen_rules():
    js = read_static("hand.js")
    assert '<script src="/static/hand.js" defer></script>' in read_static("index.html")
    for bad in ("innerHTML", "cssText", 'setAttribute("style"', "eval(", "HB.send"):
        assert bad not in js  # 손짓은 서버로 조작을 보내지 않고 화면 버튼만 누른다
    assert "click_seq" in js and "style.setProperty" in js
    css = read_static("style.css")
    assert ".hand-cursor" in css and "pointer-events: none" in css and ".hand-hover" in css


def test_hand_js_never_clicks_a_stale_press_on_first_sight():
    js = read_static("hand.js")
    assert "lastSeq !== null && g.click_seq > lastSeq" in js  # 처음 본 값은 누르지 않는다
    assert "disabled" in js  # 꺼진 버튼은 누르지 않는다


def test_hand_js_is_served(tmp_path):
    from starlette.testclient import TestClient

    hub = runtime.build_mock_hub(CFG)
    try:
        brain = br.Brain(hub, runtime.br.default_parts(CFG), config=CFG)
        c = TestClient(server.create_app(brain, CFG, tick_s=None), base_url="http://127.0.0.1:8502")
        r = c.get("/static/hand.js")
        assert r.status_code == 200 and "hand-cursor" in r.text
    finally:
        hub.close()


def test_gesture_thread_does_not_block_other_threads_names():
    # 이름으로 스레드를 찾을 수 있다 (진단용)
    lp = gl.GestureLoop(camera=Cam(), detect=Hands([]), period_s=0.002)
    lp.start()
    try:
        assert any(t.name == "gesture" for t in threading.enumerate())
    finally:
        lp.stop()


# ---------------- R5 (Codex 리뷰) 회귀 ----------------
def test_click_point_is_pinned_briefly_after_the_hand_moves_on(started):
    """집은 바로 뒤 손이 옮겨 가도 스냅숏은 집은 자리를 알려 엉뚱한 버튼을 누르지 않는다 (R5-F3)."""
    now = [100.0]
    seq = [[gl.hand_for_cursor(0.3, 0.4)]] * 2
    seq += [[gl.hand_for_cursor(0.3, 0.4, True)]]  # 집음
    seq += [[gl.hand_for_cursor(0.8, 0.8, True)]] * 400  # 곧바로 다른 곳으로
    lp = started(loop_of(Cam(), Hands(*seq), clock=lambda: now[0]))
    assert wait_until(lambda: lp.status()["click_seq"] == 1)
    assert wait_until(lambda: lp.tracker is not None and lp.frames >= 8)
    st = lp.status()
    assert (st["x"], st["y"]) == pytest.approx((0.3, 0.4), abs=0.02)  # 집은 자리
    now[0] += gl.CLICK_HOLD_S + 0.1  # 시간이 지나면 다시 손을 따라간다
    st = lp.status()
    assert (st["x"], st["y"]) != pytest.approx((0.3, 0.4), abs=0.02)


def test_camera_is_reopened_after_consecutive_missing_frames(started, monkeypatch):
    """화면이 연달아 안 오면 열려 있어도 카메라를 닫고 다시 연다 (R5-F8)."""
    monkeypatch.setattr(gl, "MISS_REOPEN", 5)
    cam = Cam(frames=[])  # 계속 None
    started(loop_of(cam, Hands([])))
    assert wait_until(lambda: cam.opens >= 2)
    assert cam.closes >= 1


def test_a_single_missing_frame_does_not_reopen_the_camera(started, monkeypatch):
    monkeypatch.setattr(gl, "MISS_REOPEN", 5)
    cam = Cam()
    lp = started(loop_of(cam, Hands([])))
    assert wait_until(lambda: lp.frames >= 10)
    assert cam.opens == 1


def test_late_result_after_stop_is_not_published_and_restart_waits(monkeypatch):
    """멈춘 뒤 늦게 끝난 추론은 내지 않고, 옛 작업자가 살아 있으면 새로 켜지 않는다 (R5-F9)."""
    monkeypatch.setattr(gl, "JOIN_S", 0.1)
    gate, entered = threading.Event(), threading.Event()
    calls = []

    def slow_detect(frame):
        calls.append(1)
        entered.set()
        gate.wait(5.0)
        return [gl.hand_for_cursor(0.5, 0.5, True)]  # 늦게 나온 '집기'

    cam = Cam()
    lp = loop_of(cam, slow_detect)
    lp.start()
    try:
        assert entered.wait(3.0)
        lp.stop()  # 작업자가 detect 에 막혀 join 시간이 지나도 안 끝난다
        n = len(calls)
        lp.start()  # 옛 작업자가 살아 있으므로 새 작업자를 만들지 않는다
        assert not lp.running or lp._thread is not None
        assert cam.opens == 1
        gate.set()  # 늦은 결과가 풀린다
        assert wait_until(lambda: lp._thread is None or not lp._thread.is_alive())
        time.sleep(0.05)
        assert lp.status()["click_seq"] == 0  # 늦은 집기는 세지 않는다
        assert len(calls) == n
        assert cam.closes >= 1  # 카메라는 작업자가 끝나면서 닫았다
    finally:
        gate.set()
        lp.stop()


# ---------------- R5 재검토 open 항목 회귀 ----------------
def test_click_point_survives_a_late_snapshot_until_it_is_served_once(started):
    """[R5-F3] 스냅숏이 0.15초 넘게 늦어도 새 누름 번호에는 집은 자리가 한 번 붙는다."""
    now = [100.0]
    seq = [[gl.hand_for_cursor(0.3, 0.4)]] * 2
    seq += [[gl.hand_for_cursor(0.3, 0.4, True)]]
    seq += [[gl.hand_for_cursor(0.8, 0.8, True)]] * 400
    lp = started(loop_of(Cam(), Hands(*seq), clock=lambda: now[0]))
    assert wait_until(lambda: lp.frames >= 10 and lp._click_at is not None)
    now[0] += 0.5  # 첫 스냅숏이 0.5초 늦음 (CLICK_HOLD_S 보다 길다)
    st = lp.status()
    assert st["click_seq"] == 1
    assert (st["x"], st["y"]) == pytest.approx((0.3, 0.4), abs=0.02)
    assert (st["click_x"], st["click_y"]) == pytest.approx((0.3, 0.4), abs=0.02)
    st = lp.status()  # 이미 한 번 알려 줬으니 이제는 손을 따라간다
    assert (st["x"], st["y"]) != pytest.approx((0.3, 0.4), abs=0.02)


def test_camera_read_exceptions_count_as_missing_frames(started, monkeypatch):
    """[R5-F8] 읽기가 연달아 예외를 내도 카메라를 다시 연다."""
    monkeypatch.setattr(gl, "MISS_REOPEN", 5)

    class Boom(Cam):
        def read(self):
            raise OSError("끊김")

    cam = Boom()
    started(loop_of(cam, Hands([])))
    assert wait_until(lambda: cam.opens >= 2)


def test_late_inference_after_stop_does_not_move_the_tracker(monkeypatch):
    """[R5-F9] 멈춘 뒤 돌아온 옛 추론은 트래커도 바꾸지 않는다 (다시 켠 뒤 커서가 안 튄다)."""
    monkeypatch.setattr(gl, "JOIN_S", 0.1)
    gate, entered = threading.Event(), threading.Event()

    def slow(frame):
        entered.set()
        gate.wait(5.0)
        return [gl.hand_for_cursor(0.1, 0.1)]

    lp = loop_of(Cam(), slow)
    lp.start()
    try:
        assert entered.wait(3.0)
        before = (lp.tracker.update([]).x, lp.tracker.update([]).y)
        lp.stop()
        gate.set()
        assert wait_until(lambda: lp._thread is None or not lp._thread.is_alive())
        time.sleep(0.05)
        after = lp.tracker.update([])
        assert (after.x, after.y) == pytest.approx(before, abs=1e-9)
    finally:
        gate.set()
        lp.stop()
