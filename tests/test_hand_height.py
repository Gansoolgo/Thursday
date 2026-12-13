"""손 높이 재기 · 측면으로 손 확인 (결정 20 · 22). 저장소의 카메라 보정값으로 만든 가짜 손."""

import numpy as np
import pytest

from app.vision import hand_height as hh
from app.vision import side_assist as sa
from app.vision import soma_pose as sp
from app.vision import world_state as vw

SHAPE = (480, 640)
PALM = (150.0, 170.0)


@pytest.fixture(scope="module")
def cams():
    import yaml

    cfg = yaml.safe_load((vw.ROOT / "config" / "camera_calibration.yaml").read_text("utf-8"))
    top = sp.CameraModel.from_homography(np.asarray(cfg["cameras"]["front"]["H"]), (640, 480))
    H = np.asarray(cfg["cameras"]["side"]["H"])
    model = sp.CameraModel.from_homography(H, (640, 480))
    return top, sa.SideCamera(model, H, (640, 480), "시험", True)


def hand(cam, xy=PALM, z=80.0, thick=25.0, size=(90.0, 170.0)):
    """손 모양 상자 (폭 x 길이 x 두께, 윗면 높이 z)를 그 카메라로 본 윤곽."""
    import cv2

    w, d = size[0] / 2, size[1] / 2
    pts = [
        (xy[0] + a * w, xy[1] + b * d, h) for a in (-1, 1) for b in (-1, 1) for h in (z - thick, z)
    ]
    hull = cv2.convexHull(cam.project(pts).astype(np.float32)).astype(np.int32)
    out = np.zeros(SHAPE, np.uint8)
    cv2.fillConvexPoly(out, hull, 1)
    return out.astype(bool)


def depth_of(cam, z):
    """높이 z 평면만 보이는 깊이 사진."""
    v, u = np.mgrid[0 : SHAPE[0], 0 : SHAPE[1]]
    px = np.column_stack([u.ravel(), v.ravel(), np.ones(u.size)])
    up = (px @ np.linalg.inv(cam.K).T @ cam.R)[:, 2]
    return ((z - cam.center()[2]) / up).reshape(SHAPE)


def palm_px(cam, xy=PALM, z=80.0):
    return tuple(cam.project([(*xy, z)])[0])


# ---------------- 측면으로 높이 ----------------
@pytest.mark.parametrize("xy", [PALM, (450.0, 170.0), (300.0, 150.0)])
@pytest.mark.parametrize("z", [60.0, 80.0, 110.0])
def test_side_height_is_near_truth_and_hi_is_not_below(cams, xy, z):
    top, side = cams
    got = hh.side_height(top, hand(top, xy, z), side, [hand(side.model, xy, z)], 0.0)
    assert got.source == "side", got.why
    assert abs(got.z_mm - z) <= 25  # 두께 25mm 의 어디쯤
    assert got.hi_mm >= z  # 놓는 높이의 기준이라 손 윗면보다 낮으면 안 된다 (Codex F3)


def test_hi_covers_thick_and_turned_hands(cams):
    """두꺼운 손 · 작업대 가장자리에서도 hi_mm 가 윗면보다 낮지 않다 (모름은 괜찮다)."""
    top, side = cams
    known = 0
    for xy in [(60.0, 130.0), PALM, (450.0, 210.0), (540.0, 170.0)]:
        for z in (60.0, 90.0, 130.0, 160.0):
            for thick in (20.0, 35.0, 45.0):
                m, s = hand(top, xy, z, thick), hand(side.model, xy, z, thick)
                got = hh.side_height(top, m, side, [s], 0.0)
                if got.z_mm is not None:
                    known += 1
                    assert got.hi_mm >= z, (xy, z, thick, got)
    assert known >= 24


def test_picks_the_right_hand_of_two(cams):
    top, side = cams
    masks = [hand(side.model, (300.0, 330.0), 80), hand(side.model)]
    got = hh.side_height(top, hand(top), side, masks, 0.0)
    assert got.z_mm == hh.side_height(top, hand(top), side, masks[1:], 0.0).z_mm


def test_side_unknown_cases(cams):
    top, side = cams
    m, s = hand(top), hand(side.model)

    def why(side=side, masks=(s,), gap=0.0, mask=m):
        got = hh.side_height(top, mask, side, list(masks), gap)
        assert got.z_mm is None and got.hi_mm is None and got.source == "none"
        return got.why

    assert "맞는 손이 없음" in why(masks=[hand(side.model, (300.0, 380.0))])
    assert "안 갈림" in why(masks=[s, s.copy()])
    assert "없음" in why(masks=[])
    assert "없음" in why(mask=np.zeros(SHAPE, bool))
    assert "시각" in why(gap=1.0)
    assert "시각" in why(gap=float("nan"))
    assert "확인 못 함" in why(side=sa.SideCamera(side.model, side.H, side.image_size, "", False))
    assert why(side=sa.SideCamera(None, None, None, "보정 없음")) == "보정 없음"


