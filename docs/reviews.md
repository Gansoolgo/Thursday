# Codex 리뷰 기록 (개인, 커밋 안 함)

## 열린 보류
- [R7-미검토] 마지막 재검토(3번째) 뒤 고친 3건 — F5 두 손 열지 않기 · 기록 flush 쓰는 중 기다리기 · mark_joints 폴더 먼저 만들기 — Codex 가 다시 보지 않음 (시험만 통과) | 다시 볼 조건: feature/38-palm-handover 를 main 으로 PR 할 때
- [R7-F3] 놓는 높이 hand_z_mm 130 유지 (사용자는 70 원함). 손 높이를 위 카메라로 몰라 낮추면 손을 누를 수 있음 | 다시 볼 조건: 실물 저속 시험 또는 깊이로 손 높이 재기 (D-08 확인할 것)
- [R3-F1] 팔 1 쉬는 자리 (95, 330, 120) 실제 팔 저속 확인 · 위 카메라에서 S1~S3 안 가리는지 | 다시 볼 조건: main 으로 PR 전
- [R1-F3] 작업 중간에 새로 명령한 팔이 관절값에 늦게 잡히면 그 사이 로봇 구역 손을 놓칠 수 있음 (선택 A의 한계: 시작 뒤 1초만 보수적) | 다시 볼 조건: C+D(동시 작업) 설계 때 "명령 중인 팔"을 hub 가 알게 되면
- [R1-teleop] stop_all 이 같이 도는 원격조작 팔도 세움 | 다시 볼 조건: hub 에 팔 하나 정지가 생기면

## 2026-12-11 R7 손바닥 화면 · 건넬 위치 보정 · 건넴 띠 110~230 · 팔 움직임 기록 (crv --depth high --uncommitted, 재검토 2번 --prompt-file)
- 범위: Thursday-palm-up (feature/38-palm-handover, 기준 origin/feature/scenario-variables 5457a27). app/vision/palm.py · overlay.py · backend.py, app/ui/v2/runtime.py · server.py · static, app/skills/band_handover.py (palm_offset_mm · reach_area), app/core/assembly.py (손바닥 부분만), app/hw/motion_log.py · robot.py · hub.py, config/zones.yaml · handover_band.yaml, D-20 문서 · 시험
- Claude 첫 판단: (C1) 움직임 기록이 이동 반복문 안에서 파일을 씀 → 몰림 악화 가능 (C2) 보정 팔을 손바닥 x 로 고름 (C3) hand_z 70 은 실물 근거만 (C4) 측면 추론이 화면만 열려 있으면 돎 (C5) 닿는 범위 계산 1초가 서버 첫 스냅숏에서
- [R7-F1] stop() 이 기록을 디스크에 쓰느라 다음 팔 정지가 늦을 수 있음 | 종류: 버그 | 심각도: high | 발견: 둘 다(C1) | 답: 반영 (기록 스레드만 디스크) | Codex: resolved | 근거: test_teleop_and_stop_are_logged_and_no_log_means_no_file
- [R7-F2] 손바닥 신선도를 가장 새 화면과 견줌 + brain.eyes 가 hand_at 을 손 목록보다 먼저 씀 | 종류: 버그 | 심각도: high | 발견: Codex만 | 답: 반영 (frame_t · eyes 순서) | Codex: resolved | 근거: test_palm_freshness_is_checked_against_the_frame_hand_detection_saw · test_hand_time_is_written_after_the_new_hand_list (둘 다 예전 코드로 실패 확인)
- [R7-F3] hand_z 70 이면 높이 든 손을 조각 · 집게가 누름 | 종류: 설계(안전) | 심각도: high | 발견: 둘 다(C3) | 답: 반영 — 100 → 다시 130(main 과 같음) + 반박(손 높이 측정은 기존 한계) | Codex: rebuttal_accepted
- [R7-F4] 보정 팔을 손바닥 x 로 고름 (조립 흐름은 손 중심 x) | 종류: 버그 | 심각도: medium | 발견: 둘 다(C2) | 답: 반영 | Codex: resolved | 근거: test_palm_offset_is_optional_and_per_arm_by_split
- [R7-F5] palm_shift 가 옆 손에 붙어 통과 (두 손) | 종류: 버그 | 심각도: medium | 발견: Codex만 | 답: 반박 2번 → 마지막에 반영 (놓기 직전 그 팔 쪽 띠 손이 둘이면 열지 않음) | Codex: open (반영 뒤 재검토 없음) | 근거: test_two_hands_on_the_arm_side_at_release_do_not_open
- [R7-F6] 손바닥 모델 없을 때 path_y 밖 손을 골라 계획 거절 | 종류: 버그 | 심각도: medium | 발견: Codex만 | 답: 반영 (_reachable) | Codex: resolved | 근거: test_does_not_pick_a_hand_whose_drop_point_the_arm_cannot_reach
- [R7-F7] 측면 추론이 화면만 열려 있으면 돎 | 종류: 성능 | 심각도: medium | 발견: 둘 다(C4) | 답: 반영 (측면 JPEG 를 보낸 뒤에만) | Codex: resolved | 근거: test_side_palm_view_runs_only_after_side_frames_were_sent
- [R7-F8] mark_joints 끝내기에서 오타가 토크 켜기 | 종류: 안전 | 심각도: medium | 발견: Codex만 | 답: 반박 1번 → 반영 (다시 묻기) | Codex: resolved | 근거: tests/test_mark_joints.py
- [R7-F9] late_ms · gap_ms 시각을 잠금 전에 잼 | 종류: 버그 | 심각도: medium | 발견: Codex만 | 답: 반영 | Codex: resolved
- [R7-NEW1] 정상 종료 때 버퍼에 남은 기록 유실 → hub.close · atexit flush, 쓰는 중 묶음 기다리기 | 심각도: high | 답: 반영 (두 번째는 재검토 뒤) | Codex: open (반영 뒤 재검토 없음) | 근거: test_hub_close_writes_the_last_motion_records · test_flush_waits_for_a_batch_another_thread_is_writing
- [R7-NEW2] mark_joints 토크를 끈 뒤 폴더 만들기 실패면 안전 종료를 건너뜀 | 심각도: high | 답: 반영 (폴더를 토크 끄기 전에) | Codex: 재검토 없음 | 근거: test_folder_failure_ends_before_the_torque_is_touched
- 받지 않은 새 지적: 없음. 효과: Codex만 찾은 검증된 결함 7 (F2 · F5 · F6 · F8 · F9 · NEW1 · NEW2), 둘 다 4

