# ruff: noqa: E501  — 화면 안내 문장(한글)과 표 데이터가 길어서 이 화면 파일만 줄 길이 검사를 풉니다 (spikes/ 와 같은 이유)
"""99 자율 모드 — 실제 파이프라인 (Issue #70).

켜기 → 0-5 시작 전 점검(실제) → 전부 켜짐. 그 뒤:
- 귀: 마이크로 말하면 Whisper → 글자 (또는 키보드)
- 생각: 소형 언어 모델 → Plan JSON → 안전 검사(logic.gate_plan)
- 확인 모드면 묻고, '응' 이면 등록된 Skill 실행 (app/skills/registry.py, World State · 연결된 팔로워를 넘김).
  Skill 이 아직 없으면 'UNAVAILABLE', World State 가 없으면 팔을 움직이지 않고 'HOLD' 로 기록 (#10 · #14 · #180).
  실행 직전 지금 World State 로 다시 검사하고, 손 감지가 안 돌면 실행하지 않는다 (#180).
- 눈: 위 카메라(보정 있으면)로 조립 줄 A1~A6 색을 지켜보다가 놓인 색이 기대와 다르면 묻기 (D-14),
       작업 구역에 손이 보이면 움직이던 팔을 세움 (안전 보조).
켰다 끈 한 번 = 세션 → logs/sessions/<이름>.jsonl. 모든 시간은 실제로 잰 값. 가짜 사건 없음.
"""

from __future__ import annotations

import hashlib
import json
import re
import time

import streamlit as st

from app.skills import registry as sk
from app.ui import ai
from app.ui import devices as dv
from app.ui import logic as lg
from app.ui import pages_common as pc
from app.ui import pages_think as pt
from app.ui import slots as sl
from app.ui import widgets as w
from app.vision import calib as cb

NAME_RE = re.compile(r"^[0-9A-Za-z가-힣_\-]{1,40}$")
HAND_FRESH_S = 4.0  # 손 감지(_eyes, 1.5초마다)가 이만큼 안 돌았으면 팔을 움직이지 않는다 (#180)


def _stream_df(stream):
    return [
        {
            "초": s["at"],
            "단계": lg.KIND_KO.get(s["k"], s["k"]),
            "상태": s["f"],
            "내용": s["t"],
            "ms": s.get("ms") or "",
        }
        for s in stream
    ]


def _fsm(cur: str) -> str:
    return " · ".join(f"**:blue-background[{f}]**" if f == cur else f for f in lg.FSMS)


def _add(L, k, f, t, ms=None, **kw):
    L["fsm"] = f
    L["stream"].append(
        {"at": round(time.time() - L["t0"], 1), "k": k, "f": f, "t": t, "ms": ms, **kw}
    )


def _event(L, label, res, lat, asked=0):
    total = sum(v for v in lat.values() if v) if lat.get("motion") is not None else None
    L["events"].append(
        {"t": w.now(), "label": label, "res": res, "lat": lat, "total": total, "asked": asked}
    )
    w.add_trial(f"자율: {label}", "SUCCESS" if res == "OK" else res, (total or 0) / 1000, "auto")


def _skill_why(r) -> str:
    obs = r.observations or {}
    return " · ".join(str(x) for x in (r.failure_code, obs.get("reason"), obs.get("error")) if x)


def _hand_watching(L) -> bool:
    """손 감지가 최근에 실제로 돌았는가 (위 카메라 · 프레임 · 손 모델이 다 있어야 _eyes 가 표시)."""
    return time.time() - L.get("hand_at", 0.0) <= HAND_FRESH_S


def _hold(L, p: dict, asked: int, why: str) -> None:
    _add(L, "act", "HOLD", f"실행 안 함: {why}")
    _event(L, p["text"], "FAILED", dict(p["lat"], motion=None), asked)


