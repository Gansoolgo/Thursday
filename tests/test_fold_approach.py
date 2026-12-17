"""결정 4 (12/12): 접힌 자세에서 준비 자세를 거치지 않고 바로 조각 위로 — 움직이기 전에 계획.

docs/intent/grasp-rules-relax.md "시작 · 끝 · 자세". 집기 계획기는 접힌 팔이면 앞부분
(standby.fold_approach: 그 자리에서 높이 들기) 뒤에 A 위부터의 계획을 잇는다 (motion.join_approach).
길 모양은 사람처럼: 펴며 높이 들기 → 높은 곳으로 A 바로 위까지 (세운 L 75mm 위,
standby.PASS_OVER_MM) → A 위 수직 통로 안에서만 A 위 높이로 내려오기. 못 가면 예전처럼
StartOutsideArea (두뇌가 대기 자세로 편 뒤 다시 한다).
실제 로봇은 움직이지 않는다 (가짜 팔 · 실제 FK · IK).
"""

from pathlib import Path

import numpy as np
import pytest
import yaml

from app.core.types import ObjectInfo, PlanStep, RobotState, SafetyState, Slot, WorldState
from app.hw.mock_robot import MockJointArm
from app.skills import ik, motion
from app.skills import pick_place as pk
from app.skills import standby as sb

ARM = "follower_1"
OPEN = 40.0
# 12/09 실측 접힌 자세 (config/hanbang_v2.yaml fold) — 손끝 약 (227, 483, 59)
FOLD_Q = [
    *yaml.safe_load(Path("config/hanbang_v2.yaml").read_text(encoding="utf-8"))["fold"][ARM],
    OPEN,
]
INSIDE_Q = [-42.6, 17.3, -13.6, 95.0, 56.1, OPEN]  # runtime.MOCK_START_JOINTS (확인 범위 안)


@pytest.fixture(scope="module")
def kin():
    return pk.real_kinematics(ARM)


def test_not_folded_keeps_the_old_start(kin):
    assert sb.folded(kin.tip, INSIDE_Q, ARM) is False
    assert sb.fold_approach(kin.tip, INSIDE_Q, ARM, 25.0, kin.limits) is None


def test_pass_over_height_is_above_a_standing_l_whatever_the_camera_saw():
    """높이 지나는 바닥 = 세운 L (75mm) + 2.5 — 카메라가 본 가장 높은 물체가 낮아도 (모르면 50)."""
    assert sb.PASS_OVER_MM == 77.5
    assert sb.PASS_OVER_MM > sb.STANDING_TOP_MM + motion.CARRY_MARGIN_MM


def test_folded_arm_lifts_in_place_above_everything_first(kin):
    """접힌 손끝 (약 59mm) 은 지나는 바닥보다 낮다 → 먼저 그 자리에서 바닥 + 20mm 까지 든다.
    범위 = 받침 둘레 (fold_envelope), 사람 쪽은 넓히지 않는다."""
    assert sb.folded(kin.tip, FOLD_Q, ARM)
    ap = sb.fold_approach(kin.tip, FOLD_Q, ARM, 25.0, kin.limits)
    assert ap.floor_mm == sb.PASS_OVER_MM  # 본 물체 (25mm) 보다 세운 L 기준이 높다
    assert ap.area == sb.fold_envelope(ARM, sb.envelope(ARM))
    assert ap.area[1][0] == sb.envelope(ARM)[1][0]
    assert [s.name for s in ap.steps] == [motion.APPROACH_STEP_NAME]
    lift = ap.steps[0]
    p0, p1 = kin.tip(FOLD_Q), kin.tip(lift.joints)
    assert abs(p1[0] - p0[0]) < 5 and abs(p1[1] - p0[1]) < 5  # 그 자리에서
    assert p1[2] == pytest.approx(sb.PASS_OVER_MM + sb.FOLD_LIFT_MM, abs=1.0)
    # 집게 축을 알면 가장 낮은 손가락 끝을 그 높이로 든다 (가운데는 그만큼 더 높다, F2)
    ap2 = sb.fold_approach(kin.tip, FOLD_Q, ARM, 25.0, kin.limits, frame=kin.frame)
    q2 = ap2.steps[0].joints
    assert ap2.low_tip(q2)[2] == pytest.approx(sb.PASS_OVER_MM + sb.FOLD_LIFT_MM, abs=1.0)
    assert kin.tip(q2)[2] >= ap2.low_tip(q2)[2]
    assert lift.joints[motion.GRIPPER] == OPEN  # 드는 동안 집게 그대로
    assert lift.guard_area == ap.area and lift.guard_tip is not None  # 옆으로 벗어나면 막힘
    assert ap.from_q == tuple(lift.joints[:5])


