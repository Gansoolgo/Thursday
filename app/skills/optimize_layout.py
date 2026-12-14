"""정리 Skill (`optimize_layout`, interfaces.md 5장 · 6장, #16).

팔이 닿는 곳(config/safety.yaml checked_area_mm)에 놓인 칸 밖 조각을
가까운 빈 수납칸에 넣는 계획(팔 이동 거리 합 최소, app/core/layout.py)을
pick_place 목록으로 펼친다 (D-01 · D-02). 이미 수납칸에 든 조각은 그대로 둔다.
칸 밖 조각은 그 범위의 팔을 지금 쓸 수 있고 그 팔이 칸 밖 집기를 확인했을 때만 옮긴다
(pick_place 기본 설정 — 지금은 팔 1 만. 팔 2 는 확인한 칸에서만 집음).
전달 칸(H1 · H2)은 로봇이 사람에게 주기만 하는 칸이라 그 조각은 정리하지 않는다
(decisions.md 9-2 #8). **로봇을 움직이지 않는다.**
"배치 변경은 제안하고 확인받은 뒤 실행"(interfaces.md 6장)이라, 결과는 HOLD 와 제안
(observations["proposal"])으로 돌려준다. 실행할 쪽(한방)이 제안을 안전 검사에 다시 넣고
사람에게 물은 뒤 pick_place 를 하나씩 실행한다.

지금은 소마큐브 작업대만 (칸 · 팔: config/slots_soma.yaml).
"""

from __future__ import annotations

import time

from app.core import layout as lo
from app.core.types import LayoutRequest, ObjectInfo, SkillResult, Slot, WorldState
from app.skills.grasp import SHAPES

name = "optimize_layout"
OUTSIDE_MM = (300.0, 130.0, 0.0)  # 칸 상태를 모를 때 쓰는 자리 (미리보기용, 사람 구역 가운데)


def _objects(
    world,
) -> tuple[list[ObjectInfo], dict[str, str], list[Slot], bool, dict[str, tuple]]:
    """정리할 소마 조각 → (옮길 수 있는 것, 뺀 것 {ID: 이유}, 쓸 수 있는 수납칸,
    칸 상태를 아는가, 칸 밖 조각을 옮길 팔의 범위 {팔: checked_area_mm}).

    - World State 가 없으면: 7조각이 모두 칸 밖이라고 가정 (미리보기용, 실행 제안 아님).
    - 있으면 (D-01 · D-02): 수납칸에 든 조각과, 칸 밖에 놓였지만 옮길 수 있는 팔의 확인 범위
      (config/safety.yaml checked_area_mm) 안에 있는 조각을 옮길 대상으로 본다.
      옮길 수 있는 팔 = 지금 쓸 수 있고(Gate 1 · 7번과 같은 usable_arms) 칸 밖 조각을
      실제로 집는 팔(_loose_pickers). 범위만 보고 제안하면 Gate 가 전체를 거절하거나
      (팔이 미보정, Codex F3) pick_place 가 반드시 실패한다 (팔 2, Codex F1).
      빼고 사람에게 알리는 것 (그 자리는 찬 칸으로 둠):
      팔이 쥔 조각 · 잘 안 보이는(신뢰도 < Gate 4번 기준) 조각 ·
      전달 칸 조각 (로봇이 사람에게 준 조각 — 정리 대상 아님, decisions.md 9-2 #8) ·
      범위 밖 칸 밖 조각 (Gate 7번이 거절) · 범위의 팔을 지금 못 쓰거나 그 팔이 칸 밖 집기를
      확인하지 않은 칸 밖 조각. 다른 물건이 든 수납칸은 후보에서 뺀다.
    """
    from app.core import safety_gate

    slots, _ctx = lo.soma_context()
    if world is None:
        objs = [ObjectInfo(c, c, 1.0, OUTSIDE_MM, None, None) for c in sorted(SHAPES)]
        return objs, {}, slots, False, {}
    if isinstance(world, dict):
        world = WorldState.from_dict(world)
    storage = {s.id for s in slots}
    handover = set(_ctx.buffer_by_arm.values())
    held = {r.holding for r in world.robots.values() if getattr(r, "holding", None)}
    soma = [o for o in world.objects if o.cls in SHAPES]
    sure = _confidence_min()  # Gate 4번과 같은 기준 — 이보다 덜 확실하면 Gate 가 "안 보임"
    # 칸 밖 조각 범위는 한 번만 읽는다 (조각마다 규칙 파일을 다시 읽지 않게)
    areas = _checked_area()
    usable = safety_gate.usable_arms(world)
    movers = usable & _loose_pickers()
    area = lo.SomaLayoutContext({}, {}, area_by_arm=areas)
    reasons = {
        o.id: _why_skipped(o, storage, handover, held, sure, area, usable, movers) for o in soma
    }
    movable = [o for o in soma if reasons[o.id] is None]
    ids = {o.id for o in movable}
    skipped = {oid: why for oid, why in reasons.items() if why is not None and oid not in ids}
    occupied = {sid for sid, s in world.slots.items() if s.occupied_by and s.occupied_by not in ids}
    free = [s for s in slots if s.id not in occupied]
    return movable, skipped, free, True, {a: b for a, b in areas.items() if a in movers}


