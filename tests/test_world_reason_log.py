# ruff: noqa: F811, F401  (test_brain_v2 의 fixture 를 가져다 쓴다)
"""작업대 보기가 결과를 못 낸 까닭 기록 — 콜백 · 실행 연결 · 녹화 · 요약 스크립트.

mock 팔 · 가짜 화면 · 가짜 분할로만 돈다. 실제 장치는 열지 않는다 (AGENTS 3 · 4번).
"""

import json
import sys
import time
from pathlib import Path

from test_brain_v2 import hub
from test_recorder_v2 import lines, record
from test_world_loop_v2 import ARMS_OK, Feed, Seg, loop_of

from app.core import recorder as rc
from app.core import world_loop as wl
from app.core.config_v2 import load
from app.core.eventlog import EventLog
from app.ui.v2 import runtime
from app.vision import world_state as vw
from app.vision.world_state import VisionResult

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "spikes"))
import world_reason_summary as summary  # noqa: E402


def noted_loop(**kw):
    got: list = []
    feed, seg = Feed(), Seg()
    loop = loop_of(feed, seg, on_reason=lambda r, i: got.append((r, i)), **kw)
    return loop, feed, seg, got


# ---------------- WorldLoop 콜백 ----------------
def test_callback_only_on_change_and_none_once_when_back():
    loop, feed, seg, got = noted_loop()
    loop.step()
    assert got == []  # 처음부터 정상
    feed.drop()
    loop.step()
    loop.step()
    assert len(got) == 1 and "화면이 없어요" in got[0][0] and got[0][1]["src"] == "loop"
    feed.new()
    loop.step()
    back_t = feed.t
    feed.new()
    loop.step()
    assert len(got) == 2 and got[1][0] is None
    info = got[1][1]
    assert info["valid"] is True and info["objects"] == 1 and info["frame_t"] == back_t
    assert isinstance(info["ms"], int)


def test_changing_numbers_are_one_reason_with_counts_and_seconds():
    loop, feed, seg, got = noted_loop(max_age_s=5.0)
    seg.slow = lambda: setattr(feed, "now", feed.now + 6.0)
    for _ in range(3):  # 계산이 늘 느림 (ms 는 매번 달라도 같은 까닭)
        feed.new()
        loop.step()
    assert len(got) == 1 and "느려서" in got[0][0]
    assert got[0][1]["objects"] == 1 and got[0][1]["valid"] is True
    ((kind, total),) = loop.status()["reasons"].items()
    assert "# ms" in kind and total["n"] == 1 and total["s"] > 10
    seg.slow = None
    feed.new()
    loop.step()
    done = loop.status()["reasons"][kind]["s"]
    feed.now += 100
    assert loop.status()["reasons"][kind]["s"] == done  # 정상이 된 뒤에는 늘지 않는다


def test_untrusted_result_is_grouped_by_the_cause_note():
    notes = ["soma_x_0 점수 0.41 < 0.6 → 뺌", "a", "b", "S3 칸에 확실하지 않은 검출 soma_x_0 → ..."]
    reason = "못 믿는 화면: " + " · ".join(notes[:3])  # 원인 note 가 앞 3개 밖이어도
    assert wl.reason_kind(reason, notes) == "못 믿는 화면: 칸에 확실하지 않은 검출"
    state = {"slot": "S1"}

    def build(rgb, *, timestamp, slot_filter):
        n = f"{state['slot']} 칸에 확실하지 않은 검출 soma_x_0 → 칸이 빈지 몰라 valid=False"
        return VisionResult({"valid": False, "objects": [], "timestamp": timestamp}, notes=[n])

    got: list = []
    feed = Feed()
    loop = wl.WorldLoop(
        frame=feed, build=build, wall=lambda: feed.now, on_reason=lambda r, i: got.append(i)
    )
    for slot in ("S1", "S1", "S2"):
        state["slot"] = slot
        feed.new()
        loop.step()
    assert len(got) == 2  # 칸이 바뀌면 새 줄, 횟수는 같은 까닭 하나
    assert got[1]["notes"][0].startswith("S2")
    assert [v["n"] for v in loop.status()["reasons"].values()] == [1]


def test_callback_error_does_not_stop_the_loop():
    def boom(reason, info):
        raise RuntimeError("기록 실패")

    feed, seg = Feed(), Seg()
    loop = loop_of(feed, seg, on_reason=boom)
    feed.drop()
    assert loop.step() is True
    feed.new()
    assert loop.step() is True and loop.latest()["valid"] is True


