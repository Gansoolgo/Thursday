# ruff: noqa: F811, F401  (test_brain_v2 · test_assembly 의 fixture 를 가져다 쓴다)
"""큐브 판독을 조립 흐름에 연결 (grasp-rules-relax 결정 6, 12/12 "조건 붙인 2안").

가짜 판독 보고(CubeReport.to_dict 모양)를 조립 흐름에 넣고 tick 으로 본다.
- 확실한 판독을 받으면 다음 조각 고르기가 바뀐다. 판독기는 손이 빠진 뒤 한 번만 읽으므로
  두 번 확인은 하지 않는다 (12/12 사용자 결정, Codex R1-F2).
- 애매한 판독('P?' · 'P~' · 물을 것 · 형식 틀림)은 쓰지 않고 예전처럼 조각 종류만으로.
  손이 보여 기다리는 동안은 앞 판독 그대로.
- 위 카메라가 그 조각을 수납칸 · 전달 칸에서 지금 보지 않을 때만 쓴 조각으로 센다.
- 카메라가 칸에서 보기 전에 가져간 전달 칸 조각을 판독이 보면 그 칸 막힘을 푼다 (P2-3).
팔은 움직이지 않는다 (가짜 Skill · mock 허브).
"""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest
from test_assembly import Skills, flow, settle, two, ws
from test_brain_v2 import hub

from app.core import assembly as asm
from app.core import soma
from app.core.cube_advisor import CubeAdvisor
from app.ui.v2 import cube as cb
from app.ui.v2 import runtime
from app.vision import cube_live as cl
from app.vision import cube_reader as cr

# 세운 L + T (x · y 를 꽉 채워 격자를 밀 수 없음). 조각 종류만 보면 L · T 다음 1등은 V(210),
# 이 모습과 맞는 해답만 보면 1등은 Z(3) 이고 P 는 놓을 수 없다
L2 = frozenset({(1, 0, 0), (2, 0, 0), (2, 0, 1), (2, 0, 2)})
T2 = frozenset({(0, 2, 0), (1, 2, 0), (1, 2, 1), (2, 2, 0)})
LT = ("soma_l", "soma_t")
V0 = frozenset({(0, 0, 0), (1, 0, 0), (0, 1, 0)})  # 바닥 구석에 누운 V


def report(pieces, order=None, status="reading", ambiguous=()):
    """가짜 판독 보고 (CubeReport.to_dict 모양)."""
    order = [p[5:].upper() for p in pieces] if order is None else order
    return {
        "pieces": {p: sorted(map(list, c)) for p, c in pieces.items()},
        "order": list(order),
        "pose": [0.0, 0.0, 0.0],
        "new": None,
        "ways_left": 1,
        "status": status,
        "ambiguous": list(ambiguous),
    }


class Reader:
    """가짜 판독 스레드: 보낼 보고를 바꿔 넣고, 부를 때마다 새 화면 시각으로 돌려준다."""

    def __init__(self, rep=None):
        self.rep, self.t = rep, 0.0

    def __call__(self):
        if self.rep is None:
            return (None, None)
        self.t += 1.0
        return (self.rep, self.t)


def _flow(two, world, used=LT, rep=None):
    """진짜 soma 로 고르는 조립 흐름 + 가짜 판독. 사람이 used 를 썼다."""
    sk = Skills(ok_arms=("follower_1",))
    a = flow(two, sk, lambda: world["ws"])
    a.next_pieces = soma.next_pieces
    a.used_fn = lambda: list(used)
    a.cube = Reader(rep)
    return a, sk


def _lt():
    return report({"soma_l": L2, "soma_t": T2})


# ---------------- 다음 조각 고르기가 바뀐다 ----------------
def test_without_a_reading_it_chooses_by_kind(two):
    world = {"ws": ws(("soma_v", "S1"), ("soma_z", "S2"))}
    a, sk = _flow(two, world)
    a.start()
    a.tick(True, set())
    assert sk.calls[0][2] == "soma_v"  # 조각 종류만: V 가 1등


def test_a_sure_reading_changes_the_next_piece(two):
    world = {"ws": ws(("soma_v", "S1"), ("soma_z", "S2"))}
    a, sk = _flow(two, world, rep=_lt())
    a.start()
    a.tick(True, set())  # 판독을 받고 바로 고른다
    assert a.bench.seen == {"soma_l": L2, "soma_t": T2}
    assert sk.calls[0][2] == "soma_z"  # 놓인 모습과 맞는 해답: Z 가 1등


def test_a_new_reading_replaces_the_last_one(two):
    world = {"ws": ws(("soma_v", "S1"))}
    a, _ = _flow(two, world, rep=report({"soma_l": L2}))
    a._cube_sync(world["ws"])
    assert a.bench.seen == {"soma_l": L2}
    a.cube.rep = _lt()  # 다음 조각을 놓았다
    a._cube_sync(world["ws"])
    assert a.bench.seen == {"soma_l": L2, "soma_t": T2}


def test_the_same_report_is_looked_at_once(two):
    """판독 스레드가 새 화면을 아직 안 읽었으면 (같은 시각) 다시 보지 않는다."""
    world = {"ws": ws(("soma_v", "S1"))}
    a, _ = _flow(two, world)
    a.cube = lambda: (_lt(), 5.0)
    a._cube_sync(world["ws"])
    assert a.cube_at == 5.0 and a.bench.seen == {"soma_l": L2, "soma_t": T2}
    a.cube = lambda: (report({}), 5.0)  # 같은 시각의 다른 보고는 새 판독이 아니다
    a._cube_sync(world["ws"])
    assert a.bench.seen == {"soma_l": L2, "soma_t": T2}


