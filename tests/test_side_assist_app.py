"""측면 도움의 앱 연결 (runtime.build_world · SideBuilder, #183). 가짜 허브 · 가짜 계산만 쓴다."""

from types import SimpleNamespace

import numpy as np
import pytest

from app.core.config_v2 import from_dict
from app.ui.v2 import runtime, server
from app.vision import side_assist as sa
from app.vision import world_state as vw

RGB = np.zeros((480, 640, 3), np.uint8)
H = np.eye(3)
ON = {"camera_assist": {"side": True}}


@pytest.fixture
def calls(monkeypatch):
    """위 계산 · 측면 덧붙이기를 가짜로 바꾸고 받은 값을 남긴다."""
    got = {"top": [], "apply": []}

    def build_world_state(rgb, *, timestamp, **kw):
        got["top"].append(kw)
        world = {"valid": True, "timestamp": timestamp, "objects": [], "slots": {}}
        return vw.VisionResult(world, {}, ["위"])

    def apply(result, **kw):
        got["apply"].append(kw)
        out = vw.VisionResult(result.world, {}, ["측면까지", *result.notes])
        return SimpleNamespace(result=out)

    monkeypatch.setattr(vw, "load_top_h", lambda cfg=None: (H, (640, 480), "시험 보정"))
    monkeypatch.setattr(vw, "default_segmenter", lambda confidence=0.5: lambda rgb: [])
    monkeypatch.setattr(vw, "build_world_state", build_world_state)
    monkeypatch.setattr(sa, "apply", apply)
    return got


def rig(cfg_dict, *, side_camera=True):
    cfg = from_dict(cfg_dict)
    hub = runtime.build_mock_hub(cfg)
    assert hub.connect_cam("top", "usb:4").ok
    if side_camera:
        assert hub.connect_cam("side", "usb:5").ok
        hub.cams["side"].set_frame(RGB)
    hub.cams["top"].set_frame(RGB)
    loop = runtime.build_world(cfg, hub, mock=False)(SimpleNamespace(hands=[]))
    return hub, loop


def step_when_ready(hub, loop):
    import time

    end = time.time() + 5
    while time.time() < end:
        if hub.frame_time("top") and (hub.cam("side") is None or hub.frame_time("side")):
            break
        time.sleep(0.02)
    assert loop.step()


def test_off_is_the_same_call_as_before(calls):
    hub, loop = rig({})
    try:
        step_when_ready(hub, loop)
        assert calls["apply"] == []
        assert calls["top"][0]["slot_filter"] is not None
        assert not isinstance(calls["top"][0]["segment"], sa.RecordingSegmenter)
        assert not hasattr(loop, "reload_side")
        assert loop.status()["notes"] == ["위"]
    finally:
        hub.close()


def test_on_adds_the_side_view_and_moves_the_slot_rule_to_it(calls, monkeypatch):
    monkeypatch.setattr(
        sa.tc, "load", lambda *a, **kw: {"cameras": {}}
    )  # 이 PC 의 보정 파일을 읽지 않게
    hub, loop = rig(ON)
    try:
        step_when_ready(hub, loop)
        assert "slot_filter" not in calls["top"][0]
        assert isinstance(calls["top"][0]["segment"], sa.RecordingSegmenter)
        kw = calls["apply"][0]
        assert kw["slot_filter"] is not None and kw["always"] is True
        assert calls["top"][0]["pairs"] is kw["slot_filter"].pairs  # 둘일 때의 판단도 이어 간다
        assert kw["side_rgb"] is not None and kw["side_time"] > 0
        assert loop.status()["notes"][0] == "측면까지"
    finally:
        hub.close()


def test_on_without_side_camera_keeps_the_top_result(calls):
    hub, loop = rig(ON, side_camera=False)
    try:
        step_when_ready(hub, loop)
        assert calls["apply"] == []
        assert calls["top"][0]["slot_filter"] is not None
        notes = loop.status()["notes"]
        assert notes[0] == "위" and "측면 카메라 화면 없음" in notes[1]
        assert loop.latest()["valid"] is True
    finally:
        hub.close()


def test_side_recalibration_drops_old_results(calls, monkeypatch):
    monkeypatch.setattr(sa.tc, "load", lambda *a, **kw: {"cameras": {}})
    hub, loop = rig(ON)
    try:
        step_when_ready(hub, loop)
        assert loop.latest() is not None
        screen = server.ScreenServer.__new__(server.ScreenServer)  # 적용 부분만
        screen.brain = SimpleNamespace(world_loop=loop)
        screen.apply_calibration("side")
        assert loop.latest() is None and "측면" in loop.reason
    finally:
        hub.close()


def test_side_recalibration_does_nothing_when_off():
    screen = server.ScreenServer.__new__(server.ScreenServer)
    screen.brain = SimpleNamespace(world_loop=SimpleNamespace())
    screen.apply_calibration("side")  # 예외 없이 아무것도 안 한다


def builder(side, **kw):
    return sa.SideBuilder(lambda: (RGB, 10.0), load_camera=lambda side_rgb: side[0], **kw)


def run(b):
    return b(
        RGB,
        H=H,
        slots=[],
        image_size=(640, 480),
        segment=lambda rgb: [],
        slot_filter=vw.SlotFilter(),
        timestamp=10.0,
    )


def cam(h):
    return sa.SideCamera(None, h, (640, 480), "시험", True)


def test_cache_is_dropped_when_side_calibration_changes(calls):
    side = [cam(np.eye(3))]
    b = builder(side)
    run(b)
    b.cache["x"] = 1
    run(b)
    assert b.cache == {"x": 1}
    side[0] = cam(np.diag([1.0, 2.0, 1.0]))
    run(b)
    assert b.cache == {}


def test_broken_side_calibration_keeps_looking_with_the_top_camera(calls):
    def broken(side_rgb):
        raise ValueError("깨진 파일")

    run(sa.SideBuilder(lambda: (RGB, 10.0), load_camera=broken))
    side = calls["apply"][0]["side"]
    assert side.model is None and "깨진 파일" in side.note
