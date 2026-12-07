# ruff: noqa: F811, F401  (test_brain_v2 의 fixture 를 가져다 쓴다)
"""손 구역 판단을 한방 v2 에 잇는 곳 (app/ui/v2/runtime.py, D-20 · 12/07 회의 2번)."""

from types import SimpleNamespace

import numpy as np
import pytest
from test_brain_v2 import hub  # noqa: F401 — 같은 가짜 허브

from app.core import hand_zone as hz
from app.core.config_v2 import from_dict
from app.ui.v2 import runtime

CFG = from_dict(None)
Z = hz.Zones(band_x_mm=(0.0, 600.0), band_y_mm=(175.0, 200.0))
ARMS = {"follower_1": (52.0, 494.0), "follower_2": (530.0, 483.0)}
EYE = np.eye(3)  # 픽셀 = 매트 mm (시험용)
HO = {"H1": ((60.0, 130.0), "follower_1"), "H2": ((520.0, 130.0), "follower_2")}


def test_judge_gives_zone_and_near_arm_per_hand_in_order():
    judge = runtime.hand_judge(EYE, Z, ARMS, handover=HO)
    out = judge([(100, 300), {"u": 250, "v": 100}, (250, 187), (500, 450)])
    assert [v["zone"] for v in out] == ["robot", "human", "handover_band", "robot"]
    # 두 팔 축(x 52 · 530)이 가운데에서 대칭이 아니라 가까운 팔의 경계는 x 300 이 아니라 약 291
    assert [v["arm"] for v in out] == ["follower_1", "follower_1", "follower_1", "follower_2"]
    assert out[0]["x_mm"] == 100.0 and out[0]["y_mm"] == 300.0
    assert [v["handover_arm"] for v in out] == [None, None, None, None]


@pytest.mark.parametrize(
    ("u", "v", "arm"),
    [(60, 130, "follower_1"), (155, 130, "follower_1"), (161, 130, None), (520, 60, "follower_2")],
)
def test_judge_marks_hands_near_a_handover_slot_with_its_arm(u, v, arm):
    """Codex F1: 전달 칸 가운데에서 100mm 안 손은 그 칸 팔 (사람 구역이어도, D-01)."""
    (out,) = runtime.hand_judge(EYE, Z, ARMS, handover=HO)([(u, v)])
    assert out["zone"] == "human" and out["handover_arm"] == arm


@pytest.mark.parametrize(
    "judge",
    [
        runtime.hand_judge(None, Z, ARMS, handover=HO),  # 위 카메라 보정 없음
        runtime.hand_judge(EYE, None, ARMS, handover=HO),  # 구역 설정 없음
        runtime.hand_judge(EYE, Z, {}, handover=HO),  # 팔 위치 없음
        runtime.hand_judge(EYE, Z, ARMS),  # 전달 칸 위치 없음
        runtime.hand_judge(
            EYE, Z, ARMS, size=(640, 480), frame_size=lambda: (1280, 720), handover=HO
        ),
        runtime.hand_judge(EYE, Z, ARMS, size=(640, 480), frame_size=lambda: None, handover=HO),
        runtime.hand_judge(np.zeros((3, 3)), Z, ARMS, handover=HO),  # mm 로 못 옮김
        # 나누는 값은 멀쩡한데 좌표가 숫자가 아님 (Codex F4)
        runtime.hand_judge(np.diag([np.inf, 1.0, 1.0]), Z, ARMS, handover=HO),
        runtime.hand_judge(np.diag([1.0, 1.0, np.inf]), Z, ARMS, handover=HO),  # 나누는 값이 무한
        # 전달 칸 위치를 믿을 수 없음 (재검토 F1)
        runtime.hand_judge(EYE, Z, ARMS, handover={"H1": ((np.nan, 130.0), "follower_1")}),
    ],
)
def test_judge_says_unknown_when_it_cannot_trust_the_position(judge):
    assert judge([(100, 300)]) is None


def test_judge_trusts_a_matching_frame_size():
    judge = runtime.hand_judge(
        EYE, Z, ARMS, size=(640, 480), frame_size=lambda: (640, 480), handover=HO
    )
    assert judge([(100, 300)])[0]["zone"] == "robot"


