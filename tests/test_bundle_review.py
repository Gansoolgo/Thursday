"""집기 묶음 Codex 리뷰 (12/13) 에서 나온 다섯 가지."""

from dataclasses import replace

from test_band_handover import START, piece, skill
from test_wrist_pick import Fake, run_with

from app.core import safety_gate as sg
from app.core.layout import load_soma_slots
from app.core.types import ObjectInfo, RobotState, SafetyState, Slot, WorldState
from app.hw.mock_robot import MockJointArm
from app.skills import pick_place as pk
from app.skills import wrist_grasp as wg
from app.vision import world_state as vw

STORAGE, ARMS, _ = load_soma_slots()
SLOTS = {s.id: s for s in STORAGE}
SLOTS["H2"] = Slot("H2", "handover", (520.0, 130.0, 0.0), (50.0, 50.0), None)


def gate(x, y, slot_id):
    rules = {**sg.load_rules(), "reach": {k: [a] for k, a in {**ARMS, "H2": "follower_2"}.items()}}
    slots = dict(SLOTS)
    if slot_id:
        slots[slot_id] = replace(slots[slot_id], occupied_by="soma_l_0")
    o = ObjectInfo("soma_l_0", "soma_l", 0.9, (x, y, 12.5), 0.0, slot_id)
    robots = {a: RobotState("IDLE", True, None) for a in ("follower_1", "follower_2")}
    w = WorldState("t", 0.0, [o], slots, robots, [], SafetyState(False, False), True)
    step = {"skill": "hand_over", "object_id": o.id, "slot_id": None}
    plan = {"decision": "execute", "goal": "시험", "task_id": None, "steps": [step],
            "question": None, "reason": None}  # fmt: skip
    return sg.validate(plan, w, rules=rules).verdict


# ---------------- F1: 여유가 확인한 범위를 넓히지 않는다 ----------------
def test_the_margin_does_not_widen_the_checked_area():
    assert gate(385.0, 365.0, "S4") == "OK"
    assert gate(305.0, 331.0, "S4") != "OK"  # 칸 네모 밖이고 팔 2 확인 범위 (12/14 x 320~) 밖
    assert gate(415.0, 365.0, "S4") == "OK"  # 칸 네모 밖이지만 확인 범위 안


# ---------------- F2: 확실하지 않은 검출도 같은 여유로 ----------------
def test_an_unsure_piece_at_the_edge_makes_the_slot_unknown():
    import numpy as np
    from test_vision_world_state import SIZE, H

    raw = {k: vw._slot_dict(s) for k, s in SLOTS.items()}
    u, v, w = np.linalg.inv(np.asarray(H, float)) @ np.array([135.0, 400.0, 1.0])
    mask = np.zeros((SIZE[1], SIZE[0]), bool)
    mask[round(v / w), round(u / w)] = True
    cam, _ = vw._camera(H, SIZE)
    assert ("L?", "S1") in vw._unsure_in_slots([("L?", 0.3, mask)], H, cam, {"S1": raw["S1"]}, 0.0)


# ---------------- F3: 칸 밖 조각은 내려갈 때 연 손가락도 본다 ----------------
def test_a_loose_piece_is_not_grasped_into_its_neighbour():
    v = replace(piece(x=150.0, y=330.0, cls="soma_v"), slot_id=None)
    free = skill().pick_hold("follower_1", v, others=[])
    assert free.status == "SUCCESS"
    gx, gy, _ = free.observations["grasp_at_mm"]
    # 그 잡는 법의 손가락 자리에 다른 조각을 둔다
    side = {"x": (36.0, 0.0), "y": (0.0, 36.0)}[
        "x" if abs(free.observations["grasp_yaw_deg"]) < 45 else "y"
    ]
    near = ObjectInfo("P0", "soma_p", 0.9, (gx + side[0] + 12, gy + side[1] + 12, 25.0), 0.0, None)
    r = skill().pick_hold("follower_1", v, others=[near])
    assert r.status != "SUCCESS" or r.observations["grasp_key"] != free.observations["grasp_key"]
    if r.status != "SUCCESS":
        assert any("연 손가락" in w for w in r.observations["reasons"])


# ---------------- F4: 거리가 같아도 한 칸에만 든다 ----------------
def test_a_tie_belongs_to_one_slot():
    raw = {k: vw._slot_dict(s) for k, s in SLOTS.items()}
    o = ObjectInfo("soma_l_0", "soma_l", 0.9, (175.0, 365.0, 12.5), 0.0, None)
    mine = [k for k, s in SLOTS.items() if pk.in_slot(o, s, SLOTS)]
    assert mine == [vw.slot_of((175.0, 365.0), raw)] == ["S1"]


# ---------------- F5: 손목 맞추기를 켜도 다른 잡는 법 · 기록 ----------------
class Twice(Fake):
    """한 번 빗나가면 같은 자리로 다시 (고침 없음)."""

    def run(self, obj, grasp, approach):
        assert approach() is None
        self.runs = [grasp(obj), grasp(obj)]
        return wg.AlignResult("FAILED", "GRASP_FAILED", None, [], reason="못 잡음")


def test_the_wrist_retry_uses_another_grasp_and_reports_the_miss():
    first = skill().pick_hold("follower_1", piece()).observations["grasp_key"]
    made = Twice()
    r, _ = run_with(made, MockJointArm(START, piece_grip=None))
    assert [g.status for g in made.runs] == ["MISSED", "MISSED"]
    assert r.observations["grasp_key"] != first  # 마지막에 빗나간 것 = 다른 잡는 법
    assert r.observations["grasp_at_mm"]
