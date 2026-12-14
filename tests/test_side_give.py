# ruff: noqa: F811, F401  (test_brain_v2 · test_palm_handover 의 fixture 를 가져다 쓴다)
"""측면으로 받는 손 보기를 조립 흐름에 잇는 부분 (결정 20 · 22). 가짜 손 · 가짜 보정 · mock 허브."""

from __future__ import annotations

import time
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
from test_brain_v2 import hub, wait_until
from test_hand_height import PALM, SHAPE, cams, depth_of, hand, palm_px
from test_palm_handover import CFG, Top

from app.skills import band_handover as bh
from app.ui.v2 import runtime
from app.vision import palm as pm
from app.vision import side_give as sg
from app.vision.side_hand import SideHandWatcher

RGB = np.zeros((*SHAPE, 3), np.uint8)
T = 1000.0
ARM = "follower_1"
OTHER = "follower_2"
ON = bh.HandHeightRule(use=True, side_still=True)


class Rig:
    """위 · 측면 화면을 같이 넣는 시험 틀. 놓을 곳 = 손바닥 자리 (보정 없이)."""

    def __init__(self, cams, rule=ON):
        self.top, self.side = cams
        self.now, self.on, self.tops, self.notes = T, True, [], []
        self.give = sg.SideGive(
            (ARM, OTHER),
            rule,
            40.0,
            running=lambda: self.on,
            palms=lambda: list(self.tops),
            to_mm=lambda h: h["at"],
            note=self.notes.append,
            load_top=lambda: (self.top, (640, 480)),
            watcher=lambda: SideHandWatcher(load_camera=lambda *, side_rgb: self.side),
            clock=lambda: self.now,
        )

    def palm(self, xy=PALM, kind="left_palm"):
        return {
            "kind": kind,
            "mask": hand(self.top, xy),
            "palm": palm_px(self.top, xy),
            "at": xy,
        }

    def step(self, side_xy=PALM, top_xy=PALM, dt=0.1, kind="left_palm"):
        """0.1초 뒤의 화면 한 쌍. top_xy=None 이면 위에서 손이 가려졌다."""
        self.now += dt
        self.tops.append((self.now, [] if top_xy is None else [self.palm(top_xy, kind)], None))
        m = self.side.model
        hands = [{"kind": "hand_other", "mask": hand(m, side_xy)}]
        self.give.feed(RGB, self.now, depth_of(m, 80.0), hands)


@pytest.fixture
def rig(cams):
    return Rig(cams)


def test_hand_top_is_not_below_the_real_hand(rig):
    rig.step()
    top = rig.give.hand_top(ARM, PALM)
    assert 80 <= top <= 160
    assert rig.notes[-1]["by"] == "side" and rig.notes[-1]["hi_mm"] == pytest.approx(top, abs=0.1)


def test_hand_top_is_unknown_without_a_fresh_palm_at_the_drop_point(rig):
    assert rig.give.hand_top(ARM, PALM) is None  # 아직 화면이 없다
    rig.step()
    assert rig.give.hand_top(ARM, (PALM[0] + 60, PALM[1])) is None  # 딴 손
    assert "손바닥이 없음" in rig.notes[-1]["why"]
    assert rig.give.hand_top("follower_9", PALM) is None
    rig.now += sg.TOP_FRESH_S + 0.1
    assert rig.give.hand_top(ARM, PALM) is None  # 낡은 화면
    rig.step(kind="hand_other")  # 손등
    assert rig.give.hand_top(ARM, PALM) is None


def test_a_picture_of_another_size_is_not_used(rig):
    rig.step()
    rig.tops[-1][1][0]["mask"] = np.ones((240, 320), bool)
    assert rig.give.hand_top(ARM, PALM) is None


def test_hand_top_falls_back_to_the_top_depth(rig):
    rig.side = replace(rig.side, verified=False)  # 마커 확인을 못 했다
    rig.step()
    t, hands, _ = rig.tops[-1]
    rig.tops[-1] = (t, hands, depth_of(rig.top, 80.0))
    assert rig.give.hand_top(ARM, PALM) >= 80
    assert rig.notes[-1]["by"] == "depth"


def test_only_what_is_turned_on_answers(cams):
    r = Rig(cams, replace(ON, use=False))
    r.step()
    assert r.give.hand_top(ARM, PALM) is None  # 높이는 안 쓰지만 놓을 곳은 안다
    r.step()
    r.step(top_xy=None)
    assert r.give.still(ARM, PALM)
    r = Rig(cams, replace(ON, side_still=False))
    r.step()
    assert r.give.hand_top(ARM, PALM) is not None
    r.step()
    r.step(top_xy=None)
    assert not r.give.still(ARM, PALM)
    assert not Rig(cams, bh.HandHeightRule()).give.wants()


