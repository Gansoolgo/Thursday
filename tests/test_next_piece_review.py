# ruff: noqa: F811, F401  (test_brain_v2 · test_assembly · test_next_piece 의 fixture 를 쓴다)
"""Codex 리뷰 (738518c, depth high) 지적별 회귀 테스트 — 고치기 전 실패 · 고친 뒤 통과.

P1-1 ~ P1-4 · P2-1 ~ P2-7 (docs/plan/hanbang-v2/next-piece-flow.md). 팔은 움직이지 않는다.
"""

import numpy as np
import pytest
from test_assembly import COUNTS, LEFT_HAND, SETTINGS, STORAGE, two
from test_band_handover import BAND_X, OPEN, fake_kin, settings, setup
from test_brain_v2 import Clock, clock, hub, make, said, voice, wait_until
from test_brain_v2 import world as world_fixture
from test_next_piece import GEOM, DropSkills, flow, holding_left, low, settle, tip, wsh

from app.core import assembly as asm
from app.core.types import Slot
from app.hw.mock_robot import MockJointArm
from app.skills import band_handover as bh
from app.skills import motion

world = world_fixture
H1_SLOT = Slot("H1", "handover", (60.0, 130.0, 0.0), (50.0, 50.0), None)
TAUGHT = {"H1": {"follower_1": motion.TaughtPlace((60, 130, 80, 0, 0), (60, 130, 25, 0, 0))}}
HELD = {"q_grasp": [150.0, 330.0, 12.5, 0.0, 0.0],
        "corners": [[140.0, 320.0, 0.0], [160.0, 340.0, 25.0]]}  # fmt: skip


def drop_skill(arm):
    return bh.BandHandover(
        {"follower_1": arm, "follower_2": MockJointArm()},
        settings(),
        BAND_X,
        setups={"follower_1": setup(), "follower_2": setup(None)},
        kinematics=fake_kin,
        danger=lambda _a: lambda: "",
        handover_slots={"H1": H1_SLOT},
        handover_poses=TAUGHT,
    )


# ---------------- P1-1 못 믿는 World State 는 빈 칸이 아니다 ----------------
def test_p1_1_an_invalid_world_state_does_not_count_as_an_empty_slot(two):
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    a = holding_left(two, sk, clock)
    a.seen["ws"] = dict(wsh(), valid=False)
    clock.t += 10
    a.tick(True, set())
    assert "drop" not in [c[0] for c in sk.calls]
    a.slot_wait = {"H1": "seen"}  # 못 믿는 빈 칸으로 기다림을 풀지도 않는다
    a.tick(True, set())
    assert a.slot_wait == {"H1": "seen"}


# ---------------- P1-2 선 팔은 돌아온 것을 확인할 때까지 표시를 지우지 않는다 ----------------
def test_p1_2_restart_keeps_an_arm_marked_away_until_it_is_back(two):
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    a = flow(two, sk, wsh(("soma_p", "S1")), clock)
    a.astray = {"follower_1"}
    a.start()
    assert a.astray == {"follower_1"}
    a.tick(True, set())
    assert sk.calls[-1] == ("back", "follower_1")  # 집기보다 돌아오기가 먼저
    assert "follower_1" not in a.band_arms()


def test_p1_2_a_refused_way_back_keeps_the_mark_unless_away_from_the_slot(two):
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    sk.back = lambda arm, hand_ok: ("FAILED", "OUT_OF_REACH", {"stage": "plan", "reason": "x"})
    a = flow(two, sk, wsh(("soma_p", "S1")), clock)
    a.active, a.astray = True, {"follower_1"}
    a.tick(True, set())
    said = settle(a, two)
    assert (
        a.astray == {"follower_1"} and not a.active and "기다리는 자리로 돌리지 못했어요" in said[0]
    )
    away = {"stage": "plan", "reason": "x", "away_from_slot": True}
    sk.back = lambda arm, hand_ok: ("FAILED", "OUT_OF_REACH", away)
    a.start()
    a.tick(True, set())
    settle(a, two)
    assert a.astray == set()


