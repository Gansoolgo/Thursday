# ruff: noqa: F811, F401  (test_brain_v2 · test_assembly 의 fixture 를 가져다 쓴다)
"""시나리오 변수 탐색(1.6 · 1.7)에서 찾은 진짜 문제의 회귀 시험 (계획 1.8).

시험 이름에 위반 ID 를 넣는다.

팔은 가짜 Skill · mock 팔로만.
"""

from __future__ import annotations

from test_assembly import Skills, flow, settle, two, ws
from test_brain_v2 import hub

from app.core import assembly as asm


class _Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def test_i7_table_unknown_is_not_said_while_an_arm_is_moving(two):
    """I7: 팔이 움직이는 동안 작업대 화면이 없는 것은 보통이다 — "작업대 칸 상태를 몰라" 를
    말하지 않는다."""
    clock = _Clock()
    seen = {"ws": ws(("soma_p", "S1"))}
    sk = Skills(ok_arms=("follower_1",))
    a = flow(two, sk, lambda: seen["ws"], clock=clock)
    a.start()
    a.tick(True, set())  # 팔 1 이 P 를 집기 시작
    assert a.jobs
    seen["ws"] = None  # 팔이 움직여 화면이 잠깐 없다
    said = a._pick_next(set())
    assert said == [] and a.table_unknown


def test_i7_table_unknown_is_said_at_most_once_in_the_window(two):
    """I7: 쉬는 동안 화면이 없으면 한 번 말하고, WS_UNKNOWN_AGAIN_S 안에는 다시 말하지 않는다."""
    clock = _Clock()
    seen = {"ws": None}
    a = flow(two, Skills(ok_arms=("follower_1",)), lambda: seen["ws"], clock=clock)
    a.start()
    first = a._pick_next(set())
    assert first == [f"기다릴게요. {asm.WS_UNKNOWN}"]
    a.waiting = None  # 그사이 다른 일이 기다리는 말을 지웠다 (집기 시작 등)
    clock.t += asm.WS_UNKNOWN_AGAIN_S - 1
    assert a._pick_next(set()) == []
    a.waiting = None
    clock.t += 2
    assert a._pick_next(set()) == first


def test_i7_table_unknown_is_said_after_the_move_if_it_stays_unknown(two):
    """I7: 움직이는 동안 말하지 않은 것은 움직임이 끝난 뒤에도 모르면 그때 말한다."""
    clock = _Clock()
    seen = {"ws": None}
    a = flow(two, Skills(ok_arms=("follower_1",)), lambda: seen["ws"], clock=clock)
    a.start()
    a.jobs["follower_2"] = object()  # 다른 팔이 움직이는 중
    assert a._pick_next(set()) == []
    a.jobs.clear()
    assert a._pick_next(set()) == [f"기다릴게요. {asm.WS_UNKNOWN}"]


def test_holding_speech_expires_when_the_piece_leaves_the_gripper(two):
    a = flow(two, Skills(ok_arms=("follower_1",)), lambda: ws(("soma_p", "S1")))
    a.start()
    a.tick(True, set())
    said = settle(a, two)
    cue = next(text for text in said if "들고 있어요" in text)
    current = a.speech_checks[cue]
    assert current()
    a._gave("follower_1", "soma_p", "hand")
    assert not current()


def test_i8_failure_code_alone_is_said_in_words():
    """I8: 실패 코드 이름("GRASP_FAILED")은 읽지 않고 사람 말로만 한다."""
    from app.core.brain import code_words
    from app.core.types import FAILURE_CODES

    for code in FAILURE_CODES - {"PLAN_SCHEMA", "UNKNOWN_SKILL"}:
        said = code_words(code)
        assert said != code and code not in said  # 코드 이름은 소리로 읽지 않는다 (12/14)
    assert code_words("집는 곳이 확인한 범위 밖이에요") == "집는 곳이 확인한 범위 밖이에요"
    assert code_words(None) == ""
