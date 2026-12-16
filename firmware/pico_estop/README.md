# Pico 비상 정지 브리지 (#13 · US-08)

노트북과 로봇팔 서보 기판 사이에 Pico 2 W를 넣는다. 평소에는 서보 명령을 그대로 넘기고, 위험 신호가 오면 **노트북과 상관없이** Pico가 직접 두 팔을 그 자리에 세운다.

```
노트북 (LeRobot · 한방) ──USB(가상 COM 3개)──▶ Pico 2 W ──UART 1Mbps──▶ 서보 기판 (점퍼 A) ──▶ 모터 6개
                                                  ▲   ▲
                     비상 정지 버튼(NC) · 위험 신호 ┘   └ 풀기 버튼 (사람만)
```

## 동작

| 상황 | Pico가 하는 일 |
|---|---|
| 평소 (RUN) | 노트북 ↔ 서보 패킷을 그대로 넘김. 기판 LED 켜짐 |
| 정지 원인 발생 | ① 그 순간부터 노트북의 **쓰기 명령을 막음** (읽기는 넘김 — 화면은 계속 관절값을 봄) ② Pico가 모터 6개 현재 위치를 읽어 **목표로 다시 씀** → 그 자리에 서고 힘 유지, 집게도 쥔 채 ③ LED 깜빡임 |
| 풀기 | 사람이 **풀기 버튼**을 누를 때만. 비상 정지 버튼이 돌아와 있고(0.2초 이상), 위험 신호 · heartbeat 끊김이 없어야 함. 노트북은 풀 수 없음 |

정지 원인: 비상 정지 버튼(`BUTTON`) · 위험 신호(`DANGER`) · 노트북 STOP 명령(`HOST`) · heartbeat 끊김(`HEARTBEAT`) · Pico가 멈춰 워치독으로 다시 켜짐(`WATCHDOG`).

정지 중 노트북의 쓰기 명령은 응답 없이 버려진다 → LeRobot은 "쓰기 실패"로 안다 (성공한 척하지 않음).

## 배선

좌우 대칭 배치: **왼쪽 줄 = 팔로워 1 + 비상 정지, 오른쪽 줄 = 팔로워 2 + 풀기 버튼.** 두 버튼은 맨 아래에서 마주 본다 (18·19 ↔ 23·22).

```
 (USB 가 위)        왼쪽 줄                              오른쪽 줄
 핀 1   GP0  ── 팔로워1 TXD                                VBUS  핀 40
 핀 2   GP1  ── 팔로워1 RXD                                VSYS  핀 39
 핀 3   GND  ── 팔로워1 GND                                 …
  …                                          팔로워2 GND ── GND   핀 28
                                             팔로워2 RXD ── GP21  핀 27
                                             팔로워2 TXD ── GP20  핀 26
                                                 (비움)    GP18  핀 24  ← 시험 펄스 (실험 때만)
 핀 18  GND  ── 비상 정지 NC                    풀기 NO ── GND   핀 23
 핀 19  GP14 ── 비상 정지 NC                    풀기 NO ── GP17  핀 22
 핀 20  GP15    (비움)                            (비움)    GP16  핀 21  ← 위험 신호 입력 (비움)
```

| Pico 2 W 핀 | 물리 핀 | 연결 | 메모 |
|---|---|---|---|
| GP0 (UART0 TX) | 1 | 팔로워 1 기판 UART **TXD** | 기판 헤더 이름이 MCU 기준이라 **TX-TX, RX-RX** (회로도 확인) |
| GP1 (UART0 RX) | 2 | 팔로워 1 기판 UART **RXD** | |
| GND | 3 | 팔로워 1 기판 UART **GND** | |
| GP20 (UART1 TX) / GP21 (UART1 RX) | 26 / 27 | 팔로워 2 기판 UART TXD / RXD | GND 는 핀 28 |
| GP14 | 19 | 비상 정지 버튼 **NC (11 · 12번 단자)** 한쪽 | 내부 풀업. 닫힘 = 평소(0), 열림(눌림 · 선 빠짐) = 정지(1). 23 · 24번은 NO (안 씀) |
| GND | 18 | 비상 정지 NC 다른 쪽 | |
| GP17 | 22 | 풀기 버튼 **NO** 한쪽 | 내부 풀업. **누르는 순간(1→0)** 에만 풀기 시도 — 눌린 채 붙어 버려도 저절로 안 풀림. NC 는 안 씀 |
| GND | 23 | 풀기 버튼 NO 다른 쪽 | |
| GP16 | 21 | 위험 신호 입력 — 비워 둠 | 풀업이라 비우면 "위험 없음". GND 에 닿으면 정지. 라이다는 이번 프로젝트에서 제외 |
| GP18 | 24 | 시험 펄스 출력 (실험 때만 GP16 에 점퍼) | 첫 `PULSE` 전에는 입력(풀업) — 평소엔 아무 일 안 함 |