# ---------------- P1-3 쥔 채 낮게 선 팔은 칸 위를 거쳐 돌아온다 ----------------
def test_p1_3_go_wait_from_low_over_the_slot_lifts_first_then_moves_sideways():
    box = motion.cover_area(SETTINGS.side_box("follower_1", BAND_X), ((35, 85), (105, 155)))
    start = (60.0, 130.0, 40.0, 0.0, 0.0, 15.0)  # 놓는 자세로 내려가다 섬 (쥔 조각 바닥 20mm)
    plan = bh.plan_go_wait(
        tip, start, (150, 235, 150), box, None, low=low, via=(60, 130, 80, 0, 0),
        via_area=((35, 85), (105, 155)),
    )  # fmt: skip
    assert [s.name for s in plan.steps] == ["전달 칸 위로 (쥔 채)", "대기 자리로 돌아가기"]
    assert plan.steps[0].joints[:3] == (60.0, 130.0, 80.0) and plan.steps[0].guard_tip is low
    assert all(s.joints[5] == 15.0 for s in plan.steps)
    with pytest.raises(ValueError, match="칸 위"):  # 거칠 칸 위 자세가 없으면 옆으로 쓸지 않는다
        bh.plan_go_wait(tip, start, (150, 235, 150), box, None, low=low)


def test_p1_3_go_wait_skill_passes_the_held_shape_and_the_slot_waypoint():
    arm = MockJointArm([60.0, 130.0, 35.0, 0.0, 0.0, 15.0])  # 쥔 조각 바닥 22.5mm
    r = drop_skill(arm).go_wait("follower_1", slot_id="H1", held=HELD)
    assert r.status == "SUCCESS", r.observations
    assert arm.sent[0][:3] == pytest.approx([60.0, 130.0, 80.0])  # 먼저 칸 위로
    assert arm.sent[-1][:3] == pytest.approx([150.0, 235.0, 150.0], abs=1.0)


def test_p1_3_go_wait_reports_an_arm_that_is_already_away_from_the_slot():
    arm = MockJointArm([500.0, 400.0, 150.0, 0.0, 0.0, 40.0])  # 사람이 옮겨 둔 자리 (네모 밖)
    r = drop_skill(arm).go_wait("follower_1", slot_id="H1")
    assert r.status == "FAILED" and r.observations.get("away_from_slot") is True
    arm2 = MockJointArm([60.0, 160.0, 10.0, 0.0, 0.0, 40.0])  # 칸 바로 옆 낮은 곳
    r2 = drop_skill(arm2).go_wait("follower_1")  # 칸 위 자세 없이 → 거절, 칸 가까이라 표시 유지
    assert r2.status == "FAILED" and not r2.observations.get("away_from_slot")
    arm3 = MockJointArm([500.0, 400.0, 150.0, 0.0, 0.0, 40.0])  # 쥔 조각 모양을 몰라 거절해도
    r3 = drop_skill(arm3).go_wait("follower_1", slot_id="H1", held={"q_grasp": None})
    assert r3.status == "FAILED" and r3.observations.get("away_from_slot") is True  # 갇히지 않게


# ---------------- P1 재검토 (8437ca4, depth low) ----------------
class LagArm(MockJointArm):
    """명령은 SUCCESS 인데 어떤 목표에서는 덜 가서 서는 팔 (실제 move_joints 처럼)."""

    def __init__(self, joints, short):
        super().__init__(joints)
        self.short = short  # 목표 → 실제로 선 관절값 (그대로면 None)

    def move_joints(self, target, speed_pct: float = 20, should_stop=None) -> str:
        st = super().move_joints(target, speed_pct, should_stop)
        got = self.short(list(target))
        if st == "SUCCESS" and got is not None:
            self.joints = got
        return st


def test_p1_1_recheck_a_world_state_without_valid_is_not_trusted(two):
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    a = holding_left(two, sk, clock)
    ws = wsh()
    del ws["valid"]  # valid 가 빠진 스냅숏 (계약: valid=True 가 적힌 것만 믿음)
    a.seen["ws"] = ws
    clock.t += 10
    a.tick(True, set())
    assert "drop" not in [c[0] for c in sk.calls]
    a.slot_wait = {"H1": "seen"}
    a.tick(True, set())
    assert a.slot_wait == {"H1": "seen"}