def _start_skills(L, p: dict, asked: int) -> None:
    """Plan 단계를 별도 스레드에서 실행한다 (#180, app/skills/registry.py).

    화면이 기다리지 않으므로 도는 동안에도 ■ 정지(왼쪽) · 손 감지 정지(_eyes)가 처리된다.
    World State (ss["world_state"], #14) 와 연결된 팔로워는 여기서 읽어 넘긴다 (스레드는 화면 상태를 안 읽음).
    결과는 _job_watch 가 받아 기록한다.
    """
    prev = L.get("job")
    if prev is not None:
        if not prev["m"]["done"]:
            _add(L, "act", "HOLD", "실행 안 함: 앞 실행이 아직 도는 중")
            _event(L, p["text"], "FAILED", dict(p["lat"], motion=None), asked)
            return
        _finish_skills(L)  # 끝났지만 아직 기록 안 한 앞 실행을 먼저 기록 (덮어쓰지 않게)
    if st.session_state.get("estop"):
        _add(L, "act", "ESTOP", "비상 정지 — 실행 안 함")
        _event(L, p["text"], "ESTOP", dict(p["lat"], motion=None), asked)
        return
    if not _hand_watching(L):
        # 손 감지 없이 팔을 움직이지 않는다 (사용자 결정, #180)
        _hold(L, p, asked, "손 감지가 안 돌아요 (위 카메라 · 손 모델 확인, 0-7)")
        return
    # 확인을 기다리는 사이 작업대가 바뀌었을 수 있다 → 지금 World State 로 다시 검사하고 그 결과로 실행
    world = st.session_state.get("world_state")
    g = pt.regate(p["text"], p["plan"], p.get("check", True), world)
    if g["v"] != "OK":
        _hold(L, p, asked, f"지금 작업대로 다시 검사 → {g['v']} {g.get('code') or ''} {g['msg']}")
        return
    checked = g.get("checked")
    if checked is None and world is not None:
        # 공통 Gate 가 검사한 계획(물건 종류 → 물건 하나)이 없으면 실행하지 않음
        _hold(L, p, asked, "지금 작업대(World State)로 검사하지 않은 계획 — 다시 말해 주세요")
        return
    # 실행은 공통 Gate 가 검사한 계획으로 (물건 종류 → 물건 하나). World State 가 없으면 어차피 HOLD.
    steps = list((checked or p["plan"])["steps"])
    # 팔 고르기는 자리 잡기와 같은 잠금 안에서 (그 사이 다른 탭이 원격조작을 켜지 않게)
    started, m = dv.start_job(
        f"자율: {p['text']}",
        lambda cancelled, arms: sk.run_steps(steps, world, arms, cancelled),
        pick=dv.skill_arms,
    )
    if started != "STARTED":
        _add(L, "act", "HOLD", "실행 안 함: 다른 동작이 도는 중")
        _event(L, p["text"], "FAILED", dict(p["lat"], motion=None), asked)
        return
    L["job"] = {"m": m, "p": p, "asked": asked, "steps": steps}
    _add(L, "act", "EXECUTE", f"실행 시작: 단계 {len(steps)}개 (■ 정지로 언제든 멈춤)")


def _finish_skills(L) -> None:
    """끝난 실행의 단계별 결과를 기록한다."""
    job = L.pop("job")
    m, p, asked = job["m"], job["p"], job["asked"]
    statuses = []
    for step, r in zip(job["steps"], m["out"] or [], strict=False):
        args = step.get("args") or {k: step.get(k) for k in ("object_id", "slot_id") if step.get(k)}
        status = "ESTOP" if r.failure_code == "ESTOP" else r.status
        statuses.append(status)
        why = _skill_why(r)
        msg = (
            "Skill 구현 전 (app/skills, #10)"
            if status == "UNAVAILABLE"
            else f"{status} ({why})"
            if why
            else status
        )
        _add(
            L,
            "act",
            "EXECUTE" if status == "SUCCESS" else "HOLD",
            f"실행: {step['skill']}({json.dumps(args, ensure_ascii=False)}) → {msg}",
            None if status == "UNAVAILABLE" else int((r.finished_at - r.started_at) * 1000),
        )
    if m["error"]:
        _add(L, "act", "HOLD", f"실행 오류: {m['error']}")
        statuses.append("FAILED")
    if m.get("lost"):  # 화면 소식이 끊겨 감시 스레드가 팔을 세움 (탭 닫힘 · 연결 끊김)
        st.session_state.estop = True
        _add(L, "act", "ESTOP", "화면 연결이 끊겨 팔 정지 (사람이 확인 후 '정지 풀기')")
    lat = dict(p["lat"], motion=m["ms"] if statuses and statuses[0] == "SUCCESS" else None)
    res = (
        "OK"
        if statuses and all(s == "SUCCESS" for s in statuses)
        else statuses[-1]
        if statuses
        else "FAILED"
    )
    _add(L, "say", "DONE" if res == "OK" else "HOLD", f"결과: {res}")
    _event(L, p["text"], res if res in ("OK", "ESTOP", "UNAVAILABLE") else "FAILED", lat, asked)


