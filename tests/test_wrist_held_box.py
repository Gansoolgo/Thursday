"""잡힘 네모 재기 (spikes/wrist_held_box.py). 만든 사진으로만 확인 (팔 · 카메라 없음)."""

import io

import cv2
import numpy as np
import pytest

from app.skills import wrist_pick
from app.vision import wrist_align as wa
from spikes import wrist_held_box as hb

SHAPE = (480, 640)


def mask(x=0, y=0, w=200, h=120):
    """쥔 조각: 화면 가운데 네모를 (x, y) 만큼 옮긴 것."""
    m = np.zeros(SHAPE, bool)
    m[180 + y : 180 + y + h, 220 + x : 220 + x + w] = True
    return m


HELD = [mask(x, y) for x, y in ((0, 0), (6, 4), (-5, 3), (4, -6), (-3, -4))]
LOW = [mask(30 + d, 170, 120, 60) for d in (0, 8, -8)]  # 아래 매트에 남은 조각 (작고 아래쪽)


def test_box_is_inside_every_held_piece_and_off_the_missed_one():
    got = hb.find_box(HELD, LOW)
    calib = wa.WristCalib(H=np.eye(3), held_box_px=got.box, held_min_frac=got.min_frac)
    assert all(wa.is_held(m, calib) for m in HELD)
    assert not any(wa.is_held(m, calib) for m in LOW)
    assert min(got.held) == 1.0 and max(got.empty) == 0.0 and got.min_frac == 0.5


def test_box_avoids_the_part_a_missed_piece_covers():
    """놓친 조각이 쥔 자리 왼쪽 반에 겹쳐 보이면 오른쪽에서 고른다."""
    low = [mask(-10 + d, 10, 100, 80) for d in (0, 4, -4)]
    x0, _, x1, _ = hb.find_box(HELD, low).box
    assert x0 >= 220 + 94 and x1 <= 420


def test_largest_box_matches_brute_force():
    rng = np.random.default_rng(3)
    g, side = hb.GRID_PX, hb.MIN_SIDE_PX // hb.GRID_PX
    for _ in range(20):
        small = rng.random((14, 16)) < 0.93
        best = 0
        for y0 in range(14):
            for x0 in range(16):
                for y1 in range(y0 + side, 15):
                    for x1 in range(x0 + side, 17):
                        if small[y0:y1, x0:x1].all():
                            best = max(best, (y1 - y0) * (x1 - x0))
        ok = np.kron(small, np.ones((g, g), bool))
        got = hb.largest_box(ok)
        if got is None:
            assert best == 0
            continue
        x0, y0, x1, y1 = got
        assert ok[y0:y1, x0:x1].all() and (x1 - x0) * (y1 - y0) == best * g * g


@pytest.mark.parametrize(
    "held, empty, why",
    [
        (HELD[:4], LOW, "held 사진이 모자랍니다: 4장"),
        (HELD, LOW[:2], "empty 사진이 모자랍니다: 2장"),
        (HELD[:4] + [mask(300, 0, 100)], LOW, "들쭉날쭉"),  # 한 장만 다른 자리
        (HELD[:4] + [mask(150, 0)], LOW, "held 5번째 사진이 나머지와 다릅니다"),
        (HELD, [mask(), mask(2), mask(4)], "구별이 안 됨"),  # 놓쳐도 같은 자리에 보임
        (HELD, LOW[:2] + [mask(10, 10, 140, 100)], "empty 3번째 사진에서도"),
        (HELD, LOW[:2] + [np.zeros((10, 10), bool)], "크기가 서로"),
    ],
)
def test_bad_photos_are_refused_with_the_reason(held, empty, why):
    with pytest.raises(hb.Refuse, match=why):
        hb.find_box(held, empty)


# ---------------- 사진 → 저장 ----------------
def photo(m, n):
    rgb = np.full((*SHAPE, 3), n, np.uint8)  # 사진마다 배경이 조금 다름
    rgb[m] = (200, 30, 30)
    return rgb


def segment(rgb):
    m = rgb[:, :, 0] == 200
    return m if m.any() else None


@pytest.fixture
def shots(tmp_path):
    folder = hb.photo_dir("follower_1", "soma_l", tmp_path / "logs")
    for kind, masks in (("held", HELD), ("empty", [*LOW[:2], np.zeros(SHAPE, bool)])):
        for i, m in enumerate(masks):
            hb.save_photo(photo(m, 10 * i + (5 if kind == "empty" else 0)), kind, folder)
    return folder


