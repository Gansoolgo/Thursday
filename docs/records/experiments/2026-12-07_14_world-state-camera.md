# 실험 기록: 위 카메라 사진 → World State 첫 실제 사진 시험

결론: 위 카메라(bridge 1번)로 찍으면 조각 4개를 모두 찾고, L 을 다시 놓은 마지막 실행에서 위치 오차 중간값 3.0 mm · 최대 4.8 mm, 각도 오차 최대 2.0°, 칸 4/4 일치였다.

- 결과: 위치 · 각도 · 칸은 맞음. y 오차가 4개 모두 음수(−0.7 ~ −4.6 mm)라 y 쪽으로 조금 치우친 것으로 보임 (원인 확인 필요). 매트 밖(x 666 mm)에 실제로 있던 B 조각(정답지에 안 적음)도 두 실행 모두 같은 자리에서 찾음. 통과 기준은 (확인 필요)
- 날짜: 2026-12-07
- 작성자: (확인 필요) (초안: Claude)
- 관련 Issue: #14

## 1. 무엇을 알고 싶었나
app/vision/world_state.py 가 실제 위 카메라 사진에서 조각 위치 · 각도 · 칸을 맞게 뽑는지.
통과 기준: (확인 필요)

## 2. 결과
| 조건 | 시도 | valid | 사진 한 장 평균 시간 | 기준 |
|---|---|---|---|---|
| (확인 필요) | 처리 0회 (서로 다른 사진 0장) | valid 0회 | (확인 필요) | (확인 필요) |

- 못 돌린 이유: devices.yaml 의 cameras.top 이 none 이거나 usb@위치 라 번호를 모름 → --source hp60c:0
- 정답과 비교: 안 함 (--truth 없이 실행). 위치 · 각도 오차는 (확인 필요)
- 겹침 그림: (확인 필요)
- 사진·영상: (확인 필요)

## 3. 잘 안 된 것과 원인
- bridge 0번으로 돌린 실행은 위치 오차 중간값 199.4 mm 로 크게 틀렸다. 두 카메라가 모두 `C:\hp60c\bridge\hp60c_ports.txt` 에 없는 포트에 꽂혀 있어 bridge 가 꽂은 순서로 번호를 붙였고, 0번이 위 카메라가 아니었던 것으로 보인다 (1번은 맞음. 0번이 어느 카메라인지는 화면으로 확인하지 않음).
- 정답에 없는 soma_b_0 (x 666.1, y 251.7) 를 찾았다. 그 자리에 실제로 B 조각이 있었다 (정답지에 안 적은 것, 사람이 확인). 잘못 찾은 것은 아니다.
- 겹침 그림 저장이 `OSError: imwrite 실패` 로 안 됐다. 한글이 든 경로 때문으로 보이나 (확인 필요).
- 첫 1번 카메라 실행에서 soma_l_0 의 y 오차 −5.5 mm 가 가장 컸다. 조각을 내 쪽으로 약 5 mm 어긋나게 놓은 것으로 보여 다시 놓고 찍었더니 −4.6 mm (위치 오차 4.8 mm) 였다.

## 4. 다음 할 일
- (한 일) `hp60c_ports.txt` 의 0번을 위 카메라 포트(`USB(3)#USB(4)#USB(1)`)로 고치고 bridge 를 다시 켠 뒤 hp60c:0 으로 다시 찍음: 위치 오차 중간값 3.0 mm · 최대 5.0 mm, 칸 4/4 (B 조각은 치움). 앱(hub)은 위 카메라를 0번으로 연다.
- 빈 매트 깊이(`--empty-depth`) 를 주고 다시 돌려 본다.

---

## 부록

### 환경
| 항목 | 값 |
|---|---|
| 장치 | (확인 필요) |
| OS | Windows-11-10.0.26300-SP0 |
| 주요 버전 | python 3.12.10, numpy 2.2.6 |
| 모델 | models/soma_seg/yolo26n-seg/best_openvino_model (추론 장치 CPU) |
| 하드웨어 상태 | (확인 필요) (조명 · 카메라 위치 · 조각 놓은 자리) |
| 위 카메라 보정 | 팀 값 · 2026-12-07 14:25 |

