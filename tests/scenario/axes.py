"""Skill 수준 전수 탐색 — 조합 축과 이어 붙인 동작 (작업 1.4, 계획 2-2 절).

동작 이음(chain)마다 팔 · 수납칸 · 조각 · 방향 조합을 돌리고, 지킬 조건(I1~I3 · I5) 위반과
Skill 실패를 모은다. 사건은 한 번에 하나만 넣는다 (조합이 너무 커지지 않게).

이음 (시작 → 동작들 → 끝 검사):
- give:  대기 → 집어 들기 → 손 위 건네기 → 대기 자세로          (끝: I1 대기)
- slot:  대기 → 집어 들기 → 전달 칸 놓기 → 접힌 자세로          (끝: I1 접힘)
- fold:  접힘 → 대기 자세로 → 집어 들기 → 손 위 건네기 → 접힌 자세로 (끝: I1 접힘)
- stop:  대기 → 집어 들기 중 k 번째 걸음에서 정지 → 풀기 → 대기 자리로 → 대기 자세로
         (끝: I1 대기, I5)
- voice: 대기 → 말로 시킨 건네기 (집어서 전달 칸에 놓고 대기 자세에서 쉼) → 접힌 자세로
         (끝: I1 대기 · I1 접힘. 12/09 오후 현상이 난 길 — 80ad184 로 고침)
- again: 대기 → 집어 들기 → 손 위 건네기 → (같은 자리 · 방향의 같은 조각) 다시 집어 들기
         (끝: P1 — 출발 자세가 달라도 잡는 관절이 같아야 한다. 12/04 실물: 앞 동작 때문에 손목이
         180° 뒤집힌 해를 골라 조각을 넓게 잡음, failure-types.md T10)
- back:  대기 → 집어 들기 → 집은 자리에 되돌리기 (place_back, F4) → 되돌린 조각 다시 집어 들기
         → 손 위 건네기 → 대기 자세로 (끝: I1 대기, P1 — 되돌린 뒤 다시 잡는 관절도 같아야 한다.
         place_back 이 앞 동작이 되는 길)
"""

from __future__ import annotations

import itertools
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field

from app.core.layout import load_soma_slots
from app.skills import band_handover as bh
from tests.scenario import invariants as inv
from tests.scenario import rig as rg

PIECES = ("soma_v", "soma_l", "soma_t", "soma_z", "soma_p", "soma_a", "soma_b")
YAWS = (0.0, 45.0, 90.0, 135.0)
CHAINS = ("voice", "give", "slot", "fold", "stop", "again", "back")
STOP_AT = (1, 3, 5)  # stop 이음: 집어 들기의 몇 번째 걸음 뒤에 정지하나
GRASP_TOL_DEG = 10.0  # P1: 같은 조각 · 방향을 잡는 관절이 이만큼 넘게 다르면 찾은 것


def same_grasp(arm: str, q1, q2, tol: float = GRASP_TOL_DEG) -> list[inv.Violation]:
    """P1: 두 번 잡은 관절(held.q_grasp)이 같은가. 다르면 관절마다 한 줄."""
    out = []
    for i, (a, b) in enumerate(zip(q1, q2, strict=False)):
        if abs(float(a) - float(b)) > tol:
            name = inv.JOINT_NAMES[i]
            out.append(
                inv.Violation(
                    "P1",
                    f"{arm}: 다시 잡을 때 {name} {float(a):.0f} → {float(b):.0f} "
                    "(앞 동작에 따라 다름)",
                    f"P1:{arm}:{name}",
                )
            )
    return out


@dataclass(frozen=True)
class Case:
    chain: str
    arm: str
    slot: str
    piece: str
    yaw: float
    stop_at: int | None = None

    def label(self) -> str:
        k = f" 정지@{self.stop_at}" if self.stop_at is not None else ""
        return f"{self.chain} {self.arm} {self.slot} {self.piece} {self.yaw:g}°{k}"


@dataclass
class Outcome:
    case: Case
    violations: list[inv.Violation] = field(default_factory=list)
    failures: list[tuple[str, str, str]] = field(default_factory=list)  # (동작, 코드, 이유)
    error: str = ""  # 탐색 장치 자체의 예외 (Skill 이 던진 예외 포함)
    seconds: float = 0.0


def cases(
    chains: Iterable[str] = CHAINS,
    pieces: Iterable[str] = PIECES,
    yaws: Iterable[float] = YAWS,
    arms: Iterable[str] = rg.ARMS,
) -> Iterator[Case]:
    _storage, arm_of, _cfg = load_soma_slots()
    pieces, yaws, arms = tuple(pieces), tuple(yaws), tuple(arms)
    for chain in chains:
        for arm in arms:
            slots = sorted(s for s, a in arm_of.items() if a == arm)
            for slot, piece, yaw in itertools.product(slots, pieces, yaws):
                if chain == "stop":
                    for k in STOP_AT:
                        yield Case(chain, arm, slot, piece, yaw, k)
                else:
                    yield Case(chain, arm, slot, piece, yaw)


