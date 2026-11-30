# HP60C 깊이 카메라 — Windows에서 컬러 + 깊이 받기 (spike, #37)

> **📌 3줄 요약**
> - HP60C를 Windows 노트북에서 Python으로 **컬러 640×480 + 깊이 640×480(mm)** 받는 코드입니다. 11/27 시험: 약 10 fps.
> - 제조사 SDK는 독점 라이선스라 **저장소에 없습니다.** 아래 1~2단계로 각자 받아서 빌드합니다 (처음 한 번 약 30분).
> - 깊이가 필요 없고 **컬러만** 보려면 SDK 없이 `camera_view.py`만 쓰면 됩니다.
>
> 시험 기록: [2026-11-27_37_hp60c-windows.md](../../docs/records/experiments/2026-11-27_37_hp60c-windows.md) · 결정: [D-15](../../docs/plan/decisions.md)

## 구조

```
HP60C ─USB─▶ AngstrongCameraSdk.dll ─▶ hp60c_bridge.exe ─▶ 공유 메모리 "Local\hp60c_frames" ─▶ Python (hp60c_reader.py)
```

일반 웹캠 방식(OpenCV `VideoCapture`)으로는 **컬러만** 나오고 깊이는 안 나옵니다. 깊이는 제조사 SDK를 거쳐야 해서, C++ 프로그램(bridge)이 SDK에서 받아 공유 메모리에 쓰고 Python은 그걸 읽습니다.
bridge 코드는 외부 저장소 `th2102da/hp60c-camera`(MIT, Linux용)를 Windows로 옮긴 것입니다.

