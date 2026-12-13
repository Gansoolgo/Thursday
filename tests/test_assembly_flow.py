# ruff: noqa: F811, F401  (test_brain_v2 · test_assembly 의 fixture 를 가져다 쓴다)
"""조립 흐름 묶음 (docs/intent/grasp-rules-relax.md 결정 3-2 · A3 · 9 · 19): 손 정지 뒤 묻지 않고
이어 가기, 다른 빈 칸에 되돌리기, 무리한 팔만 세우기, 못 쓰는 팔 말하기.

팔은 mock, Skill 은 가짜 (실제 계산은 test_assembly_flow_skill.py).
"""

from __future__ import annotations

import time

import pytest
from test_assembly import LEFT_HAND, two
from test_brain_v2 import hub, wait_until
from test_put_back import GEOM, BackSkills, blocked_left, calls, settle, wss

from app.core import assembly as asm
from app.core import grasp_config
from app.core.types import SkillResult
from app.skills import band_handover as bh
from app.skills import motion

ARM = "follower_1"


class FlowSkills(BackSkills):
    """BackSkills + carry_back (그 자리에서 들어 대기 자리로)."""

    def __init__(self, ok_arms=(ARM,)):
        super().__init__(ok_arms)
        self.carry = lambda arm, held: ("SUCCESS", None, {"stage": "run"})
        self.carried: list[dict] = []

    def make(self, arms):
        f, box = super().make(arms), self

        def carry_back(arm, held, hand_ok=None, others=(), reopen=False):
            box.calls.append(("carry", arm))
            ids = sorted(o.id for o in others)
            box.carried.append({"held": held, "reopen": reopen, "others": ids, "hand": hand_ok})
            t = time.time()
            st, code, obs = box.carry(arm, held)
            return SkillResult(st, code, obs, t, t)

        f.carry_back = carry_back
        return f


def _arm(two, arm_id=ARM):
    return two.arms[two.follower_ids()[arm_id]]


def _cut(two, at, cause="cancel", **more):
    """그 걸음에서 선 결과. cancel 은 손 때문에 그 팔만 세운 것 (두뇌가 부르는 stop_arm)."""
    if cause == "cancel":
        two.stop_arm(ARM, "손")
    obs = {"stage": "run", "run_status": "ESTOP", "run_at": at, "stop_cause": cause}
    obs.update(stop_joints=list(_arm(two).read_joints()), reason="정지", **more)
    return "HOLD", "ESTOP", obs


def _stopped_pick(two, at, cause="cancel", pieces=(("soma_p", "S1"),), sk=None, **more):
    """팔 1 이 P 를 집다가 at 걸음에서 선다. 다음 집기부터는 된다."""
    sk = sk or FlowSkills()
    n = {"i": 0}

    def pick(arm, obj):
        n["i"] += 1
        if n["i"] == 1:
            return _cut(two, at, cause, **more)
        return "SUCCESS", None, {"held": dict(GEOM)}

    sk.pick = pick
    a = _flow(two, sk, wss(*pieces))
    a.start()
    a.tick(True, set())
    return a, sk, settle(a, two)


def _flow(two, sk, ws):
    from test_next_piece import flow

    return flow(two, sk, ws, time.time)


def _see(a, *pieces):
    a.seen["ws"] = wss(*pieces, ts=time.time() + 0.001)


def _go(a, two, *pieces, n=4):
    """새 화면을 보며 몇 바퀴 돈다."""
    said = []
    for _ in range(n):
        time.sleep(0.003)
        _see(a, *pieces)
        said += settle(a, two)
    return said


# ---------------- 손 정지 뒤 이어 가기 (결정 3-2) ----------------
@pytest.mark.parametrize("at", ["A 위 (집게 열기)", "A 로 내려감"])
def test_a_pick_cut_before_the_grip_is_chosen_again_after_the_hand_leaves(two, at):
    a, sk, _ = _stopped_pick(two, at)
    assert a.active and not two.estop and a.holding == {} and a.fails == {}
    _see(a, ("soma_p", "S1"))
    settle(a, two)
    assert len(calls(sk, "pick")) == 1  # 손이 있는 동안은 안 움직인다
    assert two.release_arm(ARM).ok
    said = _go(a, two, ("soma_p", "S1"))
    assert "팔 1은 하던 일을 이어 갈게요." in said and a.take_ask() is None
    assert calls(sk, "carry") == [] and len(calls(sk, "pick")) == 2
    assert a.holding == {ARM: ("soma_p", "soma_p_0")}


def test_if_the_person_took_the_piece_another_one_is_picked(two):
    a, sk, _ = _stopped_pick(two, "A 로 내려감", pieces=(("soma_p", "S1"), ("soma_t", "S2")))
    assert two.release_arm(ARM).ok
    _go(a, two, ("soma_t", "S2"))
    assert calls(sk, "pick")[-1][2] == "soma_t" and a.holding[ARM][0] == "soma_t"


