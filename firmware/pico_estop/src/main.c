// Thursday Pico 비상 정지 브리지 (#13 · US-08)
//
// 노트북(LeRobot · 한방) ──USB 가상 시리얼──▶ Pico 2 W ──UART 1Mbps──▶ 서보 기판(점퍼 A) ──▶ 모터 6개
//
// 평소: 노트북 서보 패킷을 그대로 기판으로, 서보 응답을 그대로 노트북으로 넘긴다.
// 정지: 비상 정지 버튼 · 위험 신호 · 노트북 STOP · heartbeat 끊김 · 워치독 재시작 중 하나라도 생기면
//   1) 노트북의 쓰기 명령(목표 위치 · 토크 등)을 더 넘기지 않는다 (읽기는 넘김 — 화면은 계속 관절값을 봄)
//   2) Pico 가 직접 모터 현재 위치를 읽어 목표로 다시 쓴다 → 그 자리에 서고 힘 유지 (집게도 쥔 채)
//   풀기는 사람이 실물 풀기 버튼을 누를 때만 (원인이 모두 사라져 있어야 함). 노트북은 못 푼다.
//
// 핀 (Pico 2 W — GP23 · 24 · 25 · 29 는 무선 칩이 씀)
//   좌우 대칭 배치: 왼쪽 줄 = 팔로워 1 + 비상 정지, 오른쪽 줄 = 팔로워 2 + 풀기 버튼
//   GP0/GP1   (핀 1·2,  GND 3)  UART0 TX/RX → 팔로워 1 기판 UART
//   GP20/GP21 (핀 26·27, GND 28) UART1 TX/RX → 팔로워 2 기판 UART
//   GP14 (핀 19, GND 18) 비상 정지 버튼 NC 접점 (닫힘 = 평소, 열림 = 정지. 선이 빠져도 정지)
//   GP17 (핀 22, GND 23) 풀기 버튼 NO 접점 (누르는 순간 풀기 시도)
//   GP16 (핀 21) 위험 신호 입력 — 지금은 비워 둠 (풀업 = 위험 없음, 라이다는 이번 프로젝트에서 제외)
//   기판 GND 와 Pico GND 를 꼭 잇는다. 기판 12V 는 Pico 에 잇지 않는다.
//
// 제어 포트(USB 세 번째 포트) 글줄 명령: HB · STOP [이유] · HBTIMEOUT <ms> · STATUS
//   Pico 가 먼저 보내는 상태 줄: STATE STOP reasons=… since_ms=… ready=0|1 · STATE RUN (report_state 참고)
//
// 정지 경로 비교 실험 (#194, bench.h): BENCH … · TIME · PULSE <ms>
//   항목 1 버튼 · 항목 3 위험 신호 → Pico 가 세움. TRACE path=pico 줄에 원인 → 정지 명령 전송 끝 (µs).
//   항목 2 (BENCH OBSERVE 1) 위험 신호 → Pico 는 세우지 않고 "DANGER t0=" 줄을 노트북에 보냄 →
//     2초 창 안에서 노트북이 보낸 마지막 목표 위치 쓰기(= 정지 명령)가 선으로 다 나간 시각을 재서
//     창이 끝날 때 TRACE path=laptop 줄 (first_us · writes = 알아채기 전 이동 걸음 포함).
//   둘 다 Pico 시계로 잰다 (시작 = 핀 인터럽트, 끝 = uart_tx_wait_blocking 뒤).
//   두 팔 정지 순서 BENCH ORDER SEQ|PAR (기본 PAR = 두 UART 를 함께, hold.c).
//   GP18 (핀 24) = 시험 펄스 출력 (PULSE). 점퍼로 GP16 에 이으면 위험 신호를 노트북 명령으로 반복해 낼 수 있다.
//   평소엔 입력(풀업)으로 두고 첫 PULSE 때 출력으로 바꾼다 — 옆 핀 23(GND) 배선 중 닿아도 단락되지 않게.
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "bench.h"
#include "estop_logic.h"
#include "feetech.h"
#include "hold.h"
#include "usb_fwd.h"
#include "hardware/gpio.h"
#include "hardware/irq.h"
#include "hardware/sync.h"
#include "hardware/uart.h"
#include "hardware/watchdog.h"
#include "pico/bootrom.h"
#include "pico/cyw43_arch.h"
#include "pico/stdlib.h"
#include "tusb.h"

