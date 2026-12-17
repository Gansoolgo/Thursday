# 시스템 아키텍처 (High Level Design)

결론: 노트북 한 대의 앱(한방 v2)이 보고 · 듣고 · 판단하고, 가드레일을 통과한 Skill로만 SO-101 두 대를 움직인다. 소마 큐브 조립은 판독기가 다음 조각을 정하고 팔은 그 조각만 건넨다. 비상 정지는 노트북이 아니라 Pico 보드가 맡는다.

- 말로 시킨 일: 말 → 계획(규칙 먼저, 못 알아들은 말만 로컬 LLM, JSON) → 가드레일 → Skill → 결과를 말함.
- 조립: "조립 시작" → 판독기가 다음 조각과 자리를 뽑아 점선으로 보임 → 그 조각 쪽 팔이 집어 기다림 → 손바닥이나 전달 칸에 놓음 → 7개까지 되풀이.
- AI가 판단하는 부분(음성 인식, 조각 · 손바닥 분할, LLM 계획)과 규칙 · 계산으로 정하는 부분(조립 순서, 가드레일, 움직임, 정지)을 나눈다.
- LLM은 모터를 직접 움직이지 않는다. 조립 순서와 정지에는 LLM을 쓰지 않는다.

낯선 말은 [용어집](guide/glossary.md)에 있다. 발표용 그림은 `docs/presentation/`에 따로 둔다.

> 기준: PR #297 (판독기 주도 조립, 2026-12-17) 코드와 `config/` 기본값. 이 PC 에서만 바꾼 설정은 넣지 않았다.

