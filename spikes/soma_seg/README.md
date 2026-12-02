# 소마 큐브 분할 학습 데이터 · 학습 (#7)

녹화 영상에서 사진을 고르고, 조각 윤곽을 SAM 2.1 로 자동으로 따서 YOLO 분할 학습 데이터를 만든다. 사람이 윤곽을 그리지 않는다.
결과와 숫자는 [실험 기록](../../docs/records/experiments/2026-12-02_7_soma-detect.md) · [데이터 카드](../../docs/records/data/soma_seg_v1.md).

## 준비

- 시스템 Python (노트북): `opencv-python` · `numpy` · `PyYAML` · `ultralytics` (SAM 2.1 쓰려고) · `openvino` (속도 측정)
- 영상: `logs/detect/videos/<clip>/cam_<자리>.mp4` — `spikes/detect.py record` 로 녹화. 어느 영상이 어느 조각인지는 [clips.yaml](clips.yaml)
- 모델 파일 (`logs/detect/models/`, 저장소에 안 올림):
  - `sam2.1_b.pt` — 없으면 처음 실행 때 Ultralytics 가 받음 (154MB)
  - `face_detection_yunet_2023mar.onnx` — opencv_zoo 에서 받음 (얼굴 있는 장면 빼기, #7 ④)

## 순서 (저장소 맨 위 폴더에서)

```powershell
python -m spikes.soma_seg.build_single      # 1. 조각 하나만 찍은 영상 → logs/detect/dataset/soma_seg_v1 (새로 만듦)
python -m spikes.soma_seg.dark_fix single   # 2. 갈색 A · 보라 P 손목 카메라 어두운 면 채우기
python -m spikes.soma_seg.build_mixed       # 3. 섞인 영상 → 같은 폴더에 더함
python -m spikes.soma_seg.dark_fix mixed    # 4. 섞인 장면의 갈색 · 보라 어두운 면
python -m spikes.soma_seg.validate          # 5. 테이프가 섞인 윤곽 등 찾기 (보기만)
python -m spikes.soma_seg.validate --apply  #    → 지우기
```
SAM 이 노트북 CPU 에서 돌아서 1 → 5 전체가 1시간 넘게 걸린다.

학습 (GPU 서버, 이 파일 하나만 복사해 가도 된다):
```bash
CUDA_VISIBLE_DEVICES=0 python train_yolo.py train --data soma_seg_v1/data.yaml --model yolo11n-seg.pt
CUDA_VISIBLE_DEVICES=0 python train_yolo.py val --data soma_seg_v1/data.yaml --weights runs/yolo11n-seg/weights/best.pt
python train_yolo.py export --weights runs/yolo11n-seg/weights/best.pt
```
OTX(Geti 학습 엔진)용 COCO: `python -m spikes.soma_seg.to_coco`. 노트북 속도: `python -m spikes.soma_seg.bench_openvino --model <best.xml>`.

## 장면을 고르고 윤곽을 따는 방법

| 단계 | 조각 하나만 찍은 영상 | 섞인 영상 |
|---|---|---|
| 손 없는 장면 | 조각 둘레에 피부색 거의 없음 (손목: 화면 전체) | 조각들 둘레에 피부색 거의 없음 |
| 흔들림 | 위 · 측면: 앞뒤 0.5초 정지 / 손목: 선명한 절반 | 같음 + 카메라가 멈춰 반복된 화면은 뺌 |
| 조각 찾기 | 그 색 덩어리 (늘 그 색인 테이프 · 로봇 부품은 뺌) | 7색 모두. 테이프 띠 · 다른 조각 가장자리 번짐은 무시 |
| 윤곽 | 색 덩어리 → SAM 상자 + 포함 점 2~3개 + 테이프 위 제외 점 | 같음 |
| 버림 | 화면 끝에 닿음 · 크기가 색 덩어리와 많이 다름 · 그 색 35% 미만 · 둘레가 매트 아님 | 조각 하나라도 실패 · 두 윤곽이 15% 넘게 겹침 · 테이프 띠 모양 |

- 좌우 뒤집기 증강을 끈다: A(왼나사)와 B(오른나사)는 거울상이라 뒤집으면 서로 바뀐다.
- 검증 나누기: 긴 영상은 뒤쪽 20%, 짧은 영상은 5개 중 1개를 통째로 (바로 옆 프레임이 학습 · 검증에 섞이지 않게).

## 한계

- 빨강 V 가 빨간 테이프 위에 있으면 색으로 구분 못 함. L 이 테이프 위에 서 있으면 윗부분만 라벨될 수 있음.
- 손이 나온 장면을 일부러 빼서, 학습한 모델이 손가락을 주황 L 로 잡기도 함 → 손만 나오는 영상을 배경으로 넣을 예정.
- 12/02 영상은 위 · 측면 카메라가 바뀐 채 녹화됨 (`clips.yaml` 의 `swap_top_side`).
