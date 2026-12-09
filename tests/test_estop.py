"""비상 정지 관리자 (#13): 정지 말 · 상태 감시 · 정지 · 다시 시작 — 가짜 팔로만."""

import pytest

from app.core.estop import (
    HOLD_ALERT_S,
    HealthLimits,
    HealthMonitor,
    MotorReading,
    StopManager,
    is_stop_command,
)
from app.hw.mock_robot import make_mock_arms

POSE = (180.0, 60.0, 20.0)
LIMITS = HealthLimits(warn_temp_c=50.0, stop_temp_c=60.0, stop_load_pct=80.0, load_checks=3)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make_manager():
    arms = make_mock_arms()
    clock = Clock()
    mgr = StopManager(arms, holding=lambda a: arms[a].state().holding, clock=clock)
    return mgr, arms, clock


# ---------------- 정지 말 ----------------
@pytest.mark.parametrize(
    "text",
    [
        "멈춰",
        "멈춰!",
        "어어 멈춰",
        "멈 춰",
        "정지",
        "정지 풀어, 아니 멈춰",
        "스톱",
        "스탑",
        "STOP",
        "Thursday 멈춰",
    ],
)
def test_stop_words(text):
    assert is_stop_command(text)


@pytest.mark.parametrize(
    "text", ["", "빨강 조각 줘", "멈추지 말고 계속해", "Thursday 조립 시작", "정지 풀어"]
)
def test_not_stop_words(text):
    assert not is_stop_command(text)


# ---------------- 상황 1 · 2: 버튼 · 음성 → 팔 2대 정지 ----------------
@pytest.mark.parametrize("source", ["screen", "voice"])
def test_stop_all_arms(source):
    mgr, arms, _ = make_manager()
    if source == "voice":
        assert mgr.on_voice("멈춰") == []  # 멈춤, 정지 실패 알림 없음
    else:
        assert mgr.stop("screen", "버튼") == {}
    assert all(a.state().state == "ESTOP" for a in arms.values())
    assert not any(mgr.can_move(a) for a in arms)
    assert not arms["follower_1"].move_to(POSE)
    assert mgr.log[-1].source == source


def test_other_speech_does_not_stop():
    mgr, arms, _ = make_manager()
    assert mgr.on_voice("노랑 조각 줘") is None
    assert not mgr.any_stopped and arms["follower_1"].move_to(POSE)


def _break_stop(arm):
    def broken():
        raise RuntimeError("통신 오류")

    arm.stop = broken


def test_failed_stop_is_reported_and_other_arm_still_stops():
    mgr, arms, _ = make_manager()
    _break_stop(arms["follower_1"])
    failed = mgr.stop("screen", "버튼")
    assert failed == {"follower_1": "RuntimeError: 통신 오류"}
    assert mgr.log[-1].failed == failed
    assert arms["follower_2"].state().state == "ESTOP"
    assert set(mgr.stopped) == {"follower_1", "follower_2"}  # 실패한 팔도 새 명령은 막음
    assert not mgr.can_move("follower_1")


def test_failed_stop_tells_human_to_cut_power():
    mgr, arms, _ = make_manager()
    _break_stop(arms["follower_2"])
    assert mgr.on_voice("멈춰") == ["follower_2 정지 명령이 실패했어요. 멀티탭 스위치를 꺼 주세요"]
    notes = mgr.on_health(HealthMonitor(LIMITS).check({"follower_1": None}))
    assert notes[-1].endswith("멀티탭 스위치를 꺼 주세요")


def test_unknown_arm_id_rejected():
    with pytest.raises(ValueError):
        StopManager({"A": object()})


# ---------------- 상황 4: 쥔 채 멈춤 ----------------
def test_holding_kept_and_long_hold_alert():
    mgr, arms, clock = make_manager()
    arms["follower_1"].next_object = "soma_v_0"
    arms["follower_1"].grip(True)
    mgr.on_voice("멈춰")
    assert arms["follower_1"].state().holding == "soma_v_0"  # 놓지 않음
    clock.t += HOLD_ALERT_S - 1
    assert mgr.alerts() == []
    clock.t += 1
    assert mgr.alerts() == ["follower_1 가 soma_v_0 를 쥔 채 5분째 멈춰 있어요"]


