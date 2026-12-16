"""손으로 맞춘 집게 연 값: 저장 · 적용, 집게만 토크 풀기."""

import json

import pytest

from app.hw import mock_arm
from app.hw import robot as rb
from app.skills import pick_place as pk
from app.skills import standby as sb
from tests.test_robot import connected_arm


@pytest.fixture
def path(tmp_path, monkeypatch):
    # apply_openings 가 DEFAULT_SETUPS 를 고치므로 시험 뒤 되돌린다
    for arm_id, setup in list(pk.DEFAULT_SETUPS.items()):
        monkeypatch.setitem(pk.DEFAULT_SETUPS, arm_id, setup)
    return tmp_path / "gripper_open.json"


def test_no_file_changes_nothing(path):
    before = dict(pk.DEFAULT_SETUPS)
    assert pk.apply_openings(path) == {}
    assert pk.DEFAULT_SETUPS == before


def test_saved_opening_is_used_by_skills_and_standby(path):
    pk.save_opening("follower_1", 33.04, path)
    pk.save_opening("follower_2", 41, path)
    assert pk.load_openings(path) == {"follower_1": 33.0, "follower_2": 41.0}
    pk.apply_openings(path)
    assert pk.DEFAULT_SETUPS["follower_1"].open_pct == 33.0
    assert pk.DEFAULT_SETUPS["follower_1"].close_pct == 5.0
    assert sb.empty_open_pct("follower_1") == 33.0
    assert pk.setups_with_standby({})["follower_2"].open_pct == 41.0


@pytest.mark.parametrize("pct", [19.9, 101, float("nan"), True, "40"])
def test_bad_opening_is_not_saved(path, pct):
    with pytest.raises(ValueError):
        pk.save_opening("follower_1", pct, path)
    assert not path.exists()


@pytest.mark.parametrize(
    "data", [[40], {"follower_1": 5}, {"follower_9": 40}, {"follower_1": "40"}]
)
def test_bad_file_is_an_error_not_a_default(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError):
        pk.apply_openings(path)


def gripper_bus(arm):
    """FakeBus 에 모터 하나만 끄고 켜기를 더한다. 쓴 순서를 남긴다."""
    bus, events = arm.bus, []
    write = bus.sync_write

    def enable(motor):
        events.append("enable")
        bus.tq[motor] = 1

    def disable(motor):
        bus.tq[motor] = 0

    def sync_write(name, values, **kw):
        events.append(("write", name, dict(values)))
        write(name, values, **kw)

    bus.enable_torque, bus.disable_torque, bus.sync_write = enable, disable, sync_write
    return bus, events


def test_free_gripper_releases_only_the_gripper():
    arm = connected_arm()
    bus, events = gripper_bus(arm)
    assert arm.free_gripper()
    assert [n for n in rb.JOINTS if not bus.tq[n]] == ["gripper"]
    assert events == []


def test_hold_gripper_writes_present_position_before_torque():
    arm = connected_arm()
    bus, events = gripper_bus(arm)
    arm.free_gripper()
    bus.pos["gripper"] = 31.0
    assert arm.hold_gripper() == 31.0
    assert events == [("write", "Goal_Position", {"gripper": 31.0}), "enable"]
    assert all(bus.tq.values())


def test_hold_gripper_writes_nothing_when_reads_disagree():
    arm = connected_arm()
    bus, events = gripper_bus(arm)
    arm.free_gripper()
    bus.glitches = [{"gripper": 10.0}, {"gripper": 60.0}]
    assert arm.hold_gripper() is None
    assert events == []


def test_mock_arm_has_the_same_gripper_calls():
    arm = mock_arm.MockSO101Arm("COM_TEST")
    arm.connect()
    assert arm.free_gripper()
    assert arm.hold_gripper() == round(arm.read_joints()[-1], 1)
