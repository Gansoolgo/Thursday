# 소마큐브 촬영 자료 입고 검사

- 날짜 2026-12-01
- 작성자 Codex
- 관련 Issue #4

## 목적과 환경

Windows 로컬 Python 환경에서 팀 촬영 세션의 파일 경로와 프레임 참조를 검사한다. 임시 빈 파일로 참조 관계만 테스트했다.

## 방법과 결과

- `.venv\Scripts\python.exe -m ruff check spikes/soma_grasp_intake.py` → `All checks passed!`
- `.venv\Scripts\python.exe spikes/soma_grasp_intake.py spikes/soma_grasp_capture.template.json` → RGB·마스크 쌍 0개 및 미입력 항목 표시, 종료 코드 1.
- PowerShell에서 임시 세션을 생성한 Python 검증 스크립트를 `.venv\Scripts\python.exe -B -`에 전달했다. 정상 참조 한 쌍, 마스크 누락 및 잘못된 집기 프레임 참조를 검사했다. 결과 `PASS: valid references, missing mask, broken attempt frame link`.

## 확인 필요

팀 촬영 세션이 들어오면 이미지·마스크 내용, 좌표 보정 오차와 실측 집기 결과를 확인한다.