def test_gripper_open_only_when_stopped_holding_and_confirmed():
    mgr, arms, _ = make_manager()
    arms["follower_1"].next_object = "soma_v_0"
    arms["follower_1"].grip(True)
    assert not mgr.may_open_gripper("follower_1", True)  # 정지 아님
    mgr.stop("screen", "버튼")
    assert not mgr.may_open_gripper("follower_1", False)  # 사람 확인 없음
    assert not mgr.may_open_gripper("follower_2", True)  # 쥔 것 없음
    assert mgr.may_open_gripper("follower_1", True)


# ---------------- 상황 5: 상태 감시 ----------------
def reading(temp=30.0, load=10.0):
    return [MotorReading("gripper", temp, load)]


def test_disconnect_stops_all():
    mgr, arms, _ = make_manager()
    events = HealthMonitor(LIMITS).check({"follower_1": None, "follower_2": reading()})
    notes = mgr.on_health(events)
    assert [e.kind for e in events] == ["disconnected"]
    assert set(mgr.stopped) == {"follower_1", "follower_2"} and notes


def test_overheat_stops_that_arm_only_and_warn_only_warns():
    mgr, _, _ = make_manager()
    events = HealthMonitor(LIMITS).check(
        {"follower_1": reading(temp=60.0), "follower_2": reading(temp=55.0)}
    )
    assert [(e.arm_id, e.action) for e in events] == [
        ("follower_1", "stop_arm"),
        ("follower_2", "warn"),
    ]
    mgr.on_health(events)
    assert set(mgr.stopped) == {"follower_1"} and mgr.can_move("follower_2")


def test_overload_needs_consecutive_checks():
    mon = HealthMonitor(LIMITS)
    high, low = {"follower_1": reading(load=90.0)}, {"follower_1": reading(load=10.0)}
    assert mon.check(high) == [] and mon.check(high) == []
    assert mon.check(low) == []  # 끊기면 처음부터
    assert mon.check(high) == [] and mon.check(high) == []
    assert [e.kind for e in mon.check(high)] == ["overload"]


def test_limits_validated():
    with pytest.raises(ValueError):
        HealthLimits(warn_temp_c=60.0, stop_temp_c=60.0, stop_load_pct=80.0, load_checks=3)
    with pytest.raises(ValueError):
        HealthLimits(warn_temp_c=50.0, stop_temp_c=60.0, stop_load_pct=80.0, load_checks=0)


# ---------------- 상황 6: 다시 시작 ----------------
def test_only_screen_can_release():
    mgr, _, _ = make_manager()
    mgr.on_voice("멈춰")
    assert not mgr.release("voice") and mgr.any_stopped
    assert mgr.release("screen") and not mgr.any_stopped


def test_release_waits_for_confirm_then_slow_first_move():
    mgr, arms, _ = make_manager()
    mgr.stop("screen", "버튼")
    mgr.release("screen")
    for a in arms.values():
        a.reset()  # 실제 팔의 '정지 풀기' 에 해당
    assert not mgr.can_move("follower_1")  # 대답 전에는 안 움직임
    assert mgr.confirm_resume(True)
    assert mgr.can_move("follower_1")
    assert mgr.take_slow_flag() and not mgr.take_slow_flag()  # 첫 동작 한 번만 느리게


def test_resume_declined_blocks_until_new_command():
    mgr, _, _ = make_manager()
    mgr.stop("screen", "버튼")
    mgr.release("screen")
    assert not mgr.confirm_resume(False)
    assert not mgr.can_move("follower_1")  # 하던 일의 남은 단계가 움직이면 안 됨
    assert mgr.on_new_command()
    assert mgr.can_move("follower_1") and not mgr.take_slow_flag()


def test_new_command_does_not_skip_stop_or_confirm():
    mgr, _, _ = make_manager()
    mgr.stop("screen", "버튼")
    assert not mgr.on_new_command() and not mgr.can_move("follower_1")
    mgr.release("screen")
    assert not mgr.on_new_command() and not mgr.can_move("follower_1")


def test_stop_clears_pending_slow_flag():
    mgr, _, _ = make_manager()
    mgr.stop("screen", "버튼")
    mgr.release("screen")
    mgr.confirm_resume(True)
    mgr.stop("screen", "버튼")
    assert not mgr.take_slow_flag()


def test_stop_while_waiting_confirm_cancels_it():
    mgr, _, _ = make_manager()
    mgr.stop("screen", "버튼")
    mgr.release("screen")
    mgr.on_voice("멈춰")
    assert not mgr.waiting_confirm and not mgr.confirm_resume(True)
    assert not mgr.can_move("follower_1")


def test_release_when_not_stopped_does_nothing():
    mgr, _, _ = make_manager()
    assert not mgr.release("screen") and mgr.can_move("follower_1")
