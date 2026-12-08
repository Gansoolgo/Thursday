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


# ---------------- 팔별 보정 ----------------
from app.skills.ik import CALIB_MAT, FOLLOWER_2_MOUNT_1203, mat_to_joints  # noqa: E402

# 매트 눈금 (x, y, z) → 그때 읽은 관절값 5개
TOUCH = {
    # 12/02: IK 값으로 실제 팔을 보낸 뒤 도착 관절값 · 두 손가락 가운데 위치 (맞출 때 쓴 6점)
    "follower_1": [
        ((195, 310, 25), (-46.3, 17.6, 1.8, 74.7, 49.4)),
        ((200, 312, 37), (-46.3, 19.1, -6.6, 81.8, 49.5)),
        ((200, 300, 35), (-44.7, 24.4, -14.2, 84.0, 51.1)),
        ((95, 350, 50), (-25.3, -25.1, 38.9, 80.4, 71.2)),
        ((255, 358, 33), (-62.7, 29.0, -20.4, 86.1, 32.9)),
        ((108, 282, 40), (-22.9, 10.0, 5.6, 79.2, 73.0)),
    ],
    # 12/03: IK 값(높이 50mm)으로 실제 팔을 보낸 뒤 도착 관절값 ·
    # 닫은 손가락 끝 위치 · 높이 (맞출 때 쓴 9점)
    "follower_2": [
        ((440, 370, 50), (38.9, -29.5, 46.5, 78.8, -47.5)),
        ((385, 367, 35), (51.9, -9.3, 29.9, 74.5, -34.7)),
        ((350, 358, 30), (56.6, 10.6, 9.1, 76.3, -29.8)),
        ((354, 304, 15), (45.8, 31.4, -16.7, 82.9, -40.8)),
        ((395, 310, 24), (39.7, 12.7, 9.1, 76.1, -46.8)),
        ((450, 310, 30), (26.5, -1.8, 25.0, 74.4, -60.1)),
        ((502, 320, 34), (10.2, -15.3, 36.8, 75.5, -76.4)),
        ((507, 268, 30), (7.4, 8.0, 11.9, 76.0, -78.7)),
        ((405, 260, 13), (31.2, 36.0, -22.4, 85.1, -55.4)),
    ],
}
# 12/02 에 맞추는 데 안 쓰고 처음 보낸 점: 도착 관절값 → 잰 위치 (검증용)
FRESH_1 = [
    ((142, 323, 35), (-37.2, 6.2, 12.7, 82.0, 61.0)),
    ((191, 351, 35), (-52.9, 10.8, 6.6, 83.6, 45.0)),
    ((150, 372, 35), (-48.7, -11.2, 32.8, 79.4, 49.2)),
    ((158, 370, 40), (-48.7, -11.2, 29.9, 79.5, 49.3)),
]
TOL = {"follower_1": 8, "follower_2": 8}  # 맞춤 오차: 팔 1 은 1~5mm, 팔 2 는 1~6mm
# 점을 잴 때 받침 자리. 팔 2 받침은 12/04 오후에 밀려서 12/03 점은 그때 자리로 본다.
TOUCH_MOUNT = {"follower_1": CALIB_MAT["follower_1"].mount, "follower_2": FOLLOWER_2_MOUNT_1203}
# 12/04 오후: 팔 2 받침이 밀린 뒤 IK 값(높이 30mm)으로 보낸 3점 — 잰 손끝 위치 · 높이, 도착 관절값
TOUCH_2_1204 = [
    ((475, 290, 28), (18.0, 5.1, 16.8, 76.6, 18.9)),
    ((400, 295, 35), (35.8, 17.2, -2.8, 82.3, 36.4)),
    ((400, 367, 30), (48.3, -8.3, 32.4, 73.8, 49.2)),
]


@pytest.mark.parametrize("arm", sorted(TOUCH))
def test_calibration_explains_touch_points(arm):
    # 보정값을 넣은 FK 로 읽은 관절값을 계산하면 실제 위치에서 TOL 안
    c = CALIB_MAT[arm]
    for p_mat, q in TOUCH[arm]:
        got = fk(q, offsets_deg=c.offsets_deg)[:3, 3]
        assert np.linalg.norm(got - TOUCH_MOUNT[arm].to_base(p_mat)) < TOL[arm], (arm, p_mat)


