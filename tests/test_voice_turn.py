from array import array
from contextlib import nullcontext
from itertools import count
from types import SimpleNamespace

import pytest

from spikes import voice_listen
from spikes.voice_listen import (
    BLOCK_SECONDS,
    BLOCK_SIZE,
    END_SILENCE_BLOCKS,
    MAX_BLOCKS,
    SpeechSegment,
)
from spikes.voice_turn import Listening, VoiceInput, VoiceTurn


def test_unaddressed_speech_does_not_start_a_command():
    turn = VoiceTurn()
    assert turn.accept("파란 블록 줘", 1, 2) is None
    assert turn.accept("Thursday라고 했어", 3, 4) is None
    assert turn.state is Listening.WAKE


def test_wake_word_and_command_can_share_one_utterance():
    turn = VoiceTurn()
    assert turn.accept("써스데이, 파란 블록 줘", 1, 2) == VoiceInput("파란 블록 줘")


def test_wake_word_alone_opens_a_brief_command_window():
    turn = VoiceTurn()
    assert turn.accept("Thursday!", 1, 2) is None
    assert turn.state is Listening.COMMAND
    assert turn.accept("파란 블록 줘", 3, 4) == VoiceInput("파란 블록 줘")
    assert turn.state is Listening.WAKE


def test_answer_starts_after_playback_and_is_bound_to_one_question():
    turn = VoiceTurn()
    turn.question_started("tidy-1")
    assert turn.accept("응", 1, 2) is None
    turn.question_finished("tidy-1", 3)
    assert turn.accept("응", 2, 4) is None
    assert turn.accept("응", 4, 5) == VoiceInput("응", question_id="tidy-1")
    assert turn.accept("응", 6, 7) is None


def test_stale_completion_does_not_open_the_next_question():
    turn = VoiceTurn()
    turn.question_started("old")
    turn.question_started("new")
    turn.question_finished("old", 3)
    assert turn.state is Listening.SPEAKING
    turn.question_finished("new", 4)
    assert turn.accept("파란색", 5, 6) == VoiceInput("파란색", question_id="new")


def test_timeout_and_cancel_return_to_wake():
    turn = VoiceTurn(timeout_s=3)
    turn.accept("써스데이", 1, 2)
    assert turn.accept("파란 블록 줘", 5, 6) is None
    turn.question_started("tidy")
    turn.question_finished("tidy", 8)
    turn.expire(12)
    assert turn.accept("응", 12, 13) is None
    turn.question_started("another")
    turn.reset()
    turn.question_finished("another", 14)
    assert turn.accept("응", 15, 16) is None


def test_segment_emits_speech_without_end_silence():
    detector = SpeechSegment(-38)
    silence = array("h", [0] * BLOCK_SIZE).tobytes()
    voice = array("h", [3000] * BLOCK_SIZE).tobytes()
    assert detector.feed(silence, BLOCK_SECONDS) is None
    for index in range(2, 7):
        assert detector.feed(voice, index * BLOCK_SECONDS) is None
    for index in range(7, 7 + END_SILENCE_BLOCKS):
        result = detector.feed(silence, index * BLOCK_SECONDS)
    samples, started, finished = result
    assert len(samples) == 5 * BLOCK_SIZE
    assert round(started, 2) == 0.02
    assert round(finished, 2) == 0.12


def test_segment_discards_continuous_noise_without_growing():
    detector = SpeechSegment(-38)
    noise = array("h", [3000] * BLOCK_SIZE).tobytes()
    silence = array("h", [0] * BLOCK_SIZE).tobytes()
    for index in range(MAX_BLOCKS + 20):
        assert detector.feed(noise, (index + 1) * BLOCK_SECONDS) is None
    assert len(detector.samples) == MAX_BLOCKS * BLOCK_SIZE
    for index in range(MAX_BLOCKS + 20, MAX_BLOCKS + 20 + END_SILENCE_BLOCKS):
        assert detector.feed(silence, (index + 1) * BLOCK_SECONDS) is None
    assert not detector.samples


def test_microphone_demo_pauses_during_playback_and_reads_one_answer(monkeypatch, capsys):
    voice = array("h", [3000] * BLOCK_SIZE).tobytes()
    silence = array("h", [0] * BLOCK_SIZE).tobytes()
    blocks = iter(([voice] * 5 + [silence] * END_SILENCE_BLOCKS) * 3)
    texts = iter(("파란 블록 줘", "써스데이, 질문 시험", "응"))
    events = []

    def read(_size):
        return next(blocks), False

    stream = SimpleNamespace(
        read=read, read_available=0, abort=lambda: events.append("pause"),
        start=lambda: events.append("resume"),
    )
    monkeypatch.setattr(voice_listen, "open_microphone", lambda *_args: nullcontext(stream))
    ticks = count(1)
    monkeypatch.setattr(voice_listen, "time", SimpleNamespace(
        monotonic=lambda: next(ticks) * BLOCK_SECONDS
    ))
    args = SimpleNamespace(device_index=None, threshold_dbfs=-38, wake_word=None)
    with pytest.raises(StopIteration):
        voice_listen.run(args, lambda _samples: next(texts), lambda: events.append("question"))
    assert events == ["pause", "question", "resume"]
    output = capsys.readouterr().out
    assert "파란 블록 줘" not in output
    assert "질문 1 답변: 응" in output


@pytest.mark.parametrize("phase", ["wake", "command", "speaking", "answer"])
def test_stop_needs_no_wake_word_and_is_not_a_question_answer(phase):
    turn = VoiceTurn()
    if phase == "command":
        turn.accept("Thursday", 0, 1)
    if phase in ("speaking", "answer"):
        turn.question_started("q1")
    if phase == "answer":
        turn.question_finished("q1", 1)
    assert turn.accept("멈춰!", 2, 3) == VoiceInput("멈춰!", stop=True)
    assert turn.state is Listening.WAKE
    assert turn.accept("응", 4, 5) is None


def test_stop_is_an_exact_request_not_a_word_inside_another_sentence():
    turn = VoiceTurn()
    assert turn.accept("멈춰라고 말했어", 1, 2) is None
    assert turn.accept("Thursday, 멈춰", 3, 4) == VoiceInput("멈춰", stop=True)


@pytest.mark.parametrize("utterance", ["스톱", "스탑", "멈처"])
def test_stop_accepts_shared_project_aliases(utterance):
    turn = VoiceTurn()
    assert turn.accept(utterance, 0, 1) == VoiceInput(utterance, stop=True)


@pytest.mark.parametrize("phase", ["command", "answer"])
def test_new_wake_word_is_accepted_after_previous_window_expires(phase):
    turn = VoiceTurn(timeout_s=2)
    if phase == "command":
        turn.accept("Thursday", 0, 1)
    else:
        turn.question_started("q1")
        turn.question_finished("q1", 1)
    assert turn.accept("Thursday, 초록 조각 줘", 4, 5) == VoiceInput("초록 조각 줘")
    assert turn.state is Listening.WAKE
