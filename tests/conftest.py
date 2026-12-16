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


@pytest.fixture(autouse=True)
def _no_finger_gap_in_sim(request, monkeypatch):
    """시나리오 · 기울여 잡기 시험은 고정 손가락 띄우기 (FIXED_GAP_EXTRA_MM) 를 0 으로.

    가짜 팔은 닫은 손끝이 칸 가운데에서 40mm 안이면 쥔 것으로 본다 (손가락 · 면은 모른다). 칸 끝
    칸을 잡는 조각은 손끝이 5mm 옮겨 가면 그 원 밖으로 나가 못 쥔 것으로 세었다 (12/16). 기울여
    잡기 · 칸 배치 확인 시험의 장면은 띄우기 전 손끝 자리로 "곧게는 안 됨" 을 맞춰 두었다.
    """
    name = request.module.__name__.rsplit(".", 1)[-1]
    if name.startswith(("test_scenario", "test_tilt_grasp", "test_slot_layout_check")):
        from app.skills import band_handover as bh

        monkeypatch.setattr(bh, "FIXED_GAP_EXTRA_MM", 0.0)
