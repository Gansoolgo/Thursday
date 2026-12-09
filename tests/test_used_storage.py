# ruff: noqa: F811, F401  (test_brain_v2 의 fixture 를 가져다 쓴다)
"""수납칸에서 사람이 가져간 조각 = 쓴 조각 — 두뇌 연결 (F2 · WBS 2.1).

계산은 app/core/used_watch.py (tests/test_used_watch.py). 여기서는 두뇌가 새 World State 마다
UsedWatch 를 부르고, 결과를 "쓴 조각" 목록(via "storage")에 넣는지, 로봇이 집는 · 쥔 조각과
손에 가린 칸 · 믿을 수 없는 판단은 넣지 않는지, 조립 흐름이 그 순서로 다음 조각을 고르는지 본다.
팔은 움직이지 않는다 (가짜 Skill · mock 팔).
"""

from test_assembly import SETTINGS, STORAGE, Skills, next_pieces
from test_brain_v2 import Clock, World, clock, hub, make, said, voice, wait_until
from test_brain_v2 import world as world_fixture  # noqa: F401

from app.core import brain as br

world = world_fixture
CENTER = {"S1": (100.0, 400.0), "S2": (150.0, 400.0), "S3": (200.0, 400.0)}


def scene(t: float, *pieces, hands=(), valid=True) -> dict:
    """수납칸 S1~S3 이 있는 World State. pieces: (조각 종류, 칸)."""
    slots = {
        sid: {"zone": "storage", "center_mm": [x, y, 0.0], "occupied_by": None}
        for sid, (x, y) in CENTER.items()
    }
    objs = []
    for cls, sid in pieces:
        oid = f"{cls}_0"
        x, y = CENTER.get(sid, (300.0, 300.0))
        objs.append({"id": oid, "cls": cls, "confidence": 0.9, "pose_mm": [x, y, 12.5],
                     "yaw_deg": 0.0, "slot_id": sid})  # fmt: skip
        if sid in slots:
            slots[sid]["occupied_by"] = oid
    return {"scene_id": "t", "timestamp": t, "objects": objs, "slots": slots,
            "robots": {}, "hands": [dict(h) for h in hands],
            "safety": {"estop": False, "human_in_zone": False}, "valid": valid}  # fmt: skip


def frames(b, world, clock, n, *pieces, **kw):
    """새 판단 n 개를 차례로 보여 주고 tick (손 감지는 계속 돎)."""
    for _ in range(n):
        clock.t += 0.5
        b.eyes([], t=clock.t)
        world.ws = scene(clock.t, *pieces, **kw)
        b.tick()


def test_a_piece_taken_from_storage_becomes_used(hub, world, clock, said):
    b = make(hub, world, clock, said)
    frames(b, world, clock, 1, ("soma_p", "S1"), ("soma_t", "S2"))
    frames(b, world, clock, br.USED_MISSES - 1, ("soma_p", "S1"))
    assert b.used_pieces() == []  # 아직 USED_MISSES 번이 안 됨
    frames(b, world, clock, 1, ("soma_p", "S1"))
    assert b.used_pieces() == ["soma_t"]
    assert b.used[-1]["via"] == "storage"
    assert any("수납칸 S2 에서 사라짐" in s["t"] for s in b.log.steps())


def test_taken_order_is_kept(hub, world, clock, said):
    b = make(hub, world, clock, said)
    frames(b, world, clock, 1, ("soma_p", "S1"), ("soma_t", "S2"), ("soma_l", "S3"))
    frames(b, world, clock, 1, ("soma_p", "S1"), ("soma_l", "S3"))  # T 먼저
    frames(b, world, clock, br.USED_MISSES, ("soma_p", "S1"))  # 그다음 L
    assert b.used_pieces() == ["soma_t", "soma_l"]


def test_a_hand_over_the_slot_or_an_untrusted_view_does_not_count(hub, world, clock, said):
    b = make(hub, world, clock, said)
    frames(b, world, clock, 1, ("soma_t", "S2"))
    near = {"pose_mm": [150.0, 410.0, 50.0]}  # S2 가까이 손 — 가린 것일 수 있다
    frames(b, world, clock, br.USED_MISSES + 1, hands=[near])
    frames(b, world, clock, br.USED_MISSES + 1, valid=False)
    assert b.used_pieces() == []


def test_a_piece_seen_elsewhere_on_the_mat_is_not_used(hub, world, clock, said):
    b = make(hub, world, clock, said)
    frames(b, world, clock, 1, ("soma_t", "S2"))
    frames(b, world, clock, br.USED_MISSES + 1, ("soma_t", "H1"))  # 전달 칸 · 다른 자리
    assert b.used_pieces() == []


def test_a_piece_the_robot_job_picks_is_not_used(hub, world, clock, said):
    """말로 시킨 일이 집는 조각은 수납칸에서 사라져도 사람이 가져간 것이 아니다."""
    b = make(hub, world, clock, said)
    frames(b, world, clock, 1, ("soma_t", "S2"))
    b.job = {"m": {"done": False}, "steps": [{"skill": "hand_over",
             "args": {"object_id": "soma_t_0"}}]}  # fmt: skip
    for _ in range(br.USED_MISSES + 1):
        clock.t += 0.5
        b.eyes([], t=clock.t)
        world.ws = scene(clock.t)
        b._watch_storage()
    assert b.used_pieces() == []


def test_a_piece_the_assembly_holds_is_not_used(hub, world, clock, said):
    b = make(hub, world, clock, said)
    sk = Skills(ok_arms=("follower_1",))
    a = b.attach_assembly(sk.make, SETTINGS, STORAGE)
    frames(b, world, clock, 1, ("soma_t", "S2"))
    a.holding = {"follower_1": ("soma_t", "soma_t_0")}
    frames(b, world, clock, br.USED_MISSES + 1)
    assert b.used_pieces() == []


def test_assembly_picks_the_next_piece_after_the_one_taken(hub, world, clock, said):
    """조립 중 사람이 수납칸 조각을 가져가면 쓴 조각이 되고, 다음 조각은 그 뒤로 고른다."""
    hub.connect_arm("follower_b", "P3")
    b = make(hub, world, clock, said)
    sk = Skills(ok_arms=("follower_1",))
    sk.go.clear()  # 집기가 끝나지 않게 — 무엇을 집기 시작했는지만 본다
    a = b.attach_assembly(sk.make, SETTINGS, STORAGE)
    a.next_pieces = next_pieces
    world.ws = scene(clock.t, ("soma_t", "S2"))
    a.active = True  # 조립 중 (팔 1 만 집을 수 있음 — 팔 2 는 범위 미확인)
    a.holding = {"follower_1": ("soma_l", "soma_l_0")}  # 팔 1 은 쥔 채 기다림 → 새로 안 집음
    frames(b, world, clock, 1, ("soma_t", "S2"), ("soma_p", "S3"))
    frames(b, world, clock, br.USED_MISSES, ("soma_p", "S3"))
    assert b.used_pieces() == ["soma_t"]
    used, line, _ = a._line()
    assert used == ["soma_t"] and line[0] == "soma_t"
    sk.go.set()
