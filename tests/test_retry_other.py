# ruff: noqa: F811, F401  (test_assembly 의 fixture 를 가져다 쓴다)
"""집기가 빗나가면 새 사진 · 다른 잡는 법으로 다시 집는다 (결정 17). 팔은 가짜."""

import time

import pytest
from test_assembly import Skills, flow, settle, two, world, ws
from test_band_handover import piece, skill
from test_brain_v2 import clock, hub

from app.core import grasp_config


# ---------------- Skill ----------------
def test_the_missed_grasp_goes_last():
    first = skill().pick_hold("follower_1", piece()).observations
    again = skill().pick_hold("follower_1", piece(), avoid={first["grasp_key"]})
    assert again.status == "SUCCESS"
    assert again.observations["grasp_key"] != first["grasp_key"]


def test_the_missed_grasp_is_still_used_when_nothing_else_works(monkeypatch):
    from app.skills import grasp

    plan = grasp.plan_grasps
    monkeypatch.setattr(grasp, "plan_grasps", lambda *a: plan(*a)[:1])
    first = skill().pick_hold("follower_1", piece()).observations
    again = skill().pick_hold("follower_1", piece(), avoid={first["grasp_key"]})
    assert again.status == "SUCCESS"
    assert again.observations["grasp_key"] == first["grasp_key"]


def test_the_key_stays_when_the_piece_moved_a_little():
    a = skill().pick_hold("follower_1", piece()).observations
    b = skill().pick_hold("follower_1", piece(x=158.0, y=326.0, yaw=4.0)).observations
    assert a["grasp_key"] == b["grasp_key"] and a["grasp_at_mm"] != b["grasp_at_mm"]


# ---------------- 조립 ----------------
MISS = {"run_status": "MISSED", "grasp_key": "k1", "grasp_at_mm": [1, 2, 3], "grasp_yaw_deg": 0.0}


def begin(two, retry=True):
    sk, seen, notes = Skills(), [], []
    w = ws(("soma_p", "S1"))
    w["timestamp"] = time.time()
    a = flow(two, sk, lambda: w)
    a.retry_other = retry
    a.note = lambda kind, data: notes.append((kind, data))
    make = a.make_skill

    def spy(arms):
        s = make(arms)
        pick = s.pick_hold
        s.pick_hold = lambda arm, obj, **kw: seen.append(kw.get("avoid")) or pick(arm, obj, **kw)
        return s

    a.make_skill = spy
    sk.pick = lambda arm, obj: ("FAILED", "GRASP_FAILED", dict(MISS))
    a.start()
    a.tick(True, set())
    settle(a, two)
    for arm in list(two.arm_stops):  # 두뇌의 자동 풀림 대신 (같은 길 — 팔 정지 표시도 풂)
        assert two.release_arm(arm).ok
    return a, w, seen, notes


def test_a_miss_waits_for_a_new_photo_then_avoids_that_grasp(two):
    a, w, seen, notes = begin(two)
    a.tick(True, set())
    assert seen == [None]  # 빗나가기 전 사진으로는 다시 집지 않는다
    w["timestamp"] = time.time() + 1
    a.tick(True, set())
    settle(a, two)
    assert seen == [None, {"k1"}]
    assert "soma_p" in a.excluded  # 횟수 2번은 그대로
    kind, data = notes[0]
    assert kind == "grasp_miss" and data["piece"] == "soma_p" and data["arm"] == "follower_1"
    assert data["piece_pose"] == [150.0, 330.0, 0.0] and data["grasp_at_mm"] == [1, 2, 3]


def test_turned_off_it_retries_the_same_way(two):
    a, _, seen, notes = begin(two, retry=False)
    a.tick(True, set())
    settle(a, two)
    assert seen == [None, None] and len(notes) == 2  # 기록은 늘 남긴다


def test_a_new_start_forgets_the_misses(two):
    a, *_ = begin(two)
    assert a.missed == {"soma_p": {"k1"}}
    a.start()
    assert a.missed == {}


def test_config():
    assert grasp_config.GraspConfig().retry_other is True
    with pytest.raises(ValueError, match="retry_other"):
        grasp_config.from_dict({"retry_other": 1})


# ---------------- 자세를 잘못 본 조각 (결정 10) ----------------
def test_a_refused_piece_is_tried_again_when_the_next_photo_sees_another_height(two):
    sk = Skills()
    w = ws(("soma_t", "S1"))
    obj = w["objects"][0]
    obj["pose_mm"][2] = 25.0  # 누운 T 를 세워진 것으로 봄
    sk.pick = lambda arm, o: (
        "SUCCESS"
        if o.pose_mm[2] < 20
        else ("FAILED", "GRASP_FAILED", {"stage": "plan", "piece_pose_refused": True})
    )
    a = flow(two, sk, lambda: w)
    a.start()
    a.tick(True, set())
    settle(a, two)
    a.tick(True, set())
    assert len(sk.calls) == 1  # 같은 사진 값이면 되풀이하지 않는다
    obj["pose_mm"][2] = 12.5
    a.tick(True, set())
    settle(a, two)
    assert len(sk.calls) == 2 and a.holding["follower_1"][0] == "soma_t"
