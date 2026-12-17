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
- 작업(Skill 실행 스레드)은 쓸 팔을 잡고 돈다. 잡은 팔이 겹치지 않으면 여러 작업이 동시에 돈다
  (D-20: 한 팔이 건네는 동안 다른 팔은 자기 일을 계속). 작업이 움직이라고 명령한 팔은
  commanded_arms() 로 알 수 있다 ("명령 중인 팔").
- stop_arm() 은 팔로워 하나만 세운다 (D-20 로봇 구역 손). ■ 정지(stop_all)는 그대로 모두 세운다.

장치 이름 · 포트 · 카메라 번호는 config/devices.yaml 과
이 PC 의 logs/hanbang/ (v1 이 저장한 이름 · 짝 맞추기)에서 읽는다.
"""

from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from app.hw import motion_log
from app.hw import robot as rb

ARM_SLOTS = {
    # (기본 이름, 종류, 보정 id 기본값) — v1 devices.ARM_SLOTS 와 같다
    "follower_a": ("팔로워 1", "follower", "follower_1"),
    "leader_a": ("리더 1", "leader", "leader_1"),
    "follower_b": ("팔로워 2", "follower", "follower_2"),
    "leader_b": ("리더 2", "leader", "leader_2"),
}
CAM_SLOTS = {
    "left": "로봇팔 1 카메라",
    "right": "로봇팔 2 카메라",
    "side": "측면",
    "top": "정면",
    "gesture": "노트북 손짓",
}
PAIRS = {"a": ("leader_a", "follower_a"), "b": ("leader_b", "follower_b")}
# v1 HP60C 번호 규칙 (#37: 0 = 위, 1 = 측면). config 가 none 이면 이 값으로 연결해 본다.
HP60C_RULE = {"top": "hp60c:0", "side": "hp60c:1"}
WRIST_SLOTS = ("left", "right")  # 손목 카메라 자리: 모두 연결 뒤 새 화면이 오는지 본다
FRESH_WAIT_S = 3.0

LOGS = Path(__file__).resolve().parents[2] / "logs" / "hanbang"
NAMES_PATH = LOGS / "names.yaml"  # v1 0-7 에서 바꾼 이름 (이 PC 에만)
CAM_PAIRS_PATH = LOGS / "cam_pairs.yaml"  # v1 0-7 짝 맞추기 (이 PC 에만)

JOB_HEARTBEAT_S = 3.0
LOST_STOP_WAIT_S = 10.0  # 소식이 끊겨 보내는 정지를 작업 끝 표시가 기다리는 최대 시간
NOTE_LOCK_WAIT_S = 0.1  # 작업 끝에 선 팔을 적을 때 정지 잠금을 기다리는 최대 시간 (12/15)
TEMP_PERIOD_S = 2.0


# release_arm 이 이번 부름으로 정말 정지를 풀었을 때의 msg. ok 만 보면 "이미 풀려 있음"
# (화면에서 먼저 풀었음)과 구별이 안 된다 — 두뇌의 손 정지 뒤 이어 가기가 이 둘을 가른다.
ARM_RELEASED = "풀림"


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
        self.t = 0.0  # 새 프레임을 받은 시각 (같은 프레임을 다시 읽은 것은 새로 치지 않는다)
        # 연결 때 이미 있던 프레임(initial_seq)은 새 프레임이 아니다 (멈춘 bridge 에 다시 연결해도)
        self._seq: int | None = getattr(cam, "initial_seq", None)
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
            # 프레임 순번을 주는 카메라(HP60C bridge)가 멈추면 마지막 프레임이 계속 읽힌다.
            # 순번이 그대로면 시각을 올리지 않아 "화면이 멈춤"을 알아볼 수 있게 한다.
            seq = getattr(self.cam, "frame_seq", None)
            fresh = seq is None or seq != self._seq
            self._seq = seq
            if fresh:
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

    POS_LOG_DEG = 0.3  # 실제 관절값을 움직임 기록에 남기는 변화 (도) — 가만히 있을 때는 안 씀

    def __init__(self, arm, hz: float = 30.0, temp_s: float = TEMP_PERIOD_S, on_temps=None):
        super().__init__(daemon=True)
        self.arm, self.period, self.temp_s, self.on_temps = arm, 1.0 / hz, temp_s, on_temps
        self._j: list[float] | None = None
        self._logged: list[float] | None = None  # 움직임 기록에 마지막으로 남긴 관절값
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
                self._log_pos(j)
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

    def _log_pos(self, j: list[float]) -> None:
        """팔로워 실제 관절값을 움직임 기록에 (POS_LOG_DEG 넘게 바뀔 때만, app/hw/motion_log)."""
        if getattr(self.arm, "motion_log", None) is None or self.arm.role != "follower":
            return
        last = self._logged
        if last is not None and max(abs(a - b) for a, b in zip(j, last, strict=False)) < (
            self.POS_LOG_DEG
        ):
            return
        self._logged = list(j)
        motion_log.log(self.arm, "pos", q=j)

    def _read_temps(self) -> None:
        try:
            ms = self.arm.read_motors()
        except Exception:
            ms = None
        if not ms:
            return
        if self.arm.role == "follower":
            motion_log.log(
                self.arm, "motors", load=[m.load_pct for m in ms], temp=[m.temp_c for m in ms]
            )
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


def _stop_failed_in(out) -> bool:
    """작업 결과(SkillResult 하나 또는 목록) 중 observations["stop_failed"] 가 있는가."""
    rs = out if isinstance(out, list) else [out]
    for r in rs:
        obs = getattr(r, "observations", None)
        if isinstance(obs, dict) and obs.get("stop_failed"):
            return True
    return False


class JobArm:
    """작업 스레드에 넘기는 팔. 움직이라는 명령을 보내기 직전에 그 팔을 "명령 중인 팔"로 적는다.

    그 밖은 원래 팔 그대로다 (읽기 · 정지 · 오류 글). 표시는 작업이 끝나면 함께 사라진다.
    관절값으로 움직임을 보기 전에도 명령한 팔을 알 수 있게 한다 (D-20 리뷰 보류 항목).
    """

    def __init__(self, arm, mark: Callable[[], None], quitting: Callable[[], bool] | None = None):
        object.__setattr__(self, "_arm", arm)
        object.__setattr__(self, "_mark", mark)
        object.__setattr__(self, "_quitting", quitting or (lambda: False))

    def __getattr__(self, name):
        if name == "move_path":  # 감싸지 않고 넘기면 '명령 중인 팔' 표시 · 앱 끄기를 건너뛴다
            return self._wrapped_move_path()
        return getattr(self._arm, name)

    def __setattr__(self, name, value):
        setattr(self._arm, name, value)

    def move_joints(self, target, speed_pct=20, should_stop=None):
        # 앱을 끄면 (팔을 세우지 않고 작업에 표시만 한다) 다음 걸음을 보내지 않고 선다.
        # "cancel" 은 보지 않는다 — 두 팔 작업에서 한 팔만 선 때 다른 팔까지 잠기지 않게
        def stop() -> bool:
            return self._quitting() or bool(should_stop and should_stop())

        # 명령을 보내기 전에 적고 손을 본다 (보낸 뒤 적으면 그 사이 손을 놓친다).
        # 위험한 손이 이미 보였으면 그 사이 팔이 세워져 아래 명령은 "ESTOP" 으로 끝난다
        self._mark()
        return self._arm.move_joints(target, speed_pct, stop)

    def send_joints(self, *args, **kw):
        self._mark()
        return self._arm.send_joints(*args, **kw)

    def _wrapped_move_path(self):
        """move_path (빈 집게 이어 움직이기, 12/15): move_joints 와 같이 적고 앱 끄기를 본다.

        원래 팔에 move_path 가 없으면 AttributeError — motion.execute 는 한 걸음씩 간다.
        """
        path = self._arm.move_path

        def move_path(targets, speed_pct=20, should_stop=None, leg_ok=None):
            def stop() -> bool:
                return self._quitting() or bool(should_stop and should_stop())

            self._mark()
            return path(targets, speed_pct, stop, leg_ok)

        return move_path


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
    motion_log: object | None = (
        None  # 팔 움직임 기록기 (motion_log.MotionLog). 연결하는 팔에 붙인다
    )
    arm_hz: float = 30.0
    temp_s: float = TEMP_PERIOD_S

    arms: dict = field(default_factory=dict)
    cams: dict = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)
    # 정지 · 정지 풀기 · 원격조작 켜기가 서로 끼어들지 않게 하는 짧은 잠금 (일반 잠금과 따로 —
    # stop_all 이 오래 걸리는 연결 · 작업 시작을 기다리지 않게)
    estop_lock: threading.Lock = field(default_factory=threading.Lock)
    stop_failed: dict = field(default_factory=dict)  # 마지막 ■ 정지에서 명령이 실패한 팔
    stop_seq: int = 0  # ■ 정지를 시작한 횟수 — 풀기가 그 사이 정지를 덮지 않게
    last_beat: float | None = None  # 마지막 화면 신호(beat) 시각 — 작업이 없어도 적는다
    stop_done_seq: int = 0  # ■ 정지를 끝낸 횟수 (stop_seq 와 다르면 정지 중)
    # 사람이 팔로워를 손으로 다뤘을 수 있는 횟수 (토크 끔 · 원격조작 켬 · 연결을 끊음) — 그 뒤로는
    # 집게에 조각이 있을 수 있어 두뇌가 저절로 정리하지 않는다
    touched: int = 0
    teleop: dict = field(default_factory=dict)
    motion: dict | None = None  # 마지막으로 시작한 작업 (화면 · 기록이 보는 것)
    jobs: list = field(default_factory=list)  # 시작한 작업들 (끝난 것은 다음 시작 때 치움)
    arm_stops: dict = field(default_factory=dict)  # 팔 하나만 세운 팔로워 {보정 id: 이유} (D-20)
    # 작업이 스스로 세운 채 끝난 팔 {보정 id: 이유} — 화면 · 기록용, 다음 작업 때 풂 (12/15, 25번)
    left_stopped: dict = field(default_factory=dict)
    # 그중 사람이 화면에서 풀어야 하는 팔 {보정 id: 이유} (모터 부하 · 온도, 결정 19)
    arm_holds: dict = field(default_factory=dict)
    # 작업이 팔에 움직이라는 명령을 보내기 직전 (작업 스레드) 부른다: 그 팔 가까이 이미 위험한
    # 손이 보였으면 부르는 쪽(두뇌)이 그 팔을 세운다 → 명령은 정지 상태라 나가지 않는다 (D-20)
    command_check: Callable[[str], None] | None = None
    # 새 작업을 모두 막는 까닭 (두뇌가 끼운다, 예: 정면 카메라 보정이 크게 틀어짐). None = 안 막음
    start_block: Callable[[], str | None] | None = None
    estop: bool = False
    closed: bool = (
        False  # close() 를 시작함 — 이 뒤로는 장치를 새로 열지 않는다 (켤 때 다 연결 경합)
    )
    motion_hold: str | None = None  # 팔을 새로 움직이지 못하게 잡은 이유 (hold_motion)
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
    def connect_arm(
        self, slot: str, port: str, arm_id: str | None = None, stop_seq: int | None = None
    ) -> Done:
        """stop_seq: 이 정지 번호 뒤로 ■ 정지가 있었으면 열지 않는다 (모두 연결이 넘김)."""
        if slot not in ARM_SLOTS:
            return Done(False, f"모르는 팔 자리: {slot}")
        with self.lock:
            if self.closed:
                return Done(False, "프로그램을 끄는 중이라 연결하지 않습니다")
            if stop_seq is not None and (self.estop or self.stop_seq != stop_seq):
                return Done(False, "■ 정지가 눌려 연결하지 않았습니다")
            if self._busy():
                return Done(False, "작업 중에는 다시 연결할 수 없습니다")
            self._drop_arm(slot)
            role, default_id = ARM_SLOTS[slot][1], ARM_SLOTS[slot][2]
            # 팔로워 서보 위치 제어 게인 (devices.yaml robots.<자리>.pid = [P, I, D]).
            # 없으면 LeRobot 기본. 관절 5개에만 쓰고 집게는 기본 그대로
            # (robot.configure_follower, 12/15 측정)
            pid = self.robot_default(slot).get("pid") if role == "follower" else None
            if pid and not isinstance(pid, (list, tuple)):
                why = f"[P, I, D] 목록이어야 함: {pid!r}"
                return Done(False, f"서보 게인 설정 오류 ({slot}): {why}")
            try:
                if pid:
                    arm = self.arm_factory(port, role, arm_id or default_id, pid=tuple(pid))
                else:
                    arm = self.arm_factory(port, role, arm_id or default_id)
            except ValueError as e:  # 게인 설정이 틀리면 그 팔만 연결 실패 (모두 연결은 계속)
                return Done(False, f"서보 게인 설정 오류 ({slot}): {e}")
            with contextlib.suppress(Exception):  # 기록기를 못 붙여도 연결은 그대로
                arm.motion_log = self.motion_log
            try:
                arm.connect()
            except Exception as e:  # 연결 함수가 던져도 다른 팔은 계속
                arm.status, arm.error = "연결 실패", f"{type(e).__name__}: {e}"
            self.arms[slot] = arm
            # ■ 정지(stop_all)는 이 잠금을 기다리지 않고 그때 있던 팔만 세운다. 연결하는 사이
            # 정지가 눌렸으면 이 팔도 그 자리에 세운다 (정지 풀기 때 같이 풀림). stop_all 은
            # estop 을 먼저 켜고 팔 목록을 읽으므로, 위에서 목록에 넣은 뒤 여기서 보면 빠짐없다
            if arm.ok and self.estop:
                try:
                    held = arm.stop() is not False
                except Exception as e:
                    held, arm.error = False, f"정지 실패: {type(e).__name__}: {e}"
                if not held:
                    # 정지를 걸지 못한 팔은 쓰지 않는다 — 연결을 끊고(토크 유지) 정지 실패로 남겨
                    # 화면 · 두뇌가 멀티탭 경고를 띄우게 한다 (Codex R4 재검토 NEW)
                    self.stop_failed[slot] = arm.error or "정지 명령을 보내지 못함"
                    self._drop_arm(slot)
                    return Done(False, f"■ 정지를 걸지 못해 연결을 끊었습니다 ({arm.error})")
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
            self.touched += ARM_SLOTS[slot][1] == "follower"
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

        연결이 정상이고 원격조작이 꺼진 팔로워만 (v1 #180). 팔 하나만 세운 팔(arm_stops)은 뺀다.
        """
        out = {}
        for slot, a in self.arms.items():
            if ARM_SLOTS.get(slot, ("", ""))[1] != "follower" or a is None or not a.ok:
                continue
            if self.teleop.get(slot.rsplit("_", 1)[-1]):
                continue
            if a.arm_id in self.arm_stops:
                continue
            out[a.arm_id] = a
        return out

    def follower_ids(self) -> dict[str, str]:
        """팔로워 {보정 id: 자리}. 연결 안 된 자리는 기본 보정 id 로."""
        out = {}
        for slot, (_, role, default_id) in ARM_SLOTS.items():
            if role == "follower":
                a = self.arms.get(slot)
                out[getattr(a, "arm_id", None) or default_id] = slot
        return out

    # ---------- 팔 하나만 세우기 (D-20 로봇 구역 손) ----------
    def stop_arm(self, arm_id: str, why: str = "") -> bool:
        """팔로워 하나만 그 자리에 세운다. 다른 팔 · 작업은 계속한다.

        그 팔을 잡은 작업은 다음 단계로 넘어가지 않게 취소하고, 그 팔의 원격조작은 끈다
        (풀렸을 때 리더 쪽으로 튀지 않게). 정지 명령을 보냈으면 True, 못 보냈거나 모르는 팔이면
        False — 부르는 쪽은 모두 정지(stop_all)로 물러난다.
        """
        slot = self.follower_ids().get(arm_id)
        with self.estop_lock:
            self.arm_stops[arm_id] = why or "정지"
            pair = slot.rsplit("_", 1)[-1] if slot else None
            if pair and self.teleop.get(pair):
                self.teleop[pair] = False
                self.teleop_epoch += 1
            for m in self._running():
                if m.get("arms") is None or arm_id in m["arms"]:
                    m["cancel"] = True
            a = self.arms.get(slot) if slot else None
            if a is None:
                return False
            try:
                return a.stop() is not False
            except Exception:
                return False

    def _note_left_stopped(self, picked, out, label: str) -> None:
        """작업이 끝났는데 팔 쪽 정지 표시 (stopped) 가 남은 팔을 left_stopped 에 적는다 (12/15).

        Skill 이 길 검사 · 모터 위험 등으로 팔을 직접 세우면 (motion.execute halt → arm.stop())
        팔에는 stopped 가 남지만 hub 는 몰랐다 → 아무도 풀지 않아 그 뒤 모든 명령이 ESTOP 이 됐다
        (12/14 18:31 접기). arm_stops 에는 적지 않는다 — 조립 · 두뇌는 작업이 끝난 뒤 '그 팔이
        arm_stops 에 있으면 hub 가 세운 것 (손 · 정지)' 으로 보고 조용히 기다리므로, 집기 실패 세기
        같은 제 처리가 틀어진다. 화면 · 기록용 (status) 이고, 다음 작업을 시작할 때 푼다
        (_free_left_stopped). ■ 정지 중이거나 이미 arm_stops 에 있는 팔은 건드리지 않는다.
        """
        if not isinstance(picked, dict) or self.estop:
            return
        why = {}
        for r in out if isinstance(out, list) else [out]:
            obs = getattr(r, "observations", None)
            if isinstance(obs, dict) and obs.get("arm"):
                msg = obs.get("run_message") or obs.get("reason") or getattr(r, "failure_code", "")
                why[str(obs["arm"])] = str(msg or "")
        for arm_id, a in picked.items():
            if a is None or arm_id in self.arm_stops or not getattr(a, "stopped", False):
                continue
            detail = why.get(arm_id, "")
            self.left_stopped[arm_id] = f"{label} 중 섬" + (f" — {detail}" if detail else "")

    def _free_left_stopped(self, want: frozenset | None) -> None:
        """새 작업 시작 바로 전 (self.lock 안): 앞 작업이 세운 채 남은 팔을 푼다 (12/15, 25번).

        hub 기록 (arm_stops · ■ 정지) 없이 팔에만 stopped 가 남은 팔 = Skill 이 스스로 세운 팔이다.
        그 처리를 맡은 쪽 (조립 집기 실패 등) 은 이미 arm_stops 에 올렸으니 여기서 풀지 않는다.
        새 명령은 사람 · 두뇌가 새로 시킨 것이고, 시작 직전 손 검사 (guard) 와 Skill 의 길 검사는
        그대로 한다. 하던 일은 되살리지 않는다. 정지 명령을 보내는 중이면 풀지 않는다.
        """
        for slot, a in self.arms.items():
            if ARM_SLOTS.get(slot, ("", ""))[1] != "follower" or a is None:
                continue
            arm_id = getattr(a, "arm_id", None)
            if want is not None and arm_id not in want:
                continue
            if arm_id in self.arm_stops or not getattr(a, "stopped", False):
                continue
            if not self.estop_lock.acquire(timeout=NOTE_LOCK_WAIT_S):
                continue
            try:
                if not self.estop and arm_id not in self.arm_stops:
                    with contextlib.suppress(Exception):
                        a.release_stop()
                    self.left_stopped.pop(arm_id, None)
            finally:
                self.estop_lock.release()

    def hold_arm(self, arm_id: str, why: str) -> bool:
        """stop_arm 과 같지만 사람이 '정지 풀기' 를 누를 때까지 손이 비켜도 풀리지 않는다."""
        with self.estop_lock:
            self.arm_holds[arm_id] = why
        return self.stop_arm(arm_id, why)

    def release_arm(self, arm_id: str) -> Done:
        """팔 하나 정지 풀기 (D-20: 손이 비킨 뒤 두뇌가 부른다).

        ■ 정지(estop) 중이거나, 그 팔을 잡은 작업이 아직 끝나지 않았거나, 정지 명령을 보내는
        중이면 풀지 않는다 (다음에 다시 부르면 된다). 하던 작업은 되살리지 않는다.
        """
        with self.lock:
            if arm_id not in self.arm_stops:
                return Done(True, "정지 상태가 아닙니다")
            if arm_id in self.arm_holds:
                return Done(False, "사람이 팔을 확인하고 화면에서 풀어야 합니다")
            if self.estop:
                return Done(False, "모두 정지 상태입니다 (화면에서 정지 풀기)")
            if any(m.get("arms") is None or arm_id in m["arms"] for m in self._running()):
                return Done(False, "그 팔 작업이 아직 끝나지 않았습니다")
            if not self.estop_lock.acquire(blocking=False):
                return Done(False, "정지 명령을 보내는 중입니다")
            try:
                if self.estop:
                    return Done(False, "모두 정지 상태입니다 (화면에서 정지 풀기)")
                slot = self.follower_ids().get(arm_id)
                a = self.arms.get(slot) if slot else None
                if a is not None:
                    with contextlib.suppress(Exception):
                        a.release_stop()
                self.arm_stops.pop(arm_id, None)
                self.left_stopped.pop(arm_id, None)  # 팔이 풀렸다 — 남은 기록도 지운다 (R1215-F13)
            finally:
                self.estop_lock.release()
        return Done(True, ARM_RELEASED)

    # ---------- ■ 정지 · 토크 ----------
    def stop_all(self) -> dict[str, str]:
        """■ 정지: 팔로워는 그 자리에 세우고(토크 유지), 리더는 토크를 푼다 (v1 #116).

        확인 창 없이 토크를 끄는 유일한 길이다 (리더만).
        정지 명령이 실패한 팔 {자리: 오류} 를 돌려준다.
        일반 잠금(lock)을 기다리지 않는다 — 연결 · 작업 시작이 잠금을 쥐고 있어도 바로 세운다.
        estop_lock 은 정지 풀기 · 원격조작 켜기와 순서를 맞추는 짧은 잠금이다.
        """
        with self.estop_lock:
            self.stop_seq += 1
            try:
                return self._stop_all_locked()
            finally:
                self.stop_done_seq = self.stop_seq

    def _stop_all_locked(self) -> dict[str, str]:
        """stop_all 의 본체. estop_lock 을 쥔 채 부른다."""
        self.teleop.clear()  # 원격조작 먼저 끔
        self.teleop_epoch += 1
        self.estop = True
        for m in self._running():
            m["cancel"] = True  # 도는 Skill 은 다음 단계로 넘어가지 않음
        if self.motion is not None:
            self.motion["cancel"] = True
        failed: dict[str, str] = {}
        for slot, a in list(self.arms.items()):  # 목록을 복사해서 돈다
            try:
                if a.role == "follower":
                    if a.stop() is False:  # 목표를 쓰지 못함 (버스 오류 · 연결 끊김)
                        failed[slot] = a.error or "정지 명령을 보내지 못함"
                elif a.ok and not a.torque(False):
                    failed[slot] = a.error or "토크 끄기 실패"
            except Exception as e:  # 팔 하나가 실패해도 나머지는 세운다
                failed[slot] = f"{type(e).__name__}: {e}"
        self.stop_failed = dict(failed)
        return failed

    def set_torque(self, slot: str, on: bool, confirmed: bool = False) -> Done:
        """팔 하나 토크 켜기 · 끄기. 끄기는 사람이 확인했을 때(confirmed)만 (PRD F6)."""
        a = self.arm(slot)
        if a is None:
            return Done(False, "연결되지 않은 팔입니다")
        if not on and not confirmed:
            return Done(False, "토크 끄기는 확인이 필요합니다")
        pair = slot.rsplit("_", 1)[-1]
        # 확인부터 토크 쓰기까지 잠금 안에서 — 그 사이 작업이 시작돼 같은 팔을 잡지 않게
        with self.lock:
            if not on and a.role == "follower" and self._busy():
                return Done(False, "작업 중에는 팔로워 토크를 끌 수 없습니다")
            if not on and a.role == "follower" and self.teleop.get(pair):
                self.teleop[pair] = False  # 풀린 팔로워로 원격조작을 계속하지 않게
                self.teleop_epoch += 1
            self.touched += not on and a.role == "follower"
            ok = a.torque(on)
        return Done(ok, "" if ok else (a.error or "토크 바꾸기 실패"))

    def release_all(
        self, stop_seen: int | None = None, holds_seen: Collection[str] | None = None
    ) -> Done:
        """정지 풀기 (사람이 화면에서만). 동작이 아직 끝나지 않았으면 풀지 않는다 (v1 #180).

        누른 순간 정지 중이었거나, 잠금을 기다리는 사이 ■ 정지가 또 눌렸으면 풀지 않는다
        (풀기를 누른 뒤에 일어난 정지를 풀기가 덮지 않게).
        stop_seen: 풀기를 받아들인 순간의 stop_seq. 서버가 줄 서 있다 늦게 부르는 경우,
        그 사이 정지가 있었으면 풀지 않는다.
        holds_seen: 사람이 보고 누른 arm_holds 의 팔들. 그 밖의 팔이 또 섰으면 풀지 않는다
        (부하 · 온도로 선 팔은 stop_seq 를 올리지 않는다). None 이면 보지 않는다.
        """
        done = self.stop_done_seq  # 끝낸 횟수를 먼저 읽는다 —
        seq = self.stop_seq  # 둘이 같으면 누른 순간 정지 중이 아니었다
        if stop_seen is not None and seq != stop_seen:
            return Done(False, "풀기를 누른 뒤 정지가 다시 눌렸습니다. 확인한 뒤 다시 풀어 주세요")
        if seq != done:
            return Done(False, "정지 명령을 보내는 중입니다. 끝난 뒤 다시 풀어 주세요")
        with self.lock:
            more = "누르는 사이 다른 팔도 섰습니다. 확인한 뒤 다시 풀어 주세요"
            if holds_seen is not None and set(self.arm_holds) - set(holds_seen):
                return Done(False, more)
            if not self.estop and self.arm_holds:
                # 모두 정지는 아님: 다른 팔은 일하는 중일 수 있다. 사람 확인만 지우고, 그 팔은
                # 가까이 손이 없을 때 두뇌가 푼다 (release_arm)
                with self.estop_lock:
                    for a in list(self.arm_holds) if holds_seen is None else holds_seen:
                        self.arm_holds.pop(a, None)
                return Done(True, "확인했어요. 가까이 손이 없으면 그 팔 정지를 풀게요")
            if self._busy():
                return Done(False, "작업이 아직 끝나지 않아 정지를 풀 수 없습니다")
            # 정지 명령을 보내는 중이면 기다리지 않고 거절
            # (풀기가 정지보다 늦게 끝나 팔이 풀린 채로 남지 않게)
            if not self.estop_lock.acquire(blocking=False):
                return Done(False, "정지 명령을 보내는 중입니다. 끝난 뒤 다시 풀어 주세요")
            try:
                if self.stop_seq != seq:
                    why = "풀기를 누른 뒤 정지가 다시 눌렸습니다. 확인한 뒤 다시 풀어 주세요"
                    return Done(False, why)
                # hold_arm 은 estop_lock 만 잡는다 — 위 확인 뒤에 선 팔이 없는지 잠근 채 다시 본다
                if holds_seen is not None and set(self.arm_holds) - set(holds_seen):
                    return Done(False, more)
                for a in list(self.arms.values()):
                    with contextlib.suppress(Exception):
                        a.release_stop()
                self.estop = False
                self.stop_failed = {}
                self.arm_holds.clear()
                self.arm_stops.clear()  # 사람이 모두 풀었다 — 팔 하나 정지도 함께 풀림
                self.left_stopped.clear()
            finally:
                self.estop_lock.release()
        return Done(True, "정지 풀림 — 하던 일은 다시 물어봅니다")

    # ---------- 원격조작 ----------
    def teleop_block(self, pair: str) -> str | None:
        """원격조작을 켤 수 없는 이유 (켤 수 있으면 None). 화면 카드가 보여 준다 (PRD F7)."""
        if pair not in PAIRS:
            return "모르는 원격조작"
        lead, fol = (self.arm(s) for s in PAIRS[pair])
        if self._busy():
            return "작업 중이라 켤 수 없습니다"
        if self.motion_hold:
            return self.motion_hold
        if lead is None or fol is None:
            return "리더 · 팔로워가 둘 다 연결돼야 합니다"
        if self.estop or fol.stopped:
            return "정지 상태입니다 (정지 풀기 먼저)"
        return None

    def teleop_set(self, pair: str, on: bool) -> Done:
        """원격조작 켜기 · 끄기 (pair = "a" | "b"). 켜면 일꾼이 60번/초 리더 → 팔로워."""
        # 확인과 켜기를 start_job 과 같은 잠금 안에서 (두 쪽이 동시에 팔을 잡지 않게).
        # estop_lock 도 쥔다 — 확인한 뒤 켜기 전에 ■ 정지가 끼어들면 정지 뒤에 켜져 남는다.
        with self.lock, self.estop_lock:
            if on:
                why = self.teleop_block(pair)
                if why:
                    self.teleop[pair] = False
                    return Done(False, why)
            self.teleop[pair] = on
            self.touched += bool(on)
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
    def _running(self) -> list[dict]:
        """아직 끝나지 않은 작업들."""
        out = [m for m in self.jobs if not m["done"]]
        m = self.motion
        if m is not None and not m["done"] and all(m is not x for x in out):
            out.append(m)
        return out

    def _busy(self) -> bool:
        return bool(self._running())

    def busy(self) -> bool:
        """작업이 하나라도 도는 중인가."""
        return self._busy()

    def running_jobs(self) -> list[dict]:
        return self._running()

    def busy_arms(self) -> set[str]:
        """도는 작업이 잡아 둔 팔로워 (보정 id). 팔을 정하지 않은 작업은 모든 팔로워를 잡는다."""
        out: set[str] = set()
        for m in self._running():
            arms = m.get("arms")
            out |= set(self.follower_ids()) if arms is None else set(arms)
        return out

    def commanded_arms(self) -> set[str]:
        """도는 작업이 움직이라고 한 번이라도 명령한 팔 — "명령 중인 팔" (D-20).

        관절값이 아직 안 바뀌었어도 명령을 보내기 직전부터 들어간다 (JobArm).
        """
        out: set[str] = set()
        for m in self._running():
            out |= set(m.get("commanded") or ())
        return out

    @contextlib.contextmanager
    def hold_motion(self, why: str):
        """작업 · 원격조작이 없을 때만 잡는다 (잡았으면 True).

        잡은 동안은 작업 · 원격조작을 새로 시작하지 못하고, 카메라도 연결 · 해제하지 못한다.
        잠금을 쥔 채로 있지 않고 표시만 하므로 ■ 정지 · 정지 풀기는 막지 않는다.
        """
        with self.lock:
            free = not (self.motion_hold or self._busy() or any(self.teleop.values()))
            if free:
                self.motion_hold = why
        try:
            yield free
        finally:
            if free:
                with self.lock:
                    self.motion_hold = None

    def beat(self) -> None:
        """화면이 살아 있다는 표시. 도는 작업마다 소식 시각을 고친다."""
        now = time.time()
        self.last_beat = now
        for m in self._running():
            m["beat"] = now

    def start_job(
        self,
        label: str,
        work: Callable,
        pick: Callable | None = None,
        heartbeat_s: float | None = JOB_HEARTBEAT_S,
        on_lost: Callable | None = None,
        guard: Callable[[], str | None] | None = None,
        arms: Collection[str] | None = None,
    ) -> tuple[str, dict | None]:
        """Skill 실행을 별도 스레드에서 (v1 #180).

        - arms: 이 작업이 잡을 팔로워 (보정 id). 잡은 팔이 다른 작업과 겹치지 않으면 동시에 돈다
          (D-20). None 이면 모든 팔을 잡는다 (다른 작업이 하나라도 돌면 "BUSY", 예전과 같음).
          손 때문에 하나만 세운 팔(arm_stops)을 잡으려 하면 "ARM_STOPPED".
        - pick(): 쓸 팔을 고르는 함수. 자리 잡기와 같은 잠금 안에서 부른다
          (원격조작이 끼어들지 않게). {보정 id: 팔} 이면 arms 에 든 팔만 남기고, 움직이라는 명령을
          보낼 때 "명령 중인 팔"로 적히게 감싼다 (JobArm, commanded_arms()).
        - work(cancelled, picked) 의 결과는 "out", 예외는 "error", 끝나면 "done" = True.
        - heartbeat_s: beat() 가 이만큼 없으면 on_lost() (기본 stop_all) 로 팔을 세우고
          "lost" = True.
        - 정지 상태(estop)면 시작하지 않는다.
        - guard(): 시작 직전 마지막 확인 (예: 손 감지). 이유(str)를 돌려주면 "BLOCKED".
          자리 잡기와 같은 잠금 안에서 부르므로, 확인한 뒤 시작 전에 끼어든 틈이 없다.
        - 화면 소식이 끊겨 세울 때는 on_lost() 가 끝난 뒤에 "done" 이 된다
          (정지 결과 stop_failed 가 정해지기 전에 끝났다고 알리지 않게). 결과는
          "stop_failed" 에 붙고, LOST_STOP_WAIT_S 안에 안 끝나면 "stop_unknown" = True.
        """
        want = None if arms is None else frozenset(arms)
        with self.lock:
            run = self._running()
            if self.motion_hold or (want is None and run):
                return "BUSY", None
            if any(x.get("arms") is None or want & x["arms"] for x in run):
                return "BUSY", None
            if self.estop:
                return "ESTOP", None
            if want is not None and want & set(self.arm_stops):
                return "ARM_STOPPED", None
            now = time.time()
            m = {
                "label": label,
                "t0": now,
                "beat": now,
                "done": False,
                "res": None,
                "cancel": False,
                "quit": False,  # 앱을 끄는 중 — 걸음 사이에서도 선다 (JobArm)
                "lost": False,
                "out": None,
                "error": None,
                "ms": None,
                "stop_failed": None,
                "stop_unknown": False,
                "arms": want,
                "commanded": set(),
            }
            # 먼저 '작업 중' 으로 올린 뒤 guard 를 부른다. eyes() 는 손을 적은 다음 busy() 를
            # 보므로, guard 가 손을 못 봤으면 eyes() 는 busy 를 보고 팔을 세운다 (틈 없음).
            prev, self.motion = self.motion, m
            self.jobs = [*(x for x in self.jobs if not x["done"]), m]
            # start_block: 작업을 시킨 쪽과 상관없이 모든 작업을 막는 까닭 (보정이 크게 틀어짐)
            block = self.start_block
            if (guard is not None and guard()) or (block is not None and block()):
                self.motion = prev
                self.jobs = [x for x in self.jobs if x is not m]
                return "BLOCKED", None
            # 시작이 확정된 뒤에만 앞 작업이 세운 채 남은 팔을 푼다 — 거절된 작업이 풀면 안 된다
            # (Codex R1215-F8: guard · start_block 거절 뒤에도 풀려 원격조작 막기가 사라졌음)
            self._free_left_stopped(want)
            picked = pick() if pick is not None else None
            if isinstance(picked, dict):

                def mark(arm_id: str) -> Callable[[], None]:
                    def note() -> None:
                        m["commanded"].add(arm_id)
                        check = self.command_check
                        if check is not None:
                            check(arm_id)

                    return note

                picked = {
                    k: (v if v is None else JobArm(v, mark(k), lambda: bool(m.get("quit"))))
                    for k, v in picked.items()
                    if want is None or k in want
                }
        gate = threading.Lock()  # "done" 과 감시 스레드의 정지 시작 순서를 맞춘다
        quiet = threading.Event()  # 감시 스레드가 정지를 보내는 중이 아님
        quiet.set()

        def run() -> None:
            try:
                m["out"] = work(lambda: bool(m["cancel"]), picked)
            except Exception as e:  # 스레드 밖으로 못 나가므로 담아 둔다
                m["error"] = f"{type(e).__name__}: {e}"
            finally:
                out = m["out"]
                last = out[-1] if isinstance(out, list) and out else None
                m["res"] = "FAILED" if m["error"] else getattr(last, "status", "SUCCESS")
                if _stop_failed_in(out):
                    # Skill 이 세우며 보낸 정지가 실패 — 목표가 서보에 남았을 수 있다 → ■ 정지로
                    # 올려 모든 팔을 다시 세우고, 그 결과를 작업에 붙인다 (두뇌가 멀티탭 경고)
                    try:
                        m["stop_failed"] = dict(self.stop_all())
                    except Exception as e:  # 정지가 깨져도 작업은 끝내고 실패로 남긴다
                        m["stop_failed"] = {"?": f"{type(e).__name__}: {e}"}
                    m["res"] = "ESTOP"
                else:
                    with contextlib.suppress(Exception):  # 적기가 깨져도 작업은 끝낸다
                        self._note_left_stopped(picked, out, label)
                m["ms"] = int((time.time() - m["t0"]) * 1000)
                deadline = time.time() + LOST_STOP_WAIT_S
                while True:  # 감시 스레드가 정지를 보내는 중이면 끝날 때까지 기다린다
                    quiet.wait(max(0.0, deadline - time.time()))
                    with gate:
                        if quiet.is_set() or time.time() >= deadline:
                            # 기다려도 정지가 끝나지 않았으면 결과를 모른다고 남긴다
                            m["stop_unknown"] = not quiet.is_set()
                            m["done"] = True
                            break

        def watch() -> None:
            while not m["done"]:
                if time.time() - m["beat"] > heartbeat_s:
                    with gate:
                        if m["done"]:
                            return
                        m["cancel"] = m["lost"] = True
                        quiet.clear()
                    try:
                        r = (on_lost or self.stop_all)()
                        # 작업에 정지 결과를 붙여 둔다 (끝난 뒤 정지를 풀어도 지워지지 않게)
                        m["stop_failed"] = dict(r if isinstance(r, dict) else self.stop_failed)
                    finally:
                        quiet.set()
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
            if self.closed:
                return Done(False, "프로그램을 끄는 중이라 연결하지 않습니다")
            if self.motion_hold and slot != "gesture":
                return Done(False, self.motion_hold)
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
            if self.motion_hold and slot != "gesture":
                return Done(False, self.motion_hold)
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
        seq0 = self.stop_seq  # 연결하는 사이 ■ 정지가 눌렸으면 남은 팔은 열지 않는다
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
            if self.closed or self.estop or self.stop_seq != seq0:
                why = "프로그램을 끄는 중" if self.closed else "■ 정지가 눌림"
                out.append({"slot": slot, "name": name, "ok": False, "msg": f"{why} — 연결 안 함"})
                continue
            cfg = self.robot_default(slot)
            port = rb.pick_port(ports, cfg.get("port"), cfg.get("serial"))
            if port is None:
                why = port_err or f"포트를 못 찾음 (시리얼 {cfg.get('serial') or '없음'})"
                out.append({"slot": slot, "name": name, "ok": False, "msg": why})
                continue
            r = self.connect_arm(slot, port, cfg.get("id"), stop_seq=seq0)
            out.append({"slot": slot, "name": name, "ok": r.ok, "msg": f"{port} · {r.msg}"})
        out.extend(self._connect_all_cams())
        return out

    def connect_one_arm(self, slot: str) -> Done:
        """팔 하나를 설정(config/devices.yaml 의 포트 · 시리얼)대로 연결한다 (설정 탭 연결 스위치).

        포트를 못 찾으면 이유를 돌려준다. 이미 연결돼 있으면 건드리지 않는다.
        """
        if slot not in ARM_SLOTS:
            return Done(False, f"모르는 팔 자리: {slot}")
        if self.arm(slot) is not None:
            return Done(True, "이미 연결됨")
        try:
            ports = list(self.find_ports())
        except Exception as e:
            return Done(False, f"포트 찾기 실패: {type(e).__name__}: {e}")
        cfg = self.robot_default(slot)
        port = rb.pick_port(ports, cfg.get("port"), cfg.get("serial"))
        if port is None:
            return Done(False, f"포트를 못 찾음 (시리얼 {cfg.get('serial') or '없음'})")
        return self.connect_arm(slot, port, cfg.get("id"))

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

                locs = list((self.usb_locations or ul.list_cameras)())
                # 위치 목록이 있으면 그 번호를 그대로 쓴다. 번호마다 열어 보면 (list_usb_cameras)
                # bridge 가 쓰는 HP60C 의 USB 영상 (ASJ) 까지 건드려, 손목 자리에 위 카메라가
                # 열리고 손목 화면이 1장 뒤 멈췄다 (12/15 세 번). 목록이 비면 예전처럼 열어 본다.
                usb_found = (
                    [c.index for c in locs]
                    if locs
                    else list((self.usb_cameras or cm.list_usb_cameras)())
                )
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
            if r.ok and slot in WRIST_SLOTS and not self._streaming(slot):
                r = self.connect_cam(slot, src)  # 한 번 더 열어 본다
                if r.ok and not self._streaming(slot):
                    self._drop_cam_locked(slot)
                    r = Done(False, f"화면이 {FRESH_WAIT_S:.0f}초 동안 새로 오지 않음 (멈춤)")
            out.append({"slot": slot, "name": name, "ok": r.ok, "msg": f"{src} · {r.msg}"})
        return out

    def _streaming(self, slot: str, wait_s: float | None = None) -> bool:
        """연결한 카메라가 새 화면을 계속 보내나 (시각이 두 번 바뀜). 손목 맞추기는 멈춘 뒤 찍힌
        새 사진이 있어야 해서, 1장 뒤 멈춘 카메라를 연결됨으로 두면 집기 전에 멈춘다 (12/15)."""
        end = time.monotonic() + (FRESH_WAIT_S if wait_s is None else wait_s)
        last, seen = self.frame_time(slot), 0
        while time.monotonic() < end:
            t = self.frame_time(slot)
            if t and t != last:
                seen, last = seen + 1, t
                if seen >= 2:
                    return True
            time.sleep(0.05)
        return False

    def _drop_cam_locked(self, slot: str) -> None:
        with self.lock:
            self._drop_cam(slot)

    def disconnect_all(self) -> list[dict]:
        """모든 팔 · 카메라 연결을 끊는다.

        토크는 유지한다 (팔이 떨어지지 않게). 작업 중이면 하지 않는다.
        """
        with self.lock:
            why = "작업 중입니다" if self._busy() else self.motion_hold
            if why:
                return [{"slot": "-", "name": "모두 끊기", "ok": False, "msg": why}]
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
            "busy_arms": sorted(self.busy_arms()),
            "arm_stops": dict(self.arm_stops),
            "left_stopped": dict(self.left_stopped),
            "arm_holds": dict(self.arm_holds),
            "estop": self.estop,
        }

    def begin_close(self) -> None:
        """끄기 시작 (서버 begin_close): 이 뒤로는 장치를 새로 열지 않는다. 닫기는 close()."""
        self.closed = True

    def close(self) -> None:
        """프로그램을 끌 때: 일꾼을 세우고 장치를 닫는다 (토크는 유지).

        먼저 closed 를 켠다 — 켤 때 다 연결(다른 스레드)이 아직 돌아도 닫은 뒤 장치를 새로 열지
        않는다 (잠금 안에서 열던 장치는 아래 잠금을 기다렸다가 같이 닫힌다).
        """
        self.closed = True
        for w in list(self.teleop_workers.values()):
            w.stop()
        self.teleop.clear()
        with self.lock:
            for slot in list(self.arms):
                self._drop_arm(slot)
            for slot in list(self.cams):
                self._drop_cam(slot)
        if self.motion_log is not None:  # 마지막 정지 · 이동 끝 기록까지 파일로 (Codex R-NEW)
            with contextlib.suppress(Exception):
                self.motion_log.flush()
