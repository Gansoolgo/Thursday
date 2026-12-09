# config/ — 설정 파일

| 파일 | 내용 | 담당 | 규격 |
|---|---|---|---|
| `objects.yaml` | 다룰 수 있는 물건 목록 | 박휘성 | [interfaces.md](../docs/interfaces.md) 2장 |
| `slots.yaml` | 칸 위치 (보정 결과, 커팅 매트 좌표계 mm) | 박휘성 | 2장 |
| `handover_poses.yaml` | 전달 칸에 놓는 자세 (손으로 가르친 관절값, 칸 · 팔마다) | 신재석 | `app/skills/pick_place.py` (#10) |
| `local/` | **이 PC 에만** 쓰는 값 (대기 자세 · 모델 경로 · 포트). 같은 이름의 공통 파일 위에 덮어 읽음, Git 에 안 올라감 | 각 PC | [local/README.md](local/README.md) |
| `calibration/` | SO-101 리더·팔로워 캘리브레이션 값 (LeRobot) | 경로 안내는 [calibration/README.md](calibration/README.md) | LeRobot 형식 |
| (예정) 팔별 베이스 위치 | 매트 기준 팔 2대 위치·방향 (#5 보정) | 박휘성·구경윤 | 0장, D-16 |

- 공통 파일입니다. 바꾸면 **PR로 올리고 Discord에 알립니다** ([CONTRIBUTING.md](../CONTRIBUTING.md) 6장).
- 이 PC 에만 맞는 값은 공통 파일을 고치지 말고 `config/local/` 에 둡니다. 지금 덮어쓰기를 읽는 파일은 `devices.yaml` · `hanbang_v2.yaml` 입니다. 새 PC 에서는 `python -m app.doctor` 로 빠진 값을 확인합니다 ([새 PC 에서 처음 켜기](../docs/guide/new-pc-setup.md)).
