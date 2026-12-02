"""카메라 없이 조립 조수의 대화와 상태 전환을 검증한다."""

import json

import pytest

from spikes.soma_assistant_web import request_step

ORDER = "BPTZLAV"
BOARDS = [
    ("BLZBBPTPPBLZAAZTTPALLAVZTVV", ORDER),
    ("PPTPBBZLBPTTZAAZLBVVTZVALLA", ORDER),
]
ALTERNATE = [[1, 1, 0], [2, 1, 0], [2, 2, 0], [2, 2, 1]]


@pytest.fixture
def first_turn():
    state = {"placed": [], "waiting": False}
    reply, offer = request_step(BOARDS, state, "Thursday, 초록 조각부터 놓을래")
    return state, reply, offer


def test_green_piece_starts_at_floor(first_turn):
    state, reply, offer = first_turn
    assert offer[0] == "B" and min(cell[2] for cell in offer[1]) == 0
    assert "1층" in reply and not state["placed"]


def test_valid_alternate_position_records_observation(first_turn):
    state, _, offer = first_turn
    assert offer[1] != ALTERNATE
    reply, following = request_step(BOARDS, state, "관측 B " + json.dumps(ALTERNATE), offer)
    assert "다른 위치" in reply and following[0] != "B"
    assert state["placed"] == [("B", ALTERNATE)] and not state["observation_pending"]


def test_unsupported_position_blocks_progress(first_turn):
    state, _, offer = first_turn
    floating = [[x, y, z + 1] for x, y, z in offer[1]]
    reply, following = request_step(BOARDS, state, "관측 B " + json.dumps(floating), offer)
    assert "직전 안내에 표시된 칸" in reply and following is None
    assert state["observation_pending"] and not state["placed"]


@pytest.mark.parametrize("phrase", ["다른 칸에 놓았어", "초록 조각이 가려졌어"])
def test_uncertain_position_asks_and_rejects_unverified_confirmation(first_turn, phrase):
    state, _, offer = first_turn
    reply, following = request_step(BOARDS, state, phrase, offer)
    assert "어떤 칸" in reply and following is None
    reply, following = request_step(BOARDS, state, "놓았어요", offer)
    assert "보류" in reply and following is None
    assert state["observation_pending"] and not state["placed"]


def test_explicit_pause_blocks_confirmation_until_resume(first_turn):
    state, _, offer = first_turn
    request_step(BOARDS, state, "잠깐 기다려", offer)
    _, following = request_step(BOARDS, state, "놓았어요", offer)
    assert state["waiting"] and following is None and not state["placed"]
    _, following = request_step(BOARDS, state, "안내 재개", offer)
    assert not state["waiting"] and following is not None and not state["placed"]


@pytest.mark.parametrize("cells", [[[0, 0, 0]] * 4, [[0, 0, 0], [0, 1, 0], [1, 1, 0], [0, 0, 3]]])
def test_invalid_observation_requires_corrected_coordinates(first_turn, cells):
    state, _, offer = first_turn
    message, following = request_step(BOARDS, state, "관측 B " + json.dumps(cells), offer)
    assert "중복 없이" in message
    assert following is None and state["observation_pending"] and not state["placed"]


@pytest.mark.parametrize("invalid", ["관측 B [", "관측 B [[0,0,0],[0,0,0],[0,0,0],[0,0,0]]"])
def test_corrected_observation_resumes_after_a_hold(first_turn, invalid):
    state, _, offer = first_turn
    _, following = request_step(BOARDS, state, invalid, offer)
    assert following is None and state["observation_pending"]
    _, following = request_step(BOARDS, state, "놓았어요", offer)
    assert following is None and not state["placed"]
    _, following = request_step(BOARDS, state, "관측 B " + json.dumps(ALTERNATE), offer)
    assert following is not None and following[0] != "B"
    assert state["placed"] == [("B", ALTERNATE)] and not state["observation_pending"]
