// HP60C SDK -> Windows named shared memory bridge (카메라 최대 2대)
//
// Based on shm_bridge.cpp from th2102da/hp60c-camera
//   MIT License, Copyright (c) 2026 hp60c_camera contributors
//   (Permission is hereby granted ... — 전체 문구는 원 저장소 LICENSE 참고)
// 제조사 SDK(헤더·DLL)는 Angstrong 독점 라이선스라 이 저장소에 넣지 않는다. README 참고.
//
// th2102da/hp60c-camera 의 Linux shm_bridge.cpp 를 Windows 로 옮긴 것.
// - POSIX shm(/dev/shm) 대신 Windows 이름 있는 공유 메모리
// - dirent 대신 std::filesystem
// - SDK: Angstrong Viewer 에 들어 있는 AngstrongCameraSdk.dll (x64, MSVC)
// - (#37) 카메라 2대: 카메라마다 공유 메모리를 따로 둔다
//     0번 카메라: "Local\hp60c_frames"    (1대일 때와 같은 이름 → 기존 코드 그대로 동작)
//     1번 카메라: "Local\hp60c_frames_1"
//   번호는 포트 표(hp60c_ports.txt)에 적힌 USB 포트로 고정한다. 표에 없는 포트면 **연결된 순서**로
//   빈 번호를 준다 (README "카메라 2대"). 한 대가 빠지면 그 카메라만 닫고, 다시 꽂으면 다시 연다.
//
// 메모리 레이아웃은 Linux 판과 같다 (Python reader 를 그대로 맞춤):
//   [Header 64 bytes] magic "HP60", rgb_w/h/size, depth_w/h/size, seq(쓰기 순번),
//                     frame_id(u64), timestamp_us(u64), rgb_ready, depth_ready
//   [RGB   : 1920*1080*3 bytes, BGR uint8]
//   [Depth : 640*480*2  bytes, uint16 mm]
//
// 사용법: hp60c_bridge.exe <configurationfiles 폴더> [최대 카메라 수, 기본 2] [포트 표 파일]
//   포트 표 기본 위치: 실행한 폴더의 hp60c_ports.txt, 없으면 exe 폴더의 hp60c_ports.txt

#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <list>
#include <mutex>
#include <string>
#include <thread>

#include "as_camera_sdk_api.h"
#include "as_camera_sdk_def.h"

namespace fs = std::filesystem;

#define SHM_BASE_NAME   "Local\\hp60c_frames"
#define MAX_CAMS        2
#define HEADER_SIZE     64
#define MAX_RGB_SIZE    (1920 * 1080 * 3)
#define MAX_DEPTH_SIZE  (640 * 480 * 2)
#define SHM_TOTAL_SIZE  (HEADER_SIZE + MAX_RGB_SIZE + MAX_DEPTH_SIZE)
#define SHM_MAGIC       0x48503630u  // "HP60"

struct ShmHeader {
    uint32_t magic;
    uint32_t rgb_w, rgb_h, rgb_size;
    uint32_t depth_w, depth_h, depth_size;
    uint32_t seq;  // 쓰기 순번: 홀수 = 쓰는 중, 짝수 = 완료 (Linux 판의 _pad 자리, 읽는 쪽이 섞인 프레임을 거름)
    uint64_t frame_id;
    uint64_t timestamp_us;
    uint32_t rgb_ready;
    uint32_t depth_ready;
};
static_assert(sizeof(ShmHeader) <= HEADER_SIZE, "header too big");

// 카메라 한 대의 상태. SDK 콜백에는 privateData 로 이 구조체 주소를 넘긴다.
struct CamSlot {
    int index = 0;
    AS_CAM_PTR handle = nullptr;
    HANDLE map = nullptr;
    uint8_t* shm = nullptr;
    uint64_t frame_id = 0;
    std::atomic<uint64_t> cb_count{0};
    int64_t opened_ms = 0;  // 연 시각. 막 연 카메라는 첫 프레임까지 2~4초 걸려서 "멈춤" 판단에서 뺀다
    std::string shm_name;
    std::string key;  // 물리 카메라 구분용 (USB 포트 위치). 같은 카메라를 두 번 여는 것 방지
};