def _on_live_page(ss, L) -> bool:
    """지금 화면이 이 자율 모드 화면(99-1 켜기)인가."""
    return (
        ss.get("sec") == "task"
        and ss.get("grp") == 99
        and ss.get("item") != "sessions"
        and ss.get("task") == L["task"]
    )


def guard_away() -> None:
    """자율 실행이 도는데 자율 모드 화면이 아니면 팔을 세운다 (#180, 한방이 매번 부름).

    손 감지 정지(_eyes)와 결과 기록(_job_watch)은 그 화면에서만 돈다. 화면을 떠난 채로 팔이
    계속 움직이지 않게 ■ 정지와 같은 일을 한다. 결과는 그 화면으로 돌아오면 기록된다.
    """
    ss = st.session_state
    L = ss.get("live")
    job = L.get("job") if L else None
    if not job or job["m"]["done"] or job.get("stopped_away") or _on_live_page(ss, L):
        return
    dv.stop_all()
    ss.estop = True
    job["stopped_away"] = True
    _add(
        L,
        "act",
        "ESTOP",
        "자율 화면을 떠나 손 감지가 꺼지므로 팔 정지 (사람이 확인 후 '정지 풀기')",
    )


def _hand_guard(L, job) -> None:
    """실행 중 손 감지가 멈추면 (카메라 끊김 · 프레임 없음) 팔을 한 번 세운다 (#180)."""
    if job["m"]["done"] or job.get("stopped_nohand") or _hand_watching(L):
        return
    dv.stop_all()
    st.session_state.estop = True
    job["stopped_nohand"] = True
    _add(L, "act", "ESTOP", "손 감지가 멈춰 팔 정지 (카메라 확인 후 '정지 풀기')")


@st.fragment(run_every=0.5)
def _job_watch() -> None:
    """도는 실행을 지켜보다 끝나면 기록하고 화면 전체를 다시 그린다."""
    L = st.session_state.get("live")
    job = L.get("job") if L else None
    if not job:
        return
    m = job["m"]
    _hand_guard(L, job)
    dv.job_beat(m)  # 이 화면이 살아 있음 → 끊기면 감시 스레드가 팔을 세운다
    if not m["done"]:
        st.info(f"실행 중 {time.time() - m['t0']:.0f}초 — 멈추려면 왼쪽 ■ 정지")
        return
    _finish_skills(L)
    st.rerun()


def _handle_utterance(L, text: str, asr_ms: int | None, device: str) -> None:
    _add(L, "hear", "OBSERVE", f'들음: "{text}"', asr_ms)
    r = pt.run_pipeline(text, device, asr_ms)
    _add(
        L,
        "plan",
        "PLAN",
        "계획: "
        + (
            json.dumps(r["plan"], ensure_ascii=False)
            if r["plan"]
            else f"JSON 아님 ({r['raw'][:60]})"
        ),
        r["lat"]["plan"],
    )
    _add(
        L,
        "gate",
        "VALIDATE",
        f"안전 검사: {r['v']}"
        + (f" — {r['at']}번 {r['code']} {r['msg']}" if r["v"] != "OK" else " (8/8)"),
        r["lat"]["gate"],
        bad=r["v"] == "REJECT",
    )
    lat = {"asr": asr_ms, "plan": r["lat"]["plan"], "gate": r["lat"]["gate"]}
    if r["v"] == "REJECT":
        _add(L, "say", "IDLE", f'로봇 말: "{r["msg"]}"')
        _event(L, text, "REJECT", lat)
        return
    if r["v"] == "ASK":
        _add(L, "ask", "ASK", f'로봇: "{r["msg"]}" (다시 말해 주세요)')
        _event(L, text, "ASK", lat, asked=1)
        return
    L["pending"] = {"text": text, "plan": r["plan"], "check": r.get("check", True), "lat": lat}
    if r["plan"].get("system"):  # 정지 · 단계 진행은 묻지 않고 바로
        _execute(L, asked=0)
        return
    near_h = any(
        (s.get("args") or {}).get("slot_id") == "H" or s["skill"] == "hand_over"
        for s in r["plan"]["steps"]
    )
    conf = w.cfg("confirm")
    if L["mode"] == "auto" and not (near_h and conf["near_h"] == "on"):
        _add(L, "say", "EXECUTE", f'로봇 말: "{r["plan"].get("reply") or "할게요"}" (자동 모드)')
        _execute(L, asked=0)
    else:
        _add(L, "ask", "ASK", f'로봇: "{r["plan"].get("reply") or "이렇게 할까요?"}" — 실행할까요?')


