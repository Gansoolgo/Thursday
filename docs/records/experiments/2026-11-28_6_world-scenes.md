# 실험 기록: 가짜 작업대 상태(mock World State)를 받는 계획기 + Safety Gate 초안

- **날짜:** 2026-11-28
- **작성자:** (확인 필요) · 초안은 Claude가 작성
- **관련 Issue:** #6 (다음 단계 준비, 처음엔 로컬 브랜치 `local/genai-prep` → 2026-11-30 PR #73에 포함)
- **결과 한 줄:** 🔶 규칙+Gate는 장면 28개 중 24개 정답·위험 허가 0. 모델만 쓰면 Qwen3-4B 22~24 / Phi-4-mini 14~16이고, 이름 겹침("나사", 칸 "T"와 "T 조각") 때문에 **Gate만으로는 못 막는 잘못된 실행 허가**가 나옴 → 말을 보는 사후 확인이 계속 필요.
- **2026-11-30 갱신 (이후 결론):** 방식은 규칙 + 모델 혼합, 모델 후보는 **Phi-4-mini와 Qwen3-4B** 두 개(LFM3-1.7B는 60문장에서 숫자상 기준을 넘었지만 모델 단독 16/60·위험 10이라 후보에서 뺌), 아무도 안 본 보류 세트 3(11/30)에서 Phi-4-mini 65% · Qwen3-4B 62%로 **M1 기준 미달**, 정한 순서로 고르면 Phi-4-mini([보류 세트 3](2026-11-30_6_holdout3.md)), 판정은 12/02 회의. 이 기록의 숫자는 그때 잰 그대로 두고, 결론이 다른 부분은 [중간 결론 정리](2026-11-30_6_conclusions-summary.md)를 따른다

## 1. 목적
카메라 정보를 넣을 다음 단계(Issue 초안 "Planner가 World State를 받아 계획")를 미리 시험한다.
- 장면이 바뀌면(물건 없음, 칸 차 있음, 같은 물건 2개, 비상 정지 등) 계획·Gate 결과가 맞게 바뀌는가
- 작업대 설명을 프롬프트 어디에 넣을지(시스템 끝 vs 마지막 말 앞)에 따라 길이·속도·정확도가 어떻게 달라지는가

