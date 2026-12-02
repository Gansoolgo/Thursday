"""spikes/soma_seg 의 OpenCV 없이 도는 부분 (영상 목록 · 나누기 · 라벨 형식 · COCO 변환)."""

from spikes.soma_seg.common import (
    NAMES,
    coco_annotation,
    file_cam,
    is_excluded,
    label_line,
    load_clips,
    parse_label_line,
    polygon_area,
    split_for,
    thin,
)


def test_clips_yaml_loads_and_uses_known_classes():
    cfg = load_clips()
    assert set(cfg["single"]) <= set(NAMES)
    assert cfg["empty_mat"]
    assert any(c["swap_top_side"] for c in cfg["mixed"])
    assert cfg["exclude"][0]["frames"] == (100, 140)


def test_file_cam_swaps_only_top_side():
    swapped = {"clip": "x", "swap_top_side": True}
    assert file_cam(swapped, "top") == "side"
    assert file_cam(swapped, "side") == "top"
    assert file_cam(swapped, "left") == "left"
    assert file_cam({"clip": "x"}, "top") == "top"


def test_split_long_clip_last_20_percent_is_val():
    assert split_for(79, 100, 0) == "train"
    assert split_for(80, 100, 0) == "val"


def test_split_short_clip_every_fifth_clip_is_val():
    assert [split_for(3, 8, ci) for ci in range(10)].count("val") == 2
    assert split_for(3, 8, 4) == "val" and split_for(3, 8, 9) == "val"


def test_thin_keeps_frames_gap_apart():
    cands = [(i, None) for i in (5, 6, 9, 10, 15, 16)]
    assert [c[0] for c in thin(cands, 5)] == [5, 10, 15]


def test_label_line_round_trip():
    pts = [(64.0, 48.0), (320.0, 48.0), (320.0, 240.0)]
    line = label_line(3, pts, 640, 480)
    cls, back = parse_label_line(line, 640, 480)
    assert cls == 3
    assert all(
        abs(a - b) < 0.01 for p, q in zip(pts, back, strict=True) for a, b in zip(p, q, strict=True)
    )


def test_parse_label_line_ignores_short_lines():
    assert parse_label_line("", 640, 480) is None
    assert parse_label_line("1 0.1 0.2", 640, 480) is None


def test_coco_annotation_bbox_area_and_category():
    square = [(10.0, 20.0), (30.0, 20.0), (30.0, 40.0), (10.0, 40.0)]
    a = coco_annotation(1, 7, 0, square)
    assert a["category_id"] == 1  # COCO 는 1부터
    assert a["bbox"] == [10.0, 20.0, 20.0, 20.0]
    assert a["area"] == polygon_area(square) == 400.0
    assert a["segmentation"] == [[10.0, 20.0, 30.0, 20.0, 30.0, 40.0, 10.0, 40.0]]


def test_is_excluded_range():
    ex = [{"clip": "c", "cam": "right", "frames": (100, 140), "why": ""}]
    assert is_excluded(ex, "c", "right", 100)
    assert is_excluded(ex, "c", "right", 140)
    assert not is_excluded(ex, "c", "right", 141)
    assert not is_excluded(ex, "c", "left", 120)