def _why(r) -> str:
    obs = r.observations or {}
    why = obs.get("reason") or obs.get("run_message") or obs.get("error") or obs.get("reasons")
    if isinstance(why, list | tuple):
        why = "; ".join(map(str, why[:2]))
    if not why and obs.get("stage"):
        why = f"(이유 없음, 단계 {obs['stage']})"
    return str(why or "")[:120]


def run(case: Case) -> Outcome:
    out = Outcome(case)
    t0 = time.perf_counter()
    r = rg.Rig()
    a = case.arm
    hand = _hand_xy(a)
    piece = rg.storage_piece(case.slot, case.piece, case.yaw)

    def step(what: str, fn: Callable[[], object]) -> object | None:
        res = fn()
        if res.status != "SUCCESS":
            out.failures.append((what, str(res.failure_code), _why(res)))
            return None
        return res

    try:
        if case.chain == "fold":
            r.set_start(a, "fold")
            if step("대기 자세로", lambda: r.go_standby(a)) is None:
                return out
        else:
            r.set_start(a, "standby")
        if case.chain == "voice":
            if step("말로 건네기", lambda: r.give_to_slot(piece, [a])) is not None:
                out.violations += r.check_rest(a, "standby")
                if step("접힌 자세로", lambda: r.go_fold(a)) is not None:
                    out.violations += r.check_rest(a, "fold")
            return out
        sk = r.handover()
        if case.chain == "stop":
            arm = r.arms[a]
            arm.stop_after = arm.sent_ok + case.stop_at
            res = r.pick_hold(a, piece, sk)
            if not arm.stops:  # 집어 들기가 k 걸음보다 짧았다 — 정지 없이 끝남
                out.failures.append(("정지 안 걸림", str(res.status), _why(res)))
            r.clock.advance(1.0)
            r.arms[a].release_stop()
            held = (res.observations or {}).get("held")
            back = step("대기 자리로", lambda: sk.go_wait(a, held=held))
            # 대기 자세에 간 뒤에만 쉬는 자세를 본다 (못 갔으면 실패로만 남긴다 — 12/09 수정:
            # 못 간 팔의 손목을 대기 자세 위반으로 세던 탐색 장치 잘못)
            if back is not None and step("대기 자세로", lambda: r.go_standby(a)) is not None:
                out.violations += r.check_rest(a, "standby", empty=False)
            out.violations += inv.check_stops(r.log.moves, r.log.stops, r.log.releases)
        else:
            got = step("집어 들기", lambda: r.pick_hold(a, piece, sk))
            if got is None:
                return out
            held = got.observations.get("held")
            if case.chain in ("again", "back"):
                if case.chain == "back":
                    put = step("집은 자리에 되돌리기", lambda: sk.place_back(a, held, lambda: ""))
                else:
                    put = step("손 위 건네기", lambda: sk.hand_over(a, hand, lambda: ""))
                if put is None:
                    return out
                again = step("다시 집어 들기", lambda: r.pick_hold(a, piece, sk))
                if again is not None and held and again.observations.get("held"):
                    q1, q2 = held["q_grasp"], again.observations["held"]["q_grasp"]
                    out.violations += same_grasp(a, q1, q2)
                if case.chain == "back" and again is not None:
                    if step("손 위 건네기", lambda: sk.hand_over(a, hand, lambda: "")) is None:
                        return out
                    if step("대기 자세로", lambda: r.go_standby(a)) is not None:
                        out.violations += r.check_rest(a, "standby")
                return out
            if case.chain in ("give", "fold"):
                if step("손 위 건네기", lambda: sk.hand_over(a, hand, lambda: "")) is None:
                    return out
            else:
                slot = _handover_slot(a)
                if step("전달 칸 놓기", lambda: sk.place_held(a, slot, held, lambda: "")) is None:
                    return out
            if case.chain == "give":
                if step("대기 자세로", lambda: r.go_standby(a)) is not None:
                    out.violations += r.check_rest(a, "standby")
            else:
                if step("접힌 자세로", lambda: r.go_fold(a)) is not None:
                    out.violations += r.check_rest(a, "fold")
    except Exception as e:  # 탐색 장치 · Skill 의 예외도 찾은 것으로 남긴다
        out.error = f"{type(e).__name__}: {e}"[:200]
    finally:
        out.violations += r.check_basic()
        out.seconds = time.perf_counter() - t0
    return out


def _init_worker(paths: list[str]) -> None:
    import sys

    sys.path[:0] = [p for p in paths if p not in sys.path[: len(paths)]]


