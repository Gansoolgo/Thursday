"""한방 v2 용 가짜 SO-101 팔 — 실제 `robot.SO101Arm` 과 같은 이름 · 같은 반환 모양.

장치 모음(hub)의 테스트와 `--mock` 실행이 쓴다. 직렬 포트 · LeRobot 을 건드리지 않는다.
(`app/hw/mock_robot.py` 는 다른 모양의 기존 mock 이라 건드리지 않는다.)

실제 팔과 같게 둔 것
- 연결: 팔로워는 토크 켬, 리더는 토크 끔.
- `close()` 는 토크 값을 바꾸지 않는다 (공중의 팔이 떨어지지 않게).
- `stop()` 은 연결이 없어도 오류 없이 끝난다.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from app.hw.robot import (
    JOINTS,
    TELEOP_STEP_DEG,
    MotorStatus,
    check_follower_gains,
    clamp,
    steps_toward,
)

# 가짜 팔의 시작 자세 (관절 범위 안, 그리퍼 0 %)
_HOME = [0.0] * len(JOINTS)
_DEFAULT_TEMP_C = 30.0
_DEFAULT_VOLT_V = 12.0


class MockSO101Arm:
    """SO-101 팔 하나의 가짜 (role = "follower" 팔로워 | "leader" 리더)."""

    def __init__(
        self,
        port: str,
        role: str = "follower",
        arm_id: str | None = None,
        pid: tuple[int, int, int] | None = None,
        *,
        fail_connect: str | None = None,
        temps_c: list[float | None] | None = None,
        step_s: float = 0.0,
        joints: list[float] | None = None,
        grip_hold_pct: float | None = None,
        release_on_open: bool = False,
    ):
        if role not in ("follower", "leader"):
            raise ValueError("role 은 follower 또는 leader")
        if joints is not None and len(joints) != len(JOINTS):
            raise ValueError(f"joints 는 관절 {len(JOINTS)}개 값이어야 합니다")
        if temps_c is not None and len(temps_c) != len(JOINTS):
            raise ValueError(f"temps_c 는 모터 {len(JOINTS)}개 값이어야 합니다")
        self.port, self.role, self.arm_id = port, role, arm_id or role
        self.pid = check_follower_gains(pid)  # 진짜 팔과 같은 검사 · 같은 자리 (12/16)
        self.fail_connect = fail_connect
        self.temps_c = list(temps_c) if temps_c is not None else [_DEFAULT_TEMP_C] * len(JOINTS)
        self.step_s = step_s  # move_joints 걸음 사이 쉬는 시간 (테스트는 작게)
        # 집게를 닫으면 이 값에서 멈춘다 (손가락 사이에 조각이 있는 것처럼). None = 끝까지 닫힘.
        # --mock 에서 집기 · 건네기 Skill 이 "쥐었다" 로 판정하게 할 때 쓴다 (motion.held).
        self.grip_hold_pct = grip_hold_pct
        # True: 쥔 (hold 에 막힌) 뒤 열면 조각이 빠져 빈 집게 (다음 닫기는 끝까지). 빈 집게를 닫았다
        # 다시 열면 다음 조각을 집으러 간 것으로 본다 — 놓은 뒤 빈 집게 닫기 (12/09) 를 --mock 에서
        self.release_on_open = release_on_open
        self._grip_state = "free"  # free · held · dropped · shut (mock_robot.MockJointArm 과 같음)
        self.status = "연결 안 됨"
        self.error = ""
        self.stopped = False
        self.torque_on: bool | None = None
        self.torque_motors: list[int] | None = None
        self.lock = threading.RLock()
        self.calls: list[tuple] = []  # 부른 함수 기록 (테스트용)
        self._joints = clamp(list(joints)) if joints is not None else list(_HOME)  # 시작 자세
        self._teleop_goal: list[float] | None = None  # 원격조작의 이전 목표 (실제 팔과 같다)
        self._fail_next: set[str] = set()

    # ---------- 테스트를 돕는 것 ----------
    def fail_next(self, action: str) -> None:
        """다음 한 번 `action` 함수가 실패한다 (torque 는 False, read_joints 는 None 등)."""
        self._fail_next.add(action)

    def _should_fail(self, action: str) -> bool:
        if action in self._fail_next:
            self._fail_next.discard(action)
            return True
        return False

    # ---------- 연결 ----------
    def connect(self) -> str:
        """연결하고 상태 문장을 돌려준다. `fail_connect` 가 있으면 그 문장이 상태가 된다."""
        self.calls.append(("connect",))
        if self.fail_connect is not None:
            self.status = self.fail_connect
            self.error = f"가짜 팔 연결 실패: {self.fail_connect}"
            return self.status
        self.status, self.error = "연결됨", ""
        self.torque_on = self.role == "follower"
        self.torque_motors = [int(self.torque_on)] * len(JOINTS)
        return self.status

    @property
    def ok(self) -> bool:
        return self.status == "연결됨"

    # ---------- 읽기 ----------
    def read_joints(self) -> list[float] | None:
        """관절 6개 (도, 그리퍼 %). 연결 안 됐거나 실패 예약이면 None."""
        if self._should_fail("read_joints") or not self.ok:
            return None
        with self.lock:
            return [round(v, 1) for v in self._joints]

    def read_motors(self) -> list[MotorStatus] | None:
        """모터 6개 부하 · 온도 · 전압. 연결 안 됐거나 실패 예약이면 None."""
        if self._should_fail("read_motors") or not self.ok:
            return None
        return [
            MotorStatus(i + 1, n, 0.0, self.temps_c[i], _DEFAULT_VOLT_V)
            for i, n in enumerate(JOINTS)
        ]

    def read_torque(self) -> bool | None:
        """지금 토크 값 (모두 켜짐 True · 모두 꺼짐 False · 일부/모름 None).

        torque_motors 도 채운다."""
        if self._should_fail("read_torque") or not self.ok:
            return None
        if self.torque_motors is None:
            return self.torque_on
        s = sum(self.torque_motors)
        self.torque_on = True if s == len(JOINTS) else False if s == 0 else None
        return self.torque_on

    def torque(self, on: bool) -> bool:
        """토크 켜기 · 끄기. 연결 안 됐거나 실패 예약이면 False."""
        self.calls.append(("torque", on))
        if not on:  # 토크를 끄면 손으로 집게를 움직일 수 있다 — 빈 집게 기록을 지운다
            self.grip_state = None
        if self._should_fail("torque") or not self.ok:
            return False
        with self.lock:
            self.torque_motors = [int(on)] * len(JOINTS)
            self.torque_on = on
        return True

    def free_gripper(self) -> bool:
        """집게 모터 토크만 끄기 (robot.SO101Arm 과 같은 모양)."""
        self.calls.append(("free_gripper",))
        if self._should_fail("free_gripper") or not self.ok or self.role != "follower":
            return False
        self.grip_state = None
        self.torque_motors = [*[int(bool(self.torque_on))] * (len(JOINTS) - 1), 0]
        return True

    def hold_gripper(self) -> float | None:
        """지금 집게 자리를 유지하며 토크 다시 켜기. 그 자리(%) 또는 None."""
        self.calls.append(("hold_gripper",))
        if self._should_fail("hold_gripper") or not self.ok or self.role != "follower":
            return None
        with self.lock:
            self.torque_motors = [1] * len(JOINTS)
            self.torque_on = True
            return round(float(self._joints[-1]), 1)

    # ---------- 움직이기 (팔로워만) ----------
    def move_joints(
        self,
        target: list[float],
        speed_pct: float = 20,
        should_stop: Callable[[], bool] | None = None,
    ) -> str:
        """목표 관절값으로 여러 걸음에 나눠 이동.

        결과: "SUCCESS" | "ESTOP" | "UNAVAILABLE" | "FAILED".
        """
        self.calls.append(("move_joints",))
        if self.role != "follower" or not self.ok:
            return "UNAVAILABLE"
        if self.stopped:
            return "ESTOP"
        if self._should_fail("move_joints"):
            return "FAILED"
        cur = self.read_joints()  # 실제 팔처럼 시작 자세를 읽지 못하면 움직이지 않는다
        if cur is None:
            return "FAILED"
        target = clamp(target)
        g, hold = len(JOINTS) - 1, self.grip_hold_pct
        if hold is not None and self.release_on_open:
            hold = self._grip_event(float(target[g]), float(hold))
        if hold is not None and target[g] < hold <= cur[g]:
            target[g] = hold  # 조각에 막혀 더 닫히지 않음
        for j in steps_toward(cur, target, speed_pct):
            if self.stopped or (should_stop and should_stop()):
                self.stop()
                return "ESTOP"
            with self.lock:
                if self.stopped:  # stop() 이 끝난 뒤에는 관절값이 바뀌지 않는다
                    return "ESTOP"
                self._joints = list(j)
            if self.step_s > 0:
                time.sleep(self.step_s)
        return "SUCCESS"

    def move_path(
        self,
        targets: list[list[float]],
        speed_pct: float = 20,
        should_stop: Callable[[], bool] | None = None,
        leg_ok: Callable[[int, list[float]], str] | None = None,
    ) -> tuple[str, int]:
        """목표 여러 개를 차례로 (SO101Arm.move_path 모양, 12/15). 가짜라 목표마다 move_joints.

        leg_ok(k, 지금 관절) 가 이유를 주면 목표 k − 1 에서 멈추고 ("HELD", k).
        """
        self.calls.append(("move_path",))
        for k, t in enumerate(targets):
            if k and leg_ok is not None:
                why = leg_ok(k, self.read_joints() or [])
                if why:
                    self.error = f"이어 가기 멈춤 (목표 {k}): {why}"
                    return "HELD", k
            res = self.move_joints(t, speed_pct, should_stop)
            if res != "SUCCESS":
                return res, k
        return "SUCCESS", len(targets)

    def _grip_event(self, g: float, p: float) -> float | None:
        """release_on_open: 집게 명령 g 로 상태를 바꾸고, 이번 명령에 막힐 조각 값 (없으면 None)."""
        st = self._grip_state
        if st == "free" and g < p:
            self._grip_state = "held"  # 조각 위로 닫음
        elif st == "held" and g > p + 3.0:
            self._grip_state = "dropped"  # 쥔 뒤 엶 — 조각이 빠짐
        elif st == "dropped" and g < p:
            self._grip_state = "shut"  # 놓은 뒤 빈 집게를 닫음
        elif st == "shut" and g > p + 3.0:
            self._grip_state = "free"  # 다음 조각을 집으러
        return None if self._grip_state in ("dropped", "shut") else p

    def teleop_reset(self) -> None:
        """원격조작을 새로 시작할 때 부른다 (가짜는 기록만 남긴다)."""
        self.calls.append(("teleop_reset",))
        self._teleop_goal = None

    def send_joints(self, target: list[float]) -> bool:
        """원격조작 한 박자: 팔로워 · 연결됨 · 정지 아닐 때만 관절값을 바꾸고 True."""
        self.calls.append(("send_joints",))
        # 사람이 집게를 움직일 수 있다 — 빈 집게 기록을 지운다 (motion.grip_state, 12/09)
        self.grip_state = None
        if self.role != "follower" or not self.ok or self.stopped:
            return False
        if self._should_fail("send_joints"):
            return False
        with self.lock:
            if self.stopped:
                return False
            base = self._teleop_goal if self._teleop_goal is not None else list(self._joints)
            # 실제 팔처럼 한 박자에 이전 목표에서 TELEOP_STEP_DEG 까지만 다가간다
            goal = [
                b + max(-TELEOP_STEP_DEG, min(TELEOP_STEP_DEG, w - b))
                for b, w in zip(base, clamp(target), strict=True)
            ]
            self._joints = goal
            self._teleop_goal = goal
        return True

    def stop(self) -> bool:
        """멈춤 표시. 연결이 없어도 오류 없이 끝난다.

        SO101Arm.stop 과 같이 팔로워에 목표를 쓰지 못하면(연결 없음 · 실패 예약) False.
        """
        self.calls.append(("stop",))
        with self.lock:  # 이동 중인 걸음이 끝난 뒤에야 멈춤 표시가 선다
            self.stopped = True
            self._teleop_goal = None
        if self.role != "follower":
            return True
        if self._should_fail("stop") or not self.ok:
            self.error = "정지 실패"
            return False
        return True

    def release_stop(self) -> None:
        self.calls.append(("release_stop",))
        self.stopped = False

    def close(self) -> None:
        """연결 끊기. 토크 값은 바꾸지 않는다 (실제 팔과 같다)."""
        self.calls.append(("close",))
        self.status = "연결 안 됨"
