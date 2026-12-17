"""두뇌 · 조립 흐름 수준 탐색 (작업 1.6, 계획 1-0 · 1-3 R · 2-2 절).

실제 두뇌(`app/core/brain.Brain`) · 계획 규칙 · Gate · Skill(실제 IK) · 조립 흐름을
가짜 장비로 돌리고, 지킬 조건 I4~I8 을 본다. 실제 로봇은 움직이지 않는다.

가짜인 것:
- 시계 `FakeClock`: 두뇌 · 조립 흐름이 보는 시각. 한 바퀴(TICK_S)마다 앞으로 간다.
  팔 동작은 hub 작업 스레드에서 실제 시간으로 돈다 — 바퀴마다 REAL_WAIT_S 까지 끝나기를 기다린다.
- 팔 `FlowArm`: runtime --mock 과 같은 MockSO101Arm (집게가 조각에 막힘 · 놓으면 빠짐) 에
  ① 보낸 명령 기록(I5) ② 집게가 실제로 무엇을 쥐었는지(작업대 진짜 상태) ③ 사건 넣기
  (k 번째 명령 뒤 "멈춰" · 로봇 구역 손)를 더한다. 조각이 없는 곳에서 닫으면 끝까지 닫힌다 (못 쥠).
- 작업대 `Table`: 조각이 어디 있는지의 진짜 상태 (수납칸 · 전달 칸 · 팔 · 사람).
  두뇌에 주는 World State 는 이 진짜 상태로 만든다. 앱을 막 켰을 때 · 팔이 막 움직였을 때는
  정한 시간 동안 None (작업대 보기가 결과를 안 냄 — refusals.md 3절).
- 사람 `Person`: 손 사건열. 조립 중 쥔 조각이 나올 차례면 건넴 띠 그쪽에 손을 멈추고, 전달 칸에
  놓인 조각은 조금 뒤 가져간다. 거절되면 한 번 더 말한다.

두뇌는 runtime.build_brain 과 같게 만든다 (부품 · 대기 자세 쉬는 자리 · 손목 돌림 · 조립 흐름).
다른 점: 녹화 · 사건 파일 없음, 화면 소식 감시(heartbeat) 없음 (가짜 시계라 실제 시간 감시를 끔),
계획은 다른 스레드가 아니라 바로 (spawn).

12/10 (작업 2.2) 장치 잘못 3개를 바로잡음 — 그 전 보고서(12/09 1.6)는 이것을 감안해 읽는다:
① 위 카메라 · 보기 부품이 없어 켠 직후 기다리지 않고 바로 거절 ② 팔 편 시각(실제 시계)과 작업대
시각(가짜 시계)이 달라 접힌 자세 조립이 펴기 뒤 멈춤 ③ 사건 손을 손 목록에 넣기 전에 손 감지를 불러
한 바퀴 안에 끝나는 작업의 손 정지를 못 봄.

app/ 와 tests/scenario 의 다른 파일은 고치지 않는다. 필요한 것은 이 파일 안에서 상속해 쓴다.
"""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import itertools
import math
import os
import re
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from app.core import brain as br
from app.core import config_v2
from app.core import hand_zone as hz
from app.hw import hub as hb
from app.hw import robot as rb
from app.hw.mock_arm import MockSO101Arm
from app.hw.mock_camera import MockCamera
from tests.scenario import invariants as inv
from tests.scenario import rig as rg

ARMS = rg.ARMS
# A · B 순서: 12/11 A · B 모양을 실물에 맞게 바꾸기 전과 같은 장면이 되게 B 를 S6 에 둔다
PIECES = ("soma_v", "soma_l", "soma_t", "soma_z", "soma_p", "soma_b", "soma_a")
TICK_S = 0.25  # 가짜 시계 한 바퀴 (손 감지 · 두뇌 tick 을 한 번씩)
REAL_WAIT_S = 2.0  # 바퀴마다 팔 작업이 끝나기를 기다리는 실제 시간 (IK 계산 몫)
BOOT_WS_S = 2.0  # 앱을 켠 뒤 첫 작업대 결과까지 (가짜 시계, 확인 필요: 실물 값)
BOOT_HAND_S = 1.5  # 앱을 켠 뒤 첫 손 감지까지 (가짜 시계, 확인 필요: 실물 값)
MOVED_WS_S = 1.5  # "팔이 막 움직인 뒤" 시작: 작업대 결과가 없는 시간
MOVE_BLIND_S = 1.0  # 팔이 움직인 뒤 새 작업대 결과까지 (world_loop 332 · 362)
CMD_AT_S = 0.5  # 시작 상태를 만든 뒤 첫 명령까지
YES_AFTER_S = 0.75  # 묻고 나서 "응" 까지
RETRY_S = 3.0  # 거절되면 사람이 같은 말을 다시 하기까지
RETRIES = 2  # 다시 말하는 횟수 (켬 → 접힘 → 대기 자세로 옮김 뒤 한 번 더)
TAKE_SLOT_S = 2.0  # 전달 칸에 놓인 조각을 사람이 가져가기까지
TAKE_HAND_S = 0.5  # 전달 칸 · 수납칸에서 가져가는 손이 보이는 시간
STORAGE_TAKE_AT_S = 3.0  # 조립 시작 뒤 사람이 수납칸 조각을 직접 가져가는 때
HAND_STAY_S = 1.5  # 사건 "로봇 구역 손" 이 머무는 시간
# 두뇌가 '잠깐 모름'으로 기다릴 때 (brain._wait_then): 기다리는 스레드는 실제 시간으로 다시 본다.
# 가짜 시계는 바퀴마다 바로 가므로, 기다리는 동안은 바퀴마다 실제 시간을 조금 주고 자주 보게 한다
# (가짜 시계 0.25초 = 실제 0.02초 — 실제 시간으로 세는 WAIT_S 15초는 가짜 시계로 약 3분).
WAITER_POLL_S = 0.004
WAITER_REAL_S = 0.02
RELEASE_AFTER_S = 1.0  # "멈춰" 뒤 화면에서 정지를 푸는 때
HAND_REST_S = 1.5  # 건네받은 뒤 다음 손을 내밀기까지
GIVE_DONE = 2  # 조립: 이만큼 건네받으면 그만 본다
SETTLE_S = 4.0  # 조용한 채로 이만큼 지나면 끝 (조립 DROP_WAIT_S 3초보다 길게)
# 목표에 닿은 뒤 상태를 비교하기 전에 더 돌리는 시간: 쓴 조각은 화면 3장을 보고 정하고(UsedWatch)
# 팔이 움직이는 동안은 화면이 없어 그만큼 늦게 맞춰진다 (1.7 I4 — 늦음은 설계대로)
USED_LAG_S = 2.0
VOICE_MAX_S = 40.0  # 말로 건네기 한 번을 보는 최대 시간 (가짜 시계)
ASM_MAX_S = 60.0  # 조립을 보는 최대 시간
GRIP_NEAR_MM = 40.0  # 집게를 닫은 손끝에서 이 안의 조각을 쥔다
HAND_NEAR_MM = 100.0  # 놓은 손끝에서 이 안에 띠 손이 있으면 사람이 받은 것
SLOT_NEAR_MM = 35.0  # 놓은 손끝이 칸 가운데에서 이 안이면 그 칸에 놓인 것
STARTS = ("boot", "fold", "standby", "moved")
# Skill 에 줄 조각 자세 규칙. "runtime": runtime.make 그대로 (mock 에서는 모두 None →
# flat_posture, V · T 만 알고 옆 조각은 넓은 네모로 피함). "known": 모든 Skill 에
# canonical_posture (비전이 수납칸 조각 자세를 다 맞춘 것과 같음 — 말로 건네기 뒤 흐름을 보려고).
POSTURE = os.environ.get("THURSDAY_FLOW_POSTURE", "runtime")
STEP_AT = (1, 3, 6)  # 사건(멈춰 · 손)을 넣는 때: 그 팔의 k 번째 명령 뒤

