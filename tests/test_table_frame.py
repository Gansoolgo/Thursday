"""작업대 좌표 12/03 기준 옮기기 (spikes/table_frame_1203.py) — 180° 회전이 맞게 걸리는지."""

import json
import sys
from pathlib import Path

import numpy as np

from app.vision import robot_calib as rc

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "spikes"))
import table_frame_1203 as tf  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_robot_calib import TRUE, make_points, toy_fk  # noqa: E402


def test_rotate_xy_is_180_degrees():
    assert tf.rotate_xy(0, 0) == (580, 420)  # 옛 원점(0번 쪽) → 새 좌표의 0번 쪽 끝
    assert tf.rotate_xy(580, 420) == (0, 0)  # 옛 2번 쪽 모서리 → 새 원점
    assert np.allclose(tf.rotate_xy(*tf.rotate_xy(123.4, 56.7)), (123.4, 56.7))


def test_marker_centers_follow_new_numbering():
    old = {0: [25.0, 25.0], 1: [555.0, 25.0], 2: [555.0, 395.0], 3: [25.0, 395.0]}
    new = tf.rotate_camera_cfg({"markers": {"centers_mm": old}, "cameras": {}})
    assert new["markers"]["centers_mm"] == {
        0: [555.0, 395.0],
        1: [25.0, 395.0],
        2: [25.0, 25.0],  # 2번 = 원점 쪽
        3: [555.0, 25.0],
    }


def test_rotated_h_maps_pixels_to_rotated_points():
    h_old = np.array([[1.6, 0.38, -343.0], [0.18, -1.56, 548.0], [-5e-6, 8e-4, 1.0]])
    h_new = np.array(tf.rotate_h(h_old))
    for u, v in ((100, 50), (320, 240), (600, 400)):
        a = h_old @ (u, v, 1.0)
        b = h_new @ (u, v, 1.0)
        xo, yo = a[:2] / a[2]
        xn, yn = b[:2] / b[2]
        assert np.allclose((xn, yn), tf.rotate_xy(xo, yo), atol=1e-6)
    assert h_new[2][2] == 1.0


def test_rotated_arm_maps_same_tcp_to_rotated_point():
    new = rc.ArmCalibration.from_dict(TRUE.arm_id, tf.rotate_arm(TRUE.to_dict()))
    for q in ((0, 10, 20, 40, 0), (-30, 0, 30, 50, 0), (25, 20, -10, 60, 0)):
        a, b = TRUE.tcp_table(q, toy_fk), new.tcp_table(q, toy_fk)
        assert np.allclose(b[:2], tf.rotate_xy(*a[:2]), atol=0.02)
        assert abs(b[2] - a[2]) < 1e-6
    assert tf.rotate_forward(92.0) == -88.0 and tf.rotate_forward(-92.343) == 87.657


def test_refit_on_rotated_points_gives_rotated_base():
    pts = make_points(TRUE)
    d = {"points": [p.to_dict() for p in pts], "targets": {"10": [130.0, 52.0]}, "cam_markers": []}
    moved = tf.rotate_points_file(d)
    assert moved["frame"] == tf.FRAME_TAG and moved["targets"]["10"] == [450.0, 368.0]
    fit = rc.fit("follower_1", [rc.TouchPoint.from_dict(p) for p in moved["points"]], fk=toy_fk)
    want = tf.rotate_xy(TRUE.x_mm, TRUE.y_mm)
    assert np.allclose((fit.x_mm, fit.y_mm), want, atol=1.0)
    assert abs(fit.forward_deg - tf.rotate_forward(TRUE.forward_deg)) < 0.5


def test_files_are_tagged_and_not_moved_twice(tmp_path):
    j = tmp_path / "x_follower_1.json"
    j.write_text(json.dumps({"points": [], "targets": {}}), encoding="utf-8")
    assert not tf._is_new(j)
    j.write_text(json.dumps(tf.rotate_points_file(json.loads(j.read_text()))), encoding="utf-8")
    assert tf._is_new(j)
    y = tmp_path / "c.yaml"
    y.write_text("# 좌표계 (D-16 12/03): ...\nmarkers: {}\n", encoding="utf-8")
    assert tf._is_new(y)
    y.write_text("# 좌표계 (D-16, 12/02 바꿈)\nmarkers: {}\n", encoding="utf-8")
    assert not tf._is_new(y)
