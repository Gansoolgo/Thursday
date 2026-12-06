"""위 카메라 겹쳐 그리기 도형 (작업 2.7). 카메라 · 모델 없이 만든 좌표로만 확인한다."""

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from app.vision import overlay as ov

SIZE = (640, 480)
# 화면 전체가 매트(580 x 420 mm)가 되는 단순한 보정: 픽셀 (u, v) → 매트 (x, y) mm
H = np.array([[580 / 640, 0, 0], [0, 420 / 480, 0], [0, 0, 1.0]])


@pytest.fixture
def slots():
    return [
        ov.SlotSpec("S1", (135.0, 365.0), (50.0, 50.0), "storage"),
        ov.SlotSpec("S2", (215.0, 365.0), (50.0, 50.0), "storage"),
        ov.SlotSpec("S3", (135.0, 295.0), (50.0, 50.0), "storage"),
        ov.SlotSpec("S4", (385.0, 365.0), (50.0, 50.0), "storage"),
        ov.SlotSpec("H1", (60.0, 130.0), (50.0, 50.0), "handover"),
    ]


@pytest.fixture
def builder(slots):
    return ov.OverlayBuilder(slots, H, SIZE)


def by_kind(shapes, kind):
    return [s for s in shapes if s["kind"] == kind]


def slot_states(shapes):
    return {s["id"]: s["state"] for s in by_kind(shapes, "slot")}


def world(**kw):
    base = {
        "valid": True,
        "slots": {
            "S1": {"occupied_by": "soma_v_0"},
            "S2": {"occupied_by": None},
            "S3": {"occupied_by": None},
        },
        "objects": [],
    }
    base.update(kw)
    return base


# ---------------- World State 없음 · 있음 (완료 조건) ----------------
def test_without_world_state_every_slot_is_unknown_with_one_note(builder):
    shapes = builder.shapes()
    assert set(slot_states(shapes).values()) == {"unknown"}
    notes = by_kind(shapes, "note")
    assert len(notes) == 1 and "칸 상태 모름" in notes[0]["text"]


def test_with_world_state_slots_are_full_empty_target_unsure_unknown(builder):
    w = world(
        slots={
            "S1": {"occupied_by": "soma_v_0"},
            "S2": {"occupied_by": None},
            "S3": {"occupied_by": None},
            "S4": {"occupied_by": "soma_l_0"},
        },
        objects=[{"id": "soma_l_0", "slot_id": "S4", "confidence": 0.4}],
    )
    shapes = builder.shapes(world=w, targets=["S3"])
    st = slot_states(shapes)
    assert st == {"S1": "full", "S2": "empty", "S3": "target", "S4": "unsure", "H1": "unknown"}
    assert by_kind(shapes, "note") == []  # 칸 상태를 알면 "모름" 글은 없다


def test_world_state_dataclass_like_object_also_works(builder):
    w = SimpleNamespace(
        valid=True,
        slots={"S1": SimpleNamespace(occupied_by="x")},
        objects=[SimpleNamespace(slot_id="S1", confidence=0.95)],
    )
    assert slot_states(builder.shapes(world=w))["S1"] == "full"


def test_invalid_world_state_is_treated_as_unknown(builder):
    shapes = builder.shapes(world=world(valid=False))
    assert set(slot_states(shapes).values()) == {"unknown"}
    assert "정상이 아님" in by_kind(shapes, "note")[0]["text"]


# ---------------- 손 · 구역 ----------------
def test_hand_inside_work_zone_is_stop_and_outside_is_safe(slots):
    b = ov.OverlayBuilder(slots, H, SIZE, zone_mm=(0, 0, 290, 420))  # 왼쪽 절반만 작업 구역
    shapes = b.shapes(hands=[(100, 200), (600, 200)])
    hands = by_kind(shapes, "hand")
    assert [h["state"] for h in hands] == ["stop", "safe"]
    assert hands[0]["center"] == [round(100 / 640, 4), round(200 / 480, 4)]
    assert 0 < hands[0]["radius"] < 0.2


