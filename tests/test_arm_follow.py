"""카메라로 정한 점 · 블록 위로 따라가기 (spikes/arm_follow.py) — 장치 없이 도는 계산."""

import numpy as np

from spikes import arm_follow as af
from spikes import robot_calib as tool


def test_pixel_to_table_identity_and_scale():
    h = np.array([[2.0, 0, 10], [0, 3.0, -5], [0, 0, 1]])
    assert af.pixel_to_table(h, 1, 2) == (12.0, 1.0)


def test_workspace():
    assert af.in_workspace(290, 210)
    assert not af.in_workspace(10, 210)  # 가장자리 20mm 안
    assert not af.in_workspace(290, -50)  # 매트 밖 (로봇 쪽)
    assert af.in_workspace(10, 210, margin=0)


def test_polygon_centroid():
    sq = np.array([[0, 0], [10, 0], [10, 10], [0, 10]])
    assert af.polygon_centroid(sq) == (5.0, 5.0)
    l_shape = np.array([[0, 0], [20, 0], [20, 10], [10, 10], [10, 20], [0, 20]])
    cx, cy = af.polygon_centroid(l_shape)
    assert abs(cx - 8.333) < 0.01 and abs(cy - 8.333) < 0.01
    assert af.polygon_centroid(np.array([[1, 1], [1, 1], [1, 1]])) == (1.0, 1.0)


def test_pick_detection():
    dets = [
        {"cls": 2, "conf": 0.6, "center": (1, 1)},
        {"cls": 2, "conf": 0.9, "center": (2, 2)},
        {"cls": 3, "conf": 0.99, "center": (3, 3)},
        {"cls": 2, "conf": 0.3, "center": (4, 4)},
    ]
    assert af.pick_detection(dets, 2)["center"] == (2, 2)
    assert af.pick_detection(dets, 5) is None


def test_plan_waypoints():
    near = af.plan_waypoints((100, 100, 50), (130, 110), 50)
    assert near == [(130, 110, 50)]  # 가까우면 바로
    far = af.plan_waypoints((100, 100, 50), (300, 200), 50)
    assert far == [(100.0, 100.0, af.SAFE_Z_MM), (300, 200, af.SAFE_Z_MM), (300, 200, 50)]
    low = af.plan_waypoints((100, 100, 10), (110, 100), 50)  # 너무 낮으면 올라갔다
    assert low[0][2] == af.SAFE_Z_MM and low[-1] == (110, 100, 50)
    assert af.plan_waypoints(None, (300, 200), 50) == [(300, 200, af.SAFE_Z_MM), (300, 200, 50)]


def test_moved_enough():
    assert af.moved_enough(None, (0, 0))
    assert not af.moved_enough((0, 0), (10, 0))
    assert af.moved_enough((0, 0), (20, 0))


class StubSolver:
    """작업 영역 검사만 진짜, IK 는 x 좌표가 500 넘으면 실패."""

    def joints(self, p, seed=None, yaw_table_deg=0.0, check_ws=True):
        if check_ws and not af.in_workspace(p[0], p[1]):
            return None, "작업 영역 밖"
        if p[0] > 500:
            return None, "IK 실패"
        return (p[0], p[1], p[2], 0.0, 0.0), "ok"


def test_make_plan_skips_unreachable_lift_but_not_goal():
    s = StubSolver()
    # 접힌 자세: 그리퍼 끝이 매트 밖 (y -80) → 올리기 경유점은 작업 영역 검사 없이 시도
    plan = af.make_plan(s, (300, -80, 60), (200, 200), 50, None)
    assert [j[:3] for j in plan] == [(300, -80, 120), (200, 200, 120), (200, 200, 50)]
    # 올리기 경유점이 IK 실패면 건너뜀
    plan = af.make_plan(s, (520, -80, 60), (200, 200), 50, None)
    assert [j[:3] for j in plan] == [(200, 200, 120), (200, 200, 50)]
    # 목표가 작업 영역 밖이면 이유를 돌려줌 (안 움직임)
    assert af.make_plan(s, (300, 100, 60), (5, 200), 50, None) == "작업 영역 밖"
    # 목표 IK 실패
    assert af.make_plan(s, (300, 100, 60), (540, 200), 50, None) == "IK 실패"


def test_model_path_from_devices_yaml(tmp_path):
    """모델 경로는 config/devices.yaml models.soma_seg 에서 읽는다 (D-17)."""
    y = tmp_path / "devices.yaml"
    y.write_text("models:\n  soma_seg: models/soma_seg/yolo26n-seg/best_openvino_model\n", "utf-8")
    assert af.model_path(y) == af.ROOT / "models/soma_seg/yolo26n-seg/best_openvino_model"
    assert af.model_path(tmp_path / "none.yaml") == af.OLD_MODEL
    assert af.MODEL.exists()  # 저장소 config 값이 실제 모델 폴더를 가리킴


