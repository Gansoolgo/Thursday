"""가짜 로봇팔 — 로봇 없이 전체 흐름을 시험한다 (docs/interfaces.md 5장).

실제 장치에 연결하지 않고 아무것도 움직이지 않는다. 받은 명령은 `calls` 에 남는다.

    arms = make_mock_arms()
    arm = arms["follower_1"]
    arm.next_object = "block_blue_0"   # 다음에 집게를 닫으면 이 물건을 쥔 것으로 본다
    arm.move_to((180.0, 60.0, 20.0)) and arm.grip(True)
    arm.state().holding                # "block_blue_0"

시험용 장치(실제 팔의 규격이 아님): `calls` · `next_object` · `fail_next()` · `reset()` ·
`connected` · `calibrated`.
"""

from __future__ import annotations

from app.core.types import ARM_IDS, Point, RobotState

ACTIONS = ("move_to", "grip", "home")


class MockRobotArm:
    def __init__(self, *, connected: bool = True, calibrated: bool = True):
        self.connected = connected
        self.calibrated = calibrated
        self.pose_mm: Point | None = None  # None = 대기 자세
        self.yaw_deg = 0.0
        self.closed = False
        self.holding: str | None = None
        self.next_object: str | None = None
        self.stopped = False
        self.calls: list[tuple] = []
        self._fail: set[str] = set()

    # ---------- 시험용 ----------
    def fail_next(self, action: str) -> None:
        """다음 `action` 한 번을 실패(False)로 만든다."""
        if action not in ACTIONS:
            raise ValueError(f"action 은 {ACTIONS} 중 하나: {action!r}")
        self._fail.add(action)

    def reset(self) -> None:
        """정지를 푼다 (실제 팔에서는 사람이 '정지 풀기'를 누르는 것)."""
        self.stopped = False

    def _ready(self, action: str) -> bool:
        if self.stopped or not self.connected or not self.calibrated:
            return False
        if action in self._fail:
            self._fail.discard(action)
            return False
        return True

    # ---------- RobotArm 규격 ----------
    def move_to(self, pose_mm: Point, yaw_deg: float = 0.0, speed: float = 0.3) -> bool:
        self.calls.append(("move_to", tuple(pose_mm), yaw_deg, speed))
        if not 0.0 < speed <= 1.0 or not self._ready("move_to"):
            return False
        x, y, z = pose_mm
        self.pose_mm, self.yaw_deg = (float(x), float(y), float(z)), float(yaw_deg)
        return True

    def grip(self, close: bool) -> bool:
        self.calls.append(("grip", close))
        if not self._ready("grip"):
            return False
        self.closed = close
        if close:
            self.holding = self.holding or self.next_object
            self.next_object = None
        else:
            self.holding = None
        return True

    def home(self) -> bool:
        self.calls.append(("home",))
        if not self._ready("home"):
            return False
        self.pose_mm, self.yaw_deg = None, 0.0
        return True

    def stop(self) -> None:
        """어떤 상태에서도 동작한다. 쥔 물건은 놓지 않는다."""
        self.calls.append(("stop",))
        self.stopped = True

    def state(self) -> RobotState:
        if not self.connected:
            name = "DISCONNECTED"
        elif self.stopped:
            name = "ESTOP"
        else:
            name = "IDLE"  # mock 의 동작은 바로 끝나므로 "MOVING" 이 없다
        return RobotState(state=name, calibrated=self.calibrated, holding=self.holding)


def make_mock_arms() -> dict[str, MockRobotArm]:
    """팔 ID → 가짜 팔 (팔로워 2대)."""
    return {arm_id: MockRobotArm() for arm_id in ARM_IDS}


# ---------------- 관절 단위 가짜 팔 (app.hw.robot.SO101Arm 과 같은 모양) ----------------
GRIPPER = 5  # 관절 순서에서 집게 자리 (robot.JOINTS)


