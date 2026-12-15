"""노트북 ↔ Pico 비상 정지 브리지 제어 포트 연결 (#13).

- Pico 포트 찾기: VID:PID 2E8A:4013, USB 인터페이스 x.0 = 팔로워 1 · x.2 = 팔로워 2 · x.4 = 제어
  (COM 번호는 PC 마다 다르므로 인터페이스 번호로 찾는다)
- Pico 가 보내는 줄 해석: STATE · HOLD · RELEASE_BLOCKED · PINS · ARM · HB · LOOP · OK · ERR
- 정지 3가지 상태 (LinkState.phase): "pressed" 비상 정지 눌림 → "waiting_restart" 버튼은 풀렸고
  재시작(풀기) 버튼을 기다림 → "run" 재시작함. Pico 가 STATE STOP 줄의 ready=0|1 로 알려 준다
- heartbeat: 정해 둔 간격으로 "HB" 를 보낸다. 노트북 프로그램이 멈추면 끊겨서 Pico 가 정지
- 노트북은 정지만 걸 수 있다 (STOP). 풀기는 Pico 의 실물 풀기 버튼으로만 (펌웨어가 RELEASE 를 거부)

장치 없이 쓰는 부분(find_ports · parse_line)은 테스트에서 돈다 (tests/test_pico_link.py).
"""

from __future__ import annotations

import queue
import re
import threading
import time
from dataclasses import dataclass, field

VID_PID = "2E8A:4013"
ROLE_BY_INTERFACE = {"0": "follower_1", "2": "follower_2", "4": "control"}


# ---------------- 포트 찾기 ----------------
def interface_of(location: str | None, hwid: str = "") -> str | None:
    """'1-3:x.4'(윈도우) · '1-1.3:1.4'(리눅스) 또는 hwid 의 'LOCATION=…' → '4'."""
    text = location or ""
    if not text and "LOCATION=" in hwid:
        text = hwid.split("LOCATION=", 1)[1].split()[0]
    m = re.search(r":(?:x|\d+)\.(\d+)$", text)
    return m.group(1) if m else None


def find_ports(ports) -> dict[str, str]:
    """pyserial comports() 결과 → {'follower_1': 'COM11', 'follower_2': …, 'control': …}."""
    out: dict[str, str] = {}
    for p in ports:
        hwid = getattr(p, "hwid", "") or ""
        if VID_PID not in hwid.upper():
            continue
        role = ROLE_BY_INTERFACE.get(interface_of(getattr(p, "location", None), hwid) or "")
        if role:
            out[role] = p.device
    return out


def scan() -> dict[str, str]:
    from serial.tools import list_ports

    return find_ports(list_ports.comports())


# ---------------- 줄 해석 ----------------
def _kv(text: str) -> dict[str, str]:
    return dict(re.findall(r"(\w+)=(\S+)", text))


