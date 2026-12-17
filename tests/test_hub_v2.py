"""한방 v2 장치 모음 (app/hw/hub.py, WBS 1.3 · 1.4) — mock 팔 · 카메라로."""

import subprocess
import sys
import time
from pathlib import Path

import pytest

from app.hw import hub as hb
from app.hw import robot as rb
from app.hw.mock_arm import MockSO101Arm
from app.hw.mock_camera import MockCamera

ROOT = Path(__file__).resolve().parents[1]

DEVICES = {
    "robots": {
        "follower_a": {"port": None, "id": "follower_1", "serial": "S-FA"},
        "leader_a": {"port": None, "id": "leader_1", "serial": "S-LA"},
        "follower_b": {"port": None, "id": "follower_2", "serial": "S-FB"},
        "leader_b": {"port": None, "id": "leader_2", "serial": "S-LB"},
    },
    "cameras": {"left": "usb:1", "right": "usb:2", "side": "none", "top": "none"},
}


def wait_until(cond, timeout=2.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


@pytest.fixture
def made():
    """만든 mock 팔 {port: arm} (테스트가 들여다보려고)."""
    return {}


@pytest.fixture
def hub(tmp_path, made):
    def arm_factory(port, role, arm_id):
        a = MockSO101Arm(port, role, arm_id, fail_connect="연결 실패" if port == "BAD" else None)
        made[port] = a
        return a

    def cam_factory(src):
        return MockCamera(index=int(src.split(":")[1]), fail_open=src == "usb:9")

    h = hb.Hub(
        arm_factory=arm_factory,
        cam_factory=cam_factory,
        find_ports=lambda: [],
        devices=DEVICES,
        names_path=tmp_path / "names.yaml",
        pairs_path=tmp_path / "pairs.yaml",
        arm_hz=100.0,
        temp_s=0.05,
    )
    yield h
    h.close()


def test_follower_gains_come_from_devices_yaml_only_when_set(tmp_path):
    """12/15: devices.yaml robots.<자리>.pid 가 있으면 그 게인으로 팔로워를 연다. 없으면 예전과
    같이 (pid 를 넘기지 않음 — LeRobot 기본). 리더는 게인을 쓰지 않는다."""
    import copy

    devices = copy.deepcopy(DEVICES)
    devices["robots"]["follower_b"]["pid"] = [32, 2, 32]
    devices["robots"]["leader_b"]["pid"] = [32, 2, 32]  # 리더에 적혀도 쓰지 않음
    seen = {}

    def arm_factory(port, role, arm_id, **kw):
        seen[arm_id] = kw.get("pid")
        return MockSO101Arm(port, role, arm_id)

    h = hb.Hub(
        arm_factory=arm_factory,
        cam_factory=lambda src: MockCamera(index=1),
        find_ports=lambda: [],
        devices=devices,
        names_path=tmp_path / "names.yaml",
        pairs_path=tmp_path / "pairs.yaml",
        arm_hz=100.0,
        temp_s=0.05,
    )
    try:
        for slot in ("follower_a", "follower_b", "leader_b"):
            assert h.connect_arm(slot, f"P-{slot}").ok
    finally:
        h.close()
    assert seen == {"follower_1": None, "follower_2": (32, 2, 32), "leader_2": None}


def test_a_bad_gain_in_devices_yaml_fails_only_that_arm(tmp_path):
    """Codex 리뷰 (12/16): 범위 밖 게인은 SO101Arm 만들 때 ValueError 인데 만드는 줄이 예외 처리
    밖이라 connect_arm 이 던지고 모두 연결이 멈췄다. 그 팔만 연결 실패로 돌려주고 나머지는 계속."""
    import copy

    from app.hw import robot as rb

    devices = copy.deepcopy(DEVICES)
    devices["robots"]["follower_a"]["pid"] = [60, 0, 32]  # P 범위 밖
    devices["robots"]["follower_b"]["pid"] = [32, 2, 32]

    def arm_factory(port, role, arm_id, **kw):
        if arm_id == "follower_1":
            return rb.SO101Arm(port, role, arm_id, **kw)  # 진짜 생성자 (검사는 여기서)
        return MockSO101Arm(port, role, arm_id, **kw)

    h = hb.Hub(
        arm_factory=arm_factory,
        cam_factory=lambda src: MockCamera(index=1),
        find_ports=lambda: [],
        devices=devices,
        names_path=tmp_path / "names.yaml",
        pairs_path=tmp_path / "pairs.yaml",
        arm_hz=100.0,
        temp_s=0.05,
    )
    try:
        bad = h.connect_arm("follower_a", "P-a")
        assert not bad.ok and "게인" in bad.msg and "60" in bad.msg
        assert h.arm("follower_a") is None
        assert h.connect_arm("follower_b", "P-b").ok  # 다른 팔은 그대로 연결
    finally:
        h.close()


def test_mock_arm_takes_the_same_gain_keyword_as_the_real_arm(tmp_path):
    """Codex 리뷰 (12/16): 진짜 팔은 pid 를 받는데 가짜 팔이 못 받아, 기본 devices.yaml (게인 있음)
    로 Hub(arm_factory=MockSO101Arm) 을 열면 연결할 때 TypeError (AGENTS.md 3번: 같은 모양)."""
    import copy

    devices = copy.deepcopy(DEVICES)
    devices["robots"]["follower_b"]["pid"] = [32, 2, 32]
    h = hb.Hub(
        arm_factory=MockSO101Arm,
        cam_factory=lambda src: MockCamera(index=1),
        find_ports=lambda: [],
        devices=devices,
        names_path=tmp_path / "names.yaml",
        pairs_path=tmp_path / "pairs.yaml",
        arm_hz=100.0,
        temp_s=0.05,
    )
    try:
        assert h.connect_arm("follower_b", "P-b").ok
        assert h.arm("follower_b").pid == (32, 2, 32)
    finally:
        h.close()


def connect_pair(h, pair="a"):
    lead, fol = hb.PAIRS[pair]
    assert h.connect_arm(lead, f"P-{lead}").ok
    assert h.connect_arm(fol, f"P-{fol}").ok
    return h.arm(lead), h.arm(fol)


# ---------------- ■ 정지 ----------------
def test_stop_all_holds_followers_and_frees_leaders(hub):
    lead, fol = connect_pair(hub)
    assert hub.teleop_set("a", True).ok
    failed = hub.stop_all()
    assert failed == {}
    assert fol.stopped and ("stop",) in fol.calls
    assert fol.torque_on is True  # 팔로워는 토크 유지 (떨어지지 않게)
    assert lead.torque_on is False  # 리더는 확인 없이 토크 풀림 (PRD F6)
    assert hub.teleop.get("a") is None and hub.estop


def test_stop_all_reports_failed_arm_and_still_stops_others(hub):
    lead, fol = connect_pair(hub)
    lead.fail_next("torque")
    failed = hub.stop_all()
    assert list(failed) == ["leader_a"]
    assert fol.stopped


def test_stop_all_cancels_running_job(hub):
    connect_pair(hub)
    started, m = hub.start_job("시험", lambda cancelled, _: wait_until(cancelled, 2.0))
    assert started == "STARTED"
    hub.stop_all()
    assert wait_until(lambda: m["done"])
    assert m["cancel"] is True


# ---------------- 토크 ----------------
def test_torque_off_needs_confirm(hub):
    lead, fol = connect_pair(hub)
    r = hub.set_torque("follower_a", False)
    assert not r.ok and "확인" in r.msg
    assert fol.torque_on is True and ("torque", False) not in fol.calls
    assert hub.set_torque("follower_a", False, confirmed=True).ok
    assert fol.torque_on is False
    assert hub.set_torque("leader_a", True).ok  # 켜기는 확인 없이
    assert hub.set_torque("leader_a", False, confirmed=True).ok


def test_follower_torque_off_refused_while_job_runs(hub):
    lead, fol = connect_pair(hub)
    hub.start_job("시험", lambda cancelled, _: wait_until(cancelled, 2.0), heartbeat_s=None)
    r = hub.set_torque("follower_a", False, confirmed=True)
    assert not r.ok and "작업 중" in r.msg
    assert fol.torque_on is True
    assert hub.set_torque("leader_a", False, confirmed=True).ok  # 리더는 됨
    hub.stop_all()


def test_follower_torque_off_turns_teleop_off(hub):
    connect_pair(hub)
    assert hub.teleop_set("a", True).ok
    assert hub.set_torque("follower_a", False, confirmed=True).ok
    assert not hub.teleop.get("a")


def test_only_stop_all_turns_torque_off_without_confirm(hub):
    """확인 없이 토크를 끄는 길은 stop_all 하나뿐 (PRD F6)."""
    src = (ROOT / "app" / "hw" / "hub.py").read_text(encoding="utf-8")
    body = src.split("def stop_all", 1)[0] + src.split("def set_torque", 1)[1]
    # stop_all 밖에서 .torque(False) 를 직접 부르는 곳이 없다
    assert ".torque(False)" not in body.replace("a.torque(on)", "")


# ---------------- 원격조작 ----------------
def test_teleop_needs_both_arms(hub):
    hub.connect_arm("leader_a", "P1")
    r = hub.teleop_set("a", True)
    assert not r.ok and "둘 다" in r.msg
    assert hub.teleop_block("a") == "리더 · 팔로워가 둘 다 연결돼야 합니다"


def test_teleop_refused_while_job_runs(hub):
    connect_pair(hub)
    hub.start_job("시험", lambda cancelled, _: wait_until(cancelled, 2.0), heartbeat_s=None)
    r = hub.teleop_set("a", True)
    assert not r.ok and "작업 중" in r.msg
    hub.stop_all()


def test_teleop_follows_leader_and_stop_all_turns_it_off(hub):
    lead, fol = connect_pair(hub)
    assert hub.teleop_set("a", True).ok
    assert wait_until(lambda: ("send_joints",) in fol.calls)
    hub.stop_all()
    assert not hub.teleop.get("a")
    assert hub.teleop_msg("a") == "꺼짐"
    r = hub.teleop_set("a", True)  # 정지 중에는 못 켬
    assert not r.ok and "정지" in r.msg
    assert hub.release_all().ok
    assert hub.teleop_set("a", True).ok


def test_skill_arms_excludes_leaders_and_teleop(hub):
    connect_pair(hub, "a")
    connect_pair(hub, "b")
    assert set(hub.skill_arms()) == {"follower_1", "follower_2"}
    hub.teleop_set("a", True)
    assert set(hub.skill_arms()) == {"follower_2"}


# ---------------- 작업 실행 ----------------
def test_job_runs_and_blocks_second(hub):
    started, m = hub.start_job("하나", lambda cancelled, picked: picked, pick=lambda: "팔")
    assert started == "STARTED"
    assert wait_until(lambda: m["done"])
    assert m["out"] == "팔" and m["res"] == "SUCCESS" and m["ms"] is not None
    hub.start_job("길게", lambda cancelled, _: wait_until(cancelled, 2.0), heartbeat_s=None)
    assert hub.start_job("둘", lambda c, p: None)[0] == "BUSY"
    hub.stop_all()


def test_job_whose_skill_failed_to_stop_is_raised_to_estop(hub):
    """Skill 이 세우며 보낸 정지가 실패했으면 (obs stop_failed) ■ 정지로 올린다 (12/09 Codex)."""
    from app.core.types import SkillResult

    def work(cancelled, picked):
        t = time.time()
        return [SkillResult("HOLD", "ESTOP", {"stop_failed": "정지 명령 실패"}, t, t)]

    started, m = hub.start_job("정지 실패", work)
    assert started == "STARTED"
    assert wait_until(lambda: m["done"])
    assert hub.estop and m["res"] == "ESTOP" and m["stop_failed"] == {}


def test_job_not_started_in_estop(hub):
    hub.stop_all()
    assert hub.start_job("시험", lambda c, p: None) == ("ESTOP", None)


def test_job_error_is_kept(hub):
    def boom(cancelled, picked):
        raise RuntimeError("고장")

    _, m = hub.start_job("시험", boom)
    assert wait_until(lambda: m["done"])
    assert m["res"] == "FAILED" and "고장" in m["error"]


def test_lost_heartbeat_stops_arms(hub):
    lead, fol = connect_pair(hub)
    _, m = hub.start_job("시험", lambda cancelled, _: wait_until(cancelled, 3.0), heartbeat_s=0.3)
    assert wait_until(lambda: m["lost"], 2.0)
    assert fol.stopped and hub.estop


def test_beat_keeps_job_alive(hub):
    _, m = hub.start_job("시험", lambda cancelled, _: time.sleep(0.6), heartbeat_s=0.3)
    while not m["done"]:
        hub.beat()
        time.sleep(0.05)
    assert m["lost"] is False


# ---------------- 팔별 작업 · 팔 하나 정지 (D-20) ----------------
def _long(cancelled, picked):
    wait_until(cancelled, 3.0)
    return picked


def test_jobs_on_different_arms_run_together(hub):
    """건네는 동안 다른 팔은 자기 작업을 계속한다 — 잡은 팔이 안 겹치면 동시에."""
    connect_pair(hub, "a")
    connect_pair(hub, "b")
    s1, m1 = hub.start_job("팔1", _long, arms={"follower_1"}, heartbeat_s=None)
    s2, m2 = hub.start_job("팔2", _long, arms={"follower_2"}, heartbeat_s=None)
    assert (s1, s2) == ("STARTED", "STARTED")
    assert hub.busy_arms() == {"follower_1", "follower_2"} and len(hub.running_jobs()) == 2
    assert hub.start_job("겹침", _long, arms={"follower_1"})[0] == "BUSY"
    assert hub.start_job("전부", _long)[0] == "BUSY"  # 팔을 안 정한 작업은 모든 팔을 잡는다
    hub.stop_all()
    assert wait_until(lambda: m1["done"] and m2["done"])


def test_job_with_all_arms_blocks_a_job_on_one_arm(hub):
    connect_pair(hub, "a")
    hub.start_job("전부", _long, heartbeat_s=None)
    assert hub.start_job("팔1", _long, arms={"follower_1"})[0] == "BUSY"
    hub.stop_all()


def test_job_gets_only_its_arms_and_marks_the_commanded_one(hub):
    """작업에는 잡은 팔만 넘기고, 움직이라고 명령한 팔은 관절값이 바뀌기 전에 '명령 중'이 된다."""
    connect_pair(hub, "a")
    connect_pair(hub, "b")
    go = []

    def work(cancelled, picked):
        assert set(picked) == {"follower_1"}
        assert hub.commanded_arms() == set()  # 아직 명령 안 함
        picked["follower_1"].move_joints(list(picked["follower_1"].read_joints()), 50)
        go.append(hub.commanded_arms())
        wait_until(cancelled, 2.0)

    _, m = hub.start_job("팔1", work, pick=hub.skill_arms, arms={"follower_1"}, heartbeat_s=None)
    assert wait_until(lambda: go)
    assert go[0] == {"follower_1"} and hub.commanded_arms() == {"follower_1"}
    m["cancel"] = True
    assert wait_until(lambda: m["done"])
    assert hub.commanded_arms() == set()  # 작업이 끝나면 명령 중 표시도 사라진다


def test_stop_arm_stops_only_that_arm_and_its_job(hub):
    _, f1 = connect_pair(hub, "a")
    _, f2 = connect_pair(hub, "b")
    _, m1 = hub.start_job("팔1", _long, arms={"follower_1"}, heartbeat_s=None)
    _, m2 = hub.start_job("팔2", _long, arms={"follower_2"}, heartbeat_s=None)
    assert hub.stop_arm("follower_1", "로봇 구역 손") is True
    assert f1.stopped and not f2.stopped and not hub.estop
    assert m1["cancel"] and not m2["cancel"]
    assert hub.arm_stops == {"follower_1": "로봇 구역 손"}
    assert "follower_1" not in hub.skill_arms()
    assert wait_until(lambda: m1["done"])
    assert hub.start_job("다시", _long, arms={"follower_1"})[0] == "ARM_STOPPED"
    assert hub.status()["arm_stops"] == {"follower_1": "로봇 구역 손"}
    m2["cancel"] = True
    assert wait_until(lambda: m2["done"])


def _stops_itself(arm_id, msg):
    """motion.execute halt 처럼 팔을 스스로 세우고 끝나는 작업."""
    from app.core.types import SkillResult

    def work(_cancelled, arms):
        arms[arm_id].stop()
        obs = {"arm": arm_id, "run_message": msg}
        return [SkillResult("HOLD", "ESTOP", obs, 0.0, 0.0)]

    return work


def test_arm_left_stopped_by_its_job_is_freed_by_the_next_job(hub):
    """작업이 팔을 스스로 세우고 끝나면 (길 검사 · 모터 위험) 다음 작업 때 푼다 (12/15, 25번).

    예전에는 팔에만 stopped 가 남고 아무도 풀지 않아 다음 명령이 모두 ESTOP.
    arm_stops 에는 적지 않는다 — 조립 · 두뇌는 그것을 '손 · 정지로 hub 가 세움' 으로 본다.
    """
    _, f1 = connect_pair(hub, "a")
    _, f2 = connect_pair(hub, "b")
    work = _stops_itself("follower_1", "지나는 길에서 손가락 끝이 76.5mm 까지")
    _, m = hub.start_job("팔 접기", work, pick=hub.skill_arms, heartbeat_s=None)
    assert wait_until(lambda: m["done"])
    assert f1.stopped and not f2.stopped and not hub.estop and hub.arm_stops == {}
    assert hub.status()["left_stopped"] == {
        "follower_1": "팔 접기 중 섬 — 지나는 길에서 손가락 끝이 76.5mm 까지"
    }
    seen = []
    _, m = hub.start_job(
        "준비 자세",
        lambda _c, arms: seen.append(arms["follower_1"].stopped) or [],
        pick=hub.skill_arms,
        arms={"follower_1"},
        heartbeat_s=None,
    )
    assert wait_until(lambda: m["done"])
    assert seen == [False] and hub.left_stopped == {}  # 다음 작업이 풀린 팔로 시작


@pytest.mark.parametrize("by", ["guard", "start_block"])
def test_left_stop_is_kept_when_the_next_job_is_refused(hub, by):
    """시작이 거절된 작업 (손 · 보정) 은 남은 정지를 풀지 않는다 (Codex R1215-F8)."""
    _, f1 = connect_pair(hub, "a")
    _, m = hub.start_job(
        "팔1", _stops_itself("follower_1", "길"), pick=hub.skill_arms, heartbeat_s=None
    )
    assert wait_until(lambda: m["done"])
    kw = {"guard": lambda: "손"} if by == "guard" else {}
    if by == "start_block":
        hub.start_block = lambda: "보정 틀어짐"
    res = hub.start_job("팔1", lambda _c, _a: [], arms={"follower_1"}, heartbeat_s=None, **kw)
    assert res[0] == "BLOCKED"
    assert f1.stopped and "follower_1" in hub.left_stopped


def test_left_stop_is_not_freed_during_estop_or_by_other_arms_job(hub):
    """■ 정지 중 · 손 정지 (arm_stops) 팔은 풀지 않고, 다른 팔만 잡는 작업도 그 팔을 안 푼다."""
    _, f1 = connect_pair(hub, "a")
    _, f2 = connect_pair(hub, "b")
    _, m = hub.start_job(
        "팔1", _stops_itself("follower_1", "길"), pick=hub.skill_arms, heartbeat_s=None
    )
    assert wait_until(lambda: m["done"])
    _, m = hub.start_job("팔2", lambda _c, _a: [], arms={"follower_2"}, heartbeat_s=None)
    assert wait_until(lambda: m["done"])
    assert f1.stopped and "follower_1" in hub.left_stopped  # 팔 2 작업은 팔 1 을 안 푼다
    assert hub.stop_arm("follower_1", "로봇 구역 손")
    assert hub.start_job("팔1", lambda _c, _a: [], arms={"follower_1"})[0] == "ARM_STOPPED"
    assert f1.stopped  # 손 정지는 hub 기록대로 (release_arm)
    assert hub.release_arm("follower_1").ok and not f1.stopped
    assert "follower_1" not in hub.left_stopped  # 풀린 팔 기록은 남지 않는다 (R1215-F13)
    hub.stop_all()
    assert hub.start_job("팔1", lambda _c, _a: [], arms={"follower_1"})[0] == "ESTOP"
    assert f1.stopped and f2.stopped
    assert hub.release_all().ok and hub.left_stopped == {}


def test_stop_arm_turns_off_its_teleop_only(hub):
    connect_pair(hub, "a")
    connect_pair(hub, "b")
    assert hub.teleop_set("a", True).ok and hub.teleop_set("b", True).ok
    hub.stop_arm("follower_1")
    assert hub.teleop.get("a") is False and hub.teleop.get("b") is True


def test_stop_arm_of_unknown_or_failing_arm_reports_false(hub, made):
    assert hub.stop_arm("follower_2") is False  # 연결 안 됨 → 부르는 쪽이 모두 정지로
    _, f1 = connect_pair(hub, "a")
    f1.fail_next("stop")
    assert hub.stop_arm("follower_1") is False


def test_release_arm_waits_for_its_job_and_estop(hub):
    _, f1 = connect_pair(hub, "a")
    hub.start_job("팔1", lambda c, p: time.sleep(0.3), arms={"follower_1"}, heartbeat_s=None)
    hub.stop_arm("follower_1")
    assert not hub.release_arm("follower_1").ok  # 그 팔 작업이 아직 끝나지 않음
    assert wait_until(lambda: not hub.busy())
    hub.stop_all()
    assert not hub.release_arm("follower_1").ok  # 모두 정지는 사람이 화면에서 푼다
    assert hub.release_all().ok
    assert hub.arm_stops == {} and not f1.stopped


def test_release_arm_frees_only_that_arm(hub):
    _, f1 = connect_pair(hub, "a")
    _, f2 = connect_pair(hub, "b")
    hub.stop_arm("follower_1")
    hub.stop_arm("follower_2")
    assert hub.release_arm("follower_1").ok
    assert not f1.stopped and f2.stopped and hub.arm_stops == {"follower_2": "정지"}
    assert hub.release_arm("follower_1").ok  # 이미 풀린 팔 — 할 일 없음


def test_stop_all_cancels_every_running_job(hub):
    connect_pair(hub, "a")
    connect_pair(hub, "b")
    _, m1 = hub.start_job("팔1", _long, arms={"follower_1"}, heartbeat_s=None)
    _, m2 = hub.start_job("팔2", _long, arms={"follower_2"}, heartbeat_s=None)
    hub.stop_all()
    assert m1["cancel"] and m2["cancel"]
    assert wait_until(lambda: not hub.busy())


def test_beat_keeps_every_job_alive(hub):
    connect_pair(hub, "a")
    connect_pair(hub, "b")
    ms = [
        hub.start_job(n, lambda c, p: time.sleep(0.6), arms={a}, heartbeat_s=0.3)[1]
        for n, a in (("1", "follower_1"), ("2", "follower_2"))
    ]
    while not all(m["done"] for m in ms):
        hub.beat()
        time.sleep(0.05)
    assert not any(m["lost"] for m in ms) and not hub.estop


def test_release_refused_while_job_runs(hub):
    connect_pair(hub)
    hub.start_job("시험", lambda cancelled, _: time.sleep(0.5), heartbeat_s=None)
    hub.estop = True
    assert not hub.release_all().ok
    assert wait_until(lambda: not hub.busy())
    assert hub.release_all().ok and hub.estop is False


# ---------------- 모두 연결 · 끊기 ----------------
def test_connect_all_partial_failure(hub, made):
    hub.find_ports = lambda: [
        rb.PortInfo("COM1", "CH343", "S-FA"),
        rb.PortInfo("COM2", "CH343", "S-LA"),
        rb.PortInfo("BAD", "CH343", "S-FB"),  # 연결 실패하는 팔
        # 리더 2 포트 없음
    ]
    asked = []

    def cam_factory(src):
        asked.append(src)
        return MockCamera(fail_open=src == "usb:2")

    hub.cam_factory = cam_factory
    rows = {r["slot"]: r for r in hub.connect_all()}
    assert rows["follower_a"]["ok"] and rows["leader_a"]["ok"]
    assert not rows["follower_b"]["ok"]
    assert not rows["leader_b"]["ok"] and "포트를 못 찾음" in rows["leader_b"]["msg"]
    assert rows["left"]["ok"] and not rows["right"]["ok"]
    # 설정이 none 인 위 · 측면은 v1 HP60C 번호 규칙으로 (#37)
    assert "hp60c:0" in asked and "hp60c:1" in asked
    assert not rows["gesture"]["ok"] and rows["gesture"]["skip"]  # 손짓 카메라 설정 없음
    assert hub.arm("follower_a") is not None and hub.arm("follower_b") is None
    # 다시 누르면 연결된 것은 그대로
    again = {r["slot"]: r for r in hub.connect_all()}
    assert again["follower_a"]["msg"] == "이미 연결됨"


def test_connect_all_resolves_usb_hole(hub, tmp_path):
    from app.hw import usb_location as ul

    hub.devices = {
        "robots": {},
        "cameras": {"left": "usb@4.4", "right": "none", "side": "none", "top": "none"},
    }
    hub.usb_cameras = lambda: [0, 3]
    hub.usb_locations = lambda: [ul.CameraLoc(index=3, name="cam", device_id="x", ports=(1, 4, 4))]
    asked = []
    hub.cam_factory = lambda src: asked.append(src) or MockCamera()
    rows = {r["slot"]: r for r in hub.connect_all()}
    assert rows["left"]["ok"] and "usb:3" in asked


def test_connect_all_uses_location_list_without_opening_every_camera(hub):
    """12/15: 번호마다 열어 보면 bridge 가 쓰는 HP60C USB 영상까지 건드려 손목 자리에 위 카메라가
    열리고 화면이 멈췄다 → 위치 목록이 있으면 그 번호를 쓰고 열어 보지 않는다."""
    from app.hw import usb_location as ul

    hub.devices = {
        "robots": {},
        "cameras": {"left": "usb@4.4", "right": "none", "side": "none", "top": "none"},
    }
    probed = []
    hub.usb_cameras = lambda: probed.append(1) or [3]
    hub.usb_locations = lambda: [ul.CameraLoc(index=3, name="cam", device_id="x", ports=(1, 4, 4))]
    hub.cam_factory = lambda src: MockCamera()
    rows = {r["slot"]: r for r in hub.connect_all()}
    assert rows["left"]["ok"] and probed == []


class _StuckCamera(MockCamera):
    """처음 한 장만 주고 멈추는 카메라 (12/15 손목 카메라)."""

    def __init__(self):
        super().__init__()
        self.n = 0

    def read(self):
        self.n += 1
        return super().read() if self.n <= 1 else (None, None)


def test_connect_all_drops_a_wrist_camera_that_stops_after_one_frame(hub, monkeypatch):
    monkeypatch.setattr(hb, "FRESH_WAIT_S", 0.3)
    hub.devices = {
        "robots": {},
        "cameras": {"left": "usb:1", "right": "usb:2", "side": "none", "top": "none"},
    }
    opened = []

    def factory(src):
        opened.append(src)
        return _StuckCamera() if src == "usb:2" else MockCamera()

    hub.cam_factory = factory
    rows = {r["slot"]: r for r in hub.connect_all()}
    assert rows["left"]["ok"]
    assert not rows["right"]["ok"] and "멈춤" in rows["right"]["msg"]
    assert opened.count("usb:2") == 2  # 한 번 더 열어 본 뒤 포기
    assert hub.cam("right") is None and hub.cam("left") is not None


def test_disconnect_all_keeps_torque(hub):
    lead, fol = connect_pair(hub)
    hub.connect_cam("top", "usb:0")
    rows = hub.disconnect_all()
    assert {r["slot"] for r in rows} == {"leader_a", "follower_a", "top"}
    assert fol.torque_on is True and ("torque", False) not in fol.calls
    assert hub.arm("follower_a") is None and hub.cam("top") is None


def test_disconnect_refused_while_job_runs(hub):
    connect_pair(hub)
    hub.start_job("시험", lambda cancelled, _: wait_until(cancelled, 2.0), heartbeat_s=None)
    assert not hub.disconnect_all()[0]["ok"]
    assert not hub.disconnect_arm("follower_a").ok
    assert hub.connect_all()[0]["msg"] == "작업 중입니다"
    hub.stop_all()


# ---------------- 카메라 · 온도 · 상태 ----------------
def test_camera_frames_come_from_worker(hub):
    assert hub.connect_cam("top", "usb:0").ok
    assert wait_until(lambda: hub.frame("top")[0] is not None)
    rgb, depth = hub.frame("top")
    assert rgb.shape == (480, 640, 3) and depth is None
    assert not hub.connect_cam("side", "usb:9").ok
    assert hub.frame("side") == (None, None)


def test_temps_are_read_and_sent(hub):
    got = []
    hub.on_temps = lambda slot, temps: got.append((slot, temps))
    hub.connect_arm("follower_a", "P1")
    assert wait_until(lambda: got)
    assert got[0][0] == "follower_a" and len(got[0][1]) == 6
    assert hub.status()["arms"]["follower_a"]["temp_max"] == 30.0


def test_status_is_plain_data(hub):
    import json

    connect_pair(hub)
    s = hub.status()
    json.dumps(s, ensure_ascii=False)
    assert s["arms"]["follower_a"]["ok"] and not s["arms"]["follower_b"]["ok"]
    assert s["teleop"]["a"]["block"] is None
    assert s["teleop"]["b"]["block"] == "리더 · 팔로워가 둘 다 연결돼야 합니다"
    assert set(s["cams"]) == set(hb.CAM_SLOTS)


def test_hub_does_not_import_streamlit():
    code = "import sys, app.hw.hub; print('streamlit' in sys.modules)"
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == "False"


# ---------------- Codex 리뷰 R1 (M1) 회귀 ----------------
def test_failed_follower_stop_is_reported(hub):
    """[R1-F1] 팔로워에 정지 목표를 못 쓰면 실패로 돌려준다 (멀티탭 경고)."""
    lead, fol = connect_pair(hub)
    fol.fail_next("stop")
    failed = hub.stop_all()
    assert list(failed) == ["follower_a"] and hub.stop_failed == failed
    assert hub.release_all().ok and hub.stop_failed == {}


def test_torque_write_happens_inside_the_lock(hub):
    """[R1-F5] 토크 끄기 확인과 쓰기 사이에 작업이 끼어들지 않는다 (쓰는 동안 잠금을 쥠)."""
    lead, fol = connect_pair(hub)
    held = []
    real = fol.torque
    fol.torque = lambda on: held.append(hub.lock.locked()) or real(on)
    assert hub.set_torque("follower_a", False, confirmed=True).ok
    assert held == [True]


def _slow_stop(arm, gate):
    real = arm.stop

    def stop():
        gate.wait(2.0)
        return real()

    arm.stop = stop


def test_release_refused_while_stop_is_being_sent(hub):
    """[R1-F6] 정지 명령을 보내는 중에는 정지 풀기를 거절한다."""
    import threading

    lead, fol = connect_pair(hub)
    gate = threading.Event()
    _slow_stop(fol, gate)
    t = threading.Thread(target=hub.stop_all)
    t.start()
    assert wait_until(lambda: hub.estop_lock.locked())
    r = hub.release_all()
    assert not r.ok and "보내는 중" in r.msg
    gate.set()
    t.join(2.0)
    assert hub.estop and fol.stopped


def test_teleop_enable_cannot_survive_a_stop(hub):
    """[R1-F7] 정지가 도는 사이 들어온 원격조작 켜기는 정지 뒤에 켜져 남지 않는다."""
    import threading

    lead, fol = connect_pair(hub)
    gate = threading.Event()
    _slow_stop(fol, gate)
    t = threading.Thread(target=hub.stop_all)
    t.start()
    assert wait_until(lambda: hub.estop_lock.locked())
    out = []
    t2 = threading.Thread(target=lambda: out.append(hub.teleop_set("a", True)))
    t2.start()
    gate.set()
    t.join(2.0)
    t2.join(2.0)
    assert not out[0].ok and not hub.teleop.get("a")


# ---------------- Codex 리뷰 R2 (M1) 회귀 ----------------
def test_lost_job_is_not_done_before_its_stop_finishes(hub):
    """[R2-F1] 소식이 끊겨 보내는 정지가 끝나기 전에는 작업을 '끝남'으로 표시하지 않는다."""
    import threading

    gate = threading.Event()
    stopping = threading.Event()

    def on_lost():
        stopping.set()
        gate.wait(2.0)
        hub.stop_failed = {"follower_a": "정지 실패"}

    _, m = hub.start_job(
        "시험", lambda cancelled, _: wait_until(cancelled, 3.0), heartbeat_s=0.2, on_lost=on_lost
    )
    assert stopping.wait(2.0)
    time.sleep(0.3)  # 작업 함수는 cancel 을 보고 이미 돌아옴
    assert m["done"] is False  # 정지 결과가 정해지기 전
    gate.set()
    assert wait_until(lambda: m["done"])
    assert m["lost"] and hub.stop_failed == {"follower_a": "정지 실패"}


def test_job_guard_blocks_start_inside_the_lock(hub):
    """[R2-F3] 시작 직전 확인(guard)이 이유를 돌려주면 자리를 잡지 않고 시작하지 않는다."""
    held = []

    def guard():
        held.append(hub.lock.locked())
        return "손이 보임"

    started, m = hub.start_job("시험", lambda c, _: None, guard=guard)
    assert (started, m) == ("BLOCKED", None) and hub.motion is None
    assert held == [True]


def test_release_requested_before_a_stop_does_not_undo_it(hub):
    """[R2-F6] 풀기가 잠금을 기다리는 사이 ■ 정지가 눌렸으면 그 정지를 풀지 않는다."""
    import threading

    lead, fol = connect_pair(hub)
    hub.stop_all()
    out = []
    with hub.lock:  # 원격조작 켜기 등이 잠금을 쥐고 있는 중
        t = threading.Thread(target=lambda: out.append(hub.release_all()))
        t.start()
        time.sleep(0.1)  # 풀기가 잠금을 기다림
        hub.stop_all()  # 그사이 다시 ■ 정지
    t.join(2.0)
    assert not out[0].ok and "다시 눌렸" in out[0].msg
    assert hub.estop and fol.stopped


# ---------------- Codex 리뷰 R3 (M1) 회귀 ----------------
def test_lost_stop_that_never_finishes_is_marked_unknown(hub, monkeypatch):
    """[R3-F1] 소식이 끊겨 보낸 정지가 대기 한도 안에 안 끝나면 결과를 모른다고 남긴다."""
    import threading

    monkeypatch.setattr(hb, "LOST_STOP_WAIT_S", 0.3)
    gate = threading.Event()
    _, m = hub.start_job(
        "시험",
        lambda cancelled, _: wait_until(cancelled, 3.0),
        heartbeat_s=0.1,
        on_lost=lambda: gate.wait(2.0),
    )
    assert wait_until(lambda: m["done"], 2.0) and not gate.is_set()
    assert m["lost"] and m["stop_unknown"] is True and m["stop_failed"] is None
    gate.set()


def test_lost_stop_result_is_kept_on_the_job(hub):
    """[R3-F1] 정지 결과를 작업에 붙여 둔다 — 끝난 뒤 정지를 풀어도 지워지지 않는다."""
    lead, fol = connect_pair(hub)
    fol.fail_next("stop")
    _, m = hub.start_job("시험", lambda cancelled, _: wait_until(cancelled, 3.0), heartbeat_s=0.2)
    assert wait_until(lambda: m["done"], 3.0)
    assert hub.release_all().ok and hub.stop_failed == {}
    assert list(m["stop_failed"]) == ["follower_a"] and m["stop_unknown"] is False


def test_job_is_busy_while_guard_runs(hub):
    """[R3-F3] guard 를 부를 때 이미 '작업 중' — 그 뒤 들어온 손은 eyes() 가 busy 로 보고 세운다."""
    seen = []
    hub.start_job("시험", lambda c, _: None, guard=lambda: seen.append(hub.busy()))
    assert seen == [True]
    started, _ = hub.start_job("시험2", lambda c, _: None, guard=lambda: "손")
    assert started in ("BLOCKED", "BUSY")


def test_release_refused_whenever_a_stop_is_unfinished(hub):
    """[R3-F6] 정지를 시작하고 아직 끝내지 않은 동안(시작 횟수 ≠ 끝낸 횟수) 풀기는 거절."""
    import threading

    lead, fol = connect_pair(hub)
    gate = threading.Event()
    _slow_stop(fol, gate)
    t = threading.Thread(target=hub.stop_all)
    t.start()
    assert wait_until(lambda: hub.stop_seq != hub.stop_done_seq)
    r = hub.release_all()
    assert not r.ok and "보내는 중" in r.msg
    gate.set()
    t.join(2.0)
    assert hub.stop_seq == hub.stop_done_seq and hub.estop
    assert hub.release_all().ok


# ---------- 팔 움직임 기록 (12/11) ----------
def test_arm_worker_logs_follower_positions_only_when_they_change(tmp_path):
    import json
    from types import SimpleNamespace

    from app.hw.motion_log import MotionLog

    ml = MotionLog(tmp_path)
    arm = SimpleNamespace(arm_id="follower_1", role="follower", motion_log=ml)
    w = hb.ArmWorker(arm)
    for q in ([0, 0, 0, 0, 0, 0], [0.1, 0, 0, 0, 0, 0], [0.5, 0, 0, 0, 0, 0]):
        w._log_pos(q)
    leader = hb.ArmWorker(SimpleNamespace(arm_id="leader_1", role="leader", motion_log=ml))
    leader._log_pos([9, 9, 9, 9, 9, 9])
    ml.flush()
    (f,) = list(tmp_path.glob("motion-*.jsonl"))
    recs = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()]
    assert [r["q"][0] for r in recs] == [0.0, 0.5] and {r["arm"] for r in recs} == {"follower_1"}


