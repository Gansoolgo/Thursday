"""결정 12 · 13 (12/11, docs/intent/grasp-rules-relax.md): 2층 높이 검사 · 되는 만큼만 들기.

- 12: 위 높이를 먼저 올린 뒤에 높이를 본다 — 2층 칸 (37.5mm) 잡기가 늘 거절되지 않게.
- 13: 50mm 를 다 못 드는 칸에서는 40 · 30mm 만. 쥐고 가는 길은 본 옆 물체의 실제 높이로 본다.

가짜 계산 (관절 = 매트 좌표) 이라 팔은 움직이지 않는다.
"""

import numpy as np
import pytest

from app.core.types import ObjectInfo
from app.hw.mock_robot import MockJointArm
from app.skills import band_handover as bh
from app.skills import grasp, motion
from app.skills import pick_place as pk
from tests.test_band_handover import CLOSE, OPEN, START, WHOLE, fake_kin, piece, skill

A = motion.Spot(150.0, 330.0, 0.0)
WAIT_BOX = ((0.0, 300.0), (150.0, 270.0))
UPPER_Z = 37.5  # 2층 칸 가운데
SAG = motion.CARRY_SAG_MM


def limits(top_z: float):
    """손끝 높이 (가짜 관절 3) 를 top_z 까지만 — 먼 칸에서 다 못 드는 팔."""
    big = 1e4
    return (-big,) * 5, (big, big, top_z, big, big)


def box(x, y, top, half=12.5):
    poly = ((x - half, y - half), (x + half, y - half), (x + half, y + half), (x - half, y + half))
    return motion.Obstacle(poly, top, "옆")


def plan(grasp_z=motion.GRASP_Z_MM, above=motion.ABOVE_MM, top_z=1e4, wait_z=90.0, **kw):
    kin = fake_kin("follower_1")
    corners = grasp.piece_corners(((0, 0, 0),), (A.x, A.y), 0.0, pk.CUBE_MM)
    return bh.plan_pick_hold(
        kin.solve,
        kin.tip,
        kw.pop("start", None),
        A,
        (150.0, 235.0, wait_z),
        WAIT_BOX,
        OPEN,
        CLOSE,
        grasp_z,
        above,
        WHOLE,
        limits(top_z),
        lambda q: motion.held_low(kin.tip, kin.frame, q, corners),
        shape_at=lambda q: motion.held_shapes(kin.tip, kin.frame, q, corners, motion.HELD_GAP_MM),
        **kw,
    )


def z_of(p, name):
    return next(s.joints[2] for s in p.steps if s.name == name)


# ---------------- 결정 12: 2층 높이 검사 ----------------
def test_upper_cell_is_checked_after_the_above_height_is_raised():
    """잡는 높이 37.5 에는 기본 위 높이 50 이 모자라지만, 65 로 올려 쓰므로 거절하지 않는다."""
    p = plan(grasp_z=UPPER_Z)
    assert z_of(p, "A 위 (집게 열기)") == pytest.approx(27.5 + UPPER_Z)
    assert z_of(p, "A 로 내려감") == pytest.approx(UPPER_Z)


def test_first_layer_above_height_is_unchanged():
    assert z_of(plan(), "A 위 (집게 열기)") == motion.ABOVE_MM


@pytest.mark.parametrize(
    "kw",
    [
        {"grasp_z": float("nan")},
        {"above": float("nan")},
        {"above": float("inf")},
        {"grasp_z": 4.0},  # 매트에 닿음
        {"obstacle_top_mm": float("nan")},
        {"obstacle_top_mm": float("inf")},
    ],
)
def test_bad_heights_are_still_refused(kw):
    with pytest.raises(ValueError, match="높이"):
        plan(**kw)


