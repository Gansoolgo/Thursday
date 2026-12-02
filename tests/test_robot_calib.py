"""카메라-로봇팔 좌표 보정 (#9) — 가짜 팔 순운동학으로 정해 둔 값을 다시 찾는지."""

import math

import numpy as np
import pytest

from app.vision import robot_calib as rc


def toy_fk(q, off):
    """간단한 팔: pan(z 축) + 같은 평면의 lift · elbow · wrist, 끝은 손목에서 아래로 100mm."""
    pan, lift, elbow, wrist = (math.radians(a + o) for a, o in zip(q[:4], off[:4], strict=True))
    r, z = 30.0, 60.0  # 어깨 축 위치
    a1 = math.pi / 2 - lift  # lift 0° = 위로 섬
    r += 110 * math.cos(a1)
    z += 110 * math.sin(a1)
    a2 = a1 - elbow - math.pi / 2  # elbow 0° = 앞으로 꺾임
    r += 130 * math.cos(a2)
    z += 130 * math.sin(a2)
    a3 = a2 - wrist - math.pi / 2
    r += 100 * math.cos(a3)
    z += 100 * math.sin(a3)
    return np.array([r * math.cos(pan), r * math.sin(pan), z])


TRUE = rc.ArmCalibration(
    "follower_1", 60.0, -40.0, 92.0, -25.0, False, (0.0, -7.0, -12.0, 15.0, 0.0)
)


def make_points(calib, n=9, box=50.0):
    """작업대 위 xyz 점 n 개 + 상자 윗면 z 점 4개 (가짜 관절값은 정답 보정으로 계산)."""
    rng = np.random.default_rng(0)
    pts = []
    for i in range(n):
        q = (
            rng.uniform(-40, 40),
            rng.uniform(-10, 40),
            rng.uniform(-20, 40),
            rng.uniform(20, 70),
            0.0,
        )
        t = calib.tcp_table(q, toy_fk)
        pts.append(rc.TouchPoint(q, tuple(t), "xyz", f"p{i}", holdout=i >= n - 2))
    for i in range(4):
        q = (
            rng.uniform(-30, 30),
            rng.uniform(-20, 10),
            rng.uniform(-30, 10),
            rng.uniform(30, 60),
            0.0,
        )
        t = calib.tcp_table(q, toy_fk)
        pts.append(rc.TouchPoint(q, (0.0, 0.0, float(t[2])), "z", f"box{i}"))
    return pts


def test_table_base_round_trip():
    for y_left in (True, False):
        c = rc.ArmCalibration("a", 100.0, 450.0, -93.7, -37.0, y_left)
        p = np.array([123.0, -45.0, 12.0])
        assert np.allclose(c.table_to_base(c.base_to_table(p)), p)


def test_same_as_pr126_armmount():
    """#126 ArmMount.to_base 식을 그대로 옮긴 값과 같다."""

    def armmount_to_base(x0, y0, fwd, y_left, z0, p):
        px, py = p[0] - x0, p[1] - y0
        if not y_left:
            py = -py
        a = math.radians(fwd if y_left else -fwd)
        return np.array(
            [px * math.cos(a) + py * math.sin(a), -px * math.sin(a) + py * math.cos(a), p[2] - z0]
        )

    p = (250.0, 120.0, 30.0)
    for y_left in (True, False):
        c = rc.ArmCalibration("a", 63.4, 455.3, -93.72, -37.1, y_left)
        assert np.allclose(
            c.table_to_base(p), armmount_to_base(63.4, 455.3, -93.72, y_left, -37.1, p)
        )


def test_forward_points_to_plus_y():
    """forward 90° 이고 카메라 좌표(y = 사용자 쪽)면 팔 앞은 작업대 +y."""
    c = rc.ArmCalibration("a", 0.0, 0.0, 90.0, 0.0, False)
    assert np.allclose(c.base_to_table((100.0, 0.0, 0.0)), (0.0, 100.0, 0.0), atol=1e-9)


def test_fit_recovers_mount_and_offsets():
    pts = make_points(TRUE)
    got = rc.fit("follower_1", pts, toy_fk)
    assert got.x_mm == pytest.approx(TRUE.x_mm, abs=0.5)
    assert got.y_mm == pytest.approx(TRUE.y_mm, abs=0.5)
    assert got.z_mm == pytest.approx(TRUE.z_mm, abs=0.5)
    assert got.forward_deg == pytest.approx(TRUE.forward_deg, abs=0.1)
    assert np.allclose(got.offsets_deg[1:4], TRUE.offsets_deg[1:4], atol=0.1)
    assert got.stats["fit"]["xy_max_mm"] < 0.1
    assert got.stats["holdout"]["points"] == 2


