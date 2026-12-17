# ruff: noqa: F811, F401  (test_brain_v2 · test_assembly · test_next_piece 의 fixture 를 쓴다)
"""F4 막혔을 때 쥔 조각 되돌리기 — 조립 흐름 (app/core/assembly.py, 시나리오 표 B13).

계획: docs/plan/proposals/2026-12-09_scenario-1-2.md 1-3 F4 · 2-3 F4.
팔은 움직이지 않는다 (Skill 은 가짜, 허브는 mock 팔). Skill 쪽 계산은 test_put_back_skill.py.
"""

import threading
import time

from test_assembly import STORAGE, two
from test_brain_v2 import Clock, hub, wait_until
from test_next_piece import DropSkills, flow, settle

from app.core import grasp_config
from app.core.types import SkillResult

HOME_ONLY = grasp_config.GraspConfig(back_any_slot=False)  # 집은 칸에만 되돌림 (예전 규칙)

GEOM = {
    "q_grasp": [1.0] * 5,
    "q_above": [2.0] * 5,
    "q_lift": [3.0] * 5,
    "corners": [[0.0, 0.0, 0.0]],
}
BAD_HAND = {"x_mm": 150.0, "y_mm": 330.0, "zone": "robot", "arm": "follower_1",
            "handover_arm": None, "still": False}  # fmt: skip


def wss(*pieces, ts=1.0, valid=True, drop=()):
    """조각 (종류, 칸) 들 + 수납칸 S1~S7 (든 것) 이 보이는 World State. drop: 칸 정보에서 뺄 칸."""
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
    occ = {s: f"{c}_0" for c, s in pieces}
    slots = {
        sid: {
            "id": sid,
            "zone": "storage",
            "center_mm": [0.0, 0.0, 0.0],
            "size_mm": [50.0, 50.0],
            "occupied_by": occ.get(sid),
        }  # fmt: skip
        for sid in STORAGE
        if sid not in drop
    }
    safety = {"estop": False, "human_in_zone": False}
    return {"scene_id": "t", "timestamp": ts, "objects": objs, "slots": slots, "robots": {},
            "hands": [], "safety": safety, "valid": valid}  # fmt: skip


class BackSkills(DropSkills):
    """DropSkills + place_back (부른 기록 · 정한 결과)."""

    def __init__(self, ok_arms=("follower_1", "follower_2")):
        super().__init__(ok_arms)
        self.pick = lambda arm, obj: ("SUCCESS", None, {"held": dict(GEOM)})
        self.put = lambda arm, held, hand_ok: ("SUCCESS", None, {"stage": "run", "released": True})
        self.put_hand_oks: list = []
        self.put_at: list = []  # 다른 빈 칸이면 그 가운데, 집은 칸이면 None
        self.put_others: list = []  # place_back 에 넘긴 옆 물체 (물건 id)

    def make(self, arms):
        f = super().make(arms)
        box = self

        def place_back(arm, held, hand_ok=None, others=(), at_mm=None):
            box.put_at.append(at_mm)
            box.calls.append(("putback", arm, held))
            box.put_hand_oks.append(hand_ok)
            box.put_others.append(sorted(o.id for o in others))
            box.go.wait(3)
            t = time.time()
            st, code, obs = box.put(arm, held, hand_ok)
            return SkillResult(st, code, obs, t, t)

        f.place_back = place_back
        return f


def blocked_left(two, sk, ws_after=None, **kw):
    """팔 1 이 P (S1) 를 쥔 뒤 사람이 V 를 써서 P 가 순서에서 빠짐. 팔 2 는 확인 전 (못 집음).

    다음 후보 T 는 팔 1 수납칸 S2 에 보인다 → 막힘.
    """
    clock = Clock()
    used = {"v": []}
    a = flow(two, sk, wss(("soma_p", "S1"), ("soma_t", "S2")), clock, used=lambda: used["v"], **kw)
    table = {(): {"soma_p": 2, "soma_t": 1}, ("soma_v",): {"soma_t": 1}}
    a.next_pieces = lambda seq: dict(table.get(tuple(seq), {}))
    a.start()
    a.tick(True, set())
    settle(a, two)
    assert a.holding == {"follower_1": ("soma_p", "soma_p_0")}
    assert a.held_from == {"follower_1": "S1"} and a.held_geom["follower_1"] == GEOM
    used["v"] = ["soma_v"]  # 사람이 수납칸에서 V 를 가져다 씀 → P 는 지금 순서에 안 맞음
    a.seen["ws"] = ws_after if ws_after is not None else wss(("soma_t", "S2"), ts=2.0)
    fresh_in_worker(a)
    return a


