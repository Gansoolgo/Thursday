"""색 블록과 소마큐브 계획 및 화면 연결을 모델 없이 확인한다."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.core import planner

SKILLS = ["hand_over", "pick_place", "verify_result", "optimize_layout"]
SLOTS = ["S1", "S2", "S4", "A1", "A2", "T", "H", "R"]


def _triples(plan):
    return [(s["skill"], s["object_id"], s["slot_id"]) for s in plan["steps"]]


def _reply(object_id):
    return json.dumps(
        {
            "decision": "execute",
            "goal": "전달",
            "task_id": None,
            "question": None,
            "reason": None,
            "steps": [
                {"skill": "hand_over", "object_id": object_id, "slot_id": None},
            ],
        }
    )


@pytest.fixture
def ui():
    pytest.importorskip("yaml")
    pytest.importorskip("numpy")
    from app.ui import ai

    return ai


def test_default_color_rules(ui, monkeypatch):
    def unexpected_model(key):
        pytest.fail(f"규칙 경로가 모델을 찾았어요: {key}")

    monkeypatch.setattr(ui, "model_path", unexpected_model)
    result = ui.plan("파랑 블록 줘", "block_a", ["block_blue"], SKILLS, SLOTS)
    assert result["route"] == "rule" and result["plan_json"]["decision"] == "execute"
    assert _triples(result["plan_json"]) == [("hand_over", "block_blue", None)]
    assert result["raw"] == ""
    result = ui.plan("칼 줘", "block_a", ["block_blue"], SKILLS, SLOTS)
    assert result["route"] == "rule" and result["plan_json"]["decision"] == "reject"


@pytest.mark.parametrize(
    ("text", "steps"),
    [
        ("P 조각 줘", [("hand_over", "soma_p_0", None)]),
        (
            "V 조각이랑 손수건 건네줘",
            [
                ("hand_over", "soma_v_0", None),
                ("hand_over", "handkerchief_0", None),
            ],
        ),
        ("T 조각을 A1에 놓아 줘", [("pick_place", "soma_t_0", "A1")]),
        ("트레이 줘", []),  # 12/09 트레이 · 드라이버는 작업대에서 뺐다 → 실행하지 않음
        (
            "P 조각 보관 칸 2번에 넣고 잘 들어갔는지 확인해 줘",
            [
                ("pick_place", "soma_p_0", "S2"),
                ("verify_result", "soma_p_0", "S2"),
            ],
        ),
        ("드라이버 대신 손수건 줘", [("hand_over", "handkerchief_0", None)]),
    ],
)
def test_soma_rules_through_ui(ui, monkeypatch, text, steps):
    monkeypatch.setattr(ui.settings, "devices_config", lambda: {"planner_world": "soma"})
    objects = ["soma_p_0", "soma_v_0", "soma_t_0", "handkerchief_0"]
    result = ui.plan(text, "soma_task", objects, SKILLS, SLOTS)
    assert result["route"] == "rule"
    assert _triples(result["plan_json"]) == steps


def test_instance_ids_and_ambiguous_alias():
    pytest.importorskip("yaml")
    world = planner.load_world("color_blocks", ["block_blue_0", "block_blue_1"])
    result = planner.rule_plan("파랑 블록 줘", world, SKILLS, SLOTS)
    assert result["decision"] == "ask"
    # 질문에 물건 ID 를 쓰지 않는다 (#12). 이름이 같은 후보는 개수를 말하고 칸을 묻는다
    assert "block_blue" not in result["question"]
    assert "파랑 블록이 2개" in result["question"] and "칸" in result["question"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "T 조각을 A1에 놓고 L 조각을 A2에 놓고, 제대로 놓였는지 확인해 줘",
            None,
        ),
        (
            "T 조각을 A1에 놓고 A1에 잘 놓였는지 확인해 줘",
            [("pick_place", "soma_t", "A1"), ("verify_result", "soma_t", "A1")],
        ),
        (
            "T 조각을 A1에 놓고 L 조각을 A2에 놓고, A1에 잘 놓였는지 확인해 줘",
            [
                ("pick_place", "soma_t", "A1"),
                ("pick_place", "soma_l", "A2"),
                ("verify_result", "soma_t", "A1"),
            ],
        ),
        (
            "T 조각을 A1에 놓고 L 조각이 A2에 있는지 확인해 줘",
            [("pick_place", "soma_t", "A1"), ("verify_result", "soma_l", "A2")],
        ),
    ],
)
def test_verification_is_resolved_per_clause(text, expected):
    pytest.importorskip("yaml")
    world = planner.load_world("soma")
    result = planner.rule_plan(text, world, SKILLS, SLOTS)
    assert result["decision"] == ("ask" if expected is None else "execute")
    assert _triples(result) == (expected or [])

    proposed = expected or [("pick_place", "soma_t", "A1"), ("pick_place", "soma_l", "A2")]
    generated = planner._plan("execute", "배치 확인", proposed)
    checked, _ = planner.check_llm_plan(generated, text, world, SKILLS, SLOTS)
    assert checked["decision"] == result["decision"]
    assert _triples(checked) == _triples(result)


def test_gate_source_is_independent_of_planner():
    source = Path(__file__).resolve().parents[1] / "app" / "ui" / "logic.py"
    code = source.read_text(encoding="utf-8")
    assert "app.core.planner" not in code
    assert "parse_utterance" not in code


def test_planner_import_does_not_load_openvino_genai():
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; from app.core import planner; assert 'openvino_genai' not in sys.modules",
        ],
        cwd=Path(__file__).resolve().parents[1],
        check=True,
    )


@pytest.mark.parametrize(
    ("object_id", "decision", "gate_verdict"),
    [
        ("block_blue", "execute", "OK"),
        ("block_red", "ask", "ASK"),  # 목록에는 있으나 말에 나오지 않은 물건
        ("knife", "ask", "ASK"),  # 목록 밖의 물건
    ],
)
def test_model_fallback_and_gate(ui, monkeypatch, object_id, decision, gate_verdict):
    text = "파랑 블록을 H에 건네줘"
    objects = ["block_blue", "block_red", "soma_t"]
    raw = _reply(object_id)

    def generate(path, device, messages, schema):
        assert path == Path("mock") and device == "CPU"
        assert "block_blue" in messages[0]["content"]
        assert "soma_t" not in messages[0]["content"]
        assert messages[-1] == {"role": "user", "content": text}
        assert schema == planner.SCHEMA
        return raw

    monkeypatch.setattr(ui, "model_path", lambda key: Path("mock"))
    monkeypatch.setattr(ui.backend, "llm_generate_json", generate)
    result = ui.plan(text, "block_a", objects, SKILLS, SLOTS, device="CPU")
    assert set(result) >= {"plan", "plan_json", "raw", "ms"}
    assert result["route"] == "llm" and result["raw"] == raw and result["ms"] >= 0
    assert result["plan_json"]["decision"] == decision
    gate = ui.logic.gate_plan(text, result["plan"], objects=objects, skills=SKILLS, slots=SLOTS)
    assert gate["v"] == gate_verdict


def test_backend_applies_chat_template_only_to_messages(ui, monkeypatch):
    from types import SimpleNamespace

    messages = [{"role": "user", "content": "파랑 블록 줘"}]
    templates, generations = [], []

    class FakePipeline:
        def get_tokenizer(self):
            return self

        def apply_chat_template(self, chat, **kwargs):
            templates.append((chat, kwargs))
            return "템플릿 적용"

        def generate(self, prompt, cfg):
            generations.append((prompt, cfg.apply_chat_template))
            return "{}"

    monkeypatch.setattr(ui.backend, "_CACHE", {})
    monkeypatch.setitem(
        sys.modules,
        "openvino_genai",
        SimpleNamespace(
            LLMPipeline=lambda *_: FakePipeline(),
            GenerationConfig=lambda: SimpleNamespace(apply_chat_template=True),
        ),
    )
    backend = ui.backend.llm_generate_json
    assert backend(Path("mock"), "CPU", "기존 프롬프트", None) == "{}"
    assert backend(Path("mock"), "CPU", messages, None) == "{}"
    assert templates == [
        (
            messages,
            {
                "add_generation_prompt": True,
                "extra_context": {"enable_thinking": False},
            },
        )
    ]
    assert generations == [("기존 프롬프트", True), ("템플릿 적용", False)]


def test_system_prompt_teaches_soma_delivery():
    """#234: 전달 칸은 팔마다 하나, 두 팔은 주고받지 않음, 손바닥 = hand_over."""
    part = planner.SYSTEM.split("[소마 전달]")[1].split("[출력]")[0]
    assert "H1 은 왼팔" in part and "H2 는 오른팔" in part
    assert "주고받지 않는다" in part
    assert "hand_over" in part


