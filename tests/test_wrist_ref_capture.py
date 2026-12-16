"""손목 기준 사진 · J 촬영 도구 (spikes/wrist_ref_capture.py).

가짜 팔 · 가짜 손목 카메라로 돈다. 실제 로봇 · 카메라를 열지 않는다.
가짜 카메라는 팔의 실제 집게 자리 · 방향에 따라 조각 마스크를 -J 만큼 밀고 K_YAW 만큼 돌린다.
"""

import json

import cv2
import numpy as np
import pytest

from app.core.types import ObjectInfo
from app.hw.mock_robot import MockJointArm
from app.hw.wrist_camera import MockWristCameras
from app.skills import grasp
from app.skills import pick_place as pk
from app.skills import wrist_grasp as wg
from app.vision import wrist_ref as wr
from spikes import wrist_ref_capture as cap

OPEN, CLOSE = 40.0, 5.0
WHOLE = ((0.0, 600.0), (0.0, 450.0))
J = np.array([[3.0, 0.0], [0.0, -3.0]])  # 집게 1mm → 사진 3픽셀
K_YAW = -1.0
SAG = (0.0, -2.0, 0.0, 0.0, 0.0, 0.0)  # 실제 관절 = 명령 + 처짐 (y −2mm)


def _mask() -> np.ndarray:
    m = np.zeros((400, 400), bool)
    m[125:200, 88:313] = True
    m[200:275, 88:163] = True
    return m


MASK = _mask()
MID = np.array([np.nonzero(MASK)[1].mean(), np.nonzero(MASK)[0].mean()])


def solve(x, y, z, yaw, seed, down):
    return (float(x), float(y), float(z), float(yaw), 0.0)


def tip(q):
    return np.array([q[0], q[1], q[2]], float)


def axes(q):
    a = np.radians(q[3])
    return np.array([np.cos(a), np.sin(a)]), np.array([-np.sin(a), np.cos(a)])


KIN = pk.Kinematics(solve, axes, tip, None)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        self.t += 1e-6
        return self.t

    def sleep(self, dt):
        self.t += dt


def start_arm(job, z=90.0, **kw):
    return MockJointArm([*job.view_xy, z, job.view_yaw, 0.0, OPEN], **kw)


def camera(arm, job, clock, piece_at=(0.0, 0.0)):
    """piece_at: 기준 촬영 자리에서 조각을 옮긴 양 (mm). 기준 때 처짐까지 든 집게 자리가 0."""
    g0 = np.array(job.view_xy) + SAG[:2] if arm.sag else np.array(job.view_xy)

    def render(name):
        q = arm.joints
        d = np.array(q[:2]) - np.array(piece_at) - g0
        a = q[3] - job.view_yaw
        if np.hypot(*d) > 25:
            return np.zeros_like(MASK)
        M = cv2.getRotationMatrix2D((float(MID[0]), float(MID[1])), float(K_YAW * a), 1.0)
        M[:, 2] += -J @ d
        h, w = MASK.shape
        return cv2.warpAffine(MASK.astype(np.uint8), M, (w, h), flags=cv2.INTER_NEAREST) > 0

    return MockWristCameras(render, clock)


def make(job, arm=None, area=WHOLE, **kw):
    clock = Clock()
    arm = arm or start_arm(job, sag=SAG)
    kw.setdefault("cams", camera(arm, job, clock))
    kw.setdefault("confirm", lambda text: True)
    kw.setdefault("hand_frac", lambda img, mask: 0.0)
    kw.setdefault("segment", lambda img: img if img.any() else None)
    c = cap.Capture(
        arm,
        job,
        KIN,
        pk.ArmSetup(OPEN, CLOSE, area, speed_pct=10.0),
        cam_name="left",
        say=lambda s: None,
        clock=clock,
        sleep=clock.sleep,
        **kw,
    )
    return c, arm


def test_view_geometry_matches_1207_ref():
    job = cap.job_for("follower_1", "soma_l", (100, 265))
    assert job.view_xy == pytest.approx((137.5, 292.5))
    assert (job.view_yaw, job.view_z, job.layers) == (90.0, 25.0 + wr.VIEW_ABOVE_MM, 1)
    g, g_yaw = wr.ref_grasp("soma_l", (100, 265), cells=job.cells)
    assert g == pytest.approx((137.5, 277.5)) and g_yaw == pytest.approx(90.0)


