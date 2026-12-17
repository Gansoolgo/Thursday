"""접힌 자세에서 바로 시작 — 펴기를 첫 걸음으로 (R3 · WBS R.3, 계획서 2026-12-09_scenario-1-2).

접힌 자세 · 대기 자세는 모든 작업의 정당한 출발 자세다. 접힌 팔이 맡을 일을 시키면 그 일의
첫 걸음으로 팔을 대기 자세로 펴고 이어 간다. 사람의 확인("응" · 바로 실행)이 펴기도 덮는다.
펴기도 대기 자세로 옮기기와 같은 길 · 손 · 정지 검사를 지난다. 가짜 팔 · 실제 FK, 실제 로봇은
움직이지 않는다.
"""

import time

import numpy as np
import pytest

from app.core import brain as br
from app.core import config_v2 as cv
from app.core.types import SkillResult
from app.skills import standby as sb
from tests.test_standby_v2 import (
    AREA_1,
    FOLDED_1,
    GOAL_1,
    INSIDE_1,
    Clock,
    World,
    arm_tip,
    connect,
    make_hub,
    tip1,
)

GIVE = "T 조각 줘"
STEP = {"skill": "hand_over", "args": {"object_id": "soma_t_0"}}
PLAN = {"decision": "act", "steps": [STEP], "reply": "T 조각을 드릴게요"}
T_PIECE = {"id": "soma_t_0", "cls": "soma_t", "slot_id": "S2", "pose_mm": [150.0, 330.0, 12.5]}


class SkillWorld(World):
    """Skill 흉내: 팔 1 손끝이 출발 범위 밖이면 계획에서 멈춘다 (pick_place 와 같은 결과)."""

    def __init__(self, steps=(STEP,)):
        super().__init__()
        self.ws = {"objects": [dict(T_PIECE)], "slots": {}, "valid": True}
        self.plan = dict(PLAN, steps=list(steps))
        self.gate_v = "OK"  # 편 뒤 다시 검사할 때의 답을 바꾸려고
        self.gated = 0
        self.calls: list[tuple] = []  # (단계 수, 그때 팔 1 손끝)
        self.moved_then_failed = False

    def gate(self, text, plan, **kw):
        self.gated += 1
        return {"v": self.gate_v, "at": 0, "code": None, "msg": "되묻기", "checked": plan}

    def run_steps(self, steps, ws, arms, cancelled):
        t = time.time()
        out = []
        for _ in steps:
            q = arms["follower_1"].read_joints()
            self.calls.append((len(steps), tuple(np.round(tip1(q)[:3], 1))))
            outside = sb.start_outside(tip1, q, AREA_1)
            if outside is not None:
                obs = {"stage": "plan", "start_outside": {"follower_1": {"tip_mm": list(outside)}}}
                if self.moved_then_failed:
                    obs = {**obs, "stage": "run", "run_status": "STOPPED"}
                out.append(SkillResult("FAILED", "OUT_OF_REACH", obs, t, time.time()))
                break
            out.append(SkillResult("SUCCESS", None, {"arm": "follower_1"}, t, time.time()))
        return out

    def parts(self):
        p = super().parts()
        return p.__class__(
            **{
                **p.__dict__,
                "plan": lambda text, ctx: {"plan": self.plan, "raw": "", "ms": 0},
                "gate": self.gate,
            }
        )


def brain(hub, clock, said, world, confirm=False):
    b = br.Brain(
        hub,
        world.parts(),
        config=cv.from_dict({"standby": {"follower_1": list(GOAL_1)}, "confirm_commands": confirm}),
        speak=said.append,
        clock=clock,
        spawn=lambda fn: fn(),
    )
    b.eyes([], t=clock.t)
    return b


def hear(b, clock, text):
    clock.t += 0.5
    b.eyes([], t=clock.t)
    return b.hear(br.Utterance(text, "voice", started_at=clock.t))


def finish(b, hub):
    end = time.time() + 8
    while time.time() < end and not (hub.motion is None or hub.motion["done"]):
        time.sleep(0.01)
    b.tick()