def test_p1_2_recheck_go_wait_checks_that_the_arm_really_arrived():
    def stuck(t):  # 대기 자리 명령을 받고도 전달 칸 쪽 (60, 160, 80) 에 남음
        return [60.0, 160.0, 80.0, *t[3:]] if t[2] > 140.0 else None

    arm = LagArm([60.0, 160.0, 80.0, 0.0, 0.0, 40.0], stuck)
    r = drop_skill(arm).go_wait("follower_1", slot_id="H1")
    assert r.status == "HOLD" and r.failure_code == "STATE_INVALID"
    assert "떨어져 멈췄어요" in r.observations["reason"] and r.observations["stage"] == "run"
    ok = drop_skill(MockJointArm([60.0, 160.0, 80.0, 0.0, 0.0, 40.0])).go_wait("follower_1")
    assert ok.status == "SUCCESS"  # 도착하면 그대로 성공


def test_p1_2_recheck_place_held_checks_that_the_arm_came_back():
    def stuck(t):
        return [60.0, 130.0, 80.0, *t[3:]] if t[2] > 140.0 else None

    arm = LagArm([150.0, 235.0, 150.0, 0.0, 0.0, 15.0], stuck)
    releases = []
    r = drop_skill(arm).place_held(
        "follower_1", "H1", HELD, on_release=lambda ts: releases.append(len(arm.sent))
    )
    assert r.status == "HOLD" and r.observations.get("released") is True  # 놓기는 했다
    assert len(releases) == 1 and releases[0] < len(arm.sent)  # 복귀 명령 전에 알렸다.
    # 대기 자리에 안 왔으니 빈 집게를 닫지 않고 그 자리에 세운다 (12/09 빈 집게 닫기 전 도착 확인)
    assert r.observations["run_status"] == "FAILED"
    assert "집게 안 닫음" in r.observations["run_message"] and arm.stopped
    assert arm.sent[-1][5] > 5.0  # 닫기 명령은 나가지 않았다


def test_p1_2_recheck_assembly_keeps_the_away_mark_when_the_arm_did_not_arrive(two):
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    short = {"stage": "run", "reason": "기다리는 자리에서 90mm 떨어져 멈췄어요"}
    sk.back = lambda arm, hand_ok: ("HOLD", "STATE_INVALID", short)
    a = flow(two, sk, wsh(("soma_p", "S1")), clock)
    a.active, a.astray = True, {"follower_1"}
    a.tick(True, set())
    settle(a, two)
    assert a.astray == {"follower_1"} and two.estop and not a.active


def test_p1_3_recheck_the_side_move_keeps_an_absolute_floor_when_the_lift_falls_short():
    def sag(t):  # 칸 위 자세(z 80)로 올라가다 z 38 에서 섬 (쥔 조각 바닥 25.5 < 27.5)
        return [*t[:2], 38.0, *t[3:]] if abs(t[2] - 80.0) < 1e-6 else None

    arm = LagArm([60.0, 130.0, 35.0, 0.0, 0.0, 15.0], sag)
    r = drop_skill(arm).go_wait("follower_1", slot_id="H1", held=HELD)
    assert r.status != "SUCCESS"
    assert arm.sent[-1][:3] == pytest.approx([60.0, 130.0, 80.0])  # 옆으로 가지 않음


# ---------------- P1-4 조립 질문이 열린 채 정지 ----------------
def test_p1_4_screen_stop_with_an_open_assembly_question_finishes(two, world, clock, said):
    b = make(two, world, clock, said)
    a = b.attach_assembly(DropSkills(ok_arms=()).make, SETTINGS, STORAGE, {"follower_1": "H1"})
    a.active = True
    a.asking = {"piece": "soma_l", "slot": "H1", "prompt": "?"}
    b.question = b._new_q("assembly", "?", piece="soma_l")
    failed = b.stop()
    assert failed == {} and two.estop and b.question is None
    assert a.asking is None and not a.active
    assert b.log.events()[-1]["res"] == "STOPPED" and said[-1] == "멈췄어요."


