"""한방 v2 화면에 소마 큐브 판독 결과 — PR-A: 판독 돌리기 (#235).

CubeLoop 가 1초마다 위 · 옆 카메라 화면을 CubeLive 에 넣고, 서버가 그 결과를 상태 소식
(snapshot["cube"]) 에 붙인다. 가짜 장비(Mock)는 SampleCube 가 정해진 순서로 가짜 보고를 낸다.
실제 카메라 · 팔은 쓰지 않는다.
"""

from __future__ import annotations

import json
import time

import numpy as np
import pytest
from test_server_v2 import CFG, brain, hub, make_client, parts, wait_until  # noqa: F401

from app.core import soma
from app.ui.v2 import cube, runtime
from app.vision import cube_live as cl

SOL = soma.solutions()[0]


class FakeLive:
    """CubeLive 흉내: step 을 부른 횟수를 세고, 정해진 보고를 낸다."""

    def __init__(self, state=None):
        self.calls = 0
        self.state = dict(state or {})
        self.log = [(0.0, "읽음 L")]

    def step(self, top, depth, side, t):
        self.calls += 1
        order = [p[5:].upper() for p in self.state]
        return cl.CubeReport(
            dict(self.state), order, None, None, cl.ways_left(self.state), "reading"
        )


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def frames_at(clock, age=0.0):
    """(위 색, 위 깊이, 옆 색, 받은 시각) — age 초 전에 받은 화면."""
    rgb = np.zeros((4, 4, 3), np.uint8)
    depth = np.zeros((4, 4), np.uint16)
    return lambda: (rgb, depth, rgb, clock() - age)


def first_piece():
    p = sorted(SOL)[0]
    return {p: SOL[p]}


def test_loop_reads_fresh_frame():
    """팔이 멈춰 있고 화면이 새것이면 한 번 읽고, 보고를 status 에 낸다."""
    clock, live = Clock(), FakeLive(first_piece())
    loop = cube.CubeLoop(frames=frames_at(clock), make_live=lambda: live, wall=clock)
    loop.step_once()
    st = loop.status()
    assert live.calls == 1 and st["on"] is True
    assert cl.CubeReport.from_dict(st["report"]).pieces == live.state
    assert st["log"] == ["읽음 L"]


def test_loop_reads_even_while_arms_move():
    """팔이 움직여도 계속 읽는다 (12/16). 큐브 위 팔 · 손은 판독기가 손으로 보고 건너뛴다."""
    clock, live = Clock(), FakeLive(first_piece())
    loop = cube.CubeLoop(frames=frames_at(clock), make_live=lambda: live, wall=clock)
    assert "moving" not in cube.CubeLoop.__init__.__code__.co_varnames
    loop.step_once()
    assert live.calls == 1 and loop.status()["reason"] is None
    assert loop.period_s == 0.5


def test_empty_cube_shows_the_drawn_opening_and_keeps_it(monkeypatch):
    """빈 큐브 화면은 화면 가중치로 뽑은 첫 조각 하나만 보이고, 다시 그려도 그대로다 (12/16)."""
    from app.core import assembly as asm

    seen = []

    def draw(counts, previous):
        seen.append((dict(counts), previous))
        return "soma_t"

    monkeypatch.setattr(asm, "_opening_piece", draw)
    clock, live = Clock(), FakeLive({})
    loop = cube.CubeLoop(frames=frames_at(clock), make_live=lambda: live, wall=clock)
    loop.step_once()
    for _ in range(3):
        st = loop.status()
        assert [m["piece"] for m in st["next"]] == ["T"]
    assert len(seen) == 1
    ways = {"soma_" + m["piece"].lower(): m["ways"] for m in cube.next_moves({}, keep=7)}
    assert seen[0] == (ways, None)  # 가중치 = 빈 큐브 화면 순위의 해답 수
    # 팔이 T 를 못 집으면 집을 수 있는 것 안에서 다시 뽑고 화면도 바뀐다
    monkeypatch.setattr(asm, "_opening_piece", lambda counts, previous: sorted(counts)[0])
    assert loop.opening({"soma_l", "soma_v"}) == "soma_l"
    assert [m["piece"] for m in loop.status()["next"]] == ["L"]


