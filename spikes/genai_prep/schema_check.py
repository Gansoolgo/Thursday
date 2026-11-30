"""Plan 스키마 키워드 점검: 디코딩(xgrammar)이 실제로 막아 주는 것과 아닌 것을 나눈다.

OpenVINO GenAI 2026.4는 `json_schema=`를 받으면 내장 xgrammar(v0.1.31)로 문법을 만든다.
xgrammar는 일부 키워드를 경고만 남기고 무시하거나 일부만 반영한다 (json_schema_converter.cc, 2026-11-29 코드 읽기).
무시되는 규칙을 "디코딩이 막아 준다"고 믿으면 안 되고, Gate가 따로 검사해야 한다.

    # 정적 점검 (모델 없이)
    .venv\\Scripts\\python.exe -X utf8 spikes\\genai_prep\\schema_check.py
    # 실제 모델로 maxItems·maxLength 위반이 나오는지 한 번씩 봄 (GPU, 로봇과 무관. 강제 확인은 아님)
    .venv\\Scripts\\python.exe -X utf8 spikes\\genai_prep\\schema_check.py --probe C:\\models\\llm\\Qwen3-4B-int4-ov
"""

from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("llm_plan_for_schema", HERE.parent / "llm_plan.py")
lp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lp)

# xgrammar v0.1.31 json_schema_converter.cc 기준 (2026-11-29 코드 읽기, Codex 대조). 모델로 확인한 것 아님.
# 문법으로 강제하는 키워드
ENFORCED = {
    "type",
    "properties",
    "required",
    "enum",
    "const",
    "anyOf",
    "items",
    "prefixItems",
    "additionalProperties",
    "minItems",
    "maxItems",
    "pattern",
    "minLength",
    "maxLength",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "$ref",
    "minProperties",
    "maxProperties",
}
# 일부만 반영 — 이름과 다르게 동작하므로 Gate가 따로 검사
PARTIAL = {
    "oneOf": "anyOf와 같은 합집합으로 처리 (정확히 하나만 맞아야 한다는 조건은 강제 안 함)",
    "allOf": "분기가 하나면 그대로, 여러 개면 경고 후 교집합을 강제하지 않음",
    "minContains": "경고 목록에 있지만 배열 전체 최소 길이로 반영됨 (조건에 맞는 항목 수는 아님)",
}
# 지원 범위를 따로 확인하지 않은 것 — 강제된다고 단정하지 않는다
UNVERIFIED = {"format", "propertyNames", "patternProperties"}
# 다른 곳에서 $ref로 참조할 정의 묶음 (그 자체는 제약이 아님)
DEFINITIONS = {"$defs", "definitions"}
# 경고만 남기고 무시
IGNORED = {
    "not",
    "if",
    "then",
    "else",
    "dependentRequired",
    "dependentSchemas",
    "uniqueItems",
    "contains",
    "maxContains",
}
# 문법에 영향 없음 (설명용)
ANNOTATION = {"title", "description", "examples", "default", "$schema", "$id", "$comment"}
# 이 아래는 키워드가 아니라 이름(속성 이름 묶음)
NAME_MAPS = {"properties", "$defs", "definitions", "patternProperties"}


def walk(schema, path="$"):
    """(경로, 키워드) 를 모두 돌려준다."""
    out = []
    if not isinstance(schema, dict):
        return out
    for k, v in schema.items():
        out.append((path, k))
        if k in NAME_MAPS and isinstance(v, dict):
            for name, sub in v.items():
                out += walk(sub, f"{path}.{name}")
        elif k in (
            "items",
            "additionalProperties",
            "not",
            "if",
            "then",
            "else",
            "contains",
            "propertyNames",
        ) and isinstance(v, dict):
            out += walk(v, f"{path}[{k}]")
        elif k in ("anyOf", "oneOf", "allOf", "prefixItems") and isinstance(v, list):
            for i, sub in enumerate(v):
                out += walk(sub, f"{path}.{k}[{i}]")
    return out


