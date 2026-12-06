# 리뷰 기록

## 열린 보류
- [R10-open] B6(brain.py) 재검토 open 9건(미수정, 커밋 514bc71 은 첫 리뷰 12건만 반영): F2 자동 정지 때 질문 없이 만들던 정리 제안(thinking)이 gen 검사를 통과한 뒤 정지·풀기를 가로지르면 새 stop_seq 로 옛 요청을 다시 묻음 / F3 하트비트 정지(hub.py)가 Brain.stop_t 를 안 올려 정지 전 발화가 풀기 뒤 실행될 수 있음 / F5 원격조작 켤 때 _hand_block 통과 뒤 허브 잠금 대기 중 손이 들어오면 놓침(teleop_set 이 손을 다시 안 봄) / F6 _spoken 이 단계별 물건·칸 짝이 뒤바뀐 reply(T→S1, L→S3)를 통과시키고 재검사가 object_id 를 비교 안 함 / F7 stop() 이 반환되기 전에 작업이 SUCCESS 로 끝나면 stopped 표시가 없어 OK 로 기록 / F8 벽시계가 되돌아가도 나이가 양수면 낡은 손 감지가 다시 신선(단조 시계 필요) / F10(반박 미수용) 들은 말 원문이 JSONL 에 남아 AGENTS.md 로그 규칙과 충돌한다는 지적 / F11(반박 미수용) 계획 스레드 수 제한 시험 없음, 추론은 인프로세스라 직렬 서버 가정이 틀림 / F13 확인 직전 world_state 가 valid=False 인 경우는 안 막음 | 다시 볼 조건: brain.py 를 다시 고칠 때 또는 M2 PR 전
- [R9-open] B5 재검토 open 중 Codex 확인 없이 고친 3건(사용자 "B로 해": NEW1 · F3 · NEW2)은 닫음(후속 커밋). 남은 미수정 보류 4건: F4 이미 시작해 brain 잠금을 기다리던 record_start 가 3초 대기 뒤 녹화기를 닫은 다음 녹화를 켬 / F7 마감 meta 첫 쓰기만 성공하고 둘째(complete 확정) 쓰기가 실패하면 complete=true 로 반환 / F8 시작 probe 가 64x48 이라 실제 해상도에서만 안 열리는 코덱은 못 거름 / F10 녹화 시작 전부터 멈춘 카메라의 옛 화면이 시작 유예 중 기록됨 | 다시 볼 조건: recorder.py · server.py 를 다시 고칠 때 또는 M2 PR 전
- [R6-open] B3 재검토 open 12건 중 F3 · F8 · F9 · F10 은 Codex 확인 없이 고침(사용자 "B로 해"). 남은 8건은 미수정 보류: F2 번호·글이 같고 마감만 다른 질문에 옛 확인 창 재사용 / F4 키보드(Space) 입력과 녹화 토글은 뒤집힌 상태 방지 안 됨(녹화 토글은 app.js 쪽) / F5 -1~2 밖 손끝은 여전히 같은 점으로 잘림 / F11 진행 줄 30줄이면 미실행 단계가 done / F14 downloads.py 필요(보류 파일) / F15 오래된 마지막 온도 표본을 '지금' 으로 표시 / F16 기본 경로와 같은 문자열을 명시하면 검사 건너뜀 / F18 30줄 뒤 같은 줄 추가는 갱신 누락 | 다시 볼 조건: static · __main__.py · backend.py 를 다시 고칠 때 또는 M2 PR 전
- [R5-open] B2 재검토 open 8건 + NEW high 1건은 커밋(재검토 후 수정)으로 고치고 회귀 테스트를 만들었으나 Codex 재확인을 받지 못했다 (리뷰 2회 상한). 남은 것: F12 는 Pi 컨테이너에 한글 글꼴(fonts-noto-cjk) 설치가 필요(없으면 영어 한 줄 표시), F3 은 hand.js(보류 파일)가 click_x/click_y 를 쓰도록 나중에 고쳐야 완전함 | 다시 볼 조건: voice_loop.py · gesture_loop.py · render.py 를 다시 고칠 때 또는 M2 PR 전
- [R4-F1·F3·F4] B1 재검토(2회차)에서 open 이던 음성 정지(긴 조각 · 호출어) · Pico 재연결 이전 값 · 종료 대기 한도 넘긴 포트를 고치고 회귀 테스트를 만들었으나 Codex 재확인을 받지 못했다 (리뷰 2회 상한) | 다시 볼 조건: voice_loop.py · pico.py 를 다시 고칠 때 또는 M2 PR 전
- [R2-F1·F3·F6] 3회차에서 open 이던 좁은 경쟁 조건을 고친 것은 Codex 재확인을 받지 못했다 (리뷰 3회 상한). F6 은 Codex 가 짚은 정확한 끼어들기 순서를 테스트로 만들 수 없어 설계 근거(정지 시작·끝 횟수)로만 닫음 | 다시 볼 조건: M1 PR 올리기 전 또는 hub.py · brain.py 를 다시 고칠 때
- [R1-N2] status-update 스킬이 Issue 본문·댓글을 읽도록 고친 것은 Codex 재확인을 받지 못했다 (리뷰 3회 상한) | 다시 볼 조건: 이 스킬을 다시 고칠 때 또는 첫 실제 현황 갱신 뒤
- [R7-F1] 원격조작을 켜면 팔로워가 Gate 없이 리더 자세로 바로 튐 | 다시 볼 조건: 12/07 팀 대화 안건 4번 결정 뒤
- [R7-F12 · F19] 손짓 카메라를 두 번 엶 / 겹쳐 그리기가 front 보정값을 씀 (미수정) | 다시 볼 조건: gesture_loop.py · overlay.py 를 다시 고칠 때 또는 PR #197 Ready 전
- [R8-all] R8 지적 12건은 1회 규칙으로 Codex 재확인 없이 고침, 실장비 미확인 | 다시 볼 조건: 12/07 실물 시험 뒤

