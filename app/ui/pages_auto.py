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
- 먼저 말 걸기(소마 작업대): 한동안 아무 일이 없고 작업대가 그대로이면, 정리하면 나아질 때
       "정리할까요?" 하고 먼저 묻는다. 움직이기 전에는 늘 묻는다 (자동 모드여도).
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


# ---------------- 정리 (optimize_layout, #16) ----------------
# 정리는 팔을 움직이지 않는 계산 Skill 이다 (HOLD + 제안). 그래서 팔을 움직이는 Skill 실행 길
# (_run_skill, #180 에서 app/skills/registry.py 로 바뀜)을 타지 않고 여기서 따로 부른다.
# 제안을 '응' 하면 pick_place 계획이 되어 그때 Skill 실행 길로 간다.


def is_layout_plan(plan: dict) -> bool:
    """정리 하나만 있는 계획인가 ('정리해 줘')."""
    return [s.get("skill") for s in plan.get("steps") or []] == ["optimize_layout"]


def _layout_skill(world_name: str | None) -> tuple[str, int | None, dict]:
    """정리 계산 → (상태, ms, observations). 소마 작업대가 아니면 UNAVAILABLE."""
    if world_name != "soma":
        return "UNAVAILABLE", None, {}
    from app.skills import optimize_layout as ol

    t0 = time.perf_counter()
    try:
        res = ol.execute(
            {"skill": "optimize_layout", "args": {}}, st.session_state.get("world_state")
        )
        status, obs = res.status, res.observations or {}
    except Exception as e:  # 계산 안의 오류는 실패로 기록
        status, obs = f"FAILED ({type(e).__name__})", {}
    return status, int((time.perf_counter() - t0) * 1000), obs


def _run_layout(L, p: dict, asked: int, world_name: str) -> None:
    """'정리해 줘': 계산만 하고(팔은 안 움직임) 제안을 안전 검사 → 묻기."""
    if st.session_state.get("estop"):
        _add(L, "act", "ESTOP", "비상 정지 — 실행 안 함")
        _event(L, p["text"], "ESTOP", dict(p["lat"], motion=None), asked)
        return
    status, ms, obs = _layout_skill(world_name)
    offer = obs.get("proposal") if status == "HOLD" else None
    if offer is not None:
        msg = f"배치 계산 (옮기기 {offer['moves']}번 제안, 팔은 안 움직임)"
    else:
        msg = "Skill 구현 전 · 이 작업대는 정리 못 함" if status == "UNAVAILABLE" else status
    _add(L, "act", "HOLD", f"실행: optimize_layout → {msg}", ms)
    res = status if status in ("HOLD", "UNAVAILABLE") else "FAILED"
    _add(L, "say", "HOLD", f"결과: {status}")
    _event(L, p["text"], res, dict(p["lat"], motion=None), asked)
    if offer is not None:
        _offer_layout(L, p["text"], offer)


def _layout_ready(L, p: dict, asked: int) -> bool:
    """정리 계획이면 여기서 처리한다. 아래 실행 길로 계속 가도 되면 True.

    - '정리해 줘'(optimize_layout 하나): 계산 · 제안만 하고 False (팔은 안 움직임).
    - 정리 제안에 '응': 지금 상태로 다시 계산 · 검사해 같으면 True (pick_place 실행 길로).
    - 그 밖의 계획: 그대로 True.
    """
    if not (is_layout_plan(p["plan"]) or p.get("layout")):
        return True
    world_name = pt.plan_context()["world_name"]
    if not p.get("layout"):
        _run_layout(L, p, asked, world_name)
        return False
    return _recheck_layout(L, p, world_name)


def layout_offer_plan(proposal: dict) -> dict:
    """정리 제안 → 한방 계획 모양 (pick_place 단계들, 말할 문장)."""
    steps = [
        {"skill": s["skill"], "args": {"object_id": s["object_id"], "slot_id": s["slot_id"]}}
        for s in proposal["steps"]
    ]
    return {"decision": "act", "steps": steps, "question": None, "reply": proposal["message"]}


