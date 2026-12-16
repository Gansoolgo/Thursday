"""손목 맞추기 단계 (app/skills/wrist_grasp.py) — 제안 8절 mock 시험.

가짜 팔 · 가짜 손목 카메라로 돈다. 실제 로봇 · 카메라를 열지 않는다.
시계도 가짜라 기다리지 않는다.
가짜 손목 카메라는 숨긴 진짜 조각 자리와 팔의 실제 집게 자리로 정답 마스크를 옮겨 그린다
(-J @ 어긋남 픽셀, 돌림은 k_yaw · 어긋난 각도).
"""

import math
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from app.core.types import ObjectInfo
from app.hw.mock_robot import MockJointArm
from app.hw.robot import MotorStatus
from app.hw.wrist_camera import HubWristCameras, MockWristCameras, WristCameras, rotations
from app.skills import pick_place as pk
from app.skills import wrist_grasp as wg
from app.vision import wrist_align as wa
from app.vision import wrist_ref as wr

DEVICES = Path(__file__).resolve().parents[1] / "config" / "devices.yaml"
OPEN, CLOSE = 40.0, 5.0
WHOLE = ((0.0, 600.0), (0.0, 450.0))
J = np.array([[3.0, 0.0], [0.0, -3.0]])  # 집게 1mm → 사진 3픽셀 (거울상)
K_YAW = -1.0
G_REF = (150.0, 300.0)  # 정답 사진 때 집게 끝
P_REF = (150.0, 330.0)  # 정답 사진 때 조각 가운데
VIEW_Z, VIEW_YAW = 45.0, 90.0
START = [150.0, 300.0, 80.0, 90.0, 0.0, OPEN]  # 가짜 IK: (x, y, z, yaw, 0, 집게)
CAM = "left"
SAG = (0.0, -2.0, 0.0, 0.0, 0.0, 0.0)  # 어깨 −2° (가짜 IK 에서는 y −2mm)
HELD_BOX = (0, 0, 20, 20)
HELD = wa.WristCalib(H=np.eye(3), held_box_px=HELD_BOX, held_min_frac=0.5)


def _ref_mask() -> np.ndarray:
    m = np.zeros((400, 400), bool)
    m[125:200, 88:313] = True  # L: 세 칸
    m[200:275, 88:163] = True  # 한 칸
    return m


REF_MASK = _ref_mask()
REF = wa.WristRef(REF_MASK, J, K_YAW)
REF_C = np.array(
    [np.nonzero(REF_MASK)[1].mean(), np.nonzero(REF_MASK)[0].mean()]
)  # 마스크 무게중심 (돌리는 점)


def solve(x, y, z, yaw, seed, down):
    return (x, y, z, yaw, 0.0)


def tip(q):
    return np.array([q[0], q[1], q[2]], float)


class Clock:
    """가짜 시계. 부를 때마다 아주 조금 간다.

    진짜 시계처럼, 멈춘 뒤 찍은 사진의 시각이 멈춘 시각보다 뒤가 된다.
    그래서 사진 한 장에 가짜 카메라를 한 번 부른다 (held · fixed_n 이 하나씩 줄어든다).
    """

    TICK = 1e-6

    def __init__(self):
        self.t = 1000.0

    def __call__(self) -> float:
        self.t += self.TICK
        return self.t

    def sleep(self, dt: float) -> None:
        self.t += dt


class JobArm:
    """한방 v2 JobArm 모양: move_joints 마다 명령 직전 손 확인 (command_check) 을 지난다."""

    def __init__(self, inner: MockJointArm):
        self.inner = inner
        self.calls = 0  # move_joints 를 부른 수 (정지로 거절된 것도 셈)
        self.checks = 0  # command_check 를 지난 수

    @property
    def stopped(self) -> bool:
        return self.inner.stopped

    def read_joints(self):
        return self.inner.read_joints()

    motors: list | None = None  # 넣으면 read_motors 가 이 값을 줌 (부하 · 온도 흉내)

    def read_motors(self):
        return self.motors if self.motors is not None else self.inner.read_motors()

    def stop(self) -> None:
        self.inner.stop()

    def move_joints(self, target, speed_pct=20, should_stop=None):
        self.calls += 1
        self.checks += 1
        return self.inner.move_joints(target, speed_pct, should_stop)


class Scene:
    """숨긴 진짜 조각 자세 (θ, t): 정답 조각 자리 p 가 R(θ) p + t 에 있다."""

    def __init__(self, theta=0.0, t=(0.0, 0.0)):
        self.theta = float(theta)
        self.t = np.array(t, float)
        self.arm: JobArm | None = None
        self.held: list[bool] = []  # 들어 올린 뒤 사진: 잡힘 여부 (차례로)
        self.hooks: list = []  # 사진 찍을 때마다 부름 (정지 · 취소 · 시간 흉내)
        self.fixed: tuple[np.ndarray, float] | None = None  # 늘 같은 어긋남을 보임
        self.fixed_n: int | None = None  # fixed 를 이만큼만 쓰고 그다음은 진짜
        self.fixed_list: list = []  # 먼저 차례로 보일 어긋남 (mm) — 다 쓰면 fixed · 진짜
        self.shape: np.ndarray | None = None  # 정답과 다른 모양을 보임
        self.empty = False
        self.held_none = False  # 들어 올린 뒤 사진이 안 옴
        self.rot_d: tuple[float, float] | None = None  # 손목 회전 중심 어긋남 d (실물 팔 2)

    def center(self) -> np.ndarray:
        return wg.rot(self.theta) @ np.array(P_REF) + self.t

    def render(self, name: str):
        assert name == CAM
        for h in self.hooks:
            h()
        q = self.arm.inner.joints  # 실제 관절 (처짐 포함)
        if q[5] < OPEN - 1:  # 집게가 닫힘 → 잡힘 확인 사진
            if self.held_none:
                return None
            m = np.zeros_like(REF_MASK)
            if self.held and self.held.pop(0):
                x0, y0, x1, y1 = HELD_BOX
                m[y0:y1, x0:x1] = True
            return m
        if self.empty:
            return np.zeros_like(REF_MASK)
        if self.shape is not None:
            return self.shape
        if self.fixed_list:
            d, a = np.asarray(self.fixed_list.pop(0), float), 0.0
        elif self.fixed is not None and (self.fixed_n is None or self.fixed_n > 0):
            if self.fixed_n is not None:
                self.fixed_n -= 1
            d, a = self.fixed
        else:
            g = np.array(q[:2], float)
            if self.rot_d is not None:  # 카메라는 팔이 돌린 만큼 (R(θ) − I) d 옆으로 밀려 본다
                cam = q[3] - VIEW_YAW
                g = g - (wg.rot(cam) - np.eye(2)) @ np.asarray(self.rot_d, float)
            d = wg.rot(-self.theta) @ (g - self.t) - np.array(G_REF)
            a = (q[3] - self.theta) - VIEW_YAW
        if math.hypot(*d) > 25.0:  # 화면 밖
            return np.zeros_like(REF_MASK)
        u = -J @ np.asarray(d, float)
        M = cv2.getRotationMatrix2D((float(REF_C[0]), float(REF_C[1])), float(K_YAW * a), 1.0)
        M[:, 2] += u
        h, w = REF_MASK.shape
        out = cv2.warpAffine(REF_MASK.astype(np.uint8), M, (w, h), flags=cv2.INTER_NEAREST)
        return out > 0


