"""Safety Gate — LLM 계획(Plan)을 실행 전에 검사한다 (docs/interfaces.md 4장, Issue #11).

- `validate(plan, world)` → `GateDecision`. 검사 1~8을 순서대로 하고, 처음 걸린 곳에서 멈춘다.
- Gate 는 계획을 고치지 않는다. OK 면 받은 계획을 그대로 `checked_plan` 에 담는다.
- 규칙은 이 파일과 `config/safety.yaml` 에만 있다.
  LLM 은 규칙을 읽거나 바꾸지 않는다 (AGENTS.md 1번).
- 칸 밖에 놓인 물건을 집어도 되는 범위(`checked_area_mm`)도 `config/safety.yaml` 값만 쓴다.
- 검사 9번(다른 팔이 예약한 공유 구역, ARM_CONFLICT)은 단계마다 실행 직전에 보므로
  ActionManager 몫이다.
- 로봇을 움직이지 않는다. World State 를 읽기만 한다.
"""

from __future__ import annotations

import copy
import math
import re
from functools import cache
from pathlib import Path
from typing import Any

import yaml

from app.core.planner import dangerous_request
from app.core.types import GateDecision, Plan, WorldState

RULES_PATH = Path(__file__).resolve().parents[2] / "config" / "safety.yaml"
WORLDS_DIR = Path(__file__).resolve().parents[2] / "config" / "worlds"
UNKNOWN_NAME = "말씀하신 물건"

PLAN_KEYS = {"decision", "goal", "task_id", "steps", "question", "reason"}
STEP_KEYS = {"skill", "object_id", "slot_id"}
DECISIONS = {"execute", "ask", "reject"}

# 사용자에게 보여 줄 말. 무엇이 문제인지 + 다음에 무엇을 하면 되는지 (#89 안)
MESSAGES = {
    "ESTOP": "비상 정지가 눌려 있어요. 해제한 뒤 다시 말씀해 주세요.",
    "STATE_INVALID": "카메라나 로봇 보정 상태를 믿을 수 없어서 지금은 움직이지 않을게요. "
    "상태를 확인한 뒤 다시 말씀해 주세요.",
    "RULES_INVALID": "안전 규칙 파일이 잘못되어 있어서 지금은 움직이지 않을게요. "
    "담당자에게 알려 주세요.",
    "RETRIES_INVALID": "다시 시도한 횟수를 믿을 수 없어서 지금은 움직이지 않을게요. "
    "처음부터 다시 말씀해 주세요.",
    "DANGER": "안전 규칙에 어긋나는 요청이라 할 수 없어요.",
    "EXCLUDED": "{obj_eun} 하지 말라고 하셨어요. 계획에 들어 있어서 하지 않을게요.",
    "PLAN_SCHEMA": "계획을 제대로 만들지 못했어요. 다시 말씀해 주세요.",
    "UNKNOWN_SKILL": "제가 할 수 없는 동작이에요. 건네기 · 옮기기 · 정리 · 확인을 할 수 있어요.",
    # 4번: 등록 안 된 물건은 거절, 등록됐지만 안 보이면 되묻기 (#89 12/03 결정, GenAI #102 와 같음)
    "OBJECT_NOT_FOUND": "{obj_eun} 제가 다룰 수 있는 물건 목록에 없어요.",
    "NOT_VISIBLE": "{obj_i} 지금 안 보여요. 어디 있는지 보여 주실래요?",
    "ALREADY_GIVEN": "{obj_eun} 앞 단계에서 이미 건넸어요. 나눠서 말씀해 주세요.",
    "AMBIGUOUS": "{obj_gwa} 같은 물건이 여러 개 있어요. 어느 칸에 있는 것인지 알려 주세요.",
    "SLOT_OCCUPIED": "{slot} 칸이 없거나 이미 차 있어요. 다른 칸을 말씀해 주세요.",
    # 건네기는 사람이 칸을 고르지 않는다 — 할 일은 전달 칸의 조각을 가져가는 것 (시나리오 A6)
    "HANDOVER_FULL": "전달 칸이 모두 차 있어요. 전달 칸에 있는 조각을 먼저 가져가 주세요.",
    "HANDOVER_MINE_FULL": (
        "이 조각은 {slot}에만 놓을 수 있는데 지금 차 있어요. "
        "전달 칸에 있는 조각을 먼저 가져가 주세요."
    ),
    "OUT_OF_REACH": "{slot}에 닿는 로봇팔이 없어요. 다른 칸을 말씀해 주세요.",
    # 7번: 칸 밖에 놓인 물건이 checked_area_mm 밖 (D-01 · D-02)
    "OUT_OF_AREA": "{obj_i} 로봇팔이 닿지 않는 곳에 있어요. "
    "수납칸 가까이 팔이 닿는 곳에 놓아 주세요.",
    "BUDGET_EXCEEDED": "단계나 다시 시도한 횟수가 너무 많아요. 나눠서 말씀해 주세요.",
}


