"""정지 경로 비교 실험 (firmware/pico_estop/tools/stop_bench.py) — 장치 없이 (#194)."""

import argparse
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "firmware" / "pico_estop" / "tools"))
import motion_test as mt  # noqa: E402
import pytest  # noqa: E402
import stop_bench as sb  # noqa: E402


def status(mid: int, pos: int, n: int = 2) -> bytes:
    body = bytes([mid, 2 + n, 0, *pos.to_bytes(n, "little")])
    return b"\xff\xff" + body + bytes([mt.checksum(body)])


class FakeServos:
    """Pico 너머 서보 6개 흉내. 요청을 되돌려 주고(기판 echo) 답을 붙인다. 쓴 패킷은 written 에.
    regs = 위치 말고 다른 번지 값 {번지: 값} (모든 모터 같음)."""

    def __init__(self, pos=None, sync_ok=True, echo=True, missing=(), regs=None):
        self.pos = pos or {i: 2000 + i for i in mt.IDS}
        self.regs = regs or {}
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
            addr, n = pkt[5], pkt[6]
            for mid in pkt[7:-1]:
                if mid not in self.missing:
                    val = self.pos[mid] if addr == mt.ADDR_PRESENT else self.regs.get(addr, 0)
                    self.rx += status(mid, val, n)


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


class FakeReleaseSer(FakeCtrlSer):
    """RELEASE 에 답하는 제어 포트. bench=True 면 실험용 펌웨어처럼 풀린다."""

    def __init__(self, bench: bool):
        super().__init__()
        self.bench = bench

    def write(self, data):
        if data.strip() == b"RELEASE":
            if self.bench:
                self.rx += b"OK RELEASE bench\nSTATE RUN\n"
            else:
                self.rx += "ERR 풀기는 Pico 의 실물 버튼으로만\n".encode()
        else:
            super().write(data)


def test_release_auto_with_bench_firmware():
    ctrl = sb.Ctrl(FakeReleaseSer(bench=True))
    try:
        assert sb.release(ctrl, True, "누르세요", timeout=0.2)
    finally:
        ctrl.close()


def test_release_falls_back_to_human_when_refused(capsys):
    ser = FakeReleaseSer(bench=False)
    ctrl = sb.Ctrl(ser)
    try:
        assert not sb.release(ctrl, True, "풀기 버튼을 누르세요", timeout=0.2)  # 아무도 안 누름
        out = capsys.readouterr().out
        assert "원격 풀기 안 됨" in out and "풀기 버튼을 누르세요" in out
        ser.rx += b"STATE RUN\n"  # 사람이 누름
        assert sb.release(ctrl, False, "누르세요", timeout=1.0)
    finally:
        ctrl.close()


# ---------------- 두 팔 · 정지 순서 (12/07) ----------------
def test_parse_arms():
    assert sb.parse_arms("1,2") == ["follower_1", "follower_2"]
    assert sb.parse_arms("2, 1") == ["follower_1", "follower_2"]
    assert sb.parse_arms("2") == ["follower_2"]
    for bad in ("", "3", "1,1", "a"):
        with pytest.raises(ValueError):
            sb.parse_arms(bad)


@pytest.mark.parametrize("order", ["seq", "par"])
def test_laptop_stop_arms_stops_every_arm(order):
    s1, s2 = FakeServos(), FakeServos(pos={i: 3000 + i for i in mt.IDS})
    buses = {"follower_1": sb.FastBus(s1), "follower_2": sb.FastBus(s2)}
    pool = ThreadPoolExecutor(max_workers=2) if order == "par" else None
    try:
        res = sb.laptop_stop_arms(buses, "sync", "a", {}, pool)
    finally:
        if pool:
            pool.shutdown()
    assert res["follower_1"][0] == s1.pos and res["follower_2"][0] == s2.pos
    assert s1.written[-1] == sb.hold_packet(s1.pos)
    assert s2.written[-1] == sb.hold_packet(s2.pos)


