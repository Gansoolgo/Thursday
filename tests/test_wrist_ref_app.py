"""app/vision/wrist_ref.py: spike 에서 옮긴 계산이 같은 입력에 같은 숫자를 내는지 (설계 Q6 나).

spike (spikes/wrist_grasp_flow.py · wrist_align_check.py · wrist_ruler_ui.py · soma_table_check.py)
를 같이 불러 결과를 그대로 비교한다. 팔 · 카메라 · 모델 없음.
"""

import dataclasses
import itertools
import json
import math
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("cv2")

from test_wrist_ref import render  # noqa: E402

from app.skills.grasp import SHAPES  # noqa: E402
from app.vision import backend  # noqa: E402
from app.vision import wrist_align as wa  # noqa: E402
from app.vision import wrist_ref as wr  # noqa: E402
from spikes import soma_table_check as stc  # noqa: E402
from spikes import wrist_align_check as wc  # noqa: E402
from spikes import wrist_grasp_flow as gf  # noqa: E402
from spikes import wrist_ruler_ui as ui  # noqa: E402

PIECES = sorted(SHAPES)
CORNERS = [(100, 265), (160, 300), (237.5, 181.25), (-40, 410)]
YAWS = [0.0, 30.0, -47.5, 90.0, 179.0, 233.3]
CELLS, TARGET = SHAPES["soma_l"], (1, 0, 0)


