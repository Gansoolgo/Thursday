"""소마큐브 수납칸 정리 (app/core/layout.py, #16). 칸 자리는 docs/plan/slots-soma.md 표.

기준 하나: 팔이 움직이는 거리 합이 가장 짧게 — 칸에 든 조각은 그대로, 나머지는 가까운 빈칸.
"""

from __future__ import annotations

import itertools
import math
import time

import pytest

from app.core import layout as lo
from app.core.types import LayoutRequest, ObjectInfo, Slot

# config/slots_soma.yaml 칸 좌표 (가운데, 바깥 50 × 50)
# 12/04 확정 자리 (docs/plan/slots-soma.md, #184). 칸 ID 는 S1~S7 (제안서 1장).
# 팔 1 = S1~S3, 팔 2 = S4~S7.
CENTERS = {
    "S1": (135, 365),
    "S2": (215, 365),
    "S3": (135, 295),
    "S4": (385, 365),
    "S5": (465, 365),
    "S6": (385, 295),
    "S7": (465, 295),
}
ARM = {s: "follower_1" if int(s[1:]) <= 3 else "follower_2" for s in CENTERS}
HANDOVER = {"follower_1": (60.0, 130.0), "follower_2": (520.0, 130.0)}
H_OF = {"follower_1": "H1", "follower_2": "H2"}
PIECES = ["soma_v", "soma_l", "soma_t", "soma_z", "soma_a", "soma_b", "soma_p"]


def _slots() -> list[Slot]:
    return [Slot(s, "storage", (x, y, 0.0), (50.0, 50.0), None) for s, (x, y) in CENTERS.items()]


def _objects(layout: dict[str, str | None]) -> list[ObjectInfo]:
    """조각 → 칸 (S*, H1 · H2, None = 칸 밖 (300, 200))."""
    hand = {"H1": HANDOVER["follower_1"], "H2": HANDOVER["follower_2"]}
    out = []
    for cls, sid in layout.items():
        xy = CENTERS.get(sid) or hand.get(sid) or (300.0, 200.0)
        out.append(ObjectInfo(f"{cls}_0", cls, 0.9, (*xy, 0.0), 0.0, sid))
    return out


def _request(layout) -> LayoutRequest:
    return LayoutRequest(_objects(layout), _slots(), {}, None, 1.0, 1.0)


def _ctx(**kw) -> lo.SomaLayoutContext:
    kw.setdefault("buffer_by_arm", dict(H_OF))
    return lo.SomaLayoutContext(arm_of=dict(ARM), handover_mm=dict(HANDOVER), **kw)


START = dict(zip(PIECES, CENTERS, strict=True))  # 조각 i → 칸 i (모두 칸에 있음)
# 조립이 끝나 조각이 모두 칸 밖에 있음 → 어느 칸에나 놓을 수 있음
RETURNED: dict[str, str | None] = dict.fromkeys(PIECES)


def test_pieces_already_in_slots_stay():
    """칸에 든 조각은 그대로 — 안 옮기는 게 가장 짧다."""
    r = lo.assign(_request(START), _ctx())
    assert r.method == "nearest"
    assert r.assignment == {f"{c}_0": s for c, s in START.items()}
    assert lo.to_steps(_request(START), r, _ctx()) == []


def test_handover_piece_goes_to_nearest_empty_slot_on_its_arm():
    """H1 의 L → 팔 1 쪽 빈칸 중 H1(60,130)에서 가장 가까운 칸. 팔 2 쪽 칸은 안 됨."""
    layout = {k: v for k, v in dict(START, soma_l="H1").items() if k != "soma_t"}  # S2 · S3 빔
    r = lo.assign(_request(layout), _ctx())
    # S3(135,295) 거리 181, S2(215,365) 거리 281 → S3
    assert r.assignment["soma_l_0"] == "S3"
    layout2 = dict(START, soma_v="H2")  # V 원래 S1 → 비고, V 는 H2(팔 2)
    del layout2["soma_t"]  # S3 비움 — 팔 2 쪽 빈칸 없음
    with pytest.raises(ValueError, match="빈 수납칸이 모자람"):
        lo.assign(_request(layout2), _ctx())


