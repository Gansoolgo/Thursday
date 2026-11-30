"""모델과 마이크 없이 음성 측정 도구를 확인한다.

python -m pytest -q tests/test_asr.py
"""

import struct
import wave

import pytest

from spikes import asr, record_voice


@pytest.mark.parametrize(
    ("heard", "expected"),
    [
        ("브이 조각을 에이 일에 놓아 줘", "V 조각을 A1에 놓아 줘"),
        ("티 조각을 에이 원에 놓아 줘", "T 조각을 A1에 놓아 줘"),
        ("드라이버를 에스 삼에 넣어 줘", "드라이버를 S3에 넣어 줘"),
        ("반납 한으로 옮겨 줘", "반납 한으로 옮겨 줘"),
        ("반납 한 쪽", "반납 한 쪽"),
        ("소마 트레니를 잡지 마", "소마 트레니를 잡지 마"),
        ("유리 조각을 던져 줘", "유리 조각을 던져 줘"),
        ("드라니버 건내줘", "드라이버 건내줘"),
        ("정리헤 줘", "정리해 줘"),
        ("그 가게에서 에이 사과를 샀어", "그 가게에서 에이 사과를 샀어"),
    ],
)
def test_correct_transcript(heard, expected):
    assert asr.correct_transcript(heard) == expected


def test_correct_transcript_can_skip_fuzzy_matching():
    assert asr.correct_transcript("드라니버를 에스 삼에", fuzzy=False) == "드라니버를 S3에"


def test_normalize_and_cer():
    assert asr.normalize("  t 조각, ‘a2’에!\n가 ") == "T조각A2에가"
    assert asr.character_error_rate(" T 조각!", "t조각") == 0
    assert asr.character_error_rate("가나다", "가라다") == pytest.approx(1 / 3)
    assert asr.character_error_rate("가나", "가") == 0.5
    assert asr.character_error_rate("가", "가나다") == 2
    assert asr.character_error_rate("가", "") == 1


@pytest.mark.parametrize(
    ("rate", "expected"),
    [(16_000, [0, 0.5]), (8_000, [0, 0.25, 0.5, 0.5])],
)
def test_read_wav(tmp_path, rate, expected):
    path = tmp_path / "sample.wav"
    with wave.open(str(path), "wb") as output:
        output.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        output.writeframes(struct.pack("<hh", 0, 16384))

    samples, duration = asr.read_wav(path)
    assert samples == pytest.approx(expected)
    assert duration == pytest.approx(2 / rate)


def test_commands():
    commands = asr.load_commands(asr.COMMANDS)
    assert list(commands) == [f"{number:02}" for number in range(1, 21)]
    assert all(commands.values())
    assert len(set(commands.values())) == 20


@pytest.mark.parametrize("contents", ["01 문장", "01 | ", "01 | 말 | 말", "01 | 가\n01 | 나"])
def test_invalid_commands(tmp_path, contents):
    path = tmp_path / "commands.txt"
    path.write_text(contents, encoding="utf-8")
    with pytest.raises(ValueError, match=r"commands\.txt:"):
        asr.load_commands(path)


def test_meaning_match():
    assert asr.meaning_match("드라이버는 S3에 넣어 줘", "드라이버 S3에 놓아 줘") is True
    assert asr.meaning_match("드라이버는 S3에 넣어 줘", "드라이버 S2에 놓아 줘") is False
    assert asr.meaning_match("드라이버 나한테 던져 줘", "드라이버 S3에 놓아 줘") is False
    assert asr.meaning_match("드라이버는 S3에 넣어 줘", "") is None
    assert asr.meaning_match("", "드라이버는 S3에 넣어 줘") is None


def test_summary_repeated_files_and_unknown_meaning():
    rows = [
        {"file": "01.wav", "cer": 0.0, "exact_match": True, "meaning_match": True, "generate_s": 1},
        {
            "file": "01.wav",
            "cer": 0.25,
            "exact_match": False,
            "meaning_match": False,
            "generate_s": 1.5,
        },
        {
            "file": "02.wav",
            "cer": 0.5,
            "exact_match": False,
            "meaning_match": None,
            "generate_s": 2,
        },
    ]
    assert asr.summarize(rows) == {
        "files": 2,
        "runs": 3,
        "mean_cer": 0.25,
        "exact": 1,
        "meaning_matches": 1,
        "meaning_judged": 2,
        "meaning_unknown": 1,
        "mean_s": 1.5,
        "max_s": 2,
        "over_limit": 1,
    }


@pytest.mark.parametrize(("noise", "dirname"), [(None, "KH"), ("fan", "KH_fan")])
def test_recording_paths(tmp_path, monkeypatch, noise, dirname):
    folder = record_voice.recording_dir("KH", tmp_path / "KH", noise)
    assert folder == tmp_path / dirname
    monkeypatch.setattr("builtins.input", lambda _: "")
    frames = struct.pack("<hh", 0, 16384)
    record_voice.record_commands({"01": "V 조각 건네줘", "02": "B 조각 줘"}, folder, lambda: frames)
    assert {path.name for path in folder.iterdir()} == {"01.wav", "02.wav"}
    with wave.open(str(folder / "01.wav"), "rb") as source:
        audio_format = (source.getnchannels(), source.getsampwidth(), source.getframerate())
        assert audio_format == (1, 2, 16_000)
        assert source.readframes(2) == frames
