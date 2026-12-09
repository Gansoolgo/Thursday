# Thursday 바탕화면 앱 (Windows)

아이콘을 더블클릭하면 Thursday 화면(`python -m app.ui.v2`)이 앱 창으로 열립니다. 터미널은 필요 없습니다.
앱 코드는 이 저장소의 `app/` 을 그대로 씁니다. 저장소를 `git pull` 하면 앱도 새 코드로 켜집니다.

## 처음 한 번 설치

준비할 것: Node.js **22.12 이상**, 저장소의 `.venv`(`requirements.txt` 설치 완료).

1. AI 모델을 내려받습니다. 저장소 폴더에서 실행합니다. 약 3.2 GB입니다 (음성 인식 · 계획 · 손 인식). 조각 분할 모델은 저장소에 있습니다.

```powershell
.venv\Scripts\python -c "from app.ui import ai; [print(ai.download(k)) for k in ('asr','llm','hand')]"
```

2. `desktop` 폴더로 갑니다.

```powershell
cd desktop
```

3. 빌드에 필요한 것을 설치합니다.

```powershell
npm.cmd ci
```

4. 앱을 만듭니다. 결과는 `dist\win-unpacked\Thursday.exe` 입니다.

```powershell
npm.cmd run pack
```

5. 바탕화면 바로가기를 만듭니다.

```powershell
$s = (New-Object -ComObject WScript.Shell).CreateShortcut("$([Environment]::GetFolderPath('Desktop'))\Thursday.lnk"); $s.TargetPath = "$PWD\dist\win-unpacked\Thursday.exe"; $s.Save()
```

`dist\win-unpacked` 폴더를 다른 곳으로 옮기면 저장소를 찾지 못합니다. 바로가기만 옮기세요.

## 쓰는 법

- 켜기: 바탕화면의 **Thursday**. 팔 · 카메라는 **설정 탭 → 모두 연결**로 연결합니다.
- 끄기: 창 닫기(X). ■ 정지를 보낸 뒤 서버를 정상 종료합니다 (녹화 마감, 장치 닫기, 토크는 유지).
- **"팔이 멈췄는지 확인하지 못했습니다" 가 뜨면 멀티탭 스위치를 끕니다.** 앱 창은 비상 정지 장치가 아닙니다.
- 장비 없이 화면만 보려면 `config.json` 에 `"args": ["--mock"]` 을 넣습니다.
- v1(Streamlit, 포트 8501 · 8601~8620)이 켜져 있으면 켜지지 않습니다. 다른 포트로 켠 v1은 알아채지 못하니 같이 켜지 마세요.
- 문제가 생기면 이 폴더의 `last-run.log` 를 봅니다.

## 앱 목소리 (선택)

설정하지 않으면 Windows 음성으로 말합니다. Supertonic **F1** 음성을 쓰려면 `desktop` 폴더에서 아래를 차례로 실행합니다.
모델은 약 400 MB이고 OpenRAIL-M 라이선스입니다. 받기 전에 라이선스를 확인합니다.

```powershell
py -3.12 -m venv voice\.venv
```

```powershell
voice\.venv\Scripts\python -m pip install supertonic==1.3.1
```

```powershell
$env:SUPERTONIC_CACHE_DIR = "$PWD\voice\model"; voice\.venv\Scripts\python -c "from supertonic import TTS; TTS()"
```

```powershell
if (Test-Path config.json) { "config.json 이 이미 있습니다. voice 항목만 직접 넣으세요." } else { Copy-Item config.example.json config.json }
```

이미 있는 `config.json` 은 덮어쓰지 않습니다. `config.example.json` 의 `voice` 항목만 옮겨 넣습니다.

- 소리는 앱을 켤 때 미리 만들어 `voice-cache\` 에 둡니다. 처음에는 몇 분 걸립니다. 아직 없는 문장은 Windows 음성으로 바로 말합니다.
- 말하는 동안 소리를 만들지 않는 이유: Thursday가 말하는 동안에는 "멈춰"를 듣지 못해서, 말이 늦어지면 안 됩니다.

## 시작 음악 (선택)

`sounds\startup.mp3`(또는 `m4a` · `wav` · `ogg` · `flac`)를 넣으면 켤 때 한 번 틉니다. 클릭하거나 키를 누르면 건너뜁니다.
기본은 앞 20초이고 `config.json` 의 `startup_sound_seconds` · `startup_sound_volume` 으로 바꿉니다.
**저작권 있는 음원은 각자 컴퓨터에만 두고 저장소에 올리지 않습니다.**

## 설정 (`config.json`, 선택)

| 키 | 뜻 | 없을 때 |
|---|---|---|
| `repo` | 실행할 Thursday 폴더 | `desktop` 의 위 폴더 |
| `python` | 파이썬 실행 파일 | `<repo>\.venv\Scripts\python.exe` |
| `args` | 서버에 넘길 인자 (예: `["--mock"]`) | 실장비 |
| `v1_port` | v1이 켜져 있는지 볼 시작 포트 | 8601 |
| `voice` | 앱 목소리 | Windows 음성 |

## 파일

| 파일 | 하는 일 |
|---|---|
| `main.js` | 창, 서버 켜기 · 끄기, v1 확인 |
| `run_v2.py` | 포트 확인, 앱 창이 닫히면 서버 정상 종료 |
| `splash.html` | 시작 화면, 끄는 중 · 오류 화면 |
| `thursday_voice.py` | 선택한 음성으로 바꿔 끼우기 (`app/` 코드는 안 고침) |
| `icon\make_icon.py` | 앱 아이콘 그리기 (Pillow 필요) |

`main.js`, `splash.html`, `run_v2.py`, `thursday_voice.py` 를 고치면 `npm.cmd run pack` 을 다시 합니다.
