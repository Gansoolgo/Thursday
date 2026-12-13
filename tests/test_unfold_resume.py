# ruff: noqa: F811, F401  (test_brain_v2 · test_assembly 의 fixture 를 가져다 쓴다)
"""B5: 팔을 펴는 중 손이 들어와 그 팔만 섰다가, 손이 빠지면 "팔 N 펴기를 이어 갈까요?" 를 묻고
"응" 이면 대기 자세까지 마저 편 뒤 집는다 (12/10 사용자 결정 — 묻고 이어 펴기).

묻기 전 · 대답 뒤에 본다: 토크가 켜져 있나, 관절이 멈춘 자리 그대로인가 (손이 팔을 밀지 않았나).
기본은 묻지 않고 이어 간다 (결정 3-2, tests/test_assembly_flow.py). 여기는 묻는 쪽(resume_auto 끔).
하나라도 아니면, 또는 "아니" 면 예전처럼 모든 팔을 세우고 조립을 멈춘다 (Codex R3-F5). 길 검사는
이어 펼 때 펴기(dry_run) 가 지금 관절에서 다시 한다. 팔은 가짜 Skill · mock 팔로만.
"""

from __future__ import annotations

import time

import pytest
from test_assembly import OUTSIDE, Skills, flow, folded_once, fresh, settle, two, ws
from test_brain_v2 import hub

from app.core import assembly as asm
from app.core import grasp_config
from app.core.types import SkillResult

CUT = {"unfold": True, "run_status": "ESTOP", "reason": "정지", "stop_cause": "cancel"}

ASK = grasp_config.GraspConfig(resume_auto=False)


def _arm(two, arm_id="follower_1"):
    return two.arms[two.follower_ids()[arm_id]]


def _cut_obs(two, **kw):
    """standby 가 취소로 섰을 때 남기는 관찰 (선 직후 관절 포함). 값이 None 인 칸은 뺀다."""
    obs = dict(CUT, stop_joints=list(_arm(two).read_joints()))
    obs.update(kw)
    return {k: v for k, v in obs.items() if v is not None}


def _cut_while_unfolding(two, world, run_status="ESTOP"):
    """팔 1 이 펴다가 손 정지로 선다 (펴기 명령 일부만 감). 그 뒤 펴기는 넘긴 인자를 적는다."""
    sk = Skills(ok_arms=("follower_1",))
    folded_once(sk)
    a = flow(two, sk, lambda: world["ws"])
    a.rules = ASK
    calls = []

    def unfold(r, arms, w, cancelled, resume=None):
        calls.append(resume)
        if len(calls) > 1:
            return True
        two.stop_arm("follower_1", "손이 로봇 구역에 있음")
        t = time.time()
        return SkillResult("HOLD", "ESTOP", _cut_obs(two, run_status=run_status), t, t)

    a.unfold = unfold
    a.start()
    a.tick(True, set())
    said = settle(a, two)
    return a, sk, said, calls


def _asked(a):
    """조립 흐름이 낸 질문을 두뇌처럼 가져간다 (없으면 None)."""
    return a.take_ask()


def _yes(a, two, world):
    """손이 빠진 뒤 "이어 갈까요?" 에 "응" 하고, 대답 뒤 찍힌 화면을 준다."""
    assert two.release_arm("follower_1").ok
    settle(a, two)
    q = _asked(a)
    assert q is not None and q["prompt"] == "팔 1 펴기를 이어 갈까요?", q
    said = a.answer(q["piece"], True)
    world["ws"] = fresh(("soma_p", "S1"))
    return said


def test_hand_stop_while_unfolding_waits_instead_of_stopping_everything(two):
    world = {"ws": ws(("soma_p", "S1"))}
    a, sk, said, _ = _cut_while_unfolding(two, world)
    assert a.active and not two.estop
    assert said and "손이 비키면 팔 1 펴기를 이어 갈지 여쭐게요" in said[0]
    assert "follower_1" in a.cut and "follower_1" in a.unfolded_at
    assert a.cut["follower_1"]["q"] == list(_arm(two).read_joints())
    settle(a, two)
    assert len(sk.calls) == 1 and _asked(a) is None  # 손이 있는 동안은 묻지도 움직이지도 않는다


