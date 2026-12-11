"""비상 정지 관리자 — Issue #13 (US-08). 정지 신호를 한곳에 모아 팔을 멈추고 다시 시작을 관리한다.

정지 신호 (모두 `StopManager.stop()` 하나로):
- 화면 `■ 정지` 버튼 (source="screen")
- "멈춰" · "정지" · "스톱" 음성 — Thursday 없이 항상 (source="voice", `is_stop_command`)
- 통신 끊김 · 과열 · 높은 부하 (source="health", `HealthMonitor.check`)

약속 (12/01 상황별 결정, 팀 확인 전):
- 정지하면 그 자리에 세우고 힘은 유지한다. 쥔 조각도 놓지 않는다.
- 자동으로 제자리에 돌아가지 않는다.
- 풀기는 사람이 화면 또는 한방 v2 음성 확인으로 한다. 풀어도 바로 움직이지 않는다.
  사람이 "응" 하면 카메라로 작업대를 다시 본 뒤 첫 동작만 느리게 이어 한다.
- 정지 중에 할 수 있는 동작은 사람이 확인한 "집게만 열기" 하나 (조각을 손에 내려주기).

이 모듈은 판단만 한다. 실제 팔 · 마이크 · 화면 연결은 app/hw · app/ui 에서 한다.
"""

from __future__ import annotations

import re
import time
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field

from app.core.types import ARM_IDS

# ---------------- 음성: 정지 말 ----------------
STOP_WORDS = ("멈춰", "멈처", "정지", "스톱", "스탑", "stop")


def _squash(text: str) -> str:
    """비교용: 한글 자모 합치기 · 소문자 · 띄어쓰기와 문장 부호 빼기."""
    text = unicodedata.normalize("NFC", text or "").lower()
    return re.sub(r"[\s\W_]+", "", text)


def is_release_request(text: str) -> bool:
    """정지 해제만 요청했는지 확인한다. 해제에는 별도 확인이 필요하다."""
    return re.fullmatch(
        r"(?:(?:비상)?정지|멈춤)(?:를)?(?:풀어|해제해?|해지해?)(?:줘요?|주세요|요)?",
        _squash(text),
    ) is not None


def is_stop_command(text: str) -> bool:
    """단독 해제 요청을 제외하고 정지 말이 있으면 True."""
    if is_release_request(text):
        return False
    squashed = _squash(text)
    return any(word in squashed for word in STOP_WORDS)


# ---------------- 상태 감시: 통신 · 온도 · 부하 ----------------
@dataclass(frozen=True)
class HealthLimits:
    """모터 기준값. 숫자는 집기 시험에서 재서 config 로 정한다 (코드에 기본값 없음)."""

    warn_temp_c: float  # 이 온도 이상이면 알림만
    stop_temp_c: float  # 이 온도 이상이면 그 팔 정지
    stop_load_pct: float  # 이 부하 이상이 …
    load_checks: int  # … 이만큼 연속이면 그 팔 정지 (1초에 한 번 확인 기준)

    def __post_init__(self):
        if not self.warn_temp_c < self.stop_temp_c:
            raise ValueError("warn_temp_c 는 stop_temp_c 보다 낮아야 합니다")
        if self.load_checks < 1:
            raise ValueError("load_checks 는 1 이상")


@dataclass(frozen=True)
class MotorReading:
    """모터 하나의 읽은 값 (app/hw/robot.py MotorStatus 에서 필요한 것만)."""

    name: str
    temp_c: float
    load_pct: float


@dataclass(frozen=True)
class HealthEvent:
    arm_id: str
    kind: str  # "disconnected" | "overheat" | "overload" | "hot"
    action: str  # "stop_all" | "stop_arm" | "warn"
    message: str


