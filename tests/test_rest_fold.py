"""끝난 뒤 쉬는 자세로 (R5 · WBS R.4, 12/09 재석 결정: 접힌 자세로).

할 일이 잘 끝나고 rest_fold_s 동안 아무 일이 없으면 접힌 자세(config fold)로 옮긴다. 로봇이
먼저 하는 움직임이라 움직이기 전에 말하고, 사람이 시킨 접기와 같은 길(저속 · 길 먼저 보기 ·
손 정지 · ■)로 간다. 가짜 팔 · 실제 FK, 실제 로봇은 움직이지 않는다.
"""

import time

import numpy as np
import pytest

from app.core import brain as br
from app.core import config_v2 as cv
from app.core.types import SkillResult
from tests.test_ready_unfold import GIVE, SkillWorld, finish, hear
from tests.test_standby_v2 import (
    FOLD_LOW_1,
    GOAL_1,
    Clock,
    arm_tip,
    connect,
    make_hub,
    standby_q1,
    tip1,
)

REST_S = 30.0
SAY = "할 일이 없어서 팔 1을 접을게요."


@pytest.fixture
def clock():
    return Clock()


def brain(hub, clock, said, world, rest=REST_S, fold=True):
    cfg = {"standby": {"follower_1": list(GOAL_1)}, "confirm_commands": False}
    if fold:
        cfg["fold"] = {"follower_1": FOLD_LOW_1}
    if rest is not None:
        cfg["rest_fold_s"] = rest
    b = br.Brain(
        hub,
        world.parts(),
        config=cv.from_dict(cfg),
        speak=said.append,
        clock=clock,
        spawn=lambda fn: fn(),
    )
    b.eyes([], t=clock.t)
    return b


def later(b, clock, dt):
    """dt 초 뒤 한 번 (손 감지는 계속 돈다)."""
    clock.t += dt
    b.eyes([], t=clock.t)
    b.tick()


def done_job(b, hub, clock):
    hear(b, clock, GIVE)
    finish(b, hub)
    assert b.log.events()[-1]["res"] == "OK"


def wait_fold(b, hub):
    end = time.time() + 8
    while time.time() < end and not (hub.motion is None or hub.motion["done"]):
        time.sleep(0.01)
    b.tick()


def test_config_key():
    assert cv.from_dict(None).rest_fold_s is None  # 기본은 꺼짐
    assert cv.from_dict({"rest_fold_s": 45}).rest_fold_s == 45
    assert cv.load().rest_fold_s is not None  # config/hanbang_v2.yaml 에서 켬
    assert cv.from_dict({"rest_fold_s": 0}).rest_fold_s == 0  # 0 = 끝나면 바로 (12/11 결정)
    for bad in (-1, 3601, "바로"):
        with pytest.raises(ValueError, match="rest_fold_s"):
            cv.from_dict({"rest_fold_s": bad})


