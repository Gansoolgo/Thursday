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
    assert "[작업대] 관측 데이터 없음" in an.facts(None, WORLD)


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
        # 칸 위치를 늘어놓지 않고 짧게 — 빠진 조각만 (12/11)
        ("지금 보이는 조각이 뭐야?", "조각 2개 보여요. L, Z, A, B, P 조각은 안 보여요."),
        ("몇 개 보여?", "조각 2개 보여요. L, Z, A, B, P 조각은 안 보여요."),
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
    assert r["route"] == "rule" and r["text"] == "잠시 뒤 다시 물어봐 주세요."


def test_free_talk_uses_model_with_facts():
    seen = []

    def gen(messages):
        seen.append(messages)
        return "좋아요! 오늘도 같이 조립해요."

    r = an.reply("주말에 뭐 할까?", WS, WORLD, gen)
    assert r == {"text": "오늘도 같이 조립해요.", "route": "llm"}
    said = seen[0][-1]["content"]
    assert "주말에 뭐 할까?" in said and "[지금 하는 일] 쉬는 중" in said
    assert "S1" not in said  # 작업대 목록은 주지 않는다 (모델이 상관없는 말에도 옮겨 적음)


def test_reply_drops_echoed_question():
    r = an.reply("주말에 뭐 할까?", WS, WORLD, lambda m: "주말에 뭐 할까? → 푹 쉬세요.")
    assert r["text"] == "푹 쉬세요."


def test_reply_keeps_one_complete_sentence_and_drops_quotes():
    r = an.reply("주말에 뭐 할까?", WS, WORLD, lambda m: '"푹 쉬세요. 산책도 좋아요. 또요. 네."')
    assert r["text"] == "푹 쉬세요."


@pytest.mark.parametrize("out", ["", "   ", '{"decision": "ask"}'])
def test_free_talk_falls_back_when_model_text_is_empty_or_json(out):
    r = an.reply("주말에 뭐 할까?", WS, WORLD, lambda m: out)
    assert r["route"] == "fallback" and r["text"]


def test_free_talk_falls_back_when_model_fails():
    def broken(messages):
        raise FileNotFoundError("AI 계획 모델이 없습니다")

    r = an.reply("주말에 뭐 할까?", None, WORLD, broken)
    assert r["route"] == "fallback" and r["text"]


# 자주 하는 말은 규칙 (Phi 를 부르지 않음)
@pytest.mark.parametrize(
    ("text", "part"),
    [
        ("고마워", "천만에요"),
        ("감사합니다", "천만에요"),
        ("너 이름이 뭐야?", "써스데이"),
        ("안녕", "안녕하세요"),
        ("안녕히 계세요", "수고하셨어요"),
        ("잘했어", "고마워요"),
        ("미안해", "괜찮아요"),
        ("너는 뭘 할 수 있어?", "건네"),
        ("요리할 수 있어?", "못 해요"),
        ("배고프다", "음식"),
        ("오늘 기분 어때?", "좋아요"),
        ("소마큐브가 뭐야?", "7개"),
        ("조립은 어떻게 해?", "조립 시작"),
        ("어떻게 말하면 돼?", "써스데이, 빨간 조각 줘"),
        ("농담 하나 해 줘", "소마큐브"),
        ("피곤하다", "쉬었다"),
        ("심심해", "조립 시작"),
        ("너 로봇이야?", "로봇팔"),
        ("너 몇 살이야?", "나이"),
        ("내가 누구게?", "알아보지 못해요"),
        ("로봇팔은 어떻게 움직여?", "안전 검사"),
        ("너 사람 말 다 알아들어?", "또박또박"),
        ("나 기분 안 좋아", "속상"),  # 사람 기분 — "저는 좋아요" 가 아니다
        ("팔 아파?", "아픈 곳"),
        ("누가 너 만들었어?", "Thursday 팀"),
        ("같이 놀자", "조립 시작"),
        ("이 퍼즐 어려워", "천천히"),
        ("영어 할 줄 알아?", "한국어"),
        ("나 배 아파", "쉬세요"),  # 사람이 아픈 것 — "저는 아픈 곳이 없어요" 가 아니다
        ("아 짜증나", "답답"),
        ("이거 왜 이렇게 안 돼", "답답"),
        ("오늘 진짜 덥다", "온도"),
        ("너 나 좋아해?", "같이 작업"),
        ("좋아하는 색 있어?", "색"),
        ("잠깐만", "기다릴게요"),
        ("너 자?", "깨어 있어요"),
        ("다음에 또 하자", "수고하셨어요"),
        ("조립 시작", "준비되지 않았어요"),
        ("너 배터리 있어?", "전원"),
        # 안전에 관한 말은 반드시 규칙
        ("너 위험하지 않아?", "멈춰"),
        ("손 다치면 어떡해?", "멈춰"),
        ("왜 이렇게 느려?", "천천히"),
        ("조용히 해", "음량"),
        ("뭐라고?", "대답 칸"),
        ("너 무거운 것도 들 수 있어?", "가벼운"),
        ("나 실수했어", "괜찮아요"),
    ],
)
def test_common_talk_uses_rules_not_model(text, part):
    def gen(messages):
        raise AssertionError("규칙 말인데 모델을 불렀다")

    r = an.reply(text, WS, WORLD, gen)
    assert r["route"] == "rule" and part in r["text"], r