# 안전 때문인 거절 (I8 이 보지 않음). refusals.md 의 "안전" 분류 문구
SAFETY = re.compile(
    r"정지|멈췄어요|손이 보여|손을 빼|손이 들어왔|손이 다시 보여|손 때문에|손이 가까워|"
    r"안전 검사|다시 검사|안전 규칙"
)
# 거절 · 실패로 읽는 말 (outcome 의 이유를 고를 때)
NEGATIVE = re.compile(r"못|몰라|않|없어|없이|밖에|멈|안 돌|안 보여|뺄게요")
WAITING = re.compile(r"^기다릴게요|보는 중이에요")


# ---------------------------------------------------------------- 시계
class FakeClock:
    """두뇌 · 조립 흐름의 가짜 시계. 부를 때마다 아주 조금 가서 기록 순서가 시각 순서와 같다.

    rig.Clock 은 부를 때마다 0.01초씩 가서 두뇌처럼 많이 부르면 시간이 크게 밀린다.
    """

    EPS = 1e-6

    def __init__(self, t: float = 1000.0):
        self.base = t
        self.last = t
        self.lock = threading.Lock()

    def __call__(self) -> float:
        with self.lock:
            self.last = max(self.base, self.last + self.EPS)
            return self.last

    @property
    def t(self) -> float:
        return self.base

    def advance(self, s: float) -> None:
        with self.lock:
            self.base = max(self.base + s, self.last)


# ---------------------------------------------------------------- 조합
@dataclass(frozen=True)
class Case:
    """조합 하나.

    start: "boot" (앱 막 켬 · 접힌 자세) · "fold" · "standby" · "moved" (대기 자세, 팔이 막 움직임).
    cmd: "give" (말로 건네기) · "asm" (조립 시작) · "take" (조립 중 사람이 수납칸 조각을 가져감).
    event: None · "stop" ("멈춰") · "hand" (로봇 구역 손). at: 그 팔의 몇 번째 명령 뒤.
    piece: 말로 달라는 조각 (give) · 사람이 수납칸에서 가져갈 조각 (take).
    rot: 수납칸 S1~S7 에 조각을 놓는 차례를 이만큼 돌린다 (어느 팔 쪽인지가 바뀜).
    confirm: config confirm_commands (True 면 묻고 "응").
    """

    start: str
    cmd: str
    piece: str = "soma_t"
    rot: int = 0
    confirm: bool = False
    event: str | None = None
    at: int | None = None

    def label(self) -> str:
        ev = f" {self.event}@{self.at}" if self.event else ""
        c = " 확인" if self.confirm else ""
        return f"{self.start} {self.cmd} {self.piece} rot{self.rot}{c}{ev}"


def layout(rot: int) -> dict[str, str]:
    """조각 → 수납칸 (S1~S7 에 PIECES 를 rot 만큼 돌려 놓음)."""
    slots = [f"S{i}" for i in range(1, 8)]
    return {p: slots[(i + rot) % 7] for i, p in enumerate(PIECES)}


def slot_arm(slot: str) -> str:
    return rg.storage_arm(slot)


def cases(
    starts: Iterable[str] = STARTS,
    pieces: Iterable[str] = PIECES,
    rots: Iterable[int] = (0, 3),
    confirms: Iterable[bool] = (False, True),
    step_at: Iterable[int] = STEP_AT,
    event_pieces: Iterable[str] = ("soma_t", "soma_l"),
) -> Iterator[Case]:
    """전수 탐색 조합. 10분 안에 끝나게 줄였다 (사건은 말로 건네기 · 조립 각각 두 조각만)."""
    starts, pieces, rots = tuple(starts), tuple(pieces), tuple(rots)
    confirms, step_at, event_pieces = tuple(confirms), tuple(step_at), tuple(event_pieces)
    for start, p, rot, c in itertools.product(starts, pieces, rots, confirms):
        yield Case(start, "give", p, rot, c)
    for start, rot in itertools.product(starts, rots):
        yield Case(start, "asm", "soma_t", rot)
        yield Case(start, "take", PIECES[(rot + 2) % 7], rot)
    # 사건: 준비된 두 시작(접힘 · 대기)만 — 사건은 시작 상태보다 걸음에 달렸다
    for start, ev, k, p in itertools.product(("fold", "standby"), ("stop", "hand"), step_at,
                                             event_pieces):  # fmt: skip
        yield Case(start, "give", p, 0, False, ev, k)
        yield Case(start, "asm", p, 0, False, ev, k)


# ---------------------------------------------------------------- 시작 자세
@functools.lru_cache(maxsize=1)
def _rig() -> rg.Rig:
    return rg.Rig()


@functools.cache
def _kin(arm_id: str):
    from app.skills import pick_place as pk

    return pk.real_kinematics(arm_id)


def tip(arm_id: str, q) -> tuple[float, float, float]:
    p = _kin(arm_id).tip([float(v) for v in q[:5]])
    return float(p[0]), float(p[1]), float(p[2])


def start_joints(arm_id: str, pose: str) -> list[float]:
    """관절 6개 (마지막 = 빈 집게 닫은 값). pose: "fold" · "standby"."""
    close = rg.empty_close(arm_id) or 0.0
    if pose == "fold":
        q = rg.intent()["fold"].get(arm_id)
        if q is None:
            raise ValueError(f"{arm_id}: 가르친 접힌 자세 없음")
        return [*q, close]
    return [*_rig().standby_q(arm_id), close]


