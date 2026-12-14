"""정면 · 측면 사진 저장 도구 (spikes/scene_photo.py). 가짜 카메라 — 장치를 열지 않는다."""

import json

import numpy as np

from spikes import scene_photo as shot


class Cam:
    """frame_seq 가 있는 가짜 HP60C. stuck 이면 bridge 가 멈춘 것처럼 순번이 안 바뀐다."""

    def __init__(self, stuck=False):
        self.frame_seq = 2
        self.stuck = stuck

    def read(self):
        if not self.stuck:
            self.frame_seq += 2
        return np.full((48, 64, 3), 90, np.uint8), np.full((40, 60), 500, np.uint16)


class Ticks:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, dt):
        self.t += dt


def test_saves_both_cameras_with_label_in_korean_folder(tmp_path):
    folder = tmp_path / "한글 폴더"
    saved, missing = shot.save_shot({"top": Cam(), "side": Cam()}, folder, 1, "S1 L0 팔 가림")
    assert saved == ["001_S1_L0_팔_가림_top.jpg", "001_S1_L0_팔_가림_side.jpg"] and not missing
    assert all((folder / f).stat().st_size > 0 for f in saved)
    assert np.load(folder / "001_S1_L0_팔_가림_top_depth.npy").dtype == np.uint16
    row = json.loads((folder / "photos.jsonl").read_text(encoding="utf-8"))
    assert row["label"] == "S1 L0 팔 가림" and row["files"] == saved


def test_stuck_camera_is_reported_not_saved(tmp_path):
    t = Ticks()
    saved, missing = shot.save_shot(
        {"top": Cam(), "side": Cam(stuck=True)}, tmp_path, 1, "a", sleep=t.sleep, clock=t
    )
    assert missing == ["side"] and saved == ["001_a_top.jpg"]


def test_empty_enter_repeats_label_and_q_ends(tmp_path):
    answers = iter(["", "S2 Z1 clear", "", "q"])
    said = []
    n = shot.run({"top": Cam()}, tmp_path, ask=lambda _: next(answers), say=said.append)
    assert n == 2
    assert sorted(p.name for p in tmp_path.glob("*.jpg")) == [
        "001_S2_Z1_clear_top.jpg",
        "002_S2_Z1_clear_top.jpg",
    ]
    assert "라벨" in said[0]
