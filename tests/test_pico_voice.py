"""Pico 비상 정지를 말로 안내 (12/14): 눌림 → 정지 버튼 돌리기 → 재시작 버튼 → 풀림."""

import queue
import threading

import pytest

from app.core import brain as br
from app.core import pico_voice as pv
from app.hw.pico import MockPico, PicoStatus, phase_of
from tests.test_brain_v2 import clock, hub, make, said, world  # noqa: F401
from tests.test_pico_v2 import FakeLink, make_monitor


def _st(state="STOP", reasons=("BUTTON",), opened=True, blocked=0, why=(), connected=True):
    return PicoStatus(
        connected=connected, state=state, reasons=list(reasons), estop_open=opened,
        blocked=blocked, blocked_reasons=list(why),
        phase=phase_of(connected, state, None, opened),
    )  # fmt: skip


def test_full_release_story():
    v = pv.PicoVoice()
    assert v.step(_st("RUN", (), False)) is None  # 평소에는 말 없음
    assert v.step(_st()) == pv.BUTTON_SAY  # 눌림
    assert v.step(_st()) is None  # 같은 상태는 다시 말하지 않는다
    assert v.step(_st(blocked=1, why=("BUTTON",))) == pv.TURN_FIRST_SAY  # 안 돌리고 재시작
    assert v.step(_st(opened=False, blocked=1)) == pv.TURNED_SAY  # 돌려 올림
    assert v.step(_st("RUN", (), False, blocked=1)) == pv.RELEASED_SAY + pv.START_SAY


def test_released_tells_app_restart():
    v = pv.PicoVoice()
    v.step(_st())
    assert v.step(_st("RUN", (), False), app_stopped=True) == pv.RELEASED_SAY + pv.START_SAY


def test_other_reasons():
    v = pv.PicoVoice()
    assert v.step(_st(reasons=("HEARTBEAT",), opened=False)) == pv.OTHER_SAY
    assert v.step(_st(reasons=("HEARTBEAT",), opened=False, blocked=1, why=("DANGER",))) == (
        pv.DANGER_SAY
    )
    assert v.step(_st(reasons=("HOST",), opened=False, blocked=2, why=("HOST",))) == pv.BLOCKED_SAY


def test_unknown_or_disconnected_says_nothing_and_forgets():
    v = pv.PicoVoice()
    assert v.step(None) is None
    assert v.step(_st(connected=False)) is None
    v.step(_st())
    assert v.step(_st(state="?")) is None  # 끊김: 모르는 동안 말하지 않는다
    assert v.step(_st()) == pv.BUTTON_SAY  # 다시 붙었는데 정지 중이면 다시 알린다


def test_monitor_counts_release_blocked():
    link = FakeLink(connected=True, port="COM11", state="STOP", reasons=["BUTTON"])
    link.events = queue.Queue()
    m = make_monitor(link)
    m.start()
    assert m.status().blocked == 0
    link.events.put({"kind": "release_blocked", "reasons": ["BUTTON"]})
    st = m.status()
    assert st.blocked == 1 and st.blocked_reasons == ["BUTTON"]
    assert [c for c in link.calls if c[0] != "start"] == []  # 명령은 보내지 않는다


def test_mock_pico_button_and_block():
    p = MockPico()
    p.set_state("STOP", ["BUTTON"])
    p.set_button(True)
    p.block(["BUTTON"])
    st = p.status()
    assert st.estop_open is True and st.blocked == 1 and st.blocked_reasons == ["BUTTON"]


def test_brain_says_pico_lines(hub, world, clock, said):  # noqa: F811
    b = make(hub, world, clock, said)
    b.pico_seen(_st())
    assert said[-1] == pv.BUTTON_SAY
    b.pico_seen(_st(opened=False))
    assert said[-1] == pv.TURNED_SAY
    b.pico_seen(_st("RUN", (), False))
    assert said[-1].startswith(pv.RELEASED_SAY)
    assert not world.run_calls  # 말만 한다


