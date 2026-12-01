"""SO-101 IK: 푼 관절값을 다시 FK 로 넣으면 목표 자세가 나오는지 · 못 가는 곳은 None."""

import math

import numpy as np
import pytest

from app.skills.ik import QMAX, QMIN, TCP_MM, ArmMount, fk, solve_ik

TARGETS = [  # (x, y, z mm, 닫히는 방향 °) — 팔 받침 좌표, 조각 1층 가운데 높이 12.5mm 등
    (150, 0, 12.5, 0),
    (200, 50, 12.5, 45),
    (250, -75, 37.5, -60),
    (120, 100, 60, 89),
    (280, 20, 12.5, -30),
]


def check(r, x, y, z, yaw):
    assert r is not None, (x, y, z, yaw)
    q = np.array(r.q_deg)
    assert np.all(q >= QMIN - 1e-6) and np.all(q <= QMAX + 1e-6)
    m = fk(q)
    assert np.linalg.norm(m[:3, 3] - (x, y, z)) < 1.0
    assert math.degrees(math.acos(min(1.0, m[2, 2]))) < 1.0  # 집게가 수직
    got = math.degrees(math.atan2(m[1, 0], m[0, 0]))
    assert abs((got - yaw + 90) % 180 - 90) < 1.0  # 180° 대칭


def test_fk_matches_urdf_zero_pose():
    # 관절 0° 에서 gripper_link 원점 (3D 화면과 같은 URDF 표로 계산한 값)
    assert fk([0, 0, 0, 0, 0], tcp_mm=(0, 0, 0))[:3, 3] == pytest.approx(
        (293.2, -0.2, 234.4), abs=0.1
    )
    assert TCP_MM[2] < -90  # 손가락 끝은 gripper_link 에서 약 10cm 앞


@pytest.mark.parametrize(("x", "y", "z", "yaw"), TARGETS)
def test_roundtrip(x, y, z, yaw):
    check(solve_ik((x, y, z), yaw), x, y, z, yaw)


def test_yaw_180_is_same_grip():
    a, b = solve_ik((200, 0, 12.5), 30), solve_ik((200, 0, 12.5), 210)
    check(a, 200, 0, 12.5, 30)
    check(b, 200, 0, 12.5, 30)


@pytest.mark.parametrize("target", [(420, 0, 12.5), (200, 0, 160), (20, 0, 12.5)])
def test_unreachable_returns_none(target):
    assert solve_ik(target, 0) is None


def test_residual_is_not_zero_at_90_degrees():
    from app.skills.ik import _residual

    q = solve_ik((200, 0, 12.5), 0).q_deg
    r_ok = _residual(np.array(q), np.array((200, 0, 12.5)), 0.0, TCP_MM, 200.0)
    r_90 = _residual(np.array(q), np.array((200, 0, 12.5)), 90.0, TCP_MM, 200.0)
    assert np.linalg.norm(r_ok) < 0.05  # 관절값을 소수 3자리로 반올림해서 아주 작은 오차
    assert np.linalg.norm(r_90[-2:]) > 100  # 90° 틀어지면 오차가 남아야 함
    r_180 = _residual(np.array(q), np.array((200, 0, 12.5)), 180.0, TCP_MM, 200.0)
    assert np.linalg.norm(r_180) < 0.05  # 180° 는 같은 잡기


@pytest.mark.parametrize("yaw", [-89, -45, 0, 45, 89])
def test_many_yaws_same_point(yaw):
    check(solve_ik((180, 30, 12.5), yaw), 180, 30, 12.5, yaw)


def test_seed_keeps_close_solution():
    first = solve_ik((200, 50, 12.5), 45)
    near = solve_ik((205, 50, 12.5), 45, seed_deg=first.q_deg)
    check(near, 205, 50, 12.5, 45)
    assert np.abs(np.array(near.q_deg) - first.q_deg).max() < 10


