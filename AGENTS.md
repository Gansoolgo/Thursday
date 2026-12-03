# AI 에이전트 공통 규칙

이 저장소에서 코드를 만들거나 고치는 AI(Claude Code, Codex 등)가 따라야 할 규칙입니다. 팀원 4명이 각자 다른 AI·방식으로 개발해도 결과물이 서로 맞물리게 하는 최소한의 약속입니다.

## 프로젝트

Thursday — 작업실 AI 조수 로봇팔. 사용자 말 → 로컬 LLM 계획(JSON) → Safety Gate 검증 → SO-101 로봇팔 실행 → 카메라로 결과 확인.
먼저 읽을 것: [README.md](README.md), [docs/status.md](docs/status.md)(지금 상태), [docs/architecture.md](docs/architecture.md), [docs/interfaces.md](docs/interfaces.md), [CONTRIBUTING.md](CONTRIBUTING.md)

## 환경

- 1단계(기본): Windows 11 노트북 (Intel Core Ultra 5 225H, CPU·iGPU·NPU), PowerShell. 실행 명령은 PowerShell 기준으로 안내한다.
- 2단계(비교 실험, D-17): Raspberry Pi 5 (Raspberry Pi OS 64-bit, ARM64) + Hailo-8L, 컨테이너로 배포. **같은 코드가 두 환경에서 돌아야 한다** (아래 8번).
- Python 3.12, 프로젝트별 venv, `requirements.txt`에 버전 고정.
- 하드웨어: SO-101 ×2, HP60C 깊이 카메라 ×2. 인터넷 없이 동작해야 한다.

## 반드시 지킬 것

1. **LLM은 모터를 직접 움직이지 않는다.** LLM 출력은 `docs/interfaces.md` 3장의 Plan JSON뿐이고, Safety Gate를 거친 뒤 등록된 Skill만 실행한다. LLM이 Gate 규칙을 바꿀 수 있는 경로를 만들지 않는다.
2. **인터페이스를 지킨다.** 모듈 사이 데이터는 `docs/interfaces.md`의 형식(단위 mm, 좌표계 `table`, dataclass 이름·필드)을 따른다. 바꿔야 하면 코드와 문서를 같은 PR에서 고치고 PR 본문에 명시한다.
3. **하드웨어는 감싸고 mock을 둔다.** 카메라·로봇 접근은 `app/hw/`에만 두고, 같은 모양의 mock 구현을 함께 만든다. 테스트는 mock으로 돌린다.
4. **실제 로봇을 움직이는 코드는 사람이 실행한다.** AI가 로봇을 움직이는 명령을 직접 실행하지 않는다. 새 동작은 저속·작업 영역 제한을 기본값으로 둔다. 비상 정지(`stop()`)는 어떤 상태에서도 동작해야 한다.
5. **비밀값을 코드·로그·커밋에 넣지 않는다.** 필요하면 OS 비밀 저장소(Windows 자격 증명 관리자)에서 실행 시 읽는다. 큰 데이터 · 원본 영상 · 내려받는 큰 모델(Whisper · LLM 등)은 커밋하지 않는다. 우리가 학습한 작은 모델(파일 하나 수십 MB 이하)은 `models/<이름>/` 에 커밋하고, `.gitignore` 에 그 폴더만 허용한다 (12/03 팀 결정).
6. **맡은 범위만 고친다.** 작업 중인 Issue와 무관한 파일, 특히 공통 파일(`app/core/types.py`, `docs/interfaces.md`, `config/*.yaml`)은 필요할 때만 최소로 고치고 PR에 이유를 적는다.
7. **실행하지 않은 테스트를 통과했다고 하지 않는다.** 보고할 때 실제 실행한 것과 하지 않은 것을 구분한다.
8. **코드는 노트북과 Pi에서 같이 돈다 (D-17).**
   - 하드웨어 접근은 `app/hw/`, 모델 추론은 `app/vision/`의 추론 백엔드 한 곳에만 둔다. 다른 모듈은 OpenVINO·HailoRT를 직접 import하지 않는다.
   - 장치 이름(COM 포트, `/dev/...`), 추론 장치(NPU·GPU·hailo), 모델 경로는 `config/`에서 읽는다. 코드에 직접 쓰지 않는다.
   - 경로는 `pathlib.Path`로 다룬다. OS별 분기가 꼭 필요하면 `app/hw/` 안에서만 한다.
   - 노트북에서는 컨테이너를 쓰지 않는다. Pi용 컨테이너 파일은 2단계에서 만든다.
9. **원격 장치(SSH) 규칙.**
   - 접속은 `~/.ssh/config` 별칭(예: `thursday-pi`)으로만 한다. 키·비밀번호·IP 주소를 저장소·로그·커밋에 쓰지 않는다.
   - 해도 되는 것: 패키지 설치, 빌드, 파일 복사, 컨테이너 빌드·실행, 센서 읽기, 벤치마크 실행.
   - 하지 않는 것: **로봇을 움직이는 명령** (4번은 원격에서도 같다), 서보 설정 쓰기(토크·캘리브레이션·ID).
   - 먼저 묻는 것: `sudo`로 시스템 설정 변경(부팅·네트워크·계정), 파일 대량 삭제, 재부팅.
   - Pi에서 실행한 설치 명령은 `docs/plan/setup-pi.md`에 그대로 남긴다 (다른 팀원이 재현할 수 있게).

