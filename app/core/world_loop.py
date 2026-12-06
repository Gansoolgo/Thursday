"""작업대 보기 스레드 — 위 카메라 화면 → World State (작업 4.4, interfaces.md 1장).

위 카메라("top")의 마지막 화면을 주기적으로 World State 만들기(`app/vision/world_state.py`)에
넣고, 마지막 결과를 들고 있다가 두뇌가 `latest()` 로 읽게 한다.

두뇌는 `latest()` 가 None 이면 "작업대 칸 상태를 아직 몰라요" 로 멈추고, valid=False 면 Gate 가
STATE_INVALID 로 거절한다. 그래서 아래 경우에는 믿을 수 있는 결과를 **내지 않는다**:
  위 카메라 화면 없음 · 화면이 오래됨 · 모델 · 보정 없음 · 추론 오류 · 스레드가 죽음 ·
  결과가 오래됨(화면 시각 기준) · 팔이 움직인 뒤 아직 새 화면을 못 봄 → None
  World State 만들기가 valid=False (3프레임 규칙 · 점수 미달 등) → valid=False 그대로
- 같은 화면은 다시 보지 않는다. 결과의 나이는 계산한 때가 아니라 **그 화면의 시각**으로 잰다
  (eyes_loop R3 교훈: 추론이 늦어도 신선한 시간이 늘지 않게).
- 칸 상태 3프레임 규칙은 같은 `SlotFilter` 를 계속 넘겨 지킨다.
- 한 번에 한 장만 계산한다. 추론이 주기보다 느리면 밀린 화면을 쌓지 않고 그다음 최신 화면을 본다.
- 팔 상태 · 손 · 비상 정지는 비전이 모르는 값이라 읽을 때 `extras()` 로 지금 값을 채운다.
- 추론은 밖에서 받는다(`build`). 이 파일은 cv2 · openvino 를 import 하지 않는다 (AGENTS 8번).
- 화면은 저장하지 않는다.
"""

from __future__ import annotations

import copy
import threading
import time
from collections.abc import Callable

from app.vision.world_state import SlotFilter


class Unavailable(Exception):
    """다시 해도 소용없는 문제 (모델 · 보정 파일 없음). 스레드를 멈추고 이유만 남긴다."""


def apply_extras(world: dict, extras: dict | None) -> dict:
    """World State dict 에 지금 팔 상태 · 손 · 비상 정지를 채운다 (새 dict).

    움직이는 팔(MOVING)이 있으면 valid=False (interfaces 1장: 움직이는 중에는 못 믿는다).
    """
    w = copy.deepcopy(world)
    ex = extras or {}
    if "robots" in ex:
        w["robots"] = copy.deepcopy(ex["robots"])
    if "hands" in ex:
        w["hands"] = [dict(h) for h in ex["hands"]]
    safety = dict(w.get("safety") or {})
    safety["estop"] = bool(ex.get("estop", safety.get("estop", False)))
    safety["human_in_zone"] = any(h.get("zone") == "robot" for h in w.get("hands") or [])
    w["safety"] = safety
    if any(r.get("state") == "MOVING" for r in (w.get("robots") or {}).values()):
        w["valid"] = False
    return w


