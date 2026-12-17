"""시나리오 2단계 — 조립 돕기 (작업 2.2 · F5, 계획 1-1 표 B0~B18).

실제 두뇌 · 조립 흐름 · Skill(실제 IK)을 가짜 장비 · 가짜 시계로 돌린다 (tests/scenario/flow.py,
장면 꾸미기는 tests/scenario/scenes.py). 실제 로봇은 움직이지 않는다. 팔은 준비 상태(접힌 자세 ·
빈손 · 정지 없음)에서 시작한다. 시험 이름의 B0 등은 계획 표 번호다.

아직 없는 장면: B3 · B6 (F3 사람 첫 조각, 작업 2.4), B13 (F4 쥔 조각 되돌리기, 작업 2.3),
B7 · B14 (큐브 판독 #216).

mock 의 위 카메라는 조각 자세를 모른다 (runtime 과 같음). 그래서 팔 2 는 Z · A · P 를 못 집는다 —
조립을 끝까지 보는 B18 만 비전이 자세를 다 맞춘 것으로 둔다 (flow.POSTURE "known").
"""

import pytest

from app.core import assembly as asm
from app.skills import motion
from app.skills import pick_place as pk
from app.skills import standby as sb
from tests.scenario import flow
from tests.scenario import scenes as sc

pytestmark = pytest.mark.slow  # 실제 IK 를 푼다


def _start(fr: flow.FlowRig) -> None:
    fr.run_for(flow.CMD_AT_S)
    fr.say("조립 시작")


def _handed(fr: flow.FlowRig) -> list[str]:
    """사람 손에 · 전달 칸에 건넨 조각 (건넨 순서)."""
    return [p for p, _where, _n in fr.brain.assembly.given]


def _nobody_takes(fr: flow.FlowRig) -> None:
    """사람이 전달 칸 조각을 가져가지 않는다 (자리를 비움)."""
    person = fr._person

    def stay() -> None:
        fr.table.landed.clear()
        person()

    fr._person = stay


# ---------------------------------------------------------------- B0 앱을 막 켬
def test_b0_assembly_right_after_boot_waits_then_hands_a_piece():
    """켠 직후(작업대 · 손 결과 전, 접힌 자세) "조립 시작" → 거절하지 않고,
    펴고 첫 조각을 건넨다."""
    with sc.rig(flow.Case("boot", "asm")) as fr:
        _start(fr)
        fr.run_for(60.0, until=lambda: bool(fr.table.used()))
        says = sc.says(fr)
    assert fr.table.used(), says
    assert not any("시작하지 않았어요" in s or "뺄게요" in s for s in says), says
    # 다시 말하지 않아도 됨 ("응" 은 "조각 전달을 시작할까요?" 의 대답, F3)
    assert [c["text"] for c in fr.cmd_log] == ["조립 시작", "응"], says


# ---------------------------------------------------------------- B1 빠진 조각
def test_b1_missing_piece_is_named_and_assembly_goes_on():
    with sc.rig(flow.Case("fold", "asm")) as fr:
        del fr.table.where["soma_p"]
        _start(fr)
        fr.run_for(60.0, until=lambda: bool(fr.table.used()))
        says = sc.says(fr)
    assert any("P 조각이 안 보여요" in s for s in says), says
    assert fr.table.used(), says


# ---------------------------------------------------------------- B2 · B5 첫 조각 · 손
def test_b2_robot_picks_holds_and_gives_on_an_open_hand():
    """로봇이 첫 조각을 골라 집어 들고 기다리다가, 건넴 띠에 손을 펴면 손 위에 놓는다."""
    with sc.rig(flow.Case("fold", "asm")) as fr:
        _start(fr)
        fr.run_for(60.0, until=lambda: bool(fr.table.used()))
        fr.run_for(2.0)  # 두뇌가 끝난 작업을 거둘 때까지
        says = sc.says(fr)
    first = fr.brain.used[0]["piece"]  # 처음 건넨 조각
    name = first.removeprefix("soma_").upper()
    assert any(f"{name} 조각 들고 있어요" in s for s in says), says
    assert any(f"{name} 조각을 놓았어요" in s for s in says), says
    assert fr.table.used() == [first], fr.table.where
    assert [u["via"] for u in fr.brain.used] == ["hand"], fr.brain.used