def test_hand_above_range_is_unknown(cams):
    top, side = cams
    got = hh.side_height(top, hand(top, z=230), side, [hand(side.model, z=230)], 0.0)
    assert got.z_mm is None


# ---------------- 위 카메라 깊이 ----------------
@pytest.mark.parametrize("with_empty", [False, True])
def test_depth_height(cams, with_empty):
    top, _ = cams
    empty = depth_of(top, 0.0) if with_empty else None
    got = hh.depth_height(top, hand(top), palm_px(top), depth_of(top, 80.0), empty)
    assert got.source == "depth" and got.z_mm == pytest.approx(80, abs=1)


def test_depth_unknown_cases(cams):
    top, _ = cams
    m, px = hand(top), palm_px(top)
    assert hh.depth_height(top, m, px, None).z_mm is None
    assert hh.depth_height(top, m, px, np.zeros(SHAPE)).z_mm is None
    assert hh.depth_height(top, m, px, np.ones((240, 320))).z_mm is None
    assert hh.depth_height(top, m, px, depth_of(top, 300.0)).z_mm is None


def test_order_side_then_depth_then_unknown(cams):
    top, side = cams
    off = sa.SideCamera(None, None, None, "측면 꺼짐")
    m, s, px, d = hand(top), [hand(side.model)], palm_px(top), depth_of(top, 80.0)
    assert hh.hand_height(top, m, px, side, s, 0.0, d).source == "side"
    assert hh.hand_height(top, m, px, off, s, 0.0, d).source == "depth"
    got = hh.hand_height(top, m, px, off, s, 0.0)
    assert got.source == "none" and "측면 꺼짐" in got.why and "깊이" in got.why


# ---------------- 위에서 가려졌을 때 ----------------
def side_depth(cam, xy=PALM, z=80.0):
    """손이 있는 곳만 손바닥 거리인 측면 깊이 사진 (mm, 0 = 없음)."""
    far = (cam.R @ np.array([*xy, z]) + cam.t)[2]
    return np.where(hand(cam, xy, z), far, 0.0)


def still(side, xy=PALM, z=80.0, gap=0.0, depth=True, now=None, now_depth=None):
    cam = side.model
    before = side_depth(cam) if depth else None
    if now_depth is None and depth:
        now_depth = side_depth(cam, xy, z)
    now = [hand(cam, xy, z)] if now is None else now
    return hh.side_still(side, hand(cam), now, (*PALM, 80.0), gap, before, now_depth)


def test_still_hand_is_ok(cams):
    side = cams[1]
    assert still(side).ok is True
    assert still(side, (PALM[0], PALM[1] + 10)).ok is True


@pytest.mark.parametrize("move", [(0, 60), (0, -60), (70, 0), (-70, 0)])
@pytest.mark.parametrize("depth", [True, False])
def test_moved_hand_is_not_ok(cams, move, depth):
    xy = (PALM[0] + move[0], PALM[1] + move[1])
    assert still(cams[1], xy, depth=depth).ok is False


@pytest.mark.parametrize("dx", [50.0, 60.0, 80.0, -60.0])
def test_move_along_side_view_is_seen_by_depth(cams, dx):
    """측면 카메라 쪽으로 가면서 올라가면 윤곽은 거의 그대로다 → 깊이로 잡는다 (Codex F1)."""
    side = cams[1]
    c = side.model.center()
    k = dx / (c[0] - PALM[0])
    xy, z = (PALM[0] + dx, PALM[1] + (c[1] - PALM[1]) * k), 80.0 + (c[2] - 80.0) * k
    assert still(side, xy, z).ok is False
    assert still(side, xy, z, depth=False).ok is not True


def test_without_side_depth_never_says_still(cams):
    side = cams[1]
    got = still(side, depth=False)
    assert got.ok is None and "깊이" in got.why
    assert still(side, now_depth=np.zeros(SHAPE)).ok is None
    assert still(side, now_depth=np.ones((240, 320))).ok is None


@pytest.mark.parametrize("move", [(0, 60), (60, 0), (-60, 0), (50, 30)])
def test_other_hand_at_old_place_is_not_the_receiver(cams, move):
    """받던 손은 약 60mm 갔는데 다른 손이 옛 자리에 있음 → 그대로라고 하지 않는다 (Codex F2)."""
    side = cams[1]
    moved = hand(side.model, (PALM[0] + move[0], PALM[1] + move[1]))
    other = hand(side.model)
    for now in ([moved, other], [other, moved]):
        assert still(side, now=now).ok is None


def test_still_unknown_cases(cams):
    side = cams[1]
    assert still(side, now=[]).ok is None
    assert still(side, (450.0, 330.0)).ok is None  # 멀리 간 손
    assert still(side, gap=1.0).ok is None
    cut = hand(side.model)
    cut[:, : int(side.model.project([(*PALM, 80.0)])[0][0]) + 20] = False  # 집게에 반 넘게 가림
    assert still(side, now=[cut]).ok is not True
