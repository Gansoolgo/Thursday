"""spikes/mark_joints.py 끝내기 질문 (Codex R-F8, 12/11) — 가짜 팔로, 장치 없이."""

import threading

from spikes import mark_joints as mj


class FakeBus:
    def __init__(self):
        self.writes = []

    def sync_read(self, what):
        return {"shoulder_pan": 1.0}

    def sync_write(self, what, values):
        self.writes.append((what, values))


class FakeArm:
    def __init__(self):
        self.lock = threading.RLock()
        self.bus = FakeBus()
        self.torque_calls = []
        self.error = ""

    def torque(self, on):
        self.torque_calls.append(on)
        return True


def _answers(monkeypatch, *answers):
    it = iter(answers)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(it))


def test_typo_asks_again_and_n_keeps_torque_off(monkeypatch):
    arm = FakeArm()
    _answers(monkeypatch, "q", "no", "n")
    mj.hold_here(arm)
    assert arm.bus.writes == [] and arm.torque_calls == []


def test_blank_enter_holds_here_then_turns_torque_on(monkeypatch):
    arm = FakeArm()
    _answers(monkeypatch, "x", "")
    mj.hold_here(arm)
    assert arm.bus.writes == [("Goal_Position", {"shoulder_pan": 1.0})]
    assert arm.torque_calls == [True]


def test_folder_failure_ends_before_the_torque_is_touched(monkeypatch, tmp_path):
    """Codex R-NEW2: 저장 폴더를 못 만들면 토크를 끄기 전에 끝낸다 (팔을 받친 채 끝나지 않게)."""
    made = []

    class Arm(FakeArm):
        ok = True

        def __init__(self, *a):
            super().__init__()
            made.append(self)
            self.closed = False

        def connect(self):
            return "연결됨"

        def close(self):
            self.closed = True

    blocker = tmp_path / "file.txt"
    blocker.write_text("x")
    monkeypatch.setattr(mj, "SO101Arm", Arm)
    monkeypatch.setattr(mj, "OUT_DIR", blocker / "sub")  # 파일 아래 폴더 → 만들기 실패
    monkeypatch.setattr("sys.argv", ["mark_joints", "--port", "COM0", "--id", "f1", "--free"])
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    assert mj.main() == 1
    (arm,) = made
    assert arm.torque_calls == [] and arm.closed
