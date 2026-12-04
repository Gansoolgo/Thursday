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
from app.ui import devices as dv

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


def _reg():
    return dv.Registry()


def test_start_job_runs_in_thread_and_screen_does_not_wait():
    import threading

    reg, gate = _reg(), threading.Event()

    def work(cancelled, picked):
        gate.wait(2)  # 팔이 움직이는 중
        return ["done", cancelled()]

    started, m = dv.start_job("t", work, reg, heartbeat_s=None)
    assert started == "STARTED" and m["done"] is False  # 기다리지 않고 돌아옴
    assert (
        dv.start_job("t2", work, reg, heartbeat_s=None)[0] == "BUSY"
    )  # 도는 동안 다른 동작은 막음
    m["cancel"] = True  # stop_all 이 하는 일
    gate.set()
    _wait_done(m)
    assert m["out"] == ["done", True] and m["error"] is None


def test_start_job_keeps_exception():
    reg = _reg()

    def work(cancelled, picked):
        raise RuntimeError("bus")

    _, m = dv.start_job("t", work, reg, heartbeat_s=None)
    _wait_done(m)
    assert m["error"] == "RuntimeError: bus" and m["out"] is None
    assert (
        dv.start_job("t", lambda c, a: 1, reg, heartbeat_s=None)[0] == "STARTED"
    )  # 끝났으면 다시 시작 가능


def _wait_done(m, timeout=2.0):
    import time

    t = time.time() + timeout
    while not m["done"] and time.time() < t:
        time.sleep(0.01)
    assert m["done"]


def test_stop_all_cancels_running_job(monkeypatch):
    reg = _reg()
    monkeypatch.setattr(dv, "registry", lambda: reg)
    reg.motion = {"done": False, "cancel": False}
    dv.stop_all()
    assert reg.motion["cancel"] is True


class _Arm:
    def __init__(self, arm_id, ok=True):
        self.arm_id, self.ok = arm_id, ok


def test_skill_arms_only_connected_followers_without_teleop():
    arms = {
        "follower_a": _Arm("follower_1"),
        "leader_a": _Arm("leader_1"),
        "follower_b": _Arm("follower_2"),
    }
    got = dv.skill_arms(arms, {})
    assert set(got) == {"follower_1", "follower_2"}
    got = dv.skill_arms(arms, {"b": True})  # 팔 2 원격조작 중 → 빼기
    assert set(got) == {"follower_1"}
    arms["follower_a"] = _Arm("follower_1", ok=False)
    assert set(dv.skill_arms(arms, {})) == {"follower_2"}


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


class _MotionArm:
    ok, stopped, role, arm_id = True, False, "follower", "follower_1"

    def __init__(self):
        self.released = 0

    def release_stop(self):
        self.released += 1


def _busy_reg(monkeypatch):
    reg = dv.Registry()
    reg.motion = {"slot": "skill", "done": False, "cancel": True}
    monkeypatch.setattr(dv, "registry", lambda: reg)
    return reg


def test_release_waits_until_job_ends(monkeypatch):
    reg = _busy_reg(monkeypatch)
    a = _MotionArm()
    reg.arms["follower_a"] = a
    assert dv.release_all() is False and a.released == 0  # 정지된 단계가 다시 움직이지 않게
    reg.motion["done"] = True
    assert dv.release_all() is True and a.released == 1


def test_teleop_refused_while_job_runs(monkeypatch):
    reg = _busy_reg(monkeypatch)
    msg = dv.teleop_set("a", True)
    assert "원격조작을 켤 수 없습니다" in msg and reg.teleop["a"] is False


def test_manual_motion_refused_while_job_runs(monkeypatch):
    reg = _busy_reg(monkeypatch)
    reg.arms["follower_a"] = _MotionArm()
    assert dv.start_motion("follower_a", [[0.0] * 6], 10.0, "t") == "BUSY"


