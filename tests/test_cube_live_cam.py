"""소마 큐브 판독 부품 — PR2b: 카메라 사진 → 관찰 (#228). 로봇 · 카메라 없음.

cube_live_cam 은 위 깊이 · 위 색 · 옆 색 사진을 CubeLive 가 읽을 관찰(Obs)로 바꾼다.
여기서는 가짜 높이 · 가짜 색 표로 그 안의 판단(작업대 구역 · 칸 출석 · 손)만 본다.
녹화로 하는 전체 확인은 spikes/cube_live_replay.py.
"""

from __future__ import annotations

import random

import numpy as np
from test_cube_live import wide
from test_cube_live_step import ORDER, SOL

from app.vision import cube_colors as cc
from app.vision import cube_live as cl
from app.vision import cube_live_cam as cam
from app.vision import cube_reader as cr
from app.vision import sim_depth as sd

LAYOUT = cam.Layout.from_config()


def test_layout_reads_team_config():
    """전달 칸 사이의 조립은 읽고 전달 칸 자체는 제외한다. 수납칸 7개 (config 읽기만)."""
    assert set(LAYOUT.storage) == {f"S{i}" for i in range(1, 8)}
    assert LAYOUT.in_assembly(np.array([310, 310, 520]), np.array([130, 155, 130])).tolist() == [
        True,
        True,
        False,
    ]
    xs = np.array([262.5, 60.0, 135.0])  # 큐브 자리 · 전달 칸 H1 · 수납칸 S1
    ys = np.array([92.5, 130.0, 365.0])
    assert LAYOUT.in_assembly(xs, ys).tolist() == [True, False, False]


def _votes(n: int, **cnt: int) -> tuple[int, dict[str, int]]:
    return n, {f"soma_{k}": v for k, v in cnt.items()}


def test_slot_attendance():
    """칸 출석: 그대로인 칸은 이름 유지 · 새로 찬 칸은 색 표 많은 조각 · 걸친 색이면 빠진 것."""
    empty = _votes(0)
    votes = {s: empty for s in LAYOUT.storage}
    votes["S1"] = _votes(300, l=40, t=2)  # 그대로 L
    votes["S2"] = _votes(300, t=30, z=5)  # 새로 참 → T
    votes["S3"] = _votes(300, z=3, v=40)  # 원래 P 였는데 V 색만 → 옆 V 가 걸친 것, P 는 빠짐
    votes["S4"] = _votes(20, a=20)  # 점이 너무 적음 → 빈 칸
    prev = {"S1": "soma_l", "S3": "soma_p", "S4": "soma_a"}
    got = cam.assign_slots(prev, votes)
    assert got["S1"] == "soma_l" and got["S2"] == "soma_t"
    assert got.get("S3") != "soma_p" and "S4" not in got
    assert len(set(got.values())) == len(got)  # 한 조각은 한 칸


def _heights(*boxes):
    """매트 전체(580 × 420 mm, 2 mm 간격) 높이 + 상자들 (x0, y0, x1, y1, 높이)."""
    xs, ys = np.arange(1, 580, 2.0), np.arange(1, 420, 2.0)
    X, Y = np.meshgrid(xs, ys)
    h = np.zeros_like(X)
    for x0, y0, x1, y1, z in boxes:
        h[(X >= x0) & (X <= x1) & (Y >= y0) & (Y <= y1)] = z
    return h, X, Y


def test_hand_on_bench_blocks_reading():
    """작업대 위 높은 손 · 가장자리로 들어온 팔은 손. 큐브만 있거나 보관대 쪽 손은 손 아님."""
    assert not cam.hand_seen(*_heights((250, 80, 325, 155, 75)), LAYOUT)  # 큐브만
    assert cam.hand_seen(*_heights((200, 60, 260, 120, 130)), LAYOUT)  # 손등 130 mm
    assert cam.hand_seen(*_heights((0, 40, 60, 120, 45)), LAYOUT)  # 왼쪽 끝에서 들어온 팔
    assert not cam.hand_seen(*_heights((200, 300, 260, 360, 130)), LAYOUT)  # 보관대 쪽 손
    assert cam.hand_seen(*_heights((250, 80, 325, 155, 75)), LAYOUT, unknown_px=5000)  # 소매 색


def test_view_clears_outside_bench():
    """수납칸 · 전달 칸에 있는 조각은 큐브로 안 보게 0 mm 로 지운다."""
    h, X, Y = _heights((250, 80, 300, 105, 25), (40, 110, 80, 150, 50))  # 큐브 자리 · 전달 칸 H1
    view = cr.TopView(h, np.full(h.shape, "", dtype=object), 0.0, 0.0, 2.0)
    out = cam.assembly_view(view, LAYOUT)
    assert np.nanmax(out.height[(X > 250) & (X < 300) & (Y > 80) & (Y < 105)]) == 25
    assert np.nanmax(out.height[(X > 40) & (X < 80) & (Y > 110) & (Y < 150)]) == 0


def test_colors_round_trip(tmp_path):
    t = cc.ColorTable(["soma_a", "soma_v"], np.array([[49.0, 129, 137], [60, 160, 90]]), 28.0)
    f = tmp_path / "colors.json"
    cam.save_colors({"top": t, "side": t}, f)
    back = cam.load_colors(f)
    assert back["side"].names == t.names and back["top"].max_dist == 28.0
    assert np.allclose(back["top"].lab, t.lab)