def test_choice_is_the_shortest_total_distance():
    """여러 조각이면 (집는 곳 → 놓는 칸) 거리 합이 가장 짧은 짝 — 모든 경우와 견줘 봄."""
    layout = dict.fromkeys(PIECES[:3])  # 세 조각이 칸 밖 (300, 200)
    req, ctx = _request(layout), _ctx()
    r = lo.assign(req, ctx)
    best = min(
        sum(math.dist((300.0, 200.0), CENTERS[s]) for s in perm)
        for perm in itertools.permutations(CENTERS, 3)
    )
    assert lo.travel_mm(req, r, ctx) == pytest.approx(best)


def test_costs_are_pick_distance_sums():
    """cost_before · cost_after = 꺼내기 거리 합 (칸 → 그 팔 전달 칸, interfaces.md 6장)."""
    req, ctx = _request(START), _ctx()
    r = lo.assign(req, ctx)
    want = sum(math.dist(CENTERS[s], HANDOVER[ARM[s]]) for s in CENTERS)
    assert r.cost_before == pytest.approx(want) and r.cost_after == pytest.approx(want)


def test_plan_moves_uses_free_slot_first():
    cur = {"a": "S1", "b": "S2"}
    steps = lo.plan_moves(cur, {"a": "S3", "b": "S1"})
    assert steps == [("a", "S1", "S3"), ("b", "S2", "S1")]


def test_plan_moves_swap_needs_buffer():
    """꽉 찬 고리(서로 자리 바꾸기)는 임시 칸을 한 번 거쳐 3번에 끝난다."""
    cur = {"a": "S1", "b": "S2"}
    steps = lo.plan_moves(cur, {"a": "S2", "b": "S1"}, buffer_slot="H1")
    assert steps == [("a", "S1", "H1"), ("b", "S2", "S1"), ("a", "H1", "S2")]
    with pytest.raises(ValueError, match="임시 칸"):
        lo.plan_moves(cur, {"a": "S2", "b": "S1"})


def test_to_steps_matches_plan_step_shape():
    req, ctx = _request(RETURNED), _ctx()
    steps = lo.to_steps(req, lo.assign(req, ctx), ctx)
    assert len(steps) == 7 and all(set(s) == {"skill", "object_id", "slot_id"} for s in steps)
    assert all(s["skill"] == "pick_place" for s in steps)


@pytest.mark.parametrize(
    ("change", "msg"),
    [
        (lambda c: c.arm_of.pop("S1"), "닿는 팔"),
        (lambda c: c.handover_mm.pop("follower_2"), "전달 칸 위치"),
    ],
)
def test_rejects_bad_input(change, msg):
    ctx = _ctx()
    change(ctx)
    with pytest.raises(ValueError, match=msg):
        lo.assign(_request(RETURNED), ctx)


def test_more_pieces_than_slots_rejected():
    req = _request(RETURNED)
    req.free_slots = req.free_slots[:6]
    with pytest.raises(ValueError, match="칸이 모자람"):
        lo.assign(req, _ctx())


def test_seven_pieces_finish_fast():
    t0 = time.perf_counter()
    lo.assign(_request(RETURNED), _ctx())
    assert time.perf_counter() - t0 < 2.0


def test_soma_context_reads_config():
    slots, ctx = lo.soma_context()
    assert [s.id for s in slots] == [f"S{i}" for i in range(1, 8)]
    assert ctx.buffer_by_arm == {"follower_1": "H1", "follower_2": "H2"}
    assert ctx.arm_of["S1"] == "follower_1" and ctx.arm_of["S7"] == "follower_2"


def test_plan_moves_rejects_move_between_arms():
    """S2(팔 1) → S7(팔 2): 두 칸에 모두 닿는 팔이 없어 못 옮긴다 (Gate 7번과 같은 조건)."""
    with pytest.raises(ValueError, match="한 팔로"):
        lo.plan_moves({"l": "S2"}, {"l": "S7"}, arm_of=ARM)
    # 칸 밖에서는 됨
    assert lo.plan_moves({"l": None}, {"l": "S7"}, arm_of=ARM) == [("l", None, "S7")]


