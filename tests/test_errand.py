"""맡긴 정리 상태 (app/core/errand.py) — 시나리오 F1 (작업 2.5). 팔은 움직이지 않는다."""

import pytest

from app.core import errand as er


@pytest.mark.parametrize(
    "text",
    [
        "다녀올게, 정리해 둬",
        "써스데이 잠깐 나갔다 올게 정리 좀 해 줘",
        "정리해 두고 있어 금방 올게",
    ],
)
def test_a12_tidy_and_away_words_together_are_an_errand(text):
    assert er.is_errand(text)


@pytest.mark.parametrize("text", ["정리해 줘", "다녀올게", "T 조각 줘", ""])
def test_a12_one_of_the_two_alone_is_not_an_errand(text):
    # 정리 말만 있으면 지금처럼 "옮길까요?" 를 묻는다 (12/10 사용자 결정)
    assert not er.is_errand(text)


@pytest.mark.parametrize(
    "text",
    [
        "다녀올게, 정리하지 마",
        "다녀올게 정리해 두지 마",
        "정리 안 해도 돼, 다녀올게",
        "금방 올게 정리는 하지 말고 그대로 둬",
        "다녀올게 정리 필요 없어",
        "다녀올게, 정리해 둘 필요는 없어",  # 재검토 F1
        "내가 정리하고 다녀올게",  # 사람이 직접 하겠다는 말 (재검토 F1)
    ],
)
def test_a12_tidy_prohibition_is_not_an_errand(text):
    # "정리" 낱말만 보고 맡으면 하지 말라는 말에도 팔이 움직인다 (Codex R-errand F1)
    assert not er.is_errand(text)


def _ws(*objs, slots=None):
    return {
        "objects": [
            {"id": i, "slot_id": s, "pose_mm": [x, y, 10.0], "yaw_deg": yaw}
            for i, s, x, y, yaw in objs
        ],
        "slots": slots or {},
    }


def test_a13_small_jitter_is_still_but_a_slide_is_not():
    a = er.snapshot(_ws(("soma_t_0", None, 100.0, 100.0, 0.0)))
    jitter = er.snapshot(_ws(("soma_t_0", None, 103.0, 101.0, 357.0)))  # 3mm · 3° (0 ↔ 357)
    slide = er.snapshot(_ws(("soma_t_0", None, 108.0, 100.0, 0.0)))
    turn = er.snapshot(_ws(("soma_t_0", None, 100.0, 100.0, 20.0)))
    assert er.same_table(a, jitter)
    assert not er.same_table(a, slide) and not er.same_table(a, turn)


def test_a13_slow_drift_is_measured_from_the_first_view():
    """조금씩(4mm) 밀려 가는 조각은 첫 모양과 비교해 멈춘 것으로 세지 않는다 (R-errand F6)."""
    e = er.Errand(0.0, er.ERRAND_TTL_S, 1)
    seen = [
        e.note_seen(er.snapshot(_ws(("soma_t_0", None, 100.0 + 4 * i, 100.0, 0.0))), float(i))
        for i in range(4)
    ]
    assert seen == [1, 2, 1, 2]


def test_block_note_keeps_storage_shortage_only():
    msg = (
        "빈 수납칸이 모자라요: 조각 3개, 쓸 수 있는 칸 1개."
        " (이번에 뺀 조각 — P 조각: 팔이 닿지 않음)"
    )
    assert er.block_note(msg) == "빈 수납칸이 모자라요: 조각 3개, 쓸 수 있는 칸 1개."
    assert er.block_note("조각이 모두 수납칸에 있어요. 옮길 조각이 없어요.") is None
    assert er.block_note(None) is None


def test_end_keeps_the_heavier_reason():
    e = er.Errand(0.0, er.ERRAND_TTL_S, 1)
    e.end("new_words")
    e.end("held")  # 새 말 뒤에 쥔 채 멈춤을 알았다 — 알릴 것은 쥔 채 멈춤
    e.end("stopped")
    assert e.ended == "held"


def _prop(*steps, skips=None):
    return {
        "steps": [{"skill": "pick_place", "object_id": o, "slot_id": s} for o, s in steps],
        "skip_reasons": skips or {},
    }


def test_pick_skips_failed_and_done_pieces_by_kind():
    e = er.Errand(0.0, er.ERRAND_TTL_S, 1)
    e.failed["soma_t"] = "놓침"
    e.done.append(("soma_l", "S3"))
    # 화면마다 번호가 바뀌어도(soma_l_1) 같은 조각으로 본다
    step = e.pick(_prop(("soma_t_0", "S1"), ("soma_l_1", "S2"), ("soma_p_0", "S5")))
    assert step["object_id"] == "soma_p_0"
    assert e.pick(_prop(("soma_t_0", "S1"))) is None


def test_a13_seen_counts_only_new_judgments_of_the_same_table():
    e = er.Errand(0.0, er.ERRAND_TTL_S, 1)
    assert e.note_seen("A", 1.0) == 1
    assert e.note_seen("A", 1.0) == 0  # 같은 판단을 다시 읽음
    assert e.note_seen("A", 2.0) == 2
    assert e.note_seen("B", 3.0) == 1  # 작업대가 바뀜 → 처음부터


def _name(p):
    return p.removeprefix("soma_").upper() + " 조각"


def test_a18_report_lists_put_failed_and_left_pieces():
    e = er.Errand(0.0, er.ERRAND_TTL_S, 1)
    e.done += [("soma_t", "S3"), ("soma_l", "S5")]
    e.failed["soma_v"] = "집게가 빈 채 닫힘"
    e.skipped = {
        "soma_p": "팔이 닿지 않는 곳에 있음",
        "soma_a": "전달 칸(사람에게 준 조각)",  # 일부러 둔 것 — 말하지 않음
    }
    e.end("done")
    words = e.report(_name, lambda s: f"칸 {s[1:]}")
    assert "T 조각 · L 조각을 칸 3 · 칸 5에 넣었어요" in words
    assert "V 조각은 넣지 못했어요 (집게가 빈 채 닫힘)" in words
    assert "P 조각은 그대로 뒀어요 (팔이 닿지 않는 곳에 있음)" in words
    assert "A 조각" not in words


@pytest.mark.parametrize(
    ("why", "lead"), [("expired", "10분이 지나서"), ("stopped", "멈춤으로"), ("held", "쥔 채")]
)
def test_report_says_why_it_ended_early(why, lead):
    e = er.Errand(0.0, er.ERRAND_TTL_S, 1)
    e.end(why)
    words = e.report(_name, str)
    assert lead in words