#define PIN_ESTOP 14
#define PIN_RELEASE 17
#define PIN_DANGER 16
#define PIN_PULSE 18  // 시험 펄스 출력 (첫 PULSE 전엔 입력, 그 뒤 평소 1 · PULSE 동안 0)

#define SERVO_BAUD 1000000
#define WATCHDOG_MS 200
#define ITF_CTRL 2

#define BUS_QUIET_US 500        // 서보 응답이 이만큼 없으면 버스가 빈 것으로 봄
#define BUS_AFTER_TX_US 1500    // 노트북 명령을 보낸 뒤 이만큼은 응답을 기다림
#define USB_WRITE_MAX_US 5000   // 제어 포트: 노트북이 안 읽어 가면 버림
#define RELEASE_DEBOUNCE_MS 50
#define OBSERVE_TIMEOUT_MS 2000    // 관찰자 모드: 노트북 정지 명령을 이만큼 기다림
#define OBSERVE_QUIET_US 300000u   // 관찰자 모드: 두 팔 쓰기 뒤 이만큼 조용하면 창을 일찍 닫음
#define PULSE_MAX_MS 1000

#define N_SERVO 6
static const uint8_t SERVO_IDS[N_SERVO] = {1, 2, 3, 4, 5, 6};  // SO-101 모터 ID

// ---------------- 받은 바이트 고리 버퍼 (UART 인터럽트 → 메인 루프) ----------------
#define RING_SIZE 2048  // 2 의 거듭제곱
typedef struct {
    volatile uint16_t head, tail;
    uint8_t data[RING_SIZE];
} ring_t;

static inline bool ring_put(ring_t *r, uint8_t b) {
    uint16_t n = (uint16_t)((r->head + 1) & (RING_SIZE - 1));
    if (n == r->tail) return false;
    r->data[r->head] = b;
    r->head = n;
    return true;
}

static inline int ring_get(ring_t *r) {
    if (r->head == r->tail) return -1;
    uint8_t b = r->data[r->tail];
    r->tail = (uint16_t)((r->tail + 1) & (RING_SIZE - 1));
    return b;
}

// ---------------- 팔 하나 = 서보 버스 하나 ----------------
typedef struct {
    uart_inst_t *uart;
    uint tx_pin, rx_pin;
    uint8_t itf;  // USB 포트 번호
    const char *name;
    ring_t rx;
    volatile uint32_t last_rx_us;
    uint32_t last_tx_us;
    ft_parser_t host;  // 노트북 → 서보 패킷 나누기
    bool host_seen;          // 노트북이 이 포트로 보낸 적이 있음
    uint32_t last_host_us;   // 노트북이 마지막으로 보낸 때 (옛 응답 비우기, usb_fwd.h)
    uint32_t forwarded, blocked, bad, rx_overflow;
    uint32_t usb_dropped;    // 송신 버퍼가 차서 버린 응답 바이트
    uint8_t hold_ok;    // 마지막 정지 때 세운 모터 수
    uint32_t hold_us;   // 마지막 정지: 원인 → 정지 명령 전송 끝 (µs)
    ft_parser_t dev;    // 서보 → 노트북 패킷 나누기 (위치 저장용)
    poscache_t cache;   // 마지막으로 본 현재 위치 (정지 방식 C)
} chan_t;

static chan_t chans[2] = {
    {.uart = uart0, .tx_pin = 0, .rx_pin = 1, .itf = 0, .name = "follower_1"},
    {.uart = uart1, .tx_pin = 20, .rx_pin = 21, .itf = 1, .name = "follower_2"},
};

static inline uint32_t now_us(void) { return time_us_32(); }
static inline uint32_t now_ms(void) { return to_ms_since_boot(get_absolute_time()); }

static void uart_rx_irq(chan_t *c) {
    while (uart_is_readable(c->uart)) {
        if (!ring_put(&c->rx, (uint8_t)uart_getc(c->uart))) c->rx_overflow++;
    }
    c->last_rx_us = now_us();
}
static void on_uart0(void) { uart_rx_irq(&chans[0]); }
static void on_uart1(void) { uart_rx_irq(&chans[1]); }

// ---------------- 정지 상태 ----------------
static estop_t es;
static uint32_t loop_max_us;  // 메인 루프 한 바퀴 최대 시간
static volatile bool g_stopped;          // true 면 쓰기 명령을 막는다 (인터럽트에서 바로 켬)
static volatile uint32_t isr_reasons;    // 인터럽트가 알아챈 원인
static volatile uint32_t isr_t_us;       // 그 시각

