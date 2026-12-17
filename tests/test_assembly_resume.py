# ruff: noqa: F401, F811
"""중단한 조립만 이어 주는지 가짜 팔과 음성 입력으로 확인한다."""

import pytest
from test_assembly import b2, clock, hub, said, two, voice, world
from test_brain_v2 import HAND, _clear, _running_job, _view, _zones, finish
from test_brain_v2 import make as make_brain

from app.core import assembly as asm


@pytest.mark.parametrize(
    "text",
    [
        "이어서 줘",
        "조립 이어서 해줘",
        "조립 재개해 주세요.",
        "계속 줘",
        "이어서 해 줄래?",
        "이제 이어서 해줘요",
        "이어서 진행해 줘",
        "하던 거 마저 해줘",
        "아까 하던 조립 계속해 줘",
        "나머지 조각도 줘",
        "조립 이어 가자",
        "이여서 줘",
    ],
)
def test_resume_previous(b2, clock, said, text):
    a = b2.assembly
    a.placed = ["soma_l"]
    a.slot_wait["H1"] = "placed"
    a.stop()
    assert voice(b2, text, clock) == "assembly"
    assert a.active and b2.question is None and "이어서" in said[-1]
    assert a.placed == ["soma_l"] and a.slot_wait == {"H1": "placed"}


@pytest.mark.parametrize(
    "text",
    [
        "조립 이어서 하지 마",
        "이어서 줘도 돼?",
        "이어서 할 수 있어?",
        "계속해?",
        "정리 계속해",
        "T 조각 이어서 줘",
        "나머지 정리해 줘",
        "접지 말고 이어서 해",
        "재개",
        "계속",
        "이어서",
    ],
)
def test_resume_only_exact_request(text):
    assert not asm.is_start(text)
    assert not asm.is_resume(text)


@pytest.mark.parametrize("finished", [False, True])
def test_no_new_round(b2, clock, finished):
    a = b2.assembly
    before = list(a.pieces) if finished else []
    a.placed = list(before)
    assert voice(b2, "이어서 줘", clock) == "assembly"
    assert not a.active and a.placed == before and b2.question is None
    assert not b2.skills.calls


def test_no_duplicate_resume(b2, clock):
    a = b2.assembly
    a.placed = ["soma_l"]
    a.active = True
    a.excluded.add("soma_p")
    voice(b2, "이어서 줘", clock)
    assert a.active and a.excluded == {"soma_p"}


def test_no_resume_when_stopped(b2, two, clock):
    b2.assembly.placed = ["soma_l"]
    two.stop_all()
    voice(b2, "조립 이어서 해줘", clock)
    assert two.estop and not b2.assembly.active and not b2.skills.calls


def test_resume_answers_the_question_after_release(b2, clock):
    """정지를 풀면 나오는 "이어서 할까요?" 에 "이어서 줘" 로 답해도 이어 간다 (#285)."""
    a = b2.assembly
    a.placed = ["soma_l"]
    a.active = True
    b2.stop("test")
    assert b2.release().ok and b2.question["kind"] == "asm_resume"
    voice(b2, "이어서 줘", clock)
    assert a.active and a.placed == ["soma_l"] and b2.question is None


@pytest.mark.parametrize("text", ["계속", "이어서", "다시 시작해", "이어서 해 줄래?"])
def test_short_answer_after_release(b2, clock, text):
    """ "이어서 할까요?" 에는 짧은 대답도 받는다."""
    a = b2.assembly
    a.placed, a.active = ["soma_l"], True
    b2.stop("test")
    assert b2.release().ok and b2.question["kind"] == "asm_resume"
    voice(b2, text, clock)
    assert a.active and a.placed == ["soma_l"] and b2.question is None


@pytest.mark.parametrize("text", ["조립 다시 시작해 줘", "다시 조립 시작", "다시 조립해 줘"])
def test_restart_words_keep_the_given_pieces(b2, clock, text):
    a = b2.assembly
    a.placed = ["soma_l"]
    assert voice(b2, text, clock) == "assembly"
    assert a.active and a.placed == ["soma_l"]


def test_restart_words_ask_first_when_new(b2, clock):
    assert voice(b2, "다시 조립 시작", clock) == "assembly"
    assert not b2.assembly.active and b2.question["kind"] == "asm_start"