def test_held_piece_placed_differently_is_told_and_chosen_again(two):
    """B14: 쥔 P 가 놓인 L · T 모습으로는 다음에 안 맞는다 → 알리고 줄에서 뺀다."""
    world = {"ws": ws(("soma_z", "S2"))}
    a, _ = _flow(two, world, rep=_lt())
    a.holding["follower_1"] = ("soma_p", "soma_p_0")
    assert a._line()[1] == ["soma_l", "soma_t", "soma_p"]
    said = a._cube_sync(world["ws"])
    assert len(said) == 1 and "다르게 놓으셨네요" in said[0] and "P 조각" in said[0]
    assert a._line()[1] == ["soma_l", "soma_t"]
    assert a._cube_sync(world["ws"]) == []  # 같은 판독이 되풀이돼도 다시 말하지 않는다


# ---------------- 애매하면 예전 그대로 ----------------
def _ambiguous_reports():
    lt = {"soma_l": L2, "soma_t": T2}
    return [
        report(lt, order=["L", "T?"]),  # 확실하지 않음
        report(lt, order=["L", "T~"]),  # 확실하지 않아 옮김으로 봄
        report(lt, order=["L"]),  # 표시 없는 조각
        report(lt, ambiguous=[{"kind": "seat", "say": "꾹 눌러 주실래요?", "options": []}]),
        report(lt, status="hand"),  # 손이 보여 기다리는 중 (앞 판독이 없으니 종류만)
        {"pieces": {"soma_l": [[1, 0]]}, "order": ["L"], "status": "reading"},  # 형식 틀림
        {"pieces": "깨짐", "order": ["L"], "status": "reading"},
    ]


def test_ambiguous_readings_keep_choosing_by_kind(two):
    for rep in _ambiguous_reports():
        world = {"ws": ws(("soma_v", "S1"), ("soma_z", "S2"))}
        a, sk = _flow(two, world, rep=rep)
        a.start()
        a._cube_sync(world["ws"])
        a.tick(True, set())
        assert "soma_t" not in a.bench.seen, rep
        assert sk.calls[0][2] == "soma_v", rep  # 조각 종류만 — 예전 그대로
        settle(a, two)


def test_an_unsure_piece_is_left_out_but_sure_ones_are_used(two):
    world = {"ws": ws(("soma_v", "S1"))}
    a, _ = _flow(two, world, rep=report({"soma_l": L2, "soma_t": T2}, order=["L", "T?"]))
    a._cube_sync(world["ws"])
    a._cube_sync(world["ws"])
    assert a.bench.seen == {"soma_l": L2}


def test_an_ambiguous_first_reading_is_not_used_until_a_clear_one(two):
    world = {"ws": ws(("soma_v", "S1"))}
    ask = [{"kind": "seat", "say": "꾹 눌러 주실래요?", "options": []}]
    a, _ = _flow(two, world, used=(), rep=report({"soma_l": L2, "soma_t": T2}, ambiguous=ask))
    a._cube_sync(world["ws"])
    assert a.bench.seen == {} and a._used() == []
    a.cube.rep = _lt()  # 다음 읽기 — 애매함이 풀렸다
    a._cube_sync(world["ws"])
    assert a.bench.seen == {"soma_l": L2, "soma_t": T2}


def test_a_broken_reader_is_no_reading(two):
    world = {"ws": ws(("soma_v", "S1"), ("soma_z", "S2"))}
    a, sk = _flow(two, world)

    def broken():
        raise RuntimeError("판독 스레드 멈춤")

    a.cube = broken
    a.start()
    a.tick(True, set())
    assert sk.calls[0][2] == "soma_v"


def test_no_reader_leaves_direct_readings_alone(two):
    """판독이 안 붙은 조립(가짜 장비)은 tick 이 판독 기록을 건드리지 않는다."""
    world = {"ws": ws(("soma_v", "S1"))}
    a, _ = _flow(two, world)
    a.cube = None
    a.bench.seen["soma_l"] = L2
    assert a._cube_sync(world["ws"]) == [] and a.bench.seen == {"soma_l": L2}


# ---------------- 완성 불가는 말만 하고 이어 간다 ----------------
def test_no_solution_reading_tells_but_keeps_handing_by_kind(two):
    t_over_l = frozenset({(0, 0, 0), (1, 0, 0), (2, 0, 0), (1, 1, 0)})  # L 과 겹친다
    world = {"ws": ws(("soma_v", "S1"))}
    a, sk = _flow(two, world, rep=report({"soma_l": L2, "soma_t": t_over_l}))
    a.start()
    said = a.tick(True, set())
    assert any("완성할 수 있는 경우가 없어요" in s for s in said)
    assert a.bench.strict(LT) == {}
    assert sk.calls and sk.calls[0][2] == "soma_v"  # 판독이 틀렸을 수 있다 — 종류만으로 이어 감


# ---------------- 쓴 조각 세기 (조건 2 · 3) ----------------
def test_a_piece_read_in_the_cube_and_not_in_a_slot_is_used(two):
    world = {"ws": ws(("soma_v", "S1"))}
    a, _ = _flow(two, world, used=(), rep=_lt())
    a._cube_sync(world["ws"])
    a._cube_sync(world["ws"])
    assert a._used() == ["soma_l", "soma_t"] and a.status()["cube_used"] == ["soma_l", "soma_t"]