# ---------------- P2-1 마지막 조각 뒤 돌아오기가 끊겨도 끝내지 않는다 ----------------
def test_p2_1_the_last_drop_waits_for_the_arm_to_come_back_before_finishing(two):
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    sk.drop = lambda arm, slot, held, hand_ok: (
        "HOLD", "ESTOP", {"stage": "run", "released": True, "hand_gone": "손"})  # fmt: skip
    a = flow(two, sk, wsh(), clock)
    a.active = True
    a.placed = [p for p in COUNTS if p != "soma_b"]
    a.holding = {"follower_1": ("soma_b", "soma_b_0")}
    a.held_t = {"follower_1": clock.t - 10}
    a.tick(True, set())
    said = settle(a, two)
    assert a.active and a.astray == {"follower_1"} and "조립 끝" not in " ".join(said)
    two.release_arm("follower_1")
    a.tick(True, set())
    assert sk.calls[-1] == ("back", "follower_1")
    said = settle(a, two)
    assert said[-1] == "조각을 다 건넸어요. 조립 끝!" and not a.active


# ---------------- P2-2 열기 명령을 보냈는지 · 열렸는지 모름 ----------------
class FlakyArm(MockJointArm):
    """when(joints) 가 참이면 관절 읽기 실패."""

    def __init__(self, joints, when):
        super().__init__(joints)
        self.when = when

    def read_joints(self):
        return None if self.when(self.joints) else super().read_joints()


def test_p2_2_a_read_failure_before_the_open_command_is_still_holding():
    arm = FlakyArm([150.0, 235.0, 150.0, 0.0, 0.0, 15.0], lambda j: j[2] <= 25.5)
    r = drop_skill(arm).place_held("follower_1", "H1", HELD)
    assert r.status != "SUCCESS" and r.observations.get("run_at") == "집게 열기"
    assert all(s[motion.GRIPPER] != OPEN for s in arm.sent)  # 열기를 보내지 않았다
    assert not r.observations.get("released") and not r.observations.get("release_unknown")


def test_p2_2_an_open_command_with_unreadable_joints_is_unknown():
    arm = FlakyArm([150.0, 235.0, 150.0, 0.0, 0.0, 15.0], lambda j: j[motion.GRIPPER] == OPEN)
    r = drop_skill(arm).place_held("follower_1", "H1", HELD)
    assert r.status != "SUCCESS"
    assert not r.observations.get("released") and r.observations.get("release_unknown") is True


def test_p2_2_assembly_halts_when_it_does_not_know_if_the_piece_was_let_go(two):
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    sk.drop = lambda arm, slot, held, hand_ok: (
        "HOLD", "PLACE_MISMATCH", {"stage": "run", "release_unknown": True,
                                   "run_status": "NOT_RELEASED"})  # fmt: skip
    a = holding_left(two, sk, clock)
    clock.t += asm.DROP_WAIT_S
    a.tick(True, set())
    said = settle(a, two)
    assert two.estop and not a.active and "놓았는지 몰라요" in said[0]
    assert a.placed == [] and a.astray == {"follower_1"}


# ---------------- P2-3 카메라가 못 본 놓은 칸 ----------------
def test_p2_3_restart_lets_a_valid_empty_view_clear_a_slot_the_camera_never_saw(two):
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    a = holding_left(two, sk, clock)
    a.slot_wait = {"H1": "placed"}
    clock.t += 10
    said = a.tick(True, set())
    assert "drop" not in [c[0] for c in sk.calls] and "조립 시작" in said[0]  # 푸는 길을 알려 줌
    a.start()
    a.tick(True, set())
    assert a.slot_wait == {} and sk.calls[-1][0] == "drop"


# ---------------- P2-4 생각 중에는 조립 질문을 올리지 않는다 ----------------
def ask_ready(b):
    a = b.assembly
    b.used_pieces = lambda: ["soma_p", "soma_t"]
    a.next_pieces = lambda seq: {"soma_v": 1}
    a.active = True
    a.placed = ["soma_l", "soma_p", "soma_t"]
    a.given = [("soma_l", "H1", 0), ("soma_p", "H2", 0), ("soma_t", "H2", 0)]
    return a


def test_p2_4_no_assembly_question_while_a_plan_is_being_made(two, world, clock, said):
    b = make(two, world, clock, said)
    b.attach_assembly(DropSkills(ok_arms=()).make, SETTINGS, STORAGE, {"follower_1": "H1"})
    world.ws = wsh(h1="soma_l_0")
    a = ask_ready(b)
    b.thinking = b.gen
    b.tick()
    assert b.question is None and a.asking is None
    b.thinking = None
    b.tick()
    assert b.question["kind"] == "assembly"


