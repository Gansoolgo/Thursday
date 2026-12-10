"""99-3 시뮬레이션 — 카메라 · 팔 없이 소마 조립 도우미와 정리를 시험한다 (#16).

가짜 작업대(app/vision/sim_world.py)가 World State 와 '큐브에 놓인 모양'을 바로 준다.
그 위에서 실제 코드를 그대로 돌린다:
- 다음 조각 고르기: app/core/soma.py recommend (놓인 모양과 맞는 해답만 남겨 셈)
- 정리: app/skills/optimize_layout.py propose → 공통 안전 검사(lg.gate_plan) → 묻기 → 가짜 팔이 옮김
- 먼저 묻기: pages_auto.nudge_proposal (조용히 20초 · 같은 작업대 3번 · 전달 칸에 조각)
- 건네기도 공통 안전 검사를 지난 뒤 가짜 팔이 전달 칸에 놓는다.
실제 로봇 · 카메라 · 마이크 · 언어 모델은 쓰지 않는다.
"""

from __future__ import annotations

import time

import pandas as pd
import streamlit as st

from app.core import soma
from app.skills.grasp import SHAPES
from app.ui import logic as lg
from app.ui import slots as sl
from app.vision import cube_reader as cr
from app.vision import sim_depth as sd
from app.vision.sim_world import SimTable

NAMES = {p: p.split("_")[1].upper() for p in SHAPES}  # soma_l → L
SKILLS = ["detect_objects", "pick_place", "hand_over", "optimize_layout", "verify_result"]


# ---------------- 상태 ----------------
def _state() -> dict:
    ss = st.session_state
    if "sim" not in ss:
        reset()
    return ss.sim


def reset(seed: int | None = None, table: SimTable | None = None) -> None:
    now = time.time()
    st.session_state.sim = {
        "table": table or SimTable(seed=seed),
        "last": None,  # 직전에 건넨 조각 (팔 번갈기)
        "pending": None,  # 묻는 중인 정리 제안
        "L": {"t0": now, "t_active": now},  # 먼저 묻기가 쓰는 기록 (pages_auto 와 같은 모양)
        "say": [],
    }


def _say(S: dict, text: str) -> None:
    S["say"].append(f"{time.strftime('%H:%M:%S')}  {text}")


def _active(S: dict) -> None:
    """사람 · 로봇이 무언가 했음 → 먼저 묻기는 조용해진 때부터 다시 센다."""
    S["L"]["t_active"] = time.time()


# ---------------- 안전 검사 (실물과 같은 공통 Gate) ----------------
def gate(text: str, plan: dict, ws: dict, check_mentions: bool = False) -> dict:
    slots = sl.soma_slots()
    reach = sl.soma_reach()
    return lg.gate_plan(
        text,
        plan,
        skills=SKILLS,
        objects=sorted(SHAPES),
        slots=[s.id for s in slots],
        reachable={s.id: reach[s.id] for s in slots if s.id in reach},
        estop=False,
        max_steps=10,
        check_mentions=check_mentions,
        world="soma",
        world_state=ws,
    )


def _arm_of_piece(T: SimTable) -> dict[str, str | None]:
    return {p: T.piece_arm(p) for p in SHAPES}


# ---------------- 조립 도우미 ----------------
def advice(T: SimTable, last: str | None) -> dict:
    """다음 조각 추천과 말할 문장. kind: next · done · stuck."""
    placed = T.assembly()
    if len(placed) == len(SHAPES):
        return {"kind": "done", "piece": None, "cand": {}, "msg": "큐브 완성!"}
    pick, cand = soma.recommend(placed, _arm_of_piece(T), last)
    if pick is None:
        bad = list(placed)[-1]
        return {
            "kind": "stuck",
            "piece": None,
            "cand": {},
            "msg": (
                f"이 모양으로는 완성할 수 없어요. 마지막에 놓은 {NAMES[bad]} 를 다시 놓아 볼까요?"
            ),
        }
    n = len(soma.matching(placed))
    where = T.where[pick]
    msg = (
        f"다음은 {NAMES[pick]} 예요 (이 모양으로 완성하는 방법 {n}가지 중 "
        f"{cand[pick]}가지가 {NAMES[pick]} 로 이어져요)."
    )
    if where not in T.centers:
        msg += f" {NAMES[pick]} 가 칸에 없어 건네지는 못해요."
    if last and T.zone.get(T.where.get(last) or "") == "handover":  # 건넨 조각을 아직 안 가져감
        msg = (
            f"먼저 {T.where[last]} 의 {NAMES[last]} 를 놓아 주세요. 그동안 다음 조각을 준비해요 — "
            + msg
        )
    return {"kind": "next", "piece": pick, "cand": cand, "msg": msg}


