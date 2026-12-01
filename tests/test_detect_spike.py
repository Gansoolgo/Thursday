"""#7 녹화 도구 — 카메라 자리 해석 · 버튼 · 녹화 상태 (카메라 · OpenCV 없이)."""

import csv
import json

import numpy as np
import pytest

from spikes import detect as dt


class FakeWriter:
    def __init__(self, path, fps, size):
        self.path, self.fps, self.size, self.n, self.closed = path, fps, size, 0, False

    def write(self, bgr):
        assert (bgr.shape[1], bgr.shape[0]) == self.size
        self.n += 1

    def release(self):
        self.closed = True


def _tiles(*slots):
    return {s: (np.zeros((480, 640, 3), np.uint8) if s in slots else None) for s in dt.SLOTS}


def test_default_sources_pairs_then_config_then_hp60c():
    config = {"cameras": {"left": "usb@4.4", "right": "usb@1", "side": "none", "top": "none"}}
    assert dt.default_sources(config) == {
        "top": "hp60c:0",
        "side": "hp60c:1",
        "left": "usb@4.4",
        "right": "usb@1",
    }
    # 이 PC 에서 짝 맞추기로 바꾼 위치가 먼저
    assert dt.default_sources(config, {"left": "2.3"})["left"] == "usb@2.3"


def test_hp60c_uvc_name_is_not_a_wrist_camera():
    assert dt.is_hp60c_name("ASJ ZNX_NVT") and not dt.is_hp60c_name("USB2.0 Camera")


def test_parse_cams_overrides_and_rejects_bad_slot():
    assert dt.parse_cams("top=hp60c:1, left=usb:2") == {"top": "hp60c:1", "left": "usb:2"}
    assert dt.parse_cams("") == {}
    with pytest.raises(ValueError):
        dt.parse_cams("front=hp60c:0")