def test_p2_4_a_replaced_assembly_question_frees_the_flow(two, world, clock, said):
    b = make(two, world, clock, said)
    b.attach_assembly(DropSkills(ok_arms=()).make, SETTINGS, STORAGE, {"follower_1": "H1"})
    world.ws = wsh(h1="soma_l_0")
    a = ask_ready(b)
    a.asking = {"piece": "soma_l", "slot": "H1", "prompt": "?"}
    b.question = b._new_q("plan", "옮길까요?", text="x", lat={})  # 계획 질문이 덮어씀
    b.tick()
    assert a.asking is None


# ---------------- P2-5 그새 쓴 조각은 묻지도 · 빼지도 않는다 ----------------
def test_p2_5_a_piece_used_meanwhile_is_not_asked_or_set_aside(two):
    clock = Clock()
    used = {"v": ["soma_p", "soma_t"]}
    a = flow(two, DropSkills(ok_arms=()), wsh(h1="soma_l_0"), clock, used=lambda: used["v"])
    a.active = True
    a.placed = ["soma_l", "soma_p", "soma_t"]
    a.given = [("soma_l", "H1", 0), ("soma_p", "H2", 0), ("soma_t", "H2", 0)]
    a.next_pieces = lambda seq: {"soma_v": 1}
    a.tick(True, set())
    used["v"] = ["soma_p", "soma_t", "soma_l"]  # 묻기 전에 L 을 씀
    assert a.take_ask() is None
    used["v"] = ["soma_p", "soma_t"]
    a.told.clear()
    a.tick(True, set())
    assert a.take_ask() is not None
    used["v"] = ["soma_p", "soma_t", "soma_l"]  # 묻는 중에 L 을 씀
    words = a.answer("soma_l", True)
    assert a.aside == set() and a.tidy == [] and "이미 쓰셨" in words


# ---------------- P2-6 조각 때문인 놓기 거절은 그 조각에만 ----------------
def test_p2_6_a_piece_shape_refusal_does_not_block_the_next_piece(two):
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    sk.drop = lambda arm, slot, held, hand_ok: (
        "FAILED", "OUT_OF_REACH", {"stage": "plan", "reason": "모양", "piece_refused": True}
    ) if held is None else ("SUCCESS", None, {"stage": "run"})  # fmt: skip
    a = holding_left(two, sk, clock)
    a.held_geom = {}  # P 는 모양을 몰라 거절
    clock.t += asm.DROP_WAIT_S
    a.tick(True, set())
    settle(a, two)
    assert a.no_drop == {"follower_1": ("soma_p", "OUT_OF_REACH · 모양")}
    a.seen["views"] = [dict(LEFT_HAND)]  # P 는 손에
    a.tick(True, set())
    settle(a, two)
    a.seen["views"] = []  # 손을 뺌
    a.tick(True, set())
    settle(a, two)  # T 집기
    assert a.holding == {"follower_1": ("soma_t", "soma_t_0")} and a.no_drop == {}
    clock.t += asm.DROP_WAIT_S
    a.tick(True, set())
    assert sk.calls[-1][:3] == ("drop", "follower_1", "H1")


def test_p2_6_an_open_gripper_refusal_lets_the_piece_go_instead_of_blocking(two):
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    reason = "집게가 이미 열려 있습니다 (60.0, 열기 40.0) — 쥔 조각 없음"
    obs = {"stage": "plan", "reason": reason, "piece_refused": True}
    sk.drop = lambda arm, slot, held, hand_ok: ("FAILED", "OUT_OF_REACH", obs)
    a = holding_left(two, sk, clock)
    clock.t += asm.DROP_WAIT_S
    a.tick(True, set())
    said = settle(a, two)
    assert a.holding == {} and a.no_drop == {} and "놓친 것 같아요" in " ".join(said)


