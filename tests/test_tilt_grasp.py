"""집게를 세워서 못 잡을 때 5° · 10° 기울여 잡기 (결정 14). 팔은 움직이지 않는다."""

import math
from dataclasses import replace

import numpy as np
import pytest

from app.core import grasp_config
from app.core.layout import load_soma_slots
from app.core.types import ObjectInfo, PlanStep, Slot
from app.skills import band_handover as bh
from app.skills import grasp, ik, motion
from app.skills import pick_place as pk
from tests.scenario import rig as rg
from tests.test_pick_place_skill import OPEN, MockJointArm, fake_kin, world

ARMS = {"follower_1": (175.0, 325.0), "follower_2": (430.0, 330.0)}


@pytest.fixture(autouse=True)
def full_lift(monkeypatch):
    """늘 50mm 를 든다 — 덜 들면 (결정 13) 세워서 되는 자리도 기울이기 시험에 쓰려고."""
    monkeypatch.setattr(motion, "LOWER_LIFTS_MM", ())


def use(monkeypatch, **kw):
    cfg = replace(grasp_config.load(), **kw)
    monkeypatch.setattr(grasp_config, "load", lambda: cfg)


def tilt_of(arm_id, q):
    """(집게가 기운 각도 °, 손끝에서 위로 갈 때 나가는 쪽이 받침 쪽인가)."""
    r = motion.grip_frame(arm_id, q)
    lean = motion.lean_of(r)
    m = ik.CALIB_MAT[arm_id].mount
    tip = motion.tip_mat(arm_id, q)
    to_base = (m.x_mm - tip[0], m.y_mm - tip[1])
    return math.degrees(math.acos(abs(r[2, 2]))), np.dot(lean, to_base) > 0


# ---------------- 관절 계산 ----------------
@pytest.mark.parametrize("arm_id", list(ARMS))
@pytest.mark.parametrize("tilt", [5.0, 10.0])
@pytest.mark.parametrize("yaw", [0.0, 35.0, 90.0, 140.0])
def test_tilted_ik_keeps_the_point_and_closing_direction(arm_id, tilt, yaw):
    x, y = ARMS[arm_id]
    up = motion.mat_solver(arm_id)(x, y, 40.0, yaw, None, False)
    q = motion.mat_solver(arm_id, tilt_deg=tilt)(x, y, 40.0, yaw, up, False)
    assert q is not None
    plain = np.asarray(motion.tip_mat(arm_id, up), float)
    assert np.asarray(motion.tip_mat(arm_id, q), float) == pytest.approx(plain, abs=1.5)
    got, toward_base = tilt_of(arm_id, q)
    base, _ = tilt_of(arm_id, up)
    assert got == pytest.approx(tilt, abs=base + 0.5) and toward_base
    # 닫히는 축 (집게 y) 이 매트 위에서 가리키는 방향은 수직일 때와 같다
    a, b = (motion.grip_axes(arm_id, v)[1] for v in (up, q))
    assert float(a @ b) > 0.99
    turned = math.degrees(math.atan2(a[0] * b[1] - a[1] * b[0], a[0] * b[0] + a[1] * b[1]))
    assert abs(turned) < 0.2  # 집게 x 축을 맞추면 10° 기울 때 1° 가까이 돈다


def test_zero_tilt_is_the_old_solver():
    old, new = motion.mat_solver("follower_1"), motion.mat_solver("follower_1", tilt_deg=0.0)
    assert old(150, 330, 12.5, 0, None, True) == new(150, 330, 12.5, 0, None, True)


# ---------------- 언제 기울이나 ----------------
def test_which_tilts_are_tried(monkeypatch):
    kin = pk.real_kinematics("follower_1")
    assert pk.tilts(kin) == (0.0, 5.0, 10.0)
    assert pk.tilts(fake_kin("follower_1")) == (0.0,)  # 기울여 푸는 계산기가 없음
    for kw, want in (
        ({"tilt_max_deg": 5}, (0.0, 5.0)),
        ({"tilt_max_deg": 0}, (0.0,)),
        ({"ik": "numeric"}, (0.0,)),
    ):
        with monkeypatch.context() as m:
            use(m, **kw)
            assert pk.tilts(kin) == want