def _execute(L, asked: int) -> None:
    p = L.pop("pending")
    t0 = time.perf_counter()
    sysc = p["plan"].get("system")
    if sysc == "stop":
        dv.stop_all()
        st.session_state.estop = True
        _add(
            L,
            "act",
            "ESTOP",
            "실행: 모든 팔로워 정지 (사람이 확인 후 '정지 풀기')",
            int((time.perf_counter() - t0) * 1000),
        )
        _event(
            L,
            p["text"],
            "STOPPED",
            dict(p["lat"], motion=int((time.perf_counter() - t0) * 1000)),
            asked,
        )
        return
    if sysc == "step_done":
        _add(L, "say", "IDLE", "단계 진행으로 표시 (팔 움직임 없음)")
        _event(L, p["text"], "OK", p["lat"], asked)
        return
    _start_skills(L, p, asked)


@st.fragment(run_every=1.5)
def _eyes() -> None:
    """눈: 조립 줄 색 지켜보기 (D-14) · 작업 구역 손 → 움직이던 팔 정지."""
    ss = st.session_state
    L = ss.get("live")
    if not L or L["task"] != ss.task:
        return
    cam = "top" if dv.cam("top") else None
    if cam is None:
        st.caption("눈: 위 카메라가 연결되지 않아 지켜보지 않음 (0-7)")
        return
    rgb, depth = dv.frame(cam)
    if rgb is None:
        return
    calib = cb.load(cam, w.HANBANG_DIR)
    notes = []
    if ai.model_path("hand"):
        hands = ai.detect_hands(rgb, depth)
        L["hand_at"] = time.time()  # 손 감지가 실제로 돌았음 (_hand_watching)
        if hands and dv.busy():
            dv.stop_all()
            ss.estop = True
            _add(
                L,
                "see",
                "HOLD",
                "봄: 작업 구역에 사람 손 → 움직이던 팔 정지 (사람이 확인 후 '정지 풀기')",
            )
        notes.append(f"손 {len(hands)}")
    order = w.td()["manual"]["order"]
    if calib and order:
        slots = ss.get("slots") or sl.default_slots()
        dets = ai.detect_blocks(rgb, H=calib["H"], slots=slots)
        seen = {x["slot"]: x["color"] for x in dets if x["slot"] and x["slot"].startswith("A")}
        prog = L.setdefault("prog", lg.new_progress(order))
        n = len(prog["placed"])
        sid = f"A{n + 1}"
        frames = w.cfg("progress")["frames"]
        if sid in seen and not prog["ask"] and n < len(prog["order"]):
            cand = L.get("cand") or {"slot": sid, "color": seen[sid], "count": 0}
            cand["count"] = (
                cand["count"] + 1 if cand["slot"] == sid and cand["color"] == seen[sid] else 1
            )
            cand["slot"], cand["color"] = sid, seen[sid]
            L["cand"] = cand
            if cand["count"] >= frames:  # 손 가림을 피하려고 몇 번 연속 같을 때만
                ev = lg.place(prog, seen[sid])
                _add(
                    L,
                    "see",
                    "OBSERVE",
                    f"봄: {sid} 에 {lg.COLORS[seen[sid]]} ({frames}번 연속) → {ev['m']}",
                )
                if ev["k"] == "이탈":
                    _add(
                        L,
                        "ask",
                        "ASK",
                        f'로봇: "{lg.COLORS[prog["ask"]["exp"]]} 차례인데 {lg.COLORS[prog["ask"]["c"]]}을(를) 놓으셨어요. 이대로 갈까요?"',
                    )
                _event(
                    L,
                    f"{sid} {lg.COLORS[seen[sid]]} 놓임",
                    "OK" if ev["k"] == "진행" else "ASK",
                    {"asr": None, "plan": None, "gate": None},
                )
                L.pop("cand", None)
        notes.append(f"조립 줄 {len(prog['placed'])}/{len(prog['order'])}")
    elif not calib:
        notes.append("보정(0-3) 없음 → 조립 줄 지켜보기 꺼짐")
    st.caption("눈: " + " · ".join(notes))


