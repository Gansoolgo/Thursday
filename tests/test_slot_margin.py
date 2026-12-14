"""수납칸 경계 여유 (결정 5-a): 카메라 칸 판정과 Skill 칸 판정이 같은 기준인가."""

import pytest

from app.core import grasp_config
from app.core.layout import load_soma_slots
from app.core.types import ObjectInfo, Slot
from app.skills import pick_place as pk
from app.vision import world_state as vw

SLOTS = {s.id: s for s in load_soma_slots()[0]}
SLOTS["H1"] = Slot("H1", "handover", (60.0, 130.0, 0.0), (50.0, 50.0), None)
RAW = {k: vw._slot_dict(s) for k, s in SLOTS.items()}


def obj(x, y, oid="soma_l_0"):
    return {"id": oid, "pose_mm": [x, y, 20.0]}


@pytest.mark.parametrize(
    "xy, want",
    [
        ((135.0, 365.0), "S1"),
        ((174.0, 365.0), "S1"),  # 14mm 밖
        ((176.0, 365.0), "S2"),  # 두 칸 사이 — 가까운 쪽
        ((135.0, 329.0), "S3"),
        ((135.0, 331.0), "S1"),
        ((174.0, 404.0), None),  # 모서리에서 대각선 약 20mm
        ((425.5, 404.9), None),
        ((260.0, 365.0), None),  # 20mm 밖
        ((60.0, 150.0), "H1"),
        ((60.0, 179.0), "H1"),  # 전달 칸은 24mm 밖까지 (결정 25)
        ((60.0, 181.0), None),
    ],
)
def test_camera_and_skill_agree(xy, want):
    assert vw.slot_of(xy, RAW) == want
    info = ObjectInfo("soma_l_0", "soma_l", 0.9, (*xy, 20.0), 0.0, None)
    assert [k for k, s in SLOTS.items() if pk.in_slot(info, s, SLOTS)] == ([want] if want else [])


def test_margin_zero_is_the_old_rule(monkeypatch):
    monkeypatch.setattr(grasp_config, "load", lambda: grasp_config.GraspConfig(slot_margin_mm=0))
    assert vw.slot_of((161.0, 365.0), RAW) is None
    info = ObjectInfo("soma_l_0", "soma_l", 0.9, (161.0, 365.0, 20.0), 0.0, None)
    assert not pk.in_slot(info, SLOTS["S1"], SLOTS)


def test_piece_inside_wins_over_the_one_at_the_edge():
    raw, notes = vw.assign_slots([obj(170, 365, "soma_l_0"), obj(135, 365, "soma_t_0")], RAW)
    assert raw["S1"] == "soma_t_0" and raw["S2"] is None and len(notes) == 1


@pytest.mark.parametrize("bad", [-1, 16, "15", True])
def test_bad_margin_is_refused(bad):
    with pytest.raises(ValueError):
        grasp_config.from_dict({"slot_margin_mm": bad})