@pytest.fixture
def clock():
    return Clock()


def test_folded_arm_unfolds_then_does_the_job_without_asking(tmp_path, clock):
    """R 완료 조건 (말로 건네기): 접힌 팔 → "T 조각 줘" → 펴기 → 그 일 → 끝. 준비 거절 없음."""
    said: list = []
    hub = make_hub(tmp_path, joints=FOLDED_1)
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        assert connect(b).ok and b.question is None  # 연결해도 묻지 않는다
        hear(b, clock, GIVE)
        finish(b, hub)
        assert said[-1] == "다 했어요.", said
        np.testing.assert_allclose(arm_tip(hub), GOAL_1, atol=1.5)  # 대기 자세로 폈다
        assert len(world.calls) == 2  # 펴기 전 계획(멈춤) · 편 뒤 다시
        assert b.log.events()[-1]["res"] == "OK"
        assert not any("옮겨" in s or "범위 밖" in s or "몰라요" in s for s in said)
        steps = [s["t"] for s in b.log.steps(last=30)]
        assert any("펴기: 팔 1" in s for s in steps)
    finally:
        hub.close()


def test_confirmed_command_unfolds_after_yes_only(tmp_path, clock):
    """묻는 설정(confirm_commands: true)이면 "응" 한 번이 펴기도 덮는다. "응" 전에는 안 움직인다."""
    said: list = []
    hub = make_hub(tmp_path, joints=FOLDED_1)
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world, confirm=True)
        connect(b)
        hear(b, clock, GIVE)
        assert b.question is not None and "괜찮으세요" in said[-1]
        assert not hub.busy() and hub.arms["follower_a"].read_joints() == FOLDED_1
        assert hear(b, clock, "응") == "answer"
        finish(b, hub)
        assert said[-1] == "다 했어요."
        np.testing.assert_allclose(arm_tip(hub), GOAL_1, atol=1.5)
    finally:
        hub.close()


def test_arm_inside_area_does_not_unfold(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path, joints=INSIDE_1)
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        hear(b, clock, GIVE)
        finish(b, hub)
        assert said[-1] == "다 했어요." and len(world.calls) == 1
        assert hub.arms["follower_a"].read_joints() == INSIDE_1
    finally:
        hub.close()


def test_failure_after_moving_is_not_retried(tmp_path, clock):
    """움직이다 멈춘 결과(stage 가 plan 이 아님)는 펴고 다시 하지 않는다."""
    said: list = []
    hub = make_hub(tmp_path, joints=FOLDED_1)
    world = SkillWorld()
    world.moved_then_failed = True
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        hear(b, clock, GIVE)
        finish(b, hub)
        assert len(world.calls) == 1 and "끝내지 못했어요" in said[-1]
        assert hub.arms["follower_a"].read_joints() == FOLDED_1
    finally:
        hub.close()


def test_no_standby_value_keeps_old_refusal(tmp_path, clock):
    """대기 자세가 설정에 없으면 펼 곳이 없다 — 지금처럼 이유를 말한다 (팔은 안 움직임)."""
    said: list = []
    hub = make_hub(tmp_path, joints=FOLDED_1)
    world = SkillWorld()
    try:
        b = br.Brain(
            hub,
            world.parts(),
            config=cv.from_dict({"confirm_commands": False}),
            speak=said.append,
            clock=clock,
            spawn=lambda fn: fn(),
        )
        b.eyes([], t=clock.t)
        connect(b)
        hear(b, clock, GIVE)
        finish(b, hub)
        assert len(world.calls) == 1 and "끝내지 못했어요" in said[-1]
        assert hub.arms["follower_a"].read_joints() == FOLDED_1
    finally:
        hub.close()