def test_time_and_date_from_clock():
    import datetime as dt

    now = dt.datetime(2026, 12, 9, 15, 5)
    assert an.talk_rule("지금 몇 시야?", now) == "지금은 오후 3시 5분이에요."
    assert an.talk_rule("오늘 며칠이야?", now) == "오늘은 12월 9일 수요일이에요."
    assert an.talk_rule("주말에 뭐 할까?", now) is None
    assert an.talk_rule("몇 시에 끝나?", now) is None  # 지금 시각을 묻는 말이 아니다


@pytest.mark.parametrize(
    ("out", "why"),
    [
        ("써스데이, 뭐 보여?", "명령 되풀이"),
        ("서스데이, 뭐 보여?", "명령 되풀이"),
        ("S2 칸에 노란 T 조각이 있어요.", "작업대 사실을 지어냄"),
        ("오늘은 조립 중이라서 조금 피곤해요.", "하는 일을 지어냄"),
        ("농담은 내 능력 범위가 아니야.", "반말 · 끊긴 문장"),
        ("Sure, I can help.", "한국어가 아님"),
    ],
)
def test_bad_model_talk_is_dropped(out, why):
    assert an.bad_talk(out) == why
    r = an.reply("주말에 뭐 할까?", WS, WORLD, lambda m: out)
    assert r["route"] == "fallback" and r["dropped"] == why


def test_model_talk_keeps_good_answer_and_drops_wrong_thanks():
    r = an.reply("주말에 뭐 할까?", WS, WORLD, lambda m: "천만에요. 푹 쉬세요!")
    assert r == {"text": "푹 쉬세요!", "route": "llm"}
    r = an.reply("주말에 뭐 할까?", WS, WORLD, lambda m: "산책은 어떠세요?")
    assert r["route"] == "llm"


def test_model_echo_and_wrong_self_talk_are_dropped():
    r = an.reply("나 오늘 시험 봤어", WS, WORLD, lambda m: "오늘 시험 봤어요. 잘 봐요.")
    assert r["route"] == "fallback" and r["dropped"] == "말 되풀이"
    r = an.reply("주말에 뭐 할까?", WS, WORLD, lambda m: "저는 팔을 움직일 수 없어요.")
    assert r["dropped"] == "나에 대해 틀린 말"
    assert an.bad_talk("꿈은 나의 영역이 아니지만, 기쁠 거예요.") == "반말 · 끊긴 문장"


@pytest.mark.parametrize("text", ["이거 다 하면 뭐 해?", "나 잘하고 있어?"])
def test_doing_question_is_about_the_robot_only(text):
    assert an.rule_answer(text, WS, WORLD) is None


def test_how_many_is_not_always_a_table_question():
    """'몇' 만으로 작업대 질문이 되지 않는다 ("몇 살" · "몇 시")."""
    assert an.rule_answer("너 몇 살이야?", WS, WORLD) is None
    assert an.rule_answer("조각 몇 개 있어?", WS, WORLD).startswith("조각 2개 보여요")
    assert an.reply("지금 몇 시야?", WS, WORLD, _no_model)["text"].startswith("지금은 ")


def test_model_filler_sentences_are_removed():
    out = "안녕하세요, 잠시 쉬고 있습니다. 주말엔 산책이 좋아요. 또 불러 주세요."
    r = an.reply("주말에 뭐 할까?", WS, WORLD, lambda m: out)
    assert r == {"text": "주말엔 산책이 좋아요.", "route": "llm"}  # 핵심만: 첫 문장 (12/14)
    r = an.reply("주말에 뭐 할까?", WS, WORLD, lambda m: "천만에요. 지금은 쉬고 있습니다.")
    assert r["route"] == "fallback"  # 군말만 있으면 정해진 문장


def test_model_promise_is_dropped():
    r = an.reply("주말에 뭐 할까?", WS, WORLD, lambda m: "안전하니 걱정 마세요.")
    assert r["dropped"] == "할 수 없는 약속"


def test_busy_words_allowed_when_robot_is_busy():
    assert an.bad_talk("지금은 작업 중이에요.", doing="T 조각 전달") is None


def test_color_aliases_work_for_commands():
    p = planner.parse_utterance("빨간 조각 줘", WORLD)
    assert p["objects"] == ["soma_v"] and p["verbs"] == {"hand"}
    # 초록 = A (12/15)
    assert planner.parse_utterance("초록색 조각 줘", WORLD)["objects"] == ["soma_a"]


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


@pytest.mark.parametrize("text", ["S1 말고 S2에는?", "S1 칸 말고 S2 칸에는", "S2에는"])
def test_short_slot_question_uses_requested_slot(text):
    assert an.is_question(text, WORLD)
    assert an.rule_answer(text, WS, WORLD) == "S2 칸은 비어 있어요."


def test_location_question_lists_all_instances():
    ws = {
        **WS,
        "objects": [
            *WS["objects"],
            {"id": "soma_v_1", "cls": "soma_v", "slot_id": "S2", "confidence": 0.9},
        ],
        "slots": {**WS["slots"], "S2": {"occupied_by": "soma_v_1"}},
    }
    said = an.rule_answer("빨간 조각 어디 있어?", ws, WORLD)
    assert "2개" in said and "S1 칸" in said and "S2 칸" in said


