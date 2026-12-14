# ruff: noqa: F811, F401  (test_assembly 의 fixture 를 가져다 쓴다)
"""조각이 기본 자세라고 믿는다 · 방향을 모르면 사진을 더 본다 (결정 10). 팔 · 카메라는 가짜."""

import time

import numpy as np
import pytest
from test_assembly import Skills, flow, settle, two, world, ws
from test_brain_v2 import clock, hub
from test_pick_place_skill import PICK, piece, skill
from test_pick_place_skill import world as table
from test_vision_world_state import CAM, CUBE, SIZE, build, piece_mask

from app.core import grasp_config
from app.core.config_v2 import load
from app.core.types import SkillResult
from app.skills import pick_place as pk
from app.skills.grasp import SHAPES
from app.vision import soma_pose as sp
from app.vision.wrist_ref import canonical_index

AT = (150.0, 330.0)
CAM_Z = float(CAM.center()[2])
V, U = np.mgrid[0 : SIZE[1], 0 : SIZE[0]]
RAY = np.stack([U, V, np.ones_like(U)], -1) @ np.linalg.inv(CAM.K).T @ CAM.R


def depth(*tops):
    """매트 깊이 사진에 (마스크, 높이 mm) 를 얹은 것."""
    d = -CAM_Z / RAY[..., 2]
    for mask, z in tops:
        d = np.where(mask, d * (1 - z / CAM_Z), d)
    return np.round(d).astype(np.uint16)


def fit(index, iou, layers):
    return sp.PieceFit("soma_t", index, ((0, 0, 0),), 0.0, (0, 0, layers * 12.5), layers, iou, 1.0)


# ---------------- 자세 고르기 ----------------
LOW = fit(0, 0.70, 1)
FLAT, TALL, FLIP = fit(0, 0.80, 1), fit(1, 0.90, 2), fit(2, 0.88, 1)


@pytest.mark.parametrize(
    ("fits", "height", "want"),
    [
        ([FLAT, TALL], None, FLAT),  # 윤곽 점수가 비슷하면 기본 자세
        ([FLAT, TALL], 26.0, FLAT),
        ([FLAT, TALL], 37.0, FLAT),  # 분명히 높지 않음
        ([FLAT, TALL], 38.0, TALL),
        ([LOW, TALL], None, TALL),  # 깊이가 없고 윤곽이 분명히 다름
        ([LOW, TALL], 26.0, LOW),  # 높지 않으니 높은 자세가 아니다
        ([FLAT, FLIP], 26.0, FLAT),
        ([LOW, FLIP, TALL], 26.0, FLIP),  # 높이가 같고 윤곽이 분명히 다름
        ([FLAT, FLIP], 60.0, FLAT),  # 더 높은 자세가 없는 조각
        ([TALL, FLIP], 26.0, FLIP),  # 기본 자세를 못 맞췄으면 예전대로
    ],
)
def test_choose_flat(fits, height, want):
    assert sp.choose_flat(fits, 0, height, CUBE) is want


# ---------------- 깊이로 높이 재기 ----------------
def test_height_is_measured_against_the_mat_around_the_piece():
    m = piece_mask("soma_t", 0.0, AT)
    assert sp.mat_height_mm(depth((m, 25)), m, m, CAM_Z) == pytest.approx(25, abs=2)
    assert sp.mat_height_mm(depth((m, 50)), m, m, CAM_Z) == pytest.approx(50, abs=2)


@pytest.mark.parametrize("side", ["right", "left", "up", "down"])
def test_a_neighbour_or_an_arm_beside_the_piece_is_not_taken_for_the_mat(side):
    m = piece_mask("soma_t", 0.0, AT)
    near = piece_mask("soma_p", 0.0, (AT[0] + 70, AT[1]), layers=2)
    arm = np.zeros_like(m)
    ys, xs = np.nonzero(m)
    arm[  # 모델이 못 본 큰 것 (로봇팔)
        {
            "right": np.s_[:, xs.max() + 12 :],
            "left": np.s_[:, : xs.min() - 12],
            "up": np.s_[: ys.min() - 12],
            "down": np.s_[ys.max() + 12 :],
        }[side]
    ] = True
    d = depth((near, 50), (arm & ~m, 120), (m, 25))
    assert sp.mat_height_mm(d, m, m | near, CAM_Z) == pytest.approx(25, abs=2)


