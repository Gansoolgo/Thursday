# 12/09 사람 작업 순서 (카메라 협력 집기, #183)

결론: 팀에 알리고, 팔 2 를 재고(R1 · R2, 처짐 끔 · 켬), 팔 1 로 아무렇게나 놓은 조각을 집어 보고, 정면 · 측면 사진을 남긴다.

이 안내는 12/09 기준이다. 지금 main 의 `motion.MAT_BIAS_MM` 은 (-0.75, -2.75) 이고, 손목 · 측면 집기 보조(`camera_assist`)는 모두 꺼져 있다.

- 로봇을 움직이는 명령은 사람이 실행한다.
- 몇 번 성공해야 한다는 기준은 없다. 결과를 보고 팀이 정한다.
- Ctrl+C 는 팔을 그 자리에 멈춘다 (토크 유지). E-stop 을 손 닿는 곳에 둔다.

## 0. 팀에 알리기

효신 님 · 휘성 님께 알린다.

- 손목 집기를 12/14 데모에 넣기로 일정이 당겨졌다.
- 두 분 파일은 고치지 않고 불러 쓴다.
- 효신 님 PR #212 (비전 자세를 집기에 넘김) 가 필요하다. 병합 시점을 정한다.

## 1. 팔 2 재기 R1 · R2

[팔 2 측정 R1 · R2 순서](../plan/proposals/2026-12-07_arm2-measure-r1-r2.md) 대로 한다. `Thursday-v2int` 에서 실행해도 도구와 문서가 같다.

R1 · R2 로는 네 자리만 늘어난다. "아무렇게나 놓아도 집기" 에는 이것만으로 모자란다.

## 1-1. 팔 2 처짐 재기 (보정 끔 · 켬)

한방 앱을 끄고 E-stop 을 손 닿는 곳에 둔다. 팔 2 가 실제로 움직인다. 조각은 치운다.

```powershell
cd "C:\Users\lenovo\Desktop\인텔교육\11_최종 프로젝트\Thursday-camgrasp"
```

명령 하나가 같은 자리를 **보정 끔 → 켬** 순서로 두 번 내려간다. 칸 가운데 손끝 30mm, 집게는 닫은 채다.
회차마다 멈추면 손끝 바로 아래 매트 x · y 와 높이를 자로 재서 넣는다. 끔 회차가 T0, 켬 회차가 T1 이다.

S4:

```powershell
..\Thursday-v2int\.venv\Scripts\python.exe -X utf8 spikes\ik_pick_place.py --arm follower_2 --from 385 365 90 --open 90 --close 5 --probe --no-down-bias --grasp-z 30 --above 70 --sag-comp
```

S5:

```powershell
..\Thursday-v2int\.venv\Scripts\python.exe -X utf8 spikes\ik_pick_place.py --arm follower_2 --from 465 365 90 --open 90 --close 5 --probe --no-down-bias --grasp-z 30 --above 70 --sag-comp
```

S6:

```powershell
..\Thursday-v2int\.venv\Scripts\python.exe -X utf8 spikes\ik_pick_place.py --arm follower_2 --from 385 295 90 --open 90 --close 5 --probe --no-down-bias --grasp-z 30 --above 50 --sag-comp
```

S7 (잡아 본 적이 없는 칸이라 지켜본다):

```powershell
..\Thursday-v2int\.venv\Scripts\python.exe -X utf8 spikes\ik_pick_place.py --arm follower_2 --from 465 295 90 --open 90 --close 5 --probe --no-down-bias --grasp-z 30 --above 50 --sag-comp
```