def test_job_result_shown_like_manual_motion():
    reg = dv.Registry()
    ok = SkillResult("HOLD", "STATE_INVALID", {}, 1.0, 2.0)
    _, m = dv.start_job("t", lambda c, a: [ok], reg, heartbeat_s=None)
    _wait_done(m)
    assert m["res"] == "HOLD"


class _SS(dict):
    """st.session_state 처럼 ss.get · ss.x = 둘 다 되는 가짜."""

    def __getattr__(self, k):
        return self[k]

    def __setattr__(self, k, v):
        self[k] = v


def _live_ss(monkeypatch, **page):
    from app.ui import pages_auto as pa

    stopped = []
    monkeypatch.setattr(pa.dv, "stop_all", lambda: stopped.append(1))
    L = {"task": "block_a", "t0": 0.0, "fsm": "IDLE", "stream": []}
    L["job"] = {"m": {"done": False}}
    ss = _SS(live=L, sec="task", grp=99, item="live", task="block_a", **page)
    monkeypatch.setattr(pa.st, "session_state", ss)
    return pa, ss, L, stopped


def test_guard_away_keeps_running_on_live_page(monkeypatch):
    pa, ss, L, stopped = _live_ss(monkeypatch)
    pa.guard_away()
    assert stopped == [] and not ss.get("estop")


def test_guard_away_stops_arm_once_when_leaving_live_page(monkeypatch):
    pa, ss, L, stopped = _live_ss(monkeypatch)
    ss["sec"] = "common"  # 다른 화면으로 감 → 손 감지가 꺼짐
    pa.guard_away()
    pa.guard_away()
    assert stopped == [1] and ss.estop is True
    assert L["stream"][-1]["f"] == "ESTOP"


# ---------- 재검토 반영 (#180) ----------
def test_job_stops_arm_when_screen_goes_silent():
    import threading

    reg, gate, lost = _reg(), threading.Event(), []

    def work(cancelled, picked):
        gate.wait(2)
        return [cancelled()]

    _, m = dv.start_job("t", work, reg, heartbeat_s=0.3, on_lost=lambda: lost.append(1))
    t_end = __import__("time").time() + 2
    while not lost and __import__("time").time() < t_end:
        __import__("time").sleep(0.05)
    gate.set()
    _wait_done(m)
    assert lost == [1] and m["lost"] is True and m["out"] == [True]  # 탭이 닫힌 것처럼 → 팔 정지


def test_job_keeps_running_while_screen_beats():
    import threading
    import time

    reg, gate, lost = _reg(), threading.Event(), []

    def work(cancelled, picked):
        gate.wait(2)
        return [cancelled()]

    _, m = dv.start_job("t", work, reg, heartbeat_s=0.3, on_lost=lambda: lost.append(1))
    for _ in range(8):  # 0.8초 동안 화면이 0.1초마다 소식
        dv.job_beat(m)
        time.sleep(0.1)
    gate.set()
    _wait_done(m)
    assert lost == [] and m["out"] == [False]


def test_pick_runs_inside_reservation_and_is_passed_to_work():
    reg, seen = _reg(), []

    def pick():
        seen.append(reg.lock.locked())  # 자리 잡는 잠금 안에서 고름
        return {"follower_1": "arm"}

    _, m = dv.start_job("t", lambda c, arms: arms, reg, pick=pick, heartbeat_s=None)
    _wait_done(m)
    assert seen == [True] and m["out"] == {"follower_1": "arm"}