def hand_next(S: dict) -> None:
    """추천 조각을 안전 검사 → 가짜 팔이 전달 칸에."""
    T = S["table"]
    a = advice(T, S["last"])
    if a["piece"] is None:
        _say(S, f"로봇: {a['msg']}")
        return
    p = a["piece"]
    plan = {
        "decision": "act",
        "steps": [{"skill": "hand_over", "args": {"object_id": p, "slot_id": None}}],
    }
    g = gate(f"{NAMES[p]} 줘", plan, T.world_state())
    if g["v"] != "OK":
        _say(S, f"안전 검사 {g['v']}: {g.get('code') or ''} {g['msg']} → 건네지 않음")
        return
    err = T.hand_over(p)
    if err:
        _say(S, f"가짜 팔: {err}")
        return
    S["last"] = p
    _active(S)
    _say(S, f"로봇: {NAMES[p]} 를 {T.where[p]} 에 놓았어요. 가져가세요.")


# ---------------- 정리 ----------------
def offer_tidy(S: dict, quiet: bool = False) -> bool:
    """정리 계산 → 안전 검사 → 묻기 (pending). 물을 게 생겼으면 True."""
    from app.skills import optimize_layout as ol
    from app.ui import pages_auto as pa

    T = S["table"]
    ws = T.world_state()
    prop = ol.propose(ws)
    if not prop["steps"]:
        if not quiet:
            _say(S, f"로봇: {prop['message']}")
        return False
    plan = pa.layout_offer_plan(prop)
    g = gate("정리해 줘", plan, ws)
    if g["v"] != "OK":
        if not quiet:
            _say(S, f"안전 검사 {g['v']}: {g.get('code') or ''} {g['msg']} → 묻지 않음")
        return False
    S["pending"] = {"prop": prop, "plan": plan}
    _say(S, f"로봇: {prop['message']}")
    return True


def answer(S: dict, yes: bool) -> None:
    from app.skills import optimize_layout as ol

    T = S["table"]
    p, S["pending"] = S["pending"], None
    _active(S)
    if not yes:
        _say(S, "사람: 아니 → 로봇: 안 할게요.")
        return
    ws = T.world_state()  # '응' 직전에 다시 계산 · 검사 (실물과 같게)
    again = ol.propose(ws)
    if again["steps"] != p["prop"]["steps"]:
        _say(S, "로봇: 그 사이 작업대가 바뀌었어요. 다시 계산해 볼게요.")
        offer_tidy(S)
        return
    g = gate("정리해 줘", p["plan"], ws)
    if g["v"] != "OK":
        _say(S, f"안전 검사 {g['v']}: {g['msg']} → 실행 안 함")
        return
    for s in p["prop"]["steps"]:
        err = T.robot_pick_place(s["object_id"], s["slot_id"])
        if err:
            _say(S, f"가짜 팔: {err} → 멈춤")
            return
    _say(S, f"로봇: 다 옮겼어요 ({len(p['prop']['steps'])}번, 약 {p['prop']['travel_mm']:.0f} mm).")


def nudge(S: dict) -> bool:
    """먼저 묻기 한 번 보기 (화면이 1.5초마다 부름). 물었으면 True."""
    from app.ui import pages_auto as pa

    if S["pending"]:
        return False
    prop = pa.nudge_proposal(S["L"], S["table"].world_state(), "soma", False, False, time.time())
    if prop is None:
        return False
    _say(S, "봄: 한동안 조용하고 작업대가 그대로 → 정리 제안을 먼저 꺼냄")
    return offer_tidy(S, quiet=True)