def test_arm2_mount_shift_explains_1204_points():
    # 받침을 옮긴 지금 값으로는 오후 3점이 8mm 안 (3~7mm), 12/03 자리로는 모두 8mm 넘게 어긋남
    c = CALIB_MAT["follower_2"]
    assert c.mount.x_mm - FOLLOWER_2_MOUNT_1203.x_mm == pytest.approx(10.0)
    for p_mat, q in TOUCH_2_1204:
        got = fk(q, offsets_deg=c.offsets_deg)[:3, 3]
        assert np.linalg.norm(got - c.mount.to_base(p_mat)) < 8, p_mat
        assert np.linalg.norm(got - FOLLOWER_2_MOUNT_1203.to_base(p_mat)) > 8, p_mat


def test_calibration_predicts_points_not_used_for_fitting():
    # 맞출 때 안 쓴 4점도 8mm 안 (실측 4~6mm)
    c = CALIB_MAT["follower_1"]
    for p_mat, q in FRESH_1:
        got = fk(q, offsets_deg=c.offsets_deg)[:3, 3]
        assert np.linalg.norm(got - c.mount.to_base(p_mat)) < 8, p_mat


def test_pan_axis_mount_puts_axis_in_front():
    m = CALIB_MAT["follower_1"].mount
    assert m.to_base((51.91, 493.94, 0))[:2] == pytest.approx((38.8353, 0), abs=1e-6)
    m2 = ArmMount.from_pan_axis(100, 50, 90, table_y_is_left=False)
    assert m2.to_base((100, 50))[:2] == pytest.approx((38.8353, 0), abs=1e-6)


@pytest.mark.parametrize(("arm", "x", "y"), [("follower_1", 150, 320), ("follower_2", 400, 300)])
def test_mat_to_joints_reaches_storage_area(arm, x, y):
    r = mat_to_joints(arm, x, y, 30, 0)  # 기본: 늘 더하는 보정만 → 그것을 빼면 fk 에 넣는 값
    assert r is not None
    c = CALIB_MAT[arm]
    q_fk = np.asarray(r.q_deg) - np.asarray(c.hold_bias_deg)
    got = fk(q_fk, offsets_deg=c.offsets_deg)[:3, 3]
    assert np.linalg.norm(got - c.mount.to_base((x, y, 30))) < 1.0


def test_arm2_lift_hold_bias_always_added():
    # 팔 2: 도착 lift 가 명령보다 평균 1.76° 처짐 (12/03 13점) → 출발과 상관없이 lift -1.8° 명령
    c = CALIB_MAT["follower_2"]
    assert c.hold_bias_deg == (0.0, -1.8, 0.0, 0.0, 0.0)
    assert CALIB_MAT["follower_1"].hold_bias_deg == (0.0,) * 5
    for folded in (False, True):
        r = mat_to_joints("follower_2", 450, 310, 30, 90, from_folded=folded)
        assert r is not None
        q = np.asarray(r.q_deg)
        assert np.all(q >= QMIN - 1e-6) and np.all(q <= QMAX + 1e-6)
        q_fk = q - np.asarray(c.hold_bias_deg)
        got = fk(q_fk, offsets_deg=c.offsets_deg)[:3, 3]
        assert np.linalg.norm(got - c.mount.to_base((450, 310, 30))) < 1.0
        # 부호 확인: 도착 lift 가 + 로 처지면 손끝이 낮아진다 (13차: +2.7° 에 -10mm) → 보정은 - 쪽
        sagged = fk(q_fk + np.array([0.0, 1.8, 0.0, 0.0, 0.0]), offsets_deg=c.offsets_deg)
        assert sagged[2, 3] < got[2] - 3


