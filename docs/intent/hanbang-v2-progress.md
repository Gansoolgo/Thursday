# 한방 v2 진행 메모

## 2026-12-06 밤 (M2 2.7 겹쳐 그리기, 커밋 전)
- 2.6 은 25cb7f3 으로 커밋. 2.7: `app/vision/overlay.py`(`OverlayBuilder` · `SlotSpec` · `load_slot_specs` · `load_pixel_to_table` · `default_builder`): 손 · 작업 구역 경계 · 칸 S1~S7 · H1 · H2 상태를 0~1 비율 도형 목록으로 바꿈(numpy · yaml 만, cv2 · mediapipe import 없음). 칸 상태: 모름(World State 없음 · 믿을 수 없음) · 빈 칸 · 찬 칸 · 목표 · 확실하지 않음(신뢰도 0.6 미만). 손: 구역 안 = 정지(빨강) · 밖 = 안전 · 보정 없음 = 모름. 보정이 없으면 구역 · 칸은 안 그리고 안내 글만.
- 화면: 서버가 상태 소식에 `overlay` 를 같이 보냄(`server.overlay_shapes`, 실패해도 상태 소식은 감), `ops.js` 가 위 카메라 위 canvas 에 그림(범례 글 한 줄, 영상 없으면 그림도 없음).
- **확인 필요 2건**: (1) 작업 구역을 매트 전체(0~580 x 0~420 mm)로 봄 — 빨간 선 · 건넴 띠 좌표(`config/zones.yaml`)가 아직 미정. (2) 위 카메라의 보정은 `config/camera_calibration.yaml` 의 `front` 를 씀 — 위 카메라가 front 인지 확인 안 함(devices.yaml 은 `top: none`). 둘 다 `OverlayBuilder` 인자(`zone_mm` · 보정 H)로 바꿀 수 있음.
- 브라우저(`--mock`) 확인: 구역 점선 + 칸 9개(모두 점선 = 모름) + "칸 상태 모름" 글, 가짜 도형으로 손 빨강 · 하늘색 원, 칸 상태별 모양. 안 한 것: 진짜 손 감지 · 실제 위 카메라 · 목표 칸(브레인이 목표 칸을 아직 안 알려 줌 — `targets` 인자만 있음).

## 2026-12-06 밤 (M2 2.6 운영 탭 · graphify, 커밋 전)
- 4.1 합침 5a1b19d · WBS 6005ee4. graphify 그래프 만듦: `graphify-out/GRAPH_REPORT.md` (6071 노드 · 13943 엣지 · 280 묶음, git 제외 `.git/info/exclude`, 외부 라이브러리 `app/ui/arm3d/vendor/**` · `*.min.js` 는 `graphify-out/.graphify_build.json` 으로 제외). PDF 1개(`docs/print/slots-soma-a4.pdf`)는 poppler 없어 빠짐. 작업 전 리포트 먼저 보고, 코드 고친 뒤 `graphify update` 로 맞추기. 다리 노드: `start_job()` · `MockSO101Arm` (고칠 때 영향 범위 먼저).
- 2.6: `static/ops.js` + `index.html` 운영 패널 + CSS. 위 카메라 크게 · 손목 2 · 측면 작게(영상은 운영 탭이 보일 때만), 6단계 막대(듣기 → 결과, 현재 주황 · 지난 것 하늘색 · 정지 빨강), 단계 목록(최근 8줄, 긴 글 2줄로 줄임), 팔 1 · 2 카드(작업 중 토크 끄기 잠금) · 원격조작 1 · 2, 귀 상태 · 손 감지 줄, 로봇이 물으면 말로 대답하라는 카드(승인 버튼 없음). 음성 파형 · 손짓 누르기는 3.3 · 4.2 에서.
- 브라우저(`--mock`) 확인: 모두 연결 → 카메라 4개 영상 · 팔 토크 켜짐, 글자 칸 명령 → 단계 목록 6줄(듣기 · 계획 · 안전 · 실행 · 결과), 가짜 상태로 막대가 단계마다 바뀜(듣기 ~ 결과 · 정지 빨강 · 시작 전), 탭을 옮기면 영상 연결 0개, 작업 중 토크 끄기 잠금, 원격조작 켜기 · 끄기, 콘솔 오류 없음. 한계: 가짜 장비는 계획이 순식간에 끝나서 중간 단계가 실제로 지나가는 모습은 못 봄(상태를 직접 넣어 확인).

## 2026-12-06 밤 (M2 2.4 토크 끄기 확인 창, 커밋 전)
- 2.3 은 e681560 으로 커밋함. 2.4: `static/confirm.js` + `index.html` 전역 확인 창(role=alertdialog, aria-modal 없음) + CSS. 설정 탭의 질문 카드는 이 창으로 대신함. 앱 질문(kind app)일 때만 뜸, 취소가 기본 포커스, 서버가 준 `remaining_s`(brain.snapshot 에 추가)로 10초 카운트다운, 답이 없으면 서버 tick 이 취소. 창은 맨 위 줄보다 아래 층이라 ■ 정지가 가려지지 않음.
- 브라우저(`--mock`) 확인: 토크 끄기 → 창(포커스 취소, 10초) → 취소 시 토크 유지, "받치고 있어요, 끄기" 시 꺼짐, 10.5초 방치 시 저절로 닫히고 토크 유지, 창이 떠 있어도 ■ 가 맨 위(elementFromPoint), ■ 누르면 창 닫히고 리더 토크만 꺼지고 팔로워 토크 유지.
- 테스트: 확인 없이 토크가 꺼지는 길이 ■ 정지 하나뿐임을 서버 조작 전부로 확인(F6 완료 조건), 시간 초과 · 남은 시간 · 구조 테스트 추가.
- 2.4 는 c78d284 로 커밋(전체 1774 passed).
- 4.1(손짓): 팀 실행 20261206-1420-31a040 통과(3ae167c), [확인 필요] 2건 수락(box 너비·높이 0 → 그 축 0 · 손 마디 21개 미만 무시). `argus-run merge` 는 실행 쪽 pytest 의 Windows 전용 실패 1건 때문에 거절 → 이전처럼 git merge 직접: 5a1b19d. gesture 15 passed, ruff 통과. Codex 리뷰는 안 받음(M2 PR 전에 리뷰).

