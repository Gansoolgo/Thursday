# 시스템 아키텍처 (High Level Design)

결론: 말을 로컬 LLM 계획으로 바꾸고, 가드레일이 검사한 뒤에만 Skill로 SO-101을 움직이고, 카메라로 결과를 확인한다. 이 흐름을 실제로 돌리는 앱은 한방 v2이고, 10장에 정리했다.

- 흐름: 말 → LLM 계획(JSON) → 가드레일 → 사람 확인 → 로봇 실행 → 카메라로 확인.
- AI가 판단하는 부분(Planner, 인식)과 결정론적으로 계산·검사하는 부분(좌표, 최적화, 가드레일, 실행)을 분리한다.
- 모든 계산은 노트북 한 대에서 한다. LLM은 iGPU, 인식은 NPU, 제어는 CPU다 (M1에서 실측 후 확정).

낯선 말은 [용어집](guide/glossary.md)에 있다.

> 상태: 초안 v0.3 (2026-12-07). 1~9장은 M1 기술 검증 결과에 따라 바뀔 수 있다. 10장은 한방 v2 코드를 읽고 쓴 것이다.

## 목차
1. [전체 구조](#1-전체-구조)
2. [장치 배치 (Deployment)](#2-장치-배치-deployment)
3. [모듈별 역할](#3-모듈별-역할)
4. [클래스 다이어그램: 공통 데이터와 Skill](#4-클래스-다이어그램-공통-데이터와-skill)
5. [시퀀스 다이어그램](#5-시퀀스-다이어그램)
6. [상태 다이어그램: 실행 FSM](#6-상태-다이어그램-실행-fsm)
7. [범용성을 만드는 구조](#7-범용성을-만드는-구조)
8. [안전 설계](#8-안전-설계)
9. [폴더 구조](#9-폴더-구조)
10. [한방 v2 앱 흐름](#10-한방-v2-앱-흐름)

---

## 1. 전체 구조

입력 → 이해 → 계획 → 검증 → 실행 → 확인의 닫힌 루프입니다. **AI가 판단하는 부분(주황)** 과 **결정론적으로 계산·검사하는 부분(파랑)** 을 분리했습니다.

```mermaid
flowchart TD
    subgraph Input[입력]
        U[사용자 명령<br/>텍스트 · 선택: 음성]
        C[깊이 카메라 2대 HP60C<br/>+ 손목 카메라]
    end

    subgraph Perception[인식]
        V[물체 인식<br/>Geti 모델 + OpenVINO]
        K[좌표 변환<br/>픽셀 → 작업대 mm]
    end

    subgraph Knowledge[지식]
        M[작업 설명서<br/>tasks/*.yaml]
        R[Skill Registry<br/>실행 가능한 동작 목록]
        H[(사용 기록<br/>usage log)]
    end

    WS[(World State<br/>물건 · 칸 · 로봇 · 안전 상태)]

    subgraph Brain[계획]
        P[GenAI Planner<br/>로컬 LLM · JSON 출력]
        O[배치 최적화<br/>칸 배정 알고리즘]
    end

    G{검증 계층<br/>가드레일}

    subgraph Act[실행]
        A[Action Manager]
        IK[IK pick/place<br/>LeRobot kinematics]
        ARM[SO-101 로봇팔]
    end

    F[결과 확인<br/>행동 전후 비교]

    U --> P
    C --> V --> K --> WS
    M --> P
    R --> P
    WS --> P
    H --> O
    WS --> O
    P -->|계획 JSON| G
    O -->|칸 배정| G
    G -->|통과| A --> IK --> ARM
    G -->|거절·질문| U
    ARM --> F
    C --> F
    F --> WS
    F -->|기록| H
    F -->|실패| P

    classDef ai fill:#ffe5cc,stroke:#e67e22
    classDef det fill:#dbeafe,stroke:#2563eb
    class P,V ai
    class K,O,G,A,IK,F det
```

## 2. 장치 배치 (Deployment)

모든 계산은 **Intel 노트북 한 대**에서 합니다. 인터넷은 쓰지 않습니다. 장치 배정은 계획이며 M1에서 실측해 확정합니다.

```mermaid
flowchart LR
    subgraph PC[Intel Core Ultra 5 225H 노트북]
        subgraph CPU[CPU]
            APP[메인 앱 · Action Manager<br/>배치 최적화 · IK 계산]
        end
        subgraph GPU[iGPU]
            LLM[로컬 LLM<br/>OpenVINO GenAI INT4]
        end
        subgraph NPU[NPU]
            DET[물체 인식 모델<br/>OpenVINO INT8]
        end
        UI[한방 v2 화면 서버<br/>127.0.0.1:8502 · 브라우저 화면]
    end
    CAM[HP60C 깊이 카메라 ×2<br/>상부·측면] -->|USB| PC
    WCAM[손목 카메라 ×1~2] -->|USB| PC
    MIC[노트북 마이크 · 스피커] --> PC
    PC -->|USB 직렬| ARM[SO-101 팔로워 ×2]
    ESTOP[비상 정지 버튼 · Pico] -->|상태 읽기만| PC
```

| 장치 | 맡는 일 | 이유 |
|---|---|---|
| iGPU | 로컬 LLM | 생성 모델은 메모리·연산량이 커서 iGPU가 적합 |
| NPU | 물체 인식 | 정적 입력 크기의 작은 모델을 저전력으로 상시 실행 |
| CPU | 제어 루프, IK, 최적화, 검증 | 결정론적·저지연 처리 |

## 3. 모듈별 역할

| 모듈 | 하는 일 | 하지 않는 일 |
|---|---|---|
| Vision | 물건 종류·위치 인식, 픽셀 → 작업대 좌표 변환, 칸 점유 판단 | 학습하지 않은 물건의 신뢰성 보장 |
| GenAI Planner | 자연어 목표·작업 설명서 해석, Skill 조합 계획(JSON), 모호하면 질문 생성 | 모터 명령 생성, 안전 규칙 변경 |
| Layout Optimizer | 사용 기록으로 물건별 칸 배정 (가까운 칸 = 자주·곧 쓸 물건) | 자연어 해석 |
| 가드레일 | 스키마·대상 존재·좌표 범위·금지 동작·재시도 횟수 검사 | 계획 수정 (거절·질문만) |
| Action Manager | Skill 순서 실행, 단계마다 상태 재확인, 시간 제한·실패 처리 | 계획 생성 |
| Robot (IK) | 목표 좌표로 집기·놓기, 속도·작업 영역 제한 | 판단 |
| Verifier | 행동 전후 영상 비교로 성공 판정, 사용 기록 저장 | |

## 4. 클래스 다이어그램: 공통 데이터와 Skill

모듈 사이에 주고받는 데이터 형식입니다. 이 형식을 먼저 합의해야 팀원이 동시에 개발할 수 있습니다. 필드·JSON 스키마·실패 코드 상세는 [interfaces.md](interfaces.md)에 있습니다.

```mermaid
classDiagram
    class WorldState {
        +str scene_id
        +datetime timestamp
        +List~ObjectInfo~ objects
        +Dict~str, Slot~ slots
        +RobotState robot
        +SafetyState safety
        +find(name) List~ObjectInfo~
    }
    class ObjectInfo {
        +str id
        +str cls
        +float confidence
        +Tuple pose_mm
        +str slot_id
    }
    class Slot {
        +str id
        +str zone
        +Tuple center_mm
        +str occupied_by
    }
    class RobotState {
        +str state
        +bool calibrated
    }
    class SafetyState {
        +bool estop
        +bool human_in_zone
    }
    class TaskManual {
        +str task_id
        +str name
        +List~str~ required_objects
        +List~str~ steps
    }
    class Plan {
        +str goal
        +List~PlanStep~ steps
        +str question
    }
    class PlanStep {
        +str skill
        +Dict args
    }
    class Skill {
        <<interface>>
        +str name
        +Dict input_schema
        +check_precondition(WorldState) bool
        +execute(args) SkillResult
    }
    class SkillResult {
        +str status
        +str failure_code
        +Dict observations
    }
    class SafetyGate {
        +validate(Plan, WorldState) GateDecision
    }
    class Planner {
        +plan(goal, WorldState, List~TaskManual~) Plan
    }
    class LayoutOptimizer {
        +assign(objects, slots, usage_log) Dict
    }

    WorldState "1" *-- "many" ObjectInfo
    WorldState "1" *-- "many" Slot
    WorldState *-- RobotState
    WorldState *-- SafetyState
    Plan "1" *-- "many" PlanStep
    Planner ..> Plan : 생성
    Planner ..> TaskManual : 참조
    SafetyGate ..> Plan : 검사
    Skill ..> SkillResult : 반환
    Skill <|.. PickPlace
    Skill <|.. HandOver
    Skill <|.. VerifyResult
    Skill <|.. AskUser
```

### 등록할 Skill (초안)

| Skill | 인자 | 실행 조건 | 성공 판정 |
|---|---|---|---|
| `detect_objects` | 없음 | 카메라 정상 | 인식 목록 갱신 |
| `pick_place` | object_id, slot_id | 대상 존재, 목표 칸 비어 있음, 좌표가 작업 범위 안 | 행동 후 대상이 목표 칸에 있음 |
| `hand_over` | object_id | 전달 위치(H) 비어 있음 | 대상이 H에 있음 |
| `optimize_layout` | 없음 | 사용 기록 존재 | 칸 배정표 반환 |
| `verify_result` | goal_id | 최신 영상 | 목표 조건과 일치 |
| `ask_user` | question | 모호·정보 부족 | 사용자 응답 수신 |

공통 반환 `status`: `SUCCESS` / `FAILED` / `UNAVAILABLE` / `HOLD`

## 5. 시퀀스 다이어그램

### 5-1. 작업 중 보조: 직접 요청 "○○ 줘"

> 아래는 사용자가 직접 요청하는 흐름입니다. 블록 작업의 순서대로 건네기·순서 이탈 감지 흐름은 [workspace.md](plan/workspace.md) 5장, 전달 방식은 [decisions.md](plan/decisions.md) D-08을 따릅니다.

```mermaid
sequenceDiagram
    actor User as 작업자
    participant App as Action Manager
    participant Vision
    participant Planner as GenAI Planner
    participant Gate as 가드레일
    participant Arm as SO-101

    User->>App: "블록 하나 줘"
    App->>Vision: 최신 상태 요청
    Vision-->>App: WorldState
    App->>Planner: 목표 + WorldState + Skill 목록
    Planner-->>App: Plan JSON
    App->>Gate: validate(Plan, WorldState)
    alt 후보가 여러 개
        Gate-->>App: 질문 필요
        App-->>User: "노랑, 주황 중 어느 거요?"
        User->>App: "노랑"
        App->>Planner: 답변 반영해 재계획
        Planner-->>App: Plan JSON
        App->>Gate: validate
    end
    alt 통과
        Gate-->>App: OK
        App->>Arm: hand_over(block_yellow)
        Arm-->>App: 건넴 위치 도착
        App->>Vision: 건넴 구역에 멈춘 손이 있나 (D-08)
        alt 3~4초 안에 손 있음
            App->>Arm: 손 위 몇 cm에서 놓기 (저속)
        else 손 없음
            App->>Arm: 전달 칸 H에 놓기
        end
        App->>Vision: 결과 확인
        App-->>User: "노랑 블록 드렸어요"
    else 거절
        Gate-->>App: 거절 + 이유
        App-->>User: 이유 안내 (실행 안 함)
    end
```

### 5-2. 작업 후 정리: "정리해 줘"

```mermaid
sequenceDiagram
    actor User as 작업자
    participant App as Action Manager
    participant Vision
    participant LO as Layout Optimizer
    participant Log as 사용 기록
    participant Gate as 가드레일
    participant Arm as SO-101

    User->>App: "정리해 줘"
    App->>Vision: 작업 구역 물건 인식
    Vision-->>App: WorldState
    App->>Log: 사용 빈도 · 함께 쓴 물건 · 다음 작업
    Log-->>App: 사용 통계
    App->>LO: assign(물건, 빈 칸, 통계)
    LO-->>App: 칸 배정표 + 예상 거리
    loop 물건마다
        App->>Gate: pick_place 검증
        Gate-->>App: OK
        App->>Arm: pick_place(object, slot)
        Arm-->>App: 완료
        App->>Vision: 결과 확인
        alt 실패
            App->>App: 재시도 (최대 2회) 후 HOLD
        end
    end
    App->>Log: 정리 결과 기록
    App-->>User: 정리 완료 + 전후 거리 비교
```

## 6. 상태 다이어그램: 실행 FSM

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> OBSERVE: 명령 수신
    OBSERVE --> PLAN: 상태 갱신
    PLAN --> VALIDATE: 계획 생성
    PLAN --> ASK: 모호함
    ASK --> PLAN: 사용자 응답
    VALIDATE --> EXECUTE: 통과
    VALIDATE --> IDLE: 거절 (이유 안내)
    EXECUTE --> VERIFY: 동작 완료
    VERIFY --> OBSERVE: 다음 단계 남음
    VERIFY --> DONE: 목표 달성
    VERIFY --> REPLAN: 실패
    REPLAN --> VALIDATE: 재시도 예산 안
    REPLAN --> HOLD: 재시도 초과
    HOLD --> IDLE: 사람 확인
    DONE --> IDLE

    state "ESTOP (어느 상태에서든)" as ESTOP
    EXECUTE --> ESTOP: 비상 정지
    ESTOP --> IDLE: 수동 재시작
```

## 7. 범용성을 만드는 구조

```mermaid
flowchart LR
    subgraph Fixed[고정: 엔진 코드]
        E[Planner · 가드레일 · Action Manager<br/>Optimizer · Skill 구현]
    end
    subgraph Swap[교체: 데이터만]
        T1[tasks/block_a.yaml<br/>블록 작업]
        T2[tasks/fold_cloth.yaml<br/>손수건 개기]
        T3[tasks/새 작업.yaml]
        OBJ[objects.yaml<br/>물건 목록]
    end
    T1 --> E
    T2 --> E
    T3 -.추가.-> E
    OBJ --> E
```

새 작업을 추가할 때 **엔진 코드는 바꾸지 않고**, 작업 설명서와 물건 목록만 추가합니다. 이때 걸린 시간과 코드 수정 줄 수를 측정해 규칙 기반 방식(작업마다 동작 코드를 새로 작성)과 비교합니다 ([vision.md H1](plan/vision.md)).

작업 설명서 예시 (초안):

```yaml
task_id: block_a
name: 블록 작업 A안
required_objects: [block_tray, block_blue, block_yellow, block_orange, block_red, block_green, block_white]
notes: 사용자 쪽 칸(A1)부터 먼 쪽으로 순서대로 놓는다   # 전체 초안은 plan/workspace.md 4장
```

## 8. 안전 설계

| 위험 | 대응 |
|---|---|
| LLM이 잘못된 계획을 냄 | JSON schema 제약 출력, 등록된 Skill·물건만 허용, 좌표 범위 검사, 재시도 횟수 제한 |
| 사람이 작동 영역에 손을 넣음 | 로봇이 멈춘 뒤에만 물건 변경, 저속 운전, 물리적 비상 정지. **카메라 감지만으로 안전을 보장하지 않음** |
| 좌표 오차로 물건 떨어뜨림 | 고정 지그·칸, 가벼운 물체, 보정 후 오차 측정, 행동 후 결과 확인 |
| 장치 통신 끊김 | 시간 제한, watchdog, 안전 정지 |

한방 v2에서 이 대응을 어떤 코드가 맡는지는 [10-5. 안전 장치](#10-5-안전-장치)에 있다.

## 9. 폴더 구조

```text
Thursday/
├── app/
│   ├── ui/          # v1 Streamlit 화면(pages_*.py 등), v2 화면 서버(ui/v2/: server · runtime · static)
│   ├── core/        # 두뇌(brain), Planner, 가드레일, 귀·눈·손짓 스레드, 녹화, 사건 기록
│   ├── vision/      # 인식, 좌표 변환, 손 감지·손짓, 겹쳐 그리기
│   ├── skills/      # Skill 구현 (grasp, ik, optimize_layout, registry)
│   └── hw/          # SO-101·카메라·마이크·스피커·Pico 접근 (실제 + mock), 장치 모음(hub)
├── tasks/           # 작업 설명서 (*.yaml)
├── config/          # 물건 목록, 칸 좌표, 보정값, 한방 v2 설정(hanbang_v2.yaml)
├── models/          # 우리가 학습한 작은 모델 (예: soma_seg)
├── firmware/        # Pico 비상 정지 펌웨어
├── desktop/         # Windows 바탕화면 앱 (Electron 껍데기, app/ui/v2 를 창으로 띄움)
├── spikes/          # 시험용 짧은 스크립트
├── tests/           # pytest (하드웨어는 mock)
├── docs/            # 이 문서들
└── requirements.txt
```


## 10. 한방 v2 앱 흐름

결론: 한방 v2는 한 노트북, 한 Python 프로세스 안에서 돈다. 두뇌가 말을 받아 계획, 검사, 확인, 실행, 결과의 6단계로 나누고, 팔과 카메라는 장치 모음(hub)만 만진다.

v2는 v1 Streamlit 화면을 대신하는 새 앱이다. 설계 이유와 요구사항은 [design.md](plan/hanbang-v2/design.md)와 [prd.md](plan/hanbang-v2/prd.md)에 있다. v1 코드는 저장소에 남아 있지만 v1과 v2를 동시에 켜지 않는다. 같은 COM 포트, 카메라, 마이크를 잡기 때문이다.

실행은 `python -m app.ui.v2` (실장비) 또는 `python -m app.ui.v2 --mock` (가짜 장비)이다. 화면은 `http://127.0.0.1:8502`에서 열린다. 이 주소는 설정으로 바꿀 수 없어서 같은 노트북 밖에서는 조작할 수 없다. 작업대는 소마(`soma`)만 지원한다.

### 10-1. 구성 요소

```mermaid
flowchart TD
    subgraph Browser[브라우저 화면]
        WEB[운영 · 기록 · 그래프 · 설정 탭<br/>■ 정지 고정]
    end

    subgraph Server[화면 서버 app/ui/v2]
        SRV[server.py<br/>WebSocket · 카메라 영상 · 내려받기]
        RT[runtime.py<br/>부품 조립]
    end

    subgraph Core[두뇌 app/core]
        BR[brain.py<br/>말 나누기 · 6단계 · 확인 대기 · 안전 감시]
        APP[app_control.py<br/>앱 조작 · 가드레일 없음]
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
        PL[계획기 LLM<br/>Plan JSON]
        GT[가드레일]
        SK[Skill 실행<br/>skills/registry]
    end

    HUB[장치 모음 app/hw/hub.py<br/>팔 4 · 카메라 5 · 일꾼 · ■ 정지 · 작업 스레드]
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
    BR --> PL --> GT --> SK
    BR --> APP
    BR --> EV
    BR --> REC
    SK --> HUB
    APP --> HUB
    BR -->|stop_all| HUB
    HUB --> DEV
    DEV -.화면.-> EYE
    DEV -.화면.-> GES
    DEV -.화면.-> WLD
    DEV -.화면.-> REC
    PICO -.상태.-> SRV

    classDef ai fill:#ffe5cc,stroke:#e67e22
    classDef det fill:#dbeafe,stroke:#2563eb
    class PL ai
    class BR,APP,GT,SK,HUB,EYE,GES,WLD det
```

| 구성 요소 | 파일 | 하는 일 | 하지 않는 일 |
|---|---|---|---|
| 두뇌 | `app/core/brain.py` | 말 나누기, 6단계 진행, 확인 대기, 실행 결과 기록, 손 정지 | 모터를 직접 만지기 (hub를 거친다) |
| 앱 조작 | `app/core/app_control.py` | 연결·끊기·토크·원격조작·녹화·화면 이동 | 계획기·가드레일·Skill 부르기, 정지 풀기 |
| 장치 모음 | `app/hw/hub.py` | 팔 4·카메라 5의 연결, 일꾼 스레드, ■ 정지, 작업 스레드, 화면 소식 감시 | 판단 |
| 귀·입 | `app/core/voice_loop.py` | 마이크 → 말 조각 → 음성 인식 → 호출어 판단 → 두뇌, 두뇌의 말을 소리로 | 로봇 움직이기, 음성 원본 저장 |
| 눈 | `app/core/eyes_loop.py` | 위 카메라에서 손을 찾아 두뇌에 알림 | 팔 세우기 판단 (두뇌가 한다), 화면 저장 |
| 손짓 | `app/core/gesture_loop.py` | 노트북 카메라 → 손 커서·집기 → 화면 버튼 누르기 | 로봇 움직이기, 두뇌·hub 만지기 |
| 작업대 보기 | `app/core/world_loop.py` | 위 카메라 마지막 화면으로 World State를 만들어 들고 있기, 두뇌·Skill이 읽음 | 모델 추론 직접 하기 (`app/vision/world_state.py`가 한다), 화면 저장 |
| 화면 서버 | `app/ui/v2/server.py` | WebSocket으로 상태 보내기·조작 받기, 카메라 영상, 녹화 내려받기 | 팔을 움직이는 함수 부르기, 로봇 계획 승인 |
| 녹화 | `app/core/recorder.py` | 위·손목 카메라 마지막 화면을 MP4로, 인식 결과를 JSON 줄로 | 측면·손짓 카메라 녹화, 로봇 움직이기 |
| 사건 기록 | `app/core/eventlog.py` | 진행 줄을 `logs/hanbang2/<날짜>.jsonl`에 쓰기, 그래프 자료 | 음성 원본·얼굴 저장 |
| 조립 | `app/ui/v2/runtime.py` | 장치 모음, 두뇌, 귀·눈·손짓·작업대 보기 스레드를 만들어 연결 | |

### 10-2. 말에서 결과까지

말 한 마디는 두뇌의 `hear`에서 네 갈래로 나뉜다. 설정 탭 글자 칸에 쓴 말도 같은 길로 들어온다.

```mermaid
flowchart TD
    U[말 또는 글자 칸] --> H{hear}
    H -->|멈춰 류| S[stop<br/>계획기 · 가드레일 안 거침]
    H -->|기다리던 질문의 대답| A[그 질문 처리]
    H -->|앱 조작 목록| AC[app_control<br/>가드레일 없음 · 팔 안 움직임]
    H -->|그 밖| T[계획 스레드<br/>계획기 → 가드레일]
    T -->|REJECT| SAY[이유를 말하고 끝]
    T -->|ASK| ASK2[다시 말해 달라고 말하기]
    T -->|OK| Q[확인 질문<br/>괜찮으세요?]
    Q -->|응| RE[다시 가드레일<br/>지금 World State로]
    Q -->|아니 · 새 말 · 정지| X[취소]
    RE -->|통과 + 손 감지 신선 + 손 없음| J[hub.start_job<br/>Skill 실행 스레드]
    RE -->|그 밖| HOLD[보류 + 이유 말하기]
    J --> R[결과 기록 · 말하기]
```

6단계는 화면에 듣기, 계획, 안전, 확인, 실행, 결과로 보인다. 정지와 앱 조작은 6단계를 움직이지 않는다.

```mermaid
sequenceDiagram
    actor User as 작업자
    participant Ear as 귀 스레드
    participant Brain as 두뇌
    participant Plan as 계획기 (별도 스레드)
    participant Gate as 가드레일
    participant Hub as 장치 모음
    participant Arm as SO-101

    User->>Ear: "써스데이, 노랑 블록 줘"
    Ear->>Brain: hear(Utterance)
    Brain->>Plan: 말 + World State + Skill 목록
    Plan-->>Brain: Plan JSON
    Brain->>Gate: 검사
    Gate-->>Brain: OK
    Brain-->>User: "...괜찮으세요?" (말하고 질문 번호를 붙임)
    User->>Ear: "응"
    Ear->>Brain: hear(Utterance)
    Brain->>Gate: 지금 World State로 다시 검사
    Gate-->>Brain: OK + 검사한 단계
    Brain->>Hub: start_job (손 감지 · 정지 번호를 마지막으로 확인)
    Hub->>Arm: Skill 단계 실행
    Hub-->>Brain: 작업 끝 (tick이 결과 기록)
    Brain-->>User: "다 했어요."
```

- 로봇 계획의 "응"은 말이나 글자 칸으로만 받는다. 화면 버튼으로 승인하는 조작은 만들지 않았다. 화면 확인 창은 앱 조작(토크 끄기)만 확인한다.
- 질문 자리는 하나다. 새 말이 오면 기다리던 질문은 취소한다.
- 질문이 나오기 전에 한 대답은 대답으로 받지 않는다.
- 확인 질문은 계획기가 쓴 문장이 아니라 가드레일이 검사한 단계(물건과 칸)로 만든 문장과 맞는지 본다. 실행 직전에 다시 검사한 동작이 확인한 동작과 다르면 실행하지 않는다.
- 정리 제안("정리해 줘" 또는 로봇이 먼저 거는 말)은 계산하고 안전 검사한 뒤 묻는다. "응" 직전에 다시 계산하고 검사한다. 로봇이 먼저 거는 제안은 전달 칸에 조각이 남아 있고 한동안 조용할 때만 건다.
- World State는 작업대 보기 스레드가 위 카메라 화면으로 만든다. `--mock`에서는 손으로 쓴 샘플(T 조각이 S3)을 쓴다. 샘플로는 놓은 결과를 확인하지 못한다.
- 믿을 수 있는 World State가 없으면 로봇 명령은 확인 질문 없이 보류되고 이유를 말로 알린다. 위 카메라 보정이나 분할 모델이 없을 때, 화면이 `world_fresh_s`보다 오래됐을 때, 팔이 움직인 뒤 새 화면을 아직 못 봤을 때가 그렇다.
- Skill은 첫 단계 직전에 가드레일이 본 World State가 낡지 않았는지 다시 본다. 놓은 뒤에는 팔이 멈춘 뒤 찍힌 새 화면으로 결과를 확인한다.
- 실행이 끝났어도 정지나 화면 소식 끊김이 걸렸으면 성공으로 기록하지 않는다.

### 10-3. 스레드 구성

| 스레드 | 이름 | 하는 일 | 주기 |
|---|---|---|---|
| 화면 서버 | uvicorn | WebSocket 상태 보내기, 조작 받기, 카메라 영상 | 상태 초당 10번 (기본값) |
| 두뇌 시계 | `brain-tick` | 실행 결과 기록, 손 감지 멈춤 정지, 확인 시간, 먼저 말 걸기 | 0.2초쯤마다 |
| 계획 | `brain-think` | 계획기(LLM)와 가드레일. 계획하는 동안 귀는 "멈춰"를 계속 듣는다 | 말 한 마디마다 |
| 귀 | `voice-ear` | 마이크 → 말 조각 → 음성 인식 → 호출어 판단 → 두뇌 | 말 한 마디마다 |
| 입 | `voice-mouth` | 두뇌가 할 말을 큐에 받아 한 문장씩 소리 내기 | 문장마다 |
| 눈 | `eyes` | 위 카메라 마지막 화면에서 손 감지 → 두뇌 | 0.5초 (`safety.eyes_period_s`) |
| 손짓 | `gesture` | 노트북 카메라 → 손 커서·집기 | 약 14번/초 (최대치, 추론이 느리면 느려짐) |
| 작업대 보기 | `world` | 위 카메라 마지막 화면 → World State. 밀린 화면은 쌓지 않고 최신 화면만 본다 | 1초 (`safety.world_period_s`, 계산이 더 느리면 그만큼 늦어짐) |
| 작업 | `skill-job` | Skill 단계 실행 | 실행 동안 |
| 화면 소식 감시 | `skill-job-watch` | 실행 중 `beat`가 끊겼는지 0.2초마다 봄 | 실행 동안 |
| 녹화 | (녹화 한 번마다 하나) | 위·손목 카메라 마지막 화면을 MP4와 JSON 줄로 | 설정 fps (기본 15) |
| 카메라·팔·원격조작 일꾼 | 허브 안 | 마지막 화면 들고 있기, 관절값·모터 온도 읽기, 리더 → 팔로워 | 카메라 속도, 30번/초(온도 2초), 60번/초 |

- 화면 서버 안에는 ■ 정지, 정지 풀기, 화면 소식(`beat`), 일반 조작, 내려받기를 각각 따로 맡는 일꾼 묶음이 있다. 일반 조작이 밀려도 ■ 정지와 `beat`는 바로 간다.
- 카메라는 허브가 한 번만 연다. 눈, 손짓, 작업대 보기, 녹화는 허브가 들고 있는 마지막 화면을 읽기만 한다.
- 귀·눈·손짓 스레드는 로봇에 직접 닿지 않는다. 두뇌의 함수(`hear`, `eyes`)나 화면을 거친다. 작업대 보기 스레드도 로봇을 움직이지 않고, 허브의 카메라와 팔 상태를 읽기만 한다.

### 10-4. 설정

설정은 `config/hanbang_v2.yaml`이고 읽는 코드는 `app/core/config_v2.py`다. 장치 포트와 카메라 번호는 `config/devices.yaml`을 그대로 읽는다. 값이 틀리면 켜기 전에 멈춘다. 틀린 안전 값으로 조용히 켜지지 않게 하려는 것이다.

| 설정 | 기본값 | 뜻 |
|---|---|---|
| `safety.heartbeat_s` | 3.0초 | 실행 중 화면 소식이 이만큼 끊기면 팔을 세운다 |
| `safety.hand_fresh_s` | 4.0초 | 손 감지가 이만큼 안 돌았으면 팔을 움직이지 않는다 |
| `safety.eyes_period_s` | 0.5초 | 위 카메라 손 감지 주기 (노트북 부하는 확인 필요) |
| `safety.world_period_s` | 1.0초 | 위 카메라로 World State를 만드는 주기 |
| `safety.world_fresh_s` | 10.0초 | 이보다 오래된 화면으로 만든 World State는 쓰지 않는다 |
| `confirm_timeout_s` | 10.0초 | 토크 끄기 확인 창 제한 시간 |
| `voice.answer_timeout_s` | 8.0초 | 물은 뒤 호출어 없이 대답을 받는 시간 |
| `gate.max_steps` | 12 | 계획 단계 수 상한 |
| `record.*` | 15 fps, 10분, 2GB | 녹화 박자, 최대 길이, 남은 디스크 하한 |

### 10-5. 안전 장치

두뇌는 팔을 움직이기 전과 움직이는 동안 아래를 지킨다. 하나씩 `tests/test_brain_v2.py`로 확인한다 (테스트를 이 문서 작성 중에 실행하지는 않았다).

| 안전 장치 | 하는 일 | 맡은 곳 |
|---|---|---|
| 실행 직전 다시 검사 | "응"을 받은 뒤 지금 World State로 가드레일을 다시 통과해야 한다 | 두뇌 |
| 손 감지 신선도 | 손 감지가 `hand_fresh_s`보다 오래 안 돌았으면 시작하지 않는다 | 두뇌 `_hand_fresh` |
| 시작 직전 마지막 확인 | `start_job`이 자리를 잡는 같은 잠금 안에서 정지 번호와 손을 한 번 더 본다 | 두뇌 → hub `guard` |
| 손 정지 | 팔이 움직이는 중(원격조작 포함) 손이 보이면 모든 팔을 세운다 | 두뇌 `eyes` |
| 손 감지 멈춤 정지 | 실행·원격조작 중 손 감지가 멈추면 팔을 세운다 | 두뇌 `tick` |
| 화면 소식 감시 | 실행 중 `beat`가 `heartbeat_s` 넘게 끊기면 팔을 세운다 | hub `skill-job-watch` |
| ■ 정지 | `stop_all` 한 번의 호출. 팔로워는 그 자리에서 멈추고 리더는 토크가 풀린다. 계획기·가드레일을 거치지 않는다 | hub, 화면 서버 전용 스레드 |
| 정지 뒤 옛 계획 버리기 | 정지가 있으면 기다리던 질문과 생각 중이던 계획을 버린다. 정지 전에 말하기 시작한 명령은 실행하지 않는다 | 두뇌 |
| 정지 풀기는 사람만 | 화면에서 풀거나, 말로 "정지 풀어" 라고 하면 "정지를 풀까요?" 를 묻고 "응" 대답을 받아 푼다. 말로는 작업대 전체 정지만 풀고, 팔 하나 정지는 화면으로 안내한다. 풀기 뒤 정지가 다시 눌렸거나(정지 횟수가 달라짐) 작업이 안 끝났으면 풀지 않는다. 풀어도 바로 움직이지 않는다 | 두뇌 · hub `release_all` |
| 정지 실패 알림 | 정지 명령이 실패한 팔이 있으면 "멀티탭을 꺼 주세요"라고 알린다 | 두뇌 |
| 움직이기 전에는 늘 묻는다 | v2에는 자동 모드가 없다 | 두뇌 |

손이 보일 때의 규칙은 팀 결정 D-20(12/07, [decisions.md](plan/decisions.md))을 따른다.
- 사람 구역과 건넴 띠의 손은 무시한다.
- 로봇 구역의 손은 가까운 팔만 멈춘다.
- 구역을 모르면 모든 팔을 멈춘다.

눈 스레드는 위 카메라가 없거나, 화면이 오래됐거나, 같은 화면이거나, 모델이 없거나, 추론이 실패하면 두뇌를 부르지 않는다. 손이 없다고 거짓으로 알리지 않기 위해서다. 알리지 않으면 두뇌의 손 감지 시각이 낡아져서 새 작업이 시작되지 않고, 도는 작업은 두뇌 시계가 세운다.

카메라 손 감지만으로 안전을 보장하지 않는다는 8장의 원칙은 그대로다. 하드웨어 비상 정지는 Pico 버튼이 따로 맡고, 화면은 Pico 상태를 읽기만 한다.
