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


# ---------------- 손바닥 모델 손 · 건넴 영역 (12/10) ----------------
def test_dict_hands_from_palm_merge_are_drawn_not_an_error(builder):
    """손바닥 모델을 이은 뒤 손은 dict (palm.merge). 예전엔 hand[0] 에서 KeyError 로
    화면 도형이 통째로 "겹쳐 그리기 오류" 가 됐다 (12/10 실물)."""
    shapes = builder.shapes(hands=[{"u": 320.0, "v": 240.0, "palm": None, "palm_down": False}])
    hands = by_kind(shapes, "hand")
    assert len(hands) == 1 and hands[0]["center"] == [0.5, 0.5]
    assert by_kind(shapes, "slot")  # 칸도 그대로 그린다


def test_palm_up_hand_gets_a_palm_point_and_label(builder):
    shapes = builder.shapes(
        hands=[{"u": 320.0, "v": 240.0, "palm": (330.0, 250.0), "palm_down": False}]
    )
    (hand,) = by_kind(shapes, "hand")
    assert hand["palm"] == "up" and hand["label"] == "손바닥 위"
    (palm,) = by_kind(shapes, "palm")
    assert palm["center"] == [round(330 / 640, 4), round(250 / 480, 4)]


def test_palm_down_and_hidden_hands_are_labelled_without_a_point(builder):
    shapes = builder.shapes(
        hands=[
            {"u": 100.0, "v": 100.0, "palm": None, "palm_down": True},
            {"u": 500.0, "v": 300.0, "palm": None, "palm_down": False},
        ]
    )
    assert [h["label"] for h in by_kind(shapes, "hand")] == ["손등", "손바닥 모름"]
    assert by_kind(shapes, "palm") == []


def test_tuple_hands_stay_as_before_without_palm_label(builder):
    (hand,) = by_kind(builder.shapes(hands=[(320.0, 240.0)]), "hand")
    assert "palm" not in hand and "label" not in hand


def test_handover_areas_follow_the_band_config(tmp_path, slots):
    zones = tmp_path / "zones.yaml"
    zones.write_text(
        "handover_band: {x_min: 0, x_max: 600, y_min: 160, y_max: 230}\n", encoding="utf-8"
    )
    band = tmp_path / "band.yaml"
    band.write_text(
        "split_x_mm: 300\narms: {left: follower_1, right: follower_2}\npath_y_mm: [150, 270]\n",
        encoding="utf-8",
    )
    areas = ov.load_handover_areas(band, zones)
    assert [(s, label) for s, label, _ in areas] == [
        ("band", "건넴 띠 (손 멈추는 곳)"),
        ("area", "팔 1 손바닥 놓는 곳"),
        ("area", "팔 2 손바닥 놓는 곳"),
    ]
    assert areas[2][2] == [(300.0, 150.0), (600.0, 150.0), (600.0, 270.0), (300.0, 270.0)]
    shapes = ov.OverlayBuilder(slots, H, SIZE, handover=areas).shapes()
    drawn = by_kind(shapes, "handover")
    assert [s["state"] for s in drawn] == ["band", "area", "area"]
    # 팔 2 네모: 매트 (300, 150) → 픽셀 (300·640/580, 150·480/420) 의 화면 비율
    assert drawn[2]["points"][0] == [round(300 / 580, 4), round(150 / 420, 4)]


def test_handover_areas_missing_config_draws_nothing(tmp_path, slots):
    assert ov.load_handover_areas(tmp_path / "no.yaml", tmp_path / "no2.yaml") == []
    shapes = ov.OverlayBuilder(slots, H, SIZE, handover=[]).shapes()
    assert by_kind(shapes, "handover") == []


def test_default_builder_reads_the_repo_handover_areas():
    areas = ov.load_handover_areas()
    assert [s for s, _, _ in areas] == ["band", "area", "area"]


# ---------------- 손 하나에 표시 하나: 손바닥 모델 윤곽 (12/11, #38 · #230) ----------------
def _box(x0, y0, x1, y1, shape=(480, 640)) -> np.ndarray:
    m = np.zeros(shape, bool)
    m[y0:y1, x0:x1] = True
    return m


def _palms():
    from app.vision import palm

    return palm.hands_from(
        [
            ("left_palm", 0.9, _box(100, 100, 200, 240)),  # MediaPipe 도 찾은 손
            ("palm_area", 0.8, _box(120, 180, 180, 240)),
            ("hand_other", 0.9, _box(500, 50, 600, 150)),  # 손바닥 모델만 찾은 손
        ]
    )