def test_a_piece_the_camera_sees_in_storage_is_not_used(two):
    """조건 2: 판독이 틀렸다 — 위 카메라가 T 를 수납칸에서 보고 있다."""
    world = {"ws": ws(("soma_t", "S2"))}
    a, _ = _flow(two, world, used=(), rep=_lt())
    a._cube_sync(world["ws"])
    a._cube_sync(world["ws"])
    assert a._used() == ["soma_l"]
    assert a.bench.seen == {"soma_l": L2}  # 칸에 있는 조각은 큐브 모습에도 안 넣는다


def test_a_piece_the_camera_sees_in_a_handover_slot_is_not_used(two):
    world = {"ws": ws(("soma_t", "H1"))}
    a, _ = _flow(two, world, used=(), rep=_lt())
    a.handover_slot = {"follower_1": "H1"}
    a._cube_sync(world["ws"])
    a._cube_sync(world["ws"])
    assert a._used() == ["soma_l"]


def test_an_untrusted_world_state_does_not_count(two):
    world = {"ws": dict(ws(), valid=False)}
    a, _ = _flow(two, world, used=(), rep=_lt())
    a._cube_sync(world["ws"])
    a._cube_sync(world["ws"])
    assert a._used() == [] and a.bench.seen == {}
    a._cube_sync(ws())  # 믿을 수 있는 화면이 오면 센다
    assert a._used() == ["soma_l", "soma_t"]


def test_a_held_piece_is_never_counted_from_the_cube(two):
    world = {"ws": ws()}
    a, _ = _flow(two, world, used=(), rep=_lt())
    a.holding["follower_1"] = ("soma_t", "soma_t_0")
    a._cube_sync(world["ws"])
    a._cube_sync(world["ws"])
    assert a._used() == ["soma_l"]


def test_a_counted_piece_seen_back_in_storage_is_returned(two):
    """조건 3: 판독으로 센 조각이 수납칸에 다시 보이면 돌려놓은 것으로 (건넨 기록도 지움)."""
    world = {"ws": ws()}
    a, _ = _flow(two, world, used=(), rep=_lt())
    a._gave("follower_1", "soma_t", "hand")
    a._cube_sync(world["ws"])
    a._cube_sync(world["ws"])
    assert "soma_t" in a._used()
    world["ws"] = ws(("soma_t", "S2"))
    a._cube_sync(world["ws"])
    assert "soma_t" not in a.placed and "soma_t" not in a.cube_ok
    assert a._used() == ["soma_l"]


def test_a_piece_dropped_from_the_reading_is_no_longer_used(two):
    world = {"ws": ws()}
    a, _ = _flow(two, world, used=(), rep=_lt())
    a._cube_sync(world["ws"])
    a._cube_sync(world["ws"])
    a.cube.rep = report({"soma_l": L2}, order=["L", "T", "-T"])
    a._cube_sync(world["ws"])
    a._cube_sync(world["ws"])
    assert a._used() == ["soma_l"] and a.bench.seen == {"soma_l": L2}


def test_used_by_the_brain_comes_first_and_is_not_doubled(two):
    world = {"ws": ws()}
    a, _ = _flow(two, world, used=("soma_t",), rep=_lt())
    a._cube_sync(world["ws"])
    a._cube_sync(world["ws"])
    assert a._used() == ["soma_t", "soma_l"]


# ---------------- 전달 칸 막힘 풀기 (P2-3) ----------------
def _slot_ws(*pieces, occupied=None):
    w = ws(*pieces)
    w["slots"] = {"H1": {"occupied_by": occupied}}
    return w


def test_a_handover_piece_taken_before_the_camera_saw_it_unblocks_the_slot(two):
    world = {"ws": _slot_ws()}
    a, _ = _flow(two, world, used=(), rep=report({"soma_v": V0}))
    a.handover_slot = {"follower_1": "H1"}
    a._gave("follower_1", "soma_v", "H1")
    a.slot_wait["H1"] = "placed"  # 놓았는데 카메라가 칸에서 한 번도 못 봄
    assert a._slot_full("H1", world["ws"]) == "놓은 조각을 카메라가 아직 못 봄"
    a._note_slots(world["ws"])
    assert a.slot_wait == {"H1": "placed"}  # 판독 없이는 그대로 막힘 (예전 그대로)
    a._cube_sync(world["ws"])
    a._cube_sync(world["ws"])
    a._note_slots(world["ws"])
    assert a.slot_wait == {} and a._slot_full("H1", world["ws"]) is None


def test_a_slot_the_camera_still_sees_full_stays_blocked(two):
    world = {"ws": _slot_ws(occupied="x")}
    a, _ = _flow(two, world, used=(), rep=report({"soma_v": V0}))
    a.handover_slot = {"follower_1": "H1"}
    a._gave("follower_1", "soma_v", "H1")
    a.slot_wait["H1"] = "placed"
    a._cube_sync(world["ws"])
    a._cube_sync(world["ws"])
    a._note_slots(world["ws"])
    assert a.slot_wait == {"H1": "seen"}  # 칸이 차 보인다 — 예전처럼 빈 칸을 볼 때까지


