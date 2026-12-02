# ruff: noqa: E501  — 화면 안내 문장(한글)과 표 데이터가 길어서 이 화면 파일만 줄 길이 검사를 풉니다 (spikes/ 와 같은 이유)
"""1 가르치기 — 1-1 티칭 · 1-2 리더암 시범 · 1-3 관절값 저장 기록 · 1-4 모방학습 데이터 (실제 팔, Issue #69).

- 자세 저장 = 팔로워 1 의 실제 관절값. 재생 = 실제 팔로워가 저속으로 움직임 (사람이 누를 때만, ■ 정지 항상).
- 시범 녹화 = 리더(없으면 팔로워)의 실제 관절값을 30번/초 기록 → logs/hanbang/demos/<작업>/ep_xxx.jsonl
- 모방학습(ACT) 학습은 LeRobot 데이터셋이 필요 → 실제 명령(lerobot-record · lerobot-train)을 안내하고 결과만 기록.
팔이 연결되지 않으면 버튼이 막히고 '연결 안 됨' 을 보여 줍니다 (가짜 값 없음).
"""

from __future__ import annotations

import json
import time

import streamlit as st

from app.ui import devices as dv
from app.ui import logic as lg
from app.ui import widgets as w

FOLLOWER = "follower_a"


def _need_follower() -> bool:
    if dv.arm(FOLLOWER) is None:
        st.warning("팔로워 1 가 연결되지 않았습니다 → 0-7 장치 연결")
        return False
    return True


def _start(
    targets: list[list[float]], speed: int, label: str, on_done, pause_s: float = 0.0
) -> None:
    """실제 팔로워를 별도 스레드로 움직인다 → 아래 '보기 → 3D' 가 실제 관절값으로 따라 움직임."""
    r = dv.start_motion(FOLLOWER, targets, speed, label, on_done, pause_s)
    msg = {
        "STARTED": f"움직이기 시작: {label} (■ 정지는 왼쪽)",
        "BUSY": "이미 움직이는 중입니다",
        "ESTOP": "정지 상태입니다 — 왼쪽 '정지 풀기'",
        "UNAVAILABLE": "팔로워 1 가 연결되지 않았습니다",
    }[r]
    (st.toast if r == "STARTED" else st.warning)(msg)


@st.fragment(run_every=0.5)
def _motion_status() -> None:
    m = dv.registry().motion
    if m and not m["done"]:
        st.info(f"움직이는 중: {m['label']} · {m['step']}/{m['n']}")
    elif m and m["done"]:
        (st.success if m["res"] == "SUCCESS" else st.error)(
            f"마지막 동작: {m['label']} → {m['res']} ({m.get('ms', 0)} ms)"
        )


