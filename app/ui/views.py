# ruff: noqa: E501  — 화면 안내 문장(한글)이 길어서 이 화면 파일만 줄 길이 검사를 풉니다 (spikes/ 와 같은 이유)
"""모든 작업 화면 아래 "보기" — 실제 장치만 보여 줍니다 (Issue #69).

- 3D · 관절값: 연결된 팔의 실제 관절값으로 3D 모델이 따라 움직임 (0.25초마다 갱신). 원격조작(리더 → 팔로워).
- 모터 부하 · 온도: 실제 STS3215 값. 위험이면 그 팔을 정지.
- 카메라: 0-7 에서 연결한 실제 카메라 화면 · 깊이. 촬영 → logs/hanbang/photos/ (Git 제외), 드라이브 폴더로 복사.
장치가 없으면 "연결 안 됨" 만 보여 줍니다 (가짜 값 없음).
"""

from __future__ import annotations

import io
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components
from PIL import Image

from app.hw import camera as cm
from app.hw import robot as rb
from app.ui import cam_window as cw
from app.ui import devices as dv
from app.ui import photo_store as ps
from app.ui import widgets as w

LIM = {"load_w": 60, "load_d": 85, "temp_w": 55, "temp_d": 65}  # 모터 주의 · 위험 기준
FOLDER_RE = re.compile(r"^[0-9A-Za-z가-힣_\-]{1,40}$")
_arm3d = components.declare_component(
    "thursday_arm3d", path=str(Path(__file__).resolve().parent / "arm3d")
)


def _png(rgb) -> bytes:
    b = io.BytesIO()
    Image.fromarray(rgb).save(b, format="PNG")
    return b.getvalue()


def views() -> None:
    ss = st.session_state
    st.divider()
    st.markdown("#### 보기")
    c1, c2, c3 = st.columns(3)
    show3d = c1.toggle("3D · 관절값", value=ss.get("v3d", False), key="v3d")
    showm = c2.toggle("모터 부하 · 온도", value=ss.get("vm", False), key="vm")
    showc = c3.toggle("카메라", value=ss.get("vc", False), key="vc")
    if not dv.any_arm() and (show3d or showm):
        st.caption("연결된 팔이 없습니다 → 0-7 장치 연결")
    if show3d:
        _three()
    if showm:
        _motors()
    if showc:
        _cams()


@st.fragment(run_every=0.1)  # 관절값은 일꾼이 들고 있어 기다림 없음 → 10번/초 (#96)
def _three() -> None:
    ss = st.session_state
    reg = dv.registry()
    js = {k: dv.joints(k) for k in dv.ARM_SLOTS}
    with st.container(border=True):
        dual = st.toggle(
            "양팔 보기",
            value=ss.task == "fold_cloth" or js["follower_b"] is not None,
            key=f"dual_{ss.task}",
        )
        left, right = st.columns([3, 2])
        with left:
            _arm3d(j=js, dual=dual, preview=ss.get("preview"), key="arm3d", default=None)
        with right:
            rows = []
            for k in range(6):
                row = {"관절": w.JL[k]}
                for slot, name in dv.arm_names().items():
                    if js[slot] is not None:
                        row[name] = js[slot][k]
                row["범위"] = f"{w.JMIN[k]}~{w.JMAX[k]}"
                rows.append(row)
            st.dataframe(rows, hide_index=True, width="stretch")
            if ss.get("preview"):
                st.caption("3D 의 팔로워 1 는 미리보기 자세입니다 (실제 팔은 안 움직임)")
                if st.button("미리보기 끄기"):
                    ss.preview = None
                    st.rerun()
            sync_teleop_toggles(ss, reg, estop=ss.get("estop", False))
            for pair in ("a", "b"):
                if dv.arm(f"leader_{pair}") and dv.arm(f"follower_{pair}"):
                    on = st.toggle(
                        f"원격조작 {pair.upper()} (리더 → 팔로워)",
                        value=bool(reg.teleop.get(pair)),
                        key=f"tele_{pair}",
                        disabled=ss.get("estop", False),
                    )
                    want = on and not ss.get("estop", False)
                    if want != bool(reg.teleop.get(pair)):
                        dv.teleop_set(pair, want)  # 원격조작은 일꾼이 화면과 따로 30번/초 (#96)
                    if on:
                        st.caption(dv.teleop_msg(pair))
            _torque_controls()