def pick_ref_for(ref=REF, yaw_checked=True, view_z=VIEW_Z):
    """2단계 대신: 위 카메라 조각 가운데 · 방향 → (θ, t)."""

    def pick(arm_id, obj):
        th = float(obj.yaw_deg)
        t = np.array(obj.pose_mm[:2], float) - wg.rot(th) @ np.array(P_REF)
        return wg.RefPick(ref, G_REF, view_z, VIEW_YAW, th, (t[0], t[1]), yaw_checked)

    return pick


def piece(x, y, yaw=0.0):
    return ObjectInfo("L0", "soma_l", 0.9, (float(x), float(y), 12.5), yaw, None)


def config(**kw):
    return wg.AlignConfig(gripper_settle_s=0.0, **kw)


def make(scene, *, sag=None, cfg=None, area=WHOLE, cams=None, **kw):
    clock = Clock()
    arm = JobArm(MockJointArm(START, sag=sag))
    scene.arm = arm
    cams = (cams or MockWristCameras)(scene.render, clock)
    kw.setdefault("solve", solve)
    kw.setdefault("pick_ref", pick_ref_for())
    kw.setdefault("hand_frac", lambda img: 0.0)
    kw.setdefault("held_calib", HELD)
    al = wg.WristAligner(
        arm,
        "follower_1",
        setup=pk.ArmSetup(OPEN, CLOSE, area, speed_pct=10.0),
        tip=tip,
        cams=cams,
        cam_name=CAM,
        segment=lambda img: img,
        config=cfg or config(),
        clock=clock,
        sleep=clock.sleep,
        **kw,
    )
    return al, arm, cams, clock


class Grasper:
    """Skill 이 고친 자리로 집어 드는 흉내 ("A 위로 들기" 까지).

    outcomes: "LIFTED" · "MISSED" · "MISSED_STOP" · "MISSED_PUSH" · "MISSED_NUDGE".
    MISSED_STOP 은 같은 때 stop_arm 이 옴, MISSED_PUSH 는 조각이 손목 화면 밖으로 밀림,
    MISSED_NUDGE 는 조각이 12mm 밀림 (화면 안).
    """

    def __init__(self, arm: JobArm, scene: Scene, outcomes):
        self.arm, self.scene = arm, scene
        self.outcomes = list(outcomes)
        self.got: list[ObjectInfo] = []
        self.calls_after: int | None = None  # 마지막 집기가 끝났을 때 move_joints 수

    def __call__(self, obj: ObjectInfo) -> wg.GraspRun:
        self.got.append(obj)
        x, y = obj.pose_mm[:2]
        down = [x, y, 12.5, 90.0, 0.0]
        up = (x, y, 50.0, 90.0, 0.0)
        out = self.outcomes.pop(0)
        self.arm.move_joints([*down, OPEN])
        self.arm.move_joints([*down, CLOSE])
        if out == "LIFTED":
            self.arm.move_joints([*up, CLOSE])
        self.calls_after = self.arm.calls
        if out == "MISSED_STOP":
            self.arm.inner.stop()  # hub.stop_arm 이 같은 때 옴
        if out == "MISSED_PUSH":
            self.scene.t = self.scene.t + np.array([40.0, 0.0])  # 손목 화면 밖으로 밀림
        if out == "MISSED_NUDGE":
            self.scene.t = self.scene.t + np.array([12.0, 0.0])
        if out == "LIFTED":
            return wg.GraspRun("LIFTED", up)
        return wg.GraspRun("MISSED", up)


def photos(r: wg.AlignResult) -> list[dict]:
    return [s for s in r.steps if "status" in s]


def near(obj: ObjectInfo, xy, tol: float) -> bool:
    return math.hypot(obj.pose_mm[0] - xy[0], obj.pose_mm[1] - xy[1]) <= tol


# ---------------- 맞추기 ----------------
def _roll_pick(view_roll):
    base = pick_ref_for()

    def pick(arm_id, obj):
        return replace(base(arm_id, obj), view_roll=view_roll)

    return pick


def test_view_pose_seeds_wrist_roll_at_ref_plus_theta():
    """12/15: IK 는 집게 방향을 180° 같게 봐서 90° 돌린 조각에서 카메라가 반대로 도는 해를 골랐다
    → 보는 자세는 손목 돌림 씨앗을 (정답 때 돌림 + θ) 로 준다."""
    seeds = []

    def spy(x, y, z, yaw, seed, down):
        seeds.append(list(seed))
        return (x, y, z, yaw, 12.0)  # 손목 돌림 12° 해

    sc = Scene()
    al, *_ = make(sc, solve=spy, pick_ref=_roll_pick(2.0))
    al.run(piece(150.0, 330.0, yaw=10.0))
    assert seeds and seeds[0][4] == pytest.approx(12.0)  # 2 + θ 10


def test_view_pose_adds_rotation_center_offset_for_turned_piece():
    """12/15 팔 2: 돌린 조각을 보면 (R(θ) − I) d 만큼 어긋났다 → 보는 자리에 미리 더한다."""
    got = {}

    def run(offset, yaw):
        pts = []

        def spy(x, y, z, yaw_, seed, down):
            pts.append((x, y))
            return (x, y, z, yaw_, 0.0)

        sc = Scene()
        al, *_ = make(sc, solve=spy, cfg=config(rot_offset_mm=offset))
        al.run(piece(150.0, 330.0, yaw=yaw))
        return np.array(pts[0])

    d = (-13.0, 12.6)
    got["off"] = run(d, 90.0) - run((0.0, 0.0), 90.0)
    assert got["off"] == pytest.approx((wg.rot(90.0) - np.eye(2)) @ np.array(d), abs=1e-6)
    assert run(d, 0.0) == pytest.approx(run((0.0, 0.0), 0.0))  # 안 돌렸으면 그대로


def test_view_pose_refuses_a_wrist_solution_turned_the_other_way():
    sc = Scene()
    al, arm, _, _ = make(sc, pick_ref=_roll_pick(100.0))  # 가짜 IK 는 늘 돌림 0° 해
    r = al.run(piece(150.0, 330.0), grasp=lambda o: pytest.fail("집으면 안 됨"))
    assert r.status == "SKIPPED" and "못 돎" in r.reason
    assert arm.calls == 0  # 움직이기 전에 멈춤


def test_8mm_offset_converges_within_four_fixes():
    sc = Scene()
    al, arm, _, _ = make(sc)
    r = al.run(piece(158.0, 330.0))  # 위 카메라가 8mm 틀림
    assert r.status == "SUCCESS" and r.code is None and r.wrist_aligned
    ps = photos(r)
    assert len(ps) <= 5 and ps[-1]["done"]
    assert max(p["fix"] for p in ps) <= 4
    assert near(r.obj_corrected, sc.center(), 1.0)
    assert abs(r.obj_corrected.yaw_deg) <= 1.0
    assert arm.inner.joints[2] == pytest.approx(VIEW_Z)  # 보는 자세에서 끝남 (집지 않음)


ROT_D = (-13.0, 12.6)  # 12/15 팔 2 에서 잰 손목 회전 중심 어긋남 (wrist_pick.VIEW_ROT_OFFSET_MM)


def _turned_scene(yaw):
    """진짜 조각 가운데는 (150, 330), 방향 yaw. 팔은 손목 회전 중심이 어긋나 있다."""
    sc = Scene(theta=yaw)
    sc.t = np.array(P_REF, float) - wg.rot(yaw) @ np.array(P_REF)
    sc.rot_d = ROT_D
    return sc


