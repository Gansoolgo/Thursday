"""한방 v2 — 위 카메라 화면에 다음 조각 자리 겹쳐 그리기 (#235 PR-C).

다음 조각 후보 1등의 칸마다 윗면 네모를 위 카메라 픽셀로 옮겨(판독기 보정의 top_cam.project)
겹쳐 그리기 도형 {"kind": "cube", ...} 으로 낸다. 서버는 기존 도형(구역 · 칸 · 손) 뒤에 붙이고,
화면(ops.js)은 cube.js 의 HBCube.overlay 로 그린다. 로봇은 움직이지 않는다.
"""

from __future__ import annotations

import json

import numpy as np
import pytest
from test_cube_card_v2 import needs_node
from test_cube_loop_v2 import Clock, FakeLive, first_piece, frames_at
from test_server_v2 import CFG, brain, hub, make_client, parts  # noqa: F401
from test_ui_js_v2 import STATIC, run_js

from app.core import soma
from app.ui.v2 import cube
from app.vision import cube_live as cl
from app.vision import cube_reader as cr

SIZE = (1000, 800)  # 위 카메라 화면 (너비, 높이)
SOL = soma.solutions()[0]


def flat(xyz):
    """가짜 카메라: 작업대 (x, y) mm 를 그대로 픽셀로 (높이 z 는 무시)."""
    p = np.asarray(xyz, float)
    return p[:, :2].copy()


