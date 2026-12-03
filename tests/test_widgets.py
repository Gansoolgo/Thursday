"""한방 화면 공통 도구 — 관절값 범위 맞추기."""

import pytest

pytest.importorskip("streamlit")  # widgets 는 화면 패키지를 불러온다 — 없는 환경에서는 건너뜀
pytest.importorskip("pandas")

from app.ui import widgets as w  # noqa: E402


def test_clamp_joints_keeps_values_in_range():
    # 접힌 팔은 어깨가 -100.6 처럼 범위(-100)를 조금 넘게 읽힌다 → 화면 입력칸이 멈추지 않게 자른다
    j = w.clamp_joints([0.0, -100.6, 97.4, -95.2, 170.0, 120.0])
    assert j == [0.0, -100.0, 97.0, -95.0, 163.0, 100.0]
    for v, lo, hi in zip(j, w.JMIN, w.JMAX, strict=True):
        assert lo <= v <= hi


def test_clamp_joints_keeps_one_decimal():
    # IK 로 계산한 값의 소수점이 저장할 때 잘리지 않아야 한다
    assert w.clamp_joints([-43.4, 11.8, 7.0, 73.3, -126.9, 10.0]) == [
        -43.4,
        11.8,
        7.0,
        73.3,
        -126.9,
        10.0,
    ]
    assert w.clamp_joints([1.26, 0, 0, 0, 0, 0])[0] == 1.3
