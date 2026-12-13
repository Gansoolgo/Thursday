"""위 카메라 사진 → World State (app/vision/world_state.py, #14).

카메라 · 모델 없이: 가짜 카메라에 조각을 그려 만든 마스크를 '가짜 분할 모델'이 돌려준다.
"""

import math

import numpy as np
import pytest

from app.core.types import WorldState
from app.skills.grasp import SHAPES
from app.vision import soma_pose as sp
from app.vision import world_state as vw

CUBE = 25.0
SIZE = (640, 480)  # (너비, 높이)
SLOTS = [  # PR #175 config/slots_soma.yaml 자리 (12/03 좌표) 중 일부
    {"id": "S1", "zone": "storage", "center_mm": [135, 365], "size_mm": [50, 50]},
    {"id": "S2", "zone": "storage", "center_mm": [215, 365], "size_mm": [50, 50]},
    {"id": "S4", "zone": "storage", "center_mm": [215, 285], "size_mm": [50, 50]},
    {"id": "H1", "zone": "handover", "center_mm": [60, 130], "size_mm": [50, 50]},
]


def top_camera(C=(290.0, 520.0, 700.0), target=(290.0, 250.0, 0.0), f=520.0):
    """매트 로봇 쪽 위에서 비스듬히 내려다보는 가짜 위 카메라 (12/03 좌표)."""
    K = np.array([[f, 0, SIZE[0] / 2], [0, f, SIZE[1] / 2], [0, 0, 1.0]])
    C = np.asarray(C, float)
    zc = np.asarray(target, float) - C
    zc /= np.linalg.norm(zc)
    xc = np.cross(zc, [0.0, 0.0, 1.0])
    xc /= np.linalg.norm(xc)
    R = np.vstack([xc, np.cross(zc, xc), zc])
    return sp.CameraModel(K, R, -R @ C)


CAM = top_camera()
H = np.linalg.inv(CAM.K @ np.c_[CAM.R[:, 0], CAM.R[:, 1], CAM.t])  # 픽셀 → 매트 z=0 mm
H = H / H[2, 2]
RGB = np.zeros((SIZE[1], SIZE[0], 3), np.uint8)


def piece_mask(name, yaw, xy, layers=1):
    post = next(p for p in sp.resting_postures(SHAPES[name]) if p.layers == layers)
    return sp.render_mask(CAM, post.cells, yaw, xy, CUBE, (SIZE[1], SIZE[0]))


def fake_segment(dets):
    return lambda rgb: list(dets)


def build(dets, **kw):
    kw.setdefault("H", H)
    kw.setdefault("slots", SLOTS)
    kw.setdefault("image_size", SIZE)
    kw.setdefault("timestamp", 1764800000.0)
    return vw.build_world_state(kw.pop("rgb", RGB), segment=fake_segment(dets), **kw)


def iou(a, b):
    return (a & b).sum() / (a | b).sum()


# ---- 조각 → 물건 · 칸 ----
def test_pieces_become_objects_in_slots():
    z = piece_mask("soma_z", 20.0, (135.0, 365.0))
    t = piece_mask("soma_t", -35.0, (215.0, 285.0))
    l_out = piece_mask("soma_l", 60.0, (400.0, 200.0))  # 어느 칸에도 없음
    r = build([("soma_z_0", 0.95, z), ("soma_t_0", 0.9, t), ("soma_l_0", 0.8, l_out)])
    w = r.world
    WorldState.from_dict(w)  # interfaces 1장 형식
    assert w["valid"] is True
    objs = {o["id"]: o for o in w["objects"]}
    assert set(objs) == {"soma_z_0", "soma_t_0", "soma_l_0"}
    assert objs["soma_z_0"]["cls"] == "soma_z"
    assert math.dist(objs["soma_z_0"]["pose_mm"][:2], (135.0, 365.0)) < 4.0
    assert math.dist(objs["soma_t_0"]["pose_mm"][:2], (215.0, 285.0)) < 4.0
    assert objs["soma_z_0"]["pose_mm"][2] == pytest.approx(CUBE / 2)  # 높이 절반 (pick_place 약속)
    assert objs["soma_z_0"]["slot_id"] == "S1"
    assert objs["soma_t_0"]["slot_id"] == "S4"
    assert objs["soma_l_0"]["slot_id"] is None
    assert w["slots"]["S1"]["occupied_by"] == "soma_z_0"
    assert w["slots"]["S4"]["occupied_by"] == "soma_t_0"
    assert w["slots"]["S2"]["occupied_by"] is None
    assert w["slots"]["H1"]["zone"] == "handover"
    assert w["slots"]["S1"]["center_mm"] == [135.0, 365.0, 0.0]


