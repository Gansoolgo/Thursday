# 실험 기록: 모호한 요청 되묻기 검증

결론: 애매한 요청 22개는 실행 계획 0건으로 모두 되묻고, 분명한 요청 11개는 기대한 단계로 실행했다(Codex 검증 12회 반영, 드문 말투 일부는 한계로 남음).

- 결과: 성공 (최종, 아래 「2026-12-03 최종」 절)
- 날짜: 2026-12-03
- 작성자: Codex(1~2절 검증), Claude(최종 절)
- 관련 Issue: #12

## 1. 무엇을 알고 싶었나

애매한 말에는 실행 계획이 없어야 한다. 분명한 말은 지정한 대상으로 계획해야 한다. 질문에는 물건 ID가 없어야 한다.

## 2. 결과

| 조건 | 결과 | 기준 |
| --- | --- | --- |
| 새 테스트, 미커밋 계획기 | 51 passed | 애매 15개는 되묻기, 분명 8개는 지정된 계획 |
| 같은 테스트, HEAD 계획기 | 22 failed, 29 passed | 수정이 필요한 동작에서 실패 |
| 추가 예문 | 아래 참조 | 애매한 말의 실행 계획 0건 |
| Ruff | All checks passed! | 오류 0건 |

- “빨강이나노랑 줘”와 “빨강이나, 노랑 줘”는 두 함수에서 모두 빨강·노랑 전달 계획이 남았다.
- “빨강이나 노랑 중 노랑만 줘”는 두 함수에서 모두 되물었다.
- 모델의 질문 “block_blue_9인가요?”는 `plan_hybrid`를 그대로 통과했다.
- 사진·영상 및 실물 동작 — 해당 없음. 함수 결과만 확인했다.

## 3. 잘 안 된 것과 원인

샌드박스에서 팀 Python 3.12 프로세스를 시작하지 못했다. Blender Python 3.13.13으로 검증했다. Blender의 NumPy를 먼저 쓰도록 한 뒤에도 PIL과 pandas를 불러오는 중 전체 pytest가 중단됐다.

## 4. 다음 할 일

- 선택 표현과 후보 ID 예문을 시험에 추가하고 팀 Python 3.12에서 전체 pytest를 다시 확인한다.
- 항목별 재현과 수정 방향은 개인 검증 기록 `.ai/REVIEW.md`의 #12 절에 적었다.

---

## 부록

### 환경과 방법

Windows에서 브랜치 `feature/US-04-ask-ambiguous`의 HEAD `e54fa0a` 위 미커밋 변경을 검토했다. 하드웨어 상태는 확인하지 않았다.

```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\ruff.exe check --no-cache .
$blenderPy='C:\Program Files\Blender Foundation\Blender 5.2\5.2\python\bin\python.exe'
$env:PYTHONPATH=(Resolve-Path .venv/Lib/site-packages).Path
$env:PYTHONDONTWRITEBYTECODE='1'
& $blenderPy -m pytest -q -p no:cacheprovider tests/test_planner_ambiguity.py
$env:PYTHONPATH='C:\Program Files\Blender Foundation\Blender 5.2\5.2\python\Lib\site-packages;'+(Resolve-Path .venv/Lib/site-packages).Path
& $blenderPy -m pytest -q -p no:cacheprovider --tb=short
```

추가 예문은 `tests/test_planner_ambiguity.py`의 `WORLDS["blocks2"]`, `SKILLS`, `SLOTS`로 `rule_plan`에 넣었다. 예문에 해당하는 `hand_over` 단계로 `execute` Plan을 만들어 같은 입력으로 `check_llm_plan`에 넣었다. ID 질문은 입력 “음”에 가짜 모델이 해당 질문을 돌려주게 했다. 이전 코드 비교는 `git show HEAD:app/core/planner.py`로 읽은 소스를 Python 프로세스 안에서만 불러와 같은 새 테스트를 실행했다.

