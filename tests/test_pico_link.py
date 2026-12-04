"""Pico 비상 정지 패널의 통신 부분 (firmware/pico_estop/tools/pico_link.py) — 장치 없이."""

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "firmware" / "pico_estop" / "tools"))
import pico_link as pl  # noqa: E402


def port(device, hwid, location=None):
    return SimpleNamespace(device=device, hwid=hwid, location=location)


def test_find_ports_by_interface_number():
    ports = [
        port("COM11", "USB VID:PID=2E8A:4013 SER=117B LOCATION=1-3:x.0", "1-3:x.0"),
        port("COM9", "USB VID:PID=2E8A:4013 SER=117B LOCATION=1-3:x.2", "1-3:x.2"),
        port("COM10", "USB VID:PID=2E8A:4013 SER=117B LOCATION=1-3:x.4"),  # location 없이 hwid 로
        port("COM7", "USB VID:PID=1A86:55D3 SER=5B3D041258 LOCATION=1-4"),  # 서보 기판 (CH343)
        port("COM8", "USB VID:PID=2E8A:0009 SER=117B LOCATION=1-3:x.0"),  # 다른 Pico 펌웨어
    ]
    assert pl.find_ports(ports) == {"follower_1": "COM11", "follower_2": "COM9", "control": "COM10"}
    assert pl.find_ports([]) == {}


def test_parse_state_lines():
    assert pl.parse_line("STATE RUN") == {"kind": "state", "state": "RUN", "reasons": []}
    ev = pl.parse_line("STATE STOP reasons=BUTTON|HEARTBEAT since_ms=535\r")
    assert ev == {
        "kind": "state",
        "state": "STOP",
        "reasons": ["BUTTON", "HEARTBEAT"],
        "since_ms": 535,
    }


def test_parse_hold_and_release_blocked():
    ev = pl.parse_line("HOLD arm=follower_1 ok=6/6 us=1234")
    assert ev == {"kind": "hold", "arm": "follower_1", "ok": 6, "total": 6, "us": 1234}
    assert pl.parse_line("RELEASE_BLOCKED BUTTON|DANGER") == {
        "kind": "release_blocked",
        "reasons": ["BUTTON", "DANGER"],
    }


def test_parse_pins_meaning():
    ev = pl.parse_line("PINS estop_gp14=1 release_gp15=0 danger_gp16=1")
    assert ev == {"kind": "pins", "estop_open": True, "release_down": True, "danger": False}


def test_parse_status_lines():
    arm = pl.parse_line(
        "ARM follower_2 forwarded=10 blocked=2 bad=0 overflow=0 hold_ok=6 hold_us=900"
    )
    assert arm["kind"] == "arm" and arm["arm"] == "follower_2"
    assert arm["forwarded"] == 10 and arm["blocked"] == 2 and arm["hold_us"] == 900
    assert pl.parse_line("HB timeout_ms=500 seen=1") == {
        "kind": "hb",
        "timeout_ms": 500,
        "seen": True,
    }
    assert pl.parse_line("LOOP max_us=36680 wd_reboot=0") == {
        "kind": "loop",
        "max_us": 36680,
        "wd_reboot": False,
    }
    assert pl.parse_line("ERR 풀기는 Pico 의 실물 버튼으로만")["kind"] == "err"
    assert pl.parse_line("hello")["kind"] == "text"


def test_apply_updates_state():
    link = pl.PicoLink("COMX")
    for line in (
        "STATE STOP reasons=BUTTON since_ms=5",
        "HOLD arm=follower_1 ok=0/6 us=18104",
        "PINS estop_gp14=1 release_gp15=1 danger_gp16=1",
        "HB timeout_ms=300 seen=1",
    ):
        link._apply(pl.parse_line(line))
    s = link.state
    assert s.state == "STOP" and s.reasons == ["BUTTON"]
    assert s.holds["follower_1"]["us"] == 18104
    assert s.pins["estop_open"] is True
    assert s.hb_timeout_ms == 300


def test_heartbeat_commands_without_port():
    """포트가 없으면 보내기는 False, 상태만 바뀐다 (예외 없음)."""
    link = pl.PicoLink("COMX")
    assert link.send("HB") is False
    link.set_heartbeat(True, 400)
    assert link.hb_enabled is True
    link.set_heartbeat(False)
    assert link.hb_enabled is False
    assert link.stop() is False


def test_stop_time_is_stamped_once():
    link = pl.PicoLink("COMX")
    assert link.state.stop_t is None
    link._apply(pl.parse_line("STATE STOP reasons=BUTTON"))
    t0 = link.state.stop_t
    assert t0 is not None
    link._apply(pl.parse_line("STATE STOP reasons=BUTTON|HEARTBEAT"))  # 이미 정지 → 그대로
    assert link.state.stop_t == t0
    link._apply(pl.parse_line("STATE RUN"))
    link._apply(pl.parse_line("STATE STOP reasons=HOST"))
    assert link.state.stop_t >= t0
