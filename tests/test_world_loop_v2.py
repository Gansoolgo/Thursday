# ruff: noqa: F811, F401  (test_brain_v2 의 fixture 를 가져다 쓴다)
"""한방 v2 작업대 보기 스레드 (app/core/world_loop.py, WBS 4.4).

mock 팔 · 가짜 화면 · 가짜 분할(test_vision_world_state.py 방식)로만 돈다.
실제 로봇 명령은 실행하지 않는다 (AGENTS 3 · 4번). 확인하는 것:
- 정상: 3프레임 규칙을 지키며 World State 를 낸다 (같은 SlotFilter).
- 카메라 끊김 · 오래된 화면 · 같은 화면 · 모델 없음 · 추론 오류 · 느린 추론 · 스레드 예외 ·
  팔이 움직인 뒤 → 두뇌에 None. valid=False → valid=False 그대로.
- 두뇌가 그 World State 로 "T 조각 줘" → 계획 → Gate OK → '응' 뒤 검사한 단계
  (팔은 mock, 실행은 가짜).
"""

import time

import numpy as np
import pytest
from test_brain_v2 import (  # noqa: F401 — 같은 가짜 부품 · 도우미를 쓴다
    Clock,
    clock,
    finish,
    hub,
    said,
    voice,
    wait_until,
)
from test_vision_world_state import CAM, RGB, SIZE, H, piece_mask

from app.core import brain as br
from app.core import world_loop as wl
from app.core.config_v2 import from_dict, load
from app.core.types import WorldState
from app.ui import slots as sl
from app.ui.v2 import runtime, server
from app.vision import world_state as vw

SLOTS = sl.soma_slots()  # config/slots_soma.yaml 그대로 (S3 = (135, 295), H1 = (60, 130))
T_ON_S3 = ("soma_t_0", 0.9, piece_mask("soma_t", 0.0, (135.0, 295.0)))
ARMS_OK = {
    "robots": {
        "follower_1": {"state": "IDLE", "calibrated": True, "holding": None},
        "follower_2": {"state": "DISCONNECTED", "calibrated": False, "holding": None},
    },
    "hands": [],
    "estop": False,
}


class Feed:
    """frame 자리: 화면 한 장과 받은 시각."""

    def __init__(self, now=1000.0):
        self.now = now
        self.rgb, self.t = RGB, now

    def new(self, age=0.0, dt=0.5):
        self.now += dt
        self.rgb, self.t = RGB.copy(), self.now - age

    def drop(self):
        self.rgb = self.t = None

    def __call__(self):
        return self.rgb, self.t


class Seg:
    """가짜 분할: 정해 둔 검출을 돌려준다. 부른 횟수 · 오류 · 걸리는 시간을 바꿀 수 있다."""

    def __init__(self, dets=(T_ON_S3,)):
        self.dets, self.calls, self.error, self.slow = list(dets), 0, None, None
        self.pick = None  # 주면 부를 때마다 검출을 이 함수로 정한다

    def __call__(self, rgb):
        self.calls += 1
        if self.error:
            raise self.error
        if self.slow:
            self.slow()
        return list(self.pick() if self.pick else self.dets)


def make_build(seg, Hm=H):
    def build(rgb, *, timestamp, slot_filter):
        return vw.build_world_state(
            rgb, H=Hm, slots=SLOTS, image_size=SIZE, segment=seg,
            slot_filter=slot_filter, timestamp=timestamp,
        )  # fmt: skip

    return build


def loop_of(feed, seg, **kw):
    kw.setdefault("extras", lambda: ARMS_OK)
    kw.setdefault("max_age_s", 5.0)
    return wl.WorldLoop(frame=feed, build=make_build(seg), wall=lambda: feed.now, **kw)


# ---------------- 모르는 물체가 있나 (결정 13) ----------------
def test_sees_all_needs_recent_frames_without_unsure_detections():
    feed, seg = Feed(), Seg()
    loop = loop_of(feed, seg)
    assert loop.sees_all() is False  # 아직 본 것이 없음
    loop.step()
    assert loop.sees_all() is True
    seg.dets = [T_ON_S3, ("soma_l_0", 0.05, piece_mask("soma_l", 0.0, (400.0, 200.0)))]
    feed.new()
    loop.step()
    assert loop.latest()["valid"] is True  # 칸 밖이라 화면은 그대로 쓴다
    assert loop.sees_all() is False
    seg.dets = [T_ON_S3]
    for left in range(wl.SEES_ALL_KEEP, 0, -1):  # 한 화면에서 안 잡혔다고 바로 믿지 않는다
        assert loop.sees_all() is False, left
        feed.new()
        loop.step()
    assert loop.sees_all() is True


