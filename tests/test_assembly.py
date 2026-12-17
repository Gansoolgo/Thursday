# ruff: noqa: F811, F401  (test_brain_v2 의 fixture 를 가져다 쓴다)
"""한방 v2 조립 흐름 (app/core/assembly.py, D-14 1단계 · D-20 1-3) — 가짜 Skill · mock 팔.

팔은 움직이지 않는다 (Skill 은 가짜, 허브는 mock 팔).
"""

import threading
import time

import pytest
from test_brain_v2 import PLAN, ROBOT, Clock, World, clock, hub, make, said, voice, wait_until
from test_brain_v2 import world as world_fixture  # noqa: F401

from app.core import assembly as asm
from app.core import brain as br
from app.core.types import SkillResult
from app.skills import band_handover as bh
from app.ui.v2 import runtime

world = world_fixture
STORAGE = {f"S{i}": "follower_1" if i <= 3 else "follower_2" for i in range(1, 8)}
COUNTS = {"soma_l": 9, "soma_p": 8, "soma_t": 7, "soma_v": 6, "soma_z": 5, "soma_a": 4, "soma_b": 3}
SETTINGS = bh.settings_from_dict(
    {
        "split_x_mm": 300,
        "arms": {"left": "follower_1", "right": "follower_2"},
        "still": {"window_s": 0.5, "tol_mm": 20},
        "release_frames": 3,
        "hand_z_mm": 130,
        "release_near_mm": 40,
        "wait_mm": {"follower_1": [150, 235, 150], "follower_2": [450, 235, 150]},
        "path_y_mm": [150, 270],
    }
)
LEFT_HAND = {"x_mm": 120.0, "y_mm": 187.0, "zone": "handover_band", "arm": "follower_1",
             "handover_arm": None, "still": True}  # fmt: skip


def next_pieces(seq):
    """가짜 다음 조각: 남은 조각을 정한 점수로 (soma 계산 대신, 늘 같은 답)."""
    return {p: n for p, n in COUNTS.items() if p not in seq}


def ws(*pieces):
    """조각 (종류, 칸) 들이 보이는 World State (interfaces 1장 dict, 빠진 칸 없이)."""
    objs = [
        {
            "id": f"{c}_0",
            "cls": c,
            "confidence": 0.9,
            "pose_mm": [150.0, 330.0, 12.5],
            "yaw_deg": 0.0,
            "slot_id": s,
        }  # fmt: skip
        for c, s in pieces
    ]
    safety = {"estop": False, "human_in_zone": False}
    return {"scene_id": "t", "timestamp": 1.0, "objects": objs, "slots": {}, "robots": {},
            "hands": [], "safety": safety, "valid": True}  # fmt: skip


class Skills:
    """가짜 건넴 띠 Skill: 부른 기록을 남기고 정한 결과를 돌려준다 (팔을 안 움직임)."""

    def __init__(self, ok_arms=("follower_1", "follower_2")):
        self.ok_arms = set(ok_arms)
        self.calls: list[tuple] = []
        self.go = threading.Event()
        self.go.set()  # clear() 하면 작업이 set() 까지 기다린다 (동시에 도는 것을 보려고)
        self.pick = lambda arm, obj: "SUCCESS"
        self.give = lambda arm, hand, hand_ok: ("SUCCESS", None, {})

    def make(self, arms):
        box = self

        class Fake:
            def usable(self, arm):
                if arm not in box.ok_arms:
                    return f"{arm} 는 아직 집기를 확인한 범위가 없음"
                return None if arms.get(arm) is not None else f"{arm} 가 연결되지 않음"

            def pick_hold(self, arm, obj, **_kw):
                box.calls.append(("pick", arm, obj.cls, sorted(arms)))
                box.go.wait(3)
                t = time.time()
                res = box.pick(arm, obj)  # 상태 또는 (상태, 실패 코드, 더할 관찰)
                if isinstance(res, tuple):
                    st, code, extra = res
                else:
                    st, code, extra = res, None if res == "SUCCESS" else "GRASP_FAILED", {}
                obs = {"arm": arm, "object": obj.id, "reason": "못 쥠", **extra}
                return SkillResult(st, code, obs, t, t)

            def hand_over(self, arm, hand, hand_ok=None, held=None, *, on_release=None):
                box.calls.append(("give", arm, tuple(hand), sorted(arms)))
                box.go.wait(3)
                t = time.time()
                st, code, obs = box.give(arm, hand, hand_ok)
                return SkillResult(st, code, obs, t, t)

        return Fake()


@pytest.fixture
def two(hub):
    hub.connect_arm("follower_b", "P3")  # 팔 2 (follower_2)
    return hub


def flow(hub, skills, world_state, views=None, gate=lambda oid, ws: None, clock=time.time):
    seen = {"views": [] if views is None else views}
    a = asm.Assembly(
        hub,
        skills.make,
        SETTINGS,
        world_state=world_state,
        storage_arm=STORAGE,
        gate=gate,
        hands=lambda: seen["views"],
        clock=clock,
        heartbeat_s=None,
        next_pieces=next_pieces,
    )
    a.seen = seen
    return a


def settle(a, hub):
    assert wait_until(lambda: not hub.busy())
    return a.tick(True, set())


# ---------------- 말 ----------------
@pytest.mark.parametrize(
    ("text", "yes"),
    [("조립 시작", True), ("조립 시작해 줘", True), ("조립해 줘", True), ("조립하자", True),
     ("조립을 시작해 주세요.", True), ("조립 그만", False), ("정리해 줘", False),
     ("조립 시작하지 마", False), ("조립 시작했어?", False), ("조립해 줘 말고 정리", False)],
)  # fmt: skip
def test_start_words(text, yes):
    assert asm.is_start(text) is yes


# ---------------- 미리 집어 들고 기다리기 → 멈춘 손 위에 놓기 ----------------
def test_picks_the_next_piece_holds_it_and_hands_it_to_a_still_band_hand(two):
    sk = Skills(ok_arms=("follower_1",))
    w = ws(("soma_l", "S4"), ("soma_p", "S1"), ("soma_t", "S2"))
    a = flow(two, sk, lambda: w)
    a.start()
    a.tick(True, set())
    # L 이 점수가 가장 높지만 팔 2 쪽(S4) → 팔 1 쪽에서 가장 높은 P 를 팔 1 로
    assert sk.calls == [("pick", "follower_1", "soma_p", ["follower_1"])]
    said = settle(a, two)
    assert a.holding == {"follower_1": ("soma_p", "soma_p_0")}
    assert "P 조각 들고 있어요" in said[0] and "왼쪽" in said[0]
    a.tick(True, set())
    assert len(sk.calls) == 1  # 쥐고 기다림 — 손이 없으면 아무것도 안 함
    a.seen["views"] = [dict(LEFT_HAND, still=False)]
    a.tick(True, set())
    assert len(sk.calls) == 1  # 움직이는 손에는 놓지 않는다
    a.seen["views"] = [dict(LEFT_HAND)]
    a.tick(True, set())
    assert sk.calls[-1] == ("give", "follower_1", (120.0, 187.0), ["follower_1"])
    said = settle(a, two)
    assert a.placed == ["soma_p"] and a.holding == {} and "놓았어요" in said[0]
    assert sk.calls[-1] == ("pick", "follower_1", "soma_t", ["follower_1"])  # 바로 다음 조각


def test_a_still_hand_on_the_other_side_of_the_band_is_not_used(two):
    sk = Skills(ok_arms=("follower_1",))
    a = flow(two, sk, lambda: ws(("soma_p", "S1")))
    a.start()
    a.tick(True, set())
    settle(a, two)
    a.seen["views"] = [dict(LEFT_HAND, x_mm=420.0, arm="follower_2")]  # x 300 너머 = 팔 2 쪽
    a.tick(True, set())
    assert [c[0] for c in sk.calls] == ["pick"]


