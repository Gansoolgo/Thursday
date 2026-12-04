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
//   GP0/GP1  UART0 TX/RX → 팔로워 1 기판 UART     GP4/GP5  UART1 TX/RX → 팔로워 2 기판 UART
//   GP14 비상 정지 버튼 NC 접점 ↔ GND (닫힘 = 평소, 열림 = 정지. 선이 빠져도 정지)
//   GP15 풀기 버튼(택트) ↔ GND              GP16 위험 신호 (지금: 점퍼로 GND = 위험, 나중: 라이다 판단)
//   기판 GND 와 Pico GND 를 꼭 잇는다. 기판 12V 는 Pico 에 잇지 않는다.
//
// 제어 포트(USB 세 번째 포트) 글줄 명령: HB · STOP [이유] · HBTIMEOUT <ms> · STATUS
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "estop_logic.h"
#include "feetech.h"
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
#define PIN_RELEASE 15
#define PIN_DANGER 16

#define SERVO_BAUD 1000000
#define WATCHDOG_MS 200
#define ITF_CTRL 2

#define BUS_QUIET_US 500        // 서보 응답이 이만큼 없으면 버스가 빈 것으로 봄
#define BUS_AFTER_TX_US 1500    // 노트북 명령을 보낸 뒤 이만큼은 응답을 기다림
#define BUS_IDLE_MAX_US 20000   // 버스가 비기를 최대 이만큼 기다림
#define READ_TIMEOUT_US 3000    // 현재 위치 읽기 응답 기다림 (모터 하나)
#define USB_WRITE_MAX_US 5000   // 노트북이 안 읽어 가면 버림
#define RELEASE_DEBOUNCE_MS 50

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
    uint32_t forwarded, blocked, bad, rx_overflow;
    uint8_t hold_ok;    // 마지막 정지 때 세운 모터 수
    uint32_t hold_us;   // 마지막 정지: 원인 → 정지 명령 전송 끝 (µs)
} chan_t;

static chan_t chans[2] = {
    {.uart = uart0, .tx_pin = 0, .rx_pin = 1, .itf = 0, .name = "follower_1"},
    {.uart = uart1, .tx_pin = 4, .rx_pin = 5, .itf = 1, .name = "follower_2"},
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

static void gpio_cb(uint gpio, uint32_t events) {
    uint32_t r = 0;
    if (gpio == PIN_ESTOP && (events & GPIO_IRQ_EDGE_RISE)) r = REASON_BUTTON;
    if (gpio == PIN_DANGER && (events & GPIO_IRQ_EDGE_FALL)) r = REASON_DANGER;
    if (!r) return;
    if (!isr_reasons) isr_t_us = now_us();
    isr_reasons |= r;
    g_stopped = true;  // 메인 루프가 돌기 전에도 쓰기 명령은 이 순간부터 막힘
}

// ---------------- USB ----------------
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

static void ctrl_printf(const char *fmt, ...) {
    char buf[192];
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    if (n > 0) usb_write(ITF_CTRL, (const uint8_t *)buf, (uint32_t)(n < (int)sizeof(buf) ? n : (int)sizeof(buf) - 1));
}

static void report_state(void) {
    char why[64];
    if (es.state == ESTOP_STOP) {
        ctrl_printf("STATE STOP reasons=%s since_ms=%lu\n", estop_reason_text(es.reasons, why, sizeof(why)),
                    (unsigned long)es.since_ms);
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
        tmp[n++] = (uint8_t)b;
        if (n == sizeof(tmp)) {
            usb_write(c->itf, tmp, n);
            n = 0;
        }
    }
    if (n) usb_write(c->itf, tmp, n);
}

static void servo_send(chan_t *c, const uint8_t *buf, size_t n) {
    uart_write_blocking(c->uart, buf, n);
    c->last_tx_us = now_us();
}

static void pump_usb_to_servo(chan_t *c) {
    uint8_t tmp[64];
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
                servo_send(c, pkt, len);
                c->forwarded++;
            } else {
                c->blocked++;  // 정지 중 쓰기 명령 — 응답도 없음 (노트북은 실패로 앎)
            }
        }
    }
}