static std::atomic<bool> g_running{true};
static CamSlot g_cams[MAX_CAMS];
static int g_max_cams = MAX_CAMS;
static std::mutex g_cam_mutex;  // onAttached(SDK 스레드)와 main 의 목록 열기가 겹치지 않게
static std::string g_config_dir;
static std::string g_pin[MAX_CAMS];  // 번호별 고정 USB 포트 (hp60c_ports.txt). 비면 고정 안 함

static std::string trim(const std::string& s) {
    size_t a = s.find_first_not_of(" \t\r\n");
    size_t b = s.find_last_not_of(" \t\r\n");
    return a == std::string::npos ? "" : s.substr(a, b - a + 1);
}

// 포트 표: 한 줄에 "번호=USB 포트 위치" (bridge 창의 port: 값을 그대로 복사).
//   0=PCIROOT(0)#PCI(1400)#USBROOT(0)#USB(3)#USB(4)#USB(4)
// USB 포트 위치에 '#' 이 들어가므로 주석은 줄 맨 앞의 # 만 인정한다.
static bool loadPortMap(const fs::path& path) {
    std::ifstream f(path);
    if (!f) return false;
    std::string line;
    while (std::getline(f, line)) {
        line = trim(line);
        if (line.empty() || line[0] == '#') continue;
        size_t eq = line.find('=');
        if (eq == std::string::npos) continue;
        int idx = atoi(trim(line.substr(0, eq)).c_str());
        std::string port = trim(line.substr(eq + 1));
        if (idx < 0 || idx >= MAX_CAMS || port.empty()) {
            fprintf(stderr, "[bridge] ports file: ignored line: %s\n", line.c_str());
            continue;
        }
        g_pin[idx] = port;
    }
    printf("[bridge] Port map: %s\n", path.string().c_str());
    for (int i = 0; i < MAX_CAMS; ++i)
        printf("[bridge]   cam%d <- %s\n", i, g_pin[i].empty() ? "(any port, by plug order)" : g_pin[i].c_str());
    return true;
}

// 같거나, 표에 적은 값이 포트 위치의 끝부분이면 같은 포트로 본다 (예: "USB(4)#USB(4)")
static bool portMatches(const std::string& key, const std::string& pin) {
    if (pin.empty() || key.size() < pin.size()) return false;
    return key.compare(key.size() - pin.size(), pin.size(), pin) == 0;
}

static BOOL WINAPI ctrl_handler(DWORD) { g_running = false; return TRUE; }

static std::string shmNameFor(int index) {
    return index == 0 ? std::string(SHM_BASE_NAME) : std::string(SHM_BASE_NAME) + "_" + std::to_string(index);
}

static std::string findConfigFile(const std::string& dir, const std::string& key) {
    std::error_code ec;
    for (auto& e : fs::recursive_directory_iterator(dir, ec)) {
        if (!e.is_regular_file()) continue;
        std::string name = e.path().filename().string();
        if (name.find(key) != std::string::npos) return e.path().string();
    }
    return "";
}

static bool createShm(CamSlot& c) {
    c.shm_name = shmNameFor(c.index);
    c.map = CreateFileMappingA(INVALID_HANDLE_VALUE, nullptr, PAGE_READWRITE, 0, SHM_TOTAL_SIZE,
                               c.shm_name.c_str());
    if (!c.map) {
        fprintf(stderr, "[bridge] cam%d CreateFileMapping failed: %lu\n", c.index, GetLastError());
        return false;
    }
    c.shm = static_cast<uint8_t*>(MapViewOfFile(c.map, FILE_MAP_ALL_ACCESS, 0, 0, SHM_TOTAL_SIZE));
    if (!c.shm) {
        fprintf(stderr, "[bridge] cam%d MapViewOfFile failed: %lu\n", c.index, GetLastError());
        return false;
    }
    memset(c.shm, 0, SHM_TOTAL_SIZE);
    printf("[bridge] cam%d shared memory ready: %s (%d bytes)\n", c.index, c.shm_name.c_str(), SHM_TOTAL_SIZE);
    return true;
}

