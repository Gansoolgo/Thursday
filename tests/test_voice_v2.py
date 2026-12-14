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


# ---- 작업 3.4: 말 앞뒤 여유 (말 첫소리 · 끝소리가 잘리지 않게) ----


def _blocks(value, n):
    return [array("h", [value] * BLOCK_SIZE).tobytes()] * n


def _feed_all(detector, blocks):
    out = None
    for index, block in enumerate(blocks, start=1):
        result = detector.feed(block, index * BLOCK_SECONDS)
        out = result if result is not None else out
    return out


def test_segment_keeps_soft_sound_before_and_after_the_loud_part():
    """작은 첫소리(문턱 아래) 0.3초와 끝 뒤 0.2초를 붙인다."""
    detector = SpeechSegment(-38, pre_roll_s=0.3, tail_s=0.2)
    soft, loud, silence = 100, 3000, 0
    blocks = _blocks(soft, 20) + _blocks(loud, 5) + _blocks(silence, END_SILENCE_BLOCKS)
    samples, started, finished = _feed_all(detector, blocks)
    assert len(samples) == (15 + 5 + 10) * BLOCK_SIZE
    assert list(samples[:BLOCK_SIZE]) == [soft] * BLOCK_SIZE  # 앞 여유 = 문턱 아래 첫소리
    assert round(started, 2) == round(5 * BLOCK_SECONDS, 2)  # 블록 6 부터 (20 - 15)
    assert round(finished, 2) == round((25 + 10) * BLOCK_SECONDS, 2)


def test_segment_pre_roll_is_shorter_when_little_sound_came_before():
    detector = SpeechSegment(-38, pre_roll_s=0.3, tail_s=0.0)
    blocks = _blocks(0, 3) + _blocks(3000, 5) + _blocks(0, END_SILENCE_BLOCKS)
    samples, started, _ = _feed_all(detector, blocks)
    assert len(samples) == (3 + 5) * BLOCK_SIZE
    assert round(started, 2) == 0.0


def test_segment_pre_roll_does_not_reuse_the_last_utterance():
    """앞 말 조각의 꼬리가 다음 조각 앞 여유로 다시 들어가지 않는다."""
    detector = SpeechSegment(-38, pre_roll_s=0.3, tail_s=0.2)
    first = _blocks(3000, 5) + _blocks(0, END_SILENCE_BLOCKS)
    second = _blocks(2000, 5) + _blocks(0, END_SILENCE_BLOCKS)
    assert _feed_all(detector, first) is not None
    samples, _, _ = _feed_all(detector, second)
    assert 3000 not in samples


def test_segment_default_is_the_old_behaviour():
    assert SpeechSegment(-38).pre_blocks == 0
    assert SpeechSegment(-38).tail_blocks == 0


@pytest.mark.parametrize("kw", [{"pre_roll_s": -0.1}, {"tail_s": -1}, {"tail_s": 0.6}])
def test_segment_rejects_bad_margins(kw):
    with pytest.raises(ValueError):
        SpeechSegment(-38, **kw)


# ---- 작업 3.4: 호출어 띄어쓰기 · 이어 말하기 ----


@pytest.mark.parametrize("text", ["써스 데이, 불 켜", "써 스 데 이 불 켜", "thurs day 불 켜"])
def test_wake_word_with_spaces_inside_is_still_the_wake_word(text):
    assert VoiceTurn().accept(text, 0.0, 1.0) == VoiceInput("불 켜")


def test_addressed_tells_if_the_text_starts_with_the_wake_word():
    turn = VoiceTurn()
    assert turn.addressed("써스데이, 설정 열어 줘")
    assert turn.addressed("써스 데이")
    assert not turn.addressed("설정 열어 줘 써스데이")


