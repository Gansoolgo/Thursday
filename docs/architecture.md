# 시스템 아키텍처 (High Level Design)

결론: 말을 계획(JSON)으로 바꾸고, 가드레일이 검사한 뒤에만 Skill로 SO-101을 움직이고, 카메라로 결과를 확인한다. 이 흐름을 실제로 돌리는 앱은 한방 v2이고, 10장에 정리했다.

- 흐름: 말 → 계획(규칙 + 로컬 LLM, JSON) → 가드레일 → 로봇 실행 → 카메라로 확인.
- 사람이 시킨 일은 가드레일을 통과하면 바로 실행한다. 로봇이 먼저 하는 일과 가드레일 되묻기만 사람에게 묻는다.
- AI가 판단하는 부분(계획기, 인식)과 결정론적으로 계산·검사하는 부분(좌표, 정리 계산, 가드레일, 실행)을 분리한다.
- 모든 계산은 노트북 한 대에서 한다. 계획 LLM과 음성 인식은 iGPU에서, 조각 분할과 손 감지는 CPU에서 돈다 (2장).

낯선 말은 [용어집](guide/glossary.md)에 있다.

> 상태: 초안 v0.4 (2026-12-10). 1~9장은 시스템 전체 그림이고, 10장은 한방 v2 코드를 읽고 쓴 것이다.

