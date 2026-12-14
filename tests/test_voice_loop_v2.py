"""한방 v2 귀 · 입 스레드 연결 (app/core/voice_loop.py, WBS 3.3).

완료 조건: 가짜 마이크 소리로 호출어 → 명령 → 묻기 → 대답.
마이크 · 음성 인식 · 말하기는 모두 가짜다. 시계도 가짜 마이크가 읽을 때마다 흐르게 한다.
"""

import struct
import threading
import time
from collections import deque

import pytest

from app.core import brain as br
from app.core import voice_loop as vl
from app.core.config_v2 import from_dict
from app.core.voice import BLOCK_SECONDS, BLOCK_SIZE, END_SILENCE_BLOCKS, Listening
from app.hw.speaker import MockSpeaker
from app.ui.v2 import runtime, server

CFG = from_dict(None)


def wait_until(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.005)
    return cond()


class Clock:
    def __init__(self):
        self.t = 1000.0
        self._lock = threading.Lock()

    def __call__(self):
        with self._lock:
            return self.t

    def advance(self, dt):
        with self._lock:
            self.t += dt


def block(amplitude: int) -> bytes:
    return struct.pack(f"<{BLOCK_SIZE}h", *([amplitude, -amplitude] * (BLOCK_SIZE // 2)))


LOUD, QUIET = block(9000), block(0)


class FakeMic:
    """open_mic 자리에 꽂는 가짜. feed_speech() 로 말 한 마디(소리 + 무음)를 넣는다.

    읽을 때마다 가짜 시계가 흐른다.
    """

    def __init__(self, clock, fail=None):
        self.clock, self.fail = clock, fail
        self.blocks = deque()
        self.opened = 0

    def feed_speech(self, loud=12):
        self.blocks.extend([LOUD] * loud + [QUIET] * (END_SILENCE_BLOCKS + 2))

    def __call__(self, device, rate, size):
        if self.fail:
            raise OSError(self.fail)
        self.opened += 1
        mic = self

        class Stream:
            read_available = 0

            def read(self, n):
                time.sleep(0.002)
                mic.clock.advance(BLOCK_SECONDS)
                return (mic.blocks.popleft() if mic.blocks else QUIET), False

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        return Stream()


class Texts:
    """transcribe 자리에 꽂는 가짜: 말 조각마다 미리 정한 글자를 차례로 돌려준다."""

    def __init__(self, *texts):
        self.q = deque(texts)
        self.calls = 0

    def __call__(self, wav):
        self.calls += 1
        t = self.q.popleft() if self.q else ""
        return {"text": t, "ms": 12, "silent": not t}


def parts():
    return br.Parts(
        plan=lambda text, ctx: {"plan": None, "raw": "", "ms": 0},
        gate=lambda *a, **k: {"ok": True, "reasons": []},
        run_steps=lambda *a, **k: [],
        context=lambda: {
            "world_name": "soma",
            "objects": ["T"],
            "skills": br.SKILL_NAMES,
            "slots": ["S1", "S3"],
            "reachable": {},
        },
        world_state=lambda: None,
    )


class Rig:
    def __init__(self, *texts, speaker=None, mic_fail=None, transcribe=None, **kw):
        self.clock = Clock()
        self.hub = runtime.build_mock_hub(CFG)
        self.hub.arm_hz = 100.0
        self.hub.connect_arm("follower_a", "MOCK-follower_a")
        self.brain = br.Brain(self.hub, parts(), config=CFG, clock=self.clock)
        self.mic = FakeMic(self.clock, fail=mic_fail)
        self.texts = Texts(*texts)
        self.speaker = speaker or MockSpeaker()
        self.loop = vl.VoiceLoop(
            self.brain,
            open_mic=self.mic,
            transcribe=transcribe or self.texts,
            speaker=self.speaker,
            clock=self.clock,
            answer_timeout_s=8.0,
            **kw,
        )
        self.brain.speak = self.loop.say
        self.brain.voice = self.loop

    def wait_clock(self, seconds):
        """가짜 시계가 seconds 만큼 흐를 때까지 기다린다 (사람이 대답하기까지의 틈)."""
        end = self.clock() + seconds
        assert wait_until(lambda: self.clock() >= end)

    def say(self, text=None):
        if text is not None:
            self.texts.q.append(text)
        self.mic.feed_speech()


@pytest.fixture
def rig():
    made = []

    def make(*a, **kw):
        r = Rig(*a, **kw)
        made.append(r)
        r.loop.start()
        return r

    yield make
    for r in made:
        r.loop.stop()
        r.hub.close()


# ---------------- 호출어 → 명령 ----------------
def test_wake_word_and_command_in_one_breath_reach_the_brain(rig):
    r = rig("써스데이 그래프 보여 줘")
    r.mic.feed_speech()
    assert wait_until(lambda: r.brain.tab == "graph")
    assert r.loop.status()["heard"] == {
        "text": "써스데이 그래프 보여 줘",
        "accepted": True,
        "at": pytest.approx(r.clock(), abs=60),
    }
    # 앱 조작 결과는 자막에만 (12/08)
    assert wait_until(lambda: any("그래프 화면" in s["text"] for s in r.brain.said))
    assert wait_until(lambda: r.brain.ear == "대기")
    assert not r.speaker.said


def test_wake_word_alone_then_command_in_the_next_breath(rig):
    r = rig("써스데이", "설정 열어 줘")
    r.mic.feed_speech()
    assert wait_until(lambda: r.loop.turn.state is Listening.COMMAND)
    assert wait_until(lambda: r.brain.ear == "부름 받음")
    assert r.brain.tab == "main"
    r.mic.feed_speech()
    assert wait_until(lambda: r.brain.tab == "settings")


def test_speech_without_wake_word_is_heard_but_not_obeyed(rig):
    r = rig("그래프 보여 줘")
    r.mic.feed_speech()
    assert wait_until(lambda: r.loop.status()["heard"] is not None)
    assert r.loop.status()["heard"]["accepted"] is False
    assert r.brain.tab == "main" and not r.speaker.said


def test_silence_is_not_sent_to_the_brain(rig):
    r = rig()  # 글자가 비어 있음 = 조용한 조각
    r.mic.feed_speech()
    assert wait_until(lambda: r.texts.calls >= 1)
    assert r.loop.status()["heard"] is None and r.brain.tab == "main"


# ---------------- 묻기 → 대답 ----------------
def test_question_is_spoken_then_a_wakeless_answer_is_accepted(rig):
    r = rig("써스데이 팔 1 토크 꺼 줘", "응")
    r.mic.feed_speech()
    assert wait_until(lambda: r.brain.question is not None)
    prompt = r.brain.question["prompt"]
    assert wait_until(lambda: prompt in r.speaker.said)  # 질문을 소리로 묻는다
    assert wait_until(lambda: r.loop.turn.state is Listening.ANSWER)
    assert wait_until(lambda: r.brain.ear == "듣는 중")
    assert r.hub.arm("follower_a").torque_on is True  # 대답 전에는 그대로
    r.wait_clock(1.0)  # 질문이 끝난 직후(꼬리 0.3초)에는 자기 목소리로 본다
    r.mic.feed_speech()  # 호출어 없는 "응"
    assert wait_until(lambda: r.hub.arm("follower_a").torque_on is False)
    assert r.brain.question is None and r.loop.turn.state is Listening.WAKE


def test_answer_window_opens_even_when_the_voice_cannot_speak(rig):
    class Mute(MockSpeaker):
        def say(self, text):
            self.last_error = "한국어 음성이 없어요"
            return False

        def check(self):
            return False, "한국어 음성이 없어요"

    r = rig("써스데이 팔 1 토크 꺼 줘", "응", speaker=Mute())
    r.mic.feed_speech()
    assert wait_until(lambda: r.loop.turn.state is Listening.ANSWER)  # 자막을 읽고 대답할 수 있다
    st = r.loop.status()["speaker"]
    assert st["ok"] is False and "한국어 음성" in st["error"]
    r.wait_clock(1.0)
    r.mic.feed_speech()
    assert wait_until(lambda: r.hub.arm("follower_a").torque_on is False)


def test_a_question_that_goes_away_closes_the_answer_window(rig):
    r = rig("써스데이 팔 1 토크 꺼 줘")
    r.mic.feed_speech()
    assert wait_until(lambda: r.loop.turn.state is Listening.ANSWER)
    r.brain.cancel_question()
    assert wait_until(lambda: r.loop.turn.state is Listening.WAKE)


# ---------------- 정지 · 자기 목소리 ----------------
def test_stop_word_without_wake_word_stops_the_arms(rig):
    r = rig("멈춰")
    r.mic.feed_speech()
    assert wait_until(lambda: r.hub.estop)


def test_segments_overlapping_the_robots_own_speech_are_dropped(rig):
    r = rig("써스데이 그래프 보여 줘")
    r.loop.guard.speaking_started(500.0)
    r.loop.guard.speaking_finished(502.0)
    r.loop._handle_segment([1000] * 400, 500.0, 506.0)  # 말하는 동안 긴 조각 = 자기 목소리
    assert r.loop.dropped_echo == 1 and r.texts.calls == 0  # 인식하지도 않는다
    r.loop._handle_segment([1000] * 400, 501.0, 501.5)  # 짧은 조각은 정지 말인지 본다 → 아님
    assert r.loop.dropped_echo == 2 and r.texts.calls == 1
    assert not r.hub.estop and r.loop.heard is None  # 두뇌에 알리지 않는다
    r.loop._handle_segment([1000] * 400, 510.0, 510.5)  # 한참 뒤 = 사람 목소리
    assert r.texts.calls == 2 and r.loop.dropped_echo == 2


def test_stop_word_spoken_over_the_robots_own_voice_still_stops(rig):
    """[R4-F1] 말하는 동안 겹쳐도 "멈춰" 는 버리지 않는다 (PRD F8: 호출어 없이 언제나)."""
    r = rig("멈춰")
    r.loop.guard.speaking_started(500.0)
    r.loop._handle_segment([1000] * 400, 501.0, 501.5)
    assert r.hub.estop and r.loop.dropped_echo == 0


# ---------------- 없을 때 ----------------
def test_missing_asr_model_turns_the_ear_off_but_not_the_mouth(rig):
    def no_model(wav):
        raise FileNotFoundError("음성 인식 모델이 없습니다")

    r = rig(transcribe=no_model)
    r.mic.feed_speech()
    assert wait_until(lambda: r.loop.status()["asr"] is not None)
    assert "모델이 없습니다" in r.loop.status()["asr"]
    assert wait_until(lambda: not r.loop.status()["ear_on"])
    r.brain.hear(br.Utterance(text="그래프 보여 줘", source="text"))  # 글자 칸은 된다
    assert r.brain.tab == "graph"
    r.brain.stop("screen")
    assert wait_until(lambda: "멈췄어요." in r.speaker.said)  # 입은 계속 돈다


def test_one_bad_segment_does_not_stop_the_ear(rig):
    calls = []

    def flaky(wav):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("추론 오류")
        return {"text": "써스데이 그래프 보여 줘", "ms": 5, "silent": False}

    r = rig(transcribe=flaky)
    r.mic.feed_speech()
    assert wait_until(lambda: r.loop.status()["asr"] is not None)
    r.mic.feed_speech()
    assert wait_until(lambda: r.brain.tab == "graph") and r.loop.status()["asr"] is None


def test_mic_that_cannot_open_is_reported_and_nothing_crashes(rig):
    r = rig(mic_fail="장치를 열 수 없습니다")
    assert wait_until(lambda: r.loop.status()["mic"] is not None)
    assert "마이크를 쓸 수 없어요" in r.loop.status()["mic"]
    assert not r.loop.status()["ear_on"]
    r.brain.hear(br.Utterance(text="설정 열어 줘", source="text"))
    assert r.brain.tab == "settings"


# ---------------- 입 ----------------
def test_say_never_blocks_the_brain_and_old_sentences_are_dropped_when_full():
    clock = Clock()
    hub = runtime.build_mock_hub(CFG)
    gate = threading.Event()

    class Slow(MockSpeaker):
        def say(self, text):
            gate.wait(5)
            return super().say(text)

    sp = Slow()
    brain = br.Brain(hub, parts(), config=CFG, clock=clock)
    loop = vl.VoiceLoop(brain, speaker=sp, clock=clock)
    loop.start()
    try:
        t0 = time.time()
        for i in range(30):
            loop.say(f"문장 {i}")
        assert time.time() - t0 < 0.5  # 말이 끝나기를 기다리지 않는다
        gate.set()
        assert wait_until(lambda: sp.said and sp.said[-1] == "문장 29")
        assert len(sp.said) <= 10  # 큐(8) + 이미 말하던 것 정도만 남는다
        assert "문장 29" in sp.said
    finally:
        gate.set()
        loop.stop()
        hub.close()


def test_mouth_marks_speaking_for_the_echo_guard_and_ear_state():
    clock = Clock()
    hub = runtime.build_mock_hub(CFG)
    seen = {}

    class Probe(MockSpeaker):
        def say(self, text):
            seen["ear"] = brain.ear
            seen["guard"] = loop.guard.overlaps(clock(), clock())
            return True

    brain = br.Brain(hub, parts(), config=CFG, clock=clock)
    loop = vl.VoiceLoop(brain, speaker=Probe(), clock=clock)
    loop.start()
    try:
        loop.say("안녕하세요")
        assert wait_until(lambda: "ear" in seen)
        assert seen == {"ear": "말하는 중", "guard": True}
        assert wait_until(lambda: brain.ear == "대기")
    finally:
        loop.stop()
        hub.close()


# ---------------- 화면 ----------------
def test_levels_show_the_sound_and_snapshot_carries_voice_and_ear(rig):
    r = rig("써스데이 그래프 보여 줘")
    r.mic.feed_speech(loud=30)
    assert wait_until(lambda: max(r.loop.status()["levels"]) > 0.5)
    st = r.loop.status()
    assert len(st["levels"]) == vl.LEVEL_POINTS and all(0 <= v <= 1 for v in st["levels"])
    snap = r.brain.snapshot()
    assert snap["voice"]["levels"] and snap["ear"] in {"대기", "듣는 중", "생각 중", "말하는 중"}
    assert wait_until(lambda: not any(r.loop.status()["levels"]))  # 조용해지면 막대가 가라앉는다


def test_snapshot_voice_is_none_without_a_loop():
    hub = runtime.build_mock_hub(CFG)
    try:
        assert br.Brain(hub, parts(), config=CFG).snapshot()["voice"] is None
    finally:
        hub.close()


def test_level_and_ear_state_tables():
    assert vl.level_of(QUIET) == 0.0 and vl.level_of(b"") == 0.0
    assert 0.5 < vl.level_of(LOUD) <= 1.0
    s = vl.ear_state
    W, C, A = Listening.WAKE, Listening.COMMAND, Listening.ANSWER
    assert s(speaking=False, thinking=False, hearing=False, turn_state=W) == "대기"
    assert s(speaking=False, thinking=False, hearing=False, turn_state=C) == "부름 받음"
    assert s(speaking=False, thinking=False, hearing=False, turn_state=A) == "듣는 중"
    assert s(speaking=False, thinking=False, hearing=True, turn_state=W) == "듣는 중"
    assert s(speaking=False, thinking=True, hearing=True, turn_state=C) == "생각 중"
    assert s(speaking=True, thinking=True, hearing=True, turn_state=A) == "말하는 중"


# ---------------- 서버 · 실행 ----------------
def test_server_starts_and_stops_the_voice_loop(rig):
    from starlette.testclient import TestClient

    r = rig()
    r.loop.stop()
    assert not r.loop.running
    app = server.create_app(r.brain, CFG, tick_s=None)
    with TestClient(app, base_url="http://127.0.0.1:8502"):
        assert wait_until(lambda: r.loop.running)
    assert not r.loop.running


def test_runtime_builds_the_voice_loop_and_routes_brain_speech_to_it():
    hub = runtime.build_mock_hub(CFG)
    try:
        brain = runtime.build_brain(
            CFG, hub, log_dir=None, voice=runtime.build_voice(CFG, mock=True)
        )
        assert isinstance(brain.voice, vl.VoiceLoop) and brain.voice._open_mic is None
        assert brain.voice.speaker is not None
        brain.voice.start()
        try:
            brain.stop("screen")
            assert wait_until(lambda: "멈췄어요." in brain.voice.speaker.said)
            assert "마이크" in brain.snapshot()["voice"]["mic"]
        finally:
            brain.voice.stop()
        real = runtime.build_voice(CFG, mock=False)(brain)
        assert real._open_mic is not None and real._transcribe is not None
    finally:
        hub.close()


def test_voice_loop_has_no_hardware_or_model_imports():
    import subprocess
    import sys

    heavy = ("sounddevice", "cv2", "openvino_genai")
    code = f"import sys, app.core.voice_loop; print(any(m in sys.modules for m in {heavy}))"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


# ---------------- 코덱스 리뷰 R4 재검토 · 다른 세션이 알려 준 음성 지적 ----------------
def test_stop_over_the_robots_voice_works_for_long_pieces_and_with_the_wake_word(rig):
    """[R4-F1'] 2.5초 짜리 "멈춰" 와 "써스데이, 멈춰" 도 말하는 동안 겹쳐서 놓치지 않는다."""
    r = rig("멈춰", "써스데이, 멈춰")
    r.loop.guard.speaking_started(500.0)  # 말하는 중
    r.loop._handle_segment([1000] * 400, 501.0, 503.5)
    assert r.hub.estop
    r.hub.estop = False
    r.loop._handle_segment([1000] * 400, 504.0, 504.5)
    assert r.hub.estop and r.loop.dropped_echo == 0


def test_short_stop_word_the_brain_reads_as_stop_works_without_the_wake_word(rig):
    """[다른 세션 지적] 호출어 없는 "그만" 도 두뇌가 정지로 읽으면 정지시킨다 (대기 상태에서도)."""
    from app.ui import logic

    r = rig("그만")
    r.brain.parts.system_command = logic.system_command  # 실제 부품과 같은 정지 규칙
    r.mic.feed_speech()
    assert wait_until(lambda: r.hub.estop)


def test_long_sentence_with_a_stop_like_word_is_not_a_stop_without_the_wake_word(rig):
    """호출어 없는 긴 말은 정지로 받지 않는다 (옆 사람 대화로 팔이 서지 않게)."""
    r = rig("그만 얘기하고 점심 먹으러 가자")
    r.loop._handle_segment([1000] * 400, 600.0, 600.5)
    assert not r.hub.estop


def test_recognition_finishing_after_stop_does_not_reach_the_brain(rig):
    """[다른 세션 지적] stop() 뒤에 끝난 인식 결과는 두뇌에 넘기지 않는다."""
    gate, entered = threading.Event(), threading.Event()

    def slow(wav):
        entered.set()
        gate.wait(3)
        return {"text": "멈춰", "ms": 5, "silent": False}

    r = rig(transcribe=slow)
    r.mic.feed_speech()
    assert entered.wait(3)  # 귀가 인식하는 중
    threading.Timer(0.2, gate.set).start()
    r.loop.stop()  # 인식이 끝나기 전에 귀를 끈다
    time.sleep(0.3)
    assert not r.hub.estop and r.loop.heard is None


# ---------------- R5 (Codex 리뷰 B2) 회귀 ----------------
def test_ear_keeps_listening_for_stop_while_the_brain_is_busy(rig):
    """[R5-F1] 두뇌가 한 말을 처리하느라 오래 걸려도 귀는 뒤따르는 "멈춰" 를 듣는다."""
    gate, entered = threading.Event(), threading.Event()
    r = rig("써스데이 그래프 보여 줘", "멈춰")
    real_hear = r.brain.hear

    def slow_hear(utt):
        if utt.text != "멈춰":
            entered.set()
            gate.wait(5)
        return real_hear(utt)

    r.brain.hear = slow_hear
    try:
        r.mic.feed_speech()
        assert entered.wait(3)  # 첫 말을 두뇌가 처리하는 중 (막혀 있다)
        r.mic.feed_speech()
        assert wait_until(lambda: r.hub.estop)  # 귀가 막히지 않아 정지가 간다
    finally:
        gate.set()


def test_old_command_queued_before_stop_is_dropped(rig):
    """[R5-F1] 정지가 간 뒤에는 대기 중이던 옛 말이 두뇌에 가지 않는다."""
    r = rig()
    sent = []
    r.brain.hear = lambda utt: sent.append(utt.text)
    r.loop._stop.set()  # 넘기는 스레드를 멈춰 두고 대기열만 본다
    r.loop._deliver(br.Utterance(text="그래프 보여 줘", source="voice"), stop=False)
    r.loop._deliver(br.Utterance(text="멈춰", source="voice"), stop=True)
    assert sent == ["멈춰"] and not r.loop._hearq


def test_answer_window_opens_only_for_the_question_that_was_spoken(rig):
    """[R5-F2] 말하는 사이 질문이 바뀌면 옛 질문의 말이 새 질문의 대답 창을 열지 않는다."""
    r = rig()
    r.brain.question = {"qid": 1, "prompt": "옮길까요?", "kind": "plan"}
    r.loop.say("옮길까요?")  # 질문 1 의 말이 대기열에 묶인다
    r.brain.question = {"qid": 2, "prompt": "옮길까요?", "kind": "plan"}  # 같은 글자의 새 질문
    assert wait_until(lambda: not r.loop._queue)
    time.sleep(0.05)
    assert r.loop.turn.state is not Listening.ANSWER
    r.loop.say("옮길까요?")  # 새 질문의 말은 대답 창을 연다
    assert wait_until(lambda: r.loop.turn.state is Listening.ANSWER)


def test_answer_spoken_within_the_deadline_is_not_lost_to_slow_processing(rig):
    """[R5-F5] 기한 안에 한 대답이 처리가 늦어 기한 뒤에 끝나도 만료로 버려지지 않는다."""
    r = rig()
    r.loop.turn.question_started("7")
    r.loop.turn.question_finished("7", r.clock())
    start = r.clock() + 7.0  # 기한(8초) 안에 말을 시작해 끝낸다
    r.mic.feed_speech()
    r.loop._segment.blocks = 1  # 말이 이어지는 중: 지금 시각으로 만료시키지 않는다
    r.clock.advance(9.0)  # 처리가 늦어 지금은 기한이 지났다
    r.loop._on_block(QUIET)
    assert r.loop.turn.state is Listening.ANSWER
    r.loop._segment.reset()
    assert start < r.loop.turn._deadline


def test_new_mouth_waits_for_the_old_mouth_that_is_still_speaking():
    """[R5-F7] 멈춘 뒤에도 말하던 옛 입이 있으면 새 입은 그 말이 끝나기를 기다린다."""
    release, entered = threading.Event(), threading.Event()
    said = []

    class Slow:
        last_error = ""

        def check(self):
            return True, "x"

        def say(self, text):
            said.append(text)
            if text == "첫째":
                entered.set()
                release.wait(5)
            return True

    clock = Clock()
    brain = br.Brain(runtime.build_mock_hub(CFG), parts(), config=CFG, clock=clock)
    loop = vl.VoiceLoop(brain, speaker=Slow(), clock=clock)
    try:
        loop.start()
        loop.say("첫째")
        assert entered.wait(3)
        loop.stop()  # 3초 join 이 지나도 옛 입은 말하는 중
        old = loop._lingering[0]
        assert old.is_alive()
        loop.start()
        loop.say("둘째")
        time.sleep(0.4)
        assert said == ["첫째"]  # 옛 입이 끝나기 전에 새 입이 말하지 않는다
        release.set()
        assert wait_until(lambda: said == ["첫째", "둘째"])
    finally:
        release.set()
        loop.stop()


def test_stop_word_after_the_wake_word_or_in_a_command_window_still_stops(rig):
    """[R5-F1'] "써스데이 그만" · 명령 창의 "그만" 도 대기열을 건너뛰어 바로 정지한다."""
    from app.ui import logic

    gate, entered = threading.Event(), threading.Event()
    r = rig("써스데이 그래프 보여 줘", "써스데이 그만")
    r.brain.parts.system_command = logic.system_command
    real_hear = r.brain.hear

    def slow_hear(utt):
        if utt.text != "그만":
            entered.set()
            gate.wait(5)
        return real_hear(utt)

    r.brain.hear = slow_hear
    try:
        r.mic.feed_speech()
        assert entered.wait(3)
        r.mic.feed_speech()
        assert wait_until(lambda: r.hub.estop)
    finally:
        gate.set()


def test_screen_stop_drops_voice_commands_waiting_in_the_queue(rig):
    """[R5-NEW] 화면 정지(Brain.stop) 뒤에는 그 전에 받아 대기 중이던 음성 명령이 나가지 않는다."""
    r = rig()
    sent = []
    r.brain.hear = lambda utt: sent.append(utt.text)
    r.loop._stop.set()  # 넘기는 스레드를 멈춰 두고 대기열만 본다
    r.loop._deliver(br.Utterance(text="리더 토크 켜 줘", source="voice"), stop=False)
    r.brain.stop("screen")
    assert not r.loop._hearq and sent == []
    r.loop._stop.clear()
    r.loop._deliver(br.Utterance(text="그래프 보여 줘", source="voice"), stop=False)
    assert wait_until(lambda: sent == ["그래프 보여 줘"])


def test_second_restart_still_waits_for_the_first_mouth():
    """[R5-F7'] 연속으로 stop · start 해도 아직 말하는 첫 입을 놓치지 않는다."""
    release, entered = threading.Event(), threading.Event()
    said = []

    class Slow:
        last_error = ""

        def check(self):
            return True, "x"

        def say(self, text):
            said.append(text)
            if text == "첫째":
                entered.set()
                release.wait(5)
            return True

    clock = Clock()
    brain = br.Brain(runtime.build_mock_hub(CFG), parts(), config=CFG, clock=clock)
    loop = vl.VoiceLoop(brain, speaker=Slow(), clock=clock)
    try:
        loop.start()
        loop.say("첫째")
        assert entered.wait(3)
        loop.stop()
        loop.start()  # 첫 입을 기다리는 새 입
        loop.stop()  # 기다리던 새 입도 멈춘다 — 그래도 첫 입은 아직 말하는 중
        loop.start()
        loop.say("셋째")
        time.sleep(0.4)
        assert said == ["첫째"]
        release.set()
        assert wait_until(lambda: said == ["첫째", "셋째"])
    finally:
        release.set()
        loop.stop()


# ---------------- 작업 3.4: 이어 말하기 · 끼어들기 ----------------
REPLY = "안녕하세요."


def talks(r):
    """인사에는 말로 대답하는 두뇌 (앱 조작 결과는 소리를 안 내므로, 12/08)."""
    r.brain.parts.answer = lambda text, c: {"text": REPLY, "ms": 1} if "안녕" in text else None
    return r


def test_after_a_spoken_reply_the_next_command_needs_no_wake_word(rig):
    r = talks(rig("써스데이 안녕", "설정 열어 줘", follow_up_s=10.0))
    r.mic.feed_speech()
    assert wait_until(lambda: REPLY in r.speaker.said)
    assert wait_until(lambda: r.loop.turn.state is Listening.COMMAND)  # 이어 듣는 창
    r.wait_clock(1.0)
    r.mic.feed_speech()  # 호출어 없는 "설정 열어 줘"
    assert wait_until(lambda: r.brain.tab == "settings")


def test_follow_up_is_off_by_default(rig):
    r = talks(rig("써스데이 안녕", "설정 열어 줘"))
    r.mic.feed_speech()
    assert wait_until(lambda: REPLY in r.speaker.said)
    r.wait_clock(1.0)
    r.mic.feed_speech()
    assert wait_until(lambda: r.texts.calls >= 2)
    assert wait_until(lambda: r.loop.status()["heard"]["text"] == "설정 열어 줘")
    assert r.loop.status()["heard"]["accepted"] is False and r.brain.tab == "main"


def test_follow_up_window_runs_out(rig):
    r = talks(rig("써스데이 안녕", "설정 열어 줘", follow_up_s=2.0))
    r.mic.feed_speech()
    assert wait_until(lambda: r.loop.turn.state is Listening.COMMAND)
    r.wait_clock(3.0)
    r.mic.feed_speech()
    assert wait_until(lambda: r.loop.status()["heard"]["text"] == "설정 열어 줘")
    assert r.brain.tab == "main"


def test_follow_up_does_not_open_for_typed_commands(rig):
    r = talks(rig(follow_up_s=10.0))
    r.brain.hear(br.Utterance(text="안녕", source="text"))
    assert wait_until(lambda: REPLY in r.speaker.said)
    r.wait_clock(0.5)
    assert r.loop.turn.state is Listening.WAKE


def test_wake_word_over_the_robots_voice_cuts_it_off_and_is_obeyed(rig):
    """끼어들기: Thursday 가 말하는 중 "써스데이, ○○" 는 말을 끊고 받는다."""
    r = rig("써스데이 설정 열어 줘", barge_in=True)
    r.loop.guard.speaking_started(500.0)
    with r.loop._lock:
        r.loop._queue.append(("아직 남은 말", None))
    r.loop._handle_segment([1000] * 400, 501.0, 501.5)
    assert r.speaker.stops == 1 and not r.loop._queue  # 하던 말 · 남은 말 모두 멈춤
    assert r.loop.say_cuts == 1  # 다 못 한 말이 있다 — 자동 정리가 다시 말한 뒤 움직이게
    assert wait_until(lambda: r.brain.tab == "settings")
    assert r.loop.dropped_echo == 0


def test_interrupting_silence_does_not_count_as_a_cut(rig):
    r = rig("", barge_in=True)
    r.loop.interrupt()
    assert r.loop.say_cuts == 0


def test_long_echo_with_the_wake_word_is_still_dropped(rig):
    r = rig("써스데이 설정 열어 줘", barge_in=True)
    r.loop.guard.speaking_started(500.0)
    r.loop._handle_segment([1000] * 400, 500.0, 506.0)  # 5초 넘는 겹침 = 자기 목소리
    assert r.speaker.stops == 0 and r.loop.dropped_echo == 1 and r.brain.tab == "main"


def test_runtime_passes_the_conversation_settings_and_browser_mic():
    import dataclasses

    from app.hw.browser_mic import BrowserMic

    hub = runtime.build_mock_hub(CFG)
    try:
        brain = br.Brain(hub, parts(), config=CFG)
        loop = runtime.build_voice(CFG, mock=False)(brain)
        assert loop.follow_up_s == 10.0 and loop.barge_in is True
        assert (loop._segment.pre_blocks, loop._segment.tail_blocks) == (15, 10)
        assert loop.browser_mic is None and loop.status()["mic_source"] == "local"
        cfg = dataclasses.replace(CFG, mic_source="browser")
        bloop = runtime.build_voice(cfg, mock=False)(brain)
        assert isinstance(bloop.browser_mic, BrowserMic) and bloop._open_mic is bloop.browser_mic
        st = bloop.status()
        assert st["mic_source"] == "browser" and "화면" in st["mic"]  # 아직 소리가 안 옴
        bloop.browser_mic.push(bytes(640))
        assert bloop.status()["mic"] is None
    finally:
        hub.close()


# ---------------- 작업 3.4 (2): 짧은 호출어 조각 붙이기 ----------------
class Lens(Texts):
    """받은 wav 길이도 적어 두는 가짜 인식."""

    def __init__(self, *texts):
        super().__init__(*texts)
        self.lens = []

    def __call__(self, wav):
        self.lens.append(len(wav))
        return super().__call__(wav)


def test_misheard_short_wake_word_is_heard_again_with_the_command(rig):
    lens = Lens("Because the", "써스데이, 설정 열어 줘")
    r = rig(transcribe=lens, join_gap_s=1.5)
    r.mic.blocks.extend([vl_LOUD] * 20 + [vl_QUIET] * 33 + [vl_LOUD] * 40 + [vl_QUIET] * 30)
    assert wait_until(lambda: r.brain.tab == "settings")
    assert lens.lens[1] > lens.lens[0] * 3  # 두 번째는 호출어부터 붙인 소리


def test_accepted_short_command_is_not_sent_twice(rig):
    lens = Lens("써스데이 그래프 보여 줘", "고마워")
    r = rig(transcribe=lens, join_gap_s=1.5)
    r.mic.blocks.extend([vl_LOUD] * 20 + [vl_QUIET] * 33 + [vl_LOUD] * 40 + [vl_QUIET] * 30)
    assert wait_until(lambda: len(lens.lens) == 2)
    assert lens.lens[1] < lens.lens[0] * 3  # 앞 말을 받았으니 붙이지 않았다
    assert r.brain.tab == "graph"


vl_LOUD, vl_QUIET = LOUD, QUIET


def test_soft_segment_is_raised_before_recognition(rig):
    import io
    import wave

    import numpy as np

    got = []

    def hear(wav):
        with wave.open(io.BytesIO(wav)) as w:
            x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(float)
        got.append(20 * np.log10(np.sqrt(np.mean(x**2)) / 32768))
        return {"text": "", "ms": 1, "silent": True}

    r = rig(transcribe=hear, gain_to_dbfs=-24.0)
    r.loop._handle_segment([300, -300] * 4000, 10.0, 10.5)  # 약 -41 dBFS
    assert got and got[0] == pytest.approx(-24.0, abs=0.5)


def test_runtime_passes_join_and_gain():
    hub = runtime.build_mock_hub(CFG)
    try:
        loop = runtime.build_voice(CFG, mock=False)(br.Brain(hub, parts(), config=CFG))
        assert loop._segment.join_blocks == 75 and loop.gain_to_dbfs == -24.0
    finally:
        hub.close()
