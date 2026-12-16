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
    r = build([("soma_v_0", 0.8, a), ("soma_v_0", 0.9, b), ("soma_p_0", 0.45, c)])
    objs = {o["id"]: o for o in r.world["objects"]}
    assert set(objs) == {"soma_v_0", "soma_v_1"}  # 자리 순 (x 작은 쪽이 _0)
    assert objs["soma_v_0"]["slot_id"] == "S1"
    assert objs["soma_v_1"]["slot_id"] == "S2"
    assert any("soma_p_0" in n and "0.45" in n for n in r.notes)


@pytest.mark.parametrize(("raw_id", "score"), [("soma_z_0", 0.45), ("cup_0", 0.9)])
def test_dropped_detection_in_slot_makes_frame_invalid(raw_id, score):
    """점수 0.5 미만 · 모르는 종류를 빼면 찬 칸이 빈칸으로 보인다 → valid=False, 필터도 안 셈."""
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
        assert o["slot_id"] == vw.slot_of(o["pose_mm"], w["slots"]), o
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


# ---- 애매한 검출 (점수 0.5~0.6): 남은 조각 · 모양으로 확정, 안 되면 그 칸만 모름 (결정 8) ----
S1, S2, S4 = (135.0, 365.0), (215.0, 365.0), (215.0, 285.0)


def det(cls, score, xy, yaw=0.0, shape=None):
    return (f"{cls}_0", score, piece_mask(shape or cls, yaw, xy))


def by_id(r):
    return {o["id"]: o for o in r.world["objects"]}


def test_vague_piece_that_is_left_and_fits_is_confirmed():
    """확실한 조각들 + 애매한 둘 (서로 다른 남은 조각) → 둘 다 확정, 화면도 그대로 쓴다."""
    r = build([det("soma_t", 0.9, S4), det("soma_z", 0.55, S1), det("soma_l", 0.5, S2)])
    objs = by_id(r)
    assert r.world["valid"] is True and r.unsure == 0 and r.unknown == set() and r.ask == {}
    assert {k: o["slot_id"] for k, o in objs.items()} == {
        "soma_t_0": "S4",
        "soma_z_0": "S1",
        "soma_l_0": "S2",
    }
    assert objs["soma_z_0"]["confidence"] == vw.MIN_CONFIDENCE  # Gate 가 "보임" 으로 읽게
    assert objs["soma_z_0"]["yaw_deg"] is not None
    assert any("soma_z_0" in n and "0.55" in n and "확정" in n for n in r.notes)
    assert_consistent(r.world)


def blob_at(xy, half=40):
    """칸 가운데를 덮는 네모 덩어리 (손 · 그림자처럼 조각 모양이 아닌 것)."""
    px = np.linalg.inv(H) @ np.array([*xy, 1.0])
    u, v = (px[:2] / px[2]).astype(int)
    m = np.zeros((SIZE[1], SIZE[0]), bool)
    m[v - 4 : v + 4, u - half : u + half] = True
    return m


@pytest.mark.parametrize(
    "dets",
    [
        [det("soma_z", 0.9, S4), det("soma_z", 0.55, S1)],  # 확실한 Z 가 이미 다른 칸에 있음
        [det("soma_z", 0.55, S1), det("soma_p", 0.52, S1, shape="soma_z")],  # 한 자리에 두 이름
        [("soma_l_0", 0.55, blob_at(S1))],  # 모양이 안 맞음
    ],
    ids=["already-seen", "two-names", "bad-shape"],
)
def test_vague_detection_closes_only_its_slot(dets):
    t = det("soma_t", 0.9, S2)
    r = build([t, *dets])
    w = r.world
    assert w["valid"] is True
    assert w["slots"]["S1"]["occupied_by"] == vw.UNKNOWN_OBJECT  # 빈칸이 아님 → 놓지 않는다
    assert w["slots"]["S2"]["occupied_by"] == "soma_t_0"
    assert w["slots"]["H1"]["occupied_by"] is None
    assert all(o["slot_id"] != "S1" for o in w["objects"])
    assert r.unsure == len([d for d in dets if d[1] < 0.6])  # 확정 못 한 것은 계속 센다
    assert "S1" in r.unknown