## 2026-12-10 R6 시나리오 A5 자기 전달 칸이 참 (crv --depth high --uncommitted, 재검토 1번 --prompt-file)
- 범위: `app/core/safety_gate.py` (`HANDOVER_MINE_FULL`, `_handover_mine_full`), `tests/test_safety_gate.py` · `tests/test_scenario_stage1.py`, 계획 문서 A5 줄
- Claude 첫 판단: 막는 지적 없음. 참고 — `_handover_word` 가 `workbench.slot_word` 와 같은 코드 (Gate 가 workbench 를 import 하지 않게), `HandOverSkill._dests` 는 팔 닿음을 안 봄 (원래 있던 것, Gate 가 먼저 거름)
- [R6-F1] 두 전달 칸이 다 차고 팔 2 쪽 조각이면 `_handover_slot` 이 첫 칸 H1 을 돌려줘 A6 대신 "전달 칸 2에만 …" | 종류: 버그 | 심각도: medium | 발견: Codex만 | 답: 반영 (고른 칸이 빌 때만 A5 문구) | Codex: resolved | 근거: `test_a5_both_handover_slots_full_is_a6_for_either_arm` (고치기 전 실패 확인) · `test_a5_arm2_own_handover_slot_full_tells_to_take_the_piece`
- 받지 않은 새 지적: 없음

## 2026-12-10 R5 시나리오 2.7 (A3 · A6 · A8) + 2.5 맡긴 정리 (crv --depth high --uncommitted, 재검토 2번)
- Claude 첫 판단: C1 쥔 채 멈춤인데 "이어서 할게요" · C2 waiting/closing 안 기다림 · C3 정리 단계가 _keep_resume 로 감 · C4 놓친 팔 세우기 실패 때 맡김 결과 없음
- [R5-F1] "다녀올게, 정리하지 마" 도 맡음 → 2차 "정리해 둘 필요는 없어" · "내가 정리하고 다녀올게" | 종류: 버그(안전) | 심각도: high | 발견: Codex만 | 답: 반영 (2차: 말 전체 정한 모양 ERRAND_RE) | Codex: resolved (3회차) | 근거: test_a12_tidy_prohibition_is_not_an_errand
- [R5-F2] 확인 안 된 MISSED(집게 못 읽음 · 덜 닫힘)도 저절로 풀고 다시 집음 | 종류: 버그(안전) | 심각도: high | 발견: Codex만 | 답: 반영 (pick_place grip_empty, _missed 는 True 만) | Codex: resolved | 근거: test_f2_*, test_a8_*
- [R5-F3] 맡김 단계에 stop_seq 없음 (■ 누르고 풀기 사이 시작) | 종류: 버그(안전) | 심각도: high | 발견: Codex만 | 답: 반영 (Errand.seq, p stop_seq) | Codex: resolved | 근거: test_f3_*
- [R5-F4] 놓친 팔 세우기 실패 시 말만 함 (+C4) | 종류: 버그(안전) | 심각도: high | 발견: 둘 다 | 답: 반영 (stop_all) | Codex: resolved | 근거: test_f4_*
- [R5-F5] 손 정지 뒤 이어 가기가 유효 시간을 안 봄 (+C3) → 2차 마지막 Gate 중 만료 | 종류: 버그(안전) | 심각도: high | 발견: 둘 다 | 답: 반영 (_keep_resume 에서 뺌, guard _errand_stale) | Codex: resolved (3회차) | 근거: test_f5_*
- [R5-F6] 작업대 멈춤을 칸만 비교 → 2차 시작 직전 ws 미비교 → 3차 마지막 프레임과만 비교(누적 이동) | 종류: 버그 | 심각도: medium | 발견: Codex만 | 답: 반영 (snapshot 5mm · 5°, p["still"] = 연속의 첫 모양) | Codex: 3회차 open → 3회차 뒤 고침, Codex 재확인 없음 | 근거: test_f6_slow_drift_up_to_the_start_does_not_start (고치기 전 실패 확인)
- [R5-F7] 시작 guard 가 계산 중 들어온 손을 known 으로 넘김 → 2차 막힌 조각을 바로 실패로 뺌 | 종류: 버그(안전) | 심각도: medium | 발견: Codex만 | 답: 반영 (guard errand 손 갈래, ERRAND_TRIES 3) | Codex: resolved (3회차) | 근거: test_f7_*
- [R5-F8] 다시 집기가 같은 조각인지 안 봄 | 종류: 버그 | 심각도: medium | 발견: Codex만 | 답: 반영 (src, 15mm) | Codex: resolved | 근거: test_f8_*
- [R5-F9] 도는 중 새 말이면 결과 빠짐 → 2차 정지 · UNAVAILABLE → 3차 새 말 뒤 손 정지 | 종류: 버그 | 심각도: medium | 발견: Codex만 | 답: 반영 (p["errand"] 주인 맡김, errand_wait, 모든 갈래 기록) | Codex: 3회차 open → 3회차 뒤 고침, Codex 재확인 없음 | 근거: test_f9_hand_stop_after_new_words_is_in_the_report (고치기 전 실패 확인)
- [R5-F10] 빈 수납칸 모자람 까닭을 버림 | 종류: 버그 | 심각도: medium | 발견: Codex만 | 답: 반영 (block_note) | Codex: resolved | 근거: test_f10_*
- [R5-F11] (C1) 쥔 채 멈춤인데 이어 간다고 말함 → 2차 run_at 없는 실행 오류 → 3차 빈 오류 글 | 종류: 버그(안전) | 심각도: high (2차에 Codex 가 올림) | 발견: Claude 먼저 | 답: 반영 (_errand_may_hold, "error" 키만 있어도) | Codex: 3회차 open → 3회차 뒤 고침, Codex 재확인 없음 | 근거: test_f11_* (고치기 전 실패 확인)
- [R5-F12] (C2) waiting · closing → 2차 guard 가 closing 안 봄 | 종류: 버그(안전) | 심각도: high (2차에 Codex 가 올림) | 발견: Claude 먼저 | 답: 반영 | Codex: resolved (3회차) | 근거: test_c2_*, test_f12_*
- [R5-N1] (3회차 새 high) 앱 끄는 중 다시 집기 시작 | 종류: 버그(안전) | 심각도: high | 발견: Codex만 | 답: 반영 (begin_close 가 regrasp 버림, _try_regrasp · guard closing) | Codex: 재확인 없음 | 근거: test_n1_* (고치기 전 실패 확인)
- [R5-N2] (3회차 새 high) 토크 꺼진 팔로 맡긴 정리 시작 | 종류: 버그(안전) | 심각도: high | 발견: Codex만 | 답: 반영 (시작 전 · guard _torque_all_on, 맡김 "torque" 로 끝) | Codex: 재확인 없음 | 근거: test_n2_* (고치기 전 실패 확인)
- 멈춤 규칙: 2회차 막는 지적 7 (high 4 + 재현 medium 3) ≥ 1회차 5 → 사용자에게 알리고 사용자 결정으로 3회차 진행
- 받지 않은 새 지적: 없음