# ---------------- 새 조립 ----------------
def test_a_new_assembly_ignores_the_old_cube_until_it_is_cleared(two):
    full = soma.solutions()[0]
    world = {"ws": ws()}
    a, _ = _flow(two, world, used=tuple(full), rep=report(full))  # 두뇌가 7조각을 다 썼다고 셈
    a._cube_sync(world["ws"])
    a._cube_sync(world["ws"])
    assert a._all_given()  # 지난 조립이 끝났다
    a.start()  # 새 조립
    assert a._used() == [] and a.bench.seen == {}
    a._cube_sync(world["ws"])
    a._cube_sync(world["ws"])
    assert a._used() == [] and a.bench.seen == {}  # 옛 큐브는 판독에서 빠질 때까지 안 받는다
    a.cube.rep = report({})  # 큐브를 치웠다
    a._cube_sync(world["ws"])
    a.cube.rep = _lt()  # 새로 놓았다
    a._cube_sync(world["ws"])
    a._cube_sync(world["ws"])
    assert a._used() == ["soma_l", "soma_t"]


def test_the_first_assembly_after_start_up_ignores_a_cube_left_from_before(two):
    """앱을 새로 켰다 — 조립 기록은 없는데 지난 큐브가 그대로 있다. 바로 '다 썼어요' 가 아니다."""
    world = {"ws": ws(("soma_v", "S1"))}
    a, sk = _flow(two, world, used=(), rep=report(soma.solutions()[0]))
    assert a.is_new()
    a.start()
    a.tick(True, set())
    a.tick(True, set())
    assert a.active and a._used() == [] and a.done_count == 0
    assert sk.calls and sk.calls[0][2] == "soma_v"


def test_continuing_an_assembly_keeps_what_was_read(two):
    world = {"ws": ws(("soma_v", "S1"))}
    a, _ = _flow(two, world, used=(), rep=_lt())
    a._cube_sync(world["ws"])
    a._cube_sync(world["ws"])
    a.start()  # 이어 하는 조립
    assert a._used() == ["soma_l", "soma_t"]


# ---------------- 연결 (runtime · CubeLoop) ----------------
def test_attach_cube_links_only_the_real_reader():
    loop = cb.CubeLoop(frames=lambda: (None, None, None, None), make_live=lambda: None)
    brain = SimpleNamespace(assembly=SimpleNamespace(cube=None), cube_loop=loop)
    runtime.attach_cube(brain)
    assert brain.assembly.cube == loop.latest
    fake = SimpleNamespace(assembly=SimpleNamespace(cube=None), cube_loop=cb.SampleCube())
    runtime.attach_cube(fake)
    assert fake.assembly.cube is None  # 가짜 장비 판독은 조립과 상관없는 흉내라 잇지 않는다
    runtime.attach_cube(SimpleNamespace(assembly=None, cube_loop=loop))  # 조립이 없어도 괜찮다


def test_cube_loop_latest_gives_the_last_report_and_its_frame_time():
    loop = cb.CubeLoop(frames=lambda: (None, None, None, None), make_live=lambda: None)
    assert loop.latest() == (None, None)
    rep = cl.CubeReport({"soma_l": L2}, ["L"], cr.CubePose(0.0, 0.0, 0.0), "soma_l", 3, "reading")
    loop.report, loop.read_at = rep, 12.5
    got, t = loop.latest()
    assert t == 12.5 and got == rep.to_dict()


def test_a_real_report_dict_is_read_by_the_assembly(two):
    """CubeReport.to_dict 그대로 넣어도 조립이 읽는다 (형식 맞춤)."""
    rep = cl.CubeReport(
        {"soma_l": L2, "soma_t": T2}, ["L", "T"], cr.CubePose(0, 0, 0), "soma_t", 3, "reading"
    )
    world = {"ws": ws()}
    a, _ = _flow(two, world, used=())
    a.cube = Reader(rep.to_dict())
    a._cube_sync(world["ws"])
    a._cube_sync(world["ws"])
    assert a.bench.seen == {"soma_l": L2, "soma_t": T2}


def test_the_assembly_takes_a_cube_source_when_made(two):
    sk = Skills()
    src = Reader()
    a = asm.Assembly(two, sk.make, flow(two, sk, ws).settings, world_state=ws, storage_arm={},
                     gate=lambda o, w: None, cube=src)  # fmt: skip
    assert a.cube is src


# ---------------- Codex R1 지적 재현 ----------------
def test_r1_f1_cube_counted_pieces_do_not_end_the_assembly(two):
    """판독으로만 센 조각으로 7개가 차도 조립 끝 · 쉬는 자세는 판독으로 정하지 않는다."""
    full = soma.solutions()[0]
    world = {"ws": ws()}
    a, _ = _flow(two, world, used=(), rep=report({}))  # 빈 큐브에서 시작
    a.start()
    a.cube.rep = report(full)
    a.tick(True, set())
    a.tick(True, set())
    a.tick(True, set())
    assert len(a.cube_used) == 7
    assert a.active and a.done_count == 0


def test_r1_f4_a_returned_piece_is_not_brought_back_by_the_old_reading(two):
    """돌려놓은 T 를 판독이 아직 옛 칸으로 말해도, 수납칸에서 다시 꺼낼 때 옛 칸을 쓰지 않는다."""
    world = {"ws": ws()}
    a, _ = _flow(two, world, used=(), rep=_lt())
    a._cube_sync(world["ws"])
    a._cube_sync(world["ws"])
    assert a._used() == ["soma_l", "soma_t"]
    for _ in range(3):  # 수납칸에 돌아옴 — 판독은 아직 옛 모습
        a._cube_sync(ws(("soma_t", "S2")))
    for _ in range(3):  # 사람이 T 를 다시 집어 들었다 (큐브에는 아직 안 놓음)
        a._cube_sync(ws())
    assert a._used() == ["soma_l"] and a.bench.seen == {"soma_l": L2}
    a.cube.rep = report({"soma_l": L2})  # 판독이 T 를 뺐다
    a._cube_sync(ws())
    a.cube.rep = _lt()  # 다시 놓았다 (같은 칸이어도 새 판독이면 받는다)
    a._cube_sync(ws())
    a._cube_sync(ws())
    assert a._used() == ["soma_l", "soma_t"]


