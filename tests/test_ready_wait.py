"""잠깐 모르면 기다리기 (R4 · WBS R.2, 계획서 2026-12-09_scenario-1-2 1-3 R).

켠 직후 · 첫 화면 전 · 팔이 막 움직인 뒤처럼 손 감지 · 작업대 보기가 잠깐 결과를 못 냈을 때
시킨 일을 거절하지 않고 기다렸다가 시작한다. 진짜 고장(부품 없음 · 꺼짐 · 카메라 없음)과
안전 거절(정지 · Gate)은 그대로 거절한다.
"""

import time

import pytest

from app.core import brain as br
from app.core.config_v2 import from_dict
from app.hw import hub as hb
from app.hw.mock_arm import MockSO101Arm
from app.hw.mock_camera import MockCamera
from tests.test_brain_v2 import PLAN, ROBOT, WS, Clock, World, wait_until


class Loop:
    """보기 부품 (손 감지 · 작업대 보기) 가짜: status() 만."""

    def __init__(self, on=True, reason=None):
        self.on, self.reason = on, reason

    def status(self):
        return {"on": self.on, "reason": self.reason}


@pytest.fixture
def hub(tmp_path):
    h = hb.Hub(
        arm_factory=lambda port, role, arm_id: MockSO101Arm(port, role, arm_id),
        cam_factory=lambda src: MockCamera(),
        find_ports=lambda: [],
        devices={"robots": {}, "cameras": {}},
        names_path=tmp_path / "names.yaml",
        pairs_path=tmp_path / "pairs.yaml",
        arm_hz=100.0,
        temp_s=0.05,
    )
    h.connect_arm("follower_a", "P1")
    h.connect_cam("top", "mock")
    yield h
    h.close()


@pytest.fixture
def setup(hub):
    clock, said, world = Clock(), [], World()
    world.ws = None  # 켠 직후: 첫 작업대 결과 전
    b = br.Brain(
        hub,
        world.parts(),
        config=from_dict({"confirm_commands": False}),  # D-18: 시킨 일은 묻지 않고 바로
        speak=said.append,
        clock=clock,
        spawn=lambda fn: fn(),
    )
    b.eyes_loop, b.world_loop = Loop(), Loop()
    b.WAIT_POLL_S = 0.02
    b.eyes([], t=clock.t)
    return b, hub, world, clock, said


def say(b, text, clock):
    clock.t += 0.5
    b.eyes([], t=clock.t)
    return b.hear(br.Utterance(text, "voice", started_at=clock.t))


def done(b, hub):
    assert wait_until(lambda: hub.motion is None or hub.motion["done"])
    b.tick()


def test_command_before_first_frame_waits_then_runs(setup):
    """R 완료 조건: 첫 화면 전에 시켜도 거절 없이 기다렸다가 시작한다."""
    b, hub, world, clock, said = setup
    say(b, ROBOT, clock)
    assert b.waiting is not None and b.waiting["what"] == "작업대 보기"
    assert said[-1] == b.WAIT_WORDS
    assert world.run_calls == []  # 기다리는 동안 팔은 안 움직임
    world.ws = dict(WS)  # 첫 작업대 결과가 옴
    assert wait_until(lambda: world.run_calls == [PLAN["steps"]])
    done(b, hub)
    assert said[-1] == "다 했어요."
    assert not any("몰라요" in s for s in said)  # 준비 거절 없음 (I8)
    assert said.count(b.WAIT_WORDS) == 1  # 기다린다는 말은 한 번


def test_hand_detection_warming_up_waits_then_runs(setup):
    b, hub, world, clock, said = setup
    world.ws = dict(WS)
    b.hand_at = float("-inf")  # 손 감지가 아직 한 번도 안 돎
    clock.t += 0.5
    b.hear(br.Utterance(ROBOT, "voice", started_at=clock.t))
    assert b.waiting is not None and b.waiting["what"] == "손 감지"
    b.eyes([], t=clock.t)  # 손 감지 첫 결과
    assert wait_until(lambda: world.run_calls == [PLAN["steps"]])
    done(b, hub)
    assert said[-1] == "다 했어요."


def test_wait_times_out_with_reason_and_no_motion(setup):
    b, hub, world, clock, said = setup
    b.WAIT_S = 0.2
    say(b, ROBOT, clock)
    assert wait_until(lambda: b.waiting is None)
    assert wait_until(lambda: "기다렸지만" in said[-1])
    assert "작업대 칸 상태를 아직 몰라요" in said[-1]
    assert world.run_calls == [] and not hub.busy()


def test_stop_while_waiting_drops_the_command(setup):
    b, hub, world, clock, said = setup
    say(b, ROBOT, clock)
    assert b.waiting is not None
    b.stop("button")
    world.ws = dict(WS)
    time.sleep(0.2)
    assert b.waiting is None and world.run_calls == []


def test_new_words_while_waiting_replace_the_command(setup):
    b, hub, world, clock, said = setup
    say(b, ROBOT, clock)
    assert b.waiting is not None
    say(b, "다 했어", clock)  # 새 말
    world.ws = dict(WS)
    time.sleep(0.2)
    assert world.run_calls == []


@pytest.mark.parametrize(
    "case",
    ["no_world_part", "world_off", "no_camera", "model_missing"],
)
def test_real_failure_is_not_waited(setup, case):
    """진짜 고장이면 기다리지 않고 지금처럼 이유를 말한다."""
    b, hub, world, clock, said = setup
    if case == "no_world_part":
        b.world_loop = None
    elif case == "world_off":
        b.world_loop = Loop(on=False, reason="위 카메라 모델 오류")
    elif case == "no_camera":
        hub.disconnect_cam("top")
    else:
        b.world_loop = Loop(on=True, reason="작업대 인식 모델이 없어요")
    say(b, ROBOT, clock)
    assert b.waiting is None
    assert "작업대 칸 상태를 아직 몰라요" in said[-1] and "기다렸지만" not in said[-1]


def test_estop_is_refused_without_waiting(setup):
    b, hub, world, clock, said = setup
    hub.stop_all()
    say(b, ROBOT, clock)
    assert b.waiting is None and world.run_calls == []


class Assembly:
    """조립 흐름 가짜: 시작 말만."""

    def __init__(self):
        self.started = 0

    def is_new(self):
        return False  # 이어 하는 조립 — 시작 질문(F3) 없이 바로 시작한다

    def start(self, person_first=False, *, resume=False):
        self.started += 1
        return "조립을 시작할게요."


def test_assembly_start_before_first_frame_waits_then_starts(setup):
    b, hub, world, clock, said = setup
    b.assembly = Assembly()
    say(b, "조립 시작", clock)
    assert b.waiting is not None and b.assembly.started == 0
    world.ws = dict(WS)
    assert wait_until(lambda: b.assembly.started == 1)
    assert said[-1] == "조립을 시작할게요."
    assert not any("시작하지 않았어요" in s for s in said)


def test_assembly_start_times_out_with_reason(setup):
    b, hub, world, clock, said = setup
    b.assembly = Assembly()
    b.WAIT_S = 0.2
    say(b, "조립 시작", clock)
    assert wait_until(lambda: "기다렸지만" in said[-1])
    assert "조립을 시작하지 않았어요" in said[-1] and b.assembly.started == 0