## 열린 보류 (R5)
- [R5-after3] 3회차 뒤 고친 F6 · F9 · F11 · N1 · N2 는 Codex 재확인 없음 (crv 3회 상한) | 다시 볼 조건: 이 파일을 다음에 리뷰할 때 · main 으로 PR 전
- [R5-regrasp-torque] 다시 집기는 토크 꺼진 팔을 안 봄 (N2 는 맡긴 정리만 고침. 시나리오 가짜 팔에 read_torque 없음) | 다시 볼 조건: 다시 집기를 고칠 때

## 2026-12-08 R4 대기 자세 값 · 여유 20mm + 가르친 놓는 자세 올려 맞추기 (crv --depth high --uncommitted, 재검토 2번)
- Claude 첫 판단: 올린 자세의 조각 가운데는 build 가 다시 검사. 상한 40mm · 여유 값은 실물 미확인. 대기 자세 여유는 Skill 출발 검사와 같은 기준
- [R4-F1] 올린 놓는 자세 여유 2mm 로는 실제 처짐(15mm)에 매트를 누름 | 종류: 버그(안전) | 심각도: high | 발견: Codex만 | 답: 반영 (RELEASE_CLEAR_MM 15) | Codex: resolved | 근거: test_tilted_taught_release_checks_held_piece_corner_not_just_tip
- [R4-F2] 팔 2 대기 자세 x 497 이 park_pose (여유 없음) 에 걸려 쉬는 자리로 못 감 | 종류: 버그 | 심각도: medium | 발견: Codex만 | 답: 반영 (park 끝점 ± AREA_MARGIN_MM) | Codex: resolved | 근거: test_park_pose_accepts_standby_beside_the_slots
- [R4-F3] 칸 위 자세를 carry_z 0.05mm 아래까지만 올려 엄격 검사에 걸림 | 종류: 버그 | 심각도: medium | 발견: Codex만 | 답: 반영 (lift_held, +0.5mm 목표 · 기준 그대로 검사) | Codex: resolved | 근거: test_carry_height_clears_tallest_other_object
- [R4-F4] 올려 놓다 멈춘 팔의 go_wait 가 놓기 때 쓴 칸 위 자세를 안 씀 (새 Skill 객체라 기억도 안 넘어감) | 종류: 버그(안전) | 심각도: medium | 발견: Codex만 | 답: 반영 (2차: 같은 입력으로 raise_taught 다시 계산 — placed_above_candidates) | Codex: 3회차 open (기억 방식 지적) → 3회차 뒤 다시 고침, Codex 재확인 안 함 (3회 상한) | 근거: test_f4_go_wait_reuses_the_above_pose_the_place_plan_actually_used (새 객체로 복귀)
- 받지 않은 새 지적: 없음

## 열린 보류 (R4)
- [R4-real] 올려 맞춘 놓는 자세 실물 확인 (대각선 T, 15mm 위에서 놓기 · 튀는지) · MAX_TAUGHT_RAISE_MM 40 | 다시 볼 조건: 사용자 실물 시험 뒤
- [R4-F4] 3회차 뒤 고친 F4 는 Codex 재확인 없음 | 다시 볼 조건: 다음 이 파일 리뷰 때

