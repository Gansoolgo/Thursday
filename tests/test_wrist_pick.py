"""손목 맞추기를 앱의 집어 들기에 연결 (app/skills/wrist_pick.py · band_handover, #183).

가짜 팔 · 가짜 계산 · 가짜 손목 사진만 쓴다. 실제 로봇 · 카메라는 열지 않는다.
"""

import dataclasses

import cv2
import numpy as np
import pytest

from app.core import config_v2
from app.core.types import ObjectInfo
from app.hw.mock_robot import MockJointArm
from app.hw.wrist_camera import MockWristCameras
from app.skills import band_handover as bh
from app.skills import motion, wrist_pick
from app.skills import pick_place as pk
from app.skills import wrist_grasp as wg
from app.vision import wrist_align as wa
from app.vision import wrist_ref as wr

OPEN, CLOSE = 40.0, 5.0
WHOLE = ((0.0, 600.0), (200.0, 450.0))
START = [150.0, 330.0, 80.0, 0.0, 0.0, OPEN]
XY = (150.0, 330.0)  # 위 카메라가 본 조각 가운데
G_REF = (150.0, 300.0)
VIEW_Z, VIEW_YAW = 60.0, 90.0
J = np.array([[3.0, 0.0], [0.0, -3.0]])
HELD_BOX = (0, 0, 20, 20)
MASK = np.zeros((400, 400), bool)
MASK[125:200, 88:313] = True
MASK[200:275, 163:238] = True


def fake_kin(_arm_id):
    return pk.Kinematics(
        lambda x, y, z, yaw, seed, down: (x, y, z, yaw, 0.0),
        lambda q: (np.array([1.0, 0.0]), np.array([0.0, 1.0])),
        lambda q: np.array([q[0], q[1], q[2]], float),
        None,
        lambda q: np.eye(3),
    )


def piece(x=XY[0], y=XY[1], yaw=0.0):
    return ObjectInfo("T0", "soma_t", 0.9, (x, y, 12.5), yaw, "S1")


def skill(arm, aligner=None):
    settings = bh.settings_from_dict(
        {
            "split_x_mm": 300,
            "arms": {"left": "follower_1", "right": "follower_2"},
            "still": {"window_s": 0.5, "tol_mm": 20},
            "release_frames": 3,
            "hand_z_mm": 130,
            "release_near_mm": 40,
            "wait_mm": {"follower_1": [150, 235, 150], "follower_2": [450, 235, 150]},
            "path_y_mm": [150, 270],
        }
    )
    kw = {} if aligner is None else {"aligner": aligner}
    return bh.BandHandover(
        {"follower_1": arm},
        settings,
        (0.0, 600.0),
        setups={"follower_1": pk.ArmSetup(OPEN, CLOSE, WHOLE, mat_bias=(0.0, 0.0))},
        kinematics=fake_kin,
        danger=lambda _a: lambda: "",
        posture=pk.canonical_posture,
        **kw,
    )


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    """집게를 기다리는 시간 없이."""
    real = motion.execute

    def quick(*a, **kw):
        kw["settle_s"] = 0.0
        return real(*a, **kw)

    monkeypatch.setattr(motion, "execute", quick)


def baseline():
    arm = MockJointArm(START)
    r = skill(arm).pick_hold("follower_1", piece())
    assert r.status == "SUCCESS", r.observations
    return arm.sent


class Fake:
    """맞추기 대신: 다가가기 → (고친 자리로) 집기 → 정한 결과."""

    def __init__(self, status="SUCCESS", code=None, shift=(4.0, -3.0), error=None):
        self.status, self.code, self.shift, self.error = status, code, shift, error
        self.grasp_run = None

    def run(self, obj, grasp, approach):
        if self.error:
            raise RuntimeError(self.error)
        if self.status == "SKIPPED":
            return wg.AlignResult("SKIPPED", None, obj, [], wrist_aligned=False, reason="세트 없음")
        assert approach() is None
        if self.status == "SUCCESS":
            x, y, z = obj.pose_mm
            obj = dataclasses.replace(obj, pose_mm=(x + self.shift[0], y + self.shift[1], z))
            self.grasp_run = grasp(obj)
            if self.grasp_run.status != "LIFTED":  # 진짜 맞추기처럼 못 들면 성공이 아니다
                return wg.AlignResult("FAILED", "GRASP_FAILED", None, [], reason="못 잡음")
        return wg.AlignResult(self.status, self.code, obj, [], reason="이유")


