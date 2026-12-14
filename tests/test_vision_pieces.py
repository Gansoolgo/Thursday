"""spikes/vision_pieces.py · ik_pick_place --to-slot --vision 시험 (카메라 · 모델 없이)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from app.hw.mock_robot import MockJointArm
from app.skills import pick_place as pk
from app.skills.grasp import SHAPES
from app.vision.soma_pose import PieceFit, posture_polygon, resting_postures
from spikes import vision_pieces as vp

# 시험용 사진: 화소 = 2 × mm + 50, y 는 위아래 뒤집음 (사진 위쪽 = 로봇 쪽)
H_TEST = np.array([[0.5, 0.0, -25.0], [0.0, -0.5, 475.0], [0.0, 0.0, 1.0]])
IMG_W, IMG_H = 1300, 1000


def _mm_to_px(mm):
    mm = np.asarray(mm, float).reshape(-1, 2)
    return np.c_[mm[:, 0] * 2 + 50, (450 - mm[:, 1]) * 2 + 50]


def _mask_of(squares_mm):
    import cv2

    mask = np.zeros((IMG_H, IMG_W), np.uint8)
    for sq in squares_mm:
        cv2.fillPoly(mask, [np.round(_mm_to_px(sq)).astype(np.int32)], 1)
    return mask.astype(bool)


def test_height_fix_matches_record_and_keeps_nadir():
    assert vp.height_k(25.0) == pytest.approx(vp.HEIGHT_K_25)
    nadir = np.array([vp.NADIR_MAT_MM])
    assert np.allclose(vp.height_fix(nadir, 50.0), nadir)  # 카메라 바로 아래는 그대로
    far = np.array([[100.0, 100.0]])
    fixed = vp.height_fix(far, 25.0)
    # 높은 윗면은 카메라에서 멀어지는 쪽으로 보이므로 고치면 바로 아래 점 쪽으로 당겨진다
    assert np.linalg.norm(fixed - nadir) < np.linalg.norm(far - nadir)
    with pytest.raises(ValueError):
        vp.height_k(5000.0)


def test_find_pieces_recovers_center_and_yaw(monkeypatch):
    cells = resting_postures(SHAPES["soma_t"])[0].cells
    squares = posture_polygon(cells, 30.0, (200.0, 300.0), vp.CUBE_MM)
    truth = np.mean([np.asarray(sq).mean(axis=0) for sq in squares], axis=0)
    mask = _mask_of(squares)
    monkeypatch.setattr(vp, "segment", lambda *_a, **_k: [("soma_t", 0.9, mask)])
    pieces, info = vp.find_pieces(np.zeros((IMG_H, IMG_W, 3), np.uint8), fix_height=False, H=H_TEST)
    assert len(pieces) == 1 and info["err_max_mm"] is None
    f = pieces[0].fit
    assert np.hypot(f.pose_mm[0] - truth[0], f.pose_mm[1] - truth[1]) < 2.0
    assert abs((f.yaw_deg - 30.0 + 180.0) % 360.0 - 180.0) <= 3.0
    assert f.iou > 0.8 and pieces[0].rivals == ()
    obj = pieces[0].to_object("piece")
    assert obj.cls == "soma_t" and obj.pose_mm == f.pose_mm and obj.yaw_deg == f.yaw_deg


def test_find_pieces_skips_unknown_class_and_empty_mask(monkeypatch):
    empty = np.zeros((IMG_H, IMG_W), bool)
    monkeypatch.setattr(
        vp, "segment", lambda *_a, **_k: [("cup", 0.9, empty), ("soma_t", 0.9, empty)]
    )
    pieces, _ = vp.find_pieces(np.zeros((IMG_H, IMG_W, 3), np.uint8), H=H_TEST)
    assert pieces == []


def _markers_at(layout, shift_px=(0.0, 0.0)):
    """고정 H_TOP 으로 본 마커 모서리 화소 (한 변 50mm)."""
    out = {}
    for i, (x, y) in layout.items():
        sq = np.array([[x - 25, y + 25], [x + 25, y + 25], [x + 25, y - 25], [x - 25, y - 25]])
        out[i] = vp.to_px(vp.H_TOP, sq) + np.asarray(shift_px)
    return out


def test_mat_homography_checks_markers_against_fixed_h(monkeypatch):
    """H 는 #167 고정값, 마커는 확인만 (Codex R10: 다시 맞추면 번호가 바뀌어도 오차 0 이 됨)."""
    from app.vision import calib

    rgb = np.zeros((10, 10, 3), np.uint8)
    ok = _markers_at(vp.MARKER_MAT_MM)
    monkeypatch.setattr(calib, "detect_markers", lambda _rgb: ok)
    info = vp.mat_homography(rgb)
    assert info["err_max_mm"] < 0.5 and np.array_equal(info["H"], vp.H_TOP)
    # 마커 0 이 팔에 가려도 셋이면 된다 (#167 은 1 · 2 · 3 으로 확인)
    monkeypatch.setattr(calib, "detect_markers", lambda _rgb: {i: ok[i] for i in (1, 2, 3)})
    assert vp.mat_homography(rgb)["used"] == [1, 2, 3]
    bad = {
        "둘만 보임": {i: ok[i] for i in (1, 2)},
        "카메라가 움직임": _markers_at(vp.MARKER_MAT_MM, shift_px=(8.0, 0.0)),
        "대각선 번호 바뀜": {0: ok[2], 1: ok[3], 2: ok[0], 3: ok[1]},
    }
    for _case, markers in bad.items():  # 키는 경우 이름
        monkeypatch.setattr(calib, "detect_markers", lambda _rgb, m=markers: m)
        with pytest.raises(ValueError):
            vp.mat_homography(rgb)


