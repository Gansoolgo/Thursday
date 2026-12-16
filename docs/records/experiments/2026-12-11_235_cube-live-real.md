# 실험 기록: 한방 v2 앱에서 소마 큐브 판독을 실물로 돌려 보기

결론: 12월 16일 녹화 재생은 8/11, 연속 제거·재조립 모의 시험은 216/216이었다. 12월 11일 실물 시험에서는 빼지 않으면 2번 모두 완성했고, 빼면 2번 모두 복구하지 못했다. 양팔 준비와 AI 추천은 모의 조립에서 확인했다. 첫 조각 모의 추첨에서 연속 반복은 3,436회에서 1,163회로 줄었다. 간결한 카드 화면 관련 시험 80개를 통과했다. 수정 뒤 실물 확인은 남았다. 12월 16일 모의 시험에서 화면 추천과 첫 집기가 Z로 일치했다. 같은 날 실물에서는 L과 A를 알아봤지만 L 하나일 때 위치를 확정하지 못했다.

- 결과: 부분 성공
- 날짜: 2026-12-11
- 작성자: (확인 필요) — Claude 초안
- 관련 Issue: #235 (판독 부품은 #228, 겹쳐 그리기는 #240)

## 1. 무엇을 알고 싶었나
녹화로만 채점한 판독기(#228)가 앱 안에서 실물 카메라로도 쓸 만한지 알고 싶었다.
사람이 7조각을 하나씩 쌓을 때 조각마다 맞게 읽는지, 몇 초 만에 읽는지, 어디서 틀리는지 본다.
통과 기준은 미리 정하지 않았다.

## 2. 결과

| 회차 | 쌓은 방식 | 판독 결과 | 틀린 판독 |
|---|---|---|---|
| 1 | 놓다가 T · A · V 를 올렸다 뺌, 끝까지 맞추지 않음 | 실제 4조각인데 "7개 완성"으로 남음 | 3번 (P+V, B+V, A 를 V 로) |
| 2 | P · B · L · Z 놓은 뒤 Z 를 뺐다 다시 놓음 | Z 를 뺀 순간부터 틀림, 막힘(풀이 0) | 3번 연속, 되돌아오지 못함 |
| 3 | 빼지 않고 P · A · B · L · T · Z · V | 7개 모두 맞음, 완성 | 0번 (L 한 칸 밀림 · T 방향을 스스로 고침) |
| 4 | 빼지 않고 A · P · L · Z · T · B · V | 7개 모두 맞음, 완성 (1분 37초) | 0번, 고침도 0번 |

- 2회차 전에 한 번 더 놓아 본 구간(16:24:54~16:26:17)이 있다: 보라 P → 갈색 A (A 로 맞게 읽음) → 두 조각을 옮겨 다시 놓음 → V 로 잘못 읽음 → 매트 비움.
- 시험 내내 쓰지 않는 조각은 보관 칸(S1~S7)이 아니라 매트 밖 책상에 두었다. 판독기는 '보관대에 보이는 조각'을 큐브 기억과 후보에서 빼는데, 이번에는 그 처리가 쓰일 수 없었다.
- 조각 하나를 읽는 데 걸린 시간 (손이 처음 보인 때 → 그 조각을 읽은 때): 4회차 7 · 9 · 8 · 17 · 11 · 9 · 9초, 3회차 8 · 11 · 11 · 7 · 9 · 12 · 8초.
- 판독기 자체는 1.1~1.3초마다 한 번 돈다 (앱 상태 소식의 age_s 로 8초 동안 잼).
- 빈 매트로 돌리면 "큐브 자리가 비었음 → 처음부터"로 되돌아갔다 (3번 모두).
- 다 쌓은 뒤 조각을 보관 칸(S1~S7)에 돌려놓으면 "뺌 X (칸으로 돌아옴)"으로 7개 모두 알아챘다.
- 사진 · 판독 기록: 로컬 `Thursday-data/cube_trials/1211_run1`, `1211_run2`(2 · 3회차), `1211_run4` (판독이 바뀔 때마다 위 카메라 사진 1장 + events.jsonl). 공유 폴더에는 아직 안 올림.

## 3. 잘 안 된 것과 원인
- 큐브에서 조각을 빼면 "새로 놓음"으로 읽는다. 2회차: Z 를 뺀 화면을 "+V"로 읽고, 다음엔 "Z 를 빼고 T 로 고침"으로 더 틀어졌다. Z 는 손에 들고 매트 밖으로 가져갔다 (16:27:51 사진).
- 한 번 틀린 기억 위에서 고치려다 다른 틀린 답으로 바뀐다. 사람이 되돌리거나 답할 방법이 없다: "V 자리가 두 가지로 보여요. 맞는 쪽을 골라 주세요" 같은 물음이 화면 글자로만 나오고 고를 버튼 · 말이 없다. 되돌리는 길은 매트를 비우는 것 하나뿐이다.
- 1회차의 틀린 "완성"은 4조각만 남은 뒤에도 바뀌지 않았다 (16:22:26 이후 판독 그대로).
- 손이 조각을 쥐고 있는데 읽은 적이 1번 있다 (1회차 16:19:53, 사진에 손이 보임).
- 갈색 A 와 초록 B 의 이름이 실물과 바뀌었을 수 있다고 사용자가 봤다. 판독기가 계산한 자리를 사진에 옮겨 보면 위치는 맞았다. 3 · 4회차에서는 갈색을 A, 초록을 B 로 색 물음 없이 읽었다 (4회차 A 혼자 점수 4.91). 색을 빼고 높이 모양만으로 A · B 를 견주려 했으나 rec8 녹화에는 A 를 읽은 장면이 없고, 실물은 카메라가 끊겨 못 봤다. 실물 갈색 조각이 코드의 soma_a 모양인지는 확인 필요.
- 느리게 느껴진 주된 이유는 판독 주기가 아니라 틀렸다 고치는 시간이다 (1회차 B 하나에 약 25초).
- 시작 준비에서 막힌 것 두 가지 (판독기 문제는 아님):
  - HP60C bridge 를 저장소 폴더에서 켜면 `No config file in configurationfiles` 로 영상이 안 나온다. `C:\hp60c\bridge` 에서 켜야 한다. 이 PC 는 노트북 쪽 USB 구멍이 바뀌어 hp60c_ports.txt 도 새 위치로 고쳤다 (원본 hp60c_ports.before_1211.txt).
  - 카메라를 다시 꽂은 뒤 팔로워 2대의 관절 읽기가 계속 `Port is in use` 로 실패해 판독기가 "팔이 움직이는 중이라 기다려요"에서 멈췄다. 팔을 다시 연결하니 풀렸다. 통신 라이브러리(scservo_sdk)는 보내는 중 예외가 나면 사용 중 표시(is_using)가 켜진 채 남는다.

## 4. 다음 할 일
- 경윤님께 제안: 조각을 뺐을 때 알아채기, 화면 "처음부터" · 물음에 고르는 버튼, 다른 정보를 힌트로 받기 (보관 칸에서 사라진 조각 · 조립 안내 #240 · 말 "초록 놓았어").
- 갈색 조각이 코드의 A 모양인지 실물로 확인한다 (평평하게 놓고 솟은 칸이 어느 팔 위인지).
- 손을 기다리지 않고 매 주기 읽는 실험판으로 다시 쌓아 본다 (아래 부록, 실물 시험 안 함).
- 관절 읽기 `Port is in use` 가 남으면 앱이 스스로 풀게 하는 수정 (app/hw/robot.py, 담당자 확인 필요).

---

## 부록

### 환경
| 항목 | 값 |
|---|---|
| 장치 | 노트북 (Intel Core Ultra 5 225H), 판독은 CPU |
| OS | Windows 11 Pro (빌드 26300) |
| 앱 | 한방 v2 (`python -X utf8 -m app.ui.v2`), 브랜치 feature/29-direct-act — 큐브 파일은 #240 전 main 과 같음 (겹쳐 그리기 없음) |
| 판독 설정 | config/cube_live.yaml 의 session · colors 를 로컬에서만 채움: session `20261208_163245`, colors `soma_colors.json` (커밋 안 함) |
| 카메라 | HP60C 2대: 0번 위 11.4 fps, 1번 옆 16.0 fps (bridge 표시) |
| 위 카메라 자리 | 12/08 보정 사진과 코너 표식 2개 비교, 차이 1픽셀 안 (나머지 2개는 팔에 가려 못 찾음) |
| 팔 | 팔로워 2대 연결 (토크 켬, 움직이지 않음). 리더 연결 안 됨 |

### 방법
1. `C:\hp60c\bridge` 에서 bridge 실행, 앱 실행 후 설정 탭 "모두 연결" (사람이 누름).
2. 판독 기록기(scratchpad 의 cube_watch.py)를 앱 상태 소식 `/ws` 에 붙여, 큐브 판독이 바뀔 때마다 events.jsonl 한 줄과 위 카메라 사진을 저장 (읽기만 함).
3. 사람이 빈 매트에서 조각을 하나씩 놓고, 놓을 때마다 손을 빼고 몇 초 기다림. 실제 놓은 조각은 사람 말과 저장된 사진으로 맞춰 봄.

### 손 대기 끈 실험판 (실물 시험 안 함)
- 저장소 파일은 바꾸지 않고, 켤 때만 `CubeLive.step_view` 를 "매 주기 읽기"로, `cube_live_cam.hand_seen` 을 항상 False 로 바꿔 끼운다.
- 녹화 채점: `spikes/cube_live_replay.py --rec live_rec8` 에서 원래와 같은 8/11 (`3:P≠PZ 8:P≠- 11:BPT≠BPTZ`).

### 자세한 숫자
- 기록 줄 수 · 상태별 (hand / reading / done / dead_end): 1회차 36줄 21/10/2/1, 2 · 3회차 62줄 33/25/2/2, 4회차 17줄 9/7/1/0.
- 나온 물음 종류: color (놓은 자리 색이 다름), place (자리가 두 가지), multi (두 개를 같이 놓음), offset (큐브 밖으로 비켜 있음).
- 관절 읽기 오류 원문: `관절 읽기 실패: Failed to sync read 'Present_Position' on ids=[1, 2, 3, 4, 5, 6] after 1 tries. [TxRxResult] Port is in use!`


## 2026-12-15 · #235 위층 조각을 빼고 다시 놓기 (Codex 초안)

모의 조립에서 4개와 7개를 쌓고 위층 조각을 뺐다가 다시 놓으면 원래 위치까지 맞았다. live_rec8은 5/11에서 6/11로 올랐다.

- 결과는 부분 성공이다. #279의 cdc2e2f에서 시작했다. 실물 재시험은 하지 않았다.
- 노트북에서 아래 명령을 실행했다. 정답과 채점 코드는 그대로 두었다.

```powershell
$py='C:/Users/lenovo/Downloads/Thursday/.venv/Scripts/python.exe'
$data='C:/Users/lenovo/Thursday-data/cube_recs'
& $py spikes/cube_live_replay.py --data $data --rec live_rec8
& $py -m pytest -q -rxX -k "cube or server_v2" -p no:cacheprovider
& $py -m ruff check --no-cache app/vision/cube_live.py tests/test_cube_live_step.py
```

```text
맞음 5/11 (45%)  131초
  live_rec8    5/11  0:T≠- 3:P≠PZ 4:PZ≠- 6:PT≠T 11:BPT≠PT 12:BPTZ≠PT
맞음 6/11 (55%)  140초
  live_rec8    6/11  0:T≠- 4:PZ≠- 6:PT≠T 11:BPT≠PT 12:BPTZ≠PT
272 passed, 2 skipped, 5534 deselected, 1 xfailed, 1 xpassed in 152.63s (0:02:32)
All checks passed!
```

- 11시 00분 04초에 Z를 빼고 P로 읽었다. 14초에 Z를 다시 읽어 PZ가 됐다. 19초에 조립 구역에서 높이가 기준을 넘은 픽셀이 0개라 빈 상태로 돌아갔다. 4번 구간은 21초 직전 상태로 채점해 오답이다.
- 6번은 P가 보관대에 있다고 판독했다. 실제 위치와 보관대 색 분류, 11·12번의 A·B 정답 기준은 확인 필요.

## 2026-12-16 · #235 색과 보이는 면을 이용한 재판독 (Codex 초안)

같은 녹화 336장으로 기존 채점은 8/11이었다. 판독 범위를 바로잡자 6/11에서 8/11로 올랐다. 이후 면과 색을 대조해도 같은 점수였다.

- 노트북에서 실행했다. 원본 깊이가 있는 녹화는 live_rec8 하나였다. 로봇과 실제 카메라는 실행하지 않았다.
- 판독 범위만 고친 경우 131초, 면과 깊이를 비교한 경우 109초, 색 표본을 한꺼번에 계산한 경우 65초였다. 최종 코드로 두 번 실행해 57초와 48초가 걸렸다. 다른 시험이 동시에 돌아간 경우도 있다.
- 전달 칸 사이에서 조각이 잘리지 않게 판독 범위를 조정했다. 손 안전 구역 설정은 그대로 두었다.
- 같은 조립 전체를 돌렸을 때와 한 조각을 뺐을 때를 비교한다. 높이만으로 헷갈리면 위·옆에서 실제 보이는 면의 색과 위 카메라 깊이를 비교한다.

### 녹화 정답과 원본 대조

기존 정답과 채점 코드는 수정하지 않았다. 채점은 다음 구간 시작과 10초 중 더 이른 시각의 직전 값을 쓴다. 원본 두 방향을 다시 보니 아래 차이가 있었다. 팀 확인이 필요하다.

| 구간 | 기존 정답 | 최종 판독 | 원본에서 보인 것 |
|---|---|---|---|
| 3 | P | PZ | 11시 00분 04초와 10초에 보라 P 밑에 파란 Z가 보인다. 12월 15일 초안의 Z 제거는 당시 판독기의 판단이었다. |
| 11 | BPT | APTZ | 11시 02분 32초에는 초록 A와 P·T가 있다. 35초에 Z가 보인다. 판독은 36초부터 Z를 포함했다. 채점은 38초 직전이다. |
| 12 | BPTZ | APTZ | 11시 02분 38초와 45초에 초록 A가 보인다. 현재 색표에서 B는 갈색이다. |

11시 01분 40초 P를 옮긴 뒤 일시적으로 빈 상태가 되는 현상도 최종 출력에서 사라졌다. 녹화 점수는 조각 이름만 비교하므로 조각별 위치는 별도 확인이 필요하다.

### 모의 시험

- 이미 맞게 읽은 완성 상태에서 시작했다. 해답 12개를 각 3가지로 움직였다. 216단계 모두 이름과 칸 위치가 일치했다. 7개에서 6·5·4개로 하나씩 빼고 5·6·7개로 다시 놓았다. 매 단계 조각 이름과 칸 위치를 비교했다.
- 별도 대조 시험에서 조각을 빼지 않고 회전만 시켰다. 색을 지운 90도 회전은 이름 12/12, 위치 9/12였다. 완성된 정육면체는 높이만으로 방향을 구분할 수 없다. 색을 쓰면 위치 12/12였다.
- 어두운 면의 깊이를 먼저 지우고 흐림을 적용한 별도 시험은 12개 중 1개만 제거와 재배치에 모두 성공했다. 4개는 아홉 기둥이 전부 측정 불가였다. 깊이 누락과 흐림이 동시에 심한 조건은 남은 과제다.

### 명령과 결과

```powershell
$py='C:/Users/lenovo/Downloads/Thursday/.venv/Scripts/python.exe'
$data='C:/Users/lenovo/Thursday-data/cube_recs'
$report=Join-Path $env:TEMP ("cube235-"+[guid]::NewGuid().ToString()+".json")
& $py spikes/cube_live_replay.py --data $data --rec live_rec8 --out $report
& $py -m pytest -q -rxX -k "cube or server_v2" -p no:cacheprovider
& $py -m ruff check --no-cache app/vision/cube*.py tests/test_cube*.py
& $py -m ruff format --check --no-cache app/vision/cube*.py tests/test_cube*.py
```

```text
맞음 8/11 (73%)  57초
  live_rec8    8/11  3:P≠PZ 11:BPT≠APTZ 12:BPTZ≠APTZ
애매함 종류별 수: {'place': 1, 'unread': 1}
303 passed, 2 skipped, 5534 deselected, 1 xfailed, 1 xpassed in 146.88s (0:02:26)
All checks passed!
17 files already formatted
```

<details>
<summary>연속 제거·재배치 모의 시험 명령</summary>

```powershell
@'
import sys
sys.path.insert(0,'tests')
from test_cube_live_step import *
from collections import Counter
for mode in ['turn','shift','tilt']:
 result=Counter()
 for i in range(12):
  sol=soma.solutions()[i*617+221]
  order=build_order(sol)
  n=7
  before={p:sol[p] for p in order[:n]}
  last=order[n-1]
  rest={p:sol[p] for p in order[:n-1]}
  look=sd.Look(noise_mm=2,holes=.02)
  if mode=='blur':look=sd.Look(noise_mm=3,holes=.08,blur_mm=6,dark_holes=0)
  b=Bench(look,seed=i+17,no_color=mode=='no_color')
  l=b.live
  l.blur_mm=look.blur_mm
  l.state=before.copy()
  l.pose=sd.POSE
  l.order=[letter(p) for p in before]
  l.last_px=int((sd.render(before,look,random.Random(i)).height>12).sum())
  if mode=='shift': b.look=replace(look,true_pose=cl.cr.CubePose(sd.POSE.x+7,sd.POSE.y-5,4))
  if mode=='tilt': b.look=replace(look,true_pose=cl.cr.CubePose(sd.POSE.x+15,sd.POSE.y-6,15))
  if mode in ('turn','no_color'): b.look=replace(look,true_pose=cl.cr.CubePose(sd.POSE.x+75,sd.POSE.y,90))
  def matchpos(rep, target):
   if rep.pose is None:return False
   return world_state(rep.pieces,rep.pose)==world_state(target,b.look.true_pose)
  for count in (6,5,4,5,6,7):
   state={k:sol[k] for k in order[:count]}
   r=b.place(state)
   result[('names',set(r.pieces)==set(state))]+=1
   result[('pose',matchpos(r,state))]+=1
 print(mode,result)
'@ | & $py -
```

```text
turn Counter({('names', True): 72, ('pose', True): 72})
shift Counter({('names', True): 72, ('pose', True): 72})
tilt Counter({('names', True): 72, ('pose', True): 72})
```
</details>

## 2026-12-16 · 판독 기반 양팔 준비와 AI 추천 (초안)

양팔 동시 집기와 세 번째 후보 전달은 모의 시험에서 확인했다. 실제 팔과 스피커는 확인하지 않았다.

- #235 · Codex · 부분 성공
- 양팔이 동시에 집을 때 첫 조각을 고른 뒤 두 번째 순위가 바뀌는지 확인했다. 모의 점수 L 9, P 8, T 7, V 6에서 L을 정한 뒤 T 5, P 2로 다시 계산해 L과 T를 집었다. 두 팔이 집는 동안 AI에 V 후보를 보냈다.
- Phi에 모의 L·T 좌표와 V 1, Z 3 후보를 전달했다. 초기 응답은 30.28초, 14.76초 모두 선택 실패였다. 완전한 Plan 예시를 넣고 대기 한도를 90초로 둔 진단에서는 Z를 선택했다(17.11초, 4.73초). 앱 기본 한도는 8초다. 미리 불러온 모델은 기본 한도에서 Z를 선택했다(4.42초, 최종 4.8초).
- 초기 모의 시험 267 passed in 87.03s (0:01:27). 최종 269 passed in 65.11s (0:01:05). Ruff All checks passed!
- 다음 확인은 실물 판독과 음성 안내, 양팔 전달 순서, Pi 응답 시간이다.

### 최종 확인 명령

```powershell
$bin='.venv/Scripts'
& "$bin/python.exe" -B -m pytest -q -p no:cacheprovider tests/test_cube_assembly.py tests/test_assembly.py tests/test_assembly_flow.py tests/test_server_v2.py --tb=short
& "$bin/ruff.exe" check --no-cache app/core/cube_advisor.py app/core/assembly.py app/ui/v2/runtime.py app/ui/settings.py app/vision/backend.py tests/test_cube_assembly.py
& "$bin/python.exe" -B -c "import time; from app.core.cube_advisor import CubeAdvisor; from app.ui import ai; from app.vision import backend; backend.llm_warm(ai.model_path('llm'),ai.default_device('llm')); a=CubeAdvisor(); opts={p:dict(object_id=p+'_0',ways=n) for p,n in [('soma_v',1),('soma_z',3)]}; seen={'soma_l':[(1,0,0),(2,0,0),(2,0,1),(2,0,2)],'soma_t':[(0,2,0),(1,2,0),(1,2,1),(2,2,0)]}; args=(seen,list(seen),opts)
for i in range(1):
 a.reset(); t=time.monotonic(); a.choose(*args); print(a.future.result(90),a.choose(*args),round(time.monotonic()-t,2))"
```

## 2026-12-16 · 첫 조각 반복 완화 (초안)

모의 추첨 10,000회에서 직전과 같은 조각이 나온 횟수는 3,436회에서 1,163회로 줄었다. 첫 회를 제외한 비교 횟수는 9,999회다.

- #235 · Codex · 모의 시험 성공. 실제 장비 확인은 남았다.
- 모든 조각을 쓸 수 있는 첫 상태에서 해답 수 상위 세 조각을 사용했다. 경계 동점은 포함한다. 직전 첫 조각의 가중치만 1/4로 줄였다.
- 감점 전 L 3854, P 3571, T 2575. 감점 후 L 3668, P 3522, T 2810.
- 화면 연결 전 271 passed in 67.43s (0:01:07). 화면 연결 후 80 passed in 9.40s. 두 시험에 같은 항목이 포함된다.

```powershell
$bin='.venv/Scripts'
& "$bin/python.exe" -B -c "import random,collections; from app.core.assembly import _opening_piece; from app.core.soma import next_pieces
counts=next_pieces()
for penalty in [False,True]:
 random.seed(235); prev=None; hits=0; totals=collections.Counter()
 for _ in range(10000):
  p=_opening_piece(counts,prev if penalty else None); hits+=p==prev; totals[p]+=1; prev=p
 print(penalty,totals,hits)"
& "$bin/python.exe" -B -m pytest -q -p no:cacheprovider tests/test_cube_assembly.py tests/test_assembly.py tests/test_assembly_flow.py tests/test_server_v2.py --tb=short
& "$bin/python.exe" -B -m pytest -q -p no:cacheprovider tests/test_cube_assembly.py --tb=short tests/test_cube_card_v2.py tests/test_cube_loop_v2.py tests/test_cube_overlay_v2.py
```

## 2026-12-16 · 소마 카드 문구와 배치 (초안)

- #235 · Codex · 모의 화면 확인 성공. 실제 장비는 실행하지 않았다.
- SampleCube의 두 조각 상태를 Chrome에서 확인했다. 남은 해답 61가지, 추천 T 13가지, L 10가지, P 8가지였다.
- `python -B -m pytest -q -p no:cacheprovider tests/test_cube_assembly.py --tb=short tests/test_cube_card_v2.py tests/test_cube_loop_v2.py tests/test_cube_overlay_v2.py` → 80 passed in 9.55s
- `ruff check --no-cache tests/test_cube_card_v2.py` → All checks passed!

## 2026-12-16 · T 다음 P 추천 그림 재현 (초안)

- #235 · Codex · 사진과 같은 방향의 T를 모의 입력했다. 실물 좌표는 확인하지 않았다.
- T 시작 행 1에서 고정 격자 해답은 0개, 격자 이동을 허용하면 480개다. P 추천 4칸 중 3칸은 y=3이다. 시작 행 0으로 함께 옮기면 P가 격자 안에 들어오며 겹침 없이 해답 93개다.
- 받침 조건으로 끝까지 채울 수 있는 수는 T 480/480, T와 P 93/93이다. 실물 배치 시험은 하지 않았다.

```powershell
$bin='.venv/Scripts'
& "$bin/python.exe" -B -c "from app.ui.v2 import cube as c; from app.vision.cube_live import ways_left; from app.core import soma
for y in [0,1]:
 t=frozenset([(0,y,0),(1,y,0),(2,y,0),(1,y+1,0)]); s={'soma_t':t}; print(y,ways_left(s),len(c._ids(s)),c.next_moves(s)); p=frozenset(map(tuple,c.next_moves(s)[0]['cells']));print('P valid',p in soma.placements('soma_p'), 'overlap',p&t,'pair',ways_left(dict(s,soma_p=p)))
"
& "$bin/python.exe" -B -c "from app.ui.v2 import cube as c; from app.core import soma
s={'soma_t':frozenset([(0,0,0),(1,0,0),(2,0,0),(1,1,0)])}
for n in range(2):
 ids=c._ids(s); good=0
 for i in ids:
  sol=c._SOLS[i]; filled=set().union(*s.values())
  while True:
   new=filled.union(*(cells for cells in sol.values() if soma.supported(cells,filled)))
   if new==filled: break
   filled=new
  good+=len(filled)==27
 print(len(ids),good)
 s['soma_p']=frozenset(map(tuple,c.next_moves(s)[0]['cells']))
"
```

## 2026-12-16 · #279 추천 격자와 실물 조립 관찰 (초안)

모의 화면에서는 T와 P가 같은 격자 안에 들어갔다. 실물은 기존 서버에서 3개를 전달한 뒤 H1 복귀 오차로 조립이 멈췄다.

- #235 · Codex · 부분 성공. 새 카드와 hand3_v3 적용 전의 실물 서버를 관찰했다. 사람이 조립을 시작했다. 앱 /ws에 보낸 질문은 “작업대 상태 알려 줘”였다. 응답은 “위 카메라가 아직 조각을 못 봤어요.”였다.
- /ws 상태를 150초 동안 관찰했다. L 손 전달 뒤 첫 판독은 L 480가지였다. L 높이 17mm 확인 질문이 남았고 cube_used는 비었다. 화면 후보는 Z 76, T 72, P 49였고 양팔은 V와 A를 집었다.
- V는 H2, A는 H1에 놓았다. A를 놓을 때 Z 집기를 시작했다. “전달 칸 1에서 돌아오다가 팔 1이 멈췄어요 (STATE_INVALID · 자리에 안 옴 — 손끝 17mm 차이 (기준 15mm) — 집게 안 닫음).” 이후 조립은 비활성이었다.
- 정면과 측면에서 L과 A가 붙어 있고 V가 따로 있는 장면을 확인했다. 판독은 L·A 8가지였다. 위치와 방향의 정량 오차는 (확인 필요). 영상 파일은 저장하지 않았다.
- 모의 시험에서 전체 11520개 해답을 받침 조건으로 끝까지 쌓을 수 있었다. 새 화면의 실물 시험은 (확인 필요).

```powershell
$bin='.venv/Scripts'
& "$bin/python.exe" -B -m pytest -q -p no:cacheprovider tests/test_cube_assembly.py --tb=short tests/test_cube_card_v2.py tests/test_cube_loop_v2.py tests/test_cube_overlay_v2.py tests/test_assembly.py tests/test_assembly_flow.py tests/test_palm_handover.py tests/test_server_v2.py
# 375 passed, 1 skipped in 111.90s (0:01:51)
& "$bin/ruff.exe" check --no-cache app/core/assembly.py tests/test_cube_assembly.py tests/test_cube_card_v2.py; & "$bin/ruff.exe" format --check --no-cache app/core/assembly.py tests/test_cube_assembly.py tests/test_cube_card_v2.py; git diff --check; & "$bin/python.exe" -B -m pytest -q -p no:cacheprovider tests/test_cube_assembly.py --tb=short tests/test_cube_card_v2.py tests/test_cube_loop_v2.py tests/test_cube_overlay_v2.py
# All checks passed!
# 3 files already formatted
# 83 passed in 18.00s
```

## 2026-12-16 · 판독 화면과 전달 순서 일치 (초안)

모의 장비에서 화면의 첫 추천과 팔이 처음 집는 조각이 Z로 일치했다. 실물 시험은 하지 않았다.

- #235 · Codex 구현 · Claude 분리와 재시험 · 부분 성공
- 세운 L에서 화면은 Z를 추천했지만 팔은 T를 골랐다. 화면은 가장 좋은 한 자리의 해답 수를, 팔은 모든 자리의 합을 썼기 때문이다. 이제 두 팔이 비고 판독이 확정되면 화면 순서를 먼저 쓴다.
- 판독이 애매하면 추천을 숨기고 새로 집지 않는다. 확정되면 다시 집는다.
- 높이 확인 질문은 정상 높이가 두 번 이어지면 사라진다. 실물에서는 L 높이가 17mm 높다는 질문이 계속 남았다.
- 실물에서 판독 정확도가 달라지는지는 (확인 필요).

```powershell
$py='C:/Users/lenovo/Downloads/Thursday/.venv/Scripts/python.exe'
& $py -B -m pytest -q -p no:cacheprovider --tb=short
# 5845 passed, 10 skipped, 2 xfailed, 1 xpassed, 1 warning in 972.25s (0:16:12)
& $py -m ruff check --no-cache .
# All checks passed!
```
