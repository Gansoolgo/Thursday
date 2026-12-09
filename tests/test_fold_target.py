"""손끝 접힌 자세 → 관절 (app/skills/standby.py fold_target, 12/09 실물 증상).

받침에 누운 자세 (손끝 (637, 489, 높이 3)) 에서 접으면 지금 자세 출발 역기구학이 먼 출발점에서
막혀 "손끝을 (336, 480, 높이 94) 로 보낼 수 없습니다 (남는 거리 134mm)" 가 났다.
그러면 반듯한 자세에서 한 번 더 푼다. 그 해도 plan_fold 의 검사를 그대로 거친다.
실제 FK(app/skills/ik) 와 가짜 reach_pose 로만 본다. 실제 로봇은 움직이지 않는다.
"""

import math

import pytest

from app.skills import motion
from app.skills import pick_place as pk
from app.skills import standby as sb

FOLD = {  # config/hanbang_v2.yaml fold (12/08 실측 손끝)
    "follower_1": [236.6, 472.6, 89.8],
    "follower_2": [336.2, 480.3, 93.7],
}
# 팔 2 가 받침에 누운 자세: 손끝 (637, 489, 3). 여기서 출발하면 예전 코드는 남는 거리 134mm 로 실패
LYING_2 = [-93.8, -99.6, 97.0, 76.0, 39.9, 5.0]
# 같은 누운 손끝의 다른 관절 모양: 다시 풀면 풀리지만 지나는 길 검사에 걸린다 (안전한 거절)
LYING_2_LOW_PATH = [-94.4, 25.3, 19.5, 95.0, 51.1, 5.0]


def _k(arm_id):
    return pk.real_kinematics(arm_id)


def _near(tip, q, xyz, tol=1.0):
    return math.dist([float(v) for v in tip(q)[:3]], xyz) <= tol


def _in_limits(q, limits):
    lo, hi = limits
    return all(lo[i] <= q[i] <= hi[i] for i in range(5))


def test_lying_start_used_to_fail_from_current_pose():
    """전제: 지금 자세 출발 역기구학만으로는 못 푼다 (고치기 전 fold_target 의 동작)."""
    k = _k("follower_2")
    assert _near(k.tip, LYING_2, (637.0, 489.0, 3.0), tol=3.0)
    with pytest.raises(ValueError, match="남는 거리 134mm"):
        motion.reach_pose(k.tip, LYING_2, tuple(FOLD["follower_2"]), k.limits)


def test_lying_start_falls_back_to_plain_seed():
    k = _k("follower_2")
    q = sb.fold_target(k.tip, LYING_2, FOLD["follower_2"], k.limits)
    assert len(q) == 5
    assert _near(k.tip, q, FOLD["follower_2"])
    assert _in_limits(q, k.limits)
    assert q[4] == LYING_2[4]  # roll 없으면 손목은 지금 값 그대로 (0 으로 돌리지 않음)


def test_lying_start_fallback_with_roll_keeps_roll():
    k = _k("follower_2")
    q = sb.fold_target(k.tip, LYING_2, FOLD["follower_2"], k.limits, roll=10.0)
    assert _near(k.tip, q, FOLD["follower_2"])
    assert q[4] == 10.0


def test_lying_start_fallback_plan_passes_existing_checks():
    """다시 푼 해로 plan_fold 가 길을 세운다 (범위 · 받침 거리 · 바닥 · 길 검사 통과)."""
    k = _k("follower_2")
    plan = sb.plan_fold(
        k.tip,
        LYING_2,
        FOLD["follower_2"],
        k.limits,
        env=sb.envelope("follower_2"),
        arm_id="follower_2",
    )
    last = plan.steps[-1]  # close_pct 없음 → 마지막 걸음이 접힌 자세로 가는 걸음
    assert last.kind == "move"
    assert _near(k.tip, last.joints[:5], FOLD["follower_2"])


def test_fallback_solution_still_refused_by_path_check():
    """다시 풀린 해라도 지나는 길이 낮으면 plan_fold 가 그대로 거절한다 (검사는 그대로)."""
    k = _k("follower_2")
    with pytest.raises(ValueError, match="지나는 길"):
        sb.plan_fold(
            k.tip,
            LYING_2_LOW_PATH,
            FOLD["follower_2"],
            k.limits,
            env=sb.envelope("follower_2"),
            arm_id="follower_2",
        )


