"""한방 v2 녹화 · 사진 (app/core/recorder.py, WBS 2.9).

완료 조건: mock 카메라로 프레임 수 = JSON 줄, 측면 · 손짓 카메라 안 들어감,
최대 길이 · 디스크 하한. 가짜 카메라만 쓰고 장치에는 접근하지 않는다.
tick() 을 직접 불러 박자를 흉내 낸다.
"""

import json
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pytest

from app.core import recorder as rc
from app.core.config_v2 import from_dict
from app.ui.v2 import runtime

cv2 = pytest.importorskip("cv2")
GB = 10**9


class FakeHub:
    """cam · frame · frame_time 만 있는 장치 모음. 카메라마다 크기와 연결을 정한다."""

    def __init__(self, cams=("top", "left", "right", "side"), size=(64, 48)):
        self.connected = set(cams)
        self.size = size
        self.n = 0
        self.asked: list[str] = []  # frame() 이 불린 카메라 — 측면 · 손짓을 읽는지 보려고

    def cam(self, slot):
        return object() if slot in self.connected else None

    def frame(self, slot):
        self.asked.append(slot)
        if slot not in self.connected:
            return None, None
        self.n += 1
        w, h = self.size
        rgb = np.full((h, w, 3), (self.n * 7) % 256, np.uint8)
        return rgb, None

    def frame_time(self, slot):
        return 100.0 + self.n


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make(tmp_path, hub=None, clock=None, **kw):
    hub = hub or FakeHub()
    clock = clock or Clock()
    kw.setdefault("free_bytes", lambda p: 50 * GB)
    kw.setdefault("fps", 10)
    r = rc.Recorder(
        hub,
        root=tmp_path / "rec",
        photos_dir=tmp_path / "photos",
        clock=clock,
        thread=False,
        **kw,
    )
    return r, hub, clock


def mp4_frames(path):
    cap = cv2.VideoCapture(str(path))
    n = 0
    while True:
        ok, _ = cap.read()
        if not ok:
            break
        n += 1
    cap.release()
    return n


def lines(d):
    return [json.loads(x) for x in (d / "frames.jsonl").read_text(encoding="utf-8").splitlines()]


def record(tmp_path, n=5, **kw):
    r, hub, clock = make(tmp_path, **kw)
    res = r.start()
    assert res["ok"], res
    for _ in range(n):
        clock.t += 0.1
        assert r.tick()
    meta = r.stop()
    return r, hub, meta, tmp_path / "rec" / meta["dir"]


# ---------------- 프레임 수 = JSON 줄 ----------------
def test_frames_in_each_mp4_equal_json_lines(tmp_path):
    _, _, meta, d = record(tmp_path, n=6)
    rows = lines(d)
    assert len(rows) == 6 == meta["lines"]
    for cam in ("top", "left", "right"):
        assert mp4_frames(d / f"{cam}.mp4") == 6 == meta["cameras"][cam]["frames"]
        assert [r["frames"][cam] for r in rows] == list(range(6))  # 줄마다 프레임 번호가 이어진다


def test_folder_has_only_the_documented_files(tmp_path):
    _, _, meta, d = record(tmp_path, n=2)
    assert sorted(p.name for p in d.iterdir()) == [
        "frames.jsonl", "left.mp4", "meta.json", "right.mp4", "top.mp4",
    ]  # fmt: skip
    m = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    assert m["reason"] == rc.R_STOPPED and m["ended"] and m["fps"] == 10
    assert m["cameras"]["top"]["size"] == [64, 48]


# ---------------- 측면 · 손짓 카메라는 들어가지 않는다 ----------------
def test_side_and_gesture_cameras_never_recorded(tmp_path):
    assert rc.CAMERAS == ("top", "left", "right")
    hub = FakeHub(cams=("top", "left", "right", "side", "gesture"))
    _, hub, meta, d = record(tmp_path, hub=hub, n=3)
    assert set(meta["cameras"]) == {"top", "left", "right"}
    assert not (d / "side.mp4").exists() and not (d / "gesture.mp4").exists()
    assert set(hub.asked) == {"top", "left", "right"}  # 측면 · 손짓 화면은 읽지도 않는다
    assert all(set(r["frames"]) == {"top", "left", "right"} for r in lines(d))


def test_recorder_has_no_way_to_add_cameras():
    import inspect

    assert "cameras" not in inspect.signature(rc.Recorder).parameters


