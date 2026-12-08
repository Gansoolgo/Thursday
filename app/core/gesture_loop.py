"""손짓 스레드 — 노트북 카메라 → 손 마디 → 손 커서 · 집기 → 화면 (작업 4.2, PRD F10).

카메라 한 장을 읽어 손 마디를 얻고(`detect`), `GestureTracker` 로 커서 위치와 집기로 바꾼 뒤
`status()` 로 화면(스냅숏)에 보낸다. 화면(JS)이 그 자리의 버튼을 누른다.

- 로봇은 움직이지 않고 두뇌 · 허브에도 닿지 않는다. 손짓으로 할 수 있는 것은 화면 조작뿐이다.
- 카메라 화면은 저장하지 않는다 (한 장씩 읽고 바로 버린다).
- 카메라가 없거나 모델이 없으면 손짓만 꺼지고 이유만 남는다. 나머지(말 · 마우스)는 그대로 돈다.
- 카메라 · 추론은 밖에서 받는다 (이 파일은 cv2 · mediapipe 를 import 하지 않는다).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from app.vision.gesture import GestureState, GestureTracker

PERIOD_S = 0.07  # 카메라 한 장 읽는 주기 (약 14 fps). 추론이 더 느리면 그만큼 느려진다
RETRY_S = 5.0  # 카메라가 안 열리면 이 간격으로 다시 시도
MISS_REOPEN = 20  # 화면이 이만큼 연달아 안 오면 카메라를 닫고 다시 연다 (한 장 빠진 것은 봐준다)
CLICK_MAX_S = 2.0  # 아직 한 번도 안 읽힌 집기는 이 시간까지 집은 자리를 붙들어 둔다
CLICK_HOLD_S = 0.15  # 집은 자리를 화면 좌표로 이만큼 붙들어 둔다 (스냅숏 한 번이 놓치지 않게)
JOIN_S = 3.0  # 멈출 때 작업자가 끝나기를 기다리는 시간
_SCREEN_BOX = (0.15, 0.15, 0.85, 0.85)  # GestureTracker 기본 box (가짜 손 좌표 계산용)


def hand_for_cursor(sx: float, sy: float, pinch: bool = False) -> list[tuple[float, float]]:
    """화면 좌표 (sx, sy) 에 커서가 오는 가짜 손 마디 21개 (기본 box · 거울 기준). 시험용."""
    left, top, right, bottom = _SCREEN_BOX
    px = left + (1.0 - sx) * (right - left)
    py = top + sy * (bottom - top)
    hand = [(px, py)] * 21
    hand[0] = (px, py + 0.06)  # 손목
    hand[5] = (px - 0.04, py - 0.03)  # 검지 뿌리
    hand[17] = (px + 0.04, py - 0.03)  # 새끼 뿌리 (세 점의 평균 = (px, py))
    hand[9] = (px, py - 0.04)  # 가운데 뿌리 (손 크기 0.10)
    gap = 0.01 if pinch else 0.08
    hand[4] = (px - gap / 2, py - 0.1)  # 엄지 끝
    hand[8] = (px + gap / 2, py - 0.1)  # 검지 끝
    return hand


class ScriptedHands:
    """--mock-hand 용: 한 점에 손을 두고 period 초마다 잠깐 집는다 (시계 기준)."""

    def __init__(
        self, x: float, y: float, period_s: float = 2.5, pinch_s: float = 0.5, clock=time.monotonic
    ):
        self.x, self.y, self.period_s, self.pinch_s, self.clock = x, y, period_s, pinch_s, clock
        self.t0 = clock()

    def __call__(self, _frame) -> list:
        phase = (self.clock() - self.t0) % self.period_s
        return [hand_for_cursor(self.x, self.y, pinch=phase >= self.period_s - self.pinch_s)]


class FakeCamera:
    """프레임 대신 None 이 아닌 값을 돌려주는 가짜 카메라 (--mock 과 시험용)."""

    status, error = "연결됨", ""

    def open(self) -> str:
        return self.status

    def read(self):
        return object(), None

    def close(self) -> None:
        pass


class GestureLoop:
    """손짓 스레드. `start()` · `stop()` · `status()`.

    camera   open() → "연결됨" 이면 성공, read() → (화면 | None, 깊이), close(), error 가 있는 것.
             None 이면 카메라를 쓰지 않는다 (reason 에 이유).
    detect   화면 → 손 마디 목록 ([[(x, y) × 21], ...]). 모델이 없으면 FileNotFoundError.
    tracker  GestureTracker (기본값 사용).
    """

    def __init__(
        self,
        *,
        camera=None,
        detect: Callable | None = None,
        tracker: GestureTracker | None = None,
        label: str = "none",
        off_reason: str = "손짓 카메라가 꺼져 있어요 (설정 gesture.camera)",
        period_s: float = PERIOD_S,
        retry_s: float = RETRY_S,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.camera, self.detect = camera, detect
        self.tracker = tracker or GestureTracker()
        self.label = label
        self.period_s, self.retry_s = period_s, retry_s
        self._clock = clock
        self._gen = 0  # 켜고 끌 때마다 올라간다 — 옛 작업자의 늦은 결과를 알아보는 표
        self._misses = 0
        self._click_at: tuple[float, float, float] | None = (
            None  # (시각, x, y) 마지막으로 집은 자리
        )
        self._click_served = 0  # 집은 자리를 화면에 알려 준 마지막 click_seq
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._state = GestureState(False, 0.5, 0.5, False, False)
        self.click_seq = 0
        self.reason: str | None = off_reason if camera is None else "카메라를 여는 중이에요"
        self.running = False
        self.frames = 0  # 지금까지 처리한 장수 (시험 · 화면 확인용)

    # ---------- 켜고 끄기 ----------
    def start(self) -> None:
        if self.camera is None or self.detect is None:
            return
        if self._thread is not None:
            if self._thread.is_alive():
                return  # 멈추라고 했는데 아직 끝나지 않은 작업자가 카메라를 쥐고 있다
            self._thread = None
        self._stop.clear()
        self._gen += 1
        self.running = True
        gen = self._gen
        self._thread = threading.Thread(target=self._run, args=(gen,), name="gesture", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._gen += 1  # 이 뒤로 옛 작업자가 내는 결과는 쓰지 않는다
        self.running = False
        t = self._thread
        if t is not None:
            t.join(timeout=JOIN_S)
            if t.is_alive():
                return  # 카메라는 작업자가 끝나면서 스스로 닫는다 (둘이 같은 카메라를 쓰지 않게)
            self._thread = None
        self._close_camera()

    def _close_camera(self) -> None:
        if self.camera is not None:
            try:
                self.camera.close()
            except Exception:
                pass

    # ---------- 스레드 ----------
    def _open(self) -> bool:
        try:
            ok = self.camera.open() == "연결됨"
            err = "" if ok else (getattr(self.camera, "error", "") or "카메라를 열 수 없어요")
        except Exception as e:  # 장치 쪽 예외로 앱이 죽지 않는다
            ok, err = False, f"{type(e).__name__}: {e}"
        self.reason = None if ok else f"손짓 카메라: {err}"
        return ok

    def _run(self, gen: int) -> None:
        opened = False
        try:
            while not self._stop.is_set() and gen == self._gen:
                if not opened:
                    opened = self._open()
                    self._misses = 0
                    if not opened:
                        self._publish(GestureState(False, 0.5, 0.5, False, False), gen)
                        self._stop.wait(self.retry_s)
                        continue
                if not self._step(gen):
                    break
                if self._misses >= MISS_REOPEN:  # 연달아 안 오면 열려 있어도 다시 연결한다
                    self._close_camera()
                    opened = False
                    continue
                self._stop.wait(self.period_s)
        finally:
            if gen == self._gen:
                self.running = False
            self._close_camera()

    def _step(self, gen: int) -> bool:
        """한 장. 계속 돌아도 되면 True (모델이 없으면 False — 다시 시도해도 소용없다)."""
        reading = True
        try:
            frame, _ = self.camera.read()
            reading = False
            if frame is None:
                self._misses += 1
                self.reason = "손짓 카메라 화면이 오지 않아요"
                hands = []
            else:
                self._misses = 0
                self.reason = None
                hands = self.detect(frame)
            del frame  # 화면은 저장하지 않는다
            self.frames += 1
        except FileNotFoundError as e:
            self.reason = f"손 인식 모델이 없어요: {e}"
            self._track([], gen)
            return False
        except Exception as e:  # 한 장이 안 읽혀도 다음 장을 본다
            if reading:
                self._misses += 1  # 읽기 예외도 연속 누락으로 센다 (연달아 나면 카메라를 다시 연다)
            self.reason = f"손짓 오류: {type(e).__name__}: {e}"
            hands = []
        self._track(hands, gen)
        return True

    def _track(self, hands, gen: int) -> None:
        """손을 트래커에 넣고 게시한다. 멈춘 뒤 돌아온 옛 추론은 트래커에도 넣지 않는다."""
        with self._lock:
            if self._stop.is_set() or gen != self._gen:
                return
            self._publish_locked(self.tracker.update(hands))

    def _publish(self, state: GestureState, gen: int) -> None:
        with self._lock:
            if self._stop.is_set() or gen != self._gen:
                return  # 멈췄거나 새 작업자로 바뀐 뒤의 늦은 결과는 화면에 내지 않는다
            self._publish_locked(state)

    def _publish_locked(self, state: GestureState) -> None:
        if state.click:
            self.click_seq += 1
            self._click_at = (self._clock(), state.x, state.y)
        self._state = state

    # ---------- 화면 ----------
    def status(self) -> dict:
        """화면(스냅숏)에 보낼 값. click_seq 는 집기를 시작할 때마다 올라간다 (놓치지 않게).

        click_x · click_y 는 그 집기를 시작한 순간의 커서 자리다.
        화면은 지금 손 자리(x · y)가 아니라 이 자리의 버튼을 누른다
        (집은 뒤 손이 움직여도 다른 버튼이 눌리지 않게).
        """
        with self._lock:
            s = self._state
            seq = self.click_seq
            click = self._click_at
            x, y = s.x, s.y
            held, age = False, None
            if click is not None:
                age = self._clock() - click[0]
                # 집은 바로 뒤(또는 스냅숏이 늦어 아직 한 번도 못 알려 준 집기)에는 손이 옮겨 가도
                # 집은 자리를 알려 화면이 엉뚱한 버튼을 안 누르게 한다
                held = age < CLICK_HOLD_S or (age < CLICK_MAX_S and self._click_served != seq)
                if held:
                    x, y = click[1], click[2]
                    self._click_served = seq
        return {
            "camera": self.label,
            "on": self.running,
            "reason": self.reason,
            "present": s.present,
            "x": round(x, 3),
            "y": round(y, 3),
            "pinch": s.pinch,
            "click_seq": seq,
            "click_x": None if click is None or age >= CLICK_MAX_S else round(click[1], 3),
            "click_y": None if click is None or age >= CLICK_MAX_S else round(click[2], 3),
        }
