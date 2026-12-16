"""정답 사진과 비교하는 손목 맞추기 (wrist_align.fit_ref · compare_ref): 3D 가짜 손목 카메라로 확인.

카메라는 집게에 붙어 비스듬히 아래 앞을 본다 (위치 · 각도는 아무 값, 프로그램은 모른다).
조각은 칸 전체(옆면 · 아래층 포함)가 사진에 보인다. 팔 · 카메라 없음.
"""

import math
from pathlib import Path

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")

from app.skills.grasp import SHAPES  # noqa: E402
from app.vision import wrist_align as wa  # noqa: E402
from app.vision import wrist_ref as wr  # noqa: E402

CUBE = 25.0
F, W, H = 330.0, 640, 480
CAM_POS = np.array([5.0, -40.0, 95.0])  # 집게 좌표 (원점 = 정답 자리의 집게 밑, 작업대 높이 0)
CAM_LOOK = np.array([0.0, 10.0, 0.0])


def cam_axes():
    z = CAM_LOOK - CAM_POS
    z /= np.linalg.norm(z)
    x = np.cross(z, [0, 0, 1.0])
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    return np.stack([x, y, z])


R_CAM = cam_axes()


def render(cells, target, dx, dy, a_deg):
    """집게가 정답 자리에서 (dx, dy) mm 옮기고 a° (반시계) 돌아 있을 때 보이는 조각 마스크."""
    c = np.asarray(cells, float)
    t = (np.asarray(target, float)[:2] + 0.5) * CUBE  # 집을 칸 가운데 = 정답 자리 원점
    a = math.radians(a_deg)
    Rg = np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]])
    img = np.zeros((H, W), np.uint8)
    box = np.array([[i, j, k] for i in (0, 1) for j in (0, 1) for k in (0, 1)], float)
    for cell in c:
        P = (box + cell) * CUBE - [t[0], t[1], 0]  # 작업대 (정답 자리 기준)
        Pg = (P - [dx, dy, 0]) @ Rg  # 집게 좌표
        q = (Pg - CAM_POS) @ R_CAM.T
        uv = np.c_[F * q[:, 0] / q[:, 2] + W / 2, F * q[:, 1] / q[:, 2] + H / 2]
        hull = cv2.convexHull(np.round(uv * 16).astype(np.int32))
        cv2.fillConvexPoly(img, hull, 1, shift=4)
    return img > 0


def make_ref(cells, target):
    ref = render(cells, target, 0, 0, 0)
    moves = [(8, 0), (-8, 0), (0, 8), (0, -8)]
    samples = [(render(cells, target, dx, dy, 0), (dx, dy)) for dx, dy in moves]
    yaws = [(render(cells, target, 0, 0, a), a) for a in (-8, 8)]
    return wa.fit_ref(ref, samples, yaws)


@pytest.mark.parametrize("piece,target", [("soma_l", (1, 0, 0)), ("soma_p", (0, 0, 1))])
@pytest.mark.parametrize("dx,dy,a", [(4, -6, 0), (-7, 3, 5), (2, 9, -6), (0, 0, 0)])
def test_compare_ref_finds_offset(piece, target, dx, dy, a):
    cells = SHAPES[piece]
    ref = make_ref(cells, target)
    off = wa.compare_ref(ref, render(cells, target, dx, dy, a))
    assert off.status == "OK"
    # 고칠 양 = 반대로
    assert abs(off.dx_mm + dx) < 2.5 and abs(off.dy_mm + dy) < 2.5
    assert abs(off.dyaw_deg + a) < 2.5


def test_loop_converges_in_three_steps():
    cells, target = SHAPES["soma_t"], (1, 0, 0)
    ref = make_ref(cells, target)
    dx, dy, a = 9.0, -7.0, 6.0
    for _ in range(3):
        off = wa.compare_ref(ref, render(cells, target, dx, dy, a))
        dx, dy, a = dx + off.dx_mm, dy + off.dy_mm, a + off.dyaw_deg
    assert math.hypot(dx, dy) < 1.0 and abs(a) < 1.0


def test_rotation_sign_default_without_yaw_samples():
    cells, target = SHAPES["soma_l"], (1, 0, 0)
    ref0 = render(cells, target, 0, 0, 0)
    s = [(render(cells, target, d[0], d[1], 0), d) for d in [(8, 0), (0, 8), (-8, 0)]]
    ref = wa.fit_ref(ref0, s)
    off = wa.compare_ref(ref, render(cells, target, 0, 0, 6))
    assert off.dyaw_deg < -3  # 반시계로 돌아 있으면 시계로 고침