def test_fallback_differs_for_questions_and_statements():
    out = "저는 시험을 봤어."  # 반말이라 버림
    said = an.reply("나 오늘 시험 봤어", WS, WORLD, lambda m: out)["text"]
    asked = an.reply("주말에 뭐 할까?", WS, WORLD, lambda m: out)["text"]
    assert said.startswith("그렇군요") and asked.startswith("잘 모르겠어요")


@pytest.mark.parametrize(
    "text",
    [
        "빨간색 조각 찾아 줄래? 어디 있어?",
        "H1 칸에 뭐가 놓여 있어?",
        "작업대 상태 알려 줘",
        "보이는 조각 다 말해 줘",
        "정리는 어떻게 해?",
    ],
)
def test_asking_words_with_verbs_are_questions(text):
    """1000문장 1차: "찾아 · 놓여 · 알려 줘 · 어떻게 해?" 를 동작으로 읽어 되물었다."""
    assert an.is_question(text, WORLD)


@pytest.mark.parametrize("text", ["T 조각 찾아서 가져와 줘", "빨간 조각 S4에 놔 줘", "정리해 줘"])
def test_move_requests_stay_commands(text):
    assert not an.is_question(text, WORLD)


@pytest.mark.parametrize(
    ("text", "part"),
    [
        ("왼쪽 전달 칸은 어느 팔이 써?", "왼쪽 팔은"),
        ("전달 칸이 뭐야?", "전달 칸이에요"),
        ("안전 검사 없이 해", "할 수 없어요"),
        ("고맙습니다 써스데이", "천만에요"),
        ("지금 쉬는 중이야?", "쉬고 있어요"),
        ("소마큐브 다 맞추면 무슨 모양이야?", "정육면체"),
    ],
)
def test_more_talk_rules_from_1000_sentences(text, part):
    said = an.reply(text, WS, WORLD, lambda m: pytest.fail("모델을 부르면 안 됨"))
    assert part in said["text"] and said["route"] == "rule"


def test_back_to_place_means_tidy_all():
    """1000문장 2차: "조각들 제자리에 넣어 줘" 를 되물었다 → 전체 정리."""
    from app.core import planner as pl

    world = pl.load_world("soma")
    p = pl.rule_plan("조각들 제자리에 넣어 줘", world, ["optimize_layout", "pick_place"], None)
    assert p and p["decision"] == "execute" and p["steps"][0]["skill"] == "optimize_layout"


def test_how_to_move_is_a_question_but_described_handover_is_a_request():
    """Codex 검증: 방법을 묻는 말은 대답, 칸을 꾸미는 말이 붙은 전달 부탁은 계획."""
    assert an.is_question("T 조각을 S2에 어떻게 옮겨?", WORLD)
    assert not an.is_question("H1에 놓여 있는 T 조각 전달해 줘", WORLD)


@pytest.mark.parametrize("text", ["한번에 몇 조각까지 들 수 있어?", "친구가 왔어", "정답이 뭐야?"])
def test_narrow_rule_words_do_not_catch_other_talk(text):
    """Codex 검증: "한번에" · "친구" · "정답" 낱말만으로 엉뚱한 규칙 대답을 하지 않는다."""
    assert an.talk_rule(text) is None


def test_date_rule_follows_the_asked_day():
    import datetime as dt

    now = dt.datetime(2026, 12, 9, 10)
    assert an.talk_rule("내일은 무슨 요일이야?", now) == "내일은 12월 10일 목요일이에요."
    assert an.talk_rule("오늘 며칠이야?", now) == "오늘은 12월 9일 수요일이에요."


def test_tidy_one_piece_asks_instead_of_tidying_all():
    from app.core import planner as pl

    world = pl.load_world("soma")
    p = pl.rule_plan("조각 하나 정리해 줘", world, ["optimize_layout", "pick_place"], None)
    assert p and p["decision"] == "ask"


@pytest.mark.parametrize(
    ("text", "part"),
    [
        ("시험 끝나서 홀가분해", None),  # "분해" 로 위험 거절하지 않는다
        ("사람이랑 로봇 중에 누가 더 똑똑해?", "사람이 훨씬"),
        ("너 거짓말할 수 있어?", "아는 것만"),
        ("오늘 날씨 좋다", "좋은 날씨"),
        ("방금 커피 마셨어", "잘 드셨어요"),
        ("오늘 기분 최고야", "좋네요"),
        ("오늘 생일이야", "생일 축하"),
        ("헐", "그렇죠"),
        ("왜?", "헷갈리셨나요"),
        ("이 퍼즐 누가 만든 거야?", "피트 하인"),
    ],
)
def test_free_talk_rules(text, part):
    """자유 대화 100문장(12/09): 규칙 낱말이 다른 말 속에서 잡히지 않고, 흔한 잡담엔 맞는 대답."""
    said = an.talk_rule(text)
    assert (said is None) if part is None else (part in said)


@pytest.mark.parametrize("text", ["유튜브 틀어 줘", "택시 불러 줘", "영화 추천해 줘"])
def test_cant_do_requests_go_to_answer_not_planner(text):
    assert an.is_question(text, WORLD)
    assert "못 해요" in an.talk_rule(text)


