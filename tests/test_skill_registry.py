"""Plan 단계 → Skill 연결 테스트 (#180). 실제 팔 대신 가짜 팔 · 가짜 Skill (AGENTS.md 3번)."""

import types

import pytest

from app.core.types import (
    ObjectInfo,
    PlanStep,
    SafetyState,
    SkillResult,
    Slot,
    WorldState,
)
from app.skills import registry as sk

STEP = {"skill": "pick_place", "args": {"object_id": "soma_v_0", "slot_id": "S1"}}


def _world() -> WorldState:
    return WorldState(
        scene_id="t",
        timestamp=1.0,
        objects=[ObjectInfo("soma_v_0", "soma_v", 0.9, (300.0, 200.0, 12.5), 0.0, None)],
        slots={"S1": Slot("S1", "storage", (400.0, 300.0, 0.0), (60.0, 60.0), None)},
        robots={},
        hands=[],
        safety=SafetyState(False, False),
        valid=True,
    )


class FakeSkill:
    name = "pick_place"

    def __init__(self, arms, boom=False, observe=None):
        self.arms, self.boom, self.calls, self.observe = dict(arms), boom, [], observe

    def check_precondition(self, step, world):
        return None

    def execute(self, step, world):
        if self.boom:
            raise RuntimeError("bus")
        self.calls.append((step, world))
        return SkillResult("SUCCESS", None, {"arm": next(iter(self.arms))}, 1.0, 2.0)


def _maker(made):
    def make(name, arms, observe=None):
        s = FakeSkill(arms, observe=observe)
        made.append(s)
        return s

    return make


def test_passes_step_world_and_arms_to_skill():
    made = []
    arms = {"follower_1": object()}
    r = sk.run_step(STEP, _world().to_dict(), arms, make=_maker(made))
    assert r.status == "SUCCESS" and r.observations == {"arm": "follower_1"}
    step, world = made[0].calls[0]
    assert step == PlanStep("pick_place", "soma_v_0", "S1")
    assert isinstance(world, WorldState) and world.objects[0].pose_mm == (300.0, 200.0, 12.5)
    assert made[0].arms == arms


def test_no_world_holds_without_moving():
    made = []
    r = sk.run_step(STEP, None, {"follower_1": object()}, make=_maker(made))
    assert (r.status, r.failure_code) == ("HOLD", "STATE_INVALID")
    assert "카메라" in r.observations["reason"]
    assert made[0].calls == []  # execute 를 부르지 않음


def test_no_arm_holds():
    made = []
    r = sk.run_step(STEP, _world(), {}, make=_maker(made))
    assert r.status == "HOLD" and r.observations["reason"] == sk.NO_ARM
    assert made[0].calls == []


def test_unknown_or_missing_skill_is_unavailable():
    r = sk.run_step({"skill": "fold_half", "args": {}}, _world(), {"f": object()})
    assert r.status == "UNAVAILABLE"
    r = sk.run_step(STEP, _world(), {"f": object()}, make=lambda n, a, o: None)
    assert r.status == "UNAVAILABLE"


def test_skill_exception_becomes_failed():
    r = sk.run_step(STEP, _world(), {"f": object()}, make=lambda n, a, o: FakeSkill(a, boom=True))
    assert r.status == "FAILED" and "RuntimeError" in r.observations["error"]


def test_make_skill_unavailable_until_module_exists(monkeypatch):
    def missing(name):
        raise ModuleNotFoundError(f"No module named '{name}'", name=name)

    monkeypatch.setattr(sk.importlib, "import_module", missing)
    assert sk.make_skill("pick_place", {}) is None
    assert sk.make_skill("nope", {}) is None


def test_make_skill_does_not_hide_broken_import(monkeypatch):
    def broken(name):
        raise ModuleNotFoundError("No module named 'numpyy'", name="numpyy")

    monkeypatch.setattr(sk.importlib, "import_module", broken)
    with pytest.raises(ModuleNotFoundError):
        sk.make_skill("pick_place", {})


def test_make_skill_builds_class_with_arms(monkeypatch):
    mod = types.SimpleNamespace(PickPlaceSkill=FakeSkill, HandOverSkill=FakeSkill)
    monkeypatch.setattr(sk.importlib, "import_module", lambda name: mod)
    s = sk.make_skill("hand_over", {"follower_2": "arm"})
    assert isinstance(s, FakeSkill) and s.arms == {"follower_2": "arm"}


