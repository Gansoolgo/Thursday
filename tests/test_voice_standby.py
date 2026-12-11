"""말로 대기 자세 (12/11): 설정 탭 [대기 자세로] 버튼과 같은 길 — 묻고 "응" 뒤에만 움직인다.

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
)

from app.core import brain as br
from app.core import config_v2 as cv
from app.core import planner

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
        ("처음 자리로 가", "both"),
        ("기본 자세로", "both"),
        ("준비 자세 해 줘", "both"),
        ("원위치", "both"),
        ("팔 제자리로", "both"),
        ("돌아가", "both"),
        ("왼팔 대기 자세로 가", "follower_1"),
        ("1번 팔 대기 자세", "follower_1"),
        ("오른팔 대기 자세로", "follower_2"),
        ("팔 2 처음 자리로 가", "follower_2"),
        ("두 팔 다 대기 자세로", "both"),
    ],
)
def test_many_ways_to_say_standby(text, arm):
    assert br.standby_request(text, WORLD) == arm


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


def test_saying_standby_only_asks_then_yes_moves(tmp_path, clock):  # noqa: F811
    said: list = []
    hub = make_hub(tmp_path, joints=INSIDE_1)
    try:
        b = make_brain(hub, clock, said)
        assert connect(b).ok and b.question is None
        assert answer(b, clock, "써스데이, 대기 자세로 가 줘") == "standby"
        q = b.question
        assert q is not None and q["standby"] == "follower_1" and "옮길까요" in q["prompt"]
        assert not hub.busy()  # 묻기만 — 아직 안 움직임
        assert answer(b, clock) == "answer"
        finish(b, hub)
        np.testing.assert_allclose(arm_tip(hub), GOAL_1, atol=1.5)
    finally:
        hub.close()


def test_no_means_no_move(tmp_path, clock):  # noqa: F811
    said: list = []
    hub = make_hub(tmp_path, joints=INSIDE_1)
    try:
        b = make_brain(hub, clock, said)
        connect(b)
        answer(b, clock, "대기 자세로 가")
        answer(b, clock, "아니")
        assert b.question is None and not hub.busy()
        assert hub.arms["follower_a"].read_joints() == INSIDE_1
    finally:
        hub.close()


def test_without_standby_value_it_says_so_and_does_not_ask(tmp_path, clock):  # noqa: F811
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


def test_two_arms_ask_one_after_another(tmp_path, clock):  # noqa: F811
    """두 팔 모두 대기 자세가 있으면 팔 1 이 도착한 뒤 팔 2 를 묻는다 (질문 자리는 하나)."""
    said: list = []
    hub = make_hub(tmp_path, joints=INSIDE_1)
    try:
        cfg = cv.from_dict({"standby": {"follower_1": list(GOAL_1), "follower_2": GOAL_2}})
        b = br.Brain(
            hub, World().parts(), config=cfg, speak=said.append, clock=clock, spawn=lambda f: f()
        )
        b.eyes([], t=clock.t)
        connect(b)
        answer(b, clock, "대기 자세로 가")
        assert b.question["standby"] == "follower_1"
        answer(b, clock)
        finish(b, hub)
        assert b.question is not None and b.question["standby"] == "follower_2"
        assert not hub.busy()  # 팔 2 도 묻기만
    finally:
        hub.close()


def test_two_arms_stop_asking_after_no(tmp_path, clock):  # noqa: F811
    said: list = []
    hub = make_hub(tmp_path, joints=INSIDE_1)
    try:
        cfg = cv.from_dict({"standby": {"follower_1": list(GOAL_1), "follower_2": GOAL_2}})
        b = br.Brain(
            hub, World().parts(), config=cfg, speak=said.append, clock=clock, spawn=lambda f: f()
        )
        b.eyes([], t=clock.t)
        connect(b)
        answer(b, clock, "대기 자세로 가")
        answer(b, clock, "아니")
        b.tick()
        assert b.question is None and not hub.busy()
    finally:
        hub.close()


GOAL_2 = [425.0, 317.5, 120.0]  # 팔 2 확인 범위 안 (팔 1 값을 가운데 기준으로 옮긴 자리)
