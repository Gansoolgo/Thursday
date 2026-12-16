"""파이 5 정지 경로 측정 도구 (firmware/pico_estop/tools/pi_probe/pi_bench.py) — 장치 없이."""

import math
import sys
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "firmware" / "pico_estop" / "tools" / "pi_probe")
)
import pi_bench as pb  # noqa: E402


def test_parse_cmdline_keeps_rt_keys_only():
    text = "console=tty1 root=PARTUUID=x rootwait isolcpus=3 nohz_full=3 rcu_nocbs=3 quiet"
    assert pb.parse_cmdline(text) == {"isolcpus": "3", "nohz_full": "3", "rcu_nocbs": "3"}
    assert pb.parse_cmdline("") == {}


def test_is_rt_kernel():
    assert pb.is_rt_kernel("#1 SMP PREEMPT_RT Debian", None)
    assert pb.is_rt_kernel("#1 SMP PREEMPT", "1\n")
    assert not pb.is_rt_kernel("#1 SMP PREEMPT Debian", "0")
    assert not pb.is_rt_kernel("#1 SMP PREEMPT", None)


def test_parse_probe_line():
    ev = pb.parse_probe_line("3,7,1000,61000,95000,60.0,34.0\n")
    assert ev == {
        "seq": 3,
        "line_seqno": 7,
        "edge_ns": 1000,
        "wake_ns": 61000,
        "written_ns": 95000,
        "wake_us": 60.0,
        "write_us": 34.0,
    }
    for junk in (
        "seq,line_seqno,edge_ns,wake_ns,written_ns,wake_us,write_us",
        "READY",
        "# chip=x",
        "",
    ):
        assert pb.parse_probe_line(junk) is None


def test_summarize_us_nearest_rank():
    s = pb.summarize_us([float(v) for v in range(1, 1001)])  # 1..1000
    assert s["n"] == 1000
    assert s["median"] in (500.0, 501.0)
    assert s["p99"] == 990.0
    assert s["p999"] == 999.0
    assert s["max"] == 1000.0
    assert pb.summarize_us([]) == {"n": 0}
    assert math.isnan(pb.percentile([], 0.5))


def test_trial_rows_leave_missing_blank():
    probe = {"seq": 5, "wake_us": 42.0, "write_us": 30.5}
    rows = pb.trial_rows(5, probe, {"follower_1": 1500}, ["follower_1", "follower_2"])
    assert rows[0] == {
        "trial": 5,
        "arm": "follower_1",
        "pico_dt_us": 1500,
        "pi_wake_us": 42.0,
        "pi_write_us": 30.5,
        "probe_seq": 5,
    }
    assert rows[1]["pico_dt_us"] == ""  # Pico 기록 없음 → 지어내지 않음
    none = pb.trial_rows(6, None, {}, ["follower_1"])
    assert none[0]["pi_wake_us"] == "" and none[0]["probe_seq"] == ""
