"""소마 자세 → 관절값 (spikes/soma_grasp_joints.py).

mat_to_joints 는 가짜로 바꿔 계산 경로만 확인한다.
"""

import pytest

from app.skills.grasp import SHAPES
from app.vision import soma_pose as sp
from spikes import soma_grasp_joints as gj

CUBE = 25.0


def test_grasp_joints_calls_ik(monkeypatch):
    calls = []

    def fake(arm, x, y, z, yaw, **kw):
        calls.append((arm, x, y, z, yaw))
        return "q"

    monkeypatch.setattr(gj, "mat_to_joints", fake)
    flat = sp.resting_postures(SHAPES["soma_l"])[0]
    fit = sp.PieceFit("soma_l", 0, flat.cells, 0.0, (150.0, 300.0, CUBE / 2), 1, 1.0, 1.0)
    out = gj.grasp_joints(fit, "follower_1", cube_mm=CUBE, max_open_mm=60.0)
    assert out and out[0][1] == "q"
    assert calls[0][0] == "follower_1"
    assert calls[0][3] == pytest.approx(CUBE / 2)
