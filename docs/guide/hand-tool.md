# 손 위치와 자세 확인

상단 카메라에서 왼손·오른손과 손바닥·손등을 확인하는 실험 도구다. 화면에 판정만 표시한다.

## 바로 확인하기

Windows PowerShell에서 저장소 폴더로 이동한다. 프로젝트 가상환경과 MediaPipe 손 모델(`hand_landmarker.task`)을 사용한다. 손 모델은 바탕화면 앱을 설치할 때 내려받거나, `python -c "from app.ui import ai; print(ai.download('hand'))"`로 내려받는다 ([desktop/README.md](../../desktop/README.md)). HP60C 영상을 받으려면 카메라 브리지가 켜져 있어야 한다.

```powershell
$py = '.\.venv\Scripts\python.exe'
& $py -m spikes.hand_tool view --camera top --joint-pose
```

한 손은 손바닥을, 다른 손은 손등을 위로 향하게 한다. 양손이 잡히면 `LEFT / PALM`, `RIGHT / BACK`처럼 각각 표시된다. 확신할 수 없는 자세는 `UNSURE`다. 손을 좌우로 옮겨 화면 위치와 실제 손 이름이 섞이지 않는지도 확인한다. `Q` 또는 `Esc`로 닫는다.

## 손바닥·손등 영상 수집과 비교 학습

```powershell
& $py -m spikes.hand_tool orientation-guide --person p01
```

왼쪽 위 버튼으로 녹화를 시작하고 한 번 더 눌러 끝낸다. 학습용 손바닥 → 학습용 손등 → 검증용 손바닥 → 검증용 손등 순으로 촬영한다. 검증 영상은 새로 찍고, 가능하면 한 손만 보이게 한다. 다른 참여자는 `p02`~`p04`로 바꾼다.

```powershell
& $py -m spikes.hand_tool train-orientation
```

학습 영상에 두 손이 모두 같은 방향인 것을 확인했다면 `train-orientation --both-same <영상 경로>`를 추가한다. 여러 영상을 지정할 때는 옵션을 영상마다 반복한다. 옵션이 없는 영상에서는 손이 한 개 잡힌 프레임만 사용한다. 결과에서 특히 손등이 `palm`으로 판정된 수를 확인한다.

별도로 학습한 자세 모델은 `view --camera top --orientation-model <모델 경로>`로 비교할 수 있다. 관절 기반 표시와 자세 모델 비교 옵션은 각각 실행한다.

## 저장 위치

기본값은 사용자 홈의 `Thursday-hand-data` 폴더다. 기존 자료나 다른 저장 위치를 쓰려면 하위 명령 앞에 `--data`를 붙인다.

```powershell
& $py -m spikes.hand_tool --data 'D:\hand-data' orientation-guide --person p01
```

- `orientation-videos/<사람>/top/<train 또는 val>/<palm 또는 back>/`에 자세 영상을 저장한다.
- `models/`에 비교 학습 모델을 저장한다.
- 일반 손 위치 확인은 `view --camera top`으로 시작한다. `side`, `arm1`, `arm2`도 카메라 자리로 고를 수 있다.
