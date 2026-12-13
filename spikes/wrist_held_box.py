"""잡힘 네모 재기: 손목 사진으로 "조각이 집게에 있나"를 볼 네모를 정한다 (#183, 결정 10).

팔에 명령하지 않는다. 팔 · 집게는 사람이 한방 원격조작으로 움직이고, 이 도구는 찍기만 한다.

명령
  shoot  켜 둔 한방의 손목 화면에서 한 장을 받아 logs/wrist_held/<팔>_<조각>/ 에 둔다.
         한방을 끄고 카메라를 직접 열 때만 --src usb:<번호>.
           --kind held   조각을 쥐고 들어 올린 채
           --kind empty  집게를 닫고 같은 높이로 들었는데 조각은 아래 매트에 있을 때 (놓친 모습)
  make   찍어 둔 사진으로 네모를 구해 숫자와 그림을 보여 준 뒤, y 를 눌러야 저장한다.
         저장: config/calibration/wrist_held.yaml 의 <팔> · <조각>

사진마다 조각을 다시 집는다. 같은 자세를 여러 번 찍으면 네모가 실제보다 좋아 보인다.
네모는 쥔 사진에서는 늘 조각이고 놓친 사진에서는 조각이 아닌 자리 중 가장 큰 것이다. 한 장씩 빼고
나머지로 구한 네모가 그 한 장에도 맞는지 본다 (안 맞으면 들쭉날쭉 → 저장하지 않음).

실행 (PowerShell, 레포 폴더에서):
    .venv\\Scripts\\python.exe -X utf8 spikes\\wrist_held_box.py shoot --arm follower_1 --piece soma_l --kind held
    .venv\\Scripts\\python.exe -X utf8 spikes\\wrist_held_box.py make --arm follower_1 --piece soma_l
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.skills import grasp, wrist_pick  # noqa: E402
from app.vision import wrist_ref as wr  # noqa: E402

LOG_DIR = ROOT / "logs" / "wrist_held"
KINDS = ("held", "empty")
Box = tuple[int, int, int, int]

# 아래 숫자는 모두 시작값이다 (실물로 확인하지 않음)
MIN_PHOTOS = {"held": 5, "empty": 3}
GRID_PX = 4  # 네모를 찾는 눈금
MARGIN_PX = 8  # 조각 가장자리에서 이만큼 안쪽만 쓴다
MIN_SIDE_PX = 24  # 네모 한 변이 이보다 짧으면 쓰지 않는다
MIN_HELD = 0.8  # 빼 둔 쥔 사진에서도 네모 안이 이만큼은 조각이어야 한다
STREAM_WAIT_S = 5.0
MIN_GAP = 0.5  # 쥔 사진의 가장 낮은 비율 − 놓친 사진의 가장 높은 비율


class Refuse(Exception):
    """네모를 정할 수 없는 이유. 저장하지 않는다."""


@dataclass(frozen=True)
class HeldBox:
    box: Box
    min_frac: float
    held: tuple[float, ...]  # 사진을 하나씩 빼고 구한 네모 안의 조각 비율
    empty: tuple[float, ...]


def largest_box(ok: np.ndarray) -> Box | None:
    """True 만 든 가장 넓은 네모 (x0, y0, x1, y1), 두 변이 MIN_SIDE_PX 이상. 없으면 None."""
    h, w = (n // GRID_PX for n in ok.shape)
    cells = ok[: h * GRID_PX, : w * GRID_PX].reshape(h, GRID_PX, w, GRID_PX).all(axis=(1, 3))
    side = -(-MIN_SIDE_PX // GRID_PX)
    best, out = 0, None
    up = np.zeros(w, int)  # 열마다 이 줄에서 위로 이어진 칸 수
    for y in range(h):
        up = np.where(cells[y], up + 1, 0)
        for x0 in np.flatnonzero(up >= side):
            low = np.minimum.accumulate(up[x0:])
            area = low * np.arange(1, len(low) + 1) * (low >= side)
            area[: side - 1] = 0
            i = int(area.argmax())
            if area[i] > best:
                best = int(area[i])
                out = (int(x0), y + 1 - int(low[i]), int(x0) + i + 1, y + 1)
    return None if out is None else tuple(v * GRID_PX for v in out)


def _fit(held: Sequence[np.ndarray], empty: Sequence[np.ndarray]) -> Box:
    import cv2

    k = np.ones((2 * MARGIN_PX + 1,) * 2, np.uint8)
    always = np.logical_and.reduce(held).astype(np.uint8)
    inside = cv2.erode(always, k, borderValue=0) > 0
    if largest_box(inside) is None:
        raise Refuse("쥔 사진마다 조각 자리가 달라 늘 조각인 자리가 없습니다 (들쭉날쭉)")
    missed = cv2.dilate(np.logical_or.reduce(empty).astype(np.uint8), k) > 0
    box = largest_box(inside & ~missed)
    if box is None:
        raise Refuse("놓친 사진의 조각과 겹치지 않는 자리가 없습니다 (쥔 것과 구별이 안 됨)")
    return box


def _frac(mask: np.ndarray, box: Box) -> float:
    x0, y0, x1, y1 = box
    return float(mask[y0:y1, x0:x1].mean())


def find_box(held: Sequence[np.ndarray], empty: Sequence[np.ndarray]) -> HeldBox:
    """쥔 사진 · 놓친 사진의 조각 마스크 → 네모와 문턱. 못 정하면 Refuse."""
    for kind, masks in (("held", held), ("empty", empty)):
        if len(masks) < MIN_PHOTOS[kind]:
            raise Refuse(f"{kind} 사진이 모자랍니다: {len(masks)}장 (적어도 {MIN_PHOTOS[kind]}장)")
    if len({m.shape for m in (*held, *empty)}) > 1:
        raise Refuse("사진 크기가 서로 다릅니다")
    box = _fit(held, empty)

    def rest(masks, i):
        return [m for k, m in enumerate(masks) if k != i]

    h = tuple(_frac(m, _fit(rest(held, i), empty)) for i, m in enumerate(held))
    e = tuple(_frac(m, _fit(held, rest(empty, i))) for i, m in enumerate(empty))
    if min(h) < MIN_HELD:
        raise Refuse(
            f"held {h.index(min(h)) + 1}번째 사진이 나머지와 다릅니다 "
            f"(네모 안 조각 {min(h):.0%}, 적어도 {MIN_HELD:.0%}) — 들쭉날쭉"
        )
    if min(h) - max(e) < MIN_GAP:
        raise Refuse(
            f"empty {e.index(max(e)) + 1}번째 사진에서도 네모 안에 조각이 보입니다 ({max(e):.0%})"
        )
    return HeldBox(box, round((min(h) + max(e)) / 2, 2), h, e)


# ---------------- 사진 ----------------
def photo_dir(arm: str, piece: str, log_dir: Path = LOG_DIR) -> Path:
    return Path(log_dir) / f"{arm}_{piece}"


def save_photo(rgb: np.ndarray, kind: str, folder: Path) -> Path:
    import cv2

    folder.mkdir(parents=True, exist_ok=True)
    n = len(list(folder.glob(f"{kind}_*.png"))) + 1
    path = folder / f"{kind}_{time.strftime('%Y%m%d_%H%M%S')}_{n:02d}.png"
    cv2.imencode(".png", rgb[:, :, ::-1])[1].tofile(str(path))
    return path


def read_photos(folder: Path, kind: str) -> list[tuple[str, np.ndarray]]:
    import cv2

    out = []
    for path in sorted(Path(folder).glob(f"{kind}_*.png")):
        bgr = cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR)
        if bgr is None:
            raise Refuse(f"사진을 못 읽습니다: {path.name}")
        out.append((path.name, np.ascontiguousarray(bgr[:, :, ::-1])))
    return out


def masks_of(photos: dict, segment: Callable, hand_frac: Callable) -> dict[str, list[np.ndarray]]:
    """사진 → 조각 마스크. 쓸 수 없는 사진이 있으면 이름을 모두 말하고 멈춘다."""
    bad, seen = [], []
    out: dict[str, list[np.ndarray]] = {k: [] for k in KINDS}
    for kind in KINDS:
        for name, rgb in photos[kind]:
            if any(np.array_equal(rgb, s) for s in seen):
                bad.append(f"{name}: 다른 사진과 똑같음")
            seen.append(rgb)
            mask = segment(rgb)
            if kind == "held" and (mask is None or not mask.any()):
                bad.append(f"{name}: 조각을 못 찾음")
            if hand_frac(rgb, mask) > wr.HAND_MAX:
                bad.append(f"{name}: 손이 보임")
            out[kind].append(np.zeros(rgb.shape[:2], bool) if mask is None else mask.astype(bool))
    if bad:
        raise Refuse("쓸 수 없는 사진이 있습니다. 지우고 다시 찍으세요:\n  " + "\n  ".join(bad))
    return out


def picture(photos: dict, masks: dict, box: Box) -> np.ndarray:
    """사진마다 조각 윤곽(빨강)과 네모(초록)를 그린 한 장 (BGR)."""
    import cv2

    tiles = []
    for kind in KINDS:
        for i, ((_, rgb), mask) in enumerate(zip(photos[kind], masks[kind], strict=True), 1):
            img = rgb[:, :, ::-1].copy()
            cs, _ = cv2.findContours(
                mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
            )
            cv2.drawContours(img, cs, -1, (0, 0, 255), 2)
            cv2.rectangle(img, box[:2], box[2:], (0, 255, 0), 3)
            text = f"{kind} {i}: {_frac(mask, box):.2f}"
            cv2.putText(img, text, (10, 34), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 255, 255), 2)
            tiles.append(cv2.resize(img, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA))
    while len(tiles) % 4:
        tiles.append(np.zeros_like(tiles[0]))
    return np.vstack([np.hstack(tiles[i : i + 4]) for i in range(0, len(tiles), 4)])


# ---------------- 저장 ----------------
def save_box(arm: str, piece: str, got: HeldBox, path: Path = wrist_pick.HELD_PATH) -> None:
    """그 팔 · 조각 값만 바꾼다. 다른 값은 그대로 둔다."""
    import yaml

    path = Path(path)
    data = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}) if path.exists() else {}
    entry = {"held_box_px": list(got.box), "held_min_frac": got.min_frac}
    data[arm] = {**(data.get(arm) or {}), piece: entry}
    path.parent.mkdir(parents=True, exist_ok=True)
    head = "# 잡힘 네모 (spikes/wrist_held_box.py 가 씀). 팔 → 조각 → 네모 [x0, y0, x1, y1] 픽셀 · 문턱\n"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(head + yaml.safe_dump(data, default_flow_style=None), encoding="utf-8")
    tmp.replace(path)


def make(
    arm: str,
    piece: str,
    segment: Callable,
    hand_frac: Callable,
    confirm: Callable[[str], bool],
    *,
    log_dir: Path = LOG_DIR,
    held_path: Path = wrist_pick.HELD_PATH,
    say: Callable[[str], None] = print,
) -> bool:
    """사진 → 네모 → 보여 주기 → 사람이 y 하면 저장. 저장했으면 True, 못 정하면 Refuse."""
    import cv2

    folder = photo_dir(arm, piece, log_dir)
    photos = {k: read_photos(folder, k) for k in KINDS}
    masks = masks_of(photos, segment, hand_frac)
    got = find_box(masks["held"], masks["empty"])
    shown = folder / "preview.png"
    cv2.imencode(".png", picture(photos, masks, got.box))[1].tofile(str(shown))

    def pct(values):
        return " · ".join(f"{v:.0%}" for v in values)

    say(f"{arm} · {piece}")
    say(f"  네모 {list(got.box)} · 문턱 {got.min_frac}")
    say(f"  네모 안 조각 (한 장씩 빼고 확인): 쥔 사진 {pct(got.held)} / 놓친 사진 {pct(got.empty)}")
    if none := sum(not m.any() for m in masks["empty"]):
        say(f"  놓친 사진 중 조각이 안 보인 사진 {none}장 — 정말 안 보이는 자리인지 그림을 보세요")
    say(f"  그림: {shown} — 초록 네모가 쥔 조각 위에 있는지 보세요")
    old = wrist_pick.load_held(arm, held_path, piece)
    if old is not None:
        say(f"  지금 저장된 값: {list(old.held_box_px)} · {old.held_min_frac}")
    if not confirm("저장하려면 y 를 누르고 Enter: "):
        say("저장하지 않았습니다.")
        return False
    save_box(arm, piece, got, held_path)
    say(f"저장: {held_path}")
    return True


def stream_frame(stream, skip: int = 2) -> np.ndarray | None:
    """한방 카메라 화면(multipart JPEG)에서 skip 장을 넘긴 다음 장 (RGB).

    첫 장은 멈춘 카메라의 마지막 화면일 수 있다. 새 화면이 이어서 와야 살아 있는 화면이다.
    """
    import cv2

    while line := stream.readline():
        if not line.lower().startswith(b"content-length:"):
            continue
        size = int(line.split(b":")[1])
        while stream.readline().strip():  # 빈 줄까지가 머리
            pass
        jpg = stream.read(size)
        if len(jpg) < size:
            return None
        if skip > 0:
            skip -= 1
            continue
        bgr = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
        return None if bgr is None else np.ascontiguousarray(bgr[:, :, ::-1])
    return None


def app_frame(slot: str) -> np.ndarray | None:
    """켜 둔 한방의 카메라 화면 한 장 (이 노트북 안에서만 받는다). 돌리지 않은 화면이다."""
    import urllib.request

    from app.core import config_v2

    url = f"http://{config_v2.HOST}:{config_v2.load().port}/cam/{slot}.mjpg"
    try:
        with urllib.request.urlopen(url, timeout=STREAM_WAIT_S) as r:
            return stream_frame(r)
    except OSError as e:  # 꺼져 있음 · 카메라 연결 안 됨 · 새 화면이 안 옴
        raise Refuse(
            f"한방에서 손목 화면을 못 받았습니다 ({e}) — 한방과 손목 카메라 연결 확인"
        ) from e


class _AppCamera:
    """한방 화면을 WristCameras 에 끼우는 카메라 모양."""

    def __init__(self, slot: str):
        self.slot = slot

    def read(self):
        return app_frame(self.slot), None

    def close(self) -> None:
        pass


def shoot(arm: str, src: str | None) -> np.ndarray:
    """손목 사진 한 장. 손목 맞추기와 같은 방향으로 돌린 사진이다. 팔은 열지 않는다."""
    from app.hw.wrist_camera import WristCameras, rotations
    from app.ui import settings

    slot = wrist_pick.CAMERA_SLOT[arm]
    if src is None:
        cam, reads = _AppCamera(slot), 1
    else:
        from spikes.wrist_align_check import open_wrist

        cam, reads = open_wrist(arm, src), 8
    try:
        turn = rotations(settings.devices_config())
        rgb, _ = WristCameras({slot: cam}, flush_reads=reads, rotate=turn).snapshot(slot)
    finally:
        cam.close()
    if rgb is None:
        raise Refuse("손목 사진이 없습니다 (카메라 연결 확인)")
    return rgb


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("shoot", "make"):
        p = sub.add_parser(name)
        p.add_argument("--arm", choices=sorted(wrist_pick.CAMERA_SLOT), required=True)
        p.add_argument("--piece", choices=sorted(grasp.SHAPES), required=True)
        if name == "shoot":
            p.add_argument("--kind", choices=KINDS, required=True)
            p.add_argument("--src", help="한방을 끄고 카메라를 직접 열 때 (예: usb:2)")
    a = ap.parse_args(argv)
    folder = photo_dir(a.arm, a.piece)
    try:
        if a.cmd == "shoot":
            print("저장:", save_photo(shoot(a.arm, a.src), a.kind, folder))
            count = {k: len(list(folder.glob(f"{k}_*.png"))) for k in KINDS}
            print(" · ".join(f"{k} {count[k]}장 (적어도 {MIN_PHOTOS[k]}장)" for k in KINDS))
            return 0
        model = wr.seg_model()
        saved = make(
            a.arm,
            a.piece,
            lambda rgb: wr.wrist_mask(rgb, a.piece, model),
            wr.hand_fraction,
            lambda text: input(text).strip().lower() in ("y", "ㅛ"),
        )
        return 0 if saved else 1
    except (Refuse, ValueError, OSError) as e:
        print(f"저장하지 않았습니다: {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
