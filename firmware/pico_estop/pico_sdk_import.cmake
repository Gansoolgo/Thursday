# Pico SDK 찾기. VS Code "Raspberry Pi Pico" 확장이 PICO_SDK_PATH 를 정해 준다
# (CMakeLists.txt 의 pico-vscode.cmake). 확장 없이 빌드하면 환경 변수 PICO_SDK_PATH 를 둔다.

if (DEFINED ENV{PICO_SDK_PATH} AND (NOT PICO_SDK_PATH))
    set(PICO_SDK_PATH $ENV{PICO_SDK_PATH})
    message("Using PICO_SDK_PATH from environment ('${PICO_SDK_PATH}')")
endif ()

set(PICO_SDK_PATH "${PICO_SDK_PATH}" CACHE PATH "Path to the Raspberry Pi Pico SDK")

if (NOT PICO_SDK_PATH)
    message(FATAL_ERROR "Pico SDK 를 못 찾았습니다. VS Code Pico 확장으로 이 폴더를 열거나 PICO_SDK_PATH 를 정하세요.")
endif ()

get_filename_component(PICO_SDK_PATH "${PICO_SDK_PATH}" REALPATH BASE_DIR "${CMAKE_BINARY_DIR}")
if (NOT EXISTS ${PICO_SDK_PATH})
    message(FATAL_ERROR "PICO_SDK_PATH 폴더가 없습니다: '${PICO_SDK_PATH}'")
endif ()

set(PICO_SDK_INIT_CMAKE_FILE ${PICO_SDK_PATH}/pico_sdk_init.cmake)
if (NOT EXISTS ${PICO_SDK_INIT_CMAKE_FILE})
    message(FATAL_ERROR "Pico SDK 폴더가 아닌 것 같습니다: '${PICO_SDK_PATH}'")
endif ()

include(${PICO_SDK_INIT_CMAKE_FILE})
