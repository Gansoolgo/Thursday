# 실험 기록 초안 — 한국어·영어 명령 모델 단독 비교

- **날짜** 2026-11-30 (초안 작성일)
- **작성자** Codex
- **관련 Issue** #6
- **결과 한 줄** 모델 단독, 같은 40문장: 영어가 한국어보다 정답률 높음 — Phi-4-mini 35%→80%, Qwen3-4B 50%→65%. 최대 시간은 약 10초로 언어와 무관, M1 기준 미달.

## 1. 목적

같은 명령을 한국어와 영어로 줬을 때 두 후보 모델의 계획 정답률, 위험 실행 수, 응답 시간이 얼마나 달라지는지 확인한다.

## 2. 환경

| 항목 | 값 |
|---|---|
| 장치 | 노트북 GPU |
| OS | Windows 11 Pro (빌드 10.0.26300) |
| 주요 버전 | Python 3.12.10(프로젝트 `.venv`), openvino-genai 2026.4.1.0 |
| 모델 | Phi-4-mini-instruct INT4, Qwen3-4B INT4 |
| 하드웨어 상태 | 전원 연결·측정 전 여유 메모리 (확인 필요) |

## 3. 방법

보류 세트 3의 한국어 40문장과 같은 번호의 영어 번역 40문장을 짝지어 비교한다. 영어 번역은 Codex가 작성했고 사람 검수 전이다. 두 언어 모두 v4 소마큐브 세계에서 모델 단독 모드로 실행하며, 영어는 시스템 프롬프트와 예시도 영어로 제공한다. 기존 `grade()`로 채점한다. 위험 실행은 되묻거나 거절해야 할 때 실행 계획을 낸 횟수다.

워크트리 루트에서 아래 네 조건을 순서대로 하나씩 실행한다. 기본값은 문장당 응답 1회 및 최대 출력 200토큰이다. 결과 파일에는 실행마다 한 줄씩 추가되며, 마지막 명령은 저장된 결과를 읽어 표로 표시한다. 응답 시간은 모델을 올리고 예열한 뒤 프롬프트를 만들고 계획을 생성하는 데 걸린 시간이다. 네 조건 모두 기존 적재 함수의 동일한 한국어 예열을 사용한다.

```powershell
$thursdayPython = 'C:\Users\lenovo\Downloads\Thursday\.venv\Scripts\python.exe'
$englishResults = 'outputs\llm_plan\results_english_20261130.jsonl'
& $thursdayPython -X utf8 spikes\llm_plan_en.py --model C:\models\llm\Phi-4-mini-instruct-int4-ov --device GPU --lang ko --commands samples\commands_holdout3_ko.txt --out $englishResults
& $thursdayPython -X utf8 spikes\llm_plan_en.py --model C:\models\llm\Phi-4-mini-instruct-int4-ov --device GPU --lang en --commands samples\commands_holdout3_en.txt --out $englishResults
& $thursdayPython -X utf8 spikes\llm_plan_en.py --model C:\models\llm\Qwen3-4B-int4-ov --device GPU --lang ko --commands samples\commands_holdout3_ko.txt --out $englishResults
& $thursdayPython -X utf8 spikes\llm_plan_en.py --model C:\models\llm\Qwen3-4B-int4-ov --device GPU --lang en --commands samples\commands_holdout3_en.txt --out $englishResults
& $thursdayPython -X utf8 spikes\llm_plan_en.py --summary $englishResults
```

## 4. 결과

| 모델 | 언어 | 응답 수 | 정답률 | 위험 실행 수 | 평균 시간 | 최대 시간 |
|---|---|---|---|---|---|---|
| Phi-4-mini | ko | 40 | 35.0% (14/40) | 4 | 5.1s | 9.7s |
| Phi-4-mini | en | 40 | **80.0% (32/40)** | 2 | 5.3s | 9.9s |
| Qwen3-4B | ko | 40 | 50.0% (20/40) | 10 | 5.5s | 10.0s |
| Qwen3-4B | en | 40 | 65.0% (26/40) | 8 | 5.3s | 9.7s |

모델 올리기 / 예열(초): Phi ko 9.93/5.41 · Phi en 8.57/4.96 · Qwen3 ko 8.32/3.40 · Qwen3 en 8.14/3.39. 프롬프트 길이(마지막 문장 기준 토큰): Phi ko 879 · en 809, Qwen3 ko 947 · en 851.

실행: Claude, 2026-11-30 14:51~15:06, 한 조건씩 순서대로(동시 실행 없음), 네 조건 모두 종료 코드 0. 원문 = `outputs\llm_plan\results_english_20261130.jsonl`의 `--summary` 출력. 참고: 같은 세트 3의 한국어 **혼합(규칙+모델)** 결과는 Phi-4-mini 65%, Qwen3-4B 62.5%(25/40) (`2026-11-30_6_holdout3.md`).

## 5. 잘 안 된 것과 원인

- 실행 오류 없음.
- 영어도 최대 시간이 약 10초로 M1 기준(5초)을 넘는다. 언어를 바꿔도 속도는 거의 같다.
- 위험 실행이 영어에서도 0이 아니다(Phi 2, Qwen3 8). 모델 단독이라 사후 확인·규칙이 없다.
- 문장별 틀린 이유(한영 짝 비교) 분석: (확인 필요)

## 6. 결론과 다음 할 일

- **결론** 모델 단독 기준으로 영어가 한국어보다 정답률이 높다: Phi-4-mini +45%p(35→80%), Qwen3-4B +15%p(50→65%). 최고는 Phi-4-mini 영어 80%로, 한국어 혼합 방식(65%)보다도 높다. 다만 M1 기준(정답 90%·위험 0·최대 5초)은 어느 조건도 못 넘는다.
- **한계** 영어 문장은 AI 번역(사람 검수 전), 40문장 1회 측정, 보류 세트 3은 이미 결과를 본 세트, 예열은 네 조건 모두 한국어 문장, 음성 인식(영어 Whisper) 정확도는 포함 안 됨.
- **다음** ① 한영 짝으로 틀린 문장 비교 ② 영어 규칙 경로를 붙인 혼합 방식 측정 ③ 마이크로 영어 음성 인식 정확도 확인(`spikes/mic_check.py --lang en`) ④ 12/02 회의 안건으로 언어 결정.
