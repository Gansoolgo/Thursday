# 발표 예상 질문과 답변 91개

**12/18 질의응답 때 볼 자료다.** 답은 12/17 main(dd4b7b3)과 PR #298~#301의 기록에 맞췄다.

- 화면용: [qa.pptx](qa.pptx) (103장). 표와 그래프는 여기에만 있다. 질문 찾기 장에서 질문을 누르면 그 장으로 간다.
- 답하는 순서: 바로 답 → 근거 하나 → 한계 하나.
- 먼저 연습할 질문: Q87, Q11, Q79, Q80, Q12, Q58, Q81, Q44, Q45, Q84, Q71, Q88.

## 발표 전에 팀이 정할 것

| 질문 | 정할 것 |
|---|---|
| Q14 | 시연 노트북에서 실제로 쓰는 실행 장치 |
| Q58 | 성공률을 말하는 방법. "저녁 3판 연속"만 말할지, "21판 중 5판"도 말할지 |
| Q64 | 인터넷을 끊고 한 판 돌려 보기 |
| Q85 | 모방학습을 하지 않은 이유. [결정 문서](../plan/decisions.md) D-07에 비어 있다 |
| Q87 | 각자 맡은 일을 자기 말로 고치기 |
| Q88 | 12/17 실물 시험 결과 |
| Q89 | 백업 영상을 준비할지 |

## AI와 LLM

### Q01. Phi-4-mini 선정 벤치마크가 있나요?

**정답은 비슷했고, 더 빠른 Phi를 골랐습니다.** 위험 실행, 정답 수, 속도 순으로 봤습니다. 처음 보는 40문장에서 정답은 한 개 차이였고, 최대 지연은 Phi가 짧았습니다.

- 조건과 한계: 두 모델 모두 목표(정답 90%, 5초 이내, 위험 실행 0)에는 못 미쳤습니다. 이후 규칙을 보강했습니다.
- 꼬리 질문
  - **한 문장 차이면 우연 아닌가요?** 맞습니다. 정답률로 Phi가 낫다고 하지 않습니다. 정확도가 비슷해서 속도로 골랐습니다.
- 근거: [results-m1.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/m1/results-m1.md), [2026-11-30_6_holdout3.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_6_holdout3.md)

### Q02. 더 작은 모델로도 충분하지 않나요?

**더 작은 모델은 위험 실행이 많아 뺐습니다.** 규칙과 함께 쓰면 1.7B도 54개로 비슷했습니다. 하지만 모델만 쓰면 60개 중 16개만 맞고, 위험 실행이 10건이었습니다.

- 조건과 한계: 60문장 중 52문장은 규칙이 처리해 모델 차이가 작게 보이는 시험입니다. 개발 때 본 문장도 들어 있습니다.
- 말할 때 주의: '작은 모델로는 안 된다'고 말하지 않는다. 섞어 쓰면 54개로 비슷했다.
- 꼬리 질문
  - **그래프 차이가 거의 없는데요?** 규칙이 52문장을 먼저 처리하기 때문입니다. 그래서 모델만 따로 쓴 결과를 같이 보고 정했습니다.
- 근거: [results-m1.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/m1/results-m1.md), [2026-11-30_6_conclusions-summary.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_6_conclusions-summary.md)

### Q03. 같은 말을 하면 AI 답도 항상 같나요? (Temperature 0)

**아니요, 판단은 같아도 문장은 달라집니다.** 무작위 뽑기는 껐습니다. 40문장을 3번씩 돌렸을 때 채점 결과는 모두 같았지만, 일부 문장은 글자가 조금 달랐습니다.

- 조건과 한계: 같은 답을 보장하지 않으므로, 답이 나올 때마다 형식과 내용을 다시 검사합니다. 글자가 달라진 원인은 밝히지 못했습니다.
- 꼬리 질문
  - **그럼 로봇 동작도 매번 달라지나요?** 모델 출력은 실행 전에 안전 검사를 거칩니다. 시험한 40문장에서는 3번 모두 판단이 같았습니다.
- 근거: [backend.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/vision/backend.py), [2026-11-30_6_holdout3.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_6_holdout3.md)

### Q04. 프롬프트만으로 JSON을 강제하나요?

**아니요, 출력 형식을 강제하고 다시 검사합니다.** 모델이 정해진 JSON 틀 안에서만 쓰도록 OpenVINO 기능으로 제한합니다. 나온 뒤에도 형식을 한 번 더 검사합니다.

- 조건과 한계: 형식이 맞다고 내용까지 맞는 것은 아닙니다. 내용은 다음 단계인 안전 검사가 따로 봅니다.
- 꼬리 질문
  - **형식 검사에서 틀리면요?** 실행하지 않고 되묻거나 거절합니다. 모델 출력이 바로 모터로 가는 길은 없습니다.
- 근거: [backend.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/vision/backend.py), [planner.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/planner.py), [interfaces.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/interfaces.md)

### Q05. JSON 형식은 맞지만 내용이 틀리면요?

**실행 전에 안전 검사가 막습니다.** 물건이 있는지, 칸이 비었는지, 팔이 닿는지를 검사합니다. 움직이기 직전에 최신 작업대 상태로 한 번 더 확인합니다.

- 조건과 한계: 검사 규칙도 틀릴 수 있습니다. 11/30 시험에서 위험 문장 16개 중 2개를 규칙이 잘못 통과시켜 고쳤습니다.
- 꼬리 질문
  - **고친 뒤에는 0건인가요?** 같은 40문장으로 다시 재서 2건이 0건이 됐습니다. 다만 이미 본 문장이라 새 문장으로 다시 재야 합니다.
  - **LLM이 이 규칙을 바꿀 수 있나요?** 없습니다. LLM은 계획만 내고, 규칙은 설정 파일과 코드에 있습니다.
- 근거: [safety_gate.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/safety_gate.py), [interfaces.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/interfaces.md), [2026-11-30_29_asr.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_29_asr.md)

### Q06. 8초 제한(Timeout)의 근거는 무엇인가요?

**이전 버전의 AI 추천 대기 한도입니다.** 완성본은 조립 중 AI 답을 기다리지 않습니다. 다음 조각은 해답 계산으로 바로 정합니다. 8초는 AI에게 추천을 맡기던 때의 한도입니다.

- 조건과 한계: 8초가 가장 좋은 값이라는 시험은 하지 않았습니다. 예열한 모델이 약 4.8초에 답해 여유를 둔 값입니다.
- 꼬리 질문
  - **왜 AI 추천을 뺐나요?** 해답 계산만으로 완성 가능한 조각을 바로 고를 수 있습니다. 5초 가까이 기다릴 이유가 없었습니다.
  - **말을 이해하는 쪽도 8초인가요?** 아닙니다. 그쪽은 시간 제한이 없고 답 길이만 제한합니다. 그동안에도 '멈춰'는 듣습니다.
- 근거: [2026-12-11_235_cube-live-real.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_235_cube-live-real.md), [cube_advisor.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/cube_advisor.py), [reader_plan.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/reader_plan.py)

### Q07. 제한 시간이 지나면 추론도 종료되나요?

**아니요, 기다리기만 멈춥니다.** 강제로 끊지는 않고 뒤에서 끝나게 둡니다. 그동안에도 '멈춰'는 듣고, 정지나 새 말이 오면 늦게 나온 계획은 버립니다.

- 조건과 한계: 끝날 때까지 GPU를 씁니다. 말을 계획으로 바꾸는 AI에는 시간 제한이 없고, 답 길이만 제한합니다.
- 꼬리 질문
  - **강제 종료는 왜 안 했나요?** 추론 중인 스레드를 억지로 끊으면 GPU 자원이 꼬일 수 있습니다. 결과를 안 쓰는 쪽이 단순하고 안전합니다.
- 근거: [brain.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/brain.py), [backend.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/vision/backend.py), [cube_advisor.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/cube_advisor.py)

### Q08. 제한 시간이 지난 뒤 온 AI 답은 어떻게 처리하나요?

**늦은 답은 실행하지 않고 버립니다.** 계획하는 동안 새 말이나 정지가 들어오면 그 계획은 버립니다. 조립의 다음 조각은 AI와 상관없이 해답 계산으로 정합니다.

- 조건과 한계: 코드와 모의 시험으로 확인했습니다. 실물에서 늦은 답만 따로 만들어 시험하지는 않았습니다.
- 꼬리 질문
  - **늦은 답이 실행되면 어떤 일이 생기나요?** 이미 옮긴 조각을 다시 집으러 갈 수 있습니다. 그래서 버리고, 실행 직전 상태도 다시 봅니다.
- 근거: [brain.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/brain.py), [assembly.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/assembly.py), [reader_plan.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/reader_plan.py)

### Q09. 여러 명령이 동시에 들어오면요?

**정지가 먼저이고, 나머지는 팔별로 나눕니다.** '멈춰'는 다른 일보다 먼저 처리합니다. 나머지 명령은 쓰는 팔이 겹치지 않을 때만 함께 실행합니다.

- 조건과 한계: 한 사람이 쓰는 시스템입니다. 여러 사람이 동시에 말하거나 명령이 계속 쌓이는 상황은 시험하지 않았습니다.
- 꼬리 질문
  - **여러 명이 동시에 말하면요?** 말하는 사람을 구분하지 않습니다. 호출어 'Thursday'로 부른 말만 받습니다.