def spots(sent):
    """맞추기 없이 집을 때: (잡는 곳 x, y, 쥔 채 옮기는 집게 값)."""
    closed = next(i for i, t in enumerate(sent) if t[5] == CLOSE)
    return np.array(sent[closed][:2]), sent[-1][5]


def run_with(made, arm=None):
    arm = arm or MockJointArm(START)
    r = skill(arm, lambda *a, **kw: made).pick_hold("follower_1", piece())
    return r, arm


# ---------------- 끄면 지금 그대로 ----------------
def test_arm_with_alignment_off_sends_exactly_the_same_commands():
    r, arm = run_with(None)
    assert r.status == "SUCCESS" and arm.sent == baseline()
    assert "wrist_aligned" not in r.observations


@pytest.mark.parametrize("made", ["손목 카메라 화면 없음", Fake("SKIPPED")])
def test_when_wrist_cannot_help_the_top_camera_plan_is_used(made):
    r, arm = run_with(made)
    assert r.status == "SUCCESS" and arm.sent == baseline()
    assert r.observations["wrist_aligned"] is False and r.observations["wrist_reason"]


# ---------------- 맞춘 뒤 집기 ----------------
def test_corrected_spot_is_grasped_and_carried_with_the_squeeze_value():
    fake = Fake()
    r, arm = run_with(fake)
    assert r.status == "SUCCESS", r.observations
    assert fake.grasp_run.status == "LIFTED"
    spot, held = spots(baseline())
    assert CLOSE < held < OPEN  # 쥔 위치 − squeeze
    assert arm.sent[0][:2] == pytest.approx(spot)  # 다가가기는 위 카메라 자리
    closed = next(i for i, t in enumerate(arm.sent) if t[5] == CLOSE)
    assert arm.sent[closed][:2] == pytest.approx(spot + (4.0, -3.0))  # 고친 자리에서 닫음
    assert arm.sent[closed + 1 :] and all(t[5] == held for t in arm.sent[closed + 1 :])
    assert arm.sent[-1][:3] == pytest.approx([150.0, 235.0, 150.0], abs=1.0)  # 대기 자리
    assert r.observations["held"]["corners"] and arm.stops == 0


def test_missed_grasp_lifts_back_to_wait_without_stopping():
    """12/16: 못 쥐면 낮은 자리에 남지 않고 곧장 올라가 대기 자리로 (다시 보고 다시 잡게)."""
    fake = Fake()
    arm = MockJointArm(START, piece_grip=None)
    r, _ = run_with(fake, arm)
    assert fake.grasp_run.status == "MISSED" and arm.stops == 0
    closed = next(i for i, t in enumerate(arm.sent) if t[5] == CLOSE)
    assert arm.sent[closed][2] == pytest.approx(12.5)  # 닫은 곳은 그대로
    assert arm.sent[-1][:3] == pytest.approx([150.0, 235.0, 150.0], abs=1.0)
    assert r.observations.get("back_from_miss") or r.observations.get("grip_empty")


@pytest.mark.parametrize(
    "status, code, stops",
    [
        ("HOLD", "STATE_INVALID", True),
        ("FAILED", "ARM_CONFLICT", True),
        ("FAILED", "GRASP_FAILED", False),
    ],  # fmt: skip
)
def test_failures_stop_the_arm_only_when_a_person_must_look(status, code, stops):
    r, arm = run_with(Fake(status, code))
    assert (r.status, r.failure_code) == (status, code)
    assert arm.stopped is stops
    assert (r.observations.get("run_status") == "FAILED") is stops
    assert r.observations["stage"] == "run" and "held" not in r.observations


def test_an_error_inside_alignment_stops_the_arm():
    r, arm = run_with(Fake(error="카메라 끊김"))
    assert (r.status, r.failure_code) == ("HOLD", "STATE_INVALID")
    assert arm.stopped and "카메라 끊김" in r.observations["error"]


class NoStopArm(MockJointArm):
    """움직이라는 명령이 실패하고, 세우는 정지 명령도 버스 오류로 안 가는 팔."""

    def move_joints(self, target, *a, **kw):
        return "FAILED"

    def stop(self):
        super().stop()
        self.error = "버스 오류"
        return False


class ApproachFails(Fake):
    """다가가기가 실패하면 그 이유로 HOLD (진짜 맞추기처럼 결과로 돌려준다)."""

    def run(self, obj, grasp, approach):
        why = approach()
        return wg.AlignResult("HOLD", "STATE_INVALID", None, [], reason=str(why))