static void onNewFrame(AS_CAM_PTR, const AS_SDK_Data_s* d, void* priv) {
    auto* c = static_cast<CamSlot*>(priv);
    if (!c || !c->shm || !g_running || !d) return;
    auto* hdr = reinterpret_cast<ShmHeader*>(c->shm);
    uint8_t* rgb = c->shm + HEADER_SIZE;
    uint8_t* depth = c->shm + HEADER_SIZE + MAX_RGB_SIZE;

    if (c->cb_count++ == 0) {  // 첫 프레임 정보는 화면에 한 번 찍어 둔다 (헤더·DLL 버전 차이 확인용)
        printf("[bridge] cam%d first frame: rgb %ux%u size=%u, depth %ux%u size=%u, ir %ux%u\n",
               c->index, d->rgbImg.width, d->rgbImg.height, d->rgbImg.size,
               d->depthImg.width, d->depthImg.height, d->depthImg.size,
               d->irImg.width, d->irImg.height);
    }

    c->frame_id++;
    // seqlock: 쓰기 전에 홀수로, 다 쓴 뒤 짝수로. 읽는 쪽은 앞뒤 seq 가 같고 짝수일 때만 받아들인다.
    auto* seq = reinterpret_cast<volatile LONG*>(&hdr->seq);
    InterlockedIncrement(seq);  // 홀수: 쓰는 중 (전체 메모리 장벽 포함)
    if (d->rgbImg.data && d->rgbImg.size > 0 && d->rgbImg.size <= MAX_RGB_SIZE) {
        hdr->rgb_w = d->rgbImg.width;
        hdr->rgb_h = d->rgbImg.height;
        hdr->rgb_size = d->rgbImg.size;
        memcpy(rgb, d->rgbImg.data, d->rgbImg.size);
        hdr->rgb_ready = 1;
    }
    if (d->depthImg.data && d->depthImg.size > 0 && d->depthImg.size <= MAX_DEPTH_SIZE) {
        hdr->depth_w = d->depthImg.width;
        hdr->depth_h = d->depthImg.height;
        hdr->depth_size = d->depthImg.size;
        memcpy(depth, d->depthImg.data, d->depthImg.size);
        hdr->depth_ready = 1;
    }
    hdr->frame_id = c->frame_id;
    hdr->timestamp_us = std::chrono::duration_cast<std::chrono::microseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
    hdr->magic = SHM_MAGIC;
    InterlockedIncrement(seq);  // 짝수: 완료
}

// 물리 카메라를 구분하는 값: Windows USB 포트 위치(location_path), 없으면 장치 경로(symbol_link).
// 핸들 주소로는 구분할 수 없다: GetCameraList 는 이미 연 카메라에 대해서도 **다른 핸들**을 돌려준다.
// (11/27 실측: 그 핸들로 같은 카메라를 또 열자 Windows 가 원래 스트림을 끊음, MF 0xc00d3ea3)
static std::string deviceKey(AS_CAM_PTR cam) {
    AS_CAM_ATTR_S attr{};
    if (AS_SDK_GetCameraAttrs(cam, attr) != 0) return "";
    if (attr.type == AS_CAMERA_ATTR_WIN_USB) {
        if (attr.attr.winAttrs.location_path[0]) return attr.attr.winAttrs.location_path;
        return attr.attr.winAttrs.symbol_link;
    }
    if (attr.type == AS_CAMERA_ATTR_LNX_USB) return attr.attr.usbAttrs.port_numbers;
    return "";
}

static bool alreadyOpen(AS_CAM_PTR cam, const std::string& key) {
    for (int i = 0; i < g_max_cams; ++i) {
        if (!g_cams[i].handle) continue;
        if (g_cams[i].handle == cam) return true;
        if (!key.empty() && g_cams[i].key == key) return true;
    }
    return false;
}

static int openCount() {
    int n = 0;
    for (int i = 0; i < g_max_cams; ++i)
        if (g_cams[i].handle) ++n;
    return n;
}

