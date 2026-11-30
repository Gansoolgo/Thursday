# 실험 기록: 접두 캐시(같은 프롬프트 앞부분 재사용)가 응답 시간을 줄이는지

- **날짜:** 2026-11-28
- **작성자:** (확인 필요) · 초안은 Claude가 작성
- **관련 Issue:** #6
- **결과 한 줄:** 🔶 바꿀 것 없음 — GPU 기본 설정에 이미 접두 캐시가 켜져 있음(끄면 첫 글자 0.12초 → 0.62초). 따로 켜도 더 빨라지지 않음. 응답 시간 대부분은 글자를 만들어 내는 시간(약 13 tok/s)임.
- **2026-11-30 갱신 (이후 결론):** 방식은 규칙 + 모델 혼합, 모델 후보는 **Phi-4-mini와 Qwen3-4B** 두 개(LFM3-1.7B는 60문장에서 숫자상 기준을 넘었지만 모델 단독 16/60·위험 10이라 후보에서 뺌), 아무도 안 본 보류 세트 3(11/30)에서 Phi-4-mini 65% · Qwen3-4B 62%로 **M1 기준 미달**, 정한 순서로 고르면 Phi-4-mini([보류 세트 3](2026-11-30_6_holdout3.md)), 판정은 12/02 회의. 이 기록의 숫자는 그때 잰 그대로 두고, 결론이 다른 부분은 [중간 결론 정리](2026-11-30_6_conclusions-summary.md)를 따른다

## 1. 목적
프롬프트 앞부분(규칙 설명·작업대 설명, 약 860~930토큰)은 문장마다 같다. 이 부분의 계산을 재사용하면(접두 캐시, prefix caching) 응답이 빨라지는지 본다. 나중에 카메라 정보(World State)가 프롬프트에 붙으면 입력이 길어지므로 미리 여유를 확인한다.

## 2. 환경
| 항목 | 값 |
|---|---|
| 장치 | 노트북 iGPU (Intel Core Ultra 5 225H, 공유 메모리) |
| OS | Windows 11 Pro 10.0.26300 |
| 주요 버전 | Python 3.12, openvino-genai 2026.4.1.0 |
| 모델 | `Phi-4-mini-instruct-int4-ov`, `Qwen3-4B-int4-ov` (INT4) |
| 하드웨어 상태 | 로봇·카메라 사용 안 함. 전원 연결 (확인 필요) |

## 3. 방법
- 문장: `outputs/llm_plan/commands_all60.txt` 60개, 프롬프트 v4, **모델 단독**(모든 문장이 모델을 거치게), 최대 출력 200토큰, 반복 1
- 설정 3가지 (모델마다 새 프로세스로 차례대로 default → on → off)
  - `default`: 지금 `llm_plan.py`와 같은 방식 (`LLMPipeline(model, "GPU")`)
  - `on`: `SchedulerConfig(cache_size=2, enable_prefix_caching=True)`
  - `off`: `SchedulerConfig(cache_size=2, enable_prefix_caching=False)`
- 응답 시간 = 프롬프트 만들기(`make_prompt`) + `pipe.generate()` 한 번 (모델 올리기·예열 뒤). 스크립트는 `llm_plan.py`의 프롬프트·스키마·채점을 그대로 씀
- tok/s = 출력 토큰 합 ÷ (응답 시간 합 − 첫 글자 대기 합). `llm_plan.py --summary`의 tok/s는 첫 글자 대기를 빼지 않으므로 그대로 비교하지 않음

```powershell
.venv\Scripts\python.exe -X utf8 outputs\llm_plan\bench_prefix_cache.py C:\models\llm\Phi-4-mini-instruct-int4-ov default
# 같은 방식으로 on / off, 모델 Qwen3-4B-int4-ov
```
(스크립트와 원본 결과는 `outputs/llm_plan/bench_prefix_cache.py`, `outputs/llm_plan/prefix_cache_20261128.jsonl` — Git 제외 폴더)

## 4. 결과
입력 토큰: Phi-4-mini 864, Qwen3-4B 932.

| 모델 | 설정 | 응답 평균 / 최대 | 5초 넘음 | 첫 글자 평균 (첫 문장) | tok/s | 정답 (60, 참고) |
|---|---|---|---|---|---|---|
| Phi-4-mini | default | 4.23 / 7.89s | 7 | 0.12s (0.43s) | 12.7 | 28 |
| Phi-4-mini | on | 4.17 / 7.74s | 6 | 0.12s (0.45s) | 13.1 | 29 |
| Phi-4-mini | off | 4.58 / 7.30s | 14 | 0.62s (0.62s) | 13.6 | 30 |
| Qwen3-4B | default | 4.37 / 6.99s | 5 | 0.12s (0.61s) | 13.6 | 40 |
| Qwen3-4B | on | 4.44 / 7.07s | 9 | 0.12s (0.56s) | 13.5 | 38 |
| Qwen3-4B | off | 4.96 / 7.51s | 33 | 0.62s (0.62s) | 13.6 | 39 |

- `off`만 첫 글자가 매번 약 0.62초 → 앞부분을 매번 새로 계산함. `default`·`on`은 첫 문장만 0.4~0.6초이고 그 뒤로 0.12초 → **기본 설정이 이미 접두 캐시를 쓰고 있음**
- 모델 단독 응답 4초 남짓 중 첫 글자는 0.12초뿐이고, 나머지는 출력 토큰을 만드는 시간(약 13 tok/s)
- 정답 수는 이미 본 60문장이라 **참고용**(정식 성능 아님). 2026-11-27 전체 비교의 모델 단독 값(Phi-4-mini 28, Qwen3-4B 40)과 비슷함

## 5. 잘 안 된 것과 원인
- 설정마다 출력 글자가 다른 문장이 있음(default 대비 같은 문장 수: Phi-4-mini on 16/60·off 9/60, Qwen3-4B on 36/60·off 30/60). GPU에서 반복마다 출력이 달라지는 문제(인계 문서의 남은 일)와 구별하지 못함 — 같은 설정을 반복해 보지 않았음 (확인 필요)
- 설정 순서를 번갈아 돌리지 않았고 한 번씩만 잼. 평균 0.1초 수준 차이는 흔들림 범위로 봄

## 6. 결론과 다음 할 일
- **결론:** 코드 변경 없음. 접두 캐시는 기본으로 켜져 있고, 더 빠르게 하려면 **출력 토큰을 줄이는 것**(예: 쓰지 않는 칸·긴 goal 문장 줄이기)이 효과가 큼
- **다음:** World State를 프롬프트에 넣을 때 **바뀌지 않는 설명을 앞에, 바뀌는 작업대 상태와 사용자 말을 뒤에** 두어야 캐시가 계속 맞음. Issue 초안(Planner + World State)에 반영
- results-m1.md / decisions.md 반영: 안 함 (판정 숫자와 무관)
