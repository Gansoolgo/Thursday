// PC 에서 도는 테스트 — 패킷 해석 · 정지 상태 판단 (하드웨어 없음) (#13)
//   cc -std=c11 -Wall -Wextra -I../src test_logic.c ../src/feetech.c ../src/estop_logic.c ../src/bench.c ../src/hold.c -o test_logic
#include <stdio.h>
#include <string.h>

#include "bench.h"
#include "estop_logic.h"
#include "feetech.h"
#include "hold.h"
#include "usb_fwd.h"

static int fails, checks;
#define CHECK(cond)                                                    \
    do {                                                               \
        checks++;                                                      \
        if (!(cond)) {                                                 \
            fails++;                                                   \
            printf("  FAIL %s:%d  %s\n", __FILE__, __LINE__, #cond);   \
        }                                                              \
    } while (0)

static ft_result_t feed_all(ft_parser_t *p, const uint8_t *b, size_t n, size_t *at) {
    for (size_t i = 0; i < n; i++) {
        ft_result_t r = ft_feed(p, b[i]);
        if (r != FT_NONE) {
            if (at) *at = i;
            return r;
        }
    }
    return FT_NONE;
}

// ---------------- 패킷 ----------------
static void test_build_read(void) {
    // 모터 1 현재 위치(56) 2바이트 읽기: 체크섬 = ~(1+4+2+56+2) = 0xBE
    uint8_t out[FT_MAX_PACKET];
    size_t n = ft_build_read(out, 1, FT_ADDR_PRESENT_POSITION, 2);
    const uint8_t want[] = {0xFF, 0xFF, 0x01, 0x04, 0x02, 0x38, 0x02, 0xBE};
    CHECK(n == sizeof(want) && memcmp(out, want, n) == 0);
}

static void test_build_sync_write(void) {
    uint8_t out[FT_MAX_PACKET];
    const uint8_t ids[] = {1, 2};
    const uint8_t data[] = {0x00, 0x08, 0xFF, 0x07};  // 2048, 2047 (리틀 엔디언)
    size_t n = ft_build_sync_write(out, FT_ADDR_GOAL_POSITION, 2, ids, data, 2);
    // FF FF FE LEN 83 2A 02 01 00 08 02 FF 07 CHK, LEN = 8 + 2
    CHECK(n == 14);
    CHECK(out[2] == FT_BROADCAST && out[3] == 10 && out[4] == FT_SYNC_WRITE);
    CHECK(out[5] == 42 && out[6] == 2 && out[7] == 1 && out[8] == 0x00 && out[9] == 0x08);
    CHECK(out[10] == 2 && out[11] == 0xFF && out[12] == 0x07);
    CHECK(out[13] == ft_checksum(&out[2], n - 3));
    // 너무 많으면 0
    uint8_t many_ids[200] = {0}, many_data[400] = {0};
    CHECK(ft_build_sync_write(out, 42, 2, many_ids, many_data, 200) == 0);
}

static void test_parser_round_trip(void) {
    uint8_t pkt[FT_MAX_PACKET];
    size_t n = ft_build_read(pkt, 3, FT_ADDR_PRESENT_POSITION, 2);
    ft_parser_t p;
    ft_parser_reset(&p);
    size_t at = 99;
    CHECK(feed_all(&p, pkt, n, &at) == FT_PACKET);
    CHECK(at == n - 1 && p.len == n && memcmp(p.buf, pkt, n) == 0);
    CHECK(ft_id(p.buf) == 3 && ft_instr(p.buf) == FT_READ);
}

static void test_parser_skips_noise_and_extra_header(void) {
    const uint8_t noise[] = {0x12, 0xFF, 0x00, 0xFF, 0xFF, 0xFF};  // 쓰레기 + 머리 FF 세 개
    uint8_t pkt[FT_MAX_PACKET];
    size_t n = ft_build_read(pkt, 2, 56, 2);
    ft_parser_t p;
    ft_parser_reset(&p);
    CHECK(feed_all(&p, noise, sizeof(noise), NULL) == FT_NONE);
    CHECK(feed_all(&p, pkt + 2, n - 2, NULL) == FT_PACKET);  // 머리는 noise 끝의 FF FF 가 대신함
    CHECK(ft_id(p.buf) == 2);
}

static void test_parser_bad_checksum_then_next(void) {
    uint8_t pkt[FT_MAX_PACKET];
    size_t n = ft_build_read(pkt, 1, 56, 2);
    pkt[n - 1] ^= 0x55;
    ft_parser_t p;
    ft_parser_reset(&p);
    CHECK(feed_all(&p, pkt, n, NULL) == FT_BAD);
    size_t m = ft_build_read(pkt, 1, 56, 2);
    CHECK(feed_all(&p, pkt, m, NULL) == FT_PACKET);  // 다음 패킷은 정상으로 받음
}

static void test_parser_two_packets_back_to_back(void) {
    uint8_t a[FT_MAX_PACKET], b[FT_MAX_PACKET], both[2 * FT_MAX_PACKET];
    size_t na = ft_build_read(a, 1, 56, 2), nb = ft_build_read(b, 2, 56, 2);
    memcpy(both, a, na);
    memcpy(both + na, b, nb);
    ft_parser_t p;
    ft_parser_reset(&p);
    int got = 0;
    for (size_t i = 0; i < na + nb; i++) {
        if (ft_feed(&p, both[i]) == FT_PACKET) got = got * 10 + ft_id(p.buf);
    }
    CHECK(got == 12);
}

static void test_parser_bad_length(void) {
    const uint8_t bad[] = {0xFF, 0xFF, 0x01, 0x01};  // LEN 1 은 불가능
    ft_parser_t p;
    ft_parser_reset(&p);
    CHECK(feed_all(&p, bad, sizeof(bad), NULL) == FT_BAD);
}

static void test_read_only_instr(void) {
    CHECK(ft_is_read_only(FT_PING) && ft_is_read_only(FT_READ) && ft_is_read_only(FT_SYNC_READ));
    CHECK(!ft_is_read_only(FT_WRITE) && !ft_is_read_only(FT_SYNC_WRITE) && !ft_is_read_only(FT_REG_WRITE));
    CHECK(!ft_is_read_only(FT_ACTION) && !ft_is_read_only(FT_RESET));
    CHECK(!ft_is_read_only(0x55));  // 모르는 명령 = 쓰기로 봄
}

static void test_parse_status(void) {
    // 모터 1 응답: 오류 0, 위치 0x0800
    uint8_t st[] = {0xFF, 0xFF, 0x01, 0x04, 0x00, 0x00, 0x08, 0};
    st[7] = ft_checksum(&st[2], 5);
    uint8_t id, err;
    const uint8_t *prm;
    size_t np;
    CHECK(ft_parse_status(st, sizeof(st), &id, &err, &prm, &np));
    CHECK(id == 1 && err == 0 && np == 2 && prm[0] == 0x00 && prm[1] == 0x08);
    st[7] ^= 1;
    CHECK(!ft_parse_status(st, sizeof(st), &id, &err, &prm, &np));
}

// ---------------- 정지 상태 ----------------
static estop_inputs_t in_at(uint32_t t, bool button_open, bool danger) {
    estop_inputs_t in = {.button_open = button_open, .danger = danger, .now_ms = t};
    return in;
}

static void test_button_stops_and_latches(void) {
    estop_t s;
    estop_init(&s, false, 0);
    estop_inputs_t in = in_at(1000, false, false);
    CHECK(!estop_update(&s, &in) && s.state == ESTOP_RUN);
    in = in_at(1010, true, false);
    CHECK(estop_update(&s, &in));  // 새로 STOP
    CHECK(s.state == ESTOP_STOP && (s.reasons & REASON_BUTTON) && s.since_ms == 1010);
    CHECK(!estop_update(&s, &in));  // 이미 STOP → 새로 아님
    in = in_at(1100, false, false);  // 버튼을 돌려도 저절로 안 풀림
    estop_update(&s, &in);
    CHECK(s.state == ESTOP_STOP);
}

static void test_release_needs_settled_button(void) {
    estop_t s;
    estop_init(&s, false, 0);
    estop_inputs_t in = in_at(1000, true, false);
    estop_update(&s, &in);
    CHECK(!estop_release(&s, &in));  // 버튼이 아직 눌려 있음
    in = in_at(2000, false, false);
    estop_update(&s, &in);           // 2000 에 돌아옴
    in = in_at(2100, false, false);
    estop_update(&s, &in);
    CHECK(estop_blocking(&s, &in) == REASON_BUTTON);  // 200ms 안 됨
    CHECK(!estop_release(&s, &in));
    in = in_at(2250, false, false);
    estop_update(&s, &in);
    CHECK(estop_release(&s, &in) && s.state == ESTOP_RUN && s.reasons == 0);
}

static void test_danger_blocks_release(void) {
    estop_t s;
    estop_init(&s, false, 0);
    estop_inputs_t in = in_at(1000, false, true);
    CHECK(estop_update(&s, &in) && (s.reasons & REASON_DANGER));
    CHECK(!estop_release(&s, &in));
    in = in_at(1500, false, false);
    estop_update(&s, &in);
    CHECK(estop_release(&s, &in));
}

static void test_host_stop_cannot_release_itself(void) {
    estop_t s;
    estop_init(&s, false, 0);
    CHECK(estop_trigger(&s, REASON_HOST, 500));
    CHECK(!estop_trigger(&s, REASON_HOST, 600));  // 두 번째는 새로 아님
    estop_inputs_t in = in_at(1000, false, false);
    CHECK(estop_release(&s, &in));  // 사람이 버튼을 누르면 풀림 (노트북 원인은 지금 조건이 아님)
}

// 실험용 원격 풀기: 위험 신호 · 노트북 STOP 만, 원인이 사라진 뒤에만
static void test_remote_release_only_danger_or_host(void) {
    estop_t s;
    estop_init(&s, false, 0);
    estop_inputs_t in = in_at(1000, false, true);
    estop_update(&s, &in);                    // 위험 신호로 정지
    CHECK(!estop_remote_release(&s, &in));    // 위험 신호가 아직 있음
    in = in_at(1100, false, false);
    estop_update(&s, &in);
    CHECK(estop_remote_release(&s, &in) && s.state == ESTOP_RUN && s.reasons == 0);
    CHECK(!estop_remote_release(&s, &in));    // RUN 이면 아무것도 안 함

    estop_init(&s, false, 0);
    CHECK(estop_trigger(&s, REASON_HOST, 500));  // 노트북 STOP (실험 설정 바꿀 때)
    in = in_at(1000, false, false);
    CHECK(estop_remote_release(&s, &in));
}

static void test_remote_release_refuses_button_heartbeat_watchdog(void) {
    estop_t s;
    estop_init(&s, false, 0);
    estop_inputs_t in = in_at(1000, true, false);
    estop_update(&s, &in);  // 비상 정지 버튼
    in = in_at(2000, false, false);
    estop_update(&s, &in);
    in = in_at(3000, false, false);  // 버튼이 돌아오고 충분히 지남 → 실물 버튼이면 풀림
    CHECK(!estop_remote_release(&s, &in) && s.state == ESTOP_STOP);
    CHECK(estop_release(&s, &in));

    estop_init(&s, false, 0);
    estop_trigger(&s, REASON_DANGER, 100);
    estop_trigger(&s, REASON_BUTTON, 150);  // 위험 신호 + 버튼이 함께 → 버튼 원인이 있으면 거부
    in = in_at(1000, false, false);
    CHECK(!estop_remote_release(&s, &in));

    estop_init(&s, true, 0);  // 워치독 재시작
    in = in_at(1000, false, false);
    CHECK(!estop_remote_release(&s, &in));

    estop_init(&s, false, 0);
    estop_trigger(&s, REASON_HEARTBEAT, 100);
    CHECK(!estop_remote_release(&s, &in));
}

static void test_heartbeat(void) {
    estop_t s;
    estop_init(&s, false, 0);
    estop_set_hb_timeout(&s, 300, 0);
    estop_inputs_t in = in_at(5000, false, false);
    CHECK(!estop_update(&s, &in));  // heartbeat 를 받기 전에는 검사 안 함
    estop_heartbeat(&s, 5000);
    in = in_at(5200, false, false);
    CHECK(!estop_update(&s, &in));
    in = in_at(5301, false, false);
    CHECK(estop_update(&s, &in) && (s.reasons & REASON_HEARTBEAT));
    CHECK(!estop_release(&s, &in));  // 아직 끊김
    estop_heartbeat(&s, 5400);
    in = in_at(5450, false, false);
    CHECK(estop_release(&s, &in));
    estop_set_hb_timeout(&s, 0, 5450);  // 끄면 검사 안 함
    in = in_at(99999, false, false);
    CHECK(!estop_update(&s, &in));
}

static void test_watchdog_boot_starts_stopped(void) {
    estop_t s;
    estop_init(&s, true, 10);
    CHECK(s.state == ESTOP_STOP && s.reasons == REASON_WATCHDOG);
    estop_inputs_t in = in_at(1000, false, false);
    CHECK(estop_release(&s, &in));
}

static void test_reason_text(void) {
    char buf[64];
    CHECK(strcmp(estop_reason_text(REASON_BUTTON | REASON_DANGER, buf, sizeof(buf)), "BUTTON|DANGER") == 0);
    CHECK(strcmp(estop_reason_text(0, buf, sizeof(buf)), "NONE") == 0);
}

// ---------------- 정지 경로 비교 실험 (#194) ----------------
static size_t make_status(uint8_t *out, uint8_t id, const uint8_t *prm, size_t np) {
    out[0] = out[1] = FT_HEADER;
    out[2] = id;
    out[3] = (uint8_t)(np + 2);
    out[4] = 0;  // ERR
    memcpy(&out[5], prm, np);
    out[5 + np] = ft_checksum(&out[2], 3 + np);
    return 6 + np;
}

static void test_build_sync_read(void) {
    uint8_t out[FT_MAX_PACKET];
    const uint8_t ids[6] = {1, 2, 3, 4, 5, 6};
    size_t n = ft_build_sync_read(out, FT_ADDR_PRESENT_POSITION, 2, ids, 6);
    // FF FF FE LEN=8+2 82 38 02 01..06 CHK
    const uint8_t want[] = {0xFF, 0xFF, 0xFE, 0x0A, 0x82, 0x38, 0x02, 1, 2, 3, 4, 5, 6};
    CHECK(n == sizeof(want) + 1);
    CHECK(memcmp(out, want, sizeof(want)) == 0);
    CHECK(out[n - 1] == ft_checksum(&out[2], n - 3));
    // 파서가 받아들이고, 읽기 명령이라 정지 중에도 넘어간다
    ft_parser_t p;
    ft_parser_reset(&p);
    CHECK(feed_all(&p, out, n, NULL) == FT_PACKET);
    CHECK(ft_is_read_only(ft_instr(p.buf)));
    CHECK(ft_build_sync_read(out, 56, 2, ids, 0) == 0);  // 모터 0개는 만들지 않음
}

static void test_bench_cmd(void) {
    bench_cfg_t c;
    char r[96];
    bench_cfg_default(&c);
    CHECK(!c.observe && !c.sync_read && !c.hold_cached && c.parallel);  // 기본 = 평소 동작 (두 팔 함께)
    CHECK(bench_cmd(&c, "BENCH", r, sizeof(r)));
    CHECK(strcmp(r, "BENCH observe=0 read=SEQ hold=A order=PAR\n") == 0);
    CHECK(bench_cmd(&c, "BENCH OBSERVE 1", r, sizeof(r)) && c.observe);
    CHECK(bench_cmd(&c, "BENCH READ SYNC", r, sizeof(r)) && c.sync_read);
    CHECK(bench_cmd(&c, "BENCH HOLD C", r, sizeof(r)) && c.hold_cached);
    CHECK(strcmp(r, "OK BENCH observe=1 read=SYNC hold=C order=PAR\n") == 0);
    CHECK(bench_cmd(&c, "BENCH ORDER SEQ", r, sizeof(r)) && !c.parallel);
    CHECK(strcmp(r, "OK BENCH observe=1 read=SYNC hold=C order=SEQ\n") == 0);
    CHECK(bench_cmd(&c, "BENCH ORDER X", r, sizeof(r)) && strncmp(r, "ERR", 3) == 0 && !c.parallel);
    CHECK(bench_cmd(&c, "BENCH HOLD X", r, sizeof(r)) && strncmp(r, "ERR", 3) == 0 && c.hold_cached);  // 그대로
    CHECK(bench_cmd(&c, "BENCH DEFAULT", r, sizeof(r)) && !c.observe && !c.sync_read && !c.hold_cached &&
          c.parallel);
    CHECK(!bench_cmd(&c, "BENCHX", r, sizeof(r)));  // 다른 명령은 안 받음
    CHECK(!bench_cmd(&c, "STOP", r, sizeof(r)));
}

static void test_goal_write_detect(void) {
    uint8_t out[FT_MAX_PACKET];
    const uint8_t ids[2] = {1, 2}, data[4] = {0, 8, 0, 8};
    size_t n = ft_build_sync_write(out, FT_ADDR_GOAL_POSITION, 2, ids, data, 2);
    CHECK(bench_is_goal_write(out, n));
    n = ft_build_sync_write(out, FT_ADDR_TORQUE_ENABLE, 1, ids, data, 2);
    CHECK(!bench_is_goal_write(out, n));  // 토크 쓰기는 정지 명령이 아님
    n = ft_build_read(out, 1, FT_ADDR_GOAL_POSITION, 2);
    CHECK(!bench_is_goal_write(out, n));
}

static void test_poscache_from_read(void) {
    poscache_t pc;
    poscache_reset(&pc);
    uint8_t req[FT_MAX_PACKET], st[16], v[2];
    uint32_t age;
    CHECK(!poscache_get(&pc, 3, v, 0, NULL));
    size_t n = ft_build_read(req, 3, FT_ADDR_PRESENT_POSITION, 2);
    poscache_host(&pc, req, n);
    CHECK(!poscache_status(&pc, req, n, 100));  // 기판이 되돌려 준 요청은 답이 아님
    const uint8_t pos[2] = {0x34, 0x08};
    size_t m = make_status(st, 3, pos, 2);
    CHECK(poscache_status(&pc, st, m, 1000));
    CHECK(poscache_get(&pc, 3, v, 1500, &age) && v[0] == 0x34 && v[1] == 0x08 && age == 500);
    // 같은 답이 또 와도 (기다리지 않던 것) 저장하지 않음
    const uint8_t pos2[2] = {0x00, 0x01};
    m = make_status(st, 3, pos2, 2);
    CHECK(!poscache_status(&pc, st, m, 2000));
    CHECK(poscache_get(&pc, 3, v, 2000, NULL) && v[0] == 0x34);
}

static void test_poscache_ignores_other_reads(void) {
    poscache_t pc;
    poscache_reset(&pc);
    uint8_t req[FT_MAX_PACKET], st[16], v[2];
    size_t n = ft_build_read(req, 2, FT_ADDR_GOAL_POSITION, 2);  // 목표 위치 읽기 = 현재 위치 아님
    poscache_host(&pc, req, n);
    const uint8_t pos[2] = {1, 2};
    size_t m = make_status(st, 2, pos, 2);
    CHECK(!poscache_status(&pc, st, m, 10));
    CHECK(!poscache_get(&pc, 2, v, 10, NULL));
    n = ft_build_read(req, 2, FT_ADDR_PRESENT_POSITION, 1);  // 1 바이트 읽기도 아님
    poscache_host(&pc, req, n);
    CHECK(!poscache_status(&pc, st, m, 10));
}

static void test_poscache_from_sync_read(void) {
    poscache_t pc;
    poscache_reset(&pc);
    uint8_t req[FT_MAX_PACKET], st[16], v[2];
    const uint8_t ids[6] = {1, 2, 3, 4, 5, 6};
    size_t n = ft_build_sync_read(req, FT_ADDR_PRESENT_POSITION, 2, ids, 6);
    poscache_host(&pc, req, n);
    for (uint8_t id = 1; id <= 6; id++) {
        const uint8_t pos[2] = {id, (uint8_t)(id + 10)};
        size_t m = make_status(st, id, pos, 2);
        CHECK(poscache_status(&pc, st, m, id));
    }
    CHECK(poscache_get(&pc, 6, v, 6, NULL) && v[0] == 6 && v[1] == 16);
    CHECK(!poscache_get(&pc, 7, v, 6, NULL));
    // 다른 쓰기 명령은 기다림을 지우지 않는다 (읽기 요청만 바꿈)
    poscache_host(&pc, req, n);
    uint8_t w[FT_MAX_PACKET];
    const uint8_t d[2] = {0, 8};
    size_t k = ft_build_sync_write(w, FT_ADDR_GOAL_POSITION, 2, ids, d, 1);
    poscache_host(&pc, w, k);
    const uint8_t pos[2] = {9, 9};
    size_t m = make_status(st, 4, pos, 2);
    CHECK(poscache_status(&pc, st, m, 50));
    poscache_set(&pc, 9, pos, 0);  // 범위 밖 ID 는 무시
    CHECK(!poscache_get(&pc, 9, v, 0, NULL));
}

// ---------------- 팔 세우기 진행 (hold.c) — 가짜 서보 버스 ----------------
// 시간은 가짜 시계 g_now (µs). 바퀴마다 STEP_US 씩 간다. 1Mbps = 바이트당 10µs.
#define STEP_US 5
#define BYTE_US 10
#define REPLY_US 100  // 서보가 요청을 받고 답을 시작할 때까지
static uint32_t g_now;
static uint32_t fake_now(void) { return g_now; }
static void fake_tick(void) { g_now += STEP_US; }

typedef struct {
    bool present;          // 기판이 연결돼 있나 (없으면 아무 답 없음)
    bool sync_ok;          // SYNC_READ 에 답하나
    bool echo;             // 기판이 보낸 바이트를 되돌려 주나
    uint16_t pos[7];       // [id] = 현재 위치
    uint32_t busy_until;   // 이때까지 버스가 바쁨 (지나가던 주고받기)
    uint8_t rx[512];       // 받을 바이트
    uint32_t rx_at[512];   // 그 바이트를 받을 수 있는 시각
    size_t rx_head, rx_n;
    uint32_t tx_end;       // 보낸 바이트가 선으로 다 나가는 시각
    uint8_t last[FT_MAX_PACKET];  // 마지막으로 보낸 패킷
    size_t last_n, sends, pumps;
} fake_bus_t;

static void fake_reset(fake_bus_t *b) {
    memset(b, 0, sizeof(*b));
    b->present = b->sync_ok = b->echo = true;
    for (int id = 1; id <= 6; id++) b->pos[id] = (uint16_t)(2000 + id);
}

static void fake_put(fake_bus_t *b, const uint8_t *p, size_t n, uint32_t at) {
    for (size_t i = 0; i < n && b->rx_n < sizeof(b->rx); i++, b->rx_n++) {
        b->rx[b->rx_n] = p[i];
        b->rx_at[b->rx_n] = at + (uint32_t)i * BYTE_US;
    }
}

static void fake_status(fake_bus_t *b, uint8_t id, uint32_t at) {
    uint8_t st[8] = {0xFF, 0xFF, id, 4, 0, (uint8_t)(b->pos[id] & 0xFF), (uint8_t)(b->pos[id] >> 8), 0};
    st[7] = ft_checksum(&st[2], 5);
    fake_put(b, st, 8, at);
}

static void fake_send(void *ctx, const uint8_t *p, size_t n) {
    fake_bus_t *b = ctx;
    memcpy(b->last, p, n);
    b->last_n = n;
    b->sends++;
    uint32_t start = b->tx_end > g_now ? b->tx_end : g_now;
    b->tx_end = start + (uint32_t)n * BYTE_US;
    if (!b->present) return;
    if (b->echo) fake_put(b, p, n, start);
    uint32_t at = b->tx_end + REPLY_US;
    if (p[4] == FT_READ && p[2] >= 1 && p[2] <= 6) {
        fake_status(b, p[2], at);
    } else if (p[4] == FT_SYNC_READ && b->sync_ok) {
        for (size_t i = 7; i < n - 1; i++, at += 8 * BYTE_US) fake_status(b, p[i], at);
    }
}

static int fake_getb(void *ctx) {
    fake_bus_t *b = ctx;
    if (b->rx_head >= b->rx_n || b->rx_at[b->rx_head] > g_now) return -1;
    return b->rx[b->rx_head++];
}
static bool fake_quiet(void *ctx, uint32_t t) { return t >= ((fake_bus_t *)ctx)->busy_until; }
static bool fake_tx_done(void *ctx) { return g_now >= ((fake_bus_t *)ctx)->tx_end; }
static void fake_pump(void *ctx) { ((fake_bus_t *)ctx)->pumps++; }
static const hold_io_t FAKE_IO = {fake_send, fake_getb, fake_quiet, fake_tx_done, fake_pump};
static const uint8_t IDS6[6] = {1, 2, 3, 4, 5, 6};

static void setup_arms(hold_t *h, fake_bus_t *b, poscache_t *pc, bool sync_read, bool cached) {
    for (int i = 0; i < 2; i++) {
        poscache_reset(&pc[i]);
        h[i] = (hold_t){.io = &FAKE_IO, .ctx = &b[i], .cache = &pc[i], .ids = IDS6, .n_ids = 6,
                        .sync_read = sync_read, .hold_cached = cached};
    }
}

// 마지막으로 보낸 패킷이 "목표 위치 = 지금 위치" SYNC_WRITE 인가
static bool sent_hold_of(const fake_bus_t *b, int n_motors) {
    const uint8_t *p = b->last;
    if (b->last_n != (size_t)(8 + 3 * n_motors) || p[4] != FT_SYNC_WRITE || p[5] != FT_ADDR_GOAL_POSITION) return false;
    for (int k = 0; k < n_motors; k++) {
        uint8_t id = p[7 + 3 * k];
        if (p[8 + 3 * k] != (b->pos[id] & 0xFF) || p[9 + 3 * k] != (b->pos[id] >> 8)) return false;
    }
    return true;
}

static void test_hold_seq_read_writes_current(void) {
    hold_t h[2];
    fake_bus_t b[2];
    poscache_t pc[2];
    for (int order = 0; order < 2; order++) {
        fake_reset(&b[0]);
        fake_reset(&b[1]);
        setup_arms(h, b, pc, false, false);
        g_now = 1000;
        hold_run(h, 2, order == 1, fake_now, fake_tick);
        for (int i = 0; i < 2; i++) {
            CHECK(h[i].ok == 6 && !h[i].cached);
            CHECK(sent_hold_of(&b[i], 6));
            CHECK(b[i].sends == 7);                    // READ 6 + 정지 1
            CHECK(h[i].t_idle <= h[i].t_read && h[i].t_read <= h[i].t1);
            CHECK(h[i].t1 >= b[i].tx_end);             // 끝 = 선으로 다 나간 뒤
            uint8_t v[2];
            CHECK(poscache_get(&pc[i], 6, v, g_now, NULL) && v[0] == (2006 & 0xFF));  // 읽은 값은 저장소에도
        }
    }
}

static void test_hold_order_seq_vs_par(void) {
    hold_t h[2];
    fake_bus_t b[2];
    poscache_t pc[2];
    // 차례로: 팔 2 는 팔 1 이 끝난 뒤 시작
    fake_reset(&b[0]);
    fake_reset(&b[1]);
    setup_arms(h, b, pc, false, false);
    g_now = 1000;
    hold_run(h, 2, false, fake_now, fake_tick);
    CHECK(h[1].t_idle >= h[0].t1);
    uint32_t seq_arm2 = h[1].t1 - 1000;
    // 함께: 두 팔이 거의 같이 끝남, 팔 2 가 더 빨리 섬
    fake_reset(&b[0]);
    fake_reset(&b[1]);
    setup_arms(h, b, pc, false, false);
    g_now = 1000;
    hold_run(h, 2, true, fake_now, fake_tick);
    uint32_t par_arm2 = h[1].t1 - 1000;
    uint32_t gap = h[1].t1 > h[0].t1 ? h[1].t1 - h[0].t1 : h[0].t1 - h[1].t1;
    CHECK(gap <= 4 * STEP_US);
    CHECK(par_arm2 * 3 < seq_arm2 * 2);  // 함께가 차례로보다 확실히 빠름
}

static void test_hold_missing_board(void) {
    hold_t h[2];
    fake_bus_t b[2];
    poscache_t pc[2];
    for (int sync = 0; sync < 2; sync++) {
        // 팔 1 기판 없음, 차례로 → 팔 2 는 팔 1 의 응답 기다림(모터마다 3ms)만큼 늦다
        fake_reset(&b[0]);
        fake_reset(&b[1]);
        b[0].present = false;
        setup_arms(h, b, pc, sync == 1, false);
        g_now = 1000;
        hold_run(h, 2, false, fake_now, fake_tick);
        CHECK(h[0].ok == 0 && b[0].sends == (sync ? 1u : 6u));  // 읽기만 보내고 정지 쓰기는 안 보냄
        CHECK(h[1].ok == 6 && sent_hold_of(&b[1], 6));
        uint32_t wait_one = sync ? HOLD_SYNC_READ_TIMEOUT_US : 6 * HOLD_READ_TIMEOUT_US;
        CHECK(h[1].t1 - 1000 > wait_one);
        // 함께 → 팔 2 는 팔 1 을 기다리지 않는다
        fake_reset(&b[0]);
        fake_reset(&b[1]);
        b[0].present = false;
        setup_arms(h, b, pc, sync == 1, false);
        g_now = 1000;
        hold_run(h, 2, true, fake_now, fake_tick);
        CHECK(h[0].ok == 0 && h[1].ok == 6);
        CHECK(h[1].t1 - 1000 < HOLD_READ_TIMEOUT_US);
        CHECK(h[0].t1 - 1000 > wait_one - STEP_US);  // 빠진 쪽은 기다림이 끝나야 끝
    }
}

static void test_hold_sync_read(void) {
    hold_t h[2];
    fake_bus_t b[2];
    poscache_t pc[2];
    fake_reset(&b[0]);
    fake_reset(&b[1]);
    b[1].echo = false;
    setup_arms(h, b, pc, true, false);
    g_now = 1000;
    hold_run(h, 2, true, fake_now, fake_tick);
    for (int i = 0; i < 2; i++) CHECK(h[i].ok == 6 && b[i].sends == 2 && sent_hold_of(&b[i], 6));  // SYNC_READ 1 + 정지 1
    // SYNC_READ 를 모르는 서보 → 기다림 뒤 아무것도 못 세움 (A 로 SEQ 를 쓰라는 뜻)
    fake_reset(&b[0]);
    fake_reset(&b[1]);
    b[0].sync_ok = b[1].sync_ok = false;
    setup_arms(h, b, pc, true, false);
    g_now = 1000;
    hold_run(h, 2, true, fake_now, fake_tick);
    CHECK(h[0].ok == 0 && h[1].ok == 0);
    CHECK(h[0].t1 - 1000 >= HOLD_SYNC_READ_TIMEOUT_US);
}

static void test_hold_cached_and_fallback(void) {
    hold_t h[2];
    fake_bus_t b[2];
    poscache_t pc[2];
    fake_reset(&b[0]);
    fake_reset(&b[1]);
    setup_arms(h, b, pc, false, true);
    // 팔 1 은 6개 모두 저장돼 있음 (저장값 = 1500, 지금 위치와 다름), 팔 2 는 5개뿐
    const uint8_t old[2] = {0xDC, 0x05};
    for (uint8_t id = 1; id <= 6; id++) poscache_set(&pc[0], id, old, 400);
    for (uint8_t id = 1; id <= 5; id++) poscache_set(&pc[1], id, old, 400);
    g_now = 1000;
    hold_run(h, 2, true, fake_now, fake_tick);
    CHECK(h[0].cached && h[0].ok == 6 && b[0].sends == 1);  // 읽기 없이 쓰기 하나
    CHECK(b[0].last[8] == 0xDC && b[0].last[9] == 0x05);  // 저장값으로 씀
    CHECK(h[0].age_max >= 600 && h[0].t_read == h[0].t_idle);
    CHECK(!h[1].cached && h[1].ok == 6 && b[1].sends == 7 && sent_hold_of(&b[1], 6));  // A 로 물러남
}

static void test_hold_waits_for_quiet_bus(void) {
    hold_t h[2];
    fake_bus_t b[2];
    poscache_t pc[2];
    fake_reset(&b[0]);
    fake_reset(&b[1]);
    b[0].busy_until = 3000;     // 팔 1 버스는 2ms 동안 바쁨
    b[1].busy_until = 1000000;  // 팔 2 버스는 계속 바쁨 → 최대 기다림 뒤 그냥 보냄
    setup_arms(h, b, pc, false, false);
    g_now = 1000;
    hold_run(h, 2, true, fake_now, fake_tick);
    CHECK(h[0].t_idle >= 3000 && h[0].t_idle < 3000 + 2 * STEP_US && b[0].pumps > 0);
    CHECK(h[1].t_idle - 1000 > HOLD_IDLE_MAX_US && h[1].t_idle - 1000 <= HOLD_IDLE_MAX_US + 2 * STEP_US);
    CHECK(h[0].ok == 6 && h[1].ok == 6);
    CHECK(h[0].t1 < h[1].t_idle);  // 팔 1 은 팔 2 의 기다림과 상관없이 먼저 섬
}

// 팔 포트 응답 보내기 (usb_fwd.h): 기다리지 않음 · 오래 조용했다가 온 요청이면 옛 응답 비움
// 노트북에 알리는 3가지 상태: 눌림(STOP ready=0) → 재시작 대기(STOP ready=1) → RUN
static void test_ready_three_states(void) {
    estop_t s;
    estop_init(&s, false, 0);
    estop_inputs_t in = in_at(1000, false, false);
    CHECK(!estop_ready(&s, &in));             // RUN 이면 ready 아님
    in = in_at(1010, true, false);
    estop_update(&s, &in);
    CHECK(!estop_ready(&s, &in));             // ① 눌림
    in = in_at(2000, false, false);
    estop_update(&s, &in);                    // 버튼을 돌림
    CHECK(!estop_ready(&s, &in));             // 200ms 흔들림 거르는 중 → 아직 ①
    in = in_at(2199, false, false);
    estop_update(&s, &in);
    CHECK(!estop_ready(&s, &in));
    in = in_at(2200, false, false);
    estop_update(&s, &in);
    CHECK(estop_ready(&s, &in));              // ② 재시작 대기 (풀기 조건과 같은 때)
    CHECK(estop_blocking(&s, &in) == 0);
    in = in_at(2300, true, false);            // 다시 누르면 ① 로
    estop_update(&s, &in);
    CHECK(!estop_ready(&s, &in));
    in = in_at(2400, false, false);
    estop_update(&s, &in);
    in = in_at(2600, false, false);
    estop_update(&s, &in);
    CHECK(estop_ready(&s, &in));
    CHECK(estop_release(&s, &in));            // ③ RUN
    CHECK(!estop_ready(&s, &in));
}

// 버튼이 아닌 원인(노트북 STOP · 워치독)은 처음부터 재시작 대기, 위험 신호는 사라져야 대기
static void test_ready_other_reasons(void) {
    estop_t s;
    estop_init(&s, false, 0);
    estop_inputs_t in = in_at(1000, false, false);
    estop_trigger(&s, REASON_HOST, 1000);
    CHECK(estop_ready(&s, &in));
    estop_init(&s, true, 0);                  // 워치독 재시작
    CHECK(s.state == ESTOP_STOP && estop_ready(&s, &in));
    estop_init(&s, false, 0);
    in = in_at(1000, false, true);
    estop_update(&s, &in);
    CHECK(!estop_ready(&s, &in));             // 위험 신호가 남아 있음
    in = in_at(1100, false, false);
    CHECK(estop_ready(&s, &in));
}

static void test_usb_fwd(void) {
    CHECK(usb_fwd_fit(10, 1024) == 10);   // 자리가 넉넉하면 다 씀
    CHECK(usb_fwd_fit(64, 20) == 20);     // 모자라면 남은 자리까지만 (나머지는 버림)
    CHECK(usb_fwd_fit(64, 0) == 0);       // 자리가 없으면 0 — 기다리지 않음
    CHECK(usb_fwd_should_clear(false, 1000, 0));                         // 처음 요청
    CHECK(!usb_fwd_should_clear(true, 1000 + 50000, 1000));              // 50ms 뒤 (평소 20Hz)
    CHECK(!usb_fwd_should_clear(true, 1000 + USB_FWD_IDLE_CLEAR_US, 1000));  // 딱 경계는 안 비움
    CHECK(usb_fwd_should_clear(true, 1000 + USB_FWD_IDLE_CLEAR_US + 1, 1000));
    CHECK(!usb_fwd_should_clear(true, 100, 0xFFFFFF00u));                // 32비트 시계가 넘어가도 짧은 간격
}

int main(void) {
    test_build_read();
    test_build_sync_write();
    test_parser_round_trip();
    test_parser_skips_noise_and_extra_header();
    test_parser_bad_checksum_then_next();
    test_parser_two_packets_back_to_back();
    test_parser_bad_length();
    test_read_only_instr();
    test_parse_status();
    test_button_stops_and_latches();
    test_release_needs_settled_button();
    test_danger_blocks_release();
    test_host_stop_cannot_release_itself();
    test_remote_release_only_danger_or_host();
    test_remote_release_refuses_button_heartbeat_watchdog();
    test_heartbeat();
    test_watchdog_boot_starts_stopped();
    test_reason_text();
    test_build_sync_read();
    test_bench_cmd();
    test_goal_write_detect();
    test_poscache_from_read();
    test_poscache_ignores_other_reads();
    test_poscache_from_sync_read();
    test_hold_seq_read_writes_current();
    test_hold_order_seq_vs_par();
    test_hold_missing_board();
    test_hold_sync_read();
    test_hold_cached_and_fallback();
    test_hold_waits_for_quiet_bus();
    test_usb_fwd();
    test_ready_three_states();
    test_ready_other_reasons();
    printf("%d checks, %d failed\n", checks, fails);
    return fails ? 1 : 0;
}