@pytest.mark.parametrize("bad", [-1, 10.5, True, "5", None])
def test_tilt_setting_range(bad):
    with pytest.raises(ValueError, match="tilt_max_deg"):
        grasp_config.GraspConfig(tilt_max_deg=bad)


# ---------------- 계획 ----------------
def _choose(piece, yaw, src, dst, posture=pk.canonical_posture, zone="storage", sees=True):
    """팔 2 로 src 의 조각을 dst 칸으로 (그 칸 말고는 빈 작업대)."""
    x, y = ARMS["follower_2"]
    q = ik.mat_to_joints("follower_2", x, y, motion.ABOVE_MM, 0.0)
    sk = pk.PickPlaceSkill(
        {"follower_2": MockJointArm([*q.q_deg, OPEN])},
        {"follower_2": pk.DEFAULT_SETUPS["follower_2"]},
        posture=posture,
        sees_all=lambda: sees,
    )
    storage, _, _ = load_soma_slots()
    slots = {s.id: s for s in storage}
    z = pk._layers(grasp.SHAPES[piece]) * pk.CUBE_MM / 2
    at = slots[src].center_mm
    obj = ObjectInfo("P", piece, 0.9, (at[0], at[1], z), yaw, src)
    return sk.choose(PlanStep("pick_place", "P", dst), world(objs=[obj], slots=slots), obj)


# 세워서는 안 되고 기울이면 되는 경우 · 세워도 되는 경우 (계산으로 찾음)
# 12/15 A · B 모양을 실물에 맞게 맞바꿔 이 파일의 A · B 이름도 맞바꿈 (같은 모양 그대로).
# 12/14 확인 범위를 넓히고 위치별 보정을 켜 예전 예 (soma_a 135° S6 → S4) 는 세워서 됨 → 다시 찾음
ONLY_TILTED = ("soma_a", 180.0, "S6", "S7")
UPRIGHT = ("soma_v", 90.0, "S5", "S4")


def test_tilts_only_when_upright_fails(monkeypatch):
    choice, why = _choose(*ONLY_TILTED)
    assert choice is not None, why
    assert choice.tilt_deg == 5.0 and any("5° 기울여" in n for n in choice.notes)
    for i in (0, 1, 4, 5):  # A 위 · A · B 위 · B 모두 같은 만큼
        deg, toward_base = tilt_of("follower_2", choice.plan.steps[i].joints[:5])
        assert deg == pytest.approx(5.0, abs=2.5) and toward_base
    use(monkeypatch, tilt_max_deg=0)
    assert _choose(*ONLY_TILTED)[0] is None


def test_upright_plan_is_unchanged(monkeypatch):
    new, why = _choose(*UPRIGHT)
    assert new is not None and new.tilt_deg == 0.0, why
    use(monkeypatch, tilt_max_deg=0)
    old, _ = _choose(*UPRIGHT)
    assert [s.joints for s in new.plan.steps] == [s.joints for s in old.plan.steps]


# ---------------- 부딪힘 ----------------
def _spot(lean_deg, toward):
    """(0, 1) 칸이 2층인 조각 (A, 12/14 이름 바꿈 전에는 B) 의 (1, 0) 칸을 잡을 때.

    toward: 집게 윗부분이 기우는 방향.
    """
    obj = ObjectInfo("P", "soma_b", 0.9, (200.0, 300.0, 25.0), 0.0, None)
    cells = grasp.SHAPES["soma_b"]
    g = next(
        g
        for g in grasp.plan_grasps(cells, obj.pose_mm[:2], 0.0, pk.CUBE_MM, 35.0)
        if g.cells == ((1, 0, 0),) and abs(math.sin(math.radians(g.yaw_deg))) > 0.9
    )
    corners = grasp.piece_corners(cells, obj.pose_mm[:2], 0.0, pk.CUBE_MM)
    t = math.radians(lean_deg)
    up = np.array([toward[0] * math.sin(t), toward[1] * math.sin(t), math.cos(t)])
    y = np.cross(up, np.array([1.0, 0.0, 0.0]))
    y /= np.linalg.norm(y)
    r = np.column_stack([np.cross(y, up), y, up])  # 닫히는 축 (y) 은 매트 y 쪽
    return lambda gz=12.5, near=(): pk.tilt_problem(obj, cells, corners, g, gz, near, r)


