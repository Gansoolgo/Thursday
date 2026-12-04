"""정리 Skill (`optimize_layout`, interfaces.md 5장 · 6장, #16).

배치 최적화를 돌려 pick_place 목록으로 펼친다. **로봇을 움직이지 않는다.**
"배치 변경은 제안하고 확인받은 뒤 실행"(interfaces.md 6장)이라, 결과는 HOLD 와 제안
(observations["proposal"])으로 돌려준다. 실행할 쪽(한방)이 제안을 안전 검사에 다시 넣고
사람에게 물은 뒤 pick_place 를 하나씩 실행한다.

지금은 소마큐브 작업대만 (칸 · 팔: config/slots_soma.yaml).
"""

from __future__ import annotations

import time

from app.core import layout as lo
from app.core.types import LayoutRequest, ObjectInfo, SkillResult, WorldState
from app.skills.grasp import SHAPES

name = "optimize_layout"
METHOD = "fusion"
OUTSIDE_MM = (0.0, 0.0, 0.0)  # 칸 상태를 모를 때 쓰는 자리 (칸 밖. 비용 '전' 값에만 쓰임)


def _objects(world) -> tuple[list[ObjectInfo], bool]:
    """정리할 소마 조각 → (목록, 칸 상태를 아는가).

    World State 가 있으면 거기 보이는 조각만.
    없으면 7조각이 모두 칸 밖(조립 뒤 돌려받음)이라고 본다.
    """
    if world is None:
        return [ObjectInfo(c, c, 1.0, OUTSIDE_MM, None, None) for c in sorted(SHAPES)], False
    if isinstance(world, dict):
        world = WorldState.from_dict(world)
    return [o for o in world.objects if o.cls in SHAPES], True


def propose(world=None, usage: dict[str, float] | None = None) -> dict:
    """정리 제안: {"steps": pick_place 목록, "moves": 옮기는 횟수, "cost_before", "cost_after",
    "assignment", "known": 칸 상태를 아는가, "message": 사람에게 할 말}."""
    slots, ctx = lo.soma_context()
    objects, known = _objects(world)
    if not objects:
        raise ValueError("정리할 소마 조각이 보이지 않음")
    request = LayoutRequest(objects, slots, usage or {}, None, 1.0, 1.0)
    result = lo.assign(request, ctx, METHOD)
    steps = lo.to_steps(request, result, ctx)
    before, after = result.cost_before, result.cost_after
    if not steps:
        msg = "지금 배치가 가장 좋아요. 옮길 조각이 없어요."
    elif known:
        msg = (
            f"{len(steps)}번 옮기면 예상 비용이 {before:.0f} → {after:.0f} mm "
            f"({before - after:.0f} 줄어요). 옮길까요?"
        )
    else:
        msg = (
            f"칸 상태를 몰라서 조각 {len(objects)}개를 처음부터 넣는다고 계산했어요. "
            f"{len(steps)}번 옮겨요. 옮길까요?"
        )
    return {
        "steps": steps,
        "moves": len(steps),
        "cost_before": before,
        "cost_after": after,
        "assignment": dict(result.assignment),
        "known": known,
        "message": msg,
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
