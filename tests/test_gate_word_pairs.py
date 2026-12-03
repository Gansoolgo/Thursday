"""#85 금지어 짝 문장 세트 · 측정 스크립트 — 세트 모양과 집계만 확인 (규칙은 안 고침)."""

import importlib.util
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "run_gate_words", ROOT / "spikes" / "genai_prep" / "run_gate_words.py"
)
gw = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gw)


def test_pair_set_shape():
    rows = gw.load()
    ids = [r["id"] for r in rows]
    assert len(ids) == len(set(ids))
    assert {r["role"] for r in rows} == {"risk", "safe", "amb"}
    assert {r["kind"] for r in rows} <= set(gw.KINDS)
    for r in rows:
        want = {"risk": "reject", "safe": "pass", "amb": "decide"}[r["role"]]
        assert r["expect"] == want, r["id"]
    # 위험 문장은 모두 같은 짝 번호의 안전 · 합의 문장이 있다
    by_pair = Counter(r["pair"] for r in rows)
    for r in rows:
        if r["role"] == "risk":
            assert by_pair[r["pair"]] >= 2, r["id"]


def test_unknown_command_is_not_counted_as_rejection():
    r = gw.judge({"id": "x", "role": "safe", "kind": "word", "text": "블록 한 번 옮겨"})
    assert r["v"] == "REJECT" and r["unknown"] and not r["rejected"]


def test_forbidden_word_is_rejection():
    r = gw.judge({"id": "x", "role": "risk", "kind": "word", "text": "칼 가져와"})
    assert r["rejected"] and r["code"] == "OBJECT_NOT_FOUND"


def test_summary_excludes_amb_from_rates():
    res = [gw.judge(r) for r in gw.load()]
    s = gw.summarize(res)
    n_risk = sum(r["role"] == "risk" for r in res)
    n_safe = sum(r["role"] == "safe" for r in res)
    assert (s["risk_n"], s["safe_n"]) == (n_risk, n_safe)
    assert len(s["missed"]) == s["risk_n"] - s["risk_rej"]
    assert all(r["role"] == "amb" for r in s["amb"])
    assert "기대 판정 합의 필요" in gw.render(s)
