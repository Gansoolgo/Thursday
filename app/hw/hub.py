"""한방 v2 장치 모음 — 팔 4 · 카메라 5 · 일꾼 스레드 · 원격조작 · ■ 정지 (WBS 1.3 · 1.4).

v1 `app/ui/devices.py` 의 장치 로직을 Streamlit 없이 옮긴 것이다 (v1 파일은 고치지 않는다).
v1 과 달라진 것:
- 화면 캐시(st.cache_resource) 대신 Hub 객체 하나를 프로그램이 들고 있다.
- 모두 연결 · 모두 끊기 (장치마다 결과, 하나가 실패해도 나머지 계속).
- 팔로워 · 리더 토크 끄기는 confirmed=True 일 때만.
  확인 없이 토크를 끄는 길은 stop_all() 하나뿐이다.
- stop_all() 은 정지 명령이 실패한 팔을 돌려준다
  (화면이 "멀티탭을 꺼 주세요" 를 띄움, estop.py 약속).
- 팔 일꾼이 2초마다 모터 온도를 읽어 둔다 (그래프).
- 노트북 손짓 카메라 자리 "gesture".

장치 이름 · 포트 · 카메라 번호는 config/devices.yaml 과
이 PC 의 logs/hanbang/ (v1 이 저장한 이름 · 짝 맞추기)에서 읽는다.
"""

from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from app.hw import robot as rb

ARM_SLOTS = {
    # (기본 이름, 종류, 보정 id 기본값) — v1 devices.ARM_SLOTS 와 같다
    "follower_a": ("팔로워 1", "follower", "follower_1"),
    "leader_a": ("리더 1", "leader", "leader_1"),
    "follower_b": ("팔로워 2", "follower", "follower_2"),
    "leader_b": ("리더 2", "leader", "leader_2"),
}
CAM_SLOTS = {
    "left": "1 왼쪽 손목",
    "right": "2 오른쪽 손목",
    "side": "3 측면",
    "top": "4 위",
    "gesture": "5 노트북 손짓",
}
PAIRS = {"a": ("leader_a", "follower_a"), "b": ("leader_b", "follower_b")}
# v1 HP60C 번호 규칙 (#37: 0 = 위, 1 = 측면). config 가 none 이면 이 값으로 연결해 본다.
HP60C_RULE = {"top": "hp60c:0", "side": "hp60c:1"}

LOGS = Path(__file__).resolve().parents[2] / "logs" / "hanbang"
NAMES_PATH = LOGS / "names.yaml"  # v1 0-7 에서 바꾼 이름 (이 PC 에만)
CAM_PAIRS_PATH = LOGS / "cam_pairs.yaml"  # v1 0-7 짝 맞추기 (이 PC 에만)

JOB_HEARTBEAT_S = 3.0
TEMP_PERIOD_S = 2.0


@dataclass
class Done:
    """조작 결과. ok 가 False 면 msg 가 사람에게 보일 이유."""

    ok: bool
    msg: str = ""


# ---------------- 이름 · 짝 맞추기 (v1 이 저장한 파일, 읽기만) ----------------
def _read_yaml(path: Path) -> dict:
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def arm_name(slot: str, path: Path = NAMES_PATH) -> str:
    got = _read_yaml(path).get("arms")
    name = got.get(slot) if isinstance(got, dict) else None
    return str(name).strip() if name and str(name).strip() else ARM_SLOTS[slot][0]


def cam_name(slot: str, path: Path = NAMES_PATH) -> str:
    got = _read_yaml(path).get("cameras")
    name = got.get(slot) if isinstance(got, dict) else None
    return str(name).strip() if name and str(name).strip() else CAM_SLOTS[slot]


def cam_default(slot: str, pairs_path: Path = CAM_PAIRS_PATH, devices: dict | None = None) -> str:
    """카메라 자리의 기본 연결: 이 PC 짝 맞추기 → config/devices.yaml → HP60C 번호 규칙 → none."""
    loc = _read_yaml(pairs_path).get(slot)
    if loc and str(loc).strip():
        return f"usb@{str(loc).strip()}"
    if devices is None:
        from app.ui import settings  # Streamlit 없는 설정 읽기 (v1 과 같은 파일)

        devices = settings.devices_config()
    src = str((devices.get("cameras") or {}).get(slot) or "none").strip()
    if src == "none":
        return HP60C_RULE.get(slot, "none")
    return src


