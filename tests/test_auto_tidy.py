# ruff: noqa: F811, F401  (test_brain_v2 의 fixture 를 가져다 쓴다)
"""자동 정리 (12/11 결정 #29): 칸 밖 조각이 놓이고 로봇 쪽에 손이 5초 없으면 묻지 않고 정리.

움직이는 길은 맡긴 정리와 같다 (tests/test_errand_brain.py 가 본다). 여기서는 언제 시작하고 · 언제
나서지 않고 · 무엇을 그대로 두는지 본다. 가짜 부품으로 — 실제 팔은 움직이지 않는다.
"""

import dataclasses
import threading
import time

import pytest
from test_brain_v2 import HAND, Gives, _zones, clock, hub, make, said, voice, wait_until, world
from test_errand_brain import ERRAND, _beat, _hand_stops_first_step, _layout, _until_step
from test_optimize_layout_skill import _world

from app.core import brain as br
from app.core import config_v2 as cv
from app.core import errand as er
from app.core import layout as lo
from app.core.types import SkillResult
from app.skills import motion
from app.skills import optimize_layout as ol

SAY = br.Brain.TIDY_SAY


def obj(oid, x=180.0, y=300.0, slot=None):
    return {"id": oid, "slot_id": slot, "pose_mm": [x, y, 0.0], "yaw_deg": 0.0}


def hand(zone, arm=None, over=None):
    return {"x_mm": 180.0, "y_mm": 300.0, "zone": zone, "arm": arm, "handover_arm": over}


ROBOT, BAND, HUMAN = hand("robot", "follower_1"), hand("handover_band"), hand("human")


@pytest.fixture
def tb(hub, world, clock, said):
    _layout(world, [("soma_t_0", "S1"), ("soma_l_0", "S2")])
    world.ws = dict(world.ws, objects=[obj("soma_t_0"), obj("soma_l_0", 220.0)])
    b = make(hub, world, clock, said, confirm_commands=False, auto_tidy_s=5)
    b.cfg = dataclasses.replace(b.cfg, heartbeat_s=None)  # 화면 신호 없는 시험
    empty(hub)
    return b


def empty(hub, state=motion.GRIP_EMPTY):
    for arm in hub.skill_arms().values():
        motion.note_grip(arm, state)


def ids(world):
    return [c[0]["args"]["object_id"] for c in world.run_calls]


def visit(b, hub, world, clock, view=ROBOT):
    """손이 한 번 다녀간다."""
    _zones(b, view)
    _beat(b, hub, world, clock, hands=[HAND])


# ---------------- 시작 ----------------
def test_tidies_by_itself_after_five_quiet_seconds(tb, hub, world, clock, said):
    _beat(tb, hub, world, clock, n=10)  # 5초 — 처음 본 때부터 4.5초
    assert world.run_calls == [] and SAY not in said
    _beat(tb, hub, world, clock, n=14)
    assert said[0] == SAY and tb.question is None  # 먼저 말하고, 묻지 않는다
    assert ids(world) == ["soma_t_0", "soma_l_0"]
    assert "T 조각 · L 조각을 칸에 정리했어요" in said[-1]
    n = len(said)
    _beat(tb, hub, world, clock, n=40)
    assert len(world.run_calls) == 2 and len(said) == n  # 되풀이하지 않는다


def test_off_by_default(hub, world, clock, said):
    assert cv.from_dict(None).auto_tidy_s is None and cv.load().auto_tidy_s == 5
    _layout(world, [("soma_t_0", "S1")])
    b = make(hub, world, clock, said)
    b.cfg = dataclasses.replace(b.cfg, heartbeat_s=None)
    _beat(b, hub, world, clock, n=40)
    assert world.run_calls == [] and said == []
    with pytest.raises(ValueError, match="auto_tidy_s"):
        cv.from_dict({"auto_tidy_s": 0})