def test_impossible_name_does_not_block_the_left_piece():
    """한 자리에 Z 0.55 · P 0.52 인데 P 는 이미 다른 칸에 있다 → 남은 조각 Z 로 확정."""
    dets = [
        ("soma_p_0", 0.9, piece_mask("soma_p", 0.0, S4, layers=2)),
        det("soma_z", 0.55, S1),
        det("soma_p", 0.52, S1, shape="soma_z"),
    ]
    r = build(dets)
    assert by_id(r)["soma_z_0"]["slot_id"] == "S1"
    assert r.unsure == 1 and r.world["slots"]["S1"]["occupied_by"] == "soma_z_0"


def test_vague_ghost_on_a_certain_piece_leaves_the_slot_alone():
    r = build([det("soma_z", 0.9, S1), det("soma_p", 0.55, S1, shape="soma_z")])
    assert r.world["slots"]["S1"]["occupied_by"] == "soma_z_0"
    assert by_id(r)["soma_z_0"]["yaw_deg"] is not None and r.unsure == 1


def test_unknown_slot_keeps_the_name_of_the_piece_that_was_there():
    """칸의 Z 가 흐려지거나 다른 이름으로 읽혀도 '사라짐' 이 아니다 (다른 곳에 보이면 지움)."""
    blur = [det("soma_z", 0.55, S1), det("soma_p", 0.52, S1, shape="soma_z")]
    wrong = [det("soma_t", 0.9, S4), det("soma_t", 0.55, S1, shape="soma_z")]
    for dets in (blur, wrong):
        f = vw.SlotFilter(3)
        build([det("soma_t", 0.9, S4), det("soma_z", 0.9, S1)], slot_filter=f)
        for _ in range(4):
            r = build(dets, slot_filter=f)
            assert r.world["slots"]["S1"]["occupied_by"] == "soma_z_0"
    f = vw.SlotFilter(3)
    build([det("soma_z", 0.9, S1)], slot_filter=f)
    r = build([det("soma_z", 0.9, S4), det("soma_z", 0.55, S1)], slot_filter=f)
    assert r.world["slots"]["S1"]["occupied_by"] == vw.UNKNOWN_OBJECT


def test_unknown_slot_opens_only_after_three_clear_frames_in_a_row():
    """한 화면에서 안 잡혔다고 빈칸이 되지 않는다. 그동안 다른 칸은 쓸 수 있다 (Codex F1)."""
    from app.core.world_loop import _restart_chain

    t = det("soma_t", 0.9, S4)
    ghost = [t, det("soma_t", 0.55, S1)]
    f = vw.SlotFilter(3)
    build([t], slot_filter=f)

    def s1(dets, **kw):
        r = build(dets, slot_filter=f, **kw)
        assert r.world["valid"] is not bool(kw)
        return r.world["slots"]["S1"]["occupied_by"]

    U = vw.UNKNOWN_OBJECT
    broken = (ghost, [t], [t], ghost, [t], [t])  # 이어지지 않으면 다시 센다
    assert [s1(d) for d in broken] == [U] * 6
    assert s1([t], moving=True) == U  # 못 믿는 화면은 세지 않는다
    f = _restart_chain(f)  # 화면이 끊겨도 닫힌 채로, 처음부터 센다 (world_loop)
    assert [s1([t]) for _ in range(4)] == [U, U, None, None]


def test_unknown_frame_breaks_a_run_of_empty_frames():
    f = vw.SlotFilter(3)
    z, t = det("soma_z", 0.9, S1), det("soma_t", 0.9, S4)
    build([z, t], slot_filter=f)
    seen = [
        build(d, slot_filter=f).world["slots"]["S1"]["occupied_by"]
        for d in ([t], [t], [t, det("soma_t", 0.55, S1)], [t], [t], [t])
    ]
    assert seen == ["soma_z_0"] * 5 + [None]