def test_sees_all_is_false_when_the_builder_does_not_count():
    class Old:  # 수를 모르는 작업대 보기
        def __init__(self, r):
            self.world, self.fits, self.notes = r.world, r.fits, r.notes

    feed, build = Feed(), make_build(Seg())
    loop = loop_of(feed, Seg())
    loop.build = lambda *a, **kw: Old(build(*a, **kw))
    assert loop.step() is True
    assert loop.sees_all() is False


def test_world_sees_all_is_none_without_a_world_loop():
    assert runtime.world_sees_all(None) is None
    assert runtime.world_sees_all(object()) is None
    loop = loop_of(Feed(), Seg())
    assert runtime.world_sees_all(loop)() is False


# ---------------- 정상 ----------------
def test_normal_frames_give_world_state_with_t_in_s3():
    feed, seg = Feed(), Seg()
    loop = loop_of(feed, seg)
    assert loop.latest() is None  # 아직 본 것이 없음
    assert loop.step() is True
    ws = loop.latest()
    WorldState.from_dict(ws)  # interfaces 1장 형식
    assert ws["valid"] is True and ws["timestamp"] == feed.t
    assert ws["slots"]["S3"]["occupied_by"] == "soma_t_0"
    assert ws["robots"]["follower_1"]["state"] == "IDLE"  # 지금 팔 값으로 채움
    st = loop.status()
    assert st["valid"] is True and st["objects"] == 1 and st["reason"] is None


def test_slot_filter_is_kept_between_frames_three_frame_rule():
    """같은 SlotFilter 를 계속 넘긴다: T 가 S3 → H1 로 옮겨도 3프레임 연속 같아야 바뀐다."""
    feed, seg = Feed(), Seg()
    loop = loop_of(feed, seg)
    loop.step()
    seg.dets = [("soma_t_0", 0.9, piece_mask("soma_t", 0.0, (60.0, 130.0)))]
    for _ in range(2):  # 바뀌는 중 → valid=False, 칸 상태는 그대로
        feed.new()
        loop.step()
        ws = loop.latest()
        assert ws["valid"] is False and ws["slots"]["S3"]["occupied_by"] == "soma_t_0"
        assert "3프레임" in loop.status()["reason"]
    feed.new()
    loop.step()
    ws = loop.latest()
    assert ws["valid"] is True
    assert (
        ws["slots"]["H1"]["occupied_by"] == "soma_t_0" and ws["slots"]["S3"]["occupied_by"] is None
    )


def test_same_frame_is_not_computed_again_and_ages_out():
    feed, seg = Feed(), Seg()
    loop = loop_of(feed, seg, max_age_s=5.0)
    loop.step()
    loop.step()  # 같은 화면
    assert seg.calls == 1
    feed.now += 4.0
    assert loop.latest() is not None
    feed.now += 2.0  # 화면 시각으로 5초가 넘음 → 낡은 결과는 내지 않는다
    loop.step()
    assert seg.calls == 1 and loop.latest() is None


# ---------------- 믿을 수 없음 → None ----------------
def test_camera_lost_clears_result():
    feed, seg = Feed(), Seg()
    loop = loop_of(feed, seg)
    loop.step()
    assert loop.latest() is not None
    feed.drop()
    loop.step()
    assert loop.latest() is None and "화면이 없어요" in loop.status()["reason"]


def test_stale_frame_is_not_used():
    feed, seg = Feed(), Seg()
    loop = loop_of(feed, seg, max_age_s=5.0)
    loop.step()
    feed.new(age=6.0)  # 카메라가 멈춰 6초 전 화면
    loop.step()
    assert seg.calls == 1 and loop.latest() is None
    assert "멈췄어요" in loop.status()["reason"]


def test_slow_inference_result_is_dropped():
    """계산하는 동안 화면이 낡으면 (화면 시각 기준) 결과를 내지 않는다."""
    feed, seg = Feed(), Seg()
    loop = loop_of(feed, seg, max_age_s=5.0)
    seg.slow = lambda: setattr(feed, "now", feed.now + 6.0)
    loop.step()
    assert seg.calls == 1 and loop.latest() is None
    assert "느려서" in loop.status()["reason"]