def test_both_arms_work_at_once_each_with_its_own_arm(two):
    """D-20 D: 한 팔이 건네는 동안 다른 팔은 다음 조각을 집는다 (팔별 작업)."""
    sk = Skills()
    a = flow(two, sk, lambda: ws(("soma_p", "S1"), ("soma_l", "S4"), ("soma_t", "S2")))
    a.start()
    sk.go.clear()
    a.tick(True, set())
    assert two.busy_arms() == {"follower_1", "follower_2"}
    assert sorted(c[1:4] for c in sk.calls) == [
        ("follower_1", "soma_p", ["follower_1"]),
        ("follower_2", "soma_l", ["follower_2"]),
    ]
    sk.go.set()
    settle(a, two)
    assert set(a.holding) == {"follower_1", "follower_2"}
    # 팔 1 이 건네는 중에 팔 2 는 그대로 (쥐고 기다림) — 서로 막지 않는다
    sk.go.clear()
    a.seen["views"] = [dict(LEFT_HAND)]
    a.tick(True, set())
    assert two.busy_arms() == {"follower_1"} and sk.calls[-1][0] == "give"
    sk.go.set()
    settle(a, two)
    assert a.placed == ["soma_p"]


def test_waits_and_says_why_when_only_an_unchecked_arm_can_reach(two):
    sk = Skills(ok_arms=("follower_1",))
    a = flow(two, sk, lambda: ws(("soma_l", "S4")))
    a.start()
    said = a.tick(True, set())
    want = "팔 2을 지금 못 써요. L 은 직접 가져가시거나 팔 1 쪽 수납칸에 옮겨 주세요."
    assert sk.calls == [] and want in said[0]
    assert a.tick(True, set()) == []  # 같은 말을 되풀이하지 않는다


def test_start_names_pieces_it_cannot_see(two):
    a = flow(two, Skills(), lambda: ws(("soma_p", "S1")))
    words = a.start()
    assert "조립 시작할게요" in words and "L 조각" in words and "P 조각" not in words


def test_a_piece_that_fails_twice_is_left_out(two):
    sk = Skills(ok_arms=("follower_1",))
    sk.pick = lambda arm, obj: "FAILED" if obj.cls == "soma_p" else "SUCCESS"
    a = flow(two, sk, lambda: ws(("soma_p", "S1"), ("soma_t", "S2")))
    a.start()
    a.tick(True, set())
    said = settle(a, two)
    assert "다시 집을게요" in said[0]
    said = settle(a, two)
    assert "직접 가져가 주세요" in said[0] and a.excluded == {"soma_p"}
    assert [c[2] for c in sk.calls] == ["soma_p", "soma_p", "soma_t"]


def test_a_piece_the_wrist_retries_used_up_is_left_out_at_once(two):
    """손목 맞추기가 Skill 안에서 이미 다시 잡아 봤으면 조립이 또 집지 않는다 (12/09 Codex F3).

    맞추기 없는 집기 (attempts 없음) 는 위 테스트처럼 TRIES 번 그대로.
    """
    sk = Skills(ok_arms=("follower_1",))
    used_up = ("FAILED", "GRASP_FAILED", {"stage": "run", "wrist_aligned": True, "attempts": 3})
    sk.pick = lambda arm, obj: used_up if obj.cls == "soma_p" else "SUCCESS"
    a = flow(two, sk, lambda: ws(("soma_p", "S1"), ("soma_t", "S2")))
    a.start()
    a.tick(True, set())
    said = settle(a, two)
    assert "직접 가져가 주세요" in said[0] and a.excluded == {"soma_p"}
    settle(a, two)
    assert [c[2] for c in sk.calls] == ["soma_p", "soma_t"]


def test_a_pick_without_wrist_alignment_says_why(two):
    """맞추기를 켰는데 못 쓰고 위 카메라 값으로 집었으면 그 이유를 말한다 (12/09 Codex F7)."""
    sk = Skills(ok_arms=("follower_1",))
    skipped = ("SUCCESS", None, {"wrist_aligned": False, "wrist_reason": "정답 세트 없음"})
    sk.pick = lambda arm, obj: skipped
    a = flow(two, sk, lambda: ws(("soma_p", "S1")))
    a.start()
    a.tick(True, set())
    said = settle(a, two)
    assert "들고 있어요" in said[0] and "손목 맞추기 없이 집었어요: 정답 세트 없음" in said[0]


def test_a_pick_refused_while_planning_waits_for_the_piece_to_move(two):
    """팔이 움직이기 전 계획에서 거절(확인 안 한 칸 · 방향)은 못 쥔 것이 아니다 (Codex 리뷰).

    같은 자리 · 방향이면 다시 집지 않고 이유를 말하며 기다리고, 사람이 옮기면 다시 집는다.
    """
    sk = Skills(ok_arms=("follower_1",))
    refuse = (
        "FAILED",
        "OUT_OF_REACH",
        {"stage": "plan", "piece_pose_refused": True, "reasons": ["집는 곳 S1: 닫는 방향"]},
    )
    sk.pick = lambda arm, obj: refuse if obj.pose_mm[0] == 150.0 else "SUCCESS"
    world = {"ws": ws(("soma_p", "S1"))}
    a = flow(two, sk, lambda: world["ws"])
    a.start()
    a.tick(True, set())
    said = settle(a, two)
    assert "지금 자리 · 방향으로는 못 집어요" in said[0] and "닫는 방향" in said[0]
    assert a.fails == {} and a.excluded == set()
    assert any("기다릴게요" in w and "옮기거나 돌려 주세요" in w for w in said[1:])
    said = settle(a, two)  # 그대로면 다시 집지 않는다 (같은 기다리는 말도 되풀이 안 함)
    assert len(sk.calls) == 1 and said == []
    moved = ws(("soma_p", "S1"))
    moved["objects"][0]["pose_mm"] = [160.0, 330.0, 12.5]
    world["ws"] = moved
    a.tick(True, set())
    settle(a, two)
    assert len(sk.calls) == 2 and sk.calls[1][2] == "soma_p"


def test_a_piece_with_unknown_direction_is_not_counted_as_a_failed_grip(two):
    """방향 미확인(yaw_deg None)으로 계획에서 거절돼도 못 쥠으로 세지 않는다.

    방향이 보이면 다시 집는다 (Codex 재리뷰).
    """
    sk = Skills(ok_arms=("follower_1",))
    refuse = (
        "FAILED",
        "GRASP_FAILED",
        {"stage": "plan", "piece_pose_refused": True, "reason": "자세 · 방향 모름"},
    )
    sk.pick = lambda arm, obj: refuse if obj.yaw_deg is None else "SUCCESS"
    unknown = ws(("soma_p", "S1"))
    unknown["objects"][0]["yaw_deg"] = None
    world = {"ws": unknown}
    a = flow(two, sk, lambda: world["ws"])
    a.start()
    for n in range(1, asm.LOOK_MORE + 2):  # 사진을 몇 장 더 본 뒤에 집어 본다 (결정 10)
        assert sk.calls == []
        unknown["timestamp"] = float(n)
        a.tick(True, set())
    said = settle(a, two)
    assert "못 집어요" in said[0] and a.fails == {} and a.excluded == set()
    for _ in range(3):  # 계속 모르면 다시 집지도, 빼지도 않는다
        settle(a, two)
    assert len(sk.calls) == 1 and a.fails == {} and a.excluded == set()
    world["ws"] = ws(("soma_p", "S1"))  # 방향이 보임 (0°)
    a.tick(True, set())
    settle(a, two)
    assert len(sk.calls) == 2


def test_a_joint_read_failure_while_planning_is_not_remembered_as_a_piece_problem(two):
    """관절 읽기 실패(STATE_INVALID, stage plan)는 조각 탓이 아니다 → 기억하지 않고 다시 해 본다."""
    sk = Skills(ok_arms=("follower_1",))
    tries = {"n": 0}

    def pick(arm, obj):
        tries["n"] += 1
        if tries["n"] == 1:
            return ("HOLD", "STATE_INVALID", {"stage": "plan", "reason": "관절 읽기 실패"})
        return "SUCCESS"

    sk.pick = pick
    a = flow(two, sk, lambda: ws(("soma_p", "S1")))
    a.start()
    a.tick(True, set())
    settle(a, two)
    assert a.unpickable == {}
    settle(a, two)
    assert len(sk.calls) == 2 and "soma_p" in {p for p, _ in a.holding.values()}


