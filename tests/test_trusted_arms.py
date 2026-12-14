# ruff: noqa: F811  (test_brain_v2 의 fixture 를 가져다 쓴다)
"""팔 쪽별 믿음: trusted_arms · unsettled_slots (결정 1-3 · 1-4 · 2-1).

가짜 화면 · 가짜 분할만 쓴다. 켰을 때만 값이 나오고, valid 의 뜻은 켜도 그대로다.
"""

from types import SimpleNamespace

import numpy as np
import pytest
from test_brain_v2 import hub  # noqa: F401
from test_vision_world_state import RGB, SIZE, H, piece_mask
from test_world_loop_v2 import ARMS_OK, SLOTS, Feed, Seg

from app.core import world_loop as wl
from app.core.config_v2 import from_dict, load
from app.core.types import WorldState
from app.core.world_loop import SampleWorld, WorldLoop, apply_extras
from app.ui.v2 import runtime
from app.vision import side_assist as sa
from app.vision import world_state as vw

A1, A2 = "follower_1", "follower_2"
SIDES = vw.load_sides()
XY = {s.id: tuple(s.center_mm[:2]) for s in SLOTS}
LEFT, RIGHT = "S3", next(s for s in ("S7", "S6", "S5") if XY[s][0] > 300)


def at(cls, slot, score=0.9, yaw=0.0):
    return (f"{cls}_0", score, piece_mask(cls, yaw, XY[slot]))


T_LEFT, Z_RIGHT = at("soma_t", LEFT), at("soma_z", RIGHT)


def build(dets, f=None, moving=(), sides=SIDES, **kw):
    return vw.build_world_state(
        RGB, H=H, slots=SLOTS, image_size=SIZE, segment=lambda rgb: list(dets),
        slot_filter=f, timestamp=1.0, sides=sides, moving_arms=moving, **kw,
    )  # fmt: skip


def owner(w, slot):
    return w["slots"][slot]["occupied_by"]


# ---------------- 화면 한 장 ----------------
def test_split_is_x300():
    assert SIDES == vw.ArmSides(300.0, A1, A2)
    assert (SIDES.of(300.0), SIDES.of(300.1)) == (A1, A2)


def test_off_gives_no_new_values():
    w = build([T_LEFT], sides=None).world
    assert "trusted_arms" not in w and "unsettled_slots" not in w
    ws = WorldState.from_dict(w)
    assert ws.trusted_arms is None and ws.unsettled_slots == []


def test_still_arms_trust_both_sides():
    w = build([T_LEFT, Z_RIGHT]).world
    assert w["valid"] and w["trusted_arms"] == [A1, A2] and w["unsettled_slots"] == []


def test_moving_arm_side_only_is_untrusted():
    w = build([T_LEFT, Z_RIGHT], vw.SlotFilter(), {A1}).world
    assert w["valid"] is False and w["trusted_arms"] == [A2]
    assert owner(w, RIGHT) == "soma_z_0"
    assert owner(w, LEFT) is None  # 못 믿는 쪽은 세지 않는다
    WorldState.from_dict(w)


@pytest.mark.parametrize("kw", [{"moving": {A1, A2}}, {"moving": {"other"}}])
def test_both_or_unknown_arm_moving_trusts_nothing(kw):
    assert build([T_LEFT], **kw).world["trusted_arms"] == []


def test_robot_state_moving_counts_too():
    robots = {a: {"state": "IDLE", "calibrated": True, "holding": None} for a in (A1, A2)}
    robots[A2]["state"] = "MOVING"
    assert build([T_LEFT], robots=robots).world["trusted_arms"] == [A1]


def test_failures_trust_nothing():
    def broken(rgb):
        raise RuntimeError("모델")

    common = dict(slots=SLOTS, image_size=SIZE, sides=SIDES, timestamp=1.0)
    for w in (
        vw.build_world_state(RGB, H=H, segment=broken, **common).world,
        vw.build_world_state(RGB, H=None, segment=lambda r: [], **common).world,
        vw.build_world_state(None, H=H, segment=lambda r: [], **common).world,
        vw.build_world_state(RGB, H=H, segment=lambda r: [], moving=True, **common).world,
    ):
        assert w["valid"] is False and w["trusted_arms"] == []


def test_blind_detection_matters_only_on_the_trusted_side():
    low = at("soma_l", LEFT, 0.3)
    assert build([low, Z_RIGHT], moving={A1}).world["trusted_arms"] == [A2]
    assert build([low, Z_RIGHT], moving={A2}).world["trusted_arms"] == []
    assert build([low, Z_RIGHT]).world["trusted_arms"] == []