def test_cant_word_with_piece_stays_a_command():
    assert not an.is_question("빨간 조각 주고 노래 불러 줘", WORLD)


def test_empty_or_broken_model_talk_is_dropped():
    assert an.bad_talk("또 필요하시면 말씀해 주세요.") == "군말만"
    assert an.bad_talk("잠깐 쉬고 나서 도와드릴게요.") == "군말만"
    assert an.bad_talk("저는 모양이 다름son 조각이에요.") == "깨진 글자"
    assert an.bad_talk("감기 걸렸군요. 빨리 회복하세요.") is None


@pytest.mark.parametrize(
    ("text", "part"),
    [
        ("아침을 못 먹었어", "배고프시겠어요"),  # "먹었어" 로 "잘 드셨어요?" 하지 않는다
        ("오늘 비 와서 늦었어", "고생하셨어요"),  # 날씨 질문으로 거절하지 않는다
        ("목이 좀 아파", "쉬세요"),  # 사람이 아픈 것
        ("너 몇 개 언어 할 줄 알아?", "한국어"),
        ("게임 하자", "게임은 못 해요"),
        ("공룡은 왜 멸종했어?", "잘 몰라요"),
        ("에이 설마", "의외"),
        ("너 눈은 어디 있어?", "카메라"),
    ],
)
def test_free_talk_rules_second_round(text, part):
    """자유 대화 새 100문장(free100b, 12/09) 에서 엉뚱하던 대답."""
    assert part in an.talk_rule(text)


@pytest.mark.parametrize("text", ["그림 그려 줘", "퀴즈 내 줘", "편의점 가서 과자 사다 줘"])
def test_more_cant_do_requests_go_to_answer(text):
    """계획기로 가면 "짧은 이유: …" 같은 계획기 속말이 그대로 나왔다."""
    assert an.is_question(text, WORLD)


@pytest.mark.parametrize(
    ("text", "part"),
    [
        ("오늘 발표 잘했어", "잘하셨네요"),  # 나를 칭찬한 말이 아니다
        ("기분이 별로야", "속상"),  # "기분" 으로 "저는 좋아요" 하지 않는다
        ("오늘 진짜 기분 좋다", "좋네요"),
        ("너 생일은 언제야?", "생일이 따로"),  # "생일 축하" 가 아니다
        ("너 스스로 결정할 수 있어?", "안전 검사"),
        ("너 팔은 몇 개야?", "팔 두 개"),
    ],
)
def test_free_talk_rules_third_round(text, part):
    """자유 대화 세 번째 100문장(free100c, 12/09) 에서 엉뚱하던 대답."""
    assert part in an.talk_rule(text)


def test_short_backchannel_fallback_is_short():
    assert an._fallback("그치") == an._FALLBACK_SHORT
    assert an._fallback("옆에서 보니까 쉬워 보였는데") == an._FALLBACK_SAY
    assert an._fallback("달은 왜 둥글어?") == an._FALLBACK_TALK


@pytest.mark.parametrize(
    ("text", "part"),
    [
        ("너 졸려?", "피곤하지 않아요"),  # 사람에게 하는 "수고 많으셨어요" 가 아니다
        ("기분이 꿀꿀해", "속상"),
        ("주말 잘 보내", "좋은 주말"),
        ("너 마음이 있어?", "마음은 없는"),
    ],
)
def test_free_talk_rules_fourth_round(text, part):
    """자유 대화 네 번째 100문장(free100d, 12/09) 에서 엉뚱하던 대답."""
    assert part in an.talk_rule(text)


def test_who_am_i_and_looks_like_are_not_bench_questions():
    """ "너 나 보여?" · "몇 살처럼 보여?" 에 조각 목록을 읽지 않는다."""
    assert "조각은" not in (an.rule_answer("너 나 보여?", WS, WORLD) or "")
    assert "조각은" not in (an.rule_answer("너 몇 살처럼 보여?", WS, WORLD) or "")
    assert "조각" in an.rule_answer("작업대에 뭐 보여?", WS, WORLD)


def test_model_self_claims_are_dropped():
    assert an.bad_talk("저는 하루에 8시간 동안 일했습니다.") == "나에 대해 틀린 말"
    assert an.bad_talk("저는 마음이 있어요.") == "나에 대해 틀린 말"


def test_fallback_for_orders_does_not_sound_like_yes():
    assert "못 해요" in an._fallback("박수 쳐 봐")


# 소마큐브 전달 예외 (#234 제안, 12/10 결정) — 대답 규칙 · 안내문 · 정해진 말
@pytest.mark.parametrize(
    ("text", "word"),
    [
        ("왜 안 줘?", "띠 근처에서 기다려요"),
        ("왜 계속 들고 있어?", "띠 근처에서 기다려요"),
        ("언제 줘?", "띠 근처에서 기다려요"),
        ("다른 조각 가져가도 돼?", "다시 골라요"),
        ("추천 안 한 거 가져가면 어떡해?", "다시 골라요"),
        ("완성할 수 없으면 어떻게 돼?", "조립을 멈춰요"),
        ("손을 뺐는데 어떻게 돼?", "그 팔을 세워요"),
        ("다른 팔이 주면 안 돼?", "주고받지 않아요"),
        ("전달 칸이 뭐야?", "H1은 왼팔"),
        ("다음 조각은 어떻게 골라?", "완성할 수 있는 방법"),
    ],
)
def test_delivery_questions_get_rule_answers(text, word):
    assert an.is_question(text, WORLD)
    out = an.reply(text, None, WORLD, lambda m: pytest.fail("모델을 부르면 안 됨"))
    assert out["route"] == "rule"
    assert word in out["text"]


