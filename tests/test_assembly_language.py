"""팔 접기와 조립을 함께 요청했을 때의 안내."""

from unittest.mock import Mock

import pytest
from test_brain_v2 import Clock, World, make, voice
from test_brain_v2 import hub as mock_hub  # noqa: F401

from app.core import assembly as asm


@pytest.mark.parametrize(
    "text",
    [
        "접고 다시 조립시작",
        "두 팔을 접은 뒤에, 조립 다시 시작해 줘.",
        "접었다가 조립 이어서 해줘",
        "팔 접고 나서 조립해 줄래?",
        "접고 계속해",
    ],
)
def test_fold_then_assemble(mock_hub, text):  # noqa: F811
    clock, said = Clock(), []
    brain = make(mock_hub, World(), clock, said)
    brain.assembly = object()
    assert voice(brain, text, clock) == "app"
    assert "팔 접어 줘" in said[-1] and "조립 시작" in said[-1]
    assert mock_hub.motion is None and brain.question is None and brain.thinking is None


@pytest.mark.parametrize("active", [False, True])
@pytest.mark.parametrize("text", ["조립 시작하고 접어", "조립 끝나면 팔 접어 줘", "조립하고 접자"])
def test_assemble_then_fold(mock_hub, text, active):  # noqa: F811
    clock, said = Clock(), []
    brain = make(mock_hub, World(), clock, said)
    brain.assembly = Mock(active=active, ending=False)
    assert voice(brain, text, clock) == "app"
    assert "팔 접어 줘" in said[-1] and ("조립 시작" in said[-1]) is not active
    brain.assembly.start.assert_not_called()
    assert mock_hub.motion is None and brain.question is None


@pytest.mark.parametrize(
    "text",
    [
        "접고다시조립시작하지마",
        "팔접어줘",
        "조립시작",
        "접고조립시작했어?",
        "접지 말고 조립 시작",
        "T 조각 놓고 접어",
        "손수건 접고 줘",
    ],
)
def test_distinct_commands(text):
    assert asm.fold_mix(text) is None


@pytest.mark.parametrize(
    "active,ending,expected",
    [(True, True, "마무리"), (True, False, "이미 조립"), (False, False, "이어서 할 조립이 없어요")],
)
def test_resume_without_paused_work(mock_hub, active, ending, expected):  # noqa: F811
    clock, said = Clock(), []
    brain = make(mock_hub, World(), clock, said)
    brain.assembly = Mock(active=active, ending=ending)
    brain.assembly.is_new.return_value = True
    brain.assembly.go_without_cube.return_value = None
    brain.assembly.why_waiting.return_value = ""
    assert voice(brain, "이어서 줘", clock) == "assembly"
    assert expected in said[-1]
    brain.assembly.start.assert_not_called()
    assert brain.question is None and mock_hub.motion is None


def test_resume_paused_assembly(mock_hub):  # noqa: F811
    clock, said = Clock(), []
    brain = make(mock_hub, World(), clock, said)
    brain.assembly = Mock(active=False, ending=False)
    brain.assembly.is_new.return_value = False
    brain.assembly.start.return_value = "이어서 할게요."
    assert voice(brain, "이어서 줘", clock) == "assembly"
    brain.assembly.start.assert_called_once_with(person_first=False, resume=True)
