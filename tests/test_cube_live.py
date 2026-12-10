"""소마 큐브 판독 부품 cube_live — PR1: 읽기 핵심 (#228). 로봇 · 카메라 없음.

가짜 높이 지도(sim_depth)로 본다. 판독은 큐브 원점을 모르고 시작하므로, 칸 번호 대신
'작업대 위 실제 자리'(칸 가운데 x · y mm, 층)로 정답과 비교한다.
"""

from __future__ import annotations

import random

import numpy as np

from app.core import soma
from app.vision import cube_live as cl
from app.vision import cube_reader as cr
from app.vision import sim_depth as sd
from app.vision import table_calib as tc

LOOK = sd.Look(noise_mm=2.0, holes=0.02)


def world(cells, pose: cr.CubePose) -> set[tuple[int, int, int]]:
    """칸 (i, j, 층) → 실제 큐브(sd.POSE) 기준 칸 번호. 판독이 칸 번호를 다르게 매기거나
    자리를 몇 mm 다르게 잡아도, 같은 칸이면 같다 (반 칸 12.5 mm 안)."""
    out = set()
    for i, j, k in cells:
        x, y = pose.to_table(np.array(i * cr.CUBE_MM + 12.5), np.array(j * cr.CUBE_MM + 12.5))
        u, v = sd.POSE.to_cube(x, y)
        out.add(
            (int(np.floor(float(u) / cr.CUBE_MM)), int(np.floor(float(v) / cr.CUBE_MM)), int(k))
        )
    return out


def wide(view: cr.TopView, pad_mm: float = 60.0) -> cr.TopView:
    """가짜 지도는 큐브 둘레 30 mm 뿐 → 첫 조각만 있을 때 3×3 격자가 지도 밖으로 나간다.
    실물 위 카메라는 작업대 전체를 보므로, 둘레를 빈 작업대(높이 0 + 잡음)로 넓힌다."""
    k = int(pad_mm / view.mm_per_px)
    rng = np.random.default_rng(0)
    h = np.pad(view.height, k, constant_values=0.0)
    edge = np.ones_like(h, bool)
    edge[k:-k, k:-k] = False
    h[edge] = rng.normal(0, 2.0, int(edge.sum()))
    c = np.pad(view.color, k, constant_values="")
    off = k * view.mm_per_px
    return cr.TopView(h, c, view.x0 - off, view.y0 - off, view.mm_per_px)


def world_state(state: dict, pose: cr.CubePose) -> dict[str, set]:
    return {p: world(c, pose) for p, c in state.items()}


def build_order(sol) -> list[str]:
    """받침 규칙(떠 있지 않게)을 지키는 놓는 순서. 늘 같은 순서가 나오게 이름순으로 고른다."""
    order: list[str] = []
    filled: frozenset = frozenset()
    while len(order) < len(sol):
        p = next(q for q in sorted(sol) if q not in order and soma.supported(sol[q], filled))
        order.append(p)
        filled = filled | sol[p]
    return order


def test_reads_seven_pieces_one_by_one():
    """하나씩 놓은 7조각을 순서 · 자리 모두 맞게 읽는다 (원점 없이 시작)."""
    rng = random.Random(3)
    sol = soma.solutions()[0]
    state: dict = {}
    pose = None
    truth: dict = {}
    for p in build_order(sol):
        truth[p] = sol[p]
        view = wide(sd.render(truth, LOOK, rng))
        r = cl.read_view(state, view, pose)
        assert r.guess.piece == p, (p, r.guess.reason)
        assert world(r.guess.cells, r.pose) == world(sol[p], sd.POSE)
        state, pose = {**r.before, p: r.guess.cells}, r.pose
        assert world_state(state, pose) == world_state(truth, sd.POSE)


def _p_then_a():
    """P 를 먼저 바닥에 놓고, 그다음 A 를 P 에 붙여 놓을 수 있는 해답 하나."""
    for s in soma.solutions():
        p, a = s["soma_p"], s["soma_a"]
        if soma.supported(p, frozenset()) and soma.supported(a, p) and min(z for *_, z in p) == 0:
            touch = any(
                abs(x1 - x2) + abs(y1 - y2) + abs(z1 - z2) == 1
                for x1, y1, z1 in p
                for x2, y2, z2 in a
            )
            if touch:
                return p, a
    raise AssertionError("P → A 순서 해답이 없음")


