# 새 PC 에서 처음 켜기 · 데모 전 점검

결론: 설치 → `config/local/` 채우기 → `python -m app.doctor` 가 "빠짐 0" → 앱 실행 순서로 켭니다.

- 이 PC 에만 맞는 값(대기 자세 · 모델 경로 · 포트)은 `config/local/` 에 둡니다. Git 에 올라가지 않습니다.
- 팀 보정값(위 · 측면 카메라, 팔 위치, 팔 모터)은 팀 값 하나를 씁니다. PC 마다 다시 보정하지 않습니다.
- 팔을 움직이는 명령은 사람이 실행합니다 (AGENTS.md 4번). `app.doctor` 는 읽기만 합니다.

## 1. 설치 (처음 한 번)

Thursday 저장소 폴더의 PowerShell 에서 칩니다.

```powershell
git fetch origin
git switch main
git pull
```

```powershell
py -3.12 -m venv .venv
```

```powershell
.venv\Scripts\pip.exe install -r requirements.txt -r requirements-dev.txt
```

- 모델(Whisper · LLM · 손)은 인터넷이 될 때 한 번 내려받습니다. `app.doctor` 가 빠진 모델과 내려받는 명령을 알려 줍니다.
- 소마 분할 모델은 저장소(`models/soma_seg/`)에 있습니다.
- 팔 모터 보정 파일은 앱을 켤 때 없는 것만 자동으로 복사됩니다 ([config/calibration/README.md](../../config/calibration/README.md)).

## 2. 이 PC 값 채우기

### 2-1. config/local 파일 만들기

```powershell
Copy-Item config\local\hanbang_v2.example.yaml config\local\hanbang_v2.yaml
```

```powershell
Copy-Item config\local\devices.example.yaml config\local\devices.yaml
```

- 예시 파일은 모두 주석 · null 이라 복사만 해서는 아무것도 바뀌지 않습니다.
- 필요한 줄만 주석(`#`)을 풀고 이 PC 값을 넣습니다. 규칙은 [config/local/README.md](../../config/local/README.md).

### 2-2. 팔 대기 자세 (standby)

- `config/local/hanbang_v2.yaml` 의 `standby.follower_1` · `follower_2` 에 손끝 `[x, y, z]` mm 를 넣습니다.
- 값은 앱 설정 탭 [지금 자세 기록] 이 보여 주는 줄을 붙여 넣습니다. 예시 숫자를 그대로 쓰지 않습니다 (팔이 그 자리로 움직임).
- 팀 실측값이 정해지면 공통 파일로 옮깁니다. (확인 필요: 팀 실측값 · 담당)

### 2-3. HP60C 카메라 번호 표

- `spikes\hp60c\hp60c_ports.example.txt` 를 `C:\hp60c\bridge\hp60c_ports.txt` 로 복사합니다.
- bridge 창에 나오는 `port: …` 값으로 `0 = 위`, `1 = 측면` 을 적습니다 ([hardware.md 6-4](../plan/hardware.md), [spikes/hp60c/README.md](../../spikes/hp60c/README.md)).
- USB 자리는 PC 마다, 꽂는 구멍마다 다릅니다. 적은 뒤 사진을 보고 위 · 측면이 맞는지 눈으로 확인합니다.

### 2-4. 팔 포트 · 모델 경로 (필요할 때만)

- 팔 포트는 보드 시리얼로 자동으로 찾습니다. 안 될 때만 `config/local/devices.yaml` 에 `robots.<자리>.port` 를 적습니다.
- LLM · Whisper 를 다른 폴더에 두었으면 `models.llm` · `models.asr` 에 그 경로를 적습니다.

## 3. 점검 — python -m app.doctor

```powershell
.venv\Scripts\python.exe -m app.doctor
```

- 팔 · 카메라 · 마이크를 열지 않습니다. 파일과 설정만 읽습니다.
- 줄마다 `[통과]` · `[빠짐]` · `[주의]` 와 고치는 방법이 나옵니다. 빠짐이 있으면 종료 코드 1 입니다.

