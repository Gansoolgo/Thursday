"""촬영 사진: PC(로컬)에 먼저 저장 → 팀 구글 드라이브 폴더로 바로 복사 (Issue #114).

- 로컬: logs/hanbang/photos/<작업>/<저장 폴더>/<자리>_NNN.png (레포에 안 올라감)
- 드라이브: Google Drive 데스크톱 앱이 만든 폴더(예: G:\\…\\Thursday 공유폴더\\학습사진)
  아래 data/<작업>/<저장 폴더>/ 로 복사 → 앱이 알아서 인터넷 드라이브에 올림.
  코드에는 구글 계정 · 인증 정보가 없다 (로그인은 각자 Drive 앱으로).
- 드라이브가 없거나 복사가 실패해도 로컬 저장은 그대로, 경고 문장만 돌려준다.
- 드라이브 경로는 이 PC 의 logs/hanbang/drive.yaml 에 기억 (레포에 안 올라감).
"""

from __future__ import annotations

import shutil
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
DRIVE_CFG = ROOT / "logs" / "hanbang" / "drive.yaml"


# ---------------- 드라이브 경로 기억 ----------------
def load_drive_dir(path: str | Path = DRIVE_CFG) -> str:
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return ""
    return str(data.get("drive_dir") or "").strip() if isinstance(data, dict) else ""


def save_drive_dir(value: str, path: str | Path = DRIVE_CFG) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump({"drive_dir": str(value or "").strip()}, allow_unicode=True),
        encoding="utf-8",
    )


# ---------------- 저장 · 복사 ----------------
def save_local(base: Path, sid: str, png: bytes) -> Path:
    """로컬에 <자리>_NNN.png 로 저장 (번호는 이어서)."""
    base = Path(base)
    base.mkdir(parents=True, exist_ok=True)
    n = len(list(base.glob(f"{sid}_*.png"))) + 1
    p = base / f"{sid}_{n:03d}.png"
    p.write_bytes(png)
    return p


def drive_dest(drive_root: str | Path, task: str, folder: str) -> Path:
    """드라이브 안 저장 위치 (예전 '복사' 버튼과 같은 자리)."""
    return Path(drive_root) / "data" / task / folder


def _drive_ok(drive_root) -> tuple[Path | None, str | None]:
    if drive_root is None or not str(drive_root).strip():
        return None, None  # 드라이브를 안 씀 → 경고 없음
    root = Path(str(drive_root).strip())
    if not root.exists():
        return None, (
            f"구글 드라이브 폴더가 없어요: {root} — Drive 데스크톱 앱이 켜져 있는지, "
            "경로가 맞는지 확인하세요. 사진은 PC 에 저장됐어요."
        )
    return root, None


def copy_files(files: list[Path], drive_root, task: str, folder: str) -> tuple[int, str | None]:
    """files 를 드라이브로 복사. (복사한 수, 경고 문장 또는 None)."""
    root, err = _drive_ok(drive_root)
    if root is None:
        return 0, err
    dst = drive_dest(root, task, folder)
    n = 0
    try:
        dst.mkdir(parents=True, exist_ok=True)
        for f in files:
            shutil.copy2(f, dst / Path(f).name)
            n += 1
    except OSError as e:
        return n, f"드라이브 복사 실패 ({n}/{len(files)}장 복사됨): {e} — 사진은 PC 에 저장됐어요."
    return n, None


def save_shots(base: Path, shots: list[tuple[str, bytes]], drive_root, task: str, folder: str):
    """촬영: ① PC 에 저장 ② 드라이브로 복사. {local: [Path], copied: int, error: str|None}."""
    local = [save_local(base, sid, png) for sid, png in shots]
    copied, error = copy_files(local, drive_root, task, folder)
    return {"local": local, "copied": copied, "error": error}


def drive_status(base: Path, drive_root, task: str, folder: str) -> dict:
    """PC 사진 수 · 드라이브에 있는 수 · 아직 안 올라간 파일 이름."""
    files = sorted(Path(base).glob("*.png")) if Path(base).exists() else []
    root, _ = _drive_ok(drive_root)
    have = set()
    if root is not None:
        dst = drive_dest(root, task, folder)
        if dst.exists():
            have = {p.name for p in dst.glob("*.png")}
    missing = [f.name for f in files if f.name not in have]
    return {"local": len(files), "drive": len(files) - len(missing), "missing": missing}


def upload_missing(base: Path, drive_root, task: str, folder: str) -> int:
    """드라이브에 아직 없는 사진만 올린다 (이미 올린 건 다시 안 올림)."""
    names = drive_status(base, drive_root, task, folder)["missing"]
    n, _ = copy_files([Path(base) / x for x in names], drive_root, task, folder)
    return n