def test_valid_false_is_passed_as_valid_false():
    """점수 미달 검출이 칸에 있음 → World State 만들기가 valid=False → 그대로 (Gate 가 거절)."""
    feed = Feed()
    seg = Seg([("soma_t_0", 0.4, T_ON_S3[2])])
    loop = loop_of(feed, seg)
    loop.step()
    ws = loop.latest()
    assert ws is not None and ws["valid"] is False
    assert "못 믿는 화면" in loop.status()["reason"]


def test_bad_calibration_gives_valid_false():
    feed, seg = Feed(), Seg()
    loop = wl.WorldLoop(
        frame=feed, build=make_build(seg, Hm=None), extras=lambda: ARMS_OK, wall=lambda: feed.now
    )
    loop.step()
    assert loop.latest()["valid"] is False


def test_inference_error_inside_segmenter_gives_valid_false():
    """분할 함수 오류는 world_state.py 가 잡아 valid=False 로 둔다."""
    feed, seg = Feed(), Seg()
    seg.error = RuntimeError("NPU 오류")
    loop = loop_of(feed, seg)
    loop.step()
    assert loop.latest()["valid"] is False


def test_build_error_clears_result_and_keeps_running():
    feed, seg = Feed(), Seg()
    loop = loop_of(feed, seg)
    loop.step()
    calls = []

    def broken(rgb, **kw):
        calls.append(1)
        raise RuntimeError("계산 오류")

    loop.build = broken
    feed.new()
    assert loop.step() is True  # 다음 화면에서 다시 해 본다
    assert loop.latest() is None and "오류" in loop.status()["reason"]


@pytest.mark.parametrize("err", [FileNotFoundError("best.xml"), wl.Unavailable("보정 없음")])
def test_missing_model_or_calibration_stops_loop(err):
    feed = Feed()

    def build(rgb, **kw):
        raise err

    loop = wl.WorldLoop(frame=feed, build=build, wall=lambda: feed.now)
    assert loop.step() is False
    assert loop.latest() is None and "못 해요" in loop.status()["reason"]


def test_arm_moving_hides_result_until_new_frame_after_moving():
    """팔이 움직인 뒤에는 움직이기 전 화면의 결과를 내지 않는다 (작업대가 바뀌었을 수 있다)."""
    feed, seg = Feed(), Seg()
    moving = [False]
    loop = loop_of(feed, seg, moving=lambda: moving[0])
    loop.step()
    assert loop.latest() is not None
    moving[0] = True
    feed.new()
    loop.step()
    assert seg.calls == 1  # 움직이는 동안은 보지 않는다
    assert loop.latest() is None
    moving[0] = False
    assert loop.latest() is None  # 움직이기 전 화면
    feed.new(dt=0.4)
    loop.step()
    assert loop.latest() is None  # 멈춘 뒤 settle_s(0.5초) 안에 찍힌 화면도 쓰지 않는다
    feed.new(dt=0.4)
    loop.step()
    assert loop.latest() is not None


def test_moving_arm_in_extras_makes_valid_false():
    feed, seg = Feed(), Seg()
    ex = {**ARMS_OK, "robots": {**ARMS_OK["robots"]}}
    ex["robots"]["follower_1"] = {"state": "MOVING", "calibrated": True, "holding": None}
    loop = loop_of(feed, seg, extras=lambda: ex)
    loop.step()
    assert loop.latest()["valid"] is False


def test_extras_error_gives_none():
    feed, seg = Feed(), Seg()

    def bad():
        raise RuntimeError("허브 오류")

    loop = loop_of(feed, seg, extras=bad)
    loop.step()
    assert loop.latest() is None


def test_thread_exception_and_death_give_none():
    """스레드: 예외가 나도 돌고, 죽거나 멈추면 결과를 내지 않는다."""
    feed, seg = Feed(), Seg()
    loop = loop_of(feed, seg, period_s=0.01)
    feed.now = time.time()
    feed.t = feed.now
    loop.wall = time.time
    loop.start()
    assert wait_until(lambda: loop.latest() is not None)
    boom = [0]

    def frame():
        boom[0] += 1
        raise RuntimeError("frame 오류")

    loop.frame = frame
    assert wait_until(lambda: boom[0] >= 2)  # 예외 뒤에도 계속 돈다
    assert loop.latest() is None and "오류" in loop.status()["reason"]
    loop.frame = feed
    loop.stop()
    assert loop.latest() is None and loop.status()["on"] is False


