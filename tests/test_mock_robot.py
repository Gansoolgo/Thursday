"""가짜 로봇팔: 규격 모양 · 정지 · 실패 만들기."""

import inspect

import pytest

from app.core.types import ARM_IDS, RobotArm
from app.hw.mock_robot import MockRobotArm, make_mock_arms

POSE = (180.0, 60.0, 20.0)


def test_matches_robot_arm_protocol():
    assert isinstance(MockRobotArm(), RobotArm)
    for name in ("move_to", "grip", "home", "stop", "state"):
        assert inspect.signature(getattr(MockRobotArm, name)) == inspect.signature(
            getattr(RobotArm, name)
        ), name


def test_two_independent_arms():
    arms = make_mock_arms()
    assert tuple(arms) == ARM_IDS
    arms["follower_1"].stop()
    assert arms["follower_2"].move_to(POSE)


def test_pick_and_release():
    arm = MockRobotArm()
    arm.next_object = "block_blue_0"
    assert arm.move_to(POSE) and arm.grip(True)
    assert arm.state().holding == "block_blue_0"
    assert arm.grip(True) and arm.state().holding == "block_blue_0"  # 두 번 닫아도 그대로
    assert arm.grip(False) and arm.state().holding is None
    assert arm.home() and arm.pose_mm is None


def test_stop_blocks_actions_until_reset_and_keeps_object():
    arm = MockRobotArm()
    arm.next_object = "block_blue_0"
    arm.grip(True)
    arm.stop()
    assert arm.state().state == "ESTOP"
    assert not arm.move_to(POSE) and not arm.grip(False) and not arm.home()
    assert arm.state().holding == "block_blue_0"
    arm.reset()
    assert arm.state().state == "IDLE" and arm.move_to(POSE)


@pytest.mark.parametrize("kwargs", [{"connected": False}, {"calibrated": False}])
def test_not_ready_arm_does_not_move_but_can_stop(kwargs):
    arm = MockRobotArm(**kwargs)
    assert not arm.move_to(POSE)
    arm.stop()
    assert arm.pose_mm is None


def test_disconnected_state():
    assert MockRobotArm(connected=False).state().state == "DISCONNECTED"


@pytest.mark.parametrize("speed", [0.0, -0.1, 1.1])
def test_bad_speed_is_refused(speed):
    assert not MockRobotArm().move_to(POSE, speed=speed)


def test_fail_next_fails_once():
    arm = MockRobotArm()
    arm.next_object = "block_blue_0"
    arm.fail_next("grip")
    assert not arm.grip(True) and arm.state().holding is None
    assert arm.grip(True) and arm.state().holding == "block_blue_0"
    with pytest.raises(ValueError):
        arm.fail_next("stop")


def test_calls_are_recorded():
    arm = MockRobotArm()
    arm.move_to(POSE, 90.0, 0.2)
    arm.stop()
    assert arm.calls == [("move_to", POSE, 90.0, 0.2), ("stop",)]
