# 실험 기록: Windows 11에서 양팔 원격조작(bi_so_follower) + 카메라 4대 동시 연결

- **날짜:** 2026-11-30
- **작성자:** 신재석 (AI 초안: Claude Code)
- **관련 Issue:** #40 (담당 구경윤, 이 기록은 미리 해 본 결과), #37, #3
- **결과 한 줄:** 🔶 부분 성공 — 양팔 원격조작이 Windows에서 됨(천천히 움직여 124초 끊김 없음). 단, 보통 속도로 움직인 3번은 모두 팔로워 한쪽의 모터 통신이 끊김. 측면 HP60C는 아직 영상 못 받음

## 1. 목적
1. LeRobot 0.7.0 양팔 설정(`bi_so_follower` + `bi_so_leader`)으로 리더 2대 → 팔로워 2대 원격조작이 Windows에서 되는지 (#40)
2. 팔 4대 + 손목 카메라 2대 + 거치 카메라(HP60C) 2대를 한 노트북에 같이 연결할 수 있는지, 카메라 동시 fps

## 2. 환경
| 항목 | 값 |
|---|---|
| 장치 | LENOVO 21SK, Intel Core Ultra 5 225H, RAM 16GB |
| OS | Windows 11 Pro (빌드 26300) |
| 주요 버전 | Python 3.12.10 (`.venv`), lerobot 0.7.0, opencv-python-headless 4.13.0 |
| 전원 | 팔로워 12V 2A 어댑터 ×2, 리더 5V 3A 어댑터 ×2, USB 3.0 7포트 유전원 허브 |
| 팔 (왼쪽 = 1번 쌍, 오른쪽 = 2번 쌍) | 팔로워암 1 COM6 · 팔로워암 2 COM9 · 리더암 1 COM7 · 리더암 2 COM8 (시리얼 번호는 hardware.md) |
| 보정 파일 | 11/27 보정 파일을 양팔용 이름으로 **복사**해 씀: `bi_follower_left/right.json` ← `follower_1/2.json`, `bi_leader_left/right.json` ← `leader_1/2.json` (`C:\Users\<사용자>\.cache\huggingface\lerobot\calibration\`) |

### 최종 USB 배치
| 위치 | 장치 |
|---|---|
| 노트북 포트 1 | 7포트 허브 |
| 노트북 포트 2 | 정면(위) HP60C |
| 허브 | 팔로워암 1·2 (보드 + 손목 카메라), 리더암 1·2, 측면 HP60C |

## 3. 방법
```powershell
# 양팔 원격조작 (Thursday 폴더에서)
.venv\Scripts\lerobot-teleoperate.exe --robot.type=bi_so_follower --robot.id=bi_follower --robot.left_arm_config.port=COM6 --robot.right_arm_config.port=COM9 --teleop.type=bi_so_leader --teleop.id=bi_leader --teleop.left_arm_config.port=COM7 --teleop.right_arm_config.port=COM8
```
- 양팔 설정은 보정 파일을 `<id>_left.json`, `<id>_right.json` 이름으로 찾음 → 위처럼 복사본을 만듦
- 리더·팔로워 구분: 모터 `Present_Voltage` (팔로워 12.1~12.4V, 리더 5.0~5.3V)
- 카메라 fps: 손목 카메라는 OpenCV(DSHOW) 640×480, HP60C는 `spikes/hp60c` bridge + `hp60c_reader.py`, 각 10초(HP60C는 8초) 동시 측정
- 통신 안정성: 힘(토크)을 넣지 않고 `sync_read('Present_Position')` 300번

## 4. 결과

### 양팔 원격조작
| 시도 | 움직임 | 결과 | 끊긴 팔 | 메모 |
|---|---|---|---|---|
| 1 | 보통 | ❌ 26.3초에 멈춤 | 왼쪽 (팔로워암 1) | 평균 59.2Hz |
| 2 | — | ❌ 시작하자마자 멈춤 | 왼쪽 (팔로워암 1) | 힘 넣는 순간 5번 모터 무응답 |
| 3 | 보통 | ❌ 60.5초에 멈춤 | 오른쪽 (팔로워암 2) | 평균 59.4Hz. **60초 연속은 넘김** |
| 4 | **천천히** | ✅ **124.3초 끊김 없음**, Ctrl+C로 정상 종료 | — | 평균 59.35Hz, 16.7ms 넘은 tick 2/7373. 빠른 동작은 이번에 안 함 |

- 힘을 넣지 않은 상태 통신: 팔로워암 1·2 모두 **300/300 성공**, 전압 12.1~12.4V, 온도 33~37°C
- 끊긴 뒤 읽으면 그 팔의 모터 **힘이 모두 0** (끄는 명령은 실패했는데도) → 모터 전원이 잠깐 떨어져 재시작한 것으로 추정

### 카메라
| 배치 | 정면 HP60C (컬러+깊이) | 손목 카메라 1 | 손목 카메라 2 |
|---|---|---|---|
| 정면 혼자 (허브) | 11.0 fps, 깊이 유효 94.9%, 매트까지 약 800mm | — | — |
| 전부 허브 | 9.1 fps | **2.6 fps** | 30.0 fps |
| 정면만 노트북 직접 | 5.5 fps | 24.7 fps | 30.0 fps |

- 측면 HP60C: Windows 인식(`ASJ ZNX_NVT`)만 확인, 영상은 못 받음 (bridge가 1대만 염)
- 손목 카메라 2대만 켰을 때는 둘 다 30 fps (허브)

## 5. 잘 안 된 것과 원인
1. **원격조작 중 팔로워 통신 끊김** (원문)
   - `ConnectionError: Failed to sync read 'Present_Position' from motor IDs [1, 2, 3, 4, 5, 6] after 3 tries. motor 1: Parsing error`
   - `ConnectionError: Failed to enable torque after 1 tries on 'wrist_roll' (motor ID 5): Operation timed out.`
   - 양쪽 팔로워 모두에서 일어남, 천천히 움직이면 안 일어남 → **12V 2A 어댑터 용량 부족(순간 전압 강하)** 가설. 움직이는 중 전압은 측정 못 함 → (확인 필요)
2. **HP60C가 lerobot 카메라로 안 열림:** lerobot이 설치한 `opencv-python-headless` 4.13.0에 Media Foundation(MSMF)이 없음(`DirectShow: YES`만). HP60C는 DSHOW로 열면 검은 화면 → 지금은 bridge로만 읽을 수 있음
3. **HP60C 2대 동시 불가:** bridge(`Local\hp60c_frames`)가 카메라 1대만 엶 (#37)
4. **허브에 카메라를 몰면 느려짐:** 허브 안쪽 하위 허브를 정면 HP60C와 같이 쓰던 손목 카메라가 2.6 fps로 떨어짐 → 정면 HP60C를 노트북 직접으로 옮기니 24.7 fps
5. **정면 HP60C fps가 노트북 직접 연결에서 오히려 낮음(5.5):** 한 번만 잰 값. USB보다 노트북 처리 부담일 수 있음 → (확인 필요)
6. `lerobot-find-cameras`가 한글 Windows에서 `UnicodeEncodeError: 'cp949' codec can't encode character` → `PYTHONUTF8=1`을 붙이면 됨
7. 리더암 2가 처음에 안 잡힘 → USB 선이 덜 꽂혀 있었음 (선을 맞바꿔도 둘 다 잡혀서 선 불량은 아님)
8. 허브에 "알 수 없는 USB 장치(장치 설명자 요청 실패)" 1개 계속 표시 (`Port_#0004.Hub_#0003`). 어떤 장치인지 모름 → (확인 필요)

## 6. 결론과 다음 할 일
- **결론:** Windows 11 + LeRobot 0.7.0으로 **양팔 원격조작이 된다**(60초 이상). 빠른 동작에서 팔로워 통신이 끊기는 문제가 있고 전원 용량이 의심된다. 카메라는 정면 HP60C를 노트북에 직접, 손목 카메라를 허브에 두면 손목 2대는 거의 30 fps.
- **다음:**
  - 팔로워 어댑터: 키트 원래 사양 확인 → 더 큰 전류의 12V 어댑터로 비교 시험 (구경윤과)
  - HP60C 2대 동시 bridge, lerobot에서 HP60C를 카메라로 쓰는 방법 (#37, 박휘성)
  - 손목 카메라 2번·3번이 어느 팔인지 확인 (한 팔만 움직여 보기)
  - 12/02 손수건(#39) 전에 같은 명령으로 양팔 동작 재확인
- results-m1.md / decisions.md 반영: 안 함 (#40·#37 담당자 확인 후)