def test_rotation_center_offset_does_not_pile_up_while_fixing():
    """12/16 팔 2 T: 고칠 때마다 (R(θ) − I) d 를 한 번 더 더해 남은 거리가 그만큼에서 멈췄다."""
    sc = _turned_scene(-22.0)
    al, arm, _, _ = make(sc, cfg=config(rot_offset_mm=ROT_D))
    r = al.run(piece(158.0, 330.0, yaw=-22.0))  # 위 카메라가 8mm 틀림
    assert r.status == "SUCCESS" and r.code is None, (r.status, r.code, r.reason)
    assert photos(r)[-1]["done"] and max(p["fix"] for p in photos(r)) <= 4
    assert near(r.obj_corrected, sc.center(), 1.0)


def test_exact_top_pose_with_big_turn_is_not_stopped_by_total_limit():
    """12/16 팔 2 V −88°: 맞았는데도 보정 합에 (R − I) d (25mm) 가 들어가 20mm 를 넘었다."""
    sc = _turned_scene(-88.0)
    al, arm, _, _ = make(sc, cfg=config(rot_offset_mm=ROT_D))
    r = al.run(piece(150.0, 330.0, yaw=-88.0))  # 위 카메라가 정확
    assert r.status == "SUCCESS", (r.status, r.code, r.reason)
    assert near(r.obj_corrected, sc.center(), 1.0)
    assert photos(r)[-1]["total_mm"] < 5.0  # 보정 합은 실제로 고친 양만


def test_sag_uses_actual_joints_and_still_converges():
    sc = Scene()
    al, arm, _, _ = make(sc, sag=SAG)
    r = al.run(piece(158.0, 330.0))
    assert r.status == "SUCCESS"
    assert near(r.obj_corrected, sc.center(), 1.0)
    # 기록한 관절은 읽은 실제 관절 (명령 − 2)
    last_cmd = arm.inner.sent[-1]
    assert photos(r)[-1]["joints_actual"][1] == pytest.approx(last_cmd[1] - 2.0)


@pytest.mark.parametrize("droop", [2.0, 3.0, 0.0])
def test_command_bias_in_solver_is_not_counted_twice(droop):
    """팔 2: 명령 관절에 처짐 상쇄값(hold_bias_deg)이 이미 들어 있다 (ik.mat_to_joints).

    가짜: solve 가 y 에 −2 를 더해 명령하고, 팔은 droop 만큼 처진다 (droop 2 = 딱 상쇄).
    """

    def biased(x, y, z, yaw, seed, down):
        return (x, y - 2.0, z, yaw, 0.0)

    sc = Scene()
    al, arm, _, _ = make(sc, sag=(0.0, droop, 0.0, 0.0, 0.0, 0.0), solve=biased)
    r = al.run(piece(158.0, 330.0))
    assert r.status == "SUCCESS", r.reason
    assert near(r.obj_corrected, sc.center(), 1.0)


def test_rotated_piece_fixes_position_and_yaw():
    sc = Scene(theta=8.0)
    al, arm, _, _ = make(sc)
    c = sc.center()
    r = al.run(piece(c[0], c[1], yaw=0.0))  # 위 카메라 방향이 8° 틀림
    assert r.status == "SUCCESS"
    assert r.obj_corrected.yaw_deg == pytest.approx(8.0, abs=1.0)
    assert near(r.obj_corrected, c, 1.5)
    assert arm.inner.sent[-1][3] == pytest.approx(VIEW_YAW + 8.0, abs=1.0)


def test_one_big_rotation_stops_without_moving():
    sc = Scene(theta=12.0)
    al, arm, _, _ = make(sc)
    c = sc.center()
    r = al.run(piece(c[0], c[1], yaw=0.0))
    assert (r.status, r.code) == ("HOLD", "STATE_INVALID")
    assert arm.calls == 1  # 첫 보는 자세만, 돌리지 않음


def test_total_rotation_over_15_stops():
    sc = Scene()
    sc.fixed = (np.zeros(2), -8.0)  # 사진마다 8° 더 돌리라고 함
    al, arm, _, _ = make(sc)
    r = al.run(piece(150.0, 330.0))
    assert (r.status, r.code) == ("HOLD", "STATE_INVALID")
    assert arm.calls == 2  # 8° 한 번 돌리고, 합 16° 는 돌리지 않음
    assert arm.inner.sent[-1][3] == pytest.approx(VIEW_YAW + 8.0, abs=1.0)


@pytest.mark.parametrize("how", ["config", "unchecked"])
def test_yaw_off_fixes_position_only(how):
    sc = Scene(theta=4.0)
    kw = {"cfg": config(fix_yaw=False)} if how == "config" else {}
    if how == "unchecked":
        kw["pick_ref"] = pick_ref_for(yaw_checked=False)  # k_yaw 확인 안 한 (팔, 층 높이)
    al, arm, _, _ = make(sc, **kw)
    c = sc.center()
    r = al.run(piece(c[0], c[1], yaw=0.0))
    assert r.status == "SUCCESS"
    assert r.obj_corrected.yaw_deg == 0.0  # 위 카메라 방향 그대로
    assert all(q[3] == VIEW_YAW for q in arm.inner.sent)


class StaleFirst(MockWristCameras):
    """처음 n 장은 멈추기 전에 찍힌 사진 (손이 가득 — 쓰면 ARM_CONFLICT)."""

    n = 3

    def __init__(self, render, clock):
        super().__init__(render, clock)
        self.stale = 0

    def snapshot(self, name):
        if self.stale < self.n:
            self.stale += 1
            return np.ones_like(REF_MASK), self.clock() - 5.0
        return super().snapshot(name)


def test_uses_only_frames_taken_after_settle():
    sc = Scene()
    al, _, cams, _ = make(sc, cams=StaleFirst, hand_frac=lambda img: float(img.all()))
    r = al.run(piece(158.0, 330.0))
    assert r.status == "SUCCESS"
    assert cams.stale == StaleFirst.n  # 옛 사진은 받았지만 쓰지 않음
    assert near(r.obj_corrected, sc.center(), 1.0)


def _too_far(sc, kw):
    return piece(168.0, 330.0)  # 18mm > 15


def _not_found(sc, kw):
    sc.empty = True
    return piece(150.0, 330.0)


def _hand(sc, kw):
    kw["hand_frac"] = lambda img: 0.05
    return piece(150.0, 330.0)


def _low_iou(sc, kw):
    sq = np.zeros_like(REF_MASK)
    sq[150:250, 150:250] = True
    sc.shape = sq
    return piece(150.0, 330.0)


def _singular(sc, kw):
    kw["pick_ref"] = pick_ref_for(ref=wa.WristRef(REF_MASK, np.zeros((2, 2)), K_YAW))
    return piece(150.0, 330.0)


def _sum_over_20(sc, kw):
    sc.fixed = (np.array([-12.0, 0.0]), 0.0)  # 사진마다 12mm 더 가라고 함
    return piece(150.0, 330.0)


@pytest.mark.parametrize(
    ("setup", "code", "status", "moves"),
    [
        (_too_far, "STATE_INVALID", "HOLD", 1),
        (_not_found, "STATE_INVALID", "HOLD", 1),
        (_hand, "ARM_CONFLICT", "FAILED", 1),
        (_low_iou, "STATE_INVALID", "HOLD", 1),
        (_singular, "STATE_INVALID", "HOLD", 1),
        (_sum_over_20, "STATE_INVALID", "HOLD", 2),  # 12mm 한 번 옮기고 합 24mm 는 안 옮김
    ],
)
def test_stop_conditions_send_no_more_moves(setup, code, status, moves):
    sc = Scene()
    kw: dict = {}
    obj = setup(sc, kw)
    al, arm, _, _ = make(sc, **kw)
    r = al.run(obj, grasp=lambda o: pytest.fail("집으면 안 됨"))
    assert (r.status, r.code) == (status, code)
    assert arm.calls == moves
    assert r.obj_corrected is None