def test_no_build_means_off():
    loop = wl.WorldLoop(frame=lambda: (None, None), build=None)
    loop.start()
    assert loop.status()["on"] is False and loop.latest() is None


# ---------------- 런타임 연결 ----------------
def test_world_extras_fills_arms_hands_estop(hub):
    b = br.Brain(hub, br.default_parts(load()), clock=Clock(), spawn=lambda fn: fn())
    b.eyes([(320, 240)], t=b.clock())
    ex = runtime.world_extras(hub, b, H, frozenset({"follower_1"}))
    assert ex["robots"]["follower_1"] == {"state": "IDLE", "calibrated": True, "holding": None}
    assert ex["robots"]["follower_2"]["state"] == "DISCONNECTED"
    (hand,) = ex["hands"]
    assert hand["zone"] == "robot" and 0 < hand["pose_mm"][0] < 600
    assert ex["estop"] is False
    hub.stop_all()
    assert runtime.world_extras(hub, b, H)["robots"]["follower_1"]["state"] == "ESTOP"


def test_top_frame_reads_hub_top_camera(hub):
    assert runtime._top_frame(hub) == (None, None)  # 위 카메라 연결 안 됨


def test_build_world_real_without_model_stops_and_brain_holds(hub, monkeypatch, tmp_path):
    """실장비 모양: 보정이 없으면 스레드는 멈추고 두뇌의 World State 는 None."""
    monkeypatch.setattr(vw, "load_top_h", lambda cfg=None: (None, None, "카메라 보정 파일 없음"))
    feed = Feed(now=time.time())
    monkeypatch.setattr(runtime, "_top_frame", lambda h: feed())
    assert hub.connect_cam("top", "usb:4").ok  # 결과는 그 연결에 묶인다 (R6-F4)
    b = runtime.build_brain(
        load(), hub, log_dir=None, record_dir=tmp_path,
        world=runtime.build_world(load(), hub, mock=False),
    )  # fmt: skip
    assert b.world_loop.step() is False
    assert "보정 파일 없음" in b.world_loop.status()["reason"]
    assert b.parts.world_state() is None


def test_mock_world_sample_has_t_on_s3(hub, tmp_path):
    b = runtime.build_brain(
        load(), hub, log_dir=None, record_dir=tmp_path,
        world=runtime.build_world(load(), hub, mock=True),
    )  # fmt: skip
    ws = b.parts.world_state()
    WorldState.from_dict(ws)
    assert ws["valid"] is True and ws["slots"]["S3"]["occupied_by"] == "soma_t_0"
    assert ws["robots"]["follower_1"]["state"] == "IDLE"


def test_server_starts_stops_world_loop_and_shows_status(hub, tmp_path):
    b = runtime.build_brain(
        load(), hub, log_dir=None, record_dir=tmp_path,
        world=runtime.build_world(load(), hub, mock=True),
    )  # fmt: skip
    s = server.ScreenServer(b, tick_s=None)
    s.start()
    assert b.world_loop.running
    import json

    msg = json.loads(s.state_message())
    assert msg["snapshot"]["world"]["objects"] == 1
    assert msg["snapshot"]["world_state"] is True
    s.shutdown()
    assert not b.world_loop.running


# ---------------- 두뇌 끝까지: "T 조각 줘" → 계획 → Gate OK ----------------
def test_brain_plans_give_t_with_camera_world_state_gate_ok(hub, clock, said):
    """카메라식 World State(soma_t_0 이 S3) 로 실제 계획기(규칙) · 실제 Gate 가 OK.

    '응' 뒤에는 Gate 가 검사한 단계(soma_t_0 건네기)가 실행 자리로 간다 (실행은 가짜, 팔은 mock).
    """
    feed, seg = Feed(now=time.time()), Seg()
    b_holder = {}
    loop = wl.WorldLoop(
        frame=feed,
        build=make_build(seg),
        extras=lambda: runtime.world_extras(hub, b_holder["b"], H, frozenset({"follower_1"})),
        wall=time.time,
    )
    real = br.default_parts(load(), world_state=loop.latest)
    ran = []
    parts = br.Parts(
        plan=real.plan,
        gate=real.gate,
        run_steps=lambda steps, ws, arms, cancelled: ran.append((steps, ws, sorted(arms))) or [],
        context=real.context,
        world_state=real.world_state,
        layout=real.layout,
        system_command=real.system_command,
    )
    b = b_holder["b"] = br.Brain(
        hub, parts, config=from_dict(None), speak=said.append, clock=clock,
        spawn=lambda fn: fn(),
    )  # fmt: skip
    b.eyes([], t=clock.t)
    feed.t = feed.now = time.time()
    assert loop.step() is True and loop.latest()["valid"] is True
    assert voice(b, "T 조각 줘", clock) == "robot"
    assert b.question is not None and b.question["kind"] == "plan", said[-1]
    assert voice(b, "응", clock) == "answer"
    finish(b, hub)
    (steps, ws, arms) = ran[0]
    assert steps == [{"skill": "hand_over", "object_id": "soma_t_0", "slot_id": None}]
    assert ws["slots"]["S3"]["occupied_by"] == "soma_t_0" and arms == ["follower_1"]