def test_gate_rejection_means_no_pick(two):
    sk = Skills(ok_arms=("follower_1",))
    a = flow(two, sk, lambda: ws(("soma_p", "S1")), gate=lambda oid, ws: "전달 칸이 찼어요")
    a.start()
    said = a.tick(True, set())
    assert sk.calls == [] and "전달 칸이 찼어요" in said[0]


@pytest.mark.parametrize("danger", [{"follower_1"}, {None}])
def test_no_new_motion_near_a_robot_zone_hand_or_without_hand_detection(two, danger):
    sk = Skills(ok_arms=("follower_1",))
    a = flow(two, sk, lambda: ws(("soma_p", "S1")))
    a.start()
    a.tick(True, danger)
    a.tick(False, set())  # 손 감지가 안 돎
    assert sk.calls == [] and not two.busy()


def test_a_global_stop_ends_the_flow(two):
    sk = Skills(ok_arms=("follower_1",))
    a = flow(two, sk, lambda: ws(("soma_p", "S1")))
    a.start()
    two.stop_all()
    said = a.tick(True, set())
    assert not a.active and "조립을 멈췄어요" in said[0] and sk.calls == []


def test_hand_leaving_the_band_stops_that_arm_and_it_retries_after_release(two):
    sk = Skills(ok_arms=("follower_1",))
    a = flow(two, sk, lambda: ws(("soma_p", "S1")))
    a.start()
    a.tick(True, set())
    settle(a, two)
    sk.give = lambda arm, hand, hand_ok: ("HOLD", "ESTOP", {"hand_gone": "받을 손이 빠짐"})
    a.seen["views"] = [dict(LEFT_HAND)]
    a.tick(True, set())
    said = settle(a, two)
    assert "손이 놓을 곳에서 벗어나서 팔 1을 세웠어요" in said[0]
    assert "(받을 손이 빠짐)" in said[0]  # 정확한 이유도 기록에 남긴다 (12/14 7판)
    assert "follower_1" in two.arm_stops and a.holding  # 쥔 채
    a.tick(True, set())
    assert sk.calls[-1][0] == "give" and len(sk.calls) == 2  # 세운 팔로는 안 감
    assert two.release_arm("follower_1").ok
    sk.give = lambda arm, hand, hand_ok: ("SUCCESS", None, {})
    a.tick(True, set())
    assert len(sk.calls) == 3 and sk.calls[-1][0] == "give"


def test_a_failed_hand_over_waits_for_the_hand_to_leave_first(two):
    sk = Skills(ok_arms=("follower_1",))
    a = flow(two, sk, lambda: ws(("soma_p", "S1")))
    a.start()
    a.tick(True, set())
    settle(a, two)
    sk.give = lambda arm, hand, hand_ok: ("FAILED", "OUT_OF_REACH", {"reason": "IK"})
    a.seen["views"] = [dict(LEFT_HAND)]
    a.tick(True, set())
    said = settle(a, two)
    assert "손 위로 가지 못했어요" in said[0] and len(sk.calls) == 2
    a.tick(True, set())
    assert len(sk.calls) == 2  # 같은 손에 바로 다시 가지 않는다
    a.seen["views"] = []
    a.tick(True, set())
    a.seen["views"] = [dict(LEFT_HAND)]
    a.tick(True, set())
    assert len(sk.calls) == 3


def test_hand_ok_follows_the_band_hand_on_that_side():
    a = flow(None, Skills(), lambda: None)
    a.seen["views"] = [dict(LEFT_HAND, still=False)]
    assert a.hand_ok("follower_1") == ""  # 받는 중에 손이 조금 움직여도 된다
    assert a.hand_ok("follower_2") != ""
    a.seen["views"] = None
    assert a.hand_ok("follower_1") == "손 위치를 모름"


def test_hand_ok_needs_the_hand_near_the_release_point():
    """Codex F2: 같은 쪽 띠라도 놓을 곳에서 release_near_mm(40) 넘게 벗어나면 놓지 않는다."""
    a = flow(None, Skills(), lambda: None)
    a.seen["views"] = [dict(LEFT_HAND, x_mm=150.0, still=False)]  # 놓을 곳 (120, 187) 에서 30mm
    assert a.hand_ok("follower_1", (120.0, 187.0)) == ""
    a.seen["views"] = [dict(LEFT_HAND, x_mm=250.0, still=False)]  # 130mm — 띠 왼쪽이지만 멂
    assert a.hand_ok("follower_1", (120.0, 187.0)) == "받을 손이 놓을 곳에서 벗어남"


def test_give_passes_a_hand_check_tied_to_the_release_point(two):
    sk = Skills(ok_arms=("follower_1",))
    got = {}
    sk.give = lambda arm, hand, hand_ok: (got.setdefault("ok", hand_ok), ("SUCCESS", None, {}))[1]
    a = flow(two, sk, lambda: ws(("soma_p", "S1")))
    a.start()
    a.tick(True, set())
    settle(a, two)
    a.seen["views"] = [dict(LEFT_HAND)]
    a.tick(True, set())
    settle(a, two)
    a.seen["views"] = [dict(LEFT_HAND, x_mm=250.0)]  # 손이 놓을 곳에서 멀어짐
    assert got["ok"]() == "받을 손이 놓을 곳에서 벗어남"


def test_hand_gone_and_a_failed_single_arm_stop_stops_everything(two, monkeypatch):
    """Codex F3: 받을 손이 벗어나 팔 하나만 세우려다 실패하면 모두 세운다."""
    sk = Skills(ok_arms=("follower_1",))
    a = flow(two, sk, lambda: ws(("soma_p", "S1")))
    a.start()
    a.tick(True, set())
    settle(a, two)
    sk.give = lambda arm, hand, hand_ok: ("HOLD", "ESTOP", {"hand_gone": "받을 손이 빠짐"})
    a.seen["views"] = [dict(LEFT_HAND)]
    a.tick(True, set())
    assert wait_until(lambda: not two.busy())
    monkeypatch.setattr(two, "stop_arm", lambda arm, why="": False)
    said = a.tick(True, set())
    assert two.estop and not a.active and "모든 팔을 세우고 조립을 멈출게요" in said[0]


def test_a_missed_grasp_parks_the_arm_and_retries_after_release(two):
    """Codex F5: 못 쥐면 Skill 이 팔을 세운 채 끝난다 → 팔 하나 정지로 알리고, 풀린 뒤 다시."""
    sk = Skills(ok_arms=("follower_1",))
    n = {"i": 0}

    def pick(arm, obj):
        n["i"] += 1
        return ("FAILED", "GRASP_FAILED", {"run_status": "MISSED"}) if n["i"] == 1 else "SUCCESS"

    sk.pick = pick
    a = flow(two, sk, lambda: ws(("soma_p", "S1")))
    a.start()
    a.tick(True, set())
    said = settle(a, two)
    assert "다시 집을게요" in said[0] and "follower_1" in two.arm_stops and not two.estop
    a.tick(True, set())
    assert len(sk.calls) == 1  # 세운 팔로는 다시 집지 않는다
    assert two.release_arm("follower_1").ok
    a.tick(True, set())
    assert len(sk.calls) == 2 and sk.calls[-1][0] == "pick"