def fresh_in_worker(a):
    """작업 스레드가 읽는 화면은 지금 찍은 것으로 (되돌리기 직전 새 화면 기다림, Codex F4-1).

    tick (시험 스레드) 은 seen["ws"] 그대로. a.stale_ws() 는 시각을 바꾸지 않은 원래 화면.
    """
    main = threading.current_thread()
    a.stale_ws = base = a.world_state

    def ws():
        w = base()
        if threading.current_thread() is not main and isinstance(w, dict):
            return {**w, "timestamp": time.time() + 0.001}
        return w

    a.world_state = ws
    a.fresh_wait_s = 0.3


def calls(sk, kind):
    return [c for c in sk.calls if c[0] == kind]


# ---------------- 완료 조건 1: 내려놓기 → 새 후보 집기 ----------------
def test_b13_a_held_piece_left_out_of_the_order_is_put_back_then_the_new_one_is_picked(two):
    sk = BackSkills(ok_arms=("follower_1",))
    a = blocked_left(two, sk)
    said = a.tick(True, set())
    assert wait_until(lambda: calls(sk, "putback"))  # 작업 스레드가 Skill 을 부를 때까지
    assert calls(sk, "putback") == [("putback", "follower_1", GEOM)]  # 집을 때 관절 그대로 넘김
    assert sk.put_others == [[]]  # 집을 때 그대로 있던 T 는 다시 보지 않는다
    assert "P 조각은 지금 순서에 안 맞아서 집은 자리에 되돌려 놓고 다음 조각을 집을게요." in said
    assert all("놓을 수 없어요" not in w for w in said)
    assert a.band_arms() == set()  # 되돌리는 팔은 두뇌 손 정지가 전달 칸 손 표시까지 본다
    said = settle(a, two)
    assert "P 조각을 집은 자리에 되돌려 놓았어요." in said
    assert a.holding == {} and a.held_from == {} and a.placed == []  # 건넨 것으로 세지 않음
    # 팔이 움직였다 — 그 전에 찍힌 화면으로는 집지 않고, 기다리는 말도 하지 않는다
    assert calls(sk, "pick")[-1][2] == "soma_p" and a.tick(True, set()) == []
    a.seen["ws"] = wss(("soma_p", "S1"), ("soma_t", "S2"), ts=time.time() + 1)
    a.tick(True, set())
    assert calls(sk, "pick")[-1][:3] == ("pick", "follower_1", "soma_t")  # 새 후보
    settle(a, two)
    assert a.holding == {"follower_1": ("soma_t", "soma_t_0")}


def test_b13_put_back_checks_robot_zone_hands_while_moving(two):
    sk = BackSkills(ok_arms=("follower_1",))
    a = blocked_left(two, sk)
    sk.go.clear()
    a.tick(True, set())
    assert wait_until(lambda: sk.put_hand_oks)
    hand_ok = sk.put_hand_oks[-1]
    assert hand_ok() == ""
    a.seen["views"] = [dict(BAD_HAND)]
    assert hand_ok() == "로봇 구역에 손이 보임"
    a.seen["views"] = None
    assert hand_ok() == "손 위치를 모름"
    a.seen["views"] = [dict(BAD_HAND, arm="follower_2")]
    assert hand_ok() == ""  # 다른 팔 가까이 손은 이 팔을 막지 않는다 (두뇌 손 정지가 본다)
    a.seen["views"] = []
    sk.go.set()
    settle(a, two)


def test_b13_not_blocked_when_the_other_arm_can_fetch(two):
    """다른 팔이 이어지는 조각을 집을 수 있으면 막힘이 아니다 — 되돌리지 않고 쥔 채 둔다."""
    sk = BackSkills()
    a = blocked_left(two, sk, ws_after=wss(("soma_t", "S5"), ts=2.0))
    said = a.tick(True, set())
    assert calls(sk, "putback") == []
    assert calls(sk, "pick")[-1][:3] == ("pick", "follower_2", "soma_t")
    assert any("들고 있는 P 조각은 지금 순서로는 놓을 수 없어요" in w for w in said)
    settle(a, two)


