"""수납칸에 놓을 때 다음에 집기 쉬운 방향으로 돌려 놓기 (결정 29). 팔은 움직이지 않는다."""

from dataclasses import replace

import numpy as np
import pytest

from app.core import grasp_config
from app.core.layout import load_soma_slots
from app.core.types import ObjectInfo, PlanStep, Slot
from app.skills import grasp, ik, motion
from app.skills import pick_place as pk
from spikes import place_yaw_table
from tests.test_pick_place_skill import OPEN, MockJointArm, world

N = 360 // grasp_config.YAW_STEP_DEG
ONLY_90 = {("D", "soma_v"): tuple(i in (5, 6, 7) for i in range(N))}  # 75 ~ 105° 만 됨


@pytest.fixture
def table(monkeypatch):
    def use(t):
        monkeypatch.setattr(grasp_config, "place_yaws", lambda: t)

    return use


def turn_off(monkeypatch):
    cfg = replace(grasp_config.load(), place_turn=False)
    monkeypatch.setattr(grasp_config, "load", lambda: cfg)


# ---------------- 방향 표 ----------------
def test_table_file_covers_every_slot_and_piece():
    storage, _, _ = load_soma_slots()
    t = grasp_config.place_yaws()
    assert set(t) == {(s.id, p) for s in storage for p in grasp.SHAPES}
    assert all(len(row) == N for row in t.values())


@pytest.mark.parametrize("row", ["O" * 23, "O" * 25, "o" * 24, 24, None, ["O"] * 24])
def test_broken_table_is_refused(row):
    with pytest.raises(ValueError, match="place_yaw.yaml S1 soma_v"):
        grasp_config.yaws_from_dict({"S1": {"soma_v": row}})


def test_no_table_file_means_no_turn(monkeypatch, tmp_path):
    monkeypatch.setattr(grasp_config, "YAW_PATH", tmp_path / "없음.yaml")
    assert grasp_config.place_yaws.__wrapped__() == {}


def test_table_maker_needs_every_direction():
    rows = [
        {"scenario": s, "slot": "S1", "piece": "soma_v", "yaw": y, "pick": y >= 180 and s == "now"}
        for s in ("now", "r1r2")
        for y in range(0, 360, grasp_config.YAW_STEP_DEG)
    ]
    assert place_yaw_table.table(rows) == {"S1": {"soma_v": "." * 12 + "O" * 12}}
    with pytest.raises(ValueError, match="S1 soma_v"):
        place_yaw_table.table(rows[1:])


# ---------------- 돌릴 각도 고르기 ----------------
@pytest.mark.parametrize(
    ("yaw", "turns"),
    [
        (90.0, []),  # 이미 집기 쉬움
        (80.0, []),
        (70.0, [20.0]),  # 집히지만 60° 쪽으로 조금만 틀어져도 안 집힘 → 가운데로
        (65.0, [25.0]),
        (0.0, [90.0]),
        (200.0, [-110.0]),
        (271.0, [179.0]),
        (-90.0, [180.0]),
    ],
)
def test_turns_to_nearest_direction_with_good_neighbours(table, yaw, turns):
    table(ONLY_90)
    got = pk.place_turns("D", "soma_v", yaw)
    assert [abs(t) if abs(t) == 180.0 else t for t in got] == pytest.approx(turns)


def test_nearest_first_and_single_direction_when_no_wide_one(table):
    table({("D", "soma_v"): tuple(i in (1, 2, 3, 22, 23, 0) for i in range(N))})
    assert pk.place_turns("D", "soma_v", 90.0) == pytest.approx([-60.0, -75.0, -90.0, -105.0])
    table({("D", "soma_v"): tuple(i in (2, 10) for i in range(N))})
    assert pk.place_turns("D", "soma_v", 60.0) == pytest.approx([-30.0, 90.0])