@pytest.mark.parametrize("setup", [_too_far, _not_found, _low_iou, _singular, _sum_over_20])
def test_keep_going_ends_as_a_failed_piece_without_stopping_the_arm(setup):
    """12/16 사용자 (정지는 Pico): 맞추기가 막혀도 팔을 세우지 않고 그 조각 실패로 끝낸다."""
    sc = Scene()
    kw: dict = {}
    obj = setup(sc, kw)
    al, arm, _, _ = make(sc, cfg=config(keep_going=True), **kw)
    r = al.run(obj, grasp=lambda o: pytest.fail("집으면 안 됨"))
    assert (r.status, r.code) == ("FAILED", "GRASP_FAILED")
    assert "STATE_INVALID" in r.reason
    assert not arm.inner.stopped and arm.inner.stops == 0


def test_keep_going_still_ends_on_the_stop_button():
    sc = Scene()
    al, arm, _, _ = make(sc, cfg=config(keep_going=True))
    sc.hooks.append(arm.inner.stop)
    r = al.run(piece(158.0, 330.0))
    assert (r.status, r.code) == ("HOLD", "ESTOP")


def test_no_time_limit_and_a_hand_is_only_recorded():
    """timeout_s · hand_max 가 None 이면 오래 걸려도 · 손목 사진에 손이 보여도 이어 간다."""
    sc = Scene()
    al, arm, _, clock = make(
        sc, cfg=config(timeout_s=None, hand_max=None), hand_frac=lambda img: 0.3
    )
    sc.hooks.append(lambda: clock.sleep(31.0))
    g = Grasper(arm, sc, ["LIFTED"])
    sc.held = [True]
    r = al.run(piece(158.0, 330.0), grasp=g)
    assert r.status == "SUCCESS", r.reason
    assert any(s.get("hand_frac") == 0.3 for s in r.steps)


def test_plain_first_grasps_where_the_top_camera_saw_it():
    """12/16 사용자: 첫 집기는 손목 사진 없이 위 카메라 값 그대로."""
    sc = Scene(t=(4.0, -3.0))
    al, arm, _, _ = make(sc, cfg=config(plain_first=True))
    g = Grasper(arm, sc, ["LIFTED"])
    sc.held = [True]
    obj = piece(158.0, 330.0)
    r = al.run(obj, grasp=g)
    assert r.status == "SUCCESS" and r.attempts == 1 and not r.wrist_aligned
    assert g.got == [obj] and photos(r) == []


def test_plain_first_miss_then_the_wrist_corrects():
    """첫 집기가 빈 집게면 집게를 열고 올라가 손목으로 고친 자리로 다시 집는다."""
    sc = Scene(t=(4.0, -3.0))
    al, arm, _, _ = make(sc, cfg=config(plain_first=True))
    g = Grasper(arm, sc, ["MISSED", "LIFTED"])
    sc.held = [True]
    obj = piece(158.0, 330.0)
    r = al.run(obj, grasp=g)
    assert r.status == "SUCCESS" and r.attempts == 2 and r.wrist_aligned
    assert g.got[0] == obj and photos(r)
    assert near(g.got[1], sc.center(), 1.0)
    assert "손목 안 봄" in r.failures[0]


def test_plain_first_counts_toward_the_tries():
    sc = Scene(t=(4.0, -3.0))
    al, arm, _, _ = make(sc, cfg=config(plain_first=True))
    g = Grasper(arm, sc, ["MISSED", "MISSED", "MISSED"])
    r = al.run(piece(158.0, 330.0), grasp=g)
    assert (r.status, r.code) == ("FAILED", "GRASP_FAILED") and len(g.got) == 3


def test_stop_keeps_last_wrist_photo_and_reason(tmp_path):
    """12/15: IoU 0.72 로 멈췄는데 사진이 없어 원인을 못 봄 → photo_dir 을 주면 남긴다."""
    import json

    sc = Scene()
    kw: dict = {}
    obj = _low_iou(sc, kw)
    al, _, _, _ = make(sc, photo_dir=tmp_path, **kw)
    r = al.run(obj, grasp=lambda o: pytest.fail("집으면 안 됨"))
    assert r.code == "STATE_INVALID"
    pngs = sorted(p.name for p in tmp_path.glob("*.png"))
    assert len(pngs) == 2 and any(n.endswith("_mask.png") for n in pngs)
    (info,) = [json.loads(p.read_text(encoding="utf-8")) for p in tmp_path.glob("*.json")]
    assert info["reason"] == r.reason and info["piece"] == obj.cls
    assert info["steps"] and "iou" in info["steps"][-1]


def test_unexpected_error_keeps_photo_and_traceback_then_reraises(tmp_path):
    """12/15 팔 2 L: 맞추기 중 예외 → STATE_INVALID 로만 보여 이유를 못 봄.

    사진 · Traceback 을 남기고 예외는 그대로 던진다."""
    import json

    def boom(img):
        raise RuntimeError("시험용 예외")

    sc = Scene()
    al, _, _, _ = make(sc, photo_dir=tmp_path, hand_frac=boom)
    with pytest.raises(RuntimeError, match="시험용 예외"):
        al.run(piece(158.0, 330.0))
    assert len(list(tmp_path.glob("*_ERROR.png"))) == 1
    (info,) = [json.loads(p.read_text(encoding="utf-8")) for p in tmp_path.glob("*.json")]
    assert info["code"] == "ERROR" and "RuntimeError: 시험용 예외" in info["reason"]
    assert "Traceback" in info["steps"][-1]["traceback"]


def test_no_photo_dir_keeps_nothing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    sc = Scene()
    kw: dict = {}
    obj = _low_iou(sc, kw)
    al, _, _, _ = make(sc, **kw)
    al.run(obj, grasp=lambda o: pytest.fail("집으면 안 됨"))
    assert not list(tmp_path.rglob("*.png"))


def test_settle_waits_out_a_slow_creep_with_a_longer_window():
    """12/15: 서보 I 항을 넣으면 작은 이동 뒤 약 1초 동안 1°/s 로 천천히 더 간다.

    0.1초 간격 비교 (예전) 는 이걸 멈춤으로 보고, 0.4초 간격 · 0.15° (앱 wrist_pick.SETTLE) 는
    끝까지 기다린다."""
    from dataclasses import replace

    from app.skills import wrist_pick as wp

    def creeping(al, clock):
        t_end = clock.t + 1.5  # 이 시각까지 1°/s 로 움직임

        def read():
            left = max(0.0, t_end - clock.t)
            return [10.0 - left, 0.0, 0.0, 0.0, 0.0, 40.0]

        al._read = read
        return t_end

    sc = Scene()
    al, _, _, clock = make(sc)
    t_end = creeping(al, clock)
    q, t = al._settle()
    assert t < t_end - 0.5  # 예전 설정: 아직 움직이는 중에 멈췄다고 봄
    al, _, _, clock = make(sc, cfg=replace(config(), **wp.SETTLE))
    t_end = creeping(al, clock)
    q, t = al._settle()
    assert t >= t_end and q[0] == pytest.approx(10.0)  # 다 간 뒤의 값


