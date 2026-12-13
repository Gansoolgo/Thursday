"""Plan 단계 → 등록된 Skill 실행 (#180, interfaces 5장). 화면(한방 자율 모드)이 부르는 한 곳.

- Skill 이름 → 클래스 표 (`SKILL_CLASSES`). 표에 있어도 모듈 · 클래스가 아직 없으면 UNAVAILABLE.
  Skill 은 `cls(arms, observe=...)` 로 만든다 (#10 `PickPlaceSkill` · `HandOverSkill` 과 같은 모양).
  표의 이름은 Plan 스키마의 Skill 목록(app/core/planner.SKILLS) 안에 있어야 한다 (테스트로 확인).
- 실행하는 단계는 Gate 가 World State 로 검사한 계획이다 (물건 종류 → 물건 하나로 바뀐 것).
- World State 가 없으면 (카메라 #14 전) 팔을 움직이지 않고 HOLD (STATE_INVALID).
  물건 · 칸 위치를 모르는 채로 움직이면 엉뚱한 곳으로 가기 때문이다. 두 번째 단계부터는
  World State 를 새로 받아야 한다 (observe).
- 쓸 수 있는 팔이 없어도 HOLD. Skill 안의 예외는 FAILED 로 바꿔 돌려준다 (화면이 멈추지 않게).
- 팔은 넘겨받은 것만 쓴다. 연결 · 끊기 · 정지 풀기는 하지 않는다.
- 화면은 `run_steps` 를 별도 스레드에서 부른다 (app/ui/devices.start_job) — 도는 동안에도 ■ 정지 ·
  손 감지 정지가 처리되게.
"""

from __future__ import annotations

import importlib
import time
from collections.abc import Callable, Mapping, Sequence

from app.core.types import PlanStep, Skill, SkillResult, WorldState

# 새 Skill = 한 줄. 모듈 경로, 클래스 이름.
SKILL_CLASSES: dict[str, tuple[str, str]] = {
    "pick_place": ("app.skills.pick_place", "PickPlaceSkill"),
    "hand_over": ("app.skills.pick_place", "HandOverSkill"),
}

NO_WORLD = "World State 없음 (카메라 #14 전) — 팔을 움직이지 않음"
NO_ARM = "쓸 수 있는 팔로워 없음 (연결 · 원격조작 확인)"
NO_FRESH = "다음 단계 전에 World State 를 새로 받지 못함 (카메라 #14 전) — 팔을 움직이지 않음"

Observe = Callable[[], "WorldState | Mapping | None"]
Make = Callable[[str, Mapping[str, object], "Observe | None"], "Skill | None"]


def make_skill(
    name: str,
    arms: Mapping[str, object],
    observe: Observe | None = None,
    setups: Mapping[str, object] | None = None,
    posture: Callable | None = None,
    sees_all: Callable[[], bool] | None = None,
) -> Skill | None:
    """이름으로 Skill 을 만든다. 표에 없거나 모듈 · 클래스가 아직 없으면 None.

    observe: 놓은 뒤 World State 를 다시 받는 함수 (#10 Skill 이 결과 확인에 씀). 없으면 Skill 은
    놓은 뒤 결과를 확인하지 못해 HOLD 를 돌려준다 (사람 확인).
    setups: 팔별 값 (pick_place.ArmSetup). None 이면 Skill 기본값 (pick_place.DEFAULT_SETUPS).
    posture: 물건 → 지금 자세의 칸 (pick_place posture). None 이면 Skill 기본 규칙.
    sees_all: 작업대에 확실히 모르는 물체가 없나 (pick_place sees_all). None 이면 모름.
    """
    entry = SKILL_CLASSES.get(name)
    if entry is None:
        return None
    mod_name, cls_name = entry
    try:
        mod = importlib.import_module(mod_name)
    except ModuleNotFoundError as e:
        if e.name != mod_name:  # 모듈은 있는데 그 안의 import 가 깨진 것 → 숨기지 않는다
            raise
        return None
    cls = getattr(mod, cls_name, None)
    if cls is None:
        return None
    kw: dict = {} if setups is None else {"setups": setups}  # 팔별 값 (대기 자세 = 쉬는 자리)
    if posture is not None:
        kw["posture"] = posture
    if sees_all is not None:
        kw["sees_all"] = sees_all
    return cls(arms, observe=None if observe is None else (lambda: to_world(observe())), **kw)