# ---------------- 버튼을 여러 이름으로 묻는 말 (12/14) ----------------
@pytest.mark.parametrize(
    "text, kind",
    [
        ("비상정지 어떻게 풀어?", "how"), ("빨간 버튼 어떻게 풀어", "how"),
        ("미상정지 버튼은 뭐야?", "how"),
        ("재시작 버튼 어디 있어?", "how"), ("멈춤 버튼 어떻게 해제해?", "how"),
        ("이스탑 어떻게 풀어", "how"), ("버섯 버튼 왜 안 풀려", "how"),
        ("초록 버튼 뭐야", "how"), ("비상 전지 어떻게 해", "how"),
        ("리셋 버튼은 어디야", "how"), ("긴급 정지 푸는 방법 알려 줘", "how"),
        ("풀기 버튼 눌렀는데 왜 안 움직여?", "how"),
        ("리셋 버튼 눌렀어", "told"), ("정지 버튼 돌렸어", "told"),
        ("비상정지 버튼 눌렀어", "told"), ("큰 버튼 눌렀어", "told"),
        ("빨간 거 줘", None), ("재시작 해 줘", None), ("멈춰", None), ("T 조각 줘", None),
        ("녹화 다시 시작할 수 있어?", None), ("조립 재시작해 줘", None),
    ],
)  # fmt: skip
def test_button_talk_many_names(text, kind):
    assert pv.button_talk(text) == kind


def test_how_question_answers_without_stopping(hub, world, clock, said):  # noqa: F811
    b = make(hub, world, clock, said)
    b.pico_seen(_st())
    n = len(b.log.steps())
    assert b.hear(br.Utterance("비상정지 어떻게 풀어?", "voice")) == "answer"
    assert said[-1] == pv.HOW_SAY  # 묻는 말은 정지를 더 걸지 않는다 (정지는 Pico 가 건 것)
    assert not any("■ 정지 (voice" in s["t"] for s in b.log.steps()[n:])
    b.pico_seen(_st(opened=False))
    b.hear(br.Utterance("빨간 버튼 돌렸는데 이제 어떻게 해?", "voice"))
    assert said[-1] == pv.TURNED_SAY


def test_told_pressed_stops_then_guides(hub, world, clock, said):  # noqa: F811
    b = make(hub, world, clock, said)
    assert b.hear(br.Utterance("비상정지 버튼 눌렀어", "voice")) == "stop"
    assert hub.estop and said[-1] == pv.HOW_SAY  # 모르는 동안은 기본 안내


def test_strong_stop_word_still_stops(hub, world, clock, said):  # noqa: F811
    b = make(hub, world, clock, said)
    assert b.hear(br.Utterance("멈춰 비상정지 어디야", "voice")) == "stop"
    assert hub.estop


def test_release_words_while_pico_stopped_explain_buttons(hub, world, clock, said):  # noqa: F811
    b = make(hub, world, clock, said)
    b.pico_seen(_st())
    assert b.hear(br.Utterance("비상정지 풀어 줘", "voice")) == "answer"
    assert said[-1] == pv.HOW_SAY and b.question is None  # 노트북이 풀겠다고 묻지 않는다


def test_guide_when_not_stopped(hub, world, clock, said):  # noqa: F811
    b = make(hub, world, clock, said)
    b.pico_seen(_st("RUN", (), False))
    b.hear(br.Utterance("재시작 버튼 어디 있어?", "voice"))
    assert said[-1] == pv.NOT_STOPPED_SAY


def test_red_button_release_is_not_motion_or_a_new_question(hub, world, clock, said):  # noqa: F811
    b = make(hub, world, clock, said)
    for st in (_st(), _st(opened=False), _st("RUN", (), False)):
        b.pico_seen(st)
        b.pico_seen(st)
    assert len(said) == 3
    assert "비상정지" in said[0] and "빨간" in said[0] and "초록" not in said[0]
    assert "버튼이 해제" in said[1]
    assert said[1].index("작업대") < said[1].index("정리") < said[1].index("초록 버튼")
    # Pico 정지 때 앱도 세웠다 — 풀린 뒤 앱 정지는 사람이 따로 푼다 (12/15)
    assert said[2] == pv.RELEASED_SAY + pv.START_SAY
    assert b.question is None and not hub.busy()
    assert not world.plan_calls and not world.run_calls


def test_repress_before_green_repeats_the_red_button_guidance():
    v = pv.PicoVoice()
    assert v.step(_st()) == pv.BUTTON_SAY
    assert v.step(_st(opened=False)) == pv.TURNED_SAY
    assert v.step(_st()) == pv.BUTTON_SAY
    assert v.step(_st(opened=False)) == pv.TURNED_SAY


def test_disconnected_or_stale_pin_cannot_announce_release():
    v = pv.PicoVoice()
    v.step(_st("RUN", (), False))
    assert v.step(_st(opened=False)) == pv.BUTTON_SAY
    assert v.guide() == pv.HOW_SAY
    assert v.step(None) is None
    assert v.step(_st("RUN", (), False)) is None


