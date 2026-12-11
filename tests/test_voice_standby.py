"""말로 대기 · 접힌 자세 (12/11): 사람이 시킨 일이라 바로 저속 이동 (D-18 확인 규칙).

정지 · 손 · 작업대 상태 검사는 '응' 뒤와 같은 길을 거친다.

가짜 팔로 본다. 실제 로봇은 움직이지 않는다.
"""

import numpy as np
import pytest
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

from app.core import brain as br
from app.core import config_v2 as cv
from app.core import planner
from app.skills import motion

WORLD = planner.load_world("soma")


@pytest.mark.parametrize(
    ("text", "arm"),
    [
        ("대기 자세로 가", "both"),
        ("써스데이, 대기 자세로 가 줘", "both"),
        ("대기 자세", "both"),
        ("대기자세로 돌아가 줄래?", "both"),
        ("대기해", "both"),
        ("대기 자새로 가", "both"),  # 받아 적기 틀림
        ("준비 자세 해 줘", "both"),
        ("집기 전 자세로 가", "both"),
        ("오른팔 집기 전 자세", "follower_2"),
        ("왼팔 대기 자세로 가", "follower_1"),
        ("1번 팔 대기 자세", "follower_1"),
        ("오른팔 대기 자세로", "follower_2"),
        ("두 팔 다 대기 자세로", "both"),
        ("팔 펴 줘", "both"),  # 접힌 팔 다시 일으키기
        ("왼팔 쭉 펴", "follower_1"),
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
    ],
)
def test_other_words_are_not_standby(text):
    assert br.standby_request(text, WORLD) is None


def test_saying_standby_moves_right_away(tmp_path, clock):  # noqa: F811
    """사람이 말로 시킨 일은 바로 실행 (D-18 확인 규칙) — 묻지 않는다."""
    said: list = []
    hub = make_hub(tmp_path, joints=INSIDE_1)
    try:
        b = make_brain(hub, clock, said)
        assert connect(b).ok and b.question is None
        assert answer(b, clock, "써스데이, 대기 자세로 가 줘") == "standby"
        assert b.question is None and "옮길게요" in said[-1]
        finish(b, hub)
        np.testing.assert_allclose(arm_tip(hub), GOAL_1, atol=1.5)
        # 이미 대기 자세면 다시 움직이지 않는다
        answer(b, clock, "대기 자세로 가")
        assert "이미 대기 자세" in said[-1] and not hub.busy()
    finally:
        hub.close()


def test_stopped_robot_does_not_move_by_words(tmp_path, clock):  # noqa: F811
    said: list = []
    hub = make_hub(tmp_path, joints=INSIDE_1)
    try:
        b = make_brain(hub, clock, said)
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
    cfg = cv.from_dict({"standby": {"follower_1": list(GOAL_1), "follower_2": GOAL_2}})
    b = br.Brain(
        hub, World().parts(), config=cfg, speak=said.append, clock=clock, spawn=lambda f: f()
    )
    b.eyes([], t=clock.t)
    return b


def test_two_arms_go_one_after_another(tmp_path, clock):  # noqa: F811
    """두 팔: 팔 1 이 도착하면 팔 2 를 옮긴다 (이 가짜 장치엔 팔 2 가 없어 '쓸 수 없어요')."""
    said: list = []
    hub = make_hub(tmp_path, joints=INSIDE_1)
    try:
        b = two_arm_brain(hub, clock, said)
        connect(b)
        answer(b, clock, "대기 자세로 가")
        assert b.standby_next is not None and b.standby_next[1] == ["follower_2"]
        finish(b, hub)
        np.testing.assert_allclose(arm_tip(hub), GOAL_1, atol=1.5)
        assert any("팔 2" in x for x in said[-2:]) and b.standby_next is None
    finally:
        hub.close()


def test_two_arms_stop_after_other_words(tmp_path, clock):  # noqa: F811
    said: list = []
    hub = make_hub(tmp_path, joints=INSIDE_1)
    try:
        b = two_arm_brain(hub, clock, said)
        connect(b)
        answer(b, clock, "대기 자세로 가")
        answer(b, clock, "멈춰")
        finish(b, hub)
        assert b.standby_next is None and not any("팔 2" in x for x in said)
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
        ("돌아가", "both"),
        ("팔 2 처음 자리로 가", "follower_2"),
        ("홈으로", "both"),
        ("작업 끝", "both"),
        ("팔 2 접어 둬", "follower_2"),
    ],
)
def test_many_ways_to_say_fold(text, arm):
    assert br.fold_request(text, WORLD) == arm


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
    ],
)
def test_other_words_are_not_fold(text):
    assert br.fold_request(text, WORLD) is None


def fold_brain(hub, clock, said):  # noqa: F811
    cfg = cv.from_dict(
        {"standby": {"follower_1": list(GOAL_1)}, "fold": {"follower_1": FOLD_LOW_1}}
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
        assert b.question is None and "처음 자세(접힌 자세)로 천천히 옮길게요" in said[-1]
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
