"""작업대 보기 스레드 — 위 카메라 화면 → World State (작업 4.4, interfaces.md 1장).

위 카메라("top")의 마지막 화면을 주기적으로 World State 만들기(`app/vision/world_state.py`)에
넣고, 마지막 결과를 들고 있다가 두뇌가 `latest()` 로 읽게 한다.

두뇌는 `latest()` 가 None 이면 "작업대 칸 상태를 아직 몰라요" 로 멈추고, valid=False 면 Gate 가
STATE_INVALID 로 거절한다. 그래서 아래 경우에는 믿을 수 있는 결과를 **내지 않는다**:
  위 카메라 화면 없음 · 끊김 · 다시 연결함 · 화면이 오래됨 · 모델 · 보정 없음 · 추론 오류 ·
  스레드가 죽음 · 결과가 오래됨(화면 시각 기준) · 팔이 움직인 뒤 아직 새 화면을 못 봄 → None
  World State 만들기가 valid=False (3프레임 규칙 · 점수 미달 등) → valid=False 그대로
- 같은 화면은 다시 보지 않는다. 결과의 나이는 계산한 때가 아니라 **그 화면의 시각**으로 잰다
  (eyes_loop R3 교훈: 추론이 늦어도 신선한 시간이 늘지 않게).
- 팔 움직임은 화면을 찍은 때를 기준으로 본다: 움직임을 본 시각 + settle_s 까지 찍힌 화면은
  쓰지 않는다. 쉬는 동안에도 poll_s 마다 움직임을 본다 (R6-F2).
- 칸 상태 3프레임 규칙은 같은 `SlotFilter` 를 계속 넘겨 지킨다. 버린 화면(움직임 · 느림 ·
  카메라 바뀜 · 오류)은 필터에 남기지 않고 연속을 끊는다 (R6-F3).
- 한 번에 한 장만 계산한다. 추론이 주기보다 느리면 밀린 화면을 쌓지 않고 그다음 최신 화면을 본다.
- 팔 상태 · 손 · 비상 정지는 비전이 모르는 값이라 읽을 때 `extras()` 로 지금 값을 채운다.
- 추론은 밖에서 받는다(`build`). 이 파일은 cv2 · openvino 를 import 하지 않는다 (AGENTS 8번).
- 화면은 저장하지 않는다.
"""

from __future__ import annotations

import collections
import copy
import threading
import time
from collections.abc import Callable

from app.vision.world_state import SlotFilter

_SAME = object()  # source 를 안 줄 때: 늘 같은 연결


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


def _restart_chain(f: SlotFilter) -> SlotFilter:
    """확정한 칸 상태만 남긴 새 필터 (바뀌는 중이던 연속 횟수는 버린다)."""
    g = SlotFilter(f.frames)
    g.stable = dict(f.stable)
    return g


POSTURE_MATCH_MM = 1.0  # posture(): 맞춘 자세와 물건 자리가 이만큼 안이면 같은 화면
POSTURE_MATCH_DEG = 0.5
# posture(): 최근 몇 화면의 맞춘 자세를 기억한다 — Gate 가 본 화면 뒤에 새 화면이 들어와도
# (화면마다 몇 mm 흔들림) Skill 이 받은 World State 의 자세를 찾게 (#212 검증 1)
POSTURE_KEEP = 20


def _same_place(pose, yaw, fit) -> bool:
    """물건 자리 · 방향이 맞춘 자세 fit 과 같은가 (POSTURE_MATCH_MM · POSTURE_MATCH_DEG 안)."""
    return (
        len(pose) == len(fit.pose_mm)
        and abs(float(yaw) - float(fit.yaw_deg)) <= POSTURE_MATCH_DEG
        and all(
            abs(float(a) - float(b)) <= POSTURE_MATCH_MM
            for a, b in zip(pose, fit.pose_mm, strict=True)
        )
    )