@pytest.mark.parametrize("made", [ApproachFails(), Fake()], ids=["result", "raised"])
def test_failed_stop_inside_alignment_is_reported_as_estop(made):
    """손목 보정 경로에서 정지가 실패하면 obs stop_failed · ESTOP (hub 가 ■ 정지로, Codex 4차)."""
    r, arm = run_with(made, NoStopArm(START))
    assert (r.status, r.failure_code) == ("HOLD", "ESTOP"), r.observations
    assert "정지 명령 실패" in r.observations["stop_failed"]


def test_unpickable_piece_never_asks_for_alignment():
    arm = MockJointArm(START)
    sk = skill(arm, lambda *a, **kw: pytest.fail("부르면 안 됨"))
    r = sk.pick_hold("follower_1", piece(x=700.0))
    assert r.failure_code == "OUT_OF_REACH" and arm.sent == []


# ---------------- 진짜 WristAligner 까지 ----------------
class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        self.t += 1e-6
        return self.t

    def sleep(self, dt):
        self.t += dt


def save_ref_set(folder, arm="follower_1"):
    cells = pk.canonical_posture(piece())
    index = wr.canonical_index("soma_t")
    rs = wr.RefSet(
        wa.WristRef(MASK, J, -1.0),
        np.array(G_REF),
        wr.cell_centers(cells, 0.0, XY),
        np.array(XY),
        0.0,
        VIEW_YAW,
        VIEW_Z,
        arm,
        "soma_t",
        None,
        None,
        index,
    )
    wr.save_ref(rs, wr.ref_path(arm, "soma_t", folder, index))


def render_for(arm, err):
    """조각이 위 카메라 값에서 err 만큼 어긋나 있을 때의 손목 사진 (마스크를 그대로 줌)."""

    def render(name):
        assert name == "left"
        q = arm.read_joints()
        if q[5] < OPEN - 1:  # 쥐고 들어 올린 뒤
            m = np.zeros_like(MASK)
            m[HELD_BOX[1] : HELD_BOX[3], HELD_BOX[0] : HELD_BOX[2]] = True
            return m
        d = np.array(q[:2]) - (np.array(G_REF) + np.array(err))
        if np.hypot(*d) > 25.0:
            return np.zeros_like(MASK)
        shift = np.float64([[1, 0, 0], [0, 1, 0]])
        shift[:, 2] = -J @ d
        out = cv2.warpAffine(MASK.astype(np.uint8), shift, (400, 400), flags=cv2.INTER_NEAREST)
        return out > 0

    return render


def make_factory(
    tmp_path, arm, *, held=True, arms_on=("follower_1",), render=None, err=(4, -3), app=False
):
    held_path = tmp_path / "wrist_held.yaml"
    if held:
        held_path.write_text(
            "follower_1: {held_box_px: [0, 0, 20, 20], held_min_frac: 0.5}\n", encoding="utf-8"
        )
    clock = Clock()
    return wrist_pick.factory(
        arms_on,
        MockWristCameras(render or render_for(arm, err), clock),
        ref_dir=tmp_path,
        held_path=held_path,
        load_segment=lambda: lambda rgb, _piece: rgb,
        hand_fraction=lambda rgb, mask: 0.0,
        config=None if app else wg.AlignConfig(gripper_settle_s=0.0),
        clock=clock,
        sleep=clock.sleep,
    )


def test_end_to_end_finds_the_shifted_piece_and_picks_it(tmp_path):
    save_ref_set(tmp_path)
    arm = MockJointArm(START)
    r = skill(arm, make_factory(tmp_path, arm)).pick_hold("follower_1", piece())
    assert r.status == "SUCCESS", r.observations
    assert r.observations["wrist_aligned"] is True and r.observations["attempts"] == 1
    spot, held = spots(baseline())
    closed, carried = spots(arm.sent)
    assert closed == pytest.approx(spot + (4.0, -3.0), abs=1.0)
    assert carried == held and arm.stops == 0


