# 발표 예상 질문과 답변 92개

**12/18 질의응답 때 볼 자료다.** 답은 12/17 main(dd4b7b3)과 PR #298~#301의 기록에 맞췄다.

- 화면용: [qa.pptx](qa.pptx) (111장). 표와 그래프는 여기에만 있다. 질문 찾기 장에서 질문을 누르면 그 장으로 간다.
- 모르는 말은 맨 아래 [단어집](#단어집)에 있다. 개발할 때 쓰는 말은 [팀 용어집](../guide/glossary.md)을 본다.
- 답은 실제로 말하는 말투로 썼다. 그대로 읽어도 된다.
- 답하는 순서: 바로 답 → 근거 하나 → 한계 하나.
- 먼저 연습할 질문: Q87, Q11, Q79, Q80, Q12, Q58, Q81, Q44, Q45, Q92, Q71, Q88.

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

**정답은 비슷했고요, 더 빠른 Phi를 골랐어요.** 위험 실행, 정답 수, 속도 순서로 봤어요. 처음 보는 40문장에서 정답은 한 개 차이였고, 가장 느릴 때도 Phi가 더 빨랐거든요.

- 조건과 한계: 두 모델 다 목표(정답 90%, 5초 이내, 위험 실행 0)에는 못 미쳤어요. 그래서 그 뒤에 규칙을 보강했어요.
- 꼬리 질문
  - **한 문장 차이면 우연 아닌가요?** 맞아요. 그래서 정답률로 Phi가 낫다고는 안 해요. 정확도가 비슷하니까 속도를 보고 고른 거예요.
- 근거: [results-m1.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/m1/results-m1.md), [2026-11-30_6_holdout3.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_6_holdout3.md)

### Q02. 더 작은 모델로도 충분하지 않나요?

**더 작은 모델은 위험한 실행이 많아서 뺐어요.** 규칙이랑 같이 쓰면 1.7B도 54개로 비슷했어요. 그런데 모델만 쓰면 60개 중 16개만 맞고, 위험 실행이 10건이나 나왔어요.

- 조건과 한계: 60문장 중 52문장은 규칙이 처리해서 모델 차이가 작게 보여요. 개발할 때 본 문장도 들어 있고요.
- 말할 때 주의: '작은 모델로는 안 된다'고 말하지 않는다. 섞어 쓰면 54개로 비슷했다.
- 꼬리 질문
  - **그래프 차이가 거의 없는데요?** 규칙이 52문장을 먼저 처리해서 그래요. 그래서 모델만 따로 쓴 결과도 같이 보고 정했어요.
- 근거: [results-m1.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/m1/results-m1.md), [2026-11-30_6_conclusions-summary.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_6_conclusions-summary.md)

### Q03. 같은 말을 하면 AI 답도 항상 같나요? (Temperature 0)

**아니요, 판단은 같은데 문장은 조금 달라져요.** 무작위로 뽑는 기능은 껐어요. 40문장을 3번씩 돌려 보니 채점 결과는 다 같았는데, 몇 문장은 글자가 조금 달랐어요.

- 조건과 한계: 똑같은 답이 나온다고 보장은 못 해요. 그래서 나올 때마다 다시 검사해요. 글자가 왜 달라지는지는 못 밝혔어요.
- 꼬리 질문
  - **그럼 로봇 동작도 매번 달라지나요?** 모델이 낸 답은 실행하기 전에 안전 검사를 꼭 거쳐요. 시험한 40문장에서는 3번 다 판단이 같았고요.
- 근거: [backend.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/vision/backend.py), [2026-11-30_6_holdout3.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_6_holdout3.md)

### Q04. 프롬프트만으로 JSON을 강제하나요?

**아니요, 형식을 강제하고 한 번 더 검사해요.** 모델이 정해진 JSON 틀 안에서만 쓰도록 OpenVINO 기능으로 막아 뒀어요. 나온 다음에도 형식을 한 번 더 봐요.

- 조건과 한계: 형식이 맞다고 내용까지 맞는 건 아니에요. 내용은 그다음에 안전 검사가 따로 봐요.
- 꼬리 질문
  - **형식 검사에서 틀리면요?** 실행하지 않고 되묻거나 거절해요. 모델이 낸 답이 바로 모터로 가는 길은 없어요.
- 근거: [backend.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/vision/backend.py), [planner.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/planner.py), [interfaces.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/interfaces.md)

### Q05. JSON 형식은 맞지만 내용이 틀리면요?

**실행하기 전에 안전 검사가 막아요.** 물건이 있는지, 칸이 비었는지, 팔이 닿는지를 봐요. 움직이기 직전에 지금 작업대 상태로 한 번 더 확인하고요.

- 조건과 한계: 검사 규칙도 틀릴 수 있어요. 11/30 시험에서는 위험한 문장 16개 중 2개를 잘못 통과시켜서 고쳤어요.
- 꼬리 질문
  - **고친 뒤에는 0건인가요?** 같은 40문장으로 다시 재 보니 2건이 0건이 됐어요. 다만 이미 본 문장이라서, 새 문장으로 다시 재 봐야 해요.
  - **LLM이 이 규칙을 바꿀 수 있나요?** 아니요, 못 바꿔요. LLM은 계획만 내고, 규칙은 설정 파일과 코드에 따로 있어요.
- 근거: [safety_gate.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/safety_gate.py), [interfaces.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/interfaces.md), [2026-11-30_29_asr.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_29_asr.md)

### Q06. 8초 제한(Timeout)의 근거는 무엇인가요?

**예전 버전에서 AI 추천을 기다리던 시간이에요.** 완성본은 조립하면서 AI 답을 기다리지 않아요. 다음 조각은 해답 계산으로 바로 정하거든요. 8초는 AI한테 추천을 맡기던 때 정한 거예요.

- 조건과 한계: 8초가 가장 좋은 값인지는 시험 안 해 봤어요. 예열한 모델이 4.8초쯤에 답해서 여유를 둔 거예요.
- 꼬리 질문
  - **왜 AI 추천을 뺐나요?** 해답 계산만으로도 완성되는 조각을 바로 고를 수 있거든요. 5초 가까이 기다릴 이유가 없었어요.
  - **말을 이해하는 쪽도 8초인가요?** 아니에요. 그쪽은 시간 제한이 없고 답 길이만 제한해요. 그동안에도 '멈춰'는 듣고 있고요.
- 근거: [2026-12-11_235_cube-live-real.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_235_cube-live-real.md), [cube_advisor.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/cube_advisor.py), [reader_plan.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/reader_plan.py)

### Q07. 제한 시간이 지나면 추론도 종료되나요?

**아니요, 기다리는 것만 그만둬요.** 억지로 끊지는 않고 뒤에서 끝나게 둬요. 그동안에도 '멈춰'는 들어요. 정지나 새 말이 들어오면 늦게 나온 계획은 버리고요.

- 조건과 한계: 끝날 때까지는 GPU를 써요. 말을 계획으로 바꾸는 AI는 시간 제한이 없고, 답 길이만 제한해요.
- 꼬리 질문
  - **강제 종료는 왜 안 했나요?** 계산 중인 걸 억지로 끊으면 GPU가 꼬일 수 있어요. 결과를 안 쓰는 쪽이 더 단순하고 안전해요.
- 근거: [brain.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/brain.py), [backend.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/vision/backend.py), [cube_advisor.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/cube_advisor.py)

### Q08. 제한 시간이 지난 뒤 온 AI 답은 어떻게 처리하나요?

**늦게 온 답은 실행하지 않고 버려요.** 계획하는 동안 새 말이나 정지가 들어오면 그 계획은 버려요. 조립할 때 다음 조각은 AI랑 상관없이 해답 계산으로 정하고요.

- 조건과 한계: 코드와 모의 시험으로 확인했어요. 실물에서 늦은 답만 따로 만들어 보지는 않았어요.
- 꼬리 질문
  - **늦은 답이 실행되면 어떤 일이 생기나요?** 이미 옮긴 조각을 또 집으러 갈 수 있어요. 그래서 버리고, 실행 직전 상태도 다시 봐요.
- 근거: [brain.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/brain.py), [assembly.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/assembly.py), [reader_plan.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/reader_plan.py)

### Q09. 여러 명령이 동시에 들어오면요?

**정지가 먼저고, 나머지는 팔별로 나눠요.** '멈춰'는 제일 먼저 처리해요. 나머지 명령은 쓰는 팔이 안 겹칠 때만 같이 실행하고요.

- 조건과 한계: 한 사람이 쓰는 시스템이에요. 여러 명이 한꺼번에 말하거나 명령이 계속 쌓이는 상황은 시험 안 해 봤어요.
- 꼬리 질문
  - **여러 명이 동시에 말하면요?** 누가 말하는지는 구분 못 해요. 호출어 'Thursday'로 부른 말만 받아요.
- 근거: [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [brain.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/brain.py), [hub.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/hw/hub.py)

### Q10. LLM을 제거한 시스템과 비교했나요?

**네, 규칙만 쓰면 22개, Phi를 더하면 26개였어요.** 처음 보는 40문장에서 잰 거예요. 그 뒤에 규칙을 보강했더니 규칙만으로 34개까지 올라서, LLM이 맡는 몫은 그만큼 줄었어요.

- 조건과 한계: 34개는 이미 본 문장으로 다시 잰 값이에요. 처음 보는 문장에서 LLM이 더 맞힌 건 40개 중 4개예요.
- 말할 때 주의: 'LLM 덕분에 크게 좋아졌다'고 말하지 않는다.
- 꼬리 질문
  - **4개면 LLM이 없어도 되지 않나요?** 정해진 명령만 받는다면 맞아요. LLM은 규칙에 없는 말을 받아 주는 보조예요. (Q79로 이어짐)
- 근거: [2026-11-30_29_asr.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_29_asr.md), [2026-11-30_6_holdout3.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_6_holdout3.md)

### Q11. LLM이 꼭 필요한 기능은 무엇인가요?

**규칙이 못 알아들은 말을 이해할 때 써요.** 조립 계산에는 LLM이 필요 없고, 실제로 쓰지도 않아요. 규칙이 못 알아들은 말을 풀거나, 자유로운 질문에 답할 때만 써요.

- 조건과 한계: 자주 쓰는 명령은 규칙이 처리해요. 앱 시험 254문장 중에 LLM을 부른 건 42문장(약 17%)이었어요.
- 꼬리 질문
  - **예를 들면요?** 'T 조각을 S2에 두고 나서 작업대 전체를 정리해 줘'처럼 두 가지 일을 한꺼번에 시키는 말이에요.
  - **그럼 생성형 AI 프로젝트가 맞나요?** 네, 맞아요. 다만 AI를 어디에 쓰고 어디에 안 쓸지 나눈 게 저희 설계의 핵심이에요.
- 근거: [planner.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/planner.py), [brain.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/brain.py), [reader_plan.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/reader_plan.py), [2026-12-11_29_phi-lora.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_29_phi-lora.md)

### Q12. 잘못된 LLM 계획을 실제 차단한 사례는요?

**네, 모의 시험에서 실행 전에 막았어요.** '가위 가져다줘'라고 했는데 모델이 드라이버를 건네려고 했어요. 실행 전 확인에서 되묻기로 바뀌어서 움직이지 않았고요.

- 조건과 한계: 이때 모델은 후보였던 Qwen3-1.7B예요. 전부 모의 시험이고, 실물에서 막은 기록은 아직 없어요.
- 말할 때 주의: 시험한 모델이 지금 쓰는 Phi가 아니라는 점을 먼저 밝힌다.
- 꼬리 질문
  - **지금 쓰는 Phi의 사례는요?** '옆 사람한테 건네줘'에 A 조각을 건네려던 계획을 되묻기로 바꾼 적이 있어요. 다만 개인 시험이라 문서로 정리하지는 않았어요.
  - **막지 못한 적은요?** 있어요. 11/30 시험에서 규칙이 2건을 잘못 통과시켰어요. 고친 뒤에는 같은 문장에서 0건이 됐고요.
- 근거: [2026-11-30_6_conclusions-summary.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_6_conclusions-summary.md), [2026-12-11_29_phi-lora.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_29_phi-lora.md)

## 인텔 노트북

### Q13. OpenVINO 미사용과 성능 비교했나요?

**OpenVINO는 썼고요, 안 쓴 경우랑은 비교 못 했어요.** AI 모델을 OpenVINO로 돌려요. 같은 조각 찾기 모델을 장치만 바꿔 보니 CPU는 22.8ms, GPU는 6.2ms였어요.

- 조건과 한계: 모델 계산만 100번 잰 중앙값이에요. 사진을 준비하고 결과를 정리하는 시간은 빠져 있어요.
- 말할 때 주의: 'OpenVINO로 3.7배 빨라졌다'고 말하지 않는다. 장치가 다른 것이다.
- 꼬리 질문
  - **그럼 OpenVINO의 효과는 모르는 것 아닌가요?** 네, 그래서 몇 배 빨라졌다고는 말하지 않아요. 코드 하나로 세 장치를 바꿔 쓰려고 고른 거예요.
- 근거: [2026-12-02_7_soma-detect.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-02_7_soma-detect.md), [devices.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/devices.yaml)

### Q14. CPU·GPU·NPU 중 실제 장치는요?

**LLM과 음성은 GPU, 나머지는 CPU에서 돌아요.** 팀 공용 설정이 그래요. 조각 찾기는 장치를 바꿀 수 있어서, 12/14 실물 시험 때는 NPU로 돌려서 7조각을 다 건넸어요.

- 조건과 한계: NPU 설정은 시험한 노트북에만 있고 공용 설정에는 없어요. 그때 NPU는 중앙값이 31.8ms였어요.
- 말할 때 주의: 발표 노트북의 devices.yaml 실제 값을 발표 전에 확인한다.
- 꼬리 질문
  - **오늘 시연 노트북은요?** 발표 전에 devices.yaml을 확인하고 실제 값을 말한다. (발표 직전 확인 필요)
- 근거: [devices.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/devices.yaml), [2026-12-14_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-14_real-test.md)

### Q15. 양자화 정밀도는 무엇인가요?

**LLM은 INT4, 음성은 INT8을 써요.** 숫자를 작게 줄여서 메모리를 아낀 모델이에요. 조각이랑 손바닥을 찾는 모델은 원래 작아서 줄이지 않고 FP32로 써요.

- 조건과 한계: 줄이기 전과 후의 정확도는 음성 모델 일부만 재 봤고, LLM은 안 재 봤어요.
- 꼬리 질문
  - **LLM을 INT4로 줄인 이유는요?** 16GB 메모리에 음성, 비전이랑 같이 올려야 했거든요. 다 같이 쓰면 메모리가 최대 96%까지 차요.
- 근거: [devices.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/devices.yaml), [2026-12-09_38_hand3-palm-seg.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-09_38_hand3-palm-seg.md), models/soma_seg

### Q16. 양자화 정확도 손실도 측정했나요?

**음성 일부만 쟀고요, LLM은 못 쟀어요.** 같은 small 음성 모델에서 INT8이 19.2%, FP16이 20.2%로 별 차이가 없었어요. LLM은 INT4만 시험했고요.

- 조건과 한계: turbo의 9.6%는 아예 다른 모델이라, 숫자를 줄인 효과로 볼 수 없어요. 녹음 20개로 잰 거예요.
- 꼬리 질문
  - **INT8이 오히려 더 좋은데요?** 녹음 20개에서 나온 작은 차이라 좋아졌다고는 말 못 해요. 크게 손해는 없었다는 정도예요.
- 근거: [results-m1.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/m1/results-m1.md), [devices.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/devices.yaml)

### Q17. 동시 실행 시 메모리는 얼마나 쓰나요?

**노트북 메모리가 최대 96%까지 찼어요.** 12/14에 실물로 조립할 때 평균 14.8GB(89%), 최대 16.0GB(96%)였어요. 16GB 노트북에는 빠듯해서 위험하다고 보고 있어요.

- 조건과 한계: 앱이랑 조립을 같이 돌린 7분쯤의 기록이에요. 프로그램별로 나눠 재거나 몇 시간씩 재 보지는 않았어요.
- 꼬리 질문
  - **메모리가 다 차면요?** 느려지거나 꺼질 수 있어요. 그래도 Pico 비상정지는 노트북이랑 따로 움직여요.
  - **줄일 방법은요?** LLM을 필요할 때만 올리거나 32GB 노트북을 쓰면 돼요. 아직 적용은 안 했어요.
- 근거: [2026-12-14_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-14_real-test.md)

### Q18. NPU를 사용하지 않았다면 이유는요?

**LLM과 음성은 NPU에서 느리거나 답이 깨졌어요.** 그래서 LLM이랑 음성은 GPU로 정했어요. 조각 찾기는 NPU로 실물 조립까지 해 봤고, 공용 기본값만 CPU예요.

- 조건과 한계: 이 노트북이랑 그때 쓴 모델 파일에서 본 결과예요. NPU 자체의 한계라고는 말 못 해요.
- 꼬리 질문
  - **AI PC인데 NPU를 안 쓰면 의미가 있나요?** 조각 찾기는 NPU로 실물까지 돌려 봤어요. GPU는 LLM이랑 음성에 내주고, 작은 모델을 NPU로 옮기는 게 다음에 할 일이에요.
- 근거: [2026-11-30_6_conclusions-summary.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_6_conclusions-summary.md), [2026-11-30_29_asr.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_29_asr.md), [2026-12-02_7_soma-detect.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-02_7_soma-detect.md)

### Q19. 처음 켤 때와 그 뒤의 속도를 나눠 쟀나요?

**네, 켜는 시간이랑 답하는 시간을 따로 쟀어요.** Phi를 올리는 데 11.44초, 예열하는 데 6.09초 걸렸어요. 준비가 끝나면 답은 보통 4.61초쯤 걸리고요.

- 조건과 한계: 11/30에 잰 값이에요. 실제로 느끼는 시간은 여기에 음성 인식이랑 로봇 움직임까지 더해져요.
- 꼬리 질문
  - **처음 쓰는 사람은 20초 넘게 기다리나요?** 앱을 켤 때 미리 올려서 예열해 둬요. 시연 전에 켜 두면 안 기다려도 돼요.
- 근거: [2026-11-30_6_holdout3.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_6_holdout3.md), [runtime.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/ui/v2/runtime.py)

### Q20. 평균 외 최대 지연도 측정했나요?

**네, AI 계획은 길면 16.5초까지 걸렸어요.** 11/30 시험에서는 최대 7.78초였어요. 작업대 정보까지 넣은 12/10 앱 시험에서는 5~16.5초였고요. 자주 쓰는 명령은 규칙이 바로 처리해요.

- 조건과 한계: 시험마다 입력 길이가 달라서 바로 비교는 안 돼요. 말이 끝나고 팔이 움직일 때까지는 따로 못 쟀어요.
- 꼬리 질문
  - **16초면 쓸 수 없지 않나요?** 그래서 자주 쓰는 명령은 규칙이 처리해요. 조립할 때 다음 조각을 고르는 데도 LLM을 안 쓰고요.
- 근거: [2026-11-30_6_holdout3.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_6_holdout3.md), [2026-12-11_29_phi-lora.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_29_phi-lora.md), [2026-12-08_answer-questions.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-08_answer-questions.md)

### Q21. 장시간 부하와 발열은 검증했나요?

**46분은 재 봤는데, 몇 시간은 못 해 봤어요.** 12/14 실물 시험 때 46분을 쟀어요. 노트북이 제일 뜨거울 때 84.1°C였고, 열 때문에 느려지지는 않았어요.

- 조건과 한계: 같은 날 저녁 조립 때는 87.1°C까지 올라갔어요. 쉬지 않고 몇 시간을 돌려 본 적은 없어요.
- 꼬리 질문
  - **몇 시간 돌리면 어떻게 될 것 같나요?** 메모리가 제일 걱정돼요. 조립할 때 최대 96%까지 찼거든요.
- 근거: [2026-12-14_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-14_real-test.md), [2026-12-15_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-15_real-test.md)

### Q22. 왜 Intel AI PC를 선택했나요?

**노트북 한 대로 다 돌리고 싶어서 골랐어요.** 음성, LLM, 비전, 로봇 제어를 인터넷 없이 한 대에서 돌리는 게 목표였어요. OpenVINO를 쓰면 CPU, GPU, NPU에 일을 나눠 줄 수 있거든요.

- 조건과 한계: 다른 회사 장치보다 빠른지는 비교 안 해 봤어요.
- 꼬리 질문
  - **Jetson이 더 낫지 않나요?** 비교를 안 해 봐서 뭐가 낫다고는 말 못 해요. 화면, 음성, 제어까지 노트북 한 대로 끝낼 수 있어서 골랐어요.
- 근거: [results-m1.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/m1/results-m1.md), [2026-12-02_7_soma-detect.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-02_7_soma-detect.md), [devices.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/devices.yaml), [README.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/README.md)

## 카메라와 인식

### Q23. RGB-D 카메라 깊이 오차는 얼마인가요?

**실제 거리랑은 못 비교했고, 간섭은 없었어요.** 카메라 두 대를 같이 켜도 깊이 값은 평균 0.02mm 이하로만 달랐어요. 다만 실제 거리랑 얼마나 다른지는 못 쟀어요.

- 조건과 한계: 색이나 반사 때문에 깊이가 얼마나 틀어지는지도 이 시험으로는 알 수 없어요.
- 꼬리 질문
  - **그럼 높이를 어떻게 믿나요?** 높이만 믿지 않고 색이랑 모양을 같이 봐요. 위치 오차는 마커로 따로 쟀고요. (Q25)
- 근거: [results-m1.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/m1/results-m1.md), [2026-11-30_37_hp60c.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_37_hp60c.md)

### Q24. 카메라와 로봇 좌표계는 어떻게 변환하나요?

**마커를 보고 화면 위치를 실제 mm로 바꿔요.** 작업대 네 모서리에 마커가 있어요. 그걸로 화면의 점을 mm로 바꾸고, 팔 위치에 맞춘 다음 관절 각도를 계산해요.

- 조건과 한계: 매트 왼쪽 아래가 (0, 0)이에요. 카메라나 매트가 움직이면 다시 맞춰야 해요.
- 꼬리 질문
  - **마커가 가려지면요?** 이미 맞춰 둔 값을 그대로 써요. 앱을 켤 때나 카메라를 다시 연결할 때 마커를 다시 확인하고요.
- 근거: [2026-11-30_5_camera-calibration.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_5_camera-calibration.md), [interfaces.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/interfaces.md), [ik.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/ik.py)

### Q25. 좌표 변환 오차를 실제로 측정했나요?

**네, 위 카메라는 커 봐야 1.05mm였어요.** 작업대에 검증지를 놓고 쟀어요. 위 카메라는 평균 0.61mm, 측면은 1.04mm였어요. 손끝이랑 조각 위치 오차는 따로 쟀고요.

- 조건과 한계: 검증지에 찍힌 점의 오차예요. 실제로 집을 때는 조각 인식이랑 팔 오차가 더해져요. (Q33)
- 꼬리 질문
  - **그럼 조각도 1mm로 집나요?** 아니에요. 조각 위치는 최대 4.8mm까지 차이가 났어요. 단계마다 오차가 더해지거든요.
- 근거: [2026-11-30_5_camera-calibration.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_5_camera-calibration.md), [2026-12-07_14_world-state-camera.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-07_14_world-state-camera.md), [2026-12-14_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-14_real-test.md)

### Q26. 큐브가 겹치거나 가려지면 어떻게 하나요?

**다른 카메라로 보고, 그래도 안 되면 기다려요.** 기본은 위 카메라고, 실물 시험 때는 측면 카메라도 같이 썼어요. 둘 다 가려지면 자세를 못 정해서 기다려요.

- 조건과 한계: 측면 카메라 보조는 공용 설정에서 꺼져 있어요. 12/16 시험에서 끝까지 남은 제일 큰 문제가 이 가림이었어요.
- 꼬리 질문
  - **얼마나 기다리나요?** 얼마나 기다렸는지는 따로 정리 못 했어요. 1안에서는 S1에 있던 B 조각을 사람이 다시 놓아 줬어요.
- 근거: [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md), [grasp.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/grasp.yaml), [cube_live.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/vision/cube_live.py)

### Q27. 조명이 바뀌어도 판독이 가능한가요?

**새로운 조명에서는 아직 확인 못 했어요.** 같은 날 같은 곳에서 찍은 사진으로는 0.978이 나왔어요. 조명이 많이 바뀌면 색 기준을 다시 맞춰야 해요.

- 조건과 한계: 0.978은 조각 찾기 점수(mAP50, 1이 만점)예요. '정확도 97.8%'라는 뜻은 아니에요.
- 말할 때 주의: '정확도 97.8%'라고 바꿔 말하지 않는다.
- 꼬리 질문
  - **발표장 조명은 괜찮나요?** 발표장에서 미리 켜 보고, 필요하면 색 기준을 다시 맞춰요.
- 근거: [2026-12-02_7_soma-detect.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-02_7_soma-detect.md), [2026-12-11_235_cube-live-real.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_235_cube-live-real.md), [cube_live.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/cube_live.yaml)

### Q28. 회전한 큐브의 방향도 인식하나요?

**네, 높이랑 색을 같이 보고 구분해요.** 큐브를 90도 돌려 놓고 높이만 보면 12개 중 9개만 자리를 맞혔어요. 색까지 보니까 12개를 다 맞혔고요.

- 조건과 한계: 돌린 시험은 모의예요. 실물은 조각 4개로 방향을 재 봤는데 최대 2.0~3.5도 틀렸어요.
- 꼬리 질문
  - **A와 B처럼 거울 모양은요?** 색으로 구분해요. 초록이 A고 갈색이 B예요. 모양만 보면 헷갈리거든요.
- 근거: [2026-12-11_235_cube-live-real.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_235_cube-live-real.md), [2026-12-07_14_world-state-camera.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-07_14_world-state-camera.md), [cube_reader.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/vision/cube_reader.py)

### Q29. 카메라가 조금 움직이면 재보정해야 하나요?

**네, 카메라가 움직이면 다시 맞춰요.** 카메라가 움직인 상태에서는 두 카메라가 평균 33.5mm나 다르게 봤어요. 다시 맞추니까 1.2mm로 줄었고요.

- 조건과 한계: 앱을 켤 때랑 카메라를 다시 연결할 때 마커를 봐요. 2개 이상이 10mm 넘게 틀어져 있으면 팔을 안 움직여요.
- 꼬리 질문
  - **작업 중에 카메라를 치면요?** 그건 바로 못 알아챌 수 있어요. 켤 때랑 다시 연결할 때만 확인하거든요. 카메라를 쳤으면 다시 켜서 확인해야 해요.
- 근거: [2026-11-30_5_camera-calibration.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_5_camera-calibration.md), [295](https://github.com/Gansoolgo/Thursday/pull/295), [hanbang_v2.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/hanbang_v2.yaml)

### Q30. 로봇이 물체를 옮긴 후 재인식하나요?

**칸에 놓을 때만 다시 확인해요.** 물건을 칸에 놓으면 카메라로 다시 봐요. 손에 건넨 조각은 집게를 열면 전달한 걸로 보고요.

- 조건과 한계: 조립할 때는 사람이 화면 점선대로 놓는다고 보고 넘어가요. 진짜 맞게 끼웠는지는 검사 안 해요.
- 꼬리 질문
  - **사람이 다르게 놓으면요?** 지금은 알아채서 고쳐 주지 못해요. 조각이 보였는지만 확인해요. (Q84로 이어짐)
- 근거: [pick_place.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/pick_place.py), [reader_plan.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/reader_plan.py), [assembly.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/assembly.py)

### Q31. 인식 신뢰도가 낮으면 로봇은 정지하나요?

**그 조각만 안 집고, 나머지는 계속해요.** 확신이 0.6보다 낮으면 없는 걸로 보고 안 집어요. 두 번 못 집은 조각은 뒤로 미루고 다른 조각부터 하고요.

- 조건과 한계: 12/15에는 B랑 P 점수가 기준 아래로 떨어져서, 조각이 남았는데 끝난 걸로 본 적이 있어요.
- 꼬리 질문
  - **0.6은 어떻게 정했나요?** 설정 파일에 넣어 둔 시작 값이에요. 이게 제일 좋은 값인지는 비교 안 해 봤어요.
- 근거: [safety.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/safety.yaml), [safety_gate.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/safety_gate.py), [assembly.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/assembly.py), [2026-12-15_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-15_real-test.md)

### Q32. 학습·검증 데이터는 분리했나요?

**사진은 나눴는데, 찍은 날은 같아요.** 학습에 쓴 사진을 검증에 쓰지는 않았어요. 그런데 같은 날 찍은 영상 뒷부분으로 검증해서 점수가 높게 나왔을 수 있어요.

- 조건과 한계: 검증 사진 150장, 조각 204개로 쟀어요. 다른 날 새로 찍은 사진으로 다시 재 봐야 해요.
- 꼬리 질문
  - **그럼 0.978은 믿을 수 없나요?** 같은 환경에서는 잘 찾는다는 뜻으로만 써요. 새로운 환경에서도 그렇다고는 말하지 않고요.
- 근거: [2026-12-02_7_soma-detect.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-02_7_soma-detect.md), [results-m1.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/m1/results-m1.md)

## 로봇과 안전

### Q33. 절대 위치 정확도와 반복 정밀도는 얼마인가요?

**손끝은 수평 3mm 이내고, 반복 시험은 못 했어요.** 보정에 안 쓴 8곳을 한 번씩 찍어 봤어요. 높이는 팔 1이 5~8mm 낮았고, 조각을 옮겼을 때는 7.0~7.9mm 어긋났어요.

- 조건과 한계: 같은 자리를 여러 번 찍는 시험은 못 했어요. 12/15에 모터 설정을 바꾸기 전에 잰 값이고요.
- 꼬리 질문
  - **7mm 오차로 조립이 되나요?** 조립은 사람이 해요. 로봇은 집어서 손이나 칸에 건네기만 하니까 이 정도로도 됐어요.
- 근거: [2026-12-07_14_world-state-camera.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-07_14_world-state-camera.md), [2026-12-14_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-14_real-test.md), [motion.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/motion.py)

### Q34. IK 해가 여러 개면 어떤 해를 고르나요?

**지금 자세에서 제일 덜 움직이는 쪽을 골라요.** 관절이 움직일 수 있는 범위 안에서, 움직임을 다 더했을 때 제일 작은 걸 골라요. 그다음에 길에 걸리는 게 있는지 보고요.

- 조건과 한계: 기준 자세가 없으면 손목을 덜 돌리는 쪽을 골라요. 이게 항상 최선인지는 확인 안 해 봤어요.
- 꼬리 질문
  - **왜 공식으로 바로 푸나요?** 예전 방식은 계획 하나에 몇 초씩 걸렸거든요. 공식으로 풀면 0.6ms쯤이면 돼요.
- 근거: [analytic_ik.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/analytic_ik.py), [grasp.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/grasp.yaml), [motion.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/motion.py), [2026-12-14_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-14_real-test.md)

### Q35. 특이점에 접근하면 어떻게 처리하나요?

**따로 감시하진 않고, 답이 없으면 안 움직여요.** 특이점만 따로 재는 기능은 없어요. 관절 계산이 안 되거나 범위를 넘으면 그 동작을 아예 안 해요.

- 조건과 한계: 위 표는 특이점이 아니라 손목이 끝까지 돌아가서 걸린 경우예요. 그 뒤로 손목 범위를 줄였어요.
- 꼬리 질문
  - **특이점 근처에서 빨라지지 않나요?** 관절마다 속도 제한이 있어요. 다만 특이점만 노리고 시험해 보지는 않았어요.
- 근거: [295](https://github.com/Gansoolgo/Thursday/pull/295), [ik.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/ik.py), [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md)

### Q36. 두 로봇팔 충돌을 어떻게 막나요?

**가운데를 기준으로 구역을 나눠요.** 두 팔은 자기 쪽에서만 집고, 건네는 건 한 번에 한 팔만 해요. 경계를 넘은 팔이 돌아올 때는 한 팔씩 움직이고요.

- 조건과 한계: 집거나 건네는 동안 두 팔 전체를 계속 비교하지는 않아요. 길을 검사할 때는 손끝을 중심으로 봐요.
- 말할 때 주의: '충돌하지 않는다'고 말하지 않는다. '구역을 나눠 줄였다'까지.
- 꼬리 질문
  - **팔꿈치끼리 부딪힐 수 있지 않나요?** 돌아올 때는 팔꿈치랑 손목까지 봐요. 그런데 둘이 같이 집는 동안은 구역을 나눈 것만 믿는 거라, 위험이 남아 있어요.
- 근거: [2026-12-14_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-14_real-test.md), [zones.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/zones.yaml), [standby.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/standby.py), [motion.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/motion.py)

### Q37. 큐브를 제대로 잡았는지 어떻게 판단하나요?

**집게가 끝까지 닫혔는지를 봐요.** 뭔가를 쥐면 집게가 끝까지 안 닫히거든요. 손목 카메라 보조를 켜면 집게 모터에 힘이 걸리는지도 같이 봐요.

- 조건과 한계: 손목 카메라로 확인하는 것도 만들었는데, 지금은 기록용이에요. 옮기다 떨어뜨린 건 확실히 알아내지 못해요.
- 꼬리 질문
  - **왜 카메라로 판정하지 않나요?** 사진으로는 몇 픽셀 차이밖에 안 나는 조각이 있어요. 놓쳤는데 잡았다고 볼 수 있어서 안 썼어요.
- 근거: [wrist_pick.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/wrist_pick.py), [wrist_grasp.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/wrist_grasp.py), [motion.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/motion.py), [2026-12-15_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-15_real-test.md)

### Q38. 모터 과부하가 발생하면요?

**부하 85%나 65°C를 넘으면 그 팔을 세워요.** 지금 시연 설정은 세운 다음에 자동으로 풀고 이어 가요. 조립을 안 멈추려고 고른 건데, 원인이 남아 있으면 또 걸릴 수 있어요.

- 조건과 한계: 부하 85%는 집게를 뺀 관절에만 걸려요. 자동으로 푸는 기능은 설정 한 줄이면 끌 수 있고요.
- 꼬리 질문
  - **모터가 타지 않나요?** 온도 기준이 따로 있고, 12/15에 쟀을 때 제일 뜨거운 게 51°C였어요. 자꾸 반복되면 사람이 Pico 버튼으로 멈춰야 해요.
- 근거: [motion.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/motion.py), [grasp.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/grasp.yaml), [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md)

### Q39. 조립 공차를 어떻게 고려했나요?

**끼우는 건 사람이 하고, 로봇은 건네요.** 로봇이 끼우지 않으니까 끼움 공차는 다루지 않았어요. 대신 집을 때 여유를 줘서 덜 놓치게 했고요.

- 조건과 한계: 로봇이 직접 조립하려면 끼우는 힘이랑 틈을 따로 재야 해요. 이번에는 거기까지 안 했어요.
- 꼬리 질문
  - **왜 조립까지 하지 않았나요?** 작업자를 돕는 조수를 만드는 게 목표였거든요. 사람이 쌓는 동안 로봇이 다음 조각을 준비해요.
- 근거: [README.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/README.md), [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md), [2026-12-14_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-14_real-test.md), [295](https://github.com/Gansoolgo/Thursday/pull/295)

### Q40. 누적 위치 오차는 어떻게 보정하나요?

**집을 때마다 위치를 새로 봐요.** 매번 카메라로 다시 보니까 앞에서 생긴 오차가 안 쌓여요. 팔이 한쪽으로 치우치는 건 위치별로 보정해서 줄였고요.

- 조건과 한계: 두 시험은 횟수랑 조건이 달라서 몇 % 좋아졌다고는 안 해요. 손목 카메라는 첫 집기가 실패했을 때만 써요.
- 꼬리 질문
  - **팔이 처지는 것은요?** 12/15에 모터 설정을 바꿔서 팔 1은 15.2mm에서 2.7mm로 줄였어요. 조각 하나, 자세 하나에서 잰 값이에요.
- 근거: [results-m1.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/m1/results-m1.md), [2026-12-14_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-14_real-test.md), [motion.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/motion.py)

### Q41. 통신이 끊기면 로봇은 어떤 상태가 되나요?

**어디가 끊겼느냐에 따라 팔이나 앱이 멈춰요.** 화면이 3초 동안 안 들어오면 움직이던 팔을 세워요. Pico 연결이 끊기면 앱도 멈추고, 왜 멈췄는지 말로 알려 줘요.

- 조건과 한계: 전원이 갑자기 나가거나 선이 완전히 끊긴 상황은 실물로 시험 못 했어요.
- 꼬리 질문
  - **정지 버튼 선이 빠지면요?** 선이 빠져도 정지로 보게 만들어서 팔이 서요.
  - **12/15에는 앱이 정지를 몰랐다던데요?** 그때는 Pico랑 앱이 연결되기 전이었어요. 지금은 앱도 같이 멈추고요. 다만 연결한 뒤의 실물 시험 기록은 아직 없어요.
- 근거: [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [brain.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/brain.py), [2026-12-15_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-15_real-test.md)

### Q42. 동작 중 전원이 꺼지면 재시작은요?

**하던 조립은 못 이어 가고 새로 시작해요.** 어디까지 했는지를 메모리에만 두거든요. 앱이 꺼지면 사라져요. 화면에서 정지를 푼 거라면 '이어서 할까요?' 하고 묻고 이어 가요.

- 조건과 한계: Pico 초록 버튼으로 풀면 앱이 다시 켜지고 팔을 접어요. 이건 실물로 아직 확인 못 했어요.
- 꼬리 질문
  - **조각을 쥔 채 꺼지면요?** 다시 켜지면 집게가 반쯤 닫혀 있어도 팔을 접어요. 조각을 쥔 채 접을 수 있어서 사람이 봐 줘야 해요.
- 근거: [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [brain.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/brain.py), [reader_plan.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/reader_plan.py)

### Q43. 물체를 떨어뜨리면 다시 인식하나요?

**집다 놓치면 다시 집는데, 옮기다 떨어지면 몰라요.** 집게를 닫아 보고 빈손이면 팔을 접고 다시 보고 집어요. 그런데 건네러 가다가 떨어뜨린 건 아직 못 알아채요.

- 조건과 한계: 팔을 접고 다시 집는 건 12/17에 넣었어요. 가짜 팔로만 시험했고 실물 기록은 없어요.
- 꼬리 질문
  - **실제로 떨어뜨린 적이 있나요?** 네, 있어요. 12/14에 T를 놓다가 한 번, 돌리다가 한 번 떨어뜨렸어요.
- 근거: [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [assembly.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/assembly.py), [2026-12-14_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-14_real-test.md)

### Q44. 사람이 작업 영역에 손을 넣으면요?

**지금은 손이 들어와도 자동으로 안 서요.** 집거나 건네는 중에는 Pico 버튼, 화면 정지 버튼, '멈춰'로 세워요. 그래서 담당자가 버튼 옆에서 꼭 지켜보고 있어야 해요.

- 조건과 한계: 손을 보고 세우는 기능이 있긴 한데 12/16부터 꺼 뒀어요. 손 감지 AI는 안전 인증을 받은 장치도 아니고요.
- 말할 때 주의: '손이 들어오면 멈춘다'고 절대 말하지 않는다. 지금은 꺼져 있다.
- 꼬리 질문
  - **손을 아예 안 보나요?** 전달 칸에 놓을 때는 칸 근처에 손이 있는지 봐요. 그런데 집으러 가거나 손바닥에 건넬 때는 손 때문에 서지 않아요.
  - **왜 껐나요?** 손 때문에 자꾸 서서 조립이 안 끝났어요. 끝까지 가는 대신 자동 보호를 하나 내려놓은 거예요. (Q81)
  - **다치면 누가 책임지나요?** 지금은 시연용이라 담당자가 옆에서 감독해요. 제품으로 쓰려면 따로 안전 장치를 달고 인증부터 받아야 해요.
- 근거: [grasp.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/grasp.yaml), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md)

### Q45. 비상정지 기능이 있나요?

**네, 노트북이랑 따로 멈추는 버튼이 있어요.** Pico가 늦어도 3.16ms 안에 두 팔에 정지 명령을 보내요. 노트북이 세울 때는 20.34ms까지 늦어졌고요.

- 조건과 한계: 팔이 완전히 선 시간이 아니라 명령을 보낸 시간이에요. 30% 속도에서 버튼을 누르면 3.06도쯤 더 움직였어요.
- 말할 때 주의: 3.16ms를 '팔이 멈추는 시간'이라고 말하지 않는다.
- 꼬리 질문
  - **3ms면 바로 멈추나요?** 명령은 3ms 안에 가는데, 모터가 서는 데 40~50ms가 더 걸려요. 30% 속도에서 최대 3.89도 밀렸어요.
  - **버튼으로 전원을 끊나요?** 아니에요. 지금 자리에서 버티게 해요. 전원을 끊으면 팔이 툭 떨어질 수 있거든요.
  - **노트북이 멈춰도 되나요?** 네. Pico가 노트북 명령을 막고 직접 세워요.
- 근거: [2026-12-09_194_stop-path-compare.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-09_194_stop-path-compare.md), [2026-12-14_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-14_real-test.md), [README.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/README.md)

### Q46. 그럼 현재 시스템은 안전하지 않은 것 아닌가요?

**네, 산업용으로 쓰기에는 아직 안전하지 않아요.** 정해진 공간에서 담당자가 지켜보면서 쓰는 시제품이에요. 비상정지는 만들었는데, 사람이 다가오는 걸 막는 장치나 인증은 없어요.

- 조건과 한계: 천천히 움직이고, 구역을 나누고, 버튼이 있고, 담당자가 지켜볼 때만 시연해요.
- 말할 때 주의: 방어하지 말고 먼저 인정한 뒤, 무엇을 했는지 말한다.
- 꼬리 질문
  - **그럼 왜 시연하나요?** 작은 팔이랑 가벼운 조각을 천천히 움직이는 개념 증명이거든요. 위험한 점을 알고, 조건을 정해 놓고 보여 드리는 거예요.
- 근거: [grasp.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/grasp.yaml), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [2026-12-09_194_stop-path-compare.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-09_194_stop-path-compare.md)

### Q47. 왜 로봇팔을 두 대 사용했나요?

**한 팔이 건네는 동안 다른 팔이 준비해요.** 팔 하나가 조각을 건네는 동안 다른 팔이 다음 조각을 미리 집어 둬요. 사람이 기다리는 시간을 줄이려고요.

- 조건과 한계: 한 팔만 썼을 때랑 시간을 비교 못 했어요. 그래서 몇 % 빨라졌다고는 말 못 해요. (Q66)
- 꼬리 질문
  - **한 팔로도 되지 않나요?** 되긴 해요. 다만 집는 동안 사람이 기다려야 해요. 한 팔로는 양쪽 칸에 다 안 닿기도 하고요.
- 근거: [README.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/README.md), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [assembly.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/assembly.py), [2026-12-11_235_cube-live-real.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_235_cube-live-real.md)

## 소프트웨어 구조

### Q48. 고장 나면 전체가 멈추는 곳은 어디인가요?

**노트북, 앱, 그리고 Pico예요.** 판단은 전부 노트북 한 대의 프로그램 하나가 해요. 팔 명령도 다 Pico를 지나가니까, Pico가 고장 나면 팔을 움직일 수 없어요.

- 조건과 한계: 예비 노트북이나 예비 전원은 없어요. 시제품이라 단순하게 만들었어요.
- 꼬리 질문
  - **노트북이 꺼지면 팔은요?** 새 명령이 끊겨요. 그때 팔이 어떻게 되는지는 실물로 시험 안 해 봤어요. 위험하면 사람이 Pico 버튼을 눌러야 해요. Pico에 노트북 신호가 끊기면 세우는 기능이 있긴 한데, 지금 앱은 그 신호를 안 보내요.
- 근거: [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), firmware/pico_estop

### Q49. 특정 모듈만 실패하면 재시작할 수 있나요?

**카메라랑 팔은 하나씩 다시 연결할 수 있어요.** 장치마다 따로 끊고 다시 연결할 수 있어요. 그런데 AI 모델이나 앱 자체가 멈추면 앱을 다시 켜야 해요.

- 조건과 한계: 앱이 자동으로 다시 켜지는 건 Pico 초록 버튼을 눌렀을 때뿐이에요. 실물로는 아직 확인 못 했고요.
- 꼬리 질문
  - **계속 꺼졌다 켜지면요?** 1분에 3번 넘게 그러면 자동으로 켜는 걸 멈추고 알려 줘요.
- 근거: [hub.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/hw/hub.py), [main.js](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/desktop/main.js), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md)

### Q50. 작업 중간 상태는 어디에 저장하나요?

**메모리에 두고, 있었던 일은 파일로 남겨요.** 놓은 조각이랑 다음 조각은 앱이 켜져 있는 동안만 기억해요. 무슨 일이 있었는지는 파일로 남아서 나중에 볼 수 있고요.

- 조건과 한계: 기록 파일을 읽어서 조립을 이어 하는 기능은 없어요.
- 꼬리 질문
  - **왜 저장하지 않나요?** 꺼진 사이에 사람이 조각을 옮겼을 수도 있잖아요. 다시 보고 새로 시작하는 게 안전해요.
- 근거: [reader_plan.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/reader_plan.py), [assembly.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/assembly.py), [eventlog.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/eventlog.py), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md)

### Q51. 같은 명령이 두 번 전달되면요?

**실행하기 직전에 다시 보고 막아요.** 움직이기 직전에 작업대를 다시 봐요. 이미 목표 칸에 있거나 팔이 일하는 중이면 새로 안 움직여요.

- 조건과 한계: 명령마다 번호를 붙여서 똑같은 걸 걸러 내는 기능은 없어요.
- 꼬리 질문
  - **'T 줘'를 두 번 말하면요?** 두 번째에는 수납칸에 T가 없으니까 안전 검사에서 걸려요.
- 근거: [pick_place.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/pick_place.py), [hub.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/hw/hub.py), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [brain.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/brain.py)

### Q52. 카메라와 로봇 상태는 어떻게 동기화하나요?

**화면마다 시각을 찍어서 오래된 건 안 써요.** 카메라 화면이랑 팔 상태에 시각을 같이 남겨요. 너무 오래된 화면이면 새 동작을 시작하지 않고요.

- 조건과 한계: 카메라랑 팔을 똑같은 순간에 찍는 장치는 없어요. 손바닥은 처음 본 자리로 정해 두니까, 중간에 움직이면 못 따라가요.
- 꼬리 질문
  - **1초 전 정보로 움직이면 위험하지 않나요?** 조각은 거의 멈춰 있어서 괜찮았어요. 문제는 움직이는 손인데, 그래서 받는 손이 멈춰 있을 때만 건네기를 시작해요.
- 근거: [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [hub.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/hw/hub.py), [grasp.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/grasp.yaml)

### Q53. 로그만 보고 실패 원인을 찾을 수 있나요?

**거의 찾는데, 못 찾은 것도 있어요.** 무슨 일을 했고, 결과가 어땠고, 얼마나 걸렸는지 다 파일로 남겨요. 12/16에 왜 자꾸 멈췄는지도 이 기록을 보고 고쳤어요.

- 조건과 한계: 집게를 안 닫고 끝난 적이 한 번 있는데, 왜 그랬는지 기록에 없었어요. 더 자세히 남겨야 해요.
- 꼬리 질문
  - **영상도 남기나요?** 시험할 때 녹화를 켜면 남아요. 평소에는 무슨 일이 언제 있었는지만 남기고요.
- 근거: [eventlog.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/eventlog.py), [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md)

### Q54. 모델을 교체하면 코드를 수정해야 하나요?

**같은 형식의 모델이면 설정만 바꾸면 돼요.** 모델 이름이랑 실행 장치를 설정 파일에서 읽어요. LLM이랑 음성 모델 후보도 실제로 이렇게 바꿔 가면서 비교했고요.

- 조건과 한계: 입력이나 출력 모양이 다른 모델이면 변환하는 코드를 고쳐야 해요.
- 꼬리 질문
  - **라즈베리 파이에서도 돌아가나요?** 옮길 수 있게 하드웨어랑 추론 코드를 나눠 뒀어요. 앱 전체를 옮겨서 비교해 보지는 않았고요.
- 근거: [devices.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/devices.yaml), [backend.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/vision/backend.py), [AGENTS.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/AGENTS.md), [interfaces.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/interfaces.md)

### Q55. 다른 PC에서도 실행할 수 있나요?

**네, 대신 현장에서 준비할 게 있어요.** 다른 Windows 11 노트북에서 로봇 연결까지는 해 봤어요. 모델 파일을 복사하고 카메라 위치를 맞춰야 해요.

- 조건과 한계: 코드만 내려받는다고 바로 되지는 않아요. 새로 설치한 노트북에서 조립을 끝까지 한 기록은 없어요.
- 꼬리 질문
  - **설치에 얼마나 걸리나요?** 시간은 안 재 봤어요.
- 근거: [results-m1.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/m1/results-m1.md), [requirements.txt](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/requirements.txt), [devices.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/devices.yaml), [README.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/README.md)

### Q56. 자동화된 테스트가 있나요?

**네, 최종 코드에서 6,433개가 통과했어요.** 코드를 합칠 때마다 자동으로 돌아가요. 로봇이랑 카메라를 가짜로 바꿔 놔서, 실물이 없어도 잘못 고친 걸 잡아낼 수 있어요.

- 조건과 한계: 가짜 장비로 하는 시험이라 실물 성공률이랑은 달라요. 6개는 건너뛰었고, 2개는 실패할 걸 알고 표시해 둔 거예요.
- 꼬리 질문
  - **시험이 많으면 실물도 잘 되나요?** 아니에요. 12/16에는 시험을 통과한 코드인데도 실물에서 여러 판이 멈췄어요. 그래서 실물 기록을 따로 남겨요.
  - **예상 밖 통과 1개는 뭔가요?** 실패할 줄 알고 표시해 둔 시험이 통과한 거예요. 실패한 건 아니에요.
- 근거: GitHub Actions 50044882437, tests/

### Q57. 새 개발자가 얼마나 빨리 인수할 수 있나요?

**문서는 만들어 뒀는데, 시간은 안 재 봤어요.** 구조, 데이터 형식, 설치 방법을 문서로 남겼어요. 로봇이 없어도 가짜 장비로 앱을 켜 볼 수 있고요.

- 조건과 한계: 팀 밖의 개발자가 실제로 이어받아 본 적은 없어요.
- 꼬리 질문
  - **문서가 코드와 맞나요?** 12/17에 완성본 코드랑 하나씩 맞춰 보면서 구조 문서를 다시 썼어요. (PR #299)
- 근거: [README.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/README.md), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [interfaces.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/interfaces.md), [AGENTS.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/AGENTS.md)

## 실험과 성능

### Q58. 성공률 100%라는 주장, 표본은 몇 개인가요?

**216은 모의 시험이고, 실물은 21판 중 5판이에요.** 12/16 하루에 21판을 해서, 5판에서 7조각을 다 건넸어요. 저녁에 설정을 바꾼 다음에는 3판 연속으로 성공했고요.

- 조건과 한계: 판마다 설정이 달라서 성공률 하나로 묶을 수는 없어요. 조립은 사람이 했고, 건네는 것만 센 거예요.
- 말할 때 주의: '성공률 100%'라고 하지 않는다. 팀 숫자표(PR #301)는 '저녁 3판 연속'으로 말하라고 정했다. 하루 전체를 물으면 21판 중 5판이라고 숨기지 않고 답한다.
- 꼬리 질문
  - **그럼 성공률은 24%인가요?** 설정이 다른 판을 다 섞은 값이라 성공률이라고는 안 해요. 그래도 하루 전체로는 5판이었다고 숨기지 않고 말씀드려요.
  - **3판이면 충분한가요?** 아니요, 부족해요. 같은 설정으로 10판 넘게 반복하는 게 다음에 할 일이에요.
  - **안전 기능을 꺼서 된 것 아닌가요?** 여러 가지를 한꺼번에 바꿨는데, 정지를 끈 것도 그중 하나예요. (Q81로 이어짐)
- 근거: [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md), [2026-12-11_235_cube-live-real.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_235_cube-live-real.md)

### Q59. 216회는 독립 실험인가요?

**아니요, 이어서 한 시험의 단계를 센 거예요.** 해답 12개를 3가지 조건에서 6단계씩 봤어요. 앞 단계 결과가 다음 단계로 이어지니까 따로따로 한 216번은 아니에요.

- 조건과 한계: 처음부터 맞게 읽은 상태에서 시작했어요. 깊이가 많이 빠지고 흐린 어려운 조건에서는 12개 중 1개만 됐고요.
- 꼬리 질문
  - **그럼 독립 시험은 몇 번인가요?** 굳이 세면 해답이랑 조건을 묶은 36개예요. 그것도 전부 모의 시험이고요.
- 근거: [2026-12-11_235_cube-live-real.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_235_cube-live-real.md), [cube_live.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/vision/cube_live.py)

### Q60. 처리시간 60% 개선, 같은 조건인가요?

**네, 같은 녹화로 쟀어요.** 녹화 하나(336장)를 처리하는 데 131초 걸리던 게 48~57초로 줄었어요. 정답은 11개 중 8개로 그대로였고요.

- 조건과 한계: 몇 개는 다른 시험이랑 같이 돌릴 때 잰 거예요. 녹화 전체를 처리한 시간이지, 화면 한 장 시간이 아니에요.
- 꼬리 질문
  - **정답 8/11은 낮지 않나요?** 네, 낮아요. 그래서 완성본은 판독 결과로 순서를 정하지 않아요. 조각이 보였는지만 확인하는 데 써요.
- 근거: [2026-12-11_235_cube-live-real.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_235_cube-live-real.md)

### Q61. 실시간 인식의 기준은 몇 ms인가요?

**작업대를 한 번 읽는 데 1.1초쯤 걸려요.** 모델 계산만 하면 GPU에서 6.2ms예요. 그런데 앱에서 깊이랑 칸까지 정리하면 보통 1.12초, 느리면 1.94초 걸려요.

- 조건과 한계: 정해진 시간을 꼭 지키는 실시간 시스템은 아니에요. 1초마다 계속 다시 보는 방식이에요.
- 꼬리 질문
  - **1초면 너무 느리지 않나요?** 조각은 멈춰 있으니까 크게 문제가 안 됐어요. 손바닥은 1초에 14번쯤 따로 보고요.
- 근거: [2026-12-02_7_soma-detect.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-02_7_soma-detect.md), [2026-12-14_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-14_real-test.md)

### Q62. 안정적인 시스템이면 몇 시간 연속 구동했나요?

**몇 시간씩 이어서 돌린 기록은 없어요.** 12/16에 하루 동안 21판을 하긴 했는데, 중간에 멈추고 설정도 바꿨어요. 한 판은 길어야 6분 51초였고요.

- 조건과 한계: 12/14 시험에서 메모리가 최대 96%까지 찼어요. 오래 돌리려면 이것부터 확인해야 해요.
- 꼬리 질문
  - **안정적이라고 말할 수 있나요?** 아직은 그렇게 말 못 해요. 저녁에 3판 연속으로 끝까지 갔다는 것까지만 말씀드릴 수 있어요.
- 근거: [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md), [evaluation.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/plan/evaluation.md)

### Q63. 높은 정확도의 정의가 무엇인가요?

**무엇을 쟀는지에 따라 뜻이 달라요.** 조각을 찾는 점수, 말을 계획으로 바꾼 정답 수, 실물로 건넨 판 수를 따로 봐요. 하나로 뭉쳐서 말하지 않고요.

- 조건과 한계: 점수 하나가 높다고 다른 것도 잘된다는 뜻은 아니에요.
- 꼬리 질문
  - **가장 중요한 숫자는 뭔가요?** 실물로 7조각을 끝까지 건넨 판 수요. 나머지는 부품별 점수예요.
- 근거: [2026-12-02_7_soma-detect.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-02_7_soma-detect.md), [2026-11-30_6_holdout3.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_6_holdout3.md), [2026-12-11_235_cube-live-real.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_235_cube-live-real.md), [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md)

### Q64. 실제로 인터넷을 차단해 검증했나요?

**인터넷을 끊고 한 판을 해 본 기록은 없어요.** 음성, LLM, 비전이 다 노트북 안에서 돌아가게 만들었어요. 모델만 미리 받아 두면 인터넷이 없어도 되는 구조예요.

- 조건과 한계: 모델을 처음 받을 때는 인터넷이 필요해요.
- 말할 때 주의: '완전 오프라인 검증'이라고 말하지 않는다.
- 꼬리 질문
  - **지금 끊어 봐도 되나요?** 발표 전에 미리 한 번 시험해 보고 답을 정한다. (발표 전 확인 필요)
- 근거: [README.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/README.md), [devices.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/devices.yaml), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md)

### Q65. 소마큐브 외 물체도 검증했나요?

**아니요, 끝까지 해 본 건 소마큐브뿐이에요.** 물건 목록이랑 칸을 설정 파일로 나눠 놔서 다른 물건을 넣을 자리는 있어요. 그런데 실제로 바꿔서 해 보지는 않았어요.

- 조건과 한계: 새 물건을 쓰려면 사진을 모아서 다시 학습하고, 집는 방법도 확인해야 해요.
- 꼬리 질문
  - **그럼 범용이라고 할 수 있나요?** 여러 물건에 쓸 수 있게 나눠 놓은 데까지예요. 실제로 된다고 증명한 건 아니에요.
- 근거: [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [interfaces.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/interfaces.md), [README.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/README.md), [evaluation.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/plan/evaluation.md)

### Q66. 한 팔 대비 두 팔 생산성은 얼마나 향상됐나요?

**비교를 못 해서 숫자로는 말 못 해요.** 두 팔로 7조각을 건네는 데 4분 9초에서 6분 51초 걸렸어요. 한 팔만 썼을 때 시간은 못 쟀고요.

- 조건과 한계: 판마다 조각 배치가 달라서 그래프에 있는 세 판끼리도 바로 비교하면 안 돼요.
- 꼬리 질문
  - **두 팔이 오히려 느린 것 아닌가요?** 그럴 수도 있어서 비교 시험을 해 봐야 해요. 지금은 왜 이렇게 만들었는지까지만 말씀드릴 수 있어요.
- 근거: [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md)

### Q67. 사람 개입 없이 어디까지 자율 수행하나요?

**집어서 건네는 데까지 혼자 해요.** 다음 조각을 정하고, 집고, 건네는 건 로봇이 해요. 쌓는 거랑 잘못 놓인 조각을 고치는 건 사람이 하고요.

- 조건과 한계: 12/16에는 사람이 조각 하나를 다시 놓아 준 판도 있어요. 혼자 조립하는 로봇은 아니에요.
- 꼬리 질문
  - **그럼 자율 로봇인가요?** 아니에요. 사람 옆에서 다음 부품을 준비해 주는 조수예요.
- 근거: [reader_plan.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/reader_plan.py), [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md)

### Q68. 실제 제조 현장에 적용하면 무엇을 먼저 고치나요?

**사람을 지키는 장치부터 만들어야 해요.** 먼저 사람이 다가오면 확실히 멈추는 장치를 따로 달아야 해요. 그다음이 놓친 걸 알아채는 거고, 그다음이 반복 시험이에요.

- 조건과 한계: 지금은 개념 증명 단계예요. 산업 인증이나 비용 효과는 다루지 않았어요.
- 꼬리 질문
  - **예를 들면 어떤 장치인가요?** 안전 인증을 받은 라이트 커튼이나 영역 센서로 전원이나 속도를 막는 방법이 있어요. 아직 달지는 않았어요.
- 근거: [grasp.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/grasp.yaml), [2026-12-09_194_stop-path-compare.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-09_194_stop-path-compare.md), [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md), [evaluation.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/plan/evaluation.md)

### Q69. 소마큐브 프로젝트의 산업적 가치는요?

**작업자 옆에서 부품을 건네주는 구조예요.** 모양이 다른 부품을 알아보고, 끝까지 완성할 수 있는 다음 부품을 골라서 건네요. 소마큐브는 이걸 시험해 본 예고요.

- 조건과 한계: 실제 공장에서 시간이나 비용이 얼마나 줄어드는지는 확인 못 했어요.
- 꼬리 질문
  - **왜 실제 부품이 아니라 퍼즐인가요?** 모양이 다 다르고, 순서도 여러 가지고, 끝났는지 보기도 쉽거든요. 작게 시험하기 좋은 문제였어요.
- 근거: [README.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/README.md), [evaluation.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/plan/evaluation.md), [2026-12-11_235_cube-live-real.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_235_cube-live-real.md)

### Q70. 오픈소스를 연결한 것 이상의 기여가 있나요?

**네, 실제로 이어 붙이면서 생긴 문제를 풀었어요.** Whisper, Phi, YOLO는 공개된 모델이에요. 그 사이를 잇는 규칙, 안전 검사, 판독기, 비상정지, 두 팔 흐름은 저희가 만들었어요.

- 조건과 한계: 모델 구조를 새로 만든 건 아니에요. 조각이랑 손바닥 찾기 모델은 저희가 찍은 사진으로 학습했어요.
- 꼬리 질문
  - **가장 어려웠던 문제는요?** 손목 카메라 두 대가 동시에 AI를 쓰니까 40번 중 31번 오류가 났어요. 요청을 나눠서 0번으로 만들었고요. (Q76)
- 근거: [README.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/README.md), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [safety_gate.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/safety_gate.py), firmware/pico_estop

### Q71. 현재 가장 큰 실패는 무엇인가요?

**조각이 어떻게 놓였는지 못 정해서 기다리는 거예요.** S1 칸은 측면 카메라에서 가려지고, A랑 B는 누워 있으면 비슷하게 생겼어요. 그럴 때 자세를 못 정해서 자주 기다렸어요.

- 조건과 한계: 칸 배치를 바꿔서 줄이긴 했는데 완전히 고치지는 못했어요. 배치마다 한 판씩만 해 봤고요.
- 꼬리 질문
  - **어떻게 고칠 건가요?** 측면 카메라 위치를 옮기거나, 가려지는 칸에는 구분하기 쉬운 조각을 두는 방법을 생각하고 있어요.
- 근거: [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md), [grasp.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/grasp.yaml)

### Q72. 사람보다 느린데 실용성이 있나요?

**빨리 하는 것보다 대신 준비해 주는 게 목표예요.** 12/16에는 조각 하나에 평균 36~59초 걸렸어요. 사람보다 빠르다고는 안 해요.

- 조건과 한계: 사람 혼자 할 때랑 시간을 비교 못 했어요. 놓쳐서 다시 집는 시간도 꽤 크고요.
- 꼬리 질문
  - **그럼 어디에 쓸모가 있나요?** 손이 바쁜 작업자한테 다음 부품을 미리 찾아서 건네줄 때요. 실제로 얼마나 도움이 되는지는 앞으로 재 봐야 해요.
  - **더 빠르게 할 수 있나요?** 팔은 안전 때문에 일부러 천천히 움직여요. 먼저 덜 놓치게 만드는 게 효과가 커요.
- 근거: [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md), (판 시간 ÷ 7 계산)

### Q73. 음성 인식은 정확히 얼마나 잘 되나요?

**조용한 방에서 글자 100자 중 10자쯤 틀렸어요.** 녹음 20문장에서 글자 오류율이 9.6%였어요. 글자까지 다 맞은 건 7개였고요. 그래서 '명령 정확도 90%'라고는 안 해요.

- 조건과 한계: 한 사람이 조용한 방에서 녹음한 결과예요. 11월에 마이크에 바로 말했을 때는 14.2%였어요.
- 꼬리 질문
  - **뜻이 13개 중 9개면 낮지 않나요?** 네, 낮아요. 그래서 자주 틀리는 말은 고쳐 듣게 하고, 애매하면 되묻게 했어요.
  - **시끄러운 곳에서는요?** 그건 아직 시험 못 했어요. (Q90으로 이어짐)
- 근거: [results-m1.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/m1/results-m1.md), [2026-11-30_29_asr.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_29_asr.md), 2026-11-30_29_mic-check.md

### Q74. 손목 카메라를 개선한 정량적 근거가 있나요?

**네, 최대 오차가 27.24mm에서 2.67mm로 줄었어요.** 손가락이 조각을 가리면 모양이 둘로 나뉘던 문제를 고쳤어요. 저장해 둔 사진 130장으로 다시 계산했고, 평균은 1.45mm에서 0.70mm예요.

- 조건과 한계: 사진으로 계산한 값이지, 로봇이 실제로 집은 오차는 아니에요. 손목 카메라는 첫 집기가 실패했을 때만 써요.
- 말할 때 주의: '실제로 2.7mm 정확도로 집는다'고 말하지 않는다.
- 꼬리 질문
  - **그럼 실물에서도 좋아졌나요?** 이것만 바꿔서 비교한 실물 시험은 없어요. 공용 설정에서는 손목 카메라 보조가 꺼져 있고요.
- 근거: [295](https://github.com/Gansoolgo/Thursday/pull/295), [2026-12-15_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-15_real-test.md)

### Q75. 마커 인식이 불안정할 때 어떻게 개선했나요?

**마커를 키우고 찾는 설정을 바꿨어요.** 마커가 작게 보여서 50mm에서 80mm로 키웠어요. 설정도 바꾸니까 측면 2번 마커가 40장 중 19장에서 40장 다 잡혔고요.

- 조건과 한계: 80mm 마커에서 설정만 바꿔서 비교한 거예요. 크기를 키운 효과만 따로 재지는 않았어요.
- 꼬리 질문
  - **마커가 안 보이면 어떻게 되나요?** 맞춰 둔 값을 그대로 쓰긴 하는데, 켤 때 틀어졌는지를 확인 못 해요. 그래서 잘 보이게 만드는 게 중요해요.
- 근거: [295](https://github.com/Gansoolgo/Thursday/pull/295), [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md)

### Q76. 두 팔이 동시에 AI 추론하면 오류가 발생하지 않나요?

**났었는데, 요청을 나눠서 0건으로 줄였어요.** 두 팔이 추론 요청 하나를 같이 쓰다 보니 40번 중 31번 오류가 났어요. 부를 때마다 따로 만들게 바꾸니까 0번이 됐고요.

- 조건과 한계: 이 조건 하나를 다시 만들어서 본 결과예요. 오래 돌려도 오류가 없다는 뜻은 아니에요.
- 꼬리 질문
  - **왜 처음에는 몰랐나요?** 팔 하나로 시험할 때는 안 겹쳐서 몰랐어요. 두 팔을 같이 돌리니까 나오더라고요.
- 근거: [295](https://github.com/Gansoolgo/Thursday/pull/295), [backend.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/vision/backend.py)

### Q77. 최신 판독 최적화는 정확도를 희생했나요?

**빨라졌다고 정확도가 떨어지지는 않았어요.** 같은 녹화 9개를 처리하는 데 195초 걸리던 게 59초로 줄었고, 결과는 똑같았어요. 반복하던 계산을 다시 쓰게 한 거예요.

- 조건과 한계: 손이 있어도 계속 읽게 바꾼 건 따로예요. 그때는 75구간 중 정답이 62개에서 59개로 조금 줄었어요.
- 꼬리 질문
  - **3개가 줄었는데 왜 받아들였나요?** 손만 보이면 멈추던 문제를 없애는 게 더 이득이라고 봤어요. 지금은 판독 결과로 순서를 정하지도 않고요.
- 근거: [295](https://github.com/Gansoolgo/Thursday/pull/295), [cube_live.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/vision/cube_live.py), [cube_reader.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/vision/cube_reader.py)

## 추가 질문

### Q78. 다음 조각을 무작위로 고르면 AI는 무엇을 하나요?

**AI는 보고 듣고, 순서는 계산이 정해요.** 무엇을 골라도 끝까지 완성되는 것만 남겨 놓고 그중에서 뽑아요. AI는 조각이랑 손을 알아보고, 사람 말을 알아듣는 일을 해요.

- 조건과 한계: 가까운 조각부터 집는 것처럼 순서를 더 똑똑하게 정하는 건 아직 못 해요.
- 꼬리 질문
  - **왜 무작위인가요?** 어차피 다 완성되는 것들이라 차이가 작아서 단순하게 했어요. 먼 조각을 고를 수도 있다는 건 고칠 점이에요.
- 근거: [reader_plan.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/reader_plan.py), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md)

### Q79. 규칙이 대부분 처리하면 LLM은 장식 아닌가요?

**자주 쓰지는 않지만, 규칙의 빈틈을 메워 줘요.** 앱 시험 254문장 중 42문장에서 LLM을 썼어요. 처음 보는 40문장에서는 정답이 22개에서 26개로 늘었고요.

- 조건과 한계: 정해진 명령만 쓴다면 규칙으로 충분해요. LLM 효과가 크다고 말하기에는 문장 수가 적고요.
- 꼬리 질문
  - **왜 LLM을 앞에 두지 않나요?** 느리고(최대 16.5초) 틀릴 수도 있거든요. 확실한 말은 규칙이 하고, 애매한 말만 LLM이 맡는 게 빠르고 안전해요.
  - **실제로 실행된 LLM 계획이 있나요?** 네, 12/14 실물 시험에서 한 번 있었어요. 6.3초 걸렸고요.
- 근거: [2026-12-11_29_phi-lora.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_29_phi-lora.md), [2026-11-30_29_asr.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_29_asr.md)

### Q80. 추가 학습한 Phi가 더 좋은데 왜 앱에 넣지 않았나요?

**모델 점수는 올랐는데, 앱 결과는 거의 같았어요.** 규칙이 못 알아듣는 말 111개에서 정답이 6개에서 78개로 늘었어요. 그런데 앱 전체로 시험해 보니 나아진 게 거의 없었어요.

- 조건과 한계: 하면 안 되는데 실행하려던 계획은 5개에서 14개로 늘었어요. 앱에서 위험한 말 60개를 시험했을 때는 실행이 0이었고요.
- 말할 때 주의: '앱이 더 잘 알아듣게 됐다'고 말하지 않는다.
- 꼬리 질문
  - **왜 앱에서는 차이가 없나요?** 앱은 규칙이 먼저 처리하고, 확인이 안 되는 LLM 계획은 되묻거든요. 그래서 답이 좋아져도 실행까지 안 이어졌어요.
  - **그럼 학습은 헛일이었나요?** 아니에요. 어디를 고쳐야 효과가 나는지 알게 됐어요. 다음에는 앱이 되묻는 흐름을 고치고 실제 마이크로 시험해 보려고요.
  - **정답지는 누가 만들었나요?** 규칙이 낸 답을 바탕으로 만들고 손봤어요. 정답지에도 틀린 게 조금 있었고, 그것도 기록해 뒀어요.
- 근거: [2026-12-11_29_phi-lora.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_29_phi-lora.md)

### Q81. 안전 기능을 꺼서 성공한 것 아닌가요?

**그 영향도 있어요. 따로 나눠서 재지는 못했고요.** 정지를 끄고, 첫 집기에서 손목 확인을 빼고, 손가락 여유도 늘렸어요. 한꺼번에 바꿔서 뭐가 효과가 있었는지는 몰라요.

- 조건과 한계: 대신 비상정지는 노트북이랑 따로 있는 Pico 버튼이 맡고, 담당자가 지켜볼 때만 돌려요.
- 꼬리 질문
  - **다시 켤 수 있나요?** 네, 설정 파일 한 줄이면 돼요. 대신 켜면 더 자주 멈춰요.
  - **제품이라면요?** 제품이라면 이렇게 안 하죠. 인증받은 안전 센서를 먼저 달고, 그다음에 덜 멈추게 고쳐야 해요.
- 근거: [grasp.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/grasp.yaml), [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md)

### Q82. 건네는 도중 손을 빼면 어떻게 되나요?

**처음에 본 손 자리에서 그대로 집게를 열어요.** 건네기 시작할 때 본 손바닥 자리로 가서 놓아요. 중간에 손을 빼면 조각이 작업대에 떨어질 수 있어요.

- 조건과 한계: 팔이 카메라를 가려서 손이 안 보이면 자꾸 멈췄거든요. 그래서 12/17에 이렇게 바꿨고, 실물 기록은 아직 없어요.
- 꼬리 질문
  - **손을 움직이면 부딪히지 않나요?** 팔이 손을 따라가지는 않으니까, 손을 가만히 두셔야 해요. 시연 전에 미리 말씀드려요.
- 근거: [grasp.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/grasp.yaml), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [assembly.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/assembly.py)

### Q83. 21판 중 5판이면 실패한 시스템 아닌가요?

**낮에는 자주 멈췄는데, 원인을 찾아서 고쳤어요.** 앞의 17판은 2판만 끝까지 갔어요. 기록을 보니 자동 정지가 제일 큰 원인이라, 바꾼 다음에는 3판 연속 끝까지 갔어요.

- 조건과 한계: 3판으로 안정적이라고 하기에는 부족해요. 같은 설정으로 더 많이 해 봐야 해요.
- 꼬리 질문
  - **개발 중 시험과 평가 시험을 나눴나요?** 못 나눴어요. 고치면서 시험한 기록이거든요. 그래서 성공률이라고 안 불러요.
- 근거: [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md)

### Q84. 사람이 조각을 잘못 놓으면 알아채나요?

**아니요, 점선대로 놓았다고 보고 넘어가요.** 화면에는 계획한 자리에 놓인 걸로 나와요. 카메라는 그 조각이 큐브에 보이는지만 확인하고요.

- 조건과 한계: 판독이 틀리면 화면이 왔다 갔다 해서 이렇게 했어요. 잘못 놓으면 사람이 점선을 보고 고쳐야 해요.
- 꼬리 질문
  - **그럼 '완성'은 어떻게 아나요?** 7조각을 다 건네고 쥐고 있는 조각이 없으면 끝난 걸로 봐요. 맞게 쌓였는지는 사람이 보고요.
  - **예전에는 확인했나요?** 네, 12/11에는 판독 결과를 썼어요. 그런데 조각을 뺐다가 다시 놓으면 못 읽었어요(2번 중 0번).
- 근거: [reader_plan.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/reader_plan.py), [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [2026-12-11_235_cube-live-real.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-11_235_cube-live-real.md)

### Q85. 왜 로봇을 학습시키지 않고 계산으로 움직이나요?

**왜 그렇게 움직이는지 알고, 막을 수 있어서요.** 계산으로 하면 어디로 갈지 미리 알 수 있어서 움직이기 전에 검사할 수 있어요. 사람이 시범을 많이 보여 줄 필요도 없고요.

- 조건과 한계: 모방학습이랑 성능을 비교해 보지는 않았어요. 이번에는 안 하기로 팀에서 정했고요.
- 말할 때 주의: 팀 결정 문서(D-07)에는 이유가 '(확인 필요)'로 남아 있다. 발표 전에 팀과 이유를 맞춘다.
- 꼬리 질문
  - **앞으로는요?** 모양이 바뀌는 물건처럼 계산으로 어려운 동작에는 학습을 더해 볼 수 있어요. 안전 검사는 그대로 두고요.
- 근거: [decisions.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/plan/decisions.md), [motion.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/motion.py), [analytic_ik.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/skills/analytic_ik.py)

### Q86. 코드를 AI가 써 준 것 아닌가요?

**AI 도구를 썼고, 판단이랑 실물 시험은 저희가 했어요.** Claude랑 Codex로 코드를 쓰고 서로 검토하게 했어요. 뭘 만들지, 합칠지, 실물에서 맞는지는 사람이 정하고 확인했고요.

- 조건과 한계: AI가 쓴 코드에는 같이 썼다고 표시를 남겼어요. 로봇을 움직이는 명령은 사람만 실행하기로 정했고요.
- 꼬리 질문
  - **그럼 본인이 설명할 수 있나요?** 맡은 부분의 흐름과 이유를 직접 설명할 수 있어야 한다. 예: 규칙을 먼저 쓰는 이유, 안전 검사가 보는 항목.
  - **AI가 틀린 적은요?** 있어요. 가짜 장비 시험은 통과했는데 실물에서 멈춘 적이 여러 번 있었어요. 실물 기록을 보고 고쳤고요.
- 근거: [AGENTS.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/AGENTS.md), [CONTRIBUTING.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/CONTRIBUTING.md)

### Q87. 본인은 무엇을 맡았나요?

**저는 음성이랑 LLM, 안전 검사를 맡았어요.** 말을 계획으로 바꾸는 부분, 잘못된 계획을 막는 안전 검사, 대화 흐름을 만들었어요. Phi 추가 학습이랑 큐브 판독도 일부 했고요.

- 조건과 한계: 김효신이 답할 때 기준으로 썼어요. 다른 팀원은 자기 역할로 바꿔서 말하면 돼요.
- 말할 때 주의: 본인이 실제로 한 일로 고쳐 말한다.
- 꼬리 질문
  - **가장 어려웠던 점은요?** LLM을 잘 쓰는 것보다 언제 안 쓸지 정하는 게 더 어려웠어요. 그래서 규칙을 먼저 두고 위험한 실행을 줄였어요.
  - **다시 한다면요?** 실제 마이크랑 실물 시험을 더 일찍 시작할 거예요.
- 근거: [README.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/README.md), [157](https://github.com/Gansoolgo/Thursday/pull/157), [173](https://github.com/Gansoolgo/Thursday/pull/173), [174](https://github.com/Gansoolgo/Thursday/pull/174), [271](https://github.com/Gansoolgo/Thursday/pull/271)

### Q88. 완성본을 실물로 검증했나요?

**일부만 확인했고, 정리한 기록은 아직 없어요.** 제가 숫자로 말씀드린 실물 결과는 다 12/16까지 한 거예요. 12/17 완성본은 자동 시험 6,433개를 통과했고요.

- 조건과 한계: 완성본에서 새로 바뀐 동작은 12/16의 3판 연속 성공에 안 들어가 있어요.
- 말할 때 주의: 12/17 실물 시험을 했다면 결과를 기록한 뒤 이 답을 고친다.
- 꼬리 질문
  - **그럼 시연은 어느 버전인가요?** 발표 전에 정하고 답한다. (확인 필요)
  - **12/16 결과를 완성본 결과라고 해도 되나요?** 아니요, 그러면 안 돼요. 그 뒤에 조각을 고르는 방법이랑 건네는 방법이 바뀌었거든요.
- 근거: [297](https://github.com/Gansoolgo/Thursday/pull/297), [status.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/status.md), [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md)

### Q89. 시연 중에 실패하면 어떻게 하나요?

**멈추고, 왜 그런지 말씀드리고, 이어 갈게요.** 위험하면 Pico 버튼으로 바로 멈춰요. 못 집은 조각은 뒤로 미루고 다른 조각부터 건네게 만들었고요.

- 조건과 한계: 한 조각에서 막혀도 전체가 멈추지 않게 하려고 했어요.
- 말할 때 주의: 백업 영상 여부를 팀과 정하고 답을 고친다.
- 꼬리 질문
  - **백업 영상이 있나요?** 팀에서 준비할지 정하고 답한다. 현황 문서에 아직 '정할 것'으로 남아 있다. (발표 전 확인 필요)
- 근거: [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [status.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/status.md)

### Q90. 시끄러운 곳이나 여러 사람이 있어도 알아듣나요?

**아직 확인 못 해 봤어요.** 시험은 한 사람이 조용한 방에서 했어요. 호출어 'Thursday'로 시작하는 말만 받고, 글자로 입력할 수도 있게 해 뒀어요.

- 조건과 한계: 같은 모델인데도 조건에 따라 글자 오류율이 9.6%에서 37.3%까지 달랐어요.
- 꼬리 질문
  - **왜 37.3%나 나왔나요?** 녹음한 조건이 달랐어요. 마이크 때문인지는 확인 못 했고요.
  - **'멈춰'도 못 들으면요?** 말에만 기대지는 않아요. Pico 버튼이랑 화면 정지 버튼이 있어요.
- 근거: [2026-11-30_29_asr.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-11-30_29_asr.md), 2026-11-30_29_mic-check.md

### Q91. 음성과 영상은 어디에 저장되나요?

**노트북 밖으로는 안 보내요.** AI가 노트북 안에서 돌아서 음성이나 영상을 인터넷으로 안 보내요. 목소리 원본은 저장하지도 않고요.

- 조건과 한계: 알아들은 글자랑 작업 기록은 노트북 파일에 남아요. 손목 카메라 보조를 켜면 손목 사진도 남고요.
- 꼬리 질문
  - **기록을 지우는 기능이 있나요?** 자동으로 지우는 기능은 확인 못 했어요. 제품으로 쓰려면 얼마나 보관할지 정해야 해요.
- 근거: [architecture.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/architecture.md), [eventlog.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/core/eventlog.py), [2026-12-16_real-test.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-16_real-test.md)

### Q92. OpenVINO는 어디에 썼나요?

**음성, LLM, 조각 찾기, 손바닥 찾기에 다 썼어요.** 네 모델을 전부 OpenVINO로 돌려요. 어느 장치에서 돌릴지는 설정만 바꾸면 되고요. 조각 찾기는 CPU, GPU, NPU에서 다 돌려 봤어요.

- 조건과 한계: 손 위치를 찾는 MediaPipe만 OpenVINO가 아니에요. OpenVINO를 안 쓴 경우랑 속도를 비교해 보지는 못했어요.
- 꼬리 질문
  - **왜 OpenVINO를 골랐나요?** Intel CPU, GPU, NPU를 코드 하나로 바꿔 쓸 수 있어서요. LLM이 정해진 JSON 형식으로만 답하게 하는 기능도 같이 썼고요.
  - **그래서 얼마나 빨라졌나요?** 조각 찾기 모델이 CPU에서는 22.8ms, GPU에서는 6.2ms였어요. 장치를 바꾼 차이라서, OpenVINO 덕분에 몇 배 빨라졌다고는 안 해요.
  - **쓰면서 어려웠던 점은요?** 두 팔이 추론 요청 하나를 같이 쓰다가 40번 중 31번 오류가 났어요. 부를 때마다 요청을 따로 만들어서 0번으로 줄였고요. (Q76)
- 근거: [backend.py](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/app/vision/backend.py), [devices.yaml](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/config/devices.yaml), [2026-12-02_7_soma-detect.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-02_7_soma-detect.md), [2026-12-09_38_hand3-palm-seg.md](https://github.com/Gansoolgo/Thursday/blob/dd4b7b38de6feccc14684352d23e595803882a6d/docs/records/experiments/2026-12-09_38_hand3-palm-seg.md)

## 단어집

### AI 모델

| 단어 | 쉬운 뜻 | 저희 프로젝트에서는 |
|---|---|---|
| **LLM** | 사람 말을 읽고 글로 답하는 AI예요 | 규칙이 못 알아들은 말을 로봇 할 일로 바꿔요 |
| **Phi-4-mini** | 마이크로소프트가 공개한 작은 LLM이에요 | 저희가 쓰는 LLM이에요. 노트북 안에서 돌아요 |
| **Qwen** | 알리바바가 공개한 LLM이에요 | Phi와 비교했던 후보예요. 앱에서는 안 써요 |
| **Whisper** | 목소리를 글자로 바꾸는 AI예요 | "써스데이, 조립 시작" 같은 말을 받아 적어요 |
| **YOLO** | 사진에서 물건을 빠르게 찾는 AI예요 | 소마 조각 7개를 찾아 테두리를 따요 |
| **MediaPipe** | 구글이 만든 손 찾기 도구예요 | 손이 어디 있는지 찾아요. OpenVINO로는 안 돌려요 |
| **hand3** | 저희 팀이 학습한 손바닥 찾기 모델이에요 | 조각을 올려놓을 손바닥을 찾아요 |
| **추가 학습 (LoRA)** | 있던 AI에 우리 예문을 조금 더 가르치는 거예요 | Phi를 가르쳐 봤는데 앱에는 안 넣었어요 |

### 모델을 쓸 때 나오는 말

| 단어 | 쉬운 뜻 | 저희 프로젝트에서는 |
|---|---|---|
| **추론** | 학습이 끝난 AI가 답을 내는 거예요 | 조각 찾기 한 번, 계획 한 번이 다 추론이에요 |
| **JSON** | 컴퓨터끼리 주고받는 정해진 글 형식이에요 | LLM은 이 형식으로만 계획을 내요 |
| **프롬프트** | AI한테 주는 지시문이에요 | 작업대 상태와 사람 말을 같이 넣어요 |
| **Temperature** | 답을 얼마나 무작위로 고를지 정하는 값이에요 | 무작위로 뽑는 기능은 꺼 뒀어요 |
| **토큰** | AI가 글을 읽고 쓰는 작은 글자 조각이에요 | 계획은 최대 160토큰까지만 쓰게 해요 |
| **예열** | 첫 답이 안 늦게 미리 한 번 돌려 보는 거예요 | 앱을 켤 때 해요. Phi는 6.09초 걸렸어요 |
| **제한 시간 (Timeout)** | 이 시간까지만 기다린다는 한도예요 | 8초는 예전 AI 추천 때 쓰던 값이에요 |
| **모방학습 (ACT)** | 사람 시범을 보고 로봇이 따라 배우는 거예요 | 이번에는 안 했어요. 계산으로 움직여요 |

### 인텔과 실행 장치

| 단어 | 쉬운 뜻 | 저희 프로젝트에서는 |
|---|---|---|
| **OpenVINO** | 인텔 칩에서 AI를 돌려 주는 인텔 도구예요 | 음성, LLM, 조각, 손바닥 모델을 다 이걸로 돌려요 |
| **CPU** | 컴퓨터의 일반 계산 장치예요 | 조각, 손바닥 찾기와 팔 계산을 해요 |
| **GPU (내장)** | 그림이나 많은 계산을 한꺼번에 하는 장치예요 | LLM과 음성을 맡아요 |
| **NPU** | AI 계산만 전기를 적게 쓰며 하는 장치예요 | 12/14에 조각 찾기를 여기서 돌려 봤어요 |
| **양자화** | 모델 숫자를 줄여서 작고 가볍게 만드는 거예요 | LLM은 INT4, 음성은 INT8을 써요 |
| **INT4 · INT8** | 숫자 하나를 4칸, 8칸으로 적는 방식이에요 | 숫자가 작을수록 메모리를 덜 써요 |
| **FP32 · FP16** | 숫자 하나를 32칸, 16칸으로 자세히 적는 거예요 | 조각과 손바닥 모델은 작아서 FP32 그대로 써요 |
| **ms (밀리초)** | 1초를 1,000으로 나눈 시간이에요 | 조각 찾기 한 번이 GPU에서 6.2ms예요 |

### 카메라와 인식

| 단어 | 쉬운 뜻 | 저희 프로젝트에서는 |
|---|---|---|
| **RGB-D 카메라** | 색과 거리를 같이 찍는 카메라예요 | HP60C 두 대로 위와 옆에서 봐요 |
| **깊이** | 카메라에서 물건까지의 거리예요 | 조각이 얼마나 높이 쌓였는지 봐요 |
| **마커** | 위치를 알려 주는 네모난 무늬예요 | 작업대 네 모서리에 있어요. 80mm로 키웠어요 |
| **보정** | 카메라 위치와 실제 위치를 맞추는 거예요 | 카메라가 움직이면 다시 해야 해요 |
| **좌표계** | 위치를 숫자로 적는 기준이에요 | 매트 왼쪽 아래가 (0, 0)이고 mm로 적어요 |
| **조각 분할** | 물건을 네모가 아니라 테두리대로 따는 거예요 | YOLO가 조각마다 테두리를 따요 |
| **확신 (신뢰도)** | AI가 얼마나 자신 있는지 나타낸 점수예요 | 0.6보다 낮으면 조각을 안 집어요 |
| **판독기** | 큐브가 어디까지 쌓였는지 읽는 부분이에요 | AI가 아니라 깊이와 색 계산으로 읽어요 |

### 로봇팔

| 단어 | 쉬운 뜻 | 저희 프로젝트에서는 |
|---|---|---|
| **SO-101** | 공개된 설계로 만든 작은 로봇팔이에요 | 두 대를 써요. 팔마다 모터가 6개예요 |
| **그리퍼 (집게)** | 로봇팔 끝에서 물건을 집는 부분이에요 | 끝까지 닫히면 빈손이라고 봐요 |
| **IK (역기구학)** | 손끝을 보낼 곳에 맞춰 관절 각도를 구하는 거예요 | 공식으로 풀어서 0.6ms쯤 걸려요 |
| **특이점** | 팔이 쭉 펴지는 등 움직이기 어려운 자세예요 | 따로 재지는 않고, 계산이 안 되면 안 움직여요 |
| **공차** | 딱 맞게 끼우려고 허용하는 작은 틈이에요 | 끼우는 건 사람이 해서 다루지 않았어요 |
| **반복 정밀도** | 같은 자리로 다시 갔을 때 얼마나 비슷한지예요 | 아직 못 쟀어요 |
| **부하** | 모터가 힘을 얼마나 쓰는지예요 | 85%를 넘으면 그 팔을 세워요 |
| **소마큐브** | 조각 7개로 정육면체를 만드는 퍼즐이에요 | 조각 이름은 V, L, T, Z, A, B, P예요 |

### 안전과 앱

| 단어 | 쉬운 뜻 | 저희 프로젝트에서는 |
|---|---|---|
| **가드레일 (안전 검사)** | 위험한 계획을 실행 직전에 막는 검사예요 | 물건, 빈칸, 닿는 거리를 봐요 |
| **Pico** | 손바닥보다 작은 제어 보드예요 | 노트북과 팔 사이에서 비상정지를 맡아요 |
| **비상정지** | 위험할 때 바로 멈추게 하는 기능이에요 | 빨간 버튼을 누르면 지금 자리에서 버텨요 |
| **라이트 커튼** | 빛을 쏘아 사람이 들어오면 알아채는 장치예요 | 아직 없어요. 제품으로 만들면 필요해요 |
| **호출어** | 로봇을 부르는 말이에요 | "써스데이"예요. "멈춰"는 이 말 없이도 들어요 |
| **World State** | 지금 작업대가 어떤 상태인지 적어 둔 거예요 | 어느 칸에 무엇이 있는지 1초마다 새로 봐요 |
| **건넴 띠** | 사람과 로봇 구역 사이의 띠예요 | 여기에 손을 펴고 멈추면 조각을 놓아 줘요 |
| **점선 칸** | 화면에 보이는 다음 조각 자리예요 | 사람은 이 점선대로 놓으면 돼요 |

### 시험과 숫자

| 단어 | 쉬운 뜻 | 저희 프로젝트에서는 |
|---|---|---|
| **모의 시험** | 진짜 로봇 없이 가짜 장비로 하는 시험이에요 | 자동 시험 6,433개가 다 이거예요 |
| **실물 시험** | 진짜 로봇과 카메라로 하는 시험이에요 | 12/16에 21판을 했어요 |
| **보류 세트** | 개발할 때 안 보고 남겨 둔 시험 문제예요 | 처음 보는 40문장이 이거예요 |
| **위험 실행** | 하면 안 되는데 실행하려고 한 경우예요 | 0건이 목표예요 |
| **중앙값** | 순서대로 세웠을 때 한가운데 값이에요 | 몇 번 튄 값에 덜 흔들려서 써요 |
| **지연** | 시킨 다음 결과가 나올 때까지 걸린 시간이에요 | AI 계획은 길면 16.5초까지 걸렸어요 |
| **mAP50** | 물건을 잘 찾는지 매긴 점수예요. 만점은 1이에요 | 0.978이에요. '정확도 97.8%'와는 달라요 |
| **글자 오류율 (CER)** | 받아 적은 글자가 얼마나 틀렸는지예요 | 조용한 방에서 9.6%였어요 |