def test_b13_nothing_to_fetch_after_putting_back_keeps_holding(two):
    """되돌려도 집을 새 후보가 수납칸에 안 보이면 되돌리지 않는다."""
    sk = BackSkills(ok_arms=("follower_1",))
    a = blocked_left(two, sk, ws_after=wss(ts=2.0))
    said = a.tick(True, set())
    assert calls(sk, "putback") == []
    assert any("들고 있는 P 조각은 지금 순서로는 놓을 수 없어요" in w for w in said)


# ---------------- 완료 조건 2: 되돌릴 수 없으면 쥔 채 이유, 팔은 안 움직임 ----------------
def _refused(two, sk, ws_after=None, why="", setup=None):
    a = blocked_left(two, sk, ws_after=ws_after)
    a.rules = HOME_ONLY
    if setup is not None:
        setup(a)
    said = a.tick(True, set())
    assert calls(sk, "putback") == []  # 작업을 시작하지 않았다 — 팔은 안 움직인다
    assert not a.jobs and a.holding == {"follower_1": ("soma_p", "soma_p_0")}
    text = " ".join(said)
    assert "들고 있는 P 조각은 지금 순서로는 놓을 수 없어요" in text
    assert f"집은 자리에 되돌릴 수도 없어요 (P 조각: {why})." in text
    assert a.tick(True, set()) == []  # 같은 말을 되풀이하지 않는다
    return a


def test_b13_an_occupied_slot_keeps_the_piece_held(two):
    ws = wss(("soma_t", "S2"), ("soma_z", "S1"), ts=2.0)
    _refused(two, BackSkills(ok_arms=("follower_1",)), ws, "S1 칸이 비어 있지 않음")


def test_b13_a_slot_the_camera_does_not_report_is_not_trusted(two):
    ws = wss(("soma_t", "S2"), ts=2.0, drop=("S1",))
    _refused(two, BackSkills(ok_arms=("follower_1",)), ws, "칸 상태를 모름")


def test_b13_an_untrusted_world_state_does_not_put_back(two):
    sk = BackSkills(ok_arms=("follower_1",))
    a = blocked_left(two, sk, ws_after=wss(("soma_t", "S2"), ts=2.0, valid=False))
    a.tick(True, set())
    assert calls(sk, "putback") == [] and a.holding  # valid=False 로는 비었다고 보지 않는다


def test_b13_unknown_grasp_joints_keep_the_piece_held(two):
    def forget(a):
        a.held_geom["follower_1"] = {"q_grasp": [1.0] * 5, "corners": [[0.0, 0.0, 0.0]]}

    _refused(two, BackSkills(ok_arms=("follower_1",)), None, "집은 자세를 모름", forget)


def test_b13_a_hand_near_the_arm_keeps_the_piece_held(two):
    sk = BackSkills(ok_arms=("follower_1",))
    a = blocked_left(two, sk)
    a.tick(True, {"follower_1"})
    assert calls(sk, "putback") == [] and a.holding


def test_b13_a_refused_plan_says_why_and_does_not_retry(two):
    sk = BackSkills(ok_arms=("follower_1",))
    refused = {"stage": "plan", "reason": "길이 범위 밖"}
    sk.put = lambda arm, held, hand_ok: ("FAILED", "OUT_OF_REACH", refused)
    a = blocked_left(two, sk)
    a.tick(True, set())
    said = settle(a, two)
    assert any("P 조각을 집은 자리에 되돌리지 못해요 (OUT_OF_REACH · 길이 범위 밖)" in w
               for w in said)  # fmt: skip
    assert a.holding == {"follower_1": ("soma_p", "soma_p_0")} and not a.hub.estop
    a.tick(True, set())
    a.tick(True, set())
    assert len(calls(sk, "putback")) == 1  # 같은 조각은 다시 해 보지 않는다
    a.start()  # "조립 시작" 이면 다시 본다
    a.tick(True, set())
    assert wait_until(lambda: len(calls(sk, "putback")) == 2)
    settle(a, two)


