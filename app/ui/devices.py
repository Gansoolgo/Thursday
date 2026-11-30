# ruff: noqa: E501  — 안내 문장(한글)이 길어서 이 파일만 줄 길이 검사를 풉니다 (spikes/ 와 같은 이유)
"""Thursday 한방 — 연결된 실제 장치 모음 (Issue #69).

로봇팔 4개 자리(팔로워 A·B, 리더 A·B)와 카메라 4개 자리(왼쪽 암 · 오른쪽 암 · 측면 · 위)를
Streamlit 이 다시 그려도 끊기지 않게 한 곳에 모아 둔다 (st.cache_resource = 프로그램 전체에서 하나).
장치가 없으면 값 대신 None → 화면은 "연결 안 됨" 을 보여 준다 (가짜 값 없음).
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import streamlit as st
import yaml

from app.hw import camera as cm
from app.hw import robot as rb

ARM_SLOTS = {
    # (기본 이름, 종류, 보정 id 기본값) — id 는 신재석 11-27 보정 기록과 같게 (config/devices.yaml 이 먼저)
    "follower_a": ("팔로워 A", "follower", "follower_1"),
    "leader_a": ("리더 A", "leader", "leader_1"),
    "follower_b": ("팔로워 B", "follower", "follower_2"),
    "leader_b": ("리더 B", "leader", "leader_2"),
}
CAM_SLOTS = {"left": "1 왼쪽 암", "right": "2 오른쪽 암", "side": "3 측면", "top": "4 위"}

# ---------------- 자리 이름 바꾸기 (Issue #78) ----------------
# 위 이름은 기본값. 사용자가 0-7 에서 바꾼 이름은 이 PC 의 logs/ 에만 저장 (레포에 안 올라감).
# 자리 키(left · follower_a …)는 그대로라 기록 파일 형식은 바뀌지 않는다.
NAMES_PATH = Path("logs/hanbang/names.yaml")


def _defaults() -> dict:
    return {"cameras": dict(CAM_SLOTS), "arms": {k: v[0] for k, v in ARM_SLOTS.items()}}


def load_names(path: str | Path = NAMES_PATH) -> dict:
    """저장된 이름 {"cameras": {자리: 이름}, "arms": {자리: 이름}}. 파일이 없거나 깨지면 빈 값."""
    out: dict = {"cameras": {}, "arms": {}}
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return out
    if not isinstance(data, dict):
        return out
    for group, slots in _defaults().items():
        got = data.get(group)
        if isinstance(got, dict):
            out[group] = {
                k: str(v).strip() for k, v in got.items() if k in slots and str(v).strip()
            }
    return out


def save_names(cams: dict, arms: dict, path: str | Path = NAMES_PATH) -> Path:
    """이름 저장. 빈 이름 · 모르는 자리 · 기본값과 같은 이름은 저장하지 않는다 (= 기본값 사용)."""
    data: dict = {}
    for (group, base), given in zip(_defaults().items(), (cams, arms), strict=True):
        data[group] = {
            k: str(v).strip()
            for k, v in given.items()
            if k in base and str(v).strip() and str(v).strip() != base[k]
        }
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def cam_names(path: str | Path = NAMES_PATH) -> dict[str, str]:
    """카메라 자리 → 보이는 이름 (자리 순서 그대로)."""
    saved = load_names(path)["cameras"]
    return {k: saved.get(k) or v for k, v in CAM_SLOTS.items()}


def arm_names(path: str | Path = NAMES_PATH) -> dict[str, str]:
    """로봇팔 자리 → 보이는 이름 (자리 순서 그대로)."""
    saved = load_names(path)["arms"]
    return {k: saved.get(k) or v[0] for k, v in ARM_SLOTS.items()}


def cam_name(slot: str, path: str | Path = NAMES_PATH) -> str:
    """카메라 자리의 보이는 이름 (바꾼 이름이 없으면 기본값)."""
    return load_names(path)["cameras"].get(slot) or CAM_SLOTS.get(slot, slot)


def arm_name(slot: str, path: str | Path = NAMES_PATH) -> str:
    """로봇팔 자리의 보이는 이름 (바꾼 이름이 없으면 기본값)."""
    return load_names(path)["arms"].get(slot) or ARM_SLOTS.get(slot, (slot,))[0]


@dataclass
class Registry:
    arms: dict[str, rb.SO101Arm] = field(default_factory=dict)
    cams: dict[str, object] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)
    frames: dict[str, tuple] = field(default_factory=dict)  # 마지막 화면 (rgb, depth, 시각)
    teleop: dict[str, bool] = field(default_factory=dict)
    motion: dict | None = None  # 지금 움직이는 중인 동작 (별도 스레드)


@st.cache_resource
def calibration_boot() -> dict:
    """한방이 켜질 때 한 번: 팀 보정값 중 PC 에 없는 파일만 LeRobot 보정 폴더로 복사 (#90).

    있는 파일은 건드리지 않는다 (다르면 0-7 에서 사람이 버튼으로). 파일 복사만, 모터는 안 건드림.
    """
    from app.hw import calibration as cal

    try:
        return {"added": cal.apply_missing(), "error": None}
    except OSError as e:  # 폴더 권한 등 — 한방은 그대로 켜지고 0-7 에서 안내
        return {"added": [], "error": str(e)}


@st.cache_resource
def registry() -> Registry:
    return Registry()


# ---------------- 팔 ----------------
def connect_arm(slot: str, port: str, arm_id: str) -> rb.SO101Arm:
    reg = registry()
    with reg.lock:
        old = reg.arms.pop(slot, None)
        if old is not None:
            old.close()
        arm = rb.SO101Arm(port, ARM_SLOTS[slot][1], arm_id)
        arm.connect()
        reg.arms[slot] = arm
    return arm


def disconnect_arm(slot: str) -> None:
    reg = registry()
    with reg.lock:
        arm = reg.arms.pop(slot, None)
        reg.teleop.pop(slot, None)
        if arm is not None:
            arm.close()


def arm(slot: str) -> rb.SO101Arm | None:
    a = registry().arms.get(slot)
    return a if a is not None and a.ok else None


def joints(slot: str) -> list[float] | None:
    a = arm(slot)
    return None if a is None else a.read_joints()


def motors(slot: str) -> list[rb.MotorStatus] | None:
    a = arm(slot)
    return None if a is None else a.read_motors()


def any_arm() -> bool:
    return any(a.ok for a in registry().arms.values())


def stop_all() -> None:
    """■ 정지: 연결된 모든 팔로워를 그 자리에 세운다."""
    reg = registry()
    for a in reg.arms.values():
        a.stop()
    reg.teleop.clear()


def release_all() -> None:
    for a in registry().arms.values():
        a.release_stop()


def teleop_step(pair: str) -> str:
    """원격조작 한 번: 리더 관절값 → 팔로워 (pair = "a" | "b"). 사람이 켰을 때만 화면이 반복해서 부름."""
    lead, fol = arm(f"leader_{pair}"), arm(f"follower_{pair}")
    if lead is None or fol is None:
        return "리더 · 팔로워가 둘 다 연결돼야 합니다"
    if fol.stopped:
        return "정지 상태"
    j = lead.read_joints()
    if j is None:
        return "리더 읽기 실패"
    try:
        with fol.lock:
            fol.dev.send_action(
                {f"{n}.pos": v for n, v in zip(rb.JOINTS, rb.clamp(j), strict=True)}
            )
    except Exception as e:  # 연결 끊김 등
        return f"팔로워 명령 실패: {e}"
    return "원격조작 중"


def busy() -> bool:
    m = registry().motion
    return bool(m and not m["done"])


def start_motion(
    slot: str,
    targets: list[list[float]],
    speed: float,
    label: str,
    on_done=None,
    pause_s: float = 0.0,
) -> str:
    """팔로워를 별도 스레드에서 움직인다 (화면은 계속 실제 관절값으로 3D 를 갱신).

    결과는 on_done(res, ms, step) 로 알려 준다. ■ 정지(stop_all)를 누르면 다음 걸음에서 멈춘다 (ESTOP).
    """
    reg, a = registry(), arm(slot)
    if a is None:
        return "UNAVAILABLE"
    if busy():
        return "BUSY"
    if a.stopped:
        return "ESTOP"
    m = {
        "slot": slot,
        "label": label,
        "t0": time.time(),
        "done": False,
        "res": None,
        "step": 0,
        "n": len(targets),
    }
    reg.motion = m

    def run() -> None:
        res = "SUCCESS"
        for i, t in enumerate(targets):
            m["step"] = i + 1
            res = a.move_joints(t, speed)
            if res != "SUCCESS":
                break
            if pause_s:
                time.sleep(pause_s)
        m["res"], m["ms"], m["done"] = res, int((time.time() - m["t0"]) * 1000), True
        if on_done is not None:
            on_done(res, m["ms"], m["step"])

    threading.Thread(target=run, daemon=True, name=f"motion-{slot}").start()
    return "STARTED"


# ---------------- 카메라 ----------------
def connect_cam(slot: str, source: str) -> object | None:
    """source = "none" | "usb:<번호>" | "hp60c:<번호>" ("hp60c" 만 쓰면 0번)."""
    reg = registry()
    with reg.lock:
        old = reg.cams.pop(slot, None)
        if old is not None:
            old.close()
        reg.frames.pop(slot, None)
        if source == "none":
            return None
        kind, _, num = source.partition(":")
        cam = cm.HP60CCamera(int(num or 0)) if kind == "hp60c" else cm.USBCamera(int(num))
        cam.open()
        reg.cams[slot] = cam
    return cam


def cam(slot: str):
    c = registry().cams.get(slot)
    return c if c is not None and c.status == "연결됨" else None


def frame(slot: str):
    """(rgb, depth_mm) 실제 화면. 연결 안 됐으면 (None, None)."""
    c = cam(slot)
    if c is None:
        return None, None
    with registry().lock:
        rgb, depth = c.read()
    if rgb is not None or depth is not None:
        registry().frames[slot] = (rgb, depth, time.time())
    return rgb, depth


def status_rows() -> list[dict]:
    reg = registry()
    rows = []
    for k, (_, role, _) in ARM_SLOTS.items():
        a = reg.arms.get(k)
        rows.append(
            {
                "장치": arm_name(k),
                "종류": f"SO-101 {role}",
                "포트": a.port if a else "-",
                "상태": a.status if a else "연결 안 됨",
                "메모": a.error if a else "",
            }
        )
    for k in CAM_SLOTS:
        c = reg.cams.get(k)
        src = (
            "-" if c is None else (f"HP60C {c.index}번" if c.kind == "hp60c" else f"USB {c.index}")
        )
        rows.append(
            {
                "장치": f"카메라 {cam_name(k)}",
                "종류": src,
                "포트": "-",
                "상태": c.status if c else "연결 안 됨",
                "메모": c.error if c else "",
            }
        )
    return rows
