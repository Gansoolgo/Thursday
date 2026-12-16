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

from app.core.estop import STOP_WORDS, is_stop_command

SAMPLE_RATE = 16_000
BLOCK_SIZE = 320
BLOCK_SECONDS = BLOCK_SIZE / SAMPLE_RATE
END_SILENCE_BLOCKS = 25  # 기본 끝 쉼 0.5초 (설정 voice.end_silence_s 로 바꾼다)
MAX_BLOCKS = 300  # 기본 최대 6초 (설정 voice.max_speech_s 로 바꾼다)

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


WAKE_FUZZ = 1  # 한글 호출어는 자음 · 모음이 이만큼 달라도 호출어로 본다 ("소스데이" · "서스테이")
WAKE_FUZZ_LONG = 2  # 네 글자 호출어("써스데이")는 둘까지 (12/14 실물: "소스테이" 류)
_WAKE_END = " ,!.?，。！？"
_SHORT_THURSDAY = ("서스디", "소스디", "써스디", "서스데", "써스데")
_SHORT_THURSDAY_RE = re.compile(
    r"^(?:" + "|".join(r"\s*".join(name) for name in _SHORT_THURSDAY) + r")(?=$|[\s,!.?，。！？])"
)
_LATIN_WORD = re.compile(r"[A-Za-z]+")


def english_wake(word: str) -> bool:
    """실물 시험에서 확인한 표기만 쓴다. system, sister 같은 일반 단어는 제외한다."""
    return word.lower() in {"thursday", "thirsty", "sustain", "sustainable", "cersei"}


def _is_hangul(ch: str) -> bool:
    return "가" <= ch <= "힣"


def _jamo(word: str) -> list[int]:
    """한글 낱자 번호: 음절마다 (첫소리, 가운뎃소리, 끝소리). 서로 다른 칸이라 섞이지 않는다."""
    out = []
    for ch in word:
        i = ord(ch) - 0xAC00
        out += [i // 588, 100 + (i % 588) // 28, 200 + i % 28]
    return out


def _edits(a: list[int], b: list[int]) -> int:
    """a 를 b 로 바꾸는 가장 적은 고침 수 (넣기 · 빼기 · 바꾸기)."""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (x != y))
    return row[-1]


# ---- 예문(initial_prompt) 을 준 인식 결과를 믿을지 ----
PROMPT_MAX_DIFF = 0.45  # 예문 없이 들은 말과 이만큼(비율)까지 다르면 예문 쪽을 쓴다
# 저장한 말 38개: 예문이 고친 말은 0.42 이하, 잡음을 예문 속 명령으로 지어낸 말은 0.52 이상
_LETTER = {
    "A": "에이", "B": "비", "C": "씨", "D": "디", "E": "이", "F": "에프", "G": "지",
    "H": "에이치", "I": "아이", "J": "제이", "K": "케이", "L": "엘", "M": "엠", "N": "엔",
    "O": "오", "P": "피", "Q": "큐", "R": "알", "S": "에스", "T": "티", "U": "유", "V": "브이",
    "W": "더블유", "X": "엑스", "Y": "와이", "Z": "지",
}  # fmt: skip


def _sound(text: str) -> list[int]:
    """비교용 소리 번호: 영어 글자 → 한글 이름 → 낱자, 숫자는 그대로 (띄어쓰기 · 부호는 뺌)."""
    out: list[int] = []
    for ch in "".join(_LETTER.get(c, c) for c in text.upper()):
        if _is_hangul(ch):
            out += _jamo(ch)
        elif ch.isdigit():
            out.append(1000 + int(ch))
    return out


def asr_diff(a: str, b: str) -> float:
    """두 인식 결과가 다른 정도 (0 = 같음, 1 = 전부 다름)."""
    sa, sb = _sound(a), _sound(b)
    longest = max(len(sa), len(sb))
    return 0.0 if longest == 0 else _edits(sa, sb) / longest


_ASR_PIECE = re.compile(r"(?<![가-힣A-Za-z])([VLTZABP]|브이|엘|티|제트|에이|비|피)\s*조각", re.I)
_ASR_SLOT = re.compile(r"(?<![A-Za-z])([SH])\s*([1-9])(?!\d)", re.I)
_NEGATION = re.compile(
    r"말고|하지마|지마|지말|필요없|하지않|안해|안돼|아니|취소|그만|멈|정지|중단|싫"
)


