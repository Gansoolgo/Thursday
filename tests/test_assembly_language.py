"""팔 접기와 조립을 함께 요청했을 때의 안내."""

from unittest.mock import Mock

import pytest
from test_brain_v2 import Clock, World, make, voice
from test_brain_v2 import hub as mock_hub  # noqa: F401

from app.core import brain as br


@pytest.mark.parametrize("text", ["접고 다시 조립시작", "두 팔을 접은 뒤에, 조립 다시 시작해 줘."])
def test_fold_then_assemble(mock_hub, text):  # noqa: F811
    clock, said = Clock(), []
    brain = make(mock_hub, World(), clock, said)
    brain.assembly = object()
    assert voice(brain, text, clock) == "app"
    assert "팔 접어 줘" in said[-1] and "조립 시작" in said[-1]
    assert mock_hub.motion is None and brain.question is None and brain.thinking is None


@pytest.mark.parametrize(
    "text", ["접고다시조립시작하지마", "팔접어줘", "조립시작", "접고조립시작했어?"]
)
def test_distinct_commands(text):
    assert not br._FOLD_THEN_ASSEMBLE.fullmatch(text)


@pytest.mark.parametrize(
    "active,ending,expected",
    [(True, True, "마무리"), (True, False, "이미 조립"), (False, False, "이어서 할 조립이 없어요")],
)
def test_resume_without_paused_work(mock_hub, active, ending, expected):  # noqa: F811
    clock, said = Clock(), []
    brain = make(mock_hub, World(), clock, said)
    brain.assembly = Mock(active=active, ending=ending)
    brain.assembly.is_new.return_value = True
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
