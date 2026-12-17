"""정면이 주, 측면이 도움 (app/vision/side_assist.py, #183).

카메라 · 모델 없이: 가짜 위 · 측면 카메라에 조각을 그린 마스크를 '가짜 분할 모델'이 돌려준다.
"""

import math
from dataclasses import replace

import numpy as np
import pytest

from app.core.types import WorldState
from app.skills.grasp import SHAPES
from app.vision import side_assist as sa
from app.vision import soma_pose as sp
from app.vision import table_calib as tc
from app.vision import world_state as vw
from app.vision import wrist_ref as wr

# soma_a 의 기본 자세 번호와 다른 자세 하나 (12/11 A · B 모양을 실물에 맞게 바꾸며 2 → 1)
A_HOME = wr.canonical_index("soma_a")
A_OTHER = next(i for i in range(len(sp.resting_postures(SHAPES["soma_a"]))) if i != A_HOME)

CUBE = 25.0
SIZE = (640, 480)  # (너비, 높이)
SHAPE = (SIZE[1], SIZE[0])
T0 = 1765200000.0
SLOTS = [
    {"id": "S1", "zone": "storage", "center_mm": [135, 365], "size_mm": [50, 50]},
    {"id": "S2", "zone": "storage", "center_mm": [215, 365], "size_mm": [50, 50]},
    {"id": "S3", "zone": "storage", "center_mm": [135, 295], "size_mm": [50, 50]},
]


def camera(C, target, f):
    K = np.array([[f, 0, SIZE[0] / 2], [0, f, SIZE[1] / 2], [0, 0, 1.0]])
    C = np.asarray(C, float)
    zc = np.asarray(target, float) - C
    zc /= np.linalg.norm(zc)
    xc = np.cross(zc, [0.0, 0.0, 1.0])
    xc /= np.linalg.norm(xc)
    R = np.vstack([xc, np.cross(zc, xc), zc])
    return sp.CameraModel(K, R, -R @ C)


def homography(cam):
    h = np.linalg.inv(cam.K @ np.c_[cam.R[:, 0], cam.R[:, 1], cam.t])
    return h / h[2, 2]


TOP = camera((290.0, 520.0, 700.0), (290.0, 250.0, 0.0), 520.0)
# S1 바로 위에서 내려다봄 → 2층 조각의 눕는 면이 위에서는 헷갈린다
OVERHEAD = camera((135.0, 366.0, 700.0), (135.0, 365.0, 0.0), 550.0)
SIDE = camera((870.0, 180.0, 505.0), (290.0, 250.0, 0.0), 570.0)
RGB = np.zeros((*SHAPE, 3), np.uint8)


def cfg_of(side=SIDE, top=TOP, source="팀", **side_extra):
    return {
        "markers": {
            "size_mm": vw.MARKER_MM,
            "centers_mm": {k: list(v) for k, v in vw.D16_MARKERS.items()},
        },
        "cameras": {
            "front": {"H": homography(top).tolist(), "image_size": list(SIZE), "source": "팀"},
            "side": {
                "H": homography(side).tolist(),
                "image_size": list(SIZE),
                "source": source,
                **side_extra,
            },
        },
    }


SIDE_CAM = replace(sa.load_side_camera(cfg_of()), verified=True)  # 마커 검사를 통과한 것으로


def mask(cam, piece, posture, yaw, xy):
    p = sp.resting_postures(SHAPES[piece])[posture]
    return sp.render_mask(cam, p.cells, yaw, xy, CUBE, SHAPE)


