# 실험 기록: 음성·계획기 검토 수정 회귀 시험

- **날짜:** 2026-11-30
- **작성자:** Codex
- **관련 Issue:** #29, #6
- **결과 한 줄:** 대체 Python에서 391개 통과, OpenCV 테스트 1개 건너뜀. Ruff 통과.

## 1. 목적

위험 요청과 불명확한 절이 들어간 문장, 일치 검사를 켠 동일 받아쓰기, H가 없는 장면, 전달한 물건의 재이동 판정을 확인한다.

## 2. 환경

| 항목 | 값 |
|---|---|
| OS | Windows 11 |
| Python | 지정 3.12 시작 실패, Blender 5.2의 Python 3.13 사용 |
| 모델·하드웨어 | 모의 장면과 테스트 대역 사용 |

## 3. 방법

```powershell
.venv\Scripts\python.exe -X utf8 -m ruff check .
.venv\Scripts\python.exe -X utf8 -m pytest -q
.venv\Scripts\ruff.exe check .
$thursdayPython = 'C:\Program Files\Blender Foundation\Blender 5.2\5.2\python\bin\python.exe'
$thursdayTestTemp = Join-Path (Get-Location) ('.pytest-review-fixes-' + [guid]::NewGuid())
& $thursdayPython -X utf8 -c "import sys; sys.path.append(r'.venv\Lib\site-packages'); import pytest; raise SystemExit(pytest.main(['-q', '-rs', '-p', 'no:cacheprovider', '--basetemp', sys.argv[1]]))" $thursdayTestTemp
git diff --check
```

## 4. 결과

```text
All checks passed!
SKIPPED [1] tests\test_calib.py:8: could not import 'cv2': No module named 'cv2'
391 passed, 1 skipped in 3.48s
```

`git diff --check` 출력 없음.

## 5. 잘 안 된 것과 원인

```text
Unable to create process using '"C:\Users\lenovo\AppData\Local\Programs\Python\Python312\python.exe" -X utf8 -m ruff check .'
Unable to create process using '"C:\Users\lenovo\AppData\Local\Programs\Python\Python312\python.exe" -X utf8 -m pytest -q'
```

대체 Python에서도 기존 `.pytest_cache` 아래 임시 디렉터리 생성이 `PermissionError: [WinError 5] 액세스가 거부되었습니다`로 실패해 저장소 루트의 새 임시 디렉터리를 지정했다.

## 6. 결론과 다음 할 일

- **결론:** 추가 판정 테스트와 대체 환경의 전체 테스트를 실행했다. 실제 녹음과 모델 성능은 재측정 전이다.
- **다음:** Claude 환경의 Python 3.12에서 Ruff와 pytest를 다시 실행한다.
- results-m1.md에 음성 시간의 계측 범위를 반영했다.
