"""SO-101 로봇팔 실제 연결 (LeRobot 0.6.1) — Issue #67.

팔로워(작업 팔)와 리더(손으로 움직이는 팔)를 LeRobot 으로 연결해
관절값 · 모터 상태(부하 · 온도 · 전압)를 읽고, 사람이 누를 때만 저속으로 관절을 움직인다.

안전 약속 (AGENTS.md · so101-lab 수업 규칙)
- AI 는 이 코드를 실행하지 않는다. 실제 팔은 사람이 Thursday 한방에서 직접 누른다.
- 한 번에 움직이는 각도 상한(MAX_STEP_DEG)과 속도 상한(MAX_SPEED_PCT)은 코드에 고정.
- stop() 은 지금 자리를 유지(토크 유지)한다. 공중에서 토크를 끄면 팔이 떨어지므로
  연결을 끊어도 토크는 끄지 않는다 (disable_torque_on_disconnect=False).
  끌 때는 대기 자세로 간 뒤 torque(False).
- 캘리브레이션 파일이 없으면 입력을 기다리지 않고 "캘리브레이션 필요" 상태로 둔다
  → 사람이 터미널에서 lerobot-calibrate 를 실행.

쓰기 (사람이 실제 팔로 확인할 때, 읽기만):
    python -m app.hw.robot --port COM4 --role follower --id follower
"""

from __future__ import annotations

import argparse
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from app.hw import motion_log as mlog

log = logging.getLogger(__name__)

JOINTS = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper"]
JMIN = [-110.0, -100.0, -97.0, -95.0, -157.0, 0.0]  # 도 (그리퍼는 0~100 %) — so101.urdf 범위
JMAX = [110.0, 100.0, 97.0, 95.0, 163.0, 100.0]
MAX_STEP_DEG = 10.0  # 명령 한 번에 움직이는 최대 각도 (LeRobot max_relative_target)
# 팔로워 서보 위치 제어 게인으로 받는 범위 (SO101Arm pid). Feetech 공장값 P 32 · I 0 · D 32,
# LeRobot 은 떨림을 줄이려 P 16 으로 낮춰 쓴다. 이 밖은 시험하지 않은 값이라 받지 않는다.
PID_P_RANGE = (8, 48)
PID_I_MAX = 8
# 원격조작 한 박자(1/60초)에 목표가 바뀔 수 있는 최대 각도 — "이전 목표" 기준 (#110).
# 6° × 60 = 초당 360°: 사람이 리더를 움직이는 속도는 그대로 따라가고, 리더 값이 튀거나
# 켤 때 자세가 많이 달라도 팔로워가 한 번에 확 튀지 않음. (LeRobot 기본 원격조작은 상한 없음)
TELEOP_STEP_DEG = 6.0
MAX_SPEED_PCT = 30  # 사람이 고를 수 있는 속도 상한 (%)
TICK_S = 0.05  # 저속 이동 때 한 걸음 사이 시간
# 위치 읽기 검사 (12/11 팔 튐): 버스 응답이 섞이면 위치가 0(= 약 −180°)처럼 엉뚱하게 읽힌다.
# 그 값을 믿고 목표를 만들면 팔이 최고 속도로 끝까지 간다. 그래서
# - 관절 범위에서 READ_MARGIN_DEG 넘게 벗어난 값은 못 믿을 값으로 버린다.
#   보정 파일 6개의 실제 범위는 관절 범위보다 최대 11° 넓고, 0 으로 읽힌 값은 −154° 아래다.
#   손목 회전(wrist_roll)은 실제 범위가 ±180° 라 0 을 걸러 내지 못한다
#   → 아래 따라가기 검사가 잡는다.
# - 움직이는 중 지금 위치가 직전 목표에서 FOLLOW_STOP_DEG 넘게 떨어지면 멈춘다
#   (잘못 읽었거나 팔이 막혔다). 실제 팔로 잰 값이 아니다 — 거짓 정지가 나오면 다시 정한다.
# - 정지는 두 번 읽어 STOP_AGREE_DEG 안으로 맞는 모터에만 목표를 쓴다. 안 맞은 모터는
#   AGREE_RETRY 번까지 더 읽어 맞으면 세우고, 그래도 안 맞으면 "세우지 못함" 으로 알린다.
#   움직임의 시작 자리도 같은 방식으로 읽고, 안 맞으면 움직이지 않는다.
#   원격조작 첫 박자도 두 번 읽고, 하나라도 안 맞으면 그 박자는 보내지 않는다.
READ_MARGIN_DEG = 25.0
FOLLOW_STOP_DEG = 15.0
STOP_AGREE_DEG = 8.0  # 두 읽기 사이(약 16 ms) 최고 속도로 움직여도 5° 안
AGREE_RETRY = 3  # 두 읽기가 안 맞을 때 더 읽는 횟수
MIN_GAP = 0.8  # 늦은 걸음 뒤에도 다음 걸음과 사이를 TICK_S 의 이만큼은 둔다 (나머지는 읽는 시간)
# 도착 확인 (12/15): 마지막 걸음 뒤 ARRIVE_WAIT_S 안에 집게 뺀 관절이 모두 마지막 목표의
# ARRIVE_DEG 안에 와야 SUCCESS. 걸음 사이 검사(FOLLOW_STOP_DEG)만으로는 총 이동이 15° 안인
# 걸음은 팔이 전혀 안 움직여도 SUCCESS 였다 (12/15 12:16 Pico 정지 중 팔 1 들기 14.6°).
# 실물 정상 이동 776번 (12/14 · 12/15) 의 끝 오차는 최대 5.4° (99% 4.9°, 처짐) → 8°.
ARRIVE_DEG = 8.0
ARRIVE_WAIT_S = 0.5  # 서보가 마지막 목표를 따라잡는 시간
ARRIVE_GAP_S = 0.05  # 도착 확인 읽기 사이
# 모터 상태 읽기 (12/03): 팔 1 집게가 조각을 쥔 채 150 °C · 76 °C 로 읽혔고 같은 때 화면은 39 °C.
# 통신이 한 번 끊기면 다시 보내고(READ_RETRY), 말이 안 되는 값은 None(못 믿을 값)으로 둔다.
READ_RETRY = 1  # sync_read 통신 실패(응답 없음 · 체크섬) 때 한 번 더
TEMP_OK = (0.0, 100.0)  # 온도 °C — 이 밖은 잘못 읽힌 값 (실험실 온도 · STS3215 과열 보호 70 °C)
VOLT_OK = (3.0, 16.0)  # 전압 V — 이 밖은 잘못 읽힌 값 (5 V 리더 ~ 12 V 팔로워, 여유 둠)
RECHECK_READS = 2  # 온도 위험 · 못 믿을 값이 보이면 더 읽는 횟수 → 3번 중 2번이면 진짜
RECHECK_GAP_S = 0.05  # 다시 읽기 사이 시간