def test_changing_slot_is_listed_and_nothing_else():
    f = vw.SlotFilter()
    build([T_LEFT, Z_RIGHT], f)
    for _ in range(2):
        w = build([Z_RIGHT], f).world  # 왼쪽 칸이 비었다
        assert w["valid"] is False
        assert w["trusted_arms"] == [A1, A2] and w["unsettled_slots"] == [LEFT]
    w = build([Z_RIGHT], f).world
    assert w["valid"] and w["unsettled_slots"] == [] and owner(w, LEFT) is None


def test_trusted_side_settles_while_other_arm_moves():
    f = vw.SlotFilter()
    build([T_LEFT, Z_RIGHT], f)
    got = [build([T_LEFT], f, {A1}).world for _ in range(3)]
    assert [w["unsettled_slots"] for w in got] == [[RIGHT], [RIGHT], []]
    assert owner(got[-1], RIGHT) is None and owner(got[-1], LEFT) == "soma_t_0"


def test_moving_side_restarts_its_three_frames():
    f = vw.SlotFilter()
    build([T_LEFT], f)
    build([], f)
    build([], f)  # 왼쪽이 빈 것을 2번 봄
    build([], f, {A1})  # 그 사이 팔 1 이 움직임 → 왼쪽은 처음부터
    assert build([], f).world["unsettled_slots"] == [LEFT]


def test_ghost_on_moving_side_does_not_change_the_real_piece():
    f = vw.SlotFilter()
    real = at("soma_t", RIGHT, 0.7)
    build([real], f)
    r = build([at("soma_t", LEFT, 0.95), real], f, {A1})
    assert [o["id"] for o in r.world["objects"]] == ["soma_t_0"]
    assert r.world["objects"][0]["slot_id"] == RIGHT
    assert r.world["unsettled_slots"] == [] and r.ask == {} and r.unsure == 1


def test_piece_seen_now_beats_its_old_slot():
    """조각을 사람이 옮김: 못 믿는 쪽 옛 칸에 이름이 남아도 지금 본 칸이 slot_id 다."""
    f = vw.SlotFilter()
    build([at("soma_t", RIGHT)], f)
    for _ in range(3):
        w = build([T_LEFT], f, {A2}).world
    assert w["objects"][0]["slot_id"] == LEFT and w["trusted_arms"] == [A1]


# ---------------- 읽을 때 ----------------
def test_apply_extras_takes_moving_arm_out():
    w = build([T_LEFT]).world
    ex = {"robots": {A1: {"state": "MOVING"}, A2: {"state": "IDLE"}}}
    assert apply_extras(w, ex)["trusted_arms"] == [A2]
    assert apply_extras(w, {}, {A2})["trusted_arms"] == [A1]
    assert apply_extras(w, {}, {"other"})["trusted_arms"] == []
    assert "trusted_arms" not in apply_extras(build([], sides=None).world, ex)


class Rig:
    def __init__(self, dets=(T_LEFT, Z_RIGHT), sides=SIDES):
        self.feed, self.seg, self.arms = Feed(), Seg(dets), set()

        def make(rgb, *, timestamp, slot_filter, moving_arms=()):
            return vw.build_world_state(
                rgb, H=H, slots=SLOTS, image_size=SIZE, segment=self.seg,
                slot_filter=slot_filter, timestamp=timestamp, sides=sides,
                moving_arms=moving_arms,
            )  # fmt: skip

        self.loop = WorldLoop(
            frame=self.feed, build=make, extras=lambda: ARMS_OK, moving=lambda: self.arms,
            wall=lambda: self.feed.now, settle_s=0.5, max_age_s=10.0, sides=sides,
        )  # fmt: skip

    def see(self, n=1):
        for _ in range(n):
            self.feed.new(dt=1.0)
            self.loop.step()
        return self.loop.latest(by_arm=True)


def test_loop_off_hides_everything_while_an_arm_moves():
    r = Rig(sides=None)
    assert r.see()["valid"]
    r.arms = {A1}
    assert r.loop.latest() is None
    assert r.see() is None and r.seg.calls == 1  # 움직이는 동안 계산도 안 한다


def test_loop_keeps_other_side_when_one_arm_starts():
    r = Rig()
    assert r.see()["valid"]
    r.arms = {A1}
    w = r.loop.latest(by_arm=True)  # 움직이기 전 화면: 팔 2 쪽은 아직 맞다
    assert w["valid"] is False and w["trusted_arms"] == [A2]
    w = r.see(2)  # 움직이는 중의 새 화면
    assert w["trusted_arms"] == [A2] and w["timestamp"] == r.feed.t
    r.arms = {A1, A2}
    assert r.loop.latest(by_arm=True) is None and r.see() is None