def test_release_and_resume_asks_one_by_one(b2, two, clock):
    """ "정지 풀고 이어서 해 줘": 바로 움직이지 않고 풀지 · 이어 할지 하나씩 묻는다."""
    a = b2.assembly
    a.placed, a.active = ["soma_l"], True
    b2.stop("test")
    assert voice(b2, "정지 풀고 이어서 해 줘", clock) == "app"
    assert two.estop and not a.active and b2.question["kind"] == "release"
    voice(b2, "응", clock)
    assert not two.estop and not a.active and b2.question["kind"] == "asm_resume"
    voice(b2, "응", clock)
    assert a.active and not two.estop


@pytest.mark.parametrize("text", ["정지", "정지! 이어서 하지 마", "정지 풀고 이어서 하지 마"])
def test_other_stop_words_still_stop(b2, two, clock, text):
    b2.assembly.placed = ["soma_l"]
    assert voice(b2, text, clock) == "stop"
    assert two.estop


@pytest.mark.parametrize(
    "kind,text,yes",
    [
        ("keep", "계속 줘", True),
        ("keep", "계속", True),
        ("unfold", "이어서 해 줘", True),
        ("cube", "이어서 줘", True),
        ("same", "이어서 해 줘", False),  # 어느 것을 집을지의 대답이 아니다
        (None, "계속해", False),  # "안 쓰시나요? 정리할까요?" 의 "응" 이 아니다
    ],
)
def test_resume_words_as_the_answer(b2, clock, monkeypatch, kind, text, yes):
    a = b2.assembly
    a.placed, a.active = ["soma_l"], True
    got = []
    monkeypatch.setattr(a, "answer", lambda piece, ok: got.append((piece, ok)) or "알겠어요.")
    a.asking = {"kind": kind, "piece": "soma_t", "arm": "follower_1", "prompt": "물음?"}
    b2.question = b2._new_q("assembly", "물음?", piece="soma_t")
    b2._ask("물음?")
    voice(b2, text, clock)
    assert got == ([("soma_t", True)] if yes else [])
    assert b2.question is None and a.active


def test_resume_words_do_not_drop_the_job_waiting_for_the_hand(hub, world, clock, said):
    """손이 비키기를 기다리는 일은 "이어서 해 줘" 에 취소되지 않는다. 손이 비켜야 움직인다."""
    b = make_brain(hub, world, clock, said)
    _zones(b, _view("robot", "follower_1"), moving=("follower_1",))
    _running_job(b, hub, world, clock)
    b.eyes([HAND], t=clock.t)
    finish(b, hub)
    assert b.resume is not None
    n = len(world.run_calls)
    assert voice(b, "이어서 해 줘", clock) == "answer"
    b.tick()
    assert b.resume is not None and len(world.run_calls) == n and "손이 비키면" in said[-1]
    _clear(b, clock, world=world)
    finish(b, hub)
    assert len(world.run_calls) == n + 1


def test_resume_without_assembly(hub, world, clock, said):
    b = make_brain(hub, world, clock, said)
    assert voice(b, "이어서 해 줘", clock) == "app"
    assert "이어서 할 일이 없어요" in said[-1] and not world.run_calls


def test_resume_words_go_on_when_the_reading_is_stuck(b2, clock, said):
    """조립 중인데 판독을 기다리느라 멈췄으면 "이어서 줘" 로 판독 없이 이어 간다."""
    a = b2.assembly
    a.placed, a.active, a.cube_held = ["soma_l"], True, "unsure"
    assert voice(b2, "이어서 줘", clock) == "assembly"
    assert a.cube_skip and a.active and "이어서 드릴게요" in said[-1]


@pytest.mark.parametrize("holding", [False, True])
def test_resume_words_tell_why_it_waits(b2, clock, said, holding):
    a = b2.assembly
    a.placed, a.active, a.waiting = ["soma_l"], True, "T 조각이 수납칸에 안 보여요."
    if holding:
        a.holding["follower_1"] = ("soma_t", "S1")
    voice(b2, "이어서 줘", clock)
    assert ("손을 펴면" if holding else "T 조각이 수납칸에 안 보여요") in said[-1]
    assert "이미 조립을 진행" in said[-1] and not a.cube_skip


def test_resume_words_skip_an_old_reason_while_waiting_for_a_view(b2, clock, said):
    a = b2.assembly
    a.placed, a.active, a.waiting = ["soma_l"], True, "T 조각이 수납칸에 안 보여요."
    a.table_unknown = True
    voice(b2, "이어서 줘", clock)
    assert said[-1] == "이미 조립을 진행하고 있어요."