def test_timeout_stops_arm():
    sc = Scene()
    al, arm, _, clock = make(sc)
    sc.hooks.append(lambda: clock.sleep(31.0))  # 사진 · 추론이 오래 걸림
    r = al.run(piece(158.0, 330.0))
    assert (r.status, r.code) == ("HOLD", "TIMEOUT")
    assert arm.calls == 1 and arm.inner.stops == 1  # 팔 세움, 더 움직이지 않음


def test_timeout_is_checked_while_moving():
    # 12/07 Codex 3차: 움직이는 동안 30초를 넘겨도 명령을 계속 보내면 안 됨
    sc = Scene()
    al, arm, _, clock = make(sc)
    inner_move = arm.move_joints

    def slow_move(target, speed_pct=20, should_stop=None):
        if arm.calls >= 1 and should_stop is not None:  # 첫 보는 자세 다음 이동이 오래 걸림
            for _ in range(20):  # 진짜 팔처럼 움직이는 동안 0.05초마다 should_stop 을 봄
                clock.sleep(2.0)
                if should_stop():
                    arm.calls += 1
                    arm.inner.stop()
                    return "ESTOP"
        return inner_move(target, speed_pct, should_stop)

    arm.move_joints = slow_move
    sc.t = np.array([8.0, 0.0])
    r = al.run(piece(150.0, 330.0))
    assert (r.status, r.code) == ("HOLD", "TIMEOUT")
    assert r.reason.startswith("보는 자세")  # 이동이 끝난 뒤가 아니라 그 이동 중에 멈춤
    assert arm.calls == 2 and len(arm.inner.sent) == 1  # 시간을 넘긴 이동의 명령은 안 나감


def test_not_converging_in_four_fixes_fails_one_attempt():
    sc = Scene()
    sc.fixed = (np.array([-3.0, 0.0]), 0.0)  # 옮겨도 늘 3mm 남음
    sc.fixed_n = 5
    al, arm, _, _ = make(sc)
    g = Grasper(arm, sc, ["LIFTED"])
    sc.held = [True]
    r = al.run(piece(150.0, 330.0), grasp=g)
    assert r.status == "SUCCESS" and r.attempts == 2 and r.retries == 1
    assert "4번 고쳐도" in r.failures[0]
    assert len(g.got) == 1  # 못 맞춘 시도에서는 집지 않음


def test_not_converging_align_only_is_grasp_failed():
    sc = Scene()
    sc.fixed = (np.array([-3.0, 0.0]), 0.0)
    al, arm, _, _ = make(sc)
    r = al.run(piece(150.0, 330.0))
    assert (r.status, r.code) == ("FAILED", "GRASP_FAILED")
    assert r.attempts == 1 and len(photos(r)) == 5
    assert arm.calls == 1 + 4


# ---------------- 출발 전 거절 ----------------
@pytest.mark.parametrize(
    "kw",
    [
        {"area": ((0.0, 100.0), (0.0, 450.0))},  # 보는 자리가 확인 범위 밖
        {"solve": lambda *a: None},  # IK 못 풂
    ],
)
def test_wrist_cannot_see_skips_before_moving(kw):
    """손목이 볼 수 없는 자리 → 움직이지 않고 지금 방식에 맡긴다 (12/08 사용자 결정)."""
    sc = Scene()
    al, arm, _, _ = make(sc, **kw)
    o = piece(150.0, 330.0)
    r = al.run(
        o, grasp=lambda o: pytest.fail("집으면 안 됨"), approach=lambda: pytest.fail("가면 안 됨")
    )
    assert (r.status, r.code, r.wrist_aligned) == ("SKIPPED", None, False)
    assert r.obj_corrected == o and arm.calls == 0 and r.reason


@pytest.mark.parametrize(
    "kw",
    [
        {"pick_problem": lambda o: "S7: 이 팔로 집어 본 적 없음"},  # 팔 2 S7
    ],
)
def test_rejects_before_moving(kw):
    sc = Scene()
    al, arm, _, _ = make(sc, **kw)
    r = al.run(piece(150.0, 330.0), grasp=lambda o: pytest.fail("집으면 안 됨"))
    assert (r.status, r.code) == ("FAILED", "OUT_OF_REACH")
    assert arm.calls == 0


def test_corrected_direction_outside_allowed_is_rejected_before_grasp():
    sc = Scene(theta=8.0)

    def problem(o):  # 팔 2 칸별 허용 방향 흉내
        return "" if abs(o.yaw_deg) <= 5 else "방향 허용 밖"

    al, arm, _, _ = make(sc, pick_problem=problem)
    g = Grasper(arm, sc, ["LIFTED"])
    c = sc.center()
    r = al.run(piece(c[0], c[1], yaw=0.0), grasp=g)
    assert (r.status, r.code) == ("FAILED", "OUT_OF_REACH")
    assert g.got == []


def test_no_ref_set_is_skipped_and_marked():
    sc = Scene()
    al, arm, _, _ = make(sc, pick_ref=lambda a, o: "정답 세트 없음")
    obj = piece(150.0, 330.0)
    r = al.run(obj)
    assert r.status == "SKIPPED" and r.code is None
    assert r.obj_corrected is obj and not r.wrist_aligned
    assert r.observations()["wrist_aligned"] is False
    assert r.observations()["wrist_reason"] == "정답 세트 없음"
    assert arm.calls == 0


def test_unknown_yaw_is_grasp_failed():
    sc = Scene()
    al, arm, _, _ = make(sc)
    r = al.run(piece(150.0, 330.0, yaw=None))
    assert (r.status, r.code) == ("FAILED", "GRASP_FAILED") and arm.calls == 0


# ---------------- 정지 · 취소 ----------------
@pytest.mark.parametrize("how", ["stop_arm", "cancel", "stop_all"])
def test_stop_or_cancel_while_aligning_sends_no_more_moves(how):
    sc = Scene()
    flag = {"cancel": False}

    def hit():
        if how in ("stop_arm", "stop_all"):
            sc.arm.inner.stop()
        if how in ("cancel", "stop_all"):
            flag["cancel"] = True

    sc.hooks.append(hit)
    al, arm, _, _ = make(sc, cancelled=lambda: flag["cancel"])
    r = al.run(piece(158.0, 330.0))  # 8mm → 고쳐 옮겨야 함
    assert (r.status, r.code) == ("HOLD", "ESTOP")
    assert arm.calls == 1  # 첫 보는 자세 뒤로 move_joints 없음


def test_every_move_passes_command_check():
    sc = Scene()
    al, arm, _, _ = make(sc, sag=SAG)
    g = Grasper(arm, sc, ["MISSED", "LIFTED"])
    sc.held = [True]
    r = al.run(piece(158.0, 330.0), grasp=g)
    assert r.status == "SUCCESS"
    assert arm.checks == arm.calls == len(arm.inner.sent) > 3