def test_r1_f5_a_reader_not_ready_at_start_still_ignores_the_old_cube(two):
    world = {"ws": ws(("soma_v", "S1"))}
    a, _ = _flow(two, world, used=())
    a.start()  # 판독 스레드가 아직 첫 판독 전
    assert a.cube_stale is None
    a.cube.rep = report({"soma_l": L2, "soma_t": T2})  # 지난 큐브가 그대로 있었다
    for _ in range(3):
        a._cube_sync(world["ws"])
    assert a._used() == [] and a.bench.seen == {}
    a.cube.rep = report({"soma_l": L2}, order=["L", "T", "-T"])  # T 를 치웠다
    a._cube_sync(world["ws"])
    a.cube.rep = _lt()  # T 를 새로 놓았다 — L 은 여전히 지난 것
    a._cube_sync(world["ws"])
    a._cube_sync(world["ws"])
    assert a._used() == ["soma_t"]


def test_r1_f3_an_ambiguous_report_turns_the_reading_off_until_it_clears(two):
    world = {"ws": ws(("soma_z", "S2"))}
    a, _ = _flow(two, world, used=(), rep=_lt())
    a.holding["follower_1"] = ("soma_p", "soma_p_0")
    said = a._cube_sync(world["ws"])
    assert len(said) == 1 and "P 조각" in said[0]  # 처음 받을 때 한 번 알린다
    ask = [{"kind": "check", "say": "맞게 읽었나요?", "options": []}]
    a.cube.rep = report({"soma_l": L2, "soma_t": T2}, ambiguous=ask)
    assert a._cube_sync(world["ws"]) == []
    assert a.bench.seen == {} and a._used() == []  # 애매한 동안은 조각 종류만으로
    assert "soma_p" in a._line()[1]
    a.cube.rep = _lt()  # 다음 읽기에서 애매함이 풀렸다
    assert a._cube_sync(world["ws"]) == []  # 같은 모습 — 같은 말을 되풀이하지 않는다
    assert a.bench.seen == {"soma_l": L2, "soma_t": T2}


def test_r1_f3_a_hand_over_the_cube_keeps_the_last_reading(two):
    world = {"ws": ws()}
    a, _ = _flow(two, world, used=(), rep=_lt())
    a._cube_sync(world["ws"])
    a._cube_sync(world["ws"])
    a.cube.rep = report({"soma_l": L2, "soma_t": T2}, status="hand")
    a._cube_sync(world["ws"])
    assert a.bench.seen == {"soma_l": L2, "soma_t": T2} and a._used() == LT_LIST


LT_LIST = ["soma_l", "soma_t"]


# ---------------- Codex R1 재검토 (F3 · F4 · F5 open) ----------------
MULTI = [{"kind": "multi", "say": "두 개 이상을 같이 놓으셨네요.", "options": []}]


def test_r1b_f3_an_ambiguous_report_while_waiting_for_a_hand_also_turns_off(two):
    """한꺼번에 놓음: 판독기는 'multi' 애매함을 달고 다시 읽으려 status hand 로 기다린다."""
    world = {"ws": ws()}
    a, _ = _flow(two, world, used=(), rep=report({"soma_l": L2}))
    a._cube_sync(world["ws"])
    a.cube.rep = report({"soma_l": L2, "soma_t": T2}, status="hand", ambiguous=MULTI)
    a._cube_sync(world["ws"])
    assert a.bench.seen == {} and a._used() == []


def test_r1b_f4_a_piece_returned_while_unsure_is_not_brought_back(two):
    world = {"ws": ws()}
    a, _ = _flow(two, world, used=(), rep=_lt())
    a._cube_sync(world["ws"])
    a.cube.rep = report({"soma_l": L2, "soma_t": T2}, ambiguous=MULTI)
    a._cube_sync(world["ws"])  # 애매함 — 판독을 끔
    a._cube_sync(ws(("soma_t", "S2")))  # 그사이 T 를 수납칸에 돌려놓았다
    a.returned("soma_t")  # 두뇌도 돌려놓음을 알린다
    a.cube.rep = _lt()  # 애매함은 풀렸지만 판독은 아직 T 를 옛 칸으로 말한다
    a._cube_sync(ws())  # 사람이 T 를 다시 집어 들었다 (큐브에는 아직 안 놓음)
    assert a._used() == ["soma_l"] and a.bench.seen == {"soma_l": L2}


def test_r1b_f4_brain_return_alone_also_blocks_the_old_cells(two):
    world = {"ws": ws()}
    a, _ = _flow(two, world, used=(), rep=_lt())
    a._cube_sync(world["ws"])
    a.returned("soma_t")  # 두뇌가 먼저 알림
    a._cube_sync(ws())  # 판독은 아직 T 를 옛 칸으로 말한다
    assert a._used() == ["soma_l"]


