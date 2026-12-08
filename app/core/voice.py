"""음성 입력 로직: 호출어 판단, 말 조각 자르기, 자기 목소리 거르기, WAV 감싸기.

마이크 · Whisper · 스레드 연결은 여기 두지 않는다.
"""

import io
import math
import re
import sys
import threading
import wave
from array import array
from collections import deque
from dataclasses import dataclass
from enum import Enum

from app.core.estop import STOP_WORDS

SAMPLE_RATE = 16_000
BLOCK_SIZE = 320
BLOCK_SECONDS = BLOCK_SIZE / SAMPLE_RATE
END_SILENCE_BLOCKS = 25
MAX_BLOCKS = 300

STOP = {*STOP_WORDS, "멈춰요"}


class Listening(Enum):
    WAKE = "wake"
    COMMAND = "command"
    SPEAKING = "speaking"
    ANSWER = "answer"


@dataclass(frozen=True)
class VoiceInput:
    text: str
    question_id: str | None = None
    stop: bool = False


class VoiceTurn:
    """오디오는 받지 않고, 녹음 시작·종료 시각과 인식 결과로 입력을 고른다."""

    def __init__(self, wake_words=("써스데이", "Thursday"), timeout_s=8.0):
        wake_words = tuple(word.strip() for word in wake_words)
        if not wake_words or any(not word for word in wake_words) or not timeout_s > 0:
            raise ValueError("호출어와 양수인 대기 시간이 필요합니다.")
        # 글자 사이 띄어쓰기는 무시한다 — Whisper 가 "써스 데이" 로 적어도 호출어 (작업 3.4)
        spaced = (r"\s*".join(re.escape(ch) for ch in word.replace(" ", "")) for word in wake_words)
        self._wake = re.compile(
            r"^(?:" + "|".join(spaced) + r")(?=$|[\s,!.?])",
            re.IGNORECASE,
        )
        self._timeout_s = timeout_s
        self.state = Listening.WAKE
        self._question_id = None
        self._listen_from = 0.0
        self._deadline = 0.0

    def reset(self):
        self.state = Listening.WAKE
        self._question_id = None
        self._listen_from = 0.0
        self._deadline = 0.0

    def question_started(self, question_id: str):
        self.reset()
        self._question_id = question_id
        self.state = Listening.SPEAKING

    def question_finished(self, question_id: str, now: float):
        if self.state is Listening.SPEAKING and question_id == self._question_id:
            self.state = Listening.ANSWER
            self._listen_from = now
            self._deadline = now + self._timeout_s

    def expire(self, now: float):
        if self.state in (Listening.COMMAND, Listening.ANSWER) and now > self._deadline:
            self.reset()

    def addressed(self, text: str) -> bool:
        """말이 호출어로 시작하는가 (끼어들기 판단용). 대화 상태는 안 바꾼다."""
        return self._wake.match(text.strip()) is not None

    def open_follow_up(self, now: float, seconds: float) -> None:
        """이어 말하기 창 (작업 3.4): 대기 상태일 때만 seconds 동안 호출어 없이 받는다.

        질문 중(SPEAKING · ANSWER)이면 그 규칙을 그대로 둔다. now 전에 시작한 말은 받지 않는다.
        """
        if seconds <= 0 or self.state is not Listening.WAKE:
            return
        self.state = Listening.COMMAND
        self._listen_from = now
        self._deadline = now + seconds

    def is_stop_text(self, text: str) -> bool:
        """말 전체가 정지 말("멈춰" 류)인가. 호출어가 붙어도 된다. 대화 상태는 안 바꾼다."""
        text = text.strip()
        wake = self._wake.match(text)
        addressed = text[wake.end() :].lstrip(" ,!.?") if wake else text
        return addressed.lower().rstrip(".!?").strip() in STOP

    def accept(self, text: str, started_at: float, finished_at: float) -> VoiceInput | None:
        """시간은 동일한 단조 시계 기준. 음성 출력과 겹친 발화는 버린다."""
        if started_at > finished_at:
            return None
        text = text.strip()
        wake = self._wake.match(text)
        addressed = text[wake.end() :].lstrip(" ,!.?") if wake else text
        if addressed.lower().rstrip(".!?").strip() in STOP:
            self.reset()
            return VoiceInput(addressed, stop=True)
        if self.state in (Listening.COMMAND, Listening.ANSWER):
            if started_at < self._listen_from:
                return None
            if started_at > self._deadline:
                self.reset()
            elif finished_at > self._deadline:
                self.reset()
                return None
        if self.state is Listening.SPEAKING:
            return None

        if not text:
            return None
        if self.state in (Listening.ANSWER, Listening.COMMAND):
            if not addressed:
                return None  # 호출어만 또 불렀다 — 창은 그대로 두고 다음 말을 기다린다
            question_id = self._question_id if self.state is Listening.ANSWER else None
            self.reset()
            return VoiceInput(addressed, question_id)  # 호출어는 떼고 넘긴다

        if wake is None:
            return None
        if addressed:
            return VoiceInput(addressed)
        self.state = Listening.COMMAND
        self._listen_from = finished_at
        self._deadline = finished_at + self._timeout_s
        return None


