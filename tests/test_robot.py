"""app/hw/robot.py 테스트.

CI 에는 로봇이 없으므로 모터 버스 대역(tests 안에서만)으로 시험 (AGENTS.md 3번).
"""

import pytest

from app.hw import robot as rb


class FakeBus:
    """STS3215 흉내: 토크를 꺼도 목표 위치(Goal_Position)를 쓰면 그 모터 토크가 다시 켜짐.

    (12/02 리더 2 로 실측)
    """

    def __init__(self):
        self.pos = {n: 0.0 for n in rb.JOINTS}
        self.written = []
        self.tq = {n: 1 for n in rb.JOINTS}
        self.retries = []  # sync_read 에 넘어온 num_retry
        self.grip_temps = []  # 차례로 돌려줄 집게 온도 (비면 41). Exception 이면 그 읽기 실패
        self.load = 1024 + 300  # 방향 비트 + 30 %
        self.volt = 121
        # Present_Position 읽기마다 하나씩 꺼내 덮어쓸 값 (12/11: 응답이 섞여 엉뚱하게 읽힘).
        # None 이면 그 읽기는 정상
        self.glitches = []
        self.follow = True  # Goal_Position 을 쓰면 모터가 바로 그 자리로 감 (False: 안 움직임)

    def enable_torque(self):
        self.tq = {n: 1 for n in rb.JOINTS}

    def disable_torque(self):
        self.tq = {n: 0 for n in rb.JOINTS}

    def sync_read(self, name, normalize=True, num_retry=0):
        self.retries.append(num_retry)
        if name == "Present_Position":
            g = self.glitches.pop(0) if self.glitches else None
            return {**self.pos, **(g or {})}
        if name == "Torque_Enable":
            return dict(self.tq)
        if name == "Present_Load":
            return {n: self.load for n in rb.JOINTS}
        if name == "Present_Temperature":
            t = self.grip_temps.pop(0) if self.grip_temps else 41
            if isinstance(t, Exception):
                raise t
            return {n: (t if n == "gripper" else 41) for n in rb.JOINTS}
        if name == "Present_Voltage":
            return {n: self.volt for n in rb.JOINTS}
        raise KeyError(name)

    def sync_write(self, name, values):
        self.written.append((name, dict(values)))
        if name == "Goal_Position":
            for n, v in values.items():
                self.tq[n] = 1
                if self.follow:
                    self.pos[n] = v


class FakeDev:
    is_calibrated = True

    def __init__(self):
        self.bus = FakeBus()
        self.actions = []

    def send_action(self, action):
        self.actions.append(action)
        for k, v in action.items():
            self.bus.pos[k.removesuffix(".pos")] = v
        return action


def connected_arm():
    arm = rb.SO101Arm("COM_TEST")
    arm.dev, arm.status = FakeDev(), "연결됨"
    return arm


def test_clamp_and_load_decode():
    assert rb.clamp([999, -999, 0, 0, 0, 150]) == [110.0, -100.0, 0.0, 0.0, 0.0, 100.0]
    assert rb.decode_load(1024 + 300) == 30.0


def test_load_decode_negative_is_small_not_99_percent():
    # 12/02 실측: 움직이는 동안 원래 값 -36 · -68 → 예전 코드는 98.8 % · 95.6 % 로 읽어 팔을 세웠다
    assert rb.decode_load(-28) == 2.8
    assert rb.decode_load(-36) == 3.6
    assert rb.decode_load(-68) == 6.8
    assert rb.decode_load(44) == 4.4
    assert rb.decode_load(0) == 0.0
    assert rb.decode_load(-2000) == 100.0  # 이상한 값도 100 % 를 넘지 않게


def test_steps_are_small_and_end_at_target():
    steps = rb.steps_toward([0] * 6, [27, 0, 0, 0, 0, 0], speed_pct=30)
    assert steps[-1][0] == pytest.approx(27)
    assert (
        max(abs(b[0] - a[0]) for a, b in zip([[0] * 6] + steps, steps, strict=False)) <= 2.7 + 1e-9
    )


def test_speed_is_capped():
    fast = rb.steps_toward([0] * 6, [90, 0, 0, 0, 0, 0], speed_pct=100)
    capped = rb.steps_toward([0] * 6, [90, 0, 0, 0, 0, 0], speed_pct=rb.MAX_SPEED_PCT)
    assert len(fast) == len(capped)


def test_not_connected_reads_none_and_cannot_move():
    arm = rb.SO101Arm("COM_NONE")
    assert arm.read_joints() is None
    assert arm.move_joints([0] * 6) == "UNAVAILABLE"
    arm.stop()  # 연결 없어도 에러 없음


def test_read_joints_and_motors_in_order():
    arm = connected_arm()
    arm.dev.bus.pos["elbow_flex"] = 45.0
    assert arm.read_joints()[2] == 45.0
    m = arm.read_motors()
    assert [x.name for x in m] == rb.JOINTS and m[0].load_pct == 30.0 and m[0].voltage_v == 12.1


def test_move_clamps_and_reaches_target():
    arm = connected_arm()
    assert arm.move_joints([500, 0, 0, 0, 0, 50], speed_pct=30) == "SUCCESS"
    assert arm.read_joints()[0] == 110.0 and arm.read_joints()[5] == 50.0


def test_stop_holds_and_blocks_moves():
    arm = connected_arm()
    arm.stop()
    assert arm.dev.bus.written[-1][0] == "Goal_Position"
    assert arm.move_joints([10, 0, 0, 0, 0, 0]) == "ESTOP"
    arm.release_stop()
    assert arm.move_joints([10, 0, 0, 0, 0, 0]) == "SUCCESS"


def test_leader_cannot_move():
    arm = rb.SO101Arm("COM_TEST", role="leader")
    arm.dev, arm.status = FakeDev(), "연결됨"
    assert arm.move_joints([10, 0, 0, 0, 0, 0]) == "UNAVAILABLE"