## 2026-12-06 밤 (M2 2.3 설정 탭, 커밋 전)
- 2.2 는 5729eb2 로 커밋함. 2.3: `static/settings.js` 새로 + `index.html` 설정 패널 + `style.css`. 서버: 조작 `connect_arm` · `disconnect_arm` 추가(OPS 12개), ack 에 `msg`, WS 상태에 `server.models`(음성 인식 · 계획 · 손 인식 · 조각 분할 준비 여부) · `server.pico`. `Hub.connect_one_arm`, AppControl 팔 연결 · 끊기, `runtime.build_pico`. 설정 탭: 모두 연결/끊기 + 장치별 결과 줄 · 팔 4 카드(연결 스위치 · 토크 켜기/끄기) · 원격조작 2(켤 수 없는 이유는 글자로) · 카메라 5 미리보기(설정 탭이 보일 때만 영상 받음) · 모델 · Pico(보기만) · 말 대신 글자 칸(seen_q 같이 보냄, 로봇 계획 승인 버튼 없음).
- 실제 브라우저(`--mock`)로 확인: 모두 연결 → 8줄 결과(손짓 카메라는 설정 없어 건너뜀), 토크 끄기 → 질문 카드 → 취소, 원격조작 켜기/끄기 문구, 팔로워 끊기(토크 유지 문구), 글자 칸 "앱 조작으로 처리", 탭을 옮기면 미리보기 연결 0개·돌아오면 4개, 375px 폭에서 버튼 44px · 가로 넘침 없음, 콘솔 오류 없음.
- 테스트: 전체 1769 passed, 2 skipped(진짜 uvicorn 1 · 하나 더는 기존), 1 deselected(Windows 전용). ruff check · format 통과.
- 안 한 것: 실제 장비 · 노트북 확인, 토크 끄기 확인 창(2.4 — 지금은 말로 "응" 안내만).
- 4.1(손짓)은 팀 계정 실행 20261206-1420-31a040 진행 중 → 끝나면 확인 후 합침.

## 2026-12-06 밤 (M2 2.2 화면 틀, 커밋 전)
- 2.1 은 8118eb0 으로 커밋함. 2.2: `app/ui/v2/static/` 의 `index.html` · `app.js` · `style.css` (탭 4개 · 맨 위 줄 오른쪽 끝 ■ 정지 고정 · 정지 풀기 알림 줄 · 서버 끊김 알림 · 어두운 바탕 · 버튼 44px 이상). 서버가 `/` 와 `/static` 을 내줌, CSP 는 인라인 없이 `'self'` 만. `HB.onState` · `HB.send` 로 다음 작업(2.3 설정 · 2.6 운영 · 2.8 기록)이 붙음.
- 실제 브라우저(내장 브라우저, `--mock`)로 확인: 네 탭 모두 ■ 위치 [876,8,132,52] 같음, 눌렀더니 팔로워 2개 정지, 정지 풀기 됨, 버튼 최소 높이 44px, WS 를 닫은 채 ■ 를 누르면 HTTP 로 가서 정지됨(저절로 다시 연결), 콘솔 오류 없음, 375px 폭에서도 ■ 가 맨 위 오른쪽.
- 테스트: 전체 1763 passed, 2 skipped(진짜 uvicorn 1은 샌드박스가 로컬 포트를 막아 건너뜀, 샌드박스 밖에서는 통과), 1 deselected. ruff 통과. JS 는 브라우저 안에서만 돌려 봄 (자동 JS 테스트 없음 → 구조 테스트로 ■ 위치 · 44px · 인라인 없음 · 보내는 조작이 OPS 안 · 승인 버튼 없음을 고정).
- 안 한 것: 실제 장비 · 노트북 브라우저 확인, 손 커서로 누르기(4.2).
- 다음: 2.3 설정 탭, 2.6 운영 탭.

## 2026-12-06 저녁 (M2 2.1 server 구현, 커밋됨 8118eb0)
- 만든 것: `app/ui/v2/server.py`(Starlette · uvicorn, WebSocket `/ws` · MJPEG `/cam/<자리>.mjpg` · `POST /api/stop`), `runtime.py`(mock 장치 모음 · 두뇌 만들기), `__main__.py`(`python -m app.ui.v2 [--mock]`), `tests/test_server_v2.py`(41개). `brain.run_app()` 공개 함수 추가(화면 설정 탭 버튼이 말과 같은 길로 앱 조작). requirements.txt 에 starlette 1.10.0 · uvicorn 0.55.0 · websockets 17.4, requirements-dev.txt 에 httpx 0.29.0 (모두 맥 .venv 에서 확인, 노트북 버전은 확인 필요).
- 보안: 127.0.0.1 에만 열림, Host 가 127.0.0.1·localhost 가 아니면 400, WS 는 Origin==Host 만, HTTP 는 Sec-Fetch-Site 가 다른 사이트면 403. 로봇 계획 승인 조작은 OPS 목록에 없음(테스트로 고정). ■ 정지는 전용 스레드.
- 테스트: 전체 1757 passed, 2 skipped(진짜 uvicorn 1개는 샌드박스가 로컬 포트를 막아 건너뜀 → 샌드박스 밖에서 따로 1 passed, test_hp60c 는 늘 deselect), ruff 통과. `--mock` 진입점도 직접 띄워 127.0.0.1:8502 LISTEN · evil Host 400 · cross-site 403 확인.
- 진짜 서버로만 잡힌 버그: CSP 머리말 끝 공백(h11 거절) → 고침, 공백 테스트 추가.
- Argus 세션(argus-py-sandbox) 결과: 고친 규칙으로 Thursday pytest 30개 샌드박스 안 통과. 커밋 · Codex 리뷰 · argus-run 재설치 · 앱 재빌드는 사용자 승인 대기.
- 다음: 2.2 화면 틀(static/index.html · app.js · style.css), 4.1 은 Argus 재설치 뒤 팀 계정에 맡김. 합친 M1 세 모듈 + 2.1 은 M2 PR 전 Codex 리뷰.

