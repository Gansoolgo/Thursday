"""작업대별 "다음 것 고르기" — 조립 흐름이 쓰는 모양.

설계: docs/plan/hanbang-v2/next-piece-flow.md 1 · 3장.

조립 흐름(app/core/assembly.py)은 작업대가 무엇인지 모르고 이 모양만 쓴다.
- items: 작업대가 쓰는 것 전부.
- fixed_order: 순서가 정해진 공정인가 (시계 조립 = 예, 소마큐브 = 아니오).
- candidates(seq): 지금까지 쓴 순서 seq 다음에 쓸 수 있는 것 → 점수 (클수록 먼저).

팔 · 닿는 범위 · 거리는 여기서 보지 않는다 (조립 흐름 · Skill 이 본다).
이 파일은 계산만 한다 (팔 · 카메라 없음).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Protocol


class Workbench(Protocol):
    items: tuple[str, ...]
    fixed_order: bool

    def candidates(self, seq: Sequence[str]) -> dict[str, int]: ...


class SomaBench:
    """소마큐브: D-14 "다음 조각 고르기" — 이어지는 해답에서 다음에 놓을 수 있는 조각 · 해답 수.

    next_pieces: 테스트용으로 바꿔 끼울 수 있다 (기본 soma.next_pieces). memo=True 면 같은 순서는
    한 번만 계산한다 (soma 계산은 해답 2880개를 다 본다).
    이어지는 해답이 없으면 빈 dict.
    """

    fixed_order = False

    def __init__(
        self,
        next_pieces: Callable[[tuple[str, ...]], dict[str, int]] | None = None,
        items: Iterable[str] | None = None,
        memo: bool = True,
    ):
        if next_pieces is None or items is None:
            from app.core import soma
            from app.skills.grasp import SHAPES

            next_pieces = next_pieces or soma.next_pieces
            items = SHAPES if items is None else items
        self._next = next_pieces
        self.items = tuple(sorted(items))
        self._memo: dict[tuple, dict[str, int]] | None = {} if memo else None
        # 큐브 판독(#216)이 본 조각의 실제 칸 (조각 → 큐브 좌표 칸). 있으면 그 칸과 맞는 해답만 센다
        # (F6). 조립 흐름이 채우고 지운다
        self.seen: dict[str, frozenset] = {}

    def _count(self, seq: tuple[str, ...], strict: bool) -> dict[str, int]:
        if not self.seen:
            return dict(self._next(seq))
        from app.core import soma

        got = soma.next_pieces_seen(seq, dict(self.seen))
        if got or strict:
            return got
        # 판독한 모습과 맞는 해답이 없다 — 판독이 틀렸을 수 있으니 조각 종류만으로 이어 간다
        # (판독 연결 결정: "완성 불가" 는 말만 하고 건네기는 멈추지 않는다).
        # 판독한 조각은 놓은 것으로 본다
        rest = tuple(sorted(p for p in self.seen if p not in seq))
        return dict(self._next(seq + rest))

    def _get(self, seq: Sequence[str], strict: bool) -> dict[str, int]:
        key = (tuple(seq), frozenset(self.seen.items()), strict)
        if self._memo is None:
            try:
                return self._count(key[0], strict)
            except ValueError:
                return {}
        if key not in self._memo:
            try:
                got = self._count(key[0], strict)
            except ValueError:
                got = {}
            if len(self._memo) > 512:  # 조립 한 번에 나오는 순서는 많지 않다 — 넘치면 비운다
                self._memo.clear()
            self._memo[key] = got
        return dict(self._memo[key])

    def candidates(self, seq: Sequence[str]) -> dict[str, int]:
        """다음 후보. 판독(seen)과 맞는 해답이 없으면 조각 종류만으로 (seen 조각은 놓은 것으로)."""
        return self._get(seq, strict=False)

    def strict(self, seq: Sequence[str]) -> dict[str, int]:
        """판독(seen)과 맞는 해답만으로 센 다음 후보 (없으면 빈 dict — "완성 불가" 알림용)."""
        return self._get(seq, strict=True)


class SequenceBench:
    """정한 순서 공정 (예: 시계 조립 — 집게 → 드라이버 …).

    아직 안 쓴 것 중 순서가 가장 앞인 것 하나를 다음으로 본다.

    사람이 순서를 건너뛰어 써도 남은 것 중 가장 앞을 다음으로 본다.
    """

    fixed_order = True

    def __init__(self, order: Sequence[str]):
        if len(set(order)) != len(order) or not order:
            raise ValueError("정한 순서는 비어 있지 않고 같은 것이 두 번 나오면 안 됩니다")
        self.items = tuple(order)

    def candidates(self, seq: Sequence[str]) -> dict[str, int]:
        done = set(seq)
        for it in self.items:
            if it not in done:
                return {it: 1}
        return {}


def chain(
    bench: Workbench, used: Sequence[str], rest: Iterable[str]
) -> tuple[list[str], list[str]]:
    """쓴 순서 used 뒤에 rest(건넸지만 안 쓴 것 · 쥔 것, 그 순서)를 이어 붙인다.

    rest 중 그 자리에서 다음 후보가 아닌 것은 건너뛴다 (나중에 다시 보면 이어질 수 있다).
    돌려주는 것: (이어 붙인 줄, 건너뛴 것). 줄은 used 로 시작한다.
    """
    line = list(used)
    skipped: list[str] = []
    for p in dict.fromkeys(rest):
        if p in line:
            continue
        if p in bench.candidates(line):
            line.append(p)
        else:
            skipped.append(p)
    return line, skipped


@dataclass(frozen=True)
class Skip:
    """사람이 건너뛴 전달 칸 조각 하나와 그 처리 (next-piece-flow.md 3-3)."""

    piece: str
    slot: str  # 그 조각이 있는 전달 칸 id
    action: str  # "tell" (정한 순서 — 먼저 하라고 알림) | "ask" (안 쓰나요? 정리할까요?) | "none"


def skipped(
    bench: Workbench,
    used: Sequence[str],
    given: Sequence[tuple[str, str, int]],
) -> list[Skip]:
    """전달 칸에 남은 조각 중 사람이 건너뛴 것과 처리.

    given: 로봇이 건넨 순서대로 (조각, 건넨 곳 — 전달 칸 id 또는 "hand", 그때 쓴 조각 수).
    건너뜀 = 전달 칸 조각 X 가 아직 안 쓰였는데, X 를 건넨 뒤 사람이 쓴 조각 중 X 보다 늦게
    건넸거나 로봇이 건네지 않은 조각이 있다.
    """
    used_set = set(used)
    order = {p: i for i, (p, _, _) in enumerate(given)}
    out: list[Skip] = []
    for i, (piece, where, n_used) in enumerate(given):
        if where == "hand" or piece in used_set:
            continue
        later = [q for q in list(used)[n_used:] if order.get(q, len(given)) > i]
        if not later:
            continue
        if bench.fixed_order:
            action = "tell"
        else:
            action = "none" if piece in bench.candidates(used) else "ask"
        out.append(Skip(piece, where, action))
    return out


def slot_word(slot_id: str) -> str:
    """전달 칸 id → 말 ("H1" → "전달 칸 1")."""
    num = slot_id.removeprefix("H")
    return f"전달 칸 {num}" if num.isdigit() else f"전달 칸 {slot_id}"