### 결과 원문 발췌

```text
51 passed in 0.20s
22 failed, 29 passed in 0.08s
2 failed, 250 passed in 1.99s
ImportError: cannot import name '_imaging' from 'PIL'
ModuleNotFoundError: No module named 'pandas._libs.pandas_parser'
1 skipped, 3 errors in 5.46s
All checks passed!
```

계획 관련 여섯 파일의 실패 두 건도 pandas를 불러오는 중 발생했다. Claude가 보고한 전체 `916 passed, 1 skipped`는 별도 환경 결과다.


## 2026-12-03 재검증

이전 지적 1~5의 재현 예문은 통과했다. 새 예문에서 모호한 요청의 전달 계획과 명확한 요청의 되묻기가 재현됐다.

- 무엇을 확인했나. 브랜치 `feature/US-04-ask-ambiguous`의 HEAD `e54fa0a` 위 미커밋 변경에서 이전 예문과 새 경계 사례의 계획 판정을 비교했다.
- 결과. 새 테스트 85개가 통과했다. “빨강이나초록 줘”는 두 경로가 빨강 전달을 계획했다. “빨강 줘. 그러나 노랑도 줘”와 “빨강 노랑 각각 한 개만 줘”는 두 경로가 되물었다. “BLOCK_BLUE_9인가요?”는 모델 질문에 남았다.
- 환경 문제. 팀 Python 3.12 실행기를 시작하지 못해 Blender Python 3.13.13을 사용했다. 전체 테스트는 Pillow와 pandas를 불러오는 중 중단됐다. 사진·영상 및 실물 동작은 해당 없음.
- 다음 할 일. 선택 표현과 수량의 적용 범위, 물건 ID의 대소문자 처리를 회귀 시험에 넣고 팀 Python 3.12에서 전체 테스트를 다시 확인한다. 항목별 재현은 `.ai/REVIEW.md`의 #12 재검증 절에 남겼다.

### 재검증 명령과 결과 원문

```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\ruff.exe check --no-cache .
git diff --check
$bp='C:\Program Files\Blender Foundation\Blender 5.2\5.2\python'
$env:PYTHONDONTWRITEBYTECODE='1'
$env:PYTHONPATH=(Join-Path $bp 'Lib\site-packages')+';'+(Resolve-Path .venv/Lib/site-packages).Path
& "$bp\bin\python.exe" -m pytest -q -p no:cacheprovider tests/test_planner_ambiguity.py
$files=(Get-ChildItem tests/test_planner*.py).FullName
& "$bp\bin\python.exe" -m pytest -q -p no:cacheprovider --tb=short $files
& "$bp\bin\python.exe" -m pytest -q -p no:cacheprovider --tb=short
```

```text
All checks passed!
85 passed in 0.14s
2 failed, 123 passed in 2.24s
ImportError: cannot import name '_imaging' from 'PIL'
ModuleNotFoundError: No module named 'pandas._libs.pandas_parser'
1 skipped, 3 errors in 3.04s
```


## 2026-12-03 최종

애매한 요청 22개는 두 경로(규칙 계획기 `rule_plan`, 모델 답 사후 확인 `check_llm_plan`) 모두 실행 계획 0건이었다. 분명한 요청 11개는 기대한 단계로 실행됐다. 질문에는 물건 ID가 나오지 않았다.

- 무엇을 확인했나. 커밋 `e7b828d`(96b3dc9 + main 반영)에서 `tests/test_planner_ambiguity.py`와 전체 테스트를 팀 `.venv`(Python 3.12)로 실행했다. 같은 테스트를 #12 시작 전 계획기(`e54fa0a`의 `app/core/planner.py`)로도 실행해 비교했다.
- 사진·영상 및 실물 동작은 해당 없음. 함수 결과만 확인했다.

