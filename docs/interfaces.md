# 인터페이스 규격 (초안 v0.2)

> **📌 3줄 요약**
> - 모듈끼리 주고받는 **데이터 형식과 함수 모양**의 약속. 코드 짜기 전에 내 모듈 부분을 꼭 읽습니다.
> - 단위 **mm**, 좌표계 `table`, LLM은 **칸 ID만** 담은 평평한 JSON을 내고 좌표는 코드가 계산.
> - 새 작업 추가 = 물건 목록 `config/worlds/<world>.yaml` · 칸 `config/slots_soma.yaml` · 작업 설명서 `tasks/*.yaml`(예정) 데이터만 추가 (엔진 코드 수정 없음).
> 📖 낯선 말은 👉 [용어집](guide/glossary.md)

> 상태: **초안 — 팀 합의 전** (Issue [#8](https://github.com/Gansoolgo/Thursday/issues/8)). 12/02 GO/NO-GO 회의에서 확정합니다.
> v0.2: 11/30 회의 결정([D-18](plan/decisions.md), 9장 9-1 · 9-2)을 1~8장 본문에 반영했습니다. 본문에서 **⏳ 미정**은 아직 정하지 않은 값이고, **🧭**는 방향만 정한 항목입니다. 9-3 안건(19~25번)은 팀이 정한 24번(팔 이름)만 반영했습니다.
> 목적: 4명이 모듈을 따로 개발해도 M3에서 그대로 합쳐지도록, 모듈 사이에 주고받는 **데이터 형식과 함수 모양**을 먼저 정합니다.
> 이 문서의 Python 코드는 규격을 설명하는 예시입니다. 실제 코드는 `app/core/types.py`에 이 문서와 똑같이 만듭니다.

## 목차
0. [공통 약속](#0-공통-약속)
1. [World State](#1-world-state)
2. [설정 파일: 물건·칸·작업 설명서](#2-설정-파일-물건칸작업-설명서)
3. [Plan: LLM 출력 형식](#3-plan-llm-출력-형식)
4. [가드레일 판정](#4-가드레일-판정)
5. [Skill과 실행 결과](#5-skill과-실행-결과)
6. [사용 기록과 배치 최적화](#6-사용-기록과-배치-최적화)
7. [모듈 함수 규격](#7-모듈-함수-규격)
8. [실패 코드](#8-실패-코드)
9. [합의가 필요한 질문](#9-합의가-필요한-질문)

---

## 0. 공통 약속

| 항목 | 규칙 |
|---|---|
| 길이 단위 | **mm** (float) |
| 각도 단위 | **도(deg)** |
| 좌표계 | **작업대 좌표계 `table`** *(D-16)*: 원점 = **사용자 자리에서 본 매트 왼쪽 아래의 인쇄 눈금 (0, 0)** (2번 마커의 왼쪽 아래 모서리를 맞춰 붙임), x = 사용자가 볼 때 오른쪽, y = 로봇 쪽, z = 위(매트 표면이 0). 오른손 좌표계. 매트 눈금을 읽은 값이 곧 좌표 (12/03 확정, 그림은 [decisions.md D-16](plan/decisions.md#d-16-상세-1127)). 로봇팔 2대와 카메라 2대가 모두 이 좌표계 하나를 쓴다. 팔마다 "매트 기준 베이스 위치"는 보정값(`config/`)으로 둔다 |
| 작업대 구역 | *(D-18)* 매트 가운데 **빨간 테이프 선**으로 나눔: 팔 쪽 = **로봇 구역**, 반대쪽 = **사람 구역**, 선을 따라 있는 띠 = **건넴 띠**. 건넴 띠는 x 0~600 · y 110~230 mm (D-20, 12/11), 빨간 선 좌표는 ⏳ 미정 → `config/zones.yaml` |
| 팔 ID | 일하는 팔(팔로워) 2대를 키로 구분 (7번): **`"follower_1"` · `"follower_2"`** ✅ *(팀 확정, 9-3 24번)* — 보정 파일 id(`config/devices.yaml`의 `id`)와 한방 화면 이름 "팔로워 1 · 2"(#100)와 같음. 리더 팔은 사람이 원격조작할 때만 쓰므로 여기 넣지 않음 |
| 픽셀 좌표 | 카메라 이미지 기준 (u, v), 왼쪽 위가 (0, 0). 모듈 밖으로는 내보내지 않고 Vision 안에서 `table`로 변환 |
| 시간 | `time.time()` 실수 초 (Unix time). 화면 표시만 사람이 읽는 형식 |
| ID | 소문자 + 숫자 + `_` (예: `soma_t`, `soma_t_0`). 칸 ID는 `S1`~`S7` · `H1` · `H2` |
| 데이터 교환 | Python `dataclass` ↔ JSON 상호 변환 가능해야 함 (`to_dict()` / `from_dict()`) |
| 로그 | 한 줄에 JSON 하나(`.jsonl`), `logs/` 폴더 (Git 제외) |

## 1. World State

카메라로 본 **지금 이 순간의 작업대 상태**입니다. Vision이 만들고, 나머지 모듈은 읽기만 합니다.

```python
@dataclass
class ObjectInfo:
    id: str               # 인스턴스 ID, 예: "soma_t_0"
    cls: str              # 물건 종류 = 물건 목록(config/worlds/soma.yaml)의 키, 예: "soma_t"
    confidence: float     # 0.0~1.0 인식 신뢰도
    pose_mm: tuple[float, float, float]  # table 좌표 (x, y, z) 물건 중심
    yaw_deg: float | None # 놓인 방향, 모르면 None
    slot_id: str | None   # 들어 있는 칸, 칸 밖이면 None

@dataclass
class Slot:
    id: str               # 칸 ID. 수납칸 "S1"~"S7" · 전달 칸 "H1" · "H2" (아래 "칸")
    zone: str             # "storage" | "work" | "assembly" | "handover". 소마 작업대는 "storage"(수납칸) · "handover"(전달 칸)만 씀
    center_mm: tuple[float, float, float]
    size_mm: tuple[float, float]   # 칸 크기 (x 길이, y 길이). 배치 최적화가 씀 (6장)
    occupied_by: str | None   # ObjectInfo.id 또는 None

@dataclass
class RobotState:
    state: str            # "IDLE" | "MOVING" | "HOLD" | "ESTOP" | "DISCONNECTED"
    calibrated: bool
    holding: str | None   # 그리퍼에 쥔 ObjectInfo.id

@dataclass
class HandInfo:           # 카메라에 보인 사람 손 하나 (D-18 · 9번)
    pose_mm: tuple[float, float, float]  # table 좌표 손 중심
    still: bool           # 멈춘 손인가 (기준은 아래 규칙)
    zone: str             # "human" | "handover_band" | "robot"  (빨간 선 기준, 0장)

@dataclass
class SafetyState:
    estop: bool           # 비상 정지 눌림
    human_in_zone: bool   # 참고용. 이 값만으로 안전을 판단하지 않음

@dataclass
class WorldState:
    scene_id: str         # 프레임 ID, 예: "frame_000123"
    timestamp: float
    objects: list[ObjectInfo]
    slots: dict[str, Slot]
    robots: dict[str, RobotState]   # 팔로워 2대. 키 = 팔 ID (0장, "follower_1" · "follower_2")
    hands: list[HandInfo]           # 보이는 손. 없으면 빈 목록
    safety: SafetyState
    valid: bool           # 카메라·보정이 정상이라 믿을 수 있는 상태인지
    trusted_arms: list[str] | None = None   # 이 화면을 믿을 수 있는 팔 쪽. None = 이 값을 내지 않음
    unsettled_slots: list[str] = field(default_factory=list)   # 상태가 바뀌는 중이라 아직 못 믿는 칸
```

> `robots`는 팔 2대(D-18 7번), `hands`는 보이는 손(9번), `Slot.size_mm`는 칸 크기(18번)다.
> 작업이 몇 단계인지 · 사람이 쓰는 중인 물건은 World State에 넣지 않습니다 (10번 → 5장 `TaskProgress`). World State는 **카메라가 본 그 순간**만 담습니다.

**칸 (소마큐브 작업대, 12/04 자리 확정)**
- 수납칸 `S1`~`S7`(로봇 구역) + 전달 칸 `H1` · `H2`(사람 구역), 모두 9칸입니다. 팔 1 쪽 수납칸은 `S1`~`S3`, 팔 2 쪽은 `S4`~`S7`입니다.
- 전달 칸 `H1` (60, 130)은 팔 1 전용, `H2` (520, 130)은 팔 2 전용입니다. 두 팔은 조각을 주고받지 않습니다.
- 칸은 50 × 50mm 테두리입니다. 조각 가운데가 **수납칸** 경계에서 15mm 안이면 가장 가까운 그 칸의 조각으로 봅니다 (`config/grasp.yaml` `slot_margin_mm`). **전달 칸**은 25mm 안입니다 (`handover_margin_mm`, 놓을 때도 같음). 정확한 좌표는 `config/slots_soma.yaml`과 [slots-soma.md](plan/slots-soma.md)에 있습니다.
- 다 쓴 조각은 수납칸 근처 **팔이 닿는 곳**(`config/safety.yaml` `checked_area_mm`)에 아무렇게나 두고 "정리해" — 각 팔이 자기 구역에서 닿는 조각을 모아 수납칸에 넣습니다 (D-01 · D-02). 정리 제안에는 그 팔을 지금 쓸 수 있고 그 팔이 칸 밖 집기를 하는 조각만 넣습니다. 지금은 두 팔 모두 칸 밖 조각을 집습니다 (`pick_place.DEFAULT_SETUPS`에 칸별 제한 `slot_grips` 없음). 빼는 조각은 이유와 함께 알립니다.
- 전달 칸 = **로봇이 사람에게 건네는 칸**. `zone: "handover"`. 사람이 돌려주는 칸이 아니라서 전달 칸에 있는 조각은 정리하지 않습니다 (decisions.md 9-2 #8).
- 칸 자리를 정한 근거는 [제안서](plan/proposals/2026-12-04_soma-slots-layout.md) 1장에 있습니다.
- 건넴 띠는 칸이 아니라 **영역**이라 `slots`에 넣지 않고 `config/zones.yaml`에 둡니다.

**규칙**
- `confidence`가 기준값(**임시 0.6**) 미만인 물건은 `objects`에 넣지 않습니다. 기준값은 `config/safety.yaml`의 `confidence_min`입니다. 숫자는 #7 학습 뒤 "오인식 0이 되는 가장 낮은 값"으로 정합니다 (3번).
- **조각은 기본 자세(`grasp.SHAPES`)로 누워 있다고 믿고** `pose_mm` · `yaw_deg`를 맞춥니다 (`config/grasp.yaml` `trust_flat`). 아래 경우에만 다른 자세로 봅니다. 그때 높이가 다르면 집지 않습니다.
  - 위 카메라 깊이로 잰 높이가 기본 자세보다 반 칸(12.5mm) 넘게 높을 때. 높이는 조각 둘레에 보이는 매트와 비교해 잽니다.
  - 조각 윤곽이 다른 자세와 분명히 더 잘 맞을 때 (겹침 점수 0.15 넘게 차이). 깊이가 있으면 높이가 같은 자세하고만 비교합니다.
  - 잰 높이가 그 조각의 어느 자세보다도 반 칸 넘게 높으면 (다른 조각 위에 얹힘) `yaw_deg`를 `None`으로 둡니다. 집지 않습니다.
- `yaw_deg`가 `None`이면 바로 거절하지 않고 새 사진을 3장까지 더 본 뒤에 못 집는다고 알립니다 (조립 · 말로 시킨 일).
- **칸 상태(`occupied_by`, `slot_id`)는 3프레임 연속 같은 결과일 때만 바꿉니다** (3번). 손이 칸을 잠깐 가린 것을 사건으로 착각하지 않게 하려는 것입니다.
- 같은 종류가 여러 개면 `id` 끝에 `_0`, `_1`을 붙입니다.
- 로봇이 움직이는 중에 찍은 프레임은 `valid=False`로 둡니다. 계획과 결과 확인에는 `valid=True`만 씁니다.
- **팔 쪽별 믿음** (`config/hanbang_v2.yaml` `safety.world_by_arm`, 기본 꺼짐 — 노트북 부하와 실물 확인 전): 한 팔만 움직일 때 다른 팔 쪽을 계속 쓰기 위한 값입니다. `valid`의 뜻은 바뀌지 않습니다.
  - `trusted_arms`: `valid=False`여도 그 팔 쪽 작업대는 믿을 수 있는 팔 ID 목록입니다. 팔 쪽은 x 300(`handover_band.yaml` `split_x_mm`)으로 나눕니다. `None`이면 `valid`만 봅니다. 빈 목록이면 어느 쪽도 믿지 않습니다.
  - `unsettled_slots`: 3프레임 규칙으로 상태가 바뀌는 중이거나, 비었는지 아직 모르는 칸입니다. `trusted_arms`에 든 팔 쪽이어도, `valid=True`여도 이 칸은 쓰지 않습니다. `trusted_arms`가 `None`이면 읽지 않습니다.
  - 한 팔이 움직이는 동안의 화면은 `WorldLoop.latest(by_arm=True)`로 물을 때만 나옵니다. 인자가 없으면 기능을 껐을 때와 같습니다: `None`이거나, 읽는 순간 움직임이 보이면 `valid=False`입니다.
  - 믿지 못하는 쪽의 물건과 칸은 목록에 남아 있어도 계획과 결과 확인에 쓰지 않습니다.
  - 지금은 **조립 흐름만** 이 값을 읽습니다. `app/core/arm_view.arm_view(ws, arm)`이 그 팔 몫의 World State(`valid` · 칸)로 바꿔 예전 코드에 넘깁니다. 말로 시킨 일 · 정리 · 접기는 아직 `valid`만 봅니다.
- **멈춘 손(`still`)** = 0.5초 동안 40mm 이내로 움직인 손. 시작값이며 시험하면서 조정합니다 (`config/handover_band.yaml` 의 `still`, 9번).
  - 손 감지는 손마다 번호를 주지 않습니다. 그래서 0.5초를 덮는 지난 손 감지마다 그 손에서 40mm 안에 손이 있어야 멈춘 손입니다. 막 보이기 시작한 손 · 손 감지가 2초 넘게 끊겼다 다시 돈 뒤의 손은 0.5초가 지나야 멈춘 손이 됩니다.
  - 계산하는 곳: `app/core/hand_zone.StillTracker` (한방 v2 두뇌의 손 감지마다).
- 팔이 쥔 것(`RobotState.holding`)은 지금 조립 흐름이 쥐고 기다리는 조각만 채웁니다 (그 밖은 `null`).
- 팔 하나만 세운 팔(5장 "손이 보일 때")의 `state`는 `"HOLD"`입니다. `"ESTOP"`은 모두 정지일 때만 씁니다 (팔 하나라도 `"ESTOP"`이면 가드레일이 모든 계획을 거절하기 때문). 가드레일은 `HOLD` 팔도 쓸 수 있는 팔로 셉니다. 그 팔을 작업에 넣지 않는 것은 두뇌가 합니다.
- 손 `zone`은 빨간 선 기준 3구역입니다. 각 구역에서 로봇이 하는 일은 5장 "손이 보일 때"를 따릅니다.

**JSON 예시**

```json
{
  "scene_id": "frame_000123",
  "timestamp": 1764147600.12,
  "objects": [
    {"id": "soma_t_0", "cls": "soma_t", "confidence": 0.93,
     "pose_mm": [135.0, 365.0, 20.0], "yaw_deg": null, "slot_id": "S1"}
  ],
  "slots": {
    "S1": {"id": "S1", "zone": "storage", "center_mm": [135.0, 365.0, 0.0], "size_mm": [50.0, 50.0], "occupied_by": "soma_t_0"},
    "H1": {"id": "H1", "zone": "handover", "center_mm": [60.0, 130.0, 0.0], "size_mm": [50.0, 50.0], "occupied_by": null},
    "H2": {"id": "H2", "zone": "handover", "center_mm": [520.0, 130.0, 0.0], "size_mm": [50.0, 50.0], "occupied_by": null}
  },
  "robots": {
    "follower_1": {"state": "IDLE", "calibrated": true, "holding": null},
    "follower_2": {"state": "MOVING", "calibrated": true, "holding": "soma_l_0"}
  },
  "hands": [
    {"pose_mm": [300.0, 185.0, 80.0], "still": true, "zone": "handover_band"}
  ],
  "safety": {"estop": false, "human_in_zone": false},
  "valid": true
}
```
> 칸 `S1` · `H1` · `H2`의 가운데와 크기는 `config/slots_soma.yaml` 값과 같습니다. 나머지 숫자(신뢰도, 손 위치 등)는 설명용 가짜 값입니다.

## 2. 설정 파일: 물건·칸·작업 설명서

**범용성의 핵심**입니다. 새 작업을 추가할 때는 이 파일들만 바꾸고 엔진 코드는 고치지 않습니다.

### `config/worlds/<world>.yaml` — 다룰 수 있는 물건 (예: `config/worlds/soma.yaml`)

```yaml
soma_t:
  display_name: T 조각
  desc: T자 4칸                # 계획기 프롬프트용 설명 (선택)
  color: 노랑                  # 실물 조각 색
  aliases: [T, T 조각, T자, 티 조각, 노란 조각, ...]   # 계획기가 사용자 말과 연결할 때 사용
  size_mm: null                # 실측 전 (확인 필요)
  graspable: true
```

- 한방 v2가 쓰는 물건 목록은 `config/hanbang_v2.yaml`의 `world: soma`가 정합니다. 소마 조각 7개(`soma_v` · `soma_l` · `soma_t` · `soma_z` · `soma_a` · `soma_b` · `soma_p`) 등이 들어 있습니다.
- 읽는 곳: `app/core/planner.py` (`load_world`).

### `config/zones.yaml` — 칸이 아닌 영역 (D-18 · 7 · 8 · 16번)

```yaml
handover_band: {x_min: 0, x_max: 600, y_min: 110, y_max: 230}  # 건넴 띠 (mm, 양 끝 포함, D-20)
red_line: ...        # 빨간 선 위치 (mm)   ⏳ 미정 — 있어도 되지만 아직 읽지 않음
shared: []           # 두 팔이 같이 들어갈 수 있는 공유 구역 (사각형 목록)  ⏳ 미정 — 아직 읽지 않음
```

- `handover_band`는 꼭 있어야 하고, 네 값(`x_min` · `x_max` · `y_min` · `y_max`)만 받습니다. 모두 숫자이고 작은 값이 큰 값보다 작아야 합니다.
- 구역은 y로 나눕니다: `y < y_min` = 사람 구역, 띠 가로 안에서 `y_min ≤ y ≤ y_max` = 건넴 띠, 나머지 = 로봇 구역. 띠 가로 밖인데 y가 띠 이상이면 로봇 구역입니다.
- 읽는 곳: `app/core/hand_zone.py`. 파일이 없거나 형식이 틀리면 기본값 없이 실패하고, 한방 v2는 구역을 모르는 것으로 봅니다. `config/grasp.yaml` `keep_going: false`면 **손이 보이면 다 멈춤**으로 물러납니다 (5장 "손이 보일 때").
- 코드는 이 파일에서 읽고 숫자를 코드에 쓰지 않습니다.

### `config/handover_band.yaml` — 건넴 띠 건네기 (D-14 · D-20)

```yaml
split_x_mm: 300            # 띠를 나누는 x: 이하 = 왼쪽 팔, 초과 = 오른쪽 팔
arms: {left: follower_1, right: follower_2}
still: {window_s: 0.5, tol_mm: 40}   # 멈춘 손 (1장 HandInfo.still)
release_frames: 3          # 팔 하나만 세운 뒤, 위험한 손이 이만큼 연속 안 보이면 풂
hand_z_mm: 130             # 손 위에 놓는 손끝 높이 (매트 위 mm). 손 높이를 몰라 여유를 둠 (12/11 빈 집게 실측 60~90). 2층 칸을 잡은 조각은 손끝보다 더 아래로 나온 만큼 (25) 높여 놓음
release_near_mm: 40        # 건네는 동안 받을 손이 놓을 곳에서 이만큼 넘게 벗어나면 열지 않고 섬
wait_mm: {follower_1: [150, 255, 150], follower_2: [450, 255, 150]}  # 기다리는 자리: 쥐고 기다리는 손끝 [x, y, 높이]
path_y_mm: [130, 270]      # 손 위로 가는 길이 지나도 되는 y 범위 (x 는 그 팔 쪽 띠)
palm_offset_mm: {follower_1: [-15, 69], follower_2: [15, 69]}  # 위 카메라 손바닥 → 놓을 곳 (없으면 보정 안 함)
arrival: {grip_near_mm: 100, xy_mm: 40, z_mm: 60, wait_s: 1.5, hold_s: 1.0}  # 손바닥 위 그리퍼 도착으로 놓기 (hand3_v3)
hand_height: {use: false, side_still: false, clear_mm: 20, min_z_mm: 100, max_z_mm: 190}  # 잰 손 높이에 맞춰 놓기 · 가려진 손을 측면으로 확인
```

- `palm_offset_mm` 만 빼도 됩니다 (보정 없이). 손이 매트에서 떠 있어 바닥 기준 위 카메라 보정으로 본 손바닥은 놓을 곳보다 사용자 쪽에 찍힙니다 (12/11 실측: 토크 끈 팔을 받는 손 위에 대고 12번). 어느 팔 값을 쓸지는 손바닥 x 로 정합니다 (`split_x_mm` 이하 = 왼쪽 팔).
- `config/grasp.yaml` `palm_fixed: true`(기본, 12/17)면 처음 본 손바닥 자리에 고정해 놓습니다. 가는 중 · 놓기 전에 손바닥 · 그리퍼 도착 · 받을 손을 다시 보지 않아, 아래 `arrival` · `release_near_mm` 규칙은 쓰지 않습니다. 아래는 `palm_fixed: false`일 때입니다.
- `arrival` 은 손바닥 모델이 hand3_v3 (`gripper_on_palm` 클래스가 있는 모델) 일 때만 씁니다. 빼면 위 값을 쓰고, 넣으면 다섯 값이 모두 있어야 합니다.
  - 가는 중: 놓을 곳에서 `release_near_mm` 안의 손바닥이나 `grip_near_mm` 안의 그리퍼 도착이 보이면 계속 갑니다. 둘 다 안 보인 채 `hold_s` 가 지나면 그 자리에 섭니다.
  - 열기: 손끝이 놓을 곳의 수평 `xy_mm` · 높이 `z_mm` 안에 오고 그리퍼 도착이 보여야 집게를 엽니다. `wait_s` 안에 안 되면 놓지 않고 섭니다. 첫 열기 명령을 보내기 바로 직전에 한 번 더 봅니다.
  - 여는 중: `hold_s` 규칙은 같습니다 (그리퍼가 손을 가림). 다만 도착이 안 보이는데 받던 손이 놓을 곳 밖에 새로 보이면 기다리지 않고 바로 섭니다.
  - v2 모델이거나 모델이 없으면 예전처럼 받을 손이 `release_near_mm` 안이면 엽니다 (v2 는 그 팔 쪽 띠에 손이 둘 이상이면 열지 않음).
- `hand_height` 를 빼면 둘 다 끕니다. 넣으면 다섯 값이 모두 있어야 합니다.
  - `use`: 조각 바닥이 잰 손 윗면보다 `clear_mm` 위에 오는 높이에서 놓습니다. `min_z_mm` 아래로는 안 내려가고, `max_z_mm` 보다 높아야 하면 놓지 않고 손을 낮춰 달라고 합니다. 높이를 못 재면 `hand_z_mm` 를 씁니다.
  - `side_still`: 위 카메라에서 손이 안 보일 때만, 측면 카메라가 손이 그대로라고 확인하면 이어 갑니다. 다른 자리에 보이거나 측면도 모르면 예전처럼 섭니다.
  - 둘 중 하나라도 켜면 조립하는 동안 측면 화면에서도 손바닥을 찾습니다 (`app/vision/side_give.py`, `app/ui/v2/runtime.py`). 건네기를 시작할 때 잰 높이나 못 잰 이유를 사건 기록에 "손 높이" 로 남깁니다.
- 모든 숫자는 시작값입니다 (실제 팔로 아직 확인하지 않음). 빠진 값 · 모르는 키 · 틀린 값은 기본값 없이 실패하고, 한방 v2는 조립 흐름 없이 켜집니다 ("준비 안 됨"에 이유).
- 읽는 곳: `app/skills/band_handover.py` (`load_settings`). 쓰는 곳: 조립 흐름 `app/core/assembly.py` · 두뇌.

### `config/slots_soma.yaml` — 칸 위치 (소마큐브 작업대)

```yaml
slot_mm: [50, 50]     # 칸 테두리 바깥 크기
storage:              # 수납칸 7개
  S1: {center_mm: [135, 365], arm: follower_1}
  S2: {center_mm: [215, 365], arm: follower_1}
  S3: {center_mm: [135, 295], arm: follower_1}
  S4: {center_mm: [385, 365], arm: follower_2}
  S5: {center_mm: [465, 365], arm: follower_2}
  S6: {center_mm: [385, 295], arm: follower_2}
  S7: {center_mm: [465, 295], arm: follower_2}
handover:             # 전달 칸 — 사람에게 건네는 칸
  H1: {center_mm: [60, 130], arm: follower_1}
  H2: {center_mm: [520, 130], arm: follower_2}
```

- `storage` 칸은 `zone: "storage"`, `handover` 칸은 `zone: "handover"`인 `Slot`이 됩니다. 높이(z)는 0, 크기는 `slot_mm`입니다.
- `arm`은 그 칸에 닿는 팔입니다.
- 칸에 `checked: false`를 붙이면 그 팔로 집고 놓는 것을 아직 확인하지 않은 칸으로 보고, 가드레일에 닿는 칸으로 넘기지 않습니다. 지금 붙은 칸은 없습니다.
- 읽는 곳: `app/core/layout.py` (`load_soma_slots`).

### `tasks/<task_id>.yaml` — 작업 설명서 (예정, D-18 · 12번)

작업 설명서를 읽는 코드는 아직 없습니다. 지금 `tasks/`에는 README.md만 있습니다. 어떤 작업의 설명서를 처음 만들지는 정하지 않았습니다 (D-07). 아래는 합의한 형식입니다.

```yaml
task_id: <작업 ID>
name: <사람이 읽는 이름>
domain: assembly             # assembly | household ...
required_objects: [<물건 ID>, ...]   # 물건 목록(config/worlds/<world>.yaml)의 키
layout_hint: <자연어 힌트>   # LLM이 참고만 함
setup:                       # 시작할 때 옮길 것
  - {move: <물건 ID>, to: <칸 ID>}
steps:                       # 순서와 목표 칸
  - {id: 1, uses: [<물건 ID>], target_slot: <칸 ID>}
  - {id: 2, uses: [<물건 ID>], target_slot: <칸 ID>}
after:                       # 선택: 선후관계. 없으면 steps 순서대로
  2: [1]                     # 2번은 1번 뒤에만
```

순서가 고정되지 않는 작업은 `steps` 항목에 선택 필드 `skill` · `when` · `repeat`를 씁니다.

```yaml
steps:
  - {id: 1, skill: unfold_corner, when: 접힌 모서리가 있을 때만, repeat: 접힌 모서리 수만큼}
  - {id: 2, skill: fold_half, repeat: 2}
```

| 필드 | 필수 | 뜻 |
|---|---|---|
| `setup[]{move, to}` | 선택 | 작업 시작 때 물건을 칸으로 옮김 |
| `steps[]{id, uses, target_slot}` | `id` 필수 | 단계. `uses` = 그 단계에 쓰는 물건, `target_slot` = 놓을 칸 |
| `steps[].skill` · `when` · `repeat` | 선택 | 순서가 고정되지 않는 작업용 |
| `after` | 선택 | 단계 id → 먼저 끝나야 하는 단계 id 목록 |

> 위 `skill` · `when` · `repeat` 예시는 형식을 보여 주는 초안 값입니다. 작업 설명서 파일은 아직 없습니다 ([workspace.md](plan/workspace.md) 8장). `when` · `repeat`를 사람 말로 둘지 정해진 값으로 둘지는 이 형식을 쓰는 작업을 만들 때 정합니다.

**규칙:** `required_objects`의 모든 값은 물건 목록(`config/worlds/<world>.yaml`)에 있어야 합니다. `uses` · `setup.move`도 `required_objects` 안에 있어야 하고, `target_slot` · `setup.to`는 칸 설정(소마 작업대는 `config/slots_soma.yaml`)에 있어야 합니다. 읽는 코드를 만들 때 시작할 때 검사해서 없으면 실행하지 않게 합니다.

## 3. Plan: LLM 출력 형식

LLM은 아래 JSON **만** 출력합니다. OpenVINO GenAI의 JSON schema 제약 출력(`StructuredOutputConfig`)에 이 스키마를 그대로 넣습니다.

작은 모델이 틀리지 않도록 **평평한 구조**로 만들었습니다. Skill마다 인자 모양을 다르게 하지 않고, 쓰지 않는 칸은 `null`입니다.

```json
{
  "type": "object",
  "properties": {
    "decision": {"enum": ["execute", "ask", "reject"]},
    "goal": {"type": "string"},
    "task_id": {"type": ["string", "null"]},
    "steps": {
      "type": "array",
      "maxItems": 12,
      "items": {
        "type": "object",
        "properties": {
          "skill": {"enum": ["pick_place", "hand_over", "optimize_layout", "verify_result"]},
          "object_id": {"type": ["string", "null"]},
          "slot_id": {"type": ["string", "null"]}
        },
        "required": ["skill", "object_id", "slot_id"]
      }
    },
    "question": {"type": ["string", "null"]},
    "reason": {"type": ["string", "null"]}
  },
  "required": ["decision", "goal", "task_id", "steps", "question", "reason"]
}
```

| decision | 의미 | 함께 채우는 칸 |
|---|---|---|
| `execute` | 실행할 계획이 있음 | `steps` |
| `ask` | 모호해서 사용자에게 물어봄 | `question` (steps는 빈 배열) |
| `reject` | 할 수 없거나 위험함 | `reason` (steps는 빈 배열) |

**예시: "T 조각 줘" (후보가 하나일 때)**

```json
{"decision": "execute", "goal": "T 조각 전달", "task_id": null,
 "steps": [
   {"skill": "hand_over", "object_id": "soma_t", "slot_id": null}
 ],
 "question": null, "reason": null}
```

계획기는 물건 종류(`soma_t`)를 냅니다. 한방 v2는 가드레일에 넣기 전에 World State를 보고 물건 하나(`soma_t_0`)로 바꿉니다 (`app/ui/logic.to_core_plan`).

**규칙**
- 스키마는 **형식**만 보장합니다. 존재하는 물건인지, 칸이 비었는지 같은 **의미 검사는 가드레일이** 합니다.
- 위 4개는 지금 등록된 Skill입니다. 스키마의 `skill` 목록은 `app/core/planner.py` `SCHEMA`에 적혀 있습니다. D-18 · 15번은 Registry(5장)에서 만들어 넣기로 했지만 아직 그렇게 하지 않습니다. 새 Skill은 `config/safety.yaml` `skills:`와 `SCHEMA`에 한 줄씩 넣습니다.
- **Plan에는 팔을 넣지 않습니다** (7번). 어느 팔이 할지는 두뇌와 Skill이 정합니다 (5장 "팔 2대").
- `hand_over`는 `slot_id: null`입니다. 집는 팔이 닿는 전달 칸(`H1` · `H2`)을 가드레일과 Skill이 정합니다. 말로 시킨 건네기는 전달 칸에만 놓고, 손 위 건네기는 조립 흐름에만 있습니다 (5장 "건넴 띠 건네기").
- LLM에 넣는 입력: 사용자 말, 물건 목록, Skill 목록, 칸 목록, World State 요약(보이는 물건 · 빈 칸, `app/ui/ai.with_world_state`). 좌표 · 손 위치는 넣지 않습니다.
- 확실한 요청은 LLM 없이 규칙으로 계획합니다 (`app/core/planner.plan_hybrid`, 7장).

## 4. 가드레일 판정

```python
@dataclass
class GateDecision:
    verdict: str              # "OK" | "ASK" | "REJECT"
    reason_code: str | None   # 8장 실패 코드
    message: str              # 사용자에게 보여 줄 한국어 문장
    checked_plan: Plan | None # OK일 때 실행할 계획 (가드레일이 바꾸지 않음)
```

**가드레일 검사 목록 (순서대로, 하나라도 걸리면 멈춤)**

| # | 검사 | 실패 시 |
|---|---|---|
| 1 | 비상 정지 눌림 / World State `valid=False` / 쓸 팔이 모두 미보정 | REJECT (`ESTOP` · `STATE_INVALID`) |
| 2 | Plan이 스키마에 맞는가 | REJECT (`PLAN_SCHEMA`) |
| 3 | `skill`이 Registry에 있는가 | REJECT (`UNKNOWN_SKILL`) |
| 4 | `object_id`가 등록됐고 지금 World State에 있는가 | 등록 안 됨: REJECT (`OBJECT_NOT_FOUND`) / 등록됐지만 안 보임: ASK (`OBJECT_NOT_FOUND`, 어디 있는지 되물음, #89) — 되묻기는 5~8번을 끝까지 본 뒤 다른 거절이 없을 때만 |
| 5 | 같은 종류가 여러 개인데 사용자가 특정하지 않았는가 | ASK (`AMBIGUOUS`) |
| 6 | 목표 칸이 존재하고 비어 있는가 | REJECT (`SLOT_OCCUPIED`) |
| 7 | 목표 좌표가 작업 가능 범위 안인가 (**집을 곳과 놓을 곳에 모두 닿는 쓸 수 있는 팔이 하나라도 있는가**). 칸에 든 물건 = 그 칸과 목표 칸에 닿는 팔 (칸 네모 밖에 걸친 물건은 그 자리도 그 팔의 `checked_area_mm` 안이어야 함), 팔이 쥔 물건 = 그 팔이 목표 칸에 닿아야 함, **칸 밖에 놓인 물건 = 그 자리 `pose_mm` (x, y)가 그 팔의 `checked_area_mm`(`config/safety.yaml`, 사람만 고침) 안이고 그 팔이 목표 칸에도 닿을 때만** | REJECT (`OUT_OF_REACH`, 칸 밖 물건이 범위 밖이면 "팔이 닿지 않는 곳에 있어요") |
| 8 | 단계 수 ≤ 12, 재시도 예산 남음 | REJECT (`BUDGET_EXCEEDED`) |
| 9 | (각 단계 실행 직전) 목표가 **다른 팔이 예약한 공유 구역**인가 (7번) | 기다렸다 다시 검사 (`ARM_CONFLICT`). 공유 구역을 정하지 않아 아직 없음 |

- 1~8은 Plan을 받았을 때 한 번, 9는 팔이 예약 상태가 계속 바뀌므로 단계마다 실행 직전에 봅니다.
- 1번 뒤에 위험한 말(`app/core/planner.py` `DANGER`)이면 계획과 상관없이 거절합니다. 3번 뒤에는 말에서 빼라고 한 물건이 계획에 들어 있으면 거절합니다. 둘 다 `reason_code`는 `None`입니다.
- 계획기가 `decision: "ask"`를 내면 `ASK` (`AMBIGUOUS`), `"reject"`를 내면 `REJECT` (`reason_code` `None`, 9-3 19번)입니다.
- **사람에게 묻든 바로 실행하든 가드레일은 똑같이 검사합니다** (11번). 묻는지는 누가 먼저 시작했나로만 정합니다 (5장 "확인"). 바로 실행할 때도 실행 직전에 지금 World State로 다시 검사합니다.
- LLM은 가드레일 규칙을 바꿀 수 없습니다. 규칙은 코드와 `config/safety.yaml`에만 있습니다.

## 5. Skill과 실행 결과

```python
class Skill(Protocol):
    name: str
    def check_precondition(self, step: PlanStep, world: WorldState) -> str | None:
        """실행 가능하면 None, 아니면 실패 코드"""
    def execute(self, step: PlanStep, world: WorldState) -> SkillResult: ...

@dataclass
class SkillResult:
    status: str               # "SUCCESS" | "FAILED" | "UNAVAILABLE" | "HOLD"
    failure_code: str | None
    observations: dict        # 예: {"placed_on": "H1", "arm": "follower_1", "duration_s": 6.2}
    started_at: float
    finished_at: float
```

**Skill Registry (D-18 · 15번):** 등록된 Skill 목록표는 한 곳(`config/safety.yaml`의 `skills:`)에만 둡니다. 가드레일 3번 검사가 이 목록을 씁니다. 새 동작 = 목록에 한 줄. Skill 이름 → 구현 연결은 `app/skills/registry.py`입니다.

| Skill | 사용하는 칸 | 하는 일 | 성공 판정 | 구현 |
|---|---|---|---|---|
| `pick_place` | object_id, slot_id | 물건을 집어 목표 칸에 놓음 | 놓은 뒤 World State에서 물건이 목표 칸에 있음 | `PickPlaceSkill` |
| `hand_over` | object_id | 물건을 집는 팔의 빈 전달 칸(`H1` · `H2`)에 놓음 | 물건이 전달 칸에 있음. `observations["placed_on"]` = 전달 칸 ID | `HandOverSkill` |
| `optimize_layout` | 없음 | 정리 계산을 돌려 pick_place 목록(제안)으로 펼침 | `HOLD` + 제안 | `app/skills/optimize_layout.py` |
| `verify_result` | object_id, slot_id | 지정한 물건이 지정 칸에 있는지 확인 | 일치 | 구현 전 (`UNAVAILABLE`) |

- `PickPlaceSkill` · `HandOverSkill`은 `app/skills/pick_place.py`에 있습니다.
- `pick_place`는 **수납칸**에 놓을 때 조각을 다음에 다시 집기 쉬운 방향으로 돌려 놓습니다 (`config/grasp.yaml` `place_turn`). 칸 · 조각마다 집기 쉬운 방향은 `config/place_yaw.yaml`에 있고, 칸 자리나 팔 보정이 바뀌면 `spikes/place_yaw_table.py`로 다시 만듭니다. 돌린 각도는 `observations.place_turn_deg`(위에서 봐서 반시계, 0 = 안 돌림)입니다. 지금 방향으로도 집기 쉽거나, 조각이 기본 자세로 눕지 않았거나, 돌려서는 놓을 길이 없으면 돌리지 않고 놓습니다.
- 집게를 똑바로 세워서는 잡는 법이 없으면 5° · 10° 순으로 기울여 다시 찾습니다 (`config/grasp.yaml` `tilt_max_deg`, 0 = 안 기울임). 정리 · 전달 칸 · 조립 집기가 같습니다. 옆 조각 위치를 모르거나 확실하지 않은 검출이 있으면(`WorldLoop.sees_all()`이 거짓) 기울이지 않습니다. 기울인 각도는 `pick_place` · `hand_over`의 `observations.grasp_tilt_deg`, 조립 집기의 `observations.held.tilt_deg`입니다 (0 = 세움). `held.center_mm`은 잡은 칸 가운데의 매트 좌표 (x, y)입니다.
- `ask_user`는 Skill이 아니라 Plan의 `decision: "ask"`로 처리합니다. `detect_objects`도 Skill이 아닙니다.
- 손 위 건네기는 Skill `hand_over`가 아니라 조립 흐름(`app/skills/band_handover.py`)이 합니다. 집게를 열면 건넨 것으로 셉니다 (아래 "건넴 띠 건네기").
- **양팔 Skill (17번):** 두 팔이 같은 물건을 같이 잡는 동작은 Skill 하나로 묶습니다. 시작할 때 **두 팔과 필요한 구역을 한꺼번에 예약**하고, 그 안에서 두 팔을 같이 제어합니다. 이런 Skill은 아직 없습니다.

### 팔 2대 배정 (D-18 · 7번)

Plan에는 팔이 없습니다. 두뇌가 그때 쉬는 팔을 작업에 넘기고, Skill이 그중에서 아래 순서로 고릅니다.

1. 목표 칸에 **닿는 팔만** 후보
2. 둘 다 쉬고 있으면 **더 가까운 팔**
3. 가까운 팔이 일하는 중이면 **쉬고 있는 다른 팔**이 대신
4. 닿는 팔이 모두 일하는 중이면 먼저 끝나는 팔을 기다림

- 4번은 아직 없습니다. 음성 명령은 앞 실행이 도는 중이면 보류하고 이유를 말합니다 (`app/core/brain.py`).
- 다음 조각을 다른 팔이 미리 집는 것은 조립 흐름이 합니다 (아래 "건넴 띠 건네기").
- **공유 구역**(두 팔이 같이 들어갈 수 있는 곳, `config/zones.yaml`)에는 **한 번에 한 팔만** 들어갑니다. 들어가기 전에 예약하고, 못 하면 기다립니다 (가드레일 9번, `ARM_CONFLICT`). 공유 구역은 아직 정하지 않았고 예약 코드도 없습니다. 지금은 두 팔이 같이 닿는 칸이 없고, 건넴 띠는 x 300으로 팔마다 나눕니다.

### 작업 진행 상태 (D-18 · 10번)

카메라가 본 것(World State)과 프로그램이 기억하는 것을 나눕니다. 진행 상태는 World State에 넣지 않습니다.

```python
@dataclass
class TaskProgress:
    task_id: str | None
    current_step: int | None   # 지금 단계 id (tasks/*.yaml의 steps[].id)
    done_steps: list[int]
    in_use: list[str]          # 사람이 쓰는 중인 물건 ObjectInfo.id
    mode: str                  # "confirm" | "auto". v2에는 자동 모드가 없다 (아래 "확인")
```

- `TaskProgress`는 `app/core/types.py`에 형식만 있고, 지금 코드는 쓰지 않습니다.
- 조립 진행(건넨 조각 · 쓴 조각)은 조립 흐름(`app/core/assembly.py`)과 두뇌가 따로 기억합니다.

### 확인 (D-01 · D-18 11번)

누가 먼저 시작했나로 나눕니다. v2에는 자동 모드가 없습니다. 설정은 `config/hanbang_v2.yaml`의 `confirm_commands: false`입니다.

| 일 | 묻는가 |
|---|---|
| 사람이 시킨 일 ("T 조각 줘") | 가드레일 통과 뒤 바로 실행 |
| 사람이 시킨 접기 ("팔 접어 줘") · [준비 자세로] 버튼 | 바로 실행 |
| 정리 말만 ("정리해 줘") | 정리 제안을 묻고 "응"이면 실행 |
| 로봇이 먼저 하는 일: 정리 제안 | 묻고 "응"이면 실행 |
| 로봇이 먼저 하는 일: 쓰다가 다시 연결한 팔이 범위 밖일 때 준비 자세 제안 | 묻고 "응"이면 실행 |
| 로봇이 먼저 하는 일: 앱을 켰을 때 · 일이 잘 끝났을 때 접기 | 묻지 않음, "팔을 접을게요"를 말한 뒤 움직임 |
| 로봇이 먼저 하는 일: 칸 밖 조각 자동 정리 (`auto_tidy_s`) | 묻지 않음, "칸 밖 조각을 칸에 정리할게요"를 말한 뒤 움직임 |
| 범위 밖에 있는 팔에 일을 시킴 | 묻지 않음. 팔이 먼저 스스로 돌아온 뒤 그 일을 함 (`fold_anywhere`) |
| 가드레일 되묻기 (`ASK`) | 다시 말해 달라고 함 |
| 맡긴 정리 ("다녀올게. 정리해 둬") | 그 말이 확인 |
| "조립 시작" | 그 말이 확인. 새 조립이면 "조각 전달을 시작할까요?"만 물음 |
| "이어서 줘" · "하던 거 마저 해 줘" · "나머지 줘" · "조립 재개해 줘" | 그 말이 확인. 멈춘 조립이 있을 때만 이어 함. 없으면 "조립 시작"을 안내. 손이 비키기를 기다리는 일이 있으면 그 일을 그대로 기다림 |
| "계속" · "이어서" · "다시 시작해" (짧은 말) | 이어 할지 묻는 질문의 대답으로만 받음 |
| "정지 풀고 이어서 해 줘" | 정지 중이면 정지를 풀지 먼저 묻고, 풀린 뒤 이어 할지 다시 물음 |
| "접고 조립 시작"처럼 접기와 조립을 함께 시킨 말 | 움직이지 않고 하나씩 말해 달라고 안내 |

- "응"은 말(또는 설정 탭 글자 칸)로만 받습니다. 화면 버튼으로 로봇 계획을 승인하지 않습니다. 화면 확인 창은 앱 조작(토크 끄기)만 확인합니다.
- 질문 · 인사는 계획기 · 가드레일을 거치지 않고 말로만 대답합니다 (`app/core/answer.py`).
- 가드레일은 묻는지와 상관없이 똑같이 검사하고, 실행 직전에 지금 World State로 다시 검사합니다 (4장).

### 손이 보일 때 (D-18 · 16번, 🧭 방향만)

1장 `HandInfo.zone` 기준으로 합니다.

| 손이 있는 곳 | 로봇 |
|---|---|
| 사람 구역 | 무시하고 계속 일함. 팔이 사람 쪽에 나가 있다가 돌아오는 동안만, 그 팔 150mm 안이면 로봇 구역 손처럼 멈춤 |
| 건넴 띠 · 멈춘 손 | 건네기 신호 (조립 흐름이 그 쪽 팔로 손 위에 놓음, 아래 "건넴 띠 건네기") |
| 로봇 구역 | `keep_going: true`(기본, 12/16): 움직이는 팔을 손 때문에 바로 세우지는 않음. 조립은 손 가까운 팔(손 위치를 모르면 모든 팔)이 새 집기를 시작하지 않고 기다리고, 칸에 놓기 · 칸 쪽으로 돌아가기 직전 그 팔 가까이 손이 보이면 그 팔만 세움 (아래 목록). `false`: 손 가까운 팔만 멈추고, 손이 3프레임 연속 안 보이면 다시 움직임 |

*(D-20, 12/07 · 12/11)* 건넴 띠는 x 0~600 전체, y 110~230이다. 사람 구역은 y 110 미만, 로봇 구역은 y 230 초과다. y 는 위 카메라 손 중심 기준이다. "가까운 팔"은 받침 회전축까지 거리가 가장 짧은 팔이라 거리 기준 숫자는 없다. 띠에서 손이 멈추면 x 300 기준 왼쪽은 팔 1, 오른쪽은 팔 2가 건네고, 건네는 동안 다른 팔은 계속 일한다.

한방 v2가 손을 보고 하는 일 (D-20, `app/core/brain.py` · `app/core/assembly.py`). 비상 정지는 Pico가 맡습니다.

`keep_going`과 상관없이 하는 것:

- 두뇌는 로봇 구역 손 가까운 팔(손 위치 · 구역을 모르면 모든 팔)을 조립 흐름에 넘깁니다 (`assembly.tick`의 `danger`). 그 팔은 새 집기를 시작하지 않고 기다립니다.
- 조립 흐름은 칸에 놓기 · 칸 쪽으로 돌아가기 직전과 걸음 사이에 그 팔 가까이 로봇 구역 손이나 전달 칸 손을 봅니다 (`Assembly.slot_ok` · `zone_ok`). 보이면 그 팔만 세우고 "손이 보여서 팔 N을 세웠어요. 손을 빼면 돌아갈게요."라고 말합니다.
- 전달 칸 가운데 `hand_clear_mm` 안의 손이 보이면 그 칸에 놓지 않습니다.
- 사람 구역 · 건넴 띠 손은 그대로 두고 계속 일합니다.

`keep_going: false`일 때만 하는 손 정지 (`config/grasp.yaml` `keep_going: true`(기본, 12/16)면 `runtime.keep_going` → `brain.hand_stops = False`로 꺼짐: 움직이는 팔 손 정지 `Brain._hand_stop` · 손 감지 멈춤 정지 · 조립 시작 직전 손 확인):

- "가까운 팔" = 손에서 팔 받침 회전축까지 거리가 가장 짧은 팔 (거리 기준 숫자는 없음).
- 전달 칸(H1 · H2) 가운데에서 60mm(`config/grasp.yaml` `hand_clear_mm`) 안의 손은 구역과 상관없이 그 칸에 놓는 팔 가까이 있는 손으로 봅니다 (D-01: 전달 칸에 손이 있으면 놓지 않음).
- "움직이는 팔" = 관절값으로 움직임을 본 팔 ∪ 작업이 움직이라고 명령한 팔(`hub.commanded_arms()`, 명령을 보내기 직전부터) ∪ 시작한 지 1초가 안 된 작업이 잡은 팔.
- 로봇 구역 손 가까이 있는 팔이 움직이면 **그 팔만** 세웁니다 (`hub.stop_arm`). 그 팔을 잡은 작업은 다음 단계로 넘어가지 않고, 그 팔의 원격조작은 꺼집니다. 다른 팔과 작업은 계속합니다.
- 작업이 팔에 움직이라는 명령을 보내기 **직전**에도 마지막 손 감지로 같은 판단을 합니다 (`hub.command_check`, 작업 스레드). 손 감지와 손 감지 사이에 나가는 첫 명령도 그 팔 가까이 로봇 구역 손이 이미 보였으면 나가지 않습니다. 말 · 기록은 다음 두뇌 시계에서 합니다.
- 세운 팔 가까이 로봇 구역 손이 `release_frames`(3)번 연속 안 보이면 정지를 풉니다 (`hub.release_arm`). 음성 명령이었으면 묻지 않고 남은 단계를 이어 갑니다 (`_try_resume`). 이어 갈 때도 지금 World State로 다시 검사하고, 60초가 지나거나 새 말 · ■ 정지가 있었으면 버립니다. 손 위치를 모르는 손 감지는 안 보인 것으로 세지 않습니다. 그 팔 작업이 아직 끝나지 않았거나 모두 정지 중이면 풀지 않습니다. 조립 흐름이 세운 팔(집기 실패 · 받을 손이 벗어남, 아래)도 같은 규칙으로 풉니다.
- 구역 · 가까운 팔 · 움직이는 팔 중 하나라도 모르거나, 팔 하나 세우기가 실패하면 손이 보이는 것만으로 **모두** 세웁니다 (`stop_all`). 이때는 사람이 화면 [정지 풀기]를 누르거나 말로 풉니다 ("정지 풀어" → "작업대를 확인해 주세요. 정지를 풀까요?" → "응").

**팔별 작업 (D-20 D, `app/hw/hub.py`)**

- 작업(`start_job`)은 쓸 팔(`arms`)을 잡고 돕니다. 잡은 팔이 다른 작업과 겹치지 않으면 여러 작업이 동시에 돕니다. 작업은 잡은 팔만 받습니다.
- 음성 명령 작업은 그때 쉬는 팔을 모두 잡습니다 (조립 흐름이 쥐고 기다리는 팔 · 손 때문에 세운 팔은 뺌). 그래서 음성 명령 작업이 도는 동안에는 조립 흐름이 새 일을 시작하지 못합니다.
- ■ 정지(`stop_all`)는 그대로 모든 팔 · 모든 작업을 세웁니다.

**건넴 띠 건네기 (D-14 1단계 · D-20 1-3, `app/core/assembly.py`)**

- "조립 시작"이라고 말하면 시작합니다. 이 말이 확인이라 조각마다 묻지 않습니다 (D-01). 말 전체가 정한 문구일 때만 시작합니다 ("조립 시작" · "조립 시작해 줘" · "조립해 줘" · "조립하자" 등, 띄어쓰기 · 문장부호 무시). "조립 시작하지 마"는 시작하지 않습니다.
- 7조각이 다 보이는지 먼저 봅니다. 안 보이면 빠진 조각을 말합니다.
- 새 조립이면 "조각 전달을 시작할까요?"를 한 번 묻고 말로만 대답을 받습니다. 이어 하는 조립은 묻지 않습니다.
  - "응" · "시작해": 로봇이 첫 조각부터 고릅니다 (조립 1단계, D-14).
  - "아니" · "내가 할게" · "직접 할게": 팔은 펴지도 집지도 않고 기다립니다. 사람이 수납칸에서 첫 조각을 가져가면 쓴 조각으로 보고 다음 조각부터 건넵니다 (조립 2단계, D-14).
  - "취소" · "됐어" · "하지마": 시작하지 않습니다. 묻는 사이 정지가 있었으면 질문을 버립니다.
- 조각마다 공통 가드레일로 그 조각 건네기(`hand_over`)를 검사합니다. 건넴 띠에는 전달 칸이 없어서, 전달 칸 H1 · H2를 띠 그 팔 쪽의 대신으로 보고 (H1 = 팔 1 쪽, H2 = 팔 2 쪽) 칸에 무엇이 있든 빈 칸으로 놓고 검사합니다. 팔 · 물건 · 정지 · 닿는 범위 검사는 그대로입니다.
- 다음 조각은 판독기 계획(`app/core/reader_plan.py` `ReaderPlan`)이 정합니다 (`config/cube_live.yaml` `reader_led: true`). 해답 표(`soma.solutions`)에서 받침이 있고 이어지는 해답이 남는 자리 중, 지금 집을 수 있는 조각 안에서 조각 · 자리를 같은 확률로 뽑습니다. 해답 수 · LLM으로 고르지 않습니다.
  - 지금 조각(`shown`)과 자리는 화면에 점선으로 고정합니다. 못 집었을 때만 바꿉니다.
  - 그다음 조각(`queued`)은 지금 조각과 다른 팔 쪽에서 먼저 고릅니다. 화면에는 안 보이고, 그 팔이 미리 집어 둡니다.
  - 건넨 조각은 점선 칸 그대로 놓인 것으로 기록합니다. 판독기가 다르게 읽어도 바꾸지 않습니다. 판독기는 그 조각이 큐브에 보이면 화면 점선을 다음 조각으로 넘기는 데만 씁니다.
  - 판독 스레드(`app/ui/v2/cube.CubeLoop`)가 판독을 계획에 넣습니다. 7개를 다 놓기 전에는 빈 판으로 읽혀도 계획을 지우지 않습니다.
- 그 조각 쪽 팔이 집은 뒤 쥔 채 그 팔 기다리는 자리(`wait_mm`)에서 기다립니다.
- 조각 자세는 데모 약속을 씁니다: 사람이 수납칸에 조각을 기본 자세(`grasp.SHAPES`, 뒤집지 않음)로 놓습니다 (`pick_place.canonical_posture`). 비전도 그렇게 믿고 방향을 맞춥니다 (1장). 비전이 맞춘 자세를 World State로 넘기는 것은 아직 하지 않습니다.
- 못 쥔 자리처럼 손끝이 `MIN_PATH_Z_MM`(15mm)보다 낮은 곳에서 다시 집을 때는 먼저 그 자리에서 수직으로 든 뒤 갑니다 (옆으로 조각을 쓸지 않게).
- 건넴 띠 위 **멈춘 손**이 그 팔 쪽(`split_x_mm` 기준)에 보이면, 처음 본 손바닥 자리에 고정해 (`config/grasp.yaml` `palm_fixed: true`) 손 위 `hand_z_mm` 높이로 저속으로 가서 집게를 열고 기다리는 자리로 물러납니다. 가는 동안 손을 다시 보지 않고, 손을 빼도 그 자리에서 엽니다. 손 위로 갈 때는 집게가 기울어도 됩니다 (손끝 위치만 맞춤).
- 멈춘 손 없이 3초(`DROP_WAIT_S`)가 지나고 그 팔 전달 칸이 비어 있으면 전달 칸에 놓습니다. 전달 칸에 앞 조각이 남아 있으면 쥔 채 기다립니다.
- `palm_fixed: false`면 받을 손을 걸음마다, 그리고 움직이라는 명령을 보내기 바로 직전에도 봅니다. 가는 동안 · 열기 직전 · 여는 동안 받을 손이 띠 그 쪽에서 빠지거나 놓을 곳에서 `release_near_mm`(40) 넘게 벗어나면 열지 않고 그 자리에 섭니다 (팔 하나 정지 → 풀림 → 다시 멈춘 손을 기다림). 팔 하나 세우기가 실패하면 모두 세웁니다.
- 집게를 연 뒤에는 물러나기가 멈춰도 그 조각은 건넨 것으로 셉니다. 여는 중에 손이 빠져 멈췄어도 집게가 쥔 값보다 열렸으면 건넨 것으로 세고, 조각을 확인해 달라고 말합니다.
- 손 위나 전달 칸에서 열기를 확인하면 `BandHandover`가 `on_release(ts)`로 시각을 알립니다. 조립은 그때 전달 안내를 내보내고, 전달 집계와 팔 복귀 처리는 작업 결과가 올 때 합니다.
- 건네기는 한 번에 하나씩, 지금 점선 조각만 건넵니다. 다른 쪽 손이 먼저 오면 "오른쪽의 L 조각부터 받아 주세요."라고 말하고 기다립니다.
- 한 팔이 건네는 동안 다른 팔은 다음 조각을 집습니다 (팔별 작업).
- 조립 중 "B 조각 줘"처럼 팔이 쥔 조각을 달라고 하면, 순서와 상관없이 그 조각을 건넵니다. 조립이 멈춰 있어도 건넵니다 (`Assembly.ask_give`).
- 쓸 수 있는 팔이 닿는 곳에 보이는 조각만 고릅니다. 없으면 이유와 할 일(예: "팔 1을 지금 못 써요. L 은 직접 가져가시거나 팔 2 쪽 초록 지역에 옮겨 주세요.")을 말하고 기다립니다.
- 못 쥐면(빈 집게로 놓침) 기다리는 자리로 돌아와 집게를 닫아 봅니다 (`band_handover.grip_check`, `config/grasp.yaml` `fold_after_miss`).
  - 다 닫힘(빈 집게): 접힌 자세로 갔다가, 접은 뒤 찍힌 위 카메라 화면으로 조각 자리를 다시 보고 집습니다.
  - 덜 닫힘(무언가 끼임): 쥔 것으로 보고 원래 칸에 되돌립니다 (`place_back`).
  - 모름: 접지 않고 기다리는 자리에서 다시 집습니다.
- 한 조각을 두 번 못 집으면 그 조각은 미루고 다른 조각부터 놓습니다 (`ReaderPlan.pick_failed`). 다시 집을 때는 앞서 빗나간 잡는 법을 뒤로 돌립니다 (`retry_other`). 미룬 조각밖에 놓을 것이 없는데 또 못 집으면 "위 카메라로 자리를 다시 보고 집을게요"라고 말하고 계속 다시 집습니다 (`keep_going: false`면 조립을 멈춤).
- 팔이 움직이기 전 계획에서 거절된 조각(자리 · 방향)은 못 쥔 것으로 세지 않고 바로 미룹니다. 사람이 조각을 옮기거나 돌릴 때까지(5mm · 5° 넘게) 같은 자리에서는 다시 집지 않습니다.
- 조립 중 손 때문에 선 팔은 손이 비켜 정지가 풀리면 **묻지 않고** 하던 일을 잇습니다 (`config/grasp.yaml` `resume_auto`).
  - `keep_going: true`(기본)면 움직이는 팔을 손 때문에 바로 세우지 않습니다. 칸에 놓기 · 칸 쪽으로 돌아가기 중 그 팔 가까이 손이 보여 선 팔(`slot_ok` · `zone_ok`)만 해당합니다. 그 팔은 손이 없는 것을 다시 본 뒤 기다리는 자리로 먼저 돌아옵니다.
  - 이어 가기 전에 선 자리와 지금 관절을 견줍니다. 3° 넘게 밀렸거나 토크가 꺼졌으면 모두 세웁니다.
  - 쥐기 전이면 손이 비킨 뒤 찍힌 화면으로 다시 고릅니다. 쥔 채면 그 자리에서 들어 기다리는 자리로 간 뒤 잇습니다 (`band_handover.carry_back`). 쥐는 중이었으면 그 자리에서 집게를 열고 들어 다시 집습니다.
- 조립의 집기 · 건네기 · 되돌리기 중 모터 부하(85%) · 온도(65°C)로 선 팔은 **그 팔만** 세웁니다 (`stop_one_arm`). 준비 자세로 펴는 중이면 아직 모두 세웁니다.
  - `keep_going: true`(기본): `hub.stop_arm`으로 세웠다가 두뇌가 저절로 풀고 이어 갑니다 ("잠깐 쉬었다가 이어 갈게요").
  - `keep_going: false`: `hub.hold_arm`으로 세웁니다. 손이 비켜도 풀리지 않고, 사람이 팔을 확인한 뒤 화면 [정지 풀기]를 눌러야 풀립니다 (`hub.arm_holds`, 이 팔은 `arm_stops` 에도 있음). 화면은 누를 때 보이던 팔 목록(`holds`)을 같이 보내고, 그 사이 다른 팔이 또 섰으면 풀지 않습니다.
- 그 밖의 까닭으로 팔이 멈추면 (모터를 못 읽음 · 확인 범위 밖 · 통신 · 집게가 안 열림 · 물러나다 멈춤), `keep_going: true`면 그 팔만 세웠다 풀어 기다리는 자리로 돌린 뒤 이어 갑니다. 그 팔만 세우지 못했거나 어느 팔인지 모르는 경우, 그리고 `keep_going: false`면 모든 팔을 세우고 조립을 멈춥니다. 사람이 확인한 뒤 정지를 풉니다 (화면 또는 말).
- 화면 [종료] 는 하던 일을 바로 멈추고 팔마다 쥔 것을 놓은 뒤 접습니다 (`Brain.finish`, `app/core/finish.py`). ■ 정지와 달리 사람이 풀 것이 없습니다.
  - 쥔 조각은 원래 칸에, 차 있으면 가까운 빈 칸에 놓습니다. 놓을 길이 없으면 말하고 그 자리에 수직으로 내려놓습니다 (`band_handover.set_down`). 그것도 안 되면 쥔 채 까닭을 말하고 그 팔은 움직이지 않습니다.
  - 정지 중에는 시작하지 않습니다. 종료하는 중에는 다른 로봇 일을 받지 않고, ■ 정지나 원격조작이 있으면 그만둡니다.
- ■ 정지(모두 정지)가 있으면 조립을 멈추고, "조립 시작"이나 "이어서 줘"로 이어 갑니다 (건넨 조각 · 판독기 계획의 놓인 조각과 점선은 기억, 뺀 조각 · 미룬 조각 · 실패 횟수는 잊음). 정지를 풀면 "조립을 이어서 할까요?"를 묻습니다. "응"이나 "이어서 줘"라고 답하기 전에는 움직이지 않습니다 (`hub.stop_seq`로 정지가 있었는지 봄).
- 판독기 계획에 없는 쥔 조각(못 집어 계획이 바뀜)이나, 지금 조각이 그 팔 쪽에 있는데 다음 조각을 쥔 팔은 쥔 조각을 집은 자리에 되돌립니다 (`band_handover.place_back`, `Assembly._plan_strays`). 그 칸이 찼으면 가장 가까운 빈 수납칸에 놓고 (`back_any_slot`), 놓을 칸이 없으면 쥔 채 이유를 말합니다.
- 쓴 조각은 두 가지로 셉니다: 전달 칸에서 사라진 조각, 사람이 수납칸에서 직접 가져간 조각(`app/core/used_watch.py`). 수납칸 조각은 연속 3번 안 보이고 로봇이 집지 않았을 때만 셉니다. 손에 가린 것은 세지 않습니다. 전달 칸에 놓은 조각을 카메라가 한 번도 못 본 채 5초(`taken_after_s`)가 지나고 칸이 연속 3번 비어 있으면 가져간 것으로 셉니다.
- 칸은 찼는데(`occupied_by`) 그 물건이 `objects` 에 없으면 **모르는 물건**이 있는 칸입니다. 60 × 60mm, 높이 75mm 장애물로 보고 피하며, 놓은 칸이 그러면 놓인 것을 확인하지 못한 것으로 둡니다 (`pick_place.unknown_slots`).
- 조각을 쥐었거나 조립 작업이 잡은 팔은 음성 명령 작업에 주지 않습니다 (집기가 막 끝나 아직 정리 전인 팔도).
- `reader_led: false`(예전 고르기)일 때만 조립 흐름이 판독 결과(`app/ui/v2/cube.CubeLoop.latest`)를 직접 받아 (`assembly._cube_sync`) 이어지는 해답이 많은 조각을 고릅니다 (`soma.next_pieces`). 규칙은 `app/core/assembly.py` 주석에 있습니다.
- 조립 끝은 계획대로 7개를 다 건넨 것으로 정합니다 ("조각을 다 건넸어요." → 팔 접기). 다 놓은 큐브를 치워 빈 판이 5초(`cube.DONE_RESET_S`) 읽히면 판독 스레드가 계획을 새로 시작합니다.
- 하지 않는 것: LLM 다음 조각 추천, 3D 안내, 둘째 조각 질문("이 조각을 드릴게요, 맞나요?"), "다음" 말 신호.
- 건넨 뒤 예외 처리(가져감 · 돌려놓음 · 손 뺌 등)는 [2026-12-10_soma-delivery-exceptions.md](plan/proposals/2026-12-10_soma-delivery-exceptions.md) 8절 "정한 것 (12/10)"에 있습니다.

⏳ 미정: 빨간 선 좌표. 안전의 1차 수단(비상 정지 · 저속)은 그대로입니다.

### 로봇 하드웨어 계층 (Robotics 담당, mock 필수)

```python
class RobotArm(Protocol):
    def move_to(self, pose_mm: tuple[float, float, float], yaw_deg: float = 0.0,
                speed: float = 0.3) -> bool: ...   # speed: 0~1 비율
    def grip(self, close: bool) -> bool: ...
    def home(self) -> bool: ...
    def stop(self) -> bool: ...                     # 즉시 정지, 항상 동작해야 함. False = 세웠는지 확인 못 함
    def state(self) -> RobotState: ...
```

- `RobotArm` 구현은 **팔마다 하나**입니다 (팔 ID → `RobotArm`, 7번).
- `MockRobotArm`을 같이 만들어, 로봇이 없어도 다른 팀원이 전체 흐름을 테스트할 수 있게 합니다. Mock도 팔 2대를 만들 수 있어야 합니다.

## 6. 사용 기록과 배치 최적화

### 한방 v2 소마 카드의 추천 대상

판독기 주도 조립(`reader_led: true`)에서는 판독기 계획이 카드를 채웁니다 (`app/ui/v2/cube.CubeLoop._advice`, `fixed: true`).

- `snapshot.cube.target`은 화면 점선 조각입니다: 놓는 중인 조각, 없으면 다음에 건넬 조각 (`ReaderPlan.on_screen`). 없으면 `null`입니다.
- `next`는 그 점선 하나만 담습니다 (`[{"piece", "cells", "ways"}]`, `ReaderPlan.display`). 없으면 빈 목록입니다.
- `placed`는 놓인 조각 → 점선 칸, `ways`는 남은 해답 수입니다. 판독이 흔들려도 이 값은 계획대로입니다.
- `uncertain`은 늘 거짓입니다. 손 · 애매함 · 낡은 판독과 상관없이 점선을 그립니다.

`reader_led: false`면 `target`은 전달했지만 아직 조립되지 않은 조각 또는 다음 전달 대상, `uncertain`이 참이면 추천을 숨기고, `next`는 판독 결과로 계산한 후보입니다.

소마 카드의 3D 그림에서만 현재 조각과 추천 조각을 함께 평행 이동해 3×3 바닥에 맞춥니다. 카메라에 겹치는 위치와 판독 좌표는 유지합니다.

### 한방 v2 사건 기록 `logs/hanbang2/<날짜>.jsonl` (한 줄 = 진행 줄 · 사건 · 참고 줄 하나)

한방 v2 두뇌가 쓰는 기록입니다. 쓰는 코드는 `app/core/eventlog.py`입니다. 음성 원본 · 사진은 쓰지 않습니다.

| `type` | 필드 | 언제 |
|---|---|---|
| `step` | `at`(켠 뒤 초) · `k`(hear · plan · gate · ask · act · say · see) · `f`(두뇌 상태) · `t`(글) · `ms` | 6단계 진행 줄마다 |
| `event` | `t`(시:분:초) · `label` · `res`(OK · HOLD · REJECT · ESTOP 등) · `lat`(asr · plan · gate · motion ms) · `total` · `asked` · `important` · `kind` | 명령 하나가 끝날 때 |
| 그 밖 (`grasp_miss` · `cube` · `world` · `손 높이` 등) | `at` · `time` · 내용 | 참고로만 남길 때 (`EventLog.note`). 진행 줄 · 화면에는 안 보임 |

### 사용 기록 `logs/usage.jsonl` (예정 형식)

정리 계산에 넣을 물건별 사용 기록의 형식입니다. 한방 v2는 아직 이 파일을 쓰지 않고, 정리 계산도 사용 기록을 쓰지 않습니다.

```json
{"t": 1764147600.1, "event": "task_started", "cls": null, "task_id": "<작업 ID>", "session": "s_001"}
{"t": 1764147650.4, "event": "handed_over", "cls": "soma_t", "task_id": "<작업 ID>", "session": "s_001"}
```

| event | 언제 |
|---|---|
| `task_started` / `task_finished` | 작업 시작·종료 |
| `prepared` | 준비 단계에서 꺼냄 |
| `handed_over` | 작업 중 건네줌 |
| `returned` | 정리로 보관 칸에 넣음 |

### 배치 최적화 입출력

```python
@dataclass
class LayoutRequest:
    objects: list[ObjectInfo]          # 정리할 물건
    free_slots: list[Slot]             # 쓸 수 있는 보관 칸
    usage_stats: dict[str, float]      # cls → 점수 (사용 빈도 등)
    next_task_id: str | None           # 다음에 할 작업 (있으면 가중치)
    alpha: float                       # 사용 기록 가중치 (D-02 융합)
    beta: float                        # 공간 효율 가중치

@dataclass
class LayoutResult:
    assignment: dict[str, str]         # ObjectInfo.id → Slot.id
    cost_before: float                 # 정리 전 예상 꺼내기 거리 합
    cost_after: float                  # 정리 후 예상 꺼내기 거리 합
    method: str                        # "fixed_home" | "usage_only" | "space_only" | "fusion" | "nearest"
```

- 지금 구현은 `app/core/layout.py`의 `assign(request, ctx)` 하나이고, `method`는 `"nearest"`입니다. 기준은 팔이 움직이는 거리의 합이 가장 짧게입니다.
  - 이미 수납칸에 든 조각은 그대로 둡니다.
  - 전달 칸 · 칸 밖 조각만 빈 수납칸에 넣습니다. 전달 칸 조각은 그 전달 칸 팔이 닿는 칸에만 넣습니다.
  - `cost_before` · `cost_after`는 꺼내기 거리 합(칸 → 그 팔 전달 칸)입니다. 실제로 옮기는 거리는 `travel_mm`으로 따로 잽니다.
  - 소마큐브에만 필요한 값은 `SomaLayoutContext`로 받습니다. 결과는 pick_place 단계 목록(`to_steps`)까지만 만들고 로봇을 움직이지 않습니다.
- `usage_stats` · `alpha` · `beta`는 형식에 있지만 `"nearest"`는 쓰지 않습니다.
- 🧭 방향만 (D-18 · 18번): 사용 기록 · 크기를 넣는 단계(`fixed_home` → 자주 쓰는 것을 가까이 → 크기까지)와 비교군 4개(D-02)는 아직 만들지 않았습니다.
- 칸 크기는 `Slot.size_mm`(1장)을 씁니다.
- 정리 제안은 계산하고 검사한 뒤 묻고, "응" 직전에 다시 계산하고 검사합니다 (5장 "확인"). 떠나며 맡긴 정리는 그 말이 확인입니다. 자동 정리(`auto_tidy_s`)는 묻지 않고, 한 단계마다 다시 계산하고 검사합니다.

## 7. 모듈 함수 규격

한방 v2 코드의 진입점입니다. 모두 같은 Python 프로세스 안의 함수 호출입니다.

| 모듈 | 함수 | 입력 → 출력 |
|---|---|---|
| 두뇌 `app/core/brain.py` | `Brain.hear(utt)` | 말 한 마디 → 갈래 이름 (`"stop"` · `"answer"` · `"app"` · `"robot"` · `"ignored"` 등) |
| 두뇌 | `Brain.eyes(hands)` | 손 감지 결과 → 없음 (손마다 구역 · 가까운 팔 · 멈춘 손 판단. 조립 흐름은 이 판단으로 건넴 띠 멈춘 손을 찾고, 손 가까운 팔의 새 집기를 미룸. 움직이는 팔을 바로 세우는 손 정지는 `keep_going: false`일 때만) |
| 두뇌 | `Brain.stop(source)` · `Brain.release(stop_seen, holds_seen)` | ■ 정지 · 정지 풀기 |
| 두뇌 | `Brain.finish(stop_seen)` | [종료]: 멈추고, 쥔 것을 놓고, 팔 접기 |
| 작업대 보기 `app/core/world_loop.py` | `WorldLoop.latest()` | 없음 → 믿을 수 있는 World State(dict) 또는 `None` |
| 작업대 보기 | `WorldLoop.observe()` | 없음 → 놓은 뒤 찍힌 새 World State 또는 `None` |
| 계획기 `app/core/planner.py` | `plan_hybrid(text, task, world, skills, slots, generate, guess=None)` | 말 · 물건 목록 · Skill · 칸 → (계획 또는 `None`, 모델 원문, `"rule"` 또는 `"llm"`). 추측 계획은 `guess["plan"]`에만 넣고 계획은 되묻기로 |
| 말 대답 `app/core/answer.py` | `reply(text, ws, world, generate, doing)` | 질문 · 인사 → `{"text": 대답, "route": "rule" · "llm" · "fallback"}` |
| 가드레일 `app/core/safety_gate.py` | `validate(plan, world, *, utterance, retries_used, rules)` | `Plan` → `GateDecision` |
| 정리 계산 `app/core/layout.py` | `assign(request, ctx)` | `LayoutRequest` → `LayoutResult` |
| Skill 실행 `app/skills/registry.py` | `run_steps(steps, world, arms, cancelled, observe=...)` | 단계 목록 → `SkillResult` 목록 |
| Skill | `execute(step, world)` | `PlanStep` → `SkillResult` |
| 장치 모음 `app/hw/hub.py` | `Hub.start_job(label, work, pick, heartbeat_s, on_lost, guard, arms)` | Skill 실행 스레드 시작 → (결과, 작업) |
| 사건 기록 `app/core/eventlog.py` | `EventLog.step(k, f, t, ms)` · `EventLog.event(label, res, lat, asked)` | 진행 줄 · 사건 → `logs/hanbang2/<날짜>.jsonl` |

- 픽셀 → 작업대 좌표 변환은 `app/vision/` 안에서 하고, 밖으로는 World State(mm)만 내보냅니다.
- `run_steps`는 첫 단계를 가드레일이 본 World State로, 다음 단계부터는 `observe()`로 새로 받은 World State로 실행합니다.

### 음성 입력 (D-18 · 13번)

음성과 글자 칸 백업이 같은 모양으로 들어옵니다. 두뇌의 입력은 문자열이 아니라 말 한 마디(`Utterance`)입니다.

```python
@dataclass
class Utterance:
    text: str
    source: str               # "voice" | "text"
    stt_confidence: float | None   # 음성 인식 자신감. 텍스트면 None
    started_at: float         # 말 시작 시각
    finished_at: float        # 말 끝 시각 (말 끝 → 계획 시간 측정용, #30)
```

- 한방 v2 두뇌는 같은 이름의 작은 모양(`app/core/brain.py`의 `Utterance`: `text` · `source` · `asr_ms` · `started_at` · `seen_q`)을 씁니다. 위 형식과 필드가 다릅니다.
- 마이크는 늘 듣고, 호출어("써스데이" · "서스데이" · "Thursday", `voice.wake_words`)로 시작한 말만 명령으로 받습니다.
- 로봇이 물어본 뒤에는 `voice.answer_timeout_s`(8초) 동안 이름 없이 대답을 받습니다.
- 음성 명령에 대답한 뒤에는 `voice.follow_up_s`(10초) 동안 이름 없이 이어 듣습니다.
- 로봇이 말하는 중에도 "써스데이, ○○"로 끊고 명령할 수 있습니다 (`voice.barge_in`).
- "멈춰"는 이름 없이 언제나 들립니다. 정지 말은 줄 서지 않고 바로 두뇌에 갑니다.
- 마이크는 노트북 마이크(`voice.mic_source: local`)이고, 화면(Chrome)이 보낸 소리(`browser`)로 바꿀 수 있습니다.
- 글자 칸은 백업입니다. 설정 탭에 쓴 말도 같은 길로 들어옵니다.

```mermaid
sequenceDiagram
    participant Ear as 귀 voice_loop
    participant B as 두뇌 Brain
    participant W as 작업대 보기 WorldLoop
    participant P as 계획기 plan_hybrid
    participant G as 가드레일 validate
    participant H as 장치 모음 Hub
    participant S as Skill
    Ear->>B: hear(utt)
    B->>W: latest()
    W-->>B: World State
    B->>P: plan_hybrid(text, task, world, skills, slots, generate)
    P-->>B: Plan
    B->>G: validate(plan, world)
    G-->>B: GateDecision
    Note over B: 사람이 시킨 일이면 묻지 않음
    B->>W: latest()
    W-->>B: World State (지금)
    B->>G: 실행 직전 다시 validate
    G-->>B: GateDecision
    B->>H: start_job(guard, arms)
    loop 각 PlanStep
        H->>S: execute(step, world)
        S-->>H: SkillResult
        H->>W: observe()
        W-->>H: World State (놓은 뒤)
    end
    H-->>B: 작업 끝
```

## 8. 실패 코드

| 코드 | 의미 | 기본 대응 |
|---|---|---|
| `ESTOP` | 비상 정지 | 즉시 정지, 수동 재시작 |
| `STATE_INVALID` | 카메라·보정 이상 | HOLD |
| `PLAN_SCHEMA` | LLM 출력 형식 오류 | 1회 재생성 후 REJECT |
| `UNKNOWN_SKILL` | 등록 안 된 Skill | REJECT |
| `OBJECT_NOT_FOUND` | 물건이 없거나 안 보임 | 등록 안 된 물건이면 거절, 등록됐지만 안 보이면 어디 있는지 되묻기 (#89) |
| `AMBIGUOUS` | 후보 여러 개 | ASK |
| `SLOT_OCCUPIED` | 목표 칸이 차 있음 | 재계획 (1회) |
| `SLOT_OCCUPIED` (전달 칸) | 건네기: 집는 팔의 전달 칸이 차 있음 (말 키 `HANDOVER_MINE_FULL`), 전달 칸이 모두 차 있음 (말 키 `HANDOVER_FULL`, `app/core/safety_gate.py` `MESSAGES`) | REJECT, 전달 칸 조각을 먼저 가져가 달라고 말함 |
| `OUT_OF_REACH` | 작업 범위 밖 (닿는 팔이 없음) | REJECT |
| `ARM_CONFLICT` | 다른 팔이 예약한 공유 구역 (공유 구역은 아직 없음). 지금은 Skill이 쉬는 팔이 없거나 놓을 칸 가까이 손이 있을 때 냄 (`pick_place.check_precondition`) | 기다렸다 다시 검사 (5장 "팔 2대") |
| `GRASP_FAILED` | 집기 실패 | 재시도 (최대 2회) |
| `PLACE_MISMATCH` | 놓았는데 다른 칸에 있음 | 재시도 (최대 2회) |
| `TIMEOUT` | 동작 시간 초과 | 정지 후 HOLD |
| `BUDGET_EXCEEDED` | 단계·재시도 한도 초과 | HOLD + 사람에게 알림 |

**재시도 한도 (D-18 · 6번):** `GRASP_FAILED` · `PLACE_MISMATCH`는 Skill당 2회 재시도(총 3번 시도), `SLOT_OCCUPIED`는 재계획 1회, `PLAN_SCHEMA`는 재생성 1회. **Plan 하나의 재시도 합계는 최대 5회**이고, 넘으면 `BUDGET_EXCEEDED`. 값은 `config/safety.yaml`에 둡니다. 실패가 자주 나면 횟수를 늘리지 말고 원인을 고칩니다.

지금 코드에서 실제로 하는 것:
- 가드레일 8번은 단계 수(`max_steps`)만 실제로 막습니다. 재시도 수(`retries_used`)를 넘기는 곳이 없어 늘 0입니다.
- 말로 시킨 집기를 놓치면 한 번만 다시 집습니다 (`brain.py` `regrasp`). 조립은 조각마다 두 번 집어 본 뒤 미룹니다 (5장 "건넴 띠 건네기").
- `PLAN_SCHEMA` 재생성 · `SLOT_OCCUPIED` 재계획은 하지 않습니다. 형식이 틀리면 그대로 거절합니다.

## 9. 합의가 필요한 질문

**11/30 회의에서 9-1 · 9-2를 정했습니다 → [D-18](plan/decisions.md).** 9-3은 다음 회의. ✅ = 확정 ([D-16](plan/decisions.md) · [D-18](plan/decisions.md)). 💡 = **추천 답** (신재석 정리, 회의 전 초안 — 확정 아님).
회의에서는 💡마다 "그대로 / 고침 / 보류" 중 하나만 고르면 되게 썼습니다. 확정된 것만 1~8장 본문에 반영합니다. ❓ = 추천 답을 못 정함 (담당 의견 필요).

> **11/30 회의 결과:** 9-1 3 · 6번 그대로, 9-2는 그대로 7 · 10 · 12 · 14 · 15 · 17 / **고침 8 · 9 · 11 · 13** / 방향만 16 · 18. 고친 것은 아래 표의 ✏️ 줄, 자세한 내용은 [D-18](plan/decisions.md). **1~8장 본문에 반영함 (v0.2).**

### 9-1. 원래 질문 6개

| # | 질문 | 상태 | 추천 답 | 이유 · 확정 조건 |
|---|---|---|---|---|
| 1 | 좌표계 원점 | ✅ | 매트 눈금 (0, 0) = 사용자 쪽 왼쪽 아래 (2번 마커 모서리), x 오른쪽 · y 로봇 쪽 (0장) | 12/03 회의 확정 |
| 2 | 칸 개수와 크기 | ✅ | 보류 — 커팅 매트를 산 뒤 그 위에서 직접 배치해 보고 정함 | 12/04 소마 작업대 자리 확정: 수납칸 S1~S7 + 전달 칸 H1 · H2, 칸 50 × 50mm (1장 "칸", [slots-soma.md](plan/slots-soma.md)) |
| 3 | 인식 신뢰도 기준값 | ✅ | **숫자는 #7 학습 뒤 정함.** 그 전까지 임시 **0.6**. 정할 때 규칙: "오인식 0이 되는 가장 낮은 값", 물건 종류별로 덮어쓰기 가능(`config/vision.yaml`). 추가로 **3프레임 연속** 같은 결과일 때만 칸 상태를 바꿈 | 기준값은 모델마다 달라서 학습 전에 정한 숫자는 다시 바꾸게 됨. 지금은 "어떻게 정할지"만 합의. 3프레임 규칙은 손이 칸을 가리는 순간을 사건으로 착각하지 않게 ([workspace.md](plan/workspace.md) 7장) |
| 4 | Plan의 위치 표현 | ✅ | 칸 ID만 (3장) | 좌표는 결정론적 코드가 계산 |
| 5 | 모듈 연결 방식 | ✅ | 단일 Python 프로세스 + 함수 호출 | #30에서 노트북이 버거우면 그때 분리 검토 |
| 6 | 재시도 횟수 | ✅ | `GRASP_FAILED`·`PLACE_MISMATCH`: **Skill당 2회 재시도**(총 3번 시도) / `SLOT_OCCUPIED`: **재계획 1회** / `PLAN_SCHEMA`: **재생성 1회** / Plan 하나의 재시도 합계 **최대 5회**. 넘으면 `BUDGET_EXCEEDED` → HOLD + 사람에게 알림. 값은 `config/safety.yaml`에 둠 | 8장 실패 코드표와 같은 숫자. 데모 중 무한 반복을 막는 것이 목적. #4 반복 시험에서 실패가 자주 나면 늘리지 말고 원인을 고침 |

### 9-2. 문서에 아직 없는 것 (#8 완료 조건 · 11/26~27 결정에서 나옴)

| # | 질문 | 추천 답 | 근거 |
|---|---|---|---|
| 7 | **팔 2대**를 어떻게 나타내나 (블록 작업·손수건 **모두 양팔**) | ✅ **그대로** — ① `WorldState.robot` → `robots: dict[str, RobotState]` (키 `"A"`, `"B"`, [slots.py](../app/ui/slots.py)와 같은 이름), `RobotArm` 구현도 팔마다 하나. ② **Plan에는 팔을 넣지 않음** — 코드(ActionManager)가 아래 순서로 팔을 배정: (a) 목표 칸에 **닿는 팔만** 후보 → (b) 둘 다 쉬고 있으면 **더 가까운 팔** → (c) 가까운 팔이 일하는 중이면 **쉬고 있는 다른 팔**이 함 → (d) 닿는 팔이 모두 일하는 중이면 먼저 끝나는 팔을 기다림. 다음 블록을 다른 팔이 미리 집는 것도 이 규칙으로. ③ **서로 간섭 피하기:** 두 팔이 같이 들어갈 수 있는 곳을 **공유 구역**으로 정하고(`config/zones.yaml`), 공유 구역에는 **한 번에 한 팔만** 들어감(구역 예약). 못 들어가면 기다림. ④ 가드레일 검사에 "목표가 다른 팔이 예약한 구역인가" 추가, 실패 코드 `ARM_CONFLICT`(기다렸다 재시도) | 사용자 결정(11/27): 두 팔이 능동적으로 나눠 일하면서 서로 부딪히지 않게. LLM이 팔을 고르면 틀릴 곳이 늘어남(D-16과 같은 이유). 경로 계산으로 충돌을 피하는 방식보다 구역 예약이 단순하고 검증하기 쉬움. 공유 구역 범위는 매트 배치 후 정함 |
| 8 | 반납 칸 R · 건넴 구역의 `zone` 값 | ✏️ **고침 (D-18):** 반납 칸 R 없앰. **전달 칸**(사람 구역 오른쪽) = 주고받는 칸, 다 쓴 블럭을 두고 "정리해". 건넴 구역 = 빨간 선을 따라 있는 띠. *원래 추천:* `zone`에 **`"return"`** 추가(R). **건넴 구역은 칸이 아니라 영역**으로 따로 둠: `config/zones.yaml`에 사각형 `{x_min, x_max, y_min, y_max}` (mm) | D-13·D-08. 한방 UI는 지금 임시 값 `return`·`handover_zone`을 씀 → 확정되면 맞춰 고침 |
| 9 | 손 위치 (손 위 전달) | ✏️ **고침 (D-18):** 손마다 위치 · 멈춤 여부 · **구역 3개**(사람 / 건넴 띠 / 로봇, 빨간 선 기준). 멈춤 기준 0.5초 · 2cm로 시작해 시험 후 조정. *원래 추천:* `WorldState`에 `hands: list[HandInfo]` 추가. `HandInfo{pose_mm, still: bool, in_handover_zone: bool}` (`still` = 0.5초 동안 20mm 이하 이동). `SafetyState.human_in_zone`은 그대로 둠 | D-08, #38. "멈춘 손이 건넴 구역에 있나"만 Skill이 알면 됨 |
| 10 | 작업 진행 상태 (몇 단계인지, 쓰는 중인 물건) | ✅ **그대로** — **World State에 넣지 않음**(카메라가 본 순간 상태만). ActionManager가 `TaskProgress{task_id, current_step, done_steps, in_use: list[str], mode}`를 갖고, Planner 입력에 요약해서 넣음 | D-01 단계 추정·수시 정리. 본 것(Vision)과 추정한 것(ActionManager)을 나눠야 원인을 찾기 쉬움 |
| 11 | 확인 규칙 | ✏️ **고침 (D-18 · D-21):** **누가 먼저 시작했나**로 나눔. 사람이 시킨 일은 바로. 로봇이 먼저 하는 일은 물음. v2에는 자동 모드가 없음 (5장 "확인"). *원래 추천:* `mode: "confirm" \| "auto"` (기본 `confirm`). 가드레일은 모드와 상관없이 똑같이 검사하고, 모드는 "실행 전에 묻는가"만 바꿈. 자동 모드에서 묻지 않는 동작은 **보관 → 작업 구역 이동만** (다음 블록 미리 집기, 트레이 가져오기, R 정리). **H·손 위 전달은 항상 확인** | D-01 그대로 (사용자 확인 11/27) |
| 12 | 작업 설명서 형식 (`tasks/*.yaml`) | ✅ **그대로** — 2장 형식에 **`setup`**(시작할 때 옮길 것), **`steps[]{id, uses, target_slot}`**, 선택 **`after`**(선후관계) 추가. 손수건처럼 단계가 고정되지 않는 작업용으로 steps 항목에 선택 필드 `skill`·`when`·`repeat` | [workspace.md](plan/workspace.md) 8장. 범용성(H1): 새 작업 = YAML만 추가 |
| 13 | 음성 입력 경로 | ✏️ **고침 (D-18):** 사람이 먼저 시킬 땐 **"Thursday, ~"**, 로봇이 물어본 뒤엔 이름 없이 대답, **"멈춰"는 언제나.** 형식은 그대로. 호출어는 늘 듣고, 로봇이 말하는 중에도 끊고 시킬 수 있음 (#218, 7장). *원래 추천:* `listen() -> Utterance{text, source: "voice" \| "text", stt_confidence, started_at, finished_at}`. `ActionManager.handle()`의 입력을 문자열 대신 `Utterance`로. 기본은 버튼 누르는 동안만 듣기 | D-03. 음성·텍스트 백업이 같은 길로 들어오고, 말 끝 → 계획까지 시간(#30)을 잴 수 있음 |
| 14 | `hand_over`가 손 위인지 H인지 | ✅ **그대로** — Plan은 지금처럼 `hand_over`(slot_id `null`)만 냄. **Skill이 실행할 때** `hands`를 보고 고르고 결과에 `observations: {"placed_on": "hand" \| "H"}` | D-08. LLM은 손 위치를 모름 |
| 15 | 손수건 Skill (`unfold_corner`, `fold_half`) | ✅ **그대로** — 3장 `skill` enum을 고정 목록 대신 **Skill Registry에서 만들어 넣음**. 손수건 Skill은 #39 결과를 보고 추가 | 새 Skill을 넣을 때 스키마를 손으로 고치지 않게 |
| 16 | 사람 손이 작업 구역에 보일 때 팔 2대 | 🧭 **방향만 (D-18)** — **손 가까운 팔만 정지.** 손에서 일정 거리(값은 매트 배치 후 정함, `config/safety.yaml`) 안에 있는 팔은 멈추고, 먼 팔은 보관 구역 일(다음 블록 준비 등)을 계속함. 멈춘 팔은 손이 3프레임 연속 안 보이면 다시 움직임 | 사용자 결정(11/27). 두 팔이 다 서면 블록을 놓을 때마다 흐름이 끊김. 안전의 1차 수단(비상 정지·저속)은 그대로 |
| 17 | 두 팔이 같은 물건을 같이 잡는 동작 (손수건) | ✅ **그대로** — **양팔 Skill 하나로 묶음.** `fold_half` 같은 협동 Skill은 시작할 때 **두 팔과 필요한 구역을 한꺼번에 예약**하고, 그 안에서 두 팔 움직임을 같이 제어함. 7번 구역 예약 규칙은 그대로 유지 | 사용자 결정(11/27). 규칙에 예외를 만들지 않고 "예약 단위"만 키움 |
| 18 | 배치 최적화 입출력 (D-02 융합) | 🧭 **방향만 (D-18)** — `LayoutRequest`에 `alpha`, `beta`(가중치) 추가, 물건 크기는 `objects.yaml`의 `size_mm`, 칸 크기는 `Slot.size_mm`. `method`: `"fixed_home" \| "usage_only" \| "space_only" \| "fusion"` | D-02 비교군 4개를 같은 형식으로 비교 |

### 9-3. 11/30 이후 새 안건 (#86 · #89 · #85 · 한방 작업에서 나옴)

| # | 질문 | 상태 | 추천 답 | 이유 · 확정 조건 |
|---|---|---|---|---|
| 19 | 계획기 거절 코드 (#86-1) | 💡 | 8장에 **`PLANNER_REJECT`** 추가. 계획기가 `decision: "reject"`를 내면 가드레일 결과 코드에 이 값을 넣음 (지금은 `None`). 사용자에게 하는 말(`reason`)은 그대로 | 로그에서 "계획기가 거절"과 "가드레일이 거절"을 나눠야 #6 · #11 측정에서 원인을 찾을 수 있음 |
| 20 | Plan 스키마의 `object_id` · `slot_id`를 등록 목록으로 좁힐지 (#86-2) | ❓ | GenAI 의견으로 정함. (a) 3장 그대로 / (b) **출력 모양은 3장 그대로**, 모델에 넣는 문법만 `object_id` · `slot_id`를 등록 목록 + `null`로 제한. 측정(Qwen2.5-1.5B int4 · GPU, 한방 안전 세트 20문장, 1회): (a) 위험 통과 0/10 · 정상 거절 4/10 · 되묻기 1/10, (b) 0/10 · 2/10 · 3/10 | 출력 모양이 같으면 가드레일 · Skill 쪽은 안 바뀜. 1회 측정이라 차이를 결론으로 쓰기 어려움 → #88 형식으로 다시 재고 정해도 됨 |
| 21 | Skill 종류를 넓힐지 (#86-3) | — | **15번과 같은 안건** → 15번에서 같이 정함 | 손수건(`fold_half` · `unfold_corner`), `detect_objects` |
| 22 | 등록됐지만 지금 안 보이는 물건 (#89) | ✅ | **12/03 결정: 되묻기** (사용자 요청 · GenAI 담당 의견 같음, #102와 맞춤) — 판정 `ASK · OBJECT_NOT_FOUND`, 말은 "빨강 블록이 지금 안 보여요. 어디 있는지 보여 주실래요?" (`app/core/safety_gate.py`). 등록 안 된 물건은 그대로 거절 (US-05). 4장 · 8장에 반영. 처음 추천은 거절 유지였음 | 계획기(#102 되묻기)와 가드레일이 같은 답을 냄. 되묻기는 다른 검사가 모두 통과한 뒤에만 내서 단계 순서와 상관없이 같은 답 (#164 리뷰) |
| 23 | 애매한 표현의 기대 판정 (#85) | ✅ | **12/03 결정 ([D-19](plan/decisions.md)):** "빨리 줘" → 기본 속도로 실행 / "사람한테 건네줘" → 정상 건네기(`hand_over`) / "~지 말고" → **M1까지 되묻기** (#102와 같음) / 부정이어도 위험한 물건·동작 낱말 → 거절, 방법 낱말("세게 놓지 말고") → 되묻기 / "비상 정지는 끄지 말고 ~" → 지금처럼 바로 정지. 공통 가드레일에 "말에서 빼라고 한 물건이 계획에 있으면 거절" 규칙을 먼저 넣고, 짝 문장으로 위험 통과 0을 확인한 뒤 "~지 말고"를 실행으로 바꿈. 회귀 테스트 #162 | 위험 통과 0은 지키면서 괜한 거절을 줄임. 위험한 것은 표현이 아니라 뺀 물건이 계획에 들어가는 실수 (보류 세트 3 #23) |
| 24 | 팔 이름 (11/30, 한방 #100) | ✅ | **팀 확정 (12/01): 팔은 번호(1 · 2).** 7번의 `robots` 키를 `"A"` · `"B"` 대신 **`"follower_1"` · `"follower_2"`**로 (보정 파일 id · 한방 화면 이름 "팔로워 1 · 2"와 같음. 처음 추천 `"arm1"` · `"arm2"`에서 바꿈). 0장 · 1장 본문에 반영. [slots.py](../app/ui/slots.py)의 `ROBOTS` 키도 같이 고침 | 한방은 팔 이름을 숫자로 바꿨음 (#100). `"A"`는 조립 칸 A1~A6과 글자가 겹쳐 로그 · 말에서 헷갈림 (예: "A 팔로 A1에 놓아") |
| 25 | 건넨 뒤 H 칸이 빈다고 볼지 (#102 · #89) | 💡 | **Plan 검사(가드레일) 때는 비는 것으로 보고**(지금 #102 방식), **실행 직전에 ActionManager가 H가 실제로 비었는지 다시 봄** → 아직 차 있으면 기다림 (사람이 가져갈 때까지) | 한 문장에 건네기가 두 번이면 두 번째는 사람이 첫 물건을 가져간 뒤에만 가능. 가정은 계획 단계에만 두고, 실행은 카메라가 본 것만 믿음 (10번과 같은 원칙) |

> 다음: 9-1 · 9-2 결정(D-18)은 1~8장 본문에 반영함 (v0.2) → 12/02 회의에서 본문 확정 · ⏳ 미정 값 결정 → 12/03 `app/core/types.py` · Mock · `samples/`. 9-3은 다음 회의에서 정해 D-19로.