def test_a_covered_hand_that_stays_is_still_and_one_that_left_is_not(rig):
    rig.step()
    rig.give.hand_top(ARM, PALM)
    rig.step()  # 건네는 중, 위에서 아직 보인다 → 저장
    rig.step(top_xy=None)
    assert rig.give.still(ARM, PALM)
    assert not rig.give.still(OTHER, PALM)  # 다른 팔의 건네기가 아니다
    rig.step(side_xy=(PALM[0] + 90, PALM[1]), top_xy=None)
    assert not rig.give.still(ARM, PALM)


def test_still_is_false_when_the_side_view_stops(rig):
    rig.step()
    rig.give.hand_top(ARM, PALM)
    rig.step()
    rig.step(top_xy=None)
    rig.now += 0.5
    assert not rig.give.still(ARM, PALM)


def test_the_next_give_does_not_use_the_hand_of_the_last_one(rig):
    rig.step()
    rig.give.hand_top(ARM, PALM)
    rig.step()
    rig.give.hand_top(ARM, PALM)  # 같은 자리로 다시 건넨다
    rig.step(top_xy=None)  # 새 건네기에서는 손을 한 번도 못 봤다
    assert not rig.give.still(ARM, PALM)


def test_reset_and_a_long_give_forget_the_hand(rig):
    rig.step()
    rig.give.hand_top(ARM, PALM)
    rig.step()
    rig.give.reset()
    rig.step(top_xy=None)
    assert not rig.give.still(ARM, PALM)
    rig.give.hand_top(ARM, PALM)
    rig.step(dt=sg.GIVE_MAX_S + 1)
    assert not rig.give._goal


# ---------------- runtime 연결 ----------------
class TwoCams(Top):
    """위 · 측면 화면이 부를 때마다 새로 온다 (시각은 지금). 깊이는 측면만."""

    def frame(self, slot):
        return RGB, np.full(SHAPE, 500, np.uint16)

    def frame_time(self, slot):
        return round(time.time(), 1)


def eyes(monkeypatch, hub, rule, *, active=True, side=True):
    """build_eyes 를 hand_height 설정이 rule 인 가짜 조립에 붙인다."""
    from app.ui import ai
    from app.vision import backend
    from app.vision import world_state as vw

    cam = TwoCams()
    calls = []

    def finder(cache_tag=""):
        if cache_tag and not side:
            return None
        return lambda rgb: calls.append(cache_tag) or pm.PalmHands([])

    monkeypatch.setattr(hub, "frame_time", cam.frame_time)
    monkeypatch.setattr(hub, "frame", cam.frame)
    monkeypatch.setattr(ai, "model_path", lambda key: "m.task")
    monkeypatch.setattr(backend, "hand_centers", lambda path, rgb: [])
    monkeypatch.setattr(pm, "default_palm_finder", finder)
    monkeypatch.setattr(vw, "load_top_h", lambda *a, **k: (np.eye(3), (640, 480), "시험"))
    fed = []
    monkeypatch.setattr(sg.SideGive, "feed", lambda self, *a: fed.append(a))
    notes = []
    asm = SimpleNamespace(
        settings=replace(bh.load_settings(), hand_height=rule),
        active=active,
        hand_top=None,
        side_still=None,
    )
    brain = SimpleNamespace(
        hand_seen=([], None),
        hand_at=0.0,
        assembly=asm,
        log=SimpleNamespace(note=lambda k, d: notes.append((k, d))),
    )
    loop = runtime.build_eyes(CFG, hub, mock=False)(brain)
    return SimpleNamespace(brain=brain, asm=asm, loop=loop, fed=fed, calls=calls, notes=notes)


def test_nothing_is_attached_by_default(monkeypatch, hub):
    r = eyes(monkeypatch, hub, bh.HandHeightRule())
    assert r.asm.hand_top is None and r.asm.side_still is None
    time.sleep(0.3)
    assert "side" not in r.calls  # 측면 추론이 늘지 않는다
    assert bh.load_settings().hand_height == bh.HandHeightRule()


def test_side_pictures_flow_only_while_assembling(monkeypatch, hub):
    r = eyes(monkeypatch, hub, ON, active=False)
    assert r.asm.hand_top and r.asm.side_still
    time.sleep(0.3)
    assert not r.fed
    r.asm.active = True
    assert wait_until(lambda: len(r.fed) >= 3)
    rgb, t, depth, hands = r.fed[0]
    assert rgb is RGB and depth.shape == SHAPE and hands == [] and abs(time.time() - t) < 2
    r.asm.active = False


def test_without_a_side_model_the_height_is_just_unknown(monkeypatch, hub):
    r = eyes(monkeypatch, hub, ON, side=False)
    assert ("손 높이", {"why": "측면 손바닥 모델이 없음"}) in r.notes
    assert r.asm.hand_top(ARM, PALM) is None
    assert r.asm.side_still(ARM, PALM) is False
