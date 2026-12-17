# ruff: noqa: F811, F401
"""팔 하나가 믿어도 되는 화면 (app/core/arm_view.py) 과 조립 흐름이 그것을 읽는 법 (결정 1-3 · 1-4).

팔은 움직이지 않는다 (가짜 Skill · mock 팔).
"""

import copy

from test_assembly import STORAGE, Skills, flow, settle, two, ws
from test_brain_v2 import hub

from app.core import assembly as asm
from app.core.arm_view import UNKNOWN_OBJECT, UNSURE_SLOT, arm_view
from app.vision import world_state as vw


def side_ws(*pieces, trusted, unsettled=(), valid=False, t=1.0):
    """한 팔이 움직이는 동안의 화면: valid=False 이고 믿을 수 있는 팔만 적혀 있다."""
    w = ws(*pieces)
    slots = {
        s: {"id": s, "zone": "storage", "center_mm": [150.0, 330.0, 0.0],
            "size_mm": [50.0, 50.0], "occupied_by": None}
        for s in STORAGE
    }  # fmt: skip
    for o in w["objects"]:
        slots[o["slot_id"]]["occupied_by"] = o["id"]
    return dict(w, slots=slots, valid=valid, trusted_arms=list(trusted),
                unsettled_slots=list(unsettled), timestamp=t)  # fmt: skip


def test_unknown_name_is_the_one_vision_writes():
    assert UNKNOWN_OBJECT == vw.UNKNOWN_OBJECT


def test_without_trusted_arms_nothing_changes():
    w = ws(("soma_p", "S1"))
    assert arm_view(w, "follower_1") is w
    assert arm_view(None, "follower_1") is None
    off = dict(w, trusted_arms=None, valid=False)
    assert arm_view(off, "follower_1") is off


def test_only_the_trusted_side_is_valid():
    w = side_ws(("soma_p", "S1"), ("soma_l", "S4"), trusted=["follower_1"])
    before = copy.deepcopy(w)
    assert arm_view(w, "follower_1")["valid"] is True
    assert arm_view(w, "follower_2")["valid"] is False
    assert w == before


def test_empty_list_trusts_no_arm_even_when_valid():
    w = side_ws(("soma_p", "S1"), trusted=[], valid=True)
    assert arm_view(w, "follower_1")["valid"] is False


def test_an_unsettled_slot_becomes_an_obstacle_and_is_not_picked():
    w = side_ws(("soma_p", "S1"), ("soma_t", "S2"), trusted=["follower_1"], unsettled=["S1", "S3"])
    v = arm_view(w, "follower_1")
    assert [o["cls"] for o in v["objects"]] == ["soma_t"]
    assert v["slots"]["S1"]["occupied_by"] == UNKNOWN_OBJECT
    assert v["slots"]["S3"]["occupied_by"] == UNKNOWN_OBJECT
    assert {o.slot_id for o in asm.Assembly._objects(v) if o.cls != "soma_t"} == {"S1", "S3"}


def test_the_other_arm_picks_while_one_arm_moves(two):
    sk = Skills()
    now = side_ws(("soma_l", "S4"), ("soma_p", "S1"), trusted=["follower_1", "follower_2"],
                  valid=True)  # fmt: skip
    a = flow(two, sk, lambda: now if now["valid"] else None)
    a.world_by_arm = lambda: now
    a.start()
    now = side_ws(("soma_l", "S4"), ("soma_p", "S1"), trusted=["follower_2"])  # 팔 1 이 움직이는 중
    a.tick(True, set())
    settle(a, two)
    assert [c[:3] for c in sk.calls] == [("pick", "follower_2", "soma_l")]


def test_nothing_starts_when_no_side_is_trusted(two):
    sk = Skills()
    now = side_ws(("soma_l", "S4"), ("soma_p", "S1"), trusted=[])
    a = flow(two, sk, lambda: None)
    a.world_by_arm = lambda: now
    a.start()
    a.tick(True, set())
    assert sk.calls == [] and a.table_unknown


def test_a_changing_handover_slot_is_not_counted_as_seen(two):
    """놓은 전달 칸이 바뀌는 중일 때 '봤다' 로 적으면, 곧 비어 보일 때 가져간 것으로 잘못 센다."""
    a = flow(two, Skills(), lambda: None)
    a.handover_slot = {"follower_1": "H1"}
    a.slot_wait = {"H1": "placed"}
    w = side_ws(trusted=["follower_1"], unsettled=["H1"])
    w["slots"]["H1"] = {"id": "H1", "zone": "handover", "center_mm": [60.0, 130.0, 0.0],
                        "size_mm": [50.0, 50.0], "occupied_by": "soma_p_0"}  # fmt: skip
    a._note_slots(None, {"follower_1": arm_view(w, "follower_1")})
    assert a.slot_wait == {"H1": "placed"}
    w["unsettled_slots"] = []
    a._note_slots(None, {"follower_1": arm_view(w, "follower_1")})
    assert a.slot_wait == {"H1": "seen"}


def test_a_new_piece_in_an_unsettled_slot_is_not_a_loose_piece():
    """3프레임 전에는 slot_id 가 없다 — 칸 밖 조각으로 보고 집지 않는다 (Codex F9)."""
    w = side_ws(("soma_p", "S1"), ("soma_t", "S2"), trusted=["follower_1"], unsettled=["S1"])
    w["objects"][0].update(slot_id=None, pose_mm=[150.0, 330.0, 12.5])
    w["objects"][1].update(slot_id=None, pose_mm=[150.0, 230.0, 12.5])  # 정말 칸 밖
    got = {o["cls"]: o["slot_id"] for o in arm_view(w, "follower_1")["objects"]}
    assert got == {"soma_p": UNSURE_SLOT, "soma_t": None}


def test_a_new_piece_in_an_unsettled_slot_still_blocks_its_neighbours(two):
    """집지 않을 뿐 장애물로는 남는다 — 칸 밖으로 뻗은 몫은 '모르는 물건' 네모가 못 덮는다."""
    w = side_ws(("soma_p", "S1"), ("soma_t", "S2"), trusted=["follower_1"], unsettled=["S1"])
    w["objects"][0].update(slot_id=None, pose_mm=[188.0, 330.0, 12.5])
    v = arm_view(w, "follower_1")
    things = asm.Assembly._objects(v)
    assert {o.cls for o in things if o.pose_mm[0] == 188.0} == {"soma_p"}
    assert len(things) == 3  # 그 조각 · T · S1 의 모르는 물건
    a = flow(two, Skills(), lambda: None)
    a.loose_above_y = 210.0
    assert a._pick_arm(w["objects"][0]) is not None  # 표시가 없으면 칸 밖 조각으로 집는다
    assert "soma_p" not in a._in_reach(v)
