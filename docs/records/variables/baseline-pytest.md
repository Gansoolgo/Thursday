# 기준 코드 시험 결과 (작업 0.1)

결론: 기준 코드에서 시험 3,479개 중 10개가 실패한다. 8개는 이 PC의 시험 환경 때문이고, 2개는 lab-test 브랜치의 설정 · 보정 값이 시험의 기대값과 달라서다. 이 작업이 바꾼 코드 때문인 실패는 없다 (아직 `app/` · `config/`를 고치지 않았다).

- 기준: `origin/wip/1209-lab-test` bcfd9db, 브랜치 `feature/scenario-variables` (12/09).
- 실행 (12/09 21:39, 저장소 맨 위):

```powershell
C:\dev\Thursday-camgrasp\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
```

- 가상환경: `C:\dev\Thursday`에 `.venv`가 없어서 같은 Python 3.12.10 · pytest 9.2.0의 `Thursday-camgrasp/.venv`를 빌려 썼다. 이 환경에는 `lerobot` · `pyserial`이 없다.
- 결과 원문 마지막 줄:

```text
10 failed, 3468 passed, 1 skipped, 1 warning in 1186.27s (0:19:46)
```

## 실패 10개

| 시험 | 에러 원문 (줄임) | 까닭 | 분류 |
|---|---|---|---|
| `test_robot.py::test_find_ports_reads_serial` | `ModuleNotFoundError: No module named 'serial'` | 빌린 가상환경에 pyserial 없음 | 환경 |
| `test_robot.py::test_failed_connect_closes_the_port` | `ModuleNotFoundError: No module named 'lerobot'` | 빌린 가상환경에 lerobot 없음 | 환경 |
| `test_robot.py::test_failed_connect_releases_port_on_lerobot_070_without_torque_off` | 같음 | 같음 | 환경 |
| `test_wrist_capture.py::test_reader_keeps_torque_on_cleanup` | `ModuleNotFoundError: No module named 'lerobot'` | 같음 | 환경 |
| `test_server_v2_review.py::test_symlinked_recording_dir_or_file_is_refused` | `OSError: [WinError 1314] 클라이언트가 필요한 권한을 가지고 있지 않습니다` | Windows에서 관리자 · 개발자 모드가 아니면 심볼릭 링크를 못 만듦 | 환경 |
| `test_server_v2_review.py::test_symlinked_photo_is_refused` | 같음 | 같음 | 환경 |
| `test_b5_review_v2.py::test_list_survives_a_malformed_meta_and_ignores_a_linked_one` | `OSError: [WinError 1314] …` | 심볼릭 링크 권한 | 환경 |
| `test_b5_review_v2.py::test_atomic_does_not_follow_a_planted_temp_name` | `OSError: [WinError 1314] …` | 심볼릭 링크 권한 | 환경 |
| `test_hand_zone.py::test_repo_file_matches_meeting_decision` | `band_y_mm: (160.0, 230.0) != (175.0, 200.0)` | lab-test의 `config/zones.yaml` 건넴 띠 y가 회의 결정값과 다름 (실물 시험 중 바꾼 값으로 보임) | lab-test 값 |
| `test_ik_pick_place.py::test_default_correction_reproduces_12_03_measurements` | `4.999965492871752 < 0.5` (y가 5mm 어긋남) | lab-test의 기본 보정 값이 12/03 측정과 5mm 다름 (12/09 보정 변경으로 보임) | lab-test 값 |

- "lab-test 값" 2개는 이 작업 범위 밖이다. lab-test를 main에 합칠 때 시험 기대값과 설정 중 무엇을 맞출지 팀이 정한다.
- 이 작업의 시험은 위 10개를 뺀 나머지가 계속 통과하는지로 본다.