## 작업 지시를 받으면

팀원은 [docs/guide/ai-guide.md](docs/guide/ai-guide.md)의 **Issue 명세 6칸**(목표 · 입력/출력 · 수정할 파일 · 건드리지 말 것 · 완료 조건 · 확인 방법)으로 지시합니다.

- **③ 수정할 파일** 밖의 파일을 바꿔야 하면, 바꾸지 말고 먼저 이유와 함께 묻는다.
- **④ 건드리지 말 것**은 어떤 이유로도 어기지 않는다.
- **⑤ 완료 조건**은 테스트로 옮기고, 그 테스트를 실제로 실행해 결과 원문을 보여 준다.
- 명세가 모호하거나 `docs/interfaces.md`와 맞지 않으면 추측해서 채우지 말고 질문한다.
- "계획만" 요청을 받으면 코드를 쓰지 않는다.

## 작업이 끝나면 기록 초안을 쓴다

사람은 기록을 자주 잊습니다. 그래서 **AI가 먼저 챙깁니다.** ([문서·기록 쓰는 법](docs/guide/writing.md))

- 무언가를 **시험·측정**했으면: [실험 기록 양식](docs/records/templates/experiment.md)으로 **초안을 쓴다.** 그 Issue의 실험 기록 파일이 이미 있으면 그 파일 아래에 날짜를 붙인 절로 추가하고, 없으면 `docs/records/experiments/날짜_Issue번호_내용.md`를 새로 만든다. 실제로 실행한 명령·결과 숫자·에러 원문만 쓰고, 모르는 칸은 `(확인 필요)`로 남긴다. 숫자를 지어내지 않는다.
- **사진·녹음 등 데이터**를 모으거나 바꿨으면: [데이터 카드 양식](docs/records/templates/data-card.md)으로 `docs/records/data/` 초안을 만든다.
- **M1 Issue**라면 [results-m1.md](docs/records/m1/results-m1.md)의 해당 칸에 숫자를 채운다.
- 초안을 만든 뒤 사람에게 **"기록 초안을 만들었어요. 숫자와 결론을 확인해 주세요"** 라고 알린다.
- 시험이 없는 작업(문서·설정 등)이면 기록 초안은 만들지 않는다.

## 문서를 쓸 때

- 사람이 읽는 문서는 [문서 쓰기 규칙](docs/guide/writing.md#2-쓰기-규칙)을 따른다. 첫 줄에 결론, 한 문장에 한 가지.
- 문서는 세 종류로 둔다.
  - 지금 맞는 것: `docs/status.md`, `docs/plan/`, `docs/architecture.md`, `docs/interfaces.md`. 바뀌면 고쳐 쓰고, 취소선·"(변경)" 같은 이력 표시를 넣지 않는다.
  - 기록: `docs/records/`. 지난 실험의 결과 숫자와 내용은 고치지 않는다. 실험 기록은 Issue마다 파일 하나이고, 새 실험은 같은 파일 아래에 날짜를 붙인 절로 추가하며, 맨 위 결론만 최신 결과로 고친다 ([writing.md](docs/guide/writing.md#실험-기록은-issue마다-파일-하나), 팀 확인 전 초안). M1 결과 표(`docs/records/m1/results-m1.md`)는 M1 판정이 끝날 때까지 숫자를 채운다.
  - 안내: `docs/guide/`.
- 결정이 바뀌면 [decisions.md](docs/plan/decisions.md) 본문을 새 내용으로 고치고, 언제·왜 바꿨는지는 [decisions-log.md](docs/records/decisions-log.md)에 한 줄 남긴다. 팀 확인 전인 제안은 `docs/plan/proposals/`에 둔다.
- `docs/status.md`(현황)는 현황 담당자가 `status-update` 스킬로만 고친다. 다른 작업에서는 고치지 않는다 (같은 파일을 여러 PR이 고치면 충돌한다).

## Git

- `main`에 직접 push하지 않는다. 브랜치 이름과 커밋 형식은 [CONTRIBUTING.md](CONTRIBUTING.md)를 따른다.
- PR은 [템플릿](.github/pull_request_template.md)의 DoD 체크리스트를 채운다. 병합은 사람이 한다.
- AI가 작성한 커밋에는 `Co-Authored-By:` 줄을 남긴다.

## 코드 스타일

- 폴더 구조는 `docs/architecture.md` 9장을 따른다 (`app/core`, `app/vision`, `app/skills`, `app/hw`, `app/ui`).
- 린트: Ruff (`pyproject.toml` 설정). 테스트: pytest (`tests/`).
- 주석·문서·커밋 메시지는 한국어, 코드 식별자는 영어.
- 단순하게: 단일 Python 프로세스 + 함수 호출. 필요가 확인되기 전에는 서버·메시지 큐를 추가하지 않는다.