// ---------------- 정지: 그 자리에 세우기 ----------------
static void wait_bus_idle(chan_t *c) {
    uint32_t t0 = now_us();
    for (;;) {
        uint32_t t = now_us();
        if (t - c->last_rx_us > BUS_QUIET_US && t - c->last_tx_us > BUS_AFTER_TX_US) return;
        if (t - t0 > BUS_IDLE_MAX_US) return;
        pump_servo_to_usb(c);  // 노트북이 기다리던 응답은 마저 넘긴다
        tud_task();
    }
}

static bool read_position(chan_t *c, uint8_t id, uint8_t out[2]) {
    uint8_t req[FT_MAX_PACKET];
    size_t n = ft_build_read(req, id, FT_ADDR_PRESENT_POSITION, 2);
    while (ring_get(&c->rx) >= 0) {
    }
    servo_send(c, req, n);
    ft_parser_t p;
    ft_parser_reset(&p);
    uint32_t t0 = now_us();
    while (now_us() - t0 < READ_TIMEOUT_US) {
        int b = ring_get(&c->rx);
        if (b < 0) continue;
        if (ft_feed(&p, (uint8_t)b) != FT_PACKET) continue;
        if (p.len == n && memcmp(p.buf, req, n) == 0) continue;  // 기판이 보낸 것을 되돌려 준 경우
        uint8_t rid, err;
        const uint8_t *prm;
        size_t np;
        if (ft_parse_status(p.buf, p.len, &rid, &err, &prm, &np) && rid == id && np == 2) {
            out[0] = prm[0];
            out[1] = prm[1];
            return true;
        }
    }
    return false;
}

static void hold_arm(chan_t *c, uint32_t t_trigger_us) {
    wait_bus_idle(c);
    uint8_t ids[N_SERVO], pos[N_SERVO * 2];
    size_t k = 0;
    for (size_t i = 0; i < N_SERVO; i++) {
        watchdog_update();
        if (read_position(c, SERVO_IDS[i], &pos[k * 2])) ids[k++] = SERVO_IDS[i];
    }
    if (k) {
        uint8_t pkt[FT_MAX_PACKET];
        size_t n = ft_build_sync_write(pkt, FT_ADDR_GOAL_POSITION, 2, ids, pos, k);
        servo_send(c, pkt, n);
        uart_tx_wait_blocking(c->uart);
    }
    c->hold_ok = (uint8_t)k;
    c->hold_us = now_us() - t_trigger_us;
    ctrl_printf("HOLD arm=%s ok=%u/%u us=%lu\n", c->name, (unsigned)k, (unsigned)N_SERVO,
                (unsigned long)c->hold_us);
    // 모터를 하나도 못 세움 = 기판 전원 · 선 문제일 수 있음 → 노트북이 사람에게 전원을 끄라고 알림
}

static void on_new_stop(uint32_t t_trigger_us) {
    g_stopped = true;
    report_state();
    for (size_t i = 0; i < 2; i++) hold_arm(&chans[i], t_trigger_us);
}

// ---------------- 제어 포트 ----------------
static char ctrl_line[64];
static uint32_t ctrl_len;

static void report_status(void) {
    report_state();
    for (size_t i = 0; i < 2; i++) {
        chan_t *c = &chans[i];
        ctrl_printf("ARM %s forwarded=%lu blocked=%lu bad=%lu overflow=%lu hold_ok=%u hold_us=%lu\n", c->name,
                    (unsigned long)c->forwarded, (unsigned long)c->blocked, (unsigned long)c->bad,
                    (unsigned long)c->rx_overflow, (unsigned)c->hold_ok, (unsigned long)c->hold_us);
    }
    ctrl_printf("HB timeout_ms=%lu seen=%d\n", (unsigned long)es.hb_timeout_ms, es.hb_seen ? 1 : 0);
    ctrl_printf("LOOP max_us=%lu wd_reboot=%d\n", (unsigned long)loop_max_us, watchdog_caused_reboot() ? 1 : 0);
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
        ctrl_printf("PINS estop_gp14=%d release_gp15=%d danger_gp16=%d\n", gpio_get(PIN_ESTOP),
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
    } else if (strncmp(line, "RELEASE", 7) == 0) {
        ctrl_printf("ERR 풀기는 Pico 의 실물 버튼으로만\n");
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
        .danger = !gpio_get(PIN_DANGER),     // 풀업: GND 에 닿으면 위험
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