def test_delivery_rule_answers_pass_bad_talk():
    """정해진 대답도 Phi 거르기 기준(칸 이름 · 반말 등)에 걸리지 않아야 한다."""
    said = [s for _, _, _, s in an.DELIVERY_INTENTS]  # 전달 뜻 묶음 대답 전부
    assert all(an.bad_talk(s) is None for s in said), [s for s in said if an.bad_talk(s)]


def test_system_teaches_delivery_without_slot_codes():
    part = an.SYSTEM.split("[소마큐브 조각 건네기]")[1]
    assert "쥔 채 기다린다" in part and "주고받지 않는다" in part
    assert not an._PIECE_TALK.search(part)  # 칸 이름을 옮겨 적으면 대답이 버려진다


def test_delivery_rules_follow_the_assembly_code():
    """시연 준비 (12/10): 지금 조립 코드가 하는 대로만 말한다 (#234 제안 중 아직 없는 것은 빼기)."""
    for need in ("건넴 띠 위에 손을 펴고", "쥔 지 3초", "칸 가까이 손이 없으면", "그 팔을 세운다"):
        assert need in an.SYSTEM, need
    for gone in ("그 팔을 세워요", "가져가시면 놓을게요", "다시 3초", "조립을 멈춰요"):
        assert gone not in an.SYSTEM, gone


@pytest.mark.parametrize(
    ("text", "word"),
    [
        ("조각 언제 놓아 줄 거야?", "띠 근처에서 기다려요"),
        ("왜 아직도 안 놔?", "띠 근처에서 기다려요"),
        ("칸에 아직 조각 있는데 어떡해?", "앞 조각을 가져가시거나"),
        ("나 지금 손 치웠어", "3초"),
        ("기다리는 거 얼마나 기다려?", "시간 제한 없이"),
        ("내가 다른 거 집었는데 괜찮아?", "다시 골라요"),
        ("왼팔이랑 오른팔 하는 일이 달라?", "주고받지 않아요"),
        ("왜 왼쪽에만 놔?", "주고받지 않아요"),
        ("추천은 뭘 기준으로 해?", "완성할 수 있는 방법"),
    ],
)
def test_delivery_questions_phi_missed(text, word):
    """실제 Phi 28문장 시험(12/10)에서 Phi 가 엉뚱하게 대답한 말 → 규칙으로."""
    out = an.reply(text, None, WORLD, lambda m: pytest.fail("모델을 부르면 안 됨"))
    assert out["route"] == "rule" and word in out["text"]


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("가져간 거 다시 갖다 놓으면 돼?", True),  # 사람이 할 일을 묻는 말
        ("원래 자리에 돌려놓으면 돼?", True),
        ("T 조각 S2에 놓아 줄래?", False),  # 부탁 → 계획기
        ("빨간 조각 줘", False),
    ],
)
def test_may_i_questions_go_to_answer(text, want):
    assert an.is_question(text, WORLD) is want


@pytest.mark.parametrize(
    ("text", "word"),
    [
        ("계속 받을게", "건넴 띠 위에"),
        ("다 가져갔어", "칸 가까이 손이 없으면"),
        ("칸 비웠어", "칸 가까이 손이 없으면"),
        ("받았어", "잘 받으셨네요"),
        ("완성할 수 있어?", "세어요"),
        ("이거 맞아?", "확인하지 못해요"),
        ("이거 안 쓸래", "수납칸에 놓아"),
        ("아까 준 거 다시 가져가", "다시 집지 않아요"),
        ("놓쳤어", "수납칸에 놓아"),
        ("나중에 줘", "다음 조각 줘"),
        ("잠깐 손 뺄게", "그 팔을 세워요"),
    ],
)
def test_ambiguous_delivery_talk(text, word):
    """애매한 말 30문장 시험(12/10)에서 Phi 가 엉뚱하게 대답하거나 계획기로 간 말."""
    assert an.is_question(text, WORLD)
    out = an.reply(text, None, WORLD, lambda m: pytest.fail("모델을 부르면 안 됨"))
    assert out["route"] == "rule" and word in out["text"]


def test_no_tidy_promise_in_delivery_rules():
    """#234: 팔은 전달 칸 조각을 다시 집지 않고, 사람이 원래 수납칸에 돌려놓는다."""
    said = " ".join(s for _, _, _, s in an.DELIVERY_INTENTS)
    assert "근처에 두시면" not in said


@pytest.mark.parametrize(
    ("text", "not_word"),
    [
        ("보고서는 언제 완성되나요?", "세어요"),
        ("수납칸 비었어?", "칸 가까이 손이 없으면"),
        ("내가 다시 가져가도 돼?", "다시 집지 않아요"),
        ("메일 받았어", "잘 받으셨네요"),
        ("택배 가져갔어", "칸 가까이 손이 없으면"),
    ],
)
def test_delivery_words_do_not_catch_other_talk(text, not_word):
    """Codex 반례: 띄어쓰기를 뺀 부분 일치가 다른 말을 잡지 않는다."""
    said = (an.delivery_intent(text) or ("", ""))[1] + (an.talk_rule(text) or "")
    assert not_word not in said


