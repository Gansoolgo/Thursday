# 한방 v2 설계

결론: 두뇌(`app/core/brain.py`)와 장치 모음(`app/hw/hub.py`)을 Streamlit 없는 모듈로 새로 만들고, 화면은 같은 프로세스 안의 웹 서버 + 손으로 쓴 HTML · JS로 만든다.

- 상태: 승인 (2026-12-06)
- 요구사항: [prd.md](prd.md) (승인 2026-12-06)
- 화면 기술: B. Starlette · uvicorn + HTML · JS (3절)

## 1. 전체 구조

한 노트북, 한 Python 프로세스 안에서 돈다. 화면은 브라우저 창 하나 또는 바탕화면 앱(`desktop/`, Electron 창)이다.

```text
[화면]       브라우저(http://127.0.0.1:8502) 또는 바탕화면 앱(desktop/) — 운영 · 기록 · 그래프 · 설정 탭 (HTML · CSS · JS)
     │  WebSocket: 상태 받기(초당 10번) · 조작 보내기 / HTTP: 카메라 영상(MJPEG)
[화면 서버]  app/ui/v2/server.py  — 127.0.0.1 에만 열림, 두뇌를 부르기만 함
     │  함수 호출
[두뇌]       app/core/brain.py     — 6단계 진행, 말 나누기, 확인 대기, 손 정지(`keep_going`이면 꺼짐), 먼저 말 걸기
             app/core/assembly.py · reader_plan.py · workbench.py — 조립 흐름 · 판독기 계획(다음 조각 · 자리 뽑기) · 예전 다음 것 고르기
             app/core/answer.py    — 질문 · 인사에 말로만 대답
             app/core/planner.py · safety_gate.py — 계획 · 가드레일 (validate)
             app/core/hand_zone.py · estop.py · layout.py · soma.py — 손 구역 · 정지 풀기 · 정리 계산 · 해답
             app/core/app_control.py — 앱 조작 (가드레일 없음, 팔을 움직이는 함수는 모름)
             app/core/voice.py · voice_loop.py — 귀: 계속 듣기 · 호출어 · 말하기 순서
             app/core/eyes_loop.py · gesture_loop.py · world_loop.py — 손 감지 · 손짓 · 작업대 보기(World State)
             app/core/eventlog.py · recorder.py · config_v2.py — 사건 기록 · 녹화 · 사진 · 설정 읽기
     │  함수 호출
[Skill]      app/skills/registry.py — pick_place · hand_over · optimize_layout · verify_result
             app/skills/motion.py · ik.py · grasp.py · band_handover.py · standby.py — 움직임 · 확인 범위 · 건넴 띠 · 준비 자세 · 접기
     │  함수 호출
[몸 연결]    app/hw/hub.py         — 팔 4 · 카메라 5 · 팔별 일꾼 스레드 · 원격조작 · ■ 정지
             app/hw/robot.py · camera.py · speaker.py · pico.py · microphone.py · mock_*.py
[눈]         app/vision/backend.py · world_state.py · detect.py · soma_pose.py · overlay.py · render.py · gesture.py · table_calib.py
[그대로 씀]  app/ui/ai.py(계획 · 음성 인식 · 손) · app/ui/logic.py · app/ui/slots.py
```

- 그대로 쓰는 `app/ui/ai.py` · `logic.py` · `slots.py` · `settings.py`는 Streamlit을 import하지 않음을 확인했다. 그래서 두뇌가 바로 부를 수 있다.
- `pages_auto.py` · `devices.py`(v1)의 로직은 새 모듈로 옮겨 적었다. v1 화면은 #237에서 지웠으므로 같은 로직이 두 벌 있지 않다.
- 앱을 두 개 켜지 않는다. 같은 COM 포트 · 카메라 · 마이크를 잡기 때문이다.

## 2. 스레드와 데이터 흐름

