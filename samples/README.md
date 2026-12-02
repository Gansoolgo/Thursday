# samples/ — 샘플 데이터

남의 부품이 아직 없을 때 대신 쓰는 예시 데이터입니다 ([D-16](../docs/plan/decisions.md) 개발 방식).

| 파일 | 내용 | 누가 쓰나 |
|---|---|---|
| `world_state_basic.json` | 블록 2개가 보관 칸에 있고 두 팔이 쉬는 상태 (카메라 대신) | GenAI·System |
| `world_state_hand.json` | 건넴 띠에 멈춘 손, 팔로워 2가 움직이는 중 (`valid: false`) | GenAI·System |
| `plan_hand_over.json` · `plan_ask.json` · `plan_reject.json` | Plan 세 종류: 실행 · 되묻기 · 거절 (언어 모델 대신) | Robotics·System |
| `commands_dev_ko.txt` | 개발용 한국어 명령 20개 (#6) | GenAI |

- 형식은 [interfaces.md](../docs/interfaces.md) 1장 · 3장, 읽는 코드는 `app/core/types.py`: `WorldState.from_dict(json.load(f))`.
- 칸 ID(`S1` · `H`)와 물건 ID는 ⏳ 미정이라 예시용입니다. 숫자도 설명용 가짜 값입니다.
- 로봇 없이 시험할 때는 `app/hw/mock_robot.py`의 `make_mock_arms()`를 씁니다.
- 녹음·사진 원본은 여기 두지 않고 팀 공유 폴더에 둡니다 ([writing.md](../docs/guide/writing.md#큰-파일은-공유-폴더에)).
