"""joint_step_test 의 버티기 (--hold, 12/16): 가짜 팔로만 본다. 실제 팔은 움직이지 않는다."""

from types import SimpleNamespace

import numpy as np
import pytest

from spikes import joint_step_test as js
from spikes import wrist_ref_capture as rc

BASE = [0.0, 10.0, 20.0, 30.0, 40.0]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += s


class FakeArm:
    """관절은 명령 그대로 (+ 조금씩 쌓이는 오차 drift), 온도는 temps 순서대로."""

    error = ""

    def __init__(self, temps, drift=0.0, fail_after=None):
        self.temps, self.drift, self.fail_after = list(temps), drift, fail_after
        self.reads = 0
        self.motor_reads = 0

    def read_joints(self):
        self.reads += 1
        if self.fail_after is not None and self.reads > self.fail_after:
            return None
        return [v + self.drift * self.reads for v in BASE] + [40.0]

    def read_motors(self):
        i = min(self.motor_reads, len(self.temps) - 1)
        self.motor_reads += 1
        return [SimpleNamespace(name="elbow_flex", load_pct=9.0, temp_c=self.temps[i])]


def kin():
    return SimpleNamespace(tip=lambda q: np.array([100.0, 200.0, 50.0 + q[1]]))


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(js.time, "time", c.time)
    monkeypatch.setattr(js.time, "sleep", c.sleep)
    return c


def test_hold_samples_every_interval_until_the_time_is_up(clock):
    out = js.hold_samples(FakeArm([30]), kin(), BASE, 60.0, every=15.0)
    assert [round(r["t_s"]) for r in out][-1] >= 60
    assert len(out) == 4  # 15 · 30 · 45 · 60 초
    assert all(r["tip_z"] == pytest.approx(60.0) for r in out)
    assert all("stopped" not in r for r in out)


def test_hold_records_error_growing_over_time(clock):
    out = js.hold_samples(FakeArm([30], drift=0.05), kin(), BASE, 45.0, every=15.0)
    first, last = out[0]["err"][0], out[-1]["err"][0]
    assert last > first > 0  # 쌓이는 오차가 기록에 보인다


def test_hold_stops_when_a_motor_is_too_hot(clock):
    arm = FakeArm([40, 48, js.HOLD_STOP_TEMP_C, 60])
    out = js.hold_samples(arm, kin(), BASE, 600.0, every=15.0)
    assert len(out) == 3  # 55°C 에서 그만둔다 (600초를 채우지 않음)
    assert "그만둠" in out[-1]["stopped"]


def test_hold_stops_when_the_arm_cannot_be_read(clock):
    with pytest.raises(rc.Stop, match="관절 읽기 실패"):
        js.hold_samples(FakeArm([30], fail_after=0), kin(), BASE, 30.0, every=15.0)


def test_hold_summary_prints_first_and_last(capsys):
    hold = [
        {
            "t_s": 15.0,
            "err": [0.1] * 5,
            "tip_z": 75.0,
            "jitter": [0.0] * 5,
            "motors": {"temp": {"a": 27.0}},
        },
        {
            "t_s": 180.0,
            "err": [0.3] * 5,
            "tip_z": 74.2,
            "jitter": [0.4, 0, 0, 0, 0],
            "motors": {"temp": {"a": 33.0}},
        },
    ]
    js.hold_summary(hold)
    out = capsys.readouterr().out
    assert "180초" in out and "처음 27 → 끝 33" in out and "처음 75.0 → 끝 74.2" in out