def teach() -> None:
    d, c = w.td(), w.cfg("teach")
    st.caption(
        "팔 자세에 이름을 붙여 저장하고, 고치고, 실제로 재생합니다. 저장 = 팔로워 1 의 지금 관절값. 재생은 저속 (속도 상한은 코드에 고정)."
    )
    ok = _need_follower()
    c1, c2 = st.columns([3, 1])
    name = c1.text_input("새 자세 이름", placeholder="트레이 위", key="pose_name")
    if c2.button("지금 자세 저장", type="primary", disabled=not ok):
        j = dv.joints(FOLLOWER)
        if not name.strip():
            st.error("자세 이름을 먼저 입력하세요")
        elif j is None:
            st.error("관절값을 읽지 못했습니다")
        else:
            d["poses"].append(
                {
                    "n": name.strip(),
                    "j": w.clamp_joints(j),
                    "spd": None,
                    "memo": "",
                    "runs": [],
                    "edits": [],
                }
            )
            st.toast(f'"{name.strip()}" 저장')
    w.table(
        [
            {
                "#": i + 1,
                "이름": p["n"],
                "관절 1~6": " ".join(f"{v:g}" for v in p["j"]),
                "속도 %": p["spd"] or c["spd"],
                "재생": len(p["runs"]),
                "성공률": lg.pct_ci(sum(r["res"] == "SUCCESS" for r in p["runs"]), len(p["runs"])),
            }
            for i, p in enumerate(d["poses"])
        ],
        "저장된 자세가 없습니다. 팔을 원하는 자세로 두고 '지금 자세 저장'.",
    )
    if d["poses"] and st.button(
        f"⏭ 1→{len(d['poses'])} 순서 재생 (실제 팔)",
        disabled=not ok or st.session_state.get("estop", False),
    ):
        poses, trials = list(d["poses"]), d["trials"]

        def done(res, ms, step, poses=poses, trials=trials, spd=c["spd"]):
            for k, p in enumerate(poses[:step]):
                p["runs"].append(
                    {
                        "t": w.now(),
                        "via": "순서 재생",
                        "res": "SUCCESS" if k < step - 1 or res == "SUCCESS" else res,
                        "ms": ms,
                        "spd": p["spd"] or spd,
                    }
                )
            trials.append(
                {
                    "t": w.now(),
                    "what": f"순서 재생 1→{len(poses)}",
                    "res": res,
                    "sec": round(ms / 1000, 2),
                    "h": "",
                }
            )

        _start(
            [p["j"] for p in poses],
            min(p["spd"] or c["spd"] for p in poses),
            f"순서 재생 1→{len(poses)}",
            done,
            c["wait"],
        )
    _motion_status()
    if not d["poses"]:
        w.cfg_box("teach")
        return
    st.divider()
    names = [f"{i + 1}. {p['n']}" for i, p in enumerate(d["poses"])]
    i = names.index(st.selectbox("자세 고르기 (상세)", names))
    p = d["poses"][i]
    left, right = st.columns(2)
    with left, st.form(f"pose_{i}"):
        nn = st.text_input("이름", p["n"])
        shown = w.clamp_joints(p["j"])  # 범위 밖으로 저장된 옛 자세도 화면이 멈추지 않게
        vals = [
            st.number_input(
                w.JL[k],
                float(w.JMIN[k]),
                float(w.JMAX[k]),
                shown[k],
                1.0,
                key=f"pj_{i}_{k}",
            )
            for k in range(6)
        ]
        follow = st.checkbox(f"작업 설정 속도 따르기 (지금 {c['spd']}%)", value=p["spd"] is None)
        spd = st.slider("이 자세만의 속도 %", 5, 30, p["spd"] or c["spd"])
        memo = st.text_area("메모", p["memo"], placeholder="이 자세에서 조심할 점")
        if st.form_submit_button("변경 저장", type="primary"):
            ch = []
            if nn.strip() and nn.strip() != p["n"]:
                ch.append(f'이름 "{p["n"]}" → "{nn.strip()}"')
                p["n"] = nn.strip()
            nj = w.clamp_joints(vals)
            ch += [
                f"관절 {k + 1}: {a} → {b}"
                for k, (a, b) in enumerate(zip(p["j"], nj, strict=True))
                if a != b
            ]
            p["j"] = nj
            ns = None if follow else spd
            if ns != p["spd"]:
                ch.append(f"속도: {p['spd'] or '작업 설정'} → {ns or '작업 설정'}")
                p["spd"] = ns
            p["memo"] = memo
            p["edits"][:0] = [{"t": w.now(), "m": m} for m in ch]
            st.toast(f"저장됨 ({len(ch)}개 변경)" if ch else "바뀐 값이 없습니다")
    with right:
        if st.button(
            "▶ 이 자세로 가기 (실제 팔)",
            key=f"go_{i}",
            disabled=not ok or st.session_state.get("estop", False),
        ):
            spd, trials = p["spd"] or c["spd"], d["trials"]

            def done(res, ms, step, p=p, spd=spd, trials=trials):
                p["runs"].append({"t": w.now(), "via": "단독", "res": res, "ms": ms, "spd": spd})
                trials.append(
                    {
                        "t": w.now(),
                        "what": f'"{p["n"]}" 가기',
                        "res": res,
                        "sec": round(ms / 1000, 2),
                        "h": "",
                    }
                )

            _start([p["j"]], spd, f'"{p["n"]}" 가기', done)
        if st.button("지금 팔 자세로 덮어쓰기", key=f"ow_{i}", disabled=not ok):
            j = dv.joints(FOLLOWER)
            if j is not None:
                old, p["j"] = p["j"], w.clamp_joints(j)
                p["edits"].insert(
                    0, {"t": w.now(), "m": f"지금 팔 자세로 덮어씀 ({old} → {p['j']})"}
                )
        if st.button("3D 미리보기 (실제 팔은 안 움직임)", key=f"pv_{i}"):
            st.session_state.preview = list(p["j"])
        st.markdown("**재생 기록**")
        w.table(p["runs"][::-1], "아직 재생한 적이 없습니다.")
        st.markdown("**변경 기록**")
        w.table(p["edits"], "아직 바꾼 적이 없습니다.")
        if st.checkbox("이 자세 지우기", key=f"del_{i}") and st.button(
            "정말 지우기", key=f"dely_{i}"
        ):
            d["poses"].pop(i)
            st.rerun()
    w.cfg_box("teach")
    w.save_bar("teach", "티칭 자세", "팔 자세 저장 · 재생", d["poses"])


@st.fragment(run_every=0.033)
def _record_tick() -> None:
    ss = st.session_state
    rec = ss.get("rec")
    if not rec:
        return
    j = dv.joints(rec["slot"])
    if j is not None:
        rec["frames"].append({"t": round(time.time() - rec["t0"], 3), "j": j})
    st.info(
        f"녹화 중 · {time.time() - rec['t0']:.1f}초 · {len(rec['frames'])} 프레임 ({dv.arm_name(rec['slot'])})"
    )