def test_unknown_slot_piece_or_hopeless_one_is_not_turned(table):
    table({("D", "soma_v"): (False,) * N})
    assert pk.place_turns("D", "soma_v", 0.0) == []
    assert pk.place_turns("D", "soma_l", 0.0) == []
    assert pk.place_turns("X", "soma_v", 0.0) == []


# ---------------- 손목 ----------------
@pytest.mark.parametrize("arm_id", ["follower_1", "follower_2"])
@pytest.mark.parametrize("turn", [-60.0, 25.0])
def test_turned_seed_turns_the_held_piece_that_way(arm_id, turn):
    kin = pk.real_kinematics(arm_id)
    q = (0.0, -20.0, 20.0, 88.0, 10.0)
    assert motion.turned_by(kin.frame, q, motion.turned_seed(kin.axes, q, turn)) == pytest.approx(
        turn, abs=4.0
    )


# ---------------- 실제 IK 로 계획 ----------------
SPOTS = {  # 팔마다 (출발 자리, 놓을 칸 가운데, 옆 조각)
    "follower_1": ((135.0, 295.0), (215.0, 365.0), (135.0, 365.0)),
    "follower_2": ((465.0, 345.0), (400.0, 345.0), (465.0, 295.0)),
}


def _skill(arm_id="follower_1", **kw):
    x, y = (175.0, 325.0) if arm_id == "follower_1" else (430.0, 330.0)
    q = ik.mat_to_joints(arm_id, x, y, motion.ABOVE_MM, 0.0)
    return pk.PickPlaceSkill(
        {arm_id: MockJointArm([*q.q_deg, OPEN])},
        {arm_id: pk.DEFAULT_SETUPS[arm_id]},
        **{"posture": pk.canonical_posture, **kw},
    )


def _world(yaw, cls="soma_v", extra=(), arm_id="follower_1"):
    src, dst, _ = SPOTS[arm_id]
    return world(
        objs=[ObjectInfo("P", cls, 0.9, (*src, 12.5), yaw, None), *extra],
        slots={"D": Slot("D", "storage", (*dst, 0.0), (50.0, 50.0), None)},
    )


def _choose(w, sk=None):
    sk = sk or _skill()
    return sk.choose(PlanStep("pick_place", "P", "D"), w, w.objects[0])


@pytest.mark.parametrize(
    ("arm_id", "to"),
    [
        ("follower_1", 45.0),
        ("follower_1", 150.0),
        ("follower_2", 45.0),
        ("follower_2", 150.0),
        ("follower_2", 330.0),  # 90° 넘게 돌림: 시작값을 안 돌리면 손목이 반대쪽으로 풀린다
    ],
)
def test_piece_lands_turned_on_the_slot_center(table, arm_id, to):
    """놓는 칸 위에서 쥔 조각이 있을 자리 (옆 물체 검사가 보는 것) = 칸 가운데 · 고른 방향."""
    k = round(to / grasp_config.YAW_STEP_DEG)
    table({("D", "soma_v"): tuple(i in (k - 1, k, k + 1) for i in range(N))})
    far = ObjectInfo("Q", "soma_v", 0.9, (*SPOTS[arm_id][2], 12.5), 0.0, None)
    choice, why = _choose(_world(90.0, extra=[far], arm_id=arm_id), _skill(arm_id))
    assert choice is not None, why
    turn = (to + 90.0) % 360.0 - 180.0
    assert choice.turn_deg == pytest.approx(turn)
    assert any(f"{turn:+.0f}° 돌림" in n for n in choice.notes)
    carry = choice.plan.steps[4]
    cells = carry.guard_clear[4](carry.joints[:5])
    want = grasp.piece_corners(grasp.SHAPES["soma_v"], SPOTS[arm_id][1], to, pk.CUBE_MM)
    for k in range(3):
        got = np.mean([p for p in cells[k][0]], axis=0)
        mid = np.mean(np.asarray(want[8 * k : 8 * k + 8], float), axis=0)[:2]
        assert np.hypot(*(got - mid)) < 4.0, (k, got, mid)