## 목차
1. [전체 구조](#1-전체-구조)
2. [장치 배치](#2-장치-배치)
3. [구성 요소](#3-구성-요소)
4. [스레드](#4-스레드)
5. [데이터 형식 (클래스 다이어그램)](#5-데이터-형식-클래스-다이어그램)
6. [동작 흐름](#6-동작-흐름)
7. [두뇌 상태](#7-두뇌-상태)
8. [안전 설계](#8-안전-설계)
9. [설정](#9-설정)
10. [범용성을 만드는 구조](#10-범용성을-만드는-구조)
11. [폴더 구조](#11-폴더-구조)

---

## 1. 전체 구조

입력 → 인식 → 판단 → 가드레일 → 실행이다. 주황은 학습한 AI 모델, 파랑은 규칙 · 계산, 빨강은 안전이다.

```mermaid
flowchart LR
    subgraph IN[입력]
        MIC[마이크<br/>호출어 써스데이]
        TOP[위 카메라 HP60C<br/>색 + 깊이]
        SIDE[측면 카메라 HP60C]
    end

    subgraph SEE[인식]
        ASR[음성 인식<br/>Whisper · iGPU]
        PALM[손 · 손바닥<br/>MediaPipe + hand3 · CPU]
        SEG[조각 분할 → World State<br/>YOLO soma_seg · CPU]
        CUBE[판독기<br/>깊이 높이 + 색으로 큐브 읽기]
    end

    subgraph THINK[판단]
        PLAN[계획기<br/>규칙 먼저 · 못 알아들은 말만 Phi-4-mini]
        BRAIN[두뇌<br/>0.2초마다 판단 · 조립 흐름 · 건네기 · 정리]
        RP[판독기 계획<br/>다음 조각 · 자리 뽑기 · 점선 고정]
    end

    GATE{가드레일<br/>실행 직전 검사}

    subgraph ACT[실행 · 출력]
        SK[Skill<br/>집기 · 손바닥에 놓기 · 되돌리기 · 접기]
        ARM[SO-101 팔로워 2대]
        SPK[스피커 · 화면]
    end

    PICO[Pico 비상 정지]

    MIC --> ASR --> PLAN --> BRAIN
    TOP --> PALM --> BRAIN
    TOP --> SEG --> BRAIN
    TOP --> CUBE
    SIDE --> CUBE --> RP --> BRAIN
    BRAIN --> GATE -->|통과| SK --> ARM
    GATE -->|거절 · 되묻기| SPK
    BRAIN --> SPK
    RP -->|점선| SPK
    PICO ==>|직접 세움| ARM
    PICO -.상태 → 앱도 멈춤.-> BRAIN

    classDef ai fill:#ffe5cc,stroke:#e67e22
    classDef det fill:#dbeafe,stroke:#2563eb
    classDef safe fill:#fde2e1,stroke:#c7372f
    class ASR,PALM,SEG ai
    class PLAN,BRAIN,RP,CUBE,SK det
    class GATE,PICO safe
```

- 계획기는 규칙(`rule_plan`)을 먼저 쓰고, 규칙이 못 잡은 말만 LLM에 보낸다. LLM이 낸 계획은 다시 검사하고, 추측한 계획은 실행하지 않고 "○ 조각 드릴까요?"로 묻는다 (`app/core/planner.py` `plan_hybrid`).
- 판독기는 신경망이 아니다. 위 · 측면 카메라의 깊이 높이 지도와 색표로 큐브에 놓인 조각을 읽는다 (`app/vision/cube_live*.py`).
- 판독기 계획은 무엇을 건넬지만 정한다. 팔을 움직이는 길은 말로 시킨 일과 같이 가드레일 → 장치 모음(hub) → Skill이다.

## 2. 장치 배치

모든 계산은 Intel Core Ultra 5 225H 노트북 한 대에서 한다. 인터넷은 쓰지 않는다. 추론 장치는 `config/devices.yaml`의 `inference`에서 읽는다.

```mermaid
flowchart LR
    subgraph PC[노트북 · Windows 11]
        subgraph GPU[iGPU]
            LLM[계획 LLM<br/>Phi-4-mini-instruct INT4]
            WH[음성 인식<br/>Whisper large-v3-turbo INT8]
        end
        subgraph CPU[CPU]
            SEGc[조각 분할 YOLO26n-seg]
            HAND[손바닥 분할 hand3 · MediaPipe 손]
            APP[앱 서버 · 두뇌 · 판독기<br/>가드레일 · IK]
        end
        NPU[NPU<br/>기본 설정에서는 비어 있음]
        LAUNCH[데스크톱 런처 Electron] --> APP
        APP <-->|WebSocket| WEB[화면 창 127.0.0.1:8502]
    end
    TOPc[위 카메라 HP60C] -->|USB| PC
    SIDEc[측면 카메라 HP60C] -->|USB| PC
    WRc[손목 카메라 2대<br/>기본 꺼짐] -->|USB| PC
    MICS[마이크 · 스피커] --- PC
    PC <-->|USB 가상 COM 3개| PICO[Pico 2 W<br/>빨간 · 초록 버튼]
    PICO <-->|서보 신호 UART| ARMS[SO-101 팔로워 2대]
```

| 장치 | 맡는 일 | 정하는 곳 |
|---|---|---|
| iGPU | 계획 LLM, 음성 인식 | `inference.llm: GPU` · `inference.asr: GPU` |
| CPU | 조각 분할 | `inference.soma_seg` 없음 → 코드 기본값 CPU (`app/vision/world_state.py`). 12/14 실물 시험은 NPU 로 바꿔 돌렸다 |
| CPU | 손바닥 분할 · 손 찾기 | `inference.hand3: CPU`, MediaPipe 는 장치를 정하지 않음 |
| CPU | 앱 · 두뇌 · 판독기 · 가드레일 · IK | 따로 정하지 않음 |
| NPU | 기본값으로는 쓰지 않음 | `inference`에 NPU 배정 없음 |

- 팔 신호선은 Pico를 거친다. Pico는 노트북에 가상 COM 3개(팔로워 1 버스, 팔로워 2 버스, 제어)로 보인다 ([firmware/pico_estop/README.md](../firmware/pico_estop/README.md)).
- 팔 포트는 `devices.yaml` `robots`의 `port`를 먼저 쓰고, 비어 있으면 서보 기판 시리얼 번호로 찾는다 (`app/hw/robot.py` `pick_port`). Pico를 거치면 포트가 Pico 시리얼로 보여 시리얼로는 못 찾으므로 `port`를 적는다.
- 리더 팔 2대는 원격조작에만 쓴다. 조립과 건네기에는 쓰지 않는다.
- 손목 카메라와 측면 카메라로 집기를 돕는 기능은 기본값이 꺼져 있다 (`hanbang_v2.yaml` `camera_assist`). 측면 카메라는 판독기와 손바닥 화면에 쓴다.

## 3. 구성 요소

한 Python 프로세스 안에서 돈다. 팔과 카메라는 장치 모음(`app/hw/hub.py`)만 만진다.

```mermaid
flowchart TD
    subgraph UI[화면]
        LAUNCH[desktop/main.js<br/>런처 · 종료 코드 75면 서버만 다시 켬]
        WEB[브라우저 창<br/>운영 · 기록 · 그래프 · 설정 탭 · ■ 정지]
    end
    subgraph SRV[화면 서버 app/ui/v2]
        S1[server.py<br/>WebSocket · 카메라 영상 · Pico 감시]
        S2[runtime.py<br/>부품 조립 · keep_going 적용]
        S3[cube.py<br/>판독 스레드]
    end
    subgraph CORE[두뇌 app/core]
        BR[brain.py<br/>말 나누기 · 확인 · 실행 · 먼저 말 걸기]
        ASM[assembly.py<br/>조립 흐름]
        RP[reader_plan.py<br/>판독기 계획]
        PL[planner.py<br/>계획기]
        GT[safety_gate.py<br/>가드레일]
        ANS[answer.py<br/>말 대답]
        ETC[errand · layout · readiness<br/>finish · pico_voice · used_watch]
    end
    subgraph LOOPS[스레드]
        EAR[voice_loop.py 귀 · 입]
        EYE[eyes_loop.py 눈]
        WLD[world_loop.py 작업대 보기]
    end
    subgraph SKILLS[Skill app/skills]
        BH[band_handover.py<br/>집어 들기 · 손바닥에 놓기 · 되돌리기 · 집게 닫아 보기]
        PP[pick_place.py<br/>칸에 놓기 · 전달 칸]
        SB[standby.py<br/>준비 자세 · 접기 · 펴기]
        MO[motion.py · ik.py<br/>관절 길 · 확인 범위]
    end
    HUB[app/hw/hub.py<br/>팔 4 · 카메라 · 팔별 작업 스레드 · ■ 정지]
    PICO[app/hw/pico.py<br/>Pico 상태 읽기만]

    LAUNCH --> WEB <--> S1
    S2 -.조립.-> BR
    S1 -->|조작 · beat| BR
    S1 -->|Pico 상태| BR
    PICO --> S1
    EAR -->|말| BR
    EYE -->|손 · 손바닥| BR
    WLD -->|World State| BR
    S3 --> RP
    BR --> PL --> GT
    BR --> ANS
    BR --> ASM --> RP
    ASM --> GT
    BR --> ETC
    GT -->|통과| HUB
    HUB --> BH & PP & SB
    BH & PP & SB --> MO
    BR -->|stop_all · stop_arm| HUB
```

| 구성 요소 | 파일 | 하는 일 | 하지 않는 일 |
|---|---|---|---|
| 두뇌 | `app/core/brain.py` | 말 나누기, 6단계 진행, 확인, 실행 시작, Pico 상태 따르기, 먼저 말 걸기 | 모터를 직접 만지기 (hub를 거친다) |
| 조립 흐름 | `app/core/assembly.py` | "조립 시작" 뒤 두 팔 나눠 집기, 기다리는 자리에서 쥐고 기다리기, 건네기, 못 집었을 때 이어 가기 | 조각마다 묻기, 순서 정하기 |
| 판독기 계획 | `app/core/reader_plan.py` | 다음 조각과 자리 뽑기, 점선 고정, 놓인 조각 기록, 못 집은 조각 미루기 | 팔 · 카메라 만지기 (계산만) |
| 판독 스레드 | `app/ui/v2/cube.py` | 판독기 결과를 계획에 넣기, 빈 판 5초면 새 판 | 팔 움직이기 |
| 계획기 | `app/core/planner.py` | 말 → Skill 계획 JSON. 규칙 먼저, 못 알아들은 말만 LLM | 모터 명령, 가드레일 규칙 바꾸기 |
| 가드레일 | `app/core/safety_gate.py` | 형식 · 대상 · 칸 · 닿는 범위 · 재시도 수 검사 | 계획 고치기 (거절 · 되묻기만) |
| 말 대답 | `app/core/answer.py` | 사실 질문은 규칙으로, 그 밖은 LLM으로 짧게 대답 | 계획, 팔 움직이기 |
| 맡긴 정리 · 정리 계산 | `app/core/errand.py` · `layout.py` | 떠남 + 정리 말 기억, 칸 밖 조각을 빈 수납칸에 배정 | 팔 움직이기 (두뇌 몫) |
| 준비 점검 | `app/core/readiness.py` | 켤 때 팔 · 토크 · 자세 · 작업대 보기 · 손 감지 · 계획기 점검 | 팔 움직이기 |
| 끝내기 | `app/core/finish.py` | "그만하자" · 종료 때 쥔 조각을 놓고 접기 | |
| Pico 안내 | `app/core/pico_voice.py` | "빨간 버튼을 돌려 주세요" → "초록 버튼을 눌러 주세요" 안내 | Pico 에 명령 보내기 |
| 손바닥 건네기 | `app/skills/band_handover.py` | 집어 들기(`pick_hold`), 손바닥에 놓기(`hand_over`), 칸에 되돌리기(`place_back`), 집게 닫아 보기(`grip_check`) | 판단 |
| 준비 자세 · 접기 | `app/skills/standby.py` | 준비 자세 · 접힌 자세로 옮기기, 펴기 | 판단 |
| 움직임 계산 | `app/skills/motion.py` | 관절 길, 확인 범위, 지나는 길 높이 검사, 빈 손 이동 속도 20% | 판단 |
| 장치 모음 | `app/hw/hub.py` | 팔 4 · 카메라 연결, 팔별 작업 스레드, ■ 정지, 화면 소식 감시 | 판단 |
| 화면 서버 | `app/ui/v2/server.py` | WebSocket 상태 · 조작, 카메라 영상, Pico 초록 버튼 뒤 종료 코드 75로 끝내기 | 로봇 계획 승인 |

## 4. 스레드

| 스레드 | 하는 일 | 주기 |
|---|---|---|
| `brain-tick` | Pico 상태 반영 → 두뇌 `tick` (조립 한 걸음, 접기, 자동 정리, 이어 가기) | 0.2초 |
| uvicorn | WebSocket 상태 보내기 · 조작 받기. 화면은 0.5초마다 `beat` | 상태 초당 10번 |
| `brain-think` | 계획기와 가드레일. 계획하는 동안 귀는 "멈춰"를 계속 듣는다 | 말 한 마디마다 |
| `llm-warm` | 켤 때 LLM을 미리 읽음 | 켤 때 한 번 |
| `voice-ear` · `voice-mic` · `voice-hear` · `voice-mouth` | 마이크 → 음성 인식 → 호출어 판단 → 두뇌, 할 말을 한 문장씩 소리로 | 말 조각마다 |
| `eyes` | 위 카메라에서 손 찾기 → 두뇌 | 0.5초 |
| `palm` | 새 위 카메라 화면마다 손바닥 · 그리퍼 도착 분할 | 화면마다 |
| `palm-side` | 측면 카메라 손바닥 (화면이 볼 때만) | 0.2초 |
| `world` | 위 카메라 → 조각 분할 → World State | 1초 |
| `cube` | 위 · 측면 카메라 → 판독기 → 판독기 계획 | 0.5초 |
| Pico 감시 | 제어 COM 에서 Pico 상태 읽기만 | 0.5초 |
| `connect-at-start` | 켤 때 다 연결 → 준비 점검 | 켤 때 한 번 |
| `calib` | 위 · 측면 카메라 보정 검사 | 연결될 때 |
| `skill-job` · `skill-job-watch` | 팔별 Skill 실행, `beat`가 3초 끊기면 팔 정지 | 실행 동안 · 0.2초 |
| 팔 일꾼 (hub 안) | 관절값 읽기 (온도는 2초) | 30번/초 |
| `recorder` | 위 · 손목 카메라 녹화 | 녹화할 때만 |

- 작업 스레드는 팔마다 따로 잡는다. 조립에서 팔 1이 건네는 동안 팔 2는 다음 조각을 집는다.
- 카메라는 hub가 한 번만 연다. 눈 · 작업대 보기 · 판독 · 녹화는 hub가 들고 있는 마지막 화면을 읽기만 한다.
- 귀 · 눈 · 판독 스레드는 로봇에 직접 닿지 않는다. 두뇌 함수나 판독기 계획을 거친다.
- 손짓 스레드(`gesture`)는 `gesture.camera: none`이라 돌지 않는다.

## 5. 데이터 형식 (클래스 다이어그램)

모듈 사이에 주고받는 데이터다. 코드는 `app/core/types.py`이고, 필드 · JSON 스키마 · 실패 코드는 [interfaces.md](interfaces.md)에 있다.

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
        +Optional~str~ slot_id
    }
    class Slot {
        +str id
        +str zone
        +Tuple center_mm
        +Optional~str~ occupied_by
    }
    class HandInfo {
        +Tuple pose_mm
        +bool still
        +str zone
    }
    class Plan {
        +str decision
        +List~PlanStep~ steps
        +Optional~str~ question
    }
    class PlanStep {
        +str skill
        +Optional~str~ object_id
        +Optional~str~ slot_id
    }
    class GateDecision {
        +str verdict
        +Optional~str~ reason_code
        +Optional~Plan~ checked_plan
    }
    class SkillResult {
        +str status
        +Optional~str~ failure_code
        +Dict observations
    }
    class Skill {
        <<interface>>
        +check_precondition(step, world)
        +execute(step, world) SkillResult
    }
    class ReaderPlan["판독기 계획 (ReaderPlan)"] {
        +Step shown
        +Step queued
        +Dict placed
        +Step placing
        +Set delayed
        +ensure() · observe() · pick_failed() · unstick()
    }
    class Step {
        +str piece
        +frozenset cells
        +bool forced
    }
    class Assembly["조립 흐름 (Assembly)"] {
        +bool keep_going
        +bool palm_fixed
        +bool fold_after_miss
        +start() · tick() · ask_give()
    }

    WorldState "1" *-- "many" ObjectInfo
    WorldState "1" *-- "many" Slot
    WorldState "1" *-- "many" HandInfo
    Plan "1" *-- "many" PlanStep
    GateDecision ..> Plan : 검사한 계획
    Skill ..> SkillResult : 반환
    Skill <|.. PickPlaceSkill
    Skill <|.. HandOverSkill
    ReaderPlan "1" *-- "2" Step : shown · queued
    Assembly --> ReaderPlan : 무엇을 집을지 묻기
    Assembly ..> GateDecision : 조각마다 가드레일
```

- 계획기(`plan_hybrid`)와 가드레일(`safety_gate.validate`)은 클래스가 아니라 함수다.
- 등록한 Skill은 `config/safety.yaml`의 `skills:` 한 곳에 둔다: `pick_place`, `hand_over`, `optimize_layout`, `verify_result`.
- `verify_result`는 등록만 했고 구현 전이다. 실행하면 `UNAVAILABLE`이 나온다.
- 조립의 손바닥 건네기(`BandHandover`)는 등록한 Skill이 아니다. 조립 흐름이 가드레일을 거친 뒤 hub 작업으로 부른다.

| Skill | 인자 | 실행 조건 | 성공 판정 |
|---|---|---|---|
| `pick_place` | object_id, slot_id | 대상 있음, 목표 칸 빔, 닿는 팔 있음 | 놓은 뒤 대상이 목표 칸에 있음 |
| `hand_over` | object_id | 집는 팔의 전달 칸(H1 · H2)이 빔 | 대상이 전달 칸에 있음 |
| `optimize_layout` | 없음 | 물건 · 칸 인자가 없음 | 정리 제안(pick_place 목록)을 돌려줌 |
| `verify_result` | object_id, slot_id | 최신 World State | 구현 전 |

## 6. 동작 흐름

### 6-1. 앱 켜기와 준비 상태

앱을 켜면 팔과 카메라를 다 연결하고, 팔은 접힌 자세로 쉬다가 일을 시키면 펴기부터 한다.

```mermaid
flowchart TD
    ON[앱 켜기<br/>런처 또는 python -m app.ui.v2] --> CON[팔 · 카메라 다 연결]
    CON --> CHK[준비 점검<br/>팔 연결 · 토크 · 자세 · 작업대 보기 · 손 감지 · 계획기]
    CHK -.빠진 것.-> SAY[빠진 것만 한 번 말함]
    CHK -->|안 접혀 있음| FOLD["팔을 접을게요" → 접힌 자세로 저속]
    CHK -->|이미 접혀 있음| REST[접힌 자세로 쉼]
    FOLD --> REST
    REST -->|일을 시킴| UNF[펴기부터 · 따로 묻지 않음]
    UNF --> WORK[일 하기]
    WORK -->|잘 끝남| FOLD
    CMD["팔 접어 줘 · 다 끝났어 · 그만하자"] -->|사람이 시킨 일 · 바로| FOLD
```

- 접힌 자세(`fold`)와 준비 자세(`standby`) 모두 일을 시작할 수 있는 자세다.
- Pico 초록 버튼으로 다시 켠 직후의 접기는 집게가 반쯤 닫혀 있어도 접는다 (8-3).
- 팔이 사람 구역 · 건넴 띠 · 다른 팔 쪽에 있어도 스스로 들어 올려 돌아온다 (`fold_anywhere`). 들 수 없거나 다른 팔에 너무 가까우면 사람에게 팔을 들어 달라고 부탁한다.
- 쉬는 자리(준비 자세 · 접힌 자세 · 건넨 뒤)에서는 빈 집게를 닫고 손목을 반듯하게 둔다 (`wrist_roll`).

### 6-2. 말에서 결과까지

말 한 마디는 두뇌의 `hear`에서 아래 순서로 갈래를 탄다. 설정 탭 글자 칸에 쓴 말도 같은 길로 들어온다.

```mermaid
flowchart TD
    U[말 또는 글자 칸] --> H{hear}
    H -->|1 정지 말| S[■ 정지<br/>계획기 · 가드레일 안 거침]
    H -->|2 정지 전에 시작한 말| IG[실행 안 함]
    H -->|3 기다리던 질문의 대답| A[그 질문 처리]
    H -->|4 새 말| NEW[기다리던 질문 취소]
    NEW -->|떠남 + 정리 말| ER[맡긴 정리<br/>묻지 않음 · 10분]
    NEW -->|조립 시작 · 이어서| ASM[조립 흐름 6-3]
    NEW -->|접기 · 준비 자세 말| FOLD[접힌 자세 · 준비 자세로 저속]
    NEW -->|정지 풀기 · 상태 질문| REL[말 확인 · 말 대답]
    NEW -->|앱 조작| AC[app_control<br/>가드레일 없음 · 팔 안 움직임]
    NEW -->|그 밖| T[계획 스레드]
    T -->|질문 · 인사| ANS[answer.py · 말로만 대답]
    T -->|조립이 쥔 조각을 달라는 말| GIVE[그 팔이 순서와 상관없이 건넴]
    T -->|로봇 계획| G{가드레일}
    G -->|REJECT| SAY[이유를 말하고 끝]
    G -->|ASK| ASK2[되묻기]
    G -->|OK| RE[실행 직전 다시 가드레일<br/>지금 World State로]
    RE -->|통과| J[hub.start_job · Skill 실행]
    RE -->|그 밖| HOLD[보류 + 이유 말하기]
    J --> R[결과를 말함]
```

"T 조각 줘"처럼 말로 시킨 건네기는 그 팔의 전달 칸(H1 · H2)에 놓는다. 손바닥에 놓는 건네기는 조립 흐름에만 있다.

```mermaid
sequenceDiagram
    actor User as 작업자
    participant Ear as 귀
    participant Brain as 두뇌
    participant Plan as 계획기 (규칙 → LLM)
    participant Gate as 가드레일
    participant Hub as 장치 모음
    participant Skill as hand_over

    User->>Ear: "써스데이, T 조각 줘"
    Ear->>Brain: hear(Utterance)
    Brain->>Plan: 말 + World State 요약 + Skill 목록
    Note over Plan: 규칙이 알아들으면 바로, 못 알아들으면 Phi-4-mini
    Plan->>Gate: validate(plan, world)
    Gate-->>Brain: OK
    Brain-->>User: 할 일을 말함 (묻지 않음)
    Brain->>Gate: 지금 World State로 다시 검사
    Gate-->>Brain: OK + 검사한 단계
    Brain->>Hub: start_job(쉬는 팔)
    Hub->>Skill: execute (접혀 있으면 펴기부터)
    Note over Skill: 집기 → 그 팔 전달 칸에 놓기 → 새 화면으로 확인
    Skill-->>Hub: SkillResult
    Hub-->>Brain: 작업 끝
    Brain-->>User: 결과를 말함
```

확인은 누가 먼저 시작했나로 나눈다 (D-01 · D-18).
- 사람이 시킨 일은 가드레일을 통과하면 묻지 않고 바로 실행한다 (`confirm_commands: false`).
- 로봇이 먼저 하는 일(정리 제안, 범위 밖 팔의 준비 자세 제안)과 가드레일 되묻기는 묻고 "응"을 받는다.
- 앱을 켰을 때와 일이 잘 끝났을 때 접기, 칸 밖 조각 자동 정리는 로봇이 먼저 하지만 묻지 않는다. 할 말을 다 한 뒤 움직인다.
- "응"은 말이나 글자 칸으로만 받는다. 화면 버튼으로 로봇 계획을 승인하지 않는다.
- 실행 직전에 지금 World State로 가드레일을 다시 통과해야 한다. 다시 검사한 동작이 처음과 다르면 실행하지 않는다.
- 작업대 보기가 잠깐 결과를 못 내면 거절하지 않고 최대 15초 기다리며 "작업대를 보는 중이에요"를 한 번 말한다.

### 6-3. 조립 흐름 (판독기 주도)

결론: "조립 시작" 한 마디가 확인이다. 판독기가 다음 조각과 자리를 정하고, 그 조각 쪽 팔이 집어 건넨다. 조각마다 가드레일은 거친다. 켜는 곳은 `config/cube_live.yaml`의 `reader_led`다 (`false`면 예전 고르기).

```mermaid
flowchart TD
    S["써스데이, 조립 시작"] --> CK{시작할 수 있나<br/>정지 · 보정 · World State}
    CK -->|아니| WHY[이유를 말함]
    CK -->|새 조립| Q["조각 전달을 시작할까요?"]
    CK -->|이어 하는 조립| CHOOSE
    Q -->|응| CHOOSE[판독기 계획이 다음 조각 · 자리를 뽑음<br/>해답이 이어지는 자리 중 무작위]
    Q -->|내가 할게| PERSON[사람이 첫 조각부터]
    PERSON --> CHOOSE
    CHOOSE --> DASH[화면에 점선으로 고정]
    DASH --> PICK[그 조각 쪽 팔이 집어 듦<br/>다른 팔은 그다음 조각을 미리 집음]
    PICK -->|못 집음| MISS[6-5 못 집었을 때]
    PICK --> WAIT[기다리는 자리에서 쥐고 기다림<br/>#quot;B 들고 있어요. 왼쪽에 손을 펴 주세요.#quot;]
    WAIT --> HAND{건넴 띠 그 팔 쪽에<br/>멈춘 손바닥?}
    HAND -->|예| PALM[처음 본 손바닥 자리에 놓고 물러남]
    HAND -->|3초 지남 · 전달 칸 빔| SLOT[그 팔 전달 칸에 놓기]
    PALM --> PLACED[놓음 → 점선 칸 그대로 놓인 것으로 기록]
    SLOT --> PLACED
    PLACED -->|남음| CHOOSE
    PLACED -->|7개 다 놓고 쥔 조각 없음| END["조각을 다 건넸어요." → 팔 접기]
    END --> NEW[큐브를 치워 빈 판이 5초면 새 판 점선]
```

- 다음 조각은 해답 표(`soma.solutions`)에서 받침이 있고 이어지는 해답이 남는 자리 중 같은 확률로 뽑는다. 해답 수 · LLM으로 고르지 않는다 (`reader_plan._choose`).
- 판독기 계획은 그다음 조각(`queued`)을 지금 조각과 다른 팔 쪽에서 먼저 골라 둔다. 그 팔이 미리 집어 기다리는 자리에서 기다린다.
- 건넬 차례는 지금 점선 조각 하나뿐이다. 계획에 없는 쥔 조각이나 지금 조각을 막는 조각은 칸에 되돌린다 (`place_back`).
- 놓인 조각은 점선 칸 그대로 화면에 쌓는다. 판독기는 "그 조각이 큐브에 보이나"로만 써서 다음 점선으로 넘어간다. 판독 오류로 화면이 흔들리지 않게 하려는 것이다.
- 손바닥은 처음 본 자리에 고정해 놓는다 (`grasp.yaml palm_fixed`). 가는 동안 손을 다시 보지 않는다. 팔이 위 카메라에서 손을 가려 자꾸 서던 문제 때문이다.
- 조립 중 "B 조각 줘"처럼 팔이 쥔 조각을 달라고 하면, 순서와 상관없이 그 조각을 건넨다. 조립이 멈춰 있어도 건넨다.
- 사람이 수납칸에서 직접 가져간 조각도 센다 (`used_watch.py`).
- 건넨 뒤 예외 처리는 [2026-12-10_soma-delivery-exceptions.md](plan/proposals/2026-12-10_soma-delivery-exceptions.md) 8절에 있다.

조각 하나를 건네는 동안 구성 요소 사이의 순서다.

```mermaid
sequenceDiagram
    participant Cube as 판독 스레드
    participant RP as 판독기 계획
    participant Asm as 조립 흐름
    participant Gate as 가드레일
    participant Hub as 장치 모음
    participant BH as 손바닥 건네기
    actor User as 작업자

    Cube->>RP: ensure() · 첫 조각과 자리
    RP-->>Cube: 점선 (화면)
    Asm->>RP: 무엇을 집을까 (shown · queued)
    Asm->>Gate: 이 조각 건네기 검사
    Gate-->>Asm: OK
    Asm->>Hub: start_job(그 팔)
    Hub->>BH: pick_hold → 기다리는 자리
    Asm-->>User: "B 들고 있어요. 왼쪽에 손을 펴 주세요."
    User->>Asm: 건넴 띠에 손바닥 (눈 스레드)
    Asm->>Hub: start_job(hand_over, 고정한 손바닥 자리)
    Hub->>BH: 손바닥 위로 가서 집게를 열고 물러남
    BH-->>Asm: 성공
    Asm->>RP: 놓음 (given)
    Cube->>RP: observe() · 큐브에서 그 조각을 봄
    RP-->>Cube: 다음 점선
```

### 6-4. 판독기 계획의 조각 상태

조각 하나는 아래 상태를 지난다 (`app/core/reader_plan.py`).

```mermaid
stateDiagram-v2
    [*] --> queued: 그다음 조각으로 정함
    [*] --> shown: 지금 조각으로 정함
    queued --> shown: 앞 조각이 놓임
    shown --> placing: 팔이 건넴
    placing --> placed: 판독기가 큐브에서 봄 · 다음 건네기가 시작됨
    shown --> delayed: 두 번 못 집음
    delayed --> shown: 다른 후보가 없을 때 다시 뽑힘
    shown --> stuck: 미룬 조각밖에 없는데 또 못 집음
    stuck --> shown: unstick · 위 카메라로 다시 보고 집기
    placed --> [*]
```

- `shown`은 한 번 정하면 바꾸지 않는다. 못 집었을 때만 예외다.
- 7개를 다 놓기 전에는 빈 판으로 읽혀도 계획을 지우지 않는다.

### 6-5. 못 집었을 때

결론: 조립을 멈추지 않고 이어 간다 (`grasp.yaml keep_going` · `fold_after_miss`).

```mermaid
flowchart TD
    M[집기 실패] --> BACK[남은 길로 올라와 기다리는 자리로]
    BACK --> GC{집게를 닫아 봄<br/>grip_check}
    GC -->|다 닫힘 · 빈 집게| FOLD[접힌 자세로 갔다가<br/>접은 뒤 위 카메라로 다시 보고 집기]
    GC -->|덜 닫힘 · 끼임| PB[사람에게 주지 않고<br/>원래 칸에 되돌림 place_back]
    GC -->|모름| RETRY[접지 않고 그 자리에서 다시 집기]
    FOLD --> N{몇 번째 실패}
    RETRY --> N
    N -->|1번째| AGAIN["다시 집을게요" · 다른 잡는 법부터]
    N -->|2번째| DEFER[그 조각은 미루고 다른 조각부터]
    DEFER -->|미룬 조각만 남고 또 실패| UNSTICK["위 카메라로 자리를 다시 보고 집을게요"<br/>계속 다시 집기]
```

- 되돌릴 칸이 다 차 있으면 가까운 빈 칸에 놓는다. 빈 칸도 없으면 빼 달라고 말한다.
- 계획 단계에서 자세 때문에 거절된 집기(팔이 안 움직임)는 접지 않고 바로 미룬다.
- 집다 선 팔은 모두 세우지 않고 그 팔만 잠깐 세웠다 풀어 기다리는 자리로 돌린 뒤 계속한다.
- 모터 부하(85%) · 온도(65°C)로 선 팔도 그 팔만 세웠다가 저절로 풀린다.

### 6-6. 맡긴 정리와 자동 정리

결론: 떠나며 맡긴 정리는 묻지 않고 한 단계씩 하고, 칸 밖 조각이 그대로 있으면 묻지 않고 칸에 넣는다. 둘 다 조립 중에는 하지 않는다.

```mermaid
flowchart TD
    W["써스데이, 다녀올게. 정리해 둬"] --> E[맡긴 정리 시작<br/>묻지 않음 · 유효 10분]
    AUTO[칸 밖 조각 + 로봇 쪽 손이 5초 없음] -->|"칸 밖 조각을 칸에 정리할게요"| C
    E --> C{로봇 구역에 손이 없고<br/>작업대가 멈췄나}
    C -->|아니| WT[기다림]
    WT --> C
    C -->|예| STEP[한 단계<br/>정리 계산 → 가드레일 → 실행]
    STEP -->|더 옮길 것| C
    STEP -->|옮길 것 없음| DONE[정리 끝 → 팔 접기]
    E -.멈춰 · ■ 정지 · 10분 지남 · 새 말.-> QUIT[맡김 끝]
    DONE --> BACK[사람이 돌아오면 넣은 것 · 못 넣은 것을 한 번 말함]
    QUIT --> BACK
```

- 단계마다 그때의 World State로 다시 계산하고 검사한다.
- 정리 말만 하면("정리해 줘") 정리 제안을 계산 · 검사한 뒤 "옮길까요?"를 묻는다.
- 자동 정리는 ■ 정지 뒤, 시킨 일이 실패한 뒤, 조립을 중간에 그만둔 뒤, 사람이 팔을 만졌을 수 있을 때는 저절로 시작하지 않는다.
- 자동 정리가 못 넣은 조각은 사람이 옮길 때까지 다시 하지 않는다.

## 7. 두뇌 상태

두뇌에는 상태 기계(enum · 전이표)가 따로 없다. 상태는 질문 · 작업 · 조립 · 정지 필드의 조합이다. 기록과 화면에 남기는 상태 이름(`eventlog` `fsm`)은 아래와 같다.

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> OBSERVE: 말을 들음 · Pico 상태가 바뀜
    OBSERVE --> PLAN: 계획 스레드
    OBSERVE --> ASK: 조립 시작 · 정지 풀기 질문
    OBSERVE --> EXECUTE: 조립 · 접기 · 준비 자세 말
    PLAN --> VALIDATE: 계획 JSON
    PLAN --> HOLD: 계획 실패
    VALIDATE --> IDLE: 거절 · 이유를 말함
    VALIDATE --> ASK: 되묻기 · 정리 제안
    VALIDATE --> EXECUTE: 사람이 시킨 일 · 실행 직전 다시 통과
    ASK --> EXECUTE: 응 · 다시 가드레일 통과
    ASK --> IDLE: 아니 · 취소
    EXECUTE --> DONE: 모든 단계 성공
    EXECUTE --> HOLD: 실패 · 보류
    DONE --> OBSERVE: 다음 말
    HOLD --> OBSERVE: 다음 말

    EXECUTE --> ESTOP: ■ 정지 · 멈춰 · Pico 빨간 버튼
    ESTOP --> IDLE: 화면 [정지 풀기] 또는 말 확인 → "조립을 이어서 할까요?"
    ESTOP --> RESTART: Pico 초록 버튼
    RESTART --> [*]: 종료 코드 75 → 런처가 앱을 다시 켬
```

- 화면의 6단계(`STAGES`)는 듣기 · 계획 · 가드레일 · 확인 · 실행 · 결과다. 상태 이름과 따로 보인다.
- 따로 상태를 갖는 것은 귀(`Listening`: WAKE · COMMAND · SPEAKING · ANSWER), Pico(`run` · `pressed` · `waiting_restart` · `?`), 판독기 계획의 조각 상태(6-4)다.
- Pico로 멈춘 것은 앱에서 풀 수 없다. 빨간 버튼을 돌리고 초록 버튼을 눌러야 하고, 그러면 앱이 다시 켜진다.

## 8. 안전 설계

### 8-1. 원칙

| 위험 | 대응 |
|---|---|
| LLM이 잘못된 계획을 냄 | 규칙 먼저 · JSON 형식 제약 · 등록된 Skill과 물건만 · 좌표 범위 · 재시도 수 제한 · 추측 계획은 묻기만 |
| 사람이 팔이 움직이는 곳에 손을 넣음 | Pico 비상 정지가 모터를 직접 세운다. 저속 운전, 사람이 놓는 곳은 건넴 띠 위 손바닥뿐이다. 카메라 손 감지만으로 안전을 보장하지 않는다 |
| 좌표 오차로 조각을 떨어뜨림 | 고정 칸, 가벼운 조각, 보정 뒤 오차 측정, 놓은 뒤 새 화면으로 확인, 못 집으면 집게를 닫아 보고 판단 |
| 장치 통신 끊김 | 화면 소식(`beat`) 3초 감시, Pico 연결이 끊기면 앱도 멈춤, 정지 명령이 실패하면 모두 세우고 멀티탭을 끄라고 알림 |

### 8-2. 소프트웨어 안전 장치

12/16부터 `grasp.yaml keep_going: true`다. 움직이는 팔을 손 때문에 바로 세우는 소프트웨어 정지를 끄고, 비상 정지는 Pico가 맡는다. 새 동작을 시작하기 전과 칸 쪽으로 가기 직전의 손 확인은 남는다.

| 안전 장치 | 지금 | 하는 일 | 맡은 곳 |
|---|---|---|---|
| 실행 직전 다시 검사 | 켜짐 | 지금 World State로 가드레일을 다시 통과해야 실행 | 두뇌 |
| 조각마다 가드레일 | 켜짐 | 조립의 건네기 계획도 조각마다 검사, 형식 오류면 말없이 기다림 | 두뇌 `_assembly_gate` |
| ■ 정지 · "멈춰" | 켜짐 | `stop_all` 한 번. 호출어 없이도 "멈춰"를 듣는다 | hub, 화면 서버 전용 스레드 |
| 화면 소식 감시 | 켜짐 | 실행 중 `beat`가 3초 넘게 끊기면 팔 정지 | hub `skill-job-watch` |
| 보정이 틀어지면 막기 | 켜짐 | 켤 때 마커가 `calib_block_mm` 넘게 틀어졌으면 작업 시작 안 함 | `calib.py` → hub |
| 부하 · 온도 | 켜짐 | 부하 85% · 온도 65°C면 그 팔만 세웠다 저절로 풂 | 조립 흐름 |
| 로봇 구역 손 · 새 동작 | 켜짐 | 그 팔 가까이 로봇 구역에 손이 있거나 손 위치를 모르면 새 집기 · 정리 단계를 시작하지 않고 기다린다 | 두뇌 → 조립 흐름 (`_robot_arms`) |
| 로봇 구역 손 · 칸 쪽 걸음 | 켜짐 | 칸에 놓거나 칸 쪽으로 돌아가기 직전 그 팔 가까이 손이 보이면 그 팔만 세우고 "손을 빼면 돌아갈게요" | 조립 흐름 `slot_ok` · `zone_ok` |
| 손 정지 (움직이는 팔 바로 세우기) | 꺼짐 | `hand_stops = False` | `runtime.keep_going` |
| 손 감지 멈춤 정지 | 꺼짐 | 실행 · 원격조작 중 손 감지가 멈춰도 세우지 않음 | 두뇌 `tick` |
| 조립 시작 직전 손 확인 | 꺼짐 | 조립 작업 시작 직전 손 검사를 건너뜀 | 두뇌 `_assembly_guard` |

- 정지를 화면이나 말로 풀면 바로 움직이지 않는다. 조립 중이었으면 "조립을 이어서 할까요?"를 묻고 "응"이면 놓은 조각과 점선을 그대로 이어 간다.
- 정지 전에 말하기 시작한 명령은 실행하지 않는다.

### 8-3. Pico 비상 정지

Pico 2 W가 노트북과 서보 기판 사이에 끼어, 버튼을 누르면 노트북과 상관없이 모터를 그 자리에 세운다. 앱은 Pico 상태를 읽기만 하고 Pico에 명령을 보내지 않는다.

```mermaid
sequenceDiagram
    actor User as 작업자
    participant Pico as Pico 2 W
    participant Arm as 팔 2대
    participant App as 앱 (두뇌)
    participant L as 런처

    User->>Pico: 빨간 버튼
    Pico->>Arm: 모터 목표 = 지금 위치 · 노트북 명령 막음
    App->>Pico: 상태 읽기 (0.5초)
    Pico-->>App: pressed
    App->>App: stop("pico") · 조립도 멈춤
    App-->>User: "빨간 버튼을 돌려 주세요"
    User->>Pico: 빨간 버튼 돌림
    App-->>User: "초록 버튼을 눌러 주세요"
    User->>Pico: 초록 버튼
    Pico-->>App: run
    App->>App: logs/pico_restart.mark 쓰기 · 종료 코드 75
    L->>App: 서버만 다시 켬 (1분에 3번 넘으면 멈추고 알림)
    App->>App: 표시 읽고 지움 (180초 안이면)
    App-->>User: "팔을 접을게요" (집게가 반쯤 닫혀 있어도 접음)
```

- 정지 원인은 빨간 버튼, 위험 신호, 노트북 STOP, 심장 박동 끊김, 워치독이다. 풀기는 초록 버튼만 된다 ([firmware/pico_estop/README.md](../firmware/pico_estop/README.md)).
- 두 팔이 움직일 때 정지 명령까지 최대 3.16ms였다. 노트북이 세우면 최대 20.34ms였다 ([기록](records/experiments/2026-12-09_194_stop-path-compare.md)).
- 다시 켠 앱에는 조립 진행이 남지 않는다. "조립 시작"으로 새로 시작한다.

## 9. 설정

설정은 `config/hanbang_v2.yaml`(읽는 코드 `app/core/config_v2.py`)과 아래 파일들이다. 값이 틀리면 켜기 전에 멈춘다.

| 설정 | 값 | 뜻 |
|---|---|---|
| `cube_live.yaml` `reader_led` | true | 판독기 주도 조립 (false = 예전 고르기) |
| `grasp.yaml` `keep_going` | true | 움직이는 팔을 손 때문에 바로 세우지 않고 이어 감, 못 집은 조각은 미룸 |
| `grasp.yaml` `palm_fixed` | true | 처음 본 손바닥 자리에 고정해 놓기 |
| `grasp.yaml` `fold_after_miss` | true | 못 집으면 집게를 닫아 보고 접었다가 다시 보기 |
| `grasp.yaml` `stop_one_arm` | true | 부하 · 온도 정지는 그 팔만 |
| `zones.yaml` `handover_band` | x 0~600 · y 110~230 | 건넴 띠. 사람 구역 y < 110, 로봇 구역 y > 230 |
| `handover_band.yaml` `wait_mm` | 팔 1 (150, 255, 150) · 팔 2 (450, 255, 150) | 기다리는 자리 손끝 mm |
| `handover_band.yaml` `split_x_mm` | 300 | 띠 왼쪽 = 팔 1, 오른쪽 = 팔 2 |
| `standby` | 팔마다 손끝 [x, y, z] | 준비 자세 |
| `fold` | 팔마다 관절값 5개 | 접힌 자세 |
| `confirm_commands` | false | 사람이 시킨 일은 가드레일 통과 뒤 바로 실행 |
| `start_fold` · `rest_fold_s` | true · 0초 | 켜면 접기, 일이 끝나면 바로 접기 |
| `auto_tidy_s` | 5초 | 칸 밖 조각 자동 정리까지 기다리는 시간 |
| `safety.heartbeat_s` | 3.0초 | 화면 소식이 끊기면 팔을 세우는 시간 |
| `safety.eyes_period_s` · `world_period_s` | 0.5초 · 1.0초 | 손 감지 · World State 주기 |
| `voice.wake_words` | 써스데이 · 서스데이 · Thursday | 호출어 |
| `camera_assist` | 모두 false | 손목 · 측면 카메라로 집기 돕기 |
| `gesture.camera` | none | 손짓 카메라 끔 |
| `devices.yaml` `robots.*.pid` | [32, 2, 32] | 팔로워 서보 게인 (처짐 줄이기, #284) |

## 10. 범용성을 만드는 구조

새 작업을 넣을 때 엔진 코드는 그대로 두고 데이터만 바꾸는 것이 목표다 ([vision.md H1](plan/vision.md)).

```mermaid
flowchart LR
    subgraph Fixed["고정: 엔진 코드"]
        E[계획기 · 가드레일 · 두뇌<br/>조립 흐름 · Skill]
    end
    subgraph Swap["교체: 데이터"]
        W[물건 목록<br/>config/worlds/soma.yaml]
        S[칸<br/>config/slots_soma.yaml]
        T1[작업 설명서 · 예정<br/>tasks/작업이름.yaml]
    end
    W --> E
    S --> E
    T1 -.예정.-> E
```

- 지금 작업은 소마큐브 조립 하나다 (`hanbang_v2.yaml` `world: soma`). 두 번째 작업은 정하지 않았다 (D-07).
- 판독기와 판독기 계획(해답 표)은 소마큐브 전용이다.
- 작업 설명서 형식은 [interfaces.md](interfaces.md) 2장에 있다. 지금 `tasks/`에는 README.md만 있다.

## 11. 폴더 구조

```text
Thursday/
├── app/
│   ├── ui/          # v2/ 화면 서버 (server · runtime · cube(판독 스레드) · calib · downloads · static)
│   │                #   계획 · 가드레일 연결 (ai · logic · slots · settings). v1 화면은 지웠다 (#237)
│   ├── core/        # brain(두뇌) · assembly · assembly_end(조립 흐름) · reader_plan(판독기 계획)
│   │                #   planner(계획기) · safety_gate(가드레일) · answer(말 대답) · cube_advisor(예전 고르기용)
│   │                #   errand(맡긴 정리) · layout(정리 계산) · readiness(준비 점검) · finish(끝내기)
│   │                #   voice · voice_loop(귀 · 입) · eyes_loop(눈) · world_loop(작업대 보기) · gesture_loop
│   │                #   hand_zone · workbench · used_watch · soma(해답) · estop · pico_voice · speech_style
│   │                #   grasp_config · app_control · eventlog · recorder · config_v2 · types
│   ├── vision/      # backend(추론 백엔드, OpenVINO 한 곳) · world_state · detect · palm · soma_pose · soma_real
│   │                #   cube_live · cube_live_cam · cube_reader · cube_colors(판독기)
│   │                #   calib · robot_calib · table_calib · wrist_align · wrist_ref · side_assist · overlay
│   ├── skills/      # registry · pick_place · band_handover(손바닥 건네기 · 되돌리기 · 집게 닫아 보기)
│   │                #   standby(준비 자세 · 접기 · 펴기) · motion · ik · analytic_ik · grasp
│   │                #   wrist_grasp · wrist_pick · upper_grasp · sag · optimize_layout
│   └── hw/          # hub(장치 모음) · robot · pico(Pico 상태 읽기) · camera · wrist_camera
│                    #   microphone · browser_mic · speaker · calibration · usb_location · mock_*
├── config/          # devices · hanbang_v2 · grasp · cube_live · safety · zones · handover_band
│                    #   slots_soma · handover_poses · camera_calibration · robot_calibration, worlds/, calibration/
├── models/          # 우리가 학습한 작은 모델 (soma_seg)
├── firmware/        # Pico 비상 정지 펌웨어
├── desktop/         # 데스크톱 런처 (Electron)
├── tasks/           # README.md만 있다. 작업 설명서(*.yaml)는 예정
├── spikes/          # 시험용 짧은 스크립트
├── tests/           # pytest (하드웨어는 mock)
└── docs/            # 이 문서들
```