@pytest.mark.parametrize("run_status", ["ESTOP", "DONE"])
def test_after_the_hand_leaves_it_asks_and_goes_on_only_after_yes(two, run_status):
    """걸음 사이에 섰든(ESTOP) 명령을 다 보낸 뒤 도착 확인 전에 취소를 봤든(DONE) 같다."""
    world = {"ws": ws(("soma_p", "S1"))}
    a, sk, _said, calls = _cut_while_unfolding(two, world, run_status)
    assert two.release_arm("follower_1").ok
    settle(a, two)
    q = _asked(a)
    assert q is not None and q["kind"] == "unfold" and q["prompt"] == "팔 1 펴기를 이어 갈까요?"
    world["ws"] = fresh(("soma_p", "S1"))
    settle(a, two)
    assert len(calls) == 1 and len(sk.calls) == 1  # 대답 전에는 새 화면이 와도 안 움직인다
    assert a.answer(q["piece"], True) == "알겠어요. 팔 1 펴기를 이어 갈게요."
    settle(a, two)
    assert len(calls) == 1  # 대답 전에 찍힌 화면으로는 안 감
    world["ws"] = fresh(("soma_p", "S1"))
    settle(a, two)
    assert calls == [None, "follower_1"] and len(sk.calls) == 1  # 집기 전에 마저 편다
    settle(a, two)  # 편 결과를 받는다
    assert a.cut == {}  # 다시 움직였다 — 선 자리 기록을 지운다
    world["ws"] = fresh(("soma_p", "S1"))
    settle(a, two)
    said = settle(a, two)  # 집은 결과를 받는다
    assert a.holding["follower_1"][0] == "soma_p", said
    assert a.active and not two.estop


def test_no_stops_everything(two):
    world = {"ws": ws(("soma_p", "S1"))}
    a, sk, _said, calls = _cut_while_unfolding(two, world)
    assert two.release_arm("follower_1").ok
    settle(a, two)
    q = _asked(a)
    said = a.answer(q["piece"], False)
    assert "팔 1 펴기를 이어 가지 않을게요" in said and "모든 팔을 세우고" in said
    assert not a.active and two.estop and len(calls) == 1


def test_a_dropped_question_is_asked_again_later_without_moving(two):
    """두뇌가 질문을 버리면(다른 말 · 다른 질문) 팔은 그대로 두고 잠시 뒤 다시 묻는다."""
    world = {"ws": ws(("soma_p", "S1"))}
    a, sk, _said, calls = _cut_while_unfolding(two, world)
    assert two.release_arm("follower_1").ok
    settle(a, two)
    assert _asked(a) is not None
    a.drop_ask()
    world["ws"] = fresh(("soma_p", "S1"))
    settle(a, two)
    assert _asked(a) is None and len(calls) == 1
    a.clock = lambda: time.time() + asm.CUT_ASK_AGAIN_S + 1.0  # 시간이 지났다
    settle(a, two)
    assert _asked(a) is not None and len(calls) == 1


def test_joints_moved_while_asking_stops_everything_on_yes(two):
    world = {"ws": ws(("soma_p", "S1"))}
    a, sk, _said, calls = _cut_while_unfolding(two, world)
    assert two.release_arm("follower_1").ok
    settle(a, two)
    q = _asked(a)
    arm = _arm(two)
    with arm.lock:
        arm._joints[1] += 10.0  # 묻는 사이 사람이 팔을 밀었다
    said = a.answer(q["piece"], True)
    assert "펴다가 멈춘 뒤 팔이 움직였어요" in said and two.estop and not a.active
    assert len(calls) == 1


def test_joints_moved_while_stopped_stops_everything(two):
    world = {"ws": ws(("soma_p", "S1"))}
    a, sk, _said, _ = _cut_while_unfolding(two, world)
    arm = _arm(two)
    with arm.lock:
        arm._joints[1] += 10.0  # 손이 팔을 밀었다
    assert two.release_arm("follower_1").ok
    world["ws"] = fresh(("soma_p", "S1"))
    said = settle(a, two)
    assert said and "펴다가 멈춘 뒤" in said[0] and not a.active and two.estop
    assert len(sk.calls) == 1


