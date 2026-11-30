"""보정 계산 테스트 — 알고 있는 변환으로 만든 마커 위치에서 호모그래피를 되찾는다."""

import numpy as np
import pytest

from app.vision import calib

cv2 = pytest.importorskip("cv2")


def _fake_markers(H_true):
    inv = np.linalg.inv(np.asarray(H_true))
    out = {}
    for i, (x, y) in calib.DEFAULT_LAYOUT.items():
        c = np.array([[x - 10, y - 10], [x + 10, y - 10], [x + 10, y + 10], [x - 10, y + 10]])
        out[i] = calib.to_mm(inv, c)  # mm → 픽셀
    return out


def test_fit_recovers_known_mapping():
    H_true = [[0.8, 0.05, -40], [0.02, 0.9, -20], [0.0001, 0.00005, 1]]
    res = calib.fit_homography(_fake_markers(H_true), calib.DEFAULT_LAYOUT)
    assert res is not None and res["err_max_mm"] < 0.5
    px = calib.to_mm(np.linalg.inv(H_true), [[200, 300]])
    assert np.allclose(calib.to_mm(res["H"], px), [[200, 300]], atol=0.5)


def test_needs_four_markers():
    m = _fake_markers(np.eye(3))
    m.pop(3)
    assert calib.fit_homography(m, calib.DEFAULT_LAYOUT) is None


def test_detect_on_blank_image_finds_nothing():
    assert calib.detect_markers(np.zeros((120, 160, 3), np.uint8)) == {}


def test_save_and_load(tmp_path):
    calib.save(
        "top",
        {"H": np.eye(3).tolist(), "err_mean_mm": 1.0, "err_max_mm": 2.0, "used": [0, 1, 2, 3]},
        tmp_path,
    )
    assert calib.load("top", tmp_path)["used"] == [0, 1, 2, 3]
    assert calib.load("side", tmp_path) is None
