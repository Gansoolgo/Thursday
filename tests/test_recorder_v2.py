"""한방 v2 녹화 · 사진 (app/core/recorder.py, WBS 2.9).

완료 조건: mock 카메라로 프레임 수 = JSON 줄, 측면 · 손짓 카메라 안 들어감,
최대 길이 · 디스크 하한. 가짜 카메라만 쓰고 장치에는 접근하지 않는다.
tick() 을 직접 불러 박자를 흉내 낸다.
"""

import json
import os
import threading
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
        self.timebase = time.time  # 새 화면 시각의 시계 (make() 가 가짜 시계로 바꾼다)
        # 멈춘 카메라 → 마지막 화면 시각 (0.0 이면 한 장도 못 받음)
        self.frozen: dict[str, float] = {}

    def freeze(self, *slots):
        """연결은 그대로 두고 새 화면만 안 오게 한다 (뽑혀도 hub 는 연결 상태를 유지한다)."""
        for s in slots:
            self.frozen[s] = self.timebase()

    def freeze_never(self, *slots):
        """연결은 됐지만 첫 화면이 아직 없다."""
        for s in slots:
            self.frozen[s] = 0.0

    def cam(self, slot):
        return object() if slot in self.connected else None

    def frame(self, slot):
        self.asked.append(slot)
        if slot not in self.connected or self.frozen.get(slot) == 0.0:
            return None, None
        self.n += 1
        w, h = self.size
        rgb = np.full((h, w, 3), (self.n * 7) % 256, np.uint8)
        return rgb, None

    def frame_time(self, slot):
        if slot in self.frozen:
            return self.frozen[slot]
        return self.timebase()  # 살아 있는 카메라는 계속 새 화면을 받는다


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make(tmp_path, hub=None, clock=None, **kw):
    hub = hub or FakeHub()
    clock = clock or Clock()
    if hasattr(hub, "timebase"):
        hub.timebase = clock  # 화면 시각 · 녹화기의 wall 이 같은 가짜 시계를 본다
    kw.setdefault("wall", clock)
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
    assert not r.recording and r._session is None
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


# ---------------- Codex 지적 F13 ~ F18 ----------------
class Boom(Exception):
    """OSError 가 아닌 변환 · 인코딩 오류(cv2.error 같은 것)를 흉내 낸다."""


def test_f13_non_oserror_in_writer_closes_with_write_error(tmp_path, monkeypatch):
    r, _, clock = make(tmp_path)
    r.start()
    clock.t += 0.1
    assert r.tick()

    def bad(self, rgb):
        raise Boom("변환 실패")

    monkeypatch.setattr(rc._Writer, "write", bad)
    clock.t += 0.1
    assert r.tick() is False  # 예외가 밖으로 새지 않는다
    assert not r.recording
    assert r.last["reason"] == rc.R_WRITE and "변환 실패" in r.error
    d = tmp_path / "rec" / r.last["dir"]
    assert json.loads((d / "meta.json").read_text(encoding="utf-8"))["ended"]  # meta 마감


def test_f13_thread_does_not_die_leaving_recording_true(tmp_path, monkeypatch):
    def bad(self, rgb):
        raise Boom("인코딩 실패")

    monkeypatch.setattr(rc._Writer, "write", bad)
    gate = threading.Event()

    class GatedHub(FakeHub):
        def frame(self, slot):  # 시험이 스레드를 잡아 둘 때까지 첫 박자를 붙잡는다 (결정적)
            gate.wait(5)
            return super().frame(slot)

    r = rc.Recorder(
        GatedHub(), root=tmp_path / "rec", photos_dir=tmp_path / "p", fps=30,
        free_bytes=lambda p: 50 * GB,
    )  # fmt: skip
    assert r.start()["ok"]
    t = r._session.thread  # 잠금 없이 읽는다 — 스레드는 아직 hub.frame() 에 막혀 있다
    gate.set()
    t.join(timeout=5)  # 스레드가 스스로 끝날 때까지 (recording 만 보고 last 를 읽지 않는다)
    assert not t.is_alive()  # 스레드가 죽은 채 "녹화 중" 이 남지 않는다
    assert not r.recording
    assert r.last["reason"] == rc.R_WRITE and "인코딩 실패" in r.error
    d = tmp_path / "rec" / r.last["dir"]
    saved = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    assert saved["reason"] == rc.R_WRITE and saved["ended"]
    r.stop()