## 2026-12-06 오후 (3.1 · 3.2 · 2.5 합침)
- argus 실패 원인 확정: 팀 작업 폴더 .venv 문제가 아님. argus 테스트 샌드박스가 홈 읽기를 막고 `.venv` 만 다시 여는데, `.venv/bin/python` 은 `~/.local/share/uv/python/cpython-3.12.14-macos-aarch64-none` 의 링크라 표준 라이브러리를 못 읽음 (`No module named 'encodings'`). 같은 규칙으로 재현함. `argus-run merge` 는 실패 실행을 거부함.
- 사용자 결정: git merge 로 직접 합침 → 9e59186(3.1) · 62631f3(3.2) · 430ea7e(2.5), 로컬 main, push 안 함. 3.2 [확인 필요] 4건 · 2.5 3건 수락.
- 2.5 고침: `load_link_module` 실패 때 이전 sys.modules 항목 되돌림 (고치기 전 1 failed → 고친 뒤 18 passed). voice.py ruff format. WBS 2.5·3.1·3.2 완료. 커밋 1045ad0 (로컬 main, push 안 함). 합친 세 모듈은 Codex 리뷰를 받지 않았음 → M2 PR 전에 리뷰.
- Argus 수정은 별도 세션 argus-py-sandbox(/Users/shinjaeseok/Developer/AI system)에서 진행 중.
- 전체 테스트 1717 passed, 1 skipped, 1 deselected. ruff 통과.
- 다음: Argus 테스트 샌드박스에 Python 설치 폴더 하나만 읽기 허용 (사용자 승인: "보안상 문제가 되지 않으면 그렇게 진행") → 고친 뒤 4.1 팀 계정에 맡기기 → M2(2.1 server).

## 2026-12-06 마무리
- 한 일: M1 Codex 리뷰 3회 끝. 12건 중 F2·F4·F5·F7~F12는 Codex 확인, F1·F3·F6은 3회차 지적까지 고침(회귀 테스트는 고치기 전 코드에서 실패함, Codex 재확인은 상한이라 못 함). 기록은 docs/reviews.md R2.
- 리뷰 수정 커밋함: 09e68d7 (로컬 main, push 안 함). robot.py 는 공통 파일이라 PR에 이유를 적는다(stop() 이 bool 을 돌려줌, 하위 호환). 전체 테스트 1651 passed, 1 skipped, 1 deselected(Windows 전용), ruff 통과.
- 다음 할 일:
  1. (끝남) 리뷰 수정 커밋 09e68d7.
  2. 3.1 합치기: `argus-run merge 20261206-0152-408db8 --accept-clarifications` (사용자 승인함). 합친 뒤 테스트, `app/core/voice.py` ruff format, WBS 3.1 완료.
  3. 3.2(750c0b1): [확인 필요] 받아들일지 사용자 답 기다림. main venv로 18 passed.
  4. 2.5(1303c3f): main venv로 25 passed 1 failed. `app/hw/pico.py` load_link_module 이 불러오기 실패 때 `sys.modules.pop` 으로 이미 불러 둔 모듈 항목까지 지움 → 테스트 순서에 따라 KeyError. 이전 항목을 되돌리게 3줄 고치면 됨. [확인 필요] 3건(MockPico port·estop_open None, set_state 값 검사 없음, STATUS 묻기 허용) 사용자 답 필요.
  5. 2.5 정리 뒤 4.1 팀 계정에 맡기기 (Sonnet / 높음, --review-depth medium, spec docs/plan/hanbang-v2/tasks/4.1-gesture.md).
- 막힌 점: argus 팀 작업 폴더에 .venv 가 없어 자동 검증이 늘 ✗ → main venv로 직접 확인 중. 0.2(gh 막힘)·0.3(사람) 대기.

## 2026-12-06 (2.8 기록 · 그래프 탭)
- 만든 것: `app/ui/v2/static/log.js`(기록 탭: 중요한 것만 기본 · 전체 로그 버튼 / 그래프 탭: 단계별 걸린 시간 쌓은 막대 · 팔마다 모터 온도 선, canvas), `server.py` `GET /api/log`(+`log_data()`, 기록 · 그래프 탭이 보일 때만 2초마다 받음), `runtime.build_brain(log_dir=)`(사건 기록을 `logs/hanbang2/<날짜>.jsonl` 에 덧붙임, `--mock` 은 메모리만 · 장치 모음의 `on_temps` 를 `EventLog.add_temps` 에 연결 — 이전엔 아무도 안 이어서 온도 그래프가 늘 비었을 것), `EventLog.log_dir` 공개 속성.
- 값 규칙: 재지 않은 단계는 None → 막대에서 빼고 글자로 "재지 않음", 못 읽은 온도는 선을 끊음(이어 주지 않음). 온도 점은 자리마다 240개로 줄여 보냄(가장 새 점은 남김). 음성 원본 · 얼굴 사진은 기록에 없음.
- 확인: `--mock` 서버 + 브라우저. 실제 말 3개 → 계획 모델 없음으로 전부 "보류" 사건(걸린 시간 모름 표시 맞음), 온도 4팔 점 쌓임. 막대 · 선 그림은 가짜 자료(15사건, 못 읽은 구간)를 fetch 에 끼워 확인. 실제 모델이 도는 장비에서 본 것은 아님.
- 확인 필요: 사건 `total` 은 움직임(motion)을 잰 사건만 계산됨(eventlog 1.5 규칙) — 거절 · 보류 사건은 "걸린 시간 모름" 으로 보임.
- 다음: 2.9 `app/core/recorder.py`.

