"""한방 v2 귀 · 입 스레드를 두뇌에 연결한다 (작업 3.3, PRD F8).

귀 스레드: 마이크 블록 → 말 조각(SpeechSegment) → 자기 목소리 거르기(EchoGuard)
          → 음성 인식(transcribe) → 호출어 판단(VoiceTurn) → `brain.hear(Utterance)`.
입 스레드: 두뇌가 할 말(`brain.speak`)을 큐에 받아 한 문장씩 소리 내어 말한다
          (speaker.say 는 끝날 때까지 기다림). `say()` 는 큐에 넣기만 해서
          두뇌(잠금을 쥔 채 부름)를 막지 않는다.

- 질문이 나오면 귀는 그 질문을 말하는 동안 입력을 받지 않고(SPEAKING), 말이 끝난 뒤 호출어 없이
  대답을 한 번 받는다 (ANSWER, 질문 번호에 묶임). 대답이 질문 뒤에 한 말인지는 두뇌가 다시 본다.
- "멈춰" 류는 어느 상태에서나 두뇌로 간다 (VoiceTurn). 다만 Thursday 가 말하는 동안과 겹친 조각은
  자기 목소리로 보고 버린다 (3.1 규칙) — 말하는 중의 "멈춰" 는 ■ 정지를 쓴다.
- 귀 상태를 `brain.ear` 에 적는다: 대기 · 부름 받음 · 듣는 중 · 생각 중 · 말하는 중.
- 화면에 보낼 값(`status()`): 최근 소리 크기(파형) · 알아들은 말 · 마이크 · 음성 인식 · 말하기 상태.
- 마이크 · 음성 인식 모델 · 말하기 음성이 없어도 두뇌와 화면은 그대로 돈다.
  그 이유만 status 에 남는다.
- 음성 원본은 저장하지 않는다 (말 조각은 인식한 뒤 버린다). 로봇은 움직이지 않는다.
- 하드웨어 · 모델은 바깥에서 받는다 (open_mic · transcribe · speaker).
  이 파일은 그것들을 import 하지 않는다.
"""

from __future__ import annotations

import array
import math
import threading
from collections import deque
from collections.abc import Callable

from app.core.brain import Utterance
from app.core.voice import (
    BLOCK_SIZE,
    SAMPLE_RATE,
    EchoGuard,
    Listening,
    SpeechSegment,
    VoiceInput,
    VoiceTurn,
    level_up,
    samples_to_wav,
)

MIC_BACKLOG_BLOCKS = 3000  # 알아듣는 동안 쌓아 둘 소리 (60초). 넘으면 가장 오래된 것부터 버린다
LEVEL_POINTS = 40  # 화면 파형에 보낼 막대 수
LEVEL_EVERY = 3  # 블록 3개(0.06초)마다 막대 하나
MIN_DBFS = -60.0  # 이보다 작은 소리는 막대 높이 0
SPOKEN_KEEP = 20
ECHO_STOP_MAX_S = (
    5.0  # 말하는 동안 겹친 조각 중 이보다 짧은 것만 정지 말인지 확인한다 (인식 비용 한도)
)
SHORT_STOP_WORDS = 2  # 호출어 없이 두뇌가 정지로 읽는 말("그만")은 이 낱말 수까지만 받는다
# 이어 말하기: 음성으로 받은 말 뒤 이 시간 안에 Thursday 가 한 말만 "대답" 으로 본다
FOLLOW_REPLY_S = 30.0
MOTION_SPEECH_MAX_WAIT_S = 3.0  # 움직임 안내는 이 시간 안에 재생을 시작할 수 있을 때만 읽는다
# 서로 한마디씩 (작업 3.4 다음, 12/14): 부르면 "네?", 못 알아들으면 한 번 되묻는다.
# 요즘 음성 비서(Alexa · 구글)가 하는 방식 — 듣는 중인지 알리고, 말을 조용히 버리지 않는다.
ACK_TEXT = "네?"
REPROMPT_TEXT = "다시 말씀해 주실래요?"
ACK_DELAY_S = 0.7  # 이름만 부른 뒤 이만큼 조용하면 "네?" (바로 이어 말하면 안 한다)
LISTEN_AGAIN = (ACK_TEXT, REPROMPT_TEXT)  # 이 말을 마치면 듣는 창을 다시 늘린다
_LOG_ONLY = ("빈 소리", "내 말과 겹침", "너무 김", "소리 넘침")  # 화면엔 안 띄우고 기록에만

EAR_IDLE, EAR_CALLED, EAR_LISTENING, EAR_THINKING, EAR_SPEAKING = (
    "대기",
    "부름 받음",
    "듣는 중",
    "생각 중",
    "말하는 중",
)