- 버튼 접점에는 극성이 없다: 같은 쌍(NC 둘 · NO 둘)이면 어느 단자를 GPIO 쪽에 물려도 된다. 비상 정지는 **NC**, 풀기는 **NO**.
- **펌웨어를 먼저 올리고 배선한다**: 옛 펌웨어는 GP17 을 시험 펄스 출력(평소 3.3V)으로 쓴다. 그 펌웨어인 채로 풀기 버튼을 누르면 출력이 GND 에 닿는다.

- 서보 기판(Waveshare Bus Servo Adapter (A)) 점퍼를 **A (UART–SERVO)** 로 옮긴다. B 로 두면 기판 USB(CH343)가 버스를 쓰고 Pico 신호는 모터에 안 간다. 점퍼 A 인 동안 노트북은 기판 USB 로 팔을 못 쓴다 → Pico 포트로.
- **기판 UART 는 3.3V 논리 (12/03 회로도로 확인)**: 신호 칩 SN74LVC1G125 · SN74LVC1G126 이 AMS1117-3.3 의 3V3 으로 동작하고, TX · RX · 서보 DATA 풀업도 모두 3V3 → Pico 에 바로 연결해도 된다. 보내는 동안 받는 쪽 칩이 꺼져 자기 신호가 거의 되돌아오지 않는다.
- 연결 순서: 기판 12V 를 끈 채 점퍼 · 선을 연결하고 **마지막에 12V** 를 켠다. Pico USB 는 꽂아 둬도 된다.
- 기판 전원: 12V 2A 어댑터 (가운데 +), 기판 DC 잭에.
- Pico 2 W 의 GP23 · 24 · 25 · 29 는 무선 칩이 쓴다 (안 씀). 기판 LED 도 무선 칩에 붙어 있다.

### 브레드보드 예 (12/03 박휘성 배치: USB 가 아래, Pico 핀이 c · h 열 11~30행)

USB 를 아래로 꽂으면 핀 번호가 거꾸로 — h 열(오른쪽): 30행 = 핀 1(GP0) … 11행 = 핀 20. c 열(왼쪽): 11행 = 핀 21 … 30행 = 핀 40. 즉 핀 1~20 은 `31 − 핀` 행, 핀 21~40 은 `핀 − 10` 행.

| 구멍 | 연결 |
|---|---|
| i30 · i29 · i28 | 핀 1 · 2 · 3 = GP0 · GP1 · GND → 팔로워 1 기판 TXD · RXD · GND |
| j13 (핀 18 GND) | → 오른쪽 − 레일 |
| i12 (핀 19 GP14) | ← 단자대 → 비상 정지 NC (11번) |
| − 레일 | ← 단자대 → 비상 정지 NC (12번) |
| b16 · b17 · b18 | 핀 26 · 27 · 28 = GP20 · GP21 · GND → 팔로워 2 기판 TXD · RXD · GND |
| b12 · b13 | 핀 22 · 23 = GP17 · GND → 풀기 버튼 NO 두 단자 |
| (i11 핀 20 · b11 핀 21 · b14 핀 24) | 비움 (실험 때만 b14 ↔ b11 점퍼 = 시험 펄스 → 위험 신호) |

### 서보에 쓰면 안 되는 값

Pico 펌웨어는 목표 위치(42번지)만 쓰고 토크는 쓰지 않는다. 다른 도구를 만들 때도 지킨다.
- `Torque_Enable = 0`: 힘이 빠져 팔이 떨어진다.
- `Torque_Enable = 128`: STS 계열에서 **현재 위치를 중앙값으로 다시 보정** → 캘리브레이션이 망가진다.
- `Goal_Speed = 0`: "정지"가 아니라 최대 속도일 수 있다.

## USB 포트 3개