def test_r1b_f5_the_reader_s_first_waiting_report_does_not_fix_the_old_cube(two):
    """판독기는 켤 때 status hand · 조각 없음으로 기다린 뒤 이미 놓인 조각을 읽는다."""
    world = {"ws": ws(("soma_v", "S1"))}
    a, _ = _flow(two, world, used=())
    a.start()
    a.cube.rep = report({}, status="hand")  # 켠 직전 — 아직 안 읽음
    a._cube_sync(world["ws"])
    a.cube.rep = _lt()  # 첫 실제 판독: 지난 큐브
    a._cube_sync(world["ws"])
    assert a._used() == [] and a.bench.seen == {}


def _plan(oid):
    return json.dumps(
        dict(
            decision="execute",
            goal="hand_over",
            task_id=None,
            question=None,
            reason=None,
            steps=[dict(skill="hand_over", object_id=oid, slot_id=None)],
        )
    )


def test_ai_reads_cells_and_announces_only_selected_piece(two):
    a, sk = _flow(two, {"ws": ws(("soma_v", "S1"), ("soma_z", "S2"))}, rep=_lt())
    requests = []

    def model(messages, schema):
        requests.append(json.loads(messages[-1]["content"]))
        return _plan("soma_v_0")

    a.advisor = CubeAdvisor(model)
    a.start()
    words = a.tick(True, set())
    a.advisor.future.result(timeout=2)
    if not a.jobs:
        words += a.tick(True, set())
    assert requests[0]["cells"] == _lt()["pieces"]
    assert "soma_v" in requests[0]["candidates"]
    assert asm.piece_name("soma_v") in " ".join(words)
    settle(a, two)
    assert sk.calls[0][2] == "soma_v"


def test_ai_prefetch_in_order(two, monkeypatch):
    monkeypatch.setattr(asm, "_opening_piece", lambda counts, previous: "soma_l")
    sk = Skills()
    a = flow(
        two, sk, lambda: ws(("soma_p", "S1"), ("soma_l", "S4"), ("soma_t", "S2"), ("soma_v", "S5"))
    )
    a.next_pieces = lambda seq: {
        (): {"soma_l": 9, "soma_p": 8, "soma_t": 7, "soma_v": 6},
        ("soma_l",): {"soma_t": 5, "soma_p": 2},
        ("soma_l", "soma_t"): {"soma_v": 2},
    }.get(tuple(seq), {})
    a.cube = Reader(report({}))
    requests = []

    def model(messages, schema):
        data = json.loads(messages[-1]["content"])
        requests.append(data)
        return _plan(next(iter(data["candidates"].values()))["object_id"])

    a.advisor = CubeAdvisor(model)
    a.start()
    sk.go.clear()
    try:
        words = a.tick(True, set())
        assert two.busy_arms() == {"follower_1", "follower_2"}
        assert a.order == ["soma_l", "soma_t"]
        assert not requests
        assert all(asm.piece_name(p) in " ".join(words) for p in a.order)
        a.tick(True, set())
        a.advisor.future.result(timeout=2)
        assert len(requests) == 1
        assert requests[0]["sequence"] == a.order
        assert list(requests[0]["candidates"]) == ["soma_v"]
    finally:
        sk.go.set()
    settle(a, two)
    assert len(a.holding) == 2
    assert a._due() == a.order[0]


def test_ai_timeout_and_stale_answer():
    release = threading.Event()

    def slow(messages, schema):
        release.wait(2)
        return _plan("v")

    options = {"V": {"object_id": "v", "ways": 1}}
    advisor = CubeAdvisor(slow, timeout=0)
    assert advisor.choose({}, [], options) == (False, None)
    assert advisor.choose({}, ["T"], options) == (False, None)
    release.set()
    advisor.future.result(timeout=2)
    assert advisor.choose({}, ["T"], options) == (False, None)


def test_ai_unknown_target_falls_back(two):
    a, sk = _flow(two, {"ws": ws(("soma_v", "S1"), ("soma_z", "S2"))}, rep=_lt())
    a.advisor = CubeAdvisor(lambda *_: _plan("unknown"))
    a.start()
    words = a.tick(True, set())
    a.advisor.future.result(timeout=2)
    if not a.jobs:
        words += a.tick(True, set())
    settle(a, two)
    assert sk.calls[0][2] == "soma_z"
    assert asm.piece_name("soma_z") in " ".join(words)


def test_ai_cannot_override_gate(two):
    a, sk = _flow(two, {"ws": ws(("soma_v", "S1"), ("soma_z", "S2"))}, rep=_lt())
    a.advisor = CubeAdvisor(lambda *_: _plan("soma_v_0"))
    a.gate = lambda oid, ws: "거절" if oid == "soma_v_0" else None
    a.start()
    words = a.tick(True, set())
    a.advisor.future.result(timeout=2)
    if not a.jobs:
        words += a.tick(True, set())
    settle(a, two)
    assert [call[2] for call in sk.calls] == ["soma_z"]
    assert asm.piece_name("soma_z") in " ".join(words)
    assert asm.piece_name("soma_v") not in " ".join(words)


def test_ai_timeout_uses_existing_choice(two):
    a, sk = _flow(two, {"ws": ws(("soma_v", "S1"), ("soma_z", "S2"))}, rep=_lt())
    a.advisor = CubeAdvisor(lambda *_: _plan("soma_v_0"), timeout=0)
    a.start()
    words = a.tick(True, set())
    settle(a, two)
    assert sk.calls[0][2] == "soma_z"
    assert asm.piece_name("soma_z") in " ".join(words)