def test_connect_failure_is_a_status_not_a_crash():
    arm = rb.SO101Arm("COM_DOES_NOT_EXIST")
    assert arm.connect() == "연결 실패"
    assert arm.error


def test_follower_gains_go_to_joints_only_not_the_gripper():
    """12/15: P 32 · I 2 로 작은 명령 무시 · 처짐이 줄었다. 집게는 쥐는 동안 I 가 힘을 쌓아 과열될
    수 있고 잡힘 판정 (부하 5%) 이 기본 게인에서 잰 값이라 LeRobot 기본 게인 그대로 둔다."""
    import contextlib
    from types import SimpleNamespace

    writes = []

    class Bus:
        motors = [
            "shoulder_pan",
            "shoulder_lift",
            "elbow_flex",
            "wrist_flex",
            "wrist_roll",
            "gripper",
        ]
        torque_off = False

        @contextlib.contextmanager
        def torque_disabled(self):
            self.torque_off = True
            yield
            self.torque_off = False

        def configure_motors(self):
            writes.append(("configure_motors",))

        def write(self, name, motor, value):
            assert self.torque_off  # EEPROM 값은 토크를 끈 채 쓴다 (LeRobot 과 같음)
            writes.append((name, motor, value))

    cfg = SimpleNamespace(
        position_p_coefficient=16, position_i_coefficient=0, position_d_coefficient=32
    )
    rb.configure_follower(SimpleNamespace(bus=Bus(), config=cfg), (32, 2, 30))
    got = {(n, m): v for n, m, v in (w for w in writes if len(w) == 3)}
    for j in Bus.motors[:5]:
        assert (
            got[("P_Coefficient", j)],
            got[("I_Coefficient", j)],
            got[("D_Coefficient", j)],
        ) == (32, 2, 30)
    assert (got[("P_Coefficient", "gripper")], got[("I_Coefficient", "gripper")]) == (16, 0)
    assert got[("Max_Torque_Limit", "gripper")] == 500 and writes[0] == ("configure_motors",)


def test_follower_gains_out_of_range_are_refused():
    with pytest.raises(ValueError):
        rb.SO101Arm("COM_TEST", pid=(60, 0, 32))
    with pytest.raises(ValueError):
        rb.SO101Arm("COM_TEST", pid=(32, 9, 32))
    assert rb.SO101Arm("COM_TEST").pid is None  # 기본 = LeRobot 게인 (바꾸지 않음)


def test_follower_gains_are_checked_before_any_rounding():
    """Codex 리뷰 (12/16): int() 로 먼저 자르면 [32, 0.5, 32] 의 I 가 0 이 되고 [48.9, -0.5, 32] 가
    (48, 0, 32) 로 통과해, 적은 값과 다른 게인이 조용히 서보에 들어간다. 정수만 받는다."""
    for bad in (
        (32, 0.5, 32),
        (48.9, 0, 32),
        (32, -0.5, 32),
        (32, -1, 32),
        (True, 0, 32),
        (32, 2, 256),
        (32, 2, 32.5),
        ("32", 2, 32),
        (32, 2),
    ):
        with pytest.raises(ValueError):
            rb.SO101Arm("COM_TEST", pid=bad)
    assert rb.SO101Arm("COM_TEST", pid=[32, 2, 32]).pid == (32, 2, 32)  # YAML 은 목록