def to_step(step: Mapping) -> PlanStep:
    """Plan 단계 dict → PlanStep. Gate 가 검사한 계획(interfaces 3장: object_id · slot_id)을 받는다.

    화면 계획 모양({"skill", "args": {...}})도 읽지만, 실행에는 Gate 가 검사한 계획을 넘긴다
    (물건 종류 이름 → World State 의 물건 하나로 바뀐 것).
    """
    args = step.get("args")
    src = step if args is None else args
    return PlanStep(step["skill"], src.get("object_id"), src.get("slot_id"))


def to_world(world: WorldState | Mapping | None) -> WorldState | None:
    """화면이 가진 World State (interfaces 1장 dict 또는 WorldState) → WorldState. 없으면 None."""
    if world is None or isinstance(world, WorldState):
        return world
    return WorldState.from_dict(dict(world))


def run_step(
    step: Mapping,
    world: WorldState | Mapping | None,
    arms: Mapping[str, object],
    clock: Callable[[], float] = time.time,
    make: Make = make_skill,
    observe: Observe | None = None,
) -> SkillResult:
    """Plan 단계 하나를 실행한다. 팔을 움직이기 전에 막히면 그 이유를 SkillResult 로 돌려준다."""
    t0 = clock()

    def result(status: str, code: str | None, **obs) -> SkillResult:
        return SkillResult(status, code, obs, t0, clock())

    try:
        skill = make(step["skill"], arms, observe)
    except Exception as e:  # Skill 을 못 만듦 (import · 생성 오류) → 앞 단계 결과는 그대로 둔다
        return result("FAILED", None, error=f"{type(e).__name__}: {e}")
    if skill is None:
        return result("UNAVAILABLE", None)
    try:
        w = to_world(world)
    except Exception as e:  # 형식이 틀린 World State
        return result("HOLD", "STATE_INVALID", reason=f"World State 형식 오류: {e}")
    if w is None:
        return result("HOLD", "STATE_INVALID", reason=NO_WORLD)
    if not arms:
        return result("HOLD", None, reason=NO_ARM)
    try:
        return skill.execute(to_step(step), w)
    except Exception as e:  # Skill 안의 오류는 실패로 기록 (화면은 계속)
        return result("FAILED", None, error=f"{type(e).__name__}: {e}")


def run_steps(
    steps: Sequence[Mapping],
    world: WorldState | Mapping | None,
    arms: Mapping[str, object],
    cancelled: Callable[[], bool] = lambda: False,
    clock: Callable[[], float] = time.time,
    make: Make = make_skill,
    observe: Observe | None = None,
) -> list[SkillResult]:
    """Plan 단계를 차례로. 하나라도 SUCCESS 가 아니면 멈춘다.

    - 첫 단계는 world (Gate 가 검사할 때 본 World State) 로, 다음 단계부터는 observe() 로 새로 받은
      World State 로 실행한다. observe 가 없으면 다음 단계는 HOLD (옮긴 물건 · 찬 칸을 모르므로).
    - ■ 정지(cancelled) 뒤에는 다음 단계를 시작하지 않고 HOLD (ESTOP) 를 남긴다.
      도는 단계 안의 정지는 팔(stop)과 Skill 의 위험 검사가 맡는다.
    - 별도 스레드에서 부르므로 화면 상태를 읽지 않는다.
    """
    out: list[SkillResult] = []
    for i, step in enumerate(steps):
        t = clock()
        if cancelled():
            out.append(SkillResult("HOLD", "ESTOP", {"reason": "■ 정지 — 실행 안 함"}, t, t))
            break
        if i > 0:
            if observe is None:
                out.append(SkillResult("HOLD", "STATE_INVALID", {"reason": NO_FRESH}, t, t))
                break
            try:
                world = observe()
            except Exception as e:
                err = {"reason": f"World State 받기 오류: {type(e).__name__}: {e}"}
                out.append(SkillResult("HOLD", "STATE_INVALID", err, t, clock()))
                break
        r = run_step(step, world, arms, clock, make, observe)
        out.append(r)
        if r.status != "SUCCESS":
            break
    return out
