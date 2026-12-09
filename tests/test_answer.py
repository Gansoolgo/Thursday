"""질문에 대답하기 (app/core/answer.py, 작업 3.5)."""

import pytest

from app.core import answer as an
from app.core import planner

WORLD = planner.load_world("soma")
WS = {
    "objects": [
        {"id": "soma_v_0", "cls": "soma_v", "slot_id": "S1", "confidence": 0.9},
        {"id": "soma_t_0", "cls": "soma_t", "slot_id": "H1", "confidence": 0.9},
    ],
    "slots": {"S1": {"occupied_by": "soma_v_0"}, "S2": {"occupied_by": None}},
    "robots": {},
    "valid": True,
    "timestamp": 1,
}


@pytest.mark.parametrize(
    "text",
    [
        "지금 보이는 조각이 뭐야?",
        "T 조각 어디 있어?",
        "지금 뭐 하고 있어?",
        "빨간 조각 있어?",
        "S3 칸에 뭐 있어?",
        "고마워",
        "티 조각이 안 보여서 안 주는 거야?",
        "너 이름이 뭐야",
        "배고프다",  # 조각 · 칸 · 동작이 없는 말은 대화
        "농담 하나 해 줘",
    ],
)
def test_questions_and_greetings_go_to_answer(text):
    assert an.is_question(text, WORLD)


@pytest.mark.parametrize(
    "text",
    [
        "T 조각 줘",
        "T 조각 줄래?",  # 질문 모양이어도 부탁이면 계획으로
        "T 조각 좀 가져다 줄 수 있어?",
        "T 조각을 S3 칸에 놔 줘",
        "정리해 줄래?",
        "빨간 조각 줘",
        "T 조각",  # 덜 말한 명령 — 지금처럼 되묻는다
        "",
    ],
)
def test_requests_go_to_planner(text):
    assert not an.is_question(text, WORLD)


def test_dangerous_words_go_to_planner_even_as_question():
    assert not an.is_question("팔 세게 휘둘러 볼래?", WORLD)


def test_facts_name_pieces_with_color_and_slot():
    f = an.facts(WS, WORLD)
    assert "빨간 V 조각 S1 칸" in f and "노란 T 조각 H1 칸" in f
    assert "주황 L 조각" in f.split("[안 보이는 조각]")[1]  # 등록됐지만 안 보임
    assert "S2" in f.split("[빈 칸]")[1]


def test_facts_without_camera_say_so():
    assert "작업대를 아직 못 봤어요" in an.facts(None, WORLD)


def test_facts_include_what_robot_is_doing():
    assert "[지금 하는 일] T 조각 전달" in an.facts(WS, WORLD, doing="T 조각 전달")


def _no_model(messages):
    raise AssertionError("사실 질문은 모델을 부르지 않는다")


@pytest.mark.parametrize(
    "q, said",
    [
        ("빨간 조각 어디 있어?", "빨간 V 조각은 S1 칸에 있어요."),
        ("T 조각 어디 있어?", "노란 T 조각은 H1 칸에 있어요."),
        ("주황 조각 있어?", "주황 L 조각은 지금 안 보여요."),
        ("S2 칸에 뭐 있어?", "S2 칸은 비어 있어요."),
        ("s1 칸에 뭐 있어?", "S1 칸에는 빨간 V 조각이 있어요."),
        (
            "지금 보이는 조각이 뭐야?",
            "지금 보이는 조각은 2개예요: 빨간 V 조각(S1 칸), 노란 T 조각(H1 칸).",
        ),
        ("몇 개 보여?", "지금 보이는 조각은 2개예요: 빨간 V 조각(S1 칸), 노란 T 조각(H1 칸)."),
    ],
)
def test_fact_questions_are_answered_by_rule_without_model(q, said):
    r = an.reply(q, WS, WORLD, _no_model)
    assert r == {"text": said, "route": "rule"}


def test_doing_question_says_what_robot_does():
    assert "쉬고 있어요" in an.reply("뭐 하고 있어?", WS, WORLD, _no_model)["text"]
    r = an.reply("지금 뭐 해?", WS, WORLD, _no_model, doing="T 조각 전달")
    assert "T 조각 전달" in r["text"] and r["route"] == "rule"


def test_fact_question_without_camera_says_so():
    r = an.reply("T 조각 어디 있어?", None, WORLD, _no_model)
    assert r["route"] == "rule" and "아직 못 봤어요" in r["text"]


def test_free_talk_uses_model_with_facts():
    seen = []

    def gen(messages):
        seen.append(messages)
        return "좋아요! 오늘도 같이 조립해요."

    r = an.reply("오늘 기분 어때?", WS, WORLD, gen)
    assert r == {"text": "좋아요! 오늘도 같이 조립해요.", "route": "llm"}
    said = seen[0][-1]["content"]
    assert "오늘 기분 어때?" in said and "[지금 하는 일] 쉬는 중" in said
    assert "S1" not in said  # 작업대 목록은 주지 않는다 (모델이 상관없는 말에도 옮겨 적음)


def test_reply_drops_echoed_question():
    r = an.reply(
        "조립은 어떻게 해?", WS, WORLD, lambda m: "조립은 어떻게 해? → 안내를 보며 맞춰요."
    )
    assert r["text"] == "안내를 보며 맞춰요."


def test_reply_keeps_two_sentences_and_drops_quotes():
    r = an.reply("고마워", WS, WORLD, lambda m: '"천만에요. 또 불러 주세요. 언제든요. 네."')
    assert r["text"] == "천만에요. 또 불러 주세요."


@pytest.mark.parametrize("out", ["", "   ", '{"decision": "ask"}'])
def test_free_talk_falls_back_when_model_text_is_empty_or_json(out):
    r = an.reply("고마워", WS, WORLD, lambda m: out)
    assert r["route"] == "fallback" and r["text"]


def test_free_talk_falls_back_when_model_fails():
    def broken(messages):
        raise FileNotFoundError("AI 계획 모델이 없습니다")

    r = an.reply("너 이름이 뭐야?", None, WORLD, broken)
    assert r["route"] == "fallback" and r["text"]


def test_color_aliases_work_for_commands():
    p = planner.parse_utterance("빨간 조각 줘", WORLD)
    assert p["objects"] == ["soma_v"] and p["verbs"] == {"hand"}
    assert planner.parse_utterance("초록색 조각 줘", WORLD)["objects"] == ["soma_b"]


def test_every_soma_piece_has_a_color():
    pieces = [k for k in WORLD if k.startswith("soma_") and k != "soma_tray"]
    assert len(pieces) == 7
    assert {WORLD[k]["color"] for k in pieces} == set(an.COLOR_NAMES)


def test_color_aliases_do_not_clash_with_other_worlds():
    """안전 검사는 모든 세계의 별명을 함께 읽는다 — "노랑" 이 color_blocks 와 겹치면 안 된다."""
    mine = {a for k, o in WORLD.items() if o.get("color") for a in o["aliases"]}
    for path in planner.WORLDS.glob("*.yaml"):
        if path.stem == "soma":
            continue
        other = planner.load_world(path.stem)
        theirs = {a for o in other.values() for a in (o.get("aliases") or [])}
        assert not mine & theirs, (path.stem, mine & theirs)