def test_read_time_block_is_noted_without_changing_the_result():
    extras = {"now": ARMS_OK}
    loop, feed, seg, got = noted_loop(extras=lambda: extras["now"])
    loop.step()
    assert loop.latest()["valid"] is True and loop.why() is None
    moving = {"follower_1": {"state": "MOVING", "calibrated": True, "holding": None}}
    extras["now"] = dict(ARMS_OK, robots=moving)
    assert loop.latest()["valid"] is False and loop.latest()["valid"] is False
    assert "MOVING" in loop.why()
    extras["now"] = ARMS_OK
    assert loop.latest()["valid"] is True
    assert [(i["src"], i["kind"] is None) for _, i in got] == [("read", False), ("read", True)]
    assert got[0][1]["robots"] == {"follower_1": "MOVING"}
    feed.now += 60  # 결과가 낡음 → latest() 는 None, 까닭은 남는다
    assert loop.latest() is None and "오래돼" in loop.why()


# ---------------- 실행 연결 ----------------
def test_runtime_writes_world_lines_without_moving_steps(hub, monkeypatch, tmp_path):
    monkeypatch.setattr(vw, "load_top_h", lambda cfg=None: (None, None, "카메라 보정 파일 없음"))
    monkeypatch.setattr(runtime, "_top_frame", lambda h: (Feed().rgb, time.time()))
    assert hub.connect_cam("top", "usb:4").ok
    b = runtime.build_brain(
        load(), hub, log_dir=tmp_path / "log", record_dir=tmp_path,
        world=runtime.build_world(load(), hub, mock=False),
    )  # fmt: skip
    steps, fsm = b.log.steps(), b.log.fsm
    assert b.world_loop.step() is False
    assert b.log.steps() == steps and b.log.fsm == fsm  # 6단계 표시는 그대로
    (path,) = (tmp_path / "log").glob("*.jsonl")
    row = json.loads(path.read_text(encoding="utf-8").splitlines()[-1])
    assert row["type"] == "world" and row["src"] == "loop" and "보정 파일 없음" in row["reason"]
    assert {"at", "time", "kind", "frame_t", "ms", "valid", "notes", "objects"} <= set(row)
    assert "보정 파일 없음" in b.recorder.world_reason()


def test_eventlog_note_is_file_only(tmp_path):
    log = EventLog(log_dir=tmp_path)
    log.note("world", {"reason": None})
    assert log.steps() == [] and log.events() == [] and log.fsm == "IDLE"


# ---------------- 녹화 ----------------
def test_recorder_writes_current_world_reason(tmp_path):
    _, _, _, d = record(tmp_path, n=1, world_reason=lambda: "팔이 움직이는 중")
    assert lines(d)[0]["world_reason"] == "팔이 움직이는 중"


def test_recorder_survives_failing_world_reason(tmp_path):
    def boom():
        raise RuntimeError("x")

    _, _, meta, d = record(tmp_path, n=1, world_reason=boom)
    assert meta["lines"] == 1 and lines(d)[0]["world_reason"] == rc.NO_WORLD


# ---------------- 요약 스크립트 ----------------
def world(at, kind, src="loop", **kw):
    return {"type": "world", "at": at, "src": src, "kind": kind, "reason": kind, **kw}


def step(at, text, k="act"):
    return {"type": "step", "at": at, "k": k, "f": "HOLD", "t": text}


ROWS = [
    world(0.1, None, start=True),
    world(2.0, "3프레임"),
    step(3.0, "실행 안 함: 작업대 칸 상태를 아직 몰라요."),
    step(3.1, '로봇 말: "지금은 움직이지 않을게요. 작업대 칸 상태를 아직 몰라요."', "say"),
    world(5.0, None),
    step(9.0, "안전 검사: REJECT — 1번 STATE_INVALID", "gate"),
    {"type": "event", "t": "10:00:00", "res": "REJECT"},
    world(10.0, "팔 움직임"),
    step(14.0, "관계없는 줄"),
    world(0.2, None, start=True),
    world(1.0, "읽을 때 MOVING", src="read"),
    step(1.5, "안전 검사: REJECT — 1번 STATE_INVALID", "gate"),
]


def test_summary_counts_seconds_and_blocks():
    s = summary.summarize(ROWS)
    assert s["runs"] == 2
    assert s["loop"] == {"3프레임": [1, 3.0], "팔 움직임": [1, 4.0]}
    assert s["read"] == {"읽을 때 MOVING": 1}
    first, second, third = s["blocks"]
    assert first["view"] == "3프레임" and first["for_s"] == 1.0
    assert second["view"] == summary.OK and second["last"] == ("3프레임", 4.0)
    assert third["run"] == 2 and third["last"] is None and third["read"] == "읽을 때 MOVING"


def test_summary_reads_file_skips_broken_lines(tmp_path, capsys):
    p = tmp_path / "2026-12-09.jsonl"
    text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in ROWS)
    p.write_text(text + '{"type": "wor', encoding="utf-8")
    assert summary.main([str(p)]) == 0
    out = capsys.readouterr().out
    assert "[막힌 때] 3번" in out and "못 읽은 줄 1개" in out
    assert summary.main([str(tmp_path / "없음.jsonl")]) == 2