@pytest.mark.parametrize("piece", sorted(grasp.SHAPES))
def test_job_uses_canonical_posture(piece):
    """앱(pick_place.canonical_posture)이 보는 칸 배치와 같은 자세 번호 · 칸 가운데."""
    from app.vision import soma_pose as sp

    job = cap.job_for("follower_1", piece)
    i = wr.canonical_index(piece)
    cells = sp.resting_postures(grasp.SHAPES[piece])[i].cells
    now = wr.cell_centers(cells, 0.0, job.center)
    assert wr.match_footprint(job.foot, now)[2] < 1e-6
    assert job.view_z == job.layers * 25 + wr.VIEW_ABOVE_MM
    assert all(v % 5 == 0 for v in job.corner)


def test_j_capture_recovers_j_and_saved_set_aligns(tmp_path):
    job = cap.job_for("follower_1", "soma_l", (100, 265))
    c, arm = make(job)
    start = list(arm.joints[:5])
    r = c.run(None)
    assert r["J"] == pytest.approx(J, abs=0.1)
    assert r["k_yaw"] == pytest.approx(K_YAW, abs=0.1)
    assert all(x["status"] == "OK" for x in r["checks"])
    assert max(x["err_mm"] for x in r["checks"] if "err_mm" in x) < 0.7
    assert max(abs(x["err_deg"]) for x in r["checks"] if "err_deg" in x) < 1.5
    # 보낸 명령은 모두 바닥 기준 위, 집게는 연 채. 마지막은 처음 자세
    assert all(q[2] >= job.floor and q[5] == OPEN for q in arm.sent)
    assert arm.sent[-1][:5] == pytest.approx(start, abs=1e-6)

    files = cap.save(r, job, tmp_path, new_j=True)
    assert [p.name for p in files] == ["follower_1_J_1.npz", "follower_1_soma_l.npz"]
    rs = wr.load_ref(files[1])
    assert rs.posture == 0 and rs.view_yaw == 90.0 and rs.g_ref[1] == pytest.approx(290.5)
    assert wr.load_j(files[0])["yaw_checked"] is False
    cap.set_yaw("follower_1", 1, True, tmp_path)
    assert wr.load_j(files[0])["yaw_checked"] is True
    assert wr.load_j(files[0])["J"] == pytest.approx(J, abs=0.1)

    # 저장한 세트로 실제 맞추기: 조각이 (5, −4) 밀려 있으면 그만큼 고쳐 준다
    shift = np.array([5.0, -4.0])
    clock = Clock()
    arm2 = start_arm(job, sag=SAG)

    def pick_ref(arm_id, obj):
        now = wr.cell_centers(job.cells, obj.yaw_deg, obj.pose_mm[:2])
        return wg.ref_pick(rs, "soma_l", 0, now, True)

    al = wg.WristAligner(
        arm2,
        "follower_1",
        setup=pk.ArmSetup(OPEN, CLOSE, WHOLE, speed_pct=10.0),
        solve=solve,
        tip=tip,
        cams=camera(arm2, job, clock, piece_at=shift),
        cam_name="left",
        segment=lambda img: img,
        hand_frac=lambda img: 0.0,
        pick_ref=pick_ref,
        config=wg.AlignConfig(gripper_settle_s=0.0),
        clock=clock,
        sleep=clock.sleep,
    )
    seen = ObjectInfo("L0", "soma_l", 0.9, (*job.center, 12.5), 0.0, None)  # 위 카메라는 옛 자리
    out = al.run(seen)
    assert out.status == "SUCCESS", out.reason
    assert out.obj_corrected.pose_mm[:2] == pytest.approx(job.center + shift, abs=1.5)


def test_ref_only_reuses_j(tmp_path):
    job = cap.job_for("follower_1", "soma_v")
    wr.save_j(wr.j_path("follower_1", 1, tmp_path), J, K_YAW, 90.0)
    j = cap.load_job_j(job, tmp_path)
    c, arm = make(job)
    r = c.run(j)
    assert max(x["err_mm"] for x in r["checks"] if "err_mm" in x) < 0.7
    assert len(arm.sent) < 20
    files = cap.save(r, job, tmp_path, new_j=False)
    assert [p.name for p in files] == ["follower_1_soma_v.npz"]
    assert wr.load_ref(files[0]).ref.J == pytest.approx(J)


@pytest.mark.parametrize("view_yaw", [None, 0.0])
def test_j_from_another_direction_is_refused(tmp_path, view_yaw):
    job = cap.job_for("follower_1", "soma_v")
    with pytest.raises(cap.Stop, match="J 가 없습니다"):
        cap.load_job_j(job, tmp_path)
    wr.save_j(wr.j_path("follower_1", 1, tmp_path), J, K_YAW, view_yaw)
    with pytest.raises(cap.Stop, match="방향"):
        cap.load_job_j(job, tmp_path)


