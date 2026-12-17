"""시나리오 F7 — 계획 1-1 표에서 `확인 필요` 로 남은 장면 (작업 2.7).

실제 두뇌 · Gate · Skill 을 가짜 장비 · 가짜 시계로 돌린다 (tests/scenario/flow.py). 실제 로봇은
움직이지 않는다. 시험 이름의 A3 · A6 · A8 은 계획 표 번호다.
"""

import pytest

from tests.scenario import flow

pytestmark = pytest.mark.slow  # 실제 IK 를 푼다


def _rig(case: flow.Case) -> flow.FlowRig:
    return flow.FlowRig(case)


def _says(fr: flow.FlowRig) -> list[str]:
    return [s.text for s in fr.log.says]


def test_a6_both_handover_slots_full_asks_to_take_the_pieces():
    """전달 칸이 둘 다 차 있으면 팔을 움직이지 않고, 전달 칸 조각을 가져가 달라고 한다.

    고치기 전: "전달 칸이 없거나 이미 차 있어요. 다른 칸을 말씀해 주세요" — 건네기는 사람이 칸을
    고르지 않으므로 할 일과 맞지 않았다.
    """
    with flow.memo_ik():
        fr = _rig(flow.Case("standby", "give", "soma_t"))
        try:
            fr.table.where["soma_v"] = ("slot", "H1")
            fr.table.where["soma_l"] = ("slot", "H2")
            fr.run_for(flow.CMD_AT_S)
            fr.say("T 조각 줘")
            fr.run_for(3.0)
            says = _says(fr)
        finally:
            fr.close()
    assert fr.log.moves == [], says
    assert any("전달 칸이 차 있어요" in s and "가져가" in s for s in says), says
    assert not any("다른 칸을 말씀해" in s for s in says), says


def _a3_says(confirm: bool = False) -> tuple[list[str], list]:
    """조립 흐름이 팔 1 로 T 를 쥐고 기다리는 중에 "T 조각 줘"."""
    with flow.memo_ik():
        fr = _rig(flow.Case("standby", "give", "soma_t", confirm=confirm))
        try:
            fr.table.where["soma_t"] = ("arm", "follower_1")
            fr.brain.assembly.holding["follower_1"] = ("soma_t", "soma_t_0")
            fr.run_for(flow.CMD_AT_S)
            fr.say("T 조각 줘")
            fr.run_for(3.0)
            return _says(fr), list(fr.log.moves)
        finally:
            fr.close()


def test_a3_piece_held_by_assembly_is_given_by_voice():
    """조립이 쥐고 기다리는 조각을 말로 달라고 하면 그 팔이 순서와 상관없이 건넨다 (12/17 사용자).
    다른 팔로 새 동작을 세우지 않고, 손이 건넴 띠에 오기 전에는 움직이지 않는다."""
    says, moves = _a3_says()
    assert moves == [], says
    assert any("T 조각을 드릴게요" in s and "건넴 띠" in s for s in says), says
    assert not any("동작을 할게요" in s for s in says), says


def test_a3_assembly_grabs_the_piece_while_asking():
    """확인을 묻는 사이 조립 흐름이 그 조각을 집어 들면 "응" 해도 시작하지 않는다."""
    with flow.memo_ik():
        fr = _rig(flow.Case("standby", "give", "soma_t", confirm=True))
        try:
            fr.run_for(flow.CMD_AT_S)
            fr.say("T 조각 줘")
            fr.run_for(flow.YES_AFTER_S)
            assert fr.brain.question is not None, _says(fr)
            fr.table.where["soma_t"] = ("arm", "follower_1")
            fr.brain.assembly.holding["follower_1"] = ("soma_t", "soma_t_0")
            fr.say("응")
            fr.run_for(3.0)
            says, moves = _says(fr), list(fr.log.moves)
        finally:
            fr.close()
    assert moves == [], says
    assert any("조립" in s and "쥐고" in s for s in says), says


def _a8_run(misses: int) -> tuple[list[str], flow.FlowRig]:
    """조각이 T 하나뿐인 작업대에서 "T 조각 줘", 처음 misses 번은 집게가 빈 채 닫힌다."""
    with flow.memo_ik():
        fr = _rig(flow.Case("standby", "give", "soma_t"))
        try:
            for p in list(fr.table.where):
                if p != "soma_t":
                    del fr.table.where[p]
            near = fr.table_piece_near
            left = [misses]

            def missing(arm_id, q):  # 닫을 때만 부른다 (FlowArm.move_joints)
                if left[0] > 0:
                    left[0] -= 1
                    return None
                return near(arm_id, q)

            fr.table_piece_near = missing
            fr.run_for(flow.CMD_AT_S)
            fr.say("T 조각 줘")
            fr.run_for(30.0, until=lambda: not fr.busy() and fr.brain.regrasp is None)
            fr.run_for(1.0)
            return _says(fr), fr
        finally:
            fr.close()


def test_a8_missed_voice_grasp_tries_once_more():
    """집게가 빈 채 닫히면 새 작업대 화면으로 한 번 더 집어 전달 칸에 놓는다."""
    says, fr = _a8_run(misses=1)
    assert any("다시 집을게요" in s for s in says), says
    # 전달 칸에 놓였다 (가짜 사람이 바로 가져가면 person)
    assert "soma_t" in fr.table.landed or fr.table.where["soma_t"][0] == "person", fr.table.where
    assert any("다 했어요" in s for s in says), says


def test_a8_missed_twice_stops_and_tells():
    """두 번째도 놓치면 더 하지 않고 사람이 볼 것을 말한다 (코드 대신 말로)."""
    says, fr = _a8_run(misses=2)
    assert sum("다시 집을게요" in s for s in says) == 1, says
    assert any("두 번 놓쳤어요" in s for s in says), says
    assert not any("GRASP_FAILED" in s for s in says), says
