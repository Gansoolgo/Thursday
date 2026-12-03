"""소마 조각 Codex 버전 (spikes/soma_codex.py): 가짜 카메라로 확인 (카메라 · 로봇 없음)."""

import numpy as np
import pytest

pytest.importorskip("cv2")

from app.vision import soma_pose as sp  # noqa: E402
from spikes import soma_codex as cx  # noqa: E402


def overhead_cam():
    """매트 위 500mm 에서 거의 수직으로 내려다보는 카메라."""
    K = np.array([[500.0, 0, 320], [0, 500.0, 240], [0, 0, 1]])
    R = np.diag([1.0, -1.0, -1.0])  # 카메라 z = 아래
    C = np.array([0.0, 0.0, 500.0])
    return sp.CameraModel(K, R, -R @ C)


def test_surface_vertices_single_cube_and_bar():
    assert len(cx.surface_vertices([(0, 0, 0)])) == 8
    # 1×3 막대: 가운데 이음점(평평한 면)은 빠지고 양 끝 8개만
    assert len(cx.surface_vertices([(0, 0, 0), (1, 0, 0), (2, 0, 0)])) == 8


def test_surface_vertices_l_tromino():
    # ㄴ자 3칸: 바깥 6 꼭짓점 × 위아래 2 = 12
    assert len(cx.surface_vertices([(0, 0, 0), (1, 0, 0), (0, 1, 0)])) == 12


def test_tilted_camera_zero_tilt_matches_camera():
    cam = overhead_cam()
    cells = [(0, 0, 0)]
    t = cx.tilted_camera(cam, cells, np.array([0.0, 0.0, 0.0, 0.0, 0.0, 0.0]))
    pts = np.array([[10.0, 20.0, 0.0], [-5.0, 3.0, 25.0]])
    assert np.allclose(t.project(pts), cam.project(pts))
    assert np.allclose(t.center(), cam.center())


def test_tilted_camera_gap_lifts_piece():
    """gap 만큼 조각이 뜨면 바닥 점이 카메라에 더 가까워진 것처럼 투영된다."""
    cam = overhead_cam()
    t = cx.tilted_camera(cam, [(0, 0, 0)], np.array([0.0, 0.0, 10.0, 0.0, 0.0, 0.0]))
    p = np.array([[20.0, 0.0, 0.0]])
    lifted = cam.project(p + [0, 0, 10.0])
    assert np.allclose(t.project(p), lifted)


def test_evaluate_rejects_out_of_range():
    cells = [(0, 0, 0)]
    for bad in (
        [0, 0, -1, 0, 0, 0],
        [0, 0, 13, 0, 0, 0],
        [0, 0, 0, 41, 0, 0],
        [0, 0, 0, 0, -41, 0],
    ):
        assert cx.evaluate([], cells, np.array(bad, float)) == -1.0


def flat_fit(cells, params):
    return cx.TiltFit(
        sp.PieceFit(
            "x", 0, tuple(cells), float(params[5]), (params[0], params[1], 12.5), 1, 1.0, 1.0
        ),
        np.asarray(params, float),
        1.0,
        (),
    )


def test_tilted_contacts_flat_equals_plan():
    """기울기 · gap 이 0 이면 접점 = plan_grasps 중심 ± 12.5mm (높이 그대로)."""
    from app.skills.grasp import plan_grasps

    cells = [(0, 0, 0), (1, 0, 0)]
    fit = flat_fit(cells, [100.0, 50.0, 0.0, 0.0, 0.0, 30.0])
    g = plan_grasps(fit.cells, fit.xy, fit.yaw_deg, cx.CUBE_MM, cx.CUBE_MM + 5)[0]
    pts = cx.tilted_contacts(fit, g)
    assert np.allclose(pts.mean(axis=0), g.center_mm, atol=1e-6)
    assert np.linalg.norm(pts[0] - pts[1]) == pytest.approx(cx.CUBE_MM)


def test_tilted_contacts_gap_lifts():
    from app.skills.grasp import plan_grasps

    cells = [(0, 0, 0), (1, 0, 0)]
    flat = flat_fit(cells, [0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
    up = flat_fit(cells, [0.0, 0.0, 7.0, 0.0, 0.0, 0.0])
    g = plan_grasps(flat.cells, flat.xy, flat.yaw_deg, cx.CUBE_MM, cx.CUBE_MM + 5)[0]
    assert np.allclose(cx.tilted_contacts(up, g) - cx.tilted_contacts(flat, g), [0, 0, 7.0])


def test_contact_change_ignores_order():
    a = np.array([[0.0, 0, 0], [25.0, 0, 0]])
    assert cx.contact_change(a, a[::-1]) == 0
    assert cx.contact_change(a, a + [0, 3.0, 4.0]) == pytest.approx(5.0)


def test_visible_top_corners_from_above():
    """위에서 보면 정육면체 윗면 꼭짓점 4개는 보이고 아랫면 4개는 가려진다."""
    cam = overhead_cam()
    fit = cx.TiltFit(
        sp.PieceFit("x", 0, ((0, 0, 0),), 0.0, (0.0, 0.0, 12.5), 1, 1.0, 1.0),
        np.array([0.0, 0.0, 0.0, 0.0, 0.0, 0.0]),
        1.0,
        (),
    )
    tcam = cx.tilted_camera(cam, fit.cells, fit.params)
    verts = cx.surface_vertices(fit.cells)
    seen = [tuple(v) for v in verts if cx.visible(tcam, fit, v)]
    assert sorted(v[2] for v in seen) == [1.0] * 4


def test_data_folder_from_env(monkeypatch, tmp_path):
    """SOMA_DATA 환경변수로 학습 데이터 폴더를 바꾼다 (없으면 outputs/ 기본 경로)."""
    import importlib

    monkeypatch.setenv("SOMA_DATA", str(tmp_path))
    try:
        assert importlib.reload(cx).DATA == tmp_path
    finally:
        monkeypatch.delenv("SOMA_DATA")
        importlib.reload(cx)
    assert cx.DATA.parts[-2:] == ("soma_seg_team_20261202", "soma_seg_v1_data_20261202")