def test_b5_robot_zone_hand_stops_the_near_arm_until_it_leaves():
    """대기 자세(준비 상태)에서 조립 중 팔 1 이 움직일 때 로봇 구역에 손 → 팔 1 만 멈추고, 손이
    빠지기 전에는 그 팔에 명령이 없다. 손이 빠지면 조립이 이어진다."""
    with sc.rig(flow.Case("standby", "asm", event="hand", at=2)) as fr:
        fr.event_arm = "follower_1"
        _start(fr)
        fr.run_for(60.0, until=lambda: len(fr.table.used()) >= 2)
        says, bad = sc.says(fr), [v for v in fr.check() if v.rule == "I5"]
    assert fr.event_fired is not None, says
    assert {s.arm for s in fr.log.stops} == {"follower_1"}, (fr.log.stops, says)
    assert not [v for v in bad if v.key.endswith(":moved")], bad
    assert not fr.hub.estop and len(fr.table.used()) >= 2, says


def test_b5_hand_while_unfolding_stops_only_the_near_arm(monkeypatch):
    """접힌 자세에서 펴는 중 로봇 구역 손 → 그 팔만 서고, 손이 빠지면 토크 · 관절을 본 뒤
    묻지 않고 이어 편다 (결정 3-2, 12/13 — 그전에는 "이어 갈까요?" 를 물었다).

    결정 4 (12/12) 부터 접힌 자세 집기는 보통 펴지 않고 바로 간다. 펴기는 접힌 자리에서 A 위로
    바로 못 갈 때만 하므로 그 경우를 만든다."""

    def refuse(kin, arm_id, start, top, start_area=None):
        if sb.folded(kin[2], start, arm_id):
            p0 = [float(v) for v in kin[2](start)[:3]]
            raise motion.StartOutsideArea("시험: 접힌 자리에서 A 위로 가는 길 없음", p0, p0)
        return None

    monkeypatch.setattr(pk, "fold_approach", refuse)
    with sc.rig(flow.Case("fold", "asm", event="hand", at=2)) as fr:
        fr.event_arm = "follower_1"
        _start(fr)
        fr.run_for(60.0, until=lambda: len(fr.table.used()) >= 2)
        says = sc.says(fr)
    assert any("팔 1 펴기를 이어 갈게요" in x for x in says), says
    assert not any("이어 갈까요" in x for x in says), says
    assert fr.event_fired is not None, says
    assert not fr.hub.estop, says
    assert {s.arm for s in fr.log.stops} == {"follower_1"}, (fr.log.stops, says)
    assert not any("모든 팔을 세우고" in x for x in says), says
    assert len(fr.table.used()) >= 2, says


# ---------------------------------------------------------------- F3 사람이 첫 조각
@pytest.mark.parametrize("start", ["standby", "fold"])
def test_f3_person_takes_the_first_piece_then_the_robot_gives_the_next(start):
    """ "조립 시작" → "조각 전달을 시작할까요?" → "내가 할게". 사람이 수납칸 T 를 가져갈 때까지
    팔은 펴지도 집지도 않고, T 를 쓴 조각으로 본 뒤 다음 조각부터 건넨다 (다시 묻지 않음)."""
    with sc.rig(flow.Case(start, "take", "soma_t")) as fr:
        fr.first_answer = "내가 할게"
        _start(fr)
        used = lambda: [u["piece"] for u in fr.brain.used]  # noqa: E731
        fr.run_for(60.0, until=lambda: bool(fr.log.moves))
        first_move_used = used()
        fr.run_for(60.0, until=lambda: bool(_handed(fr)))
        says = sc.says(fr)
        handed = _handed(fr)
    assert fr.storage_taken, says
    assert first_move_used and first_move_used[0] == "soma_t", (first_move_used, says)
    assert handed and "soma_t" not in handed, (handed, says)
    assert "soma_t" not in [p for _t, _a, p in fr.table.picks], fr.table.picks
    assert any("T 조각을 가져가셨네요" in x for x in says), says
    assert not any("맞나요" in x for x in says), says