@pytest.mark.parametrize(
    "obs", [{"run_status": "ESTOP"}, {"run_status": "FAILED"}, {"error": "통신"}]
)
def test_a_pick_the_skill_stopped_for_another_reason_stops_everything(two, obs):
    """Codex F5: 모터 · 범위 · 통신 때문에 Skill 이 팔을 세웠으면 모두 세우고 조립을 멈춘다."""
    sk = Skills(ok_arms=("follower_1",))
    sk.pick = lambda arm, obj: ("HOLD", "ESTOP", dict(obs, reason="과부하"))
    a = flow(two, sk, lambda: ws(("soma_p", "S1")))
    a.start()
    a.tick(True, set())
    said = settle(a, two)
    assert two.estop and not a.active and "모든 팔을 세우고 조립을 멈출게요" in said[0]
    # 12/15: 정지를 풀면 두뇌가 "이어서 할까요?" 를 묻게 적어 둔다. 다시 시작하면 지운다
    assert a.paused and "풀면 이어서 할지 여쭐게요" in said[0]
    two.release_all()
    a.start()
    assert not a.paused
    assert a.fails == {} and len(sk.calls) == 1


@pytest.mark.parametrize(
    "obs", [{"run_status": "ESTOP"}, {"run_status": "FAILED"}, {"error": "통신"}]
)
def test_keep_going_a_stopped_pick_stops_only_that_arm_and_goes_on(two, obs):
    """12/16 사용자 (정지는 Pico): 그 팔만 세운다 → 풀리면 대기 자리로, 조각은 실패 1번."""
    sk = Skills(ok_arms=("follower_1",))
    sk.pick = lambda arm, obj: ("HOLD", "ESTOP", dict(obs, reason="과부하"))
    a = flow(two, sk, lambda: ws(("soma_p", "S1")))
    a.keep_going = True
    a.start()
    a.tick(True, set())
    said = settle(a, two)
    assert not two.estop and a.active and not a.paused
    assert "follower_1" in two.arm_stops and "follower_1" in a.astray
    assert a.fails == {"soma_p": 1} and "모든 팔" not in " ".join(said)


def test_keep_going_a_stopped_give_stops_only_that_arm(two):
    sk = Skills(ok_arms=("follower_1",))
    a = flow(two, sk, lambda: ws(("soma_p", "S1")))
    a.keep_going = True
    a.start()
    a.tick(True, set())
    settle(a, two)
    sk.give = lambda arm, hand, hand_ok: ("HOLD", "ESTOP", {"run_status": "ESTOP"})
    a.seen["views"] = [dict(LEFT_HAND)]
    a.tick(True, set())
    said = settle(a, two)
    assert not two.estop and a.active and "follower_1" in two.arm_stops, said
    assert "follower_1" in a.astray and "대기 자리로 돌리고 이어 갈게요" in said[0]


def test_keep_going_a_failed_single_arm_stop_still_stops_everything(two, monkeypatch):
    """정지 명령 자체가 실패 (통신) 하면 예전처럼 모두 세운다."""
    sk = Skills(ok_arms=("follower_1",))
    sk.pick = lambda arm, obj: ("HOLD", "ESTOP", {"run_status": "ESTOP"})
    a = flow(two, sk, lambda: ws(("soma_p", "S1")))
    a.keep_going = True
    a.start()
    a.tick(True, set())
    assert wait_until(lambda: not two.busy())
    monkeypatch.setattr(two, "stop_arm", lambda arm, why="": False)
    said = a.tick(True, set())
    assert two.estop and not a.active and "모든 팔을 세우고" in said[0]


@pytest.mark.parametrize("keep_going", [False, True])
def test_keep_going_tries_another_piece_before_the_missed_one(two, keep_going):
    """12/16 사용자: 못 집은 조각은 뒤로 미루고 다른 조각부터."""
    sk = Skills(ok_arms=("follower_1",))
    n = {"i": 0}

    def pick(arm, obj):
        n["i"] += 1
        return ("FAILED", "GRASP_FAILED", {"run_status": "MISSED"}) if n["i"] == 1 else "SUCCESS"

    sk.pick = pick
    a = flow(two, sk, lambda: ws(("soma_p", "S1"), ("soma_t", "S2")))
    a.keep_going = keep_going
    a.start()
    a.tick(True, set())
    settle(a, two)
    assert two.release_arm("follower_1").ok
    a.tick(True, set())
    first, again = sk.calls[0][2], sk.calls[1][2]
    assert first == "soma_p" and again == ("soma_t" if keep_going else "soma_p")


def test_a_released_piece_counts_even_if_backing_off_stops(two):
    """Codex F6: 집게를 연 뒤(released) 물러나다 멈춰도 조각은 건넨 것이다."""
    sk = Skills(ok_arms=("follower_1",))
    a = flow(two, sk, lambda: ws(("soma_p", "S1"), ("soma_t", "S2")))
    a.start()
    a.tick(True, set())
    settle(a, two)
    sk.give = lambda arm, hand, hand_ok: (
        "HOLD",
        "ESTOP",
        {"released": True, "run_status": "ESTOP"},
    )
    a.seen["views"] = [dict(LEFT_HAND)]
    a.tick(True, set())
    said = settle(a, two)
    assert a.placed == ["soma_p"] and a.holding == {} and "P 조각을 놓았어요" in said[0]
    assert two.estop and "물러나다가" in said[1]  # 모터 등 — 모두 세움


def test_a_released_piece_stopped_by_a_hand_counts_without_stopping_everything(two):
    sk = Skills(ok_arms=("follower_1",))
    a = flow(two, sk, lambda: ws(("soma_p", "S1")))
    a.start()
    a.tick(True, set())
    settle(a, two)
    sk.go.clear()
    sk.give = lambda arm, hand, hand_ok: (
        "HOLD",
        "ESTOP",
        {"released": True, "run_status": "ESTOP"},
    )
    a.seen["views"] = [dict(LEFT_HAND)]
    a.tick(True, set())
    assert two.stop_arm("follower_1", "로봇 구역 손")  # 물러나는 중에 두뇌가 세움
    sk.go.set()
    said = settle(a, two)
    assert a.placed == ["soma_p"] and "P 조각을 놓았어요" in said[0] and not two.estop


def test_a_finished_pick_keeps_its_arm_reserved_until_tick_sees_it(two):
    """Codex F9: 집기가 끝났지만 tick 전 — 쥔 팔을 음성 작업에 주지 않는다."""
    sk = Skills(ok_arms=("follower_1",))
    a = flow(two, sk, lambda: ws(("soma_p", "S1")))
    a.start()
    a.tick(True, set())
    assert wait_until(lambda: not two.busy())
    assert a.holding == {} and "follower_1" in a.holding_arms()
    a.tick(True, set())
    assert a.holding_arms() == {"follower_1"}


def test_gives_only_the_piece_that_comes_next(two):
    """Codex F10: 두 팔이 쥔 조각 중 순서상 다음인 조각만 건넨다."""
    sk = Skills()
    a = flow(two, sk, lambda: ws())
    order = {(): {"soma_l": 1}, ("soma_l",): {"soma_p": 1}}
    a.next_pieces = lambda seq: order.get(tuple(seq), {})
    a.active = True
    a.holding = {"follower_1": ("soma_p", "soma_p_0"), "follower_2": ("soma_l", "soma_l_0")}
    a.order = ["soma_l", "soma_p"]  # L 을 먼저 집었다
    a.seen["views"] = [dict(LEFT_HAND)]  # 팔 1 쪽 (P) 에 손
    said = a.tick(True, set())
    assert sk.calls == [] and "L 조각부터 받아 주세요" in said[0] and "오른쪽" in said[0]
    assert a.tick(True, set()) == []  # 되풀이하지 않는다
    a.seen["views"] = [dict(LEFT_HAND, x_mm=450.0, arm="follower_2")]
    a.tick(True, set())
    assert sk.calls[-1][:2] == ("give", "follower_2")