def test_b13_a_stop_before_moving_keeps_holding_and_retries(two):
    sk = BackSkills(ok_arms=("follower_1",))
    sk.put = lambda arm, held, hand_ok: ("HOLD", "ESTOP", {"reason": "정지 — 실행 안 함"})
    a = blocked_left(two, sk)
    sk.go.clear()
    a.tick(True, set())
    assert two.stop_arm("follower_1", "손")  # 손 때문에 그 팔 하나만 섬 (움직이기 전)
    sk.go.set()
    said = settle(a, two)  # 정지는 두뇌가 말한다. 선 팔은 쓸 수 없어 쥔 채 기다린다는 말만
    assert len(calls(sk, "putback")) == 1
    assert any("들고 있는 P 조각은 지금 순서로는 놓을 수 없어요" in w for w in said)
    assert a.holding and a.active and "follower_1" not in a.no_back
    assert two.release_arm("follower_1")
    sk.put = lambda arm, held, hand_ok: ("SUCCESS", None, {"stage": "run", "released": True})
    a.tick(True, set())
    assert wait_until(lambda: len(calls(sk, "putback")) == 2)  # 풀린 뒤 다시 되돌린다
    settle(a, two)


def test_b13_stopping_on_the_way_stops_everything(two):
    sk = BackSkills(ok_arms=("follower_1",))
    gone = {"stage": "run", "hand_gone": "로봇 구역에 손이 보임"}
    sk.put = lambda arm, held, hand_ok: ("HOLD", "ESTOP", gone)
    a = blocked_left(two, sk)
    a.tick(True, set())
    said = settle(a, two)
    assert any("되돌리다가 팔 1이 멈췄어요" in w and "모든 팔을 세우고" in w for w in said)
    assert not a.active and two.estop
    assert a.holding == {"follower_1": ("soma_p", "soma_p_0")}  # 아직 쥔 것으로 둔다


def test_b13_released_then_stopped_counts_the_piece_as_back(two):
    sk = BackSkills(ok_arms=("follower_1",))
    back = {"stage": "run", "released": True}
    sk.put = lambda arm, held, hand_ok: ("HOLD", "STATE_INVALID", back)
    a = blocked_left(two, sk)
    a.tick(True, set())
    said = settle(a, two)
    assert any("놓고 돌아오다가 팔 1이 멈췄어요" in w for w in said)
    assert a.holding == {} and not a.active and two.estop


def test_b13_unknown_release_stops_everything_and_keeps_holding(two):
    sk = BackSkills(ok_arms=("follower_1",))
    unknown = {"stage": "run", "release_unknown": True}
    sk.put = lambda arm, held, hand_ok: ("HOLD", "ESTOP", unknown)
    a = blocked_left(two, sk)
    a.tick(True, set())
    said = settle(a, two)
    assert any("놓았는지 몰라요" in w for w in said) and not a.active and two.estop
    assert a.holding


def test_b13_put_back_waits_for_a_restart_after_a_global_stop(two):
    sk = BackSkills(ok_arms=("follower_1",))
    a = blocked_left(two, sk)
    two.stop_all()
    said = a.tick(True, set())
    assert calls(sk, "putback") == [] and not a.active
    assert any("정지가 있어서 조립을 멈췄어요" in w for w in said)


# ---------------- Codex 리뷰 (12/10 F4-1 · F4-4 · F4-5) 회귀 ----------------
def test_b13_the_slot_is_checked_again_on_a_new_frame_right_before_moving(two):
    """F4-1: tick 이 본 화면은 비었어도, 작업이 움직이기 직전 새 화면에서 칸이 찼으면 쥔 채 둔다."""
    sk = BackSkills(ok_arms=("follower_1",))
    a = blocked_left(two, sk)
    main = threading.current_thread()
    full = wss(("soma_t", "S2"), ("soma_z", "S1"), ts=time.time() + 100)
    tick_ws = a.world_state
    a.world_state = lambda: tick_ws() if threading.current_thread() is main else full
    a.tick(True, set())
    said = settle(a, two)
    assert calls(sk, "putback") == []  # Skill 을 부르지 않았다 — 팔은 안 움직인다
    assert a.holding == {"follower_1": ("soma_p", "soma_p_0")} and a.active
    assert any("움직이기 전에 다시 보니 S1 칸이 비어 있지 않음" in w for w in said)
    assert "follower_1" not in a.no_back  # 칸이 비면 다시 해 본다
    a.world_state = tick_ws
    a.tick(True, set())
    assert wait_until(lambda: len(calls(sk, "putback")) == 1)
    settle(a, two)


