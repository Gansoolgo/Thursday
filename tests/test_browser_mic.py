"""화면 마이크 (app/hw/browser_mic.py · /ws/mic, 작업 3.4)."""

import struct
import threading

import pytest

from app.hw import browser_mic as bm
from app.hw.browser_mic import BrowserMic


def pcm(value, n):
    return struct.pack(f"<{n}h", *([value] * n))


def test_pushed_sound_is_read_in_blocks():
    mic = BrowserMic()
    mic.push(pcm(7, 500))
    with mic(None, 16_000, 320) as stream:
        mic.push(pcm(7, 500))  # 열 때 옛 소리는 비운다 — 연 뒤에 온 소리만
        data, overflow = stream.read(320)
        assert data == pcm(7, 320) and overflow is False
        assert stream.read_available == 180


def test_no_sound_gives_silence_without_blocking_forever(monkeypatch):
    monkeypatch.setattr(bm, "WAIT_S", 0.01)
    data, overflow = BrowserMic().read(320)
    assert data == bytes(640) and overflow is False


def test_too_much_sound_keeps_the_newest_and_says_overflow():
    mic = BrowserMic()
    mic.push(pcm(1, 16_000 * 3))  # 3초 — 2초만 남긴다
    mic.push(pcm(2, 320))
    assert mic.read_available == 32_000
    data, overflow = mic.read(320)
    assert overflow is True and data == pcm(1, 320)
    assert mic.read(320)[1] is False  # 한 번만 알린다


def test_reader_wakes_when_sound_arrives():
    mic = BrowserMic()
    got = []
    t = threading.Thread(target=lambda: got.append(mic.read(320)))
    t.start()
    mic.push(pcm(5, 320))
    t.join(1.0)
    assert got and got[0][0] == pcm(5, 320)


def test_odd_bytes_and_wrong_rate_are_refused():
    mic = BrowserMic()
    with pytest.raises(ValueError):
        mic.push(b"\x00")
    with pytest.raises(ValueError):
        with mic(None, 44_100, 320):
            pass


def test_connected_means_sound_came_recently():
    t = [100.0]
    mic = BrowserMic(clock=lambda: t[0])
    assert not mic.connected()
    mic.push(pcm(0, 10))
    assert mic.connected()
    t[0] += 5
    assert not mic.connected()


# ---- 서버 /ws/mic ----
from starlette.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

from app.core import brain as br  # noqa: E402
from app.core.config_v2 import from_dict  # noqa: E402
from app.ui.v2 import runtime, server  # noqa: E402

ORIGIN = "http://127.0.0.1:8502"
CFG = from_dict(None)


class FakeVoice:
    def __init__(self, mic):
        self.browser_mic = mic

    def start(self):
        pass

    def stop(self):
        pass

    def status(self):
        return {}


@pytest.fixture
def made():
    hub = runtime.build_mock_hub(CFG)
    brain = br.Brain(hub, br.default_parts(CFG), config=CFG)
    yield hub, brain
    hub.close()


def mic_ws(c, origin=ORIGIN):
    headers = {"host": "127.0.0.1:8502"}
    if origin is not None:
        headers["origin"] = origin
    return c.websocket_connect("/ws/mic", headers=headers)


def client_for(brain):
    return TestClient(server.create_app(brain, CFG, snapshot_hz=50.0, tick_s=None), base_url=ORIGIN)


def test_screen_sound_reaches_the_browser_mic(made):
    _, brain = made
    mic = BrowserMic()
    brain.voice = FakeVoice(mic)
    with client_for(brain) as c, mic_ws(c) as ws:
        ws.send_bytes(pcm(3, 320))
        ws.send_text("무시")  # 글자는 받지 않는다
        ws.send_bytes(pcm(4, 320))
        assert wait_for(lambda: mic.read_available == 640)


@pytest.mark.parametrize("origin", [None, "http://evil.example"])
def test_mic_from_another_page_is_refused(made, origin):
    _, brain = made
    mic = BrowserMic()
    brain.voice = FakeVoice(mic)
    with client_for(brain) as c:
        with pytest.raises(WebSocketDisconnect) as e:  # noqa: PT012
            with mic_ws(c, origin=origin) as ws:
                ws.send_bytes(pcm(3, 320))
                ws.receive_text()
        assert e.value.code == 1008
    assert mic.read_available == 0


def test_mic_is_refused_when_voice_uses_the_laptop_mic(made):
    _, brain = made
    with client_for(brain) as c:
        with pytest.raises(WebSocketDisconnect) as e:  # noqa: PT012
            with mic_ws(c) as ws:
                ws.receive_text()
        assert e.value.code == 1008


def test_too_big_or_odd_sound_message_closes(made):
    _, brain = made
    mic = BrowserMic()
    brain.voice = FakeVoice(mic)
    with client_for(brain) as c:
        for bad in (pcm(0, server.MAX_MIC_BYTES), b"\x00\x00\x00"):
            with pytest.raises(WebSocketDisconnect) as e:  # noqa: PT012
                with mic_ws(c) as ws:
                    ws.send_bytes(bad)
                    ws.receive_text()
            assert e.value.code in (1003, 1009)
    assert mic.read_available == 0


def wait_for(cond, timeout=2.0):
    import time

    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def test_page_has_the_mic_button_and_scripts(made):
    _, brain = made
    with client_for(brain) as c:
        html = c.get("/").text
        assert 'id="mic-btn"' in html and "/static/mic.js" in html
        assert c.get("/static/mic.js").status_code == 200
        assert c.get("/static/mic-worklet.js").status_code == 200