def test_load_hand_judge_reads_calibration_zones_and_skill_arm_axes(monkeypatch):
    from app.skills.pick_place import _pan_xy
    from app.vision import world_state as vw

    monkeypatch.setattr(vw, "load_top_h", lambda: (EYE, (640, 480), "시험"))
    judge = runtime.load_hand_judge(frame_size=lambda: (640, 480))
    (v,) = judge([(100, 300)])
    assert v["zone"] == "robot"
    assert v["arm"] == hz.nearest_arm(
        100, 300, {a: _pan_xy(a) for a in ("follower_1", "follower_2")}
    )
    # 전달 칸은 config/slots_soma.yaml (H1 = 팔 1, H2 = 팔 2)
    assert [w["handover_arm"] for w in judge([(60, 130), (520, 130)])] == [
        "follower_1",
        "follower_2",
    ]


@pytest.mark.parametrize("broken", ["calib", "zones", "slots"])
def test_load_hand_judge_without_calibration_or_zones_is_always_unknown(monkeypatch, broken):
    from app.core import layout
    from app.vision import world_state as vw

    if broken == "calib":
        monkeypatch.setattr(vw, "load_top_h", lambda: 1 / 0)
    else:
        monkeypatch.setattr(vw, "load_top_h", lambda: (EYE, (640, 480), "시험"))
    if broken == "zones":
        monkeypatch.setattr(hz, "load", lambda: (_ for _ in ()).throw(FileNotFoundError()))
    if broken == "slots":
        monkeypatch.setattr(layout, "load_soma_slots", lambda: 1 / 0)
    assert runtime.load_hand_judge(frame_size=lambda: (640, 480))([(100, 300)]) is None


def test_build_eyes_wires_the_judge_and_moving_arms_into_the_brain(hub, monkeypatch):
    from app.vision import world_state as vw

    monkeypatch.setattr(vw, "load_top_h", lambda: (EYE, (640, 480), "시험"))
    brain = SimpleNamespace(judge_hands=None, moving_arms=None)
    runtime.build_eyes(CFG, hub, mock=False)(brain)
    assert brain.judge_hands is not None and isinstance(brain.moving_arms(), set)
    mock_brain = SimpleNamespace(judge_hands=None, moving_arms=None)
    runtime.build_eyes(CFG, hub, mock=True)(mock_brain)
    # --mock 은 보정이 없어 판단하지 않음 (손이 보이면 다 멈춤)
    assert mock_brain.judge_hands is None
    assert isinstance(mock_brain.moving_arms(), set)


def test_eyes_detect_tracks_arm_motion_every_cycle(hub, monkeypatch):
    """손 감지마다 관절 기준값을 잡아, 정지 판단 때 처음 본 팔로 움직임을 놓치지 않는다."""
    brain = SimpleNamespace(judge_hands=None, moving_arms=None, hands=[])
    loop = runtime.build_eyes(CFG, hub, mock=True)(brain)
    hub.connect_arm("follower_a", "P1")
    # 관절값을 고정한다 (mock 팔 작업 스레드가 첫 값을 언제 내는지와 상관없게, Codex F6)
    joints = {"v": [0.0] * 6}
    monkeypatch.setattr(hub, "joints", lambda slot: list(joints["v"]))
    loop.detect(None)  # 처음 봄: 기준만
    assert "follower_1" not in brain.moving_arms()
    joints["v"] = [5.0] + [0.0] * 5
    loop.detect(None)  # 다음 손 감지에서 움직임이 잡힌다
    assert "follower_1" in brain.moving_arms()


def test_world_extras_uses_the_brain_zones():
    brain = SimpleNamespace(hands=[(1, 2), (3, 4)], hand_seen=None)
    views = [
        {"x_mm": 300.0, "y_mm": 100.0, "zone": "human", "arm": "follower_1"},
        {"x_mm": 300.0, "y_mm": 187.0, "zone": "handover_band", "arm": "follower_1"},
    ]
    brain.hand_seen = ([(1, 2), (3, 4)], views)
    hub = SimpleNamespace(arm=lambda slot: None, estop=False, teleop={})
    ex = runtime.world_extras(hub, brain, EYE)
    assert [h["zone"] for h in ex["hands"]] == ["human", "handover_band"]
    assert ex["hands"][1]["pose_mm"] == [300.0, 187.0, 0.0]


def test_world_extras_without_zones_keeps_the_safe_robot_zone():
    brain = SimpleNamespace(hands=[(100, 300)], hand_seen=([(100, 300)], None))
    hub = SimpleNamespace(arm=lambda slot: None, estop=False, teleop={})
    (h,) = runtime.world_extras(hub, brain, EYE)["hands"]
    assert h["zone"] == "robot" and h["pose_mm"][:2] == [100.0, 300.0]