def job_l():
    return cap.job_for("follower_1", "soma_l", (100, 265))


def test_no_enter_no_move():
    c, arm = make(job_l(), confirm=lambda text: False)
    with pytest.raises(cap.Stop):
        c.run(None)
    assert arm.sent == []


def test_hand_in_wrist_picture_no_move():
    c, arm = make(job_l(), hand_frac=lambda img, mask: 0.1)
    with pytest.raises(cap.Stop, match="손"):
        c.run(None)
    assert arm.sent == []


def test_low_start_no_move():
    job = job_l()
    c, arm = make(job, arm=start_arm(job, z=20.0, sag=SAG))
    with pytest.raises(cap.Stop, match="출발할 수 없습니다"):
        c.run(None)
    assert arm.sent == []


def test_outside_checked_area_no_move():
    job = job_l()
    c, arm = make(job, area=((200.0, 300.0), (260.0, 375.0)))
    with pytest.raises(ValueError, match="범위"):
        c.run(None)
    assert arm.sent == []


def test_old_pictures_are_refused():
    job = job_l()

    class Old(MockWristCameras):
        def snapshot(self, name):
            return MASK, 0.0

    c, arm = make(job, cams=Old(lambda n: MASK, Clock()))
    with pytest.raises(cap.Stop, match="멈춘 뒤"):
        c.run(None)
    assert len(arm.sent) == 2  # 위 자리 → 보는 자리까지만


def test_piece_at_picture_edge_stops():
    job = job_l()
    edge = np.zeros((400, 400), bool)
    edge[0:100, 100:200] = True
    c, arm = make(job, segment=lambda img: edge)
    with pytest.raises(cap.Stop, match="사진 끝"):
        c.run(None)
    assert len(arm.sent) == 2


def test_stopped_arm_stays():
    c, arm = make(job_l())
    arm.stop()
    with pytest.raises(cap.Stop, match="ESTOP"):
        c.run(None)
    assert arm.sent == []


def test_speed_over_limit_refused():
    with pytest.raises(cap.Stop, match="속도"):
        make(job_l(), speed=50.0)


def test_plan_only_opens_no_hardware(monkeypatch, capsys):
    """--plan-only 는 팔 · 카메라를 열지 않는다 (실제 IK 계산만)."""
    from spikes import ik_pick_place, wrist_align_check

    def boom(*a, **k):
        raise AssertionError("plan-only 가 장치를 열었다")

    monkeypatch.setattr(ik_pick_place, "connect", boom)
    monkeypatch.setattr(wrist_align_check, "open_wrist", boom)
    assert cap.main(["j", "--arm", "follower_1", "--piece", "soma_l", "--plan-only"]) == 0
    assert "계산됨" in capsys.readouterr().out


@pytest.mark.parametrize("piece", ["soma_l", "soma_t", "soma_p"])
def test_other_posture_gets_its_own_cells_and_file(piece, tmp_path):
    base = wr.canonical_index(piece)
    other = 0 if base != 0 else 1
    job = cap.job_for("follower_1", piece, posture=other)
    assert job.posture == other
    assert (
        wr.ref_path("follower_1", piece, tmp_path, other).name == f"follower_1_{piece}_p{other}.npz"
    )
    assert wr.ref_path("follower_1", piece, tmp_path, base).name == f"follower_1_{piece}.npz"
    same = cap.job_for("follower_1", piece, posture=base)
    assert same.cells == cap.job_for("follower_1", piece).cells


def test_three_layer_or_unknown_posture_is_refused():
    with pytest.raises(ValueError, match="3층"):
        cap.job_for("follower_1", "soma_l", posture=3)
    with pytest.raises(ValueError, match="0~"):
        cap.job_for("follower_1", "soma_l", posture=9)


def test_find_ref_checks_the_posture_inside_the_file(tmp_path):
    def write(path, posture):
        meta = {"arm": "follower_1", "piece": "soma_l", "posture": posture}
        np.savez(path, meta=json.dumps(meta))

    other = 0 if wr.canonical_index("soma_l") != 0 else 1
    write(wr.ref_path("follower_1", "soma_l", tmp_path), wr.canonical_index("soma_l"))
    assert wr.find_ref("follower_1", "soma_l", other, tmp_path) is None
    write(wr.ref_path("follower_1", "soma_l", tmp_path, other), other)
    assert wr.find_ref("follower_1", "soma_l", other, tmp_path).name.endswith(f"_p{other}.npz")
    assert wr.find_ref("follower_2", "soma_l", other, tmp_path) is None
