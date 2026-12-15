// Feetech STS 패킷 — 해석 · 만들기 (#13). feetech.h 참고.
#include "feetech.h"

#include <string.h>

void ft_parser_reset(ft_parser_t *p) {
    p->len = 0;
    p->need = 0;
}

uint8_t ft_checksum(const uint8_t *from_id, size_t n) {
    unsigned sum = 0;
    for (size_t i = 0; i < n; i++) sum += from_id[i];
    return (uint8_t)(~sum & 0xFF);
}

ft_result_t ft_feed(ft_parser_t *p, uint8_t b) {
    if (p->need != 0 && p->len >= p->need) ft_parser_reset(p);  // 지난 패킷 끝 → 새로

    switch (p->len) {
        case 0:  // 첫 머리
            if (b == FT_HEADER) p->buf[p->len++] = b;
            return FT_NONE;
        case 1:  // 둘째 머리
            if (b == FT_HEADER) {
                p->buf[p->len++] = b;
            } else {
                ft_parser_reset(p);
            }
            return FT_NONE;
        case 2:  // ID. FF 가 하나 더 오면 머리가 길어진 것으로 보고 계속 기다린다
            if (b == FT_HEADER) return FT_NONE;
            p->buf[p->len++] = b;
            return FT_NONE;
        case 3:  // LEN (INSTR + CHK 이 있어야 하니 2 이상)
            p->buf[p->len++] = b;
            if (b < 2 || (size_t)b + 4 > FT_MAX_PACKET) {
                p->need = p->len;
                return FT_BAD;
            }
            p->need = (uint16_t)(b + 4);
            return FT_NONE;
        default:
            p->buf[p->len++] = b;
            if (p->len < p->need) return FT_NONE;
            return ft_checksum(&p->buf[2], p->len - 3) == p->buf[p->len - 1] ? FT_PACKET : FT_BAD;
    }
}

bool ft_is_read_only(uint8_t instr) {
    return instr == FT_PING || instr == FT_READ || instr == FT_SYNC_READ;
}

static size_t finish(uint8_t *out, size_t n_params) {
    // out[2]=ID, out[4]=INSTR, out[5..] = PARAM 이 채워져 있음
    out[0] = FT_HEADER;
    out[1] = FT_HEADER;
    out[3] = (uint8_t)(n_params + 2);
    size_t len = 6 + n_params;
    out[len - 1] = ft_checksum(&out[2], len - 3);
    return len;
}

size_t ft_build_read(uint8_t *out, uint8_t id, uint8_t addr, uint8_t n) {
    out[2] = id;
    out[4] = FT_READ;
    out[5] = addr;
    out[6] = n;
    return finish(out, 2);
}

size_t ft_build_sync_read(uint8_t *out, uint8_t addr, uint8_t n, const uint8_t *ids, size_t count) {
    size_t n_params = 2 + count;
    if (count == 0 || n_params + 2 > 255 || n_params + 6 > FT_MAX_PACKET) return 0;
    out[2] = FT_BROADCAST;
    out[4] = FT_SYNC_READ;
    out[5] = addr;
    out[6] = n;
    for (size_t i = 0; i < count; i++) out[7 + i] = ids[i];
    return finish(out, n_params);
}

size_t ft_build_sync_write(uint8_t *out, uint8_t addr, uint8_t n_per, const uint8_t *ids,
                           const uint8_t *data, size_t count) {
    size_t n_params = 2 + count * (1 + (size_t)n_per);
    if (n_params + 2 > 255 || n_params + 6 > FT_MAX_PACKET) return 0;
    out[2] = FT_BROADCAST;
    out[4] = FT_SYNC_WRITE;
    out[5] = addr;
    out[6] = n_per;
    uint8_t *w = &out[7];
    for (size_t i = 0; i < count; i++) {
        *w++ = ids[i];
        memcpy(w, &data[i * n_per], n_per);
        w += n_per;
    }
    return finish(out, n_params);
}

bool ft_parse_status(const uint8_t *pkt, size_t len, uint8_t *id, uint8_t *err,
                     const uint8_t **params, size_t *n_params) {
    if (len < 6 || pkt[0] != FT_HEADER || pkt[1] != FT_HEADER) return false;
    if ((size_t)pkt[3] + 4 != len) return false;
    if (ft_checksum(&pkt[2], len - 3) != pkt[len - 1]) return false;
    *id = pkt[2];
    *err = pkt[4];
    *params = &pkt[5];
    *n_params = len - 6;
    return true;
}
