"""Pico 상태 읽기(app/hw/pico.py) 테스트. 가짜 링크만 쓰고 실제 포트는 열지 않는다."""

import sys
import time

import pytest

from app.hw import pico
from app.hw.pico import MockPico, PicoMonitor, PicoStatus


class FakeLink:
    """원본 LinkState 를 들고 있고, 명령 보내는 함수가 불리면 기록한다."""

    def __init__(self, **state_values):
        self.state = pico.load_link_module().LinkState(**state_values)
        self.calls: list[tuple] = []
        self.created_with: dict = {}

    def start(self):
        self.calls.append(("start",))

    def close(self):
        self.calls.append(("close",))

    def stop(self, *args, **kwargs):
        self.calls.append(("stop", args, kwargs))
        return True

    def set_heartbeat(self, *args, **kwargs):
        self.calls.append(("set_heartbeat", args, kwargs))

    def send(self, *args, **kwargs):
        self.calls.append(("send", args, kwargs))
        return True


def make_monitor(link, **kwargs):
    def factory(port=None, poll_s=0.5):
        link.created_with = {"port": port, "poll_s": poll_s}
        return link

    return PicoMonitor(link_factory=factory, **kwargs)


def test_monitor_never_sends_commands():
    link = FakeLink(connected=True, port="COM11", state="RUN")
    monitor = make_monitor(link)
    monitor.start()
    monitor.status()
    monitor.close()
    names = [call[0] for call in link.calls]
    assert names == ["start", "close", "close"]  # 스레드가 끝난 뒤 한 번 더 닫는다 (늦게 열린 포트)
    assert "stop" not in names
    assert "set_heartbeat" not in names
    assert "send" not in names


def test_factory_gets_port_and_poll_s():
    link = FakeLink()
    monitor = make_monitor(link, port="COM7", poll_s=0.2)
    monitor.start()
    assert link.created_with == {"port": "COM7", "poll_s": 0.2}


def test_status_run():
    link = FakeLink(
        connected=True,
        port="COM11",
        state="RUN",
        pins={"kind": "pins", "estop_open": False, "release_down": False, "danger": False},
    )
    monitor = make_monitor(link)
    monitor.start()
    assert monitor.status() == PicoStatus(
        connected=True,
        port="COM11",
        state="RUN",
        reasons=[],
        estop_open=False,
        error="",
        phase="run",
    )


def test_status_stop_with_reasons():
    link = FakeLink(
        connected=True,
        port="COM11",
        state="STOP",
        reasons=["ESTOP", "HB_TIMEOUT"],
        pins={"kind": "pins", "estop_open": True},
    )
    monitor = make_monitor(link)
    monitor.start()
    status = monitor.status()
    assert status.state == "STOP"
    assert status.reasons == ["ESTOP", "HB_TIMEOUT"]
    assert status.estop_open is True
    # 돌려준 목록을 고쳐도 링크 상태는 그대로
    status.reasons.append("X")
    assert link.state.reasons == ["ESTOP", "HB_TIMEOUT"]


def test_status_disconnected_without_pins():
    link = FakeLink(connected=False, error="Pico 제어 포트를 못 찾음 (USB 확인)")
    monitor = make_monitor(link)
    monitor.start()
    assert monitor.status() == PicoStatus(
        connected=False,
        port=None,
        state="?",
        reasons=[],
        estop_open=None,
        error="Pico 제어 포트를 못 찾음 (USB 확인)",
    )


def test_status_before_start_is_disconnected():
    status = make_monitor(FakeLink()).status()
    assert status.connected is False
    assert status.state == "?"


def test_start_failure_does_not_raise():
    def broken_factory(port=None, poll_s=0.5):
        raise RuntimeError("부서짐")

    monitor = PicoMonitor(link_factory=broken_factory)
    monitor.start()
    status = monitor.status()
    assert status.connected is False
    assert "부서짐" in status.error


def test_wrong_link_path_gives_disconnected_with_reason(monkeypatch, tmp_path):
    monkeypatch.setattr(pico, "LINK_PATH", tmp_path / "없는_파일.py")
    monkeypatch.setattr(pico, "_module_cache", None)
    monitor = PicoMonitor()
    monitor.start()
    status = monitor.status()
    assert status.connected is False
    assert status.state == "?"
    assert status.error
    monitor.close()