- 켬 회차에서는 30mm 에 도착한 뒤 어깨가 한두 번 조금 더 움직인다. 더하는 값은 합계 3° 까지다.
- 가려던 곳과 4.5° 넘게 차이 나면 걸린 것으로 보고 멈춘다. 서보 설정(PID · 영점 · 토크)은 쓰지 않는다.
- 볼 것: 어깨가 실제로 움직이는가, 떨거나 지나치는가, 화면의 "어깨: … (차이 …)" 가 끔보다 줄었는가, 자로 잰 값이 목표(30mm)에 가까워졌는가.
- 서보가 반응하지 않거나 효과가 없으면 거기서 멈추고 알려 준다.
- 출발 자세가 범위 밖이면 도구가 출발하지 않는다. 팔을 칸 위로 옮긴 뒤 다시 한다.
- 기록은 `Thursday-camgrasp\logs\ik_pick_place\` 에 남는다.
- 쥐어 보기(T2)는 위 결과를 본 뒤에 명령을 따로 만든다.
- 시간 어림 30~40분 (확인 필요).

## 2. 팔 1: 아무렇게나 놓은 조각 집기

한방 앱을 끈다 (팔 포트를 도구가 직접 연다). HP60C bridge 는 켜 둔다. 폴더는 `Thursday-v2int` 다.

```powershell
cd "C:\Users\lenovo\Desktop\인텔교육\11_최종 프로젝트\Thursday-v2int"
```

조각 하나만 S1~S3 안에 원하는 자리 · 각도로 놓는다. 전달 칸 H1 은 비운다.

먼저 계획만 본다. 팔은 움직이지 않는다.

```powershell
.venv\Scripts\python.exe -X utf8 spikes\ik_pick_place.py --arm follower_1 --to-slot H1 --vision --top-camera hp60c:0 --open 40 --close 5 --plan-only
```

계획이 나오고 화면의 조각 종류 · 자리가 맞으면 실행한다. 도구가 Enter 를 묻는다.

```powershell
.venv\Scripts\python.exe -X utf8 spikes\ik_pick_place.py --arm follower_1 --to-slot H1 --vision --top-camera hp60c:0 --open 40 --close 5
```

- 자리와 각도를 바꿔 가며 반복한다. 눕힌 V · L · T · Z 부터, 그다음 뒤집고 세운 자세, P · A · B 순서로 한다.
- "못 집음" 이나 "계획 실패" 도 결과다. 나온 글을 그대로 남긴다.
- V2 · L4 · T2 · T3 · Z3 · P1 · A1 · B2 는 계산상 계획이 서지 않는다 (위층만 잡을 수 있는 모양). 한 번씩만 `--plan-only` 로 본다.
- "위에서는 자세 · 방향을 못 가림" 이 나오면 이 도구는 그 자세를 집지 않는다. 조각 번호와 글을 남긴다.
- 위 카메라 마커 오차가 5mm 를 넘는다고 멈추면, 이 도구에 적힌 위 카메라 값이 지금 위치와 안 맞는 것이다. 그 글을 알려 준다.
- 기록은 `logs\ik_pick_place\` 에 남는다. 본 사진은 도구가 출력하는 경로에 남는다.

## 3. 정면 · 측면 사진

팔에 명령하지 않는다. 한방 앱은 켜도 되고 꺼도 된다 (bridge 화면을 같이 읽는다. 실물 확인 전). bridge 는 켜 둔다.

```powershell
cd "C:\Users\lenovo\Desktop\인텔교육\11_최종 프로젝트\Thursday-camgrasp"
```

```powershell
..\Thursday-v2int\.venv\Scripts\python.exe -X utf8 spikes\scene_photo.py
```

- 장면을 만들고 라벨을 적고 Enter 를 누른다. `q` 로 끝낸다.
- 라벨 모양: `칸 조각자세 상태`. 예: `S1 L0 clear`, `S1 L0 arm` (팔이 조각을 가림), `S5 P1 clear`.
- 저장 위치: `Thursday-camgrasp\logs\scene_photos\<날짜_시각>\` (번호_라벨_top.jpg · _side.jpg · 깊이 .npy).
- 첫 장을 열어 top 이 위에서, side 가 옆에서 본 사진인지 확인한다. 바뀌었으면 `--top hp60c:1 --side hp60c:0` 을 붙인다.
- 측면 보정은 12/08 에 새로 맞춘 값이다. 사진을 찍은 뒤 카메라를 옮기지 않는다.

찍을 것:

1. 조각 7개를 칸마다 하나씩 눕혀 놓은 전체 장면 (`all flat`).
2. 자세 24가지를 한 번씩. 아래 표에서 번호를 찾는다. 위에서만 보면 헷갈리는 V1 · V2 · L3 · T1 · T2 · Z2 · Z3 부터 한다.
3. 팔이 조각을 가린 장면 몇 장 (팔 1 은 S1~S3, 팔 2 는 S4~S7).

## 3-1. 측면 도움을 앱에서 켜 보기 (사진을 본 뒤)

앱 연결은 되어 있고 기본은 꺼져 있다. 가짜 화면으로만 확인했다. 팔을 움직이지 않고 볼 수 있다.

1. 앱을 돌리는 폴더에 `logs\hanbang\camera_calibration.yaml` (12/08 값)이 있는지 본다. 없으면 12/02 값이라 약 6cm 어긋난다.
2. 그 폴더의 `config\hanbang_v2.yaml` 에서 `camera_assist.side: true` 로 바꾸고 앱을 켠다.
3. 앱 장치 화면에서 정면 · 측면 카메라를 연결한다.
4. 조각을 놓고 작업대 칸 표시가 맞는지, "작업대 계산이 느려서" 가 계속 뜨는지 본다. 조각을 늘려 가며 본다.
5. 다 본 뒤 `side: false` 로 돌려 둔다.

- 이 브랜치의 코드가 앱 폴더에 있어야 한다. 지금 `Thursday-v2int` 에는 없다 (합치기 전).
- 조각 하나에 2~9초가 걸렸다 (합성 화면). 작업대 결과는 10초가 지나면 버려진다.
- 측면을 켜면 갱신마다 모든 조각을 두 화면으로 다시 맞춘다. 조각이 많으면 10초를 넘을 수 있다 (실물 확인 전). 넘으면 헷갈리는 조각 · 집을 조각만 보게 줄인다.
- 측면을 켜면, 위에서 헷갈리고 측면도 도움이 안 되는 조각은 집지 않고 알린다.
- 측면을 켜면, 기본 자세(4장 표의 눕는 자세 중 grasp.SHAPES 자세)가 아닌 조각도 집지 않고 알린다. 앱은 기본 자세로만 집는다 (PR #212 전까지).

## 3-2. 팔 1: 위층만 잡는 자세의 새 잡기 (처음 하는 동작)

대상은 V2 · L4 · T2 · T3 · Z3 · P1 · A1 · B2 다. 계산만 했고 실물로 해 본 적이 없다. 손가락 · 집게 몸통이 조각에 부딪히는지는 계산하지 않았다.

먼저 N0: 집게 손가락 · 몸통 치수를 재서 적는다 (너비 · 두께 · 길이, 벌렸을 때 바깥 너비).

한방 앱을 끄고 E-stop 을 손 닿는 곳에 둔다.

```powershell
cd "C:\Users\lenovo\Desktop\인텔교육\11_최종 프로젝트\Thursday-camgrasp"
```

계획만 본다. 팔은 열지 않는다. `--at` 은 조각 가운데, `--yaw` 는 방향이다. 아래는 계산에서 되던 T2 자리다.

```powershell
..\Thursday-v2int\.venv\Scripts\python.exe -X utf8 spikes\upper_grasp_try.py --piece soma_t --posture 2 --at 207.8 367.7 --yaw 142.9 --method low --mat-bias -0.75 -2.75 --plan-only
```

화면에 나온 칸 가운데 자리에 조각을 놓고, 낮은 단계부터 한 번씩 한다. 위까지:

```powershell
..\Thursday-v2int\.venv\Scripts\python.exe -X utf8 spikes\upper_grasp_try.py --piece soma_t --posture 2 --at 207.8 367.7 --yaw 142.9 --method low --mat-bias -0.75 -2.75 --stage above
```

벌린 채 내려가기:

```powershell
..\Thursday-v2int\.venv\Scripts\python.exe -X utf8 spikes\upper_grasp_try.py --piece soma_t --posture 2 --at 207.8 367.7 --yaw 142.9 --method low --mat-bias -0.75 -2.75 --stage down
```

쥐고 들었다가 제자리에 놓기:

```powershell
..\Thursday-v2int\.venv\Scripts\python.exe -X utf8 spikes\upper_grasp_try.py --piece soma_t --posture 2 --at 207.8 367.7 --yaw 142.9 --method low --mat-bias -0.75 -2.75 --stage grasp
```

- low 를 본 뒤 `--method tilt` 로 같은 순서를 한다 (받침 바깥으로 15° 기울임).
- 닿거나 조각이 밀리면 거기서 `q` 로 멈추고 적는다. 다음 단계로 가지 않는다.
- `--mat-bias -0.75 -2.75` 는 지금 앱 폴더에 있는 위치 보정 값이다 (커밋 전). 앱 폴더 값이 바뀌면 같이 바꾼다.
- 이 브랜치 코드 값 `motion.MAT_BIAS_MM` 은 (-0.75, 2.25) 로 y 가 다르다. 어느 값이 맞는지 실물로 확인한다 (확인 필요).
- 속도는 5% 다. 팔 2 는 `--plan-only` 만 된다.
- 기록은 `Thursday-camgrasp\logs\upper_grasp_try\` 에 남는다.

## 3-3. 손목 정답 세트 찍기

팔 1 의 L 하나만 먼저 끝까지 해 보고, 오차 표를 본 뒤 조각을 늘린다. 팔이 움직이므로 사람이 실행한다.

1. 한방에서 팔을 준비 자세로 옮기고 한방을 끈다. E-stop 을 손 닿는 곳에 둔다.
2. 앱을 돌리는 폴더에서 PowerShell 을 열고, 놓을 자리를 본다. 이 명령은 팔을 움직이지 않는다.

```powershell
.venv\Scripts\python.exe -X utf8 spikes\wrist_ref_capture.py j --arm follower_1 --piece soma_l --plan-only
```

3. 화면에 나온 칸 가운데 자리에 조각을 놓고 손을 뺀다. 같은 명령에서 `--plan-only` 를 빼고 실행한다.

```powershell
.venv\Scripts\python.exe -X utf8 spikes\wrist_ref_capture.py j --arm follower_1 --piece soma_l
```

4. 오차 표를 본다. 이 명령도 팔을 움직이지 않는다.

```powershell
.venv\Scripts\python.exe -X utf8 spikes\wrist_ref_table.py
```

5. 숫자가 괜찮으면 같은 팔의 나머지 조각을 찍는다. `j` 는 팔 · 층마다 한 번만 하고, 다른 조각은 `ref` 로 한다.

| 층 | `j` 로 찍는 조각 | `ref` 로 찍는 조각 |
|---|---|---|
| 1층 | `soma_l` | `soma_v` · `soma_t` · `soma_z` |
| 2층 | `soma_p` | `soma_a` · `soma_b` |

6. 팔 2 는 `--arm follower_2` 로 같은 순서를 한다.

- 조각은 늘 화면에 나온 자리에 놓는다. 자리는 조각마다 다르다.
- 두 팔 · 조각 7개 모두 계획까지는 선다 (12/13 맥에서 `--plan-only` 로 계산). 실물 확인은 전이다.
- 다른 눕는 자세는 `--posture <번호>` 를 붙인다 (아래 4장 표). 3층 자세는 안 된다.
- `j` 를 다시 재면 같은 팔 · 층 조각의 오차가 바뀐다. 표의 비고에 나오면 그 조각을 `ref --overwrite` 로 다시 찍는다.
- 결과는 `config\calibration\wrist_ref\` 에, 사진과 숫자는 `logs\wrist_ref\` 에 남는다.

표를 읽는 법:

- **옮김 오차**: 팔을 5mm 씩 옮겨, 실제로 간 거리와 손목으로 잰 거리의 차이다. 작을수록 좋다.
- **겹침 최소**: 정답 사진과 모양이 겹친 정도다. 1 에 가까울수록 좋다.
- **비고**: 못 찾은 횟수, 파일이 없는 경우처럼 다시 볼 것이 나온다.
- 합격 선은 없다. 어느 조각을 켤지는 숫자를 보고 팀이 정한다.

## 3-4. 잡힘 네모 재기

**순서는 정답 사진(3-3) → 잡힘 네모(3-4) → 켜기(3-5) 다.** 잡힘 네모는 손목 사진에서 조각이 집게에 있는지 보는 자리다. 이 값이 없는 조각은 켜도 맞추기만 하고 집기 전에 멈춘다.

도구는 팔을 움직이지 않는다. 팔은 사람이 한방 원격조작(리더암)으로 움직인다.

1. 한방을 켜고 팔 · 손목 카메라를 연결한다. E-stop 을 손 닿는 곳에 둔다.
2. 원격조작으로 조각을 집어 위로 50mm 쯤 들고 멈춘다. 앱이 집을 때처럼 수직으로, 같은 칸을 쥔다.
3. 다른 PowerShell 창에서 찍는다. 손은 사진에 안 보이게 뺀다.

```powershell
.venv\Scripts\python.exe -X utf8 spikes\wrist_held_box.py shoot --arm follower_1 --piece soma_l --kind held
```

4. 내려놓고 다시 집어 든 뒤 또 찍는다. **5번** 한다. 같은 자세를 그대로 여러 번 찍지 않는다.
5. 놓친 모습을 찍는다. 조각을 매트에 둔 채 집게를 닫고 같은 높이로 든다. **3번** 하고, 조각을 조금씩 옮긴다.

```powershell
.venv\Scripts\python.exe -X utf8 spikes\wrist_held_box.py shoot --arm follower_1 --piece soma_l --kind empty
```

6. 네모를 구한다. 숫자와 그림을 보고, 초록 네모가 쥔 조각 위에 있으면 `y` 를 누른다.

```powershell
.venv\Scripts\python.exe -X utf8 spikes\wrist_held_box.py make --arm follower_1 --piece soma_l
```

- 사진이 모자라거나, 쥔 자리가 들쭉날쭉하거나, 놓친 사진과 구별이 안 되면 저장하지 않고 이유를 말한다.
- 이유에 사진 이름이 나오면 `logs\wrist_held\follower_1_soma_l\` 에서 그 사진을 지우고 다시 찍는다.
- 값은 `config\calibration\wrist_held.yaml` 에 팔 · 조각마다 따로 남는다. 조각마다 잰다.
- 장수와 문턱은 시작값이다. 실물로 확인하지 않았다.

## 3-5. 손목 맞추기를 앱에서 켜 보기

앱의 "집어 들고 기다리기" (조립 건네기) 에만 연결했다. 가짜 팔 · 가짜 사진으로만 확인했다. 팔이 움직인다.

1. 앱을 돌리는 폴더에 `config\calibration\wrist_ref\` 파일이 있어야 한다.
2. `config\hanbang_v2.yaml` 에 켤 조각만 적고 앱을 켠다. 적지 않은 조각은 지금 방식으로 집는다.

```yaml
camera_assist:
  wrist_align:
    follower_1: [soma_l]
    follower_2: false
