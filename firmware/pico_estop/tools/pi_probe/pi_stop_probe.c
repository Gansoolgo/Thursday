// 파이 5 정지 경로 측정 프로그램 (12/09, B 실험) — "파이 5 가 Pico 자리를 맡으면?"
//
// 파이 GPIO 핀의 하강 엣지(Pico GP18 시험 펄스)를 받으면, 미리 읽어 둔 현재 위치로 정지 명령
// (SYNC_WRITE 목표 위치 = 현재, 정지 방식 C)을 Pico 팔로워 포트로 보낸다. Pico 는 관찰자 모드
// (BENCH OBSERVE 1)로 펄스 시각 → 이 정지 명령이 서보 선으로 나간 시각을 자기 시계로 잰다.
//
// 파이 쪽에서도 시각을 남긴다 (모두 CLOCK_MONOTONIC):
//   edge_ns    = 커널이 엣지를 받은 시각 (GPIO 문자 장치 v2 이벤트 타임스탬프, 인터럽트 처리기에서 찍힘)
//   wake_ns    = 이 프로그램이 깨어난 시각  →  wake_us = 스케줄링 대기 (커널 인터럽트 → 사용자 코드)
//   written_ns = write() 가 돌아온 시각      →  write_us = USB 로 내보내는 시간
//
// 실시간 설정은 옵션으로 켠다: --prio (SCHED_FIFO) · --cpu (코어 고정) · --mlock (메모리 고정).
// 권한: 한 번만  sudo setcap cap_sys_nice,cap_ipc_lock+ep ./pi_stop_probe
//
// 쓰는 값: 목표 위치(42번지)만, 값 = 방금 읽은 현재 위치 → 팔은 움직이지 않는다.
// 토크 · 속도 · 보정 · ID 는 쓰지 않는다. 서보에 쓰는 프로그램이므로 사람이 실행한다 (AGENTS.md 4번).
//
// 빌드: gcc -O2 -std=gnu11 -Wall -Wextra -Werror -o pi_stop_probe pi_stop_probe.c ftpkt.c
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <getopt.h>
#include <linux/gpio.h>
#include <poll.h>
#include <sched.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

#include "ftpkt.h"

#define N_SERVO 6
#define MAX_TTY 2
#define READ_TIMEOUT_MS 50
#define READ_TRIES 3

static const uint8_t IDS[N_SERVO] = {1, 2, 3, 4, 5, 6};
static volatile sig_atomic_t g_quit;

typedef struct {
    const char *path;
    int fd;
    uint16_t pos[N_SERVO];
    uint8_t hold[64];
    size_t hold_len;
} arm_t;

static uint64_t now_ns(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec * 1000000000ull + (uint64_t)t.tv_nsec;
}

static void on_signal(int sig) {
    (void)sig;
    g_quit = 1;
}

