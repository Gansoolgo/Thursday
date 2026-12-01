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