def test_camera_center_and_parallax_roundtrip():
    # 높이 1000mm, 매트 (300, 900) 위에서 비스듬히 보는 카메라를 만들어 H 를 구하고 되찾는다
    f, cx, cy = 800.0, 320.0, 240.0
    c = np.array([300.0, 900.0, 1000.0])
    look = np.array([290.0, 210.0, 0.0]) - c
    z = look / np.linalg.norm(look)
    x = np.cross(z, [0, 0, 1.0])
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    r = np.vstack([x, y, z])
    k = np.array([[f, 0, cx], [0, f, cy], [0, 0, 1]])
    t = -r @ c
    g = k @ np.c_[r[:, 0], r[:, 1], t]  # 작업대 (x, y, 1) → 픽셀
    h = np.linalg.inv(g)
    got = af.camera_center(h)
    assert np.allclose(got, c, atol=1.0)
    # 높이 25mm 점을 찍은 픽셀 → 바닥 가정 좌표 → 보정하면 원래 점
    p = np.array([400.0, 200.0, 25.0])
    uv = k @ (r @ p + t)
    floor = af.pixel_to_table(h, uv[0] / uv[2], uv[1] / uv[2])
    assert np.hypot(floor[0] - 400, floor[1] - 200) > 10  # 보정 없으면 크게 어긋남
    fixed = af.at_height(got, floor, 25.0)
    assert np.allclose(fixed, (400, 200), atol=0.5)


def test_floor_point_is_inverse_of_at_height():
    # 높이 표시: 높이 50mm 점을 그 카메라 화면에 겹치는 바닥 점으로 → 시차 보정하면 원래 점
    cam = (760.0, 198.0, 468.0)
    fx, fy = tool.floor_point(cam, 300.0, 250.0, 50.0)
    assert np.hypot(fx - 300, fy - 250) > 20  # 비스듬한 측면 카메라라 크게 밀림
    assert np.allclose(af.at_height(cam, (fx, fy), 50.0), (300, 250), atol=1e-6)
    assert tool.floor_point(cam, 300.0, 250.0, 0.0) == (300.0, 250.0)


def test_slot_marks_for_each_arm():
    m2 = tool.slot_marks("follower_2")
    assert set(m2) == {"S4", "S5", "S6", "S7", "H2"}
    assert m2["S4"] == (385.0, 365.0)
    assert set(tool.slot_marks("follower_1")) == {"S1", "S2", "S3", "H1"}


def test_next_height_cycles_and_skips_low_in_object_mode():
    assert af.next_height(50, "click", 25) == 75
    assert af.next_height(75, "click", 25) == 25
    assert af.next_height(25, "click", 25) == 50
    assert af.next_height(75, "object", 25) == 50  # 25 는 블록에 닿으니 건너뜀
    assert af.next_height(25, "object", 25) == 50
    assert af.next_height(50, "object", 80) == 75  # 다 낮으면 가장 높은 것


def test_parse_measured_cm():
    assert af.parse_measured_cm("4.6") == 46.0
    assert af.parse_measured_cm("7.5") == 75.0
    for bad in ("", ".", "0", "41", "abc"):
        assert af.parse_measured_cm(bad) is None


def test_height_row_has_diff_and_joints():
    row = af.height_row(
        1.0, "follower_2", (489.0, 271.0), 50.0, (488.0, 273.0, 48.0), 46.0, [1, 2, 3, 4, 5, 6]
    )
    cols = row.strip().split(",")
    assert len(cols) == len(af.HEIGHT_LOG_HEADER.strip().split(","))
    assert cols[7:10] == ["48.0", "46.0", "-2.0"]
    assert cols[10] == "1.00 2.00 3.00 4.00 5.00"
    empty = af.height_row(1.0, "follower_2", None, 50.0, None, 46.0, None).strip().split(",")
    assert empty[2] == "" and empty[9] == ""


def test_elbow_min_limits_ik_but_still_reaches():
    """12/08 실측: 팔로워 2 팔꿈치는 -49° 넘게 못 굽힘 → 제한하면 기울여서 닿는다."""
    import importlib.util
    import sys
    from pathlib import Path

    from app.vision import robot_calib as rc

    path = Path(__file__).resolve().parents[1] / "app" / "skills" / "ik.py"
    spec = importlib.util.spec_from_file_location("ik_ext", path)
    ik = importlib.util.module_from_spec(spec)
    sys.modules["ik_ext"] = ik
    spec.loader.exec_module(ik)
    calib = rc.load("follower_2")
    tgt, seed = (517.4, 133.5, 50.0), [4.0, 50.0, -49.3, 66.2, 5.9]
    free, _ = af.Solver(calib, ik).joints(tgt, seed)
    assert abs(af.elbow_min_raw(calib) - (-71.0 + 22.23)) < 0.05  # 팔로워 2 영점 -22.23°
    lim = af.Solver(calib, ik, elbow_min=-49.0)
    q, msg = lim.joints(tgt, seed)
    assert free[2] < -49.5  # 제한 없으면 더 굽힘 (실제로는 못 감)
    assert msg == "ok" and q[2] >= -49.0 - 1e-6
    assert abs(lim.tip(q)[2] - 50.0) <= af.MAX_POS_ERR_MM


def test_elbow_min_raw_is_common_urdf_angle():
    """12/08: 두 팔이 멈춘 읽은 각도(-49 · -66.5)는 영점 보정을 더하면 같은 URDF 각도."""
    from types import SimpleNamespace

    f1 = SimpleNamespace(offsets_deg=(0.0, -8.785, -4.76, 4.167, 0.0))
    f2 = SimpleNamespace(offsets_deg=(0.0, 3.621, -22.23, 9.14, 0.0))
    assert abs(af.elbow_min_raw(f1) - (-66.24)) < 0.01
    assert abs(af.elbow_min_raw(f2) - (-48.77)) < 0.01
    assert af.elbow_min_raw(f1, None) is None
