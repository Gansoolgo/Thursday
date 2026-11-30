"""물건 세계 설정을 읽는 안전 검사의 회귀 테스트."""

import pytest

from app.ui import logic


def _gate(text, object_id, *, world, slot=None):
    skill = "pick_place" if slot else "hand_over"
    plan = {
        "decision": "execute",
        "steps": [{"skill": skill, "object_id": object_id, "slot_id": slot}],
    }
    return logic.gate_plan(
        text, plan, skills=[skill], objects=[object_id], slots=["S1", "T", "H"], world=world
    )


@pytest.mark.parametrize(
    ("text", "slot", "expected"),
    [
        ("T 조각 줘", None, ("OK", 0, None)),
        ("L 조각 줘", None, ("ASK", 5, "AMBIGUOUS")),
        ("T 조각을 S1에 놓아 줘", "S1", ("OK", 0, None)),
    ],
)
def test_soma_mentions(text, slot, expected):
    pytest.importorskip("yaml")
    result = _gate(text, "soma_t", world="soma", slot=slot)
    assert (result["v"], result["at"], result["code"]) == expected


@pytest.mark.parametrize(
    ("text", "object_id", "verdict"),
    [
        ("파란 블록 줘", "block_blue", "OK"),
        ("흰 블록 줘", "block_white", "OK"),
        ("백색 블록 줘", "block_white", "ASK"),
        ("블록 상자 줘", "block_tray", "ASK"),
    ],
)
def test_color_blocks_preserves_mentions(text, object_id, verdict):
    pytest.importorskip("yaml")
    default = _gate(text, object_id, world=None)
    assert default["v"] == verdict
    assert _gate(text, object_id, world="color_blocks") == default


@pytest.mark.parametrize("world", ["missing-world", "../devices"])
def test_unavailable_world_is_rejected(world):
    result = _gate("T 조각 줘", "soma_t", world=world)
    assert (result["v"], result["at"], result["code"]) == ("REJECT", 2, None)
    assert "물건 세계 설정" in result["msg"]


@pytest.mark.parametrize(
    "content",
    ["[", "[]", "obj: {display_name: T, aliases: T}", "obj: {display_name: T, aliases: [' ']}"],
)
def test_malformed_world_is_rejected(tmp_path, monkeypatch, content):
    pytest.importorskip("yaml")
    worlds = tmp_path / "config" / "worlds"
    worlds.mkdir(parents=True)
    (worlds / "broken.yaml").write_text(content, encoding="utf-8")
    monkeypatch.setattr(logic, "ROOT", tmp_path)
    result = _gate("T 조각 줘", "soma_t", world="broken")
    assert (result["v"], result["at"], result["code"]) == ("REJECT", 2, None)
