"""판독기 주도 조립 계획 (spike: docs/intent/reader-led-assembly.md).

판독기가 다음 조각과 그 자리를 정해 점선으로 고정하고, 팔은 그 조각만 건네며, 사람은 점선대로만
놓는다. 이 파일은 계산만 한다 (팔 · 카메라 없음). 판독 스레드(app/ui/v2/cube.CubeLoop)가 판독을
넣고, 조립 흐름(app/core/assembly)이 무엇을 집을지 묻고 못 집은 조각을 알린다.

- shown   지금 점선으로 보이는 조각과 자리. 한 번 정하면 바꾸지 않는다 (못 집었을 때만 예외).
- queued  그다음 조각과 자리. 정해 두기만 하고 화면에는 안 보인다 (다른 팔이 미리 집는다).
- placed  놓인 조각 → 점선으로 보인 칸 그대로 (사람은 점선대로 놓는다). 판독기가 다르게 읽어도
          바꾸지 않는다 — 화면은 이 계획대로 쌓인다 (12/17 사용자: 판독 오류로 흔들리지 않게).
- placing 건넸지만 판독기가 아직 큐브에서 못 본 조각. 사람이 놓는 동안 화면 점선은 이 조각.
- delayed 못 집은 조각. 다른 조각이 있으면 뒤로 미룬다 (A 없이도 다음 조각이 남는 쪽만 뽑음).

칸은 해답 좌표 (soma.solutions 의 3×3×3, 0~2). 판독기는 "그 조각이 큐브에 보이나" 로만 쓴다
(다음 점선으로 넘어갈 때).
"""

from __future__ import annotations

import random
import threading
from dataclasses import dataclass

from app.core import soma

Cell = tuple[int, int, int]
PIECES = 7


@dataclass(frozen=True)
class Step:
    piece: str  # "soma_x"
    cells: frozenset  # 판독 좌표 칸
    forced: bool = False  # 미룬 조각밖에 남지 않아 고른 조각 (또 못 집으면 멈춤)


_SOLS: tuple = ()
_INDEX: dict[tuple[str, frozenset], frozenset[int]] = {}


def _sols() -> tuple:
    global _SOLS
    if not _SOLS:
        _SOLS = soma.solutions()
        index: dict[tuple[str, frozenset], set[int]] = {}
        for i, sol in enumerate(_SOLS):
            for p, c in sol.items():
                index.setdefault((p, frozenset(c)), set()).add(i)
        _INDEX.update({k: frozenset(v) for k, v in index.items()})
    return _SOLS


def _exact(state: dict[str, frozenset]) -> frozenset[int]:
    """state (해답 좌표) 를 모두 담은 해답 번호."""
    sols = _sols()
    out: frozenset[int] | None = None
    for p, c in state.items():
        got = _INDEX.get((p, frozenset(c)), frozenset())
        out = got if out is None else out & got
        if not out:
            return frozenset()
    return frozenset(range(len(sols))) if out is None else out


def ids(state: dict[str, frozenset]) -> frozenset[tuple[int, int, int]]:
    """state (해답 좌표) 와 맞는 해답 (0, 0, 해답 번호). 개수 = 이어지는 해답 수.

    (0, 0) 은 예전 판독 좌표로 옮겨 보던 자리 (12/17 아침) — 지금은 옮기지 않는다.
    """
    return frozenset((0, 0, i) for i in _exact(state))


def placements(state: dict[str, frozenset]) -> dict[str, list[frozenset]]:
    """state 다음에 놓을 수 있는 조각 → 자리들 (해답 좌표, 이어지는 해답 · 받침이 있는 것)."""
    sols = _sols()
    filled = frozenset().union(*state.values()) if state else frozenset()
    out: dict[str, set[frozenset]] = {}
    for dx, dy, i in ids(state):
        for p, c in sols[i].items():
            if p in state:
                continue
            cells = frozenset((x - dx, y - dy, z) for x, y, z in c)
            if soma.supported(cells, filled):
                out.setdefault(p, set()).add(cells)
    return {p: sorted(cs, key=sorted) for p, cs in sorted(out.items())}


