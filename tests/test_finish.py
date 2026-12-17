# ruff: noqa: F811, F401  (다른 시험의 fixture 를 가져다 쓴다)
"""[종료] 버튼 (결정 3): 멈추고 → 쥔 것을 놓고 → 접는다.

조립 쪽 (assembly_end) 은 가짜 Skill 로, 두뇌 쪽 (finish) 은 가짜 팔 · 실제 FK 로 본다.
실제 로봇은 움직이지 않는다.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from test_assembly import LEFT_HAND, two
from test_assembly_flow import ARM, FlowSkills, _arm, _centers, _cut, _flow, _see, _stopped_pick
from test_brain_v2 import hub
from test_next_piece import settle
from test_put_back import GEOM, calls, wss

from app.core import finish as fi
from app.core.types import SkillResult
from app.skills import motion
from tests.test_start_end_fold import (
    BOTH,
    SLOT,
    assert_folded,
    both,
    clock,
    connect,
    count_moves,
    make,
    said,
    see,
    view,
    wait_for,
)
from tests.test_start_end_fold import settle as bsettle
from tests.test_start_end_fold import standby_q as _standby_q


# ================ 조립 흐름 쪽 ================
class EndSkills(FlowSkills):
    """FlowSkills + set_down (그 자리에 내려놓기)."""

    def __init__(self):
        super().__init__()
        self.down = lambda arm, held: ("SUCCESS", None, {"stage": "run", "released": True})
        self.downs: list = []

    def make(self, arms):
        f, box = super().make(arms), self

        def set_down(arm, held, hand_ok=None, others=()):
            box.calls.append(("down", arm))
            box.downs.append(
                {"held": held, "hand": hand_ok, "others": sorted(o.id for o in others)}
            )
            t = time.time()
            st, code, obs = box.down(arm, held)
            return SkillResult(st, code, obs, t, t)

        f.set_down = set_down
        return f


def holding(two, sk=None):
    """팔 1 이 P 를 쥐고 기다리는 중."""
    sk = sk or EndSkills()
    a = _flow(two, sk, wss(("soma_p", "S1")))
    a.start()
    a.tick(True, set())
    settle(a, two)
    assert a.holding == {ARM: ("soma_p", "soma_p_0")}
    return a, sk


def turn(a, two, *pieces, n=6, see=True):
    said = []
    for _ in range(n):
        time.sleep(0.003)
        if see:
            _see(a, *pieces)
            a.fresh_wait_s = 0.05
            a.seen["ws"]["timestamp"] = time.time() + 5  # 작업이 시작한 뒤 찍힌 것으로 본다
        said += settle(a, two)
    return said


def test_a_held_piece_goes_back_to_its_slot(two):
    a, sk = holding(two)
    a.begin_end(direct=True)
    assert a.end_busy(ARM) and not a.active
    said = turn(a, two)
    assert len(calls(sk, "putback")) == 1 and calls(sk, "down") == []
    assert a.holding == {} and not a.end_busy(ARM), said
    assert len(calls(sk, "pick")) == 1  # 새로 집지 않는다


def test_without_a_plan_it_says_so_and_sets_down_there(two):
    a, sk = holding(two)
    sk.put = lambda arm, held, ok: ("FAILED", "OUT_OF_REACH", {"stage": "plan", "reason": "길"})
    a.begin_end(direct=True)
    said = turn(a, two)
    assert calls(sk, "down") == [("down", ARM)] and sk.downs[0]["held"] == GEOM
    assert any("그 자리에 천천히 내려놓을게요" in s for s in said), said
    assert a.holding == {} and not a.end_busy(ARM)


def test_when_nothing_works_it_keeps_holding_and_says_why(two):
    a, sk = holding(two)
    bad = ("FAILED", "OUT_OF_REACH", {"stage": "plan", "reason": "아래에 물체"})
    sk.put = lambda arm, held, ok: bad
    sk.down = lambda arm, held: bad
    a.begin_end(direct=True)
    said = turn(a, two)
    assert len(calls(sk, "down")) == 1 and a.holding and ARM in a.end_failed
    assert sum("내려놓지 못했어요" in s for s in said) == 1  # 한 번만 말한다


def test_a_hand_in_the_band_below_holds_the_set_down(two):
    a, sk = holding(two)
    sk.put = lambda arm, held, ok: ("FAILED", "OUT_OF_REACH", {"stage": "plan", "reason": "길"})
    a.begin_end(direct=True)
    a.seen["views"] = [dict(LEFT_HAND)]
    turn(a, two)
    assert calls(sk, "down") == []
    a.seen["views"] = []
    turn(a, two)
    assert len(calls(sk, "down")) == 1
    a.seen["views"] = [dict(LEFT_HAND)]
    assert sk.downs[0]["hand"]() == "작업대에 손이 보임"  # 움직이는 동안에도 본다
    a.seen["views"] = None
    assert sk.downs[0]["hand"]() != ""


@pytest.mark.parametrize(
    ("x", "y", "zone"),
    [(120, 105, "human"), (120, 100, "human"), (301, 180, "handover_band"), (305, 180, "human")],
)
def test_a_hand_the_camera_puts_elsewhere_still_holds_the_set_down(two, x, y, zone):
    """떠 있는 손은 화면 자리가 어긋난다 — 다른 쪽으로 보여도 팔 바로 아래일 수 있다."""
    a, sk = holding(two)
    sk.put = lambda arm, held, ok: ("FAILED", "OUT_OF_REACH", {"stage": "plan", "reason": "길"})
    a.begin_end(direct=True)
    other = "follower_2" if x > 300 else ARM
    a.seen["views"] = [dict(LEFT_HAND, x_mm=float(x), y_mm=float(y), zone=zone, arm=other)]
    turn(a, two)
    assert calls(sk, "down") == []
    a.seen["views"] = []
    turn(a, two)
    assert len(calls(sk, "down")) == 1


def test_an_unreliable_view_just_before_moving_does_not_set_down(two):
    a, sk = holding(two)
    a.begin_end(direct=True)
    a.fresh_wait_s = 0.05
    a.seen["ws"] = wss(valid=False, ts=time.time() + 5)
    assert a._start_set_down(ARM)
    settle(a, two)
    assert calls(sk, "down") == [] and a.holding and not two.estop


def test_nothing_starts_while_a_person_drives_an_arm(two):
    a, sk = holding(two)
    a.begin_end(direct=True)
    two.teleop["2"] = True
    turn(a, two)
    assert calls(sk, "putback") == [] and calls(sk, "down") == []


def test_without_a_table_view_it_does_not_move_and_gives_up(two):
    a, sk = holding(two)
    a.begin_end(direct=True)
    a.seen["ws"] = wss(valid=False)
    turn(a, two, see=False)
    assert not calls(sk, "putback") and not calls(sk, "down")
    t = time.time()
    a.clock = lambda: t + 60
    turn(a, two, see=False)
    assert "작업대" in a.end_failed[ARM] and a.holding


def test_an_arm_stopped_while_holding_lifts_back_first(two):
    """집던 중 종료: 쥔 채 선 팔은 들어 돌아온 뒤 칸에 놓는다."""
    sk = EndSkills()

    def pick(arm, obj):
        a.begin_end(direct=True)
        return _cut(two, "쥔 채 더 들어 올리기", held=dict(GEOM))

    sk.pick = pick
    a = _flow(two, sk, wss(("soma_p", "S1")))
    a.start()
    a.tick(True, set())
    settle(a, two)
    assert a.holding and ARM in a.astray and not calls(sk, "carry")  # 풀리기 전에는 안 움직임
    assert two.release_arm(ARM).ok
    turn(a, two)
    order = [c[0] for c in sk.calls if c[0] in ("carry", "putback")]
    assert order == ["carry", "putback"] and not a.end_busy(ARM)


def test_an_empty_arm_stopped_on_the_way_is_free_at_once(two):
    sk = EndSkills()

    def pick(arm, obj):
        a.begin_end(direct=True)
        return _cut(two, "A 로 내려감")

    sk.pick = pick
    a = _flow(two, sk, wss(("soma_p", "S1")))
    a.start()
    a.tick(True, set())
    settle(a, two)
    assert two.release_arm(ARM).ok
    turn(a, two, ("soma_p", "S1"))
    assert not a.end_busy(ARM) and len(calls(sk, "pick")) == 1 and not calls(sk, "carry")


def test_a_pushed_arm_stops_everything(two):
    a, sk = holding(two)
    a.begin_end(direct=True)
    a.cut[ARM] = {"q": [99.0] * 6, "state": "stopped", "clear": False, "kind": "give",
                  "human": False}  # fmt: skip
    turn(a, two)
    assert two.estop and not calls(sk, "putback")


def test_an_all_stop_ends_it(two):
    a, sk = holding(two)
    a.begin_end(direct=True)
    two.stop_all()
    assert two.release_all().ok
    turn(a, two)
    assert not a.ending and not calls(sk, "putback") and a.holding


def test_something_the_flow_did_not_pick_is_set_down_there(two):
    a, sk = holding(two)
    a._let_go(ARM, "soma_p")
    a.begin_end(direct=True)
    a.end_drop(ARM)
    said = turn(a, two)
    assert sk.downs[0]["held"] is None and not a.end_busy(ARM)
    assert "쥔 것을 그 자리에 내려놓았어요." in said


# ================ 두뇌 쪽 ================
def standby_q(arm_id):
    """대기 자세 · 다 닫힌 빈 집게 (반쯤 닫힌 집게는 쥔 것이 있을 수 있어 접지 않는다)."""
    return [*_standby_q(arm_id)[:5], 5.0]


def test_finish_folds_every_arm_and_stays_quiet_after(make, clock, said):
    b, hub, _ = make(both(standby_q("follower_1"), standby_q("follower_2")), start_fold=False)
    connect(b)
    see(b, clock)
    assert b.finish()["ok"] and b.snapshot()["finishing"]
    for _ in range(4):
        see(b, clock)
        bsettle(b, hub, clock)
    assert_folded(hub, *BOTH)
    assert said[-1] == "팔을 접고 종료했어요." and not b.snapshot()["finishing"]
    assert b.tidy.blocked and not hub.estop


def test_finish_stops_a_running_move_without_the_big_stop(make, clock, said):
    """움직이던 팔을 세우고, 저절로 풀린 뒤 접는다. 사람이 정지를 풀 일이 없다."""
    b, hub, _ = make(both(standby_q("follower_1")), start_fold=False, step_s=0.004)
    connect(b)
    see(b, clock)
    b.offer_fold()
    assert hub.busy()
    assert b.finish()["ok"]
    assert "follower_1" in hub.arm_stops and not hub.estop
    assert wait_for(lambda: not hub.busy())
    for _ in range(b.release_frames + 3):
        see(b, clock, dt=1)
        bsettle(b, hub, clock)
    assert not hub.arm_stops
    assert_folded(hub, *BOTH)
    assert not any("정지를 풀어" in s for s in said), said


def test_finish_while_stopped_asks_to_release_first(make, clock, said):
    b, hub, _ = make(both(standby_q("follower_1")), start_fold=False)
    connect(b)
    see(b, clock)
    b.stop()
    res = b.finish()
    assert not res["ok"] and "정지를 푼 뒤" in res["msg"] and not b.fin.on


def test_the_big_stop_ends_the_finish(make, clock, said):
    b, hub, _ = make(both(standby_q("follower_1")), start_fold=False, step_s=0.004)
    connect(b)
    see(b, clock)
    b.finish()
    see(b, clock)
    b.stop()
    assert wait_for(lambda: not hub.busy())
    see(b, clock)
    assert not b.fin.on and hub.estop
    assert b.release(hub.stop_seq).ok
    sent = count_moves(hub, "follower_1")
    for _ in range(5):
        see(b, clock, dt=2)
    assert sent == []  # 풀어도 저절로 이어 접지 않는다


def test_a_hand_near_the_arm_holds_the_fold(make, clock, said):
    b, hub, _ = make(both(standby_q("follower_1")), start_fold=False)
    connect(b)
    near = view(150, 300, arm="follower_1")
    see(b, clock, near)
    b.finish()
    sent = count_moves(hub, "follower_1")
    for _ in range(4):
        see(b, clock, near, dt=5)
    assert sent == [] and b.fin.on
    assert said.count(fi.WAIT_SAY) == 1
    for _ in range(4):
        see(b, clock, dt=2)
        bsettle(b, hub, clock)
    assert_folded(hub, *BOTH)


def test_commands_wait_while_finishing(make, clock, said):
    b, hub, _ = make(both(standby_q("follower_1")), start_fold=False)
    connect(b)
    near = view(150, 300, arm="follower_1")
    see(b, clock, near)
    b.finish()
    n = len(b.started)
    b.offer_standby("follower_2")
    assert len(b.started) == n and any(fi.BUSY_SAY in s for s in said)


def test_an_overloaded_arm_is_left_for_the_person(make, clock, said):
    b, hub, _ = make(both(standby_q("follower_1"), standby_q("follower_2")), start_fold=False)
    connect(b)
    see(b, clock)
    hub.hold_arm("follower_1", "부하")
    b.finish()
    for _ in range(4):
        see(b, clock)
        bsettle(b, hub, clock)
    assert_folded(hub, "follower_2")
    assert not b.fin.on and "팔 1은 확인해 주세요" in said[-1]
    assert "follower_1" in hub.arm_holds  # 저절로 풀지 않는다


def test_an_arm_holding_something_unknown_is_not_folded(make, clock, said):
    b, hub, _ = make(both(standby_q("follower_1"), standby_q("follower_2")), start_fold=False)
    connect(b)
    see(b, clock)
    motion.note_grip(hub.skill_arms()["follower_1"], motion.GRIP_HELD)
    sent = count_moves(hub, "follower_1")
    b.finish()
    for _ in range(4):
        see(b, clock)
        bsettle(b, hub, clock)
    assert sent == [] and not b.fin.on  # 조립 흐름이 없으면 사람에게 맡긴다
    assert_folded(hub, "follower_2")


def test_a_half_closed_gripper_with_no_record_is_left_for_the_person(make, clock, said):
    """앱을 새로 켜 쥐었는지 적힌 것이 없는데 집게가 반쯤 닫혀 있으면 접지 않는다."""
    q = [*standby_q("follower_1")[:5], 14.0]  # 25mm 조각을 쥐면 12.5~14%
    b, hub, _ = make(both(q, standby_q("follower_2")), start_fold=False)
    connect(b)
    see(b, clock)
    assert motion.grip_state(hub.skill_arms()["follower_1"]) is None
    sent = count_moves(hub, "follower_1")
    b.finish()
    for _ in range(4):
        see(b, clock)
        bsettle(b, hub, clock)
    assert sent == [] and not b.fin.on and any("반쯤 닫혀" in s for s in said)
    assert_folded(hub, "follower_2")


def test_a_fold_still_waiting_is_dropped_when_the_finish_ends(make, clock, said):
    b, _hub, _ = make(both(standby_q("follower_1")), start_fold=False)
    connect(b)
    see(b, clock)
    b.finish()
    b.waiting = {"token": 1}  # 손이 비키길 기다리던 접기
    b.fin._end("그만")
    assert b.waiting is None and not b.fin.on


def test_a_finish_queued_before_a_stop_does_not_start_after_the_release(make, clock, said):
    """줄 서 있는 사이 ■ 정지와 풀기가 지나갔다 (Codex F1)."""
    b, hub, _ = make(both(standby_q("follower_1")), start_fold=False)
    connect(b)
    see(b, clock)
    seen = hub.stop_seq
    b.stop()
    assert b.release(hub.stop_seq).ok
    sent = count_moves(hub, "follower_1")
    res = b.finish(seen)
    see(b, clock)
    assert not res["ok"] and not b.fin.on and sent == []


def test_closing_the_app_drops_the_finish(make, clock, said):
    """끄는 사이 새로 내려놓거나 접지 않는다 (Codex F2)."""
    b, hub, _ = make(both(standby_q("follower_1")), start_fold=False)
    connect(b)
    see(b, clock)
    job = {"cancel": False}
    b.assembly = SimpleNamespace(
        ending=True, jobs={"follower_1": SimpleNamespace(m=job)}, begin_end=lambda **_kw: None
    )
    b.finish()
    b.begin_close()
    assert not b.fin.on and not b.assembly.ending and job["cancel"]
    assert "끄는 중" in b._assembly_guard("follower_1")


def test_a_job_collected_while_finishing_does_not_book_a_fold(make, clock, said):
    """종료가 일부러 남긴 팔을 쉬는 자세 접기가 다시 움직이지 않게 (Codex F3)."""
    b, _hub, _ = make(both(standby_q("follower_1")), start_fold=False)
    connect(b)
    see(b, clock)
    b.finish()
    b._rest_due()
    assert b.rest_since is None
    b.rest_since = clock.t
    b.fin._end("그만")
    assert b.rest_since is None and b.rest_pending is None
    b._rest_due()
    assert b.rest_since is not None  # 종료가 끝난 뒤의 일은 예전처럼


def test_releasing_one_overloaded_arm_does_not_free_another(make, clock, said):
    """사람이 본 팔만 푼다 — 누른 뒤 선 팔은 그대로 (Codex F4)."""
    b, hub, _ = make(both(standby_q("follower_1"), standby_q("follower_2")), start_fold=False)
    connect(b)
    hub.hold_arm("follower_1", "부하")
    seen = list(hub.arm_holds)
    hub.hold_arm("follower_2", "온도")
    r = b.release(hub.stop_seq, holds_seen=seen)
    assert not r.ok and set(hub.arm_holds) == {"follower_1", "follower_2"}
    assert b.release(hub.stop_seq, holds_seen=list(hub.arm_holds)).ok and hub.arm_holds == {}


def test_an_arm_that_stops_while_releasing_everything_stays_stopped(make, clock, said, monkeypatch):
    """모두 정지를 푸는 확인과 지우기 사이에 선 팔도 지우지 않는다."""
    b, hub, _ = make(both(standby_q("follower_1"), standby_q("follower_2")), start_fold=False)
    connect(b)
    hub.hold_arm("follower_1", "부하")
    hub.stop_all()
    seen, busy = list(hub.arm_holds), hub._busy

    def late():
        hub.hold_arm("follower_2", "온도")
        return busy()

    monkeypatch.setattr(hub, "_busy", late)
    assert not hub.release_all(hub.stop_seq, seen).ok
    assert hub.estop and set(hub.arm_holds) == {"follower_1", "follower_2"}


def test_a_twin_that_takes_the_held_id_is_still_an_obstacle(two):
    """집은 조각이 화면에서 사라지면 같은 종류 옆 물체가 그 번호를 받는다 (Codex F5)."""
    a, _sk = holding(two)
    twin = a._objects(wss(("soma_p", "S1")))[0]
    assert a._not_held([twin], ARM) == []  # 집을 때 옆에 없었다 — 쥔 조각으로 본다
    a.pick_scene["soma_p"] = [twin]
    assert a._not_held([twin], ARM) == [twin]


@pytest.mark.parametrize("flag", ["quit", "cancel"])
def test_closing_the_app_stops_a_move_between_steps(two, flag):
    """앱을 닫으면 내려놓던 팔도 다음 걸음을 보내지 않고 선다 (R20-F11).

    cancel 만으로는 서지 않는다: 두 팔 작업에서 한 팔만 세웠을 때 다른 팔이 잠기면 풀 사람이 없다.
    """
    arm, sent, got = _arm(two), [], {}

    def work(cancelled, arms):
        def more():  # 걸음마다 한 번
            sent.append(1)
            if len(sent) == 3:
                got["m"][flag] = True
            return False

        q = list(arm.read_joints())
        got["r"] = arms[ARM].move_joints([q[0] + 60.0, *q[1:]], 20, more)
        got["again"] = arms[ARM].move_joints(q, 20)
        return SkillResult("HOLD", "ESTOP", {}, 0.0, 1.0)

    gate = []
    st, m = two.start_job(
        "내려놓기",
        lambda c, arms: [time.sleep(0.05), work(c, arms)][1],
        pick=two.skill_arms,
        heartbeat_s=None,
        guard=lambda: gate.append(1) or None,
        arms={ARM},
    )
    got["m"] = m
    assert st == "STARTED"
    end = time.time() + 5
    while not m["done"] and time.time() < end:
        time.sleep(0.01)
    want = "ESTOP" if flag == "quit" else "SUCCESS"
    assert m["error"] is None and got["r"] == want and got["again"] == want
    assert arm.stopped is (flag == "quit") and (len(sent) == 3) is (flag == "quit")


def test_closing_while_setting_down_marks_the_job(two):
    a, _sk = holding(two)
    a.ending, job = True, SimpleNamespace(m={"cancel": False, "quit": False})
    a.jobs[ARM] = job
    f = SimpleNamespace(b=SimpleNamespace(assembly=a), on=True, _off=lambda *_a, **_k: None)
    fi.Finish.close(f)
    assert job.m["quit"] and job.m["cancel"]


def test_put_back_does_not_recheck_a_neighbour_whose_angle_was_only_unknown_before():
    """12/16 S4: 집을 때 방향 모름 (넉넉하게 봄) → 지금 방향이 읽혀도 같은 자리면 그대로 본다."""
    from types import SimpleNamespace as NS

    from app.core.assembly import Assembly

    before = [NS(cls="soma_b", pose_mm=(391.5, 298.1, 25.0), yaw_deg=None)]
    now = NS(cls="soma_b", pose_mm=(391.8, 296.1, 25.0), yaw_deg=-177.5)
    assert Assembly._changed([now], before) == []
    # 거꾸로 (전엔 방향을 알았는데 지금 모름) · 움직임 · 돌아감은 다시 본다
    lost = NS(cls="soma_b", pose_mm=(391.8, 296.1, 25.0), yaw_deg=None)
    known = [NS(cls="soma_b", pose_mm=(391.5, 298.1, 25.0), yaw_deg=0.0)]
    assert Assembly._changed([lost], known) == [lost]
    moved = NS(cls="soma_b", pose_mm=(410.0, 298.1, 25.0), yaw_deg=-177.5)
    assert Assembly._changed([moved], before) == [moved]
    turned = NS(cls="soma_b", pose_mm=(391.5, 298.1, 25.0), yaw_deg=30.0)
    assert Assembly._changed([turned], known) == [turned]