def test_after_a_job_it_folds_once_the_table_is_quiet(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        done_job(b, hub, clock)
        later(b, clock, REST_S - 5)
        assert not hub.busy() and SAY not in said  # 아직
        later(b, clock, 6)
        assert said[-1] == SAY and hub.busy()
        wait_fold(b, hub)
        np.testing.assert_allclose(arm_tip(hub), tip1(FOLD_LOW_1), atol=1.5)
        assert said[-1] == SAY  # 시작할 때 말했으므로 끝에 "다 했어요" 를 또 하지 않는다
        assert b.log.events()[-1]["res"] == "OK"
        n = len(said)
        later(b, clock, REST_S * 3)  # 접은 뒤에는 다시 하지 않는다
        assert len(said) == n and not hub.busy()
    finally:
        hub.close()


def test_a_new_command_restarts_the_count(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        done_job(b, hub, clock)
        later(b, clock, REST_S - 10)
        done_job(b, hub, clock)  # 그사이 또 시킴
        later(b, clock, 15)  # 첫 일 기준으로는 지났지만 둘째 일 기준으로는 아직
        assert SAY not in said and not hub.busy()
        later(b, clock, REST_S)
        assert said[-1] == SAY
        wait_fold(b, hub)
    finally:
        hub.close()


def test_a_command_during_the_rest_fold_waits_then_starts(tmp_path, clock):
    """쉬는 자세로 접는 중에 시킨 일은 거절하지 않고 다 접은 뒤 시작한다 (접힌 팔은 R3 로 편다)."""
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1(), step_s=0.002)  # 접기가 잠깐 걸리게
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        b.WAIT_POLL_S = 0.01
        connect(b)
        done_job(b, hub, clock)
        later(b, clock, REST_S + 1)
        assert said[-1] == SAY and hub.busy()
        hear(b, clock, GIVE)  # 접는 중에 또 시킴
        assert "접는 중이에요" in said[-1] and not any("도는 중" in s for s in said)
        end = time.time() + 10
        while time.time() < end and (b.waiting is not None or b.job is None):
            time.sleep(0.01)
        finish(b, hub)
        assert said[-1] == "다 했어요.", said
        assert b.log.events()[-1]["res"] == "OK"
    finally:
        hub.close()


def test_no_rest_fold_while_the_person_is_talking(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        done_job(b, hub, clock)
        b.ear = "듣는 중"
        later(b, clock, REST_S + 1)
        assert SAY not in said and not hub.busy()
        b.ear = "대기"
        later(b, clock, 1)
        assert said[-1] == SAY
        wait_fold(b, hub)
    finally:
        hub.close()


def test_a_hand_in_the_robot_zone_waits_silently(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        done_job(b, hub, clock)
        b._known_danger = lambda: {("follower_1", "robot")}  # 로봇 구역에 손
        n = len(said)
        later(b, clock, REST_S + 1)
        later(b, clock, 5)
        assert len(said) == n and not hub.busy()  # 말없이 기다림
        del b._known_danger  # 손이 비킴
        later(b, clock, 1)
        assert said[-1] == SAY
        wait_fold(b, hub)
    finally:
        hub.close()


def test_unknown_table_height_waits_silently(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        done_job(b, hub, clock)
        real = b.parts.world_state
        b.parts.world_state = lambda: dict(real(), valid=False)
        n = len(said)
        later(b, clock, REST_S + 1)
        assert len(said) == n and not hub.busy()
        b.parts.world_state = real
        later(b, clock, 1)
        assert said[-1] == SAY
        wait_fold(b, hub)
    finally:
        hub.close()


def test_a_failed_job_does_not_fold(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    world = SkillWorld()

    def fail(steps, ws, arms, cancelled):
        t = time.time()
        return [SkillResult("FAILED", "GRASP_FAILED", {"reason": "놓침"}, t, t)]

    world.run_steps = fail
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        hear(b, clock, GIVE)
        finish(b, hub)
        n = len(said)
        later(b, clock, REST_S * 2)
        assert len(said) == n and not hub.busy()
    finally:
        hub.close()


def test_a_stop_after_the_job_cancels_the_rest(tmp_path, clock):
    """끝난 뒤 ■ 이 눌렸으면 사람이 풀어도 저절로 움직이지 않는다."""
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        done_job(b, hub, clock)
        b.stop()
        b.release()
        n = len(said)
        later(b, clock, REST_S * 2)
        assert SAY not in said[n:] and not hub.busy()
    finally:
        hub.close()


def test_a_pending_question_or_teleop_blocks(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        done_job(b, hub, clock)
        b.question = {"kind": "plan", "prompt": "?", "t": clock.t}
        later(b, clock, REST_S + 1)
        assert SAY not in said and not hub.busy()
    finally:
        hub.close()


def test_without_the_setting_or_fold_value_nothing_moves(tmp_path, clock):
    for kw in ({"rest": None}, {"fold": False}):
        said: list = []
        hub = make_hub(tmp_path / str(len(kw)) / next(iter(kw)), joints=standby_q1())
        world = SkillWorld()
        try:
            b = brain(hub, clock, said, world, **kw)
            connect(b)
            done_job(b, hub, clock)
            later(b, clock, REST_S * 3)
            assert SAY not in said and not hub.busy()
        finally:
            hub.close()


# ---------- Codex high 1차 (12/09) 회귀 시험 ----------
class Voice:
    """입 스레드 흉내: busy 동안은 넣은 말을 아직 소리 내는 중."""

    busy = True

    def mouth_busy(self):
        return self.busy


def test_p1_a_torque_off_arm_is_never_auto_folded(tmp_path, clock):
    """사람이 토크를 끄고 팔을 받치고 있으면 접지 않고, 다시 켜도 저절로 접지 않는다 (P1-1)."""
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        done_job(b, hub, clock)
        assert hub.set_torque("follower_a", False, confirmed=True).ok
        later(b, clock, REST_S + 1)
        assert SAY not in said and not hub.busy()
        assert hub.set_torque("follower_a", True).ok
        later(b, clock, REST_S * 2)
        assert SAY not in said and not hub.busy()  # 이번 셈은 버렸다
    finally:
        hub.close()


def test_p1_a_rest_fold_stopped_by_a_hand_is_not_resumed(tmp_path, clock):
    """손 때문에 멈춘 쉬는 자세 접기는 이어 가기 (resume) 로 다시 하지 않는다 (P1-3).

    12/13 부터는 따로 (fold_todo) 다시 말하고 이어 접는다 — test_start_end_fold.
    """
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        job = {
            "p": {"fold": ("follower_1",), "rest": True, "text": "접기"},
            "gen": b.gen,
            "seq": b._stop_seq(),
            "m": {"arms": {"follower_1"}, "out": []},
            "t0": clock.t - 1,
            "asked": 0,
            "steps": [],
        }
        b.arm_cause = {"follower_1": (True, clock.t)}  # 로봇 구역 손으로 그 팔 하나만 세움
        assert b._keep_resume(job, ["ESTOP"]) is False and b.resume is None
        job["p"] = {"fold": ("follower_1",), "text": "접기"}  # 사람이 시킨 접기는 이어 간다
        assert b._keep_resume(job, ["ESTOP"]) is True
    finally:
        hub.close()


def test_p1_a_stop_before_the_brain_collects_the_job_cancels_the_rest(tmp_path, clock):
    """일이 끝난 뒤 tick 이 거두기 전에 ■ 정지 · 풀기가 있었으면 접지 않는다 (P1-4)."""
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        hear(b, clock, GIVE)
        end = time.time() + 8
        while time.time() < end and not hub.motion["done"]:
            time.sleep(0.01)
        hub.stop_all()  # 두뇌를 거치지 않은 정지 · 풀기 (tick 이 결과를 거두기 전)
        assert hub.release_all().ok
        b.tick()
        assert b.log.events()[-1]["res"] == "OK"
        later(b, clock, REST_S * 2)
        assert SAY not in said and not hub.busy()
    finally:
        hub.close()


def test_p1_the_arm_moves_only_after_the_warning_was_spoken(tmp_path, clock):
    """접는다는 말을 소리 내는 동안은 움직이지 않고, 다 말한 뒤 다시 보고 움직인다 (P1-5)."""
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        b.voice = Voice()
        connect(b)
        done_job(b, hub, clock)
        later(b, clock, REST_S + 1)
        assert said[-1] == SAY and not hub.busy()  # 말은 했지만 아직 말하는 중
        later(b, clock, 1)
        assert not hub.busy()
        b.voice.busy = False
        later(b, clock, 1)
        assert hub.busy()
        wait_fold(b, hub)
        np.testing.assert_allclose(arm_tip(hub), tip1(FOLD_LOW_1), atol=1.5)
    finally:
        hub.close()


def test_p1_a_stop_while_the_warning_plays_cancels(tmp_path, clock):
    """말하는 사이 ■ 정지 · 풀기가 있었으면 말이 끝나도 움직이지 않는다 (P1-4 · P1-5)."""
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        b.voice = Voice()
        connect(b)
        done_job(b, hub, clock)
        later(b, clock, REST_S + 1)
        assert said[-1] == SAY
        hub.stop_all()
        assert hub.release_all().ok
        b.voice.busy = False
        later(b, clock, 1)
        later(b, clock, REST_S * 2)
        assert not hub.busy() and said.count(SAY) == 1
    finally:
        hub.close()


def test_p1_a_hand_after_the_warning_stops_it(tmp_path, clock):
    """말한 뒤 손이 보이면 움직이지 않고 그렇다고 말한다. 비키면 처음부터 다시 센다 (P1-5 · 8)."""
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        b.voice = Voice()
        connect(b)
        done_job(b, hub, clock)
        later(b, clock, REST_S + 1)
        b._known_danger = lambda: {("follower_2", "robot")}  # 다른 팔 가까이 손
        b.voice.busy = False
        later(b, clock, 1)
        assert said[-1] == "지금은 팔을 접지 않을게요." and not hub.busy()
        del b._known_danger
        later(b, clock, 5)
        assert not hub.busy()  # 셈을 처음부터
        later(b, clock, REST_S)
        assert said[-1] == SAY
    finally:
        hub.close()


def test_p1_the_rest_guard_blocks_any_dangerous_hand_and_torque_off(tmp_path, clock, monkeypatch):
    """hub 잠금 안 마지막 검사: 다른 팔 가까이 손이어도 · 토크가 꺼져도 시작 안 함 (P1-1 · 8)."""
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        danger = {("follower_2", "robot")}
        monkeypatch.setattr(b, "_known_danger", lambda: danger)
        rest = {"fold": ("follower_1",), "rest": True}
        assert b._start_guard(rest, set(danger), [])() == "손이 보여서 팔을 접지 않았어요."
        assert b._start_guard({"fold": ("follower_1",)}, set(danger), [])() is None  # 사람이 시킴
        monkeypatch.setattr(b, "_known_danger", set)
        assert b._start_guard(rest, set(), [])() is None
        assert hub.set_torque("follower_a", False, confirmed=True).ok
        assert "토크" in b._start_guard(rest, set(), [])()
    finally:
        hub.close()


def test_p1_closing_the_app_stops_the_rest_and_the_waiting_command(tmp_path, clock):
    """앱을 끄기 시작하면 쉬는 자세 접기를 시작하지 않는다 (P1-7)."""
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        done_job(b, hub, clock)
        b.begin_close()
        later(b, clock, REST_S * 2)
        assert SAY not in said and not hub.busy()
    finally:
        hub.close()


def test_p1_a_failed_next_job_clears_the_earlier_rest(tmp_path, clock):
    """앞 일이 잘 끝났어도 다음 일이 실패하면 저절로 접지 않는다 (P1-9)."""
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        done_job(b, hub, clock)
        later(b, clock, 5)

        def fail(steps, ws, arms, cancelled):
            t = time.time()
            return [SkillResult("FAILED", "GRASP_FAILED", {"reason": "놓침"}, t, t)]

        b.parts = b.parts.__class__(**{**b.parts.__dict__, "run_steps": fail})
        hear(b, clock, GIVE)
        finish(b, hub)
        assert b.log.events()[-1]["res"] == "FAILED"
        later(b, clock, REST_S * 3)
        assert SAY not in said and not hub.busy()
    finally:
        hub.close()


def wait_waiting(b):
    end = time.time() + 10
    while time.time() < end and b.waiting is not None:
        time.sleep(0.01)


def test_p1_a_rest_fold_that_did_not_finish_does_not_start_the_waiting_job(tmp_path, clock):
    """접는 중 시킨 일은 접기가 손 정지 등으로 못 끝나면 시작하지 않고 이유를 말한다 (P1-10)."""
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1(), step_s=0.01)
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        b.WAIT_POLL_S = 0.01
        connect(b)
        done_job(b, hub, clock)
        later(b, clock, REST_S + 1)
        assert said[-1] == SAY and hub.busy()
        hear(b, clock, GIVE)
        assert "접는 중이에요" in said[-1]
        assert hub.stop_arm("follower_1", "손")  # 접는 중 로봇 구역 손 (팔 하나 정지)
        wait_waiting(b)
        assert any("다 접지 못해서 시작하지 않았어요" in s for s in said), said
        assert b.job is None or b.job["p"].get("rest")  # 건네기는 시작하지 않음
        assert len(world.calls) == 1  # 첫 일 한 번만 돌았다
    finally:
        hub.close()


def test_p2_a_piece_moved_while_folding_is_not_taken(tmp_path, clock):
    """접기를 기다리는 사이 조각 자리가 바뀌면 다른 조각을 집지 않는다 (P2-11)."""
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1(), step_s=0.004)
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        b.WAIT_POLL_S = 0.01
        connect(b)
        done_job(b, hub, clock)
        later(b, clock, REST_S + 1)
        assert hub.busy()
        hear(b, clock, GIVE)
        assert "접는 중이에요" in said[-1]
        world.ws = dict(world.ws, objects=[dict(world.ws["objects"][0], pose_mm=[200, 330, 12.5])])
        wait_waiting(b)
        assert any("접는 사이 조각 자리가 바뀌어" in s for s in said), said
        assert len(world.calls) == 1
    finally:
        hub.close()


def test_p2_assembly_start_waits_for_the_rest_fold(tmp_path, clock):
    """'조립 시작' 도 쉬는 자세로 접기가 끝난 뒤 시작한다 (P2-12)."""
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1(), step_s=0.002)
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        b.WAIT_POLL_S = 0.01
        connect(b)
        done_job(b, hub, clock)
        later(b, clock, REST_S + 1)
        assert hub.busy()
        started: list = []

        class Asm:
            active = False

            def is_new(self):
                return False  # 시작 질문(F3) 없이 바로 시작한다

            def start(self, person_first=False, *, resume=False):
                started.append(hub.busy())
                self.active = True
                return "조립을 시작할게요."

        b.assembly = Asm()
        with b._lock:
            b._start_assembly("조립 시작")
        assert "접는 중이에요" in said[-1] and started == []
        wait_waiting(b)
        assert started == [False] and said[-1] == "조립을 시작할게요."
    finally:
        hub.close()


# ---------- Codex high 재검토 (12/09) 회귀 시험 — 3차 재검토는 사용자 결정으로 안 함 ----------
def test_r2_f1_an_unreadable_torque_is_not_trusted(tmp_path, clock, monkeypatch):
    """토크를 읽지 못하면(None) 옛 값을 믿지 않고 접지 않는다 (F1)."""
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        done_job(b, hub, clock)
        monkeypatch.setattr(hub.arms["follower_a"], "read_torque", lambda: None)
        later(b, clock, REST_S + 1)
        assert SAY not in said and not hub.busy()
    finally:
        hub.close()


def test_r2_f4_a_stop_during_assembly_cancels_the_rest_after_it(tmp_path, clock):
    """조립을 시작한 뒤 ■ 정지 · 풀기가 있었으면 조립이 끝나도 접지 않는다 (F4)."""
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        connect(b)

        class Asm:
            active = False
            done_count = 0
            asking = None

            def is_new(self):
                return False  # 시작 질문(F3) 없이 바로 시작한다

            def start(self, person_first=False, *, resume=False):
                return "조립을 시작할게요."

            def tick(self, fresh, danger):
                return []

            def holding_arms(self):
                return set()

            def drop_ask(self):
                pass

        b.assembly = Asm()
        b._note_assembly = lambda: None
        with b._lock:
            b._start_assembly("조립 시작")
        hub.stop_all()  # 조립 중 ■ (두뇌를 거치지 않음) · 풀기
        assert hub.release_all().ok
        b.assembly.done_count = 1
        later(b, clock, 1)
        later(b, clock, REST_S * 2)
        assert SAY not in said and not hub.busy()
    finally:
        hub.close()


def test_r2_f5_a_warning_that_failed_to_play_does_not_move(tmp_path, clock):
    """접는다는 말을 소리 내기가 실패하면 움직이지 않는다 (F5)."""
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        b.voice = Voice()
        b.voice.say_failures = 0
        connect(b)
        done_job(b, hub, clock)
        later(b, clock, REST_S + 1)
        assert said[-1] == SAY
        b.voice.say_failures = 1  # 스피커가 실패함
        b.voice.busy = False
        later(b, clock, 1)
        later(b, clock, REST_S * 2)
        assert not hub.busy() and said.count(SAY) == 1
    finally:
        hub.close()


def test_r2_f7_closing_cancels_a_rest_fold_that_already_started(tmp_path, clock):
    """guard 를 지난 접기도 끄기를 시작하면 멈춘다 (F7)."""
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1(), step_s=0.01)
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        done_job(b, hub, clock)
        later(b, clock, REST_S + 1)
        assert hub.busy()
        job = b.job
        b.begin_close()
        assert job["m"]["cancel"] is True
        wait_fold(b, hub)
        assert not np.allclose(arm_tip(hub), tip1(FOLD_LOW_1), atol=1.5)  # 다 접기 전에 멈춤
    finally:
        hub.close()


def test_r2_f8_a_hand_seen_while_reading_torque_blocks(tmp_path, clock, monkeypatch):
    """guard 가 토크를 읽는 사이 다른 팔 가까이 들어온 손도 본다 (F8)."""
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        danger: set = set()
        monkeypatch.setattr(b, "_known_danger", lambda: set(danger))

        def torque_then_hand():
            danger.add(("follower_2", "robot"))  # 버스를 읽는 사이 손이 들어옴
            return True

        monkeypatch.setattr(b, "_torque_all_on", torque_then_hand)
        rest = {"fold": ("follower_1",), "rest": True}
        assert b._start_guard(rest, set(), [])() is not None
    finally:
        hub.close()


def test_r2_f10_a_command_planned_after_the_fold_failed_is_held(tmp_path, clock):
    """접는 중에 들은 말의 계획이 접기가 실패한 뒤 나와도 시작하지 않는다 (F10)."""
    import threading

    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1(), step_s=0.01)
    world = SkillWorld()
    go = threading.Event()
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        done_job(b, hub, clock)
        later(b, clock, REST_S + 1)
        assert hub.busy()
        plan = b.parts.plan
        b.parts = b.parts.__class__(
            **{**b.parts.__dict__, "plan": lambda text, ctx: (go.wait(5), plan(text, ctx))[1]}
        )
        b.spawn = lambda fn: threading.Thread(target=fn, daemon=True).start()  # 계획은 따로
        hear(b, clock, GIVE)  # 계획이 늦게 나온다
        assert hub.stop_arm("follower_1", "손")  # 그사이 접기가 손으로 멈춤
        wait_fold(b, hub)  # tick 이 못 끝난 접기를 거둔다
        assert b.rest_fail_gen is not None
        go.set()
        end = time.time() + 5
        while time.time() < end and b.thinking is not None:
            time.sleep(0.01)
        time.sleep(0.05)
        assert any("다 접지 못해서 시작하지 않았어요" in s for s in said), said
        assert len(world.calls) == 1
    finally:
        go.set()
        hub.close()


def test_r2_f11_unknown_piece_place_before_the_fold_is_held(tmp_path, clock):
    """접기 전 조각 자리를 어느 작업대로도 모르면 [] — 다 접은 뒤 하지 않는다 (F11)."""
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        p = {"text": GIVE, "plan": world.plan}
        assert b._plan_sources(dict(p, src0=[("S2", (150.0, 330.0))])) == [("S2", (150.0, 330.0))]
        assert b._plan_sources(p) == [("S2", (150.0, 330.0))]  # 지금 작업대로
        world.ws = None
        b.rest_ws = None
        assert b._plan_sources(p) == []  # 모름 → 다 접은 뒤 보류
        assert not br._same_sources([], [("S2", (150.0, 330.0))])
        assert b._plan_sources({"text": "접어", "fold": ("follower_1",)}) is None
    finally:
        hub.close()


def test_a_finished_assembly_also_rests(tmp_path, clock):
    """조각을 다 건네 조립이 잘 끝나도 같다 (조립 흐름의 done_count)."""
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        connect(b)

        class Done:
            active = False
            done_count = 1
            asking = None

            def tick(self, fresh, danger):
                return []

            def holding_arms(self):
                return set()

            def job_starts(self):
                return {}

            def drop_ask(self):
                pass

        b.assembly = Done()
        b._note_assembly = lambda: None
        later(b, clock, 1)
        assert b.rest_since is not None
        later(b, clock, REST_S + 1)
        assert said[-1] == SAY
        wait_fold(b, hub)
    finally:
        hub.close()


def test_told_fold_after_a_job_folds_right_away(tmp_path, clock):
    """'T 조각 주고 접어' (12/14): 앞 일만 하고, 잘 끝나면 rest_fold_s 가 꺼져 있어도 바로 접기."""
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world, rest=None)
        connect(b)
        hear(b, clock, "T 조각 주고 팔 접어")
        assert b.fold_after  # 앞 일만 계획 · 실행 중, 끝나면 접는다
        finish(b, hub)
        assert b.log.events()[-1]["res"] == "OK"
        later(b, clock, 0.5)
        assert hub.busy() and "접을게요" in said[-1]
        wait_fold(b, hub)
        np.testing.assert_allclose(arm_tip(hub), tip1(FOLD_LOW_1), atol=1.5)
    finally:
        hub.close()


def test_told_fold_is_dropped_when_the_job_fails(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    world = SkillWorld()
    world.run_steps = lambda steps, ws, arms, cancelled: [
        SkillResult("FAILED", "GRASP_FAILED", {"arm": "follower_1"}, 0.0, 0.0)
    ]
    try:
        b = brain(hub, clock, said, world, rest=None)
        connect(b)
        hear(b, clock, "T 조각 주고 팔 접어")
        finish(b, hub)
        later(b, clock, 5)
        assert not hub.busy() and not any("접을게요" in s for s in said)
    finally:
        hub.close()