def test_mount_counterclockwise_table():
    m = ArmMount(100, 200, forward_deg=90)  # 팔 앞 = 작업대 +y
    assert m.to_base((100, 300, 12.5)) == pytest.approx((100, 0, 12.5))
    assert m.to_base((50, 200)) == pytest.approx((0, 50, 0))  # 작업대 -x = 팔 왼쪽
    assert m.yaw_to_base(90) == pytest.approx(0)


def test_mount_calibration_table_frame():
    # 카메라 보정 좌표: 원점 = 로봇 쪽 왼쪽 마커, x = 로봇 쪽 변을 따라 오른쪽, y = 사용자 쪽
    # 팔이 (30, 0) 에서 사용자 쪽(+y)을 보면, 작업대 +x 는 팔의 왼쪽
    m = ArmMount(30, 0, forward_deg=90, table_y_is_left=False)
    assert m.to_base((30, 150)) == pytest.approx((150, 0, 0))
    assert m.to_base((80, 150)) == pytest.approx((150, 50, 0))
    assert m.yaw_to_base(0) == pytest.approx(-90)  # 작업대 x 방향으로 닫기 = 팔 좌우 방향


def test_table_target_through_mount():
    m = ArmMount(30, 0, forward_deg=90, table_y_is_left=False)
    p = m.to_base((60, 200, 12.5))
    yaw = m.yaw_to_base(20)
    check(solve_ik(p, yaw), *p, yaw)


# ---------------- 팔별 보정 (12/01 짚기 점) ----------------
from app.skills.ik import CALIB_MAT, mat_to_joints  # noqa: E402

TOUCH = {  # 매트 눈금 (x, y, z) → 그때 읽은 관절값 5개
    "follower_1": [
        ((300, 265, 0), (-53.6, 53.6, -39.8, 64.1, -51.2)),
        ((100, 350, 0), (-25.5, -15.9, 53.3, 62.0, -51.1)),
        ((200, 300, 0), (-43.6, 14.3, 23.6, 53.8, -51.5)),
        ((150, 320, 50), (-36.0, 2.2, 14.8, 80.1, 53.6)),
    ],
    "follower_2": [
        ((300, 265, 0), (46.9, 34.8, -2.4, 44.7, 40.4)),
        ((500, 350, 0), (9.8, -22.0, 63.0, 55.3, 40.4)),
        ((400, 300, 0), (36.4, 23.5, 14.9, 63.4, 40.4)),
        ((450, 320, 50), (27.4, -5.3, 24.3, 80.4, 33.7)),
    ],
}


@pytest.mark.parametrize("arm", sorted(TOUCH))
def test_calibration_explains_touch_points(arm):
    # 보정값을 넣은 FK 로 읽은 관절값을 계산하면, 실제 짚은 점에서 15mm 안 (12/01 맞춤 오차 6~13mm)
    c = CALIB_MAT[arm]
    for p_mat, q in TOUCH[arm]:
        got = fk(q, offsets_deg=c.offsets_deg)[:3, 3]
        assert np.linalg.norm(got - c.mount.to_base(p_mat)) < 15, (arm, p_mat)


def test_pan_axis_mount_puts_axis_in_front():
    m = CALIB_MAT["follower_1"].mount
    assert m.to_base((63.4, 455.3, 0))[:2] == pytest.approx((38.8353, 0), abs=1e-6)
    m2 = ArmMount.from_pan_axis(100, 50, 90, table_y_is_left=False)
    assert m2.to_base((100, 50))[:2] == pytest.approx((38.8353, 0), abs=1e-6)


@pytest.mark.parametrize(("arm", "x"), [("follower_1", 200), ("follower_2", 400)])
def test_mat_to_joints_reaches_storage_area(arm, x):
    r = mat_to_joints(arm, x, 300, 30, 0)
    assert r is not None
    c = CALIB_MAT[arm]
    got = fk(r.q_deg, offsets_deg=c.offsets_deg)[:3, 3]
    assert np.linalg.norm(got - c.mount.to_base((x, 300, 30))) < 1.0
