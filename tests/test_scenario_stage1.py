"""시나리오 1단계 — 말로 건네기 (작업 2.2 · F5, 계획 1-1 표 A0~A10 · 공통 C1~C4).

실제 두뇌 · Gate · Skill(실제 IK)을 가짜 장비 · 가짜 시계로 돌린다 (tests/scenario/flow.py,
장면 꾸미기는 tests/scenario/scenes.py). 실제 로봇은 움직이지 않는다. 팔은 준비 상태(접힌 자세 ·
빈손 · 정지 없음)에서 시작한다. 시험 이름의 A0 · C1 등은 계획 표 번호다.

다른 파일에 있는 장면: A3 · A6 · A8 `tests/test_scenario_f7.py`, A11~A18 (맡긴 정리)
`tests/test_errand_brain.py` — 맡긴 정리는 매트 위 조각이 있어야 하는데 이 장치의 작업대는 칸 안
조각만 둔다. 반응을 아직 정하지 않은 장면: A7 (손 위 건네기).

가짜 시계로 기다리는 시간(run_for 60초)은 넉넉히 둔다: 팔 작업은 실제 시간으로 돌고 바퀴마다
실제 2초까지만 기다려서, 처음 푸는 IK(접힌 자세에서 펴기)가 느리면 가짜 시계가 먼저 간다.

말로 건네기 장면은 작업대에 그 조각만 둔다: 7칸이 다 차면 mock 에서 옆 조각을 피하느라 못 집는다
(`tests/test_scenario_flow.py` WHY_FULL).
"""

import pytest

from app.core import hand_zone as hz
from tests.scenario import flow
from tests.scenario import scenes as sc

pytestmark = pytest.mark.slow  # 실제 IK 를 푼다

T = ("soma_t",)


def _give(fr: flow.FlowRig, words: str = "T 조각 줘", piece: str = "soma_t", s: float = 60.0):
    fr.run_for(flow.CMD_AT_S)
    fr.say(words)
    fr.run_for(s, until=lambda: sc.given(fr, piece))


# ---------------------------------------------------------------- A0 앱을 막 켬
def test_a0_give_right_after_boot_waits_asks_and_unfolds():
    """켠 직후(작업대 · 손 결과 전, 접힌 자세) "T 조각 줘" → 거절하지 않고 묻고,
    "응" 뒤 작업대가 보이면 펴서 준다."""
    with sc.rig(flow.Case("boot", "give", "soma_t", confirm=True), keep=T) as fr:
        fr.run_for(flow.CMD_AT_S)
        assert fr.ready()  # 접힌 자세 · 빈손 · 정지 없음 (I8 의 준비 상태)
        fr.say("T 조각 줘")
        sc.answer_yes(fr, max_s=5.0)
        fr.run_for(60.0, until=lambda: sc.given(fr, "soma_t"))
        says = sc.says(fr)
    assert sc.given(fr, "soma_t"), says
    assert [c["text"] for c in fr.cmd_log] == ["T 조각 줘", "응"], says  # 다시 말하지 않아도 됨
    assert not any("지금은 움직이지 않을게요" in s or "OUT_OF_REACH" in s for s in says), says


# ---------------------------------------------------------------- A1 · C4 글자 칸
def test_a1_c4_text_box_gives_like_voice():
    """호출어를 못 알아듣거나 시끄러우면 글자 칸으로 같은 말 → 말로 한 것과 같이 준다."""
    with sc.rig(flow.Case("fold", "give", "soma_t"), keep=T) as fr:
        fr.run_for(flow.CMD_AT_S)
        sc.text(fr, "T 조각 줘")
        fr.run_for(60.0, until=lambda: sc.given(fr, "soma_t"))
        says = sc.says(fr)
    assert sc.given(fr, "soma_t"), says


# ---------------------------------------------------------------- A2 조각이 안 보임
def test_a2_hidden_piece_asks_where_it_is():
    with sc.rig(flow.Case("fold", "give", "soma_t"), keep=("soma_l",)) as fr:
        fr.run_for(flow.CMD_AT_S)
        fr.say("T 조각 줘")
        fr.run_for(2.0)
        says = sc.says(fr)
    assert fr.log.moves == [], says
    assert any("T 조각이 지금 안 보여요" in s and "보여 주실래요" in s for s in says), says


# ---------------------------------------------------------------- A4 대답 없음 · 새 말
def test_a4_unanswered_question_stays_and_new_words_replace_it():
    """묻고 대답이 없으면 팔은 안 움직이고 제안은 남는다.
    새 말이 오면 앞 제안을 취소하고 새로 묻는다."""
    with sc.rig(flow.Case("fold", "give", "soma_t", confirm=True), keep=("soma_t", "soma_v")) as fr:
        fr.run_for(flow.CMD_AT_S)
        fr.say("V 조각 줘")
        fr.run_for(12.0)
        assert fr.brain.question is not None and fr.log.moves == [], sc.says(fr)
        fr.say("T 조각 줘")
        sc.answer_yes(fr)
        fr.run_for(60.0, until=lambda: sc.given(fr, "soma_t"))
        says = sc.says(fr)
    assert any("앞의 제안(V 조각 줘)은 취소했어요" in s for s in says), says
    assert sc.given(fr, "soma_t") and fr.table.where["soma_v"][0] == "slot", says


