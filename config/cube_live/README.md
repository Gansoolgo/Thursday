# 소마 큐브 판독기 팀 공통 보정 · 색표

이 폴더 덕분에 어느 PC 에서든 한방 v2 를 실제 카메라로 켜면 소마 큐브 판독이 바로 켜진다.
`config/cube_live.yaml` 이 기본으로 이 폴더를 가리킨다.

| 파일 | 내용 | 출처 |
|---|---|---|
| `calib.json` | 위 카메라 3D 모델 (빈 작업대 깊이로 맞춘 값, 큐브 받침 원점 262.5, 92.5 mm) | 2026-12-08 16:32 실습실 위 카메라, `spikes/soma_real_test.py start` |
| `soma_colors.json` | 조각 7개 색표 (위 · 옆 카메라, Lab 색) | 같은 날 같은 카메라 |

12/10 녹화 채점(#228)과 12/11 실물 시험(#235)이 이 두 파일로 돌았다.

## 다시 만들어야 할 때

- 위 카메라나 큐브 받침을 옮겼을 때: 판독이 엉뚱한 칸을 읽는다. 팀 위 카메라 보정(`config/camera_calibration.yaml`)과 같이 다시 맞추고, 팀에 먼저 알린다.
  1. 빈 작업대에서 `python spikes/soma_real_test.py start --origin 262.5 92.5` 를 사람이 실행한다.
  2. 새 세션 폴더의 `calib.json` 을 이 폴더에 덮어쓴다.
- 조명이 크게 바뀌었을 때: 조각 색을 헷갈린다. `app/vision/cube_live_cam.py` 의 `learn_colors` · `save_colors` 로 새 색표를 만들어 `soma_colors.json` 을 덮어쓴다.

한 PC 에서만 다른 값을 쓰려면 `config/cube_live.yaml` 의 경로를 그 PC 의 파일로 바꾸고, 그 수정은 커밋하지 않는다.