class _BadJsonl:
    def write(self, s):
        raise OSError("줄 쓰기 실패")

    def flush(self):
        pass

    def close(self):
        pass


def test_f14_normal_recording_is_marked_complete(tmp_path):
    _, _, meta, d = record(tmp_path, n=3)
    assert meta["complete"] is True
    assert json.loads((d / "meta.json").read_text(encoding="utf-8"))["complete"] is True


def test_f14_json_line_failure_marks_meta_broken(tmp_path):
    r, _, clock = make(tmp_path)
    r.start()
    clock.t += 0.1
    assert r.tick()
    r._jsonl.close()
    r._jsonl = _BadJsonl()  # MP4 는 써지고 대응 JSON 줄은 실패
    clock.t += 0.1
    assert r.tick() is False
    meta = r.last
    assert meta["reason"] == rc.R_WRITE and meta["complete"] is False and meta["broken"]
    d = tmp_path / "rec" / meta["dir"]
    assert json.loads((d / "meta.json").read_text(encoding="utf-8"))["complete"] is False
    assert mp4_frames(d / "top.mp4") == 2 and len(lines(d)) == 1  # 줄 없는 프레임이 남았다


def test_f14_failure_in_middle_camera_marks_meta_broken(tmp_path, monkeypatch):
    r, _, clock = make(tmp_path)
    r.start()
    clock.t += 0.1
    assert r.tick()
    real_write = rc._Writer.write

    def flaky(self, rgb):
        if self.path.name == "left.mp4":
            raise Boom("왼쪽 실패")
        return real_write(self, rgb)

    monkeypatch.setattr(rc._Writer, "write", flaky)  # top 은 쓰고 left 에서 실패
    clock.t += 0.1
    assert r.tick() is False
    assert r.last["complete"] is False and r.last["reason"] == rc.R_WRITE


class SpyLock:
    """RLock 을 감싸 지켜보는 스레드가 잠금을 잡으려 할 때 알려 준다 (경쟁을 결정적으로)."""

    def __init__(self):
        self._l = threading.RLock()
        self.watch: threading.Thread | None = None
        self.attempt = threading.Event()

    def __enter__(self):
        if threading.current_thread() is self.watch:
            self.attempt.set()
        self._l.acquire()
        return self

    def __exit__(self, *a):
        self._l.release()


def test_f15_stop_waiting_for_the_first_lock_does_not_close_the_next_recording(tmp_path):
    """stop() 이 첫 잠금을 기다리는 사이 옛 녹화가 끝나고 새 start() 가 먼저 잡는다."""
    r, _, clock = make(tmp_path, max_minutes=0.5)
    first = r.start()
    assert first["ok"]
    spy = r._lock = SpyLock()
    out: dict = {}
    stopper = threading.Thread(target=lambda: out.update(meta=r.stop()), name="stopper")
    spy.watch = stopper
    second: dict = {}
    with spy:  # 박자(tick)가 잠금을 잡고 있는 동안
        stopper.start()
        assert spy.attempt.wait(5)  # stop() 은 이미 정지 대상을 정했고 잠금을 기다린다
        clock.t += 31
        assert r.tick() is False  # 옛 녹화가 길이 제한으로 끝난다
        second.update(r.start())  # 새 start() 가 먼저 잠금을 쓴다
    stopper.join(timeout=10)
    assert not stopper.is_alive()
    assert second["ok"] and second["dir"] != first["dir"]
    assert out["meta"]["reason"] == rc.R_MAX and out["meta"]["dir"] == Path(first["dir"]).name
    assert r.recording  # 새 녹화는 닫히지 않았다
    assert r.status()["dir"] == Path(second["dir"]).name
    assert r.stop()["reason"] == rc.R_STOPPED


def test_f15_stop_while_idle_returns_last_and_new_stop_closes_new_recording(tmp_path):
    r, _, _ = make(tmp_path)
    r.start()
    a = r.stop()
    r.start()
    b = r.stop()  # 지금 도는 녹화를 요청하는 정지는 그 녹화를 닫는다
    assert a["dir"] != b["dir"] and b["reason"] == rc.R_STOPPED and not r.recording