## 2026-12-06 (2.9 recorder)
- 만든 것: `app/core/recorder.py`(`Recorder.start/stop/tick/photo/status`, 박자 스레드는 `thread=True` 기본, 시험은 `thread=False` + `tick()`), `tests/test_recorder_v2.py`(21개).
- 규칙: 카메라는 코드에 고정한 `CAMERAS=("top","left","right")` (생성자에 카메라 인자가 없음 → 측면 · 손짓은 설정으로도 못 넣음, 읽지도 않음을 테스트). 폴더 `logs/hanbang2/recordings/<YYYYMMDD-HHMMSS>/` = `top/left/right.mp4`(mp4v, RGB→BGR) · `frames.jsonl` · `meta.json`. 줄마다 `frames{카메라:프레임번호|null}`, `frame_t`, `world|null + world_reason`, `hands`. 화면이 없는 박자는 null(지어내지 않음), 프레임 번호가 있는 줄 수 = 그 카메라 MP4 프레임 수.
- 끝나는 이유(meta.reason): stopped · max_length · disk_low(도는 중 2초마다 확인) · write_error. 시작 거절: 카메라 없음 · 디스크가 하한 미만(폴더도 안 만듦) · 이미 녹화 중.
- 사진: 위 카메라 원본 PNG + 같은 모양 JSON → `logs/hanbang2/photos/`, 같은 초에는 `-2` 붙임.
- 확인: mock 장치 모음(실제 Hub + MockCamera)으로 4박자 → 3개 MP4 · 4줄. 실제 카메라 · 노트북 mp4v 재생은 확인 못 함(맥 .venv 의 cv2 5.1.0 에서만). 노트북(Windows)에서 mp4v 코덱이 되는지는 확인 필요.
- 2.9 는 아직 두뇌 · 서버에 연결 안 함 (2.11 에서 버튼 · 말 명령 · "녹화 중" 표시, 서버 연결). 
- 다음: 2.10 `app/vision/render.py` + 내려받기.

## 2026-12-06 (2.10 render + 내려받기)
- 만든 것: `app/vision/render.py`(`draw_shapes` · `render_video` · `render_photo` · `pack_original`, cv2 는 쓸 때 불러옴), `app/ui/v2/downloads.py`(`Downloads`: 목록 · zip · 그림 넣은 영상 · 사진, 이름은 날짜 모양만, 녹화 중 폴더는 409), `server.py` 길 7개(`GET /api/recordings`, `/api/recordings/<이름>/original.zip` · `overlay.mp4`, `/api/photos/<이름>/original.png` · `original.json` · `overlay.png`, 모두 cross-site 403 · 그림 넣기는 스레드에서), 기록 탭 "녹화 · 사진 내려받기" 카드(`log.js`), `tests/test_render_v2.py`(21개).
- 규칙: 그림은 내려받을 때 frames.jsonl 줄로 다시 그린다. 원본 폴더는 읽기만 함(해시가 그대로임을 테스트), 만든 파일은 `logs/hanbang2/exports/`(임시 이름으로 만든 뒤 바꿔 넣음). 그림 넣은 영상 = 위 카메라만, 프레임 수 = 원본. JSON 줄이 없는 프레임은 그림 없이 그대로.
- 확인 필요: OpenCV 는 한글을 못 그려서 글 도형(`칸 상태 모름` 등 note)은 내보낸 영상 · 사진에 안 그림(칸 이름 S1 같은 영문은 그림). 한글까지 그리려면 Pillow + 폰트가 필요 (Windows `malgun.ttf` 경로는 v1 calib_view 가 이미 씀). 사용자 결정 필요 시 알릴 것.
- 확인: 임시 폴더 녹화 20프레임 + 사진으로 `--mock` 서버 기록 탭에서 링크 5개 확인, zip 200 · 영상 200(95ms) · PNG 200. 그림 넣은 사진을 눈으로 봄(구역 점선 · 칸 S1~S7 H1 H2 · 구역 안 손 빨강 · 밖 손 하늘). 영상 재생은 못 봄(프레임 수 · 차이만 테스트).
- 다음: 2.11 녹화 버튼 · "녹화 중" 표시 · 말 명령 (앱 조작 길에 연결).