def _gate_layout(L, text: str, plan: dict) -> tuple[dict, float]:
    """정리 제안(pick_place 목록)을 지금 상태로 안전 검사. 결과를 흐름에 남긴다."""
    ctx = pt.plan_context()
    g0 = time.perf_counter()
    g = lg.gate_plan(
        text,
        plan,
        skills=ctx["skills"],
        objects=ctx["objects"],
        slots=ctx["slots"],
        reachable=ctx["reachable"],
        estop=st.session_state.get("estop", False),
        max_steps=w.cfg("gate")["max_steps"],
        check_mentions=False,  # 칸 · 물건은 사람이 아니라 최적화가 정함 (이 내부 단계에서만)
        world=ctx["world_name"],
        world_state=ctx["world_state"],
    )
    gate_ms = round((time.perf_counter() - g0) * 1000, 2)
    _add(
        L,
        "gate",
        "VALIDATE",
        f"안전 검사(정리 제안): {g['v']}"
        + (f" — {g['at']}번 {g['code']} {g['msg']}" if g["v"] != "OK" else ""),
        gate_ms,
        bad=g["v"] == "REJECT",
    )
    return g, gate_ms


def _offer_layout(L, text: str, proposal: dict, quiet: bool = False) -> None:
    """정리 제안을 안전 검사에 다시 넣고, 통과하면 묻는다 (자동 모드여도 — interfaces.md 6장).

    칸 상태를 모르는 미리보기 · 옮길 것 없음이면 말만 하고 묻지 않는다.
    quiet: 로봇이 먼저 꺼낸 제안이면 검사를 못 지났을 때 사람에게 말하지 않는다 (기록만).
    """
    if proposal.get("preview") or not proposal["steps"]:
        _add(L, "say", "IDLE", f'로봇 말: "{proposal["message"]}"')
        return
    plan = layout_offer_plan(proposal)
    g, gate_ms = _gate_layout(L, text, plan)
    if g["v"] != "OK":
        if not quiet:
            _add(L, "say", "IDLE", f'로봇 말: "정리 제안이 안전 검사를 못 지났어요: {g["msg"]}"')
        return
    moves = ", ".join(f"{a['args']['object_id']} → {a['args']['slot_id']}" for a in plan["steps"])
    prompt = f'로봇: "{proposal["message"]}" ({moves})'
    _add(L, "ask", "ASK", prompt)
    L["pending"] = {
        "text": f"{text} (정리 제안)",
        "plan": plan,
        # 실행 직전 다시 검사할 때도 물건 이름 검사는 끈다 (#180 regate 가 이 값을 씀)
        "check": False,
        "lat": {"asr": None, "plan": None, "gate": gate_ms},
        "layout": {"text": text, "steps": proposal["steps"]},
        "prompt": prompt,  # '응' 버튼 위에 이 제안을 그대로 보여 줌
    }


def _recheck_layout(L, p: dict, world_name: str) -> bool:
    """'응' 직전: 지금 상태로 다시 계산 · 검사 (Codex 재검증 수정 필요 2번).

    같은 목록이고 검사를 지나면 True. 목록이 바뀌면 새 제안으로 다시 묻고, 안 되면 실행 안 함.
    """
    text = p["layout"]["text"]
    status, _ms, obs = _layout_skill(world_name)
    prop = obs.get("proposal") if status == "HOLD" else None
    if prop is None or prop.get("preview"):
        _add(L, "say", "IDLE", '로봇 말: "지금 작업대를 다시 확인하지 못해서 옮기지 않을게요."')
        _event(L, p["text"], "CANCEL", p["lat"], 1)
        return False
    if prop["steps"] != p["layout"]["steps"]:
        _add(L, "say", "IDLE", '로봇 말: "작업대가 바뀌어서 정리 제안을 다시 만들었어요."')
        _event(L, p["text"], "CANCEL", p["lat"], 1)
        _offer_layout(L, text, prop)
        return False
    g, _gate_ms = _gate_layout(L, text, p["plan"])
    if g["v"] != "OK":
        _add(L, "say", "IDLE", f'로봇 말: "지금은 옮길 수 없어요: {g["msg"]}"')
        _event(L, p["text"], "REJECT", p["lat"], 1)
        return False
    return True