# ---------------- 그림 ----------------
def table_df(T: SimTable) -> pd.DataFrame:
    rows = []
    for sid in sorted(T.centers, key=lambda s: (s[0] != "S", s)):
        p = T.occupant(sid)
        rows.append(
            {"칸": sid, "종류": T.zone[sid], "팔": T.arm_of[sid][-1], "조각": NAMES[p] if p else ""}
        )
    out = [NAMES[p] for p, w in T.where.items() if w is None]
    if out:
        rows.append({"칸": "칸 밖", "종류": "", "팔": "", "조각": " ".join(out)})
    return pd.DataFrame(rows)


def cube_layers(T: SimTable) -> list[pd.DataFrame]:
    """층마다 3×3 (위에서 봄, 아래 줄이 사람 쪽 y=0)."""
    who = {c: NAMES[p] for p, cs in T.assembly().items() for c in cs}
    return [
        pd.DataFrame(
            [[who.get((x, y, z), "·") for x in range(3)] for y in (2, 1, 0)],
            index=["로봇 쪽", "", "사람 쪽"],
            columns=["왼", "가운데", "오른"],
        )
        for z in range(3)
    ]


# ---------------- 화면 ----------------
def page() -> None:
    S = _state()
    T = S["table"]
    st.caption(
        "카메라 · 팔 없이 가짜 작업대로 시험합니다. "
        "계산 · 안전 검사 · 먼저 묻기는 실제 코드 그대로입니다."
    )
    c = st.columns([1, 1, 2])
    if c[0].button("처음부터", key="sim_reset"):
        reset()
        st.rerun()
    _from_photo(c[2])
    auto = c[1].toggle(
        "먼저 묻기 켜기", key="sim_nudge", help="조용히 20초 · 같은 작업대 3번이면 로봇이 먼저 물음"
    )

    left, right = st.columns([1, 1])
    with left:
        st.markdown("**작업대 칸**")
        st.dataframe(table_df(T), hide_index=True, width="stretch")
    with right:
        order = " → ".join(NAMES[p] for p in T.assembly()) or "없음"
        st.markdown(f"**큐브** ({len(T.assembly())}/7, 놓은 순서: {order})")
        for z, df in reversed(list(enumerate(cube_layers(T)))):
            st.caption(f"{z + 1}층")
            st.dataframe(df, width="stretch")

    st.markdown("**조립 도우미**")
    a = advice(T, S["last"])
    (st.success if a["kind"] == "done" else st.error if a["kind"] == "stuck" else st.info)(a["msg"])
    if a["cand"]:
        st.dataframe(
            pd.DataFrame(
                [
                    {"조각": NAMES[p], "이어지는 방법": n, "자리": T.where[p] or "칸 밖"}
                    for p, n in sorted(a["cand"].items(), key=lambda x: -x[1])
                ]
            ),
            hide_index=True,
        )
    if st.button("로봇: 추천 조각 건네기", disabled=a["piece"] is None, key="sim_hand"):
        hand_next(S)
        st.rerun()

    st.markdown("**사람이 하는 일**")
    h = st.columns([1, 1, 1, 1, 1])
    piece = h[0].selectbox("조각", sorted(SHAPES), format_func=lambda p: NAMES[p], key="sim_piece")
    if h[1].button("큐브에 놓기", key="sim_place"):
        _place(S, piece, "follow")
    if h[2].button("틀리게 놓기", key="sim_wrong", help="버티기는 하지만 완성할 수 없는 자리"):
        _place(S, piece, "wrong")
    look = st.selectbox("카메라가 볼 때 상황", list(sd.SCENARIOS), key="sim_look")
    S["look"] = look
    spot = h[3].selectbox("내려놓을 곳", [*sorted(T.centers), "칸 밖"], key="sim_spot")
    if h[4].button("내려놓기", key="sim_put"):
        _act(S, T.human_put(piece, None if spot == "칸 밖" else spot))

    st.markdown("**정리**")
    if S["pending"]:
        st.warning(S["pending"]["prop"]["message"])
        y, n = st.columns(2)
        if y.button("응", type="primary", key="sim_yes"):
            answer(S, True)
            st.rerun()
        if n.button("아니", key="sim_no"):
            answer(S, False)
            st.rerun()
    elif st.button("정리해 줘", key="sim_tidy"):
        _active(S)
        offer_tidy(S)
        st.rerun()

    if auto:
        _watch()
    st.markdown("**말 · 기록**")
    st.code("\n".join(reversed(S["say"][-15:])) or "(아직 없음)", language=None)