def test_fit_ref_needs_two_directions():
    cells, target = SHAPES["soma_v"], (0, 0, 0)
    ref = render(cells, target, 0, 0, 0)
    with pytest.raises(ValueError):
        wa.fit_ref(
            ref,
            [(render(cells, target, 5, 0, 0), (5, 0)), (render(cells, target, 9, 0, 0), (9, 0))],
        )


def test_not_found_and_too_far():
    cells, target = SHAPES["soma_v"], (0, 0, 0)
    ref = make_ref(cells, target)
    assert wa.compare_ref(ref, None).status == "NOT_FOUND"
    assert wa.compare_ref(ref, np.zeros((H, W), bool)).status == "NOT_FOUND"
    assert wa.compare_ref(ref, render(cells, target, 20, 0, 0)).status == "TOO_FAR"


def test_moves_from_ref_zero_at_ref():
    from spikes import wrist_align_check as wc

    q0 = [0.0, -20.0, 40.0, 70.0, 0.0, 10.0]
    q1 = [0.0, -20.0, 40.0, 70.0, 5.0, 10.0]  # 손목만 돌림 → 옮김 거의 0, 돌림 ±5°
    rows = [{"joints": q0}, {"joints": q1}]
    mv = wc.moves_from_ref(rows, 0, "follower_1")
    assert np.allclose(mv[0], 0, atol=1e-6)
    assert abs(abs(mv[1][3]) - 5.0) < 0.5


def test_cmd_ref_on_fake_folder(tmp_path, monkeypatch, capsys):
    """가짜 capture 폴더 (마스크 + 관절) → ref 가 옮긴 양을 되찾는지."""
    import json

    from spikes import wrist_align_check as wc

    cells, target = SHAPES["soma_p"], (0, 0, 1)
    moves = [(0, 0, 0, 0), (8, 0, 0, 0), (-8, 0, 0, 0), (0, 8, 0, 0), (0, -8, 0, 0)]
    moves += [(0, 0, 0, 8), (0, 0, 0, -8), (4, -6, 0.5, 0), (-5, 3, 0, 4)]
    with (tmp_path / "captures.jsonl").open("w", encoding="utf-8") as f:
        for i, (dx, dy, _, a) in enumerate(moves):
            name = f"{i + 1:03d}"
            np.savez_compressed(
                tmp_path / f"{name}_masks.npz", soma_p=render(cells, target, dx, dy, a)
            )
            f.write(
                json.dumps({"image": f"{name}.jpg", "arm": "follower_1", "joints": [0] * 6}) + "\n"
            )
    monkeypatch.setattr(
        wc, "moves_from_ref", lambda rows, i, arm: [tuple(map(float, m)) for m in moves]
    )
    assert wc.main(["ref", str(tmp_path), "--ref", "001"]) == 0
    out = json.loads((tmp_path / "ref_001.json").read_text(encoding="utf-8"))
    last = {r["image"]: r for r in out}
    assert last["008.jpg"]["status"] == "OK" and last["008.jpg"]["err_mm"] < 2.5
    assert last["009.jpg"]["err_mm"] < 2.5 and abs(last["009.jpg"]["err_deg"]) < 2.5


@pytest.mark.parametrize("piece,target", [("soma_l", (1, 0, 0)), ("soma_p", (0, 0, 1))])
def test_ruler_plan_passes_on_fake_photos(piece, target):
    """자로 잰 실물 시험 순서 (조각을 손으로 옮김) 를 가짜 사진으로: 합격 기준 안."""
    from spikes import wrist_align_check as wc

    cells = SHAPES[piece]
    # 조각이 +d 옮겨짐 = 집게가 -d 어긋남
    masks = [render(cells, target, -x, -y, 0) for _, x, y in wc.RULER_PLAN]
    rows, s = wc.ruler_report(masks, wc.RULER_PLAN)
    assert s["test"] == 8 and s["found"] == 8 and s["pass"], (rows, s)


def test_ruler_plan_fails_when_piece_missing():
    from spikes import wrist_align_check as wc

    cells, target = SHAPES["soma_l"], (1, 0, 0)
    masks = [render(cells, target, -x, -y, 0) for _, x, y in wc.RULER_PLAN]
    masks[-1] = None
    _, s = wc.ruler_report(masks, wc.RULER_PLAN)
    assert s["found"] == 7 and not s["pass"]


