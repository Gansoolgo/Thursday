"""손목이 반대쪽으로 풀리면 그쪽 기준으로 쥐는 점을 다시 계산한다 (결정 15)."""

import numpy as np
import pytest

from app.core import grasp_config
from app.skills import motion

S = motion.Spot(100.0, 300.0, 0.0)
SHIFT = (3.0, -8.0)


def axes(q):
    """손목(5번)이 양수면 고정 손가락이 +y, 음수면 -y 쪽."""
    k = 1.0 if q[4] >= 0 else -1.0
    return np.array([k, 0.0]), np.array([0.0, k])


def plan(up, down):
    g = (50.0,)
    return motion.Plan(
        [
            motion.Step("A 위 (집게 열기)", (0.0, 0.0, 0.0, 0.0, up) + g),
            motion.Step("A 로 내려감", (0.0, 0.0, 0.0, 0.0, down) + g),
        ],
        [],
    )


def first():
    return motion._aim_from(axes, (0.0, 0.0, 0.0, 0.0, 60.0), S, SHIFT, (0.0, 0.0))


def test_same_side_plans_once():
    seen = []
    motion.plan_grasp(axes, lambda a: seen.append(a) or plan(60, 60), first(), S, SHIFT)
    assert len(seen) == 1


def test_turned_wrist_is_aimed_again():
    seen = []

    def make(aim):
        seen.append(aim)
        return plan(60, -60) if len(seen) == 1 else plan(-60, -60)

    got = motion.plan_grasp(axes, make, first(), S, SHIFT)
    assert got.steps[1].joints[4] == -60
    assert len(seen) == 2 and seen[1].seed[4] == -60
    # 밀림이 손목과 함께 뒤집혀 손끝 목표가 조각 가운데의 반대편으로 간다
    for k in ("x", "y"):
        was, now = getattr(seen[0].tip, k), getattr(seen[1].tip, k)
        assert was + now == pytest.approx(2 * getattr(S, k))
    assert seen[0].tip.yaw == seen[1].tip.yaw


@pytest.mark.parametrize("second", [(60, -60), (60, 60), (-60, 60)])
def test_refused_when_the_wrist_would_turn_on_the_way_down(second):
    n = []

    def make(aim):
        n.append(aim)
        return plan(60, -60) if len(n) == 1 else plan(*second)

    with pytest.raises(ValueError, match="반대쪽 해"):
        motion.plan_grasp(axes, make, first(), S, SHIFT)
    assert len(n) == 2


def test_off_is_the_old_refusal(monkeypatch):
    monkeypatch.setattr(grasp_config, "load", lambda: grasp_config.GraspConfig(wrist_again=False))
    n = []
    with pytest.raises(ValueError, match="반대쪽 해"):
        motion.plan_grasp(axes, lambda a: n.append(a) or plan(60, -60), first(), S, SHIFT)
    assert len(n) == 1