def test_only_one_give_at_a_time_in_pick_order(two):
    """Codex F10 재검토: 양쪽에 멈춘 손이 있어도 먼저 집은 조각부터 하나씩 건넨다."""
    sk = Skills()
    a = flow(two, sk, lambda: ws())
    a.active = True
    a.holding = {"follower_1": ("soma_p", "soma_p_0"), "follower_2": ("soma_l", "soma_l_0")}
    a.order = ["soma_l", "soma_p"]
    right = dict(LEFT_HAND, x_mm=450.0, arm="follower_2")
    a.seen["views"] = [dict(LEFT_HAND), right]  # 두 쪽 다 멈춘 손 (둘 다 next_pieces 후보)
    sk.go.clear()
    a.tick(True, set())
    assert [c[:2] for c in sk.calls] == [("give", "follower_2")]  # L 먼저, 하나만
    a.tick(True, set())
    assert len(sk.calls) == 1  # 건네는 중에는 다른 쪽을 시작하지 않는다
    sk.go.set()
    settle(a, two)
    assert a.placed == ["soma_l"] and sk.calls[-1][:2] == ("give", "follower_1")


def test_a_global_stop_released_before_tick_still_ends_the_flow(two):
    """Codex 재검토 NEW: 모두 정지 뒤 tick 전에 화면에서 풀어도 "조립 시작" 전에는 안 움직인다."""
    sk = Skills(ok_arms=("follower_1",))
    sk.pick = lambda arm, obj: ("HOLD", "ESTOP", {}) if len(sk.calls) == 1 else "SUCCESS"
    a = flow(two, sk, lambda: ws(("soma_p", "S1"), ("soma_t", "S2")))
    a.start()
    sk.go.clear()
    a.tick(True, set())
    two.stop_all()
    sk.go.set()
    assert wait_until(lambda: not two.busy())
    assert two.release_all().ok and not two.estop
    said = a.tick(True, set())
    assert not a.active and "조립을 멈췄어요" in said[-1] and len(sk.calls) == 1
    a.start()
    a.tick(True, set())
    assert len(sk.calls) == 2  # 다시 시작하면 움직인다


def test_a_stop_and_release_between_tick_and_job_start_does_not_start_a_job(two):
    """Codex 3차 NEW-A: tick 이 본 뒤 작업 등록 전에 모두 정지 · 풀기가 끝나도 시작하지 않는다."""
    sk = Skills(ok_arms=("follower_1",))
    flip = {}

    def world_state():
        if flip.pop("once", False):  # 다음 조각을 고르는 동안 정지 → 화면에서 풂
            two.stop_all()
            assert two.release_all().ok
        return ws(("soma_p", "S1"))

    a = flow(two, sk, world_state)
    a.start()
    flip["once"] = True
    a.tick(True, set())  # tick 첫 정지 검사는 지난 뒤 — 작업 등록 직전 검사가 막아야 한다
    assert sk.calls == [] and not two.busy() and two.stop_seq != a.stop_seq
    said = a.tick(True, set())
    assert not a.active and "조립을 멈췄어요" in said[-1]


def test_released_while_the_hand_left_counts_and_parks_only_that_arm(two):
    sk = Skills(ok_arms=("follower_1",))
    a = flow(two, sk, lambda: ws(("soma_p", "S1"), ("soma_t", "S2")))
    a.start()
    a.tick(True, set())
    settle(a, two)
    sk.give = lambda arm, hand, hand_ok: (
        "HOLD",
        "ESTOP",
        {"released": True, "hand_gone": "받을 손이 빠짐", "run_status": "ESTOP"},
    )
    a.seen["views"] = [dict(LEFT_HAND)]
    a.tick(True, set())
    said = settle(a, two)
    assert a.placed == ["soma_p"] and "조각을 확인해 주세요" in said[0]
    assert "(받을 손이 빠짐)" in said[0]  # 여는 중 멈춤도 정확한 이유를 남긴다 (Codex 12/14 F8)
    assert "follower_1" in two.arm_stops and not two.estop


def test_restart_forgets_left_out_pieces(two):
    """Codex F11: 다시 시작하면 뺀 조각 · 실패 횟수를 잊는다 (사람이 다시 놓았을 수 있다)."""
    a = flow(two, Skills(), lambda: ws(("soma_p", "S1")))
    a.excluded, a.fails = {"soma_p"}, {"soma_p": 2}
    a.start()
    assert a.excluded == set() and a.fails == {}


# ---------------- 접힌 팔은 펴기부터 (R3 · WBS R.3, 12/09) ----------------
FOLDED_TIP = {"follower_1": {"tip_mm": [161.0, 470.0, 80.0]}}
OUTSIDE = ("FAILED", "OUT_OF_REACH", {"stage": "plan", "start_outside": FOLDED_TIP})


def folded_once(sk):
    """첫 집기만 팔 자세 때문에 계획에서 멈춘다 (접힌 팔). 편 뒤에는 집는다."""
    n = {"pick": 0}

    def pick(arm, obj):
        n["pick"] += 1
        return OUTSIDE if n["pick"] == 1 else "SUCCESS"

    sk.pick = pick


def fresh(*pieces):
    """지금 찍힌 화면 (편 뒤 화면만 쓰는 검사를 지나게). Windows time.time() 눈금(약 16ms)보다
    늦게 찍히도록 조금 기다린다."""
    time.sleep(0.03)
    return dict(ws(*pieces), timestamp=time.time())


def test_a_folded_arm_unfolds_then_picks_without_counting_a_failure(two):
    sk = Skills(ok_arms=("follower_1",))
    folded_once(sk)
    a = flow(two, sk, lambda: fresh(("soma_p", "S1")))
    seen = []

    def unfold(r, arms, w, cancelled):
        seen.append((r.failure_code, sorted(arms), w["valid"]))
        return True

    a.unfold = unfold
    a.start()
    a.tick(True, set())
    said = settle(a, two)  # 폈다 → 이 tick 에서 새 작업대 · Gate 로 다시 골라 집기 시작
    assert said == [] and a.fails == {} and len(sk.calls) == 2
    said = settle(a, two)
    assert "들고 있어요" in said[0]
    assert seen == [("OUT_OF_REACH", ["follower_1"], True)]
    assert a.fails == {} and a.excluded == set() and a.unpickable == {}
    assert a.holding["follower_1"][0] == "soma_p"


def test_after_unfolding_the_pick_is_gated_again_with_a_new_table(two):
    """편 뒤 바로 옛 좌표로 집지 않는다 — 다음 tick 의 작업대 · 조각별 Gate 로 다시 고른다."""
    sk = Skills(ok_arms=("follower_1",))
    folded_once(sk)
    world = {"ws": ws(("soma_p", "S1"))}
    gated = []

    def gate(oid, w):
        gated.append(oid)
        return None

    a = flow(two, sk, lambda: world["ws"], gate=gate)
    a.unfold = lambda r, arms, w, cancelled: True
    a.start()
    a.tick(True, set())
    settle(a, two)  # 폈다 — 편 뒤 화면을 기다림
    world["ws"] = fresh(("soma_t", "S2"))  # 펴는 사이 사람이 P 를 가져가고 T 를 놓음
    settle(a, two)
    settle(a, two)
    assert [c[2] for c in sk.calls] == ["soma_p", "soma_t"] and gated == ["soma_p_0", "soma_t_0"]


def test_after_unfolding_a_frame_taken_before_the_unfold_ended_is_not_used(two):
    """편 것이 끝나기 전에 찍힌 화면(캐시)으로는 고르지 않는다 — 그 뒤 화면이 와야 집는다
    (Codex R3-F3 재검토)."""
    sk = Skills(ok_arms=("follower_1",))
    folded_once(sk)
    old = fresh(("soma_p", "S1"))  # 펴기 전에 찍힌 화면
    world = {"ws": old}
    a = flow(two, sk, lambda: world["ws"])
    a.unfold = lambda r, arms, w, cancelled: True
    a.start()
    a.tick(True, set())
    said = settle(a, two)
    said += settle(a, two)
    said += settle(a, two)
    assert len(sk.calls) == 1 and said == [] and a.fails == {}  # 말없이 기다림
    world["ws"] = fresh(("soma_p", "S1"))  # 편 뒤 새 화면
    settle(a, two)
    assert len(sk.calls) == 2 and a.unfolded_at == {}


