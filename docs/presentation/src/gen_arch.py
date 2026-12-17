# ruff: noqa: E501 — SVG 태그 문자열은 한 줄로 둔다
"""발표용 전체 구조 (PR #297 기준 코드 대조)."""

import sys

from svgkit import Svg

g = Svg(1600, 900, "시스템 구조 — 노트북 한 대에서 보고 · 듣고 · 판단하고 · 건넨다")

# 열 x, 행 y
X1, X2, X3, X4, X5 = 40, 300, 665, 1010, 1290
W1, W2, W3, W4, W5 = 210, 280, 290, 210, 270
R1, R2, R3, R4 = 140, 290, 440, 590
H = 110

g.group(X1 - 14, 112, W1 + 28, 600, "입력")
g.group(X2 - 14, 112, W2 + 28, 600, "인식")
g.group(X3 - 14, 112, W3 + 28, 600, "판단")
g.group(X4 - 14, 112, X5 + W5 + 14 - (X4 - 14), 600, "실행 · 출력")

# 입력
g.box(X1, R1, W1, H, "마이크", ["사용자 말"], "human")
g.box(X1, R2, W1, H + 150, "위 카메라", ["HP60C 색 + 깊이", "작업대 전체"], "hw")
g.box(X1, R4, W1, H, "측면 카메라", ["HP60C"], "hw")

# 인식
g.box(X2, R1, W2, H, "음성 인식", ["Whisper turbo · GPU"], "ai")
g.box(X2, R2, W2, H, "손 · 손바닥", ["MediaPipe + 손바닥 분할 · CPU"], "ai")
g.box(X2, R3, W2, H, "조각 분할 → 작업대 상태", ["YOLO 분할 · 칸마다 무엇이 있나"], "ai")
g.box(X2, R4, W2, H, "큐브 판독기", ["깊이 높이 + 색으로 쌓인 조각 읽기"], "calc")

# 판단
g.box(X3, R1, W3, H, "명령 이해", ["규칙 먼저", "못 알아들은 말만 Phi-4-mini · GPU"], "calc")
g.box(
    X3,
    R2,
    W3,
    H + 150,
    "두뇌",
    ["0.2초마다 판단", "조립 흐름 · 건네기 · 정리", "무슨 말을 할지"],
    "calc",
    size=24,
)
g.box(X3, R4, W3, H, "판독기 계획", ["다음 조각 · 놓을 자리를 뽑아", "점선으로 고정"], "calc")

# 실행
g.box(
    X4,
    R2,
    W4,
    H + 150,
    "가드레일",
    ["로봇 계획을", "실행 직전에 검사", "", "통과한 Skill만"],
    "safe",
    size=24,
)
g.box(X5, R2, W5, H, "Skill 실행", ["집기 · 손바닥에 놓기", "되돌리기 · 접기"], "calc")
g.box(X5, R3, W5, H, "로봇팔 2대", ["SO-101 팔로워"], "hw", size=23)
g.box(X5, R1, W5, H, "스피커", ["짧게 말하기"], "out")
g.box(X5, R4, W5, H, "화면", ["다음 조각 점선 · 진행 표시"], "out")


def mid(r):
    return r + H / 2


# 입력 → 인식
g.arrow([(X1 + W1, mid(R1)), (X2, mid(R1))])
g.arrow([(X1 + W1, mid(R2)), (X2, mid(R2))])
g.arrow([(X1 + W1, mid(R3)), (X2, mid(R3))])
g.arrow([(X1 + W1, mid(R4)), (X2, mid(R4))])
g.arrow(
    [
        (X1 + W1 / 2, R2 + H + 150),
        (X1 + W1 / 2, R4 - 18),
        (X2 - 30, R4 - 18),
        (X2 - 30, mid(R4) - 22),
        (X2, mid(R4) - 22),
    ]
)
# 인식 → 판단
g.arrow([(X2 + W2, mid(R1)), (X3, mid(R1))], label="글자")
g.arrow([(X2 + W2, mid(R2)), (X3, mid(R2))], label="멈춘 손")
g.arrow([(X2 + W2, mid(R3)), (X3, mid(R3))], label="조각 위치")
g.arrow([(X2 + W2, mid(R4)), (X3, mid(R4))], label="놓인 조각")
g.arrow(
    [(X3 + W3 / 2, R1 + H), (X3 + W3 / 2, R2)],
    label="계획 JSON",
    lx=X3 + W3 / 2 - 70,
    ly=R1 + H + 24,
)
g.arrow(
    [(X3 + W3 / 2, R4), (X3 + W3 / 2, R2 + H + 150)],
    label="이번 조각",
    lx=X3 + W3 / 2 - 62,
    ly=R4 - 12,
)
# 판단 → 실행
g.arrow([(X3 + W3, mid(R2) + 75), (X4, mid(R2) + 75)], color="red")
g.arrow([(X4 + W4, mid(R2)), (X5, mid(R2))], color="red")
g.arrow([(X5 + W5 / 2, R2 + H), (X5 + W5 / 2, R3)])
g.arrow(
    [
        (X3 + W3 - 40, R2),
        (X3 + W3 - 40, R1 + H + 22),
        (X4 + 40, R1 + H + 22),
        (X4 + 40, mid(R1)),
        (X5, mid(R1)),
    ],
    color="ink",
    label="말",
    lx=X4 + 110,
    ly=mid(R1) - 8,
)
g.arrow([(X3 + W3, mid(R4)), (X5, mid(R4))], label="점선 · 진행", lx=X4 + 110, ly=mid(R4) - 8)

# Pico
PY = 735
g.box(
    X4,
    PY,
    W4 + W5 + 60,
    100,
    "Pico 비상 정지 (별도 보드)",
    [
        "빨간 버튼 → 모터를 그 자리에 세움 · 노트북 명령을 막음",
        "초록 버튼 → 앱이 다시 켜지고 팔을 접음",
    ],
    "safe",
    size=21,
    sub=16,
)
g.arrow(
    [
        (X5 + W5 - 60, PY),
        (X5 + W5 - 60, PY - 12),
        (X5 + W5 + 24, PY - 12),
        (X5 + W5 + 24, mid(R3)),
        (X5 + W5, mid(R3)),
    ],
    color="red",
    label="직접 세움",
    lx=X5 + W5 - 40,
    ly=PY - 20,
)
g.arrow(
    [(X5 - 30, PY), (X5 - 30, R2 + H - 20), (X5, R2 + H - 20)],
    color="red",
    dash=True,
    label="상태 → 앱도 멈춤",
    lx=X5 - 30,
    ly=R4 + H + 22,
)

# 약속
g.box(
    X1,
    PY,
    X3 + W3 - X1,
    100,
    "LLM 은 모터를 직접 움직이지 않는다",
    [
        "말 → 계획 JSON → 가드레일 → 등록된 Skill 만 실행",
        "조립 순서 · 정지는 규칙과 계산으로 정한다",
    ],
    "calc",
    size=21,
    sub=16,
)

g.legend(
    X1,
    875,
    [
        ("ai", "학습한 AI 모델"),
        ("calc", "규칙 · 계산"),
        ("safe", "안전"),
        ("hw", "장치"),
        ("out", "출력"),
        ("human", "사람"),
    ],
    gap=185,
)
g.save(sys.argv[1])