def test_runtime_turns_on_the_motion_log_only_for_real_arms(tmp_path):
    from app.core.config_v2 import from_dict
    from app.ui.v2 import runtime

    mock = runtime.build_hub(from_dict(None), mock=True)
    runtime.build_brain(from_dict(None), mock, log_dir=tmp_path)
    assert mock.motion_log is None
    real = hb.Hub()
    runtime.build_brain(from_dict(None), real, log_dir=tmp_path)
    assert real.motion_log is not None and real.motion_log.log_dir == tmp_path


def test_hub_close_writes_the_last_motion_records(tmp_path, monkeypatch):
    """Codex R-NEW (12/11): 정상 종료 때 기록 스레드를 기다리지 않고 남은 줄(정지 등)을 쓴다."""
    from app.hw import motion_log

    monkeypatch.setattr(motion_log, "FLUSH_S", 60.0)
    h = hb.Hub()
    h.motion_log = motion_log.MotionLog(tmp_path)
    h.motion_log.write("follower_1", "stop", hold=None)
    assert not list(tmp_path.glob("motion-*.jsonl"))
    h.close()
    assert len(list(tmp_path.glob("motion-*.jsonl"))) == 1


def test_flush_waits_for_a_batch_another_thread_is_writing(tmp_path, monkeypatch):
    """Codex R-NEW: 기록 스레드가 쓰는 중이면 종료 flush 는 그 쓰기가 끝날 때까지 기다린다."""
    import threading

    from app.hw import motion_log

    monkeypatch.setattr(motion_log, "FLUSH_S", 60.0)
    ml = motion_log.MotionLog(tmp_path)
    ml.write("follower_1", "stop", hold=None)
    started, go = threading.Event(), threading.Event()
    orig = ml._flush_locked

    def slow():
        started.set()
        go.wait(5)  # 버퍼를 꺼낸 뒤 파일 쓰기 직전에 막힌 기록 스레드 흉내
        orig()

    ml._flush_locked = slow
    t = threading.Thread(target=ml.flush)
    t.start()
    assert started.wait(5)
    ml._flush_locked = orig
    done = threading.Event()
    threading.Thread(target=lambda: (ml.flush(), done.set())).start()
    assert not done.wait(0.3)  # 쓰는 중인 묶음이 끝나기 전에는 돌아오지 않는다
    go.set()
    assert done.wait(5) and t.join(5) is None
    assert len(list(tmp_path.glob("motion-*.jsonl"))) == 1
