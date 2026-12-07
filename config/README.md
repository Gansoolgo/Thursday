# config/ — 설정 파일

| 파일 | 내용 | 담당 | 규격 |
|---|---|---|---|
| `objects.yaml` | 다룰 수 있는 물건 목록 | 박휘성 | [interfaces.md](../docs/interfaces.md) 2장 |
| `slots.yaml` | 칸 위치 (보정 결과, 커팅 매트 좌표계 mm) | 박휘성 | 2장 |
| `zones.yaml` | 건넴 띠 사각형 (x 0~600 · y 175~200, D-20 12/07). 사람 · 건넴 띠 · 로봇 구역을 가른다 | 신재석 | [interfaces.md](../docs/interfaces.md) 0장 · `app/core/hand_zone.py` |
| `handover_poses.yaml` | 전달 칸에 놓는 자세 (손으로 가르친 관절값, 칸 · 팔마다) | 신재석 | `app/skills/pick_place.py` (#10) |
| `calibration/` | SO-101 리더·팔로워 캘리브레이션 값 (LeRobot) | 경로 안내는 [calibration/README.md](calibration/README.md) | LeRobot 형식 |
| (예정) 팔별 베이스 위치 | 매트 기준 팔 2대 위치·방향 (#5 보정) | 박휘성·구경윤 | 0장, D-16 |

- 공통 파일입니다. 바꾸면 **PR로 올리고 Discord에 알립니다** ([CONTRIBUTING.md](../CONTRIBUTING.md) 6장).