| 포트 | 이름 | 쓰는 곳 |
|---|---|---|
| 0 | `Thursday follower_1 bus` | 팔로워 1 (LeRobot 이 이 COM 을 연다) |
| 1 | `Thursday follower_2 bus` | 팔로워 2 |
| 2 | `Thursday estop control` | 상태 · 명령 (아래) |

- 팔 포트는 노트북 DTR 을 보지 않고 서보 응답을 보낸다. LeRobot 0.7 (rustypot) 은 포트를 열 때 DTR 을 켜지 않기 때문.
  송신 버퍼가 차면 기다리지 않고 버린다 (정지 중에도 세우기가 늦어지지 않게, `STATUS` 의 `usb_dropped`).
  노트북 요청이 0.5초 넘게 없다가 오면 남아 있던 옛 응답을 지우고 넘긴다 (`src/usb_fwd.h`).
- 제어 포트는 노트북이 포트를 열었을 때(DTR)만 보낸다.

제어 포트 명령 (한 줄씩, 줄바꿈으로 끝):

| 보냄 | 뜻 |
|---|---|
| `HB` | heartbeat (살아 있음) |
| `HBTIMEOUT 500` | heartbeat 가 500ms 넘게 없으면 정지 (0 = 끔, 처음 `HB` 를 받은 뒤부터 검사) |
| `STOP 이유` | 노트북이 정지를 건다 (풀기는 못 함) |
| `STATUS` | 상태 · 팔별 숫자 · 루프 한 바퀴 최대 시간 (`LOOP max_us`) |
| `PINS` | 배선 확인: 핀 상태 (0 = GND 에 닿음, 1 = 열림) |
| `BOOTSEL` | 펌웨어 다시 올리기용 BOOTSEL 모드로 (정지 상태에서만). 뒤이어 `picotool load -x pico_estop.uf2` |

Pico가 보내는 줄: `STATE RUN` · `STATE STOP reasons=BUTTON since_ms=… ready=0` · `HOLD arm=follower_1 ok=6/6 us=1234` (원인 → 정지 명령 전송 끝까지 µs) · `RELEASE_BLOCKED BUTTON`.

정지 3가지 상태는 `STATE` 줄로 구분합니다. Pico는 `ready` 값이 바뀌는 순간 `STATE STOP` 줄을 다시 보냅니다.

| 상태 | Pico가 보내는 줄 | `pico_link` `LinkState.phase` |
|---|---|---|
| 비상 정지 눌림(또는 다른 원인이 남아 있음) | `STATE STOP … ready=0` | `pressed` |
| 원인이 모두 사라졌고 풀기(재시작) 버튼을 기다림 | `STATE STOP … ready=1` | `waiting_restart` |
| 풀림 | `STATE RUN` | `run` |

`ready=1`은 "지금 풀기 버튼을 누르면 풀린다"는 뜻입니다. 펌웨어가 실제로 풀 때 쓰는 조건과 같습니다. 그래서 버튼을 돌린 뒤 200ms(흔들림 거르기)가 지나야 1이 됩니다. 노트북 STOP이나 워치독처럼 버튼이 아닌 원인으로 섰으면 처음부터 1입니다. `ready`가 없는 옛 펌웨어에서는 `phase`가 PINS의 버튼 값으로 대신 판단합니다(최대 0.5초 늦음).

### 정지 경로 비교 실험용 명령 (#194)

| 보냄 | 뜻 |
|---|---|
| `BENCH` | 지금 실험 설정 보기 → `BENCH observe=0 read=SEQ hold=A order=PAR` |
| `BENCH OBSERVE 0\|1` | 1 = 관찰자 모드: 위험 신호(GP16)는 **세우지 않고** `DANGER t0=…` 줄만 보냄 (노트북이 세움). 비상 정지 버튼 · heartbeat · 워치독은 그대로 Pico 가 세운다 |
| `BENCH READ SEQ\|SYNC` | Pico 가 세울 때 위치 읽기: 하나씩 READ ×6 / SYNC_READ 한 번 |
| `BENCH HOLD A\|C` | A = 신호 뒤 읽어서 목표 = 현재 / C = 지나가던 읽기 답에서 저장해 둔 위치로 바로 (6개가 다 없으면 A 로) |
| `BENCH ORDER SEQ\|PAR` | 두 팔 정지 순서: SEQ = 팔 1 을 다 세운 뒤 팔 2 / PAR = 두 팔 함께 (한쪽 기판이 답하지 않아도 다른 팔은 기다리지 않음) |
| `BENCH DEFAULT` | 평소 동작으로 (관찰자 끔 · SEQ · A · PAR). 켤 때마다 이 값 |
| `TIME` | 시계 맞추기 → `TIME us=…` (Pico 시계) |
| `PULSE 50` | GP18(핀 24) 을 50ms 동안 0 으로 (1~1000). **GP18 ↔ GP16 점퍼**면 위험 신호를 명령으로 낼 수 있음 |
| `RELEASE` | **실험용 펌웨어(`pico_estop_bench.uf2`)에서만.** 정지 원인이 위험 신호 · 노트북 STOP 뿐이고 원인이 사라졌으면 풂 → `OK RELEASE bench`. 비상 정지 버튼 · heartbeat · 워치독으로 선 경우는 `ERR RELEASE BUTTON` 처럼 거부 (실물 버튼으로만). 평소 펌웨어는 언제나 거부 |

