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


# ---- 작업 3.4: 끼어들기 — 미리 만든 소리도 끊는다 ----
def test_stop_cuts_the_ready_sound_and_the_windows_voice(tmp_path):
    import threading

    class StoppableBase(Base):
        stops = 0

        def stop(self):
            StoppableBase.stops += 1

    o = opts(tmp_path)
    tv.wav_path(o, "긴 문장이에요.").write_bytes(b"x")
    started = threading.Event()
    voice = None

    def slow_play(path):
        started.set()
        assert voice._cut.wait(2.0)  # stop() 이 오면 바로 끝난다

    voice = tv.CachedVoice(StoppableBase(), o, play=slow_play)
    out = []
    t = threading.Thread(target=lambda: out.append(voice.say("긴 문장이에요.")))
    t.start()
    assert started.wait(2.0)
    voice.stop()
    t.join(2.0)
    assert out == [True] and StoppableBase.stops == 1


def test_stop_without_a_stoppable_base_is_fine(tmp_path):
    tv.CachedVoice(Base(), opts(tmp_path)).stop()


def test_play_wav_stops_early_when_cut(tmp_path, monkeypatch):
    import threading
    import types
    import wave

    calls = []
    fake = types.SimpleNamespace(
        SND_FILENAME=1, SND_NODEFAULT=2, SND_ASYNC=4, PlaySound=lambda s, f: calls.append((s, f))
    )
    monkeypatch.setitem(sys.modules, "winsound", fake)
    path = tmp_path / "a.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(bytes(16000 * 2 * 5))  # 5초
    cut = threading.Event()
    cut.set()
    tv.play_wav(path, cut)  # 바로 끊김 — 5초 기다리지 않는다
    assert calls == [(str(path), 1 | 2 | 4), (None, 0)]
