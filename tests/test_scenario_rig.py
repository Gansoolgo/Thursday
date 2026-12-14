"""탐색 장치(tests/scenario/rig.py) 시험 — 작업 1.3.

실제 설정 · 실제 팔 계산 · 가짜 팔. 실제 로봇은 움직이지 않는다.
"""

import pytest

from tests.scenario import invariants as inv
from tests.scenario import rig as rg

pytestmark = pytest.mark.slow  # 실제 IK 를 푼다


def test_rec_arm_records_raw_command_and_clamps_like_servo():
    log = rg.Log()
    arm = rg.RecArm("follower_1", [0, 0, 0, 0, 0, 10], rg.Clock(), log, piece_grip=None)
    arm.step_name = "시험"
    assert arm.move_joints([0, 0, 0, 0, 200.0, 10]) == "SUCCESS"
    assert log.moves[-1].q[4] == 200.0  # 기록은 보낸 값 그대로 (I3 이 본다)
    assert arm.read_joints()[4] == rg.JMAX[4]  # 실제 팔처럼 잘림
    v = inv.check_limits(log.moves, rg.limits(), rg.GRIP_RANGE)
    assert [x.key for x in v] == ["I3:follower_1:손목 돌림"]


def test_rig_starts_folded_and_folded_pose_passes_i1():
    r = rg.Rig()
    for a in rg.ARMS:
        assert r.check_rest(a, "fold") == []


@pytest.mark.parametrize("arm", rg.ARMS)
def test_fold_to_standby_to_fold_keeps_i1_i3(arm):
    r = rg.Rig()
    res = r.go_standby(arm)
    assert res.status == "SUCCESS", res.observations
    assert r.check_rest(arm, "standby") == []
    res = r.go_fold(arm)
    assert res.status == "SUCCESS", res.observations
    assert r.check_rest(arm, "fold") == []
    assert r.check_basic() == []


def test_pick_hold_from_standby_runs_through_checks():
    r = rg.Rig()
    r.set_start("follower_1", "standby")
    piece = rg.storage_piece("S1", "soma_t")
    res = r.pick_hold("follower_1", piece)
    assert res.status == "SUCCESS", res.observations
    assert r.log.moves  # 걸음이 기록됐다
    assert r.check_basic() == []


@pytest.mark.parametrize("chain", ["give", "slot", "fold", "stop", "again", "back"])
def test_sweep_chain_runs_without_rig_error(chain):
    """전수 탐색(axes)이 깨지지 않게 이음마다 한 조합만 돌려 본다 (찾은 것 여부는 보지 않음)."""
    from tests.scenario import axes

    case = next(axes.cases(chains=[chain], pieces=["soma_t"], yaws=[0.0], arms=["follower_1"]))
    out = axes.run(case)
    assert out.error == "", out.error
    assert "# " in axes.report([out])


def test_pick_hold_from_folded_pose_goes_straight_without_unfolding():
    """전제 (결정 4, 12/12): 접힌 자세에서 집기를 시키면 Skill 이 움직이기 전에 접힌 자리 → A 위 →
    집기 길 전체를 계획하고 바로 간다 (대기 자세로 펴지 않음). 예전 (R.3) 에는 출발 범위 밖으로
    거절하고 두뇌가 먼저 폈다 — 그 길은 접힌 자리에서 A 위로 못 갈 때만 남는다
    (test_scenario_flow · test_scenario_stage2 B5 가 그 길을 본다)."""
    r = rg.Rig()
    res = r.pick_hold("follower_1", rg.storage_piece("S1", "soma_t"))
    assert "start_outside" not in res.observations, res.observations
    assert res.status == "SUCCESS", (res.failure_code, res.observations.get("reason"))
    assert r.log.moves  # 펴지 않고 그대로 움직였다
    assert r.check_basic() == []  # I2 바닥 · 상자, I3 관절 범위