def parse_line(line: str) -> dict:
    """Pico 제어 포트 한 줄 → {'kind': ..., ...}. 모르는 줄은 kind='text'."""
    t = line.strip()
    if t.startswith("STATE RUN"):
        return {"kind": "state", "state": "RUN", "reasons": []}
    if t.startswith("STATE STOP"):
        kv = _kv(t)
        reasons = [r for r in kv.get("reasons", "").split("|") if r and r != "NONE"]
        return {
            "kind": "state",
            "state": "STOP",
            "reasons": reasons,
            "since_ms": int(kv["since_ms"]) if "since_ms" in kv else None,
            # 1 = 원인이 모두 사라져 풀기 버튼을 누르면 풀림. 옛 펌웨어는 없음 → None
            "ready": kv["ready"] == "1" if "ready" in kv else None,
        }
    if t.startswith("HOLD "):
        kv = _kv(t)
        ok, _, total = kv.get("ok", "0/0").partition("/")
        return {
            "kind": "hold",
            "arm": kv.get("arm", "?"),
            "ok": int(ok or 0),
            "total": int(total or 0),
            "us": int(kv.get("us", 0)),
        }
    if t.startswith("RELEASE_BLOCKED"):
        rest = t[len("RELEASE_BLOCKED") :].strip()
        return {"kind": "release_blocked", "reasons": [r for r in rest.split("|") if r]}
    if t.startswith("PINS "):
        kv = _kv(t)
        return {
            "kind": "pins",
            "estop_open": kv.get("estop_gp14") == "1",
            # 옛 펌웨어는 풀기 버튼이 gp15
            "release_down": kv.get("release_gp17", kv.get("release_gp15")) == "0",
            "danger": kv.get("danger_gp16") == "0",
        }
    if t.startswith("ARM "):
        kv = _kv(t)
        name = t.split()[1]
        return {"kind": "arm", "arm": name, **{k: int(v) for k, v in kv.items() if v.isdigit()}}
    if t.startswith("HB "):
        kv = _kv(t)
        return {
            "kind": "hb",
            "timeout_ms": int(kv.get("timeout_ms", 0)),
            "seen": kv.get("seen") == "1",
        }
    if t.startswith("LOOP "):
        kv = _kv(t)
        return {
            "kind": "loop",
            "max_us": int(kv.get("max_us", 0)),
            "wd_reboot": kv.get("wd_reboot") == "1",
        }
    if t.startswith("OK"):
        return {"kind": "ok", "text": t}
    if t.startswith("ERR"):
        return {"kind": "err", "text": t}
    return {"kind": "text", "text": t}


# ---------------- 연결 ----------------
@dataclass
class LinkState:
    """화면이 보는 마지막 상태."""

    connected: bool = False
    port: str | None = None
    state: str = "?"  # RUN | STOP | ?
    reasons: list[str] = field(default_factory=list)
    pins: dict = field(default_factory=dict)
    arms: dict = field(default_factory=dict)  # 팔 → ARM 줄 값
    holds: dict = field(default_factory=dict)  # 팔 → 마지막 HOLD
    hb_timeout_ms: int = 0
    stop_t: float | None = None  # STOP 로 바뀐 줄을 받은 시각 (time.perf_counter)
    ready: bool | None = None  # STOP 중 풀기 버튼을 누르면 풀리는가 (옛 펌웨어는 None)
    loop_max_us: int = 0
    error: str = ""

    @property
    def phase(self) -> str:
        """정지 3가지 상태: "pressed" · "waiting_restart" · "run". 모르면 "?".

        옛 펌웨어(ready 없음)는 PINS 의 비상 정지 버튼 값으로 대신 판단한다 (최대 poll_s 늦음).
        """
        if not self.connected:
            return "?"
        if self.state == "RUN":
            return "run"
        if self.state != "STOP":
            return "?"
        ready = self.ready
        if ready is None and "estop_open" in self.pins:
            ready = not self.pins["estop_open"]
        if ready is None:
            return "?"
        return "waiting_restart" if ready else "pressed"