class WorldLoop:
    """작업대 보기 스레드. `start()` · `stop()` · `latest()` · `observe()` · `check()` · `status()`.

    frame      () → (rgb | None, 받은 시각(time.time()) | None). 연결이 없으면 (None, None).
    build      (rgb, *, timestamp, slot_filter) → VisionResult (build_world_state 를 감싼 것).
               모델 · 보정이 없으면 Unavailable 또는 FileNotFoundError.
    extras     () → {"robots", "hands", "estop"} 지금 값. 읽을 때마다 부른다.
    moving     () → 팔이 움직이는 중인가 (지난번에 물은 뒤 움직였으면 True). 움직임을 본 시각
               + settle_s 까지 찍힌 화면은 보지 않고, 그런 화면으로 만든 결과는 내지 않는다.
    source     () → 지금 위 카메라 연결 (끊기면 None, 다시 연결하면 다른 값). 결과를 만든 연결이
               아니면 결과를 내지 않는다 (R6-F4).
    period_s   한 번 보는 주기 (설정 safety.world_period_s)
    max_age_s  화면 · 결과가 이보다 오래되면 쓰지 않는다 (설정 safety.world_fresh_s).
               observe() 가 새 결과를 기다리는 한도이기도 하다.
    settle_s   팔이 멈춘 뒤 이만큼 지나 찍힌 화면부터 쓴다 (카메라 지연 · 흔들림)
    """

    def __init__(
        self,
        *,
        frame: Callable[[], tuple],
        build: Callable | None,
        extras: Callable[[], dict] = dict,
        moving: Callable[[], bool] = lambda: False,
        source: Callable[[], object] = lambda: _SAME,
        period_s: float = 1.0,
        max_age_s: float = 10.0,
        settle_s: float = 0.5,
        wall: Callable[[], float] = time.time,
        off_reason: str = "작업대 보기가 꺼져 있어요",
    ):
        self.frame, self.build, self.extras, self.moving = frame, build, extras, moving
        self.source = source
        self.period_s, self.max_age_s, self.wall = period_s, max_age_s, wall
        self.settle_s = settle_s
        self.poll_s = 0.1  # 쉬는 동안 움직임을 보는 간격
        self.join_s = 5.0  # stop() 이 스레드 끝을 기다리는 한도
        self.slot_filter = SlotFilter()
        self._stop = threading.Event()  # 켤 때마다 새로 (앞 스레드는 자기 것을 본다, R6-F6)
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        # {"world", "notes", "t", "src", "fits"} — t 는 화면 시각, fits 는 조각 ID → 맞춘 자세
        self._result: dict | None = None
        # 최근 화면들의 fits (새 것이 뒤). _result 를 버릴 때 같이 버린다 (옛 화면 자세를 쓰지 않게)
        self._fits_hist: collections.deque[dict] = collections.deque(maxlen=POSTURE_KEEP)
        self._last_t: float | None = None  # 마지막으로 계산한 화면의 시각
        self._moved_at = float("-inf")  # 팔이 움직이는 것을 마지막으로 본 벽시계 시각
        self.reason: str | None = off_reason if build is None else "작업대 보기를 기다리는 중이에요"
        self.running = False
        self.count = 0  # 결과를 만든 횟수
        self.last_ms: int | None = None
        self._gen = 0  # invalidate() 횟수 — 바뀌기 전 값으로 계산한 결과는 버린다
        self._filter_gen = 0
        self._changed_at = float("-inf")  # 마지막 invalidate() 벽시계 시각

    # ---------- 켜고 끄기 ----------
    def start(self) -> None:
        if self.build is None:
            return
        th = self._thread
        if th is not None and th.is_alive():
            return  # 돌고 있거나, 멈추는 중인 앞 스레드가 아직 계산 중 (끝난 뒤에 켠다)
        ev = threading.Event()
        self._stop = ev
        self.running = True
        self._thread = threading.Thread(target=self._run, args=(ev,), name="world", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        with self._lock:  # 결과 저장과 같은 잠금: 멈춘 뒤 앞 스레드가 결과를 내지 못한다
            self._stop.set()
            self._result = None
            self._fits_hist.clear()
        th = self._thread
        if th is not None and th is not threading.current_thread():
            th.join(timeout=self.join_s)
        if th is not None and th.is_alive():
            self.reason = "작업대 보기를 멈추는 중이에요 (계산이 끝나면 멈춰요)"
        else:
            self._thread = None
        self.running = False

    def invalidate(self, reason: str) -> None:
        """카메라 보정이 바뀜: 지금 결과 · 계산 중인 결과 · 칸 상태 연속을 모두 버린다."""
        with self._lock:
            self._gen += 1
            self._changed_at = self.wall()
            self._result = None
            self._fits_hist.clear()
            self._last_t = None
            self.reason = reason

    # ---------- 스레드 ----------
    def _run(self, ev: threading.Event) -> None:
        try:
            while not ev.is_set():
                try:
                    keep = self._step(ev)
                except Exception as e:  # 한 번이 안 돼도 계속 돈다 (그동안은 결과를 내지 않는다)
                    self._drop(f"작업대 보기 오류: {type(e).__name__}: {e}")
                    keep = True
                if not keep:
                    break
                self._rest(ev)
        finally:
            with self._lock:
                if self._stop is ev:
                    self.running = False
                    self._fits_hist.clear()
                    self._result = None  # 죽은 스레드의 결과는 낡아 간다 → 두뇌에 내지 않는다

    def _rest(self, ev: threading.Event) -> None:
        """다음 화면까지 쉬면서 poll_s 마다 팔 움직임을 본다 (찍는 사이 움직임을 놓치지 않게)."""
        end = time.monotonic() + self.period_s
        while not ev.wait(max(0.0, min(self.poll_s, end - time.monotonic()))):
            self._saw_moving()
            if time.monotonic() >= end:
                return

    def _drop(self, reason: str) -> None:
        """이번 화면을 쓰지 않음: 결과를 지우고 칸 상태 연속을 끊는다 (R6-F3)."""
        with self._lock:
            self._result = None
            self._fits_hist.clear()
        self.slot_filter = _restart_chain(self.slot_filter)
        self.reason = reason

    def _saw_moving(self) -> bool:
        try:
            moving = bool(self.moving())
        except Exception:  # 팔 상태를 못 읽으면 움직이는 것으로 (안전한 쪽)
            moving = True
        if moving:
            self._moved_at = max(self._moved_at, self.wall())
        return moving

    def _unusable(self, t: float, src: object) -> str | None:
        """화면 시각 t · 연결 src 로 만든 결과를 지금 못 쓰면 그 이유."""
        if self._saw_moving() or t <= self._moved_at + self.settle_s:
            return "팔이 움직이는 중이거나 움직인 뒤라 그 전 화면은 쓰지 않아요"
        if self.wall() - t > self.max_age_s:
            return "작업대 화면이 오래돼서 쓰지 않아요"
        s = self.source()
        if s is None or s is not src:
            return "위 카메라 연결이 끊기거나 바뀌어서 그 전 결과는 쓰지 않아요"
        return None

    def step(self) -> bool:
        """한 번 보기. 계속 돌아도 되면 True (모델 · 보정이 없으면 False — 다시 해도 소용없다)."""
        return self._step(None)

    def _step(self, ev: threading.Event | None) -> bool:
        gen = self._gen
        if self._filter_gen != gen:  # 옛 보정으로 확정한 칸 상태는 남기지 않는다
            self.slot_filter, self._filter_gen = SlotFilter(self.slot_filter.frames), gen
        src = self.source()  # 화면보다 먼저: 그 사이 다시 연결하면 결과를 버리게
        rgb, t = self.frame()
        if rgb is None or t is None or src is None:
            self._drop("위 카메라 화면이 없어요 (연결 · 카메라 확인)")
            return True
        if self.wall() - t > self.max_age_s:
            self._drop("위 카메라 화면이 멈췄어요 (오래된 화면은 쓰지 않아요)")
            return True
        if t <= self._changed_at:  # 보정이 바뀌기 전 화면은 새 값으로도 내지 않는다
            self._drop("카메라 보정이 바뀌어 새 화면을 기다려요")
            return True
        if t == self._last_t:
            return True  # 같은 화면은 다시 보지 않는다 (결과는 화면 시각으로 낡아 간다)
        if self._saw_moving() or t <= self._moved_at + self.settle_s:
            self._drop("팔이 움직이는 중이라 작업대를 보지 않아요")
            return True
        f = copy.deepcopy(self.slot_filter)  # 버리는 화면이 필터에 남지 않게 (R6-F3)
        t0 = time.perf_counter()
        try:
            res = self.build(rgb, timestamp=t, slot_filter=f)
        except (Unavailable, FileNotFoundError) as e:
            self._drop(f"작업대 보기를 못 해요: {e}")
            return False
        except Exception as e:
            self._drop(f"작업대 보기 오류: {type(e).__name__}: {e}")
            return True
        finally:
            del rgb  # 화면은 저장하지 않는다
        if gen != self._gen:
            return True  # 계산하는 사이 보정이 바뀜 (다음 화면부터 새 값)
        self._last_t = t
        ms = round((time.perf_counter() - t0) * 1000)
        if self.wall() - t > self.max_age_s:
            self._drop(f"작업대 계산이 느려서 결과가 낡았어요 ({ms} ms) — 쓰지 않아요")
            return True
        why = self._unusable(t, src)  # 계산하는 사이 팔이 움직임 · 카메라가 끊기거나 바뀜
        if why is not None:
            self._drop(why)
            return True
        world = res.world
        notes = list(res.notes)
        with self._lock:
            if ev is not None and ev.is_set():
                return False  # 멈춘 뒤 끝난 계산은 내지 않는다 (R6-F6)
            if gen != self._gen:
                return True
            fits = dict(getattr(res, "fits", None) or {})
            self._result = {"world": world, "notes": notes, "t": t, "src": src, "fits": fits}
            self._fits_hist.append(fits)
            self.slot_filter = f
            self.count += 1
            self.last_ms = ms
        self.reason = (
            None
            if world.get("valid")
            else "못 믿는 화면: " + (" · ".join(notes[:3]) or "이유 없음")
        )
        return True

    # ---------- 두뇌 ----------
    def _alive(self) -> bool:
        th = self._thread
        return th is None or th.is_alive()

    def latest(self) -> dict | None:
        """두뇌가 쓸 World State dict. 믿을 수 있는 결과가 없으면 None."""
        if not self._alive():
            return None
        with self._lock:
            r = self._result
        if r is None or self._unusable(r["t"], r["src"]) is not None:
            return None  # 낡음 · 팔이 움직이기 전 화면 · 카메라 끊김
        try:
            ex = self.extras()
        except Exception:
            return None
        return apply_extras(r["world"], ex)

    def observe(self) -> dict | None:
        """놓은 뒤 확인 · 다음 단계용 World State (R6-F1).

        부른 때까지 팔이 움직였다고 보고, 그 뒤 settle_s 지나 찍힌 화면으로 만든 valid 결과를
        max_age_s 까지 기다린다. 못 받으면 마지막 결과(valid=False 일 수 있음) 또는 None.
        """
        self._moved_at = max(self._moved_at, self.wall())
        end = time.monotonic() + self.max_age_s
        while True:
            w = self.latest()
            if (w is not None and w.get("valid")) or not self.running:
                return w
            if time.monotonic() >= end:
                return w
            time.sleep(self.poll_s)

    def posture(self, obj) -> tuple | None:
        """pick_place 의 posture 자리: 물건 → 비전이 맞춘 자세의 칸 (#16 · world_state 2장).

        최근 화면들(POSTURE_KEEP, 새 것부터)에서 같은 ID 의 맞춘 자세를 찾고, 그 자리 · 방향이
        물건(Skill 이 받은 World State)과 같을 때만 준다 — 다른 자리의 자세를 쓰지 않게.
        World State 의 자리는 그 화면 자세 값을 그대로 옮긴 것이라, 뒤에 새 화면이 들어와도
        Gate 가 본 화면의 자세를 찾는다 (#212 검증 1). 모르면 None.
        """
        with self._lock:
            hist = list(self._fits_hist)
        if isinstance(obj, dict):
            oid, pose, yaw = obj["id"], obj["pose_mm"], obj.get("yaw_deg")
        else:
            oid, pose, yaw = obj.id, obj.pose_mm, obj.yaw_deg
        if yaw is None:
            return None
        for fits in reversed(hist):
            fit = fits.get(oid)
            if fit is not None and _same_place(pose, yaw, fit):
                return tuple(fit.cells)
        return None

    def check(self, ws: dict) -> str | None:
        """Gate 가 본 World State 를 첫 Skill 직전에 다시 확인 (R6-F5). 못 쓰면 그 이유."""
        if not self._alive():
            return "작업대 보기가 멈췄어요"
        with self._lock:
            r = self._result
        if r is None:
            return self.reason or "작업대 결과가 없어요"
        t = float(ws.get("timestamp") or 0.0)
        if t <= self._changed_at:
            return "Gate 가 작업대를 본 뒤 카메라 보정이 바뀌었어요. 다시 말해 주세요"
        age = self.wall() - t
        if age > self.max_age_s:
            return f"Gate 가 본 작업대 화면이 {age:.1f}초 지나 낡았어요"
        return self._unusable(t, r["src"])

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
    놓은 뒤 확인(observe)은 할 수 없다 (샘플은 옮긴 결과를 모른다) → None → Skill 은 HOLD.
    """

    def __init__(
        self,
        world: dict,
        *,
        extras: Callable[[], dict] = dict,
        wall=time.time,
        max_age_s: float = 10.0,
    ):
        self.world, self.extras, self.wall, self.max_age_s = world, extras, wall, max_age_s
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

    def observe(self) -> dict | None:
        return None  # 샘플은 놓은 결과를 볼 수 없다

    def posture(self, obj) -> tuple | None:
        return None  # 샘플은 조각 자세를 맞추지 않았다 (Skill 기본 규칙을 씀)

    def check(self, ws: dict) -> str | None:
        age = self.wall() - float(ws.get("timestamp") or 0.0)
        return f"Gate 가 본 샘플이 {age:.1f}초 지나 낡았어요" if age > self.max_age_s else None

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
