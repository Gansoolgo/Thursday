# config/local/ — 이 PC 에만 쓰는 설정

이 폴더의 파일은 Git 에 올라가지 않습니다. 안내(`README.md`)와 예시(`*.example.yaml`)만 올라갑니다.

## 어떻게 동작하나

- `config/` 바로 아래 공통 파일과 **같은 이름**의 파일을 여기 두면, 공통 값 위에 덮어 읽습니다.
- 지금 덮어쓰기를 읽는 파일: `devices.yaml`, `hanbang_v2.yaml`.
- 묶음(키: 값)은 키마다 덮습니다. 숫자 · 글자 · 목록은 통째로 바꿉니다.
- 적지 않은 키는 공통 값을 그대로 씁니다.
- 덮어쓰면 앱이 켜질 때 "이 PC 설정 덮어쓰기: config/local/… → standby.follower_1" 처럼 키 이름만 한 줄 남깁니다. 값은 남기지 않습니다.
- `hanbang_v2.yaml` 은 덮은 뒤에도 공통 파일과 같은 검사를 거칩니다. 모르는 키 · 범위 밖 값이면 앱이 켜지지 않습니다.

## 무엇을 여기에 두나

| 여기에 둠 (PC 마다 다름) | 여기에 두지 않음 (팀 값 하나) |
|---|---|
| 팔 대기 자세 `standby` (아직 팀 값이 없을 때) | 위 · 측면 카메라 보정 (`camera_calibration.yaml`) |
| LLM · Whisper 모델 폴더 경로 | 팔 위치 보정 (`robot_calibration.yaml`) |
| 자동 찾기가 안 될 때 팔 COM 포트 | 팔 모터 보정 (`calibration/`) |
| 이 PC 의 추론 장치 (GPU 가 없으면 CPU) | 비밀번호 · 키 (OS 비밀 저장소에) |

- 팀 보정값은 PC 마다 다시 보정하지 않습니다. 바꿔야 하면 공통 파일을 PR 로 고칩니다.
- 여러 PC 가 같은 값을 쓰게 되면 공통 파일로 옮겨 PR 로 올립니다.

## 시작하기

```powershell
Copy-Item config\local\hanbang_v2.example.yaml config\local\hanbang_v2.yaml
Copy-Item config\local\devices.example.yaml config\local\devices.yaml
python -m app.doctor
```

복사한 뒤 이 PC 에 필요 없는 줄은 지웁니다. 순서 전체는 [새 PC 에서 처음 켜기](../../docs/guide/new-pc-setup.md).

## pytest

pytest 는 이 폴더를 읽지 않습니다 (`THURSDAY_NO_LOCAL_CONFIG=1`, `tests/conftest.py`). PC 마다 시험 결과가 같게 하려는 것입니다.