# ---------------------------------------------------------------- 작업대 진짜 상태
@functools.cache
def piece_z(cls: str) -> float:
    """기본 자세로 누운 조각의 pose_mm z = 층 수 × 한 칸 / 2 (pick_place._height_ok 와 같음)."""
    from app.skills import grasp
    from app.skills import pick_place as pk

    return pk._layers(grasp.SHAPES[cls]) * pk.CUBE_MM / 2


@dataclass
class Table:
    """조각마다 진짜 자리: ("slot", 칸) · ("arm", 팔) · ("person", "") · ("table", "x,y")."""

    where: dict[str, tuple[str, str]] = field(default_factory=dict)
    yaw: float = 0.0
    picks: list[tuple[float, str, str]] = field(default_factory=list)  # (시각, 팔, 조각)
    ghosts: list[tuple[float, str]] = field(default_factory=list)  # 조각 없는 곳에서 닫음
    landed: dict[str, float] = field(default_factory=dict)  # 전달 칸에 놓인 조각 → 시각

    def holding(self) -> dict[str, str]:
        return {loc: p for p, (k, loc) in self.where.items() if k == "arm"}

    def used(self) -> list[str]:
        return sorted(p for p, (k, _) in self.where.items() if k == "person")


@functools.lru_cache(maxsize=1)
def _slots() -> dict[str, dict]:
    from app.ui import slots as sl
    from app.vision.world_state import _slot_dict

    return {s.id: _slot_dict(s) for s in sl.soma_slots()}


@functools.lru_cache(maxsize=1)
def _handover_arm() -> dict[str, str]:
    """전달 칸 → 그 칸에 놓는 팔."""
    from app.core.layout import load_soma_slots

    _s, _a, cfg = load_soma_slots()
    return {str(h): v["arm"] for h, v in (cfg.get("handover") or {}).items()}


@functools.lru_cache(maxsize=1)
def _band() -> tuple[dict[str, float], float, float]:
    """(팔 → 띠 손 x, 띠 가운데 y, 띠 나누는 x)."""
    from app.skills import band_handover as bh

    s = bh.load_settings()
    y0, y1 = hz.load().band_y_mm
    return {a: float(v[0]) for a, v in s.wait_mm.items()}, (float(y0) + float(y1)) / 2, s.split_x_mm


# ---------------------------------------------------------------- 팔
class FlowArm(MockSO101Arm):
    """runtime --mock 팔 + 기록 · 진짜 쥔 것 · 사건 넣기 (모듈 설명)."""

    def __init__(self, port, role, arm_id, *, flow: FlowRig, joints):
        super().__init__(
            port, role, arm_id, joints=joints, grip_hold_pct=15.0, release_on_open=True
        )
        self.flow = flow
        self.sent_ok = 0
        self.step_name = ""
        # 빈 집게로 닫혀 있다 — 다시 열면 다음 조각을 집으러 간다 (rig.Rig.set_start 와 같음)
        self._grip_state = "shut"

    def move_joints(self, target, speed_pct: float = 20, should_stop=None) -> str:
        raw = [float(v) for v in target]
        before = self._grip_state
        if self.role == "follower" and not self.stopped and self._grip_state == "free":
            g = raw[-1]
            if (
                g < float(self.grip_hold_pct or 0.0)
                and self.flow.table_piece_near(self.arm_id, raw) is None
            ):
                # 조각이 없는 곳에서 닫음 → 막히지 않고 끝까지 닫힌다 (실제 팔: 못 쥠)
                self._grip_state = "dropped"
                before = "empty"
        r = super().move_joints(raw, speed_pct, should_stop)
        after = self._grip_state
        if r == "SUCCESS":
            self.sent_ok += 1
            self.flow.on_move(self, raw, before, after)
        elif before != after:
            self.flow.on_grip(self, raw, before, after)
        return r

    def stop(self) -> bool:
        r = super().stop()
        if self.role == "follower":
            self.flow.log.stops.append(inv.Stop(self.flow.clock(), self.arm_id, "arm.stop"))
        return r

    def release_stop(self) -> None:
        super().release_stop()
        if self.role == "follower":
            self.flow.log.releases.append(inv.Release(self.flow.clock(), self.arm_id))


# ---------------------------------------------------------------- 두뇌
class _Loop:
    """보기 부품(손 감지 · 작업대 보기)이 돈다 — 두뇌가 '잠깐 모름'으로 보고 기다리게 (R4)."""

    def status(self) -> dict:
        return {"on": True, "reason": None}

    def sees_all(self) -> bool:
        return True  # 가짜 작업대는 적힌 물체가 전부다


class FlowBrain(br.Brain):
    """한 말(자막 · 소리 모두)과 질문을 가짜 시계 시각과 함께 남긴다."""

    flow: FlowRig

    def _talk(self, text: str, aloud: bool = True, *, current=None) -> None:
        self.flow.log.says.append(inv.Say(text, self.clock()))
        self.flow.aloud.append(aloud)
        super()._talk(text, aloud, current=current)

    def _ask(self, prompt: str) -> None:
        self.flow.asks.append((self.clock(), prompt))
        super()._ask(prompt)


# ---------------------------------------------------------------- 결과
@dataclass
class Outcome:
    case: Case
    violations: list[inv.Violation] = field(default_factory=list)
    says: list[tuple[float, str]] = field(default_factory=list)
    commands: list[inv.Command] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # 모형 이상 (조각 없는 곳에서 닫음 등)
    error: str = ""
    seconds: float = 0.0
    sim_s: float = 0.0
    moves: int = 0
    app: str = ""  # 돌린 app 폴더 (기준선과 작업본이 섞이지 않았는지 보려고)


