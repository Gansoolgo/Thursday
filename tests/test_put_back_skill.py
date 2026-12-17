"""F4 쥔 조각 되돌리기 — Skill (band_handover.place_back, 시나리오 표 B13).

실제 설정 · 실제 팔 계산 · 가짜 팔 (탐색 장치 tests/scenario/rig.py). 실제 로봇은 움직이지 않는다.
"""

import math
from dataclasses import replace

import pytest

from app.skills import band_handover as bh
from app.skills import motion
from app.skills import pick_place as pk
from tests.scenario import rig as rg

pytestmark = pytest.mark.slow  # 실제 IK 를 푼다


def _held(slot="S1", piece="soma_t", yaw=0.0):
    a = rg.storage_arm(slot)
    r = rg.Rig()
    r.set_start(a, "standby")
    sk = r.handover()
    got = r.pick_hold(a, rg.storage_piece(slot, piece, yaw), sk)
    assert got.status == "SUCCESS", got.observations
    return r, sk, a, got.observations["held"]


@pytest.mark.parametrize(("slot", "piece", "yaw"), [("S1", "soma_t", 0.0), ("S5", "soma_l", 90.0)])
def test_b13_place_back_reverses_the_pick_path_and_returns_empty(slot, piece, yaw):
    r, sk, a, held = _held(slot, piece, yaw)
    assert {"q_grasp", "q_above", "q_lift", "corners"} <= set(held)
    n = len(r.log.moves)
    res = sk.place_back(a, held, lambda: "")
    assert res.status == "SUCCESS", res.observations
    assert res.observations["released"] is True
    moves = [m.q for m in r.log.moves[n:]]
    s = pk.DEFAULT_SETUPS[a]
    # 집을 때 계산한 관절 그대로 내려가 연다 (IK 를 새로 풀지 않음)
    assert any(
        all(math.isclose(q[i], held["q_grasp"][i]) for i in range(5))
        and math.isclose(q[motion.GRIPPER], s.open_pct)
        for q in moves
    )
    assert any(all(math.isclose(q[i], held["q_above"][i]) for i in range(5)) for q in moves)
    # 대기 자리에 돌아와 빈 집게를 닫았다
    assert math.isclose(moves[-1][motion.GRIPPER], s.close_pct)
    assert r.check_basic() == []  # I2 바닥 · 상자 · I3 관절 범위


def test_b13_place_back_then_the_same_piece_can_be_picked_again():
    r, sk, a, held = _held()
    assert sk.place_back(a, held, lambda: "").status == "SUCCESS"
    again = r.pick_hold(a, rg.storage_piece("S1", "soma_t"), sk)
    assert again.status == "SUCCESS", again.observations


@pytest.mark.parametrize(
    "broken",
    [
        lambda h: {k: v for k, v in h.items() if k != "q_above"},  # 옛 기록: 집은 길 모름
        lambda h: None,
        lambda h: dict(h, q_grasp=[0.0] * 4),
        lambda h: dict(h, q_above=[400.0] * 5),  # 관절 범위 밖
    ],
)
def test_b13_place_back_refused_while_planning_does_not_move(broken):
    r, sk, a, held = _held()
    n = len(r.log.moves)
    res = sk.place_back(a, broken(held), lambda: "")
    assert res.status == "FAILED" and res.observations["stage"] == "plan"
    assert len(r.log.moves) == n  # 팔은 움직이지 않았다


def test_b13_place_back_with_an_open_gripper_is_refused_as_nothing_held():
    r, sk, a, held = _held()
    arm = r.arms[a]
    q = arm.read_joints()
    arm.joints = [*q[:5], pk.DEFAULT_SETUPS[a].open_pct + 5.0]
    n = len(r.log.moves)
    res = sk.place_back(a, held, lambda: "")
    assert res.status == "FAILED" and "쥔 조각 없음" in res.observations["reason"]
    assert len(r.log.moves) == n


def test_b13_place_back_stops_where_it_is_when_a_hand_comes():
    r, sk, a, held = _held()
    n = len(r.log.moves)
    res = sk.place_back(a, held, lambda: "로봇 구역에 손이 보임")
    assert res.failure_code == "ESTOP" and res.observations["hand_gone"]
    assert len(r.log.moves) == n  # 첫 명령 전에 멈춤
    assert not res.observations.get("released")


def test_plan_place_back_refuses_a_low_lift_pose():
    """들어 올린 자세에서 쥔 조각이 옮기는 높이보다 낮으면 계획에서 거절한다."""
    r, sk, a, held = _held()
    kin = pk.real_kinematics(a)
    low = motion.held_low(kin.tip, kin.frame, held["q_grasp"], held["corners"])
    s = pk.DEFAULT_SETUPS[a]
    settings = bh.load_settings()
    with pytest.raises(ValueError):
        bh.plan_place_back(
            kin.tip,
            r.arms[a].read_joints(),
            low,
            held["q_grasp"],  # 들어 올린 자세 대신 잡은 자세 (매트 높이)
            held["q_grasp"],
            held["q_grasp"],
            settings.wait_mm[a],
            settings.side_box(a, sk.band_x),
            s.area,
            s.open_pct,
            kin.limits,
            close_pct=s.close_pct,
        )


# ---------------- Codex 리뷰 (12/10 F4-2) 회귀: 옆 물체 ----------------
def test_b13_place_back_refuses_when_a_piece_now_overlaps_the_place():
    """칸 가운데에서 벗어나 원래 자리에 걸친 조각이 있으면 내려놓지 않는다 (팔 안 움직임)."""
    from app.core.types import ObjectInfo

    r, sk, a, held = _held("S1", "soma_t")
    s1 = rg.storage_piece("S1", "soma_z")
    near = ObjectInfo("soma_z_x", "soma_z", 0.9, (s1.pose_mm[0] + 30.0, *s1.pose_mm[1:]), 0.0, None)
    n = len(r.log.moves)
    res = sk.place_back(a, held, lambda: "", others=[near])
    assert res.status == "FAILED" and res.observations["stage"] == "plan"
    assert "옆 물체" in res.observations["reason"]
    assert len(r.log.moves) == n


