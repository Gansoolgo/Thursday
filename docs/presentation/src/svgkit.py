# ruff: noqa: E501 — SVG 태그 문자열은 한 줄로 둔다
"""발표 그림 공통 도구 (SVG 문자열 조립)."""

from pathlib import Path

FONT = "'Malgun Gothic','Apple SD Gothic Neo',sans-serif"
INK, SUB = "#1B2A4A", "#4A5468"
C = {  # (stroke, fill)
    "ai": ("#D9822B", "#FDF1E4"),
    "calc": ("#2F5FB3", "#E8EFFB"),
    "safe": ("#C7372F", "#FBE7E6"),
    "hw": ("#5A6478", "#F1F3F6"),
    "human": ("#2F7D4A", "#E6F4EA"),
    "out": ("#6B4FA8", "#F0EBF9"),
}


class Svg:
    def __init__(self, w=1600, h=900, title=None):
        self.w, self.h, self.o = w, h, []
        self.o.append(
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" font-family="{FONT}">'
        )
        self.o.append(
            "<defs>"
            + "".join(
                f'<marker id="ar-{k}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
                f'<path d="M0,0 L10,5 L0,10 z" fill="{v}"/></marker>'
                for k, v in {
                    "ink": "#5A6478",
                    "red": "#C7372F",
                    "blue": "#2F5FB3",
                    "green": "#2F7D4A",
                    "orange": "#D9822B",
                }.items()
            )
            + "</defs>"
        )
        self.o.append(f'<rect width="{w}" height="{h}" fill="#fff"/>')
        if title:
            self.text(56, 62, title, 34, 700)

    def text(self, x, y, t, size=18, weight=400, color=INK, anchor="start"):
        self.o.append(
            f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{color}" text-anchor="{anchor}">{t}</text>'
        )

    def box(
        self,
        x,
        y,
        w,
        h,
        title,
        lines=(),
        kind="calc",
        size=21,
        sub=16,
        dash=False,
        align="middle",
        rx=12,
    ):
        s, f = C[kind]
        d = ' stroke-dasharray="8 5"' if dash else ""
        self.o.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{f}" stroke="{s}" stroke-width="2.5"{d}/>'
        )
        n = 1 + len(lines)
        block = size + (n - 1) * (sub + 7)
        ty = y + (h - block) / 2 + size * 0.85
        tx = x + w / 2 if align == "middle" else x + 16
        self.text(tx, ty, title, size, 700, INK, align if align == "middle" else "start")
        for i, ln in enumerate(lines):
            self.text(
                tx,
                ty + (i + 1) * (sub + 7),
                ln,
                sub,
                400,
                SUB,
                align if align == "middle" else "start",
            )

    def group(self, x, y, w, h, label, color="#9AA3B5"):
        self.o.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="16" fill="none" stroke="{color}" stroke-width="1.8" stroke-dasharray="6 5"/>'
        )
        self.text(x + 14, y - 10, label, 18, 700, color)

    def arrow(
        self,
        pts,
        color="ink",
        label=None,
        lx=None,
        ly=None,
        dash=False,
        width=2.6,
        both=False,
        lsize=15,
    ):
        col = {
            "ink": "#5A6478",
            "red": "#C7372F",
            "blue": "#2F5FB3",
            "green": "#2F7D4A",
            "orange": "#D9822B",
        }[color]
        d = " ".join(f"{'M' if i == 0 else 'L'}{x},{y}" for i, (x, y) in enumerate(pts))
        da = ' stroke-dasharray="7 5"' if dash else ""
        ms = f' marker-start="url(#ar-{color})"' if both else ""
        self.o.append(
            f'<path d="{d}" fill="none" stroke="{col}" stroke-width="{width}"{da} marker-end="url(#ar-{color})"{ms}/>'
        )
        if label:
            if lx is None:
                (x1, y1), (x2, y2) = pts[0], pts[1]
                lx, ly = (x1 + x2) / 2, (y1 + y2) / 2 - 8
            w = len(label) * lsize * 0.62 + 12
            self.o.append(
                f'<rect x="{lx - w / 2}" y="{ly - lsize}" width="{w}" height="{lsize + 8}" rx="5" fill="#fff" opacity="0.92"/>'
            )
            self.text(lx, ly, label, lsize, 600, col, "middle")

    def legend(self, x, y, items, gap=200):
        for i, (kind, t) in enumerate(items):
            s, f = C[kind]
            xx = x + i * gap
            self.o.append(
                f'<rect x="{xx}" y="{y - 16}" width="22" height="22" rx="5" fill="{f}" stroke="{s}" stroke-width="2.5"/>'
            )
            self.text(xx + 30, y, t, 16, 400, SUB)

    def raw(self, s):
        self.o.append(s)

    def save(self, path):
        self.o.append("</svg>")
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("\n".join(self.o), encoding="utf-8")
        print(p)