| 스레드 | 하는 일 | 주기 |
|---|---|---|
| 화면 서버 (주 스레드) | WebSocket · MJPEG, 상태 내보내기 | 상태 초당 10번 |
| 카메라 일꾼 × 5 | 마지막 화면만 들고 있음 (v1 `CamWorker`) | 카메라 속도 |
| 팔 일꾼 × 4 | 관절값 · 토크 · 모터 온도 (v1 `ArmWorker` + 온도) | 30번/초, 온도 2초 |
| 원격조작 일꾼 × 2 | 리더 → 팔로워 (v1 `TeleopWorker`) | 60번/초 |
| 눈 | 위 카메라 손 감지 → 손 정지 · 손 겹쳐 그리기 · 먼저 말 걸기 | 설정값 (확인 필요) |
| 작업대 보기 | 위 카메라 → World State 갱신 | 설정값 `world_period_s` |
| 귀 | 마이크 → 말 조각 → Whisper → 호출어 판단 → 두뇌 | 말 한 마디마다 |
| 입 | 말할 문장 줄 → Windows 음성 | 문장마다 |
| 손짓 | 노트북 카메라 → 손 커서 · 집기 | 카메라 속도 |
| 작업 | Skill 실행 (v1 `start_job`) + 화면 소식 감시 | 실행 동안 |
| 녹화 | 위 · 손목 카메라 마지막 화면 → MP4, 인식 결과 → JSON 줄 | 녹화 동안, 설정 fps |

화면은 두뇌의 "스냅숏"만 그린다. 스냅숏은 지금 단계, 지금 하는 일, 질문, 귀 상태(대기 · 듣는 중 · 생각 중 · 말하는 중), 장치 상태, 경고를 담은 dict다.
화면이 보내는 조작은 `{"op": ..., "args": ...}` 하나의 모양이다. 서버는 이것을 두뇌 함수에 넘기기만 한다.

### 말 한 마디가 지나는 길

```text
말 → 귀(VoiceTurn) → Utterance
  1. 정지 말("멈춰" 등)          → hub.stop_all() (계획기 · 가드레일 안 거침)
  2. 정지 전에 말하기 시작한 말   → 실행 안 함
  3. 기다리던 질문의 대답         → 그 질문 처리 (질문이 나오기 전에 한 대답은 안 받음)
  4. 새 말이면                   → 기다리던 질문 취소, 손 정지 뒤 이어 가기 · 다시 집기 버림, 맡긴 정리 중이면 끝냄
  5. 맡김 말(떠남 + 정리)         → 맡긴 정리
  6. "조립 시작"                 → 조립 흐름
  7. 접기 말                     → 접힌 자세로 바로 (사람이 시킨 일)
  8. 정지 풀기 · 상태 질문        → 말 확인 · 말 대답
  9. 앱 조작 목록                 → app_control (가드레일 없음, 팔 안 움직임)
 10. 그 밖                       → 계획 스레드: 질문 · 인사면 말로만 대답(answer.py)
                                  로봇 계획이면 가드레일 → (사람이 시킨 일은 바로 실행, 되묻기면 묻고 "응")
                                  → 실행 직전 다시 가드레일 → hub.start_job → Skill
```

- 운영 탭의 글자 칸도 같은 `Utterance`(source="text")로 들어온다. 5번과 6번의 맡김 말 · "조립 시작"은 그 말이 확인이라 따로 묻지 않는다.
- 로봇 계획의 "응"은 말(또는 글자 칸)로만 받는다. 화면 버튼으로 받는 함수 자체를 만들지 않는다.
- 질문 자리는 하나다. 새 질문이 오면 앞 질문은 취소된다 (v1과 같다).

### 6단계 진행

| 단계 | v1 기록 종류 | v1 상태 |
|---|---|---|
| 듣기 | hear | OBSERVE |
| 계획 | plan | PLAN |
| 안전 | gate | VALIDATE |
| 확인 | ask | ASK |
| 실행 | act | EXECUTE · HOLD · ESTOP |
| 결과 | say | DONE · HOLD |

v1의 기록 모양(`stream`, `events`)을 그대로 써서 그래프와 사건 기록을 같은 자료에서 만든다.

## 3. 화면 기술

B(Starlette · uvicorn + HTML · JS)로 정했다 (2026-12-06).
처음에는 A를 골랐다. 그 이유였던 "새 패키지 없음"이 사실이 아니어서 다시 골랐다.
STEP 05에서 실제로 설치해 보니 Streamlit 1.67.0은 tornado가 아니라 starlette · uvicorn · websockets를 쓴다.
intent에 적힌 대로 호출 장면 애니메이션 때문에 Streamlit은 쓰지 않는다. 고친 비교는 아래와 같다.

