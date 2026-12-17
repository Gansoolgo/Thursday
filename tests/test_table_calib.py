"""카메라 보정 틀어짐 검사 + 보정값 재계산 (Issue #129, 방식 A).

카메라 없이: 정해 둔 호모그래피로 '가짜로 찍힌' 마커 모서리 픽셀을 만들어 확인한다.
"""

import numpy as np
import yaml

from app.vision import table_calib as tc

MARKERS = {
    "dictionary": "DICT_4X4_50",
    "size_mm": 50.0,
    "centers_mm": {0: [0.0, 0.0], 1: [530.0, 0.0], 2: [530.0, 380.0], 3: [0.0, 380.0]},
}
# 작업대 mm → 픽셀 (카메라가 비스듬히 보는 모양). 보정 H 는 이것의 역 (픽셀 → mm)
TRUE_INV = np.array([[0.9, 0.05, 60.0], [-0.02, 0.85, 40.0], [0.00002, 0.0001, 1.0]])


def _seen(ids=(0, 1, 2, 3), shift_px=(0.0, 0.0), inv=TRUE_INV):
    """마커 번호 → 화면 모서리 픽셀 (4, 2). shift_px 만큼 카메라가 밀린 화면."""
    out = {}
    for i in ids:
        mm = tc.ideal_corners(MARKERS["centers_mm"][i], MARKERS["size_mm"])
        out[i] = tc.apply_h(inv, mm) + np.asarray(shift_px)
    return out


def _cfg(h):
    return {"markers": MARKERS, "cameras": {"front": {"index": 0, "H": np.asarray(h).tolist()}}}


def test_recalibrate_needs_all_four_corner_markers():
    res = tc.recalibrate(_seen(), MARKERS)
    assert res["ok"] and res["markers_used"] == [0, 1, 2, 3]
    assert res["fit_err_max_mm"] < 0.5
    h = np.asarray(res["H"])
    # 다시 계산한 보정으로 마커 2번 중심이 제자리 (mm)
    c = tc.apply_h(h, [tc.marker_center(_seen()[2])])[0]
    assert np.allclose(c, [530.0, 380.0], atol=0.5)
    three = tc.recalibrate(_seen(ids=(0, 1, 2)), MARKERS)
    assert not three["ok"] and "4개" in three["reason"] and three["missing"] == [3]


def test_check_ok_when_camera_did_not_move():
    h = tc.recalibrate(_seen(), MARKERS)["H"]
    r = tc.check(_seen(), _cfg(h), "top")
    assert r["status"] == "ok" and r["max_mm"] <= 1.0


def test_check_warns_when_camera_moved():
    h = tc.recalibrate(_seen(), MARKERS)["H"]
    r = tc.check(_seen(shift_px=(12.0, 0.0)), _cfg(h), "top")  # 화면이 12 px 밀림 ≈ 13 mm
    assert r["status"] == "warn" and r["max_mm"] > tc.WARN_MM


def test_check_unknown_when_markers_hidden_or_no_calibration():
    h = tc.recalibrate(_seen(), MARKERS)["H"]
    assert tc.check(_seen(ids=(2,)), _cfg(h), "top")["status"] == "unknown"
    nocal = tc.check(_seen(), {"markers": MARKERS, "cameras": {}}, "top")
    assert nocal["status"] == "none"


def test_local_value_wins_and_reset_returns_to_team(tmp_path):
    team = tmp_path / "config.yaml"
    local = tmp_path / "local.yaml"
    team.write_text(yaml.safe_dump(_cfg(np.eye(3))), encoding="utf-8")
    assert tc.load(team, local)["cameras"]["front"]["H"] == np.eye(3).tolist()
    res = tc.recalibrate(_seen(), MARKERS)
    tc.save_local("top", res, local)
    cfg = tc.load(team, local)
    assert cfg["cameras"]["front"]["H"] == res["H"] and cfg["cameras"]["front"]["source"] == "이 PC"
    assert tc.load(team, local)["cameras"].get("side") is None  # 다른 카메라는 그대로
    assert tc.reset_local("top", local) is True
    assert tc.load(team, local)["cameras"]["front"]["H"] == np.eye(3).tolist()
    assert tc.reset_local("top", local) is False  # 지울 것이 없음


def test_slot_to_camera_key():
    assert tc.CAM_KEY["top"] == "front" and tc.CAM_KEY["side"] == "side"
    assert tc.CAM_KEY.get("left") is None  # 손목 카메라는 작업대 보정 없음