def test_b13_place_back_allows_centered_neighbours():
    """옆 칸 가운데에 놓인, 뒤집어도 같은 모양인 조각은 막지 않는다."""
    r, sk, a, held = _held("S1", "soma_t")
    others = [rg.storage_piece("S2", "soma_t"), rg.storage_piece("S3", "soma_v")]
    res = sk.place_back(a, held, lambda: "", others=others)
    assert res.status == "SUCCESS", res.observations


# ---------------- Codex 재검토 1 (12/10) 회귀 ----------------
def test_b13_obstacles_do_not_trust_the_canonical_posture():
    """F4-2 재검토: 옆 물체는 기본 자세 약속 없이 — L · Z 는 거울 모양까지, P 는 넉넉한 네모."""
    r = rg.Rig()
    sk = r.handover()
    t = sk._obstacles([rg.storage_piece("S2", "soma_t")])
    z = sk._obstacles([rg.storage_piece("S2", "soma_z")])
    p = sk._obstacles([rg.storage_piece("S2", "soma_p")])
    assert len(t) == 4  # T 는 뒤집어도 같은 모양 — 칸 그대로
    assert len(z) == 12  # Z 는 기본 칸 4 + x 축 · y 축으로 뒤집은 칸 4 씩 (방향 매기는 법 모름)
    assert len({frozenset(o.poly for o in z[i : i + 4]) for i in (0, 4, 8)}) >= 2
    assert len(p) == 1 and p[0].poly == pk.unknown_box(rg.storage_piece("S2", "soma_p")).poly


def test_b13_place_back_does_not_open_when_the_arm_stopped_short():
    """F4-3 재검토: 명령은 SUCCESS 인데 팔이 덜 내려와 서면 집게를 열지 않고 쥔 채 멈춘다."""
    r, sk, a, held = _held()
    arm = sk.arms[a]
    real = arm.move_joints
    above = list(held["q_above"])

    def short(target, speed_pct=20, should_stop=None):
        st = real(target, speed_pct, should_stop)
        if st == "SUCCESS" and all(math.isclose(target[i], held["q_grasp"][i]) for i in range(5)):
            arm.joints = [*above, float(target[motion.GRIPPER])]  # 위에서 멈춤
        return st

    arm.move_joints = short
    s = pk.DEFAULT_SETUPS[a]
    n = len(r.log.moves)
    res = sk.place_back(a, held, lambda: "")
    assert res.status == "HOLD" and res.failure_code == "STATE_INVALID", res.observations
    assert "놓을 자리에 덜 옴" in res.observations["reason"]
    assert not res.observations.get("released")
    assert all(m.q[motion.GRIPPER] < s.open_pct for m in r.log.moves[n:])  # 열기 명령 없음


def _lagging(sk, a, held, change):
    """명령은 SUCCESS 인데 change(target) 가 준 관절로 서는 팔 (None 이면 그대로)."""
    arm = sk.arms[a]
    real = arm.move_joints

    def move(target, speed_pct=20, should_stop=None):
        st = real(target, speed_pct, should_stop)
        got = change(list(target))
        if st == "SUCCESS" and got is not None:
            arm.joints = got
        return st

    arm.move_joints = move


def test_b13_place_back_does_not_open_when_the_wrist_roll_is_off():
    """F4-3 재검토 2: 손끝은 왔어도 손목 돌림이 어긋나면 열지 않는다 (조각 방향)."""
    r, sk, a, held = _held()
    s = pk.DEFAULT_SETUPS[a]

    def turn(t):
        if all(math.isclose(t[i], held["q_grasp"][i]) for i in range(5)):
            return [*t[:4], t[4] + 30.0, t[5]]
        return None

    _lagging(sk, a, held, turn)
    n = len(r.log.moves)
    res = sk.place_back(a, held, lambda: "")
    assert res.status == "HOLD" and "손목 돌림" in res.observations["reason"], res.observations
    assert all(m.q[motion.GRIPPER] < s.open_pct for m in r.log.moves[n:])


def test_b13_a_half_open_gripper_is_not_recorded_as_released(monkeypatch):
    """F4 재검토 2 (새 지적): 덜 열린 집게 (NOT_RELEASED) 는 놓았다고 적지 않고 모름으로."""
    # 12/16 실물 연 값 (팔 1 21.3) 은 쥔 값 (15) 과 가까워 '열기 전보다 열렸지만 열기값엔 먼'
    # 집게를 만들 수 없다 — 판정 자체를 보려고 예전 연 값 40 으로 둔다
    a0 = rg.storage_arm("S1")
    monkeypatch.setitem(pk.DEFAULT_SETUPS, a0, replace(pk.DEFAULT_SETUPS[a0], open_pct=40.0))
    r, sk, a, held = _held()
    s = pk.DEFAULT_SETUPS[a]
    grip = float(sk.arms[a].read_joints()[motion.GRIPPER])

    def half(t):
        if math.isclose(t[motion.GRIPPER], s.open_pct):
            return [*t[:5], grip + motion.HOLD_MARGIN_PCT + 1.0]
        return None

    _lagging(sk, a, held, half)
    res = sk.place_back(a, held, lambda: "")
    assert res.status != "SUCCESS"
    assert res.observations.get("release_unknown") is True, res.observations
    assert not res.observations.get("released")
