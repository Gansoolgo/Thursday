"""한방 v2 앱 조작 (app/core/app_control.py, WBS 1.6 · PRD F9 · F6)."""

import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core import app_control as ac
from app.core.estop import is_stop_command
from app.core.eventlog import EventLog
from app.hw import hub as hb
from app.hw.mock_arm import MockSO101Arm
from app.hw.mock_camera import MockCamera

ROOT = Path(__file__).resolve().parents[1]


# ---------------- 문장 알아듣기 ----------------
@pytest.mark.parametrize(
    "text, kind, target, on",
    [
        ("다 연결해 줘", "connect_all", None, None),
        ("다 끊어 줘", "disconnect_all", None, None),
        ("기록 보여 줘", "goto", "log", None),
        ("그래프 보여 줘", "goto", "graph", None),
        ("설정 열어 줘", "goto", "settings", None),
        ("메인으로", "goto", "main", None),
        ("팔 1 토크 꺼 줘", "torque", "follower_a", False),
        ("팔 2 토크 켜 줘", "torque", "follower_b", True),
        ("원격조작 1 켜 줘", "teleop", "a", True),
        ("원격조작 2 꺼 줘", "teleop", "b", False),
        ("녹화 시작해 줘", "record_start", None, None),
        ("녹화 끝", "record_stop", None, None),
        ("사진 찍어 줘", "photo", None, None),
        # 말투 · 호출어 · 번호 말하는 법이 달라도
        ("써스데이, 다 연결해 줘.", "connect_all", None, None),
        ("Thursday 모두 연결해 주세요", "connect_all", None, None),
        ("연결 다 끊어", "disconnect_all", None, None),
        ("1번 팔 토크 꺼 줘", "torque", "follower_a", False),
        ("리더 2 토크 꺼 줘", "torque", "leader_b", False),
        ("팔로워 하나 토크 켜 줘", "torque", "follower_a", True),
        ("원격 조작 둘 켜 줘", "teleop", "b", True),
        ("2번 원격조작 꺼", "teleop", "b", False),
        ("메인 화면으로 돌아가 줘", "goto", "main", None),
        ("녹화 끝내 줘", "record_stop", None, None),
        ("사진 한 장 찍어 줘", "photo", None, None),
        ("토크 꺼 줘", "torque", None, False),  # 어느 팔인지는 되묻는다
        ("원격조작 꺼 줘", "teleop", None, False),
    ],
)
def test_app_phrases(text, kind, target, on):
    cmd = ac.parse(text)
    assert cmd is not None, text
    assert (cmd.kind, cmd.target, cmd.on) == (kind, target, on)


@pytest.mark.parametrize(
    "text",
    [
        "T 조각을 3번 칸에 놔 줘",
        "정리해 줘",
        "써스데이, 정리해 줘",
        "다 연결하고 정리해 줘",  # 섞인 말은 로봇 명령 길로 (PRD 5절)
        "팔 1 토크 꺼 줘 그리고 정리해",
        "팔 1 왼쪽으로 옮겨 줘",
        "빨간 블록 집어 줘",
        "녹화 멈춰",  # 정지 말 — 두뇌가 먼저 정지로 처리한다
        "정지 풀어 줘",  # 정지 풀기는 말로 하지 않는다
        "다 연결해 줄래?",
        "팔이 토크 꺼 줘",  # "이" 는 번호로 보지 않는다
        "써스데이",
        "",
    ],
)
def test_robot_and_other_sentences_are_not_app_commands(text):
    assert ac.parse(text) is None


def test_app_phrases_are_not_stop_words():
    """앱 조작 문장이 정지로 잘못 잡히지 않는다 ("녹화 끝" 을 고른 이유)."""
    for phrase in ac.PHRASES.values():
        assert not is_stop_command(phrase), phrase
        assert ac.parse(phrase) is not None, phrase


def test_needs_confirm_only_for_torque_off():
    assert ac.parse("팔 1 토크 꺼 줘").needs_confirm
    assert not ac.parse("팔 1 토크 켜 줘").needs_confirm
    assert not ac.parse("토크 꺼 줘").needs_confirm  # 대상이 없으면 묻지도 않음
    assert not ac.parse("다 끊어 줘").needs_confirm


