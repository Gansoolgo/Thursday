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


def test_pick_hold_from_folded_pose_is_refused_as_start_outside():
    """전제 (R.3): Skill 은 접힌 자세 출발을 출발 범위 밖으로 거절한다. 그래서 두뇌 · 조립 흐름이
    먼저 펴야 한다 (계획 1-3 R3). 이 시험이 깨지면 R3 설계를 다시 본다."""
    r = rg.Rig()
    res = r.pick_hold("follower_1", rg.storage_piece("S1", "soma_t"))
    assert res.status == "FAILED" and res.failure_code == "OUT_OF_REACH"
    assert "follower_1" in (res.observations.get("start_outside") or {})
    assert r.log.moves == []  # 팔은 움직이지 않았다