def sync_teleop_toggles(ss, reg, estop: bool) -> None:
    """원격조작 토글 맞추기 (#119).

    시스템이 원격조작을 끈 순간(■ 정지 · 팔로워 토크 풀기 → reg.teleop_epoch 증가)이나 정지 중에만
    토글을 지워서 '정지 풀기' 뒤에 저절로 다시 켜지지 않게 한다 (#116 의도).
    사람이 토글을 켠 바로 그 다시 그리기에서는 지우지 않는다 (#117 버그: 켜자마자 꺼짐).
    """
    seen = ss.get("tele_epoch")
    if estop or (seen is not None and seen != reg.teleop_epoch):
        for pair in ("a", "b"):
            ss.pop(f"tele_{pair}", None)
    ss["tele_epoch"] = reg.teleop_epoch


def _torque_controls() -> None:
    """팔마다 토크 주기 · 풀기 (#116). 팔로워를 풀면 떨어지니 '손으로 받치고 있음' 확인 뒤에만."""
    arms = [(s, n, dv.arm(s)) for s, n in dv.arm_names().items()]
    arms = [(s, n, a) for s, n, a in arms if a is not None]
    if not arms:
        return
    st.markdown(
        "**토크** (모터에서 1초마다 읽은 실제 상태) — ■ 정지: 리더는 풀림, 팔로워는 켜진 모터만 그 자리 유지"
    )
    for slot, name, a in arms:
        motors = getattr(a, "torque_motors", None)
        state = {True: "켜짐", False: "꺼짐"}.get(
            a.torque_on, f"일부 {sum(motors)}/6 켜짐" if motors else "모름"
        )
        c1, c2, c3 = st.columns([3, 2, 2])
        c1.caption(f"{name} · 토크 {state}")
        # 상태가 틀릴 수 있어도 늘 누를 수 있게 (예전: 기억한 상태로 버튼을 막아 '안 먹힘')
        if c2.button("토크 주기", key=f"tq_on_{slot}"):
            dv.set_torque(slot, True)
            st.rerun()
        need_hold = a.role == "follower" and a.torque_on is not False
        sure = (
            st.checkbox(f"{name}: 팔을 손으로 받치고 있음 (풀면 떨어짐)", key=f"tq_sure_{slot}")
            if need_hold
            else True
        )
        if c3.button("토크 풀기", key=f"tq_off_{slot}", disabled=not sure):
            dv.set_torque(slot, False)
            st.rerun()
        if a.error.startswith("토크"):
            st.error(f"{name}: {a.error}")


@dataclass
class MotorVerdict:
    """모터 값 판정. motors = 화면에 보일 값 (다시 읽었으면 마지막 값)."""

    motors: list[rb.MotorStatus]
    danger: set[str] = field(default_factory=set)  # '위험' 으로 보일 모터 이름
    stop: str = ""  # 정지 이유 (빈 문자열 = 멈추지 않음)
    note: str = ""  # 한 번만 튄 온도 (기록만)


def judge_motors(a: rb.SO101Arm | None, ms: list[rb.MotorStatus]) -> MotorVerdict:
    """이 팔을 멈출지 정한다 (12/03: 집게 온도가 39 °C 인데 150 °C 로 한 번 읽혀 팔이 섬).

    - 부하 위험: 지금처럼 바로 정지 (다시 읽지 않음)
    - 온도 위험 · 못 믿을 값(범위 밖 → None): 바로 2번 더 읽어 3번 중 2번 이상일 때만 정지.
      한 번뿐이면 멈추지 않고 기록만
    - 다시 읽기 실패(통신 · 팔 없음): 안전하게 정지
    """
    load_hot = {m.name for m in ms if m.load_pct >= LIM["load_d"]}
    suspect = {m.name for m in ms if rb.temp_suspect(m, LIM["temp_d"])}
    if load_hot:
        return MotorVerdict(ms, load_hot | suspect, "모터 위험")
    if not suspect:
        return MotorVerdict(ms)
    rc = a.recheck_temp(ms, LIM["temp_d"], stop_load_pct=LIM["load_d"]) if a is not None else None
    if rc is None:
        return MotorVerdict(ms, suspect, "온도를 다시 읽지 못해 안전 정지")
    # 다시 읽는 동안 한 번이라도 부하 위험이면 정지 (마지막 값만 보면 놓침)
    load_hot = {m.name for r in rc.reads for m in r if m.load_pct >= LIM["load_d"]}
    danger = set(rc.hot) | load_hot

    def spike(n: str) -> str:  # 실제로 튄 값 (처음 값이 아닐 수 있음)
        m = next(
            m for r in rc.reads for m in r if m.name == n and rb.temp_suspect(m, LIM["temp_d"])
        )
        return f"{m.id}번 {'범위 밖' if m.temp_c is None else f'{m.temp_c:g}°C'}"

    note = ", ".join(spike(n) for n in rc.glitch)
    return MotorVerdict(
        rc.motors,
        danger,
        "모터 위험" if danger else "",
        f"{note} → {len(rc.reads)}번 중 1번만 높아 무시" if note else "",
    )


