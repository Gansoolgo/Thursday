"""#249 (짧은 말투 · 시킨 일 바로) 를 #270 위에 합친 뒤 Codex 리뷰 지적 F1~F9 회귀 시험.

가짜 장치로 본다. 실제 로봇은 움직이지 않는다.
"""

import sys
import threading
import time
from pathlib import Path

import pytest
from scenario import invariants as inv
from test_brain_v2 import (  # noqa: F401 — pytest fixture
    ROBOT,
    _look,
    clock,
    finish,
    hub,
    make,
    said,
    voice,
    wait_until,
    world,
)

from app.core import answer, planner
from app.core import brain as br
from app.core.types import SkillResult

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "spikes"))
import world_reason_summary as summary  # noqa: E402

TIDY = {"decision": "act", "steps": [{"skill": "optimize_layout", "args": {}}]}
WORLD = planner.load_world("soma")


@pytest.fixture
def direct(hub, world, clock, said):  # noqa: F811
    """묻지 않고 바로 하는 설정에서 "정리해 줘" 를 들을 두뇌."""
    world.plan = TIDY
    return make(hub, world, clock, said, confirm_commands=False)


def _during_layout(world, what):  # noqa: F811
    """배치를 처음 계산하는 사이에 what() 이 일어난다."""
    real, calls = world.layout.execute, []

    def execute(step, ws):
        calls.append(1)
        if len(calls) == 1:
            what()
        return real(step, ws)

    world.layout.execute = execute


# ---------------- F1 · F2 · F4: 계산하는 사이 정지 · 종료 · 접기 실패 ----------------
def test_f1_a_stop_released_during_the_layout_drops_the_tidy(direct, hub, world, clock, said):  # noqa: F811
    def stop_and_release():
        hub.stop_all()
        assert hub.release_all().ok

    _during_layout(world, stop_and_release)
    voice(direct, "정리해 줘", clock)
    assert hub.motion is None and world.run_calls == []
    assert "정지가 눌렸어요" in said[-1]


def test_f2_finish_waiting_for_the_lock_blocks_the_tidy(direct, hub, world, clock, said):  # noqa: F811
    ends = []

    def press_finish():
        t = threading.Thread(target=direct.finish, daemon=True)
        ends.append(t)
        t.start()
        time.sleep(0.1)  # 종료가 두뇌 잠금을 기다린다

    _during_layout(world, press_finish)
    voice(direct, "정리해 줘", clock)
    ends[0].join(5)
    assert not ends[0].is_alive() and direct.fin.on
    assert world.run_calls == [] and br.BUSY_SAY in said


def test_f2_finish_waiting_for_the_lock_blocks_a_plain_command(hub, world, clock, said):  # noqa: F811
    b = make(hub, world, clock, said, confirm_commands=False)
    real, ends = world.gate_fn, []

    def gate(*a, **kw):
        if len(world.gate_calls) == 1:  # 실행 직전 다시 검사하는 사이 — 시작 검사(guard)가 본다
            t = threading.Thread(target=b.finish, daemon=True)
            ends.append(t)
            t.start()
            time.sleep(0.1)
        return real(*a, **kw)

    b.parts = br.Parts(**{**b.parts.__dict__, "gate": gate})
    voice(b, ROBOT, clock)
    ends[0].join(5)
    assert world.run_calls == [] and br.BUSY_SAY in said


def test_f4_a_tidy_heard_before_the_fold_failed_is_held(direct, hub, world, clock, said):  # noqa: F811
    _during_layout(world, lambda: setattr(direct, "rest_fail_gen", direct.gen))
    voice(direct, "정리해 줘", clock)
    assert hub.motion is None and world.run_calls == []
    assert "다 접지 못해서 시작하지 않았어요" in said[-1]


# ---------------- F5: 로봇이 꺼낸 정리는 목록이 바뀌면 다시 묻는다 ----------------
def test_f5_a_changed_robot_offer_asks_again(hub, world, clock, said):  # noqa: F811
    b = make(hub, world, clock, said, confirm_commands=False)
    b._tidy_reason = lambda ws: "정리할 것이 있어요."
    _look(b, world, [1])
    clock.t += br.NUDGE_IDLE_S + 1
    _look(b, world, (2, 3, 4))
    first = b.question
    assert first is not None
    world.layout.steps = [{"skill": "pick_place", "object_id": "T", "slot_id": "S2"}]
    b.eyes([], t=clock.t)
    voice(b, "응", clock)
    assert world.run_calls == [] and hub.motion is None
    assert b.question is not None and b.question["qid"] != first["qid"]
    voice(b, "응", clock)  # 바뀐 목록에 "응" — 이제 한다
    finish(b, hub)
    assert len(world.run_calls) == 1 and world.run_calls[0][0]["args"]["slot_id"] == "S2"


