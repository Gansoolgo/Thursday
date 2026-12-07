"""손 구역 계산 (D-20): 건넴 띠 x 0~600 · y 175~200."""

from __future__ import annotations

import pytest

from app.core import hand_zone as hz
from app.core.hand_zone import HandoverBand, classify_hand_zone

BAND = HandoverBand(0, 600, 175, 200)


@pytest.mark.parametrize(
    ("pose", "zone"),
    [
        ((300, 100, 50), "human"),  # 띠 아래
        ((300, 174.9, 50), "human"),  # 띠 바로 아래
        ((300, 175, 50), "handover_band"),  # 띠 아래 경계는 띠
        ((0, 187, 50), "handover_band"),  # 왼쪽 끝
        ((600, 200, 50), "handover_band"),  # 오른쪽 끝, 위 경계는 띠
        ((300, 200.1, 50), "robot"),  # 띠 바로 위
        ((135, 365, 0), "robot"),  # 수납칸 쪽
        ((650, 187, 50), "robot"),  # 띠 높이인데 x 가 띠 밖 → 안전한 쪽
        ((-10, 187, 50), "robot"),
    ],
)
def test_classify_hand_zone(pose, zone):
    assert classify_hand_zone(pose, BAND) == zone


def test_z_는_보지_않는다():
    assert classify_hand_zone((300, 187, 0), BAND) == classify_hand_zone((300, 187, 400), BAND)


def test_config_zones_yaml_은_회의_숫자():
    """config/zones.yaml 이 D-20 숫자를 담고 있다."""
    assert hz.load_band() == BAND


def test_거꾸로된_범위는_거절():
    with pytest.raises(ValueError):
        HandoverBand(0, 600, 200, 175)


def test_load_band_값_빠지면_KeyError(tmp_path):
    p = tmp_path / "zones.yaml"
    p.write_text("handover_band:\n  x_min: 0\n", encoding="utf-8")
    with pytest.raises(KeyError):
        hz.load_band(p)
