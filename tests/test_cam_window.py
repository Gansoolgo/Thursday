"""카메라 별도 창 (시안) — 창을 띄우지 않고 계산 부분만 확인."""

from datetime import date
from types import SimpleNamespace

import numpy as np

from app.ui import cam_window as cw


def test_grid_two_per_row():
    assert cw.grid_shape(1) == (1, 1)
    assert cw.grid_shape(2) == (1, 2)
    assert cw.grid_shape(4) == (2, 2)
    assert cw.grid_shape(3) == (2, 2)


def test_buttons_hit_and_label_changes_when_recording():
    btns = cw.buttons(960, recording=False)
    names = [b[0] for b in btns]
    assert names == ["photo", "rec", "close"]
    assert btns[1][1] == "● 녹화 시작"
    assert cw.buttons(960, recording=True)[1][1] == "■ 녹화 끝"
    for name, _label, (x0, y0, x1, y1) in btns:
        assert cw.hit(btns, (x0 + x1) // 2, (y0 + y1) // 2) == name
    assert cw.hit(btns, 500, 2) is None  # 버튼 사이 빈 곳


def test_video_length_follows_real_time():
    # 2초 녹화 → 15장/초면 31장 (첫 장 포함) → 재생 길이 = 실제 시간
    assert cw.frames_due(100.0, 100.0, fps=15) == 1
    assert cw.frames_due(100.0, 102.0, fps=15) == 31


def test_folder_falls_back_to_dated_name():
    d = date(2026, 12, 2)
    assert cw.target_folder("블록_1차", d) == "블록_1차"
    assert cw.target_folder("", d) == "카메라창_20261202"
    assert cw.target_folder("띄어 쓰기", d) == "카메라창_20261202"


def test_compose_and_fit_sizes():
    tile = cw.fit(np.zeros((480, 640, 3), np.uint8), cw.TILE_W, cw.TILE_H)
    assert tile.shape == (cw.TILE_H, cw.TILE_W, 3)
    grid = cw.compose([tile, None, tile, None])
    assert grid.shape == (2 * cw.TILE_H, 2 * cw.TILE_W, 3)


def test_photo_saves_each_camera(tmp_path):
    rgb = np.full((480, 640, 3), 128, np.uint8)
    worker = SimpleNamespace(latest=lambda: (rgb, None))
    reg = SimpleNamespace(
        cams={"left": SimpleNamespace(status="연결됨")},
        cam_workers={"left": worker},
    )
    target = cw.Target(tmp_path / "photos", "block_a", "", "")
    win = cw.CamWindow(reg, {"left": "1 왼쪽 암", "top": "4 위"}, target)
    frames = win._frames()
    assert [f[0] for f in frames] == ["left", "top"]
    assert frames[1][2] is None  # 연결 안 된 자리
    win._photo(frames)
    saved = list(target.base.glob("*.png"))
    assert [p.name for p in saved] == ["left_001.png"]
    assert target.base.name.startswith("카메라창_")
    # 화면 그림 · 버튼 줄도 창 없이 만들어짐
    grid = cw.compose(win._tiles(frames))
    assert win._labels(grid, frames, stamp=True).shape == grid.shape
    assert win._bar(grid.shape[1]).shape == (cw.BAR_H, grid.shape[1], 3)


def test_launch_args_pass_task_folder_drive(tmp_path):
    t = cw.Target(tmp_path, "fold_cloth", "손수건_1차", r"G:\drive")
    args = cw.launch_args(t)
    assert args[1:3] == ["-m", "app.ui.cam_view"]
    assert args[args.index("--task") + 1] == "fold_cloth"
    assert args[args.index("--folder") + 1] == "손수건_1차"
    assert args[args.index("--drive") + 1] == r"G:\drive"


def test_cam_view_picks_sources_like_hanbang(monkeypatch):
    from app.ui import cam_view as cv

    locs = [SimpleNamespace(index=2, location="1"), SimpleNamespace(index=3, location="4.4")]
    # 구멍 → 번호 (가짜)
    monkeypatch.setattr(cv.ul, "find_index", lambda cams, loc: {"1": 2, "4.4": 3}.get(loc))
    assert cv.resolve("left", "usb@4.4", locs) == "usb:3"
    assert cv.resolve("right", "usb@1", locs) == "usb:2"
    assert cv.resolve("right", "usb@9", locs) == "none"
    assert cv.resolve("top", "none", locs) == "hp60c:0"
    assert cv.resolve("side", "", locs) == "hp60c:1"
    assert cv.resolve("top", "usb:5", locs) == "usb:5"