@st.fragment(run_every=0.5)
def _motors() -> None:
    ss = st.session_state
    with st.container(border=True):
        st.caption(
            f"실제 STS3215 값 · 부하 {LIM['load_w']}% 주의 · {LIM['load_d']}% 위험 / 온도 {LIM['temp_w']}°C 주의 · {LIM['temp_d']}°C 위험 → 위험이면 그 팔 정지"
        )
        any_m = False
        for slot, name in dv.arm_names().items():
            ms = dv.motors(slot)
            if ms is None:
                continue
            any_m = True
            v = judge_motors(dv.arm(slot), ms)
            ms = v.motors
            if v.note:  # 0.5초마다 다시 그리므로 마지막 튐을 남겨 보여 줌
                ss[f"motor_glitch_{slot}"] = f"{time.strftime('%H:%M:%S')} {v.note}"
            rows, bad = [], []
            for m in ms:
                s = (
                    "위험"
                    if m.name in v.danger
                    else "주의"
                    if m.load_pct >= LIM["load_w"] or m.temp_c is None or m.temp_c >= LIM["temp_w"]
                    else "정상"
                )
                rows.append(
                    {
                        "ID": m.id,
                        "모터": w.JL[m.id - 1],
                        "부하 %": m.load_pct,
                        "온도 °C": m.temp_c,
                        "전압 V": m.voltage_v,
                        "상태": s,
                    }
                )
                if s != "정상":
                    bad.append(f"{m.id} {s}")
            st.markdown(f"**{name}**")
            st.dataframe(
                rows,
                hide_index=True,
                width="stretch",
                column_config={
                    # format 을 안 주면 "percent" 로 추정해 2.4 를 240% 로 보여 준다 → 값 그대로
                    "부하 %": st.column_config.ProgressColumn(
                        "부하 %", min_value=0, max_value=100, format="%.1f%%"
                    )
                },
            )
            if v.stop:
                a = dv.arm(slot)
                if a is not None and not a.stopped:
                    a.stop()
                    ss.estop = True
                st.error(
                    f"{name} {v.stop} ({', '.join(bad)}) → 정지했습니다. 쉬게 한 뒤 왼쪽 '정지 풀기'"
                )
            elif bad:
                st.warning(f"{name} 모터 주의: {', '.join(bad)} — 속도를 낮추거나 쉬게 하세요")
            if ss.get(f"motor_glitch_{slot}"):
                st.caption(f"마지막 온도 튐 (멈추지 않음): {ss[f'motor_glitch_{slot}']}")
        if not any_m:
            st.caption("연결된 팔이 없습니다 → 0-7 장치 연결")


