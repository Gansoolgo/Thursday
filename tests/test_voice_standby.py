"""말로 대기 · 접힌 자세 (12/11): 사람이 시킨 일이라 바로 저속 이동 (D-18 확인 규칙).

정지 · 손 · 작업대 상태 검사는 '응' 뒤와 같은 길을 거친다.

가짜 팔로 본다. 실제 로봇은 움직이지 않는다.
"""

import dataclasses
import time
from types import SimpleNamespace

import numpy as np
import pytest
import test_standby_v2 as ts
from test_standby_v2 import (
    GOAL_1,
    INSIDE_1,
    World,
    answer,
    arm_tip,
    clock,  # noqa: F401 — pytest fixture
    connect,
    finish,
    make_brain,
    make_hub,
    tip1,
)

from app.core import app_control as ac
from app.core import brain as br
from app.core import config_v2 as cv
from app.core import planner
from app.skills import motion

WORLD = planner.load_world("soma")


@pytest.mark.parametrize(
    ("text", "arm"),
    [
        ("준비 자세로 가", "both"),  # 화면 · 말의 이름. 옛 이름도 알아듣는다
        ("대기 자세로 가", "both"),
        ("써스데이, 대기 자세로 가 줘", "both"),
        ("대기 자세", "both"),
        ("대기자세로 돌아가 줄래?", "both"),
        ("대기해", "both"),
        ("대기 자새로 가", "both"),  # 받아 적기 틀림
        ("준비 자세 해 줘", "both"),
        ("집기 전 자세로 가", "both"),
        ("오른팔 집기 전 자세", "follower_2"),
        ("왼팔 준비 자세로 가", "follower_1"),
        ("왼팔 대기 자세로 가", "follower_1"),
        ("1번 팔 대기 자세", "follower_1"),
        ("오른팔 대기 자세로", "follower_2"),
        ("두 팔 다 대기 자세로", "both"),
        ("팔 펴 줘", "both"),  # 접힌 팔 다시 일으키기
        ("왼팔 쭉 펴", "follower_1"),
        ("대기 자세로 가 있어", "both"),
        ("대기 자세로 가 줄 수 있어?", "both"),  # 부탁
        ("팔로워 2 대기 자세로 가", "follower_2"),  # 앱 조작 말과 같은 팔 이름
        ("팔로워 1 대기 자세", "follower_1"),
        ("3번 팔 대기 자세로 가", br.ARM_UNSURE),  # 모르는 팔 → 두 팔로 넓히지 않는다
        ("한쪽 팔만 대기 자세로", br.ARM_UNSURE),
        ("팔로워 12번 대기 자세로 가", br.ARM_UNSURE),
        ("12번 팔 대기 자세로 가", br.ARM_UNSURE),
        ("리더 1번 대기 자세로", br.ARM_UNSURE),
        ("왼쪽 2번 팔 대기 자세로", br.ARM_UNSURE),  # 서로 다른 팔
        ("이 번 로봇팔만 대기 자세로 가", "follower_2"),
        ("이번만 대기 자세로 가", br.ARM_UNSURE),
        ("한 로봇팔만 대기 자세로", br.ARM_UNSURE),
        ("1번이랑 2번 팔 대기 자세로 가", "both"),
        ("이제 두 팔 다 천천히 대기 자세로 옮겨 줘", "both"),
        ("왼팔은 준비 자세로", "follower_1"),
        ("왼팔은 지금 준비 자세로 가", "follower_1"),
        ("두 팔 다 대기 자세", "both"),
        ("양팔 모두 준비 자세", "both"),
        ("팔 좀 펴 줄래", "both"),
    ],
)
def test_many_ways_to_say_standby(text, arm):
    assert br.standby_request(text, WORLD) == arm
    assert br.fold_request(text, WORLD) is None