class MockJointArm:
    """IK Skill(app/skills/pick_place.py) 을 로봇 없이 시험하는 가짜 팔.

    SO101Arm 에서 Skill 이 쓰는 것만: read_joints · move_joints · read_motors · stop ·
    release_stop · error · stopped. 명령은 바로 목표에 도착한 것으로 본다.

    piece_grip: 조각을 쥐고 있을 때 집게가 더 닫히지 못하는 값 (%). None 이면 빈 집게
        (닫기값까지 닫힘 → Skill 은 "못 쥠" 으로 본다).
    sag: 관절마다 명령과 실제의 차이 (처짐). 예: 어깨 −2° = (0, -2, 0, 0, 0, 0).
        주면 실제 관절 = 명령 + sag 이고, read_joints 는 실제 관절을 준다.
        `sent` 에는 명령이 그대로 남는다.
    release_on_open: True 면 조각 위로 닫은 (쥔) 뒤 다시 열면 조각이 빠진다 (빈 집게). 빈 집게를
        닫았다가 다시 열면 다음 조각 (같은 piece_grip) 을 집으러 간 것으로 본다. 놓은 뒤 빈 집게를
        닫는 걸음 (motion "shut", 12/09) 을 시험할 때. 기본 False — 늘 쥔다 (예전 그대로).
    """

    def __init__(
        self,
        joints=None,
        piece_grip: float | None = 15.0,
        connected: bool = True,
        sag=None,
        release_on_open: bool = False,
    ):
        self.joints = list(joints or [0.0, 0.0, 0.0, 70.0, 0.0, 40.0])
        self.piece_grip = piece_grip
        self.release_on_open = release_on_open
        # release_on_open 상태: "free" (열림, 닫으면 조각을 쥠) · "held" (쥠) ·
        # "dropped" (놓음, 빈 집게) · "shut" (놓은 뒤 빈 집게를 닫음 — 다시 열면 다음 조각)
        self._piece = piece_grip
        held = piece_grip is not None and self.joints[GRIPPER] <= piece_grip
        self._grip_state = "held" if held else "free"
        self.connected = connected
        self.sag = None if sag is None else [float(v) for v in sag]
        self.stopped = False
        self.error = ""
        self.sent: list[list[float]] = []
        self.stops = 0

    def read_joints(self) -> list[float] | None:
        if not self.connected:
            return None
        j = list(self.joints)
        if self.piece_grip is not None and j[GRIPPER] < self.piece_grip:
            j[GRIPPER] = self.piece_grip
        return j

    def read_motors(self) -> list:
        """부하 · 온도 문제 없음. 조각을 쥐고 누르는 동안만 집게 부하 20% (실물 12/15 중간값)."""
        if not self.connected:
            return None
        if self.piece_grip is not None and self.joints[GRIPPER] < self.piece_grip:
            from app.hw.robot import MotorStatus

            return [MotorStatus(6, "gripper", 20.0, 30.0, 12.0)]
        return []

    def move_joints(self, target, speed_pct: float = 20, should_stop=None) -> str:
        if not self.connected:
            return "UNAVAILABLE"
        if self.stopped:
            return "ESTOP"
        if should_stop is not None and should_stop():
            self.stop()
            return "ESTOP"
        self.sent.append(list(target))
        if self.release_on_open and self._piece is not None:
            self._grip_event(float(target[GRIPPER]))
        if self.sag is None:
            self.joints = list(target)
        else:
            self.joints = [float(t) + s for t, s in zip(target, self.sag, strict=True)]
        return "SUCCESS"

    def _grip_event(self, g: float) -> None:
        """release_on_open: 집게 명령 g 로 조각을 쥠 · 놓음 · 다음 조각 (위 docstring)."""
        p, st = float(self._piece), self._grip_state
        if st == "free" and g < p:
            self._grip_state = "held"  # 조각 위로 닫았다
        elif st == "held" and g > p + 3.0:
            self.piece_grip, self._grip_state = None, "dropped"  # 쥔 뒤 열었다 — 빠졌다
        elif st == "dropped" and g < p:
            self._grip_state = "shut"  # 놓은 뒤 빈 집게를 닫았다
        elif st == "shut" and g > p + 3.0:
            self.piece_grip, self._grip_state = self._piece, "free"  # 다음 조각을 집으러

    def stop(self) -> None:
        self.stops += 1
        self.stopped = True

    def release_stop(self) -> None:
        self.stopped = False


def make_mock_joint_arms() -> dict[str, MockJointArm]:
    """팔 ID → 관절 단위 가짜 팔 (팔로워 2대)."""
    return {arm_id: MockJointArm(release_on_open=True) for arm_id in ARM_IDS}
