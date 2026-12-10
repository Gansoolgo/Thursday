"""위 카메라 사진(RGB)의 조각 모서리로 큐브 각도 찾기 (#16, 개인 시험). 로봇 · 카메라 없음.

왜: 깊이만으로는 조각이 한두 개일 때 각도가 틀렸다 (12/08 녹화 P 하나 −17°, 실제 약 0°).
사진 모서리는 선명하고, 조각 윗면 모서리 방향은 높이를 몰라도 바닥에 옮겨 그대로다.
"""

from __future__ import annotations

import itertools

import cv2
import numpy as np
import pytest

from app.vision import cube_colors as cc
from app.vision import cube_reader as cr
from app.vision.soma_pose import CameraModel

K = np.array([[600.0, 0, 320], [0, 600.0, 240], [0, 0, 1]])
CENTER = np.array([230.0, 130.0])
COLORS = {"soma_p": (120, 50, 150), "soma_v": (200, 30, 30), "soma_l": (240, 120, 20)}


def look_at(eye, target) -> CameraModel:
    eye, target = np.asarray(eye, float), np.asarray(target, float)
    f = target - eye
    f /= np.linalg.norm(f)
    r = np.cross(f, [0, 0, 1.0])
    r /= np.linalg.norm(r)
    d = np.cross(f, r)
    R = np.stack([r, d, f])
    return CameraModel(K, R, -R @ eye)


# 실물 위 카메라처럼 조금 비스듬히 위에서
CAM = look_at([CENTER[0] + 40, CENTER[1] - 220, 520], [CENTER[0], CENTER[1], 20])


def render(asm: dict, pose: cr.CubePose, mat_lines: bool = True) -> np.ndarray:
    """조각 사진 그리기: 회색 매트(+ 0° 무늬 선) 위에 칸마다 면을 먼 것부터 칠함 (옆면은 어둡게)."""
    img = np.full((480, 640, 3), 150, np.uint8)
    if mat_lines:  # 매트에 인쇄된 선 (작업대 x · y 축, 10 mm 간격) — 각도를 0° 로 끌면 안 됨
        for k in range(0, 500, 10):
            for a, b in (([k, -50, 0], [k, 450, 0]), ([-50, k, 0], [600, k, 0])):
                uv = CAM.project(np.array([a, b], float)).astype(int)
                cv2.line(img, tuple(uv[0]), tuple(uv[1]), (175, 175, 175), 1)
    faces = []
    cam_c = CAM.center()
    for p, cs in asm.items():
        for x, y, z in cs:
            for axis, side in itertools.product(range(3), (0, 1)):
                q = []
                for s, t in ((0, 0), (1, 0), (1, 1), (0, 1)):
                    c = [x, y, z]
                    o = [a for a in range(3) if a != axis]
                    c = [float(v) for v in c]
                    c[axis] += side
                    c[o[0]] += s
                    c[o[1]] += t
                    tx, ty = pose.to_table(np.array(c[0] * 25.0), np.array(c[1] * 25.0))
                    q.append([float(tx), float(ty), c[2] * 25.0])
                q = np.array(q)
                shade = 1.0 if axis == 2 else 0.7
                faces.append((np.linalg.norm(q.mean(0) - cam_c), q, p, shade))
    for _, q, p, shade in sorted(faces, key=lambda f: -f[0]):
        col = tuple(int(c * shade) for c in COLORS[p][::-1])[::-1]
        cv2.fillConvexPoly(img, CAM.project(q).astype(np.int32), col, lineType=cv2.LINE_AA)
    return img


def table_points(asm: dict, pose: cr.CubePose) -> np.ndarray:
    """조각 윗면 점들 (작업대 mm) — 깊이로 찾은 덩어리 대신."""
    pts = []
    for cs in asm.values():
        for x, y, z in cs:
            for du, dv in itertools.product(np.linspace(2, 23, 6), repeat=2):
                tx, ty = pose.to_table(np.array(x * 25 + du), np.array(y * 25 + dv))
                pts.append([float(tx), float(ty), (z + 1) * 25.0])
    return np.array(pts)


P = {"soma_p": frozenset({(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)})}
V = {"soma_v": frozenset({(0, 0, 0), (1, 0, 0), (0, 1, 0)})}


@pytest.mark.parametrize("asm", [P, V], ids=["P", "V"])
@pytest.mark.parametrize("yaw", [0.0, 7.0, -12.0, 21.0, 38.0])
def test_image_yaw_single_piece(asm, yaw):
    pose = cr.CubePose(CENTER[0] - 20, CENTER[1] - 20, yaw)
    img = render(asm, pose)
    got = cc.image_yaw(img, CAM, table_points(asm, pose))
    assert got is not None
    assert abs(cr._norm_yaw(got - yaw)) < 2.0, f"{yaw}° 인데 {got:.1f}°"


def test_image_yaw_none_without_piece():
    img = render({}, cr.CubePose(*CENTER, 0.0))
    pts = np.array([[CENTER[0], CENTER[1], 25.0]])
    assert cc.image_yaw(img, CAM, pts) is None


def test_find_cube_uses_image_yaw():
    """깊이 덩어리가 둥글어도 사진 각도를 주면 그 각도로 칸을 맞춘다."""
    yaw = 13.0
    pose = cr.CubePose(CENTER[0] - 20, CENTER[1] - 20, yaw)
    n = 80
    x0, y0 = pose.x - 40, pose.y - 40
    xs = x0 + (np.arange(n) + 0.5) * 2.0
    X, Y = np.meshgrid(xs, y0 + (np.arange(n) + 0.5) * 2.0)
    u, v = pose.to_cube(X, Y)
    h = np.where((u >= 0) & (u < 50) & (v >= 0) & (v < 25), 25.0, 0.0)
    h = np.where((u >= 0) & (u < 25) & (v >= 25) & (v < 50), 25.0, h)
    h = cv2.GaussianBlur(h, (0, 0), 7 / 2.0)  # 실물처럼 흐림
    view = cr.TopView(h, np.full(h.shape, "", dtype=object), x0, y0, 2.0)
    found = cr.find_cube(view, yaw_fn=lambda pts: yaw)
    assert found is not None and abs(found.yaw_deg - yaw) < 1.5
    assert cr.reindex(V, pose, found) == V