// 실험 (#194)
static bench_cfg_t bench;
static volatile bool obs_edge;           // 관찰자 모드: 위험 신호가 들어옴 (인터럽트 → 메인 루프)
static volatile uint32_t obs_edge_us;
static bool obs_wait;                    // 노트북 정지 명령을 기다리는 중
static uint32_t obs_t0_us, obs_t0_ms;
static uint8_t obs_seen;                 // 위험 신호 뒤 목표 쓰기가 나간 팔 (비트)
static uint32_t obs_first_us[2], obs_last_us[2];  // 팔마다 위험 신호 뒤 첫 · 마지막 목표 쓰기 끝 시각
static uint32_t obs_any_us;              // 두 팔 중 마지막 목표 쓰기 끝 시각
static uint16_t obs_n[2];                // 팔마다 위험 신호 뒤 목표 쓰기 수

static void gpio_cb(uint gpio, uint32_t events) {
    uint32_t r = 0;
    if (gpio == PIN_ESTOP && (events & GPIO_IRQ_EDGE_RISE)) r = REASON_BUTTON;
    if (gpio == PIN_DANGER && (events & GPIO_IRQ_EDGE_FALL)) {
        if (bench.observe) {  // 항목 2: 세우지 않고 시각만 남김 (노트북이 세움)
            if (!obs_edge) obs_edge_us = now_us();
            obs_edge = true;
            return;
        }
        r = REASON_DANGER;
    }
    if (!r) return;
    if (!isr_reasons) isr_t_us = now_us();
    isr_reasons |= r;
    g_stopped = true;  // 메인 루프가 돌기 전에도 쓰기 명령은 이 순간부터 막힘
}

// ---------------- USB ----------------
// 제어 포트: 노트북이 포트를 열었을 때(DTR)만, 최대 USB_WRITE_MAX_US 기다리며 보냄
static void usb_write(uint8_t itf, const uint8_t *buf, uint32_t n) {
    if (!tud_cdc_n_connected(itf)) return;  // 노트북이 포트를 안 열었으면 버림
    uint32_t off = 0, t0 = now_us();
    while (off < n) {
        uint32_t w = tud_cdc_n_write(itf, buf + off, n - off);
        off += w;
        if (w == 0) {
            tud_task();
            if (!tud_cdc_n_connected(itf) || now_us() - t0 > USB_WRITE_MAX_US) return;
        }
    }
    tud_cdc_n_write_flush(itf);
}

// 팔 포트: DTR 을 보지 않고, 기다리지 않음 (usb_fwd.h). 자리가 없으면 남은 바이트는 버림
static void arm_usb_write(chan_t *c, const uint8_t *buf, uint32_t n) {
    if (!tud_ready()) return;
    uint32_t w = tud_cdc_n_write(c->itf, buf, usb_fwd_fit(n, tud_cdc_n_write_available(c->itf)));
    c->usb_dropped += n - w;
    tud_cdc_n_write_flush(c->itf);
}

static void ctrl_printf(const char *fmt, ...) {
    char buf[320];  // TRACE 줄 (원인 여러 개 + 숫자 10자리) 이 잘리지 않게
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    if (n > 0) usb_write(ITF_CTRL, (const uint8_t *)buf, (uint32_t)(n < (int)sizeof(buf) ? n : (int)sizeof(buf) - 1));
}

static estop_inputs_t read_inputs(void);
static bool reported_ready;  // 마지막으로 노트북에 보낸 ready (바뀌면 STATE 줄을 다시 보냄)

// 노트북이 구분하는 3가지 상태:
//   STATE STOP ... ready=0  비상 정지 눌림 (또는 다른 원인이 남아 있음)
//   STATE STOP ... ready=1  원인은 모두 사라졌고 풀기(재시작) 버튼을 기다림
//   STATE RUN               풀림
static void report_state(void) {
    char why[64];
    if (es.state == ESTOP_STOP) {
        estop_inputs_t in = read_inputs();
        reported_ready = estop_ready(&es, &in);
        ctrl_printf("STATE STOP reasons=%s since_ms=%lu ready=%d\n", estop_reason_text(es.reasons, why, sizeof(why)),
                    (unsigned long)es.since_ms, reported_ready ? 1 : 0);
    } else {
        ctrl_printf("STATE RUN\n");
    }
}