def load_rules(path: Path = RULES_PATH) -> dict:
    """`config/safety.yaml` 을 읽는다. 사람이 고친 규칙만 쓴다."""
    rules = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    check_rules(rules, where=str(path))
    return rules


def check_rules(rules: Any, where: str = "rules") -> None:
    """규칙 모양을 확인한다. 틀리면 ValueError — 규칙이 망가진 채로 검사를 통과시키지 않는다."""
    if not isinstance(rules, dict):
        raise ValueError(f"Safety 규칙이 dict 가 아니에요: {where}")
    problems = []
    skills = rules.get("skills")
    if not _str_list(skills) or not skills:
        problems.append("skills (Skill 이름 목록)")
    no_target = rules.get("no_target_skills", [])
    if not _str_list(no_target) or (_str_list(skills) and not set(no_target) <= set(skills)):
        problems.append("no_target_skills (skills 안의 이름 목록)")
    for key in ("max_steps", "max_retries_total"):
        value = rules.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            problems.append(f"{key} (0 이상 정수)")
    conf = rules.get("confidence_min")
    if not isinstance(conf, (int, float)) or isinstance(conf, bool) or not 0 <= conf <= 1:
        problems.append("confidence_min (0~1)")
    reach = rules.get("reach")
    if reach is not None and not (
        isinstance(reach, dict) and all(_filled(k) and _str_list(v) for k, v in reach.items())
    ):
        problems.append("reach (칸 ID: [팔 키] 목록)")
    area = rules.get("checked_area_mm")
    if area is not None and not (
        isinstance(area, dict) and all(_filled(k) and _box(v) for k, v in area.items())
    ):
        problems.append("checked_area_mm (팔 키: [[x_min, x_max], [y_min, y_max]] mm)")
    if problems:
        raise ValueError(f"Safety 규칙 형식이 맞지 않아요 ({where}): " + ", ".join(problems))


def _str_list(value: Any) -> bool:
    """빈 칸 없는 문자열만 든 list 인가."""
    return isinstance(value, list) and all(_filled(v) for v in value)


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _box(value: Any) -> bool:
    """[[x_min, x_max], [y_min, y_max]] (유한한 숫자, 작은 값이 앞) 인가.

    YAML 의 .inf · -.inf · .nan 은 숫자로 읽히지만 확인한 범위가 아니다 → 거절 (Codex F5).
    """
    return (
        isinstance(value, list)
        and len(value) == 2
        and all(
            isinstance(r, list)
            and len(r) == 2
            and all(_number(v) and math.isfinite(v) for v in r)
            and r[0] <= r[1]
            for r in value
        )
    )


def _in_box(box: list, x: float, y: float) -> bool:
    """경계 포함 (app/skills/motion.inside 와 같은 규칙)."""
    (x0, x1), (y0, y1) = box
    return x0 <= x <= x1 and y0 <= y <= y1