def test_new_job_records_finished_previous_job_first(monkeypatch):
    from app.ui import pages_auto as pa

    ss = _SS(estop=False, world_state=None)
    monkeypatch.setattr(pa.st, "session_state", ss)
    monkeypatch.setattr(pa.w, "add_trial", lambda *a, **k: None)
    monkeypatch.setattr(pa.w, "now", lambda: "t")
    done = {"done": True, "out": [], "error": None, "ms": 1, "lost": False}
    L = {"t0": 0.0, "fsm": "IDLE", "stream": [], "events": []}
    L["job"] = {"m": done, "p": {"text": "첫 말", "lat": {}}, "asked": 0, "steps": []}
    started = []
    monkeypatch.setattr(pa.dv, "start_job", lambda *a, **k: (started.append(1), ("BUSY", None))[1])
    pa._start_skills(L, {"text": "둘째 말", "plan": {"steps": []}, "lat": {}}, 0)
    assert [e["label"] for e in L["events"]][0] == "첫 말"  # 앞 실행 결과가 먼저 기록됨


def test_new_job_refused_while_previous_runs(monkeypatch):
    from app.ui import pages_auto as pa

    monkeypatch.setattr(pa.st, "session_state", _SS(estop=False))
    monkeypatch.setattr(pa.w, "add_trial", lambda *a, **k: None)
    monkeypatch.setattr(pa.w, "now", lambda: "t")
    L = {"t0": 0.0, "fsm": "IDLE", "stream": [], "events": []}
    running = {"m": {"done": False}, "p": {"text": "첫 말", "lat": {}}, "asked": 0, "steps": []}
    L["job"] = running
    monkeypatch.setattr(pa.dv, "start_job", lambda *a, **k: pytest.fail("시작하면 안 됨"))
    pa._start_skills(L, {"text": "둘째 말", "plan": {"steps": []}, "lat": {}}, 0)
    assert L["job"] is running and "앞 실행" in L["stream"][-1]["t"]


# ---------- 3차 리뷰 반영 (#180) ----------
class _StopArm:
    def __init__(self, role, log, fail=False, on_stop=None):
        self.role, self.log, self.fail, self.on_stop = role, log, fail, on_stop

    def stop(self):
        self.log.append(("stop", self.role))
        if self.on_stop:
            self.on_stop()
        if self.fail:
            raise OSError("끊김")

    def torque(self, on):
        self.log.append(("torque", on))

    def release_stop(self):
        self.log.append(("release", None))


def test_stop_all_survives_arm_list_change_and_arm_error(monkeypatch):
    reg, log = _reg(), []
    reg.arms = {
        "follower_a": _StopArm("follower", log, fail=True),
        "follower_b": _StopArm("follower", log),
        "leader_a": _StopArm("leader", log),
    }
    # 첫 팔을 세우는 사이 다른 탭이 팔을 연결 (목록이 바뀜)
    new = _StopArm("leader", log)
    reg.arms["follower_a"].on_stop = lambda: reg.arms.setdefault("leader_b", new)
    monkeypatch.setattr(dv, "registry", lambda: reg)
    dv.stop_all()
    assert log.count(("stop", "follower")) == 2 and ("torque", False) in log


def test_watchdog_default_stops_all_arms(monkeypatch):
    import threading

    reg, gate, called = _reg(), threading.Event(), []
    monkeypatch.setattr(dv, "stop_all", lambda: called.append(1))

    def work(cancelled, picked):
        gate.wait(2)
        return []

    _, m = dv.start_job("t", work, reg, heartbeat_s=0.2)  # on_lost 없음 → 실제 stop_all
    import time

    t_end = time.time() + 2
    while not called and time.time() < t_end:
        time.sleep(0.05)
    gate.set()
    _wait_done(m)
    assert called == [1] and m["lost"] is True


def test_teleop_worker_sends_nothing_after_turned_off_inside_gate():
    import threading
    import time

    gate, sends, state = threading.Lock(), [], {"on": True}
    fol = types.SimpleNamespace(stopped=False, send_joints=lambda j: sends.append(1) or True)
    w = dv.TeleopWorker(lambda: [0.0] * 6, fol, lambda: state["on"], hz=500, gate=gate)
    w.start()
    t_end = time.time() + 2
    while not sends and time.time() < t_end:
        time.sleep(0.01)
    with gate:  # 끄기 (start_job 이 같은 잠금으로 팔을 잡는 것과 같은 자리)
        state["on"] = False
        n = len(sends)
    time.sleep(0.1)
    w.stop()
    assert n > 0 and len(sends) == n  # 끈 뒤로는 한 번도 안 보냄


