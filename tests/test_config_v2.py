"""한방 v2 설정 읽기 (app/core/config_v2.py, WBS 1.1)."""

import pytest

from app.core import config_v2 as cv


def test_repo_config_loads_and_matches_defaults():
    c = cv.load()
    d = cv.from_dict(None)
    assert c == d  # 저장소 설정 파일 값 = 코드 기본값 (주석과 코드가 어긋나지 않게)
    assert c.world == "soma"
    assert c.wake_words == ("써스데이", "Thursday")
    assert c.heartbeat_s == 3.0 and c.hand_fresh_s == 4.0


def test_missing_file_uses_defaults(tmp_path):
    assert cv.load(tmp_path / "없음.yaml") == cv.from_dict(None)


def test_partial_values_keep_other_defaults():
    c = cv.from_dict({"record": {"fps": 10}, "safety": {"eyes_period_s": 1.0}})
    assert c.record_fps == 10
    assert c.record_max_minutes == 10.0
    assert c.eyes_period_s == 1.0
    assert c.heartbeat_s == 3.0


def test_host_is_always_localhost():
    assert cv.from_dict(None).host == "127.0.0.1"
    with pytest.raises(ValueError, match="모르는 설정 키"):
        cv.from_dict({"server": {"host": "0.0.0.0"}})


@pytest.mark.parametrize(
    "data",
    [
        {"safety": {"heartbeat_s": 0}},
        {"safety": {"heartbeat_s": "3"}},
        {"safety": {"hand_fresh_s": True}},
        {"confirm_timeout_s": 0},
        {"gate": {"max_steps": 0}},
        {"server": {"port": 80}},
        {"record": {"fps": 0}},
        {"voice": {"wake_words": []}},
        {"voice": {"wake_words": ["", "Thursday"]}},
        {"gesture": {"camera": "hp60c"}},
        {"gesture": {"camera": "usb:x"}},
        {"pico": {"port": 3}},
        {"world": ""},
        {"safety": 3},
        {"오타": 1},
        ["목록"],
    ],
)
def test_bad_values_stop(data):
    with pytest.raises(ValueError):
        cv.from_dict(data)


def test_camera_source_ok():
    assert cv.from_dict({"gesture": {"camera": "usb:0"}}).gesture_camera == "usb:0"
