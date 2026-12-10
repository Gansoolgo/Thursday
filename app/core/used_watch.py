"""수납칸에서 사라진 조각 판단 (시나리오 2단계 F2). 계산만 한다.

수납칸(zone "storage")에서 한 번 본 조각이 연속 N번 안 보이고, 그사이 로봇이 그 조각을 집지
않았으면 사람이 가져가 쓴 것으로 적는다. 가져간 순서를 남긴다.

하드웨어 · 두뇌 · 시계를 모른다. 호출하는 쪽(두뇌)이 새 World State 를 읽을 때마다 `update`를
부르고, 로봇이 집은 조각은 `robot_moved` 또는 `forget`으로 알려 준다. 전달 칸에서 사라진 조각
(`brain._watch_handover`)과 같은 규칙이다.

규칙
- 한 번 본 뒤부터만 센다. 수납칸에서 보인 조각만 지켜본다.
- 다시 보이면 센 수를 0으로 되돌린다.
- `valid=False` World State 는 세지 않는다 (센 수도 그대로). 같은 timestamp 를 다시 읽은 것도
  세지 않는다. timestamp 가 없으면 되풀이인지 알 수 없어 사라짐은 세지 않는다.
- 손에 가려진 것은 세지 않는다: 그 칸 가운데에서 `hand_near_mm` 안에 손이 보이면 처음부터 다시
  센다. 손 감지가 신선하지 않을 때(`hand_fresh=False`)도 다시 센다.
- 수납칸 밖 어디든 그 조각이 보이면(전달 칸 · 로봇이 놓은 자리 · 사람이 옮긴 자리) 가져가 쓴 것으로
  세지 않는다. 처음부터 다시 센다.
- 칸 정보(World State `slots`)에 지켜보던 칸이 없으면 손에 가렸는지 몰라서 다시 센다.
- 돌려놓음 (#234 E3): 부르는 쪽이 쓴 조각으로 센 것(`used`)이 수납칸에서 연속 N번 보이면
  (그 칸 가까이 손이 없고, 같은 규칙으로 센 판단만) `came_back()` 으로 알린다. 한 번 잘못 보인
  것으로 쓴 조각을 되돌리지 않게, 사라짐과 같은 N번을 쓴다.

인터페이스 (두뇌가 쓰는 법)
    watch = UsedWatch()
    # 새 World State 판단이 나올 때마다
    newly = watch.update(ws, hand_fresh=self._hand_fresh(), robot_moved=집는 중 · 쥔 조각)
    # 로봇이 그 조각을 집고 끝났다면 (쓴 조각 목록에서도 뺀다)
    watch.forget("soma_t")
    watch.used()  # ["soma_t", "soma_l"] 가져간 순서
    # 쓴 조각(손 · 전달 칸으로 건넨 것 포함)을 넘기면 수납칸에 돌아온 것을 알려 준다 (E3)
    watch.update(ws, hand_fresh=..., used=두뇌의 쓴 조각)
    watch.came_back()  # ["soma_t"] 이번 판단에서 돌아왔다고 정한 조각

`robot_moved` 는 로봇이 지금 집는 중이거나 쥔 조각 종류다. 그 조각은 지켜보던 것에서 빼고 이번
판단에서 지켜보지 않는다. 팔이 집어 올리는 동안 옛 판단이 아직 수납칸에 그 조각을 보여 주어도
다시 지켜보기 시작하지 않게, 조각을 집는 중인 동안은 판단마다 계속 넘겨 준다.
"""

from __future__ import annotations

import math
import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass

# brain.USED_MISSES · USED_HAND_NEAR_MM 과 같은 값 (전달 칸 규칙과 같아야 한다 — 시험이 확인).
USED_MISSES = 3
HAND_NEAR_MM = 100.0
STORAGE_ZONE = "storage"


@dataclass(frozen=True)
class UsedPiece:
    """가져가 쓴 조각 하나.

    - piece: 조각 종류 ("soma_t")
    - slot: 마지막으로 본 수납칸 ("S2")
    - order: 가져간 순서, 1부터. 조각이 빠져 목록이 줄어도 목록 안 순서(1부터)로 다시 매긴다.
    - missed_at: 처음 안 보인 판단의 timestamp (없으면 None)
    - decided_at: 쓴 조각으로 정한 판단의 timestamp (없으면 None)
    """

    piece: str
    slot: str
    order: int
    missed_at: float | None
    decided_at: float | None


@dataclass
class _Track:
    slot: str  # 마지막으로 본 수납칸
    misses: int = 0
    missed_at: float | None = None
    seq: int = 0  # 지켜보기 시작한 차례 (순서가 같을 때 가르는 용도)