class SpeechSegment:
    """음량과 0.5초 무음으로 발화를 분리한다. 긴 소리는 끝날 때까지 버린다.

    pre_roll_s: 큰 소리가 나기 전 이만큼(문턱 아래 첫소리 "ㅆ" · "ㅎ")을 앞에 붙인다 (작업 3.4).
    tail_s: 끝 무음 0.5초 중 이만큼은 자르지 않고 남긴다 (끝소리가 작게 사라지는 말).
    둘 다 0 이면 예전과 같다. 시각(started_at · finished_at)도 붙인 만큼 넓어진다.
    """

    def __init__(self, threshold_dbfs, pre_roll_s: float = 0.0, tail_s: float = 0.0):
        if pre_roll_s < 0 or not 0 <= tail_s < END_SILENCE_BLOCKS * BLOCK_SECONDS:
            raise ValueError("앞 여유는 0 이상, 뒤 여유는 0 이상 0.5초 미만이어야 합니다.")
        self.threshold = 32768 * 10 ** (threshold_dbfs / 20)
        self.pre_blocks = round(pre_roll_s / BLOCK_SECONDS)
        self.tail_blocks = round(tail_s / BLOCK_SECONDS)
        self._pre: deque = deque(maxlen=max(self.pre_blocks, 1))
        self.reset()

    def reset(self):
        self.samples = array("h")
        self.started_at = 0.0
        self.blocks = 0
        self.quiet = 0
        self.discard = False
        self._pre.clear()  # 앞 말 조각의 꼬리를 다음 조각 앞 여유로 다시 쓰지 않는다

    def feed(self, data, finished_at):
        block = array("h")
        block.frombytes(data)
        if not block:
            return None
        loud = math.sqrt(sum(x * x for x in block) / len(block)) >= self.threshold
        if not self.blocks:
            if not loud:
                if self.pre_blocks:
                    self._pre.append(block)
                return None
            for old in self._pre:
                self.samples.extend(old)
            self.started_at = finished_at - (len(self.samples) + len(block)) / SAMPLE_RATE
            self._pre.clear()
        self.blocks += 1
        self.quiet = 0 if loud else self.quiet + 1
        if self.blocks > MAX_BLOCKS:
            self.discard = True
        if not self.discard:
            self.samples.extend(block)
        if self.quiet < END_SILENCE_BLOCKS:
            return None
        utterance = None
        if not self.discard and self.blocks - self.quiet >= 5:
            cut = self.quiet - min(self.tail_blocks, self.quiet)  # 끝 무음 중 잘라 낼 블록 수
            speech = self.samples[: len(self.samples) - cut * BLOCK_SIZE]
            utterance = speech, self.started_at, finished_at - cut * BLOCK_SECONDS
        self.reset()
        return utterance


class EchoGuard:
    """Thursday가 말하는 동안과 겹친 말 조각을 거른다 (자기 목소리를 명령으로 받지 않게)."""

    def __init__(self, tail_s: float = 0.3, keep: int = 20):
        if tail_s < 0 or keep < 1:
            raise ValueError("꼬리 시간은 0 이상, 기억 개수는 1 이상이어야 합니다.")
        self._tail_s = tail_s
        self._spans: deque[tuple[float, float]] = deque(maxlen=keep)
        self._open_since: float | None = None
        self._lock = threading.Lock()

    def speaking_started(self, t: float) -> None:
        """말하기 시작. 이미 말하는 중이면 처음 시작 시각을 유지한다."""
        with self._lock:
            if self._open_since is None:
                self._open_since = t

    def speaking_finished(self, t: float) -> None:
        """말하기 끝. 구간은 끝 시각에 꼬리 시간을 더한 곳까지다."""
        with self._lock:
            if self._open_since is None:
                return
            self._spans.append((self._open_since, t + self._tail_s))
            self._open_since = None

    def overlaps(self, started_at: float, finished_at: float) -> bool:
        """말 조각이 말하기 구간과 조금이라도 겹치면 True.

        말하는 중이면 시작 뒤의 모든 조각이 겹친다.
        """
        with self._lock:
            if self._open_since is not None and finished_at >= self._open_since:
                return True
            return any(started_at <= end and finished_at >= start for start, end in self._spans)


def samples_to_wav(samples, sample_rate: int = SAMPLE_RATE) -> bytes:
    """16비트 PCM 표본을 모노 WAV 바이트로 감싼다."""
    pcm = array("h", samples)
    if sys.byteorder == "big":
        pcm.byteswap()
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm.tobytes())
    return buffer.getvalue()