def _targets(text: str) -> tuple:
    """명시한 조각과 칸을 비교한다. 확인되지 않은 이름을 새로 만들어 내지 않는다."""
    letters = dict(zip(("브이", "엘", "티", "제트", "에이", "비", "피"), "VLTZABP", strict=True))
    names = [letters.get(v, v.upper()) for v in _ASR_PIECE.findall(text)]
    colors = re.findall(r"빨[강간]|주황|노[랑란]|파[랑란]|초록|보라|갈색", text)
    return names, _ASR_SLOT.findall(fix_heard(text).upper()), [c[0] for c in colors]


def pick_prompted(plain: str, prompted: str, max_diff: float = PROMPT_MAX_DIFF) -> str:
    """예문 쪽 결과가 예문 없는 결과와 가까우면 예문 쪽, 멀면(지어낸 말) 예문 없는 쪽."""
    if asr_diff(plain, prompted) > max_diff:
        return plain
    if plain == prompted:
        return plain
    # 예문 때문에 거절·정지가 사라지거나 조각과 칸이 달라지는 경우를 막는다.
    if (
        _NEGATION.search(re.sub(r"\s+", "", plain))
        or re.search(r"\b안\b", plain)
        or is_stop_command(plain)
    ):
        return plain
    if re.search(r"부위\s*조각", plain) and re.search(r"(?<![가-힣])이\s*조각", prompted):
        return plain  # '브이'를 잘못 들은 경우에도 지시어 '이 조각'으로 바꾸지 않는다.
    for before, after in zip(_targets(plain), _targets(prompted), strict=True):
        if before != after and (before or "조각" in plain):
            return plain
    return prompted


# Whisper 가 잡음 · 조용한 소리에서 지어내는 말 (방송 자막 말투). 작업 3.4 에서 잡음을
# "감사합니다." 로 적었다. 호출어 없이 들어오면(이어 말하기 · 대답 창) 사람 말로 보지 않는다.
_NOISE_EXACT = {
    "감사합니다", "고맙습니다", "thankyou", "thanks", "you", "the", "becausethe", "bye", "cd",
    "아", "음", "으", "흠", "하", "오", "티저",
}  # fmt: skip
_NOISE_PART = (
    "시청해주셔서", "시청감사", "구독", "좋아요와", "알림설정", "자막", "mbc", "kbs", "sbs",
    "thanksforwatching", "다음영상", "다음시간에",
)  # fmt: skip


# Whisper 가 우리 말을 자주 틀리게 적는 꼴 → 바른 글자 (실험 기록 2026-12-08 voice-v2 (4)(6)).
# 계획기 · 대답 길에 넘기기 전에 고친다. 뜻이 하나로 정해지는 꼴만 넣는다.
_NUM_KO = {"일": "1", "이": "2", "삼": "3", "사": "4", "오": "5", "육": "6", "칠": "7"}
_H_NUM = {"원": "1", "일": "1", "투": "2", "이": "2"}
_FIXES: list[tuple[re.Pattern, object]] = [
    (re.compile(r"쪼각|(?<![가-힣])(?:쪼가|조가)(?=[\s을를은는이도만에]|$)"), "조각"),
    # 조각 뒤 "줘" 를 "조" · "초" · "쭤" · "져" · "쥐" 로 (띄어 쓰거나 붙여서)
    (re.compile(r"조각\s?(?:조|초|쭤|져|쥐)(?=[\s.!?~]*$)"), "조각 줘"),
    (re.compile(r"쭤(?=[\s.!?~]*$)"), "줘"),
    (re.compile(r"(?<![가-힣A-Za-z])(?:에스|[Ss])\s?([일이삼사오육칠1-7])(?=\s|칸|에|$|[.!?])"),
     lambda m: "S" + _NUM_KO.get(m.group(1), m.group(1))),
    (re.compile(r"(?<![가-힣A-Za-z])(?:에이치|[Hh])\s?(원|투|일|이|[12])(?=\s|칸|에|$|[.!?])"),
     lambda m: "H" + _H_NUM.get(m.group(1), m.group(1))),
    (re.compile(r"있써"), "있어"),
    # "갖다놔" 를 "갖다나" 로 (마이크 시험 12/14 · '갖다나' 는 없는 말이라 뜻이 하나)
    (re.compile(r"갖다\s?나(?=\s?줘|[\s.!?~]*$)"), "갖다 놔"),
    # "그이 조각" → 브이 · "디 조각" → 티 · "S1에 나 줘" → "놔 줘" 처럼 조각 · 칸 · 동작은
    # 짐작해 바꾸지 않는다
    # (틀리면 엉뚱한 조각을 건넨다 · 1000문장 2차)
]  # fmt: skip


