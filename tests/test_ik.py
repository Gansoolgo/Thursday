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