def test_unknown_pin_delays_the_clear_table_message():
    v = pv.PicoVoice()
    assert v.step(_st(opened=None)) == pv.BUTTON_SAY
    assert v.step(_st(opened=False)) == pv.TURNED_SAY


def test_another_stop_cause_does_not_invite_restart():
    v = pv.PicoVoice()
    v.step(_st())
    assert v.step(_st(reasons=("BUTTON", "DANGER"), opened=False)) == pv.OTHER_SAY
    assert v.guide() == pv.OTHER_SAY
    assert v.step(_st("RUN", (), False)) == pv.RELEASED_SAY + pv.START_SAY


def test_blocked_and_red_button_release_together():
    v = pv.PicoVoice()
    v.step(_st())
    st = _st(opened=False, blocked=1, why=("DANGER",))
    assert v.step(st) == pv.DANGER_SAY
    assert v.guide() == pv.DANGER_SAY
    assert v.step(st) is None


@pytest.mark.parametrize(
    "text", ["빨간색 버튼 풀었는데", "작업대 정리 후 초록 버튼 눌러도 돼", "초록색 버튼 언제 눌러"]
)
def test_new_button_questions(text):
    assert pv.button_talk(text) == "how"


def test_delayed_pin_does_not_repeat_the_welcome_or_clear_table_message():
    v = pv.PicoVoice()
    assert v.step(_st(opened=None)) == pv.BUTTON_SAY
    assert v.step(_st()) is None
    assert v.step(_st(opened=False)) == pv.TURNED_SAY
    assert v.step(_st(opened=None)) is None
    assert v.step(_st(opened=False)) is None


@pytest.mark.parametrize(
    "text, said_line",
    [
        ("미상정지 버튼은 뭐야?", pv.STOP_WHAT_SAY),
        ("빨간 버튼 뭐하는 거야?", pv.STOP_WHAT_SAY),
        ("초록 버튼은 뭐예요?", pv.RESTART_WHAT_SAY),
        ("리셋 버튼 무슨 버튼이야?", pv.RESTART_WHAT_SAY),
        ("비상정지 어떻게 풀어?", pv.NOT_STOPPED_SAY),  # 푸는 법은 지금 상태로
    ],
)
def test_what_button_explains_when_not_stopped(hub, world, clock, said, text, said_line):  # noqa: F811
    b = make(hub, world, clock, said)
    b.pico_seen(_st("RUN", (), False))
    assert b.hear(br.Utterance(text, "voice")) == "answer"
    assert said[-1] == said_line and not hub.estop


def test_what_button_while_stopped_gives_release_steps(hub, world, clock, said):  # noqa: F811
    b = make(hub, world, clock, said)
    b.pico_seen(_st())
    b.hear(br.Utterance("미상정지 버튼은 뭐야?", "voice"))
    assert said[-1] == b.pico_voice.guide()  # 정지 중이면 푸는 법이 먼저


# ---------------- Pico 정지 → 앱도 세우기 · 새 펌웨어 ready (12/15) ----------------
def test_pico_stop_also_stops_app_once(hub, world, clock, said):  # noqa: F811
    b = make(hub, world, clock, said)
    b.pico_seen(_st("RUN", (), False))
    assert not hub.estop
    b.pico_seen(_st())
    assert hub.estop  # 재시작하는 순간 하던 동작이 이어지지 않게 앱도 세운다
    assert said[-1] == pv.BUTTON_SAY  # "멈췄어요." 와 겹쳐 두 번 말하지 않는다
    assert not any(s == "멈췄어요." for s in said)
    n = len(b.log.steps())
    b.pico_seen(_st())  # 같은 정지 — 다시 세우지 않는다
    assert len(b.log.steps()) == n


def test_pico_release_does_not_release_app(hub, world, clock, said):  # noqa: F811
    b = make(hub, world, clock, said)
    b.pico_seen(_st())
    b.pico_seen(_st("RUN", (), False))
    assert hub.estop  # 앱 정지는 사람이 따로 푼다
    assert said[-1].startswith(pv.RELEASED_SAY)


def test_ready_from_new_firmware_means_button_turned():
    v = pv.PicoVoice()
    st = _st(opened=None)
    st.ready = False
    assert v.step(st) == pv.BUTTON_SAY
    st2 = _st(opened=True)  # 핀은 아직 옛 값이어도
    st2.ready = True  # ready 가 먼저 알려 준다
    assert v.step(st2) == pv.TURNED_SAY


