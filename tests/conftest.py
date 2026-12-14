"""pytest 공통 설정: 레포 맨 위 폴더를 import 경로에 넣어 `from app.ui import ...` 가 되게 한다."""

import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# draccus(lerobot 이 쓰는 패키지)가 site-packages 에 자기 tests 폴더까지 설치해 우리 tests 를 가린다
# → `from tests.scenario import ...` 가 안 된다. 시험 파일을 읽기 전에 우리 폴더로 먼저 등록한다
_TESTS = str(ROOT / "tests")
if list(getattr(sys.modules.get("tests"), "__path__", [])) != [_TESTS]:
    _pkg = types.ModuleType("tests")
    _pkg.__path__ = [_TESTS]
    sys.modules["tests"] = _pkg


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
