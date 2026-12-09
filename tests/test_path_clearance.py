"""#16 칸 사이 옮기기: 옆 조각과 부딪히지 않기 · 위 높이 맞추기 (가짜 팔 · 가짜 IK)."""

import math

import numpy as np
import pytest
from test_pick_place_skill import piece, setup, skill, world

from app.core.types import ObjectInfo, PlanStep
from app.skills import grasp, motion
from app.skills import pick_place as pk

OPEN, CLOSE = 40.0, 5.0


def tip3(q):
    """가짜 IK: 관절 자리에 매트 (x, y, z) 를 그대로 둔다."""
    return np.array([q[0], q[1], q[2]], float)


def solve(x, y, z, yaw, seed, down):
    return (x, y, z, yaw, 0.0)


def box(x, y, half, top, name="X"):
    return motion.Obstacle(
        ((x - half, y - half), (x + half, y - half), (x + half, y + half), (x - half, y + half)),
        top,
        name,
    )


# ---------------- 도형 ----------------
def test_polys_overlap_and_gap():
    a = ((0, 0), (10, 0), (10, 10), (0, 10))
    b = ((12, 0), (20, 0), (20, 10), (12, 10))
    assert not motion.polys_overlap(a, b)
    assert motion.polys_overlap(a, b, gap=3.0)  # 2mm 떨어짐 < 여유 3mm
    turned = ((5, -3), (13, 5), (5, 13), (-3, 5))  # 45° 돈 네모 (안쪽으로 겹침)
    assert motion.polys_overlap(a, turned)


def test_point_poly_dist():
    sq = ((0, 0), (10, 0), (10, 10), (0, 10))
    assert motion.point_poly_dist(5, 5, sq) == 0.0
    assert motion.point_poly_dist(13, 5, sq) == pytest.approx(3.0)
    assert motion.point_poly_dist(13, 14, sq) == pytest.approx(5.0)


def test_finger_polys_sit_outside_gap_along_closing_axis():
    left, right = motion.finger_polys(100.0, 200.0, 0.0, 40.0)
    xs = sorted({p[0] for p in left + right})
    assert xs[0] == pytest.approx(100 - 20 - motion.FINGER_THICK_MM)
    assert xs[-1] == pytest.approx(100 + 20 + motion.FINGER_THICK_MM)
    up = motion.finger_polys(0.0, 0.0, 90.0, 40.0)  # 앞뒤로 닫힘 → y 쪽에
    assert all(abs(p[0]) <= motion.FINGER_WIDTH_MM / 2 + 1e-9 for f in up for p in f)


def test_cell_polys_match_piece_corners():
    cells = grasp.SHAPES["soma_l"]
    corners = grasp.piece_corners(cells, (100.0, 100.0), 30.0, 25.0)
    polys = motion.cell_polys(corners)
    assert len(polys) == len(cells)
    for poly in polys:  # 칸마다 한 변 25mm 네모
        sides = [math.dist(poly[i], poly[(i + 1) % 4]) for i in range(4)]
        assert sides == pytest.approx([25.0] * 4)
    obs = motion.piece_obstacles(corners, "L")
    assert [o.top_mm for o in obs] == [25.0] * 4


# ---------------- 지나는 길 ----------------
def test_clear_problem_only_near_and_low():
    ob = [box(150.0, 100.0, 12.5, 50.0, "세운 조각")]
    low = [(x, 100.0, 40.0) for x in range(100, 201, 10)]
    assert "세운 조각" in motion.clear_problem(low, ob, 20.0)
    high = [(x, 100.0, 53.0) for x in range(100, 201, 10)]
    assert motion.clear_problem(high, ob, 20.0) == ""
    far = [(x, 160.0, 40.0) for x in range(100, 201, 10)]  # 47.5mm 옆 > 반지름 20 + 여유 3
    assert motion.clear_problem(far, ob, 20.0) == ""


def test_from_start_relaxes_only_next_to_the_start():
    """[리뷰 2] 낮게 멈춘 팔: 출발점 곁 물체만 출발 높이로 완화, 떨어진 물체는 기준 그대로."""
    near = box(100.0, 100.0, 12.5, 50.0, "곁")
    far = box(200.0, 100.0, 12.5, 50.0, "먼")
    low = [(x, 100.0, 20.0) for x in range(100, 251, 10)]
    assert "먼" in motion.clear_problem(low, [near, far], 20.0, from_start=True)
    only_near = [(x, 100.0, 20.0) for x in range(100, 141, 10)]
    assert motion.clear_problem(only_near, [near, far], 20.0, from_start=True) == ""
    assert "곁" in motion.clear_problem(only_near, [near], 20.0)


def plan(**kw):
    a = motion.Spot(100.0, 300.0, 0.0)
    b = motion.Spot(260.0, 300.0, 0.0)
    start = [100.0, 300.0, 120.0, 0.0, 0.0, OPEN]
    return motion.plan_pick_place(solve, tip3, start, a, b, OPEN, CLOSE, **kw)


