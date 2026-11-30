# 실험 기록 — #6 계획기 확인 절과 소마 화면 연결

- **날짜** 2026-11-30
- **작성자** Codex
- **관련 Issue** #6
- **결과 한 줄** 대체 환경에서 전체 테스트 326개 통과, 2개 건너뜀.

## 1. 목적

여러 배치 뒤 대상을 생략하면 되묻고, 확인할 물건과 칸이 하나로 좁혀지면 해당 결과만 확인하는지 검사했다. 두 물건 설정이 화면에서 계획기와 안전 검사까지 이어지는지도 검사했다.

## 2. 환경

| 항목 | 값 |
|---|---|
| 장치 | Windows 노트북 |
| 주요 버전 | Ruff 0.17.6, 대체 실행 Python 3.13.13 |
| 모델·하드웨어 상태 | 모델 추론, 로봇 및 카메라 미사용 |

## 3. 방법

```powershell
& ../Thursday/.venv/Scripts/ruff.exe check .
& ../Thursday/.venv/Scripts/python.exe -X utf8 -m pytest -q
New-Item -ItemType Directory -Force .ai | Out-Null
$bp=(Get-ChildItem 'C:/Program Files/Blender Foundation' -Recurse -Filter python.exe | Select-Object -First 1).FullName
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'
& $bp -X utf8 -c "import sys, types; sys.path.append('../Thursday/.venv/Lib/site-packages'); import streamlit; sys.modules.update({name: types.ModuleType(name) for name in ('psutil', 'pandas')}); import pytest; raise SystemExit(pytest.main(['-q','--tb=short','--basetemp=.ai/pytest-planner-world']))"
```

## 4. 결과

```text
All checks passed!
326 passed, 2 skipped in 3.60s
```

## 5. 잘 안 된 것과 원인

지정 가상환경의 Python 3.12는 다음 오류로 시작하지 않았다.

```text
Unable to create process using '"C:\Users\lenovo\AppData\Local\Programs\Python\Python312\python.exe" -X utf8 -m pytest -q'
```

대체 실행은 시스템 부하 측정용 `psutil`과 표 렌더링용 `pandas`를 빈 모듈로 대체했다. 두 모듈의 함수는 이번 테스트에서 호출하지 않았다.

## 6. 결론과 다음 할 일

확인 절과 화면의 계획·안전 검사 경로를 대체 환경에서 확인했다. 지정 가상환경과 실제 화면은 검증이 남아 있다. M1의 모델 정확도와 추론 시간은 이번 시험에서 측정하지 않았다.

## 7. Gate 되돌림

`app/ui/logic.py`를 `f5427f1` 상태로 되돌리고 화면에서 `mention_world` 전달을 제거했다. 새 테스트는 Gate 소스가 계획기 모듈이나 입력 분석 함수에 의존하지 않는지 확인한다. 화면 통합 테스트는 소마큐브 ASK와 색 블록 OK를 확인한다.

```text
All checks passed!
327 passed, 2 skipped in 4.17s
1 passed in 0.03s
```

지정 Python 3.12는 시작 오류가 반복돼 Python 3.13.13으로 검사했다. OpenCV가 없어 2건을 건너뛰었다. M1 성능 측정은 이번 작업에 포함되지 않았다.

## 8. Gate 세계 보완

Gate가 선택된 YAML을 직접 읽는다. 색 블록은 YAML의 형식을 확인하고 기존 별칭 판정을 유지한다. 소마큐브에서는 YAML 별칭과 표시 이름을 검사한다. 설정이 없거나 형식이 틀리면 2번에서 `REJECT`, 코드 `None`으로 막는다.

| 시험 | 결과 |
|---|---|
| 기존 `tests/test_logic.py` | 기본값 23 통과, `world="color_blocks"` 기본값 주입 23 통과 |
| T 조각 전달 / L을 말했는데 T 전달 계획 / T 조각을 S1에 배치 | OK / ASK(5번) / OK |
| 없는 세계 및 형식이 잘못된 설정 | REJECT(2번, 코드 없음) |
| 전체 Ruff / 대체 환경 전체 pytest | `All checks passed!` / `340 passed, 2 skipped in 4.01s` |

지정 Python 3.12는 프로세스 시작 오류가 났다. Ruff는 가상환경 실행 파일, pytest는 Blender Python 3.13.13으로 실행했다. OpenCV가 없어 두 테스트 모듈을 건너뛰었다. 전체 시험의 명령과 결과 원문은 로컬 `.ai/codex-report-planner-world.md`에 남겼다.
