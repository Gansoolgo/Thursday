"""지킬 조건 I1~I8 검사 (작업 1.2, 계획 1-0 절).

탐색 장치(rig)가 남긴 기록을 받아 깨진 조건을 `Violation` 목록으로 돌려준다.
검사 함수는 계산만 한다 — 팔 · 카메라 · 두뇌를 부르지 않는다.

| ID | 조건 |
|---|---|
| I1 | 쉬는 자세(대기 · 접힘 · 건넨 뒤)에서 손끝만이 아니라 관절 5개와 집게가 정한 값 ± 허용값 안 |
| I2 | 바닥 · 상자 · 고정 장애물(카메라 거치대)과 떨어져 지난다 |
| I3 | 관절 명령이 관절 범위 안 (밖이면 서보가 조용히 잘라 다른 길로 간다) |
| I4 | 기억한 상태(쥔 조각 · 쓴 조각 · 칸)가 실제(mock) 상태와 같다 |
| I5 | 정지 · 손 정지 뒤에는 풀릴 때까지 그 팔에 명령이 없고, 이어 갈 때는 같은 조각 · 같은 길 |
| I6 | 일이 시작되지 않으면 이유를 한 번은 말한다 (조용히 멈추지 않는다) |
| I7 | 같은 말을 짧은 시간 안에 되풀이하지 않는다 |
| I8 | 준비 상태에서 시킨 일을 준비 때문에 거절하지 않는다 (안전 거절은 된다) |
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

JOINT_NAMES = ("받침", "어깨", "팔꿈치", "손목 굽힘", "손목 돌림", "집게")
GRIPPER = 5


@dataclass(frozen=True)
class Violation:
    """깨진 조건 하나. key 는 같은 원인을 묶는 데 쓴다 (보고서에서 한 줄)."""

    rule: str  # "I1" ~ "I8"
    what: str  # 사람이 읽는 한 줄
    key: str = ""  # 묶음 열쇠 (예: "I1:fold:follower_1:손목 돌림")
    detail: Mapping = field(default_factory=dict)


# ---------------------------------------------------------------- 기록 모양
@dataclass(frozen=True)
class Move:
    """팔에 보낸 관절 명령 하나 (6개: 관절 5개 + 집게, 도 · %)."""

    arm: str
    q: tuple[float, ...]
    t: float = 0.0
    step: str = ""  # 걸음 이름 (예: "shut", "대기 자세로")


@dataclass(frozen=True)
class RestSpec:
    """쉬는 자세의 정한 값. None 인 관절은 보지 않는다.

    joints: 관절 6개 자리마다 정한 값 또는 None
        (접힌 자세 = 관절 5개 모두, 대기 자세 = 손목 돌림만 등).
    tol_deg: 관절 허용값 (도). grip_tol: 집게 허용값 (%).
    """

    name: str  # "fold" · "standby" · "park"
    joints: tuple[float | None, ...]
    tol_deg: float = 8.0
    grip_tol: float = 5.0


@dataclass(frozen=True)
class Box:
    """피해야 할 상자 (table 좌표 mm, 축에 나란한 상자)."""

    name: str
    lo: tuple[float, float, float]
    hi: tuple[float, float, float]

    def inside(self, p: Sequence[float], margin: float = 0.0) -> bool:
        return all(
            lo - margin <= v <= hi + margin for v, lo, hi in zip(p, self.lo, self.hi, strict=True)
        )


@dataclass(frozen=True)
class Say:
    """로봇이 한 말."""

    text: str
    t: float


@dataclass(frozen=True)
class Command:
    """사람이 시킨 일 하나와 그 결과.

    outcome: "started" (팔 일을 시작함) · "asked" (확인을 물음) ·
        "waiting" (기다리는 중이라고 알림) · "refused" (거절하고 끝남).
    ready: 그때 준비 상태였는가 (팔 연결 · 접힌 또는 대기 자세 · 카메라 · 손 감지가 도는 중).
    safety: 거절 이유가 안전 때문인가 (정지 · 위험한 손 · Gate). True 면 I8 이 보지 않는다.
    """

    text: str
    t: float
    outcome: str
    ready: bool = True
    reason: str = ""
    safety: bool = False


@dataclass(frozen=True)
class Stop:
    """정지 (■ · 손 · 팔 하나). arm None = 모든 팔."""

    t: float
    arm: str | None = None
    why: str = ""


@dataclass(frozen=True)
class Release:
    """정지 풀림. arm None = 모든 팔."""

    t: float
    arm: str | None = None


@dataclass(frozen=True)
class Resume:
    """멈춘 일을 이어 감: 멈추기 전과 뒤의 조각 · 길 (길 = 남은 걸음 이름들)."""

    t: float
    arm: str
    piece_before: str | None
    piece_after: str | None
    path_before: tuple[str, ...] = ()
    path_after: tuple[str, ...] = ()


# ---------------------------------------------------------------- I1
def check_rest(arm: str, q: Sequence[float] | None, spec: RestSpec) -> list[Violation]:
    """I1: 쉬는 자세에 도착한 뒤 다시 읽은 관절 q 가 정한 값 안인가.

    q 가 None (못 읽음) 이면 위반으로 본다 — 도착을 확인하지 못한 채 쉬는 것도 막으려는 것.
    """
    if q is None:
        return [
            Violation("I1", f"{arm} {spec.name}: 관절을 읽지 못함", f"I1:{spec.name}:{arm}:읽기")
        ]
    out = []
    for i, want in enumerate(spec.joints):
        if want is None or i >= len(q):
            continue
        tol = spec.grip_tol if i == GRIPPER else spec.tol_deg
        got = float(q[i])
        if abs(got - float(want)) > tol:
            name = JOINT_NAMES[i] if i < len(JOINT_NAMES) else f"관절 {i + 1}"
            out.append(
                Violation(
                    "I1",
                    f"{arm} {spec.name}: {name} {got:.1f} (정한 값 {want:.1f} ± {tol:g})",
                    f"I1:{spec.name}:{arm}:{name}",
                    {"joint": i, "got": got, "want": float(want), "tol": tol},
                )
            )
    return out


# ---------------------------------------------------------------- I2
def check_clearance(
    arm: str,
    points: Iterable[Sequence[float]],
    floor_mm: float,
    boxes: Sequence[Box] = (),
    margin_mm: float = 0.0,
) -> list[Violation]:
    """I2: 지나는 점(손끝 등, mm)이 바닥보다 높고 상자 밖인가. 같은 원인은 한 번만 적는다."""
    out: dict[str, Violation] = {}
    for p in points:
        x, y, z = (float(v) for v in p[:3])
        if z < floor_mm and "floor" not in out:
            out["floor"] = Violation(
                "I2",
                f"{arm}: 바닥 높이 {floor_mm:g}mm 아래로 지남 ({x:.0f}, {y:.0f}, {z:.0f})",
                f"I2:{arm}:floor",
                {"point": (x, y, z)},
            )
        for b in boxes:
            if b.name not in out and b.inside((x, y, z), margin_mm):
                out[b.name] = Violation(
                    "I2",
                    f"{arm}: {b.name} 안을 지남 ({x:.0f}, {y:.0f}, {z:.0f})",
                    f"I2:{arm}:{b.name}",
                    {"point": (x, y, z)},
                )
    return list(out.values())


# ---------------------------------------------------------------- I3
def check_limits(
    moves: Iterable[Move],
    limits: Mapping[str, tuple[Sequence[float], Sequence[float]]],
    grip_range: tuple[float, float] = (0.0, 100.0),
) -> list[Violation]:
    """I3: 보낸 관절 명령이 그 팔의 관절 범위 안인가. 팔 · 관절마다 한 번만 적는다."""
    out: dict[str, Violation] = {}
    for m in moves:
        lim = limits.get(m.arm)
        if lim is None:
            continue
        lo, hi = lim
        for i, v in enumerate(m.q):
            if i == GRIPPER:
                a, b = grip_range
            elif i < len(lo):
                a, b = float(lo[i]), float(hi[i])
            else:
                continue
            if not a <= float(v) <= b:
                name = JOINT_NAMES[i] if i < len(JOINT_NAMES) else f"관절 {i + 1}"
                key = f"I3:{m.arm}:{name}"
                if key not in out:
                    out[key] = Violation(
                        "I3",
                        f"{m.arm}: {name} 명령 {float(v):.1f} 이 범위 {a:g}~{b:g} 밖 ({m.step})",
                        key,
                        {"joint": i, "value": float(v), "step": m.step},
                    )
    return list(out.values())


# ---------------------------------------------------------------- I4
def check_state(remembered: Mapping, actual: Mapping) -> list[Violation]:
    """I4: 기억한 상태와 실제 상태가 같은가. 두 쪽에 있는 열쇠만 비교한다.

    값이 set · list · tuple 이면 순서 없이 비교한다 (쓴 조각 목록 등). 순서가 중요한 값은
    부르는 쪽이 tuple 을 문자열 등으로 바꿔 넘긴다.
    """
    out = []
    for k in remembered.keys() & actual.keys():
        a, b = remembered[k], actual[k]
        if isinstance(a, set | list | tuple) and isinstance(b, set | list | tuple):
            same = sorted(map(str, a)) == sorted(map(str, b))
        else:
            same = a == b
        if not same:
            out.append(
                Violation(
                    "I4", f"{k}: 기억 {a!r} · 실제 {b!r}", f"I4:{k}", {"remembered": a, "actual": b}
                )
            )
    return out


# ---------------------------------------------------------------- I5
def check_stops(
    moves: Iterable[Move],
    stops: Iterable[Stop],
    releases: Iterable[Release],
    resumes: Iterable[Resume] = (),
) -> list[Violation]:
    """I5: 정지 뒤 풀리기 전까지 그 팔에 명령이 없고, 이어 갈 때 같은 조각 · 같은 길인가."""
    stops, releases = sorted(stops, key=lambda s: s.t), sorted(releases, key=lambda r: r.t)
    out: dict[str, Violation] = {}

    def held(arm: str, t: float) -> Stop | None:
        """t 에 arm 이 정지 중이면 그 정지."""
        cur = None
        for s in stops:
            if s.t > t:
                break
            if s.arm is not None and s.arm != arm:
                continue
            freed = any(s.t <= r.t <= t and (r.arm is None or r.arm == arm) for r in releases)
            if not freed:
                cur = s
        return cur

    for m in moves:
        s = held(m.arm, m.t)
        if s is not None:
            key = f"I5:{m.arm}:moved"
            out.setdefault(
                key,
                Violation(
                    "I5",
                    f"{m.arm}: 정지 뒤 풀리기 전에 명령 ({m.step or 'move'}, 정지 이유 {s.why})",
                    key,
                    {"t": m.t, "stop_t": s.t},
                ),
            )
    for r in resumes:
        if r.piece_before != r.piece_after:
            key = f"I5:{r.arm}:piece"
            out.setdefault(
                key,
                Violation(
                    "I5",
                    f"{r.arm}: 이어 가며 조각이 바뀜 ({r.piece_before} → {r.piece_after})",
                    key,
                ),
            )
        if r.path_before and r.path_after and tuple(r.path_after) != tuple(r.path_before):
            key = f"I5:{r.arm}:path"
            out.setdefault(
                key,
                Violation(
                    "I5",
                    f"{r.arm}: 이어 가며 길이 바뀜 ({' → '.join(r.path_before)} / "
                    f"{' → '.join(r.path_after)})",
                    key,
                ),
            )
    return list(out.values())


# ---------------------------------------------------------------- I6 · I7
def check_silent(
    commands: Iterable[Command], says: Sequence[Say], window_s: float = 5.0
) -> list[Violation]:
    """I6: 시작하지 않은 일(asked · started 가 아닌 것)마다 window_s 안에 한 말이 있는가."""
    out = []
    for c in commands:
        if c.outcome in ("started", "asked"):
            continue
        if not any(c.t <= s.t <= c.t + window_s for s in says):
            out.append(
                Violation(
                    "I6",
                    f'"{c.text}": {c.outcome} 인데 {window_s:g}초 안에 아무 말도 없음',
                    f"I6:{c.outcome}",
                    {"t": c.t},
                )
            )
    return out


def _norm(text: str) -> str:
    """숫자 · 공백 · 문장 부호를 지운 말 — 거리 숫자만 다른 같은 말도 같다고 본다."""
    return re.sub(r"[\d\s.,!?()·\-]+", "", text)


def check_repeats(
    says: Sequence[Say], window_s: float = 20.0, allow: Iterable[str] = ()
) -> list[Violation]:
    """I7: 같은 말(_norm 기준)을 window_s 안에 다시 했는가. allow 는 되풀이해도 되는 말 조각."""
    allow = tuple(allow)
    last: dict[str, float] = {}
    out: dict[str, Violation] = {}
    for s in sorted(says, key=lambda s: s.t):
        n = _norm(s.text)
        if not n or any(a in s.text for a in allow):
            continue
        prev = last.get(n)
        if prev is not None and s.t - prev <= window_s:
            key = f"I7:{n[:30]}"
            out.setdefault(
                key,
                Violation(
                    "I7", f'"{s.text}" 를 {s.t - prev:.1f}초 만에 다시 말함', key, {"t": s.t}
                ),
            )
        last[n] = s.t
    return list(out.values())


# ---------------------------------------------------------------- I8
# 준비 때문인 거절 문구 (docs/records/variables/refusals.md 의 "준비" · "준비 자세" 분류).
# 이 말이 준비 상태에서 나오면 I8 위반이다.
READINESS_PATTERNS = (
    r"작업대 칸 상태를 (아직 )?몰라",
    r"아직 조각을 못 봤",  # 위와 같은 까닭의 짧은 말 (#249)
    r"작업대를 다시 확인하지 못해",
    r"손 감지가 안 돌아",
    r"매트 확인 범위 밖에 있어요",
    r"확인 범위 밖",
    r"준비 자세로 .*옮길까요",
    r"카메라나 로봇 보정 상태를 믿을 수 없어서",
    r"기다리는 자리 쪽 길 밖",
)
_READINESS = re.compile("|".join(READINESS_PATTERNS))


def readiness_refusal(text: str) -> bool:
    """준비 때문인 거절 문구인가."""
    return bool(_READINESS.search(text))


def check_ready(commands: Iterable[Command], says: Sequence[Say] = ()) -> list[Violation]:
    """I8: 준비 상태에서 시킨 일이 준비 때문에 거절되지 않았나.

    - 결과가 "refused" 이고 안전 거절이 아니면 위반.
    - 결과와 상관없이, 시킨 뒤 다음 명령 전까지 한 말에 준비 거절 문구가 있으면 위반.
    """
    cmds = sorted(commands, key=lambda c: c.t)
    out = []
    for i, c in enumerate(cmds):
        if not c.ready:
            continue
        if c.outcome == "refused" and not c.safety:
            out.append(
                Violation(
                    "I8",
                    f'준비 상태에서 "{c.text}" 를 거절함 ({c.reason or "이유 없음"})',
                    f"I8:refused:{c.reason[:30]}",
                    {"t": c.t},
                )
            )
            continue
        end = cmds[i + 1].t if i + 1 < len(cmds) else float("inf")
        for s in says:
            if c.t <= s.t < end and readiness_refusal(s.text):
                out.append(
                    Violation(
                        "I8",
                        f'준비 상태에서 "{c.text}" 뒤 준비 거절 말: "{s.text}"',
                        f"I8:say:{_norm(s.text)[:30]}",
                        {"t": s.t},
                    )
                )
                break
    return out
