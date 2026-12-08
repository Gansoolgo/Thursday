"""Thursday가 문장을 소리 내어 말한다.

Windows는 내장 음성(System.Speech), 그 밖의 OS와 테스트는 mock이다.
문장은 명령줄이 아니라 환경 변수로만 넘긴다. 음성 원본은 파일로 남기지 않는다.
"""

import os
import subprocess
import sys
import threading
import time

NO_VOICE_MESSAGE = "한국어 음성이 설치돼 있지 않습니다"

TEXT_ENV = "THURSDAY_SPEAKER_TEXT"
CULTURE_ENV = "THURSDAY_SPEAKER_CULTURE"

# 하위 프로세스에 넘기는 환경 변수. PowerShell이 도는 데 필요한 것만 허용하고
# 나머지(비밀값 포함)는 넘기지 않는다.
_PASSTHROUGH_ENV = (
    "PATH",
    "SystemRoot",
    "SYSTEMROOT",
    "windir",
    "WINDIR",
    "ComSpec",
    "PATHEXT",
    "TEMP",
    "TMP",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "ProgramData",
    "ProgramFiles",
    "ProgramFiles(x86)",
    "PSModulePath",
)

_NO_VOICE_EXIT_CODE = 3

_SELECT_VOICE = (
    "$voice = $synth.GetInstalledVoices() "
    f"| Where-Object {{ $_.Enabled -and $_.VoiceInfo.Culture.Name -eq $env:{CULTURE_ENV} }} "
    "| Select-Object -First 1; "
)

_SAY_SCRIPT = (
    "Add-Type -AssemblyName System.Speech; "
    "$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
    + _SELECT_VOICE
    + f"if (-not $voice) {{ exit {_NO_VOICE_EXIT_CODE} }}; "
    "$synth.SelectVoice($voice.VoiceInfo.Name); "
    f"$synth.Speak($env:{TEXT_ENV})"
)

_CHECK_SCRIPT = (
    "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
    "Add-Type -AssemblyName System.Speech; "
    "$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
    + _SELECT_VOICE
    + "if ($voice) { Write-Output $voice.VoiceInfo.Name }"
)


def _powershell_command(script):
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script]


class WindowsSpeaker:
    """Windows 내장 음성으로 말한다."""

    def __init__(self, culture="ko-KR", timeout_s=30.0, run=subprocess.run, popen=subprocess.Popen):
        self.culture = culture
        self.timeout_s = timeout_s
        self._run = run
        self._popen = popen
        self._proc = None  # 지금 말하는 PowerShell (stop 으로 끊는다)
        self._cut = False
        self._lock = threading.Lock()
        self.last_error = ""

    def stop(self):
        """하던 말을 끊는다 (끼어들기, 작업 3.4). 말하는 중이 아니면 아무것도 안 한다."""
        with self._lock:
            self._cut = True
            proc = self._proc
        if proc is not None:
            try:
                proc.kill()
            except OSError:
                pass

    def _say_run(self, cmd, **kw):
        """subprocess.run 과 같은 결과. 기본(진짜 run)일 때는 끊을 수 있게 Popen 으로 돌린다."""
        if self._run is not subprocess.run:  # 시험용 가짜 run
            return self._run(cmd, **kw)
        timeout = kw.pop("timeout")
        kw.pop("capture_output", None)
        with self._popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw) as proc:
            with self._lock:
                self._proc = proc
                cut = self._cut
            if cut:  # 시작하기 전에 이미 끊으라고 했다
                proc.kill()
            try:
                out, err = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                raise
            finally:
                with self._lock:
                    self._proc = None
        return subprocess.CompletedProcess(cmd, proc.returncode, out, err)

    def _env(self, text=None):
        env = {key: os.environ[key] for key in _PASSTHROUGH_ENV if key in os.environ}
        env[CULTURE_ENV] = self.culture
        if text is not None:
            env[TEXT_ENV] = text
        return env

    def say(self, text):
        """말이 끝날 때까지 기다린다. 성공이면 True, 실패면 False와 last_error."""
        if not text:
            return True
        with self._lock:
            self._cut = False
        try:
            result = self._say_run(
                _powershell_command(_SAY_SCRIPT),
                env=self._env(text),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout_s,
            )
        except subprocess.TimeoutExpired:
            self.last_error = f"말하기 시간 초과 ({self.timeout_s}초)"
            return False
        except FileNotFoundError:
            self.last_error = "PowerShell을 찾을 수 없습니다"
            return False
        except (OSError, ValueError) as error:  # ValueError: 환경 변수에 넣을 수 없는 글자 (NUL 등)
            self.last_error = f"말하기 실행 오류: {error}"
            return False
        if self._cut:  # 끼어들기로 끊었다 — 실패가 아니다
            return True
        if result.returncode == _NO_VOICE_EXIT_CODE:
            self.last_error = NO_VOICE_MESSAGE
            return False
        if result.returncode != 0:
            detail = (result.stderr or "").strip()
            self.last_error = f"말하기 실패 (종료 코드 {result.returncode})"
            if detail:
                self.last_error += f": {detail}"
            return False
        return True

    def check(self):
        """설치된 음성 중 culture가 있으면 (True, 음성 이름), 없으면 (False, 이유)."""
        try:
            result = self._run(
                _powershell_command(_CHECK_SCRIPT),
                env=self._env(),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout_s,
            )
        except subprocess.TimeoutExpired:
            return False, f"음성 확인 시간 초과 ({self.timeout_s}초)"
        except FileNotFoundError:
            return False, "PowerShell을 찾을 수 없습니다"
        except (OSError, ValueError) as error:
            return False, f"음성 확인 실행 오류: {error}"
        if result.returncode != 0:
            return False, f"음성 확인 실패 (종료 코드 {result.returncode})"
        name = (result.stdout or "").strip()
        if not name:
            return False, NO_VOICE_MESSAGE
        return True, name


class MockSpeaker:
    """소리 없이 말한 문장만 기록한다. Windows가 아닌 OS와 테스트용이다."""

    def __init__(self, delay_s=0.0):
        self.delay_s = delay_s
        self.said = []
        self.stops = 0  # stop() 이 불린 횟수 (끼어들기 시험용, 소리가 없으니 끊을 것도 없다)
        self.last_error = ""

    def say(self, text):
        if not text:
            return True
        self.said.append(text)
        if self.delay_s > 0:
            time.sleep(self.delay_s)
        return True

    def stop(self):
        self.stops += 1

    def check(self):
        return True, "mock"


def make_speaker(kind=None):
    """kind가 "windows"/"mock"이면 그대로, None이면 OS를 보고 고른다."""
    if kind == "windows":
        return WindowsSpeaker()
    if kind == "mock":
        return MockSpeaker()
    if kind is None:
        return WindowsSpeaker() if sys.platform == "win32" else MockSpeaker()
    raise ValueError(f"알 수 없는 speaker 종류: {kind}")
