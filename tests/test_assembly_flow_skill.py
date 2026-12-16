"""조립 흐름 묶음 — Skill 계산: 다른 빈 칸에 되돌리기 · 선 자리에서 들어 돌아오기 · 멈춘 까닭 ·
모르는 물건이 있는 칸 (docs/intent/grasp-rules-relax.md 결정 1-6 · 3-2 · A3 · 19 · 24 · 25).

실제 설정 · 실제 팔 계산 · 가짜 팔 (tests/scenario/rig.py). 실제 로봇은 움직이지 않는다.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from app.core import grasp_config
from app.core.types import Slot
from app.skills import band_handover as bh
from app.skills import motion
from app.skills import pick_place as pk
from app.skills import standby as sb
from tests.scenario import rig as rg
from tests.test_put_back_skill import _held


def _center(slot):
    return rg.storage_piece(slot).pose_mm[:2]


def _middle(a, held, q):
    """q 에서 쥔 조각 모서리의 가운데 (x, y) 와 가장 낮은 높이."""
    kin = pk.real_kinematics(a)
    tip = motion.real_tip(kin.tip, pk.DEFAULT_SETUPS[a].tip_fix)  # 쥔 조각은 실제 손끝을 따라감
    pts = motion.held_points(tip, kin.frame, held["q_grasp"], held["corners"])(q)
    return np.mean(np.asarray(pts, float), axis=0)


# ---------------- 다른 빈 칸에 되돌리기 (A3) ----------------
@pytest.mark.slow
@pytest.mark.parametrize(("home", "to"), [("S1", "S2"), ("S1", "S3"), ("S2", "S1"), ("S5", "S6")])
def test_place_back_into_another_slot_lands_in_its_middle(home, to):
    r, sk, a, held = _held(home)
    if rg.storage_arm(to) != a:
        pytest.skip("다른 팔 칸")
    n = len(r.log.moves)
    res = sk.place_back(a, held, lambda: "", at_mm=_center(to))
    if res.status != "SUCCESS":  # 계획에서 거절되면 팔은 그대로여야 한다
        assert res.observations["stage"] == "plan" and len(r.log.moves) == n
        pytest.skip(f"길 없음: {res.observations['reason']}")
    s = pk.DEFAULT_SETUPS[a]
    opened = next(m.q for m in r.log.moves[n:] if math.isclose(m.q[motion.GRIPPER], s.open_pct))
    got = _middle(a, held, opened[:5])
    assert math.dist(got[:2], _center(to)) <= bh.SHIFT_TOL_MM
    assert r.check_basic() == []


@pytest.mark.slow
def test_at_least_one_other_slot_works_for_each_arm():
    """빈 칸 되돌리기가 모두 거절되면 있으나 마나다."""
    for home in ("S1", "S5"):
        ok = []
        for to in ("S1", "S2", "S3", "S4", "S5", "S6", "S7"):
            if to == home or rg.storage_arm(to) != rg.storage_arm(home):
                continue
            _r, sk, a, held = _held(home)
            if sk.place_back(a, held, lambda: "", at_mm=_center(to)).status == "SUCCESS":
                ok.append(to)
        assert ok, home


@pytest.mark.slow
def test_place_back_into_a_slot_with_a_piece_is_refused():
    r, sk, a, held = _held("S1")
    n = len(r.log.moves)
    there = [rg.storage_piece("S2", "soma_z")]
    res = sk.place_back(a, held, lambda: "", others=there, at_mm=_center("S2"))
    assert res.status == "FAILED" and len(r.log.moves) == n


# ---------------- 선 자리에서 들어 돌아오기 (결정 3-2) ----------------
@pytest.mark.slow
@pytest.mark.parametrize("at", ["q_grasp", "q_above", "q_lift"])
def test_carry_back_lifts_the_held_piece_and_returns(at):
    r, sk, a, held = _held("S1")
    arm = r.arms[a]
    arm.joints = [*held[at], arm.read_joints()[motion.GRIPPER]]
    n = len(r.log.moves)
    res = sk.carry_back(a, held, lambda: "", others=[rg.storage_piece("S2", "soma_t")])
    assert res.status == "SUCCESS", res.observations
    s = pk.DEFAULT_SETUPS[a]
    assert all(m.q[motion.GRIPPER] < s.open_pct - 5 for m in r.log.moves[n:])  # 놓지 않는다
    tip = pk.real_kinematics(a).tip(r.arms[a].read_joints()[:5])
    assert math.dist(tip[:3], bh.load_settings().wait_mm[a]) <= 10.0
    assert r.check_basic() == []


@pytest.mark.slow
def test_carry_back_reopens_in_place_first_when_the_grip_is_unknown():
    r, sk, a, held = _held("S1")
    arm = r.arms[a]
    arm.joints = [*held["q_grasp"], 15.0]
    n = len(r.log.moves)
    res = sk.carry_back(a, None, lambda: "", reopen=True)
    assert res.status == "SUCCESS", res.observations
    first = r.log.moves[n].q
    assert all(math.isclose(first[i], held["q_grasp"][i]) for i in range(5))
    assert math.isclose(first[motion.GRIPPER], pk.DEFAULT_SETUPS[a].open_pct)


@pytest.mark.slow
def test_carry_back_with_the_grip_still_open_just_lifts():
    r, sk, a, held = _held("S1")
    s = pk.DEFAULT_SETUPS[a]
    r.arms[a].joints = [*held["q_grasp"], s.open_pct]
    n = len(r.log.moves)
    res = sk.carry_back(a, None, lambda: "", reopen=True)
    assert res.status == "SUCCESS", res.observations
    first = r.log.moves[n].q
    assert not all(math.isclose(first[i], held["q_grasp"][i]) for i in range(5))


@pytest.mark.slow
def test_carry_back_ignores_only_the_unknown_thing_it_stands_in():
    """팔이 가린 자기 칸은 모르는 물건으로 보일 수 있다. 옆 칸의 모르는 물건은 피한다."""
    slots = rg.voice_world([]).slots
    full = {k: Slot(s.id, s.zone, s.center_mm, s.size_mm, "_0") for k, s in slots.items()}
    r, sk, a, held = _held("S1")
    r.arms[a].joints = [*held["q_grasp"], 15.0]
    mine = [o for o in pk.unknown_things({"S1": full["S1"]}, [])]
    res = sk.carry_back(a, None, lambda: "", others=mine, reopen=True)
    assert res.status == "SUCCESS", res.observations


@pytest.mark.slow
@pytest.mark.parametrize("why", ["hand", "open"])
def test_carry_back_does_not_move_with_a_hand_or_without_the_piece(why):
    r, sk, a, held = _held("S1")
    if why == "open":
        r.arms[a].joints = [*held["q_grasp"], pk.DEFAULT_SETUPS[a].open_pct + 5.0]
    n = len(r.log.moves)
    res = sk.carry_back(a, held, lambda: "손" if why == "hand" else "")
    assert res.status != "SUCCESS" and len(r.log.moves) == n


# ---------------- 무엇이 세웠나 (결정 19) ----------------
@pytest.mark.slow
@pytest.mark.parametrize(
    ("said", "cause"),
    [("2 shoulder_lift 부하 90%", "load"), ("3 elbow_flex 온도 66°C", "load"),
     ("모터 읽기 실패", "motor"), ("2 shoulder_lift 온도 값 이상 120", "motor")],
)  # fmt: skip
def test_stop_cause_tells_load_from_other_motor_trouble(said, cause):
    r = rg.Rig()
    a = rg.storage_arm("S1")
    r.set_start(a, "standby")
    sk = r.handover()
    n = {"i": 0}

    def danger(_arm):
        def check():
            n["i"] += 1
            return said if n["i"] > 3 else ""

        return check

    sk.danger = danger
    got = r.pick_hold(a, rg.storage_piece("S1", "soma_t"), sk)
    assert got.failure_code == "ESTOP", got.observations
    assert got.observations["stop_cause"] == cause
    assert len(got.observations["stop_joints"]) == 6


# ---------------- 모르는 물건이 있는 칸 (결정 1-6) ----------------
def _slot(sid, by, xy=(135.0, 365.0)):
    return Slot(sid, "storage", (*xy, 0.0), (50.0, 50.0), by)


def test_a_full_slot_without_its_object_is_an_unknown_thing():
    t = rg.storage_piece("S1", "soma_t")
    slots = {"S1": _slot("S1", t.id), "S2": _slot("S2", "_0"), "S3": _slot("S3", "soma_l_0"),
             "S4": _slot("S4", None)}  # fmt: skip
    assert pk.unknown_slots(slots, {t.id}) == ["S2", "S3"]
    raw = {k: {"occupied_by": s.occupied_by} for k, s in slots.items()}
    assert pk.unknown_slots(raw, {t.id}) == ["S2", "S3"]
    box = pk.unknown_box(pk.unknown_things(slots, [t])[0])
    xs = [p[0] for p in box.poly]
    assert (min(xs), max(xs), box.top_mm) == (105.0, 165.0, 75.0)
    assert pk.only_unknown([box]) == [box]


def test_the_standby_path_goes_over_an_unknown_thing():
    w = {"valid": True, "objects": [], "slots": {"S1": {"occupied_by": None}}}
    low = sb.obstacle_top(w)
    w["slots"]["S1"]["occupied_by"] = "_0"
    assert sb.obstacle_top(w) >= pk.UNKNOWN_TOP_MM > (low or 0.0)


@pytest.mark.slow
def test_fingers_do_not_reach_into_an_unknown_neighbour():
    """모르는 물건이 조각 바로 옆에 겹쳐 있으면 집지 않고, 멀면 집는다."""
    a = rg.storage_arm("S1")
    t = rg.storage_piece("S1", "soma_t")
    x, y = t.pose_mm[:2]
    for d, ok in ((20.0, False), (150.0, True)):
        r = rg.Rig()
        r.set_start(a, "standby")
        sk = r.handover()
        things = pk.unknown_things({"SX": _slot("SX", "_0", (x + d, y))}, [t])
        got = sk.pick_hold(a, t, others=things)
        assert (got.status == "SUCCESS") is ok, got.observations


# ---------------- 전달 칸 여유 · 손 거리 (결정 24 · 25) ----------------
def test_hand_over_margin_widens_only_the_handover_slot(monkeypatch):
    h, s = Slot("H1", "handover", (60.0, 130.0, 0.0), (50.0, 50.0), None), _slot("S1", None)
    assert pk.place_box(h) == ((10.0, 110.0), (80.0, 180.0))
    assert pk.place_box(s) == pk.slot_box(s)
    off = grasp_config.GraspConfig(handover_margin_mm=0)
    monkeypatch.setattr(grasp_config, "load", lambda: off)
    assert pk.place_box(h) == pk.slot_box(h)


@pytest.mark.parametrize(
    ("name", "bad"),
    [("taken_after_s", -1), ("taken_after_s", 61), ("taken_after_s", True),
     ("hand_clear_mm", 59), ("hand_clear_mm", 101), ("hand_clear_mm", "60"),
     ("handover_margin_mm", 26), ("handover_margin_mm", -1),
     ("resume_auto", 1), ("back_any_slot", "true"), ("stop_one_arm", None)],
)  # fmt: skip
def test_bad_rule_values_are_refused(name, bad):
    with pytest.raises(ValueError):
        grasp_config.from_dict({name: bad})


def test_the_shipped_rules_are_the_decided_ones():
    g = grasp_config.load()
    assert (g.resume_auto, g.back_any_slot, g.stop_one_arm) == (True, True, True)
    assert (g.taken_after_s, g.hand_clear_mm, g.handover_margin_mm) == (5, 60, 25)
