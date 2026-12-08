"""Thursday 앱 아이콘(겹겹 HUD 고리 + 빛나는 코어)을 그려 icon.ico 를 만든다.

    <Pillow 가 있는 python> make_icon.py

48px 이하에는 가는 선이 뭉개지므로 굵은 고리와 코어만 그린 그림을 따로 넣는다.
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent
S = 2048  # 크게 그린 뒤 줄여서 가장자리를 매끈하게
C = S / 2

SKY = (78, 205, 255)
PALE = (196, 240, 255)
DEEP = (30, 112, 168)
WHITE = (255, 255, 255, 255)


def layer() -> tuple[Image.Image, ImageDraw.ImageDraw]:
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    return im, ImageDraw.Draw(im)


def point(r: float, deg: float) -> tuple[float, float]:
    """각도는 3시 방향이 0, 시계 방향."""
    a = math.radians(deg)
    return C + r * C * math.cos(a), C + r * C * math.sin(a)


def band(d: ImageDraw.ImageDraw, r_out: float, r_in: float, a0: float, a1: float, color) -> None:
    n = max(2, int(abs(a1 - a0) * 2))
    angles = [a0 + (a1 - a0) * i / n for i in range(n + 1)]
    d.polygon(
        [point(r_out, a) for a in angles] + [point(r_in, a) for a in reversed(angles)], fill=color
    )


def circle(d: ImageDraw.ImageDraw, r: float, color, width: int) -> None:
    d.ellipse([C - r * C, C - r * C, C + r * C, C + r * C], outline=color, width=width)


def disc(d: ImageDraw.ImageDraw, r: float, color) -> None:
    d.ellipse([C - r * C, C - r * C, C + r * C, C + r * C], fill=color)


def background(grid: bool, core: float) -> Image.Image:
    """남색 바탕 + (선택) 격자 + 가운데 빛 덩어리."""
    ramp = Image.radial_gradient("L").resize((S, S))  # 가운데 0 → 바깥 255
    bg = Image.composite(
        Image.new("RGB", (S, S), (2, 7, 16)), Image.new("RGB", (S, S), (8, 38, 66)), ramp
    ).convert("RGBA")
    if grid:
        lines, d = layer()
        for x in range(0, S, S // 16):
            d.line([(x, 0), (x, S)], fill=(90, 190, 255, 18), width=3)
            d.line([(0, x), (S, x)], fill=(90, 190, 255, 18), width=3)
        bg = Image.alpha_composite(bg, lines)
    for scale, alpha, blur in ((2.6, 130, 110), (1.3, 220, 40)):
        glow, d = layer()
        disc(d, core * scale, (*SKY, alpha))
        bg = Image.alpha_composite(bg, glow.filter(ImageFilter.GaussianBlur(blur)))
    return bg


def finish(bg: Image.Image, shapes: Image.Image, radius: int, strength: float) -> Image.Image:
    """도형에 빛 번짐을 주고 모서리를 둥글게."""
    halo = shapes.filter(ImageFilter.GaussianBlur(radius))
    halo.putalpha(halo.getchannel("A").point(lambda v: min(255, int(v * strength))))
    im = Image.alpha_composite(Image.alpha_composite(bg, halo), shapes)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * 0.21), fill=255)
    im.putalpha(ImageChops.multiply(im.getchannel("A"), mask))
    return im


def large() -> Image.Image:
    fg, d = layer()
    # 가장 바깥: 가는 호 + 두꺼운 조각
    for a0, a1 in ((-80, 20), (28, 60), (132, 190), (200, 268)):
        band(d, 0.915, 0.900, a0, a1, SKY)
    band(d, 0.945, 0.870, -62, -20, SKY)
    band(d, 0.945, 0.870, 66, 126, SKY)
    band(d, 0.930, 0.885, 196, 224, PALE)
    # 눈금 원
    for i in range(90):
        long = i % 15 == 0
        d.line(
            [point(0.755 if long else 0.790, i * 4), point(0.835, i * 4)],
            fill=PALE if long else DEEP,
            width=13 if long else 7,
        )
    # 여덟 조각 띠
    for a in range(0, 360, 45):
        band(d, 0.69, 0.61, a + 3, a + 40, (*DEEP, 235))
    band(d, 0.725, 0.705, 190, 300, PALE)
    band(d, 0.725, 0.705, 10, 75, PALE)
    # 안쪽 고리
    circle(d, 0.545, SKY, 44)
    for i in range(36):
        band(d, 0.465, 0.405, i * 10, i * 10 + 5, (*SKY, 190))
    circle(d, 0.335, (*PALE, 230), 12)
    circle(d, 0.24, SKY, 52)
    disc(d, 0.125, WHITE)
    return finish(background(True, 0.15), fg, 30, 1.2)


def small() -> Image.Image:
    """작은 크기용: 세 조각 고리, 안쪽 원, 코어."""
    fg, d = layer()
    for a in (-80, 40, 160):
        band(d, 0.86, 0.68, a, a + 96, SKY)
    circle(d, 0.48, PALE, 110)
    disc(d, 0.2, WHITE)
    return finish(background(False, 0.2), fg, 40, 1.0)


def main() -> None:
    big, tiny = large(), small()
    sizes = [16, 20, 24, 32, 40, 48, 64, 96, 128, 256]
    frames = {n: (tiny if n <= 48 else big).resize((n, n), Image.LANCZOS) for n in sizes}
    frames[256].save(
        HERE / "icon.ico",
        sizes=[(n, n) for n in sizes],
        append_images=[frames[n] for n in sizes if n != 256],
    )


if __name__ == "__main__":
    main()
