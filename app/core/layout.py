"""소마큐브 수납칸 정리 최적화 (Issue #16).

제안: docs/plan/proposals/2026-12-04_soma-slots-layout.md

조각 7개를 칸 7개에 놓는 배치는 7! = 5040가지뿐이다. 전부 계산해서 비용이 가장 작은 배치를 고른다.
어느 칸에 어느 조각을 넣을지는 미리 정하지 않는다. 비용만 정하고 배치는 계산이 고른다.

비용 (모두 mm 로 맞춤, 제안서 2-3):
- 꺼내기(access): 칸 가운데 → 그 칸 팔의 전달 칸 거리 × 조각 사용 점수.  가중치 alpha
- 맞음(fit): 조각이 칸보다 크면 튀어나온 길이 × 이웃 칸 수 + 칸 · 조각별 집기 벌점.  가중치 beta
- 번갈기(alternation): 조립 순서에서 연달아 쓰는 두 조각이 같은 팔 쪽인 횟수.
  순서를 모르면 두 팔에 맡긴 조각 수 차이.  가중치 gamma (1회 = gamma mm)
- 옮기기(moves): 지금 배치 → 새 배치 pick_place 횟수 (꽉 찬 고리는 임시 칸 1번 더).
  가중치 delta

공통 타입(LayoutRequest · LayoutResult)은 그대로 쓴다.
소마큐브에만 필요한 값은 SomaLayoutContext 로 받는다.
로봇을 움직이지 않는다. 결과는 pick_place 단계 목록까지만 만든다.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from app.core.types import LayoutRequest, LayoutResult, ObjectInfo, Slot

METHODS = ("fixed_home", "usage_only", "space_only", "fusion")
MAX_OBJECTS = 8  # 8! = 40320 까지는 1초 안팎. 그보다 많으면 다른 방법이 필요


@dataclass
class SomaLayoutContext:
    """LayoutRequest 에 없는 소마큐브 값 (제안서 2-3)."""

    arm_of: dict[str, str]  # 칸 ID → 닿는 팔 ID ("follower_1" · "follower_2")
    handover_mm: dict[str, tuple[float, float]]  # 팔 ID → 그 팔 전달 칸 가운데 (x, y)
    orders: list[list[str]] = field(default_factory=list)  # 조립 순서들 (ObjectInfo.cls 나열)
    # (앞 조각, 바로 다음 조각) → 조립 한 번에 연달아 나올 기대 횟수 (soma.pair_weights()).
    # 있으면 orders 보다 먼저 쓴다.
    pair_weights: dict[tuple[str, str], float] = field(default_factory=dict)
    # 조각 → 팔 나누기를 받아 "같은 팔이 연달아 건네는 평균 횟수"를 주는 함수
    # (soma.policy_same_arm).
    # 있으면 pair_weights · orders 보다 먼저 쓴다.
    same_arm_fn: Callable[[dict[str, str]], float] | None = None
    sizes_mm: dict[str, tuple[float, float]] = field(default_factory=dict)  # cls → 바닥 크기
    # (cls 또는 "*", 칸) → 집기 벌점 mm
    grasp_penalty_mm: dict[tuple[str, str], float] = field(default_factory=dict)
    gamma: float = 150.0  # 번갈기 1회 벌점 (mm)
    delta: float = 100.0  # 옮기기 1회 벌점 (mm)
    buffer_slot: str | None = None  # 꽉 찬 고리를 풀 때 잠깐 쓰는 칸 (전달 칸 ID)
    # 팔 ID → 그 팔이 임시로 쓰는 칸. 있으면 buffer_slot 보다 먼저 (고리의 팔 쪽 칸을 씀)
    buffer_by_arm: dict[str, str] = field(default_factory=dict)


@dataclass
class Terms:
    """배치 하나의 비용 항목 (가중치 곱하기 전)."""

    access: float
    fit: float
    alternation: float
    moves: float  # 옮길 수 없는 배치(임시 칸 없이 꽉 찬 고리)는 inf


def _dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _neighbors(slots: dict[str, Slot]) -> dict[str, int]:
    """칸마다 바로 옆 칸 수. 가운데 사이가 칸 크기의 2배 안이면 이웃.

    칸 50 · 간격 30 → 가운데 사이 80 mm.
    """
    out = {}
    for sid, s in slots.items():
        reach = 2.0 * max(s.size_mm)
        out[sid] = sum(
            1
            for oid, o in slots.items()
            if oid != sid and _dist(s.center_mm[:2], o.center_mm[:2]) <= reach
        )
    return out


def _overhang(size: tuple[float, float] | None, slot: Slot) -> float:
    """조각이 칸 밖으로 튀어나온 길이 (mm). 돌려 놓을 수 있으니 덜 튀어나오는 쪽."""
    if not size:
        return 0.0
    sx, sy = slot.size_mm
    return min(
        max(0.0, w - sx) + max(0.0, h - sy) for w, h in ((size[0], size[1]), (size[1], size[0]))
    )


def plan_moves(
    current: dict[str, str | None],
    target: dict[str, str],
    buffer_slot: str | None = None,
    arm_of: dict[str, str] | None = None,
    buffer_by_arm: dict[str, str] | None = None,
    pos: dict[str, tuple[float, float]] | None = None,
    start: dict[str, tuple[float, float]] | None = None,
    defer: set[str] | None = None,
) -> list[tuple[str, str | None, str]]:
    """지금 배치 → 목표 배치로 가는 pick_place 순서 [(물건, 어디서, 어디로)].

    순서는 로봇이 스스로 정한다:
    1. 막힌 것은 나중에 — 가려는 칸이 빈 것부터 옮긴다. 남은 것이 모두 서로의 칸을
       기다리면(꽉 찬 고리) 하나를 임시 칸에 잠깐 놓았다가 마지막에 제자리로 옮긴다.
       임시 칸은 그 물건 칸의 팔 쪽(buffer_by_arm), 없으면 buffer_slot. 없으면 ValueError.
    2. 가까운 것 먼저 — 옮길 수 있는 것 중 그 팔이 지금 있는 곳(처음은 start, 그 뒤는
       마지막에 놓은 칸)에서 집을 곳이 가장 가까운 것. pos(칸 · 물건 → (x, y) mm)가 있을 때만.
    3. 미룰 것은 맨 뒤 — defer 로 준 물건은 다른 것을 다 옮긴 뒤 (막힌 관계가 먼저).

    arm_of(칸 → 팔)를 주면 pick_place 한 번은 한 팔로만 한다고 보고, 출발 칸과 도착 칸의
    팔이 다르면 ValueError (팔 사이로 넘길 공유 칸이 아직 없음, Safety Gate 7번과 같은 조건).
    """
    where = dict(current)
    taken = {s: o for o, s in where.items() if s is not None}
    pending = [o for o in target if where.get(o) != target[o]]
    arm_of, pos, defer = arm_of or {}, pos or {}, defer or set()
    for o in pending:
        src, dst = where.get(o), target[o]
        if src in arm_of and dst in arm_of and arm_of[src] != arm_of[dst]:
            raise ValueError(f"{o}: {src} → {dst} 는 한 팔로 옮길 수 없음")
    at = dict(start or {})  # 팔 → 지금 손 위치 (모르면 거리 0 으로 봄)

    def arm(o: str) -> str | None:
        return arm_of.get(where.get(o)) or arm_of.get(target[o])

    def key(o: str) -> tuple[bool, bool, float]:
        here, hand = pos.get(where.get(o)) or pos.get(o), at.get(arm(o))
        known = bool(here and hand)  # 거리를 모르면 아는 것 뒤에 (0 으로 보고 먼저 고르지 않게)
        return (o in defer, not known, _dist(hand, here) if known else 0.0)

    def move(o: str, to: str) -> None:
        steps.append((o, where.get(o), to))
        if where.get(o) is not None:
            taken.pop(where[o], None)
        a = arm(o)
        where[o], taken[to] = to, o
        if a and to in pos:
            at[a] = pos[to]

    steps: list[tuple[str, str | None, str]] = []
    while pending:
        ready = [o for o in pending if target[o] not in taken]
        if not ready:
            o = min(pending, key=key)
            buf = buffer_by_arm.get(arm_of.get(where[o])) if buffer_by_arm else None
            buf = buf or buffer_slot
            if buf is None:
                raise ValueError("빈칸이 없어 옮길 수 없음 — 임시 칸이 필요")
            if buf in taken:
                raise ValueError(f"임시 칸 {buf} 이 이미 차 있음")
            move(o, buf)
            continue
        o = min(ready, key=key)  # 같으면 앞의 것 (min 은 처음 것을 고름)
        move(o, target[o])
        pending.remove(o)
    return steps


def terms(
    assignment: dict[str, str],
    objects: list[ObjectInfo],
    slots: dict[str, Slot],
    ctx: SomaLayoutContext,
    usage: dict[str, float],
) -> Terms:
    """배치 하나(물건 ID → 칸 ID)의 비용 항목."""
    nb = _neighbors(slots)
    access = fit = 0.0
    arm_count: dict[str, int] = {}
    arm_of_cls: dict[str, str] = {}
    for o in objects:
        sid = assignment.get(o.id)
        u = usage.get(o.cls, 1.0)
        # 칸 밖 (정리 전 배치에서만): 놓인 자리 → 가까운 전달 칸
        if sid is None or sid not in slots:
            access += u * min(_dist(o.pose_mm[:2], h) for h in ctx.handover_mm.values())
            continue
        arm = ctx.arm_of[sid]
        access += u * _dist(slots[sid].center_mm[:2], ctx.handover_mm[arm])
        fit += _overhang(ctx.sizes_mm.get(o.cls), slots[sid]) * nb[sid]
        fit += ctx.grasp_penalty_mm.get((o.cls, sid), ctx.grasp_penalty_mm.get(("*", sid), 0.0))
        arm_count[arm] = arm_count.get(arm, 0) + 1
        arm_of_cls[o.cls] = arm
    if ctx.same_arm_fn is not None:
        alternation = ctx.same_arm_fn(arm_of_cls)
    elif ctx.pair_weights:
        alternation = sum(
            w
            for (a, b), w in ctx.pair_weights.items()
            if a in arm_of_cls and b in arm_of_cls and arm_of_cls[a] == arm_of_cls[b]
        )
    elif ctx.orders:
        same = 0
        for order in ctx.orders:
            arms = [arm_of_cls[c] for c in order if c in arm_of_cls]
            same += sum(1 for a, b in itertools.pairwise(arms) if a == b)
        alternation = same / len(ctx.orders)
    else:  # 순서를 모르면 두 팔의 조각 수 차이로 대신
        counts = [arm_count.get(a, 0) for a in set(ctx.arm_of.values())]
        alternation = float(max(counts) - min(counts)) if counts else 0.0
    current = {o.id: o.slot_id for o in objects}
    try:
        moves: float = len(_moves(current, assignment, ctx))
    except ValueError:
        moves = math.inf
    return Terms(access, fit, alternation, moves)


def weighted(t: Terms, method: str, alpha: float, beta: float, ctx: SomaLayoutContext) -> float:
    """method 마다 쓰는 항목만 더한다 (제안서 2-4).

    fixed_home 은 fusion 과 같은 잣대로 잰다.
    """
    if method == "usage_only":
        return alpha * t.access
    if method == "space_only":
        return beta * t.fit
    return alpha * t.access + beta * t.fit + ctx.gamma * t.alternation + ctx.delta * t.moves


def assign(request: LayoutRequest, ctx: SomaLayoutContext, method: str = "fusion") -> LayoutResult:
    """LayoutOptimizer.assign (interfaces.md 7장).

    칸 후보는 request.free_slots 이다 (지금 조각이 든 칸 포함).
    """
    if method not in METHODS:
        raise ValueError(f"모르는 method: {method} (가능: {', '.join(METHODS)})")
    objects, slots = request.objects, {s.id: s for s in request.free_slots}
    if len(objects) > MAX_OBJECTS:
        raise ValueError(f"물건 {len(objects)}개 — {MAX_OBJECTS}개까지만 전부 따져 볼 수 있음")
    if len(objects) > len(slots):
        raise ValueError(f"칸이 모자람: 물건 {len(objects)}개, 칸 {len(slots)}개")
    no_arm = sorted(s for s in slots if s not in ctx.arm_of)
    if no_arm:
        raise ValueError(f"닿는 팔이 정해지지 않은 칸: {no_arm}")
    if missing := sorted(set(ctx.arm_of[s] for s in slots) - set(ctx.handover_mm)):
        raise ValueError(f"전달 칸 위치가 없는 팔: {missing}")
    usage, a, b = request.usage_stats, request.alpha, request.beta
    current = {o.id: o.slot_id for o in objects}

    def score(asg: dict[str, str]) -> float:
        return weighted(terms(asg, objects, slots, ctx, usage), method, a, b, ctx)

    before = score(current)  # 칸 밖 조각은 놓인 자리에서 잰다
    if method == "fixed_home":
        if any(s not in slots for s in current.values()):
            raise ValueError(
                "fixed_home: 모든 물건이 후보 칸 안에 있어야 지금 배치를 유지할 수 있음"
            )
        return LayoutResult(dict(current), before, before, method)

    ids = [o.id for o in objects]
    best: tuple[float, float, tuple[str, ...]] | None = None
    for perm in itertools.permutations(sorted(slots), len(ids)):
        asg = dict(zip(ids, perm, strict=True))
        t = terms(asg, objects, slots, ctx, usage)
        if math.isinf(t.moves):  # 실제로 옮길 수 없는 배치는 어떤 method 에서도 고르지 않음
            continue
        key = (round(weighted(t, method, a, b, ctx), 6), t.moves, perm)  # 같으면 덜 옮기는 쪽
        if best is None or key < best:
            best = key
    if best is None:  # 모든 배치가 옮길 수 없음 (예: 한 팔 쪽 조각이 그 팔 칸보다 많음)
        raise ValueError("옮길 수 있는 배치가 없음 — 팔마다 빈 수납칸이 모자람")
    return LayoutResult(dict(zip(ids, best[2], strict=True)), before, best[0], method)


def to_steps(request: LayoutRequest, result: LayoutResult, ctx: SomaLayoutContext) -> list[dict]:
    """결과를 Plan 의 pick_place 단계 목록으로 (interfaces.md 3장 steps 형식).

    순서: 막힌 것 나중 · 가까운 것 먼저 (plan_moves). 잘 안 보이는 조각은 정리 Skill 이
    처음부터 빼고 다른 것을 옮긴 뒤 다시 본다 (Gate 4번 기준과 같게, Codex 5차).
    """
    current = {o.id: o.slot_id for o in request.objects}
    pos = {s.id: (s.center_mm[0], s.center_mm[1]) for s in request.free_slots}
    pos |= {o.id: (o.pose_mm[0], o.pose_mm[1]) for o in request.objects if o.slot_id is None}
    return [
        {"skill": "pick_place", "object_id": o, "slot_id": to}
        for o, _src, to in _moves(current, result.assignment, ctx, pos)
    ]


def _moves(current, target, ctx: SomaLayoutContext, pos=None, defer=None):
    """설정 묶음의 칸 → 팔 · 임시 칸으로 plan_moves (전달 칸도 그 팔 칸으로 봄).

    팔의 첫 위치는 그 팔 전달 칸 (팔이 쉬는 자리에 가장 가까운 아는 점).
    """
    arm_of = {**ctx.arm_of, **{b: a for a, b in ctx.buffer_by_arm.items()}}
    if pos is not None:
        pos = dict(pos)
        for a, b in ctx.buffer_by_arm.items():
            if a in ctx.handover_mm:
                pos.setdefault(b, ctx.handover_mm[a])
    return plan_moves(
        current,
        target,
        ctx.buffer_slot,
        arm_of,
        ctx.buffer_by_arm,
        pos,
        dict(ctx.handover_mm) if pos is not None else None,
        defer,
    )


# ---------------- 칸 설정 (config/slots_soma.yaml) ----------------
SLOTS_SOMA = Path(__file__).resolve().parents[2] / "config" / "slots_soma.yaml"


def load_soma_slots(path: Path = SLOTS_SOMA) -> tuple[list[Slot], dict[str, str], dict]:
    """칸 설정을 읽는다 → (수납칸 목록, 칸 ID → 팔 ID, 원본 dict).

    전달 칸은 목록에 넣지 않고 원본 dict 의 handover 로 둔다 (정리 후보 칸이 아님).
    """
    import yaml

    cfg = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    slots, arm_of = [], {}
    for sid, s in cfg["storage"].items():
        x, y = s["center_mm"]
        slots.append(
            Slot(str(sid), "storage", (float(x), float(y), 0.0), tuple(cfg["slot_mm"]), None)
        )
        arm_of[str(sid)] = s["arm"]
    return slots, arm_of, cfg


def footprint_mm(piece: str, cube_mm: float) -> tuple[float, float]:
    """조각을 바닥에 놓은 기본 자세의 바닥 크기 (SHAPES 의 x · y 칸 수 × 한 칸 길이)."""
    from app.skills.grasp import SHAPES

    cells = SHAPES[piece]
    nx = max(c[0] for c in cells) - min(c[0] for c in cells) + 1
    ny = max(c[1] for c in cells) - min(c[1] for c in cells) + 1
    return (nx * cube_mm, ny * cube_mm)


def soma_context(path: Path = SLOTS_SOMA, **overrides) -> tuple[list[Slot], SomaLayoutContext]:
    """설정 파일 + 소마큐브 해답 통계로 기본 설정 묶음을 만든다.

    - 번갈기: D-14 처럼 다음 조각을 고를 때 같은 팔이 연달아 건네는 평균 횟수 (soma.policy_same_arm)
    - 맞음: 조각 바닥 크기 (SHAPES × cube_mm), 칸별 집기 벌점 (설정 파일)
    - 임시 칸: 팔마다 그 팔 쪽 전달 칸 (고리를 그 팔 쪽에서 품)
    """
    from app.core import soma
    from app.skills.grasp import SHAPES

    slots, arm_of, cfg = load_soma_slots(path)
    hand = {h["arm"]: tuple(map(float, h["center_mm"])) for h in cfg["handover"].values()}
    kw = {
        "arm_of": arm_of,
        "handover_mm": hand,
        "same_arm_fn": soma.policy_same_arm,
        "sizes_mm": {p: footprint_mm(p, float(cfg["cube_mm"])) for p in SHAPES},
        "grasp_penalty_mm": {
            ("*", str(sid)): float(s.get("grasp_penalty_mm", 0.0))
            for sid, s in cfg["storage"].items()
            if s.get("grasp_penalty_mm")
        },
        "gamma": float(cfg["weights"]["gamma"]),
        "delta": float(cfg["weights"]["delta"]),
        "buffer_by_arm": {h["arm"]: str(hid) for hid, h in cfg["handover"].items()},
    }
    kw.update(overrides)
    return slots, SomaLayoutContext(**kw)