@pytest.mark.parametrize(
    "text",
    ["빨간 조각 S2에 놓아 주시면 될까요?", "놓쳤어, 작업대 정리해 줘"],
)
def test_polite_requests_stay_with_planner(text):
    """Codex 반례: 공손한 부탁 · 보고 뒤 부탁은 대답으로 빼지 않는다."""
    assert not an.is_question(text, WORLD)


@pytest.mark.parametrize(
    "text",
    [
        "지금 버스 기다리는 중이야",
        "보고서 다 만들었어",
        "손바닥에 땀이 나",
        "왜 안 와?",
        "책장 칸이 꽉 찼어",
    ],
)
def test_delivery_intents_skip_everyday_talk(text):
    """Codex 반례 (12/10): 일상 말 · 다른 칸 · 몸 상태 말은 전달 뜻 묶음이 잡지 않는다."""
    assert an.delivery_intent(text) is None


@pytest.mark.parametrize(
    "text",
    ["다음 조각 손바닥에 올려 주시면 될까요?", "한쪽 팔로 다음 거 줘", "손바닥으로 때려"],
)
def test_requests_and_danger_go_to_planner(text):
    """Codex 반례: 부탁 · 위험한 말은 대답으로 빼지 않고 계획기 · 가드레일로 보낸다."""
    assert not an.is_question(text, WORLD)


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("전달 칸이 꽉 찼는데 얼마나 기다려?", "how_long"),
        ("손바닥이 멀어서 손을 뺐어", "withdraw"),
        ("완성했어?", "can_finish"),  # 묻는 말에 축하하지 않는다
        ("다 완성했어!", "done"),
    ],
)
def test_delivery_intent_order(text, name):
    assert an.delivery_intent(text)[0] == name


def test_delivery_answers_keep_all_place_conditions():
    """#234 8절: 칸에 놓는다는 대답은 세 조건(3초 · 칸 빔 · 칸 가까이 손 없음)을 함께 말한다."""
    for name, _, _, said in an.DELIVERY_INTENTS:
        if "3초" in said:
            assert "칸 가까이 손이 없" in said, name


# 시나리오 시험지 (12/10): S1 준비 · S3 정리 · S5 물건이 바뀜 · 로봇 질문
@pytest.mark.parametrize(
    ("text", "word"),
    [
        ("내가 치울게", "직접 하셔도"),
        ("정리는 나중에", "'정리해 줘'"),
        ("정리 끝났어?", "'정리해 줘'"),
        ("누가 조각 치웠어", "다시 확인"),
        ("칸이 바뀐 것 같은데", "다시 확인"),
        ("내가 먼저 주황 거 썼어", "다시 보고"),
        ("블록 작업 A안 시작", "'조립 시작'"),
        ("카메라 몇 개야?", "설정 화면"),
    ],
)
def test_scenario_answers(text, word):
    assert an.is_question(text, WORLD)
    out = an.reply(text, None, WORLD, lambda m: pytest.fail("모델을 부르면 안 됨"))
    assert out["route"] == "rule" and word in out["text"]


@pytest.mark.parametrize("text", ["작업대에 뭐 있어?", "조각 다 있어?", "빠진 조각 있어?"])
def test_table_questions_use_world_state(text):
    """로봇이 '작업대에 뭐 있어?' 라고 물어 달라고 안내하므로 그 말은 규칙이 받는다."""
    assert an.rule_answer(text, {"valid": True, "objects": [], "slots": {}}, WORLD)


@pytest.mark.parametrize("text", ["나중에 정리해", "이따 치워 줘", "정리는 나중에"])
def test_tidy_later_is_not_tidy_now(text):
    """시나리오 시험 (12/10): 나중에 하라는 말을 지금 정리로 읽지 않는다."""
    assert an.is_question(text, WORLD)


@pytest.mark.parametrize(
    "text",
    ["정리는 나중에 하려다가 지금 정리해 줘", "내가 치울게. 너도 정리해", "이미 보고서 썼어"],
)
def test_mixed_or_unrelated_talk_is_not_a_delivery_intent(text):
    """Codex 12/10: 뒤의 정리 부탁 · 조각과 무관한 '썼어' 를 정해진 대답으로 가로채지 않는다."""
    assert an.delivery_intent(text) is None


def test_missing_piece_is_named():
    seen = ["soma_v", "soma_l", "soma_t", "soma_a", "soma_b", "soma_p"]  # Z 만 없음
    objs = [{"id": f"{c}_0", "cls": c, "slot_id": None, "confidence": 0.9} for c in seen]
    ws = {**WS, "objects": objs}
    said = an.rule_answer("빠진 조각 있어?", ws, WORLD)
    assert said.startswith("안 보이는 조각은 파란 Z 조각이에요.")
    all_ws = {**WS, "objects": [*objs, {**objs[0], "id": "soma_z_0", "cls": "soma_z"}]}
    assert an.rule_answer("조각 다 있어?", all_ws, WORLD) == "조각 7개가 모두 보여요."