# ---------------------------------------------------------------- B4 · B11 수납칸에서 가져감
def test_b4_b11_piece_taken_from_storage_counts_as_used():
    """조립 중 사람이 수납칸 T 를 직접 가져가 쓰면 '쓴 조각'으로 받고, 로봇은 T 를 집지 않는다."""
    with sc.rig(flow.Case("fold", "take", "soma_t")) as fr:
        _start(fr)
        used = lambda: [u["piece"] for u in fr.brain.used]  # noqa: E731
        fr.run_for(60.0, until=lambda: "soma_t" in used() and len(used()) >= 2)
        says = sc.says(fr)
        entry = next((u for u in fr.brain.used if u["piece"] == "soma_t"), None)
    assert fr.storage_taken, says
    assert entry is not None and entry["via"] == "storage", fr.brain.used
    assert "soma_t" not in [p for _t, _a, p in fr.table.picks], fr.table.picks


# ---------------------------------------------------------------- B8 · B9 · B16 손이 안 옴
def test_b8_b9_b16_without_a_hand_pieces_go_to_slots_then_arms_hold_and_wait():
    """사람이 자리를 비움: 쥔 조각을 3초쯤 뒤 전달 칸에 놓고 (B8), 전달 칸이 차면 다음 조각은
    쥐고 기다린다 (B9 · B16). 기다리는 말은 조각마다 한 번이다."""
    with sc.rig(flow.Case("fold", "asm")) as fr:
        sc.no_band_hand(fr)
        _nobody_takes(fr)
        _start(fr)
        full = lambda: all(fr.table.where.get(p, ("",))[1] in ("H1", "H2")  # noqa: E731
                           for p in _handed(fr)) and len(_handed(fr)) >= 2  # fmt: skip
        fr.run_for(60.0, until=full)
        fr.run_for(10.0)
        n = len(fr.log.moves)
        fr.run_for(8.0)
        says = sc.says(fr)
    assert {loc for kind, loc in fr.table.where.values() if kind == "slot"} >= {"H1", "H2"}, says
    assert any("전달 칸 1에 놓았어요" in s for s in says), says
    assert len(fr.log.moves) == n, says  # 전달 칸이 다 차면 더 움직이지 않는다
    waits = [s for s in says if "들고 기다릴게요" in s]
    assert len(waits) == len(set(waits)), waits


# ---------------------------------------------------------------- B10 집기 실패
def test_b10_pick_fails_twice_then_the_piece_is_left_out():
    with sc.rig(flow.Case("fold", "asm")) as fr:
        sc.miss_grips(fr, 2)
        _start(fr)
        # 12/14 확인 범위를 넓혀 팔 2 가 다른 조각을 먼저 건넬 수 있다 → 뺀 조각이 생길 때까지 본다
        fr.run_for(90.0, until=lambda: bool(fr.table.used()) and bool(fr.brain.assembly.excluded))
        says = sc.says(fr)
        out = sorted(fr.brain.assembly.excluded)
    assert any("다시 집을게요" in s for s in says), says
    assert any("직접 가져가 주세요" in s for s in says), says
    assert len(out) == 1 and fr.table.where[out[0]][0] == "slot", (out, says)
    assert fr.table.used(), says  # 뺀 조각 말고 다른 조각으로 이어 간다


# ---------------------------------------------------------------- B12 전달 칸에 남은 조각
def _b12(fr: flow.FlowRig, keep_going: bool) -> tuple[str, str]:
    """첫 조각 X 를 전달 칸에 두고, 사람이 X 대신 수납칸 조각 Y 를 쓴다. (X, Y) 를 돌려준다.

    조각 종류만 아는 지금은 어떤 순서로 써도 남은 조각이 모두 '바로 다음 조각'이 될 수 있다
    (쓴 순서 0~5개 전부 확인) — 그래서 '안 이어짐'(keep_going=False)은 자리 · 방향(#216)을 알기
    전에는 생기지 않는다. 그 갈래는 해답 계산이 X 를 다음 조각에서 빼게 해서 본다.
    """
    sc.no_band_hand(fr)
    _nobody_takes(fr)
    _start(fr)
    fr.run_for(60.0, until=lambda: bool(_handed(fr)))
    a = fr.brain.assembly
    x = _handed(fr)[0]
    busy = {p for p, _ in a.holding.values()} | {j.piece for j in a.jobs.values() if j.piece}
    y = next(p for p, (k, loc) in sorted(fr.table.where.items())
             if k == "slot" and loc.startswith("S") and p not in busy)  # fmt: skip
    if not keep_going:
        cands = a.bench.candidates
        a.bench.candidates = lambda seq: {k: v for k, v in cands(seq).items() if k != x}
    fr.table.where[y] = ("person", "")  # 수납칸에서 가져가 씀
    fr.run_for(10.0, until=lambda: y in [u["piece"] for u in fr.brain.used])
    fr.run_for(3.0)
    return x, y