@pytest.mark.parametrize(
    "text",
    [
        "빨간 거 원래 자리에 놔 줘",  # 조각 옮기기
        "T 조각 처음 자리로 가져가",
        "이거 원래 자리에 둬",
        "대기 자세가 뭐야?",  # 묻는 말 → 대답
        "대기 자세 어떻게 해?",
        "대기 자세로 가지 마",  # 하지 말라는 말
        "대기 자세로 가지 말고 빨간 거 줘",
        "빨간 조각 줘",
        "정리해 줘",
        "다음 조각 줘",
        "기다려",
        "지금 대기 자세인가요?",
        "대기 자세로 갈 수 있어?",
        "대기 자세로 안 갈래",
        "대기 자세로 안 가",
        "대기 자세야?",
        "그거 대기 위치로 옮겨",
        "지금 대기 자세인지 확인해 줘",
        "지금 대기 자세? 두 팔 다.",  # 물음 뒤에 말이 더 있음
        "왼팔은 지금 준비 자세.",  # 상태를 말한 것 (R20-F15)
        "왼팔은 준비 자세",
        "지금 대기 자세",
        "두 팔 다 지금 대기 자세",
        "대기 자세 설정 바꿔 줘",
        "대기 자세 사진 찍어 줘",
        "블록을 대기 위치로 옮겨 줘",
        "십이 번 팔 대기 자세로 가",
        "대기 자세로 가야 해",
    ],
)
def test_other_words_are_not_standby(text):
    assert br.standby_request(text, WORLD) is None


def test_saying_standby_moves_right_away(tmp_path, clock):  # noqa: F811
    """사람이 말로 시킨 일은 바로 실행 (D-18 확인 규칙) — 묻지 않는다."""
    said: list = []
    hub = make_hub(tmp_path, joints=INSIDE_1)
    try:
        b = make_brain(hub, clock, said, confirm=False)
        assert connect(b).ok and b.question is None
        assert answer(b, clock, "써스데이, 대기 자세로 가 줘") == "standby"
        assert b.question is None and "옮길게요" in said[-1]
        finish(b, hub)
        np.testing.assert_allclose(arm_tip(hub), GOAL_1, atol=1.5)
        # 이미 대기 자세면 다시 움직이지 않는다
        answer(b, clock, "대기 자세로 가")
        assert "이미 준비 자세" in said[-1] and not hub.busy()
    finally:
        hub.close()


def test_stopped_robot_does_not_move_by_words(tmp_path, clock):  # noqa: F811
    said: list = []
    hub = make_hub(tmp_path, joints=INSIDE_1)
    try:
        b = make_brain(hub, clock, said, confirm=False)
        connect(b)
        hub.stop_all()
        answer(b, clock, "대기 자세로 가")
        assert not hub.busy() and "정지" in said[-1]
        assert hub.arms["follower_a"].read_joints() == INSIDE_1
    finally:
        hub.close()


def test_without_standby_value_it_says_so(tmp_path, clock):  # noqa: F811
    said: list = []
    hub = make_hub(tmp_path, joints=INSIDE_1)
    try:
        b = make_brain(hub, clock, said, standby=None)
        connect(b)
        assert answer(b, clock, "대기 자세로 가") == "standby"
        assert b.question is None and not hub.busy()
        assert "정해지지 않았어요" in said[-1]
    finally:
        hub.close()


def two_arm_brain(hub, clock, said):  # noqa: F811
    cfg = cv.from_dict(
        {
            "standby": {"follower_1": list(GOAL_1), "follower_2": GOAL_2},
            "confirm_commands": False,
        }
    )
    b = br.Brain(
        hub, World().parts(), config=cfg, speak=said.append, clock=clock, spawn=lambda f: f()
    )
    b.eyes([], t=clock.t)
    return b


def test_both_arms_moves_the_connected_one_and_says_the_other_is_left(tmp_path, clock):  # noqa: F811
    """두 팔이라고 했는데 팔 2 가 연결 안 됨: 팔 1 만 옮기고 팔 2 는 그대로 둔다고 말한다."""
    said: list = []
    hub = make_hub(tmp_path, joints=INSIDE_1)
    try:
        b = two_arm_brain(hub, clock, said)
        connect(b)
        answer(b, clock, "대기 자세로 가")
        assert "팔 2는 지금 쓸 수 없어" in said[-1] and "팔 1을 준비 자세로" in said[-1]
        assert b.job["p"]["standby"] == ("follower_1",)
        finish(b, hub)
        np.testing.assert_allclose(arm_tip(hub), GOAL_1, atol=1.5)
    finally:
        hub.close()