def area_arms(rules: dict, x: float, y: float) -> set[str]:
    """(x, y) mm 가 checked_area_mm 안에 드는 팔.

    규칙 파일 값만 본다. 팔을 지금 쓸 수 있는지는 따로 본다.
    """
    areas = rules.get("checked_area_mm") or {}
    return {arm for arm, box in areas.items() if _in_box(box, x, y)}


def _inside_slot(obj, slot) -> bool:
    """물건 가운데가 칸 네모 안인가 (위에서 봐서, 여유 없이)."""
    return all(
        abs(float(obj.pose_mm[i]) - float(slot.center_mm[i])) <= float(slot.size_mm[i]) / 2
        for i in range(2)
    )


def _fail(verdict: str, code: str | None, message: str) -> GateDecision:
    return GateDecision(verdict=verdict, reason_code=code, message=message, checked_plan=None)


def _msg(code: str, **kw: str) -> str:
    return MESSAGES[code].format(**kw)


@cache
def display_names(worlds_dir: Path = WORLDS_DIR) -> dict[str, str]:
    """물건 종류 → 한국어 이름 (config/worlds/*.yaml 의 display_name). 읽기만 한다."""
    names: dict[str, str] = {}
    for path in sorted(Path(worlds_dir).glob("*.yaml")):
        catalog = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for cls, item in catalog.items():
            if isinstance(item, dict) and _filled(item.get("display_name")):
                names.setdefault(cls, item["display_name"].strip())
    return names


@cache
def object_words(worlds_dir: Path = WORLDS_DIR) -> dict[str, tuple[str, ...]]:
    """물건 종류 → 사람이 부르는 말 (display_name + aliases, config/worlds/*.yaml). 읽기만 한다."""
    words: dict[str, set[str]] = {}
    for path in sorted(Path(worlds_dir).glob("*.yaml")):
        catalog = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for cls, item in catalog.items():
            if not isinstance(item, dict):
                continue
            names = [item.get("display_name"), *(item.get("aliases") or [])]
            words.setdefault(cls, set()).update(n.strip() for n in names if _filled(n))
    return {cls: tuple(sorted(ws, key=len, reverse=True)) for cls, ws in words.items()}


# "~은 빼고" · "~ 말고" · "~은 건드리지 말고 / 옮기지 마" — 물건을 빼라는 말.
# "던지지 말고" · "세게 놓지 말고" 처럼 방법을 말한 부정은 물건을 뺀 게 아니다 (#85 · #162).
_EXCLUDE_MARK = re.compile(r"지\s*(?:말|마)|빼고|말고")
_EXCLUDE_VERBS = ("건드리", "만지", "옮기", "집", "가져오", "가져가", "꺼내", "주", "쓰")


def excluded_objects(utterance: str | None) -> set[str]:
    """사용자가 말에서 빼라고 한 물건 종류. 계획에 들어 있으면 Gate 가 거절한다."""
    out: set[str] = set()
    if not utterance:
        return out
    start = 0
    for m in _EXCLUDE_MARK.finditer(utterance):
        clause = re.split(r"[,.!?]", utterance[start : m.start()])[-1]
        start = m.end()
        if m.group().startswith("지"):  # 동사 부정 — 빼라는 동사일 때만 ("던지지 말고" 는 아님)
            words = clause.split()
            if not words or not words[-1].endswith(_EXCLUDE_VERBS):
                continue
        for cls, names in object_words().items():
            if any(n in clause for n in names):
                out.add(cls)
    return out


def _has_batchim(word: str) -> bool:
    """마지막 글자에 받침이 있나. 한글이 아니면 받침 없음으로 본다."""
    last = word[-1] if word else ""
    return "가" <= last <= "힣" and (ord(last) - ord("가")) % 28 != 0


def _obj_words(object_id: str, world: WorldState) -> dict[str, str]:
    """메시지에 넣을 물건 이름과 조사. 목록에 없는 물건은 이름 대신 "말씀하신 물건"."""
    name = display_names().get(_cls_of(object_id, world), UNKNOWN_NAME)
    batchim = _has_batchim(name)
    return {
        "obj_i": name + ("이" if batchim else "가"),
        "obj_eun": name + ("은" if batchim else "는"),
        "obj_gwa": name + ("과" if batchim else "와"),
    }


