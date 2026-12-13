"""소마큐브 해답과 조립 순서 (D-14, Issue #16).

- 해답: 조각 7개로 3×3×3 정육면체를 채우는 모든 방법. 돌리고 뒤집은 것까지 모두 세면 11520가지,
  돌리기만 같은 것으로 보면 480가지, 뒤집기(거울)까지 같게 보면 240가지 (널리 알려진 수).
- 조립 순서: 바닥부터 쌓는다. 조각을 놓을 때 그 조각의 바닥에 닿지 않은 칸은 모두
  바로 아래 칸이 이미 차 있어야 한다 (앞서 놓은 조각이든 그 조각 자신이든).
  받침 없이 뜨는 칸이 없어야
  "놓은 조각이 스스로 버틴다" (D-14 7번).
- 실제 작업대에서 큐브는 바닥에 놓이므로, 위아래가 정해진 해답(세로축으로 돌린 것만 같게 봄)을 쓴다.

로봇을 움직이지 않는다. 조각 모양은 app/skills/grasp.py 의 SHAPES 를 쓴다.
"""

from __future__ import annotations

import itertools
from functools import cache

from app.skills.grasp import SHAPES

Cell = tuple[int, int, int]
Solution = dict[str, frozenset[Cell]]  # 조각 이름 → 차지한 칸
N = 3
CUBE = frozenset(itertools.product(range(N), repeat=3))


def _rotations() -> list[tuple[tuple[int, ...], tuple[int, ...]]]:
    """정육면체를 돌리는 24가지 (축 바꾸기 + 부호, 행렬식 +1)."""
    out = []
    for perm in itertools.permutations(range(3)):
        for signs in itertools.product((1, -1), repeat=3):
            m = [[0] * 3 for _ in range(3)]
            for i, p in enumerate(perm):
                m[i][p] = signs[i]
            det = (
                m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
                - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
                + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0])
            )
            if det == 1:
                out.append((perm, signs))
    return out


ROTATIONS = _rotations()


def _rotate(cells, rot) -> tuple[Cell, ...]:
    perm, signs = rot
    return tuple(tuple(signs[i] * c[perm[i]] for i in range(3)) for c in cells)  # type: ignore[misc]


def _normalize(cells) -> frozenset[Cell]:
    mins = [min(c[i] for c in cells) for i in range(3)]
    return frozenset((c[0] - mins[0], c[1] - mins[1], c[2] - mins[2]) for c in cells)


@cache
def placements(piece: str) -> tuple[frozenset[Cell], ...]:
    """조각 하나를 3×3×3 안에 놓는 모든 자리 (돌리기 24 × 옮기기, 겹치는 것은 하나로)."""
    shapes = {_normalize(_rotate(SHAPES[piece], r)) for r in ROTATIONS}
    out = set()
    for s in shapes:
        size = [max(c[i] for c in s) + 1 for i in range(3)]
        for d in itertools.product(*(range(N - size[i] + 1) for i in range(3))):
            out.add(frozenset((c[0] + d[0], c[1] + d[1], c[2] + d[2]) for c in s))
    return tuple(sorted(out, key=sorted))


@cache
def solutions() -> tuple[Solution, ...]:
    """모든 해답 (돌리고 뒤집은 것 모두 포함, 11520가지). 처음 한 번 1~2초, 그 뒤로는 저장된 값."""
    pieces = sorted(SHAPES)
    by_cell: dict[Cell, list[tuple[str, frozenset[Cell]]]] = {c: [] for c in CUBE}
    for p in pieces:
        for pl in placements(p):
            for c in pl:
                by_cell[c].append((p, pl))
    order = sorted(CUBE)
    out: list[Solution] = []
    used: dict[str, frozenset[Cell]] = {}
    filled: set[Cell] = set()

    def dfs() -> None:
        if len(used) == len(pieces):
            out.append(dict(used))
            return
        cell = next(c for c in order if c not in filled)  # 아직 빈 첫 칸을 반드시 채운다
        for p, pl in by_cell[cell]:
            if p in used or not pl.isdisjoint(filled):
                continue
            used[p] = pl
            filled.update(pl)
            dfs()
            filled.difference_update(pl)
            del used[p]

    dfs()
    return tuple(out)