// 빈 칸에 카메라를 열어 스트림을 시작한다. 호출하는 쪽이 g_cam_mutex 를 잡고 있어야 한다.
static bool startCamera(AS_CAM_PTR cam) {
    std::string key = deviceKey(cam);
    if (alreadyOpen(cam, key)) {
        printf("[bridge] skip: camera already open (%s)\n", key.empty() ? "same handle" : key.c_str());
        return false;
    }
    CamSlot* c = nullptr;
    int pinned = -1;
    for (int i = 0; i < g_max_cams; ++i)
        if (portMatches(key, g_pin[i])) { pinned = i; break; }
    if (pinned >= 0) {
        // 포트 표에 있는 카메라: 그 번호로만 연다
        if (g_cams[pinned].handle) {
            printf("[bridge] cam%d slot is busy, cannot open camera on its port (%s)\n", pinned, key.c_str());
            return false;
        }
        c = &g_cams[pinned];
    } else {
        // 표에 없는 카메라: 고정되지 않은 빈 번호 먼저, 없으면 아무 빈 번호 (경고)
        for (int i = 0; i < g_max_cams && !c; ++i)
            if (!g_cams[i].handle && g_pin[i].empty()) c = &g_cams[i];
        for (int i = 0; i < g_max_cams && !c; ++i)
            if (!g_cams[i].handle) c = &g_cams[i];
        if (!c) {
            printf("[bridge] already %d camera(s) open, ignoring another one\n", g_max_cams);
            return false;
        }
        if (!g_pin[c->index].empty())
            printf("[bridge] WARNING: port not in ports file, using cam%d (reserved for %s)\n", c->index,
                   g_pin[c->index].c_str());
        printf("[bridge] To pin this camera, add to hp60c_ports.txt:  %d=%s\n", c->index,
               key.empty() ? "?" : key.c_str());
    }

    AS_SDK_CAM_MODEL_E model;
    AS_SDK_GetCameraModel(cam, model);
    printf("[bridge] cam%d attached, model type: %d (HP60C = %d), port: %s\n", c->index, model,
           AS_SDK_CAM_MODEL_HP60C, key.empty() ? "?" : key.c_str());

    std::string cfg = findConfigFile(g_config_dir, "hp60c_");
    if (cfg.empty()) cfg = findConfigFile(g_config_dir, "nuwa_");
    if (cfg.empty()) {
        fprintf(stderr, "[bridge] No config file in %s\n", g_config_dir.c_str());
        return false;
    }
    printf("[bridge] cam%d using config: %s\n", c->index, cfg.c_str());
    if (AS_SDK_OpenCamera(cam, cfg.c_str()) != 0) {
        // 콘솔 메시지는 영어로 둔다 (한글 Windows 콘솔 cp949 에서 UTF-8 한글이 깨짐)
        fprintf(stderr, "[bridge] cam%d OpenCamera failed (in use by another program, or already open)\n", c->index);
        return false;
    }

    AS_CAM_Parameter_s p{};
    if (AS_SDK_GetCamParameter(cam, &p) == 0) {
        printf("[bridge] cam%d IR : fx=%.1f fy=%.1f cx=%.1f cy=%.1f\n", c->index, p.fxir, p.fyir, p.cxir, p.cyir);
        printf("[bridge] cam%d RGB: fx=%.1f fy=%.1f cx=%.1f cy=%.1f\n", c->index, p.fxrgb, p.fyrgb, p.cxrgb, p.cyrgb);
        // 0번은 1대일 때와 같은 파일 이름, 1번은 _1 을 붙인다
        std::string fname = c->index == 0 ? "hp60c_params.txt" : "hp60c_params_" + std::to_string(c->index) + ".txt";
        if (FILE* fp = fopen(fname.c_str(), "w")) {
            fprintf(fp, "fxir=%.6f\nfyir=%.6f\ncxir=%.6f\ncyir=%.6f\n", p.fxir, p.fyir, p.cxir, p.cyir);
            fprintf(fp, "fxrgb=%.6f\nfyrgb=%.6f\ncxrgb=%.6f\ncyrgb=%.6f\n", p.fxrgb, p.fyrgb, p.cxrgb, p.cyrgb);
            fprintf(fp, "T1=%.6f\nT2=%.6f\nT3=%.6f\n", p.T1, p.T2, p.T3);
            fclose(fp);
        }
    }

    AS_CAM_Stream_Cb_s cb{};
    cb.callback = onNewFrame;
    cb.privateData = c;
    AS_SDK_RegisterStreamCallback(cam, &cb);
    if (AS_SDK_StartStream(cam) != 0) {
        fprintf(stderr, "[bridge] cam%d StartStream failed\n", c->index);
        AS_SDK_CloseCamera(cam);
        return false;
    }
    c->handle = cam;
    c->key = key;
    c->opened_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
    printf("[bridge] cam%d streaming started -> %s\n", c->index, c->shm_name.c_str());
    return true;
}

