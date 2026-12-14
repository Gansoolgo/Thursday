"""Pico 비상 정지를 말로 안내 (12/14): 눌림 → 정지 버튼 돌리기 → 재시작 버튼 → 풀림."""

import queue

from app.core import pico_voice as pv
from app.hw.pico import MockPico, PicoStatus
from tests.test_brain_v2 import clock, hub, make, said, world  # noqa: F401
from tests.test_pico_v2 import FakeLink, make_monitor


def _st(state="STOP", reasons=("BUTTON",), opened=True, blocked=0, why=(), connected=True):
    return PicoStatus(
        connected=connected, state=state, reasons=list(reasons), estop_open=opened,
        blocked=blocked, blocked_reasons=list(why),
    )  # fmt: skip


def test_full_release_story():
    v = pv.PicoVoice()
    assert v.step(_st("RUN", (), False)) is None  # 평소에는 말 없음
    assert v.step(_st()) == pv.BUTTON_SAY  # 눌림
    assert v.step(_st()) is None  # 같은 상태는 다시 말하지 않는다
    assert v.step(_st(blocked=1, why=("BUTTON",))) == pv.TURN_FIRST_SAY  # 안 돌리고 재시작
    assert v.step(_st(opened=False, blocked=1)) == pv.TURNED_SAY  # 돌려 올림
    assert v.step(_st("RUN", (), False, blocked=1)) == pv.RELEASED_SAY  # 재시작 버튼 → 풀림


def test_released_tells_app_stop_too():
    v = pv.PicoVoice()
    v.step(_st())
    assert v.step(_st("RUN", (), False), app_stopped=True) == pv.RELEASED_SAY + pv.APP_STOP_SAY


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