## 2026-12-06 R10 한방 v2 B6 두뇌 brain.py (crv --depth high --prompt-file, 재검토 1번)
- Claude 첫 판단: 14건 모두 mock 으로 재현. 첫 리뷰 [가림] 0건. 재검토 출력의 [가림] 1건은 코드 덤프 속 한국어 낱말 "가림"(겹침 · 가림) 오탐, 비밀값 아님.
- 첫 리뷰 14건: 반영 12건(F1~F9 · F12~F14, 커밋 514bc71), 반박 2건(F10 들음 줄은 화면 자막 설계 · F11 입력 속도와 gen 으로 충분). 새 시험 tests/test_b6_review_v2.py 13개는 수정 전 모두 실패 확인. 기존 시험 2개를 새 동작에 맞춤(test_brain_v2 reply 가 단계와 일치 · test_server_v2 원격조작 전 eyes 로 손 감지).
- 재검토: resolved 5(F1 · F4 · F9 · F12 · F14) · open 9(F2 · F3 · F5 · F6 · F7 · F8 · F10 · F11 · F13) · NEW high 없음 → 규칙대로 멈춤, 고치지 않음 (R10-open).
- [R10-F2] 자동 정지 뒤 정리 제안 재질문 | high | 반영 | open (질문이 열리기 전 thinking 은 정지에서 안 지워짐)
- [R10-F3] 정지 전 발화 | high | 반영(stop_t) | open (하트비트 정지는 stop_t 를 안 올림)
- [R10-F5] 원격조작 손 감지 | high | 반영 | open (켜는 순간 재검사 없음)
- [R10-F6] 확인 문장 | high | 반영 | open (짝 뒤바뀜 · object_id 비교)
- [R10-F7] 정지된 실행의 성공 기록 | high | 반영 | open (stop() 반환 전에 끝난 작업)
- [R10-F8] 시계 거꾸로 | medium | 반영 | open (양수 나이 경우)
- [R10-F10] 원문 저장 | medium | 반박 | open (rebuttal 미수용)
- [R10-F11] 계획 스레드 | medium | 반박 | open (rebuttal 미수용)
- [R10-F13] world_state valid | medium | 반영 | open (valid=False 미검사)
- [R10-F1 · F4 · F9 · F12 · F14] resolved.

