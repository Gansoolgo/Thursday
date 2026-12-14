"""해석적 IK (app/skills/analytic_ik.py) 와 고르는 설정 (config/grasp.yaml `ik`)."""

import numpy as np
import pytest

from app.core import grasp_config
from app.skills import analytic_ik, ik

ARMS = ("follower_1", "follower_2")
SPOT = {"follower_1": (175.0, 325.0), "follower_2": (435.0, 320.0)}


def use(monkeypatch, kind):
    monkeypatch.setattr(grasp_config, "load", lambda: grasp_config.GraspConfig(ik=kind))


def test_repo_config_uses_analytic():
    assert grasp_config.load().ik == "analytic"


@pytest.mark.parametrize("bad", [{"ik": "fast"}, {"ikk": "numeric"}, ["ik"]])
def test_bad_config_is_refused(bad):
    with pytest.raises(ValueError):
        grasp_config.from_dict(bad)


def test_empty_config_is_default():
    assert grasp_config.from_dict(None) == grasp_config.GraspConfig()


@pytest.mark.parametrize("kind", ["analytic", "numeric"])
def test_config_picks_the_solver(monkeypatch, kind):
    use(monkeypatch, kind)
    monkeypatch.setattr(ik, "solve_numeric", lambda *a, **k: "numeric")
    monkeypatch.setattr(analytic_ik, "solve_ik", lambda *a, **k: "analytic")
    assert ik.solve_ik((200.0, 0.0, 50.0), 0.0) == kind


@pytest.mark.parametrize("arm", ARMS)
@pytest.mark.parametrize("yaw", [0.0, 35.0, 90.0, 145.0])
@pytest.mark.parametrize("z", [10.0, 60.0])
def test_answer_reaches_the_target_straight_down(arm, yaw, z):
    """푼 관절을 순기구학에 넣으면 목표 자리 · 방향 · 수직이 나온다. 관절 · 손목 제한 안이다."""
    c = ik.CALIB_MAT[arm]
    p = np.asarray(c.mount.to_base((*SPOT[arm], z)), float)
    y = c.mount.yaw_to_base(yaw)
    r = analytic_ik.solve_ik(p, y, offsets_deg=c.offsets_deg, roll_range_deg=c.roll_range_deg)
    assert r is not None
    m = ik.fk(r.q_deg, offsets_deg=c.offsets_deg)
    assert np.linalg.norm(m[:3, 3] - p) < 0.1
    assert m[2, 2] > np.cos(np.radians(0.1))
    assert abs(ik._wrap180(ik._closing_yaw(m) - y)) < 0.1
    assert np.all(np.asarray(r.q_deg) >= ik.QMIN) and np.all(np.asarray(r.q_deg) <= ik.QMAX)
    assert c.roll_range_deg[0] <= r.q_deg[4] <= c.roll_range_deg[1]


def test_out_of_reach_is_none():
    assert analytic_ik.solve_ik((900.0, 0.0, 50.0), 0.0) is None


@pytest.mark.slow
@pytest.mark.parametrize("arm", ARMS)
@pytest.mark.parametrize("seeded", [False, True])
def test_same_joints_as_numeric(monkeypatch, arm, seeded):
    """두 계산이 같은 손목 쪽 · 같은 관절을 고른다 — 설정으로 되돌려도 팔 자세가 안 바뀐다."""
    got = {}
    for kind in ("analytic", "numeric"):
        use(monkeypatch, kind)
        up = ik.mat_to_joints(arm, *SPOT[arm], 60.0, 35.0)
        seed = up.q_deg if seeded else None
        got[kind] = ik.mat_to_joints(
            arm, *SPOT[arm], 10.0, 35.0, seed_deg=seed, from_folded=seeded
        ).q_deg
    assert np.max(np.abs(np.subtract(got["analytic"], got["numeric"]))) < 0.1


# ---------------- Codex 12/13 ----------------
def _errors(r, target, yaw, tcp=ik.TCP_MM):
    m = ik.fk(r.q_deg, tcp)
    return float(np.linalg.norm(m[:3, 3] - target)), abs(ik._wrap180(ik._closing_yaw(m) - yaw))


def test_an_answer_is_measured_before_it_is_accepted():
    """되풀이가 덜 맞은 채 끝나도 오차를 재서 다듬거나 버린다 (F1, 5.09° 어긋났던 자리)."""
    target, yaw, tcp = (96.82, -2.77, 55.39), 58.69, (50.0, 0.0, -98.1)
    r = ik.solve_ik(target, yaw, tcp_mm=tcp)
    if r is not None:
        pos, turned = _errors(r, target, yaw, tcp)
        assert pos <= 1.0 and turned <= 1.0


def test_the_edge_of_reach_is_still_solved():
    """팔을 거의 다 편 자리도 허용 오차 (1mm · 1°) 안이면 푼다 (F2, 예전 IK 는 풀던 자리)."""
    target = (313.85, 0.0, -42.6)
    r = ik.solve_ik(target, 0.0)
    assert r is not None and max(_errors(r, target, 0.0)) <= 1.0
