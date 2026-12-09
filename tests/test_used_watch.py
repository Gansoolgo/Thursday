"""수납칸에서 사라진 조각 판단 (app/core/used_watch.py, 시나리오 F2) — 계산만, mock 없이 dict 로.

완료 조건 5가지:
1. N번 연속 안 보이면 쓴 조각, 여럿이면 가져간 순서  2. 로봇이 집은 조각은 아님
3. 손에 가린 것 · 손 감지가 신선하지 않을 때는 아님  4. valid=False · 같은 timestamp 는 안 셈
5. N번 전에 다시 보이면 처음부터
"""

import pytest

from app.core.used_watch import HAND_NEAR_MM, USED_MISSES, UsedWatch

SLOTS = {
    "S1": [135.0, 365.0, 0.0],
    "S2": [135.0, 300.0, 0.0],
    "S3": [135.0, 235.0, 0.0],
}


def make_ws(ts, pieces=None, hands=(), valid=True, elsewhere=()):
    """pieces: {조각: 수납칸 id} · elsewhere: {조각: 칸 밖 (x, y)} → World State dict."""
    slots = {
        sid: {
            "id": sid,
            "zone": "storage",
            "center_mm": c,
            "size_mm": [40, 40],
            "occupied_by": None,
        }
        for sid, c in SLOTS.items()
    }
    slots["H1"] = {
        "id": "H1",
        "zone": "handover",
        "center_mm": [300.0, 100.0, 0.0],
        "size_mm": [44, 44],
        "occupied_by": None,
    }
    objects = []
    for piece, sid in (pieces or {}).items():
        oid = f"{piece}_0"
        c = slots[sid]["center_mm"]
        objects.append(
            {
                "id": oid,
                "cls": piece,
                "confidence": 0.9,
                "pose_mm": c,
                "yaw_deg": 0.0,
                "slot_id": sid,
            }
        )
        slots[sid]["occupied_by"] = oid
    for piece, xy in dict(elsewhere).items():
        objects.append(
            {
                "id": f"{piece}_0",
                "cls": piece,
                "confidence": 0.9,
                "pose_mm": [*xy, 0.0],
                "yaw_deg": 0.0,
                "slot_id": None,
            }
        )
    return {
        "timestamp": ts,
        "objects": objects,
        "slots": slots,
        "hands": [{"pose_mm": list(h), "still": True, "zone": "human"} for h in hands],
        "valid": valid,
    }


FULL = {"soma_t": "S1", "soma_l": "S2", "soma_v": "S3"}
FAR_HAND = (800.0, 800.0, 80.0)


def test_기본값은_두뇌와_같다():
    from app.core import brain

    assert USED_MISSES == brain.USED_MISSES
    assert HAND_NEAR_MM == brain.USED_HAND_NEAR_MM


def test_1_연속_N번_안_보이면_쓴_조각():
    w = UsedWatch()
    w.update(make_ws(1.0, FULL), hand_fresh=True)
    assert w.used() == []
    gone = {"soma_l": "S2", "soma_v": "S3"}  # soma_t 가 사라짐
    for i in range(USED_MISSES - 1):
        assert w.update(make_ws(2.0 + i, gone), hand_fresh=True) == []
    assert w.missing("soma_t") == USED_MISSES - 1
    newly = w.update(make_ws(2.0 + USED_MISSES - 1, gone), hand_fresh=True)
    assert [u.piece for u in newly] == ["soma_t"]
    assert w.used() == ["soma_t"]
    e = w.entries()[0]
    assert (e.slot, e.order, e.missed_at, e.decided_at) == ("S1", 1, 2.0, 2.0 + USED_MISSES - 1)
    assert "soma_t" not in w.watching()  # 정한 뒤에는 더 세지 않는다
    assert w.update(make_ws(10.0, gone), hand_fresh=True) == []
    assert w.used() == ["soma_t"]


def test_1_여럿이면_가져간_순서대로():
    w = UsedWatch()
    w.update(make_ws(1.0, FULL), hand_fresh=True)
    # soma_v 가 먼저 사라지고 (2번째 판단), 한 판단 뒤에 soma_t 가 사라진다
    only_t_l = {"soma_t": "S1", "soma_l": "S2"}
    only_l = {"soma_l": "S2"}
    w.update(make_ws(2.0, only_t_l), hand_fresh=True)
    for ts in (3.0, 4.0, 5.0):
        w.update(make_ws(ts, only_l), hand_fresh=True)
    assert w.used() == ["soma_v", "soma_t"]
    assert [u.order for u in w.entries()] == [1, 2]


