"""시나리오 시험(작업 2.2)이 같이 쓰는 도움 함수 — flow.FlowRig 위에 장면 하나를 꾸민다.

만든 FlowRig 를 장면에 맞게 조금 바꾼다: 작업대 조각 줄이기 · 띠 손 빼기 · 집게 놓치기 · 느린 팔.
(2.2 에서 찾은 장치 잘못 3개는 12/10 flow.FlowRig 에 바로잡아 넣었다.)
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable, Iterator

from app.core import brain as br
from app.core import hand_zone as hz
from tests.scenario import flow


@contextlib.contextmanager
def rig(case: flow.Case, keep: tuple[str, ...] | None = None, camera: bool = True
        ) -> Iterator[flow.FlowRig]:  # fmt: skip
    """장면 하나. keep: 수납칸에 남길 조각 (None = 7개 모두). camera: flow.FlowRig 와 같음."""
    with flow.memo_ik():
        fr = flow.FlowRig(case, camera=camera)
        try:
            if keep is not None:
                for p in list(fr.table.where):
                    if p not in keep:
                        del fr.table.where[p]
            yield fr
        finally:
            fr.close()


def says(fr: flow.FlowRig) -> list[str]:
    return [s.text for s in fr.log.says]


def text(fr: flow.FlowRig, words: str) -> None:
    """설정 탭 글자 칸으로 말한다 (A1 · C4)."""
    now = fr.clock()
    fr.cmd_log.append({"text": words, "t": now, "ready": fr.ready()})
    fr.brain.hear(br.Utterance(words, "text", started_at=now))


def answer_yes(fr: flow.FlowRig, max_s: float = 3.0) -> None:
    """두뇌가 묻는 계획 질문이 나올 때까지 돌리고 "응"."""
    fr.run_for(max_s, until=lambda: fr.brain.question is not None)
    assert fr.brain.question is not None, says(fr)
    fr.run_for(flow.YES_AFTER_S)
    fr.say("응")


def given(fr: flow.FlowRig, piece: str) -> bool:
    """그 조각이 수납칸을 떠나 전달 칸 · 사람에게 갔나."""
    kind, loc = fr.table.where.get(piece, ("", ""))
    return kind == "person" or (kind == "slot" and loc.startswith("H"))


def no_band_hand(fr: flow.FlowRig) -> None:
    """사람이 건넴 띠에 손을 내밀지 않는다 (자리를 비움 · 손이 안 옴, B8 · B16)."""
    person = fr._person

    def without_band() -> None:
        person()
        fr.hands = [h for h in fr.hands if h["zone"] != hz.BAND]

    fr._person = without_band


def miss_grips(fr: flow.FlowRig, n: int) -> None:
    """처음 집는 조각을 n 번 놓친다 — 집게가 빈 채 닫힌다 (A8 · B10).

    두 팔이 함께 집어도 놓침이 두 조각에 나뉘지 않게 처음 놓친 조각만 센다.
    """
    near, left, which = fr.table_piece_near, [n], [None]

    def missing(arm_id, q):  # 닫을 때만 부른다 (FlowArm.move_joints)
        p = near(arm_id, q)
        if p is not None and left[0] > 0 and which[0] in (None, p):
            which[0] = p
            left[0] -= 1
            return None
        return p

    fr.table_piece_near = missing


def slow_arms(fr: flow.FlowRig, s: float) -> None:
    """팔 명령 하나가 실제 시간 s 초 걸린다 — 작업 도중에 두뇌 tick · 감시가 돌게."""
    for arm in fr.hub.arms.values():
        move = arm.move_joints

        def slowed(target, speed_pct=20, should_stop=None, _move=move):
            end = time.monotonic() + s
            while time.monotonic() < end:
                if should_stop is not None and should_stop():
                    break
                time.sleep(0.01)
            return _move(target, speed_pct, should_stop)

        arm.move_joints = slowed


def hand_at(fr: flow.FlowRig, hand: dict | None) -> Callable[[], None]:
    """사람 손 하나를 계속 보이게 한다 (None 이면 없앰). 돌려준 함수로 되돌린다."""
    person = fr._person

    def with_hand() -> None:
        person()
        if hand is not None:
            fr.hands = [*fr.hands, dict(hand)]

    fr._person = with_hand

    def undo() -> None:
        fr._person = person

    return undo


def slot_center(slot: str) -> tuple[float, float]:
    c = flow._slots()[slot]["center_mm"]
    return float(c[0]), float(c[1])