# 묻는 중에 말 · 글자로 한 짧은 대답 (말 전체가 이것일 때만 — "응 그리고 A 줘" 는 새 명령)
# '어' · '음' 같은 머뭇거림은 넣지 않는다 (Codex 5차). 물음표가 붙으면("좋아?") 대답이 아님.
YES = {"응", "네", "예", "그래", "좋아", "옮겨", "옮겨줘", "해줘", "그렇게해줘", "응해줘"}
NO = {"아니", "아니야", "아니요", "아뇨", "싫어", "하지마", "됐어", "취소", "취소해줘"}


def reply_kind(text: str) -> str | None:
    """'응' 류면 "yes", '아니' 류면 "no", 그 밖은 None (새 명령)."""
    if "?" in text or "？" in text:
        return None
    t = "".join(ch for ch in text if ch.isalnum())  # 띄어쓰기 · 문장부호 빼고 비교
    return "yes" if t in YES else "no" if t in NO else None


def _shown_before(p: dict) -> bool:
    """이 질문이 지난번 화면에 이미 떠 있었나 (그래야 사람이 보고 한 대답).

    화면을 그릴 때마다 live_run 이 1 늘고, 질문을 처음 그린 회차를 shown_run 에 적는다.
    같은 회차에 처음 뜬 질문에 들어온 말은 질문을 보기 전에 한 말이다 (Codex 5차 수정 필요 1).
    """
    run = p.get("shown_run")
    return run is not None and run < st.session_state.get("live_run", 0)


def _wav_seconds(data: bytes) -> float | None:
    """녹음(WAV) 길이 초. 읽지 못하면 None."""
    import io  # 맨 위 import 줄은 #181 과 같은 자리라 겹치지 않게 여기서
    import wave

    try:
        with wave.open(io.BytesIO(data)) as f:
            rate = f.getframerate()
            return f.getnframes() / rate if rate else None
    except (wave.Error, EOFError, ValueError):
        return None


def _heard_after_shown(p: dict, mic_start: float | None) -> bool:
    """마이크 대답: 녹음을 시작한 때가 질문이 화면에 뜬 뒤인가 (Codex 6차 수정 필요 1).

    질문이 뜨기 전에 누르기 시작한 녹음이 뜬 뒤에 끝나 들어오면 회차 검사(_shown_before)로는
    못 거른다. 녹음 길이로 시작 시각을 거꾸로 셈해 질문이 뜬 시각(shown_t)과 비교한다.
    시작 시각이나 뜬 시각을 모르면 받지 않는다 (안전한 쪽).
    """
    shown = p.get("shown_t")
    return mic_start is not None and shown is not None and mic_start >= shown


def _answer_yes(L) -> None:
    """'응': 버튼과 같은 길 (정리면 다시 계산 · 검사 뒤 실행)."""
    _add(L, "hear", "OBSERVE", '사람: "응"')
    _execute(L, asked=1)


def _answer_no(L) -> None:
    """'아니': 기다리던 제안 취소."""
    L["t_active"] = time.time()
    p = L.pop("pending")
    _add(L, "say", "IDLE", '로봇 말: "알겠어요, 안 할게요."')
    _event(L, p["text"], "CANCEL", p["lat"], 1)


# ---------------- 먼저 말 걸기 (능동 정리 제안) ----------------
NUDGE_IDLE_S = 20.0  # 마지막 말 · 동작 뒤 이만큼 조용해야 먼저 말을 건다
NUDGE_STABLE = 3  # 새 카메라 판단(World State timestamp)이 몇 번 연속 같은 작업대여야
NUDGE_GAP_S = 60.0  # 먼저 물은 뒤 다음에 먼저 묻기까지 최소 간격


def _table_print(ws: dict) -> tuple:
    """작업대 모양 (물건 → 칸, 칸 → 든 것). 같으면 같은 상태로 본다."""
    objs = tuple(sorted((o["id"], o.get("slot_id")) for o in ws.get("objects") or []))
    slots = tuple(sorted((k, v.get("occupied_by")) for k, v in (ws.get("slots") or {}).items()))
    return objs, slots