def test_leaning_finger_must_not_touch_the_upper_cell_of_the_same_piece():
    assert _spot(0.0, (-1.0, 0.0))() == ""
    assert _spot(10.0, (1.0, 0.0))() == ""  # 솟은 칸 반대쪽으로 기움
    assert "다른 칸" in _spot(10.0, (-1.0, 0.0))()  # 솟은 칸 쪽으로 기움


def test_leaning_finger_must_not_touch_neighbours():
    def wall(x, top=75.0):
        return motion.Obstacle(
            ((x, 280.0), (x + 20, 280.0), (x + 20, 320.0), (x, 320.0)), top, "옆"
        )

    upright, toward = _spot(0.0, (1.0, 0.0)), _spot(10.0, (1.0, 0.0))
    x = next(
        x for x in range(200, 280) if upright(near=[wall(x)]) == "" != upright(near=[wall(x - 1)])
    )
    assert "옆" in toward(near=[wall(x)])  # 세우면 안 닿는 가장 가까운 자리
    assert toward(near=[wall(x, top=10.0)]) == ""  # 손끝보다 낮은 물체
    assert toward(near=[wall(x + 20)]) == ""


def test_lower_finger_tip_must_stay_above_the_mat():
    assert _spot(10.0, (0.0, 1.0))(gz=12.5) == ""
    assert "매트 위" in _spot(10.0, (0.0, 1.0))(gz=8.0)
    assert _spot(0.0, (0.0, 1.0))(gz=8.0) == ""


def test_leaning_outline():
    sq = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
    assert motion.leaning(sq, (0.0, 0.0), 50.0) is sq
    assert motion.leaning(sq, (0.1, 0.0), -5.0) is sq
    out = motion.leaning(sq, (0.1, 0.0), 50.0)
    assert min(p[0] for p in out) == 0.0 and max(p[0] for p in out) == pytest.approx(6.0)


def test_place_side_fingers_lean_too():
    """놓는 쪽에서도 기운 손가락 윗부분이 옆 물체에 닿는지 본다."""
    obj = ObjectInfo("P", "soma_v", 0.9, (100.0, 300.0, 12.5), 0.0, None)
    cells = grasp.SHAPES["soma_v"]
    g = next(
        g
        for g in grasp.plan_grasps(cells, obj.pose_mm[:2], 0.0, pk.CUBE_MM, 35.0)
        if g.cells == ((1, 0, 0),)
    )
    corners = grasp.piece_corners(cells, obj.pose_mm[:2], 0.0, pk.CUBE_MM)
    fx, fy = g.center_mm[0] + 100.0, g.center_mm[1]
    lo = min(p[1] for f in motion.finger_polys(fx, fy, g.yaw_deg, 45.0) for p in f) - 4.0
    box = ((fx - 9, lo - 20), (fx + 9, lo - 20), (fx + 9, lo), (fx - 9, lo))
    wall = motion.Obstacle(box, 75.0)

    def bad(lean_b):
        return pk.place_problem(
            obj, cells, corners, g, 12.5, (100.0, 0.0), [wall], 0.0, ((0.0, 0.0), lean_b)
        )

    assert bad((0.0, 0.0)) == "" and "손가락" in bad((0.0, -0.17))


def test_tilted_piece_must_not_press_the_mat(monkeypatch):
    monkeypatch.setattr(motion, "held_low", lambda *_: lambda _q: np.array([0.0, 0.0, -1.0]))
    choice, _ = _choose(*ONLY_TILTED)
    assert choice is None or choice.tilt_deg == 0.0


def test_no_tilt_when_something_unsure_was_seen():
    """확실하지 않은 검출은 물건 목록에 없다 — 그쪽으로 손가락을 기울일 수 있다 (Codex F7)."""
    assert _choose(*ONLY_TILTED)[0] is not None
    assert _choose(*ONLY_TILTED, sees=False)[0] is None


