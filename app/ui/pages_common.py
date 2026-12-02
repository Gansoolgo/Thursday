# ruff: noqa: E501  — 화면 안내 문장(한글)과 표 데이터가 길어서 이 화면 파일만 줄 길이 검사를 풉니다 (spikes/ 와 같은 이유)
"""0 공통 설정 (작업대 지도 제외) — 0-2 물건 · 0-3 카메라 보정 · 0-4 스킬 · 0-5 시작 전 점검 · 0-6 장치 부하 · 0-7 장치 연결.

전부 실제 값입니다 (Issue #69). 장치 · 모델이 없으면 '연결 안 됨' · '모델 없음' 으로 보여 줍니다.
공통 파일(config/*.yaml)은 건드리지 않고 logs/hanbang/ 에 저장합니다 (팀 합의 후 config/ 로).
"""

from __future__ import annotations

import importlib
import re
import subprocess
import time

import psutil
import streamlit as st

from app.core import planner
from app.hw import robot as rb
from app.hw import usb_location as ul
from app.ui import devices as dv
from app.ui import records, settings
from app.ui import slots as sl
from app.ui import widgets as w
from app.vision import calib as cb
from app.vision import table_calib as tc

DEFAULT_OBJECTS = [
    ("block_tray", "블록 트레이", "big", "T"),
    ("block_blue", "파랑 블록", "small", "S1"),
    ("block_yellow", "노랑 블록", "small", "S2"),
    ("block_red", "빨강 블록", "small", ""),
    ("block_green", "초록 블록", "small", ""),
    ("block_orange", "주황 블록", "small", ""),
    ("block_white", "하양 블록", "small", ""),
    ("resistor_case", "저항 케이스", "big", "S3"),
    ("cloth", "손수건", "big", ""),
]
SKILLS = [
    ("detect_objects", "없음", "카메라 정상", "인식 목록 갱신", "모든 작업"),
    (
        "pick_place",
        "object_id, slot_id",
        "대상 있음 · 칸 비었음 · 범위 안",
        "물건이 목표 칸에 있음",
        "block_a",
    ),
    ("hand_over", "object_id", "H 비었음", "H(또는 손 위)에 있음", "block_a, safety"),
    ("optimize_layout", "없음", "사용 기록 있음", "칸 배정표", "block_a"),
    ("verify_result", "object_id, slot_id", "최신 영상", "목표와 일치", "모든 작업"),
    ("unfold_corner", "cloth", "접힌 모서리 보임", "모서리 펴짐", "fold_cloth"),
    ("fold_half", "cloth", "펴진 손수건", "반으로 접힘", "fold_cloth"),
]


def _ai():
    try:
        return importlib.import_module("app.ui.ai")
    except ModuleNotFoundError:
        return None


# ---------------- 0-2 물건 ----------------
def objects_list(world_name: str | None = None) -> list[dict]:
    ss = st.session_state
    if world_name is None:
        world_name = settings.devices_config()["planner_world"]
    key = "objects" if world_name == "color_blocks" else f"objects_{world_name}"
    if key not in ss:
        defaults = DEFAULT_OBJECTS
        if world_name != "color_blocks":
            defaults = [
                (oid, item["display_name"], "small", "")
                for oid, item in planner.load_world(world_name).items()
            ]
        ss[key] = [{"id": i, "이름": n, "크기": s, "제자리": h} for i, n, s, h in defaults]
    return ss[key]


def objects() -> None:
    ss = st.session_state
    world_name = settings.devices_config()["planner_world"]
    items = objects_list(world_name)
    st.caption(
        "로봇이 다룰 수 있는 물건 목록입니다. 여기에 없는 물건은 안전 검사 4번에서 거절됩니다. ID 는 고정, 이름 · 크기 · 제자리는 바꿀 수 있습니다."
    )
    ids = [s.id for s in (ss.get("slots") or sl.default_slots()) if s.zone != "handover_zone"]
    edited = st.data_editor(
        items,
        column_config={
            "id": st.column_config.TextColumn("ID (고정)", disabled=True),
            "크기": st.column_config.SelectboxColumn("크기", options=["small", "big"]),
            "제자리": st.column_config.SelectboxColumn("제자리 칸", options=[""] + ids),
        },
        hide_index=True,
        key=f"obj_ed_{world_name}",
    )
    items[:] = [dict(x) for x in edited]
    c1, c2, c3 = st.columns([2, 2, 1])
    nid = c1.text_input("새 물건 ID", placeholder="block_purple")
    nname = c2.text_input("이름", placeholder="보라 블록")
    if c3.button("추가", type="primary"):
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,31}", nid.strip()):
            st.error("ID 는 영어 소문자·숫자·_ 로 2~32자 (예: block_purple)")
        elif any(o["id"] == nid.strip() for o in items):
            st.error("이미 있는 ID 입니다")
        else:
            items.append(
                {
                    "id": nid.strip(),
                    "이름": nname.strip() or nid.strip(),
                    "크기": "small",
                    "제자리": "",
                }
            )
            st.rerun()
    if st.button("objects.yaml 로 저장"):
        import yaml

        path = w.HANBANG_DIR / "objects.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            o["id"]: {"display_name": o["이름"], "size": o["크기"], "home": o["제자리"] or None}
            for o in items
        }
        path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
        st.success(f"저장됨 → {path.relative_to(w.ROOT)} (팀 합의 후 config/objects.yaml 로)")
    w.save_bar("objects", "물건 등록", "다룰 수 있는 물건 목록", items, task_id="common")


