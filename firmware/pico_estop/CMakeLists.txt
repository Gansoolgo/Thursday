# Thursday Pico 비상 정지 브리지 (#13) — Pico 2 W, Pico SDK (C)
cmake_minimum_required(VERSION 3.13)

set(CMAKE_C_STANDARD 11)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

# == DO NOT EDIT THE FOLLOWING LINES for the Raspberry Pi Pico VS Code Extension to work ==
if(WIN32)
    set(USERHOME $ENV{USERPROFILE})
else()
    set(USERHOME $ENV{HOME})
endif()
set(sdkVersion 2.2.0)
set(toolchainVersion 14_2_Rel1)
set(picotoolVersion 2.2.0)
set(picoVscode ${USERHOME}/.pico-sdk/cmake/pico-vscode.cmake)
if (EXISTS ${picoVscode})
    include(${picoVscode})
endif()
# ====================================================================================
set(PICO_BOARD pico2_w CACHE STRING "Board type")

include(pico_sdk_import.cmake)

project(pico_estop C CXX ASM)

pico_sdk_init()

add_executable(pico_estop
    src/main.c
    src/feetech.c
    src/estop_logic.c
    src/bench.c
    src/usb_descriptors.c
)

target_include_directories(pico_estop PRIVATE ${CMAKE_CURRENT_LIST_DIR}/src)

# 우리 코드만 경고를 모두 켠다 (SDK 코드는 그대로)
set_source_files_properties(src/main.c src/feetech.c src/estop_logic.c src/bench.c src/usb_descriptors.c
    PROPERTIES COMPILE_OPTIONS "-Wall;-Wextra")

target_link_libraries(pico_estop
    pico_stdlib
    pico_unique_id
    hardware_uart
    hardware_watchdog
    tinyusb_device
    pico_cyw43_arch_none
)

pico_set_program_name(pico_estop "Thursday Pico E-Stop")
pico_set_program_version(pico_estop "0.1")

# USB 는 TinyUSB 로 직접 쓰므로 printf 용 USB · UART 출력은 끈다
pico_enable_stdio_usb(pico_estop 0)
pico_enable_stdio_uart(pico_estop 0)

pico_add_extra_outputs(pico_estop)