class HealthMonitor:
    """1초에 한 번 `check()` 를 부른다. 높은 부하가 연속인지 기억한다."""

    def __init__(self, limits: HealthLimits):
        self.limits = limits
        self._load_count: dict[tuple[str, str], int] = {}

    def check(self, readings: Mapping[str, list[MotorReading] | None]) -> list[HealthEvent]:
        """readings: 팔 ID → 모터 읽은 값. None = 읽지 못함(통신 끊김)."""
        lim, events = self.limits, []
        for arm_id, motors in readings.items():
            if motors is None:
                for key in [k for k in self._load_count if k[0] == arm_id]:
                    del self._load_count[key]
                events.append(
                    HealthEvent(
                        arm_id,
                        "disconnected",
                        "stop_all",
                        f"{arm_id} 연결이 끊겼어요. 모두 멈춥니다",
                    )
                )
                continue
            for m in motors:
                key = (arm_id, m.name)
                self._load_count[key] = (
                    self._load_count.get(key, 0) + 1 if m.load_pct >= lim.stop_load_pct else 0
                )
                if m.temp_c >= lim.stop_temp_c:
                    events.append(
                        HealthEvent(
                            arm_id,
                            "overheat",
                            "stop_arm",
                            f"{arm_id} {m.name} {m.temp_c:g}°C, 멈춥니다",
                        )
                    )
                elif self._load_count[key] >= lim.load_checks:
                    events.append(
                        HealthEvent(
                            arm_id,
                            "overload",
                            "stop_arm",
                            f"{arm_id} {m.name} 부하 {m.load_pct:g}% 가 계속돼요, 멈춥니다",
                        )
                    )
                elif m.temp_c >= lim.warn_temp_c:
                    events.append(
                        HealthEvent(arm_id, "hot", "warn", f"{arm_id} {m.name} {m.temp_c:g}°C")
                    )
        return events


# ---------------- 정지 관리자 ----------------
HOLD_ALERT_S = 300.0  # 조각을 쥔 채 이만큼 멈춰 있으면 알림 (5분)


@dataclass
class StopRecord:
    t: float
    source: str  # "screen" | "voice" | "health"
    arm_ids: tuple[str, ...]
    reason: str
    failed: dict[str, str] = field(default_factory=dict)  # stop() 이 실패한 팔 ID → 오류


def power_off_message(failed: Mapping[str, str]) -> str:
    """정지 명령이 실패한 팔이 있을 때 사람에게 할 말."""
    names = ", ".join(sorted(failed))
    return f"{names} 정지 명령이 실패했어요. 멀티탭 스위치를 꺼 주세요"