@dataclass
class MotorStatus:
    id: int
    name: str
    load_pct: float
    temp_c: float | None  # None = 범위 밖이라 못 믿을 값
    voltage_v: float | None  # None = 범위 밖이라 못 믿을 값


def plausible(v: float, ok: tuple[float, float]) -> float | None:
    """범위 안이면 그대로, 밖이면 None (잘못 읽힌 값을 진짜처럼 넘기지 않게)."""
    return v if ok[0] <= v <= ok[1] else None


def temp_suspect(m: MotorStatus, stop_temp_c: float) -> bool:
    """온도가 정지 기준 이상이거나 못 믿을 값 → 다시 읽어 확인할 대상."""
    return m.temp_c is None or m.temp_c >= stop_temp_c


@dataclass
class TempRecheck:
    """온도 다시 읽기 결과. motors = 마지막으로 읽은 값 (화면에 보일 값)."""

    motors: list[MotorStatus]
    reads: list[list[MotorStatus]] = field(default_factory=list)  # 처음 + 다시 읽은 값 모두
    hot: list[str] = field(default_factory=list)  # 3번 중 2번 이상 의심 → 정지
    glitch: list[str] = field(default_factory=list)  # 한 번만 튐 → 기록만


def clamp(j: list[float]) -> list[float]:
    """관절 범위로 자른다."""
    return [max(lo, min(hi, float(v))) for v, lo, hi in zip(j, JMIN, JMAX, strict=True)]


def position_ok(name: str, v) -> bool:
    """읽은 위치가 믿을 만한가: 숫자이고 관절 범위 ± READ_MARGIN_DEG 안 (NaN 은 False)."""
    i = JOINTS.index(name)
    try:
        f = float(v)
    except (TypeError, ValueError):
        return False
    return JMIN[i] - READ_MARGIN_DEG <= f <= JMAX[i] + READ_MARGIN_DEG


def bad_positions(pos: dict) -> list[str]:
    """못 믿을 위치인 관절 설명 ("이름 값"). 다 괜찮으면 []."""
    return [f"{n} {pos.get(n)}" for n in JOINTS if not position_ok(n, pos.get(n))]


def agreed_position(name: str, a, b) -> bool:
    """연달아 읽은 두 위치가 둘 다 믿을 만하고 STOP_AGREE_DEG 안으로 맞는가."""
    ok = position_ok(name, a) and position_ok(name, b)
    return ok and abs(float(a) - float(b)) <= STOP_AGREE_DEG


def decode_load(raw: int) -> float:
    """STS3215 Present_Load → 부하 크기(%). 0~1000 = 0~100 %, 방향은 버린다.

    값이 두 모양으로 온다: 10번 비트 = 방향(1024 + 크기), 또는 LeRobot 이 부호를 풀어 준 음수.
    음수를 그대로 & 0x3FF 하면 -28 → 996 = 99.6 % 가 되어 멀쩡한 팔을 '위험'으로 세운다
    (12/02 실측: 움직이는 동안 원래 값 -36 · -68, 실제 부하 3~7 %).
    """
    v = int(raw)
    mag = -v if v < 0 else (v & 0x3FF)
    return round(min(mag, 1000) / 10.0, 1)


def steps_toward(cur: list[float], target: list[float], speed_pct: float) -> list[list[float]]:
    """지금 → 목표를 작은 걸음으로 나눈다. 속도 % 가 클수록 한 걸음이 큼 (상한 고정)."""
    speed = max(1.0, min(float(MAX_SPEED_PCT), float(speed_pct)))
    step = speed / 100.0 * 9.0  # 30% → 걸음당 최대 2.7도 (TICK 0.05 s → 최고 약 54 도/초)
    # S 곡선 (#96): s(x) = 3x² - 2x³ — 천천히 출발 · 가운데 빠르게 · 천천히 정지.
    # 가장 큰 걸음은 평균의 1.5배라서 걸음 수를 1.5배로 → 한 걸음 상한(step)은 그대로 지킴.
    n = max(1, int(1.5 * max(abs(t - c) for c, t in zip(cur, target, strict=True)) / step + 0.999))

    def s(x: float) -> float:
        return x * x * (3.0 - 2.0 * x)

    return [
        [c + (t - c) * s(i / n) for c, t in zip(cur, target, strict=True)] for i in range(1, n + 1)
    ]


def path_steps(
    cur: list[float], waypoints: list[list[float]], speed_pct: float
) -> tuple[list[list[float]], list[int]]:
    """지금 → 목표들을 차례로 지나는 걸음 (12/15, 빈 집게 이어 움직이기).

    목표 사이 관절 직선을 그대로 지나되, 속도 곡선 (S 곡선) 은 전체에 하나만 — 처음에만 천천히
    출발하고 끝에서만 천천히 선다 (목표마다 서지 않음). 길이는 걸음마다 가장 많이 도는 관절로 잰다
    (steps_toward 와 같은 기준) → 한 걸음 상한 (속도 % × 0.09°) 은 그대로 지킨다.
    → (걸음들, 걸음마다 향하는 목표 번호). 목표가 하나면 steps_toward 와 같다.
    """
    if len(waypoints) == 1:
        steps = steps_toward(cur, list(waypoints[0]), speed_pct)
        return steps, [0] * len(steps)
    speed = max(1.0, min(float(MAX_SPEED_PCT), float(speed_pct)))
    step = speed / 100.0 * 9.0
    pts = [list(cur), *[list(w) for w in waypoints]]
    seg = [
        max(abs(b - a) for a, b in zip(p, q, strict=True))
        for p, q in zip(pts, pts[1:], strict=False)
    ]
    total = sum(seg)
    if total <= 0.0:
        return [list(pts[-1])], [len(waypoints) - 1]
    n = max(1, int(1.5 * total / step + 0.999))

    def s(x: float) -> float:
        return x * x * (3.0 - 2.0 * x)

    out, legs, k, start = [], [], 0, 0.0  # k: 지금 지나는 구간, start: 그 구간이 시작하는 길이
    for i in range(1, n + 1):
        d = total * s(i / n)
        while k < len(seg) - 1 and (i == n or d > start + seg[k]):  # 마지막은 끝 목표에
            start += seg[k]
            k += 1
        f = 1.0 if i == n else (0.0 if seg[k] <= 0.0 else min(1.0, (d - start) / seg[k]))
        a, b = pts[k], pts[k + 1]
        out.append([x + (y - x) * f for x, y in zip(a, b, strict=True)])
        legs.append(k)
    return out, legs