def test_fit_with_noise_reports_error():
    rng = np.random.default_rng(1)
    pts = make_points(TRUE, n=12)
    noisy = [
        rc.TouchPoint(
            p.q_deg,
            tuple(np.asarray(p.target_mm) + rng.normal(0, 2.0, 3) * (p.kind == "xyz")),
            p.kind,
            p.label,
            p.holdout,
        )
        for p in pts
    ]
    got = rc.fit("follower_1", noisy, toy_fk)
    assert 0.3 < got.stats["fit"]["xy_mean_mm"] < 5.0
    assert got.stats["holdout"]["xy_max_mm"] < 10.0


def test_without_offsets_error_is_large():
    """관절 영점을 안 맞추면 남는 오차가 크다 → 영점 보정이 필요한 이유."""
    pts = make_points(TRUE)
    got = rc.fit("follower_1", pts, toy_fk, fit_joints=())
    assert got.stats["fit"]["xy_mean_mm"] > 5.0


def test_too_few_points():
    pts = make_points(TRUE, n=2)[:2]
    with pytest.raises(ValueError):
        rc.fit("follower_1", [rc.TouchPoint(p.q_deg, p.target_mm) for p in pts], toy_fk)


def test_save_keeps_other_arm(tmp_path):
    path = tmp_path / "robot_calibration.yaml"
    a = rc.ArmCalibration("follower_2", 500.0, -40.0, 90.0, -10.0, False, (0, -8, -5, 9, 0))
    rc.save(a, path)
    b = rc.fit("follower_1", make_points(TRUE), toy_fk)
    rc.save(b, path)
    got = rc.load_all(path)
    assert set(got) == {"follower_1", "follower_2"}
    assert got["follower_2"].offsets_deg == (0.0, -8.0, -5.0, 9.0, 0.0)
    assert got["follower_1"].forward_deg == pytest.approx(b.forward_deg, abs=1e-3)
    assert "Issue #9" in path.read_text(encoding="utf-8")


def test_touchpoint_dict_round_trip():
    p = rc.TouchPoint((1.0, 2.0, 3.0, 4.0, 5.0), (10.0, 20.0, 0.0), "xyz", "m12", True)
    assert rc.TouchPoint.from_dict(p.to_dict()) == p


# ---------------- 점 모으기 도구 (spikes/robot_calib.py, 장치 없이) ----------------
from spikes import robot_calib as tool  # noqa: E402


def test_parse_ids():
    assert tool.parse_ids("10-12, 20") == [10, 11, 12, 20]
    assert tool.parse_ids(tool.DEFAULT_IDS) == list(range(10, 16)) + list(range(20, 26))


def test_mean_joints_skips_failed_reads():
    q = tool.mean_joints([[1, 2, 3, 4, 5, 50], None, [3, 4, 5, 6, 7, 60]])
    assert q == (2.0, 3.0, 4.0, 5.0, 6.0)
    assert tool.mean_joints([None, None]) is None


def test_session_flow():
    s = tool.Session("follower_1", box_mm=50.0)
    s.set_targets({10: (100, 200), 11: (150, 200), 13: (200, 250)}, [10, 11, 12, 13])
    assert s.order == [10, 11, 13]  # 안 보인 12 는 뺌
    assert s.current() == 10
    p = s.record_marker((0, 0, 0, 0, 0))
    assert p.label == "m10" and p.target_mm == (100.0, 200.0, 0.0)
    assert s.skip() == 13  # 11 건너뜀
    assert s.record_height((1, 1, 1, 1, 1), box=True).target_mm[2] == 50.0
    assert s.record_height((1, 1, 1, 1, 1), box=False).target_mm[2] == 0.0
    s.undo()
    s.undo()
    s.undo()  # m10 지움 → 10 이 다시 지금 마커
    assert s.current() == 10
    d = s.to_json({"cam": 0})
    assert d["arm_id"] == "follower_1" and d["points"] == [] and d["cam"] == 0


def test_box_point_needs_height():
    s = tool.Session("follower_1")
    assert s.record_height((0, 0, 0, 0, 0), box=True) is None


def test_pick_holdout_spreads():
    pts = [rc.TouchPoint((0,) * 5, (i, 0, 0), "xyz", f"m{i}") for i in range(10)]
    pts.append(rc.TouchPoint((0,) * 5, (0, 0, 50), "z", "box0"))
    got = tool.pick_holdout(pts, 2)
    held = [p.label for p in got if p.holdout]
    assert len(held) == 2 and "box0" not in held and held[0] != held[1]


def test_fit_file_and_report(tmp_path):
    s = tool.Session("follower_1", box_mm=50.0)
    s.points = make_points(TRUE)
    path = tmp_path / "pts.json"
    path.write_text(__import__("json").dumps(s.to_json()), encoding="utf-8")
    arm, pts, _ = tool.load_points(path)
    pts = tool.pick_holdout(pts, 2)
    calib = rc.fit(arm, pts, toy_fk)
    text = tool.fit_report(calib, pts, toy_fk)
    assert "확인 점 2개" in text and "box0" in text


