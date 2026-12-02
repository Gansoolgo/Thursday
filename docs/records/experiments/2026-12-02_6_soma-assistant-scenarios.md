# 소마큐브 조수 대화·재계획 검증

- 날짜 2026-12-02
- 관련 Issue #6
- 환경 Windows, 프로젝트 가상환경, 검증된 두 격자 해답을 사용한 모의 관측

## 시연 순서

한방의 소마큐브 조립 계획 대화에서 “Thursday, 초록 조각부터 놓을래”를 입력한다. B가 닿는 1층 칸을 안내한다. 화면이 제안한 위치와 다른 관측을 주고, 실제 칸에서 이어갈 수 있는 경우에는 다음 수가 표시되는지 본다. 범위를 만족해도 공중에 놓인 경우에는 진행을 보류한다. “다른 칸에 놓았어” 또는 “초록 조각이 가려졌어”에는 어느 칸인지 묻는다. 모호한 상태에서 “놓았어요”만으로는 확정하지 않는다.

## 실행과 결과

- `.venv\Scripts\python.exe -m pytest -q tests/test_soma_assistant_scenarios.py` → `6 passed in 0.75s`
- `.venv\Scripts\python.exe -m ruff check spikes/soma_assistant_web.py tests/test_soma_assistant_scenarios.py` → `All checks passed!`

카메라에서 이어 붙일 입력은 조각 ID, 보정된 작업대 위치·방향, 관측 신뢰 여부다. 조립 격자 변환과 실제 카메라·로봇은 이번 시험에 포함되지 않았다.

후속 회귀 시험에서 형식이 깨진 JSON과 중복 좌표 각각을 넣었다. 두 경우 모두 단순 확인으로는 진행하지 않았고, 수정된 관측을 받으면 실제 칸을 기록해 다음 조각을 안내했다. 같은 pytest 명령으로 `10 passed in 0.85s`를 확인했다.
