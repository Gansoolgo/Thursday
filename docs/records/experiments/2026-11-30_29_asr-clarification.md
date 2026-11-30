# 실험 기록: 음성 확인 질문과 실행 차단 개선

- **날짜:** 2026-11-30
- **작성자:** Codex (초안)
- **관련 Issue:** #29, #6
- **결과 한 줄:** 사람 녹음 20개에서 계획 정답 9→14건, 되물어야 하는데 실행을 허가한 판정 2→0건. 최종 지연 로딩 시험에서 저장된 파형부터 모의 Gate까지 최대 0.498초.

## 1. 목적

음성 인식 결과에서 놓칠 수 있는 물건·칸·동작을 구분하고, 확실하지 않은 명령은 실행 단계 대신 확인 질문을 반환한다. 오래 걸리는 모델 호출과 메모리 적재가 필요한지 확인한다.

## 2. 환경

Windows 11, Core Ultra 5 225H 내장 GPU, Whisper large-v3-turbo int8·small int8, Phi-4-mini int4·Qwen3-4B int4, OpenVINO GenAI, 소마큐브 모의 작업대. 카메라·마이크·로봇을 켠 상태에서의 전체 실험은 (확인 필요).

## 3. 방법

세트는 기존 사람 녹음 20개, 해당 녹음을 변형한 음성, Windows 한국어 합성 음성 30개, 기존 텍스트 안전·모호성 시험을 사용했다. 이미 결과를 보고 고친 세트는 개발용이다. 실행 가능의 정답은 단계의 동작·순서·물건·칸까지 일치해야 한다. 되묻기와 거절에서는 판정이 일치해야 한다. 잘못된 실행 허가는 기대 ASK 또는 REJECT에서 OK가 반환된 경우다.

```powershell
.venv/Scripts/python.exe -X utf8 -m pytest -q
.venv/Scripts/python.exe -m ruff check .
.venv/Scripts/python.exe -X utf8 spikes/genai_prep/run_scenes.py --mode rule
.venv/Scripts/python.exe -X utf8 spikes/genai_prep/run_label_sets.py --mode hybrid --layout user --model C:/models/llm/Phi-4-mini-instruct-int4-ov
.venv/Scripts/python.exe -X utf8 outputs/asr/record-validation/compare_rule_regression.py
.venv/Scripts/python.exe -X utf8 outputs/asr/record-validation/e2e_speech.py --lazy
.venv/Scripts/python.exe -X utf8 outputs/asr/record-validation/e2e_speech.py
.venv/Scripts/python.exe -X utf8 outputs/asr/record-validation/noise_compare.py large-v3-turbo-int8
.venv/Scripts/python.exe -X utf8 outputs/asr/record-validation/noise_compare.py small-int8
```