@pytest.mark.parametrize(
    ("name", "yaw", "xy", "layers"),
    [("soma_l", 35.0, (150.0, 300.0), 1), ("soma_a", 70.0, (380.0, 330.0), 2)],
)
def test_yaw_and_posture_redraw_the_same_piece(name, yaw, xy, layers):
    """pick_place 에 넘기는 (posture 칸, yaw, 위치)로 다시 그리면 원래 조각과 같다."""
    mask = piece_mask(name, yaw, xy, layers)
    r = build([(f"{name}_0", 0.9, mask)])
    obj = r.world["objects"][0]
    cells = r.posture(obj)
    assert cells is not None
    assert obj["pose_mm"][2] == pytest.approx(layers * CUBE / 2)
    again = sp.render_mask(CAM, cells, obj["yaw_deg"], obj["pose_mm"][:2], CUBE, (SIZE[1], SIZE[0]))
    assert iou(again, mask) > 0.9
    assert math.dist(obj["pose_mm"][:2], xy) < 4.0


def test_low_confidence_dropped_and_same_kind_numbered():
    a = piece_mask("soma_v", 0.0, (135.0, 365.0))
    b = piece_mask("soma_v", 90.0, (215.0, 365.0))
    c = piece_mask("soma_p", 0.0, (300.0, 250.0), layers=2)
    r = build([("soma_v_0", 0.7, a), ("soma_v_0", 0.9, b), ("soma_p_0", 0.55, c)])
    objs = {o["id"]: o for o in r.world["objects"]}
    assert set(objs) == {"soma_v_0", "soma_v_1"}  # 자리 순 (x 작은 쪽이 _0)
    assert objs["soma_v_0"]["slot_id"] == "S1"
    assert objs["soma_v_1"]["slot_id"] == "S2"
    assert any("soma_p_0" in n and "0.55" in n for n in r.notes)


@pytest.mark.parametrize(("raw_id", "score"), [("soma_z_0", 0.55), ("cup_0", 0.9)])
def test_dropped_detection_in_slot_makes_frame_invalid(raw_id, score):
    """점수 미달 · 모르는 종류를 빼면 찬 칸이 빈칸으로 보인다 → valid=False, 필터도 안 셈."""
    z = piece_mask("soma_z", 0.0, (135.0, 365.0))
    f = vw.SlotFilter(3)
    assert build([("soma_z_0", 0.9, z)], slot_filter=f).world["valid"] is True
    for _ in range(3):
        r = build([(raw_id, score, z)], slot_filter=f)
        assert r.world["valid"] is False
        assert r.world["objects"] == []
        assert r.world["slots"]["S1"]["occupied_by"] == "soma_z_0"  # 빈칸으로 바꾸지 않음
    assert any("S1" in n and raw_id in n for n in r.notes)
    one = build([(raw_id, score, z)])  # 필터 없이 사진 한 장
    assert one.world["valid"] is False and one.world["slots"]["S1"]["occupied_by"] is None


def test_dropped_detection_outside_slots_is_counted():
    """칸 밖에서 뺀 검출은 화면을 막지 않지만 수로 남는다 — 집은 조각을 덜 들지 않게 (결정 13)."""
    t = ("soma_t_0", 0.9, piece_mask("soma_t", 0.0, (215.0, 285.0)))
    far = piece_mask("soma_l", 0.0, (400.0, 200.0))
    assert build([t]).unsure == 0
    r = build([t, ("soma_l_0", 0.05, far)])
    assert r.world["valid"] is True and len(r.world["objects"]) == 1
    assert r.unsure == 1