def test_brain_holds_when_world_loop_has_no_result(hub, clock, said):
    """카메라 결과가 없으면(None) 두뇌는 계획은 세워도 실행하지 않는다."""
    loop = wl.WorldLoop(frame=lambda: (None, None), build=make_build(Seg()))
    loop.step()
    real = br.default_parts(load(), world_state=loop.latest)
    b = br.Brain(
        hub, real, config=from_dict(None), speak=said.append, clock=clock, spawn=lambda fn: fn()
    )
    b.eyes([], t=clock.t)
    voice(b, "T 조각 줘", clock)
    assert hub.motion is None
    if b.question is not None:
        voice(b, "응", clock)
    assert hub.motion is None
    assert "작업대 칸 상태를 아직 몰라요" in said[-1], said


def test_camera_numpy_is_not_kept():
    """화면을 결과에 담지 않는다 (World State dict 만)."""
    feed, seg = Feed(), Seg()
    loop = loop_of(feed, seg)
    loop.step()
    assert not any(isinstance(v, np.ndarray) for v in loop._result.values())
    assert CAM is not None


def test_mock_follower_starts_inside_checked_area():
    """--mock 팔로워 1 의 시작 자세는 확인 범위 안 (관절 0° 면 Skill 이 OUT_OF_REACH 로 멈춤)."""
    from app.skills import motion as mo

    h = runtime.build_mock_hub(load())
    try:
        assert h.connect_arm("follower_a", "MOCK-follower_a").ok
        q = h.arms["follower_a"].read_joints()
        x, y, z = mo.tip_mat("follower_1", q[:5])
        assert mo.inside(mo.CHECKED_AREA["follower_1"], x, y) and z > 25.0
    finally:
        h.close()


def test_mock_gripper_stops_as_if_holding_a_piece():
    """grip_hold_pct: 닫으면 그 값에서 멈추고, 열면 다시 열린다 (기본은 끝까지 닫힘)."""
    from app.hw.mock_arm import MockSO101Arm

    a = MockSO101Arm("P", "follower", "follower_1", grip_hold_pct=15.0)
    a.connect()
    q = a.read_joints()
    assert a.move_joints(q[:5] + [40.0], 100) == "SUCCESS"
    assert a.move_joints(q[:5] + [5.0], 100) == "SUCCESS" and a.read_joints()[5] == 15.0
    assert a.move_joints(q[:5] + [40.0], 100) == "SUCCESS" and a.read_joints()[5] == 40.0
    plain = MockSO101Arm("P", "follower")
    plain.connect()
    assert plain.move_joints(q[:5] + [5.0], 100) == "SUCCESS" and plain.read_joints()[5] == 5.0


def test_mock_gripper_releases_and_picks_the_next_piece():
    """release_on_open (--mock): 쥔 뒤 열면 빠지고, 빈 집게를 닫았다 열면 다음 조각 (12/09)."""
    from app.hw.mock_arm import MockSO101Arm

    a = MockSO101Arm("P", "follower", "follower_1", grip_hold_pct=15.0, release_on_open=True)
    a.connect()
    q = a.read_joints()[:5]
    grips = []
    for g in (40.0, 5.0, 40.0, 5.0, 40.0, 5.0):  # 열기 · 집기 · 놓기 · 빈 집게 닫기 · 열기 · 집기
        assert a.move_joints([*q, g], 100) == "SUCCESS"
        grips.append(a.read_joints()[5])
    assert grips == [40.0, 15.0, 40.0, 5.0, 40.0, 15.0]
    a.grip_state = "empty"
    assert a.send_joints([*q, 40.0]) and a.grip_state is None  # 원격조작 — 빈 집게 기록 지움
    a.grip_state = "empty"
    assert a.torque(False) and a.grip_state is None  # 토크 끔 — 손으로 움직일 수 있음


