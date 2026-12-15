# ruff: noqa: F811, F401  (test_brain_v2 의 fixture 를 가져다 쓴다)
"""한방 v2 위 카메라 손 감지 스레드 (app/core/eyes_loop.py, WBS 4.8, 안전 3 · 4 연결).

mock 팔 · mock 카메라 · 가짜 추론으로만 돈다. 실제 로봇 명령은 실행하지 않는다 (AGENTS 3 · 4번).
두뇌(brain.eyes · tick)의 정지 판단은 test_brain_v2.py 가 이미 확인한다.
여기서는 스레드가 두뇌에 알리는 것과 알리지 않는 것을 확인한다.
"""

import subprocess
import sys
import threading
import time

import pytest
from test_brain_v2 import (  # noqa: F401 — 같은 가짜 부품 · 도우미를 쓴다
    ROBOT,
    World,
    b,
    clock,
    finish,
    hub,
    said,
    voice,
    wait_until,
    world,
)

from app.core import brain as br
from app.core import eyes_loop as el
from app.core.config_v2 import from_dict
from app.ui.v2 import runtime, server

CFG = from_dict(None)
HAND = [(100, 120)]


class Feed:
    """frame 자리: 화면 한 장과 받은 시각. 바꿔 가며 쓴다."""

    def __init__(self, now=1000.0):
        self.now = now
        self.rgb = object()
        self.t = now

    def new(self, age=0.0):
        self.now += 0.01  # 새 그림은 늘 새 시각
        self.rgb, self.t = object(), self.now - age

    def drop(self):
        self.rgb = self.t = None

    def __call__(self):
        return self.rgb, self.t


class Seen:
    """detect 자리: 부른 횟수를 세고 정해 둔 손 목록 · 오류를 돌려준다."""

    def __init__(self, hands=None):
        self.hands, self.calls, self.error = hands or [], 0, None

    def __call__(self, rgb):
        self.calls += 1
        if self.error:
            raise self.error
        return list(self.hands)


def loop_of(brain, feed, seen, **kw):
    return el.EyesLoop(brain, frame=feed, detect=seen, wall=lambda: feed.now, **kw)


def calls_of(brain):
    """brain.eyes 를 부른 횟수를 센다 (원래 동작은 그대로)."""
    n = []
    real = brain.eyes

    def spy(hands, t=None):
        n.append(list(hands))
        return real(hands, t)

    brain.eyes = spy
    return n


# ---------------- 손이 보이면 두뇌에 알린다 → 정지 (안전 3) ----------------
def test_hand_seen_while_a_job_runs_stops_the_arms(b, hub, world, clock, said):
    world.wait_cancel = True
    voice(b, ROBOT, clock)
    voice(b, "응", clock)
    assert hub.busy()
    feed, seen = Feed(clock.t), Seen(HAND)
    loop_of(b, feed, seen).step()
    assert hub.estop and hub.arms["follower_a"].stopped
    assert "손이 보여서" in said[-1] and b.hands == HAND
    finish(b, hub)


def test_hand_seen_during_teleop_stops_the_follower(b, hub, clock, said):
    hub.connect_arm("leader_a", "P2")
    assert hub.teleop_set("a", True).ok
    loop_of(b, Feed(clock.t), Seen(HAND)).step()
    assert hub.estop and not hub.teleop.get("a") and hub.arms["follower_a"].stopped


def test_hand_seen_while_idle_only_records_and_blocks_the_next_start(b, hub, world, clock, said):
    voice(b, ROBOT, clock)
    loop_of(b, Feed(clock.t), Seen(HAND)).step()
    assert not hub.estop and not hub.arms["follower_a"].stopped  # 쉬는 중에는 건드리지 않는다
    voice(b, "응", clock)
    assert hub.motion is None and "손이 보여요" in said[-1]


def test_no_hand_keeps_detection_fresh_and_lets_a_job_start(b, hub, world, clock, said):
    clock.t += 3.5  # 그동안 손 감지가 안 돌았으면 곧 낡을 때
    voice(b, ROBOT, clock)
    loop_of(b, Feed(clock.t), Seen([])).step()  # 방금 손 없음을 알림
    voice(b, "응", clock)
    finish(b, hub)
    assert world.run_calls and b.snapshot()["hand_fresh"] is True