def test_an_arm_that_moved_but_was_not_confirmed_after_unfolding_stops_everything(two):
    """펴기 명령은 다 갔는데 도착 · 관절 확인을 못 함 (run_status DONE) — 팔 자리를 모른다."""
    sk = Skills(ok_arms=("follower_1",))
    folded_once(sk)
    a = flow(two, sk, lambda: ws(("soma_p", "S1")))
    t = time.time()
    obs = {"unfold": True, "run_status": "DONE", "reason": "끝난 뒤 관절 읽기 실패"}
    a.unfold = lambda r, arms, w, cancelled: SkillResult("HOLD", "STATE_INVALID", obs, t, t)
    a.start()
    a.tick(True, set())
    said = settle(a, two)
    assert "펴다가 멈췄어요" in said[0] and not a.active and two.estop


def test_an_arm_stop_right_after_unfolding_keeps_the_unfold_time(two):
    """편 직후 그 팔에 손 정지가 걸려도 편 시각을 적는다 — 풀린 뒤에도 편 뒤 화면으로만 고른다
    (Codex R3-F3 마지막 리뷰)."""
    sk = Skills(ok_arms=("follower_1",))
    folded_once(sk)
    world = {"ws": fresh(("soma_p", "S1"))}  # 펴기 전에 찍힌 화면
    a = flow(two, sk, lambda: world["ws"])

    def unfold(r, arms, w, cancelled):
        two.stop_arm("follower_1", "손")
        return True

    a.unfold = unfold
    a.start()
    a.tick(True, set())
    settle(a, two)
    assert "follower_1" in a.unfolded_at
    assert two.release_arm("follower_1").ok
    settle(a, two)
    settle(a, two)
    assert len(sk.calls) == 1  # 옛 화면으로는 안 집음
    world["ws"] = fresh(("soma_p", "S1"))
    settle(a, two)
    assert len(sk.calls) == 2


def test_an_arm_stop_does_not_hide_an_unconfirmed_unfold(two):
    """펴기 명령이 다 간 뒤 그 팔에 손 정지가 같이 걸려도, 도착 확인을 못 했으면 조립 전체를
    세운다 (Codex R3-F5 재검토)."""
    sk = Skills(ok_arms=("follower_1",))
    folded_once(sk)
    a = flow(two, sk, lambda: ws(("soma_p", "S1")))
    t = time.time()
    obs = {"unfold": True, "run_status": "DONE", "reason": "끝난 뒤 관절 읽기 실패"}

    def unfold(r, arms, w, cancelled):
        two.stop_arm("follower_1", "손")  # 그 팔만 손 정지
        return SkillResult("HOLD", "STATE_INVALID", obs, t, t)

    a.unfold = unfold
    a.start()
    a.tick(True, set())
    said = settle(a, two)
    assert said and "펴다가 멈췄어요" in said[0] and not a.active and two.estop


def test_unknown_table_height_while_unfolding_retries_without_leaving_the_arm(two):
    """작업대 높이를 잠깐 몰라 못 폈으면(팔 안 움직임) 그 팔을 빼지 않고 다음 tick 에 다시 한다."""
    sk = Skills(ok_arms=("follower_1",))
    sk.pick = lambda arm, obj: OUTSIDE
    a = flow(two, sk, lambda: ws(("soma_p", "S1")))
    t = time.time()
    no = SkillResult(
        "HOLD", "STATE_INVALID", {"unfold": True, "reason": "작업대 높이를 몰라"}, t, t
    )
    a.unfold = lambda r, arms, w, cancelled: no
    a.start()
    a.tick(True, set())
    said = settle(a, two)
    assert said == []
    assert a.unfold_failed == {} and a.fails == {} and a.active
    settle(a, two)
    assert len(sk.calls) >= 2


def test_without_unfolding_the_old_failure_count_stays(two):
    """펼 것이 아니면(False — 대기 자세 없음 등) 예전처럼 못 집은 것으로 센다."""
    sk = Skills(ok_arms=("follower_1",))
    folded_once(sk)
    a = flow(two, sk, lambda: ws(("soma_p", "S1")))
    a.unfold = lambda r, arms, w, cancelled: False
    a.start()
    a.tick(True, set())
    said = settle(a, two)
    assert "다시 집을게요" in said[0] and a.fails == {"soma_p": 1}  # tick 이 곧 다시 집는다


def test_an_arm_that_cannot_unfold_is_left_until_restart(two):
    """펴는 길이 안 서면(팔 안 움직임) 조각 실패로 세지 않고, 다시 시작할 때까지 그 팔을 안 쓴다."""
    sk = Skills(ok_arms=("follower_1",))
    folded_once(sk)
    a = flow(two, sk, lambda: ws(("soma_p", "S1")))
    t = time.time()
    no = SkillResult("FAILED", "OUT_OF_REACH",
                     {"unfold": True, "reason": "팔을 펴지 못했어요: 길이 막힘"}, t, t)  # fmt: skip
    a.unfold = lambda r, arms, w, cancelled: no
    a.start()
    a.tick(True, set())
    said = settle(a, two)
    assert "팔 1을 펴지 못해" in said[0] and "길이 막힘" in said[0]
    assert a.fails == {} and a.excluded == set() and a.active
    settle(a, two)
    assert len(sk.calls) == 1  # 그 팔로 다시 집지 않는다
    a.start()  # 사람이 팔을 옮기고 다시 시작
    assert a.unfold_failed == {}


def test_an_arm_that_stops_while_unfolding_stops_everything(two):
    sk = Skills(ok_arms=("follower_1",))
    folded_once(sk)
    a = flow(two, sk, lambda: ws(("soma_p", "S1")))
    t = time.time()
    obs = {"unfold": True, "run_status": "STOPPED", "reason": "도착 확인 실패"}
    no = SkillResult("HOLD", "STATE_INVALID", obs, t, t)
    a.unfold = lambda r, arms, w, cancelled: no
    a.start()
    a.tick(True, set())
    said = settle(a, two)
    assert "펴다가 멈췄어요" in said[0] and not a.active and two.estop


def test_says_done_after_the_seventh_piece(two):
    sk = Skills(ok_arms=("follower_1",))
    a = flow(two, sk, lambda: ws())
    a.placed = [p for p in COUNTS if p != "soma_b"]
    a.holding = {"follower_1": ("soma_b", "soma_b_0")}
    a.active = True
    a.seen["views"] = [dict(LEFT_HAND)]
    a.tick(True, set())
    said = settle(a, two)
    assert a.placed[-1] == "soma_b" and said[-1] == "조각을 다 건넸어요."
    assert not a.active


# ---------------- 두뇌 연결 ----------------
@pytest.fixture
def b2(two, world, clock, said):
    b = make(two, world, clock, said)
    sk = Skills(ok_arms=("follower_1",))
    a = b.attach_assembly(sk.make, SETTINGS, STORAGE)
    a.next_pieces = next_pieces
    world.ws = ws(("soma_p", "S1"), ("soma_t", "S2"))
    b.skills = sk
    return b


def start_voice(b, clock, answer="응"):
    """ "조립 시작" → "조각 전달을 시작할까요?" (F3) → 대답. 대답의 hear() 결과를 돌려준다."""
    assert voice(b, "조립 시작", clock) == "assembly"
    assert b.question is not None and b.question["kind"] == "asm_start", b.question
    return voice(b, answer, clock)


def test_start_assembly_by_voice_asks_first_then_yes_starts(b2, two, clock, said):
    """F3: 새 조립은 "조각 전달을 시작할까요?" 를 묻고, "응" 이면 로봇이 첫 조각부터 집는다."""
    assert voice(b2, "조립 시작", clock) == "assembly"
    assert not b2.assembly.active and said[-1] == br.START_ASK
    b2.tick()
    assert b2.skills.calls == []  # 대답 전에는 움직이지 않는다
    assert voice(b2, "응", clock) == "answer"
    assert b2.question is None and b2.assembly.active and "조립 시작할게요" in said[-1]
    assert b2.log.events()[-1]["res"] == "OK"
    b2.tick()
    assert wait_until(lambda: b2.skills.calls)
    assert any("조립 soma_p_0 건네기" in s["t"] for s in b2.log.steps() if s["k"] == "gate")