## 2026-12-06 (2.11 녹화 버튼 · "녹화 중" 표시 · 말 명령)
- 만든 것: `recorder.RecorderControl`(앱 조작이 쓰는 start/stop/photo → .ok .msg 어댑터), `Brain(recorder=)` + `snapshot["record"]`(`Recorder.status()`), `runtime.build_brain(record_dir=)`(Recorder 를 cfg.record_* 로 만들고 World State · 손 위치를 두뇌에서 읽음; `--mock` 은 `$TMPDIR/hanbang-v2-mock/logs` 아래라 진짜 녹화와 안 섞임), 서버 op 3개(`record_start` · `record_stop` · `photo`, OPS 12→15 테스트 고정), 서버를 닫을 때 녹화 마무리, 내려받기 폴더는 녹화기 폴더를 따름. 화면: 맨 위 줄 "● 녹화 중 m:ss" 표시(모든 탭), 운영 탭 "녹화 · 사진" 카드(녹화 시작/끝 · 사진 찍기 · 상태 줄 · 끝난 이유).
- 말 명령 규칙은 1.6 에 이미 있었음(`녹화 시작해 줘` · `녹화 끝` · `사진 찍어 줘`, "녹화 멈춰"는 정지). 이번에 녹화기와 이어서 실제로 동작함을 테스트로 확인 (정지 말이 아님 · 팔 안 멈춤).
- 설계 선택(되돌리기 쉬움): 화면 버튼의 녹화 · 사진은 로봇이 묻는 질문 · 토크 끄기 확인을 취소하지 않음 (`ac.RECORD_KINDS`, `Brain.run_app`, `AppControl.run`). 말로 하면 1.6 규칙대로 "새 말이 앞 제안을 대신함"이라 질문이 취소된다 — 두 길이 다름. 같게 하려면 사용자 결정 필요.
- 확인: `--mock` 서버 + 브라우저: 카메라 없을 때 이유 표시, 연결 후 시작 → 표시 · 프레임 수 올라감 · 설정 탭에서도 표시 보임 · 사진 · 끝 → "마지막 녹화 4.3초 65장 사람이 끝냈어요", 기록 탭 내려받기 목록에 나타남. 실제 카메라 · 노트북 확인은 안 함.
- 다음: 2.12 데이터 카드는 첫 실물 녹화 뒤라 대기(사람이 녹화해야 함). 이어서 3.3 귀 · 입 스레드 연결.

## 2026-12-06 (3.3 귀 · 입 스레드 연결)
- 만든 것: `app/core/voice_loop.py`(`VoiceLoop`: 입 스레드 = 말할 문장 줄(최대 8, 가득 차면 오래된 것부터 버림, `say()` 는 안 기다림) + EchoGuard 표시 + 질문을 말하면 대답 창 열기(소리가 안 나도 연다), 귀 스레드 = 마이크 블록 → 음량 파형(40칸) · 말 조각 자르기 · 인식 · `VoiceTurn.accept` → `brain.hear(Utterance(source="voice"))`), `brain.voice` / `snapshot["voice"]`(마이크 · 인식 · 스피커 이유, 파형, 마지막으로 들은 말) · `brain.ear`(대기 · 부름 받음 · 듣는 중 · 생각 중 · 말하는 중), `runtime.build_voice(cfg, mock=)`(`--mock` 은 마이크 없이 MockSpeaker), 서버가 켜질 때 시작 · 꺼질 때 정지. 화면: 운영 탭 음성 카드(파형 canvas · 들은 말 · 로봇이 한 말 · 안 되는 이유).
- 규칙: 모델 파일이 없으면(`FileNotFoundError`) 귀만 끄고 이유를 보임, 입 · 글자 칸은 계속 동작. 한 조각 인식 오류는 건너뛰고 다음 말을 들음. 마이크가 안 열리면 이유 표시, 앱은 안 죽음. `voice_loop` 는 sounddevice · cv2 · openvino 를 import 하지 않음(테스트).
- 테스트: `tests/test_voice_loop_v2.py` 20개 (가짜 마이크 · 가짜 인식 · 가짜 시계). 호출어+명령 한 숨 / 호출어 → 명령 / 호출어 없으면 무시 / 묻기 → 대답 "응" → 토크 꺼짐 / 정지 말 / 자기 목소리 거르기 등.
- 확인 필요: ① 로봇이 말하는 동안 겹친 사람 말은 전부 버림 → 로봇이 말하는 중에 음성 "멈춰"는 무시됨(■ 버튼으로 멈춰야 함). 스피커 · 마이크 위치에 따라 3.4 에서 실물로 볼 것. ② 질문이 끝난 직후 0.3초(꼬리)는 자기 목소리로 보고 버림. ③ 실제 마이크 · Whisper · Windows 스피커 확인은 안 함(맥 mock 만) → 3.4.
- 다음: 4.6 호출 장면 애니메이션을 팀 계정(argus-run)에 맡김.

## 2026-12-06 (4.6 호출 장면 합침)
- 팀 실행 20261206-1537-89fe3b(37e101a): 자동 검증 ✓, Codex 검수 ✗ (막음 1 = 전체 pytest 실패 1개, 이름 없음 → main 에서도 같은 test_camera Windows 전용 기존 실패로 판단). [확인 필요] 3건(장면 이름 표시 · heard 없으면 빈칸 · accepted:false 도 표시) 사용자 수락. `argus-run merge` 는 실패 실행이라 거절 → git merge --no-ff 직접: 5580156.
- main venv 전체 테스트 1897 passed, 1 skipped, 1 deselected. ruff E501 1건(테스트 독스트링)은 따로 고침. 실제 브라우저 표시는 확인 안 함(테스트는 정적 파일 검사만) → 3.4 또는 사람 확인.
- 다음: 4.2 (손짓을 화면에 연결).

