import ast
import io
import threading
import wave
from array import array
from pathlib import Path

import pytest

from app.core import voice
from app.core.voice import (
    BLOCK_SECONDS,
    BLOCK_SIZE,
    END_SILENCE_BLOCKS,
    MAX_BLOCKS,
    SAMPLE_RATE,
    EchoGuard,
    Listening,
    SpeechSegment,
    VoiceInput,
    VoiceTurn,
    samples_to_wav,
)

# ---- 옮긴 VoiceTurn · SpeechSegment 테스트 ----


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
    loud = array("h", [3000] * BLOCK_SIZE).tobytes()
    assert detector.feed(silence, BLOCK_SECONDS) is None
    for index in range(2, 7):
        assert detector.feed(loud, index * BLOCK_SECONDS) is None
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


# ---- EchoGuard ----


def test_echo_guard_passes_everything_before_any_speech():
    guard = EchoGuard()
    assert not guard.overlaps(0, 100)


def test_echo_guard_detects_overlap_and_non_overlap():
    guard = EchoGuard(tail_s=0.3)
    guard.speaking_started(10.0)
    guard.speaking_finished(12.0)
    assert guard.overlaps(9.0, 10.5)  # 시작 쪽에 걸침
    assert guard.overlaps(11.0, 11.5)  # 안에 포함
    assert guard.overlaps(11.5, 13.0)  # 끝 쪽에 걸침
    assert guard.overlaps(9.0, 13.0)  # 구간을 감쌈
    assert not guard.overlaps(8.0, 9.9)  # 시작 전
    assert not guard.overlaps(12.4, 13.0)  # 꼬리 뒤


def test_echo_guard_tail_extends_the_span():
    guard = EchoGuard(tail_s=0.5)
    guard.speaking_started(0.0)
    guard.speaking_finished(1.0)
    assert guard.overlaps(1.4, 2.0)
    assert not guard.overlaps(1.6, 2.0)
    no_tail = EchoGuard(tail_s=0.0)
    no_tail.speaking_started(0.0)
    no_tail.speaking_finished(1.0)
    assert not no_tail.overlaps(1.1, 2.0)


def test_echo_guard_while_speaking_covers_everything_after_start():
    guard = EchoGuard()
    guard.speaking_started(5.0)
    assert guard.overlaps(6.0, 7.0)
    assert guard.overlaps(1000.0, 1001.0)
    assert guard.overlaps(4.0, 5.5)
    assert not guard.overlaps(3.0, 4.9)
    guard.speaking_finished(8.0)
    assert not guard.overlaps(9.0, 10.0)


def test_echo_guard_keeps_only_recent_spans():
    guard = EchoGuard(tail_s=0.1, keep=2)
    for start in (0.0, 10.0, 20.0):
        guard.speaking_started(start)
        guard.speaking_finished(start + 1.0)
    assert not guard.overlaps(0.2, 0.5)  # 가장 오래된 구간은 잊음
    assert guard.overlaps(10.2, 10.5)
    assert guard.overlaps(20.2, 20.5)


def test_echo_guard_finish_without_start_is_ignored():
    guard = EchoGuard()
    guard.speaking_finished(3.0)
    assert not guard.overlaps(2.0, 4.0)


def test_echo_guard_rejects_invalid_settings():
    with pytest.raises(ValueError):
        EchoGuard(tail_s=-1)
    with pytest.raises(ValueError):
        EchoGuard(keep=0)


def test_echo_guard_survives_calls_from_many_threads():
    guard = EchoGuard(keep=5)

    def work(base):
        for index in range(200):
            t = base + index
            guard.speaking_started(t)
            guard.speaking_finished(t + 0.5)
            guard.overlaps(t, t + 1)

    threads = [threading.Thread(target=work, args=(n * 1000,)) for n in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(guard._spans) <= 5


# ---- samples_to_wav ----


def read_wav(data):
    with wave.open(io.BytesIO(data), "rb") as wav:
        return (
            wav.getnchannels(),
            wav.getsampwidth(),
            wav.getframerate(),
            wav.getnframes(),
            wav.readframes(wav.getnframes()),
        )


def test_samples_to_wav_round_trips_array_samples():
    samples = array("h", [0, 1000, -1000, 32767, -32768] * 100)
    channels, width, rate, frames, raw = read_wav(samples_to_wav(samples))
    assert (channels, width, rate, frames) == (1, 2, SAMPLE_RATE, len(samples))
    restored = array("h")
    restored.frombytes(raw)
    assert restored == samples


def test_samples_to_wav_accepts_int_list_and_custom_rate():
    channels, _, rate, frames, _ = read_wav(samples_to_wav([1, -2, 3], sample_rate=8000))
    assert (channels, rate, frames) == (1, 8000, 3)


def test_samples_to_wav_handles_empty_samples():
    assert read_wav(samples_to_wav([]))[3] == 0


# ---- 의존성 ----


def test_voice_module_does_not_import_spikes_or_streamlit():
    tree = ast.parse(Path(voice.__file__).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert not imported & {"spikes", "streamlit"}


def test_r5_answer_and_command_drop_the_wake_word_before_reaching_the_brain():
    """[R5-F6] 대답·명령 자리에서 호출어가 붙어도 호출어는 떼고 넘긴다. 호출어만이면 창 유지."""
    from app.core.voice import Listening, VoiceTurn

    t = VoiceTurn()
    t.question_started("3")
    t.question_finished("3", 100.0)
    vi = t.accept("써스데이, 응", 101.0, 102.0)
    assert vi is not None and vi.text == "응" and vi.question_id == "3"

    t.question_started("4")
    t.question_finished("4", 200.0)
    assert t.accept("써스데이", 201.0, 202.0) is None
    assert t.state is Listening.ANSWER  # 호출어만 부른 것은 대답이 아니다
    assert t.accept("아니", 203.0, 204.0).text == "아니"

    t = VoiceTurn()
    assert t.accept("써스데이", 1.0, 2.0) is None and t.state is Listening.COMMAND
    vi = t.accept("써스데이 불 켜 줘", 3.0, 4.0)
    assert vi is not None and vi.text == "불 켜 줘"