# ---------------- 0-3 카메라 보정 (ArUco, D-16) ----------------
def calib() -> None:
    ss = st.session_state
    st.caption(
        "작업대에 ArUco 마커(DICT_4X4_50, 인쇄)를 4개 이상 놓고 카메라 픽셀 → 작업대 mm 변환을 만듭니다 (US-09 · #5). "
        "원점은 매트 모서리 마커 (D-16). **카메라를 움직이면 다시 해야 합니다.** 마커 인쇄: OpenCV ArUco 생성기, 한 변 40~50 mm."
    )
    layout = ss.setdefault("aruco_layout", {int(k): list(v) for k, v in cb.DEFAULT_LAYOUT.items()})
    edited = st.data_editor(
        [
            {"마커 번호": k, "x mm (사람 쪽)": v[0], "y mm (오른쪽)": v[1]}
            for k, v in layout.items()
        ],
        num_rows="dynamic",
        hide_index=True,
        key="aruco_ed",
    )
    ss.aruco_layout = {
        int(r["마커 번호"]): [float(r["x mm (사람 쪽)"]), float(r["y mm (오른쪽)"])]
        for r in edited
        if r.get("마커 번호") is not None
    }
    for slot, name in dv.cam_names().items():
        with st.container(border=True):
            prev = cb.load(slot, w.HANBANG_DIR)
            c1, c2 = st.columns([3, 1])
            c1.markdown(
                f"**{name}** · "
                + (
                    f"저장된 보정: 평균 {prev['err_mean_mm']} mm · 최대 {prev['err_max_mm']} mm · 마커 {prev['used']}"
                    if prev
                    else "보정 없음"
                )
            )
            if c2.button("지금 화면으로 보정", key=f"cal_{slot}"):
                rgb, _ = dv.frame(slot)
                if rgb is None:
                    st.error("이 카메라가 연결되지 않았습니다 → 0-7 장치 연결")
                    continue
                marks = cb.detect_markers(rgb)
                res = cb.fit_homography(marks, {k: tuple(v) for k, v in ss.aruco_layout.items()})
                st.image(rgb, caption=f"찾은 마커: {sorted(marks) or '없음'}", width=320)
                if res is None:
                    st.error(
                        f"표에 있는 마커가 4개 이상 보여야 합니다 (지금 {len([m for m in marks if m in ss.aruco_layout])}개)"
                    )
                else:
                    path = cb.save(slot, res, w.HANBANG_DIR)
                    records.append("calib", "common", {"camera": slot, **res}, log_dir=w.LOG_DIR)
                    (st.warning if res["err_max_mm"] > 8 else st.success)(
                        f"저장됨 → {path.relative_to(w.ROOT)} · 평균 오차 {res['err_mean_mm']} mm · 최대 {res['err_max_mm']} mm"
                    )
    st.caption("통과 기준은 #5 결과로 정함 (확인 필요). 지금은 최대 8 mm 넘으면 주황.")


# ---------------- 0-4 스킬 ----------------
def skills() -> None:
    st.caption(
        "로봇이 할 줄 아는 동작입니다. AI 계획은 이 목록 안에서만 고르고, 없는 동작은 안전 검사 3번에서 거절됩니다. "
        "구현 상태 = app/skills 에 실제 코드가 있는지 (Skill 은 #10 등 Robotics 담당)."
    )
    trials = [t for d in st.session_state.get("data", {}).values() for t in d["trials"]]
    rows = []
    for name, args, pre, ok, tasks in SKILLS:
        try:
            impl = importlib.util.find_spec(f"app.skills.{name}") is not None
        except (ImportError, ValueError):
            impl = False
        mine = [t for t in trials if name in t["what"]]
        rows.append(
            {
                "Skill": name,
                "인자": args,
                "실행 조건": pre,
                "성공 판정": ok,
                "쓰는 작업": tasks,
                "구현": "있음" if impl else "아직 없음",
                "시험 수": len(mine),
                "성공": sum(t["res"] == "SUCCESS" for t in mine),
            }
        )
    w.table(rows)
    st.caption("공통 결과: SUCCESS / FAILED / UNAVAILABLE / HOLD · 실패 코드는 interfaces.md 8장")
    w.save_bar("skills", "스킬 목록", "Skill Registry", rows, task_id="common")