def test_only_connected_cameras_are_recorded_and_none_means_no_start(tmp_path):
    _, _, meta, d = record(tmp_path, hub=FakeHub(cams=("top",)), n=2)
    assert set(meta["cameras"]) == {"top"} and not (d / "left.mp4").exists()
    r, _, _ = make(tmp_path, hub=FakeHub(cams=("side",)))
    res = r.start()
    assert not res["ok"] and "카메라" in res["msg"] and not r.recording


# ---------------- 카메라 화면이 한 박자 없을 때 ----------------
def test_missing_frame_leaves_null_not_a_made_up_one(tmp_path):
    r, hub, clock = make(tmp_path)
    r.start()
    clock.t += 0.1
    r.tick()
    hub.connected.discard("left")  # 중간에 왼쪽 손목 카메라가 끊김
    clock.t += 0.1
    r.tick()
    meta = r.stop()
    d = tmp_path / "rec" / meta["dir"]
    rows = lines(d)
    assert rows[1]["frames"]["left"] is None and rows[1]["frame_t"]["left"] is None
    assert mp4_frames(d / "left.mp4") == 1 == sum(x["frames"]["left"] is not None for x in rows)
    assert mp4_frames(d / "top.mp4") == 2


def test_different_size_frame_is_fitted_not_a_crash(tmp_path):
    r, hub, clock = make(tmp_path)
    r.start()
    clock.t += 0.1
    r.tick()
    hub.size = (32, 24)
    clock.t += 0.1
    assert r.tick()
    meta = r.stop()
    assert mp4_frames(tmp_path / "rec" / meta["dir"] / "top.mp4") == 2


# ---------------- 인식 결과 (World State · 손) ----------------
def test_without_world_state_json_says_so(tmp_path):
    _, _, _, d = record(tmp_path, n=2, hands=lambda: [(10, 20)])
    for row in lines(d):
        assert row["world"] is None and row["world_reason"] == rc.NO_WORLD
        assert row["hands"] == [[10, 20]]


def test_world_state_and_hands_are_written_as_they_are(tmp_path):
    @dataclass
    class Slot:
        occupied_by: str | None

    ws = {"valid": True, "slots": {"S1": Slot("A")}, "angle": np.float32(30.5)}
    _, _, _, d = record(tmp_path, n=1, world=lambda: ws, hands=lambda: [(1.5, 2.5)])
    row = lines(d)[0]
    assert row["world"]["slots"]["S1"] == {"occupied_by": "A"} and row["world"]["angle"] == 30.5
    assert "world_reason" not in row


def test_failing_world_or_hands_does_not_stop_recording(tmp_path):
    def boom():
        raise RuntimeError("인식 오류")

    _, _, meta, d = record(tmp_path, n=3, world=boom, hands=boom)
    assert meta["lines"] == 3 and meta["reason"] == rc.R_STOPPED
    row = lines(d)[0]
    assert row["world"] is None and "RuntimeError" in row["world_reason"]
    assert row["hands"] == [] and "RuntimeError" in row["hands_error"]


# ---------------- 최대 길이 · 디스크 하한 ----------------
def test_ends_by_itself_at_max_length(tmp_path):
    r, _, clock = make(tmp_path, max_minutes=0.5)  # 30초
    r.start()
    clock.t += 29.9
    assert r.tick() and r.recording
    clock.t += 0.2
    assert r.tick() is False and not r.recording
    assert r.last["reason"] == rc.R_MAX
    d = tmp_path / "rec" / r.last["dir"]
    assert mp4_frames(d / "top.mp4") == len(lines(d)) == 1


def test_does_not_start_when_disk_is_low(tmp_path):
    r, _, _ = make(tmp_path, free_bytes=lambda p: 1 * GB, min_free_gb=2.0)
    res = r.start()
    assert not res["ok"] and "디스크" in res["msg"]
    assert not r.recording and not (tmp_path / "rec").exists()  # 폴더도 만들지 않는다


def test_ends_when_disk_runs_low_while_recording(tmp_path):
    free = {"v": 50 * GB}
    r, _, clock = make(tmp_path, free_bytes=lambda p: free["v"], min_free_gb=2.0)
    r.start()
    clock.t += 0.1
    assert r.tick()
    free["v"] = 1 * GB
    clock.t += rc.DISK_CHECK_S + 0.1
    assert r.tick() is False
    assert r.last["reason"] == rc.R_DISK and r.last["lines"] == 1


def test_start_twice_is_refused_and_stop_when_idle_is_harmless(tmp_path):
    r, _, _ = make(tmp_path)
    assert r.stop() == {}
    assert r.start()["ok"]
    assert not r.start()["ok"]
    r.stop()
    assert r.stop()["reason"] == rc.R_STOPPED  # 한 번 더 불러도 마지막 정보만


