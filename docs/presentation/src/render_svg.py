# ruff: noqa: E501 — SVG 태그 문자열은 한 줄로 둔다
"""SVG → PNG (Edge headless). 사용: python render_svg.py <svg 파일들...>
SVG 의 width/height 속성 크기로, 2배 해상도 PNG 를 같은 폴더에 만든다."""

import re
import subprocess
import sys
import tempfile
from pathlib import Path

EDGE = r"C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"

for arg in sys.argv[1:]:
    svg = Path(arg).resolve()
    text = svg.read_text(encoding="utf-8")
    m = re.search(r'<svg[^>]*\bwidth="(\d+)"[^>]*\bheight="(\d+)"', text)
    w, h = int(m.group(1)), int(m.group(2))
    html = Path(tempfile.gettempdir()) / f"_r_{svg.stem}.html"
    html.write_text(
        "<!DOCTYPE html><html><head><meta charset='utf-8'><style>html,body{margin:0;background:#fff}"
        "svg{display:block}</style></head><body>" + text + "</body></html>",
        encoding="utf-8",
    )
    out = svg.with_suffix(".png")
    subprocess.run(
        [
            EDGE,
            "--headless=new",
            "--disable-gpu",
            "--hide-scrollbars",
            f"--window-size={w},{h}",
            "--force-device-scale-factor=2",
            f"--screenshot={out}",
            html.as_uri(),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    print(out, out.stat().st_size)