def _key(sol: Solution) -> frozenset:
    return frozenset((p, cells) for p, cells in sol.items())


def _turn_z(sol: Solution, k: int) -> Solution:
    """세로축(z)으로 90° × k 돌림 (큐브 가운데 기준)."""

    def t(c: Cell) -> Cell:
        x, y, z = c
        for _ in range(k):
            x, y = N - 1 - y, x
        return (x, y, z)

    return {p: frozenset(t(c) for c in cells) for p, cells in sol.items()}


@cache
def builds() -> tuple[Solution, ...]:
    """작업대에서 쌓는 해답: 위아래는 구별하고, 세로축으로 돌린 것만 같게 본다.

    11520 / 4 = 2880가지.
    """
    seen, out = set(), []
    for sol in solutions():
        if _key(sol) in seen:
            continue
        for k in range(4):
            seen.add(_key(_turn_z(sol, k)))
        out.append(sol)
    return tuple(out)


def supported(cells: frozenset[Cell], filled: set[Cell] | frozenset[Cell]) -> bool:
    """이 조각을 지금 놓으면 뜨는 칸 없이 버티는가 (바닥이거나 바로 아래가 차 있음)."""
    return all(z == 0 or (x, y, z - 1) in filled or (x, y, z - 1) in cells for x, y, z in cells)


def next_pieces(placed: list[str] | tuple[str, ...] = ()) -> dict[str, int]:
    """지금까지 놓은 조각(순서대로) 다음에 놓을 수 있는 조각 → 그렇게 이어지는 해답 수.

    D-14 "다음 조각 고르기"의 후보. 놓은 조각의 실제 자리 · 방향은 보지 않고 순서만 본다
    (자리까지 맞추는 것은 카메라가 놓인 모습을 볼 때 · 3단계).
    """
    out: dict[str, int] = {}
    for sol in builds():
        filled: set[Cell] = set()
        ok = True
        for p in placed:
            if p not in sol or not supported(sol[p], filled):
                ok = False
                break
            filled |= sol[p]
        if not ok:
            continue
        for p, cells in sol.items():
            if p not in placed and supported(cells, filled):
                out[p] = out.get(p, 0) + 1
    return out


@cache
def pair_weights() -> dict[tuple[str, str], float]:
    """(앞 조각, 바로 다음 조각) → 조립 한 번에 그 둘이 연달아 나올 기대 횟수.

    모든 쌓기 해답(builds)의 가능한 쌓는 순서 전부를 똑같은 확률로 보고 센다.
    조합 2^7 = 128개 상태로 세므로 순서를 하나하나 늘어놓지 않는다. 합은 6 (순서 하나에 이웃 6쌍).
    """
    pieces = sorted(SHAPES)
    full = (1 << len(pieces)) - 1
    total_orders = 0
    pair: dict[tuple[str, str], float] = {}
    for sol in builds():
        cells = [sol[p] for p in pieces]

        def can_add(mask: int, i: int, cells=cells) -> bool:
            filled = set().union(*(cells[j] for j in range(len(pieces)) if mask >> j & 1))
            return supported(cells[i], filled)

        add = {
            (m, i): can_add(m, i)
            for m in range(full + 1)
            for i in range(len(pieces))
            if not m >> i & 1
        }
        # ends[m][i]: 집합 m 을 놓는 순서 중 i 로 끝나는 수, rest[m]: m 에서 끝까지 가는 순서 수
        ends = [[0] * len(pieces) for _ in range(full + 1)]
        for i in range(len(pieces)):
            if add[(0, i)]:
                ends[1 << i][i] = 1
        for m in range(1, full + 1):
            for i in range(len(pieces)):
                if ends[m][i]:
                    for j in range(len(pieces)):
                        if not m >> j & 1 and add[(m, j)]:
                            ends[m | 1 << j][j] += ends[m][i]
        rest = [0] * (full + 1)
        rest[full] = 1
        for m in range(full - 1, -1, -1):
            rest[m] = sum(
                rest[m | 1 << j] for j in range(len(pieces)) if not m >> j & 1 and add[(m, j)]
            )
        total_orders += rest[0]
        for m in range(1, full + 1):
            for i in range(len(pieces)):
                if not ends[m][i]:
                    continue
                for j in range(len(pieces)):
                    if not m >> j & 1 and add[(m, j)]:
                        k = (pieces[i], pieces[j])
                        pair[k] = pair.get(k, 0) + ends[m][i] * rest[m | 1 << j]
    return {k: v / total_orders for k, v in sorted(pair.items())}


