"""말로 종료 → [종료] 버튼과 같이 세우고 접기 · "○○ 칸에 갖다놔" 여러 말투 (#29, 12/14)."""

import pytest

from app.core import brain as br
from app.core import finish as fn
from app.core import planner as pl
from app.core.voice import fix_heard
from tests.test_brain_v2 import clock, hub, make, said, voice, world  # noqa: F401

SOMA = pl.load_world("soma")
SKILLS = ["hand_over", "pick_place", "verify_result", "optimize_layout"]
SLOTS = ["S1", "S2", "S3", "S4", "S5", "S6", "S7", "H1", "H2"]
WAKE = ["써스데이", "목요일"]

END = [
    "종료", "종료해", "종료해 줘", "종료해주세요.", "종료하자", "작업 종료", "써스데이 종료",
    "끝내", "끝내자", "끝내 줘", "이제 끝내자", "목요일 이제 끝내자",
    "작업 끝", "조립 끝", "오늘 끝",
    "그만하자", "이제 그만하자", "그만 하자", "그만할게", "그만 쉬어",
    "마무리하자", "마무리해", "이만하자", "여기까지", "여기까지 하자", "오늘 여기까지",
    "이제 쉬어", "쉬어", "퇴근하자", "수고했어 이제 쉬어", "끝났다", "셧다운",
]  # fmt: skip
NOT_END = [
    "그만", "그만해", "멈춰", "종료하지 마", "끝내지 마", "그만하지 마", "끝났어?", "종료할까?",
    "아직 안 끝났어", "빨간 거 주고 끝내", "녹화 끝", "녹화 종료", "오늘 수고했어", "다 했어",
    "끝까지 해", "빨간 거 끝에 놔", "조립 시작",
    "다 끝났어", "끝났어", "오늘은 여기까지", "팔 접어 줘",  # 원래 접기 길 (confirm_commands 따름)
]  # fmt: skip


@pytest.mark.parametrize("text", END)
def test_end_words(text):
    assert br.end_request(text, SOMA, WAKE)


@pytest.mark.parametrize("text", NOT_END)
def test_not_end_words(text):
    assert not br.end_request(text, SOMA, WAKE)


def test_end_word_runs_finish(hub, world, clock, said):  # noqa: F811
    """'그만하자' 는 정지가 아니라 [종료]: 세우고 쥔 것을 놓은 뒤 접는다."""
    b = make(hub, world, clock, said)
    assert voice(b, "그만하자", clock) == "fold"
    assert fn.SAY in said
    assert not hub.estop and world.plan_calls == []


def test_end_word_while_asked_drops_question(hub, world, clock, said):  # noqa: F811
    b = make(hub, world, clock, said)
    b.question = b._new_q("plan", "어느 칸에 놓을까요?", text="빨간 거 놔", plan=None, lat={})
    assert voice(b, "종료해 줘", clock) == "fold"
    assert b.question is None


def test_bare_stop_word_still_stops(hub, world, clock, said):  # noqa: F811
    """'그만' 한 마디는 지금처럼 정지 — 놀라서 한 말에 팔이 접으러 움직이지 않게."""
    from app.ui import logic

    b = make(hub, world, clock, said)
    b.parts.system_command = logic.system_command  # 앱과 같은 공통 정지 규칙
    assert voice(b, "그만", clock) == "stop"
    assert voice(b, "그만해", clock) == "stop"
    assert fn.SAY not in said


def _steps(text):
    p = pl.rule_plan(text, SOMA, SKILLS, SLOTS)
    return p and [(s["skill"], s["object_id"], s["slot_id"]) for s in p["steps"]]


@pytest.mark.parametrize(
    "text,want",
    [
        ("빨간 거 S4에 갖다놔", [("pick_place", "soma_v", "S4")]),
        ("빨간 거 S4에 갖다 둬", [("pick_place", "soma_v", "S4")]),
        ("빨간 거 S4에다 갖다놔", [("pick_place", "soma_v", "S4")]),
        ("S4에 빨간 거 갖다놔", [("pick_place", "soma_v", "S4")]),
        ("빨간 거 4번 칸에 갖다놔", [("pick_place", "soma_v", "S4")]),
        ("빨간 거 칠번 칸에 갖다놔", [("pick_place", "soma_v", "S7")]),
        ("빨간 거 사번에 갖다놔", [("pick_place", "soma_v", "S4")]),
        ("빨간 거 일곱 번째 칸에 갖다놔", [("pick_place", "soma_v", "S7")]),
        ("빨간 거는 S4에 보라 거는 S7에 갖다놔",
         [("pick_place", "soma_v", "S4"), ("pick_place", "soma_p", "S7")]),
        ("빨간 거 S4에 보라 거 S7에 갖다놔",
         [("pick_place", "soma_v", "S4"), ("pick_place", "soma_p", "S7")]),
        ("빨간 거 4번 칸에 보라 거 7번 칸에 넣어",
         [("pick_place", "soma_v", "S4"), ("pick_place", "soma_p", "S7")]),
    ],
)  # fmt: skip
def test_place_words(text, want):
    assert _steps(text) == want


def test_this_time_is_not_slot_two():
    """'이번에' 는 2번 칸이 아니다 → 칸을 묻는다."""
    p = pl.rule_plan("빨간 거 이번에 갖다놔", SOMA, SKILLS, SLOTS)
    assert p["decision"] == "ask" and p["steps"] == []


def test_no_comma_split_needs_two_slots():
    """칸이 하나뿐이면 끊지 않는다 (원래대로)."""
    assert _steps("빨간 거 S4에 갖다놔 줘") == [("pick_place", "soma_v", "S4")]


def test_misheard_gatda_na():
    assert fix_heard("빨간 거 S4에 갖다나") == "빨간 거 S4에 갖다 놔"
    assert fix_heard("빨간 거 S4에 갖다나 줘") == "빨간 거 S4에 갖다 놔 줘"
    assert fix_heard("갖다나오는 거") == "갖다나오는 거"  # 다른 말은 그대로


# ---------------- "○○ 하고 접어" (12/14) ----------------
@pytest.mark.parametrize(
    "text,head",
    [
        ("빨간 거 S4에 갖다 놓고 접는 자세로 가", "빨간 거 S4에 갖다 놓고"),
        ("빨간 거 S4에 갖다놓고 팔 접어", "빨간 거 S4에 갖다놓고"),
        ("빨간 거 줘 그리고 팔 접어 줘", "빨간 거 줘"),
        ("빨간 거 S4에 놓고 끝내자", "빨간 거 S4에 놓고"),
        ("파란 거 주고 종료해", "파란 거 주고"),
        ("빨간 거 S4에 놓고 나서 종료", "빨간 거 S4에 놓고"),
        ("빨간 거 줘 다음에 팔 접어", "빨간 거 줘"),
    ],
)
def test_then_fold_splits_off_the_fold(text, head):
    assert br.then_fold(text, SOMA) == head


@pytest.mark.parametrize(
    "text",
    ["빨간 거 주고 노란 거 줘", "팔 접고 빨간 거 줘", "종료하고 빨간 거 줘",
     "빨간 거 놓지 말고 접어", "팔 접어 줘", "종료해"],
)  # fmt: skip
def test_then_fold_leaves_other_words(text):
    assert br.then_fold(text, SOMA) is None


def test_fold_pose_word_is_fold():
    assert br.fold_request("접는 자세로 가", SOMA) == "both"