def test_small_joint_noise_is_not_a_move(two):
    world = {"ws": ws(("soma_p", "S1"))}
    a, sk, _said, calls = _cut_while_unfolding(two, world)
    arm = _arm(two)
    with arm.lock:
        arm._joints[1] += 1.0
    _yes(a, two, world)
    settle(a, two)
    assert calls == [None, "follower_1"] and a.active and not two.estop


def test_torque_off_while_stopped_stops_everything(two):
    world = {"ws": ws(("soma_p", "S1"))}
    a, sk, _said, _ = _cut_while_unfolding(two, world)
    _arm(two).torque(False)
    assert two.release_arm("follower_1").ok
    world["ws"] = fresh(("soma_p", "S1"))
    said = settle(a, two)
    assert said and "펴다가 멈춘 뒤" in said[0] and not a.active and two.estop


def test_all_stop_while_unfolding_still_stops_the_assembly(two):
    """■ · "멈춰" (모두 정지) 는 이어 펴지 않는다 — 다시 "조립 시작" 까지."""
    world = {"ws": ws(("soma_p", "S1"))}
    sk = Skills(ok_arms=("follower_1",))
    folded_once(sk)
    a = flow(two, sk, lambda: world["ws"])

    def unfold(r, arms, w, cancelled, resume=None):
        two.stop_all()
        t = time.time()
        return SkillResult("HOLD", "ESTOP", dict(CUT), t, t)

    a.unfold = unfold
    a.start()
    a.tick(True, set())
    settle(a, two)
    assert not a.active and a.cut == {}


def _halts_with(two, obs_kw, code="ESTOP"):
    sk = Skills(ok_arms=("follower_1",))
    folded_once(sk)
    a = flow(two, sk, lambda: ws(("soma_p", "S1")))

    def unfold(r, arms, w, cancelled):
        two.stop_arm("follower_1", "손")
        t = time.time()
        return SkillResult("HOLD", code, _cut_obs(two, **obs_kw), t, t)

    a.unfold = unfold
    a.start()
    a.tick(True, set())
    said = settle(a, two)
    return a, said


@pytest.mark.parametrize(
    "obs_kw",
    [
        {"stop_cause": None},  # 모터 위험 · 길 검사 · 취소 없는 정지 (원인 표시 없음)
        {"stop_failed": "버스 오류"},  # 정지 명령이 안 감
        {"stop_joints": None},  # 선 자리 관절을 모름
    ],
)
def test_only_a_confirmed_cancel_stop_is_resumable(two, obs_kw):
    """Codex B5-F1 · F2: 같은 ESTOP 이라도 취소만으로 선 것이 아니면 예전처럼 모두 세운다."""
    a, said = _halts_with(two, obs_kw)
    assert said and "펴다가 멈췄어요" in said[0] and not a.active and two.estop and a.cut == {}


def test_the_baseline_is_the_joints_at_the_stop_not_at_the_tick(two):
    """Codex B5-F2: 선 직후(Skill) 관절과 비교한다 — 결과를 받기 전에 밀린 팔도 잡는다."""
    world = {"ws": ws(("soma_p", "S1"))}
    sk = Skills(ok_arms=("follower_1",))
    folded_once(sk)
    a = flow(two, sk, lambda: world["ws"])
    arm = _arm(two)

    def unfold(r, arms, w, cancelled):
        two.stop_arm("follower_1", "손")
        obs = _cut_obs(two)
        with arm.lock:
            arm._joints[1] += 10.0  # 결과를 받기 전에 손이 밀었다
        t = time.time()
        return SkillResult("HOLD", "ESTOP", obs, t, t)

    a.unfold = unfold
    a.start()
    a.tick(True, set())
    settle(a, two)
    assert "follower_1" in a.cut
    assert two.release_arm("follower_1").ok
    world["ws"] = fresh(("soma_p", "S1"))
    said = settle(a, two)
    assert said and "펴다가 멈춘 뒤" in said[0] and two.estop