# ---- ik_pick_place --to-slot --vision ----

ARGS = ["--arm", "follower_1", "--open", "40", "--close", "5", "--to-slot", "H1", "--vision"]


def _seen(idx, cls, xy, yaw=0.0, iou=0.95):
    cells = tuple(SHAPES[cls])
    fit = PieceFit(cls, 0, cells, yaw, (xy[0], xy[1], 12.5), 1, iou, 1.0)
    return vp.SeenPiece(idx, cls, 0.9, fit, np.zeros((4, 2)))


def _fake_look(monkeypatch, pieces, answer="0"):
    info = {"H": None, "err_mean_mm": 1.0, "err_max_mm": 2.0}
    monkeypatch.setattr(vp, "look", lambda *_a, **_k: (pieces, info, None))
    monkeypatch.setattr("builtins.input", lambda _t="": answer)


def test_to_slot_vision_plan_only_uses_seen_pose_cells_and_others(monkeypatch, capsys):
    from spikes import ik_pick_place as ipp

    _fake_look(monkeypatch, [_seen(0, "soma_t", (175, 320)), _seen(1, "soma_v", (320, 300))])
    seen_worlds = []
    real = pk.HandOverSkill.choose

    def choose(self, step, world, obj):
        seen_worlds.append(
            {o.id: (o.cls, o.pose_mm[:2], tuple(self.posture(o))) for o in world.objects}
        )
        return real(self, step, world, obj)

    monkeypatch.setattr(pk.HandOverSkill, "choose", choose)
    ipp.main([*ARGS, "--plan-only"])
    out = capsys.readouterr().out
    assert "→ H1" in out and "놓는 자세 (가르친 자세)" in out
    w = seen_worlds[0]
    assert w["piece"] == ("soma_t", (175, 320), tuple(SHAPES["soma_t"]))
    assert w["v1"] == ("soma_v", (320, 300), tuple(SHAPES["soma_v"]))  # 나머지는 장애물로


def test_to_slot_vision_skips_poor_fits_and_other_kinds(monkeypatch):
    from spikes import ik_pick_place as ipp

    _fake_look(monkeypatch, [_seen(0, "soma_t", (175, 320), iou=0.3)])
    with pytest.raises(SystemExit, match="집을 후보가 없습니다"):
        ipp.main([*ARGS, "--plan-only"])
    _fake_look(monkeypatch, [_seen(0, "soma_t", (175, 320))])
    with pytest.raises(SystemExit, match="soma_l"):
        ipp.main([*ARGS, "--plan-only", "--piece", "soma_l"])


