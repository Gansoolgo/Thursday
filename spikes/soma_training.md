# 소마큐브 조수 Phi 추가 학습

## 학습 데이터 준비

시뮬레이터의 **전체 해답 JSON 저장**으로 받은 버전 2 파일을 사용한다. 이미 생성된 자료는 `outputs/soma_training/`에 있다.

```powershell
.venv\Scripts\python.exe -m spikes.soma_training "$env:USERPROFILE\Downloads\thursday-soma-solutions.json" outputs/soma_training
```

기본값은 대표 해답마다 가능한 방향 2개를 선택한다. `--variants-per-group 0`을 주면 가능한 방향을 전부 사용한다. 같은 대표 해답의 회전과 거울상은 항상 같은 묶음으로 나뉜다. `manifest.json`에 학습·평가 그룹 ID와 예제 수를 남긴다.

새 색상 데이터는 `outputs/soma_training_color/`에 생성했다. 시뮬레이터 내보내기의 `pieces`에 색 이름이 있으면 색 이름 지시와 색 정정 사례를 추가한다. 색 이름·A/B 대응을 고치면 시뮬레이터에서 다시 내보내 재생성한다.

```powershell
.venv\Scripts\python.exe -m spikes.soma_training outputs/soma_training_color/source.json outputs/soma_training_color
```

## Phi에 LoRA 학습

후보 비교와 능동 안내 데이터를 만들려면 다음 명령을 실행한다.

```powershell
.venv\Scripts\python.exe -m spikes.soma_training outputs/soma_training_color/source.json outputs/soma_training_proactive --proactive
```

학습 명령에서 `--data outputs/soma_training_proactive`를 지정한다. 같은 현재 상태에 후보를 둘 주고, 더 적은 층을 쓰는 조각과 사용자가 지정한 조각을 다르게 추천하는 예제를 추가한다. 이전 조각 확인 뒤 먼저 제안하기, 전달 후 기다리기, 가림 시 되묻기도 학습한다. 층 수는 시뮬레이션 기준이다. 실제 조립이 쉬운지는 실물 성공·실패 기록으로 보강한다.

별도 학습 환경에 BF16 CUDA GPU, CUDA를 사용할 수 있는 PyTorch, Transformers, PEFT, Accelerate를 준비한다. 모델은 원본 `microsoft/Phi-4-mini-instruct` Transformers 체크포인트의 로컬 폴더를 지정한다. 현재 한방에서 쓰는 OpenVINO INT4 파일은 추론용이다.

```powershell
.venv-train\Scripts\python.exe -m spikes.soma_lora --model C:\models\training\Phi-4-mini-instruct --data outputs/soma_training --out outputs/soma_lora_smoke --steps 1 --compare-groups 1
```

한 단계로 학습·저장 경로가 작동하는지 확인한 뒤 새 출력 폴더로 `--steps 100 --compare-groups 24`를 시험한다. 입력과 이전 대화는 문맥으로 제공하고 마지막 답변에만 학습 오차를 적용한다. `adapter/`에 LoRA 가중치를 저장하고 `metrics.json`에 검증 손실과 전후 생성 평가를 기록한다. 생성 평가는 결정, 조각 ID, 목표 칸의 정확 일치를 비교한다. 답변의 자연스러움과 새로운 구어 표현은 팀원이 별도 대화로 확인한다.

평가셋은 합성 예제의 검증용이다. 반복 튜닝 뒤 최종 성능은 별도로 작성한 사람 문장과 실제 카메라 관측으로 재확인한다. 한방 탑재 시 어댑터 검증, 체크포인트 병합·OpenVINO 변환, 배포 양자화 후 재평가가 필요하다.

## 카메라를 연결할 때

데이터의 `observations`에는 조각 ID, 관측 상태, 관측된 격자 칸을 넣는다. 비전 모듈이 실제로 보고한 값과 사람이 확인한 정답을 함께 기록해 합성 관측을 보강한다. 촬영된 같은 조립 시도는 같은 평가 또는 학습 묶음에 넣는다. 이 학습 대상은 조수의 답변이며, 로봇 모터 동작이나 안전 판정을 맡기지 않는다.

### 비전 데이터 수집과 학습

1. `outputs/soma_vision_seed/`의 사진과 `labels_draft.csv`를 열어 박스 경계를 확인한다. 실물 색은 왼나사 A가 갈색, 오른나사 B가 초록색이다. 박스는 좌상단 원점 기준 0~1 정규화 좌표다.
2. 실제 설치할 카메라로 조각별 여러 방향, 격자 위치, 조명에서 촬영한다. 빈 작업대, 어두운 배경이나 진파랑 Z 옆의 보라색 P, 빨간 테이프 근처의 V, 일부 가려진 조각, 조립 중 겹친 조각도 포함한다. 같은 시도의 연속 프레임과 여러 카메라 영상은 같은 묶음에 둔다.
3. 7개 조각 ID로 박스 검출기를 학습한다. 첫 단계는 ID·박스로 평가하고, 다른 촬영 세션에서 조각별 누락과 오탐을 확인한다. 기존 6색 규칙의 색 판별을 비교 기준으로 쓸 수 있다.
4. 큐브 조립 안내에 연결할 때는 깊이와 작업대 보정을 이용해 위치와 방향을 확인한다. 박스와 색 ID만으로 방향을 결정하기 어려운 경우를 대비해 조각의 격자 위치·방향 또는 주요점·점유 셀 정답을 별도로 기록한다. 보이지 않거나 구분하기 어려우면 미확인 상태로 남긴다.

현재 사진은 1장이라 라벨링 예시로 사용한다. 비전 모델을 학습하거나 성능을 평가할 별도 촬영 자료는 아직 없다.
