# 진행 메모 (개인, 커밋 안 함)

## 2026-12-11 마감 — 손바닥 화면 · 건넬 보정 · 움직임 기록 (집에서 이어 하기)
- **집에서 받기**: `git fetch origin && git switch -c wip/1211-home origin/wip/1211-home` (병합 금지 백업 = 아래 전부 + #234 E4·E6·I8 + `b90d6db` + 실험 기록 3개 + 이 메모 · `docs/reviews.md`). 받기 안내 페이지는 다른 세션(11-30)이 하나로 만듦.
- **올린 것**: `feature/38-palm-handover` `91eab26` (휘성 님 작업용, PR 없음, 기준 `origin/feature/scenario-variables` 5457a27). 손바닥 화면(손 하나에 윤곽 하나 · 측면 포함 · 손 색 = 두뇌 구역), 건넬 위치 보정 `palm_offset_mm` (-15, 69) · (15, 69), 건넴 띠 D-20 **y 110~230** (팀 합의, decisions · interfaces · log · 시험), `path_y_mm` [130, 270], 팔 움직임 기록 `logs/hanbang2/motion-날짜.jsonl`, brain.eyes 손 시각 순서, 도구 `spikes/hand_probe.py` · `mark_joints.py`(y 로 토크 끄기).
- **Codex R7** (`docs/reviews.md`): 막는 지적 없음. 마지막 재검토 뒤 고친 3건은 Codex 재검토 안 받음 → main PR 전에 리뷰.
- **결정 대기 · 남은 일**
  1. `hand_z_mm` 는 **130 유지** (재석 님은 70 원함). 빈 집게 실측 60~90 이지만 쥔 조각이 아래로 나오고 손 높이를 모름 → 실물 저속 시험이나 깊이로 손 높이 재기 뒤 낮추기.
  2. 휘성 님 담당: `robot.py` move_joints 명령 몰림 (CPU 밀리면 걸음을 몰아 보내 팔 튐, 12/11 Z 집기 팔꿈치 부하 89%) · 손바닥 모델 주기 줄이기 (`runtime` palm_loop 가 새 화면마다 CPU). `feature/38-palm-handover` 위에서. 같은 함수에 움직임 기록이 들어가 있음.
  3. 실물: 보정 넣은 손 위 건네기 저속 (팔 1 · 2, 바깥 · 가운데) — 아직 안 함. 화면은 확인함 (+ 가 초록 안이면 팔이 옴).
  4. 합칠 때 충돌: 11-30 세션의 `merge/main-into-scenario-1211` 과 `zones.yaml` · decisions · interfaces · `test_hand_zone` · `test_brain_v2` · `brain.py` 가 겹침. 띠는 110~230 이 최신.
  5. 기록 초안 확인: `docs/records/experiments/2026-12-10_38_palm-handover.md` 12/11 절 (12자리 숫자표).
- **git 밖 (노트북에만)**: `models/hand3/` (구글 드라이브 hand_detection > 손3클래스_학습결과_hand3_v2), `logs/hand_probe/*.csv` · `logs/joint_marks/2026-12-11.jsonl` (숫자는 실험 기록 표에 옮김), `logs/hanbang2/` 앱 기록.
- **노트북 폴더 상태**: `Thursday-v2int` 는 커밋 안 한 채 그대로 (wip/1211-home 과 같은 내용 + 리뷰 전 판). `Thursday-palm-up` = feature/38-palm-handover worktree.
- 시작 문장 (집): "wip/1211-home 받고 docs/progress.md 12/11 마감(손바닥) 절 읽고 이어서 해 줘"

## 2026-12-11 저녁 — 판독 속도 마무리 세션 닫음
- 한 일: 판독 속도 수정 커밋 `5457a27` · Codex 리뷰 반영 · PR #250 (`fix/14-world-read-speed` → main). 실물 16:46 실행 중앙 1.5초 · 최대 2.3초 · 10초 넘음 0 (약 4분). 아래 오전 절의 "soma_pose 커밋 안 함 · 실물 확인 안 함" 은 끝난 일.
- 카메라 뒤바뀜 해결: `C:\hp60c\bridge\hp60c_ports.txt` 를 끝부분만 적게 고침 (0=USB(4)#USB(2), 1=USB(3)). 수백 mm 틀어지면 다시 맞추지 말 것.
- 다음: ① PR #250 CI 확인 · 팀원 검토 · 병합 부탁 ② 기록 초안 `2026-12-11_14_world-read-speed.md` (PR 안) 숫자 · 작성자 확인 ③ 10분 이상 오래 켠 판독 시험. `b90d6db` 는 아직 push 안 함.
- 막힌 점 · 주의: 같은 노트북에서 무거운 계산이 돌면 판독이 최대 51초까지 밀림 → 데모 전 끄기. 노트북 USB 번호가 3 ↔ 4 를 오간 원인은 모름.
- 시작 문장: "Thursday-v2int docs/progress.md 12/11 저녁 절 읽고 이어서 해 줘"

## 2026-12-11 오후 — 집기 계산 도구 세션 닫음 (grasp-blockers 세션으로 합침)
- 한 일: 계산 도구를 저장소에 넣고 커밋 `b90d6db` (push 안 함). 만들기: `spikes/slot_layout_check.py --yaw-step 15 --out logs/slot_layout_15.json` → `spikes/slot_layout_page.py <json>` → `logs/slot_layout.html` (아래 오전 절의 scratchpad 방법은 이제 안 씀).
- 바뀐 config (12/11 13시대) 로 재계산해도 1,176줄 모두 같음 (770): `logs/slot_layout_15_newcfg.json`.
- 다음: `docs/records/experiments/2026-12-11_grasp-blockers.md` 4-6 설계안 (안 0 · A · B · C) 고르기.
- 막힌 점 · 주의: `app/skills/band_handover.py` · `app/hw/` 에 커밋 안 한 다른 수정이 있음 — 설계안 구현 전에 먼저 커밋 · 정리.
- 시작 문장: "Thursday-v2int docs/progress.md 12/11 오후 절 읽고 이어서 해 줘"

## 2026-12-11 오전 — 새 세션에서 이어 하기
- 작업대 '모른다' 원인 = 조각 자세 맞추기가 조각 하나 3~6초 (`soma_pose.fit_piece_views`, 사진 전체 크기로 1,460번 그림). 작은 영역만 그리게 고침 → 2.54s → 0.40s (6.3배), 결과 같음 (픽셀 400 · 맞춤 16 비교 0 다름). `app/vision/soma_pose.py` · `tests/test_soma_pose.py` 커밋 안 함, 관련 시험 107 + 새 2개 통과. 전체 시험 2 failed · 3914 passed (실패 2개는 12/09 기준 기록 `docs/records/variables/baseline` 에 있던 lab-test 값 차이: 건넴 띠 y · 기본 보정 5mm — 이번 수정과 무관). 실물 앱 확인 안 함.
- 정정: 팔 1 은 보정 0 이 아니라 기본값 (-0.75, -2.75) · 집게 축 (8.5, -4.0). 정리 문서 · 받기 페이지 고침.
- 집기 지도 페이지: https://claude.ai/artifact/XTyy4VJpmTu4TitACAsjBi (15° 24각도판, 1,176가지 중 놓기까지 770 · 팔 1 391/504 · 팔 2 379/672. Z 칸 4 = 0/24, Z · A · B 와 칸 6 이 약함. 계산은 빗나감을 모름 — 팔 1 L 은 계산 23~24/24 인데 실물 실패). 다시 만들기: scratchpad `slot_angle_sweep.py` → `slot_angle_sweep.json` → `grasp_map/make_page.py <레포> <json>` 로 다시 만들어 같은 페이지에 올림.
- 다음 (사용자 결정 대기): ① 팔마다 오차표 재는 도구 ② 로봇이 스스로 각도를 바꿔 다시 놓으며 반복 집기 시험 도구 ③ 12/10 결정 3개 (F2 · F4, 모델 파일, 손 위 놓기 기준). 팔 1 은 뒤집힘 원인 알기 전 동작 보류.
- 집기를 막는 원인 계산 (12/11): docs/records/experiments/2026-12-11_grasp-blockers.md (커밋 안 함), 도구 · 결과 logs/grasp_blockers/. 확인 범위만 풀어도 770 → 942/1176, 남는 건 수직 집게 전제 · 50mm 들어 올리기 · 가르친 자세 하나로 놓기.
- 하위 세션 5개 보관함 (12/11).
- 시작 문장: "Thursday-v2int docs/progress.md 12/11 절 읽고 이어서 해 줘"

## 2026-12-10 마감 — 집에서 받기 (휴대폰 원격으로 이 세션 이어 보기)
- 커밋: 오늘 9개 (`feature/scenario-variables`, 마지막 1afce1d F6). push 안 함. **커밋 안 한 변경 20개** = 손바닥 모델 연결(palm.py · backend · runtime · assembly · devices.yaml) + E6 · Codex 지적 수정 + 카메라 화면 겹쳐 그리기(overlay.py · ops.js · index.html · style.css) + 측정 도구 `spikes/mark_joints.py` + 실험 기록 2개. 모델 파일 `models/hand3/` 는 git 밖.
- 실물 시험 정리: `docs/records/experiments/2026-12-10_real-test-issues.md` (집기 · 손 위 놓기 · 카메라 · 말 · **7절 팔 1 뒤집힘**) · `2026-12-10_38_palm-handover.md`. 손 위 놓기는 한 번도 못 함 (손바닥 기준 vs 손 중심 정지 기준 2cm 폭, 팔이 손 가림). 팔 1 은 따로 잰 보정 없이 기본값(-0.75, -2.75)으로 빗나감, 팔 2 는 S4 가 확인 범위 모서리.
- **안전**: 19:39 팔 1 이 최고 속도로 반대 자세로 뒤집힘. 명령 기록 없음, 관절 기록도 없어 원인 미확정. 추정 1 정지 때 쓴 '지금 자리' 값 오류 · 2 과부하로 토크 풀렸다 옛 목표로 · 3 팔 1 캘리브레이션 어긋남 (쉬는 자세가 범위 밖 −105°). 측정 3개 `logs/joint_marks/2026-12-10.jsonl`. 원인 알기 전 팔 1 동작 보류.
- 하위 세션 palm-review-fix: Codex 3회 끝, F1 · F3 · F6 해결, **F2(high, 손 뒤집기 0.8초) · F4(medium, 칸 다시 참) 열림, F5 보류** → 결정 대기 (A 둘 다 고침 / B F4만 / C 둘 다 보류). 모델 파일 커밋 여부도 결정 대기 (휘성 님 동의 필요). 커밋 안 함.
- 다음: ① F2 · F4 결정 ② 커밋 묶기 ③ 손 위 놓기 기준 정하기 (구역을 손바닥 기준 / `path_y_mm` 110 / 손바닥 모델 끄기) ④ 팔 1 위 카메라 보정 재기 ⑤ 팔 1 뒤집힘 대비 (관절 · 목표 기록, 정지 목표 검사, 서보 속도 상한) ⑥ A3 · 1.7 · 1.8 · main 합치기 · PR.
- 집 컴퓨터용: 백업 브랜치 `wip/1210-home` (1be5f64, 병합 금지, push 함) + 받기 페이지 https://claude.ai/artifact/G6W3xqy8NXYjyexavkjZHv
- 시작 문장 (노트북): "Thursday-v2int docs/progress.md 12/10 절 읽고 이어서 해 줘" / (집): 받기 페이지 링크 주고 "읽고 wip/1210-home 에서 이어서 해 줘"

## 2026-12-09 마감 — 집에서 받기
- 오늘 것 전부 push: `wip/1209-lab-test` (bcfd9db, 병합 금지). #212 병합 · 팔 2 확인 범위 안 아무 방향 집기 (매트 보정 -21, 14 · 3mm 낮게) · 관절값 접힌 자세 · 빈 집게 닫기 · 기록 초안 `docs/records/experiments/2026-12-09_183_vision-pick-to-handover.md`. #223 · #225 병합됨, 하위 세션 5개 보관.
- 실물: 팔 2 새 기본값 칸 4 · 5 · 6 · 7 에서 5/5 칸 안. 접기 7/7. 메모 두 번 "+y 1~2mm" → 매트 보정 y 14 → 12 검토.
- Codex 재검토 2번째: F4 해결, NEW · F5 고침. **F2 열림** = 새 기본값으로 앞뒤 잡기 실물 (B1 칸 7 Z 가로 0°, B2 칸 6 S 가로 0°, 고정 손가락이 윗모서리 찍는지). **F3 결정 필요** = 정리 제안이 팔 2 가 못 놓는 칸(S5)을 냄. F1 은 주석으로 답함 (3번째 리뷰 남음).
- 다음: B1 · B2 → 다른 조각 (계산상 칸 7 바닥 자세 T · L · V · P · A 거의 다 됨) → 팔 2 확인 범위 넓히기 실물 → 다시 잡기. main 으로 보내는 길 A(앞 PR 병합 뒤) / B(지금 떼기) / C(앞 PR 에 얹기) 정해야 함.
- `Thursday-camgrasp` 커밋 안 한 35개 = `wip/1208-camgrasp-home` 백업과 같음 (줄 끝만 다름).
- 시작 문장: "Thursday-v2int docs/progress.md 12/09 절 읽고 이어서 해 줘"

## 2026-12-08 마감 — 집에서 받기
- 코드 백업 2개 (GitHub, 병합 금지 WIP): `wip/1208-v2int-home` (0bf945c, 이 폴더) · `wip/1208-camgrasp-home` (7c8a784, Thursday-camgrasp 19:03 구현 세션 멈춘 시점. 멈출 때 하던 것: side_assist 기본값 '안 집고 알리기' · camgrasp-1209.md 3-2~3-4절 · 작업표 11장 — 반영 정도 먼저 확인). 받는 명령 · 개인 메모 전부: https://claude.ai/artifact/E2qmcSzqc8BQ8FpdSS8Shj
- 두 폴더 모두 작업 파일은 그대로 (커밋 안 함). 다음 1순위: 손 위 건네기 재시험(띠 160~230 · 30mm, H1 에 L 아닌 조각) · wrist_roll 값 재기 · 이어 가기 A/B/C 결정 뒤 커밋 묶기 + Codex 리뷰.

## 2026-12-08 밤 — 카메라 협력 집기 (12/14 데모, 집에서 이어 보기)
- 읽을 것: `docs/intent/demo-camera-assist-grasp.md`(결정) · `-plan.md`(작업표) · `arm2-sag-compensation.md` · 12/09 순서 `..\Thursday-camgrasp\docs\guide\camgrasp-1209.md`(T0 · T1 명령 1-1절).
- 한 것 (`Thursday-camgrasp`, `feature/183-demo-camera-grasp`, **커밋 · Codex 리뷰 · 실물 확인 없음**): 켜고 끄는 설정(기본 꺼짐) · 팔 2 손목 180° · 손목 이중 보정 수정 · 처짐 보정(`--sag-comp`, 앱 연결 전) · 측면 도움 앱 연결 · 계산 도구 · 사진 저장 도구. 그 시점 전체 테스트 3048개 통과 (구현 세션 보고).
- 아직: 손목 맞추기 앱 연결(E) · 새 잡기 코드(계산만) · 자세별 정답 촬영 · 화면 알림 · B 16점 명령 · 칸 밖 계산.
- 결정: 팔 2 실측 B · 손목 못 보면 위 값으로 · 칸 밖도 · 아무 팔에나 · 시험 시간 가능 · 위가 헷갈리고 측면도 안 되면 안 집고 알리기. 구현 세션이 마지막 답들을 작업표에 반영하기 전.
- 다음 (사람): 효신 · 휘성 님께 알리기 → 처짐 T0 · T1 (팔 2) → 팔 1 임의 배치 집기 → 사진. R1 · R2 는 B 와 겹치는지 답을 본 뒤.
- 주의: `Thursday-camgrasp` 는 `e243483` 기준이라 통합 브랜치의 #213 · #218 · 접기 커밋이 없다. 두 폴더 모두 `config_v2.py` · `motion.py` · `runtime.py` · `hanbang_v2.yaml` · `test_config_v2.py` 에 커밋 안 한 변경이 있어 합칠 때 겹친다.

## 2026-12-08 저녁 — 손 위 건네기 분석 메모 (집에서 볼 것)
- 데이터: 앱 기록 `logs/hanbang2/2026-12-08.jsonl` (말·실행), 손 좌표 `logs/hanbang2/hands-2026-12-08.jsonl` (0.5초마다 x_mm · y_mm · zone · arm · still, 손이 보일 때만 씀). 시각은 손 기록 = 벽시계, 앱 기록 "at" = 앱 켠 뒤 초 (event 줄 "t" 로 맞춤).
- 손 자리 측정 (18:07~08, 팔 안 움직임): H1 위 왼손 → x 49~63 · y 150~153 / 받으려고 내민 왼손 → y 159~163 (사람 구역) / 원점 눈금 → (-12, -30) / 가운데 → y 172~182 (띠 경계 넘나듦). 손 좌표는 손바닥 가운데로 보임 (미확인).
- 시도별: 17:58 손이 H1 근처라 "전달 칸 가까이 손" 으로 기다리다 H1 에 놓음 / 18:26 내민 손 x 147~169 · y 132~164 (사람 구역, 멈춤) → H1 / 18:36~37 V 들고 기다리는 15초 동안 손 좌표 0줄 (못 봄 — 팔·조각 가림 또는 손바닥 위 모양?) → H1 / 18:42 손 y 179 (지나가며 1번) → y 203~215 · 225~236 로봇 구역 → 팔 1 정지 (안전 동작 정상) / 18:47 L 두 개로 봐서 Gate ASK (H1 에 둔 조각도 L 로 봄?).
- 안 되는 이유 7가지: ① 띠 25mm 좁음 ② 손 안 보임 (가림?) ③ 돌아오기 도착 15mm vs 처짐 16·17·23mm → 조립 전체 멈춤 ④ 대기 자세 (107,314) 가 조립 길 검사 범위 밖 → 첫 "조립 시작" OUT_OF_REACH ⑤ H1 에서 치운 조각 = 쓴 조각 (앱 재시작까지) ⑥ World State 늦음 ("칸 상태를 몰라") ⑦ 같은 조각 두 개면 ASK.
- 시험용 변경 (커밋 안 함 · 팀 확인 전): `config/zones.yaml` 띠 y 175~200 → 160~230 (test_hand_zone 1개 실패 예상) · `app/skills/band_handover.py` ARRIVE_TOL_MM 15 → 30 · `app/skills/motion.py` MAT_BIAS_MM y 2.25 → -2.75 (팔 1 집기 +y 5mm, test_ik_pick_place 1개 실패 예상) · `app/core/brain.py` _log_hands (손 좌표 기록).
- 팀 안건 후보: 띠 폭 (D-20) · 건넬 때 로봇 구역 손 예외 (A안, 안전 규칙 변경) · 돌아오기 도착 기준 · 화면 손 원 색이 옛 임시 구역(매트 전체) 기준이라 띠가 안 보임 (`app/vision/overlay.py` DEFAULT_ZONE_MM).
- 다음 시험: 띠 160~230 · 30mm 로 다시 (18:46 재시작 뒤 아직 손 내밀기 전). H1 에는 L 아닌 조각.

## 2026-12-08 (실물 시험 · 대기 · 접기 · 바로 실행)
- 한 일: 접기 커밋 a091447 · main 합침 b93fad1 (push 안 함, 13개 앞섬). 커밋 안 함: 이어 가기(Codex 2차 막는 지적 남음, A/B/C 결정 대기) · B(작업대 결과 15초 기다림) · D-18 바로 실행(confirm_commands: false) · 팔 1 집기 +y 5mm(motion.MAT_BIAS_MM, 테스트 1개 기대값 고칠 것) · 손 좌표 기록(hands-날짜.jsonl). 손목 돌림 되돌리기는 wrist-roll 세션이 같은 폴더에서 고침(전체 테스트 대기).
- 실물: 팔 1 · 2 대기 · 접기 성공. T 집기 +y 5mm 뒤 성공, H1 치우침 거의 없음. 단 앱 결과는 PLACE_MISMATCH(원인 미확인, 집게 열림 판정 또는 위 카메라). 조립 시작: 손 위에 못 놓음 → 손 좌표 재 보니 내민 왼손 y 160 근처, 띠 y 175~200 밖. 복귀 16mm(기준 15)로 조립 멈춤.
- 다음: ① wrist-roll 결과 확인 · 손목 반듯할 때 wrist_roll 값 재서 넣기 ② 띠 y 160~215 안 팀 결정 후 손 위 놓기 재시험 ③ PLACE_MISMATCH 원인 ④ 이어 가기 A/B/C 정하고 커밋 묶기 · Codex 리뷰 · "올려" 시 push ⑤ 오늘 실험 기록 초안.
- 고칠 PR 후보: 화면 손 원 색이 옛 임시 구역(매트 전체) 기준 · 집기 실패 뒤 팔 정지인데 [정지 풀기] 안 보임 · 묻는 것 없을 때 "응"이 LLM으로 감 · "hand_over 동작" 말 · "써스데이"/"대기 자세로"로 두 팔 일으키기 없음 · Skill 실패 이유 로그 없음.

## 2026-12-07 (통합 시험 2~4단계)
- 한 일: 위 카메라 정답지 시험 통과 (bridge 0번 = 위로 `C:\hp60c\bridge\hp60c_ports.txt` 고침, 중앙 3.0 · 최대 5.0mm). 한방 v2 "T 조각 줘" → 팔 1 → H1 실행된 3회 모두 성공 (36~37초, H1 가운데에서 사람 쪽 약 24mm).
- 고쳐서 push (feature/hanbang-v2-integration, PR 없음): 글자 칸 운영 탭 (9395701) · 팔 1 쉬는 자리 (95, 330, 120) (6caa259) · 실험 기록 초안 2개 (a895c8b).
- 다음: ① 팔 1 쉬는 자리 실제 팔 저속 확인 + 위 카메라에서 S1~S3 안 가리는지, 손으로 안 옮기고 연속 실행 되는지 (main PR 전 필수, Codex R3-F1) ② 실험 기록 초안 2개 숫자 · 결론 · Issue 번호 확인 ③ 정리 제안이 H 칸 조각을 pick_place 로 옮기자고 하는 문제 (brain.nudge_proposal) ④ H1 놓는 자리 사람 쪽 24mm 치우침 원인 (handover_poses.yaml H1 · follower_1).
- 막힌 점: 리더 1 · 2 (COM7 · COM8) 모터 응답 없음, 원인 미확인 (전원 의심). `cv2.imwrite` 가 한글 경로에서 실패. 측면 카메라는 화면 표시만, World State 에는 안 씀.
