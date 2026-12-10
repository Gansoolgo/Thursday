# config/ — 설정 파일

| 파일 | 내용 | 담당 | 규격 |
|---|---|---|---|
| `devices.yaml` | 장치 (COM 포트 · 카메라) · 추론 장치 · 모델 경로 | (확인 필요) | [interfaces.md](../docs/interfaces.md) |
| `hanbang_v2.yaml` | 한방 v2 앱 설정 (음성 · 안전 · 대기 · 접힌 자세 · 확인 · 녹화 · 서버) | (확인 필요) | 파일 안 주석 |
| `safety.yaml` | 가드레일 규칙 · 등록된 Skill 목록 | (확인 필요) | [interfaces.md](../docs/interfaces.md) |
| `slots_soma.yaml` | 칸 위치: 수납칸 S1~S7 · 전달 칸 H1 · H2 (매트 좌표계 mm) | 박휘성 | [slots-soma.md](../docs/plan/slots-soma.md) |
| `worlds/soma.yaml` | 소마큐브 조각 목록 (작업대 `soma`). `worlds/color_blocks.yaml`은 예전 블록 작업대 | 박휘성 | [interfaces.md](../docs/interfaces.md) 2장 |
| `zones.yaml` | 구역 3개 (사람 · 건넴 띠 · 로봇) 경계 | (확인 필요) | D-20 |
| `handover_band.yaml` | 건넴 띠 손 위 건네기 (팔 나누는 x · 쥐고 기다리는 자리) | (확인 필요) | D-20 |
| `handover_poses.yaml` | 전달 칸에 놓는 자세 (손으로 가르친 관절값, 칸 · 팔마다) | 신재석 | `app/skills/pick_place.py` (#10) |
| `camera_calibration.yaml` | 카메라 보정 (위 · 측면 카메라 ↔ 매트 좌표) | (확인 필요) | `app/vision/calib.py` |
| `robot_calibration.yaml` | 팔 2대의 받침 위치 · 방향 (매트 기준, #5 보정) | 박휘성 · 구경윤 | 0장, D-16 |
| `calibration/` | SO-101 리더·팔로워 캘리브레이션 값 (LeRobot) | 경로 안내는 [calibration/README.md](calibration/README.md) | LeRobot 형식 |

- 공통 파일입니다. 바꾸면 **PR로 올리고 Discord에 알립니다** ([CONTRIBUTING.md](../CONTRIBUTING.md) 6장).