def test_unfold_path_refused_moves_nothing(tmp_path, clock, monkeypatch):
    """펴는 길이 안 서면(plan_for 거절) 팔은 움직이지 않고 이유를 말한다."""
    said: list = []
    hub = make_hub(tmp_path, joints=FOLDED_1)
    world = SkillWorld()

    def refused(*a, **kw):
        raise ValueError("길이 매트 위 조각에 닿아요")

    monkeypatch.setattr(sb, "plan_for", refused)
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        hear(b, clock, GIVE)
        finish(b, hub)
        assert "팔을 펴지 못했어요" in said[-1] and "길이 매트 위 조각에 닿아요" in said[-1]
        assert hub.arms["follower_a"].read_joints() == FOLDED_1 and len(world.calls) == 1
    finally:
        hub.close()


def test_unknown_table_height_does_not_unfold(tmp_path, clock):
    """작업대를 못 믿으면(valid False) 길 바닥을 몰라 펴지 않는다."""
    said: list = []
    hub = make_hub(tmp_path, joints=FOLDED_1)
    world = SkillWorld()
    world.ws = {"objects": [], "slots": {}, "valid": False}
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        hear(b, clock, GIVE)
        finish(b, hub)
        assert said[-1] == "잠시 뒤 다시 요청해 주세요."
        assert hub.arms["follower_a"].read_joints() == FOLDED_1
    finally:
        hub.close()


def test_stop_during_unfold_stops_and_does_not_continue(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path, joints=FOLDED_1, step_s=0.01)
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        hear(b, clock, GIVE)
        assert hub.busy()
        time.sleep(0.1)
        b.stop("screen")
        finish(b, hub)
        assert hub.arms["follower_a"].stopped and hub.estop
        assert len(world.calls) == 1  # 펴다 멈춘 뒤 그 일을 이어 하지 않는다
        assert b.log.events()[-1]["res"] == "ESTOP"
    finally:
        hub.close()


def test_hand_during_unfold_stops(tmp_path, clock):
    said: list = []
    hub = make_hub(tmp_path, joints=FOLDED_1, step_s=0.01)
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        hear(b, clock, GIVE)
        assert hub.busy()
        time.sleep(0.1)
        b.eyes([{"u": 100, "v": 120, "depth_mm": None}], t=clock.t)  # 구역 모름 → 모두 정지
        finish(b, hub)
        assert hub.arms["follower_a"].stopped
        assert len(world.calls) == 1
        assert np.linalg.norm(arm_tip(hub) - np.array(GOAL_1)) > 5
    finally:
        hub.close()


def test_an_outside_arm_that_is_not_folded_is_not_moved_without_asking(tmp_path, clock):
    """접히지 않았는데 범위 밖인 팔(사람이 옮긴 팔 등)은 펴지 않는다 — 예전처럼 따로 묻는다
    (R3 은 접힌 자세에서만, Codex R3-F4)."""
    said: list = []
    hub = make_hub(tmp_path)  # START_OUT: 손끝 (60, 300, 150) — 범위 밖, 접힘 아님
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        if b.question is not None:  # 연결 뒤 묻는 대기 자세 질문은 그대로 — 이 시험에서는 넘김
            hear(b, clock, "아니")
        start = hub.arms["follower_a"].read_joints()
        hear(b, clock, GIVE)
        finish(b, hub)
        assert len(world.calls) == 1 and hub.arms["follower_a"].read_joints() == start
        assert any("끝내지 못했어요" in s for s in said)
        assert b.question is not None and b.question.get("standby") == ("follower_1",)
    finally:
        hub.close()


def test_no_fresh_table_after_unfolding_stops_without_doing_the_job(tmp_path, clock):
    """편 뒤 새로 찍힌 믿을 수 있는 작업대를 못 받으면 그 일을 옛 작업대로 하지 않는다."""
    said: list = []
    hub = make_hub(tmp_path, joints=FOLDED_1)
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        b.WAIT_S = 0.3
        real = b._unfold

        def unfold(*a, **kw):
            got = real(*a, **kw)
            world.ws = dict(world.ws, valid=False)  # 팔이 움직여 화면을 못 믿음
            return got

        b._unfold = unfold
        connect(b)
        hear(b, clock, GIVE)
        finish(b, hub)
        assert len(world.calls) == 1 and said[-1] == "잠시 뒤 다시 요청해 주세요."
    finally:
        hub.close()


