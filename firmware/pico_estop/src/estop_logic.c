// 정지 상태 판단 (#13). estop_logic.h 참고.
#include "estop_logic.h"

#include <stdio.h>
#include <string.h>

void estop_init(estop_t *s, bool watchdog_reboot, uint32_t now_ms) {
    memset(s, 0, sizeof(*s));
    s->state = ESTOP_RUN;
    if (watchdog_reboot) estop_trigger(s, REASON_WATCHDOG, now_ms);
}

bool estop_trigger(estop_t *s, uint32_t reason, uint32_t now_ms) {
    bool newly = s->state != ESTOP_STOP;
    s->reasons |= reason;
    if (newly) {
        s->state = ESTOP_STOP;
        s->since_ms = now_ms;
    }
    return newly;
}

static bool hb_lost(const estop_t *s, uint32_t now_ms) {
    return s->hb_timeout_ms != 0 && s->hb_seen && (uint32_t)(now_ms - s->last_hb_ms) > s->hb_timeout_ms;
}

bool estop_update(estop_t *s, const estop_inputs_t *in) {
    // 비상 정지 버튼이 돌아온 시각 기억 (풀기 전 흔들림 거르기)
    if (in->button_open) {
        s->button_was_open = true;
    } else if (s->button_was_open) {
        s->button_was_open = false;
        s->button_closed_since_ms = in->now_ms;
    }
    uint32_t r = 0;
    if (in->button_open) r |= REASON_BUTTON;
    if (in->danger) r |= REASON_DANGER;
    if (hb_lost(s, in->now_ms)) r |= REASON_HEARTBEAT;
    if (!r) return false;
    return estop_trigger(s, r, in->now_ms);
}

void estop_heartbeat(estop_t *s, uint32_t now_ms) {
    s->hb_seen = true;
    s->last_hb_ms = now_ms;
}

void estop_set_hb_timeout(estop_t *s, uint32_t timeout_ms, uint32_t now_ms) {
    s->hb_timeout_ms = timeout_ms;
    s->last_hb_ms = now_ms;  // 바꾼 순간 바로 끊김으로 보지 않게
}

uint32_t estop_blocking(const estop_t *s, const estop_inputs_t *in) {
    uint32_t b = 0;
    if (in->button_open ||
        (uint32_t)(in->now_ms - s->button_closed_since_ms) < BUTTON_SETTLE_MS) {
        b |= REASON_BUTTON;
    }
    if (in->danger) b |= REASON_DANGER;
    if (hb_lost(s, in->now_ms)) b |= REASON_HEARTBEAT;
    return b;
}

bool estop_ready(const estop_t *s, const estop_inputs_t *in) {
    return s->state == ESTOP_STOP && estop_blocking(s, in) == 0;
}

bool estop_release(estop_t *s, const estop_inputs_t *in) {
    if (s->state != ESTOP_STOP || estop_blocking(s, in)) return false;
    s->state = ESTOP_RUN;
    s->reasons = 0;
    return true;
}

bool estop_remote_release(estop_t *s, const estop_inputs_t *in) {
    if (s->state != ESTOP_STOP || (s->reasons & ~(uint32_t)REMOTE_RELEASE_OK)) return false;
    return estop_release(s, in);
}

const char *estop_reason_text(uint32_t reasons, char *buf, unsigned size) {
    static const struct {
        uint32_t bit;
        const char *name;
    } names[] = {
        {REASON_BUTTON, "BUTTON"}, {REASON_DANGER, "DANGER"},   {REASON_HOST, "HOST"},
        {REASON_HEARTBEAT, "HEARTBEAT"}, {REASON_WATCHDOG, "WATCHDOG"},
    };
    buf[0] = '\0';
    unsigned used = 0;
    for (unsigned i = 0; i < sizeof(names) / sizeof(names[0]); i++) {
        if (!(reasons & names[i].bit)) continue;
        int n = snprintf(buf + used, size - used, "%s%s", used ? "|" : "", names[i].name);
        if (n < 0 || (unsigned)n >= size - used) break;
        used += (unsigned)n;
    }
    if (!used) snprintf(buf, size, "NONE");
    return buf;
}