def test_follow_up_window_accepts_speech_without_the_wake_word():
    turn = VoiceTurn()
    turn.open_follow_up(10.0, 5.0)
    assert turn.state is Listening.COMMAND
    assert turn.accept("그래프 보여 줘", 11.0, 12.0) == VoiceInput("그래프 보여 줘")
    assert turn.state is Listening.WAKE  # 한 번 받으면 닫힌다 (다음 대답 뒤 다시 열린다)


def test_follow_up_window_closes_after_its_time():
    turn = VoiceTurn()
    turn.open_follow_up(20.0, 5.0)
    assert turn.accept("그래프 보여 줘", 26.0, 27.0) is None
    assert turn.state is Listening.WAKE


def test_follow_up_ignores_speech_that_started_before_the_window():
    turn = VoiceTurn()
    turn.open_follow_up(10.0, 5.0)
    assert (
        turn.accept("그래프 보여 줘", 9.5, 10.5) is None
    )  # Thursday 가 말하던 중 시작 = 자기 목소리


def test_follow_up_does_not_touch_a_question_or_a_zero_time():
    turn = VoiceTurn()
    turn.question_started("q1")
    turn.open_follow_up(10.0, 5.0)
    assert turn.state is Listening.SPEAKING
    plain = VoiceTurn()
    plain.open_follow_up(10.0, 0.0)
    assert plain.state is Listening.WAKE


@pytest.mark.parametrize("text", ["서스데이. 불 켜", "Thursday, 불 켜", "써스데이 불 켜"])
def test_default_wake_words_include_the_way_whisper_writes_thursday(text):
    assert VoiceTurn().accept(text, 0.0, 1.0) == VoiceInput("불 켜")


# ---- 작업 3.4 (2): 짧은 말 조각 + 바로 이어진 말 붙이기 ("써스데이," … 쉼 … "명령") ----
WAKE_PART = _blocks(3000, 20)  # 0.4초 — 호출어만
GAP = _blocks(0, 33)  # 0.66초 쉼 (Windows 음성 측정에서 본 길이)
COMMAND = _blocks(2000, 60)  # 1.2초


def _feed_from(detector, blocks, start=1):
    outs = []
    for index, block in enumerate(blocks, start=start):
        result = detector.feed(block, index * BLOCK_SECONDS)
        if result is not None:
            outs.append(result)
    return outs


def test_short_segment_is_still_sent_at_once_and_then_joined_with_the_next():
    detector = SpeechSegment(-38, join_gap_s=1.5)
    outs = _feed_from(detector, WAKE_PART + GAP + COMMAND + _blocks(0, END_SILENCE_BLOCKS))
    assert len(outs) == 2
    first, joined = outs
    assert (
        len(first[0]) == 20 * BLOCK_SIZE
    )  # 짧은 조각은 예전처럼 0.5초 뒤 바로 (정지 말이 늦지 않게)
    samples, started, _ = joined
    assert started == pytest.approx(first[1])  # 붙인 조각은 호출어부터
    assert len(samples) == (20 + 33 + 60) * BLOCK_SIZE
    assert list(samples[:BLOCK_SIZE]) == [3000] * BLOCK_SIZE


def test_drop_carry_sends_the_next_segment_alone():
    """앞 조각을 이미 받았으면(호출어 · 명령) 붙이지 않는다 — 같은 명령이 두 번 가지 않게."""
    detector = SpeechSegment(-38, join_gap_s=1.5)
    _feed_from(detector, WAKE_PART + _blocks(0, END_SILENCE_BLOCKS))
    detector.drop_carry()
    outs = _feed_from(detector, _blocks(0, 8) + COMMAND + _blocks(0, END_SILENCE_BLOCKS), 100)
    assert len(outs) == 1 and len(outs[0][0]) == 60 * BLOCK_SIZE


