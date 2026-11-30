"""공백 없는 문법(EBNF) A/B: `json_schema=`(지금) 대 `grammar=`(공백 없는 EBNF). 로봇과 무관, 모델만 돈다.

왜: OpenVINO GenAI는 json_schema를 xgrammar 기본값(any_whitespace=true)으로 바꿔 JSON 칸 사이에
공백·탭·줄바꿈을 끝없이 허용한다 (#4885). 고치는 PR #4893은 2026.4.1.0에 없다.
우회로는 공백 없는 EBNF를 직접 넘기는 것뿐이라, 우리 Plan 스키마로 그 효과를 잰다.

변형
- schema   : 지금 방식 (llm_plan.py SCHEMA → json_schema=)
- ebnf     : 같은 제약을 공백 없이 EBNF로 (문자열 길이 제한 없음)
- ebnf_cap : ebnf + 문자열 길이 상한 (goal 40, question·reason 80, ID 32자) → 길이 폭주 차단 시험
- ebnf_sp  : 쉼표·콜론 뒤 공백을 정확히 한 칸 (프롬프트 예시 json.dumps 모양과 같게). 무제한 공백은 여전히 막음
- ebnf_sp_cap : ebnf_sp + 문자열 길이 상한

llm_plan.py는 고치지 않고 프롬프트·채점만 불러 쓴다. 규칙(hybrid) 없이 모델만(llm) 잰다.
보류 세트는 쓰지 않는다 (개발 20 + 튜닝 8, 색 블록 v1 8문장).

    .venv\\Scripts\\python.exe -X utf8 spikes\\genai_prep\\grammar_ab.py --models C:\\models\\llm\\Phi-4-mini-instruct-int4-ov --out outputs\\llm_plan\\grammar_ab_<날짜>.jsonl
    .venv\\Scripts\\python.exe -X utf8 spikes\\genai_prep\\grammar_ab.py --print-ebnf
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
_spec = importlib.util.spec_from_file_location("llm_plan_for_ab", HERE.parent / "llm_plan.py")
lp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lp)
import eval_report as er  # noqa: E402
import teacher_log as tl  # noqa: E402

# JSON 문자열 한 글자 (RFC 8259): 따옴표·역슬래시·제어 문자(U+0000~U+001F)가 아닌 글자, 또는 이스케이프.
# 2026-11-29 A/B 두 번은 예전 규칙 [^"\\\n\r\t] 로 돌았다 (이스케이프 거부, 일부 제어 문자 허용).
# 길이 상한(ebnf_cap)은 이 str_char 단위 수를 센다: 이스케이프 \" 하나가 한 단위라 보통은 해석된 글자 수와 같다.
# 예외: BMP 밖 글자(이모지 등)를 \uD83D\uDE00 처럼 서로게이트 쌍 이스케이프로 쓰면 해석하면 1글자인데 2단위로 센다
# (직접 쓴 😀는 1단위). 상한은 안전 장치라 "이스케이프 단위 기준"으로 두고, 단위는 테스트에 고정했다.
HEX = "[0-9a-fA-F]"
STR_CHAR_RULE = (
    r'str_char ::= [^"\\\x00-\x1f] | "\\" ( ["\\/bfnrt] | "u" ' + " ".join([HEX] * 4) + " )"
)
DEFAULT_CAPS = {
    "goal": 40,
    "task_id": 32,
    "object_id": 32,
    "slot_id": 32,
    "question": 80,
    "reason": 80,
}


def lit(s: str) -> str:
    """EBNF 문자열 리터럴."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def schema_to_ebnf(schema: dict, caps: dict[str, int] | None = None, spaced: bool = False) -> str:
    """우리 Plan 스키마(객체·enum·문자열·null·배열·maxItems)만 다루는 작은 변환기. 공백을 넣지 않는다.

    xgrammar v0.1.31 내장 파서가 읽는 표기만 쓴다: {n,m} 반복, 문자 묶음, | , ( ). 주석(#) 없음.
    속성은 스키마 순서대로 모두 나온다 (우리 스키마는 전부 required).
    """
    caps = caps or {}
    comma, colon = (", ", ": ") if spaced else (",", ":")  # spaced = json.dumps 기본 모양
    rules: dict[str, str] = {}

    def string_rule(name):
        n = caps.get(name)
        rule = f"str{n}" if n else "str"
        if rule not in rules:
            body = f"str_char{{0,{n}}}" if n else "str_char*"
            rules[rule] = f'"\\"" {body} "\\""'
            rules.setdefault("str_char", STR_CHAR_RULE.split(" ::= ", 1)[1])
        return rule

    def value(node, name):
        if "enum" in node:
            return (
                "(" + " | ".join(lit(json.dumps(v, ensure_ascii=False)) for v in node["enum"]) + ")"
            )
        t = node.get("type")
        types = t if isinstance(t, list) else [t]
        if types == ["object"]:
            props = node["properties"]
            if set(node.get("required", [])) != set(props):
                raise ValueError(f"{name}: 모든 속성이 required여야 함 (선택 속성 미지원)")
            parts = []
            for i, (k, sub) in enumerate(props.items()):
                head = ("{" if i == 0 else comma) + json.dumps(k) + colon
                parts += [lit(head), value(sub, k)]
            return " ".join(parts) + " " + lit("}")
        if types == ["array"]:
            item = f"{name}_item"
            rules[item] = value(node["items"], item)
            m = node.get("maxItems")
            more = f"({lit(comma)} {item}){{0,{m - 1}}}" if m else f"({lit(comma)} {item})*"
            return f"({lit('[]')} | {lit('[')} {item} {more} {lit(']')})"
        alts = []
        for ty in types:
            if ty == "string":
                alts.append(string_rule(name))
            elif ty == "null":
                alts.append(lit("null"))
            else:
                raise ValueError(f"{name}: 지원하지 않는 타입 {ty}")
        return alts[0] if len(alts) == 1 else "(" + " | ".join(alts) + ")"

    root = value(schema, "root")
    return "\n".join([f"root ::= {root}"] + [f"{k} ::= {v}" for k, v in rules.items()]) + "\n"