# 12/14 넓힌 범위에서 soma_t 270° 는 세워서 됨 → soma_z 315° 로 바꿈
@pytest.mark.parametrize(("piece", "yaw"), [("soma_z", 315.0), ("soma_z", 135.0)])
def test_hand_over_slot_pick_can_tilt_too(monkeypatch, piece, yaw):
    """전달 칸 (가르친 자세) 으로 옮길 때는 집는 쪽만 기울인다."""

    def choose():
        x, y = ARMS["follower_2"]
        q = ik.mat_to_joints("follower_2", x, y, motion.ABOVE_MM, 0.0)
        # 기울임 시험은 이 자리에서 수직이 안 되는 손끝 값이 필요하다 — 12/16 보정 전 값으로 고정
        setup = replace(
            pk.DEFAULT_SETUPS["follower_2"], grasp_shift=(0.0, -2.0), mat_bias=(-21.0, 14.0)
        )
        sk = pk.HandOverSkill(
            {"follower_2": MockJointArm([*q.q_deg, OPEN])},
            {"follower_2": setup},
            posture=pk.canonical_posture,
            sees_all=lambda: True,
        )
        obj = ObjectInfo("P", piece, 0.9, (385.0, 295.0, 12.5), yaw, "S6")
        slot = Slot("H2", "handover", (520.0, 130.0, 0.0), (50.0, 50.0), None)
        w = world(objs=[obj], slots={"H2": slot})
        return sk.choose(PlanStep("hand_over", "P", None), w, obj)

    choice, why = choose()
    assert choice is not None and choice.tilt_deg == 5.0, why
    down = next(st.joints[:5] for st in choice.plan.steps if st.name == "A 로 내려감")
    assert tilt_of("follower_2", down)[0] == pytest.approx(5.0, abs=2.5)
    with monkeypatch.context() as m:  # 손가락이 닿는다고 하면 기울이지 않는다
        m.setattr(pk, "tilt_problem", lambda *_: "닿음")
        assert choose()[0] is None
    use(monkeypatch, tilt_max_deg=0)
    assert choose()[0] is None


# ---------------- 조립 집기 (BandHandover.pick_hold) ----------------
def _hold(slot, piece, yaw, others=(), start="standby", **kw):
    """수납칸 slot 의 조각을 집어 든다 → (장치, Skill, 팔, 결과)."""
    a = rg.storage_arm(slot)
    r = rg.Rig()
    r.set_start(a, start)
    sk = r.handover()
    return r, sk, a, sk.pick_hold(a, rg.storage_piece(slot, piece, yaw), others=others, **kw)


@pytest.mark.slow
# 12/14 넓힌 범위에서 S2 soma_v 0° 는 세워서 됨 → S2 soma_b 300° (계산으로 다시 찾음)
@pytest.mark.parametrize(("slot", "piece", "yaw"), [("S2", "soma_b", 300.0), ("S6", "soma_l", 0.0)])
def test_pick_hold_tilts_only_when_upright_fails(monkeypatch, slot, piece, yaw):
    r, _sk, a, got = _hold(slot, piece, yaw)
    assert got.status == "SUCCESS", got.observations
    held = got.observations["held"]
    assert held["tilt_deg"] == 5.0
    assert any("5° 기울여" in n for n in got.observations["notes"])
    assert tilt_of(a, held["q_grasp"])[0] == pytest.approx(5.0, abs=2.5)
    assert r.check_basic() == []
    use(monkeypatch, tilt_max_deg=0)
    assert _hold(slot, piece, yaw)[3].failure_code == "OUT_OF_REACH"


@pytest.mark.slow
def test_pick_hold_does_not_tilt_when_neighbours_are_unknown(monkeypatch):
    tried = []
    real = pk.tilt_kin
    monkeypatch.setattr(pk, "tilt_kin", lambda k, t: tried.append(t) or real(k, t))
    assert _hold("S2", "soma_b", 300.0, others=None)[3].failure_code == "OUT_OF_REACH"
    assert tried and set(tried) == {0.0}  # 기울인 계산은 시작도 하지 않는다


