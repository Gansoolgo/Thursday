# ruff: noqa: F811, F401  (test_brain_v2 · test_assembly 의 fixture 를 가져다 쓴다)
"""손바닥 모델(박휘성 hand3_v2, #38 · #230)을 손 위 건네기에 잇는 곳.

손 정지는 MediaPipe 손 그대로 두고, 손바닥 모델은 놓을 자리(손바닥 부분 중심)와 손바닥이
위인지만 더한다 (app/vision/palm.py · runtime.hand_judge · assembly._band_hand).
팔은 가짜 Skill · mock 팔로만. 진짜 모델 시험은 models/hand3 에 파일이 있을 때만 돈다.
"""

from __future__ import annotations

import math
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from test_assembly import LEFT_HAND, Skills, flow, settle, two, ws
from test_brain_v2 import hub, wait_until

from app.core import hand_zone as hz
from app.core.assembly import PalmLook
from app.core.config_v2 import from_dict
from app.core.types import SkillResult
from app.ui.v2 import runtime
from app.vision import palm

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "models" / "hand3" / "hand3_v2.xml"
MODEL_V3 = MODEL.with_name("hand3_v3.xml")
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


# ------------------------------------- 전달 칸 가림 (palm.covers · runtime slot_covered, 12/12)
def test_covers_is_true_only_when_a_hand_outline_overlaps_the_slot():
    """손 위치(점)가 아니라 손 윤곽이 칸 사각형과 화면에서 겹치는지 본다."""
    slot = [(150, 245), (200, 245), (200, 300), (150, 300)]  # 손 윤곽 (y 239 까지) 6px 아래
    assert not palm.covers(PALM_UP_HAND, slot, margin_px=0)
    assert palm.covers(PALM_UP_HAND, slot, margin_px=10)  # 칸을 10px 넓히면 손에 닿는다
    over = [(150, 200), (200, 200), (200, 250), (150, 250)]
    assert palm.covers(PALM_UP_HAND, over, margin_px=0)


def test_covers_counts_the_back_of_the_hand_but_not_the_palm_part_alone():
    back = palm.hands_from([("hand_other", 0.9, box(100, 100, 200, 240))])
    over = [(150, 200), (200, 200), (200, 250), (150, 250)]
    assert palm.covers(back, over, margin_px=0)  # 손등 · 쥔 손도 가린다
    part_only = [{"kind": "palm_area", "mask": box(100, 100, 200, 240)}]
    assert not palm.covers(part_only, over, margin_px=0)  # 손 윤곽이 아닌 것은 안 본다


def eyes_with_brain(monkeypatch, hub, finder, mp_hands):
    """build_eyes 를 가짜 두뇌에 붙인다 → (두뇌, 손 감지 반복, 위 카메라). 보정은 픽셀 = mm."""
    from types import SimpleNamespace

    from app.ui import ai
    from app.vision import backend
    from app.vision import world_state as vw

    top = Top()
    monkeypatch.setattr(hub, "frame_time", top.frame_time)
    monkeypatch.setattr(hub, "frame", top.frame)
    monkeypatch.setattr(ai, "model_path", lambda key: "m.task")
    monkeypatch.setattr(backend, "hand_centers", lambda path, rgb: list(mp_hands))
    monkeypatch.setattr(palm, "default_palm_finder", lambda: finder)
    monkeypatch.setattr(vw, "load_top_h", lambda *a, **k: (np.eye(3), (640, 480), "시험"))

    class Still:  # reload_hand_judge 가 새로 만드는 멈춘 손 기록 (모양만)
        def __init__(self, window_s=1.0, tol_mm=10.0, gap_s=0.5):
            self.window_s, self.tol_mm, self.gap_s = window_s, tol_mm, gap_s

    brain = SimpleNamespace(hand_seen=([], None), hand_at=0.0, still=Still())
    loop = runtime.build_eyes(CFG, hub, mock=False)(brain)
    return brain, loop, top


ON_HAND = {"center_mm": [150, 225, 0], "size_mm": [50, 50]}  # 손 윤곽 아래쪽과 겹침
AWAY = {"center_mm": [450, 300, 0], "size_mm": [50, 50]}