@dataclass(frozen=True)
class PortInfo:
    """직렬 포트 하나. serial = USB 보드 시리얼 번호 (없으면 "")."""

    device: str  # Windows: COM6 · Pi: /dev/ttyACM0
    description: str
    serial: str = ""


def find_ports() -> list[PortInfo]:
    """연결된 직렬(COM) 포트. 팔 4대는 설명이 모두 같아(CH343) 시리얼 번호로 구분한다 (#99)."""
    try:
        from serial.tools import list_ports
    except ImportError:
        return []
    return [
        PortInfo(p.device, p.description or "", (p.serial_number or "").strip())
        for p in list_ports.comports()
    ]


def _same(a: str, b: str) -> bool:
    return a.strip().upper() == b.strip().upper()


def match_port(ports: list[PortInfo], serial: str | None) -> str | None:
    """시리얼 번호가 같은 포트. 없거나 두 개 이상이면 None (→ 사람이 직접 고름)."""
    if not serial or not str(serial).strip():
        return None
    hits = [p.device for p in ports if p.serial and _same(p.serial, str(serial))]
    return hits[0] if len(hits) == 1 else None


def pick_port(
    ports: list[PortInfo], port: str | None = None, serial: str | None = None
) -> str | None:
    """0-7 포트 칸의 기본값: config 에 적은 port(지금 보일 때) → 시리얼 번호 → None."""
    if port and any(p.device == str(port) for p in ports):
        return str(port)
    return match_port(ports, serial)


def _release_port(dev) -> None:
    """연결 실패 뒤 포트를 놓는다. 토크는 건드리지 않는다 (공중의 팔이 떨어지지 않게).

    - bus.disconnect(disable_torque=False): 0.6.1 · 0.7.0 공통 공개 함수. 포트가 열려 있으면 닫음
      (0.7.0 은 모터 확인 실패 때 스스로 닫고, 그 뒤 설정 쓰기 실패 때는 열린 채로 남음)
    - 안 되면 bus.port_handler.closePort(): 0.6.1(scservo) 의 포트 객체. 0.7.0(rustypot) 에는 없음
    """
    bus = getattr(dev, "bus", None)
    if bus is None:
        return
    try:
        bus.disconnect(disable_torque=False)
        return
    except Exception:
        pass
    try:
        bus.port_handler.closePort()
    except Exception:
        pass


def check_follower_gains(pid) -> tuple[int, int, int] | None:
    """서보 게인 (P, I, D) 검사. None 은 그대로 (LeRobot 기본).

    정수 셋만 받고, 범위 밖이거나 정수가 아니면 ValueError.

    적은 값을 int() 로 자르지 않는다: [32, 0.5, 32] 의 I 가 0 이 되거나 [48.9, -0.5, 32] 가
    (48, 0, 32) 로 통과해 다른 게인이 조용히 서보에 쓰이는 것을 막는다 (Codex 리뷰 12/16).
    진짜 팔 (SO101Arm) 과 가짜 팔 (MockSO101Arm) 이 같은 규칙을 쓴다.
    """
    if pid is None:
        return None
    ok = (
        isinstance(pid, (tuple, list))
        and len(pid) == 3
        and all(isinstance(v, int) and not isinstance(v, bool) for v in pid)
    )
    if ok:
        p, i, d = pid
        ok = PID_P_RANGE[0] <= p <= PID_P_RANGE[1] and 0 <= i <= PID_I_MAX and 0 <= d <= 255
    if not ok:
        raise ValueError(
            f"pid 범위 밖 또는 정수가 아님: {pid} "
            f"(정수 3개 P {PID_P_RANGE}, I 0~{PID_I_MAX}, D 0~255)"
        )
    return (p, i, d)


def configure_follower(dev, pid: tuple[int, int, int]) -> None:
    """LeRobot SOFollower.configure 와 같은 일을 하되, 위치 제어 게인 pid 는 관절 5개에만 쓴다.

    집게는 LeRobot 기본 게인 (dev.config) 그대로 둔다 (12/15):
    - 쥐는 동안 집게는 일부러 목표에 못 닿은 채 누른다. I 항이 그 오차를 쌓으면 힘이 계속
      세져 모터가 뜨거워질 수 있다.
    - 잡힘 판정 (집게 부하 ≥ 5%, wrist_grasp held_by="grip") · 쥐는 힘 보정이 기본 게인에서 쟀다.
    LeRobot 0.6.1 so_follower.configure 를 따라 썼다 — 판을 올리면 같은지 다시 본다.
    """
    from lerobot.motors.feetech import OperatingMode

    c = dev.config
    default = (c.position_p_coefficient, c.position_i_coefficient, c.position_d_coefficient)
    bus = dev.bus
    with bus.torque_disabled():
        bus.configure_motors()
        for motor in bus.motors:
            p, i, d = default if motor == "gripper" else pid
            bus.write("Operating_Mode", motor, OperatingMode.POSITION.value)
            bus.write("P_Coefficient", motor, p)
            bus.write("I_Coefficient", motor, i)
            bus.write("D_Coefficient", motor, d)
            if motor == "gripper":
                bus.write("Max_Torque_Limit", motor, 500)  # LeRobot 과 같음: 과열 막기
                bus.write("Protection_Current", motor, 250)
                bus.write("Overload_Torque", motor, 25)


