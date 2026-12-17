# ruff: noqa: E501 — SVG 태그 문자열은 한 줄로 둔다
"""발표용 정지 경로 — Pico 비상 정지와 다시 켜기 (firmware/pico_estop, PR #273 · #297)."""

import sys

from svgkit import INK, SUB, Svg

g = Svg(1600, 900, "비상 정지 — 노트북이 아니라 Pico 가 팔을 세운다")

# 배선
WY = 120
g.box(40, WY, 300, 90, "노트북", ["앱 · 모델 · 팔 명령"], "hw")
g.box(560, WY, 330, 90, "Pico 2 W", ["팔 신호선 가운데에 낌"], "safe")
g.box(1110, WY, 450, 90, "팔 2대 서보 기판 → 모터 12개", ["팔마다 6개"], "hw")
g.arrow([(340, WY + 45), (560, WY + 45)], label="USB (가상 COM 3개)", lx=450, ly=WY + 37, both=True)
g.arrow(
    [(890, WY + 45), (1110, WY + 45)],
    color="red",
    label="서보 신호 UART",
    lx=1000,
    ly=WY + 37,
    both=True,
)

# 정지 순서
SY = 280
steps = [
    ("human", "① 빨간 버튼", ["사람이 누름"]),
    ("safe", "② Pico 가 바로 세움", ["모터 목표 = 지금 위치", "노트북 명령은 막음"]),
    ("hw", "③ 두 팔이 그 자리에 섬", ["노트북이 느려도 상관없음"]),
    ("calc", "④ 앱도 따라 멈춤", ["Pico 상태를 0.5초마다 읽음", "“빨간 버튼을 돌려 주세요”"]),
]
xs = [40, 410, 780, 1150]
for x, (k, t, ln) in zip(xs, steps, strict=False):
    g.box(x, SY, 340 if x < 1150 else 410, 120, t, ln, k)
for a, b in zip(xs, xs[1:], strict=False):
    g.arrow([(a + 340, SY + 60), (b, SY + 60)], color="red" if a < 780 else "ink")

RY = 470
steps2 = [
    ("human", "⑤ 빨간 버튼 돌리고 초록 버튼", ["푸는 건 사람만 (노트북은 못 품)"]),
    (
        "calc",
        "⑥ 앱이 다시 켜짐",
        ["종료 코드 75 → 런처가 서버만 다시 켬", "1분에 3번 넘으면 멈추고 알림"],
    ),
    ("calc", "⑦ 켜자마자 팔을 접음", ["“팔을 접을게요”", "집게가 반쯤 닫혀 있어도 접음"]),
]
xs2 = [40, 560, 1110]
for x, (k, t, ln) in zip(xs2, steps2, strict=False):
    g.box(x, RY, 450, 120, t, ln, k)
g.arrow([(1355, SY + 120), (1355, SY + 150), (265, SY + 150), (265, RY)])
for a, b in zip(xs2, xs2[1:], strict=False):
    g.arrow([(a + 450, RY + 60), (b, RY + 60)])


# 숫자 칸
def tile(x, y, w, h, head, big, unit, notes, accent):
    g.raw(
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="14" fill="#fff" stroke="#D5DAE3" stroke-width="2"/>'
    )
    g.raw(f'<rect x="{x}" y="{y}" width="8" height="{h}" rx="4" fill="{accent}"/>')
    g.text(x + 32, y + 42, head, 20, 700, INK)
    g.text(x + 32, y + 112, big, 64, 800, INK)
    g.text(x + 32 + len(big) * 37 + 14, y + 112, unit, 26, 600, SUB)
    for i, n in enumerate(notes):
        g.text(x + 32, y + 148 + i * 26, n, 17, 400, SUB)


TY = 650
tile(
    40,
    TY,
    560,
    200,
    "Pico 가 세울 때 — 정지 명령까지 최대",
    "3.16",
    "ms",
    ["120/120 시행, 모터 1,440개 모두 섬"],
    "#C7372F",
)
tile(
    640,
    TY,
    560,
    200,
    "노트북이 세울 때 — 정지 명령까지 최대",
    "20.34",
    "ms",
    ["가운데값 3.55~10.03ms · 늦어짐에 상한이 없음"],
    "#5A6478",
)
g.text(1240, TY + 40, "측정 조건", 18, 700, INK)
for i, t in enumerate(
    [
        "두 팔이 움직이는 중에 세움",
        "같은 조건에서 경로마다 5회씩",
        "실험용 펌웨어 (12/09, #194)",
        "",
        "12/16 부터 손 감지 정지는 끄고",
        "정지는 Pico · 화면 ■ · “멈춰” 로만",
    ]
):
    g.text(1240, TY + 72 + i * 26, t, 16, 400, SUB)
g.save(sys.argv[1])
