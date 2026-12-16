// 정지 상태 판단 (#13). 하드웨어 없이 PC 에서도 빌드 · 테스트한다.
//
// 약속 (app/core/estop.py 와 같음)
// - 정지 원인이 하나라도 생기면 STOP. 원인은 쌓이고(latch) 저절로 풀리지 않는다.
// - 풀기는 사람이 실물 풀기 버튼을 누를 때만. 그때 원인이 모두 사라져 있어야 한다
//   (비상 정지 버튼이 돌아와 있고, 위험 신호가 없고, 노트북 heartbeat 가 살아 있음).
// - 노트북은 정지를 걸 수만 있고 풀 수는 없다.
#ifndef ESTOP_LOGIC_H
#define ESTOP_LOGIC_H

#include <stdbool.h>
#include <stdint.h>

typedef enum { ESTOP_RUN = 0, ESTOP_STOP = 1 } estop_state_t;

// 정지 원인 (여러 개가 같이 있을 수 있음)
enum {
    REASON_BUTTON = 1u << 0,     // 비상 정지 버튼 (NC 접점이 열림 = 눌림 · 선 빠짐)
    REASON_DANGER = 1u << 1,     // 위험 신호 (지금은 GP16, 나중에 라이다 판단)
    REASON_HOST = 1u << 2,       // 노트북이 STOP 명령
    REASON_HEARTBEAT = 1u << 3,  // 노트북 heartbeat 끊김
    REASON_WATCHDOG = 1u << 4,   // Pico 가 멈춰 워치독으로 다시 켜짐
};

typedef struct {
    bool button_open;   // 비상 정지 NC 접점이 열려 있음
    bool danger;        // 위험 신호가 지금 있음
    uint32_t now_ms;
} estop_inputs_t;

typedef struct {
    estop_state_t state;
    uint32_t reasons;        // 쌓인 정지 원인
    uint32_t since_ms;       // STOP 이 된 시각
    uint32_t hb_timeout_ms;  // 0 = heartbeat 검사 안 함
    uint32_t last_hb_ms;
    bool hb_seen;            // heartbeat 를 한 번이라도 받았나 (받기 전에는 검사 안 함)
    uint32_t button_closed_since_ms;  // 비상 정지 버튼이 돌아온 시각 (흔들림 거르기)
    bool button_was_open;
} estop_t;

#define BUTTON_SETTLE_MS 200  // 비상 정지 버튼이 이만큼 계속 닫혀 있어야 풀 수 있음

void estop_init(estop_t *s, bool watchdog_reboot, uint32_t now_ms);

// 매 박자 부른다. 새로 STOP 이 되었으면 true (그때 팔을 세운다).
bool estop_update(estop_t *s, const estop_inputs_t *in);

// 바로 정지 원인을 더한다 (인터럽트에서 알게 된 것 · 노트북 STOP). 새로 STOP 이면 true.
bool estop_trigger(estop_t *s, uint32_t reason, uint32_t now_ms);

void estop_heartbeat(estop_t *s, uint32_t now_ms);
void estop_set_hb_timeout(estop_t *s, uint32_t timeout_ms, uint32_t now_ms);

// 지금 풀 수 있나 (원인이 모두 사라짐). 못 풀면 막는 원인을 돌려준다 (0 = 풀 수 있음).
uint32_t estop_blocking(const estop_t *s, const estop_inputs_t *in);

// 정지 중이고 지금 풀기 버튼을 누르면 풀리는가 (STATE STOP 줄의 ready=1).
// 노트북이 "비상 정지 눌림"과 "버튼은 풀렸고 재시작 대기"를 구분하는 데 쓴다. RUN 이면 false.
bool estop_ready(const estop_t *s, const estop_inputs_t *in);

// 사람이 풀기 버튼을 눌렀다. 풀렸으면 true.
bool estop_release(estop_t *s, const estop_inputs_t *in);

// 실험용 원격 풀기 (BENCH_REMOTE_RELEASE 로 빌드한 펌웨어에서만 연결됨, 평소 펌웨어는 거부).
// 정지 원인이 위험 신호 · 노트북 STOP 뿐이고 원인이 모두 사라졌을 때만 푼다.
// 비상 정지 버튼 · heartbeat 끊김 · 워치독으로 선 경우는 실물 버튼으로만. 풀렸으면 true.
#define REMOTE_RELEASE_OK (REASON_DANGER | REASON_HOST)
bool estop_remote_release(estop_t *s, const estop_inputs_t *in);

// "BUTTON|DANGER" 같은 글자로 (buf 는 64 바이트 이상)
const char *estop_reason_text(uint32_t reasons, char *buf, unsigned size);

#endif