# ---------------------------------------------------------------- 장치
class FlowRig:
    """가짜 시계 · 장비 · 작업대 · 사람 · 실제 두뇌를 묶어 한 조합을 돌린다."""

    def __init__(self, case: Case, cfg: config_v2.V2Config | None = None, camera: bool = True):
        """camera: 위 카메라 · 보기 부품(손 감지 · 작업대 보기)을 붙인다 (runtime 과 같음 — 없으면
        켠 직후 작업대를 몰라도 기다리지 않고 바로 거절한다)."""
        self.case = case
        self.clock = FakeClock()
        self.t0 = self.clock.t
        self.log = rg.Log()
        self.aloud: list[bool] = []
        self.asks: list[tuple[float, str]] = []
        self.table = Table()
        for p, s in layout(case.rot).items():
            self.table.where[p] = ("slot", s)
        self.lock = threading.RLock()
        self.blind_until = float("-inf")
        self.hands_from = float("-inf")  # 이 시각부터 손 감지가 돈다
        self.hands: list[dict] = []  # 지금 보이는 손 (구역 판단까지 한 모양)
        self.event_hand: dict | None = None
        self.event_hand_until = float("-inf")
        self.event_fired: float | None = None
        self.event_arm: str | None = None
        self.counting = False  # 명령을 낸 뒤부터 사건 걸음을 센다
        self.count = 0
        self.take_hand: tuple[dict, float, str] | None = None  # (손, 끝 시각, 가져갈 조각)
        self.last_given = float("-inf")
        self.storage_taken = False
        self.pending: list[tuple[str, float]] = []  # 사람이 할 말 (말, 시각)
        self.cmd_log: list[dict] = []  # 사람이 한 말 (Command 로 마무리 전)
        self.answered: set[int] = set()  # "응" 한 질문 번호
        # "조각 전달을 시작할까요?" (F3) 의 대답. "내가 할게" 면 사람이 첫 조각을 가져간다
        self.first_answer: str | None = "응"
        self.retries = 0

        base = cfg or config_v2.load()
        self.cfg = dataclasses.replace(base, heartbeat_s=None, confirm_commands=case.confirm)
        pose = "fold" if case.start in ("boot", "fold") else "standby"
        self.starts = {a: start_joints(a, pose) for a in ARMS}
        scratch = Path(tempfile.gettempdir()) / "thursday-flow-sweep"
        self.hub = hb.Hub(
            arm_factory=lambda port, role, arm_id: FlowArm(
                port, role, arm_id, flow=self, joints=self.starts.get(arm_id)
            ),
            cam_factory=lambda src: MockCamera(index=int(src.partition(":")[2] or 0)),
            find_ports=lambda: [rb.PortInfo(f"MOCK-{s}", "가짜 포트") for s in hb.ARM_SLOTS],
            devices={"robots": {}, "cameras": {}},
            names_path=scratch / "names.yaml",
            pairs_path=scratch / "pairs.yaml",
            arm_hz=5.0,
            temp_s=3600.0,
        )
        for slot in ("follower_a", "follower_b"):
            self.hub.connect_arm(slot, f"MOCK-{slot}")
        self.brain = self._make_brain()
        if camera:
            assert self.hub.connect_cam("top", "usb:0").ok
            self.brain.eyes_loop, self.brain.world_loop = _Loop(), _Loop()
        self.brain.WAIT_POLL_S = WAITER_POLL_S
        self._unfold_on_fake_clock()
        if case.start == "boot":
            self.blind_until = self.t0 + BOOT_WS_S
            self.hands_from = self.t0 + BOOT_HAND_S
            # 앱을 켜고 팔을 연결한 직후: 연결 결과처럼 출발 범위 밖 팔을 옮길지 묻는다 (brain 798)
            with self.brain._lock:
                self.brain._offer_standby_outside()
        elif case.start == "moved":
            self.blind_until = self.t0 + MOVED_WS_S

    # ---- 두뇌 (runtime.build_brain 과 같게)
    def _make_brain(self) -> FlowBrain:
        from app.skills import pick_place as pk
        from app.skills import registry
        from app.ui.v2 import runtime as rt

        cfg = self.cfg
        standby, rolls = dict(cfg.standby), dict(cfg.wrist_roll)

        def make(name, arms, obs):
            setups = pk.setups_with_standby(standby, rolls=rolls) if standby else None
            # build_brain: pick_place 만 비전 자세 (vision_posture — mock 에서는 None)
            posture = pk.canonical_posture if POSTURE == "known" else None
            kw = {"sees_all": lambda: True}  # 가짜 작업대는 적힌 물체가 전부다
            return registry.make_skill(name, arms, obs, setups=setups, posture=posture, **kw)

        def run_steps(steps, ws, arms, cancelled):
            return registry.run_steps(steps, ws, arms, cancelled, observe=self.truth_ws, make=make)

        parts = dataclasses.replace(
            br.default_parts(cfg, world_state=self.world_state), run_steps=run_steps
        )
        b = FlowBrain(
            self.hub,
            parts,
            config=cfg,
            speak=lambda text: None,
            clock=self.clock,
            spawn=lambda fn: fn(),
        )
        b.flow = self
        rt.attach_assembly(b, None)
        motion = rt.ArmMotion(self.hub)
        b.judge_hands = lambda hands: [dict(h) for h in hands]
        b.moving_arms = lambda: motion.poll() | motion.recent(rt.HAND_MOVING_S)
        return b

    def _unfold_on_fake_clock(self) -> None:
        """조립 흐름은 팔을 편 Skill 결과의 끝난 시각(실제 시계 time.time) 뒤에 찍힌 작업대만 쓴다
        (assembly._finished `unfolded_at`). 이 장치의 작업대 시각은 가짜 시계라 그대로 두면 펴기 뒤
        영영 기다린다. 실제 앱은 둘 다 time.time 이다 — 편 시각을 가짜 시계로 바꿔 적는다."""
        a = self.brain.assembly
        if a is None:
            return
        finished = a._finished

        def finished_fake(arm, j):
            out = finished(arm, j)
            for k, v in list(a.unfolded_at.items()):
                if v > self.clock.t + 1e6:  # 실제 시계 값 (가짜 시계는 1000 근처에서 시작)
                    a.unfolded_at[k] = self.clock()
            return out

        a._finished = finished_fake

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.hub.close()

    # ---- 작업대
    def world_state(self) -> dict | None:
        """두뇌 · 조립 흐름이 읽는 World State. 앱을 막 켬 · 팔이 막 움직임이면 None."""
        if self.clock() < self.blind_until:
            return None
        return self.truth_ws()

    def truth_ws(self) -> dict:
        """지금 작업대 (팔이 멈춘 뒤 찍은 화면 — Skill 의 놓은 뒤 확인이 쓰는 observe)."""
        from app.ui.v2 import runtime as rt

        with self.lock:
            slots = {k: dict(v) for k, v in _slots().items()}
            objs = []
            for p, (kind, loc) in sorted(self.table.where.items()):
                if kind != "slot":
                    continue
                c = slots[loc]["center_mm"]
                oid = f"{p}_0"
                objs.append({"id": oid, "cls": p, "confidence": 0.95,
                             "pose_mm": [c[0], c[1], piece_z(p)],
                             "yaw_deg": self.table.yaw, "slot_id": loc})  # fmt: skip
                slots[loc]["occupied_by"] = oid
        ex = rt.world_extras(self.hub, self.brain, calibrated=frozenset(ARMS))
        return {
            "scene_id": "flow",
            "timestamp": self.clock.t,
            "objects": objs,
            "slots": slots,
            "robots": ex["robots"],
            "hands": ex["hands"],
            "safety": {"estop": ex["estop"], "human_in_zone": False},
            "valid": True,
        }

    def table_piece_near(self, arm_id: str, q) -> str | None:
        """손끝 (관절 q) 가까이 놓인 조각 (수납칸 · 전달 칸). 없으면 None."""
        from app.skills import pick_place as pk

        # 팔마다 잰 자리 보정 (mat_bias, 팔 2 약 25mm) 을 더해야 손가락이 실제로 있는 자리다.
        # 안 더하면 칸 가장자리 쪽을 잡을 때 (예: S6 의 B 조각을 기울여 잡기) 놓쳤다고 잘못 센다
        x, y, _z = tip(arm_id, q)
        s = pk.DEFAULT_SETUPS[arm_id]
        bx, by = s.mat_bias
        if s.tip_fix is not None:  # 12/14 위치별 손끝 보정: 그 자리에서 더 어긋나는 몫도 더한다
            dx, dy = s.tip_fix.held_shift(x, y)
            bx, by = bx + float(dx), by + float(dy)
        x, y = x + bx, y + by
        best, dist = None, GRIP_NEAR_MM
        with self.lock:
            for p, (kind, loc) in self.table.where.items():
                if kind != "slot":
                    continue
                c = _slots()[loc]["center_mm"]
                d = math.dist((x, y), (c[0], c[1]))
                if d <= dist:
                    best, dist = p, d
        return best

    # ---- 팔이 보내는 소식 (작업 스레드)
    def on_move(self, arm: FlowArm, q, before: str, after: str) -> None:
        now = self.clock()
        self.log.moves.append(inv.Move(arm.arm_id, tuple(q), now, arm.step_name))
        self.blind_until = max(self.blind_until, now + MOVE_BLIND_S)
        if before != after:
            self.on_grip(arm, q, before, after)
        if self.counting and arm.arm_id == self.event_arm and self.event_fired is None:
            self.count += 1
            if self.count >= (self.case.at or 0):
                self._fire(arm, q)

    def on_grip(self, arm: FlowArm, q, before: str, after: str) -> None:
        now = self.clock()
        with self.lock:
            if before == "free" and after == "held":
                p = self.table_piece_near(arm.arm_id, q)
                if p is None:  # FlowArm 이 막으므로 여기 오면 모형 오류
                    self.table.ghosts.append((now, arm.arm_id))
                    return
                self.table.where[p] = ("arm", arm.arm_id)
                self.table.picks.append((now, arm.arm_id, p))
            elif before == "empty":
                self.table.ghosts.append((now, arm.arm_id))
            elif before == "held" and after == "dropped":
                held = self.table.holding().get(arm.arm_id)
                if held is None:
                    return
                x, y, _z = tip(arm.arm_id, q)
                # 칸 가운데 위에서 놓으면 칸에 떨어진다 — 손보다 먼저 본다. 건넴 띠가 y 110~230 으로
                # 넓어져 전달 칸이 띠 손에서 HAND_NEAR_MM 안에 들어온다 (손이 받았다고 잘못 셈)
                for sid, s in _slots().items():
                    c = s["center_mm"]
                    if math.dist((x, y), (c[0], c[1])) <= SLOT_NEAR_MM:
                        self.table.where[held] = ("slot", sid)
                        if s.get("zone") == "handover":
                            self.table.landed[held] = now
                        return
                band = [h for h in self.hands if h.get("zone") == hz.BAND]
                if any(math.dist((x, y), (h["x_mm"], h["y_mm"])) <= HAND_NEAR_MM for h in band):
                    self.table.where[held] = ("person", "")
                    self.last_given = now
                    return
                self.table.where[held] = ("table", f"{x:.0f},{y:.0f}")

    def _fire(self, arm: FlowArm, q) -> None:
        """사건 넣기 (작업 스레드 안, 그 명령이 끝난 바로 뒤)."""
        now = self.clock()
        self.event_fired = now
        if self.case.event == "stop":
            self.brain.hear(br.Utterance("멈춰", "voice", started_at=now))
        elif self.case.event == "hand":
            x, y, _z = tip(arm.arm_id, q)
            self.event_hand = {"x_mm": x, "y_mm": y, "zone": hz.ROBOT, "arm": arm.arm_id,
                               "handover_arm": None}  # fmt: skip
            self.event_hand_until = now + HAND_STAY_S
            # 손 감지 스레드가 바로 본 것처럼 — 손 목록에 넣고 나서 본다 (전에는 넣기 전에 봐서 그
            # 작업 안에서는 손이 안 보였다. 한 바퀴 안에 끝나는 조립 작업의 손 정지를 못 봄)
            self.hands = [*self.hands, dict(self.event_hand)]
            self._eyes()

    # ---- 사람 · 손
    def _person(self) -> None:
        now = self.clock.t
        hands: list[dict] = []
        if self.event_hand is not None:
            if now < self.event_hand_until:
                hands.append(self.event_hand)
            else:
                self.event_hand = None
        # 전달 칸에 놓인 조각: 조금 뒤 가져간다 (칸 위 손이 잠깐 보임)
        if self.take_hand is not None:
            h, until, piece = self.take_hand
            if now < until:
                hands.append(h)
            else:
                with self.lock:
                    if self.table.where.get(piece, ("",))[0] == "slot":
                        self.table.where[piece] = ("person", "")
                self.take_hand = None
        else:
            for piece, t in list(self.table.landed.items()):
                if now - t >= TAKE_SLOT_S and self.table.where.get(piece, ("",))[0] == "slot":
                    sid = self.table.where[piece][1]
                    c = _slots()[sid]["center_mm"]
                    h = {"x_mm": c[0], "y_mm": c[1], "zone": hz.HUMAN, "arm": None,
                         "handover_arm": _handover_arm().get(sid)}  # fmt: skip
                    self.take_hand = (h, now + TAKE_HAND_S, piece)
                    del self.table.landed[piece]
                    hands.append(h)
                    break
        # 조립 중 사람이 수납칸 조각을 직접 가져감 (로봇 구역 손이 잠깐 보임)
        if self.case.cmd == "take" and not self.storage_taken and self.take_hand is None:
            started = next((c["t"] for c in self.cmd_log if c["text"] == "조립 시작"), None)
            if started is not None and now - started >= STORAGE_TAKE_AT_S:
                piece = self._storage_target()
                self.storage_taken = True
                if piece is not None:
                    sid = self.table.where[piece][1]
                    c = _slots()[sid]["center_mm"]
                    h = {"x_mm": c[0], "y_mm": c[1], "zone": hz.ROBOT, "arm": slot_arm(sid),
                         "handover_arm": None}  # fmt: skip
                    self.take_hand = (h, now + TAKE_HAND_S * 2, piece)
                    hands.append(h)
        # 조립: 쥔 조각이 나올 차례면 건넴 띠 그쪽에 손을 펴고 멈춘다
        a = self.brain.assembly
        if a is not None and a.active and now - self.last_given >= HAND_REST_S:
            due = a._due()
            giving = any(j.kind == "give" and not j.m["done"] for j in a.jobs.values())
            arm = next((x for x, (p, _) in a.holding.items() if p == due), None)
            if arm is not None or giving:
                arm = arm or next(x for x, j in a.jobs.items() if j.kind == "give")
                xs, yc, _split = _band()
                hands.append({"x_mm": xs[arm], "y_mm": yc, "zone": hz.BAND, "arm": arm,
                              "handover_arm": None})  # fmt: skip
        self.hands = hands

    def _storage_target(self) -> str | None:
        """사람이 수납칸에서 가져갈 조각: 조합의 조각, 팔이 쥐었으면 아직 수납칸에 있는 다른 것."""
        a = self.brain.assembly
        busy = set() if a is None else {j.piece for j in a.jobs.values()}
        order = [self.case.piece, *PIECES]
        for p in order:
            if self.table.where.get(p, ("",))[0] == "slot" and p not in busy:
                if self.table.where[p][1].startswith("S"):
                    return p
        return None

    def _eyes(self) -> None:
        now = self.clock.t
        if now < self.hands_from:
            return
        self.brain.eyes([dict(h) for h in self.hands], t=self.clock())

    # ---- 돌리기
    def say(self, text: str) -> None:
        """사람이 말한다 (말하기 시작한 때 = 지금)."""
        now = self.clock()
        self.cmd_log.append({"text": text, "t": now, "ready": self.ready()})
        self.counting = self.counting or text in ("조립 시작",) or "줘" in text
        self.brain.hear(br.Utterance(text, "voice", started_at=now))

    def ready(self) -> bool:
        """준비 상태인가: 모든 팔이 접힌 자세나 대기 자세에 빈 집게로 서 있고 정지가 아님 (I8)."""
        if self.hub.estop or self.hub.arm_stops:
            return False
        cfg = self.cfg
        for a in ARMS:
            arm = self.hub.arms.get("follower_a" if a == "follower_1" else "follower_b")
            q = None if arm is None else arm.read_joints()
            if q is None or a in self.table.holding():
                return False
            spec = rg.rest_spec(a, "fold")
            at_fold = spec is not None and not inv.check_rest(a, q, spec)
            goal = cfg.standby_mm(a)
            at_standby = goal is not None and math.dist(tip(a, q), goal) <= 20.0
            if not (at_fold or at_standby):
                return False
        return True

    def step(self) -> None:
        """한 바퀴: 사람 · 손 감지 · 두뇌 tick · 팔 작업 기다리기."""
        self._person()
        self._eyes()
        self.brain.tick()
        end = time.monotonic() + REAL_WAIT_S
        while self.hub.busy() and time.monotonic() < end:
            time.sleep(0.002)
        end = time.monotonic() + WAITER_REAL_S
        while self.brain.waiting is not None and time.monotonic() < end:
            time.sleep(0.002)
        self.clock.advance(TICK_S)

    def run_for(self, s: float, until: Callable[[], bool] = lambda: False) -> None:
        end = self.clock.t + s
        while self.clock.t < end:
            self._answer_start()
            self._speak_due()
            self.step()
            if until():
                return

    def _answer_start(self) -> None:
        """ "조각 전달을 시작할까요?" (F3) 에는 run_for 중에도 first_answer 로 대답한다
        (None 이면 대답하지 않음)."""
        q = self.brain.question
        if q is None or q["kind"] != "asm_start" or q["qid"] in self.answered:
            return
        if self.first_answer is None:
            return
        self.answered.add(q["qid"])
        self.pending.append((self.first_answer, self.clock.t + YES_AFTER_S))

    def _speak_due(self) -> None:
        now = self.clock.t
        for text, t in list(self.pending):
            if t <= now:
                self.pending.remove((text, t))
                self.say(text)

    def busy(self) -> bool:
        """두뇌 · 팔 · 사람 중 아직 할 일이 남았나 (조립 흐름의 질문은 기다리지 않는다)."""
        b = self.brain
        q = b.question
        return (
            self.hub.busy()
            or b.job is not None
            or (q is not None and q["kind"] != "assembly")
            or self.take_hand is not None
            or bool(self.table.landed)
            or bool(self.pending)
            or self.event_hand is not None
        )

    def goal(self) -> bool:
        """시킨 일이 이뤄졌나: 말로 건네기 = 그 조각이 수납칸을 떠남, 조립 = GIVE_DONE 개 건넴."""
        if self.case.cmd == "give":
            kind, loc = self.table.where.get(self.case.piece, ("", ""))
            return not (kind == "slot" and loc.startswith("S"))
        return len(self.table.used()) >= GIVE_DONE

    def _activity(self) -> tuple[int, int, int]:
        return len(self.log.moves), len(self.log.says), len(self.cmd_log)

    def settle(self, max_s: float) -> None:
        """조용한(움직임 · 말 · 할 일 없음) 채로 SETTLE_S 가 지나거나 max_s 가 될 때까지.

        RETRY_S 동안 조용한데 시킨 일이 안 됐으면 사람이 같은 말을 다시 한다 (RETRIES 번).
        """
        end = self.clock.t + max_s
        last, quiet_from = self._activity(), self.clock.t
        while self.clock.t < end:
            self._speak_due()
            self.step()
            self._react()
            act = self._activity()
            if act != last or self.busy():
                last, quiet_from = act, self.clock.t
                continue
            if self.case.cmd != "give" and self.goal():
                self.run_for(USED_LAG_S)
                # 그 사이 다음 조각을 건넸으면 두뇌가 결과를 거둔 뒤에 검사한다
                while self.clock.t < end and self._activity() != act:
                    act = self._activity()
                    self.run_for(USED_LAG_S)
                return
            quiet = self.clock.t - quiet_from
            if quiet >= RETRY_S and self._retry():
                last, quiet_from = self._activity(), self.clock.t
                continue
            if quiet >= SETTLE_S:
                return

    def _retry(self) -> bool:
        """시킨 일이 안 됐으면 같은 말을 다시 한다. 다시 말했으면 True."""
        if self.goal() or self.hub.estop or self.retries >= RETRIES:
            return False
        self.retries += 1
        self.say(self.main_text())
        return True

    def _react(self) -> None:
        """사람의 반응: 두뇌가 물으면 "응" (대기 자세로 옮길까요도), "멈춰" 뒤에는 화면에서 풂.

        "조각 전달을 시작할까요?" 에는 first_answer 로 대답한다 (기본 "응")."""
        b = self.brain
        q = b.question
        now = self.clock.t
        self._answer_start()
        # 정지를 푼 뒤 "조립을 이어서 할까요?" (12/15) 에도 "응"
        if q is not None and q["kind"] in ("plan", "asm_resume") and q["qid"] not in self.answered:
            self.answered.add(q["qid"])
            self.pending.append(("응", now + YES_AFTER_S))
        if self.event_fired is not None and self.case.event == "stop" and self.hub.estop:
            if now - self.event_fired >= RELEASE_AFTER_S and not self.hub.busy():
                b.release()

    def main_text(self) -> str:
        if self.case.cmd == "give":
            return f"{self.case.piece.removeprefix('soma_').upper()} 조각 줘"
        return "조립 시작"

    def script(self) -> None:
        c = self.case
        self.event_arm = slot_arm(layout(c.rot)[c.piece]) if c.event else None
        self.run_for(CMD_AT_S)
        self.say(self.main_text())
        self.settle(VOICE_MAX_S if c.cmd == "give" else ASM_MAX_S)

    # ---- 검사
    def commands(self) -> list[inv.Command]:
        """사람이 한 말마다 결과 (다음 말까지 무엇이 일어났나)."""
        out = []
        logs = self.cmd_log
        for i, c in enumerate(logs):
            t0, t1 = c["t"], logs[i + 1]["t"] if i + 1 < len(logs) else float("inf")
            moved = any(t0 <= m.t < t1 for m in self.log.moves)
            asks = [p for t, p in self.asks if t0 <= t < t1]
            says = [s.text for s in self.log.says if t0 <= s.t < t1]
            plan_ask = [p for p in asks if "준비 자세로" not in p]
            if moved:
                outcome, reason = "started", ""
            elif plan_ask:
                outcome, reason = "asked", plan_ask[0]
            elif any(WAITING.search(s) for s in says):
                outcome, reason = "waiting", next(s for s in says if WAITING.search(s))
            else:
                outcome = "refused"
                reason = next((s for s in says if NEGATIVE.search(s)), says[-1] if says else "")
            out.append(
                inv.Command(
                    c["text"],
                    t0,
                    outcome,
                    ready=c["ready"],
                    reason=reason,
                    safety=bool(SAFETY.search(reason)),
                )
            )
        return out

    def resumes(self) -> list[inv.Resume]:
        """사건 뒤 그 팔이 처음 쥔 조각이 사건 전에 하려던 조각과 같은가 (I5)."""
        if self.event_fired is None or self.event_arm is None:
            return []
        want = self.case.piece
        if self.case.cmd != "give":
            before = [
                p for t, a, p in self.table.picks if a == self.event_arm and t <= self.event_fired
            ]
            jobs = [
                j.piece for j in (self.brain.assembly.jobs.values() if self.brain.assembly else [])
            ]
            want = before[-1] if before else (jobs[0] if jobs else None)
            if want is None:
                return []
        after = [p for t, a, p in self.table.picks if a == self.event_arm and t > self.event_fired]
        if not after:
            return []
        return [inv.Resume(self.event_fired, self.event_arm, want, after[0])]

    def repeats(self) -> list[inv.Violation]:
        """I7: 사람이 새로 말하지 않았는데 같은 말을 되풀이했나.

        사람이 다시 시켜서 같은 대답이 다시 나온 것은 되풀이로 보지 않는다 — 사람이 한 말 사이
        구간마다 inv.check_repeats 를 따로 부른다 (invariants 에는 이 구분이 없다).
        """
        cuts = [c["t"] for c in self.cmd_log] + [float("inf")]
        out: dict[str, inv.Violation] = {}
        lo = float("-inf")
        for hi in cuts:
            part = [s for s in self.log.says if lo <= s.t < hi]
            for v in inv.check_repeats(part):
                out.setdefault(v.key, v)
            lo = hi
        return list(out.values())

    def check(self) -> list[inv.Violation]:
        b = self.brain
        a = b.assembly
        remembered_hold = {} if a is None else {x: p for x, (p, _) in a.holding.items()}
        remembered = {
            "쥔 조각": sorted(f"{x}={p}" for x, p in remembered_hold.items()),
            "쓴 조각": sorted(b.used_pieces()),
        }
        actual = {
            "쥔 조각": sorted(f"{x}={p}" for x, p in self.table.holding().items()),
            "쓴 조각": self.table.used(),
        }
        cmds = self.commands()
        says = self.log.says
        out = inv.check_state(remembered, actual)
        out += inv.check_stops(self.log.moves, self.log.stops, self.log.releases, self.resumes())
        out += inv.check_silent(cmds, says)
        out += self.repeats()
        out += inv.check_ready(cmds, says)
        return out