// ---------------- 전달 ----------------
static void pump_servo_to_usb(chan_t *c) {
    uint8_t tmp[64];
    uint32_t n = 0;
    int b;
    while ((b = ring_get(&c->rx)) >= 0) {
        if (ft_feed(&c->dev, (uint8_t)b) == FT_PACKET) poscache_status(&c->cache, c->dev.buf, c->dev.len, now_us());
        tmp[n++] = (uint8_t)b;
        if (n == sizeof(tmp)) {
            arm_usb_write(c, tmp, n);
            n = 0;
        }
    }
    if (n) arm_usb_write(c, tmp, n);
}

static void servo_send(chan_t *c, const uint8_t *buf, size_t n) {
    uart_write_blocking(c->uart, buf, n);
    c->last_tx_us = now_us();
}

// 관찰자 모드: 위험 신호 뒤 노트북 목표 쓰기가 선으로 다 나간 시각.
// 노트북이 알아채기 전에 이동 걸음(50ms 마다)이 먼저 나갈 수 있어 첫 쓰기 ≠ 정지 명령.
// 노트북은 정지 뒤 이동을 멈추므로 창(OBSERVE_TIMEOUT_MS) 안의 마지막 쓰기 = 정지 명령.
static void obs_goal_sent(chan_t *c) {
    size_t i = (size_t)(c - chans);
    uart_tx_wait_blocking(c->uart);
    uint32_t t1 = now_us();
    if (!(obs_seen & (1u << i))) obs_first_us[i] = t1;
    obs_seen |= (uint8_t)(1u << i);
    obs_last_us[i] = t1;
    obs_any_us = t1;
    obs_n[i]++;
}

static void obs_report(void) {
    if (obs_seen == 0) {
        ctrl_printf("TRACE src=DANGER path=laptop timeout\n");  // 노트북이 안 세움
        return;
    }
    for (size_t i = 0; i < 2; i++) {
        if (!(obs_seen & (1u << i))) continue;
        ctrl_printf("TRACE src=DANGER path=laptop arm=%s t0=%lu t1=%lu dt_us=%lu first_us=%lu writes=%u\n",
                    chans[i].name, (unsigned long)obs_t0_us, (unsigned long)obs_last_us[i],
                    (unsigned long)(obs_last_us[i] - obs_t0_us), (unsigned long)(obs_first_us[i] - obs_t0_us),
                    (unsigned)obs_n[i]);
    }
}

static void pump_usb_to_servo(chan_t *c) {
    uint8_t tmp[64];
    if (!tud_cdc_n_available(c->itf)) return;
    // 오래 조용했다가 온 요청: 포트를 닫은 동안 남은 옛 응답이 이번 응답 앞에 섞이지 않게 비운다
    uint32_t t = now_us();
    if (usb_fwd_should_clear(c->host_seen, t, c->last_host_us)) tud_cdc_n_write_clear(c->itf);
    c->host_seen = true;
    c->last_host_us = t;
    while (tud_cdc_n_available(c->itf)) {
        uint32_t n = tud_cdc_n_read(c->itf, tmp, sizeof(tmp));
        for (uint32_t i = 0; i < n; i++) {
            ft_result_t r = ft_feed(&c->host, tmp[i]);
            if (r == FT_NONE) continue;
            const uint8_t *pkt = c->host.buf;
            uint16_t len = c->host.len;
            if (r == FT_BAD) {
                c->bad++;
                if (!g_stopped) servo_send(c, pkt, len);  // 평소엔 그대로 (투명하게)
            } else if (!g_stopped || ft_is_read_only(ft_instr(pkt))) {
                poscache_host(&c->cache, pkt, len);
                servo_send(c, pkt, len);
                c->forwarded++;
                if (obs_wait && bench_is_goal_write(pkt, len)) obs_goal_sent(c);
            } else {
                c->blocked++;  // 정지 중 쓰기 명령 — 응답도 없음 (노트북은 실패로 앎)
            }
        }
    }
}

