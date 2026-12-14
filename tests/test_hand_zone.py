"""손 구역 나누기 (app/core/hand_zone.py, D-20 · 12/07 회의)."""

import math

import pytest

from app.core import hand_zone as hz

Z = hz.Zones(band_x_mm=(0.0, 600.0), band_y_mm=(175.0, 200.0))
BAND = {"x_min": 0, "x_max": 600, "y_min": 175, "y_max": 200}


def test_repo_file_matches_meeting_decision():
    """저장소 config/zones.yaml 이 D-20 값과 같다 (12/11: y 110~230, 손 위치 재기 뒤 팀 합의)."""
    assert hz.load() == hz.Zones(band_x_mm=(0.0, 600.0), band_y_mm=(110.0, 230.0))


@pytest.mark.parametrize(
    ("x", "y", "zone"),
    [
        (300, 0, "human"),
        (300, 174.9, "human"),
        (300, 175, "handover_band"),  # 띠 양 끝 포함
        (300, 187, "handover_band"),
        (300, 200, "handover_band"),
        (300, 200.1, "robot"),
        (300, 400, "robot"),
        (0, 187, "handover_band"),  # 띠 가로 양 끝 포함
        (600, 187, "handover_band"),
        (300, -50, "human"),  # 매트 앞(사용자 쪽) 밖
    ],
)
def test_zone_by_y(x, y, zone):
    assert hz.zone_of(x, y, Z) == zone


@pytest.mark.parametrize(("x", "y"), [(-1, 187), (601, 187), (-50, 300), (650, 300)])
def test_outside_band_width_at_band_or_beyond_is_robot(x, y):
    assert hz.zone_of(x, y, Z) == "robot"


@pytest.mark.parametrize("x", [-100, 700])
def test_outside_band_width_on_user_side_is_human(x):
    assert hz.zone_of(x, 100, Z) == "human"


@pytest.mark.parametrize(
    ("x", "y"),
    [(math.nan, 100), (300, math.nan), (math.inf, 100), (300, -math.inf), (None, 100), ("a", 1)],
)
def test_unreadable_position_is_robot(x, y):
    assert hz.zone_of(x, y, Z) == "robot"


ARMS = {"follower_1": (52.0, 455.0), "follower_2": (530.0, 445.0)}


@pytest.mark.parametrize(
    ("x", "y", "arm"),
    [(100, 300, "follower_1"), (500, 300, "follower_2"), (291, 450, "follower_1")],
)
def test_nearest_arm_by_pan_axis(x, y, arm):
    assert hz.nearest_arm(x, y, ARMS) == arm


def test_nearest_arm_tie_is_stable_and_unknown_is_none():
    same = {"follower_2": (100.0, 0.0), "follower_1": (-100.0, 0.0)}
    assert hz.nearest_arm(0, 0, same) == "follower_1"
    assert hz.nearest_arm(math.nan, 0, ARMS) is None
    assert hz.nearest_arm(0, 0, {}) is None


def test_unread_keys_are_allowed():
    """interfaces.md 의 red_line · shared 는 아직 정하지 않았지만 있어도 된다."""
    assert hz.from_dict({"handover_band": BAND, "red_line": None, "shared": []}) == Z


@pytest.mark.parametrize(
    ("data", "msg"),
    [
        (None, "묶음"),
        ([175, 200], "묶음"),
        ({}, "없는 값"),
        ({"shared": []}, "없는 값"),
        ({"handover_band": [0, 600, 175, 200]}, "없는 값"),
        ({"handover_band": BAND, "band": 1}, "모르는"),
        ({"handover_band": {**BAND, "z": 1}}, "네 값"),
        ({"handover_band": {"x_min": 0, "x_max": 600, "y_min": 175}}, "네 값"),
        ({"handover_band": {**BAND, "y_min": 200, "y_max": 175}}, "작은 값"),
        ({"handover_band": {**BAND, "x_min": 600, "x_max": 600}}, "작은 값"),
        ({"handover_band": {**BAND, "y_max": "200"}}, "숫자"),
        ({"handover_band": {**BAND, "y_max": True}}, "숫자"),
        ({"handover_band": {**BAND, "y_max": math.inf}}, "숫자"),
    ],
)
def test_bad_config_stops(data, msg):
    with pytest.raises(ValueError, match=msg):
        hz.from_dict(data)


def test_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        hz.load(tmp_path / "없음.yaml")


# ---------------- 건넴 띠 쪽 팔 · 멈춘 손 (D-20 · interfaces 1장 still) ----------------
@pytest.mark.parametrize(
    ("x", "arm"),
    [(0.0, "follower_1"), (300.0, "follower_1"), (300.1, "follower_2"), (600.0, "follower_2")],
)
def test_band_side_splits_at_300(x, arm):
    assert hz.side_arm(x, 300.0, "follower_1", "follower_2") == arm


@pytest.mark.parametrize("x", [math.nan, math.inf, None, "왼쪽"])
def test_band_side_of_an_unreadable_x_is_unknown(x):
    assert hz.side_arm(x, 300.0, "follower_1", "follower_2") is None


def test_still_needs_half_a_second_within_20mm():
    st = hz.StillTracker(window_s=0.5, tol_mm=20.0)
    flags = [st.update(t / 10, [(100.0 + t, 187.0)])[0] for t in range(7)]  # 0.1초에 1mm
    assert flags == [False] * 5 + [True, True]


def test_moving_hand_is_not_still():
    st = hz.StillTracker()
    flags = [st.update(t / 10, [(100.0 + 10 * t, 187.0)])[0] for t in range(8)]  # 0.5초에 50mm
    assert not any(flags)


def test_still_is_per_hand_and_a_new_hand_starts_moving():
    st = hz.StillTracker()
    for t in range(6):
        st.update(t / 10, [(100.0, 187.0)])
    assert st.update(0.6, [(100.0, 187.0), (400.0, 190.0)]) == [True, False]


@pytest.mark.parametrize("gap", [2.5, -1.0])
def test_a_gap_or_a_clock_going_back_starts_over(gap):
    st = hz.StillTracker(gap_s=2.0)
    for t in range(6):
        st.update(t / 10, [(100.0, 187.0)])
    assert st.update(0.5 + gap, [(100.0, 187.0)]) == [False]


def test_unreadable_hand_is_not_still():
    st = hz.StillTracker()
    for t in range(6):
        st.update(t / 10, [(100.0, 187.0)])
    assert st.update(0.6, [None, (math.nan, 1.0), (100.0, 187.0)]) == [False, False, True]