## 2026-12-06 R9 한방 v2 B5 서버 · runtime · 다운로드 · 녹화 (crv --depth high --prompt-file, 재검토 1번)
- Claude 첫 판단: 17건 모두 코드로 재현 가능. [가림] 은 변수 이름(secret · token)의 오탐 3건 (결과 본문 아님).
- 첫 리뷰 17건, 이미 R7 로 반영된 것과 겹친 것 없음. 반영 16건(F1~F16, 커밋 9e737b2), 반박 1건(F17 MJPEG 폴링: 연결 중 대기는 의도, 구독 해제 시 Starlette 가 제너레이터 취소).
- [R9-F1] 풀기가 정지와 일꾼 공유 | high | 답: 반영(release_pool) | Codex: resolved
- [R9-F2] /api/log 이벤트 루프 막음 | high | 반영 | resolved
- [R9-F3] 정지 전 접수한 풀기가 늦게 실행 | high | 반영(stop_seen) | open: 정지 처리 중 접수분은 못 거름
- [R9-F4] 끄기 뒤 녹화 시작 | high | 반영 | open: 이미 시작해 brain 잠금 대기 중인 요청
- [R9-F5] 손짓 카메라 이중 열기 | high | 반영(허브 gesture none) | resolved (단 NEW2 부작용)
- [R9-F6] 화면 · 시각 짝 어긋남 | high | 반영 | resolved
- [R9-F7] meta.json 원자 쓰기 | high | 반영 | open: 마감 둘째 쓰기 실패
- [R9-F8] VideoWriter 시작 확인 | high | 반영(probe) | open: 실제 해상도 아님
- [R9-F9] 실제 MP4 프레임 확인 | high | 반영(CAP_PROP_FRAME_COUNT) | resolved
- [R9-F10] 멈춘 카메라 프레임 · 사진 | medium | 반영 | open: 시작 유예 중
- [R9-F11~F14] downloads 하드닝 4건 | medium | 반영 | resolved
- [R9-F15·F16] dumps 실패 · 끊긴 연결 beat | medium | 반영 | resolved
- [R9-F17] MJPEG 폴링 | medium | 반박 | rebuttal_accepted
- 재검토 결과: resolved 11 / rebuttal_accepted 1 / open 5 / NEW high 2. 규칙에 따라 B5 중단 — 추가 crv 없음.
- 후속(사용자 "B로 해", Codex 확인 없음): NEW1 _abort_start 가 이번에 만든 폴더만 지움 / F3 접수 시점에 정지 처리 중(stop_seq != stop_done_seq)이면 풀기 거절 / NEW2 허브 gesture 자리 복원 + 손짓 스레드는 HubCamera 로 그 자리 화면을 읽음(직접 열지 않아 이중 열기 없음, 미리보기 유지). 회귀 테스트 수정 전 실패 확인. F4 · F7 · F8 · F10 은 열린 보류.
- 검증: 새 회귀 테스트 17개(tests/test_b5_review_v2.py) 수정 전 실패 확인(F2 는 측정 위치를 고친 뒤 실패 확인), 전체 2082 passed · 3 skipped · 1 deselected.

