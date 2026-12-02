"""YOLO 분할 학습 · 검증 · 내보내기 (GPU 서버에서). 노트북에서 그대로 돌려도 되지만 CPU 라 몇 시간 걸린다.

    CUDA_VISIBLE_DEVICES=0 python train_yolo.py train --data data/soma_seg_v1/data.yaml --model yolo11n-seg.pt
    CUDA_VISIBLE_DEVICES=0 python train_yolo.py val --data ... --weights runs/yolo11n-seg/weights/best.pt
    python train_yolo.py export --weights runs/yolo11n-seg/weights/best.pt      # OpenVINO + ONNX(opset 17)

이 파일은 저장소 밖(서버)으로 복사해서도 쓰게 다른 모듈을 import 하지 않는다.
"""

from __future__ import annotations

import argparse
import json


def train(a) -> None:
    from ultralytics import YOLO

    YOLO(a.model).train(
        data=a.data,
        imgsz=640,
        epochs=a.epochs,
        patience=20,
        batch=16,
        device=a.device,
        workers=8,
        fliplr=0.0,
        flipud=0.0,  # A(왼나사) · B(오른나사)는 거울상 → 뒤집으면 서로 바뀜
        hsv_h=0.005,
        hsv_s=0.5,
        hsv_v=0.4,  # 색이 조각 구분 단서 → 색조는 조금만
        project=a.project,
        name=a.model.replace(".pt", ""),
        exist_ok=True,
        seed=0,
        deterministic=True,
        plots=True,
    )


def val(a) -> None:
    from ultralytics import YOLO

    r = YOLO(a.weights).val(
        data=a.data, imgsz=640, device=a.device, batch=16, plots=False, verbose=False
    )
    names = r.names
    idx = list(r.seg.ap_class_index)
    out = {
        "mask_mAP50": float(r.seg.map50),
        "mask_mAP50_95": float(r.seg.map),
        "per_class_mask_mAP50": {names[int(c)]: float(r.seg.ap50[i]) for i, c in enumerate(idx)},
        "per_class_mask_mAP50_95": {names[int(c)]: float(r.seg.maps[int(c)]) for c in idx},
    }
    print(json.dumps(out, indent=1, ensure_ascii=False))


def export(a) -> None:
    from ultralytics import YOLO

    print(YOLO(a.weights).export(format="openvino", imgsz=640, half=False, device="cpu"))
    print(YOLO(a.weights).export(format="onnx", imgsz=640, opset=17, device="cpu"))


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="YOLO 분할 학습 (#7)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("train")
    t.add_argument("--data", required=True)
    t.add_argument("--model", default="yolo11n-seg.pt")
    t.add_argument("--epochs", type=int, default=100)
    t.add_argument("--device", default="0")
    t.add_argument("--project", default="runs")
    v = sub.add_parser("val")
    v.add_argument("--data", required=True)
    v.add_argument("--weights", required=True)
    v.add_argument("--device", default="0")
    e = sub.add_parser("export")
    e.add_argument("--weights", required=True)
    a = ap.parse_args(argv)
    {"train": train, "val": val, "export": export}[a.cmd](a)


if __name__ == "__main__":
    main()