# ---------------- 잡힘 확인 · 다시 잡기 ----------------
@pytest.mark.parametrize(
    ("outcomes", "held"),
    [
        (["LIFTED", "LIFTED"], [False, True]),  # 집게는 잡힘 · 손목 사진은 안 잡힘
        (["MISSED", "LIFTED"], [True]),  # 집게는 못 쥠 (손목 사진은 보지 않음)
    ],
)
def test_not_held_once_then_regrasp_succeeds(outcomes, held):
    sc = Scene()
    al, arm, _, _ = make(sc)
    g = Grasper(arm, sc, outcomes)
    sc.held = list(held)
    r = al.run(piece(158.0, 330.0), grasp=g)
    assert r.status == "SUCCESS" and r.code is None
    assert r.attempts == 2 and r.retries == 1 and len(r.failures) == 1
    assert r.observations()["attempts"] == 2
    assert not arm.inner.stopped and arm.inner.stops == 0
    assert near(g.got[-1], sc.center(), 1.0)
    assert arm.inner.joints[5] == CLOSE  # 쥔 채 A 위
    # 다시 잡기: 그 자리에서 집게 열기 → 집는 자리 위로 (수직) → 보는 자세
    sent = arm.inner.sent
    i = next(k for k, q in enumerate(sent) if q[5] == CLOSE)
    j = next(k for k in range(i + 1, len(sent)) if sent[k][5] == OPEN)
    assert sent[j][:5] == sent[j - 1][:5]
    assert sent[j + 1][2] == 50.0 and sent[j + 1][:2] == sent[j][:2]
    assert sent[j + 2][2] == VIEW_Z


def test_missed_with_stop_arm_sends_no_more_moves():
    sc = Scene()
    al, arm, _, _ = make(sc)
    g = Grasper(arm, sc, ["MISSED_STOP"])
    r = al.run(piece(158.0, 330.0), grasp=g)
    assert (r.status, r.code) == ("HOLD", "ESTOP")
    assert arm.calls == g.calls_after


def test_three_misses_is_grasp_failed_open_and_not_stopped():
    sc = Scene()
    al, arm, _, _ = make(sc)
    g = Grasper(arm, sc, ["LIFTED", "MISSED", "LIFTED"])
    sc.held = [False, False]
    r = al.run(piece(158.0, 330.0), grasp=g)
    assert (r.status, r.code) == ("FAILED", "GRASP_FAILED")
    assert r.attempts == 3 and r.retries == 2 and len(r.failures) == 3
    assert arm.inner.joints[5] == OPEN and arm.inner.joints[2] == VIEW_Z
    assert not arm.inner.stopped and arm.inner.stops == 0


@pytest.mark.parametrize(("budget", "attempts"), [(1, 2), (0, 1), (5, 3)])
def test_retry_budget_limits_attempts(budget, attempts):
    sc = Scene()
    al, arm, _, _ = make(sc)
    g = Grasper(arm, sc, ["MISSED"] * 3)
    r = al.run(piece(158.0, 330.0), grasp=g, retry_budget=budget)
    assert (r.status, r.code) == ("FAILED", "GRASP_FAILED")
    assert r.attempts == attempts and r.retries == attempts - 1


def test_no_held_photo_is_state_invalid():
    sc = Scene()
    sc.held_none = True
    al, arm, _, _ = make(sc)
    g = Grasper(arm, sc, ["LIFTED", "LIFTED"])
    r = al.run(piece(158.0, 330.0), grasp=g)
    assert (r.status, r.code) == ("HOLD", "STATE_INVALID")
    assert len(g.got) == 1  # 카메라 문제를 재시도로 덮지 않음


def test_without_held_calib_aligns_then_holds_before_grasp():
    # 12/07 리뷰 ①: 네모 없이 집으면 손목 사진이 늘 "안 잡힘" → 매번 3번 집고 GRASP_FAILED
    sc = Scene()
    al, arm, _, _ = make(sc, held_calib=None)
    g = Grasper(arm, sc, ["LIFTED"] * 3)
    r = al.run(piece(158.0, 330.0), grasp=g)
    assert (r.status, r.code) == ("HOLD", "STATE_INVALID")
    assert "잡힘 네모 없음" in r.reason
    assert g.got == [] and arm.calls >= 1  # 맞추기 이동은 했고, 집기 이동은 0번
    assert photos(r)[-1]["done"]


def test_without_held_calib_align_only_still_runs():
    # R0 (맞추기만) 은 네모 없이 돌릴 수 있다
    sc = Scene()
    al, _, _, _ = make(sc, held_calib=None)
    r = al.run(piece(158.0, 330.0))
    assert r.status == "SUCCESS" and near(r.obj_corrected, sc.center(), 1.0)


def test_corrections_add_up_across_attempts():
    # 12/07 리뷰 ⑥: 합은 위 카메라 값 기준으로 모든 시도를 통틀어 센다.
    # 시도마다 12mm 씩이면 시도마다 새로 셀 때는 안 걸리지만, 통틀어 24mm 라 멈춘다.
    sc = Scene()
    al, arm, _, _ = make(sc)
    g = Grasper(arm, sc, ["MISSED_NUDGE", "MISSED_NUDGE", "LIFTED"])
    sc.held = [True]
    r = al.run(piece(150.0, 330.0), grasp=g)
    assert (r.status, r.code) == ("HOLD", "STATE_INVALID")
    assert "고친 양 합" in r.reason
    assert len(g.got) == 2 and r.attempts == 3
    # 세 번째 시도: 사진만 보고 옮기지 않음 (보는 자세로 돌아온 뒤 move 없음)
    assert arm.inner.joints[2] == pytest.approx(VIEW_Z)


def test_ref_mismatch_holds_without_moving():
    # 12/07 리뷰 ⑤: 칸 배치 차이 > 6mm 는 세트 없음과 달리 지금 방식으로 집지 않는다
    sc = Scene()
    al, arm, _, _ = make(sc, pick_ref=lambda a, o: wg.RefMismatch("칸 배치 차이 9.0mm > 6mm"))
    r = al.run(piece(150.0, 330.0), grasp=lambda o: pytest.fail("집으면 안 됨"))
    assert (r.status, r.code) == ("HOLD", "STATE_INVALID")
    assert r.obj_corrected is None and arm.calls == 0


def _ref_set(piece_id="soma_l", corner=(100.0, 300.0)) -> wr.RefSet:
    _, foot, _ = wr.ref_footprint(piece_id, corner)
    grasp, gyaw = wr.ref_grasp(piece_id, corner)
    return wr.RefSet(
        REF, np.array([*G_REF, 45.0]), foot, grasp, gyaw, VIEW_YAW, VIEW_Z, "follower_1", piece_id
    )


def test_ref_pick_turns_matched_footprint_into_ref_pick():
    rs = _ref_set()
    th, t = 5.0, np.array([3.0, -2.0])
    now = rs.foot @ wg.rot(th).T + t
    rp = wg.ref_pick(rs, "soma_l", 0, now, yaw_checked=True)
    assert isinstance(rp, wg.RefPick)
    assert rp.theta_deg == pytest.approx(th, abs=1e-6)
    assert rp.t_xy == pytest.approx(tuple(t), abs=1e-6)
    assert rp.g_ref_xy == G_REF and rp.view_z == VIEW_Z and rp.yaw_checked


def test_ref_pick_far_footprint_is_mismatch_and_other_posture_is_no_set():
    rs = _ref_set()
    bent = rs.foot.copy()
    bent[0] += (20.0, 0.0)  # 칸 하나가 20mm 다름 → rms > 6mm
    assert isinstance(wg.ref_pick(rs, "soma_l", 0, bent), wg.RefMismatch)
    assert isinstance(wg.ref_pick(rs, "soma_l", 1, rs.foot), str)
    assert isinstance(wg.ref_pick(rs, "soma_t", 0, rs.foot), str)


def test_piece_pushed_after_miss_looks_again_with_top_camera():
    sc = Scene()
    seen = []

    def relocate():
        c = sc.center()
        seen.append(c)
        return piece(c[0] + 3.0, c[1], 0.0)  # 위 카메라로 다시 봄 (3mm 틀림)

    al, arm, _, _ = make(sc, relocate=relocate)
    g = Grasper(arm, sc, ["MISSED_PUSH", "LIFTED"])
    sc.held = [True]
    r = al.run(piece(158.0, 330.0), grasp=g)
    assert r.status == "SUCCESS" and r.attempts == 2 and len(seen) == 1
    assert near(r.obj_corrected, sc.center(), 1.0)