def test_f5_a_changed_table_for_a_persons_tidy_still_goes_on(direct, hub, world, clock, said):  # noqa: F811
    n = []

    def execute(step, ws, real=world.layout.execute):
        n.append(1)
        if len(n) == 2:
            world.layout.steps = [{"skill": "pick_place", "object_id": "T", "slot_id": "S2"}]
        return real(step, ws)

    world.layout.execute = execute
    voice(direct, "정리해 줘", clock)
    finish(direct, hub)
    assert direct.question is None and world.run_calls[0][0]["args"]["slot_id"] == "S2"


# ---------------- F3: "홈으로" 는 그 말만 있을 때 ----------------
@pytest.mark.parametrize(
    "text", ["이제 홈으로 가자", "그럼 홈으로", "홈으로 하자", "다 같이 홈으로 가자"]
)
def test_f3_home_inside_a_chat_does_not_fold(text):
    assert br.fold_request(text, WORLD) is None


@pytest.mark.parametrize(
    "text,arm",
    [("홈으로", "both"), ("홈으로 가", "both"), ("홈으로 가 줘.", "both"),
     ("왼팔 홈으로 가", "follower_1"), ("홈 자세로 가", "both")],
)  # fmt: skip
def test_f3_home_commands_still_fold(text, arm):
    assert br.fold_request(text, WORLD) == arm


# ---------------- F6: 사람이 할 일이 있는 이유는 남긴다 ----------------
def _r(status, code, **obs):
    return SkillResult(status, code, obs, 0.0, 0.0)


def test_f6_a_jammed_gripper_tells_the_person_to_check_it():
    r = _r("HOLD", "STATE_INVALID", run_status="GRIP_BLOCKED", reason="집게가 다 닫히지 않았어요")
    assert "집게를 확인해 주세요" in br._skill_say(r)


def test_f6_a_piece_stuck_in_the_gripper_tells_the_person_to_check_it():
    r = _r("FAILED", "PLACE_MISMATCH", run_status="NOT_RELEASED")
    assert "집게를 확인해 주세요" in br._skill_say(r)


def test_f6_a_wrong_place_is_said():
    assert "놓은 자리" in br._skill_say(_r("FAILED", "PLACE_MISMATCH", reason="칸 밖"))


# ---------------- F7: 작업대 때문에 멈춘 것을 기록과 시나리오 검사가 알아본다 ----------------
def test_f7_the_hold_is_recognisable_in_the_log(hub, world, clock, said, monkeypatch):  # noqa: F811
    b = make(hub, world, clock, said, confirm_commands=False)
    notes = []
    real = b._step
    monkeypatch.setattr(b, "_step", lambda *a, **kw: (notes.append(a[2]), real(*a, **kw))[1])
    world.ws = None
    voice(b, ROBOT, clock)
    assert said[-1] == br.NO_PIECES_SEEN  # 말은 짧게
    held = [t for t in notes if t.startswith("실행 안 함")]
    assert held and any(m in held[-1] for m in summary.BLOCK_MARKS)


def test_f7_the_short_words_are_a_readiness_refusal():
    assert inv.readiness_refusal(br.NO_PIECES_SEEN)


# ---------------- F8: 같은 종류가 둘이면 본 수를 센다 ----------------
def test_f8_two_of_a_kind_are_both_counted():
    pieces = [k for k, o in WORLD.items() if o.get("color")]
    here = {f"{k}_0": f"S{i}" for i, k in enumerate(pieces, 1)}
    assert "7개" in answer._visible_line(here, WORLD)
    here[f"{pieces[0]}_1"] = None
    assert "8개" in answer._visible_line(here, WORLD)


# ---------------- F9: 조립을 시작하지 않았다고 말한다 ----------------
def test_f9_assembly_that_did_not_start_says_so(hub, world, clock, said):  # noqa: F811
    from test_ready_wait import Assembly

    b = make(hub, world, clock, said)
    b.assembly = Assembly()
    world.ws = None
    voice(b, "조립 시작", clock)
    assert wait_until(lambda: "조각을 못 봤어요" in said[-1])
    assert "시작하지 않았어요" in said[-1] and b.assembly.started == 0
