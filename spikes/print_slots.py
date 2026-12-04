"""정리칸(수납칸 7개 + 전달 칸 2개) 1:1 인쇄본 만들기 (#167).

좌표 = 매트 눈금 (D-16): 원점 = 사용자 자리에서 본 매트 왼쪽 아래 (0, 0), x 오른쪽, y 로봇 쪽, mm.
배치 = 12/04 다시 정한 자리 (팔 1 수납칸 3 · 팔 2 수납칸 4) + 전달 칸 양쪽. 칸 좌표 표는 docs/plan/slots-soma.md.

칸은 테두리만 붙인다 (안쪽을 오려 내 매트가 보이게). 그래서
  1쪽 = 실제 크기 테두리 9개 + 100mm 자 (오려 내는 종이)
  2쪽 = 붙일 자리 배치도 (축소) + 좌표 표

    python spikes/print_slots.py            → docs/print/ 에 PDF 1개 + 쪽마다 SVG

그림만 그린다 (팔을 움직이지 않음). matplotlib 만 쓴다.
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from matplotlib.backends.backend_pdf import PdfPages  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402

OUT_DIR = Path(__file__).resolve().parents[1] / "docs" / "print"
STEM = "slots-soma-a4"
TITLE = "Thursday 정리칸 (12/04: 팔 1 수납 3 · 팔 2 수납 4 + 전달 칸 양쪽)"

MAT_MM = (600.0, 450.0)
SLOT_MM = 50.0  # 테두리 바깥 크기
BAND_MM = 5.0  # 테두리 띠 폭 → 안쪽 40 × 40 을 오려 낸다
# (ID, 이름, 가운데 x, 가운데 y, 닿는 팔, 구역)
SLOTS = [
    ("1", "칸 1", 135, 365, "팔 1", "storage"),
    ("2", "칸 2", 215, 365, "팔 1", "storage"),
    ("3", "칸 3", 135, 295, "팔 1", "storage"),
    ("4", "칸 4", 385, 365, "팔 2", "storage"),
    ("5", "칸 5", 465, 365, "팔 2", "storage"),
    ("6", "칸 6", 385, 295, "팔 2", "storage"),
    ("7", "칸 7", 465, 295, "팔 2", "storage"),
    ("H1", "전달 왼쪽", 60, 130, "팔 1", "handover"),
    ("H2", "전달 오른쪽", 520, 130, "팔 2", "handover"),
]
IN = 25.4
PT = 72 / IN  # mm → pt (선 굵기)
HANDOVER = "#c2410c"
A4_L, A4_P = (297.0, 210.0), (210.0, 297.0)


def _setup_font() -> None:
    for f in ("C:/Windows/Fonts/malgun.ttf", "/usr/share/fonts/truetype/nanum/NanumGothic.ttf"):
        if Path(f).exists():
            font_manager.fontManager.addfont(f)
            plt.rcParams["font.family"] = font_manager.FontProperties(fname=f).get_name()
            break
    plt.rcParams["svg.fonttype"] = "none"
    plt.rcParams["pdf.fonttype"] = 42


def _page(size):
    fig = plt.figure(figsize=(size[0] / IN, size[1] / IN))
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set_xlim(0, size[0])
    ax.set_ylim(0, size[1])
    ax.set_aspect("equal")
    ax.axis("off")
    return fig, ax


def _edges(cx, cy):
    h = SLOT_MM / 2
    return f"x {cx - h:g}~{cx + h:g} · y {cy - h:g}~{cy + h:g}"


def _frame(ax, x, y, slot) -> None:
    """(x, y) = 테두리 왼쪽 아래. 실제 크기."""
    sid, name, cx, cy, arm, zone = slot
    col = HANDOVER if zone == "handover" else "#111"
    s, b = SLOT_MM, BAND_MM
    ax.add_patch(Rectangle((x, y), s, s, fill=False, lw=0.6 * PT, ec=col))
    ax.add_patch(
        Rectangle(
            (x + b, y + b), s - 2 * b, s - 2 * b, fill=False, lw=0.4 * PT, ec=col, ls=(0, (3, 1.5))
        )
    )
    ax.text(
        x + s / 2,
        y + s - b / 2,
        f"{name} · {arm}",
        ha="center",
        va="center",
        fontsize=6,
        weight="bold",
        color=col,
    )
    ax.text(x + s / 2, y + b / 2, _edges(cx, cy), ha="center", va="center", fontsize=4.6, color=col)
    # 로봇 쪽 표시 (테두리 오른쪽 띠, 위를 가리킴)
    ax.text(
        x + s - b / 2,
        y + s / 2,
        "로봇 쪽 ↑",
        rotation=90,
        ha="center",
        va="center",
        fontsize=4.6,
        color=col,
    )
    ax.text(
        x + b / 2,
        y + s / 2,
        f"가운데 ({cx:g}, {cy:g})",
        rotation=90,
        ha="center",
        va="center",
        fontsize=4.6,
        color=col,
    )


def _ruler(ax, x, y) -> None:
    ax.plot([x, x + 100], [y, y], c="k", lw=0.5 * PT)
    for i in range(11):
        ax.plot([x + i * 10] * 2, [y, y + (4 if i % 5 == 0 else 2.5)], c="k", lw=0.4 * PT)
    for i in (0, 50, 100):
        ax.text(x + i, y + 5, f"{i}", ha="center", fontsize=6)
    ax.text(
        x,
        y + 11,
        "자 100mm — 정확히 100mm 인지 재 본 뒤 오리세요 (인쇄 배율 100% · 실제 크기)",
        fontsize=7,
    )


def cut_page():
    w, h = A4_L
    fig, ax = _page(A4_L)
    ax.text(
        12,
        h - 12,
        f"{TITLE} — 1쪽: 오려서 붙이는 테두리 (실제 크기)",
        fontsize=10,
        weight="bold",
        va="top",
    )
    ax.text(
        12,
        h - 19,
        "바깥 실선을 따라 오리고, 안쪽 점선 네모를 오려 내 테두리만 남긴다. "
        "아래 띠에 적힌 x · y 가 매트 눈금에서 테두리 바깥 선이 오는 자리다.",
        fontsize=6.5,
        va="top",
        color="#333",
    )
    # 5 × 2 배치, 사이 10mm
    gap = 10.0
    x0 = (w - (5 * SLOT_MM + 4 * gap)) / 2
    for i, slot in enumerate(SLOTS):
        r, c = divmod(i, 5)
        _frame(ax, x0 + c * (SLOT_MM + gap), h - 35 - SLOT_MM - r * (SLOT_MM + gap), slot)
    _ruler(ax, 14, 14)
    return fig


def map_page():
    w, h = A4_L
    fig, ax = _page(A4_L)
    ax.text(
        12,
        h - 12,
        f"{TITLE} — 2쪽: 붙일 자리 (축소 그림 · 이 쪽은 실제 크기 아님)",
        fontsize=10,
        weight="bold",
        va="top",
    )
    k = 0.26  # 매트 1mm → 종이 0.26mm
    ox, oy = 18, 50
    ax.add_patch(Rectangle((ox, oy), MAT_MM[0] * k, MAT_MM[1] * k, fill=False, lw=0.6 * PT))
    for gx in range(0, 601, 50):
        ax.plot([ox + gx * k] * 2, [oy, oy + MAT_MM[1] * k], c="#ddd", lw=0.2 * PT, zorder=0)
        if gx % 100 == 0:
            ax.text(ox + gx * k, oy - 3, f"{gx}", ha="center", fontsize=5.5, color="#555")
    for gy in range(0, 451, 50):
        ax.plot([ox, ox + MAT_MM[0] * k], [oy + gy * k] * 2, c="#ddd", lw=0.2 * PT, zorder=0)
        if gy % 100 == 0:
            ax.text(
                ox - 2, oy + gy * k, f"{gy}", ha="right", va="center", fontsize=5.5, color="#555"
            )
    ax.text(
        ox,
        oy - 8,
        "(0, 0) = 사용자 자리에서 본 매트 왼쪽 아래 · x 오른쪽 · y 로봇 쪽 (D-16)",
        fontsize=6,
        color="#333",
    )
    ax.text(
        ox + MAT_MM[0] * k / 2,
        oy + MAT_MM[1] * k + 3,
        "로봇 쪽 (팔 1 왼쪽 · 팔 2 오른쪽)",
        ha="center",
        fontsize=7,
    )
    ax.text(ox + MAT_MM[0] * k / 2, oy - 14, "사용자 쪽", ha="center", fontsize=7)
    for sid, _name, cx, cy, _arm, zone in SLOTS:
        col = HANDOVER if zone == "handover" else "#111"
        ax.add_patch(
            Rectangle(
                (ox + (cx - SLOT_MM / 2) * k, oy + (cy - SLOT_MM / 2) * k),
                SLOT_MM * k,
                SLOT_MM * k,
                fill=False,
                lw=0.6 * PT,
                ec=col,
            )
        )
        ax.text(
            ox + cx * k,
            oy + cy * k,
            sid,
            ha="center",
            va="center",
            fontsize=7,
            weight="bold",
            color=col,
        )

    # 좌표 표
    tx, ty = ox + MAT_MM[0] * k + 12, h - 32
    cols = (0, 17, 37, 74)
    for x, t in zip(cols, ("칸", "가운데 (x, y)", "테두리 바깥 선", "팔"), strict=True):
        ax.text(tx + x, ty, t, fontsize=6.5, weight="bold")
    for i, (_sid, name, cx, cy, arm, zone) in enumerate(SLOTS, 1):
        col = HANDOVER if zone == "handover" else "#111"
        yy = ty - i * 6
        row = (name, f"({cx:g}, {cy:g})", _edges(cx, cy), arm)
        for x, t in zip(cols, row, strict=True):
            ax.text(tx + x, yy, t, fontsize=6, color=col)
    ny = ty - (len(SLOTS) + 2) * 6
    notes = [
        "붙이는 법",
        "1. 1쪽 자가 100mm 인지 잰다.",
        "2. 테두리를 오려 안쪽을 오려 낸다.",
        "3. 테두리 바깥 선을 표의 x · y 매트 눈금선에 맞춰",
        "    붙인다.",
        "4. '로봇 쪽 ↑' 글자가 로봇 쪽을 보게 한다.",
        "",
        "수납칸 = 집게를 세워 집는 IK 로 칸 사이 계획이 서는 자리",
        "  (12/04 계산). 칸 6 · 7 아래쪽은 팔 2 실기 확인 전.",
        "전달 칸 = 수직 IK 로는 못 감 → 가르친 자세로 놓는다.",
        "  (60, 130) · (520, 130) 에 팔마다 1번 놓아 봄 (12/04).",
        "빨간 선은 수납칸 아래 (y 270) 와",
        "  전달 칸 위 (y 155) 사이.",
    ]
    for i, t in enumerate(notes):
        ax.text(tx, ny - i * 5.5, t, fontsize=6.5 if i else 7, weight="bold" if i == 0 else None)
    return fig


def main() -> None:
    _setup_font()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with PdfPages(OUT_DIR / f"{STEM}.pdf") as pdf:
        for i, make in enumerate((cut_page, map_page), 1):
            fig = make()
            pdf.savefig(fig)
            fig.savefig(OUT_DIR / f"{STEM}-{i}.svg")
            plt.close(fig)
    print(f"made {OUT_DIR / (STEM + '.pdf')}")


if __name__ == "__main__":
    main()
