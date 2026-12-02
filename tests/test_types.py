"""공통 타입: 문서와 같은 필드인가 · JSON 왕복 · 틀린 입력 거절."""

import ast
import dataclasses
import json
import re
from pathlib import Path

import pytest

from app.core import types as t

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "interfaces.md"
WORLDS = sorted((ROOT / "samples").glob("world_state_*.json"))
PLANS = sorted((ROOT / "samples").glob("plan_*.json"))


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _fields(tree: ast.AST, alias: dict[str, str]) -> dict[str, list[tuple[str, str]]]:
    out = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            out[node.name] = [
                (s.target.id, alias.get(ast.unparse(s.annotation), ast.unparse(s.annotation)))
                for s in node.body
                if isinstance(s, ast.AnnAssign)
            ]
    return out


def test_fields_match_interfaces_doc():
    """interfaces.md 의 python 코드 블록과 types.py 의 필드 · 타입이 같아야 한다."""
    blocks = re.findall(r"```python\n(.*?)```", DOC.read_text(encoding="utf-8"), re.S)
    doc = {}
    for block in blocks:
        doc.update(_fields(ast.parse(block), {}))
    assert len(doc) >= 14, sorted(doc)  # 문서를 제대로 읽었는지 (Plan 은 아래 JSON 스키마)
    code = _fields(
        ast.parse((ROOT / "app" / "core" / "types.py").read_text(encoding="utf-8")),
        {"Point": "tuple[float, float, float]"},
    )
    for name, fields in doc.items():
        assert code.get(name) == fields, name


def test_plan_fields_match_json_schema():
    """Plan · PlanStep 은 문서 3장의 JSON 스키마 required 와 같은 순서."""
    text = DOC.read_text(encoding="utf-8").split("## 3. Plan")[1].split("## 4.")[0]
    schema = json.loads(re.search(r"```json\n(.*?)```", text, re.S).group(1))
    step = schema["properties"]["steps"]["items"]
    assert [f.name for f in dataclasses.fields(t.Plan)] == schema["required"]
    assert [f.name for f in dataclasses.fields(t.PlanStep)] == step["required"]


def test_samples_exist():
    assert WORLDS and PLANS


@pytest.mark.parametrize("path", WORLDS, ids=lambda p: p.stem)
def test_world_sample_roundtrip(path):
    data = _load(path)
    world = t.WorldState.from_dict(data)
    assert world.to_dict() == data
    assert set(world.robots) == set(t.ARM_IDS)
    for slot_id, slot in world.slots.items():
        assert slot.id == slot_id
    for obj in world.objects:
        assert world.slots[obj.slot_id].occupied_by == obj.id


@pytest.mark.parametrize("path", PLANS, ids=lambda p: p.stem)
def test_plan_sample_roundtrip(path):
    data = _load(path)
    assert t.Plan.from_dict(data).to_dict() == data


def test_nested_and_tuple_types_are_restored():
    world = t.WorldState.from_dict(_load(ROOT / "samples" / "world_state_hand.json"))
    assert isinstance(world.objects[0], t.ObjectInfo)
    assert isinstance(world.hands[0].pose_mm, tuple)
    plan = t.Plan.from_dict(_load(ROOT / "samples" / "plan_hand_over.json"))
    decision = t.GateDecision("OK", None, "드릴게요", plan)
    back = t.GateDecision.from_dict(json.loads(json.dumps(decision.to_dict())))
    assert back == decision and isinstance(back.checked_plan.steps[0], t.PlanStep)


def test_int_becomes_float():
    hand = t.HandInfo.from_dict({"pose_mm": [1, 2, 3], "still": True, "zone": "human"})
    assert hand.pose_mm == (1.0, 2.0, 3.0) and isinstance(hand.pose_mm[0], float)


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"pose_mm": [1.0, 2.0]}, TypeError),  # 좌표 2개
        ({"pose_mm": [True, 2.0, 3.0]}, TypeError),  # bool 은 숫자가 아님
        ({"still": "yes"}, TypeError),
        ({"zone": None}, TypeError),
        ({"extra": 1}, ValueError),
    ],
)
def test_bad_input_is_rejected(change, error):
    good = {"pose_mm": [1.0, 2.0, 3.0], "still": True, "zone": "human"}
    with pytest.raises(error):
        t.HandInfo.from_dict({**good, **change})


def test_missing_field_is_rejected():
    with pytest.raises(ValueError, match="steps"):
        t.Plan.from_dict(
            {"decision": "ask", "goal": "", "task_id": None, "question": None, "reason": None}
        )


def test_failure_codes_match_doc():
    table = DOC.read_text(encoding="utf-8").split("## 8. 실패 코드")[1].split("**재시도 한도")[0]
    assert set(re.findall(r"^\| `([A-Z_]+)` \|", table, re.M)) == t.FAILURE_CODES


def test_every_data_class_has_converter():
    for name, obj in vars(t).items():
        if isinstance(obj, type) and dataclasses.is_dataclass(obj):
            assert issubclass(obj, t.Data), name