def test_opening_weights_and_ties(monkeypatch):
    draws = []

    def draw(pool, weights, k):
        draws.append((pool, weights, k))
        return [pool[-1]]

    monkeypatch.setattr(asm.random, "choices", draw)
    counts = {"L": 12, "P": 9, "T": 7, "V": 7, "A": 6, "Z": 0}
    assert asm._opening_piece(counts, "L") == "V"
    assert draws == [(["L", "P", "T", "V"], [3, 9, 7, 7], 1)]
    assert asm._opening_piece({"Z": 0}, None) is None
    assert asm._opening_piece({"P": 1}, "P") == "P"


def test_opening_once_per_round_and_actual_fallback(two, monkeypatch):
    calls = []

    def choose(counts, previous):
        calls.append(previous)
        return "soma_t"

    monkeypatch.setattr(asm, "_opening_piece", choose)
    sk = Skills()
    a = flow(two, sk, lambda: ws(("soma_p", "S1"), ("soma_t", "S2")))
    a.cube = Reader(report({}))
    a.advisor = CubeAdvisor(lambda *_: _plan("unknown"))
    a.gate = lambda oid, ws: "거절" if oid == "soma_t_0" else None
    a.start()
    a.tick(True, set())
    settle(a, two)
    assert a.last_opening == "soma_p"
    a.stop()
    a.start()
    a.tick(True, set())
    assert calls == [None]
    a._gave("follower_1", "soma_p", "hand")
    a.placed = list(a.pieces)
    a.start()
    a.gate = lambda *_: None
    a.tick(True, set())
    settle(a, two)
    assert calls == [None, "soma_p"]
    assert a.last_opening == "soma_t"


def _linked_loop(a, rep):
    loop = cb.CubeLoop(frames=lambda: (None, None, None, None), make_live=lambda: None)
    runtime.attach_cube(SimpleNamespace(assembly=a, cube_loop=loop))
    loop.report = cl.CubeReport.from_dict(rep)
    loop.read_at = loop.wall()
    return loop


def test_confirmed_opening_first_on_screen():
    original = cb.next_moves({})
    target = cb.next_moves({}, keep=7)[-1]["piece"]
    a = SimpleNamespace(active=True, order=[], placed=[])
    loop = _linked_loop(a, report({}))
    assert loop.status()["next"] == original
    a.order.append("soma_" + target.lower())
    assert loop.status()["next"][0]["piece"] == target
    assert cb.next_moves({}) == original


def test_screen_delivery_and_overlay_follow_unplaced_piece():
    a = SimpleNamespace(active=True, placed=["soma_l"], order=["soma_v", "soma_z"])
    loop = _linked_loop(a, report({}))
    assert loop.status()["target"] == "soma_l"
    loop.report = cl.CubeReport.from_dict(report({"soma_l": L2}))
    assert loop.status()["target"] == "soma_v"
    assert [m["piece"] for m in loop.status()["next"]] == ["V"]
    loop.live = SimpleNamespace(
        cams=SimpleNamespace(top_cam=SimpleNamespace(project=lambda xyz: xyz[:, :2]))
    )
    loop.size = (100, 100)
    assert {m["piece"] for m in loop.overlay()} == {"V"}
    a.placed.append(a.order.pop(0))
    assert loop.status()["target"] == "soma_v"
    a.aside = {"soma_v"}
    assert loop.status()["target"] == "soma_z"
    for rep in [
        report({"soma_l": L2}, status="hand"),
        report({"soma_l": L2}, order=["L?"]),
        report({"soma_l": L2}, ambiguous=[{"kind": "seat"}]),
    ]:
        loop.report = cl.CubeReport.from_dict(rep)
        assert loop.status()["uncertain"]
        assert loop.status()["next"] == loop.overlay() == []
    a.order = ["soma_p"]
    loop.report = cl.CubeReport.from_dict(_lt())
    assert loop.status()["target"] == "soma_p"
    assert loop.status()["next"] == loop.overlay() == []


def test_screen_best_position_beats_total_across_positions(two):
    a, sk = _flow(two, {"ws": ws(("soma_t", "S1"), ("soma_z", "S2"))}, used=("soma_l",))
    loop = _linked_loop(a, report({"soma_l": L2}))
    assert loop.status()["next"][0]["piece"] == "Z"
    a.start()
    a.tick(True, set())
    settle(a, two)
    assert a.bench.seen == {"soma_l": L2}
    assert sk.calls[0][2] == loop.status()["target"] == "soma_z"


def test_live_no_solution_does_not_pick_by_kind(two):
    a, sk = _flow(two, {"ws": ws(("soma_v", "S1"))})
    loop = _linked_loop(a, report({"soma_l": L2, "soma_t": L2}))
    a.start()
    a.tick(True, set())
    assert not sk.calls
    assert not loop.status()["next"]


def test_live_ambiguous_pauses_only_until_confirmed(two):
    a, sk = _flow(two, {"ws": ws(("soma_t", "S1"), ("soma_z", "S2"))}, used=("soma_l",))
    loop = _linked_loop(a, report({"soma_l": L2}, ambiguous=[{"kind": "seat"}]))
    a.start()
    assert any("불확실" in line for line in a.tick(True, set()))
    assert a.active and a.cube_unsure and not sk.calls
    loop.report = cl.CubeReport.from_dict(report({"soma_l": L2}, order=["L?"]))
    loop.read_at += 0.1
    assert not a.tick(True, set())
    assert a.active and a.cube_unsure and not sk.calls
    loop.report = cl.CubeReport.from_dict(report({"soma_l": L2}))
    loop.read_at += 0.1
    a.tick(True, set())
    settle(a, two)
    assert not a.cube_unsure
    assert sk.calls[0][2] == loop.status()["target"] == "soma_z"


