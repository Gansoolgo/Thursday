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