def test_to_slot_vision_rejects_out_of_area_piece(monkeypatch):
    from spikes import ik_pick_place as ipp

    _fake_look(monkeypatch, [_seen(0, "soma_t", (175, 150))])  # y 150: 팔 1 이 못 닿음
    monkeypatch.setattr(ipp, "connect", lambda *_a: pytest.fail("범위 밖이면 연결 전에 끝"))
    with pytest.raises(SystemExit, match="본 조각"):
        ipp.main(ARGS)


def test_to_slot_vision_quit_does_not_connect(monkeypatch):
    from spikes import ik_pick_place as ipp

    _fake_look(monkeypatch, [_seen(0, "soma_t", (175, 320))], answer="q")
    monkeypatch.setattr(ipp, "connect", lambda *_a: pytest.fail("q 면 연결하지 않음"))
    ipp.main(ARGS)


def test_to_slot_vision_live_asks_piece_untouched_first(monkeypatch, tmp_path):
    from spikes import ik_pick_place as ipp
    from spikes.try_handover import DEFAULT_STANDBY

    monkeypatch.setattr(ipp, "LOG_DIR", tmp_path)
    _fake_look(monkeypatch, [_seen(0, "soma_t", (175, 320))])
    q = ipp.mat_solver("follower_1")(*DEFAULT_STANDBY["follower_1"], 0.0, None, False)
    arm = MockJointArm([*map(float, q[:5]), 40.0])
    arm.close = lambda: None
    monkeypatch.setattr(ipp, "connect", lambda *_a: arm)
    prompts = []

    def confirm(text):
        prompts.append(text)
        return False

    monkeypatch.setattr(ipp, "confirm", confirm)
    ipp.main(ARGS)
    assert "카메라로 본 뒤 조각을 건드리지 않았으면" in prompts[0]
    assert arm.sent == []


@pytest.mark.parametrize(
    ("extra", "msg"),
    [
        (["--from", "175", "320", "0"], "둘 다 줄 수 없음"),
        (["--reps", "2"], "한 번만"),
    ],
)
def test_to_slot_vision_rejects_conflicting_options(monkeypatch, extra, msg):
    from spikes import ik_pick_place as ipp

    monkeypatch.setattr(vp, "look", lambda *_a, **_k: pytest.fail("거부는 사진 찍기 전에"))
    with pytest.raises(SystemExit, match=msg):
        ipp.main([*ARGS, *extra])


def test_vision_and_image_need_to_slot():
    from spikes import ik_pick_place as ipp

    base = ["--arm", "follower_1", "--from", "175", "320", "0", "--open", "40", "--close", "5"]
    with pytest.raises(SystemExit, match="--to-slot 에서만"):
        ipp.main([*base, "--to", "220", "360", "0", "--vision"])
    with pytest.raises(SystemExit, match="--vision 과 같이"):
        ipp.main([*base, "--to-slot", "H1", "--piece", "soma_t", "--image", "a.jpg"])
    with pytest.raises(SystemExit, match="--from 이 필요"):
        ipp.main(["--arm", "follower_1", "--open", "40", "--close", "5", "--to", "220", "360", "0"])


@pytest.mark.parametrize("piece", ["soma_l", "soma_p", "soma_t"])
def test_vision_footprint_uses_same_center_and_yaw_as_skill(piece):
    """비전이 준 (가운데, 방향, 칸) 을 Skill 이 같은 자리로 본다 — 쌓인 자세 포함."""
    from app.skills.grasp import piece_corners

    for posture in resting_postures(SHAPES[piece]):
        squares = posture_polygon(posture.cells, 37.0, (210.0, 330.0), vp.CUBE_MM)
        seen = {tuple(np.round(p, 3)) for sq in squares for p in sq}
        skill = {
            (round(x, 3), round(y, 3))
            for x, y, _z in piece_corners(posture.cells, (210.0, 330.0), 37.0, vp.CUBE_MM)
        }
        assert seen == skill


# ---- Codex R10 ----


