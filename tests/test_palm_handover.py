# ruff: noqa: F811, F401  (test_brain_v2 · test_assembly 의 fixture 를 가져다 쓴다)
"""손바닥 모델(박휘성 hand3_v2, #38 · #230)을 손 위 건네기에 잇는 곳.

손 정지는 MediaPipe 손 그대로 두고, 손바닥 모델은 놓을 자리(손바닥 부분 중심)와 손바닥이
위인지만 더한다 (app/vision/palm.py · runtime.hand_judge · assembly._band_hand).
팔은 가짜 Skill · mock 팔로만. 진짜 모델 시험은 models/hand3 에 파일이 있을 때만 돈다.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import numpy as np
import pytest
from test_assembly import LEFT_HAND, Skills, flow, settle, two, ws
from test_brain_v2 import hub, wait_until

from app.core import hand_zone as hz
from app.core.config_v2 import from_dict
from app.ui.v2 import runtime
from app.vision import palm

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "models" / "hand3" / "hand3_v2.xml"
CFG = from_dict(None)


def box(x0, y0, x1, y1, shape=(480, 640)) -> np.ndarray:
    m = np.zeros(shape, bool)
    m[y0:y1, x0:x1] = True
    return m


PALM_UP_HAND = palm.hands_from(
    [("left_palm", 0.9, box(100, 100, 200, 240)), ("palm_area", 0.8, box(120, 180, 180, 240))]
)


# ---------------------------------------------------------------- 손마다 정리 (palm.hands_from)
def test_palm_area_is_attached_to_the_palm_up_hand_it_overlaps():
    hand = box(100, 100, 200, 240)  # 손 전체 (가운데 150, 170)
    area = box(120, 180, 180, 240)  # 손바닥 부분 (가운데 149.5, 209.5)
    (h,) = palm.hands_from([("left_palm", 0.9, hand), ("palm_area", 0.8, area)])
    assert h["kind"] == "left_palm" and (h["u"], h["v"]) == (149.5, 169.5)
    assert h["palm"] == (149.5, 209.5)


def test_palm_area_on_a_hand_that_is_not_palm_up_is_not_used():
    hand = box(100, 100, 200, 240)
    (h,) = palm.hands_from([("hand_other", 0.9, hand), ("palm_area", 0.8, box(120, 180, 180, 240))])
    assert h["kind"] == "hand_other" and h["palm"] is None


def test_palm_area_without_an_owner_hand_is_dropped():
    hands = palm.hands_from(
        [("right_palm", 0.9, box(400, 100, 500, 240)), ("palm_area", 0.8, box(10, 10, 50, 50))]
    )
    assert len(hands) == 1 and hands[0]["palm"] is None


# ------------------------------------------------------------ MediaPipe 손에 붙이기 (palm.merge)
def test_merge_without_the_palm_model_returns_mediapipe_hands_unchanged():
    assert palm.merge([(10, 20)], None) == [(10, 20)]


def test_merge_attaches_the_palm_of_the_same_hand():
    ph = palm.hands_from(
        [("left_palm", 0.9, box(100, 100, 200, 240)), ("palm_area", 0.8, box(120, 180, 180, 240))]
    )
    out = palm.merge([(150, 160), (500, 400)], ph)
    assert out[0] == {
        "u": 150.0,
        "v": 160.0,
        "palm": (149.5, 209.5),
        "palm_down": False,
        "palm_unknown": False,
    }
    # 손바닥 모델이 못 본 손 — 손바닥 없음, 손등으로 본 것도 아님 (가림과 같게)
    assert out[1] == {
        "u": 500.0,
        "v": 400.0,
        "palm": None,
        "palm_down": False,
        "palm_unknown": False,
    }
    assert len(out) == 2


def test_merge_matches_a_nearby_hand_when_the_center_is_just_outside():
    """MediaPipe 중심(손가락 포함 평균)이 손 윤곽 밖이어도 윤곽 중심에서 50px 안이면 같은 손."""
    ph = palm.hands_from(
        [("right_palm", 0.9, box(100, 100, 160, 160)), ("palm_area", 0.8, box(110, 130, 150, 160))]
    )  # 윤곽 중심 (129.5, 129.5)
    (h,) = palm.merge([(165, 130)], ph)  # 윤곽 밖, 중심에서 35.5px
    assert h["palm"] == (129.5, 144.5)
    far = palm.merge([(185, 130)], ph)  # 중심에서 55.5px → 다른 손
    assert len(far) == 1 and far[0]["palm"] is None


def test_merge_never_adds_hands_mediapipe_did_not_find():
    """Codex NEW (재검토 1): 손 정지 · 명령 직전 검사의 손 목록은 MediaPipe 그대로 —
    손바닥 모델만 찾은 손은 (손바닥이 위여도) 더하지 않는다."""
    ph = palm.hands_from(
        [
            ("left_palm", 0.9, box(100, 100, 200, 240)),
            ("palm_area", 0.8, box(120, 180, 180, 240)),
            ("hand_other", 0.9, box(400, 100, 500, 240)),
        ]
    )
    assert palm.merge([], ph) == []
    assert len(palm.merge([(600, 50)], ph)) == 1


def test_one_palm_model_hand_is_used_for_one_mediapipe_hand_only():
    ph = palm.hands_from(
        [("left_palm", 0.9, box(100, 100, 200, 240)), ("palm_area", 0.8, box(120, 180, 180, 240))]
    )
    out = palm.merge([(150, 160), (160, 170)], ph)
    assert out[0]["palm"] == (149.5, 209.5) and out[1]["palm"] is None


def test_merge_marks_a_hand_the_palm_model_saw_as_not_palm_up_as_palm_down():
    """F2 (Codex): 손바닥 모델이 본 손이 hand_other 면 palm_down — 못 본 손(가림)은 아님."""
    ph = palm.hands_from([("hand_other", 0.9, box(100, 100, 200, 240))])
    seen, hidden = palm.merge([(150, 160), (500, 400)], ph)
    assert seen["palm"] is None and seen["palm_down"] is True
    assert hidden["palm"] is None and hidden["palm_down"] is False


def test_merge_a_hand_inside_the_outline_wins_over_an_earlier_nearby_hand():
    """F3 (Codex): 앞 손이 윤곽 중심에 가까워도(윤곽 밖), 윤곽 안에 든 뒤 손이 손바닥을 갖는다."""
    ph = palm.hands_from(
        [("right_palm", 0.9, box(100, 100, 160, 160)), ("palm_area", 0.8, box(110, 130, 150, 160))]
    )  # 윤곽 중심 (129.5, 129.5)
    near_outside, inside = palm.merge([(165, 130), (155, 150)], ph)  # 35.5px 밖 · 윤곽 안
    assert inside["palm"] == (129.5, 144.5)
    assert near_outside["palm"] is None and near_outside["palm_down"] is False


def test_merge_pairs_nearby_hands_by_distance_not_by_order():
    """Codex F3 (재검토 1): 두 중심이 다 윤곽 밖이면 입력 순서가 아니라 가까운 짝부터 —
    48.5px 앞 손이 30.5px 뒤 손의 손바닥을 가져가지 않는다."""
    ph = palm.hands_from(
        [("right_palm", 0.9, box(100, 100, 160, 160)), ("palm_area", 0.8, box(110, 130, 150, 160))]
    )  # 윤곽 중심 (129.5, 129.5), 윤곽 열 100~159
    far, near = palm.merge([(178, 130), (160, 130)], ph)
    assert near["palm"] == (129.5, 144.5) and far["palm"] is None


def test_merge_with_an_unknown_palm_result_marks_every_hand_unknown():
    """Codex F2 (재검토 1): 손바닥 결과가 없거나 낡으면 가린 손과 달리 palm_unknown."""
    out = palm.merge([(150, 160), (500, 400)], PALM_UP_HAND, known=False)
    assert [h["palm_unknown"] for h in out] == [True, True]
    assert all(h["palm"] is None and not h["palm_down"] for h in out)


# ---------------------------------------------------------------- 구역 판단 (runtime.hand_judge)
Z = hz.Zones(band_x_mm=(0.0, 600.0), band_y_mm=(160.0, 230.0))
ARMS = {"follower_1": (52.0, 494.0), "follower_2": (530.0, 483.0)}
HO = {"H1": ((60.0, 130.0), "follower_1"), "H2": ((520.0, 130.0), "follower_2")}


def test_judge_adds_palm_mm_only_when_the_palm_model_ran():
    judge = runtime.hand_judge(np.eye(3), Z, ARMS, handover=HO)
    out = judge(
        [(120, 187), {"u": 120, "v": 187, "palm": (125, 200)}, {"u": 300, "v": 187, "palm": None}]
    )
    assert "palm_mm" not in out[0]  # MediaPipe 만 — 예전 그대로
    assert out[1]["palm_mm"] == (125.0, 200.0) and out[1]["zone"] == "handover_band"
    assert out[2]["palm_mm"] is None


def test_judge_treats_a_palm_it_cannot_map_as_no_palm():
    judge = runtime.hand_judge(np.eye(3), Z, ARMS, handover=HO)
    (v,) = judge([{"u": 120, "v": 187, "palm": (float("nan"), 3.0)}])
    assert v["palm_mm"] is None and v["zone"] == "handover_band"


def test_judge_passes_palm_down_only_when_the_palm_model_ran():
    judge = runtime.hand_judge(np.eye(3), Z, ARMS, handover=HO)
    out = judge(
        [
            (120, 187),
            {"u": 120, "v": 187, "palm": None, "palm_down": True},
            {"u": 300, "v": 187, "palm": None, "palm_down": False},
        ]
    )
    assert "palm_down" not in out[0] and "palm_unknown" not in out[0]
    assert out[1]["palm_down"] is True and out[2]["palm_down"] is False
    assert out[1]["palm_unknown"] is False
    (v,) = judge([{"u": 120, "v": 187, "palm": None, "palm_down": False, "palm_unknown": True}])
    assert v["palm_unknown"] is True


# ------------------------------------------- 손바닥 추론은 손 정지와 따로 (runtime.build_eyes, F1)
class Top:
    """위 카메라 자리: 화면 시각을 손으로 정한다."""

    def __init__(self):
        self.t = 1000.0

    def frame_time(self, slot):
        return self.t if slot == "top" else 0.0

    def frame(self, slot):
        return np.zeros((480, 640, 3), np.uint8), None


def eyes_detect(monkeypatch, hub, finder):
    """build_eyes 의 진짜 detect (MediaPipe 는 가짜 손 하나, 손바닥 모델은 finder)."""
    from app.ui import ai
    from app.vision import backend

    top = Top()
    monkeypatch.setattr(hub, "frame_time", top.frame_time)
    monkeypatch.setattr(hub, "frame", top.frame)
    monkeypatch.setattr(ai, "model_path", lambda key: "m.task")
    monkeypatch.setattr(backend, "hand_centers", lambda path, rgb: [(150, 160)])
    monkeypatch.setattr(palm, "default_palm_finder", lambda: finder)
    return runtime.build_eyes(CFG, hub, mock=False)(None).detect, top


RGB = np.zeros((480, 640, 3), np.uint8)


def test_detect_without_the_palm_model_returns_mediapipe_hands_from_the_first_frame(
    monkeypatch, hub
):
    detect, _top = eyes_detect(monkeypatch, hub, None)
    assert detect(RGB) == [(150, 160)]  # 예전 그대로 (손바닥 '모름' 화면도 없음)
    assert detect(RGB) == [(150, 160)]


def test_detect_does_not_wait_for_a_blocked_palm_model(monkeypatch, hub):
    """F1 (Codex): 손바닥 추론이 막혀도 detect 는 MediaPipe 손을 바로 돌려준다 (손바닥은 모름)."""
    entered, release = threading.Event(), threading.Event()

    def stuck(rgb):
        entered.set()
        release.wait(5)
        return []

    detect, _top = eyes_detect(monkeypatch, hub, stuck)
    try:
        detect(RGB)  # 손바닥 스레드를 띄운다
        assert entered.wait(2)  # 손바닥 모델이 지금 막혀 있다
        t0 = time.perf_counter()
        out = detect(RGB)
        assert time.perf_counter() - t0 < 0.2
        assert out == [
            {"u": 150.0, "v": 160.0, "palm": None, "palm_down": False, "palm_unknown": True}
        ]
    finally:
        release.set()


def test_detect_attaches_a_fresh_palm_and_drops_a_stale_one(monkeypatch, hub):
    """F1: 손바닥 결과는 위 카메라 화면 시각이 PALM_MAX_AGE_S 안일 때만 붙인다."""
    calls, release = [], threading.Event()

    def finder(rgb):
        calls.append(1)
        if len(calls) > 1:
            release.wait(5)  # 두 번째 화면부터는 막혀서 결과가 낡는다
        return PALM_UP_HAND

    detect, top = eyes_detect(monkeypatch, hub, finder)
    try:
        assert wait_until(lambda: detect(RGB)[0]["palm"] == (149.5, 209.5))
        top.t += runtime.PALM_MAX_AGE_S + 0.2  # 새 화면, 손바닥 결과는 옛 화면 것
        (h,) = detect(RGB)
        assert (h["u"], h["v"]) == (150.0, 160.0)  # 손은 그대로 알린다
        assert h["palm"] is None and h["palm_unknown"] is True  # 손바닥만 모름 (가림과 다름)
    finally:
        release.set()


def test_detect_keeps_mediapipe_hands_when_the_palm_model_fails(monkeypatch, hub):
    def broken(rgb):
        raise RuntimeError("깨진 모델")

    detect, _top = eyes_detect(monkeypatch, hub, broken)
    detect(RGB)
    time.sleep(0.1)
    assert detect(RGB) == [
        {"u": 150.0, "v": 160.0, "palm": None, "palm_down": False, "palm_unknown": True}
    ]


# ---------------------------------------------------------------- 손 위에 놓기 (assembly)
def holding_p(two):
    sk = Skills(ok_arms=("follower_1",))
    w = ws(("soma_p", "S1"), ("soma_t", "S2"))
    a = flow(two, sk, lambda: w)
    a.start()
    a.tick(True, set())
    settle(a, two)
    assert a.holding == {"follower_1": ("soma_p", "soma_p_0")}
    return a, sk


def test_gives_onto_the_palm_center_not_the_hand_center(two):
    a, sk = holding_p(two)
    a.seen["views"] = [dict(LEFT_HAND, palm_mm=(125.0, 205.0))]
    a.tick(True, set())
    assert sk.calls[-1] == ("give", "follower_1", (125.0, 205.0), ["follower_1"])
    assert a.palm_shift["follower_1"] == (5.0, 18.0)


def test_does_not_give_onto_a_hand_that_is_not_palm_up(two):
    a, sk = holding_p(two)
    n = len(sk.calls)
    a.seen["views"] = [dict(LEFT_HAND, palm_mm=None)]  # 손바닥 모델이 돌았는데 손바닥이 위가 아님
    a.tick(True, set())
    assert len(sk.calls) == n


def test_without_the_palm_model_it_gives_onto_the_hand_center_as_before(two):
    a, sk = holding_p(two)
    a.seen["views"] = [dict(LEFT_HAND)]
    a.tick(True, set())
    assert sk.calls[-1] == ("give", "follower_1", (120.0, 187.0), ["follower_1"])


def test_hand_ok_estimates_the_palm_when_the_arm_hides_it():
    """놓는 중 팔 · 조각이 손바닥을 가리면 손 중심 + 고를 때 잰 거리로 어림한다 — 손 중심과
    손바닥이 40mm 넘게 떨어져 있어도 '놓을 곳에서 벗어남' 으로 멈추지 않는다."""
    a = flow(None, Skills(), lambda: None)
    a.seen["views"] = [dict(LEFT_HAND, palm_mm=(120.0, 232.0))]  # 손바닥이 손 중심에서 45mm
    target = a._band_hand(a.seen["views"], "follower_1", still=True)
    assert target == (120.0, 232.0)
    a.seen["views"] = [dict(LEFT_HAND, still=False, palm_mm=None)]  # 가려서 손바닥이 안 보임
    assert a.hand_ok("follower_1", target) == ""
    a.seen["views"] = [dict(LEFT_HAND, x_mm=200.0, still=False, palm_mm=None)]  # 손이 80mm 옮김
    assert a.hand_ok("follower_1", target) == "받을 손이 놓을 곳에서 벗어남"


def test_hand_ok_refuses_a_hand_turned_over_just_before_the_release():
    """F2 (Codex): 놓기 직전 손을 뒤집으면 (손바닥 모델이 손등으로 봄) 놓지 않는다.
    같은 자리에서 손바닥이 가려 안 보일 뿐이면 (palm_down 아님) 그대로 놓는다."""
    a = flow(None, Skills(), lambda: None)
    a.seen["views"] = [dict(LEFT_HAND, palm_mm=(125.0, 205.0))]
    target = a._band_hand(a.seen["views"], "follower_1", still=True)
    assert target == (125.0, 205.0)
    a.seen["views"] = [dict(LEFT_HAND, still=False, palm_mm=None, palm_down=False)]
    assert a.hand_ok("follower_1", target) == ""
    a.seen["views"] = [dict(LEFT_HAND, still=False, palm_mm=None, palm_down=True)]
    assert a.hand_ok("follower_1", target) == "받을 손이 놓을 곳에서 벗어남"


def test_hand_ok_refuses_while_the_palm_result_is_late():
    """Codex F2 (재검토 1): 손바닥 결과가 아직 없거나 낡으면 (palm_unknown) 가린 손처럼
    어림하지 않고 놓지 않는다 — 뒤집은 손의 결과가 늦게 오는 사이에 열지 않게."""
    a = flow(None, Skills(), lambda: None)
    a.seen["views"] = [dict(LEFT_HAND, palm_mm=(125.0, 205.0))]
    target = a._band_hand(a.seen["views"], "follower_1", still=True)
    late = dict(LEFT_HAND, still=False, palm_mm=None, palm_down=False, palm_unknown=True)
    a.seen["views"] = [late]
    assert a.hand_ok("follower_1", target) == "받을 손이 놓을 곳에서 벗어남"
    a.seen["views"] = [dict(late, palm_unknown=False)]  # 새 결과: 가려서 못 봄 → 어림
    assert a.hand_ok("follower_1", target) == ""
    a.seen["views"] = [dict(LEFT_HAND, palm_mm=None, palm_unknown=True)]  # 모르면 고르지도 않음
    assert a._band_hand(a.seen["views"], "follower_1", still=True) is None


# ---------------------------------------------------------------- 진짜 모델 (파일이 있을 때만)
@pytest.mark.skipif(
    not MODEL.exists() or not MODEL.with_suffix(".bin").exists(), reason="models/hand3 없음"
)
def test_real_model_runs_and_finds_no_hand_in_an_empty_picture():
    from app.vision import backend

    rgb = np.full((480, 640, 3), 128, np.uint8)
    assert backend.palm_segmentation(MODEL, "CPU", rgb) == []
    finder = palm.default_palm_finder()
    assert finder is not None and finder(rgb) == []


# ---------------------------------------------------------------- 화면 그리기용 (12/11)
def test_hands_from_gives_outlines_for_the_screen():
    (h,) = PALM_UP_HAND
    assert len(h["outline"]) >= 3 and len(h["palm_outline"]) >= 3
    xs = [p[0] for p in h["outline"]]
    assert min(xs) == 100 and max(xs) == 199


def test_pair_is_the_same_matching_merge_uses():
    ph = palm.hands_from(
        [("left_palm", 0.9, box(100, 100, 200, 240)), ("hand_other", 0.9, box(400, 100, 500, 240))]
    )
    assert palm.pair([(150, 160), (600, 50), (450, 160)], ph) == [0, None, 1]


def test_judge_shifts_palm_mm_to_the_place_target():
    H = np.eye(3)
    zones = hz.Zones(band_x_mm=(0.0, 600.0), band_y_mm=(110.0, 230.0))
    j = runtime.hand_judge(
        H,
        zones,
        {"follower_1": (56.0, 533.0), "follower_2": (529.0, 522.0)},
        handover={"H1": ((60.0, 130.0), "follower_1")},
        palm_target=lambda x, y, side_x: (x - 21, y + 63),
    )
    (v,) = j([{"u": 150.0, "v": 160.0, "palm": (150.0, 100.0), "palm_down": False}])
    assert v["palm_mm"] == (129.0, 163.0)
    assert (v["x_mm"], v["y_mm"]) == (150.0, 160.0)  # 손 구역 판단은 그대로


# ---------------------------------------------------------------- Codex 리뷰 (12/11)
def test_palm_freshness_is_checked_against_the_frame_hand_detection_saw(monkeypatch, hub):
    """R-F2: 손바닥 결과는 MediaPipe 가 실제로 본 화면(frame())의 시각과 견준다 — 가장 새 화면과
    견주면, 손 감지가 본 화면과 같은 때의 손바닥을 낡았다고 버리거나 그 반대가 된다."""
    calls, release = [], threading.Event()

    def finder(rgb):
        calls.append(1)
        if len(calls) > 1:
            release.wait(5)
        return PALM_UP_HAND

    top = Top()
    monkeypatch.setattr(hub, "frame_time", top.frame_time)
    monkeypatch.setattr(hub, "frame", top.frame)
    from app.ui import ai
    from app.vision import backend

    monkeypatch.setattr(ai, "model_path", lambda key: "m.task")
    monkeypatch.setattr(backend, "hand_centers", lambda path, rgb: [(150, 160)])
    monkeypatch.setattr(palm, "default_palm_finder", lambda: finder)
    loop = runtime.build_eyes(CFG, hub, mock=False)(None)
    try:
        loop.frame()  # 손 감지가 지금 화면(t0)을 집음
        assert wait_until(lambda: loop.detect(RGB)[0]["palm"] == (149.5, 209.5))
        top.t += runtime.PALM_MAX_AGE_S + 0.1  # 새 화면이 왔지만 손 감지는 아직 t0 화면을 본다
        assert loop.detect(RGB)[0]["palm"] == (149.5, 209.5)
        loop.frame()  # 이제 새 화면을 본다 — 손바닥 결과(t0)는 낡았다
        (h,) = loop.detect(RGB)
        assert h["palm"] is None and h["palm_unknown"] is True
    finally:
        release.set()


def test_does_not_pick_a_hand_whose_drop_point_the_arm_cannot_reach(two):
    """R-F6: 놓을 곳이 그 팔의 네모(path_y_mm) 밖인 손은 받을 손으로 고르지 않는다."""
    a, sk = holding_p(two)
    a.seen["views"] = [dict(LEFT_HAND, palm_mm=(125.0, 140.0))]  # path_y 150 보다 사용자 쪽
    a.tick(True, set())
    assert not [c for c in sk.calls if c[0] == "give"]
    assert "follower_1" not in a.palm_shift
    a.seen["views"] = [dict(LEFT_HAND, palm_mm=(125.0, 205.0))]
    a.tick(True, set())
    assert sk.calls[-1] == ("give", "follower_1", (125.0, 205.0), ["follower_1"])


def test_two_hands_on_the_arm_side_at_release_do_not_open(two):
    """R-F5: 놓기 직전 그 팔 쪽 띠에 손이 둘이면 열지 않는다 — 고른 손의 손바닥 보정이 옆 손에
    붙어 통과하지 않게 (A 손등 · B 손바닥 가림, Codex 예)."""
    a, _sk = holding_p(two)
    a.palm_shift["follower_1"] = (5.0, 58.0)
    target = (125.0, 245.0)
    one = [dict(LEFT_HAND, x_mm=150.0, palm_mm=None)]  # B 만: 가림 → 어림 (155, 245)
    assert a._band_hand(one, "follower_1", still=False, near=target) == (155.0, 245.0)
    both = [dict(LEFT_HAND, palm_mm=None, palm_down=True), *one]  # A 손등 + B
    assert a._band_hand(both, "follower_1", still=False, near=target) is None