## 2026-12-08 건너뜀: #210 충돌 풀기 병합 커밋 (fix/210-merge-conflicts)
- Codex 안 돌림: 코드 파일 4개는 충돌을 풀고도 b3a73c3 와 같고, 늘어난 것은 main 에서 이미 리뷰 · 병합된 파일과 interfaces.md 문단 합치기뿐
## 2026-12-08 건너뜀: 현황 12/08 (docs/status.md, #211)
- Codex 안 돌림: 문서만 바꿈

## 2026-12-07 R3 hand_over 뒤 팔 1 쉬는 자리 + 글자 칸 운영 탭 (crv --depth high --uncommitted, 재검토 1번)
- Claude 첫 판단: 돌아오는 길 검사는 실행 기준(back)과 같음, 실패 시 A 위로 되돌아감. 남은 위험 = 실제 팔 · 카메라 미확인, 위 카메라 시차 미반영
- [R3-F1] 실제 팔로 확인 안 한 쉬는 동작을 기본으로 켬 | 종류: 설계(안전) | 심각도: high | 발견: Codex만 | 답: 반박 (통합 시험 브랜치만 · PR 없음, 저속 10% · 걸음마다 step_guard, 실패 시 예전 동작) | Codex: rebuttal_accepted (단, main PR 전 실제 팔 · 카메라 확인 필요) | 근거: test_taught_plan_falls_back_to_above_a_when_park_is_unusable, test_follower_1_park_is_reachable_with_real_kinematics_and_taught_h1
- [R3-F2] 쉬는 길 바닥이 obstacle_top_mm 을 안 따름 (세운 조각 위로 낮게 쉴 수 있음) | 종류: 버그(안전) | 심각도: medium | 발견: Codex만 | 답: 반영 (바닥 = max(15, carry_z), 계획 · 실행 둘 다) | Codex: resolved | 근거: test_taught_plan_park_stays_above_tallest_piece_on_the_mat
- 받지 않은 새 지적: 없음

## 2026-12-07 R2 팔 2 칸별 확인값을 조립 흐름(pick_hold)에 적용 + #203 가져오기 (crv --depth medium --uncommitted, 재검토 2번)
- Claude 첫 판단: pick_hold 가 S7 · 미확인 방향을 거절하고 칸별 높이 · 보정을 씀. 칸 정보 없으면 팔 2 전부 거절(안전). 조립이 팔 2 거절을 반복 실패로 셀 수 있음
- [R2-F1] 칸별 낮은 잡기 값을 칸 전체(50mm)에 씀 → 집어 본 자리 ±10mm 만 | 종류: 버그(안전) | 심각도: high | 발견: Codex만 | 답: 반영 (SlotGrip.at_mm, SLOT_GRIP_NEAR_MM) | Codex: resolved | 근거: test_arm2_refuses_low_grasp_away_from_the_measured_spot, test_pick_hold_arm2_refuses_s4_center_away_from_the_measured_spot
- [R2-F2] 계획 단계 거절을 못 쥠으로 세어 재시도 · 제외 | 종류: 버그 | 심각도: medium | 발견: 둘 다 (Claude 첫 판단 '반복 실패') | 답: 반영 (unpickable, 옮길 때까지 기다림, yaw None 포함) | Codex: resolved (3번째) | 근거: test_a_pick_refused_while_planning_waits_for_the_piece_to_move, test_a_piece_with_unknown_direction_is_not_counted_as_a_failed_grip
- [R2-F3] 관절 읽기 실패(STATE_INVALID, stage plan)도 조각 문제로 기억 | 종류: 버그 | 심각도: high | 발견: Codex만 (3번째 NEW) | 답: 반영 (band_handover 가 자리 · 방향 거절에만 piece_pose_refused 표시) | Codex: 확인 못 함 (crv 3번 다 씀) | 근거: test_a_joint_read_failure_while_planning_is_not_remembered_as_a_piece_problem
- 영향: F1 로 팔 2 는 더 좁아짐 (T 를 S4 가운데에 두면 거절). 실측 목록 세션이 '칸 안 자리' 단위로 측정 계획 중