def demo() -> None:
    d, ss = w.td(), st.session_state
    st.caption(
        "리더 팔을 손으로 움직이면(원격조작은 보기 → 3D 에서 켜기) 그 실제 관절값을 30번/초 기록합니다. 리더가 없으면 팔로워를 손으로 움직여(토크 끈 상태) 기록합니다. "
        "파일: logs/hanbang/demos/<작업>/ep_xxx.jsonl"
    )
    src = "leader_a" if dv.arm("leader_a") else FOLLOWER if dv.arm(FOLLOWER) else None
    if src is None:
        st.warning("리더 1 또는 팔로워 1 를 연결하세요 → 0-7 장치 연결")
    if ss.get("rec"):
        _record_tick()
        if st.button("■ 녹화 끝", type="primary"):
            rec, ss.rec = ss.rec, None
            ep = f"ep_{len(d['demos']):03d}"
            folder = w.HANBANG_DIR / "demos" / ss.task
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"{ep}.jsonl"
            path.write_text("\n".join(json.dumps(f) for f in rec["frames"]), encoding="utf-8")
            sec = rec["frames"][-1]["t"] if rec["frames"] else 0
            d["demos"].append(
                {
                    "t": w.now(),
                    "ep": ep,
                    "sec": round(sec, 1),
                    "frames": len(rec["frames"]),
                    "src": dv.arm_name(rec["slot"]),
                    "file": str(path.relative_to(w.ROOT)),
                    "use": True,
                    "memo": "",
                }
            )
            st.rerun()
    elif st.button("● 녹화 시작", type="primary", disabled=src is None):
        ss.rec = {"slot": src, "t0": time.time(), "frames": []}
        st.rerun()
    if d["demos"]:
        edited = st.data_editor(
            [
                {k: x[k] for k in ("ep", "t", "sec", "frames", "src", "use", "memo")}
                for x in d["demos"]
            ],
            column_config={"use": st.column_config.CheckboxColumn("학습에 사용"), "memo": "메모"},
            disabled=["ep", "t", "sec", "frames", "src"],
            hide_index=True,
            key="demo_ed",
        )
        for x, e in zip(d["demos"], edited, strict=False):
            x["use"], x["memo"] = e["use"], e["memo"]
        names = [x["ep"] for x in d["demos"]]
        pick = st.selectbox("시범 고르기", names)
        x = d["demos"][names.index(pick)]
        spd = st.slider("재생 속도 %", 5, 30, 15, key="demo_spd")
        if st.button(
            "▶ 팔로워로 재생 (실제 팔)", disabled=dv.arm(FOLLOWER) is None or ss.get("estop", False)
        ):
            frames = [
                json.loads(ln)
                for ln in (w.ROOT / x["file"]).read_text(encoding="utf-8").splitlines()
                if ln.strip()
            ]
            targets = [f["j"] for f in frames[::3]]  # 10번/초로 줄여 따라가기
            trials = d["trials"]

            def done(res, ms, step, ep=x["ep"], trials=trials):
                trials.append(
                    {
                        "t": w.now(),
                        "what": f"{ep} 시범 재생",
                        "res": res,
                        "sec": round(ms / 1000, 2),
                        "h": "",
                    }
                )

            _start(targets, spd, f"{x['ep']} 시범 재생", done)
        _motion_status()
    else:
        st.caption("아직 시범이 없습니다.")
    w.save_bar("demo", "리더암 시범", "리더 팔 시범 녹화", d["demos"])


