"""소마큐브 수납칸 정리 최적화 (app/core/layout.py, #16). 칸 자리는 docs/plan/slots-soma.md 표."""

from __future__ import annotations

import itertools
import time

import pytest

from app.core import layout as lo
from app.core.types import LayoutRequest, ObjectInfo, Slot

# config/slots_soma.yaml 칸 좌표 (가운데, 바깥 50 × 50), 칸 ID 는 S1~S7 (제안서 1장)
CENTERS = {
    "S1": (135, 365),
    "S2": (215, 365),
    "S3": (135, 285),
    "S4": (215, 285),
    "S5": (385, 365),
    "S6": (465, 365),
    "S7": (385, 285),
}
ARM = {s: "follower_1" if int(s[1:]) <= 4 else "follower_2" for s in CENTERS}
HANDOVER = {"follower_1": (60.0, 130.0), "follower_2": (520.0, 130.0)}
PIECES = ["soma_v", "soma_l", "soma_t", "soma_z", "soma_a", "soma_b", "soma_p"]


def _slots() -> list[Slot]:
    return [Slot(s, "storage", (x, y, 0.0), (50.0, 50.0), None) for s, (x, y) in CENTERS.items()]


def _objects(layout: dict[str, str | None]) -> list[ObjectInfo]:
    out = []
    for cls, sid in layout.items():
        pose = (*CENTERS[sid], 0.0) if sid else (300.0, 200.0, 0.0)
        out.append(ObjectInfo(f"{cls}_0", cls, 0.9, pose, 0.0, sid))
    return out


def _request(layout, usage=None, alpha=1.0, beta=1.0) -> LayoutRequest:
    return LayoutRequest(_objects(layout), _slots(), usage or {}, None, alpha, beta)


def _ctx(**kw) -> lo.SomaLayoutContext:
    kw.setdefault("buffer_slot", "H1")
    return lo.SomaLayoutContext(arm_of=dict(ARM), handover_mm=dict(HANDOVER), **kw)


START = dict(zip(PIECES, CENTERS, strict=True))  # 조각 i → 칸 i
# 조립이 끝나 조각이 모두 칸 밖에 있음 → 어느 칸에나 놓을 수 있음 (팔 쪽을 바꾸는 시험은 이것으로)
RETURNED: dict[str, str | None] = dict.fromkeys(PIECES)


def test_fusion_gives_each_piece_its_own_slot():
    r = lo.assign(_request(START), _ctx())
    assert r.method == "fusion"
    assert sorted(r.assignment) == sorted(f"{c}_0" for c in PIECES)
    assert sorted(r.assignment.values()) == sorted(CENTERS)  # 7칸에 하나씩


@pytest.mark.parametrize("method", ["usage_only", "space_only", "fusion"])
def test_never_worse_than_now(method):
    """지금 배치도 후보 중 하나라서, 고른 배치의 비용은 지금보다 크지 않다."""
    ctx = _ctx(sizes_mm={"soma_l": (75, 25)})
    r = lo.assign(_request(START, usage={"soma_p": 5.0}), ctx, method)
    assert r.cost_after <= r.cost_before + 1e-6


def test_brute_force_is_truly_minimal():
    """고른 배치보다 비용이 작은 배치가 5040개 안에 없다 (직접 다시 세어 확인)."""
    req, ctx = _request(START, usage={"soma_z": 3.0}), _ctx(orders=[PIECES])
    r = lo.assign(req, ctx)
    slots, ids = {s.id: s for s in req.free_slots}, [o.id for o in req.objects]
    for perm in itertools.permutations(CENTERS):
        t = lo.terms(dict(zip(ids, perm, strict=True)), req.objects, slots, ctx, req.usage_stats)
        assert lo.weighted(t, "fusion", 1.0, 1.0, ctx) >= r.cost_after - 1e-6


def test_fixed_home_keeps_layout():
    r = lo.assign(_request(START), _ctx(), "fixed_home")
    assert r.assignment == {f"{c}_0": s for c, s in START.items()}
    assert r.cost_before == r.cost_after


def test_usage_only_puts_frequent_piece_nearest_handover():
    """자주 쓰는 조각이 전달 칸에서 가장 가까운 칸으로 간다 (칸 3: 왼쪽 전달 칸까지 약 165 mm)."""
    r = lo.assign(_request(RETURNED, usage={"soma_p": 10.0}), _ctx(), "usage_only")
    near = min(CENTERS, key=lambda s: lo._dist(CENTERS[s], HANDOVER[ARM[s]]))
    assert r.assignment["soma_p_0"] == near