def test_fallback_leg_into_new_solution_is_checked(monkeypatch):
    """첫 들어 올리기는 통과하고, 들어 올린 자세 → 다시 푼 해 구간에서 길 검사에 걸린다."""
    k = _k("follower_2")
    start = [-48.7, 30.4, 86.5, 57.8, -65.7, 5.0]  # 손끝 (472, 540, 27): 받침 앞 낮은 자세
    with pytest.raises(ValueError):  # 지금 자세 출발로는 못 풂 → 다시 푼 해를 쓴다
        motion.reach_pose(k.tip, start, tuple(FOLD["follower_2"]), k.limits)
    target = sb.fold_target(k.tip, start, FOLD["follower_2"], k.limits)
    legs = []
    real = motion.path_tips

    def spy(tip, a, b, *args, **kw):
        legs.append([float(v) for v in b[:5]])
        return real(tip, a, b, *args, **kw)

    monkeypatch.setattr(motion, "path_tips", spy)
    with pytest.raises(ValueError, match="지나는 길"):
        sb.plan_fold(
            k.tip,
            start,
            FOLD["follower_2"],
            k.limits,
            env=sb.envelope("follower_2"),
            arm_id="follower_2",
        )
    assert len(legs) == 2  # 첫 구간 (그 자리 들어 올리기) 은 통과
    assert legs[-1] == target  # 거절된 구간 = 다시 푼 해로 가는 구간


def test_fallback_refused_if_wrist_would_turn(monkeypatch):
    """roll 없음 + 지금 관절 5 가 팔 범위 밖: 다시 푼 해는 관절 5 를 잘라 손목을 돌린다 → 거절."""
    k = _k("follower_1")  # 팔 1 관절 5 는 -70° 까지
    real = motion.reach_pose
    n = []

    def first_fails(tip, q, goal, limits=motion.JOINT_LIMITS, **kw):
        n.append(1)
        if len(n) == 1:
            raise ValueError("첫 실패")
        return real(tip, q, goal, limits, **kw)

    monkeypatch.setattr(motion, "reach_pose", first_fails)
    start = [-93.8, -99.6, 97.0, 76.0, -76.5, 5.0]
    with pytest.raises(ValueError, match="첫 실패"):
        sb.fold_target(k.tip, start, FOLD["follower_1"], k.limits)
    assert len(n) == 2


@pytest.mark.parametrize("roll", [None, 10.0])
def test_solvable_from_current_pose_returns_same_solution(monkeypatch, roll):
    """지금 자세에서 풀리면 예전과 같은 해 (reach_pose 한 번, 같은 출발점)."""
    k = _k("follower_2")
    start = [80.0, -10.0, 10.0, 80.0, 20.0, 5.0]
    want = motion.reach_pose(
        k.tip, sb.with_roll(start, roll, k.limits), tuple(FOLD["follower_2"]), k.limits
    )
    calls = []
    real = motion.reach_pose

    def spy(tip, q, goal, limits=motion.JOINT_LIMITS, **kw):
        calls.append(list(q))
        return real(tip, q, goal, limits, **kw)

    monkeypatch.setattr(motion, "reach_pose", spy)
    got = sb.fold_target(k.tip, start, FOLD["follower_2"], k.limits, roll)
    assert got == [float(v) for v in want[:5]]
    assert calls == [sb.with_roll(start, roll, k.limits)]


@pytest.mark.parametrize("roll", [None, -30.0])
def test_both_fail_raises_first_error(monkeypatch, roll):
    calls = []

    def fake(tip, q, goal, limits=motion.JOINT_LIMITS, **kw):
        calls.append(list(q))
        raise ValueError("첫 실패" if len(calls) == 1 else "둘째 실패")

    monkeypatch.setattr(motion, "reach_pose", fake)
    start = [-93.8, -99.6, 97.0, 76.0, 39.9, 5.0]
    with pytest.raises(ValueError, match="첫 실패") as e:
        sb.fold_target(lambda q: (0.0, 0.0, 0.0), start, [1.0, 2.0, 3.0], roll=roll)
    assert e.value.__cause__ is None
    wrist = 39.9 if roll is None else roll
    assert calls == [[*start[:4], wrist, 5.0], [0.0, 0.0, 0.0, 90.0, wrist]]


def test_bad_roll_still_rejected_before_solving(monkeypatch):
    """roll 이 관절 5 범위 밖이면 다시 풀기 전에 그대로 거절 (with_roll)."""
    monkeypatch.setattr(
        motion, "reach_pose", lambda *a, **kw: pytest.fail("reach_pose 를 부르면 안 됨")
    )
    k = _k("follower_1")  # 팔 1 관절 5 는 -70° 까지
    with pytest.raises(ValueError, match="관절 5 범위"):
        sb.fold_target(k.tip, LYING_2, FOLD["follower_1"], k.limits, roll=-100.0)


@pytest.mark.parametrize("arm_id", ["follower_1", "follower_2"])
@pytest.mark.parametrize("wrist", [0.0, 40.0])
def test_configured_fold_tips_solve_from_plain_seed(arm_id, wrist):
    """두 팔의 설정 손끝이 고정 출발점 (반듯한 자세) 에서 풀리고 받침 가까이다."""
    k = _k(arm_id)
    plain = [0.0, 0.0, 0.0, 90.0, wrist]
    q = motion.reach_pose(k.tip, plain, tuple(FOLD[arm_id]), k.limits)
    assert _near(k.tip, q, FOLD[arm_id])
    assert _in_limits(q, k.limits)
    assert sb.folded(k.tip, q, arm_id)