## 2026-12-07 R1 손 구역별 정지 (12/07 회의 2번, D-20) (crv --depth high --uncommitted, 재검토 1번 crv --depth medium)
- Claude 첫 판단: 처음 본 팔 · 아직 안 움직인 팔은 다음 감지(~0.5초)에 잡힘, stop_all 이 원격조작도 세움, 작업 시작 시 로봇 구역 손은 Skill 이 ws.hands 로 피함
- [R1-F1] 전달 칸(H1·H2, 사람 구역 안) 손을 놓는 중 무시 | 종류: 버그 | 심각도: high | 발견: Codex만 | 답: 반영(handover_arm, 2차에서 칸 좌표 NaN 도 막음) | Codex: open(2차) → 반영, 3차 확인 안 함 | 근거: test_hand_at_a_handover_slot_stops_the_arm_placing_there, test_judge_says_unknown_when_it_cannot_trust_the_position
- [R1-F2] World State 읽은 뒤 들어온 손을 Skill 이 모름 | 종류: 버그 | 심각도: high | 발견: 둘 다 | 답: 반영(까닭까지 비교) | Codex: open(2차) → 반영, 3차 확인 안 함 | 근거: test_a_hand_that_came_after_..., test_a_hand_that_moved_from_a_handover_slot_...
- [R1-F3] 명령했지만 관절값에 안 잡힌 팔 | 종류: 버그 | 심각도: high | 발견: 둘 다 | 답: 반영(사용자 선택 A, 시작 뒤 1초 다 멈춤) | Codex: resolved | 근거: test_right_after_start_a_robot_hand_stops_even_near_the_idle_arm
- [R1-F4] 숫자 아닌 손 좌표 통과 | 종류: 버그 | 심각도: medium | 발견: Codex만 | 답: 반영(2차에서 나누기 전 검사) | Codex: open(2차) → 반영, 3차 확인 안 함 | 근거: judge 시험 diag(inf,1,1) · diag(1,1,inf)
- [R1-F5] zones.yaml 형식 문서 없음 | 종류: 설계 | 심각도: low | 발견: Codex만 | 답: 반영(interfaces.md) | Codex: resolved
- [R1-F6] 움직임 시험이 mock 스레드 시점에 기댐 | 종류: 시험 | 심각도: low | 발견: Codex만 | 답: 반영(관절값 고정) | Codex: resolved
- [R1-N1] 전달 칸 손이 있어도 원격조작 켜짐 (2차 새 high) | 종류: 버그 | 심각도: high | 발견: Codex만 | 답: 반영 | Codex: 3차 확인 안 함 | 근거: test_teleop_is_not_turned_on_with_a_hand_at_a_handover_slot
- 멈춤: 2차 막는 지적 4 = 1차 4 (줄지 않음) → 사용자 결정으로 2차 지적 반영 뒤 3차 없이 커밋
- 시험: 1차 반영 뒤 전체 2425 통과 (9분 51초). 커밋 abed5c3 뒤 전체 2429 통과 (10분 9초)

## 2026-12-08 R1 호출 화면의 일렁이는 원 · 화면의 "한방" 글자 지우기 (crv --depth medium --uncommitted, 재검토 2번 --prompt-file)
- Claude 첫 판단: 가려진 버튼 눌림(pointer-events none), 원격조작 중 큰 화면
- [R1-F1] 연결 끊김 · 정지 실패 알림이 큰 화면에 가림 | 종류: 버그 | 심각도: high | 발견: Codex만 | 답: 반영(2차에서 banner-note 까지) | Codex: resolved(3차) | 근거: Electron 화면 확인, test_orb_reacts_to_mic_levels_...
- [R1-F2] 원격조작 중 큰 화면 | 종류: 버그 | 심각도: medium | 발견: 둘 다 | 답: 반영 | Codex: resolved | 근거: Electron 화면 확인
- [R1-F3] 가려진 버튼이 눌림 | 종류: 버그 | 심각도: medium | 발견: 둘 다 | 답: 반영 | Codex: resolved | 근거: elementFromPoint 확인
- [R1-F4] 낮은 창에서 글 잘림 | 종류: 버그 | 심각도: medium | 발견: Codex만 | 답: 반영(2차에서 글 칸 스크롤) | Codex: resolved(3차) | 근거: 900x420 · 900x260 확인
- [R1-F5] docs/prep/plan-1208.html R2 실행 전 확인 누락 | 종류: 설계 | 심각도: medium | 발견: Codex만 | 답: 반박(변경 범위 밖 · 커밋 안 함, 사용자에게 알림) | Codex: rebuttal_accepted
- [R1-F6] 상태 색이 원에 안 입혀짐 | 종류: 설계 | 심각도: low | 발견: Codex만 | 답: 반영 | Codex: resolved
- [R1-N1] 큰 화면 뒤 버튼을 Enter · Space 로 누를 수 있음 (2차 새 high) | 종류: 버그 | 심각도: high | 발견: Codex만 | 답: 반영(형제 요소 inert) | Codex: resolved
- 시험: tests/test_*v2*.py 845 통과. 마이크 · 스피커 · 실물 팔로는 확인하지 않음

## 2026-12-08 R2 바탕화면 앱 desktop/ (crv --depth high --prompt-file, 재검토 2번)
- Claude 첫 판단: 개인 런처를 옮긴 것이라 설정 없이 켜지는지 위주로 봄 — 정지 · 종료 길의 허점은 놓침
- [R2-D1~D7] 런처 사망 시 정지 없음 · 정지 실패 미알림 · 화면 잃으면 서버 잔류 · 응답 끊김에 종료 멈춤 · 다른 서버를 준비 완료로 판단 · 15초 강제 종료 · config.json 덮어쓰기 | 심각도: high | 발견: Codex만 | 답: 반영 | Codex: resolved(2~3차)
- [R2-D8~D12] v1 8501 · --config= · repo 기본 위치 · npm.cmd · Node 22.12 | 심각도: medium | 발견: Codex만 | 답: 반영 | Codex: resolved
- [R2-N1] Python 실행 실패 시 창이 안 닫힘 (2차 새 high) | 답: 반영 | Codex: resolved
- 시험: tests/test_desktop_*.py 15 통과, --mock 빌드로 정상 종료 · Electron 강제 종료 확인. 실물 팔 · 새 PC 설치는 확인하지 않음

## 2026-12-08 카메라 이름 바꾸기 — Codex 리뷰 건너뜀
- 이유: 화면 · 안내 문구의 카메라 이름 글자만 바꿈 (동작 · 슬롯 키 · 설정 안 바뀜). ruff 통과, pytest -m "not slow" 2853 passed.

