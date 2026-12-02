"""보정 실시간 창 (Issue #129) — 창을 띄우지 않고 버튼 · 글씨 · 그림만 확인."""

import numpy as np

from app.ui import calib_view as cv


def test_buttons_save_only_after_recalc():
    names = [b[0] for b in cv.buttons(1280, can_save=False)]
    assert names == ["fit_top", "fit_side", "save", "close"]
    btns = cv.buttons(1280, can_save=False)
    _n, _l, (x0, y0, x1, y1), _ok = btns[2]
    assert cv.hit(btns, (x0 + x1) // 2, (y0 + y1) // 2) is None  # 저장할 것 없으면 안 눌림
    btns = cv.buttons(1280, can_save=True)
    assert cv.hit(btns, (x0 + x1) // 2, (y0 + y1) // 2) == "save"


def test_status_lines_show_missing_markers_and_pending():
    r = {"status": "warn", "max_mm": 58.7, "err_mm": {2: 58.7, 3: 55.5}, "missing": [0, 1]}
    lines = [t for t, _c in cv.status_lines("top", r, None)]
    assert "58.7" in lines[0] and "2번 58.7mm" in lines[1] and "[0, 1]" in lines[2]
    new = [
        t for t, _ in cv.status_lines("top", r, {"fit_err_max_mm": 1.2, "holdout_err_max_mm": 3.1})
    ]
    assert new[0].startswith("[새 보정") and "holdout 최대 3.1" in new[0]
    r2 = {**r, "source": "이 PC", "date": "2026-12-02 11:47"}
    assert "기준: 이 PC 값 · 2026-12-02 11:47" in [t for t, _ in cv.status_lines("top", r2, None)]


def test_save_asks_twice_when_cameras_look_swapped(monkeypatch, tmp_path):
    saved = []
    monkeypatch.setattr(cv.tc, "save_local", lambda slot, res: saved.append(slot))

    class NoCam:
        def __init__(self, i):
            pass

        def open(self):
            return "x"

        def read(self):
            return None, None

        def close(self):
            pass

    monkeypatch.setattr(cv.cm, "HP60CCamera", NoCam)
    win = cv.CalibWindow()
    win.pending = {"top": {"ok": True}}
    win.swap_warn = {"top": "측면 카메라처럼 보입니다"}
    win._save()
    assert saved == [] and win.pending  # 첫 번째: 경고만
    win._save()
    assert saved == ["top"] and not win.pending  # 두 번째: 저장


def test_window_draws_without_cameras(monkeypatch):
    class NoCam:
        def __init__(self, i):
            pass

        def open(self):
            return "연결 실패"

        def read(self):
            return None, None

        def close(self):
            pass

    monkeypatch.setattr(cv.cm, "HP60CCamera", NoCam)
    win = cv.CalibWindow()
    img = win.frame()
    assert img.shape == (cv.TILE_H + cv.TEXT_H + cv.BAR_H, 2 * cv.TILE_W, 3)
    assert img.dtype == np.uint8
