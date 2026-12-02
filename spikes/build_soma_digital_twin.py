"""기존 SO-101 메시와 관절 정의를 오프라인 작업대 미리보기에 묶는다."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "app" / "ui" / "arm3d"
TEMPLATE = Path(__file__).with_name("soma_digital_twin.template.html")


def build() -> Path:
    component = (ASSETS / "index.html").read_text(encoding="utf-8")
    kinematics = component[component.index("const U ="):component.index("const host =")]
    joint_angle = component[component.index("function q("):component.index("let scene,")]
    builder = component[component.index("function buildArm("):component.index("function setJ(")]
    html = TEMPLATE.read_text(encoding="utf-8")
    for token, source in {
        "THREE_SOURCE": (ASSETS / "vendor" / "three.min.js").read_text(encoding="utf-8"),
        "ORBIT_SOURCE": (ASSETS / "vendor" / "OrbitControls.js").read_text(encoding="utf-8"),
        "ARM_SOURCE": kinematics + joint_angle + builder,
        "MESH_JSON": (ASSETS / "so101_lowpoly.json").read_text(encoding="utf-8"),
    }.items():
        html = html.replace("/* " + token + " */", source)
    output = ROOT / "outputs" / "soma_digital_twin.html"
    output.parent.mkdir(exist_ok=True)
    output.write_text(html, encoding="utf-8")
    return output


if __name__ == "__main__":
    print(build())