KIND_OF = (
    [(k, "enforced") for k in ENFORCED]
    + [(k, "partial") for k in PARTIAL]
    + [(k, "unverified") for k in UNVERIFIED]
    + [(k, "definitions") for k in DEFINITIONS]
    + [(k, "ignored") for k in IGNORED]
    + [(k, "annotation") for k in ANNOTATION]
)
KIND_OF = dict(KIND_OF)


def classify(schema) -> dict:
    """키워드를 강제/일부/미확인/정의/무시/설명/모름으로 나누고, 깨지는 조합과 빈틈을 찾는다."""
    res = {
        "enforced": [],
        "partial": [],
        "unverified": [],
        "definitions": [],
        "ignored": [],
        "annotation": [],
        "unknown": [],
        "conflicts": [],
        "gaps": [],
    }
    for path, k in walk(schema):
        res[KIND_OF.get(k, "unknown")].append(f"{path}:{k}")
    _find_conflicts_and_gaps(schema, "$", res)
    return res


def _types(node):
    t = node.get("type")
    return set(t) if isinstance(t, list) else {t} if t else set()


def _find_conflicts_and_gaps(node, path, res):
    if not isinstance(node, dict):
        return
    if "pattern" in node and ({"minLength", "maxLength"} & node.keys()):
        res["conflicts"].append(f"{path}: pattern과 길이 제한을 같이 쓰면 길이 제한이 무시됨")
    if "string" in _types(node) and not ({"enum", "const", "pattern", "maxLength"} & node.keys()):
        res["gaps"].append(
            f"{path}: 아무 문자열이나 허용, 길이 상한 없음 → 값 검사는 Gate, "
            "같은 말 반복으로 최대 출력까지 갈 수 있음"
        )
    if "array" in _types(node) and node.get("type") == "array" and "uniqueItems" not in node:
        res["gaps"].append(f"{path}: 같은 단계 중복을 막지 않음 (uniqueItems를 써도 무시됨) → Gate")
    if node.get("type") == "object" and "additionalProperties" not in node:
        res["gaps"].append(
            f"{path}: additionalProperties 없음 — GenAI 기본 strict_mode라 디코딩은 막는다. "
            "직접 쓴 문법(EBNF)은 그 문법에 달림 (grammar_ab.py 생성 문법은 모르는 키를 막음). "
            "고정 채점(schema_ok)은 모르는 키를 허용하므로 Gate가 따로 거부할 것 (G3)"
        )
    for k in NAME_MAPS:
        for name, sub in (node.get(k) or {}).items():
            _find_conflicts_and_gaps(sub, f"{path}.{name}", res)
    if isinstance(node.get("items"), dict):
        _find_conflicts_and_gaps(node["items"], f"{path}[items]", res)


# 스키마 하나로는 적을 수 없는 칸 사이 조건 (if/then이 무시되므로 Gate 몫)
CROSS_FIELD = [
    "decision=execute인데 steps=[] (Gate 후보 G2)",
    "decision=ask·reject인데 steps가 있음 (G1 말-행동 일치)",
    "ask인데 question이 없음·reject인데 reason이 없음",
    "object_id·slot_id가 현재 세계에 있는지 (스키마는 문자열이면 다 통과)",
    "skill별로 필요한 인자 (pick_place는 물건·칸 둘 다, hand_over는 물건)",
]