### 방법

```powershell
python spikes/check_world_state.py --camera --frames 3 --truth samples\world_truth_mine.yaml --record-draft
```

### 에러 원문과 자세한 숫자

```text
```

## 2026-12-07 추가 실행

| 조건 | 시도 | valid | 사진 한 장 평균 시간 | 기준 |
|---|---|---|---|---|
| 위 카메라 hp60c:0 | 처리 0회 (서로 다른 사진 0장) | valid 0회 | (확인 필요) | (확인 필요) |

- 못 돌린 이유: 카메라 hp60c:0 열기 실패: 0번 카메라 프레임이 없습니다. C:\hp60c\bridge\hp60c_bridge.exe 를 먼저 켜고, bridge 창에 cam0 이 열렸는지 확인하세요 (spikes/hp60c/README.md)
- 정답과 비교: 안 함 (--truth 없이 실행). 위치 · 각도 오차는 (확인 필요)
- 겹침 그림: (확인 필요)
- 사진·영상: (확인 필요)

#### 방법

```powershell
python spikes/check_world_state.py --camera --source hp60c:0 --frames 3 --truth samples\world_truth_mine.yaml --record-draft
```

#### 자세한 숫자

```text
```

## 2026-12-07 추가 실행

| 조건 | 시도 | valid | 사진 한 장 평균 시간 | 기준 |
|---|---|---|---|---|
| 위 카메라 hp60c:0 | 처리 3회 (서로 다른 사진 3장) | valid 3회 | 3.34초 | (확인 필요) |

- 마지막 사진: 조각 4개, valid=True
- 정답과 비교 (조각 4개 중 3개 찾음): 위치 오차 중간값 199.4 mm · 최대 228.4 mm, 각도 오차 중간값 131.2° · 최대 178.5°, 칸 일치 1/3
- 입력 주의: 깊이는 있지만 --empty-depth(빈 매트 깊이)가 없어 높이로 자세를 고르지 않았다
- 겹침 그림: (확인 필요)
- 사진·영상: (확인 필요)

#### 방법

```powershell
python spikes/check_world_state.py --camera --source hp60c:0 --frames 3 --truth samples\world_truth_mine.yaml --record-draft
```

#### 자세한 숫자

```text
id        cls     conf  x_mm   y_mm   z_mm  yaw_deg  slot
soma_z_0  soma_z  0.95  324.9  206.2  12.5  -39.0    -   
soma_t_0  soma_t  0.94  245.2  128.8  37.5  178.5    -   
soma_b_0  soma_b  0.85  254.2  505.9  25.0  -111.0   -   
soma_v_0  soma_v  0.83  173.1  145.1  12.5  모름       -   

y= 365  S1=비어 있음 | S2=비어 있음 | S4=비어 있음 | S5=비어 있음
y= 295  S3=비어 있음 | S6=비어 있음 | S7=비어 있음
y= 130  H1=비어 있음 | H2=비어 있음

처리 1/3: 조각 4개, valid=True
처리 2/3: 조각 4개, valid=True
처리 3/3: 조각 4개, valid=True

id        찾음    dx_mm  dy_mm   위치오차_mm  각도오차_deg  칸(정답→결과)
soma_t_0  예     110.2  -166.2  199.4    178.5     S3→- 다름 
soma_l_0  못 찾음  -      -       -        -         -       
soma_v_0  예     -61.9  -219.9  228.4    모름        S2→- 다름 
soma_z_0  예     24.9   6.2     25.7     84.0      -→- 일치  
위치 오차: 중간값 199.4 mm · 최대 228.4 mm / 각도 오차: 중간값 131.2° · 최대 178.5° / 칸 일치 1/3 / 찾음 3/4
정답에 있는데 못 찾은 조각: soma_l_0
정답에 없는데 찾은 조각: soma_b_0
각도를 모른다고 한 조각: soma_v_0
```