def test_unknown_height():
    m = piece_mask("soma_t", 0.0, AT)
    d = depth((m, 25))
    assert sp.mat_height_mm(None, m, m, CAM_Z) is None
    assert sp.mat_height_mm(d[::2, ::2], m, m, CAM_Z) is None  # 사진과 크기가 다름
    assert sp.mat_height_mm(np.zeros_like(d), m, m, CAM_Z) is None
    assert sp.mat_height_mm(np.where(m, d, 0), m, m, CAM_Z) is None  # 둘레 깊이가 없음
    assert sp.mat_height_mm(d, m, np.ones_like(m), CAM_Z) is None  # 둘레가 모두 다른 조각
    rough = np.random.default_rng(1).integers(500, 700, d.shape)
    assert sp.mat_height_mm(rough, m, m, CAM_Z) is None  # 둘레가 평면이 아님


# ---------------- 사진 → World State ----------------
def standing_like_flat():
    """윤곽만 보면 세운 자세가 더 잘 맞게 흔든 누운 조각을 찾는다 (실제 분할의 흔들림 흉내)."""
    import cv2

    idx = canonical_index("soma_t")
    for yaw in range(0, 360, 15):
        for k in (2, 3, 4):
            m = piece_mask("soma_t", yaw, AT).astype(np.uint8)
            for op in (cv2.dilate, cv2.erode):
                got = op(m, np.ones((2 * k + 1,) * 2, np.uint8)).astype(bool)
                fits = sp.fit_piece_image(got, "soma_t", CAM, CUBE)
                if fits[0].posture != idx and fits[0].layers > 1:
                    return got
    raise AssertionError("흔든 윤곽이 모두 기본 자세로 맞음")


def test_a_flat_piece_is_not_refused_because_the_outline_looked_tall():
    m = standing_like_flat()

    def height_ok(**kw):
        obj = build([("soma_t_0", 0.9, m)], **kw).world["objects"][0]
        return abs(obj["pose_mm"][2] - CUBE / 2) <= pk.HEIGHT_TOL_MM

    assert height_ok()  # 깊이 없이도
    assert height_ok(depth_mm=depth((m, 25)))
    assert not height_ok(trust_flat=False)  # 예전: 세워진 것으로 보고 거절


def test_a_piece_the_depth_shows_tall_is_still_refused():
    m = piece_mask("soma_t", 0.0, AT, layers=2)
    r = build([("soma_t_0", 0.9, m)], depth_mm=depth((m, 50)))
    obj = r.world["objects"][0]
    assert obj["pose_mm"][2] > CUBE / 2 + pk.HEIGHT_TOL_MM
    assert r.fits["soma_t_0"].posture != canonical_index("soma_t")


@pytest.mark.parametrize("over", [True, False])
def test_a_piece_higher_than_any_posture_has_no_direction(monkeypatch, over):
    """다른 조각 위에 얹힌 조각은 자리도 높이도 어느 자세와 안 맞는다 → 각도 모름 (R20-F7)."""
    m = piece_mask("soma_t", 0.0, AT)
    top = max(f.height_mm for f in sp.fit_piece_image(m, "soma_t", CAM, CUBE))
    z = top + (CUBE if over else 0.0)
    monkeypatch.setattr(sp, "mat_height_mm", lambda *_a, **_k: z)
    r = build([("soma_t_0", 0.9, m)], depth_mm=depth((m, z)))
    assert (r.world["objects"][0]["yaw_deg"] is None) is over
    assert ("soma_t_0" in r.fits) is not over
    off = build([("soma_t_0", 0.9, m)], depth_mm=depth((m, z)), trust_flat=False)
    assert off.world["objects"][0]["yaw_deg"] is not None  # 설정을 끄면 예전 그대로


def test_only_the_depth_tells_this_standing_piece_from_a_flat_one():
    import cv2

    tall = sp.resting_postures(SHAPES["soma_t"])[1]
    m = sp.render_mask(CAM, tall.cells, 135.0, AT, CUBE, (SIZE[1], SIZE[0])).astype(np.uint8)
    m = cv2.dilate(m, np.ones((5, 5), np.uint8)).astype(bool)  # 분할이 2픽셀 크게 나온 세운 T
    got = [("soma_t_0", 0.9, m)]
    assert build(got).fits["soma_t_0"].layers == 1
    r = build(got, depth_mm=depth((m, 50)))
    assert r.fits["soma_t_0"].layers > 1


def test_setting_turns_it_off(monkeypatch):
    m = standing_like_flat()
    monkeypatch.setattr(grasp_config, "load", lambda: grasp_config.GraspConfig(trust_flat=False))
    assert build([("soma_t_0", 0.9, m)]).world["objects"][0]["pose_mm"][2] > CUBE / 2
    with pytest.raises(ValueError, match="trust_flat"):
        grasp_config.from_dict({"trust_flat": 1})