def test_long_gap_or_long_first_part_is_not_joined():
    detector = SpeechSegment(-38, join_gap_s=1.5)
    outs = _feed_from(detector, WAKE_PART + _blocks(0, 80) + COMMAND + _blocks(0, 25))
    assert [len(o[0]) for o in outs] == [20 * BLOCK_SIZE, 60 * BLOCK_SIZE]  # 1.6초 쉼 > 1.5초
    detector = SpeechSegment(-38, join_gap_s=1.5)
    long_first = _blocks(3000, 70)  # 1.4초 — 짧은 조각이 아니다
    outs = _feed_from(detector, long_first + GAP + COMMAND + _blocks(0, 25))
    assert [len(o[0]) for o in outs] == [70 * BLOCK_SIZE, 60 * BLOCK_SIZE]


def test_join_is_off_by_default():
    outs = _feed_from(SpeechSegment(-38), WAKE_PART + GAP + COMMAND + _blocks(0, 25))
    assert [len(o[0]) for o in outs] == [20 * BLOCK_SIZE, 60 * BLOCK_SIZE]


# ---- 작업 3.4 (3): 작은 목소리 키우기 ----
from app.core.voice import level_up  # noqa: E402


def _rms_db(samples):
    import math as _m

    return 20 * _m.log10(_m.sqrt(sum(x * x for x in samples) / len(samples)) / 32768)


def test_soft_speech_is_raised_to_the_target_level():
    soft = array("h", [327, -327] * 800)  # 약 -40 dBFS
    out = level_up(soft, target_dbfs=-24.0, max_gain_db=24.0)
    assert _rms_db(out) == pytest.approx(-24.0, abs=0.3)


def test_gain_is_capped_and_never_clips():
    tiny = array("h", [33, -33] * 800)  # 약 -60 dBFS — 잡음일 수 있어 많이 키우지 않는다
    assert _rms_db(level_up(tiny, -24.0, max_gain_db=24.0)) == pytest.approx(-36.0, abs=0.5)
    spiky = array("h", [100] * 1599 + [20000])  # 큰 순간 소리가 있으면 그 이상 키우지 않는다
    assert max(level_up(spiky, -24.0, 24.0)) <= 32767 * 0.95


def test_loud_speech_is_not_made_quieter_or_changed():
    loud = array("h", [8000, -8000] * 800)
    assert list(level_up(loud, -24.0, 24.0)) == list(loud)
    assert list(level_up(array("h"), -24.0, 24.0)) == []


# ---- 작업 3.4 (4): 자음 · 모음 하나만 다르게 적은 호출어 (사람 목소리 측정) ----
@pytest.mark.parametrize(
    ("text", "rest"),
    [
        ("소스데이 B 조각 줘", "B 조각 줘"),  # ㅓ → ㅗ
        ("서스테이, 불 켜", "불 켜"),  # ㄷ → ㅌ
        ("써스대이. 불 켜", "불 켜"),  # ㅔ → ㅐ
        ("소스 데이 불 켜", "불 켜"),  # 띄어 써도
        ("서스데이", ""),  # 호출어만
    ],
)
def test_wake_word_heard_one_sound_off_is_still_the_wake_word(text, rest):
    turn = VoiceTurn()
    assert turn.addressed(text)
    if rest:
        assert turn.accept(text, 0.0, 1.0) == VoiceInput(rest)


@pytest.mark.parametrize(
    "text",
    [
        "소스대의 V2 초각초",  # 세 군데 다름
        "스데이 불 켜",  # 글자가 모자람
        "오늘 데이터 정리해 줘",
        "써스데이야 불 켜",  # 호출어 뒤에 글자가 바로 붙음 (다른 낱말)
        "소스 코드 열어 줘",
        "그래프 보여 줘",
    ],
)
def test_different_words_are_not_the_wake_word(text):
    assert not VoiceTurn().addressed(text)
    assert VoiceTurn().accept(text, 0.0, 1.0) is None


def test_fuzzy_wake_word_also_works_for_stop():
    assert VoiceTurn().is_stop_text("소스데이, 멈춰")