def test_buttons_follow_state():
    assert dt.enabled("start", "idle") and not dt.enabled("pause", "idle")
    assert not dt.enabled("start", "rec") and dt.enabled("finish", "paused")
    labels = {a: lab for a, lab, _ in dt.buttons("paused")}
    assert labels["pause"] == "▶ 계속"
    # 버튼 가운데를 누르면 그 동작, 꺼진 버튼은 None
    (_, _, (x0, y0, x1, y1)) = next(b for b in dt.buttons("idle") if b[0] == "start")
    assert dt.hit((x0 + x1) // 2, (y0 + y1) // 2, "idle") == "start"
    assert dt.hit((x0 + x1) // 2, (y0 + y1) // 2, "rec") is None


def test_recorder_start_pause_finish(tmp_path):
    made = []

    def factory(path, fps, size):
        made.append(FakeWriter(path, fps, size))
        return made[-1]

    rec = dt.Recorder(tmp_path, 10.0, factory)
    assert rec.write(_tiles("top"), {}, now=0) is False  # 시작 전에는 안 씀
    session = rec.start({"top": "hp60c:0", "left": "usb@4.4"}, now=100.0)
    for k in range(3):
        rec.write(_tiles("top", "left"), {"top": 0.05, "left": 0.02}, now=100.1 + k * 0.1)
    rec.toggle_pause(now=101.0)
    assert rec.write(_tiles("top", "left"), {}, now=101.5) is False  # 일시정지 중에는 안 씀
    rec.toggle_pause(now=103.0)
    rec.write(_tiles("top", "left"), {"top": 0.05, "left": 0.02}, now=103.1)
    r = rec.finish(now=104.0)

    assert rec.state == "idle" and r["frames"] == 4
    assert r["record_s"] == pytest.approx(2.0)  # 1.0 + 1.0, 일시정지 2초는 뺌
    assert r["pauses_s"] == [[1.0, 3.0]]
    assert r["videos"] == ["cam_left.mp4", "cam_top.mp4"]
    assert all(w.n == 4 and w.closed for w in made)  # 두 영상의 프레임 수가 같음 = 같은 순간끼리 짝
    meta = json.loads((session / "meta.json").read_text(encoding="utf-8"))
    assert meta["sources"]["left"] == "usb@4.4"
    rows = list(csv.DictReader((session / "frames.csv").open(encoding="utf-8")))
    assert [r["frame"] for r in rows] == ["0", "1", "2", "3"] and rows[0]["age_side"] == ""


def test_recorder_skips_missing_camera_and_finish_while_paused(tmp_path):
    rec = dt.Recorder(tmp_path, 10.0, FakeWriter)
    rec.start({"top": "hp60c:0"}, now=0.0)
    rec.write(_tiles("top"), {"top": 0.0}, now=0.1)
    rec.toggle_pause(now=0.5)
    r = rec.finish(now=2.0)  # 일시정지 상태에서 끝내도 저장
    assert r["videos"] == ["cam_top.mp4"] and r["record_s"] == pytest.approx(0.5)
    assert r["pauses_s"] == [[0.5, 2.0]]
    assert rec.finish() is None  # 이미 끝남


class FakeArm:
    """SO101Arm 모양 (토크 · stop 순서를 기록)."""

    def __init__(self, ok=True):
        self.ok, self.torque_on, self.error, self.calls = ok, True, "", []

    def stop(self):
        self.calls.append("stop")

    def torque(self, on):
        self.calls.append(("torque", on))
        self.torque_on = on
        return True

    def release_stop(self):
        self.calls.append("release")

    def close(self):
        self.calls.append("close")


def test_arm_torque_off_needs_second_press_within_time():
    arm = FakeArm()
    c = dt.ArmCtl("follower_a", lambda slot: arm)
    assert c.label(0) == "팔로워 1 연결"
    c.press(now=0.0)  # 1번째: 연결만 (토크는 안 건드림)
    assert c.connected and arm.calls == []
    c.press(now=1.0)  # 2번째: 확인 요청만 — 아직 안 꺼짐
    assert arm.torque_on is True and "한 번 더" in c.label(2.0)
    c.press(now=1.0 + dt.CONFIRM_S + 0.5)  # 시간이 지나면 다시 확인 요청부터
    assert arm.torque_on is True
    c.press(now=1.0 + dt.CONFIRM_S + 1.0)  # 시간 안에 한 번 더 → 꺼짐
    assert arm.torque_on is False and c.label(10) == "팔로워 1 토크 켜기"


def test_arm_torque_on_holds_position_first():
    arm = FakeArm()
    arm.torque_on = False
    c = dt.ArmCtl("follower_b", lambda slot: arm)
    c.press(now=0.0)
    c.press(now=0.1)  # 켜기는 확인 없이 바로, 단 목표 = 지금 위치 먼저
    assert arm.calls == ["stop", ("torque", True), "release"] and arm.torque_on is True
    c.close()
    assert arm.calls[-1] == "close" and ("torque", False) not in arm.calls  # 닫아도 토크 유지


def test_arm_connect_failure_keeps_button_as_connect():
    bad = FakeArm(ok=False)
    bad.error = "포트 못 찾음"
    c = dt.ArmCtl("follower_a", lambda slot: bad)
    assert "연결 실패 포트 못 찾음" in c.press(now=0.0)
    assert c.label(0) == "팔로워 1 연결" and bad.calls == []


def test_arm_buttons_hit():
    (x0, y0, x1, y1), (u0, v0, u1, v1) = dt.arm_buttons(2)
    assert x1 < u0 and u1 <= dt.TILE_W * 2
    assert dt.arm_hit((x0 + x1) // 2, (y0 + y1) // 2) == 0
    assert dt.arm_hit((u0 + u1) // 2, (v0 + v1) // 2) == 1
    assert dt.arm_hit(5, 5) is None


def test_parse_rot_and_rotate_180():
    assert dt.parse_rot("right=180, top=90") == {"right": 180, "top": 90}
    assert dt.parse_rot("") == {}
    with pytest.raises(ValueError):
        dt.parse_rot("right=45")
    img = np.arange(6, dtype=np.uint8).reshape(2, 3)
    assert (dt.rotate(img, 180) == img[::-1, ::-1]).all()
    assert dt.rotate(img, 90).shape == (3, 2) and dt.rotate(img, 90)[0, 0] == img[1, 0]  # 시계 방향
    assert dt.rotate(img, 0) is img