// ---------------- 정지: 그 자리에 세우기 ----------------
// 진행은 hold.c (PC 에서 시험됨). 여기는 UART 를 잇는 콜백과 결과 줄만.
static void io_send(void *ctx, const uint8_t *buf, size_t n) { servo_send((chan_t *)ctx, buf, n); }
static int io_getb(void *ctx) { return ring_get(&((chan_t *)ctx)->rx); }
static bool io_bus_quiet(void *ctx, uint32_t t) {
    chan_t *c = (chan_t *)ctx;
    return t - c->last_rx_us > BUS_QUIET_US && t - c->last_tx_us > BUS_AFTER_TX_US;
}
static bool io_tx_done(void *ctx) {  // uart_tx_wait_blocking 과 같은 조건 (막지 않고 확인만)
    return !(uart_get_hw(((chan_t *)ctx)->uart)->fr & UART_UARTFR_BUSY_BITS);
}
static void io_idle_pump(void *ctx) {
    pump_servo_to_usb((chan_t *)ctx);  // 노트북이 기다리던 응답은 마저 넘긴다
    tud_task();
}
static const hold_io_t HOLD_IO = {io_send, io_getb, io_bus_quiet, io_tx_done, io_idle_pump};
static uint32_t hold_now(void) { return now_us(); }
static void hold_between(void) { watchdog_update(); }

static void on_new_stop(uint32_t t_trigger_us) {
    g_stopped = true;
    report_state();
    char why[64];
    estop_reason_text(es.reasons, why, sizeof(why));
    hold_t arms[2];
    for (size_t i = 0; i < 2; i++) {
        arms[i] = (hold_t){.io = &HOLD_IO,
                           .ctx = &chans[i],
                           .cache = &chans[i].cache,
                           .ids = SERVO_IDS,
                           .n_ids = N_SERVO,
                           .sync_read = bench.sync_read,
                           .hold_cached = bench.hold_cached};
    }
    hold_run(arms, 2, bench.parallel, hold_now, hold_between);
    for (size_t i = 0; i < 2; i++) {
        chan_t *c = &chans[i];
        const hold_t *h = &arms[i];
        c->hold_ok = h->ok;
        c->hold_us = h->t1 - t_trigger_us;
        ctrl_printf("HOLD arm=%s ok=%u/%u us=%lu\n", c->name, (unsigned)h->ok, (unsigned)N_SERVO,
                    (unsigned long)c->hold_us);
        // 실험 기록 줄: 기다림(원인 → 버스 빔) · 읽기 · 쓰기 를 나눠서. C 로 세웠으면 read=CACHE, age = 저장값 나이 최대
        // order=SEQ 이면 팔 2 의 idle_us 에 팔 1 을 세운 시간이 들어간다
        ctrl_printf("TRACE src=%s path=pico arm=%s read=%s hold=%s order=%s t0=%lu t1=%lu dt_us=%lu idle_us=%lu "
                    "read_us=%lu write_us=%lu ok=%u/%u age_us=%lu\n",
                    why, c->name, h->cached ? "CACHE" : (bench.sync_read ? "SYNC" : "SEQ"),
                    bench.hold_cached ? "C" : "A", bench.parallel ? "PAR" : "SEQ", (unsigned long)t_trigger_us,
                    (unsigned long)h->t1, (unsigned long)(h->t1 - t_trigger_us),
                    (unsigned long)(h->t_idle - t_trigger_us), (unsigned long)(h->t_read - h->t_idle),
                    (unsigned long)(h->t1 - h->t_read), (unsigned)h->ok, (unsigned)N_SERVO, (unsigned long)h->age_max);
        // 모터를 하나도 못 세움 = 기판 전원 · 선 문제일 수 있음 → 노트북이 사람에게 전원을 끄라고 알림
    }
}

// ---------------- 제어 포트 ----------------
static char ctrl_line[64];
static uint32_t pulse_end_ms;
static bool pulse_on;
static uint32_t ctrl_len;

static void report_status(void) {
    report_state();
    for (size_t i = 0; i < 2; i++) {
        chan_t *c = &chans[i];
        ctrl_printf("ARM %s forwarded=%lu blocked=%lu bad=%lu overflow=%lu hold_ok=%u hold_us=%lu usb_dropped=%lu\n",
                    c->name, (unsigned long)c->forwarded, (unsigned long)c->blocked, (unsigned long)c->bad,
                    (unsigned long)c->rx_overflow, (unsigned)c->hold_ok, (unsigned long)c->hold_us,
                    (unsigned long)c->usb_dropped);
    }
    ctrl_printf("HB timeout_ms=%lu seen=%d\n", (unsigned long)es.hb_timeout_ms, es.hb_seen ? 1 : 0);
    ctrl_printf("LOOP max_us=%lu wd_reboot=%d\n", (unsigned long)loop_max_us, watchdog_caused_reboot() ? 1 : 0);
#ifdef BENCH_REMOTE_RELEASE
    ctrl_printf("BUILD bench remote_release=1 (실험용 펌웨어 — 시험 뒤 평소 펌웨어로 되돌릴 것)\n");
#else
    ctrl_printf("BUILD normal remote_release=0\n");
#endif
}

