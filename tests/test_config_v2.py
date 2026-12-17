"""한방 v2 설정 읽기 (app/core/config_v2.py, WBS 1.1)."""

import dataclasses

import pytest

from app.core import config_v2 as cv


def test_confirm_commands_must_be_true_or_false():
    with pytest.raises(ValueError):
        cv.from_dict({"confirm_commands": "no"})


def test_repo_config_loads_and_matches_defaults():
    c = cv.load()
    d = cv.from_dict(None)
    # 저장소 설정 파일 값 = 코드 기본값 (주석과 코드가 어긋나지 않게).
    # 대기 자세 · 접힌 자세 · 손목 돌림만 다르다: 기본값은 끔(null), 저장소 파일에는 실측 값이 있다
    # (대기 12/08, 접힌 자세 관절 5개 · 손목 돌림 12/09).
    assert c.standby and not d.standby
    assert c.fold and not d.fold
    assert all(len(v) == 5 for _, v in c.fold)  # 앱은 관절 5개 접힌 자세로만 접는다 (12/09)
    assert c.wrist_roll and not d.wrist_roll
    # 사람이 시킨 일 바로 실행 (D-18): 기본값은 예전대로 묻기, 저장소 파일은 바로 (12/08)
    assert d.confirm_commands and not c.confirm_commands
    # 준비 상태 (12/09 · 12/11 결정): 기본값은 끔, 저장소 파일은 켤 때 자동 연결 · 바로 접기 ·
    # 끝나면 바로 접기 (0초) · 어디서든 돌아오기 · 보정이 크게 틀어지면 막기
    assert c.connect_at_start and not d.connect_at_start
    assert c.rest_fold_s == 0 and d.rest_fold_s is None
    assert c.start_fold and not d.start_fold
    assert c.fold_anywhere and not d.fold_anywhere
    assert c.calib_block_mm == 10 and d.calib_block_mm is None
    assert c.auto_tidy_s == 5 and d.auto_tidy_s is None  # 칸 밖 조각 자동 정리 (12/11 결정)
    assert (
        dataclasses.replace(
            c,
            standby=(),
            fold=(),
            wrist_roll=(),
            confirm_commands=True,
            connect_at_start=False,
            rest_fold_s=None,
            start_fold=False,
            fold_anywhere=False,
            calib_block_mm=None,
            auto_tidy_s=None,
        )
        == d
    )
    assert c.world == "soma"
    # "서스데이" = Whisper 가 적는 외래어 표기 (작업 3.4 측정: 호출어를 거의 늘 이렇게 적음)
    assert c.wake_words == ("써스데이", "서스데이", "Thursday")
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


# ---------------- 코덱스 리뷰 R4 (B1): 잘못된 값은 조용히 고치지 않고 멈춘다 ----------------
@pytest.mark.parametrize(
    "bad",
    [
        {"safety": {"eyes_period_s": 5, "hand_fresh_s": 0.5}},  # 주기가 신선한 시간의 절반 초과
        {"safety": {"eyes_period_s": 2.5, "hand_fresh_s": 4.0}},
        {"gesture": {"camera": False}},
        {"gesture": {"camera": None}},
        {"gesture": {"camera": ""}},
        {"gesture": {"camera": "usb:²"}},
        {"voice": {"wake_words": [None, False]}},
        {"voice": {"wake_words": [1, "Thursday"]}},
        {"gate": {"max_steps": 1.5}},
        {"server": {"port": 8502.9}},
        {"record": {"fps": 10.5}},
        {"world": "color_blocks"},
        {"pico": {"port": ""}},
        {"pico": {"port": "   "}},
    ],
)
def test_r4_values_are_rejected(bad):
    with pytest.raises(ValueError):
        cv.from_dict(bad)


def test_r4_whole_numbers_written_as_floats_and_padded_port_are_fine():
    c = cv.from_dict({"gate": {"max_steps": 12.0}, "pico": {"port": " COM3 "}})
    assert c.max_steps == 12 and c.pico_port == "COM3"


def test_r4_duplicate_yaml_key_is_an_error(tmp_path):
    """같은 키가 두 번 있으면 앞 값(검증 대상)이 조용히 사라지므로 멈춘다."""
    p = tmp_path / "c.yaml"
    p.write_text("safety:\n  heartbeat_s: 0\n  heartbeat_s: 3\n", encoding="utf-8")
    with pytest.raises(ValueError, match="두 번"):
        cv.load(p)


def test_camera_assist_is_off_by_default():
    """저장소 설정과 기본값 모두 꺼짐 = 지금 방식 그대로."""
    for c in (cv.from_dict(None), cv.load()):
        assert c.wrist_align_arms == () and c.side_assist is False


def test_camera_assist_turns_on_per_arm():
    c = cv.from_dict({"camera_assist": {"wrist_align": {"follower_2": True}, "side": True}})
    assert c.wrist_align_arms == ("follower_2",) and c.side_assist is True


def test_wrist_align_turns_on_only_the_listed_pieces():
    on = {"follower_1": ["soma_l", "soma_v", "soma_l"], "follower_2": []}
    c = cv.from_dict({"camera_assist": {"wrist_align": on}})
    assert c.wrist_align_arms == ("follower_1:soma_l", "follower_1:soma_v")