def level_of(block: bytes) -> float:
    """16비트 PCM 블록의 소리 크기 → 0~1 (−60dBFS 이하는 0)."""
    samples = array.array("h")
    samples.frombytes(bytes(block))
    if not samples:
        return 0.0
    rms = math.sqrt(sum(x * x for x in samples) / len(samples))
    if rms <= 0:
        return 0.0
    db = 20 * math.log10(rms / 32768)
    return max(0.0, min(1.0, (db - MIN_DBFS) / -MIN_DBFS))


def ear_state(*, speaking: bool, thinking: bool, hearing: bool, turn_state: Listening) -> str:
    """귀 상태 하나. 우선순위: 말하는 중 > 생각 중 > 듣는 중 > 부름 받음 > 대기."""
    if speaking:
        return EAR_SPEAKING
    if thinking:
        return EAR_THINKING
    if hearing or turn_state is Listening.ANSWER:
        return EAR_LISTENING
    if turn_state is Listening.COMMAND:
        return EAR_CALLED
    return EAR_IDLE


class VoiceLoop:
    """귀 · 입 스레드. `start()` · `stop()` · `say(text)` · `status()`.

    brain         hear · question · clock · thinking · gen 이 있는 두뇌 (ear 를 적는다)
    open_mic      (device, sample_rate, block_size) → read(n) → (bytes, overflowed) 가 있는
                  열린 입력. None 이면 귀 없이 입만 돈다 (--mock).
    transcribe    wav 바이트 → {"text", "ms", "silent"} (app.ui.ai.transcribe 와 같은 모양)
    speaker       say(text) → bool, last_error, check() → (bool, 음성 이름 | 이유).
                  None 이면 말하지 않는다.
    """

    def __init__(
        self,
        brain,
        *,
        wake_words=("써스데이", "서스데이", "Thursday"),
        answer_timeout_s: float = 8.0,
        threshold_dbfs: float = -38.0,
        mic_device=None,
        open_mic=None,
        transcribe: Callable[[bytes], dict] | None = None,
        speaker=None,
        clock: Callable[[], float] | None = None,
        pre_roll_s: float = 0.0,
        tail_s: float = 0.0,
        follow_up_s: float = 0.0,
        barge_in: bool = False,
        join_gap_s: float = 0.0,
        gain_to_dbfs: float | None = None,
        end_silence_s: float = 0.5,
        max_speech_s: float = 6.0,
        ack_wake: bool = False,
        reprompt: bool = False,
    ):
        self.brain = brain
        self.clock = clock or brain.clock
        self.mic_device = mic_device
        self._open_mic = open_mic
        self._transcribe = transcribe
        self.speaker = speaker
        self.turn = VoiceTurn(wake_words, answer_timeout_s)
        self.guard = EchoGuard()
        self._segment = SpeechSegment(
            threshold_dbfs,
            pre_roll_s,
            tail_s,
            join_gap_s,
            end_silence_s=end_silence_s,
            max_s=max_speech_s,
        )
        self._timeout_s = answer_timeout_s
        self.ack_wake = ack_wake  # 이름만 부르면 "네?" (False = 예전처럼 조용히 기다림)
        self.reprompt = reprompt  # 기다리던 말을 못 알아들으면 한 번 되묻기
        self._ack_at: float | None = None  # 이 시각까지 조용하면 "네?"
        self._pending_retry = False
        self._reprompted = False  # 이번 창에서 이미 되물었다 (두 번 묻지 않는다)
        self._long_seen = 0  # 너무 길어 버린 조각 수 (마지막으로 본 값)
        self.gain_to_dbfs = gain_to_dbfs  # 작은 목소리 키우기 (None = 끔)
        self._keep_carry = False  # 방금 조각을 다음 조각에 붙여 다시 들을까 (못 알아들었을 때만)
        self.follow_up_s = follow_up_s  # 대답 뒤 호출어 없이 이어 듣는 시간 (0 = 끔, 작업 3.4)
        self._voice_at: float | None = None  # 마지막으로 음성 명령을 두뇌에 넘긴 시각
        self.barge_in = barge_in  # 말하는 중 "써스데이, ○○" 로 끊기 (끄면 예전처럼 버림)
        self.barge_ins = 0  # 끼어들기로 말을 끊은 횟수
        self.browser_mic = None  # 화면 마이크 (mic_source: browser 일 때 runtime 이 넣는다)
        self._lock = threading.RLock()  # turn · 질문 기록을 귀 · 입 스레드가 같이 만진다
        self._stop = threading.Event()
        self._ear_off = threading.Event()  # 귀만 끈다 (모델 없음) — 입은 계속 돈다
        self._ear_thread: threading.Thread | None = None
        self._mouth_thread: threading.Thread | None = None
        # (문장, 질문 번호, 재생 조건, 넣은 시각). 가득 차면 가장 오래된 말부터 버린다.
        self._queue: deque[tuple[str, int | None, Callable[[], bool] | None, float]] = deque(
            maxlen=8
        )
        self._gen = 0  # 켜고 끌 때마다 올라간다 — 옛 스레드가 새 스레드와 같이 돌지 않게
        # 두뇌로 넘길 말 (정지 말은 여기를 거치지 않는다)
        self._hearq: deque[tuple[Utterance, int, bool]] = deque(maxlen=8)
        self._hear_wake = threading.Event()
        self._hear_thread: threading.Thread | None = None
        self._lingering: list[threading.Thread] = []  # stop() 뒤에도 안 끝난 귀 · 입 스레드
        self._stop_seq = 0  # 두뇌가 정지할 때마다 올라간다 — 그 전에 받은 말은 넘기지 않는다
        self._watch_brain_stop()
        self._wake = threading.Event()
        self._levels: deque[float] = deque([0.0] * LEVEL_POINTS, maxlen=LEVEL_POINTS)
        self._level_n = 0
        self._speaking = False
        # 소리 내기에 실패한 횟수 — 두뇌가 로봇이 먼저 움직이기 전 경고가 정말 나왔는지 본다
        self.say_failures = 0
        self.say_cuts = 0  # 끼어들기로 말을 다 못 한 횟수 (자동 정리가 본다)
        self._thinking = False
        self._seen_qid: int | None = None
        self._spoken_q: deque[int] = deque(maxlen=SPOKEN_KEEP)
        self.heard: dict | None = None  # 마지막으로 알아들은 말
        self.mic_error: str | None = None
        self.asr_error: str | None = None
        self.speaker_state: dict = {"ok": None, "name": None, "error": None}
        self.dropped_echo = 0
        self.overflows = 0  # 마이크 소리가 넘쳐 버린 횟수 (인식이 귀를 오래 막으면 생긴다)
        self.running = False

    # ---------- 켜고 끄기 ----------
    def start(self) -> None:
        if self.running:
            return
        self.running = True
        self._stop.clear()
        self._ear_off.clear()
        self._gen += 1
        gen = self._gen
        if self.speaker is not None:
            olds = self._olds("voice-mouth")  # 아직 말하는 옛 입이 있으면 끝나기를 기다린다
            self._mouth_thread = threading.Thread(
                target=self._mouth, args=(gen, olds), name="voice-mouth", daemon=True
            )
            self._mouth_thread.start()
        if self._open_mic is not None:
            olds = self._olds("voice-ear")
            self._ear_thread = threading.Thread(
                target=self._ear, args=(gen, olds), name="voice-ear", daemon=True
            )
            self._ear_thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._gen += 1
        self._wake.set()
        self._hear_wake.set()
        for t in (self._ear_thread, self._mouth_thread):
            if t is not None and t is not threading.current_thread():
                t.join(timeout=3.0)
                self._lingering.append(t)  # 안 끝났다면 start() 때 새 스레드가 끝나기를 기다린다
        self._ear_thread = self._mouth_thread = None
        self._lingering = [t for t in self._lingering if t.is_alive()]
        self._hear_thread = None
        with self._lock:
            self._hearq.clear()
            self._queue.clear()
            self._pending_retry = False
            self._ack_at = self._voice_at = None
            self._reprompted = False
            self.turn.reset()
            self._segment.reset()
            self._segment.drop_carry()
        self.running = False
        self.brain.ear = EAR_IDLE

    def _olds(self, name: str) -> list[threading.Thread]:
        """아직 안 끝난 같은 종류의 옛 스레드들 (연속으로 멈췄다 켜도 하나도 놓치지 않는다)."""
        self._lingering = [t for t in self._lingering if t.is_alive()]
        return [t for t in self._lingering if t.name == name]

    def _watch_brain_stop(self) -> None:
        """두뇌가 정지하면(화면 ■ · 말) 대기 중이던 말을 버린다. 정지 뒤 옛 명령이 안 나가게."""
        brain, orig = self.brain, getattr(self.brain, "stop", None)
        if orig is None:
            return

        def stop(*args, **kwargs):
            with self._lock:
                self._stop_seq += 1
                self._hearq.clear()
            return orig(*args, **kwargs)

        try:
            brain.stop = stop
        except AttributeError:
            pass

    # ---------- 입 ----------
    def say(self, text: str, *, current: Callable[[], bool] | None = None) -> None:
        """두뇌가 부르는 말하기. 큐에 넣기만 하고 바로 돌아온다 (소리는 입 스레드가 낸다)."""
        if not text or self.speaker is None:
            return
        q = self.brain.question  # 질문이 말이 되는 순간 번호를 묶는다 (다른 질문과 안 헷갈리게)
        qid = q["qid"] if q is not None and q.get("prompt") == text else None
        with self._lock:
            self._queue.append((text, qid, current, self.clock()))
        self._wake.set()

    def mouth_busy(self) -> bool:
        """넣은 말을 아직 다 소리 내지 않았는가 (말하는 중 · 줄 선 말이 있음).

        입 스레드가 없으면(소리 없음 · 꺼짐) False — 말은 자막으로만 간다. 두뇌가 로봇이 먼저
        하는 움직임(쉬는 자세로 접기) 전에 경고를 다 말했는지 볼 때 쓴다 (R5, Codex P1).
        """
        t = self._mouth_thread
        if t is None or not t.is_alive():
            return False
        with self._lock:
            return bool(self._queue) or self._speaking

    def _mouth(self, gen: int = 0, olds: list[threading.Thread] | None = None) -> None:
        for old in olds or ():
            while old.is_alive() and not self._stop.is_set():
                old.join(timeout=0.2)  # 옛 입이 말을 끝내기 전에 새 입이 같이 말하지 않는다
        try:
            ok, info = self.speaker.check()
            self.speaker_state = {
                "ok": bool(ok),
                "name": info if ok else None,
                "error": None if ok else str(info),
            }
        except Exception as e:  # 음성을 확인하지 못해도 자막은 간다
            self.speaker_state = {"ok": False, "name": None, "error": f"{type(e).__name__}: {e}"}
        while not self._stop.is_set() and gen == self._gen:
            with self._lock:
                item = self._queue.popleft() if self._queue else None
                if item is not None:  # 꺼낸 순간부터 말하는 중 — mouth_busy 가 틈 없이 보게
                    self._speaking = True
            if item is None:
                self._wake.wait(0.2)
                self._wake.clear()
                continue
            text, qid, current, queued = item
            q = self.brain.question
            if (qid is not None and (q is None or q["qid"] != qid)) or (
                current is not None
                and (not 0 <= self.clock() - queued <= MOTION_SPEECH_MAX_WAIT_S or not current())
            ):
                self._speaking = False
                if current is not None:
                    self.brain.log.note(
                        "motion_speech",
                        {"text": text, "queued_at": queued, "skipped_at": self.clock()},
                    )
                self._maybe_follow_up()
                continue
            self._speak_one(text, qid, queued_at=queued if current is not None else None)

    def _speak_one(
        self, text: str, qid: int | None = None, *, queued_at: float | None = None
    ) -> None:
        # 소리로만 짧게 다듬는다 (#280). 질문 비교 · 듣는 창은 아래에서 원래 문장(text)으로 본다
        style = getattr(self.brain, "speech_style", None)
        sound = text if style is None else style.sound(text)
        self.guard.speaking_started(self.clock(), example=self.turn.mentions_wake(sound))
        self._speaking = True
        self._publish_ear()
        dispatched_at = self.clock()
        played = False
        try:
            ok = self.speaker.say(sound)
            played = ok is not False
            if ok is False:
                self.say_failures += 1
                err = getattr(self.speaker, "last_error", "") or "말하기 실패"
                self.speaker_state = {**self.speaker_state, "ok": False, "error": err}
        except Exception as e:  # 소리가 안 나도 자막 · 기록은 남는다
            self.say_failures += 1
            self.speaker_state = {
                **self.speaker_state,
                "ok": False,
                "error": f"{type(e).__name__}: {e}",
            }
        finally:
            finished_at = self.clock()
            self.guard.speaking_finished(finished_at)
            self._speaking = False
        if queued_at is not None:
            self.brain.log.note(
                "motion_speech",
                {
                    "text": text,
                    "queued_at": queued_at,
                    "dispatched_at": dispatched_at,
                    "finished_at": finished_at,
                    "ok": played,
                },
            )
        self._question_spoken(text, qid)
        if text in LISTEN_AGAIN:  # "네?" · 되묻기를 마친 때부터 다시 기다린다
            with self._lock:
                self.turn.extend(self.clock(), self._timeout_s)
        self._maybe_follow_up()
        self._publish_ear()

    def _maybe_follow_up(self) -> None:
        """음성 명령에 대한 대답을 다 말했으면 follow_up_s 동안 호출어 없이 이어 듣는다."""
        if self.follow_up_s <= 0 or self._voice_at is None:
            return
        now = self.clock()
        if now - self._voice_at > FOLLOW_REPLY_S:
            return
        with self._lock:
            if self._queue:  # 아직 할 말이 남았다 — 마지막 문장 뒤에 연다
                return
            self.turn.open_follow_up(now, self.follow_up_s)
            self._voice_at = None

    def interrupt(self) -> None:
        """끼어들기: 하던 말과 남은 말을 모두 멈춘다."""
        with self._lock:
            self.say_cuts += bool(self._queue) or self._speaking
            self._queue.clear()
        stop = getattr(self.speaker, "stop", None)
        if stop is not None:
            try:
                stop()
            except Exception as e:  # 못 끊어도 말은 받는다
                self.speaker_state = {**self.speaker_state, "error": f"말 끊기 실패: {e}"}

    def _question_spoken(self, text: str, qid: int | None = None) -> None:
        """방금 말한 것이 지금도 떠 있는 그 질문이면 지금부터 대답을 받는다 (소리가 안 나도 연다).

        말하는 사이 다른 질문으로 바뀌었다면 옛 질문의 말이 새 질문의 대답 창을 열지 않는다.
        """
        q = self.brain.question
        if qid is None or q is None or q["qid"] != qid or q.get("prompt") != text:
            return
        with self._lock:
            if self._seen_qid != qid:
                self.turn.question_started(str(qid))
                self._seen_qid = qid
                self._reprompted = self._pending_retry = False
            self.turn.question_finished(str(qid), self.clock())
            self._spoken_q.append(qid)

    # ---------- 귀 ----------
    def _ear(self, gen: int = 0, olds: list[threading.Thread] | None = None) -> None:
        for old in olds or ():
            while old.is_alive() and not self._stop.is_set():
                old.join(timeout=0.2)  # 옛 귀가 마이크를 놓은 뒤에 새 귀가 연다
        try:
            with self._open_mic(self.mic_device, SAMPLE_RATE, BLOCK_SIZE) as stream:
                self.mic_error = None
                self._ear_blocks(stream, gen)
        except (ImportError, OSError, RuntimeError, ValueError) as e:
            self.mic_error = f"마이크를 쓸 수 없어요: {e}"
        finally:
            self._publish_ear()

    def _ear_blocks(self, stream, gen: int) -> None:
        """마이크 읽기는 따로 도는 스레드(voice-mic)가 쉬지 않고 하고, 이 스레드는 쌓인 소리를
        차례로 자르고 알아듣는다 (12/14, Codex 의견). 알아듣는 1초 남짓 동안 마이크를 못 읽어
        소리가 넘치고(overflow) 그 사이 말을 잃던 문제를 막는다. 시각은 읽은 순간에 붙인다.
        """
        backlog: deque[tuple[bytes, bool, float]] = deque(maxlen=MIC_BACKLOG_BLOCKS)
        got, done = threading.Event(), threading.Event()
        errors: list[BaseException] = []

        def read() -> None:
            while not done.is_set():
                try:
                    data, overflow = stream.read(BLOCK_SIZE)
                except BaseException as e:  # 마이크가 빠짐 등 — 귀 스레드가 받아 이유를 남긴다
                    errors.append(e)
                    got.set()
                    return
                late = (getattr(stream, "read_available", 0) or 0) / SAMPLE_RATE
                if len(backlog) == MIC_BACKLOG_BLOCKS:
                    # 버린 소리 양쪽을 한 문장으로 붙이지 않는다.
                    backlog.clear()
                    overflow = True
                backlog.append((bytes(data), bool(overflow), self.clock() - late))
                got.set()

        reader = threading.Thread(target=read, name="voice-mic", daemon=True)
        reader.start()
        try:
            while not (self._stop.is_set() or self._ear_off.is_set() or gen != self._gen):
                if errors:
                    raise errors[0]
                if not backlog:
                    got.wait(0.05)
                    got.clear()
                    continue
                try:
                    data, overflow, at = backlog.popleft()
                except IndexError:  # 읽는 쪽에서 방금 넘친 소리를 비웠다
                    continue
                if overflow:
                    self.overflows += 1  # 마이크 읽기마저 밀렸다 (드묾)
                    if self._segment.blocks:
                        self._note_heard(None, False, "소리 넘침")  # 말하던 조각을 잃었다
                    self._segment.reset()
                    self._segment.drop_carry()
                    continue
                self._on_block(data, at=at)
        finally:
            done.set()
            reader.join(timeout=1.0)

    def _on_block(self, data: bytes, stream=None, at: float | None = None) -> None:
        """블록 하나. at = 녹음 시각 (읽는 스레드가 붙인 값). 없으면 지금 시각 - 밀린 양."""
        now = self.clock() if at is None else at
        self._level_n += 1
        if self._level_n % LEVEL_EVERY == 0:
            self._levels.append(round(level_of(data), 3))
        self._sync_question()
        lag = 0.0 if at is not None else (getattr(stream, "read_available", 0) or 0) / SAMPLE_RATE
        if self._segment.blocks == 0:
            # 말하는 중이면 기한은 말 조각의 녹음 시각으로 따진다 (accept 가 한다).
            # 말이 없을 때만 만료시킨다.
            with self._lock:
                self.turn.expire(now - lag)
        segment = self._segment.feed(data, now - lag)
        if self._segment.blocks or segment is not None:
            self._pending_retry = False
        self._publish_ear()
        if segment is not None:
            samples, started, finished = segment
            self._keep_carry = False
            # 말하기가 끝난 뒤 바로 이어진 말은 앞 여유에만 로봇 소리가 겹칠 수 있다.
            # 이때 겹친 앞 여유를 실제 인식에서도 빼고, 목소리 자체가 겹치면 원래대로 거른다.
            onset = self._segment.onset
            if (
                started < onset
                and self.guard.overlaps(started, onset)
                and not self.guard.overlaps(onset, finished)
            ):
                samples = samples[round((onset - started) * SAMPLE_RATE) :]
                started = onset
            self._handle_segment(samples, started, finished)
            if not self._keep_carry:  # 받은 말 · 자기 목소리는 다음 조각에 다시 붙이지 않는다
                self._segment.drop_carry()
        if self._segment.dropped_long != self._long_seen:
            self._long_seen = self._segment.dropped_long
            self._note_heard(None, False, "너무 김")
            if self._waiting():
                self._ask_again(now - lag)
        if self._pending_retry and self.clock() - (now - lag) < 0.15:
            self._pending_retry = False
            if self._waiting():
                self._ask_again()
        self._maybe_ack(now - lag)  # 밀린 소리를 다 본 뒤의 녹음 시각으로 따진다

    # ---------- 서로 한마디씩: "네?" · 되묻기 · 기록 ----------
    def _waiting(self) -> bool:
        """사람 말을 기다리는 중인가 (이름을 불렀거나 · 질문 · 이어 말하기 창)."""
        with self._lock:
            return self.turn.state in (Listening.COMMAND, Listening.ANSWER)

    def _maybe_ack(self, now: float) -> None:
        """이름만 부르고 조용하면 "네?". 그 사이 말을 시작했으면 하지 않는다."""
        if self._ack_at is None:
            return
        if self._segment.blocks > 0:
            self._ack_at = None  # 바로 이어 말하는 중 — 끼어들지 않는다
        elif now >= self._ack_at and self.clock() - now < 0.15:
            self._ack_at = None
            if self._waiting():
                self.say(ACK_TEXT)

    def _ask_again(self, at: float | None = None) -> None:
        """기다리던 말을 못 알아들었다: 창마다 한 번만 되묻는다 (REPROMPT_TEXT)."""
        if not self.reprompt or self._reprompted or self.speaker is None:
            return
        # 밀린 녹음에 다음 말이 있으면 끼어들지 않는다.
        if at is not None and self.clock() - at >= 0.15:
            self._pending_retry = True
            self._ack_at = None
            return
        self._reprompted = True
        self._ack_at = None
        with self._lock:
            if self.turn.state is Listening.WAKE:  # 말하다 창이 닫혔다 — 다시 연다
                self.turn.open_follow_up(self.clock(), self._timeout_s)
        self.say(REPROMPT_TEXT)

    def _note_heard(self, text: str | None, accepted: bool, why: str | None) -> None:
        """받았는지 · 안 받은 이유를 기록 파일에 남긴다 (소리는 안 남김).

        화면 값(heard)은 사람 말로 보이는 것만 바꾼다 — 빈 소리 · 자기 목소리 · 너무 긴 소리는
        기록에만 남긴다 (예전처럼 화면에 로봇 말이 "알아들은 말" 로 뜨지 않게).
        """
        if text is not None and why not in _LOG_ONLY:
            self.heard = {"text": text, "accepted": accepted, "at": self.clock()}
            if why is not None:
                self.heard["why"] = why
        log = getattr(self.brain, "log", None)
        note = getattr(log, "note", None)
        if note is None:
            return
        try:
            note("귀", {"text": text, "accepted": accepted, "why": why})
        except Exception:  # 기록이 안 써져도 듣기는 계속한다
            pass

    def _sync_question(self) -> None:
        """새 질문이 뜨면 그 말이 끝날 때까지 입력을 막고, 질문이 사라지면 대답 창을 닫는다."""
        q = self.brain.question
        qid = None if q is None else q["qid"]
        with self._lock:
            if qid == self._seen_qid:
                return
            self._seen_qid = qid
            self._reprompted = self._pending_retry = False
            if qid is None:
                if self.turn.state in (Listening.SPEAKING, Listening.ANSWER):
                    self.turn.reset()
            elif qid not in self._spoken_q:
                self.turn.question_started(str(qid))

    def _stale(self) -> bool:
        """이 스레드가 멈춘(또는 다시 켜서 새 귀가 생긴) 귀의 것인가. 그러면 결과를 쓰지 않는다."""
        if self._stop.is_set():
            return True
        me = threading.current_thread()
        return me.name == "voice-ear" and me is not self._ear_thread

    def _is_stop_text(self, text: str) -> bool:
        """정지 말인가: "멈춰" 류, 또는 두뇌가 정지로 읽는 짧은 말("그만"). 호출어는 없어도 된다."""
        if self.turn.is_stop_text(text):
            return True
        check = getattr(self.brain, "_is_stop", None)  # 두뇌의 정지 판단과 같은 규칙
        return bool(check and len(text.split()) <= SHORT_STOP_WORDS and check(text))

    def _handle_segment(self, samples, started: float, finished: float) -> None:
        """말 조각 하나: 자기 목소리면 버리고, 아니면 알아들어 두뇌로 보낸다.

        안 받은 말은 이유와 함께 기록한다. 기다리던 말(이름 부른 뒤 · 질문 · 이어 말하기)을
        못 알아들었으면 한 번 되묻는다 (reprompt). 이름만 부르면 "네?" 를 예약한다 (ack_wake).
        """
        echo = self.guard.overlaps(started, finished)
        if echo and finished - started > ECHO_STOP_MAX_S:
            self.dropped_echo += 1  # 긴 말은 자기 목소리다 (인식하지 않는다)
            self._note_heard(None, False, "내 말과 겹침")
            return
        self._thinking = True
        self._publish_ear()
        try:
            if self.gain_to_dbfs is not None:
                samples = level_up(samples, self.gain_to_dbfs)
            res = self._transcribe(samples_to_wav(samples))
        except FileNotFoundError as e:  # 모델 없음: 귀를 끄고 이유를 남긴다 (화면 조작은 계속)
            self.asr_error = f"음성 인식을 쓸 수 없어요: {e}"
            self._ear_off.set()
            return
        except Exception as e:  # 한 조각이 안 읽혀도 다음 말은 듣는다
            self.asr_error = f"음성 인식 오류: {type(e).__name__}: {e}"
            return
        finally:
            self._thinking = False
            self._publish_ear()
        if self._stale():  # 인식하는 동안 귀가 꺼졌다면 옛 말을 두뇌에 넘기지 않는다
            return
        self.asr_error = None
        text = (res.get("text") or "").strip()
        if res.get("silent") or not text:
            self._keep_carry = not echo
            if not echo:
                self._note_heard(None, False, "빈 소리")
                with self._lock:
                    early = self.turn.before_window(started)
                if self._waiting() and not early:
                    self._ask_again(finished)
            return
        if echo:
            # 말하는 동안 겹친 짧은 조각도 "멈춰" 만은 놓치지 않는다 (PRD F8: 호출어 없이 언제나).
            # 그 밖의 말은 자기 목소리일 수 있어 버리고, 대화 상태는 건드리지 않는다.
            if self._is_stop_text(text):
                self._note_heard(text, True, None)
                self._deliver(
                    Utterance(text=text, source="voice", asr_ms=res.get("ms"), started_at=started),
                    stop=True,
                )
            elif (
                self.barge_in
                and self.turn.addressed(text)
                and not self.guard.overlaps(started, finished, examples_only=True)
            ):
                # 끼어들기 (작업 3.4): 호출어로 시작하는 말은 Thursday 의 말을 끊고 받는다.
                # 호출어를 직접 읽는 사용 예시가 명령으로 돌아오는 경우는 제외한다.
                self.barge_ins += 1
                self.interrupt()
                with self._lock:
                    self.turn.reset()
                    vi = self.turn.accept(text, started, finished)
                self._note_heard(text, vi is not None, None if vi else "이름만")
                if vi is not None:
                    self._got_it()
                    self._deliver(
                        Utterance(
                            text=vi.text, source="voice", asr_ms=res.get("ms"), started_at=started
                        ),
                        stop=vi.stop or self._is_stop_text(vi.text),
                    )
                else:
                    self._wake_only(finished)
            else:
                self.dropped_echo += 1
                self._note_heard(text, False, "내 말과 겹침")
            self._publish_ear()
            return
        with self._lock:
            before = self.turn.state
            early = self.turn.before_window(started)
            vi = self.turn.accept(text, started, finished)
            after = self.turn.state
        if vi is None and self._is_stop_text(text):
            # 호출어 없는 정지 말도 놓치지 않는다 (두뇌가 "그만" 을 정지로 읽듯이)
            vi = VoiceInput(text, stop=True)
        if vi is None and not early and before is Listening.WAKE and after is Listening.WAKE:
            with self._lock:
                name = self.turn.wake_from_hint(res.get("plain"), res.get("hinted"))
                if name:
                    self.turn.accept(name, started, finished)
                    after = self.turn.state
        if vi is None:
            self._refused(text, before, after, early, finished)
            # 못 알아들은 짧은 말("Because the" = 잘못 들은 호출어일 수 있음)은 뒤따르는 말과
            # 붙여 한 번 더 듣는다. 호출어만 알아들어 명령을 기다리는 중이면 붙이지 않는다.
            self._keep_carry = self.turn.state is Listening.WAKE
            self._publish_ear()
            return
        self._note_heard(text, True, None)
        self._got_it()
        self._deliver(
            Utterance(text=vi.text, source="voice", asr_ms=res.get("ms"), started_at=started),
            stop=vi.stop or self._is_stop_text(vi.text),  # 호출어를 뗀 "그만" 도 정지 경로로
        )
        self._publish_ear()

    def _refused(
        self, text: str, before: Listening, after: Listening, early: bool, finished: float
    ) -> None:
        """받지 않은 말: 이유를 남기고, 이름만 불렀으면 "네?", 기다리던 말이면 되묻는다."""
        waiting = before in (Listening.COMMAND, Listening.ANSWER)
        if not waiting:
            if after is Listening.COMMAND:  # 이름만 불렀다
                self._note_heard(text, False, "이름만")
                self._wake_only(finished)
            elif before is Listening.SPEAKING:
                self._note_heard(text, False, "질문 말하는 중")
            else:
                self._note_heard(text, False, "이름 없음")
            return
        if early:
            self._note_heard(text, False, "부르기 전 말")
        elif after is Listening.WAKE:  # 말하는 사이 기다리는 시간이 끝났다
            self._note_heard(text, False, "기다림 끝난 뒤")
            if before is Listening.COMMAND:
                self._ask_again(finished)
        elif self.turn.addressed(text):  # 이름만 또 불렀다
            self._note_heard(text, False, "이름만")
            self._wake_only(finished)
        else:
            self._note_heard(text, False, "잡음")
            self._ask_again(finished)

    def _wake_only(self, finished: float) -> None:
        """이름만 불렀다: 새로 부른 것이니 되묻기를 다시 쓸 수 있고, 조용하면 "네?"."""
        self._reprompted = False
        if self.ack_wake and self.speaker is not None:
            self._ack_at = finished + ACK_DELAY_S

    def _got_it(self) -> None:
        """말을 받았다: 예약한 "네?" 를 지우고 되묻기를 다시 쓸 수 있게 한다."""
        self._ack_at = None
        self._reprompted = False

    # ---------- 두뇌로 넘기기 ----------
    def _deliver(self, utt: Utterance, *, stop: bool) -> None:
        """말을 두뇌에 넘긴다. 정지 말은 바로(대기열 없이), 나머지는 따로 도는 스레드가 넘긴다.

        두뇌가 오래 걸려도(앱 조작 · 계획) 귀가 막혀 뒤따르는 "멈춰" 를 못 듣는 일이 없게 한다.
        정지를 넘길 때 대기 중인 옛 말은 버린다 (멈춘 뒤 옛 명령이 실행되지 않게).
        """
        if stop:
            with self._lock:
                self._hearq.clear()
            self.brain.hear(utt)
            return
        self._voice_at = self.clock()
        with self._lock:
            self._hearq.append((utt, self._stop_seq, self._estop()))
            t = self._hear_thread
            if t is None or not t.is_alive():
                self._hear_thread = threading.Thread(
                    target=self._hearer, args=(self._gen,), name="voice-hear", daemon=True
                )
                self._hear_thread.start()
        self._hear_wake.set()

    def _estop(self) -> bool:
        return bool(getattr(getattr(self.brain, "hub", None), "estop", False))

    def _hearer(self, gen: int) -> None:
        while not self._stop.is_set() and gen == self._gen:
            with self._lock:
                item = self._hearq.popleft() if self._hearq else None
            if item is None:
                self._hear_wake.wait(0.2)
                self._hear_wake.clear()
                continue
            utt, seq, was_estop = item
            if seq != self._stop_seq or (self._estop() and not was_estop):
                continue  # 받은 뒤에 정지했다 — 옛 명령은 버린다
            try:
                self.brain.hear(utt)
            except Exception as e:  # 한 마디가 실패해도 다음 말은 넘긴다
                self.asr_error = f"두뇌가 말을 받지 못했어요: {type(e).__name__}: {e}"
            self._publish_ear()

    # ---------- 화면 ----------
    def _publish_ear(self) -> None:
        self.brain.ear = ear_state(
            speaking=self._speaking,
            thinking=self._thinking
            or (self.brain.thinking is not None and self.brain.thinking == self.brain.gen),
            hearing=self._segment.blocks > 0,
            turn_state=self.turn.state,
        )

    def _mic_note(self) -> str | None:
        if self._open_mic is None:
            return "마이크가 꺼져 있어요 (--mock)"
        if self.browser_mic is not None and not self.browser_mic.connected():
            return "화면에서 '마이크 켜기' 를 눌러 주세요 (화면 마이크 소리가 안 와요)"
        return None

    def status(self) -> dict:
        """화면(스냅숏)에 보낼 값 (JSON 으로 바꿀 수 있음)."""
        return {
            "ear_on": self._ear_thread is not None and self._ear_thread.is_alive(),
            "mic": self.mic_error or self._mic_note(),
            "mic_source": "browser" if self.browser_mic is not None else "local",
            "asr": self.asr_error,
            "speaker": dict(self.speaker_state),
            "levels": list(self._levels),
            "heard": self.heard,
            "dropped_echo": self.dropped_echo,
        }