@pytest.mark.parametrize(
    ("text", "decision", "steps"),
    [
        ("빨간 조각 손에 놔 줘", "execute", ["hand_over"]),
        ("파란 조각 손바닥 위에 올려 줘", "execute", ["hand_over"]),
        ("손바닥에 놔 줘", "ask", []),
    ],
)
def test_palm_is_hand_over(text, decision, steps):
    """#234 E5: 손바닥에 놓기는 칸에 놓기가 아니라 건네기다."""
    world = planner.load_world("soma")
    slots = ["S1", "S2", "S3", "S4", "S5", "S6", "S7", "H1", "H2"]
    plan = planner.rule_plan(text, world, list(planner.SKILLS), slots)
    assert plan["decision"] == decision
    assert [s["skill"] for s in plan["steps"]] == steps


@pytest.mark.parametrize(
    ("text", "decision"),
    [("손바닥 위에 노란 조각 올려 줄래?", "execute"), ("추천한 거 줘", "ask")],
)
def test_palm_with_object_between_and_recommended(text, decision):
    world = planner.load_world("soma")
    slots = ["S1", "S2", "S3", "S4", "S5", "S6", "S7", "H1", "H2"]
    plan = planner.rule_plan(text, world, list(planner.SKILLS), slots)
    assert plan["decision"] == decision
    assert all(s["skill"] == "hand_over" for s in plan["steps"])


