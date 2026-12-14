"""위층 잡기 동작 후보 계산 (spikes/upper_grasp_check.py). 계산만 — 장치를 열지 않는다."""

import math

import numpy as np

from app.skills import motion
from app.skills import pick_place as pk
from spikes import upper_grasp_check as ug


def test_misalignment_grows_with_tilt_and_face_offset():
    assert ug.misalign_deg(0.0, 45.0) == 0.0
    assert ug.misalign_deg(30.0, 0.0) == 0.0
    assert math.isclose(ug.misalign_deg(90.0, 20.0), 20.0)
    assert ug.misalign_deg(15.0, 45.0) < 11.0 < ug.misalign_deg(30.0, 45.0)


def test_zero_tilt_is_the_same_pose_as_vertical_ik():
    got = ug.tilted_ik("follower_1", 150.0, 320.0, 37.5, 90.0, 0.0, down=True)
    want = motion.mat_solver("follower_1")(150.0, 320.0, 37.5, 0.0, None, True)
    assert got is not None and want is not None
    assert np.allclose(got[0], want, atol=0.5)
    assert got[1] < 1.0


def test_tilted_pose_leans_the_tool_and_stays_within_misalignment():
    got = ug.tilted_ik("follower_1", 150.0, 320.0, 62.5, 40.0, 15.0, down=True)
    assert got is not None
    frame = pk.real_kinematics("follower_1").frame(got[0])
    lean = math.degrees(math.acos(float(frame[2, 2])))
    assert 9.0 < lean < 21.0
    assert got[1] <= ug.MISALIGN_MAX_DEG