class BufferedCam:
    """USBCamera 모양 (read → (rgb, None)), 장치는 열지 않음.

    buffered 장은 snapshot 전에 쌓여 있던 옛 화면이다. 옛 화면도 풀기 때문에 늦게 나올 수 있다
    (decode_s, 12/07 Codex 재검토). 그다음부터는 새 화면 (wait_s 기다림).
    """

    def __init__(self, clock, buffered: int, wait_s: float = 0.033, decode_s: float = 0.02):
        self.clock, self.buffered, self.n = clock, buffered, 0
        self.wait_s, self.decode_s = wait_s, decode_s

    def read(self):
        self.n += 1
        self.clock.sleep(self.wait_s if self.n > self.buffered else self.decode_s)
        return np.full((2, 2, 3), self.n, np.uint8), None


def test_wrist_cameras_wrapper_flushes_old_frames_and_stamps_start_minus_latency():
    # 12/07 Codex: OpenCV 가 쌓아 둔 옛 화면에 읽은 시각을 붙이면 멈추기 전 사진을 쓰게 된다.
    # 읽는 데 걸린 시간으로 가려내지 않는다 (옛 화면도 풀기 때문에 늦게 나올 수 있음).
    clock = Clock()
    cam = BufferedCam(clock, buffered=3)
    w = WristCameras({CAM: cam}, clock, flush_reads=5, max_latency_s=0.1)
    assert w.snapshot("right") == (None, None)
    t_before = clock.t
    img, t = w.snapshot(CAM)
    assert int(img[0, 0, 0]) == 5  # 쌓인 3장 다음에 받은 새 화면
    assert t_before - 0.1 < t <= t_before - 0.1 + 1e-3  # 시작 시각 − 지연 (늦지 않음)


def test_wrist_cameras_wrapper_gives_nothing_when_read_fails():
    class Dead:
        def read(self):
            return None, None

    w = WristCameras({CAM: Dead()}, Clock())
    assert w.snapshot(CAM) == (None, None)


class SeqCam:
    """HP60C bridge 처럼 마지막 화면만 주고 순번(frame_seq)을 남기는 가짜 카메라."""

    def __init__(self, clock, advance_after=None):
        self.clock, self.advance_after = clock, advance_after
        self.frame_seq, self.initial_seq, self.reads = 4, 4, 0

    def read(self):
        self.reads += 1
        if self.advance_after is not None and self.reads > self.advance_after:
            self.frame_seq = 6
        return np.full((2, 2, 3), self.frame_seq, np.uint8), None


def test_wrist_cameras_wrapper_refuses_a_frozen_bridge_frame():
    # 12/09 Codex F5: bridge 가 멈추면 같은 화면 · 같은 순번이 계속 읽힌다 → 새 시각을 붙이지 않음
    clock = Clock()
    frozen = WristCameras({CAM: SeqCam(clock)}, clock, seq_wait_s=0.5, sleep=clock.sleep)
    assert frozen.snapshot(CAM) == (None, None)
    clock2 = Clock()
    live = WristCameras({CAM: SeqCam(clock2, advance_after=3)}, clock2, sleep=clock2.sleep)
    t_before = clock2.t
    img, t = live.snapshot(CAM)
    assert int(img[0, 0, 0]) == 6  # 시작 뒤에 bridge 가 쓴 화면
    assert t_before - 0.1 < t <= t_before - 0.1 + 1e-3


def test_hub_wrapper_takes_rgb_and_drops_frame_replaced_mid_read():
    # 12/07 Codex: hub.frame 은 (rgb, depth), frame 과 frame_time 사이에 새 사진이 올 수 있음
    class Hub:
        def __init__(self):
            self.times = [5.0, 5.0, 5.0, 6.0]  # 두 번째 snapshot: 읽는 사이 시각이 바뀜
            self.rgb = np.zeros((2, 2, 3), np.uint8)

        def frame_time(self, slot):
            return self.times.pop(0)

        def frame(self, slot):
            return self.rgb, None

    hub = Hub()
    w = HubWristCameras(hub, max_latency_s=0.25)
    img, t = w.snapshot(CAM)
    # hub 시각은 받은 시각 → 찍힌 시각의 아래 끝은 그보다 지연만큼 앞 (12/07 Codex 재검토)
    assert img is hub.rgb and t == pytest.approx(4.75)
    assert w.snapshot(CAM) == (None, None)


def test_piece_pushed_without_top_camera_is_state_invalid():
    sc = Scene()
    al, arm, _, _ = make(sc)
    g = Grasper(arm, sc, ["MISSED_PUSH", "LIFTED"])
    r = al.run(piece(158.0, 330.0), grasp=g)
    assert (r.status, r.code) == ("HOLD", "STATE_INVALID")
    assert len(g.got) == 1


# ---------------- 12/07 Codex 리뷰 반영 ----------------
def test_motor_danger_is_checked_even_without_danger_callback():
    sc = Scene()
    al, arm, _, _ = make(sc)
    arm.motors = [MotorStatus(3, "elbow_flex", 95.0, 30.0, 12.0)]  # 부하 95%
    r = al.run(piece(158.0, 330.0))
    assert (r.status, r.code) == ("HOLD", "ESTOP")
    assert "부하" in r.reason and arm.calls == 0


def test_cancel_during_corrected_spot_check_does_not_grasp():
    sc = Scene()
    flag = {"cancel": False}

    def problem(o):  # 고친 자리를 보는 사이 작업 취소가 옴
        if abs(o.pose_mm[0] - 158.0) < 3.0:
            flag["cancel"] = True
        return ""

    al, arm, _, _ = make(sc, pick_problem=problem, cancelled=lambda: flag["cancel"])
    g = Grasper(arm, sc, ["LIFTED"])
    sc.t = np.array([8.0, 0.0])
    r = al.run(piece(150.0, 330.0), grasp=g)
    assert (r.status, r.code) == ("HOLD", "ESTOP")
    assert g.got == []


def test_retreat_lifts_to_view_height_before_moving_sideways():
    # 두 층 조각: 보는 높이 70mm, 집는 자리 위 50mm → 수직으로 70mm 까지 먼저 (12/07 Codex)
    sc = Scene()
    al, arm, _, _ = make(sc, pick_ref=pick_ref_for(view_z=70.0))
    g = Grasper(arm, sc, ["MISSED", "LIFTED"])
    sc.held = [True]
    r = al.run(piece(158.0, 330.0), grasp=g)
    assert r.status == "SUCCESS" and r.attempts == 2
    sent = arm.inner.sent
    i = next(k for k, q in enumerate(sent) if q[2] == 50.0 and q[5] == OPEN)  # 집는 자리 위
    assert sent[i + 1][2] == 70.0 and sent[i + 1][:2] == sent[i][:2]  # 같은 자리에서 위로