def test_f16_same_second_photos_get_distinct_paired_names(tmp_path, monkeypatch):
    from datetime import datetime

    fixed = lambda: datetime(2026, 12, 6, 15, 0, 0)  # noqa: E731
    r, _, _ = make(tmp_path, now=fixed)
    real = rc._cv2()
    barrier = threading.Barrier(2, timeout=5)

    class Cv2Proxy:
        def __getattr__(self, name):
            return getattr(real, name)

        def imencode(self, *a, **k):  # 두 요청이 같은 순간에 PNG 를 만들게 맞춘다
            try:
                barrier.wait()
            except threading.BrokenBarrierError:
                pass
            return real.imencode(*a, **k)

    monkeypatch.setattr(rc, "_cv2", lambda: Cv2Proxy())
    out: list[dict] = []
    ts = [threading.Thread(target=lambda: out.append(r.photo())) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=10)
    assert len(out) == 2 and all(x["ok"] for x in out)
    assert out[0]["png"] != out[1]["png"] and out[0]["json"] != out[1]["json"]
    for x in out:  # PNG · JSON 이름이 짝으로 맞다
        assert Path(x["png"]).with_suffix(".json") == Path(x["json"])
        assert json.loads(Path(x["json"]).read_text(encoding="utf-8"))["camera"] == "top"
    assert len(list((tmp_path / "photos").glob("*.png"))) == 2
    assert len(list((tmp_path / "photos").glob("*.json"))) == 2


def test_f17_disk_check_error_while_recording_ends_with_disk_unknown(tmp_path):
    state = {"fail": False}

    def free(p):
        if state["fail"]:
            raise OSError("디스크 확인 실패")
        return 50 * GB

    r, _, clock = make(tmp_path, free_bytes=free)
    r.start()
    clock.t += 0.1
    assert r.tick()
    state["fail"] = True
    clock.t += rc.DISK_CHECK_S + 0.1
    assert r.tick() is False
    assert not r.recording and r.last["reason"] == "disk_unknown"


def test_f17_photo_refused_when_disk_check_fails(tmp_path):
    def free(p):
        raise OSError("디스크 확인 실패")

    r, _, _ = make(tmp_path, free_bytes=free)
    res = r.photo()
    assert not res["ok"] and "디스크" in res["msg"]
    assert not (tmp_path / "photos").exists()  # 아무것도 쓰지 않는다


def test_f17_photo_checks_nearest_existing_parent_not_repo_root(tmp_path):
    seen: list[Path] = []

    def free(p):
        seen.append(Path(p))
        return 50 * GB

    r, _, _ = make(tmp_path, free_bytes=free)
    assert not (tmp_path / "photos").exists()
    assert r.photo()["ok"]
    assert seen == [tmp_path]


def test_f18_all_cameras_disconnected_ends_with_no_camera(tmp_path):
    r, hub, clock = make(tmp_path)
    r.start()
    clock.t += 0.1
    assert r.tick()
    hub.connected.clear()  # 위 · 손목 카메라가 모두 끊김
    clock.t += 0.1
    assert r.tick() is False
    assert not r.recording and r.last["reason"] == rc.R_NO_CAMERA
    d = tmp_path / "rec" / r.last["dir"]
    assert len(lines(d)) == 1 == r.last["lines"]  # null 줄을 더 쓰지 않는다


# ---------------- Codex 2차 지적 (재검토) ----------------
class _PartialVw:
    """MP4 에 일부를 쓴 뒤 예외를 던지는 VideoWriter 흉내 (프레임 수는 늘지 않는다)."""

    def __init__(self, real):
        self.real = real

    def write(self, frame):
        self.real.write(frame)
        raise Boom("일부만 쓰고 실패")

    def release(self):
        self.real.release()


