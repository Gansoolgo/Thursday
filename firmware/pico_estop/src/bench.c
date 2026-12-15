// 정지 경로 비교 실험 설정 · 위치 저장 (#194)
#include "bench.h"

#include <stdio.h>
#include <string.h>

#include "feetech.h"

void bench_cfg_default(bench_cfg_t *c) {
    c->observe = false;
    c->sync_read = false;
    c->hold_cached = false;
    c->parallel = true;
}

static void say(const bench_cfg_t *c, const char *head, char *reply, size_t n) {
    snprintf(reply, n, "%s observe=%d read=%s hold=%s order=%s\n", head, c->observe ? 1 : 0,
             c->sync_read ? "SYNC" : "SEQ", c->hold_cached ? "C" : "A", c->parallel ? "PAR" : "SEQ");
}

bool bench_cmd(bench_cfg_t *c, const char *line, char *reply, size_t n) {
    if (strncmp(line, "BENCH", 5) != 0 || (line[5] != '\0' && line[5] != ' ')) return false;
    const char *a = line[5] ? line + 6 : "";
    if (a[0] == '\0') {
        say(c, "BENCH", reply, n);
    } else if (strcmp(a, "OBSERVE 1") == 0) {
        c->observe = true;
        say(c, "OK BENCH", reply, n);
    } else if (strcmp(a, "OBSERVE 0") == 0) {
        c->observe = false;
        say(c, "OK BENCH", reply, n);
    } else if (strcmp(a, "READ SYNC") == 0) {
        c->sync_read = true;
        say(c, "OK BENCH", reply, n);
    } else if (strcmp(a, "READ SEQ") == 0) {
        c->sync_read = false;
        say(c, "OK BENCH", reply, n);
    } else if (strcmp(a, "HOLD C") == 0) {
        c->hold_cached = true;
        say(c, "OK BENCH", reply, n);
    } else if (strcmp(a, "HOLD A") == 0) {
        c->hold_cached = false;
        say(c, "OK BENCH", reply, n);
    } else if (strcmp(a, "ORDER PAR") == 0) {
        c->parallel = true;
        say(c, "OK BENCH", reply, n);
    } else if (strcmp(a, "ORDER SEQ") == 0) {
        c->parallel = false;
        say(c, "OK BENCH", reply, n);
    } else if (strcmp(a, "DEFAULT") == 0) {
        bench_cfg_default(c);
        say(c, "OK BENCH", reply, n);
    } else {
        snprintf(reply, n, "ERR BENCH 모르는 설정: %s\n", a);
    }
    return true;
}

bool bench_is_goal_write(const uint8_t *pkt, size_t len) {
    if (len < 7) return false;
    return (pkt[4] == FT_SYNC_WRITE || pkt[4] == FT_WRITE) && pkt[5] == FT_ADDR_GOAL_POSITION;
}

// ---------- 위치 저장 ----------
void poscache_reset(poscache_t *pc) { memset(pc, 0, sizeof(*pc)); }

static bool id_ok(uint8_t id) { return id >= 1 && id <= BENCH_MAX_IDS; }

void poscache_host(poscache_t *pc, const uint8_t *pkt, size_t len) {
    if (len < 6) return;
    uint8_t instr = pkt[4];
    if (instr != FT_READ && instr != FT_SYNC_READ) return;
    const uint8_t *prm = &pkt[5];
    size_t np = len - 6;
    if (np < 2 || prm[0] != FT_ADDR_PRESENT_POSITION || prm[1] != 2) return;  // 현재 위치 2바이트 읽기만
    memset(pc->want, 0, sizeof(pc->want));
    if (instr == FT_READ) {
        if (id_ok(pkt[2])) pc->want[pkt[2] - 1] = true;
    } else {
        for (size_t i = 2; i < np; i++)
            if (id_ok(prm[i])) pc->want[prm[i] - 1] = true;
    }
    pc->last_req_len = (uint8_t)(len <= sizeof(pc->last_req) ? len : 0);
    if (pc->last_req_len) memcpy(pc->last_req, pkt, len);
}

bool poscache_status(poscache_t *pc, const uint8_t *pkt, size_t len, uint32_t now_us) {
    if (pc->last_req_len && len == pc->last_req_len && memcmp(pkt, pc->last_req, len) == 0) return false;  // 되돌아온 요청
    uint8_t id, err;
    const uint8_t *prm;
    size_t np;
    if (!ft_parse_status(pkt, len, &id, &err, &prm, &np)) return false;
    if (!id_ok(id) || !pc->want[id - 1] || np != 2) return false;
    pc->want[id - 1] = false;
    poscache_set(pc, id, prm, now_us);
    return true;
}

void poscache_set(poscache_t *pc, uint8_t id, const uint8_t lohi[2], uint32_t now_us) {
    if (!id_ok(id)) return;
    pc->pos[id - 1][0] = lohi[0];
    pc->pos[id - 1][1] = lohi[1];
    pc->t_us[id - 1] = now_us;
    pc->valid[id - 1] = true;
}

bool poscache_get(const poscache_t *pc, uint8_t id, uint8_t out[2], uint32_t now_us, uint32_t *age_us) {
    if (!id_ok(id) || !pc->valid[id - 1]) return false;
    out[0] = pc->pos[id - 1][0];
    out[1] = pc->pos[id - 1][1];
    if (age_us) *age_us = now_us - pc->t_us[id - 1];
    return true;
}