def test_the_frame_from_before_the_hand_left_is_not_used(two):
    a, sk, _ = _stopped_pick(two, "A 로 내려감")
    _see(a, ("soma_p", "S1"))  # 손이 아직 있을 때 찍힘
    time.sleep(0.01)
    assert two.release_arm(ARM).ok
    for _ in range(3):
        settle(a, two)
    assert len(calls(sk, "pick")) == 1


@pytest.mark.parametrize("at", bh.HELD_STEPS)
def test_cut_while_holding_lifts_there_and_then_goes_on(two, at):
    """쥔 채 섰다 → 그 자리에서 들어 대기 자리로 (쥔 모양을 넘김) → 손 위에 건넨다."""
    a, sk, _ = _stopped_pick(two, at, held=dict(GEOM))
    assert a.holding == {ARM: ("soma_p", "soma_p_0")} and a.active
    a.seen["views"] = [dict(LEFT_HAND)]
    settle(a, two)
    assert calls(sk, "give") == [] and calls(sk, "carry") == []
    assert two.release_arm(ARM).ok
    _go(a, two, ("soma_t", "S2"), n=3)
    assert sk.carried[0]["held"] == GEOM and sk.carried[0]["reopen"] is False
    assert sk.carried[0]["others"] == ["soma_t_0"]  # 쥔 조각은 장애물이 아니다
    _go(a, two, ("soma_t", "S2"), n=2)
    assert len(sk.carried) == 1 and a.placed[:1] == ["soma_p"]


def test_cut_while_holding_without_the_grip_shape_stops_everything(two):
    a, _sk, said = _stopped_pick(two, "A 위로 들기")
    assert not a.active and two.estop and "쥔 자세를 모름" in " ".join(said)


def test_cut_while_closing_opens_in_place_then_picks_again(two):
    """쥐었는지 모른다 → 그 자리에서 집게를 열고 들어 돌아온 뒤 다시 집는다."""
    a, sk, _ = _stopped_pick(two, bh.CLOSING_STEP)
    assert a.active and a.holding == {}
    assert two.release_arm(ARM).ok
    _go(a, two, ("soma_p", "S1"), n=5)
    assert [(c["held"], c["reopen"]) for c in sk.carried] == [(None, True)]
    assert [c[0] for c in sk.calls] == ["pick", "carry", "pick"]
    assert a.holding == {ARM: ("soma_p", "soma_p_0")} and not a.reopen and not a.astray


def test_an_arm_lifting_back_waits_for_a_trusted_new_frame(two):
    a, sk, _ = _stopped_pick(two, bh.CLOSING_STEP)
    assert two.release_arm(ARM).ok
    for _ in range(3):
        time.sleep(0.003)
        a.seen["ws"] = wss(("soma_p", "S1"), ts=time.time(), valid=False)
        settle(a, two)
    assert calls(sk, "carry") == [] and a.active


@pytest.mark.parametrize("broken", ["pushed", "torque"])
def test_a_pushed_or_limp_arm_stops_everything(two, broken):
    """3° 넘게 밀렸거나 토크가 꺼졌으면 이어 가지 않는다."""
    a, sk, _ = _stopped_pick(two, "A 위로 들기", held=dict(GEOM))
    arm = _arm(two)
    if broken == "pushed":
        with arm.lock:
            arm._joints[1] += asm.CUT_TOL_DEG + 1.0
    else:
        arm.torque(False)
    assert two.release_arm(ARM).ok
    said = _go(a, two, n=1)
    assert not a.active and two.estop and "멈춘 뒤" in " ".join(said)
    assert calls(sk, "carry") == []


def test_an_all_stop_never_resumes(two):
    sk = FlowSkills()

    def pick(arm, obj):
        two.stop_all()
        return _cut(two, "A 로 내려감", cause="cancel")

    sk.pick = pick
    a = _flow(two, sk, wss(("soma_p", "S1")))
    a.start()
    a.tick(True, set())
    settle(a, two)
    assert not a.active and a.cut == {}


def test_a_put_back_cut_by_a_hand_returns_and_tries_again(two):
    sk = FlowSkills()
    a = blocked_left(two, sk)
    done = sk.put
    sk.put = lambda *_: _cut(two, "A 위", cause="hand", hand_gone="로봇 구역에 손이 보임")
    a.tick(True, set())
    settle(a, two)
    assert a.active and not two.estop and ARM in two.arm_stops and a.holding
    sk.put = done
    assert two.release_arm(ARM).ok
    _go(a, two, ("soma_t", "S2"), n=2)
    assert sk.carried and sk.carried[0]["held"] == GEOM
    said = _go(a, two, ("soma_t", "S2"), n=3)
    assert len(calls(sk, "putback")) == 2 and "P 조각을 집은 자리에 되돌려 놓았어요." in said