class SlowServos(FakeServos):
    """쓰기 하나에 delay 초 걸리는 포트 (스레드로 함께 하면 겹쳐야 함)."""

    def __init__(self, delay, **kw):
        super().__init__(**kw)
        self.delay = delay

    def write(self, pkt):
        time.sleep(self.delay)
        super().write(pkt)


def test_laptop_stop_arms_par_overlaps_seq_does_not():
    cache = {i: 1000 + i for i in mt.IDS}  # C: 쓰기 하나뿐
    caches = {"follower_1": cache, "follower_2": cache}

    def run(pool):
        buses = {n: sb.FastBus(SlowServos(0.05)) for n in caches}
        t0 = time.perf_counter()
        res = sb.laptop_stop_arms(buses, "seq", "c", caches, pool)
        return time.perf_counter() - t0, res

    seq_s, _ = run(None)
    with ThreadPoolExecutor(max_workers=2) as pool:
        par_s, res = run(pool)
    assert seq_s >= 0.1 and par_s < 0.09  # 함께면 두 쓰기가 겹친다
    assert all(r[0] == cache for r in res.values())


def test_trace_fields_reads_order_and_ms():
    tr = sb.parse_trace(
        "TRACE src=BUTTON path=pico arm=follower_2 read=SEQ hold=A order=PAR t0=10 t1=1510 "
        "dt_us=1500 idle_us=600 read_us=500 write_us=400 ok=6/6 age_us=0"
    )
    f = sb.trace_fields(tr)
    assert (
        f["dt_ms"] == 1.5 and f["pico_order"] == "PAR" and f["idle_ms"] == 0.6 and f["ok"] == "6/6"
    )
    lap = sb.trace_fields(
        sb.parse_trace("TRACE src=DANGER path=laptop arm=follower_1 t0=1 t1=2 dt_us=1")
    )
    assert lap["path"] == "laptop" and lap["idle_ms"] == "" and lap["pico_order"] == ""
    assert "note" in sb.trace_fields(sb.parse_trace("TRACE src=DANGER path=laptop timeout"))


def test_teach_saves_pose_per_arm_and_keeps_other(tmp_path):
    f = tmp_path / "poses.json"
    a = [100, 200, 300, 400, 500, 600]
    assert mt.save_poses(f, [a, a])  # follower_1 (패널이 쓰는 자리)
    servos = FakeServos(pos={i: 3000 + i for i in mt.IDS})
    pose = sb.teach(sb.FastBus(servos), "follower_2", 2, f)
    assert pose == [3000 + i for i in mt.IDS]
    assert mt.load_poses(f, "follower_2") == [None, pose]
    assert mt.load_poses(f) == [a, a]  # 다른 팔 자세는 그대로
    assert all(p[4] == 0x02 for p in servos.written)  # 읽기만 보냄


def test_teach_refuses_partial_read(tmp_path):
    f = tmp_path / "poses.json"
    with pytest.raises(RuntimeError):
        sb.teach(sb.FastBus(FakeServos(missing={3})), "follower_1", 1, f)
    assert not f.exists()


def test_arm_picks_main_motor():
    a = [2000] * 6
    b = [2000, 2000, 2600, 2000, 2000, 2000]
    arm = sb.Arm("follower_1", sb.FastBus(FakeServos()), a, b)
    assert arm.motor == 2 and arm.cache == {} and arm.trace == []


