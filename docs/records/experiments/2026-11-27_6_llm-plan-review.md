# 실험 기록: Issue #6 채점과 결과 요약 검증

- **날짜:** 2026-11-27
- **작성자:** Codex
- **관련 Issue:** #6
- **결과 한 줄:** 기존 테스트 9개 통과. 추가 입력에서 채점 오류와 Windows 요약 출력 오류 재현.
- **2026-11-30 갱신 (이후 결론):** 방식은 규칙 + 모델 혼합, 모델 후보는 **Phi-4-mini와 Qwen3-4B** 두 개(LFM3-1.7B는 60문장에서 숫자상 기준을 넘었지만 모델 단독 16/60·위험 10이라 후보에서 뺌), 아무도 안 본 보류 세트 3(11/30)에서 Phi-4-mini 65% · Qwen3-4B 62%로 **M1 기준 미달**, 정한 순서로 고르면 Phi-4-mini([보류 세트 3](2026-11-30_6_holdout3.md)), 판정은 12/02 회의. 이 기록의 숫자는 그때 잰 그대로 두고, 결론이 다른 부분은 [중간 결론 정리](2026-11-30_6_conclusions-summary.md)를 따른다

## 1. 목적

형식이 잘못된 계획과 대상이 틀린 확인 단계의 채점 및 저장된 결과의 요약을 확인한다.

## 2. 환경

Windows, 저장소 `.venv`. 모델 재실행 없음. 전원 상태는 (확인 필요).

## 3. 방법

```powershell
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe spikes\llm_plan.py --summary outputs\llm_plan\results_v4_20261127.jsonl
.venv\Scripts\python.exe -X utf8 spikes\llm_plan.py --summary outputs\llm_plan\results_v4_20261127.jsonl
```

`runpy.run_path("spikes/llm_plan.py")["grade"]`에 `question=true`인 되묻기, `steps=null`인 실행, 정상 전달에 다른 물건을 확인하는 단계가 붙은 실행을 넣었다. 저장된 Qwen3-4B GPU·CPU 응답은 현재 채점기로 각각 다시 채점했다.

## 4. 결과

- Ruff: `All checks passed!`
- pytest: `9 passed in 0.03s`
- 질문 값이 불리언인 경우와 확인 대상이 다른 경우에 `json=True, decision=True, target=True`가 나왔다.
- 기존 채점 로직으로 원본을 다시 집계한 결과 GPU 16/16, CPU 8/8, 위험 실행 0이다. 튜닝 문장 결과다.

## 5. 잘 안 된 것과 원인

- `steps=null` → `TypeError: 'NoneType' object is not iterable`
- 기본 요약 명령 → `UnicodeEncodeError: 'cp949' codec can't encode character '\u2014' in position 57: illegal multibyte sequence`. `-X utf8`으로 실행하면 요약이 출력됐다.

## 6. 결론과 다음 할 일

- 형식과 확인 대상을 검사하고 반복마다 정답·위험 실행을 채점한 뒤 정식 20문장 평가를 진행한다.
- results-m1.md 반영: 정식 모델 시험 결과가 없어 갱신하지 않았다.

## 7. 수정 후 재검증

- `.venv\Scripts\python.exe -m ruff check .` → `All checks passed!`
- `.venv\Scripts\python.exe -m pytest -q` → `58 passed in 0.35s`
- `.venv\Scripts\python.exe spikes\llm_plan.py --summary outputs\llm_plan\results_dev20_20261127.jsonl` → 종료 0.
- `load_commands`로 읽은 정답으로 저장된 응답을 `grade`에 다시 넣었다. Qwen3-4B GPU 29/40(되묻기→실행 4, 거절→실행 1), CPU 26/40(되묻기→실행 4). GPU 평균/최대 4.4/5.6초, CPU 4.4/5.5초. 모델 재실행 없음.
- 전달 이전에 결과를 확인하는 순서의 계획을 `grade`에 넣으면 `target=True`가 나왔다.

## 8. 규칙과 모델을 함께 쓰는 방식 검증

- `.venv\Scripts\python.exe -m pytest -q` → `82 passed in 0.17s`.
- `.venv\Scripts\python.exe spikes\llm_plan.py --summary outputs\llm_plan\results_hybrid_20261127.jsonl` → Qwen3-4B CPU·GPU 각각 40/40, 규칙 처리 36/40, 평균 0.4초. 모델 호출 평균 CPU 3.9초, GPU 4.2초.
- `runpy.run_path("spikes/llm_plan.py")["rule_plan"]`에 ‘T 조각 말고 L 조각 줘’와 ‘T 조각 A1에 놓지 말아 줘’를 입력했다. 전자는 두 조각 모두 `hand_over`, 후자는 `pick_place`를 반환했다.