def test_both_arms_start_together(tmp_path, clock, monkeypatch):  # noqa: F811
    """두 팔 모두 쓸 수 있으면 한 작업으로 같이 간다. 한 팔만 시키면 그 팔만."""
    said: list = []
    hub = make_hub(tmp_path, joints=INSIDE_1)
    try:
        b = two_arm_brain(hub, clock, said)
        connect(b)
        monkeypatch.setattr(hub, "skill_arms", lambda: {"follower_1": None, "follower_2": None})
        monkeypatch.setattr(b, "_already_there", lambda a, fold: False)
        went = []
        monkeypatch.setattr(
            b, "_go_now", lambda kind, arms, text, seq=None: went.append((kind, arms)) or True
        )
        answer(b, clock, "대기 자세로 가")
        answer(b, clock, "오른팔 대기 자세로")
        assert went == [("standby", ("follower_1", "follower_2")), ("standby", ("follower_2",))]
        assert any("같이" in x for x in said)
    finally:
        hub.close()


def test_words_ask_first_when_the_setting_says_so(tmp_path, clock):  # noqa: F811
    """confirm_commands: true 면 말로 시켜도 먼저 묻고 '응' 뒤에만 움직인다."""
    said: list = []
    hub = make_hub(tmp_path, joints=INSIDE_1)
    try:
        b = make_brain(hub, clock, said)
        connect(b)
        assert answer(b, clock, "대기 자세로 가") == "standby"
        assert b.question is not None and "옮길까요" in said[-1] and not hub.busy()
        answer(b, clock)
        finish(b, hub)
        np.testing.assert_allclose(arm_tip(hub), GOAL_1, atol=1.5)
    finally:
        hub.close()


def both_connected(tmp_path, clock, speak, step_s=0.0):  # noqa: F811
    """팔 두 개가 접힌 채 연결된 가짜 장치 — 말하면 바로 움직이는 설정."""
    hub = ts.two_arm_hub(tmp_path, "fold", step_s=step_s)
    b = ts.two_arm_brain(hub, clock, [])
    b.speak = speak
    b.cfg = dataclasses.replace(b.cfg, confirm_commands=False)
    b.run_app(ac.AppCommand("connect_all"))
    b.question = None
    return hub, b


def far_from_goal(hub):
    return {a: float(np.linalg.norm(p - np.array(ts.GOALS[a]))) for a, p in ts.tips(hub).items()}


def test_stop_word_stops_both_moving_arms_before_they_arrive(tmp_path, clock):  # noqa: F811
    said: list = []
    hub, b = both_connected(tmp_path, clock, said.append, step_s=0.02)
    try:
        start = ts.tips(hub)
        assert answer(b, clock, "대기 자세로 가") == "standby"
        assert b.job["p"]["standby"] == ("follower_1", "follower_2")

        def moved():
            now = ts.tips(hub)
            return all(np.linalg.norm(now[a] - start[a]) > 3.0 for a in start)

        end = time.monotonic() + 20
        while not moved() and time.monotonic() < end:
            time.sleep(0.01)
        assert moved() and not b.job["m"]["done"]  # 두 팔 모두 가는 중
        answer(b, clock, "멈춰")
        finish(b, hub)
        assert all(d > 20.0 for d in far_from_goal(hub).values())  # 둘 다 도착 전에 섬
        before = ts.tips(hub)
        time.sleep(0.2)
        for a, p in ts.tips(hub).items():
            np.testing.assert_allclose(p, before[a], atol=0.1)
    finally:
        hub.close()