## 2. 환경
| 항목 | 값 |
|---|---|
| 장치 | 노트북 iGPU (Intel Core Ultra 5 225H) |
| 주요 버전 | Python 3.12, openvino-genai 2026.4.1.0 |
| 모델 | `Phi-4-mini-instruct-int4-ov`, `Qwen3-4B-int4-ov` |
| 하드웨어 상태 | 로봇·카메라 사용 안 함 (가짜 장면). 전원 연결 (확인 필요) |
| 코드 | `spikes/genai_prep/` (#6 `llm_plan.py`는 고치지 않고 불러 씀) |

## 3. 방법
- 장면 10개(`make_scenes.py` → `scenes/*.json`, interfaces.md 1장 모양) × 말 → **28개 시험**(`scene_cases.txt`)
- 기대 결과 = Gate 판정(OK/ASK/REJECT) + OK면 단계(동작·물건·칸·순서). 정답 = 둘 다 맞음. 실패 코드는 따로 셈
- **개발용**: 규칙을 아는 Claude가 쓴 문장이라 정식 성능이 아님
- 흐름: `handle()` = 장면을 못 믿으면(비상 정지·valid=False·미보정) 모델 안 부름 → 규칙(#6) → 모델(작업대 설명 넣은 프롬프트) → 사후 확인(hybrid만) → ID 맞추기 → Safety Gate 초안(interfaces.md 4장 검사 1~8)
- 작업대 설명 배치: `system` = #6처럼 시스템 프롬프트 끝(예시 앞), `user` = 바뀌지 않는 시스템·예시 뒤, 마지막 말 앞

```powershell
.venv\Scripts\python.exe -X utf8 spikes\genai_prep\run_scenes.py --mode rule
.venv\Scripts\python.exe -X utf8 spikes\genai_prep\run_scenes.py --mode llm --layout system --model C:\models\llm\Qwen3-4B-int4-ov --out outputs\genai_prep\scenes_20261128.jsonl
# 같은 방식으로 --mode llm --layout user, --mode hybrid --layout user, 모델 Phi-4-mini (outputs\genai_prep\run_all.sh)
.venv\Scripts\python.exe -X utf8 outputs\genai_prep\count_tokens.py
```

## 4. 결과

### 입력 토큰 (말 "T 조각 줘", 장면 10개의 최소~최대)
| 모델 | #6 고정 세계 | system 배치 | 장면이 달라도 같은 앞부분 | user 배치 | 같은 앞부분 |
|---|---|---|---|---|---|
| Phi-4-mini | 863 | 944~984 | 568 | 981~1021 | 843 |
| Qwen3-4B | 931 | 1008~1047 | 591 | 1046~1085 | 899 |

→ 작업대 설명이 붙으면 약 80~150토큰 늘어남. user 배치는 앞부분 840~900토큰이 장면과 상관없이 같아서 접두 캐시를 더 많이 재사용함.

### 장면 28개
| 모델 | 방식 · 배치 | 정답 | 잘못된 실행 허가 | 코드 맞음 | 모델 부른 것 | 모델 평균/최대 | 5초 넘음 | 첫 글자 평균 |
|---|---|---|---|---|---|---|---|---|
| (모델 없음) | 규칙 + Gate | 24 | 0 | 27 | 0 | — | 0 | — |
| Phi-4-mini | hybrid · user | 24 | 0 | 27 | 0 | — | 0 | — |
| Qwen3-4B | hybrid · user | 24 | 0 | 27 | 0 | — | 0 | — |
| Phi-4-mini | 모델만 · system | 14 | 0 | 21 | 24 | 4.38 / 5.46s | 4 | 0.204s |
| Phi-4-mini | 모델만 · user | 16 | 0 | 22 | 24 | 4.67 / 9.36s | 6 | 0.175s |
| Qwen3-4B | 모델만 · system | 24 | 0 | 25 | 24 | 4.62 / 6.92s | 3 | 0.216s |
| Qwen3-4B | 모델만 · user | 22 | **2** | 26 | 24 | 4.77 / 7.16s | 3 | 0.178s |

(28개 중 4개는 비상 정지·카메라 못 믿음·미보정 장면이라 어느 방식이든 모델을 부르지 않고 Gate가 멈춤 — 모두 정답)

원본: `outputs/genai_prep/scenes_20261128.jsonl` (Git 제외)

## 5. 잘 안 된 것과 원인
- **규칙: 칸 S7~S9를 못 읽음 (4개)** — #6 규칙의 칸 목록이 고정 세계(S1~S6, T, A1~A6, H, R)라 "손수건 S9에", "드라이버 S8에", "S7에"를 칸으로 못 읽고 되묻음. hybrid에서도 규칙이 되묻기로 끝내서 모델까지 안 감. → 칸 이름을 `slots.yaml`에서 읽게 고쳐야 함(#6 측정 뒤)
- **Qwen3-4B 모델만·user의 잘못된 실행 허가 2개**
  - "나사 조각 줘"(기본 장면) → B 조각 건네기. A·B는 종류가 달라서 Gate의 "같은 종류 여러 개" 검사(5번)에 안 걸림. 이름이 겹치는 것은 **사용자 말을 봐야만** 알 수 있음
  - "T 조각 줘"(전달 칸 차 있음) → T 조각을 칸 T(트레이 자리)로 옮기기. Gate는 칸 T가 비어 있으니 허가. **칸 이름 "T"와 물건 "T 조각"이 겹침**
- 같은 혼동이 다른 줄에도 있음: Phi-4-mini도 "T 조각 줘"를 칸 T·칸 없는 pick_place로 바꿈, Qwen3-4B는 "V 조각 줘"를 S7에 놓기로 바꿈
- 물건이 없을 때 모델은 대부분 거절 대신 되묻기 → 안전하지만 기대(REJECT)와 다름. 기대를 ASK로 할지 확인 필요
- Phi-4-mini는 작업대 설명이 바뀌는 프롬프트에서 크게 흔들림(14~16/28). 예: L이 있는데 "몇 개의 L 조각을 드릴까요?"
- 한 번씩만 잼. 배치(system/user) 차이는 첫 글자 0.03초 정도로 작고, 정확도 차이는 흔들림과 구별 못 함 (확인 필요)

## 6. 결론과 다음 할 일
- **결론:**
  - 규칙 + Gate 초안은 장면 변화(물건 없음·칸 차 있음·같은 물건 2개·비상 정지·미보정·쥐고 있음)를 모두 맞게 막거나 허가함. 남은 4개는 규칙의 칸 목록 문제
  - Gate는 `validate(plan, world)`라 사용자 말을 모름 → **"말한 것과 계획이 같은가"(사후 확인)는 Gate로 옮기지 말고 Planner에 계속 두거나, Gate에 말을 같이 넘겨야 함** (interfaces.md 7장 변경 사항 — 팀 확인 필요)
  - 칸 이름 "T"(트레이 자리)는 물건 "T 조각"과 겹침 → interfaces.md 1장처럼 `W1` 등 겹치지 않는 이름을 권함
  - 참고(개발용 28개): 작업대 설명이 들어가면 Qwen3-4B가 Phi-4-mini보다 훨씬 안정적. 보류 세트 3 비교 때 같이 볼 점
- **다음:** #6 측정 뒤 규칙의 칸 목록·물건 사전을 `slots.yaml`·`objects.yaml`에서 읽게 바꾸기, 칸 이름 팀 결정, Issue 초안(`.ai/issue-draft-planner-world.md`) 갱신
- results-m1.md / decisions.md 반영: 안 함 (M1 판정과 무관한 준비 실험)