def test_seen_taller_object_raises_the_pass_over_floor(kin):
    """카메라가 세운 L 보다 높은 것 (예: 쌓은 조립품 90mm) 을 보면 그 위로 지난다."""
    ap = sb.fold_approach(kin.tip, FOLD_Q, ARM, 90.0, kin.limits)
    assert ap.floor_mm == sb.path_floor(90.0) > sb.PASS_OVER_MM


def _above(z=motion.ABOVE_MM):
    """확인 범위 가운데쯤 A 위 자세 (test_pick_place_skill 의 출발 자세와 같은 점)."""
    q = ik.mat_to_joints(ARM, 175.0, 325.0, z, 0.0)
    assert q is not None
    return list(q.q_deg[:5])


def _plan_to(q_above, name="A 위 (집게 열기)", **kw):
    return motion.Plan(
        [motion.Step(name, (*q_above, OPEN), **kw), motion.Step("다음", (*q_above, 5.0))]
    )


def test_join_goes_high_then_comes_down_only_above_a(kin):
    """들기 → 높은 곳으로 A 바로 위까지 (바닥 77.5mm 이상) → A 위 통로에서만 내려오기."""
    q_above = _above()
    ap = sb.fold_approach(kin.tip, FOLD_Q, ARM, 25.0, kin.limits, frame=kin.frame)
    out = motion.join_approach(kin.tip, _plan_to(q_above), ap)
    names = [s.name for s in out.steps]
    assert names == [
        motion.APPROACH_STEP_NAME,
        motion.APPROACH_HIGH_NAME,
        "A 위 (집게 열기)",
        "다음",
    ]
    high, lead = out.steps[1], out.steps[2]
    a = kin.tip(q_above)
    h = kin.tip(high.joints)
    assert abs(h[0] - a[0]) < 1 and abs(h[1] - a[1]) < 1  # A 바로 위
    assert h[2] >= sb.PASS_OVER_MM
    # 높이 지나는 길: 가장 낮은 손가락 끝까지 바닥 위 (실행 직전 검사도 같은 손끝 함수, F2)
    assert high.guard_tip is ap.low_tip is not None
    pts = motion.path_tips(ap.low_tip, ap.from_q, high.joints[:5])
    assert min(p[2] for p in pts) >= sb.PASS_OVER_MM
    assert high.guard_area == ap.area and high.guard_floor_mm == ap.floor_mm
    assert high.joints[motion.GRIPPER] == OPEN  # 지나는 동안 집게 그대로
    # 내려오는 걸음: 바닥 대신 A 위 수직 통로로 본다
    assert lead.spot_xy == pytest.approx((a[0], a[1]))
    assert lead.guard_floor_mm is None and lead.guard_area == ap.area
    assert motion.step_guard(kin.tip, ap.area)(high.joints[:5], q_above, lead.spot_xy) == ""
    assert "바로 출발" in out.notes[0]


def test_finger_low_tip_sees_the_lower_finger_of_a_tilted_gripper(kin):
    """Codex 12/13 F2: 닫히는 축이 기울면 한쪽 손가락이 가운데보다 낮다 — 그만큼 깎아 본다."""
    low = motion.finger_low_tip(kin.tip, kin.frame)
    reach = motion.OPEN_GAP_MM / 2 + motion.FINGER_THICK_MM
    for q in (FOLD_Q[:5], _above()):
        drop = float(kin.tip(q)[2] - low(q)[2])
        tilt = abs(float(kin.frame(q)[2, 1]))  # 닫히는 축 = 집게 y
        assert drop == pytest.approx(tilt * reach)
        assert 0.0 <= drop <= reach


def test_join_refuses_when_it_cannot_go_high_enough_so_the_brain_unfolds_as_before(kin):
    """지나는 바닥까지 못 올라가면 StartOutsideArea — 두뇌가 예전처럼 대기 자세로 편다."""
    q_above = _above()
    ap = sb.fold_approach(kin.tip, FOLD_Q, ARM, 25.0, kin.limits)
    high = motion.Approach(ap.steps, ap.from_q, ap.area, 400.0, ap.start_tip, ap.grip, ap.limits)
    with pytest.raises(motion.StartOutsideArea) as e:
        motion.join_approach(kin.tip, _plan_to(q_above), high)
    assert "접힌 자세에서 바로 A 위로" in str(e.value)
    assert e.value.tip_mm == ap.start_tip