def test_app_first_picks_where_the_top_camera_saw_it_without_the_wrist(tmp_path):
    """12/16 사용자: 첫 집기는 손목 카메라 없이 위 · 측면 값으로 바로. 부하가 있으면 그대로 끝."""
    save_ref_set(tmp_path)
    arm = MockJointArm(START)
    r = skill(arm, make_factory(tmp_path, arm, app=True)).pick_hold("follower_1", piece())
    assert r.status == "SUCCESS", r.observations
    assert r.observations["wrist_aligned"] is False and r.observations["attempts"] == 1
    assert not [s for s in r.observations["wrist_steps"] if "status" in s]  # 손목 비교 없음
    spot, held = spots(baseline())
    closed, carried = spots(arm.sent)
    assert closed == pytest.approx(spot, abs=0.5) and carried == held and arm.stops == 0


def test_app_corrects_with_the_wrist_only_after_an_empty_gripper(tmp_path):
    """첫 집기에서 집게 부하가 없으면 (못 잡음) 그때 손목으로 고쳐 다시 집는다."""
    save_ref_set(tmp_path)
    arm = MockJointArm(START)
    real = arm.read_motors
    lifts = []

    def motors():
        closed = [t for t in arm.sent if t[5] == CLOSE]
        if len(closed) <= 1:  # 첫 집기: 부하를 못 봄 (안 잡힘)
            lifts.append(1)
            return []
        return real()

    arm.read_motors = motors
    r = skill(arm, make_factory(tmp_path, arm, app=True)).pick_hold("follower_1", piece())
    assert r.status == "SUCCESS", r.observations
    assert lifts and r.observations["attempts"] == 2
    assert r.observations["wrist_aligned"] is True
    spot, _ = spots(baseline())
    shut = [np.array(t[:2]) for t in arm.sent if t[5] == CLOSE]
    assert shut[0] == pytest.approx(spot, abs=0.5)  # 첫 시도는 위 카메라 자리
    assert shut[-1] == pytest.approx(spot + (4.0, -3.0), abs=1.0)  # 손목으로 고친 자리


def test_fixed_finger_stays_further_from_the_face(monkeypatch):
    """12/16 사용자: 집으러 내려갈 때 고정 손가락을 면에서 FIXED_GAP_EXTRA_MM 더 띄운다."""
    monkeypatch.setattr(bh, "FIXED_GAP_EXTRA_MM", 0.0)
    before, _ = spots(baseline())
    monkeypatch.setattr(bh, "FIXED_GAP_EXTRA_MM", 5.0)
    after, _ = spots(baseline())
    assert float(np.hypot(*(after - before))) == pytest.approx(5.0, abs=0.5)


def test_without_held_box_the_app_still_picks_judging_by_the_gripper(tmp_path):
    """12/15 사용자 결정: 앱은 잡힘을 집게 위치 + 부하로 본다 → 잡힘 네모가 없어도 집는다."""
    save_ref_set(tmp_path)
    arm = MockJointArm(START)
    r = skill(arm, make_factory(tmp_path, arm, held=False)).pick_hold("follower_1", piece())
    assert r.status == "SUCCESS", r.observations
    assert wrist_pick.HELD_BY == "grip"


def test_gripper_without_load_is_not_held(tmp_path):
    """집게가 덜 닫혔어도 부하가 없으면 (조각이 아닌 것에 걸림 등) 잡힘으로 보지 않는다."""
    save_ref_set(tmp_path)
    arm = MockJointArm(START)
    arm.read_motors = lambda: []  # 부하를 못 봄
    r = skill(arm, make_factory(tmp_path, arm)).pick_hold("follower_1", piece())
    assert r.status != "SUCCESS"


def test_piece_gone_after_a_miss_stops_without_looking_again_from_above(tmp_path):
    """놓친 뒤 조각이 손목 화면에서 사라지면 위 카메라로 다시 보지 않고 멈춘다 (가이드 3-5)."""
    save_ref_set(tmp_path)
    arm = MockJointArm(START, piece_grip=None)  # 빈 집게 → 다 닫힘 (MISSED)
    first = render_for(arm, (4, -3))

    def render(name):
        missed = any(t[5] < OPEN - 1 for t in arm.sent)  # 한 번 닫은 뒤 (놓침) 조각이 밀려 사라짐
        return np.zeros_like(MASK) if missed else first(name)

    r = skill(arm, make_factory(tmp_path, arm, render=render)).pick_hold("follower_1", piece())
    assert (r.status, r.failure_code) == ("HOLD", "STATE_INVALID"), r.observations
    assert "다시 못 찾음" in r.observations["reason"]
    assert arm.stopped and arm.sent[-1][5] == OPEN  # 집게를 연 채 멈춤


