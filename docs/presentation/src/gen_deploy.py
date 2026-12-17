# ruff: noqa: E501 — SVG 태그 문자열은 한 줄로 둔다
"""발표용 장치 배치 — config/devices.yaml · hanbang_v2.yaml 기본값 (PR #297)."""

import sys

from svgkit import INK, SUB, C, Svg

g = Svg(1600, 900, "장치 배치 — 인터넷 없이 노트북 한 대")

# 노트북
LX, LY, LW, LH = 40, 115, 900, 735
s, f = C["hw"]
g.raw(
    f'<rect x="{LX}" y="{LY}" width="{LW}" height="{LH}" rx="18" fill="#FAFBFC" stroke="{s}" stroke-width="3"/>'
)
g.text(LX + 28, LY + 46, "노트북 — Intel Core Ultra 5 225H · Windows 11", 24, 700)
g.text(LX + 28, LY + 76, "OpenVINO 로 모델을 칩에 나눠 올림", 17, 400, SUB)

CY, CW, CH = LY + 105, 270, 330
chips = [
    (
        "iGPU",
        [
            "음성 인식",
            "Whisper large-v3-turbo INT8",
            "",
            "언어 모델",
            "Phi-4-mini INT4",
            "(규칙이 못 알아들은 말만)",
        ],
    ),
    (
        "CPU",
        [
            "조각 분할 YOLO (soma_seg)",
            "손바닥 분할 (hand3)",
            "손 찾기 MediaPipe",
            "",
            "큐브 판독 (깊이 + 색 계산)",
            "두뇌 · 가드레일 · Skill",
        ],
    ),
    (
        "NPU",
        [
            "기본 설정에서는 비어 있음",
            "",
            "12/14 실물 시험은",
            "조각 분할을 NPU 에서",
            "(앱 안 31.8ms)",
        ],
    ),
]
for i, (name, lines) in enumerate(chips):
    x = LX + 28 + i * (CW + 17)
    kind = "ai" if name != "NPU" else "hw"
    st, fi = C[kind]
    dash = ' stroke-dasharray="8 5"' if name == "NPU" else ""
    g.raw(
        f'<rect x="{x}" y="{CY}" width="{CW}" height="{CH}" rx="12" fill="{fi}" stroke="{st}" stroke-width="2.5"{dash}/>'
    )
    g.text(x + CW / 2, CY + 44, name, 28, 800, INK, "middle")
    for j, ln in enumerate(lines):
        bold = 700 if ln and j in (0, 3) and name == "iGPU" else 400
        g.text(x + CW / 2, CY + 88 + j * 34, ln, 17, bold, SUB if bold == 400 else INK, "middle")

# 소프트웨어 층
SY = CY + CH + 30
g.box(LX + 28, SY, 250, 110, "데스크톱 런처", ["Electron", "서버를 켜고 다시 켬"], "out", size=20)
g.box(
    LX + 323,
    SY,
    250,
    110,
    "앱 서버",
    ["Python 한 프로세스", "스레드: 귀 · 눈 · 판독 · 두뇌"],
    "calc",
    size=20,
)
g.box(LX + 618, SY, 254, 110, "화면", ["브라우저 창", "WebSocket 10Hz"], "out", size=20)
g.arrow([(LX + 278, SY + 55), (LX + 323, SY + 55)])
g.arrow([(LX + 573, SY + 55), (LX + 618, SY + 55)], both=True)
g.text(
    LX + 28, SY + 160, "모델 · 장치 이름은 config/ 에서 읽음 (코드에 직접 쓰지 않음)", 16, 400, SUB
)

# 바깥 장치
DX, DW = 1060, 500
devs = [
    ("hw", "위 카메라 HP60C", ["색 + 깊이 · 작업대 전체 · 조각 · 손 · 큐브"]),
    ("hw", "측면 카메라 HP60C", ["큐브를 옆에서 · 손바닥 화면"]),
    ("hw", "손목 카메라 2대 (USB)", ["집기 전 맞추기 보조 · 기본 꺼짐"]),
    ("human", "마이크 · 스피커", ["호출어 “써스데이” · 짧게 대답"]),
    ("safe", "Pico 2 W 비상 정지", ["빨간 · 초록 버튼"]),
    ("hw", "로봇팔 2대 (SO-101 팔로워)", ["관절 6개씩 · 서보 게인 P32 I2 D32"]),
]
y = LY
for k, t, ln in devs:
    h = 100
    g.box(DX, y, DW, h, t, ln, k, size=20)
    if t.startswith("로봇팔"):
        g.arrow(
            [(DX + DW / 2, y - 25), (DX + DW / 2, y)],
            color="red",
            label="UART",
            lx=DX + DW / 2 + 50,
            ly=y - 6,
        )
    else:
        g.arrow(
            [(LX + LW, y + h / 2), (DX, y + h / 2)],
            color="red" if k == "safe" else "ink",
            both=True,
            label="USB",
            lx=(LX + LW + DX) / 2,
            ly=y + h / 2 - 8,
        )
    y += h + 25
g.save(sys.argv[1])