| 보는 것 | 빠짐이면 |
|---|---|
| 장치 · 한방 v2 설정이 읽히는지 | `config/local/*.yaml` 모양 · 값 범위 확인 |
| `config/local/` 이 덮는 키 (공통에 없는 키는 주의) | 키 이름 오타 확인 |
| 대기 자세 follower_1 · follower_2 | 2-2 |
| Whisper · LLM · 손 · 소마 분할 모델 파일 | 내려받기 명령 또는 경로 적기 |
| 팔 4대 port 또는 serial 설정 | 2-4 |
| HP60C 번호 표 0번 · 1번 줄 | 2-3 |
| 팀 카메라 보정 · 팔 위치 보정 · 팔 모터 보정 | `git pull`. 이 PC 카메라 보정 파일이 있으면 주의 (팀 값을 덮음) |

- 장치가 실제로 꽂혀 있는지는 보지 않습니다. 4번에서 사람이 연결해 확인합니다.

## 4. 앱 실행

1. HP60C bridge 를 켭니다 (`spikes/hp60c/README.md`).
2. 팔 주변을 비우고, 멀티탭 · ■ 정지를 맡을 사람을 정합니다.
3. 앱을 켭니다.

```powershell
.venv\Scripts\python.exe -m app.ui.v2
```

4. Chrome 에서 `http://127.0.0.1:8502` 를 엽니다.
5. 콘솔에 `이 PC 설정 덮어쓰기: config/local/… → standby.follower_1` 같은 줄이 있는지 봅니다. 덮은 키 이름만 나오고 값은 나오지 않습니다.
6. 설정 탭에서 팔 · 카메라를 연결하고 화면을 눈으로 확인합니다.

## 5. 데모 전 점검표

전날과 당일 아침에 한 번씩 봅니다.

- [ ] `git status` 가 깨끗하다. 공통 파일(`config/*.yaml`)에 이 PC 값을 넣어 두지 않았다 (이 PC 값은 `config/local/`).
- [ ] 받은 브랜치 · 커밋을 적었다: (확인 필요)
- [ ] `python -m app.doctor` 가 빠짐 0 이다.
- [ ] 확인 모드가 켜져 있다 — 팔을 움직이기 전에 "응" 을 묻는다. 끄고 시험하던 브랜치(`confirm_commands: false`)가 있었다. 데모 브랜치에서 이 값이 `true` 인지, 또는 그 설정이 없는(늘 묻는) 브랜치인지 본다. (확인 필요: main 에는 아직 이 설정이 없음, 12/09 기준)
- [ ] ■ 정지(화면 · 말 · Pico 버튼)가 팔을 멈춘다 — 팔 연결 뒤 저속으로 사람이 한 번 시험한다.
- [ ] 대기 자세로 옮기기를 묻고 "응" 하면 저속으로 간다 (사람 실행).
- [ ] 위 카메라 화면이 위, 측면 카메라 화면이 측면이다 (번호 표가 바뀌지 않았는지).
- [ ] 위 카메라 보정 검사가 경고(⚠) 없이 통과한다. 경고면 카메라가 밀린 것 — 팀에 먼저 알린다 (다시 보정하지 않음).
- [ ] 마이크로 "써스데이" 를 부르면 알아듣는다.
- [ ] 남은 디스크가 녹화 최소(2 GB)보다 넉넉하다.
- [ ] 데모 시나리오 한 번 끝까지: (확인 필요: 시나리오 문서 링크)

## 6. 리셋 순서 (데모 중 다시 처음으로)

(확인 필요 — 팀이 정하면 채웁니다.)

1. ■ 정지 (확인 필요)
2. 조각을 시작 자리로 되돌리기 (확인 필요: 시작 배치 사진 · 칸)
3. 팔을 대기 자세로 (묻고 "응", 사람 실행) (확인 필요)
4. 정지 풀기 · 화면 초기화 (확인 필요)
5. 위 카메라 World State 가 시작 배치와 같은지 화면으로 확인 (확인 필요)