def test_first_piece_wrong_angle_is_read_again():
    """12/10 녹화: P 혼자일 때 다른 방향으로 잘못 읽음 → 다음 A 가 '어느 조각으로도 설명 안 됨'.
    첫 조각 자리를 다시 읽어 P · A 둘 다 맞게 고쳐야 한다."""
    rng = random.Random(5)
    p_cells, a_cells = _p_then_a()
    view = wide(sd.render({"soma_p": p_cells, "soma_a": a_cells}, LOOK, rng))
    wrong = next(  # P 를 바닥에 다르게 놓은 자리 중, 원래 판독이 A 를 못 읽는 첫 것 (실물 증상)
        c
        for c in sorted(soma.placements("soma_p"), key=sorted)
        if c != p_cells
        and min(z for *_, z in c) == 0
        and cr.read_auto({"soma_p": c}, view, sd.POSE)[0].piece is None
    )
    r = cl.read_view({"soma_p": wrong}, view, sd.POSE)
    assert r.guess.piece == "soma_a", r.guess.reason
    assert world(r.guess.cells, r.pose) == world(a_cells, sd.POSE)
    assert world(r.before["soma_p"], r.pose) == world(p_cells, sd.POSE)
    assert "첫 조각" in r.note


def test_reads_when_columns_are_hidden():
    """맨 위 조각에 가려 9기둥 중 5기둥만 재져도 새 조각을 읽는다.
    (원래는 '7기둥 넘게 못 잼'이면 포기)"""
    rng = random.Random(9)
    sol = soma.solutions()[0]
    order = build_order(sol)
    before = {p: sol[p] for p in order[:3]}
    new = order[3]
    view = wide(sd.render({**before, new: sol[new]}, sd.Look(noise_mm=2.0), rng))
    foot = {(i, j) for i, j, _ in sol[new]}
    hide = [(i, j) for i in range(3) for j in range(3) if (i, j) not in foot][:4]
    X, Y = view.grid()
    u, v = sd.POSE.to_cube(X, Y)
    for i, j in hide:
        sel = (u >= i * 25) & (u < (i + 1) * 25) & (v >= j * 25) & (v < (j + 1) * 25)
        view.height[sel] = np.nan
    hts, _ = cr.columns(view, sd.POSE)
    assert int((~np.isnan(hts)).sum()) == 5  # 시험 장면이 정말 5기둥만 남았는지
    r = cl.read_view(before, view, sd.POSE)
    assert r.guess.piece == new, r.guess.reason
    assert world(r.guess.cells, r.pose) == world(sol[new], sd.POSE)


def test_side_camera_from_team_calibration():
    """옆 카메라 3D 모델은 팀 보정 H(config/camera_calibration.yaml)에서 만든다.
    바닥 점을 사진에 찍었다가 H 로 되돌리면 제자리여야 한다. 기준 = H 자체의 검증 오차
    (holdout_err_mean_mm, 12/08 약 5 mm): H 는 렌즈 가운데 · 정사각 픽셀을 가정하지 않아
    3D 모델(그 가정을 씀)로는 똑같이 못 만든다 — 12/10 재 보니 최대 약 3 mm."""
    cfg = tc.team_only()
    cam = cl.side_camera(cfg)
    assert cam.center()[2] > 100  # 카메라는 작업대 위에
    xs, ys = np.meshgrid(np.linspace(150, 350, 5), np.linspace(20, 200, 5))
    P = np.c_[xs.ravel(), ys.ravel(), np.zeros(xs.size)]
    px = cam.project(P)
    side = cfg["cameras"]["side"]
    back = tc.apply_h(np.asarray(side["H"], float), px)
    assert float(np.abs(back - P[:, :2]).max()) < side.get("holdout_err_mean_mm", 5.0)
