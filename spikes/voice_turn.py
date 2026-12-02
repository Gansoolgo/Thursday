"""호출어와 질문 응답을 구분하는 음성 입력 실험용 로직."""

import re
from dataclasses import dataclass
from enum import Enum

from app.core.estop import STOP_WORDS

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
        self._wake = re.compile(
            r"^(?:" + "|".join(re.escape(word) for word in wake_words) + r")(?=$|[\s,!.?])",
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

    def accept(self, text: str, started_at: float, finished_at: float) -> VoiceInput | None:
        """시간은 동일한 단조 시계 기준. 음성 출력과 겹친 발화는 버린다."""
        if started_at > finished_at:
            return None
        text = text.strip()
        wake = self._wake.match(text)
        addressed = text[wake.end():].lstrip(" ,!.?") if wake else text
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
        if self.state is Listening.ANSWER:
            result = VoiceInput(text, self._question_id)
            self.reset()
            return result
        if self.state is Listening.COMMAND:
            self.reset()
            return VoiceInput(text)

        if wake is None:
            return None
        if addressed:
            return VoiceInput(addressed)
        self.state = Listening.COMMAND
        self._listen_from = finished_at
        self._deadline = finished_at + self._timeout_s
        return None
