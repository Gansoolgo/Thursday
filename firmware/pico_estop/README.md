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

| Pico 2 W 핀 | 연결 | 메모 |
|---|---|---|
| GP0 (UART0 TX) | 팔로워 1 기판 UART 핀 | Waveshare 문서는 "RX-RX, TX-TX". 안 되면 TX ↔ RX 를 바꿔 본다 |
| GP1 (UART0 RX) | 팔로워 1 기판 UART 핀 | |
| GP4 (UART1 TX) / GP5 (UART1 RX) | 팔로워 2 기판 UART 핀 | |
| GP14 | 비상 정지 버튼 **NC** 접점 → GND | 내부 풀업. 닫힘 = 평소, 열림(눌림 · 선 빠짐) = 정지 |
| GP15 | 풀기 택트 스위치 → GND | 내부 풀업 |
| GP16 | 위험 신호: 지금은 점퍼선으로 GND 에 대면 위험 | 나중에 라이다 판단 출력 (#13 1부) |
| GND | 기판 2개 GND · 버튼 GND | **기판 12V 는 Pico 에 잇지 않는다** |

- 서보 기판 점퍼를 **A (UART–SERVO)** 로 옮긴다. B 로 두면 Pico 신호가 모터에 안 간다.
- 기판 UART 신호가 3.3V 인지 **연결 전에 테스터로 확인** (Pico 는 3.3V, 5V 를 받으면 망가질 수 있음).
- 기판 전원: 12V 2A 어댑터 (가운데 +), 지금처럼 기판 DC 잭에.
- Pico 2 W 의 GP23 · 24 · 25 · 29 는 무선 칩이 쓴다 (안 씀). 기판 LED 도 무선 칩에 붙어 있다.

## USB 포트 3개

| 포트 | 이름 | 쓰는 곳 |
|---|---|---|
| 0 | `Thursday follower_1 bus` | 팔로워 1 (LeRobot 이 이 COM 을 연다) |
| 1 | `Thursday follower_2 bus` | 팔로워 2 |
| 2 | `Thursday estop control` | 상태 · 명령 (아래) |

제어 포트 명령 (한 줄씩, 줄바꿈으로 끝):

| 보냄 | 뜻 |
|---|---|
| `HB` | heartbeat (살아 있음) |
| `HBTIMEOUT 500` | heartbeat 가 500ms 넘게 없으면 정지 (0 = 끔, 처음 `HB` 를 받은 뒤부터 검사) |
| `STOP 이유` | 노트북이 정지를 건다 (풀기는 못 함) |
| `STATUS` | 상태 · 팔별 숫자 · 루프 한 바퀴 최대 시간 (`LOOP max_us`) |
| `PINS` | 배선 확인: 핀 상태 (0 = GND 에 닿음, 1 = 열림) |
| `BOOTSEL` | 펌웨어 다시 올리기용 BOOTSEL 모드로 (정지 상태에서만). 뒤이어 `picotool load -x pico_estop.uf2` |

Pico가 보내는 줄: `STATE RUN` · `STATE STOP reasons=BUTTON since_ms=…` · `HOLD arm=follower_1 ok=6/6 us=1234` (원인 → 정지 명령 전송 끝까지 µs) · `RELEASE_BLOCKED BUTTON`.

## 알아 둘 것 (12/02 실제 Pico 2 W 에서 확인)

- **기판 LED(무선 칩)는 처음 켤 때 약 0.5초 걸린다.** 워치독(0.2초)을 켠 뒤 처음 켜면 워치독이 Pico 를 계속 다시 켜서 USB 가 붙었다 끊긴다 → 워치독 전에 한 번 켜 둔다 (`main.c`).
- 비상 정지 버튼을 안 꽂으면 GP14 가 열린 것으로 보고 **켜자마자 정지 상태**다 (설계대로).
- 서보 기판 없이 켜면 정지 때 모터를 못 세움: `HOLD … ok=0/6` (팔 하나 약 18ms 시도).
- 이 노트북에서 COM 번호: 팔로워 1 = USB 인터페이스 `x.0`, 팔로워 2 = `x.2`, 제어 = `x.4` (COM 번호는 PC 마다 다름 → 인터페이스 번호로 찾는다).

## 빌드 · 올리기

1. VS Code 에서 이 폴더(`firmware/pico_estop`)를 열고, 왼쪽 Raspberry Pi Pico 아이콘 → **Import Project** (SDK 2.2.0 · 보드 pico2_w). 처음이면 SDK · 컴파일러를 받는다.
2. **Compile Project** → `build/pico_estop.uf2`
3. Pico 의 BOOTSEL 버튼을 누른 채 USB 를 꽂으면 드라이브가 뜬다 → `.uf2` 를 끌어다 놓기 (또는 **Run Project**).

## 테스트 (PC, 하드웨어 없이)

패킷 해석 · 정지 상태 판단만 따로 빌드한다 (C 컴파일러 필요: gcc · clang).

```sh
cd firmware/pico_estop/test
cc -std=c11 -Wall -Wextra -I../src test_logic.c ../src/feetech.c ../src/estop_logic.c -o test_logic && ./test_logic
```

## 안전

- 실제 팔 시험은 사람이 한다 (AGENTS.md 4번). 처음엔 팔로워 1 하나, 원격조작 없이 관절 읽기부터.
- Pico 가 멈추면 워치독(0.2초)으로 다시 켜지고 **정지 상태로** 시작한다.
- 정지 명령도 실패하면 (`HOLD … ok=0/6`) 기판 전원을 끈다.
