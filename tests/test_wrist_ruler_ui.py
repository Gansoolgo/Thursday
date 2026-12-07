"""자로 잰 실물 시험 화면 (spikes/wrist_ruler_ui.py): 가짜 카메라로 전체 순서 · 자동 찍기 · 판정."""

import argparse

import numpy as np
import pytest

pytest.importorskip("cv2")
pytest.importorskip("PIL")

from test_wrist_ref import render  # noqa: E402

from app.skills.grasp import SHAPES  # noqa: E402
from spikes import wrist_align_check as wc  # noqa: E402
from spikes import wrist_ruler_ui as ui  # noqa: E402

CELLS, TARGET = SHAPES["soma_l"], (1, 0, 0)


class FakeCam:
    """자리마다 같은 사진을 frames 번 내고 다음 자리로 (조각을 놓고 손 뺀 뒤 멈춘 모습)."""

    def __init__(self, frames=4):
        self.i, self.frames = 0, frames

    def read(self):
        k = min(self.i // self.frames, len(wc.RULER_PLAN) - 1)
        self.i += 1
        _, x, y = wc.RULER_PLAN[k]
        m = render(CELLS, TARGET, -x, -y, 0)
        rgb = np.zeros((*m.shape, 3), np.uint8)
        rgb[m] = (200, 120, 40)
        rgb[:, :, 2] += np.uint8(k * 3)  # 자리마다 화면이 조금 다름
        return rgb, None


def test_full_run_with_fake_camera(tmp_path, monkeypatch):
    monkeypatch.setattr(wc, "OUT", tmp_path)
    monkeypatch.setattr(ui, "view_joints", lambda arm: [1.0, 2.0, 3.0, 4.0, 5.0])
    t = {"now": 0.0}

    def clock():
        t["now"] += 1.0  # 한 장 = 1초
        return t["now"]

    cam = FakeCam(frames=4)
    shown = []

    def key(ms):
        return ord("q") if cam.i > 4 * len(wc.RULER_PLAN) + 2 else 255

    segment = lambda rgb: [("soma_l_0", 0.9, rgb[:, :, 0] > 0)]  # noqa: E731
    a = argparse.Namespace(arm="follower_1", piece=None, still_s=2.0, auto=True)
    s = ui.run(a, cam, segment, shown.append, key, clock)
    assert s.done and s.result[1]["pass"], s.result
    folder = next(tmp_path.glob("follower_1/ruler_*"))
    assert len(list(folder.glob("*.jpg"))) == len(wc.RULER_PLAN)
    assert (folder / "ruler_result.json").exists() and (folder / "screen_last.png").exists()
    assert len((folder / "captures.jsonl").read_text(encoding="utf-8").splitlines()) == len(
        wc.RULER_PLAN
    )
    assert shown[-1].shape == (760, 1160, 3)


def test_check_reasons():
    s = ui.RulerSession()
    m = render(CELLS, TARGET, 0, 0, 0)
    assert s.check(None) == "조각이 안 보임"
    edge = np.zeros_like(m)
    edge[:, :5] = True
    assert "가장자리" in s.check(edge)
    assert s.check(m) is None
    s.add(m)
    assert "같은 자리" in s.check(m)
    s.undo()
    assert s.k == 0 and s.check(m) is None


def test_largest_blob_drops_gripper_bits():
    """조각 영역에 섞인 작은 덩어리(집게 끝)는 버리고 큰 조각만 남긴다."""
    m = render(CELLS, TARGET, 0, 0, 0)
    noisy = m.copy()
    noisy[:20, -20:] = True
    out = ui.largest_blob(noisy)
    assert (out == m).all()
    assert ui.pick_mask([("soma_l_0", 0.9, noisy)], None).sum() == m.sum()


def test_screen_draws_without_masks():
    s = ui.RulerSession()
    img = ui.draw_screen(np.zeros((480, 640, 3), np.uint8), None, s, 0.0, "조각이 안 보임", None)
    assert img.shape == (760, 1160, 3)


def test_hand_blocks_capture():
    """조각 밖에 살색이 크게 보이면 찍지 않는다."""
    s = ui.RulerSession()
    m = render(CELLS, TARGET, 0, 0, 0)
    rgb = np.full((*m.shape, 3), 120, np.uint8)
    rgb[m] = (230, 110, 30)  # 주황 조각
    assert ui.hand_fraction(rgb, m) < ui.HAND_MAX
    rgb[380:, :300] = (215, 160, 130)  # 손 (살색)
    assert ui.hand_fraction(rgb, m) > ui.HAND_MAX
    assert "손" in s.check(m, ui.hand_fraction(rgb, m))


def test_manual_mode_waits_for_space(tmp_path, monkeypatch):
    """기본(스페이스로 찍기): 멈춰 있어도 스페이스 없이는 안 찍는다."""
    monkeypatch.setattr(wc, "OUT", tmp_path)
    monkeypatch.setattr(ui, "view_joints", lambda arm: None)
    t = {"now": 0.0}

    def clock():
        t["now"] += 1.0
        return t["now"]

    cam = FakeCam(frames=4)
    presses = {"n": 0}

    def key(ms):
        presses["n"] += 1
        if presses["n"] > 40:
            return ord("q")
        return ord(" ") if presses["n"] == 30 else 255

    segment = lambda rgb: [("soma_l_0", 0.9, rgb[:, :, 0] > 0)]  # noqa: E731
    a = argparse.Namespace(arm="follower_1", piece=None, still_s=2.0, auto=False)
    s = ui.run(a, cam, segment, lambda img: None, key, clock)
    assert s.k == 1


def test_arm_plan_keeps_wrist_and_draws():
    """팔 방식: 17곳 모두 IK 가 닿고 손목돌리기가 뒤집히지 않으며, 화면이 그려진다."""
    steps = ui.arm_plan("follower_1", wc.RULER_PLAN)
    assert len(steps) == len(wc.RULER_PLAN)
    rolls = [q[4] for _, _, q in steps]
    assert max(rolls) - min(rolls) < 15
    gx, gy, _ = steps[0]
    assert (gx, gy) == ui.ARM_BASE
    s = ui.RulerSession(arm_steps=steps)
    img = ui.draw_screen(np.zeros((480, 640, 3), np.uint8), None, s, 0.0, None, None)
    assert img.shape == (760, 1160, 3)


def test_arm_mode_result_is_reference_only():
    """팔 방식 화면은 명령 위치로 합격을 띄우지 않는다 (공식 판정은 실제 관절로 따로)."""
    s = ui.RulerSession(arm_steps=ui.arm_plan("follower_1", wc.RULER_PLAN))
    for _, x, y in wc.RULER_PLAN:
        s.masks.append(render(CELLS, TARGET, -x, -y, 0))
    s._refit()
    assert s.result[1]["pass"] is None
    img = ui.draw_screen(np.zeros((480, 640, 3), np.uint8), None, s, 0.0, None, None)
    assert img.shape == (760, 1160, 3)
