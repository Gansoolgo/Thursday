"""#16 비전이 맞춘 조각 자세를 집기 Skill 에 넘기기 (WorldLoop.posture · runtime.vision_posture).

가짜 화면 · 가짜 비전 결과 · 가짜 팔로만 돈다. 로봇 명령은 실행하지 않는다.
"""

import numpy as np

from app.core import world_loop as wl
from app.core.types import WorldState
from app.skills import grasp, registry
from app.skills import pick_place as pk
from app.ui.v2 import runtime
from app.vision import soma_pose as sp
from app.vision.world_state import VisionResult

NOW = 1000.0
L_CELLS = tuple(grasp.SHAPES["soma_l"])


def fit(piece, cells, xy, yaw, layers=1):
    return sp.PieceFit(piece, 0, tuple(cells), yaw, (*xy, 12.5 * layers), layers, 0.95, 1.0)


def obj(oid, cls, xy, yaw, z=12.5):
    return {
        "id": oid,
        "cls": cls,
        "confidence": 0.9,
        "pose_mm": [*xy, z],
        "yaw_deg": yaw,
        "slot_id": None,
    }


def world(objs):
    return {
        "scene_id": "t",
        "timestamp": NOW,
        "objects": objs,
        "slots": {},
        "robots": {"follower_1": {"state": "IDLE", "calibrated": True, "holding": None}},
        "hands": [],
        "safety": {"estop": False, "human_in_zone": False},
        "valid": True,
    }


def loop_with(objs, fits):
    res = VisionResult(world(objs), fits=fits)
    lp = wl.WorldLoop(
        frame=lambda: (np.zeros((4, 4, 3), np.uint8), NOW),
        build=lambda rgb, **kw: res,
        wall=lambda: NOW,
    )
    assert lp.step()
    return lp


def test_loop_gives_fitted_cells_only_for_same_place():
    o = obj("soma_l_0", "soma_l", (175.0, 325.0), 30.0)
    lp = loop_with([o], {"soma_l_0": fit("soma_l", L_CELLS, (175.0, 325.0), 30.0)})
    assert lp.posture(o) == L_CELLS
    moved = dict(o, pose_mm=[180.0, 325.0, 12.5])
    assert lp.posture(moved) is None  # 다른 화면의 자세는 쓰지 않는다
    assert lp.posture(dict(o, yaw_deg=40.0)) is None
    assert lp.posture(dict(o, yaw_deg=None)) is None
    assert lp.posture(dict(o, id="soma_l_1")) is None


def test_loop_finds_the_frame_gate_saw_after_new_frames():
    """[리뷰 1] Gate 뒤 새 화면에서 자세가 1mm 넘게 흔들려도, Gate 가 본 화면의 자세를 찾는다."""
    o = obj("soma_l_0", "soma_l", (175.0, 325.0), 30.0)
    results = [
        VisionResult(world([o]), fits={"soma_l_0": fit("soma_l", L_CELLS, (175.0, 325.0), 30.0)})
    ]
    t = [NOW]
    lp = wl.WorldLoop(
        frame=lambda: (np.zeros((4, 4, 3), np.uint8), t[0]),
        build=lambda rgb, **kw: results[-1],
        wall=lambda: t[0],
    )
    assert lp.step()
    shaky = obj("soma_l_0", "soma_l", (177.3, 324.0), 31.2)
    results.append(
        VisionResult(
            world([shaky]), fits={"soma_l_0": fit("soma_l", L_CELLS, (177.3, 324.0), 31.2)}
        )
    )
    t[0] += 1.0
    assert lp.step()
    assert lp.posture(o) == L_CELLS  # Gate 가 본 (앞) 화면
    assert lp.posture(shaky) == L_CELLS
    lp.invalidate("보정 바뀜")
    assert lp.posture(o) is None  # 옛 보정 자세는 버림


def test_sample_world_and_no_loop_keep_skill_default():
    assert wl.SampleWorld(world([])).posture(obj("a", "soma_l", (0, 0), 0.0)) is None
    assert runtime.vision_posture(None) is None


def test_vision_posture_falls_back_to_flat_rule():
    lp = loop_with([], {})
    post = runtime.vision_posture(lp)
    ws = WorldState.from_dict(
        world(
            [
                obj("soma_v_0", "soma_v", (100.0, 100.0), 0.0),
                obj("soma_l_0", "soma_l", (200.0, 100.0), 0.0),
            ]
        )
    )
    v, l_ = ws.objects
    assert post(v) == pk.flat_posture(v) is not None  # 누운 V 는 기본 규칙 그대로
    assert post(l_) is None  # 비전이 못 맞춘 L 은 여전히 모름


def test_registry_passes_posture_to_pick_place():
    def post(o):
        return L_CELLS

    sk = registry.make_skill("pick_place", {}, None, posture=post)
    assert sk.posture is post
    assert registry.make_skill("pick_place", {}, None).posture is pk.flat_posture


def test_neighbors_use_real_cells_with_vision_posture():
    """비전 자세가 있으면 옆 L 은 넓은 네모 1개가 아니라 칸 4개로 막는다."""
    moving = obj("soma_v_0", "soma_v", (300.0, 300.0), 0.0)
    nb = obj("soma_l_0", "soma_l", (175.0, 325.0), 30.0)
    lp = loop_with([moving, nb], {"soma_l_0": fit("soma_l", L_CELLS, (175.0, 325.0), 30.0)})
    ws = WorldState.from_dict(world([moving, nb]))
    v, l_ = ws.objects
    old = pk.PickPlaceSkill({}, {})._obstacles(ws, v)
    new = pk.PickPlaceSkill({}, {}, posture=runtime.vision_posture(lp))._obstacles(ws, v)
    assert len(old) == 1 and len(new) == len(L_CELLS)
    assert max(o.top_mm for o in new) == 25.0
