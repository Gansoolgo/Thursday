"""pytest 공통 설정: 레포 맨 위 폴더를 import 경로에 넣어 `from app.ui import ...` 가 되게 한다."""

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 이 PC 전용 설정(config/local/)은 시험에서 읽지 않는다 — PC 마다 결과가 같게
# (app/core/local_config.py)
os.environ["THURSDAY_NO_LOCAL_CONFIG"] = "1"


@pytest.fixture
def symlink():
    """바로가기 파일(심볼릭 링크)을 만든다. 만들 권한이 없는 PC 면 그 테스트를 건너뛴다.

    Windows 는 관리자이거나 "개발자 모드" 가 켜져 있어야 만들 수 있다 (WinError 1314).
    Mac · Linux · Pi 에서는 늘 만들어진다.
    """

    def make(link: Path, target: Path, target_is_directory: bool = False) -> None:
        try:
            link.symlink_to(target, target_is_directory=target_is_directory)
        except OSError as e:
            if getattr(e, "winerror", None) != 1314:  # 권한 부족만 건너뛴다. 다른 오류는 실패
                raise
            pytest.skip(f"이 PC 는 심볼릭 링크를 만들 권한이 없음: {e.strerror}")

    return make