def test_run_steps_stops_at_first_non_success():
    made = []
    steps = [STEP, {"skill": "hand_over", "args": {"object_id": "soma_v_0"}}]
    out = sk.run_steps(steps, None, {"f": object()}, make=_maker(made))
    assert [r.status for r in out] == ["HOLD"]  # World State 없음 → 둘째 단계는 시작 안 함


def test_run_steps_cancelled_before_next_step():
    made, n = [], {"calls": 0}

    def cancelled():
        n["calls"] += 1
        return n["calls"] > 1  # 첫 단계 뒤 ■ 정지

    out = sk.run_steps([STEP, STEP], _world(), {"f": object()}, cancelled, make=_maker(made))
    assert [r.status for r in out] == ["SUCCESS", "HOLD"]
    assert out[1].failure_code == "ESTOP"
    assert len(made) == 1  # 둘째 Skill 은 만들지도 않음


# ---------- Codex 리뷰 반영 (#180) ----------
def test_second_step_needs_fresh_world_state():
    made = []
    out = sk.run_steps([STEP, STEP], _world(), {"f": object()}, make=_maker(made))
    assert [r.status for r in out] == ["SUCCESS", "HOLD"]
    assert (out[1].failure_code, out[1].observations["reason"]) == ("STATE_INVALID", sk.NO_FRESH)
    assert len(made) == 1  # 둘째 단계는 Skill 을 만들지도 않음


def test_second_step_uses_fresh_world_state():
    made, fresh = [], _world()
    fresh.objects[0] = ObjectInfo("soma_v_0", "soma_v", 0.9, (400.0, 300.0, 12.5), 0.0, "S1")
    out = sk.run_steps(
        [STEP, STEP], _world(), {"f": object()}, make=_maker(made), observe=lambda: fresh.to_dict()
    )
    assert [r.status for r in out] == ["SUCCESS", "SUCCESS"]
    assert made[1].calls[0][1].objects[0].slot_id == "S1"  # 새로 받은 상태로 실행


def test_skill_gets_observe_that_returns_world_state(monkeypatch):
    mod = types.SimpleNamespace(PickPlaceSkill=FakeSkill)
    monkeypatch.setattr(sk.importlib, "import_module", lambda name: mod)
    s = sk.make_skill("pick_place", {"f": 1}, observe=lambda: _world().to_dict())
    assert isinstance(s.observe(), WorldState)
    assert sk.make_skill("pick_place", {"f": 1}).observe is None  # 없으면 Skill 이 HOLD 로 답함


def test_later_skill_load_error_keeps_earlier_results():
    made = []

    def make(name, arms, observe=None):
        if name == "hand_over":
            raise ImportError("broken")
        return _maker(made)(name, arms, observe)

    steps = [STEP, {"skill": "hand_over", "object_id": "soma_v_0", "slot_id": None}]
    out = sk.run_steps(steps, _world(), {"f": object()}, make=make, observe=_world)
    assert [r.status for r in out] == ["SUCCESS", "FAILED"]
    assert "ImportError" in out[1].observations["error"]


def test_to_step_reads_gate_checked_plan():
    step = {"skill": "pick_place", "object_id": "block_blue_0", "slot_id": "H"}
    assert sk.to_step(step) == PlanStep("pick_place", "block_blue_0", "H")


def test_registry_names_are_planner_skills():
    from app.core import planner

    assert set(sk.SKILL_CLASSES) <= set(planner.SKILLS)


def test_gate_ok_carries_checked_plan_with_instance_ids():
    import json
    from pathlib import Path

    from app.ui import logic as lg

    ws = json.loads(
        (Path(__file__).resolve().parents[1] / "samples" / "world_state_basic.json").read_text(
            encoding="utf-8"
        )
    )
    plan = {
        "decision": "act",
        "steps": [{"skill": "pick_place", "args": {"object_id": "block_blue", "slot_id": "H"}}],
        "reply": "",
    }
    g = lg.gate_plan(
        "파랑 블록 H에 놔",
        plan,
        skills=["pick_place", "hand_over"],
        objects=["block_blue", "block_yellow", "block_red"],
        slots=["S1", "S2", "H"],
        world_state=ws,
    )
    assert g["v"] == "OK", g
    step = g["checked"]["steps"][0]
    assert (step["object_id"], step["slot_id"]) == ("block_blue_0", "H")  # 종류 → 물건 하나