def run(
    top_dets,
    side_dets,
    *,
    top_cam=TOP,
    side=SIDE_CAM,
    side_rgb=RGB,
    build_kw=None,
    **kw,
):
    rec = sa.RecordingSegmenter(lambda rgb: list(top_dets))
    H = homography(top_cam)
    res = vw.build_world_state(
        RGB, H=H, slots=SLOTS, image_size=SIZE, segment=rec, timestamp=T0, **(build_kw or {})
    )
    calls = []

    def side_segment(rgb):
        calls.append(1)
        if isinstance(side_dets, Exception):
            raise side_dets
        return list(side_dets)

    out = sa.apply(
        res,
        top_dets=rec.last,
        top_H=H,
        side=side,
        side_rgb=side_rgb,
        side_segment=side_segment,
        **kw,
    )
    WorldState.from_dict(out.result.world)  # interfaces 1장 형식
    return res, out, calls


def one(out, oid):
    return next(o for o in out.result.world["objects"] if o["id"] == oid)


# ---- 시차 보정 ----
def test_at_height_follows_the_same_ray():
    point = np.array([200.0, 300.0, 25.0])
    c = SIDE.center()
    floor = c + (point - c) * c[2] / (c[2] - point[2])  # 같은 시선이 바닥과 만나는 점
    assert math.dist(sa.at_height(c, floor[:2], 25.0), point[:2]) < 1e-6


# ---- 측면 보정 읽기 ----
def test_load_side_camera_reads_table_calib(monkeypatch):
    monkeypatch.setattr(tc, "load", lambda: cfg_of(source="팀", date="2026-12-08"))
    side = sa.load_side_camera()
    assert side.model is not None and side.image_size == SIZE
    assert np.linalg.norm(side.model.center() - SIDE.center()) < 5.0
    assert "팀" in side.note and "2026-12-08" in side.note


def test_load_side_camera_rejects_unusable_values():
    no_side = cfg_of()
    del no_side["cameras"]["side"]
    assert sa.load_side_camera(no_side).model is None
    assert "측면" in sa.load_side_camera(no_side).note
    old_pc = cfg_of(source="이 PC")  # 어느 좌표 · 화면 크기로 맞췄는지 없음
    assert sa.load_side_camera(old_pc).model is None
    small = np.zeros((240, 320, 3), np.uint8)
    assert sa.load_side_camera(cfg_of(), side_rgb=small).model is None


@pytest.mark.parametrize("moved_mm, usable", [(0.0, True), (20.0, False)])
def test_load_side_camera_checks_markers_on_screen(monkeypatch, moved_mm, usable):
    # 지금 화면의 마커: 카메라가 moved_mm 만큼 밀렸을 때 보일 자리
    seen = {}
    for i, c in vw.D16_MARKERS.items():
        corners = tc.ideal_corners((c[0] + moved_mm, c[1]), 50.0)
        seen[i] = SIDE.project(np.c_[corners, np.zeros(4)])
    monkeypatch.setattr(tc, "detect", lambda rgb: seen)
    side = sa.load_side_camera(cfg_of(), side_rgb=RGB)
    assert (side.model is not None) is usable
    assert side.verified is usable
    assert "마커" in side.note or "어긋남" in side.note


# ---- 맞추기 ----
def test_shared_yaw_survives_calibration_offset():
    xy, yaw = (140.0, 330.0), 25.0
    shift = np.array([12.0, 0.0, 0.0])
    off = sp.CameraModel(SIDE.K, SIDE.R, SIDE.t - SIDE.R @ shift)  # 보정이 12mm 어긋난 측면
    views = [(mask(TOP, "soma_a", 1, yaw, xy), TOP), (mask(SIDE, "soma_a", 1, yaw, xy), off)]
    best = sa.fit_shared_yaw(views, "soma_a")[0]
    assert best.fit.posture == 1
    assert abs(best.fit.yaw_deg - yaw) < 4.0
    assert math.dist(best.fit.pose_mm[:2], xy) < 3.0  # 위치는 위 카메라 값
    assert math.dist(*best.xys) == pytest.approx(12.0, abs=3.0)


def fake_fit(piece, iou, area=1.0, posture=0):
    return sp.PieceFit(piece, posture, ((0, 0, 0),), 0.0, (0.0, 0.0, 12.5), 1, iou, area)


