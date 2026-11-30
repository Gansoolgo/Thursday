# ruff: noqa: E501  — 화면 안내 문장(한글)과 표 데이터가 길어서 이 화면 파일만 줄 길이 검사를 풉니다 (spikes/ 와 같은 이유)
"""2 듣기·보기 시험 — 실제 마이크 · 카메라 · 모델 (Issue #70).

- 2-1 마이크: 브라우저 마이크 녹음 → Whisper(OpenVINO) → 글자 → 명령. 걸린 시간 실제 측정.
- 2-2 물체 인식: 연결된 카메라 화면에서 6색 블록 (OpenCV). 0-3 보정이 있으면 작업대 mm · 칸.
- 2-3 카메라 좌표: 실제 화면의 픽셀 → 작업대 mm (0-3 보정 사용).
- 2-4 손 위 전달 (D-08): MediaPipe 로 손을 찾아 건넴 구역 안 · 밖을 판단 / 손수건 작업은 D-07 상태 판단.
정답(시험하는 사람이 본 실제 상황)은 버튼으로 남기고, 정답률은 그 기록으로 계산합니다. 가짜 값 없음.
"""

from __future__ import annotations

import hashlib

import streamlit as st

from app.ui import ai
from app.ui import devices as dv
from app.ui import logic as lg
from app.ui import slots as sl
from app.ui import widgets as w
from app.vision import calib as cb


def _model_gate(key: str) -> bool:
    """모델이 없으면 내려받기 버튼을 보여 주고 False."""
    if ai.model_path(key):
        return True
    name = ai.MODELS[key][1] if key in ai.MODELS else "손 인식 모델 (MediaPipe, 약 8 MB)"
    st.warning(f"{name} 이 이 PC 에 없습니다.")
    if st.button(f"{name} 내려받기", key=f"dl_{key}"):
        with st.spinner("내려받는 중… (처음 한 번)"):
            ai.download(key)
        st.rerun()
    return False


def _camera(key: str, prefer: tuple[str, ...] = ("top", "side", "left", "right")):
    """연결된 카메라 고르기 → (slot, rgb, depth, H). 없으면 (None, None, None, None)."""
    conn = [s for s in prefer if dv.cam(s)]
    if not conn:
        st.warning("연결된 카메라가 없습니다 → 0-7 장치 연결")
        return None, None, None, None
    slot = st.selectbox("카메라", conn, format_func=dv.CAM_SLOTS.get, key=f"cam_{key}")
    rgb, depth = dv.frame(slot)
    c = cb.load(slot, w.HANBANG_DIR)
    return slot, rgb, depth, (c["H"] if c else None)


def _slots():
    return st.session_state.get("slots") or sl.default_slots()