# ---------------- 못 읽으면 알리지 않는다 → 안전 쪽 (안전 2 · 4) ----------------
def test_camera_gone_does_not_report_no_hands_so_starts_are_blocked(b, hub, world, clock, said):
    feed, seen, n = Feed(clock.t), Seen([]), calls_of(b)
    lp = loop_of(b, feed, seen)
    lp.step()
    assert len(n) == 1
    feed.drop()  # 카메라 끊김
    clock.t += 4.5
    feed.now = clock.t
    assert lp.step() is True and len(n) == 1 and seen.calls == 1  # 알리지 않았다
    assert "정면 카메라 화면이 없어요" in lp.status()["reason"]
    voice(b, ROBOT, clock)
    voice(b, "응", clock)
    assert hub.motion is None and "손 감지가 꺼져 있어요" in said[-1]


def test_camera_gone_while_a_job_runs_stops_the_job(b, hub, world, clock, said):
    world.wait_cancel = True
    voice(b, ROBOT, clock)
    voice(b, "응", clock)
    assert hub.busy()
    feed, seen = Feed(clock.t), Seen([])
    lp = loop_of(b, feed, seen)
    feed.drop()
    clock.t += 4.5
    feed.now = clock.t
    lp.step()
    b.tick()  # 두뇌 시계 (안전 4)
    assert hub.estop and hub.arms["follower_a"].stopped and "손 감지가 멈춰서" in said[-1]
    finish(b, hub)


def test_old_picture_is_not_treated_as_new(b, clock):
    feed, seen, n = Feed(clock.t), Seen([]), calls_of(b)
    feed.new(age=5.0)  # 카메라가 멈춰서 5초 전 그림
    lp = loop_of(b, feed, seen, max_age_s=2.0)
    lp.step()
    assert n == [] and seen.calls == 0 and "멈췄어요" in lp.status()["reason"]


def test_same_picture_is_not_read_twice(b, clock):
    feed, seen, n = Feed(clock.t), Seen([]), calls_of(b)
    lp = loop_of(b, feed, seen)
    lp.step()
    lp.step()  # 새 그림이 안 옴
    assert seen.calls == 1 and len(n) == 1
    feed.new()
    lp.step()
    assert seen.calls == 2 and len(n) == 2


def test_inference_error_does_not_report_and_the_next_picture_recovers(b, clock):
    feed, seen, n = Feed(clock.t), Seen([]), calls_of(b)
    lp = loop_of(b, feed, seen)
    seen.error = RuntimeError("추론 오류")
    assert lp.step() is True and n == [] and "손 인식 오류" in lp.status()["reason"]
    seen.error = None
    feed.new()
    lp.step()
    assert len(n) == 1 and lp.status()["reason"] is None


def test_missing_model_stops_the_loop_and_never_reports(b, hub, world, clock, said):
    def no_model(rgb):
        raise FileNotFoundError("hand_landmarker.task")

    feed, n = Feed(clock.t), calls_of(b)
    lp = el.EyesLoop(b, frame=feed, detect=no_model, wall=lambda: feed.now, period_s=0.01)
    lp.start()
    assert wait_until(lambda: not lp.running)
    assert n == [] and "손 인식 모델이 없어요" in lp.status()["reason"]
    clock.t += 4.5
    voice(b, ROBOT, clock)
    voice(b, "응", clock)
    assert hub.motion is None and "손 감지가 꺼져 있어요" in said[-1]
    lp.stop()


def test_loop_exceptions_do_not_kill_the_thread_and_nothing_false_is_reported(b, clock):
    feed, seen, n = Feed(clock.t), Seen([]), calls_of(b)
    boom = {"on": True}

    def frame():
        if boom["on"]:
            raise OSError("카메라 오류")
        return feed()

    lp = el.EyesLoop(b, frame=frame, detect=seen, wall=lambda: feed.now, period_s=0.005)
    lp.start()
    try:
        assert wait_until(lambda: "카메라 오류" in (lp.status()["reason"] or ""))
        assert lp.running and n == []
        boom["on"] = False
        assert wait_until(lambda: len(n) >= 1 and lp.status()["reason"] is None)
    finally:
        lp.stop()