# ---------------- 0-5 시작 전 점검 (실제 확인) ----------------
def run_checks(placeholder=None) -> list[dict]:
    ss = st.session_state
    slots, robots = ss.get("slots") or sl.default_slots(), ss.get("robots") or sl.ROBOTS
    out = []

    def add(name, ok, note):
        out.append({"점검": name, "결과": "정상" if ok else "문제", "메모": note})
        if placeholder is not None:
            placeholder.dataframe(out, hide_index=True, width="stretch")

    reg = dv.registry()
    fa = reg.arms.get("follower_a")
    add("로봇 팔로워 1 연결 · 보정", bool(fa and fa.ok), fa.status if fa else "연결 안 됨 (0-7)")
    for slot in ("follower_b", "leader_a", "leader_b"):
        a = reg.arms.get(slot)
        if a is not None:
            add(f"{dv.arm_name(slot)} 연결", a.ok, a.status)
    cams = [s for s in dv.CAM_SLOTS if dv.cam(s)]
    add(
        "카메라 (1대 이상)",
        bool(cams),
        ", ".join(dv.cam_name(s) for s in cams) or "연결 안 됨 (0-7)",
    )
    top = cb.load("top", w.HANBANG_DIR)
    add(
        "위 카메라 보정 (0-3)",
        top is not None,
        f"평균 {top['err_mean_mm']} mm" if top else "보정 없음",
    )
    ai = _ai()
    for key, name in (("asr", "음성 인식 모델 (Whisper)"), ("llm", "AI 계획 모델")):
        st_ = ai.model_status(key) if ai else "모델 연결 코드 없음 (#70)"
        add(name, st_ == "준비됨", st_)
    add(
        "마이크 (2-1 에서 실제 녹음 인식 성공)",
        bool(ss.get("mic_ok")),
        "확인됨" if ss.get("mic_ok") else "2-1 에서 한 번 말해 보세요",
    )
    add(
        "비상 정지 (안 눌림)",
        not ss.get("estop"),
        "눌린 상태 — 왼쪽에서 풀어 주세요" if ss.get("estop") else "정상",
    )
    bad = [
        s.id for s in slots if not sl.in_reach(s, ss.get("reach", 330.0), robots)
    ] + sl.outside_table(slots)
    add(
        "작업대 지도 (칸이 팔 범위 · 작업대 안)",
        not bad,
        ("문제: " + ", ".join(bad)) if bad else "정상",
    )
    return out


def precheck() -> None:
    ss = st.session_state
    st.caption(
        "자율 모드(99)를 켜면 이 점검이 먼저 돌고, 하나라도 문제면 시작하지 않습니다. 시연 · 리허설 전에도 여기서 확인하세요. 모두 실제 상태입니다."
    )
    ph = st.empty()
    if st.button("점검 시작", type="primary"):
        ss.checks = run_checks(ph)
        records.append("precheck", "common", {"items": ss.checks}, log_dir=w.LOG_DIR)
    if ss.get("checks"):
        ph.dataframe(ss.checks, hide_index=True, width="stretch")
        bad = [c["점검"] for c in ss.checks if c["결과"] != "정상"]
        (st.error if bad else st.success)(
            "문제가 있어 시작하지 않습니다: " + ", ".join(bad)
            if bad
            else "모두 정상 — 시작할 수 있어요"
        )
    w.save_bar(
        "precheck", "시작 전 점검", "장치 점검 결과", ss.get("checks") or [], task_id="common"
    )


# ---------------- 0-6 장치 부하 (실제 측정) ----------------
def _gpu_npu() -> dict[str, float | None]:
    """Windows 성능 카운터로 GPU · NPU 엔진 사용률 (%) — 1~2초 걸림. 못 읽으면 None."""
    out: dict[str, float | None] = {"내장 GPU": None, "NPU": None}
    for name, counter in (
        ("내장 GPU", r"\GPU Engine(*)\Utilization Percentage"),
        ("NPU", r"\NPU Engine(*)\Utilization Percentage"),
    ):
        try:
            r = subprocess.run(
                ["typeperf", "-sc", "1", counter], capture_output=True, text=True, timeout=8
            )
            lines = [ln for ln in r.stdout.splitlines() if ln.startswith('"')]
            if len(lines) >= 2:
                vals = [
                    float(v.strip('"'))
                    for v in lines[1].split(",")[1:]
                    if v.strip('"').replace(".", "", 1).isdigit()
                ]
                out[name] = round(min(100.0, sum(vals)), 1) if vals else 0.0
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    return out