def test_slot_covered_reads_the_fresh_hand_outline(monkeypatch, hub):
    brain, loop, top = eyes_with_brain(monkeypatch, hub, lambda rgb: PALM_UP_HAND, [(150, 160)])
    assert brain.slot_covered(ON_HAND, top.t) is None  # 손바닥 모델을 아직 안 부름
    loop.frame()
    assert wait_until(lambda: loop.detect(RGB)[0]["palm"] is not None)
    assert brain.slot_covered(ON_HAND, top.t) is True
    assert brain.slot_covered(AWAY, top.t) is False
    # World State 화면이 손바닥 결과와 너무 떨어지면 모름 (→ 두뇌가 손 거리로)
    assert brain.slot_covered(ON_HAND, top.t + runtime.PALM_MAX_AGE_S + 0.1) is None
    assert brain.slot_covered({"center_mm": None, "size_mm": [50, 50]}, top.t) is None


def test_slot_covered_is_unknown_when_mediapipe_sees_a_hand_the_palm_model_missed(monkeypatch, hub):
    """손바닥 모델이 놓친 손이 칸을 가렸을 수 있다 — 짝 없는 MediaPipe 손이 있으면 모름."""
    brain, loop, top = eyes_with_brain(
        monkeypatch, hub, lambda rgb: PALM_UP_HAND, [(150, 160), (460, 300)]
    )
    loop.frame()
    assert wait_until(lambda: loop.detect(RGB)[0]["palm"] is not None)
    assert brain.slot_covered(AWAY, top.t) is None


def test_slot_covered_with_no_hands_anywhere_is_not_covered(monkeypatch, hub):
    brain, loop, top = eyes_with_brain(monkeypatch, hub, lambda rgb: [], [])
    loop.frame()
    loop.detect(RGB)
    assert wait_until(lambda: brain.slot_covered(AWAY, top.t) is not None)
    assert brain.slot_covered(AWAY, top.t) is False


def test_slot_covered_matches_the_world_state_frame_not_the_latest_result(monkeypatch, hub):
    """Codex 12/12 F1: 작업대 판독은 1~2초 걸려 그 화면 시각이 최신 손바닥 결과보다 오래됐다.
    그 화면 때의 손바닥 · MediaPipe 결과로 판단한다 (최신 것만 두면 늘 '모름')."""
    out = {"hands": PALM_UP_HAND}
    brain, loop, top = eyes_with_brain(monkeypatch, hub, lambda rgb: out["hands"], [(150, 160)])
    loop.frame()
    assert wait_until(lambda: loop.detect(RGB)[0]["palm"] is not None)
    t_world = top.t  # 작업대 판독이 찍은 화면
    out["hands"] = []  # 그 뒤 손을 치웠다 (MediaPipe 는 손이 남아 보이게 두어도 짝은 '모름')
    top.t += 1.5
    loop.frame()
    loop.detect(RGB)
    assert wait_until(lambda: brain.slot_covered(ON_HAND, top.t) is not True)
    assert brain.slot_covered(ON_HAND, t_world) is True  # 1.5초 전 화면 때는 가렸다


def test_slot_covered_needs_mediapipe_from_the_same_time(monkeypatch, hub):
    """Codex 12/12 F1: MediaPipe 손 목록도 그 화면 때 것이어야 한다 — 손바닥 모델이 놓친 손을
    다른 때의 MediaPipe 결과로 '없음'이라고 보지 않게."""
    calls = []

    def finder(rgb):
        calls.append(1)
        return PALM_UP_HAND

    brain, loop, top = eyes_with_brain(monkeypatch, hub, finder, [(150, 160)])
    loop.frame()
    assert wait_until(lambda: loop.detect(RGB)[0]["palm"] is not None)
    t0, n = top.t, len(calls)
    top.t += 1.0  # 손바닥 스레드는 새 화면을 보지만 MediaPipe 는 아직 새 화면을 안 봄
    assert wait_until(lambda: len(calls) > n)
    time.sleep(0.05)  # 손바닥 스레드가 결과를 적을 틈
    assert brain.slot_covered(AWAY, top.t) is None  # 새 화면 때 MediaPipe 결과가 없다
    assert brain.slot_covered(AWAY, t0) is False  # 앞 화면은 둘 다 있다