def test_1_한_판단에_둘이_정해지면_먼저_안_보인_것이_앞():
    w = UsedWatch(misses=2)
    w.update(make_ws(1.0, FULL), hand_fresh=True)
    w.update(make_ws(2.0, {"soma_t": "S1"}), hand_fresh=True)  # l · v 같이 사라짐
    w.update(make_ws(3.0, {"soma_t": "S1"}), hand_fresh=True)
    # l · v 가 같은 판단에 정해졌다 — 지켜보기 시작한 차례(l 이 먼저)로 가른다
    assert w.used() == ["soma_l", "soma_v"]


def test_2_로봇이_집은_조각은_쓴_조각이_아니다():
    w = UsedWatch()
    w.update(make_ws(1.0, FULL), hand_fresh=True)
    gone = {"soma_l": "S2", "soma_v": "S3"}
    # 로봇이 집는 중인 동안 판단마다 넘긴다. 옛 판단이 아직 수납칸에 보여 줘도 다시 지켜보지 않는다
    for ts, ws_pieces in enumerate([FULL, FULL, gone, gone, gone, gone, gone], start=2):
        w.update(make_ws(float(ts), ws_pieces), hand_fresh=True, robot_moved={"soma_t"})
    assert w.used() == []
    assert w.watching().keys() == {"soma_l", "soma_v"}
    # 로봇이 다 끝나 넘기기를 그쳐도, 수납칸에서 다시 안 본 조각은 지켜보지 않는다
    for ts in range(20, 30):
        w.update(make_ws(float(ts), gone), hand_fresh=True)
    assert w.used() == []


def test_2_세던_중에_로봇이_집으면_센_것을_버린다():
    w = UsedWatch()
    w.update(make_ws(1.0, FULL), hand_fresh=True)
    gone = {"soma_l": "S2", "soma_v": "S3"}
    w.update(make_ws(2.0, gone), hand_fresh=True)
    w.update(make_ws(3.0, gone), hand_fresh=True)
    assert w.missing("soma_t") == 2
    w.forget("soma_t")  # 로봇이 집었다
    assert w.missing("soma_t") == 0
    w.update(make_ws(4.0, gone), hand_fresh=True)
    assert w.used() == []


def test_2_forget_은_쓴_조각_기록도_지운다():
    w = UsedWatch()
    w.update(make_ws(1.0, FULL), hand_fresh=True)
    only_v = {"soma_v": "S3"}
    for ts in (2.0, 3.0, 4.0):
        w.update(make_ws(ts, only_v), hand_fresh=True)
    assert w.used() == ["soma_t", "soma_l"]
    w.forget("soma_t")  # 로봇이 다시 집었다
    assert w.used() == ["soma_l"]
    assert [u.order for u in w.entries()] == [1]  # 순서를 다시 매긴다


def test_3_손에_가린_조각은_쓴_조각이_아니다():
    w = UsedWatch()
    w.update(make_ws(1.0, FULL), hand_fresh=True)
    gone = {"soma_l": "S2", "soma_v": "S3"}
    hand_on_s1 = (140.0, 360.0, 60.0)  # S1 바로 위
    for ts in range(2, 12):
        w.update(make_ws(float(ts), gone, hands=[hand_on_s1]), hand_fresh=True)
    assert w.used() == []
    assert w.missing("soma_t") == 0
    # 손이 비킨 뒤 처음부터 N번 센다
    for i in range(USED_MISSES - 1):
        w.update(make_ws(20.0 + i, gone, hands=[FAR_HAND]), hand_fresh=True)
    assert w.used() == []
    w.update(make_ws(30.0, gone, hands=[FAR_HAND]), hand_fresh=True)
    assert w.used() == ["soma_t"]


def test_3_세던_중에_손이_보이면_처음부터_다시_센다():
    w = UsedWatch()
    w.update(make_ws(1.0, FULL), hand_fresh=True)
    gone = {"soma_l": "S2", "soma_v": "S3"}
    for ts in (2.0, 3.0):
        w.update(make_ws(ts, gone), hand_fresh=True)
    assert w.missing("soma_t") == USED_MISSES - 1
    w.update(make_ws(4.0, gone, hands=[(150.0, 350.0, 50.0)]), hand_fresh=True)
    assert w.missing("soma_t") == 0
    for ts in (5.0, 6.0):
        w.update(make_ws(ts, gone), hand_fresh=True)
    assert w.used() == []
    w.update(make_ws(7.0, gone), hand_fresh=True)
    assert w.used() == ["soma_t"]