def test_turn_that_cannot_be_planned_falls_back_to_the_old_plan(table, monkeypatch):
    table({})
    old, _ = _choose(_world(90.0))
    table(ONLY_90)
    sk = _skill()
    real, tried = sk._plan, []

    def plan(*a):
        tried.append(a[8] if len(a) > 8 else 0.0)
        if tried[-1]:
            raise ValueError("못 돌림")
        return real(*a)

    monkeypatch.setattr(sk, "_plan", plan)
    table({("D", "soma_v"): tuple(i in (0, 1, 2, 3, 23, 22) for i in range(N))})
    choice, why = _choose(_world(90.0), sk)
    assert choice is not None, why
    assert choice.turn_deg == 0.0
    assert [s.joints for s in choice.plan.steps] == [s.joints for s in old.plan.steps]
    assert len({t for t in tried if t}) == pk.TURN_TRIES and tried[-1] == 0.0


def test_wrong_real_turn_is_refused(table, monkeypatch):
    """손목이 반대쪽 해로 풀려 조각이 180° 어긋나면 그 계획은 쓰지 않는다."""
    table({("D", "soma_v"): tuple(i in (2, 3, 4) for i in range(N))})
    # 돌리는 계획만 반대쪽 해로 풀린 척한다. 돌리지 않는 옮기기도 실제로 돈 만큼 검사하므로
    # (12/16) 0° 계획까지 틀리게 만들면 고를 계획이 없다
    real = motion.turned_by

    def flipped(*a):
        r = real(*a)
        return r if abs(r) <= pk.TURN_TOL_DEG else 135.0

    monkeypatch.setattr(motion, "turned_by", flipped)
    choice, why = _choose(_world(90.0))
    assert choice is not None, why
    assert choice.turn_deg == 0.0


def test_setting_off_is_the_old_plan(table, monkeypatch):
    table({})
    old, _ = _choose(_world(90.0))
    table({("D", "soma_v"): tuple(i in (2, 3, 4) for i in range(N))})
    turn_off(monkeypatch)
    choice, _ = _choose(_world(90.0))
    assert choice.turn_deg == 0.0
    assert [s.joints for s in choice.plan.steps] == [s.joints for s in old.plan.steps]


def test_where_turning_does_not_apply(table):
    table({("D", c): tuple(i in (2, 3, 4) for i in range(N)) for c in grasp.SHAPES})
    sk = _skill()
    w = _world(90.0)
    obj, dest = w.objects[0], w.slots["D"]
    assert sk._turns("follower_1", obj, dest)
    assert not sk._turns("follower_1", obj, replace(dest, zone="handover"))
    assert not sk._turns("follower_1", replace(obj, yaw_deg=None), dest)
    # 뒤집힌 L: 종류는 같아도 방향의 뜻이 표와 다르다
    ell = replace(obj, cls="soma_l")
    flipped = _skill(posture=lambda _o: ((0, 0, 0), (0, 1, 0), (1, 1, 0), (2, 1, 0)))
    assert sk._turns("follower_1", ell, dest) and not flipped._turns("follower_1", ell, dest)
    # 조각이 도는 각도를 못 재는 계산기 (집게 축 계산 없음)
    blind = _skill(kinematics=lambda a: pk.real_kinematics(a)._replace(frame=None))
    assert not blind._turns("follower_1", obj, dest)