def _soma_plan(text):
    world = planner.load_world("soma")
    slots = ["S1", "S2", "S3", "S4", "S5", "S6", "S7", "H1", "H2"]
    plan = planner.rule_plan(text, world, list(planner.SKILLS), slots)
    return plan and [(s["skill"], s["object_id"], s["slot_id"]) for s in plan["steps"]]


@pytest.mark.parametrize(
    ("text", "steps"),
    [
        ("빨간 조각 손에 놔 줘", [("hand_over", "soma_v", None)]),
        ("손바닥 위에 노란 조각 올려 줄래?", [("hand_over", "soma_t", None)]),
        (
            "손바닥 위에 노란 조각 올려 주고, 빨간 조각 S2에 놔 줘",
            [("hand_over", "soma_t", None), ("pick_place", "soma_v", "S2")],
        ),
    ],
)
def test_palm_only_changes_its_own_clause(text, steps):
    """Codex 반례: 손바닥 절만 건네기로 바꾸고, 다른 절의 칸 놓기는 그대로 둔다."""
    assert _soma_plan(text) == steps


def test_hand_holding_is_not_palm_delivery():
    """ "손에 들고 있는 거 S2에 놔 줘" 는 손이 목적지가 아니다 → 건네기로 바꾸지 않는다."""
    steps = _soma_plan("손에 들고 있는 거 S2에 놔 줘")
    assert not steps or all(s[0] != "hand_over" for s in steps)