def test_unfit_small_mask_at_slot_edge_makes_frame_invalid():
    """칸 가장자리의 작은 마스크: z=0 으로 옮기면 칸 밖이지만 조각 높이에서는 칸 안 (시차).

    위치를 못 구해 뺀 검출이라도 칸에 있을 수 있으면 valid=False (Codex 3회차 재현 값).
    """
    m = np.zeros((SIZE[1], SIZE[0]), bool)
    m[313:318, 454:459] = True
    r = build([("soma_z_0", 0.9, m)])
    assert r.world["objects"] == []
    assert r.world["valid"] is False
    assert any("S1" in n for n in r.notes)


def test_same_kind_ids_stable_when_scores_flip():
    """점수 순서가 바뀌어도 그대로 있는 두 조각의 ID 는 바뀌지 않는다 (C3)."""
    a = piece_mask("soma_v", 0.0, (135.0, 365.0))
    b = piece_mask("soma_v", 90.0, (215.0, 365.0))
    f = vw.SlotFilter(3)
    for sa, sb in [(0.9, 0.8), (0.8, 0.9), (0.9, 0.8)]:
        r = build([("soma_v_0", sa, a), ("soma_v_0", sb, b)], slot_filter=f)
        objs = {o["id"]: o for o in r.world["objects"]}
        assert objs["soma_v_0"]["slot_id"] == "S1" and objs["soma_v_1"]["slot_id"] == "S2"
        assert r.world["valid"] is True
        assert_consistent(r.world)


def assert_consistent(w):
    """valid=True 면 물건 위치 · slot_id · occupied_by 가 서로 맞아야 한다."""
    if not w["valid"]:
        return
    for o in w["objects"]:
        here = [sid for sid, s in w["slots"].items() if vw.in_slot(o["pose_mm"], s)]
        assert o["slot_id"] == (here[0] if here else None), o
    ids = {o["id"] for o in w["objects"]}
    for sid, s in w["slots"].items():
        assert s["occupied_by"] is None or s["occupied_by"] in ids, (sid, s)
        if s["occupied_by"]:
            assert next(o for o in w["objects"] if o["id"] == s["occupied_by"])["slot_id"] == sid


def test_bad_fit_has_no_yaw():
    """조각 모양과 안 맞는 마스크 (네모 덩어리) → 각도를 모름 → posture 도 None (집지 않음)."""
    blob = np.zeros((SIZE[1], SIZE[0]), bool)
    blob[150:330, 200:440] = True
    r = build([("soma_l_0", 0.9, blob)])
    obj = r.world["objects"][0]
    assert obj["yaw_deg"] is None
    assert r.posture(obj) is None


# ---- 믿을 수 없는 상태 → valid=False ----
def test_no_calibration_is_invalid_and_robots_unknown():
    r = build([("soma_z_0", 0.9, piece_mask("soma_z", 0.0, (135.0, 365.0)))], H=None)
    w = r.world
    assert w["valid"] is False
    assert w["objects"] == []
    assert set(w["slots"]) == {"S1", "S2", "S4", "H1"}
    assert all(r["state"] == "DISCONNECTED" and not r["calibrated"] for r in w["robots"].values())
    assert set(w["robots"]) == {"follower_1", "follower_2"}
    assert any("보정" in n for n in r.notes)


def test_no_frame_is_invalid():
    r = vw.build_world_state(None, H=H, slots=SLOTS, segment=fake_segment([]))
    assert r.world["valid"] is False
    WorldState.from_dict(r.world)


def test_image_size_mismatch_is_invalid():
    r = build([], image_size=(1280, 720))
    assert r.world["valid"] is False


def test_moving_robot_frame_is_invalid_but_still_seen():
    z = piece_mask("soma_z", 0.0, (135.0, 365.0))
    r = build([("soma_z_0", 0.9, z)], moving=True)
    assert r.world["valid"] is False
    assert [o["id"] for o in r.world["objects"]] == ["soma_z_0"]


def test_segmenter_error_is_invalid_not_crash():
    def broken(rgb):
        raise RuntimeError("GPU 없음")

    r = vw.build_world_state(RGB, H=H, slots=SLOTS, segment=broken)
    assert r.world["valid"] is False
    assert any("GPU 없음" in n for n in r.notes)


