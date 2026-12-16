// 팔 세우기 진행 (#194) — 버스가 빌 때까지 기다림 → 위치 읽기 → "목표 = 현재" 쓰기 → 선으로 다 나감.
// 하드웨어 없이 PC 에서도 빌드된다 (UART 는 hold_io_t 콜백으로 받음).
//
// 한 번에 끝까지 막고 도는 함수 대신 hold_step() 을 여러 번 부르는 방식이다.
// 그래서 팔 두 개를 같은 반복문에서 함께 진행할 수 있다 (정지 순서 PAR).
//   SEQ: 팔 1 을 끝까지 세운 뒤 팔 2 시작 (예전 방식). 팔 1 기판이 답하지 않으면 팔 2 가 그만큼 늦다.
//   PAR: 두 팔을 함께. 한쪽 기판이 답하지 않아도 다른 팔은 기다리지 않는다.
#ifndef HOLD_H
#define HOLD_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "bench.h"
#include "feetech.h"

#define HOLD_MAX_IDS 8
#define HOLD_IDLE_MAX_US 20000         // 버스가 비기를 최대 이만큼 기다림
#define HOLD_READ_TIMEOUT_US 3000      // READ 답 기다림 (모터 하나)
#define HOLD_SYNC_READ_TIMEOUT_US 3000 // SYNC_READ 답 모두 기다림

typedef struct {
    void (*send)(void *ctx, const uint8_t *buf, size_t n);  // 서보 선으로 보내기 (하드웨어 버퍼에 넣음)
    int (*getb)(void *ctx);                                  // 서보에서 받은 바이트 하나, 없으면 -1
    bool (*bus_quiet)(void *ctx, uint32_t now_us);           // 지나가던 주고받기가 끝났나
    bool (*tx_done)(void *ctx);                              // 보낸 바이트가 선으로 다 나갔나
    void (*idle_pump)(void *ctx);                            // 버스 빔을 기다리는 동안 할 일 (노트북에 응답 넘기기)
} hold_io_t;

typedef enum { HOLD_WAIT_IDLE, HOLD_READING, HOLD_SENDING, HOLD_DONE } hold_phase_t;

typedef struct {
    // 설정 (hold_begin 전에 채움)
    const hold_io_t *io;
    void *ctx;
    poscache_t *cache;  // 정지 방식 C 의 저장값, 읽은 값도 여기에 남김
    const uint8_t *ids;
    size_t n_ids;
    bool sync_read;    // 위치 읽기 SYNC_READ 한 번 / 아니면 READ 하나씩
    bool hold_cached;  // 정지 방식 C
    // 진행
    hold_phase_t phase;
    uint32_t t_begin, t_req;
    size_t next;   // SEQ 읽기: 지금 읽는 모터 차례
    bool waiting;  // 요청을 보내고 답을 기다리는 중
    ft_parser_t p;
    uint8_t req[FT_MAX_PACKET];
    size_t req_n;
    bool got[HOLD_MAX_IDS];
    uint8_t val[HOLD_MAX_IDS][2];
    // 결과
    uint32_t t_idle;   // 버스가 빈 시각 (또는 기다림 끝)
    uint32_t t_read;   // 위치를 다 얻은 시각
    uint32_t t1;       // 정지 명령 마지막 바이트가 선으로 나간 시각
    uint32_t age_max;  // C 로 세웠으면 저장값 나이 최대
    uint8_t ok;        // 세운 모터 수 (0 = 하나도 못 세움)
    bool cached;       // C 저장값으로 세웠나
} hold_t;

// 세우기 시작 (now 부터 버스 빔 기다림)
void hold_begin(hold_t *h, uint32_t now_us);

// 조금 진행. 끝났으면 true.
bool hold_step(hold_t *h, uint32_t now_us);

// 팔 n 개를 모두 세운다. parallel = 함께, 아니면 앞 팔이 끝난 뒤 다음 팔.
// between() 은 바퀴마다 부름 (워치독 등, NULL 가능).
void hold_run(hold_t *arms, size_t n, bool parallel, uint32_t (*now)(void), void (*between)(void));

#endif