def test_pick_hold_takes_a_piece_with_only_an_upper_cell_to_grasp(monkeypatch):
    """Skill 로도: 2층 칸만 잡을 수 있는 조각을 집어 쥔 채 대기 자리까지."""
    real = grasp.plan_grasps
    monkeypatch.setattr(
        grasp, "plan_grasps", lambda *a, **k: [g for g in real(*a, **k) if g.center_mm[2] > 30]
    )
    sk = skill()
    cls = next(
        c for c in grasp.SHAPES if grasp.plan_grasps(grasp.SHAPES[c], (150.0, 330.0), 0.0, 25.0, 30)
    )
    obj = ObjectInfo("U0", cls, 0.9, (150.0, 330.0, 25.0), 0.0, "S1")
    r = sk.pick_hold("follower_1", obj)
    assert r.status == "SUCCESS", r.observations


# ---------------- 결정 13: 들기 50 → 40 → 30 ----------------
@pytest.mark.parametrize(("top_z", "lift"), [(1e4, 50.0), (95.0, 40.0), (85.0, 30.0)])
def test_lifts_as_much_as_the_arm_can(top_z, lift):
    p = plan(top_z=top_z, wait_z=80.0, obstacles=())
    assert z_of(p, "쥔 채 더 들어 올리기") == pytest.approx(50.0 + lift, abs=1.0)
    assert any("만 듦" in n for n in p.notes) is (lift < 50.0)


def test_does_not_lift_less_than_30():
    with pytest.raises(ValueError, match="50mm 더 들어 올리면"):  # 처음 들기의 이유
        plan(top_z=75.0, wait_z=70.0, obstacles=())


def test_lower_lift_is_not_used_when_the_neighbours_are_unknown():
    """옆 물체를 모르면 (None) 예전처럼 50mm 만 — 낮게 지나도 되는지 알 수 없다."""
    with pytest.raises(ValueError, match="50mm 더 들어 올리면"):
        plan(top_z=95.0, wait_z=80.0, obstacles=None)


def test_lower_lift_needs_room_for_the_arm_to_sag():
    """덜 든 자세에서 쥔 조각이 길 기준 + 처짐 몫보다 낮으면 쓰지 않는다."""
    # 본 높이 50 → 길 바닥 52.5, A 위 65 (조각 바닥 52.5). 30 들면 82.5 ≥ 67.5
    assert plan(top_z=99.0, wait_z=90.0, obstacles=(), obstacle_top_mm=50.0)
    kin = fake_kin("follower_1")
    with pytest.raises(ValueError, match="50mm 더 들어 올리면"):
        motion.try_lifts(
            kin.tip,
            (150.0, 330.0, 50.0, 0.0, 0.0),
            50.0,
            (40.0, 30.0),
            limits(95.0),
            lambda q: np.array([q[0], q[1], 60.0]),
            60.0 - SAG + 1.0,
            lambda q, less: motion.Plan([]),
        )


def test_lower_lift_is_not_used_when_the_camera_is_unsure_of_something():
    """확실하지 않아 뺀 검출이 있으면 옆 물체 목록이 전부가 아니다 (Codex R14-F3)."""
    assert plan(top_z=95.0, wait_z=80.0, obstacles=(), less_ok=True)
    with pytest.raises(ValueError, match="50mm 더 들어 올리면"):
        plan(top_z=95.0, wait_z=80.0, obstacles=(), less_ok=False)


@pytest.mark.parametrize(
    ("sees_all", "ok"), [(None, False), (lambda: False, False), (lambda: True, True)]
)
def test_pick_hold_lifts_less_only_when_the_camera_sees_everything(sees_all, ok, monkeypatch):
    got = []
    real = bh.plan_pick_hold
    monkeypatch.setattr(
        bh, "plan_pick_hold", lambda *a, **kw: got.append(kw["less_ok"]) or real(*a, **kw)
    )
    sk = skill()
    sk.sees_all = sees_all
    assert sk.pick_hold("follower_1", piece(), others=[]).status == "SUCCESS"
    assert got and all(v is ok for v in got)