static void stopCamera(CamSlot& c) {
    if (!c.handle) return;
    AS_SDK_StopStream(c.handle);
    AS_SDK_CloseCamera(c.handle);
    AS_SDK_DestoryCamHandle(c.handle);
    c.handle = nullptr;
    c.key.clear();
}

static void onAttached(AS_CAM_ATTR_S* attr, void*) {
    std::lock_guard<std::mutex> lock(g_cam_mutex);
    printf("[bridge] onAttached\n");
    if (openCount() >= g_max_cams) return;
    AS_CAM_PTR cam = nullptr;
    if (AS_SDK_CreateCamHandle(cam, attr) != 0) {
        fprintf(stderr, "[bridge] CreateCamHandle failed\n");
        return;
    }
    if (!startCamera(cam)) AS_SDK_DestoryCamHandle(cam);
}

// 분리 이벤트에는 어느 카메라인지 알려 주는 핸들이 없고, location_path 도 비어서 온다 (11/27 실측).
// 그래서 여기서는 표시만 하고, main 루프가 "분리 직후 프레임이 끊긴 카메라"만 닫는다.
// 닫힌 칸은 비워 두므로 다시 꽂으면 onAttached 가 같은 번호로 다시 연다. 나머지 카메라는 계속 돈다.
static std::atomic<int64_t> g_detach_ms{0};
static constexpr int64_t STARTUP_GRACE_MS = 5000;

static int64_t nowMs() {
    return std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
}

static void onDetached(AS_CAM_ATTR_S*, void*) {
    printf("[bridge] Camera detached -> closing the camera whose frames stopped. Re-plug to reopen.\n");
    g_detach_ms = nowMs();
}