def run(tmp_path, answer=True, piece="soma_l", hand=0.0):
    said = []
    saved = hb.make(
        "follower_1",
        piece,
        segment,
        lambda rgb, m: hand,
        lambda text: answer,
        log_dir=tmp_path / "logs",
        held_path=tmp_path / "wrist_held.yaml",
        say=said.append,
    )
    return saved, "\n".join(said)


def test_shows_numbers_and_picture_then_saves_only_after_yes(tmp_path, shots):
    path = tmp_path / "wrist_held.yaml"
    saved, said = run(tmp_path, answer=False)
    assert not saved and not path.exists()
    assert "조각이 안 보인 사진 1장" in said
    assert "네모 [" in said and (shots / "preview.png").exists()
    path.write_text(
        "follower_1: {soma_v: {held_box_px: [1, 2, 30, 40], held_min_frac: 0.4}}\n"
        "follower_2: {held_box_px: [5, 6, 70, 80]}\n",
        encoding="utf-8",
    )
    assert run(tmp_path)[0]
    got = wrist_pick.load_held("follower_1", path, "soma_l")
    assert got.held_min_frac == 0.5 and all(wa.is_held(m, got) for m in HELD)
    # 다른 조각 · 다른 팔 값은 그대로
    assert wrist_pick.load_held("follower_1", path, "soma_v").held_box_px == (1, 2, 30, 40)
    assert wrist_pick.load_held("follower_2", path, "soma_l").held_box_px == (5, 6, 70, 80)
    assert wrist_pick.load_held("follower_1", path, "soma_t") is None  # 안 잰 조각
    assert "지금 저장된 값" in run(tmp_path, answer=False)[1]


def test_unusable_photos_are_named_and_nothing_is_saved(tmp_path, shots):
    hb.save_photo(photo(HELD[0], 0), "held", shots)  # 첫 장과 똑같은 사진
    hb.save_photo(photo(np.zeros(SHAPE, bool), 99), "held", shots)  # 조각이 안 보임
    with pytest.raises(hb.Refuse) as e:
        run(tmp_path)
    assert "똑같음" in str(e.value) and "못 찾음" in str(e.value)
    with pytest.raises(hb.Refuse, match="손이 보임"):
        run(tmp_path, hand=0.5)
    assert not (tmp_path / "wrist_held.yaml").exists()


# ---------------- 한방 화면 받기 ----------------
def stream(*values, cut=0):
    out = b""
    for v in values:
        jpg = cv2.imencode(".jpg", np.full((20, 30, 3), v, np.uint8))[1].tobytes()
        out += b"--x\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(jpg)
        out += jpg + b"\r\n"
    return io.BytesIO(out[: len(out) - cut])


def test_stream_takes_a_later_frame_not_the_first():
    assert hb.stream_frame(stream(10, 100, 200)).mean() == pytest.approx(200, abs=3)
    assert hb.stream_frame(stream(10, 100)) is None  # 새 화면이 이어서 안 옴
    assert hb.stream_frame(stream(10, 100, 200, cut=50)) is None  # 받다가 끊김


def test_shoot_turns_the_picture_like_the_aligner(monkeypatch):
    rgb = np.zeros((4, 6, 3), np.uint8)
    rgb[0, 0] = 255
    monkeypatch.setattr(hb, "app_frame", lambda slot: rgb if slot == "right" else None)
    assert hb.shoot("follower_2", None)[-1, -1].tolist() == [255, 255, 255]  # config: right 180
    with pytest.raises(hb.Refuse):
        hb.shoot("follower_1", None)


def test_reads_the_real_screen_server():
    """진짜 화면 서버가 내보내는 모양을 그대로 읽는다."""
    import asyncio

    from app.ui.v2 import server as sv

    async def chunks():
        hub = type("H", (), {})()
        n = iter(range(1, 99))
        hub.cam = lambda slot: object()
        hub.frame = lambda slot: (np.full((20, 30, 3), 60, np.uint8), None)
        hub.frame_time = lambda slot: next(n)
        me = type("S", (), {})()
        me.hub, me.mjpeg_fps, me.mjpeg_max_frames = hub, 1000.0, 3
        me.closing, me.op_pool = asyncio.Event(), None
        return [c async for c in sv.ScreenServer._mjpeg(me, "left")]

    data = b"".join(asyncio.run(chunks()))
    assert hb.stream_frame(io.BytesIO(data)).mean() == pytest.approx(60, abs=3)
