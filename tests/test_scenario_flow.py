"""두뇌 · 조립 흐름 탐색 장치(tests/scenario/flow.py) 시험 — 작업 1.6.

실제 두뇌 · Gate · Skill(실제 IK) · 조립 흐름을 가짜 장비 · 가짜 시계로 돌린다. 실제 로봇은 움직이지
않는다. 전수 탐색은 tests/test_flow_sweep.py (THURSDAY_SWEEP=1 일 때만).

xfail(strict=True) 은 지금 코드(bcfd9db 기준)에서 깨지는 것으로 확인한 약속이다. 고치면 XPASS 로
실패하므로, 고친 사람이 xfail 표시를 지운다 (R.2 · R.3 완료 확인에 쓴다).
"""

import pytest

from app.core import assembly as asm
from app.core.types import ObjectInfo
from app.skills import motion
from app.skills import pick_place as pk
from app.skills import standby as sb
from tests.scenario import flow

pytestmark = pytest.mark.slow  # 실제 IK 를 푼다

# 지금 코드(bcfd9db)에서 깨지는 까닭 — 고친 작업 이름과 함께
WHY_COUNTED = (
    "의심 버그 (bcfd9db): assembly._finished 843~847줄이 접힌 자세 출발 거절(start_outside)을 "
    "집기 실패로 센다 → 두 번째에 그 조각을 뺀다. R.3 (펴기를 첫 걸음으로) 에서 고칠 것"
)


def test_assembly_from_standby_runs_through_checks():
    """장치가 끝까지 돈다: 대기 자세에서 "조립 시작" → 집어 들고 띠 손에 놓음 (실제 IK)."""
    out = flow.run(flow.Case("standby", "asm"))
    assert out.error == "", out.error
    assert out.moves > 0
    # "조립 시작" → "조각 전달을 시작할까요?" (F3) → "응" 에 팔이 움직인다
    assert out.commands[0].text == "조립 시작" and out.commands[0].outcome == "asked"
    assert out.commands[1].text == "응" and out.commands[1].outcome == "started"
    assert any("놓았어요" in s for _, s in out.says)
    assert [v.key for v in out.violations if v.rule in ("I4", "I5", "I6")] == []
    assert "# " in flow.report([out])


def test_stop_word_holds_the_arms_until_the_screen_releases_them():
    """사건 "멈춰" (팔 1 의 첫 명령 뒤): 풀기 전에는 명령이 없고 (I5), 풀고 다시 시킨다."""
    out = flow.run(flow.Case("standby", "asm", event="stop", at=1))
    assert out.error == "", out.error
    assert any("멈췄어요" in s for _, s in out.says)
    assert [v.key for v in out.violations if v.key.endswith(":moved")] == []
    # 풀린 뒤 "조립을 이어서 할까요?" 에 "응" (12/15) — 첫 "응" 은 "조각 전달을 시작할까요?" 대답
    texts = [c.text for c in out.commands]
    assert texts.count("응") >= 2 and texts.index("조립 시작") == 0, texts
    resumed = [c for c in out.commands[2:] if c.text == "응"]
    assert resumed and resumed[0].outcome == "started", out.commands


def test_voice_give_from_full_storage_starts():
    """수납칸 7칸이 다 찬 데모 상태에서 말로 시킨 건네기. 집게를 세워서는 옆 조각을 피하느라 T 도 못
    집었고, 기울여 잡기 (결정 14, 12/13) 로 된다."""
    first = _first_command(flow.Case("standby", "give", "soma_t"), wait_s=10.0)
    assert first.outcome == "started", first.reason


def _no_straight_path(monkeypatch):
    """접힌 자리에서 바로 A 위로 가는 길이 안 서는 경우 (결정 4 의 대비 길) 를 만든다.

    결정 4 (12/12) 부터 접힌 자세 집기는 보통 바로 간다. 거절 (start_outside) → 대기 자세로 펴기는
    그 길이 안 설 때만 남아서, 이 파일의 접힌 자세 거절 시험은 그 경우를 만들어 본다."""

    def refuse(kin, arm_id, start, top, start_area=None):
        if sb.folded(kin[2], start, arm_id):
            p0 = [float(v) for v in kin[2](start)[:3]]
            raise motion.StartOutsideArea("시험: 접힌 자리에서 A 위로 가는 길 없음", p0, p0)
        return None

    monkeypatch.setattr(pk, "fold_approach", refuse)