def test_the_app_passes_the_depth_of_the_same_photo(monkeypatch):
    """build_world 가 위 카메라 깊이를 그 화면 것으로 넘긴다."""
    from types import SimpleNamespace

    from app.ui.v2 import runtime
    from app.vision import world_state as vw

    seen = []
    real = vw.build_world_state
    H = np.linalg.inv(CAM.K @ np.c_[CAM.R[:, 0], CAM.R[:, 1], CAM.t])
    monkeypatch.setattr(vw, "load_top_h", lambda cfg=None: (H / H[2, 2], SIZE, "시험"))
    monkeypatch.setattr(vw, "default_segmenter", lambda confidence=0.5: lambda rgb: [])
    monkeypatch.setattr(
        vw, "build_world_state", lambda *a, **k: seen.append(k["depth_mm"]) or real(*a, **k)
    )
    rgb, d, at = np.zeros((SIZE[1], SIZE[0], 3), np.uint8), depth(), [time.time()]
    cam = object()
    hub = SimpleNamespace(
        frame=lambda slot: (rgb, d), frame_time=lambda slot: at[0], cam=lambda slot: cam,
        arm=lambda slot: None, joints=lambda slot: None, teleop={}, arms={},
        follower_ids=lambda: [], busy=lambda: False, estop=False, busy_arms=lambda: set(),
    )  # fmt: skip
    loop = runtime.build_world(load(), hub, mock=False)(SimpleNamespace(log=None, hands=[]))
    loop.step()
    assert len(seen) == 1 and seen[0] is d
    loop.build(rgb, timestamp=at[0] - 1.0, slot_filter=None)
    assert seen.pop() is None  # 다른 때의 화면에는 이 깊이를 쓰지 않는다
    at[0] = time.time() + 0.01  # 깊이가 없는 카메라
    hub.frame = lambda slot: (rgb, None)
    loop.step()
    assert len(seen) == 2 and seen[1] is None


# ---------------- 조립: 방향을 모르면 사진을 더 본다 ----------------
REFUSED = ("FAILED", "GRASP_FAILED", {"stage": "plan", "piece_pose_refused": True})


def begin(two, *pieces, **rules):
    sk, w = Skills(), ws(*pieces)
    w["objects"][0]["yaw_deg"] = None
    sk.pick = lambda arm, o: REFUSED if o.yaw_deg is None else "SUCCESS"
    a = flow(two, sk, lambda: w)
    a.rules = grasp_config.GraspConfig(**rules)
    a.start()
    return a, sk, w


def photo(a, two, w):
    w["timestamp"] += 1.0
    said = a.tick(True, set())
    return (said or []) + (settle(a, two) or [])


def test_waits_for_a_photo_that_shows_the_direction(two):
    a, sk, w = begin(two, ("soma_t", "S1"))
    for _ in range(5):  # 같은 사진은 여러 번 봐도 한 장
        assert a.tick(True, set()) == []
    photo(a, two, w)
    assert sk.calls == []
    w["objects"][0]["yaw_deg"] = 0.0
    photo(a, two, w)
    assert len(sk.calls) == 1 and a.holding["follower_1"][0] == "soma_t"
    assert a.looks == {}


def test_gives_up_after_three_more_photos(two):
    a, sk, w = begin(two, ("soma_t", "S1"))
    a.tick(True, set())
    said = []
    for n in range(1, 4):
        assert sk.calls == [], n
        said += photo(a, two, w)
    assert len(sk.calls) == 1
    said += photo(a, two, w)
    assert len(sk.calls) == 1 and any("못 집어요" in s for s in said)
    a.start()  # 사람이 다시 시작하면 처음부터 센다
    assert a.looks == {}


def test_another_piece_goes_first_meanwhile(two):
    a, sk, w = begin(two, ("soma_t", "S1"), ("soma_p", "S2"))
    a.tick(True, set())
    settle(a, two)
    assert a.holding["follower_1"][0] == "soma_p"


def test_turned_off_it_is_refused_at_once(two):
    a, sk, w = begin(two, ("soma_t", "S1"), trust_flat=False)
    a.tick(True, set())
    settle(a, two)
    assert len(sk.calls) == 1


# ---------------- 말로 시킨 일: 방향을 모르면 사진을 더 본다 ----------------
def test_the_skill_says_the_direction_is_unknown():
    r = skill().execute(PICK, table(objs=[piece(yaw=None)]))
    assert r.failure_code == "GRASP_FAILED" and r.observations["pose_unknown"] is True