| 비교 | A. Tornado + HTML · JS | B. Starlette · uvicorn + HTML · JS | C. PySide6 (Qt · QML) |
|---|---|---|---|
| 새 패키지 | tornado | 없음 | PySide6 (수백 MB) |
| 노트북에서 돈 기록 | 없음 | Streamlit 1.67.0 안에서 돎 | 없음 |
| 애니메이션 | CSS · JS로 매끄러움 | A와 같음 | QML로 매끄러움 |
| 카메라 영상 | 브라우저 MJPEG | A와 같음 | Qt 위젯 |
| 손 커서 누르기 | JS가 그 자리 버튼을 누름 | A와 같음 | Qt 이벤트 |
| Pi(2단계) | 브라우저만 있으면 됨 | A와 같음 | ARM용 설치 확인 필요 |

- 확인한 것: 맥 `.venv`에 `requirements.txt`를 설치하면 starlette 1.10.0 · uvicorn 0.55.0 · websockets 17.4가 streamlit 의존으로 들어온다. tornado는 들어오지 않는다.
- B는 FastAPI 없이 Starlette만 쓴다. FastAPI는 Starlette 위에 얹은 것이라 이 화면에는 필요 없다.
- 셋을 `requirements.txt`에 직접 `==`로 적는다. 노트북에 설치된 버전이 맥과 같은지는 확인하지 못했다.
- 어느 쪽이든 JS는 빌드 도구(npm) 없이 `app/ui/v2/static/`의 파일로 둔다 (`index.html` · `style.css` · `app.js` · `ops.js` · `settings.js` · `standby.js` · `calib.js` · `log.js` · `confirm.js` · `hand.js` · `mic.js` · `mic-worklet.js` · `cube.js` · `doing.js`). 인터넷이 없어도 된다.
- 서버는 AGENTS.md의 "서버 추가 금지"에 걸릴 수 있다. 하지만 Streamlit도 같은 프로세스 안의 웹 서버이고, 다른 기계와 통신하지 않는다. 그래서 같은 구조로 본다. PR 본문에 이 이유를 적는다.

## 4. 모듈별 설계

### app/hw/hub.py — 장치 모음 (F1 · F4 · F6 · F7)

- v1 `app/ui/devices.py`의 `Registry` · 일꾼 · `stop_all` · `set_torque` · `teleop_set` · `start_job` · `release_all`을 Streamlit 없이 옮긴다.
- 새로 더한다: `connect_all()` · `disconnect_all()`은 장치마다 결과를 담은 목록을 돌려준다. 하나가 실패해도 나머지를 계속한다.
- 새로 더한다: 팔 일꾼이 2초마다 모터 온도를 읽어 둔다 (그래프 F5).
- 새로 더한다: 노트북 손짓 카메라 자리 `gesture`.
- 토크 끄기는 `set_torque(slot, False, confirmed=True)`일 때만 된다. 확인을 거치지 않는 길은 `stop_all()` 하나뿐이다.
- 작업(Skill)이 도는 중이면 팔로워 토크 끄기와 원격조작 켜기를 거절하고 이유를 돌려준다.
- 장치 포트 · 카메라 번호 · 보정 id는 v1과 같은 곳(`config/devices.yaml`, `logs/hanbang/` 짝 맞추기)에서 읽는다.
- mock: `app/hw/mock_arm.py`(SO101Arm과 같은 모양), `app/hw/mock_camera.py`(그림을 만들어 주는 카메라). 테스트와 `--mock` 실행에 쓴다.

### app/core/brain.py — 두뇌 (F1 · F3 · F8 · F13)

- v1 `pages_auto.py`의 말 처리 · 확인 · 실행 · 정리 제안 · 먼저 말 걸기 · 손 정지 · 화면 소식 감시를 옮긴다.
- 필요한 것을 생성자로 받는다: 장치 모음, 계획 함수, 가드레일 함수, Skill 실행 함수, World State 읽기, 말하기, 시계.
  그래서 테스트에서는 모두 가짜로 바꿔 끼운다.
- PRD F1의 안전 동작 8개는 이 모듈의 테스트로 하나씩 확인한다.
- 작업대 종류는 `soma`이고 `config/hanbang_v2.yaml`의 `world`에서 읽는다. `config/devices.yaml`의 `planner_world`와는 따로 둔다.
- World State가 없으면 로봇 명령은 HOLD이고 이유를 말로 한다. 작업대 보기 스레드(`world_loop.py`)가 위 카메라에서 World State를 채운다.