def _why_skipped(
    o: ObjectInfo,
    storage: set[str],
    handover: set[str],
    held: set[str],
    sure: float,
    area: lo.SomaLayoutContext,
    usable: set[str],
    movers: set[str],
) -> str | None:
    """뺀 까닭을 사람 말로, 옮길 대상이면 None.

    area: 칸 밖 조각 범위(checked_area_mm)만 든 설정 묶음.
    usable: 지금 쓸 수 있는 팔. movers: 그중 칸 밖 조각을 실제로 집는 팔.
    Codex 6차 수정 필요 3 — 이름만이 아니라 이유도 알림.
    """
    if o.id in held:
        return "팔이 쥐고 있음"
    if o.confidence < sure:
        return f"잘 안 보임 (확신 {o.confidence:.2f} < {sure:.2f})"
    if o.slot_id in storage:
        return None
    if o.slot_id in handover:
        return "전달 칸(사람에게 준 조각)"
    if o.slot_id is None:
        here = lo.loose_arms(o, area)
        if not here:
            return "팔이 닿지 않는 곳에 있음"
        if here & movers:
            return None
        names = ", ".join(sorted(here))
        if not here & usable:  # Gate 7번도 거절 (범위의 팔이 미보정 · 연결 끊김 · 비상 정지)
            return f"닿는 팔({names})을 지금 쓸 수 없음"
        # Gate 는 통과하지만 pick_place 가 확인한 칸 · 자리에서만 집는 팔 (팔 2, 12/04 확인 값)
        return f"닿는 팔({names})은 확인한 칸에서만 집음 (칸 밖 집기는 실물 확인 전)"
    return "칸 밖에 있음"  # 소마 작업대에 없는 칸


def _loose_pickers() -> set[str]:
    """칸 밖에 놓인 조각을 실제로 집는 팔.

    pick_place 기본 설정(DEFAULT_SETUPS, 실행에서 쓰는 값)에서 확인 범위가 있고 칸별 확인 값
    (slot_grips)에 묶이지 않은 팔만. slot_grips 가 있는 팔(지금 팔 2)은 확인한 칸의 집어 본 자리
    ±10mm 에서만 집어서 칸 밖 조각은 계획 단계에서 반드시 막힌다 (pick_place._measured).
    팔 2 의 칸 밖 집기를 실물로 확인해 설정이 바뀌면 여기도 저절로 따라간다.
    """
    from app.skills import pick_place

    return {
        arm
        for arm, s in pick_place.DEFAULT_SETUPS.items()
        if s.area is not None and s.slot_grips is None
    }


def _checked_area() -> dict[str, tuple]:
    """Safety Gate 7번과 같은 칸 밖 조각 범위.

    config/safety.yaml checked_area_mm — 사람이 정한 값만 읽는다.
    """
    from app.core import safety_gate

    areas = safety_gate.load_rules().get("checked_area_mm") or {}
    return {arm: tuple(tuple(float(v) for v in r) for r in box) for arm, box in areas.items()}