def run_all(
    cs: Iterable[Case], workers: int | None = None, paths: list[str] | None = None
) -> list[Outcome]:
    """조합들을 여러 프로세스로 나눠 돌린다 (IK 계산이 느려서). workers 1 이면 한 프로세스.

    paths: 자식 프로세스의 import 경로 맨 앞에 순서대로 넣을 폴더. 기본은 이 저장소.
    다른 버전의 app 을 돌릴 때(작업 1.5)는 [그 작업 폴더, 이 저장소].
    """
    import os
    from concurrent.futures import ProcessPoolExecutor
    from pathlib import Path

    cs = list(cs)
    n = workers or max(1, (os.cpu_count() or 2) - 2)
    if n <= 1:
        return [run(c) for c in cs]
    paths = paths or [str(Path(__file__).resolve().parents[2])]
    with ProcessPoolExecutor(n, initializer=_init_worker, initargs=(paths,)) as ex:
        return list(ex.map(run, cs, chunksize=4))


def _hand_xy(arm_id: str) -> tuple[float, float]:
    """그 팔 쪽 건넴 띠 위 손 (대기 자리 x, 띠 가운데 y)."""
    from app.core import hand_zone as hz

    s = bh.load_settings()
    y0, y1 = hz.load().band_y_mm
    return (float(s.wait_mm[arm_id][0]), (float(y0) + float(y1)) / 2.0)


def _handover_slot(arm_id: str) -> str:
    _storage, _arm_of, cfg = load_soma_slots()
    return next(str(h) for h, v in (cfg.get("handover") or {}).items() if v["arm"] == arm_id)


# ---------------------------------------------------------------- 보고서
def report(outcomes: list[Outcome], title: str = "Skill 수준 전수 탐색") -> str:
    """위반 · 실패 · 예외를 묶어 Markdown 보고서로."""
    n = len(outcomes)
    secs = sum(o.seconds for o in outcomes)
    by_key: dict[str, list[Outcome]] = {}
    first: dict[str, inv.Violation] = {}
    for o in outcomes:
        for v in o.violations:
            by_key.setdefault(v.key, []).append(o)
            first.setdefault(v.key, v)
    fails: dict[tuple[str, str, str], list[Outcome]] = {}
    for o in outcomes:
        for what, code, why in o.failures:
            fails.setdefault((what, code, _short(why)), []).append(o)
    errs: dict[str, list[Outcome]] = {}
    for o in outcomes:
        if o.error:
            errs.setdefault(_short(o.error), []).append(o)
    lines = [
        f"# {title}",
        "",
        f"- 조합 {n}개, 조합마다 걸린 시간의 합 {secs:.0f}초",
        f"- 지킬 조건 위반 묶음 {len(by_key)}개 · Skill 실패 묶음 {len(fails)}개 · "
        f"예외 묶음 {len(errs)}개",
        "",
        "## 지킬 조건 위반",
        "",
        "| 열쇠 | 조합 수 | 예 | 첫 조합 |",
        "|---|---|---|---|",
    ]
    for k, os_ in sorted(by_key.items(), key=lambda kv: -len(kv[1])):
        lines.append(f"| `{k}` | {len(os_)} | {first[k].what} | {os_[0].case.label()} |")
    lines += [
        "",
        "## Skill 실패 (동작 · 코드 · 이유)",
        "",
        "| 동작 | 코드 | 이유 | 조합 수 | 축 분포 | 첫 조합 |",
    ]
    lines.append("|---|---|---|---|---|---|")
    for (what, code, why), os_ in sorted(fails.items(), key=lambda kv: -len(kv[1])):
        lines.append(
            f"| {what} | {code} | {why} | {len(os_)} | {_spread(os_)} | {os_[0].case.label()} |"
        )
    lines += ["", "## 예외", "", "| 예외 | 조합 수 | 첫 조합 |", "|---|---|---|"]
    for e, os_ in sorted(errs.items(), key=lambda kv: -len(kv[1])):
        lines.append(f"| {e} | {len(os_)} | {os_[0].case.label()} |")
    return "\n".join(lines) + "\n"


def _short(text: str) -> str:
    """숫자를 지워 같은 원인을 한 묶음으로 (거리 · 각도 값만 다른 이유)."""
    import re

    return re.sub(r"-?\d+(\.\d+)?", "#", text)[:90].replace("|", "/")


def _spread(os_: list[Outcome]) -> str:
    """묶음 안 조합들이 어느 축에 몰렸나 (이음 · 팔 · 조각 · 방향)."""
    parts = []
    for name, get in (
        ("이음", lambda c: c.chain),
        ("팔", lambda c: c.arm[-1]),
        ("조각", lambda c: c.piece[-1]),
        ("방향", lambda c: f"{c.yaw:g}"),
    ):
        vals = sorted({str(get(o.case)) for o in os_})
        parts.append(f"{name} {','.join(vals)}")
    return " / ".join(parts)