def test_unfolding_goes_on_without_a_question(two):
    from test_unfold_resume import _cut_while_unfolding

    world = {"ws": wss(("soma_p", "S1"))}
    a, sk, said, unfolds = _cut_while_unfolding(two, world)
    a.rules = grasp_config.GraspConfig()
    assert two.release_arm(ARM).ok
    for _ in range(3):
        time.sleep(0.003)
        world["ws"] = wss(("soma_p", "S1"), ts=time.time() + 0.001)
        said += settle(a, two)
    assert "팔 1 펴기를 이어 갈게요." in said and unfolds[:2] == [None, ARM]
    assert a.take_ask() is None and not two.estop


def test_with_the_rule_off_a_cut_while_holding_is_the_old_way(two):
    sk = FlowSkills()
    a = _flow(two, sk, wss(("soma_p", "S1")))
    a.rules = grasp_config.GraspConfig(resume_auto=False)
    sk.pick = lambda arm, obj: _cut(two, "A 위로 들기", held=dict(GEOM))
    a.start()
    a.tick(True, set())
    settle(a, two)
    assert a.cut == {} and a.holding == {}


# ---------------- 다른 빈 칸에 되돌리기 (A3) ----------------
def _centers(ws):
    for i, sid in enumerate(sorted(ws["slots"])):
        ws["slots"][sid]["center_mm"] = [100.0 + 10.0 * i, 365.0, 0.0]
    return ws


def test_a_full_home_slot_sends_the_piece_to_the_nearest_empty_one(two):
    sk = FlowSkills()
    ws = _centers(wss(("soma_t", "S2"), ("soma_z", "S1"), ts=2.0))
    a = blocked_left(two, sk, ws_after=ws)
    said = a.tick(True, set())
    said += settle(a, two)
    assert sk.put_at == [(120.0, 365.0)]  # S3 가운데
    assert sk.put_others == [["soma_t_0", "soma_z_0"]]  # 처음 가는 길 — 보이는 것을 모두 본다
    assert any("빈 칸에 되돌려 놓고" in w for w in said)
    assert "P 조각을 빈 S3 칸에 놓았어요." in said and a.holding == {}


def test_the_home_slot_is_still_first(two):
    sk = FlowSkills()
    a = blocked_left(two, sk, ws_after=_centers(wss(("soma_t", "S2"), ts=2.0)))
    a.tick(True, set())
    settle(a, two)
    assert sk.put_at == [None]


def test_the_next_empty_slot_is_tried_when_one_has_no_way(two):
    sk = FlowSkills()
    ws = _centers(wss(("soma_z", "S1"), ("soma_t", "S3"), ts=2.0))
    a = blocked_left(two, sk, ws_after=ws)
    n = {"i": 0}

    def put(arm, held, hand_ok):
        n["i"] += 1
        if n["i"] == 1:
            return "FAILED", "OUT_OF_REACH", {"stage": "plan", "reason": "길 없음"}
        return "SUCCESS", None, {"stage": "run", "released": True}

    sk.put = put
    a.tick(True, set())
    settle(a, two)
    mine = [s for s, x in a.storage_arm.items() if x == ARM]
    if len(mine) >= 4:  # 팔 1 칸에 빈 칸이 둘 이상이면 다음 칸으로
        assert len(sk.put_at) == 2 and a.holding == {}
    else:
        assert len(sk.put_at) == 1 and a.holding


def test_no_empty_slot_keeps_the_piece_held(two):
    sk = FlowSkills()
    a = blocked_left(two, sk)
    mine = sorted(s for s, x in a.storage_arm.items() if x == ARM)
    names = ["soma_t", "soma_z", "soma_l", "soma_a", "soma_b"]
    a.seen["ws"] = _centers(wss(*zip(names, mine, strict=False), ts=2.0))
    said = a.tick(True, set())
    assert calls(sk, "putback") == [] and a.holding and "다른 빈 칸도 없음" in " ".join(said)


# ---------------- 무리한 팔만 세우기 (결정 19) ----------------
def test_an_overloaded_arm_stops_alone_until_a_person_releases_it(two):
    sk = FlowSkills(ok_arms=(ARM, "follower_2"))

    def pick(arm, obj):
        if arm == ARM and len([c for c in sk.calls if c[:2] == ("pick", ARM)]) == 1:
            return _cut(two, "A 로 내려감", cause="load", run_message="2 부하 90%")
        return "SUCCESS", None, {"held": dict(GEOM)}

    sk.pick = pick
    a = _flow(two, sk, wss(("soma_p", "S1"), ("soma_l", "S4")))
    a.start()
    a.tick(True, set())
    said = settle(a, two)
    assert any("팔 1이 무리해서 그 팔만 멈췄어요 (2 부하 90%)" in w for w in said), said
    assert a.active and not two.estop and set(two.arm_stops) == {ARM} == set(two.arm_holds)
    assert a.holding.get("follower_2", ("",))[0] == "soma_l"  # 다른 팔은 일했다
    assert not two.release_arm(ARM).ok  # 손이 비켜도 저절로 풀리지 않는다
    assert two.release_all().ok and two.arm_holds == {} and ARM in two.arm_stops
    assert two.release_arm(ARM).ok
    _go(a, two, ("soma_p", "S1"))
    assert a.holding[ARM][0] == "soma_p"