설정 바꾸기(`BENCH …`)는 **정지 상태에서만** 받는다 (팔이 서 있을 때 바꾸고 풀기 버튼으로 시작).
실험 줄 (시작 = 핀 인터럽트, 끝 = 정지 명령이 서보 선으로 다 나간 때, 둘 다 Pico 시계):

- Pico 가 세움: `TRACE src=BUTTON path=pico arm=… read=SEQ|SYNC|CACHE hold=A|C order=SEQ|PAR t0 t1 dt_us idle_us read_us write_us ok age_us` (팔마다 한 줄. idle_us = 원인 → 버스 빔, order=SEQ 면 팔 2 에 팔 1 시간이 들어감)
- 노트북이 세움 (관찰자): `DANGER t0=…` → 노트북의 목표 위치 쓰기가 나가면 `TRACE src=DANGER path=laptop arm=… t0 t1 dt_us` (2초 안에 없으면 `… timeout`)

## 실제 기기 시험

| 날짜 | 확인한 것 | 기록 |
|---|---|---|
| 12/02 | USB 3포트, 루프 최대 37.6ms, 정지 중 읽기 통과 · 쓰기 차단, `RELEASE` 거부, `STOP` · heartbeat 끊김 정지 | 아래 "알아 둘 것" |
| 12/03 | 비상 정지 버튼: 누르면 즉시 정지 · 눌린 동안 풀기 거부 · 돌려 올린 뒤 풀기 버튼으로만 풀림 | `docs/records/experiments/2026-12-03_13_pico-estop.md` |
| 12/03 | 서보 기판 연결 (실제 팔 = devices.yaml 팔로워 2, Pico UART0 자리): 위치 읽기 6/6 · 왕복 16ms (직접 연결도 16ms), 움직이는 팔에 버튼 → **1.5ms** 안에 정지 명령, 최대 밀림 1.0° / 2.3° / 5.2° (속도 약 200 / 500 / 800), 정지 중 계속 보낸 쓰기 **2,556개 모두 막음**, 비교: Pico 없이 노트북 소프트웨어 정지 약 105ms · 2.9° / 7.9° / 12.1° | 같은 기록 (그래프 3장) |

## 노트북 도구 (`tools/`)

pyserial 이 있는 Python 으로 저장소 맨 위에서 실행한다. **팔을 움직이는 버튼은 사람이 누른다.**

