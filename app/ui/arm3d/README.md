# app/ui/arm3d — 3D 팔 컴포넌트 (Issue #69)

Streamlit 커스텀 컴포넌트입니다. 화면(views.py)이 관절값만 넘기면, 장면을 새로 만들지 않고 관절만 돌려서 **실제 팔을 따라 움직입니다.**
인터넷 없이 돌도록 three.js 를 이 폴더에 넣었습니다 (완전 오프라인 원칙).

| 파일 | 내용 | 출처 · 라이선스 |
|---|---|---|
| `index.html` | 컴포넌트 화면 (관절 · 링크 값은 so101.urdf) | 이 레포 |
| `so101_lowpoly.json` (약 350 KB) | SO-101 STL 메시를 2.5 mm 격자로 합쳐 줄인 것 (꼭짓점 mm · 삼각형 번호) | 원본 SO-ARM100 (TheRobotStudio), onshape-to-robot 으로 만든 so101.urdf — 라이선스 (확인 필요, 원본 레포는 Apache-2.0 로 알고 있음) |
| `vendor/three.min.js` (r128) | 3D 그리기 라이브러리 | three.js — MIT |
| `vendor/OrbitControls.js` (0.128.0) | 마우스로 돌리기 · 확대 | three.js examples — MIT |

로봇 제어에는 쓰지 않습니다 (보기 전용).