@pytest.mark.slow
def test_pick_hold_does_not_tilt_when_something_unsure_was_seen(monkeypatch):
    real = rg.Rig.handover

    def unsure(self):
        sk = real(self)
        sk.sees_all = lambda: False
        return sk

    monkeypatch.setattr(rg.Rig, "handover", unsure)
    assert _hold("S2", "soma_b", 300.0)[3].failure_code == "OUT_OF_REACH"


@pytest.mark.slow
def test_pick_hold_refuses_a_tilt_that_touches(monkeypatch):
    seen = []
    monkeypatch.setattr(pk, "tilt_problem", lambda *a: seen.append(a) or "닿음")
    near = [rg.storage_piece("S1", "soma_t")]
    assert _hold("S2", "soma_b", 300.0, others=near)[3].failure_code == "OUT_OF_REACH"
    assert seen and all(ob.name == near[0].id for ob in seen[0][5])  # 칸 안의 옆 조각도 본다
    assert motion.lean_of(seen[0][6]) != (0.0, 0.0)


@pytest.mark.slow
def test_upright_pick_hold_is_unchanged(monkeypatch):
    new = _hold("S1", "soma_t", 0.0)[3].observations["held"]
    assert new["tilt_deg"] == 0.0
    use(monkeypatch, tilt_max_deg=0)
    assert _hold("S1", "soma_t", 0.0)[3].observations["held"] == new


@pytest.mark.slow
def test_folded_arm_unfolds_before_trying_to_tilt(monkeypatch):
    """접힌 자리에서 바로 못 간 것이면 (펴면 세워서 될 수 있다) 기울이지 않는다."""

    def refuse(*_a):
        raise motion.StartOutsideArea("시험: 길 없음", (0.0, 0.0, 0.0), (0.0, 0.0))

    tilted = []
    real = pk.tilt_kin
    monkeypatch.setattr(pk, "tilt_kin", lambda k, t: tilted.append(t) or real(k, t))
    monkeypatch.setattr(motion, "join_approach", refuse)
    got = _hold("S1", "soma_t", 0.0, start="fold")[3]
    assert "start_outside" in got.observations
    assert tilted and set(tilted) == {0.0}


@pytest.mark.slow
def test_a_folded_arm_still_checks_the_upright_grasp_put_last(monkeypatch):
    """빗나가서 맨 뒤로 미룬 곧게 잡는 법도 본다 — 기울임을 건너뛸 때 같이 빠지지 않게 (R20-F14)."""

    def refuse(*_a):
        raise motion.StartOutsideArea("시험: 길 없음", (0.0, 0.0, 0.0), (0.0, 0.0))

    tried = []
    real = pk.tilt_kin
    monkeypatch.setattr(pk, "tilt_kin", lambda k, t: tried.append(t) or real(k, t))
    monkeypatch.setattr(motion, "join_approach", refuse)
    _hold("S1", "soma_t", 0.0, start="fold")
    n = len(tried)
    tried.clear()
    obj = rg.storage_piece("S1", "soma_t", 0.0)
    g = grasp.lower_first(
        grasp.plan_grasps(
            grasp.SHAPES["soma_t"], obj.pose_mm[:2], 0.0, pk.CUBE_MM, rg_setup("S1").max_open_mm
        )
    )[0]
    _hold("S1", "soma_t", 0.0, start="fold", avoid=[bh.grasp_key(g)])
    assert n >= 2 and tried == [0.0] * n


@pytest.mark.slow
def test_a_missed_grasp_is_tried_again_only_after_the_tilted_ones(monkeypatch):
    """앞서 빗나간 잡는 법은 세우든 기울이든 맨 뒤 (결정 17)."""
    order = []
    real = pk.tilt_kin

    def tag(kin, tilt):
        return real(kin, tilt)._replace(solve=lambda *_a: order.append(tilt))

    monkeypatch.setattr(pk, "tilt_kin", tag)
    _hold("S3", "soma_l", 0.0)
    n = len(order) // 3
    assert n >= 2 and order == [0.0] * n + [5.0] * n + [10.0] * n
    order.clear()
    obj = rg.storage_piece("S3", "soma_l", 0.0)
    g = grasp.lower_first(
        grasp.plan_grasps(
            grasp.SHAPES["soma_l"], obj.pose_mm[:2], 0.0, pk.CUBE_MM, rg_setup("S3").max_open_mm
        )
    )[0]
    _hold("S3", "soma_l", 0.0, avoid=[bh.grasp_key(g)])
    assert order == [t for k in (n - 1, 1) for t in (0.0, 5.0, 10.0) for _ in range(k)]