class ReaderPlan:
    """판독기의 조립 계획. 두 스레드(판독 · 두뇌)에서 부르므로 잠금 안에서만 바꾼다."""

    def __init__(self, rng: random.Random | None = None):
        self.rng = rng or random.Random()
        self._lock = threading.RLock()
        self.reset()

    # ---------- 상태 ----------
    def reset(self) -> None:
        with self._lock:
            self.placed: dict[str, frozenset] = {}
            self.shown: Step | None = None
            self.queued: Step | None = None
            self.delayed: set[str] = set()
            self.stuck: str | None = None  # 또 못 집어 멈춘 조각
            self._hold_queue = False  # 미룬 조각을 미리 집다 또 못 집음 — 지금 조각이 놓일 때까지
            self._last_given: set[str] | None = None  # 지난 판독 때 건넨 조각들
            self._fresh: set[str] = set()  # 그 뒤 새로 건넨 조각 (점선을 넘길 근거)
            # 건넸지만 판독기가 아직 큐브에서 못 본 조각. 사람이 놓는 동안 화면 점선은 이 조각 —
            # 판독기가 보거나 팔이 다음 조각을 건네기 시작하면 다음 점선으로 (12/17 실물)
            self.placing: Step | None = None

    def restart(self) -> None:
        """조립을 (새로) 시작한다. 아무것도 놓기 전이면 화면에 띄운 첫 조각은 그대로 둔다."""
        with self._lock:
            if self.placed or self.stuck:
                self.reset()
                return
            self.queued, self.delayed, self._hold_queue = None, set(), False

    def unstick(self) -> None:
        """막힌 조각을 멈추지 않고 다시 집어 본다 (12/17 사용자: 대기 자리에서 다시 보고 집기).
        점선 · 미룸은 그대로 — 또 못 집으면 다시 "stuck" 이다."""
        with self._lock:
            self.stuck = None

    def resume(self) -> None:
        """멈춘 조립을 이어 간다 (사람이 "조립 시작"). 놓은 것 · 점선은 두고 막힘 · 미룸만 푼다."""
        with self._lock:
            self.stuck, self.delayed, self._hold_queue = None, set(), False
            if self.shown is not None and self.shown.forced:
                self.shown = Step(self.shown.piece, self.shown.cells)

    def done(self) -> bool:
        with self._lock:
            return len(self.placed) >= PIECES

    def current(self) -> str | None:
        """지금 점선 조각 (건넬 차례)."""
        with self._lock:
            return self.shown.piece if self.shown else None

    def wanted(self) -> list[str]:
        """팔이 집어 둘 조각: [지금 조각, 다음 조각] (정한 것만)."""
        with self._lock:
            return [s.piece for s in (self.shown, self.queued) if s is not None]

    def status(self) -> dict:
        """기록용 한 줄."""
        with self._lock:
            return {
                "shown": self.shown.piece if self.shown else None,
                "queued": self.queued.piece if self.queued else None,
                "placed": list(self.placed),
                "delayed": sorted(self.delayed),
                "stuck": self.stuck,
            }

    # ---------- 고르기 ----------
    def _choose(self, state: dict, available: set | None, prefer: set | None = None) -> Step | None:
        """state 다음 조각 · 자리를 랜덤으로 (조각은 똑같은 확률, 자리도 똑같은 확률).

        미룬 조각은 다른 후보가 없을 때만 (forced). 미룬 조각이 있으면 놓은 뒤에도 미룬 조각 말고
        다음 조각이 남는 자리만 뽑는다 (그런 자리가 없으면 아무 자리나).
        available: 지금 집을 수 있는 조각 (None 이면 모두). 미루지 않은 후보가 있는데 집을 수
        없으면 미룬 조각을 억지로 고르지 않고 None (기다림).
        prefer: 이 안에 후보가 있으면 그 안에서만 뽑는다 (다음 조각은 다른 팔 쪽 조각 — 두 팔이
        같이 일하고, 한 팔이 다음 조각을 쥔 채 지금 조각을 못 집는 일이 없게, 12/17).
        """
        opts = placements(state)
        normal = {p: cs for p, cs in opts.items() if p not in self.delayed}
        if normal:
            pick = {p: cs for p, cs in normal.items() if available is None or p in available}
            if not pick:
                return None
            if prefer:
                pick = {p: cs for p, cs in pick.items() if p in prefer} or pick
            if self.delayed:
                keep = {
                    p: [c for c in cs if self._leaves_other(state, p, c)] for p, cs in pick.items()
                }
                keep = {p: cs for p, cs in keep.items() if cs}
                pick = keep or pick
            piece = self.rng.choice(sorted(pick))
            return Step(piece, self.rng.choice(pick[piece]))
        late = {p: cs for p, cs in opts.items() if available is None or p in available}
        if not late:
            return None
        piece = self.rng.choice(sorted(late))
        return Step(piece, self.rng.choice(late[piece]), forced=True)

    def _leaves_other(self, state: dict, piece: str, cells: frozenset) -> bool:
        after = {**state, piece: cells}
        rest = [p for p in soma.SHAPES if p not in after]
        if all(p in self.delayed for p in rest):
            return True  # 미룬 조각만 남는다 — 어느 자리든 같다
        return any(p not in self.delayed for p in placements(after))

    def ensure(
        self,
        available: set | None = None,
        *,
        fresh: bool = False,
        queue: bool = True,
        prefer: set | None = None,
    ) -> None:
        """비어 있는 지금 조각 · 다음 조각을 정한다 (조립 흐름이 tick 마다 부름).

        available: 지금 집을 수 있거나 이미 쥔 · 집는 조각 (None 이면 모두).
        fresh: 아직 아무것도 집거나 건네지 않았다 — 띄워 둔 첫 조각을 팔이 집을 수 없으면
        (수납칸에 안 보임) 집을 수 있는 조각으로 다시 뽑는다.
        queue: 다음 조각도 정한다 (판독 스레드가 시작 전에 첫 점선만 띄울 때는 False).
        prefer: 다음 조각을 먼저 고를 조각 (지금 조각과 다른 팔 쪽, _choose).
        다음 조각은 화면에 안 보이므로, 그 조각이 집을 수 있는 조각에서 빠지면 다시 뽑는다.
        """
        with self._lock:
            if self.stuck or self.done():
                return
            if (
                fresh
                and not self.placed
                and self.shown is not None
                and available is not None
                and self.shown.piece not in available
            ):
                self.shown = self.queued = None
            if self.queued is not None and available is not None:
                if self.queued.piece not in available:
                    self.queued = None
            if self.shown is None:
                self.shown = self._choose(dict(self.placed), available)
                self.queued = None
            if self.shown is None or self.queued is not None or self._hold_queue or not queue:
                return
            if len(self.placed) + 1 >= PIECES:
                return
            after = {**self.placed, self.shown.piece: self.shown.cells}
            rest = None if available is None else set(available) - {self.shown.piece}
            self.queued = self._choose(after, rest, prefer)

    # ---------- 판독 ----------
    def observe(self, pieces: dict, given: set | None = None) -> bool:
        """새 판독 (조각 → 칸, 판독 좌표) 과 건넨 조각으로 계획을 넘긴다. 바뀌었으면 True.

        given (조립 흐름이 있을 때, 팔이 사람에게 건넨 조각): 지금 점선 조각을 새로 건네면 점선 칸
        그대로 놓인 것으로 보고, 팔은 다음 조각으로 넘어간다 (판독기가 늦게 알아봐도). 화면 점선은
        사람이 놓는 동안 그 조각 (placing) — 판독기가 큐브에서 보거나 팔이 다음 조각을 건네기
        시작하면 (presenting) 다음 조각 점선으로.
        given 이 None (조립 흐름 없음): 지금 점선 조각이 큐브에 보이면 놓인 것으로 본다.
        판독한 칸은 쓰지 않는다 — 놓인 칸은 늘 점선 칸 (12/17 사용자).
        """
        with self._lock:
            got = {p: frozenset(tuple(int(v) for v in c) for c in cs) for p, cs in pieces.items()}
            moved = False
            if given is not None:
                given = set(given)
                if self._last_given is not None:
                    self._fresh |= given - self._last_given
                self._fresh &= given  # 수납칸에 돌아와 쓴 조각에서 빠지면 지운다
                self._last_given = given
                while self.shown is not None and self.shown.piece in self._fresh:
                    piece = self.shown.piece
                    self._fresh.discard(piece)
                    self._advance()
                    self.placing = Step(piece, self.placed[piece])
                    moved = True
                if self.placing is not None and self.placing.piece in got:
                    self.placing = None  # 판독기가 놓인 것을 봤다 — 다음 점선으로
                    moved = True
                return moved
            while self.shown is not None and self.shown.piece in got:
                self._advance()
                moved = True
            return moved

    def _advance(self) -> None:
        """지금 점선 조각을 점선 칸 그대로 놓인 것으로 두고 다음으로."""
        piece = self.shown.piece
        self.placed[piece] = self.shown.cells
        self.delayed.discard(piece)
        nxt, self.shown, self.queued, self._hold_queue = self.queued, None, None, False
        if nxt is not None:
            self.shown = self._refit(nxt)

    def _refit(self, step: Step) -> Step | None:
        """놓인 모습에 맞게 다시 본 step: 칸이 맞으면 그대로, 아니면 같은 조각의 다른 자리
        (무작위), 놓을 자리가 없으면 None (팔이 든 조각은 수납칸으로 되돌린다)."""
        opts = placements(dict(self.placed)).get(step.piece) or []
        if step.cells in opts:
            return step
        return Step(step.piece, self.rng.choice(opts), step.forced) if opts else None

    def placed_view(self) -> dict[str, list[list[int]]]:
        """화면에 고정해 그릴 놓인 조각 {"soma_z": [[x, y, z], ...]} (점선이 아닌 것)."""
        with self._lock:
            skip = self.placing.piece if self.placing is not None else None
            return {
                p: sorted([x, y, z] for x, y, z in c) for p, c in self.placed.items() if p != skip
            }

    def ways(self) -> int:
        """놓인 조각으로 남은 해답 수."""
        with self._lock:
            return len(ids(self.placed))

    def presenting(self, piece: str) -> None:
        """팔이 piece 를 건네기 (손 · 전달 칸) 시작했다. 놓는 중인 다른 조각 점선은 거둔다."""
        with self._lock:
            if self.placing is not None and self.placing.piece != piece:
                self.placing = None

    def on_screen(self) -> str | None:
        """화면 점선 조각: 놓는 중인 조각, 없으면 다음에 건넬 조각."""
        with self._lock:
            step = self.placing or self.shown
            return step.piece if step else None

    def display(self) -> list[dict]:
        """화면 점선 [{"piece": "P", "cells": [[x, y, z], ...] (판독 좌표), "ways": n}] 또는 []."""
        with self._lock:
            if self.placing is not None:
                p = self.placing.piece
                cells = sorted([x, y, z] for x, y, z in self.placed.get(p, self.placing.cells))
                return [{"piece": p[5:].upper(), "cells": cells, "ways": len(ids(self.placed))}]
            if self.shown is None:
                return []
            cells = sorted([x, y, z] for x, y, z in self.shown.cells)
            ways = len(ids({**self.placed, self.shown.piece: self.shown.cells}))
            return [{"piece": self.shown.piece[5:].upper(), "cells": cells, "ways": ways}]

    # ---------- 못 집음 ----------
    def pick_failed(self, piece: str) -> str:
        """팔이 그 조각을 끝내 못 집었다 (조립 흐름이 알림).

        돌려주는 것:
        - "promoted" 지금 조각을 못 집음 → 다음 조각이 그 자리로 올라옴 (점선이 바뀜)
        - "dropped"  다음 조각을 새로 뽑아야 함 (쥔 조각이 계획에서 빠지면 조립 흐름이 되돌려 놓음)
        - "stuck"    미룬 조각밖에 없는데 또 못 집음 → 조립을 멈춘다
        - "ignored"  계획에 없는 조각 (미루기만 함)
        """
        with self._lock:
            if self.shown is not None and self.shown.piece == piece:
                if self.shown.forced:
                    self.stuck = piece
                    return "stuck"
                self.delayed.add(piece)
                nxt, self.shown, self.queued = self.queued, None, None
                if nxt is None:
                    return "dropped"
                opts = placements(dict(self.placed)).get(nxt.piece) or []
                if nxt.cells in opts:
                    self.shown = Step(nxt.piece, nxt.cells, nxt.forced)
                elif opts:  # 화면에 안 띄운 조각이라 자리는 새로 골라도 된다
                    self.shown = Step(nxt.piece, self.rng.choice(opts), nxt.forced)
                else:
                    return "dropped"
                return "promoted"
            if self.queued is not None and self.queued.piece == piece:
                self.delayed.add(piece)
                if self.queued.forced:
                    self._hold_queue = True  # 지금 조각이 놓인 뒤 지금 조각으로 다시 해 본다
                self.queued = None
                return "dropped"
            self.delayed.add(piece)
            return "ignored"