def _as_dict(plan: Plan | dict | None) -> Any:
    """Plan dataclass 든 dict 든 같은 모양(dict)으로. 원본은 건드리지 않는다."""
    if isinstance(plan, Plan):
        return plan.to_dict()
    return copy.deepcopy(plan)


def _shape_ok(p: Any) -> bool:
    """검사 2번: interfaces.md 3장 Plan 모양 (키 · 타입).
    Skill 이름과 단계 수는 3 · 8번에서 본다."""
    if not isinstance(p, dict) or set(p) != PLAN_KEYS:
        return False
    if not isinstance(p["decision"], str) or p["decision"] not in DECISIONS:
        return False
    if not isinstance(p["goal"], str):
        return False
    if not all(p[k] is None or isinstance(p[k], str) for k in ("task_id", "question", "reason")):
        return False
    if not isinstance(p["steps"], list):
        return False
    for s in p["steps"]:
        if not isinstance(s, dict) or set(s) != STEP_KEYS or not isinstance(s["skill"], str):
            return False
        if not all(s[k] is None or isinstance(s[k], str) for k in ("object_id", "slot_id")):
            return False
    return True


def _filled(text: str | None) -> bool:
    return isinstance(text, str) and text.strip() != ""


def _cls_of(object_id: str, world: WorldState) -> str:
    """물건 종류. World State 에 있으면 그 값, 없으면 ID 끝의 _번호를 뗀다 (interfaces.md 1장)."""
    for o in world.objects:
        if o.id == object_id:
            return o.cls
    return re.sub(r"_\d+$", "", object_id)


def present(world: WorldState, confidence_min: float) -> dict[str, str | None]:
    """지금 다룰 수 있는 물건 {id: 칸}. 신뢰도가 낮으면 뺀다.
    로봇이 쥐고 있는 물건은 카메라에 안 보여도 있는 것으로 본다 (칸 = None)."""
    found: dict[str, str | None] = {
        o.id: o.slot_id for o in world.objects if o.confidence >= confidence_min
    }
    for robot in world.robots.values():
        if robot.holding:
            found[robot.holding] = None
    return found


