# ruff: noqa: E501  — 안내 문장(한글)이 길어서 이 파일만 줄 길이 검사를 풉니다 (spikes/ 와 같은 이유)
"""Thursday 한방 — 연결된 실제 장치 모음 (Issue #69).

로봇팔 4개 자리(팔로워 1·2, 리더 1·2)와 카메라 4개 자리(왼쪽 암 · 오른쪽 암 · 측면 · 위)를
Streamlit 이 다시 그려도 끊기지 않게 한 곳에 모아 둔다 (st.cache_resource = 프로그램 전체에서 하나).
장치가 없으면 값 대신 None → 화면은 "연결 안 됨" 을 보여 준다 (가짜 값 없음).
"""

from __future__ import annotations

import contextlib
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import streamlit as st
import yaml

from app.hw import camera as cm
from app.hw import robot as rb
from app.hw import usb_location as ul
from app.ui import settings

ARM_SLOTS = {
    # (기본 이름, 종류, 보정 id 기본값) — id 는 신재석 11-27 보정 기록과 같게 (config/devices.yaml 이 먼저)
    "follower_a": ("팔로워 1", "follower", "follower_1"),
    "leader_a": ("리더 1", "leader", "leader_1"),
    "follower_b": ("팔로워 2", "follower", "follower_2"),
    "leader_b": ("리더 2", "leader", "leader_2"),
}
CAM_SLOTS = {"left": "1 왼쪽 암", "right": "2 오른쪽 암", "side": "3 측면", "top": "4 위"}

# ---------------- 자리 이름 바꾸기 (Issue #78) ----------------
# 위 이름은 기본값. 사용자가 0-7 에서 바꾼 이름은 이 PC 의 logs/ 에만 저장 (레포에 안 올라감).
# 자리 키(left · follower_a …)는 그대로라 기록 파일 형식은 바뀌지 않는다.
# 저장소 루트 기준 — 한방을 다른 폴더에서 켜도 같은 파일 (실행 위치 기준이면 폴더마다 따로 생김)
NAMES_PATH = Path(__file__).resolve().parents[2] / "logs" / "hanbang" / "names.yaml"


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


# ---------------- 손목 카메라를 USB 구멍 위치로 (Issue #106) ----------------
# config/devices.yaml cameras 의 "usb@<허브 안 위치>" (예: usb@4.4) → 지금의 OpenCV 번호로 미리 고름.
# 0-7 "짝 맞추기" 로 바꾼 위치는 이 PC 의 logs/ 에만 저장 (레포에 안 올라감), config 보다 먼저.
CAM_PAIRS_PATH = Path(__file__).resolve().parents[2] / "logs" / "hanbang" / "cam_pairs.yaml"


def load_cam_pairs(path: str | Path = CAM_PAIRS_PATH) -> dict[str, str]:
    """이 PC 에 저장한 {카메라 자리: 허브 안 위치}. 파일이 없거나 깨지면 빈 값."""
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: str(v).strip() for k, v in data.items() if k in CAM_SLOTS and str(v).strip()}


