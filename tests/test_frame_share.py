"""#150 카메라 창 화면 넘기기 — 가짜 카메라(일꾼)로 확인. 실제 카메라는 열지 않는다."""

from __future__ import annotations

import threading

import numpy as np
import pytest

from app.ui import frame_share as fs


class FakeWorker:
    """dv.CamWorker 와 같은 모양: latest() → (rgb, depth)."""

    def __init__(self, rgb, depth=None):
        self.rgb, self.depth = rgb, depth

    def latest(self):
        return self.rgb, self.depth


def _img(value: int) -> np.ndarray:
    return np.full((4, 6, 3), value, dtype=np.uint8)


# ⑤-1 판단에 쓰인 화면 = 카메라 창 화면
def test_judgment_frame_is_cam_view_frame(tmp_path):
    rgb, depth = _img(7), np.full((4, 6), 812, dtype=np.uint16)
    sharer = fs.Sharer({"top": FakeWorker(rgb, depth)}, folder=tmp_path)
    assert sharer.once() == 1
    shot = fs.read("top", max_age=2.0, folder=tmp_path)
    assert shot.ok
    assert np.array_equal(shot.rgb, rgb)
    assert np.array_equal(shot.depth, depth)


def test_rgb_only_camera_has_no_depth(tmp_path):
    fs.write("left", _img(3), folder=tmp_path)
    shot = fs.read("left", folder=tmp_path)
    assert shot.ok and shot.depth is None


def test_camera_without_frame_is_skipped(tmp_path):
    sharer = fs.Sharer({"top": FakeWorker(None), "side": FakeWorker(_img(1))}, folder=tmp_path)
    assert sharer.once() == 1
    assert not fs.path_of("top", tmp_path).exists()
    assert fs.path_of("side", tmp_path).exists()


def test_newest_frame_overwrites(tmp_path):
    fs.write("top", _img(1), t=100.0, folder=tmp_path)
    fs.write("top", _img(2), t=101.0, folder=tmp_path)
    shot = fs.read("top", now=101.5, folder=tmp_path)
    assert shot.ok and int(shot.rgb[0, 0, 0]) == 2
    assert list(tmp_path.glob("*.tmp.npz")) == []  # 임시 파일이 남지 않음


# ⑤-2 카메라 창이 꺼져 있으면 판단하지 않고 "카메라 화면 없음"
def test_no_cam_view_means_no_frame(tmp_path):
    shot = fs.read("top", folder=tmp_path)
    assert not shot.ok and shot.rgb is None
    assert "카메라 화면 없음" in fs.note(shot)


def test_closing_cam_view_clears_files(tmp_path):
    fs.write("top", _img(1), folder=tmp_path)
    fs.clear(["top", "side"], folder=tmp_path)  # 없는 자리도 괜찮음
    assert fs.read("top", folder=tmp_path).state == "없음"


# ⑤-3 오래된 화면(기본 2초 넘음)은 쓰지 않음
@pytest.mark.parametrize(("age", "ok"), [(0.0, True), (1.9, True), (2.0, True), (2.1, False)])
def test_stale_frame_is_not_used(tmp_path, age, ok):
    fs.write("top", _img(5), t=1000.0, folder=tmp_path)
    shot = fs.read("top", max_age=2.0, now=1000.0 + age, folder=tmp_path)
    assert shot.ok is ok
    if not ok:
        assert shot.state == "오래됨" and shot.rgb is None
        assert "2.1초" in fs.note(shot, 2.0) and "카메라 화면 없음" in fs.note(shot, 2.0)


def test_max_age_setting_is_respected(tmp_path):
    fs.write("top", _img(5), t=1000.0, folder=tmp_path)
    assert not fs.read("top", max_age=1.0, now=1001.5, folder=tmp_path).ok
    assert fs.read("top", max_age=5.0, now=1001.5, folder=tmp_path).ok


def test_default_max_age_is_two_seconds():
    assert fs.MAX_AGE == 2.0


def test_broken_file_is_not_used(tmp_path):
    fs.path_of("top", tmp_path).write_bytes(b"not a frame")
    shot = fs.read("top", folder=tmp_path)
    assert shot.state == "읽기 실패" and not shot.ok


