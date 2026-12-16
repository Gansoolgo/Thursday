"""backend.soma_segmentation: 가짜 모델 출력으로 후처리만 확인 (모델 파일 없음).

출력 모양은 팀 YOLO26n-seg 와 같은 (1,43,8400) · (1,32,160,160).
"""

from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("openvino")
pytest.importorskip("PIL")

from app.vision import backend  # noqa: E402


def fake_outputs():
    """레터박스(640) 좌표의 상자 다섯 개.

    열 0~3 = 중심 x, y, 너비, 높이 / 4~10 = 7종 점수 / 11~ = 마스크 계수.
    """
    rows = np.zeros((43, 8400), np.float32)

    def put(i, cx, cy, size, cls, score):
        rows[0:4, i] = (cx, cy, size, size)
        rows[4 + cls, i] = score
        rows[11, i] = 1.0  # 마스크 = 원형 0번 (모두 양수) → 상자 안 전체

    put(0, 200, 300, 100, 4, 0.9)  # a, 가장 높은 점수
    put(1, 205, 300, 100, 4, 0.8)  # 같은 종류 · 크게 겹침 → 지움 (NMS)
    put(2, 200, 300, 100, 0, 0.7)  # 같은 자리지만 v → 남김 (다른 종류)
    put(3, 500, 300, 60, 6, 0.6)  # p, 떨어진 곳
    put(4, 400, 300, 60, 1, 0.3)  # l, 점수 0.5 미만 → 버림
    proto = np.zeros((1, 32, 160, 160), np.float32)
    proto[0, 0] = 1.0
    return rows[None], proto


class FakeModel:
    """컴파일한 모델 흉내. 추론은 create_infer_request().infer() 로만 받는다 (backend._infer).

    `model(batch)` 는 모델 안의 요청 하나를 함께 써 두 스레드가 동시에 부르면 깨진다 (12/15).
    """

    def __init__(self, outs):
        self.outs = outs

    def create_infer_request(self):
        outs = self.outs

        class Request:
            def infer(self, batch):
                assert batch.shape == (1, 3, 640, 640)
                return dict(enumerate(outs))

        return Request()

    def __call__(self, batch):
        raise AssertionError("model(batch) 는 쓰지 않는다 — 공유 요청이라 동시에 부르면 깨짐")


def run(monkeypatch, outs, rgb):
    monkeypatch.setattr(backend, "_get", lambda name, make: FakeModel(outs))
    return backend.soma_segmentation(Path("fake.xml"), "CPU", rgb)


def test_nms_class_order_and_mask_restore(monkeypatch):
    rgb = np.zeros((320, 640, 3), np.uint8)  # 가로가 길다 → 위아래로 160px 씩 회색 띠
    out = run(monkeypatch, fake_outputs(), rgb)
    # 반 4 = 갈색 = B (12/15) · 점수 순
    assert [d[0] for d in out] == ["soma_b_0", "soma_v_0", "soma_p_0"]
    assert [round(d[1], 2) for d in out] == [0.9, 0.7, 0.6]
    mask = out[0][2]
    assert mask.shape == (320, 640) and mask.dtype == bool
    # 레터박스 y 250~350 → 원본 y 90~190 (위 띠 160px 빼기). x 150~250 은 그대로.
    assert mask[140, 200] and not mask[140, 100] and not mask[30, 200] and not mask[250, 200]
    ys, xs = np.nonzero(mask)
    assert abs(ys.min() - 90) <= 4 and abs(ys.max() - 190) <= 4
    assert abs(xs.min() - 150) <= 4 and abs(xs.max() - 250) <= 4


def test_rejects_unknown_output_shape(monkeypatch):
    rows, proto = fake_outputs()
    with pytest.raises(ValueError):
        run(monkeypatch, (rows[:, :40], proto), np.zeros((64, 64, 3), np.uint8))


def test_rejects_non_rgb_image(monkeypatch):
    with pytest.raises(ValueError):
        run(monkeypatch, fake_outputs(), np.zeros((64, 64), np.uint8))


def test_box_grow_widens_crop(monkeypatch):
    """box_grow 0.2 → 상자 100px 가 120px 로 넓어져 마스크도 그만큼 (기본 0 은 그대로)."""
    monkeypatch.setattr(backend, "_get", lambda name, make: FakeModel(fake_outputs()))
    rgb = np.zeros((320, 640, 3), np.uint8)
    out = backend.soma_segmentation(Path("fake.xml"), "CPU", rgb, box_grow=0.2)
    ys, xs = np.nonzero(out[0][2])
    assert abs(xs.min() - 140) <= 4 and abs(xs.max() - 260) <= 4
    assert abs(ys.min() - 80) <= 4 and abs(ys.max() - 200) <= 4
    with pytest.raises(ValueError):
        backend.soma_segmentation(Path("fake.xml"), "CPU", rgb, box_grow=-0.1)