```

3. 잡힘 네모를 재지 않은 조각은 맞춘 뒤 **집기 전에 멈춘다** ("잡힘 네모 없음"). 맞춘 자리만 보고 싶을 때는 이렇게 먼저 해도 된다.
4. 잡힘 네모를 잰 조각은 집기 · 잡힘 확인 · 다시 잡기까지 한다.
5. 다 본 뒤 `false` 로 돌려 둔다.

- 정답 세트가 없는 조각 · 손목이 못 보는 자리는 맞추기 없이 위 카메라 값으로 집는다.
- 앱은 조각이 기본 자세라고 보고 집는다. 다른 눕는 자세는 PR #212 가 들어와야 한다.
- 놓친 뒤 조각이 손목 화면에서 사라지면 위 카메라로 다시 보지 않고 멈춘다.
- 집게가 끝까지 닫히지 않고 거의 그대로면 (걸림) 다시 잡지 않고 멈춘다.
- 손목 맞추기로 다시 잡기까지 다 써도 못 잡으면 그 조각을 바로 뺀다 (조립이 또 집지 않는다).
- 맞추기를 못 쓰고 위 카메라 값으로 집으면 앱이 "손목 맞추기 없이 집었어요: 이유" 를 말한다. 맞춘 성공으로 세지 않는다.
- J 를 다른 보는 방향으로 다시 재면 그 J 를 쓰던 정답 세트는 쓰지 않는다 (위 카메라 값으로 집음). 정답 세트를 다시 찍는다.

## 4. 자세 번호 표

위에서 본 모양이다. `■` 는 큐브가 있는 자리, `/` 는 줄 바꿈 (앞의 줄이 로봇 쪽), 층은 아래부터 적었다. 어느 방향으로 돌려 놓아도 같은 번호다.

| 번호 | 층 수 | 1층 | 2층 | 3층 |
|---|---|---|---|---|
| V0 | 1 | ■□/■■ | | |
| V1 | 2 | ■■ | ■□ | |
| V2 | 2 | ■□ | ■■ | |
| L0 | 1 | ■□□/■■■ | | |
| L1 | 1 | ■■■/■□□ | | |
| L2 | 2 | ■■■ | ■□□ | |
| L3 | 3 | ■■ | ■□ | ■□ |
| L4 | 3 | ■□ | ■□ | ■■ |
| T0 | 1 | □■□/■■■ | | |
| T1 | 2 | ■■■ | □■□ | |
| T2 | 2 | □■□ | ■■■ | |
| T3 | 3 | ■□ | ■■ | ■□ |
| Z0 | 1 | □■■/■■□ | | |
| Z1 | 1 | ■■□/□■■ | | |
| Z2 | 2 | □■■ | ■■□ | |
| Z3 | 3 | ■□ | ■■ | □■ |
| P0 | 2 | ■□/■■ | □□/■□ | |
| P1 | 2 | ■□/□□ | ■■/■□ | |
| A0 | 2 | □□/■■ | ■□/■□ | |
| A1 | 2 | ■□/■■ | □□/□■ | |
| A2 | 2 | □■/□□ | ■■/■□ | |
| B0 | 2 | ■□/■□ | □□/■■ | |
| B1 | 2 | □□/■□ | ■■/■□ | |
| B2 | 2 | ■□/■■ | ■□/□□ | |
