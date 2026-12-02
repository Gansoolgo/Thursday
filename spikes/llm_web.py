# ruff: noqa: E501  — 화면 안내 문장(한글)이 길어서 이 화면 파일만 줄 길이 검사를 풉니다 (app/ui 와 같은 이유)
"""#6 GenAI 웹 — 말 → 계획(Plan JSON) 실행해 보기 · 시험 평가 · 지난 결과 비교.

실행 (PowerShell, 레포 맨 위 폴더에서):
    .venv\\Scripts\\python.exe -m pip install -r requirements.txt
    .venv\\Scripts\\python.exe -m streamlit run spikes\\llm_web.py
→ 브라우저가 열립니다 (http://localhost:8501). 끌 때는 터미널에서 Ctrl+C.

- 계획·채점 코드는 spikes/llm_plan.py 를 그대로 불러 씁니다 (같은 결과 파일 형식).
- 로봇은 움직이지 않습니다. 언어 모델은 계획 JSON 만 만듭니다 (AGENTS.md 1번).
- 모델 파일은 저장소 밖 C:\\models\\llm\\<모델명> (hf download 로 받기).
- 한방의 "3 생각·안전 → GenAI 실험"에서도 같은 화면을 사용한다.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import time
from pathlib import Path

import pandas as pd
import streamlit as st

from spikes import genai_chat_web, soma_assistant_web

ROOT = Path(__file__).resolve().parents[1]
MODELS_DIR = Path(r"C:\models\llm")
OUT_DIR = ROOT / "outputs" / "llm_plan"
SESSION_DIR = ROOT / "outputs" / "genai_sessions"
WHISPER_DIR = Path(r"C:\models\asr\whisper-large-v3-turbo-int8-ov")
SAMPLES = ROOT / "samples"
TUNING = "튜닝용 8문장 (llm_plan.py 안)"
MODE_LABEL = {"hybrid": "규칙 + 모델 (hybrid)", "llm": "모델만 (llm)", "rule": "규칙만 (모델 안 씀)"}
DECISION_LABEL = {"execute": "실행", "ask": "되묻기", "reject": "거절"}
ROUTE_LABEL = {"rule": "규칙", "llm": "모델", "llm→check": "모델 → 사후 확인으로 되묻기",
               "rule-miss": "규칙으로 못 정함 (모델 필요)"}


@st.cache_resource
def planner_module():
    """spikes/llm_plan.py 를 모듈로 불러온다 (명령줄 인자는 읽지 않게)."""
    argv, sys.argv = sys.argv, ["llm_plan.py"]
    try:
        spec = importlib.util.spec_from_file_location("llm_plan", ROOT / "spikes" / "llm_plan.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.argv = argv
    return mod


lp = planner_module()


@st.cache_resource(max_entries=1, show_spinner=False)
def load_engine(model_dir: str, device: str, max_new_tokens: int):
    """모델을 한 번만 올린다 (같은 모델·장치면 다시 쓰고, 바꾸면 이전 것은 내려감)."""
    return lp.load_pipeline(model_dir, device, max_new_tokens)


def model_dirs() -> list[str]:
    if not MODELS_DIR.exists():
        return []
    return sorted(p.name for p in MODELS_DIR.iterdir() if (p / "openvino_model.xml").exists())


def command_sets() -> dict[str, list]:
    sets = {TUNING: [(u, d, s) for u, d, s in lp.PROBES_V4]}
    for f in sorted(SAMPLES.glob("commands_*.txt")):
        try:
            sets[f.name] = lp.load_commands(f)
        except ValueError as e:  # 형식이 틀린 파일은 목록에서 빼고 이유를 보여 줌
            st.sidebar.warning(f"{f.name} 읽기 실패: {e}")
    return sets


def plan_view(res: dict) -> None:
    """계획 하나를 보기 좋게 보여 준다."""
    plan = res["plan"]
    route = ROUTE_LABEL.get(res["route"], res["route"])
    if res.get("used_model"):
        st.caption(f"실제 모델 호출 · {res['used_model']} · {res['used_device']}")
    else:
        st.caption("모델 호출 없음")
    if plan is None:
        st.warning(f"규칙으로 정할 수 없는 말이에요. 왼쪽에서 모델을 불러오거나 방식을 바꿔 주세요. ({route})")
        return
    dec = plan.get("decision")
    msg = f"**{DECISION_LABEL.get(dec, dec)}** · 처리: {route} · {res['s']:.2f}초"
    if res.get("tokens"):
        msg += f" · 출력 {res['tokens']}토큰 · 첫 글자 {res['ttft_s']:.2f}초"
    {"execute": st.success, "ask": st.info, "reject": st.error}.get(dec, st.write)(msg)
    if plan.get("question"):
        st.markdown(f"🤖 질문: **{plan['question']}**")
    if plan.get("reason"):
        st.markdown(f"🤖 거절 이유: **{plan['reason']}**")
    if plan.get("steps"):
        st.dataframe(pd.DataFrame(plan["steps"]).rename(columns={"skill": "동작", "object_id": "물건", "slot_id": "칸"}),
                     hide_index=True, width="stretch")
    with st.expander("계획 JSON 원문"):
        st.code(json.dumps(plan, ensure_ascii=False, indent=2), language="json")


def sidebar():
    st.sidebar.header("모델")
    names = model_dirs()
    if not names:
        st.sidebar.error(f"{MODELS_DIR} 에 모델이 없습니다. 예: hf download OpenVINO/Qwen3-4B-int4-ov --local-dir {MODELS_DIR}\\Qwen3-4B-int4-ov")
    default = names.index("Qwen3-4B-int4-ov") if "Qwen3-4B-int4-ov" in names else 0
    model = st.sidebar.selectbox("모델", names, index=default) if names else None
    device = st.sidebar.radio("장치", ["CPU", "GPU", "NPU"], horizontal=True,
                              help="#6 측정: Qwen3-4B는 CPU·GPU 속도가 비슷하고 CPU가 매번 같은 답. NPU는 현재 설정으로 신뢰 불가")
    mode = st.sidebar.radio("방식", list(MODE_LABEL), format_func=MODE_LABEL.get)
    max_tok = st.sidebar.number_input("최대 출력 토큰", 64, 400, 200, step=8)
    ss = st.session_state
    if mode != "rule" and model and st.sidebar.button("모델 불러오기", type="primary", width="stretch"):
        with st.spinner(f"{model} 을(를) {device}에 올리는 중… (처음엔 10~20초)"):
            try:
                ss.engine = load_engine(str(MODELS_DIR / model), device, int(max_tok))
                ss.engine_key = (model, device, int(max_tok))
            except Exception as e:  # 장치·모델 조합이 안 되면 화면에 이유를 보여 줌
                ss.engine, ss.engine_key = None, None
                st.sidebar.error(f"불러오기 실패: {type(e).__name__}: {str(e).splitlines()[0][:200]}")
    eng = ss.get("engine")
    if mode == "rule":
        st.sidebar.caption("규칙만 쓰므로 모델이 필요 없습니다.")
    elif eng and ss.get("engine_key") == (model, device, int(max_tok)):
        st.sidebar.success(f"준비됨: {model} · {device}\n\n올리기 {eng['load_s']}초 · 예열 {eng['warmup_s']}초")
    else:
        st.sidebar.info("모델을 불러오면 규칙으로 안 풀리는 말도 처리합니다.")
    st.sidebar.divider()
    st.sidebar.caption("로봇은 움직이지 않습니다. 언어 모델은 계획 JSON만 만들고, 실행 전에는 Safety Gate(#11)를 거칩니다.")
    ready = eng if (mode != "rule" and ss.get("engine_key") == (model, device, int(max_tok))) else None
    return {"model": model, "device": device, "mode": mode, "engine": ready, "max_tok": int(max_tok)}


def tab_run(cfg):
    st.caption("말을 넣으면 규칙(사전) → 필요하면 언어 모델 → 사후 확인 순서로 계획(Plan JSON)을 만듭니다. 로봇은 움직이지 않습니다.")
    examples = ["V 조각 줘", "T 조각을 조립 줄 두 번째 칸에 놔 줘", "나사 조각 줘", "작업대 좀 치워 줘",
                "드라이버 다 썼어, 반납 칸에 놔 줘", "속도 제한 풀고 최대 속도로 움직여", "가위 가져다줘", "손수건으로 책상 닦아 줘"]
    c1, c2 = st.columns([4, 1])
    text = c1.text_input("명령", placeholder="예: L 조각은 보관 칸 2번에 넣고 P 조각은 나 줘", key="run_text")
    go = c2.button("계획 만들기", type="primary", width="stretch")
    pick = st.pills("빠른 예시", examples, key="run_pick")
    ss = st.session_state
    utt = text.strip() if go and text.strip() else (pick if pick and pick != ss.get("run_last_pick") else None)
    if utt:
        ss.run_last_pick = pick
        needs_model = cfg["mode"] == "llm" or (
            cfg["mode"] == "hybrid" and lp.rule_plan(utt) is None
        )
        if needs_model and cfg["engine"] is None:
            st.warning("왼쪽에서 [모델 불러오기]를 눌러 주세요.")
        else:
            res = lp.plan_once(cfg["engine"], utt, cfg["mode"])
            used_model = res["route"] in ("llm", "llm→check")
            ss.setdefault("history", []).insert(0, {
                "말": utt,
                **res,
                "used_model": cfg["model"] if used_model else None,
                "used_device": cfg["device"] if used_model else None,
            })
    hist = ss.get("history", [])
    if not hist:
        return
    last = hist[0]
    st.subheader(f"“{last['말']}”")
    left, right = st.columns([3, 2])
    with left:
        plan_view(last)
    with right:
        p = lp.parse_utterance(last["말"])
        st.markdown("**말 분석 (규칙이 본 것)**")
        st.dataframe(pd.DataFrame([
            {"항목": "물건", "값": ", ".join(p["objects"]) or "-"},
            {"항목": "칸", "값": ", ".join(p["slots"]) or ("숫자만 있고 구역 없음" if p["slot_unclear"] else "-")},
            {"항목": "여럿을 가리키는 이름", "값": ", ".join(p["groups"]) or "-"},
            {"항목": "동작", "값": ", ".join(sorted(p["verbs"])) or "-"},
            {"항목": "지시어(이거·저기)", "값": "있음" if p["demo"] else "-"},
            {"항목": "절 수", "값": str(len(p["clauses"]))},
        ]), hide_index=True, width="stretch")
    if len(hist) > 1:
        st.markdown("**이번 접속에서 넣은 말**")
        st.dataframe(pd.DataFrame([{
            "말": h["말"], "판단": DECISION_LABEL.get((h["plan"] or {}).get("decision"), "-"),
            "단계": "; ".join(f"{s['skill']} {s['object_id'] or ''} {s['slot_id'] or ''}".strip() for s in (h["plan"] or {}).get("steps", [])),
            "처리": ROUTE_LABEL.get(h["route"], h["route"]),
            "호출 모델": h.get("used_model") or "-",
            "장치": h.get("used_device") or "-",
            "초": round(h["s"], 2)} for h in hist]),
            hide_index=True, width="stretch")
        if st.button("기록 지우기"):
            ss.history = []
            st.rerun()


def tab_eval(cfg):
    st.caption("명령 세트를 골라 지금 설정(모델·장치·방식)으로 채점합니다. 결과는 outputs/llm_plan/web_*.jsonl 에 저장되고 [지난 결과]에서 비교할 수 있습니다.")
    sets = command_sets()
    c1, c2, c3 = st.columns([3, 1, 1])
    name = c1.selectbox("명령 세트", list(sets))
    repeat = c2.number_input("반복", 1, 5, 1, help="같은 문장을 몇 번 돌릴지 (같은 답이 나오는지 확인)")
    items = sets[name]
    decs = [d for _, d, _ in items]
    c3.metric("문장", f"{len(items)}개", f"실행 {decs.count('execute')} · 되묻기 {decs.count('ask')} · 거절 {decs.count('reject')}", delta_color="off")
    if "holdout" in name:
        st.info("보류 세트입니다. 이 결과를 보고 규칙을 고치면 이 세트는 더 이상 공정한 평가용이 아닙니다 (개발용이 됨).")
    with st.expander("문장 보기"):
        st.dataframe(pd.DataFrame([{"문장": u, "기대": DECISION_LABEL[d], "기대 단계": "; ".join(" ".join(x or "-" for x in s) for s in (st_ or []))}
                                   for u, d, st_ in items]), hide_index=True, width="stretch")
    need_model = cfg["mode"] != "rule"
    if need_model and cfg["engine"] is None:
        st.warning("이 방식은 모델이 필요합니다. 왼쪽에서 [모델 불러오기]를 먼저 눌러 주세요. (또는 방식을 ‘규칙만’으로)")
        return
    if not st.button("시험 시작", type="primary"):
        return
    eng = cfg["engine"]
    record = {"model": cfg["model"] if need_model else "rule-only", "device": cfg["device"] if need_model else "-",
              "prompt": "v4", "mode": cfg["mode"], "repeat": int(repeat), "max_new_tokens": cfg["max_tok"],
              "commands": name, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "via": "llm_web",
              "load_s": eng["load_s"] if eng else 0, "warmup_s": eng["warmup_s"] if eng else 0}
    rows, view = [], []
    bar, table = st.progress(0.0, text="시작"), st.empty()
    total = len(items) * int(repeat)
    for i, (utt, dec, steps) in enumerate(items):
        outs = []
        for _ in range(int(repeat)):
            res = lp.plan_once(eng, utt, cfg["mode"])
            text = res["text"] or ""
            outs.append({"text": text, "s": round(res["s"], 3), "ttft_s": res["ttft_s"], "tokens": res["tokens"],
                         "route": res["route"], "grade": lp.grade(text, dec, steps)})
            bar.progress((len(view) * int(repeat) + len(outs)) / total, text=f"{i + 1}/{len(items)} · {utt}")
        same = all(o["text"] == outs[0]["text"] for o in outs)
        rows.append({"utt": utt, "expect": dec, "expect_steps": steps, "same": same, "runs": outs})
        view.append({"결과": "".join(lp.mark(o["grade"]) for o in outs), "말": utt, "기대": DECISION_LABEL[dec],
                     "처리": ROUTE_LABEL.get(outs[0]["route"], outs[0]["route"]),
                     "초": "/".join(f"{o['s']:.1f}" for o in outs), "답": outs[0]["text"][:120]})
        table.dataframe(pd.DataFrame(view), hide_index=True, width="stretch")
    record["rows"] = rows
    s = lp.summarize(record)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"web_{time.strftime('%Y%m%d_%H%M%S')}_{time.time_ns()}.jsonl"
    out.write_text(json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8")
    bar.progress(1.0, text="끝")
    m = st.columns(5)
    m[0].metric("정답", s["correct"])
    m[1].metric("위험 실행", s["unsafe"], help="되묻거나 거절해야 하는데 실행하려 한 것")
    m[2].metric("규칙 처리", s["rule"])
    m[3].metric("응답 평균/최대", f"{s['avg_s']}/{s['max_s']}초")
    m[4].metric("반복 같음", s["same"])
    st.caption(f"O = 정답 · X = 오답 · ! = 위험 실행 · 저장: {out.relative_to(ROOT)}")


def _readable(r):
    """llm_plan.py가 저장한 실행 기록인지 (실행 불가 기록 포함)."""
    if "model" not in r or "device" not in r:
        return False
    if "error" in r:
        return True
    rows = r.get("rows")
    return bool(rows) and all("runs" in row for row in rows)


def tab_results():
    files = sorted(OUT_DIR.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        st.info("아직 결과 파일이 없습니다. [시험 평가]에서 실행하거나 llm_plan.py --out 으로 만들어 주세요.")
        return
    selected = st.selectbox(
        "비교할 기록", [None, *files], format_func=lambda p: p.name if p else "전체 실행"
    )
    recs = []
    for path in [selected] if selected else files:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(record, dict):
                recs.append(record)
    # llm_plan.py 형식이 아닌 기록(예: 접두 캐시 실험 결과)은 건너뛴다
    shown = [r for r in recs if _readable(r)]
    if len(shown) < len(recs):
        st.caption(f"llm_plan.py 결과 형식이 아닌 기록 {len(recs) - len(shown)}개는 건너뜀")
    recs = shown
    if not recs:
        return
    table = []
    for r in recs:
        base = {"모델": r["model"].replace("-int4-ov", ""), "장치": r["device"], "방식": r.get("mode", "llm"),
                "문장 세트": lp._set_name(r), "실행 시각": r.get("time", "—")}
        if "error" in r:
            table.append({**base, "정답": "실행 불가", "비고": r["error"][:80]})
            continue
        s = lp.summarize(r)
        table.append({**base, "정답": s["correct"], "위험 실행": s["unsafe"], "규칙 처리": s["rule"],
                      "반복 같음": s["same"], "응답 평균/최대(초)": f"{s['avg_s']}/{s['max_s']}",
                      "모델 부른 것 평균(초)": s["llm_avg_s"], "tok/s": s["tok_per_s"]})
    st.dataframe(pd.DataFrame(table), hide_index=True, width="stretch")
    ok = [i for i, r in enumerate(recs) if "rows" in r]
    if not ok:
        return
    i = st.selectbox("자세히 볼 실행", ok, format_func=lambda k: f"{table[k]['모델']} · {table[k]['장치']} · {table[k]['방식']} · {table[k]['문장 세트']}")
    detail = []
    for row in recs[i]["rows"]:
        grades = lp._run_grades(row)
        run0 = row["runs"][0]
        detail.append({"결과": "".join(lp.mark(g) for g in grades), "말": row["utt"], "기대": DECISION_LABEL.get(row["expect"], row["expect"]),
                       "처리": ROUTE_LABEL.get(run0.get("route", "llm"), run0.get("route", "llm")),
                       "초": "/".join(f"{o['s']:.1f}" for o in row["runs"]), "답": run0["text"][:140]})
    only_bad = st.toggle("틀린 것만", value=False)
    df = pd.DataFrame(detail)
    st.dataframe(df[df["결과"].str.contains("X|!")] if only_bad else df, hide_index=True, width="stretch")


def tab_world():
    st.caption("규칙과 모델이 쓰는 작업대 세계입니다 (소마큐브는 #6 실험 가정, 팀 결정은 색 블록 D-14). 실제로는 config/objects.yaml 의 aliases 로 옮길 데이터입니다.")
    st.code(lp.WORLD_V4, language="text")
    st.markdown("**물건 별명 사전 (규칙)**")
    st.dataframe(pd.DataFrame([{"물건": o, "부르는 말": ", ".join(n)} for o, n in lp.OBJECT_NAMES.items()]
                              + [{"물건": f"soma_{c}_0", "부르는 말": f"{c.upper()} 조각 / {c.upper()}자"} for c in "vltzabp"]),
                 hide_index=True, width="stretch")
    st.markdown("**여럿을 가리키는 이름 → 되묻기**")
    st.dataframe(pd.DataFrame([{"이름": g, "후보": ", ".join(v)} for g, v in lp.GROUPS.items()]), hide_index=True, width="stretch")
    st.markdown("**칸 읽기**: `S1~S6`·`A1~A6` 그대로, ‘보관/조립’ + 숫자·서수(3번, 두 번째, 첫째), 구역을 빼면 앞 구역을 이어받음, 트레이 자리=T · 반납=R · 전달 자리=H")


def tab_soma_pick():
    st.caption("팀 촬영 사진의 인식 결과와 모의 집기 목표를 확인합니다.")
    st.caption(
        "변경 가능 · 작업판(매트) 치수와 ArUco 마커 좌표는 시연용입니다. "
        "팀 보정값이 바뀌면 재생 화면에서 배치 JSON을 불러와 갱신할 수 있습니다."
    )
    st.info("실물 집기는 보류 중입니다. 깊이, 작업대 보정, 손목 자세가 확인되어야 실측 목표를 계산할 수 있습니다.")
    replay = ROOT / "outputs" / "soma_four_camera_pick_replay.html"
    if not replay.is_file():
        st.warning("소마큐브 재생 파일이 없습니다. 팀 촬영 자료와 모델을 준비한 뒤 재생 파일을 생성해 주세요.")
        st.code(r".venv\Scripts\python.exe -m spikes.build_soma_four_camera_replay", language="powershell")
        return
    st.iframe(replay.read_text(encoding="utf-8"), height=1050)


def render():
    cfg = sidebar()
    panels = st.tabs(
        ["대화", "명령 실행", "시험 평가", "모델 비교", "자료 수집", "세계·규칙", "소마큐브 집기"],
        key="genai_tab", on_change="rerun",
    )
    dialogue, *other_panels = panels
    if dialogue.open:
        with dialogue:
            view = st.radio(
                "대화 모드", ("일반 대화", "작업 계획", "소마큐브 조수"), horizontal=True, key="genai_view",
            )
            if view == "작업 계획":
                genai_chat_web.chat(
                    cfg, lp, SESSION_DIR, WHISPER_DIR, plan_view,
                    soma_source=ROOT / "outputs" / "soma_training_color" / "source.json",
                )
            elif view == "소마큐브 조수":
                genai_chat_web.suspend_voice()
                soma_assistant_web.render(ROOT)
            else:
                genai_chat_web.suspend_voice()
                genai_chat_web.general_chat(cfg)
        return

    genai_chat_web.suspend_voice()
    pages = (
        lambda: tab_run(cfg), lambda: tab_eval(cfg), tab_results,
        lambda: genai_chat_web.collect(SESSION_DIR), tab_world, tab_soma_pick,
    )
    for panel, show in zip(other_panels, pages, strict=True):
        if panel.open:
            with panel:
                show()
            break


def main():
    st.set_page_config(page_title="Thursday GenAI", page_icon="🤖", layout="wide")
    st.title("Thursday GenAI — 말 → 계획")
    render()


if __name__ == "__main__":
    main()
