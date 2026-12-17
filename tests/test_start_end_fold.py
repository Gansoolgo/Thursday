"""시작 · 끝 묶음 (12/11 결정 #4 · #7 · #8 · #13).

- 앱을 켜고 팔이 연결되면 묻지 않고 "팔을 접을게요" 하고 접는다 (start_fold)
- 일이 잘 끝나면 바로 접는다 (rest_fold_s 0). 실패로 끝나면 그 자리
- 사람 구역 · 건넴 띠 · 다른 팔 쪽에 있어도 그 자리에서 들어 돌아온다 (fold_anywhere)
- 정면 카메라 보정이 분명히 틀어졌으면 팔을 막는다 (calib_block_mm)

가짜 팔 · 실제 FK 로만 본다. 실제 로봇은 움직이지 않는다.
"""

import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from app.core import app_control as ac
from app.core import brain as br
from app.core import config_v2 as cv
from app.core.types import SkillResult
from app.hw import hub as hb
from app.hw import robot as rb
from app.hw.mock_arm import MockSO101Arm
from app.hw.mock_camera import MockCamera
from app.skills import motion
from app.skills import pick_place as pk
from app.skills import standby as sb
from tests.test_ready_unfold import GIVE, SkillWorld, hear
from tests.test_standby_v2 import Clock

REPO = cv.load()
SLOT = {"follower_1": "follower_a", "follower_2": "follower_b"}
BOTH = tuple(SLOT)
# 관절 5개 + 집게. 손끝은 test_poses_are_where_they_say 가 확인한다
USER_1 = [-20.0, 50.5, -26.3, 12.7, 0.0, 5.0]  # (150, 100, 40) 사람 구역
BAND_1 = [-23.9, 26.6, -10.2, 49.6, 0.0, 5.0]  # (150, 190, 40) 건넴 띠
OVER_1 = [-69.4, 32.5, -14.8, 30.4, 0.0, 5.0]  # (380, 330, 60) 팔 2 쪽
USER_2 = [13.8, 45.7, -24.9, 21.7, 0.0, 5.0]  # (450, 100, 40)
BAND_2 = [17.2, 23.5, -8.7, 56.0, 0.0, 5.0]  # (450, 190, 40)
OVER_2 = [65.6, 26.9, -12.8, 41.3, 0.0, 5.0]  # (220, 330, 60) 팔 1 쪽
FAR = {"follower_1": (USER_1, BAND_1, OVER_1), "follower_2": (USER_2, BAND_2, OVER_2)}
HAND = {"u": 1, "v": 1, "depth_mm": None}


def tip(arm_id, q):
    return np.asarray(pk.real_kinematics(arm_id).tip(q)[:3], float)


def fold_q(arm_id):
    return [*REPO.fold_joints(arm_id), 5.0]


def standby_q(arm_id):
    k = pk.real_kinematics(arm_id)
    return [*motion.reach_pose(k.tip, [0, 0, 0, 90, 0, 5], REPO.standby_mm(arm_id))[:5], 5.0]


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def said():
    return []


@pytest.fixture
def make(tmp_path, clock, said):
    """make({팔: 관절}, **설정) → (두뇌, 장치 묶음, 가짜 작업대). 끝나면 닫는다."""
    hubs = []

    def build(joints, *, step_s=0.0, slots=BOTH, **over):
        port = {"follower_1": "P1", "follower_2": "P2"}
        owner = {v: k for k, v in port.items()}
        hub = hb.Hub(
            arm_factory=lambda p, role, arm_id: MockSO101Arm(
                p, role, arm_id, joints=list(joints[owner[p]]), step_s=step_s
            ),
            cam_factory=lambda src: MockCamera(),
            find_ports=lambda: [rb.PortInfo(port[a], "가짜") for a in slots],
            devices={
                "robots": {SLOT[a]: {"port": port[a], "id": a} for a in slots},
                "cameras": {},
            },
            names_path=tmp_path / "names.yaml",
            pairs_path=tmp_path / "pairs.yaml",
            arm_hz=100.0,
            temp_s=0.05,
        )
        hubs.append(hub)
        cfg = {
            "standby": {a: list(REPO.standby_mm(a)) for a in BOTH},
            "fold": {a: list(REPO.fold_joints(a)) for a in BOTH},
            "confirm_commands": False,
            "rest_fold_s": 0,
            "start_fold": True,
            "fold_anywhere": True,
            "calib_block_mm": 10,
            **over,
        }
        world = SkillWorld()
        b = br.Brain(
            hub,
            world.parts(),
            config=cv.from_dict(cfg),
            speak=said.append,
            clock=clock,
            spawn=lambda fn: fn(),
        )
        b.judge_hands = lambda hands: [dict(HUMAN_FAR) for _ in hands]
        b.moving_arms = set  # 막 출발한 팔은 두뇌가 따로 안다 (_starting_arms)
        b.eyes([], t=clock.t)
        # 시작한 접기 · 대기를 적는다 (가짜 팔은 빨라서 b.job 이 곧 빈다)
        b.started, start = [], b._job_started

        def note(p, *a):
            start(p, *a)
            if a[2] == "STARTED":  # 시작 직전에 막힌 것 (BLOCKED) 은 적지 않는다
                b.started.append(p.get("fold") or p.get("standby"))

        b._job_started = note
        return b, hub, world

    yield build
    for h in hubs:
        h.close()


def view(x, y, zone="robot", arm="follower_1"):
    return {"x_mm": float(x), "y_mm": float(y), "zone": zone, "arm": arm, "handover_arm": None}


HUMAN_FAR = view(20, 20, "human")


def connect(b):
    b.run_app(ac.AppCommand("connect_all"))  # 리더 팔 · 카메라는 설정에 없어 전체 결과는 실패
    assert b.hub.skill_arms()


def see(b, clock, *views, dt=0.1, tick=True):
    """dt 뒤 손 감지 한 번 (views: 손마다 매트 위 자리 · 구역) 과 두뇌 한 바퀴."""
    clock.t += dt
    b.judge_hands = lambda hands: [dict(v) for v in views]
    b.eyes([HAND] * len(views), t=clock.t)
    b.beat()  # 화면이 열려 있다
    if tick:
        b.tick()


def settle(b, hub, clock):
    """돌고 있는 작업이 끝날 때까지 기다리고 거둔다."""
    end = time.time() + 20
    while time.time() < end and hub.busy():
        time.sleep(0.005)
    assert not hub.busy()
    see(b, clock)