@st.fragment(run_every=1.0)
def _cpu_mem() -> None:
    ss = st.session_state
    cpu, mem = psutil.cpu_percent(interval=None), psutil.virtual_memory().percent
    for k, v in (("CPU", cpu), ("메모리", mem)):
        ss.load_peak[k] = max(ss.load_peak.get(k, 0), v)
        st.progress(min(v, 100) / 100, text=f"{k} {v:.0f}%" + (" ⚠" if v >= 70 else ""))


def load() -> None:
    ss = st.session_state
    ss.setdefault("load_peak", {})
    st.caption(
        "음성 · 인식 · AI 를 실제로 돌리면서 노트북 한 대(Core Ultra 5 225H)가 버티는지 봅니다 (D-05 · #30). CPU · 메모리는 1초마다, GPU · NPU 는 버튼으로 측정 (Windows 성능 카운터)."
    )
    _cpu_mem()
    if st.button("GPU · NPU 지금 측정"):
        with st.spinner("성능 카운터 읽는 중…"):
            gn = _gpu_npu()
        for k, v in gn.items():
            if v is None:
                st.caption(f"{k}: 이 PC 에서 카운터를 읽을 수 없음")
            else:
                ss.load_peak[k] = max(ss.load_peak.get(k, 0), v)
                st.progress(v / 100, text=f"{k} {v}%")
    st.caption(
        "최고: " + " · ".join(f"{k} {v:.0f}%" for k, v in ss.load_peak.items()) + " · 70% 넘으면 ⚠"
    )
    if st.button("최고값 지우기"):
        ss.load_peak = {}
        st.rerun()
    w.save_bar("load", "장치 부하", "동시 실행 부하 (D-05)", ss.load_peak, task_id="common")


# ---------------- 0-7 장치 연결 ----------------
def _names_editor() -> None:
    """카메라 · 로봇팔 자리 이름 바꾸기 (Issue #78). 이 PC 의 logs/hanbang/names.yaml 에 저장."""
    with st.expander("✏️ 카메라 · 로봇팔 이름 바꾸기"):
        st.caption(
            "보기 · 점검 · 인식 · 티칭 화면에 이 이름이 보입니다. 비우면 기본 이름. "
            "이 PC 에만 저장돼요 (logs/hanbang/names.yaml)."
        )
        cams, arms = dv.cam_names(), dv.arm_names()
        with st.form("names_form", border=False):
            st.markdown("**카메라**")
            cc = st.columns(len(cams))
            new_c = {
                k: col.text_input(dv.CAM_SLOTS[k], v, key=f"nm_cam_{k}")
                for col, (k, v) in zip(cc, cams.items(), strict=True)
            }
            st.markdown("**로봇팔**")
            ac = st.columns(len(arms))
            new_a = {
                k: col.text_input(dv.ARM_SLOTS[k][0], v, key=f"nm_arm_{k}")
                for col, (k, v) in zip(ac, arms.items(), strict=True)
            }
            b1, b2 = st.columns(2)
            save = b1.form_submit_button("이름 저장", type="primary")
            reset = b2.form_submit_button("기본 이름으로")
        if save or reset:
            dv.save_names({} if reset else new_c, {} if reset else new_a)
            for k in list(st.session_state):
                if k.startswith(("nm_cam_", "nm_arm_")):
                    del st.session_state[k]
            st.rerun()