_LEAD_WAKE = re.compile(
    r"^\s*(?:써\s?스\s?데\s?이|서\s?스\s?데\s?이|thursday)(?:\s*[,!.~]\s*|\s+|$)", re.I
)


def strip_wake(text: str) -> str:
    """말 맨 앞의 호출어를 뗀다 ("써스데이, T 조각 줘" → "T 조각 줘"). 호출어만이면 ""."""
    return _LEAD_WAKE.sub("", text, count=1)


def fix_heard(text: str) -> str:
    """Whisper 가 자주 틀리게 적는 꼴을 바로잡는다 ("빨간 쪼각 조" → "빨간 조각 줘")."""
    for pat, rep in _FIXES:
        text = pat.sub(rep, text)
    return text


def is_noise_text(text: str, strict: bool = False) -> bool:
    """잡음에서 Whisper 가 지어내는 말인가 (띄어쓰기 · 문장부호 · 대소문자 무시).

    strict: 방송 자막 말투("시청해 주셔서" · "구독" …)만 본다. 호출어 뒤 말에 쓴다 —
    "써스데이, 감사합니다" 는 진짜 고맙다는 말일 수 있어 남긴다.
    """
    flat = re.sub(r"[\s,.!?~'\"]+", "", (text or "").lower())
    if not flat:
        return True
    if any(p in flat for p in _NOISE_PART):
        return True
    return not strict and flat in _NOISE_EXACT