def save_cam_pair(slot: str, location: str, path: str | Path = CAM_PAIRS_PATH) -> Path:
    """카메라 자리 ↔ 허브 안 위치 저장. 위치가 빈 값이면 지움 (= config 기본값 사용)."""
    pairs = load_cam_pairs(path)
    if slot in CAM_SLOTS:
        if str(location).strip():
            pairs[slot] = str(location).strip()
        else:
            pairs.pop(slot, None)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(pairs, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def cam_default(slot: str, path: str | Path = CAM_PAIRS_PATH) -> str:
    """카메라 자리의 기본 연결: 이 PC 짝 맞추기 → config/devices.yaml → "none"."""
    loc = load_cam_pairs(path).get(slot)
    return f"usb@{loc}" if loc else settings.camera_default(slot)


def pick_cam(default: str, cams: list[ul.CameraLoc], usb_found: list[int]) -> str | None:
    """0-7 카메라 칸의 기본값. "usb@4.4" 는 그 위치의 카메라가 하나 있고 열릴 때만 "usb:<번호>"."""
    default = str(default or "").strip()
    if default.startswith("usb@"):
        i = ul.find_index(cams, default[4:])
        return f"usb:{i}" if i is not None and i in usb_found else None
    return default if default and default != "none" else None


# ---------------- 장치 일꾼 (Issue #96) ----------------
# 화면(Streamlit)이 장치를 직접 읽으면 USB 카메라가 다음 프레임을 기다리는 동안 3D · 모터 갱신까지 밀린다.
# 장치마다 일꾼 스레드가 계속 읽어 "마지막 값" 만 들고 있고, 화면은 그 값만 가져간다 (기다림 없음).
# 브라우저 탭이 여러 개여도 장치는 일꾼 한 번만 읽는다.


class CamWorker(threading.Thread):
    """카메라 한 대를 계속 읽어 마지막 (rgb, depth) 를 들고 있는 일꾼."""

    def __init__(self, cam, idle_s: float = 0.01):
        super().__init__(daemon=True)
        self.cam, self.idle_s = cam, idle_s
        self._latest: tuple = (None, None)
        self.t = 0.0
        self._lock = threading.Lock()
        self._run = True

    def run(self) -> None:
        while self._run:
            try:
                rgb, depth = self.cam.read()
            except Exception:  # 카메라가 뽑혀도 일꾼은 죽지 않음
                rgb, depth = None, None
            if rgb is None and depth is None:
                time.sleep(0.05)
                continue
            with self._lock:
                self._latest, self.t = (rgb, depth), time.time()
            time.sleep(
                self.idle_s
            )  # HP60C 는 read 가 바로 돌아와서 쉬어 줌 (USB 는 read 가 기다림)

    def latest(self) -> tuple:
        with self._lock:
            return self._latest

    def stop(self) -> None:
        self._run = False


class ArmWorker(threading.Thread):
    """팔 한 대의 관절값을 hz 번/초 읽어 두는 일꾼."""

    def __init__(self, arm, hz: float = 30.0):
        super().__init__(daemon=True)
        self.arm, self.period = arm, 1.0 / hz
        self._j: list[float] | None = None
        self.t = 0.0
        self._run = True

    def run(self) -> None:
        nxt = time.perf_counter()
        t_tq = 0.0
        while self._run:
            j = self.arm.read_joints() if self.arm.ok else None
            if j is not None:
                self._j, self.t = j, time.time()
            # 1초마다 모터의 실제 토크 상태 (원격조작 · 정지 · 다른 프로그램이 바꿔도 화면이 맞게, 12/02)
            if self.arm.ok and hasattr(self.arm, "read_torque") and time.time() - t_tq >= 1.0:
                self.arm.read_torque()
                t_tq = time.time()
            nxt += self.period
            time.sleep(max(0.0, nxt - time.perf_counter()))
            nxt = max(nxt, time.perf_counter() - self.period)  # 밀리면 따라잡으려 몰아치지 않음

    def joints(self) -> list[float] | None:
        # 1초 넘게 못 읽었으면 '모름' (끊긴 팔 값을 계속 보여 주지 않음)
        return self._j if self._j is not None and time.time() - self.t < 1.0 else None

    def stop(self) -> None:
        self._run = False


class TeleopWorker(threading.Thread):
    """원격조작: 리더 관절값 → 팔로워를 hz 번/초 (화면 갱신과 따로). is_on() 이 False 거나 팔로워가 정지면 안 보냄.

    leader_joints 는 매 박자 리더를 **직접** 읽는 함수여야 한다 (#110 — 다른 일꾼이 읽어 둔 값을 쓰면
    박자가 어긋나 같은 목표를 두 번 보내고 다음엔 두 칸 건너뛰어 팔로워가 멈칫-툭 움직였음).
    hz 60 = LeRobot lerobot-teleoperate 기본값. 모터 가속도가 최대라 목표를 촘촘히 보내야 부드럽다.
    """

    def __init__(self, leader_joints, follower, is_on, hz: float = 60.0, gate=None):
        super().__init__(daemon=True)
        self.leader_joints, self.follower, self.is_on = leader_joints, follower, is_on
        # gate: 켜짐 다시 확인과 보내기를 묶는 잠금 (reg.lock). 끈 뒤에 명령이 하나 더 가지 않게 (#180)
        self.gate = gate if gate is not None else contextlib.nullcontext()
        self.period = 1.0 / hz
        self.msg = "대기"
        self._run = True

    def run(self) -> None:
        nxt = time.perf_counter()
        was_on, n, t_win, last_send, max_gap = False, 0, time.perf_counter(), None, 0.0
        while self._run:
            on = self.is_on()
            if on and not was_on and hasattr(self.follower, "teleop_reset"):
                self.follower.teleop_reset()  # 켤 때마다 팔로워 지금 위치에서 출발 (#110)
                last_send, max_gap = None, 0.0
            was_on = on
            if not on:
                self.msg = "꺼짐"
            elif self.follower.stopped:
                self.msg = "정지 상태"
            else:
                j = self.leader_joints()
                with self.gate:  # 그 사이 꺼졌으면 보내지 않음 (Skill 이 팔을 잡았을 수 있음)
                    on = self.is_on()
                    sent = on and j is not None and self.follower.send_joints(j)
                if j is None:
                    self.msg = "리더 읽기 실패"
                elif not on:
                    self.msg = "꺼짐"
                elif sent:
                    now = time.perf_counter()
                    if last_send is not None:
                        max_gap = max(max_gap, now - last_send)
                    last_send, n = now, n + 1
                else:
                    self.msg = "팔로워 명령 실패"
            now = time.perf_counter()
            if now - t_win >= 1.0:  # 1초마다 실제로 몇 번 보냈는지 화면에 (끊기면 숫자로 보임)
                if on and not self.follower.stopped and n:
                    self.msg = f"원격조작 중 · 초당 {n / (now - t_win):.0f}번 · 가장 긴 빈틈 {max_gap * 1000:.0f} ms"
                n, t_win, max_gap = 0, now, 0.0
            nxt += self.period
            time.sleep(max(0.0, nxt - time.perf_counter()))
            nxt = max(nxt, time.perf_counter() - self.period)

    def stop(self) -> None:
        self._run = False


@dataclass
class Registry:
    arms: dict[str, rb.SO101Arm] = field(default_factory=dict)
    cams: dict[str, object] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)
    frames: dict[str, tuple] = field(default_factory=dict)  # 마지막 화면 (rgb, depth, 시각)
    teleop: dict[str, bool] = field(default_factory=dict)
    motion: dict | None = None  # 지금 움직이는 중인 동작 (별도 스레드)
    cam_workers: dict[str, CamWorker] = field(default_factory=dict)
    arm_workers: dict[str, ArmWorker] = field(default_factory=dict)
    teleop_workers: dict[str, TeleopWorker] = field(default_factory=dict)
    teleop_epoch: int = (
        0  # 시스템이 원격조작을 끈 횟수 (■ 정지 · 팔로워 토크 풀기) — 화면 토글 맞추기용 (#119)
    )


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
        _stop_arm_worker(reg, slot)
        arm = rb.SO101Arm(port, ARM_SLOTS[slot][1], arm_id)
        arm.connect()
        reg.arms[slot] = arm
        if arm.ok:  # 관절값은 일꾼이 30번/초 읽어 둠 (#96)
            w = ArmWorker(arm)
            w.start()
            reg.arm_workers[slot] = w
    return arm