def test_used_watch_does_not_count_unknown_slots_as_pieces():
    """모르는 칸 때문에 '사람이 가져간 조각' 이 생기지 않는다 (흐려진 조각 · 모르는 물건)."""
    from app.core.used_watch import UsedWatch

    f, watch, t = vw.SlotFilter(3), UsedWatch(), 1000.0
    clear = [det("soma_z", 0.9, S1), det("soma_t", 0.9, S4)]
    blur = [
        det("soma_z", 0.55, S1),
        det("soma_p", 0.52, S1, shape="soma_z"),
        det("soma_t", 0.9, S4),
        det("soma_t", 0.55, S2),  # 확실한 T 가 있으니 정체 모를 물건
    ]
    wrong = [det("soma_t", 0.9, S4), det("soma_t", 0.55, S1, shape="soma_z")]  # Z 를 T 로 읽음
    for dets in [clear] + [blur] * 5 + [clear] * 5 + [wrong] * 5:
        t += 1.0
        w = build(dets, slot_filter=f, timestamp=t).world
        assert watch.update(w, hand_fresh=True) == []
    assert set(watch.watching()) == {"soma_z", "soma_t"}


# ---- 같은 조각이 둘로 보임 (결정 7) ----
def test_same_piece_twice_is_narrowed_by_score_and_shape():
    r = build([det("soma_v", 0.95, S2), det("soma_v", 0.62, S1)])
    assert {k: o["slot_id"] for k, o in by_id(r).items()} == {"soma_v_0": "S2"}
    assert r.ask == {} and r.unsure == 1 and r.world["valid"] is True
    assert r.world["slots"]["S1"]["occupied_by"] == vw.UNKNOWN_OBJECT


def test_similar_certain_pair_needs_asking_and_keeps_both():
    r = build([det("soma_v", 0.9, S2), det("soma_v", 0.88, S1)])
    assert set(by_id(r)) == {"soma_v_0", "soma_v_1"} and r.unsure == 0
    assert {(a["id"], a["slot_id"]) for a in r.ask["soma_v"]} == {
        ("soma_v_0", "S1"),
        ("soma_v_1", "S2"),
    }


def test_similar_vague_pair_needs_asking_and_confirms_neither():
    r = build([det("soma_v", 0.55, S2), det("soma_v", 0.54, S1), det("soma_t", 0.9, S4)])
    assert set(by_id(r)) == {"soma_t_0"} and r.unsure == 2
    assert {(a["id"], a["slot_id"]) for a in r.ask["soma_v"]} == {(None, "S1"), (None, "S2")}
    for sid in ("S1", "S2"):
        assert r.world["slots"][sid]["occupied_by"] == vw.UNKNOWN_OBJECT


def test_pair_judgment_does_not_flip_when_scores_wobble():
    """둘의 차이가 기준 근처에서 흔들려도 처음 판단을 지킨다. 뚜렷이 달라지면 바꾼다."""
    a, b, t = det("soma_v", 0.93, S2), det("soma_v", 0.9, S1), det("soma_t", 0.9, S4)

    def asks(f, scores):
        out = []
        for score in scores:
            r = build([a, (b[0], score, b[2]), t], slot_filter=f)
            out.append((bool(r.ask), r.world["valid"]))
        return out

    wobble = [0.76, 0.70, 0.75, 0.69, 0.77, 0.71]  # 점수 · 모양 차이 0.08 ~ 0.12
    f = vw.SlotFilter(3)
    assert asks(f, [0.9, *wobble]) == [(True, True)] * 7  # 묻기로 시작 → 묻기 그대로
    assert [q for q, _ in asks(f, [0.61, 0.7])] == [False, False]  # 뚜렷이 벌어지면 좁힌다
    f = vw.SlotFilter(3)
    assert asks(f, [0.65, *wobble]) == [(False, True)] * 7  # 좁힌 채로 그대로
    assert [q for q, _ in asks(f, [0.9, 0.75])] == [True, True]  # 비슷해지면 묻는다
    build([a, t], slot_filter=f)  # 하나만 보이면 잊고 처음 기준으로
    assert asks(f, [0.70])[0][0] is False