def test_old_colors_file_swaps_a_and_b(tmp_path):
    """12/15 전 색표 (갈색을 soma_a 로 적음) 는 A · B 를 맞바꿔 읽는다 — 실물은 초록 A · 갈색 B."""
    import json

    f = tmp_path / "old.json"
    lab = [[30.0, 140, 150], [50, 90, 140], [60, 160, 90]]
    old = {"top": {"names": ["soma_a", "soma_b", "soma_v"], "lab": lab, "max_dist": 28.0}}
    f.write_text(json.dumps(old), encoding="utf-8")
    assert cam.load_colors(f)["top"].names == ["soma_b", "soma_a", "soma_v"]
    t = cc.ColorTable(["soma_a", "soma_b"], np.array(lab[:2]), 28.0)
    cam.save_colors({"top": t}, f)  # 새 파일은 표시를 남겨 다시 바꾸지 않는다
    assert cam.load_colors(f)["top"].names == ["soma_a", "soma_b"]


class FakeCams:
    """사진 대신 가짜 장면을 관찰로 — CubeLive.step 이 사진을 cams.observe 로 넘기는지만 본다."""

    def __init__(self):
        self.rng = random.Random(0)
        self.poses = []

    def observe(self, top_rgb, top_d, side_rgb, t, pose, slots):
        self.poses.append(pose)
        asm, hand = top_d
        return cl.Obs(wide(sd.render(asm, sd.Look(), self.rng)), t, hand=hand)


def test_step_goes_through_cameras():
    """CubeLive(cams).step(사진 3장, t) = cams.observe → step_view.
    읽은 큐브 자리를 다음 관찰에 넘긴다."""
    fake = FakeCams()
    live = cl.CubeLive(cams=fake)
    asm = {ORDER[0]: SOL[ORDER[0]]}
    t = 0.0
    for hand in (True, False, False, False, False):
        r = live.step(None, (asm, hand), None, t)
        t += 0.5
    assert r.order == [ORDER[0][5:].upper()]
    assert fake.poses[0] is None and fake.poses[-1] == r.pose


def test_hand_away_from_cube_does_not_block():
    """12/15: 손이 큐브에서 떨어져 있으면 손 자리만 지우고 읽는다. 큐브 옆에 붙으면 기다린다."""
    c = cam.CubeCameras.__new__(cam.CubeCameras)
    c.layout = LAYOUT
    pose = cr.CubePose(250.0, 80.0, 0.0)  # 큐브 (250~325, 80~155)
    seeds = np.zeros(_heights()[0].shape, bool)
    for box, near in [((450, 60, 510, 120, 130), False), ((330, 90, 380, 140, 130), True)]:
        h, X, Y = _heights((250, 80, 325, 155, 75), box)
        assert cam.hand_seen(h, X, Y, LAYOUT)
        region = c._hand_region(h, X, Y, seeds)
        assert c._hand_near(region, X, Y, pose) is near, box
        assert (
            not region[(X > 270) & (X < 305) & (Y > 100) & (Y < 135)].any() or near
        )  # 큐브는 손 아님


def test_team_colors_file_is_already_green_a():
    """레포에 있는 팀 색표는 이미 새 이름 (갈색 = soma_b) 이라 다시 맞바꾸지 않는다."""
    from pathlib import Path

    t = cam.load_colors(Path(__file__).resolve().parents[1] / "config/cube_live/soma_colors.json")
    top = t["top"]
    brown = top.names.index("soma_b")
    green = top.names.index("soma_a")
    # 갈색은 초록보다 a(빨강 쪽) 값이 크다 (LAB a 축, 128 = 무채색)
    assert top.lab[brown][1] > 128 > top.lab[green][1]


def test_rotated_corner_is_not_a_hand_contact():
    """손이 큐브를 감싼 사각형 안에 있어도 실제 모서리에서 멀면 판독을 막지 않는다."""
    c = cam.CubeCameras.__new__(cam.CubeCameras)
    pose = cr.CubePose(220, 80, 45)
    h, x, y = _heights((280, 195, 300, 215, 110))
    assert not c._hand_near(h > 0, x, y, pose)
    assert c._hand_near(h > 0, x - 55, y - 15, pose)


def test_surface_depth_breaks_color_tie():
    """색이 똑같은 두 후보 중 실제로 보이는 면의 높이가 맞는 쪽을 고른다."""
    from types import SimpleNamespace

    from test_cube_colors import centre, look_at

    c = cam.CubeCameras.__new__(cam.CubeCameras)
    c.top_cam = c.side_cam = look_at(centre() + [0, 0, 600], centre())
    c.plane = SimpleNamespace(z=lambda x, y: np.zeros_like(x))
    table = cc.ColorTable(["soma_t"], np.array([[0, 128, 128]]))
    c.colors = {"top": table, "side": table}
    rgb = np.zeros((480, 640, 3), np.uint8)
    v, u = np.indices(rgb.shape[:2])
    cx, cy, cz = c.top_cam.center()
    z = np.full_like(u, 75.0, dtype=float)
    x, y = cx + (u - 320) * (cz - z) / 600, cy - (v - 240) * (cz - z) / 600
    pose = cr.CubePose(cx - 37.5, cy - 37.5, 0)
    high = {"soma_t": frozenset((i, j, 2) for i in range(3) for j in range(3))}
    low = {"soma_t": frozenset((i, j, 0) for i in range(3) for j in range(3))}
    check = c.color_for_pose(rgb, rgb, x, y, z)(pose)
    assert check(high) < check(low)
    z[:] = np.nan
    missing = c.color_for_pose(rgb, rgb, x, y, z)(pose)
    assert missing(high) == missing(low)