@pytest.mark.slow
def test_hold_and_folded_bias_add_up(monkeypatch):
    # 늘 더하는 보정과 접힌 자세 보정이 둘 다 있으면 둘 다 더한다
    import app.skills.ik as ik

    c = ik.CALIB_MAT["follower_1"]
    both = ik.ArmCalib(
        c.mount, c.offsets_deg, c.cmd_bias_deg, c.roll_range_deg, (0.0, -1.0, 0.0, 0.0, 0.0)
    )
    monkeypatch.setitem(ik.CALIB_MAT, "follower_1", both)
    plain = mat_to_joints("follower_1", 160, 370, 40, 0)
    folded = mat_to_joints("follower_1", 160, 370, 40, 0, from_folded=True)
    assert folded.q_deg[1] == pytest.approx(plain.q_deg[1], abs=1e-3)
    assert folded.q_deg[2] == pytest.approx(plain.q_deg[2] - 2.3, abs=1e-3)
    for r, bias in ((plain, both.hold_bias_deg), (folded, (0.0, -1.0, -2.3, 0.0, 0.0))):
        got = fk(np.asarray(r.q_deg) - np.asarray(bias), offsets_deg=c.offsets_deg)[:3, 3]
        assert np.linalg.norm(got - c.mount.to_base((160, 370, 40))) < 1.0


@pytest.mark.slow
def test_elbow_command_bias_only_from_folded():
    # 팔 1: 접힌 자세에서 내려오면 팔꿈치가 약 2.3° 더 굽어 덜 굽게 명령 (12/02 F: 30.5 → 28.2)
    plain = mat_to_joints("follower_1", 160, 370, 40, 0)
    folded = mat_to_joints("follower_1", 160, 370, 40, 0, from_folded=True)
    assert folded.q_deg[2] == pytest.approx(plain.q_deg[2] - 2.3, abs=1e-3)
    assert folded.q_deg[:2] == pytest.approx(plain.q_deg[:2], abs=1e-3)
    assert folded.q_deg[3:] == pytest.approx(plain.q_deg[3:], abs=1e-3)


@pytest.mark.slow
def test_biased_command_stays_in_joint_range():
    # 명령 보정을 더한 값이 관절 한계에 잘려 위치가 틀어지지 않게, 찾을 때부터 범위를 지킨다
    c = CALIB_MAT["follower_1"]
    for x, y, z in [(100, 400, 40), (120, 280, 10), (160, 370, 40)]:
        r = mat_to_joints("follower_1", x, y, z, 0, from_folded=True)
        if r is None:
            continue
        q = np.asarray(r.q_deg)
        assert np.all(q >= QMIN - 1e-6) and np.all(q <= QMAX + 1e-6)
        q_fk = q - np.asarray(c.cmd_bias_deg)
        got = fk(q_fk, offsets_deg=c.offsets_deg)[:3, 3]
        assert np.linalg.norm(got - c.mount.to_base((x, y, z))) < 1.0


def test_wrist_range_kept_during_search():
    # 손목 범위 경계(-70°) 근처에서 시작하면 경계 안쪽 가까운 해를 고른다 (멀리 도는 해 말고)
    c = CALIB_MAT["follower_1"]
    seed = [-46.8, 17.4, 3.8, 77.5, -70.0]
    f = fk(seed, offsets_deg=c.offsets_deg)
    from app.skills.ik import _closing_yaw

    r = solve_ik(
        f[:3, 3],
        _closing_yaw(f),
        seed_deg=seed,
        offsets_deg=c.offsets_deg,
        roll_range_deg=c.roll_range_deg,
    )
    assert r is not None
    assert -70.0 - 1e-6 <= r.q_deg[4] <= -60.0


@pytest.mark.slow
def test_small_wrist_roll_preferred_and_blocked_side_refused():
    # 시작값이 없으면 손목 돌리기가 작은 해 (12/02 1차: -126.9° 를 골라 손목이 막혀 과열)
    r = mat_to_joints("follower_1", 160, 370, 40, 0)
    assert abs(r.q_deg[4]) < 90
    # 손목 돌리기가 막히는 쪽(-70° 아래) 해만 있는 곳은 못 감
    c = CALIB_MAT["follower_1"]
    lo, _ = c.roll_range_deg
    for x, y in [(200, 300), (250, 350)]:
        r = mat_to_joints("follower_1", x, y, 40, 0)
        assert r is None or r.q_deg[4] >= lo
