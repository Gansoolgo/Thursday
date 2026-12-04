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
