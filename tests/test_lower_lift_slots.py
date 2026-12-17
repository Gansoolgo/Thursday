"""받침 앞 칸 덜 들기 (결정 13 넓힘, 12/15): grasp.yaml lower_lift_slots.

옆 조각을 다 봤다고 (sees_all) 못 해도 이 칸 조각은 50 → 40 → 30mm 덜 들기를 해 본다.
다른 칸 · 기울여 잡기는 예전처럼 다 봤을 때만. 가짜 계산이라 팔은 움직이지 않는다.
"""

import dataclasses

import pytest

from app.core import grasp_config
from app.core.types import ObjectInfo
from app.skills import band_handover as bh
from app.skills import pick_place as pk
from tests.test_band_handover import skill


@pytest.fixture
def slots(monkeypatch):
    """grasp.yaml 대신 lower_lift_slots = (S5, S6)."""
    cfg = dataclasses.replace(grasp_config.GraspConfig(), lower_lift_slots=("S5", "S6"))
    monkeypatch.setattr(grasp_config, "load", lambda: cfg)
    return cfg


def test_default_is_the_old_rule():
    assert grasp_config.GraspConfig().lower_lift_slots == ()
    assert grasp_config.from_dict({"lower_lift_slots": ["S5", "S6"]}).lower_lift_slots == (
        "S5",
        "S6",
    )


@pytest.mark.parametrize("bad", ["S5", [5], [""], None, {"S5": 1}])
def test_bad_slot_list_is_refused(bad):
    with pytest.raises(ValueError, match="lower_lift_slots"):
        grasp_config.from_dict({"lower_lift_slots": bad})


def test_the_repo_setting_names_the_slots_in_front_of_the_stand():
    assert grasp_config.load().lower_lift_slots == ("S5", "S6")


@pytest.mark.parametrize(
    ("sees_all", "slot", "ok"),
    [
        (True, "S1", True),
        (False, "S1", False),
        (False, "S6", True),
        (False, "S5", True),
        (False, None, False),  # 칸 밖 조각은 예전 그대로
        (True, None, True),
    ],
)
def test_lift_less_ok(slots, sees_all, slot, ok):
    assert pk.lift_less_ok(sees_all, slot) is ok


def test_empty_setting_keeps_the_old_rule(monkeypatch):
    monkeypatch.setattr(grasp_config, "load", grasp_config.GraspConfig)
    assert pk.lift_less_ok(False, "S6") is False


def _seen_less_ok(monkeypatch, slot, sees):
    got = []
    real = bh.plan_pick_hold
    monkeypatch.setattr(
        bh, "plan_pick_hold", lambda *a, **kw: got.append(kw["less_ok"]) or real(*a, **kw)
    )
    sk = skill()
    sk.sees_all = lambda: sees
    obj = ObjectInfo("T0", "soma_t", 0.9, (150.0, 330.0, 12.5), 0.0, slot)
    r = sk.pick_hold("follower_1", obj, others=[])
    assert r.status == "SUCCESS", r.observations
    return got


@pytest.mark.parametrize(("slot", "sees", "ok"), [("S6", False, True), ("S1", False, False)])
def test_pick_hold_lifts_less_in_the_listed_slots(slots, monkeypatch, slot, sees, ok):
    got = _seen_less_ok(monkeypatch, slot, sees)
    assert got and all(v is ok for v in got)
