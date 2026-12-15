# 라즈베리파이 5 설치 기록

파이에서 실행한 설치 명령을 그대로 남긴다 (AGENTS.md 9번). 접속은 `~/.ssh/config` 별칭으로만 하고, IP · 비밀번호 · 키는 여기에 쓰지 않는다.

## 실험 3: 파이 5 정지 경로 측정 (박휘성, 2026-12-09)

용도: `firmware/pico_estop/tools/pi_probe/` (파이 5 가 Pico 자리를 맡을 때의 정지 시간 측정).

| 항목 | 값 |
|---|---|
| 기기 | Raspberry Pi 5, 4코어 |
| OS | Raspberry Pi OS (Debian 13 trixie), 라즈베리 파이 이미저 v2.0.12 로 새로 설치 |
| 커널 | `6.18.65+rpt-rpi-2712` (#1 SMP PREEMPT, RT 아님) |
| 호스트 이름 · 사용자 | `picotest` (사용자 그룹에 gpio · dialout 포함) |
| GPIO | `gpiochip0` = `pinctrl-rp1` (헤더 핀) |

```bash
# 패키지
sudo apt-get update
sudo apt-get install -y stress-ng rt-tests ethtool
sudo apt-get install -y tmux   # Wi-Fi SSH 가 끊겨도 시험이 계속 돌게

# 측정 프로그램 (노트북에서 scp 로 ~/pico_tools 에 복사한 뒤)
cd ~/pico_tools/pi_probe
gcc -std=c11 -Wall -Wextra -Werror -o test_ftpkt test_ftpkt.c ftpkt.c && ./test_ftpkt
gcc -O2 -std=gnu11 -Wall -Wextra -Werror -o pi_stop_probe pi_stop_probe.c ftpkt.c
sudo setcap cap_sys_nice,cap_ipc_lock+ep ./pi_stop_probe   # SCHED_FIFO · mlockall 을 sudo 없이
```

확인 (12/09):

- `test_ftpkt`: 통과 (gcc 14.2.0)
- `getcap pi_stop_probe` → `cap_ipc_lock,cap_sys_nice=ep`
- `ethtool --show-eee eth0` → `EEE status: disabled`
- 설치 가능한 RT 커널: `linux-image-rpi-v8-rt` `1:6.18.65-1+rpt1` (아직 설치 안 함, 사용자 허락 후)

### 조건 3 준비: 코어 분리 + rpi-v8 커널 (사용자 결정 A, 12/09)

RT 커널은 `rpi-v8` 계열만 있어(`rpi-2712-rt` 없음) 조건 3 도 `rpi-v8` 로 맞춘다 (조건 3 → 4 차이 = RT 효과만).

```bash
sudo cp /boot/firmware/cmdline.txt /boot/firmware/cmdline.txt.bak_20261209
sudo cp /boot/firmware/config.txt  /boot/firmware/config.txt.bak_20261209
sudo sed -i '1 s/$/ isolcpus=3 nohz_full=3 rcu_nocbs=3 irqaffinity=0-2/' /boot/firmware/cmdline.txt
echo 'kernel=kernel8.img' | sudo tee -a /boot/firmware/config.txt   # 파일 끝 [all] 아래
sudo reboot
# 확인
uname -r                                   # 6.18.65+rpt-rpi-v8
cat /sys/devices/system/cpu/isolated       # 3
getconf PAGESIZE                           # 4096
```

확인 (12/09 재부팅 뒤): `6.18.65+rpt-rpi-v8`, isolated `3`, PAGESIZE `4096`, `/proc/irq/default_smp_affinity` `7` (코어 0~2), 코어 3 에는 코어별 커널 스레드(cpuhp · migration · ksoftirqd)만.
`nohz_full=3` 은 효과 없음: 이 커널은 `# CONFIG_NO_HZ_FULL is not set` (`/sys/devices/system/cpu/nohz_full` 없음).

### 조건 4 준비: RT 커널

```bash
sudo apt-get install -y linux-image-rpi-v8-rt
ls /boot/firmware/kernel*.img              # kernel8_rt.img (+ initramfs8_rt, auto_initramfs=1 이 짝을 찾음)
sudo sed -i 's/^kernel=kernel8.img$/kernel=kernel8_rt.img/' /boot/firmware/config.txt
grep -n '^kernel=' /boot/firmware/config.txt   # kernel=kernel8_rt.img
sudo reboot
uname -v                                   # PREEMPT_RT
# /sys/kernel/realtime 은 6.18 본 커널 RT 에는 없음 → uname -v 의 PREEMPT_RT 로 확인 (12/09)
```

### 조건 6 준비: rpi-v8 · 설정 없음 (12/10)

조건 2 → 3 에 커널(2712 → v8)과 실시간 설정이 같이 바뀌어, 같은 v8 커널에서 설정만 뺀 조건을 더한다. 코어 분리도 뺀다 (조건 2 와 같은 부하 분포).

```bash
sudo sed -i 's/ isolcpus=3 nohz_full=3 rcu_nocbs=3 irqaffinity=0-2//' /boot/firmware/cmdline.txt
sudo sed -i 's/^kernel=kernel8_rt.img$/kernel=kernel8.img/' /boot/firmware/config.txt
grep -n '^kernel=' /boot/firmware/config.txt   # kernel=kernel8.img
sudo reboot
# 확인
uname -rv                                  # 6.18.65+rpt-rpi-v8, PREEMPT_RT 없음
cat /sys/devices/system/cpu/isolated       # (빈 줄)
getconf PAGESIZE                           # 4096
```

확인 (12/10 재부팅 뒤): `6.18.65+rpt-rpi-v8 #1 SMP PREEMPT`, isolated 빈 줄, PAGESIZE `4096`.

되돌리기: 백업 두 파일을 원래 이름으로 복사하고 재부팅. 부팅이 안 되면 SD 카드를 노트북에 꽂아 `bootfs` 에서 같은 일을 한다.
