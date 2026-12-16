"""위치별 손끝 보정 motion.TipFix (12/14 자리 넓히기 실측) — 계산만, 팔 없음."""

import json

import numpy as np
import pytest

from app.skills import motion
from app.skills import pick_place as pk
from spikes import tip_fit

FIX = motion.TipFix(m=((0.05, -0.02), (0.01, 0.04)), c=(-3.0, 2.0), ref=(150.0, 330.0))


def axes(_q):
    return np.array([1.0, 0.0]), np.array([0.0, 1.0])


def solve(x, y, z, yaw, seed, down):
    return (x, y, z, yaw, 0.0)


@pytest.mark.parametrize("p", [(150.0, 330.0), (20.0, 360.0), (560.0, 280.0), (300.0, 415.0)])
def test_command_lands_on_the_target(p):
    c = FIX.command(*p)
    assert np.asarray(c) + FIX.err(*c) == pytest.approx(np.asarray(p))


def test_keep_ref_does_not_move_the_reference_spot():
    assert FIX.keep_ref(*FIX.ref) == pytest.approx(FIX.ref)
    assert FIX.bias_at(*FIX.ref) == pytest.approx([0.0, 0.0])


@pytest.mark.parametrize("p", [(20.0, 360.0), (230.0, 415.0), (560.0, 280.0)])
def test_keep_ref_lands_with_the_reference_error_everywhere(p):
    """mat_bias 는 ref 에서의 어긋남을 맡는다 → 어디서든 ref 와 같은 만큼만 어긋나게 보낸다."""
    c = FIX.keep_ref(*p)
    landed = np.asarray(c) + FIX.err(*c)
    assert landed - np.asarray(p) == pytest.approx(FIX.err(*FIX.ref))
    # 보정 전 목표 − 보낸 자리 = bias_at(보낸 자리) (held_turning 에 넘기는 몫)
    assert np.asarray(p) - np.asarray(c) == pytest.approx(FIX.bias_at(*c))


def test_aim_without_fix_is_unchanged_and_with_fix_is_keep_ref():
    s = motion.Spot(230.0, 415.0, 0.0)
    old = motion.aim_grasp(solve, axes, s, 50.0, None, (8.5, -4.0), (-0.75, -2.75))
    same = motion.aim_grasp(solve, axes, s, 50.0, None, (8.5, -4.0), (-0.75, -2.75), None)
    new = motion.aim_grasp(solve, axes, s, 50.0, None, (8.5, -4.0), (-0.75, -2.75), FIX)
    assert (same.tip.x, same.tip.y) == (old.tip.x, old.tip.y)
    assert (new.tip.x, new.tip.y) == pytest.approx(FIX.keep_ref(old.tip.x, old.tip.y))
    assert new.tip.yaw == old.tip.yaw and new.seed == old.seed


def test_fixed_bias():
    at = motion.Spot(230.0, 415.0, 0.0)
    assert motion.fixed_bias((1.0, 2.0), None, at) == (1.0, 2.0)
    got = motion.fixed_bias((1.0, 2.0), FIX, at)
    assert got == pytest.approx(np.array([1.0, 2.0]) + FIX.bias_at(230.0, 415.0))


def test_repo_fix_keeps_the_old_area_center_and_is_on_in_the_app():
    # 기준점은 mat_bias 를 맞춘 12/14 이전 확인 범위 가운데 — 범위를 넓혀도 옮기지 않는다
    old = {
        "follower_1": ((95.0, 255.0), (260.0, 375.0)),
        "follower_2": ((380.0, 480.0), (280.0, 375.0)),
    }
    for arm, fix in motion.TIP_FIX.items():
        (x0, x1), (y0, y1) = old[arm]
        assert fix.ref == motion.MAT_BIAS_REF[arm] == ((x0 + x1) / 2, (y0 + y1) / 2)
        assert fix.keep_ref(*fix.ref) == pytest.approx(fix.ref)
        # 넓힌 범위는 예전 범위를 품는다
        (a0, a1), (b0, b1) = motion.CHECKED_AREA[arm]
        assert a0 <= x0 and x1 <= a1 and b0 <= y0 and y1 <= b1
    # 12/14 실측 8자리 3mm 안 → Skill 기본값에 켬 (사용자 결정)
    assert all(pk.DEFAULT_SETUPS[a].tip_fix is motion.TIP_FIX[a] for a in motion.TIP_FIX)