## 2026-12-07 추가 실행

| 조건 | 시도 | valid | 사진 한 장 평균 시간 | 기준 |
|---|---|---|---|---|
| 위 카메라 hp60c:1 | 처리 3회 (서로 다른 사진 3장) | valid 3회 | 4.51초 | (확인 필요) |

- 마지막 사진: 조각 5개, valid=True
- 정답과 비교 (조각 4개 중 4개 찾음): 위치 오차 중간값 2.7 mm · 최대 5.6 mm, 각도 오차 중간값 1.5° · 최대 2.0°, 칸 일치 4/4
- 입력 주의: 깊이는 있지만 --empty-depth(빈 매트 깊이)가 없어 높이로 자세를 고르지 않았다
- 겹침 그림: (확인 필요)
- 사진·영상: (확인 필요)

#### 방법

```powershell
python spikes/check_world_state.py --camera --source hp60c:1 --frames 3 --truth samples\world_truth_mine.yaml --record-draft
```

#### 자세한 숫자

```text
id        cls     conf  x_mm   y_mm   z_mm  yaw_deg  slot
soma_b_0  soma_b  0.95  666.1  251.7  25.0  166.5    -   
soma_z_0  soma_z  0.95  300.2  199.9  12.5  46.5     -   
soma_t_0  soma_t  0.92  134.7  292.6  12.5  1.0      S3  
soma_l_0  soma_l  0.91  136.1  359.5  12.5  1.5      S1  
soma_v_0  soma_v  0.84  233.8  362.1  12.5  88.0     S2  

y= 365  S1=soma_l_0 | S2=soma_v_0 | S4=비어 있음 | S5=비어 있음
y= 295  S3=soma_t_0 | S6=비어 있음 | S7=비어 있음
y= 130  H1=비어 있음 | H2=비어 있음

처리 1/3: 조각 5개, valid=True
처리 2/3: 조각 5개, valid=True
처리 3/3: 조각 5개, valid=True

id        찾음  dx_mm  dy_mm  위치오차_mm  각도오차_deg  칸(정답→결과)
soma_t_0  예   -0.3   -2.4   2.4      1.0       S3→S3 일치
soma_l_0  예   1.1    -5.5   5.6      1.5       S1→S1 일치
soma_v_0  예   -1.2   -2.9   3.1      2.0       S2→S2 일치
soma_z_0  예   0.2    -0.1   0.2      1.5       -→- 일치  
위치 오차: 중간값 2.7 mm · 최대 5.6 mm / 각도 오차: 중간값 1.5° · 최대 2.0° / 칸 일치 4/4 / 찾음 4/4
정답에 없는데 찾은 조각: soma_b_0
```

## 2026-12-07 추가 실행

| 조건 | 시도 | valid | 사진 한 장 평균 시간 | 기준 |
|---|---|---|---|---|
| 위 카메라 hp60c:1 | 처리 3회 (서로 다른 사진 3장) | valid 3회 | 4.53초 | (확인 필요) |

- 마지막 사진: 조각 5개, valid=True
- 정답과 비교 (조각 4개 중 4개 찾음): 위치 오차 중간값 3.0 mm · 최대 4.8 mm, 각도 오차 중간값 0.5° · 최대 2.0°, 칸 일치 4/4
- 입력 주의: 깊이는 있지만 --empty-depth(빈 매트 깊이)가 없어 높이로 자세를 고르지 않았다
- 겹침 그림: (확인 필요)
- 사진·영상: (확인 필요)

#### 방법

```powershell
python spikes/check_world_state.py --camera --source hp60c:1 --frames 3 --truth samples\world_truth_mine.yaml --record-draft
```

#### 자세한 숫자

