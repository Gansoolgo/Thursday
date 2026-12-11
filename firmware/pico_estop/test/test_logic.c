// PC 에서 도는 테스트 — 패킷 해석 · 정지 상태 판단 (하드웨어 없음) (#13)
//   cc -std=c11 -Wall -Wextra -I../src test_logic.c ../src/feetech.c ../src/estop_logic.c ../src/bench.c -o test_logic
#include <stdio.h>
#include <string.h>

#include "bench.h"
#include "estop_logic.h"
#include "feetech.h"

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
    CHECK(!c.observe && !c.sync_read && !c.hold_cached);  // 기본 = 평소 동작
    CHECK(bench_cmd(&c, "BENCH", r, sizeof(r)));
    CHECK(strcmp(r, "BENCH observe=0 read=SEQ hold=A\n") == 0);
    CHECK(bench_cmd(&c, "BENCH OBSERVE 1", r, sizeof(r)) && c.observe);
    CHECK(bench_cmd(&c, "BENCH READ SYNC", r, sizeof(r)) && c.sync_read);
    CHECK(bench_cmd(&c, "BENCH HOLD C", r, sizeof(r)) && c.hold_cached);
    CHECK(strcmp(r, "OK BENCH observe=1 read=SYNC hold=C\n") == 0);
    CHECK(bench_cmd(&c, "BENCH HOLD X", r, sizeof(r)) && strncmp(r, "ERR", 3) == 0 && c.hold_cached);  // 그대로
    CHECK(bench_cmd(&c, "BENCH DEFAULT", r, sizeof(r)) && !c.observe && !c.sync_read && !c.hold_cached);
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
    test_heartbeat();
    test_watchdog_boot_starts_stopped();
    test_reason_text();
    test_build_sync_read();
    test_bench_cmd();
    test_goal_write_detect();
    test_poscache_from_read();
    test_poscache_ignores_other_reads();
    test_poscache_from_sync_read();
    printf("%d checks, %d failed\n", checks, fails);
    return fails ? 1 : 0;
}