def test_swap_uses_buffer_on_that_arms_side():
    """팔 2 쪽 자리 바꾸기는 팔 2 전달 칸(H2)을 임시로 쓴다 (H1 은 팔 2 가 닿지 않음)."""
    arm = {**ARM, "H1": "follower_1", "H2": "follower_2"}
    steps = lo.plan_moves(
        {"a": "S5", "b": "S6"},
        {"a": "S6", "b": "S5"},
        arm_of=arm,
        buffer_by_arm={"follower_1": "H1", "follower_2": "H2"},
    )
    assert steps == [("a", "S5", "H2"), ("b", "S6", "S5"), ("a", "H2", "S6")]


# ---------------- 옮기는 순서: 로봇이 스스로 정함 ----------------

POS = {**CENTERS, "H1": HANDOVER["follower_1"], "H2": HANDOVER["follower_2"]}
ARM_H = {**ARM, "H1": "follower_1", "H2": "follower_2"}


def test_nearest_first_from_where_the_hand_is():
    """옮길 수 있는 것 중 팔이 지금 있는 곳에서 가장 가까운 것부터 (팔 1 은 H1 근처에서 시작)."""
    cur = {"far": "S2", "near": None}
    pos = {**POS, "near": (100.0, 150.0)}  # 칸 밖, H1 바로 옆
    steps = lo.plan_moves(cur, {"far": "S1", "near": "S3"}, arm_of=ARM_H, pos=pos, start=HANDOVER)
    assert [s[0] for s in steps] == ["near", "far"]
    # 위치를 모르면 예전처럼 적힌 순서
    assert [s[0] for s in lo.plan_moves(cur, {"far": "S1", "near": "S3"})] == ["far", "near"]


def test_order_is_shortest_including_empty_moves():
    """팔이 움직이는 거리 합(빈손 + 쥐고)이 가장 짧은 순서 (#16, 왔다 갔다 줄이기).

    가까운 것 먼저였다면 a → c → b (902 mm). 전부 따지면 a → b → c (746 mm) 가 더 짧다.
    """
    cur = {"a": None, "b": None, "c": None}
    pos = {**POS, "a": (130.0, 140.0), "b": (330.0, 250.0), "c": (140.0, 300.0)}
    tgt = {"a": "S2", "b": "S3", "c": "S1"}
    steps = lo.plan_moves(cur, tgt, arm_of=ARM_H, pos=pos, start=HANDOVER)
    assert [s[0] for s in steps] == ["a", "b", "c"]
    greedy = [(o, None, tgt[o]) for o in ("a", "c", "b")]
    assert lo.order_travel_mm(steps, pos, ARM_H, HANDOVER) < lo.order_travel_mm(
        greedy, pos, ARM_H, HANDOVER
    )


def test_blocked_waits_until_its_slot_is_cleared():
    """가려는 칸에 다른 조각이 있으면 그 조각을 먼저 치운 뒤 옮긴다 (가까워도 기다림)."""
    cur = {"x": "H1", "y": "S1"}  # x 는 팔 1 바로 앞이지만 가려는 S1 에 y 가 있음
    steps = lo.plan_moves(cur, {"x": "S1", "y": "S3"}, arm_of=ARM_H, pos=POS, start=HANDOVER)
    assert steps == [("y", "S1", "S3"), ("x", "H1", "S1")]


def test_unsure_pieces_go_last():
    """겹쳤거나 잘 안 보이는(defer) 조각은 가까워도 맨 뒤 — 다른 것을 치운 뒤 다시 본다."""
    cur = {"unsure": "H1", "ok": "S2"}
    tgt = {"unsure": "S3", "ok": "S1"}
    steps = lo.plan_moves(cur, tgt, arm_of=ARM_H, pos=POS, start=HANDOVER, defer={"unsure"})
    assert [s[0] for s in steps] == ["ok", "unsure"]


def test_unknown_position_goes_after_known():
    """위치를 모르는 조각은 거리 0 으로 보고 먼저 고르지 않는다 — 아는 것 뒤에."""
    cur = {"unknown": None, "far": "S2"}
    steps = lo.plan_moves(
        cur, {"unknown": "S3", "far": "S1"}, arm_of=ARM_H, pos=POS, start=HANDOVER
    )
    assert [s[0] for s in steps] == ["far", "unknown"]