# ---------------- 2-1 마이크 ----------------
def mic() -> None:
    d, ss = w.td(), st.session_state
    st.caption(
        "마이크로 말하면 → Whisper 가 글자로 → 실행할 명령으로 바뀌는지 봅니다. **팔은 움직이지 않습니다.** 저장은 글자만 (음성 원본은 남기지 않음, evaluation.md 4장)."
    )
    if not _model_gate("asr"):
        return
    devs = ai.devices()
    dev = st.selectbox(
        "음성 인식 장치 (OpenVINO)",
        devs,
        index=devs.index(ai.default_device("asr")) if ai.default_device("asr") in devs else 0,
        key="asr_dev",
    )
    sset = lg.mic_set(ss.task)
    exp = st.selectbox(
        "시험 문장 (이 문장을 읽고 녹음 · '자유롭게' 면 정답 없음)",
        ["자유롭게"] + [s for s, _ in sset],
        key="mic_expect",
    )
    audio = st.audio_input("● 눌러서 말하기 → 다시 눌러 끝", key="mic_audio")
    if audio is not None:
        data = audio.getvalue()
        h = hashlib.sha1(data).hexdigest()
        if ss.get("mic_last") != h:
            ss.mic_last = h
            with st.spinner("글자로 바꾸는 중…"):
                r = ai.transcribe(data, dev)
            if r["silent"]:
                st.warning("소리가 너무 작아요 — 마이크 가까이에서 다시 말해 주세요")
            else:
                p = lg.parse_cmd(r["text"], ss.task)
                expect = dict(sset).get(exp)
                d["mic"].append(
                    {
                        "t": w.now(),
                        "heard": r["text"],
                        "src": f"마이크 ({dev})",
                        "conf": None,
                        "ms": r["ms"],
                        "cmd": p["cmd"] if p else None,
                        "low": False,
                        "expect": expect,
                        "ok": None if expect is None else bool(p and p["cmd"] == expect),
                    }
                )
                ss.mic_ok = True
    c1, c2 = st.columns([3, 1])
    text = c1.text_input("키보드로 입력 (마이크 대신)", placeholder="노랑 블록 줘", key="mic_text")
    if c2.button("입력으로 시험") and text.strip():
        p = lg.parse_cmd(text.strip(), ss.task)
        expect = dict(sset).get(exp)
        d["mic"].append(
            {
                "t": w.now(),
                "heard": text.strip(),
                "src": "키보드",
                "conf": None,
                "ms": None,
                "cmd": p["cmd"] if p else None,
                "low": False,
                "expect": expect,
                "ok": None if expect is None else bool(p and p["cmd"] == expect),
            }
        )
    if d["mic"]:
        r = d["mic"][-1]
        st.success(
            f'들은 말 "{r["heard"]}" → 명령 `{r["cmd"] or "알 수 없음 → 3-1 AI 계획이 해석"}`'
            + (f" · {r['ms']} ms" if r["ms"] else "")
            + (f" · 정답 `{r['expect']}` {'✓' if r['ok'] else '✗'}" if r["expect"] else "")
        )
    judged = [x for x in d["mic"] if x["ok"] is not None]
    ms = [x["ms"] for x in d["mic"] if x["ms"]]
    m1, m2, m3 = st.columns(3)
    m1.metric("시험한 문장", len(d["mic"]))
    m2.metric("정답 맞춤 (95% 범위)", lg.pct_ci(sum(x["ok"] for x in judged), len(judged)))
    m3.metric("인식 시간 (중앙값)", f"{lg.median(ms):.0f} ms" if ms else "-")
    w.table(d["mic"][::-1][:15])
    w.cfg_box("mic")
    w.save_bar(
        "mic",
        "마이크·음성",
        "Whisper 음성 → 글자 → 명령 정확도 · 시간",
        d["mic"],
        rows=[
            ("음성 명령 정확도", lg.pct_ci(sum(x["ok"] for x in judged), len(judged))),
            ("인식 시간 중앙값(ms)", f"{lg.median(ms):.0f}" if ms else "(확인 필요)"),
        ],
    )


# ---------------- 2-2 물체 인식 ----------------
def vision() -> None:
    d = w.td()
    st.caption(
        "연결된 카메라 화면에서 6색 블록을 찾습니다 (OpenCV 색 범위 — Geti 모델(#7)이 생기면 교체). 0-3 보정이 있으면 작업대 mm 와 칸까지. "
        "'정답' 칸에 실제로 맞았는지 체크하면 정답률이 계산됩니다."
    )
    slot, rgb, _, H = _camera("vision")
    if rgb is None:
        return
    if H is None:
        st.info("이 카메라는 보정(0-3)이 없어 픽셀 위치만 나옵니다.")
    dets = ai.detect_blocks(rgb, H=H, slots=_slots())
    st.image(
        ai.draw_boxes(rgb, dets),
        caption=f"{dv.CAM_SLOTS[slot]} · 찾은 블록 {len(dets)}개",
        width=480,
    )
    if st.button("이 결과 기록", type="primary"):
        d["vis"].append({"t": w.now(), "camera": slot, "dets": [{**x, "정답": None} for x in dets]})
    if d["vis"]:
        r = d["vis"][-1]
        if r["dets"]:
            edited = st.data_editor(
                [{k: v for k, v in x.items() if k != "box"} for x in r["dets"]],
                column_config={"정답": st.column_config.CheckboxColumn("정답 (맞으면 체크)")},
                disabled=[k for k in r["dets"][0] if k not in ("정답", "box")],
                hide_index=True,
                key=f"vis_{len(d['vis'])}",
            )
            for x, e in zip(r["dets"], edited, strict=False):
                x["정답"] = e["정답"]
    marked = [x for v in d["vis"] for x in v["dets"] if x["정답"] is not None]
    st.metric("정답률 (체크한 것)", lg.pct_ci(sum(bool(x["정답"]) for x in marked), len(marked)))
    w.save_bar("vision", "물체 인식", "블록 색 인식 정답률", d["vis"])