def test_opening_is_drawn_again_after_the_first_piece_is_placed(monkeypatch):
    """첫 조각이 큐브에 놓이면 뽑아 둔 것을 지우고, 다음 빈 큐브는 지난 첫 조각을 덜 뽑는다."""
    from app.core import assembly as asm

    prev = []
    monkeypatch.setattr(asm, "_opening_piece", lambda c, p: prev.append(p) or "soma_l")
    clock, live = Clock(), FakeLive({})
    loop = cube.CubeLoop(frames=frames_at(clock), make_live=lambda: live, wall=clock)
    assert loop.opening() == "soma_l"
    live.state = first_piece()
    clock.t += 1.0
    loop.step_once()
    assert loop._opening is None and loop._last_opening == next(iter(first_piece()))
    assert loop.opening() == "soma_l" and prev == [None, next(iter(first_piece()))]


def test_state_changes_are_noted_once_each():
    """판독 상태가 바뀔 때만 기록에 한 줄 (같은 상태를 다시 읽으면 남기지 않는다, 12/16)."""
    clock, live = Clock(), FakeLive(first_piece())
    loop = cube.CubeLoop(frames=frames_at(clock), make_live=lambda: live, wall=clock)
    notes = []
    loop.on_note = notes.append
    loop.step_once()
    clock.t += 1
    loop.step_once()
    assert len(notes) == 1 and live.calls == 2
    assert notes[0]["shown"] == "자리 보임" and notes[0]["status"] == "reading"
    assert notes[0]["next"] and notes[0]["order"] == [p[5:].upper() for p in first_piece()]
    live.state = {}
    clock.t += 1
    loop.step_once()
    assert len(notes) == 2 and notes[1]["order"] == []


def test_note_says_why_nothing_is_shown():
    clock, live = Clock(), FakeLive(first_piece())
    loop = cube.CubeLoop(frames=frames_at(clock), make_live=lambda: live, wall=clock)
    loop.step_once()
    loop.delivery_queue = lambda: ("soma_x",)  # 놓을 해답이 없는 조각
    assert loop.snapshot()["shown"] == "놓을 해답 없음 (빈칸)"
    loop.report = cl.CubeReport.from_dict({**loop.report.to_dict(), "status": "hand"})
    assert loop.snapshot()["shown"] == "불확실 (자리 안 보임)"
    clock.t += 10  # 화면이 낡았다
    assert loop.snapshot()["shown"] == "불확실 (자리 안 보임)"


def test_a_broken_note_does_not_stop_reading():
    clock, live = Clock(), FakeLive(first_piece())
    loop = cube.CubeLoop(frames=frames_at(clock), make_live=lambda: live, wall=clock)
    loop.on_note = lambda snap: 1 / 0
    loop.step_once()
    assert live.calls == 1 and loop.report is not None


def test_loop_skips_stale_frame():
    """화면이 오래됐으면(카메라 멈춤) 읽지 않고 이유를 남긴다."""
    clock, live = Clock(), FakeLive()
    loop = cube.CubeLoop(
        frames=frames_at(clock, age=10.0), make_live=lambda: live, max_age_s=3.0, wall=clock
    )
    loop.step_once()
    assert live.calls == 0
    assert "화면" in loop.status()["reason"]


def test_loop_off_without_calibration():
    """보정 · 색표가 없으면 꺼진 상태(on False)와 이유만 남고, 예외로 죽지 않는다."""

    def missing():
        raise FileNotFoundError("calib.json 이 없어요")

    clock = Clock()
    loop = cube.CubeLoop(frames=frames_at(clock), make_live=missing, wall=clock)
    loop.step_once()
    st = loop.status()
    assert st["on"] is False and "calib.json" in st["reason"] and st["report"] is None


def test_next_moves_follow_solutions():
    """다음 후보는 지금 상태에 더해도 해답이 남는 조각 · 자리이고, 해답 수 많은 순이다."""
    state = first_piece()
    moves = cube.next_moves(state)
    assert 1 <= len(moves) <= 3
    ways = [m["ways"] for m in moves]
    assert ways == sorted(ways, reverse=True) and ways[0] > 0
    for m in moves:
        p = f"soma_{m['piece'].lower()}"
        assert p not in state
        cells = frozenset(tuple(c) for c in m["cells"])
        assert cl.ways_left({**state, p: cells}) > 0


