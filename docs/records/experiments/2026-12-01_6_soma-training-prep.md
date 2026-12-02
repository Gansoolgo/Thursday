# 소마큐브 학습 자료 준비 검증

- **날짜** 2026-12-01
- **작성자** Codex
- **관련 Issue** #6 참고
- **결과** 합성 자료 생성 및 검증 완료. 모델 학습은 미실행.

## 1. 목적

쌓기 순서를 대화 예제로 바꾸고, 평가에 같은 해답 그룹이 섞이지 않는지 확인한다.

## 2. 환경

Thursday Windows 노트북의 기존 Python 환경 및 Node.js. 모델·GPU·로봇은 실행하지 않았다.

## 3. 방법

`node -`에서 시뮬레이터 해답과 쌓기 순서를 버전 2 JSON으로 저장했다.

```powershell
.venv\Scripts\python.exe -m spikes.soma_training outputs/soma_training/source.json outputs/soma_training
.venv\Scripts\python.exe -m spikes.soma_lora --help
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe -m pytest -q
```

학습과 평가 사이에 해답 그룹과 관측 입력이 중복되지 않는지 확인했다. 예제의 목표 칸을 원본 배치와 대조하고, 가림·모호·위치 불일치의 판단과 모의 토크나이저의 답변 마스크를 검사했다.

## 4. 결과

- 학습 216그룹 2,592개, 평가 24그룹 288개. 여섯 상황 각 480개.
- Ruff 통과. pytest 463개 통과, 3개 건너뜀, 2개 실패.

## 5. 잘 안 된 것과 원인

pytest는 기존 환경에서 `ModuleNotFoundError: No module named 'cv2'`와 `ModuleNotFoundError: No module named 'serial'`로 실패했다. 기존 환경에는 학습 패키지와 원본 Phi 체크포인트가 없어 실제 학습·실제 토크나이저 검증은 미실행이다.

## 6. 결론

모델 성능을 기록하기 전에 별도 학습 환경에서 한 단계 실행과 전후 비교가 필요하다.
