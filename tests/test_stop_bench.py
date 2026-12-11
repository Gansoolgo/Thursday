"""정지 경로 비교 실험 (firmware/pico_estop/tools/stop_bench.py) — 장치 없이 (#194)."""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "firmware" / "pico_estop" / "tools"))
import motion_test as mt  # noqa: E402
import pytest  # noqa: E402
import stop_bench as sb  # noqa: E402


def status(mid: int, pos: int) -> bytes:
    body = bytes([mid, 4, 0, pos & 0xFF, pos >> 8])
    return b"\xff\xff" + body + bytes([mt.checksum(body)])


class FakeServos:
    """Pico 너머 서보 6개 흉내. 요청을 되돌려 주고(기판 echo) 답을 붙인다. 쓴 패킷은 written 에."""

    def __init__(self, pos=None, sync_ok=True, echo=True, missing=()):
        self.pos = pos or {i: 2000 + i for i in mt.IDS}
        self.sync_ok, self.echo, self.missing = sync_ok, echo, set(missing)
        self.rx = b""
        self.written: list[bytes] = []

    @property
    def in_waiting(self):
        return len(self.rx)

    def reset_input_buffer(self):
        self.rx = b""

    def read(self, n):
        out, self.rx = self.rx[:n], self.rx[n:]
        return out

    def flush(self):
        pass

    def close(self):
        pass

    def write(self, pkt):
        self.written.append(bytes(pkt))
        if self.echo:
            self.rx += pkt
        instr = pkt[4]
        if instr == 0x02 and pkt[2] not in self.missing:
            self.rx += status(pkt[2], self.pos[pkt[2]])
        elif instr == 0x82 and self.sync_ok:
            for mid in pkt[7:-1]:
                if mid not in self.missing:
                    self.rx += status(mid, self.pos[mid])


def test_sync_read_packet_matches_firmware():
    # 펌웨어 test_build_sync_read 와 같은 바이트: FF FF FE 0A 82 38 02 01..06 CHK
    pkt = sb.sync_read_packet(mt.IDS, 56, 2)
    assert pkt[:-1] == bytes.fromhex("fffffe0a8238020102030405 06".replace(" ", ""))
    assert pkt[-1] == mt.checksum(pkt[2:-1])


def test_hold_packet_writes_only_goal_position():
    pkt = sb.hold_packet({2: 0x0102, 1: 0x0800})
    # SYNC_WRITE 42번지 2바이트, ID 순서대로. 속도 · 토크는 안 씀
    assert pkt[4] == 0x83 and pkt[5] == mt.ADDR_GOAL and pkt[6] == 2
    assert pkt[7:13] == bytes([1, 0x00, 0x08, 2, 0x02, 0x01])


def test_split_packets_skips_noise_and_keeps_tail():
    a, b = status(1, 100), status(2, 200)
    pkts, tail = sb.split_packets(b"\x00\x13" + a + b[:4])
    assert pkts == [a] and tail == b[:4]
    pkts, tail = sb.split_packets(tail + b[4:])
    assert pkts == [b] and tail == b""


def test_split_packets_bad_checksum_resyncs():
    bad = bytearray(status(1, 100))
    bad[-1] ^= 0xFF
    good = status(3, 300)
    pkts, _ = sb.split_packets(bytes(bad) + good)
    assert pkts == [good]


def test_positions_skip_echoed_request():
    req = mt.read_packet(1, 56, 2)  # 길이 8 이라 위치 답과 모양이 같다 → 요청 그대로면 건너뜀
    assert sb.positions_from([req, status(1, 1234)], req) == {1: 1234}


@pytest.mark.parametrize("echo", [True, False])
def test_fastbus_seq_and_sync_read_all(echo):
    bus = sb.FastBus(FakeServos(echo=echo))
    want = {i: 2000 + i for i in mt.IDS}
    assert bus.read_seq() == want
    assert bus.read_sync() == want
    assert bus.read("sync") == want and bus.read("seq") == want


def test_fastbus_sync_unsupported_returns_empty_quickly():
    bus = sb.FastBus(FakeServos(sync_ok=False))
    t0 = time.perf_counter()
    assert bus.read_sync() == {}
    assert time.perf_counter() - t0 < sb.READ_TIMEOUT_S + 0.05


def test_fastbus_missing_motor_is_left_out():
    bus = sb.FastBus(FakeServos(missing={4}))
    assert 4 not in bus.read_seq() and len(bus.read_seq()) == 5
    assert 4 not in bus.read_sync() and len(bus.read_sync()) == 5


def test_fastbus_seq_abort_stops_between_motors():
    servos = FakeServos()
    bus = sb.FastBus(servos)
    calls = {"n": 0}

    def abort():
        calls["n"] += 1
        return calls["n"] > 2

    assert list(bus.read_seq(abort=abort)) == [1, 2]
    assert len(servos.written) == 2