def _stop_arm_worker(reg: Registry, slot: str) -> None:
    w = reg.arm_workers.pop(slot, None)
    if w is not None:
        w.stop()


def disconnect_arm(slot: str) -> None:
    reg = registry()
    with reg.lock:
        _stop_arm_worker(reg, slot)
        pair = slot.rsplit("_", 1)[-1]
        reg.teleop.pop(pair, None)
        arm = reg.arms.pop(slot, None)
        if arm is not None:
            arm.close()


def arm(slot: str) -> rb.SO101Arm | None:
    a = registry().arms.get(slot)
    return a if a is not None and a.ok else None


def skill_arms(arms: dict | None = None, teleop: dict | None = None) -> dict[str, rb.SO101Arm]:
    """Skill 에 넘길 팔로워 {보정 id: 팔} (#180). 연결이 정상이고 원격조작이 꺼진 팔로워만.

    원격조작 중인 팔은 리더가 같이 움직이므로 Skill 에 주지 않는다.
    """
    reg = registry() if arms is None or teleop is None else None
    arms = reg.arms if arms is None else arms
    teleop = reg.teleop if teleop is None else teleop
    out = {}
    for slot, a in arms.items():
        kind = ARM_SLOTS.get(slot, ("", ""))[1]
        if kind != "follower" or a is None or not a.ok:
            continue
        if teleop.get(slot.rsplit("_", 1)[-1]):
            continue
        out[a.arm_id] = a
    return out