def test_slot_projection_is_reread_after_the_top_camera_is_recalibrated(monkeypatch, hub):
    """Codex 12/12 F2: 위 카메라를 다시 맞추면 칸 사각형도 새 보정으로 그린다."""
    from app.vision import world_state as vw

    brain, loop, top = eyes_with_brain(monkeypatch, hub, lambda rgb: PALM_UP_HAND, [(150, 160)])
    loop.frame()
    assert wait_until(lambda: loop.detect(RGB)[0]["palm"] is not None)
    assert brain.slot_covered(AWAY, top.t) is False
    moved = np.array([[1, 0, 300.0], [0, 1, 75.0], [0, 0, 1]])  # 픽셀 (150, 225) → 매트 (450, 300)
    monkeypatch.setattr(vw, "load_top_h", lambda *a, **k: (moved, (640, 480), "다시 맞춤"))
    brain.reload_hand_judge()
    loop.frame()
    loop.detect(RGB)
    assert wait_until(lambda: brain.slot_covered(AWAY, top.t) is True)


def test_slot_covered_does_not_pair_results_split_around_the_world_state_frame(monkeypatch, hub):
    """Codex 12/12 F1 재검토: 손바닥 결과는 화면보다 0.27초 앞, MediaPipe 결과는 0.23초 뒤면
    각각은 화면에 가깝지만 서로 0.5초 떨어진 다른 순간이다 — 짝을 맞추지 않고 '모름'."""
    gate = {"stop": False}
    hold = threading.Event()

    def finder(rgb):
        if gate["stop"]:
            hold.wait(5)  # t0 뒤로는 손바닥 결과를 더 내지 않는다
        return PALM_UP_HAND

    brain, loop, top = eyes_with_brain(monkeypatch, hub, finder, [(150, 160)])
    try:
        t0 = top.t
        loop.frame()
        assert wait_until(lambda: loop.detect(RGB)[0]["palm"] is not None)  # 둘 다 t0
        gate["stop"] = True
        top.t = t0 + 0.5
        loop.frame()
        loop.detect(RGB)  # MediaPipe 는 t0 + 0.5 에도 있다 (손바닥 결과는 t0 뿐)
        # t0 + 0.27: 손바닥은 t0 (0.27 앞), MediaPipe 는 더 가까운 t0 + 0.5 (0.23 뒤) 를 고른다
        assert brain.slot_covered(ON_HAND, t0 + 0.27) is None
        assert brain.slot_covered(ON_HAND, t0) is True  # 같은 순간이면 판단한다
    finally:
        hold.set()


def test_slot_projection_read_during_recalibration_is_not_cached(monkeypatch, hub):
    """Codex 12/12 F2 재검토: 옛 보정을 읽는 도중 다시 맞추면, 그 옛 보정을 캐시에 넣지 않는다."""
    from app.vision import world_state as vw

    brain, loop, top = eyes_with_brain(monkeypatch, hub, lambda rgb: PALM_UP_HAND, [(150, 160)])
    loop.frame()
    assert wait_until(lambda: loop.detect(RGB)[0]["palm"] is not None)
    started, release = threading.Event(), threading.Event()

    def old_h(*a, **k):
        started.set()
        release.wait(5)
        return np.eye(3), (640, 480), "옛 보정"

    monkeypatch.setattr(vw, "load_top_h", old_h)
    worker = threading.Thread(target=brain.slot_covered, args=(AWAY, top.t), daemon=True)
    worker.start()
    assert started.wait(5)  # 옛 보정을 읽는 중
    moved = np.array([[1, 0, 300.0], [0, 1, 75.0], [0, 0, 1]])  # 픽셀 (150, 225) → 매트 (450, 300)
    monkeypatch.setattr(vw, "load_top_h", lambda *a, **k: (moved, (640, 480), "다시 맞춤"))
    brain.reload_hand_judge()
    release.set()
    worker.join(5)
    loop.frame()
    loop.detect(RGB)
    assert wait_until(lambda: brain.slot_covered(AWAY, top.t) is not None)
    assert brain.slot_covered(AWAY, top.t) is True  # 새 보정으로 칸을 그렸다