def test_b13_a_candidate_the_gate_refuses_does_not_free_the_arm(two):
    """F4-4: 되돌린 뒤 집을 후보가 Gate 에서 거절되면 되돌리지 않는다."""
    sk = BackSkills(ok_arms=("follower_1",))
    a = blocked_left(two, sk)
    a.gate = lambda oid, ws: "같은 조각이 둘 보여요" if oid == "soma_t_0" else None
    said = a.tick(True, set())
    assert calls(sk, "putback") == []
    assert any("들고 있는 P 조각은 지금 순서로는 놓을 수 없어요" in w for w in said)


def test_b13_a_still_band_hand_does_not_make_two_alternating_messages(two):
    """F4-5: 막혔을 때 띠에 멈춘 손이 있어도 말은 하나 — 되풀이하지 않는다."""
    from test_assembly import LEFT_HAND

    sk = BackSkills(ok_arms=("follower_1",))
    a = blocked_left(two, sk, ws_after=wss(("soma_t", "S2"), ("soma_z", "S1"), ts=2.0))
    a.rules = HOME_ONLY
    a.seen["views"] = [dict(LEFT_HAND)]
    first = a.tick(True, set())
    assert len(first) == 1 and "S1 칸이 비어 있지 않음" in first[0]
    assert a.tick(True, set()) == [] and a.tick(True, set()) == []


def test_b13_a_cached_frame_older_than_the_job_does_not_move_the_arm(two):
    """F4-1 재검토: 작업을 시작한 뒤 찍힌 화면이 안 오면 (캐시만 있음) 쥔 채 두고 다시 본다."""
    sk = BackSkills(ok_arms=("follower_1",))
    a = blocked_left(two, sk)
    a.world_state = a.stale_ws  # 작업 스레드도 tick 이 본 옛 화면 (ts=2.0) 만 받는다
    a.tick(True, set())
    said = settle(a, two)
    assert calls(sk, "putback") == []
    assert a.holding == {"follower_1": ("soma_p", "soma_p_0")} and a.active
    assert any("새 작업대 화면이 오지 않음" in w for w in said)
    assert "follower_1" not in a.no_back


def test_b13_no_table_view_while_stuck_waits_silently(two):
    """F4-5 재검토: 쥔 채 막혔어도 새 화면 없이 되돌리거나 막힘을 알리지 않는다."""
    sk = BackSkills(ok_arms=("follower_1",))
    a = blocked_left(two, sk)
    a.seen["ws"] = None
    first = a.tick(True, set())
    assert first == [] and calls(sk, "putback") == []
    assert a.tick(True, set()) == [] and a.tick(True, set()) == []


def test_b13_only_pieces_new_or_moved_since_the_pick_are_passed_as_obstacles(two):
    """F4-2 재검토: 집을 때와 같은 자리의 물건은 빼고, 새 물건 · 움직인 물건만 Skill 에 넘긴다."""
    sk = BackSkills(ok_arms=("follower_1",))
    after = wss(("soma_t", "S2"), ("soma_z", "S3"), ts=2.0)
    after["objects"][0]["pose_mm"] = [150.0, 330.0, 12.5]  # T 그대로
    after["objects"][1]["pose_mm"] = [160.0, 345.0, 12.5]  # Z 새로 (S1 곁)
    a = blocked_left(two, sk, ws_after=after)
    a.tick(True, set())
    settle(a, two)
    assert sk.put_others == [["soma_z_0"]]


def test_b13_a_neighbour_that_moved_or_turned_is_passed_as_an_obstacle(two):
    sk = BackSkills(ok_arms=("follower_1",))
    after = wss(("soma_t", "S2"), ts=2.0)
    after["objects"][0]["yaw_deg"] = 30.0  # 같은 자리에서 돌아감
    a = blocked_left(two, sk, ws_after=after)
    a.tick(True, set())
    settle(a, two)
    assert sk.put_others == [["soma_t_0"]]


