// 팔 포트(서보 응답 → 노트북) 보내기 판단. 하드웨어 없이 PC 에서 시험 (test/test_logic.c).
//
// 팔 포트는 노트북 DTR 을 보지 않는다. LeRobot 0.7 (rustypot) 은 포트를 열 때 DTR 을 켜지 않아서,
// DTR 을 검사하면 서보 응답이 모두 버려진다 (12/14 앱 연결 실패).
// - 기다리지 않음: 송신 버퍼에 들어가는 만큼만 쓰고 나머지는 버린다.
//   정지(HOLD) 중에도 이 경로를 부르므로, 노트북이 안 읽어 가도 세우기가 늦어지면 안 된다.
// - 옛 응답 비우기: 노트북 쪽이 오래 조용했다가 새 요청이 오면, 그 전에 남은 응답을 지운다.
//   포트를 닫은 동안 남은 바이트가 다음 연결의 첫 읽기에 섞이지 않게.
#ifndef USB_FWD_H
#define USB_FWD_H

#include <stdbool.h>
#include <stdint.h>

#define USB_FWD_IDLE_CLEAR_US 500000u  // 노트북 요청이 이만큼 없다가 오면 송신 버퍼를 비움

// 이번에 쓸 바이트 수: 남은 자리까지만
static inline uint32_t usb_fwd_fit(uint32_t n, uint32_t room) { return n < room ? n : room; }

// 노트북 요청이 들어온 순간, 송신 버퍼에 남은 옛 응답을 비울지
static inline bool usb_fwd_should_clear(bool host_seen, uint32_t now_us, uint32_t last_host_us) {
    return !host_seen || (uint32_t)(now_us - last_host_us) > USB_FWD_IDLE_CLEAR_US;
}

#endif