def test_after_a_person_checked_the_arm_a_moved_arm_goes_on(two):
    a, sk, _ = _stopped_pick(two, "A 로 내려감", cause="load")
    with _arm(two).lock:
        _arm(two)._joints[1] += 20.0  # 사람이 팔을 옮겼다
    two.release_all()
    assert two.release_arm(ARM).ok
    _go(a, two, ("soma_p", "S1"))
    assert a.active and a.holding[ARM][0] == "soma_p"


def test_a_moved_arm_that_may_hold_a_piece_is_not_opened(two):
    """쥐다가 무리해서 선 팔을 사람이 옮겼으면 거기서 집게를 열지 않는다."""
    a, sk, _ = _stopped_pick(two, bh.CLOSING_STEP, cause="load")
    with _arm(two).lock:
        _arm(two)._joints[1] += 20.0
    two.release_all()
    assert two.release_arm(ARM).ok
    _go(a, two, ("soma_p", "S1"), n=1)
    assert calls(sk, "carry") == [] and two.estop and not a.active


@pytest.mark.parametrize(
    ("cause", "more"),
    [("motor", {}), ("guard", {}), ("load", {"stop_failed": "버스 오류"})],
)
def test_other_causes_still_stop_everything(two, cause, more):
    a, _sk, _ = _stopped_pick(two, "A 로 내려감", cause=cause, **more)
    assert two.estop and not a.active and two.arm_holds == {}


@pytest.mark.parametrize("at", bh.HELD_STEPS)
def test_a_piece_held_when_everything_stopped_is_not_forgotten(two, at):
    """쥔 채 실패로 모두 섰다 → 다시 시작하면 빈 팔로 보지 않고 쥔 채 먼저 돌아온다 (R20-F5)."""
    sk = FlowSkills()

    def pick(arm, obj):
        motion.note_grip(_arm(two), motion.GRIP_HELD)
        obs = {"stage": "run", "run_status": "FAILED", "run_at": at, "held": dict(GEOM)}
        return "FAILED", "STATE_INVALID", obs

    sk.pick = pick
    a = _flow(two, sk, wss(("soma_p", "S1"), ("soma_t", "S2")))
    a.start()
    a.tick(True, set())
    settle(a, two)
    assert two.estop and not a.active and a.holding == {ARM: ("soma_p", "soma_p_0")}
    assert two.release_all().ok
    a.start()
    _go(a, two, ("soma_t", "S2"), n=2)
    assert [c["held"] for c in sk.carried] == [GEOM]
    assert len(calls(sk, "pick")) == 1  # 쥔 팔로 또 집지 않는다


def test_a_pick_that_failed_empty_is_not_remembered_as_held(two):
    a, _sk, _ = _stopped_pick(two, "A 위로 들기", cause="motor", held=dict(GEOM))
    assert two.estop and a.holding == {}  # 쥔 것을 확인한 적 없음


def test_with_the_rule_off_a_load_stop_stops_everything(two):
    sk = FlowSkills()
    a = _flow(two, sk, wss(("soma_p", "S1")))
    a.rules = grasp_config.GraspConfig(stop_one_arm=False)
    sk.pick = lambda arm, obj: _cut(two, "A 로 내려감", cause="load")
    a.start()
    a.tick(True, set())
    settle(a, two)
    assert two.estop and not a.active


def test_all_stop_release_also_clears_the_hold(two):
    two.hold_arm(ARM, "부하 90%")
    two.stop_all()
    assert two.release_all().ok and two.arm_holds == {}


# ---------------- 못 쓰는 팔 (결정 9) ----------------
def test_a_held_arm_says_what_the_person_can_do(two):
    a, _sk, _ = _stopped_pick(two, "A 로 내려감", cause="load")
    said = []
    a.waiting = None
    _see(a, ("soma_p", "S1"))
    said += settle(a, two)
    want = "팔 1을 지금 못 써요. P 은 직접 가져가시거나 팔 2 쪽 수납칸에 옮겨 주세요."
    assert len(said) == 1 and want in said[0]
    assert settle(a, two) == []  # 되풀이하지 않는다