@pytest.mark.parametrize("off", [0.0, 35.0])  # 칸 가운데, 칸 경계 (25mm) 에서 10mm 밖
def test_vague_detection_in_the_slot_margin_closes_it_and_is_an_obstacle(off):
    """여유 안의 애매한 물건도 그 칸을 닫고, 집기가 모르는 물건으로 피한다 (#261 + #264)."""
    from app.skills import pick_place as pk

    at = (S1[0] - off, S1[1])
    w = build([det("soma_t", 0.9, S2), det("soma_z", 0.9, S4), det("soma_z", 0.55, at)]).world
    assert w["valid"] is True and w["slots"]["S1"]["occupied_by"] == vw.UNKNOWN_OBJECT
    assert pk.unknown_slots(w["slots"], {o["id"] for o in w["objects"]}) == ["S1"]


# ---- 가림 (12/16: 팔이 T 의 한 칸을 가려 -4° 를 -141° 로 읽음) ----
def cut_left(mask, part=0.3):
    """왼쪽 part 만큼을 가린 마스크 (팔이 조각 끝을 덮은 것처럼)."""
    out = mask.copy()
    cols = np.sort(np.nonzero(out)[1])
    out[:, : cols[int(len(cols) * part)] + 1] = False
    return out


def see(mask, f, **kw):
    return build([("soma_t_0", 0.9, mask)], slot_filter=f, **kw)


def test_covered_piece_keeps_the_pose_seen_before():
    whole = piece_mask("soma_t", 0.0, (215.0, 285.0))
    f = vw.SlotFilter()
    first = see(whole, f).world["objects"][0]
    r = see(cut_left(whole), f)
    obj = r.world["objects"][0]
    assert obj["yaw_deg"] == first["yaw_deg"]
    assert obj["pose_mm"] == first["pose_mm"]
    assert r.posture(obj) is not None
    assert any("앞서 잘 보인 값" in n for n in r.notes)


def test_covered_from_the_start_is_yaw_unknown():
    cut = cut_left(piece_mask("soma_t", 0.0, (215.0, 285.0)))
    f = vw.SlotFilter()
    r = see(cut, f)
    assert r.world["objects"][0]["yaw_deg"] is None
    assert f.sights == {}


def test_clear_view_of_a_moved_piece_replaces_the_memory():
    f = vw.SlotFilter()
    see(piece_mask("soma_t", 0.0, (215.0, 285.0)), f)
    moved = piece_mask("soma_t", 90.0, (215.0, 365.0))
    obj = see(moved, f).world["objects"][0]
    assert math.dist(obj["pose_mm"][:2], (215.0, 365.0)) < 4.0
    covered = see(cut_left(moved), f).world["objects"][0]
    assert covered["yaw_deg"] == obj["yaw_deg"]


def test_moved_while_covered_is_yaw_unknown_and_keeps_memory():
    f = vw.SlotFilter()
    see(piece_mask("soma_t", 0.0, (215.0, 285.0)), f)
    before = f.sights["soma_t"]
    r = see(cut_left(piece_mask("soma_t", 0.0, (215.0, 365.0))), f)
    assert r.world["objects"][0]["yaw_deg"] is None
    assert f.sights["soma_t"] is before


def test_moving_frame_is_not_remembered():
    f = vw.SlotFilter()
    see(piece_mask("soma_t", 0.0, (215.0, 285.0)), f, moving=True)
    assert f.sights == {}