# ---------------- 옆 물체 ----------------
def _bar(yaw, turn, other_xy):
    """긴 조각(L)을 (300, 300) 에 turn 돌려 놓을 때 옆 한 칸과의 문제."""
    obj = ObjectInfo("P", "soma_l", 0.9, (100.0, 300.0, 12.5), yaw, None)
    cells = grasp.SHAPES["soma_l"]
    g = grasp.plan_grasps(cells, obj.pose_mm[:2], yaw, pk.CUBE_MM, 35.0)[0]
    corners = grasp.piece_corners(cells, obj.pose_mm[:2], yaw, pk.CUBE_MM)
    dest = Slot("D", "storage", (300.0, 300.0, 0.0), (50.0, 50.0), None)
    b = pk._place_spot(obj, g, dest, turn)
    x, y = other_xy
    box = tuple((x + dx, y + dy) for dx, dy in ((-9, -9), (9, -9), (9, 9), (-9, 9)))
    other = motion.Obstacle(box, 25.0, "옆")
    move = (b.x - g.center_mm[0], b.y - g.center_mm[1])
    return pk.place_problem(obj, cells, corners, g, 12.5, move, [other], turn)


def test_neighbours_are_checked_at_the_turned_place():
    beside, above = (345.0, 290.0), (290.0, 345.0)  # 안 돌리면 x 쪽으로, 90° 돌리면 y 쪽으로 길다
    assert "놓은 조각이" in _bar(0.0, 0.0, beside) and _bar(0.0, 0.0, above) == ""
    assert "놓은 조각이" in _bar(0.0, 90.0, above)
    assert "손가락" in _bar(0.0, 90.0, beside)  # 이제 그쪽에는 벌린 손가락이 온다


def test_recheck_uses_the_turned_place(table, monkeypatch):
    table({("D", "soma_v"): tuple(i in (2, 3, 4) for i in range(N))})
    far = ObjectInfo("Q", "soma_v", 0.9, (135.0, 365.0, 12.5), 0.0, None)
    w = _world(90.0, extra=[far])
    sk = _skill()
    choice, why = _choose(w, sk)
    assert choice is not None and choice.turn_deg == pytest.approx(-45.0), why
    seen = []
    monkeypatch.setattr(pk, "place_problem", lambda *a: seen.append(a) or "")
    assert sk.recheck(choice, w, w.objects[0], (136.0, 295.0), 90.0) == ""
    _obj, _cells, _corners, g, _gz, move, _others, turn = seen[-1]
    put = choice.grasp.center_mm[0] + 1.0 + move[0], choice.grasp.center_mm[1] + move[1]
    spot = pk._place_spot(w.objects[0], choice.grasp, w.slots["D"], choice.turn_deg)
    assert put == pytest.approx((spot.x, spot.y), abs=0.1) and turn == choice.turn_deg


# ---------------- 계산 줄이기 ----------------
def test_same_ik_is_solved_once_per_choose(table):
    table({("D", "soma_v"): tuple(i in (2, 3, 4) for i in range(N))})
    calls = []

    def kin(arm_id):
        k = pk.real_kinematics(arm_id)

        def solve(*a):
            calls.append(repr(a))
            return None  # 아무 데도 못 감 — 후보를 모두 해 본다

        return k._replace(solve=solve, tilted=None)

    sk = _skill(kinematics=kin)
    choice, _ = _choose(_world(90.0), sk)
    assert choice is None and calls and len(calls) == len(set(calls))
    n = len(calls)
    _choose(_world(90.0), sk)
    assert len(calls) == 2 * n  # 다음 명령에서는 새로 푼다


def test_higher_than_unreachable_height_is_not_tried():
    """A 위가 높이 60mm 부터 안 풀리면 65 · 70 … 은 해 보지 않는다."""
    heights = []

    def solve(x, y, z, yaw, seed, down):
        heights.append(z)
        return None if z >= 60.0 else (x, y, z, yaw, 0.0)

    wall = motion.Obstacle(((190, 290), (210, 290), (210, 310), (190, 310)), 45.0, "벽")
    with pytest.raises(ValueError, match="옆 물체"):
        motion.plan_pick_place(
            solve,
            lambda q: np.array(q[:3], float),
            None,
            motion.Spot(150.0, 300.0, 0.0),
            motion.Spot(250.0, 300.0, 0.0),
            40.0,
            5.0,
            obstacles=[wall],
        )
    assert max(heights) == 60.0 and heights.count(60.0) == 1
