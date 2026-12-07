"""모든 카메라로 집기 준비 (spikes/wrist_grasp_flow.py): 팔 · 카메라 없이 계산만 확인."""

import math

import numpy as np
import pytest

pytest.importorskip("cv2")

from test_wrist_ref import render  # noqa: E402

from app.skills.grasp import SHAPES  # noqa: E402
from app.vision import wrist_align as wa  # noqa: E402
from spikes import wrist_grasp_flow as gf  # noqa: E402

CELLS, TARGET = SHAPES["soma_l"], (1, 0, 0)


def test_match_footprint_finds_turn_and_rejects_mirror():
    _, ref, _ = gf.ref_footprint("soma_l", (100, 265))
    _, now, _ = gf.ref_footprint("soma_l", (160, 300), 30.0)
    th, t, rms = gf.match_footprint(ref, now[::-1])  # 칸 순서가 달라도
    assert abs(th - 30.0) < 1e-6 and rms < 1e-6
    moved = ref @ gf.rot(th).T + t
    assert np.allclose(np.sort(moved, axis=0), np.sort(now, axis=0))
    mirror = now * [-1, 1]
    assert gf.match_footprint(ref, mirror)[2] > gf.MATCH_RMS_MM


def test_ref_grasp_is_middle_cell_front_back():
    xy, yaw = gf.ref_grasp("soma_l", (100, 265))
    assert np.allclose(xy, (137.5, 277.5)) and yaw == 90.0
    assert gf.wrap90(-90.0) == 90.0 and gf.wrap90(120.0) == -60.0


def fake_ref(theta=0.0):
    ref = render(CELLS, TARGET, 0, 0, 0)
    s = [
        (render(CELLS, TARGET, dx, dy, 0), (dx, dy))
        for dx, dy in [(8, 0), (-8, 0), (0, 8), (0, -8)]
    ]
    _, foot, _ = gf.ref_footprint("soma_l", (100, 265))
    return gf.RefSet(
        wa.fit_ref(ref, s),
        np.array([137.0, 295.0, 35.0]),
        foot,
        np.array([137.5, 277.5]),
        90.0,
        90.0,
        45.0,
        "follower_1",
        "soma_l",
    )


def test_view_and_grasp_follow_piece():
    rs = fake_ref()
    v = gf.view_target(rs, 0.0, np.zeros(2))
    assert (v["x"], v["y"], v["yaw"]) == (137.0, 295.0, 90.0)
    v = gf.view_target(rs, 90.0, np.array([10.0, 0.0]))
    assert math.isclose(v["x"], -295.0 + 10.0, abs_tol=0.01) and math.isclose(v["y"], 137.0)
    g = gf.grasp_from(rs, 90.0, np.array([10.0, 0.0]))
    assert g["yaw"] == 0.0


def test_align_step_brings_back(monkeypatch):
    """집게가 (+4, -3) 어긋나 있으면 고칠 양 ≈ (-4, +3), 조각 자리는 그대로 다시 잡힌다."""
    from spikes import wrist_align_check as wc

    rs = fake_ref()
    monkeypatch.setattr(wc, "grip_mat", lambda q, arm: np.array([141.0, 292.0, 35.0]))
    monkeypatch.setattr(gf, "ik_joints", lambda *a, **k: [0.0] * 5)
    step = gf.align_step(rs, render(CELLS, TARGET, 4, -3, 0), [0] * 5, 0.0)
    assert step["status"] == "OK" and not step["done"]
    assert abs(step["corr_mm"][0] + 4) < 1.5 and abs(step["corr_mm"][1] - 3) < 1.5
    assert np.hypot(*step["piece_t"]) < 1.5
    assert abs(step["grasp"]["x"] - 137.5) < 1.5 and abs(step["grasp"]["y"] - 277.5) < 1.5
    done = gf.align_step(rs, render(CELLS, TARGET, 0, 0, 0), [0] * 5, 0.0)
    assert done["done"]
    assert gf.align_step(rs, None, [0] * 5, 0.0)["status"] == "NOT_FOUND"


def test_ref_roundtrip_and_command(tmp_path):
    rs = fake_ref()
    p = tmp_path / "r.npz"
    gf.save_ref(rs, p)
    back = gf.load_ref(p)
    assert np.allclose(back.ref.J, rs.ref.J) and back.piece == "soma_l" and back.view_z == 45.0
    cmd = gf.pick_command("follower_1", {"x": 140.0, "y": 280.0, "yaw": 90.0})
    assert "--from 140.0 280.0 90.0 --to 140.0 280.0 90.0" in cmd
    assert gf.area_note("follower_1", 140.0, 280.0) is None
    assert gf.area_note("follower_1", 300.0, 280.0) and gf.area_note("follower_2", 1, 1)