// 한 줄 처리. 새로 STOP 이 되면 true.
static bool handle_ctrl_line(const char *line) {
    uint32_t t = now_ms();
    if (strcmp(line, "HB") == 0) {
        estop_heartbeat(&es, t);
    } else if (strncmp(line, "STOP", 4) == 0) {
        return estop_trigger(&es, REASON_HOST, t);
    } else if (strncmp(line, "HBTIMEOUT ", 10) == 0) {
        unsigned long ms = strtoul(line + 10, NULL, 10);
        estop_set_hb_timeout(&es, (uint32_t)ms, t);
        ctrl_printf("OK HBTIMEOUT %lu\n", ms);
    } else if (strcmp(line, "STATUS") == 0) {
        report_status();
    } else if (strcmp(line, "PINS") == 0) {
        // 배선 확인용: 지금 핀 상태 (0 = GND 에 닿음/닫힘, 1 = 열림(풀업))
        ctrl_printf("PINS estop_gp14=%d release_gp17=%d danger_gp16=%d\n", gpio_get(PIN_ESTOP),
                    gpio_get(PIN_RELEASE), gpio_get(PIN_DANGER));
    } else if (strcmp(line, "BOOTSEL") == 0) {
        // 펌웨어 다시 올리기 (picotool). 팔이 세워진 정지 상태에서만 허용
        if (es.state == ESTOP_STOP) {
            ctrl_printf("OK BOOTSEL\n");
            tud_task();
            sleep_ms(50);
            reset_usb_boot(0, 0);
        }
        ctrl_printf("ERR BOOTSEL 은 정지 상태에서만\n");
    } else if (strcmp(line, "TIME") == 0) {
        // 시계 맞추기: 노트북이 보낸 때 · 받은 때 사이에 이 값이 찍힘 (왕복이 가장 짧은 것을 씀)
        ctrl_printf("TIME us=%lu\n", (unsigned long)now_us());
    } else if (strncmp(line, "PULSE ", 6) == 0) {
        // 시험 펄스: GP18 을 ms 동안 0 으로 (점퍼 GP18→GP16 이면 위험 신호)
        unsigned long ms = strtoul(line + 6, NULL, 10);
        if (ms == 0 || ms > PULSE_MAX_MS) {
            ctrl_printf("ERR PULSE 1~%d ms\n", PULSE_MAX_MS);
        } else {
            gpio_put(PIN_PULSE, 0);
            gpio_set_dir(PIN_PULSE, GPIO_OUT);  // 첫 PULSE 때 출력으로 (그 전엔 입력)
            pulse_on = true;
            pulse_end_ms = t + (uint32_t)ms;
            ctrl_printf("OK PULSE %lu\n", ms);
        }
    } else if (strncmp(line, "BENCH", 5) == 0 && (line[5] == '\0' || line[5] == ' ')) {
        // 실험 설정 바꾸기는 정지 상태(팔이 세워져 있을 때)에서만. 보기는 언제나
        char reply[96];
        if (line[5] == ' ' && es.state != ESTOP_STOP) {
            ctrl_printf("ERR BENCH 설정은 정지 상태에서만 (STOP 뒤 바꾸고 풀기 버튼)\n");
        } else {
            bench_cmd(&bench, line, reply, sizeof(reply));
            ctrl_printf("%s", reply);
        }
    } else if (strncmp(line, "RELEASE", 7) == 0) {
#ifdef BENCH_REMOTE_RELEASE
        // 실험용 빌드만: 위험 신호 · 노트북 STOP 으로 선 경우에만 (버튼 · heartbeat · 워치독은 실물 버튼)
        estop_inputs_t in = read_inputs();
        if (estop_remote_release(&es, &in)) {
            g_stopped = false;
            ctrl_printf("OK RELEASE bench\n");
            report_state();
        } else if (es.state != ESTOP_STOP) {
            ctrl_printf("ERR RELEASE 이미 RUN\n");
        } else {
            char why[64];
            uint32_t b = es.reasons & ~(uint32_t)REMOTE_RELEASE_OK;  // 실물 버튼으로만 풀 원인
            if (!b) b = estop_blocking(&es, &in);                    // 아직 남아 있는 원인
            ctrl_printf("ERR RELEASE %s\n", estop_reason_text(b, why, sizeof(why)));
        }
#else
        ctrl_printf("ERR 풀기는 Pico 의 실물 버튼으로만\n");
#endif
    } else if (line[0]) {
        ctrl_printf("ERR 모르는 명령: %s\n", line);
    }
    return false;
}

