#include "ftpkt.h"

#include <string.h>

uint8_t ft_checksum(const uint8_t *from_id, size_t n) {
    unsigned s = 0;
    for (size_t i = 0; i < n; i++) s += from_id[i];
    return (uint8_t)(~s & 0xFF);
}

// FF FF id len instr params chk  (len = params + 2)
static size_t packet(uint8_t *out, size_t cap, uint8_t id, uint8_t instr, const uint8_t *params, size_t np) {
    size_t total = np + 6;
    if (np + 2 > 0xFF || total > cap) return 0;
    out[0] = 0xFF;
    out[1] = 0xFF;
    out[2] = id;
    out[3] = (uint8_t)(np + 2);
    out[4] = instr;
    if (np) memcpy(out + 5, params, np);
    out[5 + np] = ft_checksum(out + 2, np + 3);
    return total;
}

size_t ft_sync_read(uint8_t *out, size_t cap, const uint8_t *ids, size_t n, uint8_t addr, uint8_t len) {
    uint8_t p[2 + 32];
    if (n > 32) return 0;
    p[0] = addr;
    p[1] = len;
    memcpy(p + 2, ids, n);
    return packet(out, cap, FT_ID_BROADCAST, FT_INST_SYNC_READ, p, n + 2);
}

size_t ft_hold(uint8_t *out, size_t cap, const uint8_t *ids, const uint16_t *pos, size_t n) {
    uint8_t p[2 + 3 * 32];
    if (n == 0 || n > 32) return 0;
    p[0] = FT_ADDR_GOAL;
    p[1] = 2;
    for (size_t i = 0; i < n; i++) {
        uint16_t v = pos[i] > FT_POS_MAX ? FT_POS_MAX : pos[i];
        p[2 + 3 * i] = ids[i];
        p[3 + 3 * i] = (uint8_t)(v & 0xFF);
        p[4 + 3 * i] = (uint8_t)(v >> 8);
    }
    return packet(out, cap, FT_ID_BROADCAST, FT_INST_SYNC_WRITE, p, 2 + 3 * n);
}

size_t ft_parse_positions(const uint8_t *buf, size_t len, const uint8_t *req, size_t req_len,
                          const uint8_t *ids, size_t n, uint16_t *pos, bool *got) {
    size_t i = 0;
    while (i + 4 <= len) {
        if (buf[i] != 0xFF || buf[i + 1] != 0xFF || buf[i + 2] == 0xFF) {
            i++;
            continue;
        }
        size_t end = i + 4 + buf[i + 3];
        if (end > len) break;
        const uint8_t *pkt = buf + i;
        size_t plen = end - i;
        if (ft_checksum(pkt + 2, plen - 3) != pkt[plen - 1]) {
            i++;
            continue;
        }
        bool echo = req && plen == req_len && memcmp(pkt, req, plen) == 0;
        if (!echo && plen == 8) {  // FF FF id 04 err lo hi chk
            for (size_t k = 0; k < n; k++) {
                if (ids[k] == pkt[2]) {
                    pos[k] = (uint16_t)(pkt[5] | (pkt[6] << 8));
                    got[k] = true;
                }
            }
        }
        i = end;
    }
    size_t c = 0;
    for (size_t k = 0; k < n; k++) c += got[k] ? 1 : 0;
    return c;
}
