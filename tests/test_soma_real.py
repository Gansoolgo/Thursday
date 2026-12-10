"""실물 시험 도구의 계산 부분 (#16). 자세를 아는 가짜 카메라로 처음부터 끝까지."""

import numpy as np
import pytest
from test_depth_topview import H_IMG, W, _homography, _look_at, _render

from app.core import soma
from app.vision import cube_reader as cr
from app.vision import soma_real as sr

POSE = cr.CubePose(250.0, 150.0, 0.0)


def _boxes(levels: np.ndarray):
    """칸 높이 3×3 → 상자 목록 (받침 자리 기준)."""
    out = []
    for i in range(3):
        for j in range(3):
            if levels[i, j] > 0:
                x0, y0 = POSE.x + i * 25, POSE.y + j * 25
                out.append((x0, y0, x0 + 25, y0 + 25, float(levels[i, j])))
    return out


@pytest.fixture(scope="module")
def cam():
    K, R, t = _look_at(np.array([300.0, 520.0, 730.0]), [290.0, 210.0, 0.0], f=585.0)
    return K, R, t, _homography(K, R, t)


@pytest.fixture
def sess(cam, tmp_path):
    K, R, t, Hm = cam
    s = sr.Session.new(tmp_path, "s1")
    s.cal = sr.calibrate(Hm, _render(K, R, t, []), POSE)
    s.save()
    return s


def test_calibrate_and_empty(cam, sess):
    K, R, t, Hm = cam
    ok, hts = sr.check_empty(sess.cal, _render(K, R, t, []))
    assert ok, hts
    ok, _ = sr.check_empty(sess.cal, _render(K, R, t, _boxes(np.diag([25.0, 0, 0]))))
    assert not ok


def test_blocks_give_scale_near_one(cam, sess):
    K, R, t, Hm = cam
    truth = sr.parse_blocks("0,0=25 2,0=50 1,2=75")
    r = sr.measure_blocks(sess.cal, _render(K, R, t, _boxes(truth)), truth)
    assert r["scale"] == pytest.approx(1.0, abs=0.05)
    assert r["err_mm"] < 3


# ---------------- 블록으로 큐브 자리 다듬기 (자로 잰 --origin 오차 줄이기) ----------------
TRUTH = "0,0=25 2,0=50 1,2=75"


def _wrong(sess, dx, dy, dyaw):
    """자로 잘못 잰 자리 (진짜 POSE 에서 dx · dy mm, dyaw 도 틀림)."""
    sess.cal.pose = [POSE.x + dx, POSE.y + dy, POSE.yaw_deg + dyaw]
    return sess.cal


@pytest.mark.parametrize("dx, dy, dyaw", [(6, -5, 3), (-4, 7, -2), (0, 0, 0)])
def test_refine_pose_finds_the_true_place(cam, sess, dx, dy, dyaw):
    K, R, t, _ = cam
    truth = sr.parse_blocks(TRUTH)
    d = _render(K, R, t, _boxes(truth))
    r = sr.refine_pose(_wrong(sess, dx, dy, dyaw), d, truth)
    x, y, yaw = r["pose"]
    assert r["ok"], r
    assert np.hypot(x - POSE.x, y - POSE.y) < 1.5, r
    assert abs(yaw - POSE.yaw_deg) <= 1.0, r
    assert r["moved_mm"] == pytest.approx(np.hypot(x - POSE.x - dx, y - POSE.y - dy), abs=0.01)
    assert r["err_mm"] <= r["err_before_mm"]


def test_refine_pose_says_when_the_origin_is_too_far(cam, sess):
    """다듬는 범위(±10 mm) 밖으로 틀리면 끝에 걸림 → ok False (받침 · 자 다시 확인)."""
    K, R, t, _ = cam
    truth = sr.parse_blocks(TRUTH)
    r = sr.refine_pose(_wrong(sess, 18, 0, 0), _render(K, R, t, _boxes(truth)), truth)
    assert not r["ok"] and r["reason"]