def test_ruler_judges_unrounded_max(monkeypatch):
    """최대 3.015mm 는 3.0 으로 보여도 불합격 (반올림 전 값으로 판정)."""
    from spikes import wrist_align_check as wc

    class Off:
        status, dx_mm, dy_mm, iou = "OK", 0.0, 0.0, 1.0

    errs = iter([3.015] + [0.5] * 7)
    monkeypatch.setattr(wc.wa, "fit_ref", lambda m, c: type("R", (), {"J": np.eye(2)})())

    def fake_compare(ref, m):
        o = Off()
        o.dx_mm = next(errs)
        return o

    monkeypatch.setattr(wc.wa, "compare_ref", fake_compare)
    plan = [(r, 0.0, 0.0) for r, _, _ in wc.RULER_PLAN]
    rows, s = wc.ruler_report([np.ones((4, 4), bool)] * len(plan), plan)
    assert rows[0]["err_mm"] == 3.0 and s["max_mm"] == 3.02 and not s["pass"]


def test_actual_plan_uses_arrived_joints(tmp_path):
    """팔 방식: 실제 관절이 같으면 옮김 0, 받침을 돌리면 그만큼 고칠 양이 나온다."""
    import json

    from spikes import wrist_align_check as wc

    q0 = [-28.3, 19.6, -10.7, 89.8, -19.5, 45.0]
    q1 = [-26.3, 19.6, -10.7, 89.8, -19.5, 45.0]
    rows = [{"role": "ref"}, {"role": "calib"}, {"role": "test"}]
    lines = [{"n": i + 1, "actual": q} for i, q in enumerate([q0, q1, q0])]
    (tmp_path / "joints_actual.jsonl").write_text(
        "\n".join(json.dumps(x) for x in lines), encoding="utf-8"
    )
    plan = wc.actual_plan(tmp_path, rows)
    assert plan[0] == ("ref", 0.0, 0.0) and plan[2] == ("test", 0.0, 0.0)
    assert 3.0 < math.hypot(plan[1][1], plan[1][2]) < 15.0


def test_all_masks_widens_box_and_keeps_biggest(monkeypatch):
    """손목 마스크: 상자를 BOX_GROW 만큼 넓혀 달라고 하고, 섞인 작은 덩어리는 버린다."""
    from app.vision import backend
    from spikes import wrist_align_check as wc

    monkeypatch.setattr(wr, "SEG_SCALE", 1.0)  # 줄이기는 아래 test_all_masks_shrinks_* 에서 본다
    m = np.zeros((40, 40), bool)
    m[5:25, 5:25] = True
    m[35:38, 35:38] = True  # 넓힌 상자에 걸린 배경 조각
    seen = {}

    def fake(path, device, rgb, confidence=0.5, box_grow=0.0):
        seen["grow"] = box_grow
        return [("soma_l_0", 0.9, m)]

    monkeypatch.setattr(backend, "soma_segmentation", fake)
    monkeypatch.setattr(wc, "model_path", lambda: None)
    out = wc.all_masks(np.zeros((40, 40, 3), np.uint8))
    assert seen["grow"] == wc.BOX_GROW > 0
    assert out[0][2].sum() == 400 and not out[0][2][36, 36]


def test_actual_plan_keeps_precision_and_checks_numbers(tmp_path):
    """실제 관절 정답은 반올림하지 않고, 관절 번호가 사진 번호와 안 맞으면 멈춘다."""
    import json

    from spikes import wrist_align_check as wc

    q0 = [-28.3, 19.6, -10.7, 89.8, -19.5, 45.0]
    q1 = [-26.3, 19.6, -10.7, 89.8, -19.5, 45.0]
    rows = [{"role": "ref"}, {"role": "test"}]
    f = tmp_path / "joints_actual.jsonl"
    lines = [json.dumps({"n": i + 1, "actual": q}) for i, q in enumerate([q0, q1])]
    f.write_text("\n".join(lines))
    plan = wc.actual_plan(tmp_path, rows)
    x, y = plan[1][1:]
    assert (x, y) != (round(x, 2), round(y, 2))
    f.write_text("\n".join(json.dumps({"n": n, "actual": q0}) for n in (1, 3)))
    with pytest.raises(SystemExit):
        wc.actual_plan(tmp_path, rows)


def test_folder_arm_from_log_or_folder(tmp_path):
    from spikes import wrist_align_check as wc

    d = tmp_path / "follower_2" / "ruler_x"
    d.mkdir(parents=True)
    assert wc.folder_arm(d, [{"arm": ""}]) == "follower_2"
    assert wc.folder_arm(d, [{"arm": "follower_2"}]) == "follower_2"
    with pytest.raises(SystemExit):
        wc.folder_arm(d, [{"arm": "follower_1"}])
    with pytest.raises(SystemExit):
        wc.folder_arm(tmp_path, [{"arm": ""}])


