"""칸 · 조각 · 각도 계산 결과(json)로 그림 페이지(html) 하나를 만든다.

계산은 spikes/slot_layout_check.py 가 한다. 지금 코드 값("now") 줄만 그린다.
틀은 같은 폴더의 slot_layout_page.html, 결과는 logs/ 아래 (git 밖).

실행 (PowerShell, 레포 폴더에서):
    .venv\\Scripts\\python.exe -X utf8 spikes/slot_layout_page.py logs/slot_layout_15.json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.layout import load_soma_slots  # noqa: E402
from app.skills import motion  # noqa: E402
from app.skills.grasp import SHAPES  # noqa: E402

TEMPLATE = Path(__file__).with_name("slot_layout_page.html")
KEYS = ("slot", "piece", "yaw", "pick", "place", "view", "why")


def page(results: list[dict], computed_on: str) -> str:
    """결과 줄들 → 페이지 html. computed_on: 계산한 날 (YYYY-MM-DD)."""
    storage, arm_of, cfg = load_soma_slots()
    data = {
        "computed_on": computed_on,
        "rows": [{k: r[k] for k in KEYS} for r in results if r["scenario"] == "now"],
        "slots": [
            {"id": s.id, "xy": list(s.center_mm[:2]), "size": list(s.size_mm), "arm": arm_of[s.id]}
            for s in storage
        ],
        "hand": {k: v["center_mm"] for k, v in cfg["handover"].items()},
        "area": {k: [list(v[0]), list(v[1])] for k, v in motion.CHECKED_AREA.items()},
        "shapes": {k: [list(c) for c in v] for k, v in SHAPES.items()},
    }
    # </script> 로 끊기지 않게
    text = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", text)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("results", help="slot_layout_check.py 가 저장한 json")
    ap.add_argument("--out", default=str(ROOT / "logs" / "slot_layout.html"))
    a = ap.parse_args(argv)
    src = Path(a.results)
    results = json.loads(src.read_text(encoding="utf-8"))
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    computed_on = date.fromtimestamp(src.stat().st_mtime).isoformat()
    out.write_text(page(results, computed_on), encoding="utf-8")
    print("저장:", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