def test_cube_progress_reports_only_the_decision(b2, said, monkeypatch):
    a = b2.assembly
    a.start()
    monkeypatch.setattr(
        a,
        "tick",
        lambda *args: ["기다릴게요. 조각 위치가 불확실해요. 다시 읽고 다음 조각을 고를게요."],
    )
    monkeypatch.setattr(
        a,
        "take_ask",
        lambda: {
            "kind": "cube",
            "piece": "",
            "prompt": "조각 자리를 확실히 못 읽었어요. 이어서 드릴까요?",
        },
    )
    b2.tick()
    prompt = "큐브에 놓은 자리는 건너뛰고 다음 조각을 드릴까요?"
    assert said == [prompt]
    assert b2.question["prompt"] == prompt


def test_recovered_reading_clears_the_pending_assembly_question(b2, two, clock):
    a = b2.assembly
    a.start()
    a.cube_held = "unsure"
    prompt = "큐브에 놓은 자리는 건너뛰고 다음 조각을 드릴까요?"
    a.ask = {"kind": "cube", "piece": "", "prompt": prompt}
    a.take_ask()
    b2.question = b2._new_q("assembly", prompt, piece="")

    b2.eyes([], t=clock.t)
    b2.tick()

    assert a.cube_held is None and b2.question is None and a.asking is None
    assert wait_until(lambda: bool(b2.skills.calls))


def test_start_assembly_refused_without_hand_detection(b2, clock, said):
    clock.t += 4.5
    assert voice(b2, "조립 시작", clock) == "assembly"
    assert not b2.assembly.active and "손 감지" in said[-1]


# ---------- F3: 사람이 첫 조각을 놓고 시작 (12/10 사용자 결정) ----------
@pytest.mark.parametrize(
    "answer", ["내가 할게", "아니", "아니 내가 가져올래", "제가 먼저 놓을게요"]
)
def test_f3_person_first_waits_for_the_first_piece_then_gives_the_next(
    b2, world, clock, said, answer
):
    """ "내가 할게" · "아니" → 팔은 사람이 첫 조각을 가져갈 때까지 움직이지 않고, 가져간 조각을
    쓴 것으로 본 뒤 남은 조각으로 다음 조각을 집는다. 두 번째 조각은 다시 묻지 않는다."""
    assert start_voice(b2, clock, answer) == "answer"
    assert b2.assembly.active and b2.assembly.person_first and "직접 가져가" in said[-1]
    for _ in range(3):
        clock.t += 0.5
        b2.eyes([], t=clock.t)
        b2.tick()
    assert b2.skills.calls == []  # 첫 조각 전에는 펴지도 집지도 않는다
    world.ws = ws(("soma_t", "S2"))  # 사람이 S1 의 P 를 가져감
    b2._mark_used("soma_p", None, "storage", slot="S1")
    b2.tick()
    assert any("P 조각을 가져가셨네요" in s for s in said), said
    assert wait_until(lambda: b2.skills.calls)
    assert any("조립 soma_t_0 건네기" in s["t"] for s in b2.log.steps() if s["k"] == "gate")
    assert b2.question is None and not b2.assembly.person_first
    assert not any("맞나요" in s for s in said)


@pytest.mark.parametrize("answer", ["취소", "됐어", "하지마"])
def test_f3_cancel_does_not_start(b2, clock, answer):
    assert start_voice(b2, clock, answer) == "answer"
    assert not b2.assembly.active and "시작하지 않을게요" in b2.said[-1]["text"]  # 화면 자막
    assert b2.log.events()[-1]["res"] == "CANCEL"
    b2.tick()
    assert b2.skills.calls == []


def test_f3_yes_after_a_stop_does_not_start(b2, two, clock):
    """묻는 사이 정지(■ · 손 · 감시기) · 풀기가 있었으면 옛 "응" 으로 조립을 시작하지 않는다."""
    voice(b2, "조립 시작", clock)
    two.stop_all()
    assert two.release_all().ok
    assert voice(b2, "응", clock) != "answer"  # 질문이 버려져 "응" 은 새 말이 된다
    assert not b2.assembly.active
    assert b2.question is None or b2.question["kind"] != "asm_start"
    assert any("정지가 있어서 앞의 제안은 취소" in x["text"] for x in b2.said)


def test_f3_resumed_assembly_does_not_ask(b2, clock, said):
    """이어 하는 조립(건넨 조각이 있음)은 묻지 않고 바로 이어 간다."""
    b2.assembly.placed = ["soma_l"]
    assert voice(b2, "조립 시작", clock) == "assembly"
    assert b2.question is None and b2.assembly.active and "이어서" in said[-1]


def test_f3_start_question_is_voice_only(b2, clock):
    voice(b2, "조립 시작", clock)
    assert b2.snapshot()["question"]["voice_only"] is True


@pytest.mark.parametrize(
    ("text", "want"),
    [("응", "robot"), ("네", "robot"), ("시작해 줘", "robot"), ("내가 할게", "person"),
     ("아니", "person"), ("아니요, 내가 가져올래", "person"), ("직접 할게", "person"),
     ("취소", "cancel"), ("아니 취소해", "cancel"), ("됐어", "cancel"),
     ("내가 할까?", None), ("T 조각 줘", None), ("조립 시작", None)],
)  # fmt: skip
def test_f3_start_reply(text, want):
    assert br.start_reply(text) == want


def test_screen_stop_ends_assembly(b2, two, clock):
    start_voice(b2, clock)
    b2.stop()
    assert not b2.assembly.active and two.estop


def test_voice_job_leaves_out_the_arm_holding_a_piece(b2, two, world, clock):
    b2.assembly.holding = {"follower_1": ("soma_p", "soma_p_0")}
    world.plan = dict(PLAN)
    voice(b2, ROBOT, clock)
    voice(b2, "응", clock)
    assert two.motion["arms"] == {"follower_2"}


def test_hand_detection_stopping_stops_assembly_jobs_too(b2, two, clock, said):
    b2.skills.go.clear()
    start_voice(b2, clock)
    b2.tick()
    assert two.busy_arms() == {"follower_1"}
    clock.t += 4.5
    b2.tick()
    assert two.estop and "손 감지가 멈춰서" in said[-2]
    assert not b2.assembly.active and "조립을 멈췄어요" in said[-1]
    b2.skills.go.set()


def test_assembly_arm_ignores_the_handover_slot_mark_but_not_a_robot_hand(b2, two, clock):
    b2.skills.go.clear()
    start_voice(b2, clock)
    b2.tick()
    clock.t += br.HAND_START_S + 0.1
    b2.moving_arms = lambda: {"follower_1"}
    near_h1 = {"x_mm": 80.0, "y_mm": 187.0, "zone": "handover_band", "arm": "follower_1",
               "handover_arm": "follower_1"}  # fmt: skip
    b2.judge_hands = lambda hands: [dict(near_h1)]
    b2.eyes([{"u": 1, "v": 1}], t=clock.t)
    assert two.arm_stops == {} and not two.estop  # 띠 위 손 (전달 칸 H1 근처) → 계속
    robot = dict(near_h1, y_mm=300.0, zone="robot", handover_arm=None)
    b2.judge_hands = lambda hands: [dict(robot)]
    b2.eyes([{"u": 1, "v": 1}], t=clock.t)
    assert "follower_1" in two.arm_stops and not two.estop
    b2.skills.go.set()