def test_mock_hand_over_t_runs_to_the_end():
    """--mock 팔로워 1 · 샘플 World State 로 "T 조각 줘" 건네기가 끝까지 돈다 (가짜 팔).

    놓은 뒤 결과 확인(observe)이 없으면 HOLD STATE_INVALID (verified False) — 12/04 실물과 같다.
    """
    from app.skills import registry

    h = runtime.build_mock_hub(load())
    try:
        assert h.connect_arm("follower_a", "MOCK-follower_a").ok
        ws = runtime.mock_world()
        ws["robots"] = ARMS_OK["robots"]
        step = {"skill": "hand_over", "object_id": "soma_t_0", "slot_id": None}
        (r,) = registry.run_steps([step], ws, h.skill_arms(), lambda: False)
        obs = r.observations
        assert obs["run_status"] == "DONE" and obs["placed_on"] == "H1", obs
        assert (r.status, r.failure_code, obs["verified"]) == ("HOLD", "STATE_INVALID", False)
    finally:
        h.close()


# ---------------- R6 리뷰 지적 (Codex) ----------------
T_ON_H1 = ("soma_t_0", 0.9, piece_mask("soma_t", 0.0, (60.0, 130.0)))


def step_until(loop, cond, timeout=4.0):
    """스레드 없이 step() 을 되풀이해 cond 가 참이 되기를 기다린다 (가짜 카메라 화면은 계속 옴)."""
    end = time.time() + timeout
    while time.time() < end:
        loop.step()
        if cond():
            return True
        time.sleep(0.03)
    return cond()


@pytest.fixture
def cam_rig(monkeypatch, tmp_path):
    """가짜 장비: 팔로워 1 · 위 카메라 (둘 다 mock, 빈 화면) · 실제 build_world (분할은 가짜)."""
    from types import SimpleNamespace

    monkeypatch.setattr(runtime, "WORLD_SETTLE_S", 0.1, raising=False)  # 시험을 짧게
    seg = Seg()
    monkeypatch.setattr(vw, "load_top_h", lambda cfg=None: (H, SIZE, "시험 보정"))
    monkeypatch.setattr(vw, "default_segmenter", lambda confidence=0.5: seg)
    cfg = from_dict({"safety": {"world_period_s": 0.2}})
    h = runtime.build_mock_hub(cfg)
    assert h.connect_arm("follower_a", "MOCK-follower_a").ok
    assert h.connect_cam("top", "usb:4").ok
    h.cams["top"].set_frame(RGB)
    b = runtime.build_brain(
        cfg, h, log_dir=None, record_dir=tmp_path,
        world=runtime.build_world(cfg, h, mock=False),
    )  # fmt: skip
    assert wait_until(lambda: h.joints("follower_a") is not None)
    yield SimpleNamespace(hub=h, brain=b, loop=b.world_loop, seg=seg, cfg=cfg)
    b.world_loop.stop()
    h.close()


@pytest.mark.slow
def test_r6_f1_job_reads_new_frames_after_arm_stops_and_runs_step_two(cam_rig):
    """R6-F1: 작업(hub.busy) 중이어도 팔이 멈췄으면 새 화면을 읽는다.

    hub.start_job 으로 두 단계 계획을 돌리면, 1단계 건네기는 놓은 뒤 새 화면으로 확인(verified)하고
    2단계도 새 World State 로 시작한다 (예전: 작업 내내 None → 1단계 HOLD STATE_INVALID).
    가짜 분할은 작업 중 화면이면 T 를 H1 에 둔다 (놓은 뒤 모습). 2단계(H1 → S3)는 새로 본 H1
    자리에서 집으려다 확인 범위 밖이라 계획 단계에서 멈춘다 (팔은 움직이지 않음).
    """
    r = cam_rig
    r.seg.pick = lambda: [T_ON_H1] if r.hub.busy() else [T_ON_S3]
    r.loop.start()
    assert wait_until(lambda: (r.loop.latest() or {}).get("valid") is True, timeout=5)
    ws = r.brain.parts.world_state()
    assert ws["slots"]["S3"]["occupied_by"] == "soma_t_0"
    give = {"skill": "hand_over", "object_id": "soma_t_0", "slot_id": None}
    steps = [give, {"skill": "pick_place", "object_id": "soma_t_0", "slot_id": "S3"}]
    started, m = r.hub.start_job(
        "시험",
        lambda cancelled, arms: r.brain.parts.run_steps(steps, ws, arms, cancelled),
        pick=r.hub.skill_arms,
        heartbeat_s=None,
    )
    assert started == "STARTED"
    assert wait_until(lambda: m["done"], timeout=30)
    out = m["out"]
    assert out[0].status == "SUCCESS", out[0]
    assert out[0].observations["verified"] is True
    assert len(out) == 2, out  # 2단계도 새 World State 로 시작함
    assert (out[1].failure_code, out[1].observations.get("stage")) == ("OUT_OF_REACH", "plan")


