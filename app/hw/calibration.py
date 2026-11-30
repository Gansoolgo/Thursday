"""팀 보정값(config/calibration) → LeRobot 보정 폴더 (Issue #90).

LeRobot 은 `lerobot-calibrate` 로 만든 보정 파일을 PC 의 보정 폴더
(보통 ~/.cache/huggingface/lerobot/calibration)에서 --id 이름으로 찾는다.
팀은 그 파일을 레포 config/calibration/ 에 공유한다 (#81).
여기서는 **파일 복사만** 한다 — 모터에는 아무것도 쓰지 않는다.

규칙
- apply_missing: PC 에 없는 파일만 복사 (한방 시작 때 자동). 있는 파일은 절대 안 건드림.
- apply_repo: 사람이 버튼으로 고를 때만. 다른 파일은 .bak-시각 으로 백업한 뒤 레포 값으로.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

# 저장소 루트 기준 — 한방을 다른 폴더에서 켜도 찾게 (실행 위치 기준이면 못 찾음)
REPO_DIR = Path(__file__).resolve().parents[2] / "config" / "calibration"
REPO_LABEL = "config/calibration"  # 화면에 보일 짧은 이름
KINDS = {"robots": "팔로워", "teleoperators": "리더"}


def lerobot_dir() -> Path:
    """LeRobot 이 보정 파일을 읽는 폴더 (환경 변수 HF_LEROBOT_CALIBRATION 도 따름)."""
    try:
        from lerobot.utils.constants import HF_LEROBOT_CALIBRATION

        return Path(HF_LEROBOT_CALIBRATION)
    except ImportError:  # lerobot 이 없는 PC — 기본 위치
        return Path.home() / ".cache" / "huggingface" / "lerobot" / "calibration"


def _read(p: Path) -> dict | None:
    try:
        v = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return v if isinstance(v, dict) and v else None


def repo_files(repo: Path = REPO_DIR) -> list[str]:
    """레포의 보정 파일 (robots/… · teleoperators/… 아래 .json, 상대 경로)."""
    repo = Path(repo)
    out = []
    for top in KINDS:
        out += [p.relative_to(repo).as_posix() for p in sorted((repo / top).rglob("*.json"))]
    return out


def status(repo: Path = REPO_DIR, pc: Path | None = None) -> list[dict]:
    """파일마다 {file, id, kind, state}. state: 적용됨 | 없음 | 다름 | 레포 파일 오류."""
    repo, pc = Path(repo), Path(pc) if pc is not None else lerobot_dir()
    rows = []
    for rel in repo_files(repo):
        mine, theirs = _read(repo / rel), _read(pc / rel)
        if mine is None:
            state = "레포 파일 오류"
        elif not (pc / rel).exists():
            state = "없음"
        else:
            state = "적용됨" if theirs == mine else "다름"
        rows.append(
            {
                "file": rel,
                "id": Path(rel).stem,
                "kind": KINDS.get(rel.split("/", 1)[0], "?"),
                "state": state,
            }
        )
    return rows


def apply_missing(repo: Path = REPO_DIR, pc: Path | None = None) -> list[str]:
    """PC 에 없는 보정 파일만 복사. 복사한 파일 목록."""
    repo, pc = Path(repo), Path(pc) if pc is not None else lerobot_dir()
    done = []
    for r in status(repo, pc):
        if r["state"] == "없음":
            (pc / r["file"]).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(repo / r["file"], pc / r["file"])
            done.append(r["file"])
    return done


def apply_repo(repo: Path = REPO_DIR, pc: Path | None = None) -> dict:
    """레포 값으로 맞춤 (사람이 버튼으로 고를 때만). 다른 파일은 백업 후 바꿈."""
    repo, pc = Path(repo), Path(pc) if pc is not None else lerobot_dir()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    replaced, backups = [], []
    for r in status(repo, pc):
        if r["state"] == "다름":
            dst = pc / r["file"]
            bak = dst.with_name(f"{dst.name}.bak-{stamp}")
            shutil.copy2(dst, bak)
            shutil.copy2(repo / r["file"], dst)
            replaced.append(r["file"])
            backups.append(bak)
    return {"added": apply_missing(repo, pc), "replaced": replaced, "backups": backups}


def joint_table(path: Path) -> list[dict]:
    """보정 파일 → 관절별 표 (MIN ~ MAX = 0~4095 중 움직이는 범위, 기준점 = homing_offset)."""
    d = _read(Path(path)) or {}
    return [
        {
            "관절": j,
            "모터 ID": v.get("id"),
            "MIN": v.get("range_min"),
            "MAX": v.get("range_max"),
            "기준점": v.get("homing_offset"),
        }
        for j, v in d.items()
        if isinstance(v, dict)
    ]