static bool pump_ctrl(void) {
    bool newly = false;
    uint8_t tmp[32];
    while (tud_cdc_n_available(ITF_CTRL)) {
        uint32_t n = tud_cdc_n_read(ITF_CTRL, tmp, sizeof(tmp));
        for (uint32_t i = 0; i < n; i++) {
            char ch = (char)tmp[i];
            if (ch == '\r') continue;
            if (ch == '\n') {
                ctrl_line[ctrl_len] = '\0';
                newly |= handle_ctrl_line(ctrl_line);
                ctrl_len = 0;
            } else if (ctrl_len < sizeof(ctrl_line) - 1) {
                ctrl_line[ctrl_len++] = ch;
            }
        }
    }
    return newly;
}

// ---------------- 시작 ----------------
static void init_input(uint pin) {
    gpio_init(pin);
    gpio_set_dir(pin, GPIO_IN);
    gpio_pull_up(pin);
}

static void init_uart(chan_t *c, uint irq_num, irq_handler_t handler) {
    uart_init(c->uart, SERVO_BAUD);
    gpio_set_function(c->tx_pin, GPIO_FUNC_UART);
    gpio_set_function(c->rx_pin, GPIO_FUNC_UART);
    uart_set_fifo_enabled(c->uart, true);
    ft_parser_reset(&c->host);
    irq_set_exclusive_handler(irq_num, handler);
    irq_set_enabled(irq_num, true);
    uart_set_irq_enables(c->uart, true, false);
}

static estop_inputs_t read_inputs(void) {
    estop_inputs_t in = {
        .button_open = gpio_get(PIN_ESTOP),  // 풀업: NC 가 닫혀 있으면 0, 열리면 1
        .danger = !bench.observe && !gpio_get(PIN_DANGER),  // 풀업: GND 에 닿으면 위험 (관찰자 모드는 노트북 몫)
        .now_ms = now_ms(),
    };
    return in;
}