def test_join_checks_neighbour_pieces_on_the_way_down(kin):
    """첫 걸음에 옆 물체 검사가 있으면 A 위로 내려오는 길에도 그대로 본다."""
    q_above = _above()
    ap = sb.fold_approach(kin.tip, FOLD_Q, ARM, 25.0, kin.limits)
    wall = motion.Obstacle(((150.0, 300.0), (250.0, 300.0), (250.0, 500.0), (150.0, 500.0)), 300.0)
    plan = _plan_to(q_above, guard_clear=((wall,), 20.0, None, True, None))
    with pytest.raises(motion.StartOutsideArea):
        motion.join_approach(kin.tip, plan, ap)


def _world(*more):
    objs = [ObjectInfo("P", "soma_v", 0.9, (135.0, 285.0, 12.5), 90.0, None), *more]
    slots = {"D": Slot("D", "storage", (215.0, 365.0, 0.0), (50.0, 50.0), None)}
    robots = {a: RobotState("IDLE", True, None) for a in ("follower_1", "follower_2")}
    return WorldState("t", 0.0, objs, slots, robots, [], SafetyState(False, False), True)


def _skill():
    return pk.PickPlaceSkill(
        {ARM: MockJointArm(FOLD_Q, release_on_open=True)},
        {ARM: pk.DEFAULT_SETUPS[ARM]},
        posture=pk.canonical_posture,
    )


@pytest.mark.slow
def test_pick_place_from_the_folded_pose_plans_straight_to_the_piece():
    """실제 IK: 접힌 팔로 옮기기 — 예전에는 출발 범위 밖 (OUT_OF_REACH → 대기 자세로 펴기) 이었다.
    이제 움직이기 전에 접힌 자리 → 높이 지나기 → A 위 → 집기 → 놓기 계획 전체가 선다."""
    w = _world()
    sk = _skill()
    choice, why = sk.choose(PlanStep("pick_place", "P", "D"), w, w.objects[0])
    assert choice is not None, why
    names = [s.name for s in choice.plan.steps]
    assert names[:3] == [motion.APPROACH_STEP_NAME, motion.APPROACH_HIGH_NAME, "A 위 (집게 열기)"]
    assert "바로 출발" in choice.notes[0]
    # 실행해도 (가짜 팔) 걸음마다 직전 검사를 지나 끝까지 간다
    r = sk.execute(PlanStep("pick_place", "P", "D"), w)
    assert r.observations.get("run_status") == "DONE", r.observations


@pytest.mark.slow
def test_a_tall_piece_elsewhere_on_the_mat_does_not_force_unfolding():
    """12/12 Codex 가 보던 상황: 매트 먼 곳에 두 층 조각 (50mm) 이 있어도 바로 간다.

    예전 기준 (가장 높은 물체 + 2.5 = 52.5mm 를 길 전체에) 은 A 위 (50mm) 에서 걸려 늘 폈다.
    이제는 높이 지나고 A 위 통로에서만 내려오므로 다른 조각 높이와 상관없다."""
    far = ObjectInfo("O", "soma_t", 0.9, (460.0, 290.0, 25.0), 0.0, None)
    w = _world(far)
    choice, why = _skill().choose(PlanStep("pick_place", "P", "D"), w, w.objects[0])
    assert choice is not None, why
    assert "start_outside" not in why
    assert choice.plan.steps[1].name == motion.APPROACH_HIGH_NAME


def test_stopped_mid_way_outside_the_start_area_goes_the_same_way_again(kin):
    """Codex 12/13 F3: 높이 지나다 손 때문에 선 자리 (출발 범위 밖, 접힌 자리도 아님) 에서도
    그 자리에서 들기 → 높이 지나기 → 내려오기로 다시 출발한다. 출발 범위 안이면 예전 그대로."""
    # 12/14 확인 범위를 넓혀 높이 지나는 길 가운데가 범위 안이 됨 → 예전 (12/13) 범위로 '범위 밖에서
    # 선 팔' 을 만든다 (fold_approach 는 넘겨받은 범위만 본다)
    area = ((95.0, 255.0), (260.0, 375.0))
    ap = sb.fold_approach(kin.tip, FOLD_Q, ARM, 25.0, kin.limits, frame=kin.frame)
    out = motion.join_approach(kin.tip, _plan_to(_above()), ap)
    hi = out.steps[1].joints[:5]
    mid = [(a + b) / 2 for a, b in zip(ap.from_q, hi, strict=True)]  # 높이 지나는 길 가운데쯤
    p = kin.tip(mid)
    assert not sb.folded(kin.tip, mid, ARM)
    assert not motion.inside(area, p[0], p[1], motion.AREA_MARGIN_MM)  # 출발 범위 밖
    q_mid = [*mid, OPEN]
    assert sb.fold_approach(kin.tip, q_mid, ARM, 25.0, kin.limits) is None  # 범위를 모르면 예전대로
    again = sb.fold_approach(
        kin.tip, q_mid, ARM, 25.0, kin.limits, frame=kin.frame, start_area=area
    )
    assert again is not None
    out2 = motion.join_approach(kin.tip, _plan_to(_above()), again)
    assert out2.steps[0].name in (motion.APPROACH_STEP_NAME, motion.APPROACH_HIGH_NAME)
    # 출발 범위 안 (A 위) 에서는 앞부분을 붙이지 않는다
    assert (
        sb.fold_approach(kin.tip, [*_above(), OPEN], ARM, 25.0, kin.limits, start_area=area) is None
    )


