"""바탕화면 앱의 목소리(desktop/thursday_voice.py) 시험 (소리 · 모델 없이)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop"))

import thursday_voice as tv  # noqa: E402


class Base:
    def __init__(self, ok=True):
        self.said, self.ok, self.last_error = [], ok, ""

    def say(self, text):
        self.said.append(text)
        return self.ok

    def check(self):
        return self.ok, "Microsoft Heami Desktop"


def opts(tmp_path):
    return {"name": "F1", "steps": 16, "speed": 1.05, "cache": str(tmp_path)}


def test_ready_sound_is_played_without_windows_voice(tmp_path):
    base, played = Base(), []
    o = opts(tmp_path)
    tv.wav_path(o, "네, 말씀하세요.").write_bytes(b"x")
    assert tv.CachedVoice(base, o, play=played.append).say("네, 말씀하세요.") is True
    assert played == [tv.wav_path(o, "네, 말씀하세요.")] and base.said == []


def test_missing_sound_speaks_now_with_windows_voice_and_remembers(tmp_path):
    base = Base()
    o = opts(tmp_path)
    voice = tv.CachedVoice(base, o, play=lambda p: (_ for _ in ()).throw(AssertionError))
    assert voice.say("티 조각을 가져올게요.") is True
    voice.say("티 조각을 가져올게요.")
    assert base.said == ["티 조각을 가져올게요."] * 2
    assert tv.read_misses(o) == ["티 조각을 가져올게요."]


def test_broken_sound_still_speaks_and_reports_windows_error(tmp_path):
    base = Base(ok=False)
    base.last_error = "말하기 실패"
    o = opts(tmp_path)
    tv.wav_path(o, "멈췄어요.").write_bytes(b"x")

    def broken(path):
        raise RuntimeError("재생 실패")

    voice = tv.CachedVoice(base, o, play=broken)
    assert voice.say("멈췄어요.") is False
    assert base.said == ["멈췄어요."] and voice.last_error == "말하기 실패"


def test_empty_text_does_nothing(tmp_path):
    base = Base()
    assert tv.CachedVoice(base, opts(tmp_path)).say("") is True
    assert base.said == [] and tv.read_misses(opts(tmp_path)) == []


def test_voice_setting_changes_file_name(tmp_path):
    o = opts(tmp_path)
    assert tv.wav_path(o, "가") != tv.wav_path({**o, "name": "F2"}, "가")


def test_fixed_phrases_take_only_literal_spoken_sentences(tmp_path):
    core = tmp_path / "app" / "core"
    core.mkdir(parents=True)
    (core / "a.py").write_text(
        """say("알겠어요.")
ask(f"{x} 할까요?")
R(say="취소했어요.")
log("설정 오류")
""",
        encoding="utf-8",
    )
    assert sorted(tv.fixed_phrases(tmp_path)) == ["알겠어요.", "취소했어요."]