def test_alternating_order_gets_no_same_arm_pairs():
    """조립 순서가 있으면 연달아 쓰는 두 조각을 다른 팔 쪽에 놓는다 (4 · 3 칸이라 가능)."""
    ctx = _ctx(orders=[PIECES], gamma=10_000.0, delta=0.0)
    r = lo.assign(_request(RETURNED), ctx)
    arms = [ARM[r.assignment[f"{c}_0"]] for c in PIECES]
    assert all(a != b for a, b in itertools.pairwise(arms))
    # 칸 i 그대로(팔 1 이 연달아 4번)는 번갈기 벌점이 있음
    before = [ARM[START[c]] for c in PIECES]
    assert any(a == b for a, b in itertools.pairwise(before))


def test_no_order_balances_two_arms():
    """순서를 모르면 두 팔에 맡긴 조각 수 차이로 잰다: 4 · 3 이 가장 고름."""
    req = _request(dict.fromkeys(PIECES[:4]))  # 조각 4개만, 칸 밖
    r = lo.assign(req, _ctx(gamma=10_000.0, delta=0.0))
    arms = [ARM[s] for s in r.assignment.values()]
    assert arms.count("follower_1") == 2 and arms.count("follower_2") == 2


def test_long_piece_goes_to_slot_with_fewest_neighbors():
    """L 조각(75 mm)은 튀어나오므로 이웃 칸이 가장 적은 칸으로 (칸 6: 이웃 1개)."""
    ctx = _ctx(sizes_mm={"soma_l": (75.0, 25.0)})
    r = lo.assign(_request(RETURNED), ctx, "space_only")
    nb = lo._neighbors({s.id: s for s in _slots()})
    assert nb[r.assignment["soma_l_0"]] == min(nb.values())


def test_grasp_penalty_moves_piece_away_from_unsure_slots():
    """매트 가까이 집기를 확인 못 한 칸(5~7) 벌점 → 그 조각은 1~4 칸으로."""
    pen = {("soma_v", s): 500.0 for s in ("S5", "S6", "S7")}
    r = lo.assign(_request(START), _ctx(grasp_penalty_mm=pen), "space_only")
    assert ARM[r.assignment["soma_v_0"]] == "follower_1"


def test_high_move_cost_keeps_current_layout():
    r = lo.assign(_request(START), _ctx(delta=1e9))
    assert r.assignment == {f"{c}_0": s for c, s in START.items()}


def test_piece_outside_slot_is_placed_and_counted():
    """칸 밖 조각(예: 사람이 쓰고 둔 것)도 빈칸에 배정되고, 정리 전 비용은 놓인 자리로 잰다."""
    layout = dict(START)
    layout["soma_p"] = None  # 칸 7 이 빔
    r = lo.assign(_request(layout), _ctx())
    assert r.assignment["soma_p_0"] in CENTERS
    with pytest.raises(ValueError, match="fixed_home"):
        lo.assign(_request(layout), _ctx(), "fixed_home")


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


def test_without_buffer_only_executable_layouts_are_chosen():
    """임시 칸이 없고 7칸이 꽉 차 있으면 옮길 수 없는 배치는 고르지 않는다 (지금 배치만 가능)."""
    r = lo.assign(_request(START, usage={"soma_p": 10.0}), _ctx(buffer_slot=None), "usage_only")
    assert r.assignment == {f"{c}_0": s for c, s in START.items()}


def test_to_steps_matches_plan_step_shape():
    req, ctx = _request(RETURNED, usage={"soma_p": 10.0}), _ctx()
    steps = lo.to_steps(req, lo.assign(req, ctx, "usage_only"), ctx)
    assert steps and all(set(s) == {"skill", "object_id", "slot_id"} for s in steps)
    assert all(s["skill"] == "pick_place" for s in steps)


@pytest.mark.parametrize(
    ("change", "msg"),
    [
        ({"method": "magic"}, "모르는 method"),
        ({"arm_of": {s: a for s, a in ARM.items() if s != "S7"}}, "닿는 팔"),
        ({"handover_mm": {"follower_1": (60.0, 130.0)}}, "전달 칸 위치"),
    ],
)
def test_rejects_bad_input(change, msg):
    method = change.pop("method", "fusion")
    kw = {"arm_of": dict(ARM), "handover_mm": dict(HANDOVER), **change}
    with pytest.raises(ValueError, match=msg):
        lo.assign(_request(START), lo.SomaLayoutContext(**kw), method)


def test_too_many_objects_rejected():
    objs = [ObjectInfo(f"x{i}", "x", 1.0, (0.0, 0.0, 0.0), None, None) for i in range(9)]
    slots = [Slot(str(i), "storage", (i * 80.0, 300.0, 0.0), (50.0, 50.0), None) for i in range(9)]
    ctx = lo.SomaLayoutContext({s.id: "follower_1" for s in slots}, {"follower_1": (0.0, 0.0)})
    with pytest.raises(ValueError, match="8개까지"):
        lo.assign(LayoutRequest(objs, slots, {}, None, 1.0, 1.0), ctx)