def after_unfold(b, change):
    """펴기가 끝난 직후 작업대를 change() 로 바꾼다 (펴는 사이 사람이 조각을 옮김)."""
    real = b._unfold

    def unfold(*a, **kw):
        got = real(*a, **kw)
        change()
        return got

    b._unfold = unfold


def test_after_unfolding_a_different_piece_under_the_same_id_is_not_taken(tmp_path, clock):
    """편 사이 다른 T 가 놓여 같은 ID(soma_t_0)가 다른 조각이 되면 집지 않는다 (Codex R3-F1)."""
    said: list = []
    hub = make_hub(tmp_path, joints=FOLDED_1)
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        moved = dict(T_PIECE, pose_mm=[60.0, 330.0, 12.5], slot_id="S1")  # 새 T 가 _0
        after_unfold(b, lambda: world.ws.update(objects=[moved, dict(T_PIECE, id="soma_t_1")]))
        connect(b)
        hear(b, clock, GIVE)
        finish(b, hub)
        assert len(world.calls) == 1 and "조각 자리가 바뀌어" in said[-1], said
        assert world.gated == 3  # 계획 때 · 시작 직전 다시 · 편 뒤 다시
    finally:
        hub.close()


def test_after_unfolding_the_gate_is_asked_again_with_the_new_table(tmp_path, clock):
    """편 뒤 Gate 가 새 작업대로 OK 가 아니면(되묻기 등) 하지 않는다 (Codex R3-F1)."""
    said: list = []
    hub = make_hub(tmp_path, joints=FOLDED_1)
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        after_unfold(b, lambda: setattr(world, "gate_v", "ASK"))
        connect(b)
        hear(b, clock, GIVE)
        finish(b, hub)
        assert len(world.calls) == 1 and "다시 검사했더니 ASK" in said[-1], said
    finally:
        hub.close()


def test_recheck_after_unfold_with_the_real_gate(tmp_path, clock):
    """실제 Gate (default_parts) 로 편 뒤 다시 검사 — 계획기 모양 그대로 넘겨 통과하고, 조각이
    옮겨졌거나 같은 종류가 둘이 되면 하지 않는다 (Codex R3-F1 마지막 리뷰: 가짜 Gate 만 봄)."""
    import runpy
    from pathlib import Path

    fx = runpy.run_path(str(Path(__file__).parent / "test_optimize_layout_skill.py"))

    def table(layout, extra=()):
        w = fx["_world"](layout)
        for o in w["objects"]:  # 카메라가 본 조각 하나하나 = 종류 + 번호
            o["id"] = o["cls"] + "_0"
            for s in w["slots"].values():
                if s.get("occupied_by") == o["cls"]:
                    s["occupied_by"] = o["id"]
        w["objects"] += [dict(o) for o in extra]
        return w

    ws0 = table(fx["NOW"])
    real = br.default_parts(cv.load(), world_state=lambda: ws0)
    hub = make_hub(tmp_path)
    try:
        b = br.Brain(hub, real, config=cv.from_dict(None), clock=clock, spawn=lambda fn: fn())
        plan = {
            "decision": "act",
            "steps": [{"skill": "hand_over", "args": {"object_id": "soma_t"}}],
            "reply": "T 조각을 드릴게요",
        }
        p = {"text": GIVE, "plan": plan}
        g = b._gate(GIVE, plan, True, ws0)
        assert g["v"] == "OK", g
        src = br._sources(g["checked"]["steps"], ws0)
        assert src[0][0] is not None  # 칸 · 자리를 안다
        # 같은 작업대 — 통과, Gate 가 낸 단계 그대로
        assert b._recheck_after_unfold(p, 0, src, ws0) == g["checked"]["steps"]
        # 펴는 사이 T 를 매트 다른 자리로 옮김
        moved = table(dict(fx["NOW"], soma_t=(200.0, 330.0)))
        got = b._recheck_after_unfold(p, 0, src, moved)
        assert isinstance(got, str), got
        # 같은 종류가 하나 더 놓임 — Gate 가 되묻거나 자리 비교에서 막힌다
        t0 = next(o for o in ws0["objects"] if o["cls"] == "soma_t")
        two_t = table(fx["NOW"], extra=[dict(t0, id="soma_t_1", pose_mm=[200.0, 330.0, 12.5],
                                             slot_id=None)])  # fmt: skip
        got = b._recheck_after_unfold(p, 0, src, two_t)
        assert isinstance(got, str), got
    finally:
        hub.close()