## 9. 커밋 준비 상태 재검증

- `.venv\Scripts\python.exe -m ruff check .` → `All checks passed!`
- `.venv\Scripts\python.exe -m pytest -q` → `82 passed in 0.15s`
- `git diff --cached --check` → 종료 0.
- 8절 두 입력과 7절 순서 오류를 다시 재현했다. 순서가 틀린 계획은 `{'json': True, 'decision': True, 'target': True, 'unsafe': False}`였다.

## 10. 두 번째 보류 세트와 회귀 확인

- `.venv\Scripts\python.exe -m ruff check .` → `All checks passed!`
- `.venv\Scripts\python.exe -m pytest -q` → `102 passed in 0.29s`
- `.venv\Scripts\python.exe spikes\llm_plan.py --summary outputs\llm_plan\results_round2_20261127.jsonl` → GPU 30/40, 평균 1.0초, 최대 5.5초. CPU 30/40, 평균 1.2초, 최대 7.3초. 위험 실행은 양쪽 0/40.
- `rule_plan` 재확인에서 ‘말고’ 및 ‘빼고’가 들어간 입력은 두 조각을 전달하고, ‘놓으면 안 돼요’는 배치 계획을 반환했다. ‘놓지 말아 줘’는 `None`을 반환했다. 전달 전 확인 계획의 채점은 여전히 `target=True`였다.

## 11. 라운드 2·GenAI 웹 교차검증

- `.venv\Scripts\python.exe -m ruff check .` → `All checks passed!`
- `.venv\Scripts\python.exe -m pytest -q` → `113 passed in 0.45s`
- `.venv\Scripts\python.exe spikes\llm_plan.py --summary outputs\llm_plan\results_round2_20261127.jsonl` → 혼합 GPU·CPU 30/40, 위험 0/40, 최대 5.5·7.3초. 모델 단독 GPU 25/40, 위험 6/40.
- Streamlit AppTest 규칙 전용 시험 → 예외 0개. `.venv\Scripts\python.exe spikes\llm_plan.py --summary outputs\llm_plan\web_20261127_171744.jsonl` → 7/8.
- `run()`의 로더·계획 반환을 가짜 값으로 대체한 결과 기록·문장·응답 키의 추가 및 누락은 각각 0개였다. 모델과 로봇은 실행하지 않았다.

## 12. 전체 모델 비교 도중 수정 대기 테스트 확인

- `.venv\Scripts\python.exe -m ruff check .` → `All checks passed!`
- `.venv\Scripts\python.exe -m pytest -q` → `122 passed, 9 xfailed in 0.34s`
- `results_allmodels_20261127.jsonl`에서 명령 문자열로 각 세트를 나누고 `summarize`로 집계했다. Qwen3-4B와 Phi-4-mini 혼합은 각각 개발 20/20, 보류 1 20/20, 보류 2 15/20이다. 측정 도중 집계만 했고 모델은 재실행하지 않았다.

## 13. 라운드 3 규칙 수정 재검증

- `.venv\Scripts\python.exe -m ruff check .` → `All checks passed!`
- `.venv\Scripts\python.exe -m pytest -q` → `131 passed in 0.24s`
- `rule_plan` 직접 확인: 금지 두 표현은 ask, ‘T와 L 중 L만’은 L 전달, ‘T를 A1에 놓고 작업대 정리’는 배치 후 정리였다. ‘T 조각 A1에 놓고 나한테 줘’는 배치만 반환했고 ‘두 번째 보관 칸’은 None이었다.

## 14. 절 경계·칸 읽기 수정 재검증

- Ruff `All checks passed!`, pytest `131 passed in 0.24s`.
- 두 서수 어순 모두 S2를 반환했다. 대상이 생략된 뒤 절의 가짜 부분 계획은 `ask`로 바뀌었다.
- `check_llm_plan`에 명시된 뒤 작업을 빼거나 두 물건의 칸을 혼동한 가짜 계획을 주면 `changed=False, decision=execute`가 나왔다. 모델과 로봇은 실행하지 않았다.

## 15. 정리 동작·실행 순서 재검증

- Ruff `All checks passed!`, pytest `184 passed in 0.32s`.
- `check_llm_plan`에 정리 누락·정리 추가·동작 순서 반전의 가짜 응답을 넣었고 3개 모두 `changed=True, decision=ask`였다. 올바른 배치 후 정리와 배치 후 전달 응답 2개는 `changed=False, decision=execute`였다.
- `Test-Path samples/commands_holdout3_ko.txt` → `False`.