def next_pieces_seen(
    placed: list[str] | tuple[str, ...], seen: dict[str, frozenset[Cell]]
) -> dict[str, int]:
    """next_pieces 와 같되, 큐브 판독(#216)이 본 조각의 실제 칸과 맞는 해답만 센다 (F6, B7 · B14).

    seen: 조각 이름 → 그 조각이 차지한 칸 (큐브 좌표, 판독 결과). seen 의 조각은 놓은 것으로 본다
    (placed 에 없으면 뒤에 붙인다). 판독한 칸은 큐브를 실제로 놓은 방향 그대로라서, 세로축으로
    돌린 것을 같게 보는 builds() 가 아니라 모든 방향(solutions)에서 찾는다. 그래서 해답 수는
    next_pieces 와 단위가 다르다 (조각끼리 비교에만 쓴다). seen 이 비면 next_pieces 와 같다.
    맞는 해답이 없으면 빈 dict.

    - seen 의 조각은 이미 실제로 쌓여 있으므로 받침 순서를 따지지 않는다. placed 순서는 건넨 순서라
      실제로 쌓은 순서와 다를 수 있다 (A 를 먼저 건넸어도 B 위에 얹으면 A 가 떠 보인다).
      seen 에 없는 placed 조각만 그 순서로, seen 칸 위에 받침을 본다.
    - 큐브가 덜 찼을 때 판독기의 3×3 격자는 실제 큐브 자리에서 칸 단위로 밀려 있을 수 있다
      (화면용 app/ui/v2/cube.next_moves 와 같은 까닭). 그래서 seen 전체를 x · y 로 같이 옮겨 보며
      맞는 해답을 모두 센다.
    """
    if not seen:
        return next_pieces(placed)
    key = frozenset((p, frozenset(c)) for p, c in seen.items())
    return dict(_next_seen(tuple(placed), key))


@cache
def _sol_index() -> dict[tuple[str, frozenset[Cell]], frozenset[int]]:
    """(조각, 칸) → 그 조각이 그 칸에 있는 해답 번호 (solutions() 기준)."""
    idx: dict[tuple[str, frozenset[Cell]], set[int]] = {}
    for i, sol in enumerate(solutions()):
        for p, c in sol.items():
            idx.setdefault((p, c), set()).add(i)
    return {k: frozenset(v) for k, v in idx.items()}


def _shifted(want: dict[str, frozenset[Cell]]) -> list[dict[str, frozenset[Cell]]]:
    """want 전체를 x · y 로 칸 단위만큼 같이 옮긴 것들 (3×3×3 안에 드는 것만, 안 옮긴 것 먼저)."""
    out = []
    steps = sorted(itertools.product(range(-2, 3), repeat=2), key=lambda d: (d != (0, 0), d))
    for dx, dy in steps:
        mv = {p: frozenset((x + dx, y + dy, z) for x, y, z in c) for p, c in want.items()}
        if all(0 <= v < N for c in mv.values() for x, y, _ in c for v in (x, y)):
            out.append(mv)
    return out


