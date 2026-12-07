"""한방 v2 사건 기록(app/core/eventlog.py) 테스트 (작업 1.5)."""

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from app.core.eventlog import EventLog


class FakeClock:
    """테스트용 시계. 저절로 흐르지 않고 advance 로만 간다."""

    def __init__(self, start: float = 1_700_000_000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, sec: float) -> None:
        self.now += sec


LAT = {"asr": 100, "plan": 200, "gate": 5, "motion": 1000}


def test_step_shape_and_fsm():
    clock = FakeClock()
    log = EventLog(clock=clock)
    assert log.fsm == "IDLE"
    clock.advance(2.34)
    row = log.step("hear", "LISTEN", "노랑 블록 줘", ms=120, who="user")
    expected = {"at": 2.3, "k": "hear", "f": "LISTEN", "t": "노랑 블록 줘", "ms": 120}
    expected["who"] = "user"
    assert row == expected
    assert log.fsm == "LISTEN"
    second = log.step("say", "IDLE", "끝")
    assert second["ms"] is None
    assert log.steps() == [row, second]
    assert log.fsm == "IDLE"


def test_steps_last():
    log = EventLog(clock=FakeClock())
    for i in range(5):
        log.step("act", "RUN", f"줄{i}")
    assert [s["t"] for s in log.steps(last=2)] == ["줄3", "줄4"]
    assert len(log.steps(last=100)) == 5
    assert log.steps(last=0) == []


@pytest.mark.parametrize(
    ("res", "kind", "important"),
    [
        ("OK", "완료", True),
        ("HOLD", "보류", True),
        ("FAILED", "보류", True),
        ("UNAVAILABLE", "보류", True),
        ("ESTOP", "정지", True),
        ("STOPPED", "정지", True),
        ("REJECT", "거절", True),
        ("ASK", None, False),
        ("CANCEL", None, False),
        ("SOMETHING_ELSE", None, False),
    ],
)
def test_event_classification(res, kind, important):
    log = EventLog(clock=FakeClock())
    ev = log.event("노랑 블록", res, dict(LAT), asked=1)
    assert ev["kind"] == kind
    assert ev["important"] is important
    assert ev["res"] == res
    assert ev["asked"] == 1
    assert set(ev) == {"t", "label", "res", "lat", "total", "asked", "important", "kind"}


def test_event_time_format():
    clock = FakeClock()
    log = EventLog(clock=clock)
    ev = log.event("x", "OK", dict(LAT))
    assert ev["t"] == time.strftime("%H:%M:%S", time.localtime(clock.now))


def test_event_total():
    log = EventLog(clock=FakeClock())
    assert log.event("a", "OK", dict(LAT))["total"] == 1305
    # None 인 단계는 건너뛰고 더한다
    lat_b = {"asr": None, "plan": 200, "gate": None, "motion": 50}
    assert log.event("b", "OK", lat_b)["total"] == 250
    # motion 이 None 이면 total 은 None
    lat_c = {"asr": 100, "plan": 200, "gate": 5, "motion": None}
    assert log.event("c", "FAILED", lat_c)["total"] is None
    assert log.event("d", "FAILED", {"asr": 100})["total"] is None


def test_event_copies_lat():
    log = EventLog(clock=FakeClock())
    lat = dict(LAT)
    ev = log.event("a", "OK", lat)
    lat["asr"] = 999
    assert ev["lat"]["asr"] == 100


def test_events_important_only():
    log = EventLog(clock=FakeClock())
    log.event("a", "OK", dict(LAT))
    log.event("b", "ASK", dict(LAT))
    log.event("c", "REJECT", dict(LAT))
    log.event("d", "CANCEL", dict(LAT))
    assert [e["label"] for e in log.events()] == ["a", "b", "c", "d"]
    assert [e["label"] for e in log.events(important_only=True)] == ["a", "c"]


def test_stage_times():
    log = EventLog(clock=FakeClock())
    log.event("a", "OK", dict(LAT))
    log.event("b", "HOLD", {"asr": 10, "plan": None, "gate": 2, "motion": None})
    assert log.stage_times() == [
        {"label": "a", "asr": 100, "plan": 200, "gate": 5, "motion": 1000},
        {"label": "b", "asr": 10, "plan": None, "gate": 2, "motion": None},
    ]


