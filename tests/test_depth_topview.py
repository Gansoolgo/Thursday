"""깊이 사진 → 작업대 높이 지도 (#16). 자세를 아는 가짜 카메라로 찍어 되돌려 본다."""

import cv2
import numpy as np
import pytest

from app.vision import cube_reader as cr
from app.vision import depth_topview as dt

W, H_IMG = 640, 480


def _look_at(center, target, f=600.0):
    """작업대 → 카메라: 카메라 z 가 target 을 보게."""
    z = np.asarray(target, float) - center
    z /= np.linalg.norm(z)
    x = np.cross(z, [0, 1.0, 0])
    if np.linalg.norm(x) < 1e-6:
        x = np.array([1.0, 0, 0])
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    R_t2c = np.stack([x, y, z])  # 행 = 카메라 축 (작업대 좌표)
    K = np.array([[f, 0, W / 2], [0, f, H_IMG / 2], [0, 0, 1.0]])
    return K, R_t2c, -R_t2c @ center


def _render(K, R, t, boxes, step=0.7):
    """매트 + 상자 윗면 점을 찍어 가까운 것만 남긴 깊이 사진 (옆면은 구멍)."""
    xs, ys = np.meshgrid(np.arange(0, 580, step), np.arange(0, 420, step))
    zs = np.zeros_like(xs)
    for x0, y0, x1, y1, hgt in boxes:
        sel = (xs >= x0) & (xs < x1) & (ys >= y0) & (ys < y1)
        zs[sel] = np.maximum(zs[sel], hgt)
    P = np.stack([xs.ravel(), ys.ravel(), zs.ravel()], 1) @ R.T + t
    p = P @ K.T
    u = np.round(p[:, 0] / p[:, 2]).astype(int)
    v = np.round(p[:, 1] / p[:, 2]).astype(int)
    ok = (u >= 0) & (u < W) & (v >= 0) & (v < H_IMG)
    depth = np.full(H_IMG * W, np.inf)
    np.minimum.at(depth, v[ok] * W + u[ok], P[ok, 2])
    depth[np.isinf(depth)] = 0
    return np.round(depth).reshape(H_IMG, W).astype(np.uint16)


def _homography(K, R, t):
    mat = np.array([[x, y, 0.0] for x in (0, 580, 290) for y in (0, 420, 210)])
    P = mat @ R.T + t
    p = P @ K.T
    px = (p[:, :2] / p[:, 2:3]).astype(np.float32)
    Hm, _ = cv2.findHomography(px, mat[:, :2].astype(np.float32))
    return Hm


@pytest.fixture(scope="module")
def scene():
    K, R, t = _look_at(np.array([300.0, 520.0, 730.0]), [290.0, 210.0, 0.0], f=585.0)
    pose = cr.CubePose(250.0, 150.0, 0.0)
    boxes = [  # 큐브 (0,0) 칸 25 mm, (1,0) 칸 50 mm, (2,2) 칸 25 mm
        (250, 150, 275, 175, 25.0),
        (275, 150, 300, 175, 50.0),
        (300, 200, 325, 225, 25.0),
    ]
    empty = _render(K, R, t, [])
    full = _render(K, R, t, boxes)
    return K, R, t, _homography(K, R, t), pose, empty, full


def test_fit_finds_focal_and_camera(scene):
    K, R, t, Hm, pose, empty, full = scene
    m = dt.CameraModel.fit(Hm, empty)
    assert m.K[0, 0] == pytest.approx(585.0, rel=0.02)
    assert np.linalg.norm(m.center - [300.0, 520.0, 730.0]) < 15
    assert m.fit_err_mm < 1.5


def test_topview_heights_and_positions(scene):
    K, R, t, Hm, pose, empty, full = scene
    m = dt.CameraModel.fit(Hm, empty)
    plane = dt.fit_mat_plane(m, empty)
    view = dt.make_topview(m, full, pose, plane=plane)
    hts, _ = cr.columns(view, pose)
    want = np.array([[25, 0, 0], [50, 0, 0], [0, 0, 25.0]])  # [x 칸, y 칸]
    assert np.nanmax(np.abs(hts - want)) < 3.0, hts.round(1)


def test_height_mapped_straight_down_would_be_off(scene):
    """H 로 바닥에 그대로 옮기면 50 mm 칸 윗면이 10 mm 넘게 어긋난다 → 3D 로 되돌려야 함."""
    K, R, t, Hm, pose, empty, full = scene
    top = np.array([[287.5, 162.5, 50.0]])
    P = top @ R.T + t
    p = P @ K.T
    px = (p[:, :2] / p[:, 2:3]).astype(np.float32)
    floor = cv2.perspectiveTransform(px[None], Hm)[0, 0]
    assert np.linalg.norm(floor - top[0, :2]) > 10


def test_median_depth_skips_missing():
    a = np.array([[100, 0]], np.uint16)
    b = np.array([[102, 0]], np.uint16)
    c = np.array([[0, 50]], np.uint16)
    m = dt.median_depth([a, b, c])
    assert m[0, 0] == 101 and m[0, 1] == 0
