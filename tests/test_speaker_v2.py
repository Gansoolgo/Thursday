"""app/hw/speaker.py 시험. run을 가짜로 바꿔 실제 PowerShell은 부르지 않는다."""

import subprocess
from types import SimpleNamespace

import pytest

from app.hw import speaker as speaker_module
from app.hw.speaker import MockSpeaker, WindowsSpeaker, make_speaker


class FakeRun:
    """호출 기록을 남기고 정해 둔 결과를 돌려주거나 예외를 던진다."""

    def __init__(self, returncode=0, stdout="", stderr="", error=None):
        self.result = SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)
        self.error = error
        self.calls = []

    def __call__(self, command, **kwargs):
        self.calls.append((command, kwargs))
        if self.error is not None:
            raise self.error
        return self.result


def test_say_command_and_text_only_in_env():
    run = FakeRun()
    speaker = WindowsSpeaker(run=run)

    assert speaker.say("안녕하세요") is True

    command, kwargs = run.calls[0]
    assert command[0] == "powershell.exe"
    assert command[1] == "-NoProfile"
    assert "-NonInteractive" in command
    assert all("안녕하세요" not in part for part in command)
    assert kwargs["env"]["THURSDAY_SPEAKER_TEXT"] == "안녕하세요"
    assert kwargs["env"]["THURSDAY_SPEAKER_CULTURE"] == "ko-KR"


def test_special_characters_never_appear_in_command_line():
    run = FakeRun()
    speaker = WindowsSpeaker(run=run)
    text = "He said \"hi\"; 'x' $env:PATH `whoami` $(calc)"

    assert speaker.say(text) is True

    command, kwargs = run.calls[0]
    assert all(text not in part for part in command)
    assert all("whoami" not in part and "calc" not in part for part in command)
    assert kwargs["env"]["THURSDAY_SPEAKER_TEXT"] == text


def test_secret_env_is_not_passed(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "secret-value")
    monkeypatch.setenv("PATH", "/usr/bin")
    run = FakeRun()

    WindowsSpeaker(run=run).say("안녕")

    env = run.calls[0][1]["env"]
    assert "OPENAI_API_KEY" not in env
    assert "secret-value" not in env.values()
    assert env["PATH"] == "/usr/bin"


def test_say_empty_text_does_nothing():
    run = FakeRun()
    speaker = WindowsSpeaker(run=run)

    assert speaker.say("") is True
    assert run.calls == []


def test_say_uses_timeout():
    run = FakeRun()
    WindowsSpeaker(timeout_s=7.5, run=run).say("안녕")

    assert run.calls[0][1]["timeout"] == 7.5


def test_say_timeout_returns_false():
    run = FakeRun(error=subprocess.TimeoutExpired(cmd="powershell.exe", timeout=1))
    speaker = WindowsSpeaker(run=run)

    assert speaker.say("안녕") is False
    assert "시간 초과" in speaker.last_error


def test_say_nonzero_exit_returns_false():
    run = FakeRun(returncode=1, stderr="boom")
    speaker = WindowsSpeaker(run=run)

    assert speaker.say("안녕") is False
    assert "1" in speaker.last_error
    assert "boom" in speaker.last_error


def test_say_powershell_missing_returns_false():
    run = FakeRun(error=FileNotFoundError("powershell.exe"))
    speaker = WindowsSpeaker(run=run)

    assert speaker.say("안녕") is False
    assert speaker.last_error


def test_say_no_korean_voice():
    run = FakeRun(returncode=3)
    speaker = WindowsSpeaker(run=run)

    assert speaker.say("안녕") is False
    assert speaker.last_error == "한국어 음성이 설치돼 있지 않습니다"


def test_check_voice_found():
    run = FakeRun(stdout="Microsoft Heami Desktop\r\n")
    speaker = WindowsSpeaker(run=run)

    assert speaker.check() == (True, "Microsoft Heami Desktop")
    command, kwargs = run.calls[0]
    assert command[0] == "powershell.exe"
    assert kwargs["env"]["THURSDAY_SPEAKER_CULTURE"] == "ko-KR"


def test_check_voice_missing():
    speaker = WindowsSpeaker(run=FakeRun(stdout="\r\n"))

    ok, reason = speaker.check()

    assert ok is False
    assert reason == "한국어 음성이 설치돼 있지 않습니다"