def test_a_later_step_can_unfold_again(tmp_path, clock):
    """뒤 단계가 다시 접힌 팔을 쓰면 그 단계에서도 편다 (단계마다 한 번, Codex R3-F7)."""
    said: list = []
    hub = make_hub(tmp_path, joints=FOLDED_1)
    world = SkillWorld(steps=(STEP, STEP))
    real = world.run_steps
    done = {"n": 0}

    def run_steps(steps, ws, arms, cancelled):
        out = []
        for _ in steps:
            r = real([STEP], ws, arms, cancelled)[0]
            out.append(r)
            if r.status != "SUCCESS":
                break
            done["n"] += 1
            if done["n"] == 1:  # 첫 단계 뒤 팔이 다시 접혔다고 친다 (다른 팔 대신)
                with hub.arms["follower_a"].lock:
                    hub.arms["follower_a"]._joints = list(FOLDED_1)
        return out

    world.run_steps = run_steps
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        hear(b, clock, GIVE)
        finish(b, hub)
        assert said[-1] == "다 했어요.", said
        assert done["n"] == 2 and len(world.calls) == 4  # 단계마다 멈춤 · 편 뒤 다시
    finally:
        hub.close()


def test_assembly_pick_from_a_folded_arm_unfolds_it(tmp_path, clock):
    """조립 집기가 접힌 팔 때문에 계획에서 멈추면 두뇌가 그 팔을 대기 자세로 편다 (실제 FK)."""
    said: list = []
    hub = make_hub(tmp_path, joints=FOLDED_1)
    world = SkillWorld()
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        arms = hub.skill_arms()
        q = arms["follower_1"].read_joints()
        out = sb.start_outside(tip1, q, AREA_1)
        assert out is not None
        t = time.time()
        r = SkillResult("FAILED", "OUT_OF_REACH",
                        {"stage": "plan", "start_outside": {"follower_1": {"tip_mm": list(out)}}},
                        t, t)  # fmt: skip
        assert b._assembly_unfold(r, arms, world.ws, lambda: False) is True
        np.testing.assert_allclose(arm_tip(hub), GOAL_1, atol=1.5)
        # 계획 거절이 아닌 결과 · 다른 코드는 펴지 않는다
        ran = SkillResult("FAILED", "OUT_OF_REACH", {"stage": "run", "start_outside": {}}, t, t)
        assert b._assembly_unfold(ran, arms, world.ws, lambda: False) is False
    finally:
        hub.close()


def test_second_step_unfold_uses_fresh_table(tmp_path, clock):
    """둘째 단계에서 펼 때는 팔이 움직인 뒤라 새 작업대를 받아 다시 한다."""
    said: list = []
    hub = make_hub(tmp_path, joints=FOLDED_1)
    world = SkillWorld(steps=(STEP, STEP))
    seen = []
    first = {"done": False}
    real = world.run_steps

    def run_steps(steps, ws, arms, cancelled):
        seen.append(ws)
        if not first["done"] and len(steps) == 2:  # 첫 단계는 다른 팔이 했다고 친다
            first["done"] = True
            t = time.time()
            return [SkillResult("SUCCESS", None, {}, t, t), *real(steps[1:], ws, arms, cancelled)]
        return real(steps, ws, arms, cancelled)

    world.run_steps = run_steps
    try:
        b = brain(hub, clock, said, world)
        connect(b)
        hear(b, clock, GIVE)
        finish(b, hub)
        assert said[-1] == "다 했어요.", said
        assert len(seen) == 2 and seen[1] is world.ws  # 편 뒤 새로 받은 작업대
    finally:
        hub.close()
