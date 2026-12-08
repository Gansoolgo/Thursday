"""칸 배치 계산 도구 (spikes/slot_layout_check.py). 계산만 — 장치를 열지 않는다."""

from app.skills import grasp
from app.skills import pick_place as pk
from spikes import slot_layout_check as lay


def test_cases_cover_every_slot_piece_and_yaw():
    got = lay.cases()
    pieces = len(grasp.SHAPES) * len(lay.YAWS)
    assert len(got) == 3 * pieces + 4 * pieces * 2  # 팔 1 칸 3 · 팔 2 칸 4 × 두 가정
    assert len(set(got)) == len(got)


def test_layout_needs_a_different_piece_in_every_slot():
    pieces = list(grasp.SHAPES)

    def row(slot, piece, pick):
        arm = "follower_1" if slot in ("S1", "S2", "S3") else "follower_2"
        return {
            "scenario": "now",
            "arm": arm,
            "slot": slot,
            "piece": piece,
            "yaw": 0.0,
            "pick": pick,
        }

    slots = [f"S{i}" for i in range(1, 8)]
    one = [row(s, p, i == j) for i, s in enumerate(slots) for j, p in enumerate(pieces)]
    found = lay.layouts(one, "now", ("pick",))
    assert [{s: v[0] for s, v in d.items()} for d in found] == [
        dict(zip(slots, pieces, strict=True))
    ]
    none = [{**r, "pick": r["pick"] and r["slot"] != "S4"} for r in one]
    assert lay.layouts(none, "now", ("pick",)) == []


def test_view_of_1207_ref_spot_works_and_outside_area_does_not():
    area = pk.DEFAULT_SETUPS["follower_1"].area
    center = (131.25, 283.75)  # 12/07 L 을 놓은 자리의 칸 무게중심
    assert lay.view_why("follower_1", "soma_l", center, 0.0, area, 90.0) == ""
    assert "범위 밖" in lay.view_why("follower_1", "soma_l", (400.0, 300.0), 0.0, area, 90.0)