def test_3_다른_칸의_손은_가림으로_보지_않는다():
    w = UsedWatch()
    w.update(make_ws(1.0, FULL), hand_fresh=True)
    gone = {"soma_l": "S2", "soma_v": "S3"}
    near_s3_only = (135.0, 235.0 - HAND_NEAR_MM - 20.0, 60.0)  # S1 에서는 멀다
    for ts in (2.0, 3.0, 4.0):
        w.update(make_ws(ts, gone, hands=[near_s3_only]), hand_fresh=True)
    assert w.used() == ["soma_t"]


def test_3_손_위치를_모르면_가린_것으로_본다():
    w = UsedWatch()
    w.update(make_ws(1.0, FULL), hand_fresh=True)
    gone = {"soma_l": "S2", "soma_v": "S3"}
    for ts in range(2, 12):
        ws = make_ws(float(ts), gone)
        ws["hands"] = [{"still": True, "zone": "human"}]  # pose_mm 없음
        w.update(ws, hand_fresh=True)
    assert w.used() == []


def test_3_손_감지가_신선하지_않으면_쓴_조각이_아니고_센_것도_버린다():
    w = UsedWatch()
    w.update(make_ws(1.0, FULL), hand_fresh=True)
    gone = {"soma_l": "S2", "soma_v": "S3"}
    for ts in range(2, 12):
        assert w.update(make_ws(float(ts), gone), hand_fresh=False) == []
    assert w.used() == []
    # 세던 도중에 손 감지가 멈추면 센 것을 버린다
    w2 = UsedWatch()
    w2.update(make_ws(1.0, FULL), hand_fresh=True)
    for ts in (2.0, 3.0):
        w2.update(make_ws(ts, gone), hand_fresh=True)
    assert w2.missing("soma_t") == 2
    w2.update(make_ws(4.0, gone), hand_fresh=False)
    assert w2.missing("soma_t") == 0
    w2.update(make_ws(5.0, gone), hand_fresh=True)
    assert w2.used() == []


def test_4_valid_False_는_세지_않는다():
    w = UsedWatch()
    w.update(make_ws(1.0, FULL), hand_fresh=True)
    gone = {"soma_l": "S2", "soma_v": "S3"}
    for ts in range(2, 12):
        assert w.update(make_ws(float(ts), gone, valid=False), hand_fresh=True) == []
    assert w.used() == []
    assert w.missing("soma_t") == 0
    # valid 인 판단 N번이 있어야 정해진다. 그 사이 못 믿는 판단이 끼어도 센 수는 안 흐트러진다
    w.update(make_ws(20.0, gone), hand_fresh=True)
    w.update(make_ws(21.0, gone, valid=False), hand_fresh=True)
    assert w.missing("soma_t") == 1
    w.update(make_ws(22.0, gone), hand_fresh=True)
    w.update(make_ws(23.0, gone), hand_fresh=True)
    assert w.used() == ["soma_t"]


def test_4_같은_timestamp_를_다시_읽은_것은_세지_않는다():
    w = UsedWatch()
    w.update(make_ws(1.0, FULL), hand_fresh=True)
    gone = {"soma_l": "S2", "soma_v": "S3"}
    for _ in range(10):
        w.update(make_ws(2.0, gone), hand_fresh=True)
    assert w.used() == []
    assert w.missing("soma_t") == 1


def test_4_timestamp_가_없으면_사라짐은_세지_않는다():
    w = UsedWatch()
    w.update(make_ws(1.0, FULL), hand_fresh=True)
    gone = {"soma_l": "S2", "soma_v": "S3"}
    for _ in range(10):
        w.update(make_ws(None, gone), hand_fresh=True)
    assert w.used() == []


def test_4_world_state_가_없으면_무시한다():
    w = UsedWatch()
    w.update(make_ws(1.0, FULL), hand_fresh=True)
    assert w.update(None, hand_fresh=True) == []
    assert w.update({}, hand_fresh=True) == []
    assert w.missing("soma_t") == 0


def test_5_N번_전에_다시_보이면_처음부터_센다():
    w = UsedWatch()
    w.update(make_ws(1.0, FULL), hand_fresh=True)
    gone = {"soma_l": "S2", "soma_v": "S3"}
    for ts in (2.0, 3.0):
        w.update(make_ws(ts, gone), hand_fresh=True)
    assert w.missing("soma_t") == USED_MISSES - 1
    w.update(make_ws(4.0, FULL), hand_fresh=True)  # 다시 보임
    assert w.missing("soma_t") == 0
    for ts in (5.0, 6.0):
        w.update(make_ws(ts, gone), hand_fresh=True)
    assert w.used() == []
    w.update(make_ws(7.0, gone), hand_fresh=True)
    assert w.used() == ["soma_t"]