# ---------------------------------------------------------------- A5 전달 칸 하나가 참
def test_a5_other_arms_handover_slot_full_still_gives():
    """팔 2 의 전달 칸(H2)이 차 있어도 팔 1 쪽 T 는 H1 으로 준다."""
    with sc.rig(flow.Case("fold", "give", "soma_t"), keep=("soma_t", "soma_v")) as fr:
        fr.table.where["soma_v"] = ("slot", "H2")
        _give(fr)
        says = sc.says(fr)
    assert sc.given(fr, "soma_t"), says


def test_a5_own_handover_slot_full_says_take_the_piece():
    """팔마다 닿는 전달 칸이 하나다 (H1 = 팔 1, H2 = 팔 2). 팔 1 쪽 T 를 달라는데 H1 이 차 있으면
    빈 H2 로 가지 않고, 전달 칸 조각을 먼저 가져가 달라고 한다 (고치기 전: "S3 칸에 닿는 로봇팔이
    없어요. 다른 칸을 말씀해 주세요")."""
    with sc.rig(flow.Case("fold", "give", "soma_t"), keep=("soma_t", "soma_v")) as fr:
        fr.table.where["soma_v"] = ("slot", "H1")
        _give(fr, s=3.0)
        says = sc.says(fr)
    assert fr.log.moves == [], says
    assert any("전달 칸 1에만" in s and "가져가" in s for s in says), says
    assert not any("닿는 로봇팔이 없어요" in s for s in says), says


# ---------------------------------------------------------------- A9 손
def test_a9_robot_zone_hand_stops_the_near_arm_until_it_leaves():
    """팔 1 이 움직이는 중 로봇 구역에 손 → 팔 1 을 멈추고, 손이 빠지기 전에는 명령이 없다."""
    with sc.rig(flow.Case("fold", "give", "soma_t", event="hand", at=1), keep=T) as fr:
        fr.event_arm = "follower_1"
        _give(fr)
        fr.run_for(1.0)
        says, bad = sc.says(fr), [v for v in fr.check() if v.rule == "I5"]
    assert fr.event_fired is not None, says
    assert [s.arm for s in fr.log.stops] and {s.arm for s in fr.log.stops} == {"follower_1"}, says
    assert any("손이 가까워서 팔 1을 멈췄어요" in s for s in says), says
    assert not [v for v in bad if v.key.endswith(":moved")], bad


def test_a9_hand_near_a_handover_slot_keeps_the_arm_off_that_slot():
    """H1 가까이 사람 손이 있으면 팔 1 은 H1 에 놓지 않는다. 손이 빠진 뒤에 놓는다."""
    x, y = sc.slot_center("H1")
    hand = {"x_mm": x, "y_mm": y, "zone": hz.HUMAN, "arm": None, "handover_arm": "follower_1"}
    with sc.rig(flow.Case("fold", "give", "soma_t"), keep=T) as fr:
        undo = sc.hand_at(fr, hand)
        _give(fr, s=6.0)
        early = fr.table.where["soma_t"]
        undo()
        fr.run_for(60.0, until=lambda: sc.given(fr, "soma_t"))
        says = sc.says(fr)
    assert early[0] != "person" and early != ("slot", "H1"), (early, says)


# ---------------------------------------------------------------- A10 가져감
def test_a10_piece_hidden_by_a_hand_is_used_only_after_three_misses():
    """전달 칸 조각이 손에 가려 안 보이는 동안은 '쓴 조각'으로 세지 않고, 손이 빠진 뒤 3번 연속
    안 보이면 센다."""
    x, y = sc.slot_center("H1")
    hand = {"x_mm": x, "y_mm": y, "zone": hz.HUMAN, "arm": None, "handover_arm": "follower_1"}
    with sc.rig(flow.Case("fold", "give", "soma_t"), keep=T) as fr:
        sc.no_band_hand(fr)
        _give(fr)
        assert fr.table.where["soma_t"] == ("slot", "H1"), sc.says(fr)
        fr.table.landed.clear()  # 가짜 사람이 스스로 가져가지 않게
        # 팔이 H1 에서 빠져 건네기를 끝낼 때까지 기다린다 — 놓은 직후 손을 대면 팔이 H1 위에
        # 선 채 칸을 가린다 (이 시험이 보는 것이 아님). 결정 4 로 접힌 팔이 조각 위로 바로 가
        # 놓는 때가 빨라졌다 (12/12)
        fr.run_for(10.0, until=lambda: not fr.hub.busy() and fr.brain.job is None)
        assert fr.brain.job is None and fr.table.where["soma_t"] == ("slot", "H1"), sc.says(fr)
        undo = sc.hand_at(fr, hand)
        fr.run_for(flow.TICK_S)
        fr.table.where["soma_t"] = ("person", "")  # 손이 칸 위에 있는 채 가져감
        fr.run_for(2.0)
        hidden = [u["piece"] for u in fr.brain.used]
        undo()
        fr.run_for(3.0, until=lambda: bool(fr.brain.used))
        used = list(fr.brain.used)
    assert hidden == [], hidden
    assert [(u["piece"], u["via"]) for u in used] == [("soma_t", "H1")], used


