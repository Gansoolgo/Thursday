# 실험 기록: 카메라 창 화면을 파일로 한방 '눈'에 넘기기

결론: 가짜 화면으로 0.2초마다 쓰고 동시에 읽어도 쓰기 실패 0번이었고, 카메라가 끊겨 멈춘 화면은 2초 뒤 판단에서 빠지며 그때 움직이던 팔은 선다 (실물 확인은 아직).

- 결과: 부분 성공 (함수·부하 확인 끝, 실물 확인 남음)
- 날짜: 2026-12-04
- 작성자: Claude (초안, 확인 필요)
- 관련 Issue: #150

## 1. 무엇을 알고 싶었나

카메라 창(`app/ui/cam_view.py`)이 쓴 최신 화면 파일을 한방이 읽어도, 쓰다 만 파일이나 막힌 쓰기 없이 판단에 쓸 수 있는가.
통과 기준: 실제 간격(0.2초 쓰기, 1.5초 읽기)에서 쓰기 실패 0번, 읽기 실패 0번.

## 2. 결과

| 조건 | 쓰기 | 쓰기 실패 | 읽기 | 읽기 실패 | 기준 |
|---|---|---|---|---|---|
| 다시 시도 없음, 0.05초 쓰기 · 0.01초 읽기 | 186번 | 24번 | 714번 | 2번 | 참고 |
| 다시 시도 5번, 0.2초 쓰기 · 0.01초 읽기 | 51번 | 0번 | 766번 | 2번 | 참고 (한방보다 150배 자주 읽기) |
| 다시 시도 5번, 0.2초 쓰기 · 1.5초 읽기 | 75번 | 0번 | 10번 | 0번 | 실패 0 |

- 화면 한 장(640×480 색 + 깊이) 파일 크기 1.54MB, 쓰기 평균 3.5ms, 읽기 평균 3.4ms (다시 시도 없는 첫 조건에서 잰 값).
- 단위 테스트 `tests/test_frame_share.py` 16 passed. 전체 `1221 passed, 1 skipped`, `ruff check .` 통과.
- 사진·영상: 없음. 실물 카메라 확인 안 함.

## 3. 잘 안 된 것과 원인

- 처음에는 쓰기 13%가 `PermissionError` 로 실패했다. Windows 는 읽는 쪽이 파일을 연 순간 이름 바꾸기를 막는다. 5ms 간격으로 최대 5번 다시 하게 고친 뒤 0번이 됐다.
- 아주 자주 읽으면 "읽기 실패"가 드물게 난다(766번 중 2번). 눈은 그 차례만 건너뛰고 다음 차례(1.5초 뒤)에 다시 본다.
- 실물에서 카메라 4대 · 30장/초일 때 쓰기 부담은 재지 않았다 (확인 필요).

## 4. 다음 할 일

- 실물: 카메라 창을 띄우고 99 자율 모드를 켠 뒤, 눈 캡션이 "카메라 화면 없음"이 아니고 손 정지가 되는지 확인 (사람이 직접).
- 카메라 창을 끄면 눈 캡션이 바로 "카메라 화면 없음"으로 바뀌는지 확인.
- Pi(2단계)에서 같은 시험 (확인 필요).

---

## 부록

### 환경
| 항목 | 값 |
|---|---|
| 장치 | 노트북 CPU (Intel Core Ultra 5 225H) |
| OS | Windows 11 Pro (빌드 26300) |
| 주요 버전 | Python 3.12 (.venv), numpy (확인 필요) |
| 모델 | 해당 없음 |
| 하드웨어 상태 | 카메라 연결 안 함 (가짜 화면) |

### 방법

`app/ui/frame_share.py` 의 `write` 를 한 스레드에서 정한 간격으로, `read` 를 다른 쪽에서 정한 간격으로 10~15초 돌렸다. 화면은 무작위 640×480 색 · 깊이 배열. 임시 폴더에 썼다.

```powershell
.venv\Scripts\python -m pytest -q tests/test_frame_share.py
.venv\Scripts\python -m pytest -q
.venv\Scripts\ruff check .
# 부하 측정은 대화 중 임시 스크립트로 실행 (저장소에 넣지 않음)
```

### 결과 원문

```text
쓰기 162번, 쓰기 실패 24번, 쓰기 평균 3.5ms
읽기 결과 {'없음': 1, 'ok': 711, '읽기 실패': 2}, 읽기 평균 3.4ms, 파일 크기 1.54MB
한방보다 150배 자주 읽기(0.01초): 쓰기 51번 · 실패 0번 / 읽기 {'ok': 764, '읽기 실패': 2}
한방처럼 읽기(1.5초): 쓰기 75번 · 실패 0번 / 읽기 {'ok': 10}
16 passed in 1.03s
1221 passed, 1 skipped in 115.22s (0:01:55)
```

첫 줄의 쓰기 162번은 성공만 센 값이다 (표의 186번 = 성공 162 + 실패 24).

## 2026-12-04 Codex 검증 1회 뒤 수정

Codex 검증 1회의 "수정 필요" 4건을 고쳤고, 다시 검증은 하지 않았다 (사용자 결정).