```text
id        cls     conf  x_mm   y_mm   z_mm  yaw_deg  slot
soma_z_0  soma_z  0.95  300.2  199.3  12.5  45.5     -   
soma_b_0  soma_b  0.94  666.0  251.9  25.0  166.0    -   
soma_t_0  soma_t  0.91  134.0  292.3  12.5  -0.5     S3  
soma_l_0  soma_l  0.90  136.4  360.4  12.5  0.5      S1  
soma_v_0  soma_v  0.82  233.8  362.1  12.5  88.0     S2  

y= 365  S1=soma_l_0 | S2=soma_v_0 | S4=비어 있음 | S5=비어 있음
y= 295  S3=soma_t_0 | S6=비어 있음 | S7=비어 있음
y= 130  H1=비어 있음 | H2=비어 있음

처리 1/3: 조각 5개, valid=True
처리 2/3: 조각 5개, valid=True
처리 3/3: 조각 5개, valid=True

id        찾음  dx_mm  dy_mm  위치오차_mm  각도오차_deg  칸(정답→결과)
soma_t_0  예   -1.0   -2.7   2.9      0.5       S3→S3 일치
soma_l_0  예   1.4    -4.6   4.8      0.5       S1→S1 일치
soma_v_0  예   -1.2   -2.9   3.1      2.0       S2→S2 일치
soma_z_0  예   0.2    -0.7   0.7      0.5       -→- 일치  
위치 오차: 중간값 3.0 mm · 최대 4.8 mm / 각도 오차: 중간값 0.5° · 최대 2.0° / 칸 일치 4/4 / 찾음 4/4
정답에 없는데 찾은 조각: soma_b_0
```

## 2026-12-07 추가 실행

| 조건 | 시도 | valid | 사진 한 장 평균 시간 | 기준 |
|---|---|---|---|---|
| 위 카메라 hp60c:0 | 처리 3회 (서로 다른 사진 3장) | valid 3회 | 3.75초 | (확인 필요) |

- 마지막 사진: 조각 4개, valid=True
- 정답과 비교 (조각 4개 중 4개 찾음): 위치 오차 중간값 3.0 mm · 최대 5.0 mm, 각도 오차 중간값 1.2° · 최대 3.5°, 칸 일치 4/4
- 입력 주의: 깊이는 있지만 --empty-depth(빈 매트 깊이)가 없어 높이로 자세를 고르지 않았다
- 겹침 그림: (확인 필요)
- 사진·영상: (확인 필요)

#### 방법

```powershell
python spikes/check_world_state.py --camera --source hp60c:0 --frames 3 --truth samples\world_truth_mine.yaml --record-draft
```

#### 자세한 숫자

```text
id        cls     conf  x_mm   y_mm   z_mm  yaw_deg  slot
soma_z_0  soma_z  0.95  300.1  199.3  12.5  48.5     -   
soma_t_0  soma_t  0.92  134.6  292.2  12.5  0.0      S3  
soma_l_0  soma_l  0.91  136.4  360.2  12.5  0.5      S1  
soma_v_0  soma_v  0.80  233.8  362.1  12.5  88.0     S2  

y= 365  S1=soma_l_0 | S2=soma_v_0 | S4=비어 있음 | S5=비어 있음
y= 295  S3=soma_t_0 | S6=비어 있음 | S7=비어 있음
y= 130  H1=비어 있음 | H2=비어 있음

처리 1/3: 조각 4개, valid=True
처리 2/3: 조각 4개, valid=True
처리 3/3: 조각 4개, valid=True

id        찾음  dx_mm  dy_mm  위치오차_mm  각도오차_deg  칸(정답→결과)
soma_t_0  예   -0.4   -2.8   2.8      0.0       S3→S3 일치
soma_l_0  예   1.4    -4.8   5.0      0.5       S1→S1 일치
soma_v_0  예   -1.2   -2.9   3.1      2.0       S2→S2 일치
soma_z_0  예   0.1    -0.7   0.7      3.5       -→- 일치  
위치 오차: 중간값 3.0 mm · 최대 5.0 mm / 각도 오차: 중간값 1.2° · 최대 3.5° / 칸 일치 4/4 / 찾음 4/4
```
