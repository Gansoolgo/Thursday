"""촬영 세션 입고 검사 (spikes/soma_grasp_intake.py): 임시 폴더의 빈 파일로 참조 관계만 확인."""

import json
from pathlib import Path

import pytest

from spikes.soma_grasp_intake import inspect_session

TEMPLATE = Path(__file__).resolve().parents[1] / "spikes/soma_grasp_capture.template.json"


def write_session(tmp_path, mask=True, before="f1"):
    for name in ("cam.yaml", "cam_table.yaml", "f1.png"):
        (tmp_path / name).write_bytes(b"")
    if mask:
        (tmp_path / "f1_b.png").write_bytes(b"")
    data = {
        "schema_version": 1,
        "record_status": "draft",
        "session_id": "s1",
        "setup": {
            "cameras": [
                {
                    "camera_id": "top",
                    "intrinsics_ref": "cam.yaml",
                    "camera_to_table_ref": "cam_table.yaml",
                }
            ]
        },
        "frames": [
            {
                "frame_id": "f1",
                "camera_id": "top",
                "rgb_ref": "f1.png",
                "depth_ref": None,
                "annotations": [{"piece_id": "soma_b_0", "mask_ref": "f1_b.png"}],
            }
        ],
        "attempts": [
            {
                "attempt_id": "a1",
                "piece_id": "soma_b_0",
                "arm_side": "left",
                "before_frame_ids": [before],
                "after_frame_ids": [],
            }
        ],
    }
    path = tmp_path / "session.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_valid_session_has_no_issues(tmp_path):
    assert inspect_session(write_session(tmp_path)) == ([], 1)


def test_missing_mask_is_reported(tmp_path):
    issues, pairs = inspect_session(write_session(tmp_path, mask=False))
    assert pairs == 0
    assert any("mask_ref" in i for i in issues)
    assert any("a1" in i and "RGB·마스크" in i for i in issues)


def test_broken_attempt_frame_link(tmp_path):
    issues, _ = inspect_session(write_session(tmp_path, before="f9"))
    assert any("알 수 없는 프레임 f9" in i for i in issues)


def test_template_is_flagged_not_crashed():
    issues, pairs = inspect_session(TEMPLATE)
    assert pairs == 0 and issues


def test_wrong_schema_version(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"schema_version": 2}), encoding="utf-8")
    with pytest.raises(ValueError):
        inspect_session(p)