### app/core/app_control.py — 앱 조작 (F9 · F6)

- 정해진 문장 목록 → `AppCommand(종류, 대상, 확인 필요 여부)`. 규칙으로 맞추고 LLM은 쓰지 않는다.
- 실행은 장치 모음의 연결 · 끊기 · 토크 · 원격조작 · 화면 이동만 부른다. 계획기와 Skill 모듈은 import하지 않는다.
- 위험한 조작(토크 끄기)은 확인 요청을 만든다. 10초 안에 말 · 마우스 · 손짓 집기로 확인하지 않으면 취소한다.
- 테스트: 앱 조작 문장이 계획기 · Skill을 부르지 않는다. 로봇 명령 문장은 앱 조작으로 잡히지 않는다.

### app/core/voice.py — 귀와 입 순서 (F8)

- `spikes/voice_turn.py`의 `VoiceTurn`과 `spikes/voice_listen.py`의 `SpeechSegment`를 옮긴다. spike 테스트(`tests/test_voice_turn.py`)도 같이 옮겨 돌린다.
- 소리 크기로 말 조각을 잘라 그때만 Whisper를 부른다. 그래서 Whisper가 쉬지 않고 도는 것은 아니다.
- 말 조각은 WAV로 감싸 `app/ui/ai.transcribe`를 그대로 부른다. 새 추론 코드는 없다.
- Thursday가 말하는 동안 겹친 말 조각은 버린다 (자기 목소리를 듣지 않게). 다만 끼어들기(`barge_in`)를 켜 두면 호출어로 시작하는 조각은 받아 말을 끊고 명령으로 처리한다.
- 귀 상태를 스냅숏에 넣는다: 대기 · 부름 받음 · 듣는 중 · 생각 중 · 말하는 중.

### app/hw/speaker.py — 소리 내어 말하기

- Windows: `spikes/voice_listen.speak_text`처럼 PowerShell의 System.Speech로 말한다.
- 그 밖의 OS와 테스트: 말하지 않고 기록만 하는 mock.
- 한국어 음성이 없으면 화면 자막만 보이고 설정 탭에 경고를 띄운다.

### app/hw/pico.py — Pico 비상 정지 상태 (F4)

- `firmware/pico_estop/tools/pico_link.py`의 `PicoLink`(상태 묻기 · 응답 읽기)를 감싼다.
- 상태 묻기(STATUS)만 한다. 정지 · heartbeat · 풀기 명령은 보내지 않는다. heartbeat를 켜면 v2가 느려지거나 멈출 때 Pico가 팔을 세우는데, 켤지는 #13 담당이 정한다.
- Pico 제어 포트는 한 프로그램만 열 수 있다. `estop_panel.py`와 같이 켜지 않는다.
- Pico 포트는 설정에서 읽는다. 없으면 "연결 안 됨".
- 상태는 `run` · `pressed` · `waiting_restart` · `?`(끊김 · 모름)로 나눠 화면에 보인다. 빨간 버튼 `pressed`면 앱도 stop한다.
- Pico로 멈춘 것은 앱에서 풀 수 없다. 초록 버튼으로 `run`이 되면 화면 서버가 종료 코드 75로 끝나고 런처가 서버만 다시 켠다 (`app/ui/v2/server.py` `RESTART_EXIT`).

### app/vision/gesture.py — 손짓 (F10)

- 노트북 카메라 화면 → 손 마디 21개 → 손 커서 위치와 집기(엄지 · 검지 끝 거리).
- 커서는 흔들림을 줄이게 부드럽게 따라가고, 집기는 켜짐 · 꺼짐 기준을 다르게 둬 깜빡이지 않게 한다.
- 손 마디를 얻는 함수 `hand_landmarks`를 `app/vision/backend.py`에 하나 더한다 (AGENTS.md 8번: 추론은 backend 한 곳). 지금 backend에는 손 중심만 있다.
- 브라우저에는 커서 위치와 "누름" 사건만 보낸다. JS가 그 자리의 버튼을 누른다.

### app/vision/overlay.py — 겹쳐 그리기 (F12)

- 손 위치 · 작업 구역 경계 · 칸 상태를 화면 좌표 도형 목록으로 바꾼다. 그리기는 브라우저가 한다.
- 칸 상태가 없거나 믿을 수 없으면 칸을 모두 "모름"(점선)으로 보낸다. "칸 상태 모름" · "보정 없음" 안내 글과 다음 큐브 조각 자리는 위 카메라 화면에 그리지 않는다 (12/17).