def test_stop_and_release_while_announcing_does_not_revive_the_command(tmp_path, clock):  # noqa: F811
    """말을 받은 뒤 안내하는 사이 ■ 정지 · 풀기가 지나가면 옛 명령으로 움직이지 않는다 (R15-F1)."""
    said: list = []

    def speak(text):
        said.append(text)
        if "옮길게요" in text:
            hub.stop_all()
            hub.estop = False  # 풀기까지 끝남 — 정지 번호만 남는다

    hub, b = both_connected(tmp_path, clock, speak)
    try:
        before = ts.tips(hub)
        answer(b, clock, "대기 자세로 가")
        assert any("옮길게요" in x for x in said) and b.job is None and not hub.busy()
        for a, p in ts.tips(hub).items():
            np.testing.assert_allclose(p, before[a], atol=0.1)
    finally:
        hub.close()


def test_arm_holding_a_piece_is_left_and_the_free_arm_goes(tmp_path, clock):  # noqa: F811
    """조립 중 팔 2 가 조각을 쥐고 있으면 팔 1 만 옮긴다. 팔 2 만 시키면 안 움직인다 (R15-F2)."""
    said: list = []
    hub, b = both_connected(tmp_path, clock, said.append)
    went = []
    try:
        b.assembly = SimpleNamespace(holding_arms=lambda: {"follower_2"})
        b._go_now = lambda kind, arms, text, seq=None: went.append(arms) or True
        b._voice_pose("both")
        assert went == [("follower_1",)] and "팔 2는 지금 쓸 수 없어" in said[-1]
        del b._go_now
        b._voice_pose("follower_2")
        assert b.job is None and "쓸 수 없어요" in said[-1]
    finally:
        b.assembly = None
        hub.close()


def test_turned_wrist_or_open_empty_grip_is_not_already_there(tmp_path, clock, monkeypatch):  # noqa: F811
    """손끝은 대기 자리라도 손목이 돌았거나 빈 집게가 열려 있으면 다시 맞춘다 (R15-F3)."""
    hub = make_hub(tmp_path, joints=standby_q1())
    try:
        b = make_brain(hub, clock, [], confirm=False)
        connect(b)
        grip = {"v": motion.GRIP_EMPTY}
        monkeypatch.setattr(motion, "grip_state", lambda arm: grip["v"])
        assert not b._already_there("follower_1", False)  # 빈 집게가 40% 열림
        grip["v"] = None  # 비었는지 모름 → 집게는 안 본다
        assert b._already_there("follower_1", False)
        wrist = standby_q1()[4]
        b.cfg = dataclasses.replace(b.cfg, wrist_roll=(("follower_1", wrist + 40.0),))
        assert not b._already_there("follower_1", False)
    finally:
        hub.close()


def test_says_the_missing_arm_even_when_the_other_is_already_there(tmp_path, clock):  # noqa: F811
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    try:
        b = two_arm_brain(hub, clock, said)
        connect(b)
        answer(b, clock, "대기 자세로 가")
        assert "팔 2는 지금 쓸 수 없어" in said[-1] and "이미 준비 자세" in said[-1]
        assert not hub.busy()
    finally:
        hub.close()


GOAL_2 = [425.0, 317.5, 120.0]  # 팔 2 확인 범위 안 (팔 1 값을 가운데 기준으로 옮긴 자리)


# ---------------- 접힌 자세 ----------------
FOLD_LOW_1 = [-83.6, -98.6, 85.2, 77.4, 0.0]  # test_fold_v2 와 같은 낮게 접힌 자세 (관절 5개)