def _calibration_box() -> None:
    """팀 보정값(config/calibration, #81) 적용 상태 · 관절 범위 (Issue #90). 파일 복사만."""
    from app.hw import calibration as cal

    rows = cal.status()
    bad = [r for r in rows if r["state"] != "적용됨"]
    title = "🎯 보정값 (팀 공유) — " + (
        "모두 적용됨" if rows and not bad else f"확인 필요 {len(bad)}개"
    )
    with st.expander(title, expanded=bool(bad)):
        boot = dv.calibration_boot()
        if boot["added"]:
            st.success("한방을 켤 때 자동 적용: " + ", ".join(boot["added"]))
        if boot["error"]:
            st.error(f"자동 적용 실패: {boot['error']}")
        st.caption(
            f"레포 `{cal.REPO_LABEL}` → LeRobot 보정 폴더 `{cal.lerobot_dir()}`. "
            "PC 에 없는 파일은 켤 때 자동 복사, 이미 있는 파일은 건드리지 않아요. "
            "0-7 에서 팔을 연결할 때 '캘리브레이션 id' 가 이 파일 이름(id)과 같아야 해요."
        )
        if not rows:
            st.warning(
                "레포에 보정 파일이 없습니다 (config/calibration). main 을 받아 주세요 (#81)."
            )
            return
        st.dataframe(
            [
                {"id": r["id"], "종류": r["kind"], "상태": r["state"], "파일": r["file"]}
                for r in rows
            ],
            hide_index=True,
            width="stretch",
        )
        pick = st.selectbox("관절 범위 보기", [r["id"] for r in rows], key="cal_pick")
        rel = next(r["file"] for r in rows if r["id"] == pick)
        st.dataframe(cal.joint_table(cal.REPO_DIR / rel), hide_index=True, width="stretch")
        st.caption(
            "MIN ~ MAX = 모터 값(0~4095, 한 바퀴) 중 이 관절이 움직이는 범위, 기준점 = homing_offset"
        )
        if any(r["state"] in ("없음", "다름") for r in rows):
            sure = st.checkbox(
                "이 PC 의 다른 보정 파일을 레포 값으로 바꿈 (원래 파일은 .bak-시각 으로 백업)",
                key="cal_sure",
            )
            if st.button("레포 값으로 맞추기", disabled=not sure, key="cal_apply"):
                out = cal.apply_repo()
                st.success(
                    f"추가 {len(out['added'])}개 · 바꿈 {len(out['replaced'])}개"
                    + (
                        f" · 백업 {', '.join(b.name for b in out['backups'])}"
                        if out["backups"]
                        else ""
                    )
                )


@st.cache_resource(show_spinner=False)
def _usb_scan() -> list[int]:
    """열리는 USB 카메라 번호 (조금 걸림). 결과는 프로그램 전체가 같이 씀 — '다시 찾기' 로만 새로."""
    from app.hw import camera as cm

    return cm.list_usb_cameras()