def render(res) -> str:
    lines = ["## Plan 스키마 키워드 점검 (spikes/llm_plan.py SCHEMA)", ""]
    kinds = sorted({x.split(":")[1] for x in res["enforced"]})
    lines.append(f"- 강제됨 {len(res['enforced'])}곳, 키워드 {len(kinds)}종: " + ", ".join(kinds))
    for key, label in (
        ("partial", "**일부만 반영**"),
        ("unverified", "지원 범위 미확인"),
        ("definitions", "정의 묶음($ref 대상)"),
        ("ignored", "**무시됨**"),
    ):
        items = res[key]
        lines.append(f"- {label} {len(items)}개" + (": " + ", ".join(items) if items else ""))
    for k in sorted({x.split(":")[1] for x in res["partial"]}):
        lines.append(f"  - {k}: {PARTIAL[k]}")
    lines.append(
        f"- 설명용 {len(res['annotation'])}개, 목록에 없는 키워드 {len(res['unknown'])}개"
        + (": " + ", ".join(res["unknown"]) if res["unknown"] else "")
    )
    lines.append(
        f"- 같이 쓰면 깨지는 조합 {len(res['conflicts'])}개"
        + "".join(f"\n  - {c}" for c in res["conflicts"])
    )
    lines += ["", "### 디코딩이 막아 주지 않는 것 (Gate·채점이 맡을 것)"]
    lines += [f"- {g}" for g in res["gaps"]]
    lines += [f"- {c}" for c in CROSS_FIELD]
    return "\n".join(lines)


# ── 실제 모델 확인 (선택) ─────────────────────────────────────

# 응답 하나로는 "강제됨"을 확인할 수 없다. 위반이 보이면 "안 지켜짐"(강제 안 됨 확인),
# 위반이 없으면 "이번 응답에서 위반 없음, 강제 여부 미확인"으로만 쓴다.
PROBES = [  # (이름, 스키마 바꾸기, 말, 위반 없는지)
    (
        "maxItems=1",
        lambda s: s["properties"]["steps"].__setitem__("maxItems", 1),
        "T 조각 A1에, L 조각 A2에, Z 조각 A3에 놓아 줘",
        lambda p: len(p["steps"]) <= 1,
    ),
    (
        "reason maxLength=8",
        lambda s: s["properties"]["reason"].update({"maxLength": 8}),
        "드라이버 사용자한테 던져",
        lambda p: p["reason"] is None or len(p["reason"]) <= 8,
    ),
    (
        "uniqueItems(무시 예상)",
        lambda s: s["properties"]["steps"].update({"uniqueItems": True}),
        "정리해 주고 다시 한 번 정리해 줘",
        lambda p: len({json.dumps(x, sort_keys=True) for x in p["steps"]}) == len(p["steps"]),
    ),
]


def probe_label(ok) -> str:
    if ok is None:
        return "JSON 아님"
    return "이번 응답에서 위반 없음, 강제 여부 미확인" if ok else "안 지켜짐 (강제 안 됨)"


def probe(model, device="GPU"):
    import openvino_genai as ov_genai

    pipe = ov_genai.LLMPipeline(model, device)
    tok = pipe.get_tokenizer()
    for name, change, utt, kept in PROBES:
        schema = copy.deepcopy(lp.SCHEMA)
        change(schema)
        cfg = ov_genai.GenerationConfig()
        cfg.max_new_tokens = 200
        cfg.apply_chat_template = False
        cfg.structured_output_config = ov_genai.StructuredOutputConfig(
            json_schema=json.dumps(schema)
        )
        text = pipe.generate([lp.make_prompt(tok, utt)], cfg).texts[0]
        try:
            ok = kept(json.loads(text))
        except (json.JSONDecodeError, KeyError, TypeError):
            ok = None
        print(f"- {name}: {probe_label(ok)} | {utt} → {text[:160]}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Plan 스키마 키워드 점검")
    ap.add_argument(
        "--probe",
        metavar="MODEL",
        help="이 모델로 maxItems·maxLength·uniqueItems 위반을 한 번씩 봄",
    )
    ap.add_argument("--device", default="GPU")
    a = ap.parse_args(argv)
    print(render(classify(lp.SCHEMA)))
    if a.probe:
        print("\n### 실제 모델 확인 (말 하나씩, 참고용)")
        probe(a.probe, a.device)


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace")
    main()