def test_b12_leftover_piece_that_still_fits_is_not_mentioned():
    with sc.rig(flow.Case("fold", "asm")) as fr:
        x, y = _b12(fr, keep_going=True)
        asks, says = [p for _t, p in fr.asks], sc.says(fr)
    assert y in [u["piece"] for u in fr.brain.used], says
    assert not any("정리할까요" in p or "먼저 하셔야" in p for p in asks + says), (x, y, asks)


def test_b12_leftover_piece_that_no_longer_fits_asks_to_tidy():
    with sc.rig(flow.Case("fold", "asm")) as fr:
        x, y = _b12(fr, keep_going=False)
        asks = [p for _t, p in fr.asks]
    name = x.removeprefix("soma_").upper()
    assert any(f"{name} 조각은 안 쓰시나요? 정리할까요?" in p for p in asks), (x, y, asks)


# ---------------------------------------------------------------- B15 해답이 없음
def test_b15_no_continuing_solution_waits_for_a_returned_piece():
    """조각 종류만 아는 지금은 어떤 순서로 써도 이어지는 해답이 있다 (7조각 순서 전부 확인) —
    자리 · 방향(#216)을 알게 되면 생긴다. 해답 계산이 빈 답을 내면 조립을 멈추지 않고
    "원래 자리로 돌려 주세요" 한 번 말한 뒤 기다린다 (#234 A4)."""
    with sc.rig(flow.Case("fold", "asm")) as fr:
        a = fr.brain.assembly
        a.bench.candidates = lambda seq: {}
        _start(fr)
        fr.run_for(10.0)
        says = sc.says(fr)
    assert sum(asm.NO_WAY in s for s in says) == 1, says
    assert a.active and fr.log.moves == [], says


# ---------------------------------------------------------------- B17 멈춤
def test_b17_stop_word_holds_every_arm_and_start_resumes():
    with sc.rig(flow.Case("fold", "asm", event="stop", at=1)) as fr:
        fr.event_arm = "follower_1"
        _start(fr)
        fr.run_for(30.0, until=lambda: fr.hub.estop)
        assert fr.hub.estop, sc.says(fr)
        n = len(fr.log.moves)
        fr.run_for(3.0)
        held = len(fr.log.moves) == n
        fr.brain.release()
        fr.run_for(1.0)
        fr.say("조립 시작")
        fr.run_for(60.0, until=lambda: bool(fr.table.used()))
        says, bad = sc.says(fr), [v for v in fr.check() if v.key.endswith(":moved")]
    assert held, says
    assert any("멈췄어요" in s for s in says), says
    assert not bad, bad
    assert fr.table.used(), says


def test_b17_release_asks_to_resume_and_yes_goes_on():
    """12/15 사용자 결정: 정지로 멈춘 조립은 정지를 풀면 "조립을 이어서 할까요?" 를 묻는다.
    풀기만으로는 움직이지 않고, "응" 이면 이어 간다."""
    from app.core import brain as br

    with sc.rig(flow.Case("fold", "asm", event="stop", at=1)) as fr:
        fr.event_arm = "follower_1"
        _start(fr)
        fr.run_for(30.0, until=lambda: fr.hub.estop)
        assert fr.hub.estop, sc.says(fr)
        fr.run_for(3.0)
        fr.brain.release()
        q = fr.brain.question
        n = len(fr.log.moves)
        fr.run_for(5.0)  # 대답 전에는 움직이지 않는다
        still = len(fr.log.moves) == n
        fr.say("응")
        fr.run_for(60.0, until=lambda: bool(fr.table.used()))
        says = sc.says(fr)
    assert q is not None and q["kind"] == "asm_resume" and q["prompt"] == br.RESUME_ASK, says
    assert still, says
    assert fr.table.used(), says