def test_loop_trusts_both_again_after_settle():
    r = Rig()
    r.see()
    r.arms = {A1}
    r.see()
    r.arms = set()
    assert r.see()["valid"]


def test_arm_starting_during_compute_is_not_counted():
    r = Rig()
    r.see()
    before = r.loop.latest(by_arm=True)["timestamp"]
    r.seg.slow = lambda: setattr(r, "arms", {A1})
    w = r.see()
    assert w["timestamp"] == before and w["trusted_arms"] == [A2]  # 앞 결과에서 팔 1 쪽만 뺌


def test_moving_state_unreadable_trusts_nothing():
    r = Rig()
    r.see()

    def boom():
        raise OSError("팔")

    r.loop.moving = boom
    assert r.loop.latest(by_arm=True) is None


def test_old_result_is_dropped_by_age_even_if_partial():
    r = Rig()
    r.see()
    r.arms = {A1}
    r.feed.now += 11.0
    assert r.loop.latest(by_arm=True) is None


def test_check_for_one_arm():
    r = Rig()
    ws = r.see()
    r.arms = {A1}
    assert r.loop.check(ws) and r.loop.check(ws, A1)
    assert r.loop.check(ws, A2) is None
    assert r.loop.check(ws, "other")
    assert r.loop.check(dict(ws, trusted_arms=[A1]), A2)
    assert r.loop.check(dict(ws, trusted_arms=None), A2)


def test_observe_one_arm_waits_for_its_side_only():
    r = Rig()
    r.see()
    r.arms = {A1}  # 팔 1 은 계속 움직이고 팔 2 가 막 조각을 치웠다
    r.seg.dets = [T_LEFT]
    r.loop.running, r.loop.poll_s = True, 0.0
    real = r.loop.latest
    seen = []

    def latest(by_arm=False):
        r.feed.new(dt=1.0)
        r.loop.step()
        seen.append(real(by_arm))
        return seen[-1]

    r.loop.latest = latest
    w = r.loop.observe(A2)
    assert len(seen) == 3 and owner(w, RIGHT) is None  # 3프레임으로 확정된 뒤
    assert w["trusted_arms"] == [A2] and w["unsettled_slots"] == []


# ---------------- Codex 12/13 ----------------
def test_partial_frames_are_not_proof_that_nothing_is_hidden():
    """F1: 한쪽만 본 화면은 sees_all (덜 들기) 의 근거가 아니다."""
    r = Rig([T_LEFT, Z_RIGHT, ("soma_l_0", 0.3, piece_mask("soma_l", 0.0, (300.0, 200.0)))])
    r.see()
    assert r.loop.sees_all() is False
    r.seg.dets, r.arms = [T_LEFT, Z_RIGHT], {A1}
    r.see(4)
    assert r.loop.sees_all() is False


def test_piece_only_the_side_camera_saw_is_not_called_gone():
    """F2: 측면을 못 쓰는 동안 위에서 안 보인다고 빈칸으로 바꾸지 않는다."""
    f = vw.SlotFilter()
    build([T_LEFT, Z_RIGHT], f)  # 측면 도움으로 확정됐던 칸이라고 하자
    b = sa.SideBuilder(lambda: (RGB, 1.0))
    for _ in range(4):
        w = b(
            RGB, H=H, slots=SLOTS, image_size=SIZE, segment=lambda rgb: [T_LEFT],
            slot_filter=f, timestamp=1.0, sides=SIDES, moving_arms={A1},
        ).world  # fmt: skip
        assert owner(w, RIGHT) == "soma_z_0" and RIGHT in w["unsettled_slots"]


def test_lost_side_camera_with_still_arms_empties_the_slot_as_before():
    """팔이 멈춰 있는데 측면 화면만 없으면 전처럼 위 카메라로 3번 보고 빈칸으로 바꾼다."""
    f = vw.SlotFilter()
    build([T_LEFT, Z_RIGHT], f)
    b = sa.SideBuilder(lambda: (None, None))
    got = []
    for _ in range(3):
        got.append(
            b(
                RGB,
                H=H,
                slots=SLOTS,
                image_size=SIZE,
                segment=lambda rgb: [T_LEFT],
                slot_filter=f,
                timestamp=1.0,
                sides=SIDES,
            ).world  # fmt: skip
        )
    assert [w["valid"] for w in got] == [False, False, True]
    assert owner(got[-1], RIGHT) is None