class VoiceTurn:
    """오디오는 받지 않고, 녹음 시작·종료 시각과 인식 결과로 입력을 고른다."""

    def __init__(self, wake_words=("써스데이", "서스데이", "Thursday"), timeout_s=8.0):
        wake_words = tuple(word.strip() for word in wake_words)
        if not wake_words or any(not word for word in wake_words) or not timeout_s > 0:
            raise ValueError("호출어와 양수인 대기 시간이 필요합니다.")
        # 글자 사이 띄어쓰기는 무시한다 — Whisper 가 "써스 데이" 로 적어도 호출어 (작업 3.4)
        spaced = (r"\s*".join(re.escape(ch) for ch in word.replace(" ", "")) for word in wake_words)
        self._wake = re.compile(
            r"^(?:" + "|".join(spaced) + r")(?=$|[\s,!.?，。！？])",
            re.IGNORECASE,
        )
        # 한글 호출어의 낱자 (Whisper 가 한 소리만 다르게 적어도 받으려고, 작업 3.4 측정)
        self._hangul_wakes = [
            _jamo(w.replace(" ", ""))
            for w in wake_words
            if all(map(_is_hangul, w.replace(" ", "")))
        ]
        self._wake_names = tuple(word.replace(" ", "").lower() for word in wake_words)
        self._thursday = bool({"써스데이", "서스데이", "thursday"}.intersection(self._wake_names))
        self._sizes = sorted({len(j) // 3 for j in self._hangul_wakes})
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

    def _wake_end(self, text: str) -> int | None:
        """text 가 호출어로 시작하면 호출어가 끝나는 자리, 아니면 None.

        글자 그대로(띄어쓰기 무시) 맞거나, 한글 호출어와 같은 길이의 첫 낱말이 자음 · 모음
        WAKE_FUZZ 개(네 글자 이상은 WAKE_FUZZ_LONG 개) 이하로 다르거나, 첫 낱말이 영어로 적힌
        호출어(english_wake)면 호출어다. 호출어 뒤에는 끝 · 빈칸 · 문장부호만 온다.
        """
        m = self._wake.match(text)
        if m is not None:
            return m.end()
        if self._thursday:
            # 실물에서 이름 앞부분이 잘려 “스테이 안녕”으로 들렸다.
            # 흔한 단어인 “스테이”는 인사 앞에서만 호출어로 읽는다.
            greeting = re.match(
                r"^스\s*테\s*이(?=[\s,，]+안녕(?:하세요|하십니까)?[.!?。！？]*$)", text
            )
            if greeting:
                return greeting.end()
            # 세 음절로 잘린 표기는 알려진 경우에만 받는다. 뒤의 말은 그대로 남긴다.
            short = _SHORT_THURSDAY_RE.match(text)
            if short:
                return short.end()
        for size in self._sizes:
            syllables, end = [], None
            for i, ch in enumerate(text):
                if _is_hangul(ch):
                    syllables.append(ch)
                    if len(syllables) == size:
                        end = i + 1
                        break
                elif ch != " ":
                    break
            if end is None or (end < len(text) and text[end] not in _WAKE_END):
                continue
            got = _jamo("".join(syllables))
            fuzz = WAKE_FUZZ_LONG if self._thursday and size == 4 else WAKE_FUZZ
            if any(len(w) == len(got) and _edits(got, w) <= fuzz for w in self._hangul_wakes):
                return end
        if not self._thursday:
            return None
        m = _LATIN_WORD.match(text)  # 영어로 적힌 호출어 ("sustain, T 조각 줘")
        if m and (m.end() == len(text) or text[m.end()] in _WAKE_END) and english_wake(m.group()):
            return m.end()
        return None

    def _split(self, text: str) -> tuple[bool, str]:
        """(호출어로 시작하나, 호출어를 뗀 나머지)."""
        end = self._wake_end(text)
        return (False, text) if end is None else (True, text[end:].lstrip(_WAKE_END))

    def wake_from_hint(self, plain: str | None, hinted: str | None) -> str | None:
        """두 인식이 엇갈리면 이름만 복원한다. 예문에 붙은 명령은 가져오지 않는다."""
        if not self._thursday or self.state is not Listening.WAKE or not plain or not hinted:
            return None
        # 짧은 오인식만 허용한다. '서비스' 같은 일상어와 긴 대화는 그대로 둔다.
        if re.sub(r"[\s,.!?~]", "", plain) not in _SHORT_THURSDAY:
            return None
        match = self._wake.match(hinted.strip())
        return match.group() if match else None

    def mentions_wake(self, text: str) -> bool:
        """사용법을 읽어 줄 때 로봇이 직접 호출어를 말하는지 확인한다."""
        flat = "".join(text.lower().split())
        return any(name in flat for name in self._wake_names)

    def addressed(self, text: str) -> bool:
        """말이 호출어로 시작하는가 (끼어들기 판단용). 대화 상태는 안 바꾼다."""
        return self._wake_end(text.strip()) is not None

    def open_follow_up(self, now: float, seconds: float) -> None:
        """이어 말하기 창 (작업 3.4): 대기 상태일 때만 seconds 동안 호출어 없이 받는다.

        질문 중(SPEAKING · ANSWER)이면 그 규칙을 그대로 둔다. now 전에 시작한 말은 받지 않는다.
        """
        if seconds <= 0 or self.state is not Listening.WAKE:
            return
        self.state = Listening.COMMAND
        self._listen_from = now
        self._deadline = now + seconds

    def extend(self, now: float, seconds: float) -> None:
        """듣는 창(COMMAND · ANSWER)을 now 부터 seconds 동안으로 늘린다 ("네?" · 되묻기 뒤).

        창이 닫혀 있으면(WAKE · SPEAKING) 그대로 둔다. 줄이지는 않는다.
        """
        if self.state in (Listening.COMMAND, Listening.ANSWER):
            self._deadline = max(self._deadline, now + seconds)

    def before_window(self, started_at: float) -> bool:
        """듣는 창이 열리기 전에 시작한 말인가 (창 안에서만 뜻이 있다)."""
        return (
            self.state in (Listening.COMMAND, Listening.ANSWER) and started_at < self._listen_from
        )

    def is_stop_text(self, text: str) -> bool:
        """말 전체가 정지 말("멈춰" 류)인가. 호출어가 붙어도 된다. 대화 상태는 안 바꾼다."""
        _, addressed = self._split(text.strip())
        return addressed.lower().rstrip(".!?").strip() in STOP

    def accept(self, text: str, started_at: float, finished_at: float) -> VoiceInput | None:
        """시간은 동일한 단조 시계 기준. 음성 출력과 겹친 발화는 버린다."""
        if started_at > finished_at:
            return None
        text = text.strip()
        wake, addressed = self._split(text)
        # 잡음으로 보더라도 멈추라는 말이 섞였으면 버리지 않는다 ("구독 … 멈춰")
        stopping = bool(addressed) and is_stop_command(addressed)
        if wake and addressed and not stopping and is_noise_text(addressed, strict=True):
            addressed = ""  # "써스데이, 시청해 주셔서 감사합니다" — 호출어만 부른 것으로 본다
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
            if not wake and not stopping and is_noise_text(addressed):
                return None  # 잡음을 "감사합니다." 로 적은 것 — 창은 그대로 둔다
            question_id = self._question_id if self.state is Listening.ANSWER else None
            self.reset()
            return VoiceInput(addressed, question_id)  # 호출어는 떼고 넘긴다

        if not wake:
            return None
        if addressed:
            return VoiceInput(addressed)
        self.state = Listening.COMMAND
        self._listen_from = finished_at
        self._deadline = finished_at + self._timeout_s
        return None


class SpeechSegment:
    """음량과 무음(기본 0.5초, end_silence_s)으로 발화를 분리한다. 긴 소리(기본 6초 넘음,
    max_s)는 끝날 때까지 버리고 dropped_long 을 하나 올린다.

    pre_roll_s: 큰 소리가 나기 전 이만큼(문턱 아래 첫소리 "ㅆ" · "ㅎ")을 앞에 붙인다 (작업 3.4).
    tail_s: 끝 무음 0.5초 중 이만큼은 자르지 않고 남긴다 (끝소리가 작게 사라지는 말).
    둘 다 0 이면 예전과 같다. 시각(started_at · finished_at)도 붙인 만큼 넓어진다.

    join_gap_s: 짧은 조각(말이 join_short_s 이하, 예 "써스데이,")은 바로 내보내되 기억해 둔다.
    그 끝에서 join_gap_s 안에 다음 말이 시작하면 다음 조각을 짧은 조각부터 붙여 내보낸다.
    호출어만 따로 들어가면 Whisper 가 "Because the" 처럼 적어 명령을 버리던 문제 (작업 3.4 측정).
    앞 조각을 이미 받았으면 부르는 쪽이 drop_carry() 로 지운다 (같은 명령이 두 번 가지 않게).
    0 이면 끈다.
    """

    def __init__(
        self,
        threshold_dbfs,
        pre_roll_s: float = 0.0,
        tail_s: float = 0.0,
        join_gap_s: float = 0.0,
        join_short_s: float = 1.2,
        end_silence_s: float = END_SILENCE_BLOCKS * BLOCK_SECONDS,
        max_s: float = MAX_BLOCKS * BLOCK_SECONDS,
    ):
        self.end_blocks = round(end_silence_s / BLOCK_SECONDS)
        self.max_blocks = round(max_s / BLOCK_SECONDS)
        if self.end_blocks < 1 or self.max_blocks <= self.end_blocks:
            raise ValueError("끝 쉼은 0보다 크고, 최대 길이는 끝 쉼보다 길어야 합니다.")
        if pre_roll_s < 0 or not 0 <= tail_s < self.end_blocks * BLOCK_SECONDS:
            raise ValueError("앞 여유는 0 이상, 뒤 여유는 0 이상 끝 쉼보다 짧아야 합니다.")
        if join_gap_s < 0 or join_short_s < 0:
            raise ValueError("붙이기 시간은 0 이상이어야 합니다.")
        self.threshold = 32768 * 10 ** (threshold_dbfs / 20)
        self.pre_blocks = round(pre_roll_s / BLOCK_SECONDS)
        self.tail_blocks = round(tail_s / BLOCK_SECONDS)
        self.join_blocks = round(join_gap_s / BLOCK_SECONDS)
        self.short_blocks = round(join_short_s / BLOCK_SECONDS)
        self._pre: deque = deque(maxlen=max(self.pre_blocks, 1))
        self.carry: array | None = None  # 붙일 짧은 조각 (끝 무음 포함)
        self._carry_start = 0.0
        self.onset = 0.0  # 앞 여유를 빼고 실제 목소리가 커진 시각. 붙인 말은 첫 조각 기준.
        self._carry_quiet = 0
        self.dropped_long = 0  # 너무 길어서 버린 말 조각 수 (부르는 쪽이 알림 · 기록에 쓴다)
        self.dropped_short = 0  # 너무 짧아서 버린 소리 수 (진단용)
        self.reset()

    def drop_carry(self) -> None:
        """기억해 둔 짧은 조각을 버린다 (이미 받은 말이라 다음 조각에 붙이지 않는다)."""
        self.carry = None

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
                if self.carry is not None:
                    self._carry_quiet += 1
                    if self._carry_quiet > self.join_blocks:
                        self.carry = None  # 쉼이 길다 — 다른 말이다
                    else:
                        self.carry.extend(block)
                if self.pre_blocks:
                    self._pre.append(block)
                return None
            if self.carry is not None:  # 짧은 조각 + 쉼 + 지금 말 = 한 조각
                self.samples = self.carry
                self.started_at = self._carry_start
                self.carry = None
            else:
                self.onset = finished_at - len(block) / SAMPLE_RATE
                for old in self._pre:
                    self.samples.extend(old)
                self.started_at = finished_at - (len(self.samples) + len(block)) / SAMPLE_RATE
            self._pre.clear()
        self.blocks += 1
        self.quiet = 0 if loud else self.quiet + 1
        if self.blocks > self.max_blocks:
            self.discard = True
        if not self.discard:
            self.samples.extend(block)
        if self.quiet < self.end_blocks:
            return None
        utterance = None
        if self.discard:
            self.dropped_long += 1
        elif self.blocks - self.quiet < 5:
            self.dropped_short += 1  # 0.1초도 안 되는 소리 (딸깍 · 숨소리)
        if not self.discard and self.blocks - self.quiet >= 5:
            cut = self.quiet - min(self.tail_blocks, self.quiet)  # 끝 무음 중 잘라 낼 블록 수
            speech = self.samples[: len(self.samples) - cut * BLOCK_SIZE]
            utterance = speech, self.started_at, finished_at - cut * BLOCK_SECONDS
            if self.join_blocks and self.blocks - self.quiet <= self.short_blocks:
                self.carry = array("h", self.samples)  # 끝 무음까지 — 쉼도 그대로 붙인다
                self._carry_start = self.started_at
                self._carry_quiet = self.quiet
            else:
                self.carry = None
        self.reset()
        return utterance


class EchoGuard:
    """Thursday가 말하는 동안과 겹친 말 조각을 거른다 (자기 목소리를 명령으로 받지 않게)."""

    def __init__(self, tail_s: float = 0.3, keep: int = 20):
        if tail_s < 0 or keep < 1:
            raise ValueError("꼬리 시간은 0 이상, 기억 개수는 1 이상이어야 합니다.")
        self._tail_s = tail_s
        self._spans: deque[tuple[float, float, bool]] = deque(maxlen=keep)
        self._example = False
        self._open_since: float | None = None
        self._lock = threading.Lock()

    def speaking_started(self, t: float, *, example: bool = False) -> None:
        """말하기 시작. 이미 말하는 중이면 처음 시작 시각을 유지한다."""
        with self._lock:
            if self._open_since is None:
                self._open_since = t
                self._example = example

    def speaking_finished(self, t: float) -> None:
        """말하기 끝. 구간은 끝 시각에 꼬리 시간을 더한 곳까지다."""
        with self._lock:
            if self._open_since is None:
                return
            self._spans.append((self._open_since, t + self._tail_s, self._example))
            self._open_since = None

    def overlaps(
        self, started_at: float, finished_at: float, *, examples_only: bool = False
    ) -> bool:
        """말 조각이 말하기 구간과 조금이라도 겹치면 True.

        말하는 중이면 시작 뒤의 모든 조각이 겹친다.
        """
        with self._lock:
            if self._open_since is not None and finished_at >= self._open_since:
                if not examples_only or self._example:
                    return True
            return any(
                started_at <= end and finished_at >= start and (not examples_only or example)
                for start, end, example in self._spans
            )


def level_up(samples, target_dbfs: float = -24.0, max_gain_db: float = 24.0) -> array:
    """작은 목소리를 target_dbfs 까지 키운다 (작업 3.4, v1 의 Chrome 자동 음량 대신).

    - 이미 큰 소리는 그대로 둔다 (줄이지 않는다).
    - 많이 키워도 max_gain_db 까지만 (잡음을 말처럼 키우지 않게).
    - 가장 큰 순간 소리가 최대의 95% 를 넘지 않게 한다 (찢어지는 소리 방지).
    """
    pcm = array("h", samples)
    if not pcm:
        return pcm
    rms = math.sqrt(sum(x * x for x in pcm) / len(pcm))
    peak = max(abs(x) for x in pcm)
    if rms <= 0:
        return pcm
    gain_db = min(target_dbfs - 20 * math.log10(rms / 32768), max_gain_db)
    gain = min(10 ** (gain_db / 20), 0.95 * 32767 / peak)
    if gain <= 1.0:
        return pcm
    return array("h", (int(x * gain) for x in pcm))  # 버림 — 95% 를 넘지 않게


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