def test_release_if_idle_checks_and_releases_inside_lock(monkeypatch):
    reg, log = _reg(), []
    monkeypatch.setattr(dv, "registry", lambda: reg)
    a = _StopArm("follower", log)
    a.release_stop = lambda: log.append(reg.lock.locked())
    assert dv.release_if_idle(a) is True and log == [True]
    reg.motion = {"done": False}
    assert dv.release_if_idle(a) is False and log == [True]


def _auto(monkeypatch, **ss):
    from app.ui import pages_auto as pa

    monkeypatch.setattr(pa.st, "session_state", _SS(estop=False, **ss))
    monkeypatch.setattr(pa.w, "add_trial", lambda *a, **k: None)
    monkeypatch.setattr(pa.w, "now", lambda: "t")
    L = {"t0": 0.0, "fsm": "IDLE", "stream": [], "events": []}
    return pa, L


P = {"text": "말", "plan": {"steps": [STEP]}, "check": True, "lat": {}}


def test_start_skills_holds_without_hand_watch(monkeypatch):
    pa, L = _auto(monkeypatch, world_state=None)
    monkeypatch.setattr(pa.dv, "start_job", lambda *a, **k: pytest.fail("시작하면 안 됨"))
    pa._start_skills(L, dict(P), 0)  # 손 감지가 한 번도 안 돎 (카메라 · 손 모델 없음)
    assert "손 감지" in L["stream"][-1]["t"] and L["events"][-1]["res"] == "FAILED"


def test_start_skills_regates_with_current_world(monkeypatch):
    import time

    pa, L = _auto(monkeypatch, world_state={"now": 1})
    L["hand_at"] = time.time()
    seen = []

    def regate(text, plan, check, ws):
        seen.append(ws)
        return {"v": "REJECT", "at": 6, "code": "SLOT_OCCUPIED", "msg": "칸이 찼어요"}

    monkeypatch.setattr(pa.pt, "regate", regate)
    monkeypatch.setattr(pa.dv, "start_job", lambda *a, **k: pytest.fail("시작하면 안 됨"))
    pa._start_skills(L, dict(P), 0)
    assert seen == [{"now": 1}] and "SLOT_OCCUPIED" in L["stream"][-1]["t"]


def test_start_skills_runs_regated_checked_plan(monkeypatch):
    import time

    pa, L = _auto(monkeypatch, world_state={"now": 1})
    L["hand_at"] = time.time()
    checked = {"steps": [{"skill": "pick_place", "object_id": "soma_v_0#1", "slot_id": "S1"}]}
    monkeypatch.setattr(pa.pt, "regate", lambda *a: {"v": "OK", "checked": checked})
    got = {}

    def start_job(label, work, pick=None):
        got["work"] = work
        return "STARTED", {"done": False}

    monkeypatch.setattr(pa.dv, "start_job", start_job)
    pa._start_skills(L, dict(P), 0)
    assert L["job"]["steps"] == checked["steps"]


def test_hand_guard_stops_once_when_hand_watch_stops(monkeypatch):
    pa, L = _auto(monkeypatch)
    stopped = []
    monkeypatch.setattr(pa.dv, "stop_all", lambda: stopped.append(1))
    job = {"m": {"done": False}}
    pa._hand_guard(L, job)
    pa._hand_guard(L, job)
    assert stopped == [1] and pa.st.session_state.estop is True


def test_hand_guard_keeps_running_while_hand_watch_runs(monkeypatch):
    import time

    pa, L = _auto(monkeypatch)
    L["hand_at"] = time.time()
    monkeypatch.setattr(pa.dv, "stop_all", lambda: pytest.fail("세우면 안 됨"))
    pa._hand_guard(L, {"m": {"done": False}})
