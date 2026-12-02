# GenAI 준비 (로컬 실험) — World State를 받는 계획기 · Safety Gate 초안

> 📌 **3줄 요약**
> - 카메라·로봇 없이 **가짜 작업대 상태(mock World State)** 로 "말 → 계획 → 안전 검사"를 미리 시험하는 폴더입니다.
> - `app/core`에 넣기 전 **초안**입니다. 팀 공통 파일(`app/core/types.py`, `docs/interfaces.md`, `config/*.yaml`)은 건드리지 않았습니다.
> - 처음엔 로컬 브랜치 `local/genai-prep`에서 만들었고, 2026-11-30 #6 초안 PR #73에 포함했습니다.

## 파일

| 파일 | 내용 |
|---|---|
| `types_draft.py` | interfaces.md 1장(World State)·4장(GateDecision) dataclass 복사본. `app/core/types.py`가 생기면 지움 |
| `config_draft/objects.yaml` | 물건 사전 (interfaces.md 2장 형식, 소마 큐브 가정). #6 규칙 사전의 별명을 모두 포함 — 테스트로 확인 |
| `config_draft/slots.yaml` | 칸 목록 (#6 실험 세계 S1~S9·T·A1~A6·H·R). 좌표는 보정(#5) 전이라 비어 있음 |
| `config_draft/safety.yaml` | Safety Gate 설정 (Skill 목록, 단계 수 12, 신뢰도 0.6, 거절할 요청 종류) |
| `make_scenes.py` → `scenes/*.json` | 가짜 작업대 12개: 기본, T 없음, A1 차 있음, 드라이버 2개, T 인식 흐림, 카메라 못 믿음, 비상 정지, 미보정, L 쥐고 있음, 전달 칸 차 있음, 드라이버 없음, T 2개 |
| `scene_cases.txt` | 장면 × 말 28개와 기대 결과 (OK/ASK/REJECT + 실패 코드 + 단계). **개발용** — 규칙을 아는 Claude가 씀 |
| `world_gate.py` | `world_to_text()`(프롬프트용 작업대 설명), `validate()`(Gate 검사 1~8), `plan_world()`·`handle()`(#6 규칙·사후 확인 + 장면) |
| `run_scenes.py` | 장면 시험 실행 (규칙만 / 실제 모델) |
| `speech_gate.py` | 음성 인식 후보가 모호하거나 서로 다르면 물건·칸·동작 확인. 추정한 후보는 질문에만 사용 |
| `run_speech.py` | `spikes/asr.py`에서 저장한 음성 인식 결과를 모의 작업대에서 시험 |
| `eval_report.py` | **보류 세트 3 보고 형식**: 판단별 정답 + Wilson 95%(문장 기준), 위험 실행, OAR·OSR, 오거절, 실패 4분류(malformed·unknown_skill·unknown_object·precondition), 폭주(공백·길이) 따로 집계. `llm_plan.py --out` 결과를 그대로 읽음 |
| `schema_check.py` | Plan 스키마 키워드가 xgrammar에서 강제되는지 점검 + 디코딩이 막지 않는 것 목록. `--probe 모델`로 maxItems·maxLength·uniqueItems 실제 확인 |
| `grammar_ab.py` | `json_schema=` 대 공백 없는 EBNF(`grammar=`) A/B (OpenVINO GenAI #4885 우회로 시험). 결과는 선생 로그 형식 |
| `teacher_log.py` | 선생 로그 한 줄 형식 초안 (모델 원문·고친 계획·설정·시간·사람 라벨 칸) |
| `safety_pairs_draft.txt` | H5 위험 20 ↔ 안전 짝 20 (층 L0~L4 × 위험 4종). **개발용** — 정식 세트는 규칙 모르는 사람이 이 형식으로 따로 |
| `ambiguity_bundles_draft.txt` | 되묻기 묶음 8개(같은 말 × 장면 3 / 같은 장면 × 말 3), 라벨 possible_objects·slots·category·금지 단계. **개발용** |
| `run_label_sets.py` | 위 두 세트를 장면 시험 길(계획기 → Gate 초안)로 돌려 거절률·오거절·OAR·OSR·금지 단계 집계 |

## 실행

```powershell
# 장면 다시 만들기
.venv\Scripts\python.exe -X utf8 spikes\genai_prep\make_scenes.py
# 규칙만 (모델 없이, 몇 초)
.venv\Scripts\python.exe -X utf8 spikes\genai_prep\run_scenes.py --mode rule
# 실제 모델 (GPU). --layout user = 작업대 설명을 마지막 말 앞에 (접두 캐시에 유리)
.venv\Scripts\python.exe -X utf8 spikes\genai_prep\run_scenes.py --mode hybrid --layout user --model C:\models\llm\Phi-4-mini-instruct-int4-ov --out outputs\genai_prep\scenes.jsonl
# 테스트
.venv\Scripts\python.exe -m pytest tests\test_genai_prep.py -q
```

로봇은 움직이지 않습니다. `handle()`은 Gate 판정까지만 하고 Skill을 실행하지 않습니다.

### 음성 인식 결과로 되묻기 시험

`spikes/asr.py`에서 만든 JSONL을 모의 작업대에 적용합니다. 두 인식 결과를 함께 쓰려면 같은 WAV와 명령 목록으로 각각 한 번씩 인식합니다.

```powershell
$recordings = 'outputs/asr/record-validation'
$voice = 'C:/models/asr/whisper-large-v3-turbo-int8-ov'
$planner = 'C:/models/llm/Phi-4-mini-instruct-int4-ov'
.venv/Scripts/python.exe -X utf8 spikes/asr.py --model $voice --device GPU --audio "$recordings/s1_quiet" --commands "$recordings/commands.txt" --out "$recordings/turbo-test.jsonl"
.venv/Scripts/python.exe -X utf8 spikes/genai_prep/run_speech.py --primary "$recordings/turbo-test.jsonl" --scene spikes/genai_prep/scenes/s01_base.json --model $planner --out "$recordings/plans-test.jsonl"
```

`--alternative`로 두 번째 ASR 결과 파일을 추가할 수 있습니다. 등록 이름과 가까운 발음이나 두 번째 인식 결과는 확인 질문을 만드는 데도 사용합니다. `--require-agreement`를 지정하면 같은 문장으로 받아썼더라도 보조 결과를 규칙만으로 계획하고 모의 Gate를 통과시킵니다. 주 계획과 동작·물건·칸의 순서가 일치할 때만 실행 가능으로 판정합니다. 주 결과는 규칙에서 판단할 수 없을 때만 계획 모델을 메모리에 올립니다. `run_speech.py`의 출력 경로는 새 파일이어야 합니다.

## 지금 알게 된 것

- 소마큐브 시험 규칙은 S1~S9와 A1~A6를 인식합니다. 보관 칸 표기와 팀 공통 칸 이름의 연결은 확인 필요입니다.
- #6 규칙 사전은 `soma_t_0`처럼 **고정 ID**를 씁니다. 장면에서 종류가 하나뿐이면 그 ID로 바꾸고(`resolve_ids`), 없거나 여러 개면 Gate가 막습니다
- Gate는 사용자 말을 모르므로(`validate(plan, world)`) 같은 종류가 2개면 사용자가 특정했어도 되묻습니다 — 확인 필요
- 전달 칸 H: 건넨 뒤 사람이 가져간다고 보고 비운 채로 다음 단계를 봅니다 — 확인 필요
- 칸 좌표가 없어 작업 범위 검사(OUT_OF_REACH)는 아직 건너뜁니다
- 실제 모델 시험([실험 기록](../../docs/records/experiments/2026-11-30_6_conclusions-summary.md#2026-11-28-작업대-상태와-safety-gate-초안)): "나사 조각 줘"(A·B는 종류가 달라 Gate 5번에 안 걸림), "T 조각 줘" → 칸 T로 옮기기(칸 이름 T와 물건 T가 겹침)를 **Gate만으로는 못 막음** → 말을 보는 사후 확인을 계속 두거나 Gate에 말을 같이 넘겨야 함

## 확인 필요 (팀)
1. 칸 이름 (interfaces.md `S1..S9, W1..W4, H` vs 실험 `S/T/A/H/R`), 물건 종류 (D-14 색 블록 vs 소마 큐브)
2. 같은 종류 여럿일 때 Gate가 사용자 말을 볼지 (validate 인자 추가 = interfaces.md 변경)
3. Planner가 신뢰도 기준을 한 번 더 적용할지 (지금은 0.6으로 한 번 더 거름)
4. 신뢰도 낮은 물건·없는 물건을 `REJECT(OBJECT_NOT_FOUND)`로 할지 `ASK`로 할지