def live() -> None:
    ss, d = st.session_state, w.td()
    L = ss.get("live")
    if L and L["task"] != ss.task:
        st.warning(f"다른 작업({L['task']})에서 자율 모드가 켜져 있습니다. 그쪽에서 먼저 끄세요.")
        return
    if not L:
        st.caption(
            "최종본을 실제로 켜는 곳입니다. 켜면 0-5 시작 전 점검(실제)이 먼저 돌고, 하나라도 문제면 켜지지 않습니다. "
            "켜진 뒤에는 말(마이크 · 키보드)과 카메라로 본 것을 로봇이 실제 모델로 판단합니다. 음성 원본 · 얼굴 사진은 저장하지 않습니다."
        )
        c = w.cfg_box("live", "기본은 확인 모드 · 자동 모드에서도 H 근처는 묻습니다 (3-2 설정)")
        name = st.text_input("세션 이름", placeholder="블록_자율_1차")
        if st.button("▶ 자율 모드 켜기", type="primary"):
            if not NAME_RE.match(name.strip()):
                st.error("세션 이름: 한글·영어·숫자·_·- 로 1~40자 (띄어쓰기 대신 _ )")
                return
            if any(s["name"] == name.strip() for s in d["sessions"]):
                st.error("이미 있는 이름입니다")
                return
            st.markdown("**시작 전 점검 (실제)**")
            checks = pc.run_checks(st.empty())
            bad = [x["점검"] for x in checks if x["결과"] != "정상"]
            if bad:
                st.error("점검에서 문제가 나와 켜지 않았습니다: " + ", ".join(bad))
                return
            ss.live = {
                "task": ss.task,
                "name": name.strip(),
                "mode": c["mode"],
                "t0": time.time(),
                "fsm": "IDLE",
                "events": [],
                "stream": [],
            }
            _add(
                ss.live, "say", "IDLE", "자율 모드 켜짐 — 귀 · 눈 · 생각 · 안전 검사 · 팔 모두 동작"
            )
            st.rerun()
        return

    st.markdown(f"### {L['name']} · 켜짐 · {w.OPT_KO[L['mode']]}")
    st.markdown(_fsm(L["fsm"]))
    stats = lg.session_stats(L["events"])
    m = st.columns(5)
    m[0].metric("켜진 시간", f"{time.time() - L['t0']:.0f}초")
    m[1].metric("사건", stats["events"])
    m[2].metric("해결", stats["ok"])
    m[3].metric("사람이 답한 질문", stats["asked"])
    m[4].metric(
        "말 끝 → 움직임 (중앙값)", f"{stats['median'] / 1000:.1f}초" if stats["median"] else "-"
    )
    _eyes()
    _job_watch()
    dev = ss.get("llm_dev", ai.default_device("llm"))
    if L.get("pending"):
        st.warning(L["stream"][-1]["t"])
        c1, c2 = st.columns(2)
        if c1.button("응", type="primary"):
            _add(L, "hear", "OBSERVE", '사람: "응"')
            _execute(L, asked=1)
            st.rerun()
        if c2.button("아니"):
            p = L.pop("pending")
            _add(L, "say", "IDLE", '로봇 말: "알겠어요, 안 할게요."')
            _event(L, p["text"], "CANCEL", p["lat"], 1)
            st.rerun()
    prog = L.get("prog")
    if prog and prog.get("ask"):
        c1, c2 = st.columns(2)
        if c1.button("이대로", key="pa_keep"):
            _add(L, "say", "IDLE", lg.answer(prog, "keep")["m"])
            st.rerun()
        if c2.button(f"실수 — {lg.COLORS[prog['ask']['exp']]} 줘", key="pa_fix"):
            _add(L, "say", "IDLE", lg.answer(prog, "fix")["m"])
            st.rerun()
    st.markdown("**말하기** — 마이크 또는 키보드 (실제 Whisper · 언어 모델 · 안전 검사)")
    audio = st.audio_input("● 눌러서 말하기", key="live_audio")
    if audio is not None:
        h = hashlib.sha1(audio.getvalue()).hexdigest()
        if ss.get("live_audio_last") != h:
            ss.live_audio_last = h
            r = ai.transcribe(audio.getvalue(), ss.get("asr_dev", ai.default_device("asr")))
            if r["silent"]:
                st.warning("소리가 너무 작아요")
            else:
                with st.spinner("생각하는 중…"):
                    _handle_utterance(L, r["text"], r["ms"], dev)
                st.rerun()
    c1, c2 = st.columns([4, 1])
    text = c1.text_input("키보드로 말하기", key="live_text", placeholder="노랑 블록 줘")
    if c2.button("보내기") and text.strip():
        with st.spinner("생각하는 중…"):
            _handle_utterance(L, text.strip(), None, dev)
        st.rerun()
    st.dataframe(_stream_df(L["stream"][-30:]), hide_index=True, width="stretch")
    if st.button("■ 끄고 저장", type="primary"):
        if L.get("job"):
            # 실행 중에 끄면 손 감지 · 결과 기록이 사라진다 → 먼저 팔을 세우고, 끝난 뒤 다시 끄게 (#180)
            dv.stop_all()
            ss.estop = True
            _add(
                L, "act", "ESTOP", "실행 중에 끄려고 해서 팔 정지 — 실행이 끝나면 다시 '끄고 저장'"
            )
            st.rerun()
        s = {
            "name": L["name"],
            "t": time.strftime("%H:%M", time.localtime(L["t0"])),
            "mode": L["mode"],
            "sec": round(time.time() - L["t0"], 1),
            "events": L["events"],
            "stream": L["stream"],
            "stats": lg.session_stats(L["events"]),
        }
        path = w.LOG_DIR / "sessions" / f"{L['name']}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            for e in L["events"]:
                f.write(
                    json.dumps({"session": L["name"], "task_id": ss.task, **e}, ensure_ascii=False)
                    + "\n"
                )
        d["sessions"].append(s)
        ss.live = None
        ss.sess_pick = len(d["sessions"]) - 1
        ss.item = "sessions"
        st.rerun()