def test_broken_link_file_gives_disconnected_with_reason(monkeypatch, tmp_path):
    broken = tmp_path / "pico_link.py"
    broken.write_text("raise RuntimeError('깨진 파일')\n", encoding="utf-8")
    monkeypatch.setattr(pico, "LINK_PATH", broken)
    monkeypatch.setattr(pico, "_module_cache", None)
    monitor = PicoMonitor()
    monitor.start()
    status = monitor.status()
    assert status.connected is False
    assert "깨진 파일" in status.error


def test_uses_original_module_from_repo_path():
    module = pico.load_link_module()
    assert module is pico.load_link_module()
    assert module is sys.modules[module.__name__]
    assert module.parse_line is sys.modules[module.__name__].parse_line
    assert pico.LINK_PATH.samefile(module.__file__)
    assert pico.LINK_PATH.parts[-4:] == ("firmware", "pico_estop", "tools", "pico_link.py")[-4:]
    assert module.parse_line("STATE STOP reasons=ESTOP since_ms=5")["reasons"] == ["ESTOP"]


def test_default_factory_is_original_pico_link(monkeypatch):
    module = pico.load_link_module()
    made = []

    class Recorder(FakeLink):
        def __init__(self, port=None, poll_s=0.5):
            super().__init__()
            made.append((port, poll_s))

    monkeypatch.setattr(module, "PicoLink", Recorder)
    monitor = PicoMonitor(port="COM3", poll_s=0.1)
    monitor.start()
    assert made == [("COM3", 0.1)]


def test_loading_does_not_change_sys_path():
    before = list(sys.path)
    pico.load_link_module()
    assert sys.path == before


def test_mock_pico_set_state():
    mock = MockPico()
    mock.start()
    assert mock.status() == PicoStatus(connected=True, state="RUN", phase="run")
    mock.set_state("STOP", ["ESTOP"])
    status = mock.status()
    assert status.state == "STOP"
    assert status.reasons == ["ESTOP"]
    mock.set_state("RUN")
    assert mock.status().reasons == []
    mock.close()


def test_mock_pico_disconnected():
    assert MockPico(connected=False).status().connected is False


def test_mock_pico_reasons_are_copied():
    mock = MockPico()
    reasons = ["ESTOP"]
    mock.set_state("STOP", reasons)
    reasons.append("X")
    assert mock.status().reasons == ["ESTOP"]


@pytest.mark.parametrize("state", ["RUN", "STOP", "?"])
def test_mock_pico_initial_state(state):
    assert MockPico(state=state).status().state == state


# ---------------- 코덱스 리뷰 R4 (B1) ----------------
import threading  # noqa: E402


class DeadReaderLink(FakeLink):
    """읽기 스레드가 이미 죽은 원본 링크 (줄 해석 오류로 스레드가 끝난 경우)."""

    def __init__(self, **state_values):
        super().__init__(**state_values)
        dead = threading.Thread(target=lambda: None)
        dead.start()
        dead.join()
        self._threads = [dead]


def test_dead_reader_is_reported_as_unknown_and_restarted():
    """[R4-F2] 읽기 스레드가 죽으면 마지막 RUN 을 현재처럼 내보내지 않고, 다시 시작한다."""
    dead = DeadReaderLink(connected=True, port="COM11", state="RUN")
    fresh = FakeLink(connected=True, port="COM11", state="STOP", reasons=["ESTOP"])
    links = [dead, fresh]
    monitor = PicoMonitor(link_factory=lambda port=None, poll_s=0.5: links.pop(0))
    monitor.start()
    st = monitor.status()
    assert st.state == "?" and not st.connected and "멈춰서" in st.error
    assert ("close",) in dead.calls and ("start",) in fresh.calls  # 새 링크로 다시 시작
    assert monitor.status().state == "STOP"  # 다시 읽으면 새 링크의 값


def test_disconnected_pico_does_not_report_its_last_run_or_stop():
    """[R4-F3] 끊긴 Pico 의 마지막 STOP · 이유를 지금 상태로 내보내지 않는다."""
    link = FakeLink(
        connected=False,
        state="STOP",
        reasons=["ESTOP"],
        error="USB disconnected",
        pins={"estop_open": True},
    )
    monitor = make_monitor(link)
    monitor.start()
    st = monitor.status()
    assert not st.connected and st.state == "?" and st.reasons == [] and st.estop_open is None
    assert st.error == "USB disconnected"