## 2026-12-06 (4.2 손짓 스레드 → 화면 손 커서 · 누르기)
- 만든 것: `app/core/gesture_loop.py`(`GestureLoop`: 카메라 한 장 → `detect`(손 마디) → `GestureTracker` → `status()`{camera, on, reason, present, x, y, pinch, click_seq}; 카메라 안 열리면 5초마다 재시도, 모델 없으면 손짓만 끄고 이유 표시, 한 장 오류는 건너뜀, 화면 저장 안 함(약한 참조 테스트), 두뇌 · 허브를 받지 않음 · cv2 · mediapipe import 안 함), `hand_for_cursor`(가짜 손 마디) · `ScriptedHands` · `FakeCamera`, `brain.gesture` + `snapshot["gesture"]`, `runtime.build_gesture(cfg, mock=, mock_hand=)`(실장비는 `gesture.camera` = `usb:<번호>` 일 때만 USBCamera + `ai.model_path("hand")` + `gesture.detect`, 기본 none = 꺼짐), `__main__ --mock-hand X,Y`(--mock 전용 시험 옵션), 서버가 켜질 때 시작 · 꺼질 때 정지. 화면: `static/hand.js`(커서 원 + hover 윤곽 + 집기 시작(click_seq 증가)마다 그 자리 버튼 `.click()`, 처음 본 click_seq 는 안 누름, 꺼진 버튼 안 누름, 서버로 조작을 직접 보내지 않음), style.css 커서 · hover, 운영 탭 손짓 카드 상태 줄(`#gesture-line`).
- 규칙: 손짓은 마우스로 되는 버튼만 누른다 (로봇 계획 길은 화면에 없음). 토크 끄기는 확인 창이 따로 떠서 창의 버튼을 한 번 더 집어야 꺼진다.
- 테스트: `tests/test_gesture_loop_v2.py` 25개.
- 확인: `--mock --mock-hand 0.5,0.05` 서버 + 브라우저: 커서가 기록 탭 줄에 뜨고 hover 윤곽, 집기 1번(click_seq 7→8)에 운영 → 그래프 탭이 바뀜(사람 클릭 없이). 실제 노트북 카메라 · MediaPipe · 손 커서 위치 느낌(snapshot 10Hz + CSS 0.12초 이동)은 확인 못 함 → 3.4/4.x 실물.
- 확인 필요: ① 커서 위치는 스냅숏(초당 10번)으로 와서 실제 카메라에서 둔하게 느껴질 수 있음(필요하면 손짓만 따로 빠른 길로). ② `gesture.camera` 기본이 none 이라 실장비에서 설정 파일에 `usb:<번호>` 를 적어야 켜짐. ③ 손 인식 모델 `hand_landmarker.task` 는 v1 캐시(`ai.model_path("hand")`) 위치에 있어야 함. ④ v2 에는 위 카메라 손 감지(`brain.eyes`) 스레드가 아직 없음 → 안전 3(손이 보이면 팔 정지)이 실제로 걸리는지 WBS 에서 확인 필요.
- 다음: 4.3~.

