"""노트북 OpenVINO 추론 시간 (모델 실행만, 전처리 · 후처리 제외). 장치: CPU · GPU · NPU.

python -m spikes.soma_seg.bench_openvino --model logs/detect/models/soma_seg_v1/yolo11n-seg/best_openvino_model/best.xml
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import cv2
import numpy as np

from spikes.soma_seg.common import DATASET


def letterbox(path: Path, size: int = 640) -> np.ndarray:
    f = cv2.imread(str(path))
    h, w = f.shape[:2]
    r = size / max(h, w)
    im = cv2.resize(f, (int(w * r), int(h * r)))
    out = np.full((size, size, 3), 114, np.uint8)
    out[: im.shape[0], : im.shape[1]] = im
    return np.ascontiguousarray(out[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255)


def bench(
    model_xml: Path,
    images: list[Path],
    devices=("CPU", "GPU", "NPU"),
    warmup: int = 10,
    runs: int = 100,
) -> dict:
    import openvino as ov

    xs = [letterbox(p) for p in images]
    core = ov.Core()
    model = core.read_model(str(model_xml))
    res = {}
    for dev in devices:
        try:
            t0 = time.perf_counter()
            cm = core.compile_model(model, dev, {"PERFORMANCE_HINT": "LATENCY"})
            compile_s = time.perf_counter() - t0
            req = cm.create_infer_request()
            for i in range(warmup):
                req.infer({0: xs[i % len(xs)]})
            ts = []
            for i in range(runs):
                t = time.perf_counter()
                req.infer({0: xs[i % len(xs)]})
                ts.append((time.perf_counter() - t) * 1000)
            ts = np.array(ts)
            res[dev] = {
                "median_ms": round(float(np.median(ts)), 1),
                "p90_ms": round(float(np.percentile(ts, 90)), 1),
                "compile_s": round(compile_s, 1),
            }
        except Exception as e:  # 장치가 없거나 그 장치에서 못 도는 모델
            res[dev] = {"error": str(e)[:160]}
    return res


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="OpenVINO 추론 시간")
    ap.add_argument("--model", type=Path, required=True, help="best.xml")
    ap.add_argument("--images", type=Path, default=DATASET / "images" / "val")
    ap.add_argument("--n", type=int, default=20, help="쓸 사진 수")
    a = ap.parse_args(argv)
    imgs = sorted(a.images.glob("*.jpg"))[: a.n]
    print(json.dumps(bench(a.model, imgs), indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