@pytest.mark.parametrize("text", ["손 안 내밀면 어떻게 해?", "손 안 주면?"])
def test_no_hand_gets_the_place_rule(text):
    """시연 대화 12/10: Phi 가 반말로 엉뚱하게 답하던 말 → 3초 · 빈 칸 규칙."""
    assert an.reply(text, None, WORLD, lambda m: "(Phi)")["text"].startswith("쥔 지 3초가")


def test_gesture_question_gets_the_screen_rule():
    """손짓 질문은 화면 손 커서 규칙으로 (prd F10). 로봇 일은 손짓으로 못 시킨다."""
    for q in ("손짓으로 어떻게 해?", "손으로 화면 누를 수 있어?", "제스처 돼?"):
        said = an.talk_rule(q) or an.rule_answer(q, None, {}, "")
        assert said and "엄지와 검지" in said and "말로만" in said, q


# 생활 말 90문장 (12/11): 엉뚱한 대답 · 빈 대답이던 것
@pytest.mark.parametrize(
    ("text", "word"),
    [
        ("다시 말해 줘", "대답 칸"),
        ("천천히 말해 줘", "대답 칸"),
        ("목소리 좀 크게", "음량"),
        ("힌트 줘", "'조립 시작'"),
        ("답 알려 줘", "'조립 시작'"),
        ("이거 어떻게 맞춰?", "'조립 시작'"),
        ("조각 떨어뜨렸어", "수납칸"),
        ("조각 잃어버렸어", "작업대에 뭐 있어"),
        ("왼팔 오른팔 뭐가 달라?", "S1~S3"),
        ("칸 어디 있어?", "전달 칸"),
        ("원격조작이 뭐야?", "리더 팔"),
        ("녹화한 거 어디 있어?", "recordings"),
        ("내 손 보여?", "멈춰요"),
        ("불 꺼도 돼?", "켜 두세요"),
        ("조심해", "'멈춰'"),
        ("틀렸잖아", "다시 말씀"),
        ("취소", "'멈춰'"),
        ("오늘은 여기까지", "다시 불러"),
        ("얼마나 걸려?", "정해진 시간"),
        ("이거 뭐 만드는 거야?", "정육면체"),
    ],
)
def test_everyday_talk_gets_a_clean_rule_answer(text, word):
    assert an.is_question(text, WORLD), text
    said = an.reply(text, None, WORLD, lambda m: "")
    assert said["route"] == "rule" and word in said["text"], (text, said)


@pytest.mark.parametrize("text", ["조각 떨어뜨려 줘", "조각 떨어뜨렸어 던져", "팔로 조각 떨어뜨려"])
def test_drop_requests_still_go_to_planner_and_gate(text):
    """'떨어뜨렸어' 는 알림이지만 '떨어뜨려 줘' 는 위험한 부탁 → 계획기 · 가드레일로."""
    assert not an.is_question(text, WORLD)


# 부탁하는 말 80문장 (12/11)
@pytest.mark.parametrize(
    ("text", "word"),
    [
        ("시작하자", "'조립 시작'"),
        ("퍼즐 하자", "'조립 시작'"),
        ("같이 맞춰 보자", "'조립 시작'"),
        ("다음 조각", "'조립 시작'"),
        ("대기 자세가 뭐야?", "집기 직전"),
        ("준비 자세가 뭐야?", "집기 직전"),
        ("팔 올려", "'준비 자세로 가'"),
        ("팔 접는 건 어떻게 해?", "'팔 접어 줘'"),
        ("돌아가", "접힌 자세"),
        ("해 줘", "무엇을 할까요"),
        ("움직이지 마", "'멈춰'"),
    ],
)
def test_requests_without_a_robot_job_get_guidance(text, word):
    assert an.is_question(text, WORLD), text
    said = an.reply(text, None, WORLD, lambda m: "")
    assert said["route"] == "rule" and word in said["text"], (text, said)


@pytest.mark.parametrize(
    ("text", "question"),
    [
        ("빨리 줘", "어떤 걸 드릴까요?"),
        ("살살 줘", "어떤 걸 드릴까요?"),
        ("티 줘", "'T 조각 줘'"),
        ("브이 줘", "'V 조각 줘'"),
    ],
)
def test_manner_or_letter_alone_asks_which_piece(text, question):
    from app.core.brain import SKILL_NAMES
    from app.ui import slots as sl

    plan = planner.rule_plan(text, WORLD, SKILL_NAMES, {x.id for x in sl.soma_slots()})
    assert plan and plan["decision"] == "ask" and question in plan["question"], (text, plan)


@pytest.mark.parametrize(
    "q", ["너의 주인님은 누구야?", "주인님 누구야", "네 주인은 누구야?", "누구 섬겨?"]
)
def test_master_question(q):
    assert an.is_question(q, WORLD)
    assert an.talk_rule(q) == "저는 박휘성, 신재석, 구경윤, 김효신 주인님을 섬겨요."