def test_restart_range_has_the_same_margin_as_the_pass_over_check(monkeypatch):
    """Codex 12/13 F3 (재검토): 높이 지나는 길은 fold_envelope ± AREA_MARGIN_MM 까지 지나도 된다.
    거기서 손 때문에 서면 다시 출발할 때도 같은 여유로 받아 준다 (여유 밖이면 예전대로 None)."""
    env = sb.envelope(ARM)
    wide = sb.fold_envelope(ARM, env)
    area = pk.DEFAULT_SETUPS[ARM].area
    monkeypatch.setattr(sb, "fold_up", lambda *a, **k: None)  # 이미 충분히 높다
    (x0, _x1), (y0, y1) = wide
    ym = (y0 + y1) / 2
    q = [0.0] * 5 + [OPEN]

    def at(dx):
        return lambda _q: np.array([x0 - dx, ym, 120.0])

    for dx in (motion.AREA_MARGIN_MM / 2, motion.AREA_MARGIN_MM + 10.0):
        assert not sb.folded(at(dx), q, ARM)
        assert not motion.inside(area, x0 - dx, ym, motion.AREA_MARGIN_MM)
    inner = sb.fold_approach(at(motion.AREA_MARGIN_MM / 2), q, ARM, 25.0, start_area=area)
    assert inner is not None and inner.steps == ()
    outer = sb.fold_approach(at(motion.AREA_MARGIN_MM + 10.0), q, ARM, 25.0, start_area=area)
    assert outer is None


@pytest.mark.slow
def test_pick_hold_uses_the_seen_top_height_for_the_pass_over_floor(monkeypatch):
    """Codex 12/13 F1: 조립 집기 (pick_hold) 는 본 가장 높은 물체 (seen_top_mm) 로 높이 지나는
    바닥을 잡는다. 집기 계획 전체의 기준 (obstacle_top_mm) 은 예전 그대로."""
    from tests.scenario import rig as rg

    seen: list[float] = []

    def spy(kin, arm_id, start, top, start_area=None):
        seen.append(top)
        raise motion.StartOutsideArea("시험: 여기서 멈춤", (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))

    monkeypatch.setattr(pk, "fold_approach", spy)
    sk = rg.Rig().handover()
    r = sk.pick_hold("follower_1", rg.storage_piece("S1", "soma_t"), seen_top_mm=90.0)
    assert seen == [90.0]
    assert r.failure_code == "OUT_OF_REACH" and "start_outside" in r.observations


@pytest.mark.slow
def test_pick_hold_checks_neighbour_pieces_on_the_way_down_when_given_others(monkeypatch):
    """Codex 12/13 F1 (재검토): 조립 집기가 본 다른 물체 (others) 를 받으면, 접힌 자리에서 바로
    갈 때 A 위 통로로 내려오는 길에서 빈 집게 손가락이 옆 물체에 닿는지 본다. 안 주면 예전대로."""
    from tests.scenario import rig as rg

    got: list = []
    real = motion.join_approach

    def spy(tip, plan, ap):
        got.append(plan.steps[0].guard_clear)
        return real(tip, plan, ap)

    monkeypatch.setattr(motion, "join_approach", spy)
    piece = rg.storage_piece("S1", "soma_t")
    other = rg.storage_piece("S2", "soma_p")
    r = rg.Rig().handover().pick_hold("follower_1", piece, seen_top_mm=50.0, others=[other])
    assert r.status == "SUCCESS", r.observations
    assert got and got[-1] is not None
    obs, reach, _held, leaving, _shape = got[-1]
    assert len(obs) == 1 and leaving is True
    assert reach == pytest.approx(motion.OPEN_GAP_MM / 2 + motion.FINGER_THICK_MM)
    got.clear()
    rg.Rig().handover().pick_hold("follower_1", piece, seen_top_mm=50.0)
    assert got and all(g is None for g in got)
