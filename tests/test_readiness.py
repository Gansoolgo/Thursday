"""준비 상태 점검 (app/core/readiness.py, 계획서 2026-12-09_scenario-1-2 R1 · R2 · WBS R.1)."""

import pytest

from app.core import brain as br
from app.core import config_v2
from app.core import readiness as rd
from app.core.config_v2 import from_dict
from app.hw import hub as hb
from app.hw.mock_arm import MockSO101Arm
from app.hw.mock_camera import MockCamera
from app.skills import motion
from app.skills import pick_place as pk
from app.skills import standby as sb
from tests.test_brain_v2 import Clock, World

ARMS = {"follower_1": "follower_a", "follower_2": "follower_b"}
NAMES = {"follower_1": "팔 1", "follower_2": "팔 2"}


def arm(ok=True, torque=True, **kw):
    return {"ok": ok, "torque_on": torque, "status": "연결됨" if ok else "연결 안 됨", **kw}


def devices(arms=None, top=True, estop=False):
    return {
        "arms": arms or {"follower_a": arm(), "follower_b": arm()},
        "cams": {"top": {"name": "정면", "ok": top, "status": "연결됨" if top else "연결 안 됨"}},
        "estop": estop,
    }


def check(**kw):
    base = dict(
        devices=devices(),
        followers=ARMS,
        names=NAMES,
        poses={"follower_1": rd.FOLD, "follower_2": rd.FOLD},
        world={"on": True, "reason": None},
        world_state=True,
        eyes={"on": True, "reason": None},
        hand_fresh=True,
        voice={"ear_on": True, "asr": None, "mic": None},
    )
    return rd.check(**{**base, **kw})


def keys(r, state):
    return {i.key for i in r.items if i.state == state}


# ---------------------------------------------------------------- 점검 조합
def test_all_ready_says_ready():
    r = check()
    assert r.ready and r.state == "ready"
    assert r.speech() == "준비됐어요."
    assert r.to_dict()["lines"] == []


@pytest.mark.parametrize("pose", [rd.FOLD, rd.STANDBY, rd.READY, rd.MOVABLE])
def test_resting_and_recoverable_poses_are_ready(pose):
    """접힌 · 대기 자세와 스스로 돌아올 수 있는 자리는 준비된 자세다 (R3: 시키면 펴기부터)."""
    r = check(poses={"follower_1": pose, "follower_2": rd.FOLD})
    assert r.ready


def test_stuck_arm_is_missing_with_todo():
    r = check(poses={"follower_1": rd.STUCK, "follower_2": rd.FOLD})
    assert keys(r, rd.MISSING) == {"arm:follower_1"}
    assert "손으로 접힌 자세 쪽으로" in r.speech()


def test_unconnected_arm_and_camera_share_one_todo():
    """연결 안 된 팔 · 정면 카메라는 '다 연결해 줘' 한 번만 말한다. 보기 · 손 감지는 카메라 까닭."""
    r = check(devices=devices(arms={"follower_a": arm(), "follower_b": arm(ok=False)}, top=False))
    assert keys(r, rd.MISSING) == {"arm:follower_2", "cam:top", "world", "hands"}
    text = r.speech()
    assert text.startswith("준비가 덜 됐어요.") and text.count("다 연결해 줘") == 1
    assert "팔 2" in text


def test_torque_off_is_missing():
    r = check(devices=devices(arms={"follower_a": arm(torque=False), "follower_b": arm()}))
    item = next(i for i in r.items if i.key == "arm:follower_1")
    assert item.state == rd.MISSING and item.why == "토크 꺼짐"


def test_estop_is_missing():
    r = check(devices=devices(estop=True))
    assert "estop" in keys(r, rd.MISSING)


def test_first_frame_not_yet_is_waiting_not_refusal():
    """켠 직후 첫 화면 · 손 감지 전은 잠깐 없는 것 — 사람이 할 일이 없다 (R4)."""
    r = check(
        world_state=False, hand_fresh=False, poses={"follower_1": None, "follower_2": rd.FOLD}
    )
    assert r.state == "waiting" and not r.missing
    assert keys(r, rd.WAIT) == {"world", "hands", "arm:follower_1"}
    assert "작업대를 보는 중" in r.speech()


def test_still_waiting_after_settle_becomes_missing():
    r = check(
        world_state=False, world={"on": True, "reason": "위 카메라 화면이 멈췄어요"}, settled=True
    )
    item = next(i for i in r.items if i.key == "world")
    assert item.state == rd.MISSING and "20초" in item.why and "멈췄어요" in item.why


def test_stopped_watchers_are_missing_with_reason():
    r = check(
        world={"on": False, "reason": "모델 없음"}, eyes={"on": False, "reason": "손 모델 없음"}
    )
    assert keys(r, rd.MISSING) == {"world", "hands"}
    assert "모델 없음" in r.speech()


def test_no_watcher_parts_at_all_are_missing():
    r = check(world=None, eyes=None)
    assert keys(r, rd.MISSING) == {"world", "hands"}


