"""카메라로 정한 점 · 블록 위로 따라가기 (spikes/arm_follow.py) — 장치 없이 도는 계산."""

import numpy as np

from spikes import arm_follow as af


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