def test_temps_accumulate_and_max():
    clock = FakeClock()
    log = EventLog(clock=clock)
    log.add_temps("follower_a", [30.0, 41.5, None], t=1.0)
    log.add_temps("follower_a", [None, None], t=2.0)
    log.add_temps("follower_b", [35.0])
    temps = log.temps()
    assert temps["follower_a"] == [
        {"t": 1.0, "max": 41.5, "temps": [30.0, 41.5, None]},
        {"t": 2.0, "max": None, "temps": [None, None]},
    ]
    assert temps["follower_b"] == [{"t": clock.now, "max": 35.0, "temps": [35.0]}]


def test_temps_limit_drops_oldest_per_slot():
    log = EventLog(clock=FakeClock(), temp_points=3)
    for i in range(5):
        log.add_temps("follower_a", [float(i)], t=float(i))
    log.add_temps("follower_b", [9.0], t=0.0)
    temps = log.temps()
    assert [p["t"] for p in temps["follower_a"]] == [2.0, 3.0, 4.0]
    assert len(temps["follower_b"]) == 1


def test_temps_not_written_to_file(tmp_path: Path):
    log = EventLog(log_dir=tmp_path, clock=FakeClock())
    log.add_temps("follower_a", [30.0], t=1.0)
    assert list(tmp_path.iterdir()) == []


def test_jsonl_lines(tmp_path: Path):
    clock = FakeClock()
    log = EventLog(log_dir=tmp_path / "logs", clock=clock)
    step = log.step("hear", "LISTEN", "노랑 블록 줘", ms=12)
    ev = log.event("노랑 블록", "OK", dict(LAT), asked=1)
    files = list((tmp_path / "logs").glob("*.jsonl"))
    assert len(files) == 1
    assert files[0].stem == time.strftime("%Y-%m-%d", time.localtime(clock.now))
    raw = files[0].read_text(encoding="utf-8")
    assert "노랑 블록" in raw  # ensure_ascii=False
    lines = [json.loads(x) for x in raw.splitlines()]
    assert lines == [{"type": "step", **step}, {"type": "event", **ev}]
    assert log.write_error is None


def test_jsonl_appends_to_same_day(tmp_path: Path):
    EventLog(log_dir=tmp_path, clock=FakeClock()).step("act", "RUN", "a")
    EventLog(log_dir=tmp_path, clock=FakeClock()).step("act", "RUN", "b")
    (path,) = tmp_path.glob("*.jsonl")
    assert len(path.read_text(encoding="utf-8").splitlines()) == 2


def test_write_failure_keeps_running(tmp_path: Path):
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("파일이라 폴더를 못 만든다", encoding="utf-8")
    log = EventLog(log_dir=blocker / "logs", clock=FakeClock())
    row = log.step("act", "RUN", "계속 돈다")
    ev = log.event("a", "OK", dict(LAT))
    assert log.steps() == [row]
    assert log.events() == [ev]
    assert log.fsm == "RUN"
    assert log.write_error  # 마지막 오류 문장이 남는다


