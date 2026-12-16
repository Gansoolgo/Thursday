// Feetech(STS3215) 패킷 만들기 · 읽기 — 파이 5 정지 경로 측정 프로그램용 (12/09, B 실험).
// tools/stop_bench.py 의 sync_read_packet · hold_packet · split_packets · positions_from 과 같은 바이트를 낸다
// (test_ftpkt.c 가 파이썬이 만든 바이트와 비교).
// 하드웨어 없이 PC 에서도 빌드된다.
#ifndef FTPKT_H
#define FTPKT_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define FT_ID_BROADCAST 0xFE
#define FT_INST_SYNC_READ 0x82
#define FT_INST_SYNC_WRITE 0x83
#define FT_ADDR_GOAL 42     // 목표 위치 (2바이트)
#define FT_ADDR_PRESENT 56  // 현재 위치 (2바이트)
#define FT_POS_MAX 4095

uint8_t ft_checksum(const uint8_t *from_id, size_t n);

// SYNC_READ: ids[0..n) 의 addr 부터 len 바이트. 쓴 길이, 자리가 모자라면 0.
size_t ft_sync_read(uint8_t *out, size_t cap, const uint8_t *ids, size_t n, uint8_t addr, uint8_t len);

// 정지 명령: SYNC_WRITE 목표 위치(42번지 2바이트) = pos (0~4095 로 자름). 속도는 쓰지 않는다.
size_t ft_hold(uint8_t *out, size_t cap, const uint8_t *ids, const uint16_t *pos, size_t n);

// buf 안의 상태 패킷(FF FF id 04 err lo hi chk)에서 위치를 꺼낸다.
// req 와 똑같은 패킷(기판이 되돌려 준 요청)은 건너뛴다. got[i] 가 true 인 개수를 돌려준다.
size_t ft_parse_positions(const uint8_t *buf, size_t len, const uint8_t *req, size_t req_len,
                          const uint8_t *ids, size_t n, uint16_t *pos, bool *got);

#endif