@cache
def _next_seen(seq: tuple[str, ...], seen: frozenset) -> tuple[tuple[str, int], ...]:
    want = dict(seen)
    rest = [p for p in seq if p not in want]  # 건넸지만 판독이 큐브에서 못 본 조각 (건넨 순서)
    sols, idx = solutions(), _sol_index()
    out: dict[str, int] = {}
    for mv in _shifted(want):
        ids: frozenset[int] | None = None
        for p, c in mv.items():
            got = idx.get((p, c), frozenset())
            ids = got if ids is None else ids & got
            if not ids:
                break
        for i in sorted(ids or ()):
            sol = sols[i]
            filled: set[Cell] = set().union(*mv.values())
            ok = True
            for p in rest:
                if p not in sol or not supported(sol[p], filled):
                    ok = False
                    break
                filled |= sol[p]
            if not ok:
                continue
            for p, cells in sol.items():
                if p not in want and p not in seq and supported(cells, filled):
                    out[p] = out.get(p, 0) + 1
    return tuple(sorted(out.items()))


@cache
def _consistent(seq: tuple[str, ...]) -> tuple[tuple[int, frozenset[Cell]], ...]:
    """이 순서로 놓을 수 있는 쌓기 해답들 (해답 번호, 놓은 뒤 찬 칸).

    앞 순서 결과를 이어 써서 빠르다.
    """
    if not seq:
        return tuple((i, frozenset()) for i in range(len(builds())))
    out = []
    p = seq[-1]
    for i, filled in _consistent(seq[:-1]):
        cells = builds()[i][p]
        if supported(cells, filled):
            out.append((i, filled | cells))
    return tuple(out)


def _candidates(seq: tuple[str, ...]) -> dict[str, int]:
    out: dict[str, int] = {}
    for i, filled in _consistent(seq):
        for p, cells in builds()[i].items():
            if p not in seq and supported(cells, filled):
                out[p] = out.get(p, 0) + 1
    return out


@cache
def _policy_same_arm(arm1: frozenset[str]) -> float:
    pieces = sorted(SHAPES)
    arm_of = {p: ("1" if p in arm1 else "2") for p in pieces}
    seq: list[str] = []
    same = 0
    while len(seq) < len(pieces):
        nxt = choose_next(seq, arm_of)  # 실제 조립에서 고르는 것과 같은 함수
        same += bool(seq) and arm_of[nxt] == arm_of[seq[-1]]
        seq.append(nxt)
    return float(same)


def _pick(seq: tuple[str, ...], arm) -> str:
    cand = _candidates(seq)
    if not cand:
        raise ValueError(f"이 순서로 이어지는 해답이 없음: {seq}")
    other = {p: n for p, n in cand.items() if not seq or arm(p) != arm(seq[-1])}
    pool = other or cand
    return max(sorted(pool), key=lambda p: pool[p])  # 이어지는 해답이 많은 조각 (막힐 위험이 작음)


def choose_next(placed: list[str] | tuple[str, ...], arm_of_piece: dict[str, str]) -> str:
    """D-14 다음 조각 고르기: 놓을 수 있는 조각 중 직전과 다른 팔 쪽, 그중 이어지는 해답이 많은 것.

    placed 는 지금까지 건넨 조각 순서. 첫 조각이면 조각이 많은 팔 쪽부터 (끝까지 번갈 수 있게).
    D-14 2번은 "처음엔 아무 조각이나"라서, 첫 조각 규칙은 이 함수가 더한 것이다 (제안서 2-5).
    IK 로 닿는지 · 가까운지는 여기서 보지 않는다 (호출하는 쪽, app/skills/ik.py).
    """
    seq = tuple(placed)
    if not seq:
        counts: dict[str, int] = {}
        for a in arm_of_piece.values():
            counts[a] = counts.get(a, 0) + 1
        big = max(sorted(counts), key=lambda a: counts[a])
        cand = _candidates(())
        pool = {p: n for p, n in cand.items() if arm_of_piece.get(p) == big} or cand
        return max(sorted(pool), key=lambda p: pool[p])
    return _pick(seq, lambda p: arm_of_piece.get(p))