def test_close_during_a_slow_port_open_still_releases_the_late_port(monkeypatch):
    """[R4-F4] 닫는 중에 포트가 늦게 열려도 그 포트를 놓아 준다 (원본 링크 + 가짜 serial)."""
    import types

    entered, gate, opened = threading.Event(), threading.Event(), []

    class FakeSerial:
        def __init__(self, port, baud, timeout=0.1):
            entered.set()
            gate.wait(3)
            self.closed, self.in_waiting = False, 0
            opened.append(self)

        def write(self, data):
            pass

        def read(self, n=1):
            time.sleep(0.01)
            return b""

        def close(self):
            self.closed = True

    monkeypatch.setitem(sys.modules, "serial", types.SimpleNamespace(Serial=FakeSerial))
    monitor = PicoMonitor(port="FAKE", poll_s=0.05)
    monitor.start()
    assert entered.wait(2)
    threading.Timer(0.1, gate.set).start()  # 닫는 도중에 포트 열기가 끝난다
    monitor.close()
    assert opened and all(p.closed for p in opened)


def test_previous_state_is_hidden_after_reconnect_until_a_new_reply_arrives():
    """[R4-F3'] 다시 붙은 직후 새 응답이 오기 전에는 이전 STOP · 핀 값을 지금 값처럼 내지 않는다."""
    link = FakeLink(
        connected=True, port="COM11", state="STOP", reasons=["ESTOP"], pins={"estop_open": True}
    )
    monitor = make_monitor(link)
    monitor.start()
    assert monitor.status().state == "STOP"
    link.state.connected = False  # 끊김
    assert monitor.status().state == "?"
    link.state.connected = True  # 다시 붙음 — 아직 새 응답 없음 (원본은 이전 값을 그대로 둔다)
    st = monitor.status()
    assert st.connected and st.state == "?" and st.reasons == [] and st.estop_open is None
    link.state.reasons = ["ESTOP"]  # STATE 줄이 새로 옴
    st = monitor.status()
    assert st.state == "STOP" and st.estop_open is None  # 핀은 아직
    link.state.pins = {"estop_open": False}  # 핀 줄이 새로 옴
    assert monitor.status().estop_open is False


def test_a_short_disconnect_seen_only_in_events_also_hides_the_old_state():
    """[R4-F3'] 읽는 사이에 끊겼다 붙어 connected 가 계속 True 여도 이벤트로 알아본다."""
    import queue

    link = FakeLink(connected=True, port="COM11", state="STOP", reasons=["ESTOP"])
    link.events = queue.Queue()
    monitor = make_monitor(link)
    monitor.start()
    assert monitor.status().state == "STOP"
    link.events.put({"kind": "disconnected", "text": "읽기 실패"})
    link.events.put({"kind": "connected", "port": "COM11"})
    assert monitor.status().state == "?"
    assert link.events.empty()  # 큐도 비운다 (쌓이기만 하지 않게)


def test_port_opened_after_the_join_budget_is_still_closed(monkeypatch):
    """[R4-F4] 닫는 대기 한도를 넘겨 늦게 열린 포트도 결국 닫는다."""
    import types

    entered, gate, opened = threading.Event(), threading.Event(), []

    class FakeSerial:
        def __init__(self, port, baud, timeout=0.1):
            entered.set()
            gate.wait(5)
            self.closed, self.in_waiting = False, 0
            opened.append(self)

        def write(self, data):
            pass

        def read(self, n=1):
            time.sleep(0.01)
            return b""

        def close(self):
            self.closed = True

    monkeypatch.setitem(sys.modules, "serial", types.SimpleNamespace(Serial=FakeSerial))
    monkeypatch.setattr(pico, "JOIN_WAIT_S", 0.05)
    monitor = PicoMonitor(port="FAKE", poll_s=0.05)
    monitor.start()
    assert entered.wait(2)
    monitor.close()  # 대기 한도(0.05초) 안에 포트 열기가 안 끝난 채 돌아온다
    assert not opened
    gate.set()  # 닫기가 끝난 뒤에야 포트가 열린다
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and not (opened and opened[0].closed):
        time.sleep(0.02)
    assert opened and all(p.closed for p in opened)