def nudge_proposal(L, ws: dict | None, world_name: str, busy: bool, estop: bool, now: float):
    """먼저 '정리할까요?' 를 물을 때면 정리 제안(dict), 아니면 None.

    묻지 않는 때: 소마 작업대가 아님 · 칸 상태 모름 · 이미 묻는 중 · 팔이 움직이는 중 · 비상 정지 ·
    사람 손이 작업 구역에 있음 · 최근에 말 · 동작이 있었음 · 최근에 먼저 물었음 ·
    작업대가 아직 바뀌는 중 · 이 세션에서 이 작업대로 이미 판단함(거절했으면 다시 조르지 않음,
    A → B → A 로 돌아와도).
    묻는 것은 전달 칸(H1 · H2)에 조각이 남아 있을 때다 (건네기에 써야 하는 칸 → 가까운 빈칸에).
    수납칸에 든 조각은 정리 기준(거리 합 최소)에서 옮기지 않으므로 그것 때문에 묻지 않는다.
    """
    from app.skills import optimize_layout as ol

    if world_name != "soma" or L.get("pending") or (L.get("prog") or {}).get("ask"):
        return None
    if not ws or not ws.get("valid", True):  # 못 봄 → 세던 것을 처음부터
        L.pop("nudge_seen", None)
        return None
    safety = ws.get("safety") or {}
    robot_estop = any(r.get("state") == "ESTOP" for r in (ws.get("robots") or {}).values())
    if (
        busy
        or estop
        or robot_estop
        or safety.get("estop")
        or safety.get("human_in_zone")
        or ws.get("hands")
    ):
        L.pop("nudge_seen", None)  # 사람이 작업 중 — 조용해질 때부터 다시 센다
        return None
    if now - L.get("t_active", L["t0"]) < NUDGE_IDLE_S:
        return None
    if now - L.get("nudge_t", -1e9) < NUDGE_GAP_S:
        return None
    fp, ts = _table_print(ws), ws.get("timestamp")
    seen = L.get("nudge_seen") or {"fp": None, "ts": None, "n": 0}
    if seen["fp"] == fp and seen["ts"] == ts:
        return None  # 같은 카메라 판단을 다시 읽은 것 — 새로 본 게 아님
    seen = {"fp": fp, "ts": ts, "n": seen["n"] + 1 if seen["fp"] == fp else 1}
    L["nudge_seen"] = seen
    judged = L.setdefault("nudge_judged", [])
    if seen["n"] < NUDGE_STABLE or fp in judged:
        return None
    judged.append(fp)  # 이 작업대는 이 세션에서 판단 끝 (묻든 안 묻든)
    try:
        prop = ol.propose(ws)
    except ValueError:
        return None
    if prop["preview"] or not prop["steps"]:
        return None
    zone = {sid: s.get("zone") for sid, s in (ws.get("slots") or {}).items()}
    on_h = sorted(o["id"] for o in ws["objects"] if zone.get(o.get("slot_id")) == "handover")
    if not on_h:
        return None
    why = f"전달 칸에 조각({', '.join(on_h)})이 남아 있어요."
    L["nudge_t"] = now
    return dict(prop, message=f"{why} {prop['message']}")


def _maybe_nudge(L) -> bool:
    """눈이 돌 때마다: 먼저 물을 때면 정리 제안을 안전 검사 → 묻기. 물었으면 True."""
    ss = st.session_state
    if not ss.get("world_state"):  # 칸 상태를 아직 아무도 안 채움 (#14) — 1.5초마다 헛일 안 함
        return False
    ctx = pt.plan_context()
    prop = nudge_proposal(
        L, ss.get("world_state"), ctx["world_name"], dv.busy(), bool(ss.get("estop")), time.time()
    )
    if prop is None:
        return False
    _add(L, "see", "OBSERVE", "봄: 한동안 조용하고 작업대가 그대로 → 정리 제안을 먼저 꺼냄")
    _offer_layout(L, "로봇이 먼저 (정리)", prop, quiet=True)
    return "pending" in L