def test_write_failure_ends_with_reason_and_keeps_what_was_written(tmp_path, monkeypatch):
    r, _, clock = make(tmp_path)
    r.start()
    clock.t += 0.1
    r.tick()

    def bad(self, rgb):
        raise OSError("디스크 가득")

    monkeypatch.setattr(rc._Writer, "write", bad)
    clock.t += 0.1
    assert r.tick() is False
    assert r.last["reason"] == rc.R_WRITE and "디스크 가득" in r.error
    assert (tmp_path / "rec" / r.last["dir"] / "meta.json").exists()


def test_two_recordings_in_the_same_second_get_different_folders(tmp_path):
    from datetime import datetime

    fixed = lambda: datetime(2026, 12, 6, 15, 0, 0)  # noqa: E731
    r, _, _ = make(tmp_path, now=fixed)
    a = r.start()["dir"]
    r.stop()
    b = r.start()["dir"]
    r.stop()
    assert a != b


# ---------------- 박자 스레드 ----------------
def test_thread_records_at_the_beat_and_stop_joins_it(tmp_path):
    hub = FakeHub()
    r = rc.Recorder(
        hub, root=tmp_path / "rec", photos_dir=tmp_path / "p", fps=30,
        free_bytes=lambda p: 50 * GB,
    )  # fmt: skip
    assert r.start()["ok"]
    end = time.time() + 3
    while time.time() < end and r.status()["frames"].get("top", 0) < 5:
        time.sleep(0.02)
    st = r.status()
    assert st["recording"] and st["frames"]["top"] >= 5
    meta = r.stop()
    assert not r.recording and r._thread is None
    d = tmp_path / "rec" / meta["dir"]
    assert mp4_frames(d / "top.mp4") == len(lines(d)) == meta["lines"] >= 5


# ---------------- 사진 ----------------
def test_photo_saves_top_original_png_and_json(tmp_path):
    r, _, _ = make(tmp_path, hands=lambda: [(3, 4)])
    res = r.photo()
    assert res["ok"]
    img = cv2.imread(res["png"])
    assert img is not None and img.shape[:2] == (48, 64)
    rec = json.loads(Path(res["json"]).read_text(encoding="utf-8"))
    assert rec["camera"] == "top" and rec["size"] == [64, 48]
    assert rec["world"] is None and rec["world_reason"] == rc.NO_WORLD and rec["hands"] == [[3, 4]]
    second = r.photo()  # 같은 초에 또 찍어도 덮어쓰지 않는다
    assert second["ok"] and second["png"] != res["png"]
    assert len(list((tmp_path / "photos").glob("*.png"))) == 2


def test_photo_without_top_camera_or_disk_is_refused(tmp_path):
    r, _, _ = make(tmp_path, hub=FakeHub(cams=("left",)))
    assert not r.photo()["ok"]
    r, _, _ = make(tmp_path, free_bytes=lambda p: 1 * GB)
    res = r.photo()
    assert not res["ok"] and "디스크" in res["msg"]


# ---------------- mock 장치 모음 (실제 hub + MockCamera) ----------------
def test_records_from_the_mock_hub_without_side_camera(tmp_path):
    cfg = from_dict(None)
    hub = runtime.build_mock_hub(cfg)
    hub.arm_hz = 100.0
    try:
        hub.connect_all()
        deadline = time.time() + 3
        while time.time() < deadline and any(
            hub.frame(c)[0] is None for c in ("top", "left", "right", "side")
        ):
            time.sleep(0.02)
        r = rc.Recorder(
            hub, root=tmp_path / "rec", photos_dir=tmp_path / "p", fps=10,
            free_bytes=lambda p: 50 * GB, thread=False,
        )  # fmt: skip
        assert r.start()["ok"]
        for _ in range(4):
            r.tick()
        meta = r.stop()
        d = tmp_path / "rec" / meta["dir"]
        assert sorted(p.name for p in d.glob("*.mp4")) == ["left.mp4", "right.mp4", "top.mp4"]
        assert [mp4_frames(d / f"{c}.mp4") for c in ("top", "left", "right")] == [4, 4, 4]
        assert len(lines(d)) == 4
    finally:
        hub.close()


def test_import_is_light_and_config_values_exist():
    import subprocess
    import sys

    out = subprocess.run(
        [sys.executable, "-c", "import sys, app.core.recorder; print('cv2' in sys.modules)"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()  # fmt: skip
    assert out == "False"  # cv2 는 파일을 쓸 때 처음 불러온다
    cfg = from_dict(None)
    assert (cfg.record_fps, cfg.record_max_minutes, cfg.record_min_free_gb) == (15, 10, 2.0)