def test_cancel_from_the_job_ends_before_any_move(tmp_path):
    save_ref_set(tmp_path)
    arm = MockJointArm(START)
    sk = skill(arm, make_factory(tmp_path, arm))
    sk.cancelled = lambda: True
    r = sk.pick_hold("follower_1", piece())
    assert r.failure_code == "ESTOP" and arm.sent == []


@pytest.mark.parametrize(
    "setup_files, why",
    [
        (lambda p: None, "정답 세트 없음"),
        (
            lambda p: (
                save_ref_set(p),
                (p / "wrist_held.yaml").write_text(
                    "follower_1: {held_box_px: [5, 5, 1, 1]}", encoding="utf-8"
                ),
            ),
            "준비 실패",
        ),
    ],  # fmt: skip
)
def test_factory_reports_why_it_cannot_help(tmp_path, setup_files, why):
    setup_files(tmp_path)
    arm = MockJointArm(START)
    make = make_factory(tmp_path, arm, held=False)
    cells = pk.canonical_posture(piece())
    got = make("follower_1", arm, piece(), cells, setup=None, kin=fake_kin("follower_1"))
    assert isinstance(got, str) and why in got


def test_factory_off_arm_and_missing_camera(tmp_path):
    save_ref_set(tmp_path)
    arm = MockJointArm(START)
    cells = pk.canonical_posture(piece())
    kw = {"setup": None, "kin": fake_kin("follower_1")}
    off = make_factory(tmp_path, arm, arms_on=("follower_2",))
    assert off("follower_1", arm, piece(), cells, **kw) is None
    blind = make_factory(tmp_path, arm, render=lambda name: None)
    assert "손목 카메라 화면 없음" in blind("follower_1", arm, piece(), cells, **kw)


def test_factory_on_for_listed_pieces_only(tmp_path):
    """팔:조각 으로 켜면 그 조각만 맞춘다. 다른 조각 · 다른 팔은 지금 방식 (None)."""
    save_ref_set(tmp_path)
    arm = MockJointArm(START)
    cells = pk.canonical_posture(piece())
    kw = {"setup": None, "kin": fake_kin("follower_1")}

    def got(*on):
        return make_factory(tmp_path, arm, arms_on=on)("follower_1", arm, piece(), cells, **kw)

    assert isinstance(got("follower_1:soma_l", "follower_1:soma_t"), wg.WristAligner)
    assert got("follower_1:soma_l") is None
    assert got("follower_2:soma_t") is None


def test_posture_index_matches_the_default_pose_of_every_piece():
    from app.skills import grasp

    for name, cells in grasp.SHAPES.items():
        assert wrist_pick.posture_index(name, cells) == wr.canonical_index(name)
    assert wrist_pick.posture_index("soma_t", ((0, 0, 0),)) is None


def test_app_gives_no_aligner_unless_an_arm_is_turned_on():
    from app.ui.v2 import runtime

    cfg = config_v2.load()
    assert cfg.wrist_align_arms == ()  # 저장소 기본값은 꺼짐
    assert runtime.wrist_aligner(cfg, None) is None


def test_hand_check_skips_every_visible_piece_when_asked(tmp_path):
    """12/15: 옆 칸 빨간 V 가 살색으로 잡혀 손 없이 '손이 보임' → 보이는 모든 조각 자리를 뺀다."""
    save_ref_set(tmp_path)
    arm = MockJointArm(START)
    held_path = tmp_path / "wrist_held.yaml"
    held_path.write_text(
        "follower_1: {held_box_px: [0, 0, 20, 20], held_min_frac: 0.5}\n", encoding="utf-8"
    )
    clock = Clock()
    seen = []
    other = np.zeros((400, 400), bool)
    other[380:, 380:] = True  # 사진 구석의 다른 조각

    def hand(rgb, mask):
        seen.append(bool(mask[390, 390]))
        return 0.0

    make = wrist_pick.factory(
        ("follower_1",),
        MockWristCameras(render_for(arm, (4, -3)), clock),
        ref_dir=tmp_path,
        held_path=held_path,
        load_segment=lambda: lambda rgb, _piece: rgb,
        load_pieces=lambda: lambda rgb: other,
        hand_fraction=hand,
        config=wg.AlignConfig(gripper_settle_s=0.0),
        clock=clock,
        sleep=clock.sleep,
    )
    skill(arm, make).pick_hold("follower_1", piece())
    assert seen and all(seen)