def test_r6_f2_frame_after_arm_moved_between_polls_is_not_used(cam_rig):
    """R6-F2: 팔이 움직였다 멈춘 뒤(작업 · 원격조작 표시는 꺼짐) 바로 본 화면은 쓰지 않는다.

    움직임을 폴링 순간의 표시가 아니라 관절값 변화로 본다 (화면을 찍은 때 움직였는지).
    """
    r = cam_rig
    assert step_until(r.loop, lambda: r.loop.latest() is not None)
    a = r.hub.arms["follower_a"]
    q = a.read_joints()
    assert a.move_joints([q[0] + 5.0] + q[1:], 100) == "SUCCESS"  # 가짜 팔 (원격조작 흉내)
    assert wait_until(lambda: abs(r.hub.joints("follower_a")[0] - q[0]) > 4.0)
    assert not r.hub.busy() and not any(r.hub.teleop.values())
    time.sleep(0.05)  # 새 화면이 들어온다
    r.loop.step()
    assert r.loop.latest() is None
    assert "움직" in r.loop.status()["reason"]
    assert step_until(r.loop, lambda: r.loop.latest() is not None)  # 멈춘 뒤 새 화면은 쓴다


@pytest.mark.slow
def test_r6_f3_dropped_frame_does_not_confirm_slot_change():
    """R6-F3: 버린 화면(느린 추론)은 칸 상태 필터에 남지 않고, 연속을 끊는다."""
    feed, seg = Feed(), Seg()
    loop = loop_of(feed, seg, max_age_s=5.0)
    loop.step()
    seg.dets = [T_ON_H1]
    for _ in range(2):  # 바뀐 모습 2장 (아직 안 바꿈)
        feed.new()
        loop.step()
    feed.new()
    seg.slow = lambda: setattr(feed, "now", feed.now + 6.0)  # 3장째는 느려서 버림
    loop.step()
    assert loop.latest() is None and "느려서" in loop.status()["reason"]
    seg.slow = None
    feed.new()
    loop.step()
    ws = loop.latest()
    assert ws["valid"] is False and ws["slots"]["S3"]["occupied_by"] == "soma_t_0"
    for _ in range(2):  # 끊긴 뒤 다시 3장 연속이면 바뀐다
        feed.new()
        loop.step()
    ws = loop.latest()
    assert ws["valid"] is True and ws["slots"]["H1"]["occupied_by"] == "soma_t_0"


def test_r6_f4_top_camera_disconnect_invalidates_result_at_once(cam_rig):
    """R6-F4: 위 카메라가 끊기면 다음 step() 전에도 결과를 내지 않는다.

    다시 연결해도 앞 연결의 결과는 쓰지 않고, 계산하는 사이 끊긴 화면의 결과도 내지 않는다.
    """
    r = cam_rig
    assert step_until(r.loop, lambda: r.loop.latest() is not None)
    r.hub.disconnect_cam("top")
    assert r.loop.latest() is None
    assert r.hub.connect_cam("top", "usb:4").ok
    r.hub.cams["top"].set_frame(RGB)
    assert r.loop.latest() is None  # 새 연결로 아직 안 봄
    assert step_until(r.loop, lambda: r.loop.latest() is not None)
    r.seg.slow = lambda: r.hub.disconnect_cam("top")  # 계산하는 사이 끊김
    time.sleep(0.05)
    r.loop.step()
    r.seg.slow = None
    assert r.loop.latest() is None


