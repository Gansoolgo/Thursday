"""건네는 동안 측면 카메라로 받는 손을 본다 — 화면을 모으는 쪽과 조립 흐름을 잇는다 (결정 20 · 22).

    give = SideGive(arms, rule, near_mm, running=..., palms=..., to_mm=...)
    give.feed(side_rgb, side_t, side_depth, hands)   # 측면 스레드, 새 화면마다 (wants() 인 동안)
    assembly.hand_top = give.hand_top                # 건네기 시작: 손 윗면 높이 (모르면 None)
    assembly.side_still = give.still                 # 위에서 손이 가려졌을 때: True 면 그대로

- 설정 (config/handover_band.yaml hand_height) 의 use · side_still 이 켜진 것만 답한다.
- 어느 쪽이든 모르면 None · False 다 (정한 높이로 놓기 · 놓지 않기).
- 시각은 모두 time.time (hub.frame_time 과 같음). 실물로 확인하지 않았다.
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable, Iterable

import numpy as np

from app.vision import soma_pose as sp
from app.vision.palm import PALM_UP
from app.vision.side_hand import SideHandWatcher

XY = tuple[float, float]
TOP_FRESH_S = 0.6  # 손 높이는 이 안에 찍힌 위 카메라 화면으로만 잰다 (runtime.PALM_LOOK_MAX_AGE_S)
TOP_TRIES = 3  # 새것부터 이만큼의 위 카메라 화면으로 재 본다
GIVE_MAX_S = 60.0  # 건네기 하나를 이만큼 지나면 끝난 것으로 본다 (측면 계산을 쉬게)


Top = tuple[sp.CameraModel, tuple[int, int]]  # 위 카메라 자세, 보정한 화면 크기 (너비, 높이)


def load_top_camera() -> Top | None:
    """위 카메라 자세 (보정 H 하나로 어림)와 화면 크기. 보정이 없으면 None."""
    from app.vision import world_state as vw

    H, size, _ = vw.load_top_h()
    return None if H is None or not size else (sp.CameraModel.from_homography(H, size), size)


class SideGive:
    """running(): 조립 중인가 — 마커 확인이 건네기보다 먼저 되게 조립하는 동안 측면 화면을 받는다.
    palms(): 최근 위 카메라 손바닥 결과 [(화면 시각, 손 목록 | None, 깊이 | None)], 오래된 것부터.
    to_mm(hand): 그 손바닥 → 조각을 놓을 곳 (매트 mm). 모르면 None.
    note(dict): 잰 결과 · 못 잰 이유를 기록에 남긴다."""

    def __init__(
        self,
        arms: Iterable[str],
        rule,
        near_mm: float,
        *,
        running: Callable[[], bool],
        palms: Callable[[], list[tuple]],
        to_mm: Callable[[dict], XY | None],
        note: Callable[[dict], object] = lambda _d: None,
        load_top: Callable[[], Top | None] = load_top_camera,
        watcher: Callable[[], SideHandWatcher] = SideHandWatcher,
        clock: Callable[[], float] = time.time,
    ):
        self.rule, self.near_mm = rule, near_mm
        self.running, self.palms, self.to_mm, self.note = running, palms, to_mm, note
        self.load_top, self.clock = load_top, clock
        # 팔마다 따로: 두 팔이 서로 다른 손에 건넬 수 있다
        self.watch = {a: watcher() for a in arms}
        self._lock = threading.Lock()
        self._gen = 0
        self._top: Top | None = None
        self._goal: dict[str, tuple[XY, float]] = {}  # 건네는 팔 → (놓을 곳, 시작한 시각)
        self._held: dict[str, tuple[XY, float]] = {}  # 그 건네기에서 손 윤곽을 저장한 팔

    def reset(self) -> None:
        """조립이 끝났거나 카메라를 다시 맞췄다: 모아 둔 것을 버린다."""
        with self._lock:
            self._gen += 1
            self._top = None
            self._goal, self._held = {}, {}
        for w in self.watch.values():
            w.reset()

    def wants(self) -> bool:
        """측면 화면을 받을 때인가."""
        return bool((self.rule.use or self.rule.side_still) and self.running())

    def _top_cam(self) -> Top | None:
        with self._lock:
            top, gen = self._top, self._gen
        if top is None:
            try:
                top = self.load_top()
            except Exception:  # 보정 파일이 망가졌거나 H 로 카메라 자세를 못 구함
                return None
            with self._lock:
                if gen != self._gen:
                    return None  # 읽는 사이 다시 맞췄다 — 옛 보정일 수 있다
                self._top = top
        return top

    def _hand_at(self, hands, goal: XY, size: tuple[int, int]) -> tuple[dict, float] | None:
        """놓을 곳에서 near_mm 안의 가장 가까운 위로 편 손바닥과 그 거리."""
        best = None
        for h in hands or ():
            if h.get("kind") not in PALM_UP or h.get("palm") is None or h.get("mask") is None:
                continue
            if np.shape(h["mask"]) != (size[1], size[0]):
                continue  # 보정한 화면 크기와 다르다 — 자세를 못 쓴다
            at = self.to_mm(h)
            if at is None:
                continue
            away = math.dist(at, goal)
            if away <= self.near_mm and (best is None or away < best[1]):
                best = (h, away)
        return best

    # ---------- 측면 스레드 ----------
    def feed(self, rgb, t: float, depth_mm, hands: list[dict]) -> None:
        """새 측면 화면 한 장과 거기서 찾은 손. 건네는 중이면 지금 손의 측면 윤곽도 저장한다."""
        for w in self.watch.values():
            w.feed(rgb, t, depth_mm, hands)
        if not self.rule.side_still:
            return
        with self._lock:
            goals = dict(self._goal)
        if not goals:
            return
        seen = [p for p in self.palms() if p[1] is not None]
        top = self._top_cam() if seen else None
        if top is None:
            return
        top_t, top_hands, _ = min(seen, key=lambda p: abs(p[0] - t))
        for arm, goal in goals.items():
            if self.clock() - goal[1] > GIVE_MAX_S:
                with self._lock:
                    if self._goal.get(arm) is goal:
                        self._goal.pop(arm)
                continue
            got = self._hand_at(top_hands, goal[0], top[1])
            if got is None:
                continue  # 가려졌거나 벗어남 — 앞에 저장한 윤곽을 그대로 둔다
            hand, away = got
            if self.watch[arm].hold(top[0], hand["mask"], hand["palm"], top_t, away) is None:
                with self._lock:
                    if self._goal.get(arm) is goal:
                        self._held[arm] = goal

    # ---------- 조립 흐름 (작업 스레드) ----------
    def hand_top(self, arm: str, goal: XY) -> float | None:
        """건네기 시작: 받을 손 윗면이 이보다 높지 않다고 보는 값 (매트 위 mm). 모르면 None."""
        if arm not in self.watch:
            return None
        goal = (float(goal[0]), float(goal[1]))
        now = self.clock()
        with self._lock:
            self._goal[arm] = (goal, now)
            self._held.pop(arm, None)  # 앞 건네기의 손과 섞지 않는다
        if not self.rule.use:
            return None
        top = self._top_cam()
        if top is None:
            self.note({"arm": arm, "why": "위 카메라 보정을 못 씀"})
            return None
        why = "위 카메라에 받을 손바닥이 없음"
        fresh = [p for p in self.palms() if p[1] is not None and 0 <= now - p[0] <= TOP_FRESH_S]
        for top_t, hands, depth in reversed(fresh[-TOP_TRIES:]):
            got = self._hand_at(hands, goal, top[1])
            if got is None:
                continue
            h = self.watch[arm].height(top[0], got[0]["mask"], got[0]["palm"], top_t, depth)
            if h.hi_mm is not None:
                self.note({"arm": arm, "hi_mm": round(h.hi_mm, 1), "by": h.source, "why": h.why})
                return float(h.hi_mm)
            why = h.why
        self.note({"arm": arm, "why": why})
        return None

    def still(self, arm: str, goal: XY) -> bool:
        """위에서 가려진 받을 손이 측면에서 보기에 그대로 있나. 모르면 False (놓지 않는다)."""
        if not self.rule.side_still or arm not in self.watch:
            return False
        with self._lock:
            held = self._held.get(arm)
        if held is None or math.dist(held[0], goal) > 1.0:
            return False  # 이 건네기에서 저장한 윤곽이 없다
        return self.watch[arm].still(self.clock(), self.near_mm).ok is True
