"""소마 조각 자세 알아내기 (app/vision/soma_pose.py): 가짜 마스크 · 가짜 깊이로 확인 (카메라 ·
로봇 없음)."""

import math

import numpy as np
import pytest

from app.skills.grasp import SHAPES
from app.vision import soma_pose as sp

CUBE = 25.0


def footprint_polygon(cells, yaw_deg, center, cube=CUBE):
    """칸들을 위에서 본 그림자(정사각형 합)를 yaw 만큼 돌려 center 에 놓은 다각형 하나 (가짜
    마스크)."""
    import cv2

    res = 0.25
    size = 800
    img = np.zeros((size, size), np.uint8)
    cols = {(c[0], c[1]) for c in cells}
    cx = np.mean([c[0] + 0.5 for c in cells]) * cube
    cy = np.mean([c[1] + 0.5 for c in cells]) * cube
    a = math.radians(yaw_deg)
    rot = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    for x, y in cols:
        sq = np.array([[x, y], [x + 1, y], [x + 1, y + 1], [x, y + 1]], float) * cube
        p = (sq - [cx, cy]) @ rot.T / res + size / 2
        cv2.fillPoly(img, [np.round(p).astype(np.int32)], 255)
    cs, _ = cv2.findContours(img, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    pts = max(cs, key=cv2.contourArea).reshape(-1, 2).astype(float)
    return (pts - size / 2) * res + np.asarray(center, float)


def same_footprint(fit, cells, yaw, center):
    """맞춘 결과로 다시 그린 그림자가 정답 그림자와 거의 같은지 (대칭인 조각은 각도가 여럿이라)."""
    truth = footprint_polygon(cells, yaw, center)
    got = sp.posture_polygon(fit.cells, fit.yaw_deg, fit.pose_mm[:2], CUBE)
    return sp.polygon_iou(truth, got) > 0.9


# ---- ① 놓일 수 있는 자세 ----
def test_flat_pieces_have_flat_posture():
    for name in ("soma_v", "soma_l", "soma_t", "soma_z"):
        ps = sp.resting_postures(SHAPES[name])
        assert any(p.layers == 1 for p in ps), name
        for p in ps:
            assert min(c[2] for c in p.cells) == 0


def test_l_can_stand_up():
    layers = {p.layers for p in sp.resting_postures(SHAPES["soma_l"])}
    assert layers == {1, 2, 3}


# ---- ② 회전 각도 · 위치 ----
@pytest.mark.parametrize(
    "name", ["soma_v", "soma_l", "soma_t", "soma_z", "soma_p", "soma_a", "soma_b"]
)
@pytest.mark.parametrize("yaw", [0.0, 30.0, -75.0, 140.0])
def test_fit_finds_yaw_and_center(name, yaw):
    flat = sp.resting_postures(SHAPES[name])[0]
    poly = footprint_polygon(flat.cells, yaw, (200.0, 150.0))
    fit = sp.fit_piece(poly, name, CUBE)[0]
    assert fit.iou > 0.9
    assert math.dist(fit.pose_mm[:2], (200.0, 150.0)) < 3.0
    assert same_footprint(fit, flat.cells, yaw, (200.0, 150.0))


def test_l_yaw_exact_when_no_symmetry():
    flat = next(p for p in sp.resting_postures(SHAPES["soma_l"]) if p.layers == 1)
    poly = footprint_polygon(flat.cells, 30.0, (0.0, 0.0))
    fits = sp.fit_piece(poly, "soma_l", CUBE)
    best = next(f for f in fits if f.layers == 1)
    # 위에서 본 L 은 뒤집은 L(J)과 그림자가 다르지만, 뒤집어 놓은 자세도 후보에 있다 → 각도는 그
    # 자세 기준
    assert same_footprint(best, flat.cells, 30.0, (0.0, 0.0))


def test_standing_l_reports_height():
    stand = next(p for p in sp.resting_postures(SHAPES["soma_l"]) if p.layers == 3)
    poly = footprint_polygon(stand.cells, 10.0, (50.0, 50.0))
    fit = sp.fit_piece(poly, "soma_l", CUBE)[0]
    assert fit.layers == 3
    assert fit.pose_mm[2] == pytest.approx(3 * CUBE / 2)


# ---- ②-2 사진 안에서 3D 조각 실루엣 맞추기 (옆면 · 높이까지) ----
def fake_camera():
    """매트 위 600mm 쯤에서 비스듬히 내려다보는 카메라 (카메라 보정 좌표: x, y=사용자 쪽, z=위)."""
    f, cx, cy = 500.0, 320.0, 240.0
    K = np.array([[f, 0, cx], [0, f, cy], [0, 0, 1.0]])
    C = np.array([250.0, -150.0, 550.0])  # 카메라 위치
    look = np.array([250.0, 200.0, 0.0]) - C
    zc = look / np.linalg.norm(look)
    xc = np.cross(zc, [0.0, 0.0, 1.0])
    xc /= np.linalg.norm(xc)
    yc = np.cross(zc, xc)
    R = np.vstack([xc, yc, zc])
    t = -R @ C
    return sp.CameraModel(K, R, t)


def test_camera_from_homography_recovers_camera():
    cam = fake_camera()
    G = cam.K @ np.c_[cam.R[:, 0], cam.R[:, 1], cam.t]  # 매트(z=0) mm → 픽셀
    H = np.linalg.inv(G)
    got = sp.CameraModel.from_homography(H, (640, 480))
    assert got.K[0, 0] == pytest.approx(500.0, rel=0.02)
    assert np.allclose(got.center(), cam.center(), atol=5.0)


@pytest.mark.parametrize(
    ("name", "layers", "yaw", "xy"),
    [
        ("soma_l", 1, 35.0, (150.0, 250.0)),
        ("soma_l", 3, -20.0, (300.0, 150.0)),
        ("soma_a", 2, 70.0, (220.0, 300.0)),
        ("soma_t", 2, 10.0, (120.0, 120.0)),
    ],
)
def test_fit_in_image(name, layers, yaw, xy):
    cam, frame = fake_camera(), sp.CameraToMat((0.0, 400.0))
    post = next(p for p in sp.resting_postures(SHAPES[name]) if p.layers == layers)
    mask = sp.render_mask(cam, frame, post.cells, yaw, xy, CUBE, (480, 640))
    fit = sp.fit_piece_image(mask, name, cam, frame, CUBE)[0]
    assert fit.iou > 0.9
    assert fit.layers == layers
    assert math.dist(fit.pose_mm[:2], xy) < 4.0
    again = sp.render_mask(cam, frame, fit.cells, fit.yaw_deg, fit.pose_mm[:2], CUBE, (480, 640))
    assert (again & mask).sum() / (again | mask).sum() > 0.9


# ---- ②-3 카메라 두 대 함께: 한 대만으로 헷갈리는 자세를 다른 카메라가 가려 줌 ----
def look_camera(C, target, f=500.0):
    K = np.array([[f, 0, 320.0], [0, f, 240.0], [0, 0, 1.0]])
    C = np.asarray(C, float)
    zc = np.asarray(target, float) - C
    zc /= np.linalg.norm(zc)
    xc = np.cross(zc, [0.0, 0.0, 1.0])
    xc /= np.linalg.norm(xc)
    R = np.vstack([xc, np.cross(zc, xc), zc])
    return sp.CameraModel(K, R, -R @ C)


@pytest.mark.parametrize(("posture", "yaw"), [(0, 30.0), (1, 90.0), (2, 0.0)])
def test_two_cameras_fix_side_confusion(posture, yaw):
    """측면 마스크를 4px 부풀리면 (실제 라벨 오차 정도) 측면만으로는 Z 자세를 틀린다 →
    위 카메라와 함께 맞추면 맞는다 (실험: 90개 중 측면만 50개 틀림, 함께 0개)."""
    import cv2

    top = look_camera([250, -100, 700], [250, 200, 0])
    side = look_camera([-350, 220, 480], [250, 200, 0])
    frame = sp.CameraToMat((0.0, 0.0))
    p = sp.resting_postures(SHAPES["soma_z"])[posture]
    xy = (250.0, -200.0)
    mt = sp.render_mask(top, frame, p.cells, yaw, xy, CUBE, (480, 640))
    ms = sp.render_mask(side, frame, p.cells, yaw, xy, CUBE, (480, 640))
    ms = cv2.dilate(ms.astype(np.uint8), np.ones((9, 9), np.uint8)).astype(bool)
    alone = sp.fit_piece_image(ms, "soma_z", side, frame, CUBE)[0]
    both = sp.fit_piece_views([(mt, top), (ms, side)], "soma_z", frame, CUBE)[0]
    assert alone.posture != posture  # 측면만: 틀림 (이 테스트가 보여 주려는 문제)
    assert both.posture == posture
    assert len(both.view_ious) == 2
    assert math.dist(both.pose_mm[:2], xy) < 5.0
    # 한계: 부푼 측면 마스크가 각도를 끌고 간다 (세운 Z 에서 10° 까지 봄) → 자세 · 위치만 보장
    d = abs((both.yaw_deg - yaw + 90) % 180 - 90)
    assert d < 12.0


# ---- ③ 높이: 깊이로 같은 그림자의 자세 고르기 ----
def test_depth_height():
    empty = np.full((100, 100), 700, np.uint16)
    depth = empty.copy()
    depth[40:60, 40:60] = 650
    mask = np.zeros((100, 100), bool)
    mask[38:62, 38:62] = True
    assert sp.depth_height_mm(depth, empty, mask) == pytest.approx(50.0, abs=1.0)


def test_depth_height_none_without_depth():
    z = np.zeros((10, 10), np.uint16)
    assert sp.depth_height_mm(z, z, np.ones((10, 10), bool)) is None


def test_choose_by_height_breaks_tie():
    fits = [
        sp.PieceFit("soma_l", 0, ((0, 0, 0),), 0.0, (0.0, 0.0, 12.5), 1, 0.95, 1.0),
        sp.PieceFit("soma_l", 1, ((0, 0, 0),), 0.0, (0.0, 0.0, 25.0), 2, 0.94, 1.0),
    ]
    assert sp.choose_by_height(fits, 48.0).layers == 2
    assert sp.choose_by_height(fits, None).layers == 1


# ---- ④ 좌표계: 카메라 보정 좌표 → 매트 눈금 좌표 ----
def test_camera_to_mat_flips_y():
    f = sp.CameraToMat(origin_mat_mm=(30.0, 420.0))
    assert f.point((100.0, 50.0)) == pytest.approx((130.0, 370.0))
    pts = f.points(np.array([[0.0, 0.0], [10.0, 10.0]]))
    assert pts.tolist() == [[30.0, 420.0], [40.0, 410.0]]


def test_pixels_to_mat_uses_homography():
    H = np.diag([2.0, 2.0, 1.0])  # 픽셀 1 = 2mm
    f = sp.CameraToMat(origin_mat_mm=(0.0, 0.0))
    out = sp.pixels_to_mat(np.array([[10.0, 5.0]]), H, f)
    assert out.tolist() == [[20.0, -10.0]]


# ---- ⑤ 로봇팔: 잡는 곳 → 관절값 (mat_to_joints 는 가짜로 바꿔 계산 경로만 확인) ----
def test_grasp_joints_calls_ik(monkeypatch):
    calls = []

    def fake(arm, x, y, z, yaw, **kw):
        calls.append((arm, x, y, z, yaw))
        return "q"

    monkeypatch.setattr(sp, "mat_to_joints", fake)
    flat = sp.resting_postures(SHAPES["soma_l"])[0]
    poly = footprint_polygon(flat.cells, 0.0, (150.0, 300.0))
    fit = sp.fit_piece(poly, "soma_l", CUBE)[0]
    out = sp.grasp_joints(fit, "follower_1", cube_mm=CUBE, max_open_mm=60.0)
    assert out and out[0][1] == "q"
    assert calls[0][0] == "follower_1"
    assert calls[0][3] == pytest.approx(CUBE / 2)
