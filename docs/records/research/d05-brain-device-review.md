# D-05 검토 과정: 두뇌 장치 비교 (11/26)

결론: 노트북 하나로 시작하기로 했다(D-05). 이 문서는 그 결정을 내리기 전에 비교한 내용을 보관한다.

- 지금 맞는 결정: [decisions.md](../../plan/decisions.md) D-05
- 20종 상세 조사: [edge-devices.md](edge-devices.md)

**질문이었던 것:** AI(음성 인식·물체 인식·LLM)를 어디서 돌릴까? 강사님 의견: Raspberry Pi 성능이 부족하면 가속 모듈을 붙이거나, 노트북도 Edge AI이므로 상관없음.

**우리가 돌려야 하는 것:** ① 음성 인식(상시) ② 물체 인식(상시) ③ 로컬 LLM 3~4B급(명령마다) ④ 로봇 제어. **③ LLM이 가장 무겁고 장치 선택을 좌우합니다.**

### 비교표 (요약)

| 장치 | AI 성능 (제조사 발표) | 물체 인식 | 로컬 LLM | 도구 (Intel 스택과 호환) | 가격 (발표·소매) | 우리 적합도 |
|---|---|---|---|---|---|---|
| **① 현재 노트북** Core Ultra 5 225H | CPU + iGPU + NPU | ✅ NPU·iGPU | ✅ iGPU (속도는 M1 실측) | ✅ OpenVINO·Geti 그대로 | **보유 (0원)** | ⭐⭐⭐ 기본 |
| **② Intel 미니 PC** Core Ultra Series 3 (Panther Lake) | 최신 NPU + Arc iGPU | ✅ | ✅ 노트북보다 강함 | ✅ 그대로. **Intel Physical AI 런타임의 공식 대상 CPU** | 약 $760~$2,000 | ⭐⭐ 작게 만들고 싶을 때 |
| **③ Raspberry Pi 5 (CPU만)** | 가속기 없음 | 🔶 느림 | ❌ 아주 작은 모델만 | ✅ OpenVINO가 ARM64 CPU 지원 | 보유 | ⭐ 보조 장치로만 |
| **④ Pi 5 + AI HAT+** Hailo-8L / Hailo-8 | 13 / 26 TOPS (INT8) | ✅ 빠름 | ❌ 비전 전용 | ❌ Hailo 전용 형식(HEF)으로 변환 필요, 변환은 x86 Linux·WSL2에서만 | $70 / $110 | ⭐ 인식만 떼어 낼 때 |
| **⑤ Pi 5 + AI HAT+ 2** Hailo-10H, RAM 8GB | 40 TOPS (INT4) | ✅ (HAT+ 26 TOPS와 비슷하다고 발표) | 🔶 소형 LLM 가능하나 **리뷰에서 Pi CPU가 더 빨랐음** | ❌ ④와 같음, 지원 모델이 Hailo 목록으로 제한 | 약 $130 | ⭐ |
| **⑥ NVIDIA Jetson Orin Nano Super** RAM 8GB | 67 TOPS | ✅ | ✅ 소형 LLM 가능 | ❌ CUDA·TensorRT (NVIDIA 스택). OpenVINO·Geti 경험을 못 씀 | $249 (재고 부족 보고) | ⭐ 성능은 좋으나 스택이 다름 |
| **⑦ Rockchip RK3588 보드** (Orange Pi 5 등) | NPU 6 TOPS | ✅ 빠름 | 🔶 RKLLM, 8비트만, NPU 이점 불분명 | ❌ RKNN 전용 도구 | 약 $100~ | ❌ |
| **⑧ Intel Neural Compute Stick 2** | — | — | — | ❌ **단종, OpenVINO 2025.1부터 미지원** | — | ❌ 쓰지 말 것 |

> 성능·가격은 제조사 발표와 리뷰 기준이며 우리 장비에서 측정한 값이 아닙니다. TOPS는 정밀도(INT8/INT4)와 측정 방식이 달라 장치끼리 직접 비교하기 어렵습니다.

### 구성 방식

| 구성 | 설명 | 장점 | 단점 |
|---|---|---|---|
| **A. 노트북 하나** | ①에서 전부 | 가장 단순, 추가 비용 0, 배운 스택 그대로 | 장치가 큼 |
| **B. Intel 미니 PC 하나** | ②에서 전부 | 작고 같은 스택, Intel 공식 로봇 두뇌 방향과 일치 | 구매 비용·배송 시간 |
| **C. 계층형** | Pi(+HAT)가 카메라·인식·조명 같은 "현장 손발", 노트북이 음성·LLM·계획 | "현장 장치 + 엣지 서버" 구조로 설명하기 좋음 | 장치 간 통신·변환 작업 추가, 3주 일정에 부담 |

**당시 추천:** **A로 시작**해서 M1~M3를 진행하고, 강사님이 소형·계층 구조를 원하시면 **C를 M4 확장**으로 둔다. 예산이 있으면 B로 옮기는 건 코드 수정 없이 가능(같은 Intel 스택).

**출처**
- Raspberry Pi: [AI HAT+](https://www.raspberrypi.com/products/ai-hat/) · [AI HAT+ 2 발표](https://www.raspberrypi.com/news/introducing-the-raspberry-pi-ai-hat-plus-2-generative-ai-on-raspberry-pi-5/) · [Jeff Geerling AI HAT+ 2 리뷰](https://jeffgeerling.com/blog/2026/raspberry-pi-ai-hat-2) · [CNX Software](https://www.cnx-software.com/2026/01/15/raspberry-pi-ai-hat-2-targets-generative-ai-llm-vlm-with-hailo-10h-accelerator/) · [Pi에서 OpenVINO로 YOLO 실행](https://www.raspberrypi.com/news/run-ultralytics-yolo-on-raspberry-pi-with-openvino/)
- Hailo 변환 도구: [Ultralytics Hailo 가이드](https://docs.ultralytics.com/integrations/hailo) · [Hailo 커뮤니티 (x86 Ubuntu·WSL2 공식 지원)](https://community.hailo.ai/t/converting-yolov8n-onnx-to-hef-on-windows/17835)
- NVIDIA: [Jetson Orin Nano Super](https://www.nvidia.com/en-us/autonomous-machines/embedded-systems/jetson-orin/nano-super-developer-kit) · [Tom's Hardware](https://www.tomshardware.com/tech-industry/artificial-intelligence/nvidia-launches-new-usd249-ai-development-board-that-does-67-tops)
- Rockchip: [RKLLM 소개 (CNX Software)](https://www.cnx-software.com/2024/07/15/rockchip-rkllm-toolkit-npu-accelerated-large-language-models-rk3588-rk3588s-rk3576/)
- Intel: [NCS2 OpenVINO 지원 안내](https://www.intel.com/content/www/us/en/support/articles/000057224/boards-and-kits.html) · Panther Lake 미니 PC 가격 [Notebookcheck](https://www.notebookcheck.net/Minisforum-releases-new-Panther-Lake-powered-mini-PC-with-launch-discounts.1353400.0.html) · [Wccftech (ASUS NUC 16 Pro)](https://wccftech.com/asus-debuts-nuc-16-pro-with-intel-core-ultra-x7-358h-at-1600/amp/)