def test_refine_pose_needs_blocks(cam, sess):
    K, R, t, _ = cam
    r = sr.refine_pose(sess.cal, _render(K, R, t, []), np.zeros((3, 3)))
    assert not r["ok"] and r["pose"] == list(sess.cal.pose)


def test_read_step_and_record_roundtrip(cam, sess):
    K, R, t, Hm = cam
    sess.cal.blur_mm = 2.0  # 가짜 카메라는 흐림이 거의 없다
    p = "soma_v"
    c = next(c for c in soma.placements(p) if all(z == 0 for _, _, z in c) and (0, 0, 0) in c)
    levels, _ = cr._levels({p: c})
    g, hts = sr.read_step(sess, _render(K, R, t, _boxes(levels)))
    assert g.piece == p and g.cells == c, (g, hts)
    res = sr.judge(g.piece, sorted(g.cells), "정상으로 놓음", p, sorted(c))
    sess.record({"situation": "정상으로 놓음", "result": res})
    sess.placed[p] = sorted(c)
    sess.save()
    again = sr.Session.load(sess.folder)
    assert again.before() == {p: c}
    assert again.cal.blur_mm == 2.0
    assert "| 정상으로 놓음 | 1 | 0 | 0 |" in sr.summarize(again.steps())


def test_judge_rules():
    assert sr.judge(None, None, "덜 끼움 (눌러 달라고 해야 함)", None, None) == "모름"
    assert sr.judge("soma_v", [(0, 0, 0)], "덜 끼움 (눌러 달라고 해야 함)", None, None) == "틀림"
    assert sr.judge("soma_v", [(0, 0, 0)], "정상으로 놓음", "soma_v", [(0, 0, 0)]) == "맞음"
    assert sr.judge("soma_l", [(0, 0, 0)], "정상으로 놓음", "soma_v", [(0, 0, 0)]) == "틀림"
    assert sr.judge(None, None, "정상으로 놓음", "soma_v", [(0, 0, 0)]) == "모름"


def test_label_image_higher_score_on_top():
    m1 = np.zeros((2, 2), bool)
    m1[0] = True
    m2 = np.ones((2, 2), bool)
    lab = sr.label_image([("soma_v_0", 0.9, m1), ("soma_l_0", 0.5, m2)], (2, 2, 3))
    assert lab[0, 0] == "soma_v" and lab[1, 1] == "soma_l"


def test_read_step_uses_model_names(cam, sess):
    K, R, t, Hm = cam
    sess.cal.blur_mm = 2.0
    p = "soma_v"
    c = next(c for c in soma.placements(p) if all(z == 0 for _, _, z in c) and (0, 0, 0) in c)
    levels, _ = cr._levels({p: c})
    depth = _render(K, R, t, _boxes(levels))
    piece_px = (_render(K, R, t, []).astype(int) - depth.astype(int)) > 10  # 조각 픽셀만
    one = np.where(piece_px, "soma_v", "").astype(object)
    g, _ = sr.read_step(sess, depth, one)
    assert g.piece == "soma_v"
    two = one.copy()
    two[piece_px & ((np.arange(depth.shape[1]) // 8) % 2 == 0)] = "soma_l"  # 줄무늬 → 둘 다
    g, _ = sr.read_step(sess, depth, two)
    assert g.piece is None and "둘 이상" in g.reason


def test_photo_iou_prefers_true_place(cam, sess):
    """사진 겹침: 진짜 자리는 높고, 한 칸 옆 자리는 낮다 (팀 3D 자세 맞추기와 같은 그리기)."""
    p = "soma_v"
    flat = [c for c in soma.placements(p) if all(z == 0 for _, _, z in c)]
    true = next(c for c in flat if (0, 0, 0) in c)
    other = next(c for c in flat if (0, 0, 0) not in c and (2, 2, 0) in c)
    ids, names = sr.render_ids(sess.cal.model(), sess.cal.cube_pose(), {p: true}, (H_IMG, W))
    mask = ids == names.index(p) + 1
    assert mask.sum() > 200
    assert sr.photo_iou(sess.cal, {}, p, true, mask) > 0.95
    assert sr.photo_iou(sess.cal, {}, p, other, mask) < 0.3