def test_start_outside_is_raised_not_hidden_by_lower_lifts():
    with pytest.raises(motion.StartOutsideArea):
        plan(top_z=95.0, wait_z=80.0, obstacles=(), start=[150.0, 900.0, 80.0, 0.0, 0.0, OPEN])


@pytest.mark.parametrize("top_z", [1e4, 95.0])
def test_carry_path_uses_the_seen_height_of_the_neighbour(top_z):
    """대기 자리 (손끝 80) 로 가는 길: 쥔 조각 바닥 약 67.5 → 꼭대기 50 은 넘고 75 는 못 넘는다."""
    ok = plan(top_z=top_z, wait_z=81.0, obstacles=(box(150.0, 260.0, 50.0),))
    assert ok.steps[-1].guard_clear is not None  # 움직일 때도 다시 본다
    with pytest.raises(ValueError, match="옆 물체"):
        plan(top_z=top_z, wait_z=81.0, obstacles=(box(150.0, 260.0, 75.0),))


def test_a_tall_piece_off_the_path_does_not_block():
    assert plan(wait_z=81.0, obstacles=(box(260.0, 260.0, 75.0),))


def test_carry_path_sees_the_fingers_beside_the_piece():
    """조각 칸 (반 폭 12.5) 은 비켜도 손가락 (닫히는 쪽 20.5) 이 닿으면 거절."""
    near = box(150.0, 235.0 - 12.5 - 12.5 - 6.0, 100.0)  # 조각 끝에서 6mm (여유 3 밖)
    with pytest.raises(ValueError, match="옆 물체"):
        plan(wait_z=90.0, obstacles=(near,))


def test_runtime_guard_blocks_a_sagging_arm_over_the_neighbour():
    """계획은 되지만 실제 팔이 낮게 서 있으면 출발 직전에 막는다."""
    p = plan(wait_z=90.0, obstacles=(box(150.0, 260.0, 50.0),))
    st = p.steps[-1]
    guard = motion.step_guard(fake_kin("a").tip, WHOLE)

    def check(z):
        cur = (150.0, 330.0, z, 0.0, 0.0)
        low = (150.0, 235.0, z, 0.0, 0.0)
        return guard(
            cur, low, None, st.guard_area, st.guard_floor_mm, st.guard_tip, clear=st.guard_clear
        )

    assert check(90.0) == ""
    assert "옆 물체" in check(60.0)  # 조각 바닥 47.5 < 52.5


def test_pick_hold_passes_the_seen_neighbours_to_the_carry_path():
    tall = ObjectInfo("L1", "soma_l", 0.9, (150.0, 255.0, 75.0), 0.0, "S2")  # 꼭대기 150
    low = ObjectInfo("V1", "soma_v", 0.9, (150.0, 255.0, 12.5), 0.0, "S2")
    sk = skill()
    assert sk.pick_hold("follower_1", piece(), others=[low]).status == "SUCCESS"
    sk = skill()
    r = sk.pick_hold("follower_1", piece(), others=[tall])
    assert r.status == "FAILED" and "옆 물체" in r.observations["reasons"][0]
    assert sk.arms["follower_1"].sent == []  # 움직이기 전에 거절


def test_a_tilted_piece_is_checked_with_its_widest_outline():
    """집게가 기울면 칸 윗면이 밑면보다 옆으로 나온다 — 밑면만 보면 옆 물체를 놓친다 (R14-F5)."""
    corners = grasp.piece_corners(((0, 0, 0),), (0.0, 0.0), 0.0, pk.CUBE_MM)
    t = np.radians(40.0)
    rot = np.array([[np.cos(t), 0, np.sin(t)], [0, 1, 0], [-np.sin(t), 0, np.cos(t)]])
    frame = {0: np.eye(3), 1: rot}
    f = motion.held_shapes(
        lambda q: np.array([0.0, 0.0, 60.0]), lambda q: frame[q[0]], [0], corners
    )
    flat, tilted = f([0])[0][0], f([1])[0][0]
    assert max(p[0] for p in flat) == pytest.approx(12.5)
    pts = motion.held_points(
        lambda q: np.array([0.0, 0.0, 60.0]), lambda q: frame[q[0]], [0], corners
    )([1])
    assert max(p[0] for p in tilted) == pytest.approx(max(float(p[0]) for p in pts))
    assert min(p[0] for p in tilted) == pytest.approx(min(float(p[0]) for p in pts))
    bottom = motion.cell_polys(pts)[0]
    assert max(p[0] for p in tilted) > max(p[0] for p in bottom) + 10.0  # 예전에 놓치던 폭