def test_resumed_arm_finishes_unfolding_before_it_picks(two):
    """Codex B5-F3 · B5-NEW1: 반쯤 편 자세가 집는 범위 안이어도(집기 계획이 섬) 펴기를 건너뛰고
    바로 집지 않는다 — "응" 뒤 첫 작업은 대기 자세까지 마저 펴기다."""
    world = {"ws": ws(("soma_p", "S1"))}
    sk = Skills(ok_arms=("follower_1",))
    n = {"pick": 0}

    def pick(arm, obj):
        n["pick"] += 1
        return OUTSIDE if n["pick"] == 1 else "SUCCESS"  # 처음만 접힌 자세 (범위 밖)

    sk.pick = pick
    a = flow(two, sk, lambda: world["ws"])
    a.rules = ASK
    calls = []

    def unfold(r, arms, w, cancelled, resume=None):
        calls.append((r is None, resume))
        if len(calls) == 1:
            two.stop_arm("follower_1", "손")
            t = time.time()
            return SkillResult("HOLD", "ESTOP", _cut_obs(two), t, t)
        return True

    a.unfold = unfold
    a.start()
    a.tick(True, set())
    settle(a, two)
    _yes(a, two, world)
    settle(a, two)
    assert n["pick"] == 1 and calls == [(False, None), (True, "follower_1")]
    settle(a, two)  # 편 결과를 받는다
    world["ws"] = fresh(("soma_p", "S1"))
    settle(a, two)
    said = settle(a, two)
    assert n["pick"] == 2 and a.holding["follower_1"][0] == "soma_p" and a.fails == {}, said


def test_a_frame_taken_before_the_hand_cleared_is_not_used(two):
    """Codex B5-F4: 선 뒤 · 손이 빠지기 전에 찍힌 화면으로는 묻지도 이어 가지도 않는다."""
    world = {"ws": ws(("soma_p", "S1"))}
    a, sk, _said, calls = _cut_while_unfolding(two, world)
    world["ws"] = fresh(("soma_p", "S1"))  # 손이 아직 로봇 구역에 있을 때 찍힘
    settle(a, two)
    _yes(a, two, world)
    settle(a, two)
    assert len(calls) == 2


def test_a_hand_back_near_the_resting_arm_waits_for_a_new_frame_again(two):
    """Codex B5-F4: "응" 뒤 쉬는 팔 가까이 손이 다시 오면(arm_stops 아님, danger 로만 보임) 손이
    빠진 뒤 찍힌 화면을 다시 기다린다."""
    world = {"ws": ws(("soma_p", "S1"))}
    a, sk, _said, calls = _cut_while_unfolding(two, world)
    _yes(a, two, world)
    a.tick(True, {"follower_1"})  # 손이 다시 팔 1 가까이 — 이때 찍힌 화면은 world["ws"]
    assert len(calls) == 1
    settle(a, two)  # 손이 빠짐 → 그 뒤 화면을 기다린다
    assert len(calls) == 1
    world["ws"] = fresh(("soma_p", "S1"))
    settle(a, two)
    assert calls == [None, "follower_1"]


def test_a_retry_cancelled_before_moving_keeps_the_baseline_and_the_yes(two):
    """Codex B5-F5: 이어 가던 작업이 움직이기 전에 다시 서면 선 자리 기록과 "응" 을 그대로 둔다
    (팔이 움직이지 않았다). 움직인 뒤 다시 섰으면 새로 적고 다시 묻는다."""
    world = {"ws": ws(("soma_p", "S1"))}
    a, sk, _said, calls = _cut_while_unfolding(two, world)
    base = dict(a.cut["follower_1"])

    def unfold(r, arms, w, cancelled, resume=None):
        calls.append(resume)
        two.stop_arm("follower_1", "손")
        t = time.time()
        return SkillResult("HOLD", "ESTOP", {"unfold": True, "reason": "정지 — 실행 안 함"}, t, t)

    a.unfold = unfold
    _yes(a, two, world)
    settle(a, two)
    assert calls[-1] == "follower_1"
    assert a.cut["follower_1"]["q"] == base["q"] and a.cut["follower_1"]["state"] == "go"
    assert a.active and not two.estop


def test_restart_forgets_the_cut(two):
    world = {"ws": ws(("soma_p", "S1"))}
    a, _sk, _said, _ = _cut_while_unfolding(two, world)
    a.start()
    assert a.cut == {}


