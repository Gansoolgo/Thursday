// 팔 세우기 진행 (#194) — hold.h 설명 참고
#include "hold.h"

#include <string.h>

static void drain(hold_t *h) {
    while (h->io->getb(h->ctx) >= 0) {
    }
}

static void request(hold_t *h, uint32_t now) {
    if (h->sync_read) {
        h->req_n = ft_build_sync_read(h->req, FT_ADDR_PRESENT_POSITION, 2, h->ids, h->n_ids);
    } else {
        h->req_n = ft_build_read(h->req, h->ids[h->next], FT_ADDR_PRESENT_POSITION, 2);
    }
    drain(h);  // 앞서 남은 바이트를 답으로 착각하지 않게
    ft_parser_reset(&h->p);
    h->io->send(h->ctx, h->req, h->req_n);
    h->t_req = now;
    h->waiting = true;
}

static size_t count_got(const hold_t *h) {
    size_t k = 0;
    for (size_t i = 0; i < h->n_ids; i++) k += h->got[i];
    return k;
}

// 받은 바이트에서 기다리던 답을 찾는다. 답 하나를 받았으면 true.
static bool take_reply(hold_t *h, uint32_t now) {
    int b;
    while ((b = h->io->getb(h->ctx)) >= 0) {
        if (ft_feed(&h->p, (uint8_t)b) != FT_PACKET) continue;
        if (h->p.len == h->req_n && memcmp(h->p.buf, h->req, h->req_n) == 0) continue;  // 기판이 되돌려 준 요청
        uint8_t rid, err;
        const uint8_t *prm;
        size_t np;
        if (!ft_parse_status(h->p.buf, h->p.len, &rid, &err, &prm, &np) || np != 2) continue;
        for (size_t i = 0; i < h->n_ids; i++) {
            if (h->ids[i] != rid || h->got[i]) continue;
            if (!h->sync_read && i != h->next) continue;  // 하나씩 읽을 땐 지금 차례만
            h->got[i] = true;
            h->val[i][0] = prm[0];
            h->val[i][1] = prm[1];
            if (h->cache) poscache_set(h->cache, rid, prm, now);
            return true;
        }
    }
    return false;
}

static void start_send(hold_t *h, uint32_t now) {
    h->t_read = now;
    uint8_t ids[HOLD_MAX_IDS], pos[HOLD_MAX_IDS * 2];
    size_t k = 0;
    for (size_t i = 0; i < h->n_ids; i++) {
        if (!h->got[i]) continue;
        ids[k] = h->ids[i];
        pos[k * 2] = h->val[i][0];
        pos[k * 2 + 1] = h->val[i][1];
        k++;
    }
    h->ok = (uint8_t)k;
    if (k) {
        uint8_t pkt[FT_MAX_PACKET];
        size_t n = ft_build_sync_write(pkt, FT_ADDR_GOAL_POSITION, 2, ids, pos, k);
        h->io->send(h->ctx, pkt, n);
    }
    h->phase = HOLD_SENDING;
}

void hold_begin(hold_t *h, uint32_t now) {
    if (h->n_ids > HOLD_MAX_IDS) h->n_ids = HOLD_MAX_IDS;
    h->phase = HOLD_WAIT_IDLE;
    h->t_begin = now;
    h->t_idle = h->t_read = h->t1 = now;
    h->next = 0;
    h->waiting = false;
    h->age_max = 0;
    h->ok = 0;
    h->cached = false;
    memset(h->got, 0, sizeof(h->got));
}

bool hold_step(hold_t *h, uint32_t now) {
    switch (h->phase) {
    case HOLD_WAIT_IDLE:
        if (!h->io->bus_quiet(h->ctx, now) && now - h->t_begin <= HOLD_IDLE_MAX_US) {
            if (h->io->idle_pump) h->io->idle_pump(h->ctx);  // 노트북이 기다리던 응답은 마저 넘긴다
            return false;
        }
        h->t_idle = now;
        if (h->hold_cached && h->cache) {
            // 정지 방식 C: 저장해 둔 위치로 바로. 하나라도 없으면 읽어서 세운다 (A 로 물러남)
            size_t i;
            uint32_t age_max = 0;
            for (i = 0; i < h->n_ids; i++) {
                uint32_t age;
                if (!poscache_get(h->cache, h->ids[i], h->val[i], now, &age)) break;
                if (age > age_max) age_max = age;
            }
            if (i == h->n_ids) {
                for (i = 0; i < h->n_ids; i++) h->got[i] = true;
                h->cached = true;
                h->age_max = age_max;
                start_send(h, now);
                return false;
            }
        }
        h->phase = HOLD_READING;
        return false;

    case HOLD_READING:
        if (!h->waiting) {
            if (!h->sync_read && h->next >= h->n_ids) {
                start_send(h, now);
                return false;
            }
            request(h, now);
        }
        if (take_reply(h, now)) {
            if (!h->sync_read) {
                h->waiting = false;  // 다음 모터
                h->next++;
            } else if (count_got(h) == h->n_ids) {
                h->waiting = false;
                start_send(h, now);
            }
            return false;
        }
        if (now - h->t_req > (h->sync_read ? HOLD_SYNC_READ_TIMEOUT_US : HOLD_READ_TIMEOUT_US)) {
            h->waiting = false;
            if (h->sync_read) {
                start_send(h, now);  // 답한 모터만 세움
            } else {
                h->next++;  // 이 모터는 건너뜀
            }
        }
        return false;

    case HOLD_SENDING:
        if (h->ok && !h->io->tx_done(h->ctx)) return false;
        h->t1 = now;
        h->phase = HOLD_DONE;
        return true;

    case HOLD_DONE:
    default:
        return true;
    }
}

void hold_run(hold_t *arms, size_t n, bool parallel, uint32_t (*now)(void), void (*between)(void)) {
    if (parallel) {
        uint32_t t = now();
        for (size_t i = 0; i < n; i++) hold_begin(&arms[i], t);
        for (;;) {
            bool all = true;
            for (size_t i = 0; i < n; i++) all &= hold_step(&arms[i], now());
            if (all) return;
            if (between) between();
        }
    }
    for (size_t i = 0; i < n; i++) {
        hold_begin(&arms[i], now());
        while (!hold_step(&arms[i], now())) {
            if (between) between();
        }
    }
}
