"""새 PC 점검 — 앱을 켜기 전에 이 PC 에 빠진 설정 · 파일을 알려 준다.

    python -m app.doctor

읽기만 한다. 팔 · 카메라 · 마이크를 열거나 움직이지 않고, 파일도 쓰지 않는다 (AGENTS.md 4번).
장치가 실제로 꽂혀 있는지는 보지 않는다 — 그것은 앱의 설정 탭에서 사람이 연결해 확인한다.
빠진 항목이 하나라도 있으면 종료 코드 1.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = ROOT / "config"
DEVICES_YAML = CONFIG_DIR / "devices.yaml"
HAND_CACHE = Path.home() / ".cache" / "thursday"  # app/ui/ai.CACHE 와 같은 곳
# 팔로워는 꼭 있어야 하고, 리더는 가르치기 · 원격조작 때만 쓴다
FOLLOWERS = ("follower_a", "follower_b")
LEADERS = ("leader_a", "leader_b")
STANDBY_ARMS = ("follower_1", "follower_2")
PORTS_NEEDED = {0: "위", 1: "측면"}  # HP60C 브리지 번호 규칙 (#37, app/vision/table_calib)
CAM_NEEDED = ("front", "side")  # config/camera_calibration.yaml 의 카메라 (위 = front)
LOCAL_HINT = "config/local/{name} 에 넣기 (config/local/{stem}.example.yaml 참고)"

OK, MISSING, WARN = "ok", "missing", "warn"
LABEL = {OK: "통과", MISSING: "빠짐", WARN: "주의"}


@dataclass(frozen=True)
class Check:
    """점검 한 항목. status: ok(통과) | missing(빠짐, 앱이 막힘) | warn(주의, 확인 권장)."""

    name: str
    status: str
    detail: str = ""
    fix: str = ""


# ---------------- 설정 읽기 ----------------
def load_devices(path: Path = DEVICES_YAML) -> tuple[dict | None, Check]:
    from app.core import local_config

    try:
        data = local_config.load_yaml(path) or {}
    except FileNotFoundError:
        return None, Check(
            "장치 설정 읽기", MISSING, f"{path} 없음", "저장소를 다시 받기 (git pull)"
        )
    except Exception as e:  # YAML 모양 오류 등
        return None, Check(
            "장치 설정 읽기",
            MISSING,
            f"{type(e).__name__}: {e}",
            "config/local/devices.yaml 모양 확인",
        )
    if not isinstance(data, dict):
        return None, Check(
            "장치 설정 읽기",
            MISSING,
            "맨 위가 묶음(키: 값)이 아님",
            "config/local/devices.yaml 모양 확인",
        )
    return data, Check("장치 설정 읽기", OK, "config/devices.yaml (+ config/local/)")


def check_local(local_dir: Path | None = None, config_dir: Path = CONFIG_DIR) -> list[Check]:
    """config/local/ 에 있는 이 PC 파일과 덮어쓰는 키. 공통 파일에 없는 키는 오타일 수 있어 주의."""
    import yaml

    from app.core import local_config

    local_dir = Path(local_dir) if local_dir is not None else Path(config_dir) / "local"
    files = sorted(p for p in local_dir.glob("*.yaml") if not p.name.endswith(".example.yaml"))
    if not files:
        return [
            Check(
                "이 PC 설정 (config/local)",
                WARN,
                "덮어쓰는 파일 없음 — 공통 값만 씀",
                "새 PC 면 config/local/README.md 대로 채우기",
            )
        ]
    out = []
    for p in files:
        common = Path(config_dir) / p.name
        name = f"이 PC 설정 {p.name}"
        if not common.is_file():
            out.append(
                Check(
                    name,
                    WARN,
                    f"같은 이름의 공통 파일 config/{p.name} 이 없어 쓰이지 않음",
                    "파일 이름 확인",
                )
            )
            continue
        try:
            base = yaml.safe_load(common.read_text(encoding="utf-8")) or {}
            over = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except Exception as e:
            out.append(Check(name, MISSING, f"읽기 오류 {type(e).__name__}: {e}", "YAML 모양 확인"))
            continue
        if not isinstance(over, dict):
            out.append(Check(name, MISSING, "맨 위가 묶음(키: 값)이 아님", "YAML 모양 확인"))
            continue
        _, keys = local_config.deep_merge(base, over)
        unknown = [k for k in keys if not _has_key(base, k)]
        if unknown:
            out.append(
                Check(
                    name,
                    WARN,
                    "공통 파일에 없는 키: " + ", ".join(unknown),
                    "오타인지 확인 (config/README.md 의 키 이름)",
                )
            )
        else:
            out.append(Check(name, OK, "덮어쓰는 키: " + (", ".join(keys) or "없음")))
    return out


def _has_key(data: dict, dotted: str) -> bool:
    cur = data
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return False
        cur = cur[part]
    return True


# ---------------- 항목별 점검 ----------------
def check_v2_config(load: Callable | None = None) -> list[Check]:
    """config/hanbang_v2.yaml (+ local) 이 읽히는지, 팔마다 대기 자세 값이 있는지."""
    if load is None:
        from app.core import config_v2

        load = config_v2.load
    try:
        cfg = load()
    except Exception as e:  # ValueError: 범위 밖 · 모르는 키 등 → 앱이 켜지지 않음
        return [Check("한방 v2 설정 읽기", MISSING, f"{e}", "config/local/hanbang_v2.yaml 값 확인")]
    out = [Check("한방 v2 설정 읽기", OK, "config/hanbang_v2.yaml (+ config/local/)")]
    for arm in STANDBY_ARMS:
        xyz = cfg.standby_mm(arm)
        if xyz is None:
            out.append(
                Check(
                    f"대기 자세 {arm}",
                    MISSING,
                    "값 없음 (null) — 범위 밖이면 OUT_OF_REACH 로 멈춤",
                    "standby."
                    + arm
                    + " = [x, y, z] mm 를 "
                    + LOCAL_HINT.format(name="hanbang_v2.yaml", stem="hanbang_v2")
                    + " (설정 탭 [지금 자세 기록])",
                )
            )
        else:
            out.append(Check(f"대기 자세 {arm}", OK, "값 있음"))
    return out


def _hf_cached(ref: str) -> Path | None:
    """Hugging Face 모델이 이 PC 캐시에 있으면 그 폴더 (내려받지 않음)."""
    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        return None
    try:
        return Path(snapshot_download(ref, local_files_only=True))
    except Exception:
        return None


def model_found(
    key: str,
    ref: str,
    root: Path = ROOT,
    hand_cache: Path = HAND_CACHE,
    hf_lookup: Callable[[str], Path | None] = _hf_cached,
) -> Path | None:
    """모델 하나가 이 PC 에 있으면 그 경로. 없으면 None (app/ui/ai.model_path 와 같은 규칙)."""
    ref = str(ref or "").strip()
    if not ref:
        return None
    if key == "hand":
        p = Path(hand_cache) / ref.split("/")[-1]
        return p if p.is_file() else None
    p = Path(ref)
    p = p if p.is_absolute() else Path(root) / p
    if key == "soma_seg":
        ok = (p.is_dir() and any(p.glob("*.xml"))) or (p.is_file() and p.suffix == ".xml")
        return p if ok else None
    if p.exists():  # 로컬 폴더 경로
        return p
    if Path(ref).exists():
        return Path(ref)
    return hf_lookup(ref)


MODEL_LABEL = {
    "asr": "음성 인식 Whisper",
    "llm": "LLM",
    "hand": "손 모델",
    "soma_seg": "소마 분할 모델",
}
MODEL_FIX = {
    "asr": "인터넷 연결 뒤 python -c \"from app.ui import ai; ai.download('asr')\" , "
    "다른 폴더에 있으면 models.asr 를 " + LOCAL_HINT.format(name="devices.yaml", stem="devices"),
    "llm": "인터넷 연결 뒤 python -c \"from app.ui import ai; ai.download('llm')\" , "
    "다른 폴더에 있으면 models.llm 을 " + LOCAL_HINT.format(name="devices.yaml", stem="devices"),
    "hand": "인터넷 연결 뒤 python -c \"from app.ui import ai; ai.download('hand')\" "
    "(~/.cache/thursday/ 에 저장)",
    "soma_seg": "저장소의 models/soma_seg/ 가 있는지 확인 (git pull)",
}


def check_models(devices: dict, **kw) -> list[Check]:
    models = devices.get("models") or {}
    out = []
    for key, label in MODEL_LABEL.items():
        ref = models.get(key)
        name = f"{label} ({key})"
        if not ref:
            out.append(Check(name, MISSING, "devices.yaml models 에 값 없음", MODEL_FIX[key]))
            continue
        found = model_found(key, ref, **kw)
        if found:
            out.append(Check(name, OK, str(found)))
        else:
            out.append(Check(name, MISSING, f"이 PC 에 없음: {ref}", MODEL_FIX[key]))
    return out


def check_ports_table(ports_file: Path | None = None) -> Check:
    """HP60C 브리지 번호 표: 0번(위) · 1번(측면) 줄이 있어야 한다 (PC 마다 다름)."""
    if ports_file is None:
        from app.vision import table_calib

        ports_file = table_calib.PORTS_FILE
    name = "HP60C 카메라 번호 표"
    fix = (
        f"{ports_file} 에 '0=<위 카메라 USB 자리>', '1=<측면 USB 자리>' 쓰기 (new-pc-setup.md 2-3)"
    )
    try:
        text = Path(ports_file).read_text(encoding="utf-8")
    except OSError:
        return Check(name, MISSING, f"{ports_file} 없음", fix)
    got = {}
    for line in text.splitlines():
        k, _, v = line.strip().partition("=")
        if k.strip().isdigit() and v.strip():
            got[int(k.strip())] = v.strip()
    lack = [f"{i}번({what})" for i, what in PORTS_NEEDED.items() if i not in got]
    if lack:
        return Check(name, MISSING, "줄 없음: " + ", ".join(lack), fix)
    return Check(
        name, OK, f"{ports_file} (0번 위 · 1번 측면) — 사진으로 위 · 측면이 맞는지 눈으로 확인"
    )


def check_robot_ports(devices: dict) -> list[Check]:
    """팔마다 port 또는 serial 이 적혀 있는지 (설정만 본다, 포트를 열지 않음)."""
    robots = devices.get("robots") or {}
    out = []
    for slot in FOLLOWERS + LEADERS:
        r = robots.get(slot) or {}
        has = bool(str(r.get("port") or "").strip() or str(r.get("serial") or "").strip())
        how = "port" if str(r.get("port") or "").strip() else "serial(자동)"
        if has:
            out.append(Check(f"팔 포트 {slot}", OK, f"{how} · id {r.get('id', '?')}"))
        else:
            status = MISSING if slot in FOLLOWERS else WARN
            out.append(
                Check(
                    f"팔 포트 {slot}",
                    status,
                    "port · serial 둘 다 없음",
                    f"robots.{slot}.port 를 "
                    + LOCAL_HINT.format(name="devices.yaml", stem="devices"),
                )
            )
    return out


def check_calibration(
    config_dir: Path = CONFIG_DIR,
    lerobot_pc: Path | None = None,
    local_cam: Path | None = None,
) -> list[Check]:
    """팀 공통 보정 파일이 있는지, 팔 모터 보정이 LeRobot 폴더에 적용됐는지,
    이 PC 카메라 보정이 팀 값을 덮는지."""
    import yaml

    from app.hw import calibration

    config_dir = Path(config_dir)
    out = []
    cam_file = config_dir / "camera_calibration.yaml"
    try:
        cams = (yaml.safe_load(cam_file.read_text(encoding="utf-8")) or {}).get("cameras") or {}
        lack = [c for c in CAM_NEEDED if c not in cams]
        if lack:
            out.append(
                Check(
                    "팀 카메라 보정",
                    MISSING,
                    f"{cam_file.name} 에 없음: {', '.join(lack)}",
                    "팀 보정 PR 이 main 에 들어왔는지 확인 (PC 마다 다시 보정하지 않음)",
                )
            )
        else:
            out.append(Check("팀 카메라 보정", OK, f"{cam_file.name} (front · side)"))
    except (OSError, yaml.YAMLError, AttributeError) as e:
        out.append(Check("팀 카메라 보정", MISSING, f"{cam_file.name} 읽기 실패: {e}", "git pull"))
    robot_file = config_dir / "robot_calibration.yaml"
    out.append(
        Check("팀 팔 위치 보정", OK, robot_file.name)
        if robot_file.is_file()
        else Check("팀 팔 위치 보정", MISSING, f"{robot_file.name} 없음", "git pull")
    )
    rows = calibration.status(config_dir / "calibration", lerobot_pc)
    if not rows:
        out.append(Check("팔 모터 보정", MISSING, "config/calibration 에 파일 없음", "git pull"))
    for row in rows:
        name = f"팔 모터 보정 {row['id']}"
        if row["state"] == "적용됨":
            out.append(Check(name, OK, "LeRobot 폴더와 같음"))
        else:
            out.append(
                Check(
                    name,
                    MISSING,
                    f"LeRobot 폴더: {row['state']}",
                    "없음 = 앱을 켜면 자동 복사. 다름 = v1 화면 보정 칸 [레포 값으로 맞추기] "
                    "또는 config/calibration/README.md 의 Copy-Item",
                )
            )
    if local_cam is None:
        from app.vision import table_calib

        local_cam = table_calib.LOCAL_PATH
    if Path(local_cam).is_file():
        out.append(
            Check(
                "이 PC 카메라 보정",
                WARN,
                f"{local_cam} 가 팀 카메라 보정을 덮음",
                "팀 규칙: 팀 값 하나만 씀. 일부러 둔 것이 아니면 파일 이름을 바꿔 치우기",
            )
        )
    return out


# ---------------- 실행 ----------------
def run_all() -> list[Check]:
    devices, first = load_devices()
    checks = [first, *check_local()]
    checks += check_v2_config()
    if devices is not None:
        checks += check_models(devices)
        checks += check_robot_ports(devices)
    checks.append(check_ports_table())
    checks += check_calibration()
    return checks


def report(checks: list[Check]) -> str:
    lines = []
    for c in checks:
        lines.append(f"[{LABEL[c.status]}] {c.name}" + (f" — {c.detail}" if c.detail else ""))
        if c.status != OK and c.fix:
            lines.append(f"        고치기: {c.fix}")
    n = {s: sum(c.status == s for c in checks) for s in LABEL}
    lines.append(f"\n통과 {n[OK]} · 빠짐 {n[MISSING]} · 주의 {n[WARN]}")
    lines.append(
        "빠짐이 0 이면 앱을 켜도 됩니다 (python -m app.ui.v2)."
        if not n[MISSING]
        else "빠짐을 먼저 채우세요. 순서: docs/guide/new-pc-setup.md"
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(
        prog="python -m app.doctor",
        description="새 PC 점검 (읽기만, 장치를 움직이지 않음)",
    ).parse_args(argv)
    checks = run_all()
    text = report(checks)
    if hasattr(sys.stdout, "reconfigure"):  # Windows 콘솔(cp949)에 없는 글자는 ? 로
        sys.stdout.reconfigure(errors="replace")
    print(text)
    return 1 if any(c.status == MISSING for c in checks) else 0


if __name__ == "__main__":
    sys.exit(main())