def test_moving_side_restarts_even_if_the_other_side_is_unsure():
    """F3: 멈춘 쪽에 확실하지 않은 검출이 있어도 움직인 쪽의 연속은 끊는다."""
    f = vw.SlotFilter()
    build([T_LEFT], f)
    build([], f)
    build([], f)
    assert build([at("soma_l", RIGHT, 0.3)], f, {A1}).world["trusted_arms"] == []
    assert build([], f).world["unsettled_slots"] == [LEFT]


def test_ghost_on_moving_side_does_not_block_a_vague_real_piece():
    """F4: 0.5~0.6 인 진짜 조각이 움직이는 쪽의 높은 점수 헛것 때문에 모름이 되지 않는다."""
    r = build([at("soma_t", LEFT, 0.95), at("soma_t", RIGHT, 0.55)], vw.SlotFilter(), {A1})
    assert owner(r.world, RIGHT) == "soma_t_0"
    assert [o["slot_id"] for o in r.world["objects"]] == [RIGHT]


@pytest.mark.parametrize("by_side", [False, True])
def test_unknown_slot_being_cleared_is_unsettled(by_side):
    """F5: 정체 모를 물건이 있던 칸은 3번 비어 보일 때까지 바뀌는 중이다 (화면은 계속 쓴다)."""
    f = vw.SlotFilter()
    f.stable[RIGHT] = vw.UNKNOWN_OBJECT
    side = sa.SideBuilder(
        lambda: (RGB, 1.0), load_camera=lambda **kw: sa.SideCamera(None, None, None, "없음")
    )
    got = []
    for _ in range(3):
        if by_side:
            w = side(
                RGB, H=H, slots=SLOTS, image_size=SIZE, segment=lambda rgb: [T_LEFT],
                slot_filter=f, timestamp=1.0, sides=SIDES,
            ).world  # fmt: skip
        else:
            w = build([T_LEFT], f).world
        assert w["valid"]
        got.append(w["unsettled_slots"])
    assert got == [[RIGHT], [RIGHT], []]


def test_old_callers_never_get_a_partial_result():
    """F6: 인자 없이 부르는 예전 코드는 켜도 전처럼 None 을 받고 새 화면을 계속 기다린다."""
    r = Rig()
    r.see()
    r.arms = {A1}
    r.see(2)
    assert r.loop.latest() is None
    r.arms = set()
    assert r.loop.latest() is None  # 움직이는 중에 찍은 화면이라 아직
    r.see()
    assert r.loop.latest()["valid"]


@pytest.mark.parametrize("dropped", [False, True])
def test_piece_being_confirmed_by_side_stays_unsettled_without_it(dropped):
    """F2-2: 측면으로 1~2번 본 새 조각은, 측면이 꺼져도 빈칸이라고 하지 않는다."""
    f = vw.SlotFilter()
    build([T_LEFT], f)
    build([T_LEFT, Z_RIGHT], f)  # 측면 도움으로 막 보이기 시작
    if dropped:  # 팔이 움직이기 시작한 순간의 화면은 버린다
        f = wl._restart_chain(f)
    for _ in range(3):
        w = build([T_LEFT], f, {A1}, side_off=True).world
        assert RIGHT in w["unsettled_slots"]
    w = build([T_LEFT], f).world  # 측면까지 보고 빈 것을 확인
    assert w["valid"] and w["unsettled_slots"] == []
    assert build([T_LEFT], f, {A1}, side_off=True).world["unsettled_slots"] == []


def test_arm_that_moved_between_frames_restarts_its_side():
    """F3-2: 화면 사이에 움직였다 멈춘 팔 쪽도 3프레임을 처음부터 센다."""
    r = Rig()
    r.see()
    r.seg.dets = [Z_RIGHT]  # 왼쪽이 비어 보임
    r.see(2)
    r.arms = {A1}
    r.loop.latest()  # 화면 사이에 움직임을 봄
    r.feed.now += 2.0  # 안정된 뒤
    r.arms = {A2}
    w = r.see()
    assert w["trusted_arms"] == [A1] and LEFT in w["unsettled_slots"]
    assert r.see()["unsettled_slots"] == [LEFT] and r.see()["unsettled_slots"] == []


