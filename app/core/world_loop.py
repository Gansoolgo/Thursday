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
- 팔 쪽별 믿음 (`sides`, 설정 safety.world_by_arm, 결정 1-3 · 1-4 · 2-1): 켜면 한 팔만 움직일 때
  결과를 버리지 않고, latest(by_arm=True) 로 물으면 valid=False 와 믿을 수 있는 팔 쪽
  (trusted_arms) 을 낸다. 움직이는 중에도 계산이 돈다. 끄면 (기본) 앞의 규칙 그대로다.
- 결과를 못 내는 까닭이 바뀔 때마다 `on_reason` 으로 알린다 (기록만 — 안전 판단과 무관).
  "loop" 는 보기 스레드가 버린 까닭, "read" 는 결과가 있는데 읽을 때 못 쓴 까닭이다.
  넘기는 값은 글 · 숫자뿐이다.
"""

from __future__ import annotations

import copy
import re
import threading
import time
from collections.abc import Callable, Collection

from app.core.types import ARM_IDS
from app.vision.world_state import ArmSides, SlotFilter

_SAME = object()  # source 를 안 줄 때: 늘 같은 연결

NOTES_LOGGED = 8  # 기록에 넘기는 notes 수
UNTRUSTED = "못 믿는 화면"
# valid=False 를 만드는 notes (app/vision/world_state.py) → 묶는 이름. 그 밖의 notes 는 참고 글이다.
_CAUSES = (
    ("확실하지 않은 검출", "칸에 확실하지 않은 검출"),
    ("3프레임", "칸 상태 바뀌는 중 (3프레임 규칙)"),
    ("움직이는 중에 찍은", "로봇이 움직이는 중에 찍은 사진"),
    ("조각 분할 실패", "조각 분할 실패"),
    ("카메라 사진 없음", "카메라 사진 없음"),
    ("사진 크기", "사진 크기가 보정 크기와 다름"),
    ("보정", "카메라 보정 문제"),
)


def reason_kind(reason: str | None, notes: list[str] = ()) -> str | None:
    """까닭 글 → 묶어서 셀 이름. 매번 바뀌는 숫자(ms · 점수 · 초)는 지운다. 정상이면 None."""
    if reason is None:
        return None
    if reason.startswith(UNTRUSTED):
        causes = [name for key, name in _CAUSES if any(key in n for n in notes)]
        return f"{UNTRUSTED}: " + (" + ".join(dict.fromkeys(causes)) or "그 밖")
    return re.sub(r"\d+\.\d+|\d+(?= ?ms)", "#", reason)


def _where(notes: list[str]) -> tuple:
    """valid=False 를 만든 notes 가 가리키는 칸 (칸이 달라지면 새로 기록한다)."""
    bad = " ".join(n for n in notes if any(key in n for key, _ in _CAUSES))
    return tuple(sorted(set(re.findall(r"\b[SH]\d+\b", bad))))


class Unavailable(Exception):
    """다시 해도 소용없는 문제 (모델 · 보정 파일 없음). 스레드를 멈추고 이유만 남긴다."""


def apply_extras(world: dict, extras: dict | None, moved: Collection[str] = ()) -> dict:
    """World State dict 에 지금 팔 상태 · 손 · 비상 정지를 채운다 (새 dict).

    움직이는 팔(MOVING)이 있으면 valid=False (interfaces 1장: 움직이는 중에는 못 믿는다).
    moved: 화면을 찍은 뒤 움직인 팔. MOVING 과 같이 보고 trusted_arms 에서도 뺀다.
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
    off = {a for a, r in (w.get("robots") or {}).items() if r.get("state") == "MOVING"}
    off |= set(moved)
    if off:
        w["valid"] = False
        if w.get("trusted_arms") is not None:
            known = off <= set(ARM_IDS)  # 어느 쪽인지 모르는 팔이면 양쪽 다 못 믿는다
            w["trusted_arms"] = [a for a in w["trusted_arms"] if known and a not in off]
    return w