int main(void) {
    bool wd_reboot = watchdog_caused_reboot();
    tusb_init();  // USB 를 먼저 켠다 (노트북이 바로 장치를 알아보게)

    // 비상 정지 입력
    init_input(PIN_ESTOP);
    init_input(PIN_RELEASE);
    init_input(PIN_DANGER);
    init_input(PIN_PULSE);  // 시험 펄스: 쓰기 전엔 입력 (풀업이라 1)
    bench_cfg_default(&bench);
    for (size_t i = 0; i < 2; i++) {
        ft_parser_reset(&chans[i].dev);
        poscache_reset(&chans[i].cache);
    }
    gpio_set_irq_enabled_with_callback(PIN_ESTOP, GPIO_IRQ_EDGE_RISE, true, &gpio_cb);
    gpio_set_irq_enabled(PIN_DANGER, GPIO_IRQ_EDGE_FALL, true);

    init_uart(&chans[0], UART0_IRQ, on_uart0);
    init_uart(&chans[1], UART1_IRQ, on_uart1);
    estop_init(&es, wd_reboot, now_ms());
    g_stopped = es.state == ESTOP_STOP;

    // Pico 2 W 기판 LED 는 무선 칩에 붙어 있다. 칩은 LED 를 처음 켤 때 펌웨어를 올리며 약 0.5초 걸린다
    // → 워치독(0.2초)을 켜기 전에 한 번 켜 둔다. 안 그러면 루프 안에서 0.5초 멈춰 워치독이 계속 다시 켬 (12/02 확인)
    bool led_ok = cyw43_arch_init() == 0;
    if (led_ok) cyw43_arch_gpio_put(CYW43_WL_GPIO_LED_PIN, true);
    watchdog_enable(WATCHDOG_MS, true);  // 루프가 멈추면 다시 켜지고, 켜지면 정지 상태

    bool stop_pending = es.state == ESTOP_STOP;  // 워치독 재시작이면 시작하자마자 세운다
    uint32_t stop_t_us = now_us();
    bool release_was_down = false;
    uint32_t release_change_ms = 0;
    uint32_t led_ms = 0;
    bool led_on = false;

    uint32_t loop_t = now_us();
    for (;;) {
        watchdog_update();
        uint32_t t_loop = now_us();
        if (t_loop - loop_t > loop_max_us) loop_max_us = t_loop - loop_t;  // 한 바퀴 최대 (워치독 여유 확인)
        loop_t = t_loop;
        tud_task();

        estop_inputs_t in = read_inputs();

        // 인터럽트가 알아챈 원인 가져오기
        uint32_t irq = save_and_disable_interrupts();
        uint32_t r = isr_reasons, t_isr = isr_t_us;
        isr_reasons = 0;
        restore_interrupts(irq);
        if (r && estop_trigger(&es, r, in.now_ms)) {
            stop_pending = true;
            stop_t_us = t_isr;
        }
        if (estop_update(&es, &in)) {
            stop_pending = true;
            stop_t_us = now_us();
        }
        if (pump_ctrl()) {
            stop_pending = true;
            stop_t_us = now_us();
        }
        if (stop_pending) {
            stop_pending = false;
            on_new_stop(stop_t_us);
        }

        // 관찰자 모드: 위험 신호를 노트북에 알리고, 노트북 정지 명령을 기다림
        if (obs_edge) {
            irq = save_and_disable_interrupts();
            uint32_t t0 = obs_edge_us;
            obs_edge = false;
            restore_interrupts(irq);
            if (!obs_wait) {
                obs_wait = true;
                obs_seen = 0;
                obs_n[0] = obs_n[1] = 0;
                obs_t0_us = t0;
                obs_t0_ms = in.now_ms;
                ctrl_printf("DANGER t0=%lu\n", (unsigned long)t0);
            }
        }
        // 창이 끝나야 마지막 쓰기를 앎. 두 팔 다 쓰기가 있고 OBSERVE_QUIET_US 동안 조용하면 일찍 끝
        // (노트북은 세우기 전엔 이동 걸음을 50ms 마다 보내므로 조용함 = 정지 뒤)
        bool obs_quiet = obs_seen == 3 && (uint32_t)(now_us() - obs_any_us) > OBSERVE_QUIET_US;
        if (obs_wait && (obs_quiet || in.now_ms - obs_t0_ms > OBSERVE_TIMEOUT_MS)) {
            obs_report();
            obs_wait = false;
        }
        if (pulse_on && (int32_t)(in.now_ms - pulse_end_ms) >= 0) {
            gpio_put(PIN_PULSE, 1);
            pulse_on = false;
        }

        // 정지 중 ready 가 바뀌면 (버튼을 돌림 · 다시 누름) 노트북에 바로 알림
        if (es.state == ESTOP_STOP && estop_ready(&es, &in) != reported_ready) report_state();

        // 풀기 버튼: 눌린 순간 한 번 (흔들림 거름)
        bool down = !gpio_get(PIN_RELEASE);
        if (down != release_was_down && in.now_ms - release_change_ms >= RELEASE_DEBOUNCE_MS) {
            release_was_down = down;
            release_change_ms = in.now_ms;
            if (down && es.state == ESTOP_STOP) {
                if (estop_release(&es, &in)) {
                    g_stopped = false;
                    report_state();
                } else {
                    char why[64];
                    ctrl_printf("RELEASE_BLOCKED %s\n", estop_reason_text(estop_blocking(&es, &in), why, sizeof(why)));
                }
            }
        }

        for (size_t i = 0; i < 2; i++) {
            pump_usb_to_servo(&chans[i]);
            pump_servo_to_usb(&chans[i]);
        }

        // LED: 평소 켜짐, 정지 중 깜빡임 (4번/초)
        if (led_ok && in.now_ms - led_ms >= 125) {
            led_ms = in.now_ms;
            bool want = es.state == ESTOP_RUN ? true : !led_on;
            if (want != led_on) {
                led_on = want;
                cyw43_arch_gpio_put(CYW43_WL_GPIO_LED_PIN, led_on);
            }
        }
    }
}