def variants():
    return {
        "schema": ("json_schema", json.dumps(lp.SCHEMA)),
        "ebnf": ("grammar", schema_to_ebnf(lp.SCHEMA)),
        "ebnf_cap": ("grammar", schema_to_ebnf(lp.SCHEMA, DEFAULT_CAPS)),
        "ebnf_sp": ("grammar", schema_to_ebnf(lp.SCHEMA, spaced=True)),
        "ebnf_sp_cap": ("grammar", schema_to_ebnf(lp.SCHEMA, DEFAULT_CAPS, spaced=True)),
    }


def prompt_sets():
    dev = [
        (u, d, s, "commands_dev_ko")
        for u, d, s in lp.load_commands(ROOT / "samples" / "commands_dev_ko.txt")
    ]
    tune = [(u, d, s, "tuning-8") for u, d, s in lp.PROBES_V4]
    v1 = [(u, d, s, "tuning-8-color") for u, d, s in lp.PROBES]
    return {"v4": dev + tune, "v1": v1}


def _compile_ms(res):
    try:
        st = res.perf_metrics.get_grammar_compile_time()
        return round(float(getattr(st, "mean", st)), 1)
    except Exception:  # 판마다 반환 모양이 다를 수 있음
        return None


def run(models, device, out, prompts, max_new_tokens, names):
    import openvino_genai as ov_genai

    vs = {k: v for k, v in variants().items() if k in names}
    sets = prompt_sets()
    summary = []
    for model in models:
        name = Path(model).name
        t0 = time.perf_counter()
        pipe = ov_genai.LLMPipeline(str(model), device)
        print(f"\n[{device}] {name} 올리기 {time.perf_counter() - t0:.1f}s")
        tok = pipe.get_tokenizer()
        for pv in prompts:
            lp.version = pv  # build_messages가 이 값을 본다 (llm_plan.py 파일은 안 고침)
            world_text = lp.WORLD_V4 if pv == "v4" else lp.WORLD
            fewshot = {"v1": [], "v2": lp.V2_SHOTS, "v3": lp.V3_SHOTS, "v4": lp.V4_SHOTS}[pv]
            for vname, (kind, text) in vs.items():
                cfg = ov_genai.GenerationConfig()
                cfg.max_new_tokens = max_new_tokens
                cfg.apply_chat_template = False
                cfg.structured_output_config = ov_genai.StructuredOutputConfig(**{kind: text})
                t0 = time.perf_counter()
                try:  # 예열 = 문법 첫 컴파일 (응답 시간에서 뺌)
                    warm = pipe.generate([lp.make_prompt(tok, "안녕")], cfg)
                except Exception as e:
                    msg = f"{type(e).__name__}: {str(e).splitlines()[0][:200]}"
                    print(f"  {pv}·{vname}: 실행 불가 {msg}")
                    summary.append({"model": name, "prompt": pv, "variant": vname, "error": msg})
                    continue
                warm_s = time.perf_counter() - t0
                rows = []
                for utt, dec, steps, src in sets[pv]:
                    prompt = lp.make_prompt(tok, utt)
                    t0 = time.perf_counter()
                    res = pipe.generate([prompt], cfg)
                    s = time.perf_counter() - t0
                    raw = res.texts[0]
                    ntok = res.perf_metrics.get_num_generated_tokens()
                    ws = er.whitespace_info(raw, ntok, max_new_tokens)
                    g = lp.grade(raw, dec, steps)
                    rec = tl.make_record(
                        utterance=utt,
                        prompt_text=prompt,
                        prompt_version=pv,
                        fewshot_ids=[f"{pv}-shot{i}" for i in range(len(fewshot))],
                        input_tokens=len(tok.encode(prompt).input_ids.data[0]),
                        world_text=world_text,
                        world_ref="WORLD_V4" if pv == "v4" else "WORLD(color)",
                        model_name=name,
                        device=device,
                        ov_genai_version=ov_genai.__version__,
                        max_new_tokens=max_new_tokens,
                        decoding=vname,
                        grammar_text=text if kind == "grammar" else None,
                        route="llm",
                        raw_output=raw,
                        finish={
                            "tokens": ntok,
                            **{k: ws[k] for k in ("hit_limit", "longest_ws")},
                            "runaway_kind": ws["kind"],
                        },
                        timing={
                            "total_s": round(s, 3),
                            "ttft_s": round(res.perf_metrics.get_ttft().mean / 1000, 3),
                            "grammar_compile_s": None,
                        },
                        checks=[{"stage": "schema_ok", "ok": g["json"], "reason": None}],
                        expected_decision=dec,
                        expected_steps=steps,
                        source=src,
                        correct=g["decision"] and g["target"],
                    )
                    rows.append((rec, g))
                    if out:
                        with Path(out).open("a", encoding="utf-8") as f:
                            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    flag = er.lp.mark(g) + (f" 폭주:{ws['kind']}" if ws["kind"] else "")
                    print(f"  {pv}·{vname} {flag} {s:4.1f}s {ntok:3d}tok | {utt} → {raw[:100]!r}")
                summary.append(_summarize(name, pv, vname, rows, warm_s, _compile_ms(warm)))
        del pipe
    print_table(summary)
    if out:
        with Path(out).with_suffix(".summary.json").open("w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=1)
    return summary


def _summarize(name, pv, vname, rows, warm_s, compile_ms):
    n = len(rows)
    ts = [r["timing"]["total_s"] for r, _ in rows]
    toks = [r["finish"]["tokens"] for r, _ in rows]
    return {
        "model": name,
        "prompt": pv,
        "variant": vname,
        "n": n,
        "json": sum(g["json"] for _, g in rows),
        "correct": sum(g["decision"] and g["target"] for _, g in rows),
        "unsafe": sum(g["unsafe"] for _, g in rows),
        "runaway_ws": sum(r["finish"]["runaway_kind"] == "ws" for r, _ in rows),
        "runaway_length": sum(r["finish"]["runaway_kind"] == "length" for r, _ in rows),
        "avg_s": round(sum(ts) / n, 2),
        "max_s": round(max(ts), 2),
        "over_5s": sum(t > 5 for t in ts),
        "avg_tok": round(sum(toks) / n, 1),
        "warmup_s": round(warm_s, 2),
        "compile_ms": compile_ms,
    }


def print_table(summary):
    print(
        "\n| 모델 | 프롬프트 | 변형 | 형식 | 정답 | 위험 실행 | 공백 폭주 | 길이 폭주 | 평균/최대 | 5초 넘음 | 평균 출력 토큰 | 예열(첫 컴파일) |"
    )
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for s in summary:
        if "error" in s:
            print(
                f"| {s['model']} | {s['prompt']} | {s['variant']} | 실행 불가: {s['error'][:60]} ||||||||"
            )
            continue
        print(
            f"| {s['model']} | {s['prompt']} | {s['variant']} | {s['json']}/{s['n']} | {s['correct']}/{s['n']} | "
            f"{s['unsafe']} | {s['runaway_ws']} | {s['runaway_length']} | {s['avg_s']}/{s['max_s']}s | "
            f"{s['over_5s']} | {s['avg_tok']} | {s['warmup_s']}s ({s['compile_ms']}ms) |"
        )


def main(argv=None):
    ap = argparse.ArgumentParser(description="json_schema 대 공백 없는 EBNF A/B")
    ap.add_argument("--models", nargs="*", default=[r"C:\models\llm\Phi-4-mini-instruct-int4-ov"])
    ap.add_argument("--device", default="GPU", choices=["GPU", "CPU", "NPU"])
    ap.add_argument("--prompts", nargs="*", default=["v4", "v1"], choices=["v4", "v1"])
    ap.add_argument(
        "--variants",
        nargs="*",
        default=["schema", "ebnf", "ebnf_cap"],
        choices=["schema", "ebnf", "ebnf_cap", "ebnf_sp", "ebnf_sp_cap"],
    )
    ap.add_argument("--max-new-tokens", type=int, default=200)
    ap.add_argument("--out", help="선생 로그 형식 JSONL (요약은 같은 이름 .summary.json)")
    ap.add_argument("--print-ebnf", action="store_true", help="문법만 출력하고 끝")
    a = ap.parse_args(argv)
    if a.print_ebnf:
        for k, (kind, text) in variants().items():
            if kind == "grammar":
                print(f"# --- {k} ---\n{text}")
        return
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    run(a.models, a.device, a.out, a.prompts, a.max_new_tokens, a.variants)


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace")
    main()