# ---------------- 두뇌: 팔 하나 정지 · 멈춘 손 ----------------
def test_right_after_start_only_the_near_reserved_arm_stops(two, world, clock, said):
    b = make(two, world, clock, said)
    b.judge_hands = lambda hands: [
        {"x_mm": 500.0, "y_mm": 300.0, "zone": "robot", "arm": "follower_2", "handover_arm": None}
    ]
    b.moving_arms = lambda: set()
    world.wait_cancel = True
    voice(b, ROBOT, clock)
    voice(b, "응", clock)  # 쉬는 두 팔을 다 잡은 작업이 막 시작함
    b.eyes([{"u": 1, "v": 1}], t=clock.t)
    assert two.arm_stops.keys() == {"follower_2"} and not two.estop
    assert two.arms["follower_b"].stopped and not two.arms["follower_a"].stopped
    assert any("막 시작" in s["t"] for s in b.log.steps() if s["k"] == "see")
    b.stop()


def test_a_failed_single_arm_stop_stops_everything(b2, two, world, clock, monkeypatch):
    monkeypatch.setattr(two, "stop_arm", lambda arm, why="": False)
    world.wait_cancel = True
    voice(b2, ROBOT, clock)
    voice(b2, "응", clock)
    clock.t += br.HAND_START_S + 0.1
    b2.moving_arms = lambda: {"follower_1"}
    b2.judge_hands = lambda hands: [
        {"x_mm": 100.0, "y_mm": 300.0, "zone": "robot", "arm": "follower_1", "handover_arm": None}
    ]
    b2.eyes([{"u": 1, "v": 1}], t=clock.t)
    assert two.estop


def test_unknown_hand_positions_do_not_count_toward_release(two, clock, said, world):
    b = make(two, world, clock, said)
    assert two.stop_arm("follower_1", "시험")
    b.eyes([], t=clock.t)
    b.eyes([], t=clock.t)
    b.judge_hands = lambda hands: None
    b.eyes([{"u": 1, "v": 1}], t=clock.t)  # 손 위치를 모름 → 처음부터 다시 센다
    b.eyes([], t=clock.t)
    b.eyes([], t=clock.t)
    assert "follower_1" in two.arm_stops
    b.eyes([], t=clock.t)
    assert "follower_1" not in two.arm_stops
    assert any("정지 풀림" in s["t"] for s in b.log.steps() if s["k"] == "see")
    assert not any("정지를 풀었어요" in x for x in said)  # 두뇌가 세운 팔이 아니면 말하지 않음


def test_still_hand_after_half_a_second(b2, clock):
    view = {"x_mm": 120.0, "y_mm": 187.0, "zone": "handover_band", "arm": "follower_1",
            "handover_arm": None}  # fmt: skip
    b2.judge_hands = lambda hands: [dict(view)]
    flags = []
    for _ in range(7):
        b2.eyes([{"u": 1, "v": 1}], t=clock.t)
        flags.append(b2.hand_seen[1][0]["still"])
        clock.t += 0.1
    assert flags == [False] * 5 + [True] * 2  # 0.5초를 덮은 뒤부터 멈춘 손


def test_world_extras_shows_still_hands_stopped_arms_and_held_pieces(b2, two, clock):
    b2.judge_hands = lambda hands: [dict(LEFT_HAND)]
    for _ in range(7):
        b2.eyes([{"u": 1, "v": 1}], t=clock.t)
        clock.t += 0.1
    b2.assembly.holding = {"follower_1": ("soma_p", "soma_p_0")}
    assert two.stop_arm("follower_2", "시험")
    ex = runtime.world_extras(two, b2)
    assert ex["hands"][0]["still"] is True and ex["hands"][0]["zone"] == "handover_band"
    assert ex["robots"]["follower_1"]["holding"] == "soma_p_0"
    # 팔 하나 정지는 HOLD — ESTOP 이면 Gate 가 다른 팔 계획까지 막는다 (Codex F7)
    assert ex["robots"]["follower_2"]["state"] == "HOLD" and ex["estop"] is False


def test_runtime_attaches_the_assembly_from_repo_configs(two, world, clock, said):
    b = make(two, world, clock, said)
    runtime.attach_assembly(b)
    assert b.assembly is not None and b.assembly_error is None
    assert b.release_frames == 3 and b.still.window_s == 0.5
    # 조각 자세는 기본 자세 약속 — 7조각 모두 (flat_posture 는 V · T 만, Codex 재검토)
    from app.skills import pick_place as pk

    assert b.assembly.make_skill({}).posture is pk.canonical_posture


# ---------------- 두뇌: 명령 직전 손 확인 · Gate ----------------
def _arm1_job(two):
    out = {}

    def work(cancelled, arms):
        out["move"] = arms["follower_1"].move_joints([0.0] * 6, 10)
        t = time.time()
        return SkillResult("SUCCESS", None, {}, t, t)

    st, m = two.start_job("시험", work, pick=two.skill_arms, heartbeat_s=None, arms={"follower_1"})
    assert st == "STARTED"
    assert wait_until(lambda: m["done"])
    return out


def test_a_hand_seen_before_the_first_command_stops_that_arm_first(b2, two, clock, said):
    """Codex F4: 손 감지 사이에 나가는 첫 명령도 — 그 팔 가까이 로봇 구역 손이 이미 보였으면
    명령을 보내기 전에 그 팔만 세운다."""
    b2.moving_arms = lambda: set()
    b2.judge_hands = lambda hands: [
        {"x_mm": 100.0, "y_mm": 300.0, "zone": "robot", "arm": "follower_1", "handover_arm": None}
    ]
    b2.eyes([{"u": 1, "v": 1}], t=clock.t)  # 작업이 없을 때 본 손 — 아직 세울 팔 없음
    assert two.arm_stops == {}
    out = _arm1_job(two)
    assert out["move"] == "ESTOP" and "follower_1" in two.arm_stops and not two.estop
    assert two.arms["follower_a"].calls.count(("move_joints",)) == 1
    b2.tick()
    assert "손이 가까워서 팔 1을 멈췄어요" in " ".join(said)


def test_command_time_check_stops_everything_when_zones_are_unknown(b2, two, clock):
    b2.judge_hands = lambda hands: None  # 손은 보이는데 구역 판단이 없음
    b2.eyes([{"u": 1, "v": 1}], t=clock.t)
    out = _arm1_job(two)
    assert out["move"] == "ESTOP" and two.estop


def test_command_time_check_lets_a_far_hand_be(b2, two, clock):
    b2.moving_arms = lambda: set()
    b2.judge_hands = lambda hands: [
        {"x_mm": 500.0, "y_mm": 300.0, "zone": "robot", "arm": "follower_2", "handover_arm": None}
    ]
    b2.eyes([{"u": 1, "v": 1}], t=clock.t)
    assert _arm1_job(two)["move"] == "SUCCESS" and two.arm_stops == {} and not two.estop


def test_assembly_gate_ignores_what_sits_in_the_handover_slots(b2, world):
    """Codex F8: 건넴 띠 건네기는 전달 칸에 놓지 않는다 → 칸에 물건이 있어도 막지 않는다."""
    h1 = {"id": "H1", "zone": "handover", "center_mm": [60.0, 130.0, 0.0],
          "size_mm": [44.0, 44.0], "occupied_by": "soma_t_0"}  # fmt: skip
    world.ws = dict(ws(("soma_p", "S1")), slots={"H1": h1})
    world.reject_if = lambda w: w["slots"]["H1"]["occupied_by"] is not None
    assert b2._assembly_gate("soma_p_0", world.ws) is None
    assert world.ws["slots"]["H1"]["occupied_by"] == "soma_t_0"  # 원래 상태는 그대로


def test_a_single_arm_hold_does_not_make_the_gate_reject_other_plans():
    """Codex F7: 팔 하나 정지(HOLD)는 ESTOP 처럼 모든 계획을 막지 않는다."""
    from test_safety_gate import GIVE_BLUE, check
    from test_safety_gate import world as gate_world

    w = gate_world()
    w.robots["follower_2"].state = "HOLD"
    assert check(GIVE_BLUE, w).verdict == "OK"
    w.robots["follower_2"].state = "ESTOP"
    assert check(GIVE_BLUE, w).reason_code == "ESTOP"
