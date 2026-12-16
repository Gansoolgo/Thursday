"""#5 좌표 보정 계산 테스트 — 알고 있는 변환으로 만든 마커 모서리에서 보정을 되찾는다.

OpenCV 없이 돈다."""

import numpy as np
import pytest

from spikes import calibration as cal

# 작업대 mm → 픽셀 (위에서 비스듬히 본 카메라처럼 원근이 있는 변환)
H_TRUE_MM_TO_PX = np.array([[0.9, 0.12, 80.0], [-0.05, 0.75, 60.0], [0.0001, 0.0004, 1.0]])


def _detected(rotate: int = 0, flip: bool = False, noise_px: float = 0.0, drop=()):
    rng = np.random.default_rng(0)
    mk = cal.DEFAULT_MARKERS
    out = {}
    for i, c in mk["centers_mm"].items():
        if i in drop:
            continue
        mm = cal.ideal_corners(c, mk["size_mm"])
        mm = np.roll(mm[::-1] if flip else mm, rotate, axis=0)  # 마커를 돌려 붙인 경우
        px = cal.apply_h(H_TRUE_MM_TO_PX, mm) + rng.normal(0, noise_px, (4, 2))
        out[i] = px
    return out


def test_homography_roundtrip():
    src = np.array([[0, 0], [100, 0], [100, 80], [0, 80], [50, 40]], float)
    dst = cal.apply_h(H_TRUE_MM_TO_PX, src)
    h = cal.fit_homography(src, dst)
    assert np.allclose(cal.apply_h(h, src), dst, atol=1e-6)


@pytest.mark.parametrize("rotate,flip", [(0, False), (1, False), (3, True)])
def test_fit_from_markers_any_orientation(rotate, flip):
    res = cal.fit_from_markers(_detected(rotate, flip), cal.DEFAULT_MARKERS)
    assert res["points"] == 16 and res["markers_used"] == [0, 1, 2, 3]
    assert res["fit_err_max_mm"] < 0.01 and res["holdout_err_max_mm"] < 0.01
    px = cal.apply_h(H_TRUE_MM_TO_PX, [[265, 190]])
    assert np.allclose(cal.apply_h(res["H"], px), [[265, 190]], atol=0.01)


def test_holdout_error_is_not_zero_with_noise():
    """맞춘 점 오차만 보면 0에 가깝게 나와 속는다 → 뺀 마커로 잰 오차가 더 커야 정상."""
    res = cal.fit_from_markers(_detected(noise_px=0.8), cal.DEFAULT_MARKERS)
    assert res["holdout_err_mean_mm"] > res["fit_err_mean_mm"] > 0


def test_three_markers_still_fit_but_no_holdout():
    res = cal.fit_from_markers(_detected(drop=(2,)), cal.DEFAULT_MARKERS)
    assert res["points"] == 12 and "holdout_err_mean_mm" not in res


def test_needs_three_markers():
    with pytest.raises(ValueError):
        cal.fit_from_markers(_detected(drop=(1, 2)), cal.DEFAULT_MARKERS)


def test_save_and_pixel_to_table(tmp_path):
    pytest.importorskip("yaml")
    path = tmp_path / "camera_calibration.yaml"
    res = cal.fit_from_markers(_detected(), cal.DEFAULT_MARKERS)
    cal.save_camera(0, res, path, extra={"image_size": [640, 480]})
    cal.save_camera(1, res, path)
    cfg = cal.load_config(path)
    assert set(cfg["cameras"]) == {"front", "side"}
    assert path.read_text(encoding="utf-8").startswith("# 카메라")
    u, v = cal.apply_h(H_TRUE_MM_TO_PX, [[100, 200]])[0]
    x, y, z = cal.pixel_to_table(u, v, cam=0, cfg=cfg)
    assert abs(x - 100) < 0.01 and abs(y - 200) < 0.01 and z == 0.0


def test_missing_camera_raises():
    with pytest.raises(LookupError):
        cal.camera_h(1, {"markers": cal.DEFAULT_MARKERS, "cameras": {}})