def test_seven_pieces_finish_fast():
    t0 = time.perf_counter()
    lo.assign(_request(START), _ctx(orders=[PIECES, PIECES[::-1]]))
    assert time.perf_counter() - t0 < 3.0


def test_same_arm_fn_overrides_pair_weights():
    """same_arm_fn 이 있으면 그 값을 번갈기로 쓴다 (D-14 고르기 기준)."""
    calls = []

    def fn(arm_of_piece):
        calls.append(dict(arm_of_piece))
        return 0.25

    req = _request(START)
    assign = {o.id: o.slot_id for o in req.objects}
    ctx = _ctx(same_arm_fn=fn, pair_weights={("soma_v", "soma_l"): 9.0})
    t = lo.terms(assign, req.objects, {s.id: s for s in req.free_slots}, ctx, {})
    assert t.alternation == 0.25 and calls
    assert set(calls[0]) == set(PIECES)


def test_soma_context_reads_config_and_policy():
    slots, ctx = lo.soma_context()
    assert [s.id for s in slots] == [f"S{i}" for i in range(1, 8)]
    assert ctx.buffer_by_arm == {"follower_1": "H1", "follower_2": "H2"}
    assert ctx.same_arm_fn is not None
    assert max(ctx.sizes_mm["soma_l"]) == 75.0  # L 조각 긴 쪽 3칸 × 25 mm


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


@pytest.mark.parametrize("method", ["usage_only", "space_only", "fusion"])
def test_chosen_layout_keeps_each_piece_on_its_arm_side(method):
    """칸에 들어 있던 조각은 다른 팔 쪽 칸으로 가지 않는다 (지어낸 순서 · 벌점이 커도)."""
    ctx = _ctx(
        orders=[PIECES],
        gamma=10_000.0,
        delta=0.0,
        buffer_by_arm={"follower_1": "H1", "follower_2": "H2"},
        sizes_mm={"soma_l": (75.0, 25.0)},
    )
    r = lo.assign(_request(START, usage={"soma_p": 10.0}), ctx, method)
    assert all(ARM[r.assignment[f"{c}_0"]] == ARM[s] for c, s in START.items())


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


def test_next_pick_is_nearest_to_where_the_last_piece_was_put():
    """하나 놓은 뒤에는 그 놓은 칸에서 가장 가까운 것을 집는다 (왔다 갔다 줄이기)."""
    cur = {"a": None, "b": None, "c": None}
    pos = {**POS, "a": (130.0, 140.0), "b": (330.0, 250.0), "c": (140.0, 300.0)}
    tgt = {"a": "S2", "b": "S4", "c": "S1"}
    steps = lo.plan_moves(cur, tgt, arm_of=ARM_H, pos=pos, start=HANDOVER)
    # a(H1 바로 옆) → S2 에 놓음 → S2(215,365) 에서 c(140,300) 99 mm, b(330,250) 163 mm
    assert [s[0] for s in steps] == ["a", "c", "b"]


def test_blocked_waits_until_its_slot_is_cleared():
    """가려는 칸에 다른 조각이 있으면 그 조각을 먼저 치운 뒤 옮긴다 (가까워도 기다림)."""
    cur = {"x": "H1", "y": "S1"}  # x 는 팔 1 바로 앞이지만 가려는 S1 에 y 가 있음
    steps = lo.plan_moves(cur, {"x": "S1", "y": "S4"}, arm_of=ARM_H, pos=POS, start=HANDOVER)
    assert steps == [("y", "S1", "S4"), ("x", "H1", "S1")]


def test_unsure_pieces_go_last():
    """겹쳤거나 잘 안 보이는(defer) 조각은 가까워도 맨 뒤 — 다른 것을 치운 뒤 다시 본다."""
    cur = {"unsure": "H1", "ok": "S2"}
    tgt = {"unsure": "S3", "ok": "S1"}
    steps = lo.plan_moves(cur, tgt, arm_of=ARM_H, pos=POS, start=HANDOVER, defer={"unsure"})
    assert [s[0] for s in steps] == ["ok", "unsure"]


def test_to_steps_defers_low_confidence_objects():
    """to_steps: 인식 신뢰도가 낮은(겹침 · 가림) 조각은 맨 뒤 단계."""
    slots, ctx = lo.soma_context()
    objs = [
        ObjectInfo("soma_v", "soma_v", 0.3, (60.0, 130.0, 0.0), None, "H1"),
        ObjectInfo("soma_l", "soma_l", 0.9, (140.0, 140.0, 0.0), None, None),
    ]
    req = LayoutRequest(objs, slots, {}, None, 1.0, 1.0)
    res = lo.assign(req, ctx, "fusion")
    order = [s["object_id"] for s in lo.to_steps(req, res, ctx)]
    assert order[-1] == "soma_v" and "soma_l" in order
