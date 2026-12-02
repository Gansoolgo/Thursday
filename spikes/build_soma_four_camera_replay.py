"""팀 촬영 장면과 집기 검사를 오프라인 3D 화면으로 묶는다."""

import base64
import csv
from collections import defaultdict
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image

from app.vision.backend import soma_segmentation
from spikes.build_soma_digital_twin import ROOT, build

CAMERAS = {"top": "위", "side": "측면", "left": "왼손목", "right": "오른손목"}


def panels(rows, root, model):
    for camera, label in CAMERAS.items():
        if camera not in rows:
            yield f"<figure><figcaption>{label}</figcaption><p>이 묶음에는 사진 없음</p></figure>"
            continue
        with Image.open(root / rows[camera]["image"]) as image:
            rgb = np.asarray(image.convert("RGB"))
        found = soma_segmentation(model, "CPU", rgb)
        overlay = rgb.copy()
        for _, _, mask in found:
            overlay[mask] = (rgb[mask].astype(float) + [45, 245, 170]) / 2
        preview = Image.fromarray(overlay)
        preview.thumbnail((440, 310))
        payload = BytesIO()
        preview.save(payload, format="JPEG", quality=90)
        encoded = base64.b64encode(payload.getvalue()).decode("ascii")
        summary = ", ".join(f"{piece} {score:.2f}" for piece, score, _ in found) or "인식 없음"
        b_count = sum(piece == "soma_b_0" for piece, _, _ in found)
        yield (
            f'<figure data-b-count="{b_count}"><figcaption>{label} · {summary}</figcaption>'
            f'<img alt="{label} 카메라 모델 출력" src="data:image/jpeg;base64,{encoded}"></figure>'
        )


def main() -> None:
    output = ROOT / "outputs"
    data = output / "soma_seg_team_20261202" / "soma_seg_v1_data_20261202"
    model = next(
        p for p in (output / "soma_seg_models_20261202").rglob("best.xml")
        if "yolo26n-seg" in p.parts
    )
    frames = defaultdict(dict)
    piece_groups = defaultdict(set)
    with (data / "manifest.csv").open(encoding="utf-8-sig", newline="") as manifest:
        for row in csv.DictReader(manifest):
            group = row["clip"], row["frame"]
            frames[group][row["cam"]] = row
            piece_groups[row["cls"]].add(group)
    complete = ("20261201_121203", "528")
    scenes = [("soma_z", "파랑 Z", ("20261201_120734", "2")), ("b", "초록 B", complete)]
    for piece, name in (("soma_t", "노랑 T"), ("soma_p", "보라 P")):
        group = max(sorted(piece_groups[piece]), key=lambda key: len(frames[key]))
        scenes.append((piece, name, group))
    menu = "".join(
        f'<option value="{key}">{name} · {len(frames[group])}시점 · {group[0]} / {group[1]}</option>'
        for key, name, group in scenes
    )
    views = "".join(
        f'<div class="camera-grid" data-replay-view="{key}"{" hidden" if key != "soma_z" else ""}>'
        + "".join(panels(frames[group], data, model))
        + "</div>"
        for key, _, group in scenes
    )
    header = f"""
<section>
  <label>촬영 장면 <select id="replayScene">{menu}</select></label>
  {views}
  <p id="fusion">파랑 Z · 모서리 두 줄이 매트에 닿는 모의 자세입니다.</p>
  <p>X·Y는 위쪽 사진에서 매트 모서리와 조각 윤곽을 보고 추정한 값입니다.
  방향과 한 칸 길이는 조정할 수 있습니다. 깊이·그리퍼 접촉은 미확인입니다.</p>
  <div class="fields">
    <label>조각 X (mm)<input id="pieceX" type="number" value="270"></label>
    <label>조각 Y (mm)<input id="pieceY" type="number" value="138"></label>
    <label>조각 방향 (°)<input id="pieceYaw" type="number" value="0"></label>
    <label>한 칸 (mm)<input id="pieceSize" type="number" min="1" value="25"></label>
  </div>
  <button id="playPick" type="button">후보 계산 및 접근 재생</button>
  <output id="replayStatus" aria-live="polite"></output>
  <details><summary>모의 역기구학 입력 JSON</summary>
    <p>매트 모서리 기준 시연 좌표입니다. 실물 실행용 작업대 좌표는 보류합니다.</p>
    <pre id="pickTarget" aria-live="polite">집기 후보를 계산해 주세요.</pre>
  </details>
</section>
"""
    html = build().read_text(encoding="utf-8")
    simulator = (ROOT / "spikes" / "soma_grasp_simulator.html").read_text(encoding="utf-8")
    definitions = simulator.split("const shapes =", 1)[1].split("const armDefaults", 1)[0]
    definitions = definitions.replace('const el = id => document.getElementById(id);\n', "")
    grasp = simulator.split("function plan(", 1)[1].split("const faceDefs", 1)[0]
    replay = Path(__file__).with_name("soma_four_camera_replay.js").read_text(encoding="utf-8")
    html = html.replace(
        "</style>",
        ".camera-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px}"
        ".camera-grid[hidden]{display:none}.camera-grid figure{margin:0}"
        ".camera-grid img{width:100%}#playPick{margin-bottom:12px;padding:8px}"
        "@media(max-width:750px){.camera-grid{grid-template-columns:repeat(2,1fr)}}</style>",
    )
    html = html.replace('<div class="layout">', header + '<div class="layout">', 1)
    html = html.replace(
        "try { start(); }",
        f"const shapes ={definitions}function plan({grasp}{replay}\ntry {{ start(); }}",
        1,
    )
    html = html.replace(
        "  updateArms();\n}", "  updateArms();\n  installPickReplay({arms, scene, draw});\n}", 1
    )
    path = output / "soma_four_camera_pick_replay.html"
    path.write_text(html, encoding="utf-8")
    print([(key, group, len(frames[group])) for key, _, group in scenes])
    print(path)


if __name__ == "__main__":
    main()
