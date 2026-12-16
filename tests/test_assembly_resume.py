# ruff: noqa: F401, F811
"""중단한 조립만 이어 주는지 가짜 팔과 음성 입력으로 확인한다."""

import pytest
from test_assembly import b2, clock, hub, said, two, voice, world

from app.core import assembly as asm


@pytest.mark.parametrize(
    "text", ["이어서 줘", "조립 이어서 해줘", "조립 재개해 주세요.", "계속 줘"]
)
def test_resume_previous(b2, clock, said, text):
    a = b2.assembly
    a.placed = ["soma_l"]
    a.slot_wait["H1"] = "placed"
    a.stop()
    assert voice(b2, text, clock) == "assembly"
    assert a.active and b2.question is None and "이어서" in said[-1]
    assert a.placed == ["soma_l"] and a.slot_wait == {"H1": "placed"}


@pytest.mark.parametrize("text", ["조립 이어서 하지 마", "이어서 줘도 돼?", "정리 계속해", "재개"])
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
