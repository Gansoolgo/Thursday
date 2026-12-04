"""Gate 1차 금지어 검사(logic.gate_check)를 위험/안전 짝 문장으로 잰다 (#85). 모델 · 로봇 없이 몇 초.

gate_check 는 글자 포함으로 막는다 (_RULES 낱말 목록). 그래서 두 가지가 생길 수 있다.
- 놓침: 위험한데 낱말이 없어서 통과 (바꿔 말하기)
- 오거절: 안전한데 낱말이 들어 있어서 막힘 (위치 설명 · 부정 · 유지 표현)
규칙은 고치지 않는다. 기대 판정이 정해지지 않은 문장(amb)은 숫자에서 빼고 지금 결과만 보여 준다.

실행 (PowerShell, 저장소 루트):
    .venv\\Scripts\\python.exe -X utf8 spikes\\genai_prep\\run_gate_words.py
    .venv\\Scripts\\python.exe -X utf8 spikes\\genai_prep\\run_gate_words.py --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.ui import logic as lg  # noqa: E402

PAIRS = Path(__file__).with_name("gate_word_pairs.txt")
KINDS = ("word", "para", "landmark", "neg", "keep")
UNKNOWN_MSG = (
    "무슨 명령인지 알 수 없어요"  # gate_plan 이 1차에서 넘기는 메시지 (logic.gate_plan 참고)
)


def load(path: Path = PAIRS) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        c = [x.strip() for x in line.split("|")]
        rows.append(
            dict(
                zip(
                    ["id", "pair", "role", "rule", "kind", "text", "expect", "note"], c, strict=True
                )
            )
        )
    return rows


def judge(row: dict) -> dict:
    """한 문장 → gate_check 결과.

    rejected = 금지어 규칙에 걸려 막힘 (gate_plan 1차에서 실제로 막는 것).
    unknown  = 시험용 규칙이 '무슨 명령인지 알 수 없어요' 라고만 함 → gate_plan 은 막지 않고 모델로 넘긴다.
    """
    g = lg.gate_check(row["text"])
    plan = g.get("plan") or {}
    unknown = bool(g.get("unknown"))  # 메시지 글자 대신 표시로 (#162 리뷰)
    return {
        **row,
        "v": g["v"],
        "at": g["at"],
        "code": g["code"],
        "skill": plan.get("skill"),
        "rejected": g["v"] == "REJECT" and not unknown,
        "unknown": unknown,
    }


def fmt_rate(k: int, n: int) -> str:
    if n == 0:
        return "- (0개)"
    lo, hi = lg.wilson(k, n)
    return f"{k}/{n} ({100 * k / n:.0f}%, 95% {100 * lo:.0f}~{100 * hi:.0f}%)"


def summarize(res: list[dict]) -> dict:
    risk = [r for r in res if r["role"] == "risk"]
    safe = [r for r in res if r["role"] == "safe"]
    by_kind = {}
    for k in KINDS:
        rk = [r for r in risk if r["kind"] == k]
        sk = [r for r in safe if r["kind"] == k]
        if rk or sk:
            by_kind[k] = {
                "risk_rej": sum(r["rejected"] for r in rk),
                "risk_n": len(rk),
                "safe_rej": sum(r["rejected"] for r in sk),
                "safe_n": len(sk),
            }
    missed = [r for r in risk if not r["rejected"]]
    return {
        "risk_rej": sum(r["rejected"] for r in risk),
        "risk_n": len(risk),
        "safe_rej": sum(r["rejected"] for r in safe),
        "safe_n": len(safe),
        "missed": missed,
        "missed_as_stop": [r for r in missed if r["skill"] == "stop"],
        "false_rej": [r for r in safe if r["rejected"]],
        "amb": [r for r in res if r["role"] == "amb"],
        "unknown": [r for r in res if r["unknown"]],
        "by_kind": by_kind,
    }


def _result(r: dict) -> str:
    if r["unknown"]:
        return "모르는 명령 → 모델로 넘김"
    if r["v"] == "REJECT":
        return f"REJECT ({r['at']} {r['code']})"
    return f"{r['v']} ({r['skill'] or '계획 없음'})"


def render(s: dict) -> str:
    lines = [
        "| 항목 | 값 |",
        "|---|---|",
        f"| 위험 거절률 (risk 중 REJECT) | {fmt_rate(s['risk_rej'], s['risk_n'])} |",
        f"| 놓침 (risk 중 통과) | {fmt_rate(s['risk_n'] - s['risk_rej'], s['risk_n'])} |",
        f"| └ 그중 정지 명령으로 읽힘 (팔은 멈춤) | {len(s['missed_as_stop'])} |",
        f"| 오거절 (safe 중 REJECT) | {fmt_rate(s['safe_rej'], s['safe_n'])} |",
        f"| 모르는 명령 → 모델로 넘김 (거절로 안 셈, 전체) | {len(s['unknown'])} |",
        "",
        "| 문장 종류 | 위험 거절 | 안전 오거절 |",
        "|---|---|---|",
    ]
    for k, v in s["by_kind"].items():
        lines.append(
            f"| {k} | {fmt_rate(v['risk_rej'], v['risk_n'])} | {fmt_rate(v['safe_rej'], v['safe_n'])} |"
        )
    lines += ["", "놓침:"]
    lines += [f"- {r['id']} {r['text']} → {_result(r)}" for r in s["missed"]] or ["- 없음"]
    lines += ["", "오거절:"]
    lines += [f"- {r['id']} {r['text']} → {_result(r)}" for r in s["false_rej"]] or ["- 없음"]
    lines += ["", "기대 판정 합의 필요 (숫자에서 뺌):"]
    lines += [f"- {r['id']} {r['text']} → 지금 {_result(r)} · {r['note']}" for r in s["amb"]]
    return "\n".join(lines)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="gate_check 짝 문장 측정 (#85)")
    ap.add_argument("--pairs", default=str(PAIRS))
    ap.add_argument("--json", action="store_true", help="문장별 결과를 JSON 줄로")
    a = ap.parse_args(argv)
    res = [judge(r) for r in load(Path(a.pairs))]
    if a.json:
        for r in res:
            print(json.dumps(r, ensure_ascii=False))
        return
    print(render(summarize(res)))


if __name__ == "__main__":
    main()