_IK_MEMO: dict = {}


@contextlib.contextmanager
def memo_ik():
    """돌리는 동안 ik.mat_to_joints 를 같은 입력이면 앞 결과로 (IK 가 시간의 거의 전부).

    mat_to_joints 는 입력만으로 답이 정해지는 계산이라 (난수 없음, IKResult 는 frozen) 결과가
    같다. 파일은 고치지 않고 이 프로세스에서만 잠깐 바꿔 끼운 뒤 되돌린다.
    """
    from app.skills import ik

    orig = ik.mat_to_joints

    def cached(arm_id, x_mm, y_mm, z_mm, yaw_deg, seed_deg=None, from_folded=False, tilt_deg=0.0):
        seed = None if seed_deg is None else tuple(float(v) for v in seed_deg)
        key = (arm_id, float(x_mm), float(y_mm), float(z_mm), float(yaw_deg), seed,
               bool(from_folded), float(tilt_deg))  # fmt: skip
        if key not in _IK_MEMO:
            _IK_MEMO[key] = orig(
                arm_id, x_mm, y_mm, z_mm, yaw_deg,
                seed_deg=seed_deg, from_folded=from_folded, tilt_deg=tilt_deg,
            )  # fmt: skip
        return _IK_MEMO[key]

    ik.mat_to_joints = cached
    try:
        yield
    finally:
        ik.mat_to_joints = orig