class WorldLoop:
    """작업대 보기 스레드. `start()` · `stop()` · `latest()` · `status()`.

    frame      () → (rgb | None, 받은 시각(time.time()) | None). 연결이 없으면 (None, None).
    build      (rgb, *, timestamp, slot_filter) → VisionResult (build_world_state 를 감싼 것).
               모델 · 보정이 없으면 Unavailable 또는 FileNotFoundError.
    extras     () → {"robots", "hands", "estop"} 지금 값. 읽을 때마다 부른다.
    moving     () → 팔이 움직이는 중인가 (작업 · 원격조작). 움직이는 동안 찍은 화면은 보지 않고,
               움직임을 본 시각 이전 화면으로 만든 결과는 내지 않는다.
    period_s   한 번 보는 주기 (설정 safety.world_period_s)
    max_age_s  화면 · 결과가 이보다 오래되면 쓰지 않는다 (설정 safety.world_fresh_s)
    """

    def __init__(
        self,
        *,
        frame: Callable[[], tuple],
        build: Callable | None,
        extras: Callable[[], dict] = dict,
        moving: Callable[[], bool] = lambda: False,
        period_s: float = 1.0,
        max_age_s: float = 10.0,
        wall: Callable[[], float] = time.time,
        off_reason: str = "작업대 보기가 꺼져 있어요",
    ):
        self.frame, self.build, self.extras, self.moving = frame, build, extras, moving
        self.period_s, self.max_age_s, self.wall = period_s, max_age_s, wall
        self.slot_filter = SlotFilter()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._result: dict | None = None  # {"world", "notes", "t"} — t 는 화면 시각
        self._last_t: float | None = None  # 마지막으로 계산한 화면의 시각
        self._moved_at = float("-inf")  # 팔이 움직이는 것을 마지막으로 본 벽시계 시각
        self.reason: str | None = off_reason if build is None else "작업대 보기를 기다리는 중이에요"
        self.running = False
        self.count = 0  # 결과를 만든 횟수
        self.last_ms: int | None = None

    # ---------- 켜고 끄기 ----------
    def start(self) -> None:
        if self.build is None or self._thread is not None:
            return
        self._stop.clear()
        self.running = True
        self._thread = threading.Thread(target=self._run, name="world", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        t, self._thread = self._thread, None
        if t is not None:
            t.join(timeout=5.0)
        self.running = False
        self._clear()

    # ---------- 스레드 ----------
    def _run(self) -> None:
        try:
            while not self._stop.is_set():
                try:
                    keep = self.step()
                except Exception as e:  # 한 번이 안 돼도 계속 돈다 (그동안은 결과를 내지 않는다)
                    self._clear()
                    self.reason = f"작업대 보기 오류: {type(e).__name__}: {e}"
                    keep = True
                if not keep:
                    break
                self._stop.wait(self.period_s)
        finally:
            self.running = False
            self._clear()  # 죽은 스레드의 결과는 낡아 간다 → 두뇌에 내지 않는다

    def _clear(self) -> None:
        with self._lock:
            self._result = None

    def _saw_moving(self) -> bool:
        if self.moving():
            self._moved_at = self.wall()
            return True
        return False

    def step(self) -> bool:
        """한 번 보기. 계속 돌아도 되면 True (모델 · 보정이 없으면 False — 다시 해도 소용없다)."""
        rgb, t = self.frame()
        if rgb is None or t is None:
            self._clear()
            self.reason = "위 카메라 화면이 없어요 (연결 · 카메라 확인)"
            return True
        if self.wall() - t > self.max_age_s:
            self._clear()
            self.reason = "위 카메라 화면이 멈췄어요 (오래된 화면은 쓰지 않아요)"
            return True
        if t == self._last_t:
            return True  # 같은 화면은 다시 보지 않는다 (결과는 화면 시각으로 낡아 간다)
        if self._saw_moving():
            self.reason = "팔이 움직이는 중이라 작업대를 보지 않아요"
            return True
        t0 = time.perf_counter()
        try:
            res = self.build(rgb, timestamp=t, slot_filter=self.slot_filter)
        except (Unavailable, FileNotFoundError) as e:
            self._clear()
            self.reason = f"작업대 보기를 못 해요: {e}"
            return False
        except Exception as e:
            self._clear()
            self.reason = f"작업대 보기 오류: {type(e).__name__}: {e}"
            return True
        finally:
            del rgb  # 화면은 저장하지 않는다
        self._last_t = t
        ms = round((time.perf_counter() - t0) * 1000)
        if self._saw_moving():  # 계산하는 사이 팔이 움직이기 시작함
            self.reason = "팔이 움직이는 중이라 작업대를 보지 않아요"
            return True
        if self.wall() - t > self.max_age_s:
            self._clear()
            self.reason = f"작업대 계산이 느려서 결과가 낡았어요 ({ms} ms) — 쓰지 않아요"
            return True
        world = res.world
        notes = list(res.notes)
        with self._lock:
            self._result = {"world": world, "notes": notes, "t": t}
            self.count += 1
            self.last_ms = ms
        self.reason = (
            None
            if world.get("valid")
            else "못 믿는 화면: " + (" · ".join(notes[:3]) or "이유 없음")
        )
        return True

    # ---------- 두뇌 ----------
    def latest(self) -> dict | None:
        """두뇌가 쓸 World State dict. 믿을 수 있는 결과가 없으면 None."""
        th = self._thread
        if th is not None and not th.is_alive():
            return None
        with self._lock:
            r = self._result
        if r is None:
            return None
        if self.wall() - r["t"] > self.max_age_s:
            return None  # 화면 시각 기준으로 낡음 (카메라 멈춤 · 계산이 밀림)
        if self._saw_moving() or r["t"] <= self._moved_at:
            return None  # 팔이 움직이기 전 화면 — 작업대가 바뀌었을 수 있다
        try:
            ex = self.extras()
        except Exception:
            return None
        return apply_extras(r["world"], ex)

    # ---------- 화면 ----------
    def status(self) -> dict:
        with self._lock:
            r = self._result
            out = {
                "on": self.running,
                "reason": self.reason,
                "count": self.count,
                "last_ms": self.last_ms,
            }
        if r is None:
            return dict(out, valid=None, age_s=None, objects=0, notes=[])
        w = r["world"]
        return dict(
            out,
            valid=bool(w.get("valid")),
            age_s=round(self.wall() - r["t"], 1),
            objects=len(w.get("objects") or []),
            notes=r["notes"][:5],
        )


class SampleWorld:
    """`--mock` 용: 손으로 쓴 World State 를 늘 같은 것으로 낸다 (카메라 · 모델 없음).

    팔 상태 · 손 · 비상 정지는 WorldLoop 와 같이 읽을 때 채운다. 가짜 장비에서만 쓴다.
    """

    def __init__(self, world: dict, *, extras: Callable[[], dict] = dict, wall=time.time):
        self.world, self.extras, self.wall = world, extras, wall
        self.running = False
        self.reason = "--mock: 손으로 쓴 샘플 World State (카메라로 본 것이 아님)"

    def start(self) -> None:
        self.running = True

    def stop(self) -> None:
        self.running = False

    def latest(self) -> dict | None:
        w = apply_extras(self.world, self.extras())
        w["timestamp"] = float(self.wall())
        return w

    def status(self) -> dict:
        return {
            "on": self.running,
            "reason": self.reason,
            "count": 0,
            "last_ms": None,
            "valid": bool(self.world.get("valid")),
            "age_s": 0.0,
            "objects": len(self.world.get("objects") or []),
            "notes": [],
        }