def tidy(tmp_path, results, change=None):
    """ "T 조각 줘" 를 시키고 단계마다 results 를 차례로 돌려준다 → (한 말, 부른 작업대들)."""
    from tests.test_ready_unfold import GIVE, SkillWorld, brain, connect, finish, hear
    from tests.test_standby_v2 import INSIDE_1, Clock, make_hub

    said, seen, left = [], [], list(results)
    w, h, t = SkillWorld(), make_hub(tmp_path, joints=INSIDE_1), Clock()

    def run_steps(steps, now, arms, cancelled):
        seen.append(now)
        obs = left.pop(0) if len(left) > 1 else left[0]
        if change is not None:
            change(w)
        bad = obs is not None
        return [
            SkillResult(
                "FAILED" if bad else "SUCCESS", "GRASP_FAILED" if bad else None, obs or {}, 0.0, 1.0
            )
        ]

    w.run_steps = run_steps
    try:
        b = brain(h, t, said, w)
        connect(b)
        hear(b, t, GIVE)
        finish(b, h)
    finally:
        h.close()
    return said, seen


UNSEEN = {"stage": "precondition", "pose_unknown": True}


def test_told_job_looks_again_and_goes_on(tmp_path):
    said, seen = tidy(tmp_path, [UNSEEN, UNSEEN, None])
    assert len(seen) == 3 and said[-1] == "다 했어요."


def test_told_job_stops_after_three_more_looks(tmp_path):
    said, seen = tidy(tmp_path, [UNSEEN])
    assert len(seen) == 4 and "다 했어요." not in said


def test_told_job_does_not_repeat_after_the_arm_moved(tmp_path):
    _, seen = tidy(tmp_path, [{"stage": "run", "pose_unknown": True}])
    assert len(seen) == 1


def test_told_job_stops_when_the_piece_moved_meanwhile(tmp_path):
    def change(w):
        w.ws["objects"] = [dict(w.ws["objects"][0], pose_mm=[60.0, 330.0, 12.5], slot_id="S1")]

    said, seen = tidy(tmp_path, [UNSEEN], change)
    assert len(seen) == 1 and "다시 보는 사이 조각 자리가 바뀌어" in said[-1]


def test_told_job_is_refused_at_once_when_turned_off(tmp_path, monkeypatch):
    monkeypatch.setattr(grasp_config, "load", lambda: grasp_config.GraspConfig(trust_flat=False))
    assert len(tidy(tmp_path, [UNSEEN])[1]) == 1


# ---------------- 다시 보기와 펴기가 겹칠 때 (R20-F8 · F9 · F10) ----------------
def _job(answers, stop=None):
    """_unfold_first 만 돌린다 → (결과, 본 작업대, 편 때 쓴 작업대). answers: 단계 결과를 차례로."""
    from types import SimpleNamespace

    from app.core import brain as br

    worlds = [{"n": k, "valid": True, "objects": []} for k in range(20)]
    left, used, unfolded = list(answers), [], []

    def res(a):
        if a == "ok":
            return SkillResult("SUCCESS", None, {}, 0.0, 1.0)
        obs = dict(UNSEEN) if a == "unseen" else {"stage": "plan", "folded": True}
        code = "GRASP_FAILED" if a == "unseen" else "OUT_OF_REACH"
        return SkillResult("FAILED", code, obs, 0.0, 1.0)

    def run_steps(steps, now, arms, cancelled):
        used.append(now["n"])
        out = []
        for _ in steps:
            out.append(res(left.pop(0)))
            if out[-1].status != "SUCCESS":
                break
        return out

    fresh = iter(worlds[1:])
    cancel = {"on": False}

    def fresh_world(cancelled):
        if stop:
            cancel["on"] = True
            return None
        return next(fresh)

    me = SimpleNamespace(
        _fresh_world=fresh_world,
        _look_again=lambda r: r.failure_code == "GRASP_FAILED",
        _recheck_after_unfold=lambda p, i, *_a: [{"k": j} for j in range(2 - i)],
        _unfold_targets=lambda r, arms: ["follower_1"] if r.observations.get("folded") else [],
        _unfold=lambda targets, arms, before, cancelled: unfolded.append(before["n"]),
    )
    work = br.Brain._unfold_first(me, [{"k": 0}, {"k": 1}], worlds[0], run_steps, {"plan": {}})
    return work(lambda: cancel["on"], {}), used, unfolded


def test_unfolding_after_another_look_uses_the_newest_table():
    out, used, unfolded = _job(["unseen", "folded", "ok", "ok"])
    assert [r.status for r in out] == ["SUCCESS", "SUCCESS"]
    assert unfolded == [1] and used == [0, 1, 2]  # 예전: 처음 작업대(0)로 길을 봤다


def test_each_step_may_look_again_three_times():
    out, _, _ = _job(["unseen"] * 3 + ["ok"] + ["unseen"] * 3 + ["ok"])
    assert [r.status for r in out] == ["SUCCESS", "SUCCESS"]
    assert _job(["unseen"] * 4)[0][0].failure_code == "GRASP_FAILED"


def test_a_stop_while_looking_again_ends_as_a_stop():
    out, _, _ = _job(["unseen"], stop=True)
    assert out[0].status == "HOLD" and out[0].failure_code == "ESTOP"
