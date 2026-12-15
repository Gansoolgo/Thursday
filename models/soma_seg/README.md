# 소마 큐브 7조각 분할 모델 (soma_seg)

카메라 화면에서 소마 큐브 조각 7종을 찾고 윤곽(마스크)까지 딴다 (#7). 로봇이 집으려면 조각의 중심과 방향이 필요해서 박스가 아니라 분할 모델로 했다.

| 폴더 | 모델 | 쓰는 곳 |
|---|---|---|
| `yolo26n-seg/best_openvino_model/` | YOLO26n-seg, OpenVINO (FP32, 입력 640) | 노트북 추론 (CPU · GPU · NPU) |
| `yolo26n-seg/best.pt` | 같은 모델의 PyTorch 가중치 | 다시 내보내기 · 이어서 학습 |

경로는 `config/devices.yaml` 의 `models.soma_seg` 에서 읽는다.

## 클래스

| 번호 | 이름 | 색 |
|---|---|---|
| 0 | soma_v | 빨강 |
| 1 | soma_l | 주황 |
| 2 | soma_t | 노랑 |
| 3 | soma_z | 진파랑 |
| 4 | soma_b | 갈색 (왼나사) |
| 5 | soma_a | 초록 (오른나사) |
| 6 | soma_p | 보라 |

4 · 5 번 이름은 12/15 팀 결정(초록 = A, 갈색 = B)으로 바꿨다. 학습은 그대로라 4 번이 갈색, 5 번이 초록이다. `best.pt` 안의 이름표는 옛 이름(4 = soma_a)이 남아 있으니, `app/vision/backend.py` 처럼 번호로 읽는다.

## 성능 (검증 150장, 조각 204개)

| 마스크 mAP50 | 마스크 mAP50-95 | 조각별 mAP50 최저 | 노트북 추론 (모델 실행만, 중간값) |
|---|---|---|---|
| 0.978 | 0.916 | 0.904 (갈색 B) | GPU 6.2ms · NPU 10.6ms · CPU 22.8ms |

- 검증 사진이 학습과 같은 촬영 회차라 실제보다 높을 수 있다. 따로 찍은 시험 세트로는 아직 안 쟀다.
- 알려진 문제: 손가락을 주황 L 로 잡는 경우가 있다 (학습에 손 장면이 없음).
- 자세한 숫자 · 방법: PR #121 실험 기록 `docs/records/experiments/2026-12-02_7_soma-detect.md`, 데이터 카드 `docs/records/data/soma_seg_v1.md`.

## 쓰기

```python
from ultralytics import YOLO

model = YOLO("models/soma_seg/yolo26n-seg/best_openvino_model", task="segment")
r = model.predict(bgr_image, imgsz=640, conf=0.5)[0]   # r.boxes.cls · r.boxes.conf · r.masks.xy
```

## 만든 방법

- 데이터: `soma_seg_v1` (사진 889장, SAM 2.1 자동 라벨). 사진 · 라벨 원본은 팀 드라이브 `학습사진/data/block/soma_seg_v1_data_20261202.zip`
- 학습: 공용 GPU 서버 RTX A6000 1장, Ultralytics 8.4.225, 640 · 100회(45회에서 멈춤), 좌우 뒤집기 끔 (A · B 가 거울상)
- 스크립트: `spikes/soma_seg/` (`train_yolo.py` · `bench_openvino.py`)
- 날짜: 2026-12-02

## 파일 확인 (SHA-256)

| 파일 | SHA-256 |
|---|---|
| `yolo26n-seg/best.pt` | `0818846e12d888c53388cb6b3e76cde9d7030aa56569c42c12d9f6eb3a5e25cb` |
| `yolo26n-seg/best_openvino_model/best.bin` | `7ab6759aca9ecbf42387bd985912368d9503dc43058c1b4088682b5e19047c51` |
| `yolo26n-seg/best_openvino_model/best.xml` | `86fe27ccc1e0c35392be718ce7b2bbc80fc1667c9e93f2e5d368904628fca96f` |

## 라이선스

Ultralytics YOLO 는 AGPL-3.0. 학교 프로젝트 안에서는 문제없고, 밖으로 배포할 때는 확인한다.