# ---------------- 판독이 안 되어 가만히 있을 때 (#287) ----------------
def _stuck(two, rep, *, wait=True, table=(("soma_t", "S1"), ("soma_z", "S2"))):
    """판독 때문에 새 집기를 미룬 조립. 시계를 CUBE_ASK_S 만큼 넘긴다."""
    a, sk = _flow(two, {"ws": ws(*table)}, used=("soma_l",))
    loop = _linked_loop(a, rep)
    now = [100.0]
    a.clock = lambda: now[0]
    a.start()
    a.tick(True, set())
    if wait:
        now[0] += asm.CUBE_ASK_S + 1
        a.tick(True, set())
    return a, sk, loop, now


UNSURE = [
    report({"soma_l": L2}, ambiguous=[{"kind": "seat"}]),
    report({"soma_l": L2}, order=["L?"]),
    report({"soma_l": L2}, status="hand", ambiguous=[{"kind": "multi"}]),
]


@pytest.mark.parametrize(
    "rep,why", list(zip(UNSURE, ["큐브에 놓은", "L 조각", "손이 보여"], strict=True))
)
def test_stuck_reading_asks_after_a_while(two, rep, why):
    a, sk, _, now = _stuck(two, rep, wait=False)
    now[0] += asm.CUBE_ASK_S - 1
    a.tick(True, set())
    assert a.take_ask() is None  # 잠깐은 조용히 기다린다
    now[0] += 2
    a.tick(True, set())
    q = a.take_ask()
    assert q["kind"] == "cube" and why in q["prompt"] and "이어서 드릴까요?" in q["prompt"]
    assert not sk.calls  # 대답 전에는 움직이지 않는다


def test_yes_goes_on_by_kind_until_a_sure_reading(two):
    a, sk, loop, _ = _stuck(two, UNSURE[0])
    q = a.take_ask()
    assert "이어서" in a.answer(q["piece"], True)
    a.tick(True, set())
    settle(a, two)
    assert len(sk.calls) == 1 and a.cube_skip
    loop.report = cl.CubeReport.from_dict(report({"soma_l": L2}))
    loop.read_at += 0.1
    a.tick(True, set())
    assert not a.cube_unsure and a.bench.seen == {"soma_l": L2}


def test_no_or_no_answer_waits_and_asks_again_later(two):
    a, sk, _, now = _stuck(two, UNSURE[0])
    assert "기다릴게요" in a.answer(a.take_ask()["piece"], False)
    now[0] += asm.CUBE_ASK_AGAIN_S - 1
    a.tick(True, set())
    assert a.take_ask() is None and not sk.calls
    now[0] += 2
    a.tick(True, set())
    assert a.take_ask()["kind"] == "cube"
    a.drop_ask()
    assert not a.cube_skip and not sk.calls


def test_the_question_is_dropped_when_the_reading_comes_back(two):
    a, sk, loop, _ = _stuck(two, UNSURE[0])
    loop.report = cl.CubeReport.from_dict(report({"soma_l": L2}))
    loop.read_at += 0.1
    a.tick(True, set())
    assert a.take_ask() is None and not a.cube_skip
    settle(a, two)
    assert sk.calls[0][2] == "soma_z"  # 판독에 맞춰 고른다


def test_a_frozen_camera_is_told(two):
    a, _, loop, now = _stuck(two, UNSURE[0], wait=False)
    loop.read_at = loop.wall() - cb.STALL_S - 1
    loop.reason = "위 카메라 화면이 30초째 그대로예요"
    a.cube_at = loop.read_at  # 새 판독은 오지 않는다
    now[0] += asm.CUBE_ASK_S + 1
    a.tick(True, set())
    assert "위 카메라 화면이 안 들어와서" in a.take_ask()["prompt"]


def test_stalled_words():
    loop = cb.CubeLoop(frames=lambda: (None,) * 4, make_live=lambda: None, wall=lambda: 100.0)
    loop.read_at = 99.0
    assert loop.stalled() is None
    loop.read_at, loop.reason = 50.0, "읽다 멈춤: ValueError: x"
    assert loop.stalled() == "큐브 판독이 멈춰 있어요"
    loop.off = "색표 없음"
    assert loop.stalled() == "큐브 판독이 꺼져 있어요"


def test_wrong_reading_without_a_solution_can_be_passed_over(two):
    """판독한 모습에 맞는 조각이 없을 때도 (판독이 틀렸을 수 있다) 사람 말로만 이어 간다."""
    a, sk, _, _ = _stuck(two, report({"soma_l": L2, "soma_t": L2}), table=(("soma_v", "S1"),))
    assert not sk.calls
    q = a.take_ask()
    assert q["kind"] == "cube" and "맞는 조각이 없어요" in q["prompt"]
    a.answer(q["piece"], True)
    a.tick(True, set())
    settle(a, two)
    assert [c[2] for c in sk.calls] == ["soma_v"]


def test_no_question_while_handing_over(two):
    a, _, _, now = _stuck(two, UNSURE[0], wait=False)
    a.holding["follower_1"] = ("soma_z", "S2")
    a._cube_wait("unsure", [])
    now[0] += asm.CUBE_ASK_S * 3
    a._cube_wait("unsure", [])
    assert a.ask is None
