"""spikes/check_world_state.py — 카메라 없이 가짜 분할로 표 · 오차 · 초안을 확인한다."""

import datetime as dt
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

from app.vision import world_state as vw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).parent))  # tests 는 패키지가 아니라 옆 파일을 이렇게 가져온다
from test_vision_world_state import RGB, SIZE, SLOTS, H, piece_mask  # noqa: E402

spec = importlib.util.spec_from_file_location(
    "check_world_state", ROOT / "spikes" / "check_world_state.py"
)
cws = importlib.util.module_from_spec(spec)
sys.modules["check_world_state"] = cws
spec.loader.exec_module(cws)


def seg_for(*dets):
    return lambda rgb: list(dets)


def run(*dets, frames=1):
    z = piece_mask("soma_z", 20.0, (135.0, 365.0))
    t = piece_mask("soma_t", -35.0, (215.0, 365.0))
    dets = dets or (("soma_z_0", 0.95, z), ("soma_t_0", 0.9, t))
    return cws.run_check(
        [(RGB, None)] * frames, slots=SLOTS, segment=seg_for(*dets), H=H, image_size=SIZE
    )


def test_tables_and_slot_map():
    rep = run()
    w = rep.result.world
    text = cws.format_objects(w)
    assert "soma_z_0" in text and "soma_t_0" in text and "S1" in text and "S2" in text
    assert "yaw_deg" in text and "conf" in text
    smap = cws.format_slot_map(w)
    assert "S1=soma_z_0" in smap and "S2=soma_t_0" in smap and "S4=비어 있음" in smap
    assert "valid = True" in cws.format_validity(rep)


def test_invalid_reason_is_printed():
    z = piece_mask("soma_z", 0.0, (135.0, 365.0))
    rep = run(("soma_z_0", 0.4, z))  # 점수 미달 + 칸 안 → valid=False
    assert rep.result.world["valid"] is False
    out = cws.format_validity(rep)
    assert "valid = False" in out and "S1" in out


def test_multi_frame_runs_slot_filter():
    rep = run(frames=3)
    assert rep.n_frames == 3 and len(rep.frame_lines) == 3 and len(rep.seconds) == 3
    assert rep.valid_frames == 3


def test_compare_truth_errors():
    w = run().result.world
    got = {o["id"]: o for o in w["objects"]}
    gx, gy = got["soma_z_0"]["pose_mm"][:2]
    truth = {
        "soma_z_0": {
            "x": gx + 3.0,
            "y": gy + 4.0,
            "slot": "S1",
            "yaw_deg": got["soma_z_0"]["yaw_deg"] + 10,
        },
        "soma_t_0": {
            "x": got["soma_t_0"]["pose_mm"][0],
            "y": got["soma_t_0"]["pose_mm"][1],
            "slot": "S4",
        },
        "soma_p_0": {"x": 1, "y": 2},  # 못 찾는 조각
    }
    rows, s = cws.compare_truth(w, truth)
    by = {r["id"]: r for r in rows}
    assert by["soma_z_0"]["pos_err"] == pytest.approx(5.0)
    assert by["soma_z_0"]["yaw_err"] == pytest.approx(10.0)
    assert by["soma_z_0"]["slot_ok"] is True
    assert by["soma_t_0"]["pos_err"] == pytest.approx(0.0, abs=1e-9)
    assert by["soma_t_0"]["slot_ok"] is False  # 정답 S4, 결과 S2
    assert by["soma_p_0"]["found"] is False
    assert s["found"] == 2 and s["missing"] == ["soma_p_0"]
    assert s["pos_max"] == pytest.approx(5.0) and s["pos_median"] == pytest.approx(2.5)
    assert (s["slot_ok"], s["slot_total"]) == (1, 2)
    assert "정답에 있는데 못 찾은" in cws.format_truth(rows, s)


def test_angle_diff_wraps_and_period():
    assert cws.angle_diff(359.0, 1.0) == pytest.approx(2.0)
    assert cws.angle_diff(0.0, 180.0, 180.0) == pytest.approx(0.0)
    assert cws.angle_diff(10.0, 100.0, 90.0) == pytest.approx(0.0)


def test_example_truth_loads():
    t = cws.load_truth(ROOT / "samples" / "world_truth_example.yaml")
    assert set(t) == {"soma_t_0", "soma_l_0", "soma_z_0"} and t["soma_z_0"]["slot"] is None