- 멈춘 화면: 공유 파일의 시각을 "쓴 시각"에서 "카메라에서 받은 시각"(`CamWorker.t`)으로 바꿨다. 카메라가 끊기면 같은 화면을 다시 써도 2초 뒤 "오래됨"이 된다.
- 화면 없음 + 팔 움직임: 눈이 화면을 못 보는데(`없음`·`오래됨`) 팔이 움직이는 중이면 팔을 세운다. "읽기 실패" 한 번은 세우지 않고 1.5초 뒤 다시 본다.
- 실제 판단 경로 테스트: 한방 눈(`pages_auto._eyes`)을 가짜 화면·가짜 팔로 돌려, 카메라 창 화면이 손 판단에 그대로 들어가는지, 창을 닫으면 판단을 부르지 않는지 확인했다.
- 새 테스트 13개는 고치기 전 코드에서 11개 실패, 고친 뒤 모두 통과했다.

| 조건 | 결과 |
|---|---|
| `tests/test_frame_share.py`, 고친 뒤 | 29 passed |
| 같은 테스트, 고치기 전 코드 | 11 failed, 18 passed |
| 전체 pytest | 1234 passed, 1 skipped |
| `ruff check .` | All checks passed! |

- 실물 확인은 여전히 하지 않았다. 카메라 창을 끈 채 자율 모드에서 팔이 움직이면 이제 팔이 선다 (실물에서 확인 필요).

```text
29 passed in 1.22s
11 failed, 18 passed in 1.36s
1234 passed, 1 skipped in 117.55s (0:01:57)
All checks passed!
```

## 2026-12-04 Codex 확인 필요 항목 처리

Codex가 "확인 필요"로 남긴 항목 중 코드로 막을 수 있는 4가지를 고쳤다. 고친 뒤 같은 부하 측정에서 "깨짐"은 0번이었다.

- 깨진 파일: zip 손상(CRC 틀림), 빠진 항목, 색 화면 모양·자료형, 깊이 크기, 시각(NaN·무한대)을 검사한다. 걸리면 새 상태 "깨짐"이다. "읽기 실패"(파일을 못 엶, 한 번)와 달리 계속 틀릴 수 있어서, 팔이 움직이는 중이면 세운다.
- 다른 카메라 창: 화면 파일에 쓴 프로그램 번호(pid)를 넣는다. 카메라 창을 켤 때 다른 창이 2초 안에 쓴 자리는 쓰지 않고 알린다.
- 남는 파일: 지울 때 남은 임시 파일도 지운다. 막히면 5번 다시 하고, 끝내 못 지운 파일은 알린다. 켤 때도 지난번 강제 종료로 남은 파일을 지운다. 멈춘 뒤에는 새로 쓰지 않는다.
- 측정 스크립트: 아래 부록에 그대로 남겼다.
- Pi 확인은 여전히 하지 않았다 (확인 필요).

| 조건 (15초) | 쓰기 성공 | 쓰기 실패 | 읽기 결과 |
|---|---|---|---|
| 0.2초 쓰기 · 0.01초 읽기 | 70번 | 0번 | ok 1166 · 읽기 실패 1 · 없음 1 |
| 0.2초 쓰기 · 1.5초 읽기 | 72번 | 0번 | ok 9 · 없음 1 |

- "없음" 1번은 첫 쓰기 전에 읽은 것이다.
- 테스트: `tests/test_frame_share.py` 46 passed, 전체 `1252 passed`, `ruff check .` 통과.

### 측정 스크립트

저장소 밖 임시 폴더에서 `PYTHONPATH=.` 로 실행했다.

```python
"""#150 화면 공유 부하 측정: 한 스레드가 쓰고, 다른 쪽이 읽는다 (가짜 640×480 화면)."""

import collections
import sys
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

from app.ui import frame_share as fs


def run(write_every: float, read_every: float, seconds: float) -> None:
    folder = Path(tempfile.mkdtemp())
    rng = np.random.default_rng(0)
    rgb = rng.integers(0, 255, (480, 640, 3), dtype=np.uint8)
    depth = rng.integers(0, 4000, (480, 640), dtype=np.uint16)
    stop, w = threading.Event(), {"ok": 0, "fail": 0}

    def writer():
        while not stop.is_set():
            try:
                fs.write("top", rgb, depth, folder=folder)
                w["ok"] += 1
            except OSError:
                w["fail"] += 1
            stop.wait(write_every)

    th = threading.Thread(target=writer)
    th.start()
    r, t_end = collections.Counter(), time.time() + seconds
    while time.time() < t_end:
        r[fs.read("top", folder=folder).state] += 1
        time.sleep(read_every)
    stop.set()
    th.join()
    size = fs.path_of("top", folder).stat().st_size / 1e6
    print(f"쓰기 {write_every}s · 읽기 {read_every}s · {seconds}s: "
          f"쓰기 성공 {w['ok']} 실패 {w['fail']} / 읽기 {dict(r)} / 파일 {size:.2f}MB")


if __name__ == "__main__":
    secs = float(sys.argv[1]) if len(sys.argv) > 1 else 15
    run(0.2, 0.01, secs)  # 한방보다 150배 자주 읽기
    run(0.2, 1.5, secs)  # 한방처럼 읽기
```

```text
쓰기 0.2s · 읽기 0.01s · 15.0s: 쓰기 성공 70 실패 0 / 읽기 {'없음': 1, 'ok': 1166, '읽기 실패': 1} / 파일 1.54MB
쓰기 0.2s · 읽기 1.5s · 15.0s: 쓰기 성공 72 실패 0 / 읽기 {'없음': 1, 'ok': 9} / 파일 1.54MB
46 passed in 1.45s
1252 passed in 120.02s (0:02:00)
All checks passed!
```