| 조건 | 결과 | 기준 |
| --- | --- | --- |
| 예문 세트 애매 | 22개 모두 ask | 실행 0건 |
| 예문 세트 분명 | 11개 모두 기대 단계 | 지나친 되묻기 0건 |
| 모호성 테스트, 최종 계획기 | 147 passed | 모두 통과 |
| 같은 테스트, #12 전 계획기 | 89 failed, 58 passed | 고친 동작에서 실패 |
| 전체 pytest (main 반영 뒤) | 1157 passed, 1 skipped | 실패 0 |
| Ruff check | All checks passed! | 오류 0 |

- Codex 검증은 12회 했다. 회마다 지적을 회귀 테스트로 옮겼다. 항목별 내용은 개인 검증 기록 `.ai/REVIEW.md`의 #12 절(1~12차)에 있다.
- 주요 변경 단계. 이름 앞뒤의 고르는 말 검사 → 동작 구간별 판정 → 이어지는 동사("가져다", "놓아") 처리 → 같은 물건 두 번 건네기 되묻기 → "중 …만"으로 고른 후보만 다시 묻지 않기 → 문장 전체 고르는 말(아니면·든지·든가·거나·또는·혹은) 안전장치.
- `ruff format --check .`는 22개 파일이 걸린다. main(`4856573`)에서도 같은 22개이고, #12 파일은 없다.

### 잘 안 된 것과 원인

- 규칙(낱말 목록) 방식이라 새 말투가 나올 때마다 구멍이 생겼다. 12차까지 매번 새 예문이 나왔다. 그래서 사용자 결정으로 반복을 멈췄다.
- 12차 지적("주거나")은 고쳤지만 Codex 재검증(13차)은 하지 않았다.
- 3차 때 회귀 테스트를 넣었다고 보고했으나 명령 실패로 들어가지 않았다. 4차 검증에서 Codex가 찾았고 그때 넣었다.

### 다음 할 일

- 팀 결정: 말 바꾸기("빨강이나 노랑 중에서 아니 그냥 파랑 줘"), "둘 다", 가벼운 지정("빨강이나 줘"), 이름 되짚기("노랑, 노랑 블록 줘"), "빨강 먼저 갖다, 노랑은 하나만 줘"를 실행할지. 지금은 모두 되묻는다.
- 알려진 누락: 선택을 겹쳐 말하면("빨강을 주든지 노랑이랑 파랑 중 노랑만 줘") 노랑을 건넨다.
- 실제 사용자 말을 모아 측정한다 (확인 필요: 누가, 언제).

### 최종 명령과 결과 원문

```powershell
.venv\Scripts\ruff check .
.venv\Scripts\ruff format --check .
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m pytest -q tests/test_planner_ambiguity.py
# #12 전 계획기 비교: app/core/planner.py 를 e54fa0a 판으로 잠시 바꿔 같은 테스트 실행 후 되돌림
git show e54fa0a:app/core/planner.py > app/core/planner.py
.venv\Scripts\python -m pytest -q tests/test_planner_ambiguity.py
```

```text
All checks passed!
22 files would be reformatted, 191 files already formatted
1157 passed, 1 skipped in 119.53s (0:01:59)
147 passed in 0.16s
89 failed, 58 passed in 0.67s
```
# 2026-12-08 추가 시험

`rule_plan`에 문장 7개를 넣었다. `줘`와 `주세요`는 대상 확인, `전달해줘`와 `전달해 줘`는 건네기, `전달하지 마`와 `안 전달해줘`는 실행 단계 없는 질문, 오른쪽 전달 칸에 놓으라는 요청은 H2 놓기 계획을 반환했다.

- `python -m ruff check app/core/planner.py` → `All checks passed!`
- `python -m pytest -q tests/test_planner_ambiguity.py tests/test_planner_soma_slots.py` → `176 passed in 1.59s`
- 마이크, 실제 로봇, 정지 해제 흐름은 시험 범위에 포함하지 않았다.