# ---------------- 실제 프로그램과 같은 움직임 (12/09 B) ----------------
def test_steps_toward_matches_real_program():
    """robot.steps_toward(도 단위)와 같은 걸음 — 스텝으로 바꿔 비교."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.hw import robot

    cur = [2000, 1500, 2600, 2048, 1000, 1800]
    target = [2400, 1500, 2100, 2148, 1000, 1700]
    for pct in (10, 20, 30):
        ours = sb.steps_toward(cur, target, pct)
        deg = robot.steps_toward(
            [c * mt.STEP_DEG for c in cur], [t * mt.STEP_DEG for t in target], pct
        )
        assert len(ours) == len(deg)
        for o, d in zip(ours, deg, strict=True):
            assert o == [round(v / mt.STEP_DEG) for v in d]
        assert ours[-1] == target
    # 상수도 실제 프로그램과 같다
    assert sb.TICK_S == robot.TICK_S and sb.MAX_SPEED_PCT == robot.MAX_SPEED_PCT
    assert sb.MAX_REL_TICKS == pytest.approx(robot.MAX_STEP_DEG / mt.STEP_DEG)


def test_steps_toward_step_limit_and_speed_clamp():
    cur, target = [2000] * 6, [2000, 2000, 3000, 2000, 2000, 2000]
    for pct in (5, 20, 30, 99):
        steps = sb.steps_toward(cur, target, pct)
        lim = min(pct, sb.MAX_SPEED_PCT) * sb.STEP_DEG_PER_PCT / mt.STEP_DEG
        prev = cur
        for s in steps:
            assert abs(s[2] - prev[2]) <= lim + 1  # 반올림 1스텝
            prev = s
    assert len(sb.steps_toward(cur, target, 99)) == len(sb.steps_toward(cur, target, 30))


def test_clip_goal_like_lerobot_max_relative_target():
    lim = sb.MAX_REL_TICKS  # 10° ≈ 113.8 스텝
    got = sb.clip_goal([2500, 1500, 2010, 2000, 2000, 2000], [2000] * 6)
    assert got == [round(2000 + lim), round(2000 - lim), 2010, 2000, 2000, 2000]


def test_goal_position_packet_writes_position_only_no_speed():
    pkt = sb.goal_position_packet([100, 200, 300, 400, 500, 4200])
    assert pkt[4] == 0x83 and pkt[5] == mt.ADDR_GOAL and pkt[6] == 2  # 2바이트 = 위치만
    assert pkt[-4:-1] == bytes([6, 0xFF, 0x0F])  # 4200 → 4095 로 자름


def test_read_regs_reads_other_addresses():
    bus = sb.FastBus(
        FakeServos(regs={sb.ADDR_GOAL_SPEED: 500, sb.ADDR_ACC: 254, mt.ADDR_TORQUE: 1})
    )
    assert bus.read_regs(sb.ADDR_GOAL_SPEED, 2) == dict.fromkeys(mt.IDS, 500)
    assert bus.read_regs(sb.ADDR_ACC, 1) == dict.fromkeys(mt.IDS, 254)
    assert bus.read_regs(mt.ADDR_TORQUE, 1) == dict.fromkeys(mt.IDS, 1)
    assert sb.regs_text(dict.fromkeys(mt.IDS, 0)) == "0"
    assert sb.regs_text({1: 0, 2: 500, 3: 0, 4: 0, 6: 0}) == "0/500/0/0/?/0"


def make_moving_arm(servos, ui=False):
    a = [2000] * 6
    b = [2000, 2000, 2600, 2000, 2000, 2000]
    arm = sb.Arm("follower_1", sb.FastBus(servos), a, b)
    servos.pos = dict(zip(mt.IDS, a, strict=True))
    assert arm.start_move(b, 20, now=0.0)
    servos.written.clear()
    arm.trace = []
    arm.next_ui = arm.next_tq = 0.0 if ui else 1e9
    return arm


def test_service_move_step_is_sync_read_then_goal_write():
    servos = FakeServos()
    arm = make_moving_arm(servos)
    nxt = sb.service(arm, 0.0, ui_period=0.0, clock=lambda: 0.0)
    assert [p[4] for p in servos.written] == [0x82, 0x83]  # SYNC_READ → SYNC_WRITE
    assert servos.written[0][5] == mt.ADDR_PRESENT and servos.written[1][6] == 2
    assert arm.step_i == 1 and nxt == pytest.approx(sb.TICK_S)
    # 아직 때가 안 됐으면 아무것도 안 보냄
    sb.service(arm, 0.01, ui_period=0.0, clock=lambda: 0.01)
    assert len(servos.written) == 2
    assert arm.cache and arm.trace == [(0.0, 2000)]


def test_service_ui_reads_positions_and_torque_once_per_second():
    servos = FakeServos(regs={mt.ADDR_TORQUE: 1})
    arm = make_moving_arm(servos, ui=True)
    arm.moving = False  # 화면 읽기만
    sb.service(arm, 0.0, ui_period=1 / 30, clock=lambda: 0.0)
    reads = [(p[5], p[6]) for p in servos.written]
    assert reads == [(mt.ADDR_PRESENT, 2), (mt.ADDR_TORQUE, 1)]
    servos.written.clear()
    sb.service(arm, 0.04, ui_period=1 / 30, clock=lambda: 0.04)
    assert [(p[5], p[6]) for p in servos.written] == [(mt.ADDR_PRESENT, 2)]  # 토크는 1초 뒤
    assert all(p[4] == 0x82 for p in servos.written)  # 화면은 쓰지 않음


def test_service_stops_moving_when_read_fails_like_real_failed():
    servos = FakeServos()
    arm = make_moving_arm(servos)
    servos.missing = {4}
    sb.service(arm, 0.0, ui_period=0.0, clock=lambda: 0.0)
    assert not arm.moving and arm.move_done and "4" not in arm.note and "5/6" in arm.note
    assert all(p[4] != 0x83 for p in servos.written)  # 목표를 쓰지 않음


def test_start_move_refuses_without_full_read():
    servos = FakeServos(missing={2})
    arm = sb.Arm("follower_1", sb.FastBus(servos), [2000] * 6, [2100] * 6)
    assert not arm.start_move(arm.b, 20, now=0.0)
    assert arm.move_done and arm.steps == [] and "5/6" in arm.note


def test_sweep_conditions_order_and_count():
    conds = sb.sweep_conditions([10, 20, 30], ["seq", "sync"], ["a", "c"], ["seq", "par"])
    assert len(conds) == 24
    assert conds[0] == {"speed_pct": 10, "read": "seq", "hold": "a", "order": "seq"}
    assert conds[1]["order"] == "par"  # 순서가 가장 안쪽
    assert conds[8]["speed_pct"] == 20  # 속도가 가장 바깥
    assert conds[-1] == {"speed_pct": 30, "read": "sync", "hold": "c", "order": "par"}


def test_run_sweep_calls_each_condition_from_start(monkeypatch):
    seen = []
    monkeypatch.setattr(sb, "run_trials", lambda a: seen.append((a.speed_pct, a.read, a.label)))
    args = argparse.Namespace(
        item=1,
        speeds="10,20",
        reads="seq",
        holds="a",
        orders="seq,par",
        start=2,
        arms="1,2",
        ui_hz=30.0,
        trials=1,
        auto_release=True,
    )
    sb.run_sweep(args)
    assert [(s, r) for s, r, _ in seen] == [(10.0, "seq"), (20.0, "seq"), (20.0, "seq")]
    assert seen[0][2].startswith("조건 2/4: 속도 10%")


def test_save_traces_writes_rows_next_to_csv(tmp_path):
    csv_path = tmp_path / "20261209_000000_item3_x.csv"
    rows = [({"trial": 1, "arm": "follower_1"}, [(-10.0, 2000), (5.5, 2010)])]
    out = sb.save_traces(rows, csv_path)
    assert out.name == "20261209_000000_item3_x_trace.csv"
    lines = out.read_text(encoding="utf-8").splitlines()
    assert lines == ["trial,arm,t_ms,pos", "1,follower_1,-10.0,2000", "1,follower_1,5.5,2010"]
