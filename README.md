# Thursday — 작업실 AI 조수 로봇팔

**T**ask-aware **H**elper that **U**nderstands, **R**earranges & **S**ets up **D**esks **A**daptively for **Y**ou

> 작업하는 사람 옆에서 **준비 → 보조 → 정리**를 돕는 로봇팔.
> 인터넷 없이 Intel AI PC 한 대로 동작합니다.

최종 프로젝트 · 2026-11-26 ~ 12-18 (구현 마감 12-17) · 팀: 신재석, 구경윤, 박휘성, 김효신

## 시연 영상

https://github.com/user-attachments/assets/d35ca347-41aa-468f-a83f-b882400621d5

실물 로봇팔이 소마 큐브 조각을 건네는 1분 57초 영상입니다. 앞에 개요 · 목적 · 확장성 소개가 있고, 장면마다 자막이 있어 처음 보는 분도 따라갈 수 있습니다. 2026-12-17에 찍었고, 앱 화면은 10배속, 조립 시연 세 번은 16배속입니다. 함께 찍힌 사람 얼굴은 가렸습니다.

---

## 처음 왔다면

| 나는… | 이 순서로 읽으세요 | 시간 |
|---|---|---|
| **처음 보는 사람** (강사님 등) | 이 README → [시스템 아키텍처](docs/architecture.md) 1장 그림 | 5분 |
| **팀원, 매일** | [현황](docs/status.md) 한 장 | 3분 |
| **팀원, 첫날** | 이 README → [협업 규칙](CONTRIBUTING.md) → [Git 실전 가이드](docs/guide/git-guide.md) → [AI에게 일 맡기는 법](docs/guide/ai-guide.md) | 30분 |
| **용어가 어렵다면** | 📖 [용어집](docs/guide/glossary.md) — 스프린트, PR, 브랜치 같은 말을 쉽게 풀어 둠 | 필요할 때 |
| **팀원, 코드 짜기 전** | [인터페이스 규격](docs/interfaces.md)에서 내 모듈 부분 → 맡은 Issue | 10분 |
| **AI 도구** | [AGENTS.md](AGENTS.md) (Claude Code는 자동으로 읽음) | — |

---

## 무엇을 만드나

영화 속 작업실 조수 로봇팔처럼, 사람이 작업하는 동안 옆에서 필요한 물건을 꺼내 주고, 말하면 건네주고, 끝나면 다음 작업에 맞게 정리합니다.

| 단계 | 사용자가 하는 말 | 로봇이 하는 일 |
|---|---|---|
| 🧰 작업 전 · 준비 | "써스데이, 조립 시작" | "조각 전달을 시작할까요?"를 묻고, 판독기가 첫 조각과 놓을 자리를 화면에 점선으로 보여 줌 |
| 🤝 작업 중 · 보조 | "응" (이후 말 없이 진행) | 점선 조각을 집어 들고 기다렸다가 건넴 띠의 손바닥 위나 전달 칸 H1 · H2에 건넴. 7개까지 되풀이 |
| 🧹 작업 후 · 정리 | "정리해 줘" | 칸 밖 조각을 가까운 빈 수납칸에 넣음 |

**범용성:** 작업 종류가 바뀌어도 **엔진 핵심 코드는 그대로**, 작업 설명서와 물건 목록(데이터)을 바꾸고 새 동작이 필요하면 Skill만 추가합니다.

## 어떻게 동작하나

```mermaid
flowchart LR
    User([사용자]) -->|"말 (호출어 써스데이)"| ASR[음성 인식<br/>Whisper]
    ASR --> Planner["계획기<br/>규칙 먼저 · 못 알아들은 말만 Phi-4-mini"]
    Cam["위 · 측면 깊이 카메라 HP60C"] --> Vision["조각 · 손바닥 분할<br/>OpenVINO"]
    Cam --> Reader["판독기<br/>큐브가 어디까지 쌓였나"]
    Vision --> WS[(World State<br/>물건 · 칸 · 손)]
    Reader --> Next[다음 조각 · 자리<br/>화면에 점선]
    WS --> Brain[두뇌]
    Planner -->|JSON 계획| Brain
    Next --> Brain
    Brain --> Gate[가드레일]
    Gate --> Arm[SO-101 로봇팔 2대<br/>집기 · 손바닥에 건네기]
    Pico[Pico 비상 정지] ==>|직접 세움| Arm
```

