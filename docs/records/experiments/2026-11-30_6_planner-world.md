# 실험 기록 — 두 물건 세계의 계획기 앱 연결

- **날짜:** 2026-11-30
- **작성자:** Codex
- **관련 Issue:** #6
- **결과 한 줄:** 대체 환경에서 전체 320개 통과, 2개 건너뜀. 새 통합 테스트 13개 통과.

## 1. 목적

색 블록과 소마큐브를 같은 규칙 계획기로 처리하고, 가짜 모델 답을 사후 확인한 뒤 UI의 Safety Gate에 전달할 수 있는지 확인한다.

## 2. 환경

| 항목 | 값 |
|---|---|
| 장치 | Windows 11 노트북, CPU에서 테스트 |
| OS 빌드 | (확인 필요) |
| 주요 버전 | Blender Python 3.13.13, pytest 9.2.0, Ruff 0.17.6 |
| 모델 | 가짜 응답 |
| 하드웨어 상태 | (확인 필요) |

## 3. 방법 및 실행 원문

### 지정 환경

```powershell
C:\Users\lenovo\Downloads\Thursday\.venv\Scripts\python.exe -m ruff check .
C:\Users\lenovo\Downloads\Thursday\.venv\Scripts\python.exe -m pytest -q
```

```text
Unable to create process using '"C:\Users\lenovo\AppData\Local\Programs\Python\Python312\python.exe" -m ruff check .'
Unable to create process using '"C:\Users\lenovo\AppData\Local\Programs\Python\Python312\python.exe" -m pytest -q'
```

### 대체 환경

```powershell
& ..\Thursday\.venv\Scripts\ruff.exe check .
$thursdayPython = 'C:\Program Files\Blender Foundation\Blender 5.2\5.2\python\bin\python.exe'
$thursdayTestTemp = Join-Path (Get-Location) ('.pytest_cache\planner-' + [guid]::NewGuid())
New-Item -ItemType Directory -Force (Split-Path $thursdayTestTemp) | Out-Null
& $thursdayPython -c "import sys; sys.path.append(r'..\Thursday\.venv\Lib\site-packages'); import pytest; raise SystemExit(pytest.main(['-q', '-rs', '--basetemp', sys.argv[1]]))" $thursdayTestTemp
& $thursdayPython -c "import sys; sys.path.append(r'..\Thursday\.venv\Lib\site-packages'); import pytest; raise SystemExit(pytest.main(['-q', 'tests/test_planner_world.py']))"
```

```text
All checks passed!
=========================== short test summary info ===========================
SKIPPED [1] tests\test_ai.py:16: could not import 'cv2': No module named 'cv2'
SKIPPED [1] tests\test_calib.py:8: could not import 'cv2': No module named 'cv2'
320 passed, 2 skipped in 3.58s
.............                                                            [100%]
13 passed in 0.51s
```

## 4. 결과

| 조건 | 성공 | 건너뜀 |
|---|---:|---:|
| 전체 테스트 | 320 | 2 |
| 계획기 통합 테스트 | 13 | 0 |

## 5. 잘 안 된 것과 원인

지정된 Python 3.12가 실행되지 않았다. Python 3.13 대체 환경에서 OpenCV를 불러오지 못했다. 초기 pytest 실행은 기본 임시 경로에서 `PermissionError: [WinError 5] 액세스가 거부되었습니다`가 발생해 워크트리 임시 경로로 다시 실행했다.

## 6. 결론과 다음 할 일

- 추가 테스트에서 두 세계의 규칙 계획과 가짜 모델을 사용한 Gate 연결을 확인했다.
- 지정 환경에서 OpenCV 모듈을 포함해 재검증이 필요하다.
- M1 성능을 측정하지 않아 `results-m1.md`와 `decisions.md`는 유지했다.