def test_draft_has_only_real_numbers(tmp_path):
    rep = run()
    rep.command, rep.source = (
        "python spikes/check_world_state.py --image a.png",
        "저장된 사진 a.png",
    )
    draft = cws.draft_body(rep, dt.date(2026, 12, 7), fresh=True)
    assert (
        "결론: (확인 필요)" in draft and "python spikes/check_world_state.py --image a.png" in draft
    )
    assert "soma_z_0" in draft and "valid=True" in draft
    assert "정답과 비교: 안 함" in draft
    assert "중간값" not in draft  # 정답 없이 오차를 지어내지 않는다
    assert "기준 |" in draft and "(확인 필요) |" in draft
    # 정답이 있으면 계산한 값 그대로
    w = rep.result.world
    o = w["objects"][0]
    rep.truth_rows, rep.truth_summary = cws.compare_truth(
        w, {o["id"]: {"x": o["pose_mm"][0] + 6.0, "y": o["pose_mm"][1]}}
    )
    with_truth = cws.draft_body(rep, dt.date(2026, 12, 7), fresh=True)
    assert "위치 오차 중간값 6.0 mm · 최대 6.0 mm" in with_truth
    assert "각도 오차 중간값 (확인 필요)" in with_truth


def test_write_draft_creates_then_appends(tmp_path):
    rep = run()
    p = cws.write_draft(rep, dt.date(2026, 12, 7), tmp_path)
    assert p.name == "2026-12-07_14_world-state-camera.md"
    first = p.read_text(encoding="utf-8")
    assert first.startswith("# 실험 기록")
    cws.write_draft(rep, dt.date(2026, 12, 8), tmp_path)
    second = p.read_text(encoding="utf-8")
    assert second.startswith(first.rstrip("\n"))  # 기존 내용 그대로
    assert "## 2026-12-08 추가 실행" in second


def test_missing_model_stops_without_exception(monkeypatch):
    def boom():
        raise FileNotFoundError("소마 분할 모델 없음: x")

    monkeypatch.setattr(vw, "default_segmenter", boom)
    rep = cws.run_check([(RGB, None)], slots=SLOTS, H=H, image_size=SIZE)
    assert rep.result is None and "모델" in rep.stop_reason
    assert "못 돌린 이유" in cws.draft_body(rep, dt.date(2026, 12, 7), fresh=True)


def test_missing_calibration_stops():
    rep = cws.run_check([(RGB, None)], slots=SLOTS, segment=seg_for(), H=None)
    assert rep.result is None and "보정" in rep.stop_reason


def test_camera_unavailable_is_reason_not_crash():
    class Dead:
        status, error = "연결 실패", "없음"

        def open(self):
            return self.status

    frames, why = cws.grab_frames("hp60c:0", 1, make_camera=lambda s: Dead())
    assert frames == [] and "열기 실패" in why

    def bad(_):
        raise ValueError("모르는 카메라")

    assert "열기 실패" in cws.grab_frames("x", 1, make_camera=bad)[1]


def test_camera_frames_with_mock():
    from app.hw.mock_camera import MockCamera

    frames, why = cws.grab_frames("usb:0", 2, interval_s=0, make_camera=lambda s: MockCamera())
    assert why is None and len(frames) == 2 and frames[0][0].shape == (480, 640, 3)


def test_overlay_saved(tmp_path):
    pytest.importorskip("cv2")
    rep = run()
    path = cws.save_overlay(RGB, rep, SLOTS, tmp_path)
    assert path is not None and path.exists() and path.suffix == ".png"


def test_main_image_without_model_exits_with_reason(tmp_path, monkeypatch, capsys):
    from PIL import Image

    png = tmp_path / "a.png"
    Image.fromarray(np.zeros((480, 640, 3), np.uint8)).save(png)
    monkeypatch.setattr(vw, "load_top_h", lambda: (H, SIZE, "테스트 보정"))
    monkeypatch.setattr(
        vw, "default_segmenter", lambda: (_ for _ in ()).throw(FileNotFoundError("모델 없음"))
    )
    assert cws.main(["--image", str(png)]) == cws.EXIT_NO_RUN
    assert "못 돌림" in capsys.readouterr().out


def test_main_camera_without_source_exits_with_reason(monkeypatch, capsys):
    monkeypatch.setattr(cws, "top_camera_source", lambda: None)
    assert cws.main(["--camera"]) == cws.EXIT_NO_RUN
    assert "--source" in capsys.readouterr().out