def _piece_of(obj: dict) -> str | None:
    """World State 물건 → 조각 종류. cls 가 있으면 그것, 없으면 id 끝의 _숫자를 뗀다."""
    cls = obj.get("cls")
    if cls:
        return str(cls)
    oid = obj.get("id")
    return re.sub(r"_\d+$", "", str(oid)) if oid else None


def _hand_near(ws: dict, slot: dict, near_mm: float) -> bool:
    """칸 가까이에 손이 보이나. 손 · 칸 위치를 모르면 가까운 것으로 본다 (brain 과 같다)."""
    for h in ws.get("hands") or []:
        pose, center = h.get("pose_mm"), slot.get("center_mm")
        if not pose or not center or math.dist(pose[:2], center[:2]) < near_mm:
            return True
    return False


class UsedWatch:
    """수납칸에서 사라진 조각을 센다 (모듈 설명 참고)."""

    def __init__(
        self,
        misses: int = USED_MISSES,
        hand_near_mm: float = HAND_NEAR_MM,
        pieces: Collection[str] | None = None,
        zone: str = STORAGE_ZONE,
    ):
        """
        - misses: 연속 이만큼 안 보이면 쓴 조각 (기본 USED_MISSES, 1 이상)
        - hand_near_mm: 칸 가운데에서 이 안에 손이 있으면 손에 가린 것일 수 있어 세지 않는다
        - pieces: 지켜볼 조각 종류. None 이면 수납칸에서 보이는 모든 조각
        - zone: 수납칸의 zone 이름
        """
        if misses < 1:
            raise ValueError("misses 는 1 이상이어야 한다")
        self.misses = misses
        self.hand_near_mm = hand_near_mm
        self.pieces = None if pieces is None else frozenset(pieces)
        self.zone = zone
        self._track: dict[str, _Track] = {}
        self._used: list[UsedPiece] = []
        self._last_ts: float | None = None
        self._seq = 0
        self._back: dict[str, int] = {}  # 쓴 조각 → 수납칸에서 연속으로 보인 횟수 (E3)
        self._came_back: list[str] = []  # 마지막 update 에서 돌아왔다고 정한 조각

    # ---------- 읽기 ----------
    def used(self) -> list[str]:
        """가져가 쓴 조각 종류, 가져간 순서."""
        return [u.piece for u in self._used]

    def entries(self) -> list[UsedPiece]:
        """쓴 조각의 자세한 기록, 가져간 순서."""
        return list(self._used)

    def missing(self, piece: str) -> int:
        """지금 연속으로 안 보인 횟수 (지켜보지 않는 조각은 0)."""
        t = self._track.get(piece)
        return t.misses if t else 0

    def came_back(self) -> list[str]:
        """마지막 update 에서 수납칸에 돌아왔다고 정한 쓴 조각 (#234 E3). 읽으면 비운다."""
        out, self._came_back = self._came_back, []
        return out

    def watching(self) -> dict[str, str]:
        """지켜보는 조각 → 마지막으로 본 수납칸."""
        return {p: t.slot for p, t in self._track.items()}

    # ---------- 바꾸기 ----------
    def forget(self, piece: str) -> None:
        """로봇이 그 조각을 움직였다: 지켜보던 것 · 쓴 조각으로 적은 것을 지운다."""
        self._track.pop(piece, None)
        if any(u.piece == piece for u in self._used):
            self._used = [u for u in self._used if u.piece != piece]
            self._renumber()

    def reset(self) -> None:
        """처음 상태로 (새 작업 시작). 지켜보던 것 · 쓴 조각 · 읽은 timestamp 를 지운다."""
        self._track.clear()
        self._used.clear()
        self._last_ts = None
        self._seq = 0
        self._back.clear()
        self._came_back = []

    def update(
        self,
        ws: dict | None,
        *,
        hand_fresh: bool,
        robot_moved: Iterable[str] = (),
        used: Collection[str] = (),
    ) -> list[UsedPiece]:
        """새 World State 판단 하나를 읽는다. 이번에 새로 쓴 조각으로 정한 것을 순서대로 돌려준다.

        - ws: 두뇌의 World State dict (`slots` · `objects` · `hands` · `valid` · `timestamp`).
          None 이면 무시.
        - hand_fresh: 손 감지가 최근에 실제로 돌았나. False 면 칸이 가려졌는지 몰라서 센 수를
          모두 0으로.
        - robot_moved: 로봇이 지금 집는 중이거나 쥔 조각 종류 (모듈 설명 참고).
        - used: 부르는 쪽이 쓴 조각으로 센 조각 (돌려놓음 E3 를 볼 조각). 결과는 `came_back()`.
        """
        self._came_back = []
        busy = set(robot_moved)
        for piece in busy:
            self.forget(piece)
        if not hand_fresh:
            for t in self._track.values():
                t.misses, t.missed_at = 0, None
            self._back.clear()
            return []
        if not ws or not ws.get("valid", True):
            return []
        ts = ws.get("timestamp")
        if ts is not None and ts == self._last_ts:
            return []  # 같은 판단을 다시 읽음
        self._last_ts = ts
        slots = ws.get("slots") or {}
        objects = ws.get("objects") or []
        store_order = [sid for sid, s in slots.items() if s.get("zone") == self.zone]
        in_store = set(store_order)

        # 수납칸에 보이는 조각 · 수납칸 밖을 포함해 어디든 보이는 조각
        by_id = {o.get("id"): o for o in objects}
        in_slot: dict[str, str] = {}
        for sid in store_order:  # 칸 목록 순서 — 같은 입력이면 같은 차례가 되게
            occ = slots[sid].get("occupied_by")
            piece = _piece_of(by_id.get(occ) or {"id": occ}) if occ else None
            if piece:
                in_slot.setdefault(piece, sid)
        visible: set[str] = set()
        for o in objects:
            piece = _piece_of(o)
            if not piece:
                continue
            visible.add(piece)
            if o.get("slot_id") in in_store:
                in_slot[piece] = o["slot_id"]  # 물건 목록의 칸이 칸의 occupied_by 보다 먼저다

        self._count_back(set(used) - busy, in_slot, slots, ws, ts)

        # 수납칸에서 보임 → 지켜보기 시작 · 센 수 되돌리기 (쓴 조각이었어도 돌아왔으니 뺀다)
        for piece, sid in in_slot.items():
            if piece in busy or (self.pieces is not None and piece not in self.pieces):
                continue
            t = self._track.get(piece)
            if t is None:
                self._seq += 1
                self._track[piece] = _Track(slot=sid, seq=self._seq)
            else:
                t.slot, t.misses, t.missed_at = sid, 0, None
            if any(u.piece == piece for u in self._used):
                self._used = [u for u in self._used if u.piece != piece]
                self._renumber()

        # 안 보임 → 센다
        done: list[tuple[float, int, str, _Track]] = []
        for piece, t in list(self._track.items()):
            if piece in in_slot:
                continue
            slot = slots.get(t.slot)
            if (
                slot is None
                or piece in visible  # 수납칸 밖에서 보임 (집은 것 · 옮긴 것이지 가져간 것이 아니다)
                or _hand_near(ws, slot, self.hand_near_mm)
                or ts is None  # 같은 판단을 되풀이해 읽는지 알 수 없다
            ):
                t.misses, t.missed_at = 0, None
                continue
            t.misses += 1
            if t.misses == 1:
                t.missed_at = ts
            if t.misses >= self.misses:
                # 처음 안 보인 것이 먼저, 같으면 지켜보기 시작한 차례
                done.append((t.missed_at if t.missed_at is not None else 0.0, t.seq, piece, t))
        done.sort(key=lambda d: (d[0], d[1]))
        newly: list[UsedPiece] = []
        for _, _, piece, t in done:
            del self._track[piece]
            entry = UsedPiece(
                piece=piece,
                slot=t.slot,
                order=len(self._used) + 1,
                missed_at=t.missed_at,
                decided_at=ts,
            )
            self._used.append(entry)
            newly.append(entry)
        return newly

    def _count_back(self, used: set[str], in_slot: dict[str, str], slots, ws, ts) -> None:
        """쓴 조각이 수납칸에 연속 misses 번 보이면 돌아온 것 (E3). 칸 가까이 손 · timestamp
        없음이면 처음부터 다시 센다."""
        for piece in list(self._back):
            if piece not in used:
                del self._back[piece]
        for piece in sorted(used):
            sid = in_slot.get(piece)
            if (
                sid is None
                or ts is None
                or slots.get(sid) is None
                or _hand_near(ws, slots[sid], self.hand_near_mm)
            ):
                self._back.pop(piece, None)
                continue
            n = self._back.get(piece, 0) + 1
            if n >= self.misses:
                self._back.pop(piece, None)
                self._came_back.append(piece)
            else:
                self._back[piece] = n

    def _renumber(self) -> None:
        self._used = [
            UsedPiece(u.piece, u.slot, i, u.missed_at, u.decided_at)
            for i, u in enumerate(self._used, 1)
        ]
