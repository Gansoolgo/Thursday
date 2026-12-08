"""한방 v2 말 조각 자르기 측정 도구 — 모델 · 마이크 없이 가짜 소리로 확인한다.

python -m pytest -q tests/test_voice_v2_check.py
"""

import numpy as np
import pytest

from app.core.voice import SAMPLE_RATE
from spikes import voice_v2_check as vc


def _tone(seconds: float, dbfs: float) -> np.ndarray:
    """이 크기(RMS dBFS)의 440 Hz 소리."""
    n = int(seconds * SAMPLE_RATE)
    amp = 32768 * 10 ** (dbfs / 20) * np.sqrt(2)
    return amp * np.sin(2 * np.pi * 440 * np.arange(n) / SAMPLE_RATE)


def _quiet(seconds: float) -> np.ndarray:
    return np.zeros(int(seconds * SAMPLE_RATE))


def _clip(*parts) -> np.ndarray:
    return np.concatenate(parts).astype(np.int16)


# 조용 0.5초 → 약한 시작 0.1초(-45 dBFS, 기준 -38 보다 작음) → 말 0.6초(-25) → 조용 0.8초
SOFT = _clip(_quiet(0.5), _tone(0.1, -45), _tone(0.6, -25), _quiet(0.8))


def test_v2_segment_starts_at_the_loud_part_and_drops_the_soft_start():
    spans = vc.segments_v2(SOFT, -38.0)
    assert len(spans) == 1
    start, end = spans[0]
    assert start == pytest.approx(0.6 * SAMPLE_RATE, abs=vc.BLOCK)  # 약한 0.1초는 빠짐
    assert end == pytest.approx(1.2 * SAMPLE_RATE, abs=vc.BLOCK)  # 뒤 조용함도 빠짐


def test_v2_segment_is_found_even_if_the_recording_stops_right_after_speech():
    """녹음이 말 끝에서 바로 끝나도 v2 처럼 뒤 조용함을 이어 붙여 조각을 만든다."""
    spans = vc.segments_v2(_clip(_quiet(0.3), _tone(0.5, -25)), -38.0)
    assert len(spans) == 1


def test_padding_keeps_the_soft_start_and_a_short_tail():
    spans = vc.pad(vc.segments_v2(SOFT, -38.0), len(SOFT))
    start, end = spans[0]
    assert start <= int(0.5 * SAMPLE_RATE)  # 약한 시작(0.5~0.6초)이 들어옴
    assert end == pytest.approx(1.2 * SAMPLE_RATE + vc.POST_S * SAMPLE_RATE, abs=vc.BLOCK)


def test_padding_merges_overlaps_and_stays_inside_the_clip():
    assert vc.pad([(100, 2000), (3000, 5000)], 5200, pre_s=0.1, post_s=0.1) == [(0, 5200)]


def test_onset_ms_counts_the_soft_sound_just_before_the_segment():
    spans = vc.segments_v2(SOFT, -38.0)
    assert vc.onset_ms(SOFT, spans[0][0], -38.0) == pytest.approx(100, abs=25)


def test_level_dbfs():
    assert vc.level_dbfs(_clip(_tone(0.5, -25))) == pytest.approx(-25, abs=0.5)
    assert vc.level_dbfs(_clip(_quiet(0.5))) == -120.0
    assert vc.peak_dbfs(_clip(_tone(0.5, -25))) == pytest.approx(
        -22, abs=0.5
    )  # 사인파 최대 = RMS + 3 dB


def test_compare_gives_three_ways_and_their_error_rates():
    """가짜 인식: 받은 길이(초)로 글자를 정한다 → 세 방식이 다른 글자를 받는지 본다."""
    heard = []

    def fake(wav: bytes) -> dict:
        heard.append(len(wav))
        return {"text": "V 조각 건네줘" if len(wav) > 30_000 else "조각 건네줘", "silent": False}

    row = vc.compare(SOFT, "V 조각 건네줘", fake, -38.0)
    assert set(row["ways"]) == {"v2", "padded", "whole", "fixed"}
    assert row["ways"]["whole"]["cer"] == 0.0
    assert row["ways"]["v2"]["cer"] > 0.0  # 짧은 조각 → "조각 건네줘"
    assert row["segments"] == 1 and row["onset_ms"] > 0
    assert len(heard) == 4


def test_compare_with_no_segment_says_so():
    row = vc.compare(_clip(_quiet(1.0)), "V 조각 건네줘", lambda w: {"text": ""}, -38.0)
    assert row["segments"] == 0
    assert row["ways"]["v2"]["text"] == "" and row["ways"]["v2"]["cer"] == 1.0


def test_wake_ok():
    assert vc.wake_ok("써스데이, V 조각 줘")
    assert vc.wake_ok("Thursday V 조각 줘")
    assert not vc.wake_ok("스데이 V 조각 줘")


def test_summary_means_per_way():
    rows = [
        {"ways": {"v2": {"cer": 0.4}, "padded": {"cer": 0.2}, "whole": {"cer": 0.1}}},
        {"ways": {"v2": {"cer": 0.2}, "padded": {"cer": 0.0}, "whole": {"cer": 0.1}}},
    ]
    s = vc.summarize(rows)
    assert s["v2"]["cer"] == pytest.approx(0.3)
    assert s["padded"]["cer"] == pytest.approx(0.1)
    assert s["whole"]["n"] == 2


def test_fixed_way_hears_a_split_wake_word_again_with_the_command():
    """고친 방식: "써스데이," 조각을 잘못 들어도 뒤따르는 말과 붙여 다시 듣는다 (작업 3.4 (2))."""
    clip = _clip(_quiet(0.5), _tone(0.4, -25), _quiet(0.66), _tone(1.2, -25), _quiet(0.8))

    def fake(wav: bytes) -> dict:
        return {"text": "써스데이 설정 열어 줘" if len(wav) > 40000 else "Because the"}

    assert vc.fixed_text(clip, -38.0, fake) == "써스데이 설정 열어 줘"


def test_fixed_way_raises_soft_speech_before_recognition():
    heard = []

    def fake(wav: bytes) -> dict:
        x = np.frombuffer(wav[44:], np.int16).astype(float)
        heard.append(20 * np.log10(np.sqrt(np.mean(x**2)) / 32768))
        return {"text": "써스데이 불 켜"}

    vc.fixed_text(_clip(_quiet(0.5), _tone(1.0, -36), _quiet(0.8)), -38.0, fake)
    assert heard and heard[0] > -27