# ---------------- 2층 칸을 잡은 조각 건네기 ----------------
def held_of(grasp_z):
    corners = grasp.piece_corners(((0, 0, 0), (0, 0, 1)), (A.x, A.y), 0.0, pk.CUBE_MM)
    return {"q_grasp": [A.x, A.y, grasp_z, 0.0, 0.0], "corners": corners}


@pytest.mark.parametrize(("held", "z"), [(None, 130), (held_of(12.5), 130), (held_of(37.5), 155)])
def test_hand_over_keeps_the_piece_bottom_at_the_same_height(held, z):
    """2층을 잡으면 조각이 손끝보다 25mm 더 아래로 나온다 → 그만큼 높은 데서 놓는다."""
    a = MockJointArm([150.0, 235.0, 150.0, 0.0, 0.0, 15.0], release_on_open=True)
    r = skill(arms={"follower_1": a}).hand_over("follower_1", (150.0, 200.0), held=held)
    assert r.status == "SUCCESS", r.observations
    opened = next(q for q in a.sent if q[5] == OPEN)
    assert opened[2] == pytest.approx(z, abs=1.0)


@pytest.mark.parametrize("bad", ["corners", "q_grasp"])
def test_hand_over_refuses_a_broken_held_shape(bad):
    """쥔 조각 값이 깨지면 1층 높이로 놓지 않고 움직이기 전에 거절한다 (Codex R14-F9)."""
    held = held_of(37.5)
    held[bad] = [[float("nan")] * 3] if bad == "corners" else [float("nan")] * 5
    a = MockJointArm([150.0, 235.0, 150.0, 0.0, 0.0, 15.0], release_on_open=True)
    r = skill(arms={"follower_1": a}).hand_over("follower_1", (150.0, 200.0), held=held)
    assert r.status == "FAILED" and "숫자가 아닌" in r.observations["reason"]
    assert a.sent == []


@pytest.mark.parametrize(
    ("hand_z", "wait_z", "floor"),
    [(130.0, 150.0, 125.0), (155.0, 150.0, 145.0), (130.0, 100.0, None), (155.0, 100.0, None)],
)
def test_backing_off_never_goes_below_the_usual_hand_height(hand_z, wait_z, floor):
    """더 높게 놓았을 때만 대기 자리 (150) 까지 내려간다. 손 곁에서 130 − 5 아래로는 안 간다."""
    kin = fake_kin("follower_1")
    start = [150.0, 235.0, max(hand_z, wait_z), 0.0, 0.0, 15.0]

    def make():
        return bh.plan_hand_over(
            kin.tip, start, (150.0, 200.0), hand_z, (150.0, 235.0, wait_z), WAIT_BOX, OPEN,
            limits(1e4), base_z=130.0,
        )  # fmt: skip

    if floor is None:
        with pytest.raises(ValueError, match="물러나기"):
            make()
    else:
        back = next(s for s in make().steps if s.name == "대기 자리로 물러나기")
        assert back.guard_floor_mm == pytest.approx(floor)


def test_lower_layer_grasps_are_tried_first():
    """실물로 확인한 1층 잡기가 되면 2층 잡기로 바뀌지 않는다."""
    gs = grasp.plan_grasps(grasp.SHAPES["soma_p"], (150.0, 330.0), 0.0, 25.0, 45.0)
    zs = [g.center_mm[2] for g in grasp.lower_first(gs)]
    assert zs == sorted(zs) and len(set(zs)) == 2 and zs != [g.center_mm[2] for g in gs]


