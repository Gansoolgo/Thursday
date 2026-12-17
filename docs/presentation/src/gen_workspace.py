# ruff: noqa: E501 — SVG 태그 문자열은 한 줄로 둔다
"""발표용 작업대 배치도 SVG. 값은 config/ 에서 그대로 옮김 (12/17, PR #297 기준)."""

import sys
from pathlib import Path

OUT = Path(sys.argv[1])
S = 1.2  # px / mm
X0, YTOP, YMAX = 130, 120, 560


def px(x, y):
    return X0 + x * S, YTOP + (YMAX - y) * S


F = "font-family=\"'Malgun Gothic','Apple SD Gothic Neo',sans-serif\""
BLUE, ORANGE = "#1F5FBF", "#C0561B"
o = []
a = o.append
a(f'<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="900" viewBox="0 0 1600 900" {F}>')
a('<rect width="1600" height="900" fill="#ffffff"/>')
a(
    '<text x="60" y="62" font-size="34" font-weight="700" fill="#1B2A4A">작업대 배치 — 위에서 본 그림 (mm)</text>'
)

# 매트 밖 (받침 쪽)
x1, y1 = px(0, YMAX)
x2, y2 = px(600, 450)
a(f'<rect x="{x1}" y="{y1}" width="{x2 - x1}" height="{y2 - y1}" fill="#F4F5F7"/>')
# 구역
zones = [(230, 450, "#DCE8FA"), (110, 230, "#FFF0B3"), (0, 110, "#E3F1DF")]
for lo, hi, c in zones:
    x1, y1 = px(0, hi)
    x2, y2 = px(600, lo)
    a(f'<rect x="{x1}" y="{y1}" width="{x2 - x1}" height="{y2 - y1}" fill="{c}"/>')
x1, y1 = px(0, 450)
x2, y2 = px(600, 0)
a(
    f'<rect x="{x1}" y="{y1}" width="{x2 - x1}" height="{y2 - y1}" fill="none" stroke="#33415C" stroke-width="3"/>'
)
# 빨간 테이프 선 = 띠 경계
for yy in (110, 230):
    x1, y1 = px(0, yy)
    x2, _ = px(600, yy)
    a(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y1}" stroke="#D64545" stroke-width="2.5"/>')
# x 300 나눔선
x1, y1 = px(300, 450)
_, y2 = px(300, 0)
a(
    f'<line x1="{x1}" y1="{y1}" x2="{x1}" y2="{y2}" stroke="#5A6478" stroke-width="2" stroke-dasharray="8 6"/>'
)


# 구역 이름
def label(x, y, t, c, size=22, w=700, anchor="middle", bg=None):
    X, Y = px(x, y)
    if bg:
        bw = len(t.replace("&gt;", ">").replace("&lt;", "<")) * size * 0.62 + 28
        a(
            f'<rect x="{X - bw / 2}" y="{Y - size - 4}" width="{bw}" height="{size + 16}" rx="8" fill="{bg}"/>'
        )
    a(
        f'<text x="{X}" y="{Y}" font-size="{size}" font-weight="{w}" fill="{c}" text-anchor="{anchor}">{t}</text>'
    )


label(300, 425, "로봇 구역  y &gt; 230", "#2B4C8C", bg="#DCE8FA")
label(300, 30, "사람 구역  y &lt; 110", "#2F6B2F", bg="#E3F1DF")
label(150, 162, "건넴 띠 · 팔 1 쪽", "#8A6400", 20)
label(450, 162, "건넴 띠 · 팔 2 쪽", "#8A6400", 20)

# 칸
slots = {
    "S1": (135, 365, 1),
    "S2": (215, 365, 1),
    "S3": (135, 295, 1),
    "S4": (385, 365, 2),
    "S5": (465, 365, 2),
    "S6": (385, 295, 2),
    "S7": (465, 295, 2),
    "H1": (60, 130, 1),
    "H2": (520, 130, 2),
}
for n, (cx, cy, arm) in slots.items():
    X, Y = px(cx - 25, cy + 25)
    c = BLUE if arm == 1 else ORANGE
    fill = "#FFFFFF" if n[0] == "S" else "#FFF8E6"
    dash = "" if n[0] == "S" else ' stroke-dasharray="7 4"'
    a(
        f'<rect x="{X}" y="{Y}" width="{50 * S}" height="{50 * S}" rx="4" fill="{fill}" stroke="{c}" stroke-width="3.5"{dash}/>'
    )
    a(
        f'<text x="{X + 25 * S}" y="{Y + 25 * S + 8}" font-size="22" font-weight="700" fill="{c}" text-anchor="middle">{n}</text>'
    )