def devices() -> None:
    ss = st.session_state
    st.caption(
        "실제 로봇팔 · 카메라를 연결합니다. 연결한 장치는 툴 전체(보기 · 티칭 · 촬영 · 점검 · 자율 모드)가 같이 씁니다. "
        "포트는 한 프로그램만 쓸 수 있어요 (ArmStudio · 다른 터미널을 먼저 끄세요)."
    )
    st.dataframe(dv.status_rows(), hide_index=True, width="stretch")
    _calibration_box()
    _names_editor()
    if st.button("포트 · 카메라 다시 찾기"):
        ss.pop("ports", None)
        ss.pop("usb_cams", None)
        _usb_scan.clear()  # 다시 찾기 버튼일 때만 실제로 다시 엶
        ss.pop("usb_locs", None)
        for slot in dv.ARM_SLOTS:  # 새로 찾은 포트로 자동 선택을 다시 (#99)
            ss.pop(f"port_{slot}", None)
        for slot in dv.CAM_SLOTS:  # 카메라도 구멍 위치로 다시 (#106)
            ss.pop(f"camsrc_{slot}", None)
    if "ports" not in ss:
        ss.ports = rb.find_ports()
    st.markdown(
        "**로봇팔 (SO-101 · LeRobot)** — 12 V 전원 = 팔로워, 5 V = 리더. "
        "포트는 보드 시리얼 번호로 자동 선택 (config/devices.yaml, 안 맞으면 직접 고르기)"
    )
    ports = [p.device for p in ss.ports]
    info = {p.device: p for p in ss.ports}
    # 시리얼 → 팔 이름: 포트 목록에서 "COM6 · … · 5B3D041258 (팔로워암 1)" 처럼 보이게
    owner = {
        str(settings.robot_default(s).get("serial") or "").upper(): dv.arm_name(s)
        for s in dv.ARM_SLOTS
    }

    def port_label(p: str) -> str:
        if p == "-":
            return p
        i = info.get(p)
        if i is None:
            return p
        who = owner.get(i.serial.upper()) if i.serial else None
        if who:  # 아는 팔: 이름을 앞에 (칸이 좁아 뒤쪽은 잘림). 설명은 4대가 같아(CH343) 뺌
            return f"{p} · {who} · {i.serial}"
        return " · ".join(x for x in (p, i.description, i.serial) if x)

    if not ports:
        st.info("연결된 COM 포트가 없습니다. USB 를 꽂고 '다시 찾기'.")
    for slot, (_, role, default_id) in dv.ARM_SLOTS.items():
        name = dv.arm_name(slot)
        a = dv.registry().arms.get(slot)
        cfg = settings.robot_default(slot)
        auto = rb.pick_port(ss.ports, cfg.get("port"), cfg.get("serial"))
        key = f"port_{slot}"
        if key not in ss or ss[key] not in ["-"] + ports:  # 처음 · 포트가 빠졌을 때만
            ss[key] = auto or "-"
        with st.container(border=True):
            c1, c2, c3, c4 = st.columns([2, 2, 1, 1])
            port = c1.selectbox(
                f"{name} 포트" + (" (시리얼로 자동 선택)" if auto and ss[key] == auto else ""),
                ["-"] + ports,
                key=key,
                format_func=port_label,
            )
            aid = c2.text_input(
                "캘리브레이션 id",
                settings.robot_default(slot).get("id") or default_id,
                key=f"aid_{slot}",
                help="lerobot-calibrate 때 쓴 --id (기본값: config/devices.yaml)",
            )
            if c3.button("연결", key=f"con_{slot}", disabled=port == "-"):
                with st.spinner(f"{name} 연결 중…"):
                    dv.connect_arm(slot, port, aid.strip() or default_id)
                st.rerun()
            if c4.button("끊기", key=f"dis_{slot}", disabled=a is None):
                dv.disconnect_arm(slot)
                st.rerun()
            if a is not None:
                (st.success if a.ok else st.warning)(
                    f"{a.status}" + (f" — {a.error}" if a.error else "")
                )
                if a.ok and role == "follower":
                    t1, t2 = st.columns(2)
                    if t1.button("토크 켜기", key=f"ton_{slot}"):
                        a.torque(True)
                    sure = t2.checkbox(
                        "팔을 손으로 받치고 있음 (토크 끄면 팔이 떨어짐)", key=f"tsure_{slot}"
                    )
                    if t2.button("토크 끄기", key=f"toff_{slot}", disabled=not sure):
                        a.torque(False)
    st.markdown("**카메라** — USB 카메라는 번호로, HP60C 는 bridge(spikes/hp60c) 를 먼저 켠 뒤")
    if "usb_cams" not in ss:
        with st.spinner("USB 카메라 찾는 중… (처음 한 번 10초쯤)"):
            # 프로그램 전체에 한 번만 기억 (cache): 찾는 10초 사이에 화면이 다시 그려지면
            # 화면 기억(ss)에 넣기 전에 끊겨 처음부터 다시 찾는 일이 반복됐음 (12-02)
            ss.usb_cams = _usb_scan()
    if "usb_locs" not in ss:  # 꽂은 USB 구멍 위치 (카메라를 열지 않고 읽음, #106)
        ss.usb_locs = ul.list_cameras()
    hole = {c.index: ul.saved_location(c) for c in ss.usb_locs}
    # HP60C 번호는 bridge 의 포트 표로 고정 (권장: 0번 = 상단, 1번 = 측면, #37)
    opts = ["none"] + [f"usb:{i}" for i in ss.usb_cams] + ["hp60c:0", "hp60c:1"]
    label = {
        "none": "없음",
        "hp60c:0": "HP60C 0번 · 상단 (컬러 + 깊이)",
        "hp60c:1": "HP60C 1번 · 측면 (컬러 + 깊이)",
    } | {
        f"usb:{i}": f"USB 카메라 {i}" + (f" · 허브 {hole[i]}" if hole.get(i) else "")
        for i in ss.usb_cams
    }
    st.caption(
        "USB 카메라는 꽂은 **허브 구멍 위치**로 자동 선택 (config/devices.yaml 의 usb@위치). "
        "다른 구멍에 꽂았으면 고른 뒤 '짝 맞추기' — 이 PC 에만 저장"
    )
    cols = st.columns(len(dv.CAM_SLOTS))
    for col, (slot, name) in zip(cols, dv.cam_names().items(), strict=True):
        with col:
            key = f"camsrc_{slot}"
            auto = dv.pick_cam(dv.cam_default(slot), ss.usb_locs, ss.usb_cams)
            if key not in ss or ss[key] not in opts:  # 처음 · 카메라가 빠졌을 때만
                ss[key] = auto if auto in opts else "none"
            src = st.selectbox(
                name
                + (
                    " (구멍 위치로 자동 선택)"
                    if auto and auto.startswith("usb:") and ss[key] == auto
                    else ""
                ),
                opts,
                key=key,
                format_func=label.get,
            )
            i = int(src[4:]) if src.startswith("usb:") else None
            if i is not None and hole.get(i) and dv.cam_default(slot) != f"usb@{hole[i]}":
                if st.button(f"짝 맞추기 (허브 {hole[i]})", key=f"campair_{slot}"):
                    dv.save_cam_pair(slot, hole[i])
                    st.rerun()
            if st.button("적용", key=f"camapp_{slot}"):
                with st.spinner("여는 중…"):
                    dv.connect_cam(slot, src)
                if slot in tc.CAM_KEY and dv.cam(slot):  # 방식 A: 연결할 때 보정 검사 한 번 (#129)
                    with st.spinner("보정 검사 중… (코너 마커)"):
                        _calib_check(slot)
                st.rerun()
            c = dv.registry().cams.get(slot)
            if c is not None:
                (st.success if c.status == "연결됨" else st.warning)(
                    c.status + (f" — {c.error}" if c.error else "")
                )
                rgb, _ = dv.frame(slot)
                if rgb is not None:
                    st.image(rgb, width="stretch")


