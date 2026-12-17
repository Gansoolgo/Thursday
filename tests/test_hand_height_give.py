# ruff: noqa: F811, F401  (test_brain_v2 · test_assembly 의 fixture 를 가져다 쓴다)
"""손 높이에 맞춰 놓기 (결정 20) · 위에서 가려진 손을 측면으로 확인 (결정 22).

팔은 mock · 가짜 Skill 로만. 실제 손 · 측면 카메라로는 아직 확인하지 않았다.
"""

from __future__ import annotations

import time
from dataclasses import replace

import pytest
from test_assembly import LEFT_HAND, Skills, flow, settle, two, ws
from test_band_handover import OPEN, MockJointArm, skill
from test_brain_v2 import hub, wait_until
from test_grasp_lift import held_of

from app.core.types import SkillResult
from app.skills import band_handover as bh

RULE = bh.HandHeightRule(use=True, side_still=True, clear_mm=20, min_z_mm=100, max_z_mm=190)
HELD_AT = (120.0, 187.0)


def ready(rule=RULE):
    a = MockJointArm([150.0, 235.0, 150.0, 0.0, 0.0, 15.0], release_on_open=True)
    sk = skill(arms={"follower_1": a})
    sk.settings = replace(sk.settings, hand_height=rule)
    return a, sk


# ---------------- 놓는 높이 ----------------
@pytest.mark.parametrize(
    ("top", "held", "z"),
    [
        (90.0, None, 122.5),  # 손 90 + 여유 20 + 손끝 아래 12.5
        (120.0, None, 152.5),  # 손이 높으면 더 높은 데서
        (90.0, held_of(37.5), 147.5),  # 2층을 잡은 조각은 25 더
        (30.0, None, 100.0),  # 손이 낮아도 min_z_mm 아래로는 안 간다
        (None, None, 130.0),  # 높이를 모르면 예전 고정 높이
    ],
)
def test_the_release_height_follows_the_hand(top, held, z):
    a, sk = ready()
    r = sk.hand_over("follower_1", (150.0, 200.0), held=held, hand_top_mm=top)
    assert r.status == "SUCCESS", r.observations
    opened = next(q for q in a.sent if q[5] == OPEN)
    assert opened[2] == pytest.approx(z, abs=1.0)
    assert r.observations["give_z_mm"] == pytest.approx(z, abs=0.1)


def test_turned_off_keeps_the_fixed_height():
    _a, sk = ready(replace(RULE, use=False))
    assert sk.give_z("follower_1", None, 150.0) == 130.0


@pytest.mark.parametrize(
    ("top", "word"), [(160.0, "손이 너무 높음"), (float("nan"), "숫자가 아님")]
)
def test_a_hand_that_is_too_high_or_broken_is_refused_before_moving(top, word):
    """고정 높이로 내려가 손을 누르지 않는다."""
    a, sk = ready()
    r = sk.hand_over("follower_1", (150.0, 200.0), hand_top_mm=top)
    assert r.status == "FAILED" and word in r.observations["reason"]
    assert a.sent == []


# ---------------- 설정 ----------------
def test_the_repo_settings_keep_it_off_until_tried_on_the_real_hand():
    s = bh.load_settings()
    assert not s.hand_height.use and not s.hand_height.side_still
    assert s.still_tol_mm == 40


@pytest.mark.parametrize(
    "bad",
    [
        {"use": True},
        {"use": 1, "side_still": False, "clear_mm": 20, "min_z_mm": 100, "max_z_mm": 190},
        {"use": True, "side_still": False, "clear_mm": -1, "min_z_mm": 100, "max_z_mm": 190},
        {"use": True, "side_still": False, "clear_mm": 20, "min_z_mm": 190, "max_z_mm": 100},
    ],
)
def test_broken_settings_are_refused(bad):
    with pytest.raises(ValueError, match="hand_height"):
        bh._hand_height(bad)


# ---------------- 조립 흐름이 높이를 넘긴다 ----------------
class HeightSkills(Skills):
    """hand_over 가 받은 hand_top_mm 을 적어 둔다."""

    def __init__(self, reason=None):
        super().__init__(ok_arms=("follower_1",))
        self.tops: list = []
        self.reason = reason

    def make(self, arms):
        fake, box = super().make(arms), self

        def hand_over(arm, hand, hand_ok=None, held=None, *, on_release=None, **more):
            box.tops.append(more)
            t = time.time()
            if box.reason:
                return SkillResult(
                    "FAILED", "OUT_OF_REACH", {"arm": arm, "reason": box.reason}, t, t
                )
            return SkillResult("SUCCESS", None, {"arm": arm}, t, t)

        fake.hand_over = hand_over
        return fake


def give_once(two, sk, top):
    a = flow(two, sk, lambda: ws(("soma_p", "S1")))
    a.hand_top = top
    a.start()
    a.tick(True, set())
    settle(a, two)
    a.seen["views"] = [dict(LEFT_HAND)]
    a.tick(True, set())
    return settle(a, two)


def broken(_arm, _hand):
    raise RuntimeError("측면 카메라 끊김")


@pytest.mark.parametrize(
    ("top", "more"),
    [
        (lambda _a, _h: 95, {"hand_top_mm": 95.0}),
        (lambda _a, _h: None, {}),
        (broken, {}),
        (None, {}),
    ],
)
def test_the_flow_passes_the_height_only_when_it_knows_it(two, top, more):
    sk = HeightSkills()
    give_once(two, sk, top)
    assert sk.tops == [more]


def test_a_too_high_hand_is_told_in_plain_words(two):
    says = give_once(two, HeightSkills("손이 너무 높음 (손 윗면 160mm)"), lambda _a, _h: 160.0)
    assert any("조금 낮게" in s for s in says)


# ---------------- 위에서 가려진 손 ----------------
def test_a_covered_hand_is_accepted_only_when_the_side_camera_confirms_it():
    a = flow(None, Skills(), lambda: None)
    a.seen["views"] = []  # 위 카메라에 손이 없다 (팔에 가림)
    gone = "받을 손이 건넴 띠에서 빠짐"
    assert a.hand_ok("follower_1", HELD_AT) == gone
    a.side_still = lambda _a, _h: False
    assert a.hand_ok("follower_1", HELD_AT) == gone
    a.side_still = broken
    assert a.hand_ok("follower_1", HELD_AT) == gone
    a.side_still = lambda _a, _h: True
    assert a.hand_ok("follower_1", HELD_AT) == ""
    assert a.hand_ok("follower_1") == gone  # 놓을 곳을 모르면 믿지 않는다


def test_a_hand_seen_elsewhere_is_not_excused_by_the_side_camera():
    """가려진 게 아니라 옮겨 간 손은 측면 확인으로 넘기지 않는다."""
    a = flow(None, Skills(), lambda: None)
    a.side_still = lambda _a, _h: True
    a.seen["views"] = [dict(LEFT_HAND, x_mm=250.0, still=False)]
    assert a.hand_ok("follower_1", HELD_AT) == "받을 손이 놓을 곳에서 벗어남"
    a.seen["views"] = None  # 카메라를 모름
    assert a.hand_ok("follower_1", HELD_AT) == "손 위치를 모름"
