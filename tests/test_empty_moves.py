"""빈 집게 이어 움직이기 (12/15): motion.execute 가 빈 집게 이동 걸음을 묶어 move_path 로 보낸다.

실제 로봇은 움직이지 않는다 (가짜 팔).
"""

from app.hw.mock_robot import MockJointArm
from app.skills import motion

OPEN, CLOSE = 40.0, 5.0


class PathArm(MockJointArm):
    """move_path 가 있는 가짜 팔: 받은 묶음 · 속도를 적고, leg_ok 로 걸린 구간에서 멈춘다."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.paths: list[tuple[list, float]] = []
        self.singles: list[tuple[list, float]] = []

    def move_joints(self, target, speed_pct: float = 20, should_stop=None) -> str:
        self.singles.append((list(target), speed_pct))
        return super().move_joints(target, speed_pct, should_stop)

    def move_path(self, targets, speed_pct=20, should_stop=None, leg_ok=None):
        self.paths.append(([list(t) for t in targets], speed_pct))
        for k, t in enumerate(targets):
            if k and leg_ok is not None:
                why = leg_ok(k, list(self.joints))
                if why:
                    self.error = why
                    return "HELD", k
            self.joints = list(t)
        return "SUCCESS", len(targets)


def q(j1: float, g: float = CLOSE) -> tuple:
    return (j1, 0.0, 0.0, 70.0, 0.0, g)


def plan3() -> motion.Plan:
    return motion.Plan(
        [
            motion.Step("높이 들기", q(10.0)),
            motion.Step("받침 쪽으로", q(20.0)),
            motion.Step("접힌 자세로", q(30.0)),
        ]
    )


def empty_arm() -> PathArm:
    arm = PathArm([*q(0.0)], piece_grip=None)
    motion.note_grip(arm, motion.GRIP_EMPTY)  # 앞에서 다 닫혀 빈 집게로 확인됨
    return arm


def test_empty_moves_go_as_one_path_at_the_empty_speed():
    arm = empty_arm()
    r = motion.execute(arm, plan3(), motion.SPEED_PCT, CLOSE, OPEN, settle_s=0.0)
    assert r.status == "DONE"
    assert arm.paths == [([list(q(10.0)), list(q(20.0)), list(q(30.0))], motion.EMPTY_SPEED_PCT)]
    assert arm.singles == []


def test_unknown_gripper_keeps_the_old_slow_steps():
    """빈 집게인지 모르면 (켤 때 · 놓은 직후 연 집게) 예전처럼 10% 로 한 걸음씩 선다."""
    arm = PathArm([*q(0.0)], piece_grip=None)
    r = motion.execute(arm, plan3(), motion.SPEED_PCT, CLOSE, OPEN, settle_s=0.0)
    assert r.status == "DONE" and arm.paths == []
    assert [s for _, s in arm.singles] == [motion.SPEED_PCT] * 3


def test_vertical_spot_steps_are_not_joined():
    """집기 · 놓기 자리 수직 걸음은 잇지 않는다 (모서리를 둥글게 돌면 옆에서 쓸고 들어간다)."""
    arm = empty_arm()
    plan = motion.Plan(
        [
            motion.Step("높이 지나기", q(10.0)),
            motion.Step("A 위", q(20.0, OPEN)),
            motion.Step("A 로 내려감", q(25.0, OPEN), spot_xy=(100.0, 300.0)),
        ]
    )
    r = motion.execute(arm, plan, motion.SPEED_PCT, CLOSE, OPEN, settle_s=0.0)
    assert r.status == "DONE"
    assert arm.paths == [([list(q(10.0)), list(q(20.0, OPEN))], motion.EMPTY_SPEED_PCT)]
    # 혼자, 조각 위 수직 걸음은 저속 (12/17 사용자 결정 — 조각을 치지 않게)
    assert arm.singles == [(list(q(25.0, OPEN)), motion.SPEED_PCT)]


def test_a_leg_refused_on_the_way_is_checked_again_step_by_step():
    """이어 가다 다음 구간 길 검사에 걸리면 거기서 멈추고, 그 걸음부터 예전처럼 다시 본다."""
    arm = empty_arm()
    seen = []

    def guard(cur, target, *a, **kw):
        seen.append((round(cur[0]), round(target[0])))
        # 움직이는 중 (이어 가기) 에 처음 보면 거절, 멈춘 뒤 다시 보면 통과
        return "낮음" if (round(target[0]) == 30 and seen.count((20, 30)) == 2) else ""

    r = motion.execute(arm, plan3(), motion.SPEED_PCT, CLOSE, OPEN, settle_s=0.0, guard=guard)
    assert r.status == "DONE", r.message
    assert len(arm.paths) == 1 and arm.singles == [(list(q(30.0)), motion.EMPTY_SPEED_PCT)]
    assert "앞에서 멈춰 다시 봄" in r.message


def test_a_leg_refused_again_after_stopping_halts_as_before():
    arm = empty_arm()

    def guard(cur, target, *a, **kw):
        return "지나는 길이 낮음" if round(target[0]) == 30 and round(cur[0]) == 20 else ""

    r = motion.execute(arm, plan3(), motion.SPEED_PCT, CLOSE, OPEN, settle_s=0.0, guard=guard)
    assert r.status == "ESTOP" and "지나는 길이 낮음" in r.message and arm.stopped


def test_holding_a_piece_never_speeds_up():
    """쥔 채 옮기는 걸음은 빈 집게 표시가 남아 있어도 10% · 한 걸음씩 (집기 뒤 hold)."""
    arm = PathArm([*q(0.0, OPEN)], piece_grip=12.0)
    motion.note_grip(arm, motion.GRIP_EMPTY)
    plan = motion.Plan(
        [
            motion.Step("집게 닫기", q(0.0, CLOSE), "close"),
            motion.Step("들기", q(10.0)),
            motion.Step("옮기기", q(20.0)),
        ]
    )
    r = motion.execute(arm, plan, motion.SPEED_PCT, CLOSE, OPEN, settle_s=0.0)
    assert r.status == "DONE" and arm.paths == []
    assert [s for _, s in arm.singles] == [motion.SPEED_PCT] * 3


def test_arm_without_move_path_still_moves_step_by_step_but_faster():
    arm = MockJointArm([*q(0.0)], piece_grip=None)
    motion.note_grip(arm, motion.GRIP_EMPTY)
    speeds = []
    move = arm.move_joints
    arm.move_joints = lambda t, s=20, st=None: speeds.append(s) or move(t, s, st)
    r = motion.execute(arm, plan3(), motion.SPEED_PCT, CLOSE, OPEN, settle_s=0.0)
    assert r.status == "DONE" and speeds == [motion.EMPTY_SPEED_PCT] * 3


def test_free_moves_with_an_open_gripper_go_fast_one_by_one():
    """12/17: 쥔 것을 모르지만 집게가 열려 있으면 (집으러 가는 길) 빠르게, 잇지는 않는다."""
    arm = PathArm([*q(0.0, OPEN)], piece_grip=None)
    plan = motion.Plan([motion.Step("A 쪽으로", q(10.0, OPEN)), motion.Step("A 위", q(20.0, OPEN))])
    r = motion.execute(arm, plan, motion.SPEED_PCT, CLOSE, OPEN, settle_s=0.0)
    assert r.status == "DONE" and arm.paths == []
    assert [s for _, s in arm.singles] == [motion.FREE_SPEED_PCT] * 2


def test_the_first_step_after_letting_go_stays_slow():
    """놓은 직후 (손바닥 · 칸에서) 물러나는 첫 걸음은 저속, 그 뒤 돌아가는 길은 빠르게."""
    arm = PathArm([*q(0.0, CLOSE)], piece_grip=12.0)
    plan = motion.Plan(
        [
            motion.Step("집게 닫기", q(0.0, CLOSE), "close"),
            motion.Step("손 위로 (쥔 채)", q(10.0)),
            motion.Step("집게 열기", q(10.0, OPEN), "open"),
            motion.Step("대기 자리로 물러나기", q(20.0, OPEN)),
            motion.Step("집으러 가기", q(30.0, OPEN)),
        ]
    )
    arm.joints = [*q(0.0, OPEN)]
    r = motion.execute(arm, plan, motion.SPEED_PCT, CLOSE, OPEN, settle_s=0.0)
    assert r.status == "DONE", r.message
    speeds = [s for _, s in arm.singles]
    # 닫기 · 쥔 채 · 열기 · 물러나기 첫 걸음 = 저속, 그다음 = 빠르게
    assert speeds == [motion.SPEED_PCT] * 4 + [motion.FREE_SPEED_PCT]
