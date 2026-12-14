"""칸 · 조각마다 다음에 집을 수 있는 방향 표 (config/place_yaw.yaml) 를 만든다 (결정 29).

spikes/slot_layout_check.py 를 15° 간격으로 돌린 결과에서 "집기" 만 옮겨 적는다. 계산만 한다 —
팔 · 카메라를 쓰지 않는다. 수납칸 자리 · 팔 보정 · 집는 규칙이 바뀌면 다시 만든다.

실행 (PowerShell, 레포 폴더에서):
    .venv\\Scripts\\python.exe -X utf8 spikes/slot_layout_check.py --yaw-step 15 --out logs/slot_layout_15.json
    .venv\\Scripts\\python.exe -X utf8 spikes/place_yaw_table.py logs/slot_layout_15.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.grasp_config import YAW_PATH, YAW_STEP_DEG  # noqa: E402

HEAD = """\
# 수납칸 · 조각마다 다음에 다시 집을 수 있는 방향 (결정 29). 정리할 때 이 방향으로 돌려 놓는다.
# 글자 하나 = {step}°, 왼쪽부터 0° · {step}° · … (조각 방향 yaw_deg). O = 집는 계획이 섬, . = 안 섬.
# 계산으로 만든 값이다 (옆 칸이 모두 찼을 때, 팔은 안 움직임). 손으로 고치지 않는다.
# 집게를 똑바로 세워 집는 것만 센다 — 기울여야 (tilt_max_deg) 집히는 방향은 . 이다.
# 기본 자세 (app/skills/grasp.py SHAPES) 로 누운 조각만이다 — 뒤집히거나 선 조각은 돌리지 않는다.
# 다시 만들기: spikes/place_yaw_table.py 맨 위 설명.
"""


def table(rows: list[dict]) -> dict[str, dict[str, str]]:
    """slot_layout_check 결과 → {칸: {조각: "OO.."}}. 빠진 방향이 있으면 ValueError."""
    n = 360 // YAW_STEP_DEG
    got: dict[tuple[str, str], dict[int, bool]] = {}
    for r in rows:
        if r["scenario"] == "now":
            got.setdefault((r["slot"], r["piece"]), {})[round(r["yaw"])] = bool(r["pick"])
    out: dict[str, dict[str, str]] = {}
    for (slot, piece), oks in got.items():
        if set(oks) != {i * YAW_STEP_DEG for i in range(n)}:
            raise ValueError(f"{slot} {piece}: --yaw-step {YAW_STEP_DEG} 로 계산한 결과가 아닙니다")
        out.setdefault(slot, {})[piece] = "".join(
            "O" if oks[i * YAW_STEP_DEG] else "." for i in range(n)
        )
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__)
        return 2
    rows = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    body = [HEAD.format(step=YAW_STEP_DEG)]
    for slot, pieces in table(rows).items():
        body += [f"{slot}:", *(f'  {p}: "{row}"' for p, row in pieces.items())]
    YAW_PATH.write_text("\n".join(body) + "\n", encoding="utf-8")
    print(f"저장: {YAW_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