# ------------------------------------------------ 손바닥 위 그리퍼 도착 (hand3_v3, #38, 12/12)
def test_arrival_is_kept_apart_from_the_hands():
    """도착 상자는 손이 아니다 — 짝짓기 · 칸 가림이 손으로 보지 않게 목록에 섞지 않는다."""
    dets = [
        ("left_palm", 0.9, box(100, 100, 200, 240)),
        ("gripper_on_palm", 0.8, box(0, 0, 11, 21)),
    ]
    assert [h["kind"] for h in palm.hands_from(dets)] == ["left_palm"]
    assert palm.grips_from(dets) == ((5.0, 10.0),)


@pytest.mark.parametrize(("channels", "v3"), [(40, False), (41, True)])
def test_palm_classes_come_from_the_output_size(channels, v3):
    from app.vision import backend

    assert (backend.GRIP_ON_PALM in backend.palm_classes(channels)) is v3
    assert backend.GRIP_ON_PALM == palm.GRIP_ON_PALM


def test_unknown_palm_output_size_is_refused():
    from app.vision import backend

    with pytest.raises(ValueError):
        backend.palm_classes(42)


def test_palm_segmentation_reads_the_fifth_class(monkeypatch):
    from app.vision import backend

    rows = np.zeros((1, 41, 8400), np.float32)
    rows[0, :4, 0] = (320, 320, 100, 100)
    rows[0, 8, 0] = 0.9  # 5번째 클래스
    rows[0, 9, 0] = 1.0  # 마스크 계수
    proto = np.ones((1, 32, 160, 160), np.float32)
    from types import SimpleNamespace

    req = SimpleNamespace(infer=lambda b: {0: rows, 1: proto})  # 부를 때마다 새 요청 (12/15)
    model = SimpleNamespace(create_infer_request=lambda: req)
    monkeypatch.setattr(backend, "_get", lambda key, make: model)
    ((kind, score, mask),) = backend.palm_segmentation(Path("x.xml"), "CPU", RGB)
    assert kind == "gripper_on_palm" and score == pytest.approx(0.9)
    assert mask.shape == (480, 640) and mask[240, 320] and not mask[100, 100]


TARGET = (125.0, 205.0)


def now_look(**kw):
    """방금 찍힌 화면."""
    return PalmLook(**kw, t=time.time())


def arrival_flow():
    t = {"now": 10.0}
    a = flow(None, Skills(), lambda: None, clock=lambda: t["now"])
    look = {"v": PalmLook()}
    a.palm_look = lambda: look["v"]
    a.seen["views"] = []  # MediaPipe 는 그리퍼에 가린 손을 놓친다
    return a, t, look


def test_arrival_hand_ok_survives_a_short_gap_but_not_a_long_one():
    a, t, look = arrival_flow()
    hand_ok, _arrived = a._arrival_checks(TARGET)
    look["v"] = now_look(palms=((130.0, 210.0),))
    assert hand_ok() == ""
    look["v"] = PalmLook()  # 그리퍼가 손바닥을 가린 순간
    t["now"] += 0.9
    assert hand_ok() == ""
    look["v"] = now_look(grips=((125.0, 290.0),))  # 85mm: 도착은 100mm 안이면 된다
    assert hand_ok() == ""
    look["v"] = now_look(palms=((125.0, 290.0),))  # 손바닥은 40mm 안이어야 한다
    t["now"] += 1.1
    why = hand_ok()
    assert "안 보임" in why
    # 멈춘 이유에 놓을 곳 · 가장 가까운 손바닥 거리 · 도착 없음이 남는다 (12/14 7판 기록용)
    d = math.dist((125.0, 290.0), TARGET)
    assert f"놓을 곳 ({TARGET[0]:.0f}, {TARGET[1]:.0f})" in why
    assert f"손바닥 {d:.0f}mm" in why and "도착 없음" in why
    look["v"] = PalmLook()
    assert "손바닥 없음" in hand_ok() and "결과 없음" in hand_ok()