def _handle_utterance(
    L,
    text: str,
    asr_ms: int | None,
    device: str,
    mic: bool = False,
    mic_start: float | None = None,
) -> None:
    """mic=True 면 마이크로 들은 말이고 mic_start 는 녹음을 시작한 시각(모르면 None)."""
    L["t_active"] = time.time()
    _add(L, "hear", "OBSERVE", f'들음: "{text}"', asr_ms)
    kind = reply_kind(text) if L.get("pending") else None
    early = kind and (
        not _shown_before(L["pending"]) or (mic and not _heard_after_shown(L["pending"], mic_start))
    )
    if early:  # 질문이 뜨기 전에 한 (또는 말하기 시작한) 대답 → 받지 않음
        _add(
            L,
            "say",
            "IDLE",
            '로봇 말: "질문이 뜨기 전에 들은 말이라 대답으로 받지 않았어요. 질문을 보고 다시 대답해 주세요."',
        )
        return
    if kind == "yes":  # 마이크 · 키보드로 한 대답도 버튼과 같게 (Codex 4차 수정 필요 A)
        _answer_yes(L)
        return
    if kind == "no":
        _answer_no(L)
        return
    if L.get("pending"):  # 새 말이 앞 제안을 대신한다 — 옛 계획이 '응' 으로 실행되지 않게
        old = L.pop("pending")
        _add(L, "say", "IDLE", f'로봇 말: "앞의 제안({old["text"]})은 취소했어요."')
        _event(L, old["text"], "CANCEL", old["lat"], 0)  # 사람이 답한 게 아니라 새 말로 대신함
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

    skills = [x.get("skill") for x in r["plan"].get("steps") or []]
    if "optimize_layout" in skills and len(skills) > 1:  # 정리 뒤 단계가 사라지지 않게 (#16)
        L.pop("pending")
        _add(
            L,
            "ask",
            "ASK",
            '로봇: "정리는 다른 동작과 같이 할 수 없어요. 다른 동작을 먼저 말하고, '
            '정리해 줘는 따로 말해 주세요."',
        )
        _event(L, text, "ASK", lat, asked=1)
        return
    from app.core.planner import is_handover_id  # 맨 위 import 줄은 #181 과 겹쳐서 여기서

    near_h = any(
        is_handover_id((s.get("args") or {}).get("slot_id")) or s["skill"] == "hand_over"
        for s in r["plan"]["steps"]
    )
    conf = w.cfg("confirm")
    if L["mode"] == "auto" and not (near_h and conf["near_h"] == "on"):
        _add(L, "say", "EXECUTE", f'로봇 말: "{r["plan"].get("reply") or "할게요"}" (자동 모드)')
        _execute(L, asked=0)
    else:
        prompt = f'로봇: "{r["plan"].get("reply") or "이렇게 할까요?"}" — 실행할까요?'
        _add(L, "ask", "ASK", prompt)
        L["pending"]["prompt"] = prompt


def _execute(L, asked: int) -> None:
    L["t_active"] = time.time()
    p = L.pop("pending")
    t0 = time.perf_counter()
    if not _layout_ready(L, p, asked):  # 정리 (#16) — 계산 · '응' 직전 다시 계산은 따로
        return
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
    if _maybe_nudge(L):  # 먼저 말 걸기 — 묻는 버튼이 보이게 화면 전체를 다시 그림
        st.rerun()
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

    ss.live_run = ss.get("live_run", 0) + 1  # 화면 전체를 그린 회차 (대답이 질문 뒤인지 보려고)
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
        L["pending"].setdefault("shown_run", ss.live_run)  # 이 회차에 처음 사람 눈앞에 뜸
        L["pending"].setdefault("shown_t", time.time())  # 처음 뜬 시각 (마이크 대답 비교용)
        st.warning(L["pending"].get("prompt") or L["stream"][-1]["t"])  # 기다리는 그 제안
        c1, c2 = st.columns(2)
        if c1.button("응", type="primary"):
            _answer_yes(L)
            st.rerun()
        if c2.button("아니"):
            _answer_no(L)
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
            secs = _wav_seconds(audio.getvalue())
            start = time.time() - secs if secs is not None else None  # 녹음을 시작한 때
            r = ai.transcribe(audio.getvalue(), ss.get("asr_dev", ai.default_device("asr")))
            if r["silent"]:
                st.warning("소리가 너무 작아요")
            else:
                with st.spinner("생각하는 중…"):
                    _handle_utterance(L, r["text"], r["ms"], dev, mic=True, mic_start=start)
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