def test_passed_robot_hand_estop_values():
    robots = {
        "follower_1": {"state": "IDLE", "calibrated": True, "holding": None},
        "follower_2": {"state": "HOLD", "calibrated": True, "holding": "soma_t_0"},
    }
    hand = {"pose_mm": [300.0, 120.0, 80.0], "still": True, "zone": "robot"}
    r = build([], robots=robots, hands=[hand], estop=True, scene_id="frame_000007")
    w = r.world
    assert w["robots"] == robots
    assert w["hands"] == [hand]
    assert w["safety"] == {"estop": True, "human_in_zone": True}
    assert w["scene_id"] == "frame_000007"
    assert w["timestamp"] == 1764800000.0


# ---- 칸 상태 3프레임 규칙 ----
def test_slot_filter_needs_three_same_frames():
    f = vw.SlotFilter(3)
    assert f.update({"S1": "soma_z_0"}) == {"S1": "soma_z_0"}  # 처음은 바로
    assert f.update({"S1": None}) == {"S1": "soma_z_0"}  # 손이 가림 1
    assert f.update({"S1": "soma_z_0"}) == {"S1": "soma_z_0"}  # 다시 보임 → 셈 처음부터
    assert f.update({"S1": None}) == {"S1": "soma_z_0"}
    assert f.update({"S1": None}) == {"S1": "soma_z_0"}
    assert f.update({"S1": None}) == {"S1": None}  # 3번 연속 → 바뀜


def test_slot_filter_in_world_state():
    z = piece_mask("soma_z", 0.0, (135.0, 365.0))
    f = vw.SlotFilter(3)
    first = build([("soma_z_0", 0.9, z)], slot_filter=f)
    assert first.world["slots"]["S1"]["occupied_by"] == "soma_z_0"
    assert first.world["valid"] is True
    gone = build([], slot_filter=f)  # 한 프레임 안 보임 → 칸은 그대로, 바뀌는 중이라 못 믿음 (C4)
    assert gone.world["slots"]["S1"]["occupied_by"] == "soma_z_0"
    assert gone.world["valid"] is False
    bad = build([], slot_filter=f, H=None)  # 못 믿는 사진은 세지 않음
    assert bad.world["slots"]["S1"]["occupied_by"] == "soma_z_0"
    assert build([], slot_filter=f).world["valid"] is False
    last = build([], slot_filter=f)
    assert last.world["slots"]["S1"]["occupied_by"] is None
    assert last.world["valid"] is True


def test_moved_piece_is_invalid_until_slot_settles():
    """S1 → S2 로 옮긴 직후: 위치는 S2 인데 칸은 아직 S1 → 확정될 때까지 valid=False (C1)."""
    a = piece_mask("soma_z", 0.0, (135.0, 365.0))
    b = piece_mask("soma_z", 0.0, (215.0, 365.0))
    f = vw.SlotFilter(3)
    assert build([("soma_z_0", 0.9, a)], slot_filter=f).world["valid"] is True
    seen = [build([("soma_z_0", 0.9, b)], slot_filter=f).world for _ in range(3)]
    assert [w["valid"] for w in seen] == [False, False, True]
    for w in seen:
        assert_consistent(w)
    assert seen[-1]["objects"][0]["slot_id"] == "S2"
    assert seen[-1]["slots"]["S1"]["occupied_by"] is None


@pytest.mark.slow
def test_move_then_other_piece_enters_source_slot():
    """A 가 S1 → S2, 셋째 프레임에 B 가 S1 에 들어옴 → valid=True 인 사진은 늘 서로 맞다."""
    a1 = piece_mask("soma_z", 0.0, (135.0, 365.0))
    a2 = piece_mask("soma_z", 0.0, (215.0, 365.0))
    b1 = piece_mask("soma_t", 0.0, (135.0, 365.0))
    f = vw.SlotFilter(3)
    build([("soma_z_0", 0.9, a1)], slot_filter=f)
    frames = [[("soma_z_0", 0.9, a2)]] * 2 + [[("soma_z_0", 0.9, a2), ("soma_t_0", 0.9, b1)]] * 4
    worlds = [build(d, slot_filter=f).world for d in frames]
    for w in worlds:
        assert_consistent(w)
    assert worlds[-1]["valid"] is True
    assert worlds[-1]["slots"]["S1"]["occupied_by"] == "soma_t_0"
    assert worlds[-1]["slots"]["S2"]["occupied_by"] == "soma_z_0"


