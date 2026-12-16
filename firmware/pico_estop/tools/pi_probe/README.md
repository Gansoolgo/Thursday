# 파이 5 정지 경로 측정 (B 실험, 12/09)

"파이 5가 Pico 자리를 맡으면, 부하가 걸려도 정지 명령이 제때 나가는가?"를 Pico 시계로 잰다.
포트폴리오의 "파이 5 탈락" 근거를 주장이 아니라 측정값으로 바꾸기 위한 실험이다.

| 파일 | 역할 | 어디서 |
|---|---|---|
| `pi_stop_probe.c` | GPIO 엣지 → 정지 명령. 실시간 설정 옵션 (`--prio` · `--cpu` · `--mlock`) | 파이 (C) |
| `ftpkt.c/h` | Feetech 패킷 (stop_bench.py 와 같은 바이트) | 파이 · PC |
| `test_ftpkt.c` | 패킷 시험 | PC |
| `pi_bench.py` | 조건 하나 실행: Pico 설정 · 펄스 · 부하 · 기록 | 파이 (Python) |

## 측정 원리

```
Pico GP18 (시험 펄스) ──┬── Pico GP16  → t0 (Pico 시계, 핀 인터럽트)
                        └── 파이 GPIO17 → 커널 인터럽트 (edge_ns)
                                        → pi_stop_probe 깨어남 (wake_ns)    ← 스케줄링 대기
                                        → USB 로 정지 명령 (written_ns)
                                        → Pico 가 서보 선으로 내보냄 → t1 (Pico 시계)
```

- 주 결과 = Pico `dt_us` (t1 − t0). 실험 2 항목 2 · 3 과 같은 기준.
- 나눔 = 파이 `wake_us` (커널 엣지 → 프로그램 깨어남 = 순수 스케줄링 대기), `write_us`.
- 정지 방식 C (미리 읽어 둔 위치). 팔은 움직이지 않는다 (목표 = 현재 위치).
- 기준값 = 같은 펄스로 Pico 가 직접 세우는 실험 2 항목 3.

## 배선 (12V 먼저 끄고)

지금 구성(Pico ↔ 서보 기판 2개, GP18 ↔ GP16 점퍼)에 선 2개만 더한다.

| 연결 | 핀 | 비고 |
|---|---|---|
| Pico GP18 (핀 24) → 파이 GPIO17 (핀 11) | 새로 | 둘 다 3.3V, 저항 없이 바로 |
| Pico GND → 파이 GND (핀 9) | 새로 | 공통 접지 필수 |
| 파이 USB → Pico USB | 노트북 자리에 파이 | Pico 전원도 파이에서 |

```
 파이 5 헤더 (위에서 본 모습, 왼쪽 위 = 핀 1)
  핀 1  3V3   ●● 핀 2  5V
  핀 3  GPIO2 ●● 핀 4  5V
  핀 5  GPIO3 ●● 핀 6  GND
  핀 7  GPIO4 ●● 핀 8  GPIO14
  핀 9  GND   ●● 핀 10 GPIO15     ← 핀 9 = Pico GND
  핀 11 GPIO17●● 핀 12 GPIO18     ← 핀 11 = Pico GP18
```

## 파이 준비 (한 번)

```bash
sudo apt install -y build-essential stress-ng rt-tests python3-serial
sudo usermod -aG gpio,dialout $USER          # 다시 로그인
cd firmware/pico_estop/tools/pi_probe
gcc -std=c11 -Wall -Wextra -Werror -o test_ftpkt test_ftpkt.c ftpkt.c && ./test_ftpkt
gcc -O2 -std=gnu11 -Wall -Wextra -Werror -o pi_stop_probe pi_stop_probe.c ftpkt.c
sudo setcap cap_sys_nice,cap_ipc_lock+ep ./pi_stop_probe   # sudo 없이 SCHED_FIFO · mlockall
gpioinfo | grep -i "GPIO17"                                 # 헤더 칩(pinctrl-rp1)에 있는지
```