def test_average_detections_keeps_markers_seen_in_any_frame():
    a, b = _seen(ids=(0, 1)), _seen(ids=(1, 2), shift_px=(2.0, 0.0))
    avg = tc.average([a, b])
    assert sorted(avg) == [0, 1, 2]
    assert np.allclose(avg[1], (a[1] + b[1]) / 2)


def test_overlay_draws_without_changing_size():
    h = tc.recalibrate(_seen(), MARKERS)["H"]
    rgb = np.zeros((480, 640, 3), np.uint8)
    out = tc.overlay(rgb, _seen(ids=(0, 1)), _cfg(h), "top")
    assert out.shape == rgb.shape and out.any()  # 무언가 그려짐
    assert not rgb.any()  # 원래 그림은 그대로


# ---- #133 박휘성 결정 반영 ----
def test_recalibrate_reports_holdout_like_spikes():
    rng = np.random.default_rng(0)
    det = {i: c + rng.normal(0, 0.3, (4, 2)) for i, c in _seen().items()}
    res = tc.recalibrate(det, MARKERS)
    assert res["ok"] and "holdout_err_mean_mm" in res and "holdout_err_max_mm" in res
    assert res["holdout_err_max_mm"] >= res["fit_err_max_mm"]  # 빼고 잰 오차가 더 큼


def test_check_says_which_file_and_date(tmp_path):
    team, local = tmp_path / "team.yaml", tmp_path / "local.yaml"
    h = tc.recalibrate(_seen(), MARKERS)["H"]
    cfg = _cfg(h)
    cfg["cameras"]["front"]["date"] = "2026-11-30 16:51"
    team.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    r = tc.check(_seen(), tc.load(team, local), "top")
    assert (
        r["source"] == "팀" and r["date"] == "2026-11-30 16:51" and r["file"].endswith("team.yaml")
    )
    tc.save_local("top", tc.recalibrate(_seen(), MARKERS), local)
    r = tc.check(_seen(), tc.load(team, local), "top")
    assert r["source"] == "이 PC" and r["file"].endswith("local.yaml") and r["date"]


def test_swap_check_warns_when_top_and_side_are_switched():
    side_inv = np.array([[0.5, -0.4, 400.0], [0.3, 0.6, 80.0], [0.0003, -0.0002, 1.0]])
    team = {
        "markers": MARKERS,
        "cameras": {
            "front": {"H": np.linalg.inv(TRUE_INV).tolist()},
            "side": {"H": np.linalg.inv(side_inv).tolist()},
        },
    }
    top_new = tc.recalibrate(_seen(), MARKERS)
    assert tc.swap_check(top_new, team, "top") is None  # 위 카메라를 위 자리에 → 괜찮음
    side_view = tc.recalibrate(_seen(inv=side_inv), MARKERS)
    msg = tc.swap_check(side_view, team, "top")  # 측면 화면을 위 자리에 저장하려 함
    assert msg and "측면" in msg


def test_save_local_keeps_camera_and_port(tmp_path):
    ports = tmp_path / "hp60c_ports.txt"
    ports.write_text("0=PCIROOT(0)#USB(3)#USB(4)#USB(1)\n1=PCIROOT(0)#USB(3)#USB(4)#USB(2)\n")
    local = tmp_path / "local.yaml"
    tc.save_local("side", tc.recalibrate(_seen(), MARKERS), local, ports_file=ports)
    cam = yaml.safe_load(local.read_text(encoding="utf-8"))["cameras"]["side"]
    assert cam["camera"] == "HP60C 1번" and cam["port"].endswith("USB(2)")
    assert "holdout_err_max_mm" in cam


def test_detect_uses_subpixel(monkeypatch):
    seen = {}
    import cv2

    real = cv2.aruco.ArucoDetector

    def spy(d, params):
        seen["method"] = params.cornerRefinementMethod
        return real(d, params)

    monkeypatch.setattr(cv2.aruco, "ArucoDetector", spy)
    tc.detect(np.zeros((48, 64, 3), np.uint8))
    assert seen["method"] == cv2.aruco.CORNER_REFINE_SUBPIX


def test_marker_detector_settings_match_the_spike():
    """앱 검출과 spikes/calibration.py 검출이 같은 설정 (12/16 창 53 · 칸 8)."""
    from spikes import calibration as cal

    for name in ("ARUCO_WIN_MAX", "ARUCO_WIN_STEP", "ARUCO_PX_PER_CELL"):
        assert getattr(tc, name) == getattr(cal, name)
    assert (tc.ARUCO_WIN_MAX, tc.ARUCO_PX_PER_CELL) == (53, 8)
