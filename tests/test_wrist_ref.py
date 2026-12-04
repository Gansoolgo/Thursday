"""정답 사진과 비교하는 손목 맞추기 (wrist_align.fit_ref · compare_ref): 3D 가짜 손목 카메라로 확인.

카메라는 집게에 붙어 비스듬히 아래 앞을 본다 (위치 · 각도는 아무 값, 프로그램은 모른다).
조각은 칸 전체(옆면 · 아래층 포함)가 사진에 보인다. 팔 · 카메라 없음.
"""

import math

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")

from app.skills.grasp import SHAPES  # noqa: E402
from app.vision import wrist_align as wa  # noqa: E402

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