def test_ready_ignored_when_other_reasons():
    v = pv.PicoVoice()
    st = _st(reasons=("DANGER",), opened=False)
    st.ready = False  # 위험 신호 때문에 아직 못 풂 — 버튼이 눌린 것은 아니다
    assert v.step(st) == pv.OTHER_SAY


def test_mock_pico_ready():
    p = MockPico()
    p.set_ready(True)
    assert p.status().ready is True


# ---------- 12/14 휘성 님과 맞춘 흐름: 정지 3가지 상태 · 초록 버튼 재실행 · 끊김 ----------
@pytest.mark.parametrize(
    "connected, state, ready, opened, phase",
    [
        (True, "RUN", None, False, "run"),
        (True, "STOP", False, None, "pressed"),
        (True, "STOP", True, None, "waiting_restart"),
        (True, "STOP", None, True, "pressed"),  # 옛 펌웨어: 핀으로
        (True, "STOP", None, False, "waiting_restart"),
        (True, "STOP", None, None, "?"),
        (False, "STOP", True, False, "?"),
        (True, "?", None, None, "?"),
    ],
)
def test_phase_of(connected, state, ready, opened, phase):
    assert phase_of(connected, state, ready, opened) == phase


def test_green_button_asks_restart_once(hub, world, clock, said):  # noqa: F811
    b = make(hub, world, clock, said)
    assert b.pico_seen(_st("RUN", (), False)) is None
    assert b.pico_seen(_st()) is None and hub.estop  # ① 눌림 → 앱도 정지
    assert b.pico_seen(_st(opened=False)) is None  # ② 돌려 풂 → 안내만
    assert said[-1] == pv.TURNED_SAY
    assert b.pico_seen(_st("RUN", (), False)) == "restart"  # ③ 초록 버튼 → 앱 다시 켜기
    assert hub.estop  # 앱 정지를 스스로 풀지 않는다 (다시 켠 앱이 새로 시작)
    assert b.pico_seen(_st("RUN", (), False)) is None  # 한 번만


def test_restart_not_asked_without_stop(hub, world, clock, said):  # noqa: F811
    b = make(hub, world, clock, said)
    for st in (_st("?", (), None, connected=False), _st("RUN", (), False)):
        assert b.pico_seen(st) is None
    assert not hub.estop


def test_cut_after_connected_stops_app(hub, world, clock, said):  # noqa: F811
    b = make(hub, world, clock, said)
    b.pico_seen(_st("RUN", (), False))
    b.pico_seen(_st("?", (), None, connected=False))
    assert hub.estop and said[-1] == pv.CUT_SAY
    n = len(said)
    b.pico_seen(_st("?", (), None, connected=False))  # 같은 끊김은 다시 말하지 않는다
    assert len(said) == n


def test_never_connected_pico_does_not_stop(hub, world, clock, said):  # noqa: F811
    b = make(hub, world, clock, said)
    for _ in range(3):
        b.pico_seen(PicoStatus(error="Pico 를 찾을 수 없어요"))  # Pico 없이 돌림
    assert not hub.estop and not said


def test_server_green_button_ends_with_restart_code(hub, world, clock, said, monkeypatch):  # noqa: F811
    from app.ui.v2 import server as sv

    b = make(hub, world, clock, said)
    pico = MockPico()
    pico.start()
    pico.set_state("STOP", ["BUTTON"])
    pico.set_button(True)
    scr = sv.ScreenServer(b, pico=pico, tick_s=0.01)
    scr.RESTART_DELAY_S = 0.0

    class Uv:
        should_exit = False

    scr.uv = Uv()
    scr._tick_stop.set()  # 시계 스레드 대신 한 번씩 직접 돌린다
    b.pico_seen(pico.status())
    assert hub.estop
    pico.set_button(False)
    pico.set_state("RUN")
    assert b.pico_seen(pico.status()) == "restart"
    scr.ask_restart()
    for _ in range(100):
        if scr.uv.should_exit:
            break
        threading.Event().wait(0.01)
    assert scr.uv.should_exit and scr.exit_code == sv.RESTART_EXIT == 75
    assert scr.closing.is_set()
    scr.ask_restart()  # 두 번 불러도 한 번만
    assert scr.exit_code == sv.RESTART_EXIT


def test_main_returns_restart_code(monkeypatch):
    from app.ui.v2 import __main__ as entry
    from app.ui.v2 import server as sv

    monkeypatch.setattr(sv, "serve", lambda *a, **k: sv.RESTART_EXIT)
    monkeypatch.setattr(entry.runtime, "warm_llm", lambda: None)
    assert entry.main(["--mock"]) == sv.RESTART_EXIT