def test_한_번도_못_본_조각은_세지_않는다():
    w = UsedWatch()
    gone = {"soma_l": "S2"}
    for ts in range(1, 12):
        w.update(make_ws(float(ts), gone), hand_fresh=True)
    assert w.used() == []
    assert w.watching() == {"soma_l": "S2"}


def test_수납칸_밖에서_보이는_조각은_가져간_것으로_세지_않는다():
    w = UsedWatch()
    w.update(make_ws(1.0, FULL), hand_fresh=True)
    gone = {"soma_l": "S2", "soma_v": "S3"}
    for ts in range(2, 12):  # 로봇 구역 한가운데에 놓여 있음
        w.update(make_ws(float(ts), gone, elsewhere={"soma_t": (400.0, 200.0)}), hand_fresh=True)
    assert w.used() == []
    assert w.missing("soma_t") == 0


def test_전달_칸에_놓인_조각은_가져간_것으로_세지_않는다():
    w = UsedWatch()
    w.update(make_ws(1.0, FULL), hand_fresh=True)
    for ts in range(2, 12):
        ws = make_ws(float(ts), {"soma_l": "S2", "soma_v": "S3"})
        ws["objects"].append(
            {
                "id": "soma_t_0",
                "cls": "soma_t",
                "confidence": 0.9,
                "pose_mm": [300.0, 100.0, 0.0],
                "yaw_deg": 0.0,
                "slot_id": "H1",
            }
        )
        ws["slots"]["H1"]["occupied_by"] = "soma_t_0"
        w.update(ws, hand_fresh=True)
    assert w.used() == []


def test_다른_수납칸으로_옮겨_놓은_조각은_그_칸을_지켜본다():
    w = UsedWatch()
    w.update(make_ws(1.0, FULL), hand_fresh=True)
    moved = {"soma_t": "S3", "soma_l": "S2"}  # soma_v 가 있던 S3 에 soma_t 가 와 있다
    w.update(make_ws(2.0, {**moved}), hand_fresh=True)
    assert w.watching()["soma_t"] == "S3"
    assert w.missing("soma_t") == 0


def test_돌아온_조각은_쓴_조각에서_빠진다():
    w = UsedWatch()
    w.update(make_ws(1.0, FULL), hand_fresh=True)
    gone = {"soma_l": "S2", "soma_v": "S3"}
    for ts in (2.0, 3.0, 4.0):
        w.update(make_ws(ts, gone), hand_fresh=True)
    assert w.used() == ["soma_t"]
    w.update(make_ws(5.0, FULL), hand_fresh=True)  # 사람이 도로 갖다 놓음
    assert w.used() == []
    assert w.watching()["soma_t"] == "S1"


def test_지켜볼_조각을_정하면_그_밖은_세지_않는다():
    w = UsedWatch(pieces={"soma_t"})
    w.update(make_ws(1.0, FULL), hand_fresh=True)
    assert w.watching().keys() == {"soma_t"}
    for ts in range(2, 12):
        w.update(make_ws(float(ts), {"soma_t": "S1"}), hand_fresh=True)
    assert w.used() == []


def test_칸_정보가_없으면_세지_않는다():
    w = UsedWatch()
    w.update(make_ws(1.0, FULL), hand_fresh=True)
    for ts in range(2, 12):
        ws = make_ws(float(ts), {"soma_l": "S2", "soma_v": "S3"})
        del ws["slots"]["S1"]  # soma_t 가 있던 칸 정보가 없다
        w.update(ws, hand_fresh=True)
    assert w.used() == []
    assert w.missing("soma_t") == 0


def test_occupied_by_만_있어도_수납칸에_있는_것으로_본다():
    """물건 목록에 없고 칸의 occupied_by 만 있는 판단도 읽는다 (id 끝 _숫자를 뗀 것이 조각 종류)."""
    w = UsedWatch()
    ws = make_ws(1.0, {})
    ws["slots"]["S1"]["occupied_by"] = "soma_t_0"
    w.update(ws, hand_fresh=True)
    assert w.watching() == {"soma_t": "S1"}


def test_misses_는_1_이상():
    with pytest.raises(ValueError):
        UsedWatch(misses=0)
    w = UsedWatch(misses=1)
    w.update(make_ws(1.0, FULL), hand_fresh=True)
    w.update(make_ws(2.0, {"soma_l": "S2", "soma_v": "S3"}), hand_fresh=True)
    assert w.used() == ["soma_t"]


def test_reset_은_모두_지운다():
    w = UsedWatch()
    w.update(make_ws(1.0, FULL), hand_fresh=True)
    w.reset()
    assert w.watching() == {} and w.used() == []
    w.update(make_ws(1.0, FULL), hand_fresh=True)  # 같은 timestamp 라도 reset 뒤에는 읽는다
    assert len(w.watching()) == 3