def test_brain_error_inside_eyes_is_kept_as_a_reason_and_the_loop_goes_on(clock):
    class Brain:
        def __init__(self):
            self.n = 0

        def eyes(self, hands, t=None):
            self.n += 1
            if self.n == 1:
                raise RuntimeError("정지 중 오류")

    brain, feed = Brain(), Feed(clock.t)
    lp = el.EyesLoop(brain, frame=feed, detect=Seen([]), wall=lambda: feed.now, period_s=0.005)
    lp.start()
    try:
        assert wait_until(lambda: "정지 중 오류" in (lp.status()["reason"] or ""))
        feed.new()
        assert wait_until(lambda: brain.n >= 2 and lp.status()["reason"] is None)
    finally:
        lp.stop()


def test_dead_thread_means_a_stale_clock_and_the_job_is_stopped(b, hub, world, clock, said):
    world.wait_cancel = True
    feed = Feed(clock.t)
    lp = el.EyesLoop(b, frame=feed, detect=Seen([]), wall=lambda: feed.now, period_s=0.005)
    lp.start()
    assert wait_until(lambda: lp.status()["count"] >= 1)
    voice(b, ROBOT, clock)
    voice(b, "응", clock)
    assert hub.busy()
    lp.stop()  # 스레드가 죽음
    assert not lp.running
    clock.t += 4.5
    b.tick()
    assert hub.estop and hub.arms["follower_a"].stopped
    finish(b, hub)


def test_never_started_means_no_start(b, hub, world, clock, said):
    """스레드가 한 번도 안 돈 채(손 감지 없음)로는 hand_at 이 -inf 라 시작하지 않는다."""
    b.hand_at = float("-inf")
    voice(b, ROBOT, clock)
    voice(b, "응", clock)
    assert hub.motion is None and "손 감지가 꺼져 있어요" in said[-1]


# ---------------- 연결 · 모양 ----------------
def test_detect_none_means_off_with_a_reason():
    lp = el.EyesLoop(None, frame=lambda: (None, None), detect=None)
    lp.start()
    assert not lp.running and lp._thread is None and "꺼져 있어요" in lp.status()["reason"]


def test_status_is_json_friendly_and_in_the_snapshot(hub, clock):
    import json

    brain = br.Brain(hub, World().parts(), config=CFG, clock=clock)
    assert brain.snapshot()["eyes"] is None
    brain.eyes_loop = el.EyesLoop(brain, frame=Feed(), detect=Seen([]))
    st = brain.snapshot()["eyes"]
    assert set(st) == {"on", "reason", "count", "last_ms", "hands"}
    json.dumps(st)


def test_runtime_wires_the_top_camera_and_the_real_detect_uses_only_the_backend(hub, monkeypatch):
    brain = runtime.build_brain(
        CFG, hub, log_dir=None, eyes=runtime.build_eyes(CFG, hub, mock=True)
    )
    lp = brain.eyes_loop
    assert isinstance(lp, el.EyesLoop) and lp.period_s == CFG.eyes_period_s
    assert lp.max_age_s == CFG.hand_fresh_s / 2
    lp.step()
    assert "정면 카메라 화면이 없어요" in lp.status()["reason"]  # 위 카메라가 아직 없다
    assert hub.connect_cam("top", "usb:0").ok
    assert wait_until(lambda: lp.step() and lp.status()["count"] >= 1)  # mock 은 손 없음
    assert brain.snapshot()["hand_fresh"] is True and brain.hands == []

    from app.ui import ai
    from app.vision import backend, palm

    monkeypatch.setattr(palm, "default_palm_finder", lambda: None)  # 손바닥 모델 없음 (#38)
    real = runtime.build_eyes(CFG, hub, mock=False)(brain)
    monkeypatch.setattr(ai, "model_path", lambda key: None)
    with pytest.raises(FileNotFoundError):
        real.detect(object())
    seen = {}
    monkeypatch.setattr(ai, "model_path", lambda key: seen.setdefault("key", key) and "m.task")
    monkeypatch.setattr(backend, "hand_centers", lambda path, rgb: [(7, 8)])
    assert real.detect(object()) == [(7, 8)] and seen["key"] == "hand"


def test_server_starts_and_stops_the_eyes_loop(hub):
    from starlette.testclient import TestClient

    brain = runtime.build_brain(
        CFG, hub, log_dir=None, eyes=runtime.build_eyes(CFG, hub, mock=True)
    )
    lp = brain.eyes_loop
    assert not lp.running
    with TestClient(server.create_app(brain, CFG, tick_s=None), base_url="http://127.0.0.1:8502"):
        assert wait_until(lambda: lp.running)
    assert not lp.running