class SO101Arm:
    """SO-101 팔 하나 (role = "follower" 팔로워 | "leader" 리더)."""

    def __init__(
        self,
        port: str,
        role: str = "follower",
        arm_id: str | None = None,
        pid: tuple[int, int, int] | None = None,
    ):
        """pid: 팔로워 서보 위치 제어 (P, I, D). None = LeRobot 기본 (16, 0, 32).

        12/15 측정: P 16 · I 0 이면 1~2° 안쪽 명령을 무시하고 중력 처짐 3.5° 를 못 메운다
        (spikes/joint_step_test.py). 연결할 때마다 LeRobot 이 다시 쓰는 값이다.
        """
        if role not in ("follower", "leader"):
            raise ValueError("role 은 follower 또는 leader")
        self.pid = check_follower_gains(pid)
        self.port, self.role, self.arm_id = port, role, arm_id or role
        self.dev = None
        self.status = "연결 안 됨"
        self.error = ""
        self.stopped = False
        self._teleop_goal: list[float] | None = None  # 원격조작에서 마지막으로 보낸 목표
        self.torque_on: bool | None = None  # 모터에서 읽은 토크 상태 (#116 · 12/02). 일부/모름 None
        self.torque_motors: list[int] | None = None  # 모터 6개 토크 값 (1 켜짐 · 0 꺼짐)
        self.lock = threading.RLock()  # 화면 갱신 · 이동 스레드가 같은 버스를 동시에 쓰지 않게
        # 움직임 기록기 (app/hw/motion_log.MotionLog). 허브가 붙인다. None 이면 기록 안 함
        self.motion_log = None

    # ---------- 연결 ----------
    def connect(self) -> str:
        """연결하고 상태 문장을 돌려준다: "연결됨" | "캘리브레이션 필요" | "연결 실패: …"."""
        try:
            if self.role == "follower":
                from lerobot.robots.so_follower import SOFollower, SOFollowerRobotConfig

                cfg = SOFollowerRobotConfig(
                    port=self.port,
                    id=self.arm_id,
                    use_degrees=True,
                    max_relative_target=MAX_STEP_DEG,
                    disable_torque_on_disconnect=False,
                )
                self.dev = SOFollower(cfg)
                if self.pid is not None:
                    # LeRobot configure 는 같은 게인을 집게에도 쓴다 → 관절만 바꾸는 것으로
                    # 갈아 끼움
                    pid = self.pid
                    self.dev.configure = lambda dev=self.dev: configure_follower(dev, pid)
            else:
                from lerobot.teleoperators.so_leader import SOLeader, SOLeaderTeleopConfig

                self.dev = SOLeader(
                    SOLeaderTeleopConfig(port=self.port, id=self.arm_id, use_degrees=True)
                )
            self.dev.connect(calibrate=False)  # 입력을 기다리지 않게
        except ImportError:
            self.status, self.error = (
                "연결 실패",
                'lerobot 이 없습니다: pip install "lerobot[feetech]==0.6.1"',
            )
            self.dev = None
            return self.status
        except Exception as e:  # 포트 없음 · 다른 프로그램이 사용 중 · 모터 응답 없음
            self.status, self.error = "연결 실패", f"{type(e).__name__}: {e}"
            # LeRobot 은 포트를 연 뒤 모터 확인에 실패하면 포트를 안 닫음 → 한방이 계속 잡고 있어
            # 전원을 켜고 다시 [연결] 해도 '포트 사용 중' 이 됐음 (12/02). 여기서 놓아 준다
            _release_port(self.dev)
            self.dev = None
            return self.status
        if not self.dev.is_calibrated:
            self.status = "캘리브레이션 필요"
            k = "robot" if self.role == "follower" else "teleop"
            self.error = (
                f"터미널에서: lerobot-calibrate --{k}.type=so101_{self.role} "
                f"--{k}.port={self.port} --{k}.id={self.arm_id}"
            )
        else:
            self.status, self.error = "연결됨", ""
            # LeRobot connect: 팔로워는 토크 켬, 리더는 토크 끔 (손으로 움직이게)
            self.torque_on = self.role == "follower"
        return self.status

    @property
    def ok(self) -> bool:
        return self.dev is not None and self.status == "연결됨"

    @property
    def bus(self):
        return self.dev.bus

    # ---------- 읽기 ----------
    def read_joints(self) -> list[float] | None:
        """관절 6개 (도, 그리퍼 %). 못 읽거나 못 믿을 값(범위 밖)이면 None."""
        if not self.ok:
            return None
        try:
            with self.lock:
                pos = self.bus.sync_read("Present_Position")
        except Exception as e:
            self.error = f"관절 읽기 실패: {e}"
            return None
        bad = bad_positions(pos)
        if bad:
            self.error = f"관절 읽기 실패: 못 믿을 값 {', '.join(bad)}"
            log.warning("%s 위치 읽기 버림 (범위 밖): %s", self.arm_id, bad)
            return None
        if self.error.startswith("관절 읽기 실패"):
            self.error = ""  # 한 번 실패한 문구가 화면에 계속 남지 않게 (다시 읽히면 지움)
        return [round(float(pos[n]), 1) for n in JOINTS]

    def read_motors(self) -> list[MotorStatus] | None:
        """모터 6개 부하 · 온도 · 전압. 통신 실패면 None.

        - 통신이 한 번 끊기면 다시 보낸다 (num_retry). 재시도는 응답 없음 · 체크섬 오류에만 걸린다
        - 범위 밖 온도 · 전압은 그 값만 None (다시 읽어 멈출지는 부르는 쪽이 recheck_temp 로 정함).
          여기서 몰래 다시 읽지 않는 까닭: 원격조작(60번/초)과 같은 버스 잠금을 쓰므로 잠금을 짧게
        - 네 레지스터(부하 60 · 전압 62 · 온도 63)를 한 번에 읽는 블록 읽기는 0.7.0 의 rustypot
          내부(bus._bus)에만 있고 0.6.1(requirements) 에는 없어서 쓰지 않는다
        """
        if self.dev is None:
            return None
        try:
            with self.lock:
                rd = self.bus.sync_read
                load = rd("Present_Load", normalize=False, num_retry=READ_RETRY)
                temp = rd("Present_Temperature", normalize=False, num_retry=READ_RETRY)
                volt = rd("Present_Voltage", normalize=False, num_retry=READ_RETRY)
            return [
                MotorStatus(
                    i + 1,
                    n,
                    decode_load(load[n]),
                    plausible(float(temp[n]), TEMP_OK),
                    plausible(float(volt[n]) / 10.0, VOLT_OK),
                )
                for i, n in enumerate(JOINTS)
            ]
        except Exception as e:
            self.error = f"모터 상태 읽기 실패: {e}"
            return None

    def recheck_temp(
        self,
        first: list[MotorStatus],
        stop_temp_c: float,
        more: int = RECHECK_READS,
        gap_s: float = RECHECK_GAP_S,
        stop_load_pct: float | None = None,
    ) -> TempRecheck | None:
        """온도 위험 · 못 믿을 값이 보였을 때 `more` 번 더 읽어 진짜인지 본다.

        모터마다 (처음 + 다시 읽은) 값 중 절반 넘게 의심이면 hot(정지), 한 번뿐이면 glitch(기록만).
        다시 읽기가 실패하면 None → 부르는 쪽이 안전하게 멈춘다.
        다시 읽은 값에 부하가 stop_load_pct 이상이면 더 읽지 않고 바로 돌려준다 (부하 위험은 바로).
        """
        reads = [first]
        for _ in range(more):
            time.sleep(gap_s)
            ms = self.read_motors()
            if ms is None:
                return None
            reads.append(ms)
            if stop_load_pct is not None and any(m.load_pct >= stop_load_pct for m in ms):
                break
        need = (more + 1) // 2 + 1  # 3번 중 2번 (부하로 일찍 끝나도 기준은 같게)
        res = TempRecheck(motors=reads[-1], reads=reads)
        for n in JOINTS:
            vals = [m.temp_c for ms in reads for m in ms if m.name == n]
            bad = sum(1 for ms in reads for m in ms if m.name == n and temp_suspect(m, stop_temp_c))
            if bad >= need:
                res.hot.append(n)
            elif bad:
                res.glitch.append(n)
                log.warning("%s %s 온도 값이 한 번 튐 %s → 무시", self.arm_id, n, vals)
        return res

    # ---------- 움직이기 (팔로워만, 사람이 누를 때만) ----------
    def move_joints(
        self,
        target: list[float],
        speed_pct: float = 20,
        should_stop: Callable[[], bool] | None = None,
    ) -> str:
        """목표 관절값으로 저속 이동. 결과: "SUCCESS" | "ESTOP" | "UNAVAILABLE" | "FAILED".

        12/11 팔 튐 뒤 바꾼 점
        - 목표는 **직전에 보낸 목표**에서 한 걸음씩만 옮긴다. LeRobot send_action 은 쓰지 않는다:
          그 10° 자르기는 몰래 읽은 지금 위치 기준이라,
          위치가 엉뚱하게 읽히면 그쪽으로 팔을 끌고 간다.
        - 걸음마다 지금 위치를 읽어 검사한다. 범위 밖이거나 직전 목표에서 FOLLOW_STOP_DEG 넘게
          떨어졌으면 명령을 보내지 않고 "FAILED" (모터 목표는 직전 목표 그대로 → 그 자리).
          집게는 쥐면 목표와 위치가 크게 벌어지므로 검사하지 않고,
          예전처럼 지금 위치 ±MAX_STEP_DEG 로 자른다. 다만 자른 값이 직전 목표와 이번 걸음 사이를
          벗어나지 않게 한다 — 한 번 크게 읽히면 쥔 집게가 열리지 않게.
        - 늦게 깨어나도(CPU 밀림) 밀린 걸음을 몰아 보내지 않고 박자를 다시 잡는다.
        - 시작 자리는 두 번 읽어 맞을 때만 쓴다. 정지는 위치를 읽은 **뒤, 목표를 쓰기 바로 전에**
          다시 본다 — 읽는 사이 걸린 정지 뒤에 목표가 나가지 않게.
        - 마지막 걸음 뒤 도착을 확인한다 (12/15). ARRIVE_WAIT_S 안에 집게 뺀 관절이 모두 마지막
          목표의 ARRIVE_DEG 안에 오지 않으면 그 자리 유지 목표를 쓰고 (정지 표시는 하지 않음)
          "FAILED". Pico 정지(쓰기만 막힘) · 토크 꺼짐 · 걸림에서 SUCCESS 로 넘어가지 않게.
        """
        if self.role != "follower" or not self.ok:
            return "UNAVAILABLE"
        if self.stopped:
            return "ESTOP"
        cur = self._read_start()
        if cur is None:
            return "FAILED"
        try:
            end = clamp(target)
            steps = steps_toward(cur, end, speed_pct)
        except Exception as e:
            self.error = f"이동 실패: {e}"
            return "FAILED"
        return self._drive(cur, [end], steps, [0] * len(steps), speed_pct, should_stop, None)[0]

    def move_path(
        self,
        targets: list[list[float]],
        speed_pct: float = 20,
        should_stop: Callable[[], bool] | None = None,
        leg_ok: Callable[[int, list[float]], str] | None = None,
    ) -> tuple[str, int]:
        """목표 여러 개를 서지 않고 차례로 지난다 (12/15, 빈 집게 이어 움직이기, path_steps).

        걸음마다 하는 검사 (위치 · 정지 · should_stop) 는 move_joints 와 같다.
        leg_ok(k, 지금 위치): 다음 목표 k 쪽 구간으로 넘어가기 바로 전에 부른다 (k ≥ 1). 이유를
            돌려주면 목표 k − 1 에서 멈추고 (그 목표를 보내고 더 안 감) "HELD" — 부르는 쪽이 거기서
            예전처럼 한 걸음씩 다시 본다. 이유는 self.error 에.
        → (결과, 다 보낸 목표 수). 결과: "SUCCESS" | "HELD" | "ESTOP" | "UNAVAILABLE" | "FAILED".
        """
        if self.role != "follower" or not self.ok:
            return "UNAVAILABLE", 0
        if self.stopped:
            return "ESTOP", 0
        if not targets:
            return "SUCCESS", 0
        cur = self._read_start()
        if cur is None:
            return "FAILED", 0
        try:
            ends = [clamp(t) for t in targets]
            steps, legs = path_steps(cur, ends, speed_pct)
        except Exception as e:
            self.error = f"이동 실패: {e}"
            return "FAILED", 0
        return self._drive(cur, ends, steps, legs, speed_pct, should_stop, leg_ok)

    def _drive(
        self,
        cur: list[float],
        ends: list[list[float]],
        steps: list[list[float]],
        legs: list[int],
        speed_pct: float,
        should_stop: Callable[[], bool] | None,
        leg_ok: Callable[[int, list[float]], str] | None,
    ) -> tuple[str, int]:
        """걸음들을 박자에 맞춰 보낸다 (move_joints · move_path 공통). → (결과, 다 보낸 목표 수)."""
        t0 = time.perf_counter()
        result, done = "FAILED", 0
        sent = list(cur)  # 직전 목표 (처음은 지금 위치)
        g = JOINTS.index("gripper")
        try:
            via = {"via": ends[:-1]} if len(ends) > 1 else {}
            mlog.log(
                self,
                "move",
                **{"from": cur, "to": ends[-1], "speed": speed_pct},
                n=len(steps),
                **via,
            )
            nxt = time.perf_counter()
            last = None
            leg = 0  # 지금 향하는 목표 번호
            for i, j in enumerate(steps):
                pos = bad = None
                if not self.stopped:
                    with self.lock:
                        pos = self.bus.sync_read("Present_Position")
                    bad = self._follow_problem(pos, sent)
                # should_stop 은 걸음마다 한 번, 잠금 밖에서 부른다
                if self.stopped or (not bad and should_stop and should_stop()):
                    self.stop()
                    result = "ESTOP"
                    return result, done
                if bad:
                    self.error = f"이동 멈춤: {bad}"
                    log.warning("%s 이동 멈춤: %s", self.arm_id, bad)
                    return result, done
                held = ""
                while leg < legs[i]:  # 이번 걸음에서 다음 목표 쪽 구간으로 넘어간다
                    held = leg_ok(leg + 1, [float(pos[n]) for n in JOINTS]) if leg_ok else ""
                    if held:
                        break
                    leg += 1
                    done = leg
                want = list(ends[leg]) if held else list(j)  # 걸리면 지난 목표에서 멈춘다
                goal = list(want)
                p = float(pos["gripper"])
                cut = max(p - MAX_STEP_DEG, min(p + MAX_STEP_DEG, goal[g]))
                goal[g] = max(min(sent[g], want[g]), min(max(sent[g], want[g]), cut))
                with self.lock:
                    if self.stopped:  # 그 사이 걸린 정지 — stop() 이 세웠거나 곧 세운다
                        result = "ESTOP"
                        return result, done
                    now = time.perf_counter()  # 버스에 실제로 보내는 때 (Codex R-F9)
                    self.bus.sync_write("Goal_Position", dict(zip(JOINTS, goal, strict=True)))
                sent = goal
                # late_ms: 예정보다 늦게 보낸 정도 · gap_ms: 앞 걸음과 사이 (몰아친 걸음 보기)
                mlog.log(
                    self,
                    "step",
                    i=i,
                    cmd=goal,
                    late_ms=(now - nxt) * 1000,
                    gap_ms=None if last is None else (now - last) * 1000,
                )
                last = now
                if held:
                    self.error = f"이어 가기 멈춤 (목표 {leg + 1}): {held}"
                    result, done = "HELD", leg + 1
                    return result, done
                # 걸음 간격 고정: 명령 보내는 데 걸린 시간만큼 덜 쉰다 (#96 — 들쭉날쭉 방지).
                # 늦게 보냈으면 따라잡지 않는다 (12/11 — 몰아 보내면 빨라짐): 실제로 보낸 때에서
                # MIN_GAP 박자는 띄우고, 한 박자 넘게 늦었으면 지금부터 다시 센다
                nxt = max(nxt + TICK_S, now + MIN_GAP * TICK_S)
                t = time.perf_counter()
                if nxt < t:
                    nxt = t + TICK_S
                time.sleep(max(0.0, nxt - t))
            # 도착 확인 (12/15, 작업지시서 세션이 넣은 것 — move_joints 를 _drive 로 옮기며 여기로)
            far = self._arrive_problem(sent, should_stop)
            if self.stopped:  # 기다리는 사이 걸린 정지 — stop() 이 세웠다
                result = "ESTOP"
                return result, done
            if far:
                held = self._hold_here()
                self.error = (
                    f"이동 멈춤: 목표에 {ARRIVE_DEG:.0f}° 안으로 못 닿음 {far} "
                    "— Pico 정지 · 토크 꺼짐 · 걸림일 수 있어요"
                    + ("" if held else " (그 자리 유지 목표를 다 쓰지 못함)")
                )
                log.warning("%s %s", self.arm_id, self.error)
                return result, done
            result, done = "SUCCESS", len(ends)
            return result, done
        except Exception as e:
            self.error = f"이동 실패: {e}"
            return "FAILED", done
        finally:
            mlog.log(self, "end", result=result, ms=(time.perf_counter() - t0) * 1000)

    def _read_start(self) -> list[float] | None:
        """움직임의 시작 자리: 연달아 읽은 두 값이 모두 맞을 때만. 안 맞으면 None (+ error)."""
        prev, off = None, []
        for _ in range(2 + AGREE_RETRY):
            cur = self.read_joints()
            if cur is not None and prev is not None:
                off = [
                    f"{n} {a} · {b}"
                    for n, a, b in zip(JOINTS, prev, cur, strict=True)
                    if not agreed_position(n, a, b)
                ]
                if not off:
                    return cur
            prev = cur
        if off and prev is not None:
            self.error = f"이동 시작 못 함: 두 번 읽은 위치가 다름 {', '.join(off)}"
            log.warning("%s %s", self.arm_id, self.error)
        return None

    @staticmethod
    def _follow_problem(pos: dict, sent: list[float]) -> str:
        """걸음마다 읽은 위치 검사. 문제 설명, 없으면 ""."""
        bad = bad_positions(pos)
        if bad:
            return f"못 믿을 위치 {', '.join(bad)}"
        far = [
            f"{n} 위치 {float(pos[n]):.1f} · 목표 {s:.1f}"
            for n, s in zip(JOINTS, sent, strict=True)
            if n != "gripper" and abs(float(pos[n]) - s) > FOLLOW_STOP_DEG
        ]
        return f"목표와 {FOLLOW_STOP_DEG:.0f}° 넘게 벌어짐 {', '.join(far)}" if far else ""

    def _arrive_problem(
        self, goal: list[float], should_stop: Callable[[], bool] | None = None
    ) -> str:
        """마지막 걸음 뒤 도착 확인. 문제 설명, 없으면 "".

        ARRIVE_WAIT_S 동안 ARRIVE_GAP_S 마다 읽어, 집게 뺀 관절이 **연달아 두 번** goal 의
        ARRIVE_DEG 안이고 두 읽기가 서로 맞으면 (agreed_position) "". 한 번 엉뚱하게 읽힌 값으로
        도착을 정하지 않는다 (Codex R1215-F6). 못 믿을 값 · 읽기 예외는 도착 못 한 번으로 치고
        다시 읽는다 (F5 — 예외로 빠지면 그 자리 유지를 못 한다). 집게 값은 보지 않는다 (F10).
        기다리는 사이 should_stop (손 · 앱 끄기) 이 참이면 stop() 하고 "" — 부르는 쪽이
        self.stopped 를 보고 ESTOP 으로 끝낸다 (F4). ■ 정지 (self.stopped) 도 "".
        """
        arm_joints = [n for n in JOINTS if n != "gripper"]
        t_end = time.perf_counter() + ARRIVE_WAIT_S
        why, prev = "", None  # prev: 바로 앞 읽기가 목표 안이었으면 그 값
        while not self.stopped:
            if should_stop is not None and should_stop():
                self.stop()
                return ""
            try:
                with self.lock:
                    pos = self.bus.sync_read("Present_Position")
            except Exception as e:
                pos, why = None, f"위치 읽기 실패: {e}"
            if pos is not None:
                bad = [f"{n} {pos.get(n)}" for n in arm_joints if not position_ok(n, pos.get(n))]
                if bad:
                    pos, why = None, f"못 믿을 위치 {', '.join(bad)}"
            if pos is not None:
                off = [
                    f"{n} 위치 {float(pos[n]):.1f} · 목표 {g:.1f}"
                    for n, g in zip(JOINTS, goal, strict=True)
                    if n != "gripper" and abs(float(pos[n]) - g) > ARRIVE_DEG
                ]
                if off:
                    pos, why = None, ", ".join(off)
                elif prev is not None and all(
                    agreed_position(n, prev[n], pos[n]) for n in arm_joints
                ):
                    return ""
                else:
                    why = "목표 안으로 한 번만 읽힘 (다시 읽어 확인 중)"
            prev = pos
            if time.perf_counter() >= t_end:
                return why
            time.sleep(ARRIVE_GAP_S)
        return ""

    def _hold_here(self) -> bool:
        """정지 표시 없이 그 자리 유지 (도착 못 함 뒤).

        집게는 건드리지 않는다 (쥔 조각을 놓치지 않게).

        stop() 과 같은 규칙: 토크가 켜진 모터에만, 두 번 읽어 맞는 값으로만 쓴다.
        다 쓰지 못했으면 False (+ 기록).
        """
        try:
            with self.lock:
                hold, skip = self._hold_joints([n for n in JOINTS if n != "gripper"])
        except Exception as e:
            mlog.log(self, "hold", hold=None, error=f"그 자리 유지 실패: {e}")
            return False
        mlog.log(self, "hold", hold={n: round(float(v), 1) for n, v in hold.items()}, skip=skip)
        return not skip

    def _hold_joints(self, joints: list[str]) -> tuple[dict, list[str]]:
        """잠금을 쥔 채로 부른다. joints 중 토크가 켜진 모터의 목표를 지금 위치로 쓴다.

        위치를 두 번 읽어, 둘 다 범위 안이고 STOP_AGREE_DEG 안으로 맞는 모터에만 쓴다.
        안 맞은 모터는 AGREE_RETRY 번까지 더 읽어 맞으면 그때 쓴다. → (쓴 값, 못 쓴 모터 설명).
        """
        tq = self.bus.sync_read("Torque_Enable", normalize=False)
        pos = self.bus.sync_read("Present_Position")
        again = self.bus.sync_read("Present_Position")
        hold, left = {}, [n for n in joints if tq.get(n)]
        for k in range(1 + AGREE_RETRY):
            if k:  # 믿을 수 있는 모터를 먼저 세운 뒤 나머지만 다시 읽는다
                pos, again = again, self.bus.sync_read("Present_Position")
            now = {n: again.get(n) for n in left if agreed_position(n, pos.get(n), again.get(n))}
            if now:
                self.bus.sync_write("Goal_Position", now)
            hold.update(now)
            left = [n for n in left if n not in now]
            if not left:
                break
        return hold, [f"{n} {pos.get(n)} · {again.get(n)}" for n in left]

    def teleop_reset(self) -> None:
        """원격조작을 새로 시작할 때: 다음 명령은 팔로워의 지금 위치에서부터 다가간다."""
        self._teleop_goal = None

    def send_joints(self, target: list[float]) -> bool:
        """원격조작 한 박자: 리더 관절값을 팔로워 목표로 바로 쓴다 (#110).

        - LeRobot send_action 의 "지금 위치 + 10°" 자르기를 쓰지 않음 → 팔로워가 조금 늦어도
          목표가 잘리지 않아 리더를 그대로 따라감 (느림 · 끊김 원인이었음).
          위치를 또 읽지 않아 반응도 빠름 (처음 한 박자만 두 번 읽어 확인한다)
        - 대신 **이전 목표** 기준으로 한 박자 TELEOP_STEP_DEG 까지만
          (값이 튀거나 켤 때 자세 차이가 커도 안전)
        - 팔로워 · 연결됨 · 정지 아닐 때만, 관절 범위 자르기
        """
        # 사람이 집게를 움직일 수 있다 — 빈 집게 기록을 지운다 (motion.grip_state, 12/09)
        self.grip_state = None
        if self.role != "follower" or not self.ok or self.stopped:
            return False
        try:
            want = clamp(target)
            with self.lock:
                base = self._teleop_goal
                if base is None:  # 처음: 지금 위치에서 출발
                    pos = self.bus.sync_read("Present_Position")
                    again = self.bus.sync_read("Present_Position")
                    bad = [n for n in JOINTS if not agreed_position(n, pos.get(n), again.get(n))]
                    if bad:  # 엉뚱한 자리에서 출발하면 팔이 그쪽으로 튄다 (#253)
                        self.error = f"원격조작 명령 실패: 못 믿을 위치 {', '.join(bad)}"
                        return False  # 다음 박자에 다시 읽는다
                    base = [float(again[n]) for n in JOINTS]
                goal = [
                    b + max(-TELEOP_STEP_DEG, min(TELEOP_STEP_DEG, w - b))
                    for b, w in zip(base, want, strict=True)
                ]
                if self.stopped:  # 읽는 사이 걸린 정지 뒤에 목표가 나가지 않게
                    return False
                self.bus.sync_write("Goal_Position", dict(zip(JOINTS, goal, strict=True)))
                self._teleop_goal = goal
            mlog.log(self, "teleop", cmd=goal)
            return True
        except Exception as e:
            self.error = f"원격조작 명령 실패: {e}"
            self._teleop_goal = None
            return False

    def stop(self) -> bool:
        """그 자리 유지 (목표 = 지금 위치). 연결이 없거나 끊겨도 에러 없이 끝난다.

        STS3215 는 토크를 꺼도 목표 위치를 받으면 그 모터 토크가 저절로 다시 켜진다 (12/02 실측).
        그래서 **토크가 켜진 모터에만** 목표를 쓴다
        — 사람이 풀어 둔 팔로워가 ■ 정지로 다시 굳지 않게.

        팔로워에 목표를 쓰지 못했으면(연결 없음 · 버스 오류) False 를 돌려주고
        error 에 이유를 남긴다.
        한방 v2 의 ■ 정지가 이 값으로 "멀티탭을 꺼 주세요" 경고를 띄운다. 리더는 늘 True.

        위치를 두 번 읽어, 둘 다 범위 안이고 STOP_AGREE_DEG 안으로 맞는 모터에만 쓴다 (12/11).
        한 번 엉뚱하게 읽힌 값(0 = 약 −180°)을 목표로 쓰면 정지가 팔을 뒤집는다.
        안 맞은 모터는 AGREE_RETRY 번까지 더 읽어 맞으면 그때 세운다. 그래도 안 맞으면 그 모터의
        목표는 건드리지 않고 (직전 목표로 간다) **False** — 세웠다고 확인하지 못했으므로.
        """
        self.stopped = True
        self._teleop_goal = None
        if self.role != "follower":
            return True
        if self.dev is None:
            self.error = "정지 실패: 연결 안 됨"
            return False
        try:
            with self.lock:
                hold, skip = self._hold_joints(JOINTS)
        except Exception as e:
            self.error = f"정지 실패: {e}"
            mlog.log(self, "stop", hold=None, error=self.error)
            return False
        mlog.log(self, "stop", hold={n: round(float(v), 1) for n, v in hold.items()}, skip=skip)
        if skip:
            self.error = f"정지 실패: 위치를 못 믿어 세우지 못한 모터 {', '.join(skip)}"
            log.warning("%s %s", self.arm_id, self.error)
        return not skip

    def release_stop(self) -> None:
        self.stopped = False

    def read_torque(self) -> bool | None:
        """모터에서 실제 토크 상태를 읽는다 (기억한 값이 아니라).

        모두 켜짐 True · 모두 꺼짐 False · 일부/못 읽음 None.

        torque_motors 에 모터 6개 값(1 · 0)을 남긴다. 관절 읽기 일꾼이 1초마다 부른다.
        못 읽으면 기억한 값(torque_on, 화면용)은 그대로 두고 None 을 돌려준다 — 부르는 쪽이
        옛 값을 지금 값으로 믿지 않게 (쉬는 자세 접기 토크 확인, Codex R4 재검토 F1)."""
        if self.dev is None:
            return None
        try:
            with self.lock:
                tq = self.bus.sync_read("Torque_Enable", normalize=False)
        except Exception:
            return None
        self.torque_motors = [int(tq[n]) for n in JOINTS]
        s = sum(self.torque_motors)
        self.torque_on = True if s == len(JOINTS) else False if s == 0 else None
        return self.torque_on

    def torque(self, on: bool) -> bool:
        """토크 켜기 · 끄기 (#116). 버스 잠금 안에서 — 관절 읽기 일꾼 · 원격조작과 동시에 쓰지 않게.

        쓴 뒤 모터에서 **다시 읽어** 정말 바뀌었는지 확인한다
        (화면이 '꺼짐' 인데 안 풀리는 일 막기).
        팔로워 토크를 끄면 팔이 떨어진다 → 화면은 '손으로 받치고 있음' 확인 뒤에만 부른다.
        """
        if self.dev is None:
            return False
        if not on:  # 토크를 끄면 손으로 집게를 움직일 수 있다 — 빈 집게 기록을 지운다
            self.grip_state = None
        word = "켜기" if on else "끄기"
        try:
            with self.lock:
                (self.bus.enable_torque if on else self.bus.disable_torque)()
        except Exception as e:
            self.error = f"토크 {word} 실패: {e}"
            self.read_torque()
            return False
        if self.read_torque() is not on:
            self.error = f"토크 {word} 확인 실패: 모터 값 {getattr(self, 'torque_motors', '?')}"
            return False
        if self.error.startswith("토크"):
            self.error = ""
        return True

    def free_gripper(self) -> bool:
        """집게 모터 토크만 끈다 (사람이 손으로 벌림을 맞출 때). 다른 관절은 계속 버틴다.

        끝나면 hold_gripper() 로 다시 켠다. 모터에서 다시 읽어 꺼졌는지 확인한다.
        """
        if self.dev is None or self.role != "follower":
            return False
        self.grip_state = None  # 손으로 움직인다 — 빈 집게 기록을 지운다
        try:
            with self.lock:
                self.bus.disable_torque("gripper")
                tq = self.bus.sync_read("Torque_Enable", normalize=False)
        except Exception as e:
            self.error = f"집게 토크 끄기 실패: {e}"
            return False
        return int(tq["gripper"]) == 0

    def hold_gripper(self) -> float | None:
        """지금 집게 자리를 목표로 쓰고 집게 토크를 다시 켠다. 그 자리(%)를, 못 하면 None.

        목표를 먼저 쓴다 — 안 쓰면 손으로 옮기기 전 목표로 튄다.
        두 번 읽어 안 맞으면 아무것도 쓰지 않는다.
        """
        if self.dev is None or self.role != "follower":
            return None
        try:
            with self.lock:
                a = self.bus.sync_read("Present_Position")
                b = self.bus.sync_read("Present_Position")
                if not agreed_position("gripper", a.get("gripper"), b.get("gripper")):
                    self.error = (
                        f"집게 위치를 못 믿음: {a.get('gripper')} · {b.get('gripper')} "
                        "(토크를 켜지 않음)"
                    )
                    return None
                self.bus.sync_write("Goal_Position", {"gripper": b["gripper"]})
                self.bus.enable_torque("gripper")
        except Exception as e:
            self.error = f"집게 토크 켜기 실패: {e}"
            return None
        return round(float(b["gripper"]), 1)

    def close(self) -> None:
        """연결 끊기 (토크는 유지 — 끄려면 먼저 대기 자세 후 torque(False))."""
        if self.dev is not None:
            try:
                self.dev.disconnect()
            except Exception:
                pass
        self.dev, self.status = None, "연결 안 됨"


def main() -> None:
    ap = argparse.ArgumentParser(description="SO-101 팔 읽기만 (사람이 확인용으로 실행)")
    ap.add_argument("--port")
    ap.add_argument("--role", default="follower", choices=["follower", "leader"])
    ap.add_argument("--id", default=None)
    a = ap.parse_args()
    if not a.port:
        ports = find_ports()
        print("연결된 포트:" if ports else "연결된 포트: 없음")
        for p in ports:
            print(f"  {p.device} · {p.description} · 시리얼 {p.serial or '없음'}")
        return
    arm = SO101Arm(a.port, a.role, a.id)
    print(arm.connect(), arm.error)
    try:
        for _ in range(10):
            print(
                arm.read_joints(),
                [(m.id, m.load_pct, m.temp_c, m.voltage_v) for m in arm.read_motors() or []],
            )
            time.sleep(0.3)
    finally:
        arm.close()


if __name__ == "__main__":
    main()
