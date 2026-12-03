"""소마 조각 색 · 꼭짓점 (spikes/soma_keypoints.py): 가짜 그림으로 확인 (카메라 · 로봇 없음)."""

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")

from spikes import soma_keypoints as kp  # noqa: E402


def l_shape_mask():
    """ㄱ자 (꼭짓점 6개) 마스크."""
    m = np.zeros((120, 120), np.uint8)
    cv2.fillPoly(m, [np.array([[20, 20], [100, 20], [100, 50], [50, 50], [50, 100], [20, 100]])], 1)
    return m.astype(bool)


def test_corners_l_shape_has_six():
    pts = kp.corners_from_mask(l_shape_mask())
    assert len(pts) == 6
    truth = np.array([[20, 20], [100, 20], [100, 50], [50, 50], [50, 100], [20, 100]], float)
    assert kp.chamfer(pts, truth) < 1.5


def test_corners_subpix_with_gray_stays_close():
    m = l_shape_mask()
    gray = (m * 200 + 30).astype(np.uint8)
    pts = kp.corners_from_mask(m, gray)
    assert len(pts) == 6
    assert kp.chamfer(pts, kp.corners_from_mask(m)) < 2.0


def test_corners_empty_mask():
    assert kp.corners_from_mask(np.zeros((10, 10), bool)).shape == (0, 2)


def test_chamfer_zero_and_shift():
    a = np.array([[0, 0], [10, 0], [0, 10]], float)
    assert kp.chamfer(a, a) == 0
    assert kp.chamfer(a, a + [3, 4]) == pytest.approx(5.0)
    assert kp.chamfer(a, np.zeros((0, 2))) > 1e6


def test_shade_terms_top_brighter_and_explained():
    """면 번호대로 밝기가 나뉘고 윗면(5)이 밝으면 R² ≈ 1, 윗면 점수 > 0. 반대면 < 0."""
    from spikes.soma_multiview import shade_terms

    lab = np.zeros((20, 20), np.uint8)
    lab[:, :10] = 5  # 윗면
    lab[:, 10:] = 1  # 옆면
    mask = np.ones((20, 20), bool)
    gray = np.where(lab == 5, 180.0, 90.0)
    r2, top = shade_terms(lab, gray, mask)
    assert r2 == pytest.approx(1.0)
    assert top > 0.9
    r2, top = shade_terms(lab, 270.0 - gray, mask)
    assert top < -0.9
    assert shade_terms(lab, np.full((20, 20), 100.0), mask) == (0.0, 0.0)


def test_color_feature_separates_hues():
    """빨강 · 파랑 조각은 a·b 히스토그램이 달라 대표값에 각각 붙는다."""
    m = np.zeros((40, 40), bool)
    m[10:30, 10:30] = True

    def lab_of(bgr):
        img = np.full((40, 40, 3), bgr, np.uint8)
        return cv2.cvtColor(img, cv2.COLOR_BGR2LAB).astype(float)

    red, blue = kp.piece_color(lab_of((30, 30, 200)), m), kp.piece_color(lab_of((200, 60, 30)), m)
    assert red.sum() == pytest.approx(1.0)
    protos = {"soma_v": red, "soma_z": blue}
    assert kp.nearest_color(kp.piece_color(lab_of((40, 35, 190)), m), protos) == "soma_v"
    assert kp.nearest_color(kp.piece_color(lab_of((190, 70, 40)), m), protos) == "soma_z"