def test_marker_center_is_diagonal_intersection():
    """원근으로 찌그러진 네모에서도 중심 = 대각선 교점 (모서리 평균과 다름)."""
    sq = cal.ideal_corners((200.0, 150.0), 50.0)
    px = cal.apply_h(H_TRUE_MM_TO_PX, sq)
    want = cal.apply_h(H_TRUE_MM_TO_PX, [[200.0, 150.0]])[0]
    assert np.allclose(cal.marker_center(px), want, atol=1e-6)


def test_sheet_errors_zero_for_exact_placement_and_detects_scale():
    layout = cal.verify_layout()
    ang = np.deg2rad(23)
    r = np.array([[np.cos(ang), -np.sin(ang)], [np.sin(ang), np.cos(ang)]])
    placed = {i: r @ np.array(xy) + [150, 80] for i, xy in layout.items() if i < 20}
    errs = cal.sheet_errors(placed)
    assert len(errs) == 6
    assert max(np.hypot(e["x"] - e["true_x"], e["y"] - e["true_y"]) for e in errs) < 1e-6
    # 보정이 3% 크게 잰다면 → 오차로 드러나야 함
    scaled = {i: p * 1.03 for i, p in placed.items()}
    worst = max(
        np.hypot(e["x"] - e["true_x"], e["y"] - e["true_y"]) for e in cal.sheet_errors(scaled)
    )
    assert worst > 2.0


def test_sheet_errors_needs_three_markers_per_sheet():
    layout = cal.verify_layout()
    assert cal.sheet_errors({10: np.array(layout[10]), 11: np.array(layout[11])}) == []


def test_drift_check_ok_then_warns_when_camera_moved():
    res = cal.fit_from_markers(_detected(noise_px=0.3), cal.DEFAULT_MARKERS)
    r = cal.drift_check(_detected(), res["H"], cal.DEFAULT_MARKERS)
    assert r["status"] == "ok" and r["seen"] == [0, 1, 2, 3] and r["max_mm"] < 2
    # 카메라가 살짝 움직임 = 화면이 오른쪽으로 12px 밀림 → 저장된 보정으로는 틀어져 보여야 함
    moved = {i: c + [12.0, 0.0] for i, c in _detected().items()}
    r = cal.drift_check(moved, res["H"], cal.DEFAULT_MARKERS)
    assert r["status"] == "warn" and r["max_mm"] > cal.DRIFT_WARN_MM


def test_drift_check_unknown_when_corners_hidden():
    res = cal.fit_from_markers(_detected(), cal.DEFAULT_MARKERS)
    r = cal.drift_check(_detected(drop=(1, 2, 3)), res["H"], cal.DEFAULT_MARKERS)
    assert r["status"] == "unknown" and r["missing"] == [1, 2, 3]
    # 2개만 보여도 판단은 한다 (팔이 일부를 가린 경우)
    assert cal.drift_check(_detected(drop=(1, 2)), res["H"], cal.DEFAULT_MARKERS)["status"] == "ok"


def test_error_summary_go_rule():
    s = cal.error_summary([[0, 0], [10, 0]], [[3, 4], [10, 12]])
    assert s == {"n": 2, "mean_mm": 8.5, "max_mm": 12.0, "go": True}


def test_grid_marker_centers():
    """D-16 12/03: 원점 = 2번 마커 바깥 모서리, 0번 쪽이 (+, +). 중심은 모서리에서 한 변 절반 안쪽.
    12/16 마커 50 → 80mm."""
    c = cal.grid_marker_centers(580.0, 420.0, 50.0)
    assert c == {0: [555.0, 395.0], 1: [25.0, 395.0], 2: [25.0, 25.0], 3: [555.0, 25.0]}
    c = cal.grid_marker_centers(580.0, 420.0, 80.0)
    assert c == {0: [540.0, 380.0], 1: [40.0, 380.0], 2: [40.0, 40.0], 3: [540.0, 40.0]}
    assert {k: v for k, v in cal.DEFAULT_MARKERS["centers_mm"].items()} == c
    assert cal.grid_marker_centers() == c
    assert cal.GRID_W_MM == 600 - 2 * cal.EDGE_SHORT_MM
    assert cal.GRID_H_MM == 450 - 2 * cal.EDGE_LONG_MM