def test_no_obstacles_is_unchanged():
    old = plan()
    new = plan(obstacles=None)
    assert [s.joints for s in old.steps] == [s.joints for s in new.steps]
    assert all(s.guard_clear is None for s in new.steps)


def test_tall_piece_on_the_way_raises_above():
    tall = [box(180.0, 300.0, 12.5, 50.0, "세운 조각")]
    p = plan(obstacles=tall, held_reach_mm=40.0)
    above = p.steps[0].joints[2]
    # 쥔 조각 바닥 (손끝 − 12.5) 이 꼭대기 50 + 여유 2.5 이상
    assert above - motion.GRASP_Z_MM >= 50.0 + motion.CARRY_MARGIN_MM
    assert above <= motion.ABOVE_MM + motion.ABOVE_RAISE_MAX_MM
    assert p.steps[4].guard_clear is not None and p.steps[0].guard_clear is not None
    assert any("위 높이" in n for n in p.notes)


def test_too_tall_to_pass_is_rejected():
    tower = [box(180.0, 300.0, 12.5, 120.0, "탑")]
    with pytest.raises(ValueError, match="부딪히지 않는 길"):
        plan(obstacles=tower, held_reach_mm=40.0)


def test_fit_above_goes_lower_when_clear_and_stays_safe():
    p = plan(obstacles=[], fit_above=True)
    assert p.steps[0].joints[2] < motion.ABOVE_MM  # 옆이 비면 낮게 → 길이 짧다
    flat = [box(180.0, 300.0, 12.5, 25.0, "누운 조각")]
    q = plan(obstacles=flat, held_reach_mm=40.0, fit_above=True)
    assert q.steps[0].joints[2] - motion.GRASP_Z_MM >= 25.0 + motion.CARRY_MARGIN_MM
    assert q.steps[0].joints[2] <= p.steps[0].joints[2] + 10.0


def test_step_guard_checks_clearance_at_run_time():
    guard = motion.step_guard(tip3, ((0.0, 600.0), (0.0, 450.0)))
    tall = (box(150.0, 100.0, 12.5, 50.0, "세운 조각"),)
    cur, target = [100.0, 100.0, 40.0, 0, 0, OPEN], [200.0, 100.0, 40.0, 0, 0, OPEN]
    assert guard(cur, target) == ""  # 예전 기준 (손끝 15mm 이상) 만이면 통과
    assert "세운 조각" in guard(cur, target, clear=(tall, 20.0, None))
    up = [100.0, 100.0, 60.0, 0, 0, OPEN], [200.0, 100.0, 60.0, 0, 0, OPEN]
    assert guard(*up, clear=(tall, 20.0, None)) == ""


def test_execute_stops_when_path_got_blocked():
    """쥐고 가는 걸음이 실제로는 옆 조각 위를 낮게 지나게 되면 그 걸음에서 멈춘다."""
    from app.hw.mock_robot import MockJointArm

    tall = [box(180.0, 300.0, 12.5, 50.0, "세운 조각")]
    p = plan(obstacles=tall, held_reach_mm=40.0)
    arm = MockJointArm([100.0, 300.0, 120.0, 0.0, 0.0, OPEN])
    low_b = motion.Step(
        "B 위 (낮게)", (260.0, 300.0, 30.0, 0.0, 0.0, CLOSE), guard_clear=p.steps[4].guard_clear
    )
    run = motion.Plan([p.steps[0], low_b])
    r = motion.execute(arm, run, 10.0, CLOSE, OPEN, guard=motion.step_guard(tip3, None))
    assert r.status == "ESTOP" and r.at == "B 위 (낮게)"
    assert "세운 조각" in r.message


# ---------------- Skill (pick_place) ----------------
PICK = PlanStep("pick_place", "L0", "2")


def block(x, y, oid="B1", z=12.5):
    return ObjectInfo(oid, "block_blue", 0.9, (x, y, z), 0.0, None)


def test_far_neighbor_still_moves_and_is_checked():
    sk = skill()
    w = world(objs=[piece(), block(450.0, 150.0)])
    choice, why = sk.choose(PICK, w, w.objects[0])
    assert choice is not None, why
    assert any("옆 물체 1칸 검사" in n for n in choice.plan.notes)


def test_neighbor_on_destination_is_rejected():
    sk = skill()
    w = world(objs=[piece(), piece(cls="soma_t", x=245.0, y=365.0, oid="T0")])
    choice, why = sk.choose(PICK, w, w.objects[0])
    assert choice is None
    assert any("놓는 곳" in r for r in why["reasons"]), why


def test_finger_hitting_neighbor_skips_that_grasp():
    sk = skill()
    obj = piece()
    gs = grasp.plan_grasps(
        grasp.SHAPES["soma_l"], obj.pose_mm[:2], obj.yaw_deg, 25.0, setup().max_open_mm
    )
    g0 = gs[0]
    r = math.radians(g0.yaw_deg)
    off = motion.OPEN_GAP_MM / 2 + motion.FINGER_THICK_MM / 2
    fx, fy = g0.center_mm[0] + off * math.cos(r), g0.center_mm[1] + off * math.sin(r)
    w = world(objs=[obj, block(fx, fy)])
    choice, why = sk.choose(PICK, w, obj)
    if choice is not None:
        assert choice.grasp != g0  # 첫 잡는 자리는 손가락이 막혀 다른 자리
    else:
        assert any("연 손가락" in r for r in why["reasons"]), why