| 파일 | 하는 일 |
|---|---|
| `estop_panel.py` | 비상 정지 패널 (tkinter): 상태 · 원인 · 입력 핀 · heartbeat · 노트북 정지 · 팔 자리별 넘긴 패킷 / 막은 쓰기 / 정지 시간 · 기록. 아래 "움직임 시험" 카드 포함 |
| `motion_test.py` | 움직임 시험 작업 스레드 (패널이 씀) |
| `pico_link.py` | Pico 포트를 USB 인터페이스 번호로 찾기, 제어 줄 해석, heartbeat, 정지 시각 |
| `read_positions.py` | Pico 를 거쳐 모터 1~6 위치만 읽기 (쓰기 없음): `python firmware/pico_estop/tools/read_positions.py COM11` |
| `plot_brake.py` | 위치 기록 CSV 로 Pico 정지 vs 노트북 정지 비교 그래프 (명령은 시험 기록에) |
| `stop_bench.py` | 정지 경로 비교 실험 (#194): 시계 맞추기 · 읽기 시간(READ×6 vs SYNC_READ, 쓰기 없음) · 항목 1~3 × 읽기 × 정지 방식 시행. 결과 `~/Thursday_logs/stop_bench/*.csv` |
| `helmet.ico` | 패널 · exe 아이콘 |

```powershell
python firmware/pico_estop/tools/estop_panel.py   # Pico 제어 포트는 알아서 찾음
```

**움직임 시험** (패널 아래 카드, 시험 기록의 숫자를 잰 방법)
1. 토크 끈 채로 팔을 손으로 옮겨 **자세 1 · 자세 2 저장** (`~/Thursday_logs/estop_poses.json` 에 남음)
2. 팔을 받치고 **토크 켜기** (목표 = 지금 위치로 먼저 써서 튀지 않음) → 속도(50~800, 기본 200) → **왕복 시작**
3. 움직이는 중 비상 정지 버튼 → 기록 창에 `제동: 최대 … 밀림 (…ms) → … 자리에서 섬`, 위치 기록은 `~/Thursday_logs/estop_trace/*.csv`
4. 풀어도 저절로 다시 움직이지 않음 (왕복 시작을 다시 눌러야 함). 끝낼 때 멈춤 → 팔 받치고 토크 끄기

| 옵션 | 무엇 |
|---|---|
| 정지 중에도 계속 보내기 | 원격조작처럼 20ms 마다 쓰기를 계속 보냄 → Pico 가 막은 쓰기 수 · 정지 중 움직인 폭. 목표는 두 자세 사이 값만, 풀리면 지금 위치에 세우고 끝냄 |
| 서보 경로: 직접 | 비교 시험: Pico 를 빼고 기판 점퍼 B · USB-C 로 바로 연결, [노트북에서 정지] 를 누르면 이 프로그램이 위치를 읽어 세움. 기판은 `config/devices.yaml` 팔로워 시리얼로 찾음. **막아 줄 Pico 가 없으니 12V 가까이에서**, 계속 보내기는 꺼짐 |

쓰는 서보 값은 목표 위치 · 속도와 토크 0/1 뿐이다 (속도 0 · 토크 128 은 쓸 수 없게 막음).

**정지 경로 비교 실험** (`stop_bench.py`, #194). 팔마다 자세 두 개가 필요하다 (팔 1 자리는 패널에서 가르친 것과 같음).

```powershell
python firmware/pico_estop/tools/stop_bench.py sync                # 시계 차이 · 가장 짧은 왕복
python firmware/pico_estop/tools/stop_bench.py read-timing --arm 2 --n 100 # 읽기만 (토크 꺼진 팔로 해도 됨)
python firmware/pico_estop/tools/stop_bench.py teach --arm 2 --slot 1     # 지금 위치를 자세 1 로 (읽기만)
# 아래는 서보에 쓰거나 팔이 움직인다 — 사람이 실행. 항목 2 · 3 은 GP18 ↔ GP16 점퍼 필요
python firmware/pico_estop/tools/stop_bench.py torque --arm 2 off         # 손으로 옮기려고 토크 끄기 (팔 받치기)
python firmware/pico_estop/tools/stop_bench.py run --item 3 --read sync --hold a --order par --speed-pct 20 --trials 10
python firmware/pico_estop/tools/stop_bench.py run --item 3 --read seq --hold a --order seq --arms 2  # 팔 1 기판 뺀 시험
```

- 항목 1 (버튼) · 3 (위험 신호 → Pico): Pico 가 세우므로 시행마다 풀기 버튼을 눌러야 다음으로 간다.
- 항목 2 (위험 신호 → 노트북): 프로그램이 `DANGER` 줄을 받으면 이동을 멈추고 A = 읽어서 / C = 움직이며 읽어 두던 값으로 세운다.
- 팔은 실제 프로그램(`app/hw/robot.py` `move_joints`)과 같게 움직인다: 50ms 마다 위치 SYNC_READ → "지금 위치 ±10°" 로 자른 목표 SYNC_WRITE (S 곡선 걸음, `--speed-pct` 1~30). 화면처럼 30Hz 위치 읽기 + 1초마다 토크 읽기도 같이 한다 (`--ui-hz`, 0 = 끔). 우리 프로그램에는 원격조작이 없다.
- 서보 속도값(46번지)은 쓰지 않는다 (LeRobot 도 안 씀). 시작할 때 속도값 · 가속값을 읽어 CSV `goal_speed` · `acc` 에 남긴다. `motion_test` 로 쓴 속도값이 남아 있으면 12V 를 껐다 켠 뒤 시험한다.
- `--order` 는 항목 1 · 3 이면 Pico 펌웨어(`BENCH ORDER`), 항목 2 면 노트북(팔마다 스레드)의 정지 순서. 기본 `par`, 기본 팔 `--arms 1,2`.
- CSV 는 시행 × 팔마다 한 줄 (`arm`). 안 쓴 자리(기판을 뺀 쪽)의 Pico 기록은 `driven=0` 줄.

**exe 로 만들기** (Python 없는 PC 용, git 에는 안 올림): PyInstaller 로 한 파일. Git Bash 에서는 경로 변환을 꺼야 한다.

```sh
T='C:\...\Thursday\firmware\pico_estop\tools'
MSYS2_ARG_CONV_EXCL='*' python -m PyInstaller --noconfirm --onefile --windowed --name "비상정지패널" \
  --icon "$T\helmet.ico" --add-data "$T\helmet.ico;." --paths "$T" \
  --hidden-import pico_link --hidden-import motion_test --hidden-import serial.tools.list_ports "$T\estop_panel.py"
```

## 알아 둘 것 (12/02 실제 Pico 2 W 에서 확인)

- **기판 LED(무선 칩)는 처음 켤 때 약 0.5초 걸린다.** 워치독(0.2초)을 켠 뒤 처음 켜면 워치독이 Pico 를 계속 다시 켜서 USB 가 붙었다 끊긴다 → 워치독 전에 한 번 켜 둔다 (`main.c`).
- 비상 정지 버튼을 안 꽂으면 GP14 가 열린 것으로 보고 **켜자마자 정지 상태**다 (설계대로).
- 서보 기판 없이 켜면 정지 때 모터를 못 세움: `HOLD … ok=0/6` (팔 하나 약 18ms 시도).
- 이 노트북에서 COM 번호: 팔로워 1 = USB 인터페이스 `x.0`, 팔로워 2 = `x.2`, 제어 = `x.4` (COM 번호는 PC 마다 다름 → 인터페이스 번호로 찾는다).

## 빌드 · 올리기

1. VS Code 에서 이 폴더(`firmware/pico_estop`)를 열고, 왼쪽 Raspberry Pi Pico 아이콘 → **Import Project** (SDK 2.2.0 · 보드 pico2_w). 처음이면 SDK · 컴파일러를 받는다.
2. **Compile Project** → `build/pico_estop.uf2`
3. Pico 의 BOOTSEL 버튼을 누른 채 USB 를 꽂으면 드라이브가 뜬다 → `.uf2` 를 끌어다 놓기 (또는 **Run Project**).

**실험용 펌웨어 (원격 풀기, 12/09)** — 항목 3 처럼 시행마다 풀어야 하는 시험만. 끝나면 평소 펌웨어로 되돌린다.

```bash
cmake -S . -B build_bench -G Ninja -DBENCH_REMOTE_RELEASE=ON   # SDK 경로는 build/CMakeCache.txt 와 같게
cmake --build build_bench                                       # → build_bench/pico_estop_bench.uf2
```

어느 펌웨어인지는 `STATUS` 의 마지막 줄로 확인: `BUILD bench remote_release=1` / `BUILD normal remote_release=0`.
`stop_bench.py run … --auto-release` 가 시행마다 `RELEASE` 를 보낸다 (항목 1 버튼 정지는 거부 → 사람이 풀기 버튼).

## 테스트 (PC, 하드웨어 없이)

패킷 해석 · 정지 상태 판단 · 실험 설정 · 위치 저장 · 팔 세우기 진행(가짜 서보 버스, 기판 빠짐 포함)만 따로 빌드한다 (C 컴파일러 필요: gcc · clang).

```sh
cd firmware/pico_estop/test
cc -std=c11 -Wall -Wextra -I../src test_logic.c ../src/feetech.c ../src/estop_logic.c ../src/bench.c ../src/hold.c -o test_logic && ./test_logic
```

## 안전

- 실제 팔 시험은 사람이 한다 (AGENTS.md 4번). 처음엔 팔로워 1 하나, 원격조작 없이 관절 읽기부터.
- Pico 가 멈추면 워치독(0.2초)으로 다시 켜지고 **정지 상태로** 시작한다.
- 정지 명령도 실패하면 (`HOLD … ok=0/6`) 기판 전원을 끈다.