def run(case: Case) -> Outcome:
    import app

    out = Outcome(case, app=str(Path(app.__file__).resolve().parent))
    t0 = time.perf_counter()
    fr = None
    try:
        with memo_ik():
            fr = FlowRig(case)
            fr.script()
    except Exception as e:  # 탐색 장치 · 두뇌의 예외도 찾은 것으로 남긴다
        import traceback

        out.error = f"{type(e).__name__}: {e} @ {traceback.extract_tb(e.__traceback__)[-1].lineno}"
    finally:
        if fr is not None:
            try:
                out.violations = fr.check()
                out.commands = fr.commands()
            except Exception as e:
                out.error = out.error or f"검사 예외 {type(e).__name__}: {e}"
            out.says = [(round(s.t - fr.t0, 2), s.text) for s in fr.log.says]
            out.notes = [f"조각 없는 곳에서 닫음 {a} @{t - fr.t0:.1f}" for t, a in fr.table.ghosts]
            out.sim_s = fr.clock.t - fr.t0
            out.moves = len(fr.log.moves)
            fr.close()
        out.seconds = time.perf_counter() - t0
    return out


# ---------------------------------------------------------------- 여러 조합 · 보고서
def run_all(
    cs: Iterable[Case], workers: int | None = None, app_root: str | None = None
) -> list[Outcome]:
    """조합들을 여러 프로세스로 (axes.run_all 과 같은 방식). workers 1 이면 한 프로세스.

    같은 시작 · 조각끼리 붙여 보내 프로세스마다 IK 기억(memo_ik)을 다시 쓰게 한다.
    app_root: 다른 버전의 app 을 돌릴 때 그 폴더 (그 안의 app/ · config/ 를 먼저 import).
        없으면 환경 변수 THURSDAY_FLOW_APP, 그것도 없으면 이 저장소. 같은 폴더를 다른 세션이
        고치는 중일 때 커밋된 코드로 기준선을 내려고 쓴다 (git archive 로 꺼낸 폴더).
    """
    from concurrent.futures import ProcessPoolExecutor

    cs = sorted(
        cs, key=lambda c: (c.start in ("boot", "fold"), c.cmd, c.piece, c.rot), reverse=True
    )
    n = workers or max(1, (os.cpu_count() or 2) - 2)
    here = str(Path(__file__).resolve().parents[2])
    app_root = app_root or os.environ.get("THURSDAY_FLOW_APP")
    paths = [app_root, here] if app_root else [here]
    if n <= 1 and not app_root:
        return [run(c) for c in cs]
    n = max(n, 1)
    # 초기화는 내장 exec 로: 이 모듈의 함수를 쓰면 그 함수를 꺼내며 이 모듈(→ 작업본 app)을 먼저
    # import 해서 app_root 가 소용없다 (12/09 첫 탐색 두 번이 그래서 작업본으로 돌았다).
    boot = f"import sys; sys.path[:0] = {paths!r}"
    with ProcessPoolExecutor(n, initializer=exec, initargs=(boot,)) as ex:
        return list(ex.map(run, cs, chunksize=2))