def test_top_view_ambiguous_posture_is_flagged_and_not_offered(monkeypatch, capsys):
    """세운 T 둘은 위에서 본 그림자가 같다 → rivals 로 알리고 집기 후보에서 뺀다."""
    from spikes import ik_pick_place as ipp

    standing = [p for p in resting_postures(SHAPES["soma_t"]) if p.layers == 2]
    mask = _mask_of(posture_polygon(standing[0].cells, 0.0, (175.0, 320.0), vp.CUBE_MM))
    monkeypatch.setattr(vp, "segment", lambda *_a, **_k: [("soma_t", 0.9, mask)])
    pieces, _ = vp.find_pieces(np.zeros((IMG_H, IMG_W, 3), np.uint8), fix_height=False, H=H_TEST)
    assert pieces[0].rivals
    _fake_look(monkeypatch, pieces)
    with pytest.raises(SystemExit, match="집을 후보가 없습니다"):
        ipp.main([*ARGS, "--plan-only"])
    assert "못 가림" in capsys.readouterr().out


def test_piece_next_to_another_is_not_offered(monkeypatch, capsys):
    from spikes import ik_pick_place as ipp

    a, b = _seen(0, "soma_t", (175, 320)), _seen(1, "soma_v", (175, 370))
    assert vp.footprint_gap(a, b) < ipp.NEIGHBOR_GAP_MM
    assert vp.footprint_gap(a, _seen(2, "soma_v", (320, 300))) > ipp.NEIGHBOR_GAP_MM
    _fake_look(monkeypatch, [a, b])
    with pytest.raises(SystemExit, match="집을 후보가 없습니다"):
        ipp.main([*ARGS, "--plan-only"])
    assert "벌린 집게가 닿을 수 있음" in capsys.readouterr().out


def test_footprint_gap_overlap_and_distance():
    a = _seen(0, "soma_t", (200, 300))
    assert vp.footprint_gap(a, _seen(1, "soma_t", (200, 300))) == 0.0
    # soma_t 기본 자세: x 3칸 · y 2칸 → 오른쪽 끝에서 40mm 떨어진 조각
    far = _seen(1, "soma_t", (200 + 75 + 40, 300))
    assert vp.footprint_gap(a, far) == pytest.approx(40.0, abs=0.01)


def test_saved_image_only_for_plan_only(monkeypatch):
    from spikes import ik_pick_place as ipp

    monkeypatch.setattr(vp, "look", lambda *_a, **_k: pytest.fail("거부는 사진 읽기 전에"))
    with pytest.raises(SystemExit, match="--plan-only 로만"):
        ipp.main([*ARGS, "--image", "a.jpg"])


def test_look_saves_annotated_image_under_non_ascii_path(monkeypatch, tmp_path):
    """cv2.imwrite 는 Windows 한글 경로에 False → 표시 사진이 실제로 생겨야 한다 (Codex R10)."""
    monkeypatch.setattr(vp, "LOG_DIR", tmp_path / "한글 폴더")
    monkeypatch.setattr(vp, "load_image", lambda _p: np.zeros((IMG_H, IMG_W, 3), np.uint8))
    monkeypatch.setattr(vp, "segment", lambda *_a, **_k: [])
    monkeypatch.setattr(vp, "app_top_h", lambda _rgb: H_TEST)
    monkeypatch.setattr(
        vp, "mat_homography", lambda _rgb, _h: {"H": _h, "err_mean_mm": 0, "err_max_mm": 0}
    )
    _pieces, _info, out = vp.look(Path("x.jpg"), 0.5, True)
    assert out is not None and out.exists() and out.stat().st_size > 0


def test_standing_l_turned_half_is_flagged():
    """세운 L: 180° 돌려도 그림자가 같지만 기둥이 반대쪽 → 같은 자세 안의 방향도 못 가린다."""
    hits = 0
    for posture in resting_postures(SHAPES["soma_l"]):
        fit = PieceFit(
            "soma_l", posture.index, posture.cells, 20.0, (0, 0, 0), posture.layers, 1, 1
        )
        hits += vp.turn_ambiguous(fit)
    assert hits >= 1
    flat_t = resting_postures(SHAPES["soma_t"])[0]
    fit = PieceFit("soma_t", 0, flat_t.cells, 20.0, (0, 0, 0), 1, 1, 1)
    assert not vp.turn_ambiguous(fit)  # 누운 T 는 돌리면 그림자가 다르다