def test_need_side_rules():
    assert sa.need_side([fake_fit("soma_t", 0.95), fake_fit("soma_t", 0.80)]) is None
    assert "헷갈림" in sa.need_side([fake_fit("soma_t", 0.95), fake_fit("soma_t", 0.90)])
    # P · A · B 는 문턱이 더 높다
    assert sa.need_side([fake_fit("soma_t", 0.95), fake_fit("soma_t", 0.83)]) is None
    assert sa.need_side([fake_fit("soma_a", 0.95), fake_fit("soma_a", 0.83)]) is not None
    assert "가린" in sa.need_side([fake_fit("soma_t", 0.60), fake_fit("soma_t", 0.30)])
    assert "가린" in sa.need_side([fake_fit("soma_t", 0.90, 0.6), fake_fit("soma_t", 0.30)])


def test_side_resolves_ambiguous_face():
    xy = (135.0, 365.0)
    top = mask(OVERHEAD, "soma_a", 1, 0.0, xy)
    top_fits = sp.fit_piece_image(top, "soma_a", OVERHEAD, CUBE)
    assert sa.margin(top_fits) < sa.SideConfig().face_margin  # 위만으로는 헷갈림
    d = sa.assist_piece("soma_a", top, OVERHEAD, mask(SIDE, "soma_a", 1, 0.0, xy), SIDE)
    assert (d.status, d.source, d.blocked) == ("ok", "top+side", False)
    assert d.fit.posture == 1
    assert math.dist(d.fit.pose_mm[:2], xy) < 3.0
    assert d.pos_diff_mm < 3.0


def test_far_apart_positions_are_a_conflict():
    top = mask(TOP, "soma_t", 0, 10.0, (135.0, 365.0))
    far = mask(SIDE, "soma_t", 0, 10.0, (135.0, 305.0))  # 60mm 다른 자리
    d = sa.assist_piece("soma_t", top, TOP, far, SIDE)
    assert (d.status, d.blocked) == ("conflict", True)
    assert "mm 다름" in d.reason


def test_different_faces_are_a_conflict():
    xy = (135.0, 365.0)
    top = mask(TOP, "soma_l", 0, 0.0, xy)
    other = mask(SIDE, "soma_l", 3, 0.0, xy)  # 측면은 전혀 다른 눕는 면
    d = sa.assist_piece("soma_l", top, TOP, other, SIDE)
    assert (d.status, d.blocked) == ("conflict", True)


def test_arm_covering_top_uses_side():
    xy, yaw = (150.0, 340.0), 0.0
    top = mask(TOP, "soma_l", 0, yaw, xy)
    xs = np.nonzero(top)[1]
    top[:, : int(np.percentile(xs, 55))] = False  # 절반 넘게 가림
    d = sa.assist_piece("soma_l", top, TOP, mask(SIDE, "soma_l", 0, yaw, xy), SIDE)
    assert (d.status, d.source, d.blocked) == ("ok", "side", False)
    assert d.fit.posture == 0
    assert math.dist(d.fit.pose_mm[:2], xy) < 3.0


@pytest.mark.parametrize("block", [False, True])
def test_ambiguous_without_side_follows_setting(block):
    top = mask(OVERHEAD, "soma_a", 1, 0.0, (135.0, 365.0))
    cfg = sa.SideConfig(block_unsure=block)
    d = sa.assist_piece("soma_a", top, OVERHEAD, None, SIDE, cfg=cfg)
    assert (d.status, d.source, d.blocked) == ("unsure", "top", block)


def test_bad_side_mask_is_not_used():
    top = mask(TOP, "soma_t", 0, 10.0, (135.0, 365.0))
    junk = np.zeros(SHAPE, bool)
    junk[100:104, 100:300] = True  # 가느다란 줄 — 조각 모양이 아님
    d = sa.assist_piece("soma_t", top, TOP, junk, SIDE)
    assert d.source == "top" and not d.blocked