# ---------------------------------------------------------------- C1 작업대를 모름
def test_c1_short_world_gap_waits_then_gives():
    with sc.rig(flow.Case("fold", "give", "soma_t"), keep=T) as fr:
        fr.run_for(flow.CMD_AT_S)
        fr.blind_until = fr.clock() + 2.0  # 막 움직인 뒤처럼 작업대 결과가 잠깐 없음
        fr.say("T 조각 줘")
        fr.run_for(60.0, until=lambda: sc.given(fr, "soma_t"))
        says = sc.says(fr)
    assert sc.given(fr, "soma_t"), says
    assert any("작업대를 보는 중" in s for s in says), says
    assert len(fr.cmd_log) == 1, says


def test_c1_long_world_gap_says_why_and_does_not_move():
    with sc.rig(flow.Case("fold", "give", "soma_t"), keep=T) as fr:
        fr.run_for(flow.CMD_AT_S)
        fr.brain.WAIT_S = 1.0  # 실제 시간 (기다리는 스레드) — 가짜 시계로 약 12초
        fr.blind_until = fr.clock() + 60.0
        fr.say("T 조각 줘")
        fr.run_for(20.0)
        says = sc.says(fr)
    assert fr.log.moves == [], says
    assert any("조각을 못 봤어요" in s and "기다렸지만" in s for s in says), says


# ---------------------------------------------------------------- C2 손 감지가 멈춤
def test_c2_hand_detection_gap_before_start_waits_then_gives():
    with sc.rig(flow.Case("fold", "give", "soma_t"), keep=T) as fr:
        fr.run_for(flow.CMD_AT_S)
        gap = fr.cfg.hand_fresh_s + 1.0  # 손 감지 결과가 오래돼 믿지 않는 때부터
        fr.hands_from = fr.clock() + gap + 3.0  # 손 감지 결과가 잠깐 안 옴
        fr.run_for(gap)
        fr.say("T 조각 줘")
        fr.run_for(1.0)
        before = list(fr.log.moves)
        fr.run_for(60.0, until=lambda: sc.given(fr, "soma_t"))
        says = sc.says(fr)
    assert before == [], says
    assert sc.given(fr, "soma_t") and len(fr.cmd_log) == 1, says


def test_c2_running_arm_stops_when_hand_detection_stops():
    with sc.rig(flow.Case("fold", "give", "soma_t"), keep=T) as fr:
        sc.slow_arms(fr, 0.4)  # 작업이 여러 바퀴에 걸치게
        fr.run_for(flow.CMD_AT_S)
        fr.say("T 조각 줘")
        fr.run_for(1.0, until=lambda: bool(fr.log.moves))
        assert fr.log.moves, sc.says(fr)
        fr.hands_from = float("inf")  # 손 감지가 멈춤
        fr.clock.advance(fr.cfg.hand_fresh_s + 0.5)  # 마지막 결과가 믿을 수 없게 오래됨
        fr.run_for(4.0)
        says = sc.says(fr)
        n = len(fr.log.moves)
        fr.run_for(2.0)
    assert fr.log.stops, says
    assert len(fr.log.moves) == n, says  # 멈춘 뒤 새 명령 없음
    assert not sc.given(fr, "soma_t"), says


# ---------------------------------------------------------------- C3 화면 소식이 끊김
def test_c3_lost_screen_heartbeat_stops_all_arms():
    import dataclasses

    with sc.rig(flow.Case("fold", "give", "soma_t"), keep=T) as fr:
        sc.slow_arms(fr, 0.4)
        fr.brain.cfg = dataclasses.replace(fr.brain.cfg, heartbeat_s=0.5)  # beat() 를 부르지 않음
        fr.run_for(flow.CMD_AT_S)
        fr.say("T 조각 줘")
        fr.run_for(4.0)
        steps = [s["t"] for s in fr.brain.log.steps()]
        estop = fr.hub.estop
    assert estop, steps
    assert any("화면 연결이 끊겨" in s for s in steps), steps
    assert not sc.given(fr, "soma_t")
