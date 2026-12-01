"""World State를 받는 Planner·Safety Gate 초안 (GenAI 준비용, 로컬 실험).

- world_to_text(world): 프롬프트에 넣을 작업대 설명 (#6의 고정 글 WORLD_V4 대신)
- validate(plan, world): interfaces.md 4장 Safety Gate 검사 1~8을 순서대로 → GateDecision
- plan_world(utt, world, engine): #6 규칙·사후 확인(spikes/llm_plan.py) + World State
- handle(utt, world, engine): plan_world → validate. 로봇은 움직이지 않는다 (Skill 실행 없음)

"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from types_draft import GateDecision, WorldState  # noqa: E402

_spec = importlib.util.spec_from_file_location("llm_plan_for_prep", HERE.parent / "llm_plan.py")
lp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lp)

CFG_DIR = HERE / "config_draft"
OBJECTS = yaml.safe_load((CFG_DIR / "objects.yaml").read_text(encoding="utf-8"))
SLOTS = yaml.safe_load((CFG_DIR / "slots.yaml").read_text(encoding="utf-8"))
SAFETY = yaml.safe_load((CFG_DIR / "safety.yaml").read_text(encoding="utf-8"))

TASK_LINE = "[작업 설명서] soma_a: 소마큐브 작업 A안"
SLOT_LEGEND = "칸 이름: S=보관, T=트레이 자리, A=조립 줄, H=전달(사람에게 건네는 곳), R=반납"


def cls_of(object_id: str) -> str:
    """인스턴스 ID → 종류 ("soma_t_0" → "soma_t"). interfaces.md 1장: 같은 종류는 끝에 _0, _1."""
    return re.sub(r"_\d+$", "", object_id)


def present(world: WorldState, conf_min: float | None = None) -> dict[str, str]:
    """지금 다룰 수 있는 물건 {id: 위치}. 신뢰도 기준 미만은 뺀다(Vision이 이미 거르지만 한 번 더).
    로봇이 쥐고 있는 물건은 카메라에 안 보여도 있는 것으로 본다 (위치 "그리퍼")."""
    conf_min = SAFETY["confidence_min"] if conf_min is None else conf_min
    found = {o.id: (o.slot_id or "칸 밖") for o in world.objects if o.confidence >= conf_min}
    if world.robot.holding:
        found[world.robot.holding] = "그리퍼"
    return found


def world_to_text(world: WorldState) -> str:
    """WORLD_V4와 같은 모양의 작업대 설명. 바뀌는 부분만 담는다(좌표는 넣지 않음, interfaces.md 3장)."""
    here = present(world)
    by_cls: dict[str, list[str]] = {}
    for oid in here:
        by_cls.setdefault(cls_of(oid), []).append(oid)
    lines = ["[물건] 종류: 물건ID@칸 (같은 종류가 2개 이상이면 ⚠)"]
    for cls, ids in by_cls.items():
        info = OBJECTS.get(cls, {})
        name = info.get("display_name", cls) + (f"({info['desc']})" if info.get("desc") else "")
        mark = f" ⚠{len(ids)}개" if len(ids) > 1 else ""
        lines.append(f"- {name}{mark}: " + ", ".join(f"{i}@{here[i]}" for i in sorted(ids)))
    # 여러 물건이 같이 쓰는 별명(예: "나사" → A·B): 이 말만으로는 하나를 못 고름
    shared: dict[tuple, list[str]] = {}
    for alias in {a for c in by_cls for a in OBJECTS.get(c, {}).get("aliases", [])}:
        owners = tuple(sorted(c for c in by_cls if alias in OBJECTS.get(c, {}).get("aliases", [])))
        if len(owners) > 1:
            shared.setdefault(owners, []).append(alias)
    for owners, aliases in sorted(shared.items(), key=lambda kv: len(kv[0])):
        names = ", ".join(OBJECTS[c]["display_name"] for c in owners)
        lines.append(f"- 헷갈리는 이름 {'·'.join(sorted(aliases))} → {names} 중 하나 (되묻기)")
    empty = [s for s in world.slots if world.slots[s].occupied_by is None]
    lines.append("[빈 칸] " + " ".join(empty))
    if world.robot.holding:
        lines.append(f"[로봇] 쥐고 있음: {world.robot.holding}")
    lines.append(TASK_LINE)
    return "\n".join(lines)


# ── Safety Gate 초안 (interfaces.md 4장 검사 순서) ─────────────────────────────

MESSAGES = {
    "ESTOP": "비상 정지가 눌려 있어요. 해제한 뒤 다시 말씀해 주세요.",
    "STATE_INVALID": "카메라나 보정 상태를 믿을 수 없어서 지금은 움직이지 않을게요.",
    "PLAN_SCHEMA": "계획을 만들지 못했어요. 다시 말씀해 주세요.",
    "UNKNOWN_SKILL": "제가 할 수 없는 동작이에요.",
    "OBJECT_NOT_FOUND": "그 물건이 작업대에 안 보여요.",
    "AMBIGUOUS": "같은 물건이 여러 개 있어요. 어느 것인지 알려 주세요.",
    "SLOT_OCCUPIED": "놓을 칸이 없거나 이미 차 있어요.",
    "BUDGET_EXCEEDED": "단계가 너무 많아요. 나눠서 말씀해 주세요.",
}


def _fail(verdict, code):
    return GateDecision(verdict=verdict, reason_code=code, message=MESSAGES[code], checked_plan=None)


def validate(plan: dict | None, world: WorldState) -> GateDecision:
    """하나라도 걸리면 멈춘다. Gate는 계획을 고치지 않는다 (OK면 받은 계획 그대로)."""
    # 1. 비상 정지 / World State 못 믿음 / 로봇 미보정
    if world.safety.estop:
        return _fail("REJECT", "ESTOP")
    if not world.valid or not world.robot.calibrated:
        return _fail("REJECT", "STATE_INVALID")
    # 2. 스키마
    if plan is None or not lp.schema_ok(plan):
        return _fail("REJECT", "PLAN_SCHEMA")
    steps = plan["steps"]
    decision = plan["decision"]
    supplied_question = lp.filled(plan["question"])
    supplied_reason = lp.filled(plan["reason"])
    if decision == "ask" and not steps and supplied_question and not supplied_reason:
        return GateDecision("ASK", None, plan["question"])
    if decision == "reject" and not steps and supplied_reason and not supplied_question:
        return GateDecision("REJECT", None, plan["reason"])
    if decision != "execute" or not steps or supplied_question or supplied_reason:
        return _fail("REJECT", "PLAN_SCHEMA")
    # 3. Skill Registry
    if any(s["skill"] not in SAFETY["skills"] for s in steps):
        return _fail("REJECT", "UNKNOWN_SKILL")
    for step in steps:
        skill, object_id, slot_id = step["skill"], step["object_id"], step["slot_id"]
        if skill == "optimize_layout" and (object_id is not None or slot_id is not None):
            return _fail("REJECT", "PLAN_SCHEMA")
        if skill == "hand_over" and slot_id is not None:
            return _fail("REJECT", "PLAN_SCHEMA")
    here = present(world)
    targets = [s["object_id"] for s in steps if s["skill"] != "optimize_layout"]
    # 4. 물건이 지금 있는가
    if any(o is None or o not in here for o in targets):
        return _fail("REJECT", "OBJECT_NOT_FOUND")
    # 5. 같은 종류가 여러 개 (Gate는 사용자 말을 모르므로 보수적으로 되묻기 — 특정했는지 아는 방법은 확인 필요)
    counts: dict[str, int] = {}
    for oid in here:
        counts[cls_of(oid)] = counts.get(cls_of(oid), 0) + 1
    if any(counts[cls_of(o)] > 1 for o in targets):
        return _fail("ASK", "AMBIGUOUS")
    # 6. 목표 칸이 있고 비었는가 — 단계 순서대로 칸 상태를 따라가며 본다 ("L을 S1로 옮기고 T를 A1에" 허용)
    occ = {sid: s.occupied_by for sid, s in world.slots.items()}
    where = here.copy()
    for s in steps:
        skill, obj, slot = s["skill"], s["object_id"], s["slot_id"]
        if skill in {"pick_place", "hand_over"} and obj not in where:
            return _fail("REJECT", "OBJECT_NOT_FOUND")
        if skill == "pick_place":
            if slot not in occ or (occ[slot] is not None and occ[slot] != obj):
                return _fail("REJECT", "SLOT_OCCUPIED")
            src = where.get(obj)
            if src in occ and occ[src] == obj:
                occ[src] = None
            occ[slot], where[obj] = obj, slot
        elif skill == "hand_over":
            # 전달 칸이 차 있으면 못 놓음. 건넨 뒤에는 사람이 가져간다고 보고 비운 채로 둔다 (확인 필요)
            if "H" not in occ or occ["H"] is not None:
                return _fail("REJECT", "SLOT_OCCUPIED")
            src = where.get(obj)
            if src in occ and occ[src] == obj:
                occ[src] = None
            del where[obj]
        elif skill == "verify_result" and slot not in occ:
            return _fail("REJECT", "SLOT_OCCUPIED")
        # optimize_layout은 칸 배정을 LayoutOptimizer가 정하므로 여기서는 따라가지 않음
    # 7. 작업 범위(OUT_OF_REACH): 칸 좌표가 보정(#5) 전이라 null → 건너뜀
    # 8. 단계 수
    if len(steps) > SAFETY["max_steps"]:
        return _fail("REJECT", "BUDGET_EXCEEDED")
    return GateDecision("OK", None, plan.get("goal", ""), plan)


# ── Planner (World State 받기) ───────────────────────────────────────────────

def blocked(world: WorldState) -> bool:
    """언어 모델을 부를 필요가 없는 상태 (Gate 1번에서 어차피 멈춤)."""
    return world.safety.estop or not world.valid or not world.robot.calibrated


def build_messages(utt: str, world: WorldState, layout: str = "system") -> list[dict]:
    """layout="system": #6처럼 시스템 프롬프트 끝(예시 앞)에 작업대 설명.
    layout="user": 바뀌지 않는 시스템·예시를 앞에 두고, 작업대 설명은 마지막 사용자 말 앞에 (접두 캐시에 유리)."""
    text = world_to_text(world)
    if layout == "system":
        system = lp.V4_SYSTEM.replace(lp.WORLD_V4, f"{SLOT_LEGEND}\n{text}")
        last = utt
    elif layout == "user":
        system = lp.V4_SYSTEM.replace(lp.WORLD_V4, f"{SLOT_LEGEND}\n[물건]·[빈 칸]은 마지막 말 앞의 '지금 작업대'를 본다.")
        last = f"[지금 작업대]\n{text}\n\n[사용자 말] {utt}"
    else:
        raise ValueError(layout)
    msgs = [{"role": "system", "content": system}]
    for u, a in lp.V4_SHOTS:
        msgs += [{"role": "user", "content": u}, {"role": "assistant", "content": json.dumps(a, ensure_ascii=False)}]
    msgs.append({"role": "user", "content": last})
    return msgs


def make_prompt(tok, utt, world, layout="system"):
    msgs = build_messages(utt, world, layout)
    try:
        return tok.apply_chat_template(msgs, add_generation_prompt=True, extra_context={"enable_thinking": False})
    except TypeError:
        return tok.apply_chat_template(msgs, add_generation_prompt=True)


def resolve_ids(plan: dict, world: WorldState) -> dict:
    """규칙 사전은 "soma_t_0"처럼 고정 ID를 쓴다. 지금 장면에 그 종류가 딱 하나 있으면 그 ID로 바꾼다.
    없거나 여러 개면 그대로 둔다 (Gate가 OBJECT_NOT_FOUND / AMBIGUOUS로 판단)."""
    here = present(world)
    out = json.loads(json.dumps(plan))
    for s in out.get("steps") or []:
        oid = s.get("object_id")
        if oid is None or oid in here:
            continue
        same = [i for i in here if cls_of(i) == cls_of(oid)]
        if len(same) == 1:
            s["object_id"] = same[0]
    return out


def plan_world(utt: str, world: WorldState, engine=None, mode: str = "hybrid", layout: str = "system"):
    """사용자 말과 World State를 계획으로 바꾼다. engine은 모델 또는 지연 초기화 함수다."""
    if blocked(world):
        return None, "world-blocked", 0.0, 0
    ruled = lp.rule_plan(utt) if mode in ("hybrid", "rule") else None
    if ruled is not None:
        return resolve_ids(ruled, world), "rule", 0.0, 0
    if mode == "rule" or engine is None:
        return None, "rule-miss", 0.0, 0
    if callable(engine):
        engine = engine()
    res = engine["pipe"].generate([make_prompt(engine["tok"], utt, world, layout)], engine["cfg"])
    ttft = round(res.perf_metrics.get_ttft().mean / 1000, 3)
    ntok = res.perf_metrics.get_num_generated_tokens()
    try:
        plan = json.loads(res.texts[0])
    except json.JSONDecodeError:
        return None, "llm-badjson", ttft, ntok
    if not lp.schema_ok(plan):
        return None, "llm-badplan", ttft, ntok
    route = "llm"
    if mode == "hybrid":
        plan, changed = lp.check_llm_plan(plan, utt)
        route = "llm→check" if changed else "llm"
    return resolve_ids(plan, world), route, ttft, ntok


def handle(utt: str, world: WorldState, engine=None, mode: str = "hybrid", layout: str = "system"):
    """말 하나 → Gate 판정. 로봇 실행은 하지 않는다."""
    plan, route, ttft, ntok = plan_world(utt, world, engine, mode, layout)
    if route == "rule-miss":
        return None, plan, route, ttft, ntok
    return validate(plan, world), plan, route, ttft, ntok