def test_steps_start_and_end_gently():
    """S 곡선 (#96): 처음 · 마지막 걸음이 가운데 걸음보다 작다 → 출발 · 정지가 툭 끊기지 않음."""
    steps = rb.steps_toward([0] * 6, [27, 0, 0, 0, 0, 0], speed_pct=30)
    d = [b[0] - a[0] for a, b in zip([[0] * 6] + steps, steps, strict=False)]
    assert d[0] < d[len(d) // 2] and d[-1] < d[len(d) // 2]
    assert all(x > 0 for x in d)  # 뒤로 가지 않음


def test_moves_keep_a_steady_tick(monkeypatch):
    """걸음 간격이 명령 보내는 시간만큼 늘어나지 않는다 (#96)."""
    import time as _t

    arm = connected_arm()
    sent = []
    orig = arm.bus.sync_write

    def slow_send(name, values):
        _t.sleep(0.02)  # 버스가 느린 척
        sent.append(_t.perf_counter())
        return orig(name, values)

    arm.bus.sync_write = slow_send
    assert arm.move_joints([9, 0, 0, 0, 0, 0], speed_pct=30) == "SUCCESS"
    gaps = [b - a for a, b in zip(sent, sent[1:], strict=False)]
    assert gaps and max(gaps) < rb.TICK_S + 0.015


# ---- 12/11 팔 튐: 밀려도 몰아 보내지 않기 · 엉뚱하게 읽힌 위치를 믿지 않기 ----
def _goals(arm):
    return [v for k, v in arm.bus.written if k == "Goal_Position"]


def test_late_wakeup_does_not_burst_steps():
    """한 번 0.3초 멈춰도 그 뒤 밀린 걸음을 쉬지 않고 몰아 보내지 않는다."""
    import time as _t

    arm = connected_arm()
    sent = []
    orig = arm.bus.sync_write

    def send(name, values):
        if len(sent) == 3:
            _t.sleep(0.3)  # CPU 를 못 받아 멈춘 척
        sent.append(_t.perf_counter())
        return orig(name, values)

    arm.bus.sync_write = send
    assert arm.move_joints([27, 0, 0, 0, 0, 0], speed_pct=30) == "SUCCESS"
    after = [b - a for a, b in zip(sent[3:], sent[4:], strict=False)]  # 멈춘 걸음부터
    assert after and min(after) > rb.TICK_S - 0.01  # 예전: 0초 간격으로 약 6걸음


def test_move_does_not_use_lerobot_send_action():
    """LeRobot 의 10° 자르기는 몰래 읽은 위치 기준 → 쓰지 않고 목표를 직접 쓴다."""
    arm = connected_arm()
    assert arm.move_joints([9, 0, 0, 0, 0, 0], speed_pct=30) == "SUCCESS"
    assert not arm.dev.actions and _goals(arm)[-1]["shoulder_pan"] == pytest.approx(9)


def test_read_joints_drops_impossible_position():
    """위치 0 으로 읽힌 값(팔 1 shoulder_lift 약 −180°)은 None — 그 값으로 길을 만들지 않게."""
    arm = connected_arm()
    arm.bus.glitches = [{"shoulder_lift": -180.0}]
    assert arm.read_joints() is None and "shoulder_lift" in arm.error
    assert arm.read_joints() is not None and arm.error == ""  # 다음 읽기가 맞으면 지움


def test_move_stops_without_command_on_impossible_position():
    """움직이는 중 한 번 −180° 로 읽혀도 그쪽으로 목표를 보내지 않고 그 자리에서 멈춘다."""
    arm = connected_arm()
    arm.bus.glitches = [None] * 4 + [{"shoulder_lift": -180.0}]  # 시작 읽기 두 번 + 두 걸음 뒤
    assert arm.move_joints([0, 30, 0, 0, 0, 0], speed_pct=30) == "FAILED"
    goals = _goals(arm)
    assert len(goals) == 2 and "못 믿을 위치" in arm.error
    assert all(-1e-9 <= g["shoulder_lift"] <= 2.7 for g in goals)  # 0° 에서 한 걸음씩만


def test_move_stops_when_reading_is_far_from_last_goal():
    """범위 안이라도 직전 목표에서 크게 벗어난 위치(손목 회전 0 → −180° 등)면 멈춘다."""
    arm = connected_arm()
    arm.bus.glitches = [None, None, None, {"wrist_roll": -180.0}]
    assert arm.move_joints([9, 0, 0, 0, 0, 0], speed_pct=30) == "FAILED"
    assert len(_goals(arm)) == 1 and "wrist_roll" in arm.error
    assert all(abs(g["wrist_roll"]) < 1e-9 for g in _goals(arm))


def test_goal_follows_last_goal_not_misread_position():
    """조금 틀리게 읽혀도(기준 안) 목표는 직전 목표에서 한 걸음 — 읽은 값 쪽으로 끌려가지 않는다."""
    arm = connected_arm()
    arm.bus.glitches = [None, None, None, {"shoulder_pan": -10.0}]  # 15° 안이라 멈추지는 않음
    assert arm.move_joints([9, 0, 0, 0, 0, 0], speed_pct=30) == "SUCCESS"
    pan = [0.0] + [g["shoulder_pan"] for g in _goals(arm)]
    assert all(0 <= b - a <= 2.7 + 1e-9 for a, b in zip(pan, pan[1:], strict=False))


def test_gripper_goal_still_capped_near_present_when_holding():
    """쥐어서 집게가 안 닫혀도 멈추지 않는다. 목표는 예전처럼 지금 위치 −10 까지만."""
    arm = connected_arm()
    arm.bus.pos["gripper"] = 30.0
    arm.bus.follow = False  # 조각에 막혀 집게가 30 에 그대로
    assert arm.move_joints([0, 0, 0, 0, 0, 0], speed_pct=30) == "SUCCESS"
    assert min(g["gripper"] for g in _goals(arm)) == pytest.approx(30.0 - rb.MAX_STEP_DEG)


@pytest.mark.parametrize("first_bad", [[{"wrist_roll": -180.0}], [None, {"wrist_roll": -180.0}]])
def test_stop_reads_again_when_a_motor_was_misread_once(first_bad):
    """한 번 엉뚱하게 읽힌 값은 목표로 쓰지 않고, 다시 읽어 맞으면 그 자리에 세운다."""
    arm = connected_arm()
    arm.bus.pos["wrist_roll"] = 30.0
    arm.bus.glitches = first_bad
    assert arm.stop() is True and arm.error == ""
    goals = _goals(arm)
    assert "wrist_roll" not in goals[0] and "shoulder_pan" in goals[0]  # 나머지를 먼저 세운다
    assert goals[-1] == {"wrist_roll": 30.0}


def test_stop_says_it_failed_when_a_motor_cannot_be_trusted():
    """끝까지 못 믿는 모터는 직전 목표로 계속 갈 수 있다 → 세웠다고 하지 않는다 (R20-F1)."""
    arm = connected_arm()
    arm.bus.pos["shoulder_lift"] = -180.0  # 늘 이렇게 읽힌다
    assert arm.stop() is False
    assert "shoulder_lift" in arm.error and arm.error.startswith("정지 실패")
    assert all("shoulder_lift" not in g for g in _goals(arm))
    assert _goals(arm)[0]["elbow_flex"] == 0.0  # 나머지는 세웠다


@pytest.mark.parametrize("by", ["stop", "should_stop"])
def test_no_goal_goes_out_after_a_stop_during_the_read(by):
    """위치를 읽는 사이 걸린 정지 뒤에는 다음 목표를 보내지 않는다 (R20-F2)."""
    arm = connected_arm()
    reads, hand = [], []
    orig = arm.bus.sync_read

    def read(name, **kw):
        out = orig(name, **kw)
        if name == "Present_Position":
            reads.append(name)
            if len(reads) == 5:  # 시작 두 번 + 세 번째 걸음
                arm.stop() if by == "stop" else hand.append(1)
        return out

    arm.bus.sync_read = read
    assert arm.move_joints([27, 0, 0, 0, 0, 0], should_stop=lambda: bool(hand)) == "ESTOP"
    pan = [g["shoulder_pan"] for g in _goals(arm)]
    assert len(pan) >= 3 and set(pan[1:]) == {pan[1]}  # 두 걸음 뒤에는 지금 자리뿐 (정지)


def test_teleop_sends_nothing_after_a_stop_during_the_read():
    arm = connected_arm()
    arm.teleop_reset()
    orig, hit = arm.bus.sync_read, []

    def read(name, **kw):
        out = orig(name, **kw)
        if name == "Present_Position" and not hit:
            hit.append(1)
            arm.stop()
        return out

    arm.bus.sync_read = read
    assert arm.send_joints([5, 0, 0, 0, 0, 0]) is False
    assert all(g["shoulder_pan"] == 0.0 for g in _goals(arm))  # 정지 목표뿐


@pytest.mark.parametrize("misread", [90.0, 0.0])
def test_gripper_goal_does_not_jump_on_one_misread(misread):
    """집게 위치가 한 번 크게 (작게) 읽혀도 목표는 직전 목표와 이번 걸음 사이 (R20-F3)."""
    arm = connected_arm()
    arm.bus.pos["gripper"] = 20.0
    arm.bus.follow = False  # 쥔 채
    arm.bus.glitches = [None, None, None, {"gripper": misread}]
    # follow False 는 관절도 안 따라온다 → 도착 확인 (ARRIVE_DEG 8°) 안으로 6° 만 움직인다 (12/15)
    assert arm.move_joints([6, 0, 0, 0, 0, 20], speed_pct=30) == "SUCCESS"
    assert all(g["gripper"] == pytest.approx(20.0) for g in _goals(arm))


def test_move_does_not_start_from_a_misread_gripper():
    """시작 자리를 한 번 잘못 읽어도 그 값에서 출발하지 않는다. 계속 다르면 안 움직인다."""
    arm = connected_arm()
    arm.bus.pos["gripper"] = 20.0
    arm.bus.glitches = [{"gripper": 90.0}]
    assert arm.move_joints([0, 0, 0, 0, 0, 20]) == "SUCCESS"
    assert all(g["gripper"] == pytest.approx(20.0) for g in _goals(arm))
    n = len(_goals(arm))
    arm.bus.glitches = [{"gripper": 90.0}, None] * 5
    assert arm.move_joints([0, 0, 0, 0, 0, 20]) == "FAILED"
    assert len(_goals(arm)) == n and "gripper" in arm.error


def test_a_slightly_late_step_is_not_caught_up():
    """한 박자보다 덜 늦은 걸음 뒤에도 다음 걸음을 바로 붙여 보내지 않는다 (R20-F4)."""
    import time as _t

    arm = connected_arm()
    sent = []
    write = arm.bus.sync_write
    arm.bus.sync_write = lambda n, v: (sent.append(_t.perf_counter()), write(n, v))[1]

    def late():
        if len(sent) == 3:
            _t.sleep(0.04)
        return False

    assert arm.move_joints([27, 0, 0, 0, 0, 0], should_stop=late, speed_pct=30) == "SUCCESS"
    gaps = [b - a for a, b in zip(sent, sent[1:], strict=False)]
    assert min(gaps) > 0.035  # 예전: 약 10 ms


def test_stop_holds_present_when_reads_agree():
    arm = connected_arm()
    arm.bus.pos["elbow_flex"] = 45.0
    assert arm.stop() is True and _goals(arm)[-1]["elbow_flex"] == 45.0 and arm.error == ""


# ---------- 포트를 시리얼 번호로 자동 선택 (#99) ----------
PORTS = [
    rb.PortInfo("COM6", "USB-Enhanced-SERIAL CH343 (COM6)", "5B3D041258"),
    rb.PortInfo("COM7", "USB-Enhanced-SERIAL CH343 (COM7)", "5AAF218987"),
    rb.PortInfo("COM3", "표준 직렬 포트", ""),
]


def test_match_port_by_serial():
    assert rb.match_port(PORTS, "5B3D041258") == "COM6"
    assert rb.match_port(PORTS, " 5aaf218987 ") == "COM7"  # 대소문자 · 공백 무시


def test_match_port_none_when_missing_or_empty():
    assert rb.match_port(PORTS, "5B3D044237") is None  # 안 꽂힌 팔
    assert rb.match_port(PORTS, None) is None
    assert rb.match_port(PORTS, "") is None  # 시리얼 없는 포트(COM3)와 맞지 않음


def test_match_port_none_when_serial_seen_twice():
    twice = PORTS + [rb.PortInfo("COM9", "CH343", "5B3D041258")]
    assert rb.match_port(twice, "5B3D041258") is None  # 헷갈리면 사람이 고름


def test_pick_port_config_port_first():
    assert rb.pick_port(PORTS, port="COM7", serial="5B3D041258") == "COM7"
    # 적어 둔 포트가 지금 없으면 시리얼로
    assert rb.pick_port(PORTS, port="COM12", serial="5B3D041258") == "COM6"
    assert rb.pick_port(PORTS) is None


def test_find_ports_reads_serial(monkeypatch):
    from types import SimpleNamespace

    from serial.tools import list_ports

    fake = [
        SimpleNamespace(device="COM6", description="CH343", serial_number="5B3D041258 "),
        SimpleNamespace(device="COM3", description=None, serial_number=None),
    ]
    monkeypatch.setattr(list_ports, "comports", lambda: fake)
    assert rb.find_ports() == [
        rb.PortInfo("COM6", "CH343", "5B3D041258"),
        rb.PortInfo("COM3", "", ""),
    ]


def test_devices_yaml_serials_match_hardware_doc():
    """config 의 시리얼이 docs/plan/hardware.md 6-1 표와 같아야 함 (오타 방지)."""
    from app.ui import settings

    doc = (settings.ROOT / "docs" / "plan" / "hardware.md").read_text(encoding="utf-8")
    serials = [
        settings.robot_default(s).get("serial")
        for s in ("follower_a", "leader_a", "follower_b", "leader_b")
    ]
    assert len(set(serials)) == 4
    for s in serials:
        assert isinstance(s, str) and f"`{s}`" in doc


# ---- 원격조작 명령 (#110): 리더를 그대로 따라가게 ----
def test_teleop_follows_target_exactly_without_present_clip():
    """팔로워가 늦어도 목표를 '지금 위치 + 10°' 로 자르지 않는다 (느림 · 끊김 원인)."""
    arm = connected_arm()
    arm.teleop_reset()
    goals = []
    for k in range(1, 31):  # 리더가 매 박자 3° 씩 (초당 180°)
        assert arm.send_joints([3.0 * k, 0, 0, 0, 0, 0])
        goals.append(arm.bus.written[-1][1]["shoulder_pan"])
        arm.bus.pos["shoulder_pan"] = 0.0  # 팔로워가 전혀 못 따라간다고 해도
    assert goals == pytest.approx([3.0 * k for k in range(1, 31)])  # 목표는 리더 그대로


def test_teleop_step_is_limited_from_previous_goal():
    """리더 값이 튀거나 켤 때 자세가 많이 달라도 한 박자에 TELEOP_STEP_DEG 까지만 (안전)."""
    arm = connected_arm()
    arm.teleop_reset()
    arm.send_joints([90, 0, 0, 0, 0, 0])  # 지금 0° 에서 90° 로 갑자기
    first = arm.bus.written[-1][1]["shoulder_pan"]
    assert first == pytest.approx(rb.TELEOP_STEP_DEG)
    arm.send_joints([90, 0, 0, 0, 0, 0])
    assert arm.bus.written[-1][1]["shoulder_pan"] == pytest.approx(2 * rb.TELEOP_STEP_DEG)


def test_teleop_writes_goal_without_extra_read():
    """매 박자 목표만 쓴다 (위치를 또 읽지 않음 → 반응 빠름). 처음 한 박자만 두 번 읽음."""
    arm = connected_arm()
    reads = []
    orig = arm.bus.sync_read
    arm.bus.sync_read = lambda name, **kw: (reads.append(name), orig(name, **kw))[1]
    arm.teleop_reset()
    for k in range(10):
        arm.send_joints([k, 0, 0, 0, 0, 0])
    assert reads.count("Present_Position") <= 2
    assert not arm.dev.actions  # send_action(10° 현재 위치 자르기)을 안 씀


@pytest.mark.parametrize("joint", ["shoulder_lift", "wrist_roll"])
def test_teleop_does_not_start_from_a_misread_position(joint):
    """첫 박자에 위치가 엉뚱하게 읽히면 보내지 않고, 다음 박자에 바로 읽히면 이어 간다 (#253)."""
    arm = connected_arm()
    arm.teleop_reset()
    arm.bus.glitches = [{joint: -179.0}]
    n = len(arm.bus.written)
    assert arm.send_joints([5, 0, 0, 0, 0, 0]) is False
    assert len(arm.bus.written) == n and "못 믿을 위치" in arm.error
    assert arm.send_joints([5, 0, 0, 0, 0, 0]) is True
    assert abs(arm.bus.written[-1][1][joint]) <= rb.TELEOP_STEP_DEG


def test_teleop_blocked_when_stopped_or_leader():
    arm = connected_arm()
    arm.teleop_reset()
    arm.stop()
    assert arm.send_joints([5, 0, 0, 0, 0, 0]) is False
    leader = rb.SO101Arm("COM_L", role="leader")
    leader.dev, leader.status = FakeDev(), "연결됨"
    assert leader.send_joints([5, 0, 0, 0, 0, 0]) is False


# ---- 토크 주기 · 풀기 (#116) ----
def test_torque_runs_inside_bus_lock_and_remembers_state():
    arm = connected_arm()
    seen = []

    class SpyLock:
        held = False

        def __enter__(self):
            SpyLock.held = True

        def __exit__(self, *a):
            SpyLock.held = False

    arm.lock = SpyLock()
    on_, off_ = arm.bus.enable_torque, arm.bus.disable_torque
    arm.bus.enable_torque = lambda: (seen.append(("on", SpyLock.held)), on_())
    arm.bus.disable_torque = lambda: (seen.append(("off", SpyLock.held)), off_())
    assert arm.torque(False) is True and arm.torque_on is False
    assert arm.torque(True) is True and arm.torque_on is True
    assert seen == [("off", True), ("on", True)]  # 둘 다 잠금 안에서 (관절 읽기 일꾼과 안 겹침)


def test_torque_without_connection_is_false():
    arm = rb.SO101Arm("COM_NONE")
    assert arm.torque(True) is False


# ---- 실제 토크 상태 (12/02: 화면은 '꺼짐' 인데 팔이 안 풀림) ----
def test_torque_state_is_read_from_motors_not_remembered():
    arm = connected_arm()
    arm.torque_on = False  # 기억한 값이 틀려도
    assert arm.read_torque() is True and arm.torque_on is True  # 모터에서 읽은 값이 이김
    arm.bus.tq["gripper"] = 0
    assert arm.read_torque() is None and arm.torque_motors == [1, 1, 1, 1, 1, 0]  # 일부만


def test_unreadable_torque_is_unknown_not_the_remembered_value():
    """버스를 못 읽으면 None — 옛 값(True)을 지금 값으로 돌려주지 않는다 (R4 재검토 F1)."""
    arm = connected_arm()
    assert arm.read_torque() is True

    def broken(*a, **kw):
        raise OSError("버스 응답 없음")

    arm.bus.sync_read = broken
    assert arm.read_torque() is None and arm.torque_on is True  # 화면용 기억은 그대로


def test_torque_off_is_checked_by_reading_back():
    arm = connected_arm()
    assert arm.torque(False) is True and arm.bus.tq == {n: 0 for n in rb.JOINTS}
    arm.bus.disable_torque = lambda: None  # 쓰기가 안 먹힌 모터 버스
    arm.bus.enable_torque()
    assert arm.torque(False) is False and "토크 끄기" in arm.error and arm.torque_on is True


def test_estop_does_not_turn_torque_back_on_for_a_released_follower():
    arm = connected_arm()
    arm.torque(False)
    arm.stop()  # ■ 정지: 목표 위치를 쓰면 STS3215 는 토크가 다시 켜짐 → 풀린 팔에는 쓰지 않음
    assert arm.bus.tq == {n: 0 for n in rb.JOINTS} and arm.stopped
    arm.torque(True)
    arm.bus.tq["gripper"] = 0  # 그리퍼만 풀려 있으면
    arm.stop()
    goal = [v for k, v in arm.bus.written if k == "Goal_Position"][-1]
    assert "gripper" not in goal and "elbow_flex" in goal  # 켜진 모터만 그 자리 유지
    assert arm.bus.tq["gripper"] == 0


# ---- 연결 실패 때 포트 닫기 (12/02: 전원 꺼진 팔로워 → 실패 → 전원 켜도 '포트 사용 중') ----
def test_failed_connect_closes_the_port(monkeypatch):
    import lerobot.robots.so_follower as sf

    closed = []

    class FakePort:
        def closePort(self):  # noqa: N802 — LeRobot(scservo) 이름 그대로
            closed.append(True)

    class FakeFollower:
        def __init__(self, cfg):
            self.bus = type("B", (), {"port_handler": FakePort()})()

        def connect(self, calibrate=False):
            # 포트는 열렸는데 모터가 대답 안 함
            raise RuntimeError("Missing motor IDs: 1 2 3 4 5 6")

    monkeypatch.setattr(sf, "SOFollower", FakeFollower)
    arm = rb.SO101Arm("COM_TEST")
    assert arm.connect() == "연결 실패" and "Missing motor" in arm.error
    assert closed == [True] and arm.dev is None  # 포트를 놓아서 전원 켜고 다시 [연결] 가능


def test_failed_connect_releases_port_on_lerobot_070_without_torque_off(monkeypatch):
    """0.7.0(rustypot) 버스에는 port_handler 가 없다 → 공개 함수 disconnect 로 포트를 놓는다.

    예전 코드(port_handler.closePort)는 0.7.0 에서 조용히 실패해 포트를 계속 잡았다.
    공중의 팔이 떨어지지 않게 토크는 끄지 않는다 (disable_torque=False).
    """
    import lerobot.robots.so_follower as sf

    calls = []

    class Bus070:
        def disconnect(self, disable_torque=True):
            calls.append(disable_torque)

    class FakeFollower:
        def __init__(self, cfg):
            self.bus = Bus070()

        def connect(self, calibrate=False):
            raise RuntimeError("configure 중 쓰기 실패")  # 포트는 열린 채

    monkeypatch.setattr(sf, "SOFollower", FakeFollower)
    arm = rb.SO101Arm("COM_TEST")
    assert arm.connect() == "연결 실패"
    assert calls == [False] and arm.dev is None


# ---- 모터 상태 읽기 · 온도 튐 (12/03: 팔 1 집게 39 °C 인데 150 °C · 76 °C 로 읽힘) ----
def test_read_motors_retries_once_on_comm_error():
    arm = connected_arm()
    assert arm.read_motors() is not None
    assert arm.bus.retries == [rb.READ_RETRY] * 3 and rb.READ_RETRY >= 1


def test_read_motors_marks_impossible_temp_and_voltage_as_none():
    arm = connected_arm()
    arm.bus.grip_temps = [150]
    arm.bus.volt = 255  # 25.5 V
    m = arm.read_motors()
    assert m[5].temp_c is None and m[0].temp_c == 41.0  # 집게만 못 믿을 값
    assert all(x.voltage_v is None for x in m)
    assert m[0].load_pct == 30.0  # 다른 값은 그대로


def test_recheck_one_glitch_is_only_logged():
    arm = connected_arm()
    first = arm.read_motors()  # 처음 읽기 41 → 150 으로 튄 척
    arm.bus.grip_temps = [41, 41]
    first[5].temp_c = 150.0
    rc = arm.recheck_temp(first, 65, gap_s=0)
    assert rc.hot == [] and rc.glitch == ["gripper"] and rc.motors[5].temp_c == 41.0


def test_recheck_two_of_three_is_real():
    arm = connected_arm()
    arm.bus.grip_temps = [70, 41, 70]  # 처음 70 · 다시 41 · 다시 70
    first = arm.read_motors()
    rc = arm.recheck_temp(first, 65, gap_s=0)
    assert rc.hot == ["gripper"] and rc.glitch == []


def test_recheck_impossible_values_twice_is_real():
    arm = connected_arm()
    arm.bus.grip_temps = [150, 150, 41]
    rc = arm.recheck_temp(arm.read_motors(), 65, gap_s=0)
    assert rc.hot == ["gripper"]


def test_recheck_read_failure_is_none():
    arm = connected_arm()
    arm.bus.grip_temps = [150, ConnectionError("응답 없음")]
    assert arm.recheck_temp(arm.read_motors(), 65, gap_s=0) is None


# ---------- 움직임 기록 (12/11 팔 튐 조사) ----------
def _read_motion(tmp_path, log=None):
    import json

    if log is not None:
        log.flush()  # 기록 스레드를 기다리지 않고 바로 쓴다
    (f,) = list(tmp_path.glob("motion-*.jsonl"))
    return [json.loads(line) for line in f.read_text(encoding="utf-8").splitlines()]


def test_move_writes_start_steps_and_end_to_the_motion_log(tmp_path):
    from app.hw.motion_log import MotionLog

    arm = connected_arm()
    arm.motion_log = MotionLog(tmp_path)
    assert arm.move_joints([9, 0, 0, 0, 0, 0], speed_pct=30) == "SUCCESS"
    recs = _read_motion(tmp_path, arm.motion_log)
    evs = [r["ev"] for r in recs]
    assert evs[0] == "move" and evs[-1] == "end" and evs.count("step") == recs[0]["n"] > 0
    steps = [r for r in recs if r["ev"] == "step"]
    assert steps[-1]["cmd"][0] == 9.0 and steps[0]["gap_ms"] is None
    assert all("late_ms" in r and r["arm"] == arm.arm_id for r in steps)
    assert recs[-1]["result"] == "SUCCESS"


def test_teleop_and_stop_are_logged_and_no_log_means_no_file(tmp_path, monkeypatch):
    from app.hw import motion_log
    from app.hw.motion_log import MotionLog

    monkeypatch.setattr(motion_log, "FLUSH_S", 60.0)  # 기록 스레드가 이 시험 동안 쓰지 않게

    plain = connected_arm()
    assert plain.move_joints([3, 0, 0, 0, 0, 0]) == "SUCCESS"  # 기록기 없음 → 그대로 동작
    arm = connected_arm()
    arm.motion_log = MotionLog(tmp_path)
    assert arm.send_joints([1, 0, 0, 0, 0, 0])
    assert arm.stop()
    assert not list(tmp_path.glob("motion-*.jsonl"))  # 정지는 디스크를 기다리지 않는다 (R-F1)
    evs = [r["ev"] for r in _read_motion(tmp_path, arm.motion_log)]
    assert evs == ["teleop", "stop"]


def test_broken_motion_log_does_not_break_the_move(tmp_path):
    from app.hw.motion_log import MotionLog

    class Broken:
        def write(self, *a, **k):
            raise RuntimeError("디스크 없음")

    arm = connected_arm()
    arm.motion_log = Broken()
    assert arm.move_joints([3, 0, 0, 0, 0, 0]) == "SUCCESS"
    assert arm.stop()
    (tmp_path / "file.txt").write_text("x")
    arm.release_stop()
    arm.motion_log = MotionLog(tmp_path / "file.txt")  # 폴더 자리에 파일 → 쓰기 실패
    assert arm.move_joints([5, 0, 0, 0, 0, 0]) == "SUCCESS"


# ---- 12/15 빈 집게 이어 움직이기 (path_steps · move_path) ----
WAY = [[20.0, 0, 0, 0, 0, 0], [20.0, 20.0, 0, 0, 0, 0], [0.0, 20.0, 0, 0, 0, 0]]


def test_one_waypoint_path_is_the_same_as_steps_toward():
    steps, legs = rb.path_steps([0] * 6, [[27, 0, 0, 0, 0, 0]], 30)
    assert steps == rb.steps_toward([0] * 6, [27, 0, 0, 0, 0, 0], 30) and set(legs) == {0}


def test_path_does_not_stop_at_the_corners_and_keeps_the_step_limit():
    """목표마다 서지 않는다: 꺾는 점 근처 걸음도 출발 · 끝 걸음보다 크다. 한 걸음 상한은 그대로."""
    steps, legs = rb.path_steps([0] * 6, WAY, 15)
    pts = [[0.0] * 6, *steps]
    d = [
        max(abs(b - a) for a, b in zip(p, q, strict=True))
        for p, q in zip(pts, pts[1:], strict=False)
    ]
    assert steps[-1] == pytest.approx(WAY[-1]) and max(d) <= 15 / 100 * 9 + 1e-9
    assert legs == sorted(legs) and set(legs) == {0, 1, 2}
    corner = [d[i] for i in range(1, len(legs)) if legs[i] != legs[i - 1]]
    assert len(corner) == 2 and min(corner) > 3 * max(d[0], d[-1])  # 꺾는 점에서 속도가 살아 있다
    # 목표 사이 관절 직선 위만 지난다 (첫 구간은 관절 1 만, 둘째는 관절 2 만 바뀜)
    assert all(s[1] == 0.0 for s, k in zip(steps, legs, strict=True) if k == 0)
    assert all(s[0] == pytest.approx(20.0) for s, k in zip(steps, legs, strict=True) if k == 1)


def test_move_path_goes_through_all_targets():
    arm = connected_arm()
    seen = []
    res = arm.move_path(WAY, 15, leg_ok=lambda k, now: seen.append(k) or "")
    assert res == ("SUCCESS", 3) and seen == [1, 2]
    assert [arm.bus.pos[n] for n in rb.JOINTS] == pytest.approx(WAY[-1])


def test_move_path_holds_at_the_corner_when_the_next_leg_is_refused():
    """다음 구간 검사에 걸리면 지난 목표에서 멈추고 HELD — 그 너머로는 한 걸음도 안 보낸다."""
    arm = connected_arm()
    res = arm.move_path(WAY, 15, leg_ok=lambda k, now: "낮음" if k == 2 else "")
    assert res == ("HELD", 2) and "낮음" in arm.error
    goals = _goals(arm)
    assert [goals[-1][n] for n in rb.JOINTS] == pytest.approx(WAY[1])
    assert all(g["shoulder_pan"] >= 20.0 - 1e-9 for g in goals if g["shoulder_lift"] > 0)
    assert not arm.stopped  # 정지가 아니다 — 부르는 쪽이 한 걸음씩 다시 본다


def test_move_path_stops_like_move_joints():
    arm = connected_arm()
    asked = []
    res = arm.move_path(WAY, 15, should_stop=lambda: asked.append(1) or len(asked) > 3)
    assert res[0] == "ESTOP" and arm.stopped
    assert arm.move_path(WAY, 15) == ("ESTOP", 0)


# ---- 12/15 도착 확인 (ARRIVE_DEG) ----
# 12/15 12:16 Pico 정지 중 팔 1 '쥔 채 들기' 14.6° 가 전혀 안 움직였는데 SUCCESS 였다
# (걸음 사이 검사 FOLLOW_STOP_DEG 15° 에 안 걸림).


@pytest.mark.parametrize("how", ["joints", "path"])
def test_move_fails_when_the_arm_never_arrives(how):
    """쓰기가 막혀 (Pico 정지) 팔이 안 움직이면 FAILED. 그 자리 유지만 쓰고 정지 표시는 안 한다."""
    arm = connected_arm()
    arm.bus.pos["gripper"] = 20.0
    arm.bus.follow = False
    target = [12.0, 0, 0, 0, 0, 20.0]  # 12° — 걸음 사이 검사 (15°) 에는 안 걸린다
    if how == "joints":
        assert arm.move_joints(target, speed_pct=30) == "FAILED"
    else:
        assert arm.move_path([[6.0, 0, 0, 0, 0, 20.0], target], 15)[0] == "FAILED"
    assert "못 닿음" in arm.error and "shoulder_pan" in arm.error
    assert not arm.stopped  # 다음 명령을 막지 않는다
    hold = _goals(arm)[-1]
    assert hold["shoulder_pan"] == 0.0  # 지금 자리 유지 (남은 길을 나중에 가지 않게)
    assert "gripper" not in hold  # 쥔 조각을 놓치지 않게 집게는 건드리지 않는다


def test_move_waits_a_little_for_a_late_arrival():
    """마지막 목표를 보낸 뒤 조금 늦게 닿아도 (ARRIVE_WAIT_S 안) SUCCESS."""
    arm = connected_arm()
    arm.bus.follow = False
    orig, late = arm.bus.sync_read, []

    def read(name, **kw):
        goals = _goals(arm)
        last = goals[-1]["shoulder_pan"] if goals else None
        if name == "Present_Position" and last == pytest.approx(12.0):
            late.append(1)
            if len(late) >= 3:  # 끝 목표를 보낸 뒤 세 번째 읽기에서야 닿음
                arm.bus.pos["shoulder_pan"] = 12.0
        return orig(name, **kw)

    arm.bus.sync_read = read
    assert arm.move_joints([12.0, 0, 0, 0, 0, 0], speed_pct=30) == "SUCCESS"
    assert len(late) >= 3 and arm.error == ""


def test_move_succeeds_with_sag_inside_the_limit():
    """처짐처럼 목표에서 조금 (8° 안) 모자라게 서도 SUCCESS (실물 정상 최대 5.4°)."""
    arm = connected_arm()
    orig_write = arm.bus.sync_write

    def write(name, values):
        orig_write(name, values)
        if name == "Goal_Position" and "shoulder_lift" in values:
            arm.bus.pos["shoulder_lift"] = values["shoulder_lift"] + 5.4

    arm.bus.sync_write = write
    assert arm.move_joints([0, -20.0, 0, 0, 0, 0], speed_pct=30) == "SUCCESS"


def _after_last_goal(arm, target_pan, fn):
    """마지막 목표 (shoulder_pan == target_pan) 를 보낸 뒤 위치 읽기마다 fn(번째) 를 부른다.

    fn 이 dict 를 돌려주면 그 읽기 값에 덮어쓰고, 예외를 돌려주면 그 읽기에서 던진다.
    """
    orig, n = arm.bus.sync_read, []

    def read(name, **kw):
        goals = _goals(arm)
        last = goals[-1]["shoulder_pan"] if goals else None
        if name == "Present_Position" and last == pytest.approx(target_pan):
            n.append(1)
            got = fn(len(n))
            if isinstance(got, Exception):
                raise got
            out = orig(name, **kw)
            return {**out, **(got or {})}
        return orig(name, **kw)

    arm.bus.sync_read = read
    return n


def test_one_misread_inside_the_target_does_not_count_as_arrived():
    """안 움직인 팔이 한 번만 목표 안으로 읽혀도 SUCCESS 가 아니다 (Codex R1215-F6)."""
    arm = connected_arm()
    arm.bus.follow = False
    _after_last_goal(arm, 12.0, lambda k: {"shoulder_pan": 12.0} if k == 1 else None)
    assert arm.move_joints([12.0, 0, 0, 0, 0, 0], speed_pct=30) == "FAILED"
    assert "못 닿음" in arm.error


def test_a_read_error_while_waiting_still_holds_the_arm():
    """도착 확인 중 읽기 예외도 '못 닿음' 으로 보고 그 자리 유지를 쓴다 (Codex R1215-F5)."""
    arm = connected_arm()
    arm.bus.follow = False
    _after_last_goal(arm, 12.0, lambda k: OSError("응답 없음") if k == 1 else None)
    assert arm.move_joints([12.0, 0, 0, 0, 0, 0], speed_pct=30) == "FAILED"
    assert "못 닿음" in arm.error and _goals(arm)[-1]["shoulder_pan"] == 0.0


def test_a_read_error_once_then_arrival_is_success():
    arm = connected_arm()
    _after_last_goal(arm, 12.0, lambda k: OSError("응답 없음") if k == 1 else None)
    assert arm.move_joints([12.0, 0, 0, 0, 0, 0], speed_pct=30) == "SUCCESS"


def test_should_stop_is_still_checked_while_waiting_to_arrive():
    """마지막 목표 뒤 기다리는 사이 손 · 앱 끄기가 오면 ESTOP (Codex R1215-F4)."""
    arm = connected_arm()
    arm.bus.follow = False
    reads = _after_last_goal(arm, 12.0, lambda k: None)
    res = arm.move_joints([12.0, 0, 0, 0, 0, 0], speed_pct=30, should_stop=lambda: bool(reads))
    assert res == "ESTOP"
    assert arm.stopped


def test_gripper_misread_does_not_fail_the_arrival():
    """도착 확인은 집게를 보지 않는다 — 집게 값만 엉뚱해도 팔은 도착 (Codex R1215-F10)."""
    arm = connected_arm()
    arm.bus.pos["gripper"] = 20.0
    _after_last_goal(arm, 12.0, lambda k: {"gripper": -500.0})
    assert arm.move_joints([12.0, 0, 0, 0, 0, 20.0], speed_pct=30) == "SUCCESS"