def test_p2_6_an_arm_wide_refusal_stays(two):
    clock = Clock()
    sk = DropSkills(ok_arms=("follower_1",))
    sk.drop = lambda arm, slot, held, hand_ok: (
        "FAILED", "OUT_OF_REACH", {"stage": "plan", "reason": "가르친 자세 없음"})  # fmt: skip
    a = holding_left(two, sk, clock)
    clock.t += asm.DROP_WAIT_S
    a.tick(True, set())
    settle(a, two)
    assert a.no_drop == {"follower_1": (None, "OUT_OF_REACH · 가르친 자세 없음")}
    a._let_go("follower_1", "soma_p")
    assert "follower_1" in a.no_drop


# ---------------- P2-7 사람이 직접 가져다 쓴 조각 ----------------
def test_p2_7_pieces_the_person_took_directly_count_toward_finishing(two):
    clock = Clock()
    used = {"v": list(COUNTS)}  # 7개 다 씀 (2개는 사람이 수납칸에서 직접)
    a = flow(two, DropSkills(ok_arms=()), wsh(), clock, used=lambda: used["v"])
    a.active = True
    a.placed = list(COUNTS)[:5]
    said = a.tick(True, set())
    assert said == ["조각을 다 썼어요. 조립 끝!"] and not a.active


# ---------------- 합친 뒤: 다 건넨 다음 "조립 시작" (쓴 조각 목록에 지난 조립 것) ----------------
def test_restart_after_a_full_round_ignores_last_rounds_used_pieces(two):
    clock = Clock()
    used = {"v": list(COUNTS)}  # 두뇌는 로봇이 다시 집기 전까지 지난 조립의 쓴 조각을 들고 있다
    sk = DropSkills(ok_arms=("follower_1",))
    a = flow(two, sk, wsh(("soma_p", "S1")), clock, used=lambda: used["v"])
    a.placed = list(COUNTS)
    a.given = [(p, "hand", i) for i, p in enumerate(COUNTS)]
    a.start()
    assert a.placed == [] and a.stale == set(COUNTS)
    said = a.tick(True, set())
    assert "조립 끝" not in " ".join(said) and a.active
    assert sk.calls[-1][:2] == ("pick", "follower_1")
    used["v"] = [p for p in COUNTS if p != "soma_p"]  # 두뇌: 다시 집은 P 를 목록에서 뺌
    assert a._used() == [] and "soma_p" not in a.stale
    used["v"] = [*used["v"], "soma_p"]  # 이번 조립에서 P 를 씀
    assert a._used() == ["soma_p"]


# ---------------- Codex 12/08 F4: 올려 맞춘 칸 위 자세로 되돌아오기 ----------------
def test_f4_go_wait_reuses_the_above_pose_the_place_plan_actually_used():
    """가르친 칸 위가 낮아 놓기 계획이 칸 위 자세를 올렸으면, 멈춘 뒤 복귀도 그 자세를 먼저 거친다.

    새로 계산한 자세(옮기는 높이 + 0.5mm)는 실제 팔이 조금만 처져도 옆 이동 검사에 걸린다.
    """
    low_above = {"H1": {"follower_1": motion.TaughtPlace((60, 130, 35, 0, 0), (60, 130, 25, 0, 0))}}

    def skill(arm):
        sk = drop_skill(arm)
        sk.handover_poses = low_above
        return sk

    # 놓기: 가르친 칸 위(쥔 조각 최저 22.5mm < 27.5)를 올려 맞춰 놓는다
    place_arm = MockJointArm([150.0, 235.0, 150.0, 0.0, 0.0, 15.0], release_on_open=True)
    r = skill(place_arm).place_held("follower_1", "H1", HELD)
    assert r.status == "SUCCESS", r.observations
    used = place_arm.sent[0][:5]  # 첫 걸음 = 놓기 계획이 쓴 칸 위 자세
    assert used[2] > 35.0 and any("계산으로 올림" in n for n in r.observations["notes"])
    # 놓다가 낮게 섬 (쥔 채) → 복귀는 실제 앱처럼 새 Skill 객체로 (runtime 이 매번 새로 만든다)
    arm = MockJointArm([60.0, 130.0, 30.0, 0.0, 0.0, 15.0])
    back = skill(arm).go_wait("follower_1", slot_id="H1", held=HELD)
    assert back.status == "SUCCESS", back.observations
    assert arm.sent[0][:5] == pytest.approx(list(used))  # 같은 칸 위 자세로 거슬러 올라감