def wait_for(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end and not cond():
        time.sleep(0.003)
    return cond()


def at(hub, arm_id):
    return tip(arm_id, hub.arms[SLOT[arm_id]].read_joints())


def count_moves(hub, arm_id):
    """그 팔에 보낸 이동 명령을 적는 목록."""
    arm, sent = hub.arms[SLOT[arm_id]], []
    for name in ("move_joints", "send_joints"):
        real = getattr(arm, name)
        setattr(arm, name, lambda *a, _r=real, **kw: (sent.append(a), _r(*a, **kw))[1])
    return sent


def assert_folded(hub, *arm_ids):
    for a in arm_ids:
        np.testing.assert_allclose(at(hub, a), tip(a, fold_q(a)), atol=2.0)


def both(q1=None, q2=None):
    return {"follower_1": q1 or fold_q("follower_1"), "follower_2": q2 or fold_q("follower_2")}


# ---------------- 설정 ----------------
def test_config_values():
    off = cv.from_dict(None)
    assert (off.start_fold, off.fold_anywhere, off.calib_block_mm) == (False, False, None)
    assert REPO.start_fold and REPO.fold_anywhere and REPO.rest_fold_s == 0  # 저장소 값은 켬
    assert REPO.calib_block_mm == 10
    for bad in ({"start_fold": "네"}, {"fold_anywhere": 1}, {"calib_block_mm": 4}):
        with pytest.raises(ValueError, match=next(iter(bad))):
            cv.from_dict(bad)


def test_poses_are_where_they_say():
    for a, (user, band, over) in FAR.items():
        assert tip(a, user)[1] < 110 < tip(a, band)[1] < 230  # 사람 구역 · 건넴 띠
        assert sb.crosses_split(a, [tip(a, over)]) and not sb.crosses_split(a, [tip(a, band)])


# ---------------- 켜면 묻지 않고 접기 (#7) ----------------
def test_start_folds_both_arms_together_without_asking(make, clock, said):
    b, hub, _ = make(both(standby_q("follower_1"), standby_q("follower_2")))
    connect(b)
    assert b.question is None and not hub.busy()
    see(b, clock)  # 말하기
    see(b, clock)  # 다 말한 뒤 출발
    assert said[-1] == br.FOLD_SAY and b.started == [BOTH]
    settle(b, hub, clock)
    assert_folded(hub, *BOTH)
    assert b.question is None and b.fold_todo is None
    n = len(said)
    for _ in range(5):
        see(b, clock, dt=5)
    assert not hub.busy() and [s for s in said[n:] if s == br.FOLD_SAY] == []  # 한 번만


# ---------------- Pico 초록 버튼으로 다시 켜면 반쯤 닫힌 집게도 접기 (12/17 결정) ----------------
HALF_GRIP = 12.0  # 빈 집게 닫힘 5 · 열림 21~23 사이 — 쥔 것이 있을 수 있어 보이는 값


def half_open(arm_id):
    return [*standby_q(arm_id)[:5], HALF_GRIP]


def test_a_half_closed_gripper_is_not_folded_on_a_plain_start(make, clock, said):
    b, hub, _ = make(both(half_open("follower_1"), half_open("follower_2")))
    connect(b)
    for _ in range(3):
        see(b, clock)
    assert br.FOLD_SAY not in said and not hub.busy() and b.started == []
    assert any("쥐고 있는 것 같아 접지 않았어요" in s for s in said)


def test_after_a_pico_restart_half_closed_grippers_are_folded(make, clock, said):
    b, hub, _ = make(both(half_open("follower_1"), half_open("follower_2")))
    b.pico_restarted = True
    connect(b)
    see(b, clock)  # 말하기
    see(b, clock)  # 다 말한 뒤 출발
    assert said[-1] == br.FOLD_SAY and b.started == [BOTH]
    settle(b, hub, clock)
    assert_folded(hub, *BOTH)
    assert b.fold_todo is None


def test_after_a_pico_restart_an_arm_marked_holding_is_still_not_folded(make, clock, said):
    b, hub, _ = make(both(half_open("follower_1"), half_open("follower_2")))
    b.pico_restarted = True
    connect(b)
    motion.note_grip(hub.skill_arms()["follower_1"], motion.GRIP_HELD)
    see(b, clock)
    see(b, clock)
    assert b.started == [("follower_2",)]  # 쥠으로 적힌 팔 1 은 그대로


def test_after_a_pico_restart_the_fold_resumed_after_a_hand_still_folds_half_closed(
    make, clock, said
):
    b, hub, _ = make(both(half_open("follower_1"), half_open("follower_2")))
    b.pico_restarted = True
    connect(b)
    near_1 = view(120, 320, arm="follower_1")
    see(b, clock, near_1)
    see(b, clock, near_1)
    assert b.started == [("follower_2",)]
    assert wait_for(lambda: not hub.busy())
    see(b, clock, near_1)
    assert b.fold_todo["arms"] == {"follower_1"} and b.fold_todo.get("grip_ok")
    for _ in range(3):
        see(b, clock, dt=2)
    settle(b, hub, clock)
    assert_folded(hub, *BOTH)


def test_pico_restart_mark_is_read_once_and_only_when_fresh(tmp_path, monkeypatch):
    from app.ui.v2 import runtime

    mark = tmp_path / "logs" / "pico_restart.mark"
    assert runtime.took_pico_restart(mark) is False  # 표시 없음
    runtime.mark_pico_restart(mark)
    assert runtime.took_pico_restart(mark) is True
    assert not mark.exists() and runtime.took_pico_restart(mark) is False  # 한 번만
    mark.write_text(f"{time.time() - runtime.PICO_RESTART_MAX_S - 5:.3f}", encoding="utf-8")
    assert runtime.took_pico_restart(mark) is False and not mark.exists()  # 오래된 표시
    mark.write_text("깨진 값", encoding="utf-8")
    assert runtime.took_pico_restart(mark) is False and not mark.exists()


def test_start_with_folded_arms_does_nothing(make, clock, said):
    b, hub, _ = make(both())
    connect(b)
    for _ in range(3):
        see(b, clock, dt=2)
    assert br.FOLD_SAY not in said and not hub.busy() and b.fold_todo is None


def test_start_fold_off_keeps_the_old_question(make, clock, said):
    b, hub, _ = make(both(USER_1), start_fold=False)
    connect(b)
    see(b, clock)
    assert br.FOLD_SAY not in said and b.fold_todo is None and not hub.busy()
    assert b.question is not None and b.question["standby"] == ("follower_1",)


def test_reconnecting_an_arm_does_not_fold_again(make, clock, said):
    b, hub, _ = make(both(standby_q("follower_1")))
    connect(b)
    for _ in range(2):
        see(b, clock)
    settle(b, hub, clock)
    # 다시 연결하면 새 가짜 팔이 준비 자세로 생긴다
    assert b.run_app(ac.AppCommand("connect_arm", target="follower_a")).ok
    said.clear()
    for _ in range(3):
        see(b, clock)
    assert br.FOLD_SAY not in said and not hub.busy()


def test_start_fold_goes_with_a_hand_elsewhere_but_waits_for_a_near_one(make, clock, said):
    """손이 보여도 출발하지만 그 팔 가까이 손이면 그 팔만 기다린다."""
    b, hub, _ = make(both(standby_q("follower_1"), standby_q("follower_2")))
    connect(b)
    near_1 = view(120, 320, arm="follower_1")
    see(b, clock, near_1)
    see(b, clock, near_1)
    assert b.started == [("follower_2",)]  # 팔 2 는 간다
    assert wait_for(lambda: not hub.busy())
    see(b, clock, near_1)
    assert_folded(hub, "follower_2")
    assert b.fold_todo["arms"] == {"follower_1"}
    for _ in range(4):
        see(b, clock, near_1, dt=2)
    assert not hub.busy()  # 손이 있는 동안 팔 1 은 안 움직인다
    for _ in range(3):
        see(b, clock, dt=2)
    settle(b, hub, clock)
    assert_folded(hub, *BOTH)


def test_human_zone_hand_does_not_hold_the_start_fold(make, clock, said):
    b, hub, _ = make(both(standby_q("follower_1")))
    connect(b)
    see(b, clock, HUMAN_FAR)
    see(b, clock, HUMAN_FAR)
    assert b.started
    settle(b, hub, clock)
    assert_folded(hub, "follower_1")


def test_start_fold_needs_hand_detection_and_the_table(make, clock, said):
    b, hub, world = make(both(standby_q("follower_1")))
    good, world.ws = world.ws, None
    connect(b)
    for _ in range(3):
        see(b, clock, dt=1)
    assert br.FOLD_SAY not in said and not hub.busy() and b.fold_todo is not None
    world.ws = good
    clock.t += 30  # 손 감지가 끊김
    b.tick()
    assert br.FOLD_SAY not in said and not hub.busy()
    see(b, clock)
    see(b, clock)
    assert said[-1] == br.FOLD_SAY and b.started
    settle(b, hub, clock)


def test_stop_after_connecting_cancels_the_start_fold(make, clock, said):
    b, hub, _ = make(both(standby_q("follower_1")))
    connect(b)
    hub.stop_all()
    assert hub.release_all().ok
    for _ in range(3):
        see(b, clock, dt=2)
    assert br.FOLD_SAY not in said and not hub.busy() and b.fold_todo is None


def test_closing_and_torque_off_cancel_the_start_fold(make, clock, said):
    b, hub, _ = make(both(standby_q("follower_1")))
    connect(b)
    assert hub.set_torque("follower_a", False, confirmed=True).ok
    see(b, clock)
    assert b.fold_todo is None and br.FOLD_SAY not in said
    b2, hub2, _ = make(both(standby_q("follower_1")))
    connect(b2)
    b2.begin_close()
    see(b2, clock)
    assert br.FOLD_SAY not in said and not hub2.busy()


def test_a_command_right_after_start_goes_first(make, clock, said):
    """접기 전에 일을 시키면 그 일부터 한다 (잘 끝나면 어차피 접는다)."""
    b, hub, world = make(both(standby_q("follower_1"), standby_q("follower_2")))
    connect(b)
    hear(b, clock, GIVE)
    assert b.fold_todo is None
    settle(b, hub, clock)
    assert len(world.calls) == 1


def test_the_fold_waits_until_the_words_are_spoken(make, clock, said):
    class Voice:
        busy = True

        def mouth_busy(self):
            return self.busy

    b, hub, _ = make(both(standby_q("follower_1")))
    b.voice = Voice()
    connect(b)
    for _ in range(3):
        see(b, clock)
    assert said[-1] == br.FOLD_SAY and not hub.busy()
    b.voice.busy = False
    see(b, clock)
    assert b.started
    settle(b, hub, clock)
    assert_folded(hub, "follower_1")


# ---------------- 끝나면 바로 접기 (#13) ----------------
def test_a_finished_job_folds_right_away(make, clock, said):
    b, hub, _ = make(both(standby_q("follower_1"), standby_q("follower_2")), start_fold=False)
    connect(b)
    hear(b, clock, GIVE)
    settle(b, hub, clock)
    for _ in range(2):
        see(b, clock)
    assert br.FOLD_SAY in said
    settle(b, hub, clock)
    assert_folded(hub, *BOTH)


def test_a_failed_job_stays_where_it_is(make, clock, said):
    b, hub, _ = make(both(standby_q("follower_1")), start_fold=False)
    connect(b)

    def fail(steps, ws, arms, cancelled):
        t = time.time()
        return [SkillResult("FAILED", "GRASP_FAILED", {"reason": "놓침"}, t, t)]

    b.parts = b.parts.__class__(**{**b.parts.__dict__, "run_steps": fail})
    hear(b, clock, GIVE)
    settle(b, hub, clock)
    for _ in range(5):
        see(b, clock, dt=5)
    assert br.FOLD_SAY not in said and not hub.busy()
    np.testing.assert_allclose(at(hub, "follower_1"), REPO.standby_mm("follower_1"), atol=2.0)


def test_the_end_fold_waits_while_a_hand_is_seen(make, clock, said):
    b, hub, _ = make(both(standby_q("follower_1")), start_fold=False)
    connect(b)
    hear(b, clock, GIVE)
    near_2 = view(480, 320, arm="follower_2")  # 끝난 뒤 접기는 어느 팔 가까이든 손이면 기다린다
    assert wait_for(lambda: not hub.busy())
    for _ in range(4):
        see(b, clock, near_2, dt=2)
    assert br.FOLD_SAY not in said and not hub.busy()
    see(b, clock)
    see(b, clock)
    assert said[-1] == br.FOLD_SAY
    settle(b, hub, clock)
    assert_folded(hub, "follower_1")


# ---------------- 손 때문에 멈추면 이어 접기 (결정 3-2) ----------------
def test_a_fold_stopped_by_a_hand_goes_on_after_it_leaves(make, clock, said):
    """같이 접던 두 팔: 손 가까운 팔이 서면 같이 서고, 손이 비키면 둘 다 풀려 이어 접는다."""
    b, hub, _ = make(both(standby_q("follower_1"), standby_q("follower_2")), step_s=0.004)
    connect(b)
    see(b, clock)
    see(b, clock)
    b.moving_arms = lambda: set(BOTH)
    clock.t += br.HAND_START_S + 0.1
    before = at(hub, "follower_1")
    assert wait_for(lambda: np.linalg.norm(at(hub, "follower_1") - before) > 5)
    near_1 = view(120, 320, arm="follower_1")
    see(b, clock, near_1, tick=False)
    assert wait_for(lambda: not hub.busy())
    assert "follower_1" in hub.arm_stops and "follower_2" in hub.arm_stops
    see(b, clock, near_1)
    assert "이어 접을게요" in said[-1] and b.fold_todo["arms"] == set(BOTH)
    for _ in range(3):
        see(b, clock, near_1, dt=2)
    assert not hub.busy() and hub.arm_stops  # 손이 있는 동안은 그대로
    for _ in range(b.release_frames + 1):
        see(b, clock)
    assert not hub.arm_stops  # 둘 다 풀림
    for _ in range(3):
        see(b, clock, dt=2)
    assert br.FOLD_AGAIN_SAY in said
    settle(b, hub, clock)
    assert_folded(hub, *BOTH)


def test_a_companion_that_cannot_be_stopped_stops_everything(make, clock, said, monkeypatch):
    """따라 멈춘 팔에 정지를 적다가 정지 명령이 실패하면 모두 정지로 올리고 멀티탭을 말한다."""
    b, hub, _ = make(both(standby_q("follower_1"), standby_q("follower_2")))
    connect(b)
    second = threading.Event()

    def fake(arm, arm_id, *a, **kw):
        t = time.time()
        if arm_id == "follower_1":
            obs = {"arm": arm_id, "run_status": "ESTOP", "run_message": "부하 90%"}
            second.set()
            return SkillResult("HOLD", "ESTOP", obs, t, t)
        second.wait(5)
        hub.arms["follower_b"].stop = lambda: False
        obs = {"arm": arm_id, "run_status": "ESTOP", "run_message": br.HALT_WORDS}
        return SkillResult("HOLD", "ESTOP", obs, t, t)

    monkeypatch.setattr(sb, "go_fold", fake)
    see(b, clock)
    see(b, clock)
    settle(b, hub, clock)
    assert hub.estop and "멀티탭" in said[-1]
    for _ in range(4):
        see(b, clock, dt=2)
    assert b.fold_todo is None and not hub.busy()


def test_motor_trouble_is_not_continued(make, clock, said, monkeypatch):
    """손이 아니라 부하 · 온도로 선 접기는 손이 없어도 저절로 이어 하지 않는다."""
    b, hub, _ = make(both(standby_q("follower_1"), standby_q("follower_2")))
    connect(b)
    calls = []

    def fake(arm, arm_id, *a, **kw):
        calls.append(arm_id)
        t = time.time()
        obs = {"arm": arm_id, "run_status": "ESTOP", "run_message": "부하 90%"}
        return SkillResult("HOLD", "ESTOP", obs, t, t)

    monkeypatch.setattr(sb, "go_fold", fake)
    see(b, clock)
    see(b, clock)
    settle(b, hub, clock)
    for _ in range(6):
        see(b, clock, dt=3)
    assert sorted(calls) == sorted(BOTH) and b.fold_todo is None and not hub.busy()


def test_a_stop_button_ends_the_continued_fold(make, clock, said):
    b, hub, _ = make(both(standby_q("follower_1")), step_s=0.004)
    connect(b)
    see(b, clock)
    see(b, clock)
    b.moving_arms = lambda: {"follower_1"}
    clock.t += br.HAND_START_S + 0.1
    see(b, clock, view(120, 320), tick=False)
    assert wait_for(lambda: not hub.busy())
    see(b, clock, view(120, 320))
    assert b.fold_todo is not None
    b.stop()
    hub.release_all()
    here = at(hub, "follower_1")
    for _ in range(6):
        see(b, clock, dt=2)
    assert b.fold_todo is None and not hub.busy()
    np.testing.assert_allclose(at(hub, "follower_1"), here, atol=0.1)


def test_the_continued_fold_gives_up_after_a_few_times(make, clock):
    b, _, _ = make(both())
    job = {
        "p": {"fold": ("follower_1",), "rest": True, "tries": br.RESUME_MAX},
        "gen": b.gen,
        "seq": b._stop_seq(),
        "m": {"out": []},
    }
    assert b._keep_fold(job, ["ESTOP"]) is False and b.fold_todo is None
    job["p"]["tries"] = br.RESUME_MAX - 1
    assert b._keep_fold(job, ["ESTOP"]) is True and b.fold_todo["tries"] == br.RESUME_MAX
    b.fold_todo = None
    job["p"] = {"fold": ("follower_1",)}  # 사람이 시킨 접기는 이어 가기 (resume) 가 맡는다
    assert b._keep_fold(job, ["ESTOP"]) is False


def test_a_told_fold_stopped_by_a_hand_resumes_both_arms(make, clock, said):
    """말로 시킨 접기도 손이 비키면 묻지 않고 두 팔 다 이어 접는다."""
    b, hub, world = make(
        both(standby_q("follower_1"), standby_q("follower_2")), step_s=0.004, start_fold=False
    )
    connect(b)
    hear(b, clock, "다 끝났어")
    assert b.started == [BOTH]
    b.moving_arms = lambda: set(BOTH)
    clock.t += br.HAND_START_S + 0.1
    near_2 = view(480, 320, arm="follower_2")
    see(b, clock, near_2, tick=False)
    assert wait_for(lambda: not hub.busy())
    see(b, clock, near_2)
    # 팔 1 은 출발 전이었으면 선 것이 아니라 안 간 것이라 멈춤 목록에 없을 수 있다
    assert "follower_2" in hub.arm_stops and b.resume["p"]["fold"] == BOTH
    for _ in range(b.release_frames + 1):
        see(b, clock)
    b.beat()
    world.ws = dict(world.ws, timestamp=clock.t + 1)  # 손이 비킨 뒤 찍은 작업대 화면
    for _ in range(4):
        see(b, clock, dt=1)
    settle(b, hub, clock)
    assert_folded(hub, *BOTH)
    assert b.question is None


# ---------------- 어디에 있든 돌아오기 (#8) ----------------
@pytest.mark.parametrize("arm_id", BOTH)
@pytest.mark.parametrize("i", range(3))
@pytest.mark.parametrize("kind", ["fold", "standby"])
def test_the_arm_lifts_first_then_comes_home(arm_id, i, kind):
    """그 자리에서 수직으로 들고 → 높은 곳으로 → 도착. 지금보다 더 사람 쪽으로 가지 않는다."""
    q, k = FAR[arm_id][i], pk.real_kinematics(arm_id)
    env = sb.envelope(arm_id)
    if kind == "fold":
        args = (REPO.fold_joints(arm_id), k.limits)
        plan_it, goal = sb.plan_fold, tip(arm_id, fold_q(arm_id))
    else:
        args = (REPO.standby_mm(arm_id), motion.CHECKED_AREA[arm_id], k.limits)
        plan_it, goal = sb.plan_standby, REPO.standby_mm(arm_id)
    kw = dict(env=env, arm_id=arm_id, obstacle_top_mm=25)
    if i != 2 or kind == "fold":
        with pytest.raises(ValueError):
            plan_it(k.tip, q, *args, **kw)  # 예전에는 거절 (사람이 옮겨야 했다)
    plan = plan_it(k.tip, q, *args, **kw, anywhere=True)
    p0, cur, high = tip(arm_id, q), q, False
    for s in plan.steps:
        pts = np.array([k.tip(m)[:3] for m in motion.path_qs(cur[:5], s.joints[:5])])
        assert pts[:, 1].min() >= p0[1] - 2 * motion.AREA_MARGIN_MM
        if not high:  # 높아지기 전에는 옆으로 가지 않는다
            assert np.abs(pts[:, :2] - p0[:2]).max() <= motion.CORRIDOR_MM / 2 + 1
            high = pts[-1][2] >= sb.path_floor(25)
        else:
            assert pts[:, 2].min() >= sb.path_floor(25) - 1
        assert s.joints[motion.GRIPPER] == q[motion.GRIPPER]  # 쥔 것을 놓지 않게 집게는 그대로
        cur = s.joints
    np.testing.assert_allclose(tip(arm_id, cur), goal, atol=2.0)


@pytest.mark.parametrize("arm_id", BOTH)
@pytest.mark.parametrize("i", range(3))
def test_start_fold_from_anywhere(make, clock, said, arm_id, i):
    """앱을 켰을 때 팔이 사람 구역 · 띠 · 다른 팔 쪽에 있어도 묻지 않고 접힌다."""
    b, hub, _ = make(both(**{f"q{arm_id[-1]}": FAR[arm_id][i]}))
    connect(b)
    see(b, clock)
    see(b, clock)
    assert said[-1] == br.FOLD_SAY and b.question is None and b.started
    settle(b, hub, clock)
    assert_folded(hub, *BOTH)
    assert not b.far_arms


def test_far_arm_comes_back_before_a_job(make, clock, said):
    """사람 구역에 있는 팔에 일을 시키면 먼저 들어서 준비 자세로 온 뒤 그 일을 한다."""
    b, hub, world = make(both(USER_1), start_fold=False, rest_fold_s=None)
    connect(b)
    b.question = None
    hear(b, clock, GIVE)
    settle(b, hub, clock)
    assert len(world.calls) == 2  # 범위 밖이라 멈춤 → 돌아온 뒤 다시
    np.testing.assert_allclose(world.calls[-1][1], REPO.standby_mm("follower_1"), atol=2.0)
    assert b.log.events()[-1]["res"] == "OK"


def test_crossed_arm_goes_alone_and_in_a_clear_order():
    """다른 팔 쪽에 넘어간 팔이 있으면 한 팔씩, 모두 제 쪽이면 같이."""
    far = {}
    for a, q in (("follower_1", OVER_1), ("follower_2", standby_q("follower_2"))):
        k = pk.real_kinematics(a)
        far[a] = sb.plan_fold(
            k.tip,
            q,
            REPO.fold_joints(a),
            k.limits,
            env=sb.envelope(a),
            arm_id=a,
            obstacle_top_mm=25,
            anywhere=True,
        )
    starts = {"follower_1": OVER_1, "follower_2": standby_q("follower_2")}
    try:
        order = sb.return_order(far, starts)
        assert sorted(g[0] for g in order) == sorted(BOTH) and all(len(g) == 1 for g in order)
    except ValueError as e:  # 어느 차례도 안 떨어지면 거절 — 같이 움직이지는 않는다
        assert "가까워집니다" in str(e)
    with pytest.raises(ValueError, match="follower_2 위치를 모릅니다"):
        only = {"follower_1": far["follower_1"]}
        sb.return_order(only, {"follower_1": OVER_1}, unknown={"follower_2"})
    same = {"follower_2": far["follower_2"]}
    assert sb.return_order(same, {"follower_2": starts["follower_2"]}, unknown={"follower_1"}) == [
        ("follower_2",)
    ]


def test_crossed_arm_does_not_move_when_the_other_arm_is_unknown(make, clock, said):
    """팔 1 이 팔 2 쪽에 넘어가 있는데 팔 2 가 연결돼 있지 않으면 움직이지 않고 부탁한다."""
    b, hub, _ = make(both(OVER_1), slots=("follower_1",))
    connect(b)
    sent = count_moves(hub, "follower_1")
    see(b, clock)
    see(b, clock)
    assert b.started == [("follower_1",)]  # 접으려고는 했다
    settle(b, hub, clock)
    assert "들어 준 뒤" in said[-1]
    assert not sent
    np.testing.assert_allclose(at(hub, "follower_1"), tip("follower_1", OVER_1), atol=0.1)


def test_no_way_home_asks_the_person_once(make, clock, said, monkeypatch):
    def none(*a, **kw):
        raise ValueError("길 없음")

    monkeypatch.setattr(sb, "plan_for", none)
    b, hub, _ = make(both(USER_1))
    connect(b)
    see(b, clock)
    see(b, clock)
    settle(b, hub, clock)
    assert any("팔 1을 혼자 옮길 수 없는 자리예요" in s for s in said)
    n = len(said)
    for _ in range(4):
        see(b, clock, dt=5)
    assert not hub.busy() and len(said) == n  # 되풀이해 조르지 않는다
    np.testing.assert_allclose(at(hub, "follower_1"), tip("follower_1", USER_1), atol=0.1)


def test_a_hand_beside_the_far_arm_stops_it(make, clock, said):
    """사람 구역 손은 보통 팔을 세우지 않지만, 사람 쪽에서 돌아오는 팔 바로 옆 손이면 세운다."""
    b, hub, _ = make(both(USER_1), step_s=0.004)
    connect(b)
    see(b, clock, HUMAN_FAR)  # 멀리 있는 사람 구역 손은 출발을 막지 않는다 (팔에서 150mm 밖)
    see(b, clock, HUMAN_FAR)
    assert hub.busy() and "follower_1" in b.far_arms
    b.moving_arms = lambda: {"follower_1"}
    clock.t += br.HAND_START_S + 0.1
    see(b, clock, HUMAN_FAR, tick=False)
    assert not hub.arm_stops and hub.busy()
    beside = view(190, 110, "human")
    see(b, clock, beside, tick=False)
    assert "follower_1" in hub.arm_stops
    assert wait_for(lambda: not hub.busy())
    for _ in range(b.release_frames + 2):
        see(b, clock, beside)
    assert "follower_1" in hub.arm_stops and not hub.busy()  # 손이 옆에 있는 동안 안 풀린다
    for _ in range(b.release_frames + 1):
        see(b, clock)
    for _ in range(3):
        see(b, clock, dt=2)
    settle(b, hub, clock)
    assert_folded(hub, "follower_1")


def test_a_hand_beside_the_far_arm_holds_the_start(make, clock, said):
    b, hub, _ = make(both(USER_1))
    connect(b)
    beside = view(190, 110, "human")
    for _ in range(4):
        see(b, clock, beside, dt=2)
    assert br.FOLD_SAY not in said and not hub.busy()


def test_human_zone_hand_is_still_safe_for_a_normal_job(make, clock):
    """돌아오는 팔이 아니면 사람 구역 손은 예전처럼 세우지 않는다 (D-20)."""
    b, _, _ = make(both())
    assert b._with_far([view(190, 110, "human")])[0]["zone"] == "human"


def test_hand_near_two_returning_arms_marks_both(make, clock):
    """돌아오는 두 팔 사이의 손은 먼저 본 팔 하나가 아니라 두 팔 다 세운다 (Codex R16 F5)."""
    b, _, _ = make(both())
    b.far_arms = {"follower_1": (230.0, 100.0), "follower_2": (370.0, 100.0)}
    marks = br._danger_marks(b._with_far([view(300, 105, "human")]))
    assert marks == {("robot", "follower_1"), ("robot", "follower_2")}
    # 이미 바꿔 적은 손도 팔이 늘면 다시 잰다
    b.far_arms = {"follower_1": (230.0, 100.0)}
    once = b._with_far([view(300, 105, "human")])
    assert br._danger_arms(once) == {"follower_1"}
    b.far_arms = {"follower_1": (230.0, 100.0), "follower_2": (370.0, 100.0)}
    assert br._danger_arms(b._with_far(once)) == {"follower_1", "follower_2"}


def test_hand_just_outside_the_border_still_stops_the_returning_arm(make, clock):
    """팔이 로봇 쪽으로 막 들어온 뒤에도 150mm 안의 사람 쪽 손이면 세운다 (F4)."""
    k = pk.real_kinematics("follower_1")
    q = [*motion.reach_pose(k.tip, BAND_1, (150, 240, 80))[:5], 5.0]
    b, _, _ = make(both(q))
    connect(b)
    assert not sb.on_user_side("follower_1", tip("follower_1", q))
    b.far_arms = {"follower_1": (150.0, 100.0)}
    assert br._danger_arms(b._with_far([view(150, 120, "band")])) == {"follower_1"}
    assert br._danger_arms(b._with_far([view(150, 60, "human")])) == set()


def test_hand_judged_while_the_arm_is_marked_is_not_lost(make, clock):
    """손 감지가 옛 기준으로 판단하는 사이 돌아오는 팔이 정해져도 그 손을 놓치지 않는다 (F3)."""
    b, _, _ = make(both(USER_1), start_fold=False)
    connect(b)
    judge = b._judge

    def slow(hands):
        views = judge(hands)
        b._mark_far(["follower_1"])
        return views

    b._judge = slow
    see(b, clock, view(190, 110, "human"), tick=False)
    assert b._known_danger() == {("robot", "follower_1")}


# ---------------- Codex R16 에서 나온 나머지 ----------------
def result(arm_id, code="ESTOP", **obs):
    t = time.time()
    return SkillResult("HOLD", code, {"arm": arm_id, **obs}, t, t)


@pytest.mark.parametrize(
    "r, kind",
    [
        (result("x", run_status="ESTOP", run_message=br.HALT_WORDS), "halt"),
        (result("x", halted=True), "halt"),
        (result("x", run_status="ESTOP", stop_cause="cancel"), "cancel"),
        (result("x", reason="시작 전에 정지됨"), "cancel"),
        (result("x", run_status="ESTOP", run_message="부하 90%"), "own"),
        (result("x", "STATE_INVALID", run_status="FAILED"), "own"),
        (result("x", halted=True, stop_failed=True), "own"),
    ],
)
def test_stop_kind(r, kind):
    assert br._stop_kind(r) == kind


@pytest.mark.parametrize("bad", [False, True])
def test_one_arm_with_motor_trouble_keeps_both_from_going_on(make, clock, bad):
    """한 팔이 손 때문에, 다른 팔이 부하 때문에 섰으면 아무 팔도 저절로 이어 접지 않는다 (F1)."""
    b, _, _ = make(both())
    by_hand = result("follower_1", run_status="ESTOP", stop_cause="cancel")
    other = {"run_message": "부하 90%"} if bad else {"run_message": br.HALT_WORDS, "halted": True}
    out = [by_hand, result("follower_2", run_status="ESTOP", **other)]
    job = {
        "p": {"fold": BOTH, "rest": True},
        "gen": b.gen,
        "seq": b._stop_seq(),
        "m": {"out": out},
        "asked": 0,
    }
    assert b._keep_fold(job, ["ESTOP", "ESTOP"]) is not bad
    job["p"] = {"fold": BOTH}  # 사람이 시킨 접기
    b._hand_hits = lambda _: {"follower_1": (True, clock.t)}
    assert b._keep_resume(job, ["ESTOP", "ESTOP"]) is not bad


def test_connecting_another_arm_does_not_revive_a_stopped_fold(make, clock):
    """■ 로 그만둔 켤 때 접기를, 그 뒤 다른 팔을 연결했다고 되살리지 않는다 (F2)."""
    b, hub, _ = make(both(standby_q("follower_1"), standby_q("follower_2")))
    connect(b)
    assert b.fold_todo["arms"] == set(BOTH)
    hub.stop_all()
    assert hub.release_all().ok
    b.fold_seen.discard("follower_2")  # 팔 2 는 지금 처음 연결됨
    assert b._todo_start_fold() == {"follower_2"}
    assert b.fold_todo["arms"] == {"follower_2"}


def test_only_the_elbow_over_the_border_counts_as_crossed(make):
    """손끝은 제 쪽인데 팔꿈치가 경계를 넘은 자세도 넘어간 팔이다 (F6)."""
    q = [75.6, 54.1, -66.4, -91.5, 0.0, 5.0]
    assert not sb.crosses_split("follower_2", [tip("follower_2", q)])
    assert sb.line_crosses("follower_2", q)
    b, _, _ = make(both(None, q))
    connect(b)
    assert b._crossing(["follower_2"]) and not b._crossing(["follower_1"])
    assert b._crossing(BOTH)


def test_an_arm_this_job_does_not_hold_counts_as_unknown(make):
    """잡지 않은 팔은 그사이 움직일 수 있다 — 넘어간 팔이 있으면 거절 (F8)."""
    b, _, _ = make(both(OVER_1))
    connect(b)
    k = pk.real_kinematics("follower_1")
    goal = REPO.fold_joints("follower_1")
    env = sb.envelope("follower_1")
    kw = dict(env=env, arm_id="follower_1", obstacle_top_mm=25, anywhere=True)
    plan = {"follower_1": sb.plan_fold(k.tip, OVER_1, goal, k.limits, **kw)}
    with pytest.raises(ValueError, match="follower_2 위치를 모릅니다"):
        b._return_order(plan, {"follower_1": OVER_1}, {"follower_1"})
    assert b._return_order(plan, {"follower_1": OVER_1}, set(BOTH)) == [("follower_1",)]
    assert "위치를 모릅니다" in b._way_problem(
        "follower_1", OVER_1, plan["follower_1"], {"follower_1"}
    )


def test_the_way_is_checked_again_just_before_moving(make, clock, said):
    """처음 본 길이 괜찮아도 움직이기 직전에 정말 갈 길이 가까우면 안 움직이고 부탁한다 (F7)."""
    b, hub, _ = make(both(USER_1))
    connect(b)
    sent = count_moves(hub, "follower_1")
    b._way_problem = lambda *a: "다른 팔에서 20mm"
    see(b, clock)
    see(b, clock)
    settle(b, hub, clock)
    assert not sent and "팔 1을 혼자 옮길 수 없는 자리예요" in said[-1]


def test_low_finger_stays_above_things_on_the_way_home():
    """집게를 돌려 한쪽 손가락이 낮아도 그 손가락이 물체 위로 지나간다 (F9)."""
    k, arm_id = pk.real_kinematics("follower_1"), "follower_1"
    low = motion.finger_low_tip(k.tip, k.frame)
    q = [-20.0, 60.0, -26.0, -20.0, 60.0, 5.0]  # 집게를 앞으로 눕히고 손목을 돌림
    assert low(q)[2] < tip(arm_id, q)[2] - 20
    top = 80  # 쌓은 조각 위 — 손끝 가운데로 재면 낮은 손가락이 72mm 로 지나간다
    kw = dict(env=sb.envelope(arm_id), arm_id=arm_id, obstacle_top_mm=top, anywhere=True)
    plan = sb.plan_fold(k.tip, q, REPO.fold_joints(arm_id), k.limits, frame=k.frame, **kw)
    cur, away = q, []
    for s in plan.steps:
        if s.name != sb.FAR_STEP_NAME:
            break
        pts = [low(m) for m in motion.path_qs(cur[:5], s.joints[:5])]
        # 수직으로 드는 통로를 벗어나 옆으로 가는 동안의 높이
        away += [p[2] for p in pts if np.abs(p[:2] - low(q)[:2]).max() > motion.CORRIDOR_MM / 2]
        cur = s.joints
    assert away and min(away) >= sb.path_floor(top) - 1


@pytest.mark.parametrize(("top", "floor"), [(25, sb.PASS_OVER_MM - sb.FAR_SAG_MM), (80, 82.5)])
def test_pull_home_step_check_allows_sag_but_not_below_seen_things(top, floor):
    """받침 쪽으로 당기는 걸음의 '움직이기 직전 검사' 는 처진 만큼 낮게 받는다 (12/15, 26번).

    12/14 실물: 계획 78mm → 처진 팔 1 을 읽으면 69.6~76.5mm 라 늘 거절. 계획 검사는 그대로
    PASS_OVER_MM 이고, 본 물체 위 (path_floor) 보다는 낮추지 않는다.
    """
    k = pk.real_kinematics("follower_1")
    kw = dict(env=sb.envelope("follower_1"), arm_id="follower_1", obstacle_top_mm=top)
    plan = sb.plan_fold(
        k.tip, USER_1, REPO.fold_joints("follower_1"), k.limits, anywhere=True, frame=k.frame, **kw
    )
    xy0 = k.tip(USER_1[:5])[:2]
    far = [s for s in plan.steps if s.name == sb.FAR_STEP_NAME]
    # 당기는 걸음 = 그 자리 (수직으로 드는 통로) 를 떠나는 걸음
    pulls = [s for s in far if np.abs(k.tip(s.joints[:5])[:2] - xy0).max() > motion.CORRIDOR_MM]
    assert pulls and all(s.guard_floor_mm == pytest.approx(floor) for s in pulls)
    assert floor >= sb.path_floor(top)


def test_no_detour_when_the_arm_cannot_be_pulled_home(monkeypatch):
    """받침 쪽으로 당길 길이 없으면 옆으로 돌아가지 않고 거절한다 (F10)."""
    monkeypatch.setattr(sb, "_far_pulls", lambda *a: iter(()))
    k = pk.real_kinematics("follower_1")
    kw = dict(env=sb.envelope("follower_1"), arm_id="follower_1", obstacle_top_mm=25)
    goal = REPO.fold_joints("follower_1")
    with pytest.raises(ValueError, match="혼자 돌아올 길이 없습니다"):
        sb.plan_fold(k.tip, USER_1, goal, k.limits, anywhere=True, **kw)


def test_torque_off_while_speaking_drops_the_fold(make, clock, said):
    """접는다고 말하는 사이 토크를 끄면, 다시 켜도 저절로 접지 않는다 (F13)."""

    class Voice:
        busy = True

        def mouth_busy(self):
            return self.busy

    b, hub, _ = make(both(standby_q("follower_1")))
    b.voice = Voice()
    connect(b)
    see(b, clock)
    assert b.rest_pending is not None
    hub.arms["follower_a"].torque(False)
    b.voice.busy = False
    see(b, clock)
    assert b.fold_todo is None and not hub.busy()
    hub.arms["follower_a"].torque(True)
    for _ in range(4):
        see(b, clock, dt=4)
    assert said.count(br.FOLD_SAY) == 1 and not hub.busy()


def test_companion_that_saw_the_cancel_first_is_freed_too(make, clock, monkeypatch):
    """손 정지는 작업을 취소하므로 같이 가던 팔이 그 취소를 먼저 보고 설 수 있다 (F14)."""
    b, hub, _ = make(both(standby_q("follower_1"), standby_q("follower_2")))
    connect(b)
    gone = threading.Event()

    def fake(arm, arm_id, *a, cancelled, **kw):
        if arm_id == "follower_1":
            assert wait_for(lambda: hub.busy())
            hub.stop_arm("follower_1", "손")
            gone.set()
        gone.wait(5)
        assert cancelled()
        return result(arm_id, run_status="ESTOP", stop_cause="cancel", run_message="취소됨")

    monkeypatch.setattr(sb, "go_fold", fake)
    see(b, clock)
    see(b, clock)
    assert wait_for(lambda: not hub.busy())
    assert set(hub.arm_stops) == set(BOTH) and not hub.estop  # 둘 다 손이 비키면 풀린다
    assert br._halted(b.job["m"]["out"][1])


def test_start_fold_waits_for_the_screen(make, clock, said):
    """화면이 아직 안 열렸으면 (신호 없음) 켤 때 접기를 시작하지 않는다 (F15)."""
    b, hub, _ = make(both(standby_q("follower_1")))
    connect(b)
    for _ in range(3):
        clock.t += 1
        b.eyes([], t=clock.t)
        b.tick()
    assert br.FOLD_SAY not in said and b.fold_todo is not None
    see(b, clock)
    see(b, clock)
    assert b.started
    settle(b, hub, clock)


def test_no_fold_between_the_steps_of_an_errand(make, clock):
    """맡긴 정리가 남아 있으면 조각 하나 끝났다고 접지 않는다 (F16)."""
    b, _, _ = make(both(standby_q("follower_1")), start_fold=False)
    connect(b)
    see(b, clock)
    assert b._rest_check(b._stop_seq())[0] == "go"
    b.errand = SimpleNamespace(ended=None)
    assert b._rest_check(b._stop_seq()) == ("wait", [])
    b.errand = SimpleNamespace(ended="done")
    assert b._rest_check(b._stop_seq())[0] == "go"


# ---------------- 정면 카메라 보정이 크게 틀어지면 팔 막기 (#4, 결정 2-3) ----------------
class Calib:
    why = None
    busy = False

    def block_reason(self):
        return self.why

    def checking(self):
        return self.busy


BAD = "정면 카메라가 틀어져서 팔을 막았어요. 다시 맞춰 주세요."


def test_a_bad_calibration_blocks_every_job_and_says_it_once(make, clock, said):
    b, hub, world = make(both(standby_q("follower_1")))
    b.calib = Calib()
    b.calib.why = BAD
    connect(b)
    for _ in range(3):
        see(b, clock, dt=2)
    assert said.count(BAD) == 1 and br.FOLD_SAY not in said and not hub.busy()
    hear(b, clock, GIVE)
    assert not world.calls and BAD in said[-1]
    # 조립 등 다른 길로 시작하는 작업도 막힌다
    assert hub.start_job("시험", lambda *a: [], arms={"follower_1"})[0] == "BLOCKED"
    b.calib.why = None  # 다시 맞춤
    for _ in range(3):
        see(b, clock, dt=2)
    assert br.FOLD_SAY in said  # 미뤄 둔 켤 때 접기를 한다
    settle(b, hub, clock)
    assert_folded(hub, "follower_1")


def test_the_start_fold_waits_for_the_first_calibration_check(make, clock, said):
    b, hub, _ = make(both(standby_q("follower_1")))
    b.calib = Calib()
    b.calib.busy = True
    connect(b)
    for _ in range(3):
        see(b, clock)
    assert br.FOLD_SAY not in said and not hub.busy()
    b.calib.busy = False
    see(b, clock)
    see(b, clock)
    assert b.started
    settle(b, hub, clock)


def test_no_job_starts_before_the_first_calibration_check(make, clock, said):
    """켤 때 접기뿐 아니라 사람이 시킨 일 · 조립도 첫 보정 검사 전에는 시작하지 않는다 (F11)."""
    b, hub, world = make(both(standby_q("follower_1")), start_fold=False)
    b.calib = Calib()
    b.calib.busy = True
    connect(b)
    assert hub.start_job("시험", lambda *a: [], arms={"follower_1"})[0] == "BLOCKED"
    b._start_skills(b._new_q("plan", "", text="접기", plan=None, lat={}, fold=BOTH, waited=True), 0)
    assert not hub.busy() and "확인하는 중" in said[-1]
    see(b, clock)
    assert BAD not in said  # 아직 틀어졌다고 하지 않는다
    b.calib.busy = False
    hear(b, clock, GIVE)
    settle(b, hub, clock)
    assert len(world.calls) == 1


def test_calibration_block_is_off_without_the_setting(make, clock, said):
    b, hub, world = make(both(standby_q("follower_1")), calib_block_mm=None, start_fold=False)
    b.calib = Calib()
    b.calib.why = BAD
    connect(b)
    hear(b, clock, GIVE)
    settle(b, hub, clock)
    assert len(world.calls) == 1 and BAD not in said


# ---------------- 조립: 못 집은 팔을 접기 (12/17 사용자, assembly.fold_after_miss) ----------------
def test_assembly_fold_folds_an_empty_arm_after_a_miss(make):
    b, hub, _ = make(both(standby_q("follower_1")))
    connect(b)
    arms = hub.skill_arms()
    motion.note_grip(arms["follower_1"], motion.GRIP_EMPTY)
    ws = b.parts.world_state()
    assert (
        b._assembly_fold("follower_1", {"follower_1": arms["follower_1"]}, ws, lambda: False)
        is None
    )
    assert_folded(hub, "follower_1")


def test_assembly_fold_skips_an_arm_that_may_hold_something(make):
    b, hub, _ = make(both(standby_q("follower_1")))
    connect(b)
    arms = hub.skill_arms()
    before = at(hub, "follower_1")
    got = b._assembly_fold("follower_1", {"follower_1": arms["follower_1"]}, {}, lambda: False)
    assert got == "빈 집게를 확인하지 못함"  # 집게 상태를 모름 — 쥐었을 수 있다
    np.testing.assert_allclose(at(hub, "follower_1"), before, atol=0.5)
