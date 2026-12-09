"""소마큐브 수납칸 정리 (Issue #16).

제안: docs/plan/proposals/2026-12-04_soma-slots-layout.md

기준은 하나 — **팔이 움직이는 거리의 합이 가장 짧게.**
- 이미 수납칸에 든 조각은 그대로 둔다 (안 옮기면 거리 0).
- 전달 칸 · 칸 밖에 있는 조각만 빈 수납칸에 넣는다. 전달 칸 조각은 그 전달 칸 팔이 닿는
  칸에만, 칸 밖 조각은 (범위를 주면) 그 조각이 놓인 범위의 팔 쪽 칸에만.
  조각이 여러 개면 (집는 곳 → 놓는 칸) 거리 합이 가장 짧은 짝을 고른다
  (빈칸 7개까지 전부 따져 봄, 최대 5040가지).
- 옮기는 순서는 plan_moves: 막힌 것 나중 · 가까운 것 먼저.

공통 타입(LayoutRequest · LayoutResult)은 그대로 쓴다. cost_before · cost_after 는
interfaces.md 6장 뜻대로 "꺼내기 거리 합"(칸 → 그 팔 전달 칸)이고, 실제로 옮기는 거리는
travel_mm 으로 따로 잰다. 소마큐브에만 필요한 값은 SomaLayoutContext 로 받는다.
로봇을 움직이지 않는다. 결과는 pick_place 단계 목록까지만 만든다.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field
from pathlib import Path

from app.core.types import LayoutRequest, LayoutResult, ObjectInfo, Slot

METHOD = "nearest"  # LayoutResult.method — 가까운 빈칸에 넣기 (팔 이동 거리 합 최소)


@dataclass
class SomaLayoutContext:
    """LayoutRequest 에 없는 소마큐브 값."""

    arm_of: dict[str, str]  # 수납칸 ID → 닿는 팔 ID ("follower_1" · "follower_2")
    handover_mm: dict[str, tuple[float, float]]  # 팔 ID → 그 팔 전달 칸 가운데 (x, y)
    buffer_slot: str | None = None  # 꽉 찬 고리를 풀 때 잠깐 쓰는 칸 (전달 칸 ID)
    # 팔 ID → 그 팔 전달 칸 ID. 전달 칸 조각의 팔 · 고리 임시 칸 · 팔 첫 위치에 씀
    buffer_by_arm: dict[str, str] = field(default_factory=dict)
    # 팔 ID → 칸 밖 조각을 집어도 되는 범위 ((x_min, x_max), (y_min, y_max)) mm
    # (config/safety.yaml checked_area_mm). 주면 칸 밖 조각은
    # 그 조각이 놓인 범위의 팔 쪽 칸에만 넣는다 (한 팔로 옮김, Gate 7번과 같은 조건).
    # 비어 있으면 칸 밖 조각은 어느 칸에나.
    area_by_arm: dict[str, tuple] = field(default_factory=dict)


def loose_arms(o: ObjectInfo, ctx: SomaLayoutContext) -> set[str]:
    """칸 밖 조각이 놓인 자리 (x, y)가 checked_area_mm 안에 드는 팔 (경계 포함)."""
    x, y = o.pose_mm[0], o.pose_mm[1]
    return {
        arm
        for arm, ((x0, x1), (y0, y1)) in ctx.area_by_arm.items()
        if x0 <= x <= x1 and y0 <= y <= y1
    }


def _dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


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
    2. 짧은 길 먼저 — 위치(pos: 칸 · 물건 → (x, y) mm)와 팔마다 손 위치(start)를 다 알고
       고리가 없으면, 팔이 움직이는 거리 합(빈손 + 쥐고)이 가장 짧은 순서를 전부 따져 고른다
       (_shortest_order, #16). 아니면 옮길 수 있는 것 중 그 팔이 지금 있는 곳(처음은 start,
       그 뒤는 마지막에 놓은 칸)에서 집을 곳이 가장 가까운 것.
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
    best = _shortest_order(pending, where, target, taken, arm, pos, at) if not defer else None
    if best is not None:  # 빈손 이동까지 넣은 가장 짧은 순서 (막힌 것 없이 다 옮길 수 있을 때)
        for o in best:
            move(o, target[o])
        return steps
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


ORDER_SEARCH_MAX = 8  # 옮길 것이 이보다 많으면 순서를 전부 따지지 않고 가까운 것 먼저


def _shortest_order(pending, where, target, taken, arm, pos, at) -> list[str] | None:
    """옮기는 순서 중 팔이 움직이는 거리 합 (빈손으로 집으러 가기 + 쥐고 옮기기) 이 가장 짧은 것.

    팔마다 손 위치는 처음 at (그 팔 전달 칸), 그 뒤 마지막에 놓은 칸. 가려는 칸이 빈 것만
    옮길 수 있다 (막힌 것 나중). 쥐고 옮기는 거리는 순서와 상관없이 같아서 결국 빈손 거리를 줄인다.
    다음이면 None (plan_moves 가 예전 방식 '가까운 것 먼저' 로): 위치 · 팔 · 손 위치를 모르는 것이
    있거나, 옮길 것이 ORDER_SEARCH_MAX 보다 많거나, 서로의 칸을 기다리는 고리라 임시 칸이 필요할 때.
    거리가 같으면 먼저 따져 본 순서 (pending 순서).
    """
    if not pending or len(pending) > ORDER_SEARCH_MAX:
        return None
    for o in pending:
        a = arm(o)
        if a is None or a not in at or (pos.get(where.get(o)) or pos.get(o)) is None:
            return None
        if target[o] not in pos:
            return None
    best: dict = {"cost": math.inf, "order": None}

    def walk(left, occ, hands, order, cost):
        if cost >= best["cost"] - 1e-9:
            return
        if not left:
            best["cost"], best["order"] = cost, list(order)
            return
        for o in left:
            if target[o] in occ:
                continue
            a = arm(o)
            here = pos.get(where.get(o)) or pos[o]
            step = _dist(hands[a], here) + _dist(here, pos[target[o]])
            walk(
                [x for x in left if x != o],
                (occ - {where.get(o)}) | {target[o]},
                {**hands, a: pos[target[o]]},
                [*order, o],
                cost + step,
            )

    walk(list(pending), set(taken), dict(at), [], 0.0)
    return best["order"]


def order_travel_mm(
    steps: list[tuple[str, str | None, str]],
    pos: dict[str, tuple[float, float]],
    arm_of: dict[str, str],
    start: dict[str, tuple[float, float]],
) -> float:
    """plan_moves 결과의 팔 이동 거리 합 (빈손 + 쥐고, 직선). 모르는 위치가 있으면 inf."""
    hands = dict(start)
    total = 0.0
    for o, src, dst in steps:
        a = arm_of.get(src) or arm_of.get(dst)
        here = pos.get(src) or pos.get(o)
        if a is None or a not in hands or here is None or dst not in pos:
            return math.inf
        total += _dist(hands[a], here) + _dist(here, pos[dst])
        hands[a] = pos[dst]
    return total


def _where_mm(o: ObjectInfo, slots: dict[str, Slot], ctx: SomaLayoutContext):
    """물건이 지금 있는 곳 (x, y): 수납칸 가운데 · 전달 칸 가운데 · 놓인 자리."""
    if o.slot_id in slots:
        return slots[o.slot_id].center_mm[:2]
    arm = _handover_arm(ctx).get(o.slot_id)
    if arm in ctx.handover_mm:
        return ctx.handover_mm[arm]
    return o.pose_mm[:2]


def _handover_arm(ctx: SomaLayoutContext) -> dict[str, str]:
    """전달 칸 ID → 그 칸 팔."""
    return {h: a for a, h in ctx.buffer_by_arm.items()}


def pick_cost(assignment: dict[str, str | None], objects, slots: dict[str, Slot], ctx) -> float:
    """꺼내기 거리 합 (interfaces.md 6장 cost): 놓인 곳 → 그 팔 전달 칸. 칸 밖은 가까운 전달 칸."""
    total = 0.0
    for o in objects:
        sid = assignment.get(o.id)
        if sid in slots:
            total += _dist(slots[sid].center_mm[:2], ctx.handover_mm[ctx.arm_of[sid]])
        else:
            here = _where_mm(o, slots, ctx)
            total += min(_dist(here, h) for h in ctx.handover_mm.values())
    return total


def assign(request: LayoutRequest, ctx: SomaLayoutContext) -> LayoutResult:
    """LayoutOptimizer.assign (interfaces.md 7장): 가까운 빈칸에 넣기.

    칸 후보는 request.free_slots (지금 조각이 든 칸 포함). 칸에 든 조각은 그대로,
    나머지는 (집는 곳 → 놓는 칸) 거리 합이 가장 짧게 빈칸에 짝짓는다.
    """
    objects, slots = request.objects, {s.id: s for s in request.free_slots}
    if len(objects) > len(slots):
        raise ValueError(f"칸이 모자람: 물건 {len(objects)}개, 칸 {len(slots)}개")
    if no_arm := sorted(s for s in slots if s not in ctx.arm_of):
        raise ValueError(f"닿는 팔이 정해지지 않은 칸: {no_arm}")
    if missing := sorted(set(ctx.arm_of[s] for s in slots) - set(ctx.handover_mm)):
        raise ValueError(f"전달 칸 위치가 없는 팔: {missing}")
    hand_arm = _handover_arm(ctx)
    stay = {o.id: o.slot_id for o in objects if o.slot_id in slots}
    empty = sorted(sid for sid in slots if sid not in stay.values())
    todo = [o for o in objects if o.id not in stay]

    def ok(o: ObjectInfo, sid: str) -> bool:  # 전달 칸 조각은 그 팔 쪽 칸에만 (한 팔로 옮김)
        if o.slot_id is None and ctx.area_by_arm:  # 칸 밖 조각: 놓인 범위의 팔 쪽만
            return ctx.arm_of[sid] in loose_arms(o, ctx)
        arm = hand_arm.get(o.slot_id)
        return arm is None or ctx.arm_of[sid] == arm

    best: tuple[float, tuple[str, ...]] | None = None
    for perm in itertools.permutations(empty, len(todo)):
        if not all(ok(o, sid) for o, sid in zip(todo, perm, strict=True)):
            continue
        d = sum(
            _dist(_where_mm(o, slots, ctx), slots[sid].center_mm[:2])
            for o, sid in zip(todo, perm, strict=True)
        )
        key = (round(d, 6), perm)
        if best is None or key < best:
            best = key
    if best is None:
        raise ValueError("넣을 수 있는 빈칸이 없음 — 팔마다 빈 수납칸이 모자람")
    assignment = stay | {o.id: sid for o, sid in zip(todo, best[1], strict=True)}
    current = {o.id: o.slot_id for o in objects}
    return LayoutResult(
        assignment,
        pick_cost(current, objects, slots, ctx),
        pick_cost(assignment, objects, slots, ctx),
        METHOD,
    )


def travel_mm(request: LayoutRequest, result: LayoutResult, ctx: SomaLayoutContext) -> float:
    """옮기는 거리 합 (집는 곳 → 놓는 칸, 직선). 이 값이 가장 짧은 배치를 고른다."""
    slots = {s.id: s for s in request.free_slots}
    return sum(
        _dist(_where_mm(o, slots, ctx), slots[result.assignment[o.id]].center_mm[:2])
        for o in request.objects
        if result.assignment.get(o.id) != o.slot_id
    )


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


def soma_context(path: Path = SLOTS_SOMA, **overrides) -> tuple[list[Slot], SomaLayoutContext]:
    """설정 파일로 기본 설정 묶음을 만든다 (팔마다 그 팔 쪽 전달 칸)."""
    slots, arm_of, cfg = load_soma_slots(path)
    hand = {h["arm"]: tuple(map(float, h["center_mm"])) for h in cfg["handover"].values()}
    kw = {
        "arm_of": arm_of,
        "handover_mm": hand,
        "buffer_by_arm": {h["arm"]: str(hid) for hid, h in cfg["handover"].items()},
    }
    kw.update(overrides)
    return slots, SomaLayoutContext(**kw)