def test_retreat_checks_actual_height_when_arm_sags():
    # 명령 위 자세 50mm 는 바닥 (54 − 5 = 49) 위지만 처져서 실제 46mm → 보는 높이로 더 올라감
    # (12/07 Codex 재검토: 명령 높이만 보면 옆으로 가다 ESTOP)
    sc = Scene()
    al, arm, _, _ = make(
        sc, sag=(0.0, 0.0, -4.0, 0.0, 0.0, 0.0), pick_ref=pick_ref_for(view_z=54.0)
    )
    g = Grasper(arm, sc, ["MISSED", "LIFTED"])
    sc.held = [True]
    r = al.run(piece(158.0, 330.0), grasp=g)
    assert r.status == "SUCCESS" and r.attempts == 2
    sent = arm.inner.sent
    i = next(k for k, q in enumerate(sent) if q[2] == 50.0 and q[5] == OPEN)  # 집는 자리 위
    assert sent[i + 1][2] == 54.0  # 실제 높이가 낮아 수직으로 더 올라감


def test_calib_without_held_box_holds_before_grasp():
    # WristCalib 은 있어도 held_box_px 가 None 이면 잡힘 판정이 늘 거짓 (12/07 Codex 재검토)
    sc = Scene()
    al, arm, _, _ = make(sc, held_calib=replace(HELD, held_box_px=None))
    g = Grasper(arm, sc, ["LIFTED"] * 3)
    r = al.run(piece(158.0, 330.0), grasp=g)
    assert (r.status, r.code) == ("HOLD", "STATE_INVALID")
    assert "잡힘 네모 없음" in r.reason and g.got == []


def test_total_cap_is_checked_before_accepting_a_finished_fix():
    # 12 + 8 = 20mm 옮긴 뒤 0.5mm 남음 → 다 맞았어도 합 20.5mm 라 집지 않음 (12/07 Codex)
    sc = Scene(t=(20.5, 0.0))
    sc.fixed_list = [(-12.0, 0.0), (-8.0, 0.0)]
    al, arm, _, _ = make(sc)
    r = al.run(piece(150.0, 330.0), grasp=lambda o: pytest.fail("집으면 안 됨"))
    assert (r.status, r.code) == ("HOLD", "STATE_INVALID")
    assert "고친 양 합" in r.reason and photos(r)[-1]["done"]


def test_unsent_yaw_fix_is_not_counted_twice():
    # 4번 (여기서는 1번) 고쳐도 못 맞춘 시도의 마지막 고침은 보내지 않았으니 다음 시도에 넣지 않음
    sc = Scene()
    sc.fixed = (np.zeros(2), 4.0)  # 늘 4° 더 돌리라고 함
    al, arm, _, _ = make(sc, cfg=config(max_fixes=1))
    g = Grasper(arm, sc, [])
    r = al.run(piece(150.0, 330.0), grasp=g)
    # 예전: 보내지 않은 고침까지 더해 시도 2 에서 합 16° → HOLD.
    # 지금: 시도 3 의 마지막 고침에서야 넘음
    assert (r.status, r.code) == ("HOLD", "STATE_INVALID") and r.attempts == 3
    sent_yaw = [p["theta_deg"] for p in photos(r) if p["fix"] == 0]
    step = sent_yaw[0]
    assert abs(step) > 1.0
    assert sent_yaw == pytest.approx([step, 2 * step, 3 * step])  # 시도마다 한 번씩만 더함


def test_attempt_ended_by_hand_is_not_counted_as_retry():
    sc = Scene()
    seen = {"hand": False}
    al, arm, _, _ = make(sc, hand_frac=lambda img: 0.05 if seen["hand"] else 0.0)
    g = Grasper(arm, sc, ["MISSED"])

    def after():  # 다시 잡으러 돌아온 뒤 사진에 손이 보임
        if g.got:
            seen["hand"] = True

    sc.hooks.append(after)
    r = al.run(piece(158.0, 330.0), grasp=g)
    assert (r.status, r.code) == ("FAILED", "ARM_CONFLICT")
    assert r.attempts == 2 and r.retries == 0


def test_hand_fraction_is_recorded_for_every_photo_even_without_a_hand():
    """손이 없어도 살색 비율이 단계 기록에 남는다 (12/16: 문턱 여유를 실제 값으로 보려고)."""
    sc = Scene()
    al, arm, _, _ = make(sc, hand_frac=lambda img: 0.004)
    sc.held = [True]
    r = al.run(piece(158.0, 330.0), grasp=Grasper(arm, sc, ["LIFTED"]))
    assert r.status == "SUCCESS"
    hands = [s for s in r.steps if "hand_frac" in s]
    assert hands and all(h["hand_frac"] == pytest.approx(0.004) for h in hands)
    assert {h["hand_where"] for h in hands} <= {"view", "held"}
    assert "view" in {h["hand_where"] for h in hands}


def test_hand_fraction_goes_to_a_daily_file_even_on_success(tmp_path):
    import json

    sc = Scene()
    al, arm, _, _ = make(sc, hand_frac=lambda img: 0.004, photo_dir=tmp_path)
    sc.held = [True]
    r = al.run(piece(158.0, 330.0), grasp=Grasper(arm, sc, ["LIFTED"]))
    assert r.status == "SUCCESS"
    files = list(tmp_path.glob("hand_frac-*.jsonl"))
    assert len(files) == 1
    rows = [json.loads(x) for x in files[0].read_text(encoding="utf-8").splitlines()]
    assert rows and all(x["frac"] == pytest.approx(0.004) and x["limit"] == 0.02 for x in rows)
    assert {x["arm"] for x in rows} == {al.arm_id} and {x["piece"] for x in rows} == {"soma_l"}


def test_hand_fraction_file_failure_does_not_change_the_result(tmp_path):
    blocked = tmp_path / "file"
    blocked.write_text("폴더가 아님", encoding="utf-8")  # 폴더를 못 만드는 자리
    sc = Scene()
    al, arm, _, _ = make(sc, hand_frac=lambda img: 0.004, photo_dir=blocked)
    sc.held = [True]
    r = al.run(piece(158.0, 330.0), grasp=Grasper(arm, sc, ["LIFTED"]))
    assert r.status == "SUCCESS"


def test_hand_fraction_is_recorded_when_it_halts():
    sc = Scene()
    al, arm, _, _ = make(sc, hand_frac=lambda img: 0.05)
    r = al.run(piece(158.0, 330.0), grasp=Grasper(arm, sc, ["LIFTED"]))
    assert (r.status, r.code) == ("FAILED", "ARM_CONFLICT")
    assert [s["hand_frac"] for s in r.steps if "hand_frac" in s] == [pytest.approx(0.05)]


def test_arm2_wrist_picture_is_turned_by_config():
    """팔 2 손목 사진은 devices.yaml 값만큼 돌려 준다. 팔 1 · 설정 없음은 그대로."""
    rgb = np.arange(2 * 3 * 3, dtype=np.uint8).reshape(2, 3, 3)

    class Cam:
        def read(self):
            return rgb, None

    class Hub:
        def frame(self, slot):
            return rgb, None

        def frame_time(self, slot):
            return 100.0

    rot = rotations(yaml.safe_load(DEVICES.read_text(encoding="utf-8")))
    assert rot == {"right": 180}
    for w in (
        HubWristCameras(Hub(), rotate=rot),
        WristCameras({"left": Cam(), "right": Cam()}, rotate=rot),
    ):
        assert np.array_equal(w.snapshot("left")[0], rgb)
        assert np.array_equal(w.snapshot("right")[0], np.rot90(rgb, 2))
    assert np.array_equal(HubWristCameras(Hub()).snapshot("right")[0], rgb)


@pytest.mark.parametrize("bad", [{"right": 90}, {"right": "180"}, {"right": True}, 180])
def test_bad_wrist_rotation_stops(bad):
    with pytest.raises(ValueError):
        rotations({"camera_rotate_deg": bad})