def test_voice_and_planner():
    assert "voice" not in {i.key for i in check(voice=None).items}  # 귀 없이 켜면 점검 안 함
    r = check(
        voice={"ear_on": False, "mic": "마이크 없음", "asr": None}, planner_problem="모델 없음"
    )
    assert keys(r, rd.MISSING) == {"voice", "planner"}


def test_speech_lists_at_most_three_then_points_to_screen():
    r = check(
        devices=devices(
            arms={"follower_a": arm(ok=False), "follower_b": arm(ok=False)}, estop=True
        ),
        planner_problem="모델 없음",
        voice={"ear_on": False, "mic": "마이크 없음", "asr": None},
    )
    assert "그 밖에" in r.speech() and "화면에 있어요" in r.speech()


# ---------------------------------------------------------------- 팔 자세 (실제 IK)
def pose_of(arm_id, q):
    cfg = config_v2.load()
    return rd.arm_pose(
        pk.real_kinematics(arm_id).tip,
        q,
        arm_id,
        fold=dict(cfg.fold).get(arm_id),
        standby=cfg.standby_mm(arm_id),
        area=motion.CHECKED_AREA.get(arm_id),
        env=sb.envelope(arm_id),
    )


def reach(arm_id, goal):
    kin = pk.real_kinematics(arm_id)
    seed = list(dict(config_v2.load().fold)[arm_id])
    return [*motion.reach_pose(kin.tip, seed, goal, kin.limits), 5.0]


@pytest.mark.parametrize("arm_id", ["follower_1", "follower_2"])
def test_arm_pose_fold_standby_and_band(arm_id):
    cfg = config_v2.load()
    assert pose_of(arm_id, [*dict(cfg.fold)[arm_id], 5.0]) == rd.FOLD
    assert pose_of(arm_id, reach(arm_id, tuple(cfg.standby_mm(arm_id)))) == rd.STANDBY
    assert pose_of(arm_id, reach(arm_id, (300.0, 170.0, 80.0))) == rd.STUCK  # 건넴 띠 가운데
    assert pose_of(arm_id, None) is None


def test_arm_pose_inside_area_and_recoverable_edge():
    assert pose_of("follower_1", reach("follower_1", (200.0, 300.0, 80.0))) == rd.READY
    # 12/14 확인 범위를 x 30 까지 넓힘 → 범위 밖 · 복귀 범위 안은 매트 왼쪽 끝 바깥 (x < 0)
    assert pose_of("follower_1", reach("follower_1", (-10.0, 300.0, 80.0))) == rd.MOVABLE


# ---------------------------------------------------------------- 두뇌: 켤 때 한 번 말하기 (R2)
@pytest.fixture
def hub(tmp_path):
    fold = [*dict(config_v2.load().fold)["follower_1"], 5.0]
    h = hb.Hub(
        arm_factory=lambda port, role, arm_id: MockSO101Arm(port, role, arm_id, joints=fold),
        cam_factory=lambda src: MockCamera(),
        find_ports=lambda: [],
        devices={"robots": {}, "cameras": {}},
        names_path=tmp_path / "names.yaml",
        pairs_path=tmp_path / "pairs.yaml",
        arm_hz=100.0,
        temp_s=0.05,
    )
    h.connect_arm("follower_a", "P1")
    yield h
    h.close()


def brain(hub, clock, said):
    b = br.Brain(
        hub,
        World().parts(),
        config=from_dict(None),
        speak=said.append,
        clock=clock,
        spawn=lambda fn: fn(),
    )
    b.eyes([], t=clock.t)
    return b


def test_brain_without_ready_check_never_announces(hub):
    """두뇌만 쓰는 곳(기존 시험)에서는 켤 때 말하기가 끼어들지 않는다."""
    clock, said = Clock(), []
    b = brain(hub, clock, said)
    clock.t += 30
    b.tick()
    assert said == [] and b.ready_said is None


def test_brain_announces_missing_once_after_start(hub):
    clock, said = Clock(), []
    b = brain(hub, clock, said)
    b.start_ready_check()
    b.tick()
    assert said == []  # 켠 직후는 장치 연결 · 첫 결과를 기다린다
    clock.t += 4
    b.eyes([], t=clock.t)
    b.tick()
    assert len(said) == 1 and said[0].startswith("준비가 덜 됐어요.")
    assert "팔 2" in said[0] and "다 연결해 줘" in said[0]  # 팔 2 만 연결 안 됨
    clock.t += 30
    b.eyes([], t=clock.t)
    b.tick()
    assert len(said) == 1  # 한 번만
    snap = b.snapshot()["ready"]
    assert snap["state"] == "missing" and any("팔 2" in x for x in snap["lines"])


def test_brain_does_not_interrupt_a_pending_question(hub):
    clock, said = Clock(), []
    b = brain(hub, clock, said)
    b.start_ready_check()
    b.hear(br.Utterance("T 조각을 S3 칸에 놔 줘", "voice", started_at=clock.t))
    assert b.question is not None
    n = len(said)
    clock.t += 4
    b.eyes([], t=clock.t)
    b.tick()
    assert len(said) == n  # 소리로 끼어들지 않음
    assert b.ready_said and b.said[-1]["text"] == b.ready_said  # 자막에는 남김