def _skip_note(skipped: dict[str, str]) -> str:
    return ", ".join(f"{oid}: {why}" for oid, why in skipped.items())


def _confidence_min() -> float:
    """Safety Gate 의 '보인다' 기준 (config/safety.yaml confidence_min, 사람이 정한 값)."""
    from app.core import safety_gate

    return float(safety_gate.load_rules()["confidence_min"])


def propose(world=None) -> dict:
    """정리 제안: {"steps": pick_place 목록, "moves", "travel_mm": 옮기는 거리 합,
    "cost_before" · "cost_after": 꺼내기 거리 합, "assignment",
    "known": 칸 상태를 아는가, "preview": 실행 제안이 아닌 미리보기인가, "skipped": 뺀 조각 ID,
    "skip_reasons": {뺀 조각: 이유}, "message": 사람에게 할 말}.

    기준은 하나 — 팔이 움직이는 거리 합이 가장 짧게 (칸에 든 조각은 그대로, 나머지는 가까운 빈칸).

    칸 상태를 모르면 미리보기만 (옮길까요? 라고 묻지 않음, Codex 재검증 수정 필요 1번).
    """
    objects, skipped, free, known, movers_area = _objects(world)
    # 칸 상태를 알면 칸 밖 조각은 놓인 범위의 (옮길 수 있는) 팔 쪽 칸에만
    # (미리보기는 범위 없이 전부)
    _slots, ctx = lo.soma_context(**({"area_by_arm": movers_area} if known else {}))
    if not objects:
        if not skipped:  # 소마 조각이 하나도 안 보임
            raise ValueError("옮길 수 있는 소마 조각이 칸에 없음")
        # 보이는 조각을 모두 뺐음 → 실패 대신 무엇을 왜 뺐는지 알림 (Codex 6차 수정 필요 3)
        return _no_move(known, skipped, "지금 옮길 수 있는 조각이 없어요.")
    # 칸이 모자라면 계산하지 않고 이유를 모두 알림 (다른 물건이 막은 칸 + 팔마다 넘친 조각)
    short = _short_by_arm(objects, free, ctx)  # 칸에 든 조각은 자기 팔 쪽에만 갈 수 있음
    if len(objects) > len(free) or short:
        taken = sorted({s.id for s in _slots} - {s.id for s in free})
        if taken and not any("다른 물건이 든 칸" in x for x in short):
            short.insert(0, f"다른 물건이 든 칸({', '.join(taken)})을 비워 주세요")
        head = (
            f"조각 {len(objects)}개, 쓸 수 있는 칸 {len(free)}개 — "
            if len(objects) > len(free)
            else ""
        )
        return _no_move(known, skipped, "빈 수납칸이 모자라요: " + head + " · ".join(short) + ".")
    request = LayoutRequest(objects, free, {}, None, 1.0, 1.0)
    try:
        result = lo.assign(request, ctx)
    except ValueError as e:  # 옮길 수 있는 배치가 하나도 없음 → 실패 대신 알림
        return _no_move(known, skipped, f"지금은 정리할 수 없어요: {e}.")
    steps = lo.to_steps(request, result, ctx)
    travel = lo.travel_mm(request, result, ctx)
    where = ", ".join(f"{s['object_id']} → {s['slot_id']}" for s in steps)
    note = (
        f" 이번에 뺀 조각({_skip_note(skipped)})은 옮기지 않아요 (다른 걸 옮긴 뒤 다시 볼게요)."
        if skipped
        else ""
    )
    if not known:
        msg = (
            "칸 상태를 몰라서 옮기지는 않아요. 조각을 모두 처음부터 넣는다면 "
            f"이렇게 둬요 (미리보기): {where}"
        )
    elif not steps:
        msg = "조각이 모두 수납칸에 있어요. 옮길 조각이 없어요." + note
    else:
        msg = (
            f"가까운 빈칸으로 {len(steps)}번 옮길게요 "
            f"(팔이 옮기는 거리 약 {travel:.0f} mm).{note} 옮길까요?"
        )
    return {
        "steps": steps,
        "moves": len(steps),
        "travel_mm": travel,
        "cost_before": result.cost_before,
        "cost_after": result.cost_after,
        "assignment": dict(result.assignment),
        "known": known,
        "preview": not known,
        "skipped": list(skipped),
        "skip_reasons": dict(skipped),
        "message": msg,
    }