# ---- World State 에 덧붙이기 ----
def pair(piece, posture, yaw, xy, top_cam=TOP, side_xy=None, score=0.9):
    name = f"{piece}_0"
    return (
        (name, score, mask(top_cam, piece, posture, yaw, xy)),
        (name, score, mask(SIDE, piece, posture, yaw, side_xy or xy)),
    )


def test_apply_confirms_and_keeps_input_untouched():
    t, s = pair("soma_a", 1, 0.0, (135.0, 365.0), top_cam=OVERHEAD)
    # 기본 자세가 아닌 자세도 확인하는지 본다 (canonical_only 는 아래 따로)
    cfg = sa.SideConfig(canonical_only=False)
    res, out, calls = run([t], [s], top_cam=OVERHEAD, cfg=cfg)
    before = [dict(o) for o in res.world["objects"]]
    o = one(out, "soma_a_0")
    assert out.result.world["valid"] and o["slot_id"] == "S1" and o["yaw_deg"] is not None
    assert out.result.posture(o) == sp.resting_postures(SHAPES["soma_a"])[1].cells
    assert [a.decision.source for a in out.assists] == ["top+side"]
    assert not out.alerts and len(calls) == 1
    assert res.world["objects"] == before  # 받은 결과는 바꾸지 않는다


@pytest.mark.parametrize("posture, picks", [(A_OTHER, False), (A_HOME, True)])
def test_apply_blocks_pieces_not_in_the_default_posture(posture, picks):
    """앱은 기본 자세(grasp.SHAPES)로 집는다 → 다른 자세로 맞춘 조각은 집지 않음 (12/09 Codex F1).

    soma_a 의 기본 자세 번호는 wrist_ref.canonical_index 로 구한다 (A_HOME).
    """
    t, s = pair("soma_a", posture, 0.0, (135.0, 365.0), top_cam=OVERHEAD)
    _, out, _ = run([t], [s], top_cam=OVERHEAD)
    o = one(out, "soma_a_0")
    assert (o["yaw_deg"] is not None) is picks
    assert out.assists[0].decision.blocked is not picks
    if not picks:
        assert "기본 자세가 아님" in out.assists[0].decision.reason


@pytest.mark.parametrize("posture, picks", [(A_OTHER, False), (A_HOME, True)])
def test_builder_without_side_frame_still_blocks_other_postures(posture, picks):
    """측면 도움을 켰는데 측면 화면이 끊겨도 기본 자세 약속은 그대로 (재검토 F1)."""
    t, _ = pair("soma_a", posture, 0.0, (135.0, 365.0), top_cam=OVERHEAD)
    build = sa.SideBuilder(lambda: (None, None))
    res = build(
        RGB,
        H=homography(OVERHEAD),
        slots=SLOTS,
        image_size=SIZE,
        segment=lambda rgb: [t],
        slot_filter=None,
        timestamp=T0,
    )
    o = next(o for o in res.world["objects"] if o["id"] == "soma_a_0")
    assert (o["yaw_deg"] is not None) is picks
    assert (res.posture(o) is not None) is picks


@pytest.mark.parametrize("posture, picks", [(1, False), (0, True)])
def test_builder_blocks_other_postures_of_pieces_it_does_not_check(posture, picks):
    """곧 집을 조각만 측면으로 볼 때 (12/16) 안 본 조각에도 기본 자세 약속은 그대로.

    soma_l 0번은 기본 자세, 1번은 위에서 헷갈리지 않는 다른 자세 (측면으로 안 본다).
    """
    assert wr.canonical_index("soma_l") == 0
    t, _ = pair("soma_l", posture, 0.0, (135.0, 365.0), top_cam=OVERHEAD)
    seen = []

    def segment(rgb):  # 위에서만 보이고 측면에서는 안 보인다
        seen.append(rgb)
        return [t] if len(seen) == 1 else []

    build = sa.SideBuilder(
        lambda: (RGB, T0), load_camera=lambda side_rgb: SIDE_CAM, targets=lambda: []
    )
    res = build(
        RGB,
        H=homography(OVERHEAD),
        slots=SLOTS,
        image_size=SIZE,
        segment=segment,
        slot_filter=None,
        timestamp=T0,
    )
    o = next(o for o in res.world["objects"] if o["id"] == "soma_l_0")
    assert (o["yaw_deg"] is not None) is picks
    assert not picks or not any("헷갈림" in n for n in res.notes)