def test_hand_state_unknown_without_calibration(slots):
    b = ov.OverlayBuilder(slots, None, SIZE)
    shapes = b.shapes(hands=[(10, 10)])
    assert by_kind(shapes, "hand")[0]["state"] == "unknown"
    assert (
        by_kind(shapes, "zone") == [] and by_kind(shapes, "slot") == []
    )  # 좌표를 모르면 그리지 않는다
    assert "보정" in by_kind(shapes, "note")[0]["text"]


def test_malformed_hand_is_skipped_not_fatal(builder):
    shapes = builder.shapes(hands=[(10, 10), None, "x", (1,)])
    assert len(by_kind(shapes, "hand")) == 1


def test_zone_and_slot_polygons_are_normalized_and_positioned(builder):
    shapes = builder.shapes()
    zone = by_kind(shapes, "zone")[0]
    assert zone["points"] == [
        [0.0, 0.0],
        [1.0, 0.0],
        [1.0, 1.0],
        [0.0, 1.0],
    ]  # 이 보정에서는 매트 = 화면 전체
    s1 = next(s for s in shapes if s.get("id") == "S1")
    xs = [p[0] for p in s1["points"]]
    ys = [p[1] for p in s1["points"]]
    # S1 중심 (135, 365) mm, 50 mm 칸 → 너비 비율 50/580
    assert min(xs) == pytest.approx((135 - 25) / 580, abs=1e-3)
    assert max(xs) == pytest.approx((135 + 25) / 580, abs=1e-3)
    assert min(ys) == pytest.approx((365 - 25) / 420, abs=1e-3)
    assert max(ys) == pytest.approx((365 + 25) / 420, abs=1e-3)
    assert all(0 <= v <= 1 for p in s1["points"] for v in p)


def test_shapes_are_json_serializable(builder):
    shapes = builder.shapes(hands=[(5, 5)], world=world(), targets=["S3"])
    assert json.loads(json.dumps(shapes)) == shapes


def test_singular_calibration_does_not_crash(slots):
    b = ov.OverlayBuilder(slots, np.zeros((3, 3)), SIZE)
    assert not b.calibrated
    assert b.shapes(hands=[(1, 1)])  # 안내 글과 손은 그대로 나온다


# ---------------- 설정 파일 ----------------
def test_load_slot_specs_reads_soma_config():
    specs = ov.load_slot_specs()
    ids = [s.id for s in specs]
    assert ids == ["S1", "S2", "S3", "S4", "S5", "S6", "S7", "H1", "H2"]
    assert {s.kind for s in specs if s.id.startswith("H")} == {"handover"}
    assert all(s.size_mm == (50.0, 50.0) for s in specs)


def test_load_pixel_to_table_reads_calibration_or_none(tmp_path: Path):
    got = ov.load_pixel_to_table()
    assert got is not None and got[0].shape == (3, 3) and got[1] == (640, 480)
    assert ov.load_pixel_to_table(tmp_path / "없음.yaml") is None
    bad = tmp_path / "bad.yaml"
    bad.write_text("cameras: {}\n", encoding="utf-8")
    assert ov.load_pixel_to_table(bad) is None
    assert ov.load_pixel_to_table(camera="없는카메라") is None


def test_default_builder_with_real_config_gives_zone_and_nine_slots():
    shapes = ov.default_builder().shapes()
    assert len(by_kind(shapes, "zone")) == 1 and len(by_kind(shapes, "slot")) == 9
    json.dumps(shapes)


def test_overlay_module_has_no_camera_or_ui_imports():
    src = Path(ov.__file__).read_text(encoding="utf-8")
    for banned in ("import cv2", "mediapipe", "streamlit", "import torch"):
        assert banned not in src


def test_r5_hand_is_unknown_when_the_calibration_cannot_be_inverted(slots):
    """[R5-F11b] 보정이 있어도 뒤집을 수 없어 구역을 못 그리면 손도 safe · stop 이 아닌 unknown."""
    b = ov.OverlayBuilder(slots, np.diag([1.0, 0.0, 1.0]), SIZE)
    assert not b.calibrated
    hands = [s for s in b.shapes(hands=[(600, 200)]) if s["kind"] == "hand"]
    assert hands and hands[0]["state"] == "unknown"