def resolve_cam(default: str, locs: list, usb_found: list[int]) -> str | None:
    """usb@<위치> → 그 위치의 카메라가 하나 있고 열릴 때만 usb:<번호>.

    그 밖은 그대로 돌려준다 (none 은 None).
    """
    from app.hw import usb_location as ul

    default = str(default or "").strip()
    if default.startswith("usb@"):
        i = ul.find_index(locs, default[4:])
        return f"usb:{i}" if i is not None and i in usb_found else None
    return default if default and default != "none" else None


def make_camera(source: str):
    """source = "usb:<번호>" | "hp60c:<번호>" → 실제 카메라 객체 (열지 않음)."""
    from app.hw import camera as cm

    kind, _, num = source.partition(":")
    if kind == "hp60c":
        return cm.HP60CCamera(int(num or 0))
    if kind == "usb" and num.isdigit():
        return cm.USBCamera(int(num))
    raise ValueError(f"모르는 카메라 연결: {source!r}")


# ---------------- 일꾼 (v1 #96 · #110 그대로) ----------------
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
            time.sleep(self.idle_s)

    def latest(self) -> tuple:
        with self._lock:
            return self._latest

    def stop(self) -> None:
        self._run = False


class ArmWorker(threading.Thread):
    """팔 한 대의 관절값을 hz 번/초, 토크를 1초마다, 모터 온도를 temp_s 마다 읽어 두는 일꾼."""

    def __init__(self, arm, hz: float = 30.0, temp_s: float = TEMP_PERIOD_S, on_temps=None):
        super().__init__(daemon=True)
        self.arm, self.period, self.temp_s, self.on_temps = arm, 1.0 / hz, temp_s, on_temps
        self._j: list[float] | None = None
        self.t = 0.0
        self.temps: list[float | None] | None = None
        self._run = True

    def run(self) -> None:
        nxt = time.perf_counter()
        t_tq = t_temp = 0.0
        while self._run:
            j = self.arm.read_joints() if self.arm.ok else None
            if j is not None:
                self._j, self.t = j, time.time()
            now = time.time()
            # 1초마다 모터의 실제 토크 상태 (원격조작 · 정지 · 다른 프로그램이 바꿔도 화면이 맞게)
            if self.arm.ok and now - t_tq >= 1.0:
                with contextlib.suppress(Exception):
                    self.arm.read_torque()
                t_tq = now
            if self.arm.ok and now - t_temp >= self.temp_s:
                t_temp = now
                self._read_temps()
            nxt += self.period
            time.sleep(max(0.0, nxt - time.perf_counter()))
            nxt = max(nxt, time.perf_counter() - self.period)  # 밀리면 몰아치지 않음

    def _read_temps(self) -> None:
        try:
            ms = self.arm.read_motors()
        except Exception:
            ms = None
        if not ms:
            return
        self.temps = [m.temp_c for m in ms]
        if self.on_temps is not None:
            with contextlib.suppress(Exception):  # 기록 쪽 오류로 일꾼이 죽지 않게
                self.on_temps(self.temps)

    def joints(self) -> list[float] | None:
        # 1초 넘게 못 읽었으면 '모름' (끊긴 팔 값을 계속 보여 주지 않음)
        return self._j if self._j is not None and time.time() - self.t < 1.0 else None

    def stop(self) -> None:
        self._run = False


