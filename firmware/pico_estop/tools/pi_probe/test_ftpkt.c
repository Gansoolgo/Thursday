// ftpkt 시험 — 기대 바이트는 tools/stop_bench.py 가 만든 값 (12/09 생성).
//   gcc -std=c11 -Wall -Wextra -Werror -o test_ftpkt test_ftpkt.c ftpkt.c && ./test_ftpkt
#include <stdio.h>
#include <string.h>

#include "ftpkt.h"

static int fails;
#define CHECK(c)                                                  \
    do {                                                          \
        if (!(c)) {                                               \
            printf("FAIL %s:%d  %s\n", __FILE__, __LINE__, #c);   \
            fails++;                                              \
        }                                                         \
    } while (0)

static const uint8_t IDS[6] = {1, 2, 3, 4, 5, 6};

static void test_sync_read_matches_python(void) {
    // sb.sync_read_packet([1..6], 56, 2)
    const uint8_t want[] = {0xff, 0xff, 0xfe, 0x0a, 0x82, 0x38, 0x02, 1, 2, 3, 4, 5, 6, 0x26};
    uint8_t out[32];
    size_t n = ft_sync_read(out, sizeof out, IDS, 6, FT_ADDR_PRESENT, 2);
    CHECK(n == sizeof want);
    CHECK(memcmp(out, want, sizeof want) == 0);
}

static void test_hold_matches_python_and_clamps(void) {
    // sb.hold_packet({1:2048, 2:0, 3:4095, 4:5000, 5:-3, 6:1234}) — 5000 → 4095, -3 → 0
    const uint8_t want[] = {0xff, 0xff, 0xfe, 0x16, 0x83, 0x2a, 0x02, 0x01, 0x00, 0x08, 0x02, 0x00, 0x00, 0x03,
                            0xff, 0x0f, 0x04, 0xff, 0x0f, 0x05, 0x00, 0x00, 0x06, 0xd2, 0x04, 0x2d};
    const uint16_t pos[6] = {2048, 0, 4095, 5000, 0, 1234};  // C 쪽은 부호 없음 → 음수는 부르는 쪽이 0 으로
    uint8_t out[64];
    size_t n = ft_hold(out, sizeof out, IDS, pos, 6);
    CHECK(n == sizeof want);
    CHECK(memcmp(out, want, sizeof want) == 0);
}

static void test_small_buffer_returns_zero(void) {
    uint8_t out[10];
    CHECK(ft_sync_read(out, sizeof out, IDS, 6, FT_ADDR_PRESENT, 2) == 0);
    const uint16_t pos[6] = {0};
    CHECK(ft_hold(out, sizeof out, IDS, pos, 6) == 0);
}

static size_t status(uint8_t *out, uint8_t id, uint16_t v) {
    out[0] = 0xff;
    out[1] = 0xff;
    out[2] = id;
    out[3] = 4;
    out[4] = 0;
    out[5] = (uint8_t)(v & 0xff);
    out[6] = (uint8_t)(v >> 8);
    out[7] = ft_checksum(out + 2, 5);
    return 8;
}

static void test_parse_skips_echo_noise_and_bad_checksum(void) {
    uint8_t req[32];
    size_t rl = ft_sync_read(req, sizeof req, IDS, 6, FT_ADDR_PRESENT, 2);
    uint8_t buf[256];
    size_t len = 0;
    buf[len++] = 0x00;  // 잡음
    memcpy(buf + len, req, rl);  // 기판이 되돌려 준 요청
    len += rl;
    for (uint8_t id = 1; id <= 6; id++) len += status(buf + len, id, (uint16_t)(1000 + id));
    buf[len - 1] ^= 0x55;  // 6번 체크섬 망가뜨림
    uint16_t pos[6] = {0};
    bool got[6] = {false};
    size_t c = ft_parse_positions(buf, len, req, rl, IDS, 6, pos, got);
    CHECK(c == 5);
    CHECK(pos[0] == 1001 && pos[4] == 1005);
    CHECK(!got[5]);
}

static void test_parse_partial_then_rest(void) {
    uint8_t buf[64];
    size_t len = status(buf, 3, 2222);
    uint16_t pos[6] = {0};
    bool got[6] = {false};
    CHECK(ft_parse_positions(buf, len - 2, NULL, 0, IDS, 6, pos, got) == 0);  // 덜 옴
    CHECK(ft_parse_positions(buf, len, NULL, 0, IDS, 6, pos, got) == 1);
    CHECK(got[2] && pos[2] == 2222);
}

int main(void) {
    test_sync_read_matches_python();
    test_hold_matches_python_and_clamps();
    test_small_buffer_returns_zero();
    test_parse_skips_echo_noise_and_bad_checksum();
    test_parse_partial_then_rest();
    if (fails) {
        printf("%d 실패\n", fails);
        return 1;
    }
    printf("ftpkt 시험 통과\n");
    return 0;
}