class PicoLink:
    """제어 포트 하나. 읽기 스레드가 줄을 받아 events 큐에 넣고 state 를 고친다.

    heartbeat 를 켜면 hb_period_s 마다 'HB' 를 보낸다. 포트가 끊기면 2초마다 다시 찾는다.
    """

    def __init__(self, port: str | None = None, hb_period_s: float = 0.1, poll_s: float = 0.5):
        self.fixed_port = port
        self.hb_period_s = hb_period_s
        self.poll_s = poll_s
        self.state = LinkState()
        self.events: queue.Queue = queue.Queue()
        self.hb_enabled = False
        self._ser = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    # ----- 바깥에서 부르는 것 -----
    def start(self) -> None:
        for fn in (self._reader, self._heartbeat, self._poller):
            t = threading.Thread(target=fn, daemon=True)
            t.start()
            self._threads.append(t)

    def close(self) -> None:
        self._stop.set()
        with self._lock:
            if self._ser is not None:
                try:
                    self._ser.close()
                except Exception:
                    pass
                self._ser = None

    def send(self, line: str) -> bool:
        with self._lock:
            if self._ser is None:
                return False
            try:
                self._ser.write((line.strip() + "\n").encode())
                return True
            except Exception as e:
                self._drop(f"보내기 실패: {e}")
                return False

    def stop(self, reason: str = "panel") -> bool:
        """노트북에서 정지 (Pico 에 STOP). 풀기는 못 한다."""
        return self.send(f"STOP {reason}")

    def set_heartbeat(self, on: bool, timeout_ms: int = 500) -> None:
        """켜면 Pico 가 timeout_ms 넘게 HB 를 못 받을 때 정지. 끄면 검사도 끈다."""
        if on:
            self.send(f"HBTIMEOUT {int(timeout_ms)}")
            self.send("HB")
            self.hb_enabled = True
        else:
            self.hb_enabled = False
            self.send("HBTIMEOUT 0")

    # ----- 스레드 -----
    def _drop(self, why: str) -> None:
        # _lock 을 잡은 채 부른다
        if self._ser is not None:
            try:
                self._ser.close()
            except Exception:
                pass
        self._ser = None
        self.state.connected = False
        self.state.error = why
        self.events.put({"kind": "disconnected", "text": why})

    def _ensure_open(self) -> bool:
        with self._lock:
            if self._ser is not None:
                return True
        port = self.fixed_port or scan().get("control")
        if not port:
            self.state.error = "Pico 제어 포트를 못 찾음 (USB 확인)"
            return False
        try:
            import serial

            ser = serial.Serial(port, 115200, timeout=0.1)
        except Exception as e:
            self.state.error = f"{port} 를 못 엶: {e}"
            return False
        with self._lock:
            self._ser = ser
        self.state.connected, self.state.port, self.state.error = True, port, ""
        self.events.put({"kind": "connected", "port": port})
        if self.hb_enabled:  # 다시 붙었으면 heartbeat 설정도 다시
            self.send("HB")
        self.send("STATUS")
        return True

    def _reader(self) -> None:
        buf = b""
        while not self._stop.is_set():
            if not self._ensure_open():
                time.sleep(2.0)
                continue
            with self._lock:
                ser = self._ser
            try:
                # 와 있는 만큼 바로 읽는다 (read(512) 는 timeout 까지 기다려 정지 시각이 늦어짐)
                chunk = ser.read(max(1, ser.in_waiting)) if ser is not None else b""
            except Exception as e:
                with self._lock:
                    self._drop(f"읽기 실패: {e}")
                continue
            buf += chunk
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                ev = parse_line(raw.decode(errors="replace"))
                self._apply(ev)
                if ev["kind"] != "pins":  # 핀은 자주 오니 상태만 고치고 기록에는 안 넣음
                    self.events.put(ev)

    def _heartbeat(self) -> None:
        while not self._stop.is_set():
            if self.hb_enabled:
                self.send("HB")
            time.sleep(self.hb_period_s)

    def _poller(self) -> None:
        while not self._stop.is_set():
            if self.state.connected:
                self.send("PINS")
            time.sleep(self.poll_s)

    def _apply(self, ev: dict) -> None:
        s = self.state
        k = ev["kind"]
        if k == "state":
            if ev["state"] == "STOP" and s.state != "STOP":
                s.stop_t = time.perf_counter()
            s.state, s.reasons = ev["state"], ev["reasons"]
            s.ready = ev.get("ready") if ev["state"] == "STOP" else None
        elif k == "pins":
            s.pins = ev
        elif k == "arm":
            s.arms[ev["arm"]] = ev
        elif k == "hold":
            s.holds[ev["arm"]] = ev
        elif k == "hb":
            s.hb_timeout_ms = ev["timeout_ms"]
        elif k == "loop":
            s.loop_max_us = ev["max_us"]