def test_the_side_camera_does_not_excuse_a_palm_seen_elsewhere():
    """가려진 손만 측면 확인으로 넘긴다 — 손이 옮겨 간 것이 보이면 놓지 않는다 (결정 22)."""
    a, t, _look = arrival_flow()
    a.side_still = lambda _a, _h: True
    hand_ok, _arrived = a._arrival_checks(TARGET)
    t["now"] += 1.1
    assert hand_ok() == ""  # 위에서 안 보임 · 측면에서 그대로
    a.seen["views"] = [dict(LEFT_HAND, x_mm=245.0, y_mm=205.0, palm_mm=(245.0, 205.0))]
    assert "안 보임" in hand_ok()


def test_reading_the_same_picture_again_does_not_extend_the_gap():
    """1초는 손바닥이 찍힌 시각부터 잰다 — 추론이 멈춰 같은 화면을 다시 읽은 것은 아니다 (R9-F3)."""
    a, t, look = arrival_flow()
    hand_ok, _arrived = a._arrival_checks(TARGET)
    t["now"] += 0.5
    look["v"] = PalmLook(palms=(TARGET,), t=time.time() - 0.5)  # 0.5초 전에 찍힌 화면
    assert hand_ok() == ""
    look["v"] = PalmLook()
    t["now"] += 0.7  # 찍힌 지 1.2초
    assert "안 보임" in hand_ok()


def test_after_no_arrival_one_missed_detection_is_not_a_withdrawn_hand():
    """도착이 안 보여 선 뒤: 손이 1초 이어서 안 보여야 뺀 것으로 본다 (그리퍼가 가림, R9-F4)."""
    a, t, look = arrival_flow()
    a.wait_clear.add("follower_1")
    a.no_arrival["follower_1"] = (TARGET, None)
    look["v"] = now_look()
    a._forget_clear([])  # 한 번 놓침
    assert "follower_1" in a.wait_clear
    t["now"] += 0.9
    look["v"] = now_look(palms=(TARGET,))  # 손바닥 모델에는 그대로 보인다 → 처음부터 다시
    a._forget_clear([])
    t["now"] += 0.9
    look["v"] = now_look()
    a._forget_clear([])
    t["now"] += 0.5
    a._forget_clear(None)  # 손 판단이 없던 동안은 세지 않는다
    t["now"] += 0.9
    a._forget_clear([])
    assert "follower_1" in a.wait_clear
    for _ in range(2):
        t["now"] += 0.6
        a._forget_clear([])
    assert "follower_1" not in a.wait_clear and not a.no_arrival


def test_the_same_old_empty_detection_does_not_count_as_withdrawn():
    """손 감지가 멈춰 같은 '손 없음' 을 다시 읽은 시간은 세지 않는다 (R9-F4 재검토)."""
    a, t, look = arrival_flow()
    a.wait_clear.add("follower_1")
    a.no_arrival["follower_1"] = (TARGET, None)
    old = []
    for _ in range(5):
        look["v"] = now_look()
        a._forget_clear(old)
        t["now"] += 0.5
    assert "follower_1" in a.wait_clear
    a._forget_clear([])  # 멈췄던 동안은 손이 없던 시간이 아니다 (3회차)
    assert "follower_1" in a.wait_clear
    for _ in range(4):
        t["now"] += 0.3
        look["v"] = now_look()
        a._forget_clear([])
    assert "follower_1" not in a.wait_clear


def test_a_palm_seen_while_hand_detection_is_stuck_restarts_the_count():
    """손 감지가 멈춘 사이 손바닥 모델이 손을 봤으면 처음부터 다시 센다 (R9-F4 3회차)."""
    a, t, look = arrival_flow()
    a.wait_clear.add("follower_1")
    a.no_arrival["follower_1"] = (TARGET, None)
    for _ in range(3):  # 0.8초 동안 없음
        look["v"] = now_look()
        a._forget_clear(old := [])
        t["now"] += 0.4
    look["v"] = now_look(palms=(TARGET,))
    a._forget_clear(old)
    look["v"] = now_look()
    a._forget_clear([])
    t["now"] += 0.4
    a._forget_clear([])
    assert "follower_1" in a.wait_clear