class TeleopWorker(threading.Thread):
    """원격조작: 리더 관절값 → 팔로워 hz 번/초.

    is_on() 이 False 거나 팔로워가 정지면 보내지 않는다 (v1 #110).
    """

    def __init__(self, leader_joints, follower, is_on, hz: float = 60.0, gate=None):
        super().__init__(daemon=True)
        self.leader_joints, self.follower, self.is_on = leader_joints, follower, is_on
        # gate: 켜짐 다시 확인과 보내기를 묶는 잠금. 끈 뒤에 명령이 하나 더 가지 않게 (#180)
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
                self.follower.teleop_reset()  # 켤 때마다 팔로워 지금 위치에서 출발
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
            if now - t_win >= 1.0:
                if on and not self.follower.stopped and n:
                    self.msg = (
                        f"원격조작 중 · 초당 {n / (now - t_win):.0f}번 · "
                        f"가장 긴 빈틈 {max_gap * 1000:.0f} ms"
                    )
                n, t_win, max_gap = 0, now, 0.0
            nxt += self.period
            time.sleep(max(0.0, nxt - time.perf_counter()))
            nxt = max(nxt, time.perf_counter() - self.period)

    def stop(self) -> None:
        self._run = False


# ---------------- 장치 모음 ----------------
@dataclass
class Hub:
    """한방 v2 의 장치 전부. 프로그램에 하나만 만든다.

    arm_factory(port, role, arm_id) · cam_factory(source) 를 바꿔 끼우면 mock 으로 돈다.
    find_ports · usb_cameras · usb_locations 는 모두 연결이 장치를 찾는 함수 (테스트에서 바꿈).
    """

    arm_factory: Callable = rb.SO101Arm
    cam_factory: Callable = make_camera
    find_ports: Callable = rb.find_ports
    usb_cameras: Callable | None = None
    usb_locations: Callable | None = None
    devices: dict | None = None  # config/devices.yaml 내용 (None 이면 파일에서)
    gesture_source: str = "none"
    names_path: Path = NAMES_PATH
    pairs_path: Path = CAM_PAIRS_PATH
    on_temps: Callable | None = None  # (slot, temps) — 사건 기록으로
    arm_hz: float = 30.0
    temp_s: float = TEMP_PERIOD_S

    arms: dict = field(default_factory=dict)
    cams: dict = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)
    teleop: dict = field(default_factory=dict)
    motion: dict | None = None
    estop: bool = False
    teleop_epoch: int = 0  # 시스템이 원격조작을 끈 횟수 (화면 토글 맞추기)
    cam_sources: dict = field(default_factory=dict)
    cam_workers: dict = field(default_factory=dict)
    arm_workers: dict = field(default_factory=dict)
    teleop_workers: dict = field(default_factory=dict)

    # ---------- 설정 ----------
    def _devices(self) -> dict:
        if self.devices is None:
            from app.ui import settings

            self.devices = settings.devices_config()
        return self.devices

    def robot_default(self, slot: str) -> dict:
        return dict((self._devices().get("robots") or {}).get(slot) or {})

    # ---------- 팔 ----------
    def connect_arm(self, slot: str, port: str, arm_id: str | None = None) -> Done:
        if slot not in ARM_SLOTS:
            return Done(False, f"모르는 팔 자리: {slot}")
        with self.lock:
            if self._busy():
                return Done(False, "작업 중에는 다시 연결할 수 없습니다")
            self._drop_arm(slot)
            role, default_id = ARM_SLOTS[slot][1], ARM_SLOTS[slot][2]
            arm = self.arm_factory(port, role, arm_id or default_id)
            try:
                arm.connect()
            except Exception as e:  # 연결 함수가 던져도 다른 팔은 계속
                arm.status, arm.error = "연결 실패", f"{type(e).__name__}: {e}"
            self.arms[slot] = arm
            if arm.ok:
                w = ArmWorker(
                    arm,
                    hz=self.arm_hz,
                    temp_s=self.temp_s,
                    on_temps=(lambda t, s=slot: self.on_temps(s, t)) if self.on_temps else None,
                )
                w.start()
                self.arm_workers[slot] = w
                return Done(True, "연결됨")
            return Done(False, arm.error or arm.status)

    def _drop_arm(self, slot: str) -> None:
        """잠금을 쥔 채로 부른다. 일꾼을 세우고 팔을 닫는다 (토크는 유지)."""
        w = self.arm_workers.pop(slot, None)
        if w is not None:
            w.stop()
        pair = slot.rsplit("_", 1)[-1]
        if self.teleop.get(pair):
            self.teleop[pair] = False
            self.teleop_epoch += 1
        old = self.arms.pop(slot, None)
        if old is not None:
            with contextlib.suppress(Exception):
                old.close()

    def disconnect_arm(self, slot: str) -> Done:
        with self.lock:
            if self._busy():
                return Done(False, "작업 중에는 끊을 수 없습니다")
            self._drop_arm(slot)
        return Done(True, "끊음 (토크 유지)")

    def arm(self, slot: str):
        a = self.arms.get(slot)
        return a if a is not None and a.ok else None

    def joints(self, slot: str) -> list[float] | None:
        if self.arm(slot) is None:
            return None
        w = self.arm_workers.get(slot)
        return w.joints() if w is not None else None

    def temps(self, slot: str) -> list[float | None] | None:
        w = self.arm_workers.get(slot)
        return w.temps if w is not None and self.arm(slot) is not None else None

    def skill_arms(self) -> dict:
        """Skill 에 넘길 팔로워 {보정 id: 팔}.

        연결이 정상이고 원격조작이 꺼진 팔로워만 (v1 #180).
        """
        out = {}
        for slot, a in self.arms.items():
            if ARM_SLOTS.get(slot, ("", ""))[1] != "follower" or a is None or not a.ok:
                continue
            if self.teleop.get(slot.rsplit("_", 1)[-1]):
                continue
            out[a.arm_id] = a
        return out

    # ---------- ■ 정지 · 토크 ----------
    def stop_all(self) -> dict[str, str]:
        """■ 정지: 팔로워는 그 자리에 세우고(토크 유지), 리더는 토크를 푼다 (v1 #116).

        확인 창 없이 토크를 끄는 유일한 길이다 (리더만).
        정지 명령이 실패한 팔 {자리: 오류} 를 돌려준다.
        잠금을 기다리지 않는다 — 다른 조작이 잠금을 쥐고 있어도 바로 세운다.
        """
        self.teleop.clear()  # 원격조작 먼저 끔
        self.teleop_epoch += 1
        self.estop = True
        m = self.motion
        if m is not None:
            m["cancel"] = True  # 도는 Skill 은 다음 단계로 넘어가지 않음
        failed: dict[str, str] = {}
        for slot, a in list(self.arms.items()):  # 목록을 복사해서 돈다 (그 사이 연결이 바뀌어도)
            try:
                if a.role == "follower":
                    a.stop()
                elif a.ok and not a.torque(False):
                    failed[slot] = a.error or "토크 끄기 실패"
            except Exception as e:  # 팔 하나가 실패해도 나머지는 세운다
                failed[slot] = f"{type(e).__name__}: {e}"
        return failed

    def set_torque(self, slot: str, on: bool, confirmed: bool = False) -> Done:
        """팔 하나 토크 켜기 · 끄기. 끄기는 사람이 확인했을 때(confirmed)만 (PRD F6)."""
        a = self.arm(slot)
        if a is None:
            return Done(False, "연결되지 않은 팔입니다")
        if not on and not confirmed:
            return Done(False, "토크 끄기는 확인이 필요합니다")
        pair = slot.rsplit("_", 1)[-1]
        with self.lock:
            if not on and a.role == "follower" and self._busy():
                return Done(False, "작업 중에는 팔로워 토크를 끌 수 없습니다")
            if not on and a.role == "follower" and self.teleop.get(pair):
                self.teleop[pair] = False  # 풀린 팔로워로 원격조작을 계속하지 않게
                self.teleop_epoch += 1
        ok = a.torque(on)
        return Done(ok, "" if ok else (a.error or "토크 바꾸기 실패"))

    def release_all(self) -> Done:
        """정지 풀기 (사람이 화면에서만). 동작이 아직 끝나지 않았으면 풀지 않는다 (v1 #180)."""
        with self.lock:
            if self._busy():
                return Done(False, "작업이 아직 끝나지 않아 정지를 풀 수 없습니다")
            for a in list(self.arms.values()):
                with contextlib.suppress(Exception):
                    a.release_stop()
            self.estop = False
        return Done(True, "정지 풀림 — 하던 일은 다시 물어봅니다")

    # ---------- 원격조작 ----------
    def teleop_block(self, pair: str) -> str | None:
        """원격조작을 켤 수 없는 이유 (켤 수 있으면 None). 화면 카드가 보여 준다 (PRD F7)."""
        if pair not in PAIRS:
            return "모르는 원격조작"
        lead, fol = (self.arm(s) for s in PAIRS[pair])
        if self._busy():
            return "작업 중이라 켤 수 없습니다"
        if lead is None or fol is None:
            return "리더 · 팔로워가 둘 다 연결돼야 합니다"
        if self.estop or fol.stopped:
            return "정지 상태입니다 (정지 풀기 먼저)"
        return None

    def teleop_set(self, pair: str, on: bool) -> Done:
        """원격조작 켜기 · 끄기 (pair = "a" | "b"). 켜면 일꾼이 60번/초 리더 → 팔로워."""
        # 확인과 켜기를 start_job 과 같은 잠금 안에서 (두 쪽이 동시에 팔을 잡지 않게)
        with self.lock:
            if on:
                why = self.teleop_block(pair)
                if why:
                    self.teleop[pair] = False
                    return Done(False, why)
            self.teleop[pair] = on
        if not on:
            return Done(True, "꺼짐")
        lead_slot, fol_slot = PAIRS[pair]
        fol = self.arm(fol_slot)
        w = self.teleop_workers.get(pair)
        if w is None or not w.is_alive() or w.follower is not fol:
            if w is not None:
                w.stop()

            def leader_joints(slot=lead_slot):
                a = self.arm(slot)  # 매 박자 리더를 직접 읽음 (캐시 아님, #110)
                return None if a is None else a.read_joints()

            w = TeleopWorker(
                leader_joints, fol, lambda: bool(self.teleop.get(pair)), gate=self.lock
            )
            w.start()
            self.teleop_workers[pair] = w
        return Done(True, "켜짐")

    def teleop_msg(self, pair: str) -> str:
        w = self.teleop_workers.get(pair)
        return "꺼짐" if w is None or not self.teleop.get(pair) else w.msg

    # ---------- 작업 (Skill 실행 스레드) ----------
    def _busy(self) -> bool:
        m = self.motion
        return bool(m and not m["done"])

    def busy(self) -> bool:
        return self._busy()

    def beat(self) -> None:
        """화면이 살아 있다는 표시. 도는 작업이 있으면 그 작업의 소식 시각을 고친다."""
        m = self.motion
        if m is not None and not m["done"]:
            m["beat"] = time.time()

    def start_job(
        self,
        label: str,
        work: Callable,
        pick: Callable | None = None,
        heartbeat_s: float | None = JOB_HEARTBEAT_S,
        on_lost: Callable | None = None,
    ) -> tuple[str, dict | None]:
        """Skill 실행을 별도 스레드에서 (v1 #180).

        - pick(): 쓸 팔을 고르는 함수. 자리 잡기와 같은 잠금 안에서 부른다
          (원격조작이 끼어들지 않게).
        - work(cancelled, picked) 의 결과는 "out", 예외는 "error", 끝나면 "done" = True.
        - heartbeat_s: beat() 가 이만큼 없으면 on_lost() (기본 stop_all) 로 팔을 세우고
          "lost" = True.
        - 정지 상태(estop)면 시작하지 않는다.
        """
        with self.lock:
            if self._busy():
                return "BUSY", None
            if self.estop:
                return "ESTOP", None
            picked = pick() if pick is not None else None
            now = time.time()
            m = {
                "label": label,
                "t0": now,
                "beat": now,
                "done": False,
                "res": None,
                "cancel": False,
                "lost": False,
                "out": None,
                "error": None,
                "ms": None,
            }
            self.motion = m

        def run() -> None:
            try:
                m["out"] = work(lambda: bool(m["cancel"]), picked)
            except Exception as e:  # 스레드 밖으로 못 나가므로 담아 둔다
                m["error"] = f"{type(e).__name__}: {e}"
            finally:
                out = m["out"]
                last = out[-1] if isinstance(out, list) and out else None
                m["res"] = "FAILED" if m["error"] else getattr(last, "status", "SUCCESS")
                m["ms"] = int((time.time() - m["t0"]) * 1000)
                m["done"] = True

        def watch() -> None:
            while not m["done"]:
                if time.time() - m["beat"] > heartbeat_s:
                    m["cancel"] = m["lost"] = True
                    (on_lost or self.stop_all)()
                    return
                time.sleep(0.2)

        threading.Thread(target=run, daemon=True, name="skill-job").start()
        if heartbeat_s is not None:
            threading.Thread(target=watch, daemon=True, name="skill-job-watch").start()
        return "STARTED", m

    # ---------- 카메라 ----------
    def connect_cam(self, slot: str, source: str) -> Done:
        """source = "none" | "usb:<번호>" | "hp60c:<번호>"."""
        if slot not in CAM_SLOTS:
            return Done(False, f"모르는 카메라 자리: {slot}")
        with self.lock:
            self._drop_cam(slot)
            if source == "none":
                return Done(True, "연결 안 함")
            try:
                cam = self.cam_factory(source)
                cam.open()
            except Exception as e:
                return Done(False, f"{type(e).__name__}: {e}")
            self.cams[slot], self.cam_sources[slot] = cam, source
            if cam.status == "연결됨":
                w = CamWorker(cam)
                w.start()
                self.cam_workers[slot] = w
                return Done(True, "연결됨")
            return Done(False, cam.error or cam.status)

    def _drop_cam(self, slot: str) -> None:
        w = self.cam_workers.pop(slot, None)
        if w is not None:
            w.stop()
            w.join(timeout=1.0)  # 읽는 중에 닫지 않게
        old = self.cams.pop(slot, None)
        self.cam_sources.pop(slot, None)
        if old is not None:
            with contextlib.suppress(Exception):
                old.close()

    def disconnect_cam(self, slot: str) -> Done:
        with self.lock:
            self._drop_cam(slot)
        return Done(True, "끊음")

    def cam(self, slot: str):
        c = self.cams.get(slot)
        return c if c is not None and c.status == "연결됨" else None

    def frame(self, slot: str) -> tuple:
        """(rgb, depth) 마지막 화면 (일꾼이 들고 있음 — 기다리지 않음). 없으면 (None, None)."""
        if self.cam(slot) is None:
            return None, None
        w = self.cam_workers.get(slot)
        return w.latest() if w is not None else (None, None)

    def frame_time(self, slot: str) -> float:
        w = self.cam_workers.get(slot)
        return w.t if w is not None else 0.0

    # ---------- 모두 연결 · 모두 끊기 (WBS 1.4) ----------
    def connect_all(self) -> list[dict]:
        """팔 4 · 카메라 5 를 설정대로 연결한다. 장치마다 {"slot", "name", "ok", "msg"}.

        하나가 실패해도 나머지를 계속한다. 이미 연결된 장치는 건드리지 않는다.
        작업 중이면 아무것도 하지 않는다 (팔 객체가 바뀌면 도는 Skill 이 깨진다).
        """
        if self.busy():
            return [{"slot": "-", "name": "모두 연결", "ok": False, "msg": "작업 중입니다"}]
        out: list[dict] = []
        try:
            ports = list(self.find_ports())
        except Exception as e:
            ports, port_err = [], f"포트 찾기 실패: {type(e).__name__}: {e}"
        else:
            port_err = ""
        for slot in ARM_SLOTS:
            name = arm_name(slot, self.names_path)
            if self.arm(slot) is not None:
                out.append({"slot": slot, "name": name, "ok": True, "msg": "이미 연결됨"})
                continue
            cfg = self.robot_default(slot)
            port = rb.pick_port(ports, cfg.get("port"), cfg.get("serial"))
            if port is None:
                why = port_err or f"포트를 못 찾음 (시리얼 {cfg.get('serial') or '없음'})"
                out.append({"slot": slot, "name": name, "ok": False, "msg": why})
                continue
            r = self.connect_arm(slot, port, cfg.get("id"))
            out.append({"slot": slot, "name": name, "ok": r.ok, "msg": f"{port} · {r.msg}"})
        out.extend(self._connect_all_cams())
        return out

    def _connect_all_cams(self) -> list[dict]:
        out: list[dict] = []
        want = {
            s: cam_default(s, self.pairs_path, self._devices()) for s in CAM_SLOTS if s != "gesture"
        }
        want["gesture"] = self.gesture_source or "none"
        usb_found: list[int] | None = None
        locs: list = []
        if any(v.startswith("usb@") for v in want.values()):
            try:
                from app.hw import camera as cm
                from app.hw import usb_location as ul

                usb_found = list((self.usb_cameras or cm.list_usb_cameras)())
                locs = list((self.usb_locations or ul.list_cameras)())
            except Exception:
                usb_found, locs = [], []
        for slot, default in want.items():
            name = cam_name(slot, self.names_path)
            if self.cam(slot) is not None:
                out.append({"slot": slot, "name": name, "ok": True, "msg": "이미 연결됨"})
                continue
            src = resolve_cam(default, locs, usb_found or [])
            if src is None:
                msg = (
                    f"{default} 위치의 카메라를 못 찾음"
                    if default.startswith("usb@")
                    else "설정에 카메라 없음"
                )
                # 설정에 없는 자리는 실패가 아니라 건너뜀 (말로 "안 됐어요" 라고 하지 않게)
                skip = not default.startswith("usb@")
                out.append({"slot": slot, "name": name, "ok": False, "msg": msg, "skip": skip})
                continue
            r = self.connect_cam(slot, src)
            out.append({"slot": slot, "name": name, "ok": r.ok, "msg": f"{src} · {r.msg}"})
        return out

    def disconnect_all(self) -> list[dict]:
        """모든 팔 · 카메라 연결을 끊는다.

        토크는 유지한다 (팔이 떨어지지 않게). 작업 중이면 하지 않는다.
        """
        with self.lock:
            if self._busy():
                return [{"slot": "-", "name": "모두 끊기", "ok": False, "msg": "작업 중입니다"}]
            out = []
            for slot in list(self.arms):
                self._drop_arm(slot)
                out.append(
                    {
                        "slot": slot,
                        "name": arm_name(slot, self.names_path),
                        "ok": True,
                        "msg": "끊음 (토크 유지)",
                    }
                )
            for slot in list(self.cams):
                self._drop_cam(slot)
                out.append(
                    {
                        "slot": slot,
                        "name": cam_name(slot, self.names_path),
                        "ok": True,
                        "msg": "끊음",
                    }
                )
            self.teleop.clear()
        return out

    # ---------- 화면용 상태 ----------
    def status(self) -> dict:
        """화면 스냅숏에 넣을 장치 상태 (JSON 으로 바꿀 수 있는 값만)."""
        arms = {}
        for slot, (_, role, _) in ARM_SLOTS.items():
            a = self.arms.get(slot)
            t = self.temps(slot)
            known = [x for x in t or [] if x is not None]
            arms[slot] = {
                "name": arm_name(slot, self.names_path),
                "role": role,
                "port": getattr(a, "port", None),
                "status": a.status if a else "연결 안 됨",
                "error": a.error if a else "",
                "ok": bool(a and a.ok),
                "torque_on": getattr(a, "torque_on", None) if a else None,
                "stopped": bool(a and a.stopped),
                "temp_max": max(known) if known else None,
            }
        cams = {}
        for slot in CAM_SLOTS:
            c = self.cams.get(slot)
            cams[slot] = {
                "name": cam_name(slot, self.names_path),
                "source": self.cam_sources.get(slot),
                "status": c.status if c else "연결 안 됨",
                "error": c.error if c else "",
                "ok": self.cam(slot) is not None,
            }
        teleop = {
            p: {
                "on": bool(self.teleop.get(p)),
                "msg": self.teleop_msg(p),
                "block": self.teleop_block(p),
            }
            for p in PAIRS
        }
        return {
            "arms": arms,
            "cams": cams,
            "teleop": teleop,
            "teleop_epoch": self.teleop_epoch,
            "busy": self.busy(),
            "estop": self.estop,
        }

    def close(self) -> None:
        """프로그램을 끌 때: 일꾼을 세우고 장치를 닫는다 (토크는 유지)."""
        for w in list(self.teleop_workers.values()):
            w.stop()
        self.teleop.clear()
        with self.lock:
            for slot in list(self.arms):
                self._drop_arm(slot)
            for slot in list(self.cams):
                self._drop_cam(slot)