def joints(slot: str) -> list[float] | None:
    """마지막으로 읽은 관절값 (일꾼이 들고 있음 — 화면은 기다리지 않음)."""
    if arm(slot) is None:
        return None
    w = registry().arm_workers.get(slot)
    return w.joints() if w is not None else arm(slot).read_joints()


def motors(slot: str) -> list[rb.MotorStatus] | None:
    a = arm(slot)
    return None if a is None else a.read_motors()


def any_arm() -> bool:
    return any(a.ok for a in registry().arms.values())


def stop_all() -> None:
    """■ 정지: 팔로워는 그 자리에 세우고(토크 유지 — 떨어지지 않게), 리더는 토크를 풀어 사람이 자유롭게 (#116)."""
    reg = registry()
    reg.teleop.clear()  # 원격조작 먼저 끔
    reg.teleop_epoch += 1
    if reg.motion is not None:
        reg.motion["cancel"] = True  # 도는 Skill 은 다음 단계로 넘어가지 않음 (start_job)
    # 목록을 복사해서 돈다: 감시 스레드가 부를 때 다른 탭이 팔을 연결 · 해제해도 멈추지 않게 (#180)
    for a in list(reg.arms.values()):
        try:
            if a.role == "follower":
                a.stop()
            else:
                a.torque(False)
        except Exception:  # 팔 하나가 실패해도 나머지는 세운다
            continue


def set_torque(slot: str, on: bool) -> bool:
    """팔 하나 토크 주기 · 풀기 (#116). 팔로워 토크를 풀면 그 쌍의 원격조작도 끈다."""
    a = arm(slot)
    if a is None:
        return False
    if a.role == "follower" and not on:
        registry().teleop[slot.rsplit("_", 1)[-1]] = False
        registry().teleop_epoch += 1
    return a.torque(on)


def release_all() -> bool:
    """정지 풀기. 동작(재생 · Skill)이 아직 끝나지 않았으면 풀지 않는다 (#180).

    정지된 단계가 계획을 마치고 다시 움직이지 않게, 동작 스레드가 끝난 뒤에만 푼다.
    """
    reg = registry()
    with reg.lock:  # 확인과 풀기를 start_job 의 자리 잡기와 같은 잠금 안에서
        if busy():
            return False
        for a in list(reg.arms.values()):
            a.release_stop()
    return True


def release_if_idle(a) -> bool:
    """팔 하나 정지 풀기. 동작(재생 · Skill)이 돌면 풀지 않는다 (#180, 손 정지 시험).

    확인과 풀기 사이에 다른 탭이 동작을 시작하지 못하게 start_job 과 같은 잠금 안에서 한다.
    """
    with registry().lock:
        if busy():
            return False
        a.release_stop()
    return True


def teleop_set(pair: str, on: bool) -> str:
    """원격조작 켜기 · 끄기 (pair = "a" | "b"). 켜면 일꾼이 화면과 따로 60번/초 리더 → 팔로워 (#96 · #110)."""
    reg = registry()
    lead, fol = arm(f"leader_{pair}"), arm(f"follower_{pair}")
    # 확인과 켜기를 start_job 과 같은 잠금 안에서 — 두 탭이 동시에 팔을 잡지 않게 (#180)
    with reg.lock:
        if on and reg.motion and not reg.motion["done"]:  # 재생 · Skill 이 팔로워를 쓰는 중
            reg.teleop[pair] = False
            return "동작이 도는 중이라 원격조작을 켤 수 없습니다"
        if on and (lead is None or fol is None):
            reg.teleop[pair] = False
            return "리더 · 팔로워가 둘 다 연결돼야 합니다"
        reg.teleop[pair] = on
    w = reg.teleop_workers.get(pair)
    if on and (w is None or not w.is_alive() or w.follower is not fol):
        if w is not None:
            w.stop()

        def leader_joints(slot=f"leader_{pair}"):
            a = arm(slot)  # 매 박자 리더를 직접 읽음 (캐시 아님, #110)
            return None if a is None else a.read_joints()

        w = TeleopWorker(
            leader_joints, fol, lambda: bool(registry().teleop.get(pair)), gate=reg.lock
        )
        w.start()
        reg.teleop_workers[pair] = w
    return teleop_msg(pair)


def teleop_msg(pair: str) -> str:
    w = registry().teleop_workers.get(pair)
    return "꺼짐" if w is None or not registry().teleop.get(pair) else w.msg