def test_r6_f5_first_skill_rechecks_world_state_age(hub, monkeypatch, tmp_path):
    """R6-F5: Gate 뒤 작업 시작을 기다리는 사이 World State 가 낡으면 첫 Skill 을 시작하지 않는다.

    world_fresh_s=1, 작업 시작 직전 2초가 지남(화면 시각 기준). 손 감지는 계속 신선하다.
    """
    from app.skills import registry

    ran = []
    monkeypatch.setattr(registry, "run_steps", lambda *a, **k: ran.append(a) or [])
    feed, seg = Feed(now=time.time()), Seg()
    cfg = from_dict({"safety": {"world_fresh_s": 1}})
    said = []

    def world(b):
        return wl.WorldLoop(
            frame=feed,
            build=make_build(seg),
            extras=lambda: runtime.world_extras(hub, b, H, frozenset({"follower_1"})),
            wall=lambda: feed.now,
            max_age_s=cfg.world_fresh_s,
        )

    b = runtime.build_brain(cfg, hub, log_dir=None, record_dir=tmp_path, world=world)
    b.speak, b.spawn = said.append, (lambda fn: fn())
    assert b.world_loop.step() is True and b.world_loop.latest()["valid"] is True
    orig = hub.start_job

    def late_start(*a, **k):  # 잠금을 기다리는 사이 2초 지남
        feed.now += 2.0
        return orig(*a, **k)

    monkeypatch.setattr(hub, "start_job", late_start)

    def say(text):
        b.eyes([], t=time.time())  # 손 감지는 계속 신선
        return b.hear(br.Utterance(text, "voice", started_at=time.time()))

    assert say("T 조각 줘") == "robot"
    assert b.question is not None and b.question["kind"] == "plan", said
    assert say("응") == "answer"
    assert wait_until(lambda: hub.motion is not None and hub.motion["done"])
    assert ran == []  # 낡은 World State 로 Skill 을 시작하지 않음
    (res,) = hub.motion["out"]
    assert (res.status, res.failure_code) == ("HOLD", "STATE_INVALID")


def test_r6_f6_restart_waits_until_old_thread_ends():
    """R6-F6: 멈출 때 계산이 길어 스레드가 남으면, 그 스레드가 끝날 때까지 다시 켜지 않는다."""
    import threading

    gate, entered = threading.Event(), threading.Event()
    active, peak = [0], [0]
    inner = make_build(Seg())

    def build(rgb, *, timestamp, slot_filter):
        active[0] += 1
        peak[0] = max(peak[0], active[0])
        entered.set()
        gate.wait(5)
        active[0] -= 1
        return inner(rgb, timestamp=timestamp, slot_filter=slot_filter)

    loop = wl.WorldLoop(
        frame=lambda: (RGB, time.time()),
        build=build,
        extras=lambda: ARMS_OK,
        period_s=0.01,
    )
    loop.join_s = 0.05
    loop.start()
    assert entered.wait(2)
    old = loop._thread
    loop.stop()  # 계산이 막혀 있어 스레드가 남는다
    loop.start()
    time.sleep(0.1)
    gate.set()
    assert wait_until(lambda: not old.is_alive(), timeout=2)  # 앞 스레드는 끝난다
    assert peak[0] == 1  # 두 스레드가 같이 계산하지 않음
    assert loop.latest() is None  # 멈춘 뒤 앞 스레드가 결과를 내지 않음
    loop.start()  # 앞 스레드가 끝났으니 다시 켜진다
    assert wait_until(lambda: loop.latest() is not None)
    loop.stop()
    assert not loop.running and loop.latest() is None


def test_observe_ends_at_once_when_cancelled():
    """■ 정지 · 앱 끄기 뒤에도 새 화면을 max_age_s 까지 기다리지 않는다 (R20-F9)."""
    loop = wl.WorldLoop(frame=lambda: (None, None), build=None, max_age_s=30.0)
    loop.running = True
    asked = []
    t = time.monotonic()
    assert loop.observe(cancelled=lambda: asked.append(1) or len(asked) > 2) is None
    assert time.monotonic() - t < 5.0 and len(asked) == 3


def test_restart_chain_keeps_clear_sightings():
    """팔이 움직여 연속 횟수를 버려도 잘 보인 자세의 기억은 남는다 (가림, 12/16)."""
    from app.core.world_loop import _restart_chain

    f = vw.SlotFilter()
    f.sights["soma_t"] = "본 것"
    assert _restart_chain(f).sights == {"soma_t": "본 것"}