def test_apply_conflict_blocks_pick_and_alerts():
    t, s = pair("soma_t", 0, 10.0, (135.0, 365.0), side_xy=(135.0, 305.0))
    _, out, _ = run([t], [s], always=True)
    o = one(out, "soma_t_0")
    assert o["yaw_deg"] is None  # pick_place 가 집지 않는다
    assert out.result.posture(o) is None
    assert o["slot_id"] == "S1"  # 칸에 있다는 것은 남긴다 (빈칸으로 보지 않게)
    assert out.alerts and "집지 않아요" in out.alerts[0] and "S1" in out.alerts[0]
    assert out.result.notes[0] == out.alerts[0]


def test_apply_skips_clear_pieces_unless_always():
    t, s = pair("soma_t", 0, 10.0, (135.0, 365.0))
    _, out, _ = run([t], [s])
    assert out.assists == []
    _, out, _ = run([t], [s], always=True)
    assert [a.decision.status for a in out.assists] == ["ok"]
    _, out, _ = run([t], [s], always=True, targets={"S2"})
    assert out.assists == []


def test_apply_always_for_checks_only_those_pieces():
    t, s = pair("soma_t", 0, 10.0, (135.0, 365.0))
    _, out, _ = run([t], [s], always_for={"soma_z"})
    assert out.assists == []
    for key in ("soma_t", "soma_t_0"):
        _, out, _ = run([t], [s], always_for={key})
        assert [a.decision.status for a in out.assists] == ["ok"]


def test_apply_only_for_leaves_other_unsure_pieces_unknown_without_side():
    """곧 집을 조각만 측면으로 본다: 위에서 헷갈리는 다른 조각은 측면 계산 없이 방향 모름."""
    t, s = pair("soma_a", A_HOME, 0.0, (135.0, 365.0), top_cam=OVERHEAD)
    _, out, _ = run([t], [s], top_cam=OVERHEAD)
    assert out.assists, "이 자세는 위에서 헷갈려 측면으로 본다 (시험 전제)"
    _, out, _ = run([t], [s], top_cam=OVERHEAD, always_for={"soma_z"}, only_for=True)
    o = one(out, "soma_a_0")
    assert out.assists == [] and o["yaw_deg"] is None and out.result.posture(o) is None
    assert any("곧 집을 차례에 측면으로 확인" in n for n in out.result.notes)
    assert not out.alerts  # 사람에게 조각을 확인하라고 하지 않는다
    _, out, _ = run([t], [s], top_cam=OVERHEAD, always_for={"soma_a"}, only_for=True)
    assert [a.decision.source for a in out.assists] == ["top+side"]


def test_apply_finds_piece_hidden_from_top():
    seen, seen_side = pair("soma_t", 0, 10.0, (135.0, 365.0))
    _, hidden_side = pair("soma_l", 0, 30.0, (215.0, 365.0))  # 위에는 검출이 없음
    filt = vw.SlotFilter()
    _, out, _ = run([seen], [seen_side, hidden_side], slot_filter=filt)
    o = one(out, "soma_l_0")
    assert o["slot_id"] == "S2" and o["yaw_deg"] is not None
    assert math.dist(o["pose_mm"][:2], (215.0, 365.0)) < 3.0
    assert out.result.world["slots"]["S2"]["occupied_by"] == "soma_l_0"
    assert out.assists[-1].decision.source == "side"
    assert filt.stable["S2"] == "soma_l_0"