def same(a, b):
    """숫자가 비트까지 같다 (np 배열 · 튜플 · 실수)."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    assert a.shape == b.shape and np.array_equal(a, b), (a, b)


def test_app_does_not_import_spikes():
    src = Path(wr.__file__).read_text(encoding="utf-8")
    assert "from spikes" not in src and "import spikes" not in src


def test_constants_match_spike():
    assert wr.CUBE == gf.CUBE and wr.MATCH_RMS_MM == gf.MATCH_RMS_MM
    assert wr.MAX_OPEN_MM == gf.MAX_OPEN_MM
    assert wr.BOX_GROW == wc.BOX_GROW and wr.HAND_MAX == ui.HAND_MAX


@pytest.mark.parametrize(
    "deg", [-270.0, -180.0, -90.0, -45.5, 0.0, 33.3, 90.0, 120.0, 180.0, 359.9]
)
def test_rot_and_wrap_same(deg):
    same(wr.rot(deg), gf.rot(deg))
    assert wr.wrap90(deg) == gf.wrap90(deg) and wr.wrap180(deg) == gf.wrap180(deg)


@pytest.mark.parametrize("piece", PIECES)
def test_footprint_same(piece):
    for corner, yaw in itertools.product(CORNERS, YAWS):
        same(
            wr.piece_center_from_corner(piece, corner, yaw),
            stc.piece_center_from_corner(piece, corner, yaw),
        )
        c1, f1, m1 = wr.ref_footprint(piece, corner, yaw)
        c2, f2, m2 = gf.ref_footprint(piece, corner, yaw)
        assert c1 == c2
        same(f1, f2)
        same(m1, m2)
        same(wr.cell_centers(c1, yaw, m1), gf.cell_centers(c2, yaw, m2))


SYMMETRIC = {"soma_z"}  # 눕힌 자세 0번이 180° 돌려도 같은 조각 (똑같이 맞는 θ 가 둘)


@pytest.mark.parametrize("piece", sorted(set(PIECES) - SYMMETRIC))
def test_match_footprint_same(piece):
    _, ref, _ = gf.ref_footprint(piece, (100, 265))
    rng = np.random.default_rng(7)
    cases = []
    for corner, yaw in itertools.product(CORNERS[1:], YAWS):
        _, now, _ = gf.ref_footprint(piece, corner, yaw)
        cases += [now, now[::-1], now + rng.normal(0, 1.5, now.shape), now * [-1, 1]]
    cases.append(ref[:-1])  # 칸 수가 다름 → inf
    for now in cases:
        th1, t1, r1 = wr.match_footprint(ref, now)
        th2, t2, r2 = gf.match_footprint(ref, now)
        assert th1 == th2 and (r1 == r2 or (math.isinf(r1) and math.isinf(r2)))
        same(t1, t2)


@pytest.mark.parametrize("piece", sorted(SYMMETRIC))
def test_symmetric_piece_picks_smallest_turn(piece):
    """대칭 조각: 칸 순서와 상관없이 |θ| 가 작은 쪽 (spike 는 순서에 따라 +90 · -90, 12/07 Codex).

    |θ| 가 같으면 (±90) + 쪽. rms 는 spike 와 같다."""
    _, ref, _ = wr.ref_footprint(piece, (100, 265))
    for corner, yaw in itertools.product(CORNERS[1:], YAWS):
        _, now, _ = wr.ref_footprint(piece, corner, yaw)
        want = wr.wrap180(yaw)
        want = want - 180.0 if want > 90.0 else want + 180.0 if want <= -90.0 else want
        for perm in itertools.permutations(range(len(now))):
            th, t, rms = wr.match_footprint(ref, now[list(perm)])
            assert abs(wr.wrap180(th - want)) < 1e-6 and rms < 1e-6
            assert math.isclose(rms, gf.match_footprint(ref, now[list(perm)])[2], abs_tol=1e-9)
    _, now, _ = wr.ref_footprint(piece, (160, 300), 90.0)
    ths = {
        round(wr.match_footprint(ref, now[list(p)])[0], 6) for p in itertools.permutations(range(4))
    }
    assert ths == {90.0}


@pytest.mark.parametrize("piece", sorted(SYMMETRIC))
def test_symmetric_tie_ignores_float_noise(piece):
    """정답 · 지금 칸 순서를 둘 다 바꿔도 같은 θ (±90° 가 부동소수점으로 갈리던 자리)."""
    from app.vision import soma_pose as sp

    cells = sp.resting_postures(SHAPES[piece])[0].cells
    for ca, cb, yaw in [
        ((161.439, 280.303), (246.893, 499.013), 90.0),
        ((7.7, 3.1), (-50.3, 91.9), -90.0),
    ]:
        ref = wr.cell_centers(cells, 0.0, ca)
        now = wr.cell_centers(cells, yaw, cb)
        ths = set()
        for pa in itertools.permutations(range(len(ref))):
            for pb in itertools.permutations(range(len(now))):
                ths.add(round(wr.match_footprint(ref[list(pa)], now[list(pb)])[0], 6))
        assert ths == {90.0}, ths


def test_match_ref_checks_piece_and_posture():
    """자세가 달라도 위에서 본 칸 배치가 같을 수 있다 (P 0·1) → 자세가 다르면 맞춤 없음."""
    from app.vision import soma_pose as sp

    a, _ = fake_ref_pair()
    rs = dataclasses.replace(a, piece="soma_p", foot=wr.ref_footprint("soma_p", (100, 265))[1])
    ps = sp.resting_postures(SHAPES["soma_p"])
    f0 = wr.cell_centers(ps[0].cells, 30.0, (200.0, 300.0))
    f1 = wr.cell_centers(ps[1].cells, 30.0, (200.0, 300.0))
    assert (
        min(
            wr.match_footprint(rs.foot, wr.cell_centers(ps[1].cells, y, (200, 300)))[2]
            for y in (0, 90, 180, 270)
        )
        < 1e-6
    )  # 칸 배치만으로는 못 가림
    assert wr.match_ref(rs, "soma_p", 0, f0)[2] < 1e-6
    assert math.isinf(wr.match_ref(rs, "soma_p", 1, f1)[2])
    assert math.isinf(wr.match_ref(rs, "soma_l", 0, f0)[2])


def test_posture_saved_and_old_files_are_posture_0(tmp_path):
    a, b = fake_ref_pair()
    gf.save_ref(b, tmp_path / "spike.npz")
    assert wr.load_ref(tmp_path / "spike.npz").posture == 0
    wr.save_ref(dataclasses.replace(a, posture=2), tmp_path / "p2.npz")
    assert wr.load_ref(tmp_path / "p2.npz").posture == 2


def test_match_footprint_behaviour():
    """spike 시험과 같은 장면: 30° 돌린 L 을 찾고, 거울상은 거절."""
    _, ref, _ = wr.ref_footprint("soma_l", (100, 265))
    _, now, _ = wr.ref_footprint("soma_l", (160, 300), 30.0)
    th, t, rms = wr.match_footprint(ref, now[::-1])
    assert abs(th - 30.0) < 1e-6 and rms < 1e-6
    assert wr.match_footprint(ref, now * [-1, 1])[2] > wr.MATCH_RMS_MM


@pytest.mark.parametrize("piece", PIECES)
def test_ref_grasp_same(piece):
    for corner in CORNERS:
        try:
            xy2, yaw2 = gf.ref_grasp(piece, corner)
        except SystemExit:
            with pytest.raises(ValueError):
                wr.ref_grasp(piece, corner)
            continue
        xy1, yaw1 = wr.ref_grasp(piece, corner)
        same(xy1, xy2)
        assert yaw1 == yaw2


def test_ref_grasp_l_middle_cell():
    xy, yaw = wr.ref_grasp("soma_l", (100, 265))
    assert np.allclose(xy, (137.5, 277.5)) and yaw == 90.0


def fake_ref_pair():
    """같은 값으로 만든 (app RefSet, spike RefSet)."""
    ref0 = render(CELLS, TARGET, 0, 0, 0)
    s = [
        (render(CELLS, TARGET, dx, dy, 0), (dx, dy))
        for dx, dy in [(8, 0), (-8, 0), (0, 8), (0, -8)]
    ]
    ref = wa.fit_ref(ref0, s)
    _, foot, _ = gf.ref_footprint("soma_l", (100, 265))
    args = (
        ref,
        np.array([137.2, 294.6, 35.1]),
        foot,
        np.array([137.5, 277.5]),
        90.0,
        90.0,
        45.0,
        "follower_1",
        "soma_l",
    )
    return wr.RefSet(*args), gf.RefSet(*args)


def test_view_and_grasp_same():
    a, b = fake_ref_pair()
    rng = np.random.default_rng(3)
    for theta in [0.0, 90.0, -12.5, 30.0, 178.0, -179.9, 7.31]:
        for _ in range(5):
            t = rng.uniform(-200, 200, 2)
            assert wr.view_target(a, theta, t) == gf.view_target(b, theta, t)
            assert wr.grasp_from(a, theta, t) == gf.grasp_from(b, theta, t)


def test_view_target_follows_piece():
    a, _ = fake_ref_pair()
    v = wr.view_target(a, 90.0, np.array([10.0, 0.0]))
    assert math.isclose(v["x"], -294.6 + 10.0, abs_tol=0.01) and math.isclose(v["y"], 137.2)
    assert wr.grasp_from(a, 90.0, np.array([10.0, 0.0]))["yaw"] == 0.0


def assert_refset_equal(x, y):
    same(x.ref.mask, y.ref.mask)
    same(x.ref.J, y.ref.J)
    assert x.ref.k_yaw == y.ref.k_yaw
    for k in ("g_ref", "foot", "grasp"):
        same(getattr(x, k), getattr(y, k))
    for k in ("grasp_yaw", "view_yaw", "view_z", "arm", "piece"):
        assert getattr(x, k) == getattr(y, k)


def test_reads_spike_file_and_spike_reads_app_file(tmp_path):
    """spike 가 저장한 세트를 app 이 그대로 읽고, app 이 저장한 한 파일 세트를 spike 가 읽는다."""
    a, b = fake_ref_pair()
    gf.save_ref(b, tmp_path / "spike.npz")
    got = wr.load_ref(tmp_path / "spike.npz")
    assert_refset_equal(got, a)
    assert got.view_seed is None and got.corner is None
    wr.save_ref(a, tmp_path / "app.npz")
    assert_refset_equal(gf.load_ref(tmp_path / "app.npz"), a)


def test_ref_extra_fields_and_split_j(tmp_path):
    """촬영 때 값 (씨앗 관절 · 모서리) 저장, J 를 (팔, 층) 파일로 따로 둔 세트 (Q4 나)."""
    a, _ = fake_ref_pair()
    rs = dataclasses.replace(a, view_seed=(-28.3, 21.3, -19.9, 95.0, -19.5), corner=(100.0, 265.0))
    jp = wr.j_path("follower_1", 1, tmp_path)
    wr.save_j(jp, a.ref.J, a.ref.k_yaw)
    p = wr.ref_path("follower_1", "soma_l", tmp_path)
    assert p.name == "follower_1_soma_l.npz" and jp.name == "follower_1_J_1.npz"
    wr.save_ref(rs, p, j_name=jp.stem)
    with np.load(p) as d:
        assert "J" not in d.files
    back = wr.load_ref(p)
    assert_refset_equal(back, a)
    assert back.view_seed == rs.view_seed and back.corner == (100.0, 265.0)
    jp.unlink()
    with pytest.raises(FileNotFoundError):
        wr.load_ref(p)


def test_split_j_measured_in_another_direction_is_refused(tmp_path):
    """J 를 다른 보는 방향으로 다시 재서 덮어쓰면 옛 세트는 그 J 로 쓰지 않는다 (12/09 Codex F6)."""
    a, _ = fake_ref_pair()
    jp = wr.j_path("follower_1", 1, tmp_path)
    p = wr.ref_path("follower_1", "soma_l", tmp_path)
    wr.save_j(jp, a.ref.J, a.ref.k_yaw, a.view_yaw)
    wr.save_ref(a, p, j_name=jp.stem)
    assert_refset_equal(wr.load_ref(p), a)  # 같은 방향이면 그대로
    wr.save_j(jp, a.ref.J, a.ref.k_yaw, a.view_yaw + 90.0)  # j --overwrite --view-yaw 다른 값
    with pytest.raises(ValueError, match="방향"):
        wr.load_ref(p)


def test_load_ref_without_j_fails(tmp_path):
    a, _ = fake_ref_pair()
    p = tmp_path / "x.npz"
    np.savez_compressed(
        p,
        mask=a.ref.mask,
        g_ref=a.g_ref,
        foot=a.foot,
        grasp=a.grasp,
        meta=json.dumps(
            {"grasp_yaw": 0, "view_yaw": 0, "view_z": 45, "arm": "follower_1", "piece": "soma_l"}
        ),
    )
    with pytest.raises(ValueError):
        wr.load_ref(p)


def fake_hits():
    m1 = np.zeros((40, 40), bool)
    m1[5:25, 5:25] = True
    m1[35:38, 35:38] = True  # 넓힌 상자에 걸린 배경 조각
    m2 = np.zeros((40, 40), bool)
    m2[2:6, 30:39] = True
    m3 = np.zeros((40, 40), bool)
    m3[28:34, 2:12] = True
    return [("soma_l_0", 0.9, m1), ("soma_v_0", 0.8, m2), ("soma_l_1", 0.7, m3)]


def test_masks_same(monkeypatch):
    """손목 마스크: 상자 넓힘 · 가장 큰 덩어리 · 조각 고르기가 spike 와 같다."""
    seen = []

    def fake(path, device, rgb, confidence=0.5, box_grow=0.0):
        seen.append((path, device, box_grow))
        return fake_hits()

    monkeypatch.setattr(backend, "soma_segmentation", fake)
    monkeypatch.setattr(wr, "SEG_SCALE", 1.0)  # 모양 비교라 안 줄임 (줄이기는 test_wrist_ref)
    monkeypatch.setattr(wc, "model_path", lambda: Path("m.xml"))
    monkeypatch.setattr(wc, "model_device", lambda: "CPU")
    rgb = np.zeros((40, 40, 3), np.uint8)
    h1 = wr.all_masks(rgb, (Path("m.xml"), "CPU"))
    h2 = wc.all_masks(rgb)
    assert seen[0] == seen[1] == (Path("m.xml"), "CPU", wr.BOX_GROW)
    assert [(p, s) for p, s, _ in h1] == [(p, s) for p, s, _ in h2]
    for (_, _, x), (_, _, y) in zip(h1, h2, strict=True):
        assert np.array_equal(x, y)
    assert h1[0][2].sum() == 400 and not h1[0][2][36, 36]
    for piece in ("soma_l", "soma_v", "soma_t", None):
        x, y = wr.pick_mask(h1, piece), ui.pick_mask(h2, piece)
        assert (x is None and y is None) or np.array_equal(x, y)
    assert np.array_equal(wr.wrist_mask(rgb, "soma_l", (Path("m.xml"), "CPU")), h1[0][2])


def test_seg_model_from_config(tmp_path):
    """모델 · 추론 장치는 config 에서 (없으면 CPU). 코드에 장치를 박지 않는다 (D-17)."""
    folder = tmp_path / "seg"
    folder.mkdir()
    (folder / "best.xml").write_text("x", encoding="utf-8")
    cfg = tmp_path / "devices.yaml"
    cfg.write_text(
        f"models: {{soma_seg: '{folder.as_posix()}'}}\ninference: {{soma_seg: NPU}}\n", "utf-8"
    )
    assert wr.seg_model(cfg) == (folder / "best.xml", "NPU")
    cfg.write_text(
        f"models: {{soma_seg: '{folder.as_posix()}'}}\ninference: {{asr: GPU}}\n", "utf-8"
    )
    assert wr.seg_model(cfg)[1] == "CPU"
    cfg.write_text(f"models: {{soma_seg: '{(tmp_path / 'none').as_posix()}'}}\n", "utf-8")
    with pytest.raises(FileNotFoundError):
        wr.seg_model(cfg)


def test_red_piece_cut_by_the_edge_is_not_taken_for_a_hand():
    """12/16 12:08 팔 2 Z: 가장자리에 잘린 빨간 조각 (340~360°) 이 살색 3.0% 로 잡혀 멈췄다."""
    rgb = np.full((480, 640, 3), 120, np.uint8)
    rgb[300:, :150] = (170, 105, 125)  # 색상 341°, YCrCb 로는 살색 범위
    assert wr.hand_fraction(rgb, None) < 0.001
    assert not wr.hand_visible(rgb, None)
    rgb[380:, 200:500] = (215, 160, 130)  # 손
    assert wr.hand_visible(rgb, None)


def test_yellow_piece_is_not_taken_for_a_hand():
    """12/16: 옆 칸 노란 조각 (실물 색 192 · 182 · 124, 색상 52°) 이 살색 8.9% 로 잡혀 멈췄다.

    색상이 피부 (10~30°) 와 다르면 살색에서 뺀다. 진짜 손은 그대로 잡는다.
    """
    rgb = np.full((480, 640, 3), 120, np.uint8)
    rgb[:300, :150] = (192, 182, 124)  # 노란 조각이 화면 왼쪽을 채움
    assert wr.hand_fraction(rgb, None) < 0.001
    assert not wr.hand_visible(rgb, None)
    rgb[380:, 200:500] = (215, 160, 130)  # 손 (살색)
    assert wr.hand_visible(rgb, None)
    for tan in ((198, 150, 110), (224, 172, 150), (141, 85, 60)):  # 황갈 · 보통 · 어두운 피부
        hand = np.full((480, 640, 3), 120, np.uint8)
        hand[380:, 200:500] = tan
        assert wr.hand_visible(hand, None), tan


def test_hand_same():
    """손목 사진 속 손 (살색): spike 와 같은 비율, 같은 문턱."""
    m = render(CELLS, TARGET, 0, 0, 0)
    rgb = np.full((*m.shape, 3), 120, np.uint8)
    rgb[m] = (230, 110, 30)  # 주황 조각
    assert wr.hand_fraction(rgb, m) == ui.hand_fraction(rgb, m) < wr.HAND_MAX
    assert not wr.hand_visible(rgb, m)
    rgb[380:, :300] = (215, 160, 130)  # 손 (살색)
    assert wr.hand_fraction(rgb, m) == ui.hand_fraction(rgb, m) > wr.HAND_MAX
    assert wr.hand_visible(rgb, m)
    assert wr.hand_fraction(rgb, None) == ui.hand_fraction(rgb, None)