def test_b13_table_view_lost_between_two_reads_in_one_tick_waits_silently(two):
    """F4-5 재검토 2: tick 은 화면을 받았는데 _pick_next 가 다시 읽을 때 없으면 — 말 하나."""
    sk = BackSkills(ok_arms=("follower_1",))
    a = blocked_left(two, sk)
    base = a.world_state
    n = {"i": 0}

    def flaky():
        n["i"] += 1
        return base() if n["i"] % 2 else None  # 한 tick 안 첫 읽기는 됨, 두 번째는 없음

    a.world_state = flaky
    first = a.tick(True, set())
    assert first == [] and calls(sk, "putback") == [], first
    assert a.tick(True, set()) == []


def test_b13_the_fresh_frame_wait_is_longer_than_slow_recognition():
    """F4 재검토 2 (새 지적): 새 화면 기다림이 조각 인식 2~9초 기록보다 길다."""
    from app.core import assembly as asm

    assert asm.FRESH_WAIT_S >= 10.0


# ---------------- 놓친 뒤 집게에 끼어 있으면 칸에 되돌리기 (12/17 사용자) ----------------
class GripSkills(BackSkills):
    """BackSkills + grip_check (대기 자리에서 집게를 닫아 본 결과)."""

    def __init__(self, grip="held"):
        super().__init__()
        self.grip = grip
        miss = {"run_status": "MISSED", "back_from_miss": True, "held": dict(GEOM)}
        self.pick = lambda arm, obj: ("FAILED", "GRASP_FAILED", dict(miss))

    def make(self, arms):
        f = super().make(arms)
        box = self

        def grip_check(arm):
            box.calls.append(("grip", arm))
            t = time.time()
            return SkillResult("SUCCESS", None, {"grip": box.grip}, t, t)

        f.grip_check = grip_check
        return f


def missed_once(two, sk):
    folds = []
    a = flow(two, sk, wss(("soma_p", "S1")), Clock())
    a.fold_after_miss = True
    a.fold = lambda arm, arms, ws, cancelled: folds.append(arm)
    a.start()
    said = a.tick(True, set())
    said += settle(a, two)
    return a, said, folds


def test_a_piece_stuck_in_the_gripper_after_a_miss_goes_back_to_its_slot(two):
    sk = GripSkills("held")
    a, said, folds = missed_once(two, sk)
    assert folds == []  # 끼인 팔은 접지 않는다
    assert any("집게에 끼어 있어서 칸에 되돌려 놓을게요" in s for s in said)
    assert a.holding == {"follower_1": ("soma_p", "soma_p_0")} and a.send_back == {"follower_1"}
    assert a.held_from == {"follower_1": "S1"} and a.held_geom["follower_1"] == GEOM
    a.seen["ws"] = wss(ts=time.time() + 5)  # 끼어 나와서 S1 이 비어 보임
    fresh_in_worker(a)
    said = a.tick(True, set())
    said += settle(a, two)
    assert calls(sk, "putback") == [("putback", "follower_1", GEOM)]
    assert calls(sk, "give") == [] and calls(sk, "drop") == []  # 건네지 않는다
    assert a.holding == {} and a.send_back == set()
    assert any("되돌려 놓았어요" in s for s in said), said


def test_an_empty_gripper_after_a_miss_is_folded_not_put_back(two):
    sk = GripSkills("empty")
    a, said, folds = missed_once(two, sk)
    assert folds == ["follower_1"] and a.holding == {} and a.send_back == set()
    assert any("팔을 접었다가" in s for s in said)


def test_a_stuck_piece_that_cannot_go_back_asks_the_person(two):
    sk = GripSkills("held")
    a, _, _ = missed_once(two, sk)
    a.seen["ws"] = wss(("soma_t", "S1"), ts=time.time() + 5)  # S1 이 찼고
    a.rules = grasp_config.GraspConfig(back_any_slot=False)  # 다른 빈 칸은 안 씀
    said = a.tick(True, set())
    assert calls(sk, "putback") == [] and calls(sk, "give") == []
    assert any("집게에서 빼 주세요" in s for s in said), said


def test_a_stuck_piece_after_a_wrist_miss_uses_the_first_plan_shape(two):
    sk = GripSkills("held")
    miss = {"back_from_miss": True, "wrist_aligned": True, "held_guess": dict(GEOM)}
    sk.pick = lambda arm, obj: ("FAILED", "GRASP_FAILED", dict(miss))
    a, said, _ = missed_once(two, sk)
    assert a.held_geom["follower_1"] == GEOM and a.send_back == {"follower_1"}