def test_standing_l_mask_is_not_offered(monkeypatch):
    for posture in resting_postures(SHAPES["soma_l"]):
        fit = PieceFit("soma_l", posture.index, posture.cells, 0.0, (0, 0, 0), posture.layers, 1, 1)
        if vp.turn_ambiguous(fit):
            break
    mask = _mask_of(posture_polygon(posture.cells, 0.0, (175.0, 320.0), vp.CUBE_MM))
    monkeypatch.setattr(vp, "segment", lambda *_a, **_k: [("soma_l", 0.9, mask)])
    pieces, _ = vp.find_pieces(np.zeros((IMG_H, IMG_W, 3), np.uint8), fix_height=False, H=H_TEST)
    assert pieces[0].rivals


class _FakeCam:
    frames: list = []

    def __init__(self, index):
        self.index, self.error = index, ""
        self.left = list(self.frames)

    def open(self):
        return "연결됨"

    def read(self):
        return (self.left.pop(0) if self.left else None), None

    def close(self):
        pass


def _varying(n):
    out = []
    for i in range(n):
        f = np.zeros((4, 4, 3), np.uint8)
        f[1, 1, 1] = i + 10
        out.append(f)
    return out


def test_grab_top_rejects_frozen_frames(monkeypatch):
    from app.hw import camera

    still = np.zeros((4, 4, 3), np.uint8)
    monkeypatch.setattr(camera, "HP60CCamera", _FakeCam)
    _FakeCam.frames = [still.copy() for _ in range(5)]
    with pytest.raises(RuntimeError, match="멈춘 화면"):
        vp.grab_top(0, gap_s=0)
    # 도중에 멈춤 (A B B B B) · 마지막만 같음 · 한 장 못 읽음 → 모두 거부 (Codex R10-3)
    a, b = still.copy(), still.copy()
    b[0, 0, 0] = 1
    for frames in ([a, b, b, b, b], [*_varying(4), _varying(4)[-1]], _varying(4)):
        _FakeCam.frames = [f.copy() for f in frames]
        with pytest.raises(RuntimeError, match="멈춘 화면"):
            vp.grab_top(0, gap_s=0)
    live = _varying(5)
    live[-1][0, 0, 0] = 3
    _FakeCam.frames = live
    assert vp.grab_top(0, gap_s=0)[0, 0, 0] == 3


def test_top_camera_comes_from_config_or_option(monkeypatch):
    monkeypatch.setattr(vp, "_devices", lambda: {"cameras": {"top": "none"}})
    with pytest.raises(ValueError, match="--top-camera"):
        vp.top_camera_index()
    assert vp.top_camera_index("hp60c:1") == 1
    monkeypatch.setattr(vp, "_devices", lambda: {"cameras": {"top": "hp60c"}})
    assert vp.top_camera_index() == 0
    with pytest.raises(ValueError, match="HP60C"):
        vp.top_camera_index("usb:0")


def test_app_top_h_checks_image_size(monkeypatch):
    """12/09: 앱과 같은 위 카메라 H 를 쓰고, 보정한 사진 크기와 다르면 쓰지 않는다."""
    from app.vision import world_state as vw

    monkeypatch.setattr(vw, "load_top_h", lambda: (np.eye(3), (640, 480), "시험"))
    assert np.array_equal(vp.app_top_h(np.zeros((480, 640, 3), np.uint8)), np.eye(3))
    with pytest.raises(ValueError, match="사진 크기"):
        vp.app_top_h(np.zeros((1000, 1300, 3), np.uint8))
    monkeypatch.setattr(vw, "load_top_h", lambda: (None, None, "보정 없음"))
    with pytest.raises(ValueError, match="보정 없음"):
        vp.app_top_h(np.zeros((480, 640, 3), np.uint8))