@pytest.mark.parametrize("view", [ROBOT, BAND, hand("human", over="follower_1"), hand("??")])
def test_a_hand_on_the_robot_side_restarts_the_count(tb, hub, world, clock, said, view):
    _beat(tb, hub, world, clock, n=9)
    visit(tb, hub, world, clock, view)
    _beat(tb, hub, world, clock, n=10)
    assert SAY not in said
    _beat(tb, hub, world, clock, n=2)
    assert SAY in said


def test_human_zone_hand_is_ignored(tb, hub, world, clock, said):
    _zones(tb, HUMAN)
    _beat(tb, hub, world, clock, hands=[HAND], n=24)
    assert ids(world) == ["soma_t_0", "soma_l_0"]


def test_a_moving_table_restarts_the_count(tb, hub, world, clock, said):
    for i in range(24):  # 조각이 계속 옮겨진다
        world.ws = dict(world.ws, objects=[obj("soma_t_0", 180.0 + 10 * (i // 4))])
        _beat(tb, hub, world, clock)
    assert SAY not in said


def test_nothing_to_tidy_stays_quiet(tb, hub, world, clock, said):
    world.moved.update({"soma_t_0", "soma_l_0"})  # 모두 칸 안
    _beat(tb, hub, world, clock, n=30)
    assert world.run_calls == [] and said == [] and tb.errand is None


def test_the_real_layout_moves_only_the_loose_piece(tb, hub, world, clock, said, monkeypatch):
    """실제 정리 계산 (optimize_layout) 으로: 칸 밖 L 만 팔 1 쪽 빈칸으로. 칸 안 조각은 그대로."""
    world.ws = _world({"soma_l": (180.0, 300.0), "soma_z": "S1"})
    world.layout.propose = ol.propose
    _beat(tb, hub, world, clock, n=14)
    assert [(c[0]["args"]["object_id"], c[0]["args"]["slot_id"][0]) for c in world.run_calls] == [
        ("soma_l", "S")
    ]


# ---------------- 나서지 않는 때 ----------------
class Asm(Gives):
    active = True
    done_count = 0

    def band_arms(self):
        return set()

    def take_ask(self):
        return None

    def held_ids(self):
        return {}


def test_not_during_assembly_but_after_it_is_done(tb, hub, world, clock, said):
    tb.assembly = Asm()
    _beat(tb, hub, world, clock, n=24)
    assert SAY not in said and world.run_calls == []
    tb.assembly.active, tb.assembly.done_count = False, 1  # 잘 끝남
    _beat(tb, hub, world, clock, n=24)
    assert ids(world) == ["soma_t_0", "soma_l_0"]


def test_not_after_a_dropped_assembly_until_a_hand_visits(tb, hub, world, clock, said):
    tb.assembly = Asm()
    _beat(tb, hub, world, clock)
    tb.assembly.active = False  # 중간에 그만둠
    _beat(tb, hub, world, clock, n=24)
    assert SAY not in said
    visit(tb, hub, world, clock)
    _beat(tb, hub, world, clock, n=13)
    assert SAY in said


def test_not_after_a_stop_until_a_hand_visits(tb, hub, world, clock, said):
    """■ 를 풀었다고 저절로 움직이지 않는다 — 푼 뒤 로봇 쪽에 손이 다녀가야 다시 센다."""
    _beat(tb, hub, world, clock, n=4)
    hub.stop_all()
    visit(tb, hub, world, clock)  # 정지 중의 손은 안 친다
    assert hub.release_all().ok
    empty(hub)
    _beat(tb, hub, world, clock, n=24)
    assert SAY not in said and world.run_calls == []
    visit(tb, hub, world, clock)
    _beat(tb, hub, world, clock, n=13)
    assert SAY in said


def test_stop_during_the_tidy_ends_it(tb, hub, world, clock, said):
    _beat(tb, hub, world, clock, n=11)
    assert SAY in said and tb.errand is not None
    voice(tb, "멈춰", clock)
    assert hub.release_all().ok
    _beat(tb, hub, world, clock, n=24)
    assert world.run_calls == [] and tb.errand is None


def test_not_after_a_failed_job_until_a_hand_visits(tb, hub, world, clock, said):
    """시킨 일이 실패하면 로봇이 먼저 나서지 않는다 (실패하면 그 자리)."""
    good = tb.parts.run_steps
    t = time.time()
    bad = SkillResult("FAILED", "PLACE_MISMATCH", {"reason": "칸 밖"}, t, t)
    tb.parts = dataclasses.replace(tb.parts, run_steps=lambda *a: [bad])
    voice(tb, "T 조각을 S3 칸에 놔 줘", clock)
    _beat(tb, hub, world, clock)
    tb.parts = dataclasses.replace(tb.parts, run_steps=good)
    _beat(tb, hub, world, clock, n=24)
    assert SAY not in said
    visit(tb, hub, world, clock)
    _beat(tb, hub, world, clock, n=13)
    assert SAY in said


def test_a_hand_visit_is_not_enough_when_the_grip_is_unknown(tb, hub, world, clock, said):
    """멈춘 팔이 조각을 쥐었을지 모르면 손이 다녀가도 나서지 않는다 (집게를 열면 떨어뜨린다)."""
    hub.stop_all()
    _beat(tb, hub, world, clock)
    assert hub.release_all().ok
    empty(hub, None)
    visit(tb, hub, world, clock)
    _beat(tb, hub, world, clock, n=24)
    assert SAY not in said
    voice(tb, "T 조각을 S3 칸에 놔 줘", clock)  # 시킨 일이 잘 끝나면 빈 집게다
    _beat(tb, hub, world, clock)
    _beat(tb, hub, world, clock, n=13)
    assert SAY in said


def torque_off_on(hub):
    assert hub.set_torque("follower_a", False, confirmed=True).ok
    assert hub.set_torque("follower_a", True).ok


@pytest.mark.parametrize("known", [True, False])  # 앱을 막 켜 집게를 모를 때도
@pytest.mark.parametrize("how", ["held", "torque", "reconnect", "teleop"])
def test_not_when_someone_may_have_used_the_arm(tb, hub, world, clock, said, how, known):
    if not known:
        empty(hub, None)
    _beat(tb, hub, world, clock, n=3)
    if how == "held":
        empty(hub, motion.GRIP_HELD)
    elif how == "torque":  # 껐다 켬 — 그사이 사람이 손으로 조각을 물렸을 수 있다
        torque_off_on(hub)
    elif how == "reconnect":
        assert hub.disconnect_arm("follower_a").ok
        assert hub.connect_arm("follower_a", "P1").ok
    else:
        hub.teleop["a"] = True
        _beat(tb, hub, world, clock)
        hub.teleop["a"] = False
    _beat(tb, hub, world, clock, n=24)
    assert SAY not in said and world.run_calls == []


def test_torque_off_is_seen_before_starting(tb, hub, world, clock, said):
    next(iter(hub.skill_arms().values())).torque(False)  # hub 를 거치지 않고 꺼짐
    _beat(tb, hub, world, clock, n=24)
    assert SAY not in said and tb.tidy.blocked


def test_not_while_a_question_is_open_or_closing(tb, hub, world, clock, said):
    tb.question = tb._new_q("plan", "할까요?", text="시험", plan=None, lat={})
    _beat(tb, hub, world, clock, n=24)
    assert SAY not in said
    tb.question = None
    tb.begin_close()
    _beat(tb, hub, world, clock, n=24)
    assert SAY not in said


def test_not_without_the_screen_or_with_a_bad_calibration(tb, hub, world, clock, said):
    tb.cfg = dataclasses.replace(tb.cfg, heartbeat_s=3.0)
    _beat(tb, hub, world, clock, n=24)
    assert SAY not in said  # 화면 신호가 없다
    tb.beat()
    tb._calib_block = lambda: "틀어짐"
    _beat(tb, hub, world, clock, n=12)
    assert SAY not in said
    tb._calib_block = lambda: None
    tb.beat()
    _beat(tb, hub, world, clock, n=12)
    assert SAY in said


# ---------------- 말하고 움직이기 ----------------
class Voice:
    busy, say_failures, say_cuts = True, 0, 0

    def mouth_busy(self):
        return self.busy


def test_moves_only_after_the_words_are_out(tb, hub, world, clock, said):
    tb.voice = Voice()
    _beat(tb, hub, world, clock, n=18)
    assert SAY in said and world.run_calls == []
    tb.voice.busy = False
    _beat(tb, hub, world, clock, n=4)
    assert len(world.run_calls) == 1


def test_does_not_move_when_the_words_could_not_be_spoken(tb, hub, world, clock, said):
    tb.voice = Voice()
    _beat(tb, hub, world, clock, n=11)
    assert SAY in said
    tb.voice.busy, tb.voice.say_failures = False, 1
    _beat(tb, hub, world, clock, n=24)
    assert world.run_calls == [] and said.count(SAY) == 1


def test_a_hand_right_after_the_words_cancels_and_counts_again(tb, hub, world, clock, said):
    _beat(tb, hub, world, clock, n=11)
    assert said == [SAY]
    visit(tb, hub, world, clock)
    assert tb.errand is None and world.run_calls == []
    _beat(tb, hub, world, clock, n=10)
    assert said == [SAY]  # 다시 5초
    _beat(tb, hub, world, clock, n=14)
    assert said.count(SAY) == 2 and ids(world) == ["soma_t_0", "soma_l_0"]


@pytest.fixture
def telling(tb, hub, world, clock, said):
    """정리한다고 말하는 중 (아직 안 움직임)."""
    tb.voice = Voice()
    _beat(tb, hub, world, clock, n=12)
    assert said == [SAY] and tb.errand is not None
    return tb


@pytest.mark.parametrize("view", [ROBOT, BAND])
def test_a_hand_while_telling_counts_again_even_if_it_left(telling, hub, world, clock, said, view):
    """말하는 동안 손이 다녀갔으면 말이 끝났을 때 손이 없어도 5초를 다시 센다 (R17-F1 · F2)."""
    visit(telling, hub, world, clock, view)
    telling.voice.busy = False
    _beat(telling, hub, world, clock, n=10)
    assert world.run_calls == [] and said == [SAY]
    _beat(telling, hub, world, clock, n=14)
    assert said.count(SAY) == 2 and len(world.run_calls) == 2


def test_a_band_hand_is_seen_right_before_the_arm_starts(telling, hub, world, clock, said):
    """계산하는 사이 건넴 띠에 들어온 손도 hub 잠금 안 마지막 검사가 본다 (R17-F1)."""
    p = {"errand": telling.errand}
    assert telling._start_guard(p, set(), [])() is None
    _zones(telling, BAND)
    telling.eyes([HAND], t=clock.t)
    assert telling._start_guard(p, set(), [])() is not None


def test_a_gap_in_hand_sensing_counts_again(telling, hub, world, clock, said):
    clock.t += 5.0  # 손 감지가 4초 넘게 끊겼다 돌아옴
    telling.voice.busy = False
    _beat(telling, hub, world, clock, n=10)
    assert world.run_calls == []
    _beat(telling, hub, world, clock, n=14)
    assert len(world.run_calls) == 2


def test_the_screen_going_off_while_telling_stops_it(tb, hub, world, clock, said):
    """말하는 사이 화면이 끊기면 출발하지 않는다. 돌아오면 다시 세고 다시 말한다 (R17-F3)."""
    tb.cfg = dataclasses.replace(tb.cfg, heartbeat_s=3.0)
    tb.voice = Voice()
    tb.beat()
    _beat(tb, hub, world, clock, n=12)
    assert said == [SAY]
    hub.last_beat -= 10
    tb.voice.busy = False
    _beat(tb, hub, world, clock, n=24)
    assert world.run_calls == [] and tb.errand is None
    tb.beat()
    _beat(tb, hub, world, clock, n=13)
    assert said.count(SAY) == 2


@pytest.mark.parametrize("known", [True, False])
def test_torque_toggled_while_telling_blocks_it(telling, hub, world, clock, said, known):
    """말하는 사이 토크를 껐다 켜면 (사람이 팔을 만짐) 출발하지 않는다 (R17-F4)."""
    if not known:
        empty(hub, None)
    p = {"errand": telling.errand}
    torque_off_on(hub)
    assert telling._start_guard(p, set(), [])() is not None
    telling.voice.busy = False
    _beat(telling, hub, world, clock, n=24)
    assert world.run_calls == [] and telling.tidy.blocked


def test_words_cut_by_the_person_are_told_again(telling, hub, world, clock, said):
    """호출어로 말이 끊기고 시킨 말은 없었다 — 다 말하지 않았으니 다시 세고 다시 말한다 (R17-F6)."""
    telling.voice.busy, telling.voice.say_cuts = False, 1
    _beat(telling, hub, world, clock, n=9)
    assert world.run_calls == [] and said == [SAY]
    _beat(telling, hub, world, clock, n=16)
    assert said.count(SAY) == 2 and len(world.run_calls) == 2


def test_bad_calibration_while_telling_does_not_give_up_the_piece(telling, hub, world, clock, said):
    """보정 때문에 못 움직인 조각은 옮겨 본 것이 아니다 — 맞추면 다시 한다 (R17-F10)."""
    telling._calib_block = lambda: "틀어짐"
    telling.voice.busy = False
    _beat(telling, hub, world, clock, n=12)
    assert world.run_calls == [] and telling.tidy.off == {}
    telling._calib_block = lambda: None
    _beat(telling, hub, world, clock, n=24)
    assert ids(world) == ["soma_t_0", "soma_l_0"]


# ---------------- 중간에 바뀌는 일 ----------------
def test_hand_stop_goes_on_after_the_hand_leaves(tb, hub, world, clock, said):
    """옮기러 가는 중 손 → 그 팔 멈춤 → 손이 비키고 5초 뒤 작업대를 다시 보고 이어 간다."""
    _beat(tb, hub, world, clock, n=11)
    _hand_stops_first_step(tb, hub, world, clock, tell=None)
    _beat(tb, hub, world, clock, n=24)
    assert len(world.run_calls) == 3 and "정리했어요" in said[-1]


@pytest.mark.parametrize(
    "run, held",
    [("NOT_RELEASED", True), ("GRIP_BLOCKED", True), ("MISSED", True), ("DONE", False)],
)
def test_no_next_piece_when_the_grip_may_hold_one(tb, hub, world, clock, said, run, held):
    """집게가 조각을 못 놓았을 수 있으면 다음 조각으로 가지 않는다 (R17-F5)."""
    plain, t = world.run_steps, time.time()
    bad = SkillResult(
        "FAILED", "PLACE_MISMATCH", {"run_status": run, "run_at": "B 에서 놓기"}, t, t
    )

    def run_steps(*a):
        out = plain(*a)
        return [bad] if len(world.run_calls) == 1 else out

    tb.parts = dataclasses.replace(tb.parts, run_steps=run_steps)
    _beat(tb, hub, world, clock, n=30)
    assert len(world.run_calls) == (1 if held else 2) and tb.tidy.blocked is held
    assert any("쥔 채 멈춰서" in s for s in said) is held


def test_closing_the_app_stops_a_tidy_that_already_started(tb, hub, world, clock, said):
    """시작 검사를 지난 정리도 앱을 끄면 다음 걸음 전에 멈춘다 (R17-F7)."""
    go = _slow_first_step(tb, world)
    _beat(tb, hub, world, clock, n=11)
    _until_step(tb, hub, world, clock)
    m = tb.job["m"]
    assert not m.get("cancel")
    tb.begin_close()
    assert m["cancel"] is True
    go.set()
    assert wait_until(lambda: not hub.busy())


def test_stopped_while_maybe_holding_tells_and_stays(tb, hub, world, clock, said):
    _beat(tb, hub, world, clock, n=11)
    _hand_stops_first_step(tb, hub, world, clock, {"run_at": "B 로 옮김"}, tell=None)
    assert any("쥔 채 멈춰서" in s for s in said)
    n = len(world.run_calls)
    _beat(tb, hub, world, clock, n=24)
    assert len(world.run_calls) == n and tb.tidy.blocked


def test_words_end_it_and_the_rest_is_left_alone(tb, hub, world, clock, said):
    """정리 중 다른 말을 하면 그만두고, 남은 조각은 사람이 옮기거나 시킨 일이 끝날 때까지 둔다."""
    for _ in range(40):
        if world.run_calls:
            break
        _beat(tb, hub, world, clock)
    assert ids(world) == ["soma_t_0"]
    world.reject_if = lambda ws: True  # 할 일이 아닌 말
    voice(tb, "정리하지 마", clock)
    world.reject_if = lambda ws: False
    _beat(tb, hub, world, clock, n=30)
    assert ids(world) == ["soma_t_0"] and not any("정리했어요" in s for s in said)
    visit(tb, hub, world, clock)
    _beat(tb, hub, world, clock, n=24)
    assert ids(world) == ["soma_t_0"]  # 손이 다녀가도 그 조각은 그대로 있으니 둔다
    world.ws = dict(world.ws, objects=[obj("soma_l_0", 150.0)])  # 사람이 옮겼다
    _beat(tb, hub, world, clock, n=24)
    assert ids(world) == ["soma_t_0", "soma_l_0"]


def _slow_first_step(tb, world, status="SUCCESS"):
    """첫 단계가 go 를 켤 때까지 도는 가짜."""
    plain, go = world.run_steps, threading.Event()

    def run_steps(steps, ws, arms, cancelled):
        first = not world.run_calls
        out = plain(steps, ws, arms, cancelled)
        if first:
            go.wait(5)
            if status != "SUCCESS":
                t = time.time()
                return [SkillResult("FAILED", status, {"reason": "칸 밖"}, t, t)]
        return out

    tb.parts = dataclasses.replace(tb.parts, run_steps=run_steps)
    return go


@pytest.mark.parametrize("status", ["SUCCESS", "PLACE_MISMATCH"])
def test_a_command_during_the_tidy_is_done_after_that_piece(tb, hub, world, clock, said, status):
    """정리 중 시킨 일은 거절하지 않는다 — 옮기던 조각만 놓고 바로 한다. 못 놓았으면 안 한다."""
    go = _slow_first_step(tb, world, status)
    _beat(tb, hub, world, clock, n=11)
    _until_step(tb, hub, world, clock)
    tell(tb, "T 조각을 S3 칸에 놔 줘", clock)
    assert wait_until(lambda: "옮기던 조각만 칸에 놓고" in said[-1])
    assert len(world.run_calls) == 1 and world.plan_calls == []  # 놓은 뒤의 작업대로 계획한다
    go.set()
    if status == "SUCCESS":
        assert wait_until(lambda: len(world.run_calls) == 2)
        assert world.run_calls[1][0]["args"]["slot_id"] == "S3"
    else:
        assert wait_until(lambda: "칸에 놓지 못해서 시작하지 않았어요" in said[-1])
        assert len(world.run_calls) == 1 and world.plan_calls == []
    assert wait_until(lambda: not hub.busy())


def tell(tb, text, clock):
    """생각 스레드를 따로 돌려 말한다 (실제처럼 — hear 는 바로 돌아온다)."""
    tb.spawn = lambda fn: threading.Thread(target=fn, daemon=True).start()
    voice(tb, text, clock)


@pytest.mark.parametrize("confirm", [True, False])
def test_tidy_words_while_the_table_cannot_be_seen(tb, hub, world, clock, said, confirm):
    """팔이 옮기는 동안에는 작업대가 안 보인다. 그때 "정리해 줘" 도 놓은 뒤에 보고
    묻거나(confirm_commands) 바로 한다 (F8 · #249)."""
    tb.cfg = dataclasses.replace(tb.cfg, confirm_commands=confirm)
    go = _slow_first_step(tb, world)
    tb._loop_running = lambda loop: True
    _beat(tb, hub, world, clock, n=11)
    _until_step(tb, hub, world, clock)
    seen, world.ws = world.ws, dict(world.ws, valid=False)
    world.reject_if = lambda ws: ws.get("valid") is False  # 실제 Gate: STATE_INVALID
    world.plan = {"decision": "act", "steps": [{"skill": "optimize_layout", "args": {}}],
                  "reply": ""}  # fmt: skip
    tell(tb, "정리해 줘", clock)
    assert wait_until(lambda: "옮기던 조각만 칸에 놓고" in said[-1])
    go.set()
    assert wait_until(lambda: not hub.busy())
    time.sleep(0.3)
    assert tb.question is None and world.plan_calls == []  # 아직 안 보임 — 기다린다
    n = len(world.run_calls)
    world.ws = seen
    if confirm:
        assert wait_until(lambda: tb.question is not None) and "옮길까요" in said[-1]
    else:
        assert wait_until(lambda: len(world.run_calls) > n) and tb.question is None


def test_a_question_during_the_tidy_is_answered_at_once(tb, hub, world, clock, said):
    """말로만 대답하는 질문은 옮기던 조각을 기다리지 않는다."""
    go = _slow_first_step(tb, world)
    _beat(tb, hub, world, clock, n=11)
    _until_step(tb, hub, world, clock)
    tb.parts = dataclasses.replace(tb.parts, answer=lambda *a: {"text": "세 시예요.", "ms": 1})
    tell(tb, "지금 몇 시야", clock)
    assert wait_until(lambda: said[-1] == "세 시예요.") and hub.busy()
    go.set()
    assert wait_until(lambda: not hub.busy())


def test_no_step_starts_while_the_person_is_speaking(tb, hub, world, clock, said):
    _beat(tb, hub, world, clock, n=11)
    tb.ear = "듣는 중"
    _beat(tb, hub, world, clock, n=12)
    assert world.run_calls == []
    tb.ear = "대기"
    _beat(tb, hub, world, clock, n=8)
    assert ids(world) == ["soma_t_0", "soma_l_0"]


def test_a_failed_piece_is_told_once_and_left_until_it_moves(tb, hub, world, clock, said):
    world.fail.add("soma_t_0")
    _beat(tb, hub, world, clock, n=24)
    assert ids(world) == ["soma_t_0", "soma_l_0"]
    assert "L 조각을 칸에 정리했어요" in said[-1] and "T 조각은 칸에 넣지 못했어요" in said[-1]
    n = len(said)
    visit(tb, hub, world, clock)
    _beat(tb, hub, world, clock, n=40)
    assert len(world.run_calls) == 2 and len(said) == n
    world.fail.clear()
    world.ws = dict(world.ws, objects=[obj("soma_t_0", 200.0), obj("soma_l_0", 220.0)])
    _beat(tb, hub, world, clock, n=24)
    assert ids(world)[2:] == ["soma_t_0"]


def test_a_tidied_piece_seen_outside_its_slot_is_not_repeated(tb, hub, world, clock, said):
    """놓은 자리가 카메라에는 칸 밖으로 보여도 같은 조각을 끝없이 다시 옮기지 않는다."""
    steps = [{"skill": "pick_place", "object_id": "soma_t_0", "slot_id": "S1"}]
    world.layout.propose = lambda ws: {"steps": steps, "moves": 1, "preview": False, "message": "",
                                       "skip_reasons": {}}  # fmt: skip
    _beat(tb, hub, world, clock, n=13)
    assert len(world.run_calls) == 1
    world.ws = dict(world.ws, objects=[obj("soma_t_0", 100.0, 275.0)])  # 놓은 뒤 자리
    _beat(tb, hub, world, clock, n=60)
    assert len(world.run_calls) == 1


def test_a_piece_that_is_left_alone_does_not_take_the_last_slot(tb, hub, world, clock, said):
    """빈칸이 하나인데 칸 밖 조각이 둘 — 하나가 그대로 둘 조각이면 다른 하나는 정리한다 (F13)."""
    mine = [s.id for s in lo.soma_context()[0] if lo.soma_context()[1].arm_of[s.id] == "follower_1"]
    names = ["soma_z", "soma_b", "soma_p", "soma_v", "soma_a"]
    full = dict(zip(names, mine[:-1], strict=False))
    assert len(full) == len(mine) - 1
    world.ws = _world({**full, "soma_l": (180.0, 300.0), "soma_t": (120.0, 300.0)})
    world.layout.propose = ol.propose
    _beat(tb, hub, world, clock, n=24)
    assert world.run_calls == []  # 둘 다 정리할 칸은 없다
    tb.tidy.put_off({"soma_t"}, "tried")
    _beat(tb, hub, world, clock, n=16)
    assert ids(world)[:1] == ["soma_l"]


@pytest.mark.parametrize("fails", [False, True])
def test_a_told_errand_counts_as_a_told_job(tb, hub, world, clock, said, fails):
    """맡긴 정리도 시킨 일: 잘 끝나면 막힘이 풀리고, 못 끝낸 조각이 있으면 막힌다 (R17-F11)."""
    tb.tidy.blocked = not fails
    if fails:
        world.fail.add("soma_t_0")
    voice(tb, ERRAND, clock)
    _beat(tb, hub, world, clock, n=14)
    visit(tb, hub, world, clock, HUMAN)  # 돌아옴 — 결과를 듣는다
    assert tb.errand is None and tb.tidy.blocked is fails


def test_a_told_errand_still_waits_for_the_person(tb, hub, world, clock, said):
    """ "다녀올게, 정리해 둬" 는 예전 그대로 — 돌아오면 말한다."""
    voice(tb, ERRAND, clock)
    _beat(tb, hub, world, clock, n=20)
    assert ids(world) == ["soma_t_0", "soma_l_0"] and SAY not in said
    assert not any("넣었어요" in s for s in said)


# ---------------- TidyWatch ----------------
def snap(*objs):
    return er.snapshot({"objects": list(objs), "slots": {}})


def test_watch_counts_from_the_first_look():
    w = er.TidyWatch()
    a = snap(obj("soma_t_0"))
    assert w.look(a, 1, 10.0) == (1, 0.0)
    assert w.look(snap(obj("soma_t_0")), 1, 11.0) == (1, 1.0)  # 같은 판단을 다시 읽음
    assert w.look(snap(obj("soma_t_0", 182.0)), 2, 12.0) == (2, 2.0)  # 2mm 떨림
    assert w.look(snap(obj("soma_t_0", 190.0)), 3, 13.0) == (1, 0.0)  # 옮겨짐


def test_watch_leaves_pieces_until_they_move():
    w = er.TidyWatch()
    w.put_off({"soma_t"}, "tried")
    w.put_off({"soma_l"}, "words")
    here = snap(obj("soma_t_0"), obj("soma_l_0", 220.0))
    assert w.leave(here) == {"soma_t", "soma_l"}
    assert w.leave(snap(obj("soma_t_0"))) == {"soma_t", "soma_l"}  # 안 보이면 그대로
    assert w.leave(snap(obj("soma_t_0"), obj("soma_l_0", 240.0))) == {"soma_t"}
    w.put_off({"soma_l"}, "words")
    w.job_ok()
    assert set(w.off) == {"soma_t"}


def test_a_hand_before_the_spot_is_noted_does_not_repeat_the_piece():
    """놓은 뒤 자리를 적기 전에 손이 왔다 — 칸 가까이 있으면 로봇이 놓은 그대로, 멀면 사람이 옮긴 것
    (R17-F12)."""
    for x, left in ((110.0, {"soma_p"}), (250.0, set())):
        w = er.TidyWatch()
        w.put_off({"soma_p"}, "tried", {"soma_p": (100.0, 300.0)})
        w.hand(empty=True)
        assert w.leave(snap(obj("soma_p_0", x))) == left