def test_best_offset_uses_shortest_round_trip():
    # 진짜 offset = 5_000_000µs. 왕복 긴 표본은 Pico 값이 한쪽으로 치우침
    samples = [
        (1.000, 6_000_900, 1.002),  # 왕복 2ms, 치우침
        (2.000, 7_000_100, 2.0002),  # 왕복 0.2ms
        (3.000, 8_003_000, 3.005),
    ]
    off, rtt = sb.best_offset(samples)
    assert rtt == pytest.approx(200, abs=1)
    assert off == pytest.approx(5_000_000, abs=100)


def test_to_laptop_s_handles_32bit_wrap():
    off = 5_000_000.0
    near = 4300.0  # 노트북 4300초 → Pico 4_305_000_000µs → 32비트로는 돎
    pico = int(near * 1e6 + off) % sb.U32
    assert sb.to_laptop_s(pico, off, near) == pytest.approx(near, abs=1e-6)
    assert sb.to_laptop_s(pico - 1000, off, near) == pytest.approx(near - 0.001, abs=1e-6)


def test_summarize_and_fmt():
    s = sb.summarize([3.0, 1.0, 2.0, 10.0])
    assert s["n"] == 4 and s["median"] == 2.5 and s["max"] == 10.0 and s["min"] == 1.0
    assert sb.summarize([]) == {"n": 0}
    assert sb.fmt({"n": 0}) == "없음"


def test_read_timing_counts_failures():
    res = sb.read_timing(sb.FastBus(FakeServos(sync_ok=False)), 3)
    assert res["seq"]["n"] == 3 and res["seq"]["fail"] == 0
    assert res["sync"]["n"] == 0 and res["sync"]["fail"] == 3


def test_parse_trace_lines():
    t = sb.parse_trace(
        "TRACE src=BUTTON path=pico arm=follower_1 read=SYNC hold=A t0=10 t1=1510 dt_us=1500 "
        "idle_us=600 read_us=500 write_us=400 ok=6/6 age_us=0"
    )
    assert t["path"] == "pico" and t["dt_us"] == "1500" and not t["timeout"]
    t = sb.parse_trace("TRACE src=DANGER path=laptop arm=follower_1 t0=10 t1=900 dt_us=890")
    assert t["path"] == "laptop" and t["dt_us"] == "890"
    assert sb.parse_trace("TRACE src=DANGER path=laptop timeout")["timeout"]
    assert sb.parse_trace("HOLD arm=follower_1 ok=6/6 us=1") is None


def test_laptop_stop_a_reads_then_writes_current():
    servos = FakeServos()
    pos, t = sb.laptop_stop(sb.FastBus(servos), "sync", "a", cache={i: 1 for i in mt.IDS})
    assert pos == servos.pos  # 저장값이 아니라 지금 읽은 값
    assert servos.written[-1] == sb.hold_packet(servos.pos)
    assert t["t_start"] <= t["t_read"] <= t["t_write"]


def test_laptop_stop_c_writes_cache_without_reading():
    servos = FakeServos()
    cache = {i: 1000 + i for i in mt.IDS}
    pos, _ = sb.laptop_stop(sb.FastBus(servos), "seq", "c", cache)
    assert pos == cache
    assert servos.written == [sb.hold_packet(cache)]  # 읽기 없이 쓰기 하나


def test_laptop_stop_c_without_full_cache_falls_back_to_read():
    servos = FakeServos()
    pos, _ = sb.laptop_stop(sb.FastBus(servos), "seq", "c", cache={1: 5})
    assert pos == servos.pos and len(servos.written) == 7  # READ 6 + 정지 1


class FakeCtrlSer:
    """Pico 제어 포트 흉내: TIME 에 답한다."""

    def __init__(self):
        self.rx = b""
        self.offset_us = 7_000_000

    @property
    def in_waiting(self):
        return len(self.rx)

    def read(self, n):
        if not self.rx:
            time.sleep(0.001)
        out, self.rx = self.rx[:n], self.rx[n:]
        return out

    def write(self, data):
        if data.strip() == b"TIME":
            us = int(time.perf_counter() * 1e6 + self.offset_us) % sb.U32
            self.rx += f"TIME us={us}\n".encode()
        elif data.startswith(b"PULSE"):
            self.rx += b"OK PULSE 50\nDANGER t0=123456\n"

    def flush(self):
        pass

    def close(self):
        pass


def test_ctrl_time_sync_and_danger_event():
    ser = FakeCtrlSer()
    ctrl = sb.Ctrl(ser)
    try:
        off, rtt = ctrl.time_sync(20)
        diff = (off - ser.offset_us + sb.U32 / 2) % sb.U32 - sb.U32 / 2  # 32비트로 감은 차이
        assert abs(diff) < rtt / 2 + 2000
        ctrl.send("PULSE 50")
        assert ctrl.danger.wait(1.0)
        assert ctrl.danger_t0 == 123456
    finally:
        ctrl.close()
