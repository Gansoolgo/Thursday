"""잡을 자리 고르기: 12/01 실험에서 손으로 찾은 잡는 법과 같은 답이 나오는지."""

import math

import pytest

from app.skills.grasp import SHAPES, grasp_cells, plan_grasps

CUBE = 25.0
WIDE = 60.0  # 두 칸(50mm)까지 잡히는 집게
NARROW = 40.0  # 한 칸(25mm)만 잡히는 집게


def best(shape, open_mm=WIDE, yaw=0.0, pose=(0.0, 0.0)):
    gs = plan_grasps(SHAPES[shape], pose, yaw, CUBE, open_mm)
    assert gs, shape
    return gs[0]


def keys(shape, open_mm=WIDE):
    return {(g.cells, g.axis) for g in plan_grasps(SHAPES[shape], (0, 0), 0, CUBE, open_mm)}


# ---------------- 손으로 찾은 ① · ② 와 같은가 ----------------
def test_orange_l_middle_cell_across():
    # ① 긴 줄 가운데 칸을 위 · 아래 면으로
    g = best("soma_l")
    assert g.cells == ((1, 0, 0),) and g.axis == "y" and g.width_mm == 25
    assert (((2, 0, 0),), "y") in keys("soma_l")  # ② 긴 줄 끝 칸


def test_red_v_end_cell_and_two_in_a_row():
    k = keys("soma_v")
    assert (((1, 0, 0),), "y") in k  # ① 끝 칸 하나
    assert (((0, 0, 0), (1, 0, 0)), "x") in k  # ② 한 줄 두 칸
    # 두 칸이 무게중심에 더 가까워 먼저 나옴. 집게가 좁으면 끝 칸이 먼저
    assert len(best("soma_v").cells) == 2
    assert best("soma_v", NARROW).cells in (((1, 0, 0),), ((0, 1, 0),))


def test_yellow_t_middle_plus_tail():
    assert best("soma_t").cells == ((1, 0, 0), (1, 1, 0)) and best("soma_t").axis == "y"
    # 집게가 좁으면: 손으로 정한 ②(가로줄 끝 칸)보다 꼬리 칸 좌우가 무게중심에 더 가까움
    # (꼬리 칸 좌우 잡기는 실물로 아직 확인 안 함)
    narrow = best("soma_t", NARROW)
    assert narrow.cells == ((1, 1, 0),) and narrow.axis == "x"
    assert (((0, 0, 0),), "y") in keys("soma_t", NARROW)


def test_blue_z_middle_two_at_center_of_mass():
    g = best("soma_z")
    assert g.cells == ((1, 0, 0), (1, 1, 0)) and g.com_dist_mm == pytest.approx(0)


def test_3d_pieces_grab_the_raised_cell():
    # 12/15 실물 확인: A = 초록 (1, 0, 1), B = 갈색 (0, 1, 1) (grasp.SHAPES 주석)
    for shape, raised in [("soma_p", (0, 0, 1)), ("soma_a", (1, 0, 1)), ("soma_b", (0, 1, 1))]:
        g = best(shape, NARROW)
        assert g.cells == (raised,), shape
        assert g.center_mm[2] == pytest.approx(1.5 * CUBE)  # 2층 가운데 높이


# ---------------- ✕ 로 확인한 것은 후보가 아님 ----------------
@pytest.mark.parametrize(
    ("shape", "cell"),
    [("soma_v", (0, 0, 0)), ("soma_l", (0, 0, 0)), ("soma_t", (1, 0, 0)), ("soma_z", (1, 0, 0))],
)
def test_blocked_single_cell_is_never_chosen(shape, cell):
    assert all(cells != (cell,) for cells, _ in grasp_cells(SHAPES[shape]))


def test_cell_under_a_raised_cube_is_not_chosen():
    # P 의 모서리 바닥 칸은 위에 칸이 있어 집게 몸통이 부딪힘
    assert all((0, 0, 0) not in cells for cells, _ in grasp_cells(SHAPES["soma_p"]))


def test_finger_path_blocked_by_upper_cube():
    # 바닥 칸 옆 위층에 칸이 있으면 손가락이 그 바닥 칸까지 못 내려감
    cells = ((0, 0, 0), (1, 0, 0), (1, 0, 1))
    assert ((((0, 0, 0),), "x")) not in grasp_cells(cells)


# ---------------- 작업대 좌표로 바꾸기 ----------------
def test_pose_and_rotation_to_table():
    g0 = best("soma_l", yaw=0.0, pose=(300.0, 265.0))
    # L 무게중심 (0.75, 0.25) 칸 → 가운데 칸 (1, 0) 은 (+6.25, -6.25) mm
    assert g0.center_mm[:2] == pytest.approx((306.25, 258.75))
    assert g0.yaw_deg == pytest.approx(-90.0)  # y 축으로 닫힘 → 90° 는 -90° 와 같음
    g90 = best("soma_l", yaw=90.0, pose=(300.0, 265.0))
    assert g90.center_mm[:2] == pytest.approx((306.25, 271.25))
    assert g90.yaw_deg == pytest.approx(0.0)
    assert math.dist(g0.center_mm[:2], (300, 265)) == pytest.approx(g0.com_dist_mm)


def test_yaw_is_normalized():
    for yaw in (-270, -180, 0, 170, 360, 725):
        assert -90.0 <= best("soma_t", yaw=yaw).yaw_deg < 90.0


def test_too_narrow_gripper_gives_nothing():
    assert plan_grasps(SHAPES["soma_v"], (0, 0), 0, CUBE, max_open_mm=20.0) == []


@pytest.mark.parametrize(
    "cells", [[], [(0, 0, 0), (0, 0, 0)], [(0, 0, 1)]], ids=["empty", "dup", "floating"]
)
def test_bad_cells_rejected(cells):
    with pytest.raises(ValueError):
        plan_grasps(cells, (0, 0), 0, CUBE, WIDE)


def test_same_input_same_order():
    a = plan_grasps(SHAPES["soma_z"], (10, 20), 33, CUBE, WIDE)
    b = plan_grasps(SHAPES["soma_z"], (10, 20), 33, CUBE, WIDE)
    assert a == b


def _screw(cells) -> str:
    """나사 조각 모양 → "오른나사" · "왼나사". 솟은 칸 → 그 아래 → 모퉁이 → 다른 칸 으로 가는
    세 방향 벡터의 곱 (d1 · (d2 × d3)) 이 + 면 오른손 나선."""
    import numpy as np

    top = next(c for c in cells if c[2] == 1)
    below = (top[0], top[1], 0)
    corner = (0, 0, 0)
    other = next(c for c in cells if c[2] == 0 and c not in (below, corner))
    d1, d2, d3 = (np.subtract(b, a) for a, b in ((top, below), (below, corner), (corner, other)))
    return "오른나사" if float(np.dot(d1, np.cross(d2, d3))) > 0 else "왼나사"


def test_screw_names_match_shapes():
    """12/15 실물: 초록 A = 솟은 칸 (1, 0, 1) = 오른나사, 갈색 B = (0, 1, 1) = 왼나사."""
    from app.core import planner

    world = planner.load_world("soma")
    for sid in ("soma_a", "soma_b"):
        assert world[sid]["desc"] == _screw(SHAPES[sid]), sid
    assert world["soma_a"]["color"] == "초록" and world["soma_b"]["color"] == "갈색"
