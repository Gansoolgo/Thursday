"""측면 화면을 모아 손 높이 · 그대로 있는지를 묻는 묶음 (결정 20 · 22). 가짜 손 · 가짜 보정."""

from dataclasses import replace

import numpy as np
import pytest

from app.vision import side_assist as sa
from app.vision import side_hand as sh
from tests.test_hand_height import PALM, SHAPE, cams, depth_of, hand, palm_px  # noqa: F401

RGB = np.zeros((*SHAPE, 3), np.uint8)
T = 1000.0


class Cam:
    """side_assist.load_side_camera 대신. 시험이 다음에 돌려줄 보정을 정한다."""

    def __init__(self, side):
        self.side, self.calls = side, 0

    def __call__(self, *, side_rgb):
        self.calls += 1
        if isinstance(self.side, Exception):
            raise self.side
        return self.side


@pytest.fixture
def rig(cams):  # noqa: F811
    top, side = cams
    cam = Cam(side)
    return top, side.model, cam, sh.SideHandWatcher(load_camera=cam)


def seen(*masks, kind="hand_other"):
    return [{"kind": kind, "mask": m} for m in masks]


def feed(w, model, t, xy=PALM, z=80.0, depth=True):
    w.feed(RGB, t, depth_of(model, z) if depth else None, seen(hand(model, xy, z)))


def hold(w, top, t, away=0.0, xy=PALM):
    return w.hold(top, hand(top, xy), palm_px(top, xy), t, away)


def height(w, top, t, **kw):
    return w.height(top, hand(top), palm_px(top), t, **kw)


# ---------------- 높이 ----------------
def test_height_uses_the_side_frame_nearest_in_time(rig):
    top, model, _, w = rig
    for t, xy in ((T, (450.0, 300.0)), (T + 0.3, PALM), (T + 0.6, (450.0, 300.0))):
        feed(w, model, t, xy)
    got = height(w, top, T + 0.32)
    assert got.source == "side", got.why
    assert got.hi_mm >= 80
    assert height(w, top, T + 0.02).source == "none"  # 그때 측면 손은 다른 자리


def test_height_unknown_until_fed_and_when_frames_are_old(rig):
    top, model, _, w = rig
    assert "못 받음" in height(w, top, T).why
    feed(w, model, T)
    assert "시각" in height(w, top, T + 0.5).why


def test_height_falls_back_to_top_depth(rig):
    top, _, _, w = rig
    got = height(w, top, T, depth_mm=depth_of(top, 80.0))
    assert got.source == "depth"
    assert got.z_mm == pytest.approx(80, abs=2)


def test_finder_is_used_without_hands_and_failure_is_not_no_hand(cams):  # noqa: F811
    top, side = cams
    out = [seen(hand(side.model)), RuntimeError("모델 깨짐")]

    def find(rgb):
        r = out.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    w = sh.SideHandWatcher(find, load_camera=Cam(side))
    w.feed(RGB, T)
    assert height(w, top, T).source == "side"
    w.feed(RGB, T + 0.1)
    assert height(w, top, T + 0.1).source == "side"  # 실패한 화면은 안 본 것 → 앞 화면
    w.reset()
    w.find = None
    w.feed(RGB, T + 0.2)
    assert "손 찾기 실패" in height(w, top, T + 0.2).why


def test_palm_area_and_gripper_masks_are_not_hands(rig):
    top, model, _, w = rig
    w.feed(RGB, T, None, seen(hand(model), kind="gripper_on_palm"))
    assert height(w, top, T).source == "none"


# ---------------- 그대로 있나 ----------------
def test_still_true_then_false_when_the_hand_leaves(rig):
    top, model, _, w = rig
    feed(w, model, T)
    assert hold(w, top, T) is None
    feed(w, model, T + 1)
    assert w.still(T + 1.05).ok is True
    feed(w, model, T + 1.2, (PALM[0] + 70, PALM[1]))
    assert w.still(T + 1.25).ok is not True


def test_still_needs_a_held_hand_a_newer_frame_and_depth(rig):
    top, model, _, w = rig
    feed(w, model, T)
    assert w.still(T).ok is None  # 저장한 적 없음
    assert hold(w, top, T) is None
    assert "새 측면 화면이 없음" in w.still(T + 0.05).why  # 저장한 바로 그 화면으로는 안 된다
    feed(w, model, T + 0.1, depth=False)
    assert w.still(T + 0.1).ok is None
    feed(w, model, T + 0.2)
    assert w.still(T + 0.2).ok is True
    assert w.still(T + 0.7).ok is None  # 측면 화면이 낡음


