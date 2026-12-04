# 실험 기록: 말(글자 · 음성) → 계획 → 안전 검사 → 건네기 Skill → 팔 1 을 한 번에 (손으로 쓴 World State)

결론: "T 조각 줘" 한 문장(글자 1회 · 음성 1회)이 계획 · 안전 검사 · hand_over Skill 을 거쳐 팔 1 이 T 조각을 전달 칸 H1 에 실제로 놓았다 (2회 모두 성공, 실행 22~24초). 비전(#14) 대신 손으로 쓴 World State 를 썼다.

- 결과: 성공 (2 / 2)
- 날짜: 2026-12-04
- 작성자: (확인 필요)
- 관련 Issue: #180, #10, #14

## 1. 무엇을 알고 싶었나

최종 시나리오의 비전 앞 단계까지(말 → 계획 → Gate → Skill → 팔)가 실제 팔로 끝까지 도는가. 음성 입력으로도 되는가. 비전(#14)은 아직 없어 World State 를 손으로 써서 넣었다.

## 2. 결과

| 조건 | 시도 | 성공 | 시간 | 기준 |
|---|---|---|---|---|
| 글자 입력, T 조각 (칸 3, 방향 0°) → H1, 팔 1 | 1 | 1 | 실행 23.9초 | 조각이 H1 칸 안 (눈으로 확인) |
| 음성 입력, 같은 조건 | 1 | 1 | 인식 5.7초 + 실행 22.3초 | 같음 |

- 계획: 두 번 모두 규칙 계획(rule)이 처리, 4 · 8 ms. 계획 모델(Phi-4-mini)은 이 문장에서 쓰이지 않았다.
- 안전 검사: OK, `soma_t` → `soma_t_0`.
- Skill 결과: `HOLD STATE_INVALID`, `run_status: DONE`. 놓은 뒤 카메라로 다시 볼 수 없어(`verified: False`) 나온 HOLD 이고, 예상한 값이다.
- 놓인 자리: 전달 칸 안 (사람이 눈으로 확인).
- 음성: 터미널 `--voice` (4초 녹음 → Whisper). 성공한 회차 인식 "티 조각 줘". 그 전 회차는 "티 조각초" 로 들려 계획이 ASK(되묻기)로 끝났고 팔은 움직이지 않았다. 인식이 맞은 또 한 회차는 확인 질문에 y 를 넣지 않아 실행하지 않았다.
- 사진·영상: (확인 필요)

## 3. 잘 안 된 것과 원인

- 한방 자율 모드에서는 음성 입력을 쓰지 못했다: "T 조각 줘" 가 "티 소각초" · "피 조각조" 로 인식되어 REJECT · ASK 로 끝났다 (#29).
- 한방 자율 모드는 시작 전 점검에서 계획 모델이 없어 막혔다 (#174 로 Phi-4-mini 로 바뀐 뒤 이 PC 에 안 받았음). 받은 뒤 켜졌다.
- 한방 venv 에 `openvino-genai` 가 없어 음성 인식이 `ModuleNotFoundError` 로 멈췄다. requirements.txt 버전으로 설치해 풀었다.
- 위 이유로 결국 한방 대신 터미널 스크립트(`spikes/c_run.py`)로 실행했다.
- 손 감지(위 카메라)는 다른 팀원이 카메라를 써서 끄고 했다. 사람이 옆에서 Ctrl+C 를 준비했다.
- 옮기는 동안 집게 값이 두 번 다 5 만큼 더 닫혔다 (12.7 → 7.7, 12.6 → 7.6). 조각은 떨어지지 않았지만 미끄러졌는지는 확인하지 못했다.

## 4. 다음 할 일

- 같은 흐름을 반복해 성공률을 본다 (이번은 2회).
- World State 를 비전(#14) 결과로 바꿔 다시 한다.
- 손 감지(위 카메라)를 켜고 한방 자율 모드로 다시 한다.
- 음성 인식 정확도(#29): "T 조각 줘" 같은 짧은 문장의 인식을 본다.

---

## 부록

### 환경
| 항목 | 값 |
|---|---|
| 장치 | 노트북 (Intel Core Ultra 5 225H) |
| OS | Windows 11 |
| 코드 | 로컬 시험 브랜치 `test/c-hand-world` = origin/main d6de278 + PR #182(`feature/10-pick-place-skill` ca9c600) + PR #181(`feature/180-skill-connect` 398f423) + 시험용 수정 (push 안 함) |
| 계획 모델 | OpenVINO/Phi-4-mini-instruct-int4-ov (이번 문장은 규칙 계획이 처리) |
| 팔 | 팔로워 1 (`follower_1`, COM6). 팔로워 2 는 쓰지 않음 (확인 범위 없음) |
| 카메라 | 없음 (손 감지 끔) |
| 전달 칸 H1 | 가운데 (45, 145), 50 × 50 mm — `config/handover_poses.yaml` 의 12/04 가르친 자세 기준 칸 |

### 방법

1. T 조각을 칸 3 에 방향 0° 로 놓음: 가로줄 세 칸 x 97.5~172.5 · y 276~301, 튀어나온 칸은 로봇 쪽 (x 122.5~147.5 · y 301~326). World State 파일 `samples/world_state_c.json` (pose_mm [135, 295, 12.5], yaw 0).
2. 팔 1 을 매트 확인 범위 위에 두고 실행.

```powershell
cd "C:\Users\lenovo\Desktop\인텔교육\11_최종 프로젝트\Thursday-c"
..\Thursday\.venv\Scripts\python.exe spikes\c_run.py --text "T 조각 줘"
```

### 출력 원문 (요약 없이)

```
1) 계획 (soma · 모델 OpenVINO/Phi-4-mini-instruct-int4-ov) …
   4 ms · 경로 rule
   {"decision": "act", "steps": [{"skill": "hand_over", "args": {"object_id": "soma_t"}}], "question": null, "reply": "전달", "task_id": null}
2) 안전 검사: OK  — 통과 — 실행할 수 있어요
   검사한 계획: [{"skill": "hand_over", "object_id": "soma_t_0", "slot_id": null}]
3) 팔 연결 COM6 … 연결됨
   지금 관절값 [-32.0, 29.2, -16.3, 86.5, -36.3, 39.7]
  동작 계획: follower_1 → H1
    · 가르친 칸 위 손끝 136mm (조각 최저 115mm) · 놓는 자세 손끝 29mm (조각 최저 7mm)
    · 출발→A 위: 가장 낮은 곳 24mm
    · A 위→들어 올리기: 가장 낮은 곳 50mm
    · 들어 올린 자세→전달 칸 위: 가장 낮은 곳 79mm
    · 전달 칸 위→놓는 자세: 가장 낮은 곳 7mm
    · 놓는 자세→전달 칸 위 (빈 집게): 가장 낮은 곳 29mm
    · 전달 칸 위→A 위 (돌아오기): 가장 낮은 곳 50mm
4) 실행 중 … (Ctrl+C = 정지)
   hand_over(soma_t_0) → HOLD STATE_INVALID
     arm: follower_1
     placed_on: H1
     grasp_yaw_deg: 0.0
     grasp_cells: [[1, 1, 0]]
     taught_place: True
     run_status: DONE
     run_at: 확인 범위로 돌아오기 (A 위)
     run_message: 쥔 집게 12.7 → 옮기는 동안 7.7
     duration_s: 23.87597894668579
     verified: False
```

### 음성 회차 출력 원문

```
   들음: "티 조각 줘" (5728 ms)
1) 계획 (soma · 모델 OpenVINO/Phi-4-mini-instruct-int4-ov) …
   8 ms · 경로 rule
   {"decision": "act", "steps": [{"skill": "hand_over", "args": {"object_id": "soma_t"}}], "question": null, "reply": "전달", "task_id": null}
2) 안전 검사: OK  — 통과 — 실행할 수 있어요
   검사한 계획: [{"skill": "hand_over", "object_id": "soma_t_0", "slot_id": null}]
3) 팔 연결 COM6 … 연결됨
   지금 관절값 [-31.6, 9.8, 6.9, 86.1, -22.8, 39.8]
  동작 계획: follower_1 → H1
    · 출발→A 위: 가장 낮은 곳 37mm
4) 실행 중 … (Ctrl+C = 정지)
   hand_over(soma_t_0) → HOLD STATE_INVALID
     placed_on: H1
     run_status: DONE
     run_message: 쥔 집게 12.6 → 옮기는 동안 7.6
     duration_s: 22.278863668441772
     verified: False
```

```powershell
..\Thursday\.venv\Scripts\python.exe spikes\c_run.py --voice
```

실패 회차 (인식 "티 조각초" (6553 ms) → 계획 ASK AMBIGUOUS "어떤 동작을 할지 요청 전체를 다시 말씀해 주세요." → 실행 안 함)