def test_ruler_report_reference_only(monkeypatch):
    """명령 위치뿐인 팔 방식: 합격 · 불합격을 내지 않는다."""
    from spikes import wrist_align_check as wc

    cells, target = SHAPES["soma_l"], (1, 0, 0)
    masks = [render(cells, target, -x, -y, 0) for _, x, y in wc.RULER_PLAN]
    _, s = wc.ruler_report(masks, wc.RULER_PLAN, official=False)
    assert s["pass"] is None and "참고" in wc.verdict(s)


def test_model_device_from_config(monkeypatch):
    """추론 장치는 config 의 inference.soma_seg, 없으면 CPU (코드에 고정하지 않음, D-17)."""
    from spikes import wrist_align_check as wc

    monkeypatch.setattr(wc, "_devices", lambda: {"inference": {"soma_seg": "NPU"}})
    assert wc.model_device() == "NPU"
    monkeypatch.setattr(wc, "_devices", lambda: {"inference": {"asr": "GPU"}})
    assert wc.model_device() == "CPU"
    monkeypatch.setattr(wc, "_devices", lambda: {})
    assert wc.model_device() == "CPU"


def test_all_masks_shrinks_the_photo_and_maps_the_mask_back(monkeypatch):
    """보는 자리에서 조각이 화면을 채우면 점수가 떨어져 (12/15 V 0.22 · T 0.46), 75% 로 줄여 넣고
    찾은 마스크는 원래 크기 · 자리로 되돌린다."""
    from app.vision import backend

    got = []

    def fake(path, device, rgb, confidence=0.5, box_grow=0.0):
        got.append(rgb.shape)
        h, w = rgb.shape[:2]
        sw, sh = round(w * 0.75), round(h * 0.75)
        x0, y0 = (w - sw) // 2, (h - sh) // 2
        m = np.zeros((h, w), bool)
        m[y0 : y0 + sh, x0 : x0 + sw // 2] = True  # 줄인 사진의 왼쪽 반
        return [("soma_t_0", 0.9, m)]

    monkeypatch.setattr(backend, "soma_segmentation", fake)
    rgb = np.zeros((480, 640, 3), np.uint8)
    ((_, _, mask),) = wr.all_masks(rgb, (Path("m.xml"), "CPU"))
    assert got == [(480, 640, 3)]  # 모델에는 같은 크기 사진 (가운데에 줄여 둠)
    assert mask.shape == (480, 640)
    assert mask[:, :310].all() and not mask[:, 330:].any()  # 원래 사진의 왼쪽 반


def test_wrist_mask_shrinks_more_only_when_not_found(monkeypatch):
    """75% 로 그 조각을 못 찾으면 60% · 50% 로 더 줄여 본다 (12/15 T 쥔 사진). 찾으면 더 안 본다."""
    from app.vision import backend

    tried = []

    def fake(path, device, rgb, confidence=0.5, box_grow=0.0):
        h, w = rgb.shape[:2]
        corner = tuple(int(v) for v in rgb[0, 0])  # 둘레 색이 같으니 줄인 크기는 가운데로 본다
        filled = int((rgb[h // 2] != corner).any(axis=-1).sum())  # 줄인 사진이 차지한 폭
        tried.append(round(filled / w, 2))
        m = np.zeros((h, w), bool)
        m[h // 2 - 5 : h // 2 + 5, w // 2 - 5 : w // 2 + 5] = True
        return [("soma_t_0", 0.8, m)] if filled / w < 0.65 else [("soma_l_0", 0.9, m)]

    monkeypatch.setattr(backend, "soma_segmentation", fake)
    rgb = np.full((48, 64, 3), 200, np.uint8)
    rgb[:, :32] = 10  # 사진 중간 색 (둘레) 과 다른 색이 줄인 자리를 채운다
    rgb[:, 32:] = 90
    model = (Path("m.xml"), "CPU")
    assert wr.wrist_mask(rgb, "soma_t", model).any()
    assert tried == [0.75, 0.59]  # 75% 에서 없음 → 60% 에서 찾고 멈춤
    tried.clear()
    assert wr.wrist_mask(rgb, "soma_l", model).any()
    assert tried == [0.75]  # 75% 에서 찾으면 더 줄이지 않는다
    tried.clear()
    assert wr.wrist_mask(rgb, "soma_v", model) is None
    assert tried == [0.75, 0.59, 0.5]  # 끝까지 못 찾으면 None


def test_no_shrink_when_scale_is_one(monkeypatch):
    monkeypatch.setattr(wr, "SEG_SCALE", 1.0)
    small, back = wr._shrink(np.ones((4, 6, 3), np.uint8), 1.0)
    assert small.shape == (4, 6, 3) and back(np.ones((4, 6))).all()


BLUE, YELLOW, MAT, PAPER = (30, 50, 170), (220, 190, 40), (128, 128, 128), (250, 250, 250)


def _z_scene():
    """파란 조각 (왼쪽 큰 덩어리 + 오른쪽 칸) 을 노란 손가락이 세로로 가린 사진."""
    rgb = np.full((120, 160, 3), MAT, np.uint8)
    rgb[30:90, 20:80] = BLUE  # 왼쪽 큰 덩어리
    rgb[30:70, 95:130] = BLUE  # 손가락 너머 오른쪽 칸
    rgb[20:80, 80:95] = YELLOW  # 집게 손가락 (조각을 가림)
    return rgb


def test_piece_mask_joins_the_cell_split_off_by_the_gripper_finger():
    """12/15 팔 1 Z: 손가락에 가려 모델이 두 후보로 나눔 → 가장 큰 것만 쓰면 옆 칸이 빠졌다."""
    rgb = _z_scene()
    left = np.zeros(rgb.shape[:2], bool)
    left[25:95, 15:96] = True  # 넓힌 상자: 손가락 · 매트가 섞임
    right = np.zeros_like(left)
    right[28:72, 92:133] = True
    hits = [("soma_z_0", 0.97, left), ("soma_z_0", 0.86, right)]
    m = wr.piece_mask(rgb, hits, "soma_z")
    assert m[60, 50] and m[50, 110]  # 두 덩어리 다
    assert not m[50, 87]  # 손가락은 뺌
    assert not m[92, 50] and not m[27, 20]  # 넓힌 상자에 섞인 매트는 뺌
    assert wr.pick_mask([(p, s, wr.largest_blob(x)) for p, s, x in hits], "soma_z")[50, 110] == 0


def test_piece_mask_drops_white_paper_glare_and_a_far_same_colour_blob():
    rgb = np.full((120, 160, 3), MAT, np.uint8)
    rgb[30:90, 20:80] = BLUE
    rgb[30:90, 80:120] = PAPER  # 붙은 흰 칸 종이
    rgb[100:115, 140:155] = BLUE  # 멀리 떨어진 같은 색 (다른 물건)
    cand = np.zeros(rgb.shape[:2], bool)
    cand[25:118, 15:158] = True
    m = wr.piece_mask(rgb, [("soma_z_0", 0.9, cand)], "soma_z")
    assert m[60, 50] and not m[60, 100] and not m[108, 148]
    assert wr.piece_mask(rgb, [("soma_l_0", 0.9, cand)], "soma_z") is None  # 다른 조각뿐


def test_piece_mask_without_colour_keeps_the_biggest_blob():
    """흑백 · 회색 사진 (가짜 카메라 · 시험) 은 색으로 가를 수 없어 예전처럼 가장 큰 덩어리."""
    m = np.zeros((40, 40), bool)
    m[5:25, 5:25] = True
    m[35:38, 35:38] = True
    for rgb in (np.zeros((40, 40, 3), np.uint8), np.zeros((40, 40), np.uint8)):
        out = wr.piece_mask(rgb, [("soma_l_0", 0.9, m)], "soma_l")
        assert out.sum() == 400 and not out[36, 36]


def test_clean_mask_drops_white_paper_and_glare_next_to_the_piece():
    """12/15 팔 1: 조각 마스크가 옆 흰 칸 종이로 번짐 → 채도 낮은 화소를 뺀다."""
    rgb = np.full((60, 80, 3), 128, np.uint8)  # 회색 매트
    rgb[10:40, 10:40] = (200, 30, 30)  # 빨간 조각
    rgb[10:40, 40:70] = (250, 250, 250)  # 붙은 흰 종이
    mask = np.zeros((60, 80), bool)
    mask[10:40, 10:70] = True  # 모델이 종이까지 잡음
    m = wr.clean_mask(rgb, mask)
    assert m[20, 20] and not m[20, 55]
    assert wr.clean_mask(rgb[..., 0], mask) is None  # 흑백은 건드리지 않음
    assert wr.clean_mask(rgb, np.zeros_like(mask)) is None