P_NEXT = [{"piece": "P", "cells": [[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], "ways": 5}]


def test_one_top_square_per_cell():
    """칸마다 윗면 네모 하나 (0~1 비율 좌표), JSON 으로 바뀌고, 조각 이름은 한 칸에만."""
    got = cube.next_shapes(P_NEXT, cr.CubePose(100.0, 200.0, 0.0), flat, SIZE)
    assert len(got) == 4
    json.dumps(got)
    for s in got:
        assert s["kind"] == "cube" and s["shape"] == "polygon" and s["state"] == "next"
        assert s["piece"] == "P" and len(s["points"]) == 4
        assert all(0.0 <= v <= 1.0 for pt in s["points"] for v in pt)
    first = got[0]["points"]  # 칸 (0, 0, 0): 작업대 100~125 · 200~225 mm
    assert first == pytest.approx([[0.1, 0.25], [0.125, 0.25], [0.125, 0.28125], [0.1, 0.28125]])
    labeled = [s for s in got if s.get("label")]
    assert len(labeled) == 1 and labeled[0]["label"] == "P"
    assert labeled[0]["cell"] == [0, 0, 1]  # 가장 높은 칸에 이름 (가려지지 않게)


def test_squares_follow_cube_pose():
    """큐브가 돌아가거나 밀리면 네모도 따라간다 (CubePose.to_table 과 같은 자리)."""
    pose = cr.CubePose(300.0, 150.0, 30.0)
    got = cube.next_shapes(P_NEXT, pose, flat, SIZE)
    cell = next(s for s in got if s["cell"] == [1, 0, 0])
    want = []
    for u, v in ((25, 0), (50, 0), (50, 25), (25, 25)):
        x, y = pose.to_table(np.array(float(u)), np.array(float(v)))
        want.append([float(x) / SIZE[0], float(y) / SIZE[1]])
    assert cell["points"] == pytest.approx(want, abs=1e-4)


def test_top_face_height():
    """네모는 칸의 윗면 높이 ((층 + 1) × 25 mm) 에서 옮긴다."""
    seen = []

    def spy(xyz):
        seen.append(np.asarray(xyz, float))
        return flat(xyz)

    cube.next_shapes(P_NEXT, cr.CubePose(0.0, 0.0, 0.0), spy, SIZE)
    zs = sorted({round(float(z), 3) for a in seen for z in a[:, 2]})
    assert zs == [cr.CUBE_MM, 2 * cr.CUBE_MM]


def test_nothing_to_draw():
    """후보가 없거나(막힘 · 완성) 큐브 자리를 모르면 도형이 없다."""
    assert cube.next_shapes([], cr.CubePose(0.0, 0.0, 0.0), flat, SIZE) == []
    assert cube.next_shapes(P_NEXT, None, flat, SIZE) == []


def test_bad_projection_is_skipped():
    """카메라 뒤쪽 등으로 옮길 수 없는 점(NaN)이 있는 칸은 그리지 않는다."""

    def broken(xyz):
        return np.full((len(xyz), 2), np.nan)

    assert cube.next_shapes(P_NEXT, cr.CubePose(0.0, 0.0, 0.0), broken, SIZE) == []


# ---------- 판독 루프 ----------
class TopCam:
    project = staticmethod(flat)


class Cams:
    top_cam = TopCam()


class PosedLive(FakeLive):
    """자리(pose)까지 내는 판독기 흉내 + 위 카메라 보정."""

    cams = Cams()

    def step(self, top, depth, side, t):
        rep = super().step(top, depth, side, t)
        rep.pose = cr.CubePose(100.0, 200.0, 0.0)
        return rep


def big_frames(clock):
    rgb = np.zeros((SIZE[1], SIZE[0], 3), np.uint8)
    depth = np.zeros((SIZE[1], SIZE[0]), np.uint16)
    return lambda: (rgb, depth, rgb, clock())


def test_loop_overlay_draws_best_next_piece():
    """읽은 뒤에는 다음 후보 1등의 칸 수만큼 네모가 나온다."""
    clock, live = Clock(), PosedLive(first_piece())
    loop = cube.CubeLoop(frames=big_frames(clock), make_live=lambda: live, wall=clock)
    assert loop.overlay() == []  # 아직 안 읽음
    loop.step_once()
    best = cube.next_moves(live.state, keep=1)[0]
    got = loop.overlay()
    assert len(got) == len(best["cells"])
    assert {s["piece"] for s in got} == {best["piece"]}
    json.dumps(got)


def test_loop_overlay_empty_without_pose_or_camera():
    """자리를 모르는 보고 · 위 카메라 보정이 없는 판독기 · 꺼진 판독기는 그리지 않는다."""
    clock = Clock()
    no_pose = cube.CubeLoop(frames=frames_at(clock), make_live=FakeLive, wall=clock)
    no_pose.step_once()
    assert no_pose.status()["report"] is not None and no_pose.overlay() == []

    class NoCam(PosedLive):
        cams = None

    no_cam = cube.CubeLoop(frames=big_frames(clock), make_live=lambda: NoCam(first_piece()))
    no_cam.wall = clock
    no_cam.step_once()
    assert no_cam.overlay() == []

    def fail():
        raise FileNotFoundError("보정 없음")

    off = cube.CubeLoop(frames=big_frames(clock), make_live=fail, wall=clock)
    off.step_once()
    assert off.overlay() == []


def test_sample_cube_has_no_overlay():
    """가짜 장비는 카메라 보정이 없어 겹쳐 그리지 않는다."""
    assert cube.SampleCube().overlay() == []


# ---------- 서버 ----------
SHAPE = {
    "kind": "cube",
    "shape": "polygon",
    "points": [[0.1, 0.1], [0.2, 0.1], [0.2, 0.2], [0.1, 0.2]],
    "state": "next",
    "piece": "P",
    "cell": [0, 0, 0],
    "label": "P",
}


class LoopStub:
    def __init__(self, shapes=None, error=None):
        self.shapes, self.error, self.running = shapes or [], error, False

    def start(self):
        self.running = True

    def stop(self):
        self.running = False

    def status(self):
        return {"on": True, "reason": None, "age_s": 0.0, "report": None, "next": [], "log": []}

    def overlay(self):
        if self.error:
            raise self.error
        return self.shapes


def overlay_of(brain):  # noqa: F811
    with make_client(brain) as c:
        return json.loads(c.app.state.server.state_message())["overlay"]


def test_server_appends_cube_shapes(brain):  # noqa: F811
    """기존 도형 뒤에 큐브 도형이 붙는다."""
    base = overlay_of(brain)
    brain.cube_loop = LoopStub([SHAPE])
    got = overlay_of(brain)
    assert got[: len(base)] == base and got[len(base) :] == [SHAPE]


def test_server_keeps_other_shapes_when_cube_fails(brain):  # noqa: F811
    """큐브 도형 계산이 실패해도 다른 도형은 그대로 나가고, 안내 글 하나만 붙는다."""
    base = overlay_of(brain)
    brain.cube_loop = LoopStub(error=RuntimeError("계산 실패"))
    got = overlay_of(brain)
    assert got[: len(base)] == base
    extra = got[len(base) :]
    assert len(extra) == 1 and extra[0]["kind"] == "note" and extra[0]["state"] == "warn"


def test_server_without_cube_overlay_method(brain):  # noqa: F811
    """overlay() 가 없는 큐브 루프(예전 모양)여도 도형 목록은 그대로."""
    base = overlay_of(brain)

    class Old(LoopStub):
        overlay = None

    brain.cube_loop = Old()
    assert overlay_of(brain) == base


# ---------- 화면 ----------
@needs_node
def test_overlay_draws_piece_color_and_label():
    """HBCube.overlay: 조각 색 테두리 · 옅은 불투명 채움 · 이름 글자."""
    body = f"""
const {{ doc, win }} = S.makeDom();
S.load(`${{STATIC}}/cube.js`, {{ doc, win }}, {{}});
const log = [];
const ctx = new Proxy({{}}, {{
  get: (t, k) => (k in t ? t[k] : (...a) => log.push([k, ...a])),
  set: (t, k, v) => {{ t[k] = v; log.push(["set:" + k, v]); return true; }},
}});
const px = (p) => [p[0] * 1000, p[1] * 800];
win.HBCube.overlay(ctx, {json.dumps(SHAPE)}, px);
out({{ log, color: win.HBCube.color("P") }});
"""
    got = run_js(body)
    log, color = got["log"], got["color"]
    strokes = [v for k, v in log if k == "set:strokeStyle"]
    fills = [v for k, v in log if k == "set:fillStyle"]
    assert color in strokes
    assert any(f != color and f.startswith("#") for f in fills)  # 옅은 조각 색 (불투명)
    assert not any(k == "set:globalAlpha" and v < 1 for k, v in log)
    assert any(e[0] == "fillText" and e[1] == "P" for e in log)
    assert any(e[0] == "moveTo" and e[1:] == [100, 80] for e in log)  # 첫 꼭짓점 (0.1, 0.1)


def test_ops_draws_cube_shapes_with_hbcube():
    """ops.js 는 kind "cube" 도형을 HBCube.overlay 로 그린다 (cube.js 가 없으면 건너뜀)."""
    src = (STATIC / "ops.js").read_text(encoding="utf-8")
    assert 'kind === "cube"' in src
    assert "HBCube.overlay" in src