def _small(img):
    """화면용 미리보기: 가로 320 정도로 줄여 보냄 (브라우저 · 전송 부담 ↓). 촬영은 원래 크기."""
    step = max(1, img.shape[1] // 320)
    return img[::step, ::step]


@st.fragment(run_every=0.2)  # 화면은 일꾼이 들고 있는 마지막 그림만 가져감 → 5번/초 (#96)
def _cams() -> None:
    ss = st.session_state
    with st.container(border=True):
        c1, c2, c3 = st.columns([2, 1, 2])
        folder = c1.text_input(
            "저장 폴더 이름", placeholder="블록_1차_오전", key=f"folder_{ss.task}"
        )
        ok_folder = bool(FOLDER_RE.match(folder.strip()))
        if folder and not ok_folder:
            st.error("폴더 이름은 한글·영어·숫자·_·- 로 1~40자 (띄어쓰기 대신 _ )")
        base = w.HANBANG_DIR / "photos" / ss.task / folder.strip() if ok_folder else None
        snap_all = c2.button("● 연결된 카메라 모두 촬영", disabled=not ok_folder)
        # 구글 드라이브 폴더: 이 PC 에 기억 (#114) — 한방을 다시 켜도 그대로
        if "drive_dir" not in ss:
            ss.drive_dir = ps.load_drive_dir()
        drive = c3.text_input(
            "구글 드라이브 폴더 (Drive 데스크톱 앱 경로) — 촬영하면 PC 다음 여기로 자동 복사",
            placeholder=r"G:\내 드라이브\Thursday",
            key="drive_dir",
        ).strip()
        if drive != ps.load_drive_dir():
            ps.save_drive_dir(drive)
        # 카메라 크게 보기 (시안): 4대 한 창을 따로 실행 → 약 30번/초 · 창 아래 사진 촬영 · 녹화
        target = cw.Target(w.HANBANG_DIR / "photos", ss.task, folder.strip(), drive)
        b1, b2 = st.columns([1, 3])
        if cw.is_open():
            if b1.button("📺 카메라 창 끄기"):
                cw.close()
            b2.caption(
                "카메라 창이 켜져 있어요 (카메라는 창이 쓰는 중 → 한방 화면엔 안 나옴). "
                "녹화 중이면 창의 [닫기] 로 끄세요."
            )
        else:
            if b1.button("📺 카메라 크게 보기"):
                for slot in dv.CAM_SLOTS:  # 카메라 하나는 프로그램 하나만 → 한방이 먼저 놓음
                    if dv.registry().cams.get(slot) is not None:
                        dv.connect_cam(slot, "none")
                cw.launch(target)
                st.toast("카메라 창을 띄웠어요 (작업 표시줄 'Thursday camera', 몇 초 걸림)")
            b2.caption(
                f"4대 한 창 · 사진 촬영 · 녹화 → {target.base.relative_to(w.ROOT)} "
                "(누르면 한방이 잡은 카메라는 놓아요. 다시 쓰려면 0-7 에서 [적용])"
            )
        shots = []
        cols = st.columns(len(dv.CAM_SLOTS))
        for col, (slot, name) in zip(cols, dv.cam_names().items(), strict=True):
            with col:
                st.markdown(f"**{name}**")
                rgb, depth = dv.frame(slot)
                if rgb is None and depth is None:
                    st.caption("연결 안 됨 (0-7)")
                    continue
                if rgb is not None:
                    st.image(_small(rgb), width="stretch")
                if depth is not None:
                    st.image(
                        cm.depth_to_rgb(_small(depth)), caption=f"{name} 깊이", width="stretch"
                    )
                if st.button("● 촬영", key=f"snap_{slot}", disabled=not ok_folder) or snap_all:
                    if rgb is not None:
                        shots.append((slot, rgb))
                    if depth is not None:
                        shots.append((f"{slot}D", cm.depth_to_rgb(depth)))
        if shots and base:
            # ① PC 에 먼저 저장 → ② 드라이브로 바로 복사 (#114). 드라이브가 안 돼도 PC 는 그대로
            res = ps.save_shots(
                base, [(sid, _png(img)) for sid, img in shots], drive, ss.task, folder.strip()
            )
            msg = f"{len(res['local'])}장 PC 저장"
            if res["copied"]:
                msg += f" · 드라이브 {res['copied']}장"
            st.toast(msg)
            if res["error"]:
                st.warning(res["error"])
        if base and base.exists():
            stat = ps.drive_status(base, drive, ss.task, folder.strip())
            files = sorted(base.glob("*.png"))
            st.caption(
                f"{base.relative_to(w.ROOT)} · PC {stat['local']}장"
                + (f" · 드라이브 {stat['drive']}장" if drive else " · 드라이브 경로 없음")
                + " (레포에 올리지 않음)"
            )
            if files:
                st.image(
                    [str(f) for f in files[-8:]], caption=[f.name for f in files[-8:]], width=100
                )
            if drive and stat["missing"]:
                if st.button(f"못 올린 사진 {len(stat['missing'])}장 드라이브로 올리기"):
                    n = ps.upload_missing(base, drive, ss.task, folder.strip())
                    if n:
                        st.success(f"{n}장 올림 → {ps.drive_dest(drive, ss.task, folder.strip())}")
                    else:
                        st.error(
                            "드라이브 폴더가 없습니다. Google Drive 데스크톱 앱을 켜고 그 폴더 경로를 넣어 주세요 (로그인은 각자 직접)."
                        )