- 근거: [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [brain.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/brain.py), [hub.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/hw/hub.py)

### Q10. LLM을 제거한 시스템과 비교했나요?

**네, 규칙만 22개, Phi를 더해 26개였습니다.** 처음 보는 40문장 기준입니다. 이후 규칙을 보강하자 규칙만으로 34개까지 올랐고, 그만큼 LLM이 맡는 몫은 줄었습니다.

- 조건과 한계: 34개는 이미 본 문장으로 다시 잰 값입니다. 처음 보는 문장에서 LLM이 더한 정답은 40개 중 4개입니다.
- 말할 때 주의: 'LLM 덕분에 크게 좋아졌다'고 말하지 않는다.
- 꼬리 질문
  - **4개면 LLM이 없어도 되지 않나요?** 정형 명령만 받는다면 그렇습니다. LLM은 규칙에 없는 말을 받아 주는 보조입니다. Q79에서 이어집니다.
- 근거: [2026-11-30_29_asr.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_29_asr.md), [2026-11-30_6_holdout3.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_6_holdout3.md)

### Q11. LLM이 꼭 필요한 기능은 무엇인가요?

**규칙에 없는 말을 이해하는 데 씁니다.** 조립 계산에는 LLM이 필요 없고 쓰지도 않습니다. 규칙이 못 알아들은 말을 해석하고, 자유로운 질문에 답할 때만 씁니다.

- 조건과 한계: 자주 쓰는 명령은 규칙이 처리합니다. 앱 시험 254문장 중 LLM을 부른 것은 42문장(약 17%)이었습니다.
- 꼬리 질문
  - **예를 들면요?** 'T 조각을 S2에 두고 나서 작업대 전체를 정리해 줘'처럼 두 가지 일을 묶은 말입니다.
  - **그럼 생성형 AI 프로젝트가 맞나요?** 맞습니다. 다만 AI를 어디에 쓰고 어디에 쓰지 않을지 나눈 것이 설계의 핵심입니다.
- 근거: [planner.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/planner.py), [brain.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/brain.py), [reader_plan.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/reader_plan.py), [2026-12-11_29_phi-lora.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_29_phi-lora.md)

### Q12. 잘못된 LLM 계획을 실제 차단한 사례는요?

**네, 모의 시험에서 실행 전에 막았습니다.** '가위 가져다줘'에 모델이 드라이버를 건네려 했습니다. 실행 전 확인이 이를 되묻기로 바꿔 움직이지 않았습니다.

- 조건과 한계: 이 사례의 모델은 시험했던 Qwen3-1.7B입니다. 모두 모의 시험이고, 실물에서 막은 사례 기록은 없습니다.
- 말할 때 주의: 시험한 모델이 지금 쓰는 Phi가 아니라는 점을 먼저 밝힌다.
- 꼬리 질문
  - **지금 쓰는 Phi의 사례는요?** '옆 사람한테 건네줘'에 A 조각을 건네려 한 계획을 되묻기로 바꾼 개인 시험 기록이 있습니다. 문서로 정리된 기록은 아닙니다.
  - **막지 못한 적은요?** 11/30 시험에서 규칙이 2건을 잘못 통과시켰고, 고친 뒤 같은 문장에서 0건이 됐습니다.
- 근거: [2026-11-30_6_conclusions-summary.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_6_conclusions-summary.md), [2026-12-11_29_phi-lora.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_29_phi-lora.md)


## 인텔 노트북

### Q13. OpenVINO 미사용과 성능 비교했나요?

**OpenVINO 안에서 장치끼리만 비교했습니다.** 같은 모델을 CPU, GPU, NPU에서 돌렸고 GPU가 6.2ms로 가장 빨랐습니다. OpenVINO를 쓰지 않은 경우와는 비교하지 않았습니다.

- 조건과 한계: 모델 계산만 100번 잰 중앙값입니다. 사진 준비와 결과 정리 시간은 빠져 있습니다.
- 말할 때 주의: 'OpenVINO로 3.7배 빨라졌다'고 말하지 않는다. 장치가 다른 것이다.
- 꼬리 질문
  - **그럼 OpenVINO의 효과는 모르는 것 아닌가요?** 속도가 몇 배 빨라졌다고는 말하지 않습니다. 한 코드로 세 장치를 바꿔 쓰려고 골랐습니다.
- 근거: [2026-12-02_7_soma-detect.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-02_7_soma-detect.md), [devices.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/devices.yaml)

### Q14. CPU·GPU·NPU 중 실제 장치는요?

**LLM과 음성은 GPU, 나머지는 CPU입니다.** 공용 설정 기준입니다. 조각 분할은 설정으로 바꿀 수 있어, 12/14 실물 시험에서는 NPU로 돌려 7조각을 모두 건넸습니다.

- 조건과 한계: NPU 설정은 시험한 노트북에만 있고 공용 설정에는 없습니다. 같은 시험에서 NPU 분할은 중앙값 31.8ms였습니다.
- 말할 때 주의: 발표 노트북의 devices.yaml 실제 값을 발표 전에 확인한다.
- 꼬리 질문
  - **오늘 시연 노트북은요?** 발표 전에 devices.yaml을 확인하고 실제 값을 말합니다. (발표 직전 확인 필요)
- 근거: [devices.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/devices.yaml), [2026-12-14_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-14_real-test.md)

### Q15. 양자화 정밀도는 무엇인가요?

**LLM은 INT4, 음성은 INT8입니다.** 숫자를 작게 줄여 메모리를 아낀 모델입니다. 조각과 손바닥을 찾는 모델은 크기가 작아 줄이지 않은 FP32를 씁니다.

- 조건과 한계: 줄이기 전과 후의 정확도 차이는 음성 모델 일부만 쟀고, LLM은 재지 않았습니다.
- 꼬리 질문
  - **LLM을 INT4로 줄인 이유는요?** 16GB 메모리에 음성·비전과 같이 올려야 했습니다. 동시에 쓰면 메모리가 최대 96%까지 찹니다.
- 근거: [devices.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/devices.yaml), [2026-12-09_38_hand3-palm-seg.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-09_38_hand3-palm-seg.md), models/soma_seg

### Q16. 양자화 정확도 손실도 측정했나요?

**음성 일부만 쟀고, LLM은 재지 않았습니다.** 같은 small 음성 모델에서 INT8은 19.2%, FP16은 20.2%로 큰 차이가 없었습니다. LLM은 INT4만 시험했습니다.

- 조건과 한계: turbo의 9.6%는 모델 자체가 달라 정밀도를 줄인 효과로 볼 수 없습니다. 녹음 20개 기준입니다.
- 꼬리 질문
  - **INT8이 오히려 더 좋은데요?** 20개 녹음의 작은 차이라 좋아졌다고 말할 수 없습니다. 손해가 뚜렷하지 않았다는 정도입니다.
- 근거: [results-m1.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/m1/results-m1.md), [devices.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/devices.yaml)

### Q17. 동시 실행 시 메모리는 얼마나 쓰나요?

**노트북 전체 메모리가 최대 96%까지 찼습니다.** 12/14 실물 조립 중 평균 14.8GB(89%), 최대 16.0GB(96%)였습니다. 16GB 노트북에는 빠듯해서 위험 요소로 봅니다.

- 조건과 한계: 앱과 조립이 함께 돈 약 7분의 기록입니다. 프로그램별로 나눈 값과 몇 시간 동안의 변화는 재지 않았습니다.
- 꼬리 질문
  - **메모리가 다 차면요?** 느려지거나 꺼질 수 있습니다. 그래도 Pico 비상정지는 노트북과 따로 동작합니다.
  - **줄일 방법은요?** LLM을 필요할 때만 올리거나 32GB 노트북을 쓰는 방법이 있습니다. 아직 적용하지 않았습니다.
- 근거: [2026-12-14_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-14_real-test.md)

### Q18. NPU를 사용하지 않았다면 이유는요?

**LLM과 음성은 NPU에서 느리거나 답이 깨졌습니다.** 그래서 LLM과 음성은 GPU로 정했습니다. 조각 찾기는 NPU로 실물 조립까지 해 봤고, 공용 기본값만 CPU입니다.

- 조건과 한계: 이 노트북과 당시 모델 파일에서 본 결과입니다. NPU 자체의 한계라고 말할 수는 없습니다.
- 꼬리 질문
  - **AI PC인데 NPU를 안 쓰면 의미가 있나요?** 조각 찾기는 NPU에서 실물까지 돌렸습니다. GPU는 LLM과 음성에 내주고 작은 모델을 NPU로 옮기는 것이 다음 개선점입니다.
- 근거: [2026-11-30_6_conclusions-summary.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_6_conclusions-summary.md), [2026-11-30_29_asr.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_29_asr.md), [2026-12-02_7_soma-detect.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-02_7_soma-detect.md)

### Q19. 처음 켤 때와 그 뒤의 속도를 나눠 쟀나요?

**네, 켜는 시간과 답하는 시간을 나눠 쟀습니다.** Phi는 모델을 올리는 데 11.44초, 예열에 6.09초가 걸렸습니다. 준비된 뒤에는 답의 중앙값이 4.61초였습니다.

- 조건과 한계: 11/30 시험 값입니다. 사용자가 느끼는 전체 시간은 음성 인식과 로봇 움직임까지 더해집니다.
- 꼬리 질문
  - **처음 쓰는 사람은 20초 넘게 기다리나요?** 앱을 켤 때 미리 올리고 예열합니다. 시연 전에 켜 두면 됩니다.
- 근거: [2026-11-30_6_holdout3.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_6_holdout3.md), [runtime.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/ui/v2/runtime.py)

### Q20. 평균 외 최대 지연도 측정했나요?

**네, AI 계획은 최대 16.5초까지 걸렸습니다.** 11/30 시험은 최대 7.78초였습니다. 작업대 정보까지 넣은 12/10 앱 시험에서는 5~16.5초였습니다. 자주 쓰는 명령은 규칙이 바로 처리합니다.

- 조건과 한계: 시험마다 입력 길이가 달라 바로 비교할 수 없습니다. 말이 끝난 때부터 팔이 움직일 때까지는 따로 재지 않았습니다.
- 꼬리 질문
  - **16초면 쓸 수 없지 않나요?** 그래서 자주 쓰는 명령은 규칙이 처리합니다. 조립 중 다음 조각 선택에도 LLM을 쓰지 않습니다.
- 근거: [2026-11-30_6_holdout3.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_6_holdout3.md), [2026-12-11_29_phi-lora.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_29_phi-lora.md), [2026-12-08_answer-questions.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-08_answer-questions.md)

### Q21. 장시간 부하와 발열은 검증했나요?

**46분은 쟀고, 몇 시간 단위는 못 했습니다.** 12/14 실물 시험 중 46분을 쟀습니다. 노트북은 최고 84.1°C였고, 열 때문에 속도가 떨어지지 않았습니다.

- 조건과 한계: 같은 날 저녁 조립 때는 최고 87.1°C였습니다. 쉬지 않고 몇 시간을 돌린 시험은 없습니다.
- 꼬리 질문
  - **몇 시간 돌리면 어떻게 될 것 같나요?** 가장 걱정되는 것은 메모리입니다. 조립 중 최대 96%까지 찼습니다.
- 근거: [2026-12-14_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-14_real-test.md), [2026-12-15_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-15_real-test.md)

### Q22. 왜 Intel AI PC를 선택했나요?

**노트북 한 대에서 전부 돌리려고 골랐습니다.** 음성, LLM, 비전, 로봇 제어를 인터넷 없이 한 대에서 돌리는 것이 목표였습니다. CPU·GPU·NPU에 일을 나눌 수 있습니다.

- 조건과 한계: 다른 회사 장치보다 빠르다는 비교 시험은 하지 않았습니다.
- 꼬리 질문
  - **Jetson이 더 낫지 않나요?** 비교하지 않아 우열은 말할 수 없습니다. 노트북 한 대로 화면, 음성, 제어까지 끝낼 수 있는 점을 택했습니다.
- 근거: [results-m1.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/m1/results-m1.md), [2026-12-02_7_soma-detect.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-02_7_soma-detect.md), [devices.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/devices.yaml), [README.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/README.md)


## 카메라와 인식

### Q23. RGB-D 카메라 깊이 오차는 얼마인가요?

**절대 오차는 재지 못했고, 간섭은 없었습니다.** 카메라 두 대를 같이 켜도 깊이 값 차이는 평균 0.02mm 이하였습니다. 실제 거리와 비교한 절대 오차는 재지 않았습니다.

- 조건과 한계: 색이나 반사에 따라 깊이가 얼마나 틀어지는지도 이 시험으로는 알 수 없습니다.
- 꼬리 질문
  - **그럼 높이를 어떻게 믿나요?** 높이만 믿지 않고 색과 모양을 같이 봅니다. 위치 오차는 마커로 따로 쟀습니다(Q25).
- 근거: [results-m1.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/m1/results-m1.md), [2026-11-30_37_hp60c.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_37_hp60c.md)

### Q24. 카메라와 로봇 좌표계는 어떻게 변환하나요?

**마커로 화면 위치를 작업대 mm로 바꿉니다.** 작업대 네 모서리의 마커로 화면 점을 mm로 바꿉니다. 그다음 팔 위치에 맞추고 관절 각도를 계산합니다.

- 조건과 한계: 매트 왼쪽 아래를 (0, 0)으로 씁니다. 카메라나 매트가 움직이면 다시 맞춰야 합니다.
- 꼬리 질문
  - **마커가 가려지면요?** 이미 맞춘 값을 계속 씁니다. 켤 때나 카메라를 다시 연결할 때 마커를 다시 확인합니다.
- 근거: [2026-11-30_5_camera-calibration.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_5_camera-calibration.md), [interfaces.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/interfaces.md), [ik.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/ik.py)

### Q25. 좌표 변환 오차를 실제로 측정했나요?

**네, 위 카메라는 최대 1.05mm였습니다.** 작업대 검증지로 잰 값입니다. 위 카메라 평균은 0.61mm, 측면은 1.04mm입니다. 손끝과 조각 위치 오차는 따로 쟀습니다.

- 조건과 한계: 검증지 위 점의 오차입니다. 실제로 집을 때는 조각 인식과 팔 오차가 더해집니다(Q33).
- 꼬리 질문
  - **그럼 조각도 1mm로 집나요?** 아닙니다. 조각 위치는 최대 4.8mm까지 차이가 났습니다. 단계마다 오차가 더해집니다.
- 근거: [2026-11-30_5_camera-calibration.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_5_camera-calibration.md), [2026-12-07_14_world-state-camera.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-07_14_world-state-camera.md), [2026-12-14_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-14_real-test.md)

### Q26. 큐브가 겹치거나 가려지면 어떻게 하나요?

**다른 카메라로 보고, 안 되면 기다립니다.** 위 카메라가 기본이고, 실물 시험에서는 측면 카메라를 함께 썼습니다. 둘 다 가려지면 자세를 못 정해 기다립니다.

- 조건과 한계: 측면 보조는 공용 설정에서는 꺼져 있습니다. 가림은 12/16 시험에서 남은 가장 큰 문제였습니다.
- 꼬리 질문
  - **얼마나 기다리나요?** 시간 기록은 따로 정리하지 못했습니다. 1안에서는 S1의 B 조각을 사람이 다시 놓았습니다.
- 근거: [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md), [grasp.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/grasp.yaml), [cube_live.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/vision/cube_live.py)

### Q27. 조명이 바뀌어도 판독이 가능한가요?

**새 조명에서는 아직 검증하지 못했습니다.** 같은 날 같은 환경에서 찍은 사진으로는 0.978이었습니다. 조명이 크게 바뀌면 색 기준을 다시 맞춰야 합니다.

- 조건과 한계: 0.978은 조각 찾기 점수(mAP50, 1이 만점)이며 '정확도 97.8%'와 다릅니다.
- 말할 때 주의: '정확도 97.8%'라고 바꿔 말하지 않는다.
- 꼬리 질문
  - **발표장 조명은 괜찮나요?** 발표장에서 미리 켜서 확인하고 필요하면 색 기준을 다시 맞춥니다.
- 근거: [2026-12-02_7_soma-detect.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-02_7_soma-detect.md), [2026-12-11_235_cube-live-real.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_235_cube-live-real.md), [cube_live.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/cube_live.yaml)

### Q28. 회전한 큐브의 방향도 인식하나요?

**네, 높이와 색을 함께 봐서 구분합니다.** 90도 돌린 큐브를 높이만으로 보면 12개 중 9개만 자리를 맞혔습니다. 색을 더하자 12개를 모두 맞혔습니다.

- 조건과 한계: 회전 시험은 모의입니다. 실물은 조각 4개로 방향 오차를 쟀고 최대 2.0~3.5도였습니다.
- 꼬리 질문
  - **A와 B처럼 거울 모양은요?** 색으로 구분합니다. 초록이 A, 갈색이 B입니다. 모양만으로는 헷갈립니다.
- 근거: [2026-12-11_235_cube-live-real.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_235_cube-live-real.md), [2026-12-07_14_world-state-camera.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-07_14_world-state-camera.md), [cube_reader.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/vision/cube_reader.py)

### Q29. 카메라가 조금 움직이면 재보정해야 하나요?

**네, 카메라가 움직이면 다시 맞춥니다.** 카메라가 움직인 상태에서는 두 카메라의 위치 차이가 평균 33.5mm였습니다. 다시 맞추자 1.2mm로 줄었습니다.

- 조건과 한계: 켤 때와 카메라를 다시 연결할 때 마커를 확인합니다. 2개 이상이 10mm 넘게 틀어지면 팔을 움직이지 않습니다.
- 꼬리 질문
  - **작업 중에 카메라를 치면요?** 켤 때와 재연결 때 확인하므로 작업 도중에는 바로 알아채지 못할 수 있습니다. 카메라를 치면 다시 켜서 확인합니다.
- 근거: [2026-11-30_5_camera-calibration.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_5_camera-calibration.md), [295](https://github.com/Gansoolgo/Thursday/pull/295), [hanbang_v2.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/hanbang_v2.yaml)

### Q30. 로봇이 물체를 옮긴 후 재인식하나요?

**칸에 놓을 때만 다시 확인합니다.** 물건을 칸에 놓으면 카메라로 다시 봅니다. 손에 건넨 조각은 집게가 열리면 전달한 것으로 봅니다.

- 조건과 한계: 조립 중에는 사람이 화면의 점선대로 놓는다고 보고 진행합니다. 실제로 맞게 끼웠는지는 검사하지 않습니다.
- 꼬리 질문
  - **사람이 다르게 놓으면요?** 지금은 알아채서 고쳐 주지 않습니다. 조각이 보였는지만 확인합니다. Q84에서 이어집니다.
- 근거: [pick_place.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/pick_place.py), [reader_plan.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/reader_plan.py), [assembly.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/assembly.py)

### Q31. 인식 신뢰도가 낮으면 로봇은 정지하나요?

**그 조각만 집지 않고, 전체는 계속합니다.** 확신이 0.6보다 낮으면 없는 것으로 보고 집지 않습니다. 두 번 못 집은 조각은 뒤로 미루고 다른 조각부터 합니다.

- 조건과 한계: 12/15에는 B와 P의 점수가 기준 아래로 떨어져, 남은 조각이 있는데 완료로 본 적이 있습니다.
- 꼬리 질문
  - **0.6은 어떻게 정했나요?** 설정 파일에 둔 시작 값입니다. 이 값이 가장 좋다는 비교 시험은 하지 않았습니다.
- 근거: [safety.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/safety.yaml), [safety_gate.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/safety_gate.py), [assembly.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/assembly.py), [2026-12-15_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-15_real-test.md)

### Q32. 학습·검증 데이터는 분리했나요?

**사진은 나눴지만, 촬영 날은 같습니다.** 학습에 쓴 사진은 검증에 쓰지 않았습니다. 하지만 같은 날 찍은 영상의 뒷부분으로 검증해 점수가 높게 나왔을 수 있습니다.

- 조건과 한계: 검증 150장, 조각 204개 기준입니다. 다른 날 새로 찍은 사진으로 다시 평가해야 합니다.
- 꼬리 질문
  - **그럼 0.978은 믿을 수 없나요?** 같은 환경에서 잘 찾는다는 뜻으로만 씁니다. 새 환경 성능이라고 말하지 않습니다.
- 근거: [2026-12-02_7_soma-detect.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-02_7_soma-detect.md), [results-m1.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/m1/results-m1.md)


## 로봇과 안전

### Q33. 절대 위치 정확도와 반복 정밀도는 얼마인가요?

**손끝은 수평 3mm 이내, 반복 정밀도는 안 쟀습니다.** 보정에 쓰지 않은 8곳을 한 번씩 찍은 결과입니다. 높이는 팔 1이 5~8mm 낮았고, 조각을 옮긴 오차는 7.0~7.9mm였습니다.

- 조건과 한계: 같은 자리를 여러 번 찍는 반복 정밀도 시험은 하지 않았습니다. 12/15 모터 설정을 바꾸기 전 값입니다.
- 꼬리 질문
  - **7mm 오차로 조립이 되나요?** 조립은 사람이 합니다. 로봇은 집어서 손이나 칸에 건네는 일이라 이 정도로도 건넬 수 있었습니다.
- 근거: [2026-12-07_14_world-state-camera.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-07_14_world-state-camera.md), [2026-12-14_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-14_real-test.md), [motion.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/motion.py)

### Q34. IK 해가 여러 개면 어떤 해를 고르나요?

**지금 자세에서 가장 덜 움직이는 해를 고릅니다.** 관절 범위 안의 해만 남기고, 관절 움직임의 합이 가장 작은 것을 고릅니다. 그다음 길에 장애물이 있는지 검사합니다.

- 조건과 한계: 기준 자세가 없으면 손목을 덜 돌리는 해를 고릅니다. 이 선택이 항상 최선이라는 검증은 하지 않았습니다.
- 꼬리 질문
  - **왜 공식으로 바로 푸나요?** 예전 방식은 계획 하나에 몇 초가 걸렸습니다. 공식으로 풀면 중앙값이 0.6ms입니다.
- 근거: [analytic_ik.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/analytic_ik.py), [grasp.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/grasp.yaml), [motion.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/motion.py), [2026-12-14_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-14_real-test.md)

### Q35. 특이점에 접근하면 어떻게 처리하나요?

**따로 감시하지 않고, 해가 없으면 안 움직입니다.** 특이점만 따로 재는 기능은 없습니다. 관절 계산이 안 되거나 범위를 넘으면 그 동작을 하지 않습니다.

- 조건과 한계: 위 표는 특이점이 아니라 손목이 끝까지 돌아가 걸린 사례입니다. 이후 손목 범위를 줄였습니다.
- 꼬리 질문
  - **특이점 근처에서 빨라지지 않나요?** 관절마다 속도 제한이 있습니다. 다만 특이점을 겨냥한 시험은 하지 않았습니다.
- 근거: [295](https://github.com/Gansoolgo/Thursday/pull/295), [ik.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/ik.py), [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md)

### Q36. 두 로봇팔 충돌을 어떻게 막나요?

**가운데를 경계로 구역을 나눕니다.** 두 팔은 자기 쪽에서만 집고, 건네기는 한 번에 한 팔만 합니다. 경계를 넘은 팔이 돌아올 때는 한 팔씩 움직입니다.

- 조건과 한계: 집거나 건네는 동안 두 팔 전체를 서로 실시간으로 검사하지는 않습니다. 경로 검사는 손끝 중심입니다.
- 말할 때 주의: '충돌하지 않는다'고 말하지 않는다. '구역을 나눠 줄였다'까지.
- 꼬리 질문
  - **팔꿈치끼리 부딪힐 수 있지 않나요?** 돌아올 때는 팔꿈치와 손목까지 봅니다. 동시에 집는 동안은 구역 분리에 의존하므로 남은 위험입니다.
- 근거: [2026-12-14_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-14_real-test.md), [zones.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/zones.yaml), [standby.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/standby.py), [motion.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/motion.py)

### Q37. 큐브를 제대로 잡았는지 어떻게 판단하나요?

**집게가 끝까지 닫혔는지로 판단합니다.** 무언가를 쥐면 집게가 끝까지 닫히지 않습니다. 손목 보조를 켜면 집게 모터에 힘이 걸리는지도 함께 봅니다.

- 조건과 한계: 손목 카메라 확인도 만들었지만 지금은 기록용입니다. 이동 중에 떨어뜨린 것은 확실히 알아내지 못합니다.
- 꼬리 질문
  - **왜 카메라로 판정하지 않나요?** 여유가 사진 몇 픽셀뿐인 조각이 있어, 놓쳤는데 잡았다고 볼 수 있었습니다.
- 근거: [wrist_pick.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/wrist_pick.py), [wrist_grasp.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/wrist_grasp.py), [motion.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/motion.py), [2026-12-15_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-15_real-test.md)

### Q38. 모터 과부하가 발생하면요?

**부하 85%나 65°C를 넘으면 그 팔을 세웁니다.** 지금 시연 설정은 세운 뒤 자동으로 풀고 이어 갑니다. 조립을 멈추지 않으려는 선택이라, 원인이 남으면 반복될 수 있습니다.

- 조건과 한계: 부하 85%는 집게를 뺀 관절에 적용합니다. 자동으로 푸는 설정은 파일의 한 줄로 끌 수 있습니다.
- 꼬리 질문
  - **모터가 타지 않나요?** 온도 기준은 따로 있고, 12/15에 잰 최고 온도는 51°C였습니다. 반복되면 사람이 Pico 버튼으로 멈춰야 합니다.
- 근거: [motion.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/motion.py), [grasp.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/grasp.yaml), [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md)

### Q39. 조립 공차를 어떻게 고려했나요?

**끼우는 일은 사람이 하고, 로봇은 건넵니다.** 로봇이 조각을 끼우지 않으므로 끼움 공차는 다루지 않았습니다. 대신 집을 때 여유를 두어 놓침을 줄였습니다.

- 조건과 한계: 로봇이 직접 조립하려면 끼우는 힘과 틈을 따로 재야 합니다. 이번 범위에는 없습니다.
- 꼬리 질문
  - **왜 조립까지 하지 않았나요?** 목표가 작업자를 돕는 조수입니다. 사람이 쌓고 로봇이 다음 조각을 준비하는 구조를 택했습니다.
- 근거: [README.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/README.md), [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md), [2026-12-14_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-14_real-test.md), [295](https://github.com/Gansoolgo/Thursday/pull/295)

### Q40. 누적 위치 오차는 어떻게 보정하나요?

**집을 때마다 위치를 새로 봅니다.** 매번 카메라로 다시 보므로 앞의 오차가 쌓이지 않습니다. 팔의 치우침은 위치별 보정으로 줄였습니다.

- 조건과 한계: 두 시험은 횟수와 조건이 달라 개선율로 비교하지 않습니다. 손목 카메라는 첫 집기가 실패했을 때만 쓰는 보조입니다.
- 꼬리 질문
  - **팔이 처지는 것은요?** 12/15에 모터 설정을 바꿔 팔 1은 15.2mm에서 2.7mm로 줄였습니다. 조각 하나, 자세 하나에서 잰 값입니다.
- 근거: [results-m1.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/m1/results-m1.md), [2026-12-14_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-14_real-test.md), [motion.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/motion.py)

### Q41. 통신이 끊기면 로봇은 어떤 상태가 되나요?

**끊긴 곳에 따라 팔이나 앱이 멈춥니다.** 화면 소식이 3초 끊기면 움직이던 팔을 세웁니다. Pico 연결이 끊기면 앱도 멈추고 이유를 말로 알려 줍니다.

- 조건과 한계: 전원이 갑자기 꺼지거나 선이 완전히 끊긴 상황은 실물로 시험하지 못했습니다.
- 꼬리 질문
  - **정지 버튼 선이 빠지면요?** 선이 빠져도 정지로 보는 방식이라 팔이 섭니다.
  - **12/15에는 앱이 정지를 몰랐다던데요?** 그때는 Pico와 앱이 연결되기 전이었습니다. 지금은 앱도 같이 멈춥니다. 연결 뒤의 실물 시험 기록은 아직 없습니다.
- 근거: [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [brain.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/brain.py), [2026-12-15_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-15_real-test.md)

### Q42. 동작 중 전원이 꺼지면 재시작은요?

**하던 조립은 이어지지 않고 새로 시작합니다.** 조립 진행은 메모리에만 있어 앱이 꺼지면 사라집니다. 화면에서 정지를 푼 경우에는 '이어서 할까요?'를 묻고 이어 갑니다.

- 조건과 한계: Pico 초록 버튼으로 풀면 앱이 다시 켜지고 팔을 접습니다. 이 동작은 실물에서 아직 확인하지 못했습니다.
- 꼬리 질문
  - **조각을 쥔 채 꺼지면요?** 다시 켜지면 집게가 반쯤 닫혀 있어도 팔을 접습니다. 조각을 쥔 채 접을 수 있어 사람이 확인해야 합니다.
- 근거: [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [brain.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/brain.py), [reader_plan.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/reader_plan.py)

### Q43. 물체를 떨어뜨리면 다시 인식하나요?

**집다 놓치면 다시 집고, 옮기다 떨어지면 모릅니다.** 집게를 닫아 빈손인지 확인하고, 팔을 접은 뒤 다시 보고 집습니다. 건네는 도중에 떨어뜨린 것은 아직 감지하지 못합니다.

- 조건과 한계: 팔을 접고 다시 집는 동작은 12/17에 넣었습니다. 가짜 팔 시험만 통과했고 실물 기록은 없습니다.
- 꼬리 질문
  - **실제로 떨어뜨린 적이 있나요?** 네. 12/14에 T를 놓다가, 그리고 회전하다가 떨어뜨린 기록이 있습니다.
- 근거: [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [assembly.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/assembly.py), [2026-12-14_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-14_real-test.md)

### Q44. 사람이 작업 영역에 손을 넣으면요?

**지금은 손이 들어와도 자동으로 서지 않습니다.** 집거나 건네는 중에는 Pico 버튼, 화면 정지 버튼, '멈춰'로 세웁니다. 그래서 담당자가 버튼 옆에서 지켜봐야 합니다.

- 조건과 한계: 손을 감지해 세우는 기능은 있지만 12/16부터 껐습니다. 손 감지 AI는 안전 인증을 받은 장치가 아닙니다.
- 말할 때 주의: '손이 들어오면 멈춘다'고 절대 말하지 않는다. 지금은 꺼져 있다.
- 꼬리 질문
  - **손을 아예 안 보나요?** 전달 칸에 놓을 때는 칸 근처 손을 봅니다. 집으러 가거나 손바닥에 건넬 때는 손 때문에 서지 않습니다.
  - **왜 껐나요?** 손 때문에 자꾸 서서 조립이 끝나지 않았습니다. 성능을 얻고 자동 보호를 하나 내려놓은 선택입니다(Q81).
  - **다치면 누가 책임지나요?** 지금은 시연용이라 담당자가 감독합니다. 제품으로 쓰려면 별도 안전 장치와 인증이 먼저입니다.
- 근거: [grasp.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/grasp.yaml), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md)

### Q45. 비상정지 기능이 있나요?

**네, 노트북과 따로 멈추는 버튼이 있습니다.** Pico가 최대 3.16ms 안에 두 팔에 정지 명령을 보냅니다. 노트북이 세우면 20.34ms까지 늦어졌습니다.

- 조건과 한계: 팔이 완전히 선 시간이 아니라 명령을 보낸 시간입니다. 30% 속도에서 버튼을 누른 뒤 중앙값 3.06도 더 움직였습니다.
- 말할 때 주의: 3.16ms를 '팔이 멈추는 시간'이라고 말하지 않는다.
- 꼬리 질문
  - **3ms면 바로 멈추나요?** 명령은 3ms 안에 가지만 모터가 서는 데 40~50ms가 더 걸립니다. 30% 속도에서 최대 3.89도 밀렸습니다.
  - **버튼으로 전원을 끊나요?** 아닙니다. 지금 자리를 유지하게 합니다. 전원을 끊으면 팔이 떨어질 수 있습니다.
  - **노트북이 멈춰도 되나요?** 네. Pico가 노트북 명령을 막고 직접 세웁니다.
- 근거: [2026-12-09_194_stop-path-compare.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-09_194_stop-path-compare.md), [2026-12-14_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-14_real-test.md), [README.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/README.md)

### Q46. 그럼 현재 시스템은 안전하지 않은 것 아닌가요?

**산업용으로는 아직 안전하지 않습니다.** 정해진 공간에서 담당자가 지켜보는 시제품입니다. 비상정지는 만들었지만, 사람의 접근을 막는 장치와 인증은 없습니다.

- 조건과 한계: 저속 운전, 구역 분리, 비상정지 버튼, 담당자 감독을 전제로만 시연합니다.
- 말할 때 주의: 방어하지 말고 먼저 인정한 뒤, 무엇을 했는지 말한다.
- 꼬리 질문
  - **그럼 왜 시연하나요?** 작은 팔과 가벼운 조각으로, 느린 속도로 움직이는 개념 증명이기 때문입니다. 위험을 알고 조건을 정해 보여 드립니다.
- 근거: [grasp.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/grasp.yaml), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [2026-12-09_194_stop-path-compare.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-09_194_stop-path-compare.md)

### Q47. 왜 로봇팔을 두 대 사용했나요?

**한 팔이 건넬 때 다른 팔이 준비합니다.** 팔 하나가 조각을 건네는 동안 다른 팔이 다음 조각을 미리 집어 둡니다. 사람이 기다리는 시간을 줄이려는 구조입니다.

- 조건과 한계: 한 팔만 썼을 때와 시간을 비교하지 않았습니다. 몇 % 빨라졌다고 말할 수 없습니다(Q66).
- 꼬리 질문
  - **한 팔로도 되지 않나요?** 됩니다. 다만 집는 동안 사람이 기다려야 합니다. 작업대 양쪽 칸이 한 팔에 다 닿지 않는 이유도 있습니다.
- 근거: [README.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/README.md), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [assembly.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/assembly.py), [2026-12-11_235_cube-live-real.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_235_cube-live-real.md)


## 소프트웨어 구조

### Q48. 고장 나면 전체가 멈추는 곳은 어디인가요?

**노트북, 앱, 그리고 Pico입니다.** 모든 판단은 노트북 한 대의 프로그램 하나가 합니다. 팔 명령도 모두 Pico를 지나가므로, Pico가 고장 나면 팔을 조종할 수 없습니다.

- 조건과 한계: 예비 노트북이나 예비 전원은 없습니다. 시제품이라 단순한 구조를 택했습니다.
- 꼬리 질문
  - **노트북이 꺼지면 팔은요?** 새 명령이 끊깁니다. 그때 팔이 어떻게 되는지는 실물로 시험하지 않았습니다. 위험하면 사람이 Pico 버튼을 누릅니다. Pico에는 노트북 신호가 끊기면 세우는 기능이 있지만 지금 앱은 그 신호를 보내지 않습니다.
- 근거: [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), firmware/pico_estop

### Q49. 특정 모듈만 실패하면 재시작할 수 있나요?

**카메라와 팔은 하나씩 다시 연결합니다.** 장치마다 따로 연결하고 끊을 수 있습니다. AI 모델이나 앱 자체가 멈추면 앱을 다시 켜야 합니다.

- 조건과 한계: 런처가 앱을 자동으로 다시 켜는 것은 Pico 초록 버튼을 눌렀을 때뿐입니다. 실물 확인은 아직입니다.
- 꼬리 질문
  - **계속 꺼졌다 켜지면요?** 1분에 3번을 넘으면 자동 재시작을 멈추고 알립니다.
- 근거: [hub.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/hw/hub.py), [main.js](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/desktop/main.js), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md)

### Q50. 작업 중간 상태는 어디에 저장하나요?

**메모리에 두고, 기록은 파일로 남깁니다.** 놓은 조각과 다음 조각은 앱이 켜져 있는 동안만 기억합니다. 무슨 일이 있었는지는 파일로 남아 나중에 볼 수 있습니다.

- 조건과 한계: 기록 파일로 조립을 이어서 시작하는 기능은 없습니다.
- 꼬리 질문
  - **왜 저장하지 않나요?** 꺼진 사이 사람이 조각을 옮겼을 수 있습니다. 다시 보고 새로 시작하는 쪽이 안전합니다.
- 근거: [reader_plan.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/reader_plan.py), [assembly.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/assembly.py), [eventlog.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/eventlog.py), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md)

### Q51. 같은 명령이 두 번 전달되면요?

**실행 직전에 다시 확인해 막습니다.** 움직이기 직전에 작업대를 다시 봅니다. 이미 목표 칸에 있거나 팔이 일하는 중이면 새로 움직이지 않습니다.

- 조건과 한계: 명령마다 고유 번호를 붙여 중복을 거르는 기능은 없습니다.
- 꼬리 질문
  - **'T 줘'를 두 번 말하면요?** 두 번째는 수납칸에 T가 없으므로 안전 검사에서 걸립니다.
- 근거: [pick_place.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/pick_place.py), [hub.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/hw/hub.py), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [brain.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/brain.py)

### Q52. 카메라와 로봇 상태는 어떻게 동기화하나요?

**화면마다 시각을 붙여 오래된 것은 안 씁니다.** 카메라 화면과 팔 상태에 찍힌 시각을 함께 둡니다. 너무 오래된 화면으로는 새 동작을 시작하지 않습니다.

- 조건과 한계: 카메라와 팔을 같은 순간에 찍는 장치는 없습니다. 손바닥은 처음 본 자리를 고정해 쓰므로 도중에 움직이면 따라가지 않습니다.
- 꼬리 질문
  - **1초 전 정보로 움직이면 위험하지 않나요?** 조각은 대개 멈춰 있어 괜찮았습니다. 움직이는 손이 문제라서, 받는 손은 멈춰 있을 때만 건네기를 시작합니다.
- 근거: [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [hub.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/hw/hub.py), [grasp.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/grasp.yaml)

### Q53. 로그만 보고 실패 원인을 찾을 수 있나요?

**대부분 찾지만, 못 찾은 것도 있습니다.** 단계, 결과, 걸린 시간을 모두 파일로 남깁니다. 12/16에 왜 자꾸 멈췄는지도 이 기록으로 찾아 고쳤습니다.

- 조건과 한계: 집게를 닫지 않고 끝난 한 번은 이유가 기록에 없었습니다. 기록을 더 자세히 남겨야 합니다.
- 꼬리 질문
  - **영상도 남기나요?** 시험할 때 녹화 기능을 켜면 남깁니다. 평소에는 사건과 시간만 남깁니다.
- 근거: [eventlog.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/eventlog.py), [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md)

### Q54. 모델을 교체하면 코드를 수정해야 하나요?

**같은 형식의 모델이면 설정만 바꿉니다.** 모델 이름과 실행 장치는 설정 파일에서 읽습니다. 실제로 LLM과 음성 모델 후보를 이 방식으로 바꿔 가며 비교했습니다.

- 조건과 한계: 입력이나 출력 모양이 다른 모델은 변환 코드를 고쳐야 합니다.
- 꼬리 질문
  - **라즈베리 파이에서도 돌아가나요?** 옮길 수 있게 하드웨어와 추론 코드를 나눠 뒀습니다. 전체 앱을 옮긴 비교는 하지 않았습니다.
- 근거: [devices.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/devices.yaml), [backend.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/vision/backend.py), [AGENTS.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/AGENTS.md), [interfaces.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/interfaces.md)

### Q55. 다른 PC에서도 실행할 수 있나요?

**네, 다만 현장 준비가 필요합니다.** 다른 Windows 11 노트북에서 로봇 연결까지 확인했습니다. 모델 파일을 복사하고 카메라 위치를 맞춰야 합니다.

- 조건과 한계: 코드만 내려받아 바로 되지는 않습니다. 처음 설치한 노트북에서 조립 전체를 한 기록은 없습니다.
- 꼬리 질문
  - **설치에 얼마나 걸리나요?** 시간을 재지 않았습니다.
- 근거: [results-m1.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/m1/results-m1.md), [requirements.txt](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/requirements.txt), [devices.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/devices.yaml), [README.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/README.md)

### Q56. 자동화된 테스트가 있나요?

**네, 최종 코드에서 6,433개가 통과했습니다.** 코드를 합칠 때마다 자동으로 돌립니다. 로봇과 카메라는 가짜 장비로 바꿔, 실물 없이도 잘못된 변경을 잡아냅니다.

- 조건과 한계: 가짜 장비 시험이라 실물 성공률과는 다릅니다. 6개는 건너뛰었고, 2개는 실패가 예상된 항목입니다.
- 꼬리 질문
  - **시험이 많으면 실물도 잘 되나요?** 아닙니다. 12/16 실물에서는 시험이 통과한 코드로도 여러 판이 멈췄습니다. 그래서 실물 기록을 따로 남깁니다.
  - **예상 밖 통과 1개는 뭔가요?** 실패할 줄 알고 표시해 둔 시험이 통과한 것입니다. 실패는 아닙니다.
- 근거: GitHub Actions 50044882437, tests/

### Q57. 새 개발자가 얼마나 빨리 인수할 수 있나요?

**문서는 갖췄지만, 시간은 재지 않았습니다.** 구조, 데이터 형식, 설치 방법을 문서로 남겼습니다. 로봇이 없어도 가짜 장비 모드로 앱을 켜 볼 수 있습니다.

- 조건과 한계: 팀 밖의 개발자가 실제로 이어받아 본 적은 없습니다.
- 꼬리 질문
  - **문서가 코드와 맞나요?** 12/17에 완성본 코드와 대조해 구조 문서를 다시 썼습니다(PR #299).
- 근거: [README.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/README.md), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [interfaces.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/interfaces.md), [AGENTS.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/AGENTS.md)


## 실험과 성능

### Q58. 성공률 100%라는 주장, 표본은 몇 개인가요?

**216은 모의 시험이고, 실물은 21판 중 5판입니다.** 12/16 하루에 21판을 했고 5판에서 7조각을 모두 건넸습니다. 저녁에 설정을 바꾼 뒤에는 3판 연속 성공했습니다.

- 조건과 한계: 판마다 설정이 달라 하나의 성공률로 묶을 수 없습니다. 조립은 사람이 했고, 건네기만 센 결과입니다.
- 말할 때 주의: '성공률 100%'라고 하지 않는다. 팀 숫자표(PR #301)는 '저녁 3판 연속'으로 말하라고 정했다. 하루 전체를 물으면 21판 중 5판이라고 숨기지 않고 답한다.
- 꼬리 질문
  - **그럼 성공률은 24%인가요?** 설정이 다른 판을 묶은 값이라 성공률로 쓰지 않습니다. 다만 하루 전체로 5판이었다는 사실은 숨기지 않습니다.
  - **3판이면 충분한가요?** 충분하지 않습니다. 같은 설정으로 10판 이상 반복하는 것이 다음 할 일입니다.
  - **안전 기능을 꺼서 된 것 아닌가요?** 여러 가지를 한꺼번에 바꿨고 정지를 끈 것도 그중 하나입니다. Q81에서 이어집니다.
- 근거: [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md), [2026-12-11_235_cube-live-real.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_235_cube-live-real.md)

### Q59. 216회는 독립 실험인가요?

**아니요, 이어진 시험의 단계 수입니다.** 해답 12개를 3가지 조건에서 6단계씩 본 것입니다. 앞 단계의 결과가 다음으로 이어지므로 216번의 독립 시험이 아닙니다.

- 조건과 한계: 이미 맞게 읽은 상태에서 시작했습니다. 깊이가 많이 빠지고 흐린 어려운 조건에서는 12개 중 1개만 성공했습니다.
- 꼬리 질문
  - **그럼 독립 시험은 몇 번인가요?** 굳이 세면 해답과 조건의 조합 36개입니다. 그래도 모두 모의 시험입니다.
- 근거: [2026-12-11_235_cube-live-real.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_235_cube-live-real.md), [cube_live.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/vision/cube_live.py)

### Q60. 처리시간 60% 개선, 같은 조건인가요?

**네, 같은 녹화로 쟀습니다.** 녹화 하나(336장)를 처리하는 시간이 131초에서 48~57초로 줄었습니다. 정답 수는 11개 중 8개로 그대로였습니다.

- 조건과 한계: 일부는 다른 시험이 함께 돌던 때 잰 값입니다. 녹화 전체를 처리한 시간이며 화면 한 장의 지연이 아닙니다.
- 꼬리 질문
  - **정답 8/11은 낮지 않나요?** 낮습니다. 그래서 완성본은 판독 결과로 순서를 정하지 않고, 조각이 보였는지만 확인하는 데 씁니다.
- 근거: [2026-12-11_235_cube-live-real.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_235_cube-live-real.md)

### Q61. 실시간 인식의 기준은 몇 ms인가요?

**작업대를 한 번 읽는 데 약 1.1초입니다.** 모델 계산만은 GPU에서 6.2ms였습니다. 하지만 실제 앱에서 깊이와 칸까지 정리하면 중앙값 1.12초, 느릴 때 1.94초였습니다.

- 조건과 한계: 정해진 시간을 반드시 지키는 실시간 시스템은 아닙니다. 1초 주기로 계속 다시 보는 방식입니다.
- 꼬리 질문
  - **1초면 너무 느리지 않나요?** 조각은 멈춰 있어서 문제가 작았습니다. 손바닥은 초당 14번쯤 따로 봅니다.
- 근거: [2026-12-02_7_soma-detect.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-02_7_soma-detect.md), [2026-12-14_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-14_real-test.md)

### Q62. 안정적인 시스템이면 몇 시간 연속 구동했나요?

**몇 시간 연속으로 돌린 기록은 없습니다.** 12/16에 하루 동안 21판을 했지만 중간에 멈추고 설정도 바꿨습니다. 한 판은 길어야 6분 51초였습니다.

- 조건과 한계: 12/14 시험에서 메모리가 최대 96%까지 찼습니다. 오래 돌릴 때 가장 먼저 확인할 위험입니다.
- 꼬리 질문
  - **안정적이라고 말할 수 있나요?** 아직 말할 수 없습니다. 저녁 3판이 연속으로 끝까지 갔다는 것까지만 말합니다.
- 근거: [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md), [evaluation.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/plan/evaluation.md)

### Q63. 높은 정확도의 정의가 무엇인가요?

**무엇을 쟀는지마다 뜻이 다릅니다.** 조각을 찾는 점수, 말을 계획으로 바꾼 정답 수, 실물로 건넨 판 수를 따로 봅니다. 하나로 합쳐 말하지 않습니다.

- 조건과 한계: 한 점수가 높다고 다른 것도 잘된다는 뜻은 아닙니다.
- 꼬리 질문
  - **가장 중요한 숫자는 뭔가요?** 실물로 7조각을 끝까지 건넨 판 수입니다. 나머지는 부품 점수입니다.
- 근거: [2026-12-02_7_soma-detect.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-02_7_soma-detect.md), [2026-11-30_6_holdout3.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_6_holdout3.md), [2026-12-11_235_cube-live-real.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_235_cube-live-real.md), [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md)

### Q64. 실제로 인터넷을 차단해 검증했나요?

**끊고 한 판을 돌린 기록은 아직 없습니다.** 음성, LLM, 비전이 모두 노트북 안에서 돌아가도록 만들었습니다. 모델을 미리 받아 두면 인터넷이 필요 없는 구조입니다.

- 조건과 한계: 모델을 처음 받을 때는 인터넷이 필요합니다.
- 말할 때 주의: '완전 오프라인 검증'이라고 말하지 않는다.
- 꼬리 질문
  - **지금 끊어 봐도 되나요?** 발표 전에 미리 한 번 시험해 두고 답하는 것이 좋습니다. (발표 전 확인 필요)
- 근거: [README.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/README.md), [devices.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/devices.yaml), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md)

### Q65. 소마큐브 외 물체도 검증했나요?

**아니요, 소마큐브만 끝까지 시험했습니다.** 물건 목록과 칸은 설정 파일로 나눠 다른 물건을 넣을 자리는 있습니다. 하지만 실제로 바꿔서 시험하지는 않았습니다.

- 조건과 한계: 새 물건을 쓰려면 사진을 모아 다시 학습하고 집는 방법도 검증해야 합니다.
- 꼬리 질문
  - **그럼 범용이라고 할 수 있나요?** 범용을 목표로 나눈 구조까지입니다. 범용성이 증명됐다고 말하지 않습니다.
- 근거: [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [interfaces.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/interfaces.md), [README.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/README.md), [evaluation.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/plan/evaluation.md)

### Q66. 한 팔 대비 두 팔 생산성은 얼마나 향상됐나요?

**비교하지 않아 숫자로 말할 수 없습니다.** 두 팔로 7조각을 건네는 데 4분 9초에서 6분 51초가 걸렸습니다. 한 팔만 쓴 시간은 재지 않았습니다.

- 조건과 한계: 판마다 조각 배치가 달라 그래프의 세 판끼리도 바로 비교할 수 없습니다.
- 꼬리 질문
  - **두 팔이 오히려 느린 것 아닌가요?** 그럴 가능성을 없애려면 비교 시험이 필요합니다. 지금은 구조의 장점까지만 설명합니다.
- 근거: [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md)

### Q67. 사람 개입 없이 어디까지 자율 수행하나요?

**집어서 건네는 데까지입니다.** 다음 조각 정하기, 집기, 건네기를 로봇이 합니다. 쌓는 일과 잘못 놓인 조각을 고치는 일은 사람이 합니다.

- 조건과 한계: 12/16에는 사람이 조각 하나를 다시 놓아 준 판도 있습니다. 혼자 조립하는 로봇이 아닙니다.
- 꼬리 질문
  - **그럼 자율 로봇인가요?** 아닙니다. 사람 옆에서 다음 부품을 준비하는 조수입니다.
- 근거: [reader_plan.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/reader_plan.py), [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md)

### Q68. 실제 제조 현장에 적용하면 무엇을 먼저 고치나요?

**사람을 지키는 장치를 먼저 만듭니다.** 첫째는 사람이 다가오면 확실히 멈추는 별도 장치입니다. 둘째는 놓침 감지, 셋째는 반복 시험입니다.

- 조건과 한계: 지금은 개념 증명 단계입니다. 산업 규격 인증과 비용 효과는 다루지 않았습니다.
- 꼬리 질문
  - **예를 들면 어떤 장치인가요?** 안전 인증을 받은 라이트 커튼이나 영역 센서로 전원이나 속도를 제한하는 방법입니다. 아직 적용하지 않았습니다.
- 근거: [grasp.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/grasp.yaml), [2026-12-09_194_stop-path-compare.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-09_194_stop-path-compare.md), [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md), [evaluation.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/plan/evaluation.md)

### Q69. 소마큐브 프로젝트의 산업적 가치는요?

**작업자 옆에서 부품을 건네는 구조입니다.** 모양이 다른 부품을 알아보고, 끝까지 완성할 수 있는 다음 부품을 골라 건넵니다. 소마큐브는 이 구조를 시험한 예입니다.

- 조건과 한계: 실제 공장에서 시간이나 비용이 얼마나 줄어드는지는 검증하지 않았습니다.
- 꼬리 질문
  - **왜 실제 부품이 아니라 퍼즐인가요?** 모양이 서로 다르고, 순서가 여러 가지이며, 끝났는지 확인하기 쉬운 작은 문제이기 때문입니다.
- 근거: [README.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/README.md), [evaluation.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/plan/evaluation.md), [2026-12-11_235_cube-live-real.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_235_cube-live-real.md)

### Q70. 오픈소스를 연결한 것 이상의 기여가 있나요?

**네, 실제로 이어 붙이며 생긴 문제를 풀었습니다.** Whisper, Phi, YOLO는 공개 모델입니다. 그 사이의 규칙, 안전 검사, 판독기, 비상정지, 두 팔 흐름은 직접 만들었습니다.

- 조건과 한계: 모델 구조를 새로 만든 것은 아닙니다. 조각과 손바닥 찾기 모델은 우리 사진으로 학습했습니다.
- 꼬리 질문
  - **가장 어려웠던 문제는요?** 손목 카메라 두 대가 동시에 AI를 쓰면 40번 중 31번 오류가 났습니다. 요청을 나눠 0번으로 만들었습니다(Q76).
- 근거: [README.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/README.md), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [safety_gate.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/safety_gate.py), firmware/pico_estop

### Q71. 현재 가장 큰 실패는 무엇인가요?

**조각이 놓인 자세를 못 정해 기다립니다.** S1 칸은 측면 카메라에서 가려지고, A와 B는 누운 모양이 비슷합니다. 이때 자세를 못 정해 기다리는 일이 많았습니다.

- 조건과 한계: 칸 배치를 바꿔 줄였지만 근본적으로 고치지는 못했습니다. 배치마다 한 판씩만 시험했습니다.
- 꼬리 질문
  - **어떻게 고칠 건가요?** 측면 카메라 위치를 옮기거나, 가려지는 칸에는 구분하기 쉬운 조각을 두는 방법을 생각하고 있습니다.
- 근거: [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md), [grasp.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/grasp.yaml)

### Q72. 사람보다 느린데 실용성이 있나요?

**속도가 아니라 준비를 대신하는 것이 목표입니다.** 12/16에는 조각 하나에 평균 36~59초가 걸렸습니다. 사람보다 빠르다고 하지 않습니다.

- 조건과 한계: 사람 혼자 할 때와 시간을 비교하지 않았습니다. 놓쳐서 다시 집는 시간도 큰 병목입니다.
- 꼬리 질문
  - **그럼 어디에 쓸모가 있나요?** 손이 바쁜 작업자에게 다음 부품을 미리 찾아 건네는 상황입니다. 실제 효과는 앞으로 재야 합니다.
  - **더 빠르게 할 수 있나요?** 팔은 안전 때문에 저속입니다. 먼저 놓침을 줄이는 것이 효과가 큽니다.
- 근거: [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md), (판 시간 ÷ 7 계산)

### Q73. 음성 인식은 정확히 얼마나 잘 되나요?

**조용한 방에서 글자 오류율 9.6%였습니다.** 녹음 20문장 기준입니다. 글자까지 모두 맞은 것은 7개였습니다. 그래서 '명령 정확도 90%'라고 말하지 않습니다.

- 조건과 한계: 한 사람이 조용한 방에서 녹음한 결과입니다. 마이크로 바로 말한 11월 시험은 14.2%였습니다.
- 꼬리 질문
  - **뜻이 13개 중 9개면 낮지 않나요?** 네. 그래서 자주 틀리는 말을 고쳐 듣는 규칙과 되묻기를 넣었습니다.
  - **시끄러운 곳에서는요?** Q90에서 이어집니다.
- 근거: [results-m1.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/m1/results-m1.md), [2026-11-30_29_asr.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_29_asr.md), 2026-11-30_29_mic-check.md

### Q74. 손목 카메라를 개선한 정량적 근거가 있나요?

**네, 최대 오차가 27.24mm에서 2.67mm로 줄었습니다.** 손가락이 조각을 가려 모양이 나뉘던 문제를 고쳤습니다. 저장한 사진 130장으로 다시 계산했고, 평균은 1.45mm에서 0.70mm입니다.

- 조건과 한계: 사진으로 계산한 값이며 로봇이 실제로 집은 오차가 아닙니다. 손목 카메라는 첫 집기가 실패했을 때만 쓰는 보조입니다.
- 말할 때 주의: '실제로 2.7mm 정확도로 집는다'고 말하지 않는다.
- 꼬리 질문
  - **그럼 실물에서도 좋아졌나요?** 이것만 바꿔 비교한 실물 시험은 없습니다. 공용 설정에서는 손목 보조가 꺼져 있습니다.
- 근거: [295](https://github.com/Gansoolgo/Thursday/pull/295), [2026-12-15_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-15_real-test.md)

### Q75. 마커 인식이 불안정할 때 어떻게 개선했나요?

**마커를 키우고 찾는 설정을 바꿨습니다.** 작게 보이던 마커를 50mm에서 80mm로 키웠습니다. 설정도 바꾸자 측면 2번 마커가 40장 중 19장에서 40장으로 늘었습니다.

- 조건과 한계: 80mm 마커에서 설정만 바꿔 비교한 결과입니다. 크기를 키운 효과만 따로 재지는 않았습니다.
- 꼬리 질문
  - **마커가 안 보이면 어떻게 되나요?** 맞춰 둔 값을 그대로 쓰지만, 켤 때 틀어짐을 확인하지 못합니다. 그래서 잘 보이게 만드는 것이 중요합니다.
- 근거: [295](https://github.com/Gansoolgo/Thursday/pull/295), [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md)

### Q76. 두 팔이 동시에 AI 추론하면 오류가 발생하지 않나요?

**났었고, 요청을 나눠 0건으로 줄였습니다.** 두 팔이 같은 추론 요청을 함께 쓰면서 40번 중 31번 오류가 났습니다. 부를 때마다 따로 만들게 바꾸자 0번이 됐습니다.

- 조건과 한계: 이 조건 하나를 다시 만들어 본 결과입니다. 오래 돌려도 오류가 없다는 뜻은 아닙니다.
- 꼬리 질문
  - **왜 처음에는 몰랐나요?** 한 팔로 시험할 때는 겹치지 않아 드러나지 않았습니다. 두 팔을 같이 돌리면서 나왔습니다.
- 근거: [295](https://github.com/Gansoolgo/Thursday/pull/295), [backend.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/vision/backend.py)

### Q77. 최신 판독 최적화는 정확도를 희생했나요?

**속도 개선으로는 떨어지지 않았습니다.** 같은 녹화 9개의 처리 시간이 195초에서 59초로 줄었고 결과는 같았습니다. 반복되던 계산을 다시 쓰게 한 것입니다.

- 조건과 한계: 손이 있어도 계속 읽게 한 별도 변경에서는 75구간 중 정답이 62개에서 59개로 조금 줄었습니다.
- 꼬리 질문
  - **3개가 줄었는데 왜 받아들였나요?** 손이 있을 때 멈추던 문제를 없애는 이득이 더 크다고 봤습니다. 지금은 판독 결과로 순서를 정하지도 않습니다.
- 근거: [295](https://github.com/Gansoolgo/Thursday/pull/295), [cube_live.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/vision/cube_live.py), [cube_reader.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/vision/cube_reader.py)


## 추가 질문

### Q78. 다음 조각을 무작위로 고르면 AI는 무엇을 하나요?

**보고 듣는 일을 AI가, 순서는 계산이 맡습니다.** 어느 것을 골라도 끝까지 완성되는 후보만 남기고 그중에서 뽑습니다. AI는 조각과 손을 알아보고 사람의 말을 이해합니다.

- 조건과 한계: 순서를 더 똑똑하게 정하는 것(가까운 조각부터 등)은 아직 하지 않습니다.
- 꼬리 질문
  - **왜 무작위인가요?** 완성이 보장되는 후보끼리는 차이가 작아 단순하게 했습니다. 먼 조각을 고를 수 있다는 점은 개선할 부분입니다.
- 근거: [reader_plan.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/reader_plan.py), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md)

### Q79. 규칙이 대부분 처리하면 LLM은 장식 아닌가요?

**자주 쓰이지는 않지만, 규칙의 빈틈을 메웁니다.** 앱 시험 254문장 중 42문장에서 LLM을 썼습니다. 처음 보는 40문장에서는 정답을 22개에서 26개로 늘렸습니다.

- 조건과 한계: 정형 명령만 쓴다면 규칙으로 충분합니다. LLM의 효과가 크다고 말하기에는 표본이 작습니다.
- 꼬리 질문
  - **왜 LLM을 앞에 두지 않나요?** 느리고(최대 16.5초) 틀릴 수 있습니다. 확실한 말은 규칙이, 애매한 말만 LLM이 맡는 것이 빠르고 안전합니다.
  - **실제로 실행된 LLM 계획이 있나요?** 12/14 실물 시험에서 LLM 계획이 1번 있었고 6.3초가 걸렸습니다.
- 근거: [2026-12-11_29_phi-lora.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_29_phi-lora.md), [2026-11-30_29_asr.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_29_asr.md)

### Q80. 추가 학습한 Phi가 더 좋은데 왜 앱에 넣지 않았나요?

**모델 점수는 올랐지만 앱 결과는 거의 같았습니다.** 규칙이 못 알아듣는 말 111개에서 정답이 6개에서 78개로 늘었습니다. 하지만 앱 전체 시험에서는 이득이 거의 없었습니다.

- 조건과 한계: 하면 안 되는데 실행하려 한 계획은 5개에서 14개로 늘었습니다. 앱의 위험한 말 60개 시험에서는 실행이 0이었습니다.
- 말할 때 주의: '앱이 더 잘 알아듣게 됐다'고 말하지 않는다.
- 꼬리 질문
  - **왜 앱에서는 차이가 없나요?** 앱은 규칙이 먼저 처리하고, 확인할 수 없는 LLM 계획은 되묻습니다. 그래서 좋아진 답이 실행까지 이어지지 않았습니다.
  - **그럼 학습은 헛일이었나요?** LLM을 어디서 고쳐야 효과가 나는지 알게 됐습니다. 다음은 앱의 되묻기 흐름과 실제 마이크 시험입니다.
  - **정답지는 누가 만들었나요?** 규칙이 낸 답을 바탕으로 만들고 손봤습니다. 정답지 오류도 일부 있었다고 기록했습니다.
- 근거: [2026-12-11_29_phi-lora.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_29_phi-lora.md)

### Q81. 안전 기능을 꺼서 성공한 것 아닌가요?

**그 영향도 있습니다. 따로 나눠 재지 못했습니다.** 정지를 끈 것, 첫 집기에서 손목 확인을 뺀 것, 손가락 여유를 늘린 것을 한꺼번에 바꿨습니다. 무엇이 효과였는지는 모릅니다.

- 조건과 한계: 대신 비상정지는 노트북과 별개인 Pico 버튼이 맡고, 담당자가 지켜보는 조건에서만 돌립니다.
- 꼬리 질문
  - **다시 켤 수 있나요?** 설정 파일 한 줄이면 됩니다. 켜면 더 자주 멈춥니다.
  - **제품이라면요?** 이 선택을 하지 않습니다. 인증된 안전 센서를 넣은 뒤에 멈춤을 줄입니다.
- 근거: [grasp.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/grasp.yaml), [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md)

### Q82. 건네는 도중 손을 빼면 어떻게 되나요?

**처음 본 손 자리에서 그대로 집게를 엽니다.** 건네기 시작할 때 본 손바닥 자리로 가서 놓습니다. 도중에 손을 빼면 조각이 작업대에 떨어질 수 있습니다.

- 조건과 한계: 팔이 카메라를 가려 손이 안 보이면 자꾸 멈추던 문제를 피한 선택입니다. 12/17에 넣었고 실물 기록은 없습니다.
- 꼬리 질문
  - **손을 움직이면 부딪히지 않나요?** 팔은 손을 따라가지 않으므로 사용자가 손을 멈추고 있어야 합니다. 시연 전에 안내합니다.
- 근거: [grasp.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/grasp.yaml), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [assembly.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/assembly.py)

### Q83. 21판 중 5판이면 실패한 시스템 아닌가요?

**낮에는 자주 멈췄고, 원인을 찾아 고쳤습니다.** 앞의 17판은 2판만 끝까지 갔습니다. 기록에서 자동 정지가 주된 원인임을 찾아 바꾼 뒤 3판 연속 끝까지 갔습니다.

- 조건과 한계: 3판은 안정적이라고 말하기에 부족합니다. 같은 설정으로 더 많이 반복해야 합니다.
- 꼬리 질문
  - **개발 중 시험과 평가 시험을 나눴나요?** 나누지 못했습니다. 고치면서 시험한 기록입니다. 그래서 성공률이라고 부르지 않습니다.
- 근거: [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md)

### Q84. 사람이 조각을 잘못 놓으면 알아채나요?

**아니요, 점선대로 놓았다고 보고 진행합니다.** 화면은 계획한 자리에 놓인 것으로 표시합니다. 카메라 판독은 그 조각이 큐브에 보이는지만 확인합니다.

- 조건과 한계: 판독이 틀릴 때 화면이 흔들리던 문제를 피한 선택입니다. 잘못 놓으면 사람이 점선을 보고 고쳐야 합니다.
- 꼬리 질문
  - **그럼 '완성'은 어떻게 아나요?** 7조각을 모두 건네고 쥔 조각이 없으면 끝난 것으로 봅니다. 맞게 쌓였는지는 사람이 봅니다.
  - **예전에는 확인했나요?** 12/11에는 판독 결과를 썼는데, 조각을 뺐다가 다시 놓으면 읽지 못했습니다(2번 중 0번).
- 근거: [reader_plan.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/reader_plan.py), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [2026-12-11_235_cube-live-real.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_235_cube-live-real.md)

### Q85. 왜 로봇을 학습시키지 않고 계산으로 움직이나요?

**이유를 설명하고 막을 수 있는 방식을 골랐습니다.** 계산 방식은 어디로 갈지 미리 알 수 있어 움직이기 전에 검사할 수 있습니다. 시연 데이터를 많이 모을 필요도 없습니다.

- 조건과 한계: 모방학습과 성능을 비교하지는 않았습니다. 이번에는 하지 않기로 팀에서 정했습니다.
- 말할 때 주의: 팀 결정 문서(D-07)에는 이유가 '(확인 필요)'로 남아 있다. 발표 전에 팀과 이유를 맞춘다.
- 꼬리 질문
  - **앞으로는요?** 모양이 바뀌는 물건처럼 계산으로 어려운 동작에는 학습을 더하고, 안전 검사는 그대로 둘 수 있습니다.
- 근거: [decisions.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/plan/decisions.md), [motion.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/motion.py), [analytic_ik.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/analytic_ik.py)

### Q86. 코드를 AI가 써 준 것 아닌가요?

**AI 도구를 썼고, 판단과 실물 시험은 우리가 했습니다.** Claude와 Codex로 코드를 쓰고 서로 검토했습니다. 무엇을 만들지, 합칠지, 실물에서 맞는지는 사람이 정하고 확인했습니다.

- 조건과 한계: AI가 쓴 커밋에는 공동 작성 표시를 남겼습니다. 로봇을 움직이는 명령은 사람만 실행하도록 정했습니다.
- 꼬리 질문
  - **그럼 본인이 설명할 수 있나요?** 맡은 부분의 흐름과 이유를 직접 설명할 수 있어야 합니다. 예: 규칙을 먼저 쓰는 이유, 안전 검사가 보는 항목.
  - **AI가 틀린 적은요?** 가짜 장비 시험은 통과했지만 실물에서 멈춘 경우가 여러 번 있었습니다. 실물 기록으로 고쳤습니다.
- 근거: [AGENTS.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/AGENTS.md), [CONTRIBUTING.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/CONTRIBUTING.md)

### Q87. 본인은 무엇을 맡았나요?

**저는 음성과 LLM, 안전 검사를 맡았습니다.** 말을 계획으로 바꾸는 부분, 잘못된 계획을 막는 안전 검사, 대화 흐름을 만들었습니다. Phi 추가 학습과 큐브 판독 일부도 했습니다.

- 조건과 한계: 김효신 기준으로 쓴 답입니다. 다른 팀원은 자기 역할로 바꿔 답합니다.
- 말할 때 주의: 본인이 실제로 한 일로 고쳐 말한다.
- 꼬리 질문
  - **가장 어려웠던 점은요?** LLM을 잘 쓰는 것보다 언제 쓰지 않을지 정하는 것이었습니다. 규칙을 먼저 두고 위험 실행을 줄였습니다.
  - **다시 한다면요?** 실제 마이크와 실물 시험을 더 일찍 시작하겠습니다.
- 근거: [README.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/README.md), [157](https://github.com/Gansoolgo/Thursday/pull/157), [173](https://github.com/Gansoolgo/Thursday/pull/173), [174](https://github.com/Gansoolgo/Thursday/pull/174), [271](https://github.com/Gansoolgo/Thursday/pull/271)

### Q88. 완성본을 실물로 검증했나요?

**일부만 확인했고, 정리된 기록은 아직 없습니다.** 숫자로 말하는 실물 결과는 모두 12/16까지의 것입니다. 12/17 완성본은 자동 시험 6,433개를 통과했습니다.

- 조건과 한계: 완성본에서 새로 바뀐 동작은 12/16의 3판 연속 성공에 들어 있지 않습니다.
- 말할 때 주의: 12/17 실물 시험을 했다면 결과를 기록한 뒤 이 답을 고친다.
- 꼬리 질문
  - **그럼 시연은 어느 버전인가요?** 발표 전에 정하고 답해야 합니다. (확인 필요)
  - **12/16 결과를 완성본 결과라고 해도 되나요?** 안 됩니다. 그 뒤에 조각 고르기와 건네기 방식이 바뀌었습니다.
- 근거: [297](https://github.com/Gansoolgo/Thursday/pull/297), [status.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/status.md), [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md)

### Q89. 시연 중에 실패하면 어떻게 하나요?

**멈추고, 이유를 말하고, 이어 갑니다.** 위험하면 Pico 버튼으로 바로 멈춥니다. 못 집은 조각은 뒤로 미루고 다른 조각부터 건네도록 만들었습니다.

- 조건과 한계: 한 조각에서 막혀도 전체를 멈추지 않는 것이 설계 목표입니다.
- 말할 때 주의: 백업 영상 여부를 팀과 정하고 답을 고친다.
- 꼬리 질문
  - **백업 영상이 있나요?** 팀에서 준비 여부를 정해야 합니다. 현황 문서에 아직 '정할 것'으로 남아 있습니다. (발표 전 확인 필요)
- 근거: [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [status.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/status.md)

### Q90. 시끄러운 곳이나 여러 사람이 있어도 알아듣나요?

**아직 검증하지 못했습니다.** 시험은 한 사람이 조용한 방에서 했습니다. 호출어 'Thursday'로 시작하는 말만 받고, 글자로 입력하는 길도 남겨 뒀습니다.

- 조건과 한계: 같은 모델도 조건에 따라 글자 오류율이 9.6%에서 37.3%까지 달랐습니다.
- 꼬리 질문
  - **왜 37.3%나 나왔나요?** 녹음 조건이 달랐습니다. 마이크가 원인인지는 확인하지 못했습니다.
  - **'멈춰'도 못 들으면요?** 말에만 의존하지 않습니다. Pico 버튼과 화면 정지 버튼이 있습니다.
- 근거: [2026-11-30_29_asr.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_29_asr.md), 2026-11-30_29_mic-check.md

### Q91. 음성과 영상은 어디에 저장되나요?

**노트북 밖으로 보내지 않습니다.** AI가 노트북 안에서 돌아 음성과 영상을 인터넷으로 보내지 않습니다. 목소리 원본은 저장하지 않습니다.

- 조건과 한계: 알아들은 글자와 작업 사건은 노트북 기록 파일에 남습니다. 손목 보조를 켜면 손목 사진도 남습니다.
- 꼬리 질문
  - **기록을 지우는 기능이 있나요?** 자동으로 지우는 기능은 확인하지 못했습니다. 제품으로 쓰려면 보관 기간을 정해야 합니다.
- 근거: [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [eventlog.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/eventlog.py), [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md)