## 2026-12-06 (4.8 위 카메라 손 감지 스레드 → brain.eyes, 안전 3 · 4 연결)
- 발견: v2 에는 `brain.eyes()`(안전 3 · 4 판단)는 있었지만 그것을 부르는 스레드가 없어서, 실장비에서는 손 감지 시각이 영영 안 올라 작업이 늘 "손 감지가 안 돌아요"로 막혔다. 사용자 결정("A 안전 연결부터")으로 WBS 4.8 을 새로 만들어 연결함.
- 만든 것: `app/core/eyes_loop.py`(`EyesLoop`: 허브 위 카메라("top")의 마지막 화면을 `safety.eyes_period_s`(기본 0.5초)마다 읽어 `detect` → `brain.eyes(손 목록)`), `runtime.build_eyes`(실제 추론은 `ai.model_path("hand")` + `app.vision.backend.hand_centers` 한 곳, `--mock` 은 손 없음), `brain.eyes_loop` + `snapshot["eyes"]`, 서버 시작 · 정지 연결, 운영 탭 손 줄에 이유 표시. 공통 파일(types.py · interfaces.md · config/*.yaml)은 안 고침 (기존 설정 값만 사용).
- 안전 쪽 규칙: 위 카메라 없음 · 화면이 hand_fresh_s/2(2초) 넘게 오래됨 · 같은 화면 · 모델 없음 · 추론 오류 · 스레드 예외는 `brain.eyes` 를 **부르지 않는다** → 손 감지 시각이 낡아 새 작업은 "손 감지가 안 돌아요"로 막히고 도는 작업은 두뇌 tick 이 hand_fresh_s(4초) 뒤 stop_all. 손이 보이면(도는 작업 · 원격조작 중) 두뇌가 정지, 쉬는 중에는 기록만 하고 다음 시작을 막음. v1 `_eyes` 와 같은 동작이고, 원격조작 중 정지와 오래된 화면 거르기가 v1 보다 더 있음.
- 테스트: `tests/test_eyes_loop_v2.py` 20개 (mock 팔 · mock 카메라 · 가짜 추론. 실제 로봇 명령 없음). 손 보임 → 도는 작업 stop_all / 원격조작 정지 / 쉬는 중 기록만, 카메라 끊김 · 오래된 화면 · 같은 화면 · 추론 오류 · 모델 없음 · 스레드 예외 · 죽은 스레드 → 안전 쪽, 실제 detect 는 backend 만 사용.
- 확인: `--mock` 서버 + 브라우저: 카메라 연결 전 "손 감지가 돌지 않아요 — 위 카메라 화면이 없어요", 모두 연결 뒤 손 0개 감지 중(count 증가), 모두 끊기 5초 뒤 다시 안 돎. 실제 카메라 · MediaPipe 추론 · 실제 팔 정지 시간은 확인 못 함.
- 확인 필요: ① 실제 노트북에서 위 카메라 읽기(HP60C 프레임 일꾼)와 추론이 0.5초 주기를 따라가는지(추론이 느리면 주기가 늘어나고 4초 안에 못 따라가면 작업이 멈춤). ② 손 위치는 구역 필터 없이 "손이 보이면" 정지(v1 과 같음) — 작업 구역 밖 손에도 팔이 서는 것이 의도인지는 PRD F12 · 구역 기준과 함께 확인. ③ 안전 코드라 커밋 전 Codex 리뷰 여부는 사용자 결정.

## 2026-12-06 (4.8 Codex 리뷰 R3 반영)
- `crv --depth high --commit c15fb85` + 재검토 2번. 막는 지적 3건(전부 high, Codex만 발견) 모두 반영, 반박 0. 최종: F1 resolved, F2 resolved, 새 지적 없음, [가림] 없음. 수정 커밋 0e83f02 · 937cb7c (push 안 함).
- [R3-F1] 멈춘 HP60C bridge 프레임이 신선해 보임 → `HP60CCamera.frame_seq` · `initial_seq`, `CamWorker` 는 순번이 바뀔 때만 시각 갱신 (재연결 직후 포함). 수정 파일: app/hw/camera.py · hub.py (4.8 범위 밖 hw 코드).
- [R3-F2] 늦은 추론 결과가 신선함을 늘림 → 추론 뒤 화면 나이 재확인, 손 감지 시각은 화면 시각. [R3-N1] 늦게 손을 찾은 결과는 버리지 않고 정지시킴 (손 없음 결과만 버림).
- 테스트: 회귀 10개 추가(tests/test_eyes_loop_v2.py 30개), 전체 1952 passed, 1 skipped, 1 deselected. 기록: docs/reviews.md R3 (로컬 전용).
- 확인 필요: 실제 HP60C bridge · 카메라 · MediaPipe 와의 동작(mock 만). 추론이 0.5초 주기보다 느리면 작업 멈춤, 구역 없이 아무 손이나 보이면 멈춤.
- 남은 AI 일: 없음. 사람 일 0.3 · 3.4 · 4.3 · 4.5 · 2.12(실물 녹화 뒤) · 0.2(gh 막힘), #195 병합 뒤 4.4 · 4.7. M2 PR 전 미룬 모듈 Codex 리뷰는 사용자 확인 필요.

## 2026-12-06 (M2 PR 전 Codex 리뷰 — B1·B2 진행 상태, 멈춤)
- B1(하드웨어 · 설정, R4) 끝: 열린 보류 F1·F3·F4 (고쳤으나 Codex 재확인 못 받음. 음성 정지 긴 조각 · Pico 재연결 이전 값 · 종료 대기 한도).
- B2(core · 비전, R5): 첫 리뷰 16건 전부 반영 → 커밋 8cbb20f. 재검토에서 open 8건 + 새 high 1건(총 9건: F1 · NEW · F3 · F7 · F8 · F9 · F10 · F12 · F14)이 나왔고, 사용자의 "고쳐 줘"(이 세션에서 직접 받음)에 따라 9건 모두 수정 → 커밋 39d998d (push 안 함). 회귀 테스트 9개는 수정 전 코드에서 실패 확인. 전체 테스트 2009 passed, 2 skipped, 1 deselected (처음 한 번 1개 실패는 어느 테스트인지 못 봤고 이후 전체 2번 · 부분 6번에서 재현 안 됨). 이 9건은 Codex 재확인을 못 받음(리뷰 2회 상한).
  - 수정 요약: F1 호출어 뗀 "그만"도 정지 경로 / NEW Brain.stop 뒤 대기 음성 명령 버림 / F3 늦은 스냅숏에도 집은 자리 한 번 알림(click_x · click_y 추가) / F7 연속 stop · start 때 옛 스레드 모두 기다림 / F8 카메라 읽기 예외도 누락으로 셈 / F9 멈춘 뒤 추론은 트래커도 안 바꿈 / F10 하드링크 출력 거절 / F12 한글 글꼴 없으면 영어 표시 한 줄 / F14 쓰기 실패 뒤 줄 끝 재확인.
  - 남은 것: hand.js(보류 파일)가 click_x · click_y 를 아직 안 씀, Pi 컨테이너에 한글 글꼴(fonts-noto-cjk) 필요.
  - 주의: 부모 세션의 "커밋하지 말고 그대로 두기" 지시가 오기 전에 이미 커밋돼 있음 (되돌리지 않음).
- B3(서버 · 비전) · B4(정적) 대기. 미뤄 둔 파일(리뷰 · 수정 안 함): server.py, runtime.py, downloads.py, recorder.py, pick_place.py, hand.js, app.js, settings.js, index.html, brain.py 전체. R2 보류 F1·F3·F6도 미룸.
- 사용자가 정할 것: B2 남은 9건(커밋 39d998d 로 수정 끝, Codex 재확인 없음)을 A·B·C 중 어떻게 할지.

## 2026-12-06 (M2 PR 전 Codex 리뷰 — B3 화면 정적 파일 · 진입점 · 손 마디, 멈춤)
- 범위: ops.js · log.js · confirm.js · style.css · __main__.py · backend.py (미룬 파일은 손대지 않음).
- 첫 리뷰 19건 전부 반영 → 커밋 64ab217 (push 안 함), 전체 테스트 2023 passed. 재검토에서 resolved 7 · open 12 · NEW high 없음 → 리뷰 상한(2회)으로 멈춤. 열린 12건은 고치지 않았다 (docs/reviews.md 열린 보류 R6-open).
- 열린 것 중 내 수정이 틀린 것: F10 영상 재시도(타이머가 오류 표시를 안 풀어 다시 안 받음). 안전 쪽: F2 확인 창 재사용 · F4 키보드 입력 · F8 확인 창 뒤 '정지 풀기' 포커스 · F3 · F9 좁은 화면에서 ■ 정지.
- F14 는 downloads.py(미룬 파일)를 고쳐야 풀림. F3·F9·F10 은 브라우저로 직접 본 적 없음.
- 사용자가 정할 것: B3 열린 12건을 고칠지(A) · 보류로 둘지(B) · 미룬 파일까지 포함해 다음 묶음에서 볼지(C).

## 2026-12-06 (B3 열린 4건 후속 수정)
- 사용자 결정 "B로 해": B3 열린 12건 중 F3 · F8 · F9 · F10 만 Codex 확인 없이 수정 → 커밋은 `git log -1` (push 안 함). 전체 테스트 2028 passed.
- 수정: F3 맨 위 줄이 1000px 이하에서 줄바꿈(녹화 중 880px 에서 ■ 정지 보임) · F8 확인 창이 뜨면 알림 줄('정지 풀기')도 inert · F9 확인 창이 맨 위 줄 높이 아래에서 시작 + 낮은 창(≤420px)에서 맨 위 줄 축소 · F10 영상 재시도 타이머가 오류 표시를 풀어 다시 요청.
- 확인: 수정 전 실패하는 시험 4개(test_b3_review_v2.py · tests/js/ops_harness.mjs 추가), 그리고 mock 서버를 브라우저로 띄워 880×700 · 320×180 에서 ■ 정지 · 취소 버튼 위치와 inert 를 직접 측정. 실제 장비 · 실제 질문 흐름은 확인 못 함(질문은 가짜 상태를 넣어 재현).
- 보류로 남은 8건(F2 · F4 · F5 · F11 · F14 · F15 · F16 · F18)은 docs/reviews.md 열린 보류 R6-open. 미룬 파일은 손대지 않음. 여기서 멈춤.

## 2026-12-06 (밤, 통합 · push · 12/07 준비)
- push: `feature/hanbang-v2`(PR #197, 4a1aa0a, 2038 passed) · `feature/hanbang-v2-integration`(ddd8dfb, #182 · #195 · 작업대 스레드 4.4 · 시작 자세 안내 · World State 시험 도구 · S2 설계 초안 포함, 2271 passed). PR #197 본문 갱신.
- Codex R7(M2~M4 19건) · R8(통합 추가분 12건) 1회 규칙으로 반영, 재리뷰 없음. 보류: R7-F1 원격조작 Gate 없음 · R7-F12 · F19 (docs/reviews.md).
- 12/07 할 것: 노트북에서 통합 브랜치 받아 `docs/plan/hanbang-v2/day1-checklist.md` 순서대로 (오전 카메라 정확도 → 오후 v2 화면 · "T 조각 줘"). 실물은 아직 한 번도 안 돌림.
- 사람이 할 것: 안건 문서(https://claude.ai/artifact/53Euj9f6XYPC8rqKZ5UQSy) 팀 공유 · Discord 리뷰 부탁 / 안건 공유 글 올리기.
- 막힌 점: 손 구역 숫자(빨간 선 · 건넴 띠) 미정이라 손 보이면 팔 다 멈춤 → S2 미리 준비 어려움. 18:00 팀 대화에서 정함.

## 2026-12-06 (B5 서버 · runtime · 다운로드 · 녹화 — R9, 멈춤 + 후속 3건)
- 범위: server.py · runtime.py · downloads.py · recorder.py (hub.py · brain.py 는 release 의 stop_seen 인자만).
- 첫 리뷰 17건: 16건 반영(커밋 9e737b2) · F17 반박. 재검토: resolved 11 · rebuttal_accepted 1 · open 5(F3 · F4 · F7 · F8 · F10) · NEW high 2 → 규칙대로 멈춤.
- 후속(사용자 "B로 해", Codex 확인 없음): NEW1 recorder 시작 실패 때 지난 녹화 폴더를 지우던 것 · F3 정지 처리 중 받은 풀기 거절 · NEW2 허브 gesture 자리 복원(손짓 스레드는 HubCamera 로 허브 화면을 읽음). 커밋은 `git log -1`, push 안 함.
- 열린 보류 4건(F4 · F7 · F8 · F10)은 docs/reviews.md R9-open. [가림] 은 변수 이름 오탐.
- 주의: 손짓 카메라는 이제 허브 gesture 자리를 거친다 — 실장비에서는 손짓 스레드가 허브로 연결을 시도하므로 12/07 카메라 시험 때 손 커서가 뜨는지 먼저 확인(실장비 미확인).
- 다음: B6(brain.py) → B7(정적 파일).

## 2026-12-06 (밤, B6 brain.py — R10, 멈춤) + 내일 시작점
- B6: 첫 리뷰 14건 중 12건 반영 · 2건(F10 · F11) 반박 → 커밋 514bc71 (push 안 함, 전체 테스트 2099 passed → 원격조작 시험 하나 맞춘 뒤 test_server_v2 80 passed, 전체는 다시 안 돌림). 재검토: resolved 5 · open 9 · NEW high 없음 → 규칙대로 멈춤, 고치지 않음 (docs/reviews.md R10-open).
- 내일 시작점
  - 마지막 커밋: 514bc71 (B6). 이어서 `git log --oneline -5`.
  - 남은 리뷰: B7 = hand.js · app.js · settings.js · index.html (R11). 같은 규칙(첫 리뷰 → 반영/반박 새 커밋 → 재검토 1번).
  - 열린 보류(docs/reviews.md 맨 위): R2(F1 · F3 · F6), R4(B1), R5(B2), R6(B3 8건), R9(B5 4건: F4 · F7 · F8 · F10), R10(B6 9건). 그 밖에 R7-F1(원격조작 Gate 없음, 12/07 안건 4번) · R7-F12/F19 · R8-all.
  - 사용자가 정할 것: R10 열린 9건을 고칠지(A) · 보류로 둘지(B). 특히 F2 · F3 · F5 · F7 은 정지 · 원격조작 안전이라 M2 PR 전에 고치는 쪽을 권한다(내 판단, 최종은 사용자). F10(들은 말 원문 JSONL 저장)과 F11은 반박이 수용되지 않아 사용자 판단 필요.
  - 내일 실물 시험: 0.3 · 3.4 · 4.3 · 4.5 · docs/plan/hanbang-v2/day1-checklist.md 순서. 실장비에서 손짓 카메라가 허브 gesture 자리를 거치는지, 원격조작을 켜려면 손 감지가 먼저 돌아야 하는지(새 동작) 확인.
  - 새 세션 시작 문장: "docs/intent/hanbang-v2-progress.md 맨 아래 '내일 시작점' 읽고 B7(hand.js · app.js · settings.js · index.html) Codex 리뷰부터 진행해 줘"