# ---------------- 0-8 보정값 재계산 (Issue #129, 방식 A) ----------------
def _read_rgb(slot: str):
    return lambda: dv.frame(slot)[0]


def _calib_check(slot: str) -> dict:
    """지금 화면의 코너 마커로 보정 검사 → tc.LAST 에 남김 (왼쪽 메뉴에 표시)."""
    cfg = tc.load()
    r = tc.check(tc.grab(_read_rgb(slot)), cfg, slot)
    r["time"] = time.strftime("%H:%M")
    r["cfg_date"] = cfg["cameras"].get(tc.CAM_KEY[slot], {}).get("date")  # 어느 보정으로 검사했나
    tc.LAST[slot] = r
    return r


_calib_proc: subprocess.Popen | None = None


def _open_calib_window() -> None:
    """보정 실시간 창(app/ui/calib_view.py)을 따로 실행. 이미 떠 있으면 다시 안 띄움."""
    global _calib_proc
    if _calib_proc is not None and _calib_proc.poll() is None:
        st.info("보정 창이 이미 열려 있어요 (작업 표시줄 'Thursday calibration')")
        return
    import os
    import sys

    _calib_proc = subprocess.Popen(
        [sys.executable, "-m", "app.ui.calib_view"],
        cwd=w.ROOT,
        env=dict(os.environ, PYTHONUTF8="1"),
    )
    st.toast("보정 창을 띄웠어요 (작업 표시줄 'Thursday calibration', 몇 초 걸림)")


def _calib_source(slot: str) -> str:
    """보정 카메라 기본 연결: 0-7 기본값(config/devices.yaml) → 없으면 HP60C 번호 규칙 (#37: 0 = 위, 1 = 측면)."""
    src = dv.cam_default(slot)
    if src.startswith("hp60c") or src.startswith("usb:"):
        return src
    return {"top": "hp60c:0", "side": "hp60c:1"}[slot]


@st.fragment(run_every=1.0)
def _live(slot: str) -> None:
    """지금 화면 + 찾은 마커(초록) · 보정이 기대하는 코너 마커 자리(빨강 +). 1초마다 갱신."""
    rgb, _ = dv.frame(slot)
    if rgb is None:
        st.caption("화면이 아직 안 옵니다 (HP60C 가 USB 에서 빠졌다 붙는 중일 수 있음)")
        return
    det = tc.detect(rgb)
    seen = sorted(i for i in det if i in (0, 1, 2, 3))
    st.image(
        tc.overlay(rgb, det, tc.load(), slot),
        caption=f"초록 = 지금 찾은 마커 · 빨강 + = 보정이 기대하는 자리 (겹치면 맞음) · 코너 마커 보임 {seen}",
        width="stretch",
    )


def _check_text(r: dict) -> str:
    per = " · ".join(f"{i}번 {e}" for i, e in r["err_mm"].items())
    hidden = f" · 안 보임 {r['missing']}" if r.get("missing") else ""
    return {
        "ok": f"✅ 보정 맞음 — 코너 마커 최대 {r['max_mm']} mm ({per}{hidden})",
        "warn": f"⚠ 틀어짐 — 코너 마커가 최대 {r['max_mm']} mm 벗어남 ({per}{hidden}). "
        "카메라 · 매트가 움직였는지 보고 아래 [다시 계산]",
        "unknown": f"❔ 코너 마커가 2개 미만으로 보여 판단 못 함 (보인 번호 {r['seen']}) — 팔 · 손을 치우고 다시 검사",
        "none": "— 이 카메라의 보정값이 없습니다 (config/camera_calibration.yaml)",
    }[r["status"]] + (f" · {tc.used_text(r)}" if tc.used_text(r) else "")