설치 명령은 `docs/plan/setup-pi.md` 에 그대로 남긴다 (AGENTS.md 9번).

### 코어 분리 (조건 3~5)

`/boot/firmware/cmdline.txt` (한 줄짜리 파일) 끝에 덧붙이고 재부팅:

```
isolcpus=3 nohz_full=3 rcu_nocbs=3 irqaffinity=0-2
```

확인: `cat /proc/cmdline`, `cat /sys/devices/system/cpu/isolated` → `3`.

### PREEMPT_RT 커널 (조건 4 · 5) — 사용자 허락 후

SSH 로 된다 (UART 콘솔 불필요). 기본 커널은 그대로 두고 RT 커널을 **다른 파일 이름**으로 넣어 한 줄로 되돌릴 수 있게 한다.

1. 패키지가 있는지 먼저 확인: `apt search linux-image 2>/dev/null | grep -i rt` (확인 필요)
2. 없으면 직접 빌드: 리눅스 6.12 부터 PREEMPT_RT 가 본 커널에 들어 있어 설정만 켜면 된다.
   `raspberrypi/linux` 를 받아 `bcm2712_defconfig` → `CONFIG_PREEMPT_RT=y` → 빌드 (파이에서 1시간 안팎).
3. `/boot/firmware/kernel_2712_rt.img` 로 복사, `config.txt` 에 `kernel=kernel_2712_rt.img`, 재부팅.
4. 확인: `uname -v` 에 `PREEMPT_RT`, `cat /sys/kernel/realtime` → `1`.
5. 되돌리기: `config.txt` 의 그 줄을 지우고 재부팅. 부팅이 안 되면 SD 카드를 노트북에 꽂아
   `bootfs` 의 `config.txt` 에서 같은 줄을 지운다 (윈도우에서 바로 열림).

## 조건과 실행 (사람이 실행)

시작 전: 12V 켬, 두 팔 정지 자세, Pico 정지 상태에서 시작 → 도구가 안내하면 풀기 버튼.

| # | 커널 | 설정 | 부하 | 명령 |
|---|---|---|---|---|
| 1 | 기본 | 기본 | 없음 | `python3 pi_bench.py --tag c1_stock_idle` |
| 2 | 기본 | 기본 | stress-ng | `python3 pi_bench.py --tag c2_stock_stress --load stress` |
| 3 | 기본 | FIFO 80 + mlock + 코어 3 | stress-ng | `python3 pi_bench.py --tag c3_stock_tuned_stress --load stress --prio 80 --mlock --cpu 3` |
| 4 | RT | 같음 | stress-ng | `python3 pi_bench.py --tag c4_rt_tuned_stress --load stress --prio 80 --mlock --cpu 3` |
| 5 | RT | 같음 | 없음 | `python3 pi_bench.py --tag c5_rt_tuned_idle --prio 80 --mlock --cpu 3` |

- 조건마다 기본 1000회 (시행 간격 0.3~0.7초 → 약 10분). 결과: `~/Thursday_logs/pi_bench/날짜_tag.csv`.
- 줄마다 커널 · RT 여부 · isolcpus · 부하 명령 · 우선순위가 같이 기록된다.
- 비교 기준: 같은 날 실험 2 항목 3 (위험 신호 → Pico), 정지 방식 C.
- 참고값 (서보 없이): `sudo cyclictest -m -p 80 -a 3 -t 1 -i 1000 -D 5m -q` 를 조건 2 · 3 · 4 부하에서.

볼 숫자: 가운데값보다 **p99 · p99.9 · 최댓값** (안전 기능은 최악의 경우가 기준).

## 한계

- 파이 경로에도 USB(파이 → Pico)가 들어간다. 파이가 서보 기판을 직접 몰아도 기판 USB 를 거치므로
  실제 대안 구조와 같은 조건이다.
- 팔이 멈춘 상태에서 잰다 → 정지 명령이 나가기까지의 시간만. 밀림 각도는 실험 1 의 속도별 관계로 추정.