def test_eyes_loop_has_no_hardware_or_model_imports_and_a_named_thread(b, clock):
    heavy = ("cv2", "mediapipe", "sounddevice", "openvino_genai", "app.vision.backend")
    code = f"import sys, app.core.eyes_loop; print(any(m in sys.modules for m in {heavy}))"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"
    lp = el.EyesLoop(b, frame=Feed(clock.t), detect=Seen([]), period_s=0.005)
    lp.start()
    try:
        assert any(t.name == "eyes" for t in threading.enumerate())
    finally:
        lp.stop()


def test_hand_line_on_the_screen_shows_the_reason():
    from pathlib import Path

    js = (Path(server.__file__).parent / "static" / "ops.js").read_text(encoding="utf-8")
    assert "s.eyes.reason" in js and "innerHTML" not in js


# ---------------- 코덱스 리뷰 R3: 굳은 화면 · 늦은 추론 결과 ----------------
def test_frozen_camera_source_does_not_refresh_the_frame_time():
    """[R3-F1] 멈춘 카메라(bridge)의 같은 프레임을 다시 읽어도 프레임 시각은 그대로다."""
    from app.hw import hub as hb

    class Frozen:
        """같은 그림 · 같은 쓰기 순번을 계속 돌려주는 가짜 (멈춘 bridge)."""

        status, frame_seq = "연결됨", 7

        def read(self):
            return object(), None

    w = hb.CamWorker(Frozen(), idle_s=0.001)
    w.start()
    try:
        assert wait_until(lambda: w.t > 0)
        t0 = w.t
        time.sleep(0.15)  # 그동안 수십 번 다시 읽는다
        assert w.t == t0  # 새 프레임이 아니라서 시각이 그대로
        w.cam.frame_seq = 8  # bridge 가 새 프레임을 씀
        assert wait_until(lambda: w.t > t0)
    finally:
        w.stop()


def test_cameras_without_a_sequence_keep_the_old_behavior():
    from app.hw import hub as hb

    class Plain:
        status = "연결됨"

        def read(self):
            return object(), None

    w = hb.CamWorker(Plain(), idle_s=0.001)
    w.start()
    try:
        assert wait_until(lambda: w.t > 0)
        t0 = w.t
        assert wait_until(lambda: w.t > t0)  # 순번이 없으면 읽을 때마다 새 것 (USB · 손목 카메라)
    finally:
        w.stop()


def test_frozen_frame_ends_as_a_stale_picture_for_the_eyes(b, hub, world, clock, said):
    """[R3-F1] 멈춘 화면은 몇 초 뒤 '오래된 화면'이 되어 두뇌에 알리지 않는다."""
    feed, seen, n = Feed(clock.t), Seen([]), calls_of(b)
    lp = loop_of(b, feed, seen, max_age_s=2.0)
    lp.step()
    assert len(n) == 1
    clock.t += 3.0  # 화면 시각(feed.t)은 그대로 3초 흐름 = 굳은 화면
    feed.now = clock.t
    lp.step()
    assert len(n) == 1 and "멈췄어요" in lp.status()["reason"]


def test_hp60c_reader_exposes_the_bridge_write_sequence():
    """[R3-F1] HP60C 읽기는 쓰기 순번(frame_seq)을 남긴다. 같은 프레임을 다시 읽으면 값이 같다."""
    import struct

    from app.hw import camera as cm

    cam = cm.HP60CCamera()
    buf = bytearray(cm.SHM_TOTAL)
    struct.pack_into("<I", buf, 28, 10)  # 쓰기 순번 (짝수 = 쓰기 끝)
    struct.pack_into("<III", buf, 4, 2, 2, 3)  # 컬러 2x2
    struct.pack_into("<II", buf, 48, 1, 0)  # 컬러만 준비됨
    cam.buf = buf
    assert cam.frame_seq is None
    rgb, _ = cam.read()
    assert rgb is not None and cam.frame_seq == 10
    cam.read()
    assert cam.frame_seq == 10  # bridge 가 멈춰 같은 프레임 → 순번 그대로
    struct.pack_into("<I", buf, 28, 12)
    cam.read()
    assert cam.frame_seq == 12