def policy_same_arm(arm_of_piece: dict[str, str]) -> float:
    """D-14 처럼 다음 조각을 고를 때(choose_next), 조립 한 번에 같은 팔이 연달아 건네는 횟수.

    고르는 법 (D-14 "다음 조각 고르기"를 단순화): 놓을 수 있는 조각 가운데 직전과 다른 팔 쪽을 먼저,
    그중 이어지는 해답이 많은 것. 첫 조각도 choose_next 와 같이 조각이 많은 팔 쪽부터.
    같은 팔이 연달아 건네면 다른 팔이 미리 집어 둘 수 없어 기다린다 (D-14 5번).
    팔은 두 개라고 보고, 처음 나온 팔 ID 쪽을 팔 1 로 센다.
    결과는 어느 조각이 어느 팔 쪽인지에만 달려 있어
    128가지 나누기마다 한 번만 계산하고 저장한다.
    """
    arms = sorted(set(arm_of_piece.values()))
    arm1 = frozenset(p for p, a in arm_of_piece.items() if a == arms[0]) if arms else frozenset()
    return _policy_same_arm(arm1)


# ---------------- 놓인 모양을 보고 다음 조각 고르기 (3단계, 시뮬레이션 #16) ----------------
# 위 next_pieces · choose_next 는 놓은 '순서'만 본다. 아래는 조각이 실제로 차지한 칸(놓인 자리 ·
# 방향)을 보고, 그 모양과 맞는 해답만 남겨 센다. 돌리고 뒤집은 해답(solutions, 11520가지)을
# 모두 쓰는 까닭: 작업대 위 큐브의 칸 번호는 고정이라, 같은 해답을 돌린 것도 다른 놓기다.


def matching(placed: dict[str, frozenset[Cell]]) -> list[Solution]:
    """놓인 조각이 모두 그 자리 그대로인 해답들. 하나도 없으면 이대로는 큐브를 못 완성한다."""
    return [s for s in solutions() if all(s.get(p) == cells for p, cells in placed.items())]


def next_from_cells(placed: dict[str, frozenset[Cell]]) -> dict[str, int]:
    """지금 놓인 모양에서 다음에 놓을 수 있는 조각 → 그렇게 이어지는 해답 수.

    '놓을 수 있다' = 그 해답에서 그 조각 자리가 지금 바로 버틴다 (바닥이거나 아래가 참).
    """
    filled = frozenset().union(*placed.values()) if placed else frozenset()
    out: dict[str, int] = {}
    for sol in matching(placed):
        for p, cells in sol.items():
            if p not in placed and supported(cells, filled):
                out[p] = out.get(p, 0) + 1
    return out


def recommend(
    placed: dict[str, frozenset[Cell]],
    arm_of_piece: dict[str, str] | None = None,
    last: str | None = None,
) -> tuple[str | None, dict[str, int]]:
    """다음에 건넬 조각 하나와 후보표. 놓을 조각이 없으면 (None, {}) — 막힘 또는 완성.

    고르는 법은 choose_next 와 같다: 직전(last)과 다른 팔 쪽을 먼저, 그중 이어지는 해답이 많은 것
    (막힐 위험이 작음). 팔 정보가 없으면 해답 수만 본다.
    """
    cand = next_from_cells(placed)
    if not cand:
        return None, {}
    arm = (arm_of_piece or {}).get
    pool = {p: n for p, n in cand.items() if last is None or arm(p) != arm(last)} or cand
    return max(sorted(pool), key=lambda p: pool[p]), cand