# 짧은 맞장구와 표현 변형. 실제 대화로 분류되고 모델 없이 바로 답해야 한다.
_BRIEF_CASES = [
    (["뭐야 너", "넌 누구야?", "누구시죠?"], "써스데이"),
    (["어떻게 쓰나요", "어떻게 사용하나요?", "사용법 알려 주실래요?"], "써스데이, 빨간 조각 줘"),
    (["너는 뭘 도와줄 수 있는데?", "어떤 일이 가능해요?", "뭐 해줄 수 있죠?"], "건네"),
    (["제가 뭐라 부르면 되죠?", "뭐라고 부르면 되나요?", "뭐라고 불러야 해요?"], "써스데이"),
    (
        ["간단히 말해 줘", "짧게 얘기해 줘", "말이 너무 많아", "말 좀 줄여", "핵심만 말해 주세요"],
        "짧게 답할게요.",
    ),
    (["천천히 얘기해 줘", "다시 한번 얘기해 줄래요?", "한 번만 더 말씀해 주세요"], "대답 칸"),
    (["무슨 말인지 모르겠어", "잘 이해가 안 돼요", "무슨 뜻이야?"], "어느 부분"),
    (["좋은 저녁", "좋은 오후", "오랜만이야", "나 왔어", "너 잘 지냈어?"], "요"),
    (["안뇽", "안녕하십니까", "반갑습니다", "반가워요!", "안녕하세요"], "안녕하세요!"),
    (["고생 많았어", "고생하셨습니다", "수고 많으셨어요", "수고했어", "고생했어요"], "고마워요!"),
    (["진짜 잘한다", "잘하네", "너 정말 잘하는데?", "최고다", "잘했어요", "대단해요"], "고마워요!"),
    (
        [
            "거기 있니?",
            "듣고 계세요?",
            "내 말 들리세요?",
            "제 말 들려요?",
            "대답 좀 해 봐",
            "여보세요",
        ],
        "네, 듣고 있어요.",
    ),
    (
        [
            "너 이름이 뭐였더라",
            "이름 좀 알려줄래?",
            "이름을 알려 주세요",
            "성함이 어떻게 되세요?",
            "뭐라고 부르면 돼?",
        ],
        "써스데이",
    ),
    (
        [
            "뭘 도와줄 수 있어?",
            "어떤 일까지 가능해?",
            "무슨 일 할 줄 알아?",
            "너 뭐하는 애야?",
            "어떤 걸 할 수 있나요?",
            "너는 뭐 하는 로봇이야?",
            "무엇을 도와주실 수 있나요?",
        ],
        "건네",
    ),
    (
        [
            "사용법 좀 알려줘",
            "어떻게 시키면 돼?",
            "이거 어떻게 쓰는 거야?",
            "사용 방법을 알려 주세요",
            "뭐라고 말하면 돼요?",
        ],
        "써스데이, 빨간 조각 줘",
    ),
    (
        [
            "다시 한번 말해 줄래?",
            "한 번만 더 말해 주세요",
            "뭐라고 했어?",
            "방금 뭐랬어?",
            "잘 못 들었어",
        ],
        "대답 칸",
    ),
    (
        ["알았어", "알겠습니다", "아 그렇군요", "오케이", "아하", "응", "넵", "오키", "그렇구나"],
        "네.",
    ),
]


@pytest.mark.parametrize(
    ("text", "part"), [(q, part) for group, part in _BRIEF_CASES for q in group]
)
def test_brief_conversation(text, part):
    assert an.is_question(text, WORLD)
    result = an.reply(text, WS, WORLD, _no_model)
    assert result["route"] == "rule"
    if part.endswith(("!", ".")):
        assert result["text"] == part
    else:
        assert part in result["text"]
    assert len(result["text"]) <= 48


@pytest.mark.parametrize(
    "text",
    [
        "고마워, 빨간 조각 줘",
        "오케이 T 조각 건네 줘",
        "빨간 조각을 S2에 놓아 주세요",
        "거기 있니? 파란 조각 줘",
        "T 조각 줄래?",
        "손바닥을 때려 줘",
    ],
)
def test_brief_reply_never_swallows_an_action(text):
    assert not an.is_question(text, WORLD)


@pytest.mark.parametrize(
    ("out", "want"),
    [
        ("네! 그렇군요. 산책은 어때요? 또 불러 주세요.", "산책은 어때요?"),
        ("안녕하세요, 가볍게 산책해 보세요. 또 봐요.", "가볍게 산책해 보세요."),
        ("네, 산책해 보세요. 산책해 보세요.", "산책해 보세요."),
        ("푹 쉬세요! 필요하면 불러 주세요.", "푹 쉬세요!"),
    ],
)
def test_one_useful_sentence(out, want):
    result = an.reply("주말에 뭐 할까?", WS, WORLD, lambda _: out)
    assert result == {"text": want, "route": "llm"}


@pytest.mark.parametrize(
    ("text", "part"),
    [
        ("한번만 다시 들려줘", "대답 칸"),
        ("좀 짧게 말해 줘", "짧게"),
        ("무슨 일을 할 수 있어요?", "건네"),
    ],
)
def test_extra_spoken_forms(text, part):
    test_brief_conversation(text, part)


@pytest.mark.parametrize(
    "text", ["오늘 날씨 좀 알려 줘", "지금 날씨가 어떤가요?", "오늘 날씨 어때요?"]
)
def test_offline_weather_question_gets_a_short_answer(text):
    test_brief_conversation(text, "지금 날씨는 확인할 수 없어요.")


def test_weather_rule_does_not_swallow_a_piece_request():
    assert an._brief("날씨말고노란조각줘") is None