### app/core/eventlog.py — 기록 (F5)

- 모든 진행 줄을 `logs/hanbang2/<날짜>.jsonl`에 쓴다. 완료 · 보류 · 정지 · 거절은 `important: true`로 표시한다.
- 그래프 자료: 사건마다 단계별 시간, 팔마다 모터 온도(켜진 뒤부터 메모리에).
- 음성 원본 · 얼굴 · 손짓 카메라 화면은 저장하지 않는다.
- 작업대 보기가 결과를 못 내는 까닭이 바뀔 때마다 같은 파일에 `{"type": "world", ...}` 한 줄을 쓴다 (글 · 숫자만). 진행 줄 · 화면에는 보이지 않는다. `src`는 `loop`(보기 스레드가 버림 · 못 믿음) 또는 `read`(읽는 순간 못 씀)이고, `reason`이 null이면 정상으로 돌아온 것이다.

**실물 시험 뒤 "작업대 칸 상태를 아직 몰라요" · STATE_INVALID 원인 보기** (파일만 읽는다):

```powershell
.venv\Scripts\python.exe -X utf8 spikes\world_reason_summary.py logs\hanbang2\<날짜>.jsonl
```

`[막힌 때의 까닭 합계]`에서 가장 많은 까닭부터 본다. 칸 · 점수는 그 시각의 `world` 줄 `notes`에 있다. `정상`으로 나오면 같은 줄의 "앞 까닭"을 보고, 그것도 없으면 팔 연결 · 보정(Gate의 쓸 수 있는 팔)을 확인한다.

### app/core/recorder.py — 녹화 · 사진 (F14)

- 녹화 스레드가 정해진 fps로 장치 모음의 마지막 화면(위 · 손목 2대)을 읽어 카메라마다 MP4(OpenCV `mp4v`)에 쓴다. 카메라 일꾼을 기다리게 하지 않는다.
- 같은 박자에 `frames.jsonl`에 한 줄을 쓴다: 시각, 카메라별 프레임 번호, 그 순간의 World State(없으면 null과 이유), 손 위치.
- 녹화 폴더: `logs/hanbang2/recordings/<YYYYMMDD-HHMMSS>/` 안에 `top.mp4` · `left.mp4` · `right.mp4` · `frames.jsonl` · `meta.json`(카메라 이름 · 해상도 · fps · 시작 · 끝 · 끝난 이유).
- 녹화할 카메라 목록은 코드에 `("top", "left", "right")`로 고정한다. 설정으로 측면 · 손짓 카메라를 넣을 수 없게 한다 (얼굴).
- 최대 길이 · 남은 디스크 하한 · fps는 `config/hanbang_v2.yaml`에서 읽는다.
- 사진: 위 카메라 원본 PNG + 같은 모양의 JSON 한 개.
- 녹화는 로봇을 움직이지 않는다. 앱 조작 길(`app_control`)에서 켜고 끈다.

### app/vision/render.py — 그림 넣어 내보내기 (F14)

- `overlay.py`가 만든 도형 목록을 OpenCV로 원본 프레임에 그린다. 화면(브라우저)과 같은 도형을 쓰므로 화면에서 보던 그림과 같다.
- 내려받기를 누를 때 녹화 폴더의 MP4 · JSON을 읽어 그림 넣은 MP4를 새로 만든다. 원본은 바꾸지 않는다.
- 조각 윤곽 · 각도 · 점은 World State에 그 값이 있을 때만 그린다.

### app/ui/v2/ — 화면

- `server.py`: Starlette 앱을 uvicorn으로 띄운다. 127.0.0.1에만 연다. 페이지 · WebSocket · 카메라 MJPEG · 녹화 내려받기.
- `static/` (`index.html` · `style.css` · `app.js` 외 JS 파일들, 3절): 탭 4개, ■ 정지 고정, 버튼 높이 44px 이상, 확인 창, 손 커서.
- 브라우저는 0.5초마다 살아 있다는 신호를 보낸다. 실행 중 3초 넘게 끊기면 두뇌가 팔을 세운다.
- 실행: `python -m app.ui.v2` (실장비), `python -m app.ui.v2 --mock` (가짜 장비, 맥에서 개발 · 확인용).

