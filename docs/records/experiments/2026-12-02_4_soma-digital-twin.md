# SO-101 두 대와 매트의 3D 배치 검증

2026-12-02 · Windows · Node.js · 관련 Issue #4, #69

기존 `app/ui/arm3d`의 SO-101 메시, 관절 연결, three.js를 오프라인 HTML에 묶었다. 매트 600 × 450mm, 베이스 중심의 좌우 차이 410mm, 팀 ArUco 마커 배치를 기본값으로 사용했다. 베이스 앞뒤·높이·방향 및 초기 관절각은 모의값이다. 마커는 위치와 외곽 크기만 표시한다.

- `.venv\Scripts\python.exe spikes/build_soma_digital_twin.py` → `outputs/soma_digital_twin.html` 생성.
- `.venv\Scripts\python.exe -m ruff check spikes/build_soma_digital_twin.py` → `All checks passed!`.
- Node.js에서 스크립트 구문과 실제 Three.js 장면 객체를 확인했다. WebGL 렌더러는 모의로 대체했다. 출력은 `PASS: SO-101 meshes, 410 mm spacing, joint motion, layout JSON import`.

브라우저 렌더링, 실물 관절값 동기화, 충돌, 자동 경로 검증은 시험하지 않았다.

후속 사진 반영에서 책상 상판과 매트를 분리했다. 마커 0 중심에서 매트의 왼쪽·앞쪽 가장자리까지 35mm로 가정했다. 팔 베이스의 작업대 좌표 X는 60/470mm로 간격 410mm를 유지하고, Y −100mm, Z −3mm를 모의값으로 설정했다. Node.js의 Three.js 장면에서 네 마커 외곽이 매트 안에 있고 두 베이스 원점이 매트 밖 상판 높이에 있는지 확인했다.

```text
PASS: markers inside mat, arm bases on desk outside mat, 410 mm, editable inset
```