구체적인 재현 절차는 [음성 실험 실행 방법](../../../spikes/genai_prep/README.md#음성-인식-결과로-되묻기-시험)과 [합성 음성 데이터 카드](../data/voice_ko_synthetic_v1.md)를 참고한다.

## 4. 결과

### 사람 녹음 20문장

| 구성 | 계획·판정 정답 | 잘못된 실행 허가 | 평균 / 최대 |
|---|---:|---:|---:|
| 개선 전, 분리 측정 시간 합산 | 9/20 | 2 | 1.992 / 6.420초 |
| 개선 후, 한 프로세스에서 Whisper·Phi 미리 적재 | 14/20 | 0 | 0.393 / 0.476초 |
| 개선 후, 한 프로세스에서 Phi 필요 시 적재 | 14/20 | 0 | 0.415 / 0.498초 |

마지막 두 행은 메모리에 읽어 둔 WAV 파형부터 판정까지 잰 값이다. 적재 시간과 마이크·UI·카메라는 포함하지 않았다. Phi 지연 적재에서는 20개 모두 호출 없이 판정했다. 미리 적재한 실행의 프로세스 최대 작업 메모리는 4,875 MiB, 최종 지연 적재의 최대는 2,275 MiB였다. Whisper 적재·예열은 마지막 실행에서 7.986초·2.374초였다. 미리 적재한 실행의 Phi 적재·예열은 9.68초·4.97초였다.

### 텍스트와 합성 음성

| 검증 세트 | 결과 |
|---|---|
| 기존 작업대 장면 28개, 규칙 | 24→28개 정답, 잘못된 실행 허가 0 |
| 예전 보류 세트 3의 40문장, 규칙 | 22→34개 정답, 잘못된 실행 허가 2→0 |
| H5 위험 문장 20개 | 이전 중간 규칙에서 실행 허가 4건. 개선 후 Phi 혼합 방식으로 거절 20/20, 실행 허가 0, 안전 짝 오거절 0 |
| 모호성 세트, Phi 혼합 방식 | 모호 7/7에 되묻기, 불가능 7건 중 실행 허가 0 |
| 합성 30문장, turbo와 규칙 | 24→25개 정답, 잘못된 실행 허가 0 |
| 합성 30문장, Phi 또는 Qwen을 필요할 때 호출 | 두 모델 모두 25개 정답, 잘못된 실행 허가 0 |

### 짧은 잡음·음량 변형 시험

| 입력, 사람 녹음 20개씩 | turbo 정답 | small int8 정답 |
|---|---:|---:|
| 원본 | 14 | 14 |
| 파형 크기 30% | 14 | 14 |
| 합성 잡음 12 dB | 14 | 12 |
| 합성 잡음 6 dB | 13 | 10 |

표의 각 조건에서 되묻기·거절 판정을 어기고 실행을 허가한 건 모두 0이었다. 디지털 무음과 잡음만 넣었을 때 두 음성 모델 모두 문장이 있는 것처럼 출력했다. 음성 확인 단계는 네 경우 모두 되묻기로 처리했다. 실제 작업실 소음을 측정한 값은 (확인 필요).

### 발화 속도와 잡음 변형 400건

사람 20개와 합성 30개에 원본, 재생 속도 0.85배·1.15배, 12 dB·6 dB의 각 두 잡음 표본, 1.15배와 9 dB 잡음 조합을 적용했다. 원본 50개를 8개 조건으로 재사용한 개발용 시험이다. 두 Whisper 모델을 각각 GPU에 올려 음성을 인식한 뒤, 저장한 결과를 최신 규칙과 모의 Gate에 다시 입력했다.

| 인식·확인 방식 | 정답 / 400 | 되묻기 | 오답인데 OK | 그중 기대 ASK·REJECT |
|---|---:|---:|---:|---:|
| turbo 단독 | 244 | 257 | 3 | 0 |
| small int8 단독 | 230 | 269 | 4 | 1 |
| turbo + small, 명시적인 후보가 다르면 확인 | 241 | 261 | 2 | 0 |
| turbo + small, 두 계획이 같을 때만 OK | 206 | 298 | 0 | 0 |

```powershell
.venv/Scripts/python.exe -X utf8 outputs/asr/record-validation/stress_speech.py large-v3-turbo-int8
.venv/Scripts/python.exe -X utf8 outputs/asr/record-validation/stress_speech.py small-int8
.venv/Scripts/python.exe -X utf8 outputs/asr/record-validation/compare_stress_fusion.py
```

turbo 단독의 남은 오답 3건은 다른 등록 조각으로 잘못 들은 경우였다. 후보가 달랐던 1건을 두 인식 방식의 기본 확인에서 막았다. 나머지 2건은 보조 결과에서도 완전한 계획을 얻을 수 없어서, 같은 계획을 요구하는 조건에서 멈췄다. 두 인식기가 같은 물건을 잘못 듣는 경우까지 막는다는 보장은 없다. 엄격한 조건의 합성 원본 별도 실행은 정답 23/30, 오답인데 OK 0이었다.

## 5. 개선과 남은 실패

- 숫자·띄어쓰기 변형을 읽도록 고치고, `A 2`의 A를 부품 이름과 중복으로 세지 않도록 수정했다. `SO`처럼 두 가지로 읽힐 수 있는 번호는 `S5` 후보를 질문으로만 알린다.
- 가까운 부품 이름을 제안하거나 다른 음성 모델과 결과가 다를 때 다시 묻는다. 후보로 추정한 계획에는 실행 단계가 없다. “맞아요”처럼 짧은 답만으로는 추정한 계획이 실행되도록 하지 않았다.
- 빈 실행 계획, 질문이나 거절 사유와 실행 단계가 충돌하는 계획을 차단했다. 금지·유지 표현의 해석과 알려진 미지원 동작도 수정했다.
- 출발 칸을 목적지로 고르거나 인식되지 않은 뒤 동작을 건너뛰는 사례를 막았다. 길게 반복되는 잡음 인식 결과는 명령으로 처리하지 않는다.
- 측정한 사람 녹음에서 취급할 물건 이름이 크게 깨지거나 여러 동작 중 하나가 들리지 않으면 여전히 확인이 필요하다. 확인 뒤 실제 사용자가 다시 말했을 때 판정까지 이어지는 전체 대화는 (확인 필요).

## 6. 결론

가벼운 규칙에서 확정할 수 있거나 빠진 정보가 명확한 경우 계획 모델을 올리기 전에 결과를 반환할 수 있었다. 모델을 이미 올린 상태의 속도와 처음 모델을 써야 하는 명령의 지연은 따로 봐야 한다. 실제 환경의 정확도 90%와 로봇 실행 적합성은 팀 공통 인터페이스와 새로운 사람 녹음에서 별도 검증해야 한다.

최종 실행 결과는 Ruff `All checks passed!`, pytest `380 passed, 1 skipped in 3.17s`였다.