# ---------------- 말로 시킨 건네기 (가르친 놓는 자세) ----------------
TAUGHT = motion.TaughtPlace((45.0, 160.0, 90.0, 0.0, 0.0), (45.0, 150.0, 30.0, 0.0, 0.0))


def taught(**kw):
    kin = fake_kin("follower_1")
    return motion.plan_pick_taught(
        kin.solve,
        kin.tip,
        START,
        A,
        TAUGHT,
        ((20.0, 70.0), (120.0, 170.0)),
        OPEN,
        CLOSE,
        area=WHOLE,
        **kw,
    )


def test_taught_plan_takes_an_upper_cell():
    up = motion.TaughtPlace((45.0, 160.0, 90.0, 0.0, 0.0), (45.0, 150.0, 55.0, 0.0, 0.0))
    kin = fake_kin("follower_1")
    p = motion.plan_pick_taught(
        kin.solve,
        kin.tip,
        START,
        A,
        up,
        ((20.0, 70.0), (120.0, 170.0)),
        OPEN,
        CLOSE,
        grasp_z=UPPER_Z,
        area=WHOLE,
        limits=limits(1e4),
    )
    assert p.steps[0].joints[2] == pytest.approx(27.5 + UPPER_Z)


def one_cell(q_grasp):
    kin = fake_kin("follower_1")
    corners = grasp.piece_corners(((0, 0, 0),), (A.x, A.y), 0.0, pk.CUBE_MM)
    return motion.held_shapes(kin.tip, kin.frame, q_grasp, corners, motion.HELD_GAP_MM)


def test_taught_plan_lifts_less_only_when_told_the_neighbours():
    less = {"lower_lifts": motion.LOWER_LIFTS_MM, "obstacles": (), "shape_at": one_cell}
    with pytest.raises(ValueError, match="50mm 더 들어 올리면"):
        taught(limits=limits(95.0))
    with pytest.raises(ValueError, match="50mm 더 들어 올리면"):  # 옆을 모르면 덜 들지 않는다
        taught(limits=limits(95.0), **{**less, "obstacles": None})
    p = taught(limits=limits(95.0), **less)
    assert z_of(p, "쥔 채 더 들어 올리기") == pytest.approx(90.0, abs=1.0)
    full = taught(limits=limits(1e4), **less)
    assert z_of(full, "쥔 채 더 들어 올리기") == pytest.approx(100.0, abs=1.0)


def test_taught_plan_keeps_room_to_sag_over_neighbours_after_a_lower_lift():
    """덜 든 뒤 전달 칸 위까지 길 전체가 옆 물체 + 여유 + 처짐 15mm 위여야 한다 (R14-F6)."""
    on_the_way = (97.0, 245.0)  # A (150, 330) 와 전달 칸 위 (45, 160) 사이
    less = {"lower_lifts": motion.LOWER_LIFTS_MM, "shape_at": one_cell}
    # 90 에서 지나는 쥔 조각 바닥 77.5 → 꼭대기 50 (+2.5 +15) 은 넘고 65 는 여유가 모자란다
    p = taught(limits=limits(95.0), obstacles=(box(*on_the_way, 50.0),), **less)
    carry = next(s for s in p.steps if s.name == "전달 칸 위 (가르친 자세)")
    assert carry.guard_clear is not None  # 움직일 때도 다시 본다
    with pytest.raises(ValueError, match="옆 물체"):
        taught(limits=limits(95.0), obstacles=(box(*on_the_way, 65.0),), **less)
    # 50mm 를 다 들면 예전 기준 그대로
    full = taught(limits=limits(1e4), obstacles=(box(*on_the_way, 65.0),), **less)
    carry = next(s for s in full.steps if s.name == "전달 칸 위 (가르친 자세)")
    assert carry.guard_clear is None