def test_apply_hidden_piece_needs_verified_side_calibration():
    _, s = pair("soma_t", 0, 10.0, (135.0, 365.0))
    _, out, _ = run([], [s], side=replace(SIDE_CAM, verified=False))
    o = one(out, "soma_t_0")
    assert o["slot_id"] == "S1" and o["yaw_deg"] is None  # 칸은 알리되 집지 않음
    assert "마커로 확인하지 못함" in out.alerts[0]


def test_apply_finds_piece_when_top_sees_nothing():
    _, s = pair("soma_t", 0, 10.0, (135.0, 365.0))
    _, out, _ = run([], [s])
    assert one(out, "soma_t_0")["slot_id"] == "S1"


def test_apply_flags_class_mismatch():
    t, _ = pair("soma_a", 1, 0.0, (135.0, 365.0), top_cam=OVERHEAD)
    other = ("soma_t_0", 0.9, mask(SIDE, "soma_t", 0, 0.0, (135.0, 365.0)))
    _, out, _ = run([t], [other], top_cam=OVERHEAD)
    assert one(out, "soma_a_0")["yaw_deg"] is None
    assert "종류가 다름" in out.alerts[0]
    assert [o["id"] for o in out.result.world["objects"]] == ["soma_a_0"]  # 두 번 세지 않는다


@pytest.mark.parametrize("why", ["보정 없음", "사진 없음", "화면 시각", "분할 실패"])
def test_apply_without_usable_side_keeps_top_result(why):
    t, s = pair("soma_t", 0, 10.0, (135.0, 365.0))
    side_dets, kw = [s], {}
    if why == "보정 없음":
        kw["side"] = sa.SideCamera(None, None, None, "측면 카메라 보정 없음")
    elif why == "사진 없음":
        kw["side_rgb"] = None
    elif why == "화면 시각":
        kw["side_time"] = T0 - 10.0
    elif why == "분할 실패":
        side_dets = RuntimeError("장치 없음")
    res, out, _ = run([t], side_dets, always=True, **kw)
    assert out.result.world["objects"] == res.world["objects"]
    assert out.result.world["valid"] is True and not out.alerts
    assert any("측면" in n or "가린" in n for n in out.result.notes)


def test_apply_does_not_compute_on_invalid_world():
    t, s = pair("soma_t", 0, 10.0, (135.0, 365.0))
    _, out, calls = run([t], [s], build_kw={"moving": True}, always=True)
    assert out.result.world["valid"] is False
    assert calls == [] and out.assists == []


def test_apply_cache_recomputes_only_when_scene_changes(monkeypatch):
    t, s = pair("soma_t", 0, 10.0, (135.0, 365.0))
    count = []
    real = sp.fit_piece_image

    def counting(*a, **kw):
        count.append(1)
        return real(*a, **kw)

    monkeypatch.setattr(sp, "fit_piece_image", counting)
    cache = {}
    _, first, _ = run([t], [s], always=True, cache=cache)
    used = len(count)
    assert used > 1
    base = 1  # build_world_state 가 프레임마다 위 카메라를 한 번 맞춘다
    _, again, calls = run([t], [s], always=True, cache=cache)
    assert len(count) == used + base and len(calls) == 1  # 분할은 매번, 여기 맞추기는 안 함
    assert again.result.world["objects"] == first.result.world["objects"]
    # 측면 장면이 바뀌면 다시 맞추고, 달라진 것을 알아챈다
    _, moved = pair("soma_t", 0, 10.0, (135.0, 305.0))
    _, changed, _ = run([t], [moved], always=True, cache=cache)
    assert len(count) > used + 2 * base and changed.alerts


