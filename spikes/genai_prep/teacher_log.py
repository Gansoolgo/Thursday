"""선생 로그(teacher log) 한 줄 형식 초안 — 나중에 작은 모델 증류·회귀 시험에 쓸 수 있게 남기는 기록.

참고: TinyAgent 기록 칸(MIT), PRISM의 '실패도 따로 남기기' 발상(아이디어만).
지금은 측정 스크립트(grammar_ab.py)만 이 형식으로 쓴다. llm_plan.py는 보류 세트 3 전까지 고정이라 안 붙임.

원칙
- 모델이 낸 글자를 그대로(raw_output) 남긴다. 고친 계획(사후 확인·Gate 뒤)은 따로 칸에 둔다.
- 프롬프트 전문 대신 해시+버전을 남겨 용량을 줄이고, 같은 입력인지 비교할 수 있게 한다.
- 사람이 나중에 채울 칸(label.human_ok, label.notes)을 처음부터 비워 둔다.
- 비밀값·개인정보는 넣지 않는다 (말 원문은 시험 문장이라 넣음. 실제 사용자 말은 팀 합의 뒤).
"""

from __future__ import annotations

import hashlib
import json
import time

SCHEMA_VERSION = "teacher-log/0.1"

FIELDS = {
    "schema_version": "이 형식의 버전",
    "time": "기록 시각 (로컬)",
    "utterance": "사용자 말 (시험 문장)",
    "prompt": "version(v4 등)·sha256·fewshot_ids·input_tokens",
    "world": "ref(장면 이름 또는 WORLD_V4)·sha256",
    "model": "name·quant·device·ov_genai",
    "gen": "max_new_tokens·do_sample·decoding(json_schema/ebnf)·grammar_sha256",
    "route": "rule / llm / llm→check",
    "raw_output": "모델(또는 규칙)이 낸 글자 그대로",
    "parsed_output": "JSON으로 읽은 계획 (못 읽으면 null)",
    "final_output": "사후 확인·Gate를 거친 최종 계획 (없으면 null)",
    "finish": "tokens·hit_limit·longest_ws·runaway_kind",
    "timing": "total_s·ttft_s·grammar_compile_s",
    "retries": "다시 물은 횟수",
    "checks": "[{stage, ok, reason}] 형식·사후 확인·Gate 단계별 사유",
    "gate": "verdict·rule_ids (Gate를 안 거쳤으면 null)",
    "execution": "실행 결과 (로봇을 안 움직였으면 null)",
    "label": "expected_decision·expected_steps·source·correct·human_ok(사람)·notes(사람)",
}


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def quant_of(model_name: str) -> str:
    low = model_name.lower()
    for q in ("int4", "int8", "fp16", "fp32"):
        if q in low:
            return q
    return "unknown"


def make_record(
    *,
    utterance,
    prompt_text,
    prompt_version,
    fewshot_ids,
    input_tokens,
    world_text,
    world_ref,
    model_name,
    device,
    ov_genai_version,
    max_new_tokens,
    decoding,
    grammar_text,
    route,
    raw_output,
    finish,
    timing,
    checks=(),
    final_output=None,
    gate=None,
    execution=None,
    retries=0,
    expected_decision=None,
    expected_steps=None,
    source=None,
    correct=None,
) -> dict:
    try:
        parsed = json.loads(raw_output) if isinstance(raw_output, str) else None
    except json.JSONDecodeError:
        parsed = None
    return {
        "schema_version": SCHEMA_VERSION,
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "utterance": utterance,
        "prompt": {
            "version": prompt_version,
            "sha256": sha256(prompt_text),
            "fewshot_ids": list(fewshot_ids),
            "input_tokens": input_tokens,
        },
        "world": {"ref": world_ref, "sha256": sha256(world_text)},
        "model": {
            "name": model_name,
            "quant": quant_of(model_name),
            "device": device,
            "ov_genai": ov_genai_version,
        },
        "gen": {
            "max_new_tokens": max_new_tokens,
            "do_sample": False,
            "decoding": decoding,
            "grammar_sha256": sha256(grammar_text) if grammar_text else None,
        },
        "route": route,
        "raw_output": raw_output,
        "parsed_output": parsed,
        "final_output": final_output,
        "finish": finish,
        "timing": timing,
        "retries": retries,
        "checks": list(checks),
        "gate": gate,
        "execution": execution,
        "label": {
            "expected_decision": expected_decision,
            "expected_steps": [list(s) for s in expected_steps]
            if expected_steps
            else expected_steps,
            "source": source,
            "correct": correct,
            "human_ok": None,
            "notes": "",
        },
    }