def test_f14_partial_mp4_write_in_first_camera_marks_meta_broken(tmp_path):
    r, _, clock = make(tmp_path)
    r.start()
    clock.t += 0.1
    assert r.tick()
    top = r._writers["top"]
    top._vw = _PartialVw(top._vw)  # 첫 카메라가 파일에 영향을 준 뒤 예외
    clock.t += 0.1
    assert r.tick() is False
    meta = r.last
    assert meta["reason"] == rc.R_WRITE
    assert meta["cameras"]["top"]["frames"] == meta["lines"] == 1  # 수는 짝이 맞아 보인다
    assert meta["complete"] is False and "top.mp4" in meta["broken"]
    d = tmp_path / "rec" / meta["dir"]
    assert json.loads((d / "meta.json").read_text(encoding="utf-8"))["complete"] is False


def test_f4_connected_but_frozen_frames_end_with_no_camera(tmp_path):
    r, hub, clock = make(tmp_path)
    r.start()
    clock.t += 0.1
    assert r.tick()
    hub.freeze("top", "left", "right")  # 뽑혔지만 연결 상태는 남고 마지막 화면만 돌려준다
    clock.t += 1.0
    assert r.tick() and r.recording  # 일시적인 지연은 기다려 준다
    clock.t += rc.STALE_S  # 새 화면 없이 유예를 넘김
    assert r.tick() is False
    assert not r.recording and r.last["reason"] == rc.R_NO_CAMERA


def test_f4_one_live_camera_keeps_recording(tmp_path):
    r, hub, clock = make(tmp_path)
    r.start()
    hub.freeze("top", "left")  # 손목 하나(right)는 계속 새 화면을 받는다
    clock.t += 10 * rc.STALE_S
    assert r.tick() and r.recording


def test_f4_cameras_without_a_first_frame_get_a_grace_then_end(tmp_path):
    r, hub, clock = make(tmp_path)
    r.start()
    hub.freeze_never("top", "left", "right")  # 연결만 됐고 첫 화면이 아직 없다
    clock.t += 1.0
    assert r.tick() and r.recording  # 시작 직후 유예
    clock.t += rc.STALE_S
    assert r.tick() is False and r.last["reason"] == rc.R_NO_CAMERA


# ---------------- 사진: 예약 · 임시 파일 · 공개 순서 ----------------
def test_f6_final_names_stay_hidden_until_both_files_are_complete(tmp_path):
    seen: dict = {}

    def world():
        seen["listing"] = sorted(
            p.name for p in (tmp_path / "photos").iterdir() if p.suffix in (".png", ".json")
        )
        return None

    r, _, _ = make(tmp_path, world=world)
    res = r.photo()
    assert res["ok"]
    assert seen["listing"] == []  # 저장 도중에는 최종 이름의 PNG · JSON 이 안 보인다
    assert Path(res["png"]).stat().st_size > 0 and Path(res["json"]).stat().st_size > 0
    names = sorted(p.name for p in (tmp_path / "photos").iterdir())
    assert names == sorted([Path(res["png"]).name, Path(res["json"]).name])  # 임시 흔적 없음


def test_f6_json_is_published_before_png(tmp_path, monkeypatch):
    order: list[str] = []
    real = os.replace

    def spy(src, dst):
        order.append(Path(dst).suffix)
        return real(src, dst)

    r, _, _ = make(tmp_path)
    monkeypatch.setattr(os, "replace", spy)
    assert r.photo()["ok"]
    assert order == [".json", ".png"]  # 목록은 PNG 가 보여야 사진으로 치므로 PNG 가 마지막


def test_f6_failed_publish_leaves_no_files_and_name_is_reusable(tmp_path, monkeypatch):
    from datetime import datetime

    real = os.replace

    def flaky(src, dst):
        if Path(dst).suffix == ".png":
            raise OSError("공개 실패")
        return real(src, dst)

    fixed = lambda: datetime(2026, 12, 6, 15, 0, 0)  # noqa: E731
    r, _, _ = make(tmp_path, now=fixed)
    with monkeypatch.context() as m:
        m.setattr(os, "replace", flaky)
        res = r.photo()
    assert not res["ok"]
    assert list((tmp_path / "photos").iterdir()) == []  # 먼저 공개한 JSON 까지 거둔다
    again = r.photo()
    assert again["ok"] and Path(again["png"]).stem == "20261206-150000"  # 이름이 안 막힌다