int main(int argc, char* argv[]) {
    SetConsoleCtrlHandler(ctrl_handler, TRUE);
    setvbuf(stdout, nullptr, _IONBF, 0);  // 파이프로 실행해도 메시지가 바로 보이게
    g_config_dir = argc > 1 ? argv[1] : "configurationfiles";
    if (argc > 2) {
        int n = atoi(argv[2]);
        g_max_cams = (n >= 1 && n <= MAX_CAMS) ? n : MAX_CAMS;
    }
    printf("[bridge] Config dir: %s, max cameras: %d\n", g_config_dir.c_str(), g_max_cams);
    {
        fs::path ports = argc > 3 ? fs::path(argv[3]) : fs::path("hp60c_ports.txt");
        if (argc <= 3 && !fs::exists(ports)) {
            char exe[MAX_PATH] = {};
            GetModuleFileNameA(nullptr, exe, MAX_PATH);
            ports = fs::path(exe).parent_path() / "hp60c_ports.txt";
        }
        if (!loadPortMap(ports))
            printf("[bridge] No ports file (%s): camera numbers follow plug order\n", ports.string().c_str());
    }

    for (int i = 0; i < g_max_cams; ++i) {
        g_cams[i].index = i;
        if (!createShm(g_cams[i])) return 1;
    }

    if (AS_SDK_Init() != 0) { fprintf(stderr, "[bridge] AS_SDK_Init failed\n"); return 1; }
    printf("[bridge] SDK initialized. Waiting for camera(s)...\n");

    AS_LISTENER_CALLBACK_S listener{};
    listener.onAttached = onAttached;
    listener.onDetached = onDetached;
    listener.privateData = nullptr;
    AS_SDK_StartListener(listener, AS_LISTENNER_TYPE_USB, true);

    // Windows SDK 는 이미 꽂혀 있는 카메라에 대해 onAttached 를 안 부를 때가 있어(11/27 확인) 목록에서 직접 연다
    std::this_thread::sleep_for(std::chrono::seconds(2));
    {
        std::lock_guard<std::mutex> lock(g_cam_mutex);
        if (openCount() < g_max_cams) {
            std::list<AS_CAM_PTR> devs;
            int rc = AS_SDK_GetCameraList(devs);
            printf("[bridge] GetCameraList rc=%d, %zu camera(s)\n", rc, devs.size());
            for (AS_CAM_PTR cam : devs) {
                if (openCount() >= g_max_cams) break;
                startCamera(cam);  // 이미 연 카메라(같은 USB 포트)는 건너뜀
            }
        }
        printf("[bridge] %d camera(s) streaming. Plug in more and they open automatically. (Ctrl+C to stop)\n", openCount());
        if (openCount() < g_max_cams)
            printf("[bridge] If a plugged-in camera is not found, unplug and re-plug it (known SDK issue).\n");
    }

    uint64_t last[MAX_CAMS] = {};
    uint64_t seen[MAX_CAMS] = {};      // 마지막으로 본 프레임 수
    int64_t progress_ms[MAX_CAMS] = {}; // 프레임이 마지막으로 늘어난 시각
    auto t0 = std::chrono::steady_clock::now();
    while (g_running) {
        std::this_thread::sleep_for(std::chrono::milliseconds(100));
        auto now = std::chrono::steady_clock::now();
        int64_t ms = nowMs();

        // 분리 이벤트 후 10초 안에, 1.5초 넘게 프레임이 안 오는 카메라만 닫는다.
        // 단, 연 지 5초가 안 된 카메라는 제외 (11/30: 측면을 꽂은 직후 정면을 뽑자, 첫 프레임을
        // 기다리던 측면까지 "멈춤"으로 보고 닫아 버림)
        {
            std::lock_guard<std::mutex> lock(g_cam_mutex);
            for (int i = 0; i < g_max_cams; ++i) {
                uint64_t n = g_cams[i].cb_count.load();
                if (n != seen[i] || !g_cams[i].handle) { seen[i] = n; progress_ms[i] = ms; }
            }
            int64_t det = g_detach_ms.load();
            if (det && ms - det < 10000) {
                for (int i = 0; i < g_max_cams; ++i) {
                    if (g_cams[i].handle && ms - g_cams[i].opened_ms > STARTUP_GRACE_MS &&
                        ms - progress_ms[i] > 1500 && progress_ms[i] < det + 1500) {
                        printf("[bridge] cam%d stopped sending frames -> closed (%s). Re-plug to reopen as cam%d.\n",
                               i, g_cams[i].key.c_str(), i);
                        stopCamera(g_cams[i]);
                    }
                }
            }
        }
        if (now - t0 >= std::chrono::seconds(5)) {  // 5초마다 카메라별 fps 한 줄
            printf("[bridge]");
            for (int i = 0; i < g_max_cams; ++i) {
                uint64_t n = g_cams[i].cb_count.load();
                if (g_cams[i].handle) printf("  cam%d %.1f fps", i, (n - last[i]) / 5.0);
                else printf("  cam%d -", i);
                last[i] = n;
            }
            printf("\n");
            t0 = now;
        }
    }

    printf("\n[bridge] Stopping...\n");
    {
        std::lock_guard<std::mutex> lock(g_cam_mutex);
        for (int i = 0; i < g_max_cams; ++i) stopCamera(g_cams[i]);
    }
    AS_SDK_StopListener();
    AS_SDK_Deinit();
    for (int i = 0; i < g_max_cams; ++i) {
        if (g_cams[i].shm) UnmapViewOfFile(g_cams[i].shm);
        if (g_cams[i].map) CloseHandle(g_cams[i].map);
    }
    printf("[bridge] Done.\n");
    return 0;
}