def test_arm_state_moving_is_invalid_and_not_counted():
    z = piece_mask("soma_z", 0.0, (135.0, 365.0))
    robots = {
        "follower_1": {"state": "MOVING", "calibrated": True, "holding": None},
        "follower_2": {"state": "IDLE", "calibrated": True, "holding": None},
    }
    f = vw.SlotFilter(3)
    build([("soma_z_0", 0.9, z)], slot_filter=f)
    for _ in range(3):  # 움직이는 중 사진은 칸 필터에 세지 않는다
        r = build([], slot_filter=f, robots=robots)
        assert r.world["valid"] is False
        assert r.world["slots"]["S1"]["occupied_by"] == "soma_z_0"
    assert any("follower_1" in n for n in r.notes)


@pytest.mark.parametrize(
    "bad_h", [np.zeros((3, 3)), np.eye(3), [[1, 2], [3, 4]], np.full((3, 3), np.nan)]
)
def test_unusable_homography_is_invalid_not_crash(bad_h):
    z = piece_mask("soma_z", 0.0, (135.0, 365.0))
    r = build([("soma_z_0", 0.9, z)], H=bad_h)
    assert r.world["valid"] is False
    assert r.world["objects"] == []
    assert any("H" in n for n in r.notes)


# ---- 보정 파일 확인 ----
OLD_1130 = {  # main 의 config/camera_calibration.yaml (11/30, 0번 마커 원점 · y 사용자 쪽)
    "markers": {"centers_mm": {0: [0.0, 0.0], 1: [530.0, 0.0], 2: [530.0, 380.0], 3: [0.0, 380.0]}},
    "cameras": {"front": {"H": np.eye(3).tolist(), "image_size": [640, 480]}},
}
D16_1203 = {  # PR #141 의 12/03 좌표 보정
    "markers": {
        "centers_mm": {0: [555.0, 395.0], 1: [25.0, 395.0], 2: [25.0, 25.0], 3: [555.0, 25.0]}
    },
    "cameras": {"front": {"H": H.tolist(), "image_size": [640, 480], "source": "팀", "date": "x"}},
}


def test_old_frame_calibration_is_refused():
    assert "마커 0" in vw.calibration_problem(OLD_1130)
    h, size, why = vw.load_top_h(OLD_1130)
    assert h is None and size is None and "PR #141" in why


def test_d16_calibration_is_used():
    assert vw.calibration_problem(D16_1203) is None
    h, size, why = vw.load_top_h(D16_1203)
    assert np.allclose(h, H) and size == (640, 480) and "팀" in why


def test_local_pc_calibration_is_refused():
    """'이 PC' 값은 어느 좌표로 맞췄는지 몰라 팀 마커가 12/03 이어도 받지 않는다 (F1)."""
    cfg = {
        "markers": D16_1203["markers"],
        "cameras": {"front": {"H": H.tolist(), "source": "이 PC"}},
    }
    assert "이 PC" in vw.calibration_problem(cfg)
    h, _, why = vw.load_top_h(cfg)
    assert h is None and "reset_local" in why


def test_missing_top_camera():
    cfg = {"markers": D16_1203["markers"], "cameras": {"side": {"H": H.tolist()}}}
    assert "front" in vw.calibration_problem(cfg)
    assert vw.calibration_problem({}) is not None


def test_yaml_string_marker_keys():
    cfg = {
        "markers": {
            "centers_mm": {str(k): v for k, v in D16_1203["markers"]["centers_mm"].items()}
        },
        "cameras": D16_1203["cameras"],
    }
    assert vw.calibration_problem(cfg) is None


def test_slot_dataclass_accepted():
    from app.core.types import Slot

    s = Slot("S9", "storage", (300.0, 300.0, 0.0), (50.0, 50.0), "x")
    r = build([], slots=[s])
    assert r.world["slots"]["S9"]["occupied_by"] is None  # 들어온 값이 아니라 본 것으로 채움