## 목차
1. [전체 구조](#1-전체-구조)
2. [장치 배치 (Deployment)](#2-장치-배치-deployment)
3. [모듈별 역할](#3-모듈별-역할)
4. [클래스 다이어그램: 공통 데이터와 Skill](#4-클래스-다이어그램-공통-데이터와-skill)
5. [시퀀스 다이어그램](#5-시퀀스-다이어그램)
6. [상태 다이어그램: 두뇌 상태](#6-상태-다이어그램-두뇌-상태)
7. [범용성을 만드는 구조](#7-범용성을-만드는-구조)
8. [안전 설계](#8-안전-설계)
9. [폴더 구조](#9-폴더-구조)
10. [한방 v2 앱 흐름](#10-한방-v2-앱-흐름)

---

## 1. 전체 구조

입력 → 이해 → 계획 → 검증 → 실행 → 확인의 닫힌 루프다. AI가 판단하는 부분(주황)과 결정론적으로 계산·검사하는 부분(파랑)을 나눴다.

```mermaid
flowchart TD
    subgraph Input[입력]
        U["사용자 말<br/>호출어 써스데이 상시 듣기 · 백업: 글자 칸"]
        C[깊이 카메라 HP60C 2대<br/>+ 손목 카메라 2대]
    end

    subgraph Perception[인식]
        V["조각 분할<br/>학습한 YOLO26n-seg models/soma_seg + OpenVINO"]
        HD[손 감지<br/>MediaPipe · 손 구역]
        K[좌표 변환<br/>픽셀 → 작업대 mm]
    end

    subgraph Knowledge[지식]
        M["물건 목록 · 칸<br/>config/worlds/soma.yaml · slots_soma.yaml"]
        R["Skill Registry<br/>config/safety.yaml skills"]
        H[("사용 기록<br/>logs/hanbang2/날짜.jsonl")]
    end

    WS[(World State<br/>물건 · 칸 · 팔 · 손 · 안전 상태)]

    subgraph Brain[계획]
        P[계획기<br/>규칙 + 로컬 LLM · JSON 출력]
        O[정리 계산<br/>팔 이동 거리 합 최소]
    end

    G{검증 계층<br/>가드레일}

    subgraph Act[실행]
        A[두뇌 · 장치 모음<br/>팔별 작업 스레드]
        IK[IK 집기 · 놓기<br/>app/skills/motion · ik]
        ARM[SO-101 팔로워 2대]
    end

    F[결과 확인<br/>놓은 뒤 새 화면으로 확인]

    U --> P
    C --> V --> K --> WS
    C --> HD --> WS
    M --> P
    R --> P
    WS --> P
    WS --> O
    P -->|계획 JSON| G
    O -->|옮길 단계| G
    G -->|통과| A --> IK --> ARM
    G -->|거절 · 되묻기| U
    ARM --> F
    C --> F
    F --> WS
    F -->|기록| H

    classDef ai fill:#ffe5cc,stroke:#e67e22
    classDef det fill:#dbeafe,stroke:#2563eb
    class P,V,HD ai
    class K,O,G,A,IK,F det
```

- 사용 기록은 한방 v2의 사건 기록(`app/core/eventlog.py`)이다. 정리 계산은 아직 사용 기록을 쓰지 않는다.
- 정리 계산은 `app/core/layout.py`이고, 기준은 팔이 움직이는 거리의 합이다.

## 2. 장치 배치 (Deployment)

모든 계산은 Intel 노트북 한 대에서 한다. 인터넷은 쓰지 않는다. 추론 장치는 `config/devices.yaml`의 `inference`에서 읽는다.

```mermaid
flowchart LR
    subgraph PC[Intel Core Ultra 5 225H 노트북]
        subgraph CPU[CPU]
            APP[한방 v2 앱 · 두뇌 · 가드레일<br/>정리 계산 · IK 계산]
            SEG[조각 분할<br/>YOLO26n-seg · OpenVINO]
            HAND[손 감지<br/>MediaPipe]
        end
        subgraph GPU[iGPU]
            LLM[계획 LLM<br/>Phi-4-mini-instruct int4 · OpenVINO GenAI]
            ASR[음성 인식<br/>Whisper large-v3-turbo int8 · OpenVINO GenAI]
        end
        UI["한방 v2 화면 서버<br/>127.0.0.1:8502 · 브라우저 또는 바탕화면 앱"]
    end
    CAM[HP60C 깊이 카메라 ×2<br/>위 · 측면] -->|USB| PC
    WCAM[손목 카메라 ×2] -->|USB| PC
    MIC[노트북 마이크 · 스피커] --> PC
    PC -->|USB 직렬| ARM[SO-101 팔로워 ×2]
    ESTOP[비상 정지 버튼 · Pico] -->|상태 읽기만| PC
```

| 장치 | 맡는 일 | 정하는 곳 |
|---|---|---|
| iGPU | 계획 LLM | `inference.llm: GPU` |
| iGPU | 음성 인식 Whisper | `inference.asr: GPU` |
| CPU | 조각 분할 | `inference.soma_seg` 없음 → 코드 기본값 CPU (`app/vision/world_state.py`) |
| CPU | 손 감지 | MediaPipe 기본값 (코드에서 장치를 정하지 않음) |
| CPU | 앱 · 두뇌 · 가드레일 · IK | 따로 정하지 않음 |
| NPU | 쓰지 않음 | `inference`에 NPU 배정 없음 |

## 3. 모듈별 역할

| 모듈 | 하는 일 | 하지 않는 일 |
|---|---|---|
| 인식 `app/vision/` | 조각 종류·위치, 픽셀 → 작업대 좌표, 칸 점유, 손 위치 | 학습하지 않은 물건의 신뢰성 보장 |
| 계획기 `app/core/planner.py` | 말 해석, Skill 조합 계획(JSON), 모호하면 질문 | 모터 명령, 안전 규칙 변경 |
| 말 대답 `app/core/answer.py` | 질문 · 인사에 말로만 대답 | 계획, 팔 움직이기 |
| 정리 계산 `app/core/layout.py` | 칸 밖 · 전달 칸 조각을 빈 수납칸에 배정 | 자연어 해석, 팔 움직이기 |
| 가드레일 `app/core/safety_gate.py` | 스키마·대상 존재·칸·닿는 범위·재시도 횟수 검사 | 계획 수정 (거절·되묻기만) |
| 두뇌 `app/core/brain.py` | 말 나누기, 확인, 실행 시작, 손 정지, 결과 기록 | 모터 직접 만지기 |
| 장치 모음 `app/hw/hub.py` | 팔·카메라 연결, 팔별 작업 스레드, ■ 정지 | 판단 |
| Skill · IK `app/skills/` | 목표 좌표로 집기·놓기, 저속·확인 범위 제한, 놓은 뒤 결과 확인 | 판단 |

## 4. 클래스 다이어그램: 공통 데이터와 Skill

모듈 사이에 주고받는 데이터 형식이다. 코드는 `app/core/types.py`이고, 필드·JSON 스키마·실패 코드 상세는 [interfaces.md](interfaces.md)에 있다.

```mermaid
classDiagram
    class WorldState {
        +str scene_id
        +float timestamp
        +List~ObjectInfo~ objects
        +Dict~Slot~ slots
        +Dict~RobotState~ robots
        +List~HandInfo~ hands
        +SafetyState safety
        +bool valid
    }
    class ObjectInfo {
        +str id
        +str cls
        +float confidence
        +Tuple pose_mm
        +Optional~float~ yaw_deg
        +Optional~str~ slot_id
    }
    class Slot {
        +str id
        +str zone
        +Tuple center_mm
        +Tuple size_mm
        +Optional~str~ occupied_by
    }
    class RobotState {
        +str state
        +bool calibrated
        +Optional~str~ holding
    }
    class HandInfo {
        +Tuple pose_mm
        +bool still
        +str zone
    }
    class SafetyState {
        +bool estop
        +bool human_in_zone
    }
    class Plan {
        +str decision
        +str goal
        +Optional~str~ task_id
        +List~PlanStep~ steps
        +Optional~str~ question
        +Optional~str~ reason
    }
    class PlanStep {
        +str skill
        +Optional~str~ object_id
        +Optional~str~ slot_id
    }
    class GateDecision {
        +str verdict
        +Optional~str~ reason_code
        +str message
        +Optional~Plan~ checked_plan
    }
    class Skill {
        <<interface>>
        +str name
        +check_precondition(step, world) Optional~str~
        +execute(step, world) SkillResult
    }
    class SkillResult {
        +str status
        +Optional~str~ failure_code
        +Dict observations
        +float started_at
        +float finished_at
    }
    class Guardrail["가드레일 (safety_gate.validate)"] {
        <<function>>
        +validate(plan, world, utterance, retries_used, rules) GateDecision
    }
    class Planner["계획기 (planner.plan_hybrid)"] {
        <<function>>
        +plan_hybrid(text, task, world, skills, slots, generate)
    }

    WorldState "1" *-- "many" ObjectInfo
    WorldState "1" *-- "many" Slot : 키 = 칸 ID
    WorldState "1" *-- "2" RobotState : 키 = 팔 ID
    WorldState "1" *-- "many" HandInfo
    WorldState *-- SafetyState
    Plan "1" *-- "many" PlanStep
    Planner ..> Plan : 생성
    Guardrail ..> Plan : 검사
    Guardrail ..> GateDecision : 반환
    Skill ..> SkillResult : 반환
    Skill <|.. PickPlaceSkill
    Skill <|.. HandOverSkill
    Skill <|.. OptimizeLayout
    Skill <|.. VerifyResult
```

- 계획기와 가드레일은 클래스가 아니라 함수다. 그림에서는 `<<function>>`으로 표시했다.
- `PickPlaceSkill` · `HandOverSkill`은 `app/skills/pick_place.py`의 클래스이고, `optimize_layout`은 모듈(`app/skills/optimize_layout.py`)이 같은 두 함수를 가진다.
- `verify_result`는 등록만 했고 구현 전이다. 실행하면 `UNAVAILABLE`이 나온다 (`app/skills/registry.py`).
- 묻기(`ask_user`)는 Skill이 아니다. Plan의 `decision: "ask"`로 한다.

### 등록한 Skill

등록 목록은 `config/safety.yaml`의 `skills:` 한 곳에 둔다.

| Skill | 인자 | 실행 조건 | 성공 판정 |
|---|---|---|---|
| `pick_place` | object_id, slot_id | 대상 존재, 목표 칸 비어 있음, 닿는 팔 있음 | 놓은 뒤 대상이 목표 칸에 있음 |
| `hand_over` | object_id | 집는 팔의 전달 칸(H1 · H2)이 비어 있음 | 대상이 전달 칸에 있음 |
| `optimize_layout` | 없음 | 물건 · 칸 인자가 없음 | 정리 제안(pick_place 목록)을 돌려줌 |
| `verify_result` | object_id, slot_id | 최신 World State | 구현 전 |

공통 반환 `status`: `SUCCESS` / `FAILED` / `UNAVAILABLE` / `HOLD`

## 5. 시퀀스 다이어그램

### 5-1. 말로 시킨 건네기: "T 조각 줘"

말로 시킨 건네기(시나리오 1단계)는 그 팔의 전달 칸에만 놓는다. 손 위 건네기는 조립 흐름(10-7)에만 있다. 전달 방식은 [decisions.md](plan/decisions.md) D-08을 따른다.

```mermaid
sequenceDiagram
    actor User as 작업자
    participant Ear as 귀 voice_loop
    participant Brain as 두뇌 brain
    participant World as 작업대 보기 WorldLoop
    participant Planner as 계획기 plan_hybrid
    participant Gate as 가드레일 validate
    participant Hub as 장치 모음 hub
    participant Skill as Skill hand_over

    User->>Ear: "써스데이, T 조각 줘"
    Ear->>Brain: hear(Utterance)
    Brain->>World: World State 읽기
    World-->>Brain: World State
    Brain->>Planner: 말 + World State 요약 + Skill 목록
    Planner-->>Brain: Plan JSON
    Brain->>Gate: validate(plan, world)
    alt 거절
        Gate-->>Brain: REJECT + 이유
        Brain-->>User: 이유를 말함 (실행 안 함)
    else 되묻기
        Gate-->>Brain: ASK
        Brain-->>User: 되물음 ("다시 말해 주세요")
    else 통과
        Gate-->>Brain: OK
        Brain-->>User: 할 일을 말함 (묻지 않음)
        Brain->>World: 지금 World State
        Brain->>Gate: 실행 직전 다시 validate
        Gate-->>Brain: OK + 검사한 단계
        Brain->>Hub: start_job(쉬는 팔, 마지막 손 확인)
        Hub->>Skill: execute(step, world)
        Note over Skill: 접혀 있으면 펴기 → 집기 → 그 팔 전달 칸 H1 · H2에 놓기
        Skill->>World: 놓은 뒤 새 화면 observe()
        Skill-->>Hub: SkillResult
        Hub-->>Brain: 작업 끝
        Brain-->>User: 결과를 말함
    end
```

- 집는 팔의 전달 칸이 차 있으면 가드레일이 거절하고 "전달 칸에 있는 조각을 먼저 가져가 주세요"라고 말한다.
- 조립 흐름이 쥐고 있는 조각을 달라고 하면 거절하고 이유를 말한다.

### 5-2. 정리: "정리해 줘"

정리 말만 하면 정리 제안을 묻고 "응"을 받는다. 떠난다는 말과 같이 오면 묻지 않고 맡는다 (10-8).

```mermaid
sequenceDiagram
    actor User as 작업자
    participant Brain as 두뇌 brain
    participant World as 작업대 보기 WorldLoop
    participant LO as 정리 계산 optimize_layout
    participant Gate as 가드레일 validate
    participant Hub as 장치 모음 hub
    participant Skill as Skill pick_place

    User->>Brain: "써스데이, 정리해 줘"
    Note over Brain: 계획기 → 가드레일이 정리 계획으로 통과시킴
    Brain->>World: World State
    World-->>Brain: World State
    Brain->>LO: 정리 제안 계산 (팔은 안 움직임)
    LO-->>Brain: HOLD + 옮길 조각 · 칸 목록
    Brain->>Gate: 제안 단계 검사
    Gate-->>Brain: OK
    Brain-->>User: "...옮길까요?"
    User->>Brain: "응"
    Brain->>LO: 지금 World State로 다시 계산
    Brain->>Gate: 다시 검사
    Brain->>Hub: start_job
    loop 조각마다
        Hub->>Skill: pick_place(조각, 수납칸)
        Skill-->>Hub: SkillResult
    end
    Hub-->>Brain: 작업 끝
    Brain-->>User: 결과를 말함
```

## 6. 상태 다이어그램: 두뇌 상태

두뇌 상태 이름은 `app/core/brain.py`의 `_step(..., "<상태>")` 호출에서 왔다. 상태는 IDLE · OBSERVE · PLAN · VALIDATE · ASK · EXECUTE · DONE · HOLD · ESTOP 아홉 개다.

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> OBSERVE: 말을 들음
    DONE --> OBSERVE: 다음 말
    HOLD --> OBSERVE: 다음 말
    OBSERVE --> PLAN: 계획 스레드
    OBSERVE --> ASK: 조립 시작 질문 · 정지 풀기 질문
    OBSERVE --> EXECUTE: 조립 시작 · 접기 말
    PLAN --> VALIDATE: 계획 JSON
    PLAN --> HOLD: 계획 실패
    VALIDATE --> IDLE: 거절 · 이유를 말함
    VALIDATE --> ASK: 되묻기 · 정리 제안
    VALIDATE --> EXECUTE: 사람이 시킨 일 · 실행 직전 다시 통과
    VALIDATE --> HOLD: 실행 직전 검사 실패
    ASK --> EXECUTE: 응 · 다시 가드레일 통과
    ASK --> IDLE: 아니 · 취소
    EXECUTE --> DONE: 모든 단계 성공
    EXECUTE --> HOLD: 실패 · 손 때문에 팔 하나 정지
    HOLD --> EXECUTE: 손이 비켜 이어 가기

    state "ESTOP (어느 상태에서든)" as ESTOP
    EXECUTE --> ESTOP: ■ 정지 · 멈춰 · Pico
    ESTOP --> IDLE: 정지 풀기 · 화면 버튼 또는 말 확인
```

- VERIFY · REPLAN 상태는 없다. 놓은 뒤 확인은 Skill 안에서 하고, 실패하면 HOLD로 간다.
- 말로 정지를 풀 때는 "정지 풀어" → "작업대를 확인해 주세요. 정지를 풀까요?" → "응"이다.
- 질문 · 인사에 대답할 때와 앱 조작은 상태를 바꾸지 않거나 IDLE로 둔다.
- 화면의 6단계(`STAGES`)는 듣기 · 계획 · 가드레일 · 확인 · 실행 · 결과다. 상태 이름과는 따로 보인다.

## 7. 범용성을 만드는 구조

```mermaid
flowchart LR
    subgraph Fixed["고정: 엔진 코드"]
        E[계획기 · 가드레일 · 두뇌<br/>정리 계산 · Skill 구현]
    end
    subgraph Swap["교체: 데이터만"]
        W[물건 목록<br/>config/worlds/soma.yaml]
        S[칸<br/>config/slots_soma.yaml]
        T1[작업 설명서 · 예정<br/>tasks/작업이름.yaml]
    end
    W --> E
    S --> E
    T1 -.예정.-> E
```

새 작업을 추가할 때 엔진 코드는 바꾸지 않고, 물건 목록 · 칸 · 작업 설명서만 추가하는 것이 목표다. 이때 걸린 시간과 코드 수정 줄 수를 재서 규칙 기반 방식(작업마다 동작 코드를 새로 작성)과 비교한다 ([vision.md H1](plan/vision.md)).

- 첫 작업은 소마큐브 조립이다. 앱이 쓰는 작업대는 `config/hanbang_v2.yaml`의 `world: soma`다.
- 작업 설명서 형식은 [interfaces.md](interfaces.md) 2장에 있다. 지금 `tasks/`에는 README.md만 있다.
- 두 번째 작업은 정하지 않았다 (D-07).

## 8. 안전 설계

| 위험 | 대응 |
|---|---|
| LLM이 잘못된 계획을 냄 | JSON schema 제약 출력, 등록된 Skill·물건만 허용, 좌표 범위 검사, 재시도 횟수 제한 |
| 사람이 작동 영역에 손을 넣음 | 로봇 구역 손 가까운 팔만 멈춤, 저속 운전, 물리적 비상 정지. 카메라 감지만으로 안전을 보장하지 않음 |
| 좌표 오차로 물건 떨어뜨림 | 고정 칸, 가벼운 조각, 보정 후 오차 측정, 놓은 뒤 결과 확인 |
| 장치 통신 끊김 | 시간 제한, 화면 소식 감시, 안전 정지 |

한방 v2에서 이 대응을 어떤 코드가 맡는지는 [10-5. 안전 장치](#10-5-안전-장치)에 있다.

## 9. 폴더 구조

★ 표시는 아직 main에 합치지 않은 파일이다.

```text
Thursday/
├── app/
│   ├── ui/          # v2 화면 서버 ui/v2/ (server · runtime · calib · downloads · static)
│   │                #   계획 · 가드레일 연결(ai · logic · slots · settings). v1 화면은 지웠다 (#237)
│   ├── core/        # brain(두뇌) · assembly(조립 흐름) · answer(말 대답) · planner(계획기)
│   │                #   safety_gate(가드레일) · hand_zone(손 구역) · workbench(다음 것 고르기)
│   │                #   layout(정리 계산) · soma(해답) · estop · voice · voice_loop(귀 · 입)
│   │                #   eyes_loop(눈) · gesture_loop(손짓) · world_loop(작업대 보기)
│   │                #   app_control(앱 조작) · eventlog(사건 기록) · recorder(녹화) · config_v2 · types
│   │                #   ★readiness(준비 점검) · ★errand(맡긴 정리) · ★used_watch(수납칸 쓴 조각)
│   ├── vision/      # backend(추론 백엔드, OpenVINO 한 곳) · world_state · detect · soma_pose · soma_real
│   │                #   overlay · gesture · calib · robot_calib · table_calib · wrist_align · wrist_ref
│   │                #   cube_reader · cube_live · cube_colors(큐브 판독, v2 미연결) · ★side_assist
│   ├── skills/      # registry · pick_place(pick_place · hand_over) · optimize_layout
│   │                #   motion(관절 길 · 확인 범위 · 경로 검사) · ik · grasp
│   │                #   band_handover(손 위 건네기 · 쥐고 기다리기 · place_back) · standby(대기 · 접기 · 펴기)
│   │                #   wrist_grasp(손목 카메라로 맞춘 뒤 집기, #208) · ★upper_grasp · ★wrist_pick · ★sag(팔 처짐 보정)
│   └── hw/          # hub(장치 모음 · 팔별 작업 스레드) · robot · mock_robot · mock_arm · camera
│                    #   mock_camera · microphone · browser_mic · speaker · pico · wrist_camera · calibration · usb_location
├── tasks/           # README.md만 있다. 작업 설명서(*.yaml)는 예정
├── config/          # devices · hanbang_v2 · safety · slots_soma · zones · handover_band · handover_poses
│                    #   camera_calibration · robot_calibration (.yaml), worlds/(물건 목록), calibration/
├── models/          # 우리가 학습한 작은 모델 (soma_seg: YOLO26n-seg)
├── firmware/        # Pico 비상 정지 펌웨어
├── desktop/         # Windows 바탕화면 앱 (Electron 창, app/ui/v2 를 띄움)
├── spikes/          # 시험용 짧은 스크립트
├── tests/           # pytest (하드웨어는 mock)
├── docs/            # 이 문서들
└── requirements.txt
```


## 10. 한방 v2 앱 흐름

결론: 한방 v2는 한 노트북, 한 Python 프로세스 안에서 돈다. 두뇌가 말을 받아 듣기, 계획, 가드레일, 확인, 실행, 결과의 6단계로 나누고, 팔과 카메라는 장치 모음(hub)만 만진다.

v2는 v1 Streamlit 화면을 대신하는 새 앱이다. 설계 이유와 요구사항은 [design.md](plan/hanbang-v2/design.md)와 [prd.md](plan/hanbang-v2/prd.md)에 있다. v1 화면 코드는 저장소에서 지웠다 (git 기록에는 남아 있다).

실행은 `python -m app.ui.v2` (실장비) 또는 `python -m app.ui.v2 --mock` (가짜 장비)이다. 화면은 브라우저 `http://127.0.0.1:8502` 또는 바탕화면 앱(`desktop/`, Electron 창)이다. 이 주소는 설정으로 바꿀 수 없어서 같은 노트북 밖에서는 조작할 수 없다. 작업대는 소마(`soma`)만 지원한다.

### 10-1. 구성 요소

★ 표시는 아직 main에 합치지 않은 파일이다.

```mermaid
flowchart TD
    subgraph Screen[화면]
        WEB[브라우저 또는 바탕화면 앱<br/>운영 · 기록 · 그래프 · 설정 탭 · ■ 정지 고정]
    end

    subgraph Server[화면 서버 app/ui/v2]
        SRV[server.py<br/>WebSocket · 카메라 영상 · 내려받기]
        RT[runtime.py<br/>부품 조립]
    end

    subgraph Core[두뇌 app/core]
        BR[brain.py<br/>말 나누기 · 확인 · 실행 · 손 정지 · 먼저 말 걸기]
        ASM[assembly.py<br/>조립 흐름]
        ANS[answer.py<br/>질문 · 인사에 말 대답]
        APP[app_control.py<br/>앱 조작 · 가드레일 없음]
        HZ[hand_zone.py<br/>손 구역 · 가까운 팔]
        WB[workbench.py<br/>다음 것 고르기]
        RD[★ readiness.py<br/>준비 점검]
        ER[★ errand.py<br/>맡긴 정리]
        UW[★ used_watch.py<br/>수납칸 쓴 조각]
        EV[eventlog.py<br/>사건 기록]
        REC[recorder.py<br/>녹화 · 사진]
    end

    subgraph Threads[스레드]
        EAR[voice_loop.py<br/>귀 · 입]
        EYE[eyes_loop.py<br/>위 카메라 손 감지]
        GES[gesture_loop.py<br/>손짓]
        WLD[world_loop.py<br/>작업대 보기 · World State]
    end

    subgraph Plan[계획과 검사]
        PL[planner.py<br/>규칙 + LLM · Plan JSON]
        GT[safety_gate.py<br/>가드레일]
        LO[layout.py<br/>정리 계산]
    end

    subgraph Skills[Skill과 움직임 app/skills]
        SK[registry · pick_place<br/>Skill 실행]
        BH[band_handover.py<br/>손 위 건네기 · 되돌리기]
        SB[standby.py<br/>대기 · 접기 · 펴기]
        MO[motion.py · ik.py<br/>관절 길 · 확인 범위 · 경로 검사]
    end

    HUB[장치 모음 app/hw/hub.py<br/>팔 4 · 카메라 5 · 팔별 작업 스레드 · ■ 정지]
    DEV[SO-101 · 카메라 · 마이크 · 스피커]
    PICO[Pico 비상 정지<br/>상태 읽기만]

    WEB <--> SRV
    RT -.조립.-> BR
    SRV -->|조작 · beat| BR
    BR -->|snapshot| SRV
    EAR -->|말| BR
    EYE -->|손 목록| BR
    GES -->|status| BR
    WLD -->|World State| BR
    WLD -.놓은 뒤 확인.-> SK
    BR --> ANS
    BR --> PL --> GT --> SK
    BR --> LO
    BR --> ASM
    ASM --> WB
    ASM --> BH
    BR --> HZ
    BR --> RD
    BR --> ER
    BR --> UW
    BR --> SB
    BR --> APP
    BR --> EV
    BR --> REC
    SK --> MO
    BH --> MO
    SB --> MO
    SK --> HUB
    BH --> HUB
    SB --> HUB
    APP --> HUB
    BR -->|stop_all · stop_arm| HUB
    HUB --> DEV
    DEV -.화면.-> EYE
    DEV -.화면.-> GES
    DEV -.화면.-> WLD
    DEV -.화면.-> REC
    PICO -.상태.-> SRV

    classDef ai fill:#ffe5cc,stroke:#e67e22
    classDef det fill:#dbeafe,stroke:#2563eb
    class PL,ANS ai
    class BR,ASM,APP,HZ,WB,RD,ER,UW,GT,LO,SK,BH,SB,MO,HUB,EYE,GES,WLD det
```

| 구성 요소 | 파일 | 하는 일 | 하지 않는 일 |
|---|---|---|---|
| 두뇌 | `app/core/brain.py` | 말 나누기, 6단계 진행, 확인, 실행 시작, 손 정지, 먼저 말 걸기 | 모터를 직접 만지기 (hub를 거친다) |
| 조립 흐름 | `app/core/assembly.py` | "조립 시작" 뒤 다음 조각 고르기, 집어 기다리기, 건네기 | 조각마다 묻기 |
| 말 대답 | `app/core/answer.py` | 질문 · 인사에 말로만 대답 | 계획기 · 가드레일 부르기, 팔 움직이기 |
| 손 구역 | `app/core/hand_zone.py` | 손마다 위치 · 멈춤 · 구역, `config/zones.yaml` 읽기 | 팔 세우기 (두뇌가 한다) |
| 다음 것 고르기 | `app/core/workbench.py` | 지금까지 쓴 순서 다음에 쓸 수 있는 것과 점수 | 팔 · 거리 보기 |
| 정리 계산 | `app/core/layout.py` | 칸 밖 · 전달 칸 조각을 빈 수납칸에 배정 (팔 이동 거리 합 최소) | 팔 움직이기 |
| 준비 점검 | ★ `app/core/readiness.py` | 팔 연결 · 토크 · 자세 · 작업대 보기 · 손 감지 · 계획기 점검 | 팔 움직이기 (계산만) |
| 맡긴 정리 | ★ `app/core/errand.py` | 떠남 + 정리 말 알아듣기, 유효 시간, 결과 모으기 | 팔 움직이기 (두뇌 몫) |
| 수납칸 쓴 조각 | ★ `app/core/used_watch.py` | 사람이 수납칸에서 직접 가져간 조각 세기 | 팔 움직이기 (계산만) |
| 앱 조작 | `app/core/app_control.py` | 연결·끊기·토크·원격조작·녹화·화면 이동 | 계획기·가드레일·Skill 부르기, 정지 풀기 |
| 장치 모음 | `app/hw/hub.py` | 팔 4·카메라 5의 연결, 일꾼 스레드, ■ 정지, 팔별 작업 스레드, 화면 소식 감시 | 판단 |
| 손 위 건네기 | `app/skills/band_handover.py` | 쥐고 기다리기, 손 위에 놓기, 집은 자리에 되돌리기(`place_back`) | 판단 |
| 대기 · 접기 | `app/skills/standby.py` | 준비 자세 · 접힌 자세로 옮기기, 펴기 | 판단 |
| 움직임 계산 | `app/skills/motion.py` | 관절 길, 확인 범위(`CHECKED_AREA`), 지나는 길 높이 검사 | 판단 |
| 귀·입 | `app/core/voice_loop.py` | 마이크 → 말 조각 → 음성 인식 → 호출어 판단 → 두뇌, 두뇌의 말을 소리로 | 로봇 움직이기, 음성 원본 저장 |
| 눈 | `app/core/eyes_loop.py` | 위 카메라에서 손을 찾아 두뇌에 알림 | 팔 세우기 판단 (두뇌가 한다), 화면 저장 |
| 손짓 | `app/core/gesture_loop.py` | 노트북 카메라 → 손 커서·집기 → 화면 버튼 누르기 | 로봇 움직이기, 두뇌·hub 만지기 |
| 작업대 보기 | `app/core/world_loop.py` | 위 카메라 마지막 화면으로 World State를 만들어 들고 있기, 두뇌·Skill이 읽음 | 모델 추론 직접 하기 (`app/vision/world_state.py`가 한다), 화면 저장 |
| 화면 서버 | `app/ui/v2/server.py` | WebSocket으로 상태 보내기·조작 받기, 카메라 영상, 녹화 내려받기 | 팔을 움직이는 함수 부르기, 로봇 계획 승인 |
| 녹화 | `app/core/recorder.py` | 위·손목 카메라 마지막 화면을 MP4로, 인식 결과를 JSON 줄로 | 측면·손짓 카메라 녹화, 로봇 움직이기 |
| 사건 기록 | `app/core/eventlog.py` | 진행 줄을 `logs/hanbang2/<날짜>.jsonl`에 쓰기, 그래프 자료 | 음성 원본·얼굴 저장 |
| 부품 조립 | `app/ui/v2/runtime.py` | 장치 모음, 두뇌, 귀·눈·손짓·작업대 보기 스레드를 만들어 연결 | |

- 움직임 계산의 지나는 길 검사는 옆 조각에 부딪히지 않게 하는 경로 줄이기(#212)와 팔꿈치 제한(#213)을 포함한다.

### 10-2. 말에서 결과까지

말 한 마디는 두뇌의 `hear`에서 아래 순서로 갈래를 탄다. 설정 탭 글자 칸에 쓴 말도 같은 길로 들어온다.

```mermaid
flowchart TD
    U[말 또는 글자 칸] --> H{hear}
    H -->|1 정지 말| S[stop<br/>모든 팔 정지 · 계획기 · 가드레일 안 거침]
    H -->|2 정지 전에 시작한 말| IG[실행 안 함]
    H -->|3 기다리던 질문의 대답| A[그 질문 처리]
    H -->|4 새 말| NEW[기다리던 질문 취소<br/>이어 가기 · 다시 집기 버림<br/>맡긴 정리 끝내고 결과 먼저 말함]
    NEW -->|5 떠남 + 정리 말| ER[맡긴 정리<br/>묻지 않음 · 10분]
    NEW -->|6 조립 시작| ASM[조립 흐름]
    NEW -->|7 접기 말| FOLD["접힌 자세로 저속 이동<br/>confirm_commands: false면 바로"]
    NEW -->|8 정지 풀기 · 상태 질문| REL[말 확인 · 말 대답]
    NEW -->|9 앱 조작 목록| AC[app_control<br/>가드레일 없음 · 팔 안 움직임]
    NEW -->|10 그 밖| T[계획 스레드]
    T -->|질문 · 인사| ANS[answer.py<br/>말로만 대답]
    T -->|로봇 계획| G[가드레일]
    G -->|REJECT| SAY[이유를 말하고 끝]
    G -->|ASK| ASK2[되묻기]
    G -->|OK · 사람이 시킨 일| RE[실행 직전 다시 가드레일<br/>지금 World State로]
    RE -->|통과 + 손 감지 신선 + 위험한 손 없음| J[hub.start_job<br/>Skill 실행 스레드]
    RE -->|그 밖| HOLD[보류 + 이유 말하기]
    J --> R[결과 기록 · 말하기]
```

6단계는 화면에 듣기, 계획, 가드레일, 확인, 실행, 결과로 보인다. 정지와 앱 조작은 6단계를 움직이지 않는다.

```mermaid
sequenceDiagram
    actor User as 작업자
    participant Ear as 귀 스레드
    participant Brain as 두뇌
    participant Plan as 계획 스레드
    participant Gate as 가드레일
    participant Hub as 장치 모음
    participant Arm as SO-101

    User->>Ear: "써스데이, T 조각 줘"
    Ear->>Brain: hear(Utterance)
    Brain->>Plan: 말 + World State + Skill 목록
    Plan->>Gate: validate(plan, world)
    Gate-->>Plan: OK
    Plan-->>Brain: Plan JSON + 판정
    Brain-->>User: 할 일을 말함 (묻지 않음)
    Brain->>Gate: 지금 World State로 다시 검사
    Gate-->>Brain: OK + 검사한 단계
    Brain->>Hub: start_job (쉬는 팔 · 손 감지 · 정지 번호를 마지막으로 확인)
    Hub->>Arm: Skill 단계 실행 (접혀 있으면 펴기부터)
    Hub-->>Brain: 작업 끝 (tick이 결과 기록)
    Brain-->>User: "다 했어요."
```

확인은 누가 먼저 시작했나로 나눈다 (D-01 · D-18 11번).
- 사람이 시킨 일은 가드레일을 통과하면 묻지 않고 바로 실행한다 (`confirm_commands: false`).
- 접기 말("팔 접어 줘" · "다 끝났어" · "오늘은 여기까지")과 설정 탭 [준비 자세로] 버튼도 사람이 시킨 일이라 바로 움직인다.
- 로봇이 먼저 하는 일(정리 제안 · 쓰다가 다시 연결한 팔이 범위 밖일 때 준비 자세 제안)과 가드레일 되묻기는 묻고 "응"을 받는다.
- 앱을 켰을 때와 일이 잘 끝났을 때 접기는 로봇이 먼저 하지만 묻지 않는다. "팔을 접을게요"를 다 말한 뒤 움직인다.
- 칸 밖 조각 자동 정리(`auto_tidy_s`)도 로봇이 먼저 하지만 묻지 않는다. "칸 밖 조각을 칸에 정리할게요"를 다 말한 뒤 움직인다 (10-8).
- v2에는 자동 모드가 없다. 맡긴 정리와 "조립 시작"은 그 말이 확인이다.
- "응"은 말이나 설정 탭 글자 칸으로만 받는다. 화면 버튼으로 로봇 계획을 승인하지 않는다. 화면 확인 창은 앱 조작(토크 끄기)만 확인한다.
- 질문 · 인사는 계획기 · 가드레일을 거치지 않고 말로만 대답한다 (`app/core/answer.py`).

그 밖의 규칙:
- 질문 자리는 하나다. 새 말이 오면 기다리던 질문은 취소한다.
- 질문이 나오기 전에 한 대답은 대답으로 받지 않는다.
- 실행 직전에 지금 World State로 가드레일을 다시 통과해야 한다. 다시 검사한 동작(물건과 칸)이 처음 검사한 동작과 다르면 실행하지 않는다.
- 정리 제안은 계산하고 검사한 뒤 묻는다. "응" 직전에 다시 계산하고 검사한다. 로봇이 먼저 거는 정리 제안은 전달 칸에 조각이 남아 있고 한동안 조용할 때만 건다.
- 정지 풀기는 화면 [정지 풀기] 또는 말로 한다. 말로는 "정지 풀어" → "작업대를 확인해 주세요. 정지를 풀까요?" → "응"이다. 정지 풀기는 앱 조작 목록에 없다.
- World State는 작업대 보기 스레드가 위 카메라 화면으로 만든다. `--mock`에서는 손으로 쓴 샘플(T 조각이 S3)을 쓴다. 샘플로는 놓은 결과를 확인하지 못한다.
- 작업대 보기 · 손 감지가 잠깐 결과를 못 내면(켠 직후 · 팔이 막 움직임) 거절하지 않고 최대 15초 기다린다. 이때 "작업대를 보는 중이에요"를 한 번 말한다.
- 기다려도 믿을 수 있는 World State가 없으면 보류하고 이유를 말로 알린다. 위 카메라 보정이나 분할 모델이 없을 때, 화면이 `world_fresh_s`보다 오래됐을 때가 그렇다.
- Skill은 첫 단계 직전에 가드레일이 본 World State가 낡지 않았는지 다시 본다. 놓은 뒤에는 팔이 멈춘 뒤 찍힌 새 화면으로 결과를 확인한다.
- 실행이 끝났어도 정지나 화면 소식 끊김이 걸렸으면 성공으로 기록하지 않는다.

### 10-3. 스레드 구성

| 스레드 | 이름 | 하는 일 | 주기 |
|---|---|---|---|
| 화면 서버 | uvicorn | WebSocket 상태 보내기, 조작 받기, 카메라 영상 | 상태 초당 10번 (기본값) |
| 두뇌 시계 | `brain-tick` | 실행 결과 기록, 손 감지 멈춤 정지, 먼저 말 걸기, 이어 가기, 맡긴 정리 · 자동 정리 한 단계 | 0.2초 |
| 계획 | `brain-think` | 계획기(LLM)와 가드레일. 계획하는 동안 귀는 "멈춰"를 계속 듣는다 | 말 한 마디마다 |
| 계획 모델 미리 읽기 | `llm-warm` | 켤 때 계획 LLM을 미리 읽음. 첫 대답 · 계획이 늦지 않게 | 켤 때 한 번 |
| 귀 | `voice-ear` | 마이크 → 말 조각 → 음성 인식 → 호출어 판단 | 말 조각마다 |
| 말 넘기기 | `voice-hear` | 알아들은 말을 차례로 두뇌에 넘김. 정지 말은 줄 서지 않고 바로 | 말 한 마디마다 |
| 입 | `voice-mouth` | 두뇌가 할 말을 큐에 받아 한 문장씩 소리 내기 | 문장마다 |
| 눈 | `eyes` | 위 카메라 마지막 화면에서 손 감지 → 두뇌 | 0.5초 (`safety.eyes_period_s`) |
| 손짓 | `gesture` | 노트북 카메라 → 손 커서·집기. `gesture.camera: none`이면 돌지 않음 | 약 14번/초 (최대치) |
| 작업대 보기 | `world` | 위 카메라 마지막 화면 → World State. 밀린 화면은 쌓지 않고 최신 화면만 본다 | 1초 (`safety.world_period_s`) |
| 보정 검사 | `calib` | 위 · 측면 카메라가 연결되고 첫 화면이 오면 보정을 한 번 검사 | 0.5초마다 확인 |
| 작업 | `skill-job` | Skill 단계 실행. 잡은 팔이 겹치지 않으면 여러 작업이 동시에 돈다 | 실행 동안 |
| 화면 소식 감시 | `skill-job-watch` | 실행 중 `beat`가 끊겼는지 0.2초마다 봄 | 실행 동안 |
| 녹화 | `recorder` | 위·손목 카메라 마지막 화면을 MP4와 JSON 줄로 | 설정 fps (기본 15) |
| 끄기 마무리 | `screen-drain` | 앱을 끌 때 이미 돌던 화면 조작이 끝나기를 기다림 | 끌 때 한 번 (최대 3초) |
| 카메라·팔·원격조작 일꾼 | 허브 안 | 마지막 화면 들고 있기, 관절값·모터 온도 읽기, 리더 → 팔로워 | 카메라 속도, 30번/초(온도 2초), 60번/초 |

- 작업 스레드는 팔마다 따로 잡는다. 예를 들어 조립에서 팔 1이 건네는 동안 팔 2는 다음 조각을 집는다.
- 화면 서버 안에는 ■ 정지, 정지 풀기, 화면 소식(`beat`), 일반 조작, 내려받기를 각각 따로 맡는 일꾼 묶음이 있다. 일반 조작이 밀려도 ■ 정지와 `beat`는 바로 간다.
- 카메라는 허브가 한 번만 연다. 눈, 손짓, 작업대 보기, 녹화는 허브가 들고 있는 마지막 화면을 읽기만 한다.
- 귀·눈·손짓 스레드는 로봇에 직접 닿지 않는다. 두뇌의 함수(`hear`, `eyes`)나 화면을 거친다. 작업대 보기 스레드도 로봇을 움직이지 않고, 허브의 카메라와 팔 상태를 읽기만 한다.

### 10-4. 설정

설정은 `config/hanbang_v2.yaml`이고 읽는 코드는 `app/core/config_v2.py`다. 장치 포트와 카메라 번호는 `config/devices.yaml`을 그대로 읽는다. 값이 틀리면 켜기 전에 멈춘다. 틀린 안전 값으로 조용히 켜지지 않게 하려는 것이다.

| 설정 | 값 | 뜻 |
|---|---|---|
| `safety.heartbeat_s` | 3.0초 | 실행 중 화면 소식이 이만큼 끊기면 팔을 세운다 |
| `safety.hand_fresh_s` | 4.0초 | 손 감지가 이만큼 안 돌았으면 팔을 움직이지 않는다 |
| `safety.eyes_period_s` | 0.5초 | 위 카메라 손 감지 주기 (노트북 부하는 확인 필요) |
| `safety.world_period_s` | 1.0초 | 위 카메라로 World State를 만드는 주기 |
| `safety.world_fresh_s` | 10.0초 | 이보다 오래된 화면으로 만든 World State는 쓰지 않는다 |
| `voice.wake_words` | 써스데이 · 서스데이 · Thursday | 호출어 |
| `voice.answer_timeout_s` | 8.0초 | 물은 뒤 호출어 없이 대답을 받는 시간 |
| `voice.follow_up_s` | 10.0초 | 음성 명령에 대답한 뒤 호출어 없이 이어 듣는 시간 (0 = 끔) |
| `voice.barge_in` | true | 로봇이 말하는 중 "써스데이, ○○"로 끊고 명령 |
| `voice.mic_source` | local | local = 노트북 마이크, browser = 화면(Chrome)이 보낸 소리 |
| `confirm_commands` | false | false = 사람이 시킨 일은 가드레일 통과 뒤 바로 실행 |
| `connect_at_start` | true | 앱을 켜면 팔 · 카메라를 다 연결 |
| `start_fold` | true | 연결되면 묻지 않고 접힌 자세로 |
| `fold_anywhere` | true | 팔이 제 구역 밖에 있어도 그 자리에서 들어 스스로 돌아옴 |
| `calib_block_mm` | 10mm | 켤 때 · 정면 카메라가 다시 연결될 때 마커가 이보다 틀어졌으면 팔을 막음 |
| `auto_tidy_s` | 5초 | 칸 밖 조각이 그대로 있고 로봇 쪽에 손이 이만큼 없으면 묻지 않고 칸에 정리 |
| `confirm_timeout_s` | 10.0초 | 토크 끄기 확인 창 제한 시간 |
| `gate.max_steps` | 12 | 계획 단계 수 상한 |
| `gesture.camera` | none | 노트북 손짓 카메라 (none = 끔) |
| `standby` | 팔 1 (107.2, 313.8, 83.8) · 팔 2 (497.3, 305.7, 82.6) | 준비 자세 손끝 [x, y, z] mm |
| `fold` | 팔마다 관절값 5개 | 접힌 자세 |
| `rest_fold_s` | 0초 | 일이 잘 끝나고 이만큼 조용하면 접힌 자세로 (0 = 바로) |
| `wrist_roll` | 팔 1 1.5° · 팔 2 0.8° | 쉬는 자리의 손목 돌림 (관절 5) |
| `camera_assist` | 모두 false | 손목 · 측면 카메라로 집기 돕기 (실물 시험 뒤 팀이 정함) |
| `record.*` | 15 fps, 10분, 2GB | 녹화 박자, 최대 길이, 남은 디스크 하한 |

### 10-5. 안전 장치

두뇌는 팔을 움직이기 전과 움직이는 동안 아래를 지킨다. 하나씩 `tests/test_brain_v2.py`로 확인한다 (테스트를 이 문서 작성 중에 실행하지는 않았다).

| 안전 장치 | 하는 일 | 맡은 곳 |
|---|---|---|
| 실행 직전 다시 검사 | 바로 실행하든 "응"을 받든, 지금 World State로 가드레일을 다시 통과해야 한다 | 두뇌 |
| 손 감지 신선도 | 손 감지가 `hand_fresh_s`보다 오래 안 돌았으면 시작하지 않는다 | 두뇌 `_hand_fresh` |
| 시작 직전 마지막 확인 | `start_job`이 자리를 잡는 같은 잠금 안에서 정지 번호와 손을 한 번 더 본다 | 두뇌 → hub `guard` |
| 손 정지 | 로봇 구역 손이 보이면 그 손에서 가까운 팔만 세운다. 구역 · 가까운 팔 · 움직이는 팔을 모르면 모든 팔을 세운다 | 두뇌 `eyes` → hub `stop_arm` |
| 손이 비키면 이어 가기 | 손 때문에 팔 하나만 멈춘 일은 손이 비키면 묻지 않고 이어 간다. 60초 · 새 말 · ■ 정지면 버린다. 같이 접던 팔이 따라 멈췄으면 그 팔도 같이 풀려 이어 간다. 부하 · 온도 · 통신 때문에 선 팔이 있으면 이어 가지 않는다. 로봇이 먼저 접던 것은 다시 말하고 이어 접는다 (최대 3번) | 두뇌 `_try_resume` · `_keep_fold` |
| 사람 쪽에서 돌아오는 팔 | 팔이 사람 구역 · 건넴 띠에 나가 있다가 돌아오는 동안은 그 팔 150mm 안의 사람 구역 · 건넴 띠 손도 로봇 구역 손처럼 보고 멈춘다. 두 팔 모두 가까우면 둘 다 멈춘다 | 두뇌 `_with_far` |
| 보정이 틀어지면 막기 | 켤 때 · 정면 카메라가 다시 연결될 때 마커 2개 이상이 `calib_block_mm` 넘게 틀어졌으면 모든 작업을 시작하지 않는다. 다시 맞추거나 다시 검사해 맞으면 풀린다. 다시 맞춘 값을 앱에 적용하지 못했으면 풀지 않는다. 카메라가 연결된 뒤 첫 검사가 끝날 때까지(1~2초)도 시작하지 않는다. 가려서 판단하지 못하면 막지 않는다. 원격조작은 막지 않는다 | `calib.py` → hub `start_block` |
| 손 감지 멈춤 정지 | 실행·원격조작 중 손 감지가 멈추면 팔을 세운다 | 두뇌 `tick` |
| 화면 소식 감시 | 실행 중 `beat`가 `heartbeat_s` 넘게 끊기면 팔을 세운다 | hub `skill-job-watch` |
| ■ 정지 | `stop_all` 한 번의 호출. 팔로워는 그 자리에서 멈추고 리더는 토크가 풀린다. 계획기·가드레일을 거치지 않는다 | hub, 화면 서버 전용 스레드 |
| 정지 뒤 옛 계획 버리기 | 정지가 있으면 기다리던 질문과 생각 중이던 계획을 버린다. 정지 전에 말하기 시작한 명령은 실행하지 않는다 | 두뇌 |
| 정지 풀기는 사람만 | 화면에서 풀거나, 말로 "정지 풀어" 라고 하면 "정지를 풀까요?" 를 묻고 "응" 대답을 받아 푼다. 말로는 작업대 전체 정지만 풀고, 팔 하나 정지는 화면으로 안내한다. 풀기 뒤 정지가 다시 눌렸거나(정지 횟수가 달라짐) 작업이 안 끝났으면 풀지 않는다. 풀어도 바로 움직이지 않는다 | 두뇌 · hub `release_all` |
| 정지 실패 알림 | 정지 명령이 실패한 팔이 있으면 "멀티탭을 꺼 주세요"라고 알린다 | 두뇌 |
| 누가 시작했나로 묻기 | 사람이 시킨 일은 바로 실행한다. 로봇이 먼저 하는 일과 되묻기는 묻는다. 자동 모드는 없다 | 두뇌 `confirm_commands` |

손이 보일 때의 규칙은 팀 결정 D-20(12/07, [decisions.md](plan/decisions.md))을 따른다.
- 사람 구역과 건넴 띠의 손은 무시한다.
- 로봇 구역의 손은 가까운 팔만 멈춘다. 그 팔 가까이 3번 연속 안 보이면 푼다.
- 구역을 모르면 모든 팔을 멈춘다.

눈 스레드는 위 카메라가 없거나, 화면이 오래됐거나, 같은 화면이거나, 모델이 없거나, 추론이 실패하면 두뇌를 부르지 않는다. 손이 없다고 거짓으로 알리지 않기 위해서다. 알리지 않으면 두뇌의 손 감지 시각이 낡아져서 새 작업이 시작되지 않고, 도는 작업은 두뇌 시계가 세운다.

카메라 손 감지만으로 안전을 보장하지 않는다는 8장의 원칙은 그대로다. 하드웨어 비상 정지는 Pico 버튼이 따로 맡고, 화면은 Pico 상태를 읽기만 한다.

### 10-6. 준비 상태

결론: 앱을 켜면 팔과 카메라를 다 연결하고, 팔은 접힌 자세로 쉬다가 일을 시키면 펴기부터 한다. 점검은 ★ `app/core/readiness.py`가 계산한다.

```mermaid
flowchart TD
    ON[앱 켜기] --> CON[팔 · 카메라 다 연결<br/>connect_at_start]
    CON --> CHK[한 번 점검<br/>팔 연결 · 토크 · 자세 · 작업대 보기 · 손 감지 · 계획기]
    CHK -.빠진 것.-> SAY[빠진 것만 한 번 말함]
    CHK -->|안 접혀 있으면 묻지 않고<br/>팔을 접을게요 · start_fold| FOLD
    CHK -->|이미 접혀 있음| REST[쉬는 자세<br/>접힌 자세]
    REST -->|일을 시킴| UNF[접혀 있으면 펴기<br/>그 일의 첫 걸음 · 따로 묻지 않음]
    UNF --> WORK[일 하기]
    WORK -->|잘 끝나면 바로 · 말하고 움직임| FOLD[접힌 자세로<br/>저속 이동]
    WORK -->|멈춤 · 실패| STAY[접지 않음]
    CMD[팔 접어 줘 · 다 끝났어 · 오늘은 여기까지] -->|사람이 시킨 일 · 바로| FOLD
    FOLD --> REST
```

- 접힌 자세(`fold`)와 준비 자세(`standby`) 모두 일을 시작할 수 있는 자세다.
- 작업대를 모르거나 손 감지가 안 돌면 접지 않고 기다린다. 켤 때 접기는 화면이 열릴 때까지도 기다린다. 맡긴 정리가 남아 있으면 다 끝난 뒤 접는다. 켤 때 접기는 그 팔 가까이 손이 있을 때만, 끝난 뒤 접기는 로봇 구역에 손이 보이면 기다린다.
- 접다가 손 때문에 멈추면 손이 비킨 뒤 묻지 않고 이어 접는다.
- 팔이 사람 구역 · 건넴 띠 · 다른 팔 쪽에 있어도 스스로 돌아온다 (`fold_anywhere`, `standby.far_plan`). 그 자리에서 똑바로 들고, 높은 곳에서 받침 쪽으로 당긴 뒤, 접힌 자세나 준비 자세로 간다.
  - 다른 팔 쪽에 넘어간 팔이 있으면 두 팔 뼈대가 100mm 이상 떨어지는 차례로 한 팔씩 간다 (`standby.return_order`). 손끝만이 아니라 팔꿈치 · 손목까지 보고, 움직이기 직전에 정말 갈 길로 한 번 더 본다.
  - 높이는 낮은 쪽 손가락 끝으로 잰다.
  - 들 수 없거나 다른 팔에 너무 가까우면 움직이지 않고 사람에게 팔을 들어 달라고 부탁한다.
- 설정 탭 [준비 자세로] 버튼은 사람이 시킨 일이라 바로 옮긴다.
- 쉬는 자리(대기 · 접힘 · 건넨 뒤)에서는 빈 집게를 닫고 손목을 반듯하게 둔다 (`wrist_roll`).

### 10-7. 조립 흐름 (시나리오 2단계)

결론: "조립 시작" 한 마디가 확인이고, 그 뒤 조각마다 묻지 않는다. 조각마다 가드레일은 거친다. 코드는 `app/core/assembly.py`다.

```mermaid
flowchart TD
    S["써스데이, 조립 시작"] --> SEE{7조각이 다 보이나}
    SEE -->|아니| MISS[빠진 조각을 말함]
    SEE -->|예 · 이어 하는 조립| PICK
    SEE -->|예 · 새 조립| Q["조각 전달을 시작할까요?"]
    Q -->|응 · 시작해| PICK[판독 상태와 준비한 순서로 다음 후보 계산]
    PICK --> SELECT{첫 조각인가}
    SELECT -->|로봇이 시작| DRAW[해답 수 상위 후보에서 추첨]
    SELECT -->|이후| NEXT[양팔 후보는 해답 수 우선 · 한 팔 후보는 AI 추천 검토]
    DRAW --> CHECK[조각마다 안전 검사]
    NEXT --> CHECK
    CHECK -->|통과| READY[집기 시작과 음성 안내]
    Q -->|아니 · 내가 할게| PERSON[팔은 기다림<br/>사람이 첫 조각을 가져가면 다음 조각부터]
    Q -->|취소 · 됐어| NO[시작 안 함]
    PERSON --> PICK
    READY --> HAND{건넴 띠 그 팔 쪽에<br/>멈춘 손이 있나}
    HAND -->|예| PALM[손 위에 놓고 물러남]
    HAND -->|3초 지남 · 전달 칸 빔| SLOT[그 팔 전달 칸에 놓기]
    HAND -->|3초 지남 · 전달 칸 참| WAIT[쥔 채 기다리며 한 번 말함]
    WAIT --> HAND
    PALM --> USED[쓴 조각으로 기록]
    SLOT -->|전달 칸에서 사라짐| USED
    USED -->|남음| PICK
    USED -->|7조각 다 씀| FIN[조립 끝]
```

- "응"은 조립 1단계(D-14, 로봇이 첫 조각)이고, "내가 할게"는 조립 2단계(D-14, 사람이 첫 조각)다. 이 대답은 말로만 받는다.
- 둘째 조각부터는 묻지 않는다.
- 실장비 판독기를 연결하면 로봇의 첫 조각은 가능한 해답 수 상위 3개(경계 동점 포함)에서 해답 수에 비례해 뽑는다. 같은 앱 실행 중 직전 첫 조각의 가중치는 1/4로 줄인다.
- 첫 조각을 반영해 다음 후보를 다시 계산한다. 양팔이 동시에 집을 수 있고 전달은 한 조각씩 한다.
- 두 팔이 준비하는 동안 먼저 비게 될 팔의 다음 후보를 검토한다. `cube_advisor.py`가 판독한 칸, 준비 순서, 후보별 해답 수를 모델에 보낸다. 8초를 넘기거나 유효한 추천이 없으면 기존 계산을 따른다. 판독이 불확실하면 위치를 제외한다.
- 사람이 수납칸에서 직접 가져간 조각도 쓴 조각으로 센다 (★ `app/core/used_watch.py`). 연속 3번 안 보이고 로봇이 집지 않았을 때만 센다. 손에 가린 것은 세지 않는다.
- 집기에 실패하면 한 번 더 한다. 또 실패하면 그 조각을 빼고 알린다.
- 쥔 조각이 지금 순서에 안 맞고 쉬는 팔도 집을 것이 없으면, 쥔 조각을 집은 자리에 되돌리고(`band_handover.place_back`) 새 후보를 집는다. 그 칸이 찼으면 가까운 빈 수납칸에 놓는다.
- 모터 부하 · 온도로 선 팔은 그 팔만 세우고, 사람이 화면에서 푼다 (`hub.hold_arm`).
- 로봇 구역 손으로 한 팔만 멈췄으면 손이 비킨 뒤 묻지 않고 이어 간다.
- ■ 정지 · "멈춰" 뒤에는 정지를 풀고 "조립 시작"으로 이어 간다. 건넨 조각은 기억한다.
- 3D 안내 화면과 큐브 판독(`app/vision/cube_*`)은 아직 v2에 연결하지 않았다. 그 전에는 조각 종류만으로 고른다.
- 건넨 뒤 예외 처리는 [2026-12-10_soma-delivery-exceptions.md](plan/proposals/2026-12-10_soma-delivery-exceptions.md) 8절에 있다.

### 10-8. 말로 시킨 건네기와 맡긴 정리 (시나리오 1단계)

결론: 말로 시킨 건네기는 바로 실행해 그 팔 전달 칸에 놓고, 떠나며 맡긴 정리는 묻지 않고 한 단계씩 한다.

말로 시킨 건네기의 흐름은 5-1에 있다. 맡긴 정리는 ★ `app/core/errand.py`가 맡김을 기억하고, 두뇌가 두뇌 시계마다 조건을 보고 한 단계씩 한다.

```mermaid
flowchart TD
    W["써스데이, 다녀올게. 정리해 둬"] --> E[맡긴 정리 시작<br/>묻지 않음 · 유효 10분]
    E --> C{로봇 구역에 손이 없고<br/>작업대가 멈췄나}
    C -->|아니| WT[기다림]
    WT --> C
    C -->|예| STEP[한 단계<br/>정리 계산 → 가드레일 → 실행]
    STEP -->|더 옮길 것| C
    STEP -->|옮길 것 없음| DONE[정리 끝]
    E -.멈춰 · ■ 정지 · 10분 지남 · 새 말.-> QUIT[맡김 끝]
    DONE --> BACK[사람이 돌아오면<br/>넣은 것 · 못 넣은 것 · 둔 것을 까닭과 함께 한 번 말함]
    QUIT --> BACK
```

- 단계마다 그때의 World State로 다시 계산하고 검사한다.
- 손이 들어오면 가까운 팔이 멈추고, 손이 빠지면 남은 정리를 이어 간다.
- 팔이 닿지 않는 조각은 그대로 둔다.
- 사람이 돌아왔다는 것은 손이 보이거나 새 말이 들리는 것이다.
- 정리 말만 하면 "옮길까요?"를 묻는다 (5-2).

**자동 정리 (`auto_tidy_s`).** 맡기지 않아도 칸 밖 조각을 스스로 칸에 넣는다. 움직이는 길은 맡긴 정리와 같고, 시작할 때와 그대로 둘 조각만 따로 정한다 (★ `errand.TidyWatch`, 두뇌 `_maybe_auto_tidy`).

- 시작: 칸 밖 조각이 그대로 있고 로봇 구역 · 건넴 띠 · 전달 칸에 손이 5초 없으면 "칸 밖 조각을 칸에 정리할게요"를 다 말한 뒤 움직인다. 사람 구역 손은 보지 않는다.
- 조립 · 다른 일 · 질문 · 접기 · 원격조작 중에는 하지 않는다.
- 말하는 동안이나 조각 사이에 로봇 쪽에 손이 다녀갔거나 손 감지 · 화면이 끊겼거나 보정이 틀어졌거나 말이 끊겼으면 그만둔다. 괜찮아지면 5초를 다시 세고 다시 말한다 (두뇌 `_tidy_off`, 팔이 출발하기 직전에도 본다).
- 저절로 시작하지 않는 때: ■ 정지 뒤, 시킨 일(맡긴 정리 포함)이 실패한 뒤, 조립을 중간에 그만둔 뒤, 사람이 팔을 만졌을 수 있을 때(토크 끔 · 원격조작 · 팔 다시 연결, `hub.touched`), 집게가 조각을 못 놓았을 수 있을 때. 시킨 일이 잘 끝나거나, 빈 집게인 것을 아는데 로봇 쪽에 손이 다녀가면 다시 한다.
- 자동 정리가 못 넣은 조각은 그 조각만 두고 다음 조각을 한다. 한 번 옮겨 본 조각은 사람이 옮길 때까지 다시 하지 않는다.
- 정리 중 다른 말을 하면 그만두고 남은 조각도 그대로 둔다. 시킨 일이면 옮기던 조각만 놓고, 그때의 작업대로 계획해 바로 한다. 질문에는 기다리지 않고 바로 대답한다.
- 끝나면 바로 짧게 말한다. 정리가 다 끝난 뒤 팔을 접는다.