def teleop_step(pair: str) -> str:
    """(옛 방식, 테스트 · 호환용) 원격조작 한 번. 화면은 이제 teleop_set 을 쓴다."""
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


JOB_HEARTBEAT_S = (
    3.0  # 화면(_job_watch, 0.5초마다)이 이만큼 소식이 없으면 팔을 세운다 (탭 닫힘 · 연결 끊김)
)


def job_beat(m: dict) -> None:
    """화면이 살아 있다는 표시 (자율 모드 화면의 _job_watch 가 부름)."""
    m["beat"] = time.time()


def start_job(
    label: str,
    work,
    registry_=None,
    pick=None,
    heartbeat_s: float | None = JOB_HEARTBEAT_S,
    on_lost=None,
) -> tuple[str, dict | None]:
    """Skill 실행을 별도 스레드에서 (#180). 화면은 그동안 ■ 정지 · 손 감지 정지를 계속 처리한다.

    - pick(): 쓸 팔을 고르는 함수. 자리를 잡는 것과 같은 잠금 안에서 불러, 그 사이에 원격조작이
      켜지지 않게 한다 (teleop_set 도 같은 잠금). 결과는 work(cancelled, picked) 의 picked.
    - work 의 결과는 돌려받은 dict 의 "out" 에, 예외는 "error" 에 담기고 "done" 이 True 가 된다.
      cancelled() 는 ■ 정지(stop_all) 뒤 True. 도는 동안 busy() 가 True 라 다른 동작은 시작하지 않는다.
    - heartbeat_s: 화면이 job_beat 를 이만큼 안 부르면 (탭 닫힘 · 연결 끊김 → 손 감지도 멈춤)
      on_lost() (기본 stop_all) 로 팔을 세우고 "lost" 를 True 로. None 이면 감시 안 함.
    """
    reg = registry_ or registry()
    with reg.lock:
        if reg.motion and not reg.motion["done"]:
            return "BUSY", None
        picked = pick() if pick is not None else None
        now = time.time()
        m = {
            "slot": "skill",
            "label": label,
            "t0": now,
            "beat": now,
            "done": False,
            "res": None,
            "step": 0,
            "n": 0,
            "cancel": False,
            "lost": False,
            "out": None,
            "error": None,
        }
        reg.motion = m

    def run() -> None:
        try:
            m["out"] = work(lambda: bool(m["cancel"]), picked)
        except Exception as e:  # 스레드 밖으로 못 나가므로 담아 둔다
            m["error"] = f"{type(e).__name__}: {e}"
        finally:
            # 재생 화면(4-x)이 같은 기록의 res 를 보여 준다 → 마지막 단계 상태로 채움
            out = m["out"]
            last = out[-1] if isinstance(out, list) and out else None
            m["res"] = "FAILED" if m["error"] else getattr(last, "status", "SUCCESS")
            m["ms"] = int((time.time() - m["t0"]) * 1000)
            m["done"] = True

    def watch() -> None:
        while not m["done"]:
            if time.time() - m["beat"] > heartbeat_s:
                m["cancel"] = m["lost"] = True
                (on_lost or stop_all)()
                return
            time.sleep(0.2)

    threading.Thread(target=run, daemon=True, name="skill-job").start()
    if heartbeat_s is not None:
        threading.Thread(target=watch, daemon=True, name="skill-job-watch").start()
    return "STARTED", m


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
    with reg.lock:  # 확인과 자리 잡기를 한 번에 (start_job 과 같은 자리, #180)
        if reg.motion and not reg.motion["done"]:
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
        w = reg.cam_workers.pop(slot, None)
        if w is not None:
            w.stop()
            w.join(timeout=1.0)  # 읽는 중에 닫지 않게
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
        if cam.status == "연결됨":  # 화면은 일꾼이 계속 읽어 둠 (#96)
            w = CamWorker(cam)
            w.start()
            reg.cam_workers[slot] = w
    return cam


def cam(slot: str):
    c = registry().cams.get(slot)
    return c if c is not None and c.status == "연결됨" else None


def frame(slot: str):
    """(rgb, depth_mm) 마지막 화면 (일꾼이 들고 있음 — 화면은 기다리지 않음). 연결 안 됐으면 (None, None)."""
    if cam(slot) is None:
        return None, None
    w = registry().cam_workers.get(slot)
    rgb, depth = w.latest() if w is not None else cam(slot).read()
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