# ---------------- 2-3 카메라 좌표 ----------------
def coord() -> None:
    d = w.td()
    st.caption(
        "실제 카메라 화면의 픽셀(u, v)을 작업대 mm 로 바꿔 저장합니다 (0-3 보정 사용). 원점 = 매트 모서리 마커 (D-16)."
    )
    slot, rgb, depth, H = _camera("coord")
    if rgb is None:
        return
    import cv2

    h, wd = rgb.shape[:2]
    c1, c2, c3 = st.columns(3)
    u = c1.number_input("u (픽셀)", 0, wd - 1, wd // 2)
    v = c2.number_input("v (픽셀)", 0, h - 1, h // 2)
    label = c3.text_input("이름", placeholder="트레이 모서리")
    img = rgb.copy()
    cv2.drawMarker(img, (int(u), int(v)), (255, 60, 60), cv2.MARKER_CROSS, 24, 2)
    st.image(img, width=480)
    if H is None:
        st.warning("이 카메라는 보정이 없습니다 → 0-3 카메라 보정")
    elif st.button("이 점 저장", type="primary"):
        x, y = cb.to_mm(H, [[u, v]])[0]
        dz = int(depth[int(v), int(u)]) if depth is not None and depth[int(v), int(u)] > 0 else None
        d["coords"].append(
            {
                "t": w.now(),
                "이름": label or f"점 {len(d['coords']) + 1}",
                "카메라": slot,
                "u": int(u),
                "v": int(v),
                "x": round(float(x), 1),
                "y": round(float(y), 1),
                "깊이 mm": dz,
            }
        )
    w.table(d["coords"][::-1])
    st.caption("점 → 팔 자세는 IK(#4)가 생기면 바로 만들 수 있게 됩니다.")
    w.save_bar("coord", "카메라 좌표", "픽셀 → 작업대 mm", d["coords"])


# ---------------- 2-4 손 위 전달 (D-08) ----------------
def hand() -> None:
    d, c = w.td(), w.cfg("hand")
    st.caption(
        f"D-08: 건넬 때 {c['wait']}초 안에 건넴 구역에 손이 멈춰 있으면 손 위 {c['above']}cm 에서, 아니면 칸 H 에. 카메라로 손을 찾아 로봇이 고를 방식을 보여 주고, "
        "시험하는 사람이 실제 상황(정답)을 눌러 맞게 골랐는지 기록합니다."
    )
    if not _model_gate("hand"):
        return
    slot, rgb, depth, H = _camera("hand")
    if rgb is None:
        return
    hands = ai.detect_hands(rgb, depth)
    zone = next((s for s in _slots() if s.zone == "handover_zone"), None)
    kind, where = "none", ""
    for hd in hands:
        if H is not None and zone is not None:
            x, y = cb.to_mm(H, [[hd["u"], hd["v"]]])[0]
            inside = (
                abs(x - zone.center_mm[0]) <= zone.size_mm[0] / 2
                and abs(y - zone.center_mm[1]) <= zone.size_mm[1] / 2
            )
            where = f"손 ({x:.0f}, {y:.0f}) mm" + (
                f" · 카메라에서 {hd['depth_mm']} mm" if hd["depth_mm"] else ""
            )
            kind = "in" if inside else "out"
            if inside:
                break
        else:
            kind, where = "in", "보정이 없어 구역 판단 없이 '손 있음'"
    st.image(ai.draw_boxes(rgb, [], hands), caption=f"손 {len(hands)}개 · {where}", width=480)
    choice = lg.hand_choice(kind)
    st.info(f"로봇이 고를 방식: **{lg.HAND_CHOICE[choice]}** (본 상황: {lg.HAND_SIT[kind]})")
    st.write("실제 상황 (정답):")
    for col, (k, label) in zip(st.columns(4), lg.HAND_SIT.items(), strict=True):
        if col.button(label, key=f"hs_{k}"):
            right = lg.hand_choice(k)
            d["hand"].append(
                {
                    "t": w.now(),
                    "상황": label,
                    "본 것": lg.HAND_SIT[kind],
                    "고른 방식": lg.HAND_CHOICE[choice],
                    "맞음": choice == right,
                    "위치": where,
                }
            )
            w.add_trial(f"손 위 전달: {label}", "SUCCESS" if choice == right else "FAILED", 0, "H4")
    st.metric("맞게 고른 비율", lg.pct_ci(sum(x["맞음"] for x in d["hand"]), len(d["hand"])))
    w.table(d["hand"][::-1])
    w.cfg_box("hand")
    w.save_bar("hand", "손 위 전달", "D-08 전달 방식 선택 (실제 카메라)", d["hand"])


# ---------------- 2-4 손수건 상태 (D-07) ----------------
def cloth() -> None:
    d = w.td()
    st.caption(
        "D-07: 카메라로 손수건 윤곽을 찾아 꼭짓점 수로 펴짐 / 모서리 1 · 2개 접힘 / 구김을 판단하고 필요한 동작만 고릅니다. 실제 상황(정답)을 눌러 기록하세요. "
        "손수건은 어두운 매트 위에 밝은 천일 때 잘 됩니다."
    )
    slot, rgb, _, _ = _camera("cloth")
    if rgb is None:
        return
    import cv2
    import numpy as np

    r = ai.cloth_state(rgb)
    img = rgb.copy()
    if r["contour"]:
        cv2.polylines(img, [np.array(r["contour"], np.int32)], True, (124, 240, 160), 3)
    st.image(img, caption=f"꼭짓점 {r['vertices']} · 볼록함 {r['solidity']}", width=480)
    guess = r["state"]
    st.info(
        f"판단: **{lg.CLOTH.get(guess, '손수건을 못 찾음')}** → 고른 동작: {' → '.join(lg.cloth_steps(guess)) if guess else '-'}"
        + (' (하지 않음 · "펴 주세요")' if guess == "crumpled" else "")
    )
    st.write("실제 상황 (정답):")
    for col, (k, label) in zip(st.columns(4), lg.CLOTH.items(), strict=True):
        if col.button(label, key=f"cs_{k}", disabled=guess is None):
            d["cloth"].append(
                {
                    "t": w.now(),
                    "실제": label,
                    "판단": lg.CLOTH[guess],
                    "맞음": guess == k,
                    "꼭짓점": r["vertices"],
                    "고른 동작": " → ".join(lg.cloth_steps(guess)) or '하지 않음 · "펴 주세요"',
                }
            )
            w.add_trial(f"손수건 상태: {label}", "SUCCESS" if guess == k else "FAILED", 0, "H4")
    st.metric("판단 정확도", lg.pct_ci(sum(x["맞음"] for x in d["cloth"]), len(d["cloth"])))
    w.table(d["cloth"][::-1])
    w.save_bar("cloth", "손수건 상태 판단", "D-07 초기 상태 판단 (실제 카메라)", d["cloth"])


PAGES = {"mic": mic, "vision": vision, "coord": coord, "hand": hand, "cloth": cloth}
