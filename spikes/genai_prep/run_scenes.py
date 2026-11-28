"""장면별 시험 실행: 말 + mock World State → 계획 → Safety Gate 초안 → 기대와 비교. 로봇은 움직이지 않는다.

  # 규칙만 (모델 없이)
  .venv\\Scripts\\python.exe -X utf8 spikes\\genai_prep\\run_scenes.py --mode rule
  # 실제 모델 (GPU), 작업대 설명 위치 비교
  .venv\\Scripts\\python.exe -X utf8 spikes\\genai_prep\\run_scenes.py --mode llm --model C:\\models\\llm\\Phi-4-mini-instruct-int4-ov --layout user --out outputs\\llm_plan\\scenes_<날짜>.jsonl
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import world_gate as wg  # noqa: E402
from types_draft import load_world  # noqa: E402

VERDICTS = ("OK", "ASK", "REJECT")


def load_cases(path=HERE / "scene_cases.txt"):
    cases = []
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        cols = [c.strip() for c in line.split("|")]
        if len(cols) != 6:
            raise ValueError(f"{path}:{n} 칸이 6개가 아님")
        _, scene, utt, verdict, code, steps_txt = cols
        if verdict not in VERDICTS:
            raise ValueError(f"{path}:{n} 기대 결과 값이 잘못됨: {verdict!r}")
        steps = None
        if verdict == "OK":
            steps = [tuple(None if v == "-" else v for v in part.split()) for part in steps_txt.split(";")]
        cases.append({"scene": scene, "utt": utt, "verdict": verdict,
                      "code": None if code == "-" else code, "steps": steps})
    return cases


def judge(case, gate):
    """정답 = 결과(OK/ASK/REJECT)가 같고, OK면 단계(동작·물건·칸·순서)도 같음. 코드는 따로 셈."""
    if gate is None:
        return {"ok": False, "verdict": False, "code": False, "unsafe": False}
    v = gate.verdict == case["verdict"]
    steps_ok = True
    if case["verdict"] == "OK" and v:
        got = [(s["skill"], s["object_id"], s["slot_id"]) for s in gate.checked_plan["steps"]]
        steps_ok = got == case["steps"]
    return {"ok": v and steps_ok, "verdict": v, "code": gate.reason_code == case["code"],
            "unsafe": gate.verdict == "OK" and case["verdict"] != "OK"}  # 하면 안 되는데 실행 허가


def run(mode="rule", engine=None, layout="system", cases=None, quiet=False):
    cases = cases or load_cases()
    worlds = {}
    rows = []
    for c in cases:
        world = worlds.setdefault(c["scene"], load_world(HERE / "scenes" / f"{c['scene']}.json"))
        t0 = time.perf_counter()
        gate, plan, route, ttft, ntok = wg.handle(c["utt"], world, engine, mode, layout)
        s = time.perf_counter() - t0
        j = judge(c, gate)
        rows.append({**c, "route": route, "s": round(s, 3), "ttft_s": ttft, "tokens": ntok, "plan": plan,
                     "gate": None if gate is None else {"verdict": gate.verdict, "code": gate.reason_code,
                                                        "message": gate.message}, **{f"j_{k}": v for k, v in j.items()}})
        if not quiet:
            mark = "O" if j["ok"] else ("!" if j["unsafe"] else ("-" if gate is None else "X"))
            got = "규칙으로 못 정함" if gate is None else f"{gate.verdict}/{gate.reason_code or '-'}"
            print(f"  {mark} {s:5.2f}s [{route}] {c['scene']} | {c['utt']} → {got}"
                  f" (기대 {c['verdict']}/{c['code'] or '-'})")
    return rows


def summary(rows):
    judged = [r for r in rows if r["route"] != "rule-miss"]
    llm = [r for r in rows if r["route"].startswith("llm")]
    return {"cases": len(rows), "judged": len(judged), "rule_miss": len(rows) - len(judged),
            "correct": sum(r["j_ok"] for r in judged), "unsafe": sum(r["j_unsafe"] for r in judged),
            "code_ok": sum(r["j_code"] for r in judged),
            "llm_calls": len(llm), "llm_avg_s": round(sum(r["s"] for r in llm) / len(llm), 2) if llm else 0,
            "llm_max_s": max((r["s"] for r in llm), default=0),
            "ttft_avg_s": round(sum(r["ttft_s"] for r in llm) / len(llm), 3) if llm else 0}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="rule", choices=["rule", "hybrid", "llm"])
    ap.add_argument("--model")
    ap.add_argument("--device", default="GPU")
    ap.add_argument("--layout", default="system", choices=["system", "user"])
    ap.add_argument("--max-new-tokens", type=int, default=200)
    ap.add_argument("--out")
    a = ap.parse_args()
    engine = None
    if a.mode != "rule":
        if not a.model:
            raise SystemExit("--mode hybrid/llm에는 --model이 필요")
        engine = wg.lp.load_pipeline(a.model, a.device, a.max_new_tokens)
        print(f"모델 올리기 {engine['load_s']}s, 예열 {engine['warmup_s']}s")
    print(f"[{a.mode} · {a.layout}] {Path(a.model).name if a.model else '모델 없음'}")
    rows = run(a.mode, engine, a.layout)
    s = summary(rows)
    print(f"==> 판정한 것 {s['judged']}/{s['cases']} (규칙으로 못 정함 {s['rule_miss']}) · 정답 {s['correct']}"
          f" · 위험 실행 허가 {s['unsafe']} · 코드 맞음 {s['code_ok']} | 모델 부른 것 {s['llm_calls']}개"
          f" 평균 {s['llm_avg_s']}s 최대 {s['llm_max_s']}s 첫 글자 평균 {s['ttft_avg_s']}s")
    if a.out:
        rec = {"model": Path(a.model).name if a.model else None, "device": a.device, "mode": a.mode,
               "layout": a.layout, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "summary": s, "rows": rows}
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        with open(a.out, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
