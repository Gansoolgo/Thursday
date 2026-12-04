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
        ("트레이를 트레이 자리로 옮겨 줘", [("pick_place", "soma_tray_0", "T")]),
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
    objects = ["soma_p_0", "soma_v_0", "soma_t_0", "soma_tray_0", "handkerchief_0", "screwdriver_0"]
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


@pytest.mark.parametrize(
    ("world", "request_text", "object_id", "absent_id", "gate_verdict"),
    [
        ("soma", "P 조각 줘", "soma_p", "block_blue", "OK"),
        ("color_blocks", "파랑 블록 줘", "block_blue", "soma_p", "OK"),
    ],
)
def test_world_config_reaches_screen_and_gate(
    ui, monkeypatch, world, request_text, object_id, absent_id, gate_verdict
):
    pytest.importorskip("streamlit")
    from app.ui import pages_common, pages_think

    class SessionState(dict):
        __getattr__ = dict.__getitem__

    monkeypatch.setattr(ui.settings, "devices_config", lambda: {"planner_world": world})
    monkeypatch.setattr(pages_think.st, "session_state", SessionState(task="block_a"))
    monkeypatch.setattr(pages_think.w, "td", lambda: {"manual": {}})
    monkeypatch.setattr(pages_think.w, "cfg", lambda _: {"max_steps": 12})
    monkeypatch.setattr(pages_think.w, "now", lambda: "지금")
    assert object_id in {row["id"] for row in pages_common.objects_list()}
    assert absent_id not in pages_think.plan_context()["objects"]
    result = pages_think.run_pipeline(request_text, "CPU")
    assert result["v"] == gate_verdict, result
    assert result["plan"]["steps"][0]["args"]["object_id"] == object_id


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