| 파일 | 하는 일 |
|---|---|
| `bridge_win.cpp` | SDK → 공유 메모리 (C++) |
| `make_def.py` | SDK DLL에서 연결용 `.lib` 재료 만들기 (제조사가 `.lib`를 안 줌) |
| `build.ps1` | 빌드 한 번에 |
| `hp60c_reader.py` | Python에서 `rgb, depth = cam.read()` (`index=1`이면 1번 카메라) |
| `depth_camera.py` | 두 대 보기·간섭 측정·결과 비교, `read_frames(cam_id)` (#37) |
| `view_rgbd.py` | 컬러·깊이 나란히 보기, 마우스 위치 거리(mm) |
| `camera_view.py` | **SDK 없이** 컬러만 보기 + 판 모서리 클릭으로 설치 위치 맞추기 |

## 처음 한 번: 준비

### 1단계. SDK 헤더 (4개 파일)
- **공개 드라이브에서 받을 수 있습니다 (11/27 확인, private 저장소 권한 필요 없음).**
  2단계와 같은 Yahboom 드라이브의 `0.VM_File/5.DataSheet/demo.zip` (약 27MB) 안
  `windows/libs/include/` 의 `as_camera_sdk_api.h`, `as_camera_sdk_def.h`, `common.h`, `Logger.h` 를
  **`spikes/hp60c/sdk_include/`** 에 넣습니다. (Windows판 헤더라 DLL과 버전도 맞음)
- 또는 `th2102da/hp60c-camera`(private) 저장소의 `sdk/libs/include/` 를 써도 됩니다.
- `sdk_include/`는 `.gitignore`로 제외되어 있어 실수로 커밋되지 않습니다.

### 2단계. Windows SDK (뷰어에 들어 있음)
1. 판매처(Yahboom) 공유 드라이브 `E41_NUWA_HP60C_DepthCamera` → `0.VM_File/7.SoftWare/Windows Software.zip` (129MB)을 받습니다.
   (드라이브 링크: [Yahboom HP60C GitHub](https://github.com/YahboomTechnology/Nuwa-HP60C-Depth-Camera)의 `Annex_Download_Link.txt`)
2. **영어로만 된 경로**에 풉니다: `C:\hp60c`. 안의 `.7z`도 같은 곳에 풉니다 (반디집·7-Zip, 또는 PowerShell의 `tar -xf 파일.7z`. Git Bash의 `tar`는 7z를 못 풂).
   → `C:\hp60c\RelWithDebInfo\AngstrongCameraSdk.dll` 이 생기면 됩니다.
   SDK가 한글·중국어 경로를 싫어합니다.
3. (선택) `AngstrongViewer.exe`로 깊이가 나오는지 먼저 확인. 서명 없는 프로그램이라 백신 검사 권장.

### 3단계. C++ 빌드 도구
```powershell
winget install --id Microsoft.VisualStudio.2022.BuildTools --source winget --override "--wait --passive --norestart --add Microsoft.VisualStudio.Workload.VCTools --add Microsoft.VisualStudio.Component.VC.Tools.x86.x64 --add Microsoft.VisualStudio.Component.Windows11SDK.26100"
```
약 2~6GB, 10~20분. 관리자 권한 창이 뜨면 "예".

### 4단계. 빌드
```powershell
cd spikes\hp60c
.\build.ps1
```
결과: `C:\hp60c\bridge\hp60c_bridge.exe` (+ 필요한 DLL·설정 파일 복사)

## 쓸 때마다

1. **터미널 A** — bridge 켜 두기
   ```powershell
   C:\hp60c\bridge\hp60c_bridge.exe C:\hp60c\bridge\configurationfiles
   ```
2. `No device found` 가 나오고 `Streaming started` 가 안 나오면 → **HP60C를 뽑았다가 다시 꽂기.**
   Windows SDK가 이미 꽂혀 있던 카메라를 **가끔** 못 찾습니다. 다시 꽂으면 그 순간 감지합니다 (11/27: 첫 실행은 다시 꽂아야 했고, 두 번째 실행은 바로 잡힘).
3. **터미널 B** — 보기
   ```powershell
   cd spikes\hp60c
   python view_rgbd.py          # 카메라를 거꾸로 달았으면 --flip
   ```
   파랑 = 가까움, 빨강 = 멂, 검정 = 깊이 없음. `s` 저장, `q`/ESC/X 종료.

코드에서:
```python
from hp60c_reader import CameraReader

with CameraReader() as cam:
    rgb, depth, fid = cam.read_blocking()
    # rgb: BGR uint8 (480, 640, 3) / depth: uint16 mm (480, 640), 0 = 깊이 없음
```

## 카메라 2대 (#37)

bridge가 카메라를 **최대 2대**까지 열고, 카메라마다 공유 메모리를 따로 둡니다.

| 번호 | 공유 메모리 | Python |
|---|---|---|
| 0번 | `Local\hp60c_frames` (1대일 때와 같음) | `CameraReader()` 또는 `read_frames(0)` |
| 1번 | `Local\hp60c_frames_1` | `CameraReader(index=1)` 또는 `read_frames(1)` |

- 번호는 **USB 포트로 고정**합니다 (권장: **0번 = 상단, 1번 = 측면**). `hp60c_ports.example.txt`를 `C:\hp60c\bridge\hp60c_ports.txt`로 복사하고, 내 PC의 포트 위치로 고칩니다.
  ```
  0=PCIROOT(0)#PCI(1400)#USBROOT(0)#USB(3)#USB(4)#USB(4)
  1=PCIROOT(0)#PCI(1400)#USBROOT(0)#USB(3)#USB(4)#USB(3)
  ```
  - 포트 위치는 bridge 창의 `port: ...` 줄에 나옵니다. 표에 없는 포트에 꽂으면 `To pin this camera, add to hp60c_ports.txt: 1=...` 줄이 나오니 그대로 복사하면 됩니다.
  - 표가 없거나 표에 없는 포트면 예전처럼 **꽂은 순서**로 번호를 받습니다.
  - **케이블을 다른 구멍에 꽂으면 포트 위치가 바뀝니다.** 꽂는 자리를 정해 두고 테이프로 표시하세요.
  - bridge 시작할 때 `Port map:`과 `cam0 <- ...` 줄로 표를 제대로 읽었는지 확인할 수 있습니다.
- 한 대가 뽑히면 **그 카메라만** 닫히고 나머지는 계속 돕니다. 다시 꽂으면 같은 번호로 다시 열립니다.
- 꽂혀 있는데 `cam1 -`(안 열림)로 나오면: 그 카메라를 다시 꽂고, 그래도 안 되면 **bridge를 껐다 다시 실행**하세요 (11/27: 다시 꽂아도 SDK가 못 알아챈 적이 있고, 재실행하면 두 대 모두 잡힘).
- bridge는 같은 카메라를 두 번 열지 않도록 USB 포트 위치로 구분합니다 (같은 카메라를 다시 열면 Windows가 원래 스트림을 끊음).
- 1대만 쓰려면: `hp60c_bridge.exe <configurationfiles> 1`
- **USB 대역폭:** HP60C는 USB 2.0이라 한 허브에 카메라를 몰면 느려질 수 있습니다 (#83: 손목 카메라가 2.6 fps로 떨어진 적 있음). 바꾼 배치에서는 bridge 창의 fps를 꼭 확인하세요.
- **최종 배치 (시연 PC):** 7포트 유전원 허브에 HP60C 2대 + 로봇팔 2대 + 손목 카메라 2대. **시연 PC의 포트 표는 신재석 님이 설정**합니다. 다른 PC(개발용)의 표는 각자 시험용으로만 씁니다.

```powershell
cd spikes\hp60c
python depth_camera.py view                 # 두 대 나란히 (위: 0번, 아래: 1번), 카메라별 fps. s: 저장
```

### 간섭 시험 순서

구조광 카메라 두 대가 같은 곳을 비추면 깊이에 구멍·떨림이 생길 수 있습니다. 같은 영역(ROI)을 한 대일 때와 두 대일 때 비교합니다.

1. **0번(상단)만 꽂고** bridge 실행
2. 작업대 영역을 정해서 측정. 컬러 화면에서 **점을 찍어 다각형**으로 고릅니다 (왼쪽 클릭 추가, 오른쪽 클릭·Backspace 되돌리기, ENTER 완료, ESC 취소). 마지막 줄에 `--roi x1,y1,x2,y2,...`가 나오니 적어 두기
   ```powershell
   python depth_camera.py measure --cam 0 --label single --pick-roi
   ```
3. **1번(측면)을 꽂음** → bridge 창에 `cam1 streaming started`가 나오면
   ```powershell
   python depth_camera.py measure --cam 0 --label dual --roi <2번에서 나온 값>
   ```
4. 반대로도: 1번 기준으로 같은 순서 (0번을 뽑은 상태로 1번만 → 0번 추가)
5. 비교
   ```powershell
   python depth_camera.py compare logs\hp60c\cam0_single_<시각>.json logs\hp60c\cam0_dual_<시각>.json
   ```

| 지표 | 뜻 |
|---|---|
| `hole_ratio` | ROI 안 깊이 없음(0) 비율, 프레임 평균. **간섭의 핵심 지표** |
| `hole_ratio_max` | 가장 나빴던 프레임의 구멍 비율 |
| `mean_depth_mm` | 유효 픽셀 평균 깊이. 두 대일 때 크게 바뀌면 값이 틀어진 것 |
| `temporal_noise_mm` | 떨림: 80% 이상 프레임에서 유효한 픽셀의 시간 표준편차 평균 |
| `stable_pixel_ratio` | 80% 이상 프레임에서 유효했던 픽셀 비율 |
| `fps` | 측정 중 받은 프레임 속도 |

결과 JSON은 `logs/hp60c/`(Git 제외)에 저장됩니다. 숫자는 실험 기록과 `results-m1.md`에 옮깁니다.

## 컬러만 볼 때 (SDK 필요 없음)
```powershell
python camera_view.py --list                    # HP60C 번호 찾기 (장치 이름 "ASJ ZNX_NVT")
python camera_view.py --cam 1 --board 900x600   # 판 크기 mm
```
- **DSHOW 방식으로 열면 검은 화면**이고 MSMF로 열어야 나옵니다 (코드에 반영됨).
- 해상도를 지정하면 안 나옵니다. 기본값(640×642)으로 둡니다.

## 카메라 설치 위치 계산
`spikes/camera_placement/`
- `camera_height.py` — 정면(상부) 카메라 높이별 시야·사각지대. 결과: A2 판 약 50cm, A1 판 약 65~70cm
- `side_camera.py` — 측면 카메라 위치. 결과: 정면 60~70cm일 때 측면 높이 40~50cm, 판에서 30~40cm 밖, 약 25~30° 내려다보기

시야각만 판매처 값이고 나머지(손 높이 25cm, 팔 높이 40cm 등)는 가정입니다.

## 공유 메모리 레이아웃
`th2102da/hp60c-camera`(Linux)와 같고, 헤더의 `_pad` 자리(오프셋 28)를 **쓰기 순번 `seq`** 로 씁니다.
bridge는 쓰기 전에 홀수, 다 쓴 뒤 짝수로 올리고, reader는 복사 앞뒤 `seq`가 같고 짝수일 때만 받아들입니다 (쓰는 도중 섞인 프레임 방지).

## 주의
- **카메라는 한 프로그램만** 쓸 수 있습니다. bridge·뷰어·`camera_view.py`를 동시에 못 씀.
- 프로그램이 멈춰 카메라를 계속 잡고 있으면: 작업 관리자에서 python을 끄고 카메라를 다시 꽂기.
- 아직 안 된 것: 다시 꽂지 않고 연결, 두 대 동시 연결과 적외선 간섭 **실측** (코드는 있음, 위 "카메라 2대").
- SDK 헤더는 Linux판(2023-03), DLL은 Windows판(v1.2.13)입니다. 지금 쓰는 함수는 문제없었지만 다른 기능을 쓸 때는 구조 차이를 확인하세요.
