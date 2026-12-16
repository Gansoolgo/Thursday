// Feetech STS(SCS) 버스 서보 패킷 — 해석 · 만들기 (#13). 하드웨어 없이 PC 에서도 빌드된다.
//
// 패킷: FF FF ID LEN INSTR(또는 ERR) PARAM... CHK
//   LEN = PARAM 수 + 2,  CHK = ~(ID + LEN + INSTR + PARAM...) & 0xFF
// 명령 패킷(노트북 → 서보)은 INSTR, 상태 패킷(서보 → 노트북)은 그 자리가 ERR.
#ifndef FEETECH_H
#define FEETECH_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define FT_HEADER 0xFF
#define FT_BROADCAST 0xFE
#define FT_MAX_PACKET 260  // 4 + LEN(최대 255) + 여유

// 명령
#define FT_PING 0x01
#define FT_READ 0x02
#define FT_WRITE 0x03
#define FT_REG_WRITE 0x04
#define FT_ACTION 0x05
#define FT_RESET 0x06
#define FT_SYNC_READ 0x82
#define FT_SYNC_WRITE 0x83

// STS3215 제어표 주소
#define FT_ADDR_TORQUE_ENABLE 40
#define FT_ADDR_GOAL_POSITION 42
#define FT_ADDR_PRESENT_POSITION 56

typedef enum {
    FT_NONE = 0,  // 아직 패킷이 안 끝남
    FT_PACKET,    // 패킷 하나 완성 (체크섬 맞음) → buf[0..len)
    FT_BAD,       // 길이 · 체크섬이 틀림 → buf[0..len) 은 받은 그대로
} ft_result_t;

typedef struct {
    uint8_t buf[FT_MAX_PACKET];
    uint16_t len;   // 지금까지 받은 바이트 (완성되면 패킷 길이)
    uint16_t need;  // 완성까지 필요한 전체 길이 (LEN 을 받기 전에는 0)
} ft_parser_t;

void ft_parser_reset(ft_parser_t *p);

// 한 바이트 넣기. FT_PACKET · FT_BAD 를 돌려준 뒤 다음 호출은 새 패킷부터 받는다.
ft_result_t ft_feed(ft_parser_t *p, uint8_t b);

// ID 부터 마지막 PARAM 까지의 체크섬
uint8_t ft_checksum(const uint8_t *from_id, size_t n);

// 완성된 패킷의 ID · INSTR
static inline uint8_t ft_id(const uint8_t *pkt) { return pkt[2]; }
static inline uint8_t ft_instr(const uint8_t *pkt) { return pkt[4]; }

// 정지 중에도 넘겨도 되는 명령인가 (읽기만: PING · READ · SYNC_READ).
// 모르는 명령은 쓰기로 본다 (막는 쪽이 안전).
bool ft_is_read_only(uint8_t instr);

// 패킷을 만들어 out 에 쓰고 길이를 돌려준다. out 은 FT_MAX_PACKET 이상.
size_t ft_build_read(uint8_t *out, uint8_t id, uint8_t addr, uint8_t n);

// SYNC_READ: ids[0..count) 의 addr 부터 n 바이트를 한 번에 요청. 답은 서보마다 상태 패킷 하나씩. 넘치면 0.
size_t ft_build_sync_read(uint8_t *out, uint8_t addr, uint8_t n, const uint8_t *ids, size_t count);

// SYNC_WRITE: ids[i] 에 data[i*n_per .. +n_per) 를 addr 부터 쓴다. 넘치면 0.
size_t ft_build_sync_write(uint8_t *out, uint8_t addr, uint8_t n_per, const uint8_t *ids,
                           const uint8_t *data, size_t count);

// 상태 패킷 해석. 맞으면 true, *params 는 pkt 안을 가리킨다.
bool ft_parse_status(const uint8_t *pkt, size_t len, uint8_t *id, uint8_t *err,
                     const uint8_t **params, size_t *n_params);

#endif