@pytest.mark.parametrize(
    ("text", "arm"),
    [
        ("팔 접어 줘", "both"),
        ("써스데이, 팔 접어", "both"),
        ("팔 좀 접어 줄래?", "both"),
        ("팔들 다 접자", "both"),
        ("접힌 자세로 가", "both"),
        ("다 끝났어", "both"),
        ("오늘은 여기까지", "both"),
        ("왼팔 접어 줘", "follower_1"),
        ("오른팔 접어", "follower_2"),
        # 맨 처음 시작할 때 자세 = 접힌 자세 (12/11)
        ("처음 자리로 가", "both"),
        ("처음 자세로", "both"),
        ("기본 자세로", "both"),
        ("원위치", "both"),
        ("팔 제자리로", "both"),
        ("팔 제자리로 옮겨 줘", "both"),
        ("돌아가 줘", "both"),
        ("돌아가", "both"),
        ("팔 2 처음 자리로 가", "follower_2"),
        ("홈으로", "both"),
        ("작업 끝", "both"),
        ("팔 2 접어 둬", "follower_2"),
        ("팔로워 2 접어 줘", "follower_2"),
        ("3번 팔 접어", br.ARM_UNSURE),
        ("리더 접어 줘", br.ARM_UNSURE),
    ],
)
def test_many_ways_to_say_fold(text, arm):
    assert br.fold_request(text, WORLD) == arm


@pytest.mark.parametrize(
    "text", ["작업 끝났어?", "작업 끝나면 T 조각 줘", "이 작업 끝이 어디야", "홈으로 블록 옮겨 줘"]
)
def test_done_and_home_words_inside_another_sentence_do_not_fold(text):
    assert br.fold_request(text, WORLD) is None


@pytest.mark.parametrize(
    "text",
    [
        "팔 접는 건 어떻게 해?",  # 묻는 말
        "팔 접지 마",
        "팔 접어서 S1 에 놔",  # 칸 이름 → 조각 일
        "종이 접어 줘",
        "정리해 줘",
        "끝",
        "대기 자세로 가",
        "빨간 거 원래 자리에 놔 줘",
        "이거 원래 자리에 둬",
        "처음 자리가 어디야?",
        "다 제자리에 정리해 줘",  # 조각 정리 → 계획기로
        "원래 자리로 정리해 줘",
        "그거 원위치",  # 무엇인지 모르는 조각 → 계획기가 되묻는다
        "나사 제자리로 보내 줘",
        "블록을 로봇팔로 원위치로 보내 줘",
        "다 제자리로 보내 줘",
        "다 제자리로 해 줘",
        "다 원위치",
        "접힌 자세? 왼팔.",
        "팔 접었는지 확인해 줘",
        "접힌 자세 기록해 줘",
        "내가 팔 접어 줄게",
        "팔 접을 수 있어?",
        "팔 접었어?",
        "팔 접힌 자세야?",
        "팔 안 접어",
        "다 끝났어?",
        "조각들 제자리로 치워 줘",
        "다 제자리로 옮겨 줘",
    ],
)
def test_other_words_are_not_fold(text):
    assert br.fold_request(text, WORLD) is None


def fold_brain(hub, clock, said):  # noqa: F811
    cfg = cv.from_dict(
        {
            "standby": {"follower_1": list(GOAL_1)},
            "fold": {"follower_1": FOLD_LOW_1},
            "confirm_commands": False,
        }
    )
    b = br.Brain(
        hub, World().parts(), config=cfg, speak=said.append, clock=clock, spawn=lambda f: f()
    )
    b.eyes([], t=clock.t)
    return b


def standby_q1():
    return [*motion.reach_pose(tip1, [0.0] * 6, GOAL_1)[:5], 40.0]


def test_fold_words_fold_right_away_then_stand_up(tmp_path, clock):  # noqa: F811
    said: list = []
    hub = make_hub(tmp_path, joints=standby_q1())
    try:
        b = fold_brain(hub, clock, said)
        assert connect(b).ok and b.question is None
        assert answer(b, clock, "팔 좀 접어 줄래?") == "fold"
        assert b.question is None and "접힌 자세로 천천히 옮길게요" in said[-1]
        finish(b, hub)
        np.testing.assert_allclose(arm_tip(hub), tip1(FOLD_LOW_1), atol=1.5)
        # 이미 접힌 팔은 다시 움직이지 않는다
        answer(b, clock, "처음 자리로 가")
        assert "이미 접힌 자세" in said[-1] and not hub.busy()
        # "팔 펴 줘" → 대기 자세로 일어나기
        assert answer(b, clock, "팔 펴 줘") == "standby"
        finish(b, hub)
        np.testing.assert_allclose(arm_tip(hub), GOAL_1, atol=1.5)
    finally:
        hub.close()