def jhist() -> None:
    d = w.td()
    st.caption(
        "연결된 팔의 지금 관절값을 한 줄로 남깁니다. 두 줄을 고르면 관절마다 몇 도 달라졌는지 비교합니다."
    )
    slots = [s for s in dv.ARM_SLOTS if dv.arm(s)]
    if not slots:
        st.warning("연결된 팔이 없습니다 → 0-7 장치 연결")
    c1, c2, c3, c4 = st.columns([2, 3, 1, 1.3])
    slot = c1.selectbox(
        "어느 팔",
        slots or ["-"],
        format_func=lambda s: dv.arm_name(s) if s in dv.ARM_SLOTS else "없음",
    )
    memo = c2.text_input("메모", placeholder="블록 위 2cm", key="js_memo")
    who = c3.text_input("누가", "나", key="js_who")
    if c4.button("지금 관절값 저장", type="primary", disabled=not slots):
        j = dv.joints(slot)
        if j is None:
            st.error("관절값을 읽지 못했습니다")
        else:
            d["jsnaps"].append(
                {
                    "t": w.now(),
                    "who": who or "나",
                    "src": dv.arm_name(slot),
                    "j": j,
                    "memo": memo,
                }
            )
    w.table(
        [
            {
                "#": i + 1,
                "시각": x["t"],
                "누가": x["who"],
                "팔": x.get("src", ""),
                "관절 1~6": " ".join(f"{v:g}" for v in x["j"]),
                "메모": x["memo"],
            }
            for i, x in enumerate(d["jsnaps"])
        ]
    )
    if len(d["jsnaps"]) >= 2:
        opts = [f"{i + 1}. {x['t']} {x['memo']}" for i, x in enumerate(d["jsnaps"])]
        sel = st.multiselect("비교할 두 줄", opts, max_selections=2)
        if len(sel) == 2:
            a, b = (d["jsnaps"][opts.index(s)]["j"] for s in sel)
            w.table(
                [
                    {
                        "관절": w.JL[k],
                        "A": a[k],
                        "B": b[k],
                        "차이": round(b[k] - a[k], 1),
                        "5도 넘음": abs(b[k] - a[k]) > 5,
                    }
                    for k in range(6)
                ]
            )
    if d["jsnaps"]:
        k = st.selectbox(
            "한 줄 골라서",
            [f"{i + 1}. {x['t']} {x['memo']}" for i, x in enumerate(d["jsnaps"])],
            key="js_pick",
        )
        x = d["jsnaps"][int(k.split(".")[0]) - 1]
        c1, c2 = st.columns(2)
        if c1.button("3D 미리보기 (실제 팔은 안 움직임)"):
            st.session_state.preview = list(x["j"])
        if c2.button("티칭 자세로 만들기"):
            d["poses"].append(
                {
                    "n": x["memo"] or f"관절값 {x['t']}",
                    "j": w.clamp_joints(x["j"]),
                    "spd": None,
                    "memo": "",
                    "runs": [],
                    "edits": [],
                }
            )
            st.toast("1-1 티칭에 추가됨")
    w.save_bar("jhist", "관절값 저장 기록", "관절값 스냅샷 · 비교", d["jsnaps"])


def ds() -> None:
    d = w.td()
    st.caption(
        "모방학습(ACT)은 LeRobot 데이터셋(카메라 영상 + 관절)으로 학습합니다 (US-12). 녹화 · 학습은 터미널에서 LeRobot 명령으로 하고, 결과(실제 시험 성공률)를 여기 기록합니다."
    )
    port = dv.registry().arms.get(FOLLOWER)
    lport = dv.registry().arms.get("leader_a")
    st.code(
        "# 1) 데이터 모으기 (사람이 리더로 시범, 카메라 포함) — 툴의 팔 연결을 먼저 '끊기'\n"
        f"lerobot-record --robot.type=so101_follower --robot.port={port.port if port else 'COM4'} --robot.id=follower "
        f"--teleop.type=so101_leader --teleop.port={lport.port if lport else 'COM5'} --teleop.id=leader "
        f'--dataset.repo_id=thursday/{st.session_state.task} --dataset.num_episodes=20 --dataset.single_task="{w.td()["manual"]["name"]}" --dataset.push_to_hub=false\n'
        "# 2) 학습 (CPU 는 오래 걸림)\n"
        f"lerobot-train --policy.type=act --dataset.repo_id=thursday/{st.session_state.task} --output_dir=outputs/act_{st.session_state.task}",
        language="powershell",
    )
    with st.form("ds_add"):
        c1, c2, c3 = st.columns(3)
        name = c1.text_input("학습한 모델 이름", placeholder="act_block_v1")
        n = c2.number_input("시험 횟수", 0, 200, 20)
        k = c3.number_input("성공 횟수", 0, 200, 0)
        if st.form_submit_button("실제 시험 결과 기록", type="primary"):
            if not name.strip() or k > n:
                st.error("이름을 넣고, 성공은 시험 횟수 이하로")
            else:
                d["dsets"].append({"n": name.strip(), "t": w.now(), "trials": int(n), "ok": int(k)})
    runs = [r for p in d["poses"] for r in p["runs"]]
    rows = [
        {
            "방식": "IK (티칭 자세 재생)",
            "성공률": lg.pct_ci(sum(r["res"] == "SUCCESS" for r in runs), len(runs)),
            "근거": "1-1 실제 재생 기록",
        }
    ]
    rows += [
        {
            "방식": f"ACT · {x['n']}",
            "성공률": lg.pct_ci(x["ok"], x["trials"]),
            "근거": f"{x['t']} 실제 시험",
        }
        for x in d["dsets"]
    ]
    w.table(rows)
    w.save_bar("ds", "모방학습 데이터", "IK vs ACT 실제 성공률", d["dsets"])


PAGES = {"teach": teach, "demo": demo, "jhist": jhist, "ds": ds}