**지켜야 할 원칙 4가지**

1. **LLM은 모터를 직접 움직이지 않는다** — JSON 계획만 내고, 가드레일이 통과시킨 Skill만 실행
2. **계산은 수학으로, 해석은 AI로** — 좌표·배치는 알고리즘, 말·설명서 해석은 GenAI
3. **완전 오프라인** — 인식·LLM·제어 모두 노트북 한 대
4. **숫자로 증명** — 성공률, 꺼내는 시간·이동 거리, 규칙 기반과 비교

## 기술 스택

| 영역 | 기술 |
|---|---|
| 물체 인식 | YOLO26n-seg 분할 모델 (소마 조각) · OpenVINO Runtime (추론) · NNCF (양자화) |
| 계획·대화 | Phi-4-mini (OpenVINO GenAI 로컬 LLM) · JSON schema 제약 출력 · 음성 인식 Whisper |
| 로봇 제어 | SO-101 + LeRobot · 역기구학(IK) pick/place |
| 하드웨어 | Intel Core Ultra 5 225H (CPU·iGPU·NPU) · SO-101 2대 · HP60C 깊이 카메라 2대 · 손목 카메라 2대 · Pico 비상 정지 |
| 화면 | v2 앱 (브라우저 또는 바탕화면 앱) |
| 환경 | Windows 11 · Python 3.12 |

---

## 문서 지도

문서는 세 종류로 나눠 둡니다. 매일 볼 것은 현황 한 장입니다.

### 지금 맞는 것 (바뀌면 고쳐 씀)

| 문서 | 한 줄 |
|---|---|
| [status.md](docs/status.md) | 현황: 정해진 것, 진행 중, 막힌 것, 정할 것. 매일 17시 갱신 |
| [plan/decisions.md](docs/plan/decisions.md) | 결정 기록: 무엇을 왜 정했나 (D-번호) |
| [plan/proposals/](docs/plan/proposals/) | 팀 확인 전인 변경 제안 |
| [architecture.md](docs/architecture.md) | 전체 구조·장치 배치·UML(클래스·시퀀스·상태) |
| [interfaces.md](docs/interfaces.md) | 모듈끼리 주고받는 데이터 형식. 코드 짜기 전 필독 |
| [plan/vision.md](docs/plan/vision.md) | 문제, 가설, 성공 기준, 하지 않을 것 |
| [plan/usecases.md](docs/plan/usecases.md) | 사용자가 하는 일 그림, 시나리오 5개, 유저 스토리 12개 |
| [plan/workspace.md](docs/plan/workspace.md) | 작업대 구역 · 칸 · 시연 물건(소마큐브) · 구역별 규칙 |
| [plan/slots-soma.md](docs/plan/slots-soma.md) | 소마큐브 칸 9개의 좌표와 팔이 닿는 범위 |
| [plan/hardware.md](docs/plan/hardware.md) | 장비 사양과 팀 공용 연결 방법 |
| [plan/evaluation.md](docs/plan/evaluation.md) | 평가 계획: 가설 H1~H5, 비교군, 시험 횟수, 기록 형식 |
| [plan/dependencies.md](docs/plan/dependencies.md) | 의존 관계·핵심 경로, 위험과 대비책, 범위 줄이는 순서, 일정 |
| [plan/materials.md](docs/plan/materials.md) | 준비물 목록 |

### 기록 (지난 결과는 고치지 않고 날짜를 붙여 덧붙임. 필요할 때 찾아 읽음)