def test_slow_inference_result_is_dropped_when_the_picture_is_stale_by_then(b, clock):
    """[R3-F2] 추론이 늦게 끝나 그 사이 화면이 낡았으면 결과를 두뇌에 알리지 않는다."""
    feed, n = Feed(clock.t), calls_of(b)

    def slow(rgb):
        feed.now += 2.5  # 추론하는 동안 시간이 흘렀다
        return []

    lp = el.EyesLoop(b, frame=feed, detect=slow, wall=lambda: feed.now, max_age_s=2.0)
    assert lp.step() is True and n == [] and "낡았어요" in lp.status()["reason"]
    assert b.hand_at != clock.t + 2.5


def test_brain_records_the_picture_time_not_the_report_time(b, hub, clock):
    """[R3-F2] 두뇌의 손 감지 시각은 알린 때가 아니라 그 화면의 시각이다."""
    feed, seen = Feed(clock.t), Seen([])
    feed.t = feed.now - 1.5  # 1.5초 전에 찍은 화면
    lp = loop_of(b, feed, seen, max_age_s=2.0)
    lp.step()
    assert b.hand_at == pytest.approx(clock.t - 1.5)
    clock.t += 2.6  # 화면 시각 기준 4.1초 → 알린 때 기준이면 아직 2.6초라 신선했을 것
    assert b.snapshot()["hand_fresh"] is False


# ---------------- 코덱스 재검토(R3 2차): 재연결 · 늦게 보인 손 ----------------
def test_frame_present_at_connect_time_is_not_a_new_frame():
    """[R3-F1'] 멈춘 bridge 에 다시 연결해도, 연결 때 이미 있던 프레임은 새 화면이 아니다."""
    from app.hw import hub as hb

    class Reconnected:
        """연결 순간 공유 메모리에 있던 순번 7 의 프레임만 계속 읽힌다 (bridge 정지)."""

        status, initial_seq, frame_seq = "연결됨", 7, 7

        def read(self):
            return object(), None

    cam = Reconnected()
    w = hb.CamWorker(cam, idle_s=0.001)
    w.start()
    try:
        time.sleep(0.15)
        assert w.t == 0.0 and w.latest() == (None, None)  # 화면 없음으로 보인다
        cam.frame_seq = 8  # bridge 가 다시 쓰기 시작
        assert wait_until(lambda: w.t > 0)
    finally:
        w.stop()


def test_hp60c_open_remembers_the_sequence_present_at_connect(monkeypatch):
    """[R3-F1'] HP60C 연결 때 공유 메모리의 쓰기 순번을 initial_seq 로 기억한다."""
    import struct
    import types

    from app.hw import camera as cm

    buf = bytearray(cm.SHM_TOTAL)
    struct.pack_into("<I", buf, 0, cm.SHM_MAGIC)
    struct.pack_into("<I", buf, 28, 42)
    monkeypatch.setattr(cm.sys, "platform", "win32")
    monkeypatch.setattr(cm, "mmap", types.SimpleNamespace(mmap=lambda *a, **k: buf, ACCESS_READ=1))
    cam = cm.HP60CCamera()
    assert cam.open(wait_s=0.1) == "연결됨" and cam.initial_seq == 42


def test_late_result_with_a_hand_still_stops_the_arms(b, hub, clock):
    """[R3-NEW] 추론이 늦어도 손이 보였다는 결과는 버리지 않는다 (세우는 쪽은 안전하다)."""
    hub.connect_arm("leader_a", "P2")
    assert hub.teleop_set("a", True).ok
    feed, n = Feed(clock.t), calls_of(b)

    def slow(rgb):
        feed.now += 2.5
        return HAND

    lp = el.EyesLoop(b, frame=feed, detect=slow, wall=lambda: feed.now, max_age_s=2.0)
    lp.step()
    assert len(n) == 1 and hub.estop and not hub.teleop.get("a")
    assert b.hand_at == pytest.approx(b.clock() - 2.5)  # 시각은 화면 시각 (신선함은 늘지 않는다)


def test_late_result_without_a_hand_is_still_dropped(b, clock):
    feed, n = Feed(clock.t), calls_of(b)

    def slow(rgb):
        feed.now += 2.5
        return []

    lp = el.EyesLoop(b, frame=feed, detect=slow, wall=lambda: feed.now, max_age_s=2.0)
    lp.step()
    assert n == []