def _restart_chain(f: SlotFilter) -> SlotFilter:
    """확정한 칸 상태만 남긴 새 필터 (바뀌는 중이던 연속 횟수는 버린다)."""
    g = SlotFilter(f.frames)
    g.stable = dict(f.stable)
    g.waiting = f.waiting | set(f._cand)
    g.sights = dict(f.sights)  # 팔이 움직인 뒤 가려 보여도 앞서 본 자세를 쓴다
    return g


SEES_ALL_KEEP = 3  # sees_all(): 최근 이만큼 화면에 모두 확실하지 않은 검출이 없어야 한다
POSTURE_KEEP = 64  # posture(): 최근 이만큼 화면의 맞춘 자세를 들고 있는다 (Gate 뒤 새 화면 대비)


class WorldLoop:
    """작업대 보기 스레드. `start()` · `stop()` · `latest()` · `observe()` · `check()` · `status()`.

    `why()` 는 지금 결과를 못 쓰는 까닭 (녹화 기록용).

    frame      () → (rgb | None, 받은 시각(time.time()) | None). 연결이 없으면 (None, None).
    build      (rgb, *, timestamp, slot_filter) → VisionResult (build_world_state 를 감싼 것).
               모델 · 보정이 없으면 Unavailable 또는 FileNotFoundError.
    extras     () → {"robots", "hands", "estop"} 지금 값. 읽을 때마다 부른다.
    moving     () → 팔이 움직이는 중인가 (지난번에 물은 뒤 움직였으면 True). 움직임을 본 시각
               + settle_s 까지 찍힌 화면은 보지 않고, 그런 화면으로 만든 결과는 내지 않는다.
               sides 를 쓸 때는 움직인 팔 이름들을 준다 (True 면 양쪽 다).
    sides      팔 쪽 나누기. 넘기면 팔 쪽별 믿음을 낸다 (위 설명). build 에 moving_arms 도 넘긴다.
    source     () → 지금 위 카메라 연결 (끊기면 None, 다시 연결하면 다른 값). 결과를 만든 연결이
               아니면 결과를 내지 않는다 (R6-F4).
    period_s   한 번 보는 주기 (설정 safety.world_period_s)
    max_age_s  화면 · 결과가 이보다 오래되면 쓰지 않는다 (설정 safety.world_fresh_s).
               observe() 가 새 결과를 기다리는 한도이기도 하다.
    settle_s   팔이 멈춘 뒤 이만큼 지나 찍힌 화면부터 쓴다 (카메라 지연 · 흔들림)
    on_reason  (까닭 | None, info) — 까닭의 종류(reason_kind)나 걸린 칸이 바뀔 때만 부른다.
               정상으로 돌아오면 None 으로 한 번. info: src("loop" | "read") · kind · frame_t ·
               ms · valid · notes · objects (read 는 robots 도). 여기서 난 오류는 무시한다.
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
        on_reason: Callable[[str | None, dict], None] | None = None,
        sides: ArmSides | None = None,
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
        self._fits: list[dict] = []  # 최근 화면들의 맞춘 자세 (오래된 것부터), posture() 용
        self._unsure: list[int] = []  # 최근 화면들의 확실하지 않은 검출 수, sees_all() 용
        self._last_t: float | None = None  # 마지막으로 계산한 화면의 시각
        self._moved_at = float("-inf")  # 팔이 움직이는 것을 마지막으로 본 벽시계 시각
        self.sides = sides
        self._arm_moved: dict[str, float] = {}  # 팔마다 그 시각 (sides 를 쓸 때만)
        self._slot_x: dict[str, float] = {}  # 칸 가운데 x (앞 결과에서)
        self._counted_t = float("-inf")  # 3프레임을 마지막으로 센 화면의 시각
        self.reason: str | None = off_reason if build is None else "작업대 보기를 기다리는 중이에요"
        self.running = False
        self.count = 0  # 결과를 만든 횟수
        self.last_ms: int | None = None
        self._gen = 0  # invalidate() 횟수 — 바뀌기 전 값으로 계산한 결과는 버린다
        self._filter_gen = 0
        self._changed_at = float("-inf")  # 마지막 invalidate() 벽시계 시각
        # 기록 (안전 판단에는 쓰지 않는다)
        self.on_reason = on_reason
        self._note_lock = threading.Lock()
        self._noted: tuple = (None, ())  # 마지막으로 알린 (kind, 칸)
        self._kind_since = 0.0
        self._totals: dict[str, list] = {}  # kind → [횟수, 끝난 구간의 초 합]
        self._read: tuple[str | None, str | None] = (None, None)  # (읽을 때 까닭, kind)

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
        self._notify(None, {"src": "loop", "kind": None, "start": True})  # 기록의 실행 경계
        self._thread = threading.Thread(target=self._run, args=(ev,), name="world", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        with self._lock:  # 결과 저장과 같은 잠금: 멈춘 뒤 앞 스레드가 결과를 내지 못한다
            self._stop.set()
            self._result = None
        th = self._thread
        if th is not None and th is not threading.current_thread():
            th.join(timeout=self.join_s)
        if th is not None and th.is_alive():
            self.reason = "작업대 보기를 멈추는 중이에요 (계산이 끝나면 멈춰요)"
        else:
            self._thread = None
        self.running = False
        if th is not None:  # 켠 적이 있을 때만 (기록만, 화면의 reason 은 그대로)
            self._note("작업대 보기를 멈췄어요")

    def invalidate(self, reason: str) -> None:
        """카메라 보정이 바뀜: 지금 결과 · 계산 중인 결과 · 칸 상태 연속을 모두 버린다."""
        with self._lock:
            self._gen += 1
            self._changed_at = self.wall()
            self._result = None
            self._fits = []  # 옛 보정으로 맞춘 자세는 쓰지 않는다
            self._unsure = []
            self._last_t = None
            self.reason = reason
        self._note(reason)

    # ---------- 기록 ----------
    def _notify(self, reason: str | None, info: dict) -> None:
        if self.on_reason is None:
            return
        try:
            self.on_reason(reason, info)
        except Exception:  # 기록이 안 돼도 보기 스레드 · 두뇌는 계속 돈다
            pass

    def _note(
        self,
        reason: str | None,
        *,
        frame_t: float | None = None,
        ms: int | None = None,
        world: dict | None = None,
        notes: list[str] = (),
    ) -> None:
        """보기 스레드의 까닭: 종류 · 칸이 바뀌면 알리고, 종류별 횟수 · 시간을 센다."""
        notes = list(notes)
        kind = reason_kind(reason, notes)
        key = (kind, _where(notes) if kind else ())
        with self._note_lock:
            if key == self._noted:
                return
            now = self.wall()
            old = self._noted[0]
            if kind != old:
                if old is not None:
                    self._totals[old][1] += max(0.0, now - self._kind_since)
                if kind is not None:
                    self._totals.setdefault(kind, [0, 0.0])[0] += 1
                self._kind_since = now
            self._noted = key
            self._notify(
                reason,
                {
                    "src": "loop",
                    "kind": kind,
                    "frame_t": None if frame_t is None else round(frame_t, 3),
                    "ms": ms,
                    "valid": None if world is None else bool(world.get("valid")),
                    "notes": notes[:NOTES_LOGGED],
                    "objects": None if world is None else len(world.get("objects") or []),
                },
            )

    def _note_read(self, reason: str | None, frame_t: float, robots: dict | None = None) -> None:
        """읽을 때의 까닭: 결과는 있는데 지금 못 쓰거나 valid=False 로 바뀜. 바뀔 때만 알린다."""
        kind = reason_kind(reason)
        with self._note_lock:
            changed = kind != self._read[1]
            self._read = (reason, kind)
            if not changed:
                return
            info = {"src": "read", "kind": kind, "frame_t": round(frame_t, 3)}
            if robots is not None:
                info["robots"] = {a: r.get("state") for a, r in robots.items()}
            self._notify(reason, info)

    def why(self) -> str | None:
        """지금 결과를 못 쓰거나 못 믿는 까닭 (마지막으로 본 것 기준, 새로 재지 않는다)."""
        if not self._alive():
            return self.reason or "작업대 보기가 멈췄어요"
        return self._read[0] or self.reason

    def _reason_totals(self) -> dict:
        with self._note_lock:
            now, cur = self.wall(), self._noted[0]
            return {
                k: {
                    "n": n,
                    "s": round(s + (max(0.0, now - self._kind_since) if k == cur else 0), 1),
                }
                for k, (n, s) in self._totals.items()
            }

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
                    self._result = None  # 죽은 스레드의 결과는 낡아 간다 → 두뇌에 내지 않는다

    def _rest(self, ev: threading.Event) -> None:
        """다음 화면까지 쉬면서 poll_s 마다 팔 움직임을 본다 (찍는 사이 움직임을 놓치지 않게)."""
        end = time.monotonic() + self.period_s
        while not ev.wait(max(0.0, min(self.poll_s, end - time.monotonic()))):
            self._saw_moving()
            if time.monotonic() >= end:
                return

    def _drop(self, reason: str, *, keep: bool = False, **seen) -> None:
        """이번 화면을 쓰지 않음: 결과를 지우고 칸 상태 연속을 끊는다 (R6-F3).

        keep: 앞 결과는 둔다 (팔 쪽별 믿음 — 읽을 때 움직인 팔 쪽만 뺀다).
        """
        if not keep:
            with self._lock:
                self._result = None
        self.slot_filter = _restart_chain(self.slot_filter)
        self.reason = reason
        self._note(reason, **seen)  # seen: frame_t · ms · world · notes (기록용)

    def _saw_moving(self) -> bool:
        try:
            moving = self.moving()
        except Exception:  # 팔 상태를 못 읽으면 움직이는 것으로 (안전한 쪽)
            moving = True
        if moving:
            self._mark_moved(moving)
        return bool(moving)

    def _mark_moved(self, who: bool | Collection[str]) -> None:
        now = self.wall()
        self._moved_at = max(self._moved_at, now)
        if self.sides is None:
            return
        arms = set(self.sides.arms)
        if not isinstance(who, bool) and set(who) <= arms:  # 모르는 팔이면 양쪽 다
            arms = set(who)
        for a in arms:
            self._arm_moved[a] = max(self._arm_moved.get(a, now), now)

    def _moved_since(self, t: float) -> set[str]:
        """화면 시각 t 를 못 믿게 움직인 팔 (sides 를 쓸 때만, 새로 재지 않는다)."""
        never = float("-inf")
        return {a for a in self.sides.arms if t <= self._arm_moved.get(a, never) + self.settle_s}

    def _unusable(self, t: float, src: object, arm: str | None = None) -> str | None:
        """화면 시각 t · 연결 src 로 만든 결과를 지금 못 쓰면 그 이유. arm: 그 팔 움직임만 본다."""
        moved = self._saw_moving() or t <= self._moved_at + self.settle_s
        if arm is not None and self.sides is not None:
            moved = arm not in self.sides.arms or arm in self._moved_since(t)
        if moved:
            return "팔이 움직이는 중이거나 움직인 뒤라 그 전 화면은 쓰지 않아요"
        return self._stale(t, src)

    def _stale(self, t: float, src: object) -> str | None:
        if self.wall() - t > self.max_age_s:
            return "작업대 화면이 오래돼서 쓰지 않아요"
        s = self.source()
        if s is None or s is not src:
            return "정면 카메라 연결이 끊기거나 바뀌어서 그 전 결과는 쓰지 않아요"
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
            self._drop("정면 카메라 화면이 없어요 (연결 · 카메라 확인)")
            return True
        if self.wall() - t > self.max_age_s:
            self._drop("정면 카메라 화면이 멈췄어요 (오래된 화면은 쓰지 않아요)", frame_t=t)
            return True
        if t <= self._changed_at:  # 보정이 바뀌기 전 화면은 새 값으로도 내지 않는다
            self._drop("카메라 보정이 바뀌어 새 화면을 기다려요", frame_t=t)
            return True
        if t == self._last_t:
            return True  # 같은 화면은 다시 보지 않는다 (결과는 화면 시각으로 낡아 간다)
        off: set[str] = set()  # 이 화면에서 못 믿는 팔 쪽 (sides 를 쓸 때만)
        if self._saw_moving() or t <= self._moved_at + self.settle_s:
            off = set() if self.sides is None else self._moved_since(t)
            if not off or len(off) == len(self.sides.arms):
                self._drop("팔이 움직이는 중이라 작업대를 보지 않아요", frame_t=t)
                return True
        more = {} if self.sides is None else {"moving_arms": frozenset(off)}
        f = copy.deepcopy(self.slot_filter)  # 버리는 화면이 필터에 남지 않게 (R6-F3)
        # 앞 화면 뒤에 움직인 팔 쪽은 연속을 끊는다 (화면 사이에 움직였다 멈춘 것도)
        moved = {a for a, m in dict(self._arm_moved).items() if m >= self._counted_t}
        f.forget([s for s, x in self._slot_x.items() if self.sides.of(x) in moved] if moved else [])
        t0 = time.perf_counter()
        try:
            res = self.build(rgb, timestamp=t, slot_filter=f, **more)
        except (Unavailable, FileNotFoundError) as e:
            self._drop(f"작업대 보기를 못 해요: {e}", frame_t=t)
            return False
        except Exception as e:
            self._drop(f"작업대 보기 오류: {type(e).__name__}: {e}", frame_t=t)
            return True
        finally:
            del rgb  # 화면은 저장하지 않는다
        if gen != self._gen:
            return True  # 계산하는 사이 보정이 바뀜 (다음 화면부터 새 값)
        self._last_t = t
        ms = round((time.perf_counter() - t0) * 1000)
        world = res.world
        notes = list(res.notes)
        seen = {"frame_t": t, "ms": ms, "world": world, "notes": notes}  # 기록용
        if self.wall() - t > self.max_age_s:
            self._drop(f"작업대 계산이 느려서 결과가 낡았어요 ({ms} ms) — 쓰지 않아요", **seen)
            return True
        why = self._unusable(t, src)  # 계산하는 사이 팔이 움직임 · 카메라가 끊기거나 바뀜
        if why is not None and off and self._moved_since(t) == off:
            why = self._stale(t, src)  # 이미 뺀 팔만 움직임
        if why is not None:
            keep = self.sides is not None and self._stale(t, src) is None
            self._drop(why, keep=keep, **seen)
            return True
        with self._lock:
            if ev is not None and ev.is_set():
                return False  # 멈춘 뒤 끝난 계산은 내지 않는다 (R6-F6)
            if gen != self._gen:
                return True
            fits = dict(getattr(res, "fits", None) or {})
            self._result = {"world": world, "notes": notes, "t": t, "src": src, "fits": fits}
            self._fits.append(fits)
            del self._fits[:-POSTURE_KEEP]
            unsure = int(getattr(res, "unsure", 1))  # 수를 모르면 있는 것으로
            if unsure or not off:  # 한쪽만 본 화면은 "없음" 의 근거로 세지 않는다
                self._unsure.append(unsure)
                del self._unsure[:-SEES_ALL_KEEP]
            self.slot_filter = f
            self._slot_x = {s: q["center_mm"][0] for s, q in world.get("slots", {}).items()}
            self._counted_t = t
            self.count += 1
            self.last_ms = ms
        self.reason = (
            None
            if world.get("valid")
            else f"{UNTRUSTED}: " + (" · ".join(notes[:3]) or "이유 없음")
        )
        self._note(self.reason, **seen)
        return True

    # ---------- 두뇌 ----------
    def _alive(self) -> bool:
        th = self._thread
        return th is None or th.is_alive()

    def latest(self, by_arm: bool = False) -> dict | None:
        """두뇌가 쓸 World State dict. 믿을 수 있는 결과가 없으면 None.

        by_arm (sides 를 쓸 때만): 한 팔만 움직였을 때도 낸다 — valid=False, trusted_arms = 안
        움직인 팔 쪽. 안 주면 전처럼 None (valid 만 보는 쪽이 새 화면을 계속 기다리게).
        """
        if not self._alive():
            return None
        with self._lock:
            r = self._result
        if r is None:
            self._read = (None, None)  # 까닭은 보기 스레드 쪽(reason)에 있다
            return None
        # 팔마다 묻는 값은 까닭을 기록하지 않는다 — 보통으로 묻는 쪽과 번갈아 바뀌어 기록이 쌓인다
        note = (lambda *_a: None) if by_arm else self._note_read
        why = self._unusable(r["t"], r["src"])
        off: set[str] = set()
        if why is not None and by_arm and self.sides is not None:
            off = self._moved_since(r["t"])
            if set(r["world"].get("trusted_arms") or ()) - off:
                why = self._stale(r["t"], r["src"])
        if why is not None:
            note(why, r["t"])
            return None  # 낡음 · 팔이 움직이기 전 화면 · 카메라 끊김
        try:
            ex = self.extras()
        except Exception as e:
            note(f"팔 · 손 상태를 못 읽어요: {type(e).__name__}", r["t"])
            return None
        w = apply_extras(r["world"], ex, off)
        if self.sides is not None:  # 읽는 순간에만 잡힌 움직임도 남긴다 (다음에 앞 화면을 안 믿게)
            now = {a for a, q in (w.get("robots") or {}).items() if q.get("state") == "MOVING"}
            if now:
                self._mark_moved(now)
        flipped = r["world"].get("valid") and not w.get("valid")
        why = "읽을 때 팔이 MOVING 이라 valid=False" if flipped else None
        note(why, r["t"], w.get("robots") if flipped else None)
        return w

    def observe(self, arm: str | None = None, cancelled=None) -> dict | None:
        """놓은 뒤 확인 · 다음 단계용 World State (R6-F1).

        부른 때까지 팔이 움직였다고 보고, 그 뒤 settle_s 지나 찍힌 화면으로 만든 valid 결과를
        max_age_s 까지 기다린다. 못 받으면 마지막 결과(valid=False 일 수 있음) 또는 None.
        arm (sides 를 쓸 때만): 그 팔만 움직였다고 보고, 그 팔 쪽을 믿을 수 있고 그쪽 칸이 모두
        확정될 때까지만 기다린다 (다른 팔은 움직이고 있어도 된다).
        cancelled(): True 면 (정지 · 앱 끄기) 기다리지 않고 None.
        """
        arm = None if self.sides is None else arm
        self._mark_moved(True if arm is None else {arm})
        end = time.monotonic() + self.max_age_s
        while True:
            if cancelled is not None and cancelled():
                return None
            w = self.latest(by_arm=arm is not None)
            if (w is not None and self._settled(w, arm)) or not self.running:
                return w
            if time.monotonic() >= end:
                return w
            time.sleep(self.poll_s)

    def _settled(self, w: dict, arm: str | None) -> bool:
        if arm is None:
            return bool(w.get("valid"))
        mine = [
            s for s in w["unsettled_slots"] if self.sides.of(w["slots"][s]["center_mm"][0]) == arm
        ]
        return arm in w["trusted_arms"] and not mine

    def posture(self, obj) -> tuple | None:
        """pick_place 의 posture 자리: 물건 → 비전이 맞춘 자세의 칸 (#16 · world_state 2장).

        물건(Skill 이 받은 World State)을 만든 화면의 맞춘 자세를 쓴다: 최근 화면들에서 같은 ID 에
        자리 · 방향이 똑같은(그 화면에서 나온) 것을 찾는다. Gate 뒤 새 화면이 들어와 자세가 조금
        흔들려도 그 World State 의 화면을 찾는다. 없으면 None (다른 화면의 자세는 쓰지 않음).
        """
        if isinstance(obj, dict):
            oid, pose, yaw = obj["id"], obj["pose_mm"], obj.get("yaw_deg")
        else:
            oid, pose, yaw = obj.id, obj.pose_mm, obj.yaw_deg
        if yaw is None:
            return None
        want = (*(float(v) for v in pose), float(yaw))
        with self._lock:
            history = list(self._fits)
        for fits in reversed(history):
            fit = fits.get(oid)
            if fit is not None and (*map(float, fit.pose_mm), float(fit.yaw_deg)) == want:
                return tuple(fit.cells)
        return None

    def sees_all(self) -> bool:
        """최근 화면들에 확실하지 않아 뺀 검출이 없었나 (칸 밖 포함). 결과가 없으면 False.

        집은 조각을 덜 들고 (결정 13) 갈 때만 쓴다 — World State 에 없는 물체가 길에 있을 수 있으면
        예전처럼 50mm 를 다 든다. 카메라가 아예 못 본 물체는 여기서도 모른다.
        """
        with self._lock:
            return bool(self._unsure) and not any(self._unsure)

    def check(self, ws: dict, arm: str | None = None) -> str | None:
        """Gate 가 본 World State 를 첫 Skill 직전에 다시 확인 (R6-F5). 못 쓰면 그 이유.

        arm (sides 를 쓸 때만): 쓸 팔. 그 팔 쪽을 믿을 수 있으면 다른 팔은 움직여도 된다.
        """
        if not self._alive():
            return "작업대 보기가 멈췄어요"
        with self._lock:
            r = self._result
        if r is None:
            return self.reason or "작업대 결과가 없어요"
        t = float(ws.get("timestamp") or 0.0)
        if t <= self._changed_at:
            return "가드레일이 작업대를 본 뒤 카메라 보정이 바뀌었어요. 다시 말해 주세요"
        age = self.wall() - t
        if age > self.max_age_s:
            return f"가드레일이 본 작업대 화면이 {age:.1f}초 지나 낡았어요"
        if arm is not None and self.sides is not None and arm not in (ws.get("trusted_arms") or ()):
            return "그 팔 쪽 작업대를 믿을 수 없는 화면이에요"
        return self._unusable(t, r["src"], arm)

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
        out["reasons"] = self._reason_totals()  # 까닭별 횟수 · 누적 초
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

    def latest(self, by_arm: bool = False) -> dict | None:
        w = apply_extras(self.world, self.extras())
        w["timestamp"] = float(self.wall())
        return w

    def observe(self, arm: str | None = None, cancelled=None) -> dict | None:
        return None  # 샘플은 놓은 결과를 볼 수 없다

    def posture(self, obj) -> tuple | None:
        return None  # 샘플은 조각 자세를 맞추지 않았다 (Skill 기본 규칙을 씀)

    def sees_all(self) -> bool:
        return True  # 손으로 쓴 샘플 — 적힌 물체가 전부다

    def check(self, ws: dict, arm: str | None = None) -> str | None:
        age = self.wall() - float(ws.get("timestamp") or 0.0)
        return f"가드레일이 본 샘플이 {age:.1f}초 지나 낡았어요" if age > self.max_age_s else None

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