def test_sharer_thread_writes_and_stops(tmp_path):
    sharer = fs.Sharer({"top": FakeWorker(_img(9))}, every=0.01, folder=tmp_path)
    done = threading.Event()
    sharer.start()
    for _ in range(200):
        if fs.path_of("top", tmp_path).exists():
            done.set()
            break
        threading.Event().wait(0.01)
    sharer.stop()
    sharer.join(timeout=1.0)
    assert done.is_set() and not sharer.is_alive()
    assert fs.read("top", folder=tmp_path).ok


def test_eyes_setting_exists_with_two_second_default():
    from app.ui import widgets as w

    key, _, rng, default = w.CFG["eyes"][0]
    assert key == "max_age" and default == 2.0
    assert rng[0] <= default <= rng[1]


def test_write_retries_when_reader_holds_file(tmp_path, monkeypatch):
    """Windows: 읽는 쪽이 파일을 연 순간 이름 바꾸기가 막혀도 다시 해서 쓴다."""
    real = type(tmp_path).replace
    calls = {"n": 0}

    def flaky(self, target):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise PermissionError("읽는 중")
        return real(self, target)

    monkeypatch.setattr(type(tmp_path), "replace", flaky)
    monkeypatch.setattr(fs, "REPLACE_WAIT", 0)
    fs.write("top", _img(4), folder=tmp_path)
    assert calls["n"] == 3
    assert fs.read("top", folder=tmp_path).ok


# ⑤-3 카메라가 끊겨 일꾼이 마지막 화면만 들고 있으면, 다시 써도 오래됨 (손 정지를 놓치지 않게)
class CamWorkerLike(FakeWorker):
    """dv.CamWorker 처럼 화면을 받은 시각 t 를 들고 있는 일꾼."""

    def __init__(self, rgb, t):
        super().__init__(rgb)
        self.t = t


def test_frozen_camera_frame_becomes_stale(tmp_path):
    import time

    worker = CamWorkerLike(_img(1), t=time.time() - 3.0)  # 3초 전에 마지막으로 받음
    sharer = fs.Sharer({"top": worker}, folder=tmp_path)
    assert sharer.once() == 1  # 지금 다시 써도
    shot = fs.read("top", max_age=2.0, folder=tmp_path)
    assert shot.state == "오래됨" and shot.rgb is None


def test_fresh_camera_frame_is_used(tmp_path):
    import time

    sharer = fs.Sharer({"top": CamWorkerLike(_img(1), t=time.time())}, folder=tmp_path)
    sharer.once()
    assert fs.read("top", max_age=2.0, folder=tmp_path).ok


def test_same_frame_keeps_first_seen_time_without_t(tmp_path, monkeypatch):
    """받은 시각을 모르는 일꾼: 같은 화면이면 처음 본 시각을 그대로 쓴다."""
    clock = {"now": 1000.0}
    monkeypatch.setattr(fs.time, "time", lambda: clock["now"])
    worker = FakeWorker(_img(1))
    sharer = fs.Sharer({"top": worker}, folder=tmp_path)
    sharer.once()
    clock["now"] = 1003.0  # 화면이 그대로인 채 3초 지남
    sharer.once()
    assert fs.read("top", max_age=2.0, folder=tmp_path).state == "오래됨"
    worker.rgb = _img(2)  # 새 화면이 오면 다시 최신
    sharer.once()
    assert fs.read("top", max_age=2.0, folder=tmp_path).ok


@pytest.mark.parametrize(
    ("state", "busy", "stop"),
    [
        ("ok", True, False),
        ("없음", True, True),
        ("오래됨", True, True),
        ("읽기 실패", True, False),
        ("없음", False, False),
        ("오래됨", False, False),
    ],
)
def test_must_stop_when_no_frame_and_arm_moving(state, busy, stop):
    assert fs.must_stop(fs.Shared(state), busy) is stop


# ---- 실제 판단 경로: 한방 '눈'(pages_auto._eyes) 을 가짜 화면·가짜 팔로 돌린다 ----