## 2026-12-08 호출 원을 위쪽 칸에만 (전체 화면 덮기 제거) (crv --depth low --prompt-file, 재검토 0번)
- Claude 첫 판단: 지적 없음 (지운 코드의 남은 참조 없음, confirm.js 의 inert 는 별개)
- [F1] 화면을 덮지 않는지 보는 테스트가 .scene 선택자만 봄 | 종류: 설계 | 심각도: low | 발견: Codex만 | 답: 반영 (#call-scene 선택자도 검사) | 근거: tests/test_call_scene_v2.py

## 2026-12-08 R5 접힌 자세 ↔ 대기 자세 · 두 팔 같이 (crv --depth high --uncommitted, 재검토 2번 --prompt-file)
- Claude 첫 판단: 받침 뒤 범위의 실제 물건은 코드가 모름(실물 확인) · "끝났어" 가 조립 중에도 접기 질문 · 이미 접힘 판정 15mm
- [R5-F1] valid=False World State 를 0mm 로 읽음 | 버그 | P1 | Codex만 | 반영 | resolved | test_f1_invalid_world_state_is_unknown_height
- [R5-F2] 복귀 범위 밖 전체를 받침 뒤로 봐 매트 (555,395) 에서 낮게 감 | 버그 | P1 | Codex만 | 반영(base_zone: 받침 반경 안 · 매트 뒤) | resolved | test_f2_low_path_only_behind_the_mat_near_the_base
- [R5-F3] 접힌 목표 자체가 낮아도 통과 | 버그 | P1 | Codex만 | 반영(FOLD_MIN_Z_MM 10) | resolved | test_f3_fold_target_below_absolute_floor_is_refused
- [R5-F4] 매트 위 낮은 출발에서 낮게 가로지름 → 실행 직전 옆 이동 한도 | 버그 | P1 | Codex만 | 반영(먼저 들기 · corridor_tip 반지름 CORRIDOR/2 · 고정 바닥) | 3차 open → 고침, Codex 확인 못 받음 | test_r2_f4_*, test_r3_f4_lift_corridor_holds_from_the_actual_start
- [R5-F5] 관절 목표를 손끝으로만 판정 | 버그 | P2 | Codex만 | 반영(at_joints 8도, 손끝 설정이면 손끝) | resolved | test_f5_fold_is_judged_by_joints_not_just_tip
- [R5-F6] 받침 가까이면 대기 자세 기록 불가 | 버그 | P2 | Codex만 | 반영(line + fold_line) | resolved | test_standby_note_on_folded_arm_shows_fold_line
- [R5-N1] (2차) 차례 접기에서 둘째 팔이 새 화면 없어 늘 멈춤 | 버그 | high | Codex만 | 반영 → 이후 두 팔 같이 움직이게 바꿔 해당 없음 | resolved
- [R5-N2] (2차) 들기가 덜 돼도 다음 걸음이 매트 기준을 낮춤 | 버그 | high | Codex만 | 반영(rel 첫 걸음만, FOLD_LIFT 20mm) | resolved | test_r2_new2_*
- [R5-N3] (3차) 접힌 자리에서 일어나는 첫 걸음이 밀린 출발점에서 낮게 매트 쪽 지남 | 버그 | high | Codex만 | 반영(corridor_tip + 고정 바닥) | Codex 확인 못 받음(3회 끝) | test_r3_new_folded_lift_does_not_cross_the_mat_low
- 리뷰 뒤 바뀐 것 (Codex 안 봄): 사용자 요청으로 두 팔을 한 질문 · 동시에 움직임 (먼저 두 팔 dry_run, 한 팔 멈추면 다른 팔도 danger 로 멈춤). 테스트 test_two_arms_fold_together_in_parallel 등.
- 실물: 팔 1 접힘→대기→접기 성공(16:19·16:20), 두 팔 차례 접기 성공(16:24). 동시 이동은 실물 미확인.

## 2026-12-09 R5 팔 2 확인 범위 안 아무 방향 집기 + 잡는 높이 낮춤 (crv --depth high, 재검토 1번)
- [R5-F1] 보정 더한 IK 목표가 확인 범위 넘음 | high | 답: 반박 + motion.CHECKED_AREA 주석에 "조각 자리 기준" 명시 | Codex: open | 근거: 실물 IK 목표 x 482~488 성공
- [R5-F2] 칸 · 방향 제한 해제로 앞뒤 잡기 찍힘 재발 가능 | high | 답: 실물 5/5 | Codex: open (새 기본값 앞뒤 잡기 없음) | 다음: B1 · B2 실물
- [R5-F3] 정리 제안이 팔 2 못 놓는 칸 제안 | medium | 답: 반박(팔 1 도 같음) | Codex: open (이번 변경으로 새로 생김) | 사용자 결정 필요
- [R5-F4] min_grasp_z 를 낮추기 전 높이로 검사 | medium | 반영 | Codex: resolved
- [R5-F5] 테스트가 _measured 반환만 봄 | medium | 반영 (내려감 걸음 손끝 실제 3mm 낮음) | 재검토 전
- [R5-NEW] 시험 도구 칸 사이 모드에도 새 보정 | high | 반영 (전달 칸 모드만) | 재검토 전

## 열린 보류 (R5)
- [R5-F2] 새 기본값 앞뒤 잡기 실물 (B1 · B2) | 다시 볼 조건: 실물 시험 뒤 3번째 리뷰
- [R5-F3] 정리 제안 · 계획기 불일치 | 다시 볼 조건: 사용자 결정

## 2026-12-10 B5 펴는 중 손 정지 뒤 이어 펴기 (crv --depth high --uncommitted, 재검토 1번 — 멈춤 조건)
- Claude 첫 판단: 풀린 뒤 매 tick 토크 · 관절 읽기 부담, 선 직후 감속 중 관절로 괜한 모두 정지 가능, 작업 시작 때 기록 지움.
- [B5-F1] ESTOP+취소만으로 손 정지라고 봄(모터 위험 · 길 검사 · 정지 실패도 ESTOP) | 버그 | high | Codex만 | 답: 반영(standby 정지 원인 stop_cause) | Codex: open — 첫 정지 실패(r.stop_failed)를 _run 이 넘기지 않음 (확인: motion.RunResult.stop_failed 를 _run 이 안 봄)
- [B5-F2] 기준 관절을 tick 에서 읽음 | 버그 | high | Codex만 | 답: 반영(standby 가 선 직후 읽음) | Codex: open — 첫 정지와 재정지 사이에 밀리면 밀린 값이 기준
- [B5-F3] 반쯤 편 자세면 이어 펴지 못하고 집기 실패로 셈 | 버그 | medium | Codex만 | 답: 반영(resume → 접힘 검사 건너뜀) | Codex: resolved
- [B5-F4] 손이 빠지기 전 화면으로 집을 수 있음 | 버그 | medium | Codex만 | 답: 반영(풀린 뒤 시각) | Codex: open — 쉬는 팔은 손이 다시 와도 arm_stops 에 안 들어가 clear 가 안 지워짐
- [B5-F5] 움직이기 전 재정지에 기준이 지워짐 | 버그 | medium | Codex만 | 답: 반영(움직인 결과에서만 지움) | Codex: open — run_status 가 있어도 이동 명령 0건일 수 있음
- [B5-NEW1] 반쯤 편 자세가 집기 범위 안이면 펴기를 마치지 않고 바로 집음 | 버그 | high | Codex만 | 답: 미반영
- 멈춤: 막는 지적 5 → 5 (줄지 않음). 사용자에게 보고, 커밋 안 함.
- 12/10 사용자 결정: 자동 이어 펴기 → "묻고 이어 펴기"(2번). 이 설계로 F1 · F4 · NEW1 고침, F2 · F5 는 사람 확인으로 대신함(반박).
- 재검토 2번 (crv --depth high --prompt-file, 3회째 — 마지막): F1 resolved · F2 rebuttal_accepted · F5 rebuttal_accepted · NEW1 resolved · F4 open (danger={None} 이면 tick 이 먼저 반환해 clear 가 안 지워짐 — 확인: assembly.py tick 의 `None in danger` 반환이 cut 고리 앞) · [B5-NEW2] 대답이 없으면 10초 뒤 다시 묻지 않음 high (확인: 두뇌 질문에 시간 제한이 없음 — 팔은 서 있음, 계획 문서 문구가 틀림) · [B5-NEW3] 그 팔에 집기 후보가 없으면 "응" 한 펴기가 시작 안 됨 high (확인: _pick_next 후보 고리 안에서만 _start_pick — 팔은 서 있음)
- 멈춤: crv 3번. 막는 지적 5 → 3. 사용자에게 보고, 커밋 안 함.
- 12/10 사용자 결정 "1번, 모두 고치기": 남은 3건을 고치고 Codex 는 더 돌리지 않음 (Claude만 확인). F4 — tick 이 손을 모를 때 일찍 끝나기 전에 cut 의 clear 를 지움 (test_an_unknown_hand_moment_waits_for_a_new_frame_again). NEW2 — 계획 문서 문구를 실제 동작(대답할 때까지 질문이 남음)으로 고침 (test_an_unanswered_question_keeps_the_arm_still). NEW3 — "응" 한 팔은 집기 후보와 상관없이 조각 없는 펴기 작업(kind "unfold")으로 마저 펴고, 펴다 선 팔이 남아 있으면 조립을 끝내지 않음 (test_yes_unfolds_even_with_no_piece_for_that_arm, test_the_assembly_does_not_end_with_a_half_unfolded_arm). 시험: B5 관련 묶음 566 통과 · xfail 2, 영향 파일 594 통과 (실패 1 = 원래 실패하는 측정값 시험).

## 2026-12-10 P38 손바닥 모델 손 위 건네기 + 조립 예외 (crv --depth high --uncommitted, 재검토 2번 --prompt-file)
- 첫 리뷰(19시쯤, 앞 세션): P1 2 · P2 3. 앞 세션이 F1~F4 코드를 고쳤고, 이 세션이 시험을 붙이고 재검토함.
- Claude 첫 판단: 모델이 없을 때도 첫 몇 화면이 "손바닥 모름" 으로 붙음(시험이 PC 의 모델 파일에 따라 달라짐) → palms_now 가 모델 찾기를 스레드 전에 동기로 하게 고침.
- [P38-F1] 손바닥 추론이 손 감지와 같은 스레드라 손 정지를 늦춤 | 버그 | high | Codex만 | 답: 반영(palm_loop 데몬 스레드, 0.3초 넘게 낡으면 모름) | Codex: 재검토1 resolved | 근거: test_detect_does_not_wait_for_a_blocked_palm_model 외 3
- [P38-F2] 놓기 직전 손을 뒤집어도 놓음 | 버그 | high | Codex만 | 답: 반영(palm_down) → 재검토1 open(결과 없음 · 낡음이 가림과 같음) → 반영(palm_unknown 거절) → 재검토2 open: hand_judge 가 손바닥 결과 시각을 버려, 손 감지 보고(0.5초 주기) 사이에는 0.3초 넘은 "손바닥 위" 로 열 수 있음 (runtime.py hand_judge · assembly._band_hand) | 근거: test_hand_ok_refuses_a_hand_turned_over_just_before_the_release, test_hand_ok_refuses_while_the_palm_result_is_late
- [P38-F3] 가까운 두 손이 서로의 손바닥을 가져감 | 버그 | medium | Codex만 | 답: 반영(윤곽 안 먼저) → 재검토1 open(둘 다 밖이면 순서) → 반영(거리순 전체 짝) | Codex: 재검토2 resolved | 근거: test_merge_pairs_nearby_hands_by_distance_not_by_order
- [P38-F4] E4 칸이 비는 순간을 놓쳐 3초 손 확인 없이 놓음 | 버그 | medium | Codex만 | 답: 반영(drop_blocked) → 재검토1 open(3초 다시 세는 중 칸을 안 봄) → 반영(dict, 놓을 때까지 매 화면 봄) → 재검토2 open: 그 팔이 danger · stopped 등으로 tick 에서 건너뛰는 화면의 재점유를 놓침 (assembly.py tick 보유 팔 고리) | 근거: 임시 시험으로 재현함(4.5초에만 danger → 6.2초에 놓음)
- [P38-F5] 모델 파일 models/hand3 (11MB) 가 .gitignore 에 걸려 저장소에 없음 (AGENTS.md 5번) | 설계 | medium | Codex만 | 답: 보류 | Codex: deferred
- [P38-F6] (재검토1 NEW) 손바닥 모델 단독 손을 MediaPipe 손 목록에 더해 손 정지 입력에 들어감 | 버그 | high | Codex만 | 답: 반영(더하지 않음 — 사용자 결정 "손 정지는 MediaPipe 그대로") | Codex: 재검토2 resolved | 근거: test_merge_never_adds_hands_mediapipe_did_not_find
- Claude만 찾은 것: 위 "첫 판단" 1건(반영).
- 시험: 지정 18개 파일 663 통과, test_overlay_v2 22 통과, ruff check 통과. 새 시험마다 고친 곳을 되돌리면 실패함을 확인.
- 멈춤: crv 3번. 막는 지적 4 → 2 (F2 high · F4 medium). 사용자에게 보고, 커밋 안 함.

## 열린 보류 (P38)
- [P38-F2] 손바닥 결과 신선도를 열기 직전에 다시 보지 않음 | 다시 볼 조건: 사용자 결정
- [P38-F4] 건너뛰는 화면의 전달 칸 재점유 | 다시 볼 조건: 사용자 결정
- [P38-F5] hand3 모델 파일 커밋 | 다시 볼 조건: 사용자 · 휘성 님 결정

## 2026-12-11 작업대 판독 속도 — 조각 자세 맞추기 (crv --depth medium --prompt-file 두 파일만, 재검토 0번)
- Claude 첫 판단: 막는 지적 없음. 참고 1건(side_assist.fit_shared_yaw 는 아직 전체 크기로 그림 — 측면 보조가 꺼져 있어 그대로 둠).
- [PS-F1] align 에서 평균 낸 뒤 옮기면 반올림이 달라 위치가 0.01mm 바뀔 수 있음 | 버그 | low | 발견: Codex만 | 답: 반영(옮긴 뒤 평균) | 근거: test_fit_same_as_full_size_render (고치기 전 149.98 ≠ 149.99 로 실패)
- [PS-F2] 새 시험이 최종 PieceFit 목록의 동일성을 보지 않음 | 시험 | low | 발견: Codex만 | 답: 반영(같은 시험 — 카메라 한 대. 두 대 · 화면 밖 · 카메라 뒤 입력은 넣지 않음)
- 시험: 관련 3개 파일 110 통과, ruff 통과, 고치기 전 코드와 비교 픽셀 400 · 맞춤 14 모두 같음 (1.66s → 0.36s).

## 2026-12-11 main 병합 충돌 풀기 (Thursday-merge, merge/main-into-scenario-1211) (crv --depth high --prompt-file, 재검토 2번)
- Claude 첫 판단: 막는 지적 못 찾음 (아래 F1 · F2 를 놓침).
- [MM-F1] 칸을 묻는 target 질문에 색만 대답하면 "○○ 줘" (건네기) 로 바뀜 | 버그 | high | 발견: Codex만 | 답: 반영 (조각을 묻는 "드릴까요" 질문만) | Codex: 재검토 1 open (출발 칸 질문) → 재검토 2 resolved | 근거: test_slot_question_* · test_source_slot_question_*
- [MM-F2] 정지 상태 · 조립 진행 질문이 이어 가기 · 다시 집기 · 대기 질문을 남김 | 버그 | high | 발견: Codex만 | 답: 반영 (질문 · resume · regrasp 버리고 gen 올림) | Codex: 재검토 1 open (결과 수거 전) → 재검토 2 resolved | 근거: test_status_question_*
- [MM-F3] pick_place.recheck() 가 집기 흐름에 연결 안 됨 | 설계 | medium | 발견: Codex만 | 답: 반박 (main 에서도 미연결, docs/plan/proposals/2026-12-09_212-real-test.md:16) | Codex: rebuttal_accepted | 보류
- [MM-F4] 말로 정지를 풀면 결과를 소리로 알리지 않음 | 버그 | medium | 발견: Codex만 | 답: 반영 (release aloud) | Codex: resolved | 근거: test_voice_release_result_is_spoken
- 보류: MM-F3 | 다시 볼 조건: camera_assist.wrist_align 을 켜기 전

- 2026-12-11 건너뜀: "다 했어" 대답에 맞춘 테스트 수정만 (Thursday-merge, 동작 변화 없음).