| 문서 | 한 줄 |
|---|---|
| [records/experiments/](docs/records/experiments/) | 실험 기록 (시도·실패 포함) |
| [records/data/](docs/records/data/) | 데이터 카드 (사진·녹음 등) |
| [records/m1/](docs/records/m1/) | M1 팀 계획과 결과 |
| [records/research/](docs/records/research/) | 엣지 AI 장치 조사, 두뇌 장치 비교 |
| [records/decisions-log.md](docs/records/decisions-log.md) | 결정이 언제, 왜 바뀌었나 |
| [records/retros.md](docs/records/retros.md) | 회고 기록 (묶음마다 한 줄) |

### 안내 (거의 안 바뀜)

| 문서 | 한 줄 |
|---|---|
| [CONTRIBUTING.md](CONTRIBUTING.md) | 팀 규칙: Issue → 브랜치 → PR → 리뷰 → 병합 |
| [guide/git-guide.md](docs/guide/git-guide.md) | Git·GitHub 실전: 처음 세팅, 하루 흐름, 실수 복구 |
| [guide/ai-guide.md](docs/guide/ai-guide.md) | AI에게 일을 정확히 맡겨 수정을 줄이는 법, 복사용 프롬프트 |
| [guide/writing.md](docs/guide/writing.md) | 문서·기록 쓰는 법: 어디에 남기나, 결론 먼저, 한 문장에 한 가지 |
| [guide/glossary.md](docs/guide/glossary.md) | 용어집: 낯선 말을 쉽게 |
| [AGENTS.md](AGENTS.md) | AI 도구가 지킬 공통 규칙 |

## 일정

| Milestone | 기간 | 목표 |
|---|---|---|
| M1 기술 검증 | 11/26 ~ 12/02 | 각 기술이 실제로 되는지 GO/NO-GO |
| M2 핵심 모듈 | 12/03 ~ 12/09 | 인식 · pick/place · LLM 계획 각각 동작 |
| M3 통합 | 12/10 ~ 12/14 | 말 한마디 → 결과 확인까지 종단 동작 (12/14 데모) |
| M4 완성·측정 | 12/15 ~ 12/17 | 시나리오 1 · 2단계 완성, 반복 시험, **12/17 구현 마감** |
| M5 발표 | 12/18 | 발표 · 라이브 데모 |

진행 상황: [스프린트 보드](https://github.com/orgs/Gansoolgo/projects/1) · [Milestones](https://github.com/Gansoolgo/Thursday/milestones) · [Issues](https://github.com/Gansoolgo/Thursday/issues)

## 팀

| 역할 | 주요 담당 | 담당자 | 팀 |
|---|---|---|---|
| Robotics Engineer | SO-101, IK pick/place, 안전 정지 | 구경윤 ([@praykoo-cloud](https://github.com/praykoo-cloud)) · 신재석 ([@GodOfSeok](https://github.com/GodOfSeok)) | 🔧 하드웨어 |
| Vision Engineer | 깊이 카메라, 인식 모델 학습, 추론, 좌표 보정 | 박휘성 ([@hwihwi-edu](https://github.com/hwihwi-edu)) | 💻 소프트웨어 |
| GenAI Engineer | 음성 인식, 로컬 LLM, JSON 계획, 가드레일, 정리 최적화 | 김효신 ([@Hyoshin2](https://github.com/Hyoshin2)) | 💻 소프트웨어 |
| System (나눠 맡음) | 준비물·장비, 공통 타입·Mock: 신재석 / 동시 실행 측정: 박휘성·김효신 / 인터페이스 합의·통합: 4명 | — | — |

## 현재 상태

[docs/status.md](docs/status.md)를 보세요. 매일 17시에 갱신합니다.

## AI 도구 사용 공개

기획 정리와 문서 작성에 ChatGPT와 Claude(Claude Code)를 사용했습니다. 사용 내역은 커밋의 `Co-Authored-By`와 PR 본문에 남깁니다.
