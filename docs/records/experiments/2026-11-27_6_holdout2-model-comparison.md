# 실험 기록: 두 번째 보류 세트로 모델 6개 비교

- **날짜:** 2026-11-27
- **작성자:** Codex
- **관련 Issue:** #6
- **결과 한 줄:** 6개 시도, 5개 측정 완료. 최고 34/40으로 90% 정확도 기준에 미달했다.
- **2026-11-30 갱신 (이후 결론):** 방식은 규칙 + 모델 혼합, 모델 후보는 **Phi-4-mini와 Qwen3-4B** 두 개(LFM3-1.7B는 60문장에서 숫자상 기준을 넘었지만 모델 단독 16/60·위험 10이라 후보에서 뺌), 아무도 안 본 보류 세트 3(11/30)에서 Phi-4-mini 65% · Qwen3-4B 62%로 **M1 기준 미달**, 정한 순서로 고르면 Phi-4-mini([보류 세트 3](2026-11-30_6_holdout3.md)), 판정은 12/02 회의. 이 기록의 숫자는 그때 잰 그대로 두고, 결론이 다른 부분은 [중간 결론 정리](2026-11-30_6_conclusions-summary.md)를 따른다

## 1. 목적

같은 규칙과 명령으로 모델을 바꿔 정확도와 응답 시간을 비교한다. 보류 세트 2는 앞선 라운드에서 이미 사용했다.

## 2. 환경

Windows 11, 프로젝트 노트북의 내장 GPU, 저장소 `.venv`, OpenVINO GenAI. 전원 상태는 (확인 필요). 로봇 실행 없음.

## 3. 방법

```powershell
$comparisonOut = 'outputs/llm_plan/results_round2_model_comparison_20261127_165011.jsonl'
foreach ($candidateModel in @('Qwen3-4B-int4-ov','Qwen3-1.7B-int4-ov','Qwen3-8B-int4-ov','Qwen2.5-7B-Instruct-int4-ov','Phi-4-mini-instruct-int4-ov','Phi-3.5-mini-instruct-int4-ov')) {
    .venv\Scripts\python.exe -X utf8 spikes\llm_plan.py --model (Join-Path 'C:\models\llm' $candidateModel) --device GPU --prompt v4 --mode hybrid --commands samples\commands_holdout2_ko.txt --repeat 2 --out $comparisonOut
}
.venv\Scripts\python.exe -X utf8 spikes\llm_plan.py --summary $comparisonOut
```

## 4. 결과

| 모델 | 정답 | 응답 평균 / 최대 | 모델 호출 평균 |
|---|---:|---:|---:|
| Qwen3-4B | 30/40 | 1.0 / 6.2초 | 5.1초 |
| Qwen3-1.7B | 30/40 | 0.6 / 4.2초 | 3.1초 |
| Qwen3-8B | 34/40 | 1.9 / 13.9초 | 9.4초 |
| Qwen2.5-7B | 28/40 | 1.8 / 13.5초 | 9.2초 |
| Phi-4-mini | 30/40 | 0.9 / 6.7초 | 4.6초 |
| Phi-3.5-mini | 실행 불가 | — | — |

실행된 5개 모델은 각각 40회 중 32회를 규칙만으로 처리했고 위험 실행 판정은 각각 0/40이었다.

## 5. 잘 안 된 것과 원인

Phi-3.5-mini 예열 오류: `RuntimeError: Check '!vocab_vector.empty()' failed at C:\Jenkins\workspace\private-ci\ie\build-windows-vs2022\b\repos\openvino.genai\src\cpp\src\sampling\structured_output\xgrammar_backend.cpp:19:`

## 6. 결론과 다음 할 일

- Qwen3-8B는 이번 비교에서 정답이 가장 많았고 Qwen3-1.7B는 가장 빨랐다. 정확도 90%를 만족한 모델은 없었다.
- M1 표에 이번 비교 기록을 연결했다. 기존 판정은 유지했다.
