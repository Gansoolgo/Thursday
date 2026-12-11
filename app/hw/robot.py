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
# 원격조작 한 박자(1/60초)에 목표가 바뀔 수 있는 최대 각도 — "이전 목표" 기준 (#110).
# 6° × 60 = 초당 360°: 사람이 리더를 움직이는 속도는 그대로 따라가고, 리더 값이 튀거나
# 켤 때 자세가 많이 달라도 팔로워가 한 번에 확 튀지 않음. (LeRobot 기본 원격조작은 상한 없음)
TELEOP_STEP_DEG = 6.0
MAX_SPEED_PCT = 30  # 사람이 고를 수 있는 속도 상한 (%)
TICK_S = 0.05  # 저속 이동 때 한 걸음 사이 시간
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


class SO101Arm:
    """SO-101 팔 하나 (role = "follower" 팔로워 | "leader" 리더)."""

    def __init__(self, port: str, role: str = "follower", arm_id: str | None = None):
        if role not in ("follower", "leader"):
            raise ValueError("role 은 follower 또는 leader")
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
        """관절 6개 (도, 그리퍼 %). 못 읽으면 None."""
        if not self.ok:
            return None
        try:
            with self.lock:
                pos = self.bus.sync_read("Present_Position")
            if self.error.startswith("관절 읽기 실패"):
                self.error = ""  # 한 번 실패한 문구가 화면에 계속 남지 않게 (다시 읽히면 지움)
            return [round(float(pos[n]), 1) for n in JOINTS]
        except Exception as e:
            self.error = f"관절 읽기 실패: {e}"
            return None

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
        """목표 관절값으로 저속 이동. 결과: "SUCCESS" | "ESTOP" | "UNAVAILABLE" | "FAILED"."""
        if self.role != "follower" or not self.ok:
            return "UNAVAILABLE"
        if self.stopped:
            return "ESTOP"
        cur = self.read_joints()
        if cur is None:
            return "FAILED"
        t0 = time.perf_counter()
        result = "FAILED"
        try:
            goal = clamp(target)
            steps = steps_toward(cur, goal, speed_pct)
            mlog.log(self, "move", **{"from": cur, "to": goal, "speed": speed_pct}, n=len(steps))
            nxt = time.perf_counter()
            last = None
            for i, j in enumerate(steps):
                if self.stopped or (should_stop and should_stop()):
                    self.stop()
                    result = "ESTOP"
                    return result
                with self.lock:
                    now = (
                        time.perf_counter()
                    )  # 잠금을 얻은 뒤 = 버스에 실제로 보내는 때 (Codex R-F9)
                    self.dev.send_action({f"{n}.pos": v for n, v in zip(JOINTS, j, strict=True)})
                # late_ms: 예정보다 늦게 보낸 정도 · gap_ms: 앞 걸음과 사이 (몰아친 걸음 보기)
                mlog.log(
                    self,
                    "step",
                    i=i,
                    cmd=j,
                    late_ms=(now - nxt) * 1000,
                    gap_ms=None if last is None else (now - last) * 1000,
                )
                last = now
                # 걸음 간격 고정: 명령 보내는 데 걸린 시간만큼 덜 쉰다 (#96 — 들쭉날쭉 방지)
                nxt += TICK_S
                time.sleep(max(0.0, nxt - time.perf_counter()))
            result = "SUCCESS"
            return result
        except Exception as e:
            self.error = f"이동 실패: {e}"
            return "FAILED"
        finally:
            mlog.log(self, "end", result=result, ms=(time.perf_counter() - t0) * 1000)

    def teleop_reset(self) -> None:
        """원격조작을 새로 시작할 때: 다음 명령은 팔로워의 지금 위치에서부터 다가간다."""
        self._teleop_goal = None

    def send_joints(self, target: list[float]) -> bool:
        """원격조작 한 박자: 리더 관절값을 팔로워 목표로 바로 쓴다 (#110).

        - LeRobot send_action 의 "지금 위치 + 10°" 자르기를 쓰지 않음 → 팔로워가 조금 늦어도
          목표가 잘리지 않아 리더를 그대로 따라감 (느림 · 끊김 원인이었음).
          위치를 또 읽지 않아 반응도 빠름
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
                    base = [float(pos[n]) for n in JOINTS]
                goal = [
                    b + max(-TELEOP_STEP_DEG, min(TELEOP_STEP_DEG, w - b))
                    for b, w in zip(base, want, strict=True)
                ]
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
                tq = self.bus.sync_read("Torque_Enable", normalize=False)
                pos = self.bus.sync_read("Present_Position")
                hold = {n: v for n, v in pos.items() if tq.get(n)}
                if hold:
                    self.bus.sync_write("Goal_Position", hold)
        except Exception as e:
            self.error = f"정지 실패: {e}"
            mlog.log(self, "stop", hold=None, error=self.error)
            return False
        mlog.log(self, "stop", hold={n: round(float(v), 1) for n, v in hold.items()})
        return True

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