class _SS(dict):
    """st.session_state 흉내 (속성으로도 읽고 씀)."""

    __getattr__ = dict.get

    def __setattr__(self, k, v):
        self[k] = v


@pytest.fixture
def eyes(tmp_path, monkeypatch):
    import types

    from app.ui import pages_auto as pa

    L = {"task": "t", "stream": [], "t0": 0.0}
    ss = _SS(task="t", live=L)
    calls = {"hands": [], "stop": 0, "caption": [], "busy": False}
    st = types.SimpleNamespace(session_state=ss, caption=calls["caption"].append)
    w = types.SimpleNamespace(
        cfg=lambda k: {"max_age": 2.0} if k == "eyes" else {"frames": 3},
        td=lambda: {"manual": {"order": []}},
        HANBANG_DIR=tmp_path,
    )

    def detect_hands(rgb, depth):
        calls["hands"].append((rgb, depth))
        return [{"hand": 1}]

    ai = types.SimpleNamespace(model_path=lambda k: "hand.onnx", detect_hands=detect_hands)
    dv = types.SimpleNamespace(
        busy=lambda: calls["busy"],
        stop_all=lambda: calls.__setitem__("stop", calls["stop"] + 1),
    )
    cb = types.SimpleNamespace(load=lambda cam, d: None)
    for name, obj in {"st": st, "w": w, "ai": ai, "dv": dv, "cb": cb}.items():
        monkeypatch.setattr(pa, name, obj)
    monkeypatch.setattr(fs, "SHARE_DIR", tmp_path)
    # _eyes 는 st.fragment 로 감싸여 있어 감싸기 전 함수를 부른다
    return types.SimpleNamespace(run=pa._eyes.__wrapped__, calls=calls, ss=ss, L=L, folder=tmp_path)


def test_eyes_judges_on_cam_view_frame(eyes):
    """⑤-1 카메라 창이 쓴 화면이 그대로 손 판단에 들어가고, 팔이 움직이면 세운다."""
    rgb, depth = _img(7), np.full((4, 6), 812, dtype=np.uint16)
    fs.Sharer({"top": FakeWorker(rgb, depth)}, folder=eyes.folder).once()
    eyes.calls["busy"] = True
    eyes.run()
    ((seen_rgb, seen_depth),) = eyes.calls["hands"]
    assert np.array_equal(seen_rgb, rgb) and np.array_equal(seen_depth, depth)
    assert eyes.calls["stop"] == 1 and eyes.ss.estop is True


def test_eyes_does_not_judge_after_cam_view_closed(eyes):
    """⑤-2 카메라 창을 닫으면 판단 함수를 부르지 않고 "카메라 화면 없음"을 보인다."""
    fs.Sharer({"top": FakeWorker(_img(7))}, folder=eyes.folder).once()
    fs.clear(["top"], folder=eyes.folder)  # 카메라 창 종료
    eyes.run()
    assert eyes.calls["hands"] == []
    assert "카메라 화면 없음" in eyes.calls["caption"][-1]
    assert eyes.calls["stop"] == 0  # 팔이 쉬고 있으면 세울 것도 없음


def test_eyes_stops_moving_arm_when_frame_missing(eyes):
    """화면이 없어 손을 볼 수 없는데 팔이 움직이는 중이면 세운다 (손 정지를 놓치지 않게)."""
    eyes.calls["busy"] = True
    eyes.run()
    assert eyes.calls["hands"] == []
    assert eyes.calls["stop"] == 1 and eyes.ss.estop is True
    assert eyes.L["stream"][-1]["f"] == "HOLD"


def test_eyes_stops_moving_arm_when_camera_frozen(eyes):
    """⑤-3 카메라가 끊겨 멈춘 화면만 다시 쓰이면 판단하지 않고, 움직이던 팔을 세운다."""
    import time

    fs.Sharer({"top": CamWorkerLike(_img(1), t=time.time() - 3.0)}, folder=eyes.folder).once()
    eyes.calls["busy"] = True
    eyes.run()
    assert eyes.calls["hands"] == []
    assert eyes.calls["stop"] == 1
