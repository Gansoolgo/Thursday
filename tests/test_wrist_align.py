"""손목 맞추기 (app/vision/wrist_align.py): 비스듬한 가짜 카메라로 확인 (카메라 · 로봇 없음)."""

import math

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")

from app.skills.grasp import SHAPES  # noqa: E402
from app.vision import wrist_align as wa  # noqa: E402

# 집게 기준 평면 mm → 사진 픽셀. 비스듬히 앞을 보는 카메라 (먼 쪽이 작게 보임)
G = np.array([[3.0, 0.4, 320.0], [0.1, 2.5, 300.0], [0.0, 0.002, 1.0]])
SHAPE = (480, 640)
L_CELLS = SHAPES["soma_l"]  # 바닥에 놓인 L: (0,0,0) (1,0,0) (2,0,0) (0,1,0)
TARGET = (1, 0, 0)  # 가운데 칸을 집는다


def to_px(G_, pts_mm):
    p = np.c_[np.asarray(pts_mm, float), np.ones(len(pts_mm))] @ G_.T
    return p[:, :2] / p[:, 2:]


def fake_mask(G_, cells, target, yaw_deg, dx, dy, dyaw):
    """기대 모양을 (dx, dy, dyaw) 만큼 어긋나게 놓고 사진에 찍은 마스크."""
    m = np.zeros(SHAPE, np.uint8)
    for sq in wa._move(wa.expected_squares(cells, target, yaw_deg), dx, dy, dyaw):
        cv2.fillPoly(m, [np.round(to_px(G_, sq) * 16).astype(np.int32)], 1, shift=4)
    return m.astype(bool)


def calib_for(G_):
    grid = [(x, y) for x in (-40, 0, 40) for y in (-40, 0, 40)]
    return wa.fit_calib(to_px(G_, grid), grid)


def test_fit_calib_predicts_other_points():
    calib = calib_for(G)
    test = np.array([[13.0, -27.0], [-35.0, 22.0], [31.0, 31.0]])
    got = wa.px_to_mm(calib.H, to_px(G, test))
    assert np.abs(got - test).max() < 0.5


def test_fit_calib_needs_four_points():
    with pytest.raises(ValueError):
        wa.fit_calib([(0, 0), (1, 0), (0, 1)], [(0, 0), (1, 0), (0, 1)])


@pytest.mark.parametrize(
    "dx,dy,dyaw", [(3.2, -6.1, 4.5), (0.0, 0.0, 0.0), (-8.0, 5.0, -7.0), (6.0, 9.0, 12.0)]
)
def test_measure_offset_recovers_shift(dx, dy, dyaw):
    calib = calib_for(G)
    mask = fake_mask(G, L_CELLS, TARGET, 0.0, dx, dy, dyaw)
    off = wa.measure_offset(mask, calib, L_CELLS, TARGET, 0.0)
    assert off.status == "OK"
    assert abs(off.dx_mm - dx) <= 0.5 and abs(off.dy_mm - dy) <= 0.5
    assert abs(off.dyaw_deg - dyaw) <= 2.0


def test_camera_turned_90_degrees():
    """카메라가 집게에 대해 90° 돌아가 붙어도 (사진이 돌아가도) 집게 기준 값은 같다."""
    turn = np.array([[0.0, -1.0, 640.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])  # 픽셀 90° 돌림
    G90 = turn @ np.array([[2.0, 0.3, 240.0], [0.1, 1.8, 320.0], [0.0, 0.002, 1.0]])
    calib = calib_for(G90)
    mask = fake_mask(G90, L_CELLS, TARGET, 30.0, 4.0, -3.0, 5.0)
    off = wa.measure_offset(mask, calib, L_CELLS, TARGET, 30.0)
    assert off.status == "OK"
    assert abs(off.dx_mm - 4.0) <= 0.5 and abs(off.dy_mm + 3.0) <= 0.5
    assert abs(off.dyaw_deg - 5.0) <= 2.0


def test_too_far_and_not_found():
    calib = calib_for(G)
    far = wa.measure_offset(fake_mask(G, L_CELLS, TARGET, 0, 12, 12, 0), calib, L_CELLS, TARGET, 0)
    assert far.status == "TOO_FAR" and math.hypot(far.dx_mm, far.dy_mm) > 15
    empty = np.zeros(SHAPE, bool)
    assert wa.measure_offset(empty, calib, L_CELLS, TARGET, 0).status == "NOT_FOUND"
    assert wa.measure_offset(None, calib, L_CELLS, TARGET, 0).status == "NOT_FOUND"


def test_only_top_layer_is_expected():
    """세운 자세에서는 가장 높은 층 칸만 기대 모양에 들어간다."""
    cells = ((0, 0, 0), (1, 0, 0), (0, 0, 1))
    sq = wa.expected_squares(cells, (0, 0, 1), 0.0)
    assert len(sq) == 1
    assert np.allclose(sq[0].mean(axis=0), 0.0)  # 집을 칸 가운데 = 원점


def test_is_held():
    calib = wa.WristCalib(H=np.eye(3), held_box_px=(100, 100, 200, 200))
    m = np.zeros(SHAPE, bool)
    assert not wa.is_held(m, calib)
    m[110:190, 110:190] = True
    assert wa.is_held(m, calib)
    assert not wa.is_held(m, wa.WristCalib(H=np.eye(3)))  # 네모를 안 정했으면 모른다 → False


def test_to_table_rotates_by_gripper_yaw():
    off = wa.WristOffset("OK", dx_mm=10.0, dy_mm=0.0)
    x, y = wa.to_table(off, 90.0)
    assert abs(x) < 1e-9 and abs(y - 10.0) < 1e-9