def test_hand_already_elsewhere_beats_an_old_arrival_picture():
    """도착 화면은 아직 옛것인데 손 감지가 손을 딴 곳에서 봤으면 열지 않는다 (R9-F1 3회차)."""
    a, _t, look = arrival_flow()
    _hand_ok, arrived = a._arrival_checks(TARGET)
    look["v"] = PalmLook(grips=(TARGET,), t=time.time() + 1)
    assert arrived() == ""  # 기다리던 검사 통과
    a.seen["views"] = [{"zone": "person", "x_mm": 130.0, "y_mm": 20.0}]
    assert "빠짐" in arrived()  # 첫 걸음 바로 직전


def test_receiving_hand_leaving_as_another_hand_is_covered_stops():
    """밖의 손 수가 그대로여도 없던 자리에 나타난 손이면 받던 손이다 (R9-F7 3회차)."""
    a, _t, look = arrival_flow()
    hand_ok, arrived = a._arrival_checks(TARGET)
    other = {"zone": "person", "x_mm": 450.0, "y_mm": 40.0}
    a.seen["views"] = [other]
    look["v"] = PalmLook(grips=(TARGET,), t=time.time() + 1)
    assert arrived() == ""
    for x in (400.0, 350.0, 300.0):  # 다른 손이 천천히 움직이는 것은 괜찮다
        a.seen["views"] = [dict(other, x_mm=x)]
        assert hand_ok() == ""
    look["v"] = now_look()
    assert hand_ok() == ""
    a.seen["views"] = [{"zone": "person", "x_mm": 130.0, "y_mm": 20.0}]
    assert "빠짐" in hand_ok()


def test_receiving_hand_seen_elsewhere_while_opening_stops_at_once():
    """여는 중 받던 손이 다른 곳에 나타나면 1초를 기다리지 않고 선다 (R9-F7)."""
    a, _t, look = arrival_flow()
    hand_ok, arrived = a._arrival_checks(TARGET)
    other = {"zone": "person", "x_mm": 450.0, "y_mm": 40.0}  # 처음부터 있던 다른 손
    a.seen["views"] = [other]
    look["v"] = PalmLook(grips=(TARGET,), t=time.time() + 1)
    assert arrived() == ""
    look["v"] = now_look()  # 도착 한 장 놓침 — 다른 손만 보이면 가린 것이다
    assert hand_ok() == ""
    a.seen["views"] = [other, {"zone": "person", "x_mm": 130.0, "y_mm": 20.0}]
    assert "빠짐" in hand_ok()
    look["v"] = now_look(grips=(TARGET,))  # 도착이 지금 보이면 받는 손은 그대로다
    assert hand_ok() == ""


def test_arrival_hand_ok_stops_when_hand_detection_is_stale():
    a, _t, look = arrival_flow()
    look["v"] = PalmLook(palms=(TARGET,))
    hand_ok, _arrived = a._arrival_checks(TARGET)
    a.seen["views"] = None
    assert hand_ok() == "손 위치를 모름"


def test_a_visible_palm_alone_is_not_an_arrival():
    a, _t, look = arrival_flow()
    _hand_ok, arrived = a._arrival_checks(TARGET)
    look["v"] = PalmLook(palms=(TARGET,))
    assert arrived() != ""
    look["v"] = PalmLook(grips=((125.0, 310.0),))  # 105mm 떨어진 도착은 이 건네기의 것이 아님
    assert arrived() != ""
    look["v"] = PalmLook(grips=((125.0, 250.0),), t=time.time() + 1)
    assert arrived() == ""
    look["v"] = None  # 건네는 중 모델이 없어지면 안 보이는 것
    assert arrived() != ""


def test_an_arrival_pictured_before_the_arm_got_there_does_not_count():
    """팔이 손 위에 온 뒤(처음 물은 때) 찍힌 화면의 도착만 센다 — 그사이 손이 빠졌을 수 있다."""
    a, _t, look = arrival_flow()
    _hand_ok, arrived = a._arrival_checks(TARGET)
    look["v"] = PalmLook(grips=(TARGET,), t=time.time() - 0.3)
    assert arrived() != ""
    assert arrived() != ""  # 같은 옛 화면은 다시 물어도 안 됨
    look["v"] = PalmLook(grips=(TARGET,), t=time.time() + 0.01)
    assert arrived() == ""