def test_combine_cams():
    per_cam = {
        0: {10: (100.0, 200.0), 11: (300.0, 200.0), 12: (50.0, 50.0)},
        1: {10: (104.0, 200.0), 11: (330.0, 200.0), 13: (80.0, 90.0)},
    }
    targets, rows = tool.combine_cams(per_cam, main_cam=0, max_diff_mm=10.0)
    use = {r["id"]: r["use"] for r in rows}
    assert targets[10] == (102.0, 200.0) and use[10] == "mean"
    assert targets[11] == (300.0, 200.0) and use[11] == "main_only"  # 30mm 차이 → 위 카메라
    assert use[12] == "single" and use[13] == "single"
    assert next(r for r in rows if r["id"] == 10)["diff_mm"] == 4.0
    assert "차이 커서 위 카메라만: [11]" in tool.cams_text(rows)


def test_camera_h_prefers_local(tmp_path):
    """한방과 같게 이 PC 보정이 있으면 그 값, 없으면 팀 값."""
    import yaml

    team, local = tmp_path / "team.yaml", tmp_path / "local.yaml"
    eye = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    two = [[2, 0, 0], [0, 2, 0], [0, 0, 1]]
    team.write_text(
        yaml.safe_dump({"cameras": {"front": {"H": eye, "date": "t"}, "side": {"H": eye}}}),
        encoding="utf-8",
    )
    h, src = tool.camera_h(0, team, local)
    assert np.allclose(h, eye) and src.startswith("팀")
    local.write_text(
        yaml.safe_dump({"cameras": {"front": {"H": two, "date": "l"}}}), encoding="utf-8"
    )
    h, src = tool.camera_h(0, team, local)
    assert np.allclose(h, two) and src.startswith("이 PC")
    h, src = tool.camera_h(1, team, local)  # 측면은 이 PC 값이 없으니 팀 값
    assert np.allclose(h, eye) and src.startswith("팀")


def test_buttons_layout_and_hit():
    rects = tool.button_rects(4, 1120, 516, 56)
    assert len(rects) == 4 and rects[0][0] == 8 and rects[-1][2] <= 1120 - 8
    assert all(r[1] == 524 and r[3] == 564 for r in rects)
    x0, y0, x1, y1 = rects[2]
    assert tool.hit_button(rects, (x0 + x1) // 2, (y0 + y1) // 2) == 2
    assert tool.hit_button(rects, 3, 540) is None  # 버튼 사이 틈
    assert tool.hit_button(rects, x0 + 1, 100) is None  # 카메라 화면 쪽


class FakeArm:
    def __init__(self):
        self.torque_on, self.calls = True, []

    def read_joints(self):
        return [1, 2, 3, 4, 5, 50]

    def stop(self):
        self.calls.append("stop")

    def release_stop(self):
        self.calls.append("release")

    def torque(self, on):
        self.torque_on = on
        self.calls.append(f"torque {on}")
        return True

    def close(self):
        self.calls.append("close")


def test_torque_connects_only_when_pressed():
    """팔은 사람이 [팔 연결] 을 누를 때만 연결 (연결하면 LeRobot 이 토크를 켜므로)."""
    made = []

    def connect(arm_id):
        made.append(arm_id)
        return FakeArm(), ""

    tq = tool.Torque("follower_1", connect)
    assert made == [] and tq.arm is None and tq.joints() is None and tq.label() == "팔 연결 [t]"
    assert "연결됨" in tq.press() and made == ["follower_1"]
    assert "한 번 더" in tq.press()  # 끄기는 두 번
    assert "꺼짐" in tq.press() and tq.torque_on is False
    assert "켜짐" in tq.press() and tq.arm.calls[-3:] == ["stop", "torque True", "release"]
    tq.close()
    assert tq.arm.calls[-1] == "close"


def test_torque_connect_failure_message():
    tq = tool.Torque("follower_1", lambda _a: (None, "팔 포트를 못 찾았습니다"))
    assert tq.press() == "팔 포트를 못 찾았습니다" and tq.arm is None


def test_why_not_saved():
    assert "팔 연결" in tool.why_not_saved(False, False, True)
    assert "관절" in tool.why_not_saved(True, False, True)
    assert "마커 찍기" in tool.why_not_saved(True, True, False)
    assert "box-mm" in tool.why_not_saved(True, True, True, no_box=True)


def test_same_as_last_blocks_unmoved_points():
    s = tool.Session("follower_1", box_mm=75.0)
    q = (-92.8, -103.9, 71.0, 88.5, 60.4)
    assert not tool.same_as_last(s, q)  # 첫 점은 비교 대상 없음
    s.record_height(q, box=False)
    assert tool.same_as_last(s, (-92.7, -103.8, 71.1, 88.5, 60.4))  # 0.5도 안 = 안 움직임
    assert not tool.same_as_last(s, (-80.0, -103.9, 71.0, 88.5, 60.4))