def test_place_problem_own_cells_do_not_block_valid_grasp():
    """같은 조각의 다른 칸은 grasp_cells 가 이미 비켜 고른 자리 → 손가락 검사에 안 걸린다."""
    for cls in ("soma_l", "soma_t", "soma_v", "soma_z"):
        cells = grasp.SHAPES[cls]
        obj = ObjectInfo("P", cls, 0.9, (200.0, 300.0, 12.5), 20.0, None)
        corners = grasp.piece_corners(cells, (200.0, 300.0), 20.0, 25.0)
        for g in grasp.plan_grasps(cells, (200.0, 300.0), 20.0, 25.0, 35.0):
            assert pk.place_problem(obj, cells, corners, g, 12.5, (100.0, 0.0), []) == "", (cls, g)


def test_unknown_posture_uses_wide_box():
    o = ObjectInfo("V9", "soma_v", 0.9, (100.0, 100.0, 25.0), None, None)  # 세움 · 방향 모름
    b = pk.unknown_box(o)
    assert b.top_mm == 50.0
    xs = [p[0] for p in b.poly]
    assert max(xs) - 100.0 > 25.0  # 한 칸보다 넓게


def test_fit_above_setup_flag_lowers_path():
    sk = skill(setups={a: setup(fit_above=True) for a in ("follower_1", "follower_2")})
    w = world()
    choice, _ = sk.choose(PICK, w, w.objects[0])
    assert choice is not None
    assert choice.plan.steps[0].joints[2] < motion.ABOVE_MM


def test_shapes_problem_uses_real_cells_not_circle():
    """쥔 조각 칸이 옆 물체와 위에서 안 겹치면 낮아도 통과, 겹치면 걸린다."""
    tall = [box(150.0, 100.0, 12.5, 50.0, "세운 조각")]
    cell_far = ((100.0, 130.0), (125.0, 130.0), (125.0, 155.0), (100.0, 155.0))  # 17.5mm 옆
    cell_on = ((140.0, 90.0), (165.0, 90.0), (165.0, 115.0), (140.0, 115.0))
    qs = [np.zeros(5)]
    assert motion.shapes_problem(qs, lambda q: [(cell_far, 30.0)], tall) == ""
    assert "세운 조각" in motion.shapes_problem(qs, lambda q: [(cell_on, 30.0)], tall)
    assert motion.shapes_problem(qs, lambda q: [(cell_on, 53.0)], tall) == ""


# ---------------- 다시 잰 위치로 재검사 (손목 카메라 맞춤 뒤) ----------------
def test_recheck_same_pose_passes():
    sk = skill()
    w = world(objs=[piece(), block(156.0, 270.0)])
    obj = w.objects[0]
    choice, why = sk.choose(PICK, w, obj)
    assert choice is not None, why
    assert sk.recheck(choice, w, obj, obj.pose_mm[:2], obj.yaw_deg) == ""


def test_recheck_after_align_catches_finger_on_neighbor():
    """위 카메라 값으로는 손가락이 블록과 10mm 넘게 떨어진다.
    손목이 잰 실제 자리가 9mm 블록 쪽이면 닿는다."""
    sk = skill()
    w = world(objs=[piece(), block(156.0, 270.0)])
    obj = w.objects[0]
    choice, why = sk.choose(PICK, w, obj)
    assert choice is not None, why
    assert choice.grasp.cells == ((1, 0, 0),)  # 손가락이 y 쪽 (블록 쪽) 으로 벌어지는 자리
    x, y, z = obj.pose_mm
    bad = sk.recheck(choice, w, obj, (x, y - 9.0), obj.yaw_deg)
    assert "B1" in bad and "손가락" in bad


def test_recheck_without_neighbors_is_empty():
    sk = skill()
    w = world()
    obj = w.objects[0]
    choice, _ = sk.choose(PICK, w, obj)
    assert sk.recheck(choice, w, obj, (obj.pose_mm[0] + 20.0, obj.pose_mm[1]), obj.yaw_deg) == ""


def test_recheck_refuses_height():
    """잡는 높이는 칸의 층으로 정한다 — 높이까지 다시 쟀다면 재검사가 아니라 choose 를 다시."""
    sk = skill()
    w = world(objs=[piece(), block(156.0, 270.0)])
    obj = w.objects[0]
    choice, why = sk.choose(PICK, w, obj)
    assert choice is not None, why
    with pytest.raises(ValueError, match="choose"):
        sk.recheck(choice, w, obj, (obj.pose_mm[0], obj.pose_mm[1], 37.5), obj.yaw_deg)