def rg_setup(slot):
    return pk.DEFAULT_SETUPS[rg.storage_arm(slot)]


# ---------------- 기울여 쥔 조각을 다른 칸에 되돌리기 ----------------
def _center(slot):
    return rg.storage_piece(slot).pose_mm[:2]


@pytest.mark.slow
@pytest.mark.parametrize(
    ("home", "piece", "yaw", "to"), [("S2", "soma_b", 300.0, "S1"), ("S6", "soma_l", 0.0, "S7")]
)
def test_tilted_piece_goes_flat_into_another_slot(home, piece, yaw, to):
    r, sk, a, got = _hold(home, piece, yaw)
    held = got.observations["held"]
    assert held["tilt_deg"] == 5.0
    n = len(r.log.moves)
    res = sk.place_back(a, held, lambda: "", at_mm=_center(to))
    assert res.status == "SUCCESS", res.observations
    s = pk.DEFAULT_SETUPS[a]
    put = next(m.q for m in r.log.moves[n:] if math.isclose(m.q[motion.GRIPPER], s.open_pct))[:5]
    kin = pk.real_kinematics(a)
    tip = motion.real_tip(kin.tip, s.tip_fix)  # 쥔 조각은 실제 손끝을 따라감 (12/14 위치별 보정)
    pts = np.asarray(
        motion.held_points(tip, kin.frame, held["q_grasp"], held["corners"])(put), float
    )
    assert math.dist(np.mean(pts, axis=0)[:2], _center(to)) <= bh.SHIFT_TOL_MM
    assert pts[:, 2].min() >= 0.0  # 기운 채 매트를 누르지 않는다
    assert tilt_of(a, put)[0] == pytest.approx(5.0, abs=2.5)
    assert r.check_basic() == []


def _shift_fingers(monkeypatch, tilt, others=(), hit=False):
    """S5 에서 집은 조각을 S7 로 옮길 때 _shift_held 가 본 손가락 자리들 (가운데)."""
    home, piece, yaw, to = ("S6", "soma_l", 0.0, "S7") if tilt else ("S5", "soma_l", 90.0, "S7")
    _r, sk, a, got = _hold(home, piece, yaw)
    held = got.observations["held"]
    assert (held["tilt_deg"] > 0) == tilt
    seen = []
    real = motion.finger_polys
    monkeypatch.setattr(
        motion, "finger_polys", lambda x, y, *k: seen.append((x, y)) or real(x, y, *k)
    )
    if hit:
        monkeypatch.setattr(motion, "polys_overlap", lambda *_: True)
    res = sk.place_back(a, held, lambda: "", others=others, at_mm=_center(to))
    mid = np.mean(np.asarray(held["corners"], float), axis=0)[:2]
    move = np.asarray(_center(to), float) - mid
    return seen[0], np.asarray(held["center_mm"], float) + move, res


@pytest.mark.slow
@pytest.mark.parametrize("tilt", [False, True])
def test_release_fingers_are_checked_where_they_really_are(monkeypatch, tilt):
    """계산 손끝이 아니라 잡은 칸 가운데를 옮긴 자리 (팔 2 는 둘이 약 25mm 다르다)."""
    seen, want, _ = _shift_fingers(monkeypatch, tilt)
    assert seen == pytest.approx(tuple(want), abs=0.1)


@pytest.mark.slow
def test_leaning_fingers_look_at_neighbours_when_putting_back(monkeypatch):
    """기울여 놓을 때는 칸 안에 든 옆 조각도 손가락이 닿는지 본다."""
    near = [replace(rg.storage_piece("S5", "soma_a"), slot_id="S5")]
    _seen, _want, res = _shift_fingers(monkeypatch, True, near, hit=True)
    assert res.status == "FAILED" and "손가락" in res.observations["reason"]
