# 12/07(월) 첫 통합 시험 체크리스트

결론: 오전에 **위 카메라 → World State가 맞는지**만 보고, 맞으면 오후에 **말 → GenAI 계획 → 가드레일 → 팔 1 → H1**을 카메라 결과로 돌린다.

- 노트북: Windows 11, PowerShell. 아래 명령은 Thursday 저장소 폴더에서 친다.
- 팔을 움직이는 명령은 **사람이 직접** 실행한다 (AGENTS.md 4번). 실행할 때 옆 사람이 ■ 정지 · 멀티탭을 맡는다.

## 0. 출근 전 (전날 밤 · 맥)

- [ ] 노트북에서 받을 브랜치: `main` (통합 브랜치는 main에 병합됐다, #210)
  - main에 든 것: 한방 v2 · #182 pick_place · hand_over · #195 카메라 → World State · 작업대 보는 스레드(4.4) · 카메라 시험 도구 · 시작 자세 안내 · 화면 · 서버 · 녹화 리뷰 수정
- [ ] #195 · #182는 병합됐다. 남은 후속 작업이 있는지 Discord 에서 확인한다

## 1. 노트북 준비 (9:00 ~ 9:30, 팔 안 움직임)

```powershell
git fetch origin
git switch main
git pull
.venv\Scripts\pip.exe install -r requirements.txt -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest -q
```

- [ ] pytest 결과 원문을 적는다 (통과 · 실패 · 건너뜀 수). 맥 결과와 다르면 실패 이름을 적는다.
- [ ] 설치된 버전 확인 → WBS 0.3: `.venv\Scripts\pip.exe show starlette uvicorn websockets opencv-python`
- [ ] 모델 파일 확인 (없으면 `desktop/README.md` 1번 명령으로 내려받기): 음성 인식 `whisper-large-v3-turbo-int8-ov` · 계획 `Phi-4-mini-instruct-int4-ov` · 손 `hand_landmarker.task` · 조각 분할 `models/soma_seg/` (저장소에 있음)
- [ ] 위 카메라(HP60C) bridge 를 켠다. 위 카메라는 보정 파일의 `front` 값을 쓴다.

## 2. 오전: 위 카메라 → World State 정확도 (팔 안 움직임)

1. [ ] 매트에 조각 3~4개를 칸 안에 놓는다 (T 는 칸 S3 (135, 295), 방향 0° — 12/04 와 같게).
2. [ ] 조각마다 매트 눈금으로 가운데 x · y · 방향 · 칸을 재서 `samples\world_truth_example.yaml` 을 복사해 적는다.
3. [ ] 시험 도구를 돌린다 (`spikes\check_world_state.py`, 사진은 `logs\` 에 남음):

```powershell
.venv\Scripts\python.exe -X utf8 spikes\check_world_state.py --camera --frames 3 --truth samples\world_truth_mine.yaml --record-draft
```

4. [ ] 볼 것: `valid=True` 가 나오는가 · 조각 종류가 맞는가 · 위치 오차 (팔 1 집기 허용 0~5 mm, #167 기록은 중간 4.1 · 최대 9.1 mm) · 방향이 0° 근처인가 (#195 PR: 90° 어긋날 수 있음) · 칸이 맞는가
5. [ ] 실험 기록 초안 `docs/records/experiments/2026-12-07_14_world-state-camera.md` 의 숫자와 결론을 확인한다.

판단:
- 맞음 → 3번으로.
- `valid=False` · 종류 틀림 · 오차 10 mm 넘음 → 오후는 카메라 고치기. 사진(`logs/`)과 출력 원문을 남겨 맥으로 가져온다.

## 3. 오후 ①: v2 화면 실장비 확인 (팔은 토크만)

```powershell
.venv\Scripts\python.exe -m app.ui.v2
```

브라우저에서 http://127.0.0.1:8502 를 연다.

- [ ] 설정 탭 "모두 연결" → 팔 4 · 카메라마다 결과 줄 (S1)
- [ ] ■ 정지 → 팔로워 정지 · 리더 토크만 꺼짐 → 정지 풀기
- [ ] 운영 탭: 위 카메라 영상 · 손 감지 줄이 "감지 중" · 손을 넣으면 "손 보임"
- [ ] 운영 탭: 작업대 상태(World State)가 "모름"이 아니라 칸 상태로 보임 (4.4)
- [ ] 녹화 시작 → 10초 → 끝 → 기록 탭에서 내려받기 → mp4 재생 (WBS 0.3 · 2.12 데이터 카드용)

## 4. 오후 ②: 카메라 + GenAI + 팔 1 "T 조각 줘" (사람이 실행)

준비:
- [ ] 팔 1 을 매트 확인 범위 위로 옮겨 둔다 (원격조작 또는 손). 범위 밖이면 Skill 이 `OUT_OF_REACH` 로 멈춘다.
- [ ] 팔 2 는 확인 범위(x 320~530, y 280~415, `app/skills/motion.py` `CHECKED_AREA`) 안에서만 쓴다. 범위 밖이면 준비 자세로 옮길지 묻는다. 이 체크리스트의 시험은 팔 1 로 한다.
- [ ] T 조각을 칸 S3 에 놓고 2번 도구로 `valid=True` 를 한 번 더 본다.

실행 (v2 화면):
1. [ ] 운영 탭 글자 칸에 `T 조각 줘` → 가드레일을 통과하면 바로 실행된다 (`confirm_commands: false`). 로봇이 되물으면 말로 "응" (화면 버튼으로는 승인 못 함)
2. [ ] 결과: H1 칸 안에 놓였는가 (눈으로) · 놓은 뒤 카메라 확인이 `verified` 로 나오는가 · 걸린 시간
3. [ ] 되면 음성으로: "써스데이, T 조각 줘"
4. [ ] 같은 조건 3번 반복해 성공 수를 적는다.

막히면 (대체 경로, #182 시험 도구 — 사람이 계획을 보고 확인한 뒤 움직임):

```powershell
.venv\Scripts\python.exe -X utf8 spikes\ik_pick_place.py --arm follower_1 --to-slot H1 --piece soma_t --vision --open 40 --close 5 --plan-only
```

`--plan-only` 로 계획을 먼저 보고, 괜찮으면 `--plan-only` 를 빼고 실행한다.

## 5. 끝나기 전

- [ ] 실험 기록 초안: 카메라(2번) · 통합(4번)은 `docs/records/experiments/2026-12-07_…` (AGENTS.md 기록 규칙, 숫자는 실제 값만)
- [ ] 17:00 현황 갱신 (`status-update` 스킬, status.md 가 12/03 기준이라 많이 늦음)
- [ ] 18:00 팀 대화에서 정할 것
  - 손이 위 카메라에 보이면 팔이 선다. 사람이 전달 칸에서 조각을 받을 때도 서도 되나? → 정했다 (D-20): 로봇 구역 손만 가까운 팔을 세운다. 전달 칸은 사람 구역이라 서지 않는다. 12/16부터 `grasp.yaml keep_going: true`라 손 때문에 세우는 정지는 꺼져 있고, 정지는 Pico가 맡는다.
  - S1(작업 준비) · S4(손수건)를 이번 범위에 남기나? → 정했다: S1은 준비 상태까지만(D-21), S4의 손수건 개기는 하지 않는다 (D-07).
  - #195 이어받을 사람 → #182 · #195는 병합됐다. 후속 작업이 남았는지는 휘성 · 재석이 확인한다.
  - S2 조립 진행 설계 초안 (`docs/plan/proposals/s2-assembly-flow.md`) 검토