# 기다리는 자리 (handover_band.yaml wait_mm)
for (wx, wy), c in (((150, 255), BLUE), ((450, 255), ORANGE)):
    X, Y = px(wx, wy)
    a(f'<circle cx="{X}" cy="{Y}" r="9" fill="#fff" stroke="{c}" stroke-width="3.5"/>')
    a(f'<text x="{X + 16}" y="{Y + 7}" font-size="17" fill="{c}">기다리는 자리</text>')

# 팔 받침 (robot_calibration.yaml)
for (bx, by), c, n in (((53, 509), BLUE, "1"), ((530, 524), ORANGE, "2")):
    X, Y = px(bx, by)
    a(f'<circle cx="{X}" cy="{Y}" r="24" fill="{c}"/>')
    a(
        f'<text x="{X}" y="{Y + 9}" font-size="24" font-weight="700" fill="#fff" text-anchor="middle">{n}</text>'
    )
    dx = 34 if n == "1" else -34
    anc = "start" if n == "1" else "end"
    a(
        f'<text x="{X + dx}" y="{Y + 8}" font-size="19" font-weight="700" fill="{c}" text-anchor="{anc}">팔 {n} 받침</text>'
    )

# 축 눈금
for v in range(0, 601, 100):
    X, Y = px(v, 0)
    a(f'<text x="{X}" y="{Y + 26}" font-size="15" fill="#5A6478" text-anchor="middle">{v}</text>')
for v in (0, 110, 230, 450):
    X, Y = px(0, v)
    a(f'<text x="{X - 12}" y="{Y + 5}" font-size="15" fill="#5A6478" text-anchor="end">{v}</text>')
X, Y = px(300, 0)
a(
    f'<text x="{X}" y="{Y + 58}" font-size="20" font-weight="700" fill="#33415C" text-anchor="middle">▲ 사용자 자리</text>'
)
X, Y = px(0, 0)
a(f'<circle cx="{X}" cy="{Y}" r="6" fill="#D64545"/>')

# 오른쪽 설명
LX = 930
rows = [
    ("#E3F1DF", "사람 구역", "사람이 조립하는 곳"),
    ("#FFF0B3", "건넴 띠  y 110~230", "손을 펴고 멈추면 그 쪽 팔이 손 위에 놓음"),
    ("#DCE8FA", "로봇 구역", "수납칸 S1~S7, 팔이 일하는 곳"),
]
y = 180
a(f'<text x="{LX}" y="{y - 40}" font-size="24" font-weight="700" fill="#1B2A4A">구역</text>')
for c, t, d in rows:
    a(f'<rect x="{LX}" y="{y - 22}" width="30" height="30" rx="4" fill="{c}" stroke="#9AA3B5"/>')
    a(f'<text x="{LX + 44}" y="{y}" font-size="21" font-weight="700" fill="#1B2A4A">{t}</text>')
    a(f'<text x="{LX + 44}" y="{y + 28}" font-size="18" fill="#4A5468">{d}</text>')
    y += 78
y += 20
a(f'<text x="{LX}" y="{y}" font-size="24" font-weight="700" fill="#1B2A4A">칸 (50×50)</text>')
y += 40
items = [
    (
        f'<rect x="{LX}" y="{{y}}" width="30" height="30" rx="4" fill="#fff" stroke="{BLUE}" stroke-width="3.5"/>',
        "팔 1 쪽 칸 (S1~S3, H1)",
    ),
    (
        f'<rect x="{LX}" y="{{y}}" width="30" height="30" rx="4" fill="#fff" stroke="{ORANGE}" stroke-width="3.5"/>',
        "팔 2 쪽 칸 (S4~S7, H2)",
    ),
    (
        f'<rect x="{LX}" y="{{y}}" width="30" height="30" rx="4" fill="#FFF8E6" stroke="#5A6478" stroke-width="3.5" stroke-dasharray="7 4"/>',
        "H1 · H2 전달 칸 — 손이 안 오면 여기 놓음",
    ),
    (
        f'<line x1="{LX}" y1="{{y15}}" x2="{LX + 30}" y2="{{y15}}" stroke="#5A6478" stroke-width="2.5" stroke-dasharray="8 6"/>',
        "x 300 — 왼쪽은 팔 1, 오른쪽은 팔 2",
    ),
    (
        f'<line x1="{LX}" y1="{{y15}}" x2="{LX + 30}" y2="{{y15}}" stroke="#D64545" stroke-width="3"/>',
        "빨간 테이프 선 (띠 경계)",
    ),
]
for shape, t in items:
    a(shape.replace("{y}", str(y - 22)).replace("{y15}", str(y - 7)))
    a(f'<text x="{LX + 44}" y="{y}" font-size="19" fill="#1B2A4A">{t}</text>')
    y += 44
a(
    f'<text x="{LX}" y="{y + 20}" font-size="15" fill="#7A8396">값: config/zones.yaml · slots_soma.yaml · handover_band.yaml · robot_calibration.yaml</text>'
)
a("</svg>")
OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text("\n".join(o), encoding="utf-8")
print(OUT)