def test_threads_write_all_lines(tmp_path: Path):
    log = EventLog(log_dir=tmp_path, clock=FakeClock())
    n_threads, per_thread = 8, 25

    def work(i: int) -> None:
        for j in range(per_thread):
            log.step("act", "RUN", f"{i}-{j}")
            log.event(f"{i}-{j}", "OK", dict(LAT))
            log.add_temps("follower_a", [30.0], t=float(j))

    threads = [threading.Thread(target=work, args=(i,)) for i in range(n_threads)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    total = n_threads * per_thread
    assert len(log.steps()) == total
    assert len(log.events()) == total
    assert len(log.temps()["follower_a"]) == total
    (path,) = tmp_path.glob("*.jsonl")
    lines = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == total * 2
    assert sum(1 for x in lines if x["type"] == "step") == total
    assert sum(1 for x in lines if x["type"] == "event") == total


def test_eventlog_does_not_import_streamlit():
    """eventlog 를 불러와도 streamlit 이 따라 들어오지 않는다 (직접 · 간접 모두)."""
    code = (
        "import sys, app.core.eventlog; "
        "bad = [m for m in sys.modules if m == 'streamlit' or m.startswith('streamlit.')]; "
        "sys.exit(1 if bad else 0)"
    )
    root = Path(__file__).resolve().parent.parent
    result = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_unserializable_extra_value_does_not_stop(tmp_path):
    """JSON 으로 못 바꾸는 값이 와도 멈추지 않고 글자로 쓴다 (합칠 때 더함)."""
    from app.core.eventlog import EventLog

    log = EventLog(tmp_path)
    log.step("act", "EXECUTE", "실행", extra={1, 2})
    assert log.write_error is None
    assert len(list(tmp_path.glob("*.jsonl"))) == 1


# ---------------- 코덱스 리뷰 R5 (B2) ----------------
def test_r5_unserializable_extras_are_made_plain_json_in_memory_and_file(tmp_path):
    """[R5-F4] 순환 참조 · 튜플 키 · NaN 도 멈추지 않고, 메모리와 파일 모두 엄격한 JSON 이다."""
    import json

    log = EventLog(tmp_path)
    loop: list = []
    loop.append(loop)
    row = log.step("k", "f", "t", ms=float("nan"), a=loop, b={(1, 2): 3}, c={5, 7})
    assert row["ms"] is None and row["b"] == {"(1, 2)": 3}
    json.dumps(row, allow_nan=False)  # 화면 · 기록 API 의 엄격한 직렬화도 통과
    assert log.write_error is None
    line = next(tmp_path.glob("*.jsonl")).read_text(encoding="utf-8").splitlines()[-1]
    assert json.loads(line)["ms"] is None


def test_r5_new_record_starts_on_its_own_line_after_a_truncated_last_line(tmp_path):
    """[R5-F13] 마지막 줄이 잘려 줄바꿈이 없어도 새 기록은 독립된 줄이다."""
    import json
    import time

    path = tmp_path / f"{time.strftime('%Y-%m-%d')}.jsonl"
    path.write_text('{"type": "step", "k": "tru', encoding="utf-8")
    log = EventLog(tmp_path)
    log.step("k", "f", "새 줄")
    log.step("k", "f", "둘째 줄")
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3 and json.loads(lines[1])["t"] == "새 줄"
    assert json.loads(lines[2])["t"] == "둘째 줄"


def test_r5_recent_steps_returns_only_the_tail_without_changing_results():
    """[R5-F15] steps(last=n) 는 끝 n 줄 그대로, 0 이하는 빈 목록."""
    log = EventLog()
    for i in range(50):
        log.step("k", "f", str(i))
    assert [r["t"] for r in log.steps(last=3)] == ["47", "48", "49"]
    assert log.steps(last=0) == [] and len(log.steps()) == 50


def test_r5_line_end_is_rechecked_after_a_failed_partial_write(tmp_path, monkeypatch):
    """[R5-F14'] 쓰기가 일부만 되고 실패한 뒤의 다음 기록도 잘린 줄에 붙지 않는다."""
    import json
    import time
    from pathlib import Path

    path = tmp_path / f"{time.strftime('%Y-%m-%d')}.jsonl"
    log = EventLog(tmp_path)
    log.step("k", "f", "첫째")

    real_open = Path.open
    state = {"fail": True}

    class Half:
        def __init__(self, fh):
            self.fh = fh

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.fh.close()
            return False

        def write(self, text):
            if state["fail"]:
                self.fh.write(text[: len(text) // 2])  # 일부만 쓰고
                self.fh.flush()
                raise OSError("디스크 가득")
            return self.fh.write(text)

    def fake_open(self, *a, **kw):
        fh = real_open(self, *a, **kw)
        return Half(fh) if self == path and "a" in (a[0] if a else kw.get("mode", "")) else fh

    monkeypatch.setattr(Path, "open", fake_open)
    log.step("k", "f", "깨질 줄")
    assert log.write_error
    state["fail"] = False
    log.step("k", "f", "다음 줄")
    monkeypatch.undo()
    lines = path.read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[-1])["t"] == "다음 줄"