# ---- 예문(initial_prompt) 결과 믿을지 고르기 ----
@pytest.mark.parametrize(
    "plain, prompted",
    [
        ("티 조각초", "T 조각 줘."),  # 끝 "줘" 를 "초" 로 들음
        ("서스테이 엘 조각 조", "써스데이, L 조각 줘."),
        ("소스디", "써스데이,"),
        ("서스테이 티 추가 회치 원해 나 줘", "써스데이, T 조각 H1에 놔줘."),
    ],
)
def test_prompted_text_is_used_when_close_to_plain(plain, prompted):
    assert voice.pick_prompted(plain, prompted) == prompted


@pytest.mark.parametrize(
    "plain, prompted",
    [
        ("감사합니다.", "사진 찍어 줘."),  # 잡음을 예문 속 명령으로 지어냄
        ("최고.", "수고하셨습니다."),
    ],
)
def test_prompted_text_is_dropped_when_far_from_plain(plain, prompted):
    assert voice.pick_prompted(plain, prompted) == plain


def test_asr_diff_reads_latin_letters_as_korean_names():
    assert voice.asr_diff("티 조각", "T 조각.") == 0.0
    assert voice.asr_diff("", "") == 0.0
    assert voice.asr_diff("", "사진 찍어 줘") == 1.0


def test_pick_prompted_threshold_can_be_changed():
    assert voice.pick_prompted("티 조각초", "T 조각 줘.", max_diff=0.0) == "티 조각초"


@pytest.mark.parametrize(
    "text",
    [
        "감사합니다.",
        "시청해 주셔서 감사합니다.",
        "구독과 좋아요 부탁드립니다",
        "Thank you.",
        "음...",
    ],
)
def test_noise_words_in_follow_up_window_are_ignored(text):
    """잡음을 Whisper 가 방송 자막 말투로 적은 것 — 창은 열어 둔 채 버린다."""
    turn = VoiceTurn()
    turn.open_follow_up(1, 10)
    assert turn.accept(text, 2, 3) is None
    assert turn.state is Listening.COMMAND
    assert turn.accept("T 조각 줘", 4, 5) == VoiceInput("T 조각 줘")


def test_noise_words_with_wake_word_are_kept():
    turn = VoiceTurn()
    assert turn.accept("써스데이, 감사합니다", 1, 2) == VoiceInput("감사합니다")


@pytest.mark.parametrize("text", ["응", "네", "어", "아니", "T 조각 줘", "감사 인사 전해 줘"])
def test_real_words_are_not_noise(text):
    assert not voice.is_noise_text(text)


@pytest.mark.parametrize(
    ("heard", "fixed"),
    [
        ("빨간 쪼각 줘", "빨간 조각 줘"),
        ("노란 조각 조", "노란 조각 줘"),
        ("티 조각초", "티 조각 줘"),
        ("파란 조각 쭤", "파란 조각 줘"),
        ("에스 삼 칸에 뭐 있써?", "S3 칸에 뭐 있어?"),
        ("에이치 원에 놔줘", "H1에 놔줘"),
        ("에스사 칸에 놔 줘", "S4 칸에 놔 줘"),
        ("보라 조가 줘", "보라 조각 줘"),
        ("티 조각 에스칠에 놔 줘", "티 조각 S7에 놔 줘"),
    ],
)
def test_fix_heard_repairs_common_whisper_mistakes(heard, fixed):
    assert voice.fix_heard(heard) == fixed


@pytest.mark.parametrize(
    "text", ["강조가 필요해", "이 조각 줘", "S3에 놔 줘", "감사합니다", "조각 줘", "그이 조각 줘"]
)
def test_fix_heard_leaves_normal_words(text):
    assert voice.fix_heard(text) == text