def _mp(u, v, **kw):
    return {"u": u, "v": v, "palm": None, "palm_down": False, "palm_unknown": False, **kw}


def test_same_hand_is_one_outline_not_a_circle(builder):
    shapes = builder.shapes(hands=[_mp(150.0, 160.0, palm=(150.0, 210.0))], palms=_palms())
    (hand,) = by_kind(shapes, "hand")
    assert hand["shape"] == "outline" and hand["hand"] == "left_palm"
    assert hand["label"] == "왼손 손바닥" and hand["state"] in ("stop", "safe")
    assert len(hand["points"]) >= 3
    (p,) = by_kind(shapes, "palm")
    assert p["shape"] == "polygon" and p["center"] == [round(149.5 / 640, 4), round(209.5 / 480, 4)]
    json.dumps(shapes)


def test_hand_only_the_palm_model_found_is_a_faint_extra_outline(builder):
    shapes = builder.shapes(hands=[_mp(150.0, 160.0)], palms=_palms())
    (extra,) = by_kind(shapes, "hand_extra")
    assert extra["hand"] == "hand_other" and extra["state"] == "ignored"
    assert len(by_kind(shapes, "hand")) == 1  # 판단에 쓰는 손 수는 MediaPipe 그대로


def test_hand_the_palm_model_missed_stays_a_circle(builder):
    shapes = builder.shapes(hands=[_mp(320.0, 400.0)], palms=_palms())
    (hand,) = by_kind(shapes, "hand")
    assert hand["shape"] == "circle" and hand["label"] == "손바닥 모름"
    assert len(by_kind(shapes, "hand_extra")) == 2


def test_unknown_palm_result_and_tuple_hands_are_not_paired(builder):
    unknown = builder.shapes(hands=[_mp(150.0, 160.0, palm_unknown=True)], palms=_palms())
    assert by_kind(unknown, "hand")[0]["shape"] == "circle"
    tup = builder.shapes(hands=[(150.0, 160.0)], palms=_palms())
    assert by_kind(tup, "hand")[0]["shape"] == "circle"


def test_without_palms_hands_are_drawn_as_before(builder):
    before = builder.shapes(hands=[_mp(150.0, 160.0, palm=(150.0, 210.0))])
    assert by_kind(before, "hand")[0]["shape"] == "circle"
    assert by_kind(before, "palm")[0]["shape"] == "circle"
    assert by_kind(before, "hand_extra") == []


def test_side_shapes_have_outlines_and_palm_without_zone_state():
    shapes = ov.side_shapes(_palms(), (640, 480))
    hands = by_kind(shapes, "hand")
    assert [h["hand"] for h in hands] == ["left_palm", "hand_other"]
    assert {h["state"] for h in hands} == {"none"} and all("label" not in h for h in hands)
    assert len(by_kind(shapes, "palm")) == 1
    assert ov.side_shapes(None, (640, 480)) == []
    json.dumps(shapes)


def test_repo_handover_areas_are_shifted_back_by_the_palm_offset_and_split():
    """팔 손바닥 놓는 곳 = 팔이 닿는 놓을 곳을 손바닥 보정만큼 되돌린 모양, 팔마다 split 쪽 반."""
    areas = {label: pts for st, label, pts in ov.load_handover_areas() if st == "area"}
    a1, a2 = areas["팔 1 손바닥 놓는 곳"], areas["팔 2 손바닥 놓는 곳"]
    assert max(x for x, _ in a1) <= 300 and min(x for x, _ in a2) >= 300
    assert min(y for _, y in a1) < 130  # 보정(+63)만큼 사용자 쪽으로 되돌려 그림


def test_hand_colour_follows_the_brain_zones_when_given(slots):
    """손 색은 두뇌의 손 구역과 같게: 로봇 구역만 stop, 사람 구역 · 건넴 띠는 safe (12/11 화면)."""
    from app.core import hand_zone as hz

    zones = hz.Zones(band_x_mm=(0.0, 600.0), band_y_mm=(110.0, 230.0))
    b = ov.OverlayBuilder(slots, H, SIZE, hand_zones=zones)
    # 픽셀 v → 매트 y = v · 420/480: v 80 → 70mm (사람) · v 200 → 175mm (띠) · v 400 → 350mm (로봇)
    states = [
        by_kind(b.shapes(hands=[(320.0, v)]), "hand")[0]["state"] for v in (80.0, 200.0, 400.0)
    ]
    assert states == ["safe", "safe", "stop"]


def test_default_builder_uses_the_repo_zones_for_hand_colour():
    assert ov.default_builder().hand_zones is not None