def _short_by_arm(objects: list[ObjectInfo], free: list[Slot], ctx) -> list[str]:
    """팔마다 (그 팔 쪽 조각 수) > (그 팔이 닿는 쓸 수 있는 수납칸 수) 이면 안내 문장.

    수납칸 조각은 그대로 두고 칸 밖 조각은 그 팔 쪽 빈칸에만 넣으므로(한 팔로 옮김).
    전달 칸 조각은 처음부터 정리 대상에서 빠진다 (_objects).
    칸 밖 조각은 놓인 범위(checked_area_mm)의 팔이 하나뿐일 때 그 팔 쪽으로 센다.
    - 다른 물건이 칸을 막았으면: 그 칸을 비워 달라고
    - 그 팔 쪽 수납칸 수 자체보다 많으면: 몇 개를 다른 팔 쪽으로 옮겨 달라고 (사람이)
    """
    arm_of = {**ctx.arm_of, **{h: a for a, h in ctx.buffer_by_arm.items()}}

    def side(o: ObjectInfo) -> str | None:
        if o.slot_id is None and ctx.area_by_arm:
            arms_here = lo.loose_arms(o, ctx)
            return next(iter(arms_here)) if len(arms_here) == 1 else None
        return arm_of.get(o.slot_id)

    free_ids = {s.id for s in free}
    arms = sorted(set(ctx.arm_of.values()))
    out = []
    for arm in arms:
        n = sum(1 for o in objects if side(o) == arm)
        mine = sorted(sid for sid, a in ctx.arm_of.items() if a == arm)
        usable = [sid for sid in mine if sid in free_ids]
        if n <= len(usable):
            continue
        blocked = [sid for sid in mine if sid not in free_ids]
        if n > len(mine):
            others = [a for a in arms if a != arm]
            where = ", ".join(sorted(sid for sid, a in ctx.arm_of.items() if a in others))
            out.append(
                f"{arm} 쪽 수납칸은 {len(mine)}개({', '.join(mine)})인데 그쪽 조각이 {n}개예요 "
                f"— 조각 {n - len(mine)}개를 손으로 다른 팔 쪽 칸({where})에 옮겨 주세요"
            )
        else:
            out.append(
                f"{arm} 쪽 조각 {n}개에 쓸 수 있는 칸이 {len(usable)}개예요 "
                f"— 다른 물건이 든 칸({', '.join(blocked)})을 비워 주세요"
            )
    return out


def _no_move(known: bool, skipped: dict[str, str], message: str) -> dict:
    """옮기지 않고 알리기만 하는 제안."""
    if skipped:
        message += f" (이번에 뺀 조각 — {_skip_note(skipped)})"
    return {
        "steps": [],
        "moves": 0,
        "travel_mm": 0.0,
        "cost_before": 0.0,
        "cost_after": 0.0,
        "assignment": {},
        "known": known,
        "preview": not known,
        "skipped": list(skipped),
        "skip_reasons": dict(skipped),
        "message": message,
    }


def check_precondition(step: dict, world) -> str | None:
    args = step.get("args") or step  # 한방은 {"skill", "args": {...}}, Plan 은 평평한 모양
    if args.get("object_id") is not None or args.get("slot_id") is not None:
        return "BAD_ARGS"  # 정리는 물건 · 칸 없이 (interfaces.md 5장)
    return None


def execute(step: dict, world) -> SkillResult:
    """계산만 하고 HOLD + 제안. 실패하면 FAILED (원인 코드)."""
    t0 = time.time()
    bad = check_precondition(step, world)
    if bad:
        return SkillResult("FAILED", bad, {}, t0, time.time())
    try:
        prop = propose(world)
    except ValueError as e:
        return SkillResult("FAILED", "NO_LAYOUT", {"message": str(e)}, t0, time.time())
    return SkillResult("HOLD", None, {"proposal": prop}, t0, time.time())
