# 장비 사양 (Issue #2)

> **📌 3줄 요약**
> - 개발·시연에 쓸 장비의 **실제 사양**을 적은 표입니다. 다른 기술 검증(#3·#6·#29·#30)의 전제 조건입니다.
> - 노트북 값은 Windows 명령으로 읽은 결과입니다. 실물을 봐야 아는 칸은 `(확인 필요)`로 남겼습니다.
> - 확인 방법: 팀원 1명이 이 표를 실물과 대조합니다.
>
> 관련: [Issue #2](https://github.com/Gansoolgo/Thursday/issues/2) · [results-m1.md](../records/m1/results-m1.md) · [materials.md](materials.md)

---

## 1. 노트북 (신재석, 2026-11-27 확인)

| 항목 | 값 | 확인 방법 |
|---|---|---|
| 모델 | LENOVO 21SK | `Win32_ComputerSystem` |
| CPU | Intel Core Ultra 5 225H (14코어 / 14스레드) | `Win32_Processor` |
| RAM | 15.5 GB (Windows 표시값, 16 GB 장착으로 보임) | `Win32_ComputerSystem` |
| 저장공간 | WD PC SN5000S 512 GB NVMe — C: 여유 306 GB | `Win32_DiskDrive`, `Get-PSDrive` |
| Windows | Windows 11 Pro 10.0.26300 (빌드 26300) | `Win32_OperatingSystem` |
| GPU (iGPU) | Intel(R) Graphics, 드라이버 32.0.101.8801 | `Win32_VideoController` |
| NPU | Intel(R) AI Boost, 드라이버 32.0.100.4778 | 장치 관리자(`Get-PnpDevice`) |
| OpenVINO 장치 목록 | ✅ **`['CPU', 'GPU', 'NPU']` 모두 보임** — CPU: Intel Core Ultra 5 225H / GPU: Intel(R) Graphics (iGPU) / NPU: Intel(R) AI Boost (OpenVINO 2026.4.1) | `python -c "import openvino as ov; print(ov.Core().available_devices)"` (프로젝트 `.venv`) |
| Python | 3.12.10 (프로젝트 `.venv`). 3.13·3.14도 설치돼 있으나 프로젝트는 3.12 | `py -0p` |
| 내장 카메라 | Integrated Camera, Integrated IR Camera. 앱은 쓰지 않는다 (손짓 카메라 꺼짐, `config/hanbang_v2.yaml` `gesture.camera: none`) | 장치 관리자 |
| 내장 마이크 | 마이크 배열 (디지털 마이크용 인텔 스마트 사운드 기술) | 장치 관리자 |
| 스피커 | Realtek(R) Audio. 앱이 할 말을 소리로 낼 때 쓴다 | 장치 관리자 |
| USB 컨트롤러 | USB4 호스트 라우터 있음 | 장치 관리자 |
| USB-A / USB-C 포트 개수 | **USB-A 2개 · USB-C 2개** | 실물 (신재석 확인) |
| USB 허브 | **USB 3.0 7포트 유전원 허브 1개 (구매 완료)** | 신재석 확인 |
| 남는 M.2 슬롯 | (확인 필요) — 기록만, 분해하지 않음 | 제조사 사양서 |

> 추론 장치 배정 (`config/devices.yaml` `inference`): 계획 LLM · 음성 인식은 iGPU, 손바닥 분할(hand3)은 CPU다. 조각 분할(`soma_seg`)은 배정이 없어 코드 기본값인 CPU로 돈다. NPU는 기본값으로 쓰지 않는다 ([architecture.md 2장](../architecture.md#2-장치-배치)).
>
> 동시 연결 계획: 로봇 2대 + Pico 2 W 1개 + HP60C 2대 + 손목 카메라 1~2대 + 마이크.
> ⚠️ **USB 3.0 허브라도 USB 2.0 장치끼리는 허브 안에서 480Mbps 한 줄을 나눠 씁니다.** HP60C와 32×32 UVC 카메라는 USB 2.0이라, 카메라를 한 허브에 다 꽂으면 영상이 끊길 수 있습니다.
> → (안) **카메라는 노트북 포트에 직접 나눠 꽂고, 허브에는 로봇 2대·마이크처럼 대역폭이 작은 장치**를 꽂습니다. 실제로 끊기는지는 #37·#30에서 확인합니다.

## 2. SO-101 로봇팔

| 항목 | 값 |
|---|---|
| Leader 수량 | **2대** (신재석 확인, 11/27) |
| Follower 수량 | **2대** — 양팔 사용 (D-14, #40). 이름: **팔로워암 1** (`follower_1`, 시리얼 5B3D041258) · 팔로워암 2 (`follower_2`). 리더도 리더암 1·2 (`leader_1`·`leader_2`). **리더암 1** = 시리얼 5AAF218987, 같은 CH343 칩, 꽂았을 때 **COM7** (11/27). **팔로워암 2** = 시리얼 5B3D044237 (COM9), **리더암 2** = 시리얼 5B90149145 (COM8). 리더·팔로워는 보드가 같아 **모터 전압(`Present_Voltage`)으로 구분**: 팔로워 12.2~12.4V, 리더 5.2~5.3V (11/27 측정). 4대 모두 모터 ID 1~6 응답(모델 777) 작업대 왼쪽·오른쪽(A·B) 배치는 매트 배치 때 정함 |
| 모터 상태 | (확인 필요) |
| 전원 어댑터 | 두 종류: **12V 2A**, **5V 3A** (어댑터 라벨, 신재석 확인). ⚠️ **리더·팔로워에 맞는 어댑터가 다름** — 아래 주의 참고 |
| USB 직렬 칩 이름 (장치 관리자 "포트(COM & LPT)") | **WCH CH343** — 장치 이름 `USB-Enhanced-SERIAL CH343`, VID_1A86 PID_55D3, 드라이버 wch.cn (Windows가 자동 인식, 따로 설치 안 함). **팔로워암 1**을 노트북에 직접 꽂았을 때 **COM6** (11/27, 시리얼 번호 5B3D041258). Windows는 **보드 시리얼 번호마다 COM 번호를 기억**해서, 같은 노트북에서는 USB 구멍을 바꿔도 번호가 같았음 (11/27·11/30 확인). 다른 노트북에서는 번호가 다름 → [6장](#6-연결-방법-팀-공용) 명령으로 확인 |

> **팔로워 신호선은 Pico 2 W를 거친다.** 노트북 USB → Pico 2 W(가상 COM 3개: 팔로워 1 버스 · 팔로워 2 버스 · 제어) → UART → 서보 기판 → 모터 순서다. Pico가 비상 정지를 맡는다. 서보 기판 점퍼가 A인 동안 노트북은 기판 USB로 팔로워를 못 쓰고 Pico 포트로 쓴다. 이 장과 6장의 시리얼 번호 · COM 번호는 기판 USB를 노트북에 직접 꽂았을 때(점퍼 B) 값이다. 배선 · 동작은 [firmware/pico_estop/README.md](../../firmware/pico_estop/README.md). 리더암은 Pico를 거치지 않는다.

> ⚠️ **어댑터를 바꿔 꽂지 않기.** SO-101 모터(Feetech STS3215)는 7.4V용과 12V용이 있습니다. 보통 **팔로워(12V 모터) = 12V 어댑터, 리더(7.4V 모터) = 5V 어댑터**입니다. 12V를 7.4V 모터에 넣으면 모터가 상할 수 있습니다.
> - 팔로워 제어 보드에 **DC 9~12.6V** 표시 (신재석 확인, 11/27) → **팔로워 = 12V 2A 어댑터**와 맞음
> - 리더 쪽: (확인 필요) — 리더 보드 표시와 리더 모터 스티커(7.4V인지). 보드 표시는 보드가 받는 전압이라, 모터 전압은 모터 스티커로 따로 확인
> - 확인되면 어댑터와 팔 양쪽에 **같은 색 테이프로 표시** (예: 12V·팔로워 = 빨강, 5V·리더 = 파랑)

## 3. 카메라

| 항목 | 값 |
|---|---|
| 거치 카메라 | HP60C 깊이 카메라 2대 (D-15) — 위 카메라(화면 이름 '정면') 1대 · 측면 카메라 1대. 상세는 #37 |
| 손목 카메라 | **팔로워에 달려 있음.** 집기에는 기본값으로 쓰지 않는다 (`camera_assist` 모두 꺼짐 = 위 카메라만으로 집기). 손목 카메라 화면 · 녹화에 쓰고, 켜면 집기 직전 위치를 다시 재는 데 쓴다. 장치 이름 **`icspring camera`** (USB UVC, VID_32E6 PID_9211, Windows 기본 드라이버). **마이크 내장** — Windows에 `마이크(2- icspring camera)`로 잡힘. `lerobot-find-cameras opencv`로 **640×480 YUY2** 영상 읽기 확인 (fps는 0으로 표시돼 미확인). 노트북 내장 카메라가 0번이라 **손목 카메라는 1번**이었음 (11/27, 1대만 꽂았을 때). 참고: SO-ARM100 공식 저장소는 모델을 하나로 정하지 않고 **32×32mm USB(UVC) 카메라 모듈, 720p·30fps 이상**을 권장 (추천 예: innomaker 32×32 USB 모듈). 손목 마운트 STL도 저장소 `Optional/`에 있음 (SO-101용: `Wrist_Cam_Mount_32x32_UVC_Module`, `SO101_Wrist_Cam_Hex-Nut_Mount_32x32_UVC_Module`) |
| 고정 거치대 | (확인 필요) |

## 4. 마이크 · 스피커

| 항목 | 값 |
|---|---|
| 마이크 | 노트북 내장 마이크 배열로 먼저 시험(#29). **USB 마이크 구매 완료** — 모델: (확인 필요) |
| 주의 | 손목 카메라마다 마이크가 하나씩 잡힘 → 음성 인식(#29)에서 **쓸 마이크를 이름으로 지정**해야 엉뚱한 마이크로 듣지 않음 |
| 스피커 | 노트북 내장. 앱의 음성 응답(TTS)에 쓴다 |

## 5. Raspberry Pi 5 (확장 대비 기록만, D-05)

| 항목 | 값 |
|---|---|
| 보유 수량 | 있음 (신재석 확인). 정확한 수량: (확인 필요) |
| RAM | (확인 필요) |

## 6. 연결 방법 (팀 공용)

> 누가, 어느 노트북에서 해도 같은 결과가 나오게 하는 방법입니다. 11/30 신재석 노트북에서 확인했습니다.
> 실험 기록: [2026-11-30_40_bimanual-teleop.md](../records/experiments/2026-11-30_40_bimanual-teleop.md)

### 6-1. 장치를 구분하는 방법

| 장치 | 구분 기준 | 어느 구멍에 꽂나 |
|---|---|---|
| 팔 4대 (리더암 1·2, 팔로워암 1·2) | **보드 시리얼 번호** (아래 표) | **아무 구멍** |
| 손목 카메라 2대 | 시리얼 번호가 **없음**, 이름도 둘 다 `icspring camera` → **꽂은 구멍 위치**로만 구분됨 | **정한 허브 구멍** |
| 거치 카메라(HP60C) 2대 | 1대만 시리얼 있음 (`510550000000100`), 1대는 없음 → bridge의 **포트 표**(`hp60c_ports.txt`, #84)로 번호 고정 (0번 = 위 카메라(화면 이름 '정면'), 1번 = 측면) | 지금은 박휘성 노트북에 따로 연결 (#37). 이 허브로 옮길 때 6-2 표에 추가 |

| 팔 | 시리얼 번호 | 보정 id (`config/calibration/`) | 전원 | 신재석 노트북 COM |
|---|---|---|---|---|
| 팔로워암 1 | `5B3D041258` | `follower_1` | 12V 2A | COM6 |
| 팔로워암 2 | `5B3D044237` | `follower_2` | 12V 2A | COM9 |
| 리더암 1 | `5AAF218987` | `leader_1` | 5V 3A | COM7 |
| 리더암 2 | `5B90149145` | `leader_2` | 5V 3A | COM8 |

| 손목 카메라 | 집게로 알아보기 | 허브 구멍 |
|---|---|---|
| 팔로워암 1 | **회색** 집게 | 테이프 "팔로워1 카메라" (허브 안쪽 하위 허브 4번) |
| 팔로워암 2 | **노란 고무** 낀 집게 | 테이프 "팔로워2 카메라" (허브 1번) |

### 6-2. 구멍 배정표 (테이프로 표시)

카메라는 시리얼이 없어서 **꽂은 구멍이 곧 이름**입니다. 사람마다 구멍을 따로 정하면 겹치므로 **이 표 하나만** 씁니다. 바꾸려면 이 표를 PR로 고칩니다.

7포트 허브는 안에 허브가 하나 더 들어 있습니다 (Windows 위치 `…허브.4.N` = 안쪽 하위 허브 N번).

| 구멍 | 테이프 | 꽂는 것 | Windows 위치 끝부분 (참고) |
|---|---|---|---|
| 노트북 USB 하나 | — | 7포트 허브 | — |
| 허브 1번 | 팔로워2 카메라 | 팔로워암 2 손목 카메라 (노란 고무) | `…허브.1` |
| 허브 안쪽 4번 | 팔로워1 카메라 | 팔로워암 1 손목 카메라 (회색) | `…허브.4.4` |
| 나머지 (허브 2·3번, 안쪽 1·2·3번) | — | 팔 4대 (아무 순서), 1구멍 남음 | — |

- 허브는 노트북 왼쪽·오른쪽 어느 구멍에 꽂아도 됩니다 (11/30 둘 다 확인). 다만 노트북마다 **처음 한 번은** 손목 카메라를 사진으로 확인합니다.
- **거치 카메라(HP60C)는 아직 이 표에 없습니다.** 지금은 박휘성 노트북에 따로 연결해 시험 중입니다 (#37·#84). 한 노트북으로 합칠 때 자리를 정해 이 표에 추가합니다. 참고: 11/30 시험에서 HP60C를 허브에 같이 꽂으면 손목 카메라가 2.6 fps로 떨어졌고, HP60C를 노트북 구멍에 직접 꽂으니 24.7 fps였습니다 (실험 기록 4장) → 위 카메라 HP60C는 노트북 구멍을 권장.

### 6-3. 꽂는 순서

1. **전원부터.** 팔로워 = 12V 2A (보드에 DC 9~12.6V), 리더 = 5V 3A. **바꿔 꽂지 않기** (2장 주의).
2. 7포트 **유전원 허브** 전원을 켜고 노트북에 연결합니다.
3. 6-2 표대로 카메라를 **테이프 구멍**에, 팔 4대는 남는 구멍에 꽂습니다.

### 6-4. 처음 쓰는 노트북에서 한 번

```powershell
# 1) 패키지 설치 (Thursday 폴더, venv 켠 상태)
python -m pip install -r requirements.txt

# 2) 팀 보정 값 복사 (config/calibration/README.md)
#    v2 앱이 켤 때 없는 파일을 자동으로 복사하는지는 (확인 필요). lerobot 명령을 직접 쓸 때는 필요
Copy-Item -Recurse -Force config\calibration\* "$env:USERPROFILE\.cache\huggingface\lerobot\calibration\"

# 3) 어느 COM 이 어느 팔인지 (읽기만 함, 팔 안 움직임)
python -c "from serial.tools import list_ports; n={'5B3D041258':'팔로워암 1 (follower_1)','5B3D044237':'팔로워암 2 (follower_2)','5AAF218987':'리더암 1 (leader_1)','5B90149145':'리더암 2 (leader_2)'}; [print(p.device, '=', n.get(p.serial_number, '모르는 장치 ' + str(p.serial_number))) for p in list_ports.comports()]"
```

출력 예 (신재석 노트북, 11/30):
```
COM6 = 팔로워암 1 (follower_1)
COM7 = 리더암 1 (leader_1)
COM8 = 리더암 2 (leader_2)
COM9 = 팔로워암 2 (follower_2)
```

4) **손목 카메라 확인**: v2 앱의 손목 카메라 화면(화면 이름 '로봇팔 1 · 로봇팔 2') 또는 `lerobot-find-cameras opencv`로 사진을 보고 **노란 고무 집게가 보이면 팔로워암 2**. 카메라 번호(0, 1, 2…)는 노트북마다·꽂는 순서마다 달라지므로 사진으로 고릅니다. 같은 노트북에서 같은 구멍에 계속 꽂으면 그다음부터는 그대로입니다.

5) **HP60C를 쓰는 노트북이면**: `spikes/hp60c/hp60c_ports.example.txt`를 `C:\hp60c\bridge\hp60c_ports.txt`로 복사하고, bridge 창에 나오는 `port: …` 값으로 **0 = 위 카메라(화면 이름 '정면'), 1 = 측면**을 적습니다 (#84, `spikes/hp60c/README.md`). 포트 위치는 노트북마다 다릅니다.

### 6-5. 쓰기

- **v2 앱** (바탕화면 앱, 설치와 켜는 법은 [desktop/README.md](../../desktop/README.md)): 앱을 켜면 팔 · 카메라를 다 연결합니다 (`connect_at_start`). 꺼져 있으면 "다 연결해 줘"라고 말하거나 설정 탭의 [모두 연결]을 누릅니다. 연결하면 팔에 힘이 들어가므로 팔 주변을 비웁니다. COM과 보정 id는 `config/devices.yaml`의 시리얼과 id로 자동으로 고르고, 안 맞으면 화면에서 고릅니다.
- **양팔 원격조작 (lerobot)**: 1번 쌍 = 왼쪽, 2번 쌍 = 오른쪽. 양팔 설정은 보정 파일을 `<id>_left.json`·`<id>_right.json`으로 찾으므로, 처음 한 번 `follower_1.json` → `bi_follower_left.json` 식으로 복사합니다 (실험 기록 2장).
  ```powershell
  lerobot-teleoperate --robot.type=bi_so_follower --robot.id=bi_follower --robot.left_arm_config.port=COM6 --robot.right_arm_config.port=COM9 --teleop.type=bi_so_leader --teleop.id=bi_leader --teleop.left_arm_config.port=COM7 --teleop.right_arm_config.port=COM8
  ```

### 6-6. 잘 안 될 때

| 증상 | 먼저 볼 것 |
|---|---|
| 팔 하나가 COM 목록에 없음 | 보드 쪽 USB가 **끝까지** 꽂혔는지 (11/30 리더암 2: 덜 꽂혀서 안 보였음) |
| `Missing motor IDs: 1~6` (모터 전부 응답 없음) | 그 팔의 **어댑터 전원** |
| 원격조작 중 `Parsing error` / `Operation timed out` 으로 멈춤 | **천천히** 움직이기. 보통 속도에서 팔로워 끊김 3/3, 천천히는 124초 정상 → 12V 2A 어댑터 용량 의심 (확인 필요) |
| `lerobot-find-cameras` 가 `UnicodeEncodeError: 'cp949'` | 앞에 `$env:PYTHONUTF8=1` 실행 후 다시 |
| HP60C가 검은 화면 | lerobot의 OpenCV로는 HP60C가 안 열림 → `spikes/hp60c` bridge 사용 (#37). USB 카메라 번호로 열면 HP60C도 열리지만 **전부 검은 화면** → `hp60c:0`(위 카메라, 화면 이름 '정면') · `hp60c:1`(측면)으로 엽니다 (`config/devices.yaml`, 12/01) |
| bridge가 HP60C를 **1대만** 엶 (`Port map` · `cam1` 줄이 없음) | 11/30 전에 빌드한 옛 `hp60c_bridge.exe` → `spikes\hp60c\build.ps1`로 다시 빌드 (12/01 신재석 노트북) |
| HP60C가 `streaming started` 뒤 **0 fps → `stopped sending frames` → 끊김**을 반복 | **케이블부터 바꾸기.** 12/01 새로 산 케이블 2개는 허브 2개 모두에서 이 증상, 예전 케이블은 모두 정상 ([실험 기록](../records/experiments/2026-11-30_37_hp60c.md#케이블이-끊김-원인)). 안 되는 케이블에 테이프로 표시 |
