"""눈 스레드 — 위 카메라 화면에서 손을 찾아 두뇌에 알린다 (작업 4.8, 안전 3 · 안전 4).

`brain.eyes(손 목록)` 를 부르는 일만 한다. 팔을 세우는 판단(도는 작업 · 원격조작 중 손 → 정지)은
두뇌(작업 1.8)가 한다. 이 스레드가 멈추거나 못 읽으면 두뇌의 손 감지 시각이 낡아서
새 작업은 시작되지 않고 도는 작업은 두뇌 시계(tick)가 세운다 (안전 2 · 4).

그래서 아래 경우에는 `brain.eyes` 를 **부르지 않는다** (손이 없다고 거짓으로 알리지 않는다):
  위 카메라가 연결돼 있지 않음 · 화면이 오래됨 · 같은 화면을 이미 봄 ·
  모델이 없음 · 추론 오류.
- 화면은 허브의 위 카메라 일꾼이 들고 있는 마지막 장을 읽기만 한다 (카메라를 따로 열지 않는다).
- 추론은 밖에서 받는다(`detect`). 이 파일은 cv2 · mediapipe 를 import 하지 않는다 (AGENTS 8번).
- 화면은 저장하지 않는다. 로봇은 두뇌 `eyes` 를 거쳐서만 닿는다.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable


class EyesLoop:
    """눈 스레드. `start()` · `stop()` · `status()`.

    brain      eyes(손 목록) 이 있는 두뇌 (시계는 두뇌 것을 쓰지 않는다 — 화면 시각은 벽시계)
    frame      () → (rgb | None, 받은 시각(time.time()) | None). 연결이 없으면 (None, None).
    detect     rgb → 손 위치 목록 [(u, v) 픽셀]. 모델이 없으면 FileNotFoundError.
    period_s   한 번 읽는 주기 (설정 safety.eyes_period_s)
    max_age_s  이보다 오래된 화면은 새 화면으로 치지 않는다 (카메라가 멈췄을 때)
    """

    def __init__(
        self,
        brain,
        *,
        frame: Callable[[], tuple],
        detect: Callable | None,
        period_s: float = 0.5,
        max_age_s: float = 2.0,
        wall: Callable[[], float] = time.time,
        off_reason: str = "손 감지가 꺼져 있어요",
    ):
        self.brain, self.frame, self.detect = brain, frame, detect
        self.period_s, self.max_age_s, self.wall = period_s, max_age_s, wall
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        # 두뇌에 알리는 동안 쥔다. 손 판단기를 바꾸는 쪽이 같이 잡아, 옛 판단이 뒤늦게 남지 않게
        self.report_lock = threading.Lock()
        self._last_t: float | None = None  # 마지막으로 처리한 화면의 시각
        self.reason: str | None = off_reason if detect is None else "손 감지를 기다리는 중이에요"
        self.running = False
        self.count = 0  # 두뇌에 알린 횟수
        self.last_ms: int | None = None
        self.last_hands = 0

    # ---------- 켜고 끄기 ----------
    def start(self) -> None:
        if self.detect is None or self._thread is not None:
            return
        self._stop.clear()
        self.running = True
        self._thread = threading.Thread(target=self._run, name="eyes", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        t, self._thread = self._thread, None
        if t is not None:
            t.join(timeout=3.0)
        self.running = False

    # ---------- 스레드 ----------
    def _run(self) -> None:
        try:
            while not self._stop.is_set():
                try:
                    keep = self.step()
                except (
                    Exception
                ) as e:  # 한 번이 안 돼도 계속 돈다 (안 알린 만큼 두뇌가 안전 쪽으로 간다)
                    self.reason = f"손 감지 오류: {type(e).__name__}: {e}"
                    keep = True
                if not keep:
                    break
                self._stop.wait(self.period_s)
        finally:
            self.running = False  # 죽어도 두뇌는 낡은 시각으로 안전 쪽(정지 · 시작 막기)으로 간다

    def step(self) -> bool:
        """한 번 읽기. 계속 돌아도 되면 True (모델이 없으면 False — 다시 해도 소용없다)."""
        rgb, t = self.frame()
        if rgb is None or t is None:
            self.reason = "정면 카메라 화면이 없어요 (연결 · 카메라 확인)"
            return True
        if self.wall() - t > self.max_age_s:
            self.reason = "정면 카메라 화면이 멈췄어요 (오래된 화면은 쓰지 않아요)"
            return True
        if t == self._last_t:
            return True  # 같은 화면을 다시 보지 않는다 (알리지 않으면 시각이 낡아 안전 쪽으로 간다)
        t0 = time.perf_counter()
        try:
            hands = self.detect(rgb)
        except FileNotFoundError as e:
            self.reason = f"손 인식 모델이 없어요: {e}"
            return False
        except Exception as e:
            self.reason = f"손 인식 오류: {type(e).__name__}: {e}"
            return True
        finally:
            del rgb  # 화면은 저장하지 않는다
        age = self.wall() - t  # 추론이 끝난 지금, 그 화면이 얼마나 오래됐나
        if age > self.max_age_s:
            self.reason = "손 인식이 느려서 결과가 낡았어요 (손이 없다는 낡은 결과는 알리지 않아요)"
            if not hands:
                return True
            # 손이 보였다는 늦은 결과는 버리지 않는다: 세우는 쪽은 항상 안전하다.
            # 시각은 화면 시각이라 신선함은 늘지 않는다 (아래 hand_at).
        else:
            self.reason = None
        self._last_t = t
        with self._lock:
            self.last_ms = round((time.perf_counter() - t0) * 1000)
            self.last_hands = len(hands)
            self.count += 1
        # 두뇌의 손 감지 시각은 알린 때가 아니라 그 화면의 시각으로 적는다
        # (추론이 늦어도 신선한 시간이 늘어나지 않게)
        clock = getattr(self.brain, "clock", None)
        t_brain = None if clock is None else clock() - age
        with self.report_lock:
            self.brain.eyes(list(hands), t=t_brain)
        return True

    # ---------- 화면 ----------
    def status(self) -> dict:
        with self._lock:
            return {
                "on": self.running,
                "reason": self.reason,
                "count": self.count,
                "last_ms": self.last_ms,
                "hands": self.last_hands,
            }