def test_broadcast_noise_after_wake_word_counts_as_wake_only():
    turn = VoiceTurn()
    assert turn.accept("써스데이, 시청해 주셔서 감사합니다", 1, 2) is None
    assert turn.state is Listening.COMMAND  # 호출어만 부른 셈 — 다음 말을 기다린다
    assert turn.accept("T 조각 줘", 3, 4) == VoiceInput("T 조각 줘")


def test_strip_wake_removes_leading_wake_word_only():
    assert voice.strip_wake("써스데이, T 조각 줘") == "T 조각 줘"
    assert voice.strip_wake("Thursday T 조각 줘") == "T 조각 줘"
    assert voice.strip_wake("고맙습니다 써스데이") == "고맙습니다 써스데이"


def test_strip_wake_keeps_wake_word_used_as_a_noun():
    assert voice.strip_wake("Thursday가 무슨 뜻이야?") == "Thursday가 무슨 뜻이야?"
    assert voice.strip_wake("써스데이") == ""


def test_fix_heard_does_not_invent_a_destination():
    """Codex 검증: "S1에 나 줘" 를 "놔 줘" 로 바꾸면 놓을 칸이 생긴다 → 바꾸지 않는다."""
    assert voice.fix_heard("S1에 나 줘") == "S1에 나 줘"


def test_stop_mixed_with_broadcast_noise_is_not_dropped():
    """Codex 검증: 잡음 말에 "멈춰" 가 섞여도 버리지 않는다 (호출어 뒤 · 이어 듣기 창)."""
    turn = VoiceTurn()
    got = turn.accept("써스데이, 구독 멈춰", 1, 2)
    assert got is not None and "멈춰" in got.text
    turn = VoiceTurn()
    assert turn.accept("써스데이", 1, 2) is None
    got = turn.accept("시청해 주셔서 감사합니다 멈춰", 3, 4)
    assert got is not None and "멈춰" in got.text


def test_end_silence_and_max_length_can_be_set():
    """끝 쉼 0.8초: 0.5초 쉬어도 한 마디로 이어진다. 최대 길이를 넘으면 버리고 센다 (12/14)."""
    voice, silence = b"\x10\x27" * BLOCK_SIZE, b"\x00\x00" * BLOCK_SIZE
    detector = SpeechSegment(-38, end_silence_s=0.8, max_s=2.0)
    got = []
    blocks = [voice] * 10 + [silence] * 26 + [voice] * 10 + [silence] * 40
    for i, b in enumerate(blocks):
        out = detector.feed(b, i * BLOCK_SECONDS)
        if out is not None:
            got.append(out)
    assert len(got) == 1  # 0.52초 쉼은 말 중간 쉼
    long = SpeechSegment(-38, end_silence_s=0.8, max_s=2.0)
    for i, b in enumerate([voice] * 120 + [silence] * 41):
        assert long.feed(b, i * BLOCK_SECONDS) is None
    assert long.dropped_long == 1


def test_tail_must_be_shorter_than_end_silence():
    with pytest.raises(ValueError):
        SpeechSegment(-38, tail_s=0.5, end_silence_s=0.5)
    with pytest.raises(ValueError):
        SpeechSegment(-38, end_silence_s=1.0, max_s=1.0)


# ---- 12/14 실물 마이크: Whisper 가 "써스데이" 를 영어 · 비슷한 한글로 적음 ----
@pytest.mark.parametrize(
    ("text", "rest"),
    [
        ("sustain, T 조각 줘", "T 조각 줘"),  # 실물 기록
        ("Cersei.", ""),  # 실물 기록
        ("sustainable", ""),  # 실물 기록 (로봇 말 도중 부름)
        ("Thirsty L 조각 줘", "L 조각 줘"),
        ("서스테인, 불 켜", "불 켜"),  # 두 군데 다름 (ㄷ → ㅌ, 끝소리 ㄴ)
        ("서수데이 불 켜", "불 켜"),
    ],
)
def test_wake_word_written_in_english_or_two_sounds_off(text, rest):
    turn = VoiceTurn()
    assert turn.addressed(text)
    if rest:
        assert turn.accept(text, 0.0, 1.0) == VoiceInput(rest)