def test_seeing_the_arrival_restarts_the_moving_timer():
    a, t, look = arrival_flow()
    hand_ok, arrived = a._arrival_checks(TARGET)
    t["now"] += 1.4  # 도착을 기다리는 동안 손바닥은 가려 있었다
    look["v"] = PalmLook(grips=(TARGET,), t=time.time() + 1)
    assert arrived() == ""
    look["v"] = PalmLook()  # 여는 순간 한 장 놓쳐도 여는 중에 서지 않는다
    assert hand_ok() == ""


def test_v3_passes_the_arrival_check_to_the_skill_and_says_why_it_stopped(two):
    a, sk = holding_p(two)
    a.palm_look = lambda: PalmLook()
    got = {}

    class Fake:
        def hand_over(self, arm, hand, hand_ok=None, arrived=None, held=None, *, on_release=None):
            got["arrived"] = arrived()
            t = time.time()
            obs = {"hand_gone": got["arrived"], "no_arrival": got["arrived"]}
            obs["hand_mm"] = list(hand)
            return SkillResult("HOLD", "ESTOP", obs, t, t)

    a.make_skill = lambda arms: Fake()
    a.seen["views"] = [dict(LEFT_HAND, palm_mm=TARGET)]
    a.tick(True, set())
    said = settle(a, two)
    assert got["arrived"] and "손을 뺐다가 다시 내밀어 주세요" in said[0]
    assert a.holding and "follower_1" in a.wait_clear and "follower_1" in two.arm_stops
    assert a.no_arrival["follower_1"][0] == pytest.approx(TARGET)


def test_palm_fixed_gives_onto_the_first_palm_spot_without_watching_the_hand(two):
    """palm_fixed (12/17 사용자): 처음 본 손바닥 자리에 놓고 손 · 그리퍼 도착을 다시 보지 않는다."""
    a, sk = holding_p(two)
    a.palm_fixed = True
    a.palm_look = lambda: PalmLook()  # 도착 모델이 있어도 쓰지 않는다
    got = {}

    class Fake:
        def hand_over(self, arm, hand, hand_ok=None, arrived=None, held=None, *, on_release=None):
            got.update(hand=tuple(hand), hand_ok=hand_ok, arrived=arrived)
            t = time.time()
            return SkillResult("SUCCESS", None, {"released": True}, t, t)

    a.make_skill = lambda arms: Fake()
    a.seen["views"] = [dict(LEFT_HAND, palm_mm=TARGET)]
    a.tick(True, set())
    settle(a, two)
    assert got == {"hand": tuple(TARGET), "hand_ok": None, "arrived": None}
    assert not a.holding and "follower_1" not in two.arm_stops


def test_a_held_piece_the_person_asks_for_is_given_even_while_the_assembly_is_stopped(two):
    """12/17 사용자: 쥔 채 못 내리는 조각은 사람이 달라고 하면 무조건 건넨다 (조립이 멈췄어도)."""
    a, sk = holding_p(two)
    a.active = False  # 조립이 멈춤 (다른 조각을 못 집어 막힘 등)
    a.seen["views"] = [dict(LEFT_HAND, palm_mm=TARGET)]
    n = len(sk.calls)
    a.tick(True, set())
    assert len(sk.calls) == n  # 달라고 하기 전에는 건네지 않는다
    assert "드릴게요" in a.ask_give("soma_p_0")
    a.tick(True, set())
    assert sk.calls[-1] == ("give", "follower_1", TARGET, ["follower_1"])
    settle(a, two)
    assert not a.holding and not a.give_asked
    assert "쥐고 있지 않아요" in a.ask_give("soma_p")


def test_a_held_piece_the_person_asks_for_skips_the_order(two):
    """순서가 아닌 쥔 조각도 사람이 달라고 하면 건넨다."""
    a, sk = holding_p(two)
    a._due = lambda: "soma_t"  # 지금 놓을 차례는 다른 조각
    a.seen["views"] = [dict(LEFT_HAND, palm_mm=TARGET)]
    n = len(sk.calls)
    a.tick(True, set())
    assert len(sk.calls) == n
    a.ask_give("soma_p")
    a.tick(True, set())
    assert sk.calls[-1] == ("give", "follower_1", TARGET, ["follower_1"])