## 5. 설정

- `config/hanbang_v2.yaml`: 작업대 종류(`world`: soma), 음성(`voice`: 호출어 `wake_words`, 대답 대기 8초 `answer_timeout_s`, 이어 듣기 10초 `follow_up_s`, 끼어들기 `barge_in`), 확인 창 10초(`confirm_timeout_s`), 안전(`safety`: 화면 소식 3초 · 손 감지 4초 · 눈 주기 · 작업대 보기 주기), 손짓 카메라(`gesture`), Pico 포트(`pico`), 서버 포트(`server`), 녹화 fps · 최대 길이 · 디스크 하한(`record`).
- 준비 · 쉬는 자세 · 확인 키: `standby`(준비 자세 손끝 좌표), `fold`(접힌 자세 관절 5개), `rest_fold_s`(일이 끝나고 접기까지 초, 0 = 바로), `start_fold`(켜면 접기), `fold_anywhere`(범위 밖에서도 스스로 돌아오기), `calib_block_mm`(보정이 이만큼 틀어지면 팔 막기), `auto_tidy_s`(칸 밖 조각을 손이 이 초 없으면 스스로 정리), `wrist_roll`(쉬는 자리 손목 돌림), `confirm_commands`(사람이 시킨 일을 묻고 실행할지, 기본 false), `connect_at_start`(앱을 켜면 팔 · 카메라 연결, 기본 true), `camera_assist`(측면 · 손목 카메라로 집기 돕기, 기본 꺼짐). 값 · 기본값은 파일의 주석을 따른다.
- 기존 `config/devices.yaml`은 읽기만 하고 고치지 않는다.
- 비밀값은 없다. 외부 서비스와 통신하지 않는다.

## 6. 보안 · 안전 점검

- 서버는 127.0.0.1에만 열려 같은 노트북 밖에서는 조작할 수 없다. WebSocket은 같은 출처(127.0.0.1 화면)에서 온 연결만 받는다.
- LLM 출력은 Plan JSON → 가드레일 → 등록된 Skill로만 간다. 앱 조작 모듈은 Skill을 import하지 않는다 (테스트로 확인).
- ■ 정지는 화면 서버 → `hub.stop_all()` 한 번의 함수 호출이다. 귀 · 손짓 스레드가 죽어도 동작한다.
- 하드웨어 비상 정지는 Pico 버튼이 따로 맡는다. 화면은 상태만 보여 준다.
- AI는 실제 팔로 시험하지 않는다. 실물 시험은 사람이 하고 기록 초안만 AI가 쓴다.

## 7. 위험과 대안

| 위험 | 영향 | 대안 |
|---|---|---|
| 1. 5일에 기능 11개 | 마감 못 맞춤 | WBS를 S1~S4 순서로, F11 · F12 일부는 P1 |
| 2. v1 로직 두 벌 | v1 버그 수정이 v2에 안 감 | 옮길 때 테스트를 같이 옮김. v1 화면을 지워(#237) 해결됨 |
| 3. 한국어 Windows 음성 없음 | 소리로 못 물음 | 자막으로 대신, 설정에 경고 |
| 4. 손짓 잘못 누름 | 원하지 않는 조작 | 로봇 계획은 손짓으로 못 시킴, 토크 끄기는 두 번 집기 |
| 5. 손 감지 속도 | 손 겹쳐 그리기가 늦음 | 노트북에서 재고 눈 주기를 설정으로 조정 |
| 6. 작업대 보기가 못 읽는 때 | 칸 상태를 몰라 옮기지 못함 | HOLD로 표시하고 이유를 말함 |
| 7. Whisper 부하 | 노트북 느려짐 | 말 조각이 있을 때만 인식, 노트북에서 실제로 잼 |
| 8. 녹화 3대 동시 저장 부하 · 용량 | 화면 · 손 감지가 느려짐 | fps를 설정으로 낮춤, 최대 길이 · 디스크 하한 |
| 9. 노트북 OpenCV의 MP4 저장 | 녹화 안 됨 | 맥에서는 mp4v 저장 · 읽기 확인, 노트북은 STEP 05 0.3에서 같이 확인 |
| 10. F14 추가로 P0 늘어남 | 12/11 마감 위험 | M2 끝에 일정 다시 보고 미룰 것을 사용자가 정함 |