## 2026-12-06 R8 한방 v2 통합 브랜치 추가분 (crv --depth high --prompt-file, 재검토 없음 · 사용자 "1회만")
- 범위: `git diff b02d7ee 150138a`(#182 · #195 뒤에 더한 것: 작업대 스레드 WBS 4.4 · 팔 시작 자세 안내 · spikes/check_world_state.py) + 61e6f7c(기록 탭 깨진 녹화 표시). #182 · #195 · S2 설계 문서는 제외(팀 리뷰).
- Claude 첫 판단: 따로 적지 않음 (세션 보고에서 작업 중 World State None 문제를 먼저 짚음 → Codex F1 과 같음).
- 지적 12건(high 6 · medium 6), 전부 반영. 지적마다 수정 전 실패하는 테스트 확인 후 고침. 세 하위 세션이 나눠 고침, 통합 브랜치 ddd8dfb 전체 2271 passed · ruff 통과.
  - [R8-F1] 놓은 뒤 확인(observe) 동안 hub.busy() 라 World State None → HOLD | 버그 | medium | 발견: 둘 다 | 반영 b350bc3
  - [R8-F2] 원격조작 중 찍은 프레임이 끈 뒤 valid=True | 버그 · 안전 | high | Codex만 | 반영 b350bc3
  - [R8-F3] 시간 초과로 버린 프레임이 SlotFilter 3프레임 규칙에 남음 | 버그 · 안전 | high | Codex만 | 반영 b350bc3
  - [R8-F4] 위 카메라가 끊겨도 캐시가 신선하면 이전 결과 | 버그 · 안전 | high | Codex만 | 반영 b350bc3
  - [R8-F5] Gate 통과 뒤 작업 시작까지 기다리는 사이 오래된 World State 를 첫 Skill 이 받음 | 버그 · 안전 | high | Codex만 | 반영 b350bc3
  - [R8-F6] 추론 5초 초과 시 정지 → 재시작으로 스레드 2개 | 버그 | medium | Codex만 | 반영 b350bc3
  - [R8-F7] 가르친 자세 hand_over 에서 StartOutsideArea 가 ValueError 로 합쳐져 안내 없음 | 버그 | medium | Codex만 | 반영 51bdd90
  - [R8-F8] 경로 중간만 범위 밖인데 시작 자세 안내 | 버그 | medium | Codex만 | 반영 51bdd90
  - [R8-F9] 같은 사진 · 멈춘 HP60C 화면을 여러 프레임으로 셈 | 버그 · 기록 정확성 | high | Codex만 | 반영 612a8dd
  - [R8-F10] valid=False 일 때 미확정 칸을 정답과 비교 | 버그 · 기록 정확성 | high | Codex만 | 반영 612a8dd
  - [R8-F11] 카메라 모드에서 --depth 무시 | 버그 | medium | Codex만 | 반영 612a8dd
  - [R8-F12] --truth 실패를 '--truth 없이 실행' 으로 기록 · 종료 코드 0 | 버그 | medium | Codex만 | 반영 612a8dd
- 받지 않은 새 지적: 없음. [가림] 없음.

## 2026-12-06 R7 한방 v2 M2~M4 화면 · 서버 · 녹화 · 음성 (crv --prompt-file, 재검토 없음 · 사용자 "1회만")
- 범위: feature/hanbang-v2 의 origin/main 대비 diff 중 리뷰 안 받은 파일(server.py · runtime.py · downloads.py · static · recorder.py · voice · gesture · pico · mock 등). 이미 리뷰 받은 hub · brain · eyes_loop · robot · camera 제외.
- 지적 19건. 처리:
  - 화면 · 서버 F2~F5 · F7~F10 · F20 → 하위 세션이 반영 (cef1ee2, feature/hanbang-v2 에 합침)
  - 녹화기 F13~F18 → 팀 계정 argus 실행 20261206-1646-3005d2 로 반영(17ef65a). Codex 검수는 2번 다시 해도 '테스트 증거 없음' 1건으로 불통과 → Claude 가 최신 main 과 합친 사본에서 전체 pytest(2019 passed) 확인 후 합침. F14 화면 쪽(깨진 녹화 표시)은 범위 밖이라 Claude 가 61e6f7c 로 반영.
  - 음성 F6 · F11 → 다른 세션(한방 v2 빌드)에 넘김 (R5 와 겹침)
  - F1 · F12 · F19 → 미수정 보류 (위 열린 보류)
- 받지 않은 새 지적: 없음.

## 2026-12-06 R6 한방 v2 B3 화면 정적 파일 · 진입점 · 손 마디 (crv --depth high --prompt-file, 재검토 1번)
- 범위: static/ops.js · log.js · confirm.js · style.css, app/ui/v2/__main__.py, app/vision/backend.py (+ 관련 테스트). 미룬 파일(server.py · runtime.py · downloads.py · recorder.py · brain.py · pick_place.py · hand.js · app.js · settings.js · index.html)은 리뷰 · 수정 안 함.
- 첫 리뷰 19건(F1~F19, 대부분 high) 전부 반영 (커밋 64ab217, 전체 테스트 2023 passed). 회귀 테스트 tests/test_b3_review_v2.py 는 수정 전 코드에서 실패 확인. 그중 confirm.js 는 node 가짜 화면(tests/js/confirm_harness.mjs)으로 실제 동작을 시험했고 나머지 JS 는 문자열 확인(약함).
- 재검토: resolved F1·F6·F7·F12·F13·F17·F19 (7건) / open 12건 (위 열린 보류 R6-open) / NEW high 없음. [가림] 없음.
- 내 수정 결함으로 확인된 것: F10(재시도 타이머가 v.err 를 안 풀어 영상 재시도가 안 됨). 나머지는 수정이 모자란 경우(F4 키보드 · F5 범위 · F11 30줄 · F15 오래된 표본 · F16 기본 경로 · F18 중복 줄)이거나 CSS 범위(F3 · F9), 질문 식별 한계(F2), 확인 창 뒤 정지 풀기 버튼(F8).
- 리뷰 상한(2회)에 도달해 B3 는 여기서 중단. 이후 사용자 결정("B로 해")으로 F3·F8·F9·F10 만 커밋 후속 수정(Codex 재확인 없음): 수정 전 실패하는 시험 4개 + mock 서버 · 브라우저로 880px(녹화 칩 켠 상태)와 320×180 에서 ■ 정지 · 취소 버튼이 화면 안에 있고 뒤 화면 · 알림 줄이 inert 임을 확인.

## 2026-12-06 R5 한방 v2 B2 core · 비전 (crv --depth high --prompt-file, 재검토 1번)
- Claude 첫 판단: 파일 단위로 읽고 위험한 곳(음성 정지·손짓 클릭)을 먼저 봄. 첫 리뷰 지적은 16건(F1~F16)이었고 Claude 첫 판단과 겹침 정도는 따로 세지 않음.
- 첫 리뷰 16건 전부 반영 (커밋 8cbb20f, 전체 테스트 2000 passed). 수정 전 코드에서 회귀 테스트 실패 확인.
- 재검토 결과: resolved F2·F4·F5·F6·F11·F13·F15·F16 (8건) / open F1·F3·F7·F8·F9·F10·F12·F14 (8건) / NEW high 1건 (화면 정지 때 음성 대기열 안 비움).
  - [R5-F1] "그만" 이 호출어·명령 창을 거치면 일반 대기열로 감 | 종류: 버그 | 심각도: high | 발견: Codex만 | 답: 반영했으나 정지 판정이 모자람 | Codex: open | 근거: voice_loop.py _deliver 는 vi.stop 만 즉시 전달
  - [R5-NEW] 화면 Brain.stop() 은 음성 대기열을 비우지 않아 정지 뒤 옛 명령이 실행됨 | 심각도: high | 발견: Codex만 | 상태: 미수정
  - [R5-F3] 스냅숏이 0.15초 넘게 늦으면 새 누름에 이동한 좌표 | high | open (유효 시간을 번호와 함께 보내거나 click_x/click_y 로 번호에 묶는 설계가 필요, hand.js 는 보류 파일)
  - [R5-F7/F8/F9/F10/F12/F14] 연속 재시작 스레드 추적 · 읽기 예외 누락 세기 · 늦은 추론의 tracker 갱신 · 하드링크 출력 · Pi 한글 글꼴(requirements/컨테이너에 없음) · 부분 쓰기 뒤 줄 끝 재확인 | high(F12 는 환경) | open
- 리뷰 상한(2회)에 도달해 B2 는 여기서 중단하고 부모 세션에 보고. 받지 않은 새 지적: 없음(NEW 1건은 위에 기록).

## 2026-12-06 R4 한방 v2 B1 하드웨어 · 설정 (crv --depth high --prompt-file, 재검토 1번)
- 범위: app/core/config_v2.py, app/hw/mock_arm.py · mock_camera.py · pico.py · speaker.py 와 테스트. 고치면서 voice.py · voice_loop.py 도 고침 (R4-F1)
- Claude 첫 판단: 이 묶음은 첫 판단을 따로 적지 않았다 (Codex 결과를 받은 뒤 지적을 하나씩 재현)
- [R4-F1] 말하는 동안 겹친 음성 정지 요청이 버려짐 (재검토: 긴 조각 · 호출어 붙은 "멈춰"는 여전히 누락) | 종류: 버그 | 심각도: high | 발견: Codex만 | 답: 반영 → open → 재반영(5초까지, 호출어 허용). 긴 조각은 말 전체가 정지 말과 같아야 해서 인식 비용 한도로 5초만 본다 | Codex: open(2회차) → 재확인 못 함 | 근거: test_stop_word_spoken_over_the_robots_own_voice_still_stops, test_stop_over_the_robots_voice_works_for_long_pieces_and_with_the_wake_word
- [R4-F2] Pico 읽기 스레드가 죽어도 마지막 RUN 을 내보냄 | 버그 | high | Codex만 | 반영 | Codex: resolved | test_dead_reader_is_reported_as_unknown_and_restarted
- [R4-F3] 끊긴 Pico 의 이전 STOP 을 현재처럼 내보냄 (재검토: 다시 붙은 직후에도) | 버그 | medium | Codex만 | 반영 → open → 재반영(응답이 새로 올 때까지 가림) | Codex: open(2회차) → 재확인 못 함 | test_disconnected_pico_does_not_report_its_last_run_or_stop, test_previous_state_is_hidden_after_reconnect_until_a_new_reply_arrives
- [R4-F4] Pico 종료와 포트 열기 경쟁 (재검토: 대기 한도를 넘기면 포트가 안 닫힘) | 버그 | medium | Codex만 | 반영 → open → 재반영(끝날 때까지 기다렸다 닫는 스레드) | Codex: open(2회차) → 재확인 못 함 | test_close_during_a_slow_port_open_still_releases_the_late_port, test_port_opened_after_the_join_budget_is_still_closed
- [R4-F5·F6·F7] mock 팔: 정지 뒤 관절값 변경 · 원격조작 6° 상한 없음 · 시작 자세 읽기 실패 무시 | 버그 | F5·F6 high, F7 medium | Codex만 | 반영 | Codex: resolved | tests/test_mock_hw_v2.py R4 테스트 3개
- [R4-F8~F14] 설정 검증: 손 감지 주기 대 신선한 시간 · 손짓 카메라 타입 · 호출어 원소 타입 · 정수에 소수 · 중복 YAML 키 · 작업대 · 빈 Pico 포트 | 버그 | F8~F10 high, 나머지 medium | Codex만 | 반영 | Codex: resolved | tests/test_config_v2.py test_r4_*
- [R4-F15] speaker.say 가 NUL 글자에서 예외 | 버그 | medium | Codex만 | 반영 | Codex: resolved | test_text_that_cannot_go_into_the_environment_is_a_failed_say_not_an_exception
- [R4-N1] (다른 세션 메인 리뷰가 알려 준 음성 지적) 호출어 없는 "그만" 이 두뇌에 안 넘어감 | 버그 | high | 다른 세션 | 반영(두뇌 정지 규칙, 낱말 2개까지) | Codex: 확인 안 함 | test_short_stop_word_the_brain_reads_as_stop_works_without_the_wake_word
- [R4-N2] (같은 출처) stop() 뒤에 끝난 인식 결과가 두뇌를 부름 | 버그 | high | 다른 세션 | 반영(멈춘 귀의 결과는 버림) | Codex: 확인 안 함 | test_recognition_finishing_after_stop_does_not_reach_the_brain
- 막는 지적 수: 1회차 15 → 2회차 3 (F1 high · F3 · F4 는 재반영 뒤 Codex 재확인 못 함)
- 받지 않은 새 지적: 없음. [가림] 없음
- 테스트: 회귀 테스트는 고치기 전 코드에서 실패하는 것을 확인함. 전체 1983 passed, 1 skipped, 1 deselected (Windows 전용 기존 실패)
- 확인하지 못한 것: 실제 Pico · 시리얼 · 스피커 · 마이크 (mock 만). 원본 firmware/pico_estop/tools/pico_link.py 의 읽기 스레드가 줄 해석 예외로 죽는 것은 원본(#13 담당)이라 고치지 않음

## 2026-12-06 R3 한방 v2 4.8 위 카메라 손 감지 스레드 (crv --depth high --commit c15fb85, 재검토 2번)
- 범위: app/core/eyes_loop.py, app/hw/hub.py · camera.py 와 tests/test_eyes_loop_v2.py (커밋 c15fb85, 수정 0e83f02 · 937cb7c)
- Claude 첫 판단: 같은 화면 건너뜀(통과), 추론이 0.5초 주기보다 느리면 멈춤(안전한 쪽이라 받아들임), 구역 없이 손이 보이면 멈춤(v1과 같음). Codex가 찾은 아래 두 가지는 첫 판단에 없었다
- [R3-F1] 멈춘 HP60C bridge 의 마지막 프레임이 계속 읽히는데 일꾼이 읽을 때마다 시각을 새로 찍어 신선한 화면으로 보임 (재검토에서 재연결 직후에도 같은 문제) | 종류: 버그 | 심각도: high | 발견: Codex만 | 답: 반영(frame_seq 가 바뀔 때만 시각 갱신, 연결 때 있던 순번 initial_seq 도 새 프레임으로 안 침) | Codex: open(2회차) → resolved | 근거: test_frozen_camera_source_does_not_refresh_the_frame_time, test_hp60c_reader_exposes_the_bridge_write_sequence, test_frame_present_at_connect_time_is_not_a_new_frame, test_hp60c_open_remembers_the_sequence_present_at_connect
- [R3-F2] 추론이 늦게 끝나면 알린 시각이 손 감지 시각이 되어 낡은 결과가 신선함을 늘림 | 종류: 버그 | 심각도: high | 발견: Codex만 | 답: 반영(추론 뒤 화면 나이 재확인, 두뇌 hand_at 은 화면 시각) | Codex: resolved | 근거: test_slow_inference_result_is_dropped_when_the_picture_is_stale_by_then, test_brain_records_the_picture_time_not_the_report_time
- [R3-N1] 늦게 끝난 추론이 손을 찾았는데 버려져 원격조작 정지 누락 | 종류: 버그 | 심각도: high | 발견: Codex만(2회차, F2 수정이 만든 문제) | 답: 반영(손이 보였다는 결과는 늦어도 알림, 손 없음 결과만 버림) | Codex: resolved | 근거: test_late_result_with_a_hand_still_stops_the_arms, test_late_result_without_a_hand_is_still_dropped
- 막는 지적 수: 1회차 2 → 2회차 2 (F1 open + 새 1) → 3회차 0
- 받지 않은 새 지적: 없음. [가림] 없음
- 테스트: 회귀 테스트는 고치기 전 코드에서 실패하는 것을 확인함. 전체 1952 passed, 1 skipped, 1 deselected (Windows 전용 기존 실패 test_hp60c_without_bridge_is_status_not_crash)
- 확인하지 못한 것: 실제 HP60C bridge · 카메라 · MediaPipe 와의 동작(mock 만). 추론이 0.5초 주기보다 느리면 작업이 멈춤(안전한 쪽). 구역 없이 아무 손이나 보이면 멈춤

## 2026-12-06 R2 한방 v2 M1 코드 (crv --depth high --base origin/main, 재검토 2번)
- 범위: app/hw/hub.py, app/core/app_control.py, app/core/brain.py 와 테스트 (커밋 0a0dbbd · 00afa4b · 31d2ac2). 수정 중 app/hw/robot.py · mock_arm.py 도 고침
- Claude 첫 판단: 앱 조작이 귀 스레드를 막음(F11), 정지 부른 말이 기록에 없음(F12)
- [R2-F1] 정지 명령 실패를 숨기고 "멈췄어요" 안내 (직접 정지 → 2회차 화면 소식 끊김 → 3회차 대기 한도 초과·tick 전 풀기) | 종류: 버그 | 심각도: high | 발견: Codex만 | 답: 반영(stop()->bool, hub.stop_failed, 소식 끊김 정지 결과를 작업에 붙임·끝날 때까지 done 보류, 한도 초과는 확인 못 함 안내) | Codex: open(3회차) → 이후 반영, 미확인 | 근거: test_stop_reports_failed_follower, test_lost_job_is_not_done_before_its_stop_finishes, test_lost_stop_failure_survives_release_before_tick, test_lost_stop_without_result_is_not_reported_as_stopped
- [R2-F2] "그만" 같은 공통 정지 말을 정지로 안 받음 | 종류: 버그 | 심각도: high | 발견: Codex만 | 답: 반영(_is_stop) | Codex: resolved | 근거: test_geuman_stops_but_record_geuman_does_not
- [R2-F3] 손이 보이는데 작업 시작 (마지막 손 감지 → 2회차 World State 재조회 중 → 3회차 guard 와 작업 등록 사이) | 종류: 버그 | 심각도: high | 발견: Codex만 | 답: 반영(작업을 먼저 '작업 중'으로 올린 뒤 hub 잠금 안 guard 로 손 다시 확인) | Codex: open(3회차) → 이후 반영, 미확인 | 근거: test_no_start_while_last_hand_reading_shows_a_hand, test_hand_seen_while_world_state_is_refetched_blocks_start, test_hand_seen_while_arms_are_picked_stops_the_job
- [R2-F4] 원격조작 중인 팔은 손이 보여도 안 세움 | 종류: 버그 | 심각도: high | 발견: Codex만 | 답: 반영 | Codex: resolved | 근거: test_hand_stops_teleoperated_follower
- [R2-F5] 작업 확인과 토크 쓰기 사이 틈 | 종류: 버그 | 심각도: high | 발견: Codex만 | 답: 반영 | Codex: resolved | 근거: test_torque_write_happens_inside_the_lock
- [R2-F6] 정지 중 요청한 풀기가 정지를 덮음 | 종류: 버그 | 심각도: high | 발견: Codex만 | 답: 반영(estop_lock → stop_seq → 정지 시작·끝 횟수) | Codex: open(3회차) → 이후 반영, 미확인 | 근거: test_release_refused_while_stop_is_being_sent, test_release_requested_before_a_stop_does_not_undo_it, test_release_refused_whenever_a_stop_is_unfinished
- [R2-F7] 정지 뒤에 원격조작이 켜진 채 남음 | 종류: 버그 | 심각도: high | 발견: Codex만 | 답: 반영 | Codex: resolved | 근거: test_teleop_enable_cannot_survive_a_stop
- [R2-F8] 화면 확인이 다른 질문을 승인 | 종류: 버그 | 심각도: high | 발견: Codex만 | 답: 반영(qid 일치) | Codex: resolved | 근거: test_screen_confirm_must_match_shown_question
- [R2-F9] 정리 제안이 Gate 를 못 지남 (조각 인스턴스 ID) | 종류: 버그 | 심각도: medium | 발견: Codex만 | 답: 반영 | Codex: resolved | 근거: test_layout_offer_passes_gate_with_piece_instance_ids
- [R2-F10] 실행 중 World State 를 다시 안 읽음 | 종류: 버그 | 심각도: medium | 발견: Codex만 | 답: 반영(observe=world_state) | Codex: resolved | 근거: test_default_run_steps_reads_fresh_world_state
- [R2-F11] 느린 앱 조작이 귀 스레드를 막아 음성 정지가 늦음 | 종류: 설계 | 심각도: medium | 발견: Claude만 | 답: 반박(v2 에 아직 마이크 스레드 없음, 3.3 에서 처리) | Codex: rebuttal_accepted | 근거: WBS 3.3
- [R2-F12] 정지를 부른 말이 중요 사건 기록에 없음 | 종류: 버그 | 심각도: low | 발견: Claude만 | 답: 반영 | Codex: resolved | 근거: test_stop_event_keeps_the_heard_words
- 막는 지적 수: 1회차 9 → 2회차 4 → 3회차 3 (3회 상한으로 멈춤)
- 받지 않은 새 지적: 없음. [가림] 없음
- 테스트: 회귀 테스트는 고치기 전 코드에서 실패하는 것을 확인함. 전체 결과는 커밋 메시지 참고

## 2026-12-02 R1 문서 3층 개편 (crv --depth high --uncommitted, 재검토 2번)
- Claude 첫 판단: 기록 폴더 규칙과 results-m1 채우기 충돌(C1), D-01 모드 표가 옛 내용(C2), README 문서 지도 굵은 글씨(C3), workflow.md 회고가 안내 폴더에 있음(C4)
- [R1-F1] 현황 스킬이 병합 시각 기준이라 모은 뒤 병합 전 변경을 놓침, fetch가 기준 시각 기록보다 먼저 | 종류: 버그 | 심각도: medium | 발견: Codex만 | 답: 반영(모은 시각 줄, fetch 전에 시각 기록) | Codex: resolved | 근거: SKILL.md 0장·3장
- [R1-F2] 스킬이 자동으로 불리면 push 허락으로 봄 | 종류: 설계 | 심각도: medium | 발견: Codex만 | 답: 반영(4장에서 명시 허락) | Codex: resolved | 근거: SKILL.md 4장
- [R1-F3] 제목에 "현황"이 든 다른 PR을 재사용할 수 있음 | 종류: 버그 | 심각도: medium | 발견: Codex만 | 답: 반영(docs/status- 브랜치 + status.md 하나만 바꾼 PR) | Codex: resolved | 근거: SKILL.md 0장
- [R1-F4] gh list 기본 30개·100개 제한으로 잘림 | 종류: 버그 | 심각도: medium | 발견: Codex만 | 답: 반영(--limit, 잘리면 나눠 모으거나 멈춤) | Codex: resolved | 근거: SKILL.md 0장·2장
- [R1-F5] 현황의 음성 줄이 M2 버튼 듣기와 M3 "Thursday" 구분 없음 | 종류: 설계 | 심각도: medium | 발견: Codex만 | 답: 반영 | Codex: resolved | 근거: docs/status.md, docs/interfaces.md 음성 입력
- [R1-F6] 현황 PR 본문에 DoD 체크리스트 없음 | 종류: 설계 | 심각도: low | 발견: Codex만 | 답: 반영(PR 템플릿 복사) | Codex: resolved | 근거: SKILL.md 5장
- [R1-F7] 화면에서 받는 실험 기록 초안에 에러 원문 부록 칸 없음 | 종류: 설계 | 심각도: low | 발견: Codex만 | 답: 반영 | Codex: resolved | 근거: app/ui/records.py, tests/test_records.py (4 passed)
- [R1-F8] decisions-log.md 빈 줄 때문에 표가 끊김 | 종류: 스타일 | 심각도: low | 발견: Codex만 | 답: 반영 | Codex: resolved | 근거: docs/records/decisions-log.md
- [R1-F9] "기록은 다시 고치지 않는다"와 results-m1 채우기 충돌 | 종류: 설계 | 심각도: medium | 발견: Claude만 | 답: 반영(예외 명시) | Codex: resolved | 근거: AGENTS.md 문서를 쓸 때
- [R1-F10] D-01 모드 표가 확정된 D-18 11번과 다름 | 종류: 설계 | 심각도: low | 발견: Claude만 | 답: 처음엔 반박(팀 확인 필요) → Codex가 D-18은 이미 확정이라 open → 반영 | Codex: resolved | 근거: docs/plan/decisions.md D-01, docs/interfaces.md 확인 · 자동 모드
- [R1-F11] README 문서 지도 굵은 글씨가 쓰기 규칙과 어긋남 | 종류: 스타일 | 심각도: low | 발견: Claude만 | 답: 반영 | Codex: resolved | 근거: README.md
- [R1-F12] workflow.md가 회고 결과를 안내 문서에 쌓게 함 | 종류: 설계 | 심각도: low | 발견: Claude만 | 답: 처음엔 반박(범위 밖) → Codex open → 반영(docs/records/retros.md) | Codex: resolved | 근거: docs/guide/workflow.md 7장
- [R1-N1] 현황에 진행 중이 빠져 완료 기준 미달 | 종류: 목표 미달 | 심각도: high | 발견: Codex만(2회차) | 답: 반영(열린 PR로 진행 중 채움, 보드는 안 읽음) | Codex: resolved | 근거: SKILL.md 2장·3장, docs/status.md
- [R1-N2] 현황 스킬이 Issue 본문·댓글을 읽지 않아 결정·막힘을 놓침 | 종류: 버그 | 심각도: high | 발견: Codex만(3회차) | 답: 반영 | Codex: 미확인(3회 상한) | 근거: SKILL.md 2장 Issue 줄
- 받지 않은 새 지적: 없음
- 테스트: pytest 605 passed, 1 failed(test_camera.py, 수정 전 main에서도 같은 실패. Windows 전용 HP60C bridge를 Mac에서 돌려서), ruff check 통과, 깨진 링크 0
