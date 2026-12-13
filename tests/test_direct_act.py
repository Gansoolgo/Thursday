"""사람이 시킨 일은 묻지 않고 바로 (D-18 확인 규칙, confirm_commands: false, 12/11).

바로 실행해도 실행 직전 Gate 재검사 · 정지 · 손 검사는 '응' 뒤와 똑같이 거친다.
가짜 장치로 본다. 실제 로봇은 움직이지 않는다.
"""

from dataclasses import replace

from test_brain_v2 import (  # noqa: F401 — pytest fixture
    HAND,
    ROBOT,
    clock,
    finish,
    hub,
    make,
    said,
    voice,
    world,
)

from app.core import config_v2 as cv


def direct(hub, world, clock, said):  # noqa: F811
    return make(hub, world, clock, said, confirm_commands=False)


def test_repo_config_acts_right_away():
    assert cv.load().confirm_commands is False


def test_command_runs_without_asking(hub, world, clock, said):  # noqa: F811
    b = direct(hub, world, clock, said)
    voice(b, ROBOT, clock)
    assert b.question is None
    assert said[-1].endswith("놓을게요.") and "괜찮으세요" not in said[-1]
    finish(b, hub)
    assert world.run_calls and said[-1] == "다 했어요."
    # 실행 직전 지금 작업대로 Gate 를 한 번 더 지났다
    assert len(world.gate_calls) >= 2


def test_default_still_asks(hub, world, clock, said):  # noqa: F811
    b = make(hub, world, clock, said)
    voice(b, ROBOT, clock)
    assert b.question is not None and "괜찮으세요" in b.question["prompt"]
    assert hub.motion is None and world.run_calls == []


def test_hand_still_blocks_the_start(hub, world, clock, said):  # noqa: F811
    b = direct(hub, world, clock, said)
    b.eyes([HAND], t=clock.t)
    voice(b, ROBOT, clock)
    assert hub.motion is None and world.run_calls == [] and b.question is None
    assert "손이 보여요" in said[-1]


def test_stale_hand_detection_still_blocks(hub, world, clock, said):  # noqa: F811
    b = direct(hub, world, clock, said)
    clock.t += 4.5  # 마지막 손 감지 뒤 4초 넘음
    voice(b, ROBOT, clock)
    assert hub.motion is None and world.run_calls == []
    assert "손 감지" in said[-1]


def test_estop_still_blocks(hub, world, clock, said):  # noqa: F811
    b = direct(hub, world, clock, said)
    hub.stop_all()
    voice(b, ROBOT, clock)
    assert hub.motion is None and world.run_calls == []


def test_gate_reject_on_recheck_blocks(hub, world, clock, said):  # noqa: F811
    b = direct(hub, world, clock, said)
    calls = {"n": 0}
    real = b.parts.gate

    def gate(*a, **kw):
        calls["n"] += 1
        if calls["n"] >= 2:  # 처음은 통과, 실행 직전 재검사에서 거절
            return {"v": "REJECT", "at": 0, "code": "SLOT_OCCUPIED", "msg": "칸이 찼어요."}
        return real(*a, **kw)

    b.parts = replace(b.parts, gate=gate)
    voice(b, ROBOT, clock)
    assert hub.motion is None and world.run_calls == []
    assert "칸이 찼어요" in said[-1]


def test_tidy_runs_without_asking(hub, world, clock, said):  # noqa: F811
    b = direct(hub, world, clock, said)
    world.plan = {"decision": "act", "steps": [{"skill": "optimize_layout", "args": {}}]}
    voice(b, "정리해 줘", clock)
    assert b.question is None
    finish(b, hub)
    assert world.run_calls