static int write_all(int fd, const uint8_t *p, size_t n) {
    while (n) {
        ssize_t w = write(fd, p, n);
        if (w < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        p += w;
        n -= (size_t)w;
    }
    return 0;
}

static int open_tty(const char *path) {
    int fd = open(path, O_RDWR | O_NOCTTY | O_CLOEXEC);
    if (fd < 0) return -1;
    struct termios tio;
    if (tcgetattr(fd, &tio) == 0) {
        cfmakeraw(&tio);
        cfsetispeed(&tio, B1000000);  // USB CDC 라 실제로는 쓰이지 않음 (stop_bench 와 같게)
        cfsetospeed(&tio, B1000000);
        tio.c_cc[VMIN] = 0;
        tio.c_cc[VTIME] = 0;
        tcsetattr(fd, TCSANOW, &tio);
    }
    tcflush(fd, TCIOFLUSH);
    return fd;
}

// SYNC_READ 로 현재 위치 6개. 다 읽으면 true.
static bool read_positions(arm_t *a) {
    uint8_t req[32];
    size_t rl = ft_sync_read(req, sizeof req, IDS, N_SERVO, FT_ADDR_PRESENT, 2);
    for (int tr = 0; tr < READ_TRIES; tr++) {
        tcflush(a->fd, TCIFLUSH);
        if (write_all(a->fd, req, rl) < 0) return false;
        uint8_t buf[512];
        size_t len = 0;
        bool got[N_SERVO] = {false};
        uint16_t pos[N_SERVO] = {0};
        uint64_t end = now_ns() + (uint64_t)READ_TIMEOUT_MS * 1000000ull;
        while (now_ns() < end && len < sizeof buf) {
            struct pollfd p = {.fd = a->fd, .events = POLLIN};
            int left_ms = (int)((end - now_ns()) / 1000000ull) + 1;
            if (poll(&p, 1, left_ms) > 0) {
                ssize_t r = read(a->fd, buf + len, sizeof buf - len);
                if (r > 0) len += (size_t)r;
            }
            if (ft_parse_positions(buf, len, req, rl, IDS, N_SERVO, pos, got) == N_SERVO) {
                memcpy(a->pos, pos, sizeof pos);
                a->hold_len = ft_hold(a->hold, sizeof a->hold, IDS, a->pos, N_SERVO);
                return a->hold_len > 0;
            }
        }
    }
    return false;
}

// 헤더 핀이 달린 칩 = RP1 ("pinctrl-rp1"). 커널 버전에 따라 gpiochip0 또는 gpiochip4.
static int find_rp1_chip(char *out, size_t n) {
    for (int i = 0; i < 16; i++) {
        char p[32];
        snprintf(p, sizeof p, "/dev/gpiochip%d", i);
        int fd = open(p, O_RDONLY | O_CLOEXEC);
        if (fd < 0) continue;
        struct gpiochip_info info;
        memset(&info, 0, sizeof info);
        bool hit = ioctl(fd, GPIO_GET_CHIPINFO_IOCTL, &info) == 0 && strstr(info.label, "rp1");
        close(fd);
        if (hit) {
            snprintf(out, n, "%s", p);
            return 0;
        }
    }
    return -1;
}

// 입력 + 하강 엣지 이벤트. 타임스탬프 기본값 = CLOCK_MONOTONIC.
static int request_line(const char *chip, unsigned line) {
    int cfd = open(chip, O_RDONLY | O_CLOEXEC);
    if (cfd < 0) return -1;
    struct gpio_v2_line_request req;
    memset(&req, 0, sizeof req);
    req.offsets[0] = line;
    req.num_lines = 1;
    snprintf(req.consumer, sizeof req.consumer, "pi_stop_probe");
    req.config.flags = GPIO_V2_LINE_FLAG_INPUT | GPIO_V2_LINE_FLAG_EDGE_FALLING;
    req.event_buffer_size = 16;
    int rc = ioctl(cfd, GPIO_V2_GET_LINE_IOCTL, &req);
    close(cfd);
    return rc < 0 ? -1 : req.fd;
}

static void usage(const char *me) {
    fprintf(stderr,
            "사용: %s --tty /dev/ttyACM0 [--tty /dev/ttyACM1] [--chip 자동] [--line 17]\n"
            "         [--count 0(끝없이)] [--prio 0(끔)] [--cpu -1(끔)] [--mlock] [--no-refresh]\n",
            me);
}

int main(int argc, char **argv) {
    arm_t arms[MAX_TTY];
    int n_arm = 0;
    char chip[64] = "";
    unsigned line = 17;
    long count = 0;
    int prio = 0, cpu = -1;
    bool mlock = false, refresh = true;

    static const struct option opts[] = {
        {"tty", required_argument, 0, 't'},   {"chip", required_argument, 0, 'c'},
        {"line", required_argument, 0, 'l'},  {"count", required_argument, 0, 'n'},
        {"prio", required_argument, 0, 'p'},  {"cpu", required_argument, 0, 'u'},
        {"mlock", no_argument, 0, 'm'},       {"no-refresh", no_argument, 0, 'r'},
        {"help", no_argument, 0, 'h'},        {0, 0, 0, 0},
    };
    int o;
    while ((o = getopt_long(argc, argv, "", opts, NULL)) != -1) {
        switch (o) {
            case 't':
                if (n_arm == MAX_TTY) {
                    fprintf(stderr, "--tty 는 %d개까지\n", MAX_TTY);
                    return 2;
                }
                memset(&arms[n_arm], 0, sizeof arms[n_arm]);
                arms[n_arm++].path = optarg;
                break;
            case 'c': snprintf(chip, sizeof chip, "%s", optarg); break;
            case 'l': line = (unsigned)strtoul(optarg, NULL, 10); break;
            case 'n': count = strtol(optarg, NULL, 10); break;
            case 'p': prio = atoi(optarg); break;
            case 'u': cpu = atoi(optarg); break;
            case 'm': mlock = true; break;
            case 'r': refresh = false; break;
            default: usage(argv[0]); return 2;
        }
    }
    if (n_arm == 0) {
        usage(argv[0]);
        return 2;
    }

    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = on_signal;  // SA_RESTART 없음 → 막혀 있는 read() 가 EINTR 로 깬다
    sigaction(SIGINT, &sa, NULL);
    sigaction(SIGTERM, &sa, NULL);

    for (int i = 0; i < n_arm; i++) {
        arms[i].fd = open_tty(arms[i].path);
        if (arms[i].fd < 0) {
            fprintf(stderr, "열기 실패 %s: %s\n", arms[i].path, strerror(errno));
            return 1;
        }
        if (!read_positions(&arms[i])) {
            fprintf(stderr, "위치 6개를 못 읽음 %s (기판 · 12V · 점퍼 A 확인)\n", arms[i].path);
            return 1;
        }
    }

    if (!chip[0] && find_rp1_chip(chip, sizeof chip) < 0) {
        fprintf(stderr, "RP1 GPIO 칩을 못 찾음 — --chip /dev/gpiochipN 로 지정\n");
        return 1;
    }
    int lfd = request_line(chip, line);
    if (lfd < 0) {
        fprintf(stderr, "GPIO%u 요청 실패 (%s): %s\n", line, chip, strerror(errno));
        return 1;
    }

    // 실시간 설정 — 순서: 코어 고정 → 메모리 고정 → 우선순위
    if (cpu >= 0) {
        cpu_set_t s;
        CPU_ZERO(&s);
        CPU_SET(cpu, &s);
        if (sched_setaffinity(0, sizeof s, &s) != 0) {
            fprintf(stderr, "코어 %d 고정 실패: %s\n", cpu, strerror(errno));
            return 1;
        }
    }
    if (mlock && mlockall(MCL_CURRENT | MCL_FUTURE) != 0) {
        fprintf(stderr, "mlockall 실패: %s (setcap cap_ipc_lock 확인)\n", strerror(errno));
        return 1;
    }
    if (prio > 0) {
        struct sched_param sp = {.sched_priority = prio};
        if (sched_setscheduler(0, SCHED_FIFO, &sp) != 0) {
            fprintf(stderr, "SCHED_FIFO %d 실패: %s (setcap cap_sys_nice 확인)\n", prio, strerror(errno));
            return 1;
        }
    }

    printf("# chip=%s line=%u prio=%d cpu=%d mlock=%d refresh=%d arms=%d\n", chip, line, prio, cpu, mlock,
           refresh, n_arm);
    printf("READY\n");
    printf("seq,line_seqno,edge_ns,wake_ns,written_ns,wake_us,write_us\n");
    fflush(stdout);

    long seq = 0;
    while (!g_quit && (count == 0 || seq < count)) {
        struct gpio_v2_line_event ev;
        ssize_t r = read(lfd, &ev, sizeof ev);  // 엣지가 올 때까지 잠든다
        if (r != (ssize_t)sizeof ev) {
            if (r < 0 && errno == EINTR) continue;
            fprintf(stderr, "이벤트 읽기 실패: %s\n", r < 0 ? strerror(errno) : "길이");
            break;
        }
        uint64_t t_wake = now_ns();
        // ---- 여기부터 정지 명령 (측정 구간) ----
        for (int i = 0; i < n_arm; i++) write_all(arms[i].fd, arms[i].hold, arms[i].hold_len);
        uint64_t t_written = now_ns();
        // ---- 측정 구간 끝 ----
        seq++;
        printf("%ld,%u,%llu,%llu,%llu,%.1f,%.1f\n", seq, ev.line_seqno, (unsigned long long)ev.timestamp_ns,
               (unsigned long long)t_wake, (unsigned long long)t_written, (double)(t_wake - ev.timestamp_ns) / 1e3,
               (double)(t_written - t_wake) / 1e3);
        fflush(stdout);
        if (refresh) {  // 다음 시행용 위치 (측정 구간 밖). 실패하면 이전 값 유지
            for (int i = 0; i < n_arm; i++) {
                if (!read_positions(&arms[i])) fprintf(stderr, "seq %ld: %s 위치 갱신 실패\n", seq, arms[i].path);
            }
        }
    }
    close(lfd);
    for (int i = 0; i < n_arm; i++) close(arms[i].fd);
    return 0;
}