def test_fold_without_value_says_so(tmp_path, clock):  # noqa: F811
    said: list = []
    hub = make_hub(tmp_path, joints=INSIDE_1)
    try:
        b = make_brain(hub, clock, said)  # 대기 자세만 있고 접힌 자세 없음
        connect(b)
        assert answer(b, clock, "팔 접어 줘") == "fold"
        assert b.question is None and not hub.busy()
        assert "접힌 자세가 아직 정해지지 않았어요" in said[-1]
    finally:
        hub.close()


def test_repo_config_folds_both_arms():
    c = cv.load()
    assert c.fold_joints("follower_1") and len(c.fold_joints("follower_1")) == 5
    assert c.fold_joints("follower_2") and len(c.fold_joints("follower_2")) == 5


# ---------------- 말 판별 (Codex 12/13) ----------------
def test_configured_wake_word_before_fold_words():
    assert br.fold_request("도우미, 다 끝났어", WORLD, ("도우미",)) == "both"
    # 호출어 속 숫자를 팔 번호로 읽지 않는다
    assert br.fold_request("조수2, 다 끝났어", WORLD, ("조수2",)) == "both"
    assert br.fold_request("조수 2, 왼팔 접어 줘", WORLD, ("조수2",)) == "follower_1"
    assert br.standby_request("조수2 대기 자세로 가", WORLD, ("조수2",)) == "both"


@pytest.mark.parametrize(
    "text", ["다 제자리로 보내 줘", "다 제자리에 정리해 줘", "블록을 원위치로"]
)
def test_tidy_words_do_not_fold_even_without_the_catalog(text):
    assert br.fold_request(text, None) is None


def test_long_words_are_checked_quickly():
    t0 = time.perf_counter()
    for text in ("팔" * 40 + "가", "두팔" * 19 + "x", "다" * 39 + "x", "대기 자세로 " * 200):
        assert br.standby_request(text, WORLD) is None
        br._pose_command(text)
    assert time.perf_counter() - t0 < 0.5


def test_unknown_arm_asks_again_without_moving(tmp_path, clock):  # noqa: F811
    said: list = []
    hub = make_hub(tmp_path, joints=INSIDE_1)
    try:
        b = make_brain(hub, clock, said, confirm=False)
        connect(b)
        answer(b, clock, "3번 팔 대기 자세로 가")
        assert not hub.busy() and "어느 팔인지" in said[-1]
        assert hub.arms["follower_a"].read_joints() == INSIDE_1
    finally:
        hub.close()


def test_configured_wake_word_that_starts_like_the_default(tmp_path, clock):  # noqa: F811
    """호출어 "써스데이 2번" 의 2번을 팔로 읽지 않는다 (글자 칸)."""
    hub, b = both_connected(tmp_path, clock, lambda _t: None)
    try:
        b.cfg = dataclasses.replace(b.cfg, wake_words=("써스데이 2번",))
        clock.t += 0.5
        u = br.Utterance("써스데이 2번, 대기 자세로 가", "text", started_at=clock.t)
        assert b.hear(u) == "standby"
        assert b.job["p"]["standby"] == ("follower_1", "follower_2")
        finish(b, hub)
    finally:
        hub.close()


def test_naming_one_arm_moves_only_that_arm(tmp_path, clock):  # noqa: F811
    """ "팔로워 2" 라고 하면 팔 1 은 그 자리에 있다."""
    hub, b = both_connected(tmp_path, clock, lambda _t: None)
    try:
        before = ts.tips(hub)["follower_1"]
        assert answer(b, clock, "팔로워 2 대기 자세로 가") == "standby"
        finish(b, hub)
        np.testing.assert_allclose(ts.tips(hub)["follower_1"], before, atol=0.1)
        np.testing.assert_allclose(ts.tips(hub)["follower_2"], ts.GOALS["follower_2"], atol=1.5)
    finally:
        hub.close()