@pytest.mark.parametrize(
    "bad",
    [
        {"side": "false"},
        {"side": 1},
        {"side": None},
        {"wrist_align": {"follower_1": "yes"}},
        {"wrist_align": {"follower_3": True}},
        {"wrist_align": {"follower_1": ["soma_x"]}},
        {"wrist_align": {"follower_1": "soma_l"}},
        {"wrist_align": {"follower_1": [["soma_l"]]}},
        {"wrist_align": True},
    ],
)
def test_camera_assist_bad_values_stop(bad):
    with pytest.raises(ValueError):
        cv.from_dict({"camera_assist": bad})


# ---- 작업 3.4: 대화처럼 듣기 설정 ----
def test_voice_conversation_defaults():
    c = cv.from_dict(None)
    assert (c.pre_roll_s, c.tail_s) == (0.3, 0.2)
    assert c.follow_up_s == 10.0 and c.barge_in is True
    assert c.mic_source == "local"
    assert c.join_gap_s == 1.5 and c.gain_to_dbfs == -24.0


def test_voice_conversation_values_can_be_changed():
    c = cv.from_dict(
        {"voice": {"follow_up_s": 0, "barge_in": False, "mic_source": "browser", "tail_s": 0}}
    )
    assert c.follow_up_s == 0.0 and c.barge_in is False
    assert c.mic_source == "browser" and c.tail_s == 0.0


@pytest.mark.parametrize(
    "voice",
    [
        {"pre_roll_s": -0.1},
        {"pre_roll_s": 2},
        {"tail_s": 0.5},
        {"follow_up_s": -1},
        {"follow_up_s": 61},
        {"barge_in": "yes"},
        {"mic_source": "usb"},
        {"mic_source": None},
        {"join_gap_s": -1},
        {"join_gap_s": 4},
        {"gain_to_dbfs": 0},
        {"gain_to_dbfs": "크게"},
    ],
)
def test_bad_voice_conversation_values_stop(voice):
    with pytest.raises(ValueError):
        cv.from_dict({"voice": voice})


def test_gain_can_be_turned_off_with_null():
    assert cv.from_dict({"voice": {"gain_to_dbfs": None}}).gain_to_dbfs is None


def test_asr_prompt_defaults_and_can_be_turned_off():
    c = cv.from_dict(None)
    assert "써스데이" in c.asr_prompt and c.asr_prompt_max_diff == 0.45
    assert cv.from_dict({"voice": {"asr_prompt": None}}).asr_prompt is None


@pytest.mark.parametrize(
    "voice",
    [
        {"asr_prompt": 3},
        {"asr_prompt": "  "},
        {"asr_prompt_max_diff": -0.1},
        {"asr_prompt_max_diff": 1.5},
    ],
)
def test_bad_asr_prompt_values_stop(voice):
    with pytest.raises(ValueError):
        cv.from_dict({"voice": voice})


def test_wrist_roll_defaults_to_off_and_loads():
    d = cv.from_dict(None)
    assert d.wrist_roll == () and d.roll_deg("follower_1") is None
    c = cv.from_dict({"wrist_roll": {"follower_1": 0, "follower_2": -79.5}})
    assert c.roll_deg("follower_1") == 0.0 and c.roll_deg("follower_2") == -79.5
    assert cv.load().roll_deg("follower_1") == 1.5  # 저장소 값은 사람이 잰 값 (12/09 반듯한 손목)


@pytest.mark.parametrize(
    "value, why",
    [
        ({"follower_1": -80}, "wrist_roll.follower_1"),  # 팔 1 손목은 -70° 까지 (케이블)
        ({"follower_2": 170}, "wrist_roll.follower_2"),  # 관절 5 최대 163°
        ({"follower_2": -90.5}, "wrist_roll.follower_2"),  # 팔 2 손목은 -80° 까지 (12/16)
        ({"follower_1": "0"}, "숫자"),
        ({"follower_1": True}, "숫자"),
        ({"follower_1": [0]}, "숫자"),
        ({"follower_3": 0}, "모르는 설정 키"),
    ],
)
def test_bad_wrist_roll_stops(value, why):
    with pytest.raises(ValueError, match=why):
        cv.from_dict({"wrist_roll": value})


def test_turn_taking_defaults_and_checks():
    """서로 한마디씩 (12/14): 끝 쉼 0.8초 · 최대 15초 · "네?" · 되묻기 켬."""
    c = cv.from_dict(None)
    assert (c.end_silence_s, c.max_speech_s, c.ack_wake, c.reprompt) == (0.8, 15.0, True, True)
    off = cv.from_dict({"voice": {"ack_wake": False, "reprompt": False, "end_silence_s": 0.5}})
    assert off.ack_wake is False and off.reprompt is False and off.end_silence_s == 0.5
    for bad in (
        {"end_silence_s": 0.1},
        {"max_speech_s": 60},
        {"ack_wake": "yes"},
        {"tail_s": 0.4, "end_silence_s": 0.3},
    ):
        with pytest.raises(ValueError):
            cv.from_dict({"voice": bad})