def test_side_is_decided_by_the_piece_center_not_its_outline():
    """F4-2: 경계 근처에서 윤곽 가운데의 바닥 자리가 반대쪽이어도 조각 가운데로 나눈다."""

    def ground_x(mask):
        vs, us = np.nonzero(mask)
        p = H @ np.array([us.mean(), vs.mean(), 1.0])
        return p[0] / p[2]

    masks = [
        piece_mask("soma_t", float(yaw), (float(x), float(y)), layers=2)
        for x in range(290, 311, 2) for y in (150, 350) for yaw in (0, 90, 180, 270)
    ]  # fmt: skip
    edge = []
    for m in masks:
        x = build([("soma_t_0", 0.95, m)]).world["objects"][0]["pose_mm"][0]
        if SIDES.of(x) == A1 and SIDES.of(ground_x(m)) == A2:
            edge.append(m)
    assert edge  # 두 자리가 갈리는 조각이 실제로 있다
    r = build([("soma_t_0", 0.95, edge[0]), at("soma_t", RIGHT, 0.55)], vw.SlotFilter(), {A1})
    assert owner(r.world, RIGHT) == "soma_t_0"


def test_moving_seen_only_while_reading_is_same_as_off():
    """F6-2: 읽는 순간 처음 보인 움직임은 꺼졌을 때와 똑같이 valid=False 로 나온다."""
    moving = dict(ARMS_OK, robots={A1: {"state": "MOVING", "calibrated": True, "holding": None}})
    got = []
    for sides in (None, SIDES):
        r = Rig(sides=sides)
        r.see()
        r.loop.extras = lambda: moving
        got.append(r.loop.latest())
    assert [w["valid"] for w in got] == [False, False]
    assert got[1]["trusted_arms"] == [A2]


def test_move_seen_only_while_reading_is_remembered():
    """읽는 순간에만 잡힌 움직임도 남는다: 그 전 화면의 그 팔 쪽을 다시 믿지 않는다."""
    r = Rig()
    r.see()
    still = r.loop.extras
    r.loop.extras = lambda: dict(
        ARMS_OK, robots={A1: {"state": "MOVING", "calibrated": True, "holding": None}}
    )
    assert r.loop.latest(by_arm=True)["trusted_arms"] == [A2]
    r.loop.extras = still  # 멈췄고, 아직 새 화면은 없다
    assert r.loop.latest(by_arm=True)["trusted_arms"] == [A2]


# ---------------- 측면 · 설정 ----------------
def test_side_camera_is_not_used_while_an_arm_moves():
    def load_camera(**kw):
        raise AssertionError("움직이는 중에는 측면 보정을 읽지 않는다")

    b = sa.SideBuilder(lambda: (RGB, 1.0), load_camera=load_camera)
    r = b(
        RGB, H=H, slots=SLOTS, image_size=SIZE, segment=lambda rgb: [T_LEFT, Z_RIGHT],
        slot_filter=vw.SlotFilter(), timestamp=1.0, sides=SIDES, moving_arms={A1},
    )  # fmt: skip
    assert r.world["trusted_arms"] == [A2] and any("움직이는 중" in n for n in r.notes)


def test_side_path_lists_changing_slot():
    b = sa.SideBuilder(
        lambda: (RGB, 1.0), load_camera=lambda **kw: sa.SideCamera(None, None, None, "없음")
    )
    f = vw.SlotFilter()
    for dets, want in (([T_LEFT], []), ([], [LEFT])):
        w = b(
            RGB, H=H, slots=SLOTS, image_size=SIZE, segment=lambda rgb, d=dets: list(d),
            slot_filter=f, timestamp=1.0, sides=SIDES,
        ).world  # fmt: skip
        assert w["unsettled_slots"] == want and w["trusted_arms"] == [A1, A2]


def test_setting_is_off_by_default():
    assert load().world_by_arm is False and from_dict({}).world_by_arm is False
    assert from_dict({"safety": {"world_by_arm": True}}).world_by_arm is True
    with pytest.raises(ValueError):
        from_dict({"safety": {"world_by_arm": "yes"}})


def test_sample_world_has_the_same_calls():
    s = SampleWorld(build([T_LEFT], sides=None).world)
    assert s.observe(A1) is None and s.check(s.latest(), A1) is None


@pytest.mark.parametrize("on", [False, True])
def test_app_passes_the_setting_to_the_loop(hub, on):
    cfg = from_dict({"safety": {"world_by_arm": on}})
    loop = runtime.build_world(cfg, hub, mock=False)(SimpleNamespace(log=None))
    assert loop.sides == (SIDES if on else None)
    assert isinstance(loop.moving(), set)  # 어느 팔이 움직였나
