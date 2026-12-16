"""두 카메라 픽셀 색으로 큐브 칸 확인하기 (#16, 개인 시험). 로봇 · 카메라 없음."""

from __future__ import annotations

import math

import numpy as np

from app.core import soma
from app.vision import cube_colors as cc
from app.vision import cube_reader as cr
from app.vision.soma_pose import CameraModel

POSE = cr.CubePose(200.0, 100.0, 10.0)
K = np.array([[600.0, 0, 320], [0, 600.0, 240], [0, 0, 1]])


def look_at(eye, target) -> CameraModel:
    """eye 에서 target 을 보는 핀홀 카메라 (작업대 mm, z 위)."""
    eye, target = np.asarray(eye, float), np.asarray(target, float)
    f = target - eye
    f /= np.linalg.norm(f)
    r = np.cross(f, [0, 0, 1.0])
    if np.linalg.norm(r) < 1e-6:
        r = np.array([1.0, 0, 0])
    r /= np.linalg.norm(r)
    d = np.cross(f, r)
    R = np.stack([r, d, f])
    return CameraModel(K, R, -R @ eye)


def centre() -> np.ndarray:
    x, y = POSE.to_table(np.array(37.5), np.array(37.5))
    return np.array([float(x), float(y), 37.5])


TOP = look_at(centre() + [0, -60, 600], centre())
SIDE = look_at(centre() + [450 * math.cos(0.3), 450 * math.sin(0.3), 250], centre())


def cell_point(i, j, k, face=None):
    """칸 (i,j,k) 의 윗면(또는 +x 옆면) 가운데 작업대 점."""
    u, v, z = (i + 0.5) * 25, (j + 0.5) * 25, (k + 1) * 25
    if face == "+x":
        u, z = (i + 1) * 25, (k + 0.5) * 25
    x, y = POSE.to_table(np.array(u), np.array(v))
    return np.array([[float(x), float(y), z]])


def test_top_ray_sees_top_piece():
    sol = soma.solutions()[0]
    _, top = cr._levels(sol)
    rays = cc.CubeRays.at_points(
        TOP, POSE, np.vstack([TOP.project(cell_point(i, j, 2)) for i in range(3) for j in range(3)])
    )
    exp = rays.expected(sol)
    assert list(exp) == [top[i][j] for i in range(3) for j in range(3)]


def test_side_ray_sees_side_face():
    sol = soma.solutions()[0]
    owner = {c: p for p, cs in sol.items() for c in cs}
    pts = [(j, k) for j in range(3) for k in range(3)]
    px = np.vstack([SIDE.project(cell_point(2, j, k, "+x")) for j, k in pts])
    exp = cc.CubeRays.at_points(SIDE, POSE, px).expected(sol)
    assert list(exp) == [owner[(2, j, k)] for j, k in pts]


def test_empty_cells_expect_nothing():
    asm = {"soma_v": frozenset({(0, 0, 0), (1, 0, 0), (0, 1, 0)})}
    px = TOP.project(cell_point(2, 2, 0))
    assert cc.CubeRays.at_points(TOP, POSE, px).expected(asm)[0] == ""


def test_mismatch_prefers_truth():
    sol = soma.solutions()[0]
    rays = cc.CubeRays.grid(SIDE, POSE, (480, 640), step_px=6)
    seen = rays.expected(sol)
    assert (seen != "").sum() > 50
    bad, n = rays.mismatch(sol, seen)
    assert bad == 0 and n > 50
    a, b = sorted(sol)[:2]
    swapped = {**sol, a: sol[b], b: sol[a]}
    bad2, n2 = rays.mismatch(swapped, seen)
    assert bad2 >= 10 and n2 > 50  # 바꾼 조각 하나는 이 카메라에서 거의 가려질 수 있다


def test_color_table_learn_and_classify():
    img = np.full((60, 200, 3), 128, np.uint8)  # 회색 매트
    cols = {"soma_v": (200, 30, 30), "soma_t": (230, 200, 40), "soma_z": (30, 60, 190)}
    masks = {}
    for n, (name, rgb) in enumerate(cols.items()):
        img[10:50, 10 + n * 60 : 50 + n * 60] = rgb
        m = np.zeros(img.shape[:2], bool)
        m[10:50, 10 + n * 60 : 50 + n * 60] = True
        masks[name] = m
    table = cc.ColorTable.learn(img, masks)
    pts = np.array([[30, 30], [90, 30], [150, 30], [55, 5]], float)  # (u, v) 픽셀
    assert list(table.classify(img, pts)) == ["soma_v", "soma_t", "soma_z", ""]


def test_shaded_side_face_keeps_color():
    """옆면은 윗면보다 어둡다 — 어두운 주황이 빨강으로 읽히면 안 된다 (12/09 녹화 L 옆면)."""
    img = np.full((40, 200, 3), 128, np.uint8)
    top = {"soma_l": (235, 120, 30), "soma_v": (200, 35, 40), "soma_a": (110, 70, 40)}
    masks = {}
    for n, (name, rgb) in enumerate(top.items()):
        img[5:35, 5 + n * 60 : 45 + n * 60] = rgb
        m = np.zeros(img.shape[:2], bool)
        m[5:35, 5 + n * 60 : 45 + n * 60] = True
        masks[name] = m
    table = cc.ColorTable.learn(img, masks)
    side = img.copy()
    side[5:35, 5:45] = (165, 80, 20)  # 그늘진 주황 (밝기 약 70%)
    assert list(table.classify(side, np.array([[25.0, 20.0]]))) == ["soma_l"]


def test_visible_face_depth_and_occlusion():
    """수직으로 본 한 기둥은 위 칸이 아래 칸을 가리고, 빼면 아래 면이 보인다."""
    cam = look_at(centre() + [0, 0, 600], centre())
    rays = cc.CubeRays.at_points(cam, POSE, np.array([[320, 240], [0, 0]]))
    bottom = {"soma_l": frozenset({(1, 1, 0)})}
    both = {**bottom, "soma_t": frozenset({(1, 1, 2)})}
    names, heights = rays.visible(both)
    assert names.tolist() == ["soma_t", ""]
    np.testing.assert_allclose(heights, [75, 0])
    np.testing.assert_allclose(rays.visible(bottom)[1], [25, 0])


def test_ray_clips_corner_without_skipping_thin_face():
    """모서리 근처를 1 mm 미만 지나도 그 면이 먼저 보인다."""
    pose = cr.CubePose(0, 0, 0)
    eye = np.array([-100.0, 125.25, 12.5])
    cam = look_at(eye, eye + [1, -1, 0])
    rays = cc.CubeRays.at_points(cam, pose, np.array([[320, 240]]))
    names, heights = rays.visible({"front": {(0, 1, 0)}, "back": {(0, 0, 0)}})
    assert names.tolist() == ["front"]
    np.testing.assert_allclose(heights, [12.5])


def test_color_samples_match_lab_medians():
    """가장자리와 모르는 색을 제외하고 각 표본의 중앙값을 읽는다."""
    import cv2

    rgb = np.random.default_rng(3).integers(0, 256, (32, 32, 3), dtype=np.uint8)
    px = np.array([[5, 6], [18, 20], [0, 0], [25, 25]])
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)
    colors = np.array(
        [np.median(lab[y - 2 : y + 3, x - 2 : x + 3], axis=(0, 1)) for x, y in px[:2]]
    )
    table = cc.ColorTable(["a", "b"], colors, max_dist=0.1)
    assert table.classify(rgb, px).tolist() == ["a", "b", "", ""]
