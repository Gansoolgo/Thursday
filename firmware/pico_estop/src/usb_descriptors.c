// USB 설명자 — 가상 시리얼 포트 3개 (#13)
//   포트 0: 팔로워 1 서보 버스 (UART0)   포트 1: 팔로워 2 서보 버스 (UART1)   포트 2: 제어 · 상태
// 노트북에서는 COM 포트 3개로 보인다. 시리얼 번호는 Pico 칩 고유 번호.
#include "pico/unique_id.h"
#include "tusb.h"

#include <string.h>

// VID 0x2E8A = Raspberry Pi. PID 는 팀 안에서만 쓰는 값 (배포하지 않음)
#define USB_VID 0x2E8A
#define USB_PID 0x4013  // "#13"
#define USB_BCD 0x0200

enum {
    ITF_CDC0 = 0,
    ITF_CDC0_DATA,
    ITF_CDC1,
    ITF_CDC1_DATA,
    ITF_CDC2,
    ITF_CDC2_DATA,
    ITF_TOTAL
};

enum { STR_LANG = 0, STR_MANUF, STR_PRODUCT, STR_SERIAL, STR_ARM1, STR_ARM2, STR_CTRL };

static const tusb_desc_device_t desc_device = {
    .bLength = sizeof(tusb_desc_device_t),
    .bDescriptorType = TUSB_DESC_DEVICE,
    .bcdUSB = USB_BCD,
    // 여러 인터페이스 묶음(IAD) — CDC 여러 개를 쓰려면 필요
    .bDeviceClass = TUSB_CLASS_MISC,
    .bDeviceSubClass = MISC_SUBCLASS_COMMON,
    .bDeviceProtocol = MISC_PROTOCOL_IAD,
    .bMaxPacketSize0 = CFG_TUD_ENDPOINT0_SIZE,
    .idVendor = USB_VID,
    .idProduct = USB_PID,
    .bcdDevice = 0x0100,
    .iManufacturer = STR_MANUF,
    .iProduct = STR_PRODUCT,
    .iSerialNumber = STR_SERIAL,
    .bNumConfigurations = 1,
};

uint8_t const *tud_descriptor_device_cb(void) { return (uint8_t const *)&desc_device; }

#define CONFIG_TOTAL_LEN (TUD_CONFIG_DESC_LEN + CFG_TUD_CDC * TUD_CDC_DESC_LEN)

static const uint8_t desc_config[] = {
    TUD_CONFIG_DESCRIPTOR(1, ITF_TOTAL, 0, CONFIG_TOTAL_LEN, 0x00, 100),
    // 인터페이스, 이름, 알림 EP, 알림 크기, 받기 EP, 보내기 EP, EP 크기
    TUD_CDC_DESCRIPTOR(ITF_CDC0, STR_ARM1, 0x81, 8, 0x02, 0x82, 64),
    TUD_CDC_DESCRIPTOR(ITF_CDC1, STR_ARM2, 0x83, 8, 0x04, 0x84, 64),
    TUD_CDC_DESCRIPTOR(ITF_CDC2, STR_CTRL, 0x85, 8, 0x06, 0x86, 64),
};

uint8_t const *tud_descriptor_configuration_cb(uint8_t index) {
    (void)index;
    return desc_config;
}

static const char *const strings[] = {
    NULL,  // 0: 언어 (아래에서 따로)
    "Thursday",
    "Thursday Pico E-Stop",
    NULL,  // 3: 시리얼 (칩 고유 번호)
    "Thursday follower_1 bus",
    "Thursday follower_2 bus",
    "Thursday estop control",
};

static uint16_t desc_str[40];

uint16_t const *tud_descriptor_string_cb(uint8_t index, uint16_t langid) {
    (void)langid;
    char serial[2 * PICO_UNIQUE_BOARD_ID_SIZE_BYTES + 1];
    const char *s;
    uint8_t n;
    if (index == STR_LANG) {
        desc_str[1] = 0x0409;  // 영어
        n = 1;
    } else {
        if (index >= sizeof(strings) / sizeof(strings[0])) return NULL;
        if (index == STR_SERIAL) {
            pico_get_unique_board_id_string(serial, sizeof(serial));
            s = serial;
        } else {
            s = strings[index];
        }
        n = (uint8_t)strlen(s);
        if (n > 39) n = 39;
        for (uint8_t i = 0; i < n; i++) desc_str[1 + i] = (uint16_t)s[i];
    }
    desc_str[0] = (uint16_t)((TUSB_DESC_STRING << 8) | (2 * n + 2));
    return desc_str;
}