def test_brain_turns_a_request_for_the_held_piece_into_a_give_not_a_rejection():
    """'B 조각 줘' 가 조립이 쥔 조각이면 HELD_BY_ASSEMBLY 로 거절하지 않고 건넨다 (12/17)."""
    from types import SimpleNamespace

    from app.core.brain import Brain

    me = SimpleNamespace(assembly=SimpleNamespace(held_ids=lambda: {"follower_2": "soma_b_0"}))

    def step(skill, oid, **more):
        return {"steps": [{"skill": skill, "args": {"object_id": oid, **more}}]}

    assert Brain._give_held(me, step("hand_over", "soma_b_0")) == "soma_b_0"
    assert Brain._give_held(me, step("hand_over", "soma_b")) == "soma_b"
    assert Brain._give_held(me, step("hand_over", "soma_t_0")) is None  # 쥔 조각이 아님
    assert Brain._give_held(me, step("pick_place", "soma_b_0", slot_id="H2")) is None


def look_with(monkeypatch, hub, arrival, hands=None):
    """build_eyes 의 진짜 palm_look 을 가짜 손바닥 모델 · 가짜 판단기에 붙인다."""
    hands = palm.PalmHands(PALM_UP_HAND if hands is None else hands)
    hands.grips = ((300.0, 200.0),)

    def finder(rgb):
        return hands

    if arrival is not None:
        finder.sees_arrival = lambda: arrival
    brain, loop, top = eyes_with_brain(monkeypatch, hub, finder, [(150, 160)])
    brain.judge_hands = lambda hs: [{"palm_mm": (h["palm"][0] + 1, h["palm"][1] + 69)} for h in hs]
    top.t = time.time()
    loop.frame()
    assert wait_until(lambda: loop.detect(RGB)[0]["palm"] is not None)
    return brain, top


@pytest.mark.parametrize("arrival", [None, False])
def test_palm_look_is_none_for_a_model_without_the_arrival_class(monkeypatch, hub, arrival):
    brain, _top = look_with(monkeypatch, hub, arrival)
    assert brain.palm_look() is None


def test_palm_look_moves_palms_and_arrivals_to_the_drop_point(monkeypatch, hub):
    brain, top = look_with(monkeypatch, hub, True)
    got = brain.palm_look()
    assert got == PalmLook(palms=((150.5, 278.5),), grips=((301.0, 269.0),), t=top.t)
    brain.judge_hands = lambda hs: None  # 보정을 못 믿으면 안 보이는 것
    assert brain.palm_look() == PalmLook(t=top.t)


def test_palm_look_ignores_an_old_picture(monkeypatch, hub):
    brain, _top = look_with(monkeypatch, hub, True)
    assert brain.palm_look().grips
    now = time.time()
    monkeypatch.setattr(runtime.time, "time", lambda: now + runtime.PALM_LOOK_MAX_AGE_S + 0.2)
    assert brain.palm_look() == PalmLook()


@pytest.mark.skipif(
    not MODEL_V3.exists() or not MODEL_V3.with_suffix(".bin").exists(), reason="hand3_v3 없음"
)
def test_real_v3_model_is_chosen_and_knows_the_arrival():
    finder = palm.default_palm_finder()
    assert finder.sees_arrival()
    out = finder(np.full((480, 640, 3), 128, np.uint8))
    assert out == [] and out.grips == ()


def test_a_half_copied_v3_model_falls_back_to_v2(monkeypatch, tmp_path):
    """v3 의 .xml 만 먼저 복사돼 있으면 온전한 v2 를 쓴다 (R9-F6)."""
    (tmp_path / "config").mkdir()
    cfg = "models: {hand3: m}\ninference: {hand3: CPU}\n"
    (tmp_path / "config" / "devices.yaml").write_text(cfg, encoding="utf-8")
    (tmp_path / "m").mkdir()
    for name in ("hand3_v2.xml", "hand3_v2.bin", "hand3_v3.xml"):
        (tmp_path / "m" / name).write_bytes(b"")
    monkeypatch.setattr(palm, "ROOT", tmp_path)
    from app.vision import backend

    used = []
    monkeypatch.setattr(backend, "palm_segmentation", lambda xml, *a: used.append(xml.name) or [])
    finder = palm.default_palm_finder()
    assert finder is not None and finder(RGB) == [] and used == ["hand3_v2.xml"]
