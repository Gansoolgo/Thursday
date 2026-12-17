"""칸 배치 계산 도구 (spikes/slot_layout_check.py). 계산만 — 장치를 열지 않는다."""

import pytest

from app.skills import grasp
from app.skills import pick_place as pk
from spikes import slot_layout_check as lay


def test_cases_cover_every_slot_piece_and_yaw():
    got = lay.cases()
    assert len(got) == 7 * len(grasp.SHAPES) * 4  # 칸 7 × 조각 7 × 90° 간격
    assert len(set(got)) == len(got) and {c[0] for c in got} == {"now"}
    both = lay.cases(r1r2=True)
    assert len(both) == len(got) + 4 * len(grasp.SHAPES) * 4  # 팔 2 칸 4 가 한 번 더
    assert {c[1] for c in both if c[0] == "r1r2"} == {"follower_2"}


def test_yaw_step():
    assert lay.yaws_for(90.0) == (0.0, 90.0, 180.0, 270.0)
    assert len(lay.yaws_for(15.0)) == 24 and lay.yaws_for(15.0)[-1] == 345.0
    with pytest.raises(ValueError):
        lay.yaws_for(0.0)


@pytest.mark.slow
@pytest.mark.parametrize("arm_id, slot_id", [("follower_1", "S1"), ("follower_2", "S4")])
def test_place_is_planned_after_pick(arm_id, slot_id):
    """집은 뒤 집게를 닫기 값 그대로 돌려주면 놓기가 늘 "쥔 조각 없음" 으로 거절됐다."""
    got = lay.check_case(("now", arm_id, slot_id, "soma_v", 0.0))
    assert got["pick"] and got["place"]


@pytest.mark.slow
def test_only_upright_picks_are_counted():
    """방향 표 (config/place_yaw.yaml) 는 세워서 집히는 방향만이다 — 여기는 5° 기울여야 집힌다.

    12/14 확인 범위를 넓혀 예전 예 (S2 soma_v 0°) 는 세워서 됨 → S2 soma_b 300°.
    """
    assert not lay.check_case(("now", "follower_1", "S2", "soma_b", 300.0))["pick"]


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
