// 정지 경로 비교 실험 설정 · 위치 저장 (#194). 하드웨어 없이 PC 에서도 빌드된다.
//
// 실험 항목: 1) 물리 버튼 → Pico  2) 위험 신호 → 노트북 → 서보 (Pico 는 관찰자)  3) 위험 신호 → Pico
// 조건: 위치 읽기 SEQ(하나씩) / SYNC(SYNC_READ 한 번) × 정지 A(신호 뒤 읽고 목표 = 현재) / C(저장해 둔 위치로 바로)
//       × 두 팔 정지 순서 SEQ(팔 1 끝나고 팔 2) / PAR(두 팔 함께)
//
// 기본값 = 평소 동작 (관찰자 끔, SEQ, A, 두 팔 함께). 켤 때마다 기본값으로 돌아온다.
// 관찰자 모드에서도 비상 정지 버튼 · heartbeat · 워치독은 그대로 Pico 가 세운다 (위험 신호만 노트북에 맡김).
#ifndef BENCH_H
#define BENCH_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define BENCH_MAX_IDS 8  // 서보 ID 1~8 까지 저장

typedef struct {
    bool observe;      // true: 위험 신호(GP16)는 세우지 않고 노트북에 DANGER 로 넘긴다 (항목 2)
    bool sync_read;    // true: Pico 가 위치를 SYNC_READ 한 번으로 읽는다
    bool hold_cached;  // true: 정지 방식 C (저장해 둔 위치로 바로 세움)
    bool parallel;     // true: 두 팔을 함께 세운다 (ORDER PAR, 기본) / false: 팔 1 → 팔 2 차례로
} bench_cfg_t;

void bench_cfg_default(bench_cfg_t *c);

// 제어 포트 한 줄 "BENCH …" 처리. 이 모듈의 명령이면 true, reply 에 답 한 줄 (\n 포함).
//   BENCH                 → 지금 설정
//   BENCH OBSERVE 0|1     · BENCH READ SEQ|SYNC     · BENCH HOLD A|C     · BENCH ORDER SEQ|PAR
//   BENCH DEFAULT
bool bench_cmd(bench_cfg_t *c, const char *line, char *reply, size_t n);

// 노트북이 보낸 정지 명령(목표 위치 쓰기)인가: SYNC_WRITE 42 · WRITE 42. 관찰자 모드의 끝 시각(t1) 표시용.
bool bench_is_goal_write(const uint8_t *pkt, size_t len);

// ---------- 지나가는 읽기 답에서 현재 위치 저장 (정지 방식 C) ----------
typedef struct {
    uint8_t pos[BENCH_MAX_IDS][2];  // [id-1] = 위치 (lo, hi)
    uint32_t t_us[BENCH_MAX_IDS];   // 저장한 시각
    bool valid[BENCH_MAX_IDS];
    // 노트북이 보낸 마지막 위치 읽기 요청 (어느 ID 의 답을 기다리나)
    bool want[BENCH_MAX_IDS];
    uint8_t last_req[32];  // 그 요청 바이트 (기판이 되돌려 준 것을 답으로 착각하지 않게)
    uint8_t last_req_len;
} poscache_t;

void poscache_reset(poscache_t *pc);

// 노트북 → 서보 패킷. 현재 위치(56번지, 2바이트) 읽기면 기다릴 ID 를 기억한다.
//   READ id 56 2  ·  SYNC_READ(FE) 56 2 id…
void poscache_host(poscache_t *pc, const uint8_t *pkt, size_t len);

// 서보 → 노트북 패킷. 기다리던 ID 의 2바이트 상태 패킷이면 저장. 저장했으면 true.
bool poscache_status(poscache_t *pc, const uint8_t *pkt, size_t len, uint32_t now_us);

// Pico 가 직접 읽은 값 저장
void poscache_set(poscache_t *pc, uint8_t id, const uint8_t lohi[2], uint32_t now_us);

// 저장값 꺼내기. 있으면 true, *age_us = now − 저장 시각.
bool poscache_get(const poscache_t *pc, uint8_t id, uint8_t out[2], uint32_t now_us, uint32_t *age_us);

#endif