def test_apply_keeps_three_frame_rule():
    t, s = pair("soma_t", 0, 10.0, (135.0, 365.0))
    filt = vw.SlotFilter()
    filt.update({"S1": None, "S2": None, "S3": None})  # 비어 있던 칸
    for expect in (False, False, True):
        _, out, _ = run([t], [s], slot_filter=filt)
        assert out.result.world["valid"] is expect
    assert one(out, "soma_t_0")["slot_id"] == "S1"


# ---- 위에서 애매한 검출 (world_state 의 '모름' 칸 · 묻기, 결정 7 · 8) ----
def scored(det, score):
    return (det[0], score, det[2])


def test_apply_checks_a_vague_piece_that_world_state_confirmed():
    """점수 0.55 로 확정한 조각도 측면과 맞춰 본다 (0.6 미만이라고 건너뛰지 않는다)."""
    t, s = pair("soma_t", 0, 10.0, (135.0, 365.0))
    _, out, _ = run([scored(t, 0.55)], [s], always=True)
    assert [a.object_id for a in out.assists] == ["soma_t_0"]
    assert out.assists[0].decision.source == "top+side"
    assert one(out, "soma_t_0")["slot_id"] == "S1" and out.result.unsure == 0


def test_apply_keeps_unknown_slot_until_side_finds_the_piece():
    """위에서 이름이 갈린 칸: 측면도 못 보면 그 칸만 모름, 측면이 조각을 찾으면 그 조각의 칸."""
    z, side_z = pair("soma_z", 0, 10.0, (135.0, 365.0))
    t, side_t = pair("soma_t", 0, 10.0, (215.0, 365.0))
    top = [scored(z, 0.55), ("soma_p_0", 0.52, z[2]), t]
    filt = vw.SlotFilter()
    _, out, _ = run(top, [side_t], always=True, slot_filter=filt)
    w = out.result.world
    assert w["valid"] is True and w["slots"]["S1"]["occupied_by"] == vw.UNKNOWN_OBJECT
    assert w["slots"]["S2"]["occupied_by"] == "soma_t_0" and out.result.unsure == 2
    for expect in (False, False, True):  # 모름 → 조각도 3프레임 규칙을 지킨다
        _, out, _ = run(top, [side_t, side_z], always=True, slot_filter=filt)
        assert out.result.world["valid"] is expect
    assert out.result.world["slots"]["S1"]["occupied_by"] == "soma_z_0"
    assert out.result.unsure == 2  # 위에서 확정 못 한 것은 그대로 센다


def test_apply_does_not_settle_a_pair_that_needs_asking():
    a, side_a = pair("soma_t", 0, 10.0, (135.0, 365.0))
    b, _ = pair("soma_t", 0, 10.0, (215.0, 365.0))
    _, out, _ = run([scored(a, 0.55), scored(b, 0.54)], [side_a], always=True)
    assert out.result.world["objects"] == [] and len(out.result.ask["soma_t"]) == 2
    for sid in ("S1", "S2"):
        assert out.result.world["slots"][sid]["occupied_by"] == vw.UNKNOWN_OBJECT


def test_apply_uses_the_mask_world_state_accepted():
    """같은 종류의 버린 마스크가 물건 자리에 더 가까워도 확정한 마스크를 쓴다 (Codex F3)."""
    t, s = pair("soma_t", 0, 10.0, (135.0, 365.0))
    res, _, _ = run([scored(t, 0.55)], [s], always=True)
    c = TOP.K @ (TOP.R @ np.array(res.world["objects"][0]["pose_mm"]) + TOP.t)
    u, v = (c[:2] / c[2]).round().astype(int)
    tiny = np.zeros(SHAPE, bool)
    tiny[v, u] = True
    _, out, _ = run([scored(t, 0.55), ("soma_t_0", 0.51, tiny)], [s], always=True)
    assert [a.object_id for a in out.assists] == ["soma_t_0"]
    assert out.assists[0].decision.source == "top+side"