def test_distance_at_hold_is_taken_off_the_limit(rig):
    """저장할 때 30mm 벗어난 손이 25mm 더 가면 합쳐서 한도(40mm)를 넘을 수 있다 → 놓지 않는다."""
    top, model, _, w = rig
    moved = (PALM[0] + 25, PALM[1])
    for away, want in ((0.0, True), (30.0, False)):
        w.reset()
        feed(w, model, T)
        assert hold(w, top, T, away) is None
        feed(w, model, T + 0.5, moved)
        got = w.still(T + 0.5)
        assert (got.ok is True) is want, got
    w.reset()
    feed(w, model, T)
    assert hold(w, top, T, 45.0) is None
    feed(w, model, T + 0.5)
    assert "이미" in w.still(T + 0.5).why


def test_failed_hold_keeps_the_last_one_and_reset_drops_it(rig):
    top, model, _, w = rig
    feed(w, model, T)
    assert hold(w, top, T) is None
    assert hold(w, top, T, xy=(450.0, 300.0)) is not None  # 측면에 짝이 없는 손
    assert hold(w, top, T, float("nan")) is not None
    feed(w, model, T + 0.3)
    assert w.still(T + 0.3).ok is True
    w.reset()
    feed(w, model, T + 0.4)
    assert w.still(T + 0.4).ok is None


def test_held_hand_expires(rig):
    top, model, _, w = rig
    feed(w, model, T)
    assert hold(w, top, T) is None
    t = T + sh.HOLD_MAX_S + 0.1
    feed(w, model, t)
    assert "초 전" in w.still(t).why


# ---------------- 측면 보정 확인 ----------------
def test_verification_survives_hidden_markers_for_a_while(rig):
    top, model, cam, w = rig
    feed(w, model, T)
    cam.side = replace(cam.side, verified=False)  # 팔 · 손이 마커를 가림
    feed(w, model, T + 2)
    assert height(w, top, T + 2).source == "side"
    t = T + sh.VERIFY_KEEP_S + 5
    feed(w, model, t)
    assert "확인 못 함" in height(w, top, t).why


def test_never_verified_is_unknown(rig):
    top, model, cam, w = rig
    cam.side = replace(cam.side, verified=False)
    feed(w, model, T)
    assert "확인 못 함" in height(w, top, T).why


def test_moved_camera_or_new_calibration_drops_everything(rig):
    top, model, cam, w = rig
    good = cam.side
    bad = sa.SideCamera(None, None, None, "측면을 다시 맞춰야 함")
    # 어긋남 · 다른 보정값 (마커로 확인 안 됨) · 파일을 못 읽음
    for other in (bad, replace(good, H=good.H * 1.01, verified=False), OSError("없음")):
        w.reset()
        cam.side = good
        feed(w, model, T)
        assert hold(w, top, T) is None
        cam.side = other
        feed(w, model, T + 1.5)
        assert height(w, top, T + 1.5).source == "none"
        assert w.still(T + 1.5).ok is None
        cam.side = replace(good, verified=False)  # 앞의 확인을 되살리지 않는다
        feed(w, model, T + 3)
        assert height(w, top, T + 3).source == "none"


def test_calibration_is_not_read_every_frame(rig):
    _, model, cam, w = rig
    for i in range(5):
        feed(w, model, T + i * 0.1)
    assert cam.calls == 1


def test_reset_during_feed_drops_that_frame(cams):  # noqa: F811
    top, side = cams

    def find(rgb):
        w.reset()
        return seen(hand(side.model))

    w = sh.SideHandWatcher(find, load_camera=Cam(side))
    w.feed(RGB, T)
    assert height(w, top, T).source == "none"


def test_old_frames_are_dropped(rig):
    _, model, _, w = rig
    for i in range(40):
        feed(w, model, T + i * 0.1, depth=False)
    assert len(w._frames) <= sh.KEEP_S / 0.1 + 2
    feed(w, model, T)  # 거꾸로 온 화면은 무시
    assert w._frames[-1].t > T