def test_folded_pick_hold_result_has_no_piece_or_run_marks(monkeypatch):
    """의심 버그의 전제 (band_handover.pick_hold): 접힌 자리에서 바로 못 가는 집기를 시키면 팔은 안
    움직이고 OUT_OF_REACH + start_outside 만 돌려준다. 조립 흐름이 '조각 자세 때문' 으로 보는
    piece_pose_refused 도, '움직이다 멈춤' 으로 보는 run_status 도 없다."""
    _no_straight_path(monkeypatch)
    with flow.memo_ik():
        fr = flow.FlowRig(flow.Case("fold", "asm"))
        try:
            r = _folded_pick(fr)
        finally:
            fr.close()
    obs = r.observations
    assert r.status == "FAILED" and r.failure_code == "OUT_OF_REACH"
    assert obs["stage"] == "plan" and "follower_1" in obs["start_outside"]
    assert "piece_pose_refused" not in obs and "run_status" not in obs
    assert fr.log.moves == []


@pytest.mark.xfail(strict=True, reason=WHY_COUNTED)
def test_folded_start_is_not_counted_as_a_failed_pick(monkeypatch):
    _no_straight_path(monkeypatch)
    with flow.memo_ik():
        fr = flow.FlowRig(flow.Case("fold", "asm"))
        try:
            r = _folded_pick(fr)
            a = fr.brain.assembly
            said = []
            for _ in range(asm.TRIES):
                m = {"out": r, "done": True, "cancel": False, "lost": False, "error": None}
                said += a._finished("follower_1", asm.Job("pick", "soma_t", m, fr.clock()))
        finally:
            fr.close()
    assert "soma_t" not in a.excluded, said
    assert a.fails.get("soma_t", 0) == 0, said


def test_folded_assembly_start_leaves_no_piece_out():
    """접힌 자세에서 '조립 시작' 해도 조각을 빼지 않는다 ('직접 가져가 주세요').

    bcfd9db 에서는 팔이 안 움직인 채 조각마다 실패로 세어 뺐다. R.3(펴기를 첫 걸음으로)에서 고침.
    """
    out = flow.run(flow.Case("fold", "asm"))
    assert out.error == "", out.error
    dropped = [s for _, s in out.says if "직접 가져가 주세요" in s]
    assert dropped == []


def test_assembly_right_after_boot_is_not_refused_for_readiness():
    """앱을 막 켠 뒤 '조립 시작' 은 준비 거절(I8)이 아니다 — 기다렸다가 시작한다.

    bcfd9db 에서는 "손 감지가 안 돌아서 조립을 시작하지 않았어요" 로 거절했다. R.2 (잠깐 모르면
    기다리기) 뒤에도 이 장치에서 깨졌던 것은 장치 잘못(위 카메라 · 보기 부품이 없음)이었다
    (12/10)."""
    first = _first_command(flow.Case("boot", "asm"))
    assert first.ready  # 접힌 자세 · 빈손 · 정지 없음 (I8 의 준비 상태)
    assert first.outcome != "refused", first.reason


def _first_command(case: flow.Case, wait_s: float = 2.0):
    """첫 명령 하나만 보고 끝낸다 (전체 흐름은 길다). 결과는 inv.Command."""
    with flow.memo_ik():
        fr = flow.FlowRig(case)
        try:
            fr.run_for(flow.CMD_AT_S)
            fr.say(fr.main_text())
            fr.run_for(wait_s)
            return fr.commands()[0]
        finally:
            fr.close()


def _folded_pick(fr: flow.FlowRig):
    """접힌 자세 팔 1 로 수납칸 T 조각을 조립 흐름의 Skill 로 집어 본다."""
    sid = flow.layout(0)["soma_t"]
    c = flow._slots()[sid]["center_mm"]
    obj = ObjectInfo("soma_t_0", "soma_t", 0.9, (c[0], c[1], flow.piece_z("soma_t")), 0.0, sid)
    sk = fr.brain.assembly.make_skill(fr.hub.skill_arms())
    return sk.pick_hold(flow.slot_arm(sid), obj)