def recalib() -> None:
    ss = st.session_state
    st.caption(
        "카메라가 밀리면 저장한 보정으로는 1.5~4 cm 옆을 집으러 갑니다 (#5). 매트 네 모서리 마커(0~3번)의 실제 위치를 "
        f"알기 때문에, 지금 화면에서 마커를 다시 찾아 **검사**하고 틀어졌으면 **다시 계산**합니다. 경고 기준 {tc.WARN_MM:.0f} mm. "
        "카메라를 0-7 에서 [적용]할 때 자동으로 한 번 검사합니다 (방식 A). **기준은 팀 값 config/** (#133). "
        "다시 계산한 값은 **이 PC 에만** 저장 (logs/hanbang/camera_calibration.yaml) — 시연 장비를 다시 보정하면 "
        "config/ 를 PR 로 고칩니다. 검사 결과에는 어느 값(팀 · 이 PC)과 날짜로 쟀는지 같이 나옵니다."
    )
    b1, b2 = st.columns([1, 2])
    if b1.button("📺 보정 창 열기 (실시간)", type="primary", key="rc_window"):
        _open_calib_window()
    b2.caption(
        "끊김 없는 별도 창에서 위 · 측면을 보며 팔 · 물건을 치우고 [다시 계산] → [저장]. "
        "HP60C 는 브리지로 읽어서 한방과 같이 써도 충돌 없음. 저장 뒤 아래 [검사] 로 확인."
    )
    cfg = tc.load()
    for slot, r in list(tc.LAST.items()):  # 창에서 새로 저장했으면 예전 검사 결과는 지움
        cam = cfg["cameras"].get(tc.CAM_KEY[slot], {})
        if r.get("cfg_date") != cam.get("date"):
            tc.LAST.pop(slot, None)
    for slot in tc.CAM_KEY:
        name = dv.cam_name(slot)
        cam = cfg["cameras"].get(tc.CAM_KEY[slot])
        with st.container(border=True):
            st.markdown(
                f"**{name}** (`{slot}` = 보정 `{tc.CAM_KEY[slot]}`) · "
                + (
                    f"지금 쓰는 보정: {cam['source']} 값 · {cam.get('date', '날짜 없음')}"
                    if cam
                    else "보정값 없음"
                )
            )
            if not dv.cam(slot):
                src = _calib_source(slot)
                c1, c2 = st.columns([3, 1])
                c1.caption(f"카메라가 연결되지 않았습니다 — 여기서 바로 열기: {src}")
                if c2.button("카메라 연결", key=f"rc_con_{slot}"):
                    with st.spinner("여는 중…"):
                        dv.connect_cam(slot, src)
                        if dv.cam(slot):
                            _calib_check(slot)  # 방식 A: 연결할 때 한 번 검사
                    if not dv.cam(slot):
                        st.error(
                            f"못 열었어요 ({src}) — HP60C 브리지가 켜져 있는지, 다른 프로그램이 쓰는지 확인"
                        )
                    else:
                        st.rerun()
                continue
            _live(slot)
            last = tc.LAST.get(slot)
            if last:
                (st.success if last["status"] == "ok" else st.warning)(
                    f"[{last['time']} 검사] " + _check_text(last)
                )
            b1, b2, b3 = st.columns(3)
            if b1.button("검사", key=f"rc_chk_{slot}"):
                with st.spinner("코너 마커 찾는 중…"):
                    _calib_check(slot)
                st.rerun()
            if b2.button("지금 화면으로 다시 계산", key=f"rc_fit_{slot}"):
                with st.spinner("코너 마커 찾는 중…"):
                    ss[f"rc_new_{slot}"] = tc.recalibrate(tc.grab(_read_rgb(slot)), cfg["markers"])
            if (
                cam
                and cam["source"] == "이 PC"
                and b3.button("팀 기본값으로 되돌리기", key=f"rc_reset_{slot}")
            ):
                tc.reset_local(slot)
                tc.LAST.pop(slot, None)
                st.rerun()
            new = ss.get(f"rc_new_{slot}")
            if new and not new["ok"]:
                st.error(new["reason"])
            elif new:
                st.info(
                    f"새 보정: 마커 {new['markers_used']} · {new['points']}점 · 맞춘 오차 평균 "
                    f"{new['fit_err_mean_mm']} mm · 최대 {new['fit_err_max_mm']} mm · "
                    f"holdout(마커 하나 빼고 잰 오차) 평균 {new['holdout_err_mean_mm']} mm · "
                    f"최대 {new['holdout_err_max_mm']} mm"
                )
                swap = tc.swap_check(new, tc.team_only(), slot)  # 위 · 측면 바뀜 확인 (#133)
                if swap:
                    st.warning("⚠ " + swap)
                sure = (
                    st.checkbox("화면을 보고 이 카메라가 맞음", key=f"rc_sure_{slot}")
                    if swap
                    else True
                )
                if st.button(
                    "이 값 저장 (이 PC)", key=f"rc_save_{slot}", type="primary", disabled=not sure
                ):
                    tc.save_local(slot, new)
                    records.append(
                        "calib_recalc", "common", {"camera": slot, **new}, log_dir=w.LOG_DIR
                    )
                    ss.pop(f"rc_new_{slot}", None)
                    with st.spinner("저장한 값으로 다시 검사…"):
                        _calib_check(slot)
                    st.rerun()


PAGES = {
    "objects": objects,
    "calib": calib,
    "skills": skills,
    "precheck": precheck,
    "load": load,
    "devices": devices,
    "recalib": recalib,
}