def _said(utterance: str, name: str | None) -> bool:
    """사용자 말에 물건 ID · 칸 이름이 낱말 전체로 들어 있나 (block_blue_1 ≠ block_blue_10)."""
    return bool(name) and bool(
        re.search(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", utterance)
    )


def _user_picked(
    utterance: str | None,
    candidates: dict[str, str | None],
    planned: set[str],
    destinations: set[str],
) -> bool:
    """같은 종류 물건 여럿 중 사용자가 가리킨 것이 계획의 물건과 같은가.

    candidates: 같은 종류 물건 {id: 지금 칸}. planned: 그중 계획이 다루는 물건.
    - 물건 ID 를 말했으면: 말한 ID 들 = 계획의 물건이어야 한다.
    - ID 가 없으면 칸 이름으로 본다. 계획의 목표 칸으로 쓰인 이름은 출발 칸 지정으로 보지 않는다
      ("S2 의 파랑을 S1 에" 에서 S1 은 목표 칸).
    - 사용자 말을 모르거나, 가리킨 것이 없거나, 계획과 다르면 False (되묻기).
    """
    if not utterance:
        return False
    by_id = {oid for oid in candidates if _said(utterance, oid)}
    if by_id:
        return by_id == planned
    by_slot = {
        oid for oid, sid in candidates.items() if sid not in destinations and _said(utterance, sid)
    }
    return by_slot == planned


def usable_arms(world: WorldState) -> set[str]:
    """지금 쓸 수 있는 팔: 보정됐고, 연결이 끊기거나 비상 정지 상태가 아님."""
    return {
        arm_id
        for arm_id, r in world.robots.items()
        if r.calibrated and r.state not in ("DISCONNECTED", "ESTOP")
    }


def _handover_slot(world: WorldState, occ: dict | None = None, reachable=None) -> str | None:
    """사람에게 건네는 칸 (zone = handover). 비어 있는 것을 먼저 고른다.

    reachable(칸 → bool)를 주면 비어 있고 물건을 집을 팔이 닿는 칸을 먼저 고른다
    (소마 작업대: 팔 1 쪽 물건은 H1, 팔 2 쪽 물건은 H2 — #16 Codex 3차 검증).
    """
    slots = [sid for sid, s in world.slots.items() if s.zone == "handover"]
    occ = occ if occ is not None else {sid: world.slots[sid].occupied_by for sid in slots}
    empty = [sid for sid in slots if occ.get(sid) is None]
    usable = [sid for sid in empty if reachable is None or reachable(sid)]
    return (usable or empty or slots or [None])[0]


def _handover_word(slot_id: str) -> str:
    """전달 칸 id → 말 ("H1" → "전달 칸 1", workbench.slot_word 와 같음)."""
    num = slot_id.removeprefix("H")
    return f"전달 칸 {num}" if num.isdigit() else f"전달 칸 {slot_id}"


def _handover_mine_full(world: WorldState, occ: dict, obj: str, can, slot: str | None) -> str:
    """고른 전달 칸(slot)에 물건을 집을 팔이 안 닿는데, 그 팔이 닿는 전달 칸이 있고 모두 차 있으면
    그 칸들의 말 ("전달 칸 1"). 아니면 "" — 닿는 팔이 아예 없으면 지금처럼 7번(닿는 팔)이 거절한다.

    소마 작업대는 팔마다 닿는 전달 칸이 하나다 (H1 = 팔 1, H2 = 팔 2). 팔 1 쪽 조각을 달라는데
    H1 이 차 있으면 _handover_slot 이 빈 H2 를 골라 "S3 칸에 닿는 로봇팔이 없어요. 다른 칸을
    말씀해 주세요" 로 거절했다 — 사람이 할 일(전달 칸 조각 가져가기)과 다른 말 (시나리오 A5).
    고른 칸이 비어 있을 때만 본다: 다 찼으면 _handover_slot 이 첫 칸을 돌려주는데, 그때는 어느 팔
    쪽 물건이든 A6("전달 칸이 모두 차 있어요")이어야 한다 (R6-F1).
    """
    if can is None or slot is None or occ.get(slot) is not None or can(slot):
        return ""
    mine = [
        sid
        for sid, s in world.slots.items()
        if s.zone == "handover" and can(sid) and occ.get(sid) not in (None, obj)
    ]
    return " · ".join(_handover_word(sid) for sid in mine)


def validate(
    plan: Plan | dict | None,
    world: WorldState,
    *,
    utterance: str | None = None,
    retries_used: int = 0,
    rules: dict | None = None,
) -> GateDecision:
    """Plan 을 검사해 OK · ASK · REJECT 를 낸다 (interfaces.md 4장 1~8번).

    utterance: 사용자 말. 주면 위험한 말 거절과 5번(특정했는가)에 쓴다.
        안 주면 같은 종류가 여럿일 때 되묻는다.
    retries_used: 이 Plan 에서 지금까지 다시 시도한 횟수 (8번 재시도 예산). 0 이상 정수.
        세는 일과 새 Plan 에서 0 으로 되돌리는 일은 ActionManager 몫이다.
    rules: 시험용 규칙. 없으면 `config/safety.yaml`.
        규칙이 망가졌으면 예외 대신 REJECT(STATE_INVALID)를 돌려준다.
    """
    # 규칙이 망가졌으면 예외로 끝내지 않고 "실행 안 함"으로 돌려준다 (모르면 안 움직임)
    try:
        if rules is None:
            rules = load_rules()
        else:
            check_rules(rules)
    except (OSError, ValueError, yaml.YAMLError):
        return _fail("REJECT", "STATE_INVALID", _msg("RULES_INVALID"))
    arms_ok = usable_arms(world)

    # 1. 비상 정지 / World State 못 믿음 / 쓸 수 있는 팔이 없음 (모두 미보정 · 연결 끊김)
    if world.safety.estop or any(r.state == "ESTOP" for r in world.robots.values()):
        return _fail("REJECT", "ESTOP", _msg("ESTOP"))
    if not world.valid or not arms_ok:
        return _fail("REJECT", "STATE_INVALID", _msg("STATE_INVALID"))
    # 재시도 횟수는 0 이상 정수여야 한다 (음수 · 실수 · True 는 예산을 속일 수 있음)
    if not isinstance(retries_used, int) or isinstance(retries_used, bool) or retries_used < 0:
        return _fail("REJECT", "STATE_INVALID", _msg("RETRIES_INVALID"))
    # 금지 동작: 위험한 말은 계획이 무엇이든 거절 (규칙은 app/core/planner.py DANGER 한 곳)
    if utterance and dangerous_request(utterance):
        return _fail("REJECT", None, _msg("DANGER"))

    # 2. Plan 모양
    p = _as_dict(plan)
    if not _shape_ok(p):
        return _fail("REJECT", "PLAN_SCHEMA", _msg("PLAN_SCHEMA"))
    steps = p["steps"]
    if p["decision"] == "ask":
        if steps or not _filled(p["question"]):
            return _fail("REJECT", "PLAN_SCHEMA", _msg("PLAN_SCHEMA"))
        return _fail("ASK", "AMBIGUOUS", p["question"])
    if p["decision"] == "reject":
        # 계획기가 스스로 거절. 코드는 PLANNER_REJECT 합의 전이라 None (interfaces.md 9-3 19번)
        if steps or not _filled(p["reason"]):
            return _fail("REJECT", "PLAN_SCHEMA", _msg("PLAN_SCHEMA"))
        return _fail("REJECT", None, p["reason"])
    if not steps or _filled(p["question"]) or _filled(p["reason"]):
        return _fail("REJECT", "PLAN_SCHEMA", _msg("PLAN_SCHEMA"))

    # 3. Skill 이 Registry 에 있는가 + Skill 별 칸 쓰임
    no_target = set(rules.get("no_target_skills", []))
    for s in steps:
        if s["skill"] not in rules["skills"]:
            return _fail("REJECT", "UNKNOWN_SKILL", _msg("UNKNOWN_SKILL"))
    for s in steps:
        skill, obj, slot = s["skill"], s["object_id"], s["slot_id"]
        bad = (
            (skill in no_target and (obj is not None or slot is not None))
            or (skill == "hand_over" and (obj is None or slot is not None))
            or (skill in ("pick_place", "verify_result") and (obj is None or slot is None))
        )
        if bad:
            return _fail("REJECT", "PLAN_SCHEMA", _msg("PLAN_SCHEMA"))

    # 말에서 빼라고 한 물건이 계획에 들어 있으면 거절 ("노랑은 빼고 파랑 줘" → 노랑을 집는 계획)
    #   #85 · #162: '~하지 말고' 를 실행으로 바꾸기 전에 이 실수를 먼저 막는다 (GenAI 12/03)
    banned = excluded_objects(utterance)
    for s in steps:
        if s["object_id"] and _cls_of(s["object_id"], world) in banned:
            return _fail("REJECT", None, _msg("EXCLUDED", **_obj_words(s["object_id"], world)))

    # 4. 물건이 등록됐고 지금 World State 에 있는가
    #    - 등록 안 된 물건(물건 목록 config/worlds 에 없음) → 바로 거절
    #    - 등록됐지만 안 보임 → 되묻기 후보로만 기억하고 5~8번을 끝까지 본다.
    #      다른 곳에서 거절이 나오면 거절, 아니면 마지막에 되묻는다 (단계 순서와 상관없이 같은 답)
    here = present(world, float(rules["confidence_min"]))
    targets = [s["object_id"] for s in steps if s["object_id"] is not None]
    for obj in targets:
        if obj not in here and _cls_of(obj, world) not in display_names():
            return _fail(
                "REJECT", "OBJECT_NOT_FOUND", _msg("OBJECT_NOT_FOUND", **_obj_words(obj, world))
            )
    not_seen = list(dict.fromkeys(t for t in targets if t not in here))
    targets = [t for t in targets if t in here]

    # 5. 같은 종류가 여러 개인데 사용자가 특정하지 않았는가
    #    같은 종류가 하나뿐이어도, 사용자가 다른 것을 가리켰으면 되묻는다
    destinations = {s["slot_id"] for s in steps if s["skill"] == "pick_place"}
    for obj in dict.fromkeys(targets):
        cls = _cls_of(obj, world)
        same = {oid: sid for oid, sid in here.items() if _cls_of(oid, world) == cls}
        planned = {t for t in targets if t in same}
        if len(same) > 1 and not _user_picked(utterance, same, planned, destinations):
            return _fail("ASK", "AMBIGUOUS", _msg("AMBIGUOUS", **_obj_words(obj, world)))

    # 6. 목표 칸이 있고 비어 있는가 — 단계 순서대로 칸 상태를 따라간다
    #    ("L 을 S1 으로 옮기고 T 를 L 이 있던 칸에" 같은 계획을 허용)
    occ = {sid: s.occupied_by for sid, s in world.slots.items()}
    where = dict(here)
    held_by = {r.holding: arm_id for arm_id, r in world.robots.items() if r.holding}
    reach = {sid: set(arms) for sid, arms in (rules.get("reach") or {}).items()}
    # 칸 밖에 놓인 물건 → 그 자리(pose_mm x, y)가 checked_area_mm 안인 팔
    # (규칙 파일 값만)
    conf_min = float(rules["confidence_min"])
    loose = {
        o.id: area_arms(rules, float(o.pose_mm[0]), float(o.pose_mm[1]))
        for o in world.objects
        if o.confidence >= conf_min and o.slot_id is None and o.id not in held_by
    }
    # 칸 조각으로 보지만 칸 네모 밖에 걸친 물건 (grasp.yaml slot_margin_mm) → 칸 밖 물건과
    # 같이 자리도 본다. 여유가 확인한 범위를 넓히지 않게 (Codex 12/13)
    edge = {
        o.id: area_arms(rules, float(o.pose_mm[0]), float(o.pose_mm[1]))
        for o in world.objects
        if o.slot_id in world.slots and not _inside_slot(o, world.slots[o.slot_id])
    }

    def _src_arms(obj: str, src: str | None, holder: str | None) -> set[str]:
        """물건을 집을 수 있는 팔.

        칸이면 그 칸에 닿는 팔, 쥐었으면 그 팔, 칸 밖이면 범위의 팔.
        """
        if src is not None:
            arms = reach.get(src, set())
            return arms & edge[obj] if obj in edge and src == here.get(obj) else arms
        if holder is not None:
            return {holder}
        return loose.get(obj, set())

    def _can_reach(dst: str, obj: str, src: str | None, holder: str | None) -> bool:
        return bool(reach.get(dst, set()) & arms_ok & _src_arms(obj, src, holder))

    # (목표 칸, 물건, 지금 칸, 쥐고 있는 팔)
    moves: list[tuple[str, str, str | None, str | None]] = []
    for s in steps:
        skill, obj, slot = s["skill"], s["object_id"], s["slot_id"]
        if skill in ("pick_place", "hand_over") and obj in not_seen:
            # 안 보이는 물건은 칸 상태를 따라갈 수 없다 — 놓을 칸이 있는지만 본다
            if skill == "pick_place" and slot not in occ:
                return _fail("REJECT", "SLOT_OCCUPIED", _msg("SLOT_OCCUPIED", slot=slot))
            continue
        if skill in ("pick_place", "hand_over"):
            if obj not in where:  # 앞 단계에서 이미 건넨 물건
                return _fail(
                    "REJECT", "OBJECT_NOT_FOUND", _msg("ALREADY_GIVEN", **_obj_words(obj, world))
                )
            if skill == "hand_over":
                src0, holder0 = where[obj], held_by.get(obj)
                can = (
                    (lambda h, o=obj, s=src0, k=holder0: _can_reach(h, o, s, k)) if reach else None
                )
                slot = _handover_slot(world, occ, can)
                mine = _handover_mine_full(world, occ, obj, can, slot)
                if mine:  # 집을 팔이 닿는 전달 칸은 있는데 모두 참 (A5)
                    return _fail("REJECT", "SLOT_OCCUPIED", _msg("HANDOVER_MINE_FULL", slot=mine))
            if slot is None or slot not in occ or occ[slot] not in (None, obj):
                if skill == "hand_over" and slot is not None:  # 전달 칸이 있는데 모두 참 (A6)
                    return _fail("REJECT", "SLOT_OCCUPIED", _msg("HANDOVER_FULL"))
                return _fail("REJECT", "SLOT_OCCUPIED", _msg("SLOT_OCCUPIED", slot=slot or "전달"))
            src = where[obj]
            if src in occ and occ[src] == obj:
                occ[src] = None
            moves.append((slot, obj, src, held_by.pop(obj, None) if src is None else None))
            if skill == "pick_place":
                occ[slot], where[obj] = obj, slot
            else:
                # 계획 단계에서는 건넨 뒤 전달 칸이 빈다고 본다.
                # 실행 직전에 ActionManager 가 실제로 비었는지 다시 본다 (interfaces.md 9-3 25번)
                del where[obj]
        elif slot is not None and slot not in occ:  # verify_result 가 없는 칸을 보라고 함
            return _fail("REJECT", "SLOT_OCCUPIED", _msg("SLOT_OCCUPIED", slot=slot))

    # 7. 집을 곳과 놓을 곳에 모두 닿는, 쓸 수 있는 팔이 하나라도 있는가
    #    - 칸에 있는 물건: 그 칸과 목표 칸에 모두 닿는 팔
    #    - 팔이 쥐고 있는 물건: 그 팔이 목표 칸에 닿아야 함
    #    - 칸 밖에 놓인 물건: 그 자리(pose_mm x, y)가 팔의 checked_area_mm 안이고
    #      그 팔이 목표 칸에도 닿아야 함.
    #      범위는 config/safety.yaml 값만 쓴다 (LLM 이 못 바꿈).
    #      범위 밖 · 범위가 없으면 거절 (모르면 안 움직임, D-01 · D-02)
    for dst, obj, src, holder in moves:
        arms = reach.get(dst, set()) & arms_ok
        if not arms:
            return _fail("REJECT", "OUT_OF_REACH", _msg("OUT_OF_REACH", slot=f"{dst} 칸"))
        arms &= _src_arms(obj, src, holder)
        if not arms:
            if (src is None and holder is None) or (obj in edge and src == here.get(obj)):
                # 칸 밖에 놓였거나 칸 경계에 걸친 물건
                return _fail(
                    "REJECT", "OUT_OF_REACH", _msg("OUT_OF_AREA", **_obj_words(obj, world))
                )
            here_name = f"{src} 칸" if src else "지금 물건이 있는 곳"
            return _fail("REJECT", "OUT_OF_REACH", _msg("OUT_OF_REACH", slot=here_name))

    # 8. 단계 수 · 재시도 예산
    if len(steps) > int(rules["max_steps"]) or retries_used > int(rules["max_retries_total"]):
        return _fail("REJECT", "BUDGET_EXCEEDED", _msg("BUDGET_EXCEEDED"))

    # 4번에서 미뤄 둔 되묻기: 다른 검사가 모두 통과했을 때만
    if not_seen:
        return _fail(
            "ASK", "OBJECT_NOT_FOUND", _msg("NOT_VISIBLE", **_obj_words(not_seen[0], world))
        )

    return GateDecision(
        verdict="OK", reason_code=None, message=p["goal"], checked_plan=Plan.from_dict(p)
    )