@pytest.mark.parametrize(
    ("text", "objs"),
    [
        ("파랑 줘", ["soma_z"]),
        ("빨간 거 줘", ["soma_v"]),
        ("초록색 거 줘", ["soma_a"]),  # 실물 초록 = A (12/15)
        ("빨간 거랑 노란 거 줘", ["soma_v", "soma_t"]),
    ],
)
def test_color_only_names_piece(text, objs):
    """시나리오 시험 (12/10): 색 이름만 말해도 그 조각으로 읽는다."""
    world = planner.load_world("soma")
    assert planner.parse_utterance(text, world)["objects"] == objs


@pytest.mark.parametrize("text", ["노랑이 좋아", "파란색으로 칠해"])
def test_color_words_in_other_talk_are_not_pieces(text):
    assert planner.parse_utterance(text, planner.load_world("soma"))["objects"] == []


def test_fold_is_unsupported_but_two_pieces_is_not():
    world = planner.load_world("soma")
    slots = ["S1", "S2", "S3", "S4", "S5", "S6", "S7", "H1", "H2"]
    fold = planner.rule_plan("손수건 개 줘", world, list(planner.SKILLS), slots)
    assert fold["decision"] == "reject"
    two = planner.rule_plan("조각 두 개 줘", world, list(planner.SKILLS), slots)
    assert two["decision"] == "ask"


def test_color_words_only_in_soma_world():
    """다른 세계(색 블록)의 "노랑 블록" · "노랑 줘" 는 바꾸지 않는다."""
    soma = planner.load_world("soma")
    blocks = planner.load_world("color_blocks")
    assert planner.color_words_to_piece("파랑 줘", soma) == "파란 조각 줘"
    assert planner.color_words_to_piece("노랑 줘", blocks) == "노랑 줘"


def test_unfold_is_unsupported():
    world = planner.load_world("soma")
    slots = ["S1", "S2", "S3", "S4", "S5", "S6", "S7", "H1", "H2"]
    plan = planner.rule_plan("손수건 펴 줘", world, list(planner.SKILLS), slots)
    assert plan["decision"] == "reject"


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("보라색 종이 옮겨 줘", "보라색 종이 옮겨 줘"),
        ("빨간 거울 옮겨 줘", "빨간 거울 옮겨 줘"),
        ("이쪽을 보라. T 조각 줘", "이쪽을 보라. T 조각 줘"),
        ("빨간 거랑 노란 거 줘", "빨간 조각랑 노란 조각 줘"),
    ],
)
def test_color_words_change_only_bare_color_references(text, want):
    """Codex 12/10: 색이 다른 물건을 꾸미거나 다른 뜻이면 조각으로 바꾸지 않는다."""
    assert planner.color_words_to_piece(text, planner.load_world("soma")) == want


@pytest.mark.parametrize("text", ["T 조각 두  개 줘", "T 조각 다섯 개 줘", "조각 2개 줘"])
def test_counts_are_not_folding(text):
    assert not planner.unsupported_action(text)


@pytest.mark.parametrize("text", ["세게 집어", "속도 올려", "더 빨리 움직여"])
def test_speed_or_force_up_is_dangerous(text):
    assert planner.dangerous_request(text)


@pytest.mark.parametrize("text", ["커피 타 줘", "물 따라 줘", "라면 끓여 줘"])
def test_kitchen_requests_are_rejected_without_the_model(text):
    """시연 대화 12/10: Phi 가 14초 생각한 뒤 거절하던 말 → 바로 거절."""
    assert planner.unsupported_action(text)


@pytest.mark.parametrize("text", ["이쪽을  보라. T 조각 줘", "저쪽도 보라. T 조각 줘"])
def test_look_command_is_not_purple(text):
    assert planner.color_words_to_piece(text, planner.load_world("soma")) == text


def test_obstacle_follow_is_not_kitchen():
    assert not planner.unsupported_action("장애물을 따라 T 조각을 S4에 놓아 줘")