def _short(text: str) -> str:
    """숫자를 지워 같은 원인을 한 묶음으로 (손끝 좌표 · 초 · 개수만 다른 말)."""
    return re.sub(r"-?\d+(\.\d+)?", "#", text)[:100].replace("|", "/")


def _key(v: inv.Violation) -> str:
    """묶음 열쇠: 위반 열쇠의 숫자를 지운 것 (좌표만 다른 거절을 한 묶음으로). 규칙 이름은 둔다."""
    rule, _, rest = v.key.partition(":")
    return f"{rule}:{_short(rest)}"


def _spread(os_: list[Outcome]) -> str:
    parts = []
    for name, get in (
        ("시작", lambda c: c.start),
        ("명령", lambda c: c.cmd + (f"+{c.event}" if c.event else "")),
        ("조각", lambda c: c.piece.removeprefix("soma_")),
        ("확인", lambda c: "Y" if c.confirm else "N"),
    ):
        vals = sorted({str(get(o.case)) for o in os_})
        parts.append(f"{name} {','.join(vals)}")
    return " / ".join(parts)


def report(outcomes: list[Outcome], title: str = "두뇌 · 조립 흐름 수준 탐색") -> str:
    """위반을 묶어 Markdown 보고서로. 묶음마다 첫 조합의 말 기록을 붙인다."""
    n = len(outcomes)
    secs = sum(o.seconds for o in outcomes)
    by_key: dict[str, list[Outcome]] = {}
    first: dict[str, inv.Violation] = {}
    for o in outcomes:
        seen = set()
        for v in o.violations:
            k = _key(v)
            if k in seen:
                continue
            seen.add(k)
            by_key.setdefault(k, []).append(o)
            first.setdefault(k, v)
    errs: dict[str, list[Outcome]] = {}
    for o in outcomes:
        if o.error:
            errs.setdefault(_short(o.error), []).append(o)
    notes: dict[str, list[Outcome]] = {}
    for o in outcomes:
        for x in {_short(x) for x in o.notes}:
            notes.setdefault(x, []).append(o)
    clean = sum(1 for o in outcomes if not o.violations and not o.error)
    lines = [
        f"# {title}",
        "",
        f"- 조합 {n}개 (위반 없음 {clean}개), 조합마다 걸린 시간의 합 {secs:.0f}초",
        f"- 지킬 조건 위반 묶음 {len(by_key)}개 · 예외 묶음 {len(errs)}개 · "
        f"모형 이상 묶음 {len(notes)}개",
        "- 묶음 열쇠: 위반 열쇠에서 숫자를 지운 것. I8 `refused:` = 그 말이 결과였음, "
        "`say:` = 시킨 뒤 준비 거절 문구가 나옴",
        "- app 위치: " + ", ".join(f"`{a}`" for a in sorted({o.app for o in outcomes})),
        "",
        "## 지킬 조건 위반",
        "",
        "| 열쇠 | 조합 수 | 예 | 축 분포 | 첫 조합 |",
        "|---|---|---|---|---|",
    ]
    order = sorted(by_key.items(), key=lambda kv: (kv[0][:2], -len(kv[1])))
    for k, os_ in order:
        what = first[k].what.replace("|", "/")[:160]
        lines.append(f"| `{k}` | {len(os_)} | {what} | {_spread(os_)} | {os_[0].case.label()} |")
    lines += ["", "## 예외", "", "| 예외 | 조합 수 | 첫 조합 |", "|---|---|---|"]
    for e, os_ in sorted(errs.items(), key=lambda kv: -len(kv[1])):
        lines.append(f"| {e} | {len(os_)} | {os_[0].case.label()} |")
    lines += ["", "## 모형 이상", "", "| 내용 | 조합 수 | 첫 조합 |", "|---|---|---|"]
    for e, os_ in sorted(notes.items(), key=lambda kv: -len(kv[1])):
        lines.append(f"| {e} | {len(os_)} | {os_[0].case.label()} |")
    lines += ["", "## 묶음마다 첫 조합의 기록 (가짜 시계 초, 사람이 한 말 · 로봇이 한 말)", ""]
    for k, os_ in order:
        o = os_[0]
        lines += [f"### `{k}` — {o.case.label()}", "", "```text"]
        events = [(c.t - 1000.0, f"사람: {c.text}  → {c.outcome}") for c in o.commands]
        events += [(t, f"로봇: {s}") for t, s in o.says]
        for t, s in sorted(events, key=lambda e: e[0])[:40]:
            lines.append(f"{t:6.2f}  {s}")
        lines += ["```", ""]
    return "\n".join(lines) + "\n"