@dataclass
class StopManager:
    """정지 상태를 하나로 관리한다.

    - arms: 팔 ID → 팔 (stop() 만 있으면 됨)
    - holding: 팔 ID → 지금 쥔 물건 (없으면 None) 을 돌려주는 함수
    - clock: 시험할 때 바꿀 수 있는 시계
    """

    arms: Mapping[str, object]
    holding: Callable[[str], str | None] = lambda _arm_id: None
    clock: Callable[[], float] = time.time
    stopped: dict[str, float] = field(default_factory=dict)  # 팔 ID → 멈춘 시각
    waiting_confirm: bool = False  # 풀었지만 "계속할까요?" 대답 전
    task_cancelled: bool = False  # "아니요" → 하던 일을 버림. 사람이 새로 시킬 때까지 안 움직임
    slow_next: bool = False  # 다음 첫 동작은 느리게
    log: list[StopRecord] = field(default_factory=list)

    def __post_init__(self):
        unknown = set(self.arms) - set(ARM_IDS)
        if unknown:
            raise ValueError(f"모르는 팔 ID: {sorted(unknown)} (ARM_IDS = {ARM_IDS})")

    # ---------- 멈추기 ----------
    def stop(
        self, source: str, reason: str, arm_ids: Iterable[str] | None = None
    ) -> dict[str, str]:
        """멈춘다. arm_ids 가 없으면 모든 팔. 이미 멈춘 팔도 stop() 을 다시 부른다 (항상 동작).

        한 팔의 stop() 이 실패해도 나머지 팔은 멈춘다. 실패한 팔 ID → 오류 를 돌려준다.
        비어 있지 않으면 호출한 쪽이 `power_off_message()` 로 사람에게 전원을 끄라고 알린다.
        실패한 팔도 '정지 중'으로 두어 새 명령은 막는다.
        """
        targets = tuple(self.arms) if arm_ids is None else tuple(arm_ids)
        now = self.clock()
        failed: dict[str, str] = {}
        for arm_id in targets:
            try:
                self.arms[arm_id].stop()
            except Exception as e:  # 한 팔이 실패해도 다른 팔은 멈춰야 함
                failed[arm_id] = f"{type(e).__name__}: {e}"
            self.stopped.setdefault(arm_id, now)
        self.waiting_confirm = False
        self.slow_next = False
        self.log.append(StopRecord(now, source, targets, reason, failed))
        return failed

    def on_voice(self, text: str) -> list[str] | None:
        """음성 인식 결과를 넘긴다. 정지 말이 아니면 None.

        정지 말이면 모두 멈추고 알림 문장 목록을 돌려준다 (정지 실패가 없으면 빈 목록).
        """
        if not is_stop_command(text):
            return None
        failed = self.stop("voice", f"음성: {text}")
        return [power_off_message(failed)] if failed else []

    def on_health(self, events: Iterable[HealthEvent]) -> list[str]:
        """상태 감시 결과를 넘긴다. 알림 문장 목록을 돌려준다 (멈춘 것 · 정지 실패 포함)."""
        notes = []
        for e in events:
            failed = {}
            if e.action == "stop_all":
                failed = self.stop("health", e.message)
            elif e.action == "stop_arm":
                failed = self.stop("health", e.message, [e.arm_id])
            notes.append(e.message)
            if failed:
                notes.append(power_off_message(failed))
        return notes

    # ---------- 상태 ----------
    @property
    def any_stopped(self) -> bool:
        return bool(self.stopped)

    def can_move(self, arm_id: str) -> bool:
        """새 동작을 보내도 되나.

        False: 정지 중 · '계속할까요?' 대답 전 · 하던 일을 취소한 뒤 새 명령 전.
        """
        return arm_id not in self.stopped and not self.waiting_confirm and not self.task_cancelled

    def alerts(self) -> list[str]:
        """조각을 쥔 채 오래 멈춘 팔 알림."""
        now = self.clock()
        out = []
        for arm_id, since in self.stopped.items():
            obj = self.holding(arm_id)
            if obj is not None and now - since >= HOLD_ALERT_S:
                out.append(f"{arm_id} 가 {obj} 를 쥔 채 {int((now - since) // 60)}분째 멈춰 있어요")
        return out

    # ---------- 정지 중 집게만 열기 ----------
    def may_open_gripper(self, arm_id: str, confirmed_by_human: bool) -> bool:
        """정지 중 조각을 사람 손에 내려줘도 되나. 팔은 안 움직이고 집게만 연다.

        M2: 사람이 조각을 받치고 화면 "집게 열기"를 누른 경우 (confirmed_by_human=True).
        손 감지 + "놔" · "줘" 는 손 위치(#38) 뒤에 같은 함수로 넣는다.
        """
        return confirmed_by_human and arm_id in self.stopped and self.holding(arm_id) is not None

    # ---------- 다시 시작 ----------
    def release(self, source: str) -> bool:
        """정지 풀기. 화면에서 사람만. 풀어도 움직이지 않고 '계속할까요?' 대답을 기다린다."""
        if source != "screen" or not self.stopped:
            return False
        self.stopped.clear()
        self.waiting_confirm = True
        return True

    def confirm_resume(self, yes: bool) -> bool:
        """'계속할까요?' 에 대한 대답.

        - True: 이어서 함 (작업대를 다시 본 뒤, 첫 동작은 느리게)
        - False: 하던 일을 버린다. 남은 단계는 실행하지 않고, 사람이 새로 시킬 때까지
          (`on_new_command()`) 움직이지 않는다.
        """
        if not self.waiting_confirm:
            return False
        self.waiting_confirm = False
        self.task_cancelled = not yes
        self.slow_next = yes
        return yes

    def on_new_command(self) -> bool:
        """사람이 새 일을 시켰다 (말 · 화면). 하던 일 취소 뒤 막힌 것을 푼다.

        정지 중이거나 '계속할까요?' 대답 전이면 풀지 않는다 (False).
        """
        if self.stopped or self.waiting_confirm:
            return False
        self.task_cancelled = False
        return True

    def take_slow_flag(self) -> bool:
        """다음 동작이 느려야 하는지 한 번만 알려 준다."""
        slow, self.slow_next = self.slow_next, False
        return slow