def test_arrival_check_failure_with_a_hand_stop_still_stops_everything(two):
    """도착 확인 실패(STATE_INVALID)는 손 정지가 같이 걸려도 예전처럼 모두 세운다 (R3-F5)."""
    world = {"ws": ws(("soma_p", "S1"))}
    sk = Skills(ok_arms=("follower_1",))
    folded_once(sk)
    a = flow(two, sk, lambda: world["ws"])
    obs = {"unfold": True, "run_status": "DONE", "reason": "끝난 뒤 관절 읽기 실패"}

    def unfold(r, arms, w, cancelled):
        two.stop_arm("follower_1", "손")
        t = time.time()
        return SkillResult("HOLD", "STATE_INVALID", obs, t, t)

    a.unfold = unfold
    a.start()
    a.tick(True, set())
    said = settle(a, two)
    assert said and "펴다가 멈췄어요" in said[0] and not a.active and two.estop and a.cut == {}


def test_an_unknown_hand_moment_waits_for_a_new_frame_again(two):
    """Codex B5-F4 재검토: 손이 어느 팔 쪽인지 모르는 순간(danger 에 None)에도 손이 빠진 뒤
    찍힌 화면을 다시 기다린다 (그 tick 은 일찍 끝나도 기준은 지운다)."""
    world = {"ws": ws(("soma_p", "S1"))}
    a, sk, _said, calls = _cut_while_unfolding(two, world)
    _yes(a, two, world)
    a.tick(True, {None})  # 손 위치를 모름 — 이때 화면은 world["ws"]
    assert a.cut["follower_1"]["clear"] is False
    settle(a, two)
    assert len(calls) == 1
    world["ws"] = fresh(("soma_p", "S1"))
    settle(a, two)
    assert calls == [None, "follower_1"]


def test_an_unanswered_question_keeps_the_arm_still(two):
    """B5-NEW2: 대답이 없으면 질문이 남고 팔은 서 있다 (두뇌 질문에는 시간 제한이 없음)."""
    world = {"ws": ws(("soma_p", "S1"))}
    a, sk, _said, calls = _cut_while_unfolding(two, world)
    assert two.release_arm("follower_1").ok
    settle(a, two)
    assert _asked(a) is not None
    a.clock = lambda: time.time() + 60.0
    for _ in range(3):
        world["ws"] = fresh(("soma_p", "S1"))
        settle(a, two)
    assert len(calls) == 1 and a.cut["follower_1"]["state"] == "asked"
    assert _asked(a) is None  # 같은 질문을 겹쳐 묻지 않는다


def test_yes_unfolds_even_with_no_piece_for_that_arm(two):
    """Codex B5-NEW3: "응" 한 팔 쪽 수납칸에 집을 조각이 없어도 대기 자세까지 마저 편다."""
    world = {"ws": ws(("soma_p", "S1"))}
    a, sk, _said, calls = _cut_while_unfolding(two, world)
    assert two.release_arm("follower_1").ok
    settle(a, two)
    q = _asked(a)
    a.answer(q["piece"], True)
    world["ws"] = fresh()  # 사람이 조각을 치웠다 — 집을 후보가 없다
    settle(a, two)
    assert calls == [None, "follower_1"]
    settle(a, two)
    assert a.cut == {} and len(sk.calls) == 1


def test_the_assembly_does_not_end_with_a_half_unfolded_arm(two):
    """B5-NEW3: 조각을 다 건넸어도 펴다 선 팔이 남아 있으면 마저 편 뒤에 끝낸다."""
    world = {"ws": ws(("soma_p", "S1"))}
    a, sk, _said, calls = _cut_while_unfolding(two, world)
    a._all_given = lambda: True  # 그사이 조각을 다 썼다
    assert two.release_arm("follower_1").ok
    settle(a, two)
    assert a.active
    q = _asked(a)
    a.answer(q["piece"], True)
    world["ws"] = fresh()
    settle(a, two)
    assert calls == [None, "follower_1"] and a.active
    said = settle(a, two)
    assert not a.active and any("조립 끝" in x for x in said), said