def test_does_not_import_planner_gate_or_skills():
    code = (
        "import sys, app.core.app_control\n"
        "bad = [m for m in sys.modules if m.startswith(('app.ui', 'app.skills', 'streamlit'))]\n"
        "print(bad)"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == "[]"


# ---------------- 실행 ----------------
class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def hub(tmp_path):
    h = hb.Hub(
        arm_factory=lambda port, role, arm_id: MockSO101Arm(port, role, arm_id),
        cam_factory=lambda src: MockCamera(),
        find_ports=lambda: [],
        devices={"robots": {}, "cameras": {}},
        names_path=tmp_path / "names.yaml",
        pairs_path=tmp_path / "pairs.yaml",
        arm_hz=100.0,
        temp_s=0.05,
    )
    yield h
    h.close()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def app(hub, clock):
    return ac.AppControl(hub, eventlog=EventLog(clock=clock), clock=clock)


def wait_cancel(cancelled, timeout=2.0):
    end = time.time() + timeout
    while not cancelled() and time.time() < end:
        time.sleep(0.01)


def say(app, text):
    cmd = app.parse(text)
    assert cmd is not None, text
    return app.run(cmd)


def test_torque_off_waits_for_confirm(app, hub):
    hub.connect_arm("follower_a", "P1")
    arm = hub.arm("follower_a")
    r = say(app, "팔 1 토크 꺼 줘")
    assert r.asking and ac.CONFIRM_QUESTION in r.say
    assert arm.torque_on is True and ("torque", False) not in arm.calls
    done = app.confirm()
    assert done.ok and "껐어요" in done.say
    assert arm.torque_on is False
    assert app.pending is None and app.confirm() is None


def test_torque_off_cancelled_after_timeout(app, hub, clock):
    hub.connect_arm("follower_a", "P1")
    say(app, "팔 1 토크 꺼 줘")
    clock.t += 9.9
    assert app.expire() is None  # 아직 10초 안
    clock.t += 0.2
    r = app.expire()
    assert r is not None and not r.ok and "취소" in r.say
    assert app.confirm() is None
    assert hub.arm("follower_a").torque_on is True


def test_late_confirm_is_refused(app, hub, clock):
    hub.connect_arm("leader_a", "P1")
    hub.set_torque("leader_a", True)  # 리더는 토크가 풀린 채로 연결된다
    say(app, "리더 1 토크 꺼 줘")
    clock.t += 11
    r = app.confirm()  # expire() 를 부르기 전에 확인이 와도
    assert not r.ok and hub.arm("leader_a").torque_on is True


def test_cancel_and_new_command_drop_pending(app, hub):
    hub.connect_arm("follower_a", "P1")
    say(app, "팔 1 토크 꺼 줘")
    assert app.cancel() is not None and app.pending is None
    say(app, "팔 1 토크 꺼 줘")
    say(app, "기록 보여 줘")  # 새 조작이 오면 기다리던 확인은 취소 (질문 자리는 하나)
    assert app.pending is None and app.confirm() is None
    assert hub.arm("follower_a").torque_on is True


def test_torque_off_refused_while_job_runs(app, hub):
    hub.connect_arm("follower_a", "P1")
    hub.connect_arm("leader_a", "P2")
    hub.start_job("시험", lambda cancelled, _: wait_cancel(cancelled), heartbeat_s=None)
    r = say(app, "팔 1 토크 꺼 줘")
    assert not r.ok and not r.asking and "작업 중" in r.say
    assert say(app, "리더 1 토크 꺼 줘").asking  # 리더는 됨
    hub.stop_all()


def test_torque_needs_connected_arm_and_target(app):
    r = say(app, "팔 2 토크 켜 줘")
    assert not r.ok and "연결" in r.say
    r = say(app, "토크 꺼 줘")
    assert not r.ok and "어느 팔" in r.say and app.pending is None


def test_torque_on_runs_at_once(app, hub):
    hub.connect_arm("follower_b", "P1")
    hub.set_torque("follower_b", False, confirmed=True)
    r = say(app, "팔 2 토크 켜 줘")
    assert r.ok and not r.asking and hub.arm("follower_b").torque_on is True


def test_teleop_on_reports_reason_and_off_without_number(app, hub):
    r = say(app, "원격조작 1 켜 줘")
    assert not r.ok and "둘 다 연결" in r.say
    hub.connect_arm("leader_a", "P1")
    hub.connect_arm("follower_a", "P2")
    assert say(app, "원격조작 1 켜 줘").ok and hub.teleop.get("a")
    r = say(app, "원격조작 꺼 줘")
    assert r.ok and not hub.teleop.get("a") and not hub.teleop.get("b")
    assert not say(app, "원격조작 켜 줘").ok  # 번호 없이 켜기는 되묻기


def test_connect_all_counts_and_skips_unset(app, hub):
    r = say(app, "다 연결해 줘")
    # 설정이 비어 있다: 팔 4개 포트를 못 찾음(실패), 카메라 none 은 건너뜀
    assert not r.ok and "4개는 안 됐어요" in r.say and "외 1개" in r.say
    assert len(r.rows) == len(hb.ARM_SLOTS) + len(hb.CAM_SLOTS)
    r = say(app, "다 끊어 줘")
    assert r.ok and "토크는 그대로" in r.say


def test_goto_says_summary(app, clock):
    r = say(app, "기록 보여 줘")
    assert r.tab == "log" and "아직" in r.say
    app.eventlog.event("정리", "OK", {"asr": 1, "plan": 2, "gate": 3, "motion": 4})
    assert "정리, 완료" in say(app, "기록 보여 줘").say
    app.eventlog.add_temps("follower_a", [30.0, 41.4, None])
    r = say(app, "그래프 보여 줘")
    assert r.tab == "graph" and "41도" in r.say
    assert say(app, "설정 열어 줘").tab == "settings"
    assert say(app, "메인으로").tab == "main"


def test_record_without_and_with_recorder(app):
    r = say(app, "녹화 시작해 줘")
    assert not r.ok and "없어요" in r.say
    calls = []

    class Rec:
        def start(self):
            calls.append("start")
            return SimpleNamespace(ok=True, msg="")

        def stop(self):
            calls.append("stop")
            return SimpleNamespace(ok=True, msg="")

        def photo(self):
            calls.append("photo")
            return SimpleNamespace(ok=False, msg="위 카메라 없음")

    app.recorder = Rec()
    assert say(app, "녹화 시작해 줘").ok
    assert say(app, "녹화 끝").ok
    r = say(app, "사진 찍어 줘")
    assert not r.ok and "위 카메라 없음" in r.say
    assert calls == ["start", "stop", "photo"]


def test_app_commands_never_touch_motion(hub, clock):
    """모든 앱 조작(확인 포함)이 hub 의 연결 · 토크 · 원격조작 함수만 쓴다. 팔 움직이기 없음."""
    used: list[str] = []
    allowed = {"connect_all", "disconnect_all", "set_torque", "teleop_set", "arm", "busy"}

    class Spy:
        names_path = hub.names_path

        def __getattr__(self, name):
            used.append(name)
            return getattr(hub, name)

    hub.connect_arm("follower_a", "P1")
    hub.connect_arm("leader_a", "P2")
    app = ac.AppControl(Spy(), clock=clock)
    phrases = [p for k, p in ac.PHRASES.items() if k != "disconnect_all"]
    for phrase in [*phrases, ac.PHRASES["disconnect_all"]]:  # 끊기는 맨 끝에
        app.run(app.parse(phrase))
        app.confirm()
    assert set(used) <= allowed, set(used) - allowed
    assert "set_torque" in used and "teleop_set" in used


@pytest.mark.parametrize(
    "text", ["로그 좀 보여 줘", "설정 화면 켜 줘", "그래프 띄워 줘", "기록 좀 열어 줘"]
)
def test_screen_words_with_other_verbs(text):
    """시나리오 시험 (12/10): '좀' · '켜' · '띄워' 로 말해도 화면을 바꾼다."""
    assert ac.parse(text) is not None