def camera_read(S: dict, before: dict, piece: str, scenario: str) -> str:
    """사람이 놓은 직후 가짜 깊이 · 색 카메라로 본 결과를 읽어 한 줄로 (정답과 비교)."""
    import random

    T = S["table"]
    rng = random.Random(len(S["say"]))
    after, look, truth = sd.SCENARIOS[scenario](before, piece, T.assembly()[piece], rng)
    g = cr.read_with_tracking(before, sd.render(after, look, rng), sd.POSE, blur_mm=look.blur_mm)
    if g.piece is None:
        mark = "✔ 맞게 되물음" if truth is None else "△ 모름"
        return f"카메라({scenario}): 모름 — {g.reason} {mark}"
    ok = truth is not None and (g.piece, g.cells) == truth
    return f"카메라({scenario}): {NAMES[g.piece]} 로 읽음 {'✔' if ok else '✘ 틀림!'}"


def _place(S: dict, piece: str, mode: str) -> None:
    T = S["table"]
    before = T.assembly()
    err = T.human_place(piece, mode)
    if not err:
        _say(S, camera_read(S, before, piece, S.get("look") or next(iter(sd.SCENARIOS))))
    _act(S, err)


def _act(S: dict, err: str | None) -> None:
    _active(S)
    if err:
        _say(S, f"가짜 작업대: {err}")
    else:
        _say(S, S["table"].log[-1])
    st.rerun()


def photo_world(path) -> tuple[dict, list[str], float]:
    """사진 한 장 → 실제 World State (app/vision/world_state.py, 보정 · 분할 모델 그대로)."""
    import cv2

    from app.vision import world_state as vw

    H, size, src = vw.load_top_h()
    rgb = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
    t0 = time.perf_counter()
    r = vw.build_world_state(rgb, H=H, slots=sl.soma_slots(), image_size=size)
    return r.world, [src, *r.notes], time.perf_counter() - t0


def _from_photo(col) -> None:
    """위 카메라 사진으로 작업대를 시작 (사진 폴더는 사람이 넣음, 저장하지 않음)."""
    from pathlib import Path

    with col.expander("사진으로 시작"):
        folder = Path(st.text_input("위 카메라 사진 폴더", key="sim_photo_dir"))
        files = sorted(folder.glob("top_*.jpg")) if folder.is_dir() else []
        if not files:
            st.caption("top_*.jpg 가 있는 폴더를 넣으세요.")
            return
        f = st.selectbox("사진", files, format_func=lambda p: p.name, key="sim_photo")
        st.image(str(f), width=320)
        if st.button("이 사진 작업대로 시작", key="sim_photo_go"):
            with st.spinner("사진 → 작업대 상태 (몇 초)…"):
                ws, notes, sec = photo_world(f)
            reset(table=SimTable.from_world(ws))
            S = st.session_state.sim
            seen = ", ".join(f"{o['id']}→{o['slot_id'] or '칸 밖'}" for o in ws["objects"])
            _say(S, f"사진 {f.name}: {sec:.1f}초, valid={ws['valid']} · {seen}")
            for n in notes:
                _say(S, f"  {n}")
            st.rerun()


@st.fragment(run_every=1.5)
def _watch() -> None:
    S = _state()
    left = 20 - (time.time() - S["L"]["t_active"])
    st.caption(f"먼저 묻기: 조용한 지 {max(0.0, 20 - left):.0f}초 / 20초")
    if nudge(S):
        st.rerun()