def test_repo_fix_matches_the_12_14_readings():
    """맞춘 값이 그날 읽은 눈금을 5mm 안으로 설명하는지 (TIP_FIX 를 잘못 옮겨 적지 않았는지)."""
    seen = {
        "follower_1": [((230, 415), (222, 408)), ((20, 360), (22, 350)), ((150, 320), (150, 320))],
        "follower_2": [
            ((560, 280), (550, 278)),
            ((320, 415), (319, 418)),
            ((450, 330), (440, 335)),
        ],
    }
    for arm, rows in seen.items():
        fix = motion.TIP_FIX[arm]
        for sent, read in rows:
            guess = np.asarray(sent, float) + fix.err(*sent)
            assert np.hypot(*(guess - np.asarray(read, float))) < 5.0, (arm, sent)


def test_tip_fit_reads_probe_logs(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(tip_fit, "LOG_DIR", tmp_path)
    rows = []
    for x, y in [(100, 300), (200, 300), (100, 400), (200, 400), (150, 350)]:
        read = [x + 0.02 * x - 5, y - 0.01 * y + 3]
        rows.append(
            {
                "kind": "probe",
                "arm": "follower_1",
                "target": {"x": x, "y": y, "yaw": 0},
                "mat_read": read,
                "sag_comp": False,
                "down_bias": False,
            }
        )
    # 조건이 다른 회차 · 뺄 점 · 보낸 자리가 다른 회차
    rows.append(
        {
            "kind": "probe",
            "arm": "follower_1",
            "target": {"x": 50, "y": 50, "yaw": 0},
            "mat_read": [0, 0],
            "sag_comp": True,
            "down_bias": False,
        }
    )
    rows.append(
        {
            "kind": "probe",
            "arm": "follower_1",
            "target": {"x": 60, "y": 60, "yaw": 0},
            "mat_read": [0, 0],
            "sag_comp": False,
            "down_bias": True,
        }
    )
    rows.append(
        {
            "kind": "probe",
            "arm": "follower_1",
            "target": {"x": 300, "y": 300, "yaw": 0},
            "mat_read": [0, 0],
            "sag_comp": False,
            "down_bias": False,
        }
    )
    log = tmp_path / "20261214_170000_follower_1.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    data = tip_fit.load("20261214", {("follower_1", 300.0, 300.0)}, grasp_z=None)
    assert len(data["follower_1"]) == 5
    m, c = tip_fit.fit(data["follower_1"])
    assert m == pytest.approx(np.array([[0.02, 0.0], [0.0, -0.01]]), abs=1e-9)
    assert c == pytest.approx([-5.0, 3.0])
    # --tip-fix 로 보낸 자리가 다르면 그 자리를 쓴다
    sent = {
        "kind": "probe",
        "arm": "follower_1",
        "target": {"x": 10, "y": 20, "yaw": 0},
        "sent_xy": [11.0, 22.0],
        "mat_read": [12, 23],
        "sag_comp": False,
        "down_bias": False,
    }
    log.write_text(json.dumps(sent) + "\n", encoding="utf-8")
    got = tip_fit.load("20261214", set(), grasp_z=None)["follower_1"][0][:4]
    assert got == (11.0, 22.0, 12.0, 23.0)


def test_real_tip_adds_the_shift_of_each_pose_and_clamps_outside_the_box():
    """쥔 조각 위치는 자세마다 위치별 몫을 더한다 · 맞춘 네모 밖은 끝 값 (Codex 12/14 F2)."""
    fix = motion.TipFix(m=((0.05, 0.0), (0.0, 0.0)), c=(0.0, 0.0), ref=(150.0, 330.0),
                        box=((100.0, 200.0), (300.0, 400.0)))  # fmt: skip

    def tip(q):
        return np.array([q[0], q[1], 30.0])

    real = motion.real_tip(tip, fix)
    assert real((150.0, 330.0)) == pytest.approx([150.0, 330.0, 30.0])  # ref: 그대로
    assert real((180.0, 330.0))[0] == pytest.approx(180.0 + 0.05 * 30.0)
    assert real((400.0, 330.0))[0] == pytest.approx(400.0 + 0.05 * 50.0)  # x 200 에서 멈춤
    assert motion.real_tip(tip, None) is tip


def test_held_turning_follows_the_shift_of_each_pose():
    fix = motion.TipFix(m=((0.05, 0.0), (0.0, 0.0)), c=(0.0, 0.0), ref=(150.0, 330.0))

    def tip(q):
        return np.array([q[0], q[1], 30.0])

    def frame(_q):
        return np.eye(3)

    corners = [(150.0, 330.0, 0.0), (175.0, 330.0, 0.0)]
    aim = motion.Spot(150.0, 330.0, 0.0)
    low_fixed = motion.held_turning(tip, frame, aim, (0.0, 0.0), corners, fix)[0]
    low_plain = motion.held_turning(tip, frame, aim, (0.0, 0.0), corners)[0]
    grab, there = (150.0, 330.0, 30.0), (250.0, 330.0, 30.0)
    dx = float(np.asarray(low_fixed(grab)(there))[0] - np.asarray(low_plain(grab)(there))[0])
    assert dx == pytest.approx(0.05 * 100.0, abs=0.01)  # B 에서 더 어긋난 만큼 쥔 조각도 옮겨 봄


def test_tip_fit_refuses_points_on_one_line():
    rows = [(x, 300.0, x + 1.0, 302.0, x, 300.0) for x in (100.0, 150.0, 200.0, 250.0)]
    with pytest.raises(ValueError, match="한 줄"):
        tip_fit.fit(rows)


def test_tip_fit_skips_checked_points_and_other_heights(tmp_path, monkeypatch):
    monkeypatch.setattr(tip_fit, "LOG_DIR", tmp_path)

    def row(x, y, **kw):
        return {"kind": "probe", "arm": "follower_1", "target": {"x": x, "y": y, "yaw": 0},
                "mat_read": [x, y], "sag_comp": False, "down_bias": False, "grasp_z": 30.0,
                **kw}  # fmt: skip

    rows = [
        row(100, 300),
        row(200, 300, tip_fix=True, sent_xy=[198, 301]),
        row(150, 350, grasp_z=12.5),
    ]
    (tmp_path / "20261214_1_follower_1.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8"
    )
    assert len(tip_fit.load("20261214", set())["follower_1"]) == 1  # 맞춘 점만, 높이 30 만
    assert len(tip_fit.load("20261214", set(), with_fixed=True)["follower_1"]) == 2
    assert len(tip_fit.load("20261214", set(), grasp_z=None)["follower_1"]) == 2


@pytest.mark.parametrize(
    ("spot", "ok"),
    [
        ((60.0, 265.0, 90.0), False),  # Codex 12/14 F1: 손끝 (24, 272) — 찍지도 집지도 않은 자리
        ((60.0, 340.0, 0.0), True),  # 넓힌 쪽, 손끝으로 찍은 자리 근처
        ((150.0, 320.0, 0.0), True),  # 예전 확인 범위 (집어 본 곳)
    ],
)
def test_repo_fix_refuses_unchecked_tip_spots(spot, ok):
    s = pk.DEFAULT_SETUPS["follower_1"]
    solve = motion.mat_solver("follower_1")

    def axes(q):
        return motion.grip_axes("follower_1", q)

    def aim():
        return motion.aim_grasp(
            solve, axes, motion.Spot(*spot), s.above_mm, None, s.grasp_shift, s.mat_bias, s.tip_fix
        )

    if ok:
        aim()
    else:
        with pytest.raises(ValueError, match="확인한 손끝 자리 밖"):
            aim()
