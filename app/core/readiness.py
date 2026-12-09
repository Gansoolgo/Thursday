"""준비 상태 점검 (R1 · R2, 계획서 docs/plan/proposals/2026-12-09_scenario-1-2.md 1-3 R).

앱을 켜면 써스데이는 준비 상태여야 한다. 팔이 연결돼 토크가 켜져 있고, 접힌 자세(또는 대기
자세)로 쉬고, 정면 카메라가 작업대를 보고 손을 감지하며, 계획기와 귀가 준비돼 있다. 그러면
사람이 무엇을 시키든 바로 시작한다.

이 모듈은 **계산만** 한다. 장치 상태 · 보기 상태를 받아 항목마다 셋 중 하나로 나눈다.
- ok: 준비됨
- wait: 잠깐 없음 (켠 직후 · 첫 화면 전). 시키면 두뇌가 기다렸다가 이어 간다 (R4). 말하지 않는다.
- missing: 사람이 할 일이 있다. 켤 때 한 번 이유와 할 일을 말한다 (R2).

켠 뒤 settled (정한 시간이 지남) 이면 아직 wait 인 보기 · 손 감지는 missing 으로 바꾼다 —
그때까지 안 오면 잠깐이 아니라 고장이다.

팔 자세는 arm_pose 로 나눈다. 접힌 자세 · 대기 자세 · 출발 범위 안 · 대기 자세로 옮길 수 있는
자리는 모두 준비된 자세다 (R3: 시키면 펴기를 첫 걸음으로 넣는다). 옮길 수 없는 자리(사람 구역 ·
건넴 띠 위 등)만 사람이 할 일이다.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

OK, WAIT, MISSING = "ok", "wait", "missing"

# 켠 뒤 이만큼 지나도 안 오는 보기 · 손 감지는 고장으로 본다 (안). 위 카메라 · 모델을 읽고
# 첫 결과를 내는 데 실물에서 10초 안팎 걸린다 (확인 필요).
SETTLE_S = 20.0

# 팔 자세 이름
FOLD, STANDBY, READY, MOVABLE, STUCK = "fold", "standby", "ready", "movable", "stuck"
POSE_WORDS = {
    FOLD: "접힌 자세",
    STANDBY: "대기 자세",
    READY: "작업 범위 안",
    MOVABLE: "작업 범위 밖이지만 스스로 돌아올 수 있음",
    STUCK: "스스로 돌아올 수 없는 자리",
}

CONNECT_TODO = "다 연결해 줘 라고 말하거나 설정 탭에서 연결해 주세요."


@dataclass(frozen=True)
class Item:
    """점검 항목 하나.

    key: 기계용 이름 ("arm:follower_1", "world" …).
    name: 사람용 이름 ("팔 1", "작업대 보기").
    state: OK · WAIT · MISSING.
    why: 빠진 · 기다리는 까닭 (화면 · 말).
    todo: 사람이 할 일 (MISSING 일 때).
    """

    key: str
    name: str
    state: str
    why: str = ""
    todo: str = ""

    def line(self) -> str:
        """화면 한 줄."""
        if self.state == OK:
            return f"{self.name}: 준비됨" + (f" ({self.why})" if self.why else "")
        text = f"{self.name}: {self.why or ('기다리는 중' if self.state == WAIT else '안 됨')}"
        return f"{text} — {self.todo}" if self.todo else text


@dataclass(frozen=True)
class Report:
    items: tuple[Item, ...]

    @property
    def missing(self) -> list[Item]:
        return [i for i in self.items if i.state == MISSING]

    @property
    def waiting(self) -> list[Item]:
        return [i for i in self.items if i.state == WAIT]

    @property
    def ready(self) -> bool:
        return all(i.state == OK for i in self.items)

    @property
    def state(self) -> str:
        """전체: "ready" · "waiting" (사람이 할 일은 없음) · "missing"."""
        if self.missing:
            return "missing"
        return "waiting" if self.waiting else "ready"

    def speech(self, limit: int = 3) -> str:
        """켤 때 한 번 하는 말. 준비됐으면 짧게, 빠진 것이 있으면 이유와 할 일."""
        if self.state == "ready":
            return "준비됐어요."
        if self.state == "waiting":
            return "작업대를 보는 중이에요. 시키시면 보이는 대로 시작할게요."
        miss = self.missing
        parts = ["준비가 덜 됐어요."]
        todos: list[str] = []
        for i in miss[:limit]:
            parts.append(f"{i.name}: {i.why}.")
            if i.todo and i.todo not in todos:
                todos.append(i.todo)
        if len(miss) > limit:
            parts.append(f"그 밖에 {len(miss) - limit}개는 화면에 있어요.")
        return " ".join(parts + todos)

    def to_dict(self) -> dict:
        """화면 스냅숏 값 (JSON 으로 바꿀 수 있음)."""
        return {
            "state": self.state,
            "lines": [i.line() for i in self.items if i.state != OK],
            "items": [
                {"key": i.key, "name": i.name, "state": i.state, "why": i.why, "todo": i.todo}
                for i in self.items
            ],
        }


# ---------------------------------------------------------------- 팔 자세
def arm_pose(
    tip: Callable[[Sequence[float]], Sequence[float]],
    q: Sequence[float] | None,
    arm_id: str,
    *,
    fold: Sequence[float] | None,
    standby: Sequence[float] | None,
    area,
    env,
) -> str | None:
    """지금 관절 q 의 자세 이름 (FOLD · STANDBY · READY · MOVABLE · STUCK). 모르면 None.

    fold: config 접힌 자세 (관절 5개 또는 손끝 3개). standby: 대기 자세 손끝 (mm).
    area: Skill 출발 범위 (motion.CHECKED_AREA). env: 대기 · 접기 이동 범위 (standby.envelope).
    """
    from app.skills import standby as sb

    if q is None:
        return None
    try:
        if fold is not None and sb.at_fold(tip, q, fold):
            return FOLD
        p = [float(v) for v in tip(q)[:3]]
        if standby is not None and math.dist(p, [float(v) for v in standby]) <= sb.ARRIVE_TOL_MM:
            return STANDBY
        if sb.start_outside(tip, q, area) is None:
            return READY
        if sb.can_start(tip, q, env, arm_id):
            return MOVABLE
    except Exception:  # 계산이 깨지면 모르는 것으로 (점검이 앱을 멈추지 않게)
        return None
    return STUCK


# ---------------------------------------------------------------- 점검
def check(
    *,
    devices: Mapping,
    followers: Mapping[str, str],
    names: Mapping[str, str],
    poses: Mapping[str, str | None],
    world: Mapping | None,
    world_state: bool,
    eyes: Mapping | None,
    hand_fresh: bool,
    voice: Mapping | None = None,
    planner_problem: str | None = None,
    assembly_problem: str | None = None,
    settled: bool = False,
) -> Report:
    """장치 · 보기 상태 → Report.

    devices: hub.status() ({"arms": {자리: {...}}, "cams": {자리: {...}}, "estop": bool}).
    followers: 팔로워 {보정 id: 자리} (hub.follower_ids()). names: {보정 id: "팔 1"}.
    poses: {보정 id: arm_pose 결과}. world: 작업대 보기 status() (없으면 None = 보기 부품 없음).
    world_state: 지금 World State 를 읽을 수 있나. eyes: 손 감지 status() (없으면 None).
    hand_fresh: 손 감지가 최근에 돌았나. voice: 귀 status() (없으면 None = 귀 없이 켬 → 점검 안 함).
    planner_problem · assembly_problem: 빠진 까닭 (없으면 None).
    settled: 켠 뒤 SETTLE_S 가 지났나 — 지났으면 아직 안 온 보기 · 손 감지는 고장으로 본다.
    """
    items: list[Item] = []
    arms = devices.get("arms") or {}
    cams = devices.get("cams") or {}

    if devices.get("estop"):
        items.append(
            Item("estop", "정지", MISSING, "정지 상태", "확인한 뒤 화면에서 정지를 풀어 주세요.")
        )

    for arm_id, slot in sorted(followers.items()):
        name = names.get(arm_id, arm_id)
        a = arms.get(slot) or {}
        if not a.get("ok"):
            why = a.get("error") or a.get("status") or "연결 안 됨"
            items.append(Item(f"arm:{arm_id}", name, MISSING, str(why), CONNECT_TODO))
            continue
        torque = a.get("torque_on")
        if torque is False:
            todo = "설정 탭에서 토크를 켜 주세요."
            items.append(Item(f"arm:{arm_id}", name, MISSING, "토크 꺼짐", todo))
            continue
        pose = poses.get(arm_id)
        if pose == STUCK:
            todo = "손으로 접힌 자세 쪽으로 옮겨 주세요."
            items.append(Item(f"arm:{arm_id}", name, MISSING, POSE_WORDS[STUCK], todo))
        elif pose is None or torque is None:
            why = "자세 읽는 중" if pose is None else "토크 읽는 중"
            items.append(Item(f"arm:{arm_id}", name, MISSING if settled else WAIT, why))
        else:
            items.append(Item(f"arm:{arm_id}", name, OK, POSE_WORDS[pose]))

    top = cams.get("top") or {}
    cam_ok = bool(top.get("ok"))
    cam_name = str(top.get("name") or "정면 카메라")
    if not cam_ok:
        why = top.get("error") or top.get("status") or "연결 안 됨"
        items.append(Item("cam:top", cam_name, MISSING, str(why), CONNECT_TODO))

    # 작업대 보기 · 손 감지는 정면 카메라에 달려 있다. 카메라가 없으면 그 까닭 하나만 말한다
    items.append(_watcher("world", "작업대 보기", world, world_state, cam_ok, settled))
    items.append(_watcher("hands", "손 감지", eyes, hand_fresh, cam_ok, settled))

    if voice is not None:
        if not voice.get("ear_on"):
            why = voice.get("asr") or voice.get("mic") or "귀가 꺼져 있음"
            items.append(Item("voice", "귀(말 듣기)", MISSING, str(why), "마이크를 확인해 주세요."))
        elif voice.get("asr"):
            items.append(Item("voice", "귀(말 듣기)", MISSING, str(voice["asr"]), ""))
        else:
            items.append(Item("voice", "귀(말 듣기)", OK))
    if planner_problem:
        items.append(Item("planner", "계획기", MISSING, planner_problem, ""))
    else:
        items.append(Item("planner", "계획기", OK))
    if assembly_problem:
        items.append(Item("assembly", "조립 흐름", MISSING, assembly_problem, ""))
    return Report(tuple(items))


def _watcher(
    key: str, name: str, st: Mapping | None, fresh: bool, cam_ok: bool, settled: bool
) -> Item:
    """작업대 보기 · 손 감지 항목. st: 그 부품의 status() (없으면 부품 없음)."""
    if st is None:
        return Item(key, name, MISSING, "부품 없이 켜짐 (로봇 명령은 보류)", "")
    if not cam_ok:
        return Item(key, name, MISSING, "정면 카메라가 없어서 못 봄", "")
    if not st.get("on"):
        return Item(key, name, MISSING, str(st.get("reason") or "꺼져 있음"), "")
    if fresh:
        return Item(key, name, OK)
    if settled:
        why = f"켠 뒤 {SETTLE_S:.0f}초가 지나도 결과가 없음"
        reason = st.get("reason")
        return Item(key, name, MISSING, f"{why} ({reason})" if reason else why, "")
    return Item(key, name, WAIT, "보는 중")
