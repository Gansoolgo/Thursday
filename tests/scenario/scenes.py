"""시나리오 시험(작업 2.2)이 같이 쓰는 도움 함수 — flow.FlowRig 위에 장면 하나를 꾸민다.

flow.py 는 고치지 않는다 (전수 탐색 기준선과 같게 두려고). 여기서는 만든 FlowRig 를 장면에 맞게
조금 바꾼다: 작업대 조각 줄이기 · 위 카메라 붙이기 · 띠 손 빼기 · 집게 놓치기 · 느린 팔.
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable, Iterator

from app.core import brain as br
from app.core import hand_zone as hz
from tests.scenario import flow


class Loop:
    """보기 부품(손 감지 · 작업대 보기)이 돈다 — 두뇌가 '잠깐 모름'으로 보고 기다리게 (R4)."""

    def status(self) -> dict:
        return {"on": True, "reason": None}


@contextlib.contextmanager
def rig(case: flow.Case, keep: tuple[str, ...] | None = None, camera: bool = True
        ) -> Iterator[flow.FlowRig]:  # fmt: skip
    """장면 하나. keep: 수납칸에 남길 조각 (None = 7개 모두). camera: 위 카메라 · 보기 부품을
    붙인다 (runtime 과 같음 — 없으면 켠 직후 작업대를 몰라도 기다리지 않고 바로 거절한다)."""
    with flow.memo_ik():
        fr = flow.FlowRig(case)
        try:
            if keep is not None:
                for p in list(fr.table.where):
                    if p not in keep:
                        del fr.table.where[p]
            if camera:
                assert fr.hub.connect_cam("top", "usb:0").ok
                fr.brain.eyes_loop, fr.brain.world_loop = Loop(), Loop()
            _see_event_hand(fr)
            _unfold_on_fake_clock(fr)
            _let_waiters_see(fr)
            yield fr
        finally:
            fr.close()


def _see_event_hand(fr: flow.FlowRig) -> None:
    """장치 바로잡기: FlowRig._fire 는 사건 손을 만든 뒤 손 목록(fr.hands)을 다시 만들기 전에
    손 감지를 부른다 — 그 작업 안에서는 손이 안 보이고 다음 바퀴에야 보인다. 작업이 한 바퀴 안에
    끝나면(조립 흐름) 손 정지를 시험하지 못한다. 만든 손을 바로 보이게 한다."""
    fire = fr._fire

    def fire_seen(arm, q) -> None:
        fire(arm, q)
        if fr.event_hand is not None:
            fr.hands = [*fr.hands, dict(fr.event_hand)]
            fr._eyes()

    fr._fire = fire_seen


def _unfold_on_fake_clock(fr: flow.FlowRig) -> None:
    """장치 바로잡기: 조립 흐름은 팔을 편 Skill 결과의 끝난 시각(실제 시계 time.time) 뒤에 찍힌
    작업대만 쓴다 (assembly 846). 이 장치의 작업대 시각은 가짜 시계라 영영 기다린다. 실제 앱은
    둘 다 time.time 이다 — 편 시각을 가짜 시계로 바꿔 적는다."""
    a = fr.brain.assembly
    if a is None:
        return
    finished = a._finished

    def finished_fake(arm, j):
        out = finished(arm, j)
        for k, v in list(a.unfolded_at.items()):
            if v > fr.clock.t + 1e6:  # 실제 시계 값 (가짜 시계는 1000 근처에서 시작)
                a.unfolded_at[k] = fr.clock()
        return out

    a._finished = finished_fake


def _let_waiters_see(fr: flow.FlowRig) -> None:
    """장치 바로잡기: 잠깐 모를 때 두뇌는 기다리는 스레드가 실제 시간으로 WAIT_POLL_S(0.2초)마다
    다시 본다 (brain._wait_then). 가짜 시계는 바퀴마다 바로 가서, 기다리는 스레드가 한 번
    보기도 전에 시험이 끝난다. 기다리는 동안은 바퀴마다 실제 시간을 조금 주고 자주 보게 한다
    (가짜 시계 0.25초 = 실제 0.02초 — 실제 시간으로 세는 WAIT_S 15초는 가짜 시계로 약 3분)."""
    b = fr.brain
    b.WAIT_POLL_S = 0.004
    step = fr.step

    def step_and_wait() -> None:
        step()
        end = time.monotonic() + 0.02
        while b.waiting is not None and time.monotonic() < end:
            time.sleep(0.002)

    fr.step = step_and_wait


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
    """처음 n 번은 집게가 빈 채 닫힌다 (조각을 놓침, A8 · B10)."""
    near, left = fr.table_piece_near, [n]

    def missing(arm_id, q):  # 닫을 때만 부른다 (FlowArm.move_joints)
        if left[0] > 0:
            left[0] -= 1
            return None
        return near(arm_id, q)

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