def test_next_moves_empty_at_dead_end():
    """해답이 없는 상태(막힘)면 다음 후보도 없다."""
    a, b = sorted(SOL)[:2]
    wrong = {a: SOL[a], b: frozenset((x, y, z + 1) for x, y, z in SOL[b])}  # 떠 있는 자리
    if cl.ways_left(wrong):
        pytest.skip("고른 자리가 우연히 해답이 있음")
    assert cube.next_moves(wrong) == []


def test_sample_cube_moves_on():
    """가짜 장비: 시간이 지나면 한 조각씩 늘어나고, 다 놓으면 처음부터."""
    clock = Clock()
    s = cube.SampleCube(period_s=4.0, wall=clock)
    n0 = len(s.status()["report"]["order"])
    clock.t += 8.0
    n2 = len(s.status()["report"]["order"])
    assert n2 == n0 + 2
    clock.t += 4.0 * 8
    assert len(s.status()["report"]["order"]) <= 7


def test_config_missing_keeps_loop_off(tmp_path):
    """설정에 경로가 없으면 실장비 루프는 꺼진 채로, 고칠 곳(config/cube_live.yaml)을 알려 준다."""
    p = tmp_path / "cube_live.yaml"
    p.write_text("session: ''\ncolors: ''\n", encoding="utf-8")
    assert cube.load_config(p)["session"] == ""
    assert cube.load_config(tmp_path / "없음.yaml")["period_s"] == 0.5
    h = runtime.build_mock_hub(CFG)
    try:
        loop = runtime.build_cube(CFG, h, mock=False, config_path=p)(None)
        loop.step_once()
        st = loop.status()
        assert st["on"] is False and "cube_live.yaml" in st["reason"]
    finally:
        h.close()


def test_team_config_works_on_any_pc():
    """기본 설정은 저장소의 팀 공통 보정 · 색표를 가리키고, 그 파일로 판독기 '눈'이 만들어진다.

    다른 PC 에서 따로 경로를 넣지 않아도 실제 카메라 판독이 켜지게 하려는 것 (#235).
    """
    from app.vision import cube_live_cam as cc

    conf = cube.load_config()
    session, colors = (
        cube.ROOT / "config" / "cube_live",
        cube.ROOT / "config" / "cube_live" / "soma_colors.json",
    )
    assert conf["session"] == str(session) and conf["colors"] == str(colors)
    cams = cc.CubeCameras.from_session(session, colors)
    assert set(cams.colors["top"].names) == {f"soma_{p}" for p in "ablptvz"}


def test_config_relative_path_is_from_repo(tmp_path):
    """상대 경로는 저장소 기준, 절대 경로는 그대로 (어느 폴더에서 앱을 켜도 같은 파일)."""
    p = tmp_path / "cube_live.yaml"
    far = (tmp_path / "내 보정").as_posix()
    p.write_text(f"session: some/dir\ncolors: '{far}'\n", encoding="utf-8")
    conf = cube.load_config(p)
    assert conf["session"] == str(cube.ROOT / "some" / "dir")
    assert conf["colors"] == far


def test_snapshot_has_cube_in_mock(brain, hub):  # noqa: F811
    """가짜 장비로 켜면 상태 소식에 cube 가 있고, report 는 CubeReport 로 읽힌다."""
    brain.cube_loop = runtime.build_cube(CFG, hub, mock=True)(brain)
    with make_client(brain) as c:
        msg = json.loads(c.app.state.server.state_message())
    got = msg["snapshot"]["cube"]
    assert got["on"] is True
    rep = cl.CubeReport.from_dict(got["report"])
    assert rep.status in {"hand", "reading", "done", "dead_end"}
    assert isinstance(got["next"], list)


def test_server_stop_stops_cube_loop(brain, hub):  # noqa: F811
    """서버를 켜면 큐브 루프도 켜지고, 끄면 같이 멈춘다."""
    clock = Clock(time.time())
    loop = cube.CubeLoop(frames=frames_at(clock), make_live=FakeLive, period_s=0.05)
    brain.cube_loop = loop
    with make_client(brain):
        assert wait_until(lambda: loop.running)
    assert not loop.running