def test_b17_release_then_no_keeps_assembly_stopped():
    with sc.rig(flow.Case("fold", "asm", event="stop", at=1)) as fr:
        fr.event_arm = "follower_1"
        _start(fr)
        fr.run_for(30.0, until=lambda: fr.hub.estop)
        fr.run_for(3.0)
        fr.brain.release()
        fr.say("아니")
        n = len(fr.log.moves)
        fr.run_for(10.0)
        says = sc.says(fr)
        a = fr.brain.assembly
    assert not a.active and not a.paused and len(fr.log.moves) == n, says
    assert fr.brain.question is None, says
    assert any("멈춘 채로 둘게요" in s for s in says), says


# ---------------------------------------------------------------- B18 다 씀
def test_b18_all_seven_pieces_end_the_assembly():
    """로봇이 집을 수 있는 조각은 건네고, 못 집는 조각(mock: 팔 2 의 Z · A · P)은 사람이 수납칸에서
    직접 가져가 쓴다. 7조각을 다 쓰면 끝낸다 — 다 건넸으면 "조각을 다 건넸어요." (#296 부터
    "조립 끝!" 없음), 아니면 "조립 끝"."""
    with sc.rig(flow.Case("fold", "asm")) as fr:
        a = fr.brain.assembly
        _start(fr)
        fr.run_for(20.0, until=lambda: a.active)  # "조각 전달을 시작할까요?" → "응" (F3)
        for _ in range(12):
            fr.run_for(40.0, until=lambda: not a.active)
            if not a.active:
                break
            busy = {p for p, _ in a.holding.values()} | {j.piece for j in a.jobs.values()}
            rest = [p for p, (k, loc) in sorted(fr.table.where.items())
                    if k == "slot" and loc.startswith("S") and p not in busy]  # fmt: skip
            if rest:  # 사람이 못 집은 조각을 직접 가져가 쓴다
                fr.table.where[rest[0]] = ("person", "")
        fr.run_for(2.0)
        says = sc.says(fr)
    assert sorted(fr.table.used()) == sorted(flow.PIECES), (fr.table.where, says[-5:])
    assert any("조립 끝" in s or "조각을 다 건넸어요" in s for s in says), says[-5:]
    assert not a.active


def _released_with_question(fr):
    """정지 → 정지 풀기 → "이어서 할까요?" 가 떠 있다."""
    fr.event_arm = "follower_1"
    _start(fr)
    fr.run_for(30.0, until=lambda: fr.hub.estop)
    assert fr.hub.estop, sc.says(fr)
    fr.run_for(3.0)
    fr.brain.release()
    assert fr.brain.question and fr.brain.question["kind"] == "asm_resume"


def test_b17_cancel_on_screen_does_not_ask_again():
    """Codex F3: 화면 [취소] 로 이어하기 질문을 닫으면 다시 묻지 않는다."""
    with sc.rig(flow.Case("fold", "asm", event="stop", at=1)) as fr:
        _released_with_question(fr)
        assert fr.brain.cancel_question()
        fr.run_for(10.0)
        a = fr.brain.assembly
        assert fr.brain.question is None and not a.paused and not a.active, sc.says(fr)


def test_b17_yes_while_waiting_does_not_ask_again(monkeypatch):
    """Codex F2: "응" 뒤 손 감지 · 작업대 결과를 기다리는 동안 같은 질문을 또 만들지 않는다."""
    with sc.rig(flow.Case("fold", "asm", event="stop", at=1)) as fr:
        _released_with_question(fr)
        monkeypatch.setattr(fr.brain, "_transient_unknown", lambda: "손 감지")
        fr.say("응")
        fr.run_for(3.0)
        assert fr.brain.question is None, sc.says(fr)


def test_b17_resume_after_the_last_piece_does_not_start_a_new_cube():
    """Codex F1: 마지막 조각까지 건넨 뒤 정지였다면 "응" 은 새 큐브를 시작하지 않는다."""
    with sc.rig(flow.Case("fold", "asm", event="stop", at=1)) as fr:
        _released_with_question(fr)
        a = fr.brain.assembly
        a.placed = list(a.pieces)  # 다 건넸다 (마지막 조각을 놓고 돌아오다 정지)
        a.given = [(p, "H1", i) for i, p in enumerate(a.pieces)]
        fr.say("응")
        fr.run_for(5.0)
        says = sc.says(fr)
        assert not a.active and not a.paused, says
        assert any("이미 다 건넸어요" in t for t in says), says
        assert sum("조립 시작할게요" in t for t in says) == 1, says  # 처음 시작 한 번뿐