@pytest.mark.parametrize(
    "text",
    [
        "this is a pen",
        "Sunday 불 켜",
        "Saturday",
        "success",
        "stop",
        "사실대로 말해",
        "스스로 해",
        "서울에서 왔어",
        "sustainability를 봐",  # 영어 뒤에 글자가 바로 붙음
    ],
)
def test_other_english_or_korean_words_do_not_wake(text):
    assert not VoiceTurn().addressed(text)


@pytest.mark.parametrize("word", ["system", "sister", "society", "assist", "sustainability"])
def test_common_words_are_not_a_wake(word):
    assert not VoiceTurn().addressed(word + " 그래프 보여 줘")


def test_custom_name_does_not_enable_english_aliases():
    assert not VoiceTurn(("목요일",)).addressed("Cersei 그래프 보여 줘")


@pytest.mark.parametrize(
    ("plain", "hinted"),
    [
        ("빨간 조각 안 가져다 줘", "빨간 조각 가져다 줘"),
        ("T조각을 가져오지 말아 줘", "T조각을 가져와 줘"),
        ("A 조각 가져올 필요 없어", "A 조각 가져올 필요 있어"),
        ("조각 좀 가져다 줘", "T 조각 좀 가져다 줘"),
        ("티 조각 주세요", "L 조각 주세요"),
        ("써스데이 노란 조각 줘", "써스데이 파란 조각 줘"),
        ("부위 조각 하나만 내 쪽으로 건네줘.", "이 조각 하나만 내 쪽으로 건네줘."),
        ("써스데이, B 조각을 S2에 놓아 줘", "써스데이, B 조각을 S3에 놓아 줘"),
        ("T 조각을 에스 삼에 놔 줘", "T 조각을 S4에 놔 줘"),
        ("빨간 조각 주지 마", "빨간 조각 줘"),
        ("하던 일 멈춰 줘", "하던 일 해 줘"),
    ],
)
def test_prompt_does_not_change_a_target_or_remove_a_refusal(plain, hinted):
    assert voice.pick_prompted(plain, hinted, 1.0) == plain


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("S 삼에 놓아 줘", "S3에 놓아 줘"),
        ("H 투 칸", "H2 칸"),
        ("USB S 삼각형", "USB S 삼각형"),
    ],
)
def test_spoken_slot_after_letter(raw, want):
    assert voice.fix_heard(raw) == want


def test_hint_can_only_restore_a_name():
    turn = VoiceTurn()
    assert turn.wake_from_hint("소스디", "써스데이, T 조각 줘") == "써스데이"
    assert turn.wake_from_hint("서비스", "써스데이") is None
    assert turn.wake_from_hint("소스디 보여 줘", "써스데이") is None
    turn.question_started("1")
    assert turn.wake_from_hint("소스디", "써스데이") is None


@pytest.mark.parametrize("name", ["써스디", "서스디", "소스디", "써스데", "서스 데"])
def test_short_whisper_wake_forms_preserve_following_speech(name):
    assert VoiceTurn().addressed(name)
    assert VoiceTurn().accept(f"{name}，안녕", 0, 1) == VoiceInput("안녕")
    assert not VoiceTurn(("목요일",)).addressed(name)


@pytest.mark.parametrize("speech", ["서비스 안녕", "써스데이터", "소스디자인"])
def test_short_wake_forms_need_a_word_boundary(speech):
    assert not VoiceTurn().addressed(speech)


def test_clipped_wake_stay_is_limited_to_a_greeting():
    turn = VoiceTurn()
    assert turn.accept("스테이 안녕.", 0, 1) == VoiceInput("안녕.")
    assert not VoiceTurn().addressed("스테이 노란 조각 줘")
    assert not VoiceTurn(("목요일",)).addressed("스테이 안녕.")
