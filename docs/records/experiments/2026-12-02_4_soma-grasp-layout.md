# 3D 집기 시뮬레이터 작업대·마커 배치 편집

2026-12-02 · Windows · Node.js · 관련 Issue #4, #129

팀의 `origin/feature/129-calib-health:config/camera_calibration.yaml`에서 DICT_4X4_50, 한 변 50mm, 마커 0~3 중심 좌표를 읽어 기본값으로 사용했다. 화면의 원점은 팀 좌표계의 마커 0 중심이며, 그림에서는 원점과 매트 모서리를 일치시켰다. 팀 보정 파일의 픽셀 변환은 매트 평면에 대해 기록됐다.

PowerShell에서 Node.js 검증을 실행해 모의 DOM 및 캔버스에서 작업대 폭 650mm, 마커 2의 X 540mm, 왼팔 높이 18mm 변경과 JSON 저장 결과를 확인했다.

```text
PASS: resize, marker edit, arm height edit, JSON export
```

브라우저 실화면, 실시간 마커 검출, 카메라 3D 보정과 실물 팔은 미시험이다.