def sessions() -> None:
    ss, d = st.session_state, w.td()
    if not d["sessions"]:
        st.caption("아직 세션이 없습니다. 99-1 에서 켜 보세요.")
        return
    w.table(
        [
            {
                "이름": s["name"],
                "시각": s["t"],
                "방식": w.OPT_KO[s["mode"]],
                "길이 초": s["sec"],
                "사건": s["stats"]["events"],
                "해결": s["stats"]["ok"],
                "말→움직임 중앙값 초": round(s["stats"]["median"] / 1000, 1)
                if s["stats"]["median"]
                else "-",
            }
            for s in d["sessions"]
        ]
    )
    names = [s["name"] for s in d["sessions"]]
    i = names.index(
        st.selectbox("세션 고르기", names, index=min(ss.get("sess_pick", 0), len(names) - 1))
    )
    s = d["sessions"][i]
    st.markdown(f"### {s['name']}")
    w.table(
        [
            {
                "시각": e["t"],
                "사건": e["label"],
                "결과": e["res"],
                "음성 인식": e["lat"].get("asr") or "-",
                "계획": e["lat"].get("plan") or "-",
                "검사": e["lat"].get("gate") or "-",
                "움직임": e["lat"].get("motion") or "-",
                "합계 초": round(e["total"] / 1000, 1) if e["total"] else "-",
                "질문": e["asked"],
            }
            for e in s["events"]
        ],
        "사건 없이 끈 세션입니다.",
    )
    st.caption(
        "단위 ms · REJECT = 안전 검사가 막음 · ASK = 되물음 · UNAVAILABLE = Skill 구현 전 · CANCEL = 사람이 '아니' · 음성 원본은 저장 안 함"
    )
    ph_f, ph = st.empty(), st.empty()
    if st.button("▶ 다시 보기 (기록된 흐름)"):
        shown = []
        for step in s["stream"]:
            shown.append(step)
            ph_f.markdown(_fsm(step["f"]))
            ph.dataframe(_stream_df(shown[-25:]), hide_index=True, width="stretch")
            time.sleep(0.25)
    else:
        ph.dataframe(_stream_df(s["stream"]), hide_index=True, width="stretch")
    w.save_bar(
        "session",
        "자율 모드 세션",
        "말 → 해결까지 사건 · 실제 걸린 시간",
        {k: v for k, v in s.items() if k != "stream"},
        rows=[
            ("사건", str(s["stats"]["events"])),
            ("해결", str(s["stats"]["ok"])),
            (
                "말→움직임 중앙값(ms)",
                str(s["stats"]["median"]) if s["stats"]["median"] else "(확인 필요)",
            ),
        ],
    )