def test_check_failures_return_false():
    assert WindowsSpeaker(run=FakeRun(returncode=1)).check()[0] is False
    assert WindowsSpeaker(run=FakeRun(error=FileNotFoundError())).check()[0] is False
    timeout = subprocess.TimeoutExpired(cmd="powershell.exe", timeout=1)
    assert WindowsSpeaker(run=FakeRun(error=timeout)).check()[0] is False


def test_custom_culture_goes_to_env():
    run = FakeRun()
    WindowsSpeaker(culture="en-US", run=run).say("hello")

    assert run.calls[0][1]["env"]["THURSDAY_SPEAKER_CULTURE"] == "en-US"


def test_make_speaker_by_platform(monkeypatch):
    monkeypatch.setattr(speaker_module.sys, "platform", "win32")
    assert isinstance(make_speaker(), WindowsSpeaker)

    monkeypatch.setattr(speaker_module.sys, "platform", "darwin")
    assert isinstance(make_speaker(), MockSpeaker)

    monkeypatch.setattr(speaker_module.sys, "platform", "linux")
    assert isinstance(make_speaker(), MockSpeaker)


def test_make_speaker_explicit_kind(monkeypatch):
    monkeypatch.setattr(speaker_module.sys, "platform", "darwin")
    assert isinstance(make_speaker("windows"), WindowsSpeaker)

    monkeypatch.setattr(speaker_module.sys, "platform", "win32")
    assert isinstance(make_speaker("mock"), MockSpeaker)


def test_make_speaker_unknown_kind():
    with pytest.raises(ValueError):
        make_speaker("unknown")


def test_mock_speaker_records_said():
    speaker = MockSpeaker()

    assert speaker.say("하나") is True
    assert speaker.say("둘") is True

    assert speaker.said == ["하나", "둘"]
    assert speaker.last_error == ""
    assert speaker.check()[0] is True


def test_mock_speaker_waits_delay(monkeypatch):
    sleeps = []
    monkeypatch.setattr(speaker_module.time, "sleep", sleeps.append)

    assert MockSpeaker(delay_s=0.5).say("안녕") is True
    assert sleeps == [0.5]


def test_text_that_cannot_go_into_the_environment_is_a_failed_say_not_an_exception():
    """[R4-F15] NUL 처럼 환경 변수에 못 넣는 글자도 말하기 실패(False + last_error)로 돌려준다."""
    run = FakeRun(error=ValueError("embedded null byte"))
    speaker = WindowsSpeaker(run=run)
    assert speaker.say("안녕\0") is False
    assert "embedded null byte" in speaker.last_error
    ok, why = WindowsSpeaker(run=run).check()
    assert ok is False and "embedded null byte" in why


# ---- 작업 3.4: 끼어들기 — 말하는 PowerShell 을 끊는다 ----
class FakePopen:
    """진짜 run 경로(Popen)를 흉내 낸다: kill 되면 communicate 가 바로 끝난다."""

    made = []

    def __init__(self, cmd, **kw):
        import threading as _t

        self.killed = _t.Event()
        self.returncode = None
        FakePopen.made.append(self)

    def communicate(self, timeout=None):
        if not self.killed.wait(timeout):
            raise subprocess.TimeoutExpired("powershell", timeout)
        self.returncode = 1
        return "", ""

    def kill(self):
        self.killed.set()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_stop_cuts_the_windows_voice_and_is_not_an_error():
    import threading as _t

    FakePopen.made.clear()
    spk = WindowsSpeaker(timeout_s=5.0, popen=FakePopen)
    out = []
    t = _t.Thread(target=lambda: out.append(spk.say("긴 문장")))
    t.start()
    for _ in range(200):
        if FakePopen.made and spk._proc is not None:
            break
        import time as _time

        _time.sleep(0.005)
    spk.stop()
    t.join(2.0)
    assert out == [True] and FakePopen.made[0].killed.is_set()


def test_stop_when_not_speaking_does_nothing_and_next_say_still_speaks():
    FakePopen.made.clear()
    spk = WindowsSpeaker(timeout_s=0.05, popen=FakePopen)
    spk.stop()
    assert spk.say("안녕") is False  # 가짜는 끝나지 않으니 시간 초과 — 앞의 stop 이 끊지 않았다
    assert "시간 초과" in spk.last_error
